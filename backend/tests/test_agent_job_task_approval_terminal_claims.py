"""A rejected permission is not authority to overwrite a peer settlement."""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from core.models import AgentExecution, AgentJob, HITLAction
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client, _job_payload


@pytest.mark.parametrize('change', ['receipt', 'receipt_revision', 'job', 'execution'])
def test_rejection_cleanup_loses_to_changed_bound_material(approval_world, monkeypatch, change):
    from api import agent_routes as routes
    state, calls = approval_world
    finish = routes._finish_waiting_job
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        def raced(*args, **kwargs):
            with state.SessionLocal() as db:
                if change in ('receipt', 'receipt_revision'):
                    action = db.get(HITLAction, action_id)
                    params = dict(action.params)
                    params['execution_id' if change == 'receipt' else 'task_fingerprint'] = 'peer-execution' if change == 'receipt' else 'peer-fingerprint'
                    action.params = params
                elif change == 'job':
                    db.get(AgentJob, job_id).status = 'cancelled'
                else:
                    db.get(AgentExecution, execution).status = 'completed'
                db.commit()
            return finish(*args, **kwargs)
        monkeypatch.setattr(routes, '_finish_waiting_job', raced)
        result = client.post('/api/agents/approvals/' + action_id, json={'decision': 'rejected'})
        assert result.status_code == 200 and not calls, result.text
        with state.SessionLocal() as db:
            assert db.get(HITLAction, action_id).status == 'rejected'
            assert db.get(AgentJob, job_id).status == ('cancelled' if change == 'job' else 'waiting')
            assert db.get(AgentExecution, execution).status == ('completed' if change == 'execution' else 'waiting')
            if change == 'receipt':
                assert db.get(HITLAction, action_id).params['execution_id'] == 'peer-execution'
            if change == 'receipt_revision':
                assert db.get(HITLAction, action_id).params['task_fingerprint'] == 'peer-fingerprint'


@pytest.mark.parametrize('loser', ['agent_jobs', 'agent_executions'])
def test_terminal_job_execution_transaction_rolls_back_a_losing_write(approval_world, monkeypatch, loser):
    state, calls = approval_world
    execute = Session.execute
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        refused = []
        def losing(self, statement, *args, **kwargs):
            values = getattr(statement, '_values', None) or {}
            status = next((getattr(value, 'value', None) for key, value in values.items()
                if getattr(key, 'name', str(key)) == 'status'), None)
            if getattr(getattr(statement, 'table', None), 'name', None) == loser and status == 'failed':
                refused.append(True)
                return SimpleNamespace(rowcount=0)
            return execute(self, statement, *args, **kwargs)
        monkeypatch.setattr(Session, 'execute', losing)
        result = client.post('/api/agents/approvals/' + action_id, json={'decision': 'rejected'})
        assert result.status_code == 200 and not calls, result.text
        assert refused
        with state.SessionLocal() as db:
            assert db.get(HITLAction, action_id).status == 'rejected'
            assert db.get(AgentJob, job_id).status == db.get(AgentExecution, execution).status == 'waiting'
            assert not json.loads(db.get(AgentJob, job_id).result_summary).get('finished')
