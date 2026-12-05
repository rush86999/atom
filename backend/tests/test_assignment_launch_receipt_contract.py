"""Original-only admission and failure boundaries; synthetic actual SQL/API."""
from copy import deepcopy
import pytest
from sqlalchemy.exc import IntegrityError
from core.models import AgentEpisode, AuditLog, GoalObjective, GoalRun, User
from core import agent_decision_write_service as decisions
from tests.test_assignment_launch_retry_probe import _body, _post, _count
from tests.test_assignment_routes import route_env


def _counts(env):
    with env["factory"]() as db:
        return (db.query(GoalObjective).count(), db.query(GoalRun).count(), db.query(AuditLog).count())


def _request(tmp_path):
    body = _body(tmp_path); body["idempotency_key"] = "receipt-original"
    return body


@pytest.mark.parametrize("autoflush", [True, False])
def test_one_goal_run_and_receipt_are_retained_on_replay(route_env, tmp_path, autoflush):
    route_env["db"].autoflush = autoflush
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


def _stage_without_dispatch(env, body, monkeypatch):
    from core.assignment_executor import AssignmentExecutor
    async def hold(executor, run_id, **kwargs):
        return executor.status(run_id)
    with monkeypatch.context() as patch:
        patch.setattr(AssignmentExecutor, "execute", hold)
        response = env["client"].post("/api/assignments", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["assignment"]["assignment"]["status"] == "planned"
    return response.json()["run_id"]


def _fresh_executor():
    from api.assignment_routes import _executor
    return _executor({"workspace_id": "ws-1", "tenant_id": "tenant-1"})


@pytest.mark.parametrize("field", ["workspace_id", "tenant_id"])
def test_preparation_cannot_attach_plan_in_another_scope(route_env, tmp_path, monkeypatch, field):
    import api.assignment_routes as routes
    prepare = routes._prepare_assignment
    async def foreign(*args, **kwargs):
        plan, employee = await prepare(*args, **kwargs)
        plan[field] = "foreign-scope"
        return plan, employee
    monkeypatch.setattr(routes, "_prepare_assignment", foreign)
    response = route_env["client"].post("/api/assignments", json=_request(tmp_path))
    assert response.status_code == 409, response.text
    assert _counts(route_env) == (0, 0, 0)


@pytest.mark.parametrize("change", ["missing_audit", "changed_audit", "missing_frame", "deactivated_actor"])
def test_executor_and_recovery_hold_unverified_original(route_env, tmp_path, monkeypatch, change):
    import asyncio, json
    body = _request(tmp_path); run_id = _stage_without_dispatch(route_env, body, monkeypatch)
    with route_env["factory"]() as peer:
        run = peer.get(GoalRun, run_id)
        if change == "missing_audit":
            peer.query(AuditLog).delete()
        elif change == "changed_audit":
            audit = peer.query(AuditLog).one(); value = json.loads(audit.metadata_json)
            value["request_digest"] = "changed-admission"; audit.metadata_json = json.dumps(value)
        elif change == "missing_frame":
            parameters = dict(run.parameters); parameters.pop("original_assignment_launch")
            run.parameters = parameters
        else:
            peer.get(User, "lead-1").is_active = False
        peer.commit()
    result = asyncio.run(_fresh_executor().execute(run_id))
    assert result["launch_hold"]["dispatch"] == "not_attempted", result
    assert result["assignment"]["status"] == "planned"
    assert not list(tmp_path.rglob("*.pptx"))
    assert _count(route_env) == 1


def test_cancelled_original_replay_does_not_dispatch_or_resurrect(route_env, tmp_path, monkeypatch):
    body = _request(tmp_path); run_id = _stage_without_dispatch(route_env, body, monkeypatch)
    _fresh_executor().cancel(run_id, reason="Owner cancelled", cancelled_by="lead-1")
    from core.assignment_executor import AssignmentExecutor
    async def forbidden(*args, **kwargs):
        raise AssertionError("Cancelled original replay must not execute")
    monkeypatch.setattr(AssignmentExecutor, "execute", forbidden)
    response = route_env["client"].post("/api/assignments", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["run_id"] == run_id
    assert response.json()["assignment"]["assignment"]["status"] == "cancelled"
    assert _counts(route_env) == (1, 1, 1)
    assert not list(tmp_path.rglob("*.pptx"))


def test_independent_session_duplicate_requests_create_one_original(route_env, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from core.auth import get_current_user
    from core.database import get_db
    from api.assignment_routes import router
    from core.assignment_executor import AssignmentExecutor
    app = FastAPI(); app.include_router(router)
    def session():
        with route_env["factory"]() as db:
            yield db
    app.dependency_overrides[get_db] = session
    app.dependency_overrides[get_current_user] = lambda: route_env["users"]["lead"]
    original_execute = AssignmentExecutor.execute; executions = []
    async def observed(executor, run_id, **kwargs):
        executions.append(run_id)
        return await original_execute(executor, run_id, **kwargs)
    monkeypatch.setattr(AssignmentExecutor, "execute", observed)
    body = _request(tmp_path)
    def call(_):
        with TestClient(app) as client:
            return client.post("/api/assignments", json=deepcopy(body))
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(call, range(4)))
    for response in responses:
        assert response.status_code in (200, 409), response.text
    successful = [x.json()["run_id"] for x in responses if x.status_code == 200]
    assert successful and len(set(successful)) == 1
    assert executions == [successful[0]], executions
    assert _counts(route_env) == (1, 1, 1)
    replay = route_env["client"].post("/api/assignments", json=body)
    assert replay.status_code == 200 and replay.json()["run_id"] == successful[0]
    assert executions == [successful[0]]
    assert len(list(tmp_path.rglob("*.pptx"))) == 1


@pytest.mark.parametrize("original", [False, True])
@pytest.mark.parametrize("assigned", [False, True])
def test_assignment_run_preserves_agent_owner(route_env, tmp_path, original, assigned):
    from tests.test_assignment_routes import _commercial_terms_agent

    body = _request(tmp_path) if original else _body(tmp_path)
    if not original:
        body.pop("idempotency_key", None)
    agent_id = _commercial_terms_agent(route_env) if assigned else None
    if assigned:
        body["agent_id"] = agent_id
    result = _post(route_env, body)
    if original:
        assert _post(route_env, body)["run_id"] == result["run_id"]
    with route_env["factory"]() as db:
        run = db.get(GoalRun, result["run_id"])
        assert run.agent_id == agent_id
        episodes = db.query(AgentEpisode).all()
        if assigned:
            episode, = episodes
            assert episode.metadata_json["assignment_run_id"] == run.id
            assert (episode.agent_id, episode.tenant_id, episode.workspace_id) == (
                agent_id, run.tenant_id, run.workspace_id)
            assert episode.success and episode.status == "completed"
            assert episode.constitutional_score is None
            assert episode.step_efficiency is None
            from core.episode_service import EpisodeService

            readiness = EpisodeService(db).get_graduation_readiness(
                agent_id=agent_id, tenant_id=run.tenant_id, target_level="supervised",
            )
            assert readiness.episodes_analyzed == 1
            assert not readiness.threshold_met
        else:
            assert not episodes


def test_restarted_assignment_executor_reuses_completion_episode(route_env, tmp_path):
    import asyncio

    from core.assignment_executor import AssignmentExecutor
    from core.goals.goal_run_service import GoalRunService
    from core.task_lifecycle import TaskLifecycle
    from tests.test_assignment_routes import _commercial_terms_agent

    body = _request(tmp_path)
    body["agent_id"] = _commercial_terms_agent(route_env)
    run_id = _post(route_env, body)["run_id"]
    fresh = AssignmentExecutor(TaskLifecycle(GoalRunService(
        workspace_id="ws-1", tenant_id="tenant-1",
        session_factory=route_env["factory"],
    )))
    result = asyncio.run(fresh.execute(run_id))
    assert result["assignment"]["status"] == "completed"
    with route_env["factory"]() as db:
        episode, = db.query(AgentEpisode).all()
        assert episode.metadata_json["assignment_run_id"] == run_id


def test_unverified_assignment_result_earns_no_episode(route_env, tmp_path, monkeypatch):
    from core import task_outcome_contract
    from tests.test_assignment_routes import _commercial_terms_agent

    verify = task_outcome_contract.build_assignment_outcome

    def unverified(*args, **kwargs):
        return {**verify(*args, **kwargs), "verdict": False}

    monkeypatch.setattr(task_outcome_contract, "build_assignment_outcome", unverified)
    body = _request(tmp_path)
    body["agent_id"] = _commercial_terms_agent(route_env)
    response = route_env["client"].post("/api/assignments", json=body)
    assert response.status_code == 200
    assert response.json()["assignment"]["assignment"]["status"] != "completed"
    with route_env["factory"]() as db:
        assert db.query(AgentEpisode).count() == 0


def test_episode_write_failure_rolls_back_terminal_state(route_env, tmp_path, monkeypatch):
    from core import episode_service
    from tests.test_assignment_routes import _commercial_terms_agent

    body = _request(tmp_path)
    body["agent_id"] = _commercial_terms_agent(route_env)
    stage = episode_service.stage_assignment_completion_episode
    attempted = []

    def fail_after_flush(db, run, assignment):
        stage(db, run, assignment)
        db.flush()
        assert db.query(AgentEpisode).count() == 1
        attempted.append(run.id)
        raise RuntimeError("controlled failure before terminal commit")

    client = route_env["client"]
    with monkeypatch.context() as patch:
        patch.setattr(episode_service, "stage_assignment_completion_episode", fail_after_flush)
        with pytest.raises(RuntimeError, match="controlled failure before terminal commit"):
            client.post("/api/assignments", json=body)

    run_id, = attempted
    with route_env["factory"]() as db:
        run = db.get(GoalRun, run_id)
        lifecycle = run.parameters["task_lifecycle"]
        assert run.status != "achieved"
        assert lifecycle["assignment"]["status"] != "completed"
        assert db.query(AgentEpisode).count() == 0
        operations = [op["operation_id"] for op in lifecycle["operations"]]

    response = client.post(f"/api/assignments/{run_id}/advance",
                           json={"use_model": False, "max_adaptations": 0})
    assert response.status_code == 200, response.text
    assert response.json()["assignment"]["assignment"]["status"] == "completed"
    with route_env["factory"]() as db:
        run = db.get(GoalRun, run_id)
        assert run.status == "achieved"
        assert [op["operation_id"] for op in run.parameters["task_lifecycle"]["operations"]] == operations
        episode, = db.query(AgentEpisode).all()
        assert episode.metadata_json["assignment_run_id"] == run_id
