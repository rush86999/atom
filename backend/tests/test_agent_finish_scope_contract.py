"""Late uncertain completion must preserve a relocated execution peer."""
import json
import pytest
from core.models import AgentJob, AgentExecution
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport, _complete

@pytest.mark.parametrize('expired', [False, True])
@pytest.mark.parametrize('field,value', [('tenant_id','foreign-tenant'), ('workspace_id','foreign-workspace')])
def test_uncertain_finish_preserves_relocated_execution(real_env, monkeypatch, field, value, expired):
    from api.agent_routes import _finish_job
    data, calls, _ = _complete(real_env, monkeypatch)
    with real_env.SessionLocal() as db:
        job = db.get(AgentJob, data['job_id'])
        job.status = 'running'
        execution = db.get(AgentExecution, data['execution_id'])
        execution.status = 'running'
        setattr(execution, field, value)
        db.commit()
        before = {key:getattr(execution,key) for key in ('tenant_id','workspace_id','status','metadata_json','error_message','completed_at')}
        before_job = job.result_summary
    outcome = {'job_status':'failed', 'outcome':'uncertain', 'reason':'execution_uncertain',
               'next_action':'reconcile', 'requires_reconciliation':True}
    if expired:
        monkeypatch.setattr('api.agent_routes._deadline_passed', lambda payload: True)
        outcome.update(job_status='waiting', requires_reconciliation=False,
                       wait_receipt={'hitl_action_id':'synthetic-expired-action'})
    result = _finish_job(data['job_id'], outcome, real_env.engine,
                         execution_id=data['execution_id'], agent_id='a1')
    with real_env.SessionLocal() as db:
        execution = db.get(AgentExecution, data['execution_id'])
        after = {key:getattr(execution,key) for key in before}
        assert after == before
        assert db.get(AgentJob, data['job_id']).result_summary == before_job
    assert result is None
    assert len(calls) == 1

@pytest.mark.parametrize('expired', [False, True])
def test_uncertain_finish_accepts_original_admitted_scope(real_env, monkeypatch, expired):
    from api.agent_routes import _finish_job
    data, calls, _ = _complete(real_env, monkeypatch)
    with real_env.SessionLocal() as db:
        db.get(AgentJob, data['job_id']).status = 'running'
        db.get(AgentExecution, data['execution_id']).status = 'waiting' if expired else 'running'
        db.commit()
    outcome = {'job_status':'failed', 'outcome':'uncertain', 'reason':'execution_uncertain',
               'next_action':'reconcile', 'requires_reconciliation':True}
    if expired:
        monkeypatch.setattr('api.agent_routes._deadline_passed', lambda payload: True)
        outcome.update(job_status='waiting', requires_reconciliation=False,
                       wait_receipt={'hitl_action_id':'synthetic-expired-action'})
    result = _finish_job(data['job_id'], outcome, real_env.engine,
                        execution_id=data['execution_id'], agent_id='a1')
    assert result == 'failed'
    with real_env.SessionLocal() as db:
        execution = db.get(AgentExecution, data['execution_id'])
        assert execution.status == 'failed'
        if expired:
            assert 'deadline' in execution.error_message.lower()
        else:
            assert execution.metadata_json['outcome_uncertainty']['do_not_repeat'] is True
    assert len(calls) == 1

@pytest.mark.parametrize('corruption', ['missing_receipt', 'changed_scope', 'missing_operation'])
def test_uncertain_finish_refuses_changed_admission_material(real_env, monkeypatch, corruption):
    import copy
    from core.models import AuditLog
    from api.agent_routes import _finish_job
    data, calls, _ = _complete(real_env, monkeypatch)
    with real_env.SessionLocal() as db:
        job = db.get(AgentJob, data['job_id']); job.status='running'
        execution = db.get(AgentExecution, data['execution_id']); execution.status='running'
        payload=json.loads(job.result_summary)
        if corruption=='missing_receipt':
            receipt=db.get(AuditLog, payload['operation_id']); assert receipt is not None
            db.delete(receipt)
        elif corruption=='changed_scope':
            payload['execution_scope']['workspace_id']='different-workspace'
            job.result_summary=json.dumps(payload,sort_keys=True)
        else:
            payload.pop('operation_id'); job.result_summary=json.dumps(payload,sort_keys=True)
        db.commit()
        before=copy.deepcopy(execution.metadata_json); summary=job.result_summary
    result=_finish_job(data['job_id'], {'job_status':'failed','outcome':'uncertain',
        'reason':'execution_uncertain','next_action':'reconcile','requires_reconciliation':True},
        real_env.engine,execution_id=data['execution_id'],agent_id='a1')
    assert result is None
    with real_env.SessionLocal() as db:
        execution=db.get(AgentExecution,data['execution_id'])
        assert execution.status=='running' and execution.metadata_json==before
        assert db.get(AgentJob,data['job_id']).result_summary==summary
    assert len(calls)==1
