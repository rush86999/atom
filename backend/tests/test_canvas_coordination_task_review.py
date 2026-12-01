import asyncio,json
import pytest
from core.models import AgentJob,AgentExecution,HITLAction
from core import autonomy_policy as policy
from core.canvas_coordination_execution import admit_coordination_plan,execute_original_sequential,read_original_coordination
from tests.test_agent_job_task_approval_continuation import approval_world,TASK
from tests.test_agent_run_outcome_join_contract import real_env,_client
from tests.test_canvas_coordination_canonical_work import _prepare
from tests.test_agent_complete_output_readback import no_network_transport

@pytest.mark.parametrize('decision',['approved','rejected','lost_wake','lost_confirmation','lost_dispatch'])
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
 if decision in ('lost_wake','lost_confirmation'):
  import core.canvas_coordination_execution as coordination
  wake=coordination.continue_after_information_wait
  losses=[]
  async def lose_one_wake(**kwargs):
   if not losses:
    losses.append(True)
    if decision=='lost_confirmation':
     await wake(**kwargs)
    raise RuntimeError('Controlled lost wake or confirmation after committed child')
   return await wake(**kwargs)
  monkeypatch.setattr(coordination,'continue_after_information_wait',lose_one_wake)
 if decision=='lost_dispatch':
  from api import agent_routes as routes
  dispatch=routes._dispatch_admitted_run
  losses=[]
  async def lose_before_dispatch(agent_id,*args,**kwargs):
   if agent_id=='coord-own2' and not losses:
    losses.append(True)
    raise RuntimeError('Controlled loss after child admission before dispatch')
   return await dispatch(agent_id,*args,**kwargs)
  monkeypatch.setattr(routes,'_dispatch_admitted_run',lose_before_dispatch)
 with _client(state) as client:
  response=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved' if decision in ('lost_wake','lost_confirmation','lost_dispatch') else decision})
  assert response.status_code==200,response.text
  with state.db_session() as db:
   current=read_original_coordination(db,user_id='member-1',operation_id=admitted['operation_id'])
   jobs=[{'id':j.id,'agent_id':j.agent_id,'status':j.status} for j in db.query(AgentJob).all()]
   actions=[{'id':a.id,'status':a.status} for a in db.query(HITLAction).filter_by(action_type=policy.NEVER_TASK_ADMISSION_ACTION).all()]
   evidence={'decision':decision,'response':response.json(),'current':current,'jobs':jobs,'actions':actions,'calls':calls,'original_job_id':original_job_id}
  (tmp_path/'approval-join.json').write_text(json.dumps(evidence,indent=2)+'\n')
  if decision in ('approved','lost_wake','lost_confirmation','lost_dispatch'):
   assert calls==['a1'],evidence
   if decision in ('lost_wake','lost_confirmation','lost_dispatch'):
    assert len(jobs)==(1 if decision=='lost_wake' else 2),evidence
    assert next(j for j in jobs if j['id']==original_job_id)['status']=='success',evidence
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


@pytest.mark.parametrize('change',['actor','canvas','cancelled_child'])
def test_lost_wake_replay_cannot_borrow_changed_authority_or_source(approval_world,monkeypatch,tmp_path,change):
 from core.models import User,Canvas
 import core.canvas_coordination_execution as coordination
 state,_=approval_world
 _,calls,_,_=_prepare(state,monkeypatch,admit=False)
 with state.db_session() as db:
  admitted=admit_coordination_plan(db,user_id='member-1',canvas_id='work-canvas',task=TASK,
   requested_targets=['a1','coord-own2'],agent_ids=['a1','coord-own2'],operation_id='lost-wake-peer-'+change)
 assert admitted['status']=='verified',admitted
 initial=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=admitted['operation_id'],db_factory=state.db_session))
 assert initial['data']['status']=='waiting' and calls==[],initial
 with state.SessionLocal() as db:
  action_id=db.query(HITLAction).filter_by(action_type=policy.NEVER_TASK_ADMISSION_ACTION).one().id
  job_id=db.query(AgentJob).one().id
 original=coordination.continue_after_information_wait
 async def unavailable(**kwargs):raise RuntimeError('Controlled downstream wake loss')
 monkeypatch.setattr(coordination,'continue_after_information_wait',unavailable)
 with _client(state) as client:
  first=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved'})
  assert first.status_code==200 and calls==['a1'],first.text
  with state.SessionLocal() as db:
   assert db.get(AgentJob,job_id).status=='success' and db.query(AgentJob).count()==1
   if change=='actor':db.get(User,'member-1').is_active=False
   elif change=='canvas':db.get(Canvas,'work-canvas').content={'peer_source':'changed'}
   else:db.get(AgentJob,job_id).status='cancelled'
   db.commit()
  monkeypatch.setattr(coordination,'continue_after_information_wait',original)
  replay=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved'})
  with state.SessionLocal() as db:
   jobs=[{'id':j.id,'agent_id':j.agent_id,'status':j.status} for j in db.query(AgentJob).all()]
   assert len(jobs)==1 and calls==['a1'],(replay.status_code,replay.text,jobs,calls)
   if change=='actor':assert db.get(User,'member-1').is_active is False
   elif change=='canvas':assert db.get(Canvas,'work-canvas').content=={'peer_source':'changed'}
   else:assert db.get(AgentJob,job_id).status=='cancelled'
  (tmp_path/'lost-wake-peer.json').write_text(json.dumps({'change':change,'http':replay.status_code,'body':replay.json(),'jobs':jobs,'calls':calls},indent=2)+'\n')


@pytest.mark.parametrize('change',['actor','canvas','claimed','reconciliation'])
def test_reserved_child_recovery_preserves_peer_authority_and_initial_claim(approval_world,monkeypatch,tmp_path,change):
 from core.models import User,Canvas
 from api import agent_routes as routes
 state,_=approval_world
 _,calls,_,_=_prepare(state,monkeypatch,admit=False)
 with state.db_session() as db:
  admitted=admit_coordination_plan(db,user_id='member-1',canvas_id='work-canvas',task=TASK,
   requested_targets=['a1','coord-own2'],agent_ids=['a1','coord-own2'],operation_id='reserved-peer-'+change)
 assert admitted['status']=='verified',admitted
 initial=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=admitted['operation_id'],db_factory=state.db_session))
 assert initial['data']['status']=='waiting' and calls==[],initial
 with state.SessionLocal() as db:
  action_id=db.query(HITLAction).filter_by(action_type=policy.NEVER_TASK_ADMISSION_ACTION).one().id
 dispatch=routes._dispatch_admitted_run
 async def unavailable(agent_id,*args,**kwargs):
  if agent_id=='coord-own2':raise RuntimeError('Controlled loss before original child initial claim')
  return await dispatch(agent_id,*args,**kwargs)
 monkeypatch.setattr(routes,'_dispatch_admitted_run',unavailable)
 with _client(state) as client:
  first=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved'})
  assert first.status_code==200 and calls==['a1'],first.text
  with state.SessionLocal() as db:
   job=db.query(AgentJob).filter_by(agent_id='coord-own2').one()
   job_id=job.id
   payload=json.loads(job.result_summary)
   assert not payload.get('dispatch_started') and not payload.get('execution_id')
   execution_id=payload['resource_binding']['coordination_execution_id']
   if change=='actor':db.get(User,'member-1').is_active=False
   elif change=='canvas':db.get(Canvas,'work-canvas').content={'peer_source':'reserved-change'}
   elif change=='reconciliation':
    payload['requires_reconciliation']=True
    job.result_summary=json.dumps(payload,sort_keys=True)
   db.commit()
  if change=='claimed':
   assert routes._begin_job(job_id,state.engine,agent_id='coord-own2',execution_id=execution_id)
  with state.SessionLocal() as db:before=db.get(AgentJob,job_id).result_summary
  monkeypatch.setattr(routes,'_dispatch_admitted_run',dispatch)
  replay=client.post('/api/agents/approvals/'+action_id,json={'decision':'approved'})
  with state.SessionLocal() as db:
   assert calls==['a1'] and db.query(AgentJob).count()==2,(replay.status_code,replay.text,calls)
   assert db.get(AgentJob,job_id).result_summary==before
   assert db.query(AgentExecution).count()==1
   assert db.query(HITLAction).filter_by(action_type=policy.NEVER_TASK_ADMISSION_ACTION).count()==1
   if change=='actor':assert db.get(User,'member-1').is_active is False
   if change=='canvas':assert db.get(Canvas,'work-canvas').content=={'peer_source':'reserved-change'}
  (tmp_path/'reserved-peer.json').write_text(json.dumps({'change':change,'http':replay.status_code,'body':replay.json(),'calls':calls,'job_id':job_id,'original_execution_id':execution_id},indent=2)+'\n')
