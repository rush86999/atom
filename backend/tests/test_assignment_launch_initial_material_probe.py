"""Failure-first initial-plan readback probe; no work is dispatched."""
from copy import deepcopy
import pytest
from core.models import GoalRun
from tests.test_assignment_routes import route_env
from tests.test_assignment_launch_receipt_contract import _request, _stage_without_dispatch


@pytest.mark.parametrize('field', ['objective', 'authorized_actions'])
def test_changed_initial_plan_cannot_certify_original_admission(route_env, tmp_path, monkeypatch, field):
    body = _request(tmp_path)
    run_id = _stage_without_dispatch(route_env, body, monkeypatch)
    with route_env['factory']() as peer:
        row = peer.get(GoalRun, run_id)
        params = deepcopy(row.parameters)
        plan = params['task_lifecycle']['assignment']
        if field == 'objective':
            plan['objective'] = 'Peer changed the initial objective'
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
