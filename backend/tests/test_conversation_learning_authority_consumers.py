"""Conditional source writes and dependency decisions share current authority."""
import pytest
from sqlalchemy.orm import sessionmaker
from core.models import User, AgentRegistry, ConversationEvent, DatasetEntry, ChatMessage
from tests.test_conversation_learning_routes import route_env, _create_candidate
from tests.api.test_conversation_learning_native_chat import blank_learn_db, world, _owner_candidate


def _peer_hook(monkeypatch, factory, user_id, agent_id, function_name, change):
    from api import conversation_learning_routes as routes
    original = routes._learning_write
    calls=[]
    def change_before_write(authority,function,*args,**kwargs):
        if function.__name__ == function_name and not calls:
            calls.append(True)
            with factory() as peer:
                if change=='disabled':peer.get(User,user_id).is_active=False
                if change=='target':peer.get(AgentRegistry,agent_id).workspace_id='ws-moved'
                peer.commit()
        return original(authority,function,*args,**kwargs)
    monkeypatch.setattr(routes,'_learning_write',change_before_write)
    return calls


@pytest.mark.parametrize('change',['unchanged','disabled','target'])
def test_resolve_dependency_claims_current_principal(route_env,monkeypatch,change):
    env=route_env
    created=_create_candidate(env,context={'region':{'value':'north'}})
    row=created['candidate'];dep=created['review']['unresolved_questions'][0]
    factory=sessionmaker(bind=env['db'].get_bind(),expire_on_commit=False)
    with factory() as db:before=db.query(ConversationEvent).count()
    calls=_peer_hook(monkeypatch,factory,'user-1','agent-1','resolve_dependency',change)
    response=env['client'].post(f"/api/conversation-learning/candidates/{row['candidate_id']}/resolve",
        json={'thread_id':'thread-1','dependency_id':dep['dependency_id'],'column':'Region','expected_revision':row['revision']})
    assert calls
    assert response.status_code == (200 if change=='unchanged' else 403),response.text
    with factory() as db:assert db.query(ConversationEvent).count() == before+(1 if change=='unchanged' else 0)


@pytest.mark.parametrize('change',['unchanged','disabled','target'])
def test_resource_invalidation_is_authorized_and_atomic(route_env,monkeypatch,change):
    env=route_env
    row=_create_candidate(env)['candidate'];base=f"/api/conversation-learning/candidates/{row['candidate_id']}"
    body={'thread_id':'thread-1','reviewer':'ignored','expected_revision':row['revision']}
    assert env['client'].post(base+'/confirm',json=body).status_code==200
    promoted=env['client'].post(base+'/promote',json=body)
    assert promoted.status_code==200,promoted.text
    factory=sessionmaker(bind=env['db'].get_bind(),expire_on_commit=False)
    with factory() as db:
        db.get(DatasetEntry,'ds-1').content_hash='peer-source-version'
        db.commit();before=db.query(ConversationEvent).count();prior=db.get(AgentRegistry,'agent-1').configuration
    calls=_peer_hook(monkeypatch,factory,'user-1','agent-1','revalidate_candidate',change)
    response=env['client'].get(base,params={'thread_id':'thread-1'})
    assert calls
    assert response.status_code == (200 if change=='unchanged' else 403),response.text
    with factory() as db:
        assert db.query(ConversationEvent).count()==before+(1 if change=='unchanged' else 0)
        assert db.get(DatasetEntry,'ds-1').content_hash=='peer-source-version'
        config=db.get(AgentRegistry,'agent-1').configuration
        if change=='unchanged':
            assert response.json()['candidate']['status']=='invalidated'
            assert config['learning']['log'][0]['stale'] is True
        else:assert config==prior


@pytest.mark.parametrize('change',['unchanged','disabled','target'])
def test_native_source_invalidation_claims_current_principal(world,monkeypatch,change):
    row=_owner_candidate(world);token=world.token(world.user)
    with world.Session() as db:
        db.get(ChatMessage,world.user_msg).content+=' Changed current source.'
        db.commit();before=db.query(ConversationEvent).count()
    calls=_peer_hook(monkeypatch,world.Session,world.user,world.agent,'revalidate_source_candidate',change)
    with world.client() as client:
        response=world.call(client,'get',f"/api/conversation-learning/candidates/{row['candidate_id']}",token,
            params={'thread_id':world.chat,'source_kind':'native_chat'})
    assert calls
    assert response.status_code==(200 if change=='unchanged' else 403),response.text
    with world.Session() as db:assert db.query(ConversationEvent).count()==before+(1 if change=='unchanged' else 0)
