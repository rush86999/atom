"""Real internal chat-to-Canvas binder, current authority and durable identities."""
import contextlib
import pytest
from sqlalchemy.orm import Session
from core.models import AgentRegistry,ChatSession,CanvasContext,User
from services.canvas_context_service import CanvasContextService
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

@pytest.fixture
def binding_world(context_world,monkeypatch):
    client,engine,actor_id=context_world
    with Session(engine) as setup:
        setup.add_all([AgentRegistry(id='binding-own',name='Own binding',category='operations',module_path='test',class_name='Test',status='student',tenant_id='t-a',workspace_id='ws-a'),
            AgentRegistry(id='binding-peer',name='Peer binding',category='operations',module_path='test',class_name='Test',status='student',tenant_id='t-b',workspace_id='ws-b'),
            ChatSession(id='binding-session',user_id=actor_id),ChatSession(id='peer-session',user_id='peer-owner')]);setup.commit()
    @contextlib.contextmanager
    def local():
        with Session(engine) as db:yield db
    monkeypatch.setattr('core.database.get_db_session',local)
    return client,engine,actor_id

@pytest.mark.parametrize('agent_id',['binding-own','binding-peer','missing-agent'])
def test_chat_binding_requires_current_scoped_agent(binding_world,agent_id):
    from integrations.chat_routes import _bind_canvas_chat_session
    _,engine,actor_id=binding_world
    result=_bind_canvas_chat_session('own-canvas','document',actor_id,'t-a',agent_id,'binding-session')
    with Session(engine) as fresh:
        row=fresh.get(CanvasContext,'own-context')
        if agent_id=='binding-own':
            assert result is True
            assert row.agent_id==agent_id and row.current_state['chat_session_id']=='binding-session'
        else:
            assert result is False
            assert row.agent_id is None and row.current_state=={'value':'Original'}

@pytest.mark.parametrize('session_id',['peer-session','missing-session'])
def test_chat_binding_requires_its_durable_conversation(binding_world,session_id):
    from integrations.chat_routes import _bind_canvas_chat_session
    _,engine,actor_id=binding_world
    result=_bind_canvas_chat_session('own-canvas','document',actor_id,'t-a','binding-own',session_id)
    assert result is False
    with Session(engine) as fresh:
        row=fresh.get(CanvasContext,'own-context')
        assert row.agent_id is None and row.current_state=={'value':'Original'}


def test_revocation_after_context_read_cannot_leave_partial_agent_stamp(binding_world,monkeypatch):
    from integrations.chat_routes import _bind_canvas_chat_session
    _,engine,actor_id=binding_world
    original=CanvasContextService.get_context;changed=[]
    def read_then_revoke(self,*args,**kwargs):
        row=original(self,*args,**kwargs)
        if not changed:
            with Session(engine) as peer:peer.get(User,actor_id).is_active=False;peer.commit()
            changed.append(True)
        return row
    monkeypatch.setattr(CanvasContextService,'get_context',read_then_revoke)
    assert _bind_canvas_chat_session('own-canvas','document',actor_id,'t-a','binding-own','binding-session') is False
    with Session(engine) as fresh:
        row=fresh.get(CanvasContext,'own-context')
        assert not fresh.get(User,actor_id).is_active
        assert row.agent_id is None and row.current_state=={'value':'Original'}


@pytest.mark.parametrize('flushed',[False,True])
def test_direct_binding_refusal_preserves_caller_transaction(binding_world,flushed):
    from core.database import get_db
    from core.canvas_authority import CanvasAuthorityError
    client,engine,actor_id=binding_world;db=client.app.dependency_overrides[get_db]()
    db.get(User,actor_id).first_name='Caller binding work'
    if flushed:db.flush()
    with pytest.raises(CanvasAuthorityError) as refused:
        CanvasContextService(db,tenant_id='t-a').bind_context('own-canvas','document',actor_id,'binding-own','binding-session')
    assert refused.value.code=='CALLER_TRANSACTION_OWNED'
    assert db.get(User,actor_id).first_name=='Caller binding work'
    with Session(engine) as fresh:assert fresh.get(User,actor_id).first_name=='Ada'
    db.commit()
    with Session(engine) as fresh:
        assert fresh.get(User,actor_id).first_name=='Caller binding work'
        assert fresh.get(CanvasContext,'own-context').agent_id is None

@pytest.mark.parametrize('new_context',[False,True])
def test_agent_and_conversation_binding_commit_together_once(binding_world,new_context):
    from sqlalchemy import event
    from integrations.chat_routes import _bind_canvas_chat_session
    _,engine,actor_id=binding_world
    if new_context:
        with Session(engine) as setup:setup.delete(setup.get(CanvasContext,'own-context'));setup.commit()
    snapshots=[]
    def committed(db):
        if db.get_bind() is not engine:return
        with Session(engine) as fresh:
            row=fresh.query(CanvasContext).filter(CanvasContext.canvas_id=='own-canvas',CanvasContext.user_id==actor_id).one()
            snapshots.append((row.agent_id,row.current_state.get('chat_session_id')))
    event.listen(Session,'after_commit',committed)
    try:assert _bind_canvas_chat_session('own-canvas','document',actor_id,'t-a','binding-own','binding-session') is True
    finally:event.remove(Session,'after_commit',committed)
    assert snapshots==[('binding-own','binding-session')]


def test_conversation_peer_change_rolls_back_both_binding_fields(binding_world,monkeypatch):
    from integrations.chat_routes import _bind_canvas_chat_session
    _,engine,actor_id=binding_world
    original=CanvasContextService._guard_context_write;changed=[]
    def peer_then_claim(self,*args,**kwargs):
        if not changed:
            with Session(engine) as peer:peer.get(ChatSession,'binding-session').user_id='peer-owner';peer.commit()
            changed.append(True)
        return original(self,*args,**kwargs)
    monkeypatch.setattr(CanvasContextService,'_guard_context_write',peer_then_claim)
    assert _bind_canvas_chat_session('own-canvas','document',actor_id,'t-a','binding-own','binding-session') is False
    with Session(engine) as fresh:
        assert fresh.get(ChatSession,'binding-session').user_id=='peer-owner'
        row=fresh.get(CanvasContext,'own-context')
        assert row.agent_id is None and row.current_state=={'value':'Original'}
