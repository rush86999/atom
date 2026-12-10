import importlib.util
from pathlib import Path

import pytest
from unittest.mock import MagicMock, AsyncMock, patch

from core.agent_graphrag_service import AgentGraphRAGService
from core.models import AgentRegistry, PromotionHistory


def _load_qualification_join_fixtures():
    module_path = (
        Path(__file__).resolve().parents[2]
        / "api"
        / "test_graduation_qualification_join.py"
    )
    spec = importlib.util.spec_from_file_location(
        "_graduation_qualification_join_fixture", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_qualification_join = _load_qualification_join_fixtures()
world = _qualification_join.world
qualify = _qualification_join.qualify
promote = _qualification_join.promote
AGENT = _qualification_join.AGENT
SUPERVISOR = _qualification_join.SUPERVISOR


def test_graduation_triggered_consolidation(world):
    qualify(world)
    mock_manager = MagicMock()
    mock_consolidator = MagicMock()
    mock_consolidator.consolidate_memories = AsyncMock(return_value=5)

    with patch("core.agent_graduation_service.POMDP_AVAILABLE", True), \
         patch("core.agent_graduation_service.get_memory_manager",
               return_value=mock_manager), \
         patch("core.memory.pomdp_memory_framework.MemoryConsolidation",
               return_value=mock_consolidator):
        result = promote(world.client(), world.token(SUPERVISOR))
        assert result["status"] == 200, result
        assert result["json"]["data"]["promoted"] is True

    mock_consolidator.consolidate_memories.assert_awaited_once_with(AGENT)
    with world.Session() as db:
        agent = db.get(AgentRegistry, AGENT)
        assert agent.status == "intern"
        assert db.query(PromotionHistory).filter(
            PromotionHistory.agent_id == AGENT).count() == 1


@pytest.mark.asyncio
async def test_hybrid_graphrag_episodic_context():
    db = MagicMock()
    # Setup AgentGraphRAGService
    service = AgentGraphRAGService(db=db, workspace_id="ws1", agent_id="agent1")
    
    # Mock GraphRAG Engine query response (query is async → AsyncMock;
    # a sync MagicMock returns a plain dict that `await` cannot consume).
    service.graphrag.query = AsyncMock(return_value={
        "mode": "global",
        "answer": "Leiden Community Summary on Sorting Algorithms."
    })
    
    # Mock MemoryManager and recall_hypothesis_trajectory
    mock_manager = MagicMock()
    mock_manager.recall_hypothesis_trajectory.return_value = {
        "winning_trajectory": [{"step": 1, "action": "quicksort"}],
        "pruned_failure_branches": ["bubblesort"]
    }
    
    with patch("core.memory.pomdp_memory_framework.get_memory_manager", return_value=mock_manager):
        res = await service.get_hybrid_context(query="optimize sort")
        
        assert res["has_results"] is True
        assert "Leiden Community Summary" in res["context"]
        assert "quicksort" in res["context"]
        assert "bubblesort" in res["context"]
        assert res["recalled_trajectory"] is not None
