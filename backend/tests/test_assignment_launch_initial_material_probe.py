"""Failure-first initial-plan readback probe; no work is dispatched."""
from copy import deepcopy
import pytest
from core.models import GoalRun
from tests.test_assignment_routes import route_env
from tests.test_assignment_launch_receipt_contract import _request, _stage_without_dispatch


@pytest.mark.parametrize('field', ['objective', 'authorized_actions', 'task_version'])
def test_changed_initial_plan_cannot_certify_original_admission(route_env, tmp_path, monkeypatch, field):
    body = _request(tmp_path)
    run_id = _stage_without_dispatch(route_env, body, monkeypatch)
    with route_env['factory']() as peer:
        row = peer.get(GoalRun, run_id)
        params = deepcopy(row.parameters)
        plan = params['task_lifecycle']['assignment']
        if field == 'objective':
            plan['objective'] = 'Peer changed the initial objective'
        elif field == 'task_version':
            params['task_lifecycle']['task_version'] = 2
        else:
            plan['authorized_actions'] = list(plan.get('authorized_actions') or []) + ['outbound']
        row.parameters = params
        peer.commit()
        frozen = deepcopy(params)
    response = route_env['client'].post('/api/assignments/reconcile-launch', json=body)
    assert response.status_code == 503, response.text
    with route_env['factory']() as peer:
        assert peer.get(GoalRun, run_id).parameters == frozen
        assert peer.query(GoalRun).count() == 1
    assert route_env['calls']['send'] == 0


def test_corrupted_initial_material_cannot_be_blessed_by_lifecycle_writer(route_env, tmp_path, monkeypatch):
    from tests.test_assignment_launch_receipt_contract import _fresh_executor
    from core.task_lifecycle import TaskLifecycleConcurrencyError
    run_id = _stage_without_dispatch(route_env, _request(tmp_path), monkeypatch)
    with route_env['factory']() as peer:
        row = peer.get(GoalRun, run_id); params = deepcopy(row.parameters)
        params['task_lifecycle']['assignment']['objective'] = 'Unsealed peer objective'
        row.parameters = params; peer.commit()
    lifecycle = _fresh_executor().lifecycle
    with pytest.raises(TaskLifecycleConcurrencyError):
        lifecycle.put_assignment(run_id, deepcopy(params['task_lifecycle']['assignment']))
    with route_env['factory']() as peer:
        assert peer.get(GoalRun, run_id).parameters == params


def test_peer_edit_between_seal_and_write_is_preserved(route_env, tmp_path, monkeypatch):
    from tests.test_assignment_launch_receipt_contract import _fresh_executor
    from core.task_lifecycle import TaskLifecycleConcurrencyError
    from core import assignment_launch_write_service as launches
    run_id = _stage_without_dispatch(route_env, _request(tmp_path), monkeypatch)
    lifecycle = _fresh_executor().lifecycle
    original = deepcopy(lifecycle.get_assignment(run_id))
    seal = launches.original_task_progress_seal
    changed = {}
    def competing(*args):
        result = seal(*args)
        if not changed:
            with route_env['factory']() as peer:
                row = peer.get(GoalRun, run_id); params = deepcopy(row.parameters)
                params['task_lifecycle']['assignment']['objective'] = 'Concurrent peer wins'
                row.parameters = params; peer.commit(); changed['params'] = params
        return result
    monkeypatch.setattr(launches, 'original_task_progress_seal', competing)
    with pytest.raises(TaskLifecycleConcurrencyError):
        lifecycle.put_assignment(run_id, original)
    with route_env['factory']() as peer:
        assert peer.get(GoalRun, run_id).parameters == changed['params']
