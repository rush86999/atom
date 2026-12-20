import json
from collections.abc import Mapping
from datetime import datetime, timezone

from sqlalchemy import select, update

from core.execution_state_manager import frozen_execution_identity
from core.models import HITLAction, User, WorkflowExecution
from core.security.rbac import UserRole, user_meets_role

_ACTION_TYPE = "workflow_qualification_review"
_PLATFORM = "atom"
_REQUIRED_ROLE = "team_lead"
_REVIEW_KEY = "_atom_qualification_review"
_DECISION_KEY = "_atom_qualification_decision"
_PARAM_KEYS = frozenset({
    "review_execution_id",
    "workflow_id",
    "step_id",
    "reason_code",
    "wait_generation",
    "definition_digest",
})
_RECEIPT_KEYS = _PARAM_KEYS | {"review_id", "observed_version"}


def _same_id(left, right):
    return left is not None and right is not None and (
        left == right or str(left) == str(right)
    )


def _load_object(raw):
    try:
        value = raw if isinstance(raw, dict) else json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _frozen_matches(identity, owner_id, tenant_id, workspace_id):
    if identity is None:
        return False

    if isinstance(identity, Mapping):
        user = identity.get("user_id")
        if user is None:
            user = identity.get("owner_id")
        if user is None:
            user = identity.get("owner")
        tenant = identity.get("tenant_id")
        if tenant is None:
            tenant = identity.get("tenant")
        workspace = identity.get("workspace_id")
        if workspace is None:
            workspace = identity.get("workspace")
        return (
            _same_id(user, owner_id)
            and _same_id(tenant, tenant_id)
            and _same_id(workspace, workspace_id)
        )

    if any(
        hasattr(identity, name)
        for name in ("user_id", "owner_id", "tenant_id", "workspace_id")
    ):
        user = getattr(identity, "user_id", None)
        if user is None:
            user = getattr(identity, "owner_id", None)
        return (
            _same_id(user, owner_id)
            and _same_id(getattr(identity, "tenant_id", None), tenant_id)
            and _same_id(getattr(identity, "workspace_id", None), workspace_id)
        )

    if isinstance(identity, (tuple, list)):
        if any(value is None for value in identity):
            return False
        if len(identity) == 3:
            return sorted(map(str, identity)) == sorted(
                map(str, (owner_id, tenant_id, workspace_id))
            )
        if len(identity) == 2:
            return sorted(map(str, identity)) == sorted(
                map(str, (tenant_id, workspace_id))
            )

    return False


async def record_disposition(
    db, *, review_id: str, reviewer_id: str, decision: str
) -> dict | None:
    if decision not in ("stop", "recheck"):
        return None

    review = (
        await db.execute(
            select(HITLAction).where(HITLAction.id == review_id)
        )
    ).scalar_one_or_none()
    if review is None:
        return None
    if (
        review.action_type != _ACTION_TYPE
        or review.platform != _PLATFORM
        or review.required_role != _REQUIRED_ROLE
    ):
        return None

    reviewer = (
        await db.execute(select(User).where(User.id == reviewer_id))
    ).scalar_one_or_none()
    if reviewer is None:
        return None
    if (
        not reviewer.is_active
        or not isinstance(reviewer.status, str)
        or reviewer.status.lower() != "active"
    ):
        return None
    if not _same_id(reviewer.tenant_id, review.tenant_id) or not _same_id(
        reviewer.workspace_id, review.workspace_id
    ):
        return None
    try:
        if not user_meets_role(reviewer, UserRole.TEAM_LEAD):
            return None
    except (AttributeError, TypeError, ValueError):
        return None

    params = review.params
    if not isinstance(params, dict) or set(params) != _PARAM_KEYS:
        return None

    run = (
        await db.execute(
            select(WorkflowExecution).where(
                WorkflowExecution.execution_id == params["review_execution_id"]
            )
        )
    ).scalar_one_or_none()
    if run is None:
        return None
    if not _same_id(params["workflow_id"], run.workflow_id):
        return None
    if not _same_id(run.user_id, review.user_id):
        return None
    if not _same_id(run.tenant_id, review.tenant_id):
        return None

    input_data = _load_object(run.input_data)
    if input_data is None:
        return None
    try:
        identity = frozen_execution_identity(input_data)
    except Exception:
        return None
    if not _frozen_matches(
        identity,
        review.user_id,
        review.tenant_id,
        review.workspace_id,
    ):
        return None

    context = _load_object(run.context)
    if context is None:
        return None

    if context.get("_atom_definition_binding") != {
        "execution_id": run.execution_id,
        "workflow_id": run.workflow_id,
        "definition_digest": params["definition_digest"],
    }:
        return None

    receipt = context.get(_REVIEW_KEY)
    if not isinstance(receipt, dict) or set(receipt) != _RECEIPT_KEYS:
        return None
    for key in _PARAM_KEYS:
        if receipt.get(key) != params[key]:
            return None
    if not _same_id(receipt.get("review_id"), review_id):
        return None

    observed_version = receipt.get("observed_version")
    if isinstance(observed_version, bool) or not isinstance(
        observed_version, int
    ):
        return None

    if _DECISION_KEY in context:
        prior = context.get(_DECISION_KEY)
        if not isinstance(prior, dict):
            return None
        if prior.get("decision") != decision:
            return None
        if not (
            _same_id(prior.get("review_id"), review_id)
            or _same_id(prior.get("review_id"), review.id)
        ):
            return None
        if not (
            _same_id(prior.get("reviewer_id"), reviewer_id)
            or _same_id(prior.get("reviewer_id"), reviewer.id)
        ):
            return None
        return dict(prior)

    if review.status != "pending":
        return None
    if (
        run.status != "PAUSED"
        or type(run.version) is not int
        or run.version < observed_version + 1
    ):
        return None
    if run.completed_at is not None:
        return None

    now = datetime.now(timezone.utc)

    record = {
        "decision": decision,
        "reviewer_id": reviewer_id,
        "review_id": review_id,
        "reviewed_at": now.isoformat(),
        "definition_digest": params["definition_digest"],
        "step_id": params["step_id"],
    }

    if decision == "stop":
        record["status"] = "CANCELLED"
        run_status = "CANCELLED"
        completed_at = now
        hitl_status = "rejected"
    else:
        record["pending_intent"] = "recheck"
        run_status = "PAUSED"
        completed_at = None
        hitl_status = "approved"

    new_context = dict(context)
    new_context[_DECISION_KEY] = record
    if isinstance(run.context, (str, bytes, bytearray)):
        context_value = json.dumps(new_context, ensure_ascii=False)
    else:
        context_value = new_context

    run_result = await db.execute(
        update(WorkflowExecution)
        .where(
            WorkflowExecution.execution_id == run.execution_id,
            WorkflowExecution.version == run.version,
            WorkflowExecution.status == "PAUSED",
        )
        .values(
            status=run_status,
            version=WorkflowExecution.version + 1,
            context=context_value,
            updated_at=now,
            completed_at=completed_at,
        )
    )
    if run_result.rowcount == 0:
        return None
    if run_result.rowcount != 1:
        raise RuntimeError("qualification review run update was not singular")

    hitl_result = await db.execute(
        update(HITLAction)
        .where(
            HITLAction.id == review_id,
            HITLAction.status == "pending",
        )
        .values(
            status=hitl_status,
            reviewed_by=reviewer_id,
            reviewed_at=now,
        )
    )
    if hitl_result.rowcount != 1:
        raise RuntimeError("qualification review HITL action was not pending")

    return record
