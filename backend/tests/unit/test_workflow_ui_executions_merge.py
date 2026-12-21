"""
TDD regression test: the Executions tab only read the orchestrator's in-memory
contexts, so executions started via POST /workflows/{id}/execute (durable
WorkflowEngine → ExecutionStateManager → DB WorkflowExecution table) never
appeared. _merge_persisted_executions must surface them.
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import core.auth
from core import workflow_ui_endpoints
from core.personal_scope import resolve_execution_scope
from core.workflow_endpoints import _db_execution_row_to_dict


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(workflow_ui_endpoints.router, prefix="/api/v1/workflow-ui")

    def _fake_get_current_user():
        return SimpleNamespace(id="u1", role="member", tenant_id=None)

    app.dependency_overrides[core.auth.get_current_user] = _fake_get_current_user
    return app


@pytest.mark.parametrize(
    "status, receipt_workflow, receipt_kind",
    [
        ("RUNNING", "wf_1", None),
        ("COMPLETED", "wf_1", "manual_graph"),
        ("PARTIAL", "wf_1", "manual_graph"),
        ("COMPLETED", "other_workflow", None),
        ("COMPLETED", None, None),
    ],
)
def test_get_executions_includes_persisted_engine_executions(
    app, status, receipt_workflow, receipt_kind
):
    """A durable-engine execution (DB WorkflowExecution row) must appear in
    the Executions tab response."""
    row = SimpleNamespace(
        execution_id="exec_durable_1",
        workflow_id="wf_1",
        status=status,
        input_data='{"foo": "bar"}',
        steps='{"s1": {}}',
        outputs='{"result": "ok"}',
        created_at=datetime.now(timezone.utc),
        completed_at=datetime.now(timezone.utc) if status != "RUNNING" else None,
        context=json.dumps({"_atom_manual_graph": {
            "workflow_id": receipt_workflow,
            "execution_id": "exec_durable_1",
        }}) if receipt_workflow else "{}",
        error=None,
        owner_id="u1",
        user_id="u1",
        tenant_id=None,
    )
    fake_db = MagicMock()
    query_chain = (
        fake_db.query.return_value.filter.return_value
        .order_by.return_value.limit.return_value
    )
    query_chain.all.return_value = [row]
    fake_db.close = MagicMock()

    client = TestClient(app)
    with (
        patch("advanced_workflow_orchestrator.get_orchestrator", return_value=SimpleNamespace(active_contexts={})),
        patch.object(workflow_ui_endpoints, "get_db", return_value=iter([fake_db])),
    ):
        resp = client.get("/api/v1/workflow-ui/executions")

    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    execution, = data["executions"]
    assert execution["execution_id"] == "exec_durable_1"
    assert execution["trigger_data"] == {"foo": "bar"}
    assert "_atom_manual_graph" not in resp.text
    if receipt_kind:
        assert execution["receipt_kind"] == receipt_kind
    else:
        assert "receipt_kind" not in execution


def test_merge_persisted_executions_requires_current_user():
    with pytest.raises(TypeError):
        workflow_ui_endpoints._merge_persisted_executions([])


def _bootstrap_user(**overrides):
    values = {
        "id": "bootstrap-1",
        "email": "admin@example.com",
        "role": "workspace_admin",
        "tenant_id": None,
        "workspace_id": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _ordinary_user(**overrides):
    values = {
        "id": "ordinary-1",
        "email": "ordinary@example.invalid",
        "role": "member",
        "tenant_id": None,
        "workspace_id": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_bootstrap_manual_launch_scope_is_stamped_only_for_bootstrap():
    """The unbound bootstrap admin launches into Personal scope; others keep
    their explicit, partial or absent bindings unchanged."""
    bootstrap = _bootstrap_user()
    assert resolve_execution_scope(bootstrap) == {
        "tenant_id": "default",
        "workspace_id": "default",
        "user_id": "bootstrap-1",
    }
    assert workflow_ui_endpoints._caller_execution_context(bootstrap) == {
        "user_id": "bootstrap-1",
        "tenant_id": "default",
        "workspace_id": "default",
    }

    absent = _ordinary_user()
    assert resolve_execution_scope(absent) == {
        "tenant_id": None,
        "workspace_id": None,
        "user_id": "ordinary-1",
    }

    partial = _ordinary_user(tenant_id="tenant-explicit")
    assert resolve_execution_scope(partial) == {
        "tenant_id": "tenant-explicit",
        "workspace_id": None,
        "user_id": "ordinary-1",
    }

    explicitly_bound_lookalike = _bootstrap_user(
        tenant_id="tenant-explicit", workspace_id="workspace-explicit")
    assert resolve_execution_scope(explicitly_bound_lookalike) == {
        "tenant_id": "tenant-explicit",
        "workspace_id": "workspace-explicit",
        "user_id": "bootstrap-1",
    }


def test_bootstrap_own_persisted_rows_include_stamped_and_legacy_null():
    """Newly stamped own runs and older NULL-tenant own runs stay visible;
    foreign owners/tenants do not."""
    bootstrap = _bootstrap_user()
    for tenant_id in ("default", None):
        row = SimpleNamespace(
            owner_id="bootstrap-1", user_id="bootstrap-1",
            tenant_id=tenant_id,
        )
        assert workflow_ui_endpoints._durable_row_visible_to_user(
            row, bootstrap)
        context = SimpleNamespace(
            user_id="bootstrap-1", tenant_id=tenant_id)
        assert workflow_ui_endpoints._context_visible_to_user(
            context, bootstrap)

    foreign_owner = SimpleNamespace(
        owner_id="other-1", user_id="other-1", tenant_id="default")
    assert not workflow_ui_endpoints._durable_row_visible_to_user(
        foreign_owner, bootstrap)

    foreign_tenant = SimpleNamespace(
        owner_id="bootstrap-1", user_id="bootstrap-1",
        tenant_id="tenant-other")
    assert not workflow_ui_endpoints._durable_row_visible_to_user(
        foreign_tenant, bootstrap)

    # Ordinary users keep the existing exact tenant comparison.
    ordinary = _ordinary_user()
    assert workflow_ui_endpoints._durable_row_visible_to_user(
        SimpleNamespace(
            owner_id="ordinary-1", user_id="ordinary-1", tenant_id=None),
        ordinary)
    assert not workflow_ui_endpoints._durable_row_visible_to_user(
        SimpleNamespace(
            owner_id="ordinary-1", user_id="ordinary-1",
            tenant_id="default"),
        ordinary)


def test_get_executions_dedupes_orchestrator_and_persisted(app):
    """Same execution_id from both sources must appear only once."""
    from core.workflow_ui_endpoints import WorkflowExecution

    existing = WorkflowExecution(
        execution_id="exec_shared",
        workflow_id="wf_1",
        status="running",
        start_time="2024-01-01T00:00:00",
        end_time=None,
        current_step=1,
        total_steps=2,
        trigger_data={},
        results={},
        errors=[],
    )
    row = SimpleNamespace(
        execution_id="exec_shared",
        workflow_id="wf_1",
        status="COMPLETED",
        input_data="{}",
        steps="{}",
        outputs="{}",
        created_at=datetime.now(timezone.utc),
        completed_at=None,
        error=None,
    )
    fake_db = MagicMock()
    query_chain = fake_db.query.return_value.order_by.return_value.limit.return_value
    query_chain.all.return_value = [row]
    fake_db.close = MagicMock()

    # Orchestrator already returns exec_shared; the DB row for the same id
    # must NOT be duplicated.
    orchestrator = SimpleNamespace(active_contexts={})
    client = TestClient(app)
    with (
        patch("advanced_workflow_orchestrator.get_orchestrator", return_value=orchestrator),
        patch.object(workflow_ui_endpoints, "get_db", return_value=iter([fake_db])),
        patch.object(workflow_ui_endpoints, "_merge_persisted_executions", return_value=[existing]),
    ):
        resp = client.get("/api/v1/workflow-ui/executions")

    assert resp.status_code == 200
    data = resp.json()
    assert len(data["executions"]) == 1


_UNCERTAIN_EVENT_RECOVERY = {
    "event": True,
    "crashed": True,
    "requires_reconciliation": True,
    "action_outcome_uncertain": True,
    "action_outcome_status": "action-outcome-uncertain",
    "internal_value": "do-not-project",
}


def _execution_row(
    execution_id="evt_uncertain_1",
    status="FAILED",
    context=None,
):
    return SimpleNamespace(
        execution_id=execution_id,
        workflow_id="wf_1",
        status=status,
        input_data="{}",
        steps="{}",
        outputs="{}",
        created_at=datetime.now(timezone.utc),
        completed_at=None,
        context=context,
        error=None,
        owner_id="u1",
        user_id="u1",
        tenant_id=None,
    )


def test_db_execution_row_projects_only_public_event_reconciliation_flag():
    row = _execution_row(
        context=json.dumps({"_atom_event_recovery": _UNCERTAIN_EVENT_RECOVERY}))
    result = _db_execution_row_to_dict(row)

    assert result["requires_reconciliation"] is True
    assert "_atom_event_recovery" not in result
    assert "do-not-project" not in json.dumps(result)


@pytest.mark.parametrize(
    "execution_id, status, context",
    [
        ("exec_uncertain_1", "FAILED",
         json.dumps({"_atom_event_recovery": _UNCERTAIN_EVENT_RECOVERY})),
        ("evt_uncertain_1", "COMPLETED",
         json.dumps({"_atom_event_recovery": _UNCERTAIN_EVENT_RECOVERY})),
        ("evt_uncertain_1", "FAILED", "{not-json"),
        ("evt_uncertain_1", "FAILED",
         json.dumps({"_atom_event_recovery": "not-a-dict"})),
        ("evt_uncertain_1", "FAILED",
         json.dumps({"_atom_event_recovery": {
             **_UNCERTAIN_EVENT_RECOVERY, "crashed": False}})),
        ("evt_uncertain_1", "FAILED",
         json.dumps({"_atom_event_recovery": {
             **_UNCERTAIN_EVENT_RECOVERY,
             "action_outcome_status": "completed"}})),
    ],
)
def test_db_execution_row_omits_reconciliation_for_other_or_malformed_rows(
    execution_id, status, context
):
    result = _db_execution_row_to_dict(
        _execution_row(execution_id=execution_id, status=status, context=context))

    assert "requires_reconciliation" not in result
    assert "_atom_event_recovery" not in result
    assert "do-not-project" not in json.dumps(result)


@pytest.mark.parametrize(
    "execution_id, status, context, expected",
    [
        ("evt_uncertain_1", "FAILED",
         json.dumps({"_atom_event_recovery": _UNCERTAIN_EVENT_RECOVERY}), True),
        ("evt_uncertain_1", "FAILED", "{not-json", False),
        ("evt_uncertain_1", "COMPLETED",
         json.dumps({"_atom_event_recovery": _UNCERTAIN_EVENT_RECOVERY}), False),
    ],
)
def test_get_executions_projects_reconciliation_and_preserves_omission(
    app, execution_id, status, context, expected
):
    row = _execution_row(
        execution_id=execution_id, status=status, context=context)
    fake_db = MagicMock()
    query_chain = (
        fake_db.query.return_value.filter.return_value
        .order_by.return_value.limit.return_value
    )
    query_chain.all.return_value = [row]
    fake_db.close = MagicMock()

    client = TestClient(app)
    with (
        patch("advanced_workflow_orchestrator.get_orchestrator",
              return_value=SimpleNamespace(active_contexts={})),
        patch.object(workflow_ui_endpoints, "get_db",
                     return_value=iter([fake_db])),
    ):
        resp = client.get("/api/v1/workflow-ui/executions")

    assert resp.status_code == 200
    execution, = resp.json()["executions"]
    assert "_atom_event_recovery" not in resp.text
    assert "do-not-project" not in resp.text
    if expected:
        assert execution["requires_reconciliation"] is True
    else:
        assert "requires_reconciliation" not in execution
