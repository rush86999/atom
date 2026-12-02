"""Regression control for the real pre-scope-copy promotion schema.

Prepared only: requires actual fixture execution before any acceptance.
"""
from copy import deepcopy
import pytest
from sqlalchemy.orm import sessionmaker
from core.models import AgentRegistry
from core.student_learning_service import get_agent_lessons
from tests.test_shared_lesson_reference_freshness import _promoted
from tests.test_conversation_learning_routes import route_env

@pytest.mark.parametrize("reader", ["agent-1", "sibling-reader"])
def test_original_promoted_journal_without_scope_copies_keeps_valid_guidance(route_env, reader):
    env=route_env; lesson=_promoted(env); db=env["db"]
    owner=db.get(AgentRegistry,"agent-1")
    config=deepcopy(owner.configuration)
    entry=next(x for x in config["learning"]["log"] if x["id"]==lesson)
    learning=entry["details"]["conversation_learning"]
    learning.pop("workspace_id",None);learning.pop("tenant_id",None)
    assert learning["candidate_id"] and learning["digest"] and learning["agent_id"]=="agent-1"
    owner.configuration=config;db.commit()
    before=deepcopy(owner.configuration)
    factory=sessionmaker(bind=db.get_bind(),expire_on_commit=False)
    with factory() as fresh:
        entries=get_agent_lessons(fresh,reader,query="current pricing rates workbook")
        assert any(x.get("id")==lesson for x in entries)
        assert fresh.get(AgentRegistry,"agent-1").configuration==before
        assert not fresh.dirty and not fresh.new and not fresh.deleted
