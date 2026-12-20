import json
from datetime import datetime, timezone
from sqlalchemy import select
from core.database import get_async_db_session
from core.execution_state_manager import frozen_execution_identity
from core.models import HITLAction, User, WorkflowExecution
from core.security.rbac import UserRole, user_meets_role

_PARAMS = frozenset(("review_execution_id", "workflow_id", "definition_digest", "step_id", "reason_code", "wait_generation"))
_SCOPE = frozenset(("tenant_id", "workspace_id", "user_id"))
_REVIEW = _PARAMS | {"review_id", "observed_version"}
_DECISION = frozenset(("review_id", "step_id", "definition_digest", "decision", "pending_intent", "reviewer_id", "reviewed_at"))

def _txt(v): return isinstance(v, str) and bool(v.strip())
def _int(v): return isinstance(v, int) and not isinstance(v, bool)
def _has(obj, **expected): return all(getattr(obj, k, None) == v for k, v in expected.items())

def _obj(raw):
    if isinstance(raw, str):
        try: raw = json.loads(raw)
        except (TypeError, ValueError): return None
    return raw if isinstance(raw, dict) else None

def _scope(execution):
    scope = frozen_execution_identity(_obj(execution.input_data))
    if set(scope) != _SCOPE or not all(_txt(value) for value in scope.values()):
        return None
    return scope


def _claim(ctx, expected):
    if "_atom_qualification_recheck_claim" not in ctx:
        return False
    raw = ctx["_atom_qualification_recheck_claim"]
    if not isinstance(raw, dict):
        return None
    keys = ("review_id", "step_id", "definition_digest", "wait_generation")
    return True if all(raw.get(key) == expected[key] for key in keys) else None


def _time_ok(value, recorded):
    if recorded is None: return False
    if value == recorded: return True
    try:
        a = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
        b = recorded if isinstance(recorded, datetime) else datetime.fromisoformat(recorded.replace("Z", "+00:00"))
        if a.tzinfo: a = a.astimezone(timezone.utc).replace(tzinfo=None)
        if b.tzinfo: b = b.astimezone(timezone.utc).replace(tzinfo=None)
        return a == b
    except (TypeError, ValueError, AttributeError):
        return False

async def read_approved_recheck(approval_id, reviewer_id):
    if not _txt(approval_id) or not _txt(reviewer_id): return None
    async with get_async_db_session() as db:
        action = await db.scalar(select(HITLAction).where(
            HITLAction.id == approval_id, HITLAction.status == "approved",
            HITLAction.action_type == "workflow_qualification_review", HITLAction.platform == "atom",
            HITLAction.required_role == "team_lead", HITLAction.reviewed_by == reviewer_id))
        if action is None or not _has(action, id=approval_id, status="approved", action_type="workflow_qualification_review", platform="atom", required_role="team_lead", reviewed_by=reviewer_id): return None
        params = getattr(action, "params", None)
        if not isinstance(params, dict) or set(params) != _PARAMS: return None
        if any(not _txt(params[k]) for k in _PARAMS - {"wait_generation"}) or not _int(params["wait_generation"]): return None
        execution_id = params["review_execution_id"]
        execution = await db.scalar(select(WorkflowExecution).where(
            WorkflowExecution.execution_id == execution_id, WorkflowExecution.status == "PAUSED",
            WorkflowExecution.completed_at.is_(None)))
        if execution is None or not _has(execution, execution_id=execution_id, status="PAUSED", completed_at=None): return None
        version = getattr(execution, "version", None)
        if not _int(version): return None
        scope = _scope(execution)
        if scope is None: return None
        if not _has(execution, tenant_id=scope["tenant_id"], user_id=scope["user_id"], workflow_id=params["workflow_id"]): return None
        if getattr(execution, "workspace_id", scope["workspace_id"]) != scope["workspace_id"]: return None
        expected_action = {"tenant_id": scope["tenant_id"], "workspace_id": scope["workspace_id"], "user_id": scope["user_id"], "workflow_id": params["workflow_id"]}
        if any(hasattr(action, k) and getattr(action, k) != v for k, v in expected_action.items()): return None
        if any(getattr(action, k, None) not in (None, execution_id) for k in ("execution_id", "workflow_execution_id")): return None
        reviewer = await db.scalar(select(User).where(User.id == reviewer_id))
        if reviewer is None or not _has(reviewer, id=reviewer_id, status="active", tenant_id=scope["tenant_id"], workspace_id=scope["workspace_id"]) or not reviewer.is_active or not user_meets_role(reviewer, UserRole.TEAM_LEAD): return None
        ctx = _obj(getattr(execution, "context", None))
        if ctx is None: return None
        if ctx.get("_atom_definition_binding") != {"execution_id": execution_id, "workflow_id": params["workflow_id"], "definition_digest": params["definition_digest"]}: return None
        review = ctx.get("_atom_qualification_review")
        if not isinstance(review, dict) or set(review) != _REVIEW or any(review.get(k) != params[k] for k in _PARAMS): return None
        observed = review.get("observed_version")
        if review.get("review_id") != action.id or not _int(observed) or version < observed + 2: return None
        decision = ctx.get("_atom_qualification_decision")
        if not isinstance(decision, dict) or set(decision) != _DECISION: return None
        if (decision.get("review_id") != action.id or decision.get("step_id") != params["step_id"] or decision.get("definition_digest") != params["definition_digest"] or decision.get("decision") != "recheck" or decision.get("pending_intent") != "recheck" or decision.get("reviewer_id") != reviewer_id or not _time_ok(decision.get("reviewed_at"), getattr(action, "reviewed_at", None))): return None
        has_claim = _claim(ctx, {"review_id": action.id, "execution_id": execution_id, "workflow_id": params["workflow_id"], "step_id": params["step_id"], "definition_digest": params["definition_digest"], "wait_generation": params["wait_generation"]})
        if has_claim is None: return None
        return {"execution_id": execution_id, "review_id": action.id, "workflow_id": params["workflow_id"], "definition_digest": params["definition_digest"], "step_id": params["step_id"], "status": execution.status, "version": version, "has_claim": has_claim, "scope": dict(scope)}
    return None
