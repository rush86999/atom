import json

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.models import WorkflowExecution

_PROOF_FIELDS = (
    "evidence_id",
    "provider",
    "model",
    "model_build",
    "served_route",
    "policy_revision",
)
_CLAIM_FIELDS = frozenset(_PROOF_FIELDS) | {
    "review_id",
    "step_id",
    "definition_digest",
    "wait_generation",
}
_HISTORY_KEY = "_atom_qualification_history"
_ACTIVE_RECHECK_KEY = "_atom_qualification_active_recheck"


async def activate_recheck(
    db: AsyncSession,
    *,
    execution_id,
    expected_version: int,
    review_id,
    current_definition_digest,
    current_evidence,
) -> bool:
    if execution_id is None or execution_id == "":
        return False
    if type(expected_version) is not int or expected_version < 0:
        return False
    if review_id is None or review_id == "":
        return False
    if not isinstance(current_definition_digest, str) or not current_definition_digest:
        return False
    if not isinstance(current_evidence, dict):
        return False
    if current_evidence.get("allowed") is not True:
        return False
    for field in _PROOF_FIELDS:
        value = current_evidence.get(field)
        if not isinstance(value, str) or not value:
            return False

    row = await db.scalar(
        select(WorkflowExecution).where(WorkflowExecution.execution_id == execution_id)
    )
    if (
        row is None or row.status != "PAUSED" or row.version != expected_version
        or row.completed_at is not None
    ):
        return False

    raw_context = row.context
    raw_steps = row.steps
    if not isinstance(raw_context, str) or not isinstance(raw_steps, str):
        return False
    try:
        context = json.loads(raw_context)
        steps = json.loads(raw_steps)
    except (TypeError, ValueError):
        return False
    if not isinstance(context, dict):
        return False

    if _ACTIVE_RECHECK_KEY in context:
        return False

    binding = context.get("_atom_definition_binding")
    review = context.get("_atom_qualification_review")
    decision = context.get("_atom_qualification_decision")
    claim = context.get("_atom_qualification_recheck_claim")
    if not all(
        isinstance(item, dict)
        for item in (binding, review, decision, claim)
    ):
        return False

    if binding.get("execution_id") != execution_id:
        return False
    if binding.get("workflow_id") != row.workflow_id:
        return False
    if binding.get("definition_digest") != current_definition_digest:
        return False

    if review.get("review_id") != review_id:
        return False
    if review.get("review_execution_id") != execution_id:
        return False
    if review.get("workflow_id") != row.workflow_id:
        return False
    if review.get("definition_digest") != current_definition_digest:
        return False
    if (
        type(review.get("observed_version")) is not int
        or not 0 <= review["observed_version"] < expected_version
    ):
        return False
    step_id = review.get("step_id")
    if not isinstance(step_id, str) or not step_id:
        return False
    wait_generation = review.get("wait_generation")
    if type(wait_generation) is not int or wait_generation < 1:
        return False
    if not isinstance(review.get("reason_code"), str) or not review.get("reason_code"):
        return False

    if decision.get("decision") != "recheck":
        return False
    if decision.get("pending_intent") != "recheck":
        return False
    if decision.get("review_id") != review_id:
        return False
    if decision.get("definition_digest") != current_definition_digest:
        return False
    if decision.get("step_id") != step_id:
        return False
    if "reviewer_id" not in decision or decision.get("reviewer_id") in (None, ""):
        return False
    if "reviewed_at" not in decision or decision.get("reviewed_at") in (None, ""):
        return False

    if set(claim) != _CLAIM_FIELDS:
        return False
    for field in _PROOF_FIELDS:
        if claim.get(field) != current_evidence[field]:
            return False
    if claim.get("review_id") != review_id:
        return False
    if claim.get("step_id") != step_id:
        return False
    if claim.get("definition_digest") != current_definition_digest:
        return False
    if (
        type(claim.get("wait_generation")) is not int
        or claim.get("wait_generation") != wait_generation
    ):
        return False

    if not isinstance(steps, dict) or any(not isinstance(step, dict) for step in steps.values()):
        return False
    if any(step.get("status") == "RUNNING" for step in steps.values()):
        return False
    paused_ids = [key for key, step in steps.items() if step.get("status") == "PAUSED"]
    if paused_ids != [step_id]:
        return False
    output = steps[step_id].get("output")
    if isinstance(output, dict) and output.get("effect_uncertain") is True:
        return False
    steps[step_id]["status"] = "PENDING"
    steps[step_id].pop("error", None)

    history = context.get(_HISTORY_KEY)
    if history is None:
        history = []
    elif not isinstance(history, list):
        return False
    history.append(
        {
            "review": review,
            "decision": decision,
            "claim": claim,
        }
    )
    context[_HISTORY_KEY] = history

    active = dict(claim)
    context[_ACTIVE_RECHECK_KEY] = active

    context.pop("_atom_qualification_review", None)
    context.pop("_atom_qualification_decision", None)
    context.pop("_atom_qualification_recheck_claim", None)

    new_context_text = json.dumps(
        context, ensure_ascii=False, separators=(",", ":")
    )
    new_steps_text = json.dumps(
        steps, ensure_ascii=False, separators=(",", ":")
    )

    result = await db.execute(
        update(WorkflowExecution)
        .where(
            WorkflowExecution.execution_id == execution_id,
            WorkflowExecution.workflow_id == row.workflow_id,
            WorkflowExecution.status == "PAUSED",
            WorkflowExecution.version == expected_version,
            WorkflowExecution.context == raw_context,
            WorkflowExecution.steps == raw_steps,
            WorkflowExecution.completed_at.is_(None),
        )
        .values(
            status="RUNNING",
            version=expected_version + 1,
            error=None,
            context=new_context_text,
            steps=new_steps_text,
            updated_at=func.now(),
        )
    )
    return result.rowcount == 1
