from copy import deepcopy

_BINDING_KEYS = frozenset(("execution_id", "workflow_id", "definition_digest"))
_CLAIM_KEYS = (
    "review_id",
    "step_id",
    "definition_digest",
    "wait_generation",
    "evidence_id",
    "provider",
    "model",
    "model_build",
    "served_route",
    "policy_revision",
)
_CLAIM_KEY_SET = frozenset(_CLAIM_KEYS)
_MARKER_KEY_SET = _CLAIM_KEY_SET | {"dispatched"}
_ENTRY_KEYS = frozenset(("review", "decision", "claim"))
_STATUS_KEY = "recheck_status"
_MISSING = object()


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _same_exact(left, right):
    return type(left) is type(right) and left == right


def _valid_claim_shape(claim):
    if not isinstance(claim, dict) or set(claim) != _CLAIM_KEY_SET:
        return False
    for key in _CLAIM_KEYS:
        if key == "wait_generation":
            if type(claim[key]) is not int or claim[key] < 0:
                return False
        elif not _text(claim[key]):
            return False
    return True


def _valid_claim_for_transition(
    claim, *, step_id, definition_digest, previous_generation
):
    return (
        _valid_claim_shape(claim)
        and claim["step_id"] == step_id
        and claim["definition_digest"] == definition_digest
        and claim["wait_generation"] == previous_generation
    )


def _valid_receipt_and_decision(entry, claim):
    review, decision = entry["review"], entry["decision"]
    if not isinstance(review, dict) or not isinstance(decision, dict):
        return False
    receipt_fields = ("review_id", "step_id", "definition_digest", "wait_generation")
    decision_fields = ("review_id", "step_id", "definition_digest")
    return (
        all(_same_exact(review.get(key), claim[key]) for key in receipt_fields)
        and all(_same_exact(decision.get(key), claim[key]) for key in decision_fields)
        and decision.get("decision") == decision.get("pending_intent") == "recheck"
        and _text(decision.get("reviewer_id"))
        and _text(decision.get("reviewed_at"))
    )


def _valid_history_entry(entry, *, terminal):
    if not isinstance(entry, dict):
        return False

    keys = set(entry)
    if terminal:
        if keys != _ENTRY_KEYS:
            return False
    elif not _ENTRY_KEYS <= keys or not keys <= (_ENTRY_KEYS | {_STATUS_KEY, "disposition"}):
        return False

    if _STATUS_KEY in entry and type(entry[_STATUS_KEY]) is not bool:
        return False

    claim = entry["claim"]
    if not _valid_claim_shape(claim):
        return False

    return _valid_receipt_and_decision(entry, claim)


def next_qualification_pause_context(
    context,
    *,
    execution_id,
    workflow_id,
    definition_digest,
    step_id,
    generation,
):
    """Return a copied next-pause context, or None to fail closed.

    Proof note: this function has no write path, performs no I/O/calls, and
    never adds the new review receipt. A crash before the caller's CAS leaves
    the original marker/history untouched; a crash after the CAS leaves the
    marker removed, so replaying this transition for the same generation fails
    validation. Only the caller's atomic CAS + fresh receipt can advance state.
    """
    if not isinstance(context, dict):
        return None
    if type(generation) is not int or generation < 1:
        return None
    if not all(
        _text(value)
        for value in (execution_id, workflow_id, definition_digest, step_id)
    ):
        return None

    binding = context.get("_atom_definition_binding", _MISSING)
    if not isinstance(binding, dict) or set(binding) != _BINDING_KEYS:
        return None
    if not (
        _same_exact(binding["execution_id"], execution_id)
        and _same_exact(binding["workflow_id"], workflow_id)
        and _same_exact(binding["definition_digest"], definition_digest)
    ):
        return None

    if any(key in context for key in (
        "_atom_qualification_review", "_atom_qualification_decision",
        "_atom_qualification_recheck_claim",
    )):
        return None

    active_present = "_atom_qualification_active_recheck" in context
    history_present = "_atom_qualification_history" in context
    history = context.get("_atom_qualification_history", _MISSING)

    if generation == 1:
        if active_present:
            return None
        if history_present and (not isinstance(history, list) or history):
            return None
        return deepcopy(context)

    if not active_present or not history_present:
        return None
    if not isinstance(history, list) or not history:
        return None

    marker = context["_atom_qualification_active_recheck"]
    if not isinstance(marker, dict):
        return None

    marker_keys = set(marker)
    if not _CLAIM_KEY_SET <= marker_keys or not marker_keys <= _MARKER_KEY_SET:
        return None
    if "dispatched" in marker and type(marker["dispatched"]) is not bool:
        return None

    previous_generation = generation - 1
    expected_claim = {key: marker[key] for key in _CLAIM_KEYS}
    if not _valid_claim_for_transition(
        expected_claim,
        step_id=step_id,
        definition_digest=definition_digest,
        previous_generation=previous_generation,
    ):
        return None

    last_index = len(history) - 1
    for index, entry in enumerate(history):
        if not _valid_history_entry(entry, terminal=(index == last_index)):
            return None

    last_claim = history[-1]["claim"]
    if not _valid_claim_for_transition(
        last_claim,
        step_id=step_id,
        definition_digest=definition_digest,
        previous_generation=previous_generation,
    ):
        return None
    if (
        last_claim != expected_claim
        or history[-1]["review"].get("review_execution_id") != execution_id
        or history[-1]["review"].get("workflow_id") != workflow_id
    ):
        return None

    updated = deepcopy(context)
    updated.pop("_atom_qualification_active_recheck")
    updated_history = updated["_atom_qualification_history"]
    updated_history[-1] = {
        **updated_history[-1],
        _STATUS_KEY: marker.get("dispatched") is True,
    }
    return updated
