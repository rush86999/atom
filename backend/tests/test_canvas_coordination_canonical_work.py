"""Actual shared GenericAgent/job work, with only reasoning/budget transport doubled."""
import asyncio
import json
import pytest
from core.models import Canvas,CanvasAudit,AgentRegistry,AgentExecution,AgentJob,AuditLog,TaskOperationRecord
from core.react_models import ReActStep
from core.canvas_coordination_execution import admit_coordination_plan,execute_original_sequential,read_original_coordination,ACTION
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport

@pytest.mark.parametrize('long',[False,True])
def test_original_roster_reaches_real_canonical_work_without_reexecution(real_env,monkeypatch,long):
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
