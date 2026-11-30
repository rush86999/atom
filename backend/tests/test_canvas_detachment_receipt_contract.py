"""Detach must reconcile one scoped presence/context/audit decision."""
from types import SimpleNamespace
import pytest
from sqlalchemy.orm import Session
from core.models import User,CanvasContext,AgentCanvasPresence,AuditLog
from tests.test_canvas_attachment_receipt_contract import attach_world,request
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

@pytest.fixture
def detach_world(attach_world,monkeypatch):
    client,engine,actor_id,events=attach_world
    async def broadcast(*args):events.append(args)
    monkeypatch.setattr('core.websockets.get_connection_manager',lambda:SimpleNamespace(broadcast_event=broadcast,AGENT_JOIN_CANVAS='join',AGENT_LEAVE_CANVAS='leave'))
    response=request(client);assert response.status_code==200,response.text
    return client,engine,actor_id,events

def detach(client,agent='attach-own'):
    return client.delete('/api/canvas/own-canvas/agents/'+agent,params={'operation_id':'detach-original'})

def test_detach_clears_bound_context_and_receipts_one_sql_unit(detach_world):
    client,engine,_,events=detach_world
    response=detach(client);assert response.status_code==200,response.text
    assert response.json()['verification']['effect']=='committed'
    with Session(engine) as db:
        assert db.get(CanvasContext,'own-context').agent_id is None
        assert db.query(AgentCanvasPresence).one().status=='left'
        assert db.query(AuditLog).filter(AuditLog.action=='canvas_agent_detached').count()==1
    assert len(events)==2

def test_original_detach_replays_without_a_second_leave(detach_world):
    client,engine,_,events=detach_world
    first=detach(client);assert first.status_code==200,first.text
    replay=detach(client);assert replay.status_code==200,replay.text
    assert replay.json()['verification']['status']=='already_applied'
    with Session(engine) as db:assert db.query(AuditLog).filter(AuditLog.action=='canvas_agent_detached').count()==1
    assert len(events)==2

def test_inactive_actor_cannot_detach(detach_world):
    client,engine,actor_id,events=detach_world
    with Session(engine) as peer:peer.get(User,actor_id).is_active=False;peer.commit()
    response=detach(client);assert response.status_code==403,response.text
    with Session(engine) as db:assert db.query(AgentCanvasPresence).one().status=='active'
    assert len(events)==1

def test_foreign_workspace_presence_cannot_be_detached(detach_world):
    client,engine,_,events=detach_world
    with Session(engine) as db:
        db.add(AgentCanvasPresence(id='foreign-legacy',agent_id='attach-peer',canvas_id='own-canvas',tenant_id='t-a',status='active'));db.commit()
    response=detach(client,'attach-peer');assert response.status_code==404,response.text
    with Session(engine) as db:assert db.get(AgentCanvasPresence,'foreign-legacy').status=='active'
    assert len(events)==1

def test_detach_confirmed_rollback_preserves_binding_presence_and_audits(detach_world,monkeypatch):
    from sqlalchemy.exc import IntegrityError
    from core.database import get_db
    client,engine,_,events=detach_world;db=client.app.dependency_overrides[get_db]()
    def fail():raise IntegrityError('controlled commit',{},Exception('controlled'))
    monkeypatch.setattr(db,'commit',fail)
    response=detach(client);assert response.status_code==409,response.text
    assert response.json()['detail']['verification']['effect']=='none'
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').agent_id=='attach-own'
        assert fresh.query(AgentCanvasPresence).one().status=='active'
        assert fresh.query(AuditLog).filter(AuditLog.action=='canvas_agent_detached').count()==0
    assert len(events)==1

def test_detach_lost_confirmation_recovers_original_read_only(detach_world,monkeypatch):
    from core.database import get_db
    client,engine,_,events=detach_world;db=client.app.dependency_overrides[get_db]();commit=db.commit
    def lose():commit();raise RuntimeError('private detach marker')
    monkeypatch.setattr(db,'commit',lose)
    response=detach(client);assert response.status_code==503,response.text
    assert response.json()['detail']['verification']['effect']=='unknown'
    assert 'private detach marker' not in response.text
    monkeypatch.setattr(db,'commit',commit)
    operation=response.json()['detail']['operation_id']
    recovered=client.get('/api/canvas/own-canvas/agents/detach-operations/'+operation)
    assert recovered.status_code==200,recovered.text
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').agent_id is None
        assert fresh.query(AuditLog).filter(AuditLog.action=='canvas_agent_detached').count()==1
    assert len(events)==1

def test_original_detach_never_cancels_a_later_reattachment(detach_world):
    client,engine,_,events=detach_world
    first=detach(client);assert first.status_code==200,first.text
    joined=request(client,operation='attach-later');assert joined.status_code==200,joined.text
    replay=detach(client);assert replay.status_code==503,replay.text
    assert replay.json()['detail']['verification']['effect']=='committed'
    with Session(engine) as fresh:
        assert fresh.get(CanvasContext,'own-context').agent_id=='attach-own'
        assert fresh.query(AgentCanvasPresence).filter(AgentCanvasPresence.status=='active').count()==1
        assert fresh.query(AuditLog).filter(AuditLog.action=='canvas_agent_detached').count()==1
    assert len(events)==3

def test_legacy_presence_detach_does_not_invent_a_context(detach_world):
    client,engine,_,events=detach_world
    with Session(engine) as peer:
        peer.delete(peer.get(CanvasContext,'own-context'));peer.commit()
    response=detach(client);assert response.status_code==200,response.text
    with Session(engine) as fresh:
        assert fresh.query(CanvasContext).filter(CanvasContext.canvas_id=='own-canvas').count()==0
        assert fresh.query(AgentCanvasPresence).one().status=='left'
    assert len(events)==2
