"""A durable task-admission approval must wake its original admitted agent job."""
import json
from unittest.mock import AsyncMock
from core import autonomy_policy as policy
from core.models import AgentJob,HITLAction,User
from tests.test_agent_run_outcome_join_contract import real_env,_client,_job_payload

TASK='Analyse the January finance invoice expense and accounting records and summarize the reconciled totals for the finance team'


def test_late_task_admission_approval_wakes_original_waiting_job(real_env,monkeypatch):
    import core.generic_agent as generic
    import core.intervention_service as interventions
    import core.hitl_service as hitl
    from core.react_models import ReActStep
    state=real_env
    monkeypatch.setattr(interventions,'get_db_session',state.db_session)
    monkeypatch.setattr(hitl,'get_db_session',state.db_session)
    # The interactive waiter has ended. The decision itself remains real and
    # is supplied later through the mounted public route, not fabricated.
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
    with _client(state) as client:
        response=client.post('/api/agents/a1/run?operation_id=late-task-review',
            json={'parameters':{'sync':True,'task_input':TASK}})
        assert response.status_code==202,response.text
        job_id=response.json()['data']['job_id']
        job,payload=_job_payload(state,job_id)
        assert job.status=='waiting',payload
        assert not calls
        with state.SessionLocal() as db:
            actions=db.query(HITLAction).filter_by(action_type=policy.NEVER_TASK_ADMISSION_ACTION).all()
            assert len(actions)==1
            action_id=actions[0].id
            assert actions[0].status=='pending'
            original_execution=response.json()['data']['execution_id']
            assert payload['execution_id']==original_execution
        decision=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved'})
        assert decision.status_code==200,decision.text
        with state.SessionLocal() as db:
            assert db.get(HITLAction,action_id).status=='approved'
            assert db.query(AgentJob).count()==1
            current=db.get(AgentJob,job_id)
            assert json.loads(current.result_summary)['execution_id']==original_execution
            assert current.status!='waiting',{'decision':decision.json(),'job_status':current.status}
