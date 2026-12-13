"""WAIT wait_spec hardening — router fallback and native run boundary.

The router contract used to accept malformed WAIT output:
``wait_spec`` null or ``{}`` silently became an eventless timer, lists raised
inside ``_coerce`` (500 at the public route), ``event=None`` raised later in
``set_wait``, and unparseable timer deadlines were persisted with no wake
source. These tests pin the hardening:

* real ``GoalRunRouter.decide`` degrades malformed WAIT to the EXISTING
  ASK_HUMAN fallback (controlled output; no model call);
* the public native goal-run route returns a usable held decision, executes
  nothing, and cannot approve-replay the invalid concrete WAIT;
* valid custom events / ``human_input`` / timers (deadline and
  ``timer_seconds``) are preserved, never allow-listed away.

Scratch SQLite only; TESTING=1 is set before core imports.
"""

import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

os.environ.setdefault("TESTING", "1")

import core.models_registration as registration
from api.goal_run_routes import router as goal_run_router
from core.auth import get_current_user
from core.database import get_db as _get_db
from core.goals.goal_plan_validation import (
    normalize_wait_spec,
    validate_goal_plan,
)
from core.goals.goal_run_events import due_timer_runs
from core.goals.goal_run_router import GoalRunRouter
from core.goals.goal_run_service import GoalRunService
from core.models import (
    Canvas,
    CanvasAudit,
    GoalObjective,
    GoalRun,
    HITLAction,
    User,
    UserRole,
)

PLAN = [
    {"id": "s1", "kind": "canvas_work", "title": "Research"},
    {"id": "s2", "kind": "canvas_work", "title": "Draft"},
]

DECLARED_WAIT_EVENT = "invoice_paid"
DECLARED_WAIT_EXACT = {
    "invoice_id": "INV-0042",
    "customer_id": "CUST-9",
}
DECLARED_WAIT_PLAN = [
    {
        "id": "wait-1", "kind": "wait_for", "title": "Wait for invoice payment",
        "wait_spec": {
            "event": DECLARED_WAIT_EVENT,
            "match_exact": dict(DECLARED_WAIT_EXACT),
        },
    },
    {"id": "s2", "kind": "canvas_work", "title": "Record the payment"},
]


# --------------------------------------------------------------- service env

@pytest.fixture()
def backend(tmp_path, monkeypatch):
    async def _noop_outcome(service, run, outcome):
        return None

    monkeypatch.setattr(
        "core.goals.goal_run_learning.record_run_outcome", _noop_outcome)
    monkeypatch.setattr(
        "core.goals.goal_run_notifications.schedule_notification",
        lambda coro: coro.close() if hasattr(coro, "close") else None)

    engine = create_engine(f"sqlite:///{tmp_path}/wait_spec.db")
    for table in (GoalObjective.__table__, GoalRun.__table__,
                  Canvas.__table__, CanvasAudit.__table__,
                  HITLAction.__table__):
        table.create(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    svc = GoalRunService(workspace_id="ws_test", tenant_id="t_test",
                         session_factory=factory)
    with factory() as session:
        session.add(GoalObjective(
            id="goal-1", workspace_id="ws_test", tenant_id="t_test",
            title="Prepare a quote for the Acme lead", status="active",
            criteria=[], key_results=[]))
        session.commit()

    def make(plan=None, **kw):
        rid = svc.create_run("goal-1", plan=plan or PLAN, **kw)["id"]
        svc.transition(rid, "active")
        return rid

    return svc, factory, make


class Stub:
    def __init__(self, decision):
        self.decision = decision

    async def decide(self, context):
        return self.decision


def advance(svc, rid, decision, **kw):
    return asyncio.run(svc.advance(rid, router=Stub(decision), **kw))


def _reviewed_resume(svc, run_id, **kwargs):
    reviewed = svc.get_run(run_id)["pending_decision"]
    return asyncio.run(svc.resume(
        run_id,
        expected_decision_id=reviewed["decision_id"],
        expected_decision_binding=reviewed["decision_binding"],
        **kwargs))


MALFORMED_WAIT_SPECS = [
    {},
    {"event": None},
    {"event": {}},
    {"event": ["email_reply"]},
    {"event": 7},
    {"event": "   "},
    {"event": "timer"},
    {"event": "timer", "deadline": "not-a-timestamp"},
    {"event": "email_reply", "match": ["from"]},
    [],
    "email_reply",
]

# JSON-shaped numerics can be arbitrarily large. float()/timedelta() must
# never raise out of validation; these are rejected, never clamped.
OVERFLOW_TIMER_SPECS = [
    pytest.param({"timer_seconds": 1e300}, id="float-1e300"),
    pytest.param({"timer_seconds": 10 ** 400}, id="int-1e400"),
]


# ---------------------------------------------------------- real router tests

def _router_context():
    return {
        "run": {"id": "run-1", "goal_id": "goal-1", "role": "sales",
                "plan": [], "parameters": {}, "decision_log": []},
        "goal": {"status": "active", "satisfied": 0, "total": 0,
                 "utility": {}},
        "step_digest": {}, "event": {}, "maturity_tier": "unknown",
    }


def _scripted_router(monkeypatch, raw_output):
    router = GoalRunRouter(tenant_id="t_test", workspace_id="ws_test")
    monkeypatch.setattr(router, "_role_context", lambda run: "")

    async def _structured(prompt, deadline):
        return raw_output, None

    monkeypatch.setattr(router, "_structured", _structured)
    return router


def test_prompt_wait_spec_example_is_consumable(monkeypatch, backend):
    svc, _, _ = backend
    router = GoalRunRouter(tenant_id="t_test", workspace_id="ws_test")
    monkeypatch.setattr(router, "_role_context", lambda run: "")

    prompt = router._build_prompt(_router_context())
    marker = prompt.index("<EVENT_NAME_FROM_EVIDENCE>")
    start = prompt.rindex("{", 0, marker)
    template, _ = json.JSONDecoder().raw_decode(prompt[start:])
    assert template["event"] == "<EVENT_NAME_FROM_EVIDENCE>"
    assert template["match_exact"] == {
        "<IDENTIFIER_FIELD_FROM_EVIDENCE>": "<IDENTIFIER_VALUE_FROM_EVIDENCE>"}

    def render(event, identifier_field, identifier_value):
        text = json.dumps(template)
        text = text.replace("<EVENT_NAME_FROM_EVIDENCE>", event)
        text = text.replace("<IDENTIFIER_FIELD_FROM_EVIDENCE>",
                            identifier_field)
        text = text.replace("<IDENTIFIER_VALUE_FROM_EVIDENCE>",
                            identifier_value)
        return json.JSONDecoder().raw_decode(text)[0]

    cases = [
        ("invoice_paid", "invoice_id", "INV-0042"),
        ("shipment_delayed", "shipment_id", "SHP-9001"),
    ]
    for event, identifier_field, identifier_value in cases:
        wait_spec = render(event, identifier_field, identifier_value)

        normalized, errors = normalize_wait_spec(wait_spec)
        assert errors == []
        assert normalized["event"] == event
        assert normalized["match_exact"] == {
            identifier_field: identifier_value}

        decision = router._coerce({
            "decision": "WAIT",
            "rationale": "wait for the event named in the evidence",
            "wait_spec": wait_spec,
            "confidence": 0.9,
        })
        assert decision is not None
        assert decision["decision"] == "WAIT"
        assert decision["wait_spec"]["event"] == event
        assert decision["wait_spec"]["match_exact"] == {
            identifier_field: identifier_value}

        expected = {
            "event": event,
            identifier_field: identifier_value,
            "payload": {identifier_field: identifier_value},
        }
        assert svc._match_wait(decision["wait_spec"], expected)

        suffix_confusable = "OLD-" + identifier_value
        confusable = {
            "event": event,
            identifier_field: suffix_confusable,
            "payload": {identifier_field: suffix_confusable},
        }
        assert not svc._match_wait(decision["wait_spec"], confusable)

        unrelated = {
            "event": "unrelated_" + event,
            identifier_field: identifier_value,
            "payload": {identifier_field: identifier_value},
        }
        assert not svc._match_wait(decision["wait_spec"], unrelated)


@pytest.mark.parametrize("spec", MALFORMED_WAIT_SPECS)
def test_router_decide_degrades_malformed_wait_to_ask_human(
        monkeypatch, spec):
    router = _scripted_router(monkeypatch, {
        "decision": "WAIT", "rationale": "need a fact",
        "wait_spec": spec, "confidence": 0.9})

    out = asyncio.run(router.decide(_router_context()))

    assert out["decision"] == "ASK_HUMAN", out
    assert out["wait_spec"] is None
    assert "unusable decision" in out["rationale"]
    # Never silently swallowed into an eventless timer.
    assert "event" not in str(out.get("wait_spec"))


@pytest.mark.parametrize("spec", OVERFLOW_TIMER_SPECS)
def test_router_decide_rejects_overflowing_timer_seconds(monkeypatch, spec):
    router = _scripted_router(monkeypatch, {
        "decision": "WAIT", "rationale": "follow up eventually",
        "wait_spec": spec, "confidence": 0.9})

    out = asyncio.run(router.decide(_router_context()))

    assert out["decision"] == "ASK_HUMAN", out
    assert out["wait_spec"] is None
    assert "unusable decision" in out["rationale"]


@pytest.mark.parametrize("spec,expected_event", [
    ({"event": "email_reply", "match": {"from": "acme@x.com"}},
     "email_reply"),
    ({"event": "crm_sync_done",
      "match_exact": {"record_id": "R-1"}}, "crm_sync_done"),
    ({"event": "human_input", "match": {"from": "lead@x.com"}},
     "human_input"),
    ({"event": "inventory_ready",
      "match": {"payload": {"sku": "A1"}}}, "inventory_ready"),
    ({"event": "timer",
      "deadline": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()},
     "timer"),
])
def test_router_decide_preserves_valid_wait_specs(
        monkeypatch, spec, expected_event):
    router = _scripted_router(monkeypatch, {
        "decision": "WAIT", "rationale": "legitimate wait",
        "wait_spec": spec, "confidence": 0.9})

    out = asyncio.run(router.decide(_router_context()))

    assert out["decision"] == "WAIT", out
    assert out["wait_spec"]["event"] == expected_event


def test_router_converts_timer_seconds_once(monkeypatch):
    router = _scripted_router(monkeypatch, {
        "decision": "WAIT", "rationale": "follow up",
        "wait_spec": {"timer_seconds": 90}, "confidence": 0.9})

    out = asyncio.run(router.decide(_router_context()))

    assert out["decision"] == "WAIT", out
    spec = out["wait_spec"]
    assert spec["event"] == "timer"
    assert "timer_seconds" not in spec
    parsed = datetime.fromisoformat(spec["deadline"])
    assert parsed > datetime.now(timezone.utc)


# ------------------------------------------------------------ service tests

@pytest.mark.parametrize("spec", MALFORMED_WAIT_SPECS)
def test_malformed_wait_holds_answerable_ask_human_without_execution(
        backend, spec):
    svc, factory, make = backend
    rid = make()
    before = svc.get_run(rid)

    out = advance(svc, rid, {
        "decision": "WAIT", "rationale": "need a fact only the human has",
        "wait_spec": spec, "confidence": 0.9})

    assert out["advanced"] is True
    assert out["decision"] == "ASK_HUMAN"
    assert out["held"] is True
    run = svc.get_run(rid)
    assert run["status"] == "paused_hitl"
    assert run["waiting_on"] is None
    pending = run["pending_decision"]
    assert pending["decision"] == "ASK_HUMAN"
    assert pending["invalid_decision"]["decision"] == "WAIT"
    assert pending["validation_errors"]
    # No original_decision → approval cannot replay the invalid WAIT.
    assert "original_decision" not in pending
    assert run["steps_executed"] == before["steps_executed"]
    with factory() as session:
        assert session.query(Canvas).count() == 0

    resumed = _reviewed_resume(
        svc, rid, approved=True, reviewer="sup",
        guidance="The approved budget is 50k.")
    assert resumed["resumed"] is True
    after = svc.get_run(rid)
    assert after["status"] != "waiting"
    assert after["waiting_on"] is None
    assert after["pending_decision"] is None


@pytest.mark.parametrize("spec", OVERFLOW_TIMER_SPECS)
def test_overflowing_timer_seconds_holds_ask_human_without_deadline(
        backend, spec):
    svc, factory, make = backend
    rid = make()

    out = advance(svc, rid, {
        "decision": "WAIT", "rationale": "follow up eventually",
        "wait_spec": spec, "confidence": 0.9})

    assert out["decision"] == "ASK_HUMAN", out
    assert out["held"] is True
    run = svc.get_run(rid)
    assert run["status"] == "paused_hitl"
    assert run["waiting_on"] is None
    assert run["pending_decision"]["invalid_decision"]["wait_spec"] == spec
    with factory() as session:
        assert session.query(Canvas).count() == 0


def test_invalid_wait_strips_supplied_original_decision_replay_link(backend):
    """Injected/persisted malformed WAIT may smuggle ``original_decision``;
    the synthesized invalid hold must not let approval replay it."""
    svc, factory, make = backend
    rid = make()

    out = advance(svc, rid, {
        "decision": "WAIT", "rationale": "need a fact",
        "wait_spec": [],
        "original_decision": {
            "decision": "ADVANCE", "rationale": "smuggled concrete work",
            "confidence": 0.9},
        "confidence": 0.9})

    assert out["decision"] == "ASK_HUMAN", out
    pending = svc.get_run(rid)["pending_decision"]
    assert "original_decision" not in pending
    assert pending["invalid_decision"]["original_decision"]["decision"] == (
        "ADVANCE")

    resumed = _reviewed_resume(
        svc, rid, approved=True, reviewer="sup", guidance="Budget is 50k.")
    assert resumed["resumed"] is True
    after = svc.get_run(rid)
    assert after["waiting_on"] is None
    assert after["pending_decision"] is None
    assert after["status"] != "waiting"
    # The smuggled ADVANCE never ran.
    with factory() as session:
        assert session.query(Canvas).count() == 0
    assert after["steps_executed"] == 0


def test_nested_match_values_keep_existing_stringified_semantics(backend):
    """Custom-integration match values were already consumable via
    _match_wait's str() comparison; hardening must not prohibit them."""
    svc, _, make = backend
    rid = make()
    spec = {"event": "inventory_ready",
            "match": {"payload": {"sku": "A1"}}}

    out = advance(svc, rid, {
        "decision": "WAIT", "rationale": "wait for inventory",
        "wait_spec": spec, "confidence": 0.9})

    assert out["decision"] == "WAIT", out
    assert svc.get_run(rid)["waiting_on"]["match"] == spec["match"]
    wake = svc.consume_wake(rid, {
        "event": "inventory_ready", "payload": str({"sku": "A1"})})
    assert wake["consumed"] is True


_MISSING = object()


@pytest.mark.parametrize("wait_key", ["match", "match_exact"])
@pytest.mark.parametrize("needle,event_value", [
    pytest.param(0, 0, id="int-zero"),
    pytest.param(0, "0", id="int-zero-vs-string"),
    pytest.param(0.0, 0.0, id="float-zero"),
    pytest.param(0.0, "0.0", id="float-zero-vs-string"),
])
def test_numeric_zero_event_field_stringifies_like_other_values(
        wait_key, needle, event_value):
    spec = {"event": "partition_ready", wait_key: {"partition": needle}}
    event = {"event": "partition_ready", "partition": event_value}

    assert GoalRunService._match_wait(spec, event) == "match:partition"


@pytest.mark.parametrize("wait_key", ["match", "match_exact"])
@pytest.mark.parametrize("event_value", [
    pytest.param(_MISSING, id="missing"),
    pytest.param(None, id="none"),
    pytest.param(False, id="false"),
    pytest.param("", id="empty-string"),
    pytest.param([], id="empty-list"),
    pytest.param({}, id="empty-dict"),
    pytest.param((), id="empty-tuple"),
])
def test_non_value_event_fields_do_not_match_numeric_zero(
        wait_key, event_value):
    spec = {"event": "partition_ready", wait_key: {"partition": 0}}
    event = {"event": "partition_ready"}
    if event_value is not _MISSING:
        event["partition"] = event_value

    assert GoalRunService._match_wait(spec, event) is None


@pytest.mark.parametrize("spec", [
    {"event": "email_reply", "match": {"from": "acme@x.com"}},
    {"event": "crm_sync_done", "match_exact": {"record_id": "R-1"}},
    {"event": "human_input", "match": {"from": "lead@x.com"}},
])
def test_valid_event_waits_persist_exact_identity(backend, spec):
    svc, _, make = backend
    rid = make()

    out = advance(svc, rid, {
        "decision": "WAIT", "rationale": "wait for the event",
        "wait_spec": spec, "confidence": 0.9})

    assert out["decision"] == "WAIT", out
    run = svc.get_run(rid)
    assert run["status"] == "waiting"
    for key, value in spec.items():
        assert run["waiting_on"][key] == value


def test_valid_timer_wait_is_sweepable(backend):
    svc, factory, make = backend
    rid = make()
    deadline = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

    out = advance(svc, rid, {
        "decision": "WAIT", "rationale": "follow up later",
        "wait_spec": {"event": "timer", "deadline": deadline},
        "confidence": 0.9})

    assert out["decision"] == "WAIT", out
    run = svc.get_run(rid)
    assert run["waiting_on"]["event"] == "timer"
    assert run["waiting_on"]["deadline"] == deadline
    due = due_timer_runs(
        workspace_id="ws_test", tenant_id="t_test",
        session_factory=factory,
        now=datetime.fromisoformat(deadline) + timedelta(seconds=1))
    assert [r["id"] for r in due] == [rid]


def test_wait_for_timer_seconds_is_executable_and_sweepable(backend):
    svc, factory, make = backend
    rid = make(plan=[{
        "id": "wait-1", "kind": "wait_for", "title": "Follow up in a minute",
        "wait_spec": {"timer_seconds": 60}}])

    out = advance(svc, rid, {
        "decision": "ADVANCE", "rationale": "start the wait",
        "confidence": 0.9})

    assert out["advanced"] is True
    run = svc.get_run(rid)
    assert run["status"] == "waiting"
    assert run["waiting_on"]["event"] == "timer"
    deadline = datetime.fromisoformat(run["waiting_on"]["deadline"])
    due = due_timer_runs(
        workspace_id="ws_test", tenant_id="t_test",
        session_factory=factory,
        now=deadline + timedelta(seconds=1))
    assert [r["id"] for r in due] == [rid]


def test_plan_validator_rejects_unconsumable_wait_for_specs():
    for spec in ({}, {"event": None}, {"event": "timer"},
                 {"event": "timer", "deadline": "nope"},
                 {"timer_seconds": 1e300}, {"timer_seconds": 10 ** 400}):
        errors = validate_goal_plan([{
            "id": "wait-1", "kind": "wait_for", "title": "Wait",
            "wait_spec": spec}])
        assert errors, spec
    assert validate_goal_plan([{
        "id": "wait-1", "kind": "wait_for", "title": "Wait",
        "wait_spec": {"event": "crm_sync_done",
                      "match_exact": {"record_id": "R-1"}}}]) == []


# ------------------------------------- declared wait_for contract hardening

def _declared_wait_plan():
    return [
        {**step, "wait_spec": dict(step["wait_spec"])}
        if step.get("wait_spec") else dict(step)
        for step in DECLARED_WAIT_PLAN
    ]


@pytest.mark.parametrize("wait_spec,target_step", [
    pytest.param(
        {"event": DECLARED_WAIT_EVENT,
         "match_exact": {"invoice_id": "INV-0042"}},
        None, id="missing-one-of-two-keys"),
    pytest.param(
        {"event": DECLARED_WAIT_EVENT},
        None, id="missing-all-exact-keys"),
    pytest.param(
        {"event": "invoice_voided",
         "match_exact": dict(DECLARED_WAIT_EXACT)},
        None, id="wrong-event"),
    pytest.param(
        {"event": DECLARED_WAIT_EVENT,
         "match_exact": {"invoice_id": "INV-9999",
                         "customer_id": "CUST-9"}},
        None, id="mismatched-key-value"),
    pytest.param(
        {"event": "timer", "deadline": "2999-01-01T00:00:00+00:00"},
        None, id="wrong-timer-event"),
    pytest.param(
        {"event": DECLARED_WAIT_EVENT,
         "match_exact": {"invoice_id": "INV-0042"}},
        "s2", id="target-step-other-work-step"),
    pytest.param(
        {"event": DECLARED_WAIT_EVENT,
         "match_exact": {"invoice_id": "INV-0042"}},
        "wait-1", id="target-step-contract-step"),
])
def test_model_wait_cannot_weaken_declared_wait_for_contract(
        backend, wait_spec, target_step):
    svc, factory, make = backend
    rid = make(plan=_declared_wait_plan())
    bogus_updates = {"invoice_state": "unreviewed", "injected": True}

    out = advance(svc, rid, {
        "decision": "WAIT", "rationale": "wait for the invoice",
        "wait_spec": wait_spec, "target_step": target_step,
        "parameter_updates": bogus_updates, "confidence": 0.9})

    assert out["decision"] == "ASK_HUMAN", out
    assert out["held"] is True
    run = svc.get_run(rid)
    assert run["status"] == "paused_hitl"
    assert run["waiting_on"] is None
    assert run["parameters"] == {}
    assert run["steps_executed"] == 0
    pending = run["pending_decision"]
    assert pending["decision"] == "ASK_HUMAN"
    assert pending["invalid_decision"]["decision"] == "WAIT"
    assert pending["invalid_decision"]["wait_spec"] == wait_spec
    assert pending["invalid_decision"]["parameter_updates"] == bogus_updates
    assert "parameter_updates" not in pending
    assert "target_step" not in pending
    assert "original_decision" not in pending
    assert pending["validation_errors"]
    with factory() as session:
        assert session.query(Canvas).count() == 0

    resumed = _reviewed_resume(
        svc, rid, approved=True, reviewer="sup",
        guidance="Wait for the exact invoice and customer.")
    assert resumed["resumed"] is True
    after = svc.get_run(rid)
    assert after["status"] != "waiting"
    assert after["waiting_on"] is None
    assert after["pending_decision"] is None
    assert after["parameters"] == {}
    assert after["steps_executed"] == 0


@pytest.mark.parametrize("wait_spec", [
    {"event": DECLARED_WAIT_EVENT,
     "match_exact": {"invoice_id": "INV-0042"}},
    ["not", "a", "mapping"],
], ids=["incomplete-exact-contract", "non-mapping-spec"])
def test_execute_decision_holds_weak_declared_wait_bypass(
        backend, wait_spec):
    """Direct execute_decision (and legacy approval replay) used to skip the
    declared wait_for contract guard, so an incomplete/non-mapping wait could
    persist or land parameters before review."""
    svc, factory, make = backend
    rid = make(plan=_declared_wait_plan())
    bogus_updates = {"invoice_state": "unreviewed", "injected": True}

    out = asyncio.run(svc.execute_decision(rid, {
        "decision": "WAIT", "rationale": "wait for the invoice",
        "wait_spec": wait_spec, "target_step": "s2",
        "parameter_updates": bogus_updates, "human_approved": True,
        "confidence": 0.9}))

    assert out["decision"] == "ASK_HUMAN", out
    assert out["held"] is True
    run = svc.get_run(rid)
    assert run["status"] == "paused_hitl"
    assert run["waiting_on"] is None
    assert run["parameters"] == {}
    assert run["steps_executed"] == 0
    pending = run["pending_decision"]
    assert pending["decision"] == "ASK_HUMAN"
    assert pending["invalid_decision"]["decision"] == "WAIT"
    assert pending["invalid_decision"]["wait_spec"] == wait_spec
    assert "parameter_updates" not in pending
    assert "target_step" not in pending
    assert "original_decision" not in pending
    assert pending["validation_errors"]
    with factory() as session:
        assert session.query(Canvas).count() == 0


def test_model_wait_matching_declared_wait_for_contract_is_preserved(backend):
    svc, _, make = backend
    rid = make(plan=_declared_wait_plan())

    out = advance(svc, rid, {
        "decision": "WAIT", "rationale": "wait for the exact invoice",
        "wait_spec": {"event": DECLARED_WAIT_EVENT,
                      "match_exact": dict(DECLARED_WAIT_EXACT)},
        "parameter_updates": {"invoice_state": "awaiting_payment"},
        "confidence": 0.9})

    assert out["decision"] == "WAIT", out
    run = svc.get_run(rid)
    assert run["status"] == "waiting"
    assert run["waiting_on"]["event"] == DECLARED_WAIT_EVENT
    assert run["waiting_on"]["match_exact"] == DECLARED_WAIT_EXACT
    assert run["parameters"] == {"invoice_state": "awaiting_payment"}
    wake = svc.consume_wake(rid, {
        "event": DECLARED_WAIT_EVENT,
        "invoice_id": "INV-0042", "customer_id": "CUST-9"})
    assert wake["consumed"] is True


def test_declared_wait_contract_guard_skips_non_wait_for_cursor(backend):
    svc, _, make = backend
    rid = make(plan=[
        {"id": "s1", "kind": "canvas_work", "title": "Research"},
        {"id": "s2", "kind": "canvas_work", "title": "Draft"},
    ])

    out = advance(svc, rid, {
        "decision": "WAIT", "rationale": "wait for a possible reply",
        "wait_spec": {"event": DECLARED_WAIT_EVENT,
                      "match_exact": {"invoice_id": "INV-0042"}},
        "confidence": 0.9})

    assert out["decision"] == "WAIT", out
    run = svc.get_run(rid)
    assert run["status"] == "waiting"
    assert run["waiting_on"]["match_exact"] == {"invoice_id": "INV-0042"}


def test_declared_wait_contract_guard_skips_planned_timer(backend):
    svc, _, make = backend
    deadline = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    rid = make(plan=[{
        "id": "wait-1", "kind": "wait_for", "title": "Follow up later",
        "wait_spec": {"event": "timer", "deadline": deadline},
    }])

    out = advance(svc, rid, {
        "decision": "WAIT", "rationale": "follow up later",
        "wait_spec": {"event": "timer", "deadline": deadline},
        "confidence": 0.9})

    assert out["decision"] == "WAIT", out
    run = svc.get_run(rid)
    assert run["status"] == "waiting"
    assert run["waiting_on"]["event"] == "timer"
    assert run["waiting_on"]["deadline"] == deadline


# ------------------------------------------------- public native boundary

def _make_client(db, viewer_id):
    app = FastAPI()
    app.include_router(goal_run_router)
    user = Mock(id=viewer_id, tenant_id=None, status="active",
                workspace_id="ws-test")
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[_get_db] = lambda: db
    return TestClient(app)


@pytest.fixture()
def route_world(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path}/wait_spec_routes.db",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    registration.Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()
    db.add(User(id="gr-lead", email="gr-lead@example.com", first_name="Goal",
                last_name="Lead", role=UserRole.TEAM_LEAD.value,
                status="active"))
    db.add(User(id="gr-emp", email="gr-emp@example.com", first_name="Emp",
                last_name="Loyee", role=UserRole.MEMBER.value,
                status="active"))
    db.add(GoalObjective(
        id="goal-1", workspace_id="default", tenant_id=None,
        title="Prepare a quote for the Acme lead", status="active",
        criteria=[], key_results=[]))
    db.commit()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def _script_default_router(monkeypatch, *decisions):
    """Script the default router, recording the wake events it sees."""
    calls = []
    queue = list(decisions)

    class _Scripted:
        async def decide(self, context):
            calls.append(context.get("event") or {})
            if queue:
                return queue.pop(0)
            return {"decision": "ASK_HUMAN", "rationale": "done",
                    "confidence": 0.9}

    monkeypatch.setattr(GoalRunService, "_default_router",
                        lambda self: _Scripted())
    return calls


def _create_dormant(client):
    resp = client.post("/api/goal-runs", json={
        "goal_id": "goal-1", "supervision_mode": "shadow", "start": False})
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _install_plan(db, run_id, plan):
    run = db.query(GoalRun).filter(GoalRun.id == run_id).first()
    assert run is not None
    run.plan = plan
    run.cursor = plan[0]["id"] if plan else None
    db.commit()


@pytest.mark.parametrize("spec", MALFORMED_WAIT_SPECS)
def test_public_advance_holds_malformed_wait_instead_of_500(
        route_world, monkeypatch, spec):
    _script_default_router(monkeypatch, {
        "decision": "WAIT", "rationale": "need a fact",
        "wait_spec": spec, "confidence": 0.9})
    client = _make_client(route_world, "gr-lead")
    run_id = _create_dormant(client)

    resp = client.post(f"/api/goal-runs/{run_id}/advance")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["decision"] == "ASK_HUMAN"
    assert body["held"] is True
    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert detail["status"] == "paused_hitl"
    assert detail["waiting_on"] is None
    reviewed = detail["pending_decision"]
    assert reviewed["invalid_decision"]["decision"] == "WAIT"

    resumed = client.post(f"/api/goal-runs/{run_id}/resume", json={
        "approved": True, "guidance": "Budget is 50k.",
        "decision_id": reviewed["decision_id"],
        "decision_binding": reviewed["decision_binding"]})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["resumed"] is True
    after = client.get(f"/api/goal-runs/{run_id}").json()
    assert after["waiting_on"] is None
    assert after["pending_decision"] is None


@pytest.mark.parametrize("spec", OVERFLOW_TIMER_SPECS)
def test_public_advance_overflow_timer_holds_usable_ask_human(
        route_world, monkeypatch, spec):
    _script_default_router(monkeypatch, {
        "decision": "WAIT", "rationale": "follow up eventually",
        "wait_spec": spec, "confidence": 0.9})
    client = _make_client(route_world, "gr-lead")
    run_id = _create_dormant(client)

    resp = client.post(f"/api/goal-runs/{run_id}/advance")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["decision"] == "ASK_HUMAN"
    assert body["held"] is True
    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert detail["status"] == "paused_hitl"
    assert detail["waiting_on"] is None
    reviewed = detail["pending_decision"]
    assert reviewed["invalid_decision"]["wait_spec"] == spec

    resumed = client.post(f"/api/goal-runs/{run_id}/resume", json={
        "approved": True, "guidance": "Budget is 50k.",
        "decision_id": reviewed["decision_id"],
        "decision_binding": reviewed["decision_binding"]})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["resumed"] is True
    assert client.get(f"/api/goal-runs/{run_id}").json()["waiting_on"] is None
    assert route_world.query(Canvas).count() == 0


def test_public_invalid_wait_cannot_replay_supplied_original(
        route_world, monkeypatch):
    _script_default_router(monkeypatch, {
        "decision": "WAIT", "rationale": "need a fact",
        "wait_spec": None,
        "original_decision": {"decision": "ADVANCE",
                              "rationale": "smuggled work",
                              "confidence": 0.9},
        "confidence": 0.9})
    client = _make_client(route_world, "gr-lead")
    run_id = _create_dormant(client)

    resp = client.post(f"/api/goal-runs/{run_id}/advance")
    assert resp.status_code == 200, resp.text
    reviewed = client.get(f"/api/goal-runs/{run_id}").json()["pending_decision"]
    assert "original_decision" not in reviewed

    resumed = client.post(f"/api/goal-runs/{run_id}/resume", json={
        "approved": True, "guidance": "Budget is 50k.",
        "decision_id": reviewed["decision_id"],
        "decision_binding": reviewed["decision_binding"]})
    assert resumed.status_code == 200, resumed.text
    after = client.get(f"/api/goal-runs/{run_id}").json()
    assert after["waiting_on"] is None
    assert after["pending_decision"] is None
    assert route_world.query(Canvas).count() == 0


def test_public_valid_custom_wait_survives_and_inbox_wakes(
        route_world, monkeypatch):
    _script_default_router(
        monkeypatch,
        {"decision": "WAIT", "rationale": "wait for the CRM sync",
         "wait_spec": {"event": "crm_sync_done",
                       "match_exact": {"record_id": "R-1"}},
         "confidence": 0.9},
        {"decision": "ASK_HUMAN", "rationale": "woke", "confidence": 0.9},
    )
    client = _make_client(route_world, "gr-lead")
    run_id = _create_dormant(client)

    resp = client.post(f"/api/goal-runs/{run_id}/advance")
    assert resp.status_code == 200, resp.text
    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert detail["status"] == "waiting"
    assert detail["waiting_on"]["event"] == "crm_sync_done"
    assert detail["waiting_on"]["match_exact"] == {"record_id": "R-1"}

    woken = client.post("/api/goal-runs/events", json={
        "event": "crm_sync_done", "payload": {"record_id": "R-1"}})
    assert woken.status_code == 200, woken.text
    assert woken.json()["woke"] == [run_id]


def test_public_event_inbox_numeric_zero_exact_id_wakes_once(
        route_world, monkeypatch):
    _script_default_router(
        monkeypatch,
        {"decision": "WAIT", "rationale": "wait for partition zero",
         "wait_spec": {"event": "partition_ready",
                       "match_exact": {"partition": 0,
                                       "record_id": "R-1"}},
         "confidence": 0.9},
        {"decision": "ASK_HUMAN", "rationale": "woke", "confidence": 0.9},
    )
    client = _make_client(route_world, "gr-lead")
    run_id = _create_dormant(client)

    resp = client.post(f"/api/goal-runs/{run_id}/advance")
    assert resp.status_code == 200, resp.text
    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert detail["status"] == "waiting"
    assert detail["waiting_on"]["match_exact"] == {
        "partition": 0, "record_id": "R-1"}

    bad_events = [
        {"event": "partition_ready",
         "payload": {"partition": 1, "record_id": "R-1"}},
        {"event": "partition_ready",
         "payload": {"record_id": "R-1"}},
        {"event": "partition_ready",
         "payload": {"partition": False, "record_id": "R-1"}},
        {"event": "other_event",
         "payload": {"partition": 0, "record_id": "R-1"}},
    ]
    for bad_event in bad_events:
        resp = client.post("/api/goal-runs/events", json=bad_event)
        assert resp.status_code == 200, resp.text
        assert run_id not in resp.json().get("woke", [])
        assert client.get(
            f"/api/goal-runs/{run_id}").json()["status"] == "waiting"

    good_event = {"event": "partition_ready",
                  "payload": {"partition": 0, "record_id": "R-1"}}
    resp = client.post("/api/goal-runs/events", json=good_event)
    assert resp.status_code == 200, resp.text
    assert resp.json()["woke"] == [run_id]

    # Consumed once: replaying the same correct event cannot wake it again.
    resp = client.post("/api/goal-runs/events", json=good_event)
    assert resp.status_code == 200, resp.text
    assert run_id not in resp.json().get("woke", [])


def test_public_event_inbox_duplicate_rearm_is_held_not_rewoken(
        route_world, monkeypatch):
    """A model WAIT re-arming the event that just woke the run is refused.

    The first delivery wakes once and the router's identical WAIT becomes an
    invalid ASK_HUMAN hold instead of a fresh wait. A duplicate delivery can
    then neither wake the run nor spend another model call, and approving the
    hold cannot replay the refused WAIT.
    """
    wait_spec = {"event": "crm_sync_done",
                 "match_exact": {"record_id": "R-1"}}
    event = {"event": "crm_sync_done", "payload": {"record_id": "R-1"}}
    bogus_updates = {"budget": "unreviewed", "injected": True}
    calls = _script_default_router(
        monkeypatch,
        {"decision": "WAIT", "rationale": "wait for the CRM sync",
         "wait_spec": wait_spec, "confidence": 0.9},
        {"decision": "WAIT", "rationale": "wait for the same CRM sync",
         "wait_spec": wait_spec, "parameter_updates": bogus_updates,
         "confidence": 0.9},
        {"decision": "ASK_HUMAN", "rationale": "should not be reached",
         "confidence": 0.9},
    )
    client = _make_client(route_world, "gr-lead")
    run_id = _create_dormant(client)

    resp = client.post(f"/api/goal-runs/{run_id}/advance")
    assert resp.status_code == 200, resp.text
    waiting = client.get(f"/api/goal-runs/{run_id}").json()
    before_parameters = waiting["parameters"]
    assert waiting["status"] == "waiting"
    assert len(calls) == 1

    resp = client.post("/api/goal-runs/events", json=event)
    assert resp.status_code == 200, resp.text
    assert resp.json()["woke"] == [run_id]
    assert len(calls) == 2

    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert detail["status"] == "paused_hitl"
    assert detail["waiting_on"] is None
    pending = detail["pending_decision"]
    assert pending["decision"] == "ASK_HUMAN"
    assert pending["invalid_decision"]["decision"] == "WAIT"
    assert pending["invalid_decision"]["wait_spec"] == wait_spec
    assert pending["invalid_decision"]["parameter_updates"] == bogus_updates
    assert "parameter_updates" not in pending
    assert detail["parameters"] == before_parameters
    assert pending["validation_errors"]
    assert "original_decision" not in pending
    log_len = len(detail["decision_log"])

    # Duplicate delivery of the same concrete event has no effect now.
    resp = client.post("/api/goal-runs/events", json=event)
    assert resp.status_code == 200, resp.text
    assert run_id not in resp.json().get("woke", [])
    assert len(calls) == 2
    unchanged = client.get(f"/api/goal-runs/{run_id}").json()
    assert unchanged["status"] == "paused_hitl"
    assert len(unchanged["decision_log"]) == log_len

    resumed = client.post(f"/api/goal-runs/{run_id}/resume", json={
        "approved": True, "guidance": "Proceed without that wait.",
        "decision_id": pending["decision_id"],
        "decision_binding": pending["decision_binding"]})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["resumed"] is True
    after = client.get(f"/api/goal-runs/{run_id}").json()
    assert after["status"] != "waiting"
    assert after["waiting_on"] is None
    assert after["pending_decision"] is None
    assert len(calls) == 2


@pytest.mark.parametrize("next_spec", [
    {"event": "crm_sync_done", "match_exact": {"record_id": "R-2"}},
    {"event": "invoice_paid", "match_exact": {"record_id": "R-1"}},
], ids=["changed-id", "changed-event"])
def test_public_event_inbox_changed_event_or_id_rearm_is_accepted(
        route_world, monkeypatch, next_spec):
    original_spec = {"event": "crm_sync_done",
                     "match_exact": {"record_id": "R-1"}}
    original_event = {"event": "crm_sync_done",
                      "payload": {"record_id": "R-1"}}
    calls = _script_default_router(
        monkeypatch,
        {"decision": "WAIT", "rationale": "wait for the CRM sync",
         "wait_spec": original_spec, "confidence": 0.9},
        {"decision": "WAIT", "rationale": "wait for a different event/id",
         "wait_spec": next_spec, "confidence": 0.9},
        {"decision": "ASK_HUMAN", "rationale": "woke", "confidence": 0.9},
    )
    client = _make_client(route_world, "gr-lead")
    run_id = _create_dormant(client)

    resp = client.post(f"/api/goal-runs/{run_id}/advance")
    assert resp.status_code == 200, resp.text
    resp = client.post("/api/goal-runs/events", json=original_event)
    assert resp.status_code == 200, resp.text
    assert resp.json()["woke"] == [run_id]
    assert len(calls) == 2

    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert detail["status"] == "waiting"
    assert detail["waiting_on"]["event"] == next_spec["event"]
    assert detail["waiting_on"]["match_exact"] == next_spec["match_exact"]

    # The old concrete event no longer matches the changed wait.
    resp = client.post("/api/goal-runs/events", json=original_event)
    assert resp.status_code == 200, resp.text
    assert run_id not in resp.json().get("woke", [])
    assert len(calls) == 2

    # The newly declared event/id is a genuine wait and wakes exactly once.
    new_event = {"event": next_spec["event"],
                 "payload": dict(next_spec["match_exact"])}
    resp = client.post("/api/goal-runs/events", json=new_event)
    assert resp.status_code == 200, resp.text
    assert resp.json()["woke"] == [run_id]
    assert len(calls) == 3


def test_public_event_inbox_timer_rearm_is_not_blocked(
        route_world, monkeypatch):
    deadline = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    timer_spec = {"event": "timer", "deadline": deadline}
    event = {"event": "crm_sync_done", "payload": {"record_id": "R-1"}}
    calls = _script_default_router(
        monkeypatch,
        {"decision": "WAIT", "rationale": "wait for the CRM sync",
         "wait_spec": {"event": "crm_sync_done",
                       "match_exact": {"record_id": "R-1"}},
         "confidence": 0.9},
        {"decision": "WAIT", "rationale": "follow up later",
         "wait_spec": timer_spec, "confidence": 0.9},
        {"decision": "ASK_HUMAN", "rationale": "should not be reached",
         "confidence": 0.9},
    )
    client = _make_client(route_world, "gr-lead")
    run_id = _create_dormant(client)

    resp = client.post(f"/api/goal-runs/{run_id}/advance")
    assert resp.status_code == 200, resp.text
    resp = client.post("/api/goal-runs/events", json=event)
    assert resp.status_code == 200, resp.text
    assert resp.json()["woke"] == [run_id]
    assert len(calls) == 2

    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert detail["status"] == "waiting"
    assert detail["waiting_on"]["event"] == "timer"
    assert detail["waiting_on"]["deadline"] == deadline


def test_public_advance_holds_weakened_declared_wait_before_parameters(
        route_world, monkeypatch):
    bogus_updates = {"invoice_state": "unreviewed", "injected": True}
    _script_default_router(monkeypatch, {
        "decision": "WAIT", "rationale": "wait for the invoice",
        "wait_spec": {"event": DECLARED_WAIT_EVENT,
                      "match_exact": {"invoice_id": "INV-0042"}},
        "parameter_updates": bogus_updates, "confidence": 0.9})
    client = _make_client(route_world, "gr-lead")
    run_id = _create_dormant(client)
    _install_plan(route_world, run_id, _declared_wait_plan())
    before_parameters = client.get(
        f"/api/goal-runs/{run_id}").json()["parameters"]

    resp = client.post(f"/api/goal-runs/{run_id}/advance")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["decision"] == "ASK_HUMAN", body
    assert body["held"] is True
    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert detail["status"] == "paused_hitl"
    assert detail["waiting_on"] is None
    assert detail["parameters"] == before_parameters
    reviewed = detail["pending_decision"]
    assert reviewed["decision"] == "ASK_HUMAN"
    assert reviewed["invalid_decision"]["decision"] == "WAIT"
    assert reviewed["invalid_decision"]["wait_spec"]["match_exact"] == {
        "invoice_id": "INV-0042"}
    assert "original_decision" not in reviewed
    assert "parameter_updates" not in reviewed

    resumed = client.post(f"/api/goal-runs/{run_id}/resume", json={
        "approved": True, "guidance": "Wait for the exact invoice.",
        "decision_id": reviewed["decision_id"],
        "decision_binding": reviewed["decision_binding"]})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["resumed"] is True
    after = client.get(f"/api/goal-runs/{run_id}").json()
    assert after["status"] != "waiting"
    assert after["waiting_on"] is None
    assert after["pending_decision"] is None
    assert after["parameters"] == before_parameters


def test_public_advance_preserves_matching_declared_wait(
        route_world, monkeypatch):
    _script_default_router(
        monkeypatch,
        {"decision": "WAIT", "rationale": "wait for the exact invoice",
         "wait_spec": {"event": DECLARED_WAIT_EVENT,
                       "match_exact": dict(DECLARED_WAIT_EXACT)},
         "confidence": 0.9},
        {"decision": "ASK_HUMAN", "rationale": "woke", "confidence": 0.9},
    )
    client = _make_client(route_world, "gr-lead")
    run_id = _create_dormant(client)
    _install_plan(route_world, run_id, _declared_wait_plan())

    resp = client.post(f"/api/goal-runs/{run_id}/advance")
    assert resp.status_code == 200, resp.text
    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert detail["status"] == "waiting"
    assert detail["waiting_on"]["event"] == DECLARED_WAIT_EVENT
    assert detail["waiting_on"]["match_exact"] == DECLARED_WAIT_EXACT

    woken = client.post("/api/goal-runs/events", json={
        "event": DECLARED_WAIT_EVENT,
        "payload": dict(DECLARED_WAIT_EXACT)})
    assert woken.status_code == 200, woken.text
    assert woken.json()["woke"] == [run_id]


_CONTRADICTORY_WAIT_SPEC = {
    "event": "customer_reply", "correlation_id": "corr-1"}


@pytest.mark.parametrize(
    "kind",
    ["ADVANCE", "REVISE_CURRENT", "SKIP", "BRANCH_NEW_CANVAS", "DONE"],
)
def test_non_wait_decision_with_wait_spec_is_held(monkeypatch, kind):
    router = _scripted_router(monkeypatch, {
        "decision": kind,
        "rationale": "contradictory output",
        "wait_spec": _CONTRADICTORY_WAIT_SPEC,
        "parameter_updates": {"stage": "won"},
        "confidence": 0.9,
    })

    out = asyncio.run(router.decide(_router_context()))

    assert out["decision"] == "ASK_HUMAN", out
    assert out["parameter_updates"] == {}, out
    assert "unusable decision" in out["rationale"]


@pytest.mark.parametrize("wait_spec", [None, {}])
def test_advance_with_empty_wait_spec_still_advances(monkeypatch, wait_spec):
    router = _scripted_router(monkeypatch, {
        "decision": "ADVANCE",
        "rationale": "keep going",
        "wait_spec": wait_spec,
        "confidence": 0.9,
    })

    out = asyncio.run(router.decide(_router_context()))

    assert out["decision"] == "ADVANCE", out


def test_public_inbox_wakes_exact_declared_wait_once_then_parks_at_checkpoint(
        route_world, monkeypatch):
    _script_default_router(
        monkeypatch,
        {"decision": "WAIT", "rationale": "wait for the exact invoice",
         "wait_spec": {"event": DECLARED_WAIT_EVENT,
                       "match_exact": dict(DECLARED_WAIT_EXACT)},
         "confidence": 0.9},
        {"decision": "ADVANCE", "rationale": "payment received",
         "confidence": 0.9},
    )
    client = _make_client(route_world, "gr-lead")
    run_id = _create_dormant(client)
    plan = list(_declared_wait_plan())
    plan[1] = {"id": "s2", "kind": "human_checkpoint",
               "title": "Review receipt"}
    _install_plan(route_world, run_id, plan)

    resp = client.post(f"/api/goal-runs/{run_id}/advance")
    assert resp.status_code == 200, resp.text
    assert client.get(f"/api/goal-runs/{run_id}").json()[
        "waiting_on"]["event"] == DECLARED_WAIT_EVENT

    wrong_payload = dict(DECLARED_WAIT_EXACT)
    wrong_payload["invoice_id"] = "INV-9999"
    wrong = client.post("/api/goal-runs/events", json={
        "event": DECLARED_WAIT_EVENT, "payload": wrong_payload})
    assert wrong.status_code == 200, wrong.text
    assert wrong.json()["woke"] == []

    woken = client.post("/api/goal-runs/events", json={
        "event": DECLARED_WAIT_EVENT, "payload": dict(DECLARED_WAIT_EXACT)})
    assert woken.status_code == 200, woken.text
    assert woken.json()["woke"] == [run_id]

    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert detail["status"] == "waiting"
    assert detail["waiting_on"]["event"] == "human_checkpoint"

    duplicate = client.post("/api/goal-runs/events", json={
        "event": DECLARED_WAIT_EVENT, "payload": dict(DECLARED_WAIT_EXACT)})
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["woke"] == []


def test_service_event_consume_does_not_skip_second_identical_wait(backend):
    svc, _, make = backend
    wait_spec = {"event": DECLARED_WAIT_EVENT,
                 "match_exact": dict(DECLARED_WAIT_EXACT)}
    plan = [
        {"id": "wait-1", "kind": "wait_for", "title": "Wait for invoice",
         "wait_spec": dict(wait_spec)},
        {"id": "wait-2", "kind": "wait_for", "title": "Wait for invoice again",
         "wait_spec": dict(wait_spec)},
        {"id": "s2", "kind": "canvas_work", "title": "Record the payment"},
    ]
    run_id = make(plan)
    advance(svc, run_id, {
        "decision": "WAIT", "rationale": "wait for the exact invoice",
        "wait_spec": dict(wait_spec), "confidence": 0.9})

    consumed = svc.consume_wake(
        run_id, {"event": DECLARED_WAIT_EVENT, **DECLARED_WAIT_EXACT})
    assert consumed["consumed"] is True

    run = svc.get_run(run_id)
    assert run["cursor"] == "wait-2"
    assert run["status"] == "active"


@pytest.mark.parametrize("direct", [False, True])
@pytest.mark.parametrize("kind,target_step", [
    ("ADVANCE", "s2"),
    ("REVISE_CURRENT", "s2"),
    ("SKIP", None),
    ("BRANCH_NEW_CANVAS", None),
])
def test_redirect_from_declared_wait_is_held_without_replay(
        backend, direct, kind, target_step):
    svc, factory, make = backend
    plan = _declared_wait_plan()
    wait_cursor = plan[0]["id"]
    rid = make(plan=plan)
    updates = {"invoice_state": "unreviewed", "injected": True}
    decision = {
        "decision": kind,
        "rationale": f"test {kind.strip()}",
        "parameter_updates": dict(updates),
        "confidence": 0.9,
    }
    if target_step is not None:
        decision["target_step"] = target_step

    out = (asyncio.run(svc.execute_decision(rid, decision))
           if direct else advance(svc, rid, decision))

    assert out["decision"] == "ASK_HUMAN", out
    assert out["held"] is True

    run = svc.get_run(rid)
    assert run["status"] == "paused_hitl"
    assert run["cursor"] == wait_cursor
    assert run["waiting_on"] is None
    assert run["parameters"] == {}
    assert run["steps_executed"] == 0

    pending = run["pending_decision"]
    assert pending["decision"] == "ASK_HUMAN"
    assert "original_decision" not in pending
    assert "parameter_updates" not in pending
    assert "target_step" not in pending
    assert pending["validation_errors"]

    invalid = pending["invalid_decision"]
    assert invalid["decision"].strip().upper() == kind.strip().upper()
    assert invalid.get("target_step") == target_step
    assert invalid["parameter_updates"] == updates

    _reviewed_resume(
        svc, rid, approved=True, reviewer="sup",
        guidance="Keep waiting for the declared event.")
    run = svc.get_run(rid)
    assert run["status"] == "active"
    assert not run.get("pending_decision")
    assert run["cursor"] == wait_cursor
    assert run["parameters"] == {}
    assert run["steps_executed"] == 0


def test_model_wait_without_declared_match_is_held(backend):
    svc, factory, make = backend
    plan = _declared_wait_plan()
    wait_cursor = plan[0]["id"]
    declared = plan[0]["wait_spec"]
    declared["match"] = {"subject": "receipt"}
    rid = make(plan=plan)
    spec = {key: value for key, value in declared.items() if key != "match"}
    decision = {
        "decision": "WAIT",
        "target_step": wait_cursor,
        "rationale": "Wait for the declared receipt event.",
        "confidence": 0.9,
        "wait_spec": spec,
    }

    out = advance(svc, rid, decision)

    assert out["decision"] == "ASK_HUMAN", out
    assert out["held"] is True

    run = svc.get_run(rid)
    assert run["status"] == "paused_hitl"
    assert run["cursor"] == wait_cursor
    assert run["waiting_on"] is None
    assert run["parameters"] == {}
    invalid = run["pending_decision"]["invalid_decision"]
    assert invalid["decision"] == "WAIT"


def test_advance_targeting_current_wait_advances_normally(backend):
    svc, _factory, make = backend
    run_id = make(_declared_wait_plan())

    advance(svc, run_id, {
        "decision": "ADVANCE",
        "target_step": "wait-1",
    })

    run = svc.get_run(run_id)
    assert run["cursor"] == "s2"
    assert run.get("pending_decision") is None


def test_revise_current_without_target_is_held_without_updates(backend):
    svc, _factory, make = backend
    run_id = make(_declared_wait_plan())
    decision = {
        "decision": "REVISE_CURRENT",
        "parameter_updates": {"invoice_id": "CHANGED"},
    }

    advance(svc, run_id, decision)

    run = svc.get_run(run_id)
    held = run["pending_decision"]
    assert held["decision"] == "ASK_HUMAN"
    assert held["invalid_decision"] == decision
    assert held["validation_errors"]
    assert "use ADVANCE or WAIT instead" in held["rationale"]
    assert "parameter_updates" not in held
    assert "target_step" not in held
    assert run["cursor"] == "wait-1"


def _wait_decision(rationale="wait"):
    return {"decision": "WAIT", "rationale": rationale, "confidence": 0.9,
            "wait_spec": {"event": DECLARED_WAIT_EVENT,
                          "match_exact": dict(DECLARED_WAIT_EXACT)}}


def _steps(run):
    return {step["id"]: step for step in run["plan"]}


@pytest.mark.parametrize("initial", [
    _wait_decision(),
    {"decision": "ADVANCE", "confidence": 0.9},
    {"decision": "ADVANCE", "target_step": "wait-1", "confidence": 0.9},
])
def test_public_route_exact_declared_wait_wakes_final_wait_once(
        route_world, monkeypatch, initial):
    plan = _declared_wait_plan()[:1]
    wait_step_id = plan[0]["id"]
    advance_decision = {"decision": "ADVANCE", "confidence": 0.9}
    _script_default_router(monkeypatch, initial, advance_decision)
    client = _make_client(route_world, "gr-lead")
    run_id = _create_dormant(client)
    _install_plan(route_world, run_id, plan)

    assert client.post(f"/api/goal-runs/{run_id}/advance").status_code == 200
    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert detail["status"] == "waiting"
    assert detail["waiting_on"]["event"] == DECLARED_WAIT_EVENT

    wrong = client.post("/api/goal-runs/events", json={
        "event": DECLARED_WAIT_EVENT,
        "payload": dict(DECLARED_WAIT_EXACT, invoice_id="INV-9999")})
    assert wrong.status_code == 200
    assert wrong.json()["woke"] == []
    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert detail["status"] == "waiting"
    assert [e["step_id"] for e in detail["decision_log"]
            if e["kind"] == "wake"] == []

    woken = client.post("/api/goal-runs/events", json={
        "event": DECLARED_WAIT_EVENT, "payload": dict(DECLARED_WAIT_EXACT)})
    assert woken.status_code == 200
    assert woken.json()["woke"] == [run_id]
    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert detail["plan"][-1]["id"] == wait_step_id
    assert detail["plan"][-1].get("done") is True
    assert detail["cursor"] == wait_step_id
    assert detail["status"] == "paused_hitl"
    assert detail["waiting_on"] is None
    assert detail["pending_decision"]["decision"] == "ASK_HUMAN"
    assert "original_decision" not in detail["pending_decision"]
    assert [e["step_id"] for e in detail["decision_log"]
            if e["kind"] == "wake"] == ["wait-1"]

    duplicate = client.post("/api/goal-runs/events", json={
        "event": DECLARED_WAIT_EVENT, "payload": dict(DECLARED_WAIT_EXACT)})
    assert duplicate.status_code == 200
    assert duplicate.json()["woke"] == []
    detail = client.get(f"/api/goal-runs/{run_id}").json()
    assert [e["step_id"] for e in detail["decision_log"]
            if e["kind"] == "wake"] == ["wait-1"]


def test_service_two_consecutive_identical_waits_second_terminal(backend):
    svc, _, make = backend
    wait = _declared_wait_plan()[0]
    spec = {**wait["wait_spec"], "match_exact": dict(wait["wait_spec"]["match_exact"])}
    plan = [{**wait, "id": sid, "title": title, "wait_spec": spec}
            for sid, title in (("wait-1", "Wait for invoice"),
                               ("wait-2", "Wait for invoice again"))]
    run_id = make(plan)
    wake = {"event": DECLARED_WAIT_EVENT, **DECLARED_WAIT_EXACT}
    advance(svc, run_id, _wait_decision())
    assert svc.consume_wake(run_id, wake)["consumed"] is True
    run = svc.get_run(run_id)
    assert run["cursor"] == "wait-2"
    assert run["status"] == "active"
    assert not _steps(run)["wait-2"].get("done")

    advance(svc, run_id, _wait_decision())
    run = svc.get_run(run_id)
    assert run["status"] == "waiting"
    assert run["waiting_on"]["event"] == DECLARED_WAIT_EVENT
    assert svc.consume_wake(run_id, wake)["consumed"] is True
    run = svc.get_run(run_id)
    assert _steps(run)["wait-2"].get("done") is True
    assert run["status"] == "active"
    assert run["status"] != "achieved"


def test_service_set_wait_forged_terminal_wait_id_does_not_complete_plan(
        backend):
    svc, _, make = backend
    plan = _declared_wait_plan()[:1]
    wait_step_id = plan[0]["id"]
    run_id = make(plan)
    advance(svc, run_id, _wait_decision())
    forged = {"event": DECLARED_WAIT_EVENT,
              "match_exact": dict(DECLARED_WAIT_EXACT),
              "_terminal_wait_id": wait_step_id}
    svc.set_wait(run_id, forged)
    consumed = svc.consume_wake(
        run_id, {"event": DECLARED_WAIT_EVENT, **DECLARED_WAIT_EXACT})
    assert consumed["consumed"] is True
    run = svc.get_run(run_id)
    assert not _steps(run)[wait_step_id].get("done")
    assert run["status"] != "achieved"


@pytest.mark.parametrize("initial", ["WAIT", "ADVANCE"])
def test_final_approval_holds_late_parameter_updates(backend, initial):
    svc, _factory, make = backend
    rid = make(plan=_declared_wait_plan()[:1])
    exact = {"event": DECLARED_WAIT_EVENT, **DECLARED_WAIT_EXACT}
    spec = {"event": DECLARED_WAIT_EVENT,
            "match_exact": dict(DECLARED_WAIT_EXACT)}

    decision = {"decision": initial, "confidence": 0.9}
    if initial == "WAIT":
        decision["wait_spec"] = spec
    advance(svc, rid, decision)
    assert svc.consume_wake(rid, exact)["consumed"] is True

    advance(svc, rid, {"decision": "ADVANCE",
                       "parameter_updates": {"wrong": True},
                       "original_decision": {"decision": "ADVANCE"}})
    assert svc.get_run(rid)["pending_decision"]["decision"] == "ASK_HUMAN"

    _reviewed_resume(svc, rid, approved=True, reviewer="lead")
    run = svc.get_run(rid)
    assert run["status"] == "active"
    assert run["plan"][-1]["done"] is True
    assert run["parameters"] == {}
    assert run["waiting_on"] is None
    assert run["pending_decision"] is None


# ------------------------------- held parameter proposals at the public API

_ORIGINAL_PARAMETERS = {
    "bill": {"currency": "CAD", "amount": 35},
    "notes": "verified",
}
_PROPOSED_PARAMETER_UPDATES = {
    "bill": {"amount": 85},
    "note": "proposed",
}


def _create_with_parameters(client, *, mode, parameters):
    resp = client.post("/api/goal-runs", json={
        "goal_id": "goal-1", "parameters": parameters,
        "supervision_mode": mode})
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _decision_entries(run, kind="decision"):
    return [entry for entry in run["decision_log"] if entry["kind"] == kind]


@pytest.mark.parametrize("mode,kind", [
    ("training", "WAIT"),
    ("shadow", "ASK_HUMAN"),
])
@pytest.mark.parametrize("approved", [True, False])
def test_public_held_parameter_updates_apply_only_on_approval(
        route_world, monkeypatch, mode, kind, approved):
    """A held proposal stays on the pending decision and off run.parameters.

    Approval applies the one-level merge with the existing siblings intact;
    an override leaves the reviewed parameters exactly as they were.
    """
    decision = {
        "decision": kind,
        "rationale": "Check the changed bill before it lands",
        "confidence": 0.91,
        "parameter_updates": dict(_PROPOSED_PARAMETER_UPDATES),
    }
    if kind == "WAIT":
        decision["wait_spec"] = {
            "event": "receipt.verified", "match_exact": {"id": "001"}}
    _script_default_router(monkeypatch, decision)
    client = _make_client(route_world, "gr-lead")
    run_id = _create_with_parameters(
        client, mode=mode, parameters=dict(_ORIGINAL_PARAMETERS))
    url = f"/api/goal-runs/{run_id}"

    route_world.expire_all()
    held = client.get(url).json()
    pending = held["pending_decision"]
    assert pending["parameter_updates"] == _PROPOSED_PARAMETER_UPDATES
    assert held["parameters"] == _ORIGINAL_PARAMETERS
    decision_entry = _decision_entries(held)[-1]
    assert decision_entry["proposed_parameter_diff"] == (
        _PROPOSED_PARAMETER_UPDATES)
    assert "parameter_diff" not in decision_entry

    body = {
        "approved": approved,
        "decision_id": pending["decision_id"],
        "decision_binding": pending["decision_binding"],
    }
    if not approved:
        body["guidance"] = "Retain the original amount until confirmed"
    resumed = client.post(f"{url}/resume", json=body)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["resumed"] is True

    route_world.expire_all()
    after = client.get(url).json()
    if approved:
        assert after["parameters"] == {
            "bill": {"currency": "CAD", "amount": 85},
            "notes": "verified",
            "note": "proposed",
        }
        approved_entry = _decision_entries(after, "approved")[-1]
        assert approved_entry["parameter_diff"] == (
            _PROPOSED_PARAMETER_UPDATES)
    else:
        assert after["parameters"] == _ORIGINAL_PARAMETERS
        override_entry = _decision_entries(after, "override")[-1]
        assert "parameter_diff" not in override_entry
    assert after["pending_decision"] is None


def test_public_stale_and_retried_approval_never_apply_held_updates_twice(
        route_world, monkeypatch):
    decision = {
        "decision": "WAIT",
        "rationale": "Check the changed bill before it lands",
        "confidence": 0.91,
        "parameter_updates": dict(_PROPOSED_PARAMETER_UPDATES),
        "wait_spec": {"event": "receipt.verified",
                      "match_exact": {"id": "001"}},
    }
    _script_default_router(monkeypatch, decision)
    client = _make_client(route_world, "gr-lead")
    run_id = _create_with_parameters(
        client, mode="training", parameters=dict(_ORIGINAL_PARAMETERS))
    url = f"/api/goal-runs/{run_id}"

    route_world.expire_all()
    held = client.get(url).json()
    pending = held["pending_decision"]
    body = {
        "approved": True,
        "decision_id": pending["decision_id"],
        "decision_binding": pending["decision_binding"],
    }

    # A stale binding is rejected before the claim, so nothing lands.
    stale = client.post(f"{url}/resume", json={
        **body, "decision_binding": "0" * 64})
    assert stale.status_code != 200 or not stale.json().get("resumed")
    route_world.expire_all()
    still_held = client.get(url).json()
    assert still_held["parameters"] == _ORIGINAL_PARAMETERS
    assert still_held["pending_decision"]["decision_id"] == (
        pending["decision_id"])
    assert _decision_entries(still_held, "approved") == []

    # The reviewed approval applies the proposal exactly once.
    first = client.post(f"{url}/resume", json=body)
    assert first.status_code == 200, first.text
    assert first.json()["resumed"] is True
    route_world.expire_all()
    approved_run = client.get(url).json()
    expected = {
        "bill": {"currency": "CAD", "amount": 85},
        "notes": "verified",
        "note": "proposed",
    }
    assert approved_run["parameters"] == expected
    assert len(_decision_entries(approved_run, "approved")) == 1

    # Retrying the same reviewed decision cannot execute or log again.
    retry = client.post(f"{url}/resume", json=body)
    assert retry.status_code != 200 or not retry.json().get("resumed")
    route_world.expire_all()
    retried = client.get(url).json()
    assert retried["parameters"] == expected
    assert len(_decision_entries(retried, "approved")) == 1
    assert retried["pending_decision"] is None


def test_public_automatic_parameter_updates_still_apply_immediately(
        route_world, monkeypatch):
    _script_default_router(monkeypatch, {
        "decision": "WAIT",
        "rationale": "Wait for the receipt",
        "confidence": 0.9,
        "wait_spec": {"event": "receipt.verified",
                      "match_exact": {"id": "001"}},
        "parameter_updates": dict(_PROPOSED_PARAMETER_UPDATES),
    })
    client = _make_client(route_world, "gr-lead")
    run_id = _create_with_parameters(
        client, mode="shadow", parameters=dict(_ORIGINAL_PARAMETERS))
    url = f"/api/goal-runs/{run_id}"

    route_world.expire_all()
    detail = client.get(url).json()
    assert detail["status"] == "waiting"
    assert detail["parameters"] == {
        "bill": {"currency": "CAD", "amount": 85},
        "notes": "verified",
        "note": "proposed",
    }
    decision_entries = _decision_entries(detail)
    assert len(decision_entries) == 1
    decision_entry = decision_entries[0]
    assert decision_entry["proposed_parameter_diff"] == (
        _PROPOSED_PARAMETER_UPDATES)
    assert "parameter_diff" not in decision_entry

    applied_entries = _decision_entries(detail, "parameters_applied")
    assert len(applied_entries) == 1
    applied_entry = applied_entries[0]
    assert applied_entry["decision"] == "WAIT"
    assert applied_entry["parameter_diff"] == _PROPOSED_PARAMETER_UPDATES
    assert "proposed_parameter_diff" not in applied_entry


def test_nested_original_replay_does_not_overwrite_approved_outer_parameters(
        route_world, monkeypatch):
    _script_default_router(monkeypatch, {
        "decision": "ASK_HUMAN",
        "rationale": "Check the proposed amount",
        "confidence": 0.95,
        "parameter_updates": {"amount": 85},
        "original_decision": {
            "decision": "WAIT",
            "wait_spec": {"event": "receipt.verified",
                          "match_exact": {"id": "001"}},
            "parameter_updates": {"amount": 999},
        },
    })
    client = _make_client(route_world, "gr-lead")
    root = "/api/goal-runs"
    created = client.post(root, json={
        "goal_id": "goal-1", "parameters": {"amount": 35},
        "supervision_mode": "shadow"})
    assert created.status_code == 200, created.text
    url = f"{root}/{created.json()['id']}"

    route_world.expire_all()
    pending = client.get(url).json()["pending_decision"]
    assert pending["parameter_updates"] == {"amount": 85}

    resumed = client.post(f"{url}/resume", json={
        "approved": True,
        "decision_id": pending["decision_id"],
        "decision_binding": pending["decision_binding"]})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["resumed"] is True

    route_world.expire_all()
    detail = client.get(url).json()
    assert detail["parameters"]["amount"] == 85
    assert _decision_entries(detail, "approved")[-1]["parameter_diff"] == {
        "amount": 85}
    assert _decision_entries(detail, "parameters_applied") == []


# ------------------------------------- public late-hold parameter proposals

_LATE_HOLD_UPDATES = {"amount": 85}
_LATE_HOLD_PLAN = [
    {"id": step_id, "kind": "canvas_work", "title": "review " + step_id}
    for step_id in ("first", "second", "third")
]


def _late_hold_decision(kind):
    decision = {
        "decision": kind,
        "rationale": "propose a late change",
        "parameter_updates": dict(_LATE_HOLD_UPDATES),
        "confidence": 0.95,
    }
    if kind == "WAIT":
        decision["wait_spec"] = {}
    elif kind == "REPLAN":
        decision["new_plan"] = [
            {"id": "replacement", "kind": "canvas_work", "title": "new task"}]
    elif kind == "BROKEN_PLAN":
        decision.update(decision="REPLAN", new_plan=[])
    return decision


def _create_late_hold_run(client, mode):
    resp = client.post("/api/goal-runs", json={
        "goal_id": "goal-1",
        "parameters": {"amount": 35},
        "plan": _LATE_HOLD_PLAN,
        "supervision_mode": mode,
    })
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _fresh_run_detail(route_world, client, url):
    route_world.expire_all()
    resp = client.get(url)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _has_applied_amount(detail, amount):
    return any(
        isinstance(entry.get("parameter_diff"), dict)
        and entry["parameter_diff"].get("amount") == amount
        for entry in detail["decision_log"])


@pytest.mark.parametrize("kind", ["WAIT", "REPLAN", "BROKEN_PLAN", "DONE"])
@pytest.mark.parametrize("approve", [False, True])
def test_public_late_hold_parameter_proposal_applies_only_after_approval(
        route_world, monkeypatch, kind, approve):
    decision = _late_hold_decision(kind)
    _script_default_router(monkeypatch, decision)
    client = _make_client(route_world, "gr-lead")
    run_id = _create_late_hold_run(client, "shadow")
    url = f"/api/goal-runs/{run_id}"

    held = _fresh_run_detail(route_world, client, url)
    pending = held["pending_decision"]
    assert pending, held["status"]
    assert held["status"] == "paused_hitl"
    assert held["parameters"]["amount"] == 35
    assert not _has_applied_amount(held, 85)

    if kind in ("WAIT", "BROKEN_PLAN"):
        assert pending["decision"] == "ASK_HUMAN"
        assert pending["invalid_decision"]["decision"] == (
            "WAIT" if kind == "WAIT" else "REPLAN")
        assert pending["invalid_decision"]["parameter_updates"] == (
            _LATE_HOLD_UPDATES)
        assert "parameter_updates" not in pending
        assert "original_decision" not in pending
        assert pending["validation_errors"]
    else:
        assert pending["decision"] == "ASK_HUMAN"
        assert pending["original_decision"]["decision"] == kind
        assert pending["parameter_updates"] == _LATE_HOLD_UPDATES

    resumed = client.post(f"{url}/resume", json={
        "approved": approve,
        "guidance": "Reviewed the late proposal.",
        "decision_id": pending["decision_id"],
        "decision_binding": pending["decision_binding"],
    })
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["resumed"] is True
    after = _fresh_run_detail(route_world, client, url)
    assert after["pending_decision"] is None
    expected = (85 if approve and kind in ("DONE", "REPLAN") else 35)
    assert after["parameters"]["amount"] == expected

    if kind in ("WAIT", "BROKEN_PLAN"):
        assert not _has_applied_amount(after, 85)
    elif approve:
        assert _has_applied_amount(after, 85)
        if kind == "DONE":
            assert after["status"] == "achieved"
    else:
        assert not _has_applied_amount(after, 85)
        assert after["status"] != "achieved"


@pytest.mark.parametrize("kind", ["WAIT", "BROKEN_PLAN"])
@pytest.mark.parametrize("approve", [False, True])
def test_public_training_invalid_concrete_proposal_keeps_updates_unapplied(
        route_world, monkeypatch, kind, approve):
    decision = _late_hold_decision(kind)
    _script_default_router(monkeypatch, decision)
    client = _make_client(route_world, "gr-lead")
    run_id = _create_late_hold_run(client, "training")
    url = f"/api/goal-runs/{run_id}"

    held = _fresh_run_detail(route_world, client, url)
    pending = held["pending_decision"]
    assert pending, held["status"]
    assert held["status"] == "paused_hitl"
    assert held["parameters"]["amount"] == 35
    assert pending["decision"] == "ASK_HUMAN"
    assert pending["invalid_decision"]["decision"] == (
        "WAIT" if kind == "WAIT" else "REPLAN")
    assert pending["invalid_decision"]["parameter_updates"] == (
        _LATE_HOLD_UPDATES)
    assert "parameter_updates" not in pending
    assert "original_decision" not in pending
    assert pending["validation_errors"]

    resumed = client.post(f"{url}/resume", json={
        "approved": approve,
        "guidance": "The invalid proposal stands rejected.",
        "decision_id": pending["decision_id"],
        "decision_binding": pending["decision_binding"],
    })
    assert resumed.status_code == 200, resumed.text
    after = _fresh_run_detail(route_world, client, url)
    assert after["parameters"]["amount"] == 35
    assert after["pending_decision"] is None
    assert not _has_applied_amount(after, 85)


@pytest.mark.parametrize("mode", ["training", "shadow"])
def test_public_zero_replan_budget_empty_new_plan_holds_updates(
        route_world, monkeypatch, mode):
    """An empty replan at budget 0 is held, never replayed or applied."""
    _script_default_router(monkeypatch, _late_hold_decision("BROKEN_PLAN"))
    client = _make_client(route_world, "gr-lead")
    run_id = _create_with_parameters(
        client, mode=mode,
        parameters={"amount": 35, "replan_budget": 0})
    url = f"/api/goal-runs/{run_id}"

    held = _fresh_run_detail(route_world, client, url)
    pending = held["pending_decision"]
    assert pending, held["status"]
    assert held["status"] == "paused_hitl"
    assert pending["decision"] == "ASK_HUMAN"
    assert pending["invalid_decision"]["decision"] == "REPLAN"
    assert pending["invalid_decision"]["new_plan"] == []
    assert pending["invalid_decision"]["parameter_updates"] == (
        _LATE_HOLD_UPDATES)
    assert "original_decision" not in pending
    assert "parameter_updates" not in pending
    assert pending["validation_errors"]
    assert held["parameters"]["amount"] == 35
    assert not _has_applied_amount(held, 85)

    resumed = client.post(f"{url}/resume", json={
        "approved": True,
        "guidance": "The empty replan is refused.",
        "decision_id": pending["decision_id"],
        "decision_binding": pending["decision_binding"],
    })
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["resumed"] is True
    after = _fresh_run_detail(route_world, client, url)
    assert after["pending_decision"] is None
    assert after["parameters"]["amount"] == 35
    assert not _has_applied_amount(after, 85)


def test_public_training_true_done_approval_is_fresh_after_cas(
        route_world, monkeypatch):
    _script_default_router(monkeypatch, {
        "decision": "DONE",
        "rationale": "the work is complete",
        "parameter_updates": dict(_LATE_HOLD_UPDATES),
        "confidence": 0.95,
    })
    client = _make_client(route_world, "gr-lead")
    run_id = _create_late_hold_run(client, "training")
    url = f"/api/goal-runs/{run_id}"

    held = _fresh_run_detail(route_world, client, url)
    pending = held["pending_decision"]
    assert pending, held["status"]
    assert pending["decision"] == "DONE"
    assert held["parameters"]["amount"] == 35
    assert not _has_applied_amount(held, 85)

    resumed = client.post(f"{url}/resume", json={
        "approved": True,
        "guidance": "Human-verified DONE.",
        "decision_id": pending["decision_id"],
        "decision_binding": pending["decision_binding"],
    })
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["resumed"] is True
    after = _fresh_run_detail(route_world, client, url)
    assert after["status"] == "achieved"
    assert after["parameters"]["amount"] == 85
    assert after["pending_decision"] is None
    assert _has_applied_amount(after, 85)
