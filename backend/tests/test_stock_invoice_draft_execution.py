"""Execute a stock invoice assignment against the local accounting ledger."""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
import re
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from accounting.models import Entity, EntityType, Invoice, InvoiceStatus
import core.execution_state_manager as esm
from core.invoice_launch_attachment import attach_reserved_invoice
from core.canvas_email_service import EmailCanvasService
from core.models import AuditLog, Canvas, Workspace
from tests.test_assignment_routes import route_env


@pytest.mark.asyncio
@pytest.mark.parametrize("delivery", ["not_approved", "changed_invoice", "accepted_only"])
async def test_stock_invoice_uses_recorded_ledger_and_exact_send_review(
    route_env, monkeypatch, tmp_path, delivery,
):
    factory = route_env["factory"]
    identity = {"user_id": "lead-1", "workspace_id": "ws-1", "tenant_id": "tenant-1"}
    with factory.begin() as db:
        db.add(Workspace(id="ws-1", tenant_id="tenant-1", name="Books", status="active"))
        db.add(Entity(
            id="recorded-customer", workspace_id="ws-1", name="Fixture Customer",
            email="invoice-recipient@example.test", type=EntityType.CUSTOMER,
        ))
        due = datetime(2024, 1, 1, tzinfo=timezone.utc)
        db.add(Invoice(
            id="recorded-invoice", workspace_id="ws-1", customer_id="recorded-customer",
            invoice_number="INV-009", issue_date=due, due_date=due,
            amount=Decimal("364.85"), currency="USD", status=InvoiceStatus.OPEN,
        ))

    delivery_calls = []

    async def controlled_delivery(self, **payload):
        delivery_calls.append(payload)
        return {
            "status": "send_accepted", "accepted": True,
            "verified": False, "draft_id": "synthetic-provider-draft",
        }

    monkeypatch.setattr(EmailCanvasService, "send_email", controlled_delivery)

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
            "INV-009", identity=identity, idempotency_key="draft-proof",
        )
        snapshot = await manager.read_invoice_launch_snapshot(execution_id)
        executor = route_env["executor"]
        with factory() as db:
            attached = await attach_reserved_invoice(
                db, actor_user=SimpleNamespace(id="lead-1"), snapshot=snapshot,
                executor_factory=lambda _: executor,
            )
        assert attached["status"] == "verified", attached
        run_id = attached["data"]["run_id"]

        await executor.execute(run_id)
        record = executor.lifecycle.get_task(run_id)
        steps = {step["step_id"]: step for step in record["assignment"]["steps"]}
        assert steps["lookup"]["status"] == "applied", steps["lookup"]
        assert steps["prepare"]["status"] == "applied", steps["prepare"]
        assert steps["lookup"]["result"]["data"]["invoice_id"] == "recorded-invoice"
        assert steps["prepare"]["result"]["verification"]["status"] == "verified"
        assert steps["prepare"]["result"]["data"]["send_performed"] is False
        assert steps["send"]["status"] == "awaiting_approval", steps["send"]
        assert steps["reply"]["status"] == "pending", steps["reply"]
        assert steps["commitment"]["status"] == "pending", steps["commitment"]

        assert delivery_calls == []
        if delivery != "not_approved":
            decision = executor.approve_step(run_id, "send", approved_by="lead-1")
            assert decision["status"] == "approved", decision
        if delivery == "changed_invoice":
            with factory.begin() as db:
                db.get(Invoice, "recorded-invoice").amount = Decimal("365.85")

        await executor.execute(run_id)
        latest = executor.lifecycle.get_task(run_id)
        current = {step["step_id"]: step for step in latest["assignment"]["steps"]}
        assert current["reply"]["status"] == "pending"
        assert current["commitment"]["status"] == "pending"
        if delivery == "accepted_only":
            assert len(delivery_calls) == 1
            assert delivery_calls[0]["to_emails"] == ["invoice-recipient@example.test"]
            assert current["send"]["status"] == "uncertain", current["send"]
            await executor.execute(run_id)
            assert len(delivery_calls) == 1
        elif delivery == "changed_invoice":
            assert delivery_calls == []
            assert current["send"]["status"] == "failed", current["send"]
            assert current["send"]["failure"]["message"] == (
                "the invoice changed after the reminder draft was approved"
            )
        else:
            assert delivery_calls == []
            assert current["send"]["status"] == "awaiting_approval"

        with factory() as db:
            canvas = db.query(Canvas).one()
            assert canvas.workspace_id == "ws-1"
            assert canvas.created_by == "lead-1"
            assert canvas.content["to"] == "invoice-recipient@example.test"
            assert canvas.content["subject"] == "Payment reminder for invoice INV-009"
            amount = re.search(r"for ([0-9.]+) USD", canvas.content["body"])
            assert amount and Decimal(amount.group(1)) == Decimal("364.85")
            assert db.get(Invoice, "recorded-invoice").status == InvoiceStatus.OPEN
            assert db.query(AuditLog).filter(
                AuditLog.description == "Original assignment admission recorded"
            ).count() == 1
    finally:
        await engine.dispose()
