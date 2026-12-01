from types import SimpleNamespace
import pytest
from sqlalchemy.orm import Session
from core.models import AgentRegistry,AgentHandoff,User
from core.database import get_db
from tests.test_canvas_coordination_scope_contract import coordination_world
from tests.test_canvas_attachment_receipt_contract import attach_world
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

@pytest.fixture
def handoff_world(coordination_world,monkeypatch):
 client,engine,actor_id,events=coordination_world
 with Session(engine) as db:
  for identity,tenant,workspace in [('handoff-own2','t-a','ws-a'),('handoff-peer-from','t-b','ws-b'),('handoff-peer-to','t-b','ws-b')]:
   db.add(AgentRegistry(id=identity,name=identity,category='operations',module_path='test',class_name='Test',status='student',tenant_id=tenant,workspace_id=workspace))
  db.commit()
 async def broadcast(*args):events.append(args)
 monkeypatch.setattr('core.websockets.get_connection_manager',lambda:SimpleNamespace(broadcast_event=broadcast,AGENT_HANDOFF='handoff',AGENT_COORDINATION_RESPONSE='response',AGENT_ACTION_COMPLETE='complete'))
 return client,engine,actor_id,events

@pytest.mark.parametrize('foreign',[False,True])
def test_initiate_requires_scoped_target_agent(handoff_world,foreign):
 client,engine,_,events=handoff_world
 response=client.post('/api/agent-coordination/canvas/own-canvas/handoffs',params={'from_agent_id':'attach-own','to_agent_id':'attach-peer' if foreign else 'handoff-own2','reason':'Synthetic handoff'},json={'marker':'Synthetic context'})
 with Session(engine) as db:
  if foreign:
   assert response.status_code in (403,404),response.text
   assert db.query(AgentHandoff).count()==0
   assert events==[]
  else:
   assert response.status_code==200,response.text
   assert db.query(AgentHandoff).count()==1 and len(events)==1

@pytest.mark.parametrize('foreign',[False,True])
def test_complete_requires_current_canvas_and_handoff_scope(handoff_world,foreign):
 client,engine,_,events=handoff_world
 with Session(engine) as db:
  db.add(AgentHandoff(id='handoff-inbox',from_agent_id='handoff-peer-from' if foreign else 'attach-own',to_agent_id='handoff-peer-to' if foreign else 'handoff-own2',canvas_id='peer-canvas' if foreign else 'own-canvas',tenant_id='t-b' if foreign else 't-a',status='accepted',context={'source':'Synthetic prior context'}));db.commit()
 response=client.post('/api/agent-coordination/handoffs/handoff-inbox/complete',json={'result':'Synthetic result'})
 with Session(engine) as db:
  row=db.get(AgentHandoff,'handoff-inbox')
  if foreign:
   assert response.status_code in (403,404),response.text
   assert row.status=='accepted' and row.result is None and events==[]
  else:
   assert response.status_code==200,response.text
   assert row.status=='completed' and row.result=={'result':'Synthetic result'} and len(events)==1

def test_permission_grant_does_not_survive_current_role_loss(handoff_world,monkeypatch):
 from core.rbac_service import RBACService,Permission
 client,engine,actor_id,events=handoff_world
 with Session(engine) as db:
  db.add(AgentHandoff(id='handoff-inbox',from_agent_id='attach-own',to_agent_id='handoff-own2',canvas_id='own-canvas',tenant_id='t-a',status='accepted'));db.commit()
 original=RBACService.check_permission;changed=[]
 def grant_then_demote(user,permission):
  allowed=original(user,permission)
  if allowed and permission==Permission.AGENT_RUN and not changed:
   with Session(engine) as peer:peer.get(User,actor_id).role='viewer';peer.commit()
   changed.append(True)
  return allowed
 monkeypatch.setattr(RBACService,'check_permission',staticmethod(grant_then_demote))
 response=client.post('/api/agent-coordination/handoffs/handoff-inbox/complete',json={'result':'Synthetic result'})
 with Session(engine) as db:
  assert db.get(User,actor_id).role=='viewer'
  assert response.status_code in (403,409),response.text
  assert db.get(AgentHandoff,'handoff-inbox').status=='accepted'
 assert events==[]
