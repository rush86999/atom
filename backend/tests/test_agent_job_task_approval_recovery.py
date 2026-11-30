"""Durable permission decisions are typed triggers, never information answers."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from core.models import AgentExecution, AgentJob, HITLAction
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client, _job_payload


def _recovery_store(monkeypatch, state):
    import core.database as database
    monkeypatch.setattr(database, 'engine', state.engine)
    monkeypatch.setattr(database, 'SessionLocal', state.SessionLocal)


def test_startup_drain_recovers_task_permission_without_inventing_an_answer(approval_world, monkeypatch):
    import core.agent_task_admission_resume as continuation
    from core.information_wait import drain_accepted_information_waits
    state, calls = approval_world
    _recovery_store(monkeypatch, state)
    resume = continuation.resume_task_admission
    async def lost_wake(*args, **kwargs):
        return {'handled': True, 'resumed': False, 'reason': 'synthetic_wake_interruption'}
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        monkeypatch.setattr(continuation, 'resume_task_admission', lost_wake)
        decision = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert decision.status_code == 200 and not calls
        monkeypatch.setattr(continuation, 'resume_task_admission', resume)
        with state.SessionLocal() as db:
            action = db.get(HITLAction, action_id)
            assert not action.user_feedback
            assert not action.context_snapshot.get('correlation_id')
        recovered = asyncio.run(drain_accepted_information_waits(batch_size=1))
        assert recovered['resumed'] == 1, recovered
        job, payload = _job_payload(state, job_id)
        assert job.status == 'success' and payload['execution_id'] == execution
        assert len(calls) == 1
        assert asyncio.run(drain_accepted_information_waits(batch_size=1))['resumed'] == 0
        assert len(calls) == 1


def test_task_rejection_settles_original_waiting_job_and_execution(approval_world):
    state, calls = approval_world
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        result = client.post('/api/agents/approvals/' + action_id, json={'decision': 'rejected'})
        assert result.status_code == 200, result.text
        assert not calls
        with state.SessionLocal() as db:
            assert db.get(HITLAction, action_id).status == 'rejected'
            assert db.get(AgentJob, job_id).status == 'failed'
            assert db.get(AgentExecution, execution).status == 'failed'
            payload = json.loads(db.get(AgentJob, job_id).result_summary)
            assert payload['reason'] == 'task_admission_rejected'
            assert payload['requires_reconciliation'] is False


def test_late_task_permission_expires_before_the_decision_write(approval_world):
    state, calls = approval_world
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        with state.SessionLocal() as db:
            job = db.get(AgentJob, job_id)
            payload = json.loads(job.result_summary)
            payload['deadline'] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            job.result_summary = json.dumps(payload)
            db.commit()
        result = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert result.status_code == 409, result.text
        assert not calls
        with state.SessionLocal() as db:
            assert db.get(HITLAction, action_id).status == 'expired'
            assert db.get(AgentJob, job_id).status == 'failed'
            assert db.get(AgentExecution, execution).status == 'failed'


def test_dead_task_resume_claim_is_uncertain_and_never_redispatched(approval_world, monkeypatch):
    from api import agent_routes as routes
    from core.information_wait import drain_accepted_information_waits
    import core.execution_ownership as ownership
    state, calls = approval_world
    _recovery_store(monkeypatch, state)
    async def interrupted(*args, **kwargs):
        raise RuntimeError('Synthetic process interruption after claim')
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        monkeypatch.setattr(routes, 'execute_agent_task', interrupted)
        result = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert result.status_code == 200 and not calls
        assert _job_payload(state, job_id)[0].status == 'running'
        monkeypatch.setattr(ownership, 'owner_liveness', lambda *args: ('dead', {'verified': True}))
        recovered = asyncio.run(drain_accepted_information_waits(batch_size=1))
        assert recovered['uncertain'] == 1, recovered
        job, payload = _job_payload(state, job_id)
        assert job.status == 'failed' and payload['requires_reconciliation'] is True
        assert payload['outcome'] == 'uncertain' and payload['execution_id'] == execution
        with state.SessionLocal() as db:
            assert db.get(AgentExecution, execution).status == 'failed'
        assert asyncio.run(drain_accepted_information_waits(batch_size=1))['resumed'] == 0
        assert not calls
