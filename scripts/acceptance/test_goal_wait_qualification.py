import asyncio

import pytest

import local_model_qualification as local

FIXTURES = local._goal_wait_contexts()
BASE = FIXTURES[0]
ORACLE = BASE["expected_wait"]


def _spec(event=None, id_value=None, extra=None, oracle=ORACLE):
    event = oracle["event"] if event is None else event
    id_value = oracle["id_value"] if id_value is None else id_value
    field = oracle["id_field"]
    spec = {"event": event, "match_exact": {field: id_value}}
    if extra:
        spec["match_exact"].update(extra)
    return spec


def _pair(spec):
    return ({"decision": "WAIT", "wait_spec": spec},
            [{"decision": "WAIT", "wait_spec": spec}])


class FakeService:
    def __init__(self, spec):
        self.spec = spec

    async def generate_structured_response(self, **kwargs):
        return kwargs["response_model"](
            decision="WAIT", rationale="synthetic WAIT evidence",
            parameter_updates={}, target_step=None, new_plan=None,
            wait_spec=self.spec, confidence=0.9)


def _run(fixture, spec):
    return asyncio.run(local._run_goal(
        FakeService(spec), "fake-model", [], contexts=[fixture],
        allow_replan_retry=False))


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda f: f["id"])
def test_wait_fixture_qualifies(fixture):
    report = _run(fixture, _spec(oracle=fixture["expected_wait"]))
    assert report["status"] == "passed"
    assert report["qualified"] == 1
    case = report["cases"][0]
    assert case["decision"]["decision"] == "WAIT"
    assert case["qualification_pass"] is True
    assert report["wait_validation_pass"] is True


def test_wrong_event_wait_not_qualified():
    oracle = FIXTURES[0]["expected_wait"]
    report = _run(FIXTURES[0], _spec(
        event=oracle["event"] + ".other", oracle=oracle))
    case = report["cases"][0]
    assert case["decision"]["decision"] == "WAIT"
    assert case["valid"] is True and case["expected_action_match"] is True
    assert case["qualification_pass"] is False
    assert report["qualified"] == 0


_NEGATIVES = [
    ("parsed_mismatch", BASE, _pair(_spec())[0],
     _pair(_spec(event=ORACLE["event"] + ".other"))[1]),
    ("oracle_absent", {k: v for k, v in BASE.items() if k != "expected_wait"},
     *_pair(_spec())),
    ("oracle_invalid", {**BASE, "expected_wait": {
        "event": ORACLE["event"], "id_field": ORACLE["id_field"]}},
     *_pair(_spec())),
    ("parsed_missing", BASE, _pair(_spec())[0], []),
    ("substring", BASE,
     *_pair(_spec(id_value=ORACLE["id_value"] + "-suffix"))),
    ("wildcard", BASE, *_pair(_spec(id_value="*"))),
    ("extra_constraint", BASE, *_pair(_spec(extra={"source": "outlook"}))),
    ("wrong_id", BASE,
     *_pair(_spec(id_value="unrelated-" + ORACLE["id_value"]))),
    ("wrong_event", BASE,
     *_pair(_spec(event=ORACLE["event"] + ".other"))),
    ("match_alone", BASE, *_pair({
        "event": ORACLE["event"],
        "match": {ORACLE["id_field"]: ORACLE["id_value"]}})),
    ("event_wildcard", BASE, *_pair(_spec(event="*"))),
]


@pytest.mark.parametrize("_label,case,decision,parsed", _NEGATIVES,
                         ids=[row[0] for row in _NEGATIVES])
def test_direct_negatives(_label, case, decision, parsed):
    assert local._validate_wait_case(case, decision, parsed) == {
        "pass": False}
