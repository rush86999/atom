"""Persisted opt-in supervision for native Goal Run steps."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core import autonomy_policy as ap
from core.models import Base, HITLAction, HITLActionStatus
from core.task_classification import bind_task_profile, build_task_profile, reset_task_profile
from tests.test_never_autonomous_task_scope import (
    FINANCE_JAN,
    MARKETING_TEXT,
    _agent,
    _finance_rule,
    use_db,
)



@pytest.fixture()
def store(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'atom_never_task_scope.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()
    try:
        yield Session, db
    finally:
        db.close()
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,expected_dispatches", [("autonomous", 0), ("training", 0)])
async def test_full_goal_run_rule_differential(store, use_db, monkeypatch, mode, expected_dispatches):
    from core.action_registry import action_registry
    from core.goals.goal_run_service import GoalRunService
    from core.models import GoalObjective

    factory, db = store
    _agent(db)
    _finance_rule(db)
    db.add(GoalObjective(id="finance-goal", workspace_id="default", tenant_id="default",
                         title=FINANCE_JAN, status="active", criteria=[], key_results=[]))
    db.commit()
    handler_calls = []

    async def fixture_handler(name, arguments, context):
        handler_calls.append(context["operation_id"])
        return {"synthetic": True}

    class ScriptedRouter:
        async def decide(self, context):
            return {"decision": "ADVANCE", "target_step": "read",
                    "rationale": "Read a synthetic Finance summary", "confidence": 1}

    monkeypatch.setattr(action_registry, "execute_action", fixture_handler)
    service = GoalRunService(session_factory=factory)
    run = service.create_run(
        "finance-goal", agent_id="hire-1", created_by="u1", supervision_mode=mode,
        plan=[{"id": "read", "kind": "integration_action", "title": FINANCE_JAN,
               "action": "goal_runs.list", "arguments": {}}])
    service.transition(run["id"], "active")
    profile = build_task_profile(FINANCE_JAN, user_id="u1")
    token = bind_task_profile({}, profile)
    try:
        evaluation = ap.evaluate_task_admission(
            db, profile, task_material=FINANCE_JAN, agent_id="hire-1", user_id="u1",
            execution_id=run["id"])
        assert evaluation["matched"] is True
        result = await service.advance(run["id"], router=ScriptedRouter())
    finally:
        reset_task_profile(token)
    assert len(handler_calls) == expected_dispatches, result
    assert result.get("held"), result
    held_run = service.get_run(run["id"])
    pending = held_run["pending_decision"]
    assert pending and held_run["status"] == "paused_hitl"
    approved = await service.resume(
        run["id"], approved=True, reviewer="u1",
        expected_decision_id=pending["decision_id"],
        expected_decision_binding=pending["decision_binding"])
    assert approved["resumed"], approved
    assert len(handler_calls) == 1, approved
    retried = await service.resume(
        run["id"], approved=True, reviewer="u1",
        expected_decision_id=pending["decision_id"],
        expected_decision_binding=pending["decision_binding"])
    assert not retried["resumed"] and len(handler_calls) == 1, retried


@pytest.mark.asyncio
async def test_goal_run_nonmatching_rule_progresses(store, use_db, monkeypatch):
    from core.action_registry import action_registry
    from core.goals.goal_run_service import GoalRunService
    from core.models import GoalObjective

    factory, db = store
    _agent(db)
    _finance_rule(db)
    db.add(GoalObjective(id="finance-goal", workspace_id="default", tenant_id="default",
                         title=MARKETING_TEXT, status="active", criteria=[], key_results=[]))
    db.commit()
    handler_calls = []

    async def fixture_handler(name, arguments, context):
        handler_calls.append(context["operation_id"])
        return {"synthetic": True}

    class ScriptedRouter:
        async def decide(self, context):
            return {"decision": "ADVANCE", "target_step": "read",
                    "rationale": "Read a synthetic Finance summary", "confidence": 1}

    monkeypatch.setattr(action_registry, "execute_action", fixture_handler)
    service = GoalRunService(session_factory=factory)
    run = service.create_run(
        "finance-goal", agent_id="hire-1", created_by="u1", supervision_mode="autonomous",
        plan=[{"id": "read", "kind": "integration_action", "title": MARKETING_TEXT,
               "action": "goal_runs.list", "arguments": {}}])
    service.transition(run["id"], "active")
    profile = build_task_profile(MARKETING_TEXT, user_id="u1")
    token = bind_task_profile({}, profile)
    try:
        evaluation = ap.evaluate_task_admission(
            db, profile, task_material=MARKETING_TEXT, agent_id="hire-1", user_id="u1",
            execution_id=run["id"])
        assert evaluation["matched"] is False
        result = await service.advance(run["id"], router=ScriptedRouter())
    finally:
        reset_task_profile(token)
    assert result.get("advanced") and not result.get("held"), result
    assert len(handler_calls) == 1
    assert not service.get_run(run["id"])["pending_decision"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,expected_dispatches", [("autonomous", 0), ("training", 0)])
async def test_goal_run_concurrent_refresh(store, use_db, monkeypatch, mode, expected_dispatches):
    from core.action_registry import action_registry
    from core.goals.goal_run_service import GoalRunService
    from core.models import GoalObjective

    factory, db = store
    _agent(db)
    rule = _finance_rule(db)
    db.add(GoalObjective(id="finance-goal", workspace_id="default", tenant_id="default",
                         title=FINANCE_JAN, status="active", criteria=[], key_results=[]))
    db.commit()
    handler_calls = []

    async def fixture_handler(name, arguments, context):
        handler_calls.append(context["operation_id"])
        return {"synthetic": True}

    class ScriptedRouter:
        async def decide(self, context):
            return {"decision": "ADVANCE", "target_step": "read",
                    "rationale": "Read a synthetic Finance summary", "confidence": 1}

    monkeypatch.setattr(action_registry, "execute_action", fixture_handler)
    service = GoalRunService(session_factory=factory)
    run = service.create_run(
        "finance-goal", agent_id="hire-1", created_by="u1", supervision_mode=mode,
        plan=[{"id": "read", "kind": "integration_action", "title": FINANCE_JAN,
               "action": "goal_runs.list", "arguments": {}}])
    service.transition(run["id"], "active")
    profile = build_task_profile(FINANCE_JAN, user_id="u1")
    token = bind_task_profile({}, profile)
    try:
        evaluation = ap.evaluate_task_admission(
            db, profile, task_material=FINANCE_JAN, agent_id="hire-1", user_id="u1",
            execution_id=run["id"])
        assert evaluation["matched"] is True
        result = await service.advance(run["id"], router=ScriptedRouter())
    finally:
        reset_task_profile(token)
    assert len(handler_calls) == expected_dispatches, result
    assert result.get("held"), result
    held_run = service.get_run(run["id"])
    pending = held_run["pending_decision"]
    assert pending and held_run["status"] == "paused_hitl"
    ap.update_never_rule(db, "u1", rule["id"], name="Finance review revised", match={"domain": ["finance"]})
    import asyncio
    from threading import Barrier
    from core.goals import goal_run_binding

    current_policy = service._policy_review_for_decision(run["id"], pending)
    barrier = Barrier(2)
    install = goal_run_binding.install_pending_decision

    def after_both_read(snapshot, decision):
        barrier.wait(timeout=5)
        return install(snapshot, decision)

    with monkeypatch.context() as concurrency:
        concurrency.setattr(goal_run_binding, "install_pending_decision", after_both_read)
        left, right = await asyncio.gather(*[
            asyncio.to_thread(service._refresh_policy_review, run["id"], pending, current_policy)
            for _ in range(2)
        ])
    assert not handler_calls
    assert left["current_decision_id"] == right["current_decision_id"]
    approved = left
    refreshed = service.get_run(run["id"])
    assert refreshed["status"] == "paused_hitl"
    assert refreshed["pending_decision"]
    newest = refreshed["pending_decision"]
    assert approved["stale_review"]
    assert newest["decision_id"] != pending["decision_id"]
    assert newest["decision_generation"] == pending["decision_generation"] + 1
    assert newest["policy_review"]["rule_names"] == ["Finance review revised"]
    replay = await service.resume(
        run["id"], approved=True, reviewer="u1",
        expected_decision_id=pending["decision_id"],
        expected_decision_binding=pending["decision_binding"])
    assert replay.get("stale_review") and not handler_calls
    assert service.get_run(run["id"])["pending_decision"] == newest
    with factory() as history:
        rows = history.query(HITLAction).filter(
            HITLAction.action_type == "goal_run_decision").all()
        by_decision = {
            row.params["decision"]["decision_id"]: row
            for row in rows if row.params["run_id"] == run["id"]
        }
        previous_row = by_decision[pending["decision_id"]]
        assert previous_row.status == HITLActionStatus.EXPIRED.value
        assert previous_row.reviewed_by is None
        assert previous_row.params["decision"] == pending
        current_row = by_decision[newest["decision_id"]]
        assert current_row.status == HITLActionStatus.PENDING.value
        assert current_row.params["decision"] == newest
        assert len(by_decision) == 2
    accepted = await service.resume(
        run["id"], approved=True, reviewer="u1",
        expected_decision_id=newest["decision_id"],
        expected_decision_binding=newest["decision_binding"])
    assert accepted["resumed"], accepted
    assert len(handler_calls) == 1
