from types import SimpleNamespace
import pytest
from unittest.mock import Mock, AsyncMock, patch
from core import dytopo_router as dytopo_module
from core.dytopo_router import DyTopoRouter
class _NoIdAgent(SimpleNamespace):
    """Specialist without an ``id`` attribute (covers getattr fallbacks)."""

class TestDyTopoRouter:
    @pytest.fixture
    def llm(self):
        llm = Mock()
        llm.generate_embeddings_batch = AsyncMock(return_value=[[1.0], [1.0]])
        llm.generate_structured_response = AsyncMock(
            return_value={"query_need": "need", "key_offer": "offer"}
        )
        return llm

    @pytest.fixture
    def router(self, llm, monkeypatch):
        monkeypatch.setattr(dytopo_module, "DYTOPO_ROUTING_ENABLED", True)
        return DyTopoRouter(db=Mock(), llm=llm)

    @staticmethod
    def _agent(agent_id):
        a = Mock()
        a.id = agent_id
        return a

    # -- flag / early returns -----------------------------------------------

    async def test_disabled_with_prior_state_increments_round(self, llm, monkeypatch):
        monkeypatch.setattr(dytopo_module, "DYTOPO_ROUTING_ENABLED", False)
        r = DyTopoRouter(db=Mock(), llm=llm)
        result = await r.compute_round_topology(
            execution_id="e", specialists=[], prior_state={"round": 3}
        )
        assert result == {
            "adjacency": {},
            "round": 4,
            "embeddings_cached": False,
            "enabled": False,
        }

    async def test_enabled_round_increments_from_prior_state(self, router):
        result = await router.compute_round_topology(
            execution_id="e", specialists=[], prior_state={"round": 2}
        )
        assert result["round"] == 3
        assert result["enabled"] is True

    async def test_single_specialist_returns_empty_adjacency(self, router):
        result = await router.compute_round_topology(
            execution_id="e", specialists=[self._agent("A")], prior_state=None
        )
        assert result == {
            "adjacency": {},
            "round": 1,
            "embeddings_cached": False,
            "enabled": True,
        }

    # -- descriptor extraction failure ---------------------------------------

    async def test_descriptor_extraction_failure_falls_back_to_empty(self, router):
        async def boom(agent, observation):
            raise RuntimeError("llm down")

        router.extract_descriptor = boom
        result = await router.compute_round_topology(
            execution_id="e", specialists=[_NoIdAgent(), _NoIdAgent()], prior_state=None
        )
        assert result["enabled"] is True
        assert result["embeddings_cached"] is True
        assert set(result["adjacency"].keys()) == {"0", "1"}

    async def test_extract_descriptor_structured_response_exception(self, router, llm):
        llm.generate_structured_response = AsyncMock(side_effect=RuntimeError("boom"))
        q, k = await router.extract_descriptor(self._agent("A"), {})
        assert (q, k) == ("", "")

    async def test_extract_descriptor_non_dict_response_returns_empty(self, router, llm):
        llm.generate_structured_response = AsyncMock(return_value="not a dict")
        q, k = await router.extract_descriptor(self._agent("A"), {})
        assert (q, k) == ("", "")

    async def test_extract_descriptor_empty_dict_values(self, router, llm):
        llm.generate_structured_response = AsyncMock(
            return_value={"query_need": None, "key_offer": "  "}
        )
        q, k = await router.extract_descriptor(self._agent("A"), {})
        assert (q, k) == ("", "")

    # -- embedding failure ---------------------------------------------------

    async def test_embedding_batch_failure_returns_empty(self, router, llm):
        llm.generate_embeddings_batch = AsyncMock(side_effect=RuntimeError("no embeddings"))
        result = await router.compute_round_topology(
            execution_id="e", specialists=[self._agent("A"), self._agent("B")],
            prior_state=None,
        )
        assert result["adjacency"] == {}
        assert result["embeddings_cached"] is False
        assert result["enabled"] is True

    # -- similarity matrix ---------------------------------------------------

    def test_similarity_matrix_dimension_mismatch_returns_zeros(self, router):
        sim = router._similarity_matrix([[1.0, 2.0], [3.0, 4.0]], [[5.0]])
        assert sim == [[0.0], [0.0]]

    def test_similarity_matrix_non_2d_returns_zeros(self, router):
        sim = router._similarity_matrix([1.0, 2.0], [3.0, 4.0])
        assert sim == [[0.0, 0.0], [0.0, 0.0]]

    def test_similarity_matrix_numpy_error_returns_zeros(self, router):
        with patch.object(dytopo_module.np, "linalg") as linalg_mock:
            linalg_mock.norm.side_effect = ValueError("bad input")
            sim = router._similarity_matrix([[1.0]], [[1.0]])
        assert sim == [[0.0]]

    def test_similarity_matrix_cosine_values(self, router):
        sim = router._similarity_matrix([[1.0, 0.0]], [[1.0, 0.0]])
        assert abs(sim[0][0] - 1.0) < 1e-9

    # -- gating: visited / dedup ---------------------------------------------

    async def test_visited_set_edges_skipped(self, router):
        router._visited["e"] = {"B"}
        result = await router.compute_round_topology(
            execution_id="e", specialists=[self._agent("A"), self._agent("B"),
                                           self._agent("C")],
            prior_state=None,
        )
        adjacency = result["adjacency"]
        assert "B" not in adjacency["A"]
        assert "B" not in adjacency["C"]

    def test_gate_edges_no_duplicates_in_adjacency(self, router):
        """Defensive check: the `dst_id in adjacency[src_id]` guard is
        unreachable (each dst index appears at most once per source row in the
        ranked list) but a duplicate would never be appended anyway."""
        sim = [[1.0, 1.0], [1.0, 1.0]]
        out = router._gate_edges(sim, threshold=0.5, agent_ids=["A", "B"],
                                 visited=set(), max_out_degree=3)
        for dsts in out.values():
            assert len(dsts) == len(set(dsts))

    def test_gate_edges_visited_skip_direct(self, router):
        sim = [[1.0, 1.0, 1.0]]
        out = router._gate_edges(sim, threshold=0.5, agent_ids=["A", "B", "C"],
                                 visited={"B"}, max_out_degree=3)
        assert out["A"] == ["C"]

    def test_gate_edges_breaks_at_out_degree_cap(self, router):
        """A source with more candidates than the cap hits the break guard."""
        sim = [[1.0] * 5] + [[1.0] * 5 for _ in range(4)]
        out = router._gate_edges(sim, threshold=0.5,
                                 agent_ids=["A", "B", "C", "D", "E"],
                                 visited=set(), max_out_degree=2)
        assert len(out['A']) == 2
        assert all(len(dsts) <= 2 for dsts in out.values())
        assert any(not dsts for dsts in out.values())  # A finite DAG has a sink.

    def test_gate_edges_dedup_guard_with_colliding_agent_ids(self, router):
        """The `dst_id in adjacency[src_id]` guard only triggers when two
        specialists share the same id — reachable only via id collision."""
        sim = [[1.0, 1.0, 1.0], [1.0, 1.0, 1.0], [1.0, 1.0, 1.0]]
        out = router._gate_edges(sim, threshold=0.5, agent_ids=["A", "A", "B"],
                                 visited=set(), max_out_degree=3)
        assert out["A"] == ["B"]
        assert out["B"] == []
