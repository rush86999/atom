"""Public workflow approval join — scope, review and one durable effect.

The decisive product contract: a user must be able to find and decide the work
their employee is waiting on, and approving the exact scoped material unlocks
only that material.

These tests drive the real public surfaces:

* ``POST /workflows/{id}/execute`` with the authenticated caller;
* the real ``AgentGovernanceService`` + ``ServiceFactory`` inside the real
  ``WorkflowEngine._run_execution``;
* the real ``GET/POST /api/agents/approvals`` router backed by the real
  ``InterventionService``;
* the real durable ``ExecutionStateManager`` and the real
  ``WorkflowEngine._execute_step`` (the harmless registered ``database``
  action — no transport stub).

Only the authenticated principal and the workflow definition source are
supplied by the test fixture.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func

from api.approvals_routes import router as approvals_router
from api.workflow_template_routes import router as workflow_template_router
from core import workflow_endpoints
from core.auth import get_current_user
from core.database import get_db_session
from core.execution_state_manager import ExecutionStateManager
from core.models import (
    AgentRegistry,
    HITLAction,
    Tenant,
    User,
    WorkflowExecution,
    WorkflowExecutionLog,
    WorkflowSnapshot,
    Workspace,
)
from core.workflow_engine import WorkflowEngine, get_workflow_engine

pytestmark = pytest.mark.asyncio


def _suffix() -> str:
    return uuid.uuid4().hex[:10]


def _workflow(workflow_id: str, agent_id: str, record: str = "harmless") -> dict:
    """A real step that resolves through the registered local executor."""
    return {
        "id": workflow_id,
        "name": "Scoped public approval",
        "description": "",
        "version": "1",
        "nodes": [],
        "connections": [],
        "triggers": [],
        "enabled": True,
        "agent_id": agent_id,
        "steps": [{
            "id": "s1",
            "name": "Local database action",
            "service": "database",
            "action": "create",
            "parameters": {"record": record},
            "continue_on_error": False,
            "timeout": None,
            "input_schema": {},
            "output_schema": {},
        }],
    }


def _synthetic_two_step_workflow(world: dict, shape: str) -> dict:
    """Two no-effect steps; the test mocks ``_execute_step``, not the engine.

    ``linear`` uses the ordinary steps list. ``dag`` takes the graph execution
    path because it has a conditional connection, with s1 -> s2 so the second
    step only becomes ready after the first settles.
    """
    workflow = {
        "id": world["workflow_id"],
        "name": "Durable cancellation regression",
        "description": "",
        "version": "1",
        "agent_id": "system_agent",
        "created_by": world["user"].id,
        "triggers": [],
        "enabled": True,
    }
    config = {
        "service": "noop",
        "action": "noop",
        "parameters": {"no_effect": True},
    }
    if shape == "linear":
        workflow["steps"] = [
            {
                "id": "s1", "name": "Held no-effect", "sequence_order": 1,
                "continue_on_error": False, "timeout": None,
                "input_schema": {}, "output_schema": {}, **config,
            },
            {
                "id": "s2", "name": "Must not dispatch", "sequence_order": 2,
                "continue_on_error": False, "timeout": None,
                "input_schema": {}, "output_schema": {}, **config,
            },
        ]
    else:
        workflow["nodes"] = [
            {
                "id": "s1", "title": "Held no-effect", "type": "action",
                "config": dict(config),
            },
            {
                "id": "s2", "title": "Must not dispatch", "type": "action",
                "config": dict(config),
            },
        ]
        workflow["connections"] = [{
            "source": "s1", "target": "s2", "condition": "1 == 1",
        }]
    return workflow


def _create_world(*, scope: str = "local") -> dict:
    suffix = _suffix()
    tenant_id = f"tenant-{scope}-{suffix}"
    workspace_id = f"workspace-{scope}-{suffix}"
    user_id = f"reviewer-{scope}-{suffix}"
    agent_id = f"agent-{scope}-{suffix}"
    workflow_id = f"wf-{scope}-{suffix}"
    with get_db_session() as db:
        db.add(Tenant(id=tenant_id, name=f"Tenant {suffix}", subdomain=f"t{suffix}"))
        db.add(Workspace(id=workspace_id, name=f"Workspace {suffix}",
                         tenant_id=tenant_id))
        db.add(User(
            id=user_id, email=f"{user_id}@example.invalid",
            first_name="Scoped", last_name="Reviewer",
            tenant_id=tenant_id, workspace_id=workspace_id,
            role="team_lead", status="active", is_active=True,
        ))
        db.add(AgentRegistry(
            id=agent_id, name=f"Agent {suffix}", category="test",
            module_path="tests.workflow", class_name="ScopedAgent",
            status="student", tenant_id=tenant_id,
            workspace_id=workspace_id,
        ))
        db.commit()
        user = db.query(User).filter(User.id == user_id).first()
        workflow = _workflow(workflow_id, agent_id)
    return {
        "tenant_id": tenant_id, "workspace_id": workspace_id,
        "user": user, "agent_id": agent_id, "workflow": workflow,
        "workflow_id": workflow_id,
    }


def _delete_world(world: dict) -> None:
    workflow_id = world["workflow_id"]
    with get_db_session() as db:
        execution_ids = [
            row.execution_id for row in db.query(WorkflowExecution).filter(
                WorkflowExecution.workflow_id == workflow_id).all()
        ]
        for execution_id in execution_ids:
            db.query(WorkflowExecutionLog).filter(
                WorkflowExecutionLog.execution_id == execution_id).delete()
            db.query(WorkflowSnapshot).filter(
                WorkflowSnapshot.execution_id == execution_id).delete()
        db.query(HITLAction).filter(
            HITLAction.agent_id == world["agent_id"]).delete()
        db.query(WorkflowExecution).filter(
            WorkflowExecution.workflow_id == workflow_id).delete()
        db.query(AgentRegistry).filter(
            AgentRegistry.id == world["agent_id"]).delete()
        db.query(User).filter(User.id == world["user"].id).delete()
        db.query(Workspace).filter(
            Workspace.id == world["workspace_id"]).delete()
        db.query(Tenant).filter(Tenant.id == world["tenant_id"]).delete()
        db.commit()


def _app(world: dict) -> FastAPI:
    app = FastAPI()
    app.include_router(workflow_endpoints.router)
    app.include_router(approvals_router)
    app.include_router(workflow_template_router)
    app.dependency_overrides[get_current_user] = lambda: world["user"]
    return app


async def _wait_status(state_manager: ExecutionStateManager, execution_id: str,
                       expected: str, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = await state_manager.get_execution_state(execution_id)
        if last and last["status"] == expected:
            return last
        await asyncio.sleep(0.05)
    raise AssertionError(
        f"execution {execution_id} did not reach {expected}; last={last}")


def _dispatch_count(execution_id: str) -> int:
    with get_db_session() as db:
        return db.query(func.count(WorkflowExecutionLog.id)).filter(
            WorkflowExecutionLog.execution_id == execution_id).scalar()


async def _wait_execution_for_workflow(
        workflow_id: str, timeout: float = 15.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with get_db_session() as db:
            row = db.query(WorkflowExecution).filter(
                WorkflowExecution.workflow_id == workflow_id).order_by(
                WorkflowExecution.created_at.desc()).first()
            if row is not None:
                return row.execution_id
        await asyncio.sleep(0.1)
    raise AssertionError(
        f"no execution was created for scheduled workflow {workflow_id}")


async def _start(client: httpx.AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"/workflows/{workflow_id}/execute", json={})
    assert response.status_code == 200, response.text
    return response.json()["execution_id"]


async def _pending(client: httpx.AsyncClient) -> list:
    response = await client.get("/api/agents/approvals/pending")
    assert response.status_code == 200, response.text
    return response.json()


async def _decide(client: httpx.AsyncClient, action_id: str,
                  decision: str) -> httpx.Response:
    return await client.post(
        f"/api/agents/approvals/{action_id}", json={"decision": decision})


@pytest.fixture
def public_world():
    world = _create_world()
    # The workflow definition source is a fixture input; the engine and all
    # durable state stay real.
    original = workflow_endpoints.load_workflows
    workflow_endpoints.load_workflows = lambda: [world["workflow"]]
    try:
        yield world
    finally:
        workflow_endpoints.load_workflows = original
        _delete_world(world)


@pytest.fixture
def foreign_world():
    world = _create_world(scope="foreign")
    original = workflow_endpoints.load_workflows
    workflow_endpoints.load_workflows = lambda: [world["workflow"]]
    try:
        yield world
    finally:
        workflow_endpoints.load_workflows = original
        _delete_world(world)


async def test_public_workflow_approval_is_visible_decidable_and_resumes_once(
        public_world):
    state_manager = ExecutionStateManager()
    transport = httpx.ASGITransport(app=_app(public_world))
    with patch.object(WorkflowEngine, "_notify_workflow_paused",
                      new=lambda *a, **k: None):
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            execution_id = await _start(client, public_world["workflow_id"])

            # The workflow paused durably before any step dispatch.
            paused = await _wait_status(state_manager, execution_id, "PAUSED")
            assert paused["steps"]["s1"]["status"] == "PAUSED"
            assert _dispatch_count(execution_id) == 0

            pending = await _pending(client)
            assert len(pending) == 1, pending
            approval = pending[0]
            assert approval["action_type"] == "create"
            assert approval["agent_id"] == public_world["agent_id"]
            assert approval["reason"], "the waiting reason must be visible"
            assert approval["params"]["execution_id"] == execution_id
            assert approval["params"]["step_id"] == "s1"

            # Decide through the same public surface, but resume on a fresh
            # engine instance (a restarted worker reads the durable row).
            with patch("core.workflow_engine.get_workflow_engine",
                       return_value=WorkflowEngine()):
                decision = await _decide(client, approval["id"], "approved")
            assert decision.status_code == 200, decision.text
            assert decision.json()["resume"]["resumed"] is True, decision.json()

            completed = await _wait_status(state_manager, execution_id, "COMPLETED")
            assert completed["steps"]["s1"]["status"] == "COMPLETED"
            assert set(completed["outputs"]) == {"s1"}
            assert _dispatch_count(execution_id) == 1

            with get_db_session() as db:
                row = db.query(HITLAction).filter(
                    HITLAction.id == approval["id"]).first()
                assert row.status == "approved"
                assert row.tenant_id == public_world["tenant_id"]
                assert row.workspace_id == public_world["workspace_id"]

            consumed = completed["input_data"].get("consumed_hitl_action_ids") or []
            assert approval["id"] in consumed

            # Duplicate continuation of the same execution must not dispatch
            # the already-completed step again.
            engine = get_workflow_engine()
            await engine._run_execution(execution_id, public_world["workflow"])
            assert _dispatch_count(execution_id) == 1
            again = await state_manager.get_execution_state(execution_id)
            assert again["steps"]["s1"]["status"] == "COMPLETED"
            assert set(again["outputs"]) == {"s1"}


async def test_public_workflow_approval_persists_utc_review_timestamp(
        public_world):
    """Default review timestamps stay UTC even when the host clock is local."""
    state_manager = ExecutionStateManager()
    transport = httpx.ASGITransport(app=_app(public_world))
    utc_now = datetime(2026, 12, 15, 13, 21, tzinfo=timezone.utc)
    local_zone = timezone(timedelta(hours=-5))

    class _NonUtcHostClock:
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                # Naive host-local wall time, as datetime.now() in Toronto.
                return utc_now.astimezone(local_zone).replace(tzinfo=None)
            return utc_now.astimezone(tz)

    with patch.object(WorkflowEngine, "_notify_workflow_paused",
                      new=lambda *a, **k: None):
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            execution_id = await _start(client, public_world["workflow_id"])
            await _wait_status(state_manager, execution_id, "PAUSED")
            approval = (await _pending(client))[0]

            with patch("core.intervention_service.datetime",
                       new=_NonUtcHostClock), \
                    patch("core.workflow_engine.get_workflow_engine",
                          return_value=WorkflowEngine()):
                decision = await _decide(client, approval["id"], "approved")
            assert decision.status_code == 200, decision.text
            await _wait_status(state_manager, execution_id, "COMPLETED")

            with get_db_session() as db:
                row = db.query(HITLAction).filter(
                    HITLAction.id == approval["id"]).one()
                assert row.status == "approved"
                reviewed_at = row.reviewed_at
                if reviewed_at.tzinfo is None:
                    # SQLite returns the stored UTC wall time without tzinfo.
                    reviewed_at = reviewed_at.replace(tzinfo=timezone.utc)
                assert reviewed_at.astimezone(timezone.utc) == utc_now

                history = row.context_snapshot["parameter_history"]
                modified_at = datetime.fromisoformat(
                    history[-1]["modified_at"])
                assert modified_at.utcoffset() == timedelta(0)
                assert modified_at == utc_now


@pytest.mark.parametrize("shape", ["linear", "dag"])
async def test_durable_cancellation_stops_next_dispatch_across_engines(
        public_world, shape):
    """Accepted cancellation stops future dispatch and stays authoritative.

    The first no-effect step is held in flight. A *different* engine instance
    commits CANCELLED (what the actor-scoped cancellation surface does), then
    the held step is allowed to settle. The second step must never dispatch,
    and late RUNNING/COMPLETED writes from another instance must not replace
    the durable CANCELLED row. Already-dispatched work is not rolled back.
    """
    engine = WorkflowEngine()
    release = asyncio.Event()
    first_started = asyncio.Event()
    dispatched = []

    async def _held_noop(self, step, params):
        dispatched.append(step["id"])
        if step["id"] == "s1":
            first_started.set()
            await release.wait()
        return {"status": "success", "result": {"no_effect": True}}

    async def _allow_admission(*args, **kwargs):
        return None

    workflow = _synthetic_two_step_workflow(public_world, shape)
    worker_tasks = []
    execution_id = None
    try:
        with patch.object(WorkflowEngine, "_execute_step", new=_held_noop), \
                patch.object(
                    WorkflowEngine, "_admit_never_autonomous_task",
                    new=_allow_admission), \
                patch.object(
                    WorkflowEngine, "_notify_workflow_paused",
                    new=lambda *a, **k: None):
            execution_id = await engine.start_workflow(
                workflow, {},
                scope={
                    "workspace_id": public_world["workspace_id"],
                    "tenant_id": public_world["tenant_id"],
                    "user_id": public_world["user"].id,
                },
            )
            worker_tasks = list(engine._background_tasks)
            await asyncio.wait_for(first_started.wait(), timeout=10)

            # Simulate the accepting surface running on another engine
            # instance: only the durable row connects it to this worker.
            cancelling_engine = WorkflowEngine()
            assert await cancelling_engine.cancel_execution(execution_id) is True
            committed = await ExecutionStateManager().get_execution_state(
                execution_id)
            assert committed["status"] == "CANCELLED"

            # Let the already-dispatched step settle. It is not reversed.
            release.set()
            await asyncio.wait_for(
                asyncio.gather(*worker_tasks, return_exceptions=True),
                timeout=10)
    finally:
        release.set()
        if worker_tasks:
            await asyncio.gather(*worker_tasks, return_exceptions=True)

    assert execution_id is not None
    assert dispatched == ["s1"], dispatched

    state_manager = ExecutionStateManager()
    durable = await state_manager.get_execution_state(execution_id)
    assert durable["status"] == "CANCELLED"

    # Late status writes from yet another engine instance — the start/resume
    # RUNNING write and the completion write — cannot overwrite cancellation.
    late_engine = WorkflowEngine()
    await late_engine.state_manager.update_execution_status(
        execution_id, "RUNNING")
    await late_engine.state_manager.update_execution_status(
        execution_id, "COMPLETED")
    still = await state_manager.get_execution_state(execution_id)
    assert still["status"] == "CANCELLED"


@pytest.mark.parametrize("shape", ["linear", "dag"])
async def test_rejected_terminal_update_suppresses_success_notification(
        public_world, shape):
    """Cancellation committing at the terminal UPDATE must stay silent.

    The final boundary read still sees RUNNING. The cancellation then commits
    just before the conditional COMPLETED UPDATE, which reports ``False``. The
    engine must not announce COMPLETED or publish success for the cancelled
    run, in either the linear or graph execution path.
    """
    engine = WorkflowEngine()
    workflow = _synthetic_two_step_workflow(public_world, shape)
    statuses = []
    events = []
    real_update = engine.state_manager.update_execution_status

    class _RecordingWs:
        async def notify_workflow_status(
                self, user_id, execution_id, status, data=None):
            statuses.append(status)

    async def _cancel_before_terminal(execution_id, status, error=None):
        if str(status or "").strip().upper() in ("COMPLETED", "PARTIAL"):
            # Commit the authoritative cancellation after the final boundary
            # read but before the terminal conditional UPDATE is attempted.
            await real_update(execution_id, "CANCELLED")
        return await real_update(execution_id, status, error)

    async def _noop_step(self, step, params):
        return {"status": "success", "result": {"no_effect": True}}

    async def _allow_admission(*args, **kwargs):
        return None

    def _record_event(self, event_type_name, workflow_id, execution_id,
                      step_id="", data=None):
        events.append(event_type_name)

    worker_tasks = []
    execution_id = None
    try:
        with patch.object(WorkflowEngine, "_execute_step", new=_noop_step), \
                patch.object(
                    WorkflowEngine, "_admit_never_autonomous_task",
                    new=_allow_admission), \
                patch.object(
                    WorkflowEngine, "_notify_workflow_paused",
                    new=lambda *a, **k: None), \
                patch.object(
                    WorkflowEngine, "_publish_orchestration_event",
                    new=_record_event), \
                patch("core.workflow_engine.get_connection_manager",
                      return_value=_RecordingWs()), \
                patch.object(
                    engine.state_manager, "update_execution_status",
                    new=_cancel_before_terminal):
            execution_id = await engine.start_workflow(
                workflow, {},
                scope={
                    "workspace_id": public_world["workspace_id"],
                    "tenant_id": public_world["tenant_id"],
                    "user_id": public_world["user"].id,
                },
            )
            worker_tasks = list(engine._background_tasks)
            await asyncio.wait_for(
                asyncio.gather(*worker_tasks, return_exceptions=True),
                timeout=10)
    finally:
        if worker_tasks:
            await asyncio.gather(*worker_tasks, return_exceptions=True)

    assert execution_id is not None
    assert statuses and "COMPLETED" not in statuses, statuses
    assert "PARTIAL" not in statuses, statuses
    assert "WORKFLOW_COMPLETED" not in events, events
    durable = await ExecutionStateManager().get_execution_state(execution_id)
    assert durable["status"] == "CANCELLED"


async def test_scheduled_real_workflow_approval_join(public_world, tmp_path):
    """The real scheduler entry fires a real workflow that pauses for review.

    PR676 proved scheduler persistence with a counter callback; the public
    flow proved start/review/resume without the scheduler. This joins them:
    the persisted job's args carry the scheduling user's scope, the real
    ``WorkflowScheduler._execute_job`` starts the real durable engine, and
    the approval/review/resume path produces exactly one local effect.
    """
    from ai.workflow_scheduler import WorkflowScheduler
    from core.workflow_engine import freeze_execution_scope

    state_manager = ExecutionStateManager()
    scheduler = WorkflowScheduler(
        db_url=f"sqlite:///{tmp_path / 'scheduled-approval.db'}")
    scheduler.reschedule_system_pipelines = lambda: None
    scheduler.start()
    try:
        frozen_inputs = freeze_execution_scope(
            {},
            workspace_id=public_world["workspace_id"],
            tenant_id=public_world["tenant_id"],
            user_id=public_world["user"].id,
        )
        scheduler.schedule_workflow(
            public_world["workflow_id"], "date",
            {"run_date": datetime.now(timezone.utc) + timedelta(seconds=0.2)},
            frozen_inputs, authorized=False,
        )

        with patch.object(WorkflowEngine, "_notify_workflow_paused",
                          new=lambda *a, **k: None):
            execution_id = await _wait_execution_for_workflow(
                public_world["workflow_id"])
            paused = await _wait_status(
                state_manager, execution_id, "PAUSED")
            assert paused["steps"]["s1"]["status"] == "PAUSED"
            assert _dispatch_count(execution_id) == 0

            # The deferred fire has no request principal: the receipt must
            # come from the scheduling actor frozen into the job args.
            with get_db_session() as db:
                receipt = db.query(WorkflowExecution).filter(
                    WorkflowExecution.execution_id == execution_id).one()
                assert receipt.tenant_id == public_world["tenant_id"]
                assert receipt.user_id == public_world["user"].id
                assert receipt.owner_id == public_world["user"].id

            transport = httpx.ASGITransport(app=_app(public_world))
            async with httpx.AsyncClient(
                    transport=transport, base_url="http://test") as client:
                # The scheduling actor can read the results of their own
                # scheduled run.
                own = await client.get(
                    f"/api/workflow-templates/executions/{execution_id}/results")
                assert own.status_code == 200, own.text
                assert own.json()["execution_id"] == execution_id

                pending = await _pending(client)
                assert len(pending) == 1, pending
                approval = pending[0]
                assert approval["params"]["execution_id"] == execution_id
                decision = await _decide(client, approval["id"], "approved")
                assert decision.status_code == 200, decision.text

            completed = await _wait_status(
                state_manager, execution_id, "COMPLETED")
            assert completed["steps"]["s1"]["status"] == "COMPLETED"
            assert set(completed["outputs"]) == {"s1"}
            assert _dispatch_count(execution_id) == 1
            assert approval["id"] in (
                completed["input_data"].get("consumed_hitl_action_ids") or [])
            with get_db_session() as db:
                row = db.query(HITLAction).filter(
                    HITLAction.id == approval["id"]).first()
                assert row.tenant_id == public_world["tenant_id"]
                assert row.workspace_id == public_world["workspace_id"]
    finally:
        scheduler.shutdown()


async def test_resume_inputs_cannot_rewrite_the_frozen_scope(public_world):
    from core.intervention_service import intervention_service
    from core.workflow_engine import EXECUTION_SCOPE_KEY

    state_manager = ExecutionStateManager()
    transport = httpx.ASGITransport(app=_app(public_world))
    with patch.object(WorkflowEngine, "_notify_workflow_paused",
                      new=lambda *a, **k: None):
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            execution_id = await _start(client, public_world["workflow_id"])
            await _wait_status(state_manager, execution_id, "PAUSED")
            approval = (await _pending(client))[0]

            approved = await intervention_service.approve_intervention(
                approval["id"], public_world["user"].id)
            assert approved["success"] is True, approved

            engine = get_workflow_engine()
            resumed = await engine.resume_workflow(
                execution_id, public_world["workflow"], {
                    "approved": True,
                    "hitl_action_id": approval["id"],
                    # A caller cannot move the run into another tenant.
                    EXECUTION_SCOPE_KEY: {
                        "workspace_id": "workspace-foreign",
                        "tenant_id": "tenant-foreign",
                    },
                })
            assert resumed is True
            completed = await _wait_status(
                state_manager, execution_id, "COMPLETED")
            assert _dispatch_count(execution_id) == 1
            assert completed["input_data"][EXECUTION_SCOPE_KEY] == {
                "workspace_id": public_world["workspace_id"],
                "tenant_id": public_world["tenant_id"],
                "user_id": public_world["user"].id,
            }
            assert approval["id"] in (
                completed["input_data"].get("consumed_hitl_action_ids") or [])
            with get_db_session() as db:
                row = db.query(HITLAction).filter(
                    HITLAction.id == approval["id"]).first()
                assert row.tenant_id == public_world["tenant_id"]
                assert row.workspace_id == public_world["workspace_id"]


async def test_schedule_freezes_caller_scope_and_discards_client_scope(
        public_world):
    from ai.workflow_scheduler import workflow_scheduler
    from core.workflow_engine import EXECUTION_SCOPE_KEY

    captured = {}

    def _capture(workflow_id, trigger_type, trigger_config,
                 input_data=None, authorized=False):
        captured["input_data"] = input_data
        return "job-scope-test"

    transport = httpx.ASGITransport(app=_app(public_world))
    with patch.object(workflow_scheduler, "schedule_workflow",
                      side_effect=_capture):
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            response = await client.post(
                f"/workflows/{public_world['workflow_id']}/schedule",
                json={
                    "trigger_type": "interval",
                    "trigger_config": {"minutes": 30},
                    "input_data": {
                        "x": 1,
                        # A client cannot choose the deferred run's scope.
                        EXECUTION_SCOPE_KEY: {
                            "workspace_id": "workspace-foreign",
                            "tenant_id": "tenant-foreign",
                        },
                    },
                })
    assert response.status_code == 200, response.text
    assert captured["input_data"]["x"] == 1
    assert captured["input_data"][EXECUTION_SCOPE_KEY] == {
        "workspace_id": public_world["workspace_id"],
        "tenant_id": public_world["tenant_id"],
        "user_id": public_world["user"].id,
    }


async def test_definition_binding_freezes_canonical_digest_for_manual_and_scheduled_runs(
        public_world, tmp_path):
    """Ordinary public manual and scheduled runs freeze the saved digest.

    The server computes the digest from the saved workflow, ignores caller
    input and scheduled job-arg spoofs, and keeps the opaque context receipt
    unchanged when the workflow is later edited or state updates run.
    """
    from ai.workflow_scheduler import WorkflowScheduler
    from core.execution_state_manager import DEFINITION_BINDING_CONTEXT_KEY
    from core.workflow_engine import freeze_execution_scope

    state_manager = ExecutionStateManager()
    expected_digest = workflow_endpoints._workflow_revision(
        public_world["workflow"])
    spoof = {
        "execution_id": "spoofed-execution",
        "workflow_id": public_world["workflow_id"],
        "definition_digest": "0" * 64,
    }
    scheduler = WorkflowScheduler(
        db_url=f"sqlite:///{tmp_path / 'definition-binding.db'}")
    scheduler.reschedule_system_pipelines = lambda: None
    scheduler.start()
    try:
        frozen_inputs = freeze_execution_scope(
            {
                "definition_digest": "spoofed-job-digest",
                DEFINITION_BINDING_CONTEXT_KEY: dict(spoof),
            },
            workspace_id=public_world["workspace_id"],
            tenant_id=public_world["tenant_id"],
            user_id=public_world["user"].id,
        )
        scheduler.schedule_workflow(
            public_world["workflow_id"], "date",
            {"run_date": datetime.now(timezone.utc) + timedelta(seconds=0.2)},
            frozen_inputs, authorized=False,
        )

        with patch.object(WorkflowEngine, "_notify_workflow_paused",
                          new=lambda *a, **k: None):
            scheduled_id = await _wait_execution_for_workflow(
                public_world["workflow_id"])
            await _wait_status(state_manager, scheduled_id, "PAUSED")

            transport = httpx.ASGITransport(app=_app(public_world))
            async with httpx.AsyncClient(
                    transport=transport, base_url="http://test") as client:
                response = await client.post(
                    f"/workflows/{public_world['workflow_id']}/execute",
                    json={
                        "revision": "spoofed-revision",
                        "definition_digest": "spoofed-input-digest",
                        DEFINITION_BINDING_CONTEXT_KEY: dict(spoof),
                    },
                )
            assert response.status_code == 200, response.text
            manual_id = response.json()["execution_id"]
            await _wait_status(state_manager, manual_id, "PAUSED")

        expected_bindings = {}
        for execution_id in (manual_id, scheduled_id):
            state = await state_manager.get_execution_state(execution_id)
            expected = {
                "execution_id": execution_id,
                "workflow_id": public_world["workflow_id"],
                "definition_digest": expected_digest,
            }
            assert state["context"][DEFINITION_BINDING_CONTEXT_KEY] == expected
            assert DEFINITION_BINDING_CONTEXT_KEY not in state["input_data"]
            expected_bindings[execution_id] = expected

        # Existing state updates retain or merge around the opaque receipt.
        assert await state_manager.update_execution_status(
            scheduled_id, "PAUSED", context_patch={"binding_probe": True})
        await state_manager.update_execution_inputs(
            manual_id, {"post_start_input": True})

        # Editing the saved workflow after start changes its current revision
        # but cannot rewrite either frozen durable binding.
        public_world["workflow"]["steps"][0]["parameters"] = {
            "record": "edited-after-start"}
        public_world["workflow"]["name"] = "Edited after start"
        assert workflow_endpoints._workflow_revision(
            public_world["workflow"]) != expected_digest

        fresh_manager = ExecutionStateManager()
        for execution_id, binding in expected_bindings.items():
            reloaded = await fresh_manager.get_execution_state(execution_id)
            assert reloaded["context"][
                DEFINITION_BINDING_CONTEXT_KEY] == binding
        patched = await fresh_manager.get_execution_state(scheduled_id)
        assert patched["context"]["binding_probe"] is True
        updated = await fresh_manager.get_execution_state(manual_id)
        assert updated["input_data"]["post_start_input"] is True
    finally:
        scheduler.shutdown()


async def test_definition_binding_requires_server_digest_and_preserves_legacy(
        public_world):
    """Only an explicit server digest stamps the receipt; input spoofs do not.

    A direct create_execution with no digest keeps the legacy empty context,
    and an unscoped legacy start_workflow still calls a two-argument writer.
    """
    from core.execution_state_manager import DEFINITION_BINDING_CONTEXT_KEY

    state_manager = ExecutionStateManager()
    digest = workflow_endpoints._workflow_revision(public_world["workflow"])
    spoof = {
        "execution_id": "spoofed-execution",
        "workflow_id": public_world["workflow_id"],
        "definition_digest": "0" * 64,
    }

    unbound_id = await state_manager.create_execution(
        public_world["workflow_id"],
        {DEFINITION_BINDING_CONTEXT_KEY: dict(spoof)},
    )
    unbound = await state_manager.get_execution_state(unbound_id)
    assert unbound["context"] == {}
    assert DEFINITION_BINDING_CONTEXT_KEY not in unbound["input_data"]

    bound_id = await state_manager.create_execution(
        public_world["workflow_id"],
        {DEFINITION_BINDING_CONTEXT_KEY: dict(spoof)},
        definition_digest=digest,
    )
    bound = await state_manager.get_execution_state(bound_id)
    assert bound["context"] == {
        DEFINITION_BINDING_CONTEXT_KEY: {
            "execution_id": bound_id,
            "workflow_id": public_world["workflow_id"],
            "definition_digest": digest,
        },
    }
    assert DEFINITION_BINDING_CONTEXT_KEY not in bound["input_data"]

    class _LegacyWriter:
        async def create_execution(self, workflow_id, input_data):
            assert workflow_id == public_world["workflow_id"]
            assert input_data == {}
            return "legacy-unscoped-execution"

    engine = WorkflowEngine()
    engine.state_manager = _LegacyWriter()

    class _NoopBackgroundTasks:
        def add_task(self, *args, **kwargs):
            return None

    execution_id = await engine.start_workflow(
        public_world["workflow"], {},
        background_tasks=_NoopBackgroundTasks(),
    )
    assert execution_id == "legacy-unscoped-execution"


async def test_cron_schedule_post_list_delete_round_trip(
        public_world, tmp_path):
    """A far-future five-field cron round-trips through the real scheduler."""
    from ai import workflow_scheduler as scheduler_module
    from ai.workflow_scheduler import WorkflowScheduler
    from apscheduler.triggers.cron import CronTrigger

    scheduler = WorkflowScheduler(
        db_url=f"sqlite:///{tmp_path / 'cron-api.db'}")
    scheduler.reschedule_system_pipelines = lambda: None
    scheduler.start()
    try:
        with patch.object(scheduler_module, "workflow_scheduler", scheduler):
            app = _app(public_world)
            async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://test") as client:
                scheduled = await client.post(
                    f"/workflows/{public_world['workflow_id']}/schedule",
                    json={
                        "trigger_type": "cron",
                        "trigger_config": {"cron_expr": "5 10 29 2 *"},
                    })
                assert scheduled.status_code == 200, scheduled.text
                job_id = scheduled.json()["job_id"]

                job = scheduler.scheduler.get_job(job_id)
                assert job is not None
                assert isinstance(job.trigger, CronTrigger)
                next_run = job.next_run_time
                assert next_run is not None
                assert next_run > datetime.now(job.trigger.timezone)
                assert (next_run.month, next_run.day, next_run.hour,
                        next_run.minute) == (2, 29, 10, 5)

                list_url = "/scheduler/jobs"
                listed = await client.get(list_url)
                assert listed.status_code == 200, listed.text
                jobs = listed.json()
                matches = [entry for entry in jobs
                           if entry.get("id") == job_id]
                assert len(matches) == 1, jobs
                assert matches[0]["workflow_id"] == public_world["workflow_id"]
                assert matches[0]["next_run_time"] == next_run.isoformat()

                delete_url = f"/workflows/{public_world['workflow_id']}/schedule/{job_id}"
                deleted = await client.delete(delete_url)
                assert deleted.status_code == 200, deleted.text
                assert scheduler.scheduler.get_job(job_id) is None

                after = await client.get(list_url)
                assert after.status_code == 200, after.text
                after_jobs = after.json()
                assert all(entry.get("id") != job_id for entry in after_jobs)
    finally:
        scheduler.shutdown()


async def test_bootstrap_manual_launch_stamps_personal_scope(public_world):
    """The intentionally unbound bootstrap admin's first manual run is scoped
    to the deployed Personal tenant/workspace before the durable writer sees
    it; ordinary callers keep their raw bindings."""
    bootstrap = SimpleNamespace(
        id="bootstrap-manual", email="admin@example.com",
        role="workspace_admin", tenant_id=None, workspace_id=None,
        status="active", is_active=True,
    )
    captured = {}

    class _CapturingEngine:
        async def start_workflow(
            self, workflow, input_data, background_tasks=None, *,
            scope=None, **kwargs,
        ):
            captured["scope"] = scope
            return "exec-bootstrap-manual"

    app = FastAPI()
    app.include_router(workflow_endpoints.router)
    app.dependency_overrides[get_current_user] = lambda: bootstrap
    original = workflow_endpoints.load_workflows
    workflow_endpoints.load_workflows = lambda: [public_world["workflow"]]
    try:
        with patch(
            "core.workflow_engine.get_workflow_engine",
            return_value=_CapturingEngine(),
        ):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                    transport=transport, base_url="http://test") as client:
                response = await client.post(
                    f"/workflows/{public_world['workflow_id']}/execute",
                    json={})
    finally:
        workflow_endpoints.load_workflows = original

    assert response.status_code == 200, response.text
    assert captured["scope"] == {
        "tenant_id": "default",
        "workspace_id": "default",
        "user_id": "bootstrap-manual",
    }


async def test_bootstrap_schedule_freezes_personal_scope(public_world):
    """A deferred first-run schedule carries the same Personal scope, because
    the fire has no request principal to resolve it later."""
    from ai.workflow_scheduler import workflow_scheduler
    from core.workflow_engine import EXECUTION_SCOPE_KEY

    bootstrap = SimpleNamespace(
        id="bootstrap-scheduled", email="admin@example.com",
        role="workspace_admin", tenant_id=None, workspace_id=None,
        status="active", is_active=True,
    )
    captured = {}

    def _capture(workflow_id, trigger_type, trigger_config,
                 input_data=None, authorized=False):
        captured["input_data"] = input_data
        return "job-bootstrap-scope"

    app = FastAPI()
    app.include_router(workflow_endpoints.router)
    app.dependency_overrides[get_current_user] = lambda: bootstrap
    original = workflow_endpoints.load_workflows
    workflow_endpoints.load_workflows = lambda: [public_world["workflow"]]
    try:
        with patch.object(
            workflow_scheduler, "schedule_workflow", side_effect=_capture,
        ):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                    transport=transport, base_url="http://test") as client:
                response = await client.post(
                    f"/workflows/{public_world['workflow_id']}/schedule",
                    json={
                        "trigger_type": "interval",
                        "trigger_config": {"minutes": 30},
                        "input_data": {"x": 1},
                    })
    finally:
        workflow_endpoints.load_workflows = original

    assert response.status_code == 200, response.text
    assert captured["input_data"][EXECUTION_SCOPE_KEY] == {
        "tenant_id": "default",
        "workspace_id": "default",
        "user_id": "bootstrap-scheduled",
    }


async def test_bootstrap_own_execution_list_keeps_stamped_and_legacy_null(
        public_world):
    """The normal Executions list keeps both a newly stamped Personal run and
    an older own NULL-tenant run, without surfacing another owner's row."""
    from core import workflow_ui_endpoints
    from core.models import WorkflowExecution as WorkflowExecutionRow

    bootstrap = SimpleNamespace(
        id="bootstrap-list", email="admin@example.com",
        role="workspace_admin", tenant_id=None, workspace_id=None,
        status="active", is_active=True,
    )
    state_manager = ExecutionStateManager()
    new_id = await state_manager.create_execution(
        public_world["workflow_id"], {},
        identity={
            "user_id": "bootstrap-list",
            "tenant_id": "default",
            "workspace_id": "default",
        },
    )
    old_id = await state_manager.create_execution(
        public_world["workflow_id"], {},
        identity={
            "user_id": "bootstrap-list",
            "tenant_id": "legacy-tenant",
            "workspace_id": "legacy-workspace",
        },
    )
    foreign_id = await state_manager.create_execution(
        public_world["workflow_id"], {},
        identity={
            "user_id": "other-owner",
            "tenant_id": "default",
            "workspace_id": "default",
        },
    )
    with get_db_session() as db:
        old = db.query(WorkflowExecutionRow).filter(
            WorkflowExecutionRow.execution_id == old_id).one()
        old.tenant_id = None
        old.workspace_id = None
        db.commit()

    app = FastAPI()
    app.include_router(workflow_ui_endpoints.router)
    app.dependency_overrides[get_current_user] = lambda: bootstrap
    with patch(
        "advanced_workflow_orchestrator.get_orchestrator",
        return_value=SimpleNamespace(active_contexts={}),
    ):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            response = await client.get("/executions")

    assert response.status_code == 200, response.text
    listed = {
        execution["execution_id"] for execution in response.json()["executions"]
    }
    assert new_id in listed
    assert old_id in listed
    assert foreign_id not in listed


async def test_public_workflow_rejection_leaves_zero_effect(public_world):
    state_manager = ExecutionStateManager()
    transport = httpx.ASGITransport(app=_app(public_world))
    with patch.object(WorkflowEngine, "_notify_workflow_paused",
                      new=lambda *a, **k: None):
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            execution_id = await _start(client, public_world["workflow_id"])
            await _wait_status(state_manager, execution_id, "PAUSED")
            approval = (await _pending(client))[0]

            decision = await _decide(client, approval["id"], "rejected")
            assert decision.status_code == 200, decision.text
            failed = await _wait_status(state_manager, execution_id, "FAILED")

            assert failed["outputs"] == {}
            assert _dispatch_count(execution_id) == 0
            with get_db_session() as db:
                row = db.query(HITLAction).filter(
                    HITLAction.id == approval["id"]).first()
                assert row.status == "rejected"


async def test_changed_material_after_review_does_not_execute(public_world):
    state_manager = ExecutionStateManager()
    transport = httpx.ASGITransport(app=_app(public_world))
    with patch.object(WorkflowEngine, "_notify_workflow_paused",
                      new=lambda *a, **k: None):
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            execution_id = await _start(client, public_world["workflow_id"])
            await _wait_status(state_manager, execution_id, "PAUSED")
            approval = (await _pending(client))[0]

            # The guarded material changes after review: the old approval
            # must not authorize the new payload.
            public_world["workflow"]["steps"][0]["parameters"] = {
                "record": "changed-after-review"}

            decision = await _decide(client, approval["id"], "approved")
            assert decision.status_code == 200, decision.text
            paused = await _wait_status(state_manager, execution_id, "PAUSED")

            assert paused["outputs"] == {}
            assert _dispatch_count(execution_id) == 0
            with get_db_session() as db:
                rows = db.query(HITLAction).filter(
                    HITLAction.agent_id == public_world["agent_id"]).all()
                bound = [
                    row for row in rows
                    if (row.params or {}).get("execution_id") == execution_id
                ]
                assert {row.status for row in bound} == {"pending", "approved"}


@pytest.mark.parametrize("foreign_scope", ["workspace", "tenant"])
async def test_foreign_scope_cannot_see_or_decide_public_workflow_approval(
        public_world, foreign_scope):
    state_manager = ExecutionStateManager()
    app = _app(public_world)
    transport = httpx.ASGITransport(app=app)
    with patch.object(WorkflowEngine, "_notify_workflow_paused",
                      new=lambda *a, **k: None):
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            execution_id = await _start(client, public_world["workflow_id"])
            await _wait_status(state_manager, execution_id, "PAUSED")
            approval = (await _pending(client))[0]

            suffix = _suffix()
            tenant_id = public_world["tenant_id"]
            if foreign_scope == "tenant":
                tenant_id = f"tenant-other-{suffix}"
                with get_db_session() as db:
                    db.add(Tenant(id=tenant_id, name="Other", subdomain=f"o{suffix}"))
                    db.commit()
            workspace_id = f"workspace-other-{suffix}"
            user_id = f"reviewer-other-{suffix}"
            with get_db_session() as db:
                db.add(Workspace(id=workspace_id, name="Other", tenant_id=tenant_id))
                db.add(User(
                    id=user_id, email=f"{user_id}@example.invalid",
                    first_name="Other", last_name="Reviewer", role="team_lead",
                    tenant_id=tenant_id, workspace_id=workspace_id,
                    status="active", is_active=True,
                ))
                db.commit()
                foreign_user = db.query(User).filter(User.id == user_id).first()

            app.dependency_overrides[get_current_user] = lambda: foreign_user
            try:
                assert await _pending(client) == []
                decision = await _decide(client, approval["id"], "approved")
                assert decision.status_code == 404, decision.text
            finally:
                app.dependency_overrides[get_current_user] = (
                    lambda: public_world["user"])
                with get_db_session() as db:
                    db.query(User).filter(User.id == user_id).delete()
                    db.query(Workspace).filter(
                        Workspace.id == workspace_id).delete()
                    if foreign_scope == "tenant":
                        db.query(Tenant).filter(Tenant.id == tenant_id).delete()
                    db.commit()

            with get_db_session() as db:
                assert db.query(HITLAction).filter(
                    HITLAction.id == approval["id"]).first().status == "pending"


def _add_user(*, scope: str, tenant_id: str) -> dict:
    """Create an extra actor for peer/foreign visibility checks."""
    suffix = _suffix()
    user_id = f"reviewer-{scope}-{suffix}"
    workspace_id = f"workspace-{scope}-{suffix}"
    created_tenant = scope == "foreign"
    with get_db_session() as db:
        if created_tenant:
            db.add(Tenant(id=tenant_id, name="Other",
                          subdomain=f"o{suffix}"))
        db.add(Workspace(id=workspace_id, name=f"Workspace {suffix}",
                         tenant_id=tenant_id))
        db.add(User(
            id=user_id, email=f"{user_id}@example.invalid",
            first_name=scope.title(), last_name="Reviewer",
            role="team_lead", tenant_id=tenant_id,
            workspace_id=workspace_id, status="active", is_active=True,
        ))
        db.commit()
        user = db.query(User).filter(User.id == user_id).first()
    return {
        "user": user, "user_id": user_id, "workspace_id": workspace_id,
        "tenant_id": tenant_id, "created_tenant": created_tenant,
    }


def _remove_user(extra: dict) -> None:
    with get_db_session() as db:
        db.query(User).filter(User.id == extra["user_id"]).delete()
        db.query(Workspace).filter(
            Workspace.id == extra["workspace_id"]).delete()
        if extra["created_tenant"]:
            db.query(Tenant).filter(Tenant.id == extra["tenant_id"]).delete()
        db.commit()


async def test_own_execution_receipt_and_results_peer_foreign_denial(
        public_world):
    """The public start stamps the actor and only that actor reads results."""
    state_manager = ExecutionStateManager()
    app = _app(public_world)
    transport = httpx.ASGITransport(app=app)
    peer = _add_user(
        scope="peer", tenant_id=public_world["tenant_id"])
    foreign = _add_user(
        scope="foreign", tenant_id=f"tenant-foreign-{_suffix()}")
    try:
        with patch.object(WorkflowEngine, "_notify_workflow_paused",
                          new=lambda *a, **k: None):
            async with httpx.AsyncClient(
                    transport=transport, base_url="http://test") as client:
                execution_id = await _start(client, public_world["workflow_id"])
                await _wait_status(state_manager, execution_id, "PAUSED")

                with get_db_session() as db:
                    receipt = db.query(WorkflowExecution).filter(
                        WorkflowExecution.execution_id == execution_id).one()
                    assert receipt.tenant_id == public_world["tenant_id"]
                    assert receipt.user_id == public_world["user"].id
                    assert receipt.owner_id == public_world["user"].id

                own = await client.get(
                    f"/api/workflow-templates/executions/{execution_id}/results")
                assert own.status_code == 200, own.text
                assert own.json()["success"] is True

                app.dependency_overrides[get_current_user] = (
                    lambda: peer["user"])
                try:
                    denied = await client.get(
                        f"/api/workflow-templates/executions/"
                        f"{execution_id}/results")
                    assert denied.status_code == 404, denied.text
                finally:
                    app.dependency_overrides[get_current_user] = (
                        lambda: public_world["user"])

                app.dependency_overrides[get_current_user] = (
                    lambda: foreign["user"])
                try:
                    denied = await client.get(
                        f"/api/workflow-templates/executions/"
                        f"{execution_id}/results")
                    assert denied.status_code == 404, denied.text
                finally:
                    app.dependency_overrides[get_current_user] = (
                        lambda: public_world["user"])
    finally:
        _remove_user(peer)
        _remove_user(foreign)


async def test_caller_marker_and_job_input_cannot_forge_execution_owner(
        public_world):
    """Only the authenticated actor becomes the durable owner receipt."""
    from core.workflow_engine import (
        EXECUTION_SCOPE_KEY, freeze_execution_scope,
    )

    # Provider values are normalized to plain tokens; containers are not
    # provable identity and are dropped instead of stringified.
    provider_id = uuid.uuid4()
    frozen = freeze_execution_scope(
        {EXECUTION_SCOPE_KEY: {"user_id": "forged", "tenant_id": "forged"}},
        user_id=provider_id,
    )
    assert frozen[EXECUTION_SCOPE_KEY] == {"user_id": str(provider_id)}
    assert freeze_execution_scope({}, user_id={"nested": "object"}) == {}

    state_manager = ExecutionStateManager()
    transport = httpx.ASGITransport(app=_app(public_world))
    with patch.object(WorkflowEngine, "_notify_workflow_paused",
                      new=lambda *a, **k: None):
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            response = await client.post(
                f"/workflows/{public_world['workflow_id']}/execute",
                json={
                    EXECUTION_SCOPE_KEY: {
                        "workspace_id": "workspace-forged",
                        "tenant_id": "tenant-forged",
                        "user_id": "user-forged",
                    },
                    # Plain caller keys are workflow inputs, never identity.
                    "user_id": "user-forged",
                    "owner_id": "user-forged",
                    "tenant_id": "tenant-forged",
                })
            assert response.status_code == 200, response.text
            execution_id = response.json()["execution_id"]
            await _wait_status(state_manager, execution_id, "PAUSED")

            with get_db_session() as db:
                receipt = db.query(WorkflowExecution).filter(
                    WorkflowExecution.execution_id == execution_id).one()
                assert receipt.tenant_id == public_world["tenant_id"]
                assert receipt.user_id == public_world["user"].id
                assert receipt.owner_id == public_world["user"].id

            state = await state_manager.get_execution_state(execution_id)
            assert state["input_data"][EXECUTION_SCOPE_KEY] == {
                "workspace_id": public_world["workspace_id"],
                "tenant_id": public_world["tenant_id"],
                "user_id": public_world["user"].id,
            }


async def test_direct_manager_cannot_stamp_ownership_from_input_marker(
        public_world):
    """The durable writer only trusts an explicit identity argument.

    ``create_execution`` is a public internal surface: a direct caller can
    supply any ``input_data``. The reserved marker in that data is untrusted
    and must be stripped, never used to stamp tenant/user/owner.
    """
    from core.workflow_engine import EXECUTION_SCOPE_KEY

    state_manager = ExecutionStateManager()
    execution_id = await state_manager.create_execution(
        public_world["workflow_id"],
        {
            EXECUTION_SCOPE_KEY: {
                "workspace_id": public_world["workspace_id"],
                "tenant_id": public_world["tenant_id"],
                "user_id": public_world["user"].id,
            },
            # Plain input keys are workflow parameters, never identity.
            "user_id": public_world["user"].id,
            "owner_id": public_world["user"].id,
            "tenant_id": public_world["tenant_id"],
            "x": 1,
        },
    )

    with get_db_session() as db:
        receipt = db.query(WorkflowExecution).filter(
            WorkflowExecution.execution_id == execution_id).one()
        assert receipt.tenant_id is None
        assert receipt.user_id is None
        assert receipt.owner_id is None

    state = await state_manager.get_execution_state(execution_id)
    assert EXECUTION_SCOPE_KEY not in state["input_data"]
    assert state["input_data"]["x"] == 1


async def test_legacy_schedule_without_actor_stays_unattributed(
        public_world, tmp_path):
    """An older schedule with no trusted actor gains no tenant-wide read."""
    from ai.workflow_scheduler import WorkflowScheduler
    from core.workflow_engine import freeze_execution_scope

    state_manager = ExecutionStateManager()
    scheduler = WorkflowScheduler(
        db_url=f"sqlite:///{tmp_path / 'legacy-schedule.db'}")
    scheduler.reschedule_system_pipelines = lambda: None
    scheduler.start()
    try:
        # Job args written before actor capture: scope only, no owner.
        legacy_inputs = freeze_execution_scope(
            {},
            workspace_id=public_world["workspace_id"],
            tenant_id=public_world["tenant_id"],
        )
        scheduler.schedule_workflow(
            public_world["workflow_id"], "date",
            {"run_date": datetime.now(timezone.utc) + timedelta(seconds=0.2)},
            legacy_inputs, authorized=False,
        )

        with patch.object(WorkflowEngine, "_notify_workflow_paused",
                          new=lambda *a, **k: None):
            execution_id = await _wait_execution_for_workflow(
                public_world["workflow_id"])
            await _wait_status(state_manager, execution_id, "PAUSED")

            with get_db_session() as db:
                receipt = db.query(WorkflowExecution).filter(
                    WorkflowExecution.execution_id == execution_id).one()
                # No actor proves nothing: all identity stays NULL. Stamping
                # the tenant alone would make it tenant-wide readable.
                assert receipt.tenant_id is None
                assert receipt.user_id is None
                assert receipt.owner_id is None

            transport = httpx.ASGITransport(app=_app(public_world))
            async with httpx.AsyncClient(
                    transport=transport, base_url="http://test") as client:
                denied = await client.get(
                    f"/api/workflow-templates/executions/{execution_id}/results")
                assert denied.status_code == 404, denied.text
    finally:
        scheduler.shutdown()
