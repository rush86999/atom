import json
import pytest
from core.models import User,UserRole
from tests.test_agent_run_outcome_join_contract import real_env,_client
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_coordination_phase_resume import _public_dynamic_wait

@pytest.mark.parametrize('lose_join',[False,True])
def test_proxy_answer_does_not_bypass_owner_only_group_read(real_env,monkeypatch,tmp_path,lose_join):
 import core.canvas_coordination_execution as controller
 report,row,execution,receipt,work,inputs,planning,outcomes,waits=_public_dynamic_wait(real_env,monkeypatch,'coord-own2')
 with real_env.SessionLocal() as db:
  proxy=User(id='proxy-admin',email='proxy@example.com',first_name='Proxy',last_name='Admin',role=UserRole.ADMIN.value,status='active',is_active=True,tenant_id='t1',workspace_id='ws1')
  db.add(proxy);db.commit();real_env.actors['proxy-admin']=proxy
 client=_client(real_env,user_id='proxy-admin')
 denied=client.get('/api/agent-coordination/canvas/work-canvas/coordination/operations/'+report['operation_id'])
 assert denied.status_code!=200,denied.text
 original=controller.continue_after_information_wait
 if lose_join:
  async def interrupt(**kwargs):raise RuntimeError('Controlled parent interruption')
  monkeypatch.setattr(controller,'continue_after_information_wait',interrupt)
 answer={'answer':'Reference R42','correlation_id':receipt['correlation_id']}
 url='/api/agents/coord-own2/jobs/'+row['job_id']+'/answer'
 response=client.post(url,json=answer)
 if lose_join:
  monkeypatch.setattr(controller,'continue_after_information_wait',original)
  response=client.post(url,json=answer)
 (tmp_path/'proxy-parent-response.json').write_text(json.dumps({'direct_group_read':denied.status_code,'answer_http':response.status_code,'answer':response.json()},indent=2)+'\n')
 assert response.status_code==200,response.text
 parent=response.json()['data'].get('coordination') or {}
 assert 'data' not in parent and 'operation_id' not in parent,'Proxy received owner-only group material through answer route'
 assert work==['coord-own2','a1']


import asyncio
from core.models import AgentJob,AgentExecution,HITLAction
from core import autonomy_policy as policy
from core.canvas_coordination_execution import admit_coordination_plan,execute_original_sequential,read_original_coordination
from tests.test_agent_job_task_approval_continuation import approval_world,TASK
from tests.test_canvas_coordination_canonical_work import _prepare

@pytest.mark.parametrize('lose_join',[False,True])
def test_proxy_permission_decision_keeps_owner_report_private(approval_world,monkeypatch,tmp_path,lose_join):
 state,_=approval_world
 _,calls,inputs,_=_prepare(state,monkeypatch,admit=False)
 with state.db_session() as db:
  admitted=admit_coordination_plan(db,user_id='member-1',canvas_id='work-canvas',task=TASK,requested_targets=['a1','coord-own2'],agent_ids=['a1','coord-own2'],operation_id='proxy-task-review')
 initial=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=admitted['operation_id'],db_factory=state.db_session))
 assert initial['data']['status']=='waiting' and calls==[]
 with state.SessionLocal() as db:
  action_id=db.query(HITLAction).filter_by(action_type=policy.NEVER_TASK_ADMISSION_ACTION).one().id
  proxy=User(id='proxy-review-admin',email='proxy-review@example.com',first_name='Review',last_name='Admin',role=UserRole.ADMIN.value,status='active',is_active=True,tenant_id='t1',workspace_id='ws1')
  db.add(proxy);db.commit();state.actors[proxy.id]=proxy
 client=_client(state,user_id='proxy-review-admin')
 denied=client.get('/api/agent-coordination/canvas/work-canvas/coordination/operations/'+admitted['operation_id'])
 assert denied.status_code!=200,denied.text
 import core.canvas_coordination_execution as controller
 original=controller.continue_after_information_wait
 if lose_join:
  async def interrupt(**kwargs):raise RuntimeError('Controlled review parent interruption')
  monkeypatch.setattr(controller,'continue_after_information_wait',interrupt)
 url='/api/agents/approvals/'+action_id
 response=client.post(url,json={'decision':'approved'})
 assert response.status_code==200,response.text
 if lose_join:
  monkeypatch.setattr(controller,'continue_after_information_wait',original)
  response=client.post(url,json={'decision':'approved'})
 assert response.status_code==200,response.text
 def reports(value):
  if isinstance(value,dict):
   if isinstance(value.get('coordination'),dict):yield value['coordination']
   for child in value.values():yield from reports(child)
  elif isinstance(value,list):
   for child in value:yield from reports(child)
 assert all('data' not in item and 'operation_id' not in item for item in reports(response.json()))
 with state.db_session() as db:owner=read_original_coordination(db,user_id='member-1',operation_id=admitted['operation_id'])
 (tmp_path/'proxy-permission-parent-response.json').write_text(json.dumps({'direct_group_read':denied.status_code,'response':response.json(),'owner_status':owner['status'],'calls':calls},indent=2)+'\n')
 assert owner['status']=='verified' and owner['data']['status']=='waiting'
 assert calls==['a1']
 with state.SessionLocal() as db:assert db.query(AgentJob).count()==db.query(AgentExecution).count()==2
