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


def test_missing_original_dispatch_proof_cannot_certify_cached_plan(objective_launch, monkeypatch):
    from core import assignment_launch_write_service as admission
    from core.models import AuditLog
    env, body, calls = objective_launch
    body['idempotency_key'] = 'missing-original-dispatch-proof'
    original = admission._material
    monkeypatch.setattr(admission, '_material', lambda *_args: None)
    first = env['client'].post('/api/assignments/from-objective', json=body)
    assert first.status_code == 409, first.text
    monkeypatch.setattr(admission, '_material', original)
    with env['factory']() as db:
        marker = db.query(AuditLog).filter(AuditLog.action == 'employee_original_preparation_dispatch').one()
        db.delete(marker); db.commit()
    second = env['client'].post('/api/assignments/from-objective', json=body)
    assert second.status_code == 503, second.text
    assert (_count(env), calls['proposal']) == (0, 1)


def test_demotion_after_admission_cannot_use_stale_route_principal(objective_launch, monkeypatch):
    from core import employee_launch_preparation as adapter
    from core.models import User
    env, body, calls = objective_launch
    body['idempotency_key'] = 'fresh-principal-before-proposal'
    body['employee_id'] = 'member-1'
    original = adapter.operations.mark_status
    def demote(record_id, status, **kwargs):
        result = original(record_id, status, **kwargs)
        if status == adapter.operations.DISPATCHING and result:
            with env['factory']() as db:
                user = db.get(User, 'lead-1'); user.role = 'member'; db.commit()
        return result
    monkeypatch.setattr(adapter.operations, 'mark_status', demote)
    response = env['client'].post('/api/assignments/from-objective', json=body)
    assert response.status_code == 503, response.text
    assert (_count(env), calls['proposal']) == (0, 0)
