"""Acceptance: one workflow entry point dispatches unrelated action domains.

The reusable-workflow contract is about the execution surface, not one
integration: the same definition/entry must dispatch whatever registered
``(service, action)`` pairs it carries, each with the payload shape that
executor owns. This complements:

* ``test_workflow_event_trigger_dispatch.py`` — proves a registered event
  trigger consumes durable admission and projects a branch, but replaces
  ``_execute_step`` for the selected action;
* ``test_workflow_public_approval_flow.py`` — drives the real public
  ``POST /workflows/{id}/execute`` entry and the real ``database`` executor,
  but only one action type and payload shape.

Both steps here are real and existing in the service registry:
``goal_management.create_goal`` (a durable goal write under the run's frozen
caller scope) and ``workflow_notification.notify_caller`` (a durable in-app
notification). Neither needs a provider credential or performs an outbound
call. This asserts the exact persisted ``GoalObjective`` and ``Notification``
rows created by the same execution, not just the step envelopes. All data is
synthetic.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from core import workflow_endpoints
from core.auth import get_current_user
from core.database import get_db_session
from core.execution_state_manager import ExecutionStateManager
from core.models import (
    AuditLog,
    GoalObjective,
    Notification,
    Tenant,
    User,
    Workspace,
    WorkflowExecution,
    WorkflowExecutionLog,
    WorkflowSnapshot,
)
from core.workflow_engine import WorkflowEngine


GOAL_TITLE = "Synthetic reusable goal"
GOAL_DESCRIPTION = "Verify a durable goal write from one workflow entry"
GOAL_TARGET_DATE = "2030-01-15T12:00:00"
NOTIFICATION_TITLE = "Synthetic workflow notice"
NOTIFICATION_MESSAGE = "Synthetic goal created"


def _suffix() -> str:
    return uuid.uuid4().hex[:10]


def _create_world() -> dict:
    suffix = _suffix()
    tenant_id = f"tenant-reuse-{suffix}"
    workspace_id = f"workspace-reuse-{suffix}"
    user_id = f"reviewer-reuse-{suffix}"
    workflow_id = f"wf-reuse-{suffix}"
    with get_db_session() as db:
        db.add(Tenant(id=tenant_id, name=f"Tenant {suffix}",
                      subdomain=f"t{suffix}"))
        db.add(Workspace(id=workspace_id, name=f"Workspace {suffix}",
                         tenant_id=tenant_id))
        db.add(User(
            id=user_id, email=f"{user_id}@example.invalid",
            first_name="Synthetic", last_name="Reviewer",
            tenant_id=tenant_id, workspace_id=workspace_id,
            role="team_lead", status="active", is_active=True,
        ))
        db.commit()
        user = db.query(User).filter(User.id == user_id).first()
    return {
        "tenant_id": tenant_id,
        "workspace_id": workspace_id,
        "user": user,
        "user_id": user_id,
        "workflow_id": workflow_id,
    }


def _two_action_workflow(world: dict) -> dict:
    """Two different registered action types with unrelated payload shapes."""
    return {
        "id": world["workflow_id"],
        "name": "Synthetic reusable action domains",
        "description": "",
        "version": "1",
        "enabled": True,
        "agent_id": "system_agent",
        "created_by": world["user_id"],
        "nodes": [],
        "connections": [],
        "triggers": [],
        "steps": [
            {
                "id": "goal-step",
                "name": "Durable goal creation",
                "service": "goal_management",
                "action": "create_goal",
                "parameters": {
                    "title": GOAL_TITLE,
                    "description": GOAL_DESCRIPTION,
                    "target_date": GOAL_TARGET_DATE,
                },
                "continue_on_error": False,
                "timeout": None,
                "input_schema": {},
                "output_schema": {},
            },
            {
                "id": "notify-step",
                "name": "In-app caller notification",
                "service": "workflow_notification",
                "action": "notify_caller",
                "parameters": {
                    "title": NOTIFICATION_TITLE,
                    "message": NOTIFICATION_MESSAGE,
                },
                "continue_on_error": False,
                "timeout": None,
                "input_schema": {},
                "output_schema": {},
            },
        ],
    }


def _delete_world(world: dict) -> None:
    with get_db_session() as db:
        db.query(Notification).filter(
            Notification.user_id == world["user_id"]).delete()
        db.query(GoalObjective).filter(
            GoalObjective.workspace_id == world["workspace_id"]).delete()
        db.query(AuditLog).filter(
            AuditLog.workspace_id == world["workspace_id"]).delete()
        execution_ids = [
            row.execution_id for row in db.query(WorkflowExecution).filter(
                WorkflowExecution.workflow_id == world["workflow_id"]).all()
        ]
        for execution_id in execution_ids:
            db.query(WorkflowExecutionLog).filter(
                WorkflowExecutionLog.execution_id == execution_id).delete()
            db.query(WorkflowSnapshot).filter(
                WorkflowSnapshot.execution_id == execution_id).delete()
        db.query(WorkflowExecution).filter(
            WorkflowExecution.workflow_id == world["workflow_id"]).delete()
        db.query(User).filter(User.id == world["user_id"]).delete()
        db.query(Workspace).filter(
            Workspace.id == world["workspace_id"]).delete()
        db.query(Tenant).filter(Tenant.id == world["tenant_id"]).delete()
        db.commit()


async def _wait_for_terminal(
        state_manager: ExecutionStateManager, execution_id: str,
        timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = await state_manager.get_execution_state(execution_id)
        if last and last["status"] in ("COMPLETED", "FAILED", "CANCELLED"):
            return last
        await asyncio.sleep(0.05)
    raise AssertionError(
        f"execution {execution_id} did not settle; last={last}")


def _persisted_goal(goal_id: str) -> dict:
    with get_db_session() as db:
        goal = db.query(GoalObjective).filter(
            GoalObjective.id == goal_id).one()
        return {
            "id": goal.id,
            "tenant_id": goal.tenant_id,
            "workspace_id": goal.workspace_id,
            "title": goal.title,
            "description": goal.description,
            "status": goal.status,
            "progress": goal.progress,
            "criteria": goal.criteria or [],
            "key_results": goal.key_results or [],
            "owner_id": goal.owner_id,
            "parent_goal_id": goal.parent_goal_id,
            "source": goal.source,
            "target_date": (
                goal.target_date.isoformat() if goal.target_date else None),
            "metadata_json": goal.metadata_json or {},
        }


def _persisted_notification(notification_id: str) -> dict:
    with get_db_session() as db:
        notification = db.query(Notification).filter(
            Notification.id == notification_id).one()
        return {
            "id": notification.id,
            "user_id": notification.user_id,
            "tenant_id": notification.tenant_id,
            "workspace_id": notification.workspace_id,
            "title": notification.title,
            "message": notification.message,
            "type": notification.type,
            "read": notification.read,
            "read_at": notification.read_at,
            "action_url": notification.action_url,
            "action_label": notification.action_label,
            "expires_at": notification.expires_at,
            "metadata_json": notification.metadata_json,
        }


def test_same_public_entry_dispatches_two_registered_action_domains():
    world = _create_world()
    workflow = _two_action_workflow(world)
    state_manager = ExecutionStateManager()
    original = workflow_endpoints.load_workflows
    workflow_endpoints.load_workflows = lambda: [workflow]

    app = FastAPI()
    app.include_router(workflow_endpoints.router)
    app.dependency_overrides[get_current_user] = lambda: world["user"]

    async def scenario() -> tuple[dict, str, dict, dict]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            response = await client.post(
                f"/workflows/{world['workflow_id']}/execute", json={})
            assert response.status_code == 200, response.text
            execution_id = response.json()["execution_id"]
            state = await _wait_for_terminal(state_manager, execution_id)

        goal_id = (
            state["steps"]["goal-step"]["output"]["result"]["goal"]["id"])
        notification_id = (
            state["steps"]["notify-step"]["output"]["result"]
            ["notification_id"])
        return (
            state,
            execution_id,
            _persisted_goal(goal_id),
            _persisted_notification(notification_id),
        )

    try:
        with patch("core.workflow_engine.get_connection_manager",
                   return_value=AsyncMock()):
            state, execution_id, goal, notification = asyncio.run(scenario())
    finally:
        workflow_endpoints.load_workflows = original
        _delete_world(world)

    # Both registered action types ran through the one public execution
    # entry point and settled under the same durable execution.
    assert state["status"] == "COMPLETED", state
    assert state["steps"]["goal-step"]["status"] == "COMPLETED"
    assert state["steps"]["notify-step"]["status"] == "COMPLETED"

    goal_step = state["steps"]["goal-step"]["output"]
    assert goal_step["execution_method"] == "service_registry"
    assert goal_step["service"] == "goal_management"
    assert goal_step["action"] == "create_goal"
    goal_result = goal_step["result"]
    assert goal_result["status"] == "success"
    assert goal_result["goal"]["id"] == goal["id"]
    assert goal_result["goal"]["status"] == "active"
    assert goal_result["goal"]["title"] == GOAL_TITLE
    assert goal_result["goal"]["source"] == "workflow"
    assert goal_result["executed_tasks"] == []
    assert goal_result["tasks_executed"] is False
    assert goal_result["subtasks"]

    # The goal handler's own payload shape produced a real durable goal under
    # the exact caller scope frozen into this execution.
    assert goal == {
        "id": goal_result["goal"]["id"],
        "tenant_id": world["tenant_id"],
        "workspace_id": world["workspace_id"],
        "title": GOAL_TITLE,
        "description": GOAL_DESCRIPTION,
        "status": "active",
        "progress": 0.0,
        "criteria": [],
        "key_results": [],
        "owner_id": world["user_id"],
        "parent_goal_id": None,
        "source": "workflow",
        "target_date": GOAL_TARGET_DATE,
        "metadata_json": {},
    }

    notify = state["steps"]["notify-step"]["output"]
    assert notify["execution_method"] == "service_registry"
    assert notify["service"] == "workflow_notification"
    assert notify["action"] == "notify_caller"
    assert notify["result"]["status"] == "success"
    assert notify["result"]["created"] is True
    assert notify["result"]["emailed"] is False

    # The notification handler's own payload shape produced a real local
    # effect, attributed to the same authenticated caller scope and the same
    # execution step.
    assert notification == {
        "id": notify["result"]["notification_id"],
        "user_id": world["user_id"],
        "tenant_id": world["tenant_id"],
        "workspace_id": world["workspace_id"],
        "title": NOTIFICATION_TITLE,
        "message": NOTIFICATION_MESSAGE,
        "type": "info",
        "read": False,
        "read_at": None,
        "action_url": None,
        "action_label": None,
        "expires_at": None,
        "metadata_json": {
            "notification_type": "workflow_step",
            "operation_id": (
                "workflow_notification:notify_caller:"
                f"{execution_id}:notify-step"),
            "workflow_step": True,
        },
    }

    # Both advertised handler names are the engine's own registry entries,
    # so no external provider or credential was substituted for either.
    assert {"goal_management", "workflow_notification"}.issubset(
        WorkflowEngine.supported_services())


def test_goal_target_date_transfers_to_later_goal_through_public_execution():
    """A later create_goal step receives the first goal's exact target_date."""
    due_date = "2032-02-29T12:00:00"
    followup_title = "Synthetic follow-up goal"

    world = _create_world()
    workflow = _two_action_workflow(world)
    workflow["steps"][0]["parameters"]["target_date"] = "${input.due}"
    workflow["steps"][1] = {
        "id": "followup",
        "name": "Follow-up goal creation",
        "service": "goal_management",
        "action": "create_goal",
        "parameters": {
            "title": followup_title,
            "description": GOAL_DESCRIPTION,
            "target_date": "${goal-step.result.goal.target_date}",
        },
        "continue_on_error": False,
        "timeout": None,
        "input_schema": {},
        "output_schema": {},
    }
    state_manager = ExecutionStateManager()
    original = workflow_endpoints.load_workflows
    workflow_endpoints.load_workflows = lambda: [workflow]

    app = FastAPI()
    app.include_router(workflow_endpoints.router)
    app.dependency_overrides[get_current_user] = lambda: world["user"]

    async def scenario() -> tuple[dict, dict, dict]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            response = await client.post(
                f"/workflows/{world['workflow_id']}/execute",
                json={"due": due_date})
            assert response.status_code == 200, response.text
            execution_id = response.json()["execution_id"]
            state = await _wait_for_terminal(state_manager, execution_id)

        first_goal_id = (
            state["steps"]["goal-step"]["output"]["result"]["goal"]["id"])
        second_goal_id = (
            state["steps"]["followup"]["output"]["result"]["goal"]["id"])
        return (
            state,
            _persisted_goal(first_goal_id),
            _persisted_goal(second_goal_id),
        )

    try:
        with patch("core.workflow_engine.get_connection_manager",
                   return_value=AsyncMock()):
            state, first_goal, second_goal = asyncio.run(scenario())
    finally:
        workflow_endpoints.load_workflows = original
        _delete_world(world)

    assert state["status"] == "COMPLETED", state
    assert state["steps"]["goal-step"]["status"] == "COMPLETED"
    assert state["steps"]["followup"]["status"] == "COMPLETED"

    first_output = state["steps"]["goal-step"]["output"]["result"]["goal"]
    assert first_output["target_date"] == due_date
    assert first_goal["id"] != second_goal["id"]
    assert first_goal["workspace_id"] == world["workspace_id"]
    assert second_goal["workspace_id"] == world["workspace_id"]
    assert first_goal["title"] == GOAL_TITLE
    assert second_goal["title"] == followup_title
    assert first_goal["target_date"] == first_output["target_date"]
    assert second_goal["target_date"] == first_output["target_date"]
