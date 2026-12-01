import pytest
from sqlalchemy.orm import Session
from core.models import User,AuditLog
from tests.test_canvas_attachment_receipt_contract import attach_world,request
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch
@pytest.mark.parametrize('change',[{'is_active':False},{'status':'suspended'}])
def test_original_receipt_is_not_cleared_by_later_authority_refusal(attach_world,change):
 client,engine,user_id,events=attach_world
 first=request(client);assert first.status_code==200,first.text
 with Session(engine) as peer:
  actor=peer.get(User,user_id)
  for name,value in change.items():setattr(actor,name,value)
  peer.commit()
 replay=request(client);assert replay.status_code==403,replay.text
 detail=replay.json()['detail'];proof=detail['verification']
 assert not (detail.get('operation_id')==first.json()['operation_id'] and proof.get('effect')=='none' and proof.get('replay')!='do_not_repeat'),replay.text
 with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1
 assert len(events)==1
