"""A committed learning decision must not become a generic failed write."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from core.conversation_learning import load_candidate
from core.models import ConversationEvent
from tests.test_conversation_learning_routes import route_env, _create_candidate

@pytest.mark.parametrize('rollback_fails',[False,True])
def test_lost_learning_commit_confirmation_keeps_original_identity(route_env,monkeypatch,rollback_fails,caplog):
    env=route_env
    row=_create_candidate(env)['candidate']
    commit=env['db'].commit;rollback=env['db'].rollback
    committed=[]
    def lose_confirmation():
        commit();committed.append(True)
        raise ConnectionError('SYNTHETIC_PRIVATE_LEARNING_COMMIT_DETAIL')
    def cleanup():
        if committed and rollback_fails:
            raise ConnectionError('SYNTHETIC_PRIVATE_LEARNING_ROLLBACK_DETAIL')
        return rollback()
    monkeypatch.setattr(env['db'],'commit',lose_confirmation)
    monkeypatch.setattr(env['db'],'rollback',cleanup)
    client=TestClient(env['client'].app,raise_server_exceptions=False)
    response=client.post(f"/api/conversation-learning/candidates/{row['candidate_id']}/confirm",
        json={'thread_id':'thread-1','reviewer':'ignored','expected_revision':row['revision'],'expected_status':row['status']})
    assert committed
    factory=sessionmaker(bind=env['db'].get_bind())
    with factory() as fresh:
        current=load_candidate(fresh,'thread-1',row['candidate_id'])
        assert current.status=='confirmed'
        assert fresh.query(ConversationEvent).filter(ConversationEvent.kind=='learning_candidate_confirmed').count()==1
    assert response.status_code==503,response.text
    detail=response.json()['detail']
    assert detail['candidate_id']==row['candidate_id']
    assert detail['verification']['effect']=='unknown'
    assert detail['do_not_repeat'] is True
    assert 'SYNTHETIC_PRIVATE' not in response.text+caplog.text
