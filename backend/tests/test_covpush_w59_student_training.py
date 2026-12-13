"""Coverage wave 59 — core/student_training_service.py (13% → 90%+).

create_training_proposal (missing agent, full flow), approve_training
(missing proposal, wrong status, success), complete_training_session
(missing session, confidence boost, proposal completion), training history,
duration estimation (confidence/gaps/similar-agents/learning-rate factors +
missing agent), capability gaps mapping, learning objectives, scenario
template, confidence boost, similar-agents history, learning rate.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest

from core.student_training_service import (
    StudentTrainingService,
    TrainingProposalNotFound,
)
from core.models import (
    AgentProposal,
    AgentStatus,
    BlockedTriggerContext,
    TriggerSource,
)
from tests.test_promotion_evidence_gate import (
    db,
    _grant_qualification,
    _hire,
    _run_session,
    _seed_episodes,
)


def _agent(**kw):
    base = dict(id="a1", name="Agent 1", category="Finance",
                status=AgentStatus.STUDENT.value, confidence_score=0.3,
                module_path="core.agents.generic_agent",
                class_name="GenericAgent", workspace_id="default",
                tenant_id="default")
    base.update(kw)
    return SimpleNamespace(**base)


def _trigger(**kw):
    base = dict(agent_id="a1", trigger_type="agent_message",
                trigger_context={"message": "help"}, user_id="u1")
    base.update(kw)
    return SimpleNamespace(**base)


def _proposal(**kw):
    base = dict(id="p1", agent_id="a1", agent_name="Agent 1",
                proposal_type="workflow", title="Training Proposal",
                description="d", status="pending", tenant_id="default",
                workspace_id="default", proposal_data={})
    base.update(kw)
    return MagicMock(**base)


def _session(**kw):
    base = dict(id="s1", agent_id="a1", proposal_id="p1",
                status="completed", performance_score=0.8,
                duration_seconds=7200, tenant_id="default",
                workspace_id="default", started_at=None)
    base.update(kw)
    return MagicMock(**base)


def _arm_evidence_queries(db):
    """Round-86 evidence gate adds count()/all() queries (sessions, episodes,
    success ratio, mentor candidates) that plain Mock chains can't serve."""
    chain = db.query.return_value.filter.return_value
    chain.count.return_value = 10
    chain.all.return_value = []
    chain.order_by.return_value.all.return_value = []
    chain.order_by.return_value.limit.return_value.all.return_value = []
    return db


@pytest.fixture
def _svc_base():
    return StudentTrainingService(_arm_evidence_queries(Mock()))


@pytest.fixture
def _training_authority_doubles(monkeypatch, _svc_base):
    """Keep mocked service/arithmetic coverage while authority is real-tested
    in tests/api/test_web_training_proposal_authority.py."""
    actor = SimpleNamespace(
        id="u1", role="team_lead", status="active", is_active=True,
        tenant_id="default", workspace_id="default")
    monkeypatch.setattr(_svc_base, "_current_actor", lambda *a, **k: actor)
    def _get(self, proposal_id, user_id, require_supervisor=False):
        proposal = self.db.query(AgentProposal).filter(
            AgentProposal.id == proposal_id).first()
        if proposal is None:
            raise TrainingProposalNotFound(proposal_id)
        return proposal, SimpleNamespace(
            id=getattr(proposal, "agent_id", "a1"), tenant_id="default",
            workspace_id="default", user_id="u1", status="student"), actor
    monkeypatch.setattr(StudentTrainingService, "get_training_proposal", _get)
    monkeypatch.setattr(StudentTrainingService, "_claim_supervisor", lambda self, a: True)
    monkeypatch.setattr(StudentTrainingService, "_claim_agent_target", lambda self, a: True)
    _svc_base.db.execute.return_value.rowcount = 1
    return _svc_base


@pytest.fixture
def _virgin_deployment(monkeypatch):
    """These suites mock the whole db and sequence query-chain returns;
    the mentor bootstrap's ledger pre-check would consume one. Pin it to
    "virgin deployment" so the meta-agent bootstrap behaves as before."""
    monkeypatch.setattr(
        StudentTrainingService, "_meta_has_any_domain_record", lambda self: False
    )


@pytest.fixture
def svc(_training_authority_doubles, _virgin_deployment):
    return _training_authority_doubles


@pytest.fixture
def _promotion_supervisor(db):
    """Non-autouse wrapper around the reference suite's autouse fixture."""
    from tests.test_promotion_evidence_gate import _seed_promotion_users
    _seed_promotion_users(db)


class TestCreateProposal:
    async def test_missing_agent_raises(self, svc):
        svc.db.query.return_value.filter.return_value.first.return_value = None
        with pytest.raises(ValueError):
            await svc.create_training_proposal(_trigger())

    async def test_full_flow(self, svc):
        svc.db.query.return_value.filter.return_value.order_by.return_value.first.return_value = None
        svc.db.query.return_value.filter.return_value.first.return_value = _agent(user_id="u1")
        with patch.object(svc, "_identify_capability_gaps",
                          new=AsyncMock(return_value=["task_execution"])), \
             patch.object(svc, "_generate_learning_objectives",
                          new=AsyncMock(return_value=["obj1"])), \
             patch.object(svc, "estimate_training_duration",
                          new=AsyncMock(return_value=SimpleNamespace(
                              estimated_hours=40.0, confidence=0.6,
                              reasoning="r", similar_agents=[],
                              min_hours=28.0, max_hours=60.0))):
            proposal = await svc.create_training_proposal(_trigger())
        assert proposal.agent_id == "a1"
        assert "Training Proposal" in proposal.title


class TestApproveTraining:
    async def test_missing_proposal_raises(self, svc):
        svc.db.query.return_value.filter.return_value.first.return_value = None
        with pytest.raises(ValueError):
            await svc.approve_training("p1", "u1")

    async def test_wrong_status_raises(self, svc):
        svc.db.query.return_value.filter.return_value.first.return_value = \
            _proposal(status="approved")
        with pytest.raises(ValueError):
            await svc.approve_training("p1", "u1")

    async def test_success(self, db, _promotion_supervisor):
        agent = _hire(db)
        service = StudentTrainingService(db)
        blocked = BlockedTriggerContext(
            agent_id=agent.id, agent_name=agent.name,
            agent_maturity_at_block=AgentStatus.STUDENT.value,
            confidence_score_at_block=agent.confidence_score,
            trigger_source=TriggerSource.WORKFLOW_ENGINE.value,
            trigger_type="agent_message",
            trigger_context={"data": "test"},
            routing_decision="training", block_reason="Test block")
        db.add(blocked)
        db.commit()
        proposal = await service.create_training_proposal(blocked)
        session = await service.approve_training(proposal.id, "supervisor", None)
        assert session.agent_id == agent.id
        assert session.proposal_id == proposal.id


class TestCompleteTraining:
    async def test_missing_session_raises(self, svc):
        svc.db.query.return_value.filter.return_value.first.return_value = None
        with pytest.raises(ValueError):
            await svc.complete_training_session(
                "s1", MagicMock(performance_score=0.9, tasks_completed=5))

    async def test_success_with_confidence_boost(self, db, _promotion_supervisor):
        agent = _hire(db, confidence=0.3)
        with patch.object(StudentTrainingService,
                          "_calculate_confidence_boost", return_value=0.1):
            result = await _run_session(db, agent)
        db.refresh(agent)
        assert result["session_id"]
        assert agent.confidence_score == pytest.approx(0.4)


class TestDurationEstimate:
    async def test_missing_agent_raises(self, svc):
        svc.db.query.return_value.filter.return_value.first.return_value = None
        with pytest.raises(ValueError):
            await svc.estimate_training_duration("a1", ["g1"], "intern")

    async def test_with_history_and_fast_learning(self, svc):
        agent = _agent(confidence_score=0.4)
        svc.db.query.return_value.filter.return_value.first.return_value = agent
        with patch.object(svc, "_get_similar_agents_training_history",
                          new=AsyncMock(return_value=[
                              {"agent_id": "x", "duration_hours": 30.0,
                               "session_count": 2}])), \
             patch.object(svc, "_calculate_learning_rate",
                          new=AsyncMock(return_value=1.5)):
            est = await svc.estimate_training_duration("a1", ["g1", "g2"], "intern")
        assert est.estimated_hours > 0
        assert est.min_hours < est.estimated_hours < est.max_hours
        assert est.confidence > 0.5
        assert "1.5" in est.reasoning

    async def test_without_history(self, svc):
        agent = _agent(confidence_score=0.3)
        svc.db.query.return_value.filter.return_value.first.return_value = agent
        with patch.object(svc, "_get_similar_agents_training_history",
                          new=AsyncMock(return_value=[])), \
             patch.object(svc, "_calculate_learning_rate",
                          new=AsyncMock(return_value=1.0)):
            est = await svc.estimate_training_duration("a1", [], "intern")
        assert est.estimated_hours > 0
        assert est.confidence == 0.5


class TestHelpers:
    async def test_capability_gaps_mapping(self, svc):
        gaps = await svc._identify_capability_gaps(
            _agent(), _trigger(trigger_type="form_submit"))
        assert "data_validation" in gaps
        assert "financial_analysis" in gaps  # category Finance

    async def test_capability_gaps_unknown(self, svc):
        gaps = await svc._identify_capability_gaps(
            _agent(category="Unknown"), _trigger(trigger_type="mystery"))
        assert gaps == []

    async def test_learning_objectives(self, svc):
        objectives = await svc._generate_learning_objectives(
            _agent(), _trigger(), ["gap_one", "gap_two"])
        assert "Understand agent_message execution flow" in objectives
        assert "Develop proficiency in gap one" in objectives
        assert "Accurately process financial data" in objectives

    def test_scenario_template(self, svc):
        t = svc._select_scenario_template(_trigger(trigger_type="workflow_trigger"))
        assert isinstance(t, str) and t
        t2 = svc._select_scenario_template(_trigger(trigger_type="unknown"))
        assert isinstance(t2, str)

    def test_confidence_boost(self, svc):
        assert svc._calculate_confidence_boost(1.0) > svc._calculate_confidence_boost(0.2)
        assert svc._calculate_confidence_boost(0.0) == 0.05
        assert svc._calculate_confidence_boost(0.4) == 0.10
        assert svc._calculate_confidence_boost(0.6) == 0.15
        assert svc._calculate_confidence_boost(0.9) == 0.20

    async def test_similar_agents_history(self, svc):
        similar = _agent(category="Finance", status=AgentStatus.INTERN.value,
                         confidence_score=0.8)
        svc.db.query.return_value.filter.return_value.all.side_effect = [
            [similar], [_session(duration_seconds=5400)]]
        history = await svc._get_similar_agents_training_history("Finance", "intern")
        assert len(history) == 1
        assert history[0]["duration_hours"] == 1.5

    async def test_learning_rate(self, svc):
        svc.db.query.return_value.filter.return_value.all.return_value = []
        assert await svc._calculate_learning_rate("a1") == 1.0
        svc.db.query.return_value.filter.return_value.all.return_value = [
            _session(performance_score=0.7), _session(performance_score=1.4)]
        rate = await svc._calculate_learning_rate("a1")
        assert rate == pytest.approx(1.5)


class TestHistoryAndPromotion:
    async def test_training_history(self, svc):
        proposal = MagicMock(title="T", proposal_data={"capability_gaps": ["g"]})
        svc.db.query.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value = [
            _session(completed_at=None)]
        svc.db.query.return_value.filter.return_value.first.return_value = proposal
        history = await svc.get_training_history("a1")
        assert len(history) == 1
        assert history[0]["proposal_title"] == "T"

    async def test_promotion_path(self, db, monkeypatch, _promotion_supervisor):
        monkeypatch.delenv("ATOM_PROMOTION_MIN_TRAINING_SESSIONS", raising=False)
        monkeypatch.delenv("ATOM_PROMOTION_MIN_EPISODES", raising=False)
        agent = _hire(db)
        _seed_episodes(db, agent.id, successes=9, failures=1)

        for _ in range(2):
            await _run_session(db, agent)
            db.refresh(agent)
            assert agent.status == AgentStatus.STUDENT.value

        result = await _run_session(db, agent)
        assert result["promoted_to_intern"] is False
        assert result["promotion"]["ready"] is True
        assert result["promotion"]["assessment"]["state"] == "unresolved_missing"
        db.refresh(agent)
        assert agent.status == AgentStatus.STUDENT.value

        receipt_id = _grant_qualification(db, agent)
        result = await _run_session(db, agent)
        assert result["promoted_to_intern"] is True
        assert result["promotion"]["transition"]["status"] == "verified"
        db.refresh(agent)
        assert agent.status == AgentStatus.INTERN.value
        assert agent.last_exam_id == receipt_id
        assert receipt_id
