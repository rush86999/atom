"""Separate correction model/journal effects require original current authority."""
import asyncio,copy
from unittest.mock import AsyncMock
from sqlalchemy.orm import Session
from core.models import User,AgentRegistry
from core.database import get_db
from tests.test_canvas_attachment_receipt_contract import attach_world,request
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch


def test_unbound_correction_material_cannot_dispatch_or_journal(attach_world,monkeypatch):
    import core.student_learning_service as lessons
    import core.database as database
    _,engine,_,_=attach_world
    llm=AsyncMock()
    llm.generate_structured_response.return_value=lessons.CorrectionLesson(teachable=True,lesson='Use the exact value.')
    monkeypatch.setattr(lessons,'_correction_llm',lambda:llm)
    monkeypatch.setattr(database,'SessionLocal',lambda:Session(engine))
    with Session(engine) as db:before=copy.deepcopy(db.get(AgentRegistry,'attach-own').configuration)
    asyncio.run(lessons.distill_and_journal_correction('attach-own','Original','Corrected',canvas_id='own-canvas',canvas_type='document'))
    assert llm.generate_structured_response.await_count==0
    with Session(engine) as db:assert db.get(AgentRegistry,'attach-own').configuration==before


def test_confirmed_correction_cannot_append_fallback_after_actor_revocation(attach_world,monkeypatch):
    from services.canvas_context_service import CanvasContextService
    client,engine,actor_id,_=attach_world
    joined=request(client);assert joined.status_code==200,joined.text
    original=CanvasContextService._after_correction_commit;captured=[]
    def defer(self,*args,**kwargs):captured.append((args,kwargs));return True
    monkeypatch.setattr(CanvasContextService,'_after_correction_commit',defer)
    response=client.post('/api/canvas/own-canvas/context/correction',json={'original_action':{'content':'Original'},'corrected_action':{'content':'Corrected exact value'},'context_info':'Use exact values'})
    assert response.status_code==200,response.text
    assert len(captured)==1
    with Session(engine) as peer:
        before=copy.deepcopy(peer.get(AgentRegistry,'attach-own').configuration)
        peer.get(User,actor_id).is_active=False;peer.commit()
    db=client.app.dependency_overrides[get_db]()
    service=CanvasContextService(db,tenant_id='t-a')
    args,kwargs=captured[0];original(service,*args,**kwargs)
    with Session(engine) as fresh:
        assert fresh.get(User,actor_id).is_active is False
        assert fresh.get(AgentRegistry,'attach-own').configuration==before
