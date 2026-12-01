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

def test_valid_owned_sequential_current_response_is_only_initiated(handoff_world,tmp_path):
 client,engine,_,events=handoff_world
 response=client.post('/api/agent-coordination/canvas/own-canvas/coordinate',params={'task':'Synthetic valid target'},json=['attach-own','handoff-own2'])
 material=capture(tmp_path,engine,response,events)
 assert response.status_code==200,response.text
 assert material['body']['data']['status']=='initiated'
 assert material['execution_rows']==0
