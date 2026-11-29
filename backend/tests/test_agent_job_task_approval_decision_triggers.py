"""A durable task decision must trigger its original work on every caller."""
import asyncio
import json

import pytest

from core.models import AgentJob, AgentExecution, HITLAction
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client


@pytest.mark.parametrize('surface,decision', [
    ('service', 'approved'), ('service', 'rejected'),
    ('governance', 'approved'), ('governance', 'rejected'), ('messaging', 'approved')])
def test_decided_task_reaches_original_job_from_existing_callers(approval_world, surface, decision):
    from core.intervention_service import intervention_service
    state, calls = approval_world
    if surface == 'governance':
        from api.agent_governance_routes import router
        state.app.include_router(router)
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        if surface == 'governance':
            verb = 'approve' if decision == 'approved' else 'reject'
            result = client.post('/api/agent-governance/' + verb + '/' + action_id + '?reason=reviewed')
            assert result.status_code == 200, result.text
        elif surface == 'service':
            result = asyncio.run(intervention_service.approve_intervention(action_id, 'member-1')
                if decision == 'approved' else intervention_service.reject_intervention(action_id, 'member-1', 'reviewed'))
            assert result['success'] is True, result
        else:
            from core.messaging_action_dispatcher import MessagingActionDispatcher
            async def decide_and_observe():
                with state.SessionLocal() as db:
                    result = await MessagingActionDispatcher(db).dispatch_action(
                        'controlled', 't1', 'member-1', 'intervention_approve:' + action_id, {})
                # A webhook acknowledges admission; its server event loop
                # remains alive while the registered job completes.
                for _ in range(100):
                    with state.SessionLocal() as db:
                        if db.get(AgentJob, job_id).status == 'success':
                            break
                    await asyncio.sleep(.01)
                return result
            result = asyncio.run(decide_and_observe())
            assert result['success'] is True, result
        with state.SessionLocal() as db:
            assert db.get(HITLAction, action_id).status == decision
            expected = 'success' if decision == 'approved' else 'failed'
            assert db.get(AgentJob, job_id).status == db.get(AgentExecution, execution).status == expected
            assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
        assert len(calls) == (1 if decision == 'approved' else 0)


def test_optional_failure_notice_cannot_strand_an_unverified_task(approval_world, monkeypatch):
    from core.generic_agent import GenericAgent
    from unittest.mock import AsyncMock
    state, calls = approval_world
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        monkeypatch.setattr(GenericAgent, 'execute', AsyncMock(side_effect=RuntimeError('controlled runtime fault')))
        state.notification.side_effect = ConnectionError('controlled notification outage')
        response = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert response.status_code == 200 and not calls, response.text
        with state.SessionLocal() as db:
            assert db.get(AgentJob, job_id).status == db.get(AgentExecution, execution).status == 'failed'
            assert json.loads(db.get(AgentJob, job_id).result_summary)['requires_reconciliation'] is True


def test_cancelling_the_approval_caller_does_not_cancel_owned_agent_work(approval_world, monkeypatch):
    import core.agent_task_admission_resume as continuation
    import core.generic_agent as generic
    state, calls = approval_world
    resume = continuation.resume_task_admission
    async def lost_wake(*args, **kwargs):
        return {'handled': True, 'resumed': False}
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        monkeypatch.setattr(continuation, 'resume_task_admission', lost_wake)
        assert client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'}).status_code == 200
        monkeypatch.setattr(continuation, 'resume_task_admission', resume)
        step = generic.GenericAgent._react_step
        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()
            starts = []
            async def blocked_step(*args, **kwargs):
                starts.append(True)
                entered.set()
                await release.wait()
                return await step(*args, **kwargs)
            monkeypatch.setattr(generic.GenericAgent, '_react_step', blocked_step)
            caller = asyncio.create_task(resume(action_id, approved=True,
                reviewer_id='member-1', bind=state.engine))
            await asyncio.wait_for(entered.wait(), timeout=5)
            caller.cancel()
            with pytest.raises(asyncio.CancelledError):
                await caller
            release.set()
            for _ in range(100):
                with state.SessionLocal() as db:
                    if db.get(AgentJob, job_id).status == 'success':
                        break
                await asyncio.sleep(0.01)
            with state.SessionLocal() as db:
                assert db.get(AgentJob, job_id).status == db.get(AgentExecution, execution).status == 'success'
            assert len(starts) == len(calls) == 1
        asyncio.run(scenario())
