"""Stock invoice reservations against the existing workflow execution table."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
import sqlite3

import pytest
from sqlalchemy import create_engine, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

import core.execution_state_manager as esm
from core.models import Team, Tenant, User, WorkflowExecution, Workspace, user_workspaces

IDENTITY = {"user_id": "owner-1", "tenant_id": "tenant-1", "workspace_id": "workspace-1"}


@pytest.mark.parametrize("column, expected", [("execution_id", True), ("status", False)])
def test_sqlite_reservation_conflict_requires_the_exact_primary_key(column, expected):
    with sqlite3.connect(":memory:") as connection:
        connection.execute("CREATE TABLE workflow_executions (execution_id TEXT PRIMARY KEY, status TEXT UNIQUE)")
        connection.execute("INSERT INTO workflow_executions VALUES (?, ?)", ("old", "pending"))
        duplicate = ("old", "running") if column == "execution_id" else ("new", "pending")
        with pytest.raises(sqlite3.IntegrityError) as raised:
            connection.execute("INSERT INTO workflow_executions VALUES (?, ?)", duplicate)

    error = IntegrityError("INSERT INTO workflow_executions (execution_id, status)", duplicate, raised.value)
    assert esm._is_execution_id_primary_key_violation(error) is expected


@pytest.mark.parametrize(
    "sqlstate, constraint_name, expected",
    [
        ("23505", "workflow_executions_pkey", True),
        ("23505", "workflow_executions_other_unique", False),
        ("23503", "workflow_executions_pkey", False),
    ],
)
def test_postgres_reservation_conflict_requires_duplicate_key_and_exact_constraint(
    sqlstate, constraint_name, expected,
):
    driver_error = Exception("synthetic asyncpg diagnostic")
    driver_error.sqlstate = sqlstate
    driver_error.constraint_name = constraint_name
    wrapper = Exception("synthetic adapter error")
    wrapper.__cause__ = driver_error
    error = IntegrityError("INSERT INTO workflow_executions (execution_id, status)", {}, wrapper)
    assert esm._is_execution_id_primary_key_violation(error) is expected


@pytest.fixture
def store(tmp_path, monkeypatch):
    postgres_url = os.environ.get("ATOM_INVOICE_RACE_POSTGRES_URL")
    tables = [Workspace.__table__, User.__table__, user_workspaces,
              WorkflowExecution.__table__]
    if postgres_url:
        url = make_url(postgres_url)
        assert url.drivername == "postgresql+psycopg2"
        assert url.host == "127.0.0.1" and url.database == "invoice_race_test"
        schema_engine = create_engine(url)
        engine = create_async_engine(url.set(drivername="postgresql+asyncpg"))
        tables.extend((Tenant.__table__, Team.__table__))
    else:
        db_path = tmp_path / "invoice-reservations.db"
        schema_engine = create_engine(f"sqlite:///{db_path}")
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{db_path}",
            connect_args={"timeout": 30},
        )
    Workspace.metadata.create_all(schema_engine, tables=tables, checkfirst=False)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def session():
        async with sessions() as db:
            yield db

    monkeypatch.setattr(esm, "get_async_db_session", session)
    with Session(schema_engine) as db, db.begin():
        if postgres_url:
            db.add(Tenant(id=IDENTITY["tenant_id"], name="Invoice tenant",
                          subdomain="invoice-race-fixture"))
            db.flush()
        db.add(Workspace(
            id=IDENTITY["workspace_id"], tenant_id=IDENTITY["tenant_id"],
            name="Invoice workspace", status="active",
        ))
        db.flush()  # Persist the workspace before its users on PostgreSQL.
        db.add(User(
            id=IDENTITY["user_id"], email="owner@example.test",
            first_name="Fixture", last_name="Owner", role="admin", status="active",
            workspace_id=IDENTITY["workspace_id"], tenant_id=IDENTITY["tenant_id"],
            is_active=True,
        ))
        db.add(User(
            id="owner-2", email="member@example.test",
            first_name="Fixture", last_name="Recipient", role="member", status="active",
            workspace_id=None, tenant_id=IDENTITY["tenant_id"], is_active=True,
        ))
        db.flush()
        db.execute(user_workspaces.insert().values(
            user_id="owner-2", workspace_id=IDENTITY["workspace_id"],
        ))
    schema_engine.dispose()
    try:
        yield esm.ExecutionStateManager(), sessions
    finally:
        asyncio.run(engine.dispose())


@pytest.mark.asyncio
async def test_concurrent_replay_binds_one_exact_invoice_and_account_owner(store):
    manager, sessions = store
    options = dict(identity=IDENTITY, idempotency_key="original-click",
                   account_owner_user_id="owner-1")
    results = await asyncio.gather(*(
        manager.reserve_invoice_launch(" INV-001 ", **options) for _ in range(5)
    ))
    execution_id = results[0][0]
    assert {key for key, _ in results} == {execution_id}
    assert sum(created for _, created in results) == 1

    assert await manager.find_invoice_launch_reservation(" INV-001 ", **options) == execution_id
    with pytest.raises(esm.InvoiceLaunchConflict):
        await manager.reserve_invoice_launch("INV-001", **options)
    with pytest.raises(esm.InvoiceLaunchConflict):
        await manager.reserve_invoice_launch(
            " INV-001 ", **{**options, "account_owner_user_id": "owner-2"})

    async with sessions() as db:
        rows = (await db.scalars(select(WorkflowExecution))).all()
        assert len(rows) == 1
        row = rows[0]
        assert row.status == "PENDING" and row.version == 1
        assert row.user_id == row.owner_id == IDENTITY["user_id"]
        assert json.loads(row.input_data)[esm.EXECUTION_SCOPE_KEY] == IDENTITY
        assert json.loads(row.input_data)["invoice_number"] == " INV-001 "
        assert json.loads(row.context)[esm.INVOICE_ACCOUNT_OWNER_CONTEXT_KEY] == "owner-1"
        assert esm.EVENT_ADMISSION_KEY not in json.loads(row.context)


@pytest.mark.asyncio
async def test_readback_refuses_mutated_material_and_revoked_authority(store):
    manager, sessions = store
    options = dict(identity=IDENTITY, idempotency_key="original-click")
    assert await manager.find_invoice_launch_reservation("INV-1", **options) is None
    execution_id, created = await manager.reserve_invoice_launch("INV-1", **options)
    assert created
    async with sessions.begin() as db:
        execution = await db.get(WorkflowExecution, execution_id)
        inputs = json.loads(execution.input_data)
        execution.input_data = json.dumps({**inputs, "invoice_number": "changed"})
    with pytest.raises(esm.InvoiceLaunchConflict):
        await manager.find_invoice_launch_reservation("INV-1", **options)

    async with sessions.begin() as db:
        await db.execute(update(User).values(is_active=False))
    with pytest.raises(PermissionError):
        await manager.find_invoice_launch_reservation("INV-1", **options)
    with pytest.raises(PermissionError):
        await manager.reserve_invoice_launch("INV-1", **{**options, "idempotency_key": "new-click"})
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(WorkflowExecution)) == 1

@pytest.mark.asyncio
@pytest.mark.parametrize("column", ["owner_id", "user_id", "tenant_id"])
async def test_reservation_lookup_and_replay_refuse_inconsistent_row_scope(store, column):
    manager, sessions = store
    options = dict(identity=IDENTITY, idempotency_key="original-click")
    execution_id, created = await manager.reserve_invoice_launch("INV-1", **options)
    assert created

    async with sessions.begin() as db:
        execution = await db.get(WorkflowExecution, execution_id)
        setattr(execution, column, "inconsistent")

    with pytest.raises(esm.InvoiceLaunchConflict):
        await manager.find_invoice_launch_reservation("INV-1", **options)
    with pytest.raises(esm.InvoiceLaunchConflict):
        await manager.reserve_invoice_launch("INV-1", **options)

    async with sessions() as db:
        rows = (await db.scalars(select(WorkflowExecution))).all()
        assert len(rows) == 1
        assert rows[0].execution_id == execution_id
        assert getattr(rows[0], column) == "inconsistent"


@pytest.mark.asyncio
async def test_inactive_workspace_revoked_permission_and_owner_membership_are_refused(store):
    manager, sessions = store
    options = dict(identity=IDENTITY, idempotency_key="original-click",
                   account_owner_user_id="owner-2")
    execution_id, created = await manager.reserve_invoice_launch("INV-2", **options)
    assert created
    assert await manager.find_invoice_launch_reservation("INV-2", **options) == execution_id

    async with sessions.begin() as db:
        await db.execute(delete(user_workspaces).where(user_workspaces.c.user_id == "owner-2"))
    with pytest.raises(PermissionError, match="account owner"):
        await manager.find_invoice_launch_reservation("INV-2", **options)

    async with sessions.begin() as db:
        await db.execute(update(User).where(User.id == IDENTITY["user_id"]).values(role="viewer"))
    with pytest.raises(PermissionError, match="caller authority"):
        await manager.reserve_invoice_launch("INV-2", identity=IDENTITY, idempotency_key="other")

    async with sessions.begin() as db:
        await db.execute(update(Workspace).values(status="inactive"))
    with pytest.raises(PermissionError, match="workspace"):
        await manager.reserve_invoice_launch("INV-2", identity=IDENTITY, idempotency_key="other")
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(WorkflowExecution)) == 1

@pytest.mark.asyncio
async def test_owner_options_are_scoped_read_only_and_match_reservation_authority(store):
    _, sessions = store
    async with sessions.begin() as db:
        db.add(User(
            id="foreign-owner", email="foreign@example.test", first_name="Foreign",
            last_name="Owner", role="member", status="active", is_active=True,
            tenant_id="other-tenant", workspace_id=IDENTITY["workspace_id"],
        ))
    async with sessions() as db:
        options = await db.run_sync(esm.read_invoice_account_owner_options, IDENTITY)
        assert options == [
            {"id": "owner-1", "label": "Fixture Owner"},
            {"id": "owner-2", "label": "Fixture Recipient"},
        ]
        assert await db.scalar(select(func.count()).select_from(WorkflowExecution)) == 0
    async with sessions.begin() as db:
        await db.execute(delete(user_workspaces).where(user_workspaces.c.user_id == "owner-2"))
    async with sessions() as db:
        assert await db.run_sync(esm.read_invoice_account_owner_options, IDENTITY) == options[:1]
        with pytest.raises(PermissionError, match="caller authority"):
            await db.run_sync(esm.read_invoice_account_owner_options, {
                **IDENTITY, "workspace_id": "foreign-workspace",
            })


@pytest.mark.asyncio
async def test_recovery_snapshot_requires_a_server_reserved_execution(store):
    manager, sessions = store
    execution_id, created = await manager.reserve_invoice_launch(
        "INV-1", identity=IDENTITY, idempotency_key="stock-click",
        account_owner_user_id="owner-2",
    )
    assert created
    assert await manager.read_invoice_launch_snapshot(execution_id) == {
        "execution_id": execution_id,
        "invoice_number": "INV-1",
        "identity": IDENTITY,
        "account_owner_user_id": "owner-2",
        "status": "PENDING",
        "version": 1,
    }
    normal = await manager.create_execution(
        esm.INVOICE_LAUNCH_WORKFLOW_ID,
        {"invoice_number": "INV-1", esm._INVOICE_LAUNCH_CONTEXT_KEY: {
            "schema": esm._INVOICE_LAUNCH_SCHEMA, "execution_id": execution_id,
        }},
        identity=IDENTITY,
    )
    with pytest.raises(esm.InvoiceLaunchConflict, match="not verified"):
        await manager.read_invoice_launch_snapshot(normal)

    async with sessions.begin() as db:
        execution = await db.get(WorkflowExecution, execution_id)
        context = json.loads(execution.context)
        context[esm._INVOICE_LAUNCH_CONTEXT_KEY]["execution_id"] = normal
        execution.context = json.dumps(context)
    with pytest.raises(esm.InvoiceLaunchConflict, match="not verified"):
        await manager.read_invoice_launch_snapshot(execution_id)
    assert await manager.read_invoice_launch_snapshot("absent") is None


@pytest.mark.asyncio
async def test_reserved_invoice_plan_preserves_exact_lookup_and_send_review(store):
    from core.assignment_plan import validate_assignment
    from core.invoice_reminder_plan import build_invoice_reminder_plan

    manager, _ = store
    execution_id, _ = await manager.reserve_invoice_launch(
        "INV-03", identity=IDENTITY, idempotency_key="plan-click",
    )
    snapshot = await manager.read_invoice_launch_snapshot(execution_id)
    plan = build_invoice_reminder_plan(
        invoice_number=snapshot["invoice_number"], **snapshot["identity"],
    )

    validate_assignment(plan)
    assert plan["employee_id"] == IDENTITY["user_id"]
    assert plan["workspace_id"] == IDENTITY["workspace_id"]
    assert plan["tenant_id"] == IDENTITY["tenant_id"]
    lookup, draft, send, reply, commitment, ledger = plan["steps"]
    assert lookup["inputs"] == {"invoice_number": "INV-03"}
    assert draft["inputs"]["expected_invoice_id"] == {"$ref": "lookup.data.invoice_id"}
    assert send["approval"]["required"] is True
    assert send["inputs"]["draft_revision"] == {"$ref": "prepare.artifact.revision"}
    assert reply["depends_on"] == ["send"]
    assert commitment["depends_on"] == ["reply"]
    assert ledger["depends_on"] == ["commitment", "lookup"]
    assert (await manager.read_invoice_launch_snapshot(execution_id)) == snapshot


@pytest.mark.asyncio
async def test_invoice_reservation_input_update_preserves_bound_material(store):
    manager, _ = store
    options = dict(identity=IDENTITY, idempotency_key="original-click")
    execution_id, _ = await manager.reserve_invoice_launch("INV-001", **options)
    original = await manager.get_execution_state(execution_id)

    await manager.update_execution_inputs(execution_id, {
        esm.EXECUTION_SCOPE_KEY: {"user_id": "other-owner"},
        esm.INVOICE_INTENT_KEY: "forged",
        esm.INVOICE_NUMBER_KEY: "INV-002",
        "note": "ordinary update",
    })

    state = await manager.get_execution_state(execution_id)
    assert state["input_data"]["note"] == "ordinary update"
    for key in (esm.EXECUTION_SCOPE_KEY, esm.INVOICE_INTENT_KEY, esm.INVOICE_NUMBER_KEY):
        assert state["input_data"][key] == original["input_data"][key]
    assert await manager.find_invoice_launch_reservation("INV-001", **options) == execution_id


@pytest.mark.asyncio
async def test_ordinary_execution_cannot_create_an_invoice_reservation_marker(store):
    manager, _ = store
    execution_id = await manager.create_execution(
        "other_workflow", {esm.INVOICE_INTENT_KEY: "forged", "note": "kept"},
        identity=IDENTITY,
    )
    state = await manager.get_execution_state(execution_id)
    assert esm.INVOICE_INTENT_KEY not in state["input_data"]
    assert state["input_data"]["note"] == "kept"
    await manager.update_execution_inputs(execution_id, {
        esm.INVOICE_INTENT_KEY: "forged again",
        esm.INVOICE_NUMBER_KEY: "ordinary input",
    })
    updated = await manager.get_execution_state(execution_id)
    assert esm.INVOICE_INTENT_KEY not in updated["input_data"]
    assert updated["input_data"][esm.INVOICE_NUMBER_KEY] == "ordinary input"
    assert await manager.read_invoice_launch_snapshot(execution_id) is None
