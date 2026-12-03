"""Controlled answer-to-resume interruption on an original quote assignment."""
import json
import os
from pathlib import Path
import subprocess
import sys

from core.models import Tenant, Workspace
from tests.test_assignment_launch_process_recovery import CHILD as PROCESS_HARNESS
from tests.test_assignment_routes import _qualified_discount_quote, route_env


CHILD = PROCESS_HARNESS.split("executions = []\n", 1)[0] + r"""
from core.assignment_recovery import recover_active_assignments_at_startup
from core.models import GoalRun, Notification
from api.assignment_routes import _executor

run_id = body["run_id"]
question_id = body["question_id"]
executor = _executor({"workspace_id": "ws-1", "tenant_id": "tenant-1"})


def snapshot():
    task = executor.lifecycle.get_task(run_id)
    question = next(q for q in task["task_revision"]["unresolved"] if q["question_id"] == question_id)
    assignment = task["assignment"]
    step = next(step for step in assignment["steps"] if step["step_id"] == "calculate")
    with factory() as db:
        assert db.query(GoalRun).one().id == run_id
        notification_id = db.query(Notification).one().id
    return {
        "run_id": run_id,
        "question_id": question_id,
        "status": question["status"],
        "answer": question.get("resolution_value"),
        "resolver": question.get("resolution"),
        "notification_id": notification_id,
        "step_status": step["status"],
        "value": (step.get("result") or {}).get("value"),
        "operations": len(task["operations"]),
    }


def emit():
    assert not network_attempts, network_attempts
    print("PROCESS_PROOF " + json.dumps({"pid": os.getpid(), **snapshot()}), flush=True)


if phase == "answer":
    with factory() as db:
        principal = db.get(User, "member-1")

    async def stop_before_resume(self, resumed_run_id, **kwargs):
        assert resumed_run_id == run_id
        assert snapshot()["status"] == "resolved"
        assert snapshot()["value"] is None
        emit()
        os._exit(79)

    AssignmentExecutor.resume = stop_before_resume
    with TestClient(app) as client:
        client.post(f"/api/assignments/{run_id}/gaps/{question_id}/resolve",
                    json={"resolution": "licensed"})
    raise AssertionError("Answer did not reach the post-commit resume boundary")

asyncio.run(recover_active_assignments_at_startup())
emit()
"""


def test_original_routed_quote_resumes_after_answer_process_exit(route_env, tmp_path):
    db = route_env["db"]
    db.add(Tenant(id="tenant-1", name="Test tenant", subdomain="test-tenant",
                  edition="personal", is_active=True))
    db.add(Workspace(id="ws-1", tenant_id="tenant-1", name="Test workspace", status="active"))
    db.commit()
    response = _qualified_discount_quote(route_env, tmp_path, label="licensed",
                                         idempotency_key="recipient-restart-quote", rules=[
        {"lesson_id": "general-b", "revision": 1, "name": "general B",
         "when": {"category": "B"}, "rate": "0.05"},
        {"lesson_id": "licensed-b", "revision": 1, "name": "licensed B",
         "when": {"category": "B", "qualification": "licensed"}, "rate": "0.10"},
    ])
    assert response.status_code == 200, response.text
    launched = response.json()
    run_id = launched["run_id"]
    gap = next(q for q in launched["assignment"]["open_gaps"] if q["concept"] == "discount_scope")
    question_id = gap["question_id"]
    task_version = route_env["lifecycle"].get_task(run_id)["task_version"]
    routed = route_env["client"].post(
        f"/api/assignments/{run_id}/gaps/{question_id}/recipient",
        json={"recipient_id": "member-1", "expected_task_version": task_version},
    )
    assert routed.status_code == 200, routed.text

    request = tmp_path / "quote-answer.json"
    request.write_text(json.dumps({"run_id": run_id, "question_id": question_id}))
    script = tmp_path / "quote-answer-worker.py"
    script.write_text(CHILD)
    database = Path(db.get_bind().url.database).resolve()
    assert database.is_relative_to(tmp_path.resolve())
    env = dict(os.environ, TESTING="1", PYTHONDONTWRITEBYTECODE="1", HF_HUB_OFFLINE="1",
               TRANSFORMERS_OFFLINE="1", PYTHONPATH=str(Path(__file__).resolve().parents[1]))

    def run(phase, expected):
        process = subprocess.run([sys.executable, str(script), phase, str(database), str(request)],
                                 env=env, capture_output=True, text=True, timeout=90)
        assert process.returncode == expected, process.stdout + process.stderr
        proof, = (json.loads(line.removeprefix("PROCESS_PROOF "))
                  for line in process.stdout.splitlines() if line.startswith("PROCESS_PROOF "))
        return proof

    interrupted = run("answer", 79)
    recovered = run("boot", 0)
    replay = run("boot_again", 0)
    assert len({interrupted["pid"], recovered["pid"], replay["pid"]}) == 3
    assert interrupted["value"] is None
    for proof in (interrupted, recovered, replay):
        assert proof["run_id"] == run_id and proof["question_id"] == question_id
        assert proof["notification_id"] == routed.json()["notification_id"]
        assert proof["status"] == "resolved" and proof["answer"] == "licensed"
        assert "member-1" in proof["resolver"]
    assert recovered["step_status"] == replay["step_status"] == "applied"
    assert recovered["value"] == replay["value"] == "90.00"
    assert recovered["operations"] == replay["operations"]
    assert route_env["calls"]["send"] == 0
