"""Both mounted approval aliases and non-executing lifecycle safety twins."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from core.models import AgentExecution, AgentJob, HITLAction, User, AgentRegistry
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client, _job_payload
from tests.test_agent_job_task_approval_recovery import _recovery_store


def _alias(state):
    from fastapi import FastAPI
    from api.approvals_routes import router
    # include_router is flattened on some FastAPI versions and composite on
    # others. Mount the selected consumer first instead of deleting routes.
    previous = state.app
    app = FastAPI()
    app.dependency_overrides.update(previous.dependency_overrides)
    app.include_router(router)
    app.include_router(previous.router)
    state.app = app


@pytest.mark.parametrize('decision', ['approved', 'rejected'])
def test_ui_approval_alias_continues_or_settles_the_same_task(approval_world, decision):
    state, calls = approval_world
    _alias(state)
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        result = client.post('/api/agents/approvals/' + action_id, json={'decision': decision})
        assert result.status_code == 200, result.text
        with state.SessionLocal() as db:
            assert db.get(HITLAction, action_id).status == decision
            assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
            expected = 'success' if decision == 'approved' else 'failed'
            assert db.get(AgentJob, job_id).status == db.get(AgentExecution, execution).status == expected
        assert len(calls) == (1 if decision == 'approved' else 0)


@pytest.mark.parametrize('change', ['pending', 'actor', 'reviewer', 'target', 'task', 'cancelled'])
def test_startup_task_permission_is_not_perpetual_authority(approval_world, monkeypatch, change):
    import core.agent_task_admission_resume as continuation
    from core.information_wait import drain_accepted_information_waits
    state, calls = approval_world
    _recovery_store(monkeypatch, state)
    with state.SessionLocal() as db:
        reviewer = User(id='task-reviewer', email='task-reviewer@example.com',
            first_name='Task', last_name='Reviewer', tenant_id='t1', workspace_id='ws1',
            role='workspace_admin', status='active', is_active=True)
        db.add(reviewer)
        db.commit()
        db.refresh(reviewer)
        state.actors['task-reviewer'] = reviewer
    resume = continuation.resume_task_admission
    async def lost_wake(*args, **kwargs):
        return {'handled': True, 'resumed': False}
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        if change != 'pending':
            monkeypatch.setattr(continuation, 'resume_task_admission', lost_wake)
            # A different, real supervisor supplies the review, so actor and
            # reviewer invalidation are independent current-authority checks.
            with _client(state, user_id='task-reviewer') as reviewer:
                result = reviewer.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
                assert result.status_code == 200, result.text
            monkeypatch.setattr(continuation, 'resume_task_admission', resume)
        with state.SessionLocal() as db:
            if change == 'actor': db.get(User, 'member-1').is_active = False
            elif change == 'reviewer': db.get(User, 'task-reviewer').is_active = False
            elif change == 'target': db.get(AgentRegistry, 'a1').enabled = False
            elif change == 'cancelled': db.get(AgentJob, job_id).status = 'cancelled'
            elif change == 'task':
                job = db.get(AgentJob, job_id)
                payload = json.loads(job.result_summary)
                payload['task_input_material'] += ' changed after human review'
                job.result_summary = json.dumps(payload)
            db.commit()
        result = asyncio.run(drain_accepted_information_waits(batch_size=1))
        assert result['resumed'] == 0 and not calls, result
        job, payload = _job_payload(state, job_id)
        assert job.status == ('cancelled' if change == 'cancelled' else 'waiting')
        assert payload['execution_id'] == execution


def test_waiting_execution_write_failure_cannot_certify_a_durable_pause(approval_world, monkeypatch):
    from core.generic_agent import GenericAgent
    state, calls = approval_world
    async def unavailable(*args, **kwargs):
        return False
    monkeypatch.setattr(GenericAgent, '_persist_execution_record', unavailable)
    with _client(state) as client:
        result = client.post('/api/agents/a1/run?operation_id=wait-store-unavailable',
            json={'parameters': {'sync': True, 'task_input': 'Analyse the finance accounting invoice records'}})
        assert result.status_code == 503, result.text
        assert not calls
        with state.SessionLocal() as db:
            job = db.query(AgentJob).one()
            assert job.status == 'failed'
            assert json.loads(job.result_summary)['requires_reconciliation'] is True
            assert db.query(AgentExecution).count() == 0


@pytest.mark.parametrize('alias', [False, True])
def test_task_deadline_refusal_has_the_task_type_on_both_surfaces(approval_world, alias):
    state, calls = approval_world
    if alias:
        _alias(state)
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        with state.SessionLocal() as db:
            job = db.get(AgentJob, job_id)
            payload = json.loads(job.result_summary)
            payload['deadline'] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            job.result_summary = json.dumps(payload)
            db.commit()
        response = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert response.status_code == 409 and not calls, response.text
        detail = response.json().get('detail', response.json())
        assert detail['error']['code'] == 'TASK_ADMISSION_EXPIRED', response.text
        with state.SessionLocal() as db:
            assert db.get(HITLAction, action_id).status == 'expired'
            assert db.get(AgentJob, job_id).status == db.get(AgentExecution, execution).status == 'failed'


@pytest.mark.parametrize('decision', ['approved', 'rejected'])
def test_durable_task_alias_reconciles_same_decision_without_rewriting_receipt(approval_world, decision):
    state, calls = approval_world
    _alias(state)
    with _client(state) as client:
        job_id, execution_id, action_id = start_wait(client, state, calls)
        first = client.post('/api/agents/approvals/' + action_id, json={'decision':decision})
        assert first.status_code == 200, first.text
        with state.SessionLocal() as db:
            action = db.get(HITLAction, action_id)
            original = (action.status, action.reviewed_at, action.reviewed_by)
        replay = client.post('/api/agents/approvals/' + action_id, json={'decision':decision})
        assert replay.status_code == 200, replay.text
        assert replay.json()['resume']['job_id'] == job_id
        with state.SessionLocal() as db:
            action = db.get(HITLAction, action_id)
            assert (action.status, action.reviewed_at, action.reviewed_by) == original
            assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
            assert db.get(AgentExecution, execution_id).status in ('success', 'failed')
        assert len(calls) == (1 if decision == 'approved' else 0)


@pytest.mark.parametrize('change', ['disabled', 'demoted', 'tenant', 'opposite'])
def test_durable_task_alias_replay_cannot_borrow_old_authority_or_change_decision(approval_world, change):
    state, calls = approval_world
    _alias(state)
    with _client(state) as client:
        job_id, execution_id, action_id = start_wait(client, state, calls)
        assert client.post('/api/agents/approvals/' + action_id, json={'decision':'approved'}).status_code == 200
        with state.SessionLocal() as db:
            action = db.get(HITLAction, action_id)
            original = (action.status, action.reviewed_at, action.reviewed_by)
            actor = db.get(User, 'member-1')
            if change == 'disabled': actor.is_active = False
            elif change == 'demoted': actor.role = 'member'
            elif change == 'tenant': actor.tenant_id = 't2'
            db.commit()
        replay = client.post('/api/agents/approvals/' + action_id,
            json={'decision':'rejected' if change == 'opposite' else 'approved'})
        assert replay.status_code in (400, 403, 404, 409), replay.text
        with state.SessionLocal() as db:
            action = db.get(HITLAction, action_id)
            assert (action.status, action.reviewed_at, action.reviewed_by) == original
            assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
            assert db.get(AgentJob, job_id).status == db.get(AgentExecution, execution_id).status == 'success'
        assert len(calls) == 1
