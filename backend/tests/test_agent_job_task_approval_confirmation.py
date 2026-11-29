"""Lost local confirmation preserves original identity and forbids repeats."""
import pytest

from core.models import AgentJob, AgentExecution
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client


@pytest.mark.parametrize('decision', ['approved', 'rejected'])
def test_lost_claim_or_terminal_confirmation_keeps_original_identity(approval_world, monkeypatch, decision):
    from api import agent_routes as routes
    state, calls = approval_world
    name = '_claim_waiting_job_for_resume' if decision == 'approved' else '_finish_waiting_job'
    original = getattr(routes, name)
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        def confirmation_lost(*args, **kwargs):
            assert original(*args, **kwargs)
            raise RuntimeError('Synthetic lost confirmation after real local commit')
        monkeypatch.setattr(routes, name, confirmation_lost)
        response = client.post('/api/agents/approvals/' + action_id, json={'decision': decision})
        assert response.status_code == 200 and not calls, response.text
        resume = response.json()['data']['resume']
        assert resume['status'] == 'resume_unverified', resume
        assert resume['job_id'] == job_id and resume['execution_id'] == execution, resume
        assert resume['do_not_repeat'] is True and resume['requires_reconciliation'] is True
        assert resume['error_class'] == 'RuntimeError'
        with state.SessionLocal() as db:
            assert db.get(AgentJob, job_id).status == ('running' if decision == 'approved' else 'failed')
            assert db.get(AgentExecution, execution).status == ('waiting' if decision == 'approved' else 'failed')
            assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
