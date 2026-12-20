"""Synthetic transaction helper for claiming a qualification recheck."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select, update

from core.execution_state_manager import frozen_execution_identity
from core.models import HITLAction, WorkflowExecution

_PAUSED = "PAUSED"
_ACTION_TYPE = "workflow_qualification_review"

_CLAIM_KEY = "_atom_qualification_recheck_claim"
_BINDING_KEY = "_atom_definition_binding"
_REVIEW_KEY = "_atom_qualification_review"
_DECISION_KEY = "_atom_qualification_decision"

_BINDING_FIELDS = frozenset({"execution_id", "workflow_id", "definition_digest"})
_REVIEW_FIELDS = frozenset(
    {
        "review_execution_id",
        "workflow_id",
        "step_id",
        "reason_code",
        "wait_generation",
        "definition_digest",
        "review_id",
        "observed_version",
    }
)
_DECISION_FIELDS = frozenset(
    {
        "decision",
        "pending_intent",
        "reviewer_id",
        "review_id",
        "reviewed_at",
        "definition_digest",
        "step_id",
    }
)
_RECEIPT_FIELDS = (
    "review_execution_id",
    "workflow_id",
    "step_id",
    "reason_code",
    "wait_generation",
    "definition_digest",
)
_PROOF_FIELDS = (
    "evidence_id",
    "provider",
    "model",
    "model_build",
    "served_route",
    "policy_revision",
)
_IDENTITY_FIELDS = ("user_id", "tenant_id", "workspace_id")


class RecheckClaimRejected(ValueError):
    """Raised when a recheck claim cannot be verified safely."""


def _result(status: str) -> dict[str, str]:
    return {"status": status}


def _decode_json_object(raw: Any, label: str) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        value = dict(raw)
    elif isinstance(raw, (str, bytes, bytearray)):
        try:
            value = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise RecheckClaimRejected(f"{label} is not valid JSON") from exc
    else:
        raise RecheckClaimRejected(f"{label} must be a JSON object string")

    if not isinstance(value, dict):
        raise RecheckClaimRejected(f"{label} must decode to a JSON object")
    return value


def _require_exact_mapping(
    value: Any, label: str, fields: frozenset[str]
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RecheckClaimRejected(f"{label} must be an object")

    result = dict(value)
    if set(result) != fields:
        raise RecheckClaimRejected(f"{label} has invalid fields")
    return result


def _is_nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _require_nonempty_string(value: Any, label: str) -> str:
    if not _is_nonempty_string(value):
        raise RecheckClaimRejected(f"{label} must be a non-empty string")
    return value


def _require_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RecheckClaimRejected(f"{label} must be an integer")
    return value


def _require_generation(value: Any, label: str) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise RecheckClaimRejected(f"{label} must be an integer or string")
    if isinstance(value, str) and not value.strip():
        raise RecheckClaimRejected(f"{label} must not be empty")
    return value


async def _load_execution(db: Any, execution_id: str) -> Any | None:
    statement = (
        select(WorkflowExecution)
        .where(WorkflowExecution.execution_id == execution_id)
        .execution_options(populate_existing=True)
    )
    return (await db.execute(statement)).scalar_one_or_none()


def _frozen_identity(execution: Any) -> dict[str, str]:
    decoded_input = _decode_json_object(execution.input_data, "execution.input_data")

    try:
        raw_identity = frozen_execution_identity(decoded_input)
    except RecheckClaimRejected:
        raise
    except Exception as exc:
        raise RecheckClaimRejected(
            "could not resolve frozen execution identity"
        ) from exc

    if not isinstance(raw_identity, Mapping):
        raise RecheckClaimRejected("frozen execution identity must be an object")

    identity: dict[str, str] = {}
    for field in _IDENTITY_FIELDS:
        identity[field] = _require_nonempty_string(
            raw_identity.get(field), f"frozen identity.{field}"
        )
    return identity


def _validate_execution_identity(
    execution: Any, identity: Mapping[str, str]
) -> None:
    if execution.user_id != identity["user_id"]:
        raise RecheckClaimRejected(
            "WorkflowExecution owner does not match frozen execution identity"
        )
    if execution.tenant_id != identity["tenant_id"]:
        raise RecheckClaimRejected(
            "WorkflowExecution tenant does not match frozen execution identity"
        )

    if execution.owner_id is not None and execution.owner_id != identity["user_id"]:
        raise RecheckClaimRejected(
            "WorkflowExecution owner does not match frozen execution identity"
        )
    if (
        hasattr(execution, "workspace_id")
        and execution.workspace_id != identity["workspace_id"]
    ):
        raise RecheckClaimRejected(
            "WorkflowExecution workspace does not match frozen execution identity"
        )


def _action_scope_matches(action: Any, identity: Mapping[str, str]) -> bool:
    for field in ("owner_id", "user_id"):
        if hasattr(action, field) and getattr(action, field) != identity["user_id"]:
            return False

    if (
        hasattr(action, "tenant_id")
        and action.tenant_id != identity["tenant_id"]
    ):
        return False

    if (
        hasattr(action, "workspace_id")
        and action.workspace_id != identity["workspace_id"]
    ):
        return False

    return True


def _existing_claim_result(claim: Any, review_id: str) -> dict[str, str]:
    if not isinstance(claim, Mapping):
        raise RecheckClaimRejected(
            "existing recheck claim marker must be an object"
        )

    claimed_review_id = claim.get("review_id")
    if not _is_nonempty_string(claimed_review_id):
        raise RecheckClaimRejected(
            "existing recheck claim marker is missing review_id"
        )

    if claimed_review_id == review_id:
        return _result("already_claimed")
    return _result("stale")


def _paused_step_ids(steps: Mapping[str, Any]) -> set[str]:
    paused: set[str] = set()
    for step_id, state in steps.items():
        if not isinstance(state, Mapping):
            raise RecheckClaimRejected(f"steps[{step_id!r}] must be an object")
        status = state.get("status")
        if isinstance(status, str) and status.upper() == _PAUSED:
            paused.add(step_id)
    return paused


def _receipt_matches(action: Any, expected_receipt: Mapping[str, Any]) -> bool:
    try:
        params = _decode_json_object(
            getattr(action, "params", None), "HITLAction.params"
        )
    except RecheckClaimRejected:
        return False

    if set(params) != set(_RECEIPT_FIELDS):
        return False

    return all(params[field] == expected_receipt[field] for field in _RECEIPT_FIELDS)


async def _has_valid_review_action(
    db: Any,
    *,
    review_id: str,
    expected_receipt: Mapping[str, Any],
    reviewer_id: str,
    identity: Mapping[str, str],
) -> bool:
    action = await db.scalar(select(HITLAction).where(HITLAction.id == review_id))
    return (
        action is not None
        and _receipt_matches(action, expected_receipt)
        and _action_scope_matches(action, identity)
        and action.action_type == _ACTION_TYPE
        and action.status == "approved"
        and action.platform == "atom"
        and action.required_role == "team_lead"
        and action.reviewed_by == reviewer_id
    )


def _pending_or_valid_proof(evidence: Any) -> dict[str, str] | None:
    if not isinstance(evidence, Mapping) or evidence.get("allowed") is not True:
        return None
    proof = {field: evidence.get(field) for field in _PROOF_FIELDS}
    if not all(_is_nonempty_string(value) for value in proof.values()):
        return None
    if proof["served_route"] != f"{proof['provider']}/{proof['model']}":
        return None

    return proof


async def _after_failed_cas(db: Any, execution_id: str, review_id: str) -> dict[str, str]:
    execution = await _load_execution(db, execution_id)
    if execution is None:
        return _result("stale")

    try:
        context = _decode_json_object(execution.context, "execution.context")
    except RecheckClaimRejected:
        return _result("stale")

    claim = context.get(_CLAIM_KEY)
    if isinstance(claim, Mapping) and claim.get("review_id") == review_id:
        return _result("already_claimed")
    return _result("stale")


async def _claim_workflow_recheck(
    db: Any,
    *,
    execution_id: str,
    review_id: str,
    expected_version: int,
    current_definition_digest: str,
    current_evidence: Any,
) -> dict[str, str]:
    execution_id = _require_nonempty_string(execution_id, "execution_id")
    review_id = _require_nonempty_string(review_id, "review_id")
    expected_version = _require_int(expected_version, "expected_version")
    current_definition_digest = _require_nonempty_string(
        current_definition_digest, "current_definition_digest"
    )

    execution = await _load_execution(db, execution_id)
    if execution is None:
        return _result("stale")

    identity = _frozen_identity(execution)
    _validate_execution_identity(execution, identity)

    context = _decode_json_object(execution.context, "execution.context")

    existing_claim = context.get(_CLAIM_KEY)
    if existing_claim is not None:
        return _existing_claim_result(existing_claim, review_id)

    if execution.status != _PAUSED or execution.completed_at is not None:
        return _result("stale")

    if _require_int(execution.version, "execution.version") != expected_version:
        return _result("stale")

    binding = _require_exact_mapping(
        context.get(_BINDING_KEY),
        f"context.{_BINDING_KEY}",
        _BINDING_FIELDS,
    )
    binding_execution_id = _require_nonempty_string(
        binding["execution_id"], "definition binding.execution_id"
    )
    binding_workflow_id = _require_nonempty_string(
        binding["workflow_id"], "definition binding.workflow_id"
    )
    binding_digest = _require_nonempty_string(
        binding["definition_digest"], "definition binding.definition_digest"
    )

    if binding_execution_id != execution.execution_id:
        raise RecheckClaimRejected(
            "definition binding execution does not match execution"
        )
    if binding_workflow_id != execution.workflow_id:
        raise RecheckClaimRejected(
            "definition binding workflow does not match execution"
        )
    if binding_digest != current_definition_digest:
        return _result("stale")

    review = _require_exact_mapping(
        context.get(_REVIEW_KEY),
        f"context.{_REVIEW_KEY}",
        _REVIEW_FIELDS,
    )
    review_execution_id = _require_nonempty_string(
        review["review_execution_id"], "review.review_execution_id"
    )
    review_workflow_id = _require_nonempty_string(
        review["workflow_id"], "review.workflow_id"
    )
    step_id = _require_nonempty_string(review["step_id"], "review.step_id")
    reason_code = _require_nonempty_string(
        review["reason_code"], "review.reason_code"
    )
    wait_generation = _require_generation(
        review["wait_generation"], "review.wait_generation"
    )
    review_digest = _require_nonempty_string(
        review["definition_digest"], "review.definition_digest"
    )
    stored_review_id = _require_nonempty_string(
        review["review_id"], "review.review_id"
    )
    _require_int(review["observed_version"], "review.observed_version")

    if review_execution_id != execution.execution_id:
        raise RecheckClaimRejected(
            "qualification review execution does not match execution"
        )
    if review_workflow_id != execution.workflow_id:
        raise RecheckClaimRejected(
            "qualification review workflow does not match execution"
        )
    if stored_review_id != review_id:
        return _result("stale")
    if review_digest != binding_digest or review_digest != current_definition_digest:
        return _result("stale")

    decision = _require_exact_mapping(
        context.get(_DECISION_KEY),
        f"context.{_DECISION_KEY}",
        _DECISION_FIELDS,
    )
    decision_value = _require_nonempty_string(
        decision["decision"], "decision.decision"
    )
    pending_intent = _require_nonempty_string(
        decision["pending_intent"], "decision.pending_intent"
    )
    reviewer_id = _require_nonempty_string(
        decision["reviewer_id"], "decision.reviewer_id"
    )
    decision_review_id = _require_nonempty_string(
        decision["review_id"], "decision.review_id"
    )
    _require_nonempty_string(decision["reviewed_at"], "decision.reviewed_at")
    decision_digest = _require_nonempty_string(
        decision["definition_digest"], "decision.definition_digest"
    )
    decision_step_id = _require_nonempty_string(
        decision["step_id"], "decision.step_id"
    )

    if decision_value != "recheck" or pending_intent != "recheck":
        return _result("stale")
    if decision_review_id != stored_review_id or decision_review_id != review_id:
        return _result("stale")
    if (
        decision_digest != current_definition_digest
        or decision_digest != binding_digest
        or decision_digest != review_digest
    ):
        return _result("stale")
    if decision_step_id != step_id:
        return _result("stale")

    steps = _decode_json_object(execution.steps, "execution.steps")
    if _paused_step_ids(steps) != {step_id}:
        return _result("stale")

    expected_receipt = {
        "review_execution_id": review_execution_id,
        "workflow_id": review_workflow_id,
        "step_id": step_id,
        "reason_code": reason_code,
        "wait_generation": wait_generation,
        "definition_digest": review_digest,
    }

    if not await _has_valid_review_action(
        db,
        review_id=review_id,
        expected_receipt=expected_receipt,
        reviewer_id=reviewer_id,
        identity=identity,
    ):
        return _result("stale")

    proof = _pending_or_valid_proof(current_evidence)
    if proof is None:
        return _result("pending_evidence")

    claim_marker = {
        "review_id": review_id,
        "step_id": step_id,
        "wait_generation": wait_generation,
        "definition_digest": current_definition_digest,
        **proof,
    }

    claimed_context = dict(context)
    claimed_context[_CLAIM_KEY] = claim_marker
    claimed_context_json = json.dumps(
        claimed_context, sort_keys=True, separators=(",", ":")
    )

    previous_context = execution.context
    result = await db.execute(
        update(WorkflowExecution)
        .where(
            WorkflowExecution.execution_id == execution.execution_id,
            WorkflowExecution.status == _PAUSED,
            WorkflowExecution.version == expected_version,
            WorkflowExecution.context == previous_context,
        )
        .values(
            context=claimed_context_json,
            version=WorkflowExecution.version + 1,
        )
    )

    if result.rowcount == 1:
        return _result("claimed")

    return await _after_failed_cas(db, execution_id, review_id)


async def claim_workflow_recheck(db: Any, **kwargs: Any) -> dict[str, str]:
    try:
        return await _claim_workflow_recheck(db, **kwargs)
    except RecheckClaimRejected:
        return _result("stale")
