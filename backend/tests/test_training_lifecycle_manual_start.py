"""GOV-04 — real training lifecycle, not a maturity assignment shortcut.

Start a training round as a STUDENT, persist the proposal and its guidance,
approve it into a session, complete the session from linked work evidence,
and observe the approval-gated promotion. Directly setting
``agent.status = intern`` is never part of the path.
"""
from __future__ import annotations

import asyncio
import os

os.environ.setdefault("TESTING", "1")

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from core.models import (
    AgentEpisode,
    AgentProposal,
    AgentRegistry,
    Base,
    ProposalStatus,
    TrainingSession,
    User,
    UserRole,
)
from core.student_training_service import StudentTrainingService, TrainingOutcome


@pytest.fixture()
def db(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    monkeypatch.setenv("ATOM_TRAINING_REQUIRE_EVIDENCE", "1")
    monkeypatch.setenv("ATOM_TRAINING_MIN_EVIDENCE_EPISODES", "3")
    monkeypatch.setenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", "1")
    monkeypatch.setenv("ATOM_PROMOTION_MIN_EPISODES", "3")
    monkeypatch.setenv("ATOM_PROMOTION_MIN_SUCCESS_RATIO", "0.7")
    monkeypatch.setenv("ATOM_PROMOTION_DYNAMIC_TUNING", "false")
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture(autouse=True)
def _training_supervisor(db):
    if db.get(User, "supervisor-1") is None:
        db.add(User(
            id="supervisor-1", email="supervisor-1@example.invalid",
            hashed_password="h", first_name="Supervisor", last_name="One",
            role=UserRole.TEAM_LEAD.value, status="active", is_active=True,
            tenant_id="default", workspace_id="default",
        ))
        db.commit()


def _student(db):
    row = AgentRegistry(
        id="student-1", name="New Hire", category="Operations",
        module_path="tests.student", class_name="StudentAgent",
        status="student", confidence_score=0.5, capabilities=[],
        workspace_id="default", tenant_id="default",
    )
    db.add(row)
    db.commit()
    return row


def _start_session(db):
    service = StudentTrainingService(db)
    proposal = asyncio.run(service.start_training(
        "student-1", "supervisor-1", reason="regression"))
    session = asyncio.run(service.approve_training(
        proposal.id, "supervisor-1"))
    return service, session


def _training_outcome():
    return TrainingOutcome(
        performance_score=1.0,
        supervisor_feedback="regression pass",
        errors_count=0,
        tasks_completed=3,
        total_tasks=3,
        capabilities_developed=[],
        capability_gaps_remaining=[],
    )


def test_start_creates_only_a_pending_proposal_with_guidance(db):
    _student(db)
    service = StudentTrainingService(db)
    proposal = asyncio.run(service.start_training(
        "student-1", "supervisor-1", reason="onboarding",
        capability_gaps=["vendor_reconciliation"]))

    assert proposal.status == ProposalStatus.PENDING_APPROVAL.value
    stored = db.query(AgentProposal).filter(
        AgentProposal.id == proposal.id).first()
    assert stored is not None
    assert stored.user_id == "supervisor-1"
    assert db.query(TrainingSession).count() == 0
    agent = db.query(AgentRegistry).filter(
        AgentRegistry.id == "student-1").first()
    assert agent.status == "student", "starting training must not assign maturity"
    assert "vendor_reconciliation" in (
        proposal.proposal_data or {}).get("capability_gaps", [])


def test_start_route_is_supervisor_only_and_persists_proposal(db):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from unittest.mock import Mock

    from api.agent_maturity_routes import router
    from core.auth import get_current_user
    from core.database import get_db as _get_db

    _student(db)
    db.add(User(
        id="lead-1", email="lead@example.com", first_name="Lead",
        last_name="One", role=UserRole.TEAM_LEAD.value, status="active",
    ))
    db.add(User(
        id="member-1", email="member@example.com", first_name="Mem",
        last_name="Ber", role=UserRole.MEMBER.value, status="active",
    ))
    db.commit()

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[_get_db] = lambda: db

    app.dependency_overrides[get_current_user] = lambda: Mock(
        id="lead-1", tenant_id=None, status="active")
    lead = TestClient(app)
    response = lead.post("/api/maturity/training/start", json={
        "agent_id": "student-1", "reason": "manual onboarding",
        "capability_gaps": ["vendor_reconciliation"],
    })
    assert response.status_code == 200, response.text
    proposal_id = response.json()["proposal_id"]
    stored = db.query(AgentProposal).filter(
        AgentProposal.id == proposal_id).first()
    assert stored is not None
    assert stored.user_id == "lead-1"
    assert db.query(TrainingSession).count() == 0

    app.dependency_overrides[get_current_user] = lambda: Mock(
        id="member-1", tenant_id=None, status="active")
    member = TestClient(app)
    denied = member.post("/api/maturity/training/start", json={
        "agent_id": "student-1"})
    assert denied.status_code == 403


def test_approve_creates_session_with_guidance_then_completion_promotes(db):
    from tests.test_promotion_evidence_gate import _grant_qualification

    student = _student(db)
    db.add(User(
        id="qualification-reviewer",
        email="qualification-reviewer@example.invalid",
        hashed_password="h", first_name="Qualification", last_name="Reviewer",
        role=UserRole.ADMIN.value, status="active", is_active=True,
        tenant_id="default", workspace_id="default",
    ))
    db.commit()
    service = StudentTrainingService(db)
    proposal = asyncio.run(service.start_training(
        "student-1", "supervisor-1", reason="onboarding"))

    session = asyncio.run(service.approve_training(
        proposal.id, "supervisor-1"))
    assert session.status == "scheduled"
    assert session.supervisor_guidance.get("lesson_plan")
    assert session.supervisor_guidance["lesson_plan"].get("tasks")
    assert db.query(TrainingSession).filter(
        TrainingSession.id == session.id).first() is not None

    # The hire must actually perform supervised work inside the session
    # window; completion grades the ledger, not the supervisor's typed score.
    for index in range(3):
        db.add(AgentEpisode(
            id=f"ep-{index}", agent_id="student-1", tenant_id="default",
            maturity_at_time="student", outcome="success", success=True,
            status="completed", started_at=datetime.now(timezone.utc),
        ))
    db.commit()

    _grant_qualification(db, student, requester="supervisor-1")

    result = asyncio.run(service.complete_training_session(
        session.id,
        TrainingOutcome(
            performance_score=1.0,
            supervisor_feedback="supervised pass completed",
            errors_count=0,
            tasks_completed=3,
            total_tasks=3,
            capabilities_developed=["vendor_reconciliation"],
            capability_gaps_remaining=[],
        ),
        actor_id="supervisor-1",
    ))
    assert result["evidence"]["episodes"] == 3
    assert result["promoted_to_intern"] is True
    agent = db.query(AgentRegistry).filter(
        AgentRegistry.id == "student-1").first()
    assert agent.status == "intern"
    executed = db.query(AgentProposal).filter(
        AgentProposal.id == proposal.id).first()
    assert executed.status == ProposalStatus.EXECUTED.value

    # Completion is idempotent: a retry cannot double-apply confidence.
    again = asyncio.run(service.complete_training_session(
        session.id,
        TrainingOutcome(
            performance_score=1.0,
            supervisor_feedback="retry",
            errors_count=0,
            tasks_completed=3,
            total_tasks=3,
            capabilities_developed=[],
            capability_gaps_remaining=[],
        ),
        actor_id="supervisor-1",
    ))
    assert again["already_completed"] is True
    assert db.query(AgentRegistry).filter(
        AgentRegistry.id == "student-1").first().confidence_score == (
            agent.confidence_score)


def test_completed_reload_uses_stored_evidence_snapshot(db):
    """Reopening a completed session shows the exact graded snapshot, even
    when a legacy local-time completed_at no longer matches UTC episodes."""
    _student(db)
    service, session = _start_session(db)

    for index in range(3):
        db.add(AgentEpisode(
            id=f"reload-ep-{index}", agent_id="student-1",
            tenant_id="default", maturity_at_time="student",
            outcome="success", success=True, status="completed",
            started_at=datetime.now(timezone.utc),
        ))
    db.commit()
    asyncio.run(service.complete_training_session(
        session.id, _training_outcome(), actor_id="supervisor-1"))

    stored = db.query(TrainingSession).filter(
        TrainingSession.id == session.id).first()
    snapshot = dict(stored.outcomes["evidence"])

    # A legacy Toronto-local completion would make a fresh window query
    # report zero against episodes stamped in UTC.
    stored.completed_at = stored.completed_at - timedelta(hours=5)
    db.commit()

    fresh = sessionmaker(bind=db.get_bind())()
    try:
        reopened = fresh.query(TrainingSession).filter(
            TrainingSession.id == session.id).first()
        evidence = StudentTrainingService(fresh).get_session_evidence(reopened)
        assert evidence == snapshot
        assert evidence["episodes"] == 3
        assert evidence["successes"] == 3
        # Defensive copy: mutating the returned snapshot must not rewrite
        # the stored graded record.
        evidence["episodes"] = 0
        assert reopened.outcomes["evidence"]["episodes"] == 3
    finally:
        fresh.close()


def test_active_evidence_window_excludes_future_episodes(db):
    _student(db)
    service, session = _start_session(db)

    now = datetime.now(timezone.utc)
    for index, (outcome, success, offset) in enumerate([
        ("success", True, timedelta(hours=-1)),
        ("success", True, timedelta(0)),
        ("failure", False, timedelta(0)),
        ("success", True, timedelta(hours=1)),
    ]):
        db.add(AgentEpisode(
            id=f"future-ep-{index}", agent_id="student-1",
            tenant_id="default", maturity_at_time="student",
            outcome=outcome, success=success, status="completed",
            started_at=now + offset,
        ))
    db.commit()

    evidence = service.get_session_evidence(session)
    assert evidence["episodes"] == 2
    assert evidence["successes"] == 1
    assert evidence["success_ratio"] == pytest.approx(0.5)


def test_completed_snapshot_survives_later_ledger_changes_and_falls_back(db):
    _student(db)
    service, session = _start_session(db)

    for index in range(3):
        db.add(AgentEpisode(
            id=f"graded-ep-{index}", agent_id="student-1",
            tenant_id="default", maturity_at_time="student",
            outcome="success", success=True, status="completed",
            started_at=datetime.now(timezone.utc),
        ))
    db.commit()
    asyncio.run(service.complete_training_session(
        session.id, _training_outcome(), actor_id="supervisor-1"))

    stored = db.query(TrainingSession).filter(
        TrainingSession.id == session.id).first()
    snapshot = dict(stored.outcomes["evidence"])

    # Later ledger rows (inside the old window) cannot rewrite the snapshot.
    for index in range(2):
        db.add(AgentEpisode(
            id=f"later-ep-{index}", agent_id="student-1",
            tenant_id="default", maturity_at_time="student",
            outcome="failure", success=False, status="completed",
            started_at=stored.started_at,
        ))
    db.commit()

    assert service.get_session_evidence(stored) == snapshot
    assert service.get_session_evidence(stored)["episodes"] == 3

    # Without a usable snapshot the window query is authoritative again.
    stored.outcomes = {}
    db.commit()
    fallback = service.get_session_evidence(stored)
    assert fallback["episodes"] == 5
    assert fallback["successes"] == 3
    assert fallback["success_ratio"] == pytest.approx(3 / 5)


def test_canvas_failure_still_persists_approval_and_scheduled_session(
        db, monkeypatch):
    from core import role_template_registry

    _student(db)
    service = StudentTrainingService(db)
    proposal = asyncio.run(service.start_training(
        "student-1", "supervisor-1", reason="onboarding"))

    def _canvas_unavailable(*args, **kwargs):
        raise RuntimeError("training canvas unavailable")

    monkeypatch.setattr(
        role_template_registry, "ensure_training_chat", _canvas_unavailable)

    session = asyncio.run(service.approve_training(
        proposal.id, "supervisor-1"))
    assert session.status == "scheduled"

    # A fresh session must still observe the committed approval and scheduled
    # session even though the optional training canvas failed.
    fresh = sessionmaker(bind=db.get_bind())()
    try:
        stored_proposal = fresh.query(AgentProposal).filter(
            AgentProposal.id == proposal.id).first()
        stored_session = fresh.query(TrainingSession).filter(
            TrainingSession.id == session.id).first()
        assert stored_proposal is not None
        assert stored_proposal.status == ProposalStatus.APPROVED.value
        assert stored_session is not None
        assert stored_session.status == "scheduled"
    finally:
        fresh.close()


def test_unauthorized_transitions_and_insufficient_evidence(db):
    """Invalid lifecycle transitions are refused; no evidence, no promotion."""
    _student(db)
    service = StudentTrainingService(db)

    # Unknown proposal / session.
    with pytest.raises(ValueError):
        asyncio.run(service.approve_training("missing-proposal", "supervisor-1"))
    with pytest.raises(ValueError):
        asyncio.run(service.complete_training_session(
            "missing-session",
            TrainingOutcome(
                performance_score=1.0, supervisor_feedback="x",
                errors_count=0, tasks_completed=0, total_tasks=1,
                capabilities_developed=[], capability_gaps_remaining=[])))

    # Approve once, then a second approval of the same proposal is refused.
    proposal = asyncio.run(service.start_training(
        "student-1", "supervisor-1", reason="onboarding"))
    asyncio.run(service.approve_training(proposal.id, "supervisor-1"))
    with pytest.raises(ValueError):
        asyncio.run(service.approve_training(proposal.id, "supervisor-1"))

    # A session completed with no linked evidence cannot promote.
    db.add(AgentRegistry(
        id="student-2", name="Second Hire", category="Operations",
        module_path="tests.student", class_name="StudentAgent",
        status="student", confidence_score=0.5, capabilities=[],
        workspace_id="default", tenant_id="default",
    ))
    db.commit()
    second = asyncio.run(service.start_training(
        "student-2", "supervisor-1", reason="second round"))
    session = asyncio.run(service.approve_training(second.id, "supervisor-1"))
    from core.student_training_service import InsufficientTrainingEvidenceError

    with pytest.raises(InsufficientTrainingEvidenceError):
        asyncio.run(service.complete_training_session(
            session.id,
            TrainingOutcome(
                performance_score=1.0,
                supervisor_feedback="no evidence recorded",
                errors_count=0,
                tasks_completed=3,
                total_tasks=3,
                capabilities_developed=[],
                capability_gaps_remaining=[],
            ),
        ))
    agent = db.query(AgentRegistry).filter(
        AgentRegistry.id == "student-2").first()
    assert agent.status == "student"


def test_repeated_start_reuses_the_proposal_without_a_duplicate_session(db):
    _student(db)
    service = StudentTrainingService(db)
    first = asyncio.run(service.start_training(
        "student-1", "supervisor-1", reason="onboarding"))
    second = asyncio.run(service.start_training(
        "student-1", "supervisor-1", reason="retry"))
    assert second.id == first.id
    assert db.query(AgentProposal).count() == 1
    assert db.query(TrainingSession).count() == 0

    asyncio.run(service.approve_training(first.id, "supervisor-1"))
    assert db.query(TrainingSession).count() == 1
