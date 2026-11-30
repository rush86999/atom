"""Public current-state listing must not replay the oldest history window."""
import json
from core.models import ConversationEvent
from tests.test_conversation_learning_routes import route_env, _create_candidate

def test_public_candidate_list_keeps_latest_terminal_state_after_long_history(route_env):
    env = route_env
    candidate = _create_candidate(env)['candidate']
    for _ in range(500):
        env['db'].add(ConversationEvent(conversation_id='thread-1', workspace_id='ws-1',
            tenant_id='t-1', kind='learning_candidate_revised', payload_json=json.dumps({'candidate': candidate})))
    env['db'].commit()
    rejected = env['client'].post('/api/conversation-learning/candidates/'+candidate['candidate_id']+'/reject',
        json={'thread_id':'thread-1','reviewer':'ignored','expected_revision':candidate['revision'],
              'expected_status':candidate['status'],'reason':'Retain latest terminal decision'})
    assert rejected.status_code == 200, rejected.text
    response = env['client'].get('/api/conversation-learning/threads/thread-1/candidates')
    assert response.status_code == 200, response.text
    match = [row for row in response.json()['candidates'] if row['candidate']['candidate_id'] == candidate['candidate_id']]
    assert len(match) == 1
    assert match[0]['candidate']['status'] == 'rejected'
