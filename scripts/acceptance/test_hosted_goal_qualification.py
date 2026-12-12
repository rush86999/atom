import asyncio
import pytest
from core.llm import model_provenance as mp
from hosted_goal_qualification import run_hosted_goal_qualification

PROVIDER = "controlled-provider"
MODEL = "synthetic-model"
BUILD = "synthetic-model-dated-build"


class ControlledLLM:
    def __init__(self, fault=None):
        self.fault, self.calls = fault, 0

    async def generate_structured_response(self, **kwargs):
        n = self.calls
        assert kwargs["provider_model"] == (PROVIDER, MODEL)
        assert kwargs["strict_pin"] is True
        assert kwargs["cascade"] is False and kwargs["allow_moa"] is False
        self.calls += 2 if self.fault == "extra_transport" and n == 0 else 1
        if self.fault != "missing_requested_route":
            mp.set_requested_route(PROVIDER, MODEL)
        if self.fault != "missing_echo":
            mp.set_echoed_response_model(
                "synthetic-model-other-build" if self.fault == "different_echo" else BUILD)
        mp.set_served_route(
            "other-provider" if self.fault == "different_provider" else PROVIDER, MODEL)
        action = "ASK_HUMAN" if n == 0 else "ADVANCE"
        if n == 0 and self.fault in ("wrong_decision", "repair_attempt"):
            action = "ADVANCE" if self.fault == "wrong_decision" else "REPLAN"
        return kwargs["response_model"](
            decision=action, rationale="Synthetic evidence", confidence=0.9)


@pytest.fixture(autouse=True)
def _provenance():
    mp.clear_route_attribution()
    yield
    mp.clear_route_attribution()


def _assert_report(report, ok, expected_qualified=None):
    assert report["success"] is ok
    assert report["status"] == ("passed" if ok else "failed")
    cases = report["cases"]
    admitted = sum(1 for case in cases if case["admissible"])
    qualified = report["qualified"]
    failures = report["failures"]
    assert qualified == admitted
    assert failures == len(cases) - admitted
    assert all(case["qualification_pass"] == case["admissible"] for case in cases)
    if expected_qualified is not None:
        assert admitted == expected_qualified


FAULTS = [
    (None, True, 2),
    ("missing_echo", False, 0),
    ("missing_requested_route", False, None),
    ("different_provider", False, None),
    ("different_echo", False, 0),
    ("wrong_decision", False, 1),
    ("extra_transport", False, None),
    ("repair_attempt", False, None),
]


@pytest.mark.parametrize("fault,ok,qualified", FAULTS)
def test_faults(fault, ok, qualified):
    fixture = ControlledLLM(fault)
    report = asyncio.run(run_hosted_goal_qualification(
        fixture, PROVIDER, MODEL, BUILD, [], lambda: fixture.calls))
    _assert_report(report, ok, qualified)
    assert fixture.calls == (3 if fault == "extra_transport" else 2)


def test_gap_between_cases_rejects():
    fixture = ControlledLLM()
    reads, values = 0, []

    def counter():
        nonlocal reads
        reads += 1
        value = fixture.calls + int(
            (fixture.calls == 1 and reads >= 4) or fixture.calls >= 2)
        values.append(value)
        return value

    report = asyncio.run(run_hosted_goal_qualification(
        fixture, PROVIDER, MODEL, BUILD, [], counter))
    assert reads == 6
    assert values == [0, 0, 1, 2, 3, 3]
    assert values[2] - values[1] == values[4] - values[3] == 1
    assert values[-1] - values[0] == 3
    assert fixture.calls == 2
    assert report["physical_requests"] == 3
    _assert_report(report, False, 0)
    assert all("transport_gap" in case["rejection_reasons"] for case in report["cases"])


def test_blank_configuration_rejected():
    fixture = ControlledLLM()
    with pytest.raises(ValueError):
        asyncio.run(run_hosted_goal_qualification(
            fixture, "", MODEL, BUILD, [], lambda: fixture.calls))
    assert fixture.calls == 0
