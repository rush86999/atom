"""Parallel coordination endpoints must share guarded Canvas decisions."""
from types import SimpleNamespace
import pytest
from sqlalchemy.orm import Session
from fastapi.testclient import TestClient
from core.models import User,AgentCanvasPresence,AuditLog,CanvasContext
from tests.test_canvas_attachment_receipt_contract import attach_world
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

@pytest.fixture
def coordination_world(attach_world,monkeypatch):
    from api.agent_coordination_routes import router
    client,engine,actor_id,events=attach_world;client.app.include_router(router)
    async def broadcast(*args):events.append(args)
    monkeypatch.setattr('core.websockets.get_connection_manager',lambda:SimpleNamespace(broadcast_event=broadcast,AGENT_JOIN_CANVAS='join',AGENT_LEAVE_CANVAS='leave'))
    with TestClient(client.app,raise_server_exceptions=False) as boundary:
        yield boundary,engine,actor_id,events

def join(client,canvas='own-canvas',agent='attach-own'):
    return client.post(f'/api/agent-coordination/canvas/{canvas}/agents/{agent}/join',params={'operation_id':'coord-original'})

@pytest.mark.parametrize('state',['inactive','demoted','foreign_agent','foreign_canvas'])
def test_parallel_join_refuses_stale_authority_and_foreign_targets(coordination_world,state):
    client,engine,actor_id,events=coordination_world
    if state in ['inactive','demoted']:
        with Session(engine) as peer:
            actor=peer.get(User,actor_id)
            if state=='inactive':actor.is_active=False
            else:actor.role='viewer'
            peer.commit()
    response=join(client,canvas='peer-canvas' if state=='foreign_canvas' else 'own-canvas',agent='attach-peer' if state=='foreign_agent' else 'attach-own')
    assert response.status_code==(403 if state in ['inactive','demoted'] else 404),response.text
    with Session(engine) as db:assert db.query(AgentCanvasPresence).count()==db.query(AuditLog).count()==0
    assert events==[]

def test_parallel_join_and_leave_share_original_receipts(coordination_world):
    client,engine,_,events=coordination_world
    first=join(client);assert first.status_code==200,first.text
    repeated=join(client);assert repeated.status_code==200,repeated.text
    assert repeated.json()['data']['verification']['status']=='already_applied'
    response=client.delete('/api/agent-coordination/canvas/own-canvas/agents/attach-own',params={'operation_id':'coord-detach'})
    assert response.status_code==200,response.text
    with Session(engine) as db:
        assert db.get(CanvasContext,'own-context').agent_id is None
        assert db.query(AuditLog).count()==2
    assert len(events)==2

@pytest.mark.parametrize('state',['inactive','foreign_agent'])
def test_parallel_read_uses_current_scoped_canvas_reader(coordination_world,state):
    client,engine,actor_id,_=coordination_world
    with Session(engine) as db:
        db.add(AgentCanvasPresence(id='legacy-peer',agent_id='attach-peer',canvas_id='own-canvas',tenant_id='t-a',status='active'))
        if state=='inactive':db.get(User,actor_id).is_active=False
        db.commit()
    response=client.get('/api/agent-coordination/canvas/own-canvas/agents')
    if state=='inactive':assert response.status_code==403,response.text
    else:
        assert response.status_code==200,response.text
        assert response.json()['data']==[],response.text

def test_role_revoked_after_permission_dependency_is_rechecked(coordination_world,monkeypatch):
    from core.rbac_service import RBACService,Permission
    client,engine,actor_id,events=coordination_world
    original=RBACService.check_permission;changed=[]
    def grant_then_demote(user,permission):
        allowed=original(user,permission)
        if allowed and permission==Permission.AGENT_RUN and not changed:
            with Session(engine) as peer:peer.get(User,actor_id).role='viewer';peer.commit()
            changed.append(True)
        return allowed
    monkeypatch.setattr(RBACService,'check_permission',staticmethod(grant_then_demote))
    response=join(client);assert response.status_code==403,response.text
    with Session(engine) as db:
        assert db.get(User,actor_id).role=='viewer'
        assert db.query(AgentCanvasPresence).count()==db.query(AuditLog).count()==0
    assert events==[]

def test_role_revoked_after_writer_resolution_loses_claim(coordination_world,monkeypatch):
    import core.agent_decision_write_service as decisions
    client,engine,actor_id,events=coordination_world
    original=decisions._resolve_actor;changed=[]
    def resolve_then_demote(*args,**kwargs):
        actor=original(*args,**kwargs)
        if actor.get('ok') and not changed:
            with Session(engine) as peer:peer.get(User,actor_id).role='viewer';peer.commit()
            changed.append(True)
        return actor
    monkeypatch.setattr(decisions,'_resolve_actor',resolve_then_demote)
    response=join(client);assert response.status_code==409,response.text
    assert response.json()['detail']['verification']['effect']=='none'
    with Session(engine) as db:
        assert db.get(User,actor_id).role=='viewer'
        assert db.get(CanvasContext,'own-context').agent_id is None
        assert db.query(AgentCanvasPresence).count()==db.query(AuditLog).count()==0
    assert events==[]

def test_permission_and_authenticated_subject_cannot_diverge(coordination_world,monkeypatch):
    client,engine,_,events=coordination_world
    # FastAPI >=0.137 preserves included routers rather than flattening them.
    # The boundary control must not depend on application route-list layout.
    monkeypatch.setattr(type(client.app),'routes',property(lambda self: ()))
    from inspect import signature
    from api.agent_coordination_routes import add_agent_to_canvas
    permission=signature(add_agent_to_canvas).parameters['user'].default.dependency
    client.app.dependency_overrides[permission]=lambda:SimpleNamespace(id='another-subject',role='admin',tenant_id='t-a')
    response=join(client);assert response.status_code==403,response.text
    with Session(engine) as db:assert db.query(AgentCanvasPresence).count()==db.query(AuditLog).count()==0
    assert events==[]


@pytest.mark.parametrize('detach',[False,True])
def test_parallel_original_receipt_survives_dependency_role_loss(coordination_world,monkeypatch,detach):
    from core.rbac_service import RBACService,Permission
    client,engine,actor_id,events=coordination_world
    first=join(client);assert first.status_code==200,first.text
    def repeat():
        if detach:
            return client.delete('/api/agent-coordination/canvas/own-canvas/agents/attach-own',
                params={'operation_id':'coord-detach'})
        return join(client)
    if detach:
        first=repeat();assert first.status_code==200,first.text
    original=RBACService.check_permission;changed=[]
    def grant_then_demote(user,permission):
        allowed=original(user,permission)
        if allowed and permission==Permission.AGENT_RUN and not changed:
            with Session(engine) as peer:peer.get(User,actor_id).role='viewer';peer.commit()
            changed.append(True)
        return allowed
    monkeypatch.setattr(RBACService,'check_permission',staticmethod(grant_then_demote))
    response=repeat();assert response.status_code==403,response.text
    detail=response.json()['detail']
    assert detail['operation_id']==first.json()['data']['operation_id']
    assert detail['verification']['effect']=='unknown'
    assert detail['verification']['replay']=='do_not_repeat'
    with Session(engine) as fresh:
        assert fresh.get(User,actor_id).role=='viewer'
        assert fresh.query(AuditLog).count()==(2 if detach else 1)
    assert len(events)==(2 if detach else 1)
