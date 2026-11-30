"""Original-intent lookup must remain safe across commit and authority changes."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from core.models import ConversationEvent
from tests.test_conversation_learning_routes import route_env
from tests.test_conversation_learning_proposal_identity import proposal, lookup

@pytest.mark.parametrize('cleanup_fails', [False, True])
def test_lost_proposal_commit_recovers_original_intent_without_post(route_env, monkeypatch, cleanup_fails, caplog):
    env = route_env
    commit, rollback = env['db'].commit, env['db'].rollback
    committed = []
    def lose():
        commit(); committed.append(True)
        raise ConnectionError('SYNTHETIC_PRIVATE_PROPOSAL_ACK')
    def cleanup():
        if committed and cleanup_fails:
            raise ConnectionError('SYNTHETIC_PRIVATE_PROPOSAL_CLEANUP')
        return rollback()
    monkeypatch.setattr(env['db'], 'commit', lose)
    monkeypatch.setattr(env['db'], 'rollback', cleanup)
    client = TestClient(env['client'].app, raise_server_exceptions=False)
    result = client.post('/api/conversation-learning/candidates', json=proposal())
    assert result.status_code == 503, result.text
    assert result.json()['detail']['verification']['effect'] == 'unknown'
    read = lookup(env)
    assert read.status_code == 200, read.text
    assert read.json()['candidate']['candidate_id'] == result.json()['detail']['candidate_id']
    assert env['db'].query(ConversationEvent).filter(ConversationEvent.kind == 'learning_candidate_created').count() == 1
    assert 'SYNTHETIC_PRIVATE' not in result.text + read.text + caplog.text

@pytest.mark.parametrize('change', [{'is_active': False}, {'role': 'viewer'}, {'workspace_id': 'ws-elsewhere'}])
def test_original_intent_read_and_replay_require_current_authority(route_env, change):
    env = route_env
    env['client'].post('/api/conversation-learning/candidates', json=proposal())
    for key, value in change.items(): setattr(env['user'], key, value)
    env['db'].commit()
    assert lookup(env).status_code in (403, 404)
    replay = env['client'].post('/api/conversation-learning/candidates', json=proposal())
    assert replay.status_code in (403, 404)
    assert env['db'].query(ConversationEvent).filter(ConversationEvent.kind == 'learning_candidate_created').count() == 1

def test_unique_intent_conflict_rolls_back_without_raw_sql(route_env, monkeypatch, caplog):
    import core.conversation_learning as learning
    env = route_env
    def conflict(*args, **kwargs):
        raise IntegrityError('SYNTHETIC_PRIVATE_SQL', {'private': 'value'}, Exception('SYNTHETIC_PRIVATE_BIND'))
    monkeypatch.setattr(learning, '_append_candidate_event', conflict)
    result = env['client'].post('/api/conversation-learning/candidates', json=proposal())
    assert result.status_code == 409, result.text
    assert env['db'].query(ConversationEvent).count() == 0
    assert 'SYNTHETIC_PRIVATE' not in result.text + caplog.text

def test_missing_current_state_is_unknown_not_recreation(route_env, monkeypatch):
    import core.conversation_learning as learning
    env = route_env
    original = env['client'].post('/api/conversation-learning/candidates', json=proposal()).json()['candidate']
    monkeypatch.setattr(learning, 'load_candidate', lambda *a, **k: None)
    for response in [lookup(env), env['client'].post('/api/conversation-learning/candidates', json=proposal())]:
        assert response.status_code == 503, response.text
        assert response.json()['detail']['candidate_id'] == original['candidate_id']
        assert response.json()['detail']['do_not_repeat'] is True
    assert env['db'].query(ConversationEvent).filter(ConversationEvent.kind == 'learning_candidate_created').count() == 1
