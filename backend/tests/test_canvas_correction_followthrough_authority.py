"""Separate correction model/journal effects require original current authority."""
import asyncio,copy
import pytest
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


@pytest.fixture
def original_correction(attach_world,monkeypatch):
    from services.canvas_context_service import CanvasContextService
    from sqlalchemy.orm import sessionmaker
    client,engine,actor_id,_=attach_world
    import core.agent_decision_write_service as decisions
    monkeypatch.setattr(decisions,'SECRET_KEY','synthetic correction proof for isolated SQLite tests')
    joined=request(client);assert joined.status_code==200,joined.text
    monkeypatch.setattr(CanvasContextService,'_after_correction_commit',lambda *a,**k:True)
    response=client.post('/api/canvas/own-canvas/context/correction',json={'operation_id':'followthrough-original','original_action':{'content':'Original'},'corrected_action':{'content':'Exact corrected value'},'context_info':'Use exact values'})
    assert response.status_code==200,response.text
    return client,engine,actor_id,response.json()['data']['operation_id'],sessionmaker(bind=engine,expire_on_commit=False)


@pytest.mark.parametrize('outcome',['distilled','fallback','not_teachable'])
def test_valid_original_retains_teaching_and_parent_proof(original_correction,monkeypatch,outcome):
    import core.student_learning_service as lessons
    from core.models import TaskOperationRecord,AuditLog
    client,engine,actor_id,operation,factory=original_correction
    model=AsyncMock()
    model.generate_structured_response.return_value=lessons.CorrectionLesson(teachable=outcome!='not_teachable',lesson='Always use the exact value.')
    monkeypatch.setattr(lessons,'_correction_llm',lambda **kwargs:None if outcome=='fallback' else model)
    with Session(engine) as db:
        before=copy.deepcopy(db.get(AgentRegistry,'attach-own').configuration)
        count=len((before.get('learning') or {}).get('log') or [])
    result=asyncio.run(lessons.distill_and_journal_correction('attach-own',None,None,operation_id=operation,user_id=actor_id,db_factory=factory))
    assert result['status']==outcome,result
    replay=asyncio.run(lessons.distill_and_journal_correction('attach-own',None,None,operation_id=operation,user_id=actor_id,db_factory=factory))
    assert replay['replay']=='do_not_repeat'
    assert model.generate_structured_response.await_count==(0 if outcome=='fallback' else 1)
    with Session(engine) as db:
        log=(db.get(AgentRegistry,'attach-own').configuration.get('learning') or {}).get('log') or []
        assert len(log)==count+(0 if outcome=='not_teachable' else 1)
        if outcome=='distilled':assert log[-1]['summary']=='Always use the exact value.'
        if outcome=='fallback':assert log[-1]['summary'].startswith('Supervisor corrected my work')
        assert db.query(TaskOperationRecord).one().status=='succeeded'
        assert db.query(AuditLog).filter(AuditLog.action=='canvas_correction_distilled').count()==1
    recovered=client.get('/api/canvas/own-canvas/context/corrections/operations/'+operation)
    assert recovered.status_code==200,recovered.text
    assert recovered.json()['data']['distillation_status']==outcome


def invoke_original(world):
    import core.student_learning_service as lessons
    _,_,actor_id,operation,factory=world
    return asyncio.run(lessons.distill_and_journal_correction('attach-own',None,None,operation_id=operation,user_id=actor_id,db_factory=factory))


def test_actor_revoked_during_model_preserves_primary_and_skips_journal(original_correction,monkeypatch):
    import core.student_learning_service as lessons
    from core.models import TaskOperationRecord,AuditLog
    _,engine,actor_id,_,_=original_correction
    with Session(engine) as db:before=copy.deepcopy(db.get(AgentRegistry,'attach-own').configuration)
    async def model_reply(**kwargs):
        with Session(engine) as peer:peer.get(User,actor_id).is_active=False;peer.commit()
        return lessons.CorrectionLesson(teachable=True,lesson='Must not be appended.')
    model=AsyncMock();model.generate_structured_response.side_effect=model_reply
    monkeypatch.setattr(lessons,'_correction_llm',lambda **kwargs:model)
    assert invoke_original(original_correction)['status']=='committed_unverified'
    assert invoke_original(original_correction)['status']=='refused'
    assert model.generate_structured_response.await_count==1
    with Session(engine) as db:
        assert db.get(AgentRegistry,'attach-own').configuration==before
        assert db.query(TaskOperationRecord).one().status=='dispatching'
        assert db.query(AuditLog).filter(AuditLog.action=='canvas_correction_distilled').count()==0


def test_peer_agent_edit_before_claim_is_not_adopted(original_correction,monkeypatch):
    import core.student_learning_service as lessons
    from services.canvas_context_service import CanvasContextService
    from core.models import TaskOperationRecord
    _,engine,_,_,_=original_correction
    original=CanvasContextService._guard_context_write;changed=[]
    def peer_before_guard(self,*args,**kwargs):
        if not changed:
            with Session(engine) as peer:
                agent=peer.get(AgentRegistry,'attach-own');agent.configuration={**agent.configuration,'peer':'winner'};peer.commit()
            changed.append(True)
        return original(self,*args,**kwargs)
    monkeypatch.setattr(CanvasContextService,'_guard_context_write',peer_before_guard)
    model=AsyncMock();monkeypatch.setattr(lessons,'_correction_llm',lambda **kwargs:model)
    assert invoke_original(original_correction)['status']=='refused'
    assert model.generate_structured_response.await_count==0
    with Session(engine) as db:
        assert db.get(AgentRegistry,'attach-own').configuration['peer']=='winner'
        assert db.query(TaskOperationRecord).one().status=='claimed'


def test_lost_dispatch_confirmation_never_serves_or_repeats_model(original_correction,monkeypatch):
    import core.student_learning_service as lessons
    from core import outbound_operation_claim as operations
    from core.models import TaskOperationRecord,AuditLog
    original=operations.mark_status
    def lose(record,status,**kwargs):
        result=original(record,status,**kwargs)
        if result and status==operations.DISPATCHING:raise RuntimeError('private lost confirmation marker')
        return result
    monkeypatch.setattr(operations,'mark_status',lose)
    model=AsyncMock();monkeypatch.setattr(lessons,'_correction_llm',lambda **kwargs:model)
    first=invoke_original(original_correction);assert first['status']=='refused'
    assert 'private lost confirmation marker' not in str(first)
    assert invoke_original(original_correction)['replay']=='do_not_repeat'
    assert model.generate_structured_response.await_count==0
    with Session(original_correction[1]) as db:
        assert db.query(TaskOperationRecord).one().status=='dispatching'
        assert db.query(AuditLog).filter(AuditLog.action=='canvas_correction_dispatch_admitted').count()==1


def test_dispatch_marker_survives_mutable_ledger_status_reset(original_correction,monkeypatch):
    import core.student_learning_service as lessons
    from core.models import TaskOperationRecord
    model=AsyncMock();model.generate_structured_response.return_value=lessons.CorrectionLesson(teachable=True,lesson='Exactly once per original.')
    monkeypatch.setattr(lessons,'_correction_llm',lambda **kwargs:model)
    assert invoke_original(original_correction)['status']=='distilled'
    with Session(original_correction[1]) as peer:peer.query(TaskOperationRecord).one().status='claimed';peer.commit()
    assert invoke_original(original_correction)['replay']=='do_not_repeat'
    assert model.generate_structured_response.await_count==1


def test_journal_failure_rolls_back_lesson_child_and_status(original_correction,monkeypatch):
    import core.student_learning_service as lessons
    from core.models import TaskOperationRecord,AuditLog
    _,engine,_,_,_=original_correction
    with Session(engine) as db:before=copy.deepcopy(db.get(AgentRegistry,'attach-own').configuration)
    model=AsyncMock();model.generate_structured_response.return_value=lessons.CorrectionLesson(teachable=True,lesson='Must roll back.')
    monkeypatch.setattr(lessons,'_correction_llm',lambda **kwargs:model)
    original=lessons.StudentLearningService.learn_from_observation
    def partial(self,*args,**kwargs):original(self,*args,**kwargs);raise ValueError('private journal failure')
    monkeypatch.setattr(lessons.StudentLearningService,'learn_from_observation',partial)
    assert invoke_original(original_correction)['status']=='committed_unverified'
    assert invoke_original(original_correction)['replay']=='do_not_repeat'
    assert model.generate_structured_response.await_count==1
    with Session(engine) as db:
        assert db.get(AgentRegistry,'attach-own').configuration==before
        assert db.query(TaskOperationRecord).one().status=='dispatching'
        assert db.query(AuditLog).filter(AuditLog.action=='canvas_correction_distilled').count()==0


def test_wrong_original_target_hint_cannot_dispatch(original_correction,monkeypatch):
    import core.student_learning_service as lessons
    _,_,actor_id,operation,factory=original_correction
    model=AsyncMock();monkeypatch.setattr(lessons,'_correction_llm',lambda **kwargs:model)
    result=asyncio.run(lessons.distill_and_journal_correction('attach-peer',None,None,operation_id=operation,user_id=actor_id,db_factory=factory))
    assert result['status']=='refused'
    assert model.generate_structured_response.await_count==0


def test_scoped_model_and_attribution_come_from_current_original(original_correction,monkeypatch):
    import core.student_learning_service as lessons
    _,_,actor_id,_,_=original_correction
    model=AsyncMock();model.generate_structured_response.return_value=lessons.CorrectionLesson(teachable=True,lesson='Keep source scope.')
    scopes=[]
    def scoped(**kwargs):scopes.append((kwargs['workspace_id'],kwargs['tenant_id']));return model
    monkeypatch.setattr(lessons,'_correction_llm',scoped)
    assert invoke_original(original_correction)['status']=='distilled'
    assert scopes==[('ws-a','t-a')]
    assert model.generate_structured_response.await_args.kwargs['user_id']==actor_id
    assert model.generate_structured_response.await_args.kwargs['agent_id']=='attach-own'


def test_direct_correction_binds_exact_save_source_and_original_identity(attach_world,monkeypatch):
    from core.models import Canvas,CanvasAudit,TaskOperationRecord,AuditLog
    from core.canvas_authority import CanvasAuthorityError
    from services.canvas_context_service import CanvasContextService
    from datetime import datetime,timezone,timedelta
    client,engine,actor_id,_=attach_world
    assert request(client).status_code==200
    with Session(engine) as peer:
        peer.get(Canvas,'own-canvas').content={'value':'Saved correction'}
        peer.add(CanvasAudit(id='saved-source',canvas_id='own-canvas',tenant_id='t-a',user_id=actor_id,canvas_type='document',action_type='update',details_json={'content':{'value':'Saved correction'}},created_at=datetime.now(timezone.utc)+timedelta(seconds=1)))
        peer.commit()
    monkeypatch.setattr(CanvasContextService,'_after_correction_commit',lambda *a,**k:True)
    service=CanvasContextService(client.app.dependency_overrides[get_db](),tenant_id='t-a')
    params={'canvas_id':'own-canvas','user_id':actor_id,'original_action':{'content':'Original'},'corrected_action':{'content':'Saved correction'},'operation_id':'canvas-save:saved-source'}
    with pytest.raises(CanvasAuthorityError) as refusal:service.record_user_correction(**params,expected_source_audit_id='own-create')
    assert refusal.value.code=='STALE_SOURCE'
    assert service.record_user_correction(**params,expected_source_audit_id='saved-source')
    assert service.record_user_correction(**params,expected_source_audit_id='saved-source')
    with Session(engine) as db:
        assert db.query(TaskOperationRecord).count()==1
        assert db.query(AuditLog).filter(AuditLog.action=='canvas_context_corrected').count()==1


def test_original_resumes_in_fresh_process_and_second_process_does_not_repeat(original_correction):
    import os,sys,subprocess,json
    from pathlib import Path
    from core.models import AuditLog,TaskOperationRecord
    _,engine,actor_id,operation,_=original_correction
    code="""
import sys,json,asyncio
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import core.agent_decision_write_service as decisions
import core.student_learning_service as lessons
decisions.SECRET_KEY='synthetic correction proof for isolated SQLite tests'
lessons._correction_llm=lambda **kwargs:None
from core.canvas_correction_followthrough import run
engine=create_engine(sys.argv[1])
factory=sessionmaker(bind=engine,expire_on_commit=False)
result=asyncio.run(run(user_id=sys.argv[2],operation_id=sys.argv[3],db_factory=factory))
print('CORRECTION_RESULT='+json.dumps({'status':result['status'],'replay':result.get('replay')}))
engine.dispose()
"""
    results=[]
    for _ in range(2):
        process=subprocess.run([sys.executable,'-c',code,str(engine.url),actor_id,operation],cwd=Path(__file__).resolve().parents[1],env={**os.environ,'TESTING':'1'},capture_output=True,text=True,timeout=60)
        assert process.returncode==0,process.stderr[-2000:]
        line=next(x for x in process.stdout.splitlines() if x.startswith('CORRECTION_RESULT='))
        results.append(json.loads(line.split('=',1)[1]))
    assert results[0]['status']==results[1]['status']=='fallback',results
    assert results[1]['replay']=='do_not_repeat'
    with Session(engine) as db:
        assert db.query(TaskOperationRecord).one().status=='succeeded'
        assert db.query(AuditLog).filter(AuditLog.action=='canvas_correction_dispatch_admitted').count()==1
        assert db.query(AuditLog).filter(AuditLog.action=='canvas_correction_distilled').count()==1


def test_public_continue_uses_original_only_and_preserves_ordinary_shape(original_correction,monkeypatch):
    import core.student_learning_service as lessons
    client,_,_,operation,_=original_correction
    model=AsyncMock();model.generate_structured_response.return_value=lessons.CorrectionLesson(teachable=True,lesson='Resume only the original correction.')
    monkeypatch.setattr(lessons,'_correction_llm',lambda **kwargs:model)
    url='/api/canvas/own-canvas/context/corrections/operations/'+operation+'/continue'
    first=client.post(url);second=client.post(url)
    assert first.status_code==second.status_code==200,(first.text,second.text)
    assert first.json()['data']['operation_id']==second.json()['data']['operation_id']==operation
    assert second.json()['data']['distillation_status']=='distilled'
    assert model.generate_structured_response.await_count==1


def test_public_continue_foreign_scope_is_pre_effect(original_correction,monkeypatch):
    import core.student_learning_service as lessons
    client,_,_,operation,_=original_correction
    model=AsyncMock();monkeypatch.setattr(lessons,'_correction_llm',lambda **kwargs:model)
    response=client.post('/api/canvas/peer-canvas/context/corrections/operations/'+operation+'/continue')
    assert response.status_code==404,response.text
    assert model.generate_structured_response.await_count==0


def test_public_continue_dispatch_unknown_is_not_a_success(original_correction,monkeypatch):
    import core.student_learning_service as lessons
    from core import outbound_operation_claim as operations
    client,_,_,operation,_=original_correction
    original=operations.mark_status
    def lose(record,status,**kwargs):
        result=original(record,status,**kwargs)
        if result and status==operations.DISPATCHING:raise RuntimeError('private uncertain dispatch')
        return result
    monkeypatch.setattr(operations,'mark_status',lose)
    model=AsyncMock();monkeypatch.setattr(lessons,'_correction_llm',lambda **kwargs:model)
    url='/api/canvas/own-canvas/context/corrections/operations/'+operation+'/continue'
    first=client.post(url);second=client.post(url)
    assert first.status_code==second.status_code==503,(first.text,second.text)
    assert first.json()['detail']['verification']['effect']=='unknown'
    assert 'private uncertain dispatch' not in first.text
    assert model.generate_structured_response.await_count==0
