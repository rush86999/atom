"""Dependency direction and deterministic scheduling; no execution claim."""
import itertools
import pytest
from core.coordination_planning import dynamic_dependency_order


def test_supplier_precedes_consumer_and_new_ready_ties_follow_roster():
    roster = ['consumer', 'supplier', 'unrelated']
    assert dynamic_dependency_order(roster, {
        'unrelated': [], 'consumer': ['supplier'], 'supplier': []
    }) == ['supplier', 'consumer', 'unrelated']


def test_opaque_identities_and_exact_degree_three_are_preserved():
    roster = [' x ', 'x', 'a', 'b']
    graph = {' x ': ['x', 'a', 'b'], 'x': [], 'a': [], 'b': []}
    assert dynamic_dependency_order(roster, graph) == ['x', 'a', 'b', ' x ']
    assert graph[' x '] == ['x', 'a', 'b']


@pytest.mark.parametrize('roster,graph', [
    ([], {}), ([''], {'': []}), (['a', 'a'], {'a': []}),
    (['a'], {}), (['a'], {'a': [], 'unknown': []}),
    (['a'], {'a': ['unknown']}), (['a'], {'a': ['a']}),
    (['a', 'b'], {'a': ['b', 'b'], 'b': []}),
    (['a', 'b'], {'a': ['b'], 'b': ['a']}),
    (['a'], {'a': 'a'}), (['a'], {'a': [None]}),
    (['a','b','c','d','e'], {'a':['b','c','d','e'],'b':[],'c':[],'d':[],'e':[]}),
])
def test_invalid_graph_is_refused(roster, graph):
    with pytest.raises(ValueError, match='invalid dynamic dependency graph'):
        dynamic_dependency_order(roster, graph)


def test_all_four_node_dags_choose_first_available_original_roster_node():
    nodes = ['z', ' a ', 'a', 'q']
    edges = list(itertools.combinations(nodes, 2))
    for mask in range(1 << len(edges)):
        graph = {n: [] for n in nodes}
        for bit, (consumer, supplier) in enumerate(edges):
            if mask & (1 << bit):
                graph[consumer].append(supplier)
        for roster in itertools.permutations(nodes):
            expected = []
            while len(expected) < len(nodes):
                expected.append(next(n for n in roster if n not in expected
                                     and all(p in expected for p in graph[n])))
            assert dynamic_dependency_order(roster, graph) == expected
