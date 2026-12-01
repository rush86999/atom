"""Actual shared GenericAgent/job work, with only reasoning/budget transport doubled."""
import asyncio
import json
import pytest
from core.models import Canvas,CanvasAudit,AgentRegistry,AgentExecution,AgentJob,AuditLog,TaskOperationRecord
from core.react_models import ReActStep
from core.canvas_coordination_execution import admit_coordination_plan,execute_original_sequential,read_original_coordination,ACTION
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport

def _prepare(real_env,monkeypatch,long=False,scope=('t1','ws1'),admit=True):
 task='Opaque original task \n with query?'
 with real_env.SessionLocal() as db:
  db.add_all([Canvas(id='work-canvas',tenant_id=scope[0],workspace_id=scope[1],created_by='member-1',name='Work',canvas_type='document',status='active',content={'source_marker':'CONTEXT-SNAPSHOT'}),
   CanvasAudit(id='work-create',canvas_id='work-canvas',tenant_id=scope[0],user_id='member-1',canvas_type='document',action_type='create',details_json={'content':{'source_marker':'CONTEXT-SNAPSHOT'}}),
   AgentRegistry(id='coord-own2',name='Second worker',description='Synthetic',category='operations',module_path='agents.two',class_name='GenericAgent',status='student',capabilities=[],promotion_episode_floor=None,tenant_id=scope[0],workspace_id=scope[1],configuration={},enabled=True)])
  db.commit()
 calls=[];inputs={}
 async def reasoning(self,*args,**kwargs):
  calls.append(self.id);inputs[self.id]=json.loads(args[0])
  text='Actual controlled output: '+self.id+(' useful material.'*100 if long else '')
  return ReActStep(thought='Controlled specialist output',final_answer=text)
 monkeypatch.setattr('core.generic_agent.GenericAgent._react_step',reasoning)
 if not admit:return task,calls,inputs,None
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


def test_readback_does_not_finalize_missing_receipt_or_dispatch(real_env,monkeypatch):
 import core.canvas_coordination_execution as coordination
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 original_finalize=coordination.finalize_original_coordination
 def defer(**kwargs):
  with real_env.db_session() as db:return read_original_coordination(db,user_id='member-1',operation_id=first['operation_id'])
 monkeypatch.setattr(coordination,'finalize_original_coordination',defer)
 result=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert result['data']['status']=='pending_finalization' and result['data']['success'] is False,result
 for _ in range(2):
  with real_env.db_session() as db:
   read=read_original_coordination(db,user_id='member-1',operation_id=first['operation_id'])
   assert read['data']['status']=='pending_finalization'
   assert db.query(AuditLog).filter_by(action=coordination.FINAL_ACTION).count()==0
 assert calls==['a1','coord-own2']
 monkeypatch.setattr(coordination,'finalize_original_coordination',original_finalize)
 completed=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert completed['data']['status']=='completed',completed
 assert calls==['a1','coord-own2']
 with real_env.SessionLocal() as db:
  assert db.query(AuditLog).filter_by(action=coordination.FINAL_ACTION).count()==1
  assert db.query(TaskOperationRecord).filter_by(operation_type='canvas:coordination').one().status=='completed'

@pytest.mark.parametrize('damage',['delete','tamper'])
def test_final_receipt_loss_never_refinalizes_or_reexecutes(real_env,monkeypatch,damage):
 import core.canvas_coordination_execution as coordination
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 result=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert result['data']['status']=='completed',result
 with real_env.SessionLocal() as peer:
  row=peer.get(AuditLog,coordination._final_id(first['operation_id']))
  if damage=='delete':peer.delete(row)
  else:
   metadata=json.loads(row.metadata_json);metadata['extra']['parent_operation_id']='peer-original';row.metadata_json=json.dumps(metadata)
  peer.commit()
 with real_env.db_session() as db:read=read_original_coordination(db,user_id='member-1',operation_id=first['operation_id'])
 assert read['status']=='committed_unverified' and read['verification']['replay']=='do_not_repeat',read
 replay=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert replay['status']=='committed_unverified',replay
 assert calls==['a1','coord-own2']
 with real_env.SessionLocal() as db:assert db.query(AuditLog).filter_by(action=coordination.FINAL_ACTION).count()==(0 if damage=='delete' else 1)

@pytest.mark.parametrize('mode',['rollback','lost_confirmation'])
def test_finalization_commit_failure_preserves_child_work_and_original_identity(real_env,monkeypatch,mode):
 from contextlib import contextmanager
 from sqlalchemy.exc import IntegrityError
 import core.canvas_coordination_execution as coordination
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 @contextmanager
 def fault_factory():
  with real_env.db_session() as db:
   commit=db.commit
   def faulty_commit():
    final=any(isinstance(row,AuditLog) and row.action==coordination.FINAL_ACTION for row in db.new)
    if final and mode=='rollback':raise IntegrityError('synthetic completion',{},Exception('synthetic'))
    commit()
    if final:raise OSError('synthetic lost confirmation')
   monkeypatch.setattr(db,'commit',faulty_commit)
   yield db
 result=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=fault_factory))
 assert result['status']==('committed_unverified' if mode=='rollback' else 'effect_unknown'),result
 assert result['operation_id']==first['operation_id']
 assert result['verification']['effect']==('committed' if mode=='rollback' else 'unknown'),result
 assert calls==['a1','coord-own2']
 with real_env.SessionLocal() as db:
  assert db.query(AgentJob).count()==db.query(AgentExecution).count()==2
  assert db.query(AuditLog).filter_by(action=coordination.FINAL_ACTION).count()==(0 if mode=='rollback' else 1)
  root=db.query(TaskOperationRecord).filter_by(operation_type='canvas:coordination').one()
  assert root.status==('claimed' if mode=='rollback' else 'completed')
 recovered=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert recovered['data']['status']=='completed',recovered
 assert calls==['a1','coord-own2']
 with real_env.SessionLocal() as db:assert db.query(AuditLog).filter_by(action=coordination.FINAL_ACTION).count()==1


def test_final_outcome_binds_recorded_provenance_and_never_invents_a_served_model(real_env,monkeypatch):
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 result=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert result['data']['status']=='completed',result
 assert all(x['model_provenance']=={'source':'unknown'} for x in result['data']['agent_results'])
 child=result['data']['agent_results'][0]
 with real_env.SessionLocal() as peer:
  execution=peer.get(AgentExecution,child['execution_id']);metadata=dict(execution.metadata_json);metadata['model_provenance']={'provider':'controlled-peer','model':'controlled-peer-model','source':'runtime_result'};execution.metadata_json=metadata;peer.commit()
 with real_env.db_session() as db:read=read_original_coordination(db,user_id='member-1',operation_id=first['operation_id'])
 assert read['status']=='committed_unverified',read
 assert calls==['a1','coord-own2']


def test_private_completed_execution_change_refutes_original_without_exposing_private_fields(real_env,monkeypatch):
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 result=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert result['data']['status']=='completed',result
 assert 'child_state' not in json.dumps(result)
 child=result['data']['agent_results'][0]
 with real_env.SessionLocal() as peer:
  peer.get(AgentExecution,child['execution_id']).error_message='Synthetic peer failure material';peer.commit()
 with real_env.db_session() as db:read=read_original_coordination(db,user_id='member-1',operation_id=first['operation_id'])
 assert read['status']=='committed_unverified',read
 assert 'Synthetic peer failure material' not in json.dumps(read)
 assert calls==['a1','coord-own2']

@pytest.mark.parametrize('stopped_agent',['a1','coord-own2'])
@pytest.mark.parametrize('terminal',['failed','cancelled'])
def test_terminal_child_without_execution_seals_original_outcome_once(real_env,monkeypatch,stopped_agent,terminal):
 """Canonical admission/finish; transport refuses before an execution exists."""
 import api.agent_routes as routes
 import core.canvas_coordination_execution as coordination
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 dispatch=routes._dispatch_admitted_run;dispatches=[]
 async def transport(agent_id,parameters,job_id,prior_status,bind,**kwargs):
  dispatches.append(agent_id)
  if agent_id==stopped_agent:
   outcome=routes._execution_outcome({'status':terminal})
   assert routes._finish_job(job_id,outcome,bind,agent_id=agent_id)==outcome['job_status']
   routes._restore_agent_status(agent_id,prior_status,bind)
   return
  return await dispatch(agent_id,parameters,job_id,prior_status,bind,**kwargs)
 monkeypatch.setattr(routes,'_dispatch_admitted_run',transport)
 result=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 expected='cancelled' if terminal=='cancelled' else 'partial' if stopped_agent=='coord-own2' else 'failed'
 assert result['status']=='verified' and result['data']['status']==expected,result
 assert result['data']['success'] is False
 expected_calls=[] if stopped_agent=='a1' else ['a1']
 assert calls==expected_calls
 with real_env.SessionLocal() as db:
  assert db.query(AuditLog).filter_by(action=coordination.FINAL_ACTION).count()==1
  root=db.query(TaskOperationRecord).filter_by(operation_type='canvas:coordination').one()
  assert root.status==expected and root.result_json['outcome']==result['data']
  assert db.query(AgentExecution).count()==len(expected_calls)
  job=db.query(AgentJob).filter_by(agent_id=stopped_agent).one()
  assert not json.loads(job.result_summary).get('execution_id')
 with real_env.db_session() as db:
  assert read_original_coordination(db,user_id='member-1',operation_id=first['operation_id'])['data']==result['data']
 replay=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert replay['data']==result['data'] and calls==expected_calls
 assert dispatches==(['a1'] if stopped_agent=='a1' else ['a1','coord-own2'])
 with real_env.SessionLocal() as peer:
  job=peer.query(AgentJob).filter_by(agent_id=stopped_agent).one();job.status='pending';peer.commit()
 with real_env.db_session() as db:
  changed=read_original_coordination(db,user_id='member-1',operation_id=first['operation_id'])
  assert changed['status']=='committed_unverified' and changed['verification']['replay']=='do_not_repeat',changed
 assert calls==expected_calls


@pytest.mark.parametrize('change_after_resume',[None,'actor','canvas'])
def test_public_information_answer_advances_original_coordination_without_manual_retry(real_env,monkeypatch,change_after_resume):
 from core.react_models import InformationWaitRequest
 from core.models import User
 from tests.test_agent_run_outcome_join_contract import _client
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 async def reasoning(self,task_input,memory,history,context=None,utility_delta=None):
  calls.append(self.id);inputs[self.id]=json.loads(task_input)
  if self.id=='a1' and calls.count('a1')==1:
   return ReActStep(thought='Need a fact before continuing',information_wait=InformationWaitRequest(question='What is the missing value?',missing_fact='requested_value'))
  if self.id=='a1' and change_after_resume:
   with real_env.SessionLocal() as peer:
    if change_after_resume=='actor':peer.get(User,'member-1').status='inactive'
    else:peer.get(Canvas,'work-canvas').content={'peer_source':'changed while resumed'}
    peer.commit()
  return ReActStep(thought='Use actual completed work',final_answer='Actual resumed output: '+self.id)
 monkeypatch.setattr('core.generic_agent.GenericAgent._react_step',reasoning)
 initial=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert initial['status']=='verified' and initial['data']['status']=='waiting',initial
 assert calls==['a1']
 job_id=initial['data']['agent_results'][0]['job_id']
 with real_env.SessionLocal() as db:
  job=db.get(AgentJob,job_id);payload=json.loads(job.result_summary);execution_id=payload['execution_id'];correlation=payload['wait_receipt']['correlation_id']
  assert db.query(AgentJob).count()==db.query(AgentExecution).count()==1
 response=_client(real_env).post('/api/agents/a1/jobs/'+job_id+'/answer',json={'answer':'The requested value is 42','correlation_id':correlation})
 if change_after_resume:
  # The peer change occurs INSIDE resumed reasoning, before its result can
  # be certified. Current authority must explicitly refuse that completion.
  assert response.status_code==409,response.text
  assert response.json()['error']['code']=='AGENT_EXECUTION_NOT_SUCCESSFUL'
  assert response.json()['data']['reason']=='execution_authority_denied'
 else:
  assert response.status_code in (200,202),response.text
 with real_env.db_session() as db:
  completed=read_original_coordination(db,user_id='member-1',operation_id=first['operation_id'])
 if change_after_resume:
  assert completed['status']!='verified',completed
  assert completed['verification']['effect'] in ('committed','unknown'),completed
  assert completed['verification']['replay']=='do_not_repeat'
  assert calls==['a1','a1']
  with real_env.SessionLocal() as db:
   assert db.query(AgentJob).count()==db.query(AgentExecution).count()==1
   if change_after_resume=='actor':assert db.get(User,'member-1').status=='inactive'
   else:assert db.get(Canvas,'work-canvas').content=={'peer_source':'changed while resumed'}
  assert response.json()['data']['coordination']['status']=='committed_unverified',response.text
  return
 assert completed['status']=='verified' and completed['data']['status']=='completed',completed
 assert calls==['a1','a1','coord-own2']
 assert inputs['coord-own2']['prior_specialist_outputs']==[{'agent_id':'a1','output':'Actual resumed output: a1'}]
 with real_env.SessionLocal() as db:
  assert db.query(AgentJob).count()==db.query(AgentExecution).count()==2
  assert json.loads(db.get(AgentJob,job_id).result_summary)['execution_id']==execution_id
 replay=_client(real_env).post('/api/agents/a1/jobs/'+job_id+'/answer',json={'answer':'The requested value is 42','correlation_id':correlation})
 assert replay.status_code in (200,202),replay.text
 assert calls==['a1','a1','coord-own2']

@pytest.mark.parametrize('foreign_part',['agent','workspace','tenant'])
def test_failed_child_cannot_join_foreign_execution_before_parent_finalization(real_env,monkeypatch,foreign_part):
 import api.agent_routes as routes
 import core.canvas_coordination_execution as coordination
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 async def foreign_result(agent_id,parameters,job_id,prior_status,bind,**kwargs):
  assert agent_id=='a1'
  outcome=routes._execution_outcome({'status':'failed'})
  assert routes._finish_job(job_id,outcome,bind,agent_id=agent_id)=='failed'
  routes._restore_agent_status(agent_id,prior_status,bind)
  with real_env.SessionLocal() as peer:
   peer.add(AgentExecution(id='peer-execution',agent_id='a2' if foreign_part=='agent' else 'a1',workspace_id='ws2' if foreign_part=='workspace' else 'ws1',tenant_id='t2' if foreign_part=='tenant' else 't1',status='failed',output_summary='Private peer result'))
   job=peer.get(AgentJob,job_id);payload=json.loads(job.result_summary);payload.update(execution_id='peer-execution',dispatch_execution_id='peer-execution');job.result_summary=json.dumps(payload,sort_keys=True);peer.commit()
 monkeypatch.setattr(routes,'_dispatch_admitted_run',foreign_result)
 result=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert result['status']=='committed_unverified',result
 assert result['verification']['replay']=='do_not_repeat'
 assert calls==[] and 'Private peer result' not in json.dumps(result)
 with real_env.SessionLocal() as db:
  assert db.query(AgentJob).count()==db.query(AgentExecution).count()==1
  assert db.query(AuditLog).filter_by(action=coordination.FINAL_ACTION).count()==0
  assert db.get(AgentExecution,'peer-execution').output_summary=='Private peer result'


def test_same_scope_execution_substitution_cannot_supply_later_specialist_work(real_env,monkeypatch):
 import copy
 import api.agent_routes as routes
 import core.canvas_coordination_execution as coordination
 from tests.test_agent_run_outcome_join_contract import _client
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 dispatch=routes._dispatch_admitted_run;original_ids=[]
 async def finish_then_relink(agent_id,parameters,job_id,*args,**kwargs):
  result=await dispatch(agent_id,parameters,job_id,*args,**kwargs)
  if agent_id=='a1':
   with real_env.SessionLocal() as peer:
    job=peer.get(AgentJob,job_id);payload=json.loads(job.result_summary);original=peer.get(AgentExecution,payload['execution_id']);original_ids.append(original.id)
    metadata=copy.deepcopy(original.metadata_json);metadata['public_output'].update(execution_id='same-scope-peer-execution',output='Different task output from a peer execution')
    peer.add(AgentExecution(id='same-scope-peer-execution',agent_id=original.agent_id,workspace_id=original.workspace_id,tenant_id=original.tenant_id,status=original.status,input_summary='Different original task',output_summary='Different task output from a peer execution',metadata_json=metadata))
    payload.update(execution_id='same-scope-peer-execution',dispatch_execution_id='same-scope-peer-execution');job.result_summary=json.dumps(payload,sort_keys=True);peer.commit()
  return result
 monkeypatch.setattr(routes,'_dispatch_admitted_run',finish_then_relink)
 result=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert calls==['a1'],result
 assert result['status']=='committed_unverified' and result['verification']['replay']=='do_not_repeat',result
 assert 'Different task output' not in json.dumps(result)
 with real_env.SessionLocal() as db:
  assert db.query(AgentJob).count()==1 and db.query(AgentExecution).count()==2
  assert db.get(AgentExecution,original_ids[0]).metadata_json['public_output']['output']=='Actual controlled output: a1'
  assert db.get(AgentExecution,'same-scope-peer-execution').metadata_json['public_output']['output']=='Different task output from a peer execution'
  assert db.query(AuditLog).filter_by(action=coordination.FINAL_ACTION).count()==0
  job_id=db.query(AgentJob).one().id
 read=_client(real_env).get('/api/agents/a1/jobs/'+job_id)
 assert read.status_code==404 and 'Different task output' not in read.text,read.text


def test_competing_dispatcher_cannot_enter_same_child_twice(real_env,monkeypatch):
 import api.agent_routes as routes
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 async def run():
  started=asyncio.Event();release=asyncio.Event()
  async def reasoning(self,task_input,memory,history,context=None,utility_delta=None):
   calls.append(self.id)
   if self.id=='a1' and calls.count('a1')==1:
    started.set();await release.wait()
   return ReActStep(thought='Only the original dispatcher owns work',final_answer='Actual controlled output: '+self.id)
  monkeypatch.setattr('core.generic_agent.GenericAgent._react_step',reasoning)
  owner=asyncio.create_task(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
  await asyncio.wait_for(started.wait(),15)
  try:
   with real_env.SessionLocal() as db:
    job=db.query(AgentJob).filter_by(agent_id='a1').one();payload=json.loads(job.result_summary);job_id=job.id
   await routes._dispatch_admitted_run('a1',payload['resume_parameters'],job_id,payload['prior_status'],real_env.engine,actor_id='member-1')
   assert calls==['a1']
  finally:
   release.set();result=await owner
  assert result['status']=='verified' and result['data']['status']=='completed',result
  assert calls==['a1','coord-own2']
  with real_env.SessionLocal() as db:assert db.query(AgentJob).count()==db.query(AgentExecution).count()==2
 asyncio.run(run())


def test_business_parameters_cannot_assign_coordinated_execution_identity(real_env):
 from tests.test_agent_run_outcome_join_contract import _run
 claimed='11111111-1111-4111-8111-111111111111'
 response=_run(real_env,operation_id='ordinary-execution-identity',parameters={'sync':True,'task_input':'Ordinary controlled work','coordination_execution_id':claimed,'resource_binding':{'coordination_operation_id':'foreign-parent','coordination_execution_id':claimed}})
 assert response.status_code==200,response.text
 data=response.json()['data'];assert data['execution_id']!=claimed
 with real_env.SessionLocal() as db:
  job=db.get(AgentJob,data['job_id']);payload=json.loads(job.result_summary)
  assert not payload.get('resource_binding')
  assert payload['dispatch_execution_id']==data['execution_id']
  assert db.get(AgentExecution,claimed) is None


def test_legacy_unstarted_plan_stays_readable_but_cannot_receive_new_execution_ids(real_env,monkeypatch):
 import copy
 import core.canvas_coordination_execution as coordination
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 # Represent the previously issued schema-1 intent: the same signed material,
 # before child execution UUIDs existed. This is not an untrusted API edit.
 with real_env.SessionLocal() as db:
  record=db.query(TaskOperationRecord).filter_by(operation_type='canvas:coordination').one()
  material=copy.deepcopy(record.result_json)
  for child in material['plan']['children']:child.pop('execution_id')
  record.result_json=material;db.flush()
  row=db.get(AuditLog,first['operation_id']);metadata=json.loads(row.metadata_json)
  metadata['result_digest']=coordination.decisions._state_digest(coordination._material(db,record.id))
  metadata['receipt_seal']=coordination.decisions._feedback_receipt_seal(row,metadata)
  row.metadata_json=json.dumps(metadata,sort_keys=True);db.commit()
 with real_env.db_session() as db:
  read=read_original_coordination(db,user_id='member-1',operation_id=first['operation_id'])
  assert read['status']=='verified' and read['data']['status']=='admitted',read
 result=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert result['status']=='committed_unverified' and result['verification']['replay']=='do_not_repeat',result
 assert calls==[]
 with real_env.SessionLocal() as db:
  assert db.query(AgentJob).count()==db.query(AgentExecution).count()==0
  assert db.query(AuditLog).count()==1
  assert all('execution_id' not in child for child in db.query(TaskOperationRecord).one().result_json['plan']['children'])

@pytest.mark.parametrize('when',['before_child_admission','before_initial_claim'])
def test_existing_planned_execution_is_never_overwritten_or_regenerated(real_env,monkeypatch,when):
 import api.agent_routes as routes
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 with real_env.SessionLocal() as db:
  planned=db.query(TaskOperationRecord).one().result_json['plan']['children'][0]['execution_id']
 def seed_peer():
  with real_env.SessionLocal() as peer:
   peer.add(AgentExecution(id=planned,agent_id='a1',workspace_id='ws1',tenant_id='t1',status='completed',input_summary='Previously committed peer task',output_summary='Existing peer result',metadata_json={'public_output':{'schema':1,'status':'completed','execution_id':planned,'output':'Existing peer result'}}));peer.commit()
 if when=='before_child_admission':seed_peer()
 else:
  dispatch=routes._dispatch_admitted_run
  async def seed_before_claim(agent_id,parameters,job_id,*args,**kwargs):
   assert agent_id=='a1';seed_peer();return await dispatch(agent_id,parameters,job_id,*args,**kwargs)
  monkeypatch.setattr(routes,'_dispatch_admitted_run',seed_before_claim)
 result=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert calls==[],result
 assert result['status']=='committed_unverified' and result['verification']['replay']=='do_not_repeat',result
 with real_env.SessionLocal() as db:
  peer=db.get(AgentExecution,planned)
  assert peer.output_summary==peer.metadata_json['public_output']['output']=='Existing peer result'
  assert db.query(AgentExecution).count()==1
  assert db.query(AgentJob).count()==(0 if when=='before_child_admission' else 1)


@pytest.mark.parametrize('profile',['personal_null','admin_legacy_empty_workspace','member_legacy_null_registry'])
def test_actual_specialist_results_follow_canonical_personal_and_legacy_namespace(real_env,monkeypatch,profile):
 from core.models import User,Tenant,Workspace
 scope=('t1','ws1')
 with real_env.SessionLocal() as db:
  user=db.get(User,'member-1');agent=db.get(AgentRegistry,'a1')
  if profile=='personal_null':
   db.add(Tenant(id='default',name='Personal',subdomain='personal-controlled'))
   db.add(Workspace(id='default',name='Personal',tenant_id='default'))
   user.tenant_id=None;user.workspace_id=None;agent.tenant_id=None;agent.workspace_id=None;scope=('default','default')
  elif profile=='admin_legacy_empty_workspace':user.role='admin';agent.workspace_id=''
  else:agent.tenant_id=None;agent.workspace_id=None
  db.commit()
 task,calls,inputs,first=_prepare(real_env,monkeypatch,scope=scope)
 result=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert result['status']=='verified' and result['data']['status']=='completed',result
 assert calls==['a1','coord-own2']
 assert inputs['coord-own2']['prior_specialist_outputs']==[{'agent_id':'a1','output':'Actual controlled output: a1'}]
 with real_env.db_session() as db:
  assert read_original_coordination(db,user_id='member-1',operation_id=first['operation_id'])['data']==result['data']
 replay=asyncio.run(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
 assert replay['data']==result['data'] and calls==['a1','coord-own2']
 with real_env.SessionLocal() as db:assert db.query(AgentExecution).count()==db.query(AgentJob).count()==2


def test_completed_child_and_parent_remain_readable_while_next_original_child_runs(real_env,monkeypatch):
 from tests.test_agent_run_outcome_join_contract import _client
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 from core.generic_agent import GenericAgent
 original_reasoning=GenericAgent._react_step
 async def run():
  started=asyncio.Event();release=asyncio.Event()
  async def reasoning(self,*args,**kwargs):
   if self.id=='coord-own2':started.set();await release.wait()
   return await original_reasoning(self,*args,**kwargs)
  monkeypatch.setattr(GenericAgent,'_react_step',reasoning)
  owner=asyncio.create_task(execute_original_sequential(user_id='member-1',operation_id=first['operation_id'],db_factory=real_env.db_session))
  await asyncio.wait_for(started.wait(),15)
  try:
   with real_env.SessionLocal() as db:job_id=db.query(AgentJob).filter_by(agent_id='a1').one().id
   child=_client(real_env).get('/api/agents/a1/jobs/'+job_id)
   with real_env.db_session() as db:parent=read_original_coordination(db,user_id='member-1',operation_id=first['operation_id'])
   assert parent['status']=='verified' and parent['data']['status']=='running',{'parent':parent,'child_status':child.status_code}
   assert parent['data']['agent_results'][0]['output']=='Actual controlled output: a1'
   assert child.status_code==200 and child.json()['data']['result']['output']=='Actual controlled output: a1',child.text
   assert calls==['a1']
  finally:release.set();result=await owner
  assert result['data']['status']=='completed' and calls==['a1','coord-own2'],result
 asyncio.run(run())
