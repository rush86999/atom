"""A feedback mirror may never borrow another user's CanvasContext."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from core.models import User,CanvasContext,AgentFeedback
from tests.test_agent_feedback_public_surfaces import surfaces,feedback_world,body,path

@pytest.fixture
def mirrors(surfaces):
    w,client=surfaces
    with w.Session() as db:
        CanvasContext.__table__.create(db.get_bind(),checkfirst=True)
        db.add(User(id="peer-user",email="peer@example.invalid",first_name="Peer",last_name="User",role="member",status="active",is_active=True,tenant_id="account-foreign",workspace_id="workspace-foreign"))
        db.add(CanvasContext(id="peer-context",canvas_id="peer-canvas",tenant_id="account-foreign",canvas_type="document",user_id="peer-user",agent_id="foreign-agent",current_state={"value":"Peer state","chat_feedback":{"Synthetic question":{"thumb":"down","comment":"Peer correction"}}}))
        db.add(CanvasContext(id="own-context",canvas_id="own-canvas",tenant_id="account-own",canvas_type="document",user_id="reviewer",agent_id="own-agent",current_state={"value":"Own state"}))
        db.commit()
    return w,client

def test_foreign_canvas_context_cannot_be_used_for_feedback_mirror(mirrors):
    w,client=mirrors
    payload=body("reasoning","own-agent")
    payload["step_content"].update(source="canvas_chat",canvas_id="peer-canvas",input_summary="Synthetic question")
    response=client.post(path("reasoning"),json=payload)
    with w.Session() as db:
        current=db.get(CanvasContext,"peer-context").current_state
        count=db.query(AgentFeedback).count()
    assert response.status_code==404,f"{response.text}; feedback_rows={count}; peer_state={current}"
    assert count==0
    assert current=={"value":"Peer state","chat_feedback":{"Synthetic question":{"thumb":"down","comment":"Peer correction"}}}

def test_foreign_canvas_context_cannot_be_cleared(mirrors):
    from api.canvas_routes import router
    w,_=mirrors
    app=FastAPI();app.include_router(router)
    app.dependency_overrides.update(w.client.app.dependency_overrides)
    with TestClient(app,raise_server_exceptions=False) as client:
        response=client.post("/api/canvas/peer-canvas/chat-feedback/clear",json={"input_summary":"Synthetic question"})
    with w.Session() as db:current=db.get(CanvasContext,"peer-context").current_state
    assert response.status_code==404,f"{response.text}; peer_state={current}"
    assert current=={"value":"Peer state","chat_feedback":{"Synthetic question":{"thumb":"down","comment":"Peer correction"}}}
