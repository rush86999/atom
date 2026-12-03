"""Stock reservation, task review and original assignment attachment."""

from contextlib import asynccontextmanager
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import core.execution_state_manager as esm
from core.autonomy_policy import create_never_rule
from core.assignment_launch_write_service import original_launch_allows_execution
from core.invoice_launch_attachment import (
    attach_reserved_invoice, recover_stock_invoice_reservations,
)
from core.models import ActionAutonomyRule, AuditLog, GoalRun, HITLAction, WorkflowExecution, Workspace
from core.workflow_engine import WorkflowEngine
from core.intervention_service import intervention_service
from core.hitl_resume import resume_after_hitl_decision
from tests.test_assignment_routes import route_env


@pytest.mark.asyncio
@pytest.mark.parametrize("startup", [False, True], ids=["approval", "startup"])
async def test_stock_invoice_attaches_once_after_transactional_review(
    route_env, tmp_path, monkeypatch, startup,
):
    factory = route_env["factory"]
    identity = {"user_id": "lead-1", "workspace_id": "ws-1", "tenant_id": "tenant-1"}
    with factory.begin() as db:
        db.add(Workspace(id="ws-1", tenant_id="tenant-1", name="Invoices", status="active"))
    with factory() as db:
        rule = create_never_rule(
            db, "lead-1", name="Review invoices", match={"domain": ["finance"]},
        )
        assert rule

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'routes.db'}")
    async_sessions = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def session():
        async with async_sessions() as db:
            yield db

    monkeypatch.setattr(esm, "get_async_db_session", session)
    manager = esm.get_state_manager()
    try:
        execution_id, _ = await manager.reserve_invoice_launch(
            "INV-041", identity=identity, idempotency_key="first",
        )
        snapshot = await manager.read_invoice_launch_snapshot(execution_id)

        async def attach(material):
            with factory() as db:
                return await attach_reserved_invoice(
                    db, actor_user=SimpleNamespace(id="lead-1"),
                    snapshot=material, executor_factory=lambda _: route_env["executor"],
                )

        with pytest.raises(HTTPException, match="Invoice task review is required"):
            await attach(snapshot)
        with factory() as db:
            assert db.query(GoalRun).count() == 0
            assert db.query(AuditLog).count() == 0
            assert db.get(WorkflowExecution, execution_id).status == "PENDING"

        workflow_engine = WorkflowEngine()
        monkeypatch.setattr("core.workflow_engine.get_db_session", factory)
        monkeypatch.setattr(
            "core.workflow_engine.get_connection_manager",
            lambda: MagicMock(notify_workflow_status=AsyncMock()),
        )
        monkeypatch.setattr(workflow_engine, "_notify_workflow_paused", MagicMock())
        if startup:
            monkeypatch.setattr("core.workflow_engine.get_workflow_engine", lambda: workflow_engine)
            await recover_stock_invoice_reservations(limit=10)
            await recover_stock_invoice_reservations(limit=10)
            assert (await manager.read_invoice_launch_snapshot(execution_id))["status"] == "PAUSED"
        else:
            assert await workflow_engine.review_reserved_invoice_launch(execution_id) == "paused"
        with factory() as db:
            action = db.query(HITLAction).one()
            assert action.params["execution_id"] == execution_id
            assert action.user_id == identity["user_id"]
            action_id = action.id

        monkeypatch.setattr("core.intervention_service.get_db_session", factory)
        approved = await intervention_service._approve_intervention_decision(
            action_id, approver_id="lead-1",
        )
        assert approved["success"], approved
        with factory() as db:
            assert db.get(HITLAction, action_id).status == "approved"
            assert db.query(ActionAutonomyRule).one().enabled is True

        with factory() as db:
            bind = db.get_bind()
        if startup:
            await recover_stock_invoice_reservations(limit=10)
            await recover_stock_invoice_reservations(limit=10)
            with factory() as db:
                run_id = db.query(GoalRun).one().id
        else:
            resumed = await resume_after_hitl_decision(
                action_id, approved=True, reviewer_id="lead-1", bind=bind,
            )
            assert resumed["status"] == "ATTACHED", resumed
            run_id = resumed["run_id"]
        assert original_launch_allows_execution(run_id, factory)
        latest = await manager.read_invoice_launch_snapshot(execution_id)
        assert latest["status"] == "ATTACHED"
        replay = await attach(latest)
        assert replay["status"] == "already_applied", replay
        assert replay["data"]["run_id"] == run_id
        with factory() as db:
            assert db.query(GoalRun).count() == 1
            assert db.query(AuditLog).count() == 1
            row = db.get(WorkflowExecution, execution_id)
            assert json.loads(row.context)["_atom_stock_invoice_assignment"] == run_id
            context = json.loads(row.context)
            context["_atom_stock_invoice_assignment"] = "other-run"
            row.context = json.dumps(context)
            db.commit()

        assert not original_launch_allows_execution(run_id, factory)
        held = await route_env["executor"].execute(run_id)
        assert held["launch_hold"] == {
            "code": "ASSIGNMENT_LAUNCH_UNVERIFIED", "dispatch": "not_attempted",
        }
        broken_link = await attach(latest)
        assert broken_link["status"] not in ("verified", "already_applied")
        with factory() as db:
            assert db.query(GoalRun).count() == 1
            assert db.query(AuditLog).count() == 1
    finally:
        await engine.dispose()
