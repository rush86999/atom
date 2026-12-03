"""Controlled baseline for the public assignment and notification routes."""

import json

from api.notifications_routes import router as notifications_router
from core import database
from core.models import Notification
from core.notification_service import NotificationService
from core.task_lifecycle import open_unresolved_questions
from tests.test_assignment_routes import route_env
from tests.test_employee_initial_information_probe import _request


def test_initial_question_recipient_observation(route_env, tmp_path, monkeypatch):
    env = route_env
    client = env["client"]
    client.app.include_router(notifications_router)
    monkeypatch.setattr(database, "SessionLocal", env["factory"])

    def refuse_email(*args, **kwargs):
        raise AssertionError("The in-app recipient probe must not send email")

    monkeypatch.setattr(NotificationService, "_maybe_send_email", refuse_email)
    body, _ = _request(env, tmp_path, monkeypatch, with_source=True)
    intended = env["users"]["member"]
    body["task_context"] = {"recipient": intended.id}
    response = client.post("/api/assignments/from-objective", json=body)
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    task = env["lifecycle"].get_task(run_id)
    question, = open_unresolved_questions(task)

    inboxes = {}
    for label in ("lead", "member", "other"):
        env["current"]["user"] = env["users"][label]
        inbox = client.get("/api/notifications")
        assert inbox.status_code == 200, inbox.text
        inboxes[label] = inbox.json()["data"]["notifications"]

    with env["factory"]() as db:
        persisted = [
            {"id": row.id, "user_id": row.user_id, "metadata": row.metadata_json}
            for row in db.query(Notification).order_by(Notification.id)
        ]
    capture = {
        "run_id": run_id,
        "question_id": question["question_id"],
        "question": question,
        "requested_recipient": intended.id,
        "inboxes": inboxes,
        "persisted_notifications": persisted,
        "outbound_calls": env["calls"]["send"],
        "scope": "Controlled recipient observation through the public routes",
    }
    assert capture["outbound_calls"] == 0
    (tmp_path / "recipient-inbox-baseline.json").write_text(
        json.dumps(capture, indent=2, default=str) + "\n"
    )
