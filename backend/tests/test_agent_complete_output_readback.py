"""Real public worker/readback output durability; reasoning controlled."""
import asyncio
import json
import pytest
from core.models import AgentExecution
from sqlalchemy import update
from core.react_models import ReActStep
from tests.test_agent_run_outcome_join_contract import real_env,_run,_client

@pytest.fixture(autouse=True)
def no_network_transport(monkeypatch):
 import socket
 def denied(*args,**kwargs):
  raise AssertionError('Network transport is prohibited in controlled output tests')
 monkeypatch.setattr(socket.socket,'connect',denied)
 monkeypatch.setattr(socket.socket,'connect_ex',denied)
 monkeypatch.setattr(socket,'getaddrinfo',denied)


@pytest.mark.parametrize('long',[False,True])
def test_real_worker_job_readback_keeps_complete_answer(real_env,monkeypatch,tmp_path,long):
 expected=('Synthetic section: useful result.\n'*80+'FINAL-DELIVERABLE-MARKER') if long else 'Short synthetic result.'
 calls=[]
 async def reasoning(self,*args,**kwargs):
  calls.append(True)
  return ReActStep(thought='Synthetic output durability',final_answer=expected)
 monkeypatch.setattr('core.generic_agent.GenericAgent._react_step',reasoning)
 first=_run(real_env,parameters={'sync':True,'task_input':'Synthetic complete deliverable'},operation_id='complete-output-original')
 assert first.status_code==200,first.text
 data=first.json()['data'];assert data['result']['output']==expected,first.text
 recovered=_client(real_env).get('/api/agents/a1/jobs/'+data['job_id'])
 with real_env.SessionLocal() as db:
  execution=db.get(AgentExecution,data['execution_id'])
  capture={'long':long,'post_status':first.status_code,'read_status':recovered.status_code,'expected_characters':len(expected),'summary_characters':len(execution.output_summary or ''),'metadata_keys':sorted((execution.metadata_json or {}).keys()),'returned':recovered.json(),'reasoning_calls':len(calls)}
 (tmp_path/'full-output-readback.json').write_text(json.dumps(capture,indent=2)+'\n')
 assert recovered.status_code==200,recovered.text
 assert recovered.json()['data']['result']['output']==expected,recovered.text
 assert len(calls)==1


def _complete(env,monkeypatch,output='Synthetic durable output'):
 calls=[];runners=[]
 async def reasoning(self,*args,**kwargs):
  calls.append(True);runners.append(self)
  return ReActStep(thought='Controlled complete output',final_answer=output)
 monkeypatch.setattr('core.generic_agent.GenericAgent._react_step',reasoning)
 response=_run(env,parameters={'sync':True,'task_input':'Synthetic complete output'},operation_id='full-output-original')
 assert response.status_code==200,response.text
 return response.json()['data'],calls,runners

def _read(env,data):
 response=_client(env).get('/api/agents/a1/jobs/'+data['job_id'])
 assert response.status_code==200,response.text
 return response.json()['data']

def test_readback_does_not_silently_cap_a_large_public_answer(real_env,monkeypatch):
 expected='Synthetic result section.\n'*1000+'COMPLETE-END'
 assert len(expected)>20000
 data,calls,_=_complete(real_env,monkeypatch,expected)
 assert _read(real_env,data)['result']=={'status':'success','output':expected}
 assert _read(real_env,data)['result']['output']==expected
 assert len(calls)==1

def test_historical_summary_is_explicitly_incomplete_without_regeneration(real_env,monkeypatch):
 data,calls,_=_complete(real_env,monkeypatch,'Synthetic historical answer. '*80)
 with real_env.SessionLocal() as db:
  row=db.get(AgentExecution,data['execution_id']);metadata=dict(row.metadata_json or {});metadata.pop('public_output');row.metadata_json=metadata;summary=row.output_summary;db.commit()
 result=_read(real_env,data)
 assert result['result']['output']==summary
 assert result['result']['output_complete'] is False
 assert result['result_status']=='summary_only' and result['do_not_repeat'] is True
 assert result['requires_reconciliation'] is True
 assert len(calls)==1

@pytest.mark.parametrize('field,value',[('schema',0),('schema',True),('execution_id','foreign-execution'),('status','failed'),('output',None)])
def test_malformed_public_record_never_falls_back_to_a_success_summary(real_env,monkeypatch,field,value):
 data,calls,_=_complete(real_env,monkeypatch)
 with real_env.SessionLocal() as db:
  row=db.get(AgentExecution,data['execution_id']);metadata=dict(row.metadata_json);public=dict(metadata['public_output']);public[field]=value;metadata['public_output']=public
  # Python considers True == 1; force the physical JSON change so the
  # corruption twin cannot pass against an unchanged integer schema.
  db.execute(update(AgentExecution).where(AgentExecution.id==row.id)
   .values(metadata_json=metadata).execution_options(synchronize_session=False))
  db.commit()
 result=_read(real_env,data)
 assert 'result' not in result
 assert result['result_status']=='unavailable' and result['do_not_repeat'] is True
 assert result['requires_reconciliation'] is True
 assert len(calls)==1

@pytest.mark.parametrize('status',['failed','cancelled','waiting'])
def test_non_success_execution_cannot_expose_stale_success_text(real_env,monkeypatch,status):
 data,calls,_=_complete(real_env,monkeypatch)
 with real_env.SessionLocal() as db:
  row=db.get(AgentExecution,data['execution_id']);row.status=status;db.commit()
 result=_read(real_env,data)
 assert 'result' not in result and result['result_status']=='unavailable'
 assert len(calls)==1

@pytest.mark.parametrize('status',['waiting','failed'])
def test_producer_clears_prior_public_output_on_non_success_update(real_env,monkeypatch,status):
 data,calls,runners=_complete(real_env,monkeypatch)
 saved=asyncio.run(runners[0]._persist_execution_record('Synthetic original',
  {'status':status,'output':'Synthetic non-success text'},
  {'execution_id':data['execution_id'],'workspace_id':'ws1','tenant_id':'t1'},force=True))
 assert saved is True
 with real_env.SessionLocal() as db:
  row=db.get(AgentExecution,data['execution_id']);assert row.status==status
  assert 'public_output' not in (row.metadata_json or {})
 assert len(calls)==1


@pytest.mark.parametrize('field',['workspace_id','tenant_id'])
def test_missing_execution_scope_cannot_certify_scoped_output(real_env,monkeypatch,field):
 data,calls,_=_complete(real_env,monkeypatch)
 with real_env.SessionLocal() as db:
  db.execute(update(AgentExecution).where(AgentExecution.id==data['execution_id'])
   .values(**{field:None}).execution_options(synchronize_session=False));db.commit()
 result=_read(real_env,data)
 assert 'result' not in result
 assert result['result_status']=='unavailable' and result['do_not_repeat'] is True
 assert len(calls)==1

@pytest.mark.parametrize('field,value',[('agent_id','a2'),('workspace_id','ws2'),('tenant_id','t2'),('workspace_id',None)])
def test_producer_preserves_foreign_or_unscoped_execution_row(real_env,monkeypatch,field,value):
 data,calls,runners=_complete(real_env,monkeypatch)
 def material(row):
  return {key:getattr(row,key) for key in ['agent_id','workspace_id','tenant_id','status','output_summary','metadata_json','completed_at']}
 with real_env.SessionLocal() as db:
  db.execute(update(AgentExecution).where(AgentExecution.id==data['execution_id'])
   .values(**{field:value}).execution_options(synchronize_session=False));db.commit()
  before=material(db.get(AgentExecution,data['execution_id']))
 saved=asyncio.run(runners[0]._persist_execution_record('Synthetic unrelated input',
  {'status':'success','output':'DO-NOT-OVERWRITE-PEER'},
  {'execution_id':data['execution_id'],'workspace_id':'ws1','tenant_id':'t1'},force=True))
 with real_env.SessionLocal() as db:
  after=material(db.get(AgentExecution,data['execution_id']))
 assert saved is False
 assert after==before
 assert len(calls)==1


@pytest.mark.parametrize('tenant',[None,'t1'])
def test_exact_nullable_scope_remains_valid_for_internal_output_writer_and_reader(real_env,monkeypatch,tenant):
 data,calls,runners=_complete(real_env,monkeypatch)
 with real_env.SessionLocal() as db:
  db.execute(update(AgentExecution).where(AgentExecution.id==data['execution_id'])
   .values(tenant_id=tenant).execution_options(synchronize_session=False));db.commit()
 saved=asyncio.run(runners[0]._persist_execution_record('Synthetic exact scope',
  {'status':'success','output':'Exact nullable scope output'},
  {'execution_id':data['execution_id'],'workspace_id':'ws1','tenant_id':tenant},force=True))
 assert saved is True
 from api.agent_routes import _durable_public_result
 recovered=_durable_public_result(real_env.engine,data['execution_id'],agent_id='a1',
  namespace={'workspace_id':'ws1','tenant_id':tenant})
 assert recovered=={'status':'success','output':'Exact nullable scope output'}
 assert len(calls)==1
