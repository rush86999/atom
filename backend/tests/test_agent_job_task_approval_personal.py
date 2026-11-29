"""Personal Edition NULL scope stays compatible with its canonical default."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from core import autonomy_policy as policy
from core.models import User, AgentRegistry, AgentJob, AgentExecution, HITLAction, Tenant, Workspace
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client, _job_payload
from tests.test_agent_job_task_approval_recovery import _recovery_store


@pytest.mark.parametrize('mode', ['approved', 'rejected', 'startup', 'expired'])
def test_personal_raw_null_task_wait_keeps_its_canonical_scope(approval_world, monkeypatch, mode):
    import core.agent_task_admission_resume as continuation
    from core.information_wait import drain_accepted_information_waits
    state, calls = approval_world
    _recovery_store(monkeypatch, state)
    with state.SessionLocal() as db:
        db.add(Tenant(id='default', name='Personal', subdomain='personal'))
        db.add(Workspace(id='default', name='Personal', tenant_id='default'))
        actor = db.get(User, 'member-1')
        actor.tenant_id = actor.workspace_id = None
        actor.email = 'admin@example.com'
        agent = db.get(AgentRegistry, 'a1')
        agent.tenant_id = agent.workspace_id = None
        db.commit()
        db.refresh(actor)
        state.actors['member-1'] = actor
        policy.create_never_rule(db, 'member-1', name='Personal finance review',
            match={'domain': ['finance']}, tenant_id=None, workspace_id='default')
    resume = continuation.resume_task_admission
    async def lost_wake(*args, **kwargs):
        return {'handled': True, 'resumed': False}
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        if mode == 'startup':
            monkeypatch.setattr(continuation, 'resume_task_admission', lost_wake)
        if mode == 'expired':
            with state.SessionLocal() as db:
                job = db.get(AgentJob, job_id)
                payload = json.loads(job.result_summary)
                payload['deadline'] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
                job.result_summary = json.dumps(payload)
                db.commit()
        result = client.post('/api/agents/approvals/' + action_id,
            json={'decision': 'rejected' if mode == 'rejected' else 'approved'})
        assert result.status_code == (409 if mode == 'expired' else 200), result.text
        if mode == 'startup':
            monkeypatch.setattr(continuation, 'resume_task_admission', resume)
            recovered = asyncio.run(drain_accepted_information_waits())
            assert recovered['resumed'] == 1, recovered
        job, payload = _job_payload(state, job_id)
        expected = 'failed' if mode in ('rejected', 'expired') else 'success'
        assert job.status == expected, result.json()
        assert payload['execution_id'] == execution
        assert len(calls) == (1 if expected == 'success' else 0)
        with state.SessionLocal() as db:
            assert db.get(User, 'member-1').tenant_id is None
            assert db.get(AgentRegistry, 'a1').tenant_id is None
            assert db.get(AgentJob, job_id).tenant_id is None
            assert db.get(AgentExecution, execution).status == expected
