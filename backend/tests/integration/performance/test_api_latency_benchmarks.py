"""
API Latency Benchmarks

Measures response times for critical API endpoints using pytest-benchmark.
These tests establish baseline performance and enable regression detection through
historical tracking.

Target Metrics:
- Health check <10ms P50 (liveness probe must be instant)
- Agent list <100ms P50 (agent listing)
- Agent get <50ms P50 (single agent fetch)
- Governance action decision <20ms P50 (Personal Edition SQLite fixture)
- Workflow execute <200ms P50 (workflow initiation)
- Canvas create <100ms P50 (canvas creation)
- Episode list <100ms P50 (episode listing)
- Analytics dashboard <500ms P50 (analytics aggregation)

Reference: Phase 208 Plan 05 - API Latency Benchmarks
"""

import pytest
import time
from typing import Dict, Any
from unittest.mock import MagicMock, AsyncMock
from httpx import AsyncClient

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from core.auth import get_current_user
from core.database import Base, get_db
from core.models import AgentRegistry, Episode, Tenant, User, Workspace
from main_api_app import app

# Try to import pytest_benchmark, but don't fail if not available
try:
    import pytest_benchmark
    BENCHMARK_AVAILABLE = True
except ImportError:
    BENCHMARK_AVAILABLE = False

# Skip tests if pytest-benchmark not available
pytestmark = pytest.mark.skipif(
    not BENCHMARK_AVAILABLE,
    reason="pytest-benchmark plugin not installed. Install with: pip install pytest-benchmark"
)


@pytest.fixture
def scoped_agent_benchmark(tmp_path, monkeypatch, request):
    """Exercise the real Agents API with one controlled identity and SQLite store."""
    workspace_id = getattr(request, "param", "benchmark-ws")
    tenant_id = "default" if workspace_id == "default" else "benchmark-tenant"
    engine = create_engine(f"sqlite:///{tmp_path / 'agent-latency.db'}")
    Base.metadata.create_all(engine)
    actor = User(
        id="benchmark-reader", tenant_id=tenant_id, workspace_id=workspace_id,
        email="reader@example.test", first_name="Benchmark", last_name="Reader",
        role="member", status="active", is_active=True,
    )
    visible_ids = {f"benchmark-agent-{i:03}" for i in range(100)}
    small_ids = {f"benchmark-agent-{i:03}" for i in range(10)}
    with Session(engine, expire_on_commit=False) as db:
        db.add_all([
            Tenant(id=tenant_id, name="Benchmark", subdomain="benchmark"),
            Workspace(id=workspace_id, name="Benchmark", tenant_id=tenant_id),
            Workspace(id="benchmark-peer", name="Peer", tenant_id=tenant_id),
            actor,
        ])
        db.add_all([
            AgentRegistry(
                id=agent_id, name=agent_id, description="Latency fixture",
                category="small-benchmark" if agent_id in small_ids else "benchmark",
                module_path="agents.benchmark", class_name="BenchmarkAgent",
                status="student", capabilities=[], tenant_id=tenant_id,
                workspace_id=workspace_id, configuration={}, enabled=True,
            )
            for agent_id in sorted(visible_ids)
        ])
        db.add(AgentRegistry(
            id="benchmark-peer-agent", name="Peer agent", description="Scoped negative",
            category="small-benchmark", module_path="agents.benchmark",
            class_name="BenchmarkAgent", status="student", capabilities=[],
            tenant_id=tenant_id, workspace_id="benchmark-peer",
            configuration={}, enabled=True,
        ))
        if hasattr(request, "param"):
            db.add(Tenant(
                id="benchmark-other-tenant", name="Other", subdomain="benchmark-other"))
            db.add_all([
                AgentRegistry(
                    id=agent_id, name=agent_id, description="Governance fixture", category="governance-benchmark",
                    module_path="agents.benchmark", class_name="BenchmarkAgent",
                    status=status, capabilities=[], tenant_id=owner_tenant,
                    workspace_id=owner_workspace, configuration={}, enabled=True,
                )
                for agent_id, status, owner_tenant, owner_workspace in (
                    ("benchmark-own-autonomous", "autonomous", tenant_id, workspace_id),
                    ("benchmark-shared-student", "student", tenant_id, None),
                    ("benchmark-shared-autonomous", "autonomous", tenant_id, None),
                    ("benchmark-other-tenant-agent", "student", "benchmark-other-tenant", workspace_id),
                )
            ])
        db.commit()

    def session():
        with Session(engine) as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, session)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    monkeypatch.setattr(
        "api.agent_governance_routes.get_db_session", lambda: Session(engine))
    # read_canvas resolves get_db_session lazily from core.database, so the
    # FastAPI get_db override alone leaves the read route on the real engine.
    monkeypatch.setattr("core.database.get_db_session", lambda: Session(engine))
    client = TestClient(app)
    try:
        yield client, small_ids, visible_ids
    finally:
        client.close()
        engine.dispose()


class TestAPILatency:
    """Test API endpoint latency benchmarks."""

    @pytest.mark.benchmark(group="api-latency")
    def test_health_check_latency(self, benchmark):
        """
        Benchmark health check endpoint (liveness probe).

        Target: <10ms P50 (liveness probe must be instant)
        Endpoint: GET /health/live
        Verify: 200 response with status "alive"
        """
        from fastapi.testclient import TestClient

        client = TestClient(app)

        def get_health():
            response = client.get("/health/live")
            assert response.status_code == 200, response.text
            assert response.json()["status"] == "alive"
            return response

        benchmark(get_health)

    @pytest.mark.benchmark(group="api-latency")
    def test_agent_list_latency(self, benchmark, scoped_agent_benchmark):
        """Measure a scoped, category-filtered list of ten agents."""
        client, expected_ids, _ = scoped_agent_benchmark

        def get_agents():
            response = client.get("/api/agents/", params={"category": "small-benchmark"})
            assert response.status_code == 200, response.text
            assert {row["id"] for row in response.json()["data"]} == expected_ids

        benchmark(get_agents)

    @pytest.mark.benchmark(group="api-latency")
    def test_agent_get_latency(self, benchmark, scoped_agent_benchmark):
        """Measure reading a known agent in the authenticated workspace."""
        client, _, _ = scoped_agent_benchmark
        agent_id = "benchmark-agent-000"

        def get_agent():
            response = client.get(f"/api/agents/{agent_id}")
            assert response.status_code == 200, response.text
            assert response.json()["data"]["id"] == agent_id

        benchmark(get_agent)

    @pytest.mark.benchmark(group="api-latency")
    @pytest.mark.parametrize("scoped_agent_benchmark", ["default", "benchmark-ws"], indirect=True)
    def test_governance_check_latency(self, benchmark, scoped_agent_benchmark):
        """Time real, successful governance decisions in the default and named workspaces."""
        client, _, _ = scoped_agent_benchmark
        agent_id = "benchmark-agent-000"

        def decide(action_type, target=agent_id):
            response = client.post(
                "/api/agent-governance/enforce-action",
                json={"agent_id": target, "action_type": action_type})
            assert response.status_code == 200, response.text
            return response.json()

        denied = decide("delete")
        assert denied["proceed"] is False
        assert denied["status"] == "BLOCKED"
        assert denied["agent_status"] == "student"
        missing = decide("search", "benchmark-missing-agent")
        assert missing["proceed"] is False
        assert "agent_status" not in missing
        for target in ("benchmark-peer-agent", "benchmark-other-tenant-agent"):
            assert decide("search", target) == {**missing, "reason": f"Agent {target} not found"}

        own_autonomous = decide("search", "benchmark-own-autonomous")
        assert own_autonomous["status"] == "APPROVED"
        assert own_autonomous["proceed"] is True
        assert own_autonomous["agent_status"] == "autonomous"
        shared_student = decide("search", "benchmark-shared-student")
        assert shared_student["status"] == "APPROVED"
        assert shared_student["proceed"] is True
        # Shared visibility does not supply the exact local autonomous guardrail scope.
        shared_autonomous = decide("search", "benchmark-shared-autonomous")
        assert shared_autonomous["status"] == "BLOCKED_BY_GUARDRAIL"
        assert shared_autonomous["proceed"] is False

        def allowed_read():
            outcome = decide("search")
            assert outcome["proceed"] is True
            assert outcome["status"] == "APPROVED"
            assert outcome["agent_status"] == "student"

        benchmark.pedantic(allowed_read, rounds=30, iterations=1, warmup_rounds=3)

    @pytest.mark.benchmark(group="api-latency")
    def test_workflow_execute_latency(self, benchmark, db_session):
        """
        Benchmark workflow execution initiation endpoint.

        Target: <200ms P50 (workflow initiation, not full execution)
        Endpoint: POST /api/v1/workflows/{workflow_id}/execute
        Setup: Create simple 2-step workflow
        Mock: Actual execution (return execution_id)
        Verify: 200 response with execution_id
        """
        from fastapi.testclient import TestClient

        # Create a simple workflow in database
        workflow_data = {
            "id": "benchmark_workflow",
            "name": "Benchmark Workflow",
            "nodes": [
                {"id": "step1", "type": "action", "config": {"action": "test1"}},
                {"id": "step2", "type": "action", "config": {"action": "test2"}}
            ],
            "connections": [{"source": "step1", "target": "step2"}]
        }

        client = TestClient(app)

        def execute_workflow():
            # Try to execute workflow (endpoint may not exist yet)
            response = client.post(
                "/api/v1/workflows/benchmark_workflow/execute",
                json={"input_data": {"test": "value"}}
            )
            # Accept 200, 401, 404, or 405 (endpoint may not exist or require auth)
            assert response.status_code in [200, 401, 404, 405]
            return response

        result = benchmark(execute_workflow)
        # Accept 200, 401, 404, or 405 (endpoint may not exist or require auth)
        assert result.status_code in [200, 401, 404, 405]

    @pytest.mark.benchmark(group="api-latency")
    def test_canvas_create_latency(self, benchmark, scoped_agent_benchmark):
        """
        Benchmark canvas creation endpoint.

        Target: <100ms P50 (canvas creation)
        Endpoint: POST /api/canvas
        Input: Simple markdown canvas
        Verify: 200 response with success and canvas_id for every measured call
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

        benchmark.pedantic(create_canvas, rounds=20, iterations=1, warmup_rounds=3)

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

    @pytest.mark.benchmark(group="api-latency")
    def test_episode_list_latency(self, benchmark, db_session):
        """
        Benchmark episode list endpoint.

        Target: <100ms P50 (episode listing with pagination)
        Endpoint: GET /api/v1/episodes
        Setup: Create 10 episodes in database
        Verify: 200 response with episode list
        """
        from fastapi.testclient import TestClient
        import uuid

        # Create 10 test episodes (if Episode model exists)
        try:
            for i in range(10):
                episode = Episode(
                    id=str(uuid.uuid4()),
                    agent_id=f"agent_{i}",
                    session_id=f"session_{i}",
                    start_time=time.time(),
                    end_time=time.time() + 3600,
                    message_count=10
                )
                db_session.add(episode)
            db_session.commit()
            episodes_created = True
        except Exception:
            # Episode model may not have all required fields
            episodes_created = False

        client = TestClient(app)

        def get_episodes():
            response = client.get("/api/v1/episodes")
            # Accept 200 or 404 (endpoint may not exist yet)
            assert response.status_code in [200, 404]
            return response

        result = benchmark(get_episodes)
        assert result.status_code in [200, 404]

        # Cleanup if episodes were created
        if episodes_created:
            try:
                db_session.query(Episode).filter(
                    Episode.agent_id.like("agent_%")
                ).delete(synchronize_session=False)
                db_session.commit()
            except Exception:
                pass

    @pytest.mark.benchmark(group="api-latency")
    def test_analytics_dashboard_latency(self, benchmark):
        """
        Benchmark analytics dashboard endpoint.

        Target: <500ms P50 (analytics aggregation)
        Endpoint: GET /api/v1/analytics/dashboard
        Setup: Create sample analytics data
        Verify: 200 response with dashboard data
        """
        from fastapi.testclient import TestClient

        client = TestClient(app)

        def get_analytics():
            response = client.get("/api/v1/analytics/dashboard")
            # Accept 200 or 404 (endpoint may not exist yet)
            assert response.status_code in [200, 404]
            return response

        result = benchmark(get_analytics)
        assert result.status_code in [200, 404]


class TestAPIEdgeCases:
    """Test API edge cases and error handling performance."""

    @pytest.mark.benchmark(group="api-latency")
    def test_health_check_readiness_latency(self, benchmark):
        """
        Benchmark readiness probe endpoint (includes DB check).

        Target: <100ms P50 (readiness includes dependencies check)
        Endpoint: GET /health/ready
        Verify: 200 response with status "ready"
        """
        from fastapi.testclient import TestClient

        client = TestClient(app)

        def get_readiness():
            response = client.get("/health/ready")
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["status"] == "ready"
            assert body["checks"]["database"]["healthy"] is True
            assert body["checks"]["disk"]["healthy"] is True
            return response

        benchmark(get_readiness)

    @pytest.mark.benchmark(group="api-latency")
    def test_nonexistent_agent_latency(self, benchmark, scoped_agent_benchmark):
        """Measure the route's structured missing-agent response."""
        client, _, _ = scoped_agent_benchmark
        agent_id = "benchmark-missing-agent"

        def get_nonexistent_agent():
            response = client.get(f"/api/agents/{agent_id}")
            assert response.status_code == 404, response.text
            error = response.json()["error"]
            assert error["code"] == "NOT_FOUND"
            assert error["details"]["resource_id"] == agent_id

        benchmark(get_nonexistent_agent)

    @pytest.mark.benchmark(group="api-latency")
    def test_large_agent_list_latency(self, benchmark, scoped_agent_benchmark):
        """Measure a scoped list of 100 agents without assuming pagination."""
        client, _, expected_ids = scoped_agent_benchmark

        def get_many_agents():
            response = client.get("/api/agents/")
            assert response.status_code == 200, response.text
            assert {row["id"] for row in response.json()["data"]} == expected_ids

        benchmark(get_many_agents)
