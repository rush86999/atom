"""RED tests — STUDENT→INTERN promotion requires real-work evidence, not one
graded rehearsal.

Why: AgentRegistry.confidence_score defaults to 0.5 — exactly the INTERN band
floor — so the FIRST completed training session (min boost +0.05) instantly
promoted a brand-new employee. Promotion was gated purely on a supervisor's
subjective score of a single simulated session with zero production evidence.

Research consensus this violates (2025-26):
- CSA Agentic Trust Framework: tier promotions require quantitative evidence
  over an extended window (compliance/error-rate thresholds), not a review.
- RenLayer Trust Tiers: "trust is earned in production, not in staging";
  promote on demonstrated metrics; demote automatically.
- Progressive Autonomy pattern: advancing without instrumented outcomes
  creates "phantom trust".
- The repo's own higher tiers already agree: graduation needs 10/25/50
  outcome-tracked episodes with intervention caps (agent_graduation_service).

Fix under test: promotion additionally requires (env-tunable)
  - >= ATOM_PROMOTION_MIN_TRAINING_SESSIONS completed sessions (default 3)
  - >= ATOM_PROMOTION_MIN_EPISODES outcome-tracked episodes (default 10)
  - episode success ratio >= ATOM_PROMOTION_MIN_SUCCESS_RATIO (default 0.7)
Confidence still accumulates per session; the response carries a promotion
progress block so UIs can show "2/3 sessions · 7/10 clean runs".

PR #831 added a second, orthogonal requirement: the STUDENT→INTERN tier
change itself is committed through ``commit_qualified_transition``, so the
shared scoped capability-qualification gate must also allow it. Training
readiness alone is necessary but no longer sufficient. The positive fixtures
below therefore drive the same server-owned request -> human review ->
receipt path the product uses; they never fabricate a passed receipt.
"""
import os
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, exc, text
from sqlalchemy.orm import sessionmaker

from api.agent_routes import router as agent_router
from api.episode_routes import router as episode_router
from core import agent_graduation_service
from core.auth import get_current_user
from core.database import Base, get_db
from core.models import (
    AgentEpisode,
    AgentExecution,
    AgentProposal,
    AgentRegistry,
    AgentStatus,
    BlockedTriggerContext,
    TriggerSource,
    User,
)
from core.personal_scope import resolve_tenant_id, resolve_workspace_id
from core.student_training_service import (
    InsufficientTrainingEvidenceError,
    StudentTrainingService,
    TrainingAuthorityError,
    TrainingOutcome,
)


@pytest.fixture
def db():
    fd, db_path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        echo=False,
    )
    for table in Base.metadata.sorted_tables:
        try:
            table.create(engine, checkfirst=True)
        except (exc.NoReferencedTableError, Exception):
            continue
    session = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed_promotion_users(db):
    if db.get(User, "supervisor") is None:
        db.add(User(
            id="supervisor", email="supervisor@example.invalid",
            hashed_password="h", first_name="Supervisor", last_name="One",
            role="team_lead", status="active", is_active=True,
            tenant_id=None, workspace_id=None,
        ))
        db.commit()
    # Qualification approval requires AGENT_MANAGE (team_lead does not have
    # it); keep a separate admin reviewer, matching the real approvals queue.
    if db.get(User, "qualification-reviewer") is None:
        db.add(User(
            id="qualification-reviewer", email="reviewer@example.invalid",
            hashed_password="h", first_name="Qualification",
            last_name="Reviewer", role="admin", status="active",
            is_active=True, tenant_id=None, workspace_id=None,
        ))
        db.commit()


@pytest.fixture(autouse=True)
def _promotion_supervisor(db):
    _seed_promotion_users(db)


def _hire(db, agent_id="sales-rep-1", confidence=0.5, user_id="supervisor"):
    agent = AgentRegistry(
        id=agent_id,
        name="Sales Development Rep",
        category="Sales",
        module_path="core.generic_agent",
        class_name="GenericAgent",
        status=AgentStatus.STUDENT.value,
        confidence_score=confidence,
        user_id=user_id,
    )
    db.add(agent)
    db.commit()
    return agent


def _seed_episodes(db, agent_id, successes, failures=0, started_at=None):
    """Seed outcome-tracked episodes. ``started_at`` defaults to an hour ago
    so pre-seeded history stays OUTSIDE any session's evidence window; the
    in-session evidence helper stamps work inside the window instead."""
    started_at = started_at or (datetime.now(timezone.utc) - timedelta(hours=1))
    for i in range(successes):
        db.add(AgentEpisode(
            agent_id=agent_id,
            tenant_id="t1",
            maturity_at_time=AgentStatus.STUDENT.value,
            outcome="success",
            success=True,
            status="completed",
            started_at=started_at,
        ))
    for i in range(failures):
        db.add(AgentEpisode(
            agent_id=agent_id,
            tenant_id="t1",
            maturity_at_time=AgentStatus.STUDENT.value,
            outcome="failure",
            success=False,
            status="completed",
            started_at=started_at,
        ))
    db.commit()


async def _run_session(db, agent, score=0.9, successes=3, failures=0):
    """Approve a proposal, have the hire record ``successes``/``failures``
    work runs INSIDE the session window, then complete it. Completion is
    graded on those recorded runs, not on ``score`` (which the backend only
    accepts up to the evidence ratio)."""
    service = StudentTrainingService(db)
    blocked = BlockedTriggerContext(
        agent_id=agent.id,
        agent_name=agent.name,
        agent_maturity_at_block=AgentStatus.STUDENT.value,
        confidence_score_at_block=agent.confidence_score,
        trigger_source=TriggerSource.WORKFLOW_ENGINE.value,
        trigger_type="agent_message",
        trigger_context={"data": "test"},
        routing_decision="training",
        block_reason="Test block",
    )
    db.add(blocked)
    db.commit()
    proposal = await service.create_training_proposal(blocked)
    assert proposal.user_id == agent.user_id == "supervisor"
    session = await service.approve_training(proposal.id, "supervisor", None)
    _seed_episodes(
        db, agent.id, successes, failures,
        started_at=datetime.now(timezone.utc))
    return await service.complete_training_session(session.id, TrainingOutcome(
        performance_score=score,
        supervisor_feedback="ok",
        errors_count=0,
        tasks_completed=10,
        total_tasks=10,
        capabilities_developed=["crm"],
        capability_gaps_remaining=[],
    ), actor_id="supervisor")


def _client(db, user_id="supervisor"):
    """Real API surface under the same scratch DB and supervisor identity."""
    app = FastAPI()
    app.include_router(episode_router)
    app.include_router(agent_router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: db.get(User, user_id)
    return TestClient(app)


def _grant_qualification(
    db, agent, target="INTERN", completed_at=None, requester="supervisor"
):
    """Request -> human review -> server-owned receipt, through the API.

    The graduation contract requires a passed, scoped capability
    qualification for every upward transition. This seeds a real held-out
    execution and exercises the same endpoints the UI uses, so the receipt is
    produced by the server (not written by the test).
    """
    execution = AgentExecution(
        id=f"exec-{uuid.uuid4().hex[:10]}",
        agent_id=agent.id,
        tenant_id=resolve_tenant_id(agent),
        workspace_id=resolve_workspace_id(agent),
        status="completed",
        input_summary="held-out qualification task",
        result_summary="actual durable qualification output",
        completed_at=(
            completed_at if completed_at is not None else datetime.now()
        ),
    )
    db.add(execution)
    db.commit()

    client = _client(db, user_id=requester)
    requested = client.post(
        "/api/episodes/graduation/qualification/request",
        json={
            "agent_id": agent.id,
            "target_maturity": target,
            "evidence_refs": [
                {"kind": "agent_execution", "id": execution.id}
            ],
            "rubric_version": "heldout-v1",
        },
    )
    assert requested.status_code == 200, requested.text
    action_id = requested.json()["data"]["action_id"]

    approved = _client(db, user_id="qualification-reviewer").post(
        f"/api/agents/approvals/{action_id}",
        json={"decision": "approved", "feedback": "held-out work reviewed"},
    )
    assert approved.status_code == 200, approved.text
    resume = (approved.json().get("data") or {}).get("resume") or {}
    assert resume.get("resumed") is True, approved.json()
    db.expire_all()
    db.refresh(agent)
    return resume.get("receipt_id")


def test_qualification_timestamp_eq_matches_sqlite_datetime_forms(db):
    """SQLite may keep whole-second DATETIME text without ``.000000`` while
    the ORM writes six fractional digits. The qualification receipt's frozen
    ``str(datetime)`` must match both, without matching an adjacent
    microsecond, NULL, or malformed timestamp text.
    """
    agent = _hire(db)
    frozen = datetime(2026, 1, 2, 3, 4, 5)

    def _insert_raw(execution_id, completed_at):
        db.execute(
            text(
                f"INSERT INTO {AgentExecution.__table__.name} "
                "(id, agent_id, tenant_id, workspace_id, status, "
                "input_summary, result_summary, completed_at) "
                "VALUES (:id, :agent_id, :tenant_id, :workspace_id, :status, "
                ":input_summary, :result_summary, :completed_at)"
            ),
            {
                "id": execution_id,
                "agent_id": agent.id,
                "tenant_id": resolve_tenant_id(agent),
                "workspace_id": resolve_workspace_id(agent),
                "status": "completed",
                "input_summary": "held-out qualification task",
                "result_summary": "actual durable qualification output",
                "completed_at": completed_at,
            },
        )

    # Whole-second text exactly as SQLite may store it; the raw insert
    # bypasses the ORM's DATETIME bind processor.
    _insert_raw("exec-whole-second", str(frozen))
    _insert_raw("exec-malformed", "not-a-timestamp")
    for execution_id, completed_at in (
        ("exec-orm-zero", frozen),  # ORM stores ...05.000000
        ("exec-microsecond", frozen + timedelta(microseconds=1)),
        ("exec-null", None),
    ):
        db.add(AgentExecution(
            id=execution_id,
            agent_id=agent.id,
            tenant_id=resolve_tenant_id(agent),
            workspace_id=resolve_workspace_id(agent),
            status="completed",
            input_summary="held-out qualification task",
            result_summary="actual durable qualification output",
            completed_at=completed_at,
        ))
    db.commit()

    matched = {
        execution.id
        for execution in db.query(AgentExecution).filter(
            agent_graduation_service._qualification_timestamp_eq(
                db, AgentExecution.completed_at, str(frozen)
            )
        )
    }
    assert matched == {"exec-whole-second", "exec-orm-zero"}


@pytest.mark.asyncio
async def test_one_session_never_promotes_a_fresh_hire(db, monkeypatch):
    """The core regression: perfect score on first session != promotion."""
    monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
    monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
    agent = _hire(db)

    result = await _run_session(db, agent, score=1.0)

    assert result["promoted_to_intern"] is False
    db.refresh(agent)
    assert agent.status == AgentStatus.STUDENT.value
    # Confidence still moved — evidence gate is orthogonal to confidence.
    assert agent.confidence_score > 0.5
    assert "sessions" in result["promotion"]["reason"] \
        or "episodes" in result["promotion"]["reason"]


@pytest.mark.asyncio
async def test_three_sessions_earn_readiness_then_qualification_promotes(db, monkeypatch):
    monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
    monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
    agent = _hire(db)
    _seed_episodes(db, agent.id, successes=9, failures=1)  # ratio 0.9

    for _ in range(2):
        await _run_session(db, agent)
        db.refresh(agent)
        assert agent.status == AgentStatus.STUDENT.value

    result = await _run_session(db, agent)  # third session

    # Readiness is satisfied, but the tier change still needs the shared
    # scoped qualification receipt (PR #831).
    assert result["promoted_to_intern"] is False
    assert result["promotion"]["ready"] is True
    assert result["promotion"]["pathway"] == "self_directed"
    assert result["promotion"]["assessment"]["required"] is True
    assert result["promotion"]["assessment"]["state"] == "unresolved_missing"
    db.refresh(agent)
    assert agent.status == AgentStatus.STUDENT.value

    # The normal server-owned request -> review -> receipt path unlocks the
    # transition that the clean record already earned.
    receipt_id = _grant_qualification(db, agent)
    result = await _run_session(db, agent)  # qualified completion

    assert result["promoted_to_intern"] is True
    assert result["promotion"]["transition"]["status"] == "verified"
    db.refresh(agent)
    assert agent.status == AgentStatus.INTERN.value
    assert agent.last_exam_id == receipt_id


@pytest.mark.asyncio
async def test_poor_work_record_blocks_promotion_despite_sessions(db, monkeypatch):
    monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
    monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
    agent = _hire(db)
    _seed_episodes(db, agent.id, successes=5, failures=5)  # ratio 0.5 < 0.7

    for _ in range(3):
        # The in-session work is poor too — successes lift nothing.
        result = await _run_session(db, agent, successes=2, failures=1)

    assert result["promoted_to_intern"] is False
    db.refresh(agent)
    assert agent.status == AgentStatus.STUDENT.value


@pytest.mark.asyncio
async def test_env_knobs_relax_readiness_but_not_qualification(db, monkeypatch):
    monkeypatch.setenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", "1")
    monkeypatch.setenv("ATOM_PROMOTION_MIN_EPISODES", "2")
    monkeypatch.setenv("ATOM_PROMOTION_MIN_SUCCESS_RATIO", "0.5")
    agent = _hire(db)
    _seed_episodes(db, agent.id, successes=1, failures=1)  # ratio 0.5 passes

    result = await _run_session(db, agent)

    assert result["promoted_to_intern"] is False
    assert result["promotion"]["ready"] is True
    assert result["promotion"]["assessment"]["state"] == "unresolved_missing"

    receipt_id = _grant_qualification(db, agent)
    result = await _run_session(db, agent)

    assert result["promoted_to_intern"] is True
    assert result["promotion"]["transition"]["status"] == "verified"
    db.refresh(agent)
    assert agent.status == AgentStatus.INTERN.value
    assert agent.last_exam_id == receipt_id


@pytest.mark.asyncio
async def test_progress_block_reports_evidence_counts(db, monkeypatch):
    monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
    monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
    agent = _hire(db)
    _seed_episodes(db, agent.id, successes=4, failures=0)

    result = await _run_session(db, agent)

    promo = result["promotion"]
    assert promo["training_sessions"] == 1
    assert promo["required_training_sessions"] == 3
    # 4 seeded history runs + 3 in-session evidence runs
    assert promo["episodes"] == 7
    assert promo["required_episodes"] == 10


@pytest.mark.asyncio
async def test_automatic_proposal_uses_assigned_owner_not_requested_by(db):
    """An automated proposal belongs to the hire's assigned owner even when
    the trigger context carries a different requesting supervisor."""
    agent = _hire(
        db, agent_id="owned-agent", user_id="qualification-reviewer"
    )
    service = StudentTrainingService(db)
    blocked = SimpleNamespace(
        agent_id=agent.id,
        trigger_type="agent_message",
        trigger_context={"requested_by": "supervisor"},
        proposal_id="proposal-owned-agent",
    )

    proposal = await service.create_training_proposal(blocked)

    assert proposal.user_id == "qualification-reviewer"


@pytest.mark.asyncio
async def test_ownerless_automatic_proposal_raises_and_creates_nothing(db):
    """An ownerless hire cannot borrow a supervisor identity from the trigger
    context; automated creation is refused before any proposal is written."""
    agent = _hire(db, agent_id="ownerless-agent", user_id=None)
    service = StudentTrainingService(db)
    blocked = SimpleNamespace(
        agent_id=agent.id,
        trigger_type="agent_message",
        trigger_context={"requested_by": "supervisor"},
        proposal_id="proposal-ownerless-agent",
    )

    with pytest.raises(TrainingAuthorityError):
        await service.create_training_proposal(blocked)

    assert db.query(AgentProposal).filter(
        AgentProposal.agent_id == agent.id
    ).count() == 0


# ---------------------------------------------------------------------------
# System-agent exemption: atom_main / Chat Assistant are the bootstrapping
# pathway — the platform's own agents must not be trapped behind the
# apprenticeship evidence floors designed for user-hired employees. That
# readiness exemption is NOT a qualification: PR #831 requires the shared
# scoped capability receipt for every upward tier change.
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_completion_without_evidence_is_rejected(db, monkeypatch):
    """Round 87: no recorded work in the session window -> completion is
    refused and NOTHING mutates (session stays open, agent untouched)."""
    monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
    monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
    agent = _hire(db)

    with pytest.raises(InsufficientTrainingEvidenceError) as exc_info:
        await _run_session(db, agent, successes=0)

    assert exc_info.value.evidence["episodes"] == 0
    assert exc_info.value.evidence["required_episodes"] == 3
    db.refresh(agent)
    assert agent.status == AgentStatus.STUDENT.value
    assert agent.confidence_score == 0.5  # no boost leaked
    from core.models import TrainingSession as TS
    session = db.query(TS).filter(TS.agent_id == agent.id).first()
    assert session.status != "completed"
    assert session.performance_score is None


@pytest.mark.asyncio
async def test_claimed_score_is_capped_by_evidence_ratio(db, monkeypatch):
    """A supervisor typing 0.9 cannot outscore the linked evidence: 1/3
    successful runs caps the recorded performance at ~0.33."""
    monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
    monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
    agent = _hire(db)

    result = await _run_session(
        db, agent, score=0.9, successes=1, failures=2
    )  # evidence ratio 1/3, meets the 3-run floor

    assert result["performance_score"] == pytest.approx(1 / 3)
    from core.models import TrainingSession as TS
    session = db.query(TS).filter(TS.agent_id == agent.id).first()
    assert session.performance_score == pytest.approx(1 / 3)
    recorded = session.outcomes
    assert recorded["supervisor_claimed_performance_score"] == 0.9
    assert recorded["tasks_completed"] == 1
    assert recorded["total_tasks"] == 3


@pytest.mark.asyncio
async def test_evidence_requirement_kill_switch(db, monkeypatch):
    """ATOM_TRAINING_REQUIRE_EVIDENCE=0 restores the legacy behavior for
    deployments that need it — empty sessions complete on the claimed score."""
    monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
    monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
    monkeypatch.setenv("ATOM_TRAINING_REQUIRE_EVIDENCE", "0")
    agent = _hire(db)

    result = await _run_session(db, agent, score=0.9, successes=0)

    assert result["performance_score"] == 0.9
    db.refresh(agent)
    assert agent.confidence_score > 0.5


@pytest.mark.asyncio
async def test_system_chat_assistant_requires_scoped_qualification(db, monkeypatch):
    monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
    monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
    agent = _hire(db, agent_id="chat-assistant-1", confidence=0.5)
    agent.category = "system"
    agent.module_path = "system"
    agent.class_name = "ChatAssistant"
    db.commit()

    result = await _run_session(db, agent)

    # Readiness is exempt for system agents; the tier change is not.
    assert result["promoted_to_intern"] is False
    assert result["promotion"]["ready"] is True
    assert result["promotion"]["pathway"] == "system_agent"
    assert result["promotion"]["assessment"]["state"] == "unresolved_missing"
    db.refresh(agent)
    assert agent.status == AgentStatus.STUDENT.value

    _grant_qualification(db, agent)
    result = await _run_session(db, agent)

    assert result["promoted_to_intern"] is True
    assert result["promotion"]["pathway"] == "system_agent"
    assert result["promotion"]["transition"]["status"] == "verified"
    db.refresh(agent)
    assert agent.status == AgentStatus.INTERN.value


@pytest.mark.asyncio
async def test_atom_main_requires_scoped_qualification(db, monkeypatch):
    monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
    monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
    agent = _hire(db, agent_id="atom_main", confidence=0.5)

    result = await _run_session(db, agent)

    assert result["promoted_to_intern"] is False
    assert result["promotion"]["ready"] is True
    assert result["promotion"]["pathway"] == "system_agent"
    assert result["promotion"]["assessment"]["state"] == "unresolved_missing"

    _grant_qualification(db, agent)
    result = await _run_session(db, agent)

    assert result["promoted_to_intern"] is True
    assert result["promotion"]["pathway"] == "system_agent"
    assert result["promotion"]["transition"]["status"] == "verified"
    db.refresh(agent)
    assert agent.status == AgentStatus.INTERN.value


# ---------------------------------------------------------------------------
# Mentor pathway (1 of many): the meta agent teaches from its own verified
# episode record; mentored sessions graduate on a reduced independent-
# evidence requirement because apprenticeship substitutes part of it.
# ---------------------------------------------------------------------------

def _seed_role_mentor(db, student_category="Sales"):
    """A ROLE-SPECIFIC mentor: senior in the student's own domain with a
    verified win record — not the generic meta agent."""
    mentor = AgentRegistry(
        id="sales-lead-1",
        name="Sales Lead",
        category=student_category,
        module_path="core.generic_agent",
        class_name="GenericAgent",
        status=AgentStatus.AUTONOMOUS.value,
        confidence_score=0.85,
    )
    db.add(mentor)
    db.commit()
    for i in range(3):
        db.add(AgentEpisode(
            agent_id=mentor.id,
            tenant_id="t1",
            maturity_at_time=AgentStatus.AUTONOMOUS.value,
            outcome="success",
            success=True,
            status="completed",
            task_description=f"Qualify inbound lead case {i}",
        ))
    db.commit()
    return mentor


@pytest.mark.asyncio
async def test_mentor_playbook_attached_to_proposal(db, monkeypatch):
    monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
    monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
    mentor = _seed_role_mentor(db)
    agent = _hire(db)  # Sales student -> Sales mentor

    service = StudentTrainingService(db)
    blocked = BlockedTriggerContext(
        agent_id=agent.id,
        agent_name=agent.name,
        agent_maturity_at_block=AgentStatus.STUDENT.value,
        confidence_score_at_block=0.5,
        trigger_source=TriggerSource.WORKFLOW_ENGINE.value,
        trigger_type="agent_message",
        trigger_context={"data": "test"},
        routing_decision="training",
        block_reason="Test block",
    )
    db.add(blocked)
    db.commit()
    proposal = await service.create_training_proposal(blocked)

    assert proposal.proposal_data.get("mentor_taught") is True
    playbook = proposal.proposal_data["mentor_playbook"]
    assert playbook["mentor_id"] == mentor.id
    assert len(playbook["cases"]) == 3


@pytest.mark.asyncio
async def test_generic_meta_agent_does_not_mentor_business_roles(db, monkeypatch):
    """atom_main is a generalist — its orchestration record is not a sales
    curriculum. No role-specific senior -> no playbook, self-directed path."""
    monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
    monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
    # Only the meta agent exists: senior, but WRONG DOMAIN for a Sales hire.
    db.add(AgentRegistry(
        id="atom_main",
        name="Atom",
        category="Meta",
        module_path="core.atom_meta_agent",
        class_name="AtomMetaAgent",
        status=AgentStatus.AUTONOMOUS.value,
        confidence_score=1.0,
    ))
    db.commit()
    agent = _hire(db)

    result = await _run_session(db, agent)

    assert result["promoted_to_intern"] is False
    assert result["promotion"]["pathway"] is None
    assert "[mentor_taught]" in (result["promotion"]["reason"] or "")


@pytest.mark.asyncio
async def test_meta_agent_teaches_system_students(db, monkeypatch):
    """Role-specificity cuts both ways: for system/Meta students the meta
    agent IS the domain expert."""
    monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
    monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
    db.add(AgentRegistry(
        id="atom_main",
        name="Atom",
        category="Meta",
        module_path="core.atom_meta_agent",
        class_name="AtomMetaAgent",
        status=AgentStatus.AUTONOMOUS.value,
        confidence_score=1.0,
    ))
    db.commit()
    agent = _hire(db, agent_id="chat-assistant-2", confidence=0.5)
    agent.category = "system"
    agent.module_path = "system"
    db.commit()

    service = StudentTrainingService(db)
    mentor = service._find_mentor(agent)
    assert mentor is not None and mentor.id == "atom_main"


@pytest.mark.parametrize(
    "microsecond",
    [pytest.param(0, id="whole-second"), pytest.param(1, id="one-microsecond")],
)
@pytest.mark.asyncio
async def test_mentor_pathway_graduates_with_half_the_field_evidence(
    db, monkeypatch, microsecond
):
    """Apprenticeship under a qualified role mentor halves the solo floor;
    the tier change still needs the scoped qualification receipt."""
    monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
    monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
    _seed_role_mentor(db)
    agent = _hire(db)
    _seed_episodes(db, agent.id, successes=4, failures=1)  # ratio .8, only 5 < 10

    for _ in range(2):
        await _run_session(db, agent)
        db.refresh(agent)
        assert agent.status == AgentStatus.STUDENT.value

    result = await _run_session(db, agent)  # third MENTORED session

    assert result["promoted_to_intern"] is False
    assert result["promotion"]["ready"] is True
    assert result["promotion"]["pathway"] == "mentor_taught"
    assert result["promotion"]["assessment"]["state"] == "unresolved_missing"
    db.refresh(agent)
    assert agent.status == AgentStatus.STUDENT.value

    completed_at = (datetime.now() - timedelta(seconds=2)).replace(
        microsecond=microsecond
    )
    _grant_qualification(db, agent, completed_at=completed_at)
    result = await _run_session(db, agent)  # qualified mentored completion

    assert result["promoted_to_intern"] is True
    assert result["promotion"]["pathway"] == "mentor_taught"
    assert result["promotion"]["transition"]["status"] == "verified"
    db.refresh(agent)
    assert agent.status == AgentStatus.INTERN.value


def test_start_training_persists_chat_session_and_canvas_audits(db):
    import asyncio
    from core.models import CanvasAudit, ChatSession, TrainingSession, Tenant, Workspace

    db.connection().exec_driver_sql("PRAGMA foreign_keys=ON")
    assert db.connection().exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    db.add(Tenant(id="default", name="Test", subdomain="training"))
    db.commit()
    db.add(Workspace(id="default", name="Test", tenant_id="default"))
    db.commit()
    agent = _hire(db)
    service = StudentTrainingService(db)
    proposal = asyncio.run(service.start_training(agent.id, "supervisor"))
    session = asyncio.run(service.approve_training(proposal.id, "supervisor"))
    sid = session.id
    with sessionmaker(bind=db.get_bind())() as reader:
        saved = reader.get(TrainingSession, sid)
        assert saved and saved.supervisor_id == "supervisor"
        assert reader.get(ChatSession, sid).user_id == "supervisor"
        audits = reader.query(CanvasAudit).filter_by(session_id=sid).all()
        assert [a.action_type for a in audits].count("training_session_started") == 1
        assert [a.action_type for a in audits].count("session_spawn") == 2
        assert saved.supervisor_guidance["canvas_id"] in {a.canvas_id for a in audits}
