import asyncio

import pytest

import local_model_qualification as local

FIXTURES = local._goal_wait_contexts()
BASE = FIXTURES[0]
ORACLE = BASE["expected_wait"]
ID_FIELD, ID_VALUE = next(iter(ORACLE["identifiers"].items()))


def _ids(**overrides):
    return {**ORACLE["identifiers"], **overrides}


def _spec(event=None, identifiers=None, extra=None, oracle=ORACLE):
    event = oracle["event"] if event is None else event
    identifiers = dict(
        oracle["identifiers"] if identifiers is None else identifiers)
    if extra:
        identifiers.update(extra)
    return {"event": event, "match_exact": identifiers}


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
        "event": ORACLE["event"], "identifiers": {}}},
     *_pair(_spec())),
    ("parsed_missing", BASE, _pair(_spec())[0], []),
    ("substring", BASE, *_pair(
        _spec(identifiers=_ids(**{ID_FIELD: ID_VALUE + "-suffix"})))),
    ("wildcard", BASE, *_pair(
        _spec(identifiers=_ids(**{ID_FIELD: "*"})))),
    ("extra_constraint", BASE, *_pair(_spec(extra={"source": "outlook"}))),
    ("wrong_id", BASE, *_pair(
        _spec(identifiers=_ids(**{ID_FIELD: "unrelated-" + ID_VALUE})))),
    ("wrong_event", BASE,
     *_pair(_spec(event=ORACLE["event"] + ".other"))),
    ("match_alone", BASE, *_pair({
        "event": ORACLE["event"],
        "match": dict(ORACLE["identifiers"])})),
    ("event_wildcard", BASE, *_pair(_spec(event="*"))),
    ("missing_id", BASE, *_pair(_spec(
        identifiers={k: v for k, v in ORACLE["identifiers"].items()
                     if k != ID_FIELD}))),
    ("reserved_event_field", {**BASE, "expected_wait": {
        "event": ORACLE["event"], "identifiers": _ids(event="reserved")}},
     *_pair(_spec(extra={"event": "reserved"}))),
    ("identifier_any", {**BASE, "expected_wait": {
        "event": ORACLE["event"],
        "identifiers": _ids(**{ID_FIELD: "ANY"})}},
     *_pair(_spec(identifiers=_ids(**{ID_FIELD: "ANY"})))),
    ("identifier_wildcard", {**BASE, "expected_wait": {
        "event": ORACLE["event"],
        "identifiers": _ids(**{ID_FIELD: "*"})}},
     *_pair(_spec(identifiers=_ids(**{ID_FIELD: "*"})))),
    ("identifier_empty", {**BASE, "expected_wait": {
        "event": ORACLE["event"],
        "identifiers": _ids(**{ID_FIELD: " "})}},
     *_pair(_spec(identifiers=_ids(**{ID_FIELD: " "})))),
    ("identifier_not_string", {**BASE, "expected_wait": {
        "event": ORACLE["event"],
        "identifiers": _ids(**{ID_FIELD: 7})}},
     *_pair(_spec(identifiers=_ids(**{ID_FIELD: 7})))),
]


@pytest.mark.parametrize("_label,case,decision,parsed", _NEGATIVES,
                         ids=[row[0] for row in _NEGATIVES])
def test_direct_negatives(_label, case, decision, parsed):
    assert local._validate_wait_case(case, decision, parsed) == {
        "pass": False}


_COMPOUND_FIELDS = [
    (fixture, field)
    for fixture in FIXTURES
    if len(fixture["expected_wait"]["identifiers"]) > 1
    for field in fixture["expected_wait"]["identifiers"]]


@pytest.mark.parametrize(
    "fixture,field", _COMPOUND_FIELDS,
    ids=[f"{fixture['id']}-{field}" for fixture, field in _COMPOUND_FIELDS])
def test_compound_identifiers_are_required(fixture, field):
    oracle = fixture["expected_wait"]
    full = dict(oracle["identifiers"])
    assert _run(fixture, _spec(oracle=oracle))["cases"][0][
        "qualification_pass"] is True
    variants = (
        {**full, field: full[field] + "-suffix"},
        {k: v for k, v in full.items() if k != field},
    )
    for identifiers in variants:
        report = _run(fixture, _spec(identifiers=identifiers, oracle=oracle))
        case = report["cases"][0]
        assert case["decision"]["decision"] == "WAIT"
        assert case["qualification_pass"] is False
        assert case["wait_validation_pass"] is False


@pytest.mark.parametrize(
    "fixture",
    [f for f in FIXTURES if len(f["expected_wait"]["identifiers"]) > 1],
    ids=lambda f: f["id"])
def test_compound_parsed_mismatch_fails(fixture):
    oracle = fixture["expected_wait"]
    decision = _pair(_spec(oracle=oracle))[0]
    for field, value in oracle["identifiers"].items():
        for identifiers in (
                {**oracle["identifiers"], field: value + "-suffix"},
                {k: v for k, v in oracle["identifiers"].items()
                 if k != field}):
            parsed = [{"wait_spec": _spec(
                identifiers=identifiers, oracle=oracle)}]
            assert local._validate_wait_case(
                fixture, decision, parsed) == {"pass": False}


@pytest.mark.parametrize("oracle", [
    {"event": ORACLE["event"]},
    {"event": ORACLE["event"], "identifiers": None},
    {"event": ORACLE["event"], "identifiers": {}},
    {"event": "", "identifiers": _ids()},
    {"event": "*", "identifiers": _ids()},
    {"event": ORACLE["event"], "identifiers": _ids(**{ID_FIELD: ""})},
    {"event": ORACLE["event"], "identifiers": _ids(**{ID_FIELD: "any"})},
    {"event": ORACLE["event"], "identifiers": _ids(**{ID_FIELD: 3})},
    {"event": ORACLE["event"], "identifiers": _ids(event="x")},
])
def test_malformed_oracle_rejected(oracle):
    case = {**BASE, "expected_wait": oracle}
    decision, parsed = _pair(_spec())
    assert local._validate_wait_case(case, decision, parsed) == {
        "pass": False}
