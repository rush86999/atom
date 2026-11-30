"""The principal must still hold permission at the learning decision write."""
import pytest
from sqlalchemy.orm import sessionmaker
from core.models import User, ConversationEvent
from tests.test_conversation_learning_routes import route_env, _create_candidate

@pytest.mark.parametrize('change', ['unchanged', 'disabled', 'demoted', 'workspace'])
def test_confirm_rechecks_current_principal_at_durable_write(route_env, monkeypatch, change):
    from api import conversation_learning_routes as routes
    env = route_env
    candidate = _create_candidate(env)['candidate']
    factory = sessionmaker(bind=env['db'].get_bind(), expire_on_commit=False)
    with factory() as db: before = db.query(ConversationEvent).count()
    original = routes._revalidate_source
    called = []
    def peer_change(db, user, value):
        result = original(db, user, value)
        if not called:
            called.append(True)
            with factory() as peer:
                actor = peer.get(User, env['user'].id)
                if change == 'disabled': actor.is_active = False
                elif change == 'demoted': actor.role = 'viewer'
                elif change == 'workspace': actor.workspace_id = 'ws-peer'
                peer.commit()
        return result
    monkeypatch.setattr(routes, '_revalidate_source', peer_change)
    response = env['client'].post(
        f"/api/conversation-learning/candidates/{candidate['candidate_id']}/confirm",
        json={'thread_id':'thread-1','reviewer':'untrusted-client-value','expected_revision':candidate['revision']})
    assert called
    if change == 'unchanged':
        assert response.status_code == 200, response.text
        assert response.json()['candidate']['status'] == 'confirmed'
        with factory() as db: assert db.query(ConversationEvent).count() == before + 1
    else:
        assert response.status_code in (403, 409), response.text
        with factory() as db:
            assert db.query(ConversationEvent).count() == before
            actor = db.get(User, env['user'].id)
            if change == 'disabled': assert actor.is_active is False
            elif change == 'demoted': assert actor.role == 'viewer'
            else: assert actor.workspace_id == 'ws-peer'
