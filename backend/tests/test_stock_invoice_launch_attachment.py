"""Stock reservation, task review and original assignment attachment."""

from contextlib import asynccontextmanager
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import core.execution_state_manager as esm
from core.autonomy_policy import create_never_rule
from core.assignment_launch_write_service import original_launch_allows_execution
from core.invoice_launch_attachment import (
    attach_reserved_invoice, recover_stock_invoice_reservations,
)
from core.models import ActionAutonomyRule, AuditLog, GoalRun, HITLAction, Notification, User, WorkflowExecution, Workspace
from core.workflow_engine import WorkflowEngine
from core.intervention_service import intervention_service
from core.hitl_resume import resume_after_hitl_decision
from tests.test_assignment_routes import route_env


@pytest.mark.parametrize(
    "route_env",
    [("lead-1", "ws-1", "tenant-1"), ("default", "default", "default")],
    indirect=True,
    ids=["named-scope", "literal-default"],
)
@pytest.mark.asyncio
@pytest.mark.parametrize("startup", [False, True], ids=["approval", "startup"])
async def test_stock_invoice_attaches_once_after_transactional_review(
    route_env, tmp_path, monkeypatch, startup,
):
    factory = route_env["factory"]
    actor = route_env["users"]["lead"]
    actor_id, workspace_id = actor.id, actor.workspace_id
    identity = {
        "user_id": actor_id, "workspace_id": workspace_id,
        "tenant_id": actor.tenant_id,
    }
    with factory.begin() as db:
        db.add(Workspace(id=workspace_id, tenant_id=actor.tenant_id, name="Invoices", status="active"))
    with factory() as db:
        rule = create_never_rule(
            db, actor_id, name="Review invoices", match={"domain": ["finance"]},
        )
        assert rule

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'routes.db'}")
    async_sessions = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def session():
        async with async_sessions() as db:
            yield db

    monkeypatch.setattr(esm, "get_async_db_session", session)
    from api.workflow_template_routes import router
    from core.auth import get_current_user
    from core.database import get_db

    app = FastAPI()
    app.include_router(router)
    viewer = {"id": actor_id}

    def viewer_session():
        with factory() as db:
            yield db

    def principal():
        with factory() as db:
            return db.get(User, viewer["id"])

    app.dependency_overrides[get_db] = viewer_session
    app.dependency_overrides[get_current_user] = principal

    async def read_receipt(execution_id, surface="status"):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://atom.test",
        ) as client:
            return await client.get(
                f"/api/workflow-templates/executions/{execution_id}/{surface}",
            )

    async def launch(invoice_number="INV-041", account_owner="member-1"):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://atom.test",
        ) as client:
            return await client.post(
                f"/api/workflow-templates/{esm.INVOICE_LAUNCH_WORKFLOW_ID}/execute",
                json={"invoice_number": invoice_number, "idempotency_key": "first",
                      "account_owner_user_id": account_owner},
            )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://atom.test",
    ) as client:
        options_url = (
            f"/api/workflow-templates/{esm.INVOICE_LAUNCH_WORKFLOW_ID}/account-owner-options"
        )
        options = await client.get(options_url)
        assert options.status_code == 200, options.text
        assert {actor_id, "member-1"} <= {owner["id"] for owner in options.json()}
        assert all(set(owner) == {"id", "label"} for owner in options.json())
        with factory() as db:
            assert db.query(WorkflowExecution).count() == 0
            assert db.query(GoalRun).count() == 0

    with factory.begin() as db:
        db.get(User, "member-1").workspace_id = "ws-2"
    denied = await launch()
    assert denied.status_code == 403, denied.text
    with factory.begin() as db:
        assert db.query(WorkflowExecution).count() == 0
        assert db.query(GoalRun).count() == 0
        assert db.query(HITLAction).count() == 0
        assert db.query(AuditLog).count() == 0
        db.get(User, "member-1").workspace_id = workspace_id

    manager = esm.get_state_manager()
    try:
        execution_id, _ = await manager.reserve_invoice_launch(
            "INV-041", identity=identity, idempotency_key="first",
            account_owner_user_id="member-1",
        )
        snapshot = await manager.read_invoice_launch_snapshot(execution_id)
        assert snapshot["account_owner_user_id"] == "member-1"
        pending_receipt = await read_receipt(execution_id)
        assert pending_receipt.status_code == 200, pending_receipt.text
        assert pending_receipt.json()["status"] == "PENDING"
        assert pending_receipt.json()["run_id"] is None
        for surface in ("status", "results"):
            assert (await read_receipt(esm.INVOICE_LAUNCH_WORKFLOW_ID, surface)).status_code == 404

        async def attach(material):
            with factory() as db:
                return await attach_reserved_invoice(
                    db, actor_user=SimpleNamespace(id=actor_id),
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
            monkeypatch.setattr("core.workflow_engine.get_workflow_engine", lambda: workflow_engine)
            paused = await launch()
            assert paused.status_code == 200, paused.text
            assert paused.json()["execution_id"] == execution_id
            assert paused.json()["workflow_status"] == "paused"
            assert paused.json()["run_id"] is None
            for scope_change in (
                {"workspace_id": "ws-2"},
                {"tenant_id": "other-tenant"},
                {"user_id": "member-1"},
            ):
                with factory.begin() as db:
                    scoped = db.query(HITLAction).one()
                    scoped_action_id = scoped.id
                    original_scope = {
                        "tenant_id": scoped.tenant_id,
                        "workspace_id": scoped.workspace_id,
                        "user_id": scoped.user_id,
                    }
                    other_scope = {**original_scope, **scope_change}
                    db.add(HITLAction(
                        id="out-of-scope-review",
                        **other_scope,
                        agent_id=scoped.agent_id,
                        action_type=scoped.action_type,
                        platform=scoped.platform,
                        params=dict(scoped.params),
                        status="pending",
                    ))
                    db.delete(scoped)
                repeated = await launch()
                assert repeated.status_code == 200, repeated.text
                assert repeated.json()["execution_id"] == execution_id
                assert repeated.json()["workflow_status"] == "paused"
                assert repeated.json()["run_id"] is None
                with factory.begin() as db:
                    foreign = db.get(HITLAction, "out-of-scope-review")
                    assert foreign.status == "pending"
                    assert {key: getattr(foreign, key) for key in other_scope} == other_scope
                    scoped = db.query(HITLAction).filter_by(**original_scope).one()
                    assert scoped.id == scoped_action_id
                    assert db.query(HITLAction).count() == 2
                    db.delete(foreign)
            assert (await launch("INV-099")).status_code == 409
            assert (await launch(account_owner=actor_id)).status_code == 409
        with factory() as db:
            action = db.query(HITLAction).one()
            assert action.params["execution_id"] == execution_id
            assert action.user_id == identity["user_id"]
            action_id = action.id
            original_bindings = action.params["rule_bindings"]
            if not startup:
                rule = db.query(ActionAutonomyRule).one()
                rule.revision += 1
                revised_revision = rule.revision
                db.commit()

        if not startup:
            for _ in range(2):
                revised = await launch()
                assert revised.status_code == 200, revised.text
                assert revised.json()["execution_id"] == execution_id
                assert revised.json()["workflow_status"] == "paused"
                assert revised.json()["run_id"] is None
            with factory() as db:
                stale = db.get(HITLAction, action_id)
                assert stale.params["rule_bindings"] == original_bindings
                current = db.query(HITLAction).filter(HITLAction.id != action_id).one()
                assert current.params["rule_bindings"] == [
                    {**original_bindings[0], "revision": revised_revision},
                ]
                assert db.query(GoalRun).count() == 0
                stale_action_id = action_id
                action_id = current.id

        monkeypatch.setattr("core.intervention_service.get_db_session", factory)
        if not startup:
            stale_approval = await intervention_service._approve_intervention_decision(
                stale_action_id, approver_id=actor_id,
            )
            assert stale_approval["success"], stale_approval
            with factory() as db:
                bind = db.get_bind()
            stale_result = await resume_after_hitl_decision(
                stale_action_id, approved=True, reviewer_id=actor_id, bind=bind,
            )
            assert stale_result["status"] == "STALE", stale_result
            with factory() as db:
                assert db.query(GoalRun).count() == 0
                assert db.get(WorkflowExecution, execution_id).status == "PAUSED"

        approved = await intervention_service._approve_intervention_decision(
            action_id, approver_id=actor_id,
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
                action_id, approved=True, reviewer_id=actor_id, bind=bind,
            )
            assert resumed["status"] == "ATTACHED", resumed
            run_id = resumed["run_id"]
        assert original_launch_allows_execution(run_id, factory)
        if not startup:
            replayed = await launch()
            assert replayed.status_code == 200, replayed.text
            assert replayed.json()["execution_id"] == execution_id
            assert replayed.json()["run_id"] == run_id
        latest = await manager.read_invoice_launch_snapshot(execution_id)
        assert latest["status"] == "ATTACHED"
        assert latest["account_owner_user_id"] == "member-1"
        for surface in ("status", "results"):
            receipt = await read_receipt(execution_id, surface)
            assert receipt.status_code == 200, receipt.text
            assert receipt.json() == {
                "success": True,
                "execution_id": execution_id,
                "workflow_id": esm.INVOICE_LAUNCH_WORKFLOW_ID,
                "status": "ATTACHED",
                "run_id": run_id,
                "assignment_status": receipt.json()["assignment_status"],
            }
            viewer["id"] = "member-1"
            assert (await read_receipt(execution_id, surface)).status_code == 404
            viewer["id"] = actor_id

        notice_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"atom:invoice-owner:{run_id}"))
        with factory.begin() as db:
            db.add(Notification(
                id=notice_id, user_id="member-1", workspace_id=identity["workspace_id"],
                tenant_id=identity["tenant_id"], title="Invoice follow-up needs attention",
                message="Review the original assignment for invoice INV-041.",
            ))
        for surface in ("status", "results"):
            receipt = await read_receipt(execution_id, surface)
            assert receipt.json()["owner_notice"] == {
                "status": "delivered", "channel": "in_app", "notification_id": notice_id,
            }
        with factory.begin() as db:
            db.get(Notification, notice_id).user_id = actor_id
        for surface in ("status", "results"):
            receipt = await read_receipt(execution_id, surface)
            assert receipt.json()["owner_notice"] == {"status": "unverified"}
        with factory.begin() as db:
            db.delete(db.get(Notification, notice_id))
        with factory.begin() as db:
            db.get(User, actor_id).is_active = False
        for surface in ("status", "results"):
            assert (await read_receipt(execution_id, surface)).status_code in (403, 404)
        with factory.begin() as db:
            owner = db.get(User, actor_id)
            owner.is_active = True
            owner.workspace_id = "ws-2"
        for surface in ("status", "results"):
            assert (await read_receipt(execution_id, surface)).status_code in (403, 404)
        with factory.begin() as db:
            db.get(User, actor_id).workspace_id = workspace_id
        for surface in ("status", "results"):
            restored = await read_receipt(execution_id, surface)
            assert restored.status_code == 200
            assert restored.json()["run_id"] == run_id

        with factory() as db:
            original_inputs = db.get(WorkflowExecution, execution_id).input_data
        for invalid_inputs in ("not-json", "{}", '{"_atom_execution_scope": "invalid"}'):
            with factory.begin() as db:
                db.get(WorkflowExecution, execution_id).input_data = invalid_inputs
            for surface in ("status", "results"):
                rejected = await read_receipt(execution_id, surface)
                assert rejected.status_code == 404, rejected.text
        with factory.begin() as db:
            db.get(WorkflowExecution, execution_id).input_data = original_inputs
        for surface in ("status", "results"):
            restored = await read_receipt(execution_id, surface)
            assert restored.status_code == 200, restored.text
            assert restored.json()["run_id"] == run_id

        replay = await attach(latest)
        assert replay["status"] == "already_applied", replay
        assert replay["data"]["run_id"] == run_id
        with factory() as db:
            assert db.query(GoalRun).count() == 1
            assert db.query(WorkflowExecution).count() == 1
            assert db.query(AuditLog).count() == 1
            row = db.get(WorkflowExecution, execution_id)
            assert json.loads(row.context)["_atom_stock_invoice_assignment"] == run_id
            context = json.loads(row.context)
            context["_atom_stock_invoice_assignment"] = "other-run"
            row.context = json.dumps(context)
            db.commit()

        assert not original_launch_allows_execution(run_id, factory)
        unverified = await read_receipt(execution_id, "results")
        assert unverified.json()["status"] == "ATTACHMENT_UNVERIFIED"
        assert unverified.json()["run_id"] is None
        held = await route_env["executor"].execute(run_id)
        assert held["launch_hold"] == {
            "code": "ASSIGNMENT_LAUNCH_UNVERIFIED", "dispatch": "not_attempted",
        }
        broken_link = await attach(latest)
        assert broken_link["status"] not in ("verified", "already_applied")
        with factory() as db:
            assert db.query(GoalRun).count() == 1
            assert db.query(WorkflowExecution).count() == 1
            assert db.query(AuditLog).count() == 1
    finally:
        await engine.dispose()
