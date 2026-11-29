"""Read-only original-job locator for a review owner's web recovery."""
from copy import deepcopy

import pytest

from core.models import AgentJob, AgentExecution, HITLAction, User
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client


def test_owner_queue_carries_only_the_original_opaque_job_locator(approval_world):
    state, calls = approval_world
    with _client(state) as client:
        job_id, execution_id, action_id = start_wait(client, state, calls)
        response = client.get('/api/agents/approvals/pending')
        assert response.status_code == 200, response.text
        row = next(row for row in response.json() if row['id'] == action_id)
        assert row['task_job'] == {'agent_id':'a1', 'job_id':job_id, 'execution_id':execution_id}
        with state.SessionLocal() as db:
            assert db.get(AgentJob, job_id).status == 'waiting'
            assert db.get(HITLAction, action_id).status == 'pending'
            assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
        assert not calls


@pytest.mark.parametrize('change', ['owner', 'job', 'execution'])
def test_queue_never_offers_a_foreign_or_changed_task_locator(approval_world, change):
    state, calls = approval_world
    with _client(state) as client:
        job_id, execution_id, action_id = start_wait(client, state, calls)
        with state.SessionLocal() as db:
            action = db.get(HITLAction, action_id)
            if change == 'owner':
                # The queue can review local peers; that does not grant job-read access.
                db.add(User(id='peer-owner', email='peer-owner@example.test', first_name='Peer', last_name='Owner', role='member',
                    status='active', is_active=True, tenant_id='t1', workspace_id='ws1'))
                action.user_id = 'peer-owner'
            else:
                snapshot = deepcopy(action.context_snapshot)
                snapshot['job_id' if change == 'job' else 'execution_id'] = 'unrelated-opaque-id'
                action.context_snapshot = snapshot
            db.commit()
        response = client.get('/api/agents/approvals/pending')
        assert response.status_code == 200, response.text
        row = next(row for row in response.json() if row['id'] == action_id)
        assert row.get('task_job') is None
        assert not calls
        with state.SessionLocal() as db:
            assert db.get(AgentJob, job_id).status == 'waiting'
            assert db.get(HITLAction, action_id).status == 'pending'
