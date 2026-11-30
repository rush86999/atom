"""Real public save/CRUD/oracle must feed only its current correction source.

Identity, prior draft provenance and transport leaves are controlled. Save,
source admission, correction/feedback, job, journal and receipt SQL are real.
"""
from contextlib import contextmanager
from datetime import datetime,timezone
from unittest.mock import AsyncMock
import time
import pytest
from sqlalchemy.orm import Session
from core.models import Canvas,CanvasAudit,CanvasContext,AgentFeedback,TaskOperationRecord,AuditLog,User
from tests.test_canvas_attachment_receipt_contract import attach_world,request
from tests.test_canvas_context_write_authority_contract import context_world
from tests.test_skill_package_delete_truth import scratch

@pytest.fixture
def save_world(attach_world,monkeypatch):
    import core.database as database
    import core.student_learning_service as lessons
    from tools import canvas_crud_tool
    client,engine,actor_id,_=attach_world
    assert request(client).status_code==200
    @contextmanager
    def factory():
        with Session(engine) as db:yield db
    monkeypatch.setattr(database,'get_db_session',factory)
    monkeypatch.setattr(canvas_crud_tool,'_broadcast_canvas_update',AsyncMock())
    scopes=[]
    def no_model(**kwargs):scopes.append((kwargs['workspace_id'],kwargs['tenant_id']));return None
    monkeypatch.setattr(lessons,'_correction_llm',no_model)
    def draft():
        with Session(engine) as db:
            db.add(CanvasAudit(id='real-agent-draft',canvas_id='own-canvas',tenant_id='t-a',
                user_id=actor_id,agent_id='attach-own',canvas_type='document',action_type='update',
                details_json={'content':{'value':'Original'}},created_at=datetime.now(timezone.utc)))
            db.commit()
    return client,engine,actor_id,scopes,draft


def save(client):
    return client.put('/api/canvas/own-canvas',params={'canvas_type':'document','operation_id':'save-consumer-original'},json={'value':'Saved exact value'})


def test_verified_public_save_teaches_once_and_replay_does_not_teach(save_world):
    client,engine,_,scopes,draft=save_world;draft()
    first=save(client);assert first.status_code==200,first.text
    assert first.json()['verification']['status']=='verified',first.text
    for _ in range(50):
        with Session(engine) as db:
            row=db.query(TaskOperationRecord).first()
            if row is not None and row.status=='succeeded':break
        time.sleep(.05)
    else:pytest.fail('Original save correction did not reach its durable fallback')
    repeated=save(client);assert repeated.status_code==200,repeated.text
    with Session(engine) as db:
        assert db.get(Canvas,'own-canvas').content=={'value':'Saved exact value'}
        assert len(db.get(CanvasContext,'own-context').user_corrections)==1
        assert db.query(AgentFeedback).count()==db.query(TaskOperationRecord).count()==1
        assert db.query(AuditLog).filter(AuditLog.action=='canvas_correction_distilled').count()==1
    assert scopes==[('ws-a','t-a')]


def test_save_without_content_bearing_agent_draft_creates_no_false_lesson(save_world):
    client,engine,_,scopes,_=save_world
    response=save(client);assert response.status_code==200,response.text
    assert response.json()['verification']['status']=='verified'
    with Session(engine) as db:
        assert db.query(AgentFeedback).count()==db.query(TaskOperationRecord).count()==0
        assert db.get(CanvasContext,'own-context').user_corrections==[]
    assert scopes==[]


def test_revocation_after_save_preserves_save_and_refuses_later_learning(save_world,monkeypatch):
    from api import canvas_routes
    client,engine,actor_id,scopes,draft=save_world;draft()
    original=canvas_routes._maybe_record_canvas_correction
    def revoke(*args,**kwargs):
        with Session(engine) as peer:peer.get(User,actor_id).is_active=False;peer.commit()
        return original(*args,**kwargs)
    monkeypatch.setattr(canvas_routes,'_maybe_record_canvas_correction',revoke)
    response=save(client);assert response.status_code==200,response.text
    with Session(engine) as db:
        assert db.get(Canvas,'own-canvas').content=={'value':'Saved exact value'}
        assert db.get(User,actor_id).is_active is False
        assert db.query(AgentFeedback).count()==db.query(TaskOperationRecord).count()==0
    assert scopes==[]


def test_superseding_save_is_not_used_as_the_older_callback_source(save_world,monkeypatch):
    from api import canvas_routes
    client,engine,actor_id,scopes,draft=save_world;draft()
    original=canvas_routes._maybe_record_canvas_correction
    def peer_save(*args,**kwargs):
        with Session(engine) as peer:
            peer.get(Canvas,'own-canvas').content={'value':'Peer wins'}
            peer.add(CanvasAudit(id='peer-superseding-save',canvas_id='own-canvas',tenant_id='t-a',
                user_id=actor_id,canvas_type='document',action_type='update',details_json={'content':{'value':'Peer wins'}},created_at=datetime.now(timezone.utc)))
            peer.commit()
        return original(*args,**kwargs)
    monkeypatch.setattr(canvas_routes,'_maybe_record_canvas_correction',peer_save)
    response=save(client);assert response.status_code==200,response.text
    with Session(engine) as db:
        assert db.get(Canvas,'own-canvas').content=={'value':'Peer wins'}
        assert db.query(AgentFeedback).count()==db.query(TaskOperationRecord).count()==0
    assert scopes==[]
