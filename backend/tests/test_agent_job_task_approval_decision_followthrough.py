"""Remaining durable task decision/cancellation consumer boundaries."""
import asyncio
import json
import pytest
from core.models import AgentJob, AgentExecution, HITLAction
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client


def test_shared_task_service_replay_retains_original_receipt(approval_world):
    from core.intervention_service import intervention_service
    state, calls = approval_world
    with _client(state) as client:
        job_id, execution_id, action_id = start_wait(client, state, calls)
        first = asyncio.run(intervention_service.approve_intervention(action_id, 'member-1'))
        assert first['success'] is True
        with state.SessionLocal() as db:
            row = db.get(HITLAction, action_id)
            original = (row.reviewed_by, row.reviewed_at, row.context_snapshot)
        replay = asyncio.run(intervention_service.approve_intervention(action_id, 'member-1'))
        assert replay['success'] is True, replay
        assert replay['resume']['job_id'] == job_id
        assert replay['resume']['execution_id'] == execution_id
        assert replay['resume']['job_status'] == 'success'
        with state.SessionLocal() as db:
            row = db.get(HITLAction, action_id)
            assert (row.reviewed_by, row.reviewed_at, row.context_snapshot) == original
            assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
        assert len(calls) == 1


def test_messaging_task_decision_acknowledges_before_transport_finishes(approval_world, monkeypatch):
    import core.generic_agent as generic
    from core.messaging_action_dispatcher import MessagingActionDispatcher
    state, calls = approval_world
    with _client(state) as client:
        job_id, execution_id, action_id = start_wait(client, state, calls)
        step = generic.GenericAgent._react_step
        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()
            async def blocked(*args, **kwargs):
                entered.set()
                await release.wait()
                return await step(*args, **kwargs)
            monkeypatch.setattr(generic.GenericAgent, '_react_step', blocked)
            with state.SessionLocal() as db:
                decision = asyncio.create_task(MessagingActionDispatcher(db).dispatch_action(
                    'controlled', 't1', 'member-1', 'intervention_approve:' + action_id, {}))
                await asyncio.wait_for(entered.wait(), 5)
                try:
                    result = await asyncio.wait_for(asyncio.shield(decision), .25)
                    assert result['success'] is True
                    assert not calls
                    with state.SessionLocal() as read:
                        assert read.get(AgentJob, job_id).status == 'running'
                finally:
                    release.set()
                    await decision
            for _ in range(100):
                with state.SessionLocal() as read:
                    if read.get(AgentJob, job_id).status == 'success':
                        break
                await asyncio.sleep(.01)
            with state.SessionLocal() as read:
                assert read.get(AgentJob, job_id).status == read.get(AgentExecution, execution_id).status == 'success'
            assert len(calls) == 1
        asyncio.run(scenario())


@pytest.mark.parametrize('receipt_failure', [False, True])
def test_explicit_stop_settles_original_registered_task(approval_world, monkeypatch, receipt_failure):
    import core.agent_task_admission_resume as continuation
    import core.generic_agent as generic
    from core.agent_decision_write_service import stop_agent
    from core.models import User
    state, calls = approval_world
    resume = continuation.resume_task_admission
    settlement_refusals = []
    settle = continuation.settle_cancelled_task_admissions
    def capture_settlement(db, tasks):
        try:
            return settle(db, tasks)
        except continuation.AdmissionResumeRefused as exc:
            settlement_refusals.append(str(exc))
            raise
    monkeypatch.setattr(continuation, 'settle_cancelled_task_admissions', capture_settlement)
    async def lost_wake(*args, **kwargs):
        return {'handled': True, 'resumed': False}
    with _client(state) as client:
        job_id, execution_id, action_id = start_wait(client, state, calls)
        monkeypatch.setattr(continuation, 'resume_task_admission', lost_wake)
        assert client.post('/api/agents/approvals/' + action_id, json={'decision':'approved'}).status_code == 200
        monkeypatch.setattr(continuation, 'resume_task_admission', resume)
        async def scenario():
            entered = asyncio.Event()
            async def blocked(*args, **kwargs):
                entered.set()
                await asyncio.Event().wait()
            monkeypatch.setattr(generic.GenericAgent, '_react_step', blocked)
            caller = asyncio.create_task(resume(action_id, approved=True,
                reviewer_id='member-1', bind=state.engine))
            await asyncio.wait_for(entered.wait(), 5)
            with state.SessionLocal() as db:
                if receipt_failure:
                    def fail_receipt():
                        raise RuntimeError('Controlled stop receipt outage')
                    monkeypatch.setattr(db, 'commit', fail_receipt)
                result = await stop_agent(db, actor=db.get(User, 'member-1'),
                    agent_id='a1', operation_id='stop-reviewed-task')
            assert result['status'] == ('effect_unknown' if receipt_failure else 'verified'), (result, settlement_refusals)
            with pytest.raises(asyncio.CancelledError):
                await caller
            if receipt_failure:
                recovered = await continuation.recover_task_admission(action_id, bind=state.engine)
                assert recovered['status'] == 'uncertain', recovered
            with state.SessionLocal() as db:
                expected = 'failed' if receipt_failure else 'cancelled'
                assert db.get(AgentJob, job_id).status == db.get(AgentExecution, execution_id).status == expected
                payload = json.loads(db.get(AgentJob, job_id).result_summary)
                assert payload['requires_reconciliation'] is True
                assert payload['execution_id'] == execution_id
            assert not calls
        asyncio.run(scenario())


@pytest.mark.parametrize('registry_material', ['unchanged', 'foreign'])
def test_recovery_does_not_retire_a_live_or_foreign_registry_task(approval_world, monkeypatch, registry_material):
    import core.agent_task_admission_resume as continuation
    import core.generic_agent as generic
    from core.agent_task_registry import agent_task_registry
    state, calls = approval_world
    resume = continuation.resume_task_admission
    async def lost_wake(*args, **kwargs):
        return {'handled': True, 'resumed': False}
    with _client(state) as client:
        job_id, execution_id, action_id = start_wait(client, state, calls)
        monkeypatch.setattr(continuation, 'resume_task_admission', lost_wake)
        assert client.post('/api/agents/approvals/' + action_id, json={'decision':'approved'}).status_code == 200
        monkeypatch.setattr(continuation, 'resume_task_admission', resume)
        step = generic.GenericAgent._react_step
        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()
            async def blocked(*args, **kwargs):
                entered.set()
                await release.wait()
                return await step(*args, **kwargs)
            monkeypatch.setattr(generic.GenericAgent, '_react_step', blocked)
            caller = asyncio.create_task(resume(action_id, approved=True,
                reviewer_id='member-1', bind=state.engine))
            await asyncio.wait_for(entered.wait(), 5)
            task_id = agent_task_registry.get_task_id_by_run(execution_id)
            registered = agent_task_registry.get_task(task_id)
            original = registered.agent_run_id
            if registry_material == 'foreign':
                registered.agent_run_id = 'foreign-execution'
            try:
                recovered = await continuation.recover_task_admission(action_id, bind=state.engine)
                expected = 'live_owner' if registry_material == 'unchanged' else 'registry_owner_unverified'
                assert recovered['status'] == 'skipped' and recovered['reason'] == expected, recovered
                with state.SessionLocal() as db:
                    assert db.get(AgentJob, job_id).status == 'running'
                assert not calls
            finally:
                registered.agent_run_id = original
                release.set()
                await caller
            with state.SessionLocal() as db:
                assert db.get(AgentJob, job_id).status == db.get(AgentExecution, execution_id).status == 'success'
            assert len(calls) == 1
        asyncio.run(scenario())


@pytest.mark.parametrize('peer_change', ['material', 'execution', 'agent', 'tenant'])
def test_losing_cancel_settlement_preserves_peer_material_and_stays_unverified(approval_world, monkeypatch, peer_change):
    import core.agent_task_admission_resume as continuation
    import core.generic_agent as generic
    from api import agent_routes as routes
    from core.agent_task_registry import agent_task_registry
    state, calls = approval_world
    resume = continuation.resume_task_admission
    async def lost_wake(*args, **kwargs):
        return {'handled': True, 'resumed': False}
    with _client(state) as client:
        job_id, execution_id, action_id = start_wait(client, state, calls)
        monkeypatch.setattr(continuation, 'resume_task_admission', lost_wake)
        assert client.post('/api/agents/approvals/' + action_id, json={'decision':'approved'}).status_code == 200
        monkeypatch.setattr(continuation, 'resume_task_admission', resume)
        async def scenario():
            entered = asyncio.Event()
            async def blocked(*args, **kwargs):
                entered.set()
                await asyncio.Event().wait()
            monkeypatch.setattr(generic.GenericAgent, '_react_step', blocked)
            caller = asyncio.create_task(resume(action_id, approved=True,
                reviewer_id='member-1', bind=state.engine))
            await asyncio.wait_for(entered.wait(), 5)
            tasks = [task for task in agent_task_registry.get_agent_tasks('a1')
                if task.agent_run_id == execution_id]
            assert len(tasks) == 1
            assert await agent_task_registry.cancel_agent_run(execution_id) is True
            with pytest.raises(asyncio.CancelledError):
                await caller
            finish = routes._finish_job
            observed = []
            def peer_before_finish(*args, **kwargs):
                with state.SessionLocal() as peer:
                    row = peer.get(AgentJob, job_id)
                    payload = json.loads(row.result_summary)
                    payload['peer_marker'] = 'material-winner'
                    if peer_change == 'execution':
                        payload['dispatch_execution_id'] = 'peer-execution'
                    elif peer_change == 'agent':
                        from core.models import AgentRegistry
                        peer.add(AgentRegistry(id='peer-agent', name='Peer agent',
                            tenant_id='t1', workspace_id='ws2', category='operations',
                            module_path='controlled.peer', class_name='PeerAgent',
                            status='student', configuration={}, schedule_config={}, enabled=True))
                        row.agent_id = 'peer-agent'
                    elif peer_change == 'tenant':
                        row.tenant_id = 't2'
                    row.result_summary = json.dumps(payload, sort_keys=True)
                    peer.commit()
                status = finish(*args, **kwargs)
                observed.append(status)
                return status
            monkeypatch.setattr(routes, '_finish_job', peer_before_finish)
            with state.SessionLocal() as db:
                try:
                    with pytest.raises(continuation.AdmissionResumeRefused):
                        continuation.settle_cancelled_task_admissions(db, tasks)
                finally:
                    db.rollback()
            assert observed == (['running'] if peer_change in ('material', 'execution') else [None])
            with state.SessionLocal() as db:
                row = db.get(AgentJob, job_id)
                assert row.status == 'running'
                assert json.loads(row.result_summary)['peer_marker'] == 'material-winner'
            if peer_change == 'material':
                recovered = await continuation.recover_task_admission(action_id, bind=state.engine)
                assert recovered['status'] == 'uncertain', recovered
            with state.SessionLocal() as db:
                row = db.get(AgentJob, job_id)
                assert row.status == ('failed' if peer_change == 'material' else 'running')
                payload = json.loads(row.result_summary)
                assert payload['peer_marker'] == 'material-winner'
                if peer_change == 'execution':
                    assert payload['dispatch_execution_id'] == 'peer-execution'
                if peer_change == 'agent':
                    assert row.agent_id == 'peer-agent'
                if peer_change == 'tenant':
                    assert row.tenant_id == 't2'
                assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 1
            assert not calls
        asyncio.run(scenario())


def test_stale_dispatcher_cannot_certify_a_foreign_completed_execution(real_env):
    from api import agent_routes as routes
    state = real_env
    payload = {'dispatch_execution_id': 'peer-execution', 'operation_id': 'peer-operation'}
    with state.SessionLocal() as db:
        db.add(AgentJob(id='peer-completed-job', agent_id='a1', tenant_id='t1',
            status='success', result_summary=json.dumps(payload, sort_keys=True)))
        db.commit()
    result = routes._finish_job('peer-completed-job',
        routes._execution_outcome({'status': 'success', 'output': 'stale output'}),
        state.engine, execution_id='stale-execution', agent_id='a1')
    assert result is None
    with state.SessionLocal() as db:
        row = db.get(AgentJob, 'peer-completed-job')
        assert row.status == 'success'
        assert json.loads(row.result_summary) == payload
