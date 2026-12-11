"""
TDD regression test: POST /workflows/{workflow_id}/schedule only accepted
file-based workflows (workflows.json). DB templates (WorkflowTemplate) — which
can be executed via POST /workflows/{id}/execute — 404'd on schedule. Templates
must be schedulable.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import core.auth
from core import workflow_endpoints
from core.database import get_db


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(workflow_endpoints.router, prefix="/api/v1/workflows")

    def _fake_get_current_user():
        return SimpleNamespace(
            id="u1",
            role="team_lead",
            tenant_id="tenant-1",
            workspace_id="workspace-1",
        )

    app.dependency_overrides[core.auth.get_current_user] = _fake_get_current_user
    return app


def test_schedule_accepts_db_template(app):
    """A DB template definition must be schedulable (not 404)."""
    template = SimpleNamespace(
        id="tpl_1",
        name="Template",
        description="desc",
        is_public=True,
        author_id="u1",
        steps=[{
            "id": "notify",
            "name": "Notify",
            "step_type": "action",
            "service": "email",
            "action": "send",
            "parameters": {"to": "ops@example.test"},
        }],
    )
    fake_db = MagicMock()
    fake_db.query.return_value.filter.return_value.first.return_value = template

    # FastAPI captures the route's get_db when the router is included, so
    # replacing the module attribute after that would leave the captured
    # dependency untouched. Install the request session the supported way.
    app.dependency_overrides[get_db] = lambda: fake_db

    scheduler = MagicMock()
    scheduler.schedule_workflow.return_value = "job_1"

    client = TestClient(app)
    with (
        patch("core.workflow_endpoints.load_workflows", return_value=[]),
        patch("ai.workflow_scheduler.workflow_scheduler", scheduler),
        patch.object(workflow_endpoints.RBACService, "check_permission", return_value=True),
    ):
        resp = client.post(
            "/api/v1/workflows/workflows/tpl_1/schedule",
            json={"trigger_type": "interval", "trigger_config": {"minutes": 30}},
        )

    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "success": True,
        "job_id": "job_1",
        "message": "Workflow scheduled with ID job_1",
    }

    scheduler.schedule_workflow.assert_called_once()
    args, kwargs = scheduler.schedule_workflow.call_args
    assert args[:3] == ("tpl_1", "interval", {"minutes": 30})
    assert kwargs["authorized"] is True
