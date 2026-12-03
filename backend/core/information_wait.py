"""Durable information waits for admitted agent jobs.

A missing fact is not an action approval.  This module creates the existing
``HITLAction`` durable wait receipt with a distinct action type and a
server-owned execution binding; it never grants effect authority.  The same
row is answered through the normal HITL input surface (or the job-scoped
answer route), and the resume bridge re-dispatches the SAME admitted job.
"""
from __future__ import annotations

import copy
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import JSON as SAJSON, exists, select, update
from sqlalchemy.orm import Session

from core.models import HITLAction, HITLActionStatus, User

logger = logging.getLogger(__name__)

INFORMATION_WAIT_ACTION_TYPE = "agent_information_request"
INFORMATION_WAIT_ACTION_TYPES = frozenset({
    INFORMATION_WAIT_ACTION_TYPE,
    "agent_missing_information",
})

_QUESTION_LIMIT = 400
_FACT_LIMIT = 200
_SUBJECT_LIMIT = 200

# Owner-set, absolute job deadline. Stored as an ISO string in the existing
# ``AgentJob.result_summary`` JSON (additive key, no schema migration). It is
# absolute: waiting time and restarts never extend it. A job without this key
# keeps the legacy behavior exactly (no sweep, no deadline projection).
DEADLINE_FIELD = "deadline"
WAITING_SINCE_FIELD = "waiting_since"
DEADLINE_EXCEEDED_OUTCOME = "expired"
DEADLINE_EXCEEDED_REASON = "wait_deadline_exceeded"
DEADLINE_EXCEEDED_NEXT_ACTION = "review_deadline"


def _bounded(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def parse_deadline(value: Any) -> Optional[datetime]:
    """Parse an ISO deadline using the shared GoalRun wait parser.

    Returns ``None`` for an absent/unparseable value. Callers that accept a
    deadline as input reject ``None``; read projections fail open (an old or
    malformed row is not bricked).
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        from core.goals.goal_run_events import _parse_deadline

        return _parse_deadline(value)
    except Exception:  # noqa: BLE001 - malformed read must not crash a job
        return None


def canonical_deadline(value: Any) -> Optional[str]:
    """Return a canonical UTC ISO deadline string, or ``None`` if invalid."""
    parsed = parse_deadline(value)
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def deadline_passed(payload: Any, *, now: Optional[datetime] = None) -> bool:
    """True only when a valid absolute deadline has been reached.

    No/malformed deadline means "no deadline" (fail open on read), preserving
    legacy waits. Callers that write a deadline validate it at admission.
    """
    if not isinstance(payload, dict):
        return False
    parsed = parse_deadline(payload.get(DEADLINE_FIELD))
    if parsed is None:
        return False
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current >= parsed


def waiting_age_seconds(
    payload: Any, *, now: Optional[datetime] = None,
) -> Optional[int]:
    """Elapsed seconds since this job entered its current wait."""
    if not isinstance(payload, dict):
        return None
    since = parse_deadline(payload.get(WAITING_SINCE_FIELD))
    if since is None:
        return None
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return max(0, int((current - since).total_seconds()))


def is_information_wait_action(action_type: Any) -> bool:
    return str(action_type or "") in INFORMATION_WAIT_ACTION_TYPES


def _server_binding(context: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Resolve the server-owned identity from an admitted execution context."""
    ctx = dict(context or {})
    job_id = str(ctx.get("job_id") or "")
    execution_id = str(ctx.get("execution_id") or ctx.get("run_id") or "")
    agent_id = str(ctx.get("agent_id") or "")
    workspace = str(ctx.get("workspace_id") or "")
    if not (job_id and execution_id and agent_id and workspace):
        return None
    actor = str(ctx.get("actor_id") or ctx.get("user_id") or "")
    subject_label = _bounded(ctx.get("information_subject"), _SUBJECT_LIMIT)
    return {
        "job_id": job_id,
        "execution_id": execution_id,
        "run_id": execution_id,
        "agent_id": agent_id,
        "workspace_id": workspace,
        "tenant_id": (
            None if ctx.get("tenant_id") is None else str(ctx.get("tenant_id"))),
        "actor_id": actor or None,
        "user_id": actor or None,
        "subject": subject_label or None,
    }


def request_information_wait(
    context: Optional[Dict[str, Any]],
    *,
    question: Any,
    missing_fact: Any = None,
    requested_subject: Any = None,
) -> Optional[Dict[str, Any]]:
    """Create one durable, actionable information wait.

    Returns the verified receipt (the same shape exposed on the job) or
    ``None`` when the context is not an admitted job/execution.  A normal
    direct GenericAgent call has no durable job identity and therefore keeps
    its previous behavior instead of inventing a wait.
    """
    binding = _server_binding(context)
    if binding is None:
        return None
    text = _bounded(question, _QUESTION_LIMIT)
    if not text:
        return None

    correlation_id = str(uuid.uuid4())
    channel = (
        f"user:{binding['actor_id']}" if binding.get("actor_id")
        else f"workspace:{binding['workspace_id']}")
    subject = {
        "job_id": binding["job_id"],
        "execution_id": binding["execution_id"],
        "agent_id": binding["agent_id"],
        "workspace_id": binding["workspace_id"],
    }
    if binding.get("subject"):
        subject["label"] = binding["subject"]

    snapshot = {
        **binding,
        "correlation_id": correlation_id,
        "channel": channel,
        "question": text,
        "subject": dict(subject),
    }
    params = {
        "question": text,
        "missing_fact": _bounded(missing_fact, _FACT_LIMIT) or None,
        "requested_subject": _bounded(
            requested_subject, _SUBJECT_LIMIT) or None,
        "subject": dict(subject),
        "correlation_id": correlation_id,
        "channel": channel,
    }

    from core.database import get_db_session

    with get_db_session() as db:
        row = HITLAction(
            id=str(uuid.uuid4()),
            workspace_id=binding["workspace_id"],
            tenant_id=binding.get("tenant_id"),
            agent_id=binding["agent_id"],
            user_id=binding.get("actor_id"),
            action_type=INFORMATION_WAIT_ACTION_TYPE,
            platform="internal",
            params=params,
            reason=text,
            status=HITLActionStatus.PENDING.value,
            context_snapshot=snapshot,
        )
        db.add(row)
        db.commit()
        db.refresh(row)

    return {
        "hitl_action_id": str(row.id),
        "id": str(row.id),
        "kind": "information_request",
        "status": str(row.status),
        "verified": True,
        "question": text,
        "missing_fact": params["missing_fact"],
        "correlation_id": correlation_id,
        "channel": channel,
        "subject": dict(subject),
    }


# Job states that still own the same run slot. Kept local (rather than
# importing api.agent_routes) to keep this core module import-light; they match
# the public job lifecycle constants.
_WAITING_JOB_STATUSES = frozenset({
    "waiting", "awaiting_information", "awaiting_input", "awaiting_approval",
})
_ACTIVE_JOB_STATUSES = frozenset({"pending", "running"})


def _json_object(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    return {}


def _recovery_binding(action: HITLAction) -> Optional[Dict[str, Any]]:
    """Resolve the exact server-owned wait identity from the durable snapshot.

    Recovery must not reconstruct authority from caller-supplied params or
    partially-populated rows: every identity/material field comes from the
    server-written ``context_snapshot``. The accepted answer is the durable
    ``user_feedback`` on the approved row.
    """
    snapshot = _json_object(getattr(action, "context_snapshot", None))
    job_id = str(snapshot.get("job_id") or "")
    execution_id = str(
        snapshot.get("execution_id") or snapshot.get("run_id") or "")
    agent_id = str(snapshot.get("agent_id") or "")
    workspace_id = str(snapshot.get("workspace_id") or "")
    tenant_id = snapshot.get("tenant_id")
    correlation_id = str(snapshot.get("correlation_id") or "")
    actor_id = str(
        snapshot.get("actor_id") or snapshot.get("user_id") or "") or None
    answer = str(getattr(action, "user_feedback", None) or "").strip()
    reviewer_id = getattr(action, "reviewed_by", None)
    if not (
        job_id and execution_id and agent_id and workspace_id
        and correlation_id and answer
    ):
        return None
    return {
        "job_id": job_id,
        "execution_id": execution_id,
        "agent_id": agent_id,
        "workspace_id": workspace_id,
        "tenant_id": None if tenant_id is None else str(tenant_id),
        "actor_id": actor_id,
        "correlation_id": correlation_id,
        "answer": answer,
        "reviewer_id": None if reviewer_id is None else str(reviewer_id),
    }


def _matches_tenant(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return True
    return str(left) == str(right)


def actor_authority_reason(
    actor: Any, *, workspace_id: Any, tenant_id: Any,
) -> str:
    """Return why an already-loaded actor may not continue a frozen scope.

    This is the shared current-authority contract for information waits: the
    accepted answer/admission receipt is *not* perpetual authority. It reuses
    the existing User status/role, RBAC ``AGENT_RUN`` permission and
    personal-scope workspace semantics. An empty string means the actor still
    matches the originally admitted target.

    Tenant/workspace absence keeps the supported legacy/personal behavior:
    a missing tenant wildcard-matches (``_matches_tenant``) and a missing
    workspace resolves through ``resolve_workspace_id`` to the Personal
    Edition default. That keeps the null/default bootstrap twin valid while
    still refusing a *moved* actor whose current workspace differs from the
    admitted target in another real workspace.
    """
    if actor is None:
        return "actor_unavailable"
    if (
        not bool(getattr(actor, "is_active", False))
        or str(getattr(actor, "status", "")) != "active"
    ):
        return "actor_unavailable"

    actor_tenant = getattr(actor, "tenant_id", None)
    if (
        actor_tenant is not None
        and tenant_id is not None
        and str(actor_tenant) != str(tenant_id)
    ):
        return "actor_tenant_mismatch"

    target_workspace = str(workspace_id or "").strip()
    if target_workspace:
        from core.personal_scope import resolve_workspace_id

        if str(resolve_workspace_id(actor)) != target_workspace:
            return "actor_workspace_mismatch"

    from core.rbac_service import Permission, RBACService

    if not RBACService.check_permission(actor, Permission.AGENT_RUN):
        return "actor_permission_revoked"
    return ""


def current_actor_authority(
    session, *, actor_id: Any, workspace_id: Any, tenant_id: Any,
) -> tuple:
    """Re-read the actor in ``session`` and return ``(actor, reason)``.

    ``populate_existing`` is deliberate: a cached identity-map User can be
    older than a move/deactivation committed by another writer.
    """
    actor_id = str(actor_id or "").strip()
    if not actor_id:
        # Every admitted information wait is actor-owned: admission requires
        # the actor, and the snapshot is written from that execution context.
        # A missing original actor is therefore missing authority, not an
        # actorless service grant. Legacy rows stay readable, but readability
        # is not an execution grant.
        return None, "actor_missing"
    from core.models import User

    actor = (
        session.query(User)
        .filter(User.id == actor_id)
        .populate_existing()
        .first()
    )
    return actor, actor_authority_reason(
        actor, workspace_id=workspace_id, tenant_id=tenant_id)


def current_reviewer_authority(
    session, *, reviewer_id: Any, admitted_actor_id: Any,
    workspace_id: Any, tenant_id: Any,
    proxy_role: Any = None, proxy_permission: Any = None,
) -> tuple:
    """Re-read the actual reviewer and freeze its raw authority fields.

    The admitted owner remains the execution authority. This helper binds the
    *reviewer* (which may be an admin proxy) to the same current SQL row:
    status, is_active, role, tenant and raw workspace are captured for the
    caller's CAS. A proxy (reviewer != admitted owner) must still hold the
    existing admin role; the admitted owner may remain an ordinary member.
    """
    reviewer_id = str(reviewer_id or "").strip()
    if not reviewer_id:
        return None, "reviewer_missing"
    actor, reason = current_actor_authority(
        session,
        actor_id=reviewer_id,
        workspace_id=workspace_id,
        tenant_id=tenant_id,
    )
    if actor is None:
        return None, reason or "reviewer_missing"
    if reason:
        return None, reason
    admitted = str(admitted_actor_id or "").strip()
    if admitted and reviewer_id != admitted:
        allowed = True
        if proxy_role is not None:
            from core.security.rbac import user_meets_role

            allowed = user_meets_role(actor, proxy_role)
        elif proxy_permission is not None:
            from core.rbac_service import RBACService

            allowed = RBACService.check_permission(actor, proxy_permission)
        if not allowed:
            return None, "reviewer_permission_revoked"
    return {
        "id": str(actor.id),
        "status": getattr(actor, "status", None),
        "is_active": getattr(actor, "is_active", None),
        "role": getattr(actor, "role", None),
        "tenant_id": getattr(actor, "tenant_id", None),
        "workspace_id": getattr(actor, "workspace_id", None),
    }, ""


def reviewer_authority_conditions(state: Optional[Dict[str, Any]]) -> list:
    """Exact SQL conditions for one frozen reviewer authority snapshot."""
    from sqlalchemy import false

    from core.models import User

    if not isinstance(state, dict) or not str(state.get("id") or ""):
        return [false()]
    conditions = [User.id == str(state["id"])]
    for key, column in (
        ("status", User.status),
        ("is_active", User.is_active),
        ("role", User.role),
        ("tenant_id", User.tenant_id),
        ("workspace_id", User.workspace_id),
    ):
        value = state.get(key)
        conditions.append(
            column.is_(None) if value is None else column == value)
    return conditions


def actor_authority_conditions(
    *, actor_id: Any, workspace_id: Any, tenant_id: Any,
) -> list:
    """SQL conditions binding the same current-authority contract.

    Callers add these to the *same* conditional UPDATE that claims the waiting
    job, so a move/deactivation committed before that claim is observed by the
    write statement itself instead of a preceding read.
    """
    from sqlalchemy import false, or_

    from core.models import User, UserRole
    from core.personal_scope import PERSONAL_WORKSPACE_ID
    from core.rbac_service import Permission, get_role_permissions

    actor_id = str(actor_id or "").strip()
    if not actor_id:
        # Fail closed in the same statement that claims the job. The resume
        # consumer also refuses earlier with ``actor_missing``; this predicate
        # keeps any future claim site from turning an absent actor into a
        # wildcard authority match.
        return [false()]
    conditions = [
        User.id == actor_id,
        User.status == "active",
        User.is_active.is_(True),
    ]
    if tenant_id is not None:
        conditions.append(or_(
            User.tenant_id == str(tenant_id),
            User.tenant_id.is_(None),
        ))

    allowed_roles = {
        role.value
        for role, permissions in get_role_permissions().items()
        if Permission.AGENT_RUN in permissions
    }
    # SUPER_ADMIN is implicitly granted every permission by check_permission.
    allowed_roles.add(UserRole.SUPER_ADMIN.value)
    conditions.append(User.role.in_(sorted(allowed_roles)))

    target_workspace = str(workspace_id or "").strip()
    if target_workspace:
        if target_workspace == PERSONAL_WORKSPACE_ID:
            # Match ``resolve_workspace_id`` exactly: a Personal Edition actor
            # may carry NULL, the empty string, or the default id. Missing the
            # empty-string twin refuses a legitimate personal user at the very
            # claim UPDATE even though the Python pre-check accepts it.
            conditions.append(or_(
                User.workspace_id == target_workspace,
                User.workspace_id.is_(None),
                User.workspace_id == "",
            ))
        else:
            conditions.append(User.workspace_id == target_workspace)
    return conditions


# ------------------------------------------------ durable wait record CAS
#
# A wait row carries authority in more than its JSON snapshot: workspace,
# tenant, owner, action type and params are all consumed by the answer route
# and the resume bridge. The answer claim therefore compares the physical
# record material, not just ``context_snapshot``. Physical SQL NULL and a
# stored JSON null deserialize to the same Python ``None``, so the null kind
# is selected beside the ORM row and carried into the CAS predicate (the same
# canonical raw-JSON pattern used by the goal write service). This keeps a
# valid Personal/default/null row claimable without treating the two null
# kinds as interchangeable.

_WAIT_SNAPSHOT_BINDING_FIELDS = (
    "job_id",
    "execution_id",
    "run_id",
    "agent_id",
    "workspace_id",
    "tenant_id",
    "actor_id",
    "user_id",
    "correlation_id",
    "question",
    "subject",
)


def _wait_json_material(value: Any, *, sql_null: bool) -> Dict[str, Any]:
    """Freeze one JSON column with its exact physical null kind."""
    if sql_null:
        return {"present": False, "null_kind": "sql_null"}
    if value is None:
        return {"present": False, "null_kind": "json_null"}
    return {"present": True, "value": copy.deepcopy(value)}


def _wait_json_condition(column, material: Dict[str, Any]):
    """The exact prior JSON material, including both null kinds."""
    if material.get("present"):
        return column == material["value"]
    if material.get("null_kind") == "sql_null":
        return column.is_(None)
    # A stored JSON null is JSON text, not SQL NULL. ``IS NULL`` would match
    # zero rows and falsely report a changed wait for unchanged material.
    return column == SAJSON.NULL


def _wait_scalar_condition(column, value: Any):
    return column.is_(None) if value is None else column == value


def _load_wait_record(db: Session, action_id: str):
    """Load the wait row and both JSON null flags in one SELECT.

    The flags are selected with the row so the CAS compares one physical
    snapshot; a second statement could observe a peer transition between the
    value read and the flag read.
    """
    row = db.execute(
        select(
            HITLAction,
            HITLAction.context_snapshot.is_(None).label(
                "context_snapshot_sql_null"),
            HITLAction.params.is_(None).label("params_sql_null"),
        )
        .where(HITLAction.id == str(action_id))
        .execution_options(populate_existing=True)
    ).first()
    if row is None:
        return None
    return row[0], bool(row[1]), bool(row[2])


def _wait_record_material(
    action: HITLAction,
    *,
    context_snapshot_sql_null: bool,
    params_sql_null: bool,
) -> Dict[str, Any]:
    """Every immutable field the answer route/resume consumes, frozen once."""
    return {
        "id": str(action.id or ""),
        "status": str(action.status or ""),
        "action_type": str(action.action_type or ""),
        "agent_id": action.agent_id,
        "workspace_id": action.workspace_id,
        "tenant_id": action.tenant_id,
        "user_id": action.user_id,
        "params": _wait_json_material(
            action.params, sql_null=params_sql_null),
        "context_snapshot": _wait_json_material(
            action.context_snapshot, sql_null=context_snapshot_sql_null),
    }


def _wait_snapshot_binding(snapshot: Any) -> Dict[str, Any]:
    """The server-owned identity inside a wait snapshot.

    Accepted-answer and information-source additions are deliberately absent:
    they are the mutable result of answering, not part of the binding a lost
    CAS may reuse for an idempotent replay.
    """
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    return {
        field: copy.deepcopy(snapshot.get(field))
        for field in _WAIT_SNAPSHOT_BINDING_FIELDS
    }


def _wait_binding_material(
    action: HITLAction,
    *,
    context_snapshot_sql_null: bool,
    params_sql_null: bool,
) -> Dict[str, Any]:
    """Binding-only material for a lost-CAS replay recheck.

    Unlike :func:`_wait_record_material`, this ignores the accepted answer and
    source receipt written by a concurrent exact winner, but keeps every
    scope/owner/job/execution/correlation field an answer must still match.
    """
    snapshot = action.context_snapshot if isinstance(
        action.context_snapshot, dict) else {}
    if context_snapshot_sql_null:
        snapshot_kind = "sql_null"
    elif action.context_snapshot is None:
        snapshot_kind = "json_null"
    else:
        snapshot_kind = "object"
    return {
        "action_type": str(action.action_type or ""),
        "agent_id": action.agent_id,
        "workspace_id": action.workspace_id,
        "tenant_id": action.tenant_id,
        "user_id": action.user_id,
        "params": _wait_json_material(
            action.params, sql_null=params_sql_null),
        "context_snapshot_kind": snapshot_kind,
        "snapshot_binding": _wait_snapshot_binding(snapshot),
    }


def _wait_record_cas_conditions(material: Dict[str, Any]) -> List[Any]:
    """The same conditional UPDATE predicate for the full wait record."""
    return [
        HITLAction.id == material["id"],
        HITLAction.status == HITLActionStatus.PENDING.value,
        HITLAction.action_type == material["action_type"],
        _wait_scalar_condition(HITLAction.agent_id, material["agent_id"]),
        _wait_scalar_condition(
            HITLAction.workspace_id, material["workspace_id"]),
        _wait_scalar_condition(HITLAction.tenant_id, material["tenant_id"]),
        _wait_scalar_condition(HITLAction.user_id, material["user_id"]),
        _wait_json_condition(HITLAction.params, material["params"]),
        _wait_json_condition(
            HITLAction.context_snapshot, material["context_snapshot"]),
    ]


def _wait_actor_authority_condition(snapshot: Any):
    """Current authority for the admitted actor, in the same UPDATE."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    conditions = actor_authority_conditions(
        actor_id=(
            snapshot.get("actor_id") or snapshot.get("user_id") or ""),
        workspace_id=snapshot.get("workspace_id") or "",
        tenant_id=snapshot.get("tenant_id"),
    )
    if not conditions:
        return None
    return exists(select(User.id).where(*conditions))


def claim_information_wait_answer(
    db: Session,
    *,
    material: Dict[str, Any],
    snapshot: Dict[str, Any],
    answer: str,
    reviewed_by: str,
    reviewed_at: datetime,
    reviewer_state: Optional[Dict[str, Any]],
) -> bool:
    """Stage the exact answer claim in the caller's transaction.

    The caller owns commit, rollback, and replay reconciliation. The answer
    snapshot includes provenance validated by the caller.
    """
    conditions = _wait_record_cas_conditions(material)
    actor_condition = _wait_actor_authority_condition(
        material["context_snapshot"].get("value"))
    if actor_condition is not None:
        conditions.append(actor_condition)
    if reviewer_state is not None:
        conditions.append(exists(
            select(User.id).where(*reviewer_authority_conditions(reviewer_state))))
    claimed = db.execute(
        update(HITLAction)
        .where(*conditions)
        .values(
            status=HITLActionStatus.APPROVED.value,
            user_feedback=answer,
            reviewed_by=reviewed_by,
            reviewed_at=reviewed_at,
            context_snapshot=snapshot,
        )
    )
    return claimed.rowcount == 1


def _validate_recovery_target(session, action, binding) -> tuple:
    """Return ``(job, execution, reason)`` after checking exact server facts.

    A malformed, foreign, settled or unrelated action must never reach the
    resume consumer. ``reason`` is empty only for a valid target.
    """
    from core.models import AgentExecution, AgentJob, AgentRegistry

    job = session.get(AgentJob, binding["job_id"])
    if job is None:
        return None, None, "job_not_found"
    if str(job.agent_id or "") != binding["agent_id"]:
        return None, None, "job_agent_mismatch"
    execution = session.get(AgentExecution, binding["execution_id"])
    if execution is None:
        return None, None, "execution_not_found"
    if str(execution.agent_id or "") != binding["agent_id"]:
        return None, None, "execution_agent_mismatch"
    agent = session.get(AgentRegistry, binding["agent_id"])
    if agent is None:
        return None, None, "agent_not_found"
    if getattr(action, "agent_id", None) not in (None, binding["agent_id"]):
        return None, None, "action_agent_mismatch"
    for entity in (agent, execution):
        workspace = getattr(entity, "workspace_id", None)
        if workspace is not None and str(workspace) != binding["workspace_id"]:
            return None, None, "workspace_mismatch"
    action_workspace = getattr(action, "workspace_id", None)
    if (
        action_workspace is not None
        and str(action_workspace) != binding["workspace_id"]
    ):
        return None, None, "workspace_mismatch"
    for entity in (job, agent, execution, action):
        if not _matches_tenant(
                getattr(entity, "tenant_id", None), binding["tenant_id"]):
            return None, None, "tenant_mismatch"

    # The admitted actor must still hold the current authority for the frozen
    # target scope. The accepted answer row is history, not a perpetual grant.
    # A missing actor is checked too: an actorless binding cannot borrow the
    # answerer/reviewer or any other principal as execution authority.
    _actor, authority_reason = current_actor_authority(
        session,
        actor_id=binding.get("actor_id"),
        workspace_id=binding["workspace_id"],
        tenant_id=binding.get("tenant_id"),
    )
    if authority_reason:
        return None, None, authority_reason

    payload = _json_object(getattr(job, "result_summary", None))
    job_execution = str(
        payload.get("execution_id")
        or payload.get("dispatch_execution_id") or "")
    if job_execution != binding["execution_id"]:
        return None, None, "job_execution_mismatch"
    receipt = payload.get("wait_receipt")
    receipt_action = (
        str(receipt.get("hitl_action_id") or receipt.get("id") or "")
        if isinstance(receipt, dict) else "")
    if receipt_action != str(action.id):
        return None, None, "wait_receipt_mismatch"
    return job, execution, ""


async def _reconcile_interrupted_resume_claim(binding, *, bind=None) -> Dict[str, Any]:
    """Truthfully retire a claimed-but-unconfirmed continuation without replay.

    A dead process can die after the job CAS claim but before/while the resumed
    run executes. We cannot tell whether a side effect landed, so this must not
    re-dispatch. Verified-live owners are left alone; unknown ownership is
    reported, not asserted. Only a verified-dead owner is marked
    ``failed/uncertain`` with ``requires_reconciliation``.
    """
    from core.database import SessionLocal
    from core.execution_ownership import owner_liveness
    from core.models import AgentExecution, AgentJob

    from sqlalchemy.orm import Session
    session = Session(bind=bind) if bind is not None else SessionLocal()
    try:
        execution = session.get(AgentExecution, binding["execution_id"])
        if execution is None:
            return {"status": "skipped", "reason": "execution_not_found"}

        job = session.get(AgentJob, binding["job_id"])
        if job is None:
            return {"status": "skipped", "reason": "job_not_found"}
        if str(job.status or "") not in _ACTIVE_JOB_STATUSES:
            return {"status": "skipped", "reason": "job_already_settled"}
        payload = _json_object(job.result_summary)
        claim = payload.get("resume_claim")
        claim = dict(claim) if isinstance(claim, dict) else {}
        if (
            str(claim.get("action_id") or "") != str(binding["action_id"])
            or str(claim.get("execution_id") or "")
            != binding["execution_id"]
        ):
            return {"status": "skipped", "reason": "claim_not_for_this_wait"}

        # The claim records the process that won it. That is the authoritative
        # liveness signal: the execution owner stamp still names the original
        # waiting run, which is expected to be dead even when a successor is
        # actively resuming right now. Older claims without their own owner
        # remain unverified rather than borrowing the original stamp.
        claim_owner = claim.get("claim_owner")
        if isinstance(claim_owner, dict) and claim_owner.get("pid"):
            state, info = owner_liveness({"owner": claim_owner})
            owner_source = "resume_claim"
        else:
            # The execution stamp names the original waiting process, not
            # necessarily the successor that claimed this continuation. Its
            # death cannot prove an unowned successor claim is safe to retire.
            state, info = owner_liveness(execution.metadata_json)
            owner_source = "execution"
            # Keeping a live/unknown original owner untouched is conservative
            # and preserves the established diagnostic contract. Only death
            # is insufficient: it cannot retire an unowned successor claim.
            if state not in ("live", "self", "unknown"):
                return {"status": "skipped", "reason": "resume_claim_owner_unverified"}
        if state == "self" and str(getattr(binding.get("action"), "action_type", "")) == "never_autonomous_task":
            task_id = claim.get("registry_task_id")
            if isinstance(task_id, str) and task_id.startswith("task-admission:"):
                from core.agent_task_registry import agent_task_registry
                registered = agent_task_registry.get_task(task_id)
                if registered is None:
                    # This typed claimant registers synchronously before its
                    # claim commits. A verified SELF owner with a missing
                    # local registry task is interrupted, not a live worker.
                    # Other hosts/processes and legacy claims cannot borrow
                    # this evidence and remain governed by OS liveness.
                    state, owner_source = "local_task_missing", "registered_task"
                else:
                    identity = getattr(registered.task, "_atom_task_admission_identity", {})
                    from core.goal_run_decision_service import canonical_scope_id
                    if (not isinstance(identity, dict)
                            or registered.agent_id != binding["agent_id"]
                            or registered.agent_run_id != binding["execution_id"]
                            or registered.user_id != binding["actor_id"]
                            or identity.get("action_id") != binding["action_id"]
                            or identity.get("job_id") != binding["job_id"]
                            or any(canonical_scope_id(identity.get(key)) != canonical_scope_id(binding.get(key))
                                for key in ("workspace_id", "tenant_id"))
                            or identity.get("claim_owner") != claim_owner):
                        return {"status": "skipped", "reason": "registry_owner_unverified"}
                    if registered.task.done():
                        state, owner_source = "local_task_ended", "registered_task"
        if state in ("live", "self"):
            return {
                "status": "skipped", "reason": "live_owner",
                "owner_source": owner_source, **info}
        if state == "unknown":
            return {
                "status": "skipped", "reason": "unknown_owner",
                "owner_source": owner_source, **info}

        execution_status = str(execution.status or "")
        execution_terminal = execution_status in (
            "success", "completed", "failed", "cancelled", "timeout")
        if execution_status not in ("waiting", "running") and not execution_terminal:
            return {"status": "skipped", "reason": "execution_state_unverified"}

        now = datetime.now(timezone.utc)
        payload.update({
            "finished": True,
            "waiting": False,
            "status": "failed",
            "outcome": "uncertain",
            "reason": "execution_uncertain",
            "next_action": "reconcile_operation",
            "requires_reconciliation": True,
        })
        from sqlalchemy import update

        updated = session.execute(
            update(AgentJob)
            .where(
                AgentJob.id == binding["job_id"],
                AgentJob.status == job.status,
                AgentJob.result_summary == job.result_summary,
            )
            .values(
                status="failed",
                result_summary=json.dumps(payload, sort_keys=True),
                end_time=now,
            ))
        if updated.rowcount != 1:
            session.rollback()
            return {"status": "skipped", "reason": "job_changed_concurrently"}
        metadata = dict(execution.metadata_json or {})
        metadata["recovery"] = {
            "crashed": state == "dead",
            "recovered_at": now.isoformat(),
            "reason": "resume_claim_interrupted_uncertain",
            "owner_state": state,
        }
        # A terminal execution recorded before a lost job finalization is
        # retained, not overwritten or used alone to invent verified success.
        # The dead owned job still needs an explicit uncertain disposition.
        # Fence its exact execution material so a later peer always wins.
        execution_values = {"metadata_json": metadata}
        if not execution_terminal:
            execution_values.update(
                status="failed",
                error_message=(
                    "The owned continuation ended after the decision was accepted "
                    "and the same job was claimed, but before a durable result. The "
                    "effect is uncertain; reconcile before retrying."),
                completed_at=now,
            )
        settled_execution = session.execute(
            update(AgentExecution)
            .where(
                AgentExecution.id == binding["execution_id"],
                AgentExecution.status == execution.status,
                AgentExecution.agent_id == execution.agent_id,
                AgentExecution.workspace_id == execution.workspace_id,
                AgentExecution.tenant_id == execution.tenant_id,
                AgentExecution.metadata_json == execution.metadata_json,
            )
            .values(**execution_values))
        if settled_execution.rowcount != 1:
            session.rollback()
            return {
                "status": "skipped",
                "reason": "execution_changed_concurrently",
            }
        session.commit()
        return {
            "status": "uncertain",
            "reason": "resume_claim_interrupted_uncertain",
            "job_status": "failed",
            "requires_reconciliation": True,
        }
    finally:
        session.close()


async def _recover_one_accepted_wait(action_id: str) -> Dict[str, Any]:
    from core.database import SessionLocal

    session = SessionLocal()
    due = False
    try:
        action = session.get(HITLAction, str(action_id))
        if action is None:
            return {"status": "skipped", "reason": "wait_not_found"}
        from core.autonomy_policy import NEVER_TASK_ADMISSION_ACTION
        if action.action_type == NEVER_TASK_ADMISSION_ACTION:
            bind = session.get_bind()
            session.close()  # No caller transaction across resumed work.
            from core.agent_task_admission_resume import recover_task_admission
            return await recover_task_admission(str(action_id), bind=bind)
        if not is_information_wait_action(getattr(action, "action_type", None)):
            return {"status": "skipped", "reason": "not_information_wait"}
        if str(action.status or "") != HITLActionStatus.APPROVED.value:
            return {"status": "skipped", "reason": "not_approved"}
        binding = _recovery_binding(action)
        if binding is None:
            return {"status": "refused", "reason": "wait_binding_or_answer_missing"}
        job, execution, reason = _validate_recovery_target(
            session, action, binding)
        if reason:
            return {"status": "refused", "reason": reason}
        job_status = str(job.status or "")
        payload = _json_object(job.result_summary)
        # Accepted input is not a deadline extension. A fact accepted before
        # downtime must not revive a job whose absolute deadline elapsed while
        # the service was offline (the boot sweep runs first, and this guard
        # keeps a direct recovery caller from bypassing that rule).
        due = deadline_passed(payload)
        claim = payload.get("resume_claim")
        claim = dict(claim) if isinstance(claim, dict) else {}
        claimed_here = (
            str(claim.get("action_id") or "") == str(action.id)
            and str(claim.get("execution_id") or "") == binding["execution_id"]
        )
    finally:
        session.close()

    binding["action_id"] = str(action_id)
    if job_status == "success":
        # The child is already settled: never dispatch its accepted answer
        # again. Reconcile only its server-bound original parent through the
        # same exact-child controller used by the public continuation path.
        resource = payload.get("resource_binding")
        if not isinstance(resource, dict) or not resource.get("coordination_operation_id"):
            return {"status": "skipped", "reason": "settled_without_coordination"}
        from core.canvas_coordination_execution import (
            continue_after_information_wait, read_original_coordination,
        )
        from core.database import engine
        from sqlalchemy.orm import Session
        with Session(bind=engine) as parent_db:
            parent = read_original_coordination(
                parent_db, user_id=binding["actor_id"],
                operation_id=resource["coordination_operation_id"],
            )
        if (parent.get("status") == "verified"
                and (parent.get("data") or {}).get("status") == "completed"):
            return {"status": "skipped", "reason": "original_coordination_already_finalized"}
        from api.agent_routes import resume_information_wait_action
        validated = await resume_information_wait_action(
            str(action_id), approved=True, answer=None,
            reviewer_id=binding["reviewer_id"], bind=engine,
            correlation_id=binding["correlation_id"], settled_probe_only=True,
        )
        if validated.get("reason") != "job_not_waiting_for_this_answer":
            return {"status": "refused",
                    "reason": validated.get("reason") or "settled_answer_unverified",
                    "job_id": binding["job_id"], "execution_id": binding["execution_id"]}
        joined = await continue_after_information_wait(
            bind=engine, actor_id=binding["actor_id"],
            agent_id=binding["agent_id"], job_id=binding["job_id"],
            execution_id=binding["execution_id"],
        )
        if not isinstance(joined, dict) or joined.get("status") != "verified":
            return {"status": "refused", "reason": "original_coordination_unverified"}
        return {"status": "resumed", "reason": "original_coordination_reconciled",
                "job_id": binding["job_id"], "execution_id": binding["execution_id"]}
    if due:
        expired = expire_waiting_job(
            binding["job_id"], action_id=str(action_id))
        return {
            "status": "skipped",
            "reason": DEADLINE_EXCEEDED_REASON,
            "job_id": binding["job_id"],
            "execution_id": binding["execution_id"],
            "expired": bool(expired.get("expired")),
        }
    if job_status in _WAITING_JOB_STATUSES:
        from api.agent_routes import resume_information_wait_action
        from core.database import engine

        result = await resume_information_wait_action(
            str(action_id),
            approved=True,
            answer=None,
            reviewer_id=binding["reviewer_id"],
            bind=engine,
            correlation_id=binding["correlation_id"],
        )
        if result.get("resumed"):
            return {
                "status": "resumed",
                "job_id": binding["job_id"],
                "execution_id": binding["execution_id"],
                "job_status": result.get("job_status"),
            }
        return {
            "status": "skipped",
            "reason": result.get("reason") or result.get("status") or "not_resumed",
            "job_id": binding["job_id"],
            "execution_id": binding["execution_id"],
        }
    if job_status in _ACTIVE_JOB_STATUSES and claimed_here:
        return await _reconcile_interrupted_resume_claim(binding)
    if job_status in _ACTIVE_JOB_STATUSES:
        return {"status": "skipped", "reason": "job_active_without_this_claim"}
    return {"status": "skipped", "reason": "job_not_waiting"}


def _current_wait_action_id(payload: Dict[str, Any]) -> str:
    receipt = payload.get("wait_receipt")
    if isinstance(receipt, dict):
        action_id = str(
            receipt.get("hitl_action_id") or receipt.get("id") or "")
        if action_id:
            return action_id
    claim = payload.get("resume_claim")
    if isinstance(claim, dict):
        return str(claim.get("action_id") or "")
    return ""


_WAIT_TERMINAL_STATUSES = frozenset({
    HITLActionStatus.EXPIRED.value,
    HITLActionStatus.REJECTED.value,
})
_EXECUTION_LIVE_STATUSES = frozenset({"running", "paused"})


def expire_waiting_job(
    job_id: str, *, bind=None, now: Optional[datetime] = None,
    action_id: Optional[str] = None, db_session=None,
) -> Dict[str, Any]:
    """Atomically expire one waiting job whose absolute deadline has passed.

    The job, the current wait row and the waiting execution are CAS-settled in
    one transaction. A live/unknown running execution is never failed by the
    sweep. Returns a truthful detail dict; a missing/undue/concurrently changed
    row reports ``expired: False`` and changes nothing.

    ``db_session`` may supply the caller's already-open Session (the approval
    routes use it to keep the decision and the expiry in one transaction);
    otherwise the function owns and closes its session.
    """
    from sqlalchemy import update
    from sqlalchemy.orm import Session

    from core.models import AgentExecution, AgentJob, HITLAction

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    expired_at = current.isoformat()
    owns_session = db_session is None
    session = db_session
    if session is None:
        session = Session(bind=bind) if bind is not None else None
    if session is None:
        from core.database import SessionLocal

        session = SessionLocal()
    try:
        job = session.get(AgentJob, str(job_id))
        if job is None:
            return {"expired": False, "reason": "job_not_found",
                    "job_id": str(job_id)}
        if str(job.status or "") not in _WAITING_JOB_STATUSES:
            return {"expired": False, "reason": "job_not_waiting",
                    "job_id": str(job_id)}
        payload = _json_object(job.result_summary)
        if not deadline_passed(payload, now=current):
            return {"expired": False, "reason": "deadline_not_passed",
                    "job_id": str(job_id)}

        resolved_action = str(
            action_id or _current_wait_action_id(payload) or "")
        execution_id = str(
            payload.get("execution_id")
            or payload.get("dispatch_execution_id") or "")
        current_summary = job.result_summary

        execution = (
            session.get(AgentExecution, execution_id)
            if execution_id else None)
        execution_status = (
            str(execution.status or "") if execution is not None else "")
        if execution_status in _EXECUTION_LIVE_STATUSES:
            return {
                "expired": False,
                "reason": "execution_live",
                "job_id": str(job_id),
                "execution_id": execution_id,
            }

        wait = (
            session.get(HITLAction, resolved_action)
            if resolved_action else None)
        wait_status = (
            str(wait.status or "") if wait is not None else "")
        if wait is not None and wait_status not in (
            HITLActionStatus.PENDING.value,
            HITLActionStatus.APPROVED.value,
            *_WAIT_TERMINAL_STATUSES,
        ):
            return {
                "expired": False,
                "reason": "wait_changed",
                "job_id": str(job_id),
                "action_id": resolved_action,
            }

        if execution is not None and execution_status == "waiting":
            metadata = (
                dict(execution.metadata_json)
                if isinstance(execution.metadata_json, dict) else {})
            metadata["expiry"] = {
                "expired": True,
                "expired_at": expired_at,
                "reason": DEADLINE_EXCEEDED_REASON,
                "deadline": payload.get(DEADLINE_FIELD),
            }
            settled = session.execute(
                update(AgentExecution)
                .where(
                    AgentExecution.id == execution_id,
                    AgentExecution.status == "waiting",
                )
                .values(
                    status="failed",
                    error_message=(
                        "The owner-set absolute deadline for this job passed "
                        "while it was waiting for information. No further "
                        "work was started; review the deadline or start a new "
                        "authorized run."),
                    completed_at=current,
                    metadata_json=metadata,
                ))
            if settled.rowcount != 1:
                session.rollback()
                return {
                    "expired": False,
                    "reason": "execution_changed_concurrently",
                    "job_id": str(job_id),
                    "execution_id": execution_id,
                }

        if wait is not None and wait_status in (
            HITLActionStatus.PENDING.value,
            HITLActionStatus.APPROVED.value,
        ):
            expired_wait = session.execute(
                update(HITLAction)
                .where(
                    HITLAction.id == resolved_action,
                    HITLAction.status.in_((
                        HITLActionStatus.PENDING.value,
                        HITLActionStatus.APPROVED.value,
                    )),
                )
                .values(status=HITLActionStatus.EXPIRED.value))
            if expired_wait.rowcount != 1:
                session.rollback()
                return {
                    "expired": False,
                    "reason": "wait_changed_concurrently",
                    "job_id": str(job_id),
                    "action_id": resolved_action,
                }

        payload.update({
            "finished": True,
            "waiting": False,
            "status": "failed",
            "outcome": DEADLINE_EXCEEDED_OUTCOME,
            "reason": DEADLINE_EXCEEDED_REASON,
            "next_action": DEADLINE_EXCEEDED_NEXT_ACTION,
            "requires_reconciliation": False,
            "expired_at": expired_at,
            "deadline_passed": True,
        })
        settled_job = session.execute(
            update(AgentJob)
            .where(
                AgentJob.id == str(job_id),
                AgentJob.status.in_(tuple(_WAITING_JOB_STATUSES)),
                AgentJob.result_summary == current_summary,
            )
            .values(
                status="failed",
                result_summary=json.dumps(payload, sort_keys=True),
                end_time=current,
            ))
        if settled_job.rowcount != 1:
            session.rollback()
            return {
                "expired": False,
                "reason": "job_changed_concurrently",
                "job_id": str(job_id),
            }
        session.commit()
        return {
            "expired": True,
            "job_id": str(job_id),
            "action_id": resolved_action or None,
            "execution_id": execution_id or None,
            "deadline": payload.get(DEADLINE_FIELD),
            "expired_at": expired_at,
        }
    finally:
        if owns_session:
            session.close()


def expire_information_wait_if_due(
    action, *, bind=None, now: Optional[datetime] = None,
    db_session=None,
) -> Dict[str, Any]:
    """Expire the job behind one information-wait row, if its deadline passed."""
    if not is_information_wait_action(getattr(action, "action_type", None)):
        return {"expired": False, "reason": "not_information_wait"}
    snapshot = _json_object(getattr(action, "context_snapshot", None))
    job_id = str(snapshot.get("job_id") or "")
    if not job_id:
        return {"expired": False, "reason": "wait_binding_missing"}
    return expire_waiting_job(
        job_id, bind=bind, now=now, action_id=str(action.id),
        db_session=db_session)


def expire_due_information_waits(
    *, batch_size: int = 20, max_pages: int = 0, bind=None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Bounded, keyset-paged boot/maintenance pass over due waiting jobs.

    Selection is ``AgentJob.status == waiting`` only; a job without a deadline
    is scanned but never changed, so legacy waits keep their old behavior. The
    page is committed/closed before each per-job CAS, avoiding a reader lock
    across the writer transaction. Idempotent: a second pass finds nothing.
    """
    from sqlalchemy import func
    from sqlalchemy.orm import sessionmaker

    from core.models import AgentJob

    batch_size = max(1, min(int(batch_size), 100))
    max_pages = max(0, int(max_pages))
    make_session = (
        sessionmaker(bind=bind) if bind is not None
        else None)

    def _session():
        if make_session is not None:
            return make_session()
        from core.database import SessionLocal

        return SessionLocal()

    summary: Dict[str, Any] = {
        "pages": 0,
        "scanned_jobs": 0,
        "expired": 0,
        "skipped": 0,
        "errors": 0,
        "complete": True,
        "details": [],
    }
    session = _session()
    try:
        through_id = session.query(func.max(AgentJob.id)).filter(
            AgentJob.status.in_(tuple(sorted(_WAITING_JOB_STATUSES)))
        ).scalar()
    finally:
        session.close()
    if through_id is None:
        return summary

    after_id = ""
    complete = False
    while max_pages == 0 or summary["pages"] < max_pages:
        session = _session()
        try:
            jobs = (
                session.query(AgentJob)
                .filter(
                    AgentJob.status.in_(tuple(sorted(_WAITING_JOB_STATUSES))),
                    AgentJob.id > after_id,
                    AgentJob.id <= str(through_id),
                )
                .order_by(AgentJob.id.asc())
                .limit(batch_size)
                .all()
            )
            page = [
                (str(job.id), _json_object(job.result_summary))
                for job in jobs
            ]
        finally:
            session.close()
        summary["pages"] += 1
        summary["scanned_jobs"] += len(page)
        for job_id, payload in page:
            if not deadline_passed(payload, now=now):
                continue
            try:
                detail = expire_waiting_job(
                    job_id, bind=bind, now=now)
            except Exception as exc:  # noqa: BLE001 - one row must not stop boot
                logger.error(
                    "Information wait deadline expiry failed for %s: %s",
                    job_id, type(exc).__name__)
                detail = {
                    "expired": False,
                    "reason": "expiry_error",
                    "job_id": job_id,
                }
                summary["errors"] += 1
            detail["job_id"] = job_id
            summary["details"].append(detail)
            if detail.get("expired"):
                summary["expired"] += 1
            else:
                summary["skipped"] += 1
        if len(page) < batch_size:
            after_id = page[-1][0] if page else after_id
            complete = True
            break
        after_id = page[-1][0]
    summary["complete"] = complete
    if not complete:
        logger.warning(
            "Information wait deadline expiry stopped at the page safety "
            "limit: pages=%s scanned=%s", summary["pages"],
            summary["scanned_jobs"])
    if summary["expired"]:
        logger.warning(
            "Information wait deadline expiry: expired=%s skipped=%s "
            "pages=%s complete=%s", summary["expired"], summary["skipped"],
            summary["pages"], summary["complete"])
    return summary


def _accepted_recovery_job_filter():
    """Active waits plus settled coordination children that can lose a join.

    The text match only narrows discovery; all parsed bindings, accepted wait
    identities and current authority are checked before the canonical owner
    controller runs. Ordinary completed-job history is excluded.
    """
    from sqlalchemy import and_, or_
    from core.models import AgentJob
    return or_(
        AgentJob.status.in_(tuple(sorted(_WAITING_JOB_STATUSES | _ACTIVE_JOB_STATUSES))),
        and_(AgentJob.status == "success",
             AgentJob.result_summary.contains('"coordination_operation_id"')),
    )


def _eligible_accepted_page(
    session, *, after_id: str, batch: int, through_id: Optional[str] = None,
) -> tuple:
    """Return ``(eligible_action_ids, last_job_id, exhausted, scanned)`` for one page.

    Pages cover active waits and settled coordination children. They are keyed
    on ``AgentJob.id`` rather than an offset, so jobs that settle
    while a scan is running cannot shift later rows into a missed window.
    Unanswered/pending jobs are skipped without consuming the accepted-wait
    budget: the scan advances by one page and continues.
    """
    from core.models import AgentJob
    from core.autonomy_policy import NEVER_TASK_ADMISSION_ACTION
    from sqlalchemy import and_, or_

    page_size = max(1, min(int(batch), 100))
    query = session.query(AgentJob).filter(_accepted_recovery_job_filter())
    if after_id:
        query = query.filter(AgentJob.id > after_id)
    if through_id is not None:
        query = query.filter(AgentJob.id <= through_id)
    jobs = query.order_by(AgentJob.id.asc()).limit(page_size).all()
    if not jobs:
        return [], after_id, True, 0
    last_id = str(jobs[-1].id)
    exhausted = len(jobs) < page_size
    action_ids = []
    seen = set()
    for job in jobs:
        action_id = _current_wait_action_id(_json_object(job.result_summary))
        if action_id and action_id not in seen:
            seen.add(action_id)
            action_ids.append(action_id)
    if not action_ids:
        return [], last_id, exhausted, len(jobs)
    rows = (
        session.query(HITLAction)
        .filter(
            HITLAction.id.in_(action_ids),
            # Facts still require an approved answer. Task permissions have
            # a separate typed consumer; rejected decisions settle work only.
            or_(
                and_(HITLAction.action_type.in_(tuple(sorted(INFORMATION_WAIT_ACTION_TYPES))),
                    HITLAction.status == HITLActionStatus.APPROVED.value),
                and_(HITLAction.action_type == NEVER_TASK_ADMISSION_ACTION,
                    HITLAction.status.in_(("approved", "rejected"))),
            ),
        )
        .all()
    )
    approved = {str(row.id) for row in rows}
    eligible = [action_id for action_id in action_ids if action_id in approved]
    return eligible, last_id, exhausted, len(jobs)


def _merge_recovery_detail(summary: Dict[str, Any], detail: Dict[str, Any]) -> None:
    summary["details"].append(detail)
    if detail.get("status") == "resumed":
        summary["resumed"] += 1
    elif detail.get("status") == "uncertain":
        summary["uncertain"] += 1
    elif detail.get("status") == "refused":
        summary["refused"] += 1
    else:
        summary["skipped"] += 1


def _empty_recovery_summary() -> Dict[str, Any]:
    return {
        "examined": 0,
        "resumed": 0,
        "skipped": 0,
        "refused": 0,
        "uncertain": 0,
        "details": [],
    }


async def recover_accepted_information_waits(*, limit: int = 20) -> Dict[str, Any]:
    """Process one bounded batch of accepted information waits.

    This is the batch API. The startup driver
    :func:`drain_accepted_information_waits` pages the finite active-job set
    until every accepted fact has been considered, so a normal boot is not
    limited to one batch.
    """
    from core.database import SessionLocal

    limit = max(0, min(int(limit), 100))
    if limit == 0:
        return _empty_recovery_summary()
    session = SessionLocal()
    try:
        action_ids, _last_id, _exhausted, _scanned = _eligible_accepted_page(
            session, after_id="", batch=limit)
    finally:
        session.close()

    summary = _empty_recovery_summary()
    summary["examined"] = len(action_ids)
    for action_id in action_ids:
        try:
            detail = await _recover_one_accepted_wait(action_id)
        except Exception as exc:  # noqa: BLE001 — one bad row must not stop boot
            logger.error(
                "Accepted information wait recovery failed for %s: %s",
                action_id, type(exc).__name__)
            detail = {"status": "refused", "reason": "recovery_error"}
        detail["action_id"] = action_id
        _merge_recovery_detail(summary, detail)
    if summary["resumed"] or summary["uncertain"]:
        logger.warning(
            "Accepted information wait recovery: resumed=%s uncertain=%s "
            "skipped=%s refused=%s",
            summary["resumed"], summary["uncertain"],
            summary["skipped"], summary["refused"])
    return summary


async def drain_accepted_information_waits(
    *, batch_size: int = 20, max_pages: int = 0,
) -> Dict[str, Any]:
    """Drain the finite boot backlog of accepted information waits.

    Starts at the first eligible job and keyset-pages forward, processing each
    page's eligible accepted waits before moving on. Unanswered/pending history
    therefore cannot block a later accepted fact, and a second startup sees no
    resumed work (finalized original parents are explicit skips). Work is
    still bounded per page and yields between pages; it is a one-shot startup
    pass, not a polling daemon or a second engine. ``max_pages`` is an optional
    safety bound for callers/tests; zero means drain the finite active set.
    """
    import asyncio

    from core.database import SessionLocal

    batch_size = max(1, min(int(batch_size), 100))
    max_pages = max(0, int(max_pages))
    summary = _empty_recovery_summary()
    summary.update({"pages": 0, "scanned_jobs": 0, "complete": True})
    # Freeze the boot backlog boundary. Jobs admitted while this pass runs
    # use their normal input consumer and cannot extend startup indefinitely.
    from sqlalchemy import func
    from core.models import AgentJob

    session = SessionLocal()
    try:
        through_id = session.query(func.max(AgentJob.id)).filter(
            _accepted_recovery_job_filter()).scalar()
    finally:
        session.close()
    if through_id is None:
        return summary
    after_id = ""
    complete = False
    while max_pages == 0 or summary["pages"] < max_pages:
        session = SessionLocal()
        try:
            action_ids, after_id, exhausted, scanned = _eligible_accepted_page(
                session, after_id=after_id, batch=batch_size,
                through_id=str(through_id))
        finally:
            session.close()
        summary["pages"] += 1
        summary["scanned_jobs"] += scanned
        summary["examined"] += len(action_ids)
        for action_id in action_ids:
            try:
                detail = await _recover_one_accepted_wait(action_id)
            except Exception as exc:  # noqa: BLE001 — one bad row must not stop boot
                logger.error(
                    "Accepted information wait recovery failed for %s: %s",
                    action_id, type(exc).__name__)
                detail = {"status": "refused", "reason": "recovery_error"}
            detail["action_id"] = action_id
            _merge_recovery_detail(summary, detail)
        if exhausted:
            complete = True
            break
        # Bound each burst and let the event loop run between pages.
        await asyncio.sleep(0)
    summary["complete"] = complete
    if not complete:
        logger.warning(
            "Accepted information wait recovery stopped at the page safety "
            "limit: pages=%s examined=%s", summary["pages"],
            summary["examined"])
    if summary["resumed"] or summary["uncertain"]:
        logger.warning(
            "Accepted information wait drain: resumed=%s uncertain=%s "
            "skipped=%s refused=%s pages=%s complete=%s",
            summary["resumed"], summary["uncertain"], summary["skipped"],
            summary["refused"], summary["pages"], summary["complete"])
    return summary
