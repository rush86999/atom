"""Original-only admission and failure boundaries; synthetic actual SQL/API."""
from copy import deepcopy
import pytest
from sqlalchemy.exc import IntegrityError
from core.models import AuditLog, GoalObjective, GoalRun, User
from core import agent_decision_write_service as decisions
from tests.test_assignment_launch_retry_probe import _body, _post, _count
from tests.test_assignment_routes import route_env


def _counts(env):
    with env["factory"]() as db:
        return (db.query(GoalObjective).count(), db.query(GoalRun).count(), db.query(AuditLog).count())


def _request(tmp_path):
    body = _body(tmp_path); body["idempotency_key"] = "receipt-original"
    return body


def test_one_goal_run_and_receipt_are_retained_on_replay(route_env, tmp_path):
    body = _request(tmp_path); first = _post(route_env, body)
    assert _counts(route_env) == (1, 1, 1)
    second = _post(route_env, deepcopy(body))
    assert second["run_id"] == first["run_id"]
    assert second["launch_verification"]["status"] == "already_applied"
    assert _counts(route_env) == (1, 1, 1)


@pytest.mark.parametrize("key", ["", 3, True, [], {}, "x" * 181])
def test_original_identity_is_not_coerced(route_env, tmp_path, key):
    body = _request(tmp_path); body["idempotency_key"] = key
    response = route_env["client"].post("/api/assignments", json=body)
    assert response.status_code == 422, response.text
    assert _counts(route_env) == (0, 0, 0)


def test_opaque_key_whitespace_is_not_normalized(route_env, tmp_path):
    body = _request(tmp_path); first = _post(route_env, body)
    body["idempotency_key"] = " receipt-original "
    second = _post(route_env, body)
    assert first["run_id"] != second["run_id"]
    assert _counts(route_env) == (2, 2, 2)


def test_missing_original_inspection_never_prepares_or_writes(route_env, tmp_path, monkeypatch):
    import api.assignment_routes as routes
    async def forbidden(*args, **kwargs):
        raise AssertionError("Read-only inspection must not prepare work")
    monkeypatch.setattr(routes, "_prepare_assignment", forbidden)
    response = route_env["client"].post("/api/assignments/reconcile-launch", json=_request(tmp_path))
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["verification"]["effect"] == "unknown"
    assert _counts(route_env) == (0, 0, 0)


def test_original_inspection_does_not_recompile_missing_source(route_env, tmp_path, monkeypatch):
    import api.assignment_routes as routes
    body = _request(tmp_path); first = _post(route_env, body)
    (tmp_path / "launch-source.txt").unlink()
    async def forbidden(*args, **kwargs):
        raise AssertionError("Original inspection must not prepare a new plan")
    monkeypatch.setattr(routes, "_prepare_assignment", forbidden)
    response = route_env["client"].post("/api/assignments/reconcile-launch", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["run_id"] == first["run_id"]
    assert _counts(route_env) == (1, 1, 1)


def test_commit_integrity_failure_rolls_back_all_admission_rows(route_env, tmp_path, monkeypatch):
    def refused():
        raise IntegrityError("synthetic admission collision", None, Exception("synthetic"))
    monkeypatch.setattr(route_env["db"], "commit", refused)
    response = route_env["client"].post("/api/assignments", json=_request(tmp_path))
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["verification"]["effect"] == "none"
    assert _counts(route_env) == (0, 0, 0)


def test_lost_commit_confirmation_reconciles_original_without_dispatch(route_env, tmp_path, monkeypatch):
    from core.assignment_executor import AssignmentExecutor
    body = _request(tmp_path); commit = route_env["db"].commit
    def lost():
        commit()
        raise RuntimeError("synthetic confirmation loss")
    with monkeypatch.context() as patch:
        patch.setattr(route_env["db"], "commit", lost)
        response = route_env["client"].post("/api/assignments", json=body)
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["verification"]["effect"] == "unknown"
    assert _counts(route_env) == (1, 1, 1)
    async def forbidden(*args, **kwargs):
        raise AssertionError("Receipt replay must not dispatch")
    monkeypatch.setattr(AssignmentExecutor, "execute", forbidden)
    replay = route_env["client"].post("/api/assignments", json=body)
    assert replay.status_code == 200, replay.text
    assert replay.json()["assignment"]["assignment"]["status"] == "planned"
    assert _counts(route_env) == (1, 1, 1)


def test_postcommit_readback_failure_is_committed_unverified(route_env, tmp_path, monkeypatch):
    monkeypatch.setattr(decisions, "_verify_audit", lambda *a, **k: {"status": "unavailable"})
    response = route_env["client"].post("/api/assignments", json=_request(tmp_path))
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["verification"]["effect"] == "committed"
    assert _counts(route_env) == (1, 1, 1)


def test_authority_change_after_preparation_refuses_before_admission(route_env, tmp_path, monkeypatch):
    import api.assignment_routes as routes
    prepare = routes._prepare_assignment
    async def changed(*args, **kwargs):
        value = await prepare(*args, **kwargs)
        with route_env["factory"]() as peer:
            peer.get(User, "lead-1").role = "viewer"; peer.commit()
        return value
    monkeypatch.setattr(routes, "_prepare_assignment", changed)
    response = route_env["client"].post("/api/assignments", json=_request(tmp_path))
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error_code"] == "AUTHORITY_CHANGED"
    assert _counts(route_env) == (0, 0, 0)
    with route_env["factory"]() as peer:
        assert peer.get(User, "lead-1").role == "viewer"


def test_deactivated_actor_cannot_replay_original(route_env, tmp_path):
    body = _request(tmp_path); _post(route_env, body)
    with route_env["factory"]() as peer:
        peer.get(User, "lead-1").is_active = False; peer.commit()
    response = route_env["client"].post("/api/assignments", json=body)
    assert response.status_code == 403, response.text
    assert _counts(route_env) == (1, 1, 1)


def test_caller_pending_edit_is_preserved_without_admission(route_env, tmp_path):
    user = route_env["db"].get(User, "lead-1"); user.first_name = "Caller owns this"
    response = route_env["client"].post("/api/assignments", json=_request(tmp_path))
    assert response.status_code == 409, response.text
    assert user.first_name == "Caller owns this" and user in route_env["db"].dirty
    assert _counts(route_env) == (0, 0, 0)
    route_env["db"].commit()
    with route_env["factory"]() as peer:
        assert peer.get(User, "lead-1").first_name == "Caller owns this"


def test_deleted_original_cannot_be_recreated_by_retry(route_env, tmp_path):
    body = _request(tmp_path); first = _post(route_env, body)
    with route_env["factory"]() as peer:
        peer.delete(peer.get(GoalRun, first["run_id"])); peer.commit()
    response = route_env["client"].post("/api/assignments", json=body)
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["verification"]["effect"] == "committed"
    assert _counts(route_env) == (1, 0, 1)


def test_scope_reassignment_cannot_create_another_original(route_env, tmp_path):
    body = _request(tmp_path); _post(route_env, body)
    with route_env["factory"]() as peer:
        row = peer.get(User, "lead-1"); row.workspace_id = "ws-reassigned"; peer.commit()
    response = route_env["client"].post("/api/assignments", json=body)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["verification"]["replay"] == "do_not_repeat"
    assert _counts(route_env) == (1, 1, 1)


def test_signing_key_change_does_not_allocate_a_new_launch(route_env, tmp_path, monkeypatch):
    body = _request(tmp_path); _post(route_env, body)
    monkeypatch.setattr(decisions, "SECRET_KEY", "synthetic rotated proof key")
    response = route_env["client"].post("/api/assignments", json=body)
    assert response.status_code in (409, 503), response.text
    assert _counts(route_env) == (1, 1, 1)
