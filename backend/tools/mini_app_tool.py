"""Mini-app authoring harness — AGENT-facing tools (agent-driven coding).

Agents running inside Atom create, author, test, publish, install, and run
stateful mini-apps through the same service layer as the API routes. Every
handler follows the unified action-registry contract ``(args, context)`` and
is dispatched by the agent MCP loop (``integrations/mcp_service``) and the
frontend RPC surface (``api/rpc_routes``).

Attribution is the requesting user (extracted from ``context``) — never a
client-supplied actor id (R54 workspace-identity principle). Fail-closed: a
missing/unknown user rejects authoring mutations; an app owner is enforced
for mutations.

This is the "coding harness": the agent loop is scaffold → write logic
(syntax-gated) → dev-run (dry) → iterate → publish → install → run. The
human-facing Monaco review surface is a secondary, optional layer on top.
"""
from __future__ import annotations

import logging
import uuid
from types import SimpleNamespace
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Context helpers
# ---------------------------------------------------------------------------
def _context_user_id(context: Dict[str, Any]) -> Optional[str]:
    """Best-effort user_id extraction from a dispatch context (mirrors the
    action-registry helper — never trusts a client-supplied actor in args)."""
    if not context:
        return None
    for key in ("user_id", "userId", "actor_id"):
        val = context.get(key)
        if val:
            return str(val)
    user = context.get("user")
    if user is not None:
        uid = getattr(user, "id", None)
        if uid:
            return str(uid)
    return None


def _viewer(context: Dict[str, Any]) -> SimpleNamespace:
    """Build a viewer proxy from the requesting user's identity.

    Loads the ``User`` row so tenant/workspace/tier flow through to the
    service (scaffold attribution, scope caps). Falls back to the id alone
    when the row is missing.
    """
    user_id = _context_user_id(context)
    if not user_id:
        return SimpleNamespace(id=None, tenant_id=None, workspace_id=None, tier=None)
    try:
        from core.database import get_db_session
        from core.models import User

        with get_db_session() as db:
            row = db.query(User).filter(User.id == user_id).first()
        if row is not None:
            return SimpleNamespace(
                id=user_id,
                tenant_id=getattr(row, "tenant_id", None) or "default",
                workspace_id=getattr(row, "workspace_id", None),
                tier=getattr(row, "tier", None),
            )
    except Exception as e:  # noqa: BLE001
        logger.debug("mini_app_tool viewer lookup failed: %s", e)
    return SimpleNamespace(id=user_id, tenant_id=None, workspace_id=None, tier=None)


def _require_actor(context: Dict[str, Any]) -> SimpleNamespace:
    viewer = _viewer(context)
    if not viewer.id:
        return viewer
    return viewer


def _auth_error() -> Dict[str, Any]:
    return {"success": False, "error": "Authenticated user is required"}


def _request_sha256(args: Dict[str, Any]) -> str:
    """Frozen digest of the authorized action arguments (best effort).

    The assignment adapter computes the same digest before dispatch; the
    producer stamps it into its receipt so an independent verifier can prove
    THIS request produced the effect, not merely an identical old state.
    """
    try:
        from core.task_lifecycle import _approval_payload_hash

        return _approval_payload_hash(args)
    except Exception:  # noqa: BLE001 - a receipt without a binding is refused
        return ""


def _logic_baseline_args(args: Dict[str, Any], canvas_id: str) -> Dict[str, Any]:
    """Translate flat readback baseline fields into ``save_logic`` CAS kwargs.

    Absent keys mean a legacy caller (no baseline). An explicitly present
    ``expected_source_sha256: null`` means the readback found NO logic row;
    that must not be confused with a request that supplied no baseline.
    """
    supplied = (
        "expected_source_sha256" in args
        or args.get("expected_source_present") is not None
    )
    if not supplied:
        return {}

    expected_sha256 = args.get("expected_source_sha256")
    expected_present = args.get("expected_source_present")
    if expected_present is None:
        expected_present = expected_sha256 is not None
    if expected_present is True and expected_sha256 is None:
        raise ValueError("a present source baseline requires a source digest")
    if expected_present is False and expected_sha256 is not None:
        raise ValueError("a no-source baseline cannot carry a source digest")
    out: Dict[str, Any] = {
        "expected_source_present": bool(expected_present),
    }
    if expected_sha256 is not None:
        out["expected_source_sha256"] = expected_sha256
    return out


# ---------------------------------------------------------------------------
# Authoring loop (the harness)
# ---------------------------------------------------------------------------
async def mini_app_scaffold(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Scaffold a draft mini-app: source canvas + starter logic + manifest."""
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    name = (args.get("name") or "").strip()
    if not name:
        return {"success": False, "error": "name is required"}
    request_sha256 = _request_sha256(args)
    spec = dict(args.get("spec") or {})
    declared_scopes = [str(s) for s in (args.get("declared_scopes") or [])]
    dependencies = [str(d) for d in (args.get("dependencies") or [])]
    if "base_image" in spec and not spec.get("base_image"):
        spec["base_image"] = "python:3.11-slim"
    try:
        from core.canvas_logic_service import CanvasLogicService
        from core.database import get_db_session
        from core.mini_app_service import scaffold

        with get_db_session() as db:
            from core.models import MiniApp

            receipt: Dict[str, Any] = {}
            app, canvas_id = scaffold(
                spec=spec,
                name=name,
                declared_scopes=declared_scopes,
                dependencies=dependencies,
                viewer=viewer,
                db=db,
                operation_id=str(context.get("operation_id") or ""),
                request_sha256=request_sha256,
                receipt_out=receipt,
            )
            # Re-query for a fresh attached instance: the caller's session may
            # expire attributes on commit (expire_on_commit=True), which would
            # make post-commit attribute access on ``app`` raise "not bound".
            fresh = db.query(MiniApp).filter(MiniApp.id == app.id).first()
            manifest = fresh.manifest or {} if fresh is not None else {}
            # The starter logic lives in CanvasLogic on the source canvas — not
            # the manifest blueprint (which is only populated at publish). Return
            # the real source so the agent can read and iterate on it.
            logic = CanvasLogicService(db).load_logic(canvas_id) or {}
            logic_source = logic.get("source", "")
        return {
            "success": True,
            "app_id": app.id,
            "canvas_id": canvas_id,
            "name": app.name,
            "logic_source": logic_source,
            "manifest": manifest,
            "audit_id": receipt.get("audit_id"),
            "operation_id": str(context.get("operation_id") or ""),
            "message": f"Scaffolded mini-app '{name}' — edit logic, dev-run, then publish",
        }
    except ValueError as e:
        # Caller-fixable input problems (bad base canvas_type slug, invalid
        # spec) must reach the agent verbatim — a generic "scaffold failed"
        # gives the loop nothing to correct.
        return {"success": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_scaffold failed: %s", e)
        return {"success": False, "error": "Mini-app scaffold failed"}


async def mini_app_write_logic(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Syntax-gated save of the app's logic on its blueprint canvas."""
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    app_id = args.get("app_id")
    source = args.get("source") or ""
    if not app_id:
        return {"success": False, "error": "app_id is required"}
    if not isinstance(source, str):
        return {"success": False, "error": "source must be a string"}
    request_sha256 = _request_sha256(args)
    try:
        from core.canvas_logic_service import CanvasLogicService, LogicConflict
        from core.database import get_db_session
        from core.mini_app_service import (
            logic_source_sha256, record_logic_snapshot, syntax_check,
        )
        from core.models import MiniApp

        with get_db_session() as db:
            app = db.query(MiniApp).filter(MiniApp.id == app_id).first()
            if app is None:
                return {"success": False, "error": f"MiniApp {app_id} not found"}
            if str(app.created_by) != viewer.id:
                return {"success": False, "error": "Not the app owner"}
            if not app.blueprint_canvas_id:
                return {"success": False, "error": "App has no blueprint canvas"}
            try:
                syntax_check(source)
            except SyntaxError as e:
                return {"success": False, "error": f"SyntaxError: {e}"}
            try:
                baseline_kwargs = _logic_baseline_args(
                    args, app.blueprint_canvas_id)
                CanvasLogicService(db).save_logic(
                    canvas_id=app.blueprint_canvas_id,
                    source=source,
                    created_by=viewer.id,
                    commit=False,
                    require_cas=True,
                    **baseline_kwargs,
                )
            except LogicConflict:
                return {
                    "success": False,
                    "status": "error",
                    "action_result": "proven_not_applied",
                    "error": "mini_app_logic_changed",
                    "error_kind": "logic_changed",
                    "conflict": True,
                    "retryable": False,
                    "message": (
                        "The mini-app logic changed after it was read; "
                        "nothing was written."),
                }
            # Checkpoint the save so the agent can list/revert logic versions.
            # The checkpoint row is the receipt for THIS operation and commits
            # in the same transaction as the controller write above.
            snapshot = record_logic_snapshot(
                db,
                canvas_id=app.blueprint_canvas_id,
                tenant_id=app.tenant_id,
                app_id=app.id,
                source=source,
                actor_id=viewer.id,
                operation_id=str(context.get("operation_id") or ""),
                request_sha256=request_sha256,
                source_sha256=logic_source_sha256(source),
                commit=False,
            )
            db.commit()
        return {
            "success": True,
            "app_id": app_id,
            "canvas_id": app.blueprint_canvas_id,
            "version": snapshot["version"],
            "source_sha256": logic_source_sha256(source),
            "source_present": True,
            "audit_id": snapshot.get("audit_id"),
            "operation_id": str(context.get("operation_id") or ""),
            "message": f"Logic saved (syntax OK, checkpoint v{snapshot['version']})",
        }
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_write_logic failed: %s", e)
        return {"success": False, "error": "Failed to save mini-app logic"}


async def mini_app_dev_run(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Dry-run the app logic in the microVM (no state commit, no storage side effects).

    Fail-closed: dependencies must scan clean AND the per-app rootfs must
    already exist (operator-built via scripts/build_miniapp_rootfs.sh).
    """
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    app_id = args.get("app_id")
    if not app_id:
        return {"success": False, "error": "app_id is required"}
    try:
        from core.database import get_db_session
        from core.mini_app_service import prepare_runtime, run_stateful
        from core.models import MiniApp

        with get_db_session() as db:
            app = db.query(MiniApp).filter(MiniApp.id == app_id).first()
            if app is None:
                return {"success": False, "error": f"MiniApp {app_id} not found"}
            if str(app.created_by) != viewer.id:
                return {"success": False, "error": "Not the app owner"}
            if not app.blueprint_canvas_id:
                return {"success": False, "error": "App has no blueprint canvas"}
            prepare_runtime(app, db)  # raises when deps unsafe or rootfs missing

        result = await run_stateful(
            app.blueprint_canvas_id,
            inputs=args.get("inputs") or {},
            user_id=viewer.id,
            viewer=viewer,
            persist=False,
        )
        if not result.get("success"):
            return {"success": False, "error": result.get("error", "dev-run failed")}
        return {
            "success": True,
            "state": result.get("state"),
            "version": result.get("version", 0),
            "state_changed": bool(result.get("state_changed", False)),
            "proposed_ops": result.get("proposed_ops") or [],
            "op_results": result.get("op_results") or [],
            "proposed_record_ops": result.get("proposed_record_ops") or [],
            "record_results": result.get("record_results") or [],
            "stdout": result.get("stdout", ""),
            "stderr": result.get("stderr", ""),
            "exit_code": result.get("exit_code", 0),
            "message": "dev-run completed (dry — no state/storage/records committed)",
        }
    except RuntimeError as e:
        return {"success": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_dev_run failed: %s", e)
        return {"success": False, "error": "Mini-app dev-run failed"}


async def mini_app_publish(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Publish the app: deps scan + rootfs gate, snapshot initial_state + blueprint."""
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    app_id = args.get("app_id")
    if not app_id:
        return {"success": False, "error": "app_id is required"}
    request_sha256 = _request_sha256(args)
    try:
        from core.database import get_db_session
        from core.mini_app_service import publish
        from core.models import MiniApp

        with get_db_session() as db:
            app = db.query(MiniApp).filter(MiniApp.id == app_id).first()
            if app is None:
                return {"success": False, "error": f"MiniApp {app_id} not found"}
            if str(app.created_by) != viewer.id:
                return {"success": False, "error": "Not the app owner"}
            result = publish(
                app, db,
                operation_id=str(context.get("operation_id") or ""),
                request_sha256=request_sha256,
                actor_id=viewer.id,
            )
        if result.get("success") is False:
            return result
        return {
            "success": True,
            "app_id": app_id,
            "version": result.get("version"),
            "is_public": result.get("is_public"),
            "audit_id": result.get("audit_id"),
            "operation_id": str(context.get("operation_id") or ""),
            "message": f"Mini-app {app_id} published (v{result.get('version')})",
        }
    except RuntimeError as e:
        return {"success": False, "error": str(e)}
    except ValueError as e:
        return {"success": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_publish failed: %s", e)
        return {"success": False, "error": "Mini-app publish failed"}


async def mini_app_install(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Install a published app — hydrates a fresh instance canvas (copy-on-install)."""
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    app_id = args.get("app_id")
    if not app_id:
        return {"success": False, "error": "app_id is required"}
    request_sha256 = _request_sha256(args)
    try:
        from core.database import get_db_session
        from core.mini_app_service import install
        from core.models import MiniApp

        with get_db_session() as db:
            app = db.query(MiniApp).filter(MiniApp.id == app_id).first()
            if app is None:
                return {"success": False, "error": f"MiniApp {app_id} not found"}
            # Gap A fix: install requires owner OR (is_public AND is_approved).
            is_owner = str(app.created_by) == str(viewer.id)
            installable = bool(app.is_public) and bool(getattr(app, "is_approved", False))
            if not (is_owner or installable):
                if bool(app.is_public) and not bool(getattr(app, "is_approved", False)):
                    return {"success": False, "error": "App is pending review"}
                return {"success": False, "error": "Not authorized to install this app"}
            receipt: Dict[str, Any] = {}
            canvas_id = install(
                app, viewer, db,
                operation_id=str(context.get("operation_id") or ""),
                request_sha256=request_sha256,
                receipt_out=receipt,
            )
        return {
            "success": True,
            "app_id": app_id,
            "canvas_id": canvas_id,
            "installed_version": receipt.get("installed_version"),
            "audit_id": receipt.get("audit_id"),
            "operation_id": str(context.get("operation_id") or ""),
            "message": f"Installed mini-app '{app.name}' — instance canvas {canvas_id}",
        }
    except ValueError as e:
        return {"success": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_install failed: %s", e)
        return {"success": False, "error": "Mini-app install failed"}


async def mini_app_run(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Run an installed mini-app instance statefully (persists state + broadcasts).

    This is the runtime execution an agent invokes to drive a mini-app's
    controller on behalf of the requesting user.

    Authority is NOT decided here: the instance canvas owner/co-editor +
    current-scope policy is enforced inside ``run_stateful`` against the
    authoritative ``User`` row, before it reads state or starts the runtime.
    The tool's job is to hand over the authenticated identity it resolved from
    the dispatch context (never a client-supplied actor) plus the same viewer
    used for scope capping.
    """
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    canvas_id = args.get("canvas_id")
    if not canvas_id:
        return {"success": False, "error": "canvas_id is required"}
    from core.mini_app_service import run_stateful

    result = await run_stateful(
        canvas_id,
        inputs=args.get("inputs") or {},
        agent_id=(context or {}).get("agent_id"),
        user_id=viewer.id,
        viewer=viewer,
        persist=True,
        **({
            "operation_id": str(context["operation_id"]),
            "request_sha256": _request_sha256(args),
        } if context.get("operation_id") else {}),
    )
    return result


async def mini_app_list(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """List mini-apps the requesting user owns (or that are public)."""
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    try:
        from core.database import get_db_session
        from core.models import MiniApp

        with get_db_session() as db:
            apps = (
                db.query(MiniApp)
                .filter((MiniApp.created_by == viewer.id) | (MiniApp.is_public.is_(True)))
                .order_by(MiniApp.created_at.desc())
                .limit(100)
                .all()
            )
            return {
                "success": True,
                "apps": [
                    {
                        "id": a.id,
                        "name": a.name,
                        "version": a.version,
                        "status": a.status,
                        "is_public": a.is_public,
                        "blueprint_canvas_id": a.blueprint_canvas_id,
                    }
                    for a in apps
                ],
            }
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_list failed: %s", e)
        return {"success": False, "error": "Mini-app listing failed", "apps": []}


async def mini_app_get_state(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Read the current state of a mini-app instance canvas.

    Uses the same canvas authority neighborhood as ``mini_app_run``: the
    authoritative actor, the owner/co-editor + current-scope policy and the
    active-canvas (tombstone) gate are applied BEFORE the ``CanvasState``
    read. There is no app-author shortcut — an installed copy's state belongs
    to the instance canvas owner/co-editor.
    """
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    canvas_id = args.get("canvas_id")
    if not canvas_id:
        return {"success": False, "error": "canvas_id is required"}
    try:
        from core.canvas_authority import (
            CanvasAuthorityError,
            require_active_actor,
            require_canvas_active,
            require_canvas_read,
        )
        from core.database import get_db_session
        from core.models import Canvas, CanvasState

        with get_db_session() as db:
            canvas = db.query(Canvas).filter(Canvas.id == canvas_id).first()
            if canvas is None:
                return {"success": False, "error": f"Canvas {canvas_id} not found"}
            if not canvas.mini_app_id:
                return {"success": False, "error": f"Canvas {canvas_id} is not a mini-app instance"}
            try:
                actor = require_active_actor(db, viewer.id)
                require_canvas_read(db, canvas_id, actor)
                require_canvas_active(db, canvas_id)
            except CanvasAuthorityError as exc:
                return {
                    "success": False,
                    "error": str(exc),
                    "http_status": exc.status_code,
                    "error_code": exc.code,
                }
            row = (
                db.query(CanvasState)
                .filter(CanvasState.canvas_id == canvas_id)
                .order_by(CanvasState.updated_at.desc())
                .first()
            )
            return {
                "success": True,
                "canvas_id": canvas_id,
                "state": row.state if row is not None else {},
                "version": row.version if row is not None else 0,
            }
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_get_state failed: %s", e)
        return {"success": False, "error": "Mini-app state read failed"}


# ---------------------------------------------------------------------------
# Agent harness — acceptance tests, logic checkpoints, constraint probe.
# Research-backed: the authoring loop is scaffold → write (checkpointed) →
# dev-run → run_tests (given-state→expected-state, pass/fail + diffs) →
# revert on failure → publish. mini_app_status surfaces the constraints the
# agent must satisfy before it iterates.
# ---------------------------------------------------------------------------
def _cas_set_tests_manifest(
    db: Any,
    app_id: str,
    prior_manifest: Any,
    prior_is_sql_null: bool,
    new_manifest: Dict[str, Any],
    *,
    owner_id: str,
    tenant_id: str,
    workspace_id: Any,
    blueprint_canvas_id: Any,
) -> int:
    """Conditionally replace the manifest only if it and its owner/app scope
    are still exactly prior.

    The predicate binds the prior manifest as read (SQL NULL, JSON null, empty
    object or full object), never ``or {}``, plus the owner, tenant, workspace
    and blueprint canvas. A zero row count means a peer changed the manifest or
    the app scope after this invocation read it; the caller must return a
    truthful no-effect conflict and leave the peer's state intact.
    """
    from sqlalchemy import JSON as SAJSON
    from sqlalchemy import update

    from core.models import MiniApp

    if prior_is_sql_null:
        predicate = MiniApp.manifest.is_(None)
    elif prior_manifest is None:
        predicate = MiniApp.manifest == SAJSON.NULL
    else:
        predicate = MiniApp.manifest == prior_manifest
    conditions = [
        MiniApp.id == app_id,
        predicate,
        MiniApp.created_by == owner_id,
        MiniApp.tenant_id == tenant_id,
    ]
    conditions.append(
        MiniApp.workspace_id.is_(None)
        if workspace_id is None else MiniApp.workspace_id == workspace_id
    )
    conditions.append(
        MiniApp.blueprint_canvas_id.is_(None)
        if blueprint_canvas_id is None
        else MiniApp.blueprint_canvas_id == blueprint_canvas_id
    )
    result = db.execute(
        update(MiniApp)
        .where(*conditions)
        .values(manifest=new_manifest)
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)


def _saved_acceptance_cases(manifest: Any) -> list:
    from core.mini_app_service import validate_tests

    if manifest is not None and not isinstance(manifest, dict):
        raise ValueError("Invalid mini-app manifest")
    cases = (manifest or {}).get("tests", [])
    validate_tests(cases)
    return cases


async def mini_app_set_tests(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Declare acceptance-test cases for an app (stored in the manifest)."""
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    app_id = args.get("app_id")
    tests = args.get("tests")
    if not app_id:
        return {"success": False, "error": "app_id is required"}
    if not isinstance(tests, list):
        return {"success": False, "error": "tests must be a list"}
    try:
        from core.database import get_db_session
        from core.mini_app_service import validate_tests
        from core.models import CanvasAudit, MiniApp
        from core.task_lifecycle import _approval_payload_hash
        from sqlalchemy import select

        with get_db_session() as db:
            app = db.query(MiniApp).filter(MiniApp.id == app_id).first()
            if app is None:
                return {"success": False, "error": f"MiniApp {app_id} not found"}
            if str(app.created_by) != viewer.id:
                return {"success": False, "error": "Not the app owner"}
            validate_tests(tests)
            prior_manifest = app.manifest
            expected_digest = args.get("expected_tests_sha256")
            if expected_digest is not None:
                try:
                    prior_tests = _saved_acceptance_cases(prior_manifest)
                except ValueError:
                    return {"success": False, "error": "mini_app_saved_tests_invalid"}
                if _approval_payload_hash(prior_tests) != expected_digest:
                    return {"success": False, "error": "mini_app_acceptance_tests_changed"}
            prior_is_sql_null = bool(db.execute(
                select(MiniApp.manifest.is_(None))
                .where(MiniApp.id == app_id)
            ).scalar())
            manifest = (
                dict(prior_manifest)
                if isinstance(prior_manifest, dict) else {}
            )
            manifest["tests"] = tests
            app_tenant_id = str(app.tenant_id or "")
            app_workspace_id = str(
                context.get("workspace_id") or app.workspace_id or "")
            app_workspace_value = app.workspace_id
            blueprint_canvas_id = app.blueprint_canvas_id
            owner_id = str(app.created_by or "")
            # Append the same durable receipt used by other canvas-backed
            # mutations. It is what lets an independent verifier prove THIS
            # invocation (operation id + exact tests digest), not an old
            # identical manifest state or the handler's own success flag.
            operation_id = str(context.get("operation_id") or "")
            tests_sha256 = _approval_payload_hash(tests)
            updated = _cas_set_tests_manifest(
                db, app_id, prior_manifest, prior_is_sql_null, manifest,
                owner_id=owner_id,
                tenant_id=app_tenant_id,
                workspace_id=app_workspace_value,
                blueprint_canvas_id=blueprint_canvas_id)
            # Never leave a stale whole-manifest ORM object that a later flush
            # could write back over a peer update.
            db.expire(app)
            if updated != 1:
                return {
                    "success": False,
                    "status": "error",
                    "action_result": "proven_not_applied",
                    "error": "mini_app_manifest_changed",
                    "error_kind": "manifest_changed",
                    "conflict": True,
                    "retryable": False,
                    "message": (
                        "The mini-app manifest changed after it was read; "
                        "the acceptance tests were not written."),
                }
            audit_id = None
            if blueprint_canvas_id:
                audit_id = str(uuid.uuid4())
                db.add(CanvasAudit(
                    id=audit_id,
                    canvas_id=blueprint_canvas_id,
                    tenant_id=app_tenant_id,
                    action_type="mini_app_set_tests",
                    user_id=viewer.id,
                    canvas_type="mini_app",
                    details_json={
                        "app_id": app_id,
                        "tests_sha256": tests_sha256,
                        "tests_count": len(tests),
                        "operation_id": operation_id,
                        "workspace_id": app_workspace_id,
                        "tenant_id": app_tenant_id,
                        "actor_id": viewer.id,
                    },
                ))
            db.commit()
        return {
            "success": True,
            "app_id": app_id,
            "tests": len(tests),
            "tests_sha256": _approval_payload_hash(tests),
            "audit_id": audit_id,
            "operation_id": operation_id,
            "message": f"Saved {len(tests)} acceptance test case(s)",
        }
    except ValueError as e:
        return {"success": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_set_tests failed: %s", e)
        return {"success": False, "error": "Failed to save mini-app tests"}


async def mini_app_run_tests(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Run the app's acceptance tests in the microVM (dry) and grade each case."""
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    app_id = args.get("app_id")
    if not app_id:
        return {"success": False, "error": "app_id is required"}
    try:
        from core.database import get_db_session
        from core.mini_app_service import run_tests
        from core.models import MiniApp
        from core.task_lifecycle import _approval_payload_hash

        with get_db_session() as db:
            app = db.query(MiniApp).filter(MiniApp.id == app_id).first()
            if app is None:
                return {"success": False, "error": f"MiniApp {app_id} not found"}
            if str(app.created_by) != viewer.id:
                return {"success": False, "error": "Not the app owner"}
            blueprint_canvas_id = app.blueprint_canvas_id
            tests = (app.manifest or {}).get("tests") or []
        tests_sha256 = _approval_payload_hash(tests)
        expected_tests_sha256 = args.get("expected_tests_sha256")
        if expected_tests_sha256 is not None and expected_tests_sha256 != tests_sha256:
            return {
                "success": False,
                "error": "mini_app_acceptance_tests_changed",
                "tests_sha256": tests_sha256,
            }
        if not tests:
            return {
                "success": True,
                "app_id": app_id,
                "tests_sha256": tests_sha256,
                "passed": 0,
                "total": 0,
                "results": [],
                "message": "No acceptance tests saved — use mini_app_set_tests first",
            }
        expected_source_sha256 = args.get("expected_source_sha256")
        report = await run_tests(
            app_id, blueprint_canvas_id, tests, viewer=viewer,
            **({"expected_source_sha256": expected_source_sha256}
               if expected_source_sha256 is not None else {}),
        )
        if report.get("interrupted"):
            return {"success": False, "error": report["error"]}
        return {
            "success": True,
            "app_id": app_id,
            "tests_sha256": tests_sha256,
            **({"source_sha256": expected_source_sha256} if expected_source_sha256 is not None else {}),
            "passed": report["passed"],
            "total": report["total"],
            "all_passed": report["passed"] == report["total"],
            "results": report["results"],
            "message": (
                f"{report['passed']}/{report['total']} acceptance tests passed"
                if report["passed"] != report["total"]
                else f"All {report['total']} acceptance tests passed"
            ),
        }
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_run_tests failed: %s", e)
        return {"success": False, "error": "Mini-app test run failed"}


# ---------------------------------------------------------------------------
# Durable grading RPC — the synchronous mini_app_run_tests stays the Chat
# surface; these two actions persist a submission and let the background worker
# execute the exact same grading path.
# ---------------------------------------------------------------------------
def _grade_reply(
    *,
    row: Any = None,
    run_id: Optional[str] = None,
    submission_id: Optional[str] = None,
    status: Optional[str] = None,
    source_digest: Optional[str] = None,
    tests_digest: Optional[str] = None,
    error: Optional[str] = None,
) -> Dict[str, Any]:
    """The stable reply envelope for the grading RPCs.

    A run that ran and failed uses ``status="failed"`` plus its persisted
    ``failure_code`` as ``error``. An exact authorized status miss is returned
    as Python ``None`` (RPC ``data: null``), not this envelope.
    """
    if row is not None:
        out: Dict[str, Any] = {
            "run_id": str(row.id),
            "submission_id": str(row.submission_id),
            "status": str(row.status),
            "source_digest": row.source_digest,
            "tests_digest": row.test_digest,
        }
        if row.report is not None:
            out["report"] = row.report
        if row.failure_code:
            out["error"] = str(row.failure_code)
        return out

    out = {
        "run_id": run_id,
        "submission_id": submission_id,
        "status": status or "error",
        "source_digest": source_digest,
        "tests_digest": tests_digest,
    }
    if error is not None:
        out["error"] = error
    return out


def _auth_reply_status(error: Optional[str]) -> str:
    if error == "app_not_found":
        return "not_found"
    if error in {
        "not_app_owner", "user_not_found", "user_inactive", "scope_mismatch",
    }:
        return "forbidden"
    if error in {
        "mini_app_logic_changed", "mini_app_acceptance_tests_changed",
        "mini_app_saved_tests_invalid", "digest_required",
    }:
        return "rejected"
    if error in {"run_or_submission_required"}:
        return "invalid_request"
    return "error"


async def mini_app_start_grade(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Admit a durable grading submission (idempotent by submission UUID)."""
    from core.canvas_grade_worker import (
        FAILURE_SUBMISSION_CONFLICT,
        STATUS_CONFLICT,
        STATUS_ERROR,
        STATUS_FORBIDDEN,
        STATUS_INVALID_REQUEST,
        CanvasGradeRunConflict,
        CanvasGradeRunError,
        start_grade,
    )

    viewer = _require_actor(context)
    if not viewer.id:
        return _grade_reply(
            status=STATUS_FORBIDDEN, error="Authenticated user is required")
    app_id = args.get("app_id")
    if not app_id:
        return _grade_reply(
            status=STATUS_INVALID_REQUEST,
            submission_id=args.get("submission_id"),
            error="app_id is required",
        )
    expected_source = args.get("expected_source_digest")
    expected_tests = args.get("expected_tests_digest")
    if not isinstance(expected_source, str) or not expected_source.strip():
        return _grade_reply(
            status=STATUS_INVALID_REQUEST,
            submission_id=args.get("submission_id"),
            error="expected_source_digest is required",
        )
    if not isinstance(expected_tests, str) or not expected_tests.strip():
        return _grade_reply(
            status=STATUS_INVALID_REQUEST,
            submission_id=args.get("submission_id"),
            error="expected_tests_digest is required",
        )

    submission_id = args.get("submission_id")
    try:
        from core.database import get_db_session

        with get_db_session() as db:
            try:
                row, error = start_grade(
                    db,
                    user_id=viewer.id,
                    app_id=app_id,
                    submission_id=submission_id,
                    expected_source_digest=expected_source,
                    expected_tests_digest=expected_tests,
                )
            except ValueError as exc:
                db.rollback()
                return _grade_reply(
                    status=STATUS_INVALID_REQUEST,
                    submission_id=submission_id,
                    error=str(exc),
                )
            except CanvasGradeRunConflict:
                db.rollback()
                return _grade_reply(
                    status=STATUS_CONFLICT,
                    submission_id=submission_id,
                    source_digest=expected_source,
                    tests_digest=expected_tests,
                    error=FAILURE_SUBMISSION_CONFLICT,
                )
            except CanvasGradeRunError as exc:
                db.rollback()
                logger.warning("mini_app_start_grade rejected: %s", exc)
                return _grade_reply(
                    status=STATUS_ERROR,
                    submission_id=submission_id,
                    source_digest=expected_source,
                    tests_digest=expected_tests,
                    error="canvas_grade_start_failed",
                )
            if error is not None or row is None:
                db.rollback()
                return _grade_reply(
                    status=_auth_reply_status(error),
                    submission_id=submission_id,
                    source_digest=expected_source,
                    tests_digest=expected_tests,
                    error=error,
                )
            # Persist the admission BEFORE building/returning the response.
            db.commit()
            db.refresh(row)
            return _grade_reply(row=row)
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_start_grade failed: %s", e)
        return _grade_reply(
            status=STATUS_ERROR,
            submission_id=submission_id,
            source_digest=expected_source,
            tests_digest=expected_tests,
            error="canvas_grade_start_failed",
        )


async def mini_app_grade_status(
    args: Dict[str, Any], context: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """Read a durable grade run by submission id or run id (exactly one).

    An exact authorized miss returns ``None`` (RPC ``data: null``). Invalid,
    unauthorized, or foreign lookups return typed failure envelopes.
    """
    from core.canvas_grade_worker import (
        STATUS_ERROR,
        STATUS_FORBIDDEN,
        STATUS_INVALID_REQUEST,
        CanvasGradeRunError,
        get_grade_status,
    )

    viewer = _require_actor(context)
    if not viewer.id:
        return _grade_reply(
            status=STATUS_FORBIDDEN, error="Authenticated user is required")
    app_id = args.get("app_id")
    if not app_id:
        return _grade_reply(
            status=STATUS_INVALID_REQUEST,
            run_id=args.get("run_id"),
            submission_id=args.get("submission_id"),
            error="app_id is required",
        )
    submission_id = args.get("submission_id")
    run_id = args.get("run_id")
    if (submission_id is None) == (run_id is None):
        return _grade_reply(
            status=STATUS_INVALID_REQUEST,
            run_id=run_id,
            submission_id=submission_id,
            error="exactly one of submission_id or run_id is required",
        )

    try:
        from core.database import get_db_session

        with get_db_session() as db:
            try:
                row, error = get_grade_status(
                    db,
                    user_id=viewer.id,
                    app_id=app_id,
                    submission_id=submission_id,
                    run_id=run_id,
                )
            except ValueError as exc:
                return _grade_reply(
                    status=STATUS_INVALID_REQUEST,
                    run_id=run_id,
                    submission_id=submission_id,
                    error=str(exc),
                )
            except CanvasGradeRunError as exc:
                logger.warning("mini_app_grade_status rejected: %s", exc)
                return _grade_reply(
                    status=STATUS_ERROR,
                    run_id=run_id,
                    submission_id=submission_id,
                    error="canvas_grade_status_failed",
                )
            if error is not None:
                return _grade_reply(
                    status=_auth_reply_status(error),
                    run_id=run_id,
                    submission_id=submission_id,
                    error=error,
                )
            if row is None:
                # Exact-scope miss: signed RPC data null, matching the editor.
                return None
            return _grade_reply(row=row)
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_grade_status failed: %s", e)
        return _grade_reply(
            status=STATUS_ERROR,
            run_id=run_id,
            submission_id=submission_id,
            error="canvas_grade_status_failed",
        )


async def mini_app_logic_history(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """List the app's logic checkpoints (oldest → newest)."""
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    app_id = args.get("app_id")
    if not app_id:
        return {"success": False, "error": "app_id is required"}
    try:
        from core.database import get_db_session
        from core.mini_app_service import list_logic_history
        from core.models import MiniApp

        with get_db_session() as db:
            app = db.query(MiniApp).filter(MiniApp.id == app_id).first()
            if app is None:
                return {"success": False, "error": f"MiniApp {app_id} not found"}
            if str(app.created_by) != viewer.id:
                return {"success": False, "error": "Not the app owner"}
            history = list_logic_history(app, db)
        return {"success": True, "app_id": app_id, "history": history}
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_logic_history failed: %s", e)
        return {"success": False, "error": "Mini-app logic history read failed"}


async def mini_app_revert_logic(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Revert the app's logic to a previously checkpointed version."""
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    app_id = args.get("app_id")
    version = args.get("version")
    if not app_id:
        return {"success": False, "error": "app_id is required"}
    if version is None:
        return {"success": False, "error": "version is required"}
    request_sha256 = _request_sha256(args)
    try:
        from core.canvas_logic_service import LogicConflict
        from core.database import get_db_session
        from core.mini_app_service import revert_logic
        from core.models import MiniApp

        with get_db_session() as db:
            app = db.query(MiniApp).filter(MiniApp.id == app_id).first()
            if app is None:
                return {"success": False, "error": f"MiniApp {app_id} not found"}
            if str(app.created_by) != viewer.id:
                return {"success": False, "error": "Not the app owner"}
            try:
                baseline_kwargs = _logic_baseline_args(
                    args, app.blueprint_canvas_id)
                result = revert_logic(
                    app, db, int(version), actor_id=viewer.id,
                    operation_id=str(context.get("operation_id") or ""),
                    request_sha256=request_sha256,
                    **baseline_kwargs,
                )
            except LogicConflict:
                return {
                    "success": False,
                    "status": "error",
                    "action_result": "proven_not_applied",
                    "error": "mini_app_logic_changed",
                    "error_kind": "logic_changed",
                    "conflict": True,
                    "retryable": False,
                    "message": (
                        "The mini-app logic changed after it was read; "
                        "the revert wrote nothing."),
                }
        return {
            "success": True,
            "app_id": app_id,
            "canvas_id": app.blueprint_canvas_id,
            "version": result["version"],
            "reverted_to": result.get("reverted_to"),
            "target_audit_id": result.get("target_audit_id"),
            "source_sha256": result.get("source_sha256"),
            "source_present": result.get("source_present", True),
            "audit_id": result.get("audit_id"),
            "operation_id": str(context.get("operation_id") or ""),
            "message": f"Reverted logic to checkpoint v{result['version']}",
        }
    except ValueError as e:
        return {"success": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_revert_logic failed: %s", e)
        return {"success": False, "error": "Mini-app logic revert failed"}


async def mini_app_status(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Probe an app's authoring constraints before iterating."""
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    app_id = args.get("app_id")
    if not app_id:
        return {"success": False, "error": "app_id is required"}
    try:
        from core.database import get_db_session
        from core.mini_app_service import status_probe
        from core.models import MiniApp

        with get_db_session() as db:
            app = db.query(MiniApp).filter(MiniApp.id == app_id).first()
            if app is None:
                return {"success": False, "error": f"MiniApp {app_id} not found"}
            if str(app.created_by) != viewer.id:
                return {"success": False, "error": "Not the app owner"}
            probe = status_probe(app, db, viewer=viewer)
            if args.get("include_acceptance_cases") is True:
                from core.task_lifecycle import _approval_payload_hash

                try:
                    cases = _saved_acceptance_cases(app.manifest)
                except ValueError:
                    return {"success": False, "error": "mini_app_saved_tests_invalid"}
                probe["acceptance"] = {
                    "cases": cases,
                    "tests_sha256": _approval_payload_hash(cases),
                }
        return {"success": True, "status": probe}
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_status failed: %s", e)
        return {"success": False, "error": "Mini-app status probe failed"}


async def mini_app_run_support(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Report only rootfs presence/requirement and runtime availability; never scan, save, or execute."""
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    app_id = args.get("app_id")
    if not app_id:
        return {"success": False, "error": "app_id is required"}
    try:
        from core.database import get_db_session
        from core.mini_app_service import run_support_probe
        from core.models import MiniApp

        with get_db_session() as db:
            app = db.query(MiniApp).filter(MiniApp.id == app_id).first()
            if app is None:
                return {"success": False, "error": f"MiniApp {app_id} not found"}
            if str(app.created_by) != viewer.id:
                return {"success": False, "error": "Not the app owner"}
            deps = (app.manifest or {}).get("dependencies") or []
            support = run_support_probe(app, deps)
            rootfs = support["rootfs"] or {}
            status = {
                "app_id": app.id,
                "runtime": {"available": support["runtime_available"]},
                "rootfs": {
                    "present": bool(rootfs.get("present", False)),
                    "required": bool(rootfs.get("required", False)),
                },
            }
        return {"success": True, "status": status}
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_run_support failed: %s", e)
        return {"success": False, "error": "Mini-app run support check failed"}


# ---------------------------------------------------------------------------
# Mini-app DB store — agent access to instance record data.
#   mini_app_db_query  — read-only (query/count/get/list_series), INTERN+
#   mini_app_db_write  — mutations (append/update/update_many/delete/
#                        delete_series/clear), SUPERVISED+
# Reads follow the accepted canvas policy (owner or historical co-editor,
# current scope, active canvas); writes are STRICT instance-owner and
# actor/target-frozen before the effect. Publication/approval and app
# authorship are NOT grants. Identity always from context. The same
# host-validated op shape as the microVM record_ops envelope, so agents and
# app logic speak one vocabulary.
# ---------------------------------------------------------------------------
_TIER_RANK = {"student": 0, "intern": 1, "supervised": 2, "autonomous": 3}


def _context_tier(context: Dict[str, Any]) -> str:
    """The operating agent's tier (fail-closed: unknown → 'student')."""
    tier = (context or {}).get("tier")
    if tier is None:
        tier = getattr(_viewer(context), "tier", None)
    return str(tier or "student").lower()


def _require_tier(context: Dict[str, Any], minimum: str) -> Optional[str]:
    if _TIER_RANK.get(_context_tier(context), 0) < _TIER_RANK.get(minimum, 0):
        return f"Requires {minimum.upper()}+ maturity tier"
    return None


def _record_target_denial(exc: Any) -> Dict[str, Any]:
    """Typed no-effect refusal for an instance record/data read or write."""
    return {
        "success": False,
        "error": str(exc),
        "http_status": getattr(exc, "status_code", 403),
        "error_code": getattr(exc, "code", "CANVAS_NOT_AUTHORIZED"),
    }


def _resolve_record_target(db: Any, viewer: Any, canvas_id: str) -> Any:
    """Resolve + READ-authorize an instance canvas (accepted canvas policy).

    Installed-instance data belongs to the instance canvas, not the app
    definition: publication/approval and ``MiniApp.created_by`` are NOT grants
    here. Raises ``CanvasAuthorityError`` on refusal, returns ``None`` when the
    target is structurally absent/not an instance.
    """
    from core.canvas_authority import (
        require_active_actor,
        require_canvas_active,
        require_canvas_read,
    )
    from core.models import Canvas

    canvas = db.query(Canvas).filter(Canvas.id == canvas_id).first()
    if canvas is None or not canvas.mini_app_id:
        return None
    actor = require_active_actor(db, str(viewer.id))
    require_canvas_read(db, canvas_id, actor)
    require_canvas_active(db, canvas_id)
    return canvas


def _resolve_record_write_target(db: Any, viewer: Any, canvas_id: str) -> Any:
    """Resolve + strict-owner WRITE-authorize an instance canvas.

    Same mutation contract as the record/asset API: only the instance canvas
    owner may write. ``require_canvas_write`` then claims the active actor and
    freezes the canvas/scope snapshot inside this mutation transaction before
    any record/audit effect. Raises ``CanvasAuthorityError`` on refusal.
    """
    from core.canvas_authority import (
        CanvasAuthorityError,
        require_active_actor,
        require_canvas_write,
    )

    canvas = _resolve_record_target(db, viewer, canvas_id)
    if canvas is None:
        return None
    if str(canvas.created_by) != str(viewer.id):
        raise CanvasAuthorityError(
            "Not the instance owner",
            status_code=403,
            code="CANVAS_NOT_INSTANCE_OWNER",
        )
    actor = require_active_actor(db, str(viewer.id))
    require_canvas_write(db, canvas_id, actor)
    return canvas


_QUERY_OPS = {"query", "count", "get", "list_series"}
_WRITE_OPS = {"append", "update", "update_many", "delete", "delete_series", "clear"}


async def mini_app_db_query(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Read records of a mini-app instance (query/count/get/list_series)."""
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    canvas_id = args.get("canvas_id")
    op = args.get("op") or "query"
    if not canvas_id:
        return {"success": False, "error": "canvas_id is required"}
    if op not in _QUERY_OPS:
        return {"success": False, "error": f"op must be one of {sorted(_QUERY_OPS)}"}
    tier_err = _require_tier(context, "intern")
    if tier_err:
        return {"success": False, "error": tier_err}
    try:
        from core.canvas_authority import CanvasAuthorityError
        from core.database import get_db_session
        from core.mini_app_db_service import db_store_enabled, get_record, list_series
        from core.mini_app_db_service import query_records, count_records

        if not db_store_enabled():
            return {"success": False, "error": "db_disabled"}
        with get_db_session() as db:
            try:
                canvas = _resolve_record_target(db, viewer, canvas_id)
            except CanvasAuthorityError as exc:
                return _record_target_denial(exc)
            if canvas is None:
                return {"success": False, "error": "Mini-app instance not found or not owned"}
            series = args.get("series")
            if op != "list_series":
                from core.mini_app_db_service import validate_series

                if validate_series(series) is None:
                    return {"success": False, "error": "series must match ^[a-z0-9_]{1,64}$"}
            if op == "query":
                f = args.get("filter") or {}
                from core.mini_app_db_service import validate_filter

                if not validate_filter(f):
                    return {"success": False, "error": "filter must be an object of scalar values"}
                limit = int(args.get("limit", 100))
                order = args.get("order", "desc")
                if not (1 <= limit <= 10000) or order not in {"asc", "desc"}:
                    return {"success": False, "error": "limit must be 1..10000 and order asc|desc"}
                rows = query_records(db, canvas.id, series, f=f, limit=limit, order=order)
                return {"success": True, "records": rows, "count": len(rows)}
            if op == "count":
                f = args.get("filter") or {}
                from core.mini_app_db_service import validate_filter

                if not validate_filter(f):
                    return {"success": False, "error": "filter must be an object of scalar values"}
                return {"success": True, "count": count_records(db, canvas.id, series=series, f=f)}
            if op == "get":
                rid = args.get("record_id")
                if not rid:
                    return {"success": False, "error": "record_id is required"}
                row = get_record(db, canvas.id, series, rid)
                if row is None:
                    return {"success": False, "error": "record not found"}
                return {"success": True, "record": row}
            return {"success": True, "series": list_series(db, canvas.id)}
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_db_query failed: %s", e)
        return {"success": False, "error": "Mini-app record query failed"}


async def mini_app_db_write(args: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Mutate records of a mini-app instance (append/update/delete/clear)."""
    viewer = _require_actor(context)
    if not viewer.id:
        return _auth_error()
    canvas_id = args.get("canvas_id")
    op = args.get("op")
    if not canvas_id:
        return {"success": False, "error": "canvas_id is required"}
    if op not in _WRITE_OPS:
        return {"success": False, "error": f"op must be one of {sorted(_WRITE_OPS)}"}
    tier_err = _require_tier(context, "supervised")
    if tier_err:
        return {"success": False, "error": tier_err}
    request_sha256 = _request_sha256(args)
    try:
        from core.canvas_authority import CanvasAuthorityError
        from core.database import get_db_session
        from core.mini_app_db_service import db_store_enabled, validate_series

        if not db_store_enabled():
            return {"success": False, "error": "db_disabled"}
        with get_db_session() as db:
            try:
                canvas = _resolve_record_write_target(db, viewer, canvas_id)
            except CanvasAuthorityError as exc:
                return _record_target_denial(exc)
            if canvas is None:
                return {"success": False, "error": "Mini-app instance not found or not owned"}
            from core.models import MiniApp

            app = db.query(MiniApp).filter(MiniApp.id == canvas.mini_app_id).first()
            if app is None:
                return {"success": False, "error": "Mini-app instance not found or not owned"}
            series = args.get("series")
            if op != "clear" and validate_series(series) is None:
                return {"success": False, "error": "series must match ^[a-z0-9_]{1,64}$"}
            from core.mini_app_service import _validate_record_op
            from core.mini_app_db_service import DEFAULT_MAX_RECORD_BYTES, DEFAULT_MAX_RECORDS_PER_SERIES

            manifest = (app.manifest or {}) if app is not None else {}
            db_cfg = manifest.get("db") or {}
            if not bool(db_cfg.get("enabled", True)):
                return {"success": False, "error": "db_disabled"}
            max_bytes = db_cfg.get("max_record_bytes", DEFAULT_MAX_RECORD_BYTES)
            op_args: Dict[str, Any] = {"op": op, "series": series}
            if op in {"append", "update", "update_many"}:
                op_args["data"] = args.get("data")
            if op in {"append", "update", "delete"}:
                op_args["id"] = args.get("record_id")
            if op in {"update_many", "query", "count"}:
                op_args["filter"] = args.get("filter") or {}
            if op == "append":
                op_args["id"] = args.get("id")
            valid = _validate_record_op(op_args, max_bytes)
            if valid is None:
                return {"success": False, "error": "invalid record op (bad data/series/filter shape)"}
            from core.mini_app_service import _execute_record_op

            result = _execute_record_op(
                valid, db, canvas, app, created_by=viewer.id,
                max_records=db_cfg.get("max_records_per_series", DEFAULT_MAX_RECORDS_PER_SERIES),
                max_record_bytes=max_bytes,
                receipt={
                    "operation_id": str(context.get("operation_id") or ""),
                    "request_sha256": request_sha256,
                    "actor_id": viewer.id,
                    "workspace_id": str(
                        context.get("workspace_id")
                        or getattr(canvas, "workspace_id", None) or ""),
                    "requested_id": args.get("id"),
                    "requested_record_id": args.get("record_id"),
                    "requested_filter": args.get("filter") or {},
                    "requested_series": args.get("series"),
                },
            )
            if result.get("ok"):
                return {
                    "success": True,
                    "canvas_id": canvas.id,
                    "audit_id": result.get("audit_id"),
                    "operation_id": str(context.get("operation_id") or ""),
                    **result,
                }
            error = str(result.get("error") or "")
            if error in {"not_found", "conflict", "series_cap", "size_cap"}:
                return {
                    "success": False,
                    "canvas_id": canvas.id,
                    "action_result": "proven_not_applied",
                    "error_kind": (
                        "record_changed" if error == "conflict"
                        else "record_missing" if error == "not_found"
                        else "record_limit"),
                    "conflict": error == "conflict",
                    "retryable": False,
                    **result,
                }
            if error == "receipt_too_large":
                return {
                    "success": False,
                    "canvas_id": canvas.id,
                    "action_result": "uncertain",
                    "error_kind": "receipt_too_large",
                    "retryable": False,
                    **result,
                }
            return {
                "success": False,
                "canvas_id": canvas.id,
                "action_result": "uncertain",
                **result,
            }
    except Exception as e:  # noqa: BLE001
        logger.error("mini_app_db_write failed: %s", e)
        return {"success": False, "error": "Mini-app record write failed"}
