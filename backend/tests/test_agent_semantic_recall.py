import threading
from unittest.mock import AsyncMock, Mock, patch

import pytest


@pytest.mark.asyncio
async def test_agent_semantic_search_leaves_event_loop():
    from core.agent_world_model import WorldModelService

    caller_thread = threading.get_ident()
    search_calls = []
    formula_calls = []

    def fake_search(*args, **kwargs):
        table_name = kwargs.get("table_name") or kwargs.get("table")
        if table_name is None and args:
            table_name = args[0]
        search_calls.append((table_name, threading.get_ident()))
        return []

    def fake_search_formulas(*args, **kwargs):
        formula_calls.append(threading.get_ident())
        return []

    service = WorldModelService.__new__(WorldModelService)
    mock_lancedb_handler = Mock(workspace_id="ws")
    mock_lancedb_handler.search = Mock(side_effect=fake_search)
    service.db = mock_lancedb_handler
    service.table_name = "agent_experience"
    service.facts_table_name = "business_facts"

    agent = Mock()
    agent.id = "agent_sales"
    agent.category = "Sales"

    with patch("core.graphrag_engine.graphrag_engine") as mock_graph, \
            patch("core.formula_memory.get_formula_manager") as mock_fm, \
            patch("core.agent_world_model.SessionLocal") as mock_db, \
            patch(
                "core.episode_retrieval_service.EpisodeRetrievalService"
            ) as mock_ep:
        mock_graph.get_context_for_ai = AsyncMock(return_value="")
        mock_fm.return_value.search_formulas = Mock(
            side_effect=fake_search_formulas
        )
        mock_session = Mock()
        mock_session.query.return_value.filter.return_value.order_by \
            .return_value.limit.return_value.all.return_value = []
        mock_db.return_value = mock_session
        mock_ep.return_value.retrieve_contextual = AsyncMock(
            return_value={"episodes": []}
        )

        await service.recall_experiences(
            agent=agent,
            current_task_description="customer outreach",
            limit=5,
        )

    await service.get_experience_statistics(agent_id=agent.id)
    observed_tables = {table_name for table_name, _ in search_calls}
    assert {"agent_experience", "documents", "business_facts"} <= observed_tables
    assert search_calls, "expected semantic searches to be invoked"
    assert all(
        thread_id != caller_thread for _, thread_id in search_calls
    ), f"semantic searches must run off the event-loop thread: {search_calls}"
    assert formula_calls, "expected formula search to be invoked"
    assert all(
        thread_id != caller_thread for thread_id in formula_calls
    ), f"formula searches must run off the event-loop thread: {formula_calls}"


def test_search_formulas_returns_only_valid_lancedb_hits():
    import math
    from core.formula_memory import FormulaMemoryManager

    m = FormulaMemoryManager("ws")
    m._initialized = True
    m._lancedb = Mock()
    rows = [
        {"metadata": {"formula_id": "dict", "name": "Dict", "description": "d", "expression": "a+b", "parameters": []}, "score": 0.67},
        {"formula_id": "bad-json", "metadata": "{not-json", "score": 0.8},
        {"metadata": '{"formula_id":"legacy","name":"Legacy","description":"d","expression":"x","parameters":[]}', "_distance": 0.25},
        {"metadata": '{"name":"NoId","description":"d","expression":"y","parameters":[]}', "score": 0.9},
        {"metadata": {"formula_id": "nan", "name": "NaN", "description": "d", "expression": "z", "parameters": []}, "score": float("nan")},
    ]

    m._lancedb.search.return_value = rows

    got = m.search_formulas("query")
    ids = [r.get("formula_id") or r.get("id") for r in got]
    scores = {i: r.get("score") for i, r in zip(ids, got)}
    assert set(ids) == {"dict", "legacy"}
    assert scores["dict"] == 0.67
    assert math.isclose(scores["legacy"], 0.75, rel_tol=0, abs_tol=1e-9)
    assert all(math.isfinite(float(s)) for s in scores.values())


def test_search_formulas_db_expression_only_for_authorized_match():
    from types import SimpleNamespace
    from unittest.mock import MagicMock, Mock, patch
    from core.formula_memory import FormulaMemoryManager

    db_rows = [
        SimpleNamespace(id="f1", name="Queried", domain="math", description="d", expression="matched-expression", parameters=[], creator_id="u", tenant_id="ws"),
        SimpleNamespace(id="f2", name="Queried", domain="physics", description="d", expression="wrong-domain", parameters=[], creator_id="u", tenant_id="ws"),
        SimpleNamespace(id="f3", name="Queried", domain="math", description="d", expression="wrong-creator", parameters=[], creator_id="v", tenant_id="ws"),
        SimpleNamespace(id="f4", name="Queried", domain="math", description="d", expression="missing-hit", parameters=[], creator_id="u", tenant_id="ws"),
    ]
    session = MagicMock()
    filt = session.__enter__.return_value.query.return_value.filter.return_value
    filt.all.return_value = db_rows

    rows = [
        {"metadata": {"formula_id": "f1", "name": "Queried", "domain": "math", "description": "d", "parameters": []}, "score": 0.9},
        {"metadata": {"formula_id": "f2", "name": "Queried", "domain": "physics", "description": "d", "parameters": []}, "score": 0.8},
        {"metadata": {"formula_id": "f3", "name": "Queried", "domain": "math", "description": "d", "parameters": []}, "score": 0.7},
    ]


    with patch("core.database.get_db_session", return_value=session):
        m = FormulaMemoryManager("ws")
        m._initialized = True
        m._lancedb = Mock()
        m._lancedb.search.return_value = rows
        got = m.search_formulas("query", domain="math", user_id="u", include_definition=True)

    ids = [r.get("formula_id") or r.get("id") for r in got]
    assert ids == ["f1"]
    assert got[0].get("expression") == "matched-expression"
