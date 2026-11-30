"""Old pre-work waits reserved a canonical id but omitted its execution row."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from core.models import AgentJob, AgentExecution, HITLAction, AuditLog
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client, _job_payload
from tests.test_agent_job_task_approval_recovery import _recovery_store


@pytest.mark.parametrize('mode', ['approved', 'rejected', 'expired', 'startup'])
def test_legacy_wait_materializes_only_its_original_reserved_execution(approval_world, monkeypatch, mode):
    import core.generic_agent as generic
    import core.agent_task_admission_resume as continuation
    from core.information_wait import drain_accepted_information_waits
    state, calls = approval_world
    _recovery_store(monkeypatch, state)
    step = generic.GenericAgent._react_step
    resume = continuation.resume_task_admission
    async def lost_wake(*args, **kwargs):
        return {'handled': True, 'resumed': False}
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        with state.SessionLocal() as db:
            # Recreate the real old producer shape. No work has dispatched.
            db.delete(db.get(AgentExecution, execution))
            if mode == 'expired':
                job = db.get(AgentJob, job_id)
                payload = json.loads(job.result_summary)
                payload['deadline'] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
                job.result_summary = json.dumps(payload)
            db.commit()
        async def guarded_step(*args, **kwargs):
            with state.SessionLocal() as db:
                row = db.get(AgentExecution, execution)
                assert row is not None and row.status == 'waiting'
                assert row.metadata_json.get('reconstructed_prework_wait') is True
            return await step(*args, **kwargs)
        monkeypatch.setattr(generic.GenericAgent, '_react_step', guarded_step)
        if mode == 'startup':
            monkeypatch.setattr(continuation, 'resume_task_admission', lost_wake)
        response = client.post('/api/agents/approvals/' + action_id,
            json={'decision': 'rejected' if mode == 'rejected' else 'approved'})
        assert response.status_code == (409 if mode == 'expired' else 200), response.text
        if mode == 'startup':
            monkeypatch.setattr(continuation, 'resume_task_admission', resume)
            result = asyncio.run(drain_accepted_information_waits())
            assert result['resumed'] == 1, result
        with state.SessionLocal() as db:
            assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
            assert db.query(HITLAction).count() == 1
            expected = 'failed' if mode in ('rejected', 'expired') else 'success'
            assert db.get(AgentJob, job_id).status == db.get(AgentExecution, execution).status == expected
        assert len(calls) == (0 if mode in ('rejected', 'expired') else 1)


def test_missing_legacy_admission_receipt_cannot_reconstruct_an_execution(approval_world, monkeypatch):
    from core.information_wait import drain_accepted_information_waits
    import core.agent_task_admission_resume as continuation
    state, calls = approval_world
    _recovery_store(monkeypatch, state)
    resume = continuation.resume_task_admission
    async def lost_wake(*args, **kwargs):
        return {'handled': True, 'resumed': False}
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        monkeypatch.setattr(continuation, 'resume_task_admission', lost_wake)
        assert client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'}).status_code == 200
        monkeypatch.setattr(continuation, 'resume_task_admission', resume)
        with state.SessionLocal() as db:
            job = db.get(AgentJob, job_id)
            db.delete(db.get(AgentExecution, execution))
            db.delete(db.get(AuditLog, json.loads(job.result_summary)['operation_id']))
            db.commit()
        result = asyncio.run(drain_accepted_information_waits())
        assert result['resumed'] == 0 and not calls, result
        with state.SessionLocal() as db:
            assert db.get(AgentExecution, execution) is None
            assert db.get(AgentJob, job_id).status == 'waiting'
