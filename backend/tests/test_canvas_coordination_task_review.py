import asyncio,json
import pytest
from core.models import AgentJob,AgentExecution,HITLAction
from core import autonomy_policy as policy
from core.canvas_coordination_execution import admit_coordination_plan,execute_original_sequential,read_original_coordination
from tests.test_agent_job_task_approval_continuation import approval_world,TASK
from tests.test_agent_run_outcome_join_contract import real_env,_client
from tests.test_canvas_coordination_canonical_work import _prepare
from tests.test_agent_complete_output_readback import no_network_transport

@pytest.mark.parametrize('decision',['approved','rejected','lost_wake'])
def test_public_task_review_continues_original_coordination(approval_world,monkeypatch,tmp_path,decision):
 state,_=approval_world
 _,calls,inputs,_=_prepare(state,monkeypatch,admit=False)
 with state.db_session() as db:
  admitted=admit_coordination_plan(db,user_id='member-1',canvas_id='work-canvas',task=TASK,
   requested_targets=['a1','coord-own2'],agent_ids=['a1','coord-own2'],operation_id='task-review-root-'+decision)
 assert admitted['status']=='verified',admitted
 initial=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=admitted['operation_id'],db_factory=state.db_session))
 assert initial['status']=='verified' and initial['data']['status']=='waiting',initial
 assert calls==[]
 with state.SessionLocal() as db:
  actions=db.query(HITLAction).filter_by(action_type=policy.NEVER_TASK_ADMISSION_ACTION).all()
  assert len(actions)==1
  action_id=actions[0].id
  original_job_id=db.query(AgentJob).one().id
 if decision=='lost_wake':
  import core.canvas_coordination_execution as coordination
  wake=coordination.continue_after_information_wait
  losses=[]
  async def lose_one_wake(**kwargs):
   if not losses:
    losses.append(True)
    raise RuntimeError('Controlled lost wake after committed child')
   return await wake(**kwargs)
  monkeypatch.setattr(coordination,'continue_after_information_wait',lose_one_wake)
 with _client(state) as client:
  response=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved' if decision=='lost_wake' else decision})
  assert response.status_code==200,response.text
  with state.db_session() as db:
   current=read_original_coordination(db,user_id='member-1',operation_id=admitted['operation_id'])
   jobs=[{'id':j.id,'agent_id':j.agent_id,'status':j.status} for j in db.query(AgentJob).all()]
   actions=[{'id':a.id,'status':a.status} for a in db.query(HITLAction).filter_by(action_type=policy.NEVER_TASK_ADMISSION_ACTION).all()]
   evidence={'decision':decision,'response':response.json(),'current':current,'jobs':jobs,'actions':actions,'calls':calls,'original_job_id':original_job_id}
  (tmp_path/'approval-join.json').write_text(json.dumps(evidence,indent=2)+'\n')
  if decision in ('approved','lost_wake'):
   assert calls==['a1'],evidence
   if decision=='lost_wake':
    assert len(jobs)==1 and jobs[0]['status']=='success',evidence
    duplicate=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved'})
    assert duplicate.status_code==200 and calls==['a1'],duplicate.text
    with state.SessionLocal() as db:
     jobs=[{'id':j.id,'agent_id':j.agent_id,'status':j.status} for j in db.query(AgentJob).all()]
     actions=[{'id':a.id,'status':a.status} for a in db.query(HITLAction).filter_by(action_type=policy.NEVER_TASK_ADMISSION_ACTION).all()]
    (tmp_path/'lost-wake-replay.json').write_text(json.dumps({'response':duplicate.json(),'jobs':jobs,'actions':actions,'calls':calls},indent=2)+'\n')
   assert len(jobs)==2,evidence
   assert {j['agent_id']:j['status'] for j in jobs}=={'a1':'success','coord-own2':'waiting'},evidence
   assert len(actions)==2,evidence
   duplicate=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved'})
   assert duplicate.status_code==200 and calls==['a1'],duplicate.text
   pending=[a for a in actions if a['status']=='pending']
   assert len(pending)==1,evidence
   second=client.post('/api/agents/approvals/'+pending[0]['id'],json={'decision':'approved'})
   assert second.status_code==200,second.text
   with state.db_session() as db:
    completed=read_original_coordination(db,user_id='member-1',operation_id=admitted['operation_id'])
    assert db.query(AgentJob).count()==db.query(AgentExecution).count()==2
   assert completed['status']=='verified' and completed['data']['status']=='completed',completed
   assert calls==['a1','coord-own2'],calls
   assert inputs['coord-own2']['prior_specialist_outputs']==[{'agent_id':'a1','output':'Actual controlled output: a1'}]
   replay=client.post('/api/agents/approvals/'+pending[0]['id'],json={'decision':'approved'})
   assert replay.status_code==200 and calls==['a1','coord-own2'],replay.text
   (tmp_path/'completed-review-join.json').write_text(json.dumps({'completed':completed,'calls':calls,'replay':replay.json()},indent=2)+'\n')
  else:
   assert calls==[],evidence
   assert len(jobs)==1 and jobs[0]['status']!='success',evidence
