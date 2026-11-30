"""A committed peer intent wins before the original guard resumes."""
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from core.models import ConversationEvent
from core.database import get_db
from core.auth import get_current_user
from tests.test_conversation_learning_routes import route_env
from tests.test_conversation_learning_proposal_identity import proposal

@pytest.mark.parametrize('changed_peer', [False, True])
def test_committed_peer_proposal_is_preserved(route_env, monkeypatch, changed_peer):
    import api.conversation_learning_routes as routes
    env=route_env;factory=sessionmaker(bind=env['db'].get_bind(),expire_on_commit=False)
    def request_db():
        with factory() as db:yield db
    app=env['client'].app
    app.dependency_overrides[get_db]=request_db
    app.dependency_overrides[get_current_user]=lambda:SimpleNamespace(id='user-1')
    client=TestClient(app);original_write=routes._learning_write;winner=[]
    def inject_peer(authority,function,*args,**kwargs):
        if function is routes.save_candidate and not winner:
            winner.append(None)
            body=proposal(proposed_lesson='Peer committed guidance') if changed_peer else proposal()
            peer=client.post('/api/conversation-learning/candidates',json=body)
            assert peer.status_code == 200,peer.text
            winner[0]=peer.json()['candidate']
        return original_write(authority,function,*args,**kwargs)
    monkeypatch.setattr(routes,'_learning_write',inject_peer)
    response=client.post('/api/conversation-learning/candidates',json=proposal())
    assert response.status_code == (409 if changed_peer else 200),response.text
    if not changed_peer:assert response.json()['candidate'] == winner[0]
    with factory() as db:
        rows=db.query(ConversationEvent).filter(ConversationEvent.kind=='learning_candidate_created').all()
        assert len(rows) == 1
        import json
        assert json.loads(rows[0].payload_json)['candidate'] == winner[0]


@pytest.mark.parametrize('changed_material', [False, True])
def test_overlapping_sqlite_requests_use_real_durable_guard(route_env, monkeypatch, changed_material):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    import core.conversation_learning as learning
    env=route_env;factory=sessionmaker(bind=env['db'].get_bind(),expire_on_commit=False)
    def request_db():
        with factory() as db:yield db
    app=env['client'].app
    app.dependency_overrides[get_db]=request_db
    app.dependency_overrides[get_current_user]=lambda:SimpleNamespace(id='user-1')
    barrier=Barrier(2);guard=learning._begin_candidate_write_guard
    def overlap(db,candidate):
        barrier.wait(timeout=20)
        return guard(db,candidate)
    monkeypatch.setattr(learning,'_begin_candidate_write_guard',overlap)
    def submit(index):
        body=proposal(proposed_lesson='Other simultaneous material') if changed_material and index else proposal()
        with TestClient(app) as client:
            response=client.post('/api/conversation-learning/candidates',json=body)
            return response.status_code,response.json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(submit,[0,1]))
    assert sorted(status for status,_ in results) == ([200,409] if changed_material else [200,200]),results
    if not changed_material:
        assert results[0][1]['candidate']['candidate_id'] == results[1][1]['candidate']['candidate_id']
    with factory() as db:
        assert db.query(ConversationEvent).filter(ConversationEvent.kind=='learning_candidate_created').count() == 1
