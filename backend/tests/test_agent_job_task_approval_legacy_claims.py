"""Legacy row restoration is owned by the same transaction as its job claim."""
import json
from copy import deepcopy
from types import SimpleNamespace

from sqlalchemy.orm import Session

from core.models import AgentExecution, AgentJob, HITLAction
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client


def test_losing_legacy_job_claim_rolls_back_restoration_and_replay_uses_same_id(approval_world, monkeypatch):
    state, calls = approval_world
    execute = Session.execute
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        with state.SessionLocal() as db:
            db.delete(db.get(AgentExecution, execution))
            db.commit()
        missed = []
        def losing(self, statement, *args, **kwargs):
            values = getattr(statement, '_values', None) or {}
            status = next((getattr(value, 'value', None) for key, value in values.items()
                if getattr(key, 'name', str(key)) == 'status'), None)
            if getattr(getattr(statement, 'table', None), 'name', None) == 'agent_jobs' and status == 'running':
                missed.append(True)
                return SimpleNamespace(rowcount=0)
            return execute(self, statement, *args, **kwargs)
        monkeypatch.setattr(Session, 'execute', losing)
        result = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert result.status_code == 200 and missed and not calls, result.text
        with state.SessionLocal() as db:
            assert db.get(AgentJob, job_id).status == 'waiting'
            assert db.get(HITLAction, action_id).status == 'approved'
            assert db.get(AgentExecution, execution) is None
        monkeypatch.setattr(Session, 'execute', execute)
        again = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert again.status_code == 200 and len(calls) == 1, again.text
        with state.SessionLocal() as db:
            assert db.query(AgentExecution).one().id == execution
            assert db.get(AgentJob, job_id).status == 'success'


def test_peer_execution_insert_wins_over_legacy_restoration(approval_world, monkeypatch):
    import core.agent_task_admission_resume as continuation
    state, calls = approval_world
    guard = continuation._guard
    peer_material = []
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        with state.SessionLocal() as db:
            db.delete(db.get(AgentExecution, execution))
            db.commit()
        def peer_inserted(*args, **kwargs):
            claim = guard(*args, **kwargs)
            with state.SessionLocal() as db:
                peer = AgentExecution(id=execution, agent_id='a1', tenant_id='t1',
                    workspace_id='ws1', status='waiting', metadata_json={'peer_marker': 'preserve'})
                db.add(peer)
                db.commit()
                db.refresh(peer)  # Includes the production owner-stamp hook.
                peer_material.append(deepcopy(peer.metadata_json))
            return claim
        monkeypatch.setattr(continuation, '_guard', peer_inserted)
        result = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert result.status_code == 200 and not calls, result.text
        with state.SessionLocal() as db:
            row = db.query(AgentExecution).one()
            assert row.id == execution and row.metadata_json == peer_material[0]
            assert db.get(AgentJob, job_id).status == 'waiting'


def test_missing_execution_after_an_owned_claim_is_not_reconstruction_permission(approval_world, monkeypatch):
    import core.agent_task_admission_resume as continuation
    from core.information_wait import drain_accepted_information_waits
    from tests.test_agent_job_task_approval_recovery import _recovery_store
    import asyncio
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
            db.delete(db.get(AgentExecution, execution))
            job = db.get(AgentJob, job_id)
            payload = json.loads(job.result_summary)
            payload['resume_claim'] = {'action_id': action_id, 'execution_id': execution}
            job.status = 'running'
            job.result_summary = json.dumps(payload)
            db.commit()
        recovered = asyncio.run(drain_accepted_information_waits())
        assert recovered['resumed'] == 0 and not calls, recovered
        assert recovered['details'][0]['reason'] == 'execution_missing_after_claim'
        with state.SessionLocal() as db:
            assert db.get(AgentExecution, execution) is None
            assert db.get(AgentJob, job_id).status == 'running'
