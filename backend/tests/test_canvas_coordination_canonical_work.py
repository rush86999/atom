"""Actual shared GenericAgent/job work, with only reasoning/budget transport doubled."""
import asyncio
import json
import pytest
from core.models import Canvas,CanvasAudit,AgentRegistry,AgentExecution,AgentJob,AuditLog,TaskOperationRecord
from core.react_models import ReActStep
from core.canvas_coordination_execution import admit_coordination_plan,execute_original_sequential,read_original_coordination,ACTION
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport

def _prepare(real_env,monkeypatch,long=False):
 task='Opaque original task \n with query?'
 with real_env.SessionLocal() as db:
  db.add_all([Canvas(id='work-canvas',tenant_id='t1',workspace_id='ws1',created_by='member-1',name='Work',canvas_type='document',status='active',content={'source_marker':'CONTEXT-SNAPSHOT'}),
   CanvasAudit(id='work-create',canvas_id='work-canvas',tenant_id='t1',user_id='member-1',canvas_type='document',action_type='create',details_json={'content':{'source_marker':'CONTEXT-SNAPSHOT'}}),
   AgentRegistry(id='coord-own2',name='Second worker',description='Synthetic',category='operations',module_path='agents.two',class_name='GenericAgent',status='student',capabilities=[],promotion_episode_floor=None,tenant_id='t1',workspace_id='ws1',configuration={},enabled=True)])
  db.commit()
 calls=[];inputs={}
 async def reasoning(self,*args,**kwargs):
  calls.append(self.id);inputs[self.id]=json.loads(args[0])
  text='Actual controlled output: '+self.id+(' useful material.'*100 if long else '')
  return ReActStep(thought='Controlled specialist output',final_answer=text)
 monkeypatch.setattr('core.generic_agent.GenericAgent._react_step',reasoning)
 with real_env.db_session() as db:
  first=admit_coordination_plan(db,user_id='member-1',canvas_id='work-canvas',task=task,requested_targets=['a1','coord-own2'],agent_ids=['a1','coord-own2'],operation_id='actual-original')
  assert first['status']=='verified',first
 return task,calls,inputs,first

@pytest.mark.parametrize('long',[False,True])
def test_original_roster_reaches_real_canonical_work_without_reexecution(real_env,monkeypatch,long):
 task,calls,inputs,first=_prepare(real_env,monkeypatch,long)
 result=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert result['status']=='verified',result
 assert result['data']['status']=='completed',result
 assert calls==['a1','coord-own2']
 assert all(value['task']==task and value['canvas']['content']=={'source_marker':'CONTEXT-SNAPSHOT'} for value in inputs.values())
 assert inputs['a1']['prior_specialist_outputs']==[]
 assert inputs['coord-own2']['prior_specialist_outputs']==[{'agent_id':'a1','output':result['data']['agent_results'][0]['output']}]
 assert [x['agent_id'] for x in result['data']['agent_results']]==calls
 for item in result['data']['agent_results']:
  assert item['output'].startswith('Actual controlled output: '+item['agent_id'])
  if long:assert len(item['output'])>500
 with real_env.db_session() as db:
  read=read_original_coordination(db,user_id='member-1',operation_id=first['operation_id'])
  assert read['data']==result['data']
 second=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert second['data']==result['data']
 assert calls==['a1','coord-own2']
 with real_env.SessionLocal() as db:
  assert db.query(AgentJob).count()==db.query(AgentExecution).count()==2
  assert db.query(TaskOperationRecord).filter_by(operation_type='canvas:coordination').count()==1
  assert db.query(AuditLog).filter_by(action=ACTION).count()==1
  assert all(json.loads(json.loads(row.result_summary)['task_input_material'])['task']==task for row in db.query(AgentJob).all())


def test_unknown_prior_job_state_never_dispatches_later_agent(real_env,monkeypatch):
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 import api.agent_routes as routes
 dispatch=routes._dispatch_admitted_run
 async def finish_then_change(agent_id,parameters,job_id,*args,**kwargs):
  result=await dispatch(agent_id,parameters,job_id,*args,**kwargs)
  if agent_id=='a1':
   with real_env.SessionLocal() as peer:peer.get(AgentJob,job_id).status='queued';peer.commit()
  return result
 monkeypatch.setattr(routes,'_dispatch_admitted_run',finish_then_change)
 result=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert calls==['a1'],result
 assert result['data']['status']=='uncertain' and result['data']['do_not_repeat'] is True
 with real_env.SessionLocal() as db:assert db.query(AgentJob).count()==1

@pytest.mark.parametrize('relocate',[False,True])
def test_completed_original_does_not_certify_changed_child_output(real_env,monkeypatch,relocate):
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 original=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert original['data']['status']=='completed',original
 child=original['data']['agent_results'][0]
 with real_env.SessionLocal() as peer:
  execution=peer.get(AgentExecution,child['execution_id']);metadata=dict(execution.metadata_json);public=dict(metadata['public_output']);public['output']='PEER-CHANGED-OUTPUT';metadata['public_output']=public;execution.metadata_json=metadata
  if relocate:execution.tenant_id='t2';peer.get(AgentJob,child['job_id']).tenant_id='t2'
  peer.commit()
 with real_env.db_session() as db:read=read_original_coordination(db,user_id='member-1',operation_id=first['operation_id'])
 assert read['status']!='verified',read
 assert read['verification']['replay']=='do_not_repeat'
 assert calls==['a1','coord-own2']
 with real_env.SessionLocal() as db:assert db.get(AgentExecution,child['execution_id']).metadata_json['public_output']['output']=='PEER-CHANGED-OUTPUT'
