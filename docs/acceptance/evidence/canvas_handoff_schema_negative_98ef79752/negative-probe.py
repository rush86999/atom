import sys
from sqlalchemy.orm import Session
from core.models import AgentHandoff,AuditLog
from tests.test_canvas_handoff_write_contract import handoff_world,seed_handoff,transition
from tests.test_canvas_coordination_scope_contract import coordination_world
from tests.test_canvas_attachment_receipt_contract import attach_world
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

def test_missing_schema_engine_cannot_certify_wrong_typed_completion(handoff_world,monkeypatch):
 client,engine,_,events=handoff_world
 seed_handoff(engine,status='accepted',output_schema={'type':'object','required':['total'],'properties':{'total':{'type':'number'}}})
 monkeypatch.setitem(sys.modules,'jsonschema',None)
 response=transition(client,'complete',result={'total':'not-a-number'})
 assert response.status_code==503,response.text
 with Session(engine) as fresh:
  assert fresh.get(AgentHandoff,'handoff-inbox').status=='accepted' and fresh.query(AuditLog).count()==0
 assert events==[]
