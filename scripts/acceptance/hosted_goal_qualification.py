#!/usr/bin/env python3
"""Hosted model goal qualification helpers.

Physical request counts are observations made after the transport has already
handled each request. Counting requests can detect an over-budget run, but it
cannot prevent billing for requests that were already sent. Callers must
enforce a per-case request budget at the transport boundary.
"""
from __future__ import annotations

from core.llm.model_provenance import (
    accepted_transport_call,
    clear_route_attribution,
)

try:
    from .local_model_qualification import RecordingLLM, _run_goal
except ImportError:
    from local_model_qualification import RecordingLLM, _run_goal


def _sample_counter(counter):
    if not callable(counter):
        return None
    try:
        value = counter()
    except Exception:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _sum_counter_deltas(values):
    if not values:
        return None
    total = 0
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        total += value
    return total


def _sanitized_route(value):
    if not isinstance(value, dict):
        return None
    route = {}
    for key in ("provider", "model"):
        item = value.get(key)
        if isinstance(item, str) and item:
            route[key] = item
    return route or None


def _observed_evidence(receipt):
    if not isinstance(receipt, dict):
        return {
            "requested_route": None,
            "served_route": None,
            "accepted": None,
            "response_identity": None,
        }
    accepted = receipt.get("accepted")
    return {
        "requested_route": _sanitized_route(receipt.get("requested_route")),
        "served_route": _sanitized_route(receipt.get("served_route")),
        "accepted": accepted if isinstance(accepted, bool) else None,
        "response_identity": _sanitized_route(
            receipt.get("response_identity")),
    }


def _admissibility_reasons(
    case, recorder, expected_route, expected_identity,
):
    reasons = []
    if recorder is None:
        reasons.append("missing_recorder")
        receipt = None
    else:
        receipt = recorder.receipt
        if recorder.retry_attempted:
            reasons.append("retry_attempted")
        if len(recorder.calls) != 1:
            reasons.append("structured_call_count_not_one")
        if (isinstance(recorder.physical_delta, bool)
                or recorder.physical_delta != 1):
            reasons.append("physical_request_count_not_one")
    if case.get("fallback"):
        reasons.append("fallback")
    if "replan_retry" in case:
        reasons.append("replan_retry")
    if not isinstance(receipt, dict):
        reasons.append("missing_receipt")
    else:
        if receipt.get("accepted") is not True:
            reasons.append("not_accepted")
        if receipt.get("requested_route") != expected_route:
            reasons.append("requested_route_mismatch")
        if receipt.get("served_route") != expected_route:
            reasons.append("served_route_mismatch")
        identity = receipt.get("response_identity")
        if not isinstance(identity, dict):
            reasons.append("missing_build_echo")
        elif identity != expected_identity:
            reasons.append("build_echo_mismatch")
    return reasons, receipt


class _HostedRecorder(RecordingLLM):
    def __init__(self, inner, provider, model, calls, physical_transport):
        super().__init__(inner, model, calls)
        self.provider = provider
        self.physical_transport = physical_transport
        self.receipt = None
        self.physical_delta = None
        self.retry_attempted = False

    async def generate_structured_response(self, **kwargs):
        if self.calls:
            self.retry_attempted = True
            raise RuntimeError(
                "hosted qualification recorder already sent a request")
        before = _sample_counter(self.physical_transport)
        clear_route_attribution()
        kwargs.update(
            provider_model=(self.provider, self.model), strict_pin=True,
            cascade=False, allow_moa=False)
        result = await super().generate_structured_response(**kwargs)
        self.receipt = accepted_transport_call()
        after = _sample_counter(self.physical_transport)
        if before is not None and after is not None:
            self.physical_delta = after - before
        return result


async def run_hosted_goal_qualification(
    service, provider, model, served_build, calls, physical_transport,
):
    for name, value in (
        ("provider", provider),
        ("model", model),
        ("served_build", served_build),
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be a nonempty string")
    if not callable(physical_transport):
        raise ValueError("physical_transport must be callable")

    recorders = []

    def factory(inner, selected_model, sink):
        recorder = _HostedRecorder(
            inner, provider, selected_model, sink, physical_transport)
        recorders.append(recorder)
        return recorder

    physical_before = _sample_counter(physical_transport)
    report = await _run_goal(
        service, model, calls, recorder_factory=factory,
        allow_replan_retry=False)
    physical_after = _sample_counter(physical_transport)
    if physical_before is None or physical_after is None:
        physical_requests = None
    else:
        physical_requests = physical_after - physical_before
        if physical_requests < 0:
            physical_requests = None
    cases = report.get("cases") or []
    expected_route = {"provider": provider, "model": model}
    expected_identity = {"provider": provider, "model": served_build}
    case_deltas = [
        recorders[index].physical_delta
        for index in range(len(cases))
        if index < len(recorders)
    ]
    measured_case_requests = (
        _sum_counter_deltas(case_deltas)
        if len(case_deltas) == len(cases)
        else None)
    transport_gap = (
        physical_requests is None
        or measured_case_requests is None
        or physical_requests != measured_case_requests)
    run_reasons = []
    if len(cases) != 2:
        run_reasons.append("case_count_not_two")
    if len(recorders) != len(cases):
        run_reasons.append("recorder_count_mismatch")
    if transport_gap:
        run_reasons.append("transport_gap")
    for index, case in enumerate(cases):
        recorder = recorders[index] if index < len(recorders) else None
        admissibility_reasons, receipt = _admissibility_reasons(
            case, recorder, expected_route, expected_identity)
        reasons = list(admissibility_reasons) + list(run_reasons)
        decision = case.get("qualification_pass")
        decision_pass = decision is True
        if not decision_pass:
            reasons.append("decision_failed")
        qualification_pass = not reasons
        case["admissible"] = qualification_pass
        case["decision_pass"] = decision_pass
        case["qualification_pass"] = qualification_pass
        case["rejection_reasons"] = reasons
        case["observed"] = _observed_evidence(receipt)

    admissible_cases = sum(
        1 for case in cases if case.get("admissible") is True)
    decision_passes = sum(
        1 for case in cases if case.get("decision_pass") is True)
    qualified = sum(
        1 for case in cases if case.get("qualification_pass") is True)
    success = bool(
        cases and not run_reasons
        and physical_requests == 2
        and all(case.get("qualification_pass") is True for case in cases))
    report["admissible"] = admissible_cases
    report["decision_passes"] = decision_passes
    report["qualified"] = qualified
    report["failures"] = len(cases) - qualified
    report["physical_requests"] = physical_requests
    report["success"] = success
    report["status"] = "passed" if success else "failed"
    return report
