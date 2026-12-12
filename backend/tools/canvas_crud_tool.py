"""
Canvas CRUD tools — read, update, delete for ALL canvas types.

Previously only Create (present_*) worked for all types. Read was missing,
Update existed only for docs, and Delete was broken (closed by user_id, not
canvas_id). This module provides generic CRUD that works across all 7 canvas
types using the CanvasAudit append-only trail as the source of truth (same
pattern as canvas_docs_tool.update_docs_canvas).

Every canvas interaction (present/read/update/delete) writes a CanvasAudit
row, so the full lifecycle is auditable and episodes can capture it.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from core.chat_session_context import audit_agent_id, audit_session_id

logger = logging.getLogger(__name__)


# Canvas-audit action types that record an EVENT on a canvas rather than
# AUTHORSHIP of it. ``submit`` lands here: a public/shared form canvas accepts
# submissions from users who do not own it (api/canvas_routes.py::submit_canvas
# appends the caller's user_id with no ownership check), so such a row proves
# interaction, not ownership. It must therefore never be accepted as an
# ownership claim — nor as grounds for listing the canvas in the submitter's
# gallery (see list_canvases). ``mini_app_run`` is a metadata-only state
# advance event: the instance state stays authoritative in ``CanvasState``, so
# the run row is neither visible canvas content nor authorship.
_EVENT_ONLY_ACTIONS = ("submit", "mini_app_run")

#: ``write_outcome`` — did the call CHANGE the canvas? See
#: `update_canvas_content`'s docstring for why a `success: False` is not
#: evidence of a zero effect, and why only ``WRITE_NOT_ATTEMPTED`` may be
#: reported to a user as "nothing was changed".
WRITE_NOT_ATTEMPTED = "not_attempted"
WRITE_COMMITTED = "committed"
WRITE_UNKNOWN = "unknown"

#: Form submission is an append-only EVENT on a canvas. It is deliberately
#: not an edit: it never changes ``Canvas.content`` and never establishes
#: gallery/authorship ownership. The same scope may submit a shared form
#: regardless of who created it.
SUBMIT_ACTION = "submit"

_UNSET = object()


def _verify_canvas_owner(db, canvas_id: str, user_id: str) -> bool:
    """Return True if ``canvas_id`` exists and belongs to ``user_id``.

    Guards against IDOR: the canvas CRUD functions previously queried by
    canvas_id only, so any authenticated user could read/modify/delete another
    user's canvas by guessing the id.

    Ownership is established by EITHER source of record:
      * ``Canvas.created_by`` — the authoritative creator (NOT NULL), and/or
      * ``CanvasAudit.user_id`` — the acting user, for any action that records
        authorship (create / update / present / restore / fork / mini_app_* …).

    Both are needed because the two are legitimately different users: the
    gallery lists every canvas the user has an audit row on, and a canvas
    CREATED by one user can then be EDITED by another (canvas co-editing; the
    office ``/present`` flow persists ONE Canvas row per file and every later
    presenter edits that same row). Trusting only ``created_by`` whenever a
    Canvas row existed made those canvases 404 on read/update/delete while the
    gallery kept listing them — live 2026-09-10: ``canvas_formulacheck01``
    (created_by a test member, newest audit row the admin) 404'd on GET and on
    the gallery's DELETE.

    Agent-created canvases (present_markdown & friends) historically write
    ONLY a CanvasAudit row — no Canvas row exists for them — and are covered by
    the same audit-trail branch.

    Event-only rows (``_EVENT_ONLY_ACTIONS``) are ignored, so a form submitter
    gains nothing. IDOR protection is otherwise unchanged: a user with neither
    a matching Canvas row nor an authoring audit row is still denied.
    """
    from core.models import Canvas, CanvasAudit

    canvas = db.query(Canvas).filter(Canvas.id == canvas_id).first()
    if canvas is not None and canvas.created_by == user_id:
        return True

    authorship = (
        db.query(CanvasAudit)
        .filter(
            CanvasAudit.canvas_id == canvas_id,
            CanvasAudit.user_id == user_id,
            CanvasAudit.action_type.notin_(_EVENT_ONLY_ACTIONS),
        )
        .first()
    )
    return authorship is not None


def _scope_allows(scope_value: Any, principal_value: Any) -> bool:
    """Whether a canvas/audit scope admits the authenticated principal.

    An unscoped canvas (NULL/empty scope) is legacy and remains available to
    an authorized same-tenant editor. A real canvas scope admits only an exact
    principal match. A principal with no workspace/tenant claim is treated as
    the legacy ``default`` scope ONLY when the canvas itself is unscoped or
    ``default`` — a real foreign scope is never silently mapped into default.
    """
    scope = str(scope_value or "").strip()
    principal = str(principal_value or "").strip()
    if not scope:
        return True
    if principal:
        return scope == principal
    return scope.lower() == "default"


def canvas_write_scope_error(
    db,
    canvas_id: str,
    user_id: str,
    tenant_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
    target_audit_id: Optional[str] = None,
    lock: bool = False,
) -> Optional[Dict[str, Any]]:
    """Return a pre-effect refusal for an out-of-scope canvas write.

    Read-only. The direct HTTP service calls this before dispatch and the
    writer calls it again inside the mutation transaction, so a separate
    preflight cannot create a TOCTOU window. Ownership is still the first
    gate; creator/audit authorship is not a cross-tenant or cross-workspace
    grant.

    The authoritative Canvas row carries the scope. A target audit (restore)
    must belong to the same canvas and tenant. New audit rows are stamped with
    the Canvas tenant, never a foreign audit's tenant.
    """
    from core.models import Canvas, CanvasAudit
    from sqlalchemy import desc

    canvas_query = db.query(Canvas).filter(Canvas.id == canvas_id)
    if lock:
        # Bind the scope decision to the same row version the append commits
        # against. SQLite ignores FOR UPDATE; PostgreSQL takes the row lock.
        canvas_query = canvas_query.with_for_update()
    canvas = canvas_query.first()
    if canvas is None:
        return {"http_status": 404, "error": f"Canvas {canvas_id} not found"}
    if not _verify_canvas_owner(db, canvas_id, user_id):
        return {"http_status": 404, "error": f"Canvas {canvas_id} not found"}

    if not _scope_allows(canvas.tenant_id, tenant_id):
        return {
            "http_status": 403,
            "error": "Canvas belongs to a different tenant",
        }
    if not _scope_allows(canvas.workspace_id, workspace_id):
        return {
            "http_status": 403,
            "error": "Canvas belongs to a different workspace",
        }

    latest = (
        db.query(CanvasAudit)
        .filter(CanvasAudit.canvas_id == canvas_id)
        .order_by(desc(CanvasAudit.created_at), desc(CanvasAudit.id))
        .first()
    )
    if latest is None:
        return {"http_status": 404, "error": f"Canvas {canvas_id} not found"}

    if target_audit_id:
        target = (
            db.query(CanvasAudit)
            .filter(
                CanvasAudit.id == str(target_audit_id),
                CanvasAudit.canvas_id == canvas_id,
            )
            .first()
        )
        if target is None:
            return {"http_status": 404, "error": "Version not found"}
        if not _scope_allows(target.tenant_id, canvas.tenant_id):
            return {
                "http_status": 403,
                "error": "Version belongs to a different tenant",
            }
    return None


def _latest_canvas_audit(db, canvas_id: str, *, lock: bool = False):
    """Newest audit row, with the same ``created_at, id`` tiebreak every
    other canvas read uses.

    Delete/undelete historically ordered by ``created_at`` only, so a
    legacy same-second tie could pick the wrong state. The order is part of
    the lifecycle contract now, not an accident of UUID ordering.
    """
    from core.models import CanvasAudit
    from sqlalchemy import desc

    query = db.query(CanvasAudit).filter(
        CanvasAudit.canvas_id == canvas_id)
    if lock:
        query = query.with_for_update()
    return query.order_by(
        desc(CanvasAudit.created_at), desc(CanvasAudit.id)).first()


def latest_canvas_content_audit(db, canvas_id: str):
    """Newest non-delete row that actually carries a canvas body.

    Contentless event rows (``email_send`` / ``email_send_attempt``) append
    after the real revision. The lifecycle source row must be the same one
    ``read_canvas`` would serve, or undelete would restore an event stamp
    instead of the user's content.
    """
    from core.models import CanvasAudit
    from sqlalchemy import desc

    try:
        rows = (
            db.query(CanvasAudit)
            .filter(
                CanvasAudit.canvas_id == canvas_id,
                CanvasAudit.action_type.notin_(
                    ("delete",) + _EVENT_ONLY_ACTIONS),
            )
            .order_by(desc(CanvasAudit.created_at), desc(CanvasAudit.id))
            .limit(50)
            .all()
        )
    except Exception:  # noqa: BLE001 - a legacy shape has no content row
        return None
    for row in rows or []:
        details = row.details_json or {}
        if _audit_content(details) is not None:
            return row
    return None


def _audit_content(details: Any) -> Any:
    """Body from audit details, preserving falsy-but-valid values."""
    if not isinstance(details, dict):
        return None
    for key in ("content", "data"):
        if key in details and details[key] is not None:
            return details[key]
    return None


def canvas_lifecycle_scope_error(
    db,
    canvas_id: str,
    user_id: str,
    tenant_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
    *,
    lock: bool = False,
) -> Optional[Dict[str, Any]]:
    """Scope gate for the delete/undelete lifecycle writers.

    The accepted update/restore gate (``canvas_write_scope_error``) assumes a
    ``Canvas`` mirror exists. Agent-created canvases are audit-only, so the
    lifecycle gate must authorize those against the newest audit tenant
    instead of 404-ing a supported path. The rules are otherwise the same:

    * ownership is still the FIRST gate (creator or historical co-editor);
    * a Canvas-backed canvas is authorized against its current
      tenant/workspace snapshot (``_scope_allows`` incl. Personal null/default);
    * an audit-only canvas is authorized against the newest audit tenant and
      its workspace is legacy/unqualified — never a foreign-scope grant.
    """
    from core.models import Canvas

    canvas_query = db.query(Canvas).filter(Canvas.id == canvas_id)
    if lock:
        canvas_query = canvas_query.with_for_update()
    canvas = canvas_query.first()

    if not _verify_canvas_owner(db, canvas_id, user_id):
        return {"http_status": 404, "error": f"Canvas {canvas_id} not found"}

    latest = _latest_canvas_audit(db, canvas_id, lock=lock)
    if latest is None:
        return {"http_status": 404, "error": f"Canvas {canvas_id} not found"}

    if canvas is not None:
        if not _scope_allows(canvas.tenant_id, tenant_id):
            return {
                "http_status": 403,
                "error": "Canvas belongs to a different tenant",
            }
        if not _scope_allows(canvas.workspace_id, workspace_id):
            return {
                "http_status": 403,
                "error": "Canvas belongs to a different workspace",
            }
        return None

    # Audit-only canvas: the newest audit tenant is the only scope evidence.
    # A workspace claim cannot be checked against a row that has no workspace
    # column, so it is recorded as legacy rather than treated as a grant.
    if not _scope_allows(latest.tenant_id, tenant_id):
        return {
            "http_status": 403,
            "error": "Canvas belongs to a different tenant",
        }
    return None


def canvas_lifecycle_snapshot(
    db,
    canvas_id: str,
    user_id: str,
    tenant_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Read-only identity/material snapshot frozen before a lifecycle write.

    The service uses this to bind one logical operation to the exact scope,
    prior row, tombstone and source content before dispatch. The writer
    repeats every check inside its own transaction; this snapshot is not
    authority, only the expectation the verifier will grade.
    """
    from core.models import Canvas
    from core.oracle.postcondition_verifiers import canvas_content_digest

    scope_error = canvas_lifecycle_scope_error(
        db, canvas_id, user_id, tenant_id, workspace_id)
    if scope_error:
        return scope_error

    canvas = db.query(Canvas).filter(Canvas.id == canvas_id).first()
    latest = _latest_canvas_audit(db, canvas_id)
    if latest is None:
        return {"http_status": 404, "error": f"Canvas {canvas_id} not found"}

    latest_details = latest.details_json or {}
    if not isinstance(latest_details, dict):
        latest_details = {}
    source = latest_canvas_content_audit(db, canvas_id)
    source_details = (
        source.details_json or {} if source is not None else {})
    if not isinstance(source_details, dict):
        source_details = {}
    content = _audit_content(source_details)
    try:
        digest = (
            canvas_content_digest(content) if content is not None else "")
    except Exception:  # noqa: BLE001 - unreadable material is missing proof
        digest = ""

    is_tombstone = str(latest.action_type or "") == "delete"
    return {
        "canvas_id": canvas_id,
        "mirror": canvas is not None,
        "canvas_tenant_id": str(
            getattr(canvas, "tenant_id", "") or "") if canvas is not None else "",
        "canvas_workspace_id": str(
            getattr(canvas, "workspace_id", "") or "") if canvas is not None else "",
        "authoritative_tenant_id": str(
            (getattr(canvas, "tenant_id", None) if canvas is not None else None)
            or latest.tenant_id or ""),
        "latest_audit_id": str(latest.id),
        "latest_action_type": str(latest.action_type or ""),
        "tombstone_audit_id": str(latest.id) if is_tombstone else "",
        "tombstone_prior_audit_id": (
            str(latest_details.get("prior_audit_id") or "")
            if is_tombstone else ""),
        "tombstone_source_audit_id": (
            str(latest_details.get("source_audit_id") or "")
            if is_tombstone else ""),
        "tombstone_content_sha256": (
            str(latest_details.get("content_sha256") or "")
            if is_tombstone else ""),
        "tombstone_operation_id": (
            str(latest_details.get("operation_id") or "")
            if is_tombstone else ""),
        "source_audit_id": str(source.id) if source is not None else "",
        "content_sha256": digest,
        "canvas_type": str(
            latest.canvas_type
            or (getattr(source, "canvas_type", None) if source is not None else None)
            or "generic"),
        "title": source_details.get("title") if source is not None else None,
    }


def canvas_lifecycle_owner_error(
    db,
    canvas_id: str,
    user_id: str,
) -> Optional[Dict[str, Any]]:
    """Ownership/latest-only first gate for the verified lifecycle consumer.

    Ownership remains the first gate, exactly as in the existing owner or
    historical-coeditor policy: a non-owner gets 404 without learning whether
    the User is active. Only an owner/coeditor proceeds to the active-User
    authority checks. This keeps the legacy IDOR response and lets the
    verified path distinguish "not yours" from "your account is inactive".
    """
    if not _verify_canvas_owner(db, canvas_id, user_id):
        return {"http_status": 404, "error": f"Canvas {canvas_id} not found"}
    if _latest_canvas_audit(db, canvas_id) is None:
        return {"http_status": 404, "error": f"Canvas {canvas_id} not found"}
    return None


def _raw_exact(column, value: Any):
    """Exact raw-value predicate for an actor scope column.

    NULL, empty string and ``default`` are distinct stored values. The
    authorization policy treats null/empty/default as legacy, but a concurrent
    move between any of them is still a move and must fail the claim.
    """
    if value is None:
        return column.is_(None)
    return column == str(value)


def active_canvas_actor(db, user_id: Optional[str]) -> Dict[str, Any]:
    """Load the authoritative current actor for a verified canvas write.

    The current User row — not the request/context scope — is authority. A
    missing, unreadable, inactive or status-changed actor is refused; there is
    no context-scope fallback. The returned raw tenant/workspace/status/
    is_active snapshot is frozen by the writer's guarded claim in the SAME
    transaction as the lifecycle CAS and append.
    """
    from core.models import User

    actor_id = str(user_id or "").strip()
    if not actor_id:
        return {
            "ok": False,
            "http_status": 403,
            "error": "Acting user is required",
        }
    try:
        user = db.query(User).filter(User.id == actor_id).first()
    except Exception as exc:  # noqa: BLE001 - unreadable is not permission
        logger.warning(
            "canvas actor authority read failed: %s", type(exc).__name__)
        return {
            "ok": False,
            "http_status": 503,
            "error": "Acting user could not be verified",
        }
    if user is None:
        return {
            "ok": False,
            "http_status": 403,
            "error": "Acting user not found",
        }
    raw_status = getattr(user, "status", "")
    status = str(getattr(raw_status, "value", raw_status) or "")
    is_active = bool(getattr(user, "is_active", False))
    if status != "active" or not is_active:
        return {
            "ok": False,
            "http_status": 403,
            "error": "Acting user is not active",
            "user_found": True,
            "status": status,
            "is_active": is_active,
        }
    return {
        "ok": True,
        "user": user,
        "user_found": True,
        "id": str(user.id),
        "tenant_id": getattr(user, "tenant_id", None),
        "workspace_id": getattr(user, "workspace_id", None),
        "status": status,
        "is_active": is_active,
    }


def _claim_canvas_actor(db, actor: Dict[str, Any]) -> bool:
    """Bind the write transaction to the exact active User snapshot.

    The guarded no-op UPDATE is the actor linearization point. It matches the
    exact raw tenant/workspace (NULL distinct from empty), the exact status
    string, and ``is_active=True``. A move/deactivation committed before the
    claim makes it match zero rows; a change after the claim waits for this
    transaction (PostgreSQL row lock / SQLite write reservation). The caller
    rolls back on failure, preserving the winning User change.
    """
    from sqlalchemy import update

    from core.models import User

    statement = (
        update(User)
        .where(
            User.id == str(actor["id"]),
            User.is_active.is_(True),
            User.status == str(actor["status"]),
            _raw_exact(User.tenant_id, actor.get("tenant_id")),
            _raw_exact(User.workspace_id, actor.get("workspace_id")),
        )
        .values(updated_at=User.updated_at)
    )
    with db.no_autoflush:
        try:
            result = db.execute(statement)
        except Exception as exc:  # noqa: BLE001 - unreadable claim is refusal
            logger.warning(
                "canvas actor authority claim failed: %s", type(exc).__name__)
            return False
        if result.rowcount != 1:
            return False
    return True


def claim_canvas_actor(db, actor: Dict[str, Any]) -> bool:
    """Public name for the established canvas actor linearization claim.

    Specialized canvas families reuse this exact guarded User update; no
    second actor/authority store is introduced.
    """
    return _claim_canvas_actor(db, actor)


def _optional_identifier(value: Any) -> Optional[str]:
    """Normalize one optional server identifier without inventing a value."""
    text = str(value).strip() if value is not None else ""
    return text or None


def canonical_submit_material(
    canvas_id: str,
    form_data: Any,
    *,
    actor_id: str,
    tenant_id: Any,
    workspace_id: Any,
    agent_id: Optional[str] = None,
    agent_execution_id: Optional[str] = None,
) -> Dict[str, Any]:
    """ONE canonical submission material shared by writer and verifier.

    Falsy-but-valid form values (``False`` / ``0`` / empty containers) and the
    raw actor tenant/workspace values are preserved exactly. Optional agent
    bindings are present as explicit ``None`` when absent, so a new request can
    never be confused with a replay of one that carried an agent.
    """
    return {
        "canvas_id": str(canvas_id),
        "form_data": form_data,
        "agent_id": _optional_identifier(agent_id),
        "agent_execution_id": _optional_identifier(agent_execution_id),
        "actor_id": str(actor_id),
        "tenant_id": tenant_id,
        "workspace_id": workspace_id,
    }


def submit_material_digest(
    canvas_id: str,
    form_data: Any,
    *,
    actor_id: str,
    tenant_id: Any,
    workspace_id: Any,
    agent_id: Optional[str] = None,
    agent_execution_id: Optional[str] = None,
) -> str:
    """Digest the exact canonical submission material."""
    from core.oracle.postcondition_verifiers import canvas_content_digest

    return canvas_content_digest(canonical_submit_material(
        canvas_id, form_data,
        actor_id=actor_id,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        agent_id=agent_id,
        agent_execution_id=agent_execution_id,
    ))


def deterministic_submit_audit_id(
    _actor_id: str, canvas_id: str, operation_id: str,
) -> str:
    """One ledger key per canvas/operation; actor remains bound in material.

    Existing operation lookup is canvas-scoped, including actor conflicts.
    Match that contract at the database primary key so competing actors cannot
    append twice. Canonical tuple encoding preserves opaque ID boundaries;
    delimiter concatenation confused canvas:part/op with canvas/part:op.
    """
    import json
    import uuid

    name = json.dumps(
        ["atom:canvas:submit", str(canvas_id), str(operation_id)],
        ensure_ascii=False, separators=(",", ":"),
    )
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


def _same_scope_value(actual: Any, expected: Any) -> bool:
    """Exact raw scope comparison (NULL, empty and 'default' stay distinct)."""
    return actual == expected


def _compatible_tenant(actual: Any, expected: Any) -> bool:
    """Preserve existing legacy scope admission without granting foreign scope."""
    return _scope_allows(actual, expected)


def _compatible_agent_workspace(actual: Any, expected: Any) -> bool:
    """Registry Personal aliases match the existing governance query policy."""
    if expected in (None, "default"):
        return actual in (None, "default")
    return actual == expected


def resolve_submit_agent(
    db: Any,
    actor: Dict[str, Any],
    agent_id: Optional[str] = None,
    agent_execution_id: Optional[str] = None,
    canvas_id: Optional[str] = None,
    lock: bool = False,
) -> Dict[str, Any]:
    """Resolve optional submission agent binds against the CURRENT actor.

    A supplied execution id must name the exact execution, agent and actor
    scope. A mismatch is a refusal, never a silently ignored binding. The
    caller runs the existing governance check separately when an agent is
    resolved.
    """
    from core.models import AgentExecution, AgentRegistry

    resolved_agent_id = _optional_identifier(agent_id)
    resolved_execution_id = _optional_identifier(agent_execution_id)
    execution = None
    if resolved_execution_id:
        try:
            query = db.query(AgentExecution).filter(
                AgentExecution.id == resolved_execution_id).populate_existing()
            if lock:
                query = query.with_for_update()
            execution = query.first()
        except Exception as exc:  # noqa: BLE001 - unreadable is refusal
            logger.warning(
                "canvas submit execution read failed: %s",
                type(exc).__name__)
            return {
                "ok": False,
                "http_status": 503,
                "error": "Agent execution could not be verified",
            }
        if execution is None:
            return {
                "ok": False,
                "http_status": 403,
                "error": "Agent execution not found",
            }
        if not _same_scope_value(
                getattr(execution, "workspace_id", None),
                actor.get("workspace_id")):
            return {
                "ok": False,
                "http_status": 403,
                "error": "Agent execution belongs to a different workspace",
            }
        if not _compatible_tenant(
                getattr(execution, "tenant_id", None),
                actor.get("tenant_id")):
            return {
                "ok": False,
                "http_status": 403,
                "error": "Agent execution belongs to a different tenant",
            }
        execution_agent_id = _optional_identifier(
            getattr(execution, "agent_id", None))
        if not execution_agent_id:
            return {
                "ok": False,
                "http_status": 403,
                "error": "Agent execution has no compatible agent",
            }
        if (resolved_agent_id
                and resolved_agent_id != execution_agent_id):
            return {
                "ok": False,
                "http_status": 403,
                "error": "Agent execution does not match the supplied agent",
            }
        metadata = getattr(execution, "metadata_json", None)
        if isinstance(metadata, dict):
            bound_canvas = _optional_identifier(metadata.get("canvas_id"))
            if bound_canvas and canvas_id and bound_canvas != str(canvas_id):
                return {
                    "ok": False,
                    "http_status": 403,
                    "error": "Agent execution is bound to a different canvas",
                }
        resolved_agent_id = resolved_agent_id or execution_agent_id

    if not resolved_agent_id:
        return {
            "ok": True,
            "agent_id": None,
            "agent_execution_id": resolved_execution_id,
            "agent": None,
            "execution": execution,
        }

    try:
        query = db.query(AgentRegistry).filter(
            AgentRegistry.id == resolved_agent_id).populate_existing()
        if lock:
            query = query.with_for_update()
        agent = query.first()
    except Exception as exc:  # noqa: BLE001 - unreadable is refusal
        logger.warning(
            "canvas submit agent read failed: %s", type(exc).__name__)
        return {
            "ok": False,
            "http_status": 503,
            "error": "Agent could not be verified",
        }
    if agent is None:
        return {
            "ok": False,
            "http_status": 403,
            "error": "Agent not found",
        }
    if getattr(agent, "enabled", None) is not True:
        return {"ok": False, "http_status": 403, "error": "Agent is disabled"}
    if not _compatible_agent_workspace(
            getattr(agent, "workspace_id", None),
            actor.get("workspace_id")):
        return {
            "ok": False,
            "http_status": 403,
            "error": "Agent belongs to a different workspace",
        }
    if not _compatible_tenant(
            getattr(agent, "tenant_id", None), actor.get("tenant_id")):
        return {
            "ok": False,
            "http_status": 403,
            "error": "Agent belongs to a different tenant",
        }
    return {
        "ok": True,
        "agent_id": resolved_agent_id,
        "agent_execution_id": resolved_execution_id,
        "agent": agent,
        "execution": execution,
    }


def _submit_governance_error(db, actor: Dict[str, Any], agent_id: str) -> Optional[Dict[str, Any]]:
    """Run the EXISTING governance check, requiring an explicit allowed True."""
    try:
        from core.agent_governance_service import AgentGovernanceService

        check = AgentGovernanceService(
            db, workspace_id=actor.get("workspace_id"),
            tenant_id=actor.get("tenant_id")).can_perform_action(
            agent_id=agent_id,
            action_type="canvas_submit",
        )
    except Exception as exc:  # noqa: BLE001 - unreadable is not permission
        logger.warning(
            "canvas submit governance check failed: %s", type(exc).__name__)
        return {
            "http_status": 503,
            "error": "Agent governance could not be verified",
        }
    if (not isinstance(check, dict) or check.get("allowed") is not True
            or check.get("requires_human_approval") is not False):
        reason = (
            check.get("reason") if isinstance(check, dict) else None)
        return {
            "http_status": 403,
            "error": str(reason or "Agent governance denied"),
            "error_code": "GOVERNANCE_DENIED",
        }
    return None


def _submit_duplicate_result(
    db: Any,
    canvas_id: str,
    operation_id: str,
    actor_id: str,
    material_sha256: str,
) -> Optional[Dict[str, Any]]:
    """Classify an existing operation id without ever certifying row one.

    Multiple rows for one logical operation are ambiguous identity, not a
    replay. One row is a replay only when it is the same action, actor and
    exact material.
    """
    rows = find_operation_audits(db, canvas_id, operation_id)
    if not rows:
        return None
    if len(rows) > 1:
        return {
            "success": False,
            "conflict": True,
            "write_outcome": WRITE_NOT_ATTEMPTED,
            "http_status": 409,
            "operation_id": operation_id,
            "error": (
                "operation identity is ambiguous; multiple audit rows share "
                "it"),
        }
    existing = rows[0]
    details = existing.details_json or {}
    if isinstance(details, str):
        try:
            import json as _json

            details = _json.loads(details)
        except (TypeError, ValueError):
            details = {}
    if not isinstance(details, dict):
        details = {}
    stored_digest = str(details.get("material_sha256") or "")
    if (str(existing.action_type or "") != SUBMIT_ACTION
            or str(existing.user_id or "") != str(actor_id)
            or not stored_digest or stored_digest != str(material_sha256)):
        return {
            "success": False,
            "conflict": True,
            "write_outcome": WRITE_NOT_ATTEMPTED,
            "http_status": 409,
            "operation_id": operation_id,
            "audit_id": str(existing.id),
            "error": (
                "operation_id already used with different material or actor"),
        }
    submitted_at = details.get("submitted_at")
    return {
        "success": True,
        "already_applied": True,
        "replayed": True,
        "no_change": True,
        "write_outcome": WRITE_COMMITTED,
        "canvas_id": canvas_id,
        "audit_id": str(existing.id),
        "operation_id": operation_id,
        "action_type": SUBMIT_ACTION,
        "agent_id": details.get("agent_id"),
        "agent_execution_id": details.get("agent_execution_id"),
        "material_sha256": stored_digest,
        "submitted_at": submitted_at,
        "message": "Canvas submission already applied",
    }


def _submit_canvas_guard_cas(
    db: Any,
    canvas_id: str,
    expected_tenant: Any,
    expected_workspace: Any,
) -> bool:
    """Linearize the submission against the exact live Canvas snapshot.

    A no-op guarded DML binds the transaction to the raw tenant/workspace and
    the active status. A move/deactivation/deletion that lands before this
    point matches zero rows; the caller rolls back with no audit effect.
    """
    from sqlalchemy import update

    from core.models import Canvas

    statement = (
        update(Canvas)
        .where(
            Canvas.id == canvas_id,
            _raw_exact(Canvas.tenant_id, expected_tenant),
            _raw_exact(Canvas.workspace_id, expected_workspace),
            Canvas.status == "active",
        )
        .values(status=Canvas.status)
    )
    with db.no_autoflush:
        try:
            result = db.execute(statement)
        except Exception as exc:  # noqa: BLE001 - unreadable is refusal
            logger.warning(
                "canvas submit guard failed: %s", type(exc).__name__)
            return False
        return result.rowcount == 1


def _audit_scope_claim_cas(
    db,
    canvas_id: str,
    expected_audit_id: str,
    expected_tenant: Any,
) -> bool:
    """Bind an audit-only lifecycle append to the authorized audit row.

    There is no Canvas mirror to lock, so the newest authorized audit row is
    the reservation: a same-tenant move that replaced it (or a foreign tenant
    stamp) makes the guarded DML match zero rows and the caller rolls back
    before effect.
    """
    from sqlalchemy import update

    from core.models import CanvasAudit

    statement = (
        update(CanvasAudit)
        .where(
            CanvasAudit.id == str(expected_audit_id),
            CanvasAudit.canvas_id == canvas_id,
            CanvasAudit.tenant_id == str(expected_tenant or ""),
        )
        .values(action_type=CanvasAudit.action_type)
    )
    with db.no_autoflush:
        result = db.execute(statement)
        if result.rowcount != 1:
            db.rollback()
            return False
    return True


def deleted_canvas_ids(db, canvas_ids) -> set:
    """Subset of ``canvas_ids`` whose NEWEST audit row is a delete tombstone.

    The delete path is append-only (``delete_canvas``), so a deleted canvas
    keeps ``Canvas.status == "active"`` and is recognizable ONLY by the latest
    row of its trail (``restore_deleted_canvas`` appends past the tombstone).
    Callers that touch a canvas outside this module — the office file→canvas
    fan-out, office canvas reuse — must consult this, or they silently
    un-delete a canvas the user removed: live 2026-09-10, the duplicate office
    canvas ``canvas_c7b3491aebf8`` was deleted at 13:46:10 and an agent file
    edit appended an "update" row at 14:04:10, putting the card back in the
    gallery.

    One grouped query, dialect-portable (no window function needed); the
    created_at/id ordering matches ``list_canvases``' newest-row tiebreak.
    """
    wanted = [cid for cid in canvas_ids if cid]
    if not wanted:
        return set()

    from core.models import CanvasAudit
    from sqlalchemy import desc

    rows = (
        db.query(CanvasAudit.canvas_id, CanvasAudit.action_type)
        .filter(CanvasAudit.canvas_id.in_(wanted))
        .order_by(
            CanvasAudit.canvas_id,
            desc(CanvasAudit.created_at),
            desc(CanvasAudit.id),
        )
        .all()
    )
    newest: Dict[str, str] = {}
    for canvas_id, action_type in rows:
        newest.setdefault(canvas_id, action_type)
    return {cid for cid, action in newest.items() if action == "delete"}


def _body_from_details(details: Any) -> tuple[bool, Any]:
    """Return (key_present, value) preserving falsy-but-valid bodies."""
    if not isinstance(details, dict):
        return False, None
    if "content" in details:
        return True, details.get("content")
    if "data" in details:
        return True, details.get("data")
    return False, None


_VISIBLE_SCAN_BATCH = 200


def visible_canvas_material(db: Any, canvas_id: str) -> Dict[str, Any]:
    """Resolve exactly what ``read_canvas`` serves, for read AND restore.

    The audit trail is scanned in the same ``created_at DESC, id DESC`` order
    the reader uses. Content-bearing rows at the SAME timestamp as the newest
    event row remain eligible (the old reader's ``created_at < latest``
    fallback skipped them). The fallback streams bounded keyset-like batches
    with no total cap: a body behind more than 10/50 event or metadata rows is
    still found. Event-only actions use the existing ``_EVENT_ONLY_ACTIONS``
    contract; sent-email rows are normally contentless and are skipped by
    key presence, not by a second drifting action list. Falsy bodies
    (``""``/``0``/``[]``/``{}``) are preserved by key presence, not truthiness.
    """
    from core.models import Canvas, CanvasAudit
    from sqlalchemy import desc

    latest = _latest_canvas_audit(db, canvas_id)
    if latest is None:
        return {"success": False, "error": f"Canvas {canvas_id} not found"}
    latest_action = str(latest.action_type or "")
    if latest_action == "delete":
        return {
            "success": False,
            "error": "Canvas has been deleted",
            "deleted": True,
        }

    latest_details = dict(latest.details_json or {})
    details = dict(latest_details)
    audit_canvas_type = latest.canvas_type
    content_audit = None

    # The latest body row IS the content provenance. Event-only rows are not
    # authorship even if a payload happens to carry a body-shaped key.
    if latest_action not in _EVENT_ONLY_ACTIONS:
        found, raw_content = _body_from_details(latest_details)
        if found:
            content_audit = latest
    else:
        found, raw_content = False, None

    if not found:
        # Stream in bounded batches; no total cap and no all-versions
        # materialization before the first content row is found.
        rows = (
            db.query(CanvasAudit)
            .filter(CanvasAudit.canvas_id == canvas_id)
            .order_by(desc(CanvasAudit.created_at), desc(CanvasAudit.id))
            .yield_per(_VISIBLE_SCAN_BATCH)
        )
        for row in rows:
            if str(row.id) == str(latest.id):
                continue
            if str(row.action_type or "") in (
                    ("delete",) + _EVENT_ONLY_ACTIONS):
                continue
            row_details = dict(row.details_json or {})
            row_found, row_content = _body_from_details(row_details)
            if not row_found:
                continue
            content_audit = row
            details = dict(row_details)
            if latest_details.get("type_pinned"):
                details["type_pinned"] = latest_details["type_pinned"]
            audit_canvas_type = row.canvas_type
            raw_content = row_content
            found = True
            break

    if not found:
        canvas_row = db.query(Canvas).filter(Canvas.id == canvas_id).first()
        if canvas_row is not None and canvas_row.content is not None:
            raw_content = canvas_row.content
            content_audit = None

    # Preserve the reader's falsy-body contract: a present-but-None body
    # falls back to the details shape, exactly as before.
    content = raw_content if raw_content is not None else details

    # Email draft-state read (same normalization as the reader).
    try:
        _draft = details.get("draft")
        if isinstance(content, dict) and isinstance(_draft, dict):
            updates = {}
            # Legacy Canvas-row content (no content-bearing audit) may carry
            # the draft body only. For a content-bearing audit, a present
            # canonical key is authoritative — an explicit empty body/to/cc/
            # subject must not be resurrected from stale nested draft data.
            if content_audit is None or "body" not in content:
                current_body = content.get("body")
                if (not isinstance(current_body, str)
                        or not current_body.strip()):
                    draft_body = _draft.get("body")
                    if isinstance(draft_body, str) and draft_body.strip():
                        updates["body"] = draft_body
            if "subject" not in content:
                draft_subject = _draft.get("subject")
                if draft_subject:
                    updates["subject"] = draft_subject
            if "to" not in content:
                draft_to = _draft.get("to_emails")
                if draft_to:
                    updates["to"] = ", ".join(str(item) for item in draft_to)
            if "cc" not in content:
                draft_cc = _draft.get("cc_emails")
                if draft_cc:
                    updates["cc"] = ", ".join(str(item) for item in draft_cc)
            if updates:
                content = {**content, **updates}
    except Exception:  # noqa: BLE001 — read normalization only
        pass

    # Office snapshot refresh (same as the reader).
    try:
        if (isinstance(content, dict)
                and content.get("office_file")
                and str(content.get("format") or "").lower() in ("xlsx", "xlsm")
                and not content.get("sheets_complete")):
            from core.office_sync_service import OfficeSyncService

            fresh = OfficeSyncService._read_structured_content(
                str(content["office_file"]))
            if fresh:
                content = {**content, **fresh}
    except Exception as office_err:  # noqa: BLE001 — read fallback only
        logger.debug(f"office snapshot refresh skipped: {office_err}")

    from core.chat_draft_classifier import coerce_email_canvas

    if details.get("type_pinned"):
        canvas_type = audit_canvas_type
    else:
        canvas_type, content = coerce_email_canvas(audit_canvas_type, content)

    return {
        "success": True,
        "latest": latest,
        "latest_details": latest_details,
        "content_audit": content_audit,
        "details": details,
        "content": content,
        "title": details.get("title"),
        "canvas_type": canvas_type,
        "action_type": latest.action_type,
        "audit_id": str(content_audit.id) if content_audit else None,
        "revision_audit_id": str(latest.id),
        "operation_id": (details or {}).get("operation_id"),
        "review_status": (details or {}).get("review_status", "unknown"),
        "created_at": (
            content_audit.created_at.isoformat()
            if content_audit and content_audit.created_at else None
        ),
    }


async def read_canvas(
    user_id: str,
    canvas_id: str,
) -> Dict[str, Any]:
    """Read the current content/state of a canvas by ID.

    Reads the latest CanvasAudit row for the canvas (the audit trail IS the
    source of truth). Returns the content, canvas_type, and metadata.

    Args:
        user_id: User requesting the action
        canvas_id: The canvas ID (from a previous present_* call)
    """
    try:
        from core.database import get_db_session

        with get_db_session() as db:
            # IDOR guard: only the owner may read this canvas.
            if not _verify_canvas_owner(db, canvas_id, user_id):
                return {"success": False, "error": f"Canvas {canvas_id} not found"}

            material = visible_canvas_material(db, canvas_id)
            if not material.get("success"):
                return material
            return {
                "success": True,
                "canvas_id": canvas_id,
                "canvas_type": material["canvas_type"],
                "content": material["content"],
                "title": material["title"],
                "action_type": material["action_type"],
                "audit_id": material["audit_id"],
                # Content provenance can predate an event row. Conditional
                # writes must bind the actual latest revision, not that body.
                "revision_audit_id": material["revision_audit_id"],
                "operation_id": material.get("operation_id"),
                "review_status": material.get("review_status", "unknown"),
                "created_at": material.get("created_at"),
            }
    except Exception as e:
        logger.error(f"Canvas read failed: {e}")
        return {"success": False, "error": str(e)}


def _operation_audit_row(db: Any, canvas_id: str, operation_id: str):
    from core.models import CanvasAudit
    from sqlalchemy import desc

    try:
        from core.sql_json import json_field_equals

        predicate = json_field_equals(
            db, CanvasAudit.details_json, "$.operation_id", operation_id)
        query = db.query(CanvasAudit).filter(
            CanvasAudit.canvas_id == canvas_id,
        )
        if predicate is not None:
            query = query.filter(predicate)
        return query.order_by(
            desc(CanvasAudit.created_at), desc(CanvasAudit.id),
        ).first()
    except Exception:
        try:
            rows = db.query(CanvasAudit).filter(
                CanvasAudit.canvas_id == canvas_id,
            ).all()
            for row in rows or []:
                details = row.details_json or {}
                if details.get("operation_id") == operation_id:
                    return row
        except Exception:
            return None
    return None


def find_operation_audit(db: Any, canvas_id: str, operation_id: str):
    """Public lookup for the direct verified-write service."""
    return _operation_audit_row(db, canvas_id, operation_id)


def find_operation_audits(
    db: Any, canvas_id: str, operation_id: str,
) -> List[Any]:
    """ALL audit rows carrying one logical operation id, newest first.

    A logical operation id must name one durable event. Duplicate rows for
    one key are ambiguous identity, not a replay: callers fail closed rather
    than certifying whichever row happens to sort first.
    """
    from core.models import CanvasAudit
    from sqlalchemy import desc

    try:
        from core.sql_json import json_field_equals

        predicate = json_field_equals(
            db, CanvasAudit.details_json, "$.operation_id", operation_id)
        query = db.query(CanvasAudit).filter(
            CanvasAudit.canvas_id == canvas_id)
        if predicate is not None:
            query = query.filter(predicate)
        return query.order_by(
            desc(CanvasAudit.created_at), desc(CanvasAudit.id)).all() or []
    except Exception:
        try:
            rows = db.query(CanvasAudit).filter(
                CanvasAudit.canvas_id == canvas_id,
            ).all()
            matches = []
            for row in rows or []:
                details = row.details_json or {}
                if (isinstance(details, dict)
                        and details.get("operation_id") == operation_id):
                    matches.append(row)
            matches.sort(
                key=lambda row: (
                    str(getattr(row, "created_at", "") or ""),
                    str(getattr(row, "id", "") or "")),
                reverse=True)
            return matches
        except Exception:
            return []


def canonical_update_content(
    latest: Any,
    requested_type: Optional[str],
    content: Any,
    manual_retype: bool = False,
):
    """Resolve the content the update tool will persist.

    ONE representation shared by the writer and the direct-HTTP verifier.
    The type rules are the tool's established rules: manual retype wins and
    pins; an existing pin survives; a generic request preserves the canvas's
    own type; otherwise the same email coercion runs. Returns
    ``(canvas_type, content)``.
    """
    latest_details = dict(getattr(latest, "details_json", None) or {})
    latest_type = getattr(latest, "canvas_type", None)
    requested = (requested_type or "").strip().lower()
    if manual_retype:
        return requested or "generic", content
    if latest_details.get("type_pinned"):
        return latest_type, content
    if requested in ("", "generic") and latest_type:
        canvas_type = latest_type
    else:
        canvas_type = requested
    from core.chat_draft_classifier import coerce_email_canvas

    return coerce_email_canvas(canvas_type, content)


def _scope_cas_predicates(
    canvas_id: str,
    expected_tenant: Any,
    expected_workspace: Any,
):
    """Database predicates matching the authorized canvas scope snapshot.

    Mirrors ``_scope_allows`` exactly, including the legacy null/default
    policy. A scope move after the authorization read makes the guarded DML
    match zero rows instead of writing into the new scope.
    """
    from sqlalchemy import or_

    from core.models import Canvas

    tenant = str(expected_tenant or "").strip()
    workspace = str(expected_workspace or "").strip()
    predicates = [Canvas.id == canvas_id]
    # Bind the EXACT snapshot value. Authorization treats a null/empty scope
    # as legacy/default, but a concurrent move between null, empty and
    # "default" is still a scope move and must match zero rows.
    if tenant:
        predicates.append(Canvas.tenant_id == tenant)
    else:
        predicates.append(or_(
            Canvas.tenant_id.is_(None),
            Canvas.tenant_id == "",
        ))
    if workspace:
        predicates.append(Canvas.workspace_id == workspace)
    else:
        predicates.append(or_(
            Canvas.workspace_id.is_(None),
            Canvas.workspace_id == "",
        ))
    return predicates


def _scope_claim_cas(
    db: Any,
    canvas_row: Any,
    canvas_id: str,
    expected_tenant: Any,
    expected_workspace: Any,
) -> bool:
    """Acquire the write reservation under the authorized scope.

    Used when the review is not mirrored (pending review): the no-op guarded
    UPDATE still binds the transaction to the scope snapshot and gives SQLite
    its write reservation. Zero matches means the scope moved after the final
    check; the caller rolls back and refuses before effect.
    """
    from sqlalchemy import update

    from core.models import Canvas

    statement = (
        update(Canvas)
        .where(*_scope_cas_predicates(
            canvas_id, expected_tenant, expected_workspace))
        .values(last_edited_at=Canvas.last_edited_at)
    )
    with db.no_autoflush:
        result = db.execute(statement)
        if result.rowcount != 1:
            db.rollback()
            return False
        if canvas_row is not None and canvas_row in db:
            db.expire(canvas_row)
    return True


def _mirror_accepted_canvas_cas(
    db: Any,
    canvas_row: Any,
    canvas_id: str,
    content: Any,
    canvas_type: str,
    title: Optional[str],
    user_id: str,
    expected_tenant: Any,
    expected_workspace: Any,
) -> bool:
    """Conditional accepted-mirror write bound to the authorized scope.

    The guarded UPDATE is the transaction's linearization point: a scope move
    committed after the final check makes it match zero rows, so the pending
    audit/mirror work is rolled back and the caller refuses before effect.
    """
    from datetime import datetime, timezone

    from sqlalchemy import update

    from core.models import Canvas

    values: Dict[str, Any] = {
        "content": content,
        "last_edited_by": user_id,
        "last_edited_at": datetime.now(timezone.utc),
    }
    if canvas_type:
        values["canvas_type"] = canvas_type
    if title is not None:
        values["name"] = title
    statement = (
        update(Canvas)
        .where(*_scope_cas_predicates(
            canvas_id, expected_tenant, expected_workspace))
        .values(**values)
    )
    with db.no_autoflush:
        result = db.execute(statement)
        if result.rowcount != 1:
            db.rollback()
            return False
        if canvas_row is not None and canvas_row in db:
            db.expire(canvas_row)
    return True


def canonical_restore_content(latest: Any, target: Any):
    """Resolve the content a restore will persist.

    ONE representation shared by the restore writer and the postcondition
    verifier: a pinned current canvas keeps its type and raw target content;
    otherwise the target's own type (falling back to the current type) goes
    through the same email coercion as a read/update. Returns
    ``(canvas_type, content)``.
    """
    target_details = dict(getattr(target, "details_json", None) or {})
    latest_details = dict(getattr(latest, "details_json", None) or {})
    content = target_details.get("content", target_details.get("data"))
    if latest_details.get("type_pinned"):
        return getattr(latest, "canvas_type", None), content
    canvas_type = (
        getattr(target, "canvas_type", None)
        or getattr(latest, "canvas_type", None)
        or "generic")
    from core.chat_draft_classifier import coerce_email_canvas

    return coerce_email_canvas(canvas_type, content)


def _mirror_accepted_canvas(
    db: Any,
    canvas_id: str,
    content: Any,
    canvas_type: str,
    title: Optional[str],
    user_id: str,
) -> None:
    from datetime import datetime, timezone
    from core.models import Canvas

    row = db.query(Canvas).filter(Canvas.id == canvas_id).first()
    if row is None:
        return
    row.content = content
    if canvas_type:
        row.canvas_type = canvas_type
    if title is not None:
        row.name = title
    row.last_edited_by = user_id
    row.last_edited_at = datetime.now(timezone.utc)


async def update_canvas_content(
    user_id: str,
    canvas_id: str,
    content: Any,
    canvas_type: str = "generic",
    title: Optional[str] = None,
    manual_retype: bool = False,
    operation_id: Optional[str] = None,
    expected_prior_audit_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
    scope_required: bool = False,
    bind_operation_material: bool = False,
    pending_review: bool = False,
    evidence_refs: Optional[List[str]] = None,
    postconditions: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Update the content of an existing canvas.

    Reads the latest CanvasAudit, merges the new content, and appends a new
    CanvasAudit row with action_type="update". Also broadcasts a WS update
    so the frontend reflects the change immediately.

    Works for ALL canvas types (sheets, email, docs, coding, terminal, etc.)
    — generalizes the docs-only update pattern.

    ``write_outcome`` — DID THIS CALL CHANGE ANYTHING?
    Every return carries it, because a `success: False` here is NOT evidence
    that the canvas is untouched, and callers turn exactly that into user-facing
    text ("the store refused, nothing was changed"). The append happens inside a
    context manager that commits on clean exit, and everything after the commit
    (refresh, the exit commit, the broadcast) can still raise — and an exception
    there is reported as a refusal while the row is already durable. So the store
    states which of three things happened:

      ``not_attempted``  refused before the append (IDOR, missing canvas,
                         deleted canvas, revision conflict). VERIFIED zero effect.
      ``committed``      the append is durable. VERIFIED.
      ``unknown``        the append was attempted and the outcome cannot be
                         established from here — a commit that raised (a lost
                         connection after the server committed is the classic
                         case) or a post-commit failure.

    Only ``not_attempted`` may be reported to a user as "nothing was changed".

    Args:
        user_id: User requesting the action
        canvas_id: The canvas ID to update
        content: New content (type depends on canvas_type)
        canvas_type: Canvas type (default "generic")
        title: Optional new title
        manual_retype: True when a HUMAN switched the canvas type in the UI
            (the escape hatch for a wrong classifier guess). Pins the choice
            into the audit row (``details.type_pinned``) and skips email
            coercion so the manual type survives every later read/save.
        operation_id: Optional stable id for the LOGICAL operation this
            write belongs to (e.g. a background turn continuation). Stamped
            into ``details_json.operation_id`` so "did THIS operation
            already land?" is a definitive audit query, not a timestamp
            inference (review 2026-09-22: audit timestamps are not
            idempotency keys).
        expected_prior_audit_id: Optional optimistic-concurrency token —
            the audit row id the caller planned against. Checked against
            the LATEST audit row inside this same DB session, immediately
            before the append: a mismatch means the canvas moved during the
            caller's planning/retry window and the write is REFUSED
            with a conflict marker instead of overwriting concurrent
            edits.
        pending_review: Optional review state for an agent proposal. Pending
            content remains readable from the audit trail but is not mirrored
            into the accepted ``canvases.content`` snapshot.
    """
    #: See the docstring. Advanced on the way to the commit and after it, so the
    #: except branch can distinguish "never tried" from "tried, outcome unknown".
    write_outcome = WRITE_NOT_ATTEMPTED
    try:
        from core.database import get_db_session
        from core.models import Canvas, CanvasAudit
        from sqlalchemy import desc

        with get_db_session() as db:
            # Snapshot the authorized scope BEFORE the final check. The
            # guarded UPDATE below binds the effect to this snapshot; a move
            # committed after the check must match zero rows.
            canvas_row = (
                db.query(Canvas).filter(Canvas.id == canvas_id).first()
            )
            expected_tenant = (
                str(canvas_row.tenant_id or "")
                if canvas_row is not None else "")
            expected_workspace = (
                str(canvas_row.workspace_id or "")
                if canvas_row is not None else "")
            if scope_required:
                actor = active_canvas_actor(db, user_id)
                if not actor.get("ok"):
                    return {"success": False, "write_outcome": write_outcome, "http_status": actor["http_status"], "error": actor["error"]}
                if not all(_scope_allows(actual, supplied) and _scope_allows(supplied, actual) for actual, supplied in ((actor["tenant_id"], tenant_id), (actor["workspace_id"], workspace_id))):
                    return {"success": False, "write_outcome": write_outcome, "http_status": 403, "error": "Caller scope does not match current actor"}
                # Authoritative scope gate in the SAME transaction as the
                # append. The conditional write below is the linearization
                # point; this check rejects a move already visible here.
                scope_error = canvas_write_scope_error(
                    db, canvas_id, user_id, tenant_id, workspace_id,
                    lock=True)
                if scope_error:
                    return {
                        "success": False,
                        "write_outcome": write_outcome,
                        **scope_error,
                    }
            elif not _verify_canvas_owner(db, canvas_id, user_id):
                # IDOR guard: only the owner may update this canvas.
                return {"success": False, "write_outcome": write_outcome,
                        "error": f"Canvas {canvas_id} not found"}

            if scope_required and not _claim_canvas_actor(db, actor):
                db.rollback()
                return {"success": False, "write_outcome": WRITE_NOT_ATTEMPTED, "http_status": 409, "error": "Actor authority changed before canvas write", "error_code": "AUTHORITY_CHANGED"}

            # Read the latest audit row for this canvas.
            latest = db.query(CanvasAudit).filter(
                CanvasAudit.canvas_id == canvas_id,
            ).order_by(
                desc(CanvasAudit.created_at), desc(CanvasAudit.id),
            ).first()

            if not latest:
                return {"success": False, "write_outcome": write_outcome,
                        "error": f"Canvas {canvas_id} not found"}

            if latest.action_type == "delete":
                return {"success": False, "write_outcome": write_outcome,
                        "error": "Cannot update a deleted canvas"}

            # Type resolution is shared with the direct-HTTP verifier:
            # manual retype wins and pins; an existing pin survives; a generic
            # request preserves the canvas's own type; otherwise the same
            # email coercion runs. ONE canonical persisted representation.
            requested_type = (canvas_type or "").strip().lower()
            canvas_type, content = canonical_update_content(
                latest, requested_type, content, manual_retype)

            review_status = "pending_review" if pending_review else "accepted"
            if operation_id:
                existing = _operation_audit_row(db, canvas_id, operation_id)
                if existing is not None:
                    existing_details = existing.details_json or {}
                    existing_status = existing_details.get("review_status", "unknown")
                    if bind_operation_material:
                        # A supplied logical-operation id is a retry, not a
                        # license to reuse the id for different material.
                        from core.oracle.postcondition_verifiers import (
                            canvas_content_digest,
                        )

                        existing_content = existing_details.get(
                            "content", existing_details.get("data"))
                        if (existing_status != "accepted"
                                or existing_content is None
                                or canvas_content_digest(existing_content)
                                != canvas_content_digest(content)
                                or (title is not None and existing_details.get("title") != title)):
                            return {
                                "success": False,
                                "conflict": True,
                                "write_outcome": write_outcome,
                                "error": (
                                    "operation_id already used with different "
                                    "material or is not an accepted save"),
                            }
                    duplicate_outcome = WRITE_COMMITTED
                    if existing_status == "accepted":
                        existing_content = existing_details.get(
                            "content", existing_details.get("data"))
                        # Only refresh the mirror when this operation's audit
                        # row is STILL the current version. A retry after a
                        # later edit must not clobber that newer content; the
                        # direct verified route reports the stale operation as
                        # unverified instead of claiming the current save.
                        if (existing_content is not None
                                and existing.id == latest.id):
                            if scope_required:
                                if not _mirror_accepted_canvas_cas(
                                        db, canvas_row, canvas_id,
                                        existing_content,
                                        existing.canvas_type,
                                        existing_details.get("title"),
                                        user_id, expected_tenant,
                                        expected_workspace):
                                    return {
                                        "success": False,
                                        "conflict": True,
                                        "write_outcome": WRITE_NOT_ATTEMPTED,
                                        "http_status": 409,
                                        "error": (
                                            "canvas scope changed after "
                                            "authorization; write refused"),
                                    }
                                write_outcome = WRITE_UNKNOWN
                                db.commit()
                                write_outcome = WRITE_COMMITTED
                                duplicate_outcome = write_outcome
                            else:
                                _mirror_accepted_canvas(
                                    db, canvas_id, existing_content,
                                    existing.canvas_type,
                                    existing_details.get("title"), user_id,
                                )
                    return {
                        "success": True,
                        "already_applied": True,
                        # This operation's content IS on the canvas — it landed
                        # on an earlier call. Not a new write, but not zero
                        # effect either, and a caller must not report it as
                        # "nothing changed".
                        "write_outcome": duplicate_outcome,
                        "canvas_id": canvas_id,
                        "canvas_type": existing.canvas_type,
                        "audit_id": existing.id,
                        "review_status": existing_status,
                        "message": "Canvas update already applied",
                    }

            # ATOMIC REVISION DOOR (2026-09-22): the caller planned against a
            # specific revision; if anything has appended since, refuse — a
            # background write over a concurrently-edited canvas is never
            # acceptable. Same DB session as the append below, so the
            # check-then-write window is the transaction itself.
            if expected_prior_audit_id and latest.id != expected_prior_audit_id:
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": write_outcome,
                    "error": (
                        "canvas changed since the edit was planned "
                        f"(expected audit {expected_prior_audit_id[:12]}…, "
                        f"latest {str(latest.id)[:12]}…) — write refused"),
                }

            # Merge new content into the existing details.
            details = dict(latest.details_json or {})
            details.pop("operation_id", None)
            details.pop("evidence_refs", None)
            details.pop("postconditions", None)
            # agent_execution_id binds the exact action that wrote its row,
            # like an OpenTelemetry execute-tool span — it is not canvas
            # state. This update has no execution binding of its own, and
            # none is inferred, so it must not inherit the previous action's.
            # A later authoritative binding will use a separate field.
            details.pop("agent_execution_id", None)
            details["content"] = content
            details["review_status"] = review_status
            if operation_id:
                details["operation_id"] = operation_id
            if evidence_refs:
                details["evidence_refs"] = list(dict.fromkeys(evidence_refs))[:50]
            if postconditions:
                details["postconditions"] = list(postconditions)[:50]
            if title is not None:
                details["title"] = title
            if manual_retype:
                details["type_pinned"] = True

            # Append a new audit row (append-only trail). The authoritative
            # Canvas tenant wins over a legacy audit row's tenant so a new
            # save cannot inherit a foreign scope (CanvasAudit.tenant_id is
            # NOT NULL). STRICT RECENCY: legacy audit rows carry
            # SECOND-precision
            # timestamps, so an update fired in the same second as the row it
            # supersedes tied on created_at and ordering could serve the OLD
            # content (same incident class as the delete tombstone — pinned
            # at least 1µs past the row it supersedes).
            from datetime import datetime as _dt, timezone as _tz, timedelta as _td

            _prev_ts = latest.created_at or _dt.min.replace(tzinfo=_tz.utc)
            if _prev_ts.tzinfo is None:
                _prev_ts = _prev_ts.replace(tzinfo=_tz.utc)
            new_audit = CanvasAudit(
                canvas_id=canvas_id,
                tenant_id=(
                    (canvas_row.tenant_id if canvas_row is not None else None)
                    or latest.tenant_id
                ),
                session_id=audit_session_id(None),
                agent_id=audit_agent_id(None),
                canvas_type=canvas_type,
                action_type="update",
                user_id=user_id,
                created_at=max(_dt.now(_tz.utc), _prev_ts + _td(microseconds=1)),
                details_json=details,
            )
            db.add(new_audit)
            if scope_required:
                if review_status == "accepted":
                    guarded = _mirror_accepted_canvas_cas(
                        db, canvas_row, canvas_id, content, canvas_type,
                        details.get("title"), user_id,
                        expected_tenant, expected_workspace)
                else:
                    guarded = _scope_claim_cas(
                        db, canvas_row, canvas_id,
                        expected_tenant, expected_workspace)
                if not guarded:
                    return {
                        "success": False,
                        "conflict": True,
                        "write_outcome": WRITE_NOT_ATTEMPTED,
                        "http_status": 409,
                        "error": (
                            "canvas scope changed after authorization; "
                            "write refused"),
                    }
            elif review_status == "accepted":
                _mirror_accepted_canvas(
                    db, canvas_id, content, canvas_type,
                    details.get("title"), user_id,
                )
            # From here the row is going to the database: past this point a
            # failure is NOT proof that nothing changed.
            write_outcome = WRITE_UNKNOWN
            db.commit()
            write_outcome = WRITE_COMMITTED
            db.refresh(new_audit)

        # Broadcast the update via WebSocket.
        await _broadcast_canvas_update(user_id, canvas_id, canvas_type, content, title if title is not None else details.get("title"), revision_audit_id=str(new_audit.id))

        logger.info(f"Updated canvas {canvas_id} ({canvas_type})")
        return {
            "success": True,
            "write_outcome": write_outcome,
            "canvas_id": canvas_id,
            "canvas_type": canvas_type,
            "audit_id": str(new_audit.id),
            "operation_id": operation_id,
            "review_status": review_status,
            "message": "Canvas updated successfully",
        }
    except Exception as e:
        logger.error(f"Canvas update failed: {e}")
        return {"success": False, "error": str(e), "write_outcome": write_outcome}


async def _broadcast_canvas_update(
    user_id: str,
    canvas_id: str,
    canvas_type: str,
    content: Any,
    title: Optional[str],
    revision_audit_id: Optional[str] = None,
) -> None:
    """WS broadcast shared by every write path (update, restore). Mirrors the
    present-flow contract: the email composer reads To/Cc/Subject from
    `metadata`. Best-effort — a broadcast failure never fails the write."""
    try:
        from core.websockets import manager as ws_manager

        broadcast_data = {
            "action": "update",
            "canvas_id": canvas_id,
            "component": canvas_type,
            "data": content,
            "title": title,
            **({"revision_audit_id": revision_audit_id} if revision_audit_id else {}),
        }
        if canvas_type == "email" and isinstance(content, dict):
            broadcast_data["metadata"] = {
                "to": content.get("to", ""),
                "cc": content.get("cc", ""),
                "subject": content.get("subject", ""),
            }
        from tools.canvas_tool import _user_broadcast_channels
        for channel in _user_broadcast_channels(user_id, audit_session_id(None)):
            await ws_manager.broadcast(channel, {
                "type": "canvas:update",
                "data": broadcast_data,
            })
    except Exception as ws_err:
        logger.debug(f"Canvas update WS broadcast skipped: {ws_err}")


_VERSION_PREVIEW_CHARS = 600
# Upper bound when a caller asks for FULL version content (agents reading a
# version before reverting). Generous enough for real drafts, tight enough
# that one version can't blow the agent's context window.
_VERSION_FULL_CONTENT_CHARS = 20000


def _serialize_version_text(content: Any, cap: Optional[int] = None) -> str:
    """Version content as bounded text for agent-facing listings."""
    if isinstance(content, str):
        text = content
    else:
        try:
            import json as _json

            text = _json.dumps(content, indent=2, default=str)
        except Exception:
            text = str(content)
    if cap is not None and len(text) > cap:
        return text[:cap] + "…(truncated)"
    return text


async def list_canvas_versions(
    user_id: str,
    canvas_id: str,
    limit: int = 20,
    include_content: bool = False,
) -> Dict[str, Any]:
    """List the version history of a canvas (newest first).

    Every write to a canvas appends a CanvasAudit row, so the audit trail IS
    the version history. Contentless event rows (email_send stamps, delete
    markers) are not versions and are skipped. The newest content-bearing
    row is flagged ``is_current`` — restoring to it would be a no-op.

    Companion to ``restore_canvas_version``: the agent lists versions
    (bounded previews identify each one), picks the right ``audit_id``, and
    restores. Owner-scoped like every other CRUD entry point.

    Args:
        user_id: User requesting the action
        canvas_id: The canvas ID
        limit: Max versions to return (default 20, capped at 50)
        include_content: Include each version's full content (bounded)
            instead of a short preview
    """
    try:
        from core.database import get_db_session
        from core.models import CanvasAudit
        from sqlalchemy import desc

        with get_db_session() as db:
            if not _verify_canvas_owner(db, canvas_id, user_id):
                return {"success": False, "error": f"Canvas {canvas_id} not found"}

            rows = (
                db.query(CanvasAudit)
                .filter(
                    CanvasAudit.canvas_id == canvas_id,
                    CanvasAudit.action_type != "delete",
                )
                .order_by(desc(CanvasAudit.created_at), desc(CanvasAudit.id))
                .limit(max(1, min(int(limit or 20), 50)))
                .all()
            )

            versions: list = []
            for r in rows:
                details = r.details_json or {}
                content = details.get("content", details.get("data"))
                if content is None:
                    continue  # an event stamp, not a version
                cap = _VERSION_FULL_CONTENT_CHARS if include_content else _VERSION_PREVIEW_CHARS
                entry = {
                    "audit_id": r.id,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                    "actor": "agent" if r.agent_id else "supervisor",
                    "action_type": r.action_type,
                    "title": details.get("title"),
                    "restored_from": (details.get("restored_from") or {}).get("audit_id")
                    if isinstance(details.get("restored_from"), dict)
                    else None,
                    "content": _serialize_version_text(content, cap),
                    "content_truncated": len(_serialize_version_text(content)) > cap,
                    "is_current": False,
                }
                versions.append(entry)

            if versions:
                versions[0]["is_current"] = True

            return {
                "success": True,
                "canvas_id": canvas_id,
                "versions": versions,
                "count": len(versions),
            }
    except Exception as e:
        logger.error(f"Canvas version list failed: {e}")
        return {"success": False, "error": str(e)}


async def restore_canvas_version(
    user_id: str,
    canvas_id: str,
    audit_id: str,
    operation_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
    scope_required: bool = False,
) -> Dict[str, Any]:
    """Restore an earlier version from the append-only audit trail.

    A restore is itself APPENDED as a new "update" row (nothing is rewritten
    or deleted — the pre-restore state stays in history as its own version),
    carrying `restored_from` provenance. Broadcasts the same WS update as a
    normal edit so every open canvas converges.

    No-op guard: restoring a version whose content equals the current
    content appends nothing and reports ``no_change`` — byte-identical
    "restores" were audit-trail noise that read to the user as an undo that
    did something (same rationale as the editor's no_change guard).

    Type resolution: the restored version's own canvas_type is authoritative
    for its content, EXCEPT when the canvas carries a human type pin
    (`type_pinned`) — the supervisor's manual choice outranks history.

    Carries the same ``write_outcome`` contract as `update_canvas_content`:
    a refusal is only a verified zero effect when the store says the append was
    never attempted.
    """
    write_outcome = WRITE_NOT_ATTEMPTED
    try:
        from core.database import get_db_session
        from core.models import Canvas, CanvasAudit

        with get_db_session() as db:
            # Authorized scope snapshot, captured before the final check.
            canvas_row = (
                db.query(Canvas).filter(Canvas.id == canvas_id).first()
            )
            expected_tenant = (
                str(canvas_row.tenant_id or "")
                if canvas_row is not None else "")
            expected_workspace = (
                str(canvas_row.workspace_id or "")
                if canvas_row is not None else "")
            if scope_required:
                # Same-transaction scope gate as the update path. The target
                # audit is checked against the authoritative canvas tenant.
                scope_error = canvas_write_scope_error(
                    db, canvas_id, user_id, tenant_id, workspace_id,
                    target_audit_id=str(audit_id), lock=True)
                if scope_error:
                    return {
                        "success": False,
                        "write_outcome": write_outcome,
                        **scope_error,
                    }
            elif not _verify_canvas_owner(db, canvas_id, user_id):
                # IDOR guard: only the owner may restore this canvas.
                return {"success": False, "write_outcome": write_outcome,
                        "error": f"Canvas {canvas_id} not found"}

            target = (
                db.query(CanvasAudit)
                .filter(CanvasAudit.id == str(audit_id), CanvasAudit.canvas_id == canvas_id)
                .first()
            )
            if not target:
                return {"success": False, "write_outcome": write_outcome,
                        "error": "Version not found"}
            if target.action_type == "delete":
                return {"success": False, "write_outcome": write_outcome,
                        "error": "Cannot restore a deletion marker"}

            target_details = target.details_json or {}
            content = target_details.get("content", target_details.get("data"))
            if content is None:
                return {"success": False, "write_outcome": write_outcome,
                        "error": "Version carries no restorable content"}

            # Resolve exactly the material read_canvas serves. This is the
            # same shared selection used by the reader: same-time content rows
            # are eligible, event-only rows never become content, falsy bodies
            # are preserved, and the scan is not capped at 10/50 rows.
            material = visible_canvas_material(db, canvas_id)
            if not material.get("success"):
                if material.get("deleted"):
                    return {"success": False, "write_outcome": write_outcome,
                            "error": "Cannot update a deleted canvas"}
                return {"success": False, "write_outcome": write_outcome,
                        "error": f"Canvas {canvas_id} not found"}

            latest = material["latest"]
            latest_details = dict(latest.details_json or {})
            visible_details = dict(material.get("details") or {})
            visible_content = material.get("content")
            visible_title = material.get("title")
            visible_type = material.get("canvas_type")

            # Canonical target material. A visible type pin outranks an
            # event-stamp latest row that carries no pin.
            if (visible_details.get("type_pinned")
                    and not latest_details.get("type_pinned")):
                canvas_type = visible_type
                content = target_details.get("content", target_details.get("data"))
            else:
                canvas_type, content = canonical_restore_content(latest, target)

            # No-change is ALL restored material: canonical body, resolved
            # type/pin policy, and an explicitly supplied title. A missing
            # title key preserves the existing current title semantics.
            target_has_title = "title" in target_details
            target_title = target_details.get("title")
            title_matches = (not target_has_title) or (target_title == visible_title)
            if (content == visible_content
                    and canvas_type == visible_type
                    and title_matches):
                return {
                    "success": True,
                    # Nothing appended, and nothing to append: VERIFIED zero
                    # effect for this restore.
                    "write_outcome": write_outcome,
                    "canvas_id": canvas_id,
                    "no_change": True,
                    "restored_from": audit_id,
                    "message": "Canvas is already at that version — nothing restored",
                }

            # Base the new row on the LATEST details (preserves send metadata,
            # pins, learning-loop state), then override restored material.
            new_details = dict(latest_details)
            new_details.pop("operation_id", None)
            new_details.pop("evidence_refs", None)
            new_details.pop("postconditions", None)
            # Same action-level rule as update_canvas_content: a restore is a
            # new action with no execution binding, so it must not inherit the
            # previous action's agent_execution_id. None is inferred.
            new_details.pop("agent_execution_id", None)
            new_details["content"] = content
            new_details["review_status"] = "accepted"
            if operation_id:
                new_details["operation_id"] = operation_id
            if target_has_title:
                # Explicit title semantics, including an intentional empty
                # title, are restored exactly. A missing key preserves the
                # current title (or the visible content row's title when the
                # latest row was a contentless event).
                new_details["title"] = target_title
            elif ("title" not in new_details
                    and visible_details.get("title") is not None):
                new_details["title"] = visible_details["title"]
            if (visible_details.get("type_pinned")
                    and not new_details.get("type_pinned")):
                new_details["type_pinned"] = visible_details["type_pinned"]
            new_details["restored_from"] = {
                "audit_id": target.id,
                "created_at": target.created_at.isoformat() if target.created_at else None,
                "actor": "agent" if target.agent_id else "supervisor",
            }

            # STRICT RECENCY (same second-precision tie as the delete
            # tombstone): a restore landing in the same second as the edit it
            # reverts must still order AFTER that row, or read_canvas serves
            # the pre-restore content the moment the page refreshes.
            from datetime import datetime as _dt, timezone as _tz, timedelta as _td

            _prev_ts = latest.created_at or _dt.min.replace(tzinfo=_tz.utc)
            if _prev_ts.tzinfo is None:
                _prev_ts = _prev_ts.replace(tzinfo=_tz.utc)
            new_audit = CanvasAudit(
                canvas_id=canvas_id,
                tenant_id=(
                    (canvas_row.tenant_id if canvas_row is not None else None)
                    or latest.tenant_id
                ),
                session_id=audit_session_id(None),
                agent_id=audit_agent_id(None),
                canvas_type=canvas_type,
                action_type="update",
                user_id=user_id,
                created_at=max(_dt.now(_tz.utc), _prev_ts + _td(microseconds=1)),
                details_json=new_details,
            )
            db.add(new_audit)
            if scope_required:
                guarded = _mirror_accepted_canvas_cas(
                    db, canvas_row, canvas_id, content, canvas_type,
                    new_details.get("title"), user_id,
                    expected_tenant, expected_workspace)
                if not guarded:
                    return {
                        "success": False,
                        "conflict": True,
                        "write_outcome": WRITE_NOT_ATTEMPTED,
                        "http_status": 409,
                        "error": (
                            "canvas scope changed after authorization; "
                            "restore refused"),
                    }
            else:
                _mirror_accepted_canvas(
                    db, canvas_id, content, canvas_type,
                    new_details.get("title"), user_id,
                )
            # The append is going to the database: past this point a failure is
            # not proof that nothing changed.
            write_outcome = WRITE_UNKNOWN
            db.commit()
            write_outcome = WRITE_COMMITTED
            db.refresh(new_audit)

        await _broadcast_canvas_update(
            user_id, canvas_id, canvas_type, content,
            new_details.get("title"), revision_audit_id=str(new_audit.id),
        )
        logger.info(
            f"Restored canvas {canvas_id} to version {audit_id} "
            f"({canvas_type}) — appended as a new version"
        )
        return {
            "success": True,
            "write_outcome": write_outcome,
            "canvas_id": canvas_id,
            "canvas_type": canvas_type,
            "audit_id": str(new_audit.id),
            "operation_id": operation_id,
            "review_status": "accepted",
            "restored_from": audit_id,
            "message": "Version restored (appended as the newest version)",
        }
    except Exception as e:
        logger.error(f"Canvas restore failed: {e}")
        return {"success": False, "error": str(e), "write_outcome": write_outcome}


async def delete_canvas(
    user_id: Optional[str],
    canvas_id: str,
    *,
    operation_id: Optional[str] = None,
    expected_prior_audit_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
    expected_actor_status: Optional[str] = None,
    expected_actor_is_active: Optional[bool] = None,
    scope_required: bool = False,
) -> Dict[str, Any]:
    """Delete (close) a specific canvas by ID.

    Writes a CanvasAudit with action_type="delete" and broadcasts a WS close.
    The audit trail is preserved (append-only), so the history is recoverable.

    ``scope_required`` is the verified consumer contract (HTTP route and the
    registered-tool service). It resolves the CURRENT active User row and
    authorizes that row's raw tenant/workspace against the authoritative
    Canvas row — or, for an audit-only canvas, against the newest audit tenant.
    The request ``tenant_id``/``workspace_id`` arguments are retained for
    caller compatibility and are NOT authority. A historical co-editor whose
    scope has since moved, or a User that is missing/inactive/status-changed,
    is refused before effect. The exact active User snapshot is claimed in the
    same transaction as the lifecycle CAS/append. Verified callers pass the
    preflight-frozen ``tenant_id``/``workspace_id``/``expected_actor_status``/
    ``expected_actor_is_active``; any mismatch (including a move between NULL,
    empty and ``default``) refuses before effect. Direct tool callers that omit
    ``scope_required`` keep the legacy owner/co-editor ownership gate.

    ``operation_id`` is the server-owned identity of one LOGICAL delete. The
    same id with the same target/prior state replays the original tombstone
    id with no second row or broadcast. Reusing it for a different target or
    prior state is a conflict. ``expected_prior_audit_id`` is the optional
    optimistic token; a mismatch refuses before effect.

    Args:
        user_id: User requesting the action
        canvas_id: The canvas ID to delete
    """
    write_outcome = WRITE_NOT_ATTEMPTED
    appended_audit_id = ""
    try:
        from core.database import get_db_session
        from core.models import Canvas, CanvasAudit
        from core.oracle.postcondition_verifiers import canvas_content_digest
        from core.websockets import manager as ws_manager

        with get_db_session() as db:
            canvas_row = (
                db.query(Canvas).filter(Canvas.id == canvas_id).first()
            )
            expected_tenant = (
                str(getattr(canvas_row, "tenant_id", None) or "")
                if canvas_row is not None else "")
            expected_workspace = (
                str(getattr(canvas_row, "workspace_id", None) or "")
                if canvas_row is not None else "")

            actor = None
            if scope_required:
                # Ownership is the first gate: a non-owner gets the legacy
                # 404 without learning whether the account is active.
                owner_error = canvas_lifecycle_owner_error(
                    db, canvas_id, user_id)
                if owner_error:
                    return {
                        "success": False,
                        "write_outcome": write_outcome,
                        **owner_error,
                    }
                # The request/context scope is NOT authority. The current
                # active User row is resolved and frozen here; the same
                # snapshot is claimed in the append transaction below.
                actor = active_canvas_actor(db, user_id)
                if not actor.get("ok"):
                    return {
                        "success": False,
                        "write_outcome": write_outcome,
                        "http_status": int(
                            actor.get("http_status") or 403),
                        "error": (
                            actor.get("error")
                            or "Acting user is not active"),
                    }
                if (expected_actor_status is None
                        or expected_actor_is_active is None):
                    return {
                        "success": False,
                        "write_outcome": write_outcome,
                        "http_status": 503,
                        "error": (
                            "actor authority snapshot is required"),
                    }
                if (actor.get("tenant_id") != tenant_id
                        or actor.get("workspace_id") != workspace_id
                        or str(actor.get("status") or "")
                        != str(expected_actor_status)
                        or bool(actor.get("is_active"))
                        != bool(expected_actor_is_active)):
                    db.rollback()
                    return {
                        "success": False,
                        "conflict": True,
                        "write_outcome": WRITE_NOT_ATTEMPTED,
                        "http_status": 409,
                        "operation_id": operation_id,
                        "error": (
                            "acting user changed after authorization; "
                            "delete refused"),
                    }
                # Authoritative scope gate in the SAME transaction as the
                # append. The guarded write below is the linearization point.
                scope_error = canvas_lifecycle_scope_error(
                    db, canvas_id, user_id, tenant_id, workspace_id,
                    lock=True)
                if scope_error:
                    return {
                        "success": False,
                        "write_outcome": write_outcome,
                        **scope_error,
                    }
            elif not _verify_canvas_owner(db, canvas_id, user_id):
                # IDOR guard: only the owner/co-editor may delete this canvas.
                return {"success": False, "write_outcome": write_outcome,
                        "error": f"Canvas {canvas_id} not found"}

            latest = _latest_canvas_audit(db, canvas_id, lock=scope_required)
            if not latest:
                return {"success": False, "write_outcome": write_outcome,
                        "error": f"Canvas {canvas_id} not found"}

            latest_details = latest.details_json or {}
            if not isinstance(latest_details, dict):
                latest_details = {}
            existing_operation = str(
                latest_details.get("operation_id") or "")
            operation_id = (operation_id or "").strip() or None

            if operation_id:
                existing = _operation_audit_row(db, canvas_id, operation_id)
                if existing is not None:
                    existing_details = existing.details_json or {}
                    if not isinstance(existing_details, dict):
                        existing_details = {}
                    existing_prior = str(
                        existing_details.get("prior_audit_id") or "")
                    intended_prior = str(expected_prior_audit_id or "")
                    if not intended_prior and latest.action_type != "delete":
                        intended_prior = str(latest.id)
                    if (str(existing.action_type or "") != "delete"
                            or (existing_prior and intended_prior
                                and existing_prior != intended_prior)):
                        return {
                            "success": False,
                            "conflict": True,
                            "write_outcome": write_outcome,
                            "http_status": 409,
                            "operation_id": operation_id,
                            "error": (
                                "operation_id already used with different "
                                "material or target"),
                        }
                    return {
                        "success": True,
                        "already_applied": True,
                        "replayed": True,
                        "no_change": True,
                        "write_outcome": WRITE_COMMITTED,
                        "canvas_id": canvas_id,
                        "audit_id": str(existing.id),
                        "operation_id": operation_id,
                        "action_type": "delete",
                        "prior_audit_id": existing_prior or None,
                        "source_audit_id":
                            existing_details.get("source_audit_id"),
                        "content_sha256":
                            existing_details.get("content_sha256"),
                        "canvas_type": existing.canvas_type,
                        "message": "Canvas delete already applied",
                    }

            if (expected_prior_audit_id
                    and str(latest.id) != str(expected_prior_audit_id)):
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": write_outcome,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": (
                        "canvas changed since the delete was planned "
                        f"(expected audit {str(expected_prior_audit_id)[:12]}…, "
                        f"latest {str(latest.id)[:12]}…) — write refused"),
                }

            if latest.action_type == "delete":
                # IDEMPOTENT: deleting an already-deleted canvas succeeds.
                # The gallery's delete button raced the refetch window once
                # and the non-idempotent 400 surfaced as an AxiosError
                # overlay (observed live 2026-09-01). REST DELETE is
                # idempotent by contract; the outcome is identical. A
                # DIFFERENT operation id still reports the original
                # tombstone, and never appends a second row or broadcast.
                return {
                    "success": True,
                    "already_applied": True,
                    "replayed": False,
                    "no_change": True,
                    "already_deleted": True,
                    "write_outcome": WRITE_COMMITTED,
                    "canvas_id": canvas_id,
                    "audit_id": str(latest.id),
                    "operation_id": operation_id,
                    "applied_operation_id": existing_operation or None,
                    "action_type": "delete",
                    "prior_audit_id":
                        latest_details.get("prior_audit_id"),
                    "source_audit_id":
                        latest_details.get("source_audit_id"),
                    "content_sha256":
                        latest_details.get("content_sha256"),
                    "canvas_type": latest.canvas_type,
                    "message": "Canvas was already deleted",
                }

            source = latest_canvas_content_audit(db, canvas_id)
            source_details = (
                source.details_json or {} if source is not None else {})
            if not isinstance(source_details, dict):
                source_details = {}
            content = _audit_content(source_details)
            try:
                content_sha256 = (
                    canvas_content_digest(content)
                    if content is not None else "")
            except Exception:  # noqa: BLE001 - unreadable material is no proof
                content_sha256 = ""
            canvas_type = (
                latest.canvas_type
                or (getattr(source, "canvas_type", None)
                    if source is not None else None)
                or "generic")

            details: Dict[str, Any] = {
                "deleted": True,
                "previous_action": latest.action_type,
                "prior_audit_id": str(latest.id),
                "content_sha256": content_sha256,
            }
            if source is not None:
                details["source_audit_id"] = str(source.id)
            if operation_id:
                details["operation_id"] = operation_id

            # Write the delete audit. Carry the AUTHORITATIVE Canvas tenant
            # when the mirror exists (never a foreign audit tenant).
            # STRICT RECENCY: legacy audit rows carry SECOND-precision
            # timestamps (func.now() server default), so a delete fired in the
            # same second as the action it supersedes tied on created_at and
            # the uuid tiebreak let the OLD state win — deletes "came back"
            # (observed live 2026-09-01: delete → restore same second, and a
            # later delete silently no-opped). The new row is pinned at least
            # 1µs past the row it supersedes.
            from datetime import datetime as _dt, timezone as _tz, timedelta as _td

            _prev_ts = latest.created_at or _dt.min.replace(tzinfo=_tz.utc)
            if _prev_ts.tzinfo is None:
                _prev_ts = _prev_ts.replace(tzinfo=_tz.utc)
            delete_audit = CanvasAudit(
                canvas_id=canvas_id,
                tenant_id=(
                    (getattr(canvas_row, "tenant_id", None)
                     if canvas_row is not None else None)
                    or latest.tenant_id
                ),
                session_id=audit_session_id(None),
                agent_id=audit_agent_id(None),
                canvas_type=canvas_type,
                action_type="delete",
                user_id=user_id,
                created_at=max(_dt.now(_tz.utc), _prev_ts + _td(microseconds=1)),
                details_json=details,
            )
            if scope_required:
                # Claim the exact active User snapshot in the SAME transaction
                # as the lifecycle CAS/append. A move/deactivation committed
                # after the scope read but before this claim matches zero rows;
                # roll back so the winning User state and all canvas history
                # survive with no broadcast.
                if not _claim_canvas_actor(db, actor):
                    db.rollback()
                    return {
                        "success": False,
                        "conflict": True,
                        "write_outcome": WRITE_NOT_ATTEMPTED,
                        "http_status": 409,
                        "operation_id": operation_id,
                        "error": (
                            "acting user changed after authorization; "
                            "delete refused"),
                    }
            db.add(delete_audit)

            if scope_required:
                if canvas_row is not None:
                    guarded = _scope_claim_cas(
                        db, canvas_row, canvas_id,
                        expected_tenant, expected_workspace)
                else:
                    guarded = _audit_scope_claim_cas(
                        db, canvas_id, latest.id, latest.tenant_id)
                if not guarded:
                    return {
                        "success": False,
                        "conflict": True,
                        "write_outcome": WRITE_NOT_ATTEMPTED,
                        "http_status": 409,
                        "operation_id": operation_id,
                        "error": (
                            "canvas scope changed after authorization; "
                            "delete refused"),
                    }

            try:
                db.flush()
                appended_audit_id = str(delete_audit.id)
            except Exception:
                write_outcome = WRITE_UNKNOWN
                raise
            # From here the row is going to the database: past this point a
            # failure is NOT proof that nothing changed.
            write_outcome = WRITE_UNKNOWN
            db.commit()
            write_outcome = WRITE_COMMITTED
            appended_audit_id = str(delete_audit.id)

        # Broadcast close via WebSocket — ONE frame for a NEW effect only.
        try:
            user_channel = f"user:{user_id}"
            await ws_manager.broadcast(user_channel, {
                "type": "canvas:update",
                "data": {
                    "action": "close",
                    "canvas_id": canvas_id,
                },
            })
        except Exception as ws_err:
            logger.debug(f"Canvas delete WS broadcast skipped: {ws_err}")

        logger.info(f"Deleted canvas {canvas_id}")
        return {
            "success": True,
            "write_outcome": write_outcome,
            "canvas_id": canvas_id,
            "audit_id": appended_audit_id,
            "operation_id": operation_id,
            "action_type": "delete",
            "prior_audit_id": details["prior_audit_id"],
            "source_audit_id": details.get("source_audit_id"),
            "content_sha256": content_sha256,
            "canvas_type": canvas_type,
            "message": "Canvas deleted successfully",
        }
    except Exception as e:
        logger.error(f"Canvas delete failed: {e}")
        return {
            "success": False,
            "error": str(e),
            "write_outcome": write_outcome,
            "audit_id": appended_audit_id or None,
            "operation_id": operation_id,
        }


# ----------------------------------------------------------------------------
# Discovery helpers — search / display titles / snippets.
#
# The audit trail's details_json carries the body under different keys
# depending on the writer (present_* tools use "content", some flows "data",
# chat_draft_to_canvas stores the document only on the Canvas row). read_canvas
# already resolves that ladder; list/search must walk the SAME ladder or those
# canvases become unfindable (no title, no snippet, no content match).
# ----------------------------------------------------------------------------

_BODY_KEYS = ("content", "data")


def _audit_body(details: Dict[str, Any]) -> Any:
    """Resolve the body from audit details, preserving empty-but-valid values."""
    for key in _BODY_KEYS:
        if key in details and details[key] is not None:
            return details[key]
    return None


def _text_of(content: Any) -> str:
    """Flatten canvas content (str | dict | list) to searchable/preview text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        parts: list = []
        for key in ("subject", "to", "title", "content", "text", "instruction", "body"):
            if isinstance(content.get(key), str) and content[key].strip():
                parts.append(content[key].strip())
        if parts:
            return " ".join(parts)
        import json as _json

        try:
            return _json.dumps(content, default=str)
        except Exception:
            return str(content)
    if isinstance(content, (list, tuple)):
        return " ".join(_text_of(item) for item in content)
    return str(content)


def _first_meaningful_line(text: str, cap: int = 80) -> Optional[str]:
    """First non-empty line with markdown noise stripped — the Notion-style
    derived title for untitled canvases, so a card never shows a raw UUID."""
    for line in text.splitlines():
        cleaned = line.lstrip("#*>- ` \t").strip()
        if cleaned:
            return cleaned[:cap] + ("…" if len(cleaned) > cap else "")
    return None


def _derive_display_title(
    canvas_type: Optional[str],
    details: Dict[str, Any],
    body: Any,
    canvas_name: Optional[str] = None,
) -> str:
    """Best-effort human title: explicit audit title → Canvas.name → content
    inference → typed fallback."""
    explicit = (details.get("title") or "").strip() if isinstance(details.get("title"), str) else details.get("title")
    if explicit:
        # A blank canvas keeps the "Untitled canvas" placeholder until named;
        # a non-blank Canvas.name (e.g. the saved filename) is the real title.
        if details.get("source") == "blank_canvas" and explicit == "Untitled canvas" and (canvas_name or "").strip():
            return canvas_name.strip()[:120]
        return str(explicit)[:120]
    if canvas_name:
        return str(canvas_name)[:120]

    ctype = (canvas_type or "").lower()
    if isinstance(body, dict):
        subject = str(body.get("subject") or "").strip()
        if subject:
            return subject[:120]
        to = str(body.get("to") or "").strip()
        if to:
            recipient = to.split(",")[0].strip()
            return f"Email to {recipient}"[:120]
        if ctype == "email":
            return "Email draft"
    line = _first_meaningful_line(_text_of(body))
    if line:
        return line
    if ctype:
        return f"Untitled {ctype} canvas"
    return "Untitled canvas"


def _content_snippet(body: Any, q: Optional[str], cap: int = 140) -> Optional[str]:
    """Short text excerpt for list cards. When searching, window the excerpt
    around the first match so the user sees WHY the canvas matched."""
    text = " ".join(_text_of(body).split())
    if not text:
        return None
    needle = (q or "").strip().lower()
    if needle:
        idx = text.lower().find(needle)
        if idx >= 0:
            start = max(0, idx - 40)
            end = min(len(text), idx + len(needle) + (cap - 40))
            prefix = "…" if start > 0 else ""
            suffix = "…" if end < len(text) else ""
            return prefix + text[start:end] + suffix
    return text[:cap] + ("…" if len(text) > cap else "")



async def restore_deleted_canvas(
    user_id: Optional[str],
    canvas_id: str,
    *,
    operation_id: Optional[str] = None,
    expected_tombstone_audit_id: Optional[str] = None,
    expected_source_audit_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
    expected_actor_status: Optional[str] = None,
    expected_actor_is_active: Optional[bool] = None,
    scope_required: bool = False,
) -> Dict[str, Any]:
    """Un-delete a tombstoned canvas.

    The delete path is append-only (a CanvasAudit tombstone), so restoring is
    appending an action_type="restore" row carrying the PRE-delete content
    forward — nothing is rewritten, the delete stays in history. After this,
    the latest row is no longer a tombstone: listings include the canvas
    again, read_canvas serves the restored content, and update_canvas_content
    accepts writes.

    ``scope_required`` is the verified consumer contract (HTTP route and the
    registered-tool service). It resolves the CURRENT active User row and
    authorizes that row's raw tenant/workspace against the authoritative
    Canvas row — or, for an audit-only canvas, against the newest audit tenant.
    The request ``tenant_id``/``workspace_id`` arguments are retained for
    caller compatibility and are NOT authority. A historical co-editor whose
    scope has since moved, or a User that is missing/inactive/status-changed,
    is refused before effect. The exact active User snapshot is claimed in the
    same transaction as the lifecycle CAS/append. Verified callers pass the
    preflight-frozen ``tenant_id``/``workspace_id``/``expected_actor_status``/
    ``expected_actor_is_active``; any mismatch (including a move between NULL,
    empty and ``default``) refuses before effect.

    ``operation_id`` is the server-owned identity of one LOGICAL undelete.
    The same id replays the original restore row with no second row or
    broadcast; reusing it for a different tombstone/source is a conflict.
    ``expected_tombstone_audit_id`` / ``expected_source_audit_id`` are the
    optional optimistic tokens; a mismatch refuses before effect.

    The source is the newest CONTENT-bearing non-delete row (the same row
    ``read_canvas`` would serve), and the new row records its exact id and
    content digest so the receipt binds the restored material.
    """
    write_outcome = WRITE_NOT_ATTEMPTED
    appended_audit_id = ""
    operation_id = (operation_id or "").strip() or None
    try:
        from core.database import get_db_session
        from core.models import Canvas, CanvasAudit
        from core.oracle.postcondition_verifiers import canvas_content_digest

        with get_db_session() as db:
            canvas_row = (
                db.query(Canvas).filter(Canvas.id == canvas_id).first()
            )
            expected_tenant = (
                str(getattr(canvas_row, "tenant_id", None) or "")
                if canvas_row is not None else "")
            expected_workspace = (
                str(getattr(canvas_row, "workspace_id", None) or "")
                if canvas_row is not None else "")

            actor = None
            if scope_required:
                # Ownership is the first gate: a non-owner gets the legacy
                # 404 without learning whether the account is active.
                owner_error = canvas_lifecycle_owner_error(
                    db, canvas_id, user_id)
                if owner_error:
                    return {
                        "success": False,
                        "write_outcome": write_outcome,
                        **owner_error,
                    }
                # The request/context scope is NOT authority. The current
                # active User row is resolved here; the same snapshot is
                # claimed in the append transaction below.
                actor = active_canvas_actor(db, user_id)
                if not actor.get("ok"):
                    return {
                        "success": False,
                        "write_outcome": write_outcome,
                        "http_status": int(
                            actor.get("http_status") or 403),
                        "error": (
                            actor.get("error")
                            or "Acting user is not active"),
                    }
                if (expected_actor_status is None
                        or expected_actor_is_active is None):
                    return {
                        "success": False,
                        "write_outcome": write_outcome,
                        "http_status": 503,
                        "error": (
                            "actor authority snapshot is required"),
                    }
                if (actor.get("tenant_id") != tenant_id
                        or actor.get("workspace_id") != workspace_id
                        or str(actor.get("status") or "")
                        != str(expected_actor_status)
                        or bool(actor.get("is_active"))
                        != bool(expected_actor_is_active)):
                    db.rollback()
                    return {
                        "success": False,
                        "conflict": True,
                        "write_outcome": WRITE_NOT_ATTEMPTED,
                        "http_status": 409,
                        "operation_id": operation_id,
                        "error": (
                            "acting user changed after authorization; "
                            "undelete refused"),
                    }
                scope_error = canvas_lifecycle_scope_error(
                    db, canvas_id, user_id, tenant_id, workspace_id,
                    lock=True)
                if scope_error:
                    return {
                        "success": False,
                        "write_outcome": write_outcome,
                        **scope_error,
                    }
            elif not _verify_canvas_owner(db, canvas_id, user_id):
                return {"success": False, "write_outcome": write_outcome,
                        "error": f"Canvas {canvas_id} not found"}

            latest = _latest_canvas_audit(db, canvas_id, lock=scope_required)
            if not latest:
                return {"success": False, "write_outcome": write_outcome,
                        "error": f"Canvas {canvas_id} not found"}

            if operation_id:
                existing = _operation_audit_row(db, canvas_id, operation_id)
                if existing is not None:
                    existing_details = existing.details_json or {}
                    if not isinstance(existing_details, dict):
                        existing_details = {}
                    existing_tombstone = str(
                        existing_details.get("tombstone_audit_id") or "")
                    existing_source = str(
                        existing_details.get("source_audit_id") or "")
                    mismatch = (
                        str(existing.action_type or "") != "restore"
                        or (expected_tombstone_audit_id
                            and existing_tombstone
                            and existing_tombstone != str(
                                expected_tombstone_audit_id))
                        or (expected_source_audit_id
                            and existing_source
                            and existing_source != str(
                                expected_source_audit_id)))
                    if mismatch:
                        return {
                            "success": False,
                            "conflict": True,
                            "write_outcome": write_outcome,
                            "http_status": 409,
                            "operation_id": operation_id,
                            "error": (
                                "operation_id already used with different "
                                "material or target"),
                        }
                    return {
                        "success": True,
                        "already_applied": True,
                        "replayed": True,
                        "no_change": True,
                        "write_outcome": WRITE_COMMITTED,
                        "canvas_id": canvas_id,
                        "audit_id": str(existing.id),
                        "operation_id": operation_id,
                        "action_type": "restore",
                        "tombstone_audit_id": existing_tombstone or None,
                        "restored_from_tombstone_id":
                            existing_tombstone or None,
                        "source_audit_id": existing_source or None,
                        "content_sha256":
                            existing_details.get("content_sha256"),
                        "canvas_type": existing.canvas_type,
                        "message": "Canvas undelete already applied",
                    }

            if latest.action_type != "delete":
                return {
                    "success": False,
                    "write_outcome": write_outcome,
                    "conflict": True,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": "Canvas is not deleted",
                }
            if (expected_tombstone_audit_id
                    and str(latest.id) != str(expected_tombstone_audit_id)):
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": write_outcome,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": (
                        "canvas tombstone changed since the undelete was "
                        "planned — write refused"),
                }

            # The pre-delete content: the most recent CONTENT-bearing row
            # that is not a tombstone. Event-only rows (email_send_stamp)
            # carry no body and must not replace the restored draft.
            source = latest_canvas_content_audit(db, canvas_id)
            if source is None:
                return {
                    "success": False,
                    "write_outcome": write_outcome,
                    "conflict": True,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": "No content to restore",
                }
            if (expected_source_audit_id
                    and str(source.id) != str(expected_source_audit_id)):
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": write_outcome,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": (
                        "canvas source content changed since the undelete "
                        "was planned — write refused"),
                }

            source_details = dict(source.details_json or {})
            content = _audit_content(source_details)
            try:
                content_sha256 = (
                    canvas_content_digest(content)
                    if content is not None else "")
            except Exception:  # noqa: BLE001 - unreadable material is no proof
                content_sha256 = ""
            if content is None:
                return {
                    "success": False,
                    "write_outcome": write_outcome,
                    "conflict": True,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": "No content to restore",
                }

            details = dict(source_details)
            details.pop("operation_id", None)
            details.pop("evidence_refs", None)
            details.pop("postconditions", None)
            # Same action-level rule as update_canvas_content and
            # restore_canvas_version: an undelete is a new action with no
            # execution binding, and none is inferred.
            details.pop("agent_execution_id", None)
            details["restored_from_delete"] = True
            details["tombstone_audit_id"] = str(latest.id)
            details["source_audit_id"] = str(source.id)
            details["content_sha256"] = content_sha256
            if operation_id:
                details["operation_id"] = operation_id

            from datetime import datetime as _dt, timezone as _tz, timedelta as _td

            _prev_ts2 = latest.created_at or _dt.min.replace(tzinfo=_tz.utc)
            if _prev_ts2.tzinfo is None:
                _prev_ts2 = _prev_ts2.replace(tzinfo=_tz.utc)
            tombstone_audit_id = str(latest.id)
            source_audit_id = str(source.id)
            canvas_type = str(
                latest.canvas_type
                or (getattr(source, "canvas_type", None))
                or "generic")
            restore_audit = CanvasAudit(
                canvas_id=canvas_id,
                tenant_id=(
                    (getattr(canvas_row, "tenant_id", None)
                     if canvas_row is not None else None)
                    or latest.tenant_id
                ),
                session_id=audit_session_id(None),
                agent_id=audit_agent_id(None),
                canvas_type=canvas_type,
                action_type="restore",
                user_id=user_id,
                created_at=max(_dt.now(_tz.utc), _prev_ts2 + _td(microseconds=1)),
                details_json=details,
            )
            if scope_required:
                # Claim the exact active User snapshot in the SAME transaction
                # as the lifecycle CAS/append. A move/deactivation committed
                # after the scope read but before this claim matches zero rows;
                # roll back so the winning User state and all canvas history
                # survive with no broadcast.
                if not _claim_canvas_actor(db, actor):
                    db.rollback()
                    return {
                        "success": False,
                        "conflict": True,
                        "write_outcome": WRITE_NOT_ATTEMPTED,
                        "http_status": 409,
                        "operation_id": operation_id,
                        "error": (
                            "acting user changed after authorization; "
                            "undelete refused"),
                    }
            db.add(restore_audit)

            if scope_required:
                if canvas_row is not None:
                    guarded = _scope_claim_cas(
                        db, canvas_row, canvas_id,
                        expected_tenant, expected_workspace)
                else:
                    guarded = _audit_scope_claim_cas(
                        db, canvas_id, latest.id, latest.tenant_id)
                if not guarded:
                    return {
                        "success": False,
                        "conflict": True,
                        "write_outcome": WRITE_NOT_ATTEMPTED,
                        "http_status": 409,
                        "operation_id": operation_id,
                        "error": (
                            "canvas scope changed after authorization; "
                            "undelete refused"),
                    }

            try:
                db.flush()
                appended_audit_id = str(restore_audit.id)
            except Exception:
                write_outcome = WRITE_UNKNOWN
                raise
            write_outcome = WRITE_UNKNOWN
            db.commit()
            write_outcome = WRITE_COMMITTED
            appended_audit_id = str(restore_audit.id)

        canvas_type = str(canvas_type or "generic")
        broadcast_content = None
        for _body_key in ("content", "data"):
            if (_body_key in details
                    and details[_body_key] is not None):
                broadcast_content = details[_body_key]
                break
        await _broadcast_canvas_update(
            user_id, canvas_id, canvas_type,
            broadcast_content, details.get("title"), revision_audit_id=appended_audit_id,
        )

        logger.info(f"Restored deleted canvas {canvas_id}")
        return {
            "success": True,
            "write_outcome": write_outcome,
            "canvas_id": canvas_id,
            "audit_id": appended_audit_id,
            "operation_id": operation_id,
            "action_type": "restore",
            "tombstone_audit_id": tombstone_audit_id,
            "restored_from_tombstone_id": tombstone_audit_id,
            "source_audit_id": source_audit_id,
            "content_sha256": content_sha256,
            "canvas_type": canvas_type,
            "restored_from_delete": True,
            "message": "Canvas restored (append-only undelete)",
        }
    except Exception as e:
        logger.warning(f"Canvas restore failed for {canvas_id}: {e}")
        return {
            "success": False,
            "error": str(e),
            "write_outcome": write_outcome,
            "audit_id": appended_audit_id or None,
            "operation_id": operation_id,
        }


async def submit_canvas_event(
    user_id: str,
    canvas_id: str,
    form_data: Any,
    *,
    operation_id: Optional[str] = None,
    agent_id: Optional[str] = None,
    agent_execution_id: Optional[str] = None,
    expected_actor_tenant_id: Any = _UNSET,
    expected_actor_workspace_id: Any = _UNSET,
    expected_actor_status: Optional[str] = None,
    expected_actor_is_active: Optional[bool] = None,
    expected_canvas_tenant_id: Any = _UNSET,
    expected_canvas_workspace_id: Any = _UNSET,
    expected_canvas_status: Optional[str] = "active",
    expected_material_sha256: Optional[str] = None,
    scope_required: bool = True,
) -> Dict[str, Any]:
    """Append ONE verified form-submission event to the canvas ledger.

    Submission is an event, not an edit and not an ownership grant. The actor
    is the CURRENT active ``User`` row; the target is the authoritative Canvas
    row scoped to that actor's raw tenant/workspace. Same-scope shared forms
    are legal regardless of who created the canvas. ``Canvas.content`` is
    never read for authority and never mutated.

    The deterministic audit primary key (canvas + operation) arbitrates
    a duplicate append race; the exact actor stays bound in request material. Reusing an operation id with different material or
    from a different actor is a conflict; a same-material retry replays the
    original audit identity without a second append.
    """
    from datetime import datetime, timezone

    write_outcome = WRITE_NOT_ATTEMPTED
    appended_audit_id = ""
    operation_id = _optional_identifier(operation_id)
    if not operation_id:
        import uuid as _uuid

        operation_id = f"http-canvas-submit:{_uuid.uuid4().hex}"

    try:
        from core.database import get_db_session
        from core.models import Canvas, CanvasAudit

        with get_db_session() as db:
            # The CURRENT active User row is the actor authority. The request
            # context (and any model-supplied user id) is never authority.
            actor = active_canvas_actor(db, user_id)
            if not actor.get("ok"):
                return {
                    "success": False,
                    "write_outcome": write_outcome,
                    "http_status": int(actor.get("http_status") or 403),
                    "operation_id": operation_id,
                    "error": (
                        actor.get("error")
                        or "Acting user is not active"),
                }

            # Bind the writer to the snapshot the service authorized. A move
            # that committed before this point is a conflict, not a new scope
            # grant.
            if (expected_actor_tenant_id is not _UNSET
                    and not _same_scope_value(
                        actor.get("tenant_id"),
                        expected_actor_tenant_id)):
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": write_outcome,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": (
                        "acting user changed after authorization; submit "
                        "refused"),
                }
            if (expected_actor_workspace_id is not _UNSET
                    and not _same_scope_value(
                        actor.get("workspace_id"),
                        expected_actor_workspace_id)):
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": write_outcome,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": (
                        "acting user changed after authorization; submit "
                        "refused"),
                }
            if (expected_actor_status is not None
                    and str(actor.get("status") or "")
                    != str(expected_actor_status)):
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": write_outcome,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": (
                        "acting user changed after authorization; submit "
                        "refused"),
                }
            if (expected_actor_is_active is not None
                    and bool(actor.get("is_active"))
                    != bool(expected_actor_is_active)):
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": write_outcome,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": (
                        "acting user changed after authorization; submit "
                        "refused"),
                }

            canvas_query = db.query(Canvas).filter(Canvas.id == canvas_id)
            if scope_required:
                canvas_query = canvas_query.with_for_update()
            canvas_row = canvas_query.first()
            if canvas_row is None:
                return {
                    "success": False,
                    "write_outcome": write_outcome,
                    "http_status": 404,
                    "operation_id": operation_id,
                    "error": f"Canvas {canvas_id} not found",
                }

            expected_canvas_tenant = (
                canvas_row.tenant_id
                if expected_canvas_tenant_id is _UNSET
                else expected_canvas_tenant_id)
            expected_canvas_workspace = (
                canvas_row.workspace_id
                if expected_canvas_workspace_id is _UNSET
                else expected_canvas_workspace_id)
            if (not _same_scope_value(
                    canvas_row.tenant_id, expected_canvas_tenant)
                    or not _same_scope_value(
                        canvas_row.workspace_id,
                        expected_canvas_workspace)):
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": write_outcome,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": (
                        "canvas scope changed after authorization; submit "
                        "refused"),
                }
            if str(canvas_row.status or "").lower() != "active":
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": write_outcome,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": "Canvas is not active",
                }
            if expected_canvas_status is not None and (
                    str(canvas_row.status or "").lower()
                    != str(expected_canvas_status).lower()):
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": write_outcome,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": "Canvas is not active",
                }
            # Submission authority is the live Canvas scope, not edit-only
            # creator/authorship ownership. Same-scope shared forms are valid.
            if not _scope_allows(
                    canvas_row.tenant_id, actor.get("tenant_id")):
                return {
                    "success": False,
                    "write_outcome": write_outcome,
                    "http_status": 403,
                    "operation_id": operation_id,
                    "error": "Canvas belongs to a different tenant",
                }
            if not _scope_allows(
                    canvas_row.workspace_id, actor.get("workspace_id")):
                return {
                    "success": False,
                    "write_outcome": write_outcome,
                    "http_status": 403,
                    "operation_id": operation_id,
                    "error": "Canvas belongs to a different workspace",
                }

            agent_resolution = resolve_submit_agent(
                db, actor, agent_id, agent_execution_id,
                canvas_id=canvas_id)
            if not agent_resolution.get("ok"):
                return {
                    "success": False,
                    "write_outcome": write_outcome,
                    "http_status": int(
                        agent_resolution.get("http_status") or 403),
                    "operation_id": operation_id,
                    "error": (
                        agent_resolution.get("error")
                        or "Agent binding could not be verified"),
                }
            resolved_agent_id = agent_resolution.get("agent_id")
            resolved_execution_id = agent_resolution.get(
                "agent_execution_id")

            material_sha256 = submit_material_digest(
                canvas_id, form_data,
                actor_id=str(user_id),
                tenant_id=actor.get("tenant_id"),
                workspace_id=actor.get("workspace_id"),
                agent_id=resolved_agent_id,
                agent_execution_id=resolved_execution_id,
            )
            if (expected_material_sha256
                    and str(expected_material_sha256)
                    != material_sha256):
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": write_outcome,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": (
                        "submission material changed after authorization; "
                        "submit refused"),
                }

            existing_result = _submit_duplicate_result(
                db, canvas_id, operation_id, str(user_id), material_sha256)
            if existing_result is not None:
                return existing_result

            canvas_tenant = canvas_row.tenant_id
            canvas_workspace = canvas_row.workspace_id
            canvas_type = str(canvas_row.canvas_type or "form")
            submitted_at = datetime.now(timezone.utc)
            material = canonical_submit_material(
                canvas_id, form_data,
                actor_id=str(user_id),
                tenant_id=actor.get("tenant_id"),
                workspace_id=actor.get("workspace_id"),
                agent_id=resolved_agent_id,
                agent_execution_id=resolved_execution_id,
            )
            details: Dict[str, Any] = {
                "operation_id": operation_id,
                "form_data": form_data,
                "material": material,
                "material_sha256": material_sha256,
                "actor_id": str(user_id),
                "actor_tenant_id": actor.get("tenant_id"),
                "actor_workspace_id": actor.get("workspace_id"),
                "tenant_id": canvas_tenant,
                "workspace_id": canvas_workspace,
                "agent_id": resolved_agent_id,
                "agent_execution_id": resolved_execution_id,
                "submitted_at": submitted_at.isoformat(),
                "source": "canvas_submit",
            }
            audit = CanvasAudit(
                id=deterministic_submit_audit_id(
                    str(user_id), canvas_id, operation_id),
                canvas_id=canvas_id,
                tenant_id=(
                    canvas_tenant
                    if canvas_tenant is not None
                    else (actor.get("tenant_id") or "")),
                canvas_type=canvas_type,
                action_type=SUBMIT_ACTION,
                user_id=str(user_id),
                agent_id=resolved_agent_id,
                created_at=submitted_at,
                details_json=details,
            )
            db.add(audit)

            # Actor claim + Canvas no-op CAS are the linearization points.
            # Both are in the SAME transaction as the audit append. A failure
            # rolls back the pending audit with zero effect.
            if not _claim_canvas_actor(db, actor):
                db.rollback()
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": WRITE_NOT_ATTEMPTED,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": (
                        "acting user changed after authorization; submit "
                        "refused"),
                }
            if not _submit_canvas_guard_cas(
                    db, canvas_id, canvas_tenant, canvas_workspace):
                db.rollback()
                return {
                    "success": False,
                    "conflict": True,
                    "write_outcome": WRITE_NOT_ATTEMPTED,
                    "http_status": 409,
                    "operation_id": operation_id,
                    "error": (
                        "canvas scope/status changed after authorization; "
                        "submit refused"),
                }

            # Refresh and lock related authority after the transaction's write
            # reservation. SQLite serializes writers; PostgreSQL locks these
            # actual rows. Never authorize from an old identity-map copy.
            with db.no_autoflush:
                current_agent = resolve_submit_agent(
                    db, actor, resolved_agent_id, resolved_execution_id,
                    canvas_id=canvas_id, lock=True)
                if not current_agent.get("ok"):
                    db.rollback()
                    return {
                        "success": False, "write_outcome": WRITE_NOT_ATTEMPTED,
                        "http_status": int(current_agent.get("http_status") or 403),
                        "operation_id": operation_id,
                        "error": current_agent.get("error") or "Agent authority changed",
                    }
                if resolved_agent_id:
                    denial = _submit_governance_error(db, actor, resolved_agent_id)
                    if denial:
                        db.rollback()
                        return {"success": False, "write_outcome": WRITE_NOT_ATTEMPTED,
                                "operation_id": operation_id, **denial}

            try:
                db.flush()
                appended_audit_id = str(audit.id)
            except Exception as exc:
                # A competing append for the same deterministic id won the
                # race. Only that exact durable receipt may be replayed.
                try:
                    from sqlalchemy.exc import IntegrityError

                    duplicate_race = isinstance(exc, IntegrityError)
                except Exception:  # noqa: BLE001 - conservative classification
                    duplicate_race = False
                if duplicate_race:
                    db.rollback()
                    duplicate = _submit_duplicate_result(
                        db, canvas_id, operation_id, str(user_id),
                        material_sha256)
                    if duplicate is not None:
                        return duplicate
                    return {
                        "success": False,
                        "conflict": True,
                        "write_outcome": WRITE_NOT_ATTEMPTED,
                        "http_status": 409,
                        "operation_id": operation_id,
                        "error": (
                            "submission race could not be resolved to one "
                            "exact receipt"),
                    }
                write_outcome = WRITE_UNKNOWN
                logger.warning(
                    "canvas submit append failed: %s", type(exc).__name__)
                raise

            # From here the append is going to the database: a failure is not
            # proof that nothing changed.
            write_outcome = WRITE_UNKNOWN
            try:
                db.commit()
            except Exception as exc:
                try:
                    from sqlalchemy.exc import IntegrityError

                    duplicate_race = isinstance(exc, IntegrityError)
                except Exception:  # noqa: BLE001 - conservative classification
                    duplicate_race = False
                if duplicate_race:
                    db.rollback()
                    duplicate = _submit_duplicate_result(
                        db, canvas_id, operation_id, str(user_id),
                        material_sha256)
                    if duplicate is not None:
                        return duplicate
                    return {
                        "success": False,
                        "conflict": True,
                        "write_outcome": WRITE_NOT_ATTEMPTED,
                        "http_status": 409,
                        "operation_id": operation_id,
                        "error": (
                            "submission race could not be resolved to one "
                            "exact receipt"),
                    }
                logger.warning(
                    "canvas submit commit outcome unknown: %s",
                    type(exc).__name__)
                return {
                    "success": False,
                    "write_outcome": WRITE_UNKNOWN,
                    "http_status": 503,
                    "operation_id": operation_id,
                    "audit_id": appended_audit_id or None,
                    "error": (
                        "Canvas submission commit outcome could not be "
                        "confirmed"),
                }
            write_outcome = WRITE_COMMITTED

        return {
            "success": True,
            "write_outcome": write_outcome,
            "canvas_id": canvas_id,
            "canvas_type": canvas_type,
            "audit_id": appended_audit_id,
            "operation_id": operation_id,
            "action_type": SUBMIT_ACTION,
            "agent_id": resolved_agent_id,
            "agent_execution_id": resolved_execution_id,
            "material_sha256": material_sha256,
            "submitted_at": submitted_at.isoformat(),
            "message": "Canvas submission recorded",
        }
    except Exception as exc:  # noqa: BLE001 - never leak the raw failure
        logger.warning(
            "canvas submit failed at %s: %s",
            "commit" if write_outcome == WRITE_UNKNOWN else "precommit",
            type(exc).__name__)
        return {
            "success": False,
            "write_outcome": write_outcome,
            "http_status": 503,
            "operation_id": operation_id,
            "audit_id": appended_audit_id or None,
            "error": (
                "Canvas submission commit outcome could not be confirmed"
                if write_outcome == WRITE_UNKNOWN
                else "Canvas submission could not be verified"),
        }


async def list_canvases(
    user_id: str,
    canvas_type: Optional[str] = None,
    include_deleted: bool = False,
    q: Optional[str] = None,
    limit: Optional[int] = 60,
    offset: int = 0,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """List a user's canvases from the audit trail — searchable and paginated.

    Returns the latest state of each unique canvas_id (the audit trail IS the
    source of truth; agent-created canvases have no Canvas row). As canvas
    counts grow this stays fast: the DB collapses to one row per canvas via a
    ROW_NUMBER() window (instead of materializing every historical audit row)
    and only the requested page is serialized.

    Discovery features (the "find the right canvas" journey):
    - ``q``: case-insensitive substring match over derived title, canvas_type,
      canvas_id, and the canvas body text — finds untitled canvases by content.
    - ``display_title``: title derived from content when no explicit title
      exists (email subject/recipient, first line of a doc) — never a raw UUID.
      For an unnamed ``blank_canvas``, a non-blank Canvas.name is used instead.
    - ``snippet``: content excerpt, windowed around the search match.
    - ``session_id``: scope to canvases touched in one chat session — the
      agent-chat Artifacts panel lists what that conversation produced. The
      session filter applies to the audit rows BEFORE the latest-per-canvas
      window, so a canvas presented in this session still appears even if its
      newest edit happened elsewhere; ``version`` counts this session's rows.

    Args:
        user_id: User requesting the action
        canvas_type: Optional filter (e.g. "sheets", "email")
        include_deleted: Include deleted canvases (default False)
        q: Optional search string (title / content / type / id)
        limit: Page size (default 60; capped at 200; None = no cap for
            internal callers that want the full set)
        offset: Page offset
        session_id: Optional chat-session scope (CanvasAudit.session_id)
    """
    try:
        from core.database import get_db_session
        from core.models import Canvas, CanvasAudit
        from sqlalchemy import func
        from sqlalchemy.orm import aliased

        with get_db_session() as db:
            # Latest audit row per canvas_id (deterministic: newest created_at,
            # then id as tiebreak for same-commit timestamps) + how many rows
            # this scope has per canvas (the sidebar's v{n} badge — one more
            # window over the same partition, no extra query).
            rn = (
                func.row_number()
                .over(
                    partition_by=CanvasAudit.canvas_id,
                    order_by=(CanvasAudit.created_at.desc(), CanvasAudit.id.desc()),
                )
                .label("rn")
            )
            version_count = (
                func.count()
                .over(partition_by=CanvasAudit.canvas_id)
                .label("version_count")
            )
            base = db.query(CanvasAudit, rn, version_count).filter(
                CanvasAudit.user_id == user_id,
                # Only AUTHORSHIP rows establish that a canvas belongs in this
                # user's gallery — the same predicate _verify_canvas_owner
                # authorizes with. Event-only rows (form submissions on a
                # shared canvas) used to list somebody else's canvas here while
                # every per-canvas endpoint 404'd on it; they also leaked the
                # owner's content through the listing's Canvas.content fallback.
                CanvasAudit.action_type.notin_(_EVENT_ONLY_ACTIONS),
            )
            if canvas_type:
                base = base.filter(CanvasAudit.canvas_type == canvas_type)
            if session_id:
                base = base.filter(CanvasAudit.session_id == session_id)

            subq = base.subquery()
            latest = (
                db.query(aliased(CanvasAudit, subq), subq.c.version_count)
                .filter(subq.c.rn == 1)
                .order_by(subq.c.created_at.desc(), subq.c.id.desc())
                .all()
            )

            # Canvas-row enrichment, two batched queries:
            # 1. names for every listed canvas (Canvas.name outranks
            #    content-derived titles — office /present canvases carry a
            #    real filename there);
            # 2. content ONLY for canvases whose audit details carry no body
            #    key at all (chat_draft_to_canvas writes the document only on
            #    the Canvas row — same fallback ladder as read_canvas).
            all_ids = [row.canvas_id for row, _vc in latest]
            canvas_names: Dict[str, str] = {}
            if all_ids:
                for cid, name in (
                    db.query(Canvas.id, Canvas.name)
                    .filter(Canvas.id.in_(all_ids))
                    .all()
                ):
                    canvas_names[cid] = name
            fallback_ids = []
            for row, _version_count in latest:
                details = row.details_json or {}
                if _audit_body(details) is None and "content" not in details and "data" not in details:
                    fallback_ids.append(row.canvas_id)
            canvas_content: Dict[str, Any] = {}
            if fallback_ids:
                for row in db.query(Canvas).filter(Canvas.id.in_(fallback_ids)).all():
                    canvas_content[row.id] = row.content

            # Goal-run back-links (GOAL_RUN_ORCHESTRATION.md): only canvases
            # that carry one — the gallery groups a goal's touch points by it.
            goal_run_links: Dict[str, str] = {}
            linked_ids = [cid for cid in all_ids]
            if linked_ids:
                for cid, grid in (
                    db.query(Canvas.id, Canvas.goal_run_id)
                    .filter(Canvas.id.in_(linked_ids), Canvas.goal_run_id.isnot(None))
                    .all()
                ):
                    goal_run_links[cid] = grid

            needle = (q or "").strip().lower()
            matches: list = []
            for row, version_count in latest:
                if row.action_type == "delete" and not include_deleted:
                    continue

                details = row.details_json or {}
                body = _audit_body(details)
                if body is None:
                    body = canvas_content.get(row.canvas_id)

                display_title = _derive_display_title(
                    row.canvas_type, details, body,
                    canvas_name=canvas_names.get(row.canvas_id),
                )

                if needle:
                    haystack = " ".join(
                        part.lower()
                        for part in (
                            display_title,
                            str(details.get("title") or ""),
                            row.canvas_type or "",
                            row.canvas_id,
                            _text_of(body),
                        )
                        if part
                    )
                    if needle not in haystack:
                        continue

                matches.append({
                    "canvas_id": row.canvas_id,
                    "canvas_type": row.canvas_type,
                    "action_type": row.action_type,
                    "title": details.get("title"),
                    "display_title": display_title,
                    "snippet": _content_snippet(body, q),
                    "deleted": row.action_type == "delete",
                    "last_updated": row.created_at.isoformat() if row.created_at else None,
                    "version": int(version_count or 1),
                    # Additive (GOAL_RUN_ORCHESTRATION.md §5): present only
                    # when the canvas was produced as a goal-run step.
                    **({"goal_run_id": goal_run_links[row.canvas_id]}
                       if row.canvas_id in goal_run_links else {}),
                })

            total = len(matches)
            if limit is None:
                # Internal full-set callers: no cap, no paging.
                page = matches[int(offset):]
            else:
                page_limit = max(1, min(int(limit), 200))
                page = matches[int(offset): int(offset) + page_limit]

            return {
                "success": True,
                "canvases": page,
                "count": len(page),
                "total": total,
            }
    except Exception as e:
        logger.error(f"Canvas list failed: {e}")
        return {"success": False, "error": str(e)}
