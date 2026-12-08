"""Execute a stock invoice assignment against the local accounting ledger."""

from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from accounting.models import Entity, EntityType, Invoice, InvoiceStatus
import core.execution_state_manager as esm
from core.invoice_launch_attachment import attach_reserved_invoice
from core.canvas_email_service import EmailCanvasService
from core.models import AuditLog, Canvas, Notification, User, Workspace
from core.notification_service import NotificationService
from core.assignment_recovery import recover_active_assignments_at_startup
from tests.test_assignment_routes import route_env


@pytest.mark.asyncio
@pytest.mark.parametrize("delivery", [
    "not_approved", "changed_invoice", "accepted_only", "verified_reply",
    "recorded_paid", "replacement_paid", "owner_attention",
    "reply_expired", "review_expired", "recipient_revoked", "notice_retry", "terminal_notice_retry",
])
async def test_stock_invoice_uses_recorded_ledger_and_exact_send_review(
    route_env, monkeypatch, tmp_path, delivery,
):
    factory = route_env["factory"]
    identity = {"user_id": "lead-1", "workspace_id": "ws-1", "tenant_id": "tenant-1"}
    owner_cases = (
        "owner_attention", "reply_expired", "review_expired", "recipient_revoked", "notice_retry", "terminal_notice_retry",
    )
    verified_delivery = delivery in (*owner_cases, "verified_reply", "recorded_paid", "replacement_paid")

    def assert_owner_notice(expected):
        with factory() as db:
            notices = db.query(Notification).filter(
                Notification.title == "Invoice follow-up needs attention"
            ).all()
            assert len(notices) == expected
            for notice in notices:
                assert (notice.user_id, notice.tenant_id, notice.workspace_id) == (
                    "member-1", "tenant-1", "ws-1",
                )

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
    reply_probes = []
    now = datetime.now(timezone.utc)

    class ControlledDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz is not None else now.replace(tzinfo=None)

    async def controlled_reply(lifecycle, run_id, operation_id, **scope):
        reply_probes.append((run_id, operation_id, scope))
        assert scope == {**{"actor_id": "lead-1", "tenant_id": "tenant-1",
                           "workspace_id": "ws-1"}, "reply": True}
        if len(reply_probes) == 1:
            return {"status": "not_found", "verified": False}
        return {
            "status": "reply_verified", "kind": "reply", "verified": True,
            "direct_reply_verified": len(reply_probes) == 3,
            "operation_id": operation_id, "message_id": "synthetic-provider-draft",
            "reply_message_id": "synthetic-customer-reply", "conversation_id": "synthetic-thread",
            "reply_sender": "invoice-recipient@example.test",
        }

    async def controlled_delivery(self, **payload):
        delivery_calls.append(payload)
        if verified_delivery:
            return {
                "status": "sent_verified", "accepted": True, "verified": True,
                "sent_items_verified": True, "draft_id": "synthetic-provider-draft",
            }
        return {
            "status": "send_accepted", "accepted": True,
            "verified": False, "draft_id": "synthetic-provider-draft",
        }

    monkeypatch.setattr(EmailCanvasService, "send_email", controlled_delivery)
    monkeypatch.setattr("core.assignment_invoice.datetime", ControlledDateTime)
    monkeypatch.setattr("core.outlook_draft_dispatch.read_outlook_dispatch_evidence", controlled_reply)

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
            account_owner_user_id="member-1" if delivery in owner_cases else None,
        )
        snapshot = await manager.read_invoice_launch_snapshot(execution_id)
        executor = route_env["executor"]
        executor.clock = lambda: now.timestamp()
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
        if not verified_delivery:
            assert current["reply"]["status"] == "pending"
            assert current["commitment"]["status"] == "pending"
        if verified_delivery:
            assert current["send"]["status"] == "applied", current["send"]
            assert current["reply"]["status"] == "waiting", current["reply"]
            assert len(reply_probes) == 1
            await executor.execute(run_id)
            assert len(reply_probes) == 1

            if delivery in ("reply_expired", "notice_retry"):
                now += timedelta(days=1, seconds=1)
                if delivery == "notice_retry":
                    failed_attempts = []

                    async def unavailable_notice(self, **payload):
                        failed_attempts.append(payload)
                        return {"success": False, "error": "unavailable"}

                    with monkeypatch.context() as failed_delivery:
                        failed_delivery.setattr(
                            NotificationService, "send_workflow_notification", unavailable_notice,
                        )
                        await executor.execute(run_id)
                    assert len(failed_attempts) == 1
                    assert failed_attempts[0]["user_id"] == "member-1"
                    assert_owner_notice(0)
                    restarted = type(executor)(executor.lifecycle, adapters=executor.adapters)
                    await restarted.recover_ready_assignments()
                    assert_owner_notice(1)
                    with factory() as db:
                        assert db.get(Notification, failed_attempts[0]["operation_id"])
                    await restarted.recover_ready_assignments()
                else:
                    await executor.execute(run_id)
                    await executor.execute(run_id)
                expired = executor.lifecycle.get_task(run_id)["assignment"]
                reply = next(step for step in expired["steps"] if step["step_id"] == "reply")
                assert reply["waiting"]["event"] == "invoice_reply_expired"
                assert len(reply_probes) == 1
                assert len(delivery_calls) == 1
                assert_owner_notice(1)
                return

            now += timedelta(minutes=16)
            await executor.execute(run_id)
            current = {step["step_id"]: step for step in executor.lifecycle.get_task(run_id)["assignment"]["steps"]}
            assert current["reply"]["status"] == "waiting", current["reply"]
            assert len(reply_probes) == 2

            now += timedelta(minutes=16)
            await executor.execute(run_id)
            current = {step["step_id"]: step for step in executor.lifecycle.get_task(run_id)["assignment"]["steps"]}
            assert current["reply"]["status"] == "applied", current["reply"]
            evidence = current["reply"]["result"]["data"]
            assert evidence["reply_message_id"] == "synthetic-customer-reply"
            assert evidence["settled"] is False
            assert len(delivery_calls) == 1
            assert len(reply_probes) == 3
            assert len({(run, operation) for run, operation, _ in reply_probes}) == 1
            assert current["commitment"]["status"] == "waiting", current["commitment"]
            if delivery == "review_expired":
                now += timedelta(days=1, seconds=1)
                await executor.execute(run_id)
                await executor.execute(run_id)
                expired = executor.lifecycle.get_task(run_id)["assignment"]
                review_step = next(step for step in expired["steps"]
                                   if step["step_id"] == "commitment")
                assert review_step["waiting"]["event"] == "invoice_commitment_review_expired"
                assert len(reply_probes) == 3
                assert len(delivery_calls) == 1
                assert_owner_notice(1)
                return

            review_path = f"/api/assignments/{run_id}/invoice-commitment/reply"
            review = {
                "expected_revision": 0,
                "expected_reply_id": "synthetic-customer-reply",
                "verdict": "confirmed",
                "commitment_date": (now + timedelta(days=5)).date().isoformat(),
            }
            if delivery in ("owner_attention", "recipient_revoked", "terminal_notice_retry"):
                review.update(verdict="no_commitment", commitment_date=None)
            client = route_env["client"]
            route_env["current"]["user"] = route_env["users"]["member"]
            refused = client.put(review_path, json=review)
            assert refused.status_code in (403, 404), refused.text
            route_env["current"]["user"] = route_env["users"]["lead"]

            unrelated = client.put(review_path, json={**review, "expected_reply_id": "other-reply"})
            assert unrelated.status_code == 409, unrelated.text
            assert client.get(review_path).json()["revision"] == 0

            notice_attempts = []
            deliver_notice = NotificationService.send_workflow_notification
            if delivery == "terminal_notice_retry":
                async def unavailable_notice(self, **payload):
                    notice_attempts.append(payload)
                    return {"success": False, "error": "unavailable"}

                monkeypatch.setattr(NotificationService, "send_workflow_notification", unavailable_notice)

            confirmed = client.put(review_path, json=review)
            assert confirmed.status_code == 200, confirmed.text
            receipt = confirmed.json()
            assert receipt["revision"] == 1
            assert receipt["current"]["reply_message_id"] == "synthetic-customer-reply"
            duplicate = client.put(review_path, json=review)
            assert duplicate.status_code == 409, duplicate.text
            assert len(client.get(review_path).json()["history"]) == 1

            if delivery == "recipient_revoked":
                with factory.begin() as db:
                    db.get(User, "member-1").is_active = False
            await executor.execute(run_id)
            settled_record = executor.lifecycle.get_task(run_id)
            commitment = next(step for step in settled_record["assignment"]["steps"]
                              if step["step_id"] == "commitment")
            assert commitment["status"] == "applied", commitment
            assert commitment["result"]["data"]["commitment_date"] == review["commitment_date"]
            assert commitment["result"]["data"]["settlement_asserted"] is False
            assert len(delivery_calls) == 1
            assert len(reply_probes) == 3
            if delivery in ("owner_attention", "recipient_revoked"):
                await executor.execute(run_id)
                assert_owner_notice(int(delivery == "owner_attention"))
            settlement = next(step for step in settled_record["assignment"]["steps"]
                              if step["step_id"] == "ledger_payment")
            assert settlement["status"] == "waiting", settlement
            assert settlement["waiting"]["recorded_paid"] is False
            if delivery == "terminal_notice_retry":
                with factory.begin() as db:
                    db.get(Invoice, "recorded-invoice").status = InvoiceStatus.PAID
                now += timedelta(days=1, seconds=1)
                await executor.execute(run_id)
                assert notice_attempts
                monkeypatch.setattr(NotificationService, "send_workflow_notification", deliver_notice)
                assert executor.lifecycle.get_assignment(run_id)["status"] == "completed"
                assert executor.lifecycle.runs.get_run(run_id)["status"] == "achieved"
                assert_owner_notice(0)

                @contextmanager
                def recovery_session():
                    with factory() as db:
                        yield db

                monkeypatch.setattr("core.database.get_db_session", recovery_session)
                await recover_active_assignments_at_startup()
                assert_owner_notice(1)
                await recover_active_assignments_at_startup()
                assert_owner_notice(1)
                assert len(delivery_calls) == 1
                return
            if delivery in ("recorded_paid", "replacement_paid"):
                with factory.begin() as db:
                    paid = db.get(Invoice, "recorded-invoice")
                    paid.status = InvoiceStatus.PAID
                    if delivery == "replacement_paid":
                        paid.id = "unrelated-invoice"
                now += timedelta(days=1, seconds=1)
                await executor.execute(run_id)
                updated = executor.lifecycle.get_task(run_id)["assignment"]
                settlement = next(step for step in updated["steps"]
                                  if step["step_id"] == "ledger_payment")
                if delivery == "recorded_paid":
                    assert settlement["status"] == "applied", settlement
                    assert settlement["result"]["data"]["recorded_paid"] is True
                    assert settlement["result"]["data"]["provider_settlement_verified"] is False
                    assert updated["status"] == "completed"
                else:
                    assert settlement["status"] == "waiting", settlement
                    assert settlement["gap_ids"]
                    assert updated["status"] != "completed"
                assert len(delivery_calls) == 1
                assert len(reply_probes) == 3
        elif delivery == "accepted_only":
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
            if delivery == "replacement_paid":
                assert db.get(Invoice, "unrelated-invoice").status == InvoiceStatus.PAID
            else:
                expected_status = InvoiceStatus.PAID if delivery == "recorded_paid" else InvoiceStatus.OPEN
                assert db.get(Invoice, "recorded-invoice").status == expected_status
            assert db.query(AuditLog).filter(
                AuditLog.description == "Original assignment admission recorded"
            ).count() == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_terminal_notice_recovery_does_not_starve_later_runs(route_env, monkeypatch):
    from core.invoice_launch_attachment import recover_terminal_stock_invoice_notices
    from core.models import GoalRun

    factory = route_env["factory"]
    started = datetime(2024, 1, 1, tzinfo=timezone.utc)
    parameters = {
        "original_assignment_launch": {"operation_id": "fixture"},
        "task_lifecycle": {"assignment": {"steps": [{
            "adapter": "invoice.wait_for_reply",
            "waiting": {"event": "invoice_reply_expired"},
        }]}},
    }
    with factory.begin() as db:
        for offset, run_id in enumerate(("notice-a", "notice-b")):
            db.add(GoalRun(
                id=run_id, goal_id="fixture-goal", status="achieved",
                workspace_id="ws-1", tenant_id="tenant-1", parameters=parameters,
                updated_at=started + timedelta(seconds=offset),
            ))

    @contextmanager
    def recovery_session():
        with factory() as db:
            yield db

    monkeypatch.setattr("core.database.get_db_session", recovery_session)
    attempts = []

    async def deliver(run_id, sessions):
        attempts.append(run_id)
        return {"success": False, "error": "unavailable"}

    monkeypatch.setattr("core.invoice_launch_attachment.deliver_stock_invoice_owner_attention", deliver)
    await recover_terminal_stock_invoice_notices(limit=1)
    assert attempts == ["notice-a"]
    await recover_terminal_stock_invoice_notices(limit=1)
    assert attempts == ["notice-a", "notice-b"]
    await recover_terminal_stock_invoice_notices(limit=1)
    assert attempts == ["notice-a", "notice-b", "notice-a"]
    with factory() as db:
        assert db.query(Notification).count() == 0
        for run in db.query(GoalRun).all():
            assert run.status == "achieved"
            assert run.parameters == parameters
            assert run.material_revision == 0
