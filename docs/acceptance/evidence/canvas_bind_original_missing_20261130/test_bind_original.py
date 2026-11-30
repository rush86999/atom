from tests.test_canvas_chat_binding_authority_contract import binding_world
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch
from core.database import get_db
from core.models import CanvasContext,AuditLog
from services.canvas_context_service import CanvasContextService
from sqlalchemy.orm import Session

def test_binding_original_has_one_receipt(binding_world):
 client,engine,user_id=binding_world;db=client.app.dependency_overrides[get_db]()
 service=CanvasContextService(db,tenant_id='t-a')
 for _ in range(2):
  service.bind_context('own-canvas','document',user_id,'binding-own','binding-session',operation_id='original-turn')
 with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1
