"""Desired original-launch retry boundary, through actual public API.

Diagnostic only: additive request identity is not yet a published API promise.
These distinguish a same-intent retry from intentionally separate launches.
Uses real SQLite routes with synthetic principal override and local files;
no model, provider, credential or outbound action. Not browser/auth proof.
"""
from copy import deepcopy
import pytest
from core.models import GoalRun
from tests.test_assignment_routes import route_env


def _body(tmp_path):
    source = tmp_path / "launch-source.txt"
    source.write_text("Subject: record-2\nStatus: active\n")
    return {
        "objective": "Prepare a source-backed eligibility presentation",
        "conversation_id": "original-launch-conversation",
        "sources": [{"kind": "document", "path": str(source)}],
        "deliverables": [{
            "kind": "presentation", "description": "Eligibility deck",
            "content": "Slide 1: Findings\n- Subject: record-2\n- Status: active\n\nSlide 2: Sources\n- launch-source.txt",
        }],
    }


def _post(env, body):
    response = env["client"].post("/api/assignments", json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["run_id"]
    assert result["assignment"]["assignment"]["status"] == "completed", result
    assert env["calls"]["send"] == 0
    return result


def _count(env):
    with env["factory"]() as fresh:
        return fresh.query(GoalRun).count()


def test_requested_same_original_identity_reuses_one_run(route_env, tmp_path):
    body = _body(tmp_path); body["idempotency_key"] = "original-launch-1"
    first = _post(route_env, body); second = _post(route_env, deepcopy(body))
    assert second["run_id"] == first["run_id"], {"first": first["run_id"], "second": second["run_id"], "run_count": _count(route_env)}
    assert _count(route_env) == 1


def test_requested_original_identity_cannot_change_material(route_env, tmp_path):
    body = _body(tmp_path); body["idempotency_key"] = "original-launch-1"
    _post(route_env, body)
    changed = deepcopy(body); changed["objective"] = "Prepare a changed eligibility presentation"
    response = route_env["client"].post("/api/assignments", json=changed)
    assert response.status_code == 409, {"status": response.status_code, "run_count": _count(route_env)}
    assert _count(route_env) == 1


def test_different_original_identities_allow_deliberately_separate_work(route_env, tmp_path):
    body = _body(tmp_path); body["idempotency_key"] = "original-launch-1"
    first = _post(route_env, body)
    body["idempotency_key"] = "original-launch-2"
    second = _post(route_env, body)
    assert first["run_id"] != second["run_id"]
    assert _count(route_env) == 2


def test_legacy_no_identity_does_not_collapse_equal_objectives(route_env, tmp_path):
    body = _body(tmp_path)
    first = _post(route_env, body); second = _post(route_env, deepcopy(body))
    assert first["run_id"] != second["run_id"]
    assert _count(route_env) == 2
