import json
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from core.models import WorkflowExecution

_MARKER = "_atom_qualification_active_recheck"
_BINDING = "_atom_definition_binding"
_RUNNING = "RUNNING"
_COMPLETED = "COMPLETED"
_PROOF_FIELDS = (
    "evidence_id", "provider", "model", "model_build", "served_route", "policy_revision",
)
_CLAIM_FIELDS = frozenset(_PROOF_FIELDS) | {
    "review_id", "step_id", "definition_digest", "wait_generation",
}

def _decode_text(raw):
    if not isinstance(raw, str):
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _encode_text(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _exact(obj, keys):
    return isinstance(obj, dict) and set(obj) == set(keys)


def _nonempty_str(value):
    return isinstance(value, str) and bool(value)


def _valid_output(output, marker):
    if not _exact(output, (
        "status", "service", "action", "result", "timestamp", "execution_method",
    )):
        return False
    if (
        output["status"] != "success"
        or output["service"] != "ai"
        or output["action"] != "classify_text"
        or output["execution_method"] != "service_registry"
        or not _nonempty_str(output["timestamp"])
    ):
        return False
    output = output["result"]
    if not _exact(output, (
        "action", "status", "result", "provider", "model",
        "response_model_build", "response_model_identity",
    )):
        return False
    if output["action"] != "classify_text" or output["status"] != "success":
        return False
    result = output["result"]
    if not _exact(result, ("category", "matched")):
        return False
    category = result["category"]
    return (
        (category is None or _nonempty_str(category))
        and result["matched"] is (category is not None)
        and output["response_model_identity"] == "verified"
        and output["provider"] == marker["provider"]
        and output["model"] == marker["model"]
        and output["response_model_build"] == marker["model_build"]
    )


async def complete_recheck_step(
    db: AsyncSession,
    *,
    execution_id,
    expected_version,
    step_id,
    output,
    now,
):
    if not _nonempty_str(execution_id) or not _nonempty_str(step_id):
        return False
    if not isinstance(expected_version, int) or isinstance(expected_version, bool):
        return False

    row = (
        await db.execute(
            select(WorkflowExecution).where(
                WorkflowExecution.execution_id == execution_id
            )
        )
    ).scalar_one_or_none()
    if row is None or row.status != _RUNNING or row.completed_at is not None:
        return False

    raw_context, raw_steps, raw_outputs = row.context, row.steps, row.outputs
    context = _decode_text(raw_context)
    steps = _decode_text(raw_steps)
    outputs = _decode_text(raw_outputs)
    if not isinstance(context, dict) or not isinstance(steps, dict) or not isinstance(outputs, dict):
        return False
    if _MARKER not in context or _BINDING not in context:
        return False

    marker = context[_MARKER]
    binding = context[_BINDING]
    if not _exact(marker, _CLAIM_FIELDS | {"dispatched"}):
        return False
    if marker["dispatched"] is not True or marker["step_id"] != step_id:
        return False
    if binding != {
        "execution_id": execution_id,
        "workflow_id": row.workflow_id,
        "definition_digest": marker["definition_digest"],
    }:
        return False
    if not all(_nonempty_str(marker[key]) for key in _PROOF_FIELDS):
        return False
    if marker["served_route"] != f"{marker['provider']}/{marker['model']}":
        return False
    step = steps.get(step_id)
    if not isinstance(step, dict) or step.get("status") != _RUNNING:
        return False
    history = context.get("_atom_qualification_history")
    if not isinstance(history, list) or not history or not isinstance(history[-1], dict):
        return False
    last = history[-1]
    if set(last) != {"claim", "review", "decision"}:
        return False
    if last["claim"] != {key: marker[key] for key in _CLAIM_FIELDS}:
        return False
    review = last["review"]
    if not isinstance(review, dict) or any(review.get(key) != marker[key] for key in (
        "review_id", "step_id", "definition_digest", "wait_generation",
    )):
        return False
    if not _valid_output(output, marker):
        return False

    completed_at = now.isoformat() if hasattr(now, "isoformat") else now
    if not _nonempty_str(completed_at):
        return False

    step["updated_at"] = completed_at
    step["status"] = _COMPLETED
    step["output"] = output
    outputs[step_id] = output
    last["disposition"] = {"status": _COMPLETED, "completed_at": completed_at}
    del context[_MARKER]

    result = await db.execute(
        update(WorkflowExecution)
        .where(
            WorkflowExecution.execution_id == execution_id,
            WorkflowExecution.version == expected_version,
            WorkflowExecution.context == raw_context,
            WorkflowExecution.steps == raw_steps,
            WorkflowExecution.outputs == raw_outputs,
            WorkflowExecution.status == _RUNNING,
            WorkflowExecution.completed_at.is_(None),
        )
        .values(
            context=_encode_text(context),
            steps=_encode_text(steps),
            outputs=_encode_text(outputs),
            version=expected_version + 1,
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1
