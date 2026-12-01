"""Initialization/history/reset original operations through real scratch SQL."""
import pytest
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch
from sqlalchemy.orm import Session
from core.models import CanvasContext, AuditLog
from core.database import get_db
from core.canvas_authority import CanvasAuthorityError
from services.canvas_context_service import CanvasContextService


def test_initialization_original_and_changed_material(context_world):
    client,engine,_=context_world
    request={'operation_id':'ensure-original','canvas_type':'document','initial_state':{'added':'one'}}
    first=client.post('/api/canvas/own-canvas/context',json=request)
    again=client.post('/api/canvas/own-canvas/context',json=request)
    assert first.status_code==again.status_code==200,(first.text,again.text)
    assert first.json()['data']['context_id']=='own-context'
    changed={**request,'initial_state':{'added':'two'}}
    assert client.post('/api/canvas/own-canvas/context',json=changed).status_code==409
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').current_state=={'value':'Original','added':'one'}
        assert fresh.query(AuditLog).count()==1


def test_new_context_initialization_receipt_is_atomic(context_world):
    client,engine,_=context_world
    with Session(engine) as peer:
        peer.delete(peer.get(CanvasContext,'own-context'));peer.commit()
    request={'operation_id':'ensure-new','canvas_type':'document','initial_state':{'new':True}}
    first=client.post('/api/canvas/own-canvas/context',json=request)
    again=client.post('/api/canvas/own-canvas/context',json=request)
    assert first.status_code==again.status_code==200,(first.text,again.text)
    assert first.json()['data']['context_id']==again.json()['data']['context_id']
    with Session(engine) as fresh:
        assert fresh.query(CanvasContext).filter(CanvasContext.canvas_id=='own-canvas').count()==1
        assert fresh.query(AuditLog).count()==1


def test_history_same_operation_appends_once(context_world):
    client,engine,user_id=context_world;db=client.app.dependency_overrides[get_db]()
    service=CanvasContextService(db,tenant_id='t-a')
    for _ in range(2):
        assert service.add_action_to_history('own-canvas',user_id,{'type':'proposal'},operation_id='history-original')
    with Session(engine) as fresh:
        assert len(fresh.get(CanvasContext,'own-context').session_history)==1
        assert fresh.query(AuditLog).count()==1


def test_reset_replay_cannot_clear_later_peer_state(context_world):
    client,engine,user_id=context_world;db=client.app.dependency_overrides[get_db]()
    service=CanvasContextService(db,tenant_id='t-a')
    assert service.reset_context('own-canvas',user_id,operation_id='reset-original')
    with Session(engine) as peer:
        peer.get(CanvasContext,'own-context').current_state={'peer':'winner'};peer.commit()
    with pytest.raises(CanvasAuthorityError) as exc:
        service.reset_context('own-canvas',user_id,operation_id='reset-original')
    assert exc.value.status_code==503
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').current_state=={'peer':'winner'}
        assert fresh.query(AuditLog).count()==1


@pytest.mark.parametrize('kind',['history','reset','ensure'])
def test_lifecycle_preserves_unflushed_and_flushed_caller_work(context_world,kind):
    from core.models import User
    client,engine,user_id=context_world;db=client.app.dependency_overrides[get_db]()
    service=CanvasContextService(db,tenant_id='t-a')
    actor=db.get(User,user_id);actor.first_name='Caller pending'
    def write():
        if kind=='history':return service.add_action_to_history('own-canvas',user_id,{'type':'proposal'},operation_id='caller')
        if kind=='reset':return service.reset_context('own-canvas',user_id,operation_id='caller')
        return service.get_or_create_context('own-canvas','document',user_id,initial_state={'bad':True},operation_id='caller')
    with pytest.raises(CanvasAuthorityError):write()
    assert actor in db.dirty and actor.first_name=='Caller pending'
    db.flush()
    with pytest.raises(CanvasAuthorityError):write()
    assert actor.first_name=='Caller pending'
    db.commit()
    with Session(engine) as fresh:
        assert fresh.get(User,user_id).first_name=='Caller pending'
        assert fresh.get(CanvasContext,'own-context').current_state=={'value':'Original'}
        assert fresh.query(AuditLog).count()==0


def test_direct_create_has_original_receipt_and_does_not_ensure_existing(context_world):
    client,engine,user_id=context_world;db=client.app.dependency_overrides[get_db]()
    service=CanvasContextService(db,tenant_id='t-a')
    with Session(engine) as peer:
        peer.delete(peer.get(CanvasContext,'own-context'));peer.commit()
    first=service.create_context('own-canvas','document',user_id,initial_state={'first':True},operation_id='direct-create')
    again=service.create_context('own-canvas','document',user_id,initial_state={'first':True},operation_id='direct-create')
    assert first.id==again.id
    with pytest.raises(CanvasAuthorityError) as refused:
        service.create_context('own-canvas','document',user_id,initial_state={'replacement':True},operation_id='different-create')
    assert refused.value.status_code==409
    with Session(engine) as fresh:
        assert fresh.query(CanvasContext).filter(CanvasContext.canvas_id=='own-canvas').one().current_state=={'first':True}
        assert fresh.query(AuditLog).count()==1


def test_direct_create_preparation_does_not_commit_or_add_receipt(context_world):
    client,engine,user_id=context_world;db=client.app.dependency_overrides[get_db]()
    with Session(engine) as peer:
        peer.delete(peer.get(CanvasContext,'own-context'));peer.commit()
    service=CanvasContextService(db,tenant_id='t-a')
    prepared=service.create_context('own-canvas','document',user_id,initial_state={'prepared':True},commit=False)
    assert prepared.current_state=={'prepared':True}
    with Session(engine) as fresh:
        assert fresh.query(CanvasContext).filter(CanvasContext.canvas_id=='own-canvas').count()==0
        assert fresh.query(AuditLog).count()==0
    db.rollback()
    with Session(engine) as fresh:assert fresh.query(CanvasContext).filter(CanvasContext.canvas_id=='own-canvas').count()==0


def test_direct_create_postcommit_object_read_failure_is_not_refusal(context_world,monkeypatch):
    client,engine,user_id=context_world;db=client.app.dependency_overrides[get_db]()
    with Session(engine) as peer:
        peer.delete(peer.get(CanvasContext,'own-context'));peer.commit()
    service=CanvasContextService(db,tenant_id='t-a')
    def unreadable(*args,**kwargs):
        raise CanvasAuthorityError('private read failure',status_code=403,code='CANVAS_ACTOR_REFUSED')
    monkeypatch.setattr(service,'get_context',unreadable)
    with pytest.raises(CanvasAuthorityError) as refused:
        service.create_context('own-canvas','document',user_id,operation_id='readback-create')
    assert refused.value.status_code==503 and refused.value.code=='COMMITTED_UNVERIFIED'
    with Session(engine) as fresh:
        assert fresh.query(CanvasContext).filter(CanvasContext.canvas_id=='own-canvas').count()==1
        assert fresh.query(AuditLog).count()==1
        operation=fresh.query(AuditLog).one().id
    recovery=client.get('/api/canvas/own-canvas/context/operations/create/'+operation)
    assert recovery.status_code==200,recovery.text
