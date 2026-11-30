"""Public web decisions acknowledge admission independently of model duration.

Controlled transport only. This mounted API test is not browser acceptance.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import threading

import pytest

from core.models import AgentExecution, AgentJob, HITLAction
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_job_task_approval_surfaces import _alias
from tests.test_agent_run_outcome_join_contract import real_env, _client


@pytest.mark.parametrize('surface', ['agent', 'alias'])
def test_web_decision_acknowledges_original_job_before_transport_finishes(
        approval_world, monkeypatch, surface):
    import core.generic_agent as generic
    state, calls = approval_world
    if surface == 'alias':
        _alias(state)
    with _client(state) as client:
        job_id, execution_id, action_id = start_wait(client, state, calls)
        entered, release = threading.Event(), threading.Event()
        step = generic.GenericAgent._react_step

        async def blocked(*args, **kwargs):
            entered.set()
            while not release.is_set():
                await asyncio.sleep(.01)
            return await step(*args, **kwargs)

        monkeypatch.setattr(generic.GenericAgent, '_react_step', blocked)
        with ThreadPoolExecutor(max_workers=1) as executor:
            decision = executor.submit(client.post,
                '/api/agents/approvals/' + action_id, json={'decision': 'approved'})
            try:
                assert entered.wait(10), 'controlled transport was not entered'
                with state.SessionLocal() as db:
                    assert db.get(HITLAction, action_id).status == 'approved'
                    assert db.get(AgentJob, job_id).status == 'running'
                assert not calls
                # The response must not depend on releasing a long-running
                # model. Completion here would be a false product claim.
                response = decision.result(timeout=1)
                assert response.status_code == 200, response.text
                payload = response.json()
                resume = (payload.get('data') or payload)['resume']
                assert resume['job_id'] == job_id
                assert resume['execution_id'] == execution_id
                assert resume['status'] == 'scheduled'
                assert resume['resumed'] is False
            finally:
                release.set()
                decision.result(timeout=10)
        for _ in range(200):
            with state.SessionLocal() as db:
                if db.get(AgentJob, job_id).status == 'success':
                    break
            threading.Event().wait(.01)
        with state.SessionLocal() as db:
            assert db.get(AgentJob, job_id).status == 'success'
            assert db.get(AgentExecution, execution_id).status == 'success'
            assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
        assert len(calls) == 1
