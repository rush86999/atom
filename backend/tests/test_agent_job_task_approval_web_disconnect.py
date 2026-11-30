"""Mounted decision caller loss cannot cancel registered original work.

Controlled transport and response-send fault; no real model or account.
"""
import asyncio

import httpx
import pytest

from core.models import AgentExecution, AgentJob
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_job_task_approval_surfaces import _alias
from tests.test_agent_run_outcome_join_contract import real_env, _client


@pytest.mark.parametrize('surface', ['agent', 'alias'])
def test_disconnected_public_decision_cannot_cancel_the_original_job(approval_world, monkeypatch, surface):
    import core.generic_agent as generic
    state, calls = approval_world
    if surface == 'alias':
        _alias(state)
    with _client(state) as initial:
        job_id, execution_id, action_id = start_wait(initial, state, calls)
    step = generic.GenericAgent._react_step

    async def scenario():
        response_held, release, entered = asyncio.Event(), asyncio.Event(), asyncio.Event()
        async def blocked(*args, **kwargs):
            entered.set()
            await release.wait()
            return await step(*args, **kwargs)
        monkeypatch.setattr(generic.GenericAgent, '_react_step', blocked)
        async def lose_response(scope, receive, send):
            async def held_send(message):
                if scope.get('method') == 'POST' and message['type'] == 'http.response.start':
                    response_held.set()
                    await asyncio.Event().wait()
                await send(message)
            await state.app(scope, receive, held_send)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=lose_response), base_url='http://testserver') as caller:
            decision = asyncio.create_task(caller.post('/api/agents/approvals/' + action_id, json={'decision':'approved'}))
            await asyncio.wait_for(response_held.wait(), 10)
            await asyncio.wait_for(entered.wait(), 10)
            assert not calls
            decision.cancel()
            with pytest.raises(asyncio.CancelledError):
                await decision
            release.set()
            for _ in range(200):
                with state.SessionLocal() as db:
                    if db.get(AgentJob, job_id).status == 'success':
                        break
                await asyncio.sleep(.01)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=state.app), base_url='http://testserver') as fresh:
            outcome = await fresh.get(f'/api/agents/a1/jobs/{job_id}')
            assert outcome.status_code == 200, outcome.text
            assert outcome.json()['data']['job_status'] == 'success'
            replay = await fresh.post('/api/agents/approvals/' + action_id, json={'decision':'approved'})
            assert replay.status_code == 200, replay.text
        with state.SessionLocal() as db:
            assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
            assert db.get(AgentExecution, execution_id).status == 'success'
        assert len(calls) == 1
    asyncio.run(scenario())
