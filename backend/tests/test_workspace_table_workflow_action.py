from __future__ import annotations

import asyncio
import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from core.database import Base
from core.models import Tenant, User, Workspace, user_workspaces
from core.workflow_engine import EXECUTION_IDENTITY_KEY, WorkflowEngine
from core.workspace_table_models import (
    WorkspaceTable,
    WorkspaceTableColumn,
    WorkspaceTableCorrectionReceipt,
    WorkspaceTableRow,
    WorkspaceTableTriggerBinding,
    WorkspaceTableTriggerIntent,
    WorkspaceTableWorkflowEffect,
)
from core.workspace_table_service import WorkspaceTableService
import core.workspace_table_workflow_action as workflow_action


TABLES = [
    Tenant.__table__,
    Workspace.__table__,
    User.__table__,
    user_workspaces,
    WorkspaceTable.__table__,
    WorkspaceTableColumn.__table__,
    WorkspaceTableRow.__table__,
    WorkspaceTableCorrectionReceipt.__table__,
    WorkspaceTableTriggerBinding.__table__,
    WorkspaceTableTriggerIntent.__table__,
    WorkspaceTableWorkflowEffect.__table__,
]


@pytest.fixture()
def engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng, tables=TABLES)
    try:
        yield eng
    finally:
        Base.metadata.drop_all(eng, tables=TABLES)
        eng.dispose()


@pytest.fixture()
def session_factory(engine):
    return sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )


def _seed_scope(db, suffix: str, *, tenant: Tenant | None = None):
    if tenant is None:
        tenant = Tenant(
            id=f"tenant-{suffix}-{uuid.uuid4().hex[:8]}",
            name=f"Tenant {suffix}",
            subdomain=f"t-{suffix}-{uuid.uuid4().hex[:8]}",
            edition="enterprise",
            is_active=True,
        )
        db.add(tenant)
        db.flush()
    workspace = Workspace(
        id=f"ws-{suffix}-{uuid.uuid4().hex[:8]}",
        name=f"Workspace {suffix}",
        tenant_id=tenant.id,
        status="active",
    )
    db.add(workspace)
    db.flush()
    user = User(
        id=f"user-{suffix}-{uuid.uuid4().hex[:8]}",
        tenant_id=tenant.id,
        workspace_id=workspace.id,
        email=f"{suffix}-{uuid.uuid4().hex[:8]}@example.com",
        first_name="Test",
        last_name="Actor",
        role="owner",
        status="active",
        is_active=True,
    )
    db.add(user)
    db.commit()
    return tenant, workspace, user


def _seed_table(db, user_id: str) -> WorkspaceTable:
    service = WorkspaceTableService(db, actor_user_id=str(user_id))
    return service.create_table(
        "Fictional Workflow Invoices",
        "Workflow action fixture table",
        columns=[
            {"name": "Vendor", "type": "text", "required": True},
            {"name": "Amount", "type": "number"},
            {"name": "Done", "type": "checkbox"},
            {"name": "Due", "type": "date"},
        ],
    )


def _identity(workspace, user, *, execution_id: str = "exec-1", step_id: str = "step-1"):
    return {
        "workspace_id": str(workspace.id),
        "tenant_id": str(workspace.tenant_id),
        "user_id": str(user.id),
        "execution_id": execution_id,
        "step_id": step_id,
    }


def _step(identity: dict, *, service: str = "workspace_table", action: str = "create_row", fallback_service: str | None = None):
    step = {
        "id": identity.get("step_id") or "step-1",
        "service": service,
        "action": action,
        "execution_id": identity.get("execution_id"),
        "workspace_id": identity.get("workspace_id"),
        "tenant_id": identity.get("tenant_id"),
        "user_id": identity.get("user_id"),
        EXECUTION_IDENTITY_KEY: dict(identity),
    }
    if fallback_service:
        step["fallback_service"] = fallback_service
    return step


def _params(table_id: str, **overrides):
    payload = {
        "table_id": str(table_id),
        "data": {
            "Vendor": "Contoso",
            "Amount": 12.5,
            "Done": True,
            "Due": "2026-12-31",
        },
    }
    payload.update(overrides)
    return payload


def _counts(session_factory, table_id: str):
    with session_factory() as db:
        return {
            "rows": db.query(WorkspaceTableRow)
            .filter(WorkspaceTableRow.table_id == str(table_id))
            .count(),
            "receipts": db.query(WorkspaceTableCorrectionReceipt)
            .filter(WorkspaceTableCorrectionReceipt.table_id == str(table_id))
            .count(),
            "intents": db.query(WorkspaceTableTriggerIntent)
            .filter(WorkspaceTableTriggerIntent.table_id == str(table_id))
            .count(),
            "effects": db.query(WorkspaceTableWorkflowEffect)
            .filter(WorkspaceTableWorkflowEffect.table_id == str(table_id))
            .count(),
        }


def test_workspace_table_workflow_action_real_dispatch_replays_in_new_session(
    session_factory,
    monkeypatch,
):
    with session_factory() as db:
        _, workspace, user = _seed_scope(db, "dispatch")
        table = _seed_table(db, user.id)
        table_id = str(table.id)
        identity = _identity(
            workspace, user, execution_id="exec-dispatch", step_id="step-dispatch"
        )

    # Synthetic repository: route the action module's sessions to the
    # in-memory SQLite sessionmaker while using the real engine executor.
    monkeypatch.setattr(workflow_action, "get_db_session", session_factory)
    engine = WorkflowEngine.__new__(WorkflowEngine)
    step = _step(identity, service="workspace_table", action="create_row")
    params = _params(table_id)

    first = asyncio.run(engine._execute_step(step, params))
    assert first["status"] == "success"
    first_result = first["result"]
    assert first_result["status"] == "success"
    assert first_result["created"] is True
    assert first_result["replayed"] is False
    row_id = first_result["row_id"]
    assert row_id == first_result["row"]["id"]
    assert first_result["data"] == {
        "Vendor": "Contoso",
        "Amount": 12.5,
        "Done": True,
        "Due": "2026-12-31",
    }
    assert _counts(session_factory, table_id) == {
        "rows": 1,
        "receipts": 1,
        "intents": 1,
        "effects": 1,
    }

    with session_factory() as check_db:
        effect = check_db.query(WorkspaceTableWorkflowEffect).one()
        assert effect.workspace_id == identity["workspace_id"]
        assert effect.tenant_id == identity["tenant_id"]
        assert effect.actor_user_id == identity["user_id"]
        assert effect.execution_id == identity["execution_id"]
        assert effect.step_id == identity["step_id"]
        assert effect.effect_digest == first_result["effect_digest"]
        assert effect.effect_material_json["data"] == first_result["data"]
        assert effect.result_json["id"] == row_id
        receipt = check_db.query(WorkspaceTableCorrectionReceipt).one()
        intent = check_db.query(WorkspaceTableTriggerIntent).one()
        assert receipt.source == "workflow"
        assert receipt.actor_user_id == identity["user_id"]
        assert receipt.row_id == row_id
        assert intent.source == "workflow"
        assert intent.binding_id is None
        assert intent.status == "unbound"
        assert intent.row_id == row_id

    # Replay after row commit, through a brand-new DB session, returns the
    # original persisted result and creates no second row, receipt or effect.
    second = asyncio.run(engine._execute_step(step, params))
    assert second["status"] == "success"
    second_result = second["result"]
    assert second_result["status"] == "success"
    assert second_result["created"] is False
    assert second_result["replayed"] is True
    assert second_result["row_id"] == row_id
    assert second_result["row"] == first_result["row"]
    assert second_result["data"] == first_result["data"]
    assert second_result["effect_digest"] == first_result["effect_digest"]
    assert _counts(session_factory, table_id) == {
        "rows": 1,
        "receipts": 1,
        "intents": 1,
        "effects": 1,
    }


def test_workspace_table_workflow_action_changed_input_fails_for_same_key(
    session_factory,
):
    with session_factory() as db:
        _, workspace, user = _seed_scope(db, "changed")
        table = _seed_table(db, user.id)
        table_id = str(table.id)
        identity = _identity(
            workspace, user, execution_id="exec-changed", step_id="step-changed"
        )

    first = workflow_action.execute_workspace_table_action(
        "create_row",
        _params(table_id),
        step=_step(identity),
        db_factory=session_factory,
    )
    assert first["status"] == "success"
    assert first["created"] is True

    changed = workflow_action.execute_workspace_table_action(
        "create_row",
        {
            "table_id": table_id,
            "data": {
                "Vendor": "Different Vendor",
                "Amount": 999,
                "Done": False,
                "Due": "2026-12-31",
            },
        },
        step=_step(identity),
        db_factory=session_factory,
    )
    assert changed["status"] == "error"
    assert changed.get("error_code") == "effect_mismatch"
    assert changed["created"] is False
    assert _counts(session_factory, table_id) == {
        "rows": 1,
        "receipts": 1,
        "intents": 1,
        "effects": 1,
    }
    with session_factory() as db:
        row = db.query(WorkspaceTableRow).filter(
            WorkspaceTableRow.table_id == table_id
        ).one()
        assert row.id == first["row_id"]
        assert row.data_json["Vendor"] == "Contoso"


def test_workspace_table_workflow_action_cross_workspace_and_forged_scope_fail(
    session_factory,
):
    with session_factory() as db:
        tenant, workspace_a, user_a = _seed_scope(db, "xa")
        _, workspace_b, user_b = _seed_scope(db, "xb", tenant=tenant)
        table_b = _seed_table(db, user_b.id)
        table_b_id = str(table_b.id)
        identity_a = _identity(
            workspace_a, user_a, execution_id="exec-cross", step_id="step-cross"
        )
        forged_b = {
            "workspace_id": str(workspace_b.id),
            "tenant_id": str(tenant.id),
            "user_id": str(user_a.id),
            "execution_id": "exec-cross",
            "step_id": "step-cross",
        }

    # Workspace A cannot address workspace B's table id, even same tenant.
    denied_table = workflow_action.execute_workspace_table_action(
        "create_row",
        _params(table_b_id),
        step=_step(identity_a),
        db_factory=session_factory,
    )
    assert denied_table["status"] == "error"
    assert denied_table.get("status_code") == 404
    assert _counts(session_factory, table_b_id) == {
        "rows": 0,
        "receipts": 0,
        "intents": 0,
        "effects": 0,
    }

    # A definition/forged identity claiming another workspace is rejected by
    # reloading the current actor through the workspace scope resolver.
    stale_scope = workflow_action.execute_workspace_table_action(
        "create_row",
        _params(table_b_id),
        step=_step(forged_b),
        db_factory=session_factory,
    )
    assert stale_scope["status"] == "error"
    assert stale_scope.get("error_code") == "stale_actor"
    assert stale_scope.get("status_code") == 403
    assert _counts(session_factory, table_b_id) == {
        "rows": 0,
        "receipts": 0,
        "intents": 0,
        "effects": 0,
    }


def test_workspace_table_workflow_action_stale_actor_denied(session_factory):
    # Deactivated actor.
    with session_factory() as db:
        _, workspace, user = _seed_scope(db, "inactive")
        table = _seed_table(db, user.id)
        table_id = str(table.id)
        identity = _identity(
            workspace, user, execution_id="exec-inactive", step_id="step-1"
        )
        user.is_active = False
        user.status = "inactive"
        db.commit()

    inactive = workflow_action.execute_workspace_table_action(
        "create_row",
        _params(table_id),
        step=_step(identity),
        db_factory=session_factory,
    )
    assert inactive["status"] == "error"
    assert inactive.get("status_code") == 403
    assert _counts(session_factory, table_id) == {
        "rows": 0,
        "receipts": 0,
        "intents": 0,
        "effects": 0,
    }

    # Actor moved to another workspace after the execution identity was frozen.
    with session_factory() as db:
        tenant, workspace_a, user_a = _seed_scope(db, "moved-a")
        _, workspace_b, _ = _seed_scope(db, "moved-b", tenant=tenant)
        table_a = _seed_table(db, user_a.id)
        table_a_id = str(table_a.id)
        identity_moved = _identity(
            workspace_a, user_a, execution_id="exec-moved", step_id="step-1"
        )
        user_a.workspace_id = workspace_b.id
        db.commit()

    moved = workflow_action.execute_workspace_table_action(
        "create_row",
        _params(table_a_id),
        step=_step(identity_moved),
        db_factory=session_factory,
    )
    assert moved["status"] == "error"
    assert moved.get("error_code") == "stale_actor"
    assert moved.get("status_code") == 403
    assert _counts(session_factory, table_a_id) == {
        "rows": 0,
        "receipts": 0,
        "intents": 0,
        "effects": 0,
    }


def test_workspace_table_workflow_action_failed_commit_rolls_back_effect(
    session_factory,
    monkeypatch,
):
    with session_factory() as db:
        _, workspace, user = _seed_scope(db, "commit")
        table = _seed_table(db, user.id)
        table_id = str(table.id)
        identity = _identity(
            workspace, user, execution_id="exec-commit", step_id="step-commit"
        )

    failing_db = session_factory()
    original_commit = failing_db.commit

    def boom():
        raise RuntimeError("simulated workflow row commit failure")

    monkeypatch.setattr(failing_db, "commit", boom)

    @contextmanager
    def failing_factory():
        yield failing_db

    try:
        failed = workflow_action.execute_workspace_table_action(
            "create_row",
            _params(table_id),
            step=_step(identity),
            db_factory=failing_factory,
        )
    finally:
        monkeypatch.setattr(failing_db, "commit", original_commit)
        failing_db.close()

    assert failed["status"] == "error"
    assert failed.get("error_code") == "action_failed"
    assert _counts(session_factory, table_id) == {
        "rows": 0,
        "receipts": 0,
        "intents": 0,
        "effects": 0,
    }

    # The same identity can still create exactly one durable effect later.
    retried = workflow_action.execute_workspace_table_action(
        "create_row",
        _params(table_id),
        step=_step(identity),
        db_factory=session_factory,
    )
    assert retried["status"] == "success"
    assert retried["created"] is True
    assert _counts(session_factory, table_id) == {
        "rows": 1,
        "receipts": 1,
        "intents": 1,
        "effects": 1,
    }


def test_workspace_table_workflow_action_misconfigured_fails_without_fallback(
    session_factory,
    monkeypatch,
):
    with session_factory() as db:
        _, workspace, user = _seed_scope(db, "fallback")
        table = _seed_table(db, user.id)
        table_id = str(table.id)
        identity = _identity(
            workspace, user, execution_id="exec-fallback", step_id="step-fallback"
        )

    monkeypatch.setattr(workflow_action, "get_db_session", session_factory)
    engine = WorkflowEngine.__new__(WorkflowEngine)
    fallback_calls = []

    async def fake_fallback(action, params, connection_id=None):
        fallback_calls.append(action)
        return {"status": "success", "result": {"id": "unexpected-write"}}

    monkeypatch.setattr(engine, "_execute_database_action", fake_fallback)

    # Missing trusted identity: misconfigured durable write must fail, and a
    # configured fallback service must not be attempted.
    misconfigured_step = _step(
        identity, service="workspace_table", fallback_service="database"
    )
    misconfigured_step.pop(EXECUTION_IDENTITY_KEY)
    with pytest.raises(Exception):
        asyncio.run(engine._execute_step(misconfigured_step, _params(table_id)))
    assert fallback_calls == []
    assert _counts(session_factory, table_id) == {
        "rows": 0,
        "receipts": 0,
        "intents": 0,
        "effects": 0,
    }

    # Invalid typed row payload (number given as text) also fails and never
    # falls back to another write-capable service.
    bad_data_step = _step(
        identity, service="workspace_table", fallback_service="database"
    )
    bad_params = {
        "table_id": table_id,
        "data": {
            "Vendor": "Contoso",
            "Amount": "not-a-number",
            "Done": True,
            "Due": "2026-12-31",
        },
    }
    with pytest.raises(Exception):
        asyncio.run(engine._execute_step(bad_data_step, bad_params))
    assert fallback_calls == []
    assert _counts(session_factory, table_id) == {
        "rows": 0,
        "receipts": 0,
        "intents": 0,
        "effects": 0,
    }
