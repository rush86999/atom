"""Real-ORM replay coverage for the production form presentation entry point.

``present_form`` is the normal production route for a durable, replayable
Canvas surface: it freezes a server operation id, writes the Canvas + present
audit in one transaction, and verifies the exact row before returning success.
These tests use the ORM directly and read the result back through a fresh
session, so they prove persistence/replay rather than inspecting source text.
"""
from __future__ import annotations

from contextlib import contextmanager
import uuid

import pytest
from sqlalchemy.orm import sessionmaker


def _fresh_session(db_session):
    return sessionmaker(
        bind=db_session.get_bind(), expire_on_commit=False)()


@pytest.mark.asyncio
async def test_form_two_runs_same_session_keep_exact_operation_ids(
    db_session, monkeypatch,
):
    from core.models import CanvasAudit
    import tools.canvas_crud_tool as canvas_crud
    import tools.canvas_tool as canvas_tool

    actor = {
        "ok": True,
        "id": "user-1",
        "tenant_id": "tenant-1",
        "workspace_id": "workspace-1",
    }
    monkeypatch.setattr(
        canvas_crud, "active_canvas_actor", lambda db, user_id: dict(actor))
    monkeypatch.setattr(
        canvas_crud, "_claim_canvas_actor", lambda db, claimed: True)
    monkeypatch.setattr(
        "core.oracle.oracle_verifier_enabled", lambda: True)

    @contextmanager
    def _session_ctx():
        # The production entry point owns its corrections; using the fixture
        # session here keeps the whole replay on the test database while the
        # assertions below still read through a separate session.
        yield db_session

    monkeypatch.setattr("core.database.get_db_session", _session_ctx)

    session_id = f"session-{uuid.uuid4().hex[:8]}"
    schema = {
        "fields": [
            {"name": "email", "label": "Email", "type": "text"},
        ]
    }

    first = await canvas_tool.present_form(
        "user-1", schema, title="Quote request",
        session_id=session_id, operation_id="op-form-1")
    second = await canvas_tool.present_form(
        "user-1", schema, title="Quote request",
        session_id=session_id, operation_id="op-form-2")

    assert first["success"] is True, first
    assert second["success"] is True, second
    assert first["operation_id"] == "op-form-1"
    assert second["operation_id"] == "op-form-2"
    assert first["canvas_id"] != second["canvas_id"]
    assert first["audit_id"] != second["audit_id"]

    # Replaying an exact operation returns the same durable surface and never
    # writes a second audit row.
    replay = await canvas_tool.present_form(
        "user-1", schema, title="Quote request",
        session_id=session_id, operation_id="op-form-1")
    assert replay["success"] is True, replay
    assert replay["already_applied"] is True
    assert replay["canvas_id"] == first["canvas_id"]
    assert replay["audit_id"] == first["audit_id"]
    assert replay["operation_id"] == "op-form-1"

    with _fresh_session(db_session) as fresh:
        rows = fresh.query(CanvasAudit).filter(
            CanvasAudit.session_id == session_id
        ).all()
        assert len(rows) == 2
        assert {row.details_json["operation_id"] for row in rows} == {
            "op-form-1", "op-form-2"}
        for expected in (first, second):
            row = fresh.get(CanvasAudit, expected["audit_id"])
            assert row is not None
            assert row.canvas_id == expected["canvas_id"]
            assert row.session_id == session_id
            assert row.details_json["operation_id"] == expected["operation_id"]
