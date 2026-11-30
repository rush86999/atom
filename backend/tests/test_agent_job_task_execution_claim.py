"""The canonical waiting execution is part of the approval claim material."""
import pytest

from core.models import AgentExecution, AgentJob
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client


@pytest.mark.parametrize('change', ['workspace', 'tenant', 'owner', 'status'])
def test_execution_peer_change_before_resume_claim_prevents_dispatch(approval_world, monkeypatch, change):
    import core.agent_task_admission_resume as continuation
    state, calls = approval_world
    guard = continuation._guard
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        def raced(*args, **kwargs):
            claim = guard(*args, **kwargs)
            with state.SessionLocal() as db:
                row = db.get(AgentExecution, execution)
                if change == 'workspace': row.workspace_id = 'ws2'
                elif change == 'tenant': row.tenant_id = 't2'
                elif change == 'status': row.status = 'completed'
                else:
                    material = dict(row.metadata_json or {})
                    material['peer_owner_marker'] = 'peer-owned-execution'
                    row.metadata_json = material
                db.commit()
            return claim
        monkeypatch.setattr(continuation, '_guard', raced)
        result = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert result.status_code == 200, result.text
        assert not calls, 'a changed canonical execution is not covered by stale permission'
        with state.SessionLocal() as db:
            assert db.get(AgentJob, job_id).status == 'waiting'
            row = db.get(AgentExecution, execution)
            if change == 'workspace': assert row.workspace_id == 'ws2'
            elif change == 'tenant': assert row.tenant_id == 't2'
            elif change == 'status': assert row.status == 'completed'
            else: assert row.metadata_json['peer_owner_marker'] == 'peer-owned-execution'
