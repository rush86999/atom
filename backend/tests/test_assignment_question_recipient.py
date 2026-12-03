"""Exercise recipient binding and real public inbox reads in scratch SQLite."""

import pytest

from api.notifications_routes import router as notifications_router
from core.models import Notification, Tenant, Workspace, user_workspaces
from core.task_lifecycle import open_unresolved_questions
from tests.test_assignment_routes import route_env
from tests.test_employee_initial_information_probe import _request


@pytest.fixture
def question_request(route_env, tmp_path, monkeypatch):
    env = route_env
    env["db"].add(Tenant(id="tenant-1", name="Test tenant",
                         subdomain="test-tenant", edition="personal",
                         is_active=True))
    env["db"].add(Workspace(id="ws-1", tenant_id="tenant-1",
                            name="Test workspace", status="active"))
    env["db"].commit()
    env["client"].app.include_router(notifications_router)
    body, _ = _request(env, tmp_path, monkeypatch, with_source=True)
    launched = env["client"].post("/api/assignments/from-objective", json=body)
    assert launched.status_code == 200, launched.text
    run_id = launched.json()["run_id"]
    task = env["lifecycle"].get_task(run_id)
    question, = open_unresolved_questions(task)
    return env, run_id, question["question_id"], task["task_version"]


def test_recipient_receives_exact_question_once(question_request):
    env, run_id, question_id, version = question_request
    client = env["client"]
    path = f"/api/assignments/{run_id}/gaps/{question_id}/recipient"
    member = env["users"]["member"]
    body = {"recipient_email": member.email, "expected_task_version": version}
    first = client.post(path, json=body)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "assigned"
    replay = client.post(path, json=body)
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_assigned"
    assert replay.json()["notification_id"] == first.json()["notification_id"]
    env["current"]["user"] = env["users"]["member"]
    inbox = client.get("/api/notifications")
    assert inbox.status_code == 200, inbox.text
    notification, = inbox.json()["data"]["notifications"]
    assert notification["id"] == first.json()["notification_id"]
    with env["factory"]() as db:
        row, = db.query(Notification).all()
        assert row.metadata_json["question_id"] == question_id
        assert row.metadata_json["run_id"] == run_id
    task = env["lifecycle"].get_task(run_id)
    question, = open_unresolved_questions(task)
    assert question["recipient_binding"]["recipient_id"] == member.id

    answer_path = f"/api/assignments/{run_id}/gaps/{question_id}/resolve"
    answer = {"resolution": "Use approved parameter 42"}
    settled = client.post(answer_path, json=answer)
    assert settled.status_code == 200, settled.text
    task_after = env["lifecycle"].get_task(run_id)
    answered = next(q for q in task_after["task_revision"]["unresolved"]
                    if q["question_id"] == question_id)
    assert answered["status"] == "resolved"
    assert answered["resolution_value"] == answer["resolution"]
    assert env["users"]["member"].id in answered["resolution"]
    version_after = task_after["task_version"]
    assert client.post(answer_path, json=answer).json()["status"] == "already_resolved"
    assert client.post(answer_path, json={"resolution": "Use 99"}).status_code == 409
    assert env["lifecycle"].get_task(run_id)["task_version"] == version_after
    assert env["calls"]["send"] == 0


@pytest.mark.parametrize("target,version_delta,caller,status", [
    ("other", 0, "lead", 409),
    ("member", 1, "lead", 409),
    ("member", 0, "member", 403),
])
def test_invalid_recipient_assignment_has_no_effect(
    question_request, target, version_delta, caller, status
):
    env, run_id, question_id, version = question_request
    env["current"]["user"] = env["users"][caller]
    response = env["client"].post(
        f"/api/assignments/{run_id}/gaps/{question_id}/recipient",
        json={"recipient_id": env["users"][target].id,
              "expected_task_version": version + version_delta},
    )
    assert response.status_code == status, response.text
    task = env["lifecycle"].get_task(run_id)
    question, = open_unresolved_questions(task)
    assert task["task_version"] == version
    assert "recipient_binding" not in question
    with env["factory"]() as db:
        assert db.query(Notification).count() == 0


def test_membership_alone_does_not_route_to_an_unopenable_task(question_request):
    env, run_id, question_id, version = question_request
    db = env["db"]
    other = env["users"]["other"]
    other.tenant_id = "tenant-1"
    db.execute(user_workspaces.insert().values(user_id=other.id, workspace_id="ws-1"))
    db.commit()

    response = env["client"].post(
        f"/api/assignments/{run_id}/gaps/{question_id}/recipient",
        json={"recipient_id": other.id, "expected_task_version": version},
    )
    assert response.status_code == 409, response.text
    task = env["lifecycle"].get_task(run_id)
    question, = open_unresolved_questions(task)
    assert "recipient_binding" not in question
    assert task["task_version"] == version
    with env["factory"]() as session:
        assert session.query(Notification).count() == 0
