"""Read-scope and subject-authority rules for the agent action audit trail.

The audit trail is both an ordinary member's own-work record and a
supervisor's workspace review surface. This module owns the ONE general read
scope both cases share, so the four audit read endpoints and the
correction-request link writer cannot drift apart.

Scope rules (all derived from the persisted ``User`` row, never a token or a
request body):

* Ordinary member — rows whose ``user_id`` is the caller's. Unbound legacy
  rows (``user_id IS NULL``) are *not* assigned to an arbitrary member.
* Supervisor (TEAM_LEAD+) — every user's rows in the caller's CURRENT
  workspace only. There is no global all-users read.
* Workspace — a real workspace stays exact. A personal/null actor keeps the
  documented Personal-Edition default compatibility (``None``/``""``/
  ``default``), mirroring ``api.agent_routes._reader_scope``. A caller with a
  real workspace never inherits the shared default bucket.
* Active account — a deactivated or deleted account is refused even when its
  JWT is still cryptographically valid.

Execution ids are matched exactly, with LIKE metacharacters escaped, and the
parsed metadata value is re-checked in Python. A ``%``/``_`` filter can never
widen the query.
"""
from __future__ import annotations

import json
import re
from datetime import timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from core.models import (
    AgentExecution,
    AuditEventType,
    AuditLog,
    User,
    UserRole,
    UserStatus,
)
from core.personal_scope import (
    PERSONAL_WORKSPACE_ID,
    resolve_tenant_id,
    resolve_workspace_id,
)
from core.security.rbac import user_meets_role

AUDIT_EVENT_TYPES = ("agent_action", "llm_call")
SUPERVISOR_MIN_ROLE = UserRole.TEAM_LEAD

# Workflow-template decision receipts are written by
# core.workflow_template_write_service with this exact schema and action set.
# They are deliberately kept here (instead of importing the write service) so
# the general audit reader stays free of the workflow-template system.
WORKFLOW_TEMPLATE_RECEIPT_SCHEMA = "atom-workflow-template-decision-1"
WORKFLOW_TEMPLATE_RECEIPT_ACTIONS: Dict[str, str] = {
    "workflow_template_created": "created",
    "workflow_template_imported": "imported",
    "workflow_template_updated": "updated",
}
MAX_WORKFLOW_TEMPLATE_RECEIPTS = 100

# Task/project operation receipts are written by core.task_write_service and
# core.project_write_service through core.agent_decision_write_service with
# this exact schema and action set.
TASK_PROJECT_RECEIPT_SCHEMA = "atom-agent-decision-1"
TASK_PROJECT_RECEIPT_ACTIONS = (
    "task_create",
    "task_update",
    "task_delete",
    "project_create",
    "project_update",
)
MAX_TASK_PROJECT_RECEIPTS = 100

# Execution ids are server-minted (UUIDs) but durable readers also accept
# legacy ids such as ``e1``/``legacy-1``. Percent/underscore are deliberately
# NOT accepted: they are LIKE wildcards and have no business in an id.
EXECUTION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
AUDIT_ROW_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
# Identifiers accepted for a governed correction channel target. No URLs,
# slashes, query separators or percent-encoding can pass.
CORRECTION_TARGET_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,191}$")

# The only supported repair channels. The UI builds a relative link from the
# channel name plus a validated target id; the backend never stores a URL.
CORRECTION_CHANNELS: Dict[str, str] = {
    "activity": "Activity (goal run)",
    "learning": "Learning review",
    "assignment": "Assignments",
    "autodev": "Auto-Dev review",
}


class AuditAccessDenied(Exception):
    """A refusal that the API layer translates into an honest HTTP status."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def authoritative_actor(db: Session, current_user: User) -> User:
    """Return the active, current ``User`` row for an audit read.

    The token object is only a subject hint. Role, workspace and active state
    are re-read here so a stale JWT cannot preserve authority that has since
    changed or been revoked.
    """
    actor_id = str(getattr(current_user, "id", "") or "")
    if not actor_id:
        raise AuditAccessDenied(
            401, "AUTHENTICATION_REQUIRED", "Authentication required.")

    try:
        actor = (
            db.query(User)
            .filter(User.id == actor_id)
            .populate_existing()
            .first()
        )
    except Exception as exc:  # noqa: BLE001 — unreadable authority fails closed
        raise AuditAccessDenied(
            503,
            "AUDIT_AUTHORITY_UNAVAILABLE",
            "Audit authority is temporarily unavailable; retry.",
        ) from exc

    if actor is None:
        raise AuditAccessDenied(
            401, "AUTHENTICATION_REQUIRED", "Authentication required.")
    if (
        str(getattr(actor, "status", "") or "") != UserStatus.ACTIVE.value
        or getattr(actor, "is_active", None) is False
    ):
        raise AuditAccessDenied(
            403,
            "ACCOUNT_NOT_ACTIVE",
            "This account is not active. Sign in with an active account.",
        )
    return actor


def resolve_audit_scope(actor: User) -> Dict[str, Any]:
    """Resolve the supported audit read scope from the authoritative row.

    Mirrors ``api.agent_routes._reader_scope``: a real workspace stays exact;
    only an explicitly personal/null actor gets the default compatibility
    bucket. ``supervisor`` widens *whose* rows are visible, never *which*
    workspace.
    """
    raw_workspace = getattr(actor, "workspace_id", None)
    workspace = str(resolve_workspace_id(actor)).strip()
    tenant = str(resolve_tenant_id(actor)).strip()
    personal = raw_workspace in (None, "") or workspace == PERSONAL_WORKSPACE_ID
    supervisor = user_meets_role(actor, SUPERVISOR_MIN_ROLE)
    return {
        "user_id": str(actor.id),
        "workspace_id": workspace,
        "tenant_id": tenant,
        "personal": personal,
        "supervisor": supervisor,
        "kind": "workspace" if supervisor else "owner",
    }


def _workspace_condition(scope: Dict[str, Any]):
    """Workspace boundary for audit rows.

    The audit writer stamps ``workspace_id`` (falling back to ``default`` for
    legacy context-less writes). A real-workspace reader is held to its exact
    workspace; the personal reader keeps the documented default compatibility.
    """
    if scope["personal"]:
        return or_(
            AuditLog.workspace_id.is_(None),
            AuditLog.workspace_id == "",
            AuditLog.workspace_id == PERSONAL_WORKSPACE_ID,
            AuditLog.workspace_id == scope["workspace_id"],
        )
    return AuditLog.workspace_id == scope["workspace_id"]


def _actor_workspace_condition(scope: Dict[str, Any]):
    """Actor ownership plus workspace boundary, shared by audit readers.

    A supervisor widens *whose* rows are visible but never *which* workspace;
    an ordinary member stays bound to rows stamped with their own user id.
    """
    conditions = [_workspace_condition(scope)]
    if not scope["supervisor"]:
        # Owner scope: only rows stamped with this actor. Unbound legacy rows
        # remain unassigned rather than being handed to the first member.
        conditions.append(AuditLog.user_id == scope["user_id"])
    return and_(*conditions)


def audit_row_condition(scope: Dict[str, Any]):
    """The single SQL predicate shared by every agent-feed audit read."""
    return and_(
        AuditLog.event_type.in_(AUDIT_EVENT_TYPES),
        _actor_workspace_condition(scope),
    )


def workflow_template_receipt_condition(
    scope: Dict[str, Any], template_id: str,
):
    """Exact, scoped predicate for historical workflow-template receipts.

    Reuses the agent feed's actor/workspace boundary, then narrows to the
    caller's exact tenant, the known decision event/actions and one exact
    template target. The schema and target metadata are re-checked in Python
    by ``read_workflow_template_receipts``.
    """
    return and_(
        _actor_workspace_condition(scope),
        AuditLog.tenant_id == scope["tenant_id"],
        AuditLog.event_type == AuditEventType.UPDATE.value,
        AuditLog.action.in_(tuple(WORKFLOW_TEMPLATE_RECEIPT_ACTIONS)),
        AuditLog.resource == f"workflow_template:{template_id}",
        AuditLog.success.is_(True),
    )


def read_workflow_template_receipts(
    db: Session, scope: Dict[str, Any], template_id: str, limit: int = 20,
) -> List[Dict[str, Any]]:
    """Read historical create/import/update receipts for one exact target.

    Pure read: the current template file is never consulted, so a later
    correction cannot rewrite or hide the original receipt. Only the known
    decision schema/actions are projected; raw metadata and actor emails are
    never returned.
    """
    if not isinstance(template_id, str) or not template_id:
        return []
    try:
        bounded = max(1, min(int(limit), MAX_WORKFLOW_TEMPLATE_RECEIPTS))
    except (TypeError, ValueError):
        bounded = 20

    rows = (
        db.query(AuditLog)
        .filter(workflow_template_receipt_condition(scope, template_id))
        .order_by(AuditLog.timestamp.desc(), AuditLog.id.desc())
        .limit(bounded)
        .all()
    )

    items: List[Dict[str, Any]] = []
    seen = set()
    for row in rows:
        if row.id in seen or row.timestamp is None:
            continue
        metadata = parse_metadata(row.metadata_json)
        if (
            metadata.get("schema") != WORKFLOW_TEMPLATE_RECEIPT_SCHEMA
            or metadata.get("action") != row.action
            or metadata.get("operation_id") != row.id
            or metadata.get("target_id") != template_id
        ):
            continue
        action = WORKFLOW_TEMPLATE_RECEIPT_ACTIONS.get(str(row.action or ""))
        if action is None:
            continue
        seen.add(row.id)
        items.append({
            "audit_id": str(row.id),
            "operation_id": str(row.id),
            "action": action,
            "recorded_at": row.timestamp.isoformat(),
            "target_id": template_id,
        })
    return items


def task_project_receipt_condition(scope: Dict[str, Any]):
    """Exact, scoped predicate for historical task/project decision receipts.

    Reuses the agent feed's actor/workspace boundary plus the workflow receipt
    pattern: exact tenant, known UPDATE decision actions and success. Personal
    rows always require the exact actor, even for a supervisor.
    """
    conditions = [
        _actor_workspace_condition(scope),
        AuditLog.tenant_id == scope["tenant_id"],
        AuditLog.event_type == AuditEventType.UPDATE.value,
        AuditLog.action.in_(TASK_PROJECT_RECEIPT_ACTIONS),
        AuditLog.success.is_(True),
    ]
    if scope["personal"]:
        conditions.append(AuditLog.user_id == scope["user_id"])
    return and_(*conditions)


def _task_project_receipt_item(row: AuditLog) -> Optional[Dict[str, Any]]:
    if row.id is None or row.timestamp is None:
        return None
    if str(row.action or "") not in TASK_PROJECT_RECEIPT_ACTIONS:
        return None
    resource = row.resource if isinstance(row.resource, str) else ""
    if resource.startswith("task:"):
        target_type = "task"
    elif resource.startswith("project:"):
        target_type = "project"
    else:
        return None
    if not str(row.action or "").startswith(target_type + "_"):
        return None
    metadata = parse_metadata(row.metadata_json)
    if metadata.get("schema") != TASK_PROJECT_RECEIPT_SCHEMA:
        return None
    actor_id = metadata.get("actor_id")
    operation_id = metadata.get("operation_id")
    target_id = metadata.get("target_id")
    row_tenant = row.tenant_id
    metadata_tenant = metadata.get("tenant_id")
    target_tenant = metadata.get("target_tenant_id")
    if (
        not isinstance(actor_id, str)
        or not actor_id
        or row.user_id is None
        or actor_id != str(row.user_id)
        or not isinstance(operation_id, str)
        or not operation_id
        or operation_id != str(row.id)
        or metadata.get("action") != row.action
        or not isinstance(target_id, str)
        or not target_id
        or metadata.get("resource") != resource
        or resource != f"{target_type}:{target_id}"
        or not isinstance(row_tenant, str)
        or not row_tenant
        or not isinstance(metadata_tenant, str)
        or metadata_tenant != row_tenant
        or not isinstance(target_tenant, str)
        or target_tenant != row_tenant
    ):
        return None
    recorded_at = row.timestamp
    if recorded_at.tzinfo is None or recorded_at.utcoffset() is None:
        recorded_at = recorded_at.replace(tzinfo=timezone.utc)
    return {
        "audit_id": str(row.id),
        "operation_id": str(row.id),
        "action": row.action,
        "recorded_at": recorded_at.isoformat(),
        "target_id": target_id,
        "target_type": target_type,
    }


def read_task_project_receipts(
    db: Session, scope: Dict[str, Any], limit: int = 20, offset: int = 0,
) -> Dict[str, Any]:
    """Read bounded historical task/project receipts inside the caller's scope.

    Pure read: rows are re-checked against the persisted decision schema and
    exact row identity; raw metadata is never projected. Ordering is by
    timestamp then audit id, both descending, and invalid rows are skipped
    before limit/offset are applied so ``has_more`` is truthful.
    """
    try:
        bounded = max(1, min(int(limit), MAX_TASK_PROJECT_RECEIPTS))
    except (TypeError, ValueError):
        bounded = 20
    try:
        skip = max(0, int(offset))
    except (TypeError, ValueError):
        skip = 0

    query = (
        db.query(AuditLog)
        .filter(task_project_receipt_condition(scope))
        .order_by(AuditLog.timestamp.desc(), AuditLog.id.desc())
    )
    items: List[Dict[str, Any]] = []
    has_more = False
    skipped = 0
    raw_offset = 0
    batch_size = 100
    while True:
        batch = query.limit(batch_size).offset(raw_offset).all()
        if not batch:
            break
        raw_offset += len(batch)
        for row in batch:
            item = _task_project_receipt_item(row)
            if item is None:
                continue
            if skipped < skip:
                skipped += 1
                continue
            if len(items) < bounded:
                items.append(item)
            else:
                has_more = True
                break
        if has_more or len(batch) < batch_size:
            break
    return {"items": items, "has_more": has_more}


def scoped_event_query(db: Session, scope: Dict[str, Any]):
    return db.query(AuditLog).filter(audit_row_condition(scope))


def execution_identifier_valid(execution_id: Any) -> bool:
    return isinstance(execution_id, str) and bool(EXECUTION_ID_RE.match(execution_id))


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def exact_execution_condition(execution_id: str):
    """JSON-fragment match for one execution id, with LIKE escaping.

    The needle is derived from ``json.dumps`` (writer/reader stay consistent)
    and every LIKE metacharacter is escaped with an explicit escape char.
    Callers must still re-check the parsed value (``row_execution_id``) so a
    serialization quirk cannot turn this into a substring match.
    """
    from core.agent_action_audit import execution_needle

    needle = execution_needle(execution_id)
    return AuditLog.metadata_json.like(
        f"%{_escape_like(needle)}%", escape="\\")


def parse_metadata(raw: Any) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def row_execution_id(row: AuditLog) -> Optional[str]:
    value = parse_metadata(row.metadata_json).get("agent_execution_id")
    return str(value) if value else None


def execution_workspace_visible(scope: Dict[str, Any], execution: AgentExecution) -> bool:
    """Whether an execution's frozen workspace belongs to the reader's scope."""
    workspace = getattr(execution, "workspace_id", None)
    if scope["personal"]:
        return workspace in (None, "", PERSONAL_WORKSPACE_ID, scope["workspace_id"])
    return workspace == scope["workspace_id"]


def execution_visible_to_scope(
    db: Session,
    scope: Dict[str, Any],
    execution_id: str,
) -> bool:
    """Prove an execution is inside the reader's scope before reading it.

    A member needs at least one owner-scoped audit row for the execution; the
    row's presence is the durable ownership evidence (AgentExecution itself
    has no user column). A supervisor additionally sees a workspace-bound
    execution that has no per-event trail.
    """
    if not execution_identifier_valid(execution_id):
        return False

    execution = (
        db.query(AgentExecution)
        .filter(AgentExecution.id == execution_id)
        .first()
    )
    if execution is not None and not execution_workspace_visible(scope, execution):
        return False

    owned_row = (
        scoped_event_query(db, scope)
        .filter(exact_execution_condition(execution_id))
        .first()
    )
    if owned_row is not None and row_execution_id(owned_row) == execution_id:
        return True
    if scope["supervisor"] and execution is not None:
        return True
    return False


def authorized_feedback_execution(db, scope, execution_id, agent_id):
    """Resolve the existing execution-owner rule for every feedback surface."""
    if (not execution_identifier_valid(execution_id)
            or not execution_visible_to_scope(db, scope, execution_id)):
        raise AuditAccessDenied(404, "AUDIT_SUBJECT_NOT_FOUND",
            "That execution is not in your authorized audit scope; no correction was recorded.")
    execution = db.query(AgentExecution).filter(AgentExecution.id == execution_id).first()
    if execution is not None:
        if execution.tenant_id not in (None, "", "default", scope["tenant_id"]):
            raise AuditAccessDenied(404, "AUDIT_SUBJECT_NOT_FOUND",
                "That execution is not in your authorized audit scope; no correction was recorded.")
        if execution.agent_id and str(execution.agent_id) != str(agent_id):
            raise AuditAccessDenied(422, "CORRECTION_SUBJECT_MISMATCH",
                "The agent id does not match the execution.")
    return execution


def load_visible_audit_row(
    db: Session,
    scope: Dict[str, Any],
    audit_id: str,
) -> AuditLog:
    """Load one audit row inside the scope, or refuse without revealing it."""
    if not isinstance(audit_id, str) or not AUDIT_ROW_ID_RE.match(audit_id):
        raise AuditAccessDenied(
            404, "AUDIT_EVENT_NOT_FOUND",
            "Audit event not found in your authorized scope.")
    row = (
        db.query(AuditLog)
        .filter(AuditLog.id == audit_id)
        .filter(audit_row_condition(scope))
        .first()
    )
    if row is None:
        raise AuditAccessDenied(
            404, "AUDIT_EVENT_NOT_FOUND",
            "Audit event not found in your authorized scope.")
    return row


def correction_href(channel: str, target_id: Optional[str]) -> Optional[str]:
    """Safe, relative deep link for a supported correction channel.

    Only hard-coded path shapes are produced from a channel allowlist plus an
    id that matched ``CORRECTION_TARGET_ID_RE``. No stored value can become an
    arbitrary URL.
    """
    if channel not in CORRECTION_CHANNELS:
        return None
    if target_id is not None and not CORRECTION_TARGET_ID_RE.match(str(target_id)):
        return None
    from urllib.parse import quote

    if channel == "activity":
        return f"/goal-runs/{quote(str(target_id), safe='')}" if target_id else "/goal-runs"
    if channel == "learning":
        return f"/learning?thread={quote(str(target_id), safe='')}" if target_id else "/learning"
    if channel == "assignment":
        return f"/assignments?agent={quote(str(target_id), safe='')}" if target_id else "/assignments"
    if channel == "autodev":
        return "/agents"
    return None


def recorded_correction_targets(source: Any) -> List[Dict[str, Any]]:
    """Validated repair-channel targets already present in recorded metadata.

    No inference, no domain regex: a target exists only when the run itself
    recorded one of these allowlisted identifiers. Anything URL-shaped or
    containing a path separator is rejected, so a stored value can never be
    replayed as an arbitrary link. Both the audit read endpoints and the
    correction-subject validator use this ONE derivation so a caller cannot
    have a caller-asserted target relabelled as a recorded subject target.
    """
    if not isinstance(source, dict):
        return []
    candidates = (
        ("goal_run_id", "activity"),
        ("learning_thread_id", "learning"),
        ("assignment_agent_id", "assignment"),
        ("autodev_candidate_id", "autodev"),
    )
    targets: List[Dict[str, Any]] = []
    seen = set()
    for key, channel in candidates:
        value = source.get(key)
        if not isinstance(value, str) or not CORRECTION_TARGET_ID_RE.match(value):
            continue
        key_id = (channel, value)
        if key_id in seen:
            continue
        seen.add(key_id)
        targets.append({
            "channel": channel,
            "label": CORRECTION_CHANNELS.get(channel, channel),
            "target_id": value,
            "href": correction_href(channel, value),
        })
    return targets


def read_scope_payload(scope: Dict[str, Any]) -> Dict[str, Any]:
    """Client-facing description of what this read includes."""
    return {
        "kind": scope["kind"],
        "workspace_id": scope["workspace_id"],
        "supervisor": scope["supervisor"],
        "note": (
            "Workspace supervisor scope: every user's audited rows in the "
            "current workspace."
            if scope["supervisor"]
            else "Own scope: only audited rows recorded for your user."
        ),
    }
