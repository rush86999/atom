"""Actual public specialty selection and durable strategy contribution joins."""
import json
import pytest
from core.models import AgentRegistry,AgentJob,AgentExecution,AuditLog,CoordinatedStrategy,StrategyContribution,AgentCanvasPresence,TaskOperationRecord
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_canvas_coordination_canonical_work import _prepare
from tests.test_canvas_coordination_public_work import _public_client


def _capture(real_env,tmp_path,response,calls):
 with real_env.SessionLocal() as db:
  material={'http_status':response.status_code,'body':response.json(),'calls':list(calls),
   'strategies':[{'id':r.id,'tenant_id':r.tenant_id,'status':r.status,'objective':r.objective} for r in db.query(CoordinatedStrategy).all()],
   'contributions':[{'strategy_id':r.strategy_id,'agent_id':r.agent_id,'specialty':r.specialty,'content':r.content,'status':r.status} for r in db.query(StrategyContribution).all()],
   'presence':[{'agent_id':r.agent_id,'canvas_id':r.canvas_id,'tenant_id':r.tenant_id} for r in db.query(AgentCanvasPresence).all()],
   'audits':db.query(AuditLog).count(),'jobs':db.query(AgentJob).count(),'executions':db.query(AgentExecution).count(),'plans':db.query(TaskOperationRecord).count()}
 (tmp_path/'strategy-boundary.json').write_text(json.dumps(material,indent=2)+'\n')
 return material


def test_foreign_specialty_cannot_be_recruited_to_owned_canvas(real_env,monkeypatch,tmp_path):
 task,calls,_,_=_prepare(real_env,monkeypatch,admit=False)
 with real_env.SessionLocal() as db:
  db.get(AgentRegistry,'a1').category='other';db.get(AgentRegistry,'coord-own2').category='other'
  db.get(AgentRegistry,'a2').category='finance';db.commit()
 response=_public_client(real_env).post('/api/agent-coordination/canvas/work-canvas/coordinate',params={'task':task,'coordination_strategy':'coordinated_strategy','operation_id':'strategy-foreign'},json=['finance'])
 material=_capture(real_env,tmp_path,response,calls)
 assert response.status_code==404,material
 assert material['strategies']==material['contributions']==material['presence']==[]
 assert material['audits']==material['jobs']==material['executions']==material['plans']==0
 assert calls==[]


def test_missing_specialty_refuses_before_strategy_or_presence_effect(real_env,monkeypatch,tmp_path):
 task,calls,_,_=_prepare(real_env,monkeypatch,admit=False)
 response=_public_client(real_env).post('/api/agent-coordination/canvas/work-canvas/coordinate',params={'task':task,'coordination_strategy':'coordinated_strategy','operation_id':'strategy-missing'},json=['operations','missing-specialty'])
 material=_capture(real_env,tmp_path,response,calls)
 assert response.status_code==404,material
 assert material['strategies']==material['contributions']==material['presence']==[]
 assert material['audits']==material['jobs']==material['executions']==material['plans']==0
 assert calls==[]


def test_public_strategy_executes_owned_roster_and_joins_actual_contributions(real_env,monkeypatch,tmp_path):
 task,calls,inputs,_=_prepare(real_env,monkeypatch,long=True,admit=False)
 with real_env.SessionLocal() as db:db.get(AgentRegistry,'coord-own2').category='finance';db.commit()
 client=_public_client(real_env);params={'task':task,'coordination_strategy':'coordinated_strategy','operation_id':'strategy-actual'}
 response=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['operations','finance'])
 material=_capture(real_env,tmp_path,response,calls)
 assert response.status_code==200,material
 report=response.json()['data']
 assert report['status']=='completed' and report['success'] is True,material
 assert report['coordination_type']=='coordinated_strategy'
 assert calls==['a1','coord-own2']
 assert material['jobs']==material['executions']==2
 assert len(material['strategies'])==1 and material['strategies'][0]['status']=='executed'
 assert material['strategies'][0]['objective']==task
 assert len(material['contributions'])==2
 by_agent={c['agent_id']:c for c in material['contributions']}
 for result in report['agent_results']:
  assert by_agent[result['agent_id']]['content']['proposal']==result['output']
  assert by_agent[result['agent_id']]['status']=='final'
 repeated=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['operations','finance'])
 assert repeated.status_code==200,repeated.text
 assert repeated.json()['data']==report and calls==['a1','coord-own2']
 with real_env.SessionLocal() as db:assert db.query(CoordinatedStrategy).count()==1 and db.query(StrategyContribution).count()==2
