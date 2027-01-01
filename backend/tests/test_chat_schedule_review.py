"""Focused public chat-route coverage for non-executing schedule review."""
from __future__ import annotations

import uuid

import pytest

from tests.test_chat_teaching_route import route_env  # noqa: F401


@pytest.fixture(autouse=True)
def _seed_review_user(route_env, monkeypatch):
    import core.chat_session_manager as chat_session_manager
    import core.database as database
    from core.models import User

    with route_env["factory"]() as db:
        db.add(User(
            id="user-1",
            tenant_id="t-1",
            workspace_id="ws-1",
            email="review@example.test",
            first_name="Test",
            last_name="Reviewer",
            role="member",
            status="active",
            is_active=True,
        ))
        db.commit()
    monkeypatch.setattr(
        chat_session_manager, "get_db_session", database.get_db_session)


def _forbid_model(monkeypatch, cr):
    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("the model must not run on a schedule review turn")

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", forbidden_model)


def _spy_updates(monkeypatch, cr):
    updates = []
    original_update = cr.chat_orchestrator._update_session

    def spy_update(session, message, response, *args, **kwargs):
        updates.append((session, message, response, args, kwargs))
        return original_update(session, message, response, *args, **kwargs)

    monkeypatch.setattr(cr.chat_orchestrator, "_update_session", spy_update)
    return updates


def test_schedule_review_nonexecuting_persists_and_sql_readback_after_cache_clear(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    _forbid_model(monkeypatch, cr)

    async def forbidden_teach(*_args, **_kwargs):
        raise AssertionError("teach dispatch must not run on a review turn")

    monkeypatch.setattr(cr, "_teach_command_response", forbidden_teach)
    updates = _spy_updates(monkeypatch, cr)

    session_id = f"review-{uuid.uuid4().hex[:8]}"
    message = "/teach this must only be recorded for review"
    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": message,
            "user_id": "someone-else",
            "session_id": session_id,
            "context": {
                "schedule_review": True,
                "schedule_review_request": "forged-context-marker",
                "schedule_review_message_id": "forged-context-id",
            },
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True
    assert body["message"] == cr.SCHEDULE_REVIEW_ASSISTANT_TEXT
    assert body["intent"] == "schedule_review"
    assert body["session_id"] == session_id
    assert body["model"] is None
    assert body["provider"] is None
    assistant_message_id = body["metadata"].get("schedule_review_message_id")
    assert assistant_message_id
    assert assistant_message_id != "forged-context-id"
    assert body["metadata"] == {
        "schedule_review_request": message,
        "schedule_review_message_id": assistant_message_id,
    }

    assert len(updates) == 1
    update_session, update_message, update_response, update_args, _ = updates[0]
    assert update_message == message
    assert update_response["message"] == cr.SCHEDULE_REVIEW_ASSISTANT_TEXT
    assert update_response["metadata"] == {
        "schedule_review_request": message,
    }
    assert update_args and update_args[0] == {
        "primary_intent": "schedule_review", "confidence": 1.0,
    }
    assert str(update_session.get("user_id")) == str(route_env["user"].id)

    # Pin both durable rows to a known UTC instant; SQLite stores it naive.
    from datetime import datetime as _datetime, timezone as _timezone
    from core.models import ChatMessage

    known_utc = _datetime(2026, 1, 15, 17, 25, 30, tzinfo=_timezone.utc)
    with route_env["factory"]() as db:
        rows = (
            db.query(ChatMessage)
            .filter(ChatMessage.conversation_id == session_id)
            .all()
        )
        assert len(rows) == 2
        for row in rows:
            row.created_at = known_utc
        db.commit()

    # SQL readback after discarding the in-memory session cache.
    cr.chat_orchestrator.conversation_sessions.pop(session_id, None)
    history_response = route_env["client"].get(
        f"/api/chat/history/{session_id}",
        params={"user_id": "someone-else"},
    )
    assert history_response.status_code == 200, history_response.text
    messages = history_response.json()["messages"]
    assert [entry["role"] for entry in messages] == ["user", "assistant"]
    assert [entry["timestamp"] for entry in messages] == [
        "2026-01-15T17:25:30+00:00",
        "2026-01-15T17:25:30+00:00",
    ]
    assert messages[0]["message"] == message
    assert messages[1]["response"]["message"] == (
        cr.SCHEDULE_REVIEW_ASSISTANT_TEXT
    )
    assert messages[1]["id"] == assistant_message_id
    assert messages[1]["response"]["metadata"] == {
        "schedule_review_request": message,
        "schedule_review_message_id": assistant_message_id,
    }


def test_schedule_review_replays_keyed_transport_without_reexecution(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    _forbid_model(monkeypatch, cr)
    updates = _spy_updates(monkeypatch, cr)

    session_id = f"review-replay-{uuid.uuid4().hex[:8]}"
    message = "Please review this schedule without running anything."
    request_id = f"req-{uuid.uuid4().hex}"
    payload = {
        "message": message,
        "user_id": "user-1",
        "session_id": session_id,
        "request_id": request_id,
        "context": {
            "schedule_review": True,
            "schedule_review_message_id": "forged-replay-id",
        },
    }
    first = route_env["client"].post("/api/chat/message", json=payload)
    assert first.status_code == 200, first.text
    second = route_env["client"].post("/api/chat/message", json=payload)
    assert second.status_code == 200, second.text

    first_body = first.json()
    second_body = second.json()
    assistant_message_id = first_body["metadata"].get(
        "schedule_review_message_id")
    assert assistant_message_id
    assert assistant_message_id != "forged-replay-id"
    assert first_body["message"] == cr.SCHEDULE_REVIEW_ASSISTANT_TEXT
    assert second_body["message"] == first_body["message"]
    assert second_body["session_id"] == first_body["session_id"]
    assert second_body["intent"] == first_body["intent"]
    assert second_body["timestamp"] == first_body["timestamp"]
    assert second_body["metadata"] == {
        "schedule_review_request": message,
        "schedule_review_message_id": assistant_message_id,
    }
    assert len(updates) == 1

    from core.models import ChatRequestRecord

    with route_env["factory"]() as db:
        row = (
            db.query(ChatRequestRecord)
            .filter(ChatRequestRecord.request_id == request_id)
            .one()
        )
        assert row.assistant_message_id == assistant_message_id

    cr.chat_orchestrator.conversation_sessions.pop(session_id, None)
    history_response = route_env["client"].get(
        f"/api/chat/history/{session_id}",
        params={"user_id": "user-1"},
    )
    assert history_response.status_code == 200, history_response.text
    messages = history_response.json()["messages"]
    assert len(messages) == 2
    assert messages[1]["id"] == assistant_message_id
    assert messages[1]["response"]["metadata"] == {
        "schedule_review_request": message,
        "schedule_review_message_id": assistant_message_id,
    }


def test_schedule_review_identical_prompts_get_distinct_durable_message_ids(
        route_env, monkeypatch):
    import json

    from core.models import ChatMessage
    from integrations import chat_routes as cr

    _forbid_model(monkeypatch, cr)
    updates = _spy_updates(monkeypatch, cr)

    session_id = f"review-identical-{uuid.uuid4().hex[:8]}"
    message = "Please review this identical schedule."
    payload = {
        "message": message,
        "user_id": "user-1",
        "session_id": session_id,
        "context": {
            "schedule_review": True,
            "schedule_review_message_id": "forged-context-id",
        },
    }
    first = route_env["client"].post("/api/chat/message", json=payload)
    second = route_env["client"].post("/api/chat/message", json=payload)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text

    first_body = first.json()
    second_body = second.json()
    first_id = first_body["metadata"].get("schedule_review_message_id")
    second_id = second_body["metadata"].get("schedule_review_message_id")
    assert first_id and second_id
    assert first_id != second_id
    assert first_id != "forged-context-id"
    assert second_id != "forged-context-id"
    assert first_body["metadata"] == {
        "schedule_review_request": message,
        "schedule_review_message_id": first_id,
    }
    assert second_body["metadata"] == {
        "schedule_review_request": message,
        "schedule_review_message_id": second_id,
    }
    assert len(updates) == 2

    with route_env["factory"]() as db:
        rows = (
            db.query(ChatMessage)
            .filter(
                ChatMessage.conversation_id == session_id,
                ChatMessage.role == "assistant",
            )
            .all()
        )
        assert {row.id for row in rows} == {first_id, second_id}
        for row in rows:
            assert json.loads(row.metadata_json or "{}").get(
                "schedule_review_request") == message

    cr.chat_orchestrator.conversation_sessions.pop(session_id, None)
    history_response = route_env["client"].get(
        f"/api/chat/history/{session_id}",
        params={"user_id": "user-1"},
    )
    assert history_response.status_code == 200, history_response.text
    messages = history_response.json()["messages"]
    assistant_entries = [
        entry for entry in messages if entry["role"] == "assistant"
    ]
    assert len(assistant_entries) == 2
    assert {entry["id"] for entry in assistant_entries} == {
        first_id, second_id,
    }
    for entry in assistant_entries:
        assert entry["response"]["message"] == (
            cr.SCHEDULE_REVIEW_ASSISTANT_TEXT
        )
        assert entry["response"]["metadata"] == {
            "schedule_review_request": message,
            "schedule_review_message_id": entry["id"],
        }


def test_schedule_review_old_replay_without_pin_omits_message_id(
        route_env, monkeypatch):
    from core.models import ChatMessage, ChatRequestRecord
    from integrations import chat_routes as cr

    _forbid_model(monkeypatch, cr)
    updates = _spy_updates(monkeypatch, cr)

    session_id = f"review-old-replay-{uuid.uuid4().hex[:8]}"
    message = "Please review this schedule from an old pin."
    request_id = f"req-{uuid.uuid4().hex}"
    payload = {
        "message": message,
        "user_id": "user-1",
        "session_id": session_id,
        "request_id": request_id,
        "context": {
            "schedule_review": True,
            "schedule_review_message_id": "forged-context-id",
        },
    }
    first = route_env["client"].post("/api/chat/message", json=payload)
    assert first.status_code == 200, first.text
    first_id = first.json()["metadata"]["schedule_review_message_id"]

    with route_env["factory"]() as db:
        row = (
            db.query(ChatRequestRecord)
            .filter(ChatRequestRecord.request_id == request_id)
            .one()
        )
        row.assistant_message_id = None
        db.commit()

    second = route_env["client"].post("/api/chat/message", json=payload)
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["message"] == cr.SCHEDULE_REVIEW_ASSISTANT_TEXT
    assert body["metadata"] == {"schedule_review_request": message}
    assert "schedule_review_message_id" not in body["metadata"]
    assert len(updates) == 1

    with route_env["factory"]() as db:
        rows = (
            db.query(ChatMessage)
            .filter(
                ChatMessage.conversation_id == session_id,
                ChatMessage.role == "assistant",
            )
            .all()
        )
        assert [row.id for row in rows] == [first_id]


def test_sql_history_timestamp_explicit_utc_naive_aware_and_none():
    from datetime import datetime, timedelta, timezone

    from integrations import chat_routes as cr

    assert cr._sql_history_timestamp(
        datetime(2026, 1, 15, 17, 25, 30)
    ) == "2026-01-15T17:25:30+00:00"
    aware = datetime(
        2026, 1, 15, 12, 25, 30, tzinfo=timezone(timedelta(hours=-5))
    )
    assert cr._sql_history_timestamp(aware) == (
        "2026-01-15T12:25:30-05:00"
    )
    assert cr._sql_history_timestamp(aware) == aware.isoformat()
    assert cr._sql_history_timestamp(None) is None


def test_strip_untrusted_schedule_review_marker_strips_identity():
    from integrations import chat_routes as cr

    response = {
        "data": {
            "schedule_review_request": "model-marker",
            "schedule_review_message_id": "model-id",
            "keep": "data",
        },
        "metadata": {
            "schedule_review_request": "client-marker",
            "schedule_review_message_id": "client-id",
            "keep": "metadata",
        },
    }
    cleaned = cr._strip_untrusted_schedule_review_marker(response)
    assert cleaned["data"] == {"keep": "data"}
    assert cleaned["metadata"] == {"keep": "metadata"}


def test_schedule_review_rejects_media_without_model_or_write(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    _forbid_model(monkeypatch, cr)
    updates = _spy_updates(monkeypatch, cr)

    payloads = [
        {
            "message": "review this image",
            "user_id": "user-1",
            "session_id": f"review-media-{uuid.uuid4().hex[:8]}",
            "context": {"schedule_review": True},
            "images": ["data:image/png;base64,AAAA"],
        },
        {
            "message": "review this attachment",
            "user_id": "user-1",
            "session_id": f"review-media-{uuid.uuid4().hex[:8]}",
            "context": {"schedule_review": True},
            "attachments": [{"name": "schedule.pdf"}],
        },
        {
            "message": "review this context attachment",
            "user_id": "user-1",
            "session_id": f"review-media-{uuid.uuid4().hex[:8]}",
            "context": {
                "schedule_review": True,
                "attachments": [{"name": "notes.txt"}],
            },
        },
    ]
    for payload in payloads:
        response = route_env["client"].post(
            "/api/chat/message", json=payload)
        assert response.status_code == 400, response.text
        detail = response.json()["detail"].lower()
        assert "media" in detail or "attachment" in detail
    assert updates == []


def test_schedule_review_requires_strict_bool_and_strips_model_marker(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    model_calls = []

    async def fake_process(*, user_id, message, session_id=None,
                           context=None, **_kwargs):
        model_calls.append(message)
        return {
            "success": True,
            "message": "ordinary model reply",
            "session_id": session_id or f"fallback-{uuid.uuid4()}",
            "intent": "general",
            "confidence": 0.8,
            "data": {
                "schedule_review_request": "model-invented-marker",
                "schedule_review_message_id": "model-invented-id",
            },
            "metadata": {
                "schedule_review_request": "model-invented-marker",
                "schedule_review_message_id": "model-invented-id",
            },
            "suggested_actions": [],
            "requires_confirmation": False,
            "next_steps": [],
            "timestamp": "2026-01-01T00:00:00+00:00",
        }

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", fake_process)
    monkeypatch.setattr(cr, "_finalize_chat_response", lambda db, r: r)
    monkeypatch.setattr(
        cr, "_persist_finalized_outcome", lambda db, r, session_id: r)

    for flag_value in ("true", 1, False):
        response = route_env["client"].post(
            "/api/chat/message",
            json={
                "message": f"ordinary turn {flag_value!r}",
                "user_id": "user-1",
                "session_id": f"review-nonbool-{uuid.uuid4().hex[:8]}",
                "context": {
                    "schedule_review": flag_value,
                    "schedule_review_request": "forged-context-marker",
                    "schedule_review_message_id": "forged-context-id",
                },
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["message"] == "ordinary model reply"
        assert "schedule_review_request" not in (body.get("metadata") or {})
        assert "schedule_review_message_id" not in (
            body.get("metadata") or {})
    assert len(model_calls) == 3


def test_schedule_review_refuses_foreign_session(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    _forbid_model(monkeypatch, cr)
    updates = _spy_updates(monkeypatch, cr)

    session_id = f"review-foreign-{uuid.uuid4().hex[:8]}"
    foreign = {
        "id": session_id,
        "user_id": "another-user",
        "history": [{"message": "foreign turn"}],
    }
    cr.chat_orchestrator.conversation_sessions[session_id] = foreign
    try:
        response = route_env["client"].post(
            "/api/chat/message",
            json={
                "message": "review foreign schedule",
                "user_id": "user-1",
                "session_id": session_id,
                "context": {"schedule_review": True},
            },
        )
    finally:
        cr.chat_orchestrator.conversation_sessions.pop(session_id, None)

    assert response.status_code == 403, response.text
    assert foreign["user_id"] == "another-user"
    assert foreign["history"] == [{"message": "foreign turn"}]
    assert updates == []


def test_schedule_review_fails_honestly_when_durable_write_unavailable(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    _forbid_model(monkeypatch, cr)
    monkeypatch.setattr(
        cr.chat_orchestrator, "_update_session",
        lambda *args, **kwargs: None,
    )

    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": "record this review only if durable",
            "user_id": "user-1",
            "session_id": f"review-fail-{uuid.uuid4().hex[:8]}",
            "context": {"schedule_review": True},
        },
    )
    assert response.status_code == 503, response.text
    detail = response.json()["detail"].lower()
    assert "durably" in detail or "unavailable" in detail


def test_cold_cache_rehydrate_does_not_duplicate_persisted_session(
        route_env, monkeypatch):
    from core.models import ChatSession
    from integrations import chat_routes as cr

    _forbid_model(monkeypatch, cr)
    session_id = f"review-cold-{uuid.uuid4().hex[:8]}"
    payload = {
        "message": "first persisted schedule review",
        "user_id": "user-1",
        "session_id": session_id,
        "context": {"schedule_review": True},
    }
    first = route_env["client"].post("/api/chat/message", json=payload)
    assert first.status_code == 200, first.text

    manager = cr.chat_orchestrator.session_manager
    assert manager is not None
    create_calls = []
    original_create = manager.create_session

    def spy_create(*args, **kwargs):
        create_calls.append(kwargs.get("session_id"))
        return original_create(*args, **kwargs)

    monkeypatch.setattr(manager, "create_session", spy_create)

    cr.chat_orchestrator.conversation_sessions.pop(session_id, None)
    second_message = "second persisted schedule review"
    second = route_env["client"].post(
        "/api/chat/message",
        json={**payload, "message": second_message},
    )
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["message"] == cr.SCHEDULE_REVIEW_ASSISTANT_TEXT
    assistant_message_id = body["metadata"].get("schedule_review_message_id")
    assert assistant_message_id
    assert body["metadata"] == {
        "schedule_review_request": second_message,
        "schedule_review_message_id": assistant_message_id,
    }
    assert create_calls == []

    with route_env["factory"]() as db:
        rows = (
            db.query(ChatSession)
            .filter(ChatSession.id == session_id)
            .all()
        )
        assert len(rows) == 1


def test_schedule_review_503_replays_failure_without_reexecution_and_new_key_recovers(
        route_env, monkeypatch):
    import json

    from core.models import ChatRequestRecord
    from integrations import chat_routes as cr

    _forbid_model(monkeypatch, cr)
    updates = _spy_updates(monkeypatch, cr)
    original_record = cr.chat_orchestrator.record_schedule_review_turn
    attempts = []

    def flaky_record(session, message):
        attempts.append(message)
        if len(attempts) == 1:
            raise RuntimeError("SENSITIVE_DATABASE_EXCEPTION_TEXT_DO_NOT_STORE")
        return original_record(session, message)

    monkeypatch.setattr(
        cr.chat_orchestrator, "record_schedule_review_turn", flaky_record)

    session_id = f"review-503-{uuid.uuid4().hex[:8]}"
    request_id = f"req-{uuid.uuid4().hex}"
    payload = {
        "message": "Please review this schedule without executing it.",
        "user_id": "user-1",
        "session_id": session_id,
        "request_id": request_id,
        "context": {"schedule_review": True},
    }

    first = route_env["client"].post("/api/chat/message", json=payload)
    assert first.status_code == 503, first.text
    first_detail = first.json()["detail"]
    assert "durably" in first_detail.lower() or "unavailable" in first_detail.lower()

    second = route_env["client"].post("/api/chat/message", json=payload)
    assert second.status_code == 503, second.text
    assert second.json()["detail"] == first_detail
    assert len(attempts) == 1
    assert updates == []

    with route_env["factory"]() as db:
        row = (
            db.query(ChatRequestRecord)
            .filter(ChatRequestRecord.request_id == request_id)
            .one()
        )
        assert row.state == "completed"
        assert "SENSITIVE_DATABASE_EXCEPTION_TEXT_DO_NOT_STORE" not in (
            row.finalized_response or "")
        stored = json.loads(row.finalized_response)
        assert stored["success"] is False
        assert stored["outcome"] == "failed"
        assert stored["failure_reason"] == "503"
        assert stored["message"] == first_detail

    recovered = route_env["client"].post(
        "/api/chat/message",
        json={**payload, "request_id": f"req-{uuid.uuid4().hex}"},
    )
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["message"] == cr.SCHEDULE_REVIEW_ASSISTANT_TEXT
    assert len(attempts) == 2
    assert len(updates) == 1


def test_schedule_review_keyed_media_rejection_replays_400_without_execution(
        route_env, monkeypatch):
    import json

    from core.models import ChatRequestRecord
    from integrations import chat_routes as cr

    _forbid_model(monkeypatch, cr)
    updates = _spy_updates(monkeypatch, cr)
    request_id = f"req-{uuid.uuid4().hex}"
    payload = {
        "message": "review this image without running anything",
        "user_id": "user-1",
        "session_id": f"review-media-{uuid.uuid4().hex[:8]}",
        "request_id": request_id,
        "context": {"schedule_review": True},
        "images": ["data:image/png;base64,AAAA"],
    }

    first = route_env["client"].post("/api/chat/message", json=payload)
    assert first.status_code == 400, first.text
    first_detail = first.json()["detail"]
    assert "media" in first_detail.lower()

    second = route_env["client"].post("/api/chat/message", json=payload)
    assert second.status_code == 400, second.text
    assert second.json()["detail"] == first_detail
    assert updates == []

    with route_env["factory"]() as db:
        row = (
            db.query(ChatRequestRecord)
            .filter(ChatRequestRecord.request_id == request_id)
            .one()
        )
        assert row.state == "completed"
        stored = json.loads(row.finalized_response)
        assert stored["success"] is False
        assert stored["failure_reason"] == "400"
        assert "data:image" not in (row.finalized_response or "")


def test_schedule_review_keyed_ownership_failure_replays_403_without_reexecution(
        route_env, monkeypatch):
    import json

    from core.models import ChatRequestRecord
    from integrations import chat_routes as cr

    _forbid_model(monkeypatch, cr)
    updates = _spy_updates(monkeypatch, cr)
    session_id = f"review-foreign-keyed-{uuid.uuid4().hex[:8]}"
    foreign = {
        "id": session_id,
        "user_id": "another-user",
        "history": [{"message": "foreign turn"}],
    }
    cr.chat_orchestrator.conversation_sessions[session_id] = foreign
    request_id = f"req-{uuid.uuid4().hex}"
    payload = {
        "message": "review foreign schedule",
        "user_id": "user-1",
        "session_id": session_id,
        "request_id": request_id,
        "context": {"schedule_review": True},
    }
    try:
        first = route_env["client"].post("/api/chat/message", json=payload)
        assert first.status_code == 403, first.text
        first_detail = first.json()["detail"]
        second = route_env["client"].post("/api/chat/message", json=payload)
        assert second.status_code == 403, second.text
        assert second.json()["detail"] == first_detail
    finally:
        cr.chat_orchestrator.conversation_sessions.pop(session_id, None)

    assert foreign["user_id"] == "another-user"
    assert foreign["history"] == [{"message": "foreign turn"}]
    assert updates == []

    with route_env["factory"]() as db:
        row = (
            db.query(ChatRequestRecord)
            .filter(ChatRequestRecord.request_id == request_id)
            .one()
        )
        assert row.state == "completed"
        stored = json.loads(row.finalized_response)
        assert stored["success"] is False
        assert stored["failure_reason"] == "403"
        assert stored["message"] == "Access denied"


def _create_review_session(route_env, monkeypatch, session_id, message):
    from integrations import chat_routes as cr

    _forbid_model(monkeypatch, cr)
    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": message,
            "user_id": "user-1",
            "session_id": session_id,
            "context": {"schedule_review": True},
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_sessions_list_enriches_count_and_display_title_after_cache_clear(
        route_env, monkeypatch):
    from core.models import ChatMessage, ChatSession
    from integrations import chat_routes as cr

    session_id = f"list-count-title-{uuid.uuid4().hex[:8]}"
    message = (
        "  Please   review\n this schedule   for the team and summarize "
        "every conflict it contains today  "
    )
    _create_review_session(route_env, monkeypatch, session_id, message)
    with route_env["factory"]() as db:
        session_row = (
            db.query(ChatSession)
            .filter(ChatSession.id == session_id)
            .one()
        )
        session_row.title = None
        session_row.message_count = 0
        db.commit()
        assert (
            db.query(ChatMessage)
            .filter(ChatMessage.conversation_id == session_id)
            .count()
        ) == 2

    cr.chat_orchestrator.conversation_sessions.pop(session_id, None)
    response = route_env["client"].get("/api/chat/sessions")
    assert response.status_code == 200, response.text
    body = response.json()
    entry = body["sessions"][session_id]
    expected_title = " ".join(message.split())[:60].rstrip()
    assert entry["message_count"] == 2
    assert entry["display_title"] == expected_title
    assert len(entry["display_title"]) <= 60
    assert "summarize" in message

    with route_env["factory"]() as db:
        stored = (
            db.query(ChatSession)
            .filter(ChatSession.id == session_id)
            .one()
        )
        assert stored.title is None
        assert stored.message_count == 0


def test_sessions_list_preserves_custom_and_legacy_titles(
        route_env, monkeypatch):
    from core.models import ChatSession
    from integrations import chat_routes as cr

    custom_id = f"list-custom-{uuid.uuid4().hex[:8]}"
    _create_review_session(
        route_env, monkeypatch, custom_id, "custom title source question")
    with route_env["factory"]() as db:
        row = db.query(ChatSession).filter(ChatSession.id == custom_id).one()
        row.title = "My Custom Title"
        row.message_count = 0
        db.commit()

    cr.chat_orchestrator.conversation_sessions.pop(custom_id, None)
    legacy_id = f"list-legacy-{uuid.uuid4().hex[:8]}"
    legacy_message = "legacy cached title source question"
    _create_review_session(
        route_env, monkeypatch, legacy_id, legacy_message)
    with route_env["factory"]() as db:
        row = db.query(ChatSession).filter(ChatSession.id == legacy_id).one()
        row.title = None
        row.message_count = 0
        db.commit()
    legacy_cache = cr.chat_orchestrator.conversation_sessions[legacy_id]
    legacy_cache["title"] = "Legacy File Title"

    response = route_env["client"].get("/api/chat/sessions")
    assert response.status_code == 200, response.text
    sessions = response.json()["sessions"]
    assert sessions[custom_id]["title"] == "My Custom Title"
    assert sessions[custom_id]["display_title"] == "My Custom Title"
    assert sessions[custom_id]["message_count"] == 2
    assert sessions[legacy_id]["title"] is None
    assert sessions[legacy_id]["display_title"] == legacy_message
    assert sessions[legacy_id]["message_count"] == 2
    assert legacy_cache["title"] == "Legacy File Title"
    assert legacy_cache is not sessions[legacy_id]
    with route_env["factory"]() as db:
        custom_row = (
            db.query(ChatSession)
            .filter(ChatSession.id == custom_id)
            .one()
        )
        legacy_row = (
            db.query(ChatSession)
            .filter(ChatSession.id == legacy_id)
            .one()
        )
        assert custom_row.title == "My Custom Title"
        assert custom_row.message_count == 0
        assert legacy_row.title is None
        assert legacy_row.message_count == 0


def test_sessions_list_enrichment_preserves_pure_legacy_title(route_env):
    from integrations import chat_routes as cr

    legacy_id = f"list-pure-legacy-{uuid.uuid4().hex[:8]}"
    legacy = {
        "id": legacy_id,
        "title": "Legacy File Title",
        "history": [{"message": "legacy turn"}],
    }
    result = cr._enrich_session_list_for_read(
        {legacy_id: legacy}, route_env["user"])
    assert result[legacy_id] is legacy
    assert result[legacy_id]["title"] == "Legacy File Title"
    assert result[legacy_id]["history"] == [{"message": "legacy turn"}]


def test_session_details_title_flags_prefer_durable_title(
        route_env, monkeypatch):
    from core.models import ChatSession
    from integrations import chat_routes as cr

    session_id = f"details-title-{uuid.uuid4().hex[:8]}"
    _create_review_session(
        route_env, monkeypatch, session_id,
        "first prompt should not replace explicit title")

    with route_env["factory"]() as db:
        row = db.query(ChatSession).filter(ChatSession.id == session_id).one()
        row.title = "Explicit Durable Title"
        db.commit()
    response = route_env["client"].get(f"/api/chat/sessions/{session_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "Explicit Durable Title"
    assert body["title_is_default"] is False

    with route_env["factory"]() as db:
        row = db.query(ChatSession).filter(ChatSession.id == session_id).one()
        row.title = "New Chat"
        db.commit()
    response = route_env["client"].get(f"/api/chat/sessions/{session_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "New Chat"
    assert body["title_is_default"] is False

    cache = cr.chat_orchestrator.conversation_sessions[session_id]
    cache["title"] = "Stale Cached Legacy Title"
    with route_env["factory"]() as db:
        row = db.query(ChatSession).filter(ChatSession.id == session_id).one()
        row.title = None
        db.commit()
    response = route_env["client"].get(f"/api/chat/sessions/{session_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "New Chat"
    assert body["title_is_default"] is True
    assert cache["title"] == "Stale Cached Legacy Title"

    with route_env["factory"]() as db:
        row = db.query(ChatSession).filter(ChatSession.id == session_id).one()
        row.title = "   "
        db.commit()
    response = route_env["client"].get(f"/api/chat/sessions/{session_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "New Chat"
    assert body["title_is_default"] is True


def test_session_details_uses_real_legacy_title_without_durable_row(
        route_env):
    from integrations import chat_routes as cr

    legacy_id = f"details-pure-legacy-{uuid.uuid4().hex[:8]}"
    legacy = {
        "id": legacy_id,
        "user_id": str(route_env["user"].id),
        "title": "Legacy File Title",
        "history": [{"message": "legacy turn"}],
    }
    cr.chat_orchestrator.conversation_sessions[legacy_id] = legacy
    try:
        response = route_env["client"].get(f"/api/chat/sessions/{legacy_id}")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["title"] == "Legacy File Title"
        assert body["title_is_default"] is False

        legacy["title"] = "   "
        response = route_env["client"].get(f"/api/chat/sessions/{legacy_id}")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["title"] == "New Chat"
        assert body["title_is_default"] is True
    finally:
        cr.chat_orchestrator.conversation_sessions.pop(legacy_id, None)


def test_sessions_list_excludes_foreign_and_wrong_tenant_sessions(
        route_env, monkeypatch):
    from core.models import ChatMessage, ChatSession
    from integrations import chat_routes as cr

    visible_id = f"list-visible-{uuid.uuid4().hex[:8]}"
    _create_review_session(
        route_env, monkeypatch, visible_id, "visible owner question")
    foreign_id = f"list-foreign-{uuid.uuid4().hex[:8]}"
    _create_review_session(
        route_env, monkeypatch, foreign_id, "foreign secret question")
    with route_env["factory"]() as db:
        foreign_row = (
            db.query(ChatSession)
            .filter(ChatSession.id == foreign_id)
            .one()
        )
        foreign_row.user_id = "foreign-user"
        db.commit()

    cr.chat_orchestrator.conversation_sessions.pop(visible_id, None)
    cr.chat_orchestrator.conversation_sessions.pop(foreign_id, None)
    response = route_env["client"].get("/api/chat/sessions")
    assert response.status_code == 200, response.text
    sessions = response.json()["sessions"]
    assert visible_id in sessions
    assert foreign_id not in sessions
    assert sessions[visible_id]["message_count"] == 2
    assert sessions[visible_id]["display_title"] == "visible owner question"

    # Tenant scope lives on ChatMessage; messages from another tenant must not
    # contribute to the count or the derived title.
    with route_env["factory"]() as db:
        message_rows = (
            db.query(ChatMessage)
            .filter(ChatMessage.conversation_id == visible_id)
            .all()
        )
        assert len(message_rows) == 2
        assistant_row = next(
            row for row in message_rows if row.role == "assistant"
        )
        assistant_row.tenant_id = "t-other"
        db.commit()
    untouched = {"id": visible_id, "title": None, "history": []}
    result = cr._enrich_session_list_for_read(
        {visible_id: untouched}, route_env["user"])
    assert result[visible_id] is not untouched
    assert result[visible_id]["message_count"] == 1
    assert result[visible_id]["display_title"] == "visible owner question"

    with route_env["factory"]() as db:
        remaining_rows = (
            db.query(ChatMessage)
            .filter(
                ChatMessage.conversation_id == visible_id,
                ChatMessage.role == "user",
            )
            .all()
        )
        for message_row in remaining_rows:
            message_row.tenant_id = "t-other"
        db.commit()
    result = cr._enrich_session_list_for_read(
        {visible_id: untouched}, route_env["user"])
    assert result[visible_id]["message_count"] == 0
    assert result[visible_id]["display_title"] is None
    assert result[visible_id]["title"] is None


def test_sessions_list_duplicate_messages_count_and_single_entry(
        route_env, monkeypatch):
    from core.models import ChatMessage, ChatSession
    from integrations import chat_routes as cr

    session_id = f"list-duplicate-{uuid.uuid4().hex[:8]}"
    message = "duplicate question should count every persisted row"
    _create_review_session(route_env, monkeypatch, session_id, message)
    _create_review_session(route_env, monkeypatch, session_id, message)
    with route_env["factory"]() as db:
        row = db.query(ChatSession).filter(ChatSession.id == session_id).one()
        row.title = None
        row.message_count = 0
        db.commit()
        assert (
            db.query(ChatMessage)
            .filter(ChatMessage.conversation_id == session_id)
            .count()
        ) == 4

    cr.chat_orchestrator.conversation_sessions.pop(session_id, None)
    response = route_env["client"].get("/api/chat/sessions")
    assert response.status_code == 200, response.text
    sessions = response.json()["sessions"]
    assert [key for key in sessions if key == session_id] == [session_id]
    assert sessions[session_id]["message_count"] == 4
    assert sessions[session_id]["display_title"] == message
