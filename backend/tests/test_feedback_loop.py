"""Feedback admission reaches the real durable learning aggregate."""
import pytest
from sqlalchemy import update
from core.agent_governance_service import AgentGovernanceService
from core.models import AgentFeedback, AgentLearning, AgentRegistry
from tests.test_agent_feedback_authority_contract import feedback_world
from tests.test_agent_feedback_transaction_contract import world


@pytest.mark.asyncio
async def test_feedback_triggers_learning(world):
    # This is the real scoped transaction, not a query-order MagicMock.
    # world owns a scratch SQLite engine and controls external callbacks only.
    with world.Session() as db:
        db.execute(update(AgentRegistry).where(AgentRegistry.id == "own-agent").values(confidence_score=.5))
        db.commit()
        service = AgentGovernanceService(db)
        feedback = await service.submit_feedback(
            agent_id="own-agent", user_id="reviewer",
            original_output="Incorrect Output", user_correction="Correct Output",
            input_context="Think step 1", operation_id="learning-loop",
        )
        assert isinstance(feedback, AgentFeedback)
        assert feedback.agent_id == "own-agent"
        assert feedback.user_correction == "Correct Output"
    with world.Session() as db:
        learning = db.query(AgentLearning).filter_by(agent_id="own-agent").one()
        assert learning.total_feedback == 1
        assert db.get(AgentRegistry, "own-agent").confidence_score < .5
