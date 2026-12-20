import json
import uuid
from collections.abc import Mapping
from datetime import datetime, timezone
from sqlalchemy import select, update
from core.execution_state_manager import frozen_execution_identity
from core.models import HITLAction, WorkflowExecution
from core.workflow_qualification_recheck_generation import next_qualification_pause_context

_REASONS = ("evidence_missing", "evidence_expired", "model_revoked",
            "model_build_mismatch", "route_mismatch")
_NS = uuid.uuid5(uuid.NAMESPACE_URL, "atom:workflow-qualification-review")
_REVIEW = "workflow_qualification_review"

def _nonempty(value): return isinstance(value, str) and bool(value.strip())

def _scope(identity):
    keys = ("tenant_id", "workspace_id", "user_id")
    if isinstance(identity, Mapping): return tuple(identity.get(k) for k in keys)
    if all(hasattr(identity, k) for k in keys): return tuple(getattr(identity, k) for k in keys)
    return tuple(identity) if isinstance(identity, (tuple, list)) and len(identity) == 3 else (None,) * 3

async def create_pause(db, *, execution_id: str, expected_version: int, step_id: str, definition_digest: str, generation: int, reason: str) -> str | None:
    if (not all(_nonempty(v) for v in (execution_id, step_id, definition_digest))
            or reason not in _REASONS or type(expected_version) is not int
            or type(generation) is not int):
        return None
    table = WorkflowExecution.__table__
    row = (await db.execute(select(table).where(
        table.c.execution_id == execution_id))).mappings().first()
    if row is None or row["status"] not in ("RUNNING", "PAUSED"):
        return None
    workflow_id = row["workflow_id"]
    try:
        tenant_id, workspace_id, user_id = _scope(
            frozen_execution_identity(json.loads(row["input_data"])))
        context = {} if row["context"] is None else json.loads(row["context"])
    except Exception:
        return None
    if (not all(_nonempty(v) for v in (tenant_id, workspace_id, user_id, workflow_id))
            or row["tenant_id"] != tenant_id or row["user_id"] != user_id
            or not isinstance(context, dict)):
        return None
    if context.get("_atom_definition_binding") != {
            "execution_id": execution_id, "workflow_id": workflow_id,
            "definition_digest": definition_digest}:
        return None
    review_id = str(uuid.uuid5(uuid.uuid5(uuid.uuid5(_NS, execution_id), step_id), str(generation)))
    params = {"review_execution_id": execution_id, "workflow_id": workflow_id,
              "step_id": step_id, "reason_code": reason, "wait_generation": generation,
              "definition_digest": definition_digest}
    receipt = {"review_id": review_id, **params, "observed_version": expected_version}
    if row["status"] == "PAUSED":
        hitl = HITLAction.__table__
        pending = (await db.execute(select(hitl).where(
            hitl.c.id == review_id, hitl.c.user_id == user_id,
            hitl.c.workspace_id == workspace_id, hitl.c.tenant_id == tenant_id,
            hitl.c.action_type == _REVIEW, hitl.c.platform == "atom",
            hitl.c.required_role == "team_lead", hitl.c.status == "pending",
            hitl.c.reason == reason))).mappings().first()
        if (context.get("_atom_qualification_review") != receipt
                or pending is None or pending["params"] != params):
            return None
        return review_id
    if row["version"] != expected_version:
        return None
    context = next_qualification_pause_context(
        context, execution_id=execution_id, workflow_id=workflow_id,
        definition_digest=definition_digest, step_id=step_id, generation=generation,
    )
    if context is None:
        return None
    try:
        steps = json.loads(row["steps"]) if row["steps"] else {}
    except (TypeError, ValueError):
        return None
    if not isinstance(steps, dict):
        return None
    prior_step = steps.get(step_id, {})
    if not isinstance(prior_step, dict):
        return None
    steps[step_id] = {**prior_step, "status": "PAUSED", "error": reason}
    context["_atom_qualification_review"] = receipt
    result = await db.execute(update(table).where(
        table.c.execution_id == execution_id, table.c.status == "RUNNING",
        table.c.version == expected_version).values(
            status="PAUSED", version=table.c.version + 1, context=json.dumps(context),
            steps=json.dumps(steps),
            updated_at=datetime.now(timezone.utc), error=reason))
    if result.rowcount != 1:
        return None
    db.add(HITLAction(
        id=review_id, user_id=user_id, workspace_id=workspace_id, tenant_id=tenant_id,
        action_type=_REVIEW, platform="atom", required_role="team_lead",
        status="pending", params=params, reason=reason))
    await db.flush()
    return review_id
