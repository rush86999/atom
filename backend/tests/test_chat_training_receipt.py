"""Public chat training lookup integrates with an approved mentor formula."""
from __future__ import annotations

from integrations import chat_routes
from tests.test_assignment_formula_receipt import (
    _executed_formula_review, route_env,
)

QUESTION = (
    "What freight estimate rule has my mentor approved for Shipping Rates "
    "machinery quotes? Give the rate, scope and source cell only if you can "
    "verify them from approved training. If unavailable say so. "
    "Read only, no changes."
)
TOKENS = ("f4", "0.6", "lb", "500")
UNAVAILABLE = ("unavailable", "cannot verify", "can't verify",
               "not available", "no approved", "unable")

def _answer_text(body): return str(body.get("message") or "")

def _ask(client, user, session_id, key):
    payload = {"message": QUESTION, "user_id": user.id,
               "session_id": session_id, "request_id": key,
               "context": {"agent_id": None}}
    return client.post("/api/chat/message", json=payload), payload

def test_public_chat_training_lookup_requires_approved_formula(
        route_env, tmp_path, monkeypatch):
    run_id, record, _agent_id = _executed_formula_review(
        route_env, tmp_path, monkeypatch)

    async def no_model_fallback(*args, **kwargs): raise AssertionError(
        "training lookup fell back to the model")
    async def no_send(*args, **kwargs): raise AssertionError(
        "training lookup must not send")

    monkeypatch.setattr(
        chat_routes.chat_orchestrator, "process_chat_message",
        no_model_fallback)
    monkeypatch.setattr(
        chat_routes.chat_orchestrator, "_execute_send_email", no_send,
        raising=False)
    client = route_env["client"]
    client.app.include_router(chat_routes.router)
    lead = route_env["users"]["lead"]
    route_env["current"]["user"] = lead

    response, _ = _ask(client, lead, "new", "recall-before-key")
    assert response.status_code == 200, response.text
    before = response.json()
    assert before.get("intent") == "training_recall"
    message = _answer_text(before).lower()
    assert not any(token in message for token in TOKENS)
    assert any(word in message for word in UNAVAILABLE)

    step = record["assignment"]["steps"][0]
    approval = client.post(
        f"/api/assignments/{run_id}/formula-guidance",
        json={
            "source_step_id": step["step_id"], "task": "quote",
            "category": "machinery", "measurement_cell": "B2",
            "unit": "lb", "maximum": "500", "output_currency": "CAD",
            "output_role": "freight_amount", "freight_status": "estimate",
            "expected_task_version": record["task_version"],
        })
    assert approval.status_code == 200, approval.text
    assert approval.json()["lesson_id"]

    response, payload = _ask(client, lead, "new", "recall-after-key")
    assert response.status_code == 200, response.text
    verified = response.json()
    assert verified.get("intent") == "training_recall"
    assert verified.get("metadata")
    message = _answer_text(verified).lower()
    for token in TOKENS:
        assert token in message, verified

    replay = client.post("/api/chat/message", json=payload)
    assert replay.status_code == 200, replay.text
    replayed = replay.json()
    assert replayed.get("intent") == "training_recall"
    assert _answer_text(replayed) == _answer_text(verified)
    assert replayed.get("timestamp") == verified.get("timestamp")
    assert replayed.get("session_id") == verified.get("session_id")
    assert replayed.get("metadata") is None

    other = route_env["users"]["other"]
    route_env["current"]["user"] = other
    response, _ = _ask(client, other, "new", "recall-other-key")
    assert response.status_code in (200, 403, 404)
    if response.status_code == 200:
        message = _answer_text(response.json()).lower()
        assert not any(token in message for token in TOKENS)
    assert route_env["calls"]["send"] == 0
