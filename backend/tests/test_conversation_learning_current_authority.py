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
    def peer_change(db, user, value, **kwargs):
        result = original(db, user, value, **kwargs)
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

@pytest.mark.parametrize('flushed', [False, True])
def test_learning_guard_does_not_commit_unrelated_caller_edits(route_env, flushed):
    from core.conversation_learning import load_candidate, confirm_candidate
    env = route_env
    raw = _create_candidate(env)['candidate']
    candidate = load_candidate(env['db'], 'thread-1', raw['candidate_id'])
    factory = sessionmaker(bind=env['db'].get_bind(), expire_on_commit=False)
    env['user'].first_name = 'Caller-owned edit'
    if flushed: env['db'].flush()
    try:
        confirm_candidate(env['db'], candidate, reviewer=env['user'].email,
                          expected_revision=candidate.revision)
    except ValueError as exc:
        assert str(exc) == 'caller_transaction_pending'
    with factory() as fresh:
        assert fresh.get(User, env['user'].id).first_name == 'M'
    assert env['user'].first_name == 'Caller-owned edit'
    env['db'].commit()
    with factory() as fresh:
        assert fresh.get(User, env['user'].id).first_name == 'Caller-owned edit'


@pytest.mark.parametrize('style', ['orm', 'text', 'connection'])
def test_learning_guard_preserves_session_execute_caller_write(route_env, style):
    from sqlalchemy import update, select, text
    from core.conversation_learning import load_candidate, confirm_candidate
    env = route_env
    raw = _create_candidate(env)['candidate']
    candidate = load_candidate(env['db'], 'thread-1', raw['candidate_id'])
    if style == 'orm':
        env['db'].execute(update(User).where(User.id == 'user-1').values(first_name='SQL caller edit'))
    elif style == 'text':
        env['db'].execute(text('UPDATE users SET first_name=:value WHERE id=:id'),
                          {'value':'SQL caller edit','id':'user-1'})
    else:
        env['db'].connection().exec_driver_sql('UPDATE users SET first_name=? WHERE id=?',
                                               ('SQL caller edit','user-1'))
    try:
        confirm_candidate(env['db'], candidate, reviewer=env['user'].email,
                          expected_revision=candidate.revision)
    except ValueError as exc:
        assert str(exc) == 'caller_transaction_pending'
    assert env['db'].execute(select(User.first_name).where(User.id == 'user-1')).scalar_one() == 'SQL caller edit'
    with sessionmaker(bind=env['db'].get_bind())() as fresh:
        assert fresh.get(User, 'user-1').first_name == 'M'
    env['db'].commit()
    with sessionmaker(bind=env['db'].get_bind())() as fresh:
        assert fresh.get(User, 'user-1').first_name == 'SQL caller edit'
