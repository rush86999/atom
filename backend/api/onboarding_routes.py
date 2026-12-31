import asyncio
import logging
import os
import socket
from typing import Optional

import httpx
from fastapi import Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from core.auth import get_current_user
from core.base_routes import BaseAPIRouter
from core.database import get_db, engine
from core.models import User, UserRole
from core.security.rbac import user_meets_role

logger = logging.getLogger(__name__)

router = BaseAPIRouter(prefix="/api/onboarding", tags=["Onboarding"])


_ONBOARDING_COLUMNS = (
    ("onboarding_completed", "BOOLEAN DEFAULT FALSE"),
    ("onboarding_step", "VARCHAR DEFAULT 'welcome'"),
)


def _onboarding_column_statements(dialect_name: str) -> tuple:
    """DDL for the onboarding columns, idempotent where the dialect allows it.

    PostgreSQL supports ADD COLUMN IF NOT EXISTS (9.6+), so re-running startup
    on an already-migrated database is a silent no-op. SQLite does not support
    that syntax; it keeps the plain ALTER and relies on duplicate-column
    handling below.
    """
    if_not_exists = " IF NOT EXISTS" if dialect_name == "postgresql" else ""
    return tuple(
        f"ALTER TABLE users ADD COLUMN{if_not_exists} {name} {ddl}"
        for name, ddl in _ONBOARDING_COLUMNS
    )


def _is_duplicate_column_error(exc: Exception) -> bool:
    """True when ``exc`` only means the column was already there."""
    if type(getattr(exc, "orig", None)).__name__ == "DuplicateColumn":
        return True
    return "duplicate column" in str(exc).lower()


def _ensure_onboarding_columns() -> None:
    """Add users.onboarding_completed/onboarding_step if the database predates
    the alembic migration that defines them (create_all never alters existing
    tables). Duplicate-column errors mean the columns already exist — that's
    success. Works on SQLite and PostgreSQL.
    """
    for stmt in _onboarding_column_statements(engine.dialect.name):
        try:
            # One transaction per statement: an error (including a duplicate
            # column) aborts only its own transaction, so it cannot poison the
            # statement that follows. PostgreSQL discards the whole transaction
            # after any failed command, which is why sharing one transaction
            # used to skip the second column.
            with engine.begin() as conn:
                conn.execute(text(stmt))
        except Exception as exc:
            if _is_duplicate_column_error(exc):
                continue  # already applied
            logger.warning("onboarding column ensure failed: %s", exc)


try:
    _ensure_onboarding_columns()
except Exception as exc:  # never block app startup on this
    logger.warning("onboarding column ensure skipped: %s", exc)


def _probe_ollama(host: str, port: int, timeout: float = 1.5) -> bool:
    """TCP probe the Ollama daemon. Returns True if it accepts a connection.

    Kept dependency-free (no httpx) so the wizard stays fast and reliable
    even on cold cache. We don't care about HTTP semantics — if the port
    accepts a TCP connection, Ollama is running and the wizard can offer the
    "Use local Ollama (free)" 1-click path.
    """
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _ollama_tags_url(base_url: str) -> str:
    """Native /api/tags URL for OLLAMA_BASE_URL.

    OLLAMA_BASE_URL often points at the OpenAI-compatible /v1 endpoint; strip
    that trailing segment before appending the tags path.
    """
    base = base_url.rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3].rstrip("/")
    return f"{base}/api/tags"


async def _ollama_model_status(base_url: str, timeout: float = 1.5) -> str:
    """Classify GET /api/tags as empty, available, or unreadable.

    Returns only a status, never model names or provider error details.
    """
    from core.chat_model_eligibility import is_known_non_chat_model_id

    try:
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=False
        ) as client:
            response = await client.get(_ollama_tags_url(base_url))
        if response.status_code != 200:
            return "unreadable"
        payload = response.json()
    except Exception:
        logger.debug("probe-ollama: model list request failed")
        return "unreadable"

    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        return "unreadable"
    if not models:
        return "empty"
    has_named_model = False
    has_eligible_model = False
    for model in models:
        if isinstance(model, dict):
            name = model.get("name")
            if isinstance(name, str) and name.strip():
                has_named_model = True
                if not is_known_non_chat_model_id(name):
                    has_eligible_model = True
    if not has_named_model:
        return "unreadable"
    return "available" if has_eligible_model else "empty"


def _ollama_ps_url(base_url: str) -> str:
    """Native /api/ps URL using the same base derivation as /api/tags."""
    tags_url = _ollama_tags_url(base_url)
    return f"{tags_url[:-len('/api/tags')]}/api/ps"


async def _ollama_runtime_status(base_url: str, timeout: float = 1.5) -> str:
    """Classify GET /api/ps as running, idle, or unknown.

    Returns only a status, never model names or provider error details.
    """
    from core.chat_model_eligibility import is_known_non_chat_model_id

    try:
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=False
        ) as client:
            response = await client.get(_ollama_ps_url(base_url))
        if response.status_code != 200:
            return "unknown"
        payload = response.json()
    except Exception:
        logger.debug("probe-ollama: runtime list request failed")
        return "unknown"

    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        return "unknown"
    if not models:
        return "idle"
    has_chat_model = False
    for model in models:
        if not isinstance(model, dict):
            return "unknown"
        candidates = []
        for key in ("name", "model"):
            if key not in model or model[key] is None:
                continue
            value = model[key]
            if not isinstance(value, str):
                return "unknown"
            if value.strip():
                candidates.append(value)
        if not candidates:
            return "unknown"
        if len(set(candidates)) > 1:
            return "unknown"
        if not is_known_non_chat_model_id(candidates[0]):
            has_chat_model = True
    return "running" if has_chat_model else "idle"


class OnboardingUpdate(BaseModel):
    step: Optional[str] = None
    completed: Optional[bool] = None

@router.post("/update")
async def update_onboarding_status(
    update_data: OnboardingUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Update the authenticated user's onboarding progress.
    """
    if update_data.step is not None:
        current_user.onboarding_step = update_data.step

    if update_data.completed is not None:
        current_user.onboarding_completed = update_data.completed

    db.commit()
    db.refresh(current_user)

    return router.success_response(
        data={
            "onboarding_step": current_user.onboarding_step,
            "onboarding_completed": current_user.onboarding_completed
        },
        message="Onboarding status updated successfully"
    )

@router.get("/status")
async def get_onboarding_status(
    current_user: User = Depends(get_current_user)
):
    """
    Get the authenticated user's current onboarding status.
    """
    return router.success_response(
        data={
            "onboarding_step": current_user.onboarding_step,
            "onboarding_completed": current_user.onboarding_completed
        }
    )


def _has_completed_first_result(db: Session, current_user: User) -> bool:
    """Whether the actor owns a GoalRun with a verified completed assignment.

    This reads the durable ``GoalRun.parameters`` payload written by
    ``TaskLifecycle.put_assignment`` instead of re-deriving completion from
    provider output, files, or execution state. JSON path comparisons use
    SQLAlchemy's dialect-aware operators so the same query works on SQLite and
    PostgreSQL, and only the primary key is selected (no run hydration).

    Personal profiles can have NULL tenant/workspace fields on the User while
    the assignment service records their runs under ``default``. Normalize the
    authenticated values the same way, but keep the actor exact and both scope
    dimensions equal — never OR them or substitute another tenant's scope.
    The evidence contract is the outer ``assignment.completion_criteria``;
    ``outcome.completion_criteria`` is not a put_assignment field.
    """
    from core.models import GoalRun

    assignment = GoalRun.parameters["task_lifecycle"]["assignment"]
    outcome = assignment["outcome"]

    tenant_id = current_user.tenant_id or "default"
    workspace_id = current_user.workspace_id or "default"

    return (
        db.query(GoalRun.id)
        .filter(
            GoalRun.created_by == current_user.id,
            GoalRun.tenant_id == tenant_id,
            GoalRun.workspace_id == workspace_id,
            assignment["status"].as_string() == "completed",
            outcome["objective_met"].as_boolean().is_(True),
            assignment["completion_criteria"][0].as_string().is_not(None),
        )
        .first()
        is not None
    )


@router.get("/progress")
async def get_onboarding_progress(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Aggregate first-job onboarding state for the dashboard checklist.

    Returns wizard status plus the "getting started" signals the UI renders
    as a checklist: provider configured, agent exists, first agent job
    executed (legacy compatibility), and a verified completed result.
    """
    from core.models import AgentExecution, AgentRegistry

    provider_configured = _provider_configured(db, current_user)

    # Mirror the visibility rules of GET /api/agents/ (AgentGovernanceService
    # ._workspace_scope_condition): NULL/"default"-workspace agents are shared
    # and visible to everyone, so they count as "you have an agent" — the
    # checklist must agree with what the Agents page actually shows.
    from sqlalchemy import or_

    scope_filter = or_(
        AgentRegistry.workspace_id.is_(None),
        AgentRegistry.workspace_id == "default",
        AgentRegistry.tenant_id == current_user.tenant_id,
        AgentRegistry.workspace_id == current_user.workspace_id,
        AgentRegistry.user_id == current_user.id,
    )
    has_agent = (
        db.query(AgentRegistry.id).filter(scope_filter).first() is not None
    )

    first_job_done = (
        db.query(AgentExecution.id).filter(
            (AgentExecution.tenant_id == current_user.tenant_id)
            | (AgentExecution.workspace_id == current_user.workspace_id)
        ).first()
        is not None
    )

    if not first_job_done:
        # The guided "first job" path is chat — count any message the user
        # sent. (chat_sessions.message_count is not maintained by the
        # backend, so count chat_messages joined to the user's sessions.)
        from core.models import ChatMessage, ChatSession

        first_job_done = (
            db.query(ChatMessage.id).join(
                ChatSession, ChatMessage.conversation_id == ChatSession.id
            ).filter(
                ChatSession.user_id == current_user.id,
                ChatMessage.role == "user",
            ).first()
            is not None
        )

    first_completed_result = _has_completed_first_result(db, current_user)

    return router.success_response(
        data={
            "onboarding_completed": bool(current_user.onboarding_completed),
            "onboarding_step": current_user.onboarding_step,
            "provider_configured": provider_configured,
            "has_agent": has_agent,
            "first_job_done": first_job_done,
            "first_completed_result": first_completed_result,
        }
    )


# Non-chat clients are never evidence that a chat provider is configured.
_NON_CHAT_PROVIDER_IDS = frozenset({"lux"})
# BYOKHandler creates a placeholder Ollama client even without local config;
# only an explicit local route or the saved wizard marker can attest Ollama.
_PLACEHOLDER_CLIENT_IDS = frozenset({"ollama"})
_NON_CHAT_CLIENT_IDS = _NON_CHAT_PROVIDER_IDS | _PLACEHOLDER_CLIENT_IDS
# The standard onboarding wizard stores this tenant-owned marker instead of
# registering a local provider.
_OLLAMA_KEY_PROVIDER = "ollama"
_OLLAMA_KEY_NAME = "default"
_OLLAMA_KEY_ENVIRONMENT = "production"
_OLLAMA_NO_KEY_MARKER = "ollama-local-no-key-required"


def _owned_ollama_marker(manager, tenant_id: str) -> Optional[str]:
    """Decrypt the exact wizard marker only when ``tenant_id`` owns the entry.

    ``_find_stored_key`` may fall back to a global or other-scope candidate, so
    ownership is re-proved against the manager's live entry map before any
    decryption. Read-only: no usage counters are touched.
    """
    entry = manager._find_stored_key(
        _OLLAMA_KEY_PROVIDER,
        _OLLAMA_KEY_NAME,
        _OLLAMA_KEY_ENVIRONMENT,
        tenant_id=tenant_id,
    )
    if entry is None or not isinstance(manager.api_keys, dict):
        return None
    key_id = next(
        (
            candidate_id
            for candidate_id, stored in manager.api_keys.items()
            if stored is entry
        ),
        None,
    )
    if key_id is None or manager._entry_scope(key_id, entry) != tenant_id:
        return None
    try:
        return manager.decrypt_api_key(entry.encrypted_key)
    except Exception:
        return None


def _provider_configured(db: Optional[Session], current_user: Optional[User]) -> bool:
    """True when this user's scoped BYOK config has an allowed chat provider.

    Uses LLMService so an authenticated tenant without an explicit workspace
    resolves that tenant's own unique workspace; unresolved scopes build no
    handler. The read-only check opts out of provider catalogue discovery, and
    only scoped local configuration plus provider policy are inspected.
    """
    if db is None or current_user is None:
        return False
    try:
        from core.chat_model_eligibility import is_known_non_chat_model_id
        from core.llm.provider_policy import ProviderPolicy
        from core.llm_service import LLMService
        from core.personal_scope import resolve_execution_scope

        execution_scope = resolve_execution_scope(current_user)
        service = LLMService(
            db=db,
            workspace_id=execution_scope.get("workspace_id"),
            tenant_id=execution_scope.get("tenant_id"),
            discover_provider_models=False,
        )
        handler = getattr(service, "_handler", None)
        if handler is None:
            scope_unresolved = getattr(service, "scope_is_unresolved", None)
            if scope_unresolved is not None and scope_unresolved():
                return False
            handler = getattr(service, "handler", None)
        if handler is None:
            return False
        policy = getattr(handler, "provider_policy", None)
        if not isinstance(policy, ProviderPolicy):
            return False

        def _is_chat_model_id(model_id) -> bool:
            return (
                isinstance(model_id, str)
                and bool(model_id.strip())
                and not is_known_non_chat_model_id(model_id)
            )

        clients = getattr(handler, "clients", None)
        configured = set()
        if isinstance(clients, dict):
            for provider_id, client in clients.items():
                if (
                    client
                    and isinstance(provider_id, str)
                    and provider_id.strip()
                ):
                    configured.add(provider_id.strip())

        exact_routes = policy.allowed_routes

        def _policy_allows_chat_provider(provider_id: str) -> bool:
            if exact_routes is None:
                return bool(policy.allows(provider_id, None))
            for route in exact_routes:
                if not isinstance(route, (tuple, list)) or len(route) != 2:
                    continue
                route_provider, model_id = route
                if not isinstance(route_provider, str):
                    continue
                if route_provider.strip() != provider_id:
                    continue
                if not _is_chat_model_id(model_id):
                    continue
                if policy.allows(provider_id, model_id):
                    return True
            return False

        # The standard onboarding wizard saves a tenant-owned Ollama marker
        # (default/production) without creating a local registration. The bare
        # placeholder client above never attests it; only the exact resolved
        # tenant's saved marker plus an eligible scoped Ollama chat policy does.
        if _policy_allows_chat_provider(_OLLAMA_KEY_PROVIDER):
            effective_tenant = execution_scope.get("tenant_id")
            if isinstance(effective_tenant, str) and effective_tenant.strip():
                manager = handler.byok_manager
                if (
                    manager is not None
                    and _owned_ollama_marker(
                        manager, effective_tenant.strip()
                    ) == _OLLAMA_NO_KEY_MARKER
                ):
                    return True

        # Hosted providers: provider-level policy works when no exact route
        # allowlist exists. With one, policy.allows(provider, None) denies every
        # route, so match allowed exact (provider, chat model) pairs against
        # configured hosted clients instead.
        hosted = {
            provider_id for provider_id in configured
            if provider_id not in _NON_CHAT_CLIENT_IDS
            and not provider_id.startswith("local_")
        }
        if any(
            _policy_allows_chat_provider(provider_id)
            for provider_id in hosted
        ):
            return True

        # Registered local routes: runtime dispatch attributes a route to its
        # provider_key and gates on that exact identity. _local_routes maps
        # model_id -> route record (provider_key, provider_id, supports_chat).
        local_routes = getattr(handler, "_local_routes", None)
        if isinstance(local_routes, dict):
            for model_id, route in local_routes.items():
                if not isinstance(route, dict):
                    continue
                if route.get("supports_chat") is False:
                    continue
                if not _is_chat_model_id(model_id):
                    continue
                provider_key = route.get("provider_key")
                provider_id = route.get("provider_id")
                if not isinstance(provider_key, str) or not provider_key.strip():
                    continue
                provider_key = provider_key.strip()
                if provider_key in _NON_CHAT_CLIENT_IDS:
                    continue
                if (
                    isinstance(provider_id, str)
                    and provider_id.strip() in _NON_CHAT_PROVIDER_IDS
                ):
                    continue
                # An unregistered local_* record has no built client and is
                # not a configured route; runtime dispatch skips it too.
                if provider_key not in configured:
                    continue
                if policy.allows(provider_key, model_id):
                    return True
    except Exception as exc:
        logger.debug("provider_configured scoped check failed: %s", exc)
    return False


@router.get("/probe-ollama")
async def probe_ollama(
    include_models: bool = False,
    current_user: User = Depends(get_current_user),
    include_runtime: bool = False,
):
    """Probe whether a local Ollama daemon is reachable.

    Powers the "Use local Ollama (free)" card in the onboarding wizard.
    Reads OLLAMA_BASE_URL if set (so a custom port/host is respected),
    otherwise defaults to localhost:11434. With ``include_models``, also
    classify /api/tags without listing names. With both ``include_models``
    and ``include_runtime``, additionally classify /api/ps as running,
    idle, or unknown without listing names.
    """
    base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    # Parse just host+port from the base URL; tolerate missing scheme.
    host = "localhost"
    port = 11434
    try:
        from urllib.parse import urlparse
        parsed = urlparse(base_url)
        if parsed.hostname:
            host = parsed.hostname
        if parsed.port:
            port = parsed.port
        elif parsed.scheme == "http" and not parsed.port:
            port = 80
        elif parsed.scheme == "https" and not parsed.port:
            port = 443
    except Exception as parse_err:
        logger.warning("probe-ollama: failed to parse OLLAMA_BASE_URL=%s (%s)", base_url, parse_err)

    reachable = await asyncio.to_thread(_probe_ollama, host, port)
    data = {
        "reachable": reachable,
        "host": host,
        "port": port,
        # Surface the install link so the frontend card stays in sync with
        # whatever canonical docs URL Ollama is using.
        "install_url": "https://ollama.com/download",
    }
    if include_models:
        if reachable:
            model_status = await _ollama_model_status(base_url)
            data["model_status"] = model_status
            if include_runtime and model_status == "available":
                data["runtime_status"] = await _ollama_runtime_status(base_url)
                planner_status = await _planner_status_for_user(current_user)
                if planner_status is not None:
                    data["planner_status"] = planner_status
        else:
            data["model_status"] = "unavailable"
    return router.success_response(
        data=data,
        message="Ollama reachable" if reachable else "Ollama not detected",
    )


_PLANNER_MODEL = "qwen2.5-coder:14b"
_PLANNER_MIN_CONTEXT = 32768
_PLANNER_GENERATE_TIMEOUT = 360.0
_PLANNER_PROBE_TIMEOUT = 5.0
_PLANNER_ALLOWED_BASE_URLS = frozenset(
    {
        "http://localhost:11434",
        "http://127.0.0.1:11434",
        "http://host.docker.internal:11434",
    }
)
_planner_prepare_busy = False


def _planner_eligible_base_url(current_user: User) -> Optional[str]:
    if not user_meets_role(current_user, UserRole.WORKSPACE_ADMIN):
        return None
    if (os.getenv("ATOM_LOCAL_ONLY") or "").strip().lower() != "true":
        return None
    if (os.getenv("OLLAMA_MODEL") or "").strip():
        return None
    if (os.getenv("ATOM_EMPLOYEE_PROVIDER_MODEL") or "").strip():
        return None
    context_window = os.getenv("OLLAMA_CONTEXT_WINDOW")
    if context_window is not None:
        try:
            if int(context_window) < _PLANNER_MIN_CONTEXT:
                return None
        except (TypeError, ValueError):
            return None
    raw_base = (os.getenv("OLLAMA_BASE_URL", "http://localhost:11434") or "").strip()
    base = raw_base.rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3].rstrip("/")
    if base not in _PLANNER_ALLOWED_BASE_URLS:
        return None
    return base


def _planner_http_ok(status_code) -> bool:
    return isinstance(status_code, int) and not isinstance(status_code, bool) and 200 <= status_code < 300


def _planner_model_matches(item) -> bool:
    if not isinstance(item, dict):
        return False
    identifiers = [item[key] for key in ("name", "model") if key in item]
    return bool(identifiers) and all(value == _PLANNER_MODEL for value in identifiers)


async def _planner_load_status(base_url: str, client) -> Optional[str]:
    try:
        tags_response = await client.get(f"{base_url}/api/tags")
        if not _planner_http_ok(getattr(tags_response, "status_code", None)):
            return None
        tags_payload = tags_response.json()
    except Exception:
        return None
    if not isinstance(tags_payload, dict):
        return None
    installed = tags_payload.get("models")
    if not isinstance(installed, list):
        return None
    if not any(_planner_model_matches(item) for item in installed):
        return None

    try:
        ps_response = await client.get(f"{base_url}/api/ps")
        if not _planner_http_ok(getattr(ps_response, "status_code", None)):
            return None
        ps_payload = ps_response.json()
    except Exception:
        return None
    if not isinstance(ps_payload, dict):
        return None
    running = ps_payload.get("models")
    if not isinstance(running, list):
        return None
    status = "cold"
    for item in running:
        if not isinstance(item, dict):
            return None
        if "name" not in item and "model" not in item:
            return None
        if any(
            key in item and not isinstance(item.get(key), str)
            for key in ("name", "model")
        ):
            return None
        if not _planner_model_matches(item):
            continue
        if "context_length" not in item:
            return None
        context_length = item.get("context_length")
        if (
            not isinstance(context_length, int)
            or isinstance(context_length, bool)
            or context_length <= 0
        ):
            return None
        if context_length >= _PLANNER_MIN_CONTEXT:
            status = "ready"
    return status


async def _planner_status_for_user(current_user: User) -> Optional[str]:
    base_url = _planner_eligible_base_url(current_user)
    if base_url is None:
        return None
    try:
        async with httpx.AsyncClient(
            trust_env=False,
            follow_redirects=False,
            timeout=_PLANNER_PROBE_TIMEOUT,
        ) as client:
            return await _planner_load_status(base_url, client)
    except Exception:
        return None


def _planner_generic_error() -> HTTPException:
    return HTTPException(status_code=503, detail="Local planner could not be prepared")


@router.post("/prepare-ollama-planner")
async def prepare_ollama_planner(current_user: User = Depends(get_current_user)):
    """Opt in to preloading the fixed local planner model."""
    global _planner_prepare_busy
    base_url = _planner_eligible_base_url(current_user)
    if base_url is None:
        raise HTTPException(status_code=403, detail="Local planner preload is not permitted")
    if _planner_prepare_busy:
        raise HTTPException(status_code=409, detail="Local planner preparation is already in progress")
    _planner_prepare_busy = True
    try:
        try:
            async with httpx.AsyncClient(
                trust_env=False,
                follow_redirects=False,
                timeout=_PLANNER_GENERATE_TIMEOUT,
            ) as client:
                status = await _planner_load_status(base_url, client)
                if status is None:
                    raise _planner_generic_error()
                if status != "ready":
                    try:
                        response = await client.post(
                            f"{base_url}/api/generate",
                            json={
                                "model": _PLANNER_MODEL,
                                "prompt": "",
                                "stream": False,
                                "keep_alive": "10m",
                                "options": {"num_ctx": _PLANNER_MIN_CONTEXT},
                            },
                        )
                    except Exception:
                        raise _planner_generic_error()
                    if not _planner_http_ok(getattr(response, "status_code", None)):
                        raise _planner_generic_error()
                    status = await _planner_load_status(base_url, client)
                    if status != "ready":
                        raise _planner_generic_error()
            return router.success_response(
                data={"planner_status": "ready"},
                message="Local planner is ready",
            )
        except HTTPException:
            raise
        except Exception:
            raise _planner_generic_error()
    finally:
        _planner_prepare_busy = False
