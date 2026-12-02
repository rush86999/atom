"""A reset ledger status cannot authorize another original proposal."""
from core.models import TaskOperationRecord
from tests.test_assignment_routes import route_env
from tests.test_employee_objective_launch_retry_probe import objective_launch, _post, _count


def test_reset_proposal_ledger_preserves_original_dispatch_refusal(objective_launch, monkeypatch):
    from core import assignment_launch_write_service as admission
    from core.employee_launch_preparation import KIND
    env, body, calls = objective_launch
    body['idempotency_key'] = 'original-dispatch-must-survive-reset'
    original = admission._material
    monkeypatch.setattr(admission, '_material', lambda *_args: None)
    first = env['client'].post('/api/assignments/from-objective', json=body)
    assert first.status_code == 409, first.text
    assert (_count(env), calls['proposal']) == (0, 1)
    monkeypatch.setattr(admission, '_material', original)
    with env['factory']() as db:
        row = db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_type == KIND).one()
        row.status = 'claimed'
        row.result_json = None
        db.commit()
    second = env['client'].post('/api/assignments/from-objective', json=body)
    observed = {'status': second.status_code, 'goal_runs': _count(env), 'proposal_calls': calls['proposal']}
    assert observed == {'status': 503, 'goal_runs': 0, 'proposal_calls': 1}, observed
    with env['factory']() as db:
        row = db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_type == KIND).one()
        assert row.status == 'claimed' and row.result_json is None


def test_fresh_employee_preparation_still_runs_once(objective_launch):
    env, body, calls = objective_launch
    body['idempotency_key'] = 'fresh-original-control'
    _post(env, body)
    assert (_count(env), calls['proposal']) == (1, 1)
