import copy

_IMMUTABLE_KEYS = (
    "execution_id",
    "review_id",
    "workflow_id",
    "definition_digest",
    "step_id",
)
_PROOF_KEYS = (
    "evidence_id",
    "provider",
    "model",
    "model_build",
    "served_route",
    "policy_revision",
)


def _immutable_ids(state):
    if not isinstance(state, dict) or state.get("status") != "PAUSED":
        return None
    try:
        return tuple(state[key] for key in _IMMUTABLE_KEYS)
    except (KeyError, TypeError):
        return None


def _matching_plan(plan, ids):
    if not isinstance(plan, dict) or "workflow" not in plan:
        return None
    if plan.get("definition_digest") != ids[3] or plan.get("step_id") != ids[4]:
        return None
    return plan


def _proof_snapshot(proof):
    if not isinstance(proof, dict) or proof.get("allowed") is not True:
        return None
    for key in _PROOF_KEYS:
        value = proof.get(key)
        if not isinstance(value, str) or not value:
            return None
    if proof["served_route"] != f"{proof['provider']}/{proof['model']}":
        return None
    return {"allowed": True, **{key: proof[key] for key in _PROOF_KEYS}}


async def advance_approved_recheck(
    *,
    approval_id,
    read_approved,
    resolve_plan,
    current_proof,
    claim,
    activate,
    launch,
):
    state = await read_approved(approval_id)
    ids = _immutable_ids(state)
    if ids is None or state["review_id"] != approval_id:
        return {"status": "stale"}

    plan = _matching_plan(await resolve_plan(state), ids)
    if plan is None:
        return {"status": "pending_definition"}
    workflow = copy.deepcopy(plan["workflow"])

    proof = _proof_snapshot(await current_proof(state, plan))
    if proof is None:
        return {"status": "pending_evidence"}

    claim_result = await claim(state, dict(proof))
    status = claim_result.get("status") if isinstance(claim_result, dict) else None
    if status == "pending_evidence":
        return {"status": "pending_evidence"}
    if status not in ("claimed", "already_claimed"):
        return {"status": "stale"}

    state = await read_approved(approval_id)
    ids_after = _immutable_ids(state)
    if ids_after != ids or state.get("has_claim") is not True:
        return {"status": "stale"}

    plan = _matching_plan(await resolve_plan(state), ids)
    if plan is None:
        return {"status": "pending_definition"}
    if copy.deepcopy(plan["workflow"]) != workflow:
        return {"status": "stale"}

    proof_after = _proof_snapshot(await current_proof(state, plan))
    if proof_after is None:
        return {"status": "pending_evidence"}
    if proof_after != proof:
        return {"status": "stale"}

    activated = await activate(state, proof_after)
    if activated is not True:
        return {"status": "stale"}

    try:
        if await launch(ids[0], workflow) is False:
            return {"status": "activation_interrupted"}
    except Exception:
        return {"status": "activation_interrupted"}
    return {"status": "activated"}
