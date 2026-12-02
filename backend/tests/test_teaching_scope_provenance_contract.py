"""Real SQLite controls for scope/provenance and source-validator read ownership.

These call the source validator, not a whole get_agent_lessons transaction
contract; that wider reader has separate existing caller behavior.
"""
from copy import deepcopy
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from core.models import AgentRegistry, DatasetEntry, User, ConversationEvent
from core.student_learning_service import _reference_bound_stale_ids
from tests.test_shared_lesson_reference_freshness import _promoted
from tests.test_conversation_learning_routes import route_env


def _entry(env):
    lesson=_promoted(env)
    row=env["db"].get(AgentRegistry,"agent-1")
    entry=deepcopy(next(x for x in row.configuration["learning"]["log"] if x["id"]==lesson))
    return lesson,entry


@pytest.mark.parametrize("change",["current","digest","revision","agent","candidate","partial_scope","missing_events"])
def test_legacy_scope_requires_exact_saved_promotion(route_env,change):
    env=route_env;lesson,entry=_entry(env);db=env["db"]
    learning=entry["details"]["conversation_learning"]
    learning.pop("workspace_id",None);learning.pop("tenant_id",None)
    if change=="digest":learning["digest"]="different-review"
    if change=="revision":learning["revision"]+=1
    if change=="agent":learning["agent_id"]="agent-foreign"
    if change=="candidate":learning["candidate_id"]="missing-candidate"
    if change=="partial_scope":learning["workspace_id"]="ws-2"
    if change=="missing_events":
        db.query(ConversationEvent).filter(ConversationEvent.conversation_id=="thread-1").delete(synchronize_session=False)
        db.commit()
    before=deepcopy(db.get(AgentRegistry,"agent-1").configuration)
    stale=_reference_bound_stale_ids(db,[entry])
    assert (lesson in stale) is (change!="current")
    assert db.get(AgentRegistry,"agent-1").configuration==before
    assert not db.dirty and not db.new and not db.deleted


@pytest.mark.parametrize("frozen,row_value,expected_current",[
    ("default",None,True),("default","default",True),("default","",False),
    ("",None,True),("","",True),("","default",False),
    ("ws-1","ws-1",True),("ws-1",None,False),("ws-1","ws-2",False),
])
def test_exact_workspace_scope_preserves_existing_null_default_predicate(route_env,frozen,row_value,expected_current):
    env=route_env;lesson,entry=_entry(env);db=env["db"]
    entry["details"]["conversation_learning"]["workspace_id"]=frozen
    db.get(DatasetEntry,"ds-1").workspace_id=row_value;db.commit()
    assert (lesson not in _reference_bound_stale_ids(db,[entry])) is expected_current


@pytest.mark.parametrize("flushed",[False,True])
def test_source_validation_preserves_caller_edit_and_never_commits_it(route_env,flushed):
    env=route_env;lesson,entry=_entry(env);db=env["db"]
    user=db.get(User,"user-1");original=user.first_name
    user.first_name="Caller decides when to commit"
    if flushed:db.flush()
    assert _reference_bound_stale_ids(db,[entry])==set()
    assert user.first_name=="Caller decides when to commit"
    if not flushed:
        assert user in db.dirty
        actual=db.connection().execute(select(User.first_name).where(User.id=="user-1")).scalar_one()
        assert actual==original
    factory=sessionmaker(bind=db.get_bind(),expire_on_commit=False)
    with factory() as peer:
        assert peer.get(User,"user-1").first_name==original
    db.commit()
    with factory() as peer:
        assert peer.get(User,"user-1").first_name=="Caller decides when to commit"


def test_same_resource_id_cannot_certify_another_frozen_scope(route_env):
    env=route_env;lesson,entry=_entry(env)
    foreign=deepcopy(entry);foreign["id"]="other-scope-lesson"
    foreign["details"]["conversation_learning"]["workspace_id"]="ws-2"
    assert _reference_bound_stale_ids(env["db"],[entry,foreign])=={"other-scope-lesson"}
