"""Disposable PostgreSQL check for the terminal invoice notice retry order."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from core.invoice_launch_attachment import recover_terminal_stock_invoice_notices
from core.models import GoalRun


@pytest.mark.asyncio
async def test_invoice_notice_rotation_on_postgres(monkeypatch):
    url = os.environ.get("ATOM_INVOICE_NOTICE_POSTGRES_URL")
    if not url:
        pytest.skip("requires disposable PostgreSQL")
    engine = create_engine(url)
    try:
        await _verify_rotation(engine, monkeypatch)
    finally:
        engine.dispose()


async def _verify_rotation(engine, monkeypatch):
    assert engine.dialect.name == "postgresql"
    GoalRun.__table__.create(engine)
    with engine.begin() as db:
        db.execute(text("CREATE TABLE notifications (id varchar PRIMARY KEY)"))
    sessions = sessionmaker(bind=engine)
    started = datetime(2024, 1, 1, tzinfo=timezone.utc)
    parameters = {
        "original_assignment_launch": {"operation_id": "fixture"},
        "task_lifecycle": {"assignment": {"steps": [{
            "adapter": "invoice.wait_for_reply",
            "waiting": {"event": "invoice_reply_expired"},
        }]}},
    }
    with sessions.begin() as db:
        for offset, run_id in enumerate(("notice-a", "notice-b")):
            db.add(GoalRun(
                id=run_id, goal_id="fixture-goal", status="achieved",
                workspace_id="ws-1", tenant_id="tenant-1",
                parameters=parameters, updated_at=started + timedelta(seconds=offset),
            ))

    @contextmanager
    def recovery_session():
        with sessions() as db:
            yield db

    attempts = []

    async def deliver(run_id, session_factory):
        attempts.append(run_id)
        return {"success": False, "error": "fixture"}

    monkeypatch.setattr("core.database.get_db_session", recovery_session)
    monkeypatch.setattr(
        "core.invoice_launch_attachment.deliver_stock_invoice_owner_attention", deliver,
    )
    for _ in range(3):
        await recover_terminal_stock_invoice_notices(limit=1)

    assert attempts == ["notice-a", "notice-b", "notice-a"]
    with sessions() as db:
        assert len(db.query(GoalRun).all()) == 2
        for run in db.query(GoalRun):
            assert run.status == "achieved"
            assert run.parameters == parameters
            assert run.material_revision == 0
        assert db.execute(text("SELECT count(*) FROM notifications")).scalar_one() == 0
