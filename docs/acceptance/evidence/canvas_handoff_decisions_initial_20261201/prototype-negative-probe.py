from sqlalchemy.orm import Session
from core.models import User,AuditLog
from tests.test_canvas_handoff_write_contract import handoff_world,seed_handoff,transition
from tests.test_canvas_coordination_scope_contract import coordination_world
from tests.test_canvas_attachment_receipt_contract import attach_world
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

def test_role_loss_between_replay_check_and_response_cannot_certify(handoff_world,monkeypatch):
 import core.canvas_handoff_write_service as service
 client,engine,actor_id,events=handoff_world;seed_handoff(engine,status='accepted')
 first=transition(client,'complete',result={'total':10});assert first.status_code==200,first.text
 original=service._result_material;calls=[]
 def material_then_revoke(*args,**kwargs):
  calls.append(True)
  if len(calls)==2:
   with Session(engine) as peer:peer.get(User,actor_id).role='viewer';peer.commit()
  return original(*args,**kwargs)
 monkeypatch.setattr(service,'_result_material',material_then_revoke)
 response=transition(client,'complete',result={'total':10})
 with Session(engine) as fresh:
  assert fresh.get(User,actor_id).role=='viewer' and fresh.query(AuditLog).count()==1
 assert response.status_code==503,response.text
 assert len(events)==1
