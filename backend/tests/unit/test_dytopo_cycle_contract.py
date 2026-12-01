"""Actual topology consumer must return a DAG for adversarial similarities."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import networkx as nx
import pytest
from core import dytopo_router as module
from core.dytopo_router import DyTopoRouter


def assert_dag(adjacency):
    graph = nx.DiGraph()
    graph.add_nodes_from(adjacency)
    graph.add_edges_from((src, dst) for src, destinations in adjacency.items() for dst in destinations)
    assert nx.is_directed_acyclic_graph(graph), adjacency
    assert all(len(destinations) <= 3 for destinations in adjacency.values()), adjacency


@pytest.mark.asyncio
@pytest.mark.parametrize('count', [2, 3, 5])
async def test_served_topology_rejects_mutual_similarity_cycles(monkeypatch, count):
    monkeypatch.setattr(module, 'DYTOPO_ROUTING_ENABLED', True)
    llm = SimpleNamespace(
        generate_structured_response=AsyncMock(return_value={'query_need': 'need', 'key_offer': 'offer'}),
        generate_embeddings_batch=AsyncMock(side_effect=lambda texts: [[1., 0.] for text in texts]))
    router = DyTopoRouter(db=None, llm=llm)
    agents = [SimpleNamespace(id=str(i), name=str(i)) for i in range(count)]
    result = await router.compute_round_topology('controlled-cycle', agents, None)
    assert result['enabled'] is True and result['embeddings_cached'] is True
    assert llm.generate_structured_response.await_count == count
    assert llm.generate_embeddings_batch.await_count == 2
    assert sum(map(len, result['adjacency'].values())) > 0
    assert_dag(result['adjacency'])


def test_transitive_back_edge_refused_without_removing_forward_work():
    router = DyTopoRouter(db=None, llm=None)
    result = router._gate_edges([[0., .9, 0.], [0., 0., .9], [.9, 0., 0.]],
        threshold=.72, agent_ids=['A', 'B', 'C'], visited=set(), max_out_degree=3)
    assert result == {'A': ['B'], 'B': ['C'], 'C': []}
    assert_dag(result)


def test_duplicate_physical_ids_cannot_create_logical_self_edge():
    result = DyTopoRouter(db=None, llm=None)._gate_edges([[1.] * 3] * 3,
        threshold=.72, agent_ids=['A', 'A', 'B'], visited=set(), max_out_degree=3)
    assert_dag(result)
    assert result == {'A': ['B'], 'B': []}


def test_valid_weighted_forward_edges_preserve_rank_threshold_and_visited():
    router = DyTopoRouter(db=None, llm=None)
    result = router._gate_edges([[0., .8, .95, .71], [0., 0., .9, 0.], [0.] * 4, [0.] * 4],
        threshold=.72, agent_ids=['A', 'B', 'C', 'D'], visited=set(), max_out_degree=3)
    assert result == {'A': ['C', 'B'], 'B': ['C'], 'C': [], 'D': []}
    assert_dag(result)
    visited = router._gate_edges([[0., .8, .95]], threshold=.72,
        agent_ids=['A', 'B', 'C'], visited={'C'}, max_out_degree=3)
    assert visited['A'] == ['B']
