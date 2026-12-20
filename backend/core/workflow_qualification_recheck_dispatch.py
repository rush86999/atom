import json
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.models import WorkflowExecution

_RUNNING = "RUNNING"

_PROOF_FIELDS = (
    "evidence_id",
    "provider",
    "model",
    "model_build",
    "served_route",
    "policy_revision",
)

_SELECTED_PROOF_KEYS = frozenset(_PROOF_FIELDS) | {"allowed"}

_BINDING_KEYS = frozenset({
    "execution_id",
    "workflow_id",
    "definition_digest",
})

# Exact marker keys stored at:
# execution.context["_atom_qualification_active_recheck"]
#
# Required:
#   review_id, step_id, wait_generation, definition_digest,
#   evidence_id, provider, model, model_build, served_route,
#   policy_revision
# Optional:
#   dispatched (bool; True means already claimed)
_MARKER_REQUIRED_KEYS = frozenset({
    "review_id",
    "step_id",
    "wait_generation",
    "definition_digest",
    "evidence_id",
    "provider",
    "model",
    "model_build",
    "served_route",
    "policy_revision",
})
_MARKER_OPTIONAL_KEYS = frozenset({"dispatched"})
_MARKER_ALLOWED_KEYS = _MARKER_REQUIRED_KEYS | _MARKER_OPTIONAL_KEYS


def _active_step(steps: Any, step_id: Any) -> dict[str, Any] | None:
    if isinstance(steps, dict):
        step = steps.get(step_id)
        return step if isinstance(step, dict) else None

    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict) and step.get("step_id") == step_id:
                return step

    return None


async def claim_recheck_dispatch(
    db: AsyncSession,
    *,
    execution_id,
    expected_version: int,
    step_id,
    definition_digest,
    selected_proof,
) -> bool:
    """Claim the active recheck marker once before the sole model call.

    Returns True only to the caller whose CAS update wins. The caller commits
    before model dispatch. This helper never commits and never calls a model.
    """
    if not isinstance(selected_proof, dict):
        return False
    if set(selected_proof) != _SELECTED_PROOF_KEYS:
        return False
    if selected_proof.get("allowed") is not True:
        return False
    if any(
        not isinstance(selected_proof[field], str) or not selected_proof[field].strip()
        for field in _PROOF_FIELDS
    ):
        return False

    proof_provider = selected_proof["provider"]
    proof_model = selected_proof["model"]
    if selected_proof["served_route"] != f"{proof_provider}/{proof_model}":
        return False

    result = await db.execute(
        select(
            WorkflowExecution.execution_id,
            WorkflowExecution.workflow_id,
            WorkflowExecution.status,
            WorkflowExecution.version,
            WorkflowExecution.context,
            WorkflowExecution.steps,
            WorkflowExecution.completed_at,
        ).where(WorkflowExecution.execution_id == execution_id)
    )
    execution = result.first()
    if execution is None:
        return False

    if execution.status != _RUNNING:
        return False
    if execution.version != expected_version:
        return False
    if execution.completed_at is not None:
        return False

    original_context_text = execution.context
    original_steps_text = execution.steps
    if not isinstance(original_context_text, str):
        return False
    if not isinstance(original_steps_text, str):
        return False

    try:
        context = json.loads(original_context_text)
        steps = json.loads(original_steps_text)
    except (TypeError, ValueError):
        return False

    if not isinstance(context, dict):
        return False

    binding = context.get("_atom_definition_binding")
    if not isinstance(binding, dict):
        return False
    if set(binding) != _BINDING_KEYS:
        return False
    if binding["execution_id"] != execution.execution_id:
        return False
    if binding["workflow_id"] != execution.workflow_id:
        return False
    if binding["definition_digest"] != definition_digest:
        return False

    step = _active_step(steps, step_id)
    if step is None or step.get("status") != _RUNNING:
        return False

    marker = context.get("_atom_qualification_active_recheck")
    if not isinstance(marker, dict):
        return False

    marker_keys = set(marker)
    if not (_MARKER_REQUIRED_KEYS <= marker_keys <= _MARKER_ALLOWED_KEYS):
        return False
    if not isinstance(marker["review_id"], str) or not marker["review_id"].strip():
        return False
    if type(marker["wait_generation"]) is not int or marker["wait_generation"] < 1:
        return False
    if "dispatched" in marker and not isinstance(marker["dispatched"], bool):
        return False
    if marker.get("dispatched") is True:
        return False
    if marker.get("step_id") != step_id:
        return False
    if marker.get("definition_digest") != definition_digest:
        return False

    for field in _PROOF_FIELDS:
        if marker.get(field) != selected_proof[field]:
            return False

    marker["dispatched"] = True
    new_context_text = json.dumps(
        context,
        ensure_ascii=False,
        separators=(",", ":"),
    )

    update_result = await db.execute(
        update(WorkflowExecution)
        .where(
            WorkflowExecution.execution_id == execution_id,
            WorkflowExecution.status == _RUNNING,
            WorkflowExecution.version == expected_version,
            WorkflowExecution.context == original_context_text,
            WorkflowExecution.steps == original_steps_text,
            WorkflowExecution.completed_at.is_(None),
        )
        .values(
            context=new_context_text,
            version=WorkflowExecution.version + 1,
        )
        .execution_options(synchronize_session=False)
    )
    return update_result.rowcount == 1
