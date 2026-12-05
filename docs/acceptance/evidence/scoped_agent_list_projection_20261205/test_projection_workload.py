from core.database import get_db
from core.models import AgentRegistry
from tests.integration.performance.test_api_latency_benchmarks import scoped_agent_benchmark


def test_agent_catalog_with_configuration(benchmark, scoped_agent_benchmark):
    client, _, visible = scoped_agent_benchmark
    session = client.app.dependency_overrides[get_db]()
    try:
        db = next(session)
        db.query(AgentRegistry).update(
            {AgentRegistry.configuration: {"synthetic_context": "0123456789abcdef" * 4096}},
            synchronize_session=False)
        db.commit()
    finally:
        session.close()

    def read():
        response = client.get("/api/agents/")
        assert response.status_code == 200
        rows = response.json()["data"]
        assert {row["id"] for row in rows} == visible
        assert all(set(row) == {"id", "name", "description", "status",
                               "last_run", "category"} for row in rows)
    benchmark.pedantic(read, rounds=80, iterations=1, warmup_rounds=8)
