import json
from pathlib import Path
import pytest
from sqlalchemy.orm import Session
from core.models import User,CoordinatedStrategy,AuditLog,AgentExecution
from tests.test_canvas_handoff_write_contract import handoff_world,coordination_world,attach_world,context_world,scratch

def capture(tmp_path,engine,response,events):
 with Session(engine) as db:
  material={'http_status':response.status_code,'body':response.json(),
   'strategies':[{'id':r.id,'tenant_id':r.tenant_id,'status':r.status,'objective':r.objective} for r in db.query(CoordinatedStrategy).all()],
   'audit_rows':db.query(AuditLog).count(),'execution_rows':db.query(AgentExecution).count(),
   'roles':{r.id:r.role for r in db.query(User).all()},'notification_count':len(events)}
 (tmp_path/'coordinate_readback.json').write_text(json.dumps(material,indent=2)+'\n')
 return material

@pytest.mark.parametrize('strategy',['sequential','coordinated_strategy'])
def test_foreign_canvas_is_refused_without_plan_or_dispatch(handoff_world,tmp_path,strategy):
 client,engine,_,events=handoff_world
 response=client.post('/api/agent-coordination/canvas/peer-canvas/coordinate',params={'task':'Synthetic coordination boundary','coordination_strategy':strategy},json=[] if strategy=='coordinated_strategy' else ['handoff-peer-to'])
 material=capture(tmp_path,engine,response,events)
 assert response.status_code in (403,404),response.text
 assert material['strategies']==[] and material['audit_rows']==material['execution_rows']==0
 assert events==[]

def test_permission_grant_cannot_survive_actor_demotion(handoff_world,tmp_path,monkeypatch):
 from core.rbac_service import RBACService,Permission
 client,engine,actor_id,events=handoff_world
 original=RBACService.check_permission;changed=[]
 def granted_then_demoted(user,permission):
  allowed=original(user,permission)
  if allowed and permission==Permission.AGENT_RUN and not changed:
   with Session(engine) as peer:peer.get(User,actor_id).role='viewer';peer.commit()
   changed.append(True)
  return allowed
 monkeypatch.setattr(RBACService,'check_permission',staticmethod(granted_then_demoted))
 response=client.post('/api/agent-coordination/canvas/own-canvas/coordinate',params={'task':'Synthetic role-loss boundary'},json=['attach-own','handoff-own2'])
 material=capture(tmp_path,engine,response,events)
 assert material['roles'][actor_id]=='viewer'
 assert response.status_code in (403,409),response.text
 assert material['strategies']==[] and material['execution_rows']==0

from tests.test_canvas_coordination_canonical_work import _prepare
from tests.test_agent_run_outcome_join_contract import real_env,_client
from tests.test_agent_complete_output_readback import no_network_transport
from core.models import AgentJob,TaskOperationRecord

def _public_client(real_env):
 from api.agent_coordination_routes import router
 real_env.app.include_router(router)
 return _client(real_env)

def test_public_owned_sequential_returns_actual_outputs_and_replays_without_work(real_env,monkeypatch):
 task,calls,inputs,_=_prepare(real_env,monkeypatch,long=True,admit=False)
 client=_public_client(real_env)
 params={'task':task,'operation_id':'public-original'}
 first=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['a1','coord-own2'])
 assert first.status_code==200,first.text
 report=first.json()['data']
 assert report['status']=='completed' and report['success'] is True,report
 assert calls==['a1','coord-own2']
 assert all(len(x['output'])>500 for x in report['agent_results'])
 assert inputs['coord-own2']['prior_specialist_outputs']==[{'agent_id':'a1','output':report['agent_results'][0]['output']}]
 repeated=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['a1','coord-own2'])
 assert repeated.status_code==200,repeated.text
 assert repeated.json()['data']==report
 assert calls==['a1','coord-own2']
 changed=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params={**params,'task':'Different task'},json=['a1','coord-own2'])
 assert changed.status_code in (409,503),changed.text
 assert changed.json()['detail']['verification']['replay']=='do_not_repeat'
 with real_env.SessionLocal() as db:
  assert db.query(AgentJob).count()==db.query(AgentExecution).count()==2
  assert db.query(TaskOperationRecord).filter_by(operation_type='canvas:coordination').count()==1
 assert calls==['a1','coord-own2']

@pytest.mark.parametrize('strategy',['sequential','coordinated_strategy','dynamic'])
def test_shared_service_requires_current_principal_before_any_strategy(handoff_world,strategy):
 import asyncio
 from core.agent_coordination import MultiAgentCanvasService
 from core.canvas_coordination_execution import CoordinationDecisionError
 client,engine,actor,events=handoff_world
 with Session(engine) as db:
  with pytest.raises(CoordinationDecisionError) as refusal:
   asyncio.run(MultiAgentCanvasService(db).coordinate_agents('own-canvas','t-a','Untrusted direct caller',['attach-own'],coordination_strategy=strategy))
  assert refusal.value.decision['verification']['effect']=='none'
  assert db.query(AgentJob).count()==db.query(CoordinatedStrategy).count()==db.query(AuditLog).count()==0
 assert events==[]


def test_public_read_is_pure_and_explicit_continuation_uses_original_work(real_env,monkeypatch):
 task,calls,inputs,first=_prepare(real_env,monkeypatch)
 client=_public_client(real_env)
 path='/api/agent-coordination/canvas/work-canvas/coordination/operations/'+first['operation_id']
 initial=client.get(path)
 assert initial.status_code==200,initial.text
 assert initial.json()['data']['status']=='admitted'
 assert calls==[]
 foreign=client.post(path.replace('/work-canvas/','/different-canvas/')+'/continue')
 assert foreign.status_code==404,foreign.text
 assert calls==[]
 with real_env.SessionLocal() as db:assert db.query(AgentJob).count()==0
 continued=client.post(path+'/continue')
 assert continued.status_code==200,continued.text
 assert continued.json()['data']['status']=='completed'
 assert calls==['a1','coord-own2']
 # New HTTP client/fresh SQL sessions retain original complete work.
 from fastapi.testclient import TestClient
 with TestClient(real_env.app,raise_server_exceptions=False) as fresh:
  read=fresh.get(path)
  duplicate=fresh.post(path+'/continue')
 assert read.status_code==duplicate.status_code==200
 assert read.json()['data']==duplicate.json()['data']==continued.json()['data']
 assert calls==['a1','coord-own2']
 with real_env.SessionLocal() as db:assert db.query(AgentJob).count()==db.query(AgentExecution).count()==2


@pytest.mark.parametrize('suffix',['','/continue'])
def test_public_unknown_or_malformed_operation_never_creates_work(real_env,monkeypatch,suffix):
 task,calls,inputs,_=_prepare(real_env,monkeypatch,admit=False)
 client=_public_client(real_env)
 path='/api/agent-coordination/canvas/work-canvas/coordination/operations/'
 method=client.post if suffix else client.get
 unknown=method(path+'missing-operation'+suffix)
 assert unknown.status_code==404,unknown.text
 malformed=method(path+'invalid%20operation'+suffix)
 assert malformed.status_code==422,malformed.text
 assert calls==[]
 with real_env.SessionLocal() as db:assert db.query(AgentJob).count()==db.query(TaskOperationRecord).count()==0


def test_public_post_replay_during_original_worker_never_dispatches_again(real_env,monkeypatch):
 import asyncio,threading
 from concurrent.futures import ThreadPoolExecutor
 from fastapi.testclient import TestClient
 task,calls,inputs,_=_prepare(real_env,monkeypatch,admit=False)
 client=_public_client(real_env)
 original=__import__('core.generic_agent',fromlist=['GenericAgent']).GenericAgent._react_step
 entered=threading.Event();release=threading.Event()
 async def hold_second(self,*args,**kwargs):
  if self.id=='coord-own2':
   entered.set()
   for _ in range(500):
    if release.is_set():break
    await asyncio.sleep(.01)
   assert release.is_set(),'Test release was not delivered'
  return await original(self,*args,**kwargs)
 monkeypatch.setattr('core.generic_agent.GenericAgent._react_step',hold_second)
 params={'task':task,'operation_id':'public-live-original'}
 path='/api/agent-coordination/canvas/work-canvas/coordinate'
 def own():
  with TestClient(real_env.app,raise_server_exceptions=False) as worker:
   return worker.post(path,params=params,json=['a1','coord-own2'])
 with ThreadPoolExecutor(max_workers=1) as executor:
  owner=executor.submit(own)
  try:
   assert entered.wait(15),'Original second specialist never entered'
   read=client.get('/api/agent-coordination/canvas/work-canvas/coordination/operations/public-live-original')
   assert read.status_code==200,read.text
   assert read.json()['data']['status']=='running'
   replay=client.post(path,params=params,json=['a1','coord-own2'])
   assert replay.status_code==200,replay.text
   assert replay.json()['data']['status']=='running'
   assert calls==['a1']
   with real_env.SessionLocal() as db:assert db.query(AgentJob).count()==2
  finally:release.set()
  completed=owner.result(timeout=15)
 assert completed.status_code==200,completed.text
 assert completed.json()['data']['status']=='completed'
 assert calls==['a1','coord-own2']


def test_public_permission_subject_cannot_substitute_authenticated_actor(real_env,monkeypatch):
 from types import SimpleNamespace
 task,calls,inputs,_=_prepare(real_env,monkeypatch,admit=False)
 client=_public_client(real_env)
 from api.agent_coordination_routes import router as coordination_router
 # Inspect the defining router: modern FastAPI may lazily wrap included
 # routers instead of flattening them into app.routes. Never silently skip.
 targets=[route for route in coordination_router.routes
  if getattr(route,'path','')=='/api/agent-coordination/canvas/{canvas_id}/coordinate']
 assert len(targets)==1,targets
 dependencies=[x.call for x in targets[0].dependant.dependencies if x.name=='user']
 assert len(dependencies)==1,dependencies
 invoked=[]
 def foreign_subject():
  invoked.append(True)
  return SimpleNamespace(id='different-actor',tenant_id='t1')
 real_env.app.dependency_overrides[dependencies[0]]=foreign_subject
 response=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params={'task':task},json=['a1','coord-own2'])
 assert invoked==[True], 'the foreign permission subject must reach the actual HTTP consumer'
 assert response.status_code==403,response.text
 assert calls==[]
 with real_env.SessionLocal() as db:assert db.query(AgentJob).count()==db.query(TaskOperationRecord).count()==db.query(AuditLog).count()==0
