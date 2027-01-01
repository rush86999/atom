"""Public chat-route regression coverage for approved-training recall."""
from __future__ import annotations

import uuid

import core.chat_training_recall as recall_service
from tests.test_chat_teaching_route import route_env  # noqa: F401


def _install_recall(monkeypatch, fn):
    monkeypatch.setattr(recall_service, "recall_training", fn)


def _fallback_process(recorded):
    async def fake_process(*, user_id, message, session_id=None,
                           context=None, **_kwargs):
        recorded.append({
            "user_id": user_id,
            "message": message,
            "session_id": session_id,
            "context": context,
        })
        resolved_session_id = session_id or f"fallback-{uuid.uuid4()}"
        return {
            "success": True,
            "message": "ordinary model reply",
            "session_id": resolved_session_id,
            "intent": "general",
            "confidence": 0.8,
            "data": {},
            "suggested_actions": [],
            "requires_confirmation": False,
            "next_steps": [],
            "timestamp": "2026-01-01T00:00:00+00:00",
        }

    return fake_process


def _approved_recall(message, *, lesson_id="lesson-42", revision=3,
                     agent_id="agent-1"):
    return {
        "message": message,
        "metadata": {
            "status": "approved",
            "lesson_id": lesson_id,
            "agent_id": agent_id,
            "revision": revision,
        },
    }


def _patch_fallback(monkeypatch, cr, model_calls):
    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message",
        _fallback_process(model_calls))
    monkeypatch.setattr(cr, "_finalize_chat_response", lambda db, r: r)
    monkeypatch.setattr(
        cr, "_persist_finalized_outcome", lambda db, r, session_id: r)


def test_public_chat_recall_match_is_deterministic_and_persists_session(
        route_env, monkeypatch):
    import core.chat_teaching as chat_teaching
    from integrations import chat_routes as cr

    recall_result = _approved_recall(
        "Approved training reference R-42 says to reconcile first.")
    calls = []

    def fake_recall(db, *, user, agent_id, message):
        calls.append({
            "user": user,
            "agent_id": agent_id,
            "message": message,
        })
        return recall_result

    _install_recall(monkeypatch, fake_recall)

    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("the reply model must not run on a recall match")

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", forbidden_model)

    updates = []
    original_update = cr.chat_orchestrator._update_session

    def spy_update(session, message, response, *args, **kwargs):
        update_meta = args[0] if args else kwargs
        updates.append((session, message, response, update_meta))
        return original_update(
            session, message, response, *args, **kwargs)

    monkeypatch.setattr(cr.chat_orchestrator, "_update_session", spy_update)

    bindings = []
    original_bind = cr._bind_canvas_chat_session

    def spy_bind(**kwargs):
        bindings.append(kwargs)
        return original_bind(**kwargs)

    monkeypatch.setattr(cr, "_bind_canvas_chat_session", spy_bind)

    suggestion_calls = []
    monkeypatch.setattr(
        chat_teaching, "suggest_lesson",
        lambda *args, **kwargs: suggestion_calls.append((args, kwargs)) or {},
        raising=False)

    session_id = f"recall-{uuid.uuid4().hex[:8]}"
    message = "Always reconcile first. What does approved training say?"
    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": message,
            "user_id": "someone-else",
            "session_id": session_id,
            "agent_id": "agent-1",
            "context": {"canvas_id": "canvas-1", "workspace_id": "spoofed"},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["message"] == recall_result["message"]
    assert body["intent"] == "training_recall"
    assert body["session_id"] == session_id
    assert body["metadata"]["training_recall"] == recall_result
    assert body["model"] is None
    assert body["provider"] is None

    assert len(calls) == 1
    assert calls[0]["user"] is route_env["user"]
    assert calls[0]["agent_id"] == "agent-1"
    assert calls[0]["message"] == message
    assert suggestion_calls == []

    session = cr.chat_orchestrator.conversation_sessions.get(session_id)
    assert session is not None
    assert str(session.get("user_id")) == "user-1"
    assert recall_result["message"] in str(session)
    assert len(updates) == 1
    update_session, update_message, update_response, update_meta = updates[0]
    assert update_session is session
    assert update_message == message
    assert update_response["data"]["training_recall"] == recall_result
    assert update_meta == {"primary_intent": "training_recall", "confidence": 1.0}
    assert len(bindings) == 1
    assert bindings[0]["user_id"] == "user-1"
    assert bindings[0]["agent_id"] == "agent-1"
    assert bindings[0]["session_id"] == session_id
    assert bindings[0]["canvas_id"] == "canvas-1"


def test_public_chat_recall_match_replays_keyed_transport(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    recall_result = _approved_recall(
        "Approved training reference R-7: check the totals.",
        lesson_id="lesson-7", revision=1)
    calls = []

    def fake_recall(db, *, user, agent_id, message):
        calls.append(message)
        return recall_result

    _install_recall(monkeypatch, fake_recall)

    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("the reply model must not run on a recall match")

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", forbidden_model)

    update_count = []
    original_update = cr.chat_orchestrator._update_session

    def spy_update(session, message, response, *args, **kwargs):
        update_count.append(message)
        return original_update(session, message, response, *args, **kwargs)

    monkeypatch.setattr(cr.chat_orchestrator, "_update_session", spy_update)

    session_id = f"recall-replay-{uuid.uuid4().hex[:8]}"
    payload = {
        "message": "Check the totals per approved training.",
        "user_id": "user-1",
        "session_id": session_id,
        "agent_id": "agent-1",
        "request_id": f"req-{uuid.uuid4().hex}",
    }
    first = route_env["client"].post("/api/chat/message", json=payload)
    assert first.status_code == 200, first.text
    second = route_env["client"].post("/api/chat/message", json=payload)
    assert second.status_code == 200, second.text

    first_body = first.json()
    second_body = second.json()
    assert first_body["message"] == recall_result["message"]
    assert second_body["message"] == first_body["message"]
    assert second_body["session_id"] == first_body["session_id"]
    assert second_body["intent"] == first_body["intent"]
    assert second_body["timestamp"] == first_body["timestamp"]
    assert second_body.get("metadata") is None
    assert len(calls) == 1
    assert len(update_count) == 1


def test_public_chat_recall_nonmatch_falls_back_to_normal_chat(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    recall_calls = []
    model_calls = []

    def fake_recall(db, *, user, agent_id, message):
        recall_calls.append((user, agent_id, message))
        return None

    _install_recall(monkeypatch, fake_recall)
    _patch_fallback(monkeypatch, cr, model_calls)

    session_id = f"recall-fallback-{uuid.uuid4().hex[:8]}"
    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": "hello there, unrelated to training",
            "user_id": "user-1",
            "session_id": session_id,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["message"] == "ordinary model reply"
    assert len(recall_calls) == 1
    assert recall_calls[0] == (
        route_env["user"], None, "hello there, unrelated to training")
    assert len(model_calls) == 1
    assert model_calls[0]["message"] == "hello there, unrelated to training"
    assert model_calls[0]["user_id"] == "user-1"


def test_public_chat_recall_failure_is_unavailable_only_when_recognized(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    recall_calls = []
    model_calls = []
    recognized = "recognized approved-training question"

    def fake_recall(db, *, user, agent_id, message):
        recall_calls.append(message)
        raise RuntimeError("lookup backend unavailable")

    _install_recall(monkeypatch, fake_recall)
    monkeypatch.setattr(
        recall_service, "is_training_recall_request",
        lambda text: text == recognized)
    _patch_fallback(monkeypatch, cr, model_calls)

    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": recognized,
            "user_id": "user-1",
            "session_id": f"recall-fail-{uuid.uuid4().hex[:8]}",
            "agent_id": "agent-1",
            "request_id": f"req-{uuid.uuid4().hex}",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "unavailable" in body["message"].lower()
    assert body["intent"] == "training_recall"
    recall_meta = body["metadata"]["training_recall"]["metadata"]
    assert recall_meta["status"] == "unavailable"
    assert model_calls == []

    unrelated = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": "unrelated ordinary turn",
            "user_id": "user-1",
            "session_id": f"recall-ok-{uuid.uuid4().hex[:8]}",
        },
    )
    assert unrelated.status_code == 200, unrelated.text
    assert unrelated.json()["message"] == "ordinary model reply"
    assert len(model_calls) == 1
    assert len(recall_calls) == 2


def test_public_chat_recall_skips_media_and_attachment_turns(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    recall_calls = []
    model_calls = []
    _install_recall(
        monkeypatch,
        lambda *args, **kwargs: recall_calls.append(kwargs) or
        _approved_recall("should not intercept"))
    _patch_fallback(monkeypatch, cr, model_calls)

    payloads = [
        {
            "message": "describe this image",
            "user_id": "user-1",
            "session_id": f"recall-image-{uuid.uuid4().hex[:8]}",
            "images": ["data:image/png;base64,AAAA"],
        },
        {
            "message": "read this attachment",
            "user_id": "user-1",
            "session_id": f"recall-file-{uuid.uuid4().hex[:8]}",
            "attachments": [{"name": "spec.pdf"}],
        },
        {
            "message": "read this context attachment",
            "user_id": "user-1",
            "session_id": f"recall-ctx-file-{uuid.uuid4().hex[:8]}",
            "context": {"attachments": [{"name": "notes.txt"}]},
        },
    ]
    for payload in payloads:
        response = route_env["client"].post(
            "/api/chat/message", json=payload)
        assert response.status_code == 200, response.text
        assert response.json()["message"] == "ordinary model reply"

    assert recall_calls == []
    assert [call["message"] for call in model_calls] == [
        payload["message"] for payload in payloads]


def test_public_chat_recall_does_not_write_foreign_session(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    recall_result = _approved_recall(
        "Approved training answer that must not be persisted.",
        lesson_id="lesson-9", revision=2)
    _install_recall(monkeypatch, lambda *args, **kwargs: recall_result)

    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("the reply model must not run")

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", forbidden_model)

    session_id = f"recall-foreign-{uuid.uuid4().hex[:8]}"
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
                "message": "recognized approved-training question",
                "user_id": "user-1",
                "session_id": session_id,
                "agent_id": "agent-1",
            },
        )
    finally:
        cr.chat_orchestrator.conversation_sessions.pop(session_id, None)

    assert response.status_code == 403, response.text
    assert foreign["user_id"] == "another-user"
    assert foreign["history"] == [{"message": "foreign turn"}]


def test_public_chat_top_level_attachments_normalized_for_model(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    model_calls = []
    _install_recall(monkeypatch, lambda *args, **kwargs: None)
    _patch_fallback(monkeypatch, cr, model_calls)

    context_attachments = [{"name": "notes.txt"}]
    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": "read context attachment",
            "user_id": "user-1",
            "session_id": f"attach-ctx-{uuid.uuid4().hex[:8]}",
            "context": {
                "canvas_id": "canvas-1",
                "attachments": context_attachments,
            },
        },
    )
    assert response.status_code == 200, response.text
    assert model_calls[0]["context"]["canvas_id"] == "canvas-1"
    assert model_calls[0]["context"]["attachments"] == context_attachments

    attachments = [{"name": "spec.pdf"}]
    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": "read top-level attachment",
            "user_id": "user-1",
            "session_id": f"attach-top-{uuid.uuid4().hex[:8]}",
            "attachments": attachments,
            "context": {"canvas_id": "canvas-2"},
        },
    )
    assert response.status_code == 200, response.text
    assert model_calls[1]["context"]["canvas_id"] == "canvas-2"
    assert model_calls[1]["context"]["attachments"] == attachments

    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": "same attachment in both shapes",
            "user_id": "user-1",
            "session_id": f"attach-both-{uuid.uuid4().hex[:8]}",
            "attachments": [{"name": "notes.txt"}],
            "context": {"attachments": context_attachments},
        },
    )
    assert response.status_code == 200, response.text
    assert model_calls[2]["context"]["attachments"] == context_attachments


def test_public_chat_conflicting_attachment_shapes_rejected(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    model_calls = []
    _install_recall(monkeypatch, lambda *args, **kwargs: None)
    _patch_fallback(monkeypatch, cr, model_calls)

    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": "read conflicting attachments",
            "user_id": "user-1",
            "session_id": f"attach-conflict-{uuid.uuid4().hex[:8]}",
            "attachments": [{"name": "top.pdf"}],
            "context": {"attachments": [{"name": "ctx.pdf"}]},
        },
    )
    assert response.status_code == 400, response.text
    detail = response.json()["detail"].lower()
    assert "attachments" in detail
    assert "conflict" in detail
    assert model_calls == []


def test_public_chat_changed_attachments_same_request_id_conflicts(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    model_calls = []
    _install_recall(monkeypatch, lambda *args, **kwargs: None)
    _patch_fallback(monkeypatch, cr, model_calls)

    payload = {
        "message": "read attachment with keyed transport",
        "user_id": "user-1",
        "session_id": f"attach-replay-{uuid.uuid4().hex[:8]}",
        "request_id": f"req-{uuid.uuid4().hex}",
        "attachments": [{"name": "first.pdf"}],
    }
    first = route_env["client"].post("/api/chat/message", json=payload)
    assert first.status_code == 200, first.text
    replay = route_env["client"].post("/api/chat/message", json=payload)
    assert replay.status_code == 200, replay.text
    assert len(model_calls) == 1

    changed = dict(payload)
    changed["attachments"] = [{"name": "second.pdf"}]
    conflict = route_env["client"].post("/api/chat/message", json=changed)
    assert conflict.status_code == 409, conflict.text
    assert "different payload" in conflict.text.lower() or (
        "conflict" in conflict.text.lower())
    assert len(model_calls) == 1
