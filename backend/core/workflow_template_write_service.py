"""Verified workflow-template create/update/import decisions.

The routes previously constructed a ``WorkflowTemplate`` and wrote the backing
JSON file directly. Any caller with ``WORKFLOW_MANAGE`` could therefore
overwrite a peer edit, with no exact prior-material binding, audit receipt or
replay protection.

This module binds the current principal and the exact canonical template
material under a per-template lock, writes the JSON file atomically, and adds
one safe ``AuditLog`` receipt in the same transaction boundary. A confirmed
database failure restores the prior file (or removes a newly created one); a
lost confirmation is reported as ``effect_unknown``.

Marketplace import extends the same ledger with a deterministic draft target
and a per-operation lock. Draft generation is side-effect free, source usage is
incremented durably once, and the audit receipt is committed last so a retry
can replay an exact applied state or report an explicit unknown outcome.
"""
from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import logging
import os
import re
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.auth import SECRET_KEY
from core.models import AuditEventType, AuditLog, SecurityLevel, User, UserRole
from core.personal_scope import resolve_tenant_id, resolve_workspace_id
from core.security.rbac import role_level
from core.workflow_template_system import (
    TemplateParameter,
    TemplateStep,
    WorkflowTemplate,
    WorkflowTemplateManager,
)

logger = logging.getLogger(__name__)

REVIEW_SCHEMA = "atom-workflow-template-decision-1"
_OPERATION_PREFIX = "workflow-template"
_SAFE_OPERATION_RE = re.compile(r"^[A-Za-z0-9:_-]{1,180}$")
_SAFE_TEMPLATE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_ACTION_CREATE = "workflow_template_created"
_ACTION_UPDATE = "workflow_template_updated"
_ACTION_IMPORT = "workflow_template_imported"
_ALLOWED_UPDATE_FIELDS = ("name", "description", "steps", "inputs", "tags")

# Usage/rating bookkeeping is deliberately excluded when binding the imported
# source material. A concurrent *distinct* import legitimately increments the
# same source; that must not make this import look stale.
_IMPORT_VOLATILE_FIELDS = frozenset(
    {"usage_count", "updated_at", "rating", "review_count"})


def _fingerprint(*parts: Any) -> str:
    message = "|".join(
        str(part if part is not None else "") for part in parts)
    return hmac.new(
        str(SECRET_KEY).encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), default=str)


def _operation_id(action: str, supplied: Optional[str]) -> str:
    supplied = str(supplied or "").strip()
    candidate = supplied or f"{_OPERATION_PREFIX}:{action}:{uuid.uuid4().hex}"
    prefix = f"{_OPERATION_PREFIX}:{action}:"
    if not candidate.startswith(prefix):
        candidate = f"{prefix}{candidate}"
    if not _SAFE_OPERATION_RE.fullmatch(candidate):
        raise ValueError("operation_id is malformed")
    return candidate


def _refused(
    message: str, *, http_status: int = 422,
    error_code: str = "VALIDATION_ERROR", field: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "status": "refused",
        "error": message,
        "error_code": error_code,
        "field": field,
        "http_status": int(http_status),
        "verification": {"status": "not_attempted", "effect": "none"},
    }


def _conflict(message: str, *, code: str = "STALE_TARGET") -> Dict[str, Any]:
    return {
        "status": "conflict",
        "error": message,
        "error_code": code,
        "http_status": 409,
        "verification": {"status": "refuted", "effect": "none"},
    }


def _not_applied(message: str) -> Dict[str, Any]:
    return {
        "status": "not_applied",
        "error": message,
        "error_code": "WORKFLOW_TEMPLATE_TRANSACTION_ROLLED_BACK",
        "http_status": 409,
        "verification": {
            "status": "refused",
            "effect": "none",
            "replay": "safe_after_refresh",
        },
    }


def _committed_unverified(
    operation_id: str, audit_state: Dict[str, Any], *, target_id: str,
) -> Dict[str, Any]:
    return {
        "status": "committed_unverified",
        "data": None,
        "message": (
            "The workflow-template decision committed but its audit/target "
            "readback did not verify. Reconcile the original operation."),
        "operation_id": operation_id,
        "audit_id": audit_state.get("audit_id"),
        "target_id": target_id,
        "verification": {
            "status": audit_state.get("status", "unavailable"),
            "effect": "committed",
            "replay": "do_not_repeat",
            "audit_id": audit_state.get("audit_id"),
        },
    }


def _effect_unknown(operation_id: str, target_id: str) -> Dict[str, Any]:
    return {
        "status": "effect_unknown",
        "data": None,
        "message": (
            "The workflow-template decision may have committed, but "
            "confirmation was lost. Reconcile the original operation; do not "
            "repeat it blindly."),
        "operation_id": operation_id,
        "audit_id": None,
        "target_id": target_id,
        "verification": {
            "status": "unavailable",
            "effect": "unknown",
            "replay": "do_not_repeat",
            "error": "COMMIT_OUTCOME_UNKNOWN",
        },
    }


def _with_receipt(
    data: Dict[str, Any], *, operation_id: str, audit_id: Optional[str],
    verification_status: str = "verified",
    effect: str = "committed",
    replay: Optional[str] = None,
) -> Dict[str, Any]:
    result = dict(data)
    verification = {
        "status": verification_status,
        "effect": effect,
        "audit_id": audit_id,
    }
    if replay:
        verification["replay"] = replay
    result["verification"] = verification
    result["operation_id"] = operation_id
    result["audit_id"] = audit_id
    return result


def _no_change(data: Dict[str, Any], message: str) -> Dict[str, Any]:
    result = dict(data)
    result["verification"] = {"status": "no_change", "effect": "none"}
    return {"status": "no_change", "data": result, "message": message}


def _fresh_session(db: Session) -> Session:
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=db.get_bind())()


def _actor_refusal(actor: Dict[str, Any]) -> Dict[str, Any]:
    return _refused(
        str(actor.get("message") or "WORKFLOW_MANAGE authority is required"),
        http_status=int(actor.get("http_status") or 403),
        error_code=str(actor.get("error_code") or "AUTHORITY_REQUIRED"),
    )


def _resolve_actor(db: Session, actor: Any) -> Dict[str, Any]:
    actor_id = str(getattr(actor, "id", "") or "")
    if not actor_id:
        return {
            "ok": False, "http_status": 401,
            "error_code": "UNAUTHENTICATED",
            "message": "Authentication required",
        }
    try:
        with _fresh_session(db) as fresh:
            row = fresh.query(User).filter(User.id == actor_id).first()
            if row is None:
                return {
                    "ok": False, "http_status": 401,
                    "error_code": "UNAUTHENTICATED",
                    "message": "Authentication required",
                }
            if not bool(row.is_active) or str(row.status or "") != "active":
                return {
                    "ok": False, "http_status": 403,
                    "error_code": "ACCOUNT_INACTIVE",
                    "message": (
                        "This account is not active; refresh and sign in "
                        "again"),
                }
            if role_level(row.role) < role_level(UserRole.TEAM_LEAD):
                return {
                    "ok": False, "http_status": 403,
                    "error_code": "AUTHORITY_REQUIRED",
                    "message": "WORKFLOW_MANAGE authority is required",
                }
            return {
                "ok": True,
                "id": actor_id,
                "email": str(row.email or ""),
                "role": str(row.role or ""),
                "status": str(row.status or ""),
                "is_active": bool(row.is_active),
                "tenant_id": str(resolve_tenant_id(row)),
                "raw_tenant_id": row.tenant_id,
                "workspace_id": str(resolve_workspace_id(row)),
            }
    except Exception as exc:  # noqa: BLE001 — unreadable authority fails closed
        logger.warning(
            "workflow-template authority read failed: actor=%s error_class=%s",
            actor_id, type(exc).__name__)
        return {
            "ok": False, "http_status": 503,
            "error_code": "AUTHORITY_UNAVAILABLE",
            "message": "Authorization could not be confirmed; retry",
        }


def _exact(column, value: Any):
    return column.is_(None) if value is None else column == value


def _claim_actor(db: Session, actor: Dict[str, Any]) -> bool:
    result = db.execute(
        update(User)
        .where(
            User.id == actor["id"],
            User.is_active.is_(True),
            User.status == actor["status"],
            User.role == actor["role"],
            _exact(User.tenant_id, actor["raw_tenant_id"]),
        )
        .values(updated_at=User.updated_at)
    )
    return result.rowcount == 1


# ---------------------------------------------------------------------------
# Template material / filesystem primitives
# ---------------------------------------------------------------------------

def _template_dir(manager: WorkflowTemplateManager) -> Path:
    return Path(getattr(manager, "template_dir", "workflow_templates"))


def _safe_template_id(template_id: str) -> Optional[str]:
    value = str(template_id or "").strip()
    if not _SAFE_TEMPLATE_ID_RE.fullmatch(value):
        return None
    return value


def _template_path(directory: Path, template_id: str) -> Optional[Path]:
    safe = _safe_template_id(template_id)
    if safe is None:
        return None
    return directory / f"{safe}.json"


def _template_payload(template: WorkflowTemplate) -> Dict[str, Any]:
    return template.model_dump(mode="json")


def _stable_payload(template: WorkflowTemplate) -> Dict[str, Any]:
    """Canonical payload after nested validators have been applied twice.

    ``WorkflowTemplate`` accepts nested step/parameter dicts, and a nested
    ``TemplateParameter`` label default is materialized only on the second
    parse. Stabilizing here makes the written file, prior digest and read-back
    digest describe the same material.
    """
    first = _template_payload(template)
    return _template_payload(
        WorkflowTemplate(**json.loads(json.dumps(first, default=str))))


def _payload_digest(payload: Dict[str, Any]) -> str:
    return _fingerprint("workflow-template-payload", _canonical(payload))


def _template_bytes(payload: Dict[str, Any]) -> bytes:
    return (json.dumps(payload, indent=2, default=str) + "\n").encode(
        "utf-8")


def _read_payload(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if path is None or not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            return None
        return data
    except Exception:  # noqa: BLE001 — unreadable is not a valid payload
        return None


def _read_template_payload(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    data = _read_payload(path)
    if data is None:
        return None
    try:
        return _stable_payload(WorkflowTemplate(**data))
    except Exception:  # noqa: BLE001 — unreadable is not a valid template
        return None


@contextmanager
def _template_lock(directory: Path, template_id: str):
    directory.mkdir(parents=True, exist_ok=True)
    lock_path = directory / f".{template_id}.lock"
    with lock_path.open("a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _atomic_replace(path: Path, data: bytes) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def _atomic_create(path: Path, data: bytes) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temp, path)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def _restore_file(path: Optional[Path], prior_bytes: Optional[bytes]) -> bool:
    if path is None:
        return False
    try:
        if prior_bytes is None:
            if path.exists():
                path.unlink()
            return True
        _atomic_replace(path, prior_bytes)
        return True
    except Exception as exc:  # noqa: BLE001 — restoration is best effort
        logger.error(
            "workflow-template restore failed: path=%s error_class=%s",
            path.name if path else "", type(exc).__name__)
        return False


def _current_template(
    directory: Path, template_id: str,
) -> Optional[WorkflowTemplate]:
    manager = WorkflowTemplateManager(template_dir=str(directory))
    return manager.get_template(template_id)


def _current_status(directory: Path, template_id: str) -> str:
    payload = _read_template_payload(
        _template_path(directory, template_id))
    if payload is None:
        return "missing"
    return str(payload.get("updated_at") or "present")


def _normalize_steps(steps: Optional[list]) -> list:
    normalized = []
    for index, step in enumerate(steps or []):
        if not isinstance(step, dict):
            continue
        value = dict(step)
        if "step_id" not in value and "id" in value:
            value["step_id"] = value["id"]
        normalized.append(value)
    return normalized


def _normalize_inputs(inputs: Optional[list]) -> list:
    return [dict(item) for item in (inputs or []) if isinstance(item, dict)]


def _apply_updates(
    template: WorkflowTemplate, updates: Dict[str, Any],
) -> WorkflowTemplate:
    updated = template.model_copy(deep=True)
    for field in _ALLOWED_UPDATE_FIELDS:
        if field not in updates or updates[field] is None:
            continue
        value = updates[field]
        if field == "steps":
            updated.steps = [
                TemplateStep(**step) for step in _normalize_steps(value)
            ]
        elif field == "inputs":
            updated.inputs = [
                TemplateParameter(**item) for item in _normalize_inputs(value)
            ]
        else:
            setattr(updated, field, value)
    updated.calculate_estimated_duration()
    return updated


def _build_template(payload: Dict[str, Any]) -> WorkflowTemplate:
    template = WorkflowTemplate(
        name=str(payload.get("name") or ""),
        description=str(payload.get("description") or ""),
        category=payload.get("category") or "automation",
        complexity=payload.get("complexity") or "intermediate",
        tags=list(payload.get("tags") or []),
        steps=list(payload.get("steps") or []),
    )
    template.calculate_estimated_duration()
    return template


def build_imported_template_payload(
    *, template: WorkflowTemplate, workflow_name: str,
    author_email: Optional[str], workflow_definition: Dict[str, Any],
    template_id: str,
) -> Dict[str, Any]:
    """Assemble the persisted draft payload shared by import paths.

    The legacy low-level helper and the verified import decision must produce
    identical template material: source steps (with ``input_parameters``
    remapped to ``parameters``), declared inputs, action bindings and the
    private/imported tag contract.
    """
    steps = []
    for step in workflow_definition.get("steps", []) or []:
        try:
            materialised = dict(step)
        except (TypeError, ValueError):
            continue
        params = materialised.pop("input_parameters", None)
        if params is not None:
            materialised["parameters"] = params
        steps.append(materialised)

    def _enum_value(value: Any) -> str:
        return value.value if hasattr(value, "value") else str(value)

    return {
        "template_id": str(template_id),
        "name": workflow_name,
        "description": template.description,
        "category": _enum_value(template.category),
        "complexity": _enum_value(template.complexity),
        "tags": ["imported"] + list(template.tags or []),
        "author": author_email or "import",
        "is_public": False,
        "steps": steps,
        "inputs": [
            item.model_dump() if hasattr(item, "model_dump") else dict(item)
            for item in (template.inputs or [])
        ],
    }


def _import_material(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {
        key: value for key, value in payload.items()
        if key not in _IMPORT_VOLATILE_FIELDS and key != "created_at"
    }


def _import_material_digest(payload: Dict[str, Any]) -> str:
    return _fingerprint(
        "workflow-template-import-material", _canonical(_import_material(payload)))


def _derive_import_target(operation_id: str) -> str:
    digest = _fingerprint(
        "workflow-template-import-target", operation_id)
    return f"template_import_{digest[:32]}"


def _import_usage_verified(
    directory: Path, expected: Dict[str, Any],
) -> bool:
    """Verify the source usage effect recorded by the import audit row.

    ``usage_count`` is monotonic, so a readback at or above the audited
    post-count proves this operation's increment is still represented. Other
    writers can legitimately raise it further afterwards.
    """
    source_id = expected.get("source_template_id")
    usage_after = expected.get("usage_after")
    if not isinstance(source_id, str) or type(usage_after) is not int:
        return False
    canonical_path = _template_path(directory, source_id)
    if canonical_path is None:
        return False
    source_filename = expected.get("source_filename")
    if source_filename is None:
        # Older audit rows have no filename binding; use the canonical path.
        source_path = canonical_path
    else:
        if (not isinstance(source_filename, str)
                or not source_filename.endswith(".json")
                or Path(source_filename).name != source_filename):
            return False
        source_path = canonical_path.with_name(source_filename)
    payload = _read_template_payload(source_path)
    if payload is None:
        return False
    if str(payload.get("template_id") or "") != source_id:
        return False
    try:
        return int(payload.get("usage_count") or 0) >= usage_after
    except (TypeError, ValueError):
        return False


def _write_source_usage(
    path: Path, raw_source: Dict[str, Any], usage_after: int,
) -> tuple:
    """Durably apply the single usage increment for an import operation.

    The normal existing readers read ``usage_count`` from the template JSON
    file, so the increment must stay file-backed. ``_atomic_replace`` keeps
    the old payload intact if the write is interrupted.

    Deliberate limitation: other callers still use
    ``WorkflowTemplateManager.record_template_usage`` (unlocked, non-atomic
    ``_save_template``), so a concurrent execution can still lose/overwrite
    this increment. Making that globally exact requires moving those callers
    onto this locked primitive (a change to ``workflow_template_system.py``).
    """
    updated_at = datetime.now()
    updated_payload = {
        **raw_source,
        "usage_count": int(usage_after),
        "updated_at": updated_at.isoformat(),
    }
    _atomic_replace(path, _template_bytes(updated_payload))
    return updated_payload, updated_at


def _sync_manager_usage(
    manager: WorkflowTemplateManager, source_id: str, path: Path,
    usage_after: int, updated_at: Any,
) -> None:
    """Keep the request-scoped manager coherent with the durable increment."""
    try:
        live = manager.get_template(source_id)
        if live is not None:
            live.usage_count = int(usage_after)
            live.updated_at = updated_at
            manager.template_files[source_id] = path
    except Exception:  # noqa: BLE001 — cache sync must not undo a committed write
        logger.warning(
            "workflow-template import manager cache sync failed: source=%s",
            source_id)


def _sync_manager_draft(
    manager: WorkflowTemplateManager, payload: Dict[str, Any],
) -> None:
    """Make a just-committed draft visible to the request-scoped manager."""
    try:
        draft = WorkflowTemplate(
            **json.loads(json.dumps(payload, default=str)))
        is_new = draft.template_id not in manager.templates
        manager.templates[draft.template_id] = draft
        manager.marketplace.templates[draft.template_id] = draft
        path = _template_path(_template_dir(manager), draft.template_id)
        if path is not None:
            manager.template_files[draft.template_id] = path
        if is_new:
            manager._update_indexes(draft)
    except Exception:  # noqa: BLE001 — cache sync must not undo a committed write
        logger.warning(
            "workflow-template import manager draft sync failed: target=%s",
            payload.get("template_id"))


def _enrich_import_result(
    result: Dict[str, Any], directory: Path,
) -> Dict[str, Any]:
    data = result.get("data")
    if not isinstance(data, dict):
        return result
    target_id = data.get("template_id") or data.get("workflow_id")
    if not target_id:
        return result
    payload = _read_template_payload(
        _template_path(directory, str(target_id)))
    if payload is not None:
        data.setdefault("workflow_id", target_id)
        data.setdefault("workflow_name", payload.get("name"))
    data.setdefault("editor_url", f"/workflows/editor/{target_id}")
    return result


# ---------------------------------------------------------------------------
# Audit ledger
# ---------------------------------------------------------------------------

def _audit_expected(
    *, operation_id: str, action: str, template_id: str,
    prior_digest: str, result_digest: str, request_digest: str,
    actor: Dict[str, Any],
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    expected = {
        "operation_id": str(operation_id),
        "schema": REVIEW_SCHEMA,
        "action": str(action),
        "event_type": AuditEventType.UPDATE.value,
        "target_id": str(template_id),
        "prior_digest": str(prior_digest),
        "result_digest": str(result_digest),
        "request_digest": str(request_digest),
        "actor_id": actor["id"],
        "actor_role": actor["role"],
        "tenant_id": actor["tenant_id"],
        "resource": f"workflow_template:{template_id}",
    }
    if extra:
        expected.update(extra)
    return expected


def _audit_row(
    *, expected: Dict[str, Any], actor: Dict[str, Any],
) -> AuditLog:
    metadata = {
        "schema": expected["schema"],
        "operation_id": expected["operation_id"],
        "action": expected["action"],
        "event_type": expected["event_type"],
        "target_id": expected["target_id"],
        "prior_digest": expected["prior_digest"],
        "result_digest": expected["result_digest"],
        "request_digest": expected["request_digest"],
        "actor_id": expected["actor_id"],
        "actor_role": expected["actor_role"],
        "tenant_id": expected["tenant_id"],
    }
    # Import decisions additionally bind the source id and usage transition.
    # Only identifiers/digests/counters are stored; never template content.
    for key in ("source_template_id", "source_result_digest", "source_filename"):
        if key in expected:
            metadata[key] = expected[key]
    for key in ("usage_before", "usage_after"):
        if key in expected:
            metadata[key] = int(expected[key])
    return AuditLog(
        id=expected["operation_id"],
        event_type=expected["event_type"],
        security_level=SecurityLevel.HIGH.value,
        threat_level="none",
        user_id=expected["actor_id"],
        user_email=actor["email"],
        tenant_id=expected["tenant_id"],
        workspace_id=actor["workspace_id"],
        resource=expected["resource"],
        action=expected["action"],
        description="Workflow-template decision recorded",
        metadata_json=json.dumps(metadata, sort_keys=True),
        success=True,
    )


def _verify_audit(db: Session, expected: Dict[str, Any]) -> Dict[str, Any]:
    audit_id = expected["operation_id"]
    try:
        with _fresh_session(db) as fresh:
            row = fresh.query(AuditLog).filter(
                AuditLog.id == audit_id).first()
            if row is None:
                return {"status": "unavailable", "audit_id": audit_id}
            if str(row.event_type or "") != expected["event_type"]:
                return {"status": "refuted", "audit_id": audit_id}
            if str(row.action or "") != expected["action"]:
                return {"status": "refuted", "audit_id": audit_id}
            if str(row.user_id or "") != expected["actor_id"]:
                return {"status": "refuted", "audit_id": audit_id}
            if str(row.tenant_id or "") != expected["tenant_id"]:
                return {"status": "refuted", "audit_id": audit_id}
            if str(row.resource or "") != expected["resource"]:
                return {"status": "refuted", "audit_id": audit_id}
            if row.success is not True:
                return {"status": "refuted", "audit_id": audit_id}
            if str(row.security_level or "") != SecurityLevel.HIGH.value:
                return {"status": "refuted", "audit_id": audit_id}
            try:
                metadata = json.loads(row.metadata_json or "{}")
            except (TypeError, ValueError):
                return {"status": "unavailable", "audit_id": audit_id}
            if not isinstance(metadata, dict):
                return {"status": "unavailable", "audit_id": audit_id}
            string_fields = (
                "schema", "operation_id", "action", "event_type",
                "target_id", "prior_digest", "result_digest",
                "request_digest", "actor_id", "actor_role", "tenant_id",
            )
            for key in string_fields:
                if key not in metadata:
                    return {"status": "unavailable", "audit_id": audit_id}
                if not isinstance(metadata[key], str):
                    return {"status": "refuted", "audit_id": audit_id}
                if metadata[key] != expected[key]:
                    return {"status": "refuted", "audit_id": audit_id}
            for key in ("source_template_id", "source_result_digest", "source_filename"):
                if key not in expected:
                    continue
                if key not in metadata:
                    return {"status": "unavailable", "audit_id": audit_id}
                if not isinstance(metadata[key], str):
                    return {"status": "refuted", "audit_id": audit_id}
                if metadata[key] != expected[key]:
                    return {"status": "refuted", "audit_id": audit_id}
            for key in ("usage_before", "usage_after"):
                if key not in expected:
                    continue
                if key not in metadata:
                    return {"status": "unavailable", "audit_id": audit_id}
                if type(metadata[key]) is not int:
                    return {"status": "refuted", "audit_id": audit_id}
                if metadata[key] != expected[key]:
                    return {"status": "refuted", "audit_id": audit_id}
            return {"status": "verified", "audit_id": audit_id}
    except Exception as exc:  # noqa: BLE001 — unreadable is not verified
        logger.warning(
            "workflow-template audit read-back failed: operation_id=%s "
            "error_class=%s", audit_id, type(exc).__name__)
        return {"status": "unavailable", "audit_id": audit_id}


def _expected_from_metadata(
    metadata: Dict[str, Any], *, operation_id: str,
) -> Dict[str, Any]:
    expected = {
        "operation_id": str(operation_id),
        "schema": metadata.get("schema"),
        "action": metadata.get("action"),
        "event_type": metadata.get("event_type"),
        "target_id": metadata.get("target_id"),
        "prior_digest": metadata.get("prior_digest"),
        "result_digest": metadata.get("result_digest"),
        "request_digest": metadata.get("request_digest"),
        "actor_id": metadata.get("actor_id"),
        "actor_role": metadata.get("actor_role"),
        "tenant_id": metadata.get("tenant_id"),
        "resource": f"workflow_template:{metadata.get('target_id')}",
    }
    for key in ("source_template_id", "source_result_digest", "source_filename",
                "usage_before", "usage_after"):
        if key in metadata:
            expected[key] = metadata[key]
    return expected


def _replay(
    db: Session, operation_id: str, expected: Dict[str, Any],
    *, authority: Dict[str, Any], directory: Path,
    extra_check: Optional[Callable[[Dict[str, Any]], bool]] = None,
) -> Optional[Dict[str, Any]]:
    try:
        with _fresh_session(db) as fresh:
            row = fresh.query(AuditLog).filter(
                AuditLog.id == str(operation_id)).first()
            if row is None:
                return None
            try:
                metadata = json.loads(row.metadata_json or "{}")
            except (TypeError, ValueError):
                metadata = None
            if not isinstance(metadata, dict):
                return _committed_unverified(
                    operation_id, {"status": "unavailable"},
                    target_id=str(expected.get("target_id") or ""))
            expected_target = expected.get("target_id")
            if (
                metadata.get("schema") != expected["schema"]
                or metadata.get("action") != expected["action"]
                or metadata.get("event_type") != expected["event_type"]
                or (
                    expected_target is not None
                    and metadata.get("target_id") != expected_target
                )
                or metadata.get("request_digest")
                != expected["request_digest"]
                or metadata.get("actor_id") != expected["actor_id"]
                or metadata.get("actor_role") != authority["role"]
                or metadata.get("tenant_id") != authority["tenant_id"]
            ):
                return _conflict(
                    "operation_id is bound to a different decision or "
                    "changed authority",
                    code="OPERATION_CONFLICT")
            audit_expected = _expected_from_metadata(
                metadata, operation_id=operation_id)
            audit_state = _verify_audit(db, audit_expected)
            payload = _read_template_payload(
                _template_path(directory, audit_expected["target_id"]))
            target_ok = (
                payload is not None
                and _payload_digest(payload)
                == audit_expected["result_digest"]
            )
            data: Dict[str, Any] = {
                "template_id": audit_expected["target_id"],
            }
            if audit_expected["action"] == _ACTION_UPDATE and payload:
                data["template"] = payload
            if audit_state["status"] == "verified" and not target_ok:
                audit_state = {
                    "status": "refuted",
                    "audit_id": audit_expected["operation_id"],
                }
            if audit_state["status"] == "verified" and target_ok:
                if extra_check is not None:
                    try:
                        extra_ok = bool(extra_check(audit_expected))
                    except Exception:  # noqa: BLE001 — unreadable is not verified
                        extra_ok = False
                    if not extra_ok:
                        # The audited decision exists but one of its
                        # additional durable effects cannot be re-verified.
                        return _committed_unverified(
                            operation_id,
                            {"status": "refuted",
                             "audit_id": audit_expected["operation_id"]},
                            target_id=audit_expected["target_id"])
                return {
                    "status": "already_applied",
                    "data": _with_receipt(
                        data, operation_id=operation_id,
                        audit_id=audit_expected["operation_id"],
                        verification_status="already_applied",
                        replay="do_not_repeat"),
                    "message": "This workflow-template decision was already "
                               "applied.",
                    "operation_id": operation_id,
                    "audit_id": audit_expected["operation_id"],
                    "target_id": audit_expected["target_id"],
                }
            return _committed_unverified(
                operation_id, audit_state,
                target_id=audit_expected["target_id"])
    except Exception as exc:  # noqa: BLE001 — unreadable is not verified
        logger.warning(
            "workflow-template replay read failed: operation_id=%s "
            "error_class=%s", operation_id, type(exc).__name__)
        return _committed_unverified(
            operation_id, {"status": "unavailable"},
            target_id=str(expected.get("target_id") or ""))


def _commit_and_verify(
    db: Session, *, expected: Dict[str, Any], audit_row: AuditLog,
    target_check: Callable[[], bool], success_data: Dict[str, Any],
    authority: Dict[str, Any], directory: Path,
    path: Optional[Path], prior_bytes: Optional[bytes],
    created: bool,
) -> Dict[str, Any]:
    operation_id = expected["operation_id"]
    target_id = expected["target_id"]
    try:
        db.add(audit_row)
        db.commit()
    except IntegrityError:
        db.rollback()
        replay = _replay(
            db, operation_id, expected, authority=authority,
            directory=directory)
        if replay is not None and replay.get("status") == "already_applied":
            return replay
        restored = _restore_file(path, None if created else prior_bytes)
        if replay is not None:
            return replay
        if restored:
            return _not_applied(
                "The workflow-template decision was rolled back; the prior "
                "template was restored")
        return _effect_unknown(operation_id, target_id)
    except Exception as exc:  # noqa: BLE001 — commit outcome unknown
        db.rollback()
        logger.error(
            "workflow-template decision outcome unknown: operation_id=%s "
            "target=%s error_class=%s", operation_id, target_id,
            type(exc).__name__)
        return _effect_unknown(operation_id, target_id)

    audit_state = _verify_audit(db, expected)
    try:
        target_ok = bool(target_check())
    except Exception:  # noqa: BLE001 — unreadable is not verified
        target_ok = False
    if audit_state["status"] == "verified" and not target_ok:
        audit_state = {"status": "refuted", "audit_id": operation_id}
    if audit_state["status"] == "verified" and target_ok:
        return {
            "status": "verified",
            "data": _with_receipt(
                success_data, operation_id=operation_id,
                audit_id=operation_id),
            "message": "Workflow-template decision committed and verified.",
            "operation_id": operation_id,
            "audit_id": operation_id,
            "target_id": target_id,
        }
    return _committed_unverified(
        operation_id, audit_state, target_id=target_id)


def _commit_import_and_verify(
    db: Session, *, expected: Dict[str, Any], audit_row: AuditLog,
    directory: Path, target_id: str, path: Optional[Path],
    result_digest: str, success_data: Dict[str, Any],
    authority: Dict[str, Any],
) -> Dict[str, Any]:
    """Commit the import receipt last, then verify all three durable effects.

    Ordering is deliberate: draft file -> source usage file -> audit row. The
    audit row is the operation's only unambiguous "applied" marker. If its
    commit outcome is lost, the caller reports ``effect_unknown`` and the
    deterministic target prevents another draft or another usage increment on
    retry.
    """
    operation_id = expected["operation_id"]
    try:
        db.add(audit_row)
        db.commit()
    except IntegrityError:
        db.rollback()
        replay = _replay(
            db, operation_id, expected, authority=authority,
            directory=directory,
            extra_check=lambda exp: _import_usage_verified(directory, exp))
        if replay is not None and replay.get("status") in (
                "already_applied", "committed_unverified"):
            return _enrich_import_result(replay, directory)
        # A receipt already exists but is bound differently. Draft/usage
        # effects may already have happened; never claim they did not.
        return _effect_unknown(operation_id, target_id)
    except Exception as exc:  # noqa: BLE001 — commit outcome unknown
        db.rollback()
        logger.error(
            "workflow-template import outcome unknown: operation_id=%s "
            "target=%s error_class=%s", operation_id, target_id,
            type(exc).__name__)
        return _effect_unknown(operation_id, target_id)

    audit_state = _verify_audit(db, expected)
    try:
        draft_payload = _read_template_payload(path)
        draft_ok = (
            draft_payload is not None
            and _payload_digest(draft_payload) == result_digest)
    except Exception:  # noqa: BLE001 — unreadable is not verified
        draft_ok = False
    try:
        usage_ok = _import_usage_verified(directory, expected)
    except Exception:  # noqa: BLE001 — unreadable is not verified
        usage_ok = False
    if audit_state["status"] == "verified" and draft_ok and usage_ok:
        return {
            "status": "verified",
            "data": _with_receipt(
                success_data, operation_id=operation_id,
                audit_id=operation_id),
            "message": (
                "Workflow-template import committed and verified."),
            "operation_id": operation_id,
            "audit_id": operation_id,
            "target_id": target_id,
        }
    if audit_state["status"] == "verified":
        audit_state = {"status": "refuted", "audit_id": operation_id}
    return _committed_unverified(
        operation_id, audit_state, target_id=target_id)


# ---------------------------------------------------------------------------
# Public decisions
# ---------------------------------------------------------------------------

def create_template(
    db: Session, *, actor: Any, payload: Dict[str, Any],
    operation_id: Optional[str] = None,
    manager: Optional[WorkflowTemplateManager] = None,
) -> Dict[str, Any]:
    authority = _resolve_actor(db, actor)
    if not authority.get("ok"):
        return _actor_refusal(authority)
    try:
        operation_id = _operation_id("create", operation_id)
    except ValueError as exc:
        return _refused(str(exc), field="operation_id")

    if manager is None:
        manager = WorkflowTemplateManager()
    directory = _template_dir(manager)
    request_digest = _fingerprint(
        "workflow-template-request", "create", _canonical(payload))
    expected_base = {
        "operation_id": operation_id,
        "schema": REVIEW_SCHEMA,
        "action": _ACTION_CREATE,
        "event_type": AuditEventType.UPDATE.value,
        "request_digest": request_digest,
        "actor_id": authority["id"],
    }
    replay = _replay(
        db, operation_id, expected_base, authority=authority,
        directory=directory)
    if replay is not None:
        return replay

    try:
        template = _build_template(payload)
    except Exception as exc:  # noqa: BLE001 — invalid input is not a write
        logger.warning(
            "workflow-template create validation failed: %s",
            type(exc).__name__)
        return _refused(
            "Invalid workflow template", error_code="VALIDATION_ERROR")

    template_id = _safe_template_id(template.template_id)
    if template_id is None:
        return _refused(
            "template_id is malformed", field="template_id",
            error_code="VALIDATION_ERROR")
    path = _template_path(directory, template_id)
    result_payload = _stable_payload(template)
    result_digest = _payload_digest(result_payload)

    expected = _audit_expected(
        operation_id=operation_id, action=_ACTION_CREATE,
        template_id=template_id, prior_digest="",
        result_digest=result_digest, request_digest=request_digest,
        actor=authority)

    try:
        with _template_lock(directory, template_id):
            if path is not None and path.exists():
                db.rollback()
                return _conflict(
                    "A template with this id already exists",
                    code="TEMPLATE_EXISTS")
            if not _claim_actor(db, authority):
                db.rollback()
                return _conflict(
                    "workflow authority changed; refresh and retry",
                    code="AUTHORITY_CHANGED")
            try:
                _atomic_create(path, _template_bytes(result_payload))
            except FileExistsError:
                db.rollback()
                return _conflict(
                    "A template with this id already exists",
                    code="TEMPLATE_EXISTS")
            except Exception as exc:  # noqa: BLE001 — no file effect
                db.rollback()
                logger.error(
                    "workflow-template create write failed: target=%s "
                    "error_class=%s", template_id, type(exc).__name__)
                return _not_applied(
                    "The workflow template could not be created; no effect "
                    "was committed")
    except Exception as exc:  # noqa: BLE001 — lock or directory failure
        db.rollback()
        logger.error(
            "workflow-template create lock failed: target=%s error_class=%s",
            template_id, type(exc).__name__)
        return _not_applied(
            "The workflow template could not be created; no effect was "
            "committed")

    audit_row = _audit_row(expected=expected, actor=authority)
    return _commit_and_verify(
        db, expected=expected, audit_row=audit_row,
        target_check=lambda: (
            (now := _read_template_payload(path)) is not None
            and _payload_digest(now) == result_digest),
        success_data={"template_id": template_id},
        authority=authority, directory=directory, path=path,
        prior_bytes=None, created=True)


def update_template(
    db: Session, *, actor: Any, template_id: str,
    updates: Dict[str, Any], operation_id: Optional[str] = None,
    manager: Optional[WorkflowTemplateManager] = None,
) -> Dict[str, Any]:
    authority = _resolve_actor(db, actor)
    if not authority.get("ok"):
        return _actor_refusal(authority)
    safe_id = _safe_template_id(template_id)
    if safe_id is None:
        return _refused(
            f"Template not found: {template_id}", http_status=404,
            error_code="NOT_FOUND")
    try:
        operation_id = _operation_id("update", operation_id)
    except ValueError as exc:
        return _refused(str(exc), field="operation_id")

    normalized_updates = {
        key: value for key, value in (updates or {}).items()
        if key in _ALLOWED_UPDATE_FIELDS and value is not None
    }
    if not normalized_updates:
        return _refused("No updates provided", field="updates")

    if manager is None:
        manager = WorkflowTemplateManager()
    directory = _template_dir(manager)
    template = _current_template(directory, safe_id)
    if template is None:
        return _refused(
            f"Template not found: {template_id}", http_status=404,
            error_code="NOT_FOUND")

    prior_payload = _stable_payload(template)
    prior_digest = _payload_digest(prior_payload)
    request_digest = _fingerprint(
        "workflow-template-request", "update", safe_id,
        _canonical(normalized_updates))
    expected_base = {
        "operation_id": operation_id,
        "schema": REVIEW_SCHEMA,
        "action": _ACTION_UPDATE,
        "event_type": AuditEventType.UPDATE.value,
        "target_id": safe_id,
        "request_digest": request_digest,
        "actor_id": authority["id"],
    }
    replay = _replay(
        db, operation_id, expected_base, authority=authority,
        directory=directory)
    if replay is not None:
        return replay

    try:
        updated = _apply_updates(template, normalized_updates)
    except Exception as exc:  # noqa: BLE001 — invalid input is not a write
        logger.warning(
            "workflow-template update validation failed: %s",
            type(exc).__name__)
        return _refused(
            "Invalid workflow template update", error_code="VALIDATION_ERROR")
    changed_payload = _stable_payload(updated)
    if _canonical(changed_payload) == _canonical(prior_payload):
        return _no_change(
            {"template_id": safe_id, "template": prior_payload},
            "Workflow template already matches the request")

    updated.updated_at = datetime.now()
    result_payload = _stable_payload(updated)
    result_digest = _payload_digest(result_payload)

    expected = _audit_expected(
        operation_id=operation_id, action=_ACTION_UPDATE,
        template_id=safe_id, prior_digest=prior_digest,
        result_digest=result_digest, request_digest=request_digest,
        actor=authority)

    path = _template_path(directory, safe_id)
    prior_bytes = None
    if path is not None and path.exists():
        try:
            prior_bytes = path.read_bytes()
        except Exception:  # noqa: BLE001 — cannot bind exact prior bytes
            return _not_applied(
                "The workflow template could not be read; no effect was "
                "committed")

    try:
        with _template_lock(directory, safe_id):
            current = _current_template(directory, safe_id)
            if current is None:
                db.rollback()
                return _refused(
                    f"Template not found: {template_id}", http_status=404,
                    error_code="NOT_FOUND")
            current_payload = _stable_payload(current)
            if _canonical(current_payload) != _canonical(prior_payload):
                db.rollback()
                return _conflict(
                    "workflow template changed; refresh and retry",
                    code="STALE_TARGET")
            if not _claim_actor(db, authority):
                db.rollback()
                return _conflict(
                    "workflow authority changed; refresh and retry",
                    code="AUTHORITY_CHANGED")
            try:
                _atomic_replace(path, _template_bytes(result_payload))
            except Exception as exc:  # noqa: BLE001 — no file effect
                db.rollback()
                logger.error(
                    "workflow-template update write failed: target=%s "
                    "error_class=%s", safe_id, type(exc).__name__)
                return _not_applied(
                    "The workflow template could not be updated; no effect "
                    "was committed")
    except Exception as exc:  # noqa: BLE001 — lock or directory failure
        db.rollback()
        logger.error(
            "workflow-template update lock failed: target=%s error_class=%s",
            safe_id, type(exc).__name__)
        return _not_applied(
            "The workflow template could not be updated; no effect was "
            "committed")

    audit_row = _audit_row(expected=expected, actor=authority)
    return _commit_and_verify(
        db, expected=expected, audit_row=audit_row,
        target_check=lambda: (
            (now := _read_template_payload(path)) is not None
            and _payload_digest(now) == result_digest),
        success_data={"template_id": safe_id, "template": result_payload},
        authority=authority, directory=directory, path=path,
        prior_bytes=prior_bytes, created=False)


def import_template(
    db: Session, *, actor: Any, template_id: str, workflow_name: str,
    template_parameters: Optional[Dict[str, Any]] = None,
    author_email: Optional[str] = None,
    operation_id: Optional[str] = None,
    manager: Optional[WorkflowTemplateManager] = None,
) -> Dict[str, Any]:
    """Import a marketplace template as one verified, idempotent draft.

    The operation is bound to a deterministic draft id and a per-operation
    file lock. All retries of the same ``operation_id`` therefore target the
    same draft and serialize across processes. The draft is generated with
    ``record_usage=False``; source usage is incremented once, durably, and the
    audit receipt is committed last. Success is only reported after fresh
    readback verifies the draft, the source usage transition and the audit row.
    """
    authority = _resolve_actor(db, actor)
    if not authority.get("ok"):
        return _actor_refusal(authority)
    try:
        operation_id = _operation_id("import", operation_id)
    except ValueError as exc:
        return _refused(str(exc), field="operation_id")

    source_id = _safe_template_id(template_id)
    if source_id is None:
        return _refused(
            f"Template not found: {template_id}", http_status=404,
            error_code="NOT_FOUND")

    if manager is None:
        manager = WorkflowTemplateManager()
    source = manager.get_template(source_id)
    if source is None:
        return _refused(
            f"Template not found: {template_id}", http_status=404,
            error_code="NOT_FOUND")
    directory = _template_dir(manager)

    try:
        source_payload = _stable_payload(source)
    except Exception as exc:  # noqa: BLE001 — invalid input is not a write
        logger.warning(
            "workflow-template import source validation failed: %s",
            type(exc).__name__)
        return _refused(
            "Invalid workflow template", error_code="VALIDATION_ERROR")
    prior_digest = _import_material_digest(source_payload)

    parameters = template_parameters if isinstance(
        template_parameters, dict) else {}
    request_digest = _fingerprint(
        "workflow-template-request", "import", source_id,
        _canonical(parameters))
    target_id = _derive_import_target(operation_id)
    expected_base = {
        "operation_id": operation_id,
        "schema": REVIEW_SCHEMA,
        "action": _ACTION_IMPORT,
        "event_type": AuditEventType.UPDATE.value,
        "target_id": target_id,
        "request_digest": request_digest,
        "actor_id": authority["id"],
    }
    replay = _replay(
        db, operation_id, expected_base, authority=authority,
        directory=directory,
        extra_check=lambda exp: _import_usage_verified(directory, exp))
    if replay is not None:
        return _enrich_import_result(replay, directory)

    try:
        generated = manager.create_workflow_from_template(
            template_id=source_id,
            workflow_name=workflow_name,
            template_parameters=parameters,
            require_all_inputs=False,
            selected_template=source,
            # Draft generation is side-effect free. Source usage is recorded
            # once, below, as part of the verified operation.
            record_usage=False,
        )
    except ValueError as exc:
        return _refused(
            str(exc), field="template_id", error_code="VALIDATION_ERROR")
    except Exception as exc:  # noqa: BLE001 — invalid input is not a write
        logger.warning(
            "workflow-template import generation failed: %s",
            type(exc).__name__)
        return _refused(
            "Invalid workflow template", error_code="VALIDATION_ERROR")

    try:
        payload = build_imported_template_payload(
            template=source,
            workflow_name=workflow_name,
            author_email=author_email,
            workflow_definition=generated.get("workflow_definition") or {},
            template_id=target_id,
        )
        imported = WorkflowTemplate(**payload)
        imported.calculate_estimated_duration()
        result_payload = _stable_payload(imported)
        result_digest = _payload_digest(result_payload)
    except Exception as exc:  # noqa: BLE001 — invalid input is not a write
        logger.warning(
            "workflow-template import payload validation failed: %s",
            type(exc).__name__)
        return _refused(
            "Invalid workflow template", error_code="VALIDATION_ERROR")

    path = _template_path(directory, target_id)
    if path is None:
        return _refused(
            "template_id is malformed", field="template_id",
            error_code="VALIDATION_ERROR")

    lock_key = "import_{}".format(
        _fingerprint("workflow-template-import-lock", operation_id)[:24])
    effects_started = False
    try:
        with _template_lock(directory, lock_key):
            # Re-check under the per-operation lock: a concurrent process may
            # have committed the receipt while this one was generating.
            replay = _replay(
                db, operation_id, expected_base, authority=authority,
                directory=directory,
                extra_check=lambda exp: _import_usage_verified(
                    directory, exp))
            if replay is not None:
                return _enrich_import_result(replay, directory)

            if path.exists():
                # Deterministic target with no receipt means an earlier
                # attempt was interrupted after writing the draft. Never
                # create another draft or increment usage again; report the
                # existing explicit unknown outcome.
                db.rollback()
                return _effect_unknown(operation_id, target_id)

            with _template_lock(directory, source_id):
                source_path = _template_path(directory, source_id)
                if source_path is None:
                    db.rollback()
                    return _refused(
                        f"Template not found: {template_id}",
                        http_status=404, error_code="NOT_FOUND")

                if not source_path.exists() and source_id in manager.template_files:
                    backing_path = Path(manager.template_files[source_id])
                    if (backing_path.parent.resolve() != directory.resolve()
                            or backing_path.suffix != ".json"):
                        db.rollback()
                        return _conflict(
                            "The source template changed; refresh and retry",
                            code="STALE_SOURCE")
                    source_path = directory / backing_path.name

                if source_path.exists():
                    raw_source = _read_payload(source_path)
                elif source_id in manager.template_files:
                    # A file-backed template disappeared; never recreate it
                    # from the in-memory payload.
                    db.rollback()
                    return _conflict(
                        "The source template changed; refresh and retry",
                        code="STALE_SOURCE")
                else:
                    # Built-in templates may not have a file until their first
                    # durable usage update.
                    raw_source = source_payload

                try:
                    fresh_source = _stable_payload(
                        WorkflowTemplate(**raw_source))
                except Exception:
                    db.rollback()
                    return _conflict(
                        "The source template changed; refresh and retry",
                        code="STALE_SOURCE")

                if (fresh_source is None
                        or _import_material_digest(fresh_source)
                        != prior_digest):
                    db.rollback()
                    return _conflict(
                        "The source template changed; refresh and retry",
                        code="STALE_SOURCE")
                try:
                    usage_before = int(
                        fresh_source.get("usage_count") or 0)
                except (TypeError, ValueError):
                    usage_before = 0
                usage_after = usage_before + 1

                expected = _audit_expected(
                    operation_id=operation_id, action=_ACTION_IMPORT,
                    template_id=target_id, prior_digest=prior_digest,
                    result_digest=result_digest,
                    request_digest=request_digest, actor=authority,
                    extra={
                        "source_template_id": source_id,
                        "source_filename": source_path.name,
                        "source_result_digest": "",
                        "usage_before": usage_before,
                        "usage_after": usage_after,
                    })
                if not _claim_actor(db, authority):
                    db.rollback()
                    return _conflict(
                        "workflow authority changed; refresh and retry",
                        code="AUTHORITY_CHANGED")

                effects_started = True
                try:
                    _atomic_create(path, _template_bytes(result_payload))
                except FileExistsError:
                    db.rollback()
                    return _effect_unknown(operation_id, target_id)
                except Exception as exc:  # noqa: BLE001 — file effect unclear
                    db.rollback()
                    logger.error(
                        "workflow-template import draft write failed: "
                        "target=%s error_class=%s",
                        target_id, type(exc).__name__)
                    if path.exists():
                        return _effect_unknown(operation_id, target_id)
                    return _not_applied(
                        "The imported draft could not be created; no effect "
                        "was committed")

                try:
                    _, source_updated_at = _write_source_usage(
                        source_path, raw_source, usage_after)
                except Exception as exc:  # noqa: BLE001 — usage may be unknown
                    db.rollback()
                    logger.error(
                        "workflow-template import usage write failed: "
                        "source=%s error_class=%s",
                        source_id, type(exc).__name__)
                    now = _read_template_payload(source_path)
                    try:
                        unchanged = (
                            now is not None
                            and int(now.get("usage_count") or 0)
                            == usage_before)
                    except (TypeError, ValueError):
                        unchanged = False
                    if unchanged and _restore_file(path, None):
                        return _not_applied(
                            "The imported draft could not be committed; no "
                            "effect was applied")
                    return _effect_unknown(operation_id, target_id)

                current_source = _read_template_payload(source_path)
                try:
                    usage_now = (
                        int(current_source.get("usage_count") or 0)
                        if current_source is not None else -1)
                except (TypeError, ValueError):
                    usage_now = -1
                if current_source is None or usage_now < usage_after:
                    db.rollback()
                    return _effect_unknown(operation_id, target_id)

                expected["source_result_digest"] = _payload_digest(
                    current_source)
                _sync_manager_usage(
                    manager, source_id, source_path, usage_now,
                    source_updated_at)
                audit_row = _audit_row(expected=expected, actor=authority)
                result = _commit_import_and_verify(
                    db, expected=expected, audit_row=audit_row,
                    directory=directory, target_id=target_id, path=path,
                    result_digest=result_digest,
                    success_data={
                        "workflow_id": target_id,
                        "workflow_name": workflow_name,
                        "editor_url": f"/workflows/editor/{target_id}",
                    },
                    authority=authority)
                if result.get("status") in ("verified", "already_applied"):
                    payload_for_sync = (
                        result_payload
                        if result.get("status") == "verified"
                        else _read_template_payload(path))
                    if payload_for_sync is not None:
                        _sync_manager_draft(manager, payload_for_sync)
                return result
    except Exception as exc:  # noqa: BLE001 — lock or directory failure
        db.rollback()
        logger.error(
            "workflow-template import lock failed: target=%s error_class=%s",
            target_id, type(exc).__name__)
        if effects_started:
            return _effect_unknown(operation_id, target_id)
        return _not_applied(
            "The workflow template could not be imported; no effect was "
            "committed")
