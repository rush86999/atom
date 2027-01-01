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

    # SQL readback after discarding the in-memory session cache.
    cr.chat_orchestrator.conversation_sessions.pop(session_id, None)
    history_response = route_env["client"].get(
        f"/api/chat/history/{session_id}",
        params={"user_id": "someone-else"},
    )
    assert history_response.status_code == 200, history_response.text
    messages = history_response.json()["messages"]
    assert [entry["role"] for entry in messages] == ["user", "assistant"]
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
