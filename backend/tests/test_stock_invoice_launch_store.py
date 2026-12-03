"""Stock invoice reservations against the existing workflow execution table."""

import asyncio
from contextlib import asynccontextmanager
import json

import pytest
import pytest_asyncio
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import core.execution_state_manager as esm
from core.models import User, WorkflowExecution

IDENTITY = {"user_id": "owner-1", "tenant_id": "tenant-1", "workspace_id": "workspace-1"}


@pytest_asyncio.fixture
async def store(tmp_path, monkeypatch):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'invoice-reservations.db'}",
        connect_args={"timeout": 30},
    )
    async with engine.begin() as connection:
        await connection.run_sync(User.__table__.create)
        await connection.run_sync(WorkflowExecution.__table__.create)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def session():
        async with sessions() as db:
            yield db

    monkeypatch.setattr(esm, "get_async_db_session", session)
    async with sessions.begin() as db:
        db.add(User(
            id=IDENTITY["user_id"], email="owner@example.test",
            first_name="Fixture", last_name="Owner", role="admin", status="active",
            workspace_id=IDENTITY["workspace_id"], tenant_id=IDENTITY["tenant_id"],
            is_active=True,
        ))
    try:
        yield esm.ExecutionStateManager(), sessions
    finally:
        await engine.dispose()


async def claim_actor(db, identity, account_owner):
    """Controlled predicate for testing the real transactional guard boundary."""
    assert account_owner is None or account_owner in {"owner-1", "owner-2"}
    claimed = await db.execute(update(User).where(
        User.id == identity["user_id"],
        User.workspace_id == identity["workspace_id"],
        User.tenant_id == identity["tenant_id"],
        User.status == "active",
        User.is_active.is_(True),
    ).values(status=User.status, updated_at=User.updated_at))
    if claimed.rowcount != 1:
        raise PermissionError("fixture authority changed")


@pytest.mark.asyncio
async def test_concurrent_replay_binds_one_exact_invoice_and_account_owner(store):
    manager, sessions = store
    options = dict(identity=IDENTITY, idempotency_key="original-click",
                   authority_guard=claim_actor, account_owner_user_id="owner-1")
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
    options = dict(identity=IDENTITY, idempotency_key="original-click",
                   authority_guard=claim_actor)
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
