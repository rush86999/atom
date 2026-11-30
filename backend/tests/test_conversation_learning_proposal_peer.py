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
