"""Desired additive original-request contract for employee-decides entry.

Actual public router and SQLite; controlled proposal, synthetic principal and
local source. No model/provider/send. This is not a claim that a previously
supported request identity regressed. Preserve negative and separate-intent twins.
"""
from copy import deepcopy

import pytest

from core.models import GoalRun
from tests.test_assignment_routes import route_env


@pytest.fixture
def objective_launch(route_env, tmp_path, monkeypatch):
    note = tmp_path / "authorized-note.txt"
    note.write_text("Approved commercial note: delivery within ten days.\n")
    calls = {"proposal": 0}

    async def proposal(context, **_kwargs):
        calls["proposal"] += 1
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the authorized note before answering.",
                "evidence_reads": [{
                    "step_id": "evidence-1", "title": "Read authorized note",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "controlled_proposal",
            "technical_fallback": False, "errors": [],
        }

    monkeypatch.setattr("api.assignment_routes.propose_employee_work", proposal)
    body = {
        "objective": "Prepare a delivery answer for the customer",
        "conversation_id": "employee-original-intent",
        "sources": [{"kind": "document", "path": str(note)}],
        "authorized_actions": ["retrieve"], "use_model": False,
    }
    return route_env, body, calls


def _post(env, body):
    response = env["client"].post("/api/assignments/from-objective", json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["run_id"]
    assert env["calls"]["send"] == 0
    return result


def _count(env):
    with env["factory"]() as db:
        return db.query(GoalRun).count()


def test_same_employee_original_reuses_run_without_reproposal(objective_launch):
    env, body, calls = objective_launch
    body["idempotency_key"] = "employee-original-1"
    first = _post(env, body)
    second = _post(env, deepcopy(body))
    assert (second["run_id"], _count(env), calls["proposal"]) == (first["run_id"], 1, 1)


def test_changed_employee_original_is_refused_before_reproposal(objective_launch):
    env, body, calls = objective_launch
    body["idempotency_key"] = "employee-original-1"
    _post(env, body)
    changed = deepcopy(body)
    changed["objective"] = "Prepare a different customer answer"
    response = env["client"].post("/api/assignments/from-objective", json=changed)
    assert (response.status_code, _count(env), calls["proposal"]) == (409, 1, 1)


def test_distinct_employee_originals_allow_separate_work(objective_launch):
    env, body, calls = objective_launch
    body["idempotency_key"] = "employee-original-1"
    first = _post(env, body)
    body["idempotency_key"] = "employee-original-2"
    second = _post(env, body)
    assert first["run_id"] != second["run_id"]
    assert (_count(env), calls["proposal"]) == (2, 2)


def test_legacy_employee_launches_remain_separate(objective_launch):
    env, body, calls = objective_launch
    first = _post(env, body)
    second = _post(env, deepcopy(body))
    assert first["run_id"] != second["run_id"]
    assert (_count(env), calls["proposal"]) == (2, 2)
