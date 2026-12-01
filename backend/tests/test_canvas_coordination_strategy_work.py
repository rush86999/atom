"""Actual public specialty selection and durable strategy contribution joins."""
import json
import pytest
from core.models import AgentRegistry,AgentJob,AgentExecution,AuditLog,CoordinatedStrategy,StrategyContribution,AgentCanvasPresence,TaskOperationRecord
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_canvas_coordination_canonical_work import _prepare
from tests.test_canvas_coordination_public_work import _public_client


@pytest.fixture(autouse=True)
def strategy_notifications(monkeypatch):
 events=[]
 async def notify(self,agent_id,canvas_id,tenant_id,role):
  events.append({'agent_id':agent_id,'canvas_id':canvas_id,'tenant_id':tenant_id,'role':role})
  return True
 monkeypatch.setattr('core.agent_coordination.MultiAgentCanvasService.broadcast_agent_join_to_canvas',notify)
 return events


def _capture(real_env,tmp_path,response,calls,notifications):
 with real_env.SessionLocal() as db:
  material={'http_status':response.status_code,'body':response.json(),'calls':list(calls),'notifications':list(notifications),
   'strategies':[{'id':r.id,'tenant_id':r.tenant_id,'status':r.status,'objective':r.objective} for r in db.query(CoordinatedStrategy).all()],
   'contributions':[{'strategy_id':r.strategy_id,'agent_id':r.agent_id,'specialty':r.specialty,'content':r.content,'status':r.status} for r in db.query(StrategyContribution).all()],
   'presence':[{'agent_id':r.agent_id,'canvas_id':r.canvas_id,'tenant_id':r.tenant_id} for r in db.query(AgentCanvasPresence).all()],
   'audits':db.query(AuditLog).count(),'jobs':db.query(AgentJob).count(),'executions':db.query(AgentExecution).count(),'plans':db.query(TaskOperationRecord).count()}
 (tmp_path/'strategy-boundary.json').write_text(json.dumps(material,indent=2)+'\n')
 return material


def test_foreign_specialty_cannot_be_recruited_to_owned_canvas(real_env,monkeypatch,tmp_path,strategy_notifications):
 task,calls,_,_=_prepare(real_env,monkeypatch,admit=False)
 with real_env.SessionLocal() as db:
  db.get(AgentRegistry,'a1').category='other';db.get(AgentRegistry,'coord-own2').category='other'
  db.get(AgentRegistry,'a2').category='finance';db.commit()
 response=_public_client(real_env).post('/api/agent-coordination/canvas/work-canvas/coordinate',params={'task':task,'coordination_strategy':'coordinated_strategy','operation_id':'strategy-foreign'},json=['finance'])
 material=_capture(real_env,tmp_path,response,calls,strategy_notifications)
 assert response.status_code==404,material
 assert material['strategies']==material['contributions']==material['presence']==[]
 assert material['audits']==material['jobs']==material['executions']==material['plans']==0
 assert calls==[] and strategy_notifications==[]


def test_missing_specialty_refuses_before_strategy_or_presence_effect(real_env,monkeypatch,tmp_path,strategy_notifications):
 task,calls,_,_=_prepare(real_env,monkeypatch,admit=False)
 response=_public_client(real_env).post('/api/agent-coordination/canvas/work-canvas/coordinate',params={'task':task,'coordination_strategy':'coordinated_strategy','operation_id':'strategy-missing'},json=['operations','missing-specialty'])
 material=_capture(real_env,tmp_path,response,calls,strategy_notifications)
 assert response.status_code==404,material
 assert material['strategies']==material['contributions']==material['presence']==[]
 assert material['audits']==material['jobs']==material['executions']==material['plans']==0
 assert calls==[] and strategy_notifications==[]


@pytest.mark.parametrize("first_agent",["a1","a-global"])
def test_public_strategy_executes_owned_roster_and_joins_actual_contributions(real_env,monkeypatch,tmp_path,first_agent,strategy_notifications):
 task,calls,inputs,_=_prepare(real_env,monkeypatch,long=True,admit=False)
 with real_env.SessionLocal() as db:
  db.get(AgentRegistry,first_agent).category='unique-first-specialty'
  db.get(AgentRegistry,'coord-own2').category='finance';db.commit()
 client=_public_client(real_env);params={'task':task,'coordination_strategy':'coordinated_strategy','operation_id':'strategy-actual'}
 response=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['unique-first-specialty','finance'])
 material=_capture(real_env,tmp_path,response,calls,strategy_notifications)
 assert response.status_code==200,material
 report=response.json()['data']
 assert report['status']=='completed' and report['success'] is True,material
 assert report['coordination_type']=='coordinated_strategy'
 assert calls==[first_agent,'coord-own2']
 assert [e['agent_id'] for e in strategy_notifications]==[first_agent,'coord-own2']
 assert material['jobs']==material['executions']==2
 assert len(material['strategies'])==1 and material['strategies'][0]['status']=='executed'
 assert material['strategies'][0]['objective']==task
 assert len(material['contributions'])==2
 by_agent={c['agent_id']:c for c in material['contributions']}
 for result in report['agent_results']:
  assert by_agent[result['agent_id']]['content']['proposal']==result['output']
  assert by_agent[result['agent_id']]['status']=='final'
 repeated=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['unique-first-specialty','finance'])
 assert repeated.status_code==200,repeated.text
 assert repeated.json()['data']==report and calls==[first_agent,'coord-own2']
 with real_env.SessionLocal() as db:assert db.query(CoordinatedStrategy).count()==1 and db.query(StrategyContribution).count()==2


def _setup_owned(real_env,monkeypatch):
 task,calls,inputs,_=_prepare(real_env,monkeypatch,admit=False)
 with real_env.SessionLocal() as db:
  db.get(AgentRegistry,'a1').category='unique-first-specialty'
  db.get(AgentRegistry,'coord-own2').category='finance';db.commit()
 return task,calls,_public_client(real_env)


def test_selection_trait_change_before_claim_preserves_peer_and_has_no_effect(real_env,monkeypatch,tmp_path,strategy_notifications):
 import core.canvas_coordination_execution as coordination
 task,calls,client=_setup_owned(real_env,monkeypatch)
 original=coordination.canvas_run_guard
 def changed(canvas_id,agents):
  guard=original(canvas_id,agents)
  def claim(db,actor,agent):
   with real_env.SessionLocal() as peer:
    peer.get(AgentRegistry,'a1').diversity_profile={'risk_profile':'peer-winner'};peer.commit()
   return guard(db,actor,agent)
  return claim
 monkeypatch.setattr(coordination,'canvas_run_guard',changed)
 response=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params={'task':task,'coordination_strategy':'coordinated_strategy','operation_id':'strategy-trait-race'},json=['unique-first-specialty','finance'])
 material=_capture(real_env,tmp_path,response,calls,strategy_notifications)
 assert response.status_code==409 and response.json()['detail']['verification']['effect']=='none',material
 assert material['strategies']==material['contributions']==material['presence']==[]
 assert material['plans']==material['audits']==material['jobs']==0
 assert calls==[] and strategy_notifications==[]
 with real_env.SessionLocal() as db:assert db.get(AgentRegistry,'a1').diversity_profile=={'risk_profile':'peer-winner'}


def test_strategy_admission_commit_failure_rolls_back_all_rows(real_env,monkeypatch,tmp_path,strategy_notifications):
 from sqlalchemy.exc import IntegrityError
 from core.database import get_db
 task,calls,client=_setup_owned(real_env,monkeypatch)
 def failing_db():
  with real_env.SessionLocal() as db:
   def failed():raise IntegrityError('synthetic strategy commit',{},Exception('synthetic'))
   monkeypatch.setattr(db,'commit',failed)
   yield db
 real_env.app.dependency_overrides[get_db]=failing_db
 response=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params={'task':task,'coordination_strategy':'coordinated_strategy','operation_id':'strategy-rollback'},json=['unique-first-specialty','finance'])
 material=_capture(real_env,tmp_path,response,calls,strategy_notifications)
 assert response.status_code==409 and response.json()['detail']['verification']['effect']=='none',material
 assert material['strategies']==material['contributions']==material['presence']==[]
 assert material['audits']==material['plans']==material['jobs']==material['executions']==0
 assert calls==[] and strategy_notifications==[]


def test_strategy_postcommit_readback_failure_keeps_original_and_never_dispatches(real_env,monkeypatch,tmp_path,strategy_notifications):
 from core import agent_decision_write_service as decisions
 from core.canvas_coordination_execution import ACTION
 task,calls,client=_setup_owned(real_env,monkeypatch)
 original=decisions._commit_and_verify
 def unavailable(db,**kwargs):
  if kwargs['expected']['action']==ACTION:kwargs['target_check']=lambda:False
  return original(db,**kwargs)
 monkeypatch.setattr(decisions,'_commit_and_verify',unavailable)
 response=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params={'task':task,'coordination_strategy':'coordinated_strategy','operation_id':'strategy-readback'},json=['unique-first-specialty','finance'])
 material=_capture(real_env,tmp_path,response,calls,strategy_notifications)
 assert response.status_code==503 and response.json()['detail']['verification']['effect']=='committed',material
 assert len(material['strategies'])==1 and len(material['presence'])==2
 assert material['plans']==material['audits']==1 and material['jobs']==material['executions']==0
 assert calls==[] and strategy_notifications==[]


@pytest.mark.parametrize('change',['contribution','strategy','presence','selection'])
def test_strategy_replay_never_overwrites_changed_original_rows(real_env,monkeypatch,change,strategy_notifications):
 task,calls,client=_setup_owned(real_env,monkeypatch)
 params={'task':task,'coordination_strategy':'coordinated_strategy','operation_id':'strategy-peer-reset'}
 first=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['unique-first-specialty','finance'])
 assert first.status_code==200 and first.json()['data']['status']=='completed',first.text
 with real_env.SessionLocal() as peer:
  if change=='contribution':peer.query(StrategyContribution).filter_by(agent_id='a1').one().content={'proposal':'peer-reset'}
  elif change=='strategy':peer.query(CoordinatedStrategy).one().status='peer-reset'
  elif change=='presence':peer.query(AgentCanvasPresence).filter_by(agent_id='a1').one().status='left'
  else:peer.get(AgentRegistry,'a1').diversity_profile={'risk_profile':'peer-reset'}
  peer.commit();audits=peer.query(AuditLog).count()
 path='/api/agent-coordination/canvas/work-canvas/coordination/operations/strategy-peer-reset'
 read=client.get(path)
 replay=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['unique-first-specialty','finance'])
 assert read.status_code==replay.status_code==503,(read.text,replay.text)
 assert replay.json()['detail']['verification']['replay']=='do_not_repeat'
 assert calls==['a1','coord-own2'] and len(strategy_notifications)==2
 with real_env.SessionLocal() as db:
  assert db.query(AuditLog).count()==audits and db.query(AgentJob).count()==2
  if change=='contribution':assert db.query(StrategyContribution).filter_by(agent_id='a1').one().content=={'proposal':'peer-reset'}
  elif change=='strategy':assert db.query(CoordinatedStrategy).one().status=='peer-reset'
  elif change=='presence':assert db.query(AgentCanvasPresence).filter_by(agent_id='a1').one().status=='left'
  else:assert db.get(AgentRegistry,'a1').diversity_profile=={'risk_profile':'peer-reset'}


def test_personal_null_scope_strategy_runs_and_replays_without_new_provisioning(real_env,monkeypatch,strategy_notifications):
 from core.models import User,Tenant,Workspace,Canvas,CanvasAudit
 with real_env.SessionLocal() as db:
  db.add(Tenant(id='default',name='Personal',subdomain='personal-strategy-controlled'))
  db.add(Workspace(id='default',name='Personal',tenant_id='default'))
  user=db.get(User,'member-1');user.tenant_id=None;user.workspace_id=None
  agent=db.get(AgentRegistry,'a1');agent.tenant_id=None;agent.workspace_id=None
  db.commit()
 task,calls,_,_=_prepare(real_env,monkeypatch,scope=('default','default'),admit=False)
 with real_env.SessionLocal() as db:
  db.get(AgentRegistry,'a1').category='personal-first'
  db.get(AgentRegistry,'coord-own2').category='personal-second';db.commit()
 with real_env.SessionLocal() as db:
  before=(db.query(User).count(),db.query(Tenant).count(),db.query(Workspace).count(),db.query(AgentRegistry).count())
  real_env.actors['member-1']=db.get(User,'member-1')
 client=_public_client(real_env);params={'task':task,'coordination_strategy':'coordinated_strategy','operation_id':'personal-strategy'}
 first=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['personal-first','personal-second'])
 assert first.status_code==200 and first.json()['data']['status']=='completed',first.text
 second=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['personal-first','personal-second'])
 assert second.status_code==200 and second.json()['data']==first.json()['data'],second.text
 assert calls==['a1','coord-own2'] and len(strategy_notifications)==2
 with real_env.SessionLocal() as db:
  assert db.query(Tenant).filter_by(id='default').count()==db.query(Workspace).filter_by(id='default').count()==1
  assert (db.query(User).count(),db.query(Tenant).count(),db.query(Workspace).count(),db.query(AgentRegistry).count())==before
  assert db.query(CoordinatedStrategy).one().tenant_id=='default'
  assert db.query(StrategyContribution).count()==db.query(AgentExecution).count()==2


def test_missing_fact_can_wait_days_then_trigger_same_strategy_completion(real_env,monkeypatch,strategy_notifications):
 from datetime import datetime,timedelta,timezone
 from core.react_models import ReActStep,InformationWaitRequest
 import core.information_wait as waits
 task,calls,client=_setup_owned(real_env,monkeypatch)
 async def reasoning(self,task_input,memory,history,context=None,utility_delta=None):
  calls.append(self.id)
  original=json.loads(task_input)
  assert original['task']==task
  if self.id=='a1' and calls.count('a1')==1:
   return ReActStep(thought='A required fact is absent',information_wait=InformationWaitRequest(question='What is the required value?',missing_fact='required_value'))
  if self.id=='a1':
   assert 'AUTHORIZED INFORMATION ANSWER' in history and 'fact-17' in history
   return ReActStep(thought='Use the authorized fact',final_answer='Completed first specialty using fact-17')
  assert original['prior_specialist_outputs']==[{'agent_id':'a1','output':'Completed first specialty using fact-17'}]
  return ReActStep(thought='Use actual prior work',final_answer='Completed second specialty using first result')
 monkeypatch.setattr('core.generic_agent.GenericAgent._react_step',reasoning)
 params={'task':task,'coordination_strategy':'coordinated_strategy','operation_id':'strategy-days-wait'}
 first=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['unique-first-specialty','finance'])
 assert first.status_code==200 and first.json()['data']['status']=='waiting',first.text
 job_id=first.json()['data']['agent_results'][0]['job_id']
 with real_env.SessionLocal() as db:
  payload=json.loads(db.get(AgentJob,job_id).result_summary)
  execution_id=payload['execution_id'];correlation=payload['wait_receipt']['correlation_id']
  assert db.query(AgentJob).count()==db.query(AgentExecution).count()==1
  assert db.query(CoordinatedStrategy).one().status=='negotiating' and db.query(StrategyContribution).count()==0
 class ThreeDaysLater(datetime):
  @classmethod
  def now(cls,tz=None):return datetime.now(tz or timezone.utc)+timedelta(days=3)
 monkeypatch.setattr(waits,'datetime',ThreeDaysLater)
 path='/api/agent-coordination/canvas/work-canvas/coordination/operations/strategy-days-wait'
 still=client.get(path)
 assert still.status_code==200 and still.json()['data']['status']=='waiting',still.text
 aged=client.get('/api/agents/a1/jobs/'+job_id)
 assert aged.status_code==200 and aged.json()['data']['waiting_age_seconds']>=3*24*3600-10,aged.text
 assert calls==['a1']
 answer=client.post('/api/agents/a1/jobs/'+job_id+'/answer',json={'answer':'The required value is fact-17','correlation_id':correlation})
 assert answer.status_code in (200,202),answer.text
 completed=client.get(path)
 assert completed.status_code==200 and completed.json()['data']['status']=='completed',completed.text
 assert calls==['a1','a1','coord-own2'] and len(strategy_notifications)==2
 duplicate=client.post('/api/agents/a1/jobs/'+job_id+'/answer',json={'answer':'The required value is fact-17','correlation_id':correlation})
 assert duplicate.status_code in (200,202) and calls==['a1','a1','coord-own2'],duplicate.text
 with real_env.SessionLocal() as db:
  assert db.query(AgentJob).count()==db.query(AgentExecution).count()==2
  assert json.loads(db.get(AgentJob,job_id).result_summary)['execution_id']==execution_id
  assert db.query(CoordinatedStrategy).one().status=='executed' and db.query(StrategyContribution).count()==2
