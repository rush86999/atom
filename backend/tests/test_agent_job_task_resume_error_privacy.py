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
