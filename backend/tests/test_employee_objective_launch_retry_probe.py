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


def test_employee_readonly_recovery_has_no_reproposal(objective_launch):
    env, body, calls = objective_launch
    body['idempotency_key'] = 'recover-original'
    first = _post(env, body)
    response = env['client'].post('/api/assignments/from-objective/reconcile-launch', json=body)
    assert response.status_code == 200, response.text
    assert response.json()['run_id'] == first['run_id']
    assert (_count(env), calls['proposal']) == (1, 1)


def test_cancel_employee_original_seals_late_launch_without_proposal(objective_launch):
    env, body, calls = objective_launch
    body['idempotency_key'] = 'cancel-original'
    cancelled = env['client'].post('/api/assignments/from-objective/cancel-launch', json=body)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()['cancelled'] is True
    late = env['client'].post('/api/assignments/from-objective', json=body)
    assert late.status_code == 200, late.text
    assert late.json()['cancelled'] is True
    assert (_count(env), calls['proposal']) == (0, 0)


def test_employee_original_cannot_be_certified_by_guided_mode(objective_launch):
    env, body, calls = objective_launch
    body['idempotency_key'] = 'bound-mode'
    _post(env, body)
    response = env['client'].post('/api/assignments', json=body)
    assert response.status_code == 409, response.text
    assert (_count(env), calls['proposal']) == (1, 1)


def test_unconfirmed_employee_preparation_never_reproposes(objective_launch, monkeypatch):
    from core import employee_launch_preparation as adapter
    from core.models import TaskOperationRecord
    env, body, calls = objective_launch
    body['idempotency_key'] = 'lost-preparation-confirmation'
    original = adapter.operations.mark_status
    def lose_confirmation(record_id, status, **kwargs):
        if status == adapter.operations.SUCCEEDED:
            return False
        return original(record_id, status, **kwargs)
    monkeypatch.setattr(adapter.operations, 'mark_status', lose_confirmation)
    first = env['client'].post('/api/assignments/from-objective', json=body)
    again = env['client'].post('/api/assignments/from-objective', json=body)
    assert (first.status_code, again.status_code) == (503, 503)
    assert (_count(env), calls['proposal']) == (0, 1)
    with env['factory']() as db:
        assert db.query(TaskOperationRecord).one().status == adapter.operations.DISPATCHING


def test_changed_sealed_preparation_cannot_create_task(objective_launch, monkeypatch):
    from core import assignment_launch_write_service as admission
    from core.models import TaskOperationRecord
    env, body, calls = objective_launch
    body['idempotency_key'] = 'sealed-preparation'
    original = admission._material
    # Lose task-stage verification after the separate proposal cache committed.
    monkeypatch.setattr(admission, '_material', lambda *_args: None)
    first = env['client'].post('/api/assignments/from-objective', json=body)
    assert first.status_code == 409, first.text
    monkeypatch.setattr(admission, '_material', original)
    with env['factory']() as db:
        row = db.query(TaskOperationRecord).one()
        value = deepcopy(row.result_json)
        value['prepared']['plan']['objective'] = 'Peer changed the original plan'
        row.result_json = value
        db.commit()
    second = env['client'].post('/api/assignments/from-objective', json=body)
    assert second.status_code == 503, second.text
    assert (_count(env), calls['proposal']) == (0, 1)


def test_concurrent_employee_original_has_one_proposal_owner(objective_launch, monkeypatch):
    import asyncio
    import threading
    from concurrent.futures import ThreadPoolExecutor
    import api.assignment_routes as routes
    env, body, calls = objective_launch
    body['idempotency_key'] = 'concurrent-original'
    entered, release = threading.Event(), threading.Event()
    original = routes.propose_employee_work
    async def blocked(*args, **kwargs):
        entered.set()
        assert await asyncio.to_thread(release.wait, 20), 'test release timed out'
        return await original(*args, **kwargs)
    monkeypatch.setattr(routes, 'propose_employee_work', blocked)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(env['client'].post, '/api/assignments/from-objective', json=body)
        try:
            assert entered.wait(20), 'first proposal not reached'
            second = env['client'].post('/api/assignments/from-objective', json=deepcopy(body))
            assert second.status_code == 503, second.text
            assert _count(env) == 0
        finally:
            release.set()
        response = first.result(timeout=30)
    assert response.status_code == 200, response.text
    assert (_count(env), calls['proposal']) == (1, 1)


def test_deactivation_during_proposal_blocks_result_adoption(objective_launch, monkeypatch):
    import api.assignment_routes as routes
    from core.models import User
    env, body, calls = objective_launch
    body['idempotency_key'] = 'authority-change'
    original = routes.propose_employee_work
    async def deactivate(*args, **kwargs):
        value = await original(*args, **kwargs)
        with env['factory']() as db:
            user = db.get(User, 'lead-1'); user.is_active = False; db.commit()
        return value
    monkeypatch.setattr(routes, 'propose_employee_work', deactivate)
    response = env['client'].post('/api/assignments/from-objective', json=body)
    assert response.status_code == 503, response.text
    assert (_count(env), calls['proposal']) == (0, 1)


def test_lost_preparation_confirmation_recovers_sealed_result_without_reproposal(objective_launch, monkeypatch):
    from core import employee_launch_preparation as adapter
    env, body, calls = objective_launch
    body['idempotency_key'] = 'committed-preparation-lost-response'
    original = adapter.operations.mark_status
    def lost_after_commit(record_id, status, **kwargs):
        result = original(record_id, status, **kwargs)
        return False if status == adapter.operations.SUCCEEDED else result
    monkeypatch.setattr(adapter.operations, 'mark_status', lost_after_commit)
    first = env['client'].post('/api/assignments/from-objective', json=body)
    assert first.status_code == 503, first.text
    assert (_count(env), calls['proposal']) == (0, 1)
    result = _post(env, body)
    assert result['launch_verification']['effect_scope'] == 'task_admission'
    assert (_count(env), calls['proposal']) == (1, 1)
