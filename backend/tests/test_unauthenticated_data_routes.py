"""RED tests — data and action routes that still answered anonymous callers.

Found by the #1515 sweep: the mounted route table of ``main_api_app``, every
route whose resolved dependency tree carries no authenticating dependency,
after the health/status/capability surface that waves 93–105 keep public was
set aside. Three routers were left:

  A — integrations/asana_routes.py. ``get_access_token()`` hands out the one
      application-wide Asana credential (stored by a super_admin) to whoever
      asks — no caller identity is involved. With Asana connected, an
      anonymous caller could read workspaces, projects and tasks and create
      or update tasks and comments as the owner. With nothing connected the
      dependency raises 401, so the routes only LOOKED protected.
  B — enhanced_ai_workflow_endpoints.py and ai_workflow_endpoints.py (both
      mounted at /api/v1/ai). POST /chat, /analyze, /execute and /nlu reached
      ``LLMService.generate`` and the tool-using ReAct loop with no
      authentication. api/ai_workflows_routes.py is the signed-in successor
      (round 37); these two older routers were never aligned.
  C — analytics/routes.py. The reviewer log readback carries WORKFLOW_VIEW,
      but the heatmap and stats over the same ``WorkflowExecutionLog`` rows
      and POST /optimize stayed anonymous. (The heatmap's SUM(CASE ...) was
      also written as ``func.case``, which raised on every call; it is
      repaired here so a signed-in caller really is served.)

TDD: every anonymous assertion here was RED before the fix.
"""

import importlib
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import analytics.routes as analytics_routes
import enhanced_ai_workflow_endpoints as enhanced_ai
import integrations.asana_routes as asana
from core.auth import get_current_user
from core.database import get_db

SIGNED_IN = SimpleNamespace(id="u1", email="u1@example.com", role="member")


def _client(router, user=None, overrides=None):
    app = FastAPI()
    app.include_router(router)
    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
    for dependency, replacement in (overrides or {}).items():
        app.dependency_overrides[dependency] = replacement
    return TestClient(app, raise_server_exceptions=False)


def _routes(router):
    """(method, path) for every mounted route, path params replaced."""
    for route in router.routes:
        if isinstance(route, APIRoute):
            path = re.sub(r"\{[^}]+\}", "1", route.path)
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                yield method, path


def _send(client, method, path):
    if method in ("GET", "DELETE"):
        return client.request(method, path)
    return client.request(method, path, json={})


# --------------------------------------------------------------------------
# A — Asana: one application-wide credential, so sign-in is the only gate
# --------------------------------------------------------------------------

class TestAsanaRouterRequiresSignIn:
    def test_every_route_is_401_for_anonymous_callers(self):
        client = _client(asana.router)
        checked = 0
        for method, path in _routes(asana.router):
            assert _send(client, method, path).status_code == 401, f"{method} {path}"
            checked += 1
        # The whole router, not a sample.
        assert checked >= 18

    def test_stored_credential_is_not_read_for_anonymous_callers(self):
        """The false all-clear: with a token stored, the anonymous answer must
        stay 401 and the stored credential must never be read. The service is
        a stand-in so a regression here can never reach the Asana API."""
        service = MagicMock()
        client = _client(asana.router)
        with patch.object(asana, "asana_service", service), \
             patch.object(asana.token_storage, "get_token",
                          return_value={"access_token": "owner-token"}) as read, \
             patch.object(asana.token_storage, "is_token_expired", return_value=False):
            assert client.get("/api/asana/projects").status_code == 401
            assert client.get("/api/asana/status").status_code == 401
            assert client.post("/api/asana/tasks", json={"name": "x"}).status_code == 401
        read.assert_not_called()
        assert service.get_projects.call_count == 0
        assert service.create_task.call_count == 0

    def test_signed_in_caller_is_still_served(self):
        service = MagicMock()
        service.get_projects = AsyncMock(return_value={"ok": True, "data": [{"gid": "p1"}]})
        service.create_task = AsyncMock(return_value={"ok": True, "data": {"gid": "t1"}})
        client = _client(
            asana.router, user=SIGNED_IN,
            overrides={asana.get_access_token: lambda: "owner-token"},
        )
        with patch.object(asana, "asana_service", service):
            assert client.get("/api/asana/projects").json()["data"] == [{"gid": "p1"}]
            assert client.post("/api/asana/tasks", json={"name": "x"}).json()["data"] == {"gid": "t1"}
        assert service.get_projects.await_args.args[0] == "owner-token"
        assert service.create_task.await_args.args[0] == "owner-token"


# --------------------------------------------------------------------------
# B — /api/v1/ai: both routers, so it holds whichever one matches first
# --------------------------------------------------------------------------

class TestAiWorkflowRoutersRequireSignIn:
    @pytest.mark.parametrize("module_name", [
        "enhanced_ai_workflow_endpoints", "ai_workflow_endpoints",
    ])
    def test_every_route_is_401_for_anonymous_callers(self, module_name):
        module = importlib.import_module(module_name)
        client = _client(module.router)
        checked = 0
        for method, path in _routes(module.router):
            assert _send(client, method, path).status_code == 401, f"{module_name}: {method} {path}"
            checked += 1
        assert checked >= 4

    def test_anonymous_chat_never_reaches_the_model(self):
        service = MagicMock()
        service.analyze_text = AsyncMock(return_value="unreachable")
        with patch.object(enhanced_ai, "ai_service", service):
            resp = _client(enhanced_ai.router).post(
                "/api/v1/ai/chat", json={"message": "hi", "user_id": "anyone"},
            )
        assert resp.status_code == 401
        service.analyze_text.assert_not_awaited()

    def test_signed_in_chat_is_still_answered(self):
        service = MagicMock()
        service.analyze_text = AsyncMock(return_value="hello")
        client = _client(enhanced_ai.router, user=SIGNED_IN)
        with patch.object(enhanced_ai, "ai_service", service):
            resp = client.post("/api/v1/ai/chat", json={"message": "hi", "user_id": "u1"})
        assert resp.status_code == 200
        assert resp.json()["message"] == "hello"


# --------------------------------------------------------------------------
# C — analytics: heatmap, stats and optimize join the log readback's gate
# --------------------------------------------------------------------------

def _log_db():
    """Real aggregate over an in-memory copy of the log table: two steps of
    wf-1, plus a row for another workflow that the heatmap must not count."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from core.models import Base, WorkflowExecutionLog

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine, tables=[WorkflowExecutionLog.__table__])
    maker = sessionmaker(bind=engine)
    with maker() as session:
        session.add_all([
            WorkflowExecutionLog(execution_id="exec-1", workflow_id="wf-1",
                                 step_id="step_run", status="COMPLETED", duration_ms=1000.0),
            WorkflowExecutionLog(execution_id="exec-2", workflow_id="wf-1",
                                 step_id="step_run", status="FAILED", duration_ms=1400.0),
            WorkflowExecutionLog(execution_id="exec-3", workflow_id="wf-1",
                                 step_id="step_notify", status="COMPLETED", duration_ms=200.0),
            WorkflowExecutionLog(execution_id="exec-4", workflow_id="wf-other",
                                 step_id="step_run", status="FAILED", duration_ms=9000.0),
        ])
        session.commit()

    def get_test_db():
        """Shaped like core.database.get_db (a plain generator)."""
        session = maker()
        try:
            yield session
        finally:
            session.close()

    return get_test_db


class TestAnalyticsRoutesRequireSignIn:
    def test_every_route_is_401_for_anonymous_callers(self):
        for router in (analytics_routes.router, analytics_routes.workflow_logs_router):
            client = _client(router)
            paths = list(_routes(router))
            assert paths
            for method, path in paths:
                assert _send(client, method, path).status_code == 401, f"{method} {path}"

    def test_signed_in_member_is_still_served(self):
        client = _client(
            analytics_routes.router, user=SIGNED_IN, overrides={get_db: _log_db()},
        )
        heatmap = client.get("/analytics/workflows/wf-1/heatmap")
        assert heatmap.status_code == 200
        assert heatmap.json() == {
            "step_run": {"avg_duration": 1200.0, "total_runs": 2, "failure_rate": 0.5, "status": "red"},
            "step_notify": {"avg_duration": 200.0, "total_runs": 1, "failure_rate": 0.0, "status": "green"},
        }
        assert client.get("/analytics/stats/glance").json() == {"total_steps_analyzed": 4}

    def test_signed_in_member_can_still_optimize(self):
        client = _client(analytics_routes.router, user=SIGNED_IN)
        with patch("analytics.optimizer.WorkflowOptimizer") as optimizer:
            optimizer.return_value.analyze.return_value = []
            resp = client.post("/analytics/optimize", json={"workflow": {"nodes": [], "edges": []}})
        assert resp.status_code == 200
        assert resp.json() == {"suggestions": []}


# --------------------------------------------------------------------------
# The mounted surface through the real app
# --------------------------------------------------------------------------

class TestMountedInMainApp:
    @pytest.mark.parametrize("method,path", [
        ("GET", "/api/v1/integrations/asana/api/asana/tasks"),
        ("POST", "/api/v1/integrations/asana/api/asana/projects"),
        ("POST", "/api/v1/ai/chat"),
        ("POST", "/api/v1/ai/execute"),
        ("GET", "/api/v1/ai/providers"),
        ("GET", "/api/v1/analytics/analytics/stats/glance"),
        ("GET", "/api/v1/analytics/analytics/workflows/wf-1/heatmap"),
        ("POST", "/api/v1/analytics/analytics/optimize"),
    ])
    def test_anonymous_401(self, method, path):
        from main_api_app import app

        client = TestClient(app, raise_server_exceptions=False)
        assert _send(client, method, path).status_code == 401, f"{method} {path}"
