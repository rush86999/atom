"""Correction distillation keeps the lesson/fallback/skip contract.

Fixtures now create a real current User, Canvas source, scoped hire and sealed
original via the public route. Model output remains controlled; this is no live
model-quality claim or execution/graduation evidence.
"""
import asyncio
from unittest.mock import AsyncMock
import pytest
from sqlalchemy.orm import Session,sessionmaker
from core.database import get_db
from core.models import AgentRegistry
from core.student_learning_service import CorrectionLesson,distill_and_journal_correction,raw_correction_gist
from tests.test_canvas_attachment_receipt_contract import attach_world,request
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

BEFORE={'to':'client@example.invalid','cc':'','subject':'Quote','body':'Hi'}
AFTER={**BEFORE,'cc':'reviewer@example.invalid'}
LESSON='Always CC the reviewer on customer quote emails.'


def _learning_log(engine):
    with Session(engine) as db:
        config=db.get(AgentRegistry,'attach-own').configuration or {}
        return (config.get('learning') or {}).get('log') or []


def _email_original(world,monkeypatch,after=AFTER):
    from services.canvas_context_service import CanvasContextService
    client,engine,actor_id,_=world
    assert request(client).status_code==200
    monkeypatch.setattr(CanvasContextService,'_after_correction_commit',lambda *a,**k:True)
    response=client.post('/api/canvas/own-canvas/context/correction',json={
        'operation_id':'email-original','original_action':{'content':BEFORE},
        'corrected_action':{'content':after},'context_info':'Use the review copy'})
    assert response.status_code==200,response.text
    return actor_id,response.json()['data']['operation_id'],sessionmaker(bind=engine,expire_on_commit=False),len(_learning_log(engine))


@pytest.mark.asyncio
async def test_distilled_correction_journals_real_lesson(attach_world,monkeypatch):
    actor,operation,factory,before=_email_original(attach_world,monkeypatch)
    model=AsyncMock();model.generate_structured_response.return_value=CorrectionLesson(teachable=True,lesson=LESSON)
    monkeypatch.setattr('core.student_learning_service._correction_llm',lambda **kwargs:model)
    result=await distill_and_journal_correction('attach-own',BEFORE,AFTER,canvas_id='own-canvas',operation_id=operation,user_id=actor,db_factory=factory)
    assert result['status']=='distilled',result
    log=_learning_log(attach_world[1]);assert len(log)==before+1
    entry=log[-1];assert entry['source']=='observation' and entry['observation_type']=='human_correction'
    assert entry['summary']==LESSON and entry['details']['distilled'] is True
    assert entry['details']['canvas_id']=='own-canvas'


@pytest.mark.asyncio
async def test_llm_unavailable_falls_back_to_raw_gist(attach_world,monkeypatch):
    actor,operation,factory,before=_email_original(attach_world,monkeypatch)
    monkeypatch.setattr('core.student_learning_service._correction_llm',lambda **kwargs:None)
    result=await distill_and_journal_correction('attach-own',BEFORE,AFTER,canvas_id='own-canvas',operation_id=operation,user_id=actor,db_factory=factory)
    assert result['status']=='fallback',result
    log=_learning_log(attach_world[1]);assert len(log)==before+1
    assert log[-1]['summary']==raw_correction_gist(AFTER)
    assert log[-1]['details']['distilled'] is False


@pytest.mark.asyncio
async def test_unteachable_diff_skips_the_journal(attach_world,monkeypatch):
    actor,operation,factory,before=_email_original(attach_world,monkeypatch,after=BEFORE)
    model=AsyncMock();model.generate_structured_response.return_value=CorrectionLesson(teachable=False,lesson='')
    monkeypatch.setattr('core.student_learning_service._correction_llm',lambda **kwargs:model)
    result=await distill_and_journal_correction('attach-own',BEFORE,BEFORE,canvas_id='own-canvas',operation_id=operation,user_id=actor,db_factory=factory)
    assert result['status']=='not_teachable',result
    assert len(_learning_log(attach_world[1]))==before


@pytest.mark.asyncio
async def test_record_correction_schedules_distillation_when_loop_running(attach_world,monkeypatch):
    from services.canvas_context_service import CanvasContextService
    client,_,actor_id,_=attach_world
    assert request(client).status_code==200
    distilled=AsyncMock(return_value={'status':'distilled'})
    monkeypatch.setattr('core.student_learning_service.distill_and_journal_correction',distilled)
    service=CanvasContextService(client.app.dependency_overrides[get_db](),tenant_id='t-a')
    assert service.record_user_correction('own-canvas',actor_id,{'content':BEFORE},{'content':AFTER},'review copy')
    await asyncio.sleep(0)
    distilled.assert_awaited_once()
    kwargs=distilled.await_args.kwargs
    assert kwargs['canvas_id']=='own-canvas' and kwargs['canvas_type']=='document'
    assert kwargs['operation_id'].startswith('agent:canvas-correction:')
    assert kwargs['user_id']==actor_id and callable(kwargs['db_factory'])


def test_raw_correction_gist_matches_legacy_text():
    gist=raw_correction_gist({'fixed':True})
    assert gist.startswith("Supervisor corrected my work — follow the corrected version's content and style:")
    assert '"fixed": true' in gist.lower() or "'fixed': true" in gist.lower() or 'fixed' in gist
