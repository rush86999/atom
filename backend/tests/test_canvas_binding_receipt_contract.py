"""Original turn-bound conversation binding, scratch SQL and real chat adapter."""
import pytest
from tests.test_canvas_chat_binding_authority_contract import binding_world
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch
from core.database import get_db
from core.models import CanvasContext, AuditLog, ChatSession
from core.canvas_authority import CanvasAuthorityError
from services.canvas_context_service import CanvasContextService
from sqlalchemy.orm import Session


def bind(world, operation='original-turn', session='binding-session'):
    client,_,user_id=world
    return CanvasContextService(client.app.dependency_overrides[get_db](),tenant_id='t-a').bind_context(
        'own-canvas','document',user_id,'binding-own',session,operation_id=operation)


def test_binding_original_has_one_receipt(binding_world):
    for _ in range(2):bind(binding_world)
    with Session(binding_world[1]) as fresh:
        assert fresh.query(AuditLog).count()==1
        assert fresh.get(CanvasContext,'own-context').current_state['chat_session_id']=='binding-session'


def test_original_binding_cannot_replace_newer_conversation(binding_world):
    bind(binding_world)
    with Session(binding_world[1]) as peer:
        peer.get(CanvasContext,'own-context').current_state={'chat_session_id':'newer-conversation'};peer.commit()
    with pytest.raises(CanvasAuthorityError) as refused:bind(binding_world)
    assert refused.value.status_code==503
    with Session(binding_world[1]) as fresh:
        assert fresh.get(CanvasContext,'own-context').current_state=={'chat_session_id':'newer-conversation'}
        assert fresh.query(AuditLog).count()==1


def test_original_binding_changed_session_refused(binding_world):
    bind(binding_world)
    with Session(binding_world[1]) as setup:
        setup.add(ChatSession(id='second-own',user_id=binding_world[2]));setup.commit()
    with pytest.raises(CanvasAuthorityError) as refused:bind(binding_world,session='second-own')
    assert refused.value.status_code==409
    with Session(binding_world[1]) as fresh:
        assert fresh.get(CanvasContext,'own-context').current_state['chat_session_id']=='binding-session'
        assert fresh.query(AuditLog).count()==1


def test_changed_conversation_owner_invalidates_original(binding_world):
    bind(binding_world)
    with Session(binding_world[1]) as peer:
        peer.get(ChatSession,'binding-session').user_id='peer-owner';peer.commit()
    with pytest.raises(CanvasAuthorityError):bind(binding_world)
    with Session(binding_world[1]) as fresh:
        assert fresh.get(ChatSession,'binding-session').user_id=='peer-owner'
        assert fresh.query(AuditLog).count()==1


def test_read_only_binding_recovery_never_rebinds(binding_world):
    bind(binding_world)
    client,engine,_=binding_world
    with Session(engine) as fresh:operation=fresh.query(AuditLog).one().id
    response=client.get('/api/canvas/own-canvas/context/operations/bind/'+operation)
    assert response.status_code==200,response.text
    assert response.json()['data']['verification']['replay']=='do_not_repeat'
    with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1


def test_binding_commit_failure_rolls_back_target_and_receipt(binding_world,monkeypatch):
    from sqlalchemy.exc import IntegrityError
    client,engine,_=binding_world;db=client.app.dependency_overrides[get_db]()
    def fail():raise IntegrityError('controlled',{},Exception('private marker'))
    monkeypatch.setattr(db,'commit',fail)
    with pytest.raises(CanvasAuthorityError) as refused:bind(binding_world)
    assert refused.value.status_code==409
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').agent_id is None
        assert fresh.get(CanvasContext,'own-context').current_state=={'value':'Original'}
        assert fresh.query(AuditLog).count()==0


def test_binding_lost_confirmation_recovers_only_original(binding_world,monkeypatch):
    client,engine,_=binding_world;db=client.app.dependency_overrides[get_db]();commit=db.commit
    def lost():commit();raise RuntimeError('private marker')
    monkeypatch.setattr(db,'commit',lost)
    with pytest.raises(CanvasAuthorityError) as refused:bind(binding_world)
    assert refused.value.status_code==503
    monkeypatch.setattr(db,'commit',commit)
    bind(binding_world)
    with Session(engine) as fresh:assert fresh.query(AuditLog).count()==1


def test_real_chat_adapter_scopes_arbitrary_original_turn_key(binding_world):
    from integrations.chat_routes import _bind_canvas_chat_session
    _,engine,user_id=binding_world
    marker="synthetic turn with spaces / private-input"
    for _ in range(2):
        assert _bind_canvas_chat_session('own-canvas','document',user_id,'t-a','binding-own',
            'binding-session',operation_id=marker)
    with Session(engine) as fresh:
        row=fresh.query(AuditLog).one()
        assert marker not in row.id and marker not in row.metadata_json


def test_binding_turn_keys_are_personal_and_canvas_specific():
    from services.canvas_context_service import canvas_context_turn_operation
    original=canvas_context_turn_operation('bind','user-a','canvas-a','turn')
    assert original==canvas_context_turn_operation('bind','user-a','canvas-a','turn')
    assert original!=canvas_context_turn_operation('bind','user-b','canvas-a','turn')
    assert original!=canvas_context_turn_operation('bind','user-a','canvas-b','turn')
    assert original!=canvas_context_turn_operation('history','user-a','canvas-a','turn')
    assert canvas_context_turn_operation('bind','user-a','canvas-a',None) is None
