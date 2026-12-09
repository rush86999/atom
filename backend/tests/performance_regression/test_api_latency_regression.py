"""
API Latency Regression Tests

Detects performance regressions in API endpoint response times by comparing
current benchmark results against historical baselines.

Tests:
- GET /api/agents/ - Agent list endpoint (target: <50ms)
- GET /health/live - Health check endpoint (target: <10ms)
- POST /api/agents/{id}/run - Agent admission endpoint (target: <200ms)
- POST /api/canvas - Canvas creation endpoint (target: <100ms)

Uses pytest-benchmark for historical tracking and check_regression fixture
to fail tests when performance degrades beyond 20% threshold. The API P50
values are the benchmark medians.

Baselines stored in performance_baseline.json:
- api_get_agents_latency: 0.050s (50ms)
- api_health_check_latency: 0.005s (5ms)
- api_agent_execute_latency: 0.200s (200ms)
- api_canvas_create_latency: 0.100s (100ms)

Writes run against the scoped integration benchmark fixture's scratch SQLite
store. Only background agent execution is stubbed; admission and persistence
remain the real product paths.

Reference: Phase 243 Plan 02 - Performance Regression Detection
"""

import pytest
from uuid import uuid4

import api.agent_routes as agent_routes
import core.database as database_module
from core.models import AgentJob, AgentRegistry, AuditLog
from fastapi.testclient import TestClient
from main_api_app import app

# Reuse the established scoped Agents API fixture (isolated SQLite store plus
# one authenticated workspace identity) from the integration benchmarks.
from tests.integration.performance.test_api_latency_benchmarks import (
    scoped_agent_benchmark,
)

# Try to import pytest_benchmark, but don't fail if not available
try:
    import pytest_benchmark
    BENCHMARK_AVAILABLE = True
except ImportError:
    BENCHMARK_AVAILABLE = False

# Skip all tests if pytest-benchmark is not available
pytestmark = [
    pytest.mark.skipif(
        not BENCHMARK_AVAILABLE,
        reason="pytest-benchmark plugin not installed. Install with: pip install pytest-benchmark",
    ),
    pytest.mark.performance_regression,
]


@pytest.mark.benchmark(group="api-latency")
def test_api_get_agents_latency(benchmark, scoped_agent_benchmark, check_regression):
    """
    Benchmark GET /api/agents/ endpoint.

    Target: <50ms P50 (agent listing with 10 records)
    Endpoint: GET /api/agents/?category=small-benchmark
    Baseline: api_get_agents_latency (0.050s)
    Threshold: 20% regression

    Test Quality Standards (TQ-01):
    - Clear objective: Measure agent list API latency
    - Documented target: <50ms P50
    - Baseline value: 0.050s (50ms)
    - Test isolation: scoped scratch SQLite store from the benchmark fixture
    - Benchmark grouping: @pytest.mark.benchmark(group="api-latency")
    """
    client, expected_ids, _ = scoped_agent_benchmark

    def get_agents():
        response = client.get(
            "/api/agents/", params={"category": "small-benchmark"}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert {row["id"] for row in body["data"]} == expected_ids
        return response

    benchmark(get_agents)

    # Check P50 regression: should not be >20% slower than baseline
    check_regression(
        benchmark.stats.stats.median, "api_get_agents_latency", threshold=0.2
    )


@pytest.mark.benchmark(group="api-latency")
def test_api_health_check_latency(benchmark, check_regression):
    """
    Benchmark GET /health/live endpoint.

    Target: <10ms P50 (liveness probe must be instant)
    Endpoint: GET /health/live
    Baseline: api_health_check_latency (0.005s)
    Threshold: 20% regression

    Test Quality Standards (TQ-01):
    - Clear objective: Measure health check latency (critical for K8s liveness probes)
    - Documented target: <10ms P50
    - Baseline value: 0.005s (5ms)
    - No database setup required (lightweight endpoint)
    - Benchmark grouping: @pytest.mark.benchmark(group="api-latency")
    """
    client = TestClient(app)

    def get_health():
        response = client.get("/health/live")
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "alive"
        return response

    benchmark(get_health)

    # Check P50 regression: should not be >20% slower than baseline
    check_regression(
        benchmark.stats.stats.median, "api_health_check_latency", threshold=0.2
    )


@pytest.mark.benchmark(group="api-latency")
def test_api_agent_execute_latency(
    benchmark, scoped_agent_benchmark, monkeypatch, check_regression
):
    """
    Benchmark POST /api/agents/{id}/run endpoint.

    Target: <200ms P50 (agent admission and dispatch initiation)
    Endpoint: POST /api/agents/{id}/run
    Baseline: api_agent_execute_latency (0.200s)
    Threshold: 20% regression

    Note: Only the background execution task is stubbed to keep the model
    provider out of the benchmark. Admission, durable AgentJob creation,
    audit persistence and the dispatch boundary remain real product code.

    Test Quality Standards (TQ-01):
    - Clear objective: Measure agent admission API latency (not agent runtime)
    - Documented target: <200ms P50
    - Baseline value: 0.200s (200ms)
    - Mocked execution: Only agent_routes.execute_agent_task
    - Test isolation: scoped scratch SQLite store, bounded write rounds
    - Benchmark grouping: @pytest.mark.benchmark(group="api-latency")
    """
    client, _, _ = scoped_agent_benchmark
    agent_id = "benchmark-agent-000"
    dispatch_calls = []

    async def stub_dispatch(agent_id, parameters, execution_context=None):
        dispatch_calls.append((agent_id, dict(parameters)))
        assert execution_context and execution_context.get("job_id")
        return {"status": "success", "final_output": "stub"}

    monkeypatch.setattr(agent_routes, "execute_agent_task", stub_dispatch)

    job_ids = []
    operation_ids = []

    def execute_agent():
        operation_id = f"perf-run-{uuid4()}"
        response = client.post(
            f"/api/agents/{agent_id}/run",
            params={"operation_id": operation_id},
            json={"parameters": {"task_input": "latency"}},
        )
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["agent_id"] == agent_id
        assert data["job_id"]
        assert data["verification"]["status"] == "verified"
        job_ids.append(data["job_id"])
        operation_ids.append(operation_id)
        return response

    # Each round is a real write, so keep the number of admissions bounded.
    benchmark.pedantic(execute_agent, rounds=10, iterations=1, warmup_rounds=2)

    # Check P50 regression: should not be >20% slower than baseline
    check_regression(
        benchmark.stats.stats.median, "api_agent_execute_latency", threshold=0.2
    )

    # Read the last measured admission back outside the timed calls to confirm
    # the durable write and the completed background dispatch.
    session = database_module.get_db_session()
    try:
        job = session.query(AgentJob).filter(
            AgentJob.id == job_ids[-1]
        ).one()
        assert job.agent_id == agent_id
        assert job.status == "success"
        stored_agent = session.query(AgentRegistry).filter(
            AgentRegistry.id == agent_id
        ).one()
        assert stored_agent.status == "student"
        audit = session.query(AuditLog).filter(
            AuditLog.id == f"agent:run:{operation_ids[-1]}"
        ).one()
        assert audit.action == "agent_run_admitted"
    finally:
        session.close()

    assert len(dispatch_calls) == len(job_ids)


@pytest.mark.benchmark(group="api-latency")
def test_api_canvas_create_latency(
    benchmark, scoped_agent_benchmark, check_regression
):
    """
    Benchmark POST /api/canvas endpoint.

    Target: <100ms P50 (canvas creation)
    Endpoint: POST /api/canvas
    Baseline: api_canvas_create_latency (0.100s)
    Threshold: 20% regression

    Test Quality Standards (TQ-01):
    - Clear objective: Measure canvas creation API latency
    - Documented target: <100ms P50
    - Baseline value: 0.100s (100ms)
    - Test isolation: scoped scratch SQLite store, bounded write rounds
    - Persistence: last measured canvas is read back outside the timed calls
    - Benchmark grouping: @pytest.mark.benchmark(group="api-latency")
    """
    client, _, _ = scoped_agent_benchmark
    title = "Benchmark canvas"
    created_ids = []

    def create_canvas():
        response = client.post(
            "/api/canvas",
            json={"title": title, "canvas_type": "markdown"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["success"] is True
        assert body["canvas_id"]
        created_ids.append(body["canvas_id"])
        return response

    # Each round is a real write, so keep the number of creations bounded.
    benchmark.pedantic(create_canvas, rounds=20, iterations=1, warmup_rounds=3)

    # Check P50 regression: should not be >20% slower than baseline
    check_regression(
        benchmark.stats.stats.median, "api_canvas_create_latency", threshold=0.2
    )

    # Read the last measured creation back through the normal read route,
    # outside the timed calls, to confirm it was actually persisted.
    detail = client.get(f"/api/canvas/{created_ids[-1]}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    # read_canvas returns this schema at the top level (no canvas/data
    # wrapper), so assert it directly rather than unwrapping.
    assert body["success"] is True
    assert body["canvas_id"] == created_ids[-1]
    assert body["canvas_type"] == "markdown"
    assert body["title"] == title
    assert body["action_type"] == "create"
    assert body["audit_id"]


class TestAPIQualityTargets:
    """
    Verify API quality targets are documented and achievable.

    These tests validate that the performance targets are reasonable
    and that the baseline values are correctly defined.
    """

    def test_api_get_agents_baseline_exists(self, performance_baseline):
        """Verify api_get_agents_latency baseline is defined."""
        assert "api_get_agents_latency" in performance_baseline
        assert performance_baseline["api_get_agents_latency"] == 0.050

    def test_api_health_check_baseline_exists(self, performance_baseline):
        """Verify api_health_check_latency baseline is defined."""
        assert "api_health_check_latency" in performance_baseline
        assert performance_baseline["api_health_check_latency"] == 0.005

    def test_api_agent_execute_baseline_exists(self, performance_baseline):
        """Verify api_agent_execute_latency baseline is defined."""
        assert "api_agent_execute_latency" in performance_baseline
        assert performance_baseline["api_agent_execute_latency"] == 0.200

    def test_api_canvas_create_baseline_exists(self, performance_baseline):
        """Verify api_canvas_create_latency baseline is defined."""
        assert "api_canvas_create_latency" in performance_baseline
        assert performance_baseline["api_canvas_create_latency"] == 0.100
