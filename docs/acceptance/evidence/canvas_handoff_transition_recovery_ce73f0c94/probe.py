import pytest
from sqlalchemy.orm import Session
from core.models import AgentHandoff,AuditLog
from tests.test_canvas_handoff_write_contract import handoff_world,coordination_world,attach_world,context_world,scratch,seed_handoff,transition

@pytest.mark.parametrize('kind',['accept','reject'])
def test_original_transition_recovery_uses_receipt_not_fresh_request(handoff_world,kind):
 client,engine,_,events=handoff_world
 seed_handoff(engine)
 first=transition(client,kind)
 assert first.status_code==200,first.text
 identity=first.json()['data']['operation_id']
 recovered=client.get('/api/agent-coordination/handoffs/operations/'+kind+'/'+identity)
 with Session(engine) as db:
  assert db.get(AgentHandoff,'handoff-inbox').status=={'accept':'accepted','reject':'rejected'}[kind]
  assert db.query(AuditLog).count()==1
 assert len(events)==1
 assert recovered.status_code==200,recovered.text
 assert recovered.json()['data']['operation_id']==identity
