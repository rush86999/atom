"""Parallel public feedback entrypoints share current scope and local effects."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import update
from core.models import User, AgentRegistry, AgentFeedback, AuditLog
from tests.test_agent_feedback_authority_contract import feedback_world

@pytest.fixture
def surfaces(feedback_world):
    from api.agent_governance_routes import router as governance
    from api.reasoning_routes import router as reasoning
    app=FastAPI();app.include_router(governance);app.include_router(reasoning)
    app.dependency_overrides.update(feedback_world.client.app.dependency_overrides)
    with TestClient(app,raise_server_exceptions=False) as client:
        yield feedback_world,client

def body(kind,agent):
    if kind=="governance":
        return {"agent_id":agent,"original_output":"Synthetic output","user_correction":"thumbs_up","input_context":"Synthetic context"}
    return {"agent_id":agent,"run_id":"synthetic-run","step_index":1,"step_content":{"thought":"Synthetic output"},"feedback_type":"thumbs_up"}

def path(kind):return "/api/agent-governance/feedback" if kind=="governance" else "/api/reasoning/feedback"

@pytest.mark.parametrize("kind",["governance","reasoning"])
def test_parallel_surface_own_workspace_success(surfaces,kind):
    w,client=surfaces
    response=client.post(path(kind),json=body(kind,"own-agent"))
    assert response.status_code==200,response.text
    with w.Session() as db:
        row=db.query(AgentFeedback).one()
        assert row.agent_id=="own-agent" and row.tenant_id=="account-own"
        assert db.query(AuditLog).count()==1

@pytest.mark.parametrize("kind",["governance","reasoning"])
def test_parallel_surface_foreign_default_target_refused(surfaces,kind):
    w,client=surfaces
    response=client.post(path(kind),json=body(kind,"foreign-agent"))
    assert response.status_code==404,response.text
    with w.Session() as db:
        assert db.query(AgentFeedback).count()==0
        assert db.query(AuditLog).count()==0

@pytest.mark.parametrize("kind",["governance","reasoning"])
def test_parallel_surface_deactivated_current_actor_refused(surfaces,kind):
    w,client=surfaces
    with w.Session() as db:
        db.execute(update(User).where(User.id=="reviewer").values(is_active=False));db.commit()
    response=client.post(path(kind),json=body(kind,"own-agent"))
    assert response.status_code==403,response.text
    with w.Session() as db:
        assert db.query(AgentFeedback).count()==0
        assert db.query(AuditLog).count()==0

def test_reasoning_duplicate_does_not_bypass_current_authority(surfaces):
    w,client=surfaces
    response=client.post(path("reasoning"),json=body("reasoning","own-agent"))
    assert response.status_code==200,response.text
    with w.Session() as db:
        db.execute(update(User).where(User.id=="reviewer").values(tenant_id="moved"));db.commit()
    again=client.post(path("reasoning"),json=body("reasoning","own-agent"))
    assert again.status_code==404,again.text
    with w.Session() as db:
        assert db.query(AgentFeedback).count()==1
        assert db.query(AuditLog).count()==1

def test_ordinary_reasoning_feedback_cannot_stamp_foreign_execution_step(surfaces):
    from core.models import AgentExecution,AgentReasoningStep
    w,client=surfaces
    with w.Session() as db:
        AgentExecution.__table__.create(db.get_bind(),checkfirst=True)
        AgentReasoningStep.__table__.create(db.get_bind(),checkfirst=True)
        db.add(AgentExecution(id="foreign-execution",agent_id="foreign-agent",tenant_id="account-foreign",workspace_id="workspace-foreign",status="completed"))
        db.add(AgentReasoningStep(id="foreign-step",execution_id="foreign-execution",tenant_id="account-foreign",step_number=1,step_type="thought",thought="Peer's private thought",feedback_score=None))
        db.commit()
    payload=body("reasoning","own-agent")
    payload.update(execution_id="foreign-execution",step_number=1)
    response=client.post(path("reasoning"),json=payload)
    assert response.status_code==404,response.text
    with w.Session() as db:
        assert db.query(AgentFeedback).count()==0
        assert db.get(AgentReasoningStep,"foreign-step").feedback_score is None


def test_reasoning_feedback_refuses_intent_for_a_different_viewer(surfaces):
    world, client = surfaces
    response = client.post(path('reasoning'), json=body('reasoning', 'own-agent'),
        params={'operation_id': 'viewer-bound', 'expected_actor_id': 'previous-viewer'})
    assert response.status_code == 403, response.text
    with world.Session() as db:
        assert db.query(AgentFeedback).count() == 0
        assert db.query(AuditLog).count() == 0


def test_reasoning_feedback_accepts_current_viewer_binding(surfaces):
    world, client = surfaces
    response = client.post(path('reasoning'), json=body('reasoning', 'own-agent'),
        params={'operation_id': 'viewer-bound', 'expected_actor_id': 'reviewer'})
    assert response.status_code == 200, response.text
    with world.Session() as db:
        assert db.query(AgentFeedback).count() == 1
        assert db.query(AuditLog).count() == 1
