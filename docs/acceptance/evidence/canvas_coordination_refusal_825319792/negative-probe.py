import pytest
from sqlalchemy.orm import Session
from core.models import User,AuditLog
from tests.test_canvas_coordination_scope_contract import coordination_world,join
from tests.test_canvas_attachment_receipt_contract import attach_world
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

def test_original_join_is_preserved_after_dependency_role_loss(coordination_world,monkeypatch):
 from core.rbac_service import RBACService,Permission
 client,engine,actor_id,events=coordination_world
 first=join(client);assert first.status_code==200,first.text
 original=RBACService.check_permission;changed=[]
 def allowed_then_demote(user,permission):
  allowed=original(user,permission)
  if allowed and permission==Permission.AGENT_RUN and not changed:
   with Session(engine) as peer:peer.get(User,actor_id).role='viewer';peer.commit()
   changed.append(True)
  return allowed
 monkeypatch.setattr(RBACService,'check_permission',staticmethod(allowed_then_demote))
 response=join(client);assert response.status_code==403,response.text
 proof=response.json()['detail']['verification']
 assert proof.get('replay')=='do_not_repeat',response.text
 with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1
 assert len(events)==1
