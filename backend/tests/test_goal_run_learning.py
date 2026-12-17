"""Slice 6 tests — learning loop + lifecycle
(docs/architecture/GOAL_RUN_ORCHESTRATION.md §3.6, §3.7, §7 slice 6).

The learning module is fault-isolated by design, so these tests verify the
happy paths (journal/distill/promotion evidence) and that failures degrade
to warnings rather than exceptions.
"""

import asyncio
import os
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("TESTING", "1")

from core.models import Base, GoalObjective, GoalRun, Playbook
from core.goals.goal_run_service import GoalRunService
from core.goals.goal_run_learning import (
    distill_run_to_playbook_draft,
    evaluate_mode_promotion,
    record_decision_override,
    seed_plan_for_run,
)


def _record_goal_run(monkeypatch, run, outcome="achieved"):
    import core.agent_world_model as agent_world_model
    from core.goals.goal_run_learning import record_run_outcome

    class FakeWorldModelService:
        instances = []

        def __init__(self, workspace_id=None):
            self.workspace_id = workspace_id
            self.experiences = []
            FakeWorldModelService.instances.append(self)

        async def record_experience(self, experience):
            self.experiences.append(experience)

    monkeypatch.setattr(
        agent_world_model, "WorldModelService", FakeWorldModelService)
    asyncio.run(record_run_outcome(None, run, outcome))
    return FakeWorldModelService.instances


def _goal_run(steps=None, goal_id=None):
    run = {
        "id": "run-123",
        "agent_id": "agent-7",
        "workspace_id": "ws-9",
        "goal_id": goal_id or str(uuid.uuid4()),
        "role": "planner",
        "steps_executed": 3,
        "replan_count": 1,
        "human_interventions": 2,
        "supervision_mode": "manual",
        "decision_log": [
            {"kind": "decision", "decision": "inspect",
             "rationale": "need facts"},
            {"kind": "note", "decision": "ignored",
             "rationale": "not a decision"},
        ],
    }
    if steps is not None:
        run["parameters"] = {
            "task_lifecycle": {"assignment": {"steps": steps}}}
    return run


def test_record_run_outcome_records_summary_and_metadata(monkeypatch):
    goal_id = str(uuid.uuid4())
    run = _goal_run([
        {"adapter": "dataset.aggregate", "status": "applied"},
        {"adapter": "artifact.document", "status": "applied"},
    ], goal_id=goal_id)

    worlds = _record_goal_run(monkeypatch, run)

    assert len(worlds) == 1
    assert worlds[0].workspace_id == "ws-9"
    assert len(worlds[0].experiences) == 1
    experience = worlds[0].experiences[0]
    assert experience.id == "goalrun-run-123"
    assert experience.agent_id == "agent-7"
    assert experience.task_type == "goal_run:planner"
    assert experience.input_summary == (
        "Aggregate dataset rows, Create Word document")
    assert experience.outcome == "Success"
    assert experience.learnings == "inspect: need facts"
    assert experience.confidence_score == 0.7
    assert experience.agent_role == "planner"
    assert experience.timestamp.tzinfo is not None
    assert experience.metadata_trace == {
        "goal_run_id": "run-123",
        "goal_id": goal_id,
        "steps_executed": 3,
        "replan_count": 1,
        "human_interventions": 2,
        "supervision_mode": "manual",
    }


def test_record_run_outcome_summary_never_leaks_untrusted_text(monkeypatch):
    goal_id = str(uuid.uuid4())
    run = _goal_run([
        {
            "adapter": "dataset.read",
            "status": "applied",
            "label": "SECRET_LABEL",
            "input": "SECRET_INPUT",
            "values": ["SECRET_VALUE"],
            "output": "SECRET_OUTPUT",
        },
        {"adapter": "unknown.SECRET_ADAPTER", "status": "applied"},
        {"adapter": "artifact.document", "status": "applied"},
    ], goal_id=goal_id)
    run["objective"] = "SECRET_OBJECTIVE"
    assignment = run["parameters"]["task_lifecycle"]["assignment"]
    assignment["objective"] = "SECRET_OBJECTIVE"

    worlds = _record_goal_run(monkeypatch, run)

    experience = worlds[0].experiences[0]
    assert experience.input_summary == "Read dataset, Create Word document"
    for secret in (
        goal_id, "run-123", "agent-7", "ws-9", "SECRET_LABEL",
        "SECRET_INPUT", "SECRET_VALUE", "SECRET_OUTPUT",
        "unknown.SECRET_ADAPTER", "SECRET_OBJECTIVE",
    ):
        assert secret not in experience.input_summary
    assert experience.metadata_trace["goal_id"] == goal_id


def test_record_run_outcome_falls_back_for_nonassignment_or_malformed(
    monkeypatch,
):
    malformed_runs = [
        _goal_run(),
        _goal_run(steps=[]),
        _goal_run(steps=[
            {"adapter": "dataset.read", "status": "pending"},
            {"adapter": "artifact.document", "status": "failed"},
            {"adapter": "formula.calculate", "status": "skipped"},
        ]),
        _goal_run(steps=[
            {"adapter": "unknown.adapter", "status": "applied"},
            {"adapter": None, "status": "applied"},
            {"adapter": ["dataset.read"], "status": "applied"},
            "not-a-step",
            None,
        ]),
    ]
    bad_parameters = [
        None,
        "malformed",
        [],
        {"task_lifecycle": None},
        {"task_lifecycle": []},
        {"task_lifecycle": {"assignment": "bad"}},
        {"task_lifecycle": {"assignment": {"steps": "bad"}}},
        {"task_lifecycle": {"assignment": {"steps": None}}},
    ]

    goal_id = str(uuid.uuid4())
    for run in malformed_runs:
        run["goal_id"] = goal_id
        worlds = _record_goal_run(monkeypatch, run)
        experience = worlds[0].experiences[0]
        assert experience.input_summary == goal_id
        assert experience.metadata_trace["goal_id"] == goal_id
        assert experience.metadata_trace["goal_run_id"] == "run-123"

    for parameters in bad_parameters:
        run = _goal_run(goal_id=goal_id)
        run["parameters"] = parameters
        worlds = _record_goal_run(monkeypatch, run)
        assert worlds[0].experiences[0].input_summary == goal_id


def test_record_run_outcome_dedups_preserves_order_and_caps(monkeypatch):
    steps = [
        {"adapter": "document.read", "status": "applied"},
        {"adapter": "dataset.read", "status": "applied"},
        {"adapter": "document.read", "status": "applied"},
        {"adapter": "dataset.read", "status": "applied"},
        {"adapter": "formula.calculate", "status": "applied"},
        {"adapter": "assignment.wait", "status": "applied"},
    ]
    worlds = _record_goal_run(monkeypatch, _goal_run(steps=steps))
    assert worlds[0].experiences[0].input_summary == (
        "Read document, Read dataset, Calculate formula, Wait for external input")

    all_steps = [
        {"adapter": adapter, "status": "applied"}
        for adapter in (
            "dataset.aggregate",
            "dataset.read",
            "workbook.read",
            "document.read",
            "document.text",
            "formula.calculate",
            "quote.calculate",
            "artifact.document",
            "artifact.spreadsheet",
            "assignment.wait",
            "external.research",
        )
    ]
    worlds = _record_goal_run(monkeypatch, _goal_run(steps=all_steps))
    summary = worlds[0].experiences[0].input_summary
    assert summary == (
        "Aggregate dataset rows, Read dataset, Read workbook, Read document")
    assert len(summary) <= 80


@pytest.fixture()
def backend(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/goal_run_learning_test.db")
    for table in (GoalObjective.__table__, GoalRun.__table__,
                  Playbook.__table__):
        table.create(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    svc = GoalRunService(workspace_id="ws_test", tenant_id="t_test",
                         session_factory=factory)
    with factory() as session:
        session.add(GoalObjective(id="goal-1", workspace_id="ws_test",
                                  tenant_id="t_test",
                                  title="Prepare a quote for the Acme lead",
                                  status="active"))
        session.commit()

    def make_run():
        rid = svc.create_run("goal-1", agent_id="agent-1", role="sales",
                             plan=[{"id": "s1", "kind": "canvas_work",
                                    "title": "Research"}])["id"]
        return rid

    return svc, factory, make_run


def test_override_records_lesson_with_guidance(backend, monkeypatch):
    """The override lesson lands in the agent's registry learning log via
    journal_standing_lesson (monkeypatched — the real one needs the live
    AgentRegistry row)."""
    svc, _, make_run = backend
    rid = make_run()
    journaled = {}

    def fake_journal(db, agent_id, lesson, **kwargs):
        journaled["agent_id"] = agent_id
        journaled["lesson"] = lesson
        return True

    from core.goals import goal_run_learning
    monkeypatch.setattr(
        "core.student_learning_service.journal_standing_lesson",
        fake_journal)
    run = svc.get_run(rid)
    record_decision_override(svc, run,
                             {"decision": "REPLAN", "rationale": "pivot"},
                             guidance="confirm price with the lead first",
                             approved=False)
    assert journaled["agent_id"] == "agent-1"
    assert "confirm price" in journaled["lesson"]
    assert "REPLAN" in journaled["lesson"]


def test_override_without_agent_or_guidance_is_safe(backend):
    svc, _, make_run = backend
    rid = make_run()
    run = svc.get_run(rid)
    run["agent_id"] = None
    record_decision_override(svc, run, {"decision": "ADVANCE"},
                             guidance=None, approved=False)  # no raise


def _capture_override_writes(monkeypatch):
    journaled = []
    reflected = []

    def fake_journal(db, agent_id, lesson, **kwargs):
        journaled.append({"agent_id": agent_id, "lesson": lesson, **kwargs})
        return True

    monkeypatch.setattr(
        "core.student_learning_service.journal_standing_lesson", fake_journal)
    monkeypatch.setattr(
        "core.goals.goal_run_learning._reflect_critique",
        lambda **kwargs: reflected.append(kwargs))
    return journaled, reflected


def test_goal_scoped_override_journals_goal_and_skips_reflection(
    backend, monkeypatch
):
    """Goal-only guidance must never enter the agent-wide reflection pool:
    ReflectionService has no goal scope, so that write would leak the lesson
    into every other goal the agent works."""
    svc, _, make_run = backend
    rid = make_run()
    journaled, reflected = _capture_override_writes(monkeypatch)

    record_decision_override(
        svc, svc.get_run(rid),
        {"decision": "REPLAN", "rationale": "pivot"},
        guidance="only for this goal", approved=False, scope="goal")

    assert len(journaled) == 1
    assert journaled[0]["scope"] == "goal"
    assert journaled[0]["goal_id"] == "goal-1"
    assert reflected == []


@pytest.mark.parametrize("scope_kwargs", [{}, {"scope": "global"}])
def test_global_or_omitted_override_journals_and_reflects(
    backend, monkeypatch, scope_kwargs
):
    """Explicit global (and the omitted/default case) keeps the historical
    agent-wide lesson and reflection behaviour."""
    svc, _, make_run = backend
    rid = make_run()
    journaled, reflected = _capture_override_writes(monkeypatch)

    record_decision_override(
        svc, svc.get_run(rid),
        {"decision": "REPLAN", "rationale": "pivot"},
        guidance="applies to all work", approved=False, **scope_kwargs)

    assert len(journaled) == 1
    assert journaled[0]["scope"] == "global"
    assert len(reflected) == 1
    assert "applies to all work" in reflected[0]["critique_text"]


def test_goal_scope_without_goal_id_does_not_fall_back_to_global(
    backend, monkeypatch
):
    """A goal-scoped correction with no goal_id cannot be scoped; it must not
    become a global journal entry or an agent-wide reflection."""
    svc, _, make_run = backend
    rid = make_run()
    run = svc.get_run(rid)
    run["goal_id"] = None
    journaled, reflected = _capture_override_writes(monkeypatch)

    record_decision_override(
        svc, run, {"decision": "REPLAN", "rationale": "pivot"},
        guidance="only for this (missing) goal", approved=False, scope="goal")

    assert journaled == []
    assert reflected == []


def test_goal_scope_journal_failure_still_skips_reflection(
    backend, monkeypatch
):
    """Journaling is fault-isolated, but its failure must not cause goal-only
    guidance to be written to the agent-wide reflection pool instead."""
    svc, _, make_run = backend
    rid = make_run()
    attempts = []
    reflected = []

    def failing_journal(db, agent_id, lesson, **kwargs):
        attempts.append(kwargs)
        raise RuntimeError("journal unavailable")

    monkeypatch.setattr(
        "core.student_learning_service.journal_standing_lesson",
        failing_journal)
    monkeypatch.setattr(
        "core.goals.goal_run_learning._reflect_critique",
        lambda **kwargs: reflected.append(kwargs))

    record_decision_override(
        svc, svc.get_run(rid),
        {"decision": "REPLAN", "rationale": "pivot"},
        guidance="only for this goal", approved=False, scope="goal")

    assert len(attempts) == 1
    assert attempts[0]["scope"] == "goal"
    assert reflected == []


def test_invalid_guidance_scope_is_rejected(backend, monkeypatch):
    """A typo in guidance_scope must fail validation (route) and be refused
    by the service/learning layer, never silently broadening goal guidance to
    global."""
    from pydantic import ValidationError

    from api.goal_run_routes import ResumeBody

    with pytest.raises(ValidationError):
        ResumeBody(approved=False, guidance_scope="goall")
    assert ResumeBody(approved=False).guidance_scope is None
    assert ResumeBody(approved=False, guidance_scope=None).guidance_scope is None
    assert ResumeBody(
        approved=False, guidance_scope="goal").guidance_scope == "goal"
    assert ResumeBody(
        approved=False, guidance_scope="global").guidance_scope == "global"

    svc, _, make_run = backend
    with pytest.raises(ValueError):
        asyncio.run(svc.resume(
            "missing-run", approved=False, guidance_scope="goall"))

    journaled, reflected = _capture_override_writes(monkeypatch)
    record_decision_override(
        svc, svc.get_run(make_run()), {"decision": "REPLAN"},
        guidance="typo should not broaden", approved=False, scope="goall")
    assert journaled == []
    assert reflected == []


def test_distill_creates_deduped_playbook_draft(backend, monkeypatch):
    svc, factory, make_run = backend
    monkeypatch.setattr("core.database.get_db_session", lambda: factory())
    rid = make_run()
    for decision in ({"decision": "ADVANCE", "rationale": "research the lead"},
                     {"decision": "REVISE_CURRENT",
                      "rationale": "lead cited budget — revise"},
                     {"decision": "ADVANCE", "rationale": "resend quote"}):
        svc.append_decision(rid, {"kind": "decision", **decision})
    run = svc.get_run(rid)
    out = distill_run_to_playbook_draft(run, tenant_id="t_test",
                                        workspace_id="ws_test",
                                        goal_title="Prepare a quote")
    assert out and out["approval_state"] == "draft"
    assert len(out["steps"]) == 3
    with factory() as session:
        rows = session.query(Playbook).all()
        assert len(rows) == 1
        assert rows[0].source == "learned"
        assert rows[0].origin_ids == [rid]
    # Same shape again → deduped (no second draft)
    again = distill_run_to_playbook_draft(run, tenant_id="t_test",
                                          workspace_id="ws_test",
                                          goal_title="Prepare a quote")
    assert again is None
    with factory() as session:
        assert session.query(Playbook).count() == 1


def test_distill_skips_thin_runs(backend):
    svc, _, make_run = backend
    rid = make_run()
    svc.append_decision(rid, {"kind": "decision", "decision": "ADVANCE",
                              "rationale": "only one"})
    out = distill_run_to_playbook_draft(svc.get_run(rid),
                                        tenant_id="t_test",
                                        workspace_id="ws_test")
    assert out is None


def test_seeding_from_fallback_includes_checkpoint():
    out = seed_plan_for_run("Prepare a quote for the Acme lead",
                            role="sales", tenant_id="t_test")
    kinds = [s["kind"] for s in out["plan"]]
    assert out["source"] == "fallback"
    assert "human_checkpoint" in kinds
    assert all(s["id"] for s in out["plan"])


def test_promotion_evidence_thresholds(backend):
    svc, _, _ = backend
    runs = []
    for i in range(3):
        rid = svc.create_run("goal-1", agent_id="agent-prom", role="sales",
                             supervision_mode="training",
                             plan=[{"id": "s1", "kind": "canvas_work",
                                    "title": "x"}])["id"]
        svc.transition(rid, "active")
        svc.transition(rid, "achieved")
        runs.append(rid)
    out = evaluate_mode_promotion("agent-prom", workspace_id="ws_test",
                                  tenant_id="t_test",
                                  session_factory=svc._session_factory)
    assert out["recommendation"] == "shadow"   # 3/3 achieved training runs
    assert out["evidence"]["training"]["runs"] == 3
    assert out["evidence"]["training"]["achieved_ratio"] == 1.0
    # Fresh agent → stays training
    out2 = evaluate_mode_promotion("agent-fresh", workspace_id="ws_test",
                                   tenant_id="t_test",
                                   session_factory=svc._session_factory)
    assert out2["recommendation"] == "training"


# ===========================================================================
# Cross-feature contract: the chat teaching channel and the goal-run router
# share ONE lesson store.
# ===========================================================================

def test_lesson_taught_in_chat_reaches_the_next_goal_decision(
    db_session, monkeypatch
):
    """A rule taught in chat (/teach) shapes the very next goal-run decision.

    Nothing wires the two features together explicitly — that IS the point:
    `core/chat_teaching` writes and `GoalRunRouter._role_context` reads the
    same `AgentRegistry.configuration["learning"]["log"]`, so "long-running
    goals" get the same trained agent as chat, canvas edits and task runs.
    This test pins that shared-store contract so a future refactor of either
    side cannot silently fork the lesson store.
    """
    import contextlib
    import uuid as _uuid

    from core.chat_teaching import teach_from_chat
    from core.goals.goal_run_router import GoalRunRouter
    from core.models import AgentRegistry

    agent = AgentRegistry(
        id=f"goal-lesson-{_uuid.uuid4().hex[:8]}",
        name="Goal Runner", category="sales", description="t",
        module_path="core.generic_agent", class_name="GenericAgent",
        status="student", confidence_score=0.1, configuration={},
        capabilities=["send_email"], workspace_id="default", tenant_id="default",
    )
    db_session.add(agent)
    db_session.commit()

    notice = teach_from_chat(
        db_session, agent_id=agent.id,
        lesson="Always confirm the price with the lead before quoting",
    )
    assert notice["status"] == "saved"

    # _role_context opens its own session; point it at this test's session so
    # the assertion is about the shared STORE, not two databases.
    monkeypatch.setattr(
        "core.database.get_db_session",
        lambda: contextlib.nullcontext(db_session),
    )

    run = {"id": "run-1", "goal_id": "goal-1", "agent_id": agent.id,
           "tenant_id": "default"}
    advisory = GoalRunRouter(tenant_id="default")._role_context(run)

    assert "YOUR LESSONS" in advisory
    assert "Always confirm the price with the lead before quoting" in advisory


def test_goal_override_lesson_and_chat_lesson_land_in_the_same_journal(
    db_session, monkeypatch
):
    """A supervisor's goal-run override (the existing goal teaching channel)
    and a /teach lesson (the new chat channel) are the SAME kind of permanent
    guidance — both must be recalled at work time. Guards against either
    channel writing a shape `_is_permanent_lesson` does not recognise
    (the override passes source="human_correction", which the journal
    normalises to observation/human_correction)."""
    import uuid as _uuid

    from core.chat_teaching import teach_from_chat
    from core.goals.goal_run_learning import record_decision_override
    from core.models import AgentRegistry
    from core.student_learning_service import get_agent_lessons

    agent_id = f"goal-both-{_uuid.uuid4().hex[:8]}"
    agent = AgentRegistry(
        id=agent_id,
        name="Goal Runner", category="sales", description="t",
        module_path="core.generic_agent", class_name="GenericAgent",
        status="intern", confidence_score=0.5, configuration={},
        capabilities=["send_email"], workspace_id="default", tenant_id="default",
    )
    db_session.add(agent)
    db_session.commit()

    teach_from_chat(db_session, agent_id=agent_id,
                    lesson="Quote in the client's currency")

    class _Svc:
        tenant_id = "default"

    monkeypatch.setattr(
        "core.database.get_db_session",
        lambda: __import__("contextlib").nullcontext(db_session),
    )
    record_decision_override(
        _Svc(),
        {"id": "run-1", "goal_id": "goal-1", "agent_id": agent_id,
         "tenant_id": "default"},
        {"decision": "ASK_HUMAN", "rationale": "unclear pricing"},
        guidance="check the FX rate before asking me",
    )

    db_session.expire_all()
    reloaded_agent = db_session.get(AgentRegistry, agent_id)
    assert reloaded_agent is not None
    lessons = [l.get("lesson") or l.get("summary")
               for l in get_agent_lessons(db_session, agent_id, limit=20)]

    assert "Quote in the client's currency" in lessons           # chat channel
    assert any("check the FX rate before asking me" in (t or "")
               for t in lessons)                                  # override channel
