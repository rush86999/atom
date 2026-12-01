"""Public dynamic routing must perform work and cannot plan over foreign hires."""
import json
import pytest
from core.models import AgentJob,AgentExecution,AuditLog,TaskOperationRecord
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_canvas_coordination_canonical_work import _prepare
from tests.test_canvas_coordination_public_work import _public_client


def capture(real_env,tmp_path,response,calls,planning):
 try:body=response.json()
 except ValueError:body=response.text[:200]
 with real_env.SessionLocal() as db:
  data={'http_status':response.status_code,'body':body,'calls':list(calls),'planning':list(planning),
        'jobs':db.query(AgentJob).count(),'executions':db.query(AgentExecution).count(),
        'plans':db.query(TaskOperationRecord).count(),'audits':db.query(AuditLog).count()}
 (tmp_path/'dynamic-boundary.json').write_text(json.dumps(data,indent=2)+'\n')
 return data


def test_flag_off_dynamic_executes_original_work_and_binds_requested_strategy(real_env,monkeypatch,tmp_path):
 import core.dytopo_router as topology
 monkeypatch.setattr(topology,'DYTOPO_ROUTING_ENABLED',False)
 task,calls,inputs,_=_prepare(real_env,monkeypatch,admit=False)
 client=_public_client(real_env)
 params={'task':task,'coordination_strategy':'dynamic','operation_id':'dynamic-off-original'}
 first=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['a1','coord-own2'])
 data=capture(real_env,tmp_path,first,calls,[])
 assert first.status_code==200,data
 report=first.json()['data']
 assert report['status']=='completed' and report['success'] is True,data
 assert report['coordination_type']=='sequential'
 assert calls==['a1','coord-own2'] and data['jobs']==data['executions']==2
 assert inputs['coord-own2']['prior_specialist_outputs']==[{'agent_id':'a1','output':report['agent_results'][0]['output']}]
 repeated=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['a1','coord-own2'])
 assert repeated.status_code==200 and repeated.json()['data']==report,repeated.text
 changed=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params={**params,'coordination_strategy':'sequential'},json=['a1','coord-own2'])
 assert changed.status_code==409,changed.text
 assert changed.json()['detail']['verification']['replay']=='do_not_repeat'
 assert calls==['a1','coord-own2']


def test_enabled_dynamic_refuses_foreign_agent_before_any_planner_call(real_env,monkeypatch,tmp_path):
 import core.dytopo_router as topology
 import core.llm_service as llm
 monkeypatch.setattr(topology,'DYTOPO_ROUTING_ENABLED',True)
 task,calls,_,_=_prepare(real_env,monkeypatch,admit=False)
 planning=[]
 class Planner:
  def __init__(self,**kwargs):planning.append({'stage':'planner_constructed'})
  async def compute_round_topology(self,**kwargs):
   planning.append({'stage':'planner_called','agents':[a.id for a in kwargs['specialists']]})
   return {'adjacency':{'a2':[]},'enabled':True,'round':1}
 def service(*args,**kwargs):planning.append({'stage':'llm_constructed'});return object()
 monkeypatch.setattr(topology,'DyTopoRouter',Planner)
 monkeypatch.setattr(llm,'LLMService',service)
 response=_public_client(real_env).post('/api/agent-coordination/canvas/work-canvas/coordinate',
  params={'task':task,'coordination_strategy':'dynamic','operation_id':'dynamic-foreign'},json=['a2'])
 data=capture(real_env,tmp_path,response,calls,planning)
 assert response.status_code==404,data
 assert planning==calls==[]
 assert data['jobs']==data['executions']==data['plans']==data['audits']==0


def test_unsupported_strategy_is_typed_validation_without_effect(real_env,monkeypatch,tmp_path):
 task,calls,_,_=_prepare(real_env,monkeypatch,admit=False)
 response=_public_client(real_env).post('/api/agent-coordination/canvas/work-canvas/coordinate',
  params={'task':task,'coordination_strategy':'not-supported','operation_id':'dynamic-invalid'},json=['a1'])
 data=capture(real_env,tmp_path,response,calls,[])
 assert response.status_code==422,data
 assert calls==[] and data['jobs']==data['executions']==data['plans']==data['audits']==0
