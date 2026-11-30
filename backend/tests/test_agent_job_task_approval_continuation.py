"""A durable task-admission approval must wake its original admitted agent job."""
import json
from datetime import datetime,timedelta,timezone
from unittest.mock import AsyncMock
import pytest
from core import autonomy_policy as policy
from core.models import AgentJob,AgentExecution,HITLAction,User,AgentRegistry,ActionAutonomyRule
from tests.test_agent_run_outcome_join_contract import real_env,_client,_job_payload

TASK='Analyse the January finance invoice expense and accounting records and summarize the reconciled totals for the finance team'


@pytest.fixture
def approval_world(real_env,monkeypatch):
    import core.generic_agent as generic
    import core.intervention_service as interventions
    import core.hitl_service as hitl
    from core.react_models import ReActStep
    state=real_env
    monkeypatch.setattr(interventions,'get_db_session',state.db_session)
    monkeypatch.setattr(hitl,'get_db_session',state.db_session)
    # Only the elapsed interactive waiter is controlled. The pending review,
    # configured policy, public decision and durable continuation remain real.
    monkeypatch.setattr(generic.GenericAgent,'_wait_for_approval',AsyncMock(return_value=False))
    calls=[]
    async def completion(self,*args,**kwargs):
        calls.append(True)
        return ReActStep(thought='Controlled completion',action=None,final_answer='Reviewed task complete')
    monkeypatch.setattr(generic.GenericAgent,'_react_step',completion)
    with state.SessionLocal() as db:
        actor=db.get(User,'member-1');actor.role='workspace_admin';db.commit()
        db.refresh(actor);state.actors['member-1']=actor
        policy.create_never_rule(db,'member-1',name='Review this finance task',
            match={'domain':['finance']},tenant_id='t1',workspace_id='ws1')
    return state,calls


def start_wait(client,state,calls,parameters=None):
    response=client.post('/api/agents/a1/run?operation_id=late-task-review',
        json={'parameters':parameters or {'sync':True,'task_input':TASK}})
    assert response.status_code==202,response.text
    job_id=response.json()['data']['job_id'];execution=response.json()['data']['execution_id']
    job,payload=_job_payload(state,job_id)
    assert job.status=='waiting' and payload['execution_id']==execution
    assert not calls
    with state.SessionLocal() as db:
        actions=db.query(HITLAction).filter_by(action_type=policy.NEVER_TASK_ADMISSION_ACTION).all()
        assert len(actions)==1 and actions[0].status=='pending'
        action_id=actions[0].id
    return job_id,execution,action_id


def test_late_task_admission_approval_wakes_original_waiting_job(approval_world):
    state,calls=approval_world
    with _client(state) as client:
        job_id,execution,action_id=start_wait(client,state,calls)
        decision=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved'})
        assert decision.status_code==200,decision.text
        with state.SessionLocal() as db:
            assert db.get(HITLAction,action_id).status=='approved'
            assert db.query(AgentJob).count()==1
            current=db.get(AgentJob,job_id)
            assert json.loads(current.result_summary)['execution_id']==execution
            assert current.status!='waiting',{'decision':decision.json(),'job_status':current.status}
            assert current.status=='success',decision.json()
            assert len(calls)==1
            assert db.query(AgentExecution).count()==1
            assert db.get(AgentExecution,execution).status in ('success','completed')
        duplicate=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved'})
        assert duplicate.status_code==200,duplicate.text
        replay=duplicate.json()['data']['resume']
        assert replay['job_id']==job_id and replay['execution_id']==execution
        assert replay['job_status']=='success' and replay['do_not_repeat'] is True
        assert len(calls)==1


@pytest.mark.parametrize('mode',['long_input','fallback','structured'])
def test_full_task_survives_review_preview_and_parameter_order(approval_world,mode):
    state,calls=approval_world
    parameters={'sync':True,'task_input':TASK+' detail'*1000+' exact-tail'} if mode=='long_input' else {
        'sync':True,'description':TASK,'z':'first','a':'second'}
    if mode=='structured':parameters={'sync':True,'task_input':{'instruction':TASK,'records':['synthetic']}}
    with _client(state) as client:
        job_id,execution,action_id=start_wait(client,state,calls,parameters)
        with state.SessionLocal() as db:
            payload=json.loads(db.get(AgentJob,job_id).result_summary)
            full=payload['task_input_material']
            preview=db.get(HITLAction,action_id).params['task_input']
            if mode=='long_input':assert len(full)>2000 and len(preview)==2000
            if mode=='structured':assert json.loads(full)==parameters['task_input']
        result=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved'})
        assert result.status_code==200,result.text
        job,payload=_job_payload(state,job_id)
        assert job.status=='success',result.json()
        assert payload['task_input_material']==full
        assert len(calls)==1


@pytest.mark.parametrize('change',['actor','agent','policy','task','parameters','cancelled','deadline','reviewer_role'])
def test_decided_review_cannot_resume_changed_authority_or_material(approval_world,monkeypatch,change):
    import core.hitl_resume as bridge
    state,calls=approval_world;resume=bridge.resume_after_hitl_decision
    with _client(state) as client:
        job_id,execution,action_id=start_wait(client,state,calls)
        async def changed(*args,**kwargs):
            with state.SessionLocal() as db:
                job=db.get(AgentJob,job_id);payload=json.loads(job.result_summary)
                if change=='actor':db.get(User,'member-1').is_active=False
                elif change=='agent':db.get(AgentRegistry,'a1').enabled=False
                elif change=='policy':db.query(ActionAutonomyRule).update({'revision':2})
                elif change=='task':payload['task_input_material']+=' peer change';job.result_summary=json.dumps(payload)
                elif change=='parameters':payload['resume_parameters']['task_input']+=' peer change';job.result_summary=json.dumps(payload)
                elif change=='cancelled':job.status='cancelled'
                elif change=='deadline':payload['deadline']=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat();job.result_summary=json.dumps(payload)
                else:db.get(HITLAction,action_id).required_role='super_admin'
                db.commit()
            return await resume(*args,**kwargs)
        monkeypatch.setattr(bridge,'resume_after_hitl_decision',changed)
        decision=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved'})
        assert decision.status_code==200,decision.text
        assert not calls
        job,payload=_job_payload(state,job_id)
        assert job.status==('cancelled' if change=='cancelled' else 'failed' if change=='deadline' else 'waiting')
        if change=='task':assert payload['task_input_material'].endswith(' peer change')
        if change=='parameters':assert payload['resume_parameters']['task_input'].endswith(' peer change')


def test_original_decision_replay_recovers_a_lost_wake_without_new_approval(approval_world,monkeypatch):
    import core.agent_task_admission_resume as continuation
    state,calls=approval_world;prepare=continuation._prepared;seen=[]
    with _client(state) as client:
        job_id,execution,action_id=start_wait(client,state,calls)
        def lost(*args,**kwargs):
            if not seen:
                seen.append(True);raise RuntimeError('Synthetic lost wake before claim')
            return prepare(*args,**kwargs)
        monkeypatch.setattr(continuation,'_prepared',lost)
        first=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved'})
        assert first.status_code==200 and not calls
        with state.SessionLocal() as db:
            assert db.get(HITLAction,action_id).status=='approved'
            assert db.get(AgentJob,job_id).status=='waiting'
        second=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved'})
        assert second.status_code==200,second.text
        job,payload=_job_payload(state,job_id)
        assert job.status=='success',second.json()
        assert payload['execution_id']==execution and len(calls)==1
        with state.SessionLocal() as db:
            assert db.query(AgentJob).count()==1 and db.query(HITLAction).count()==1


@pytest.mark.parametrize('change', ['actor', 'agent', 'policy', 'task'])
def test_peer_change_between_preflight_and_transaction_claim_refuses(approval_world, monkeypatch, change):
    import core.agent_task_admission_resume as continuation
    state, calls = approval_world
    original_guard = continuation._guard
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        def raced_guard(*args, **kwargs):
            guard = original_guard(*args, **kwargs)
            with state.SessionLocal() as db:
                if change == 'actor':
                    db.get(User, 'member-1').is_active = False
                elif change == 'agent':
                    db.get(AgentRegistry, 'a1').enabled = False
                elif change == 'policy':
                    db.query(ActionAutonomyRule).update({'revision': 2})
                else:
                    job = db.get(AgentJob, job_id)
                    payload = json.loads(job.result_summary)
                    payload['task_input_material'] += ' peer claim race'
                    job.result_summary = json.dumps(payload)
                db.commit()
            return guard
        monkeypatch.setattr(continuation, '_guard', raced_guard)
        result = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert result.status_code == 200, result.text
        assert not calls
        job, payload = _job_payload(state, job_id)
        assert job.status == 'waiting'
        assert payload['execution_id'] == execution
        with state.SessionLocal() as db:
            assert db.get(HITLAction, action_id).status == 'approved'
            if change == 'actor': assert db.get(User, 'member-1').is_active is False
            elif change == 'agent': assert db.get(AgentRegistry, 'a1').enabled is False
            elif change == 'policy': assert db.query(ActionAutonomyRule).one().revision == 2
            else: assert payload['task_input_material'].endswith(' peer claim race')


@pytest.mark.parametrize('fault', ['broadcast', 'finish_readback'])
def test_settlement_and_notification_failures_do_not_repeat_work(approval_world, monkeypatch, fault):
    from api import agent_routes as routes
    state, calls = approval_world
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        if fault == 'broadcast':
            async def unavailable(*args, **kwargs):
                raise RuntimeError('Synthetic announcement unavailable')
            monkeypatch.setattr(routes, '_broadcast_agent_outcome', unavailable)
        else:
            monkeypatch.setattr(routes, '_finish_job', lambda *args, **kwargs: None)
        # The web surface now acknowledges registered admission before these
        # late faults occur. Retain the full outcome assertions through the
        # existing completion-awaiting shared consumer, not the early ACK.
        import asyncio
        from core.intervention_service import intervention_service
        result = asyncio.run(intervention_service.approve_intervention(action_id, 'member-1'))
        assert result['success'] is True, result
        resume = result['resume']
        assert resume['execution_id'] == execution and resume['job_id'] == job_id
        assert len(calls) == 1
        if fault == 'broadcast':
            assert resume['status'] == 'resumed' and resume['job_status'] == 'success'
            assert resume['notification_status'] == 'unavailable'
        else:
            assert resume['status'] == 'resume_unverified'
            assert resume['outcome']['requires_reconciliation'] is True
            assert resume['do_not_repeat'] is True
        again = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert again.status_code == 200, again.text
        assert len(calls) == 1
