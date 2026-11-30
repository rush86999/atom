"""A lost proposal response must remain bound to the original intent."""
import pytest
from sqlalchemy.orm import sessionmaker
from core.models import ConversationEvent
from tests.test_conversation_learning_routes import route_env

def proposal(**changes):
    return {'operation_id': 'proposal-intent-one', 'thread_id': 'thread-1',
            'agent_id': 'agent-1', 'proposed_lesson': 'Retain the reviewed workbook source.',
            'authority_message_id': 'm1', 'authority_excerpt': 'Use the attached workbook', **changes}

@pytest.mark.parametrize('changed', [False, True])
def test_original_proposal_intent_is_not_a_second_creation(route_env, changed):
    env = route_env
    first = env['client'].post('/api/conversation-learning/candidates', json=proposal())
    assert first.status_code == 200, first.text
    # Model an unavailable first response: retain the original opaque intent,
    # while the first server commit is real and independently read back.
    body = proposal(proposed_lesson='Different intent') if changed else proposal()
    second = env['client'].post('/api/conversation-learning/candidates', json=body)
    factory = sessionmaker(bind=env['db'].get_bind())
    with factory() as fresh:
        assert fresh.query(ConversationEvent).filter(ConversationEvent.kind == 'learning_candidate_created').count() == 1
    if changed:
        assert second.status_code == 409, second.text
    else:
        assert second.status_code == 200, second.text
        assert second.json()['candidate']['candidate_id'] == first.json()['candidate']['candidate_id']


def lookup(env, **changes):
    return env['client'].get('/api/conversation-learning/proposal-intents/proposal-intent-one', params={
        'thread_id': 'thread-1', 'agent_id': 'agent-1', 'source_kind': 'email', **changes})

def test_lookup_is_read_only_and_ignores_newer_unrelated_proposal(route_env):
    env = route_env
    first = env['client'].post('/api/conversation-learning/candidates', json=proposal()).json()
    other = env['client'].post('/api/conversation-learning/candidates', json=proposal(operation_id='other-intent')).json()
    assert other['candidate']['candidate_id'] != first['candidate']['candidate_id']
    before = env['db'].query(ConversationEvent).count()
    read = lookup(env)
    assert read.status_code == 200, read.text
    assert read.json()['candidate']['candidate_id'] == first['candidate']['candidate_id']
    assert env['db'].query(ConversationEvent).count() == before

@pytest.mark.parametrize('change', [{'thread_id': 'foreign'}, {'source_kind': 'native_chat'}, {'agent_id': 'agent-foreign'}])
def test_intent_lookup_refuses_foreign_context(route_env, change):
    env = route_env
    env['client'].post('/api/conversation-learning/candidates', json=proposal())
    assert lookup(env, **change).status_code == 404

def test_proposal_replay_does_not_revive_rejected_candidate(route_env):
    env = route_env
    original = env['client'].post('/api/conversation-learning/candidates', json=proposal()).json()['candidate']
    rejected = env['client'].post('/api/conversation-learning/candidates/'+original['candidate_id']+'/reject',
        json={'thread_id': 'thread-1', 'reviewer': 'ignored', 'reason': 'Keep rejected',
              'expected_revision': original['revision'], 'expected_status': original['status']})
    assert rejected.status_code == 200, rejected.text
    replay = env['client'].post('/api/conversation-learning/candidates', json=proposal())
    assert replay.status_code == 200, replay.text
    assert replay.json()['candidate']['status'] == 'rejected'
    assert replay.json()['candidate']['candidate_id'] == original['candidate_id']
    assert lookup(env).json()['candidate']['status'] == 'rejected'
    assert env['db'].query(ConversationEvent).filter(ConversationEvent.kind == 'learning_candidate_created').count() == 1


def test_lookup_does_not_resurrect_state_after_ledger_scan_limit(route_env):
    import json
    env = route_env
    original = env['client'].post('/api/conversation-learning/candidates', json=proposal()).json()['candidate']
    for _ in range(500):
        env['db'].add(ConversationEvent(conversation_id='thread-1', workspace_id='ws-1',
            tenant_id='t-1', kind='learning_candidate_revised',
            payload_json=json.dumps({'candidate': original})))
    env['db'].commit()
    rejected = env['client'].post('/api/conversation-learning/candidates/'+original['candidate_id']+'/reject',
        json={'thread_id': 'thread-1', 'reviewer': 'ignored', 'reason': 'Latest decision',
              'expected_revision': original['revision'], 'expected_status': original['status']})
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()['candidate']['status'] == 'rejected'
    read = lookup(env)
    assert read.status_code == 200, read.text
    assert read.json()['candidate']['status'] == 'rejected'
