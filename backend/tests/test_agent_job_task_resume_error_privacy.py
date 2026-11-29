"""Unexpected admitted runtime errors are private and never retry permission."""
import json
from unittest.mock import AsyncMock

from core.models import AgentJob, AgentExecution
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client


def test_unexpected_approved_runtime_error_is_uncertain_and_private(approval_world, monkeypatch, caplog):
    from core.generic_agent import GenericAgent
    state, calls = approval_world
    marker = 'synthetic-private-task-material'
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        monkeypatch.setattr(GenericAgent, 'execute', AsyncMock(side_effect=RuntimeError(marker)))
        caplog.clear()
        result = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert result.status_code == 200 and not calls, result.text
        assert marker not in result.text
        assert marker not in caplog.text
        resume = result.json()['data']['resume']
        assert resume['job_id'] == job_id and resume['execution_id'] == execution
        assert resume['do_not_repeat'] is True
        assert resume['outcome']['requires_reconciliation'] is True
        with state.SessionLocal() as db:
            job, row = db.get(AgentJob, job_id), db.get(AgentExecution, execution)
            payload = json.loads(job.result_summary)
            assert job.status == row.status == 'failed'
            assert payload['outcome'] == 'uncertain' and payload['requires_reconciliation'] is True
            assert row.metadata_json['outcome_uncertainty']['job_id'] == job_id
            assert marker not in json.dumps(row.metadata_json)


def test_pending_task_diagnostics_do_not_echo_private_instructions(approval_world, caplog):
    import logging
    from tests.test_agent_job_task_approval_continuation import TASK
    state, calls = approval_world
    marker = 'synthetic-private-input-marker'
    full_input = marker + ' ' + TASK
    caplog.set_level(logging.DEBUG, logger='api.agent_routes')
    caplog.set_level(logging.DEBUG, logger='core.generic_agent')
    with _client(state) as client:
        caplog.clear()
        job_id, execution, action_id = start_wait(client, state, calls,
            {'sync': True, 'task_input': full_input})
        with state.SessionLocal() as db:
            assert db.get(AgentJob, job_id).status == 'waiting'
            assert json.loads(db.get(AgentJob, job_id).result_summary)['task_input_material'] == full_input
        assert not calls
        assert marker not in caplog.text


def test_approved_full_instructions_reach_real_loop_without_log_echo(approval_world, monkeypatch, caplog):
    import logging
    from core.generic_agent import GenericAgent
    from tests.test_agent_job_task_approval_continuation import TASK
    state, calls = approval_world
    marker = 'synthetic-private-input-marker'
    full_input = marker + ' ' + TASK
    step = GenericAgent._react_step
    observed = []
    async def capture_input(self, task_input, *args, **kwargs):
        observed.append(task_input)
        return await step(self, task_input, *args, **kwargs)
    monkeypatch.setattr(GenericAgent, '_react_step', capture_input)
    caplog.set_level(logging.DEBUG, logger='api.agent_routes')
    caplog.set_level(logging.DEBUG, logger='core.generic_agent')
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls,
            {'sync': True, 'task_input': full_input})
        caplog.clear()
        response = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert response.status_code == 200, response.text
        assert observed == [full_input] and len(calls) == 1
        with state.SessionLocal() as db:
            assert db.get(AgentJob, job_id).status == db.get(AgentExecution, execution).status == 'success'
            assert json.loads(db.get(AgentJob, job_id).result_summary)['task_input_material'] == full_input
        assert marker not in caplog.text


def test_real_model_step_failure_has_private_safe_diagnostics_and_output(approval_world, monkeypatch, caplog):
    import logging
    from core.generic_agent import GenericAgent
    state, calls = approval_world
    marker = 'synthetic-private-provider-marker'
    attempts = []
    async def fail_step(self, task_input, *args, **kwargs):
        attempts.append(task_input)
        raise RuntimeError(marker + ' (SQL parameter=controlled-private-value)')
    monkeypatch.setattr(GenericAgent, '_react_step', fail_step)
    caplog.set_level(logging.DEBUG, logger='api.agent_routes')
    caplog.set_level(logging.DEBUG, logger='core.generic_agent')
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        caplog.clear()
        response = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert response.status_code == 200 and len(attempts) == 1 and not calls, response.text
        assert marker not in response.text
        assert marker not in caplog.text
        with state.SessionLocal() as db:
            job, row = db.get(AgentJob, job_id), db.get(AgentExecution, execution)
            assert job.status == row.status == 'failed'
            assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
            assert marker not in (row.output_summary or '')
            assert marker not in (row.error_message or '')
            assert marker not in json.dumps(row.metadata_json)
            assert marker not in job.result_summary
        resume = response.json()['data']['resume']
        assert resume['job_id'] == job_id and resume['execution_id'] == execution
        assert resume['do_not_repeat'] is True


def test_optional_governance_sql_failure_keeps_business_result_and_private_diagnostics(approval_world, monkeypatch, caplog):
    import logging
    from sqlalchemy.exc import OperationalError
    import core.generic_agent as generic
    state, calls = approval_world
    marker = 'synthetic-private-governance-marker'
    fault = OperationalError('UPDATE controlled_task SET business_value=:value',
        {'business_value': marker}, RuntimeError(marker))
    monkeypatch.setattr(generic.AgentGovernanceService, 'record_outcome',
        AsyncMock(side_effect=fault))
    caplog.set_level(logging.DEBUG, logger='core.generic_agent')
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        caplog.clear()
        response = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert response.status_code == 200 and len(calls) == 1, response.text
        with state.SessionLocal() as db:
            assert db.get(AgentJob, job_id).status == db.get(AgentExecution, execution).status == 'success'
        assert marker not in response.text
        assert marker not in caplog.text
        assert 'OperationalError' in caplog.text
