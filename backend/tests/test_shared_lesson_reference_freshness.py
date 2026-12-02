"""Public promotion -> fresh-session work-time retrieval across sibling agents."""
from copy import deepcopy
import pytest
from sqlalchemy.orm import sessionmaker
from core.models import AgentRegistry, DatasetEntry
from core.student_learning_service import get_agent_lessons, format_lessons_block
from tests.test_conversation_learning_routes import route_env, _create_candidate


def _promoted(env):
    row=_create_candidate(env,lesson='Use the confirmed rates workbook for current pricing.')['candidate']
    path='/api/conversation-learning/candidates/'+row['candidate_id']
    body={'thread_id':'thread-1','expected_revision':row['revision'],'reviewer':'ignored-client-label'}
    response=env['client'].post(path+'/confirm',json=body)
    assert response.status_code==200,response.text
    response=env['client'].post(path+'/promote',json=body)
    assert response.status_code==200,response.text
    env['db'].add(AgentRegistry(id='sibling-reader',name='Sibling reader',category='operations',
        module_path='core.generic_agent',class_name='GenericAgent',configuration={},
        capabilities=[],status='supervised',workspace_id='ws-1',tenant_id='t-1'))
    env['db'].commit()
    return response.json()['lesson_id']


@pytest.mark.parametrize('reader',['agent-1','sibling-reader'])
@pytest.mark.parametrize('state',['current','changed','inactive','deleted','review_required'])
def test_public_promoted_reference_is_current_for_every_reader(route_env,reader,state):
    env=route_env;lesson_id=_promoted(env);db=env['db']
    if state=='changed':db.get(DatasetEntry,'ds-1').content_hash='v2'
    elif state=='inactive':db.get(DatasetEntry,'ds-1').status='inactive'
    elif state=='deleted':db.delete(db.get(DatasetEntry,'ds-1'))
    elif state=='review_required':
        agent=db.get(AgentRegistry,'agent-1');configuration=deepcopy(agent.configuration)
        entry=next(e for e in configuration['learning']['log'] if e['id']==lesson_id)
        entry['details']['conversation_learning']['revalidation_required']=True
        agent.configuration=configuration
    db.commit()
    Session=sessionmaker(bind=db.get_bind(),expire_on_commit=False)
    with Session() as fresh:
        entries=get_agent_lessons(fresh,reader,query='current pricing rates workbook')
        recalled=any(e.get('id')==lesson_id for e in entries)
        block=format_lessons_block(entries)
    assert recalled is (state=='current'),(reader,state,block)
    assert ('confirmed rates workbook' in block) is (state=='current')


@pytest.mark.parametrize('reader',['agent-1','sibling-reader'])
def test_reference_read_failure_excludes_bound_guidance_but_preserves_unbound(route_env,monkeypatch,reader):
    from core.student_learning_service import journal_standing_lesson_entry
    env=route_env;lesson_id=_promoted(env);db=env['db']
    plain=journal_standing_lesson_entry(db,reader,'Keep the current pricing report concise.',source='teacher')
    assert plain is not None
    Session=sessionmaker(bind=db.get_bind(),expire_on_commit=False)
    with Session() as fresh:
        query=fresh.query
        def fail_source(*entities,**kwargs):
            if entities and getattr(entities[0],'class_',None) is DatasetEntry:
                raise RuntimeError('controlled source verification unavailable')
            return query(*entities,**kwargs)
        monkeypatch.setattr(fresh,'query',fail_source)
        entries=get_agent_lessons(fresh,reader,query='current pricing report rates workbook')
        assert any(e.get('id')==plain['id'] for e in entries)
        assert not any(e.get('id')==lesson_id for e in entries),format_lessons_block(entries)


def test_stale_sibling_cannot_hide_current_same_id_on_another_agent(route_env):
    env=route_env;lesson_id=_promoted(env);db=env['db']
    original=deepcopy(db.get(AgentRegistry,'agent-1').configuration)
    db.get(AgentRegistry,'sibling-reader').configuration={'learning':{'log':[{
        'id':lesson_id,'source':'teacher','topic':'current pricing','lesson':'Current independent pricing guidance.'}]}}
    db.get(DatasetEntry,'ds-1').content_hash='v2';db.commit()
    Session=sessionmaker(bind=db.get_bind(),expire_on_commit=False)
    with Session() as fresh:
        entries=get_agent_lessons(fresh,'sibling-reader',query='current pricing',limit=1)
        assert len(entries)==1 and entries[0]['lesson']=='Current independent pricing guidance.'
        assert entries[0].get('_source_agent_id') is None
        assert fresh.get(AgentRegistry,'agent-1').configuration==original


def test_current_guidance_stays_workspace_scoped_and_retrieval_does_not_rewrite_history(route_env):
    env=route_env;lesson_id=_promoted(env);db=env['db']
    before=deepcopy(db.get(AgentRegistry,'agent-1').configuration)
    Session=sessionmaker(bind=db.get_bind(),expire_on_commit=False)
    with Session() as fresh:
        assert any(e.get('id')==lesson_id for e in get_agent_lessons(fresh,'sibling-reader',query='current pricing'))
        assert not any(e.get('id')==lesson_id for e in get_agent_lessons(fresh,'agent-foreign',query='current pricing'))
        assert fresh.get(AgentRegistry,'agent-1').configuration==before
        assert not fresh.dirty and not fresh.new and not fresh.deleted
