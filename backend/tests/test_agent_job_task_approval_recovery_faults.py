"""Lost finalization stays non-success without leaving a dead job running."""
import asyncio
import json

from core.models import AgentExecution, AgentJob
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client, _job_payload
from tests.test_agent_job_task_approval_recovery import _recovery_store


def test_dead_claim_with_terminal_execution_reconciles_without_changing_its_result(approval_world, monkeypatch):
    from api import agent_routes as routes
    import core.execution_ownership as ownership
    from core.information_wait import drain_accepted_information_waits
    state, calls = approval_world
    _recovery_store(monkeypatch, state)
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        monkeypatch.setattr(routes, '_finish_job', lambda *args, **kwargs: None)
        result = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert result.status_code == 200 and len(calls) == 1, result.text
        with state.SessionLocal() as db:
            assert db.get(AgentJob, job_id).status == 'running'
            assert db.get(AgentExecution, execution).status == 'success'
        monkeypatch.setattr(ownership, 'owner_liveness', lambda *args: ('dead', {'verified': True}))
        recovered = asyncio.run(drain_accepted_information_waits())
        assert recovered['uncertain'] == 1, recovered
        job, payload = _job_payload(state, job_id)
        assert job.status == 'failed' and payload['requires_reconciliation'] is True
        assert payload['outcome'] == 'uncertain'
        with state.SessionLocal() as db:
            # A terminal execution alone is not proof of the caller's final
            # outcome, but its recorded output is retained for reconciliation.
            assert db.get(AgentExecution, execution).status == 'success'
            assert db.get(AgentExecution, execution).output_summary == 'Reviewed task complete'
        assert asyncio.run(drain_accepted_information_waits())['resumed'] == 0
        assert len(calls) == 1


def test_owner_change_after_liveness_read_rolls_back_the_job_cleanup(approval_world, monkeypatch):
    from api import agent_routes as routes
    import core.execution_ownership as ownership
    from core.information_wait import drain_accepted_information_waits
    state, calls = approval_world
    _recovery_store(monkeypatch, state)
    async def interrupted(*args, **kwargs):
        raise RuntimeError('Synthetic interruption after claim')
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        monkeypatch.setattr(routes, 'execute_agent_task', interrupted)
        assert client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'}).status_code == 200
        def peer_claimed(*args):
            with state.SessionLocal() as db:
                row = db.get(AgentExecution, execution)
                material = dict(row.metadata_json or {})
                material['peer_owner_marker'] = 'successor-won'
                row.metadata_json = material
                db.commit()
            return 'dead', {'verified': True}
        monkeypatch.setattr(ownership, 'owner_liveness', peer_claimed)
        recovered = asyncio.run(drain_accepted_information_waits())
        assert recovered['uncertain'] == 0 and not calls, recovered
        assert recovered['details'][0]['reason'] == 'execution_changed_concurrently', recovered
        job, payload = _job_payload(state, job_id)
        assert job.status == 'running' and payload['execution_id'] == execution
        with state.SessionLocal() as db:
            row = db.get(AgentExecution, execution)
            assert row.status == 'waiting' and row.metadata_json['peer_owner_marker'] == 'successor-won'
