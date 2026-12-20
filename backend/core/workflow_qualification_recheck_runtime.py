from __future__ import annotations

import inspect
from collections.abc import Mapping


class QualificationRecheckError(RuntimeError):
    """Fail-closed error raised by the qualification recheck adapter."""


_PROOF_FIELDS = (
    "evidence_id",
    "provider",
    "model",
    "model_build",
    "served_route",
    "policy_revision",
)
_MARKER_KEY = "_atom_qualification_active_recheck"


def make_qualification_recheck_callbacks(
    *,
    execution_id,
    definition_digest,
    step_id,
    current_run,
    lookup,
    classify,
    claim_dispatch,
    write_pause,
):
    """Build isolated async `lookup`, `classify`, and `pause` callbacks.

    Assumptions:
    - `current_run()` returns a RUNNING mapping with an integer `version` and a
      mapping `context`; an optional `status` must equal `"RUNNING"`.
    - The recheck marker lives at
      `context["_atom_qualification_active_recheck"]`. An absent or `None`
      marker means the ordinary path. A mapping whose `step_id` differs also
      follows the ordinary path. A marker for this step must have the exact
      `definition_digest`, required proof fields, non-negative integer
      `wait_generation`, and optional boolean `dispatched` (default `False`).
    - Selected proofs are mappings containing the six proof fields at top
      level. Values that are missing, `None`, or `""` are invalid.
    - The wrapped callbacks are async; existing `current_run`, `lookup`, and
      `classify` may return either direct values or awaitables.
    - A claim denial or pre-call state failure is returned as a failure mapping
      with no pause suggestion. Malformed state fails closed.
    - `write_pause` atomically enforces `expected_version` and may archive or
      clear the exact active marker. This adapter never clears markers itself
      and refuses to pause while another step has an active marker, avoiding
      overwriting it.

    Returns:
        A tuple `(wrapped_lookup, wrapped_classify, wrapped_pause)`.
    """
    _unset = object()
    precall_selection = _unset
    precall_signature = None
    claim_attempted = False
    model_called = False

    async def _maybe_await(value):
        if inspect.isawaitable(value):
            return await value
        return value

    def _invalid(message):
        raise QualificationRecheckError(message)

    def _selection_proof(selection):
        if not isinstance(selection, Mapping):
            _invalid("live selection is not a mapping")
        proof = []
        for field in _PROOF_FIELDS:
            if field not in selection:
                _invalid(f"live selection is missing {field}")
            value = selection[field]
            if value is None or value == "":
                _invalid(f"live selection has an empty {field}")
            proof.append(value)
        return tuple(proof)

    async def _load_run():
        run = await _maybe_await(current_run())
        if not isinstance(run, Mapping):
            _invalid("current_run() did not return a mapping")
        if "status" in run and run["status"] != "RUNNING":
            _invalid("current_run() is not RUNNING")
        version = run.get("version")
        if (
            not isinstance(version, int)
            or isinstance(version, bool)
            or version < 0
        ):
            _invalid("current run has an invalid version")
        context = run.get("context")
        if not isinstance(context, Mapping):
            _invalid("current run has an invalid context")
        return run, version, context

    def _marker_for(context):
        if _MARKER_KEY not in context or context[_MARKER_KEY] is None:
            return "none", None

        raw = context[_MARKER_KEY]
        if not isinstance(raw, Mapping):
            _invalid("active recheck marker is not a mapping")
        if "step_id" not in raw:
            _invalid("active recheck marker is missing step_id")
        if raw["step_id"] != step_id:
            return "other", None

        if raw.get("definition_digest") != definition_digest:
            _invalid("active recheck marker has a conflicting definition digest")

        if "review_id" not in raw or raw["review_id"] is None:
            _invalid("active recheck marker is missing review_id")
        review_id = raw["review_id"]
        if review_id == "":
            _invalid("active recheck marker has an empty review_id")

        wait_generation = raw.get("wait_generation")
        if (
            not isinstance(wait_generation, int)
            or isinstance(wait_generation, bool)
            or wait_generation < 0
        ):
            _invalid("active recheck marker has an invalid wait_generation")

        proof = []
        for field in _PROOF_FIELDS:
            if field not in raw:
                _invalid(f"active recheck marker is missing {field}")
            value = raw[field]
            if value is None or value == "":
                _invalid(f"active recheck marker has an empty {field}")
            proof.append(value)

        dispatched = raw.get("dispatched", False)
        if not isinstance(dispatched, bool):
            _invalid("active recheck marker has a non-boolean dispatched flag")

        proof_tuple = tuple(proof)
        signature = (
            review_id,
            step_id,
            definition_digest,
            wait_generation,
            *proof_tuple,
            dispatched,
        )
        return "match", (signature, wait_generation, dispatched, proof_tuple)

    def _failure(reason):
        return {
            "success": False,
            "allowed": False,
            "status": "failure",
            "reason": reason,
        }

    async def wrapped_lookup(binding, profile, now):
        nonlocal precall_selection, precall_signature

        if model_called:
            return await _maybe_await(lookup(binding, profile, now))

        _run, _version, context = await _load_run()
        kind, info = _marker_for(context)
        selection = await _maybe_await(lookup(binding, profile, now))

        if kind == "match":
            marker_proof = info[3]
            if not isinstance(selection, Mapping) or selection.get("allowed") is not True:
                return selection
            if _selection_proof(selection) != marker_proof:
                return {"allowed": False, "reason": "route_mismatch"}
            precall_selection = dict(selection)
            precall_signature = info[0]

        return selection

    async def wrapped_classify(**request):
        nonlocal claim_attempted, model_called

        if claim_attempted or model_called:
            return _failure("recheck_classify_already_attempted")

        try:
            _run, version, context = await _load_run()
            kind, info = _marker_for(context)
        except QualificationRecheckError:
            return _failure("recheck_state_invalid")

        if precall_selection is _unset:
            if kind == "match":
                return _failure("recheck_marker_changed_before_classify")
            model_called = True
            return await _maybe_await(classify(**request))

        if kind != "match":
            return _failure("recheck_marker_no_longer_active")

        signature, _wait_generation, dispatched, marker_proof = info
        if signature != precall_signature:
            return _failure("recheck_marker_changed_before_classify")
        if dispatched:
            return _failure("recheck_dispatch_already_claimed")

        try:
            selection_proof = _selection_proof(precall_selection)
        except QualificationRecheckError:
            return _failure("recheck_precall_selection_invalid")

        if selection_proof != marker_proof:
            return _failure("recheck_marker_changed_before_classify")

        claim_attempted = True
        try:
            won = await _maybe_await(
                claim_dispatch(
                    execution_id=execution_id,
                    expected_version=version,
                    step_id=step_id,
                    definition_digest=definition_digest,
                    selected_proof=precall_selection,
                )
            )
        except Exception:
            return _failure("recheck_dispatch_claim_failed")

        if won is not True:
            return _failure("recheck_dispatch_not_claimed")

        model_called = True
        return await _maybe_await(classify(**request))

    async def wrapped_pause(binding, reason):
        _run, version, context = await _load_run()
        kind, info = _marker_for(context)

        if kind == "match":
            _signature, wait_generation, _dispatched, _proof = info
            generation = wait_generation + 1
        elif kind == "none":
            generation = 1
        else:
            raise QualificationRecheckError(
                "refusing to pause while another step has an active recheck marker"
            )

        return await _maybe_await(
            write_pause(
                binding,
                reason,
                expected_version=version,
                generation=generation,
            )
        )

    return wrapped_lookup, wrapped_classify, wrapped_pause
