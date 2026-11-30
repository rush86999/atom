"""All public lesson decisions use the same current principal/scope fence."""
import pytest
from sqlalchemy.orm import sessionmaker
from sqlalchemy import delete
from core.models import User, AgentRegistry, ConversationEvent
from tests.test_conversation_learning_routes import route_env, _create_candidate


@pytest.mark.parametrize('action', ['create', 'confirm', 'reject', 'revise', 'promote'])
@pytest.mark.parametrize('change', ['unchanged', 'status', 'disabled', 'role', 'tenant', 'workspace', 'deleted', 'target'])
def test_public_learning_writers_claim_current_authority(route_env, monkeypatch, action, change):
    from api import conversation_learning_routes as routes
    env = route_env
    if action == 'create':
        url = '/api/conversation-learning/candidates'
        body = {'thread_id':'thread-1','agent_id':'agent-1',
                'proposed_lesson':'Keep context-specific instructions.', 'method_status':'unresolved'}
        function_name = 'save_candidate'
    else:
        row = _create_candidate(env)['candidate']
        url = f"/api/conversation-learning/candidates/{row['candidate_id']}/{action}"
        body = {'thread_id':'thread-1','expected_revision':row['revision'], 'reviewer':'ignored-client'}
        function_name = {'confirm':'confirm_candidate','reject':'reject_candidate',
                         'revise':'revise_candidate','promote':'promote_candidate'}[action]
        if action == 'revise': body['proposed_lesson'] = 'Use the corrected contextual instructions.'
        if action == 'promote':
            confirmed = env['client'].post(url.rsplit('/',1)[0]+'/confirm',json=body)
            assert confirmed.status_code == 200, confirmed.text
            body['expected_digest'] = confirmed.json()['review']['digest']
    factory = sessionmaker(bind=env['db'].get_bind(), expire_on_commit=False)
    with factory() as db:
        before = db.query(ConversationEvent).count()
        prior_config = db.get(AgentRegistry, 'agent-1').configuration
    original = routes._learning_write
    calls = []
    def after_validation(authority, function, *args, **kwargs):
        if function.__name__ == function_name and not calls:
            calls.append(True)
            with factory() as peer:
                actor = peer.get(User, 'user-1')
                if change == 'status': actor.status = 'suspended'
                elif change == 'disabled': actor.is_active = False
                elif change == 'role': actor.role = 'viewer'
                elif change == 'tenant': actor.tenant_id = 't-peer'
                elif change == 'workspace': actor.workspace_id = 'ws-peer'
                elif change == 'deleted':
                    # Model committed row absence without ORM nulling the owned
                    # Canvas.created_by required FK before the tested request.
                    peer.execute(delete(User).where(User.id == 'user-1'))
                elif change == 'target': peer.get(AgentRegistry, 'agent-1').workspace_id = 'ws-peer'
                peer.commit()
        return original(authority, function, *args, **kwargs)
    monkeypatch.setattr(routes, '_learning_write', after_validation)
    response = env['client'].post(url,json=body)
    assert calls
    if change == 'unchanged':
        assert response.status_code == 200, response.text
        with factory() as db: assert db.query(ConversationEvent).count() > before
    else:
        assert response.status_code == 403, response.text
        assert response.json()['detail']['verification']['effect'] == 'none'
        with factory() as db:
            assert db.query(ConversationEvent).count() == before
            assert db.get(AgentRegistry, 'agent-1').configuration == prior_config
            if change == 'target': assert db.get(AgentRegistry, 'agent-1').workspace_id == 'ws-peer'
            elif change == 'deleted': assert db.get(User, 'user-1') is None
