"""Public chat-route regression coverage for ordinary lesson lookup."""
from __future__ import annotations

import sys
import types
import uuid

import pytest

import core
import core.chat_training_recall as recall_service
from tests.test_chat_lesson_lookup import LABOUR, USER, _lesson, env  # noqa: F401
from tests.test_chat_teaching_route import route_env  # noqa: F401


def _install_recall(monkeypatch, fn):
    monkeypatch.setattr(recall_service, "recall_training", fn)


def _install_lesson_lookup(monkeypatch, lookup_fn=None, recognize_fn=None):
    module = types.ModuleType("core.chat_lesson_lookup")
    if lookup_fn is not None:
        module.lookup_lesson = lookup_fn
    if recognize_fn is not None:
        module.is_lesson_lookup = recognize_fn
    monkeypatch.setitem(sys.modules, "core.chat_lesson_lookup", module)
    monkeypatch.setattr(core, "chat_lesson_lookup", module, raising=False)
    return module


def _ordinary_result(message):
    return {
        "message": message,
        "metadata": {
            "status": "ordinary_lesson",
            "source": "ordinary_lesson",
            "lesson_id": "lesson-ordinary-1",
            "agent_id": "agent-1",
        },
    }


def _approved_recall(message):
    return {
        "message": message,
        "metadata": {
            "status": "approved",
            "lesson_id": "lesson-formula-1",
            "agent_id": "agent-1",
            "revision": 2,
        },
    }


def _fallback_process(recorded):
    async def fake_process(*, user_id, message, session_id=None,
                           context=None, **_kwargs):
        recorded.append({
            "user_id": user_id,
            "message": message,
            "session_id": session_id,
            "context": context,
        })
        return {
            "success": True,
            "message": "ordinary model reply",
            "session_id": session_id or f"fallback-{uuid.uuid4()}",
            "intent": "general",
            "confidence": 0.8,
            "data": {},
            "suggested_actions": [],
            "requires_confirmation": False,
            "next_steps": [],
            "timestamp": "2026-01-01T00:00:00+00:00",
        }

    return fake_process


def _patch_fallback(monkeypatch, cr, model_calls):
    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message",
        _fallback_process(model_calls))
    monkeypatch.setattr(cr, "_finalize_chat_response", lambda db, r: r)
    monkeypatch.setattr(
        cr, "_persist_finalized_outcome", lambda db, r, session_id: r)


def test_public_chat_ordinary_lookup_is_deterministic_and_persists_session(
        route_env, monkeypatch):
    import core.chat_teaching as chat_teaching
    from integrations import chat_routes as cr

    message = (
        "What did I teach Service Desk about labour on repair estimates?")
    lesson_result = _ordinary_result(
        "You taught Service Desk that labour on repair estimates is billed "
        "from the repair estimate worksheet.")
    formula_calls = []
    lookup_calls = []

    def fake_formula(db, *, user, agent_id, message):
        formula_calls.append(message)
        return None

    def fake_lookup(db, *, user, agent_id=None, message):
        lookup_calls.append({
            "user": user,
            "agent_id": agent_id,
            "message": message,
        })
        return lesson_result

    _install_recall(monkeypatch, fake_formula)
    _install_lesson_lookup(monkeypatch, fake_lookup)

    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("the reply model must not run on a lesson lookup")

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

    session_id = f"lesson-{uuid.uuid4().hex[:8]}"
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
    assert body["message"] == lesson_result["message"]
    assert body["intent"] == "training_recall"
    assert body["session_id"] == session_id
    assert body["metadata"]["training_recall"] == lesson_result
    assert body["model"] is None
    assert body["provider"] is None
    assert "mentor approval" not in body["message"].lower()
    assert "approved training" not in body["message"].lower()
    assert lesson_result["metadata"]["status"] != "approved"

    assert len(formula_calls) == 1
    assert len(lookup_calls) == 1
    assert lookup_calls[0]["user"] is route_env["user"]
    assert lookup_calls[0]["agent_id"] == "agent-1"
    assert lookup_calls[0]["message"] == message
    assert suggestion_calls == []

    session = cr.chat_orchestrator.conversation_sessions.get(session_id)
    assert session is not None
    assert str(session.get("user_id")) == "user-1"
    assert lesson_result["message"] in str(session)
    assert len(updates) == 1
    update_session, update_message, update_response, update_meta = updates[0]
    assert update_session is session
    assert update_message == message
    assert update_response["data"]["training_recall"] == lesson_result
    assert update_meta == {"primary_intent": "training_recall", "confidence": 1.0}
    assert len(bindings) == 1
    assert bindings[0]["user_id"] == "user-1"
    assert bindings[0]["agent_id"] == "agent-1"
    assert bindings[0]["session_id"] == session_id
    assert bindings[0]["canvas_id"] == "canvas-1"


def test_public_chat_ordinary_lookup_replays_keyed_transport(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    message = (
        "What did I teach Service Desk about labour on repair estimates?")
    lesson_result = _ordinary_result(
        "You taught Service Desk the repair-estimate labour guidance.")
    lookup_calls = []

    def fake_lookup(db, *, user, agent_id=None, message):
        lookup_calls.append(message)
        return lesson_result

    _install_recall(monkeypatch, lambda *args, **kwargs: None)
    _install_lesson_lookup(monkeypatch, fake_lookup)

    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("the reply model must not run on a lesson lookup")

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", forbidden_model)

    update_count = []
    original_update = cr.chat_orchestrator._update_session

    def spy_update(session, message, response, *args, **kwargs):
        update_count.append(message)
        return original_update(session, message, response, *args, **kwargs)

    monkeypatch.setattr(cr.chat_orchestrator, "_update_session", spy_update)

    session_id = f"lesson-replay-{uuid.uuid4().hex[:8]}"
    payload = {
        "message": message,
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
    assert first_body["message"] == lesson_result["message"]
    assert second_body["message"] == first_body["message"]
    assert second_body["session_id"] == first_body["session_id"]
    assert second_body["intent"] == first_body["intent"]
    assert second_body["timestamp"] == first_body["timestamp"]
    assert second_body.get("metadata") is None
    assert len(lookup_calls) == 1
    assert len(update_count) == 1


def test_public_chat_ordinary_lookup_failure_is_unavailable_when_recognized(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    recognized = (
        "What did I teach Service Desk about labour on repair estimates?")
    lookup_calls = []
    model_calls = []

    def fake_lookup(db, *, user, agent_id=None, message):
        lookup_calls.append(message)
        raise RuntimeError("ordinary lesson lookup backend unavailable")

    _install_recall(monkeypatch, lambda *args, **kwargs: None)
    _install_lesson_lookup(
        monkeypatch,
        fake_lookup,
        recognize_fn=lambda text: text == recognized,
    )
    _patch_fallback(monkeypatch, cr, model_calls)

    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": recognized,
            "user_id": "user-1",
            "session_id": f"lesson-fail-{uuid.uuid4().hex[:8]}",
            "agent_id": "agent-1",
            "request_id": f"req-{uuid.uuid4().hex}",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "unavailable" in body["message"].lower()
    assert "approved" not in body["message"].lower()
    assert "mentor approval" not in body["message"].lower()
    assert body["intent"] == "training_recall"
    lesson_meta = body["metadata"]["training_recall"]["metadata"]
    assert lesson_meta["status"] == "unavailable"
    assert lesson_meta.get("status") != "approved"
    assert model_calls == []

    unrelated = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": "unrelated ordinary turn",
            "user_id": "user-1",
            "session_id": f"lesson-ok-{uuid.uuid4().hex[:8]}",
        },
    )
    assert unrelated.status_code == 200, unrelated.text
    assert unrelated.json()["message"] == "ordinary model reply"
    assert len(model_calls) == 1
    assert len(lookup_calls) == 2


def test_public_chat_recognized_ordinary_lookup_none_is_unavailable(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    recognized = (
        "What did I teach Service Desk about labour on repair estimates?")

    _install_recall(monkeypatch, lambda *args, **kwargs: None)
    _install_lesson_lookup(
        monkeypatch,
        lambda *args, **kwargs: None,
        recognize_fn=lambda text: text == recognized,
    )

    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("recognized lookup failure must not call model")

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", forbidden_model)

    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": recognized,
            "user_id": "user-1",
            "session_id": f"lesson-none-{uuid.uuid4().hex[:8]}",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "unavailable" in body["message"].lower()
    assert body["metadata"]["training_recall"]["metadata"]["status"] == "unavailable"


def test_public_chat_formula_recall_wins_over_ordinary_lookup(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    formula_result = _approved_recall(
        "Approved training rule; not a live workbook check.")
    lookup_calls = []

    _install_recall(monkeypatch, lambda *args, **kwargs: formula_result)
    _install_lesson_lookup(
        monkeypatch,
        lambda *args, **kwargs: lookup_calls.append(kwargs) or
        _ordinary_result("ordinary answer must not replace formula"),
    )

    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("the reply model must not run on a formula match")

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", forbidden_model)

    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": (
                "What is the freight formula for the repair estimate?"),
            "user_id": "user-1",
            "session_id": f"formula-wins-{uuid.uuid4().hex[:8]}",
            "agent_id": "agent-1",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["message"] == formula_result["message"]
    assert body["metadata"]["training_recall"] == formula_result
    assert lookup_calls == []


def test_public_chat_ordinary_lookup_skips_attachment_turns(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    lookup_calls = []
    model_calls = []
    _install_recall(monkeypatch, lambda *args, **kwargs: None)
    _install_lesson_lookup(
        monkeypatch,
        lambda *args, **kwargs: lookup_calls.append(kwargs) or
        _ordinary_result("should not intercept"),
    )
    _patch_fallback(monkeypatch, cr, model_calls)

    payloads = [
        {
            "message": (
                "What did I teach Service Desk about labour on repair "
                "estimates?"),
            "user_id": "user-1",
            "session_id": f"lesson-image-{uuid.uuid4().hex[:8]}",
            "images": ["data:image/png;base64,AAAA"],
        },
        {
            "message": (
                "What did I teach Service Desk about labour on repair "
                "estimates?"),
            "user_id": "user-1",
            "session_id": f"lesson-file-{uuid.uuid4().hex[:8]}",
            "attachments": [{"name": "spec.pdf"}],
        },
        {
            "message": (
                "What did I teach Service Desk about labour on repair "
                "estimates?"),
            "user_id": "user-1",
            "session_id": f"lesson-ctx-file-{uuid.uuid4().hex[:8]}",
            "context": {"attachments": [{"name": "notes.txt"}]},
        },
    ]
    for payload in payloads:
        response = route_env["client"].post(
            "/api/chat/message", json=payload)
        assert response.status_code == 200, response.text
        assert response.json()["message"] == "ordinary model reply"

    assert lookup_calls == []
    assert [call["message"] for call in model_calls] == [
        payload["message"] for payload in payloads]


def test_public_chat_ordinary_lookup_does_not_write_foreign_session(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    lesson_result = _ordinary_result(
        "Ordinary lesson answer that must not be persisted.")
    _install_recall(monkeypatch, lambda *args, **kwargs: None)
    _install_lesson_lookup(monkeypatch, lambda *args, **kwargs: lesson_result)

    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("the reply model must not run")

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", forbidden_model)

    session_id = f"lesson-foreign-{uuid.uuid4().hex[:8]}"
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
                "message": (
                    "What did I teach Service Desk about labour on repair "
                    "estimates?"),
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


def _install_env_lesson_lookup(monkeypatch, env):
    from core import chat_lesson_lookup as real_lookup

    def lookup(db, *, user, agent_id=None, message):
        return real_lookup.lookup_lesson(
            env.db, user=USER, agent_id=agent_id, message=message)

    _install_lesson_lookup(monkeypatch, lookup)


def test_public_chat_natural_language_recalls_same_service_desk_lesson(
        route_env, env, monkeypatch):
    import core.chat_teaching as chat_teaching
    from integrations import chat_routes as cr

    _install_recall(monkeypatch, lambda *args, **kwargs: None)
    _install_env_lesson_lookup(monkeypatch, env)

    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("natural lesson recall must not call the model")

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", forbidden_model)

    suggestion_calls = []
    monkeypatch.setattr(
        chat_teaching, "suggest_lesson",
        lambda *args, **kwargs: suggestion_calls.append((args, kwargs)) or {},
        raising=False)

    messages = [
        "How should we show labour on repair estimates according to the rule "
        "I taught Service Desk?",
        "Remind me what I taught Service Desk about labour on repair estimates",
    ]
    recalled = []
    for message in messages:
        response = route_env["client"].post(
            "/api/chat/message",
            json={
                "message": message,
                "user_id": "user-1",
                "session_id": f"natural-lesson-{uuid.uuid4().hex[:8]}",
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["intent"] == "training_recall"
        assert body["model"] is None
        assert body["provider"] is None
        assert LABOUR in body["message"]
        assert "Saved lesson only. No action taken." in body["message"]
        lesson = body["metadata"]["training_recall"]
        assert lesson["metadata"] == {
            "status": "recalled",
            "agent_id": "svc",
            "lesson_id": "svc-labour",
            "revision": "1",
        }
        recalled.append(body)

    assert recalled[0]["message"] == recalled[1]["message"]
    assert (recalled[0]["metadata"]["training_recall"]
            == recalled[1]["metadata"]["training_recall"])
    assert suggestion_calls == []


@pytest.mark.parametrize(
    "message",
    [
        "How should we show labour on repair estimates according to the rule "
        "I taught Sales?",
        "Remind me what I taught Sales about labour on repair estimates",
        "How should we show warranty on repair estimates according to the "
        "rule I taught Service Desk?",
        "Remind me what I taught Service Desk about warranty on repair estimates",
    ],
)
def test_public_chat_natural_language_wrong_employee_or_subject_hides_lesson(
        route_env, env, monkeypatch, message):
    from integrations import chat_routes as cr

    _install_recall(monkeypatch, lambda *args, **kwargs: None)
    _install_env_lesson_lookup(monkeypatch, env)

    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("rejected lesson lookup must not call the model")

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", forbidden_model)

    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": message,
            "user_id": "user-1",
            "session_id": f"natural-miss-{uuid.uuid4().hex[:8]}",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["intent"] == "training_recall"
    assert LABOUR not in response.text
    assert (body["metadata"]["training_recall"]["metadata"]["status"]
            == "unavailable")


@pytest.mark.parametrize(
    "message,lesson,lesson_id",
    [
        (
            "What have I taught you about freight?",
            "Charge freight at the flat rate shown on the dispatch sheet.",
            "ordinary-freight",
        ),
        (
            "What have I taught you about reorder quantities?",
            "Cap reorder quantities at the weekly forecast.",
            "ordinary-reorder",
        ),
    ],
)
def test_public_chat_ordinary_lookup_after_real_formula_miss(
        route_env, env, monkeypatch, message, lesson, lesson_id):
    import core.chat_training_recall as real_recall
    from integrations import chat_routes as cr

    env.store["svc"] = [_lesson(lesson, id=lesson_id)]
    # Keep the real recall_training, but mock an empty approved-formula store
    # so the freight/reorder wording misses the formula path as unavailable.
    monkeypatch.setattr(
        real_recall, "resolve_execution_scope", lambda user: USER)
    monkeypatch.setattr(
        real_recall, "_agent_candidates", lambda *args, **kwargs: [])
    _install_env_lesson_lookup(monkeypatch, env)

    formula = real_recall.recall_training(
        env.db, user=USER, agent_id="svc", message=message)
    assert formula is not None
    assert formula["metadata"]["status"] == "unavailable"

    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("ordinary lesson recall must not call the model")

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", forbidden_model)

    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": message,
            "user_id": "user-1",
            "session_id": f"ordinary-after-formula-{uuid.uuid4().hex[:8]}",
            "agent_id": "svc",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["intent"] == "training_recall"
    assert body["model"] is None
    assert body["provider"] is None
    assert lesson in body["message"]
    assert "Saved lesson only. No action taken." in body["message"]
    assert "approved training" not in body["message"].lower()
    meta = body["metadata"]["training_recall"]["metadata"]
    assert meta["status"] == "recalled"
    assert meta["lesson_id"] == lesson_id
    assert meta["agent_id"] == "svc"


def test_public_chat_explicit_formula_question_keeps_formula_outcome(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    formula_result = {
        "message": (
            "Approved training is unavailable for that request: I can't "
            "verify a matching rule."),
        "metadata": {
            "status": "unavailable",
            "lesson_id": None,
            "agent_id": "agent-1",
            "revision": None,
        },
    }
    lookup_calls = []
    _install_recall(monkeypatch, lambda *args, **kwargs: formula_result)
    _install_lesson_lookup(
        monkeypatch,
        lambda *args, **kwargs: lookup_calls.append(kwargs) or
        _ordinary_result("ordinary answer must not replace explicit formula"),
    )

    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("formula question must not call the model")

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", forbidden_model)

    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": (
                "What have I taught you about the freight formula?"),
            "user_id": "user-1",
            "session_id": f"formula-only-{uuid.uuid4().hex[:8]}",
            "agent_id": "agent-1",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["message"] == formula_result["message"]
    assert body["metadata"]["training_recall"] == formula_result
    assert lookup_calls == []


def test_public_chat_formula_conflict_and_outcome_preserved_on_ordinary_miss(
        route_env, monkeypatch):
    from integrations import chat_routes as cr

    ambiguous_formula = {
        "message": "More than one approved training rule matches.",
        "metadata": {
            "status": "ambiguous",
            "lesson_id": None,
            "agent_id": "agent-1",
            "revision": None,
        },
    }
    lookup_calls = []
    _install_recall(monkeypatch, lambda *args, **kwargs: ambiguous_formula)
    _install_lesson_lookup(
        monkeypatch,
        lambda *args, **kwargs: lookup_calls.append(kwargs) or
        _ordinary_result("ordinary answer must not replace formula conflict"),
    )

    async def forbidden_model(*_args, **_kwargs):
        raise AssertionError("formula conflict must not call the model")

    monkeypatch.setattr(
        cr.chat_orchestrator, "process_chat_message", forbidden_model)

    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": "What have I taught you about freight?",
            "user_id": "user-1",
            "session_id": f"formula-conflict-{uuid.uuid4().hex[:8]}",
            "agent_id": "agent-1",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["message"] == ambiguous_formula["message"]
    assert lookup_calls == []

    formula_miss = {
        "message": "Approved training is unavailable for that request.",
        "metadata": {
            "status": "unavailable",
            "lesson_id": None,
            "agent_id": "agent-1",
            "revision": None,
        },
    }
    ordinary_miss = {
        "message": "I can't verify a recorded human-taught lesson.",
        "metadata": {
            "status": "unavailable",
            "lesson_id": None,
            "agent_id": "agent-1",
            "revision": None,
        },
    }
    _install_recall(monkeypatch, lambda *args, **kwargs: formula_miss)
    _install_lesson_lookup(monkeypatch, lambda *args, **kwargs: ordinary_miss)
    response = route_env["client"].post(
        "/api/chat/message",
        json={
            "message": "What have I taught you about freight?",
            "user_id": "user-1",
            "session_id": f"formula-miss-{uuid.uuid4().hex[:8]}",
            "agent_id": "agent-1",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["message"] == formula_miss["message"]
