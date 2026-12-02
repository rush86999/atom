"""Adversarial dataset scope recheck; original source/journal untouched."""
from copy import deepcopy
import pytest
from sqlalchemy.orm import sessionmaker
from core.models import AgentRegistry,DatasetEntry
from core.student_learning_service import get_agent_lessons
from core.conversation_learning import collect_email_thread_evidence
from tests.test_shared_lesson_reference_freshness import _promoted
from tests.test_conversation_learning_routes import route_env

@pytest.mark.parametrize('reader',['agent-1','sibling-reader'])
@pytest.mark.parametrize('change',['current','workspace','tenant'])
def test_reviewed_dataset_scope_stays_current_without_panel_get(route_env,reader,change):
    env=route_env;lesson=_promoted(env);db=env['db']
    before=deepcopy(db.get(AgentRegistry,'agent-1').configuration)
    dataset=db.get(DatasetEntry,'ds-1');version=dataset.content_hash
    if change=='workspace':dataset.workspace_id='ws-2'
    if change=='tenant':dataset.tenant_id='t-2'
    db.commit()
    factory=sessionmaker(bind=db.get_bind(),expire_on_commit=False)
    with factory() as fresh:
        # The real read-only source collector is the existing scope policy.
        evidence=collect_email_thread_evidence(fresh,fresh.get(type(env['user']),env['user'].id),'thread-1')
        visible=any(x.resource_id=='ds-1' for x in evidence.resources)
        assert visible is (change=='current')
        assert fresh.get(DatasetEntry,'ds-1').content_hash==version
        entries=get_agent_lessons(fresh,reader,query='current pricing rates workbook')
        recalled=any(x.get('id')==lesson for x in entries)
        assert fresh.get(AgentRegistry,'agent-1').configuration==before
        assert not fresh.dirty and not fresh.new and not fresh.deleted
        assert recalled is (change=='current'), {'change':change,'reader':reader,'canonical_source_visible':visible,'lesson_recalled':recalled,'version_changed':False,'candidate_get_called':False}
