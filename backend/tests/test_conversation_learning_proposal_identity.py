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
