"""Failure-first public Canvas context controls; scratch SQL, no model calls."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session
from tests.test_skill_package_delete_truth import scratch
from core.models import Canvas, CanvasContext, User
from core.auth import get_current_user
from core.database import get_db
from services.canvas_context_service import CanvasContextService
from api import canvas_routes

@pytest.fixture
def context_world(scratch):
    db, actor, peer, _, engine=scratch
    db.add_all([
        Canvas(id='own-canvas',tenant_id='t-a',workspace_id='ws-a',created_by=actor.id,name='Own',canvas_type='document',status='active',content={'value':'Original'}),
        Canvas(id='peer-canvas',tenant_id='t-b',workspace_id='ws-b',created_by=peer.id,name='Peer',canvas_type='document',status='active',content={'value':'Peer'}),
        CanvasContext(id='own-context',canvas_id='own-canvas',tenant_id='t-a',canvas_type='document',user_id=actor.id,agent_id=None,current_state={'value':'Original'},user_corrections=[]),
    ]);db.commit()
    app=FastAPI();app.include_router(canvas_routes.router)
    app.dependency_overrides[get_current_user]=lambda:actor
    app.dependency_overrides[get_db]=lambda:db
    with TestClient(app) as client:yield client,engine,actor.id

@pytest.mark.parametrize('kind',['state','correction'])
@pytest.mark.parametrize('change',[None,{'is_active':False},{'status':'suspended'},{'tenant_id':'reassigned-account'}])
def test_public_context_write_rechecks_authority_before_commit(context_world,monkeypatch,kind,change):
    client,engine,actor_id=context_world
    original=CanvasContextService.get_context;changed=[]
    def resolve_then_revoke(self,*args,**kwargs):
        context=original(self,*args,**kwargs)
        if change and not changed:
            with Session(engine) as peer:
                peer.execute(update(User).where(User.id==actor_id).values(**change));peer.commit()
            changed.append(True)
        return context
    monkeypatch.setattr(CanvasContextService,'get_context',resolve_then_revoke)
    if kind=='state':response=client.put('/api/canvas/own-canvas/context/state',json={'state_update':{'value':'Unauthorized replacement'}})
    else:response=client.post('/api/canvas/own-canvas/context/correction',json={'original_action':{'value':'Original'},'corrected_action':{'value':'Unverified lesson'},'context_info':'Synthetic manual correction'})
    with Session(engine) as fresh:
        row=fresh.get(CanvasContext,'own-context')
        if change:
            actor=fresh.get(User,actor_id)
            assert all(getattr(actor,k)==v for k,v in change.items())
            assert response.status_code in (401,403,404,409),(response.status_code,response.json(),row.current_state,row.user_corrections)
            assert row.current_state=={'value':'Original'} and row.user_corrections==[]
        else:
            assert response.status_code==200,response.text
            if kind=='state':assert row.current_state=={'value':'Unauthorized replacement'}
            else:assert len(row.user_corrections)==1

@pytest.mark.parametrize('canvas_id',['own-canvas','peer-canvas'])
def test_public_context_creation_requires_its_durable_canvas(context_world,canvas_id):
    client,engine,actor_id=context_world
    response=client.post('/api/canvas/'+canvas_id+'/context',json={'canvas_type':'document','initial_state':{'value':'New'}})
    with Session(engine) as fresh:
        row=fresh.query(CanvasContext).filter(CanvasContext.canvas_id==canvas_id,CanvasContext.user_id==actor_id).first()
        if canvas_id=='peer-canvas':
            assert response.status_code in (403,404),(response.status_code,response.json(),row.id if row else None)
            assert row is None
        else:assert response.status_code==200,response.text
