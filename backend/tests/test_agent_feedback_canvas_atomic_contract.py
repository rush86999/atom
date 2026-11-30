"""Owner Canvas mirrors share the feedback transaction and durable clear intents."""
import json
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import update,null
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as SASession
from core.models import CanvasContext,AgentFeedback,AuditLog,User
import core.agent_decision_write_service as decisions
from tests.test_agent_feedback_canvas_mirror_contract import mirrors
from tests.test_agent_feedback_public_surfaces import surfaces,feedback_world,body,path

@pytest.fixture
def canvas(mirrors):
    from api.canvas_routes import router
    w,reasoning=mirrors
    app=FastAPI();app.include_router(router)
    app.dependency_overrides.update(w.client.app.dependency_overrides)
    with TestClient(app,raise_server_exceptions=False) as clear:
        yield w,reasoning,clear

def submit(canvas,operation="submit-one"):
    _,client,_=canvas
    p=body("reasoning","own-agent")
    p["step_content"].update(source="canvas_chat",canvas_id="own-canvas",input_summary="Synthetic question")
    return client.post(path("reasoning"),params={"operation_id":operation},json=p)

def clear(canvas,operation="clear-one",key="Synthetic question"):
    return canvas[2].post("/api/canvas/own-canvas/chat-feedback/clear",params={"operation_id":operation},json={"input_summary":key})

def snapshot(canvas):
    with canvas[0].Session() as db:
        return (db.get(CanvasContext,"own-context").current_state,
                db.query(AgentFeedback).count(),
                db.query(AuditLog).filter(AuditLog.action=="agent_feedback_submitted").count(),
                db.query(AuditLog).filter(AuditLog.action=="canvas_chat_feedback_cleared").count())

def test_owner_set_clear_reselect_reuses_feedback_but_not_old_intent(canvas):
    first=submit(canvas);assert first.status_code==200,first.text
    feedback_id=first.json()["data"]["feedback_id"]
    assert snapshot(canvas)[0]=={"value":"Own state","chat_feedback":{"Synthetic question":{"feedback_type":"thumbs_up","comment":None,"feedback_id":feedback_id}}}
    replay=submit(canvas);assert replay.status_code==200,replay.text
    assert snapshot(canvas)[1:]==(1,1,0)
    cleared=clear(canvas);assert cleared.status_code==200,cleared.text
    assert cleared.json()["cleared"] is True
    assert snapshot(canvas)[0]=={"value":"Own state","chat_feedback":{"Synthetic question":None}}
    again=clear(canvas);assert again.status_code==200,again.text
    assert again.json()["verification"]["status"]=="already_applied"
    assert snapshot(canvas)[1:]==(1,1,1)
    selected=submit(canvas,"new-gesture");assert selected.status_code==200,selected.text
    assert selected.json()["data"]["duplicate"] is True
    assert selected.json()["data"]["feedback_id"]==feedback_id
    assert snapshot(canvas)[1:]==(1,2,1)
    refused=clear(canvas);assert refused.status_code==503,refused.text
    assert snapshot(canvas)[0]["chat_feedback"]["Synthetic question"]["feedback_id"]==feedback_id
    assert snapshot(canvas)[1:]==(1,2,1)

def test_confirmed_no_change_clear_cannot_reactivate_after_new_feedback(canvas):
    empty=clear(canvas);assert empty.status_code==200,empty.text
    assert empty.json()["cleared"] is False
    assert empty.json()["verification"]["effect"]=="none"
    assert snapshot(canvas)==({"value":"Own state"},0,0,1)
    assert submit(canvas).status_code==200
    old=clear(canvas);assert old.status_code==503,old.text
    assert snapshot(canvas)[0]["chat_feedback"]["Synthetic question"] is not None
    assert snapshot(canvas)[1:]==(1,1,1)

def test_clear_operation_does_not_bind_a_different_message(canvas):
    assert clear(canvas).status_code==200
    other=clear(canvas,key="Different message")
    assert other.status_code==409,other.text
    assert snapshot(canvas)==({"value":"Own state"},0,0,1)

@pytest.mark.parametrize("operation",["submit","clear"])
@pytest.mark.parametrize("change",[{"user_id":"peer-user"},{"tenant_id":"account-foreign"},{"current_state":{"peer":"New state"}}])
def test_peer_context_edit_is_preserved_with_no_new_effect(canvas,monkeypatch,operation,change):
    w=canvas[0];original=decisions._claim_actor
    def peer(db,actor):
        with w.Session() as other:
            other.execute(update(CanvasContext).where(CanvasContext.id=="own-context").values(**change));other.commit()
        return original(db,actor)
    monkeypatch.setattr(decisions,"_claim_actor",peer)
    response=submit(canvas) if operation=="submit" else clear(canvas)
    assert response.status_code==409,response.text
    assert "STALE_CONTEXT" in response.text
    with w.Session() as db:
        for key,value in change.items():assert getattr(db.get(CanvasContext,"own-context"),key)==value
        assert db.query(AgentFeedback).count()==0
        assert db.query(AuditLog).count()==0

@pytest.mark.parametrize("operation",["submit","clear"])
def test_context_receipt_failure_rolls_back_map_and_feedback(canvas,monkeypatch,operation):
    original=SASession.commit
    def fail(db):
        if any(isinstance(r,AuditLog) for r in db.new):raise IntegrityError("synthetic",{},Exception("private storage failure"))
        return original(db)
    monkeypatch.setattr(SASession,"commit",fail)
    response=submit(canvas) if operation=="submit" else clear(canvas)
    assert response.status_code==409,response.text
    assert "private storage" not in response.text
    assert snapshot(canvas)==({"value":"Own state"},0,0,0)

def test_lost_clear_confirmation_keeps_one_receipt_and_original_identity(canvas,monkeypatch):
    assert submit(canvas).status_code==200
    original=SASession.commit
    def lost(db):
        clearing=any(isinstance(r,AuditLog) and r.action=="canvas_chat_feedback_cleared" for r in db.new)
        original(db)
        if clearing:raise RuntimeError("private clear confirmation")
    with monkeypatch.context() as m:
        m.setattr(SASession,"commit",lost)
        response=clear(canvas)
    assert response.status_code==503,response.text
    assert response.json()["detail"]["operation_id"]=="agent:canvas-feedback:clear-one"
    assert response.json()["detail"]["verification"]["effect"]=="unknown"
    assert "private clear" not in response.text
    assert snapshot(canvas)[1:]==(1,1,1)
    replay=clear(canvas);assert replay.status_code==200,replay.text
    assert replay.json()["verification"]["status"]=="already_applied"
    assert snapshot(canvas)[0]["chat_feedback"]["Synthetic question"] is None
    assert snapshot(canvas)[1:]==(1,1,1)

@pytest.mark.parametrize("operation",["submit","clear"])
def test_postcommit_peer_context_edit_is_unverified_not_overwritten(canvas,monkeypatch,operation):
    w=canvas[0];original=decisions._verify_audit
    def peer(db,expected):
        with w.Session() as other:
            other.execute(update(CanvasContext).where(CanvasContext.id=="own-context").values(current_state={"peer":"Later state"}));other.commit()
        return original(db,expected)
    monkeypatch.setattr(decisions,"_verify_audit",peer)
    response=submit(canvas) if operation=="submit" else clear(canvas)
    assert response.status_code==503,response.text
    assert response.json()["detail"]["verification"]["effect"]=="committed"
    assert snapshot(canvas)[0]=={"peer":"Later state"}

@pytest.mark.parametrize("sql_null",[False,True])
def test_nullable_context_no_change_has_exact_original_receipt(canvas,sql_null):
    with canvas[0].Session() as db:
        db.execute(update(CanvasContext).where(CanvasContext.id=="own-context").values(current_state=null() if sql_null else None));db.commit()
    response=clear(canvas);assert response.status_code==200,response.text
    assert response.json()["cleared"] is False
    assert response.json()["verification"]["effect"]=="none"
    replay=clear(canvas);assert replay.status_code==200,replay.text
    assert replay.json()["verification"]["status"]=="already_applied"
    assert snapshot(canvas)==(None,0,0,1)

def test_changed_receipt_effect_flag_cannot_forge_no_change(canvas):
    assert submit(canvas).status_code==200
    assert clear(canvas).status_code==200
    with canvas[0].Session() as db:
        row=db.query(AuditLog).filter(AuditLog.action=="canvas_chat_feedback_cleared").one()
        metadata=json.loads(row.metadata_json)
        metadata["extra"]["changed"]=False
        metadata["result_status"]="no_change"
        row.metadata_json=json.dumps(metadata);db.commit()
    response=clear(canvas);assert response.status_code==503,response.text
    assert snapshot(canvas)[1:]==(1,1,1)


def test_original_clear_operation_has_read_only_recovery(canvas):
    assert submit(canvas).status_code == 200
    response = clear(canvas)
    assert response.status_code == 200, response.text
    before = snapshot(canvas)
    from sqlalchemy import event
    writes = []
    with canvas[0].Session() as db:
        engine = db.get_bind()
    def observe(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().split(None, 1)[0].upper() in {"UPDATE", "INSERT", "DELETE", "REPLACE"}:
            writes.append(statement.split(None, 1)[0])
    event.listen(engine, "before_cursor_execute", observe)
    try:
        recovered = canvas[2].get("/api/canvas/own-canvas/chat-feedback/operations/clear-one")
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["verification"]["status"] == "already_applied"
    assert recovered.json()["cleared"] is True
    assert snapshot(canvas) == before
    assert writes == []


def recover_clear(canvas, operation="clear-one", target="own-canvas"):
    return canvas[2].get(f"/api/canvas/{target}/chat-feedback/operations/{operation}")


def test_missing_clear_receipt_remains_unknown(canvas):
    before = snapshot(canvas)
    response = recover_clear(canvas)
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["verification"]["effect"] == "unknown"
    assert response.json()["detail"]["verification"]["replay"] == "do_not_repeat"
    assert snapshot(canvas) == before


@pytest.mark.parametrize("target", ["foreign-canvas", "missing-canvas"])
def test_foreign_clear_operation_not_disclosed(canvas, target):
    assert recover_clear(canvas, target=target).status_code == 404


def test_no_change_clear_recovery_reports_no_effect(canvas):
    assert clear(canvas).status_code == 200
    response = recover_clear(canvas)
    assert response.status_code == 200, response.text
    assert response.json()["cleared"] is False
    assert response.json()["verification"]["effect"] == "none"
    assert snapshot(canvas)[1:] == (0, 0, 1)


def test_later_choice_cannot_be_cleared_by_recovery(canvas):
    assert clear(canvas).status_code == 200
    assert submit(canvas).status_code == 200
    before = snapshot(canvas)
    response = recover_clear(canvas)
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["verification"]["effect"] == "committed"
    assert snapshot(canvas) == before


@pytest.mark.parametrize("tamper", ["request", "effect", "delete_context", "other_actor"])
def test_clear_recovery_requires_exact_owned_sealed_result(canvas, tamper):
    assert clear(canvas).status_code == 200
    with canvas[0].Session() as db:
        row = db.query(AuditLog).filter_by(action="canvas_chat_feedback_cleared").one()
        if tamper == "other_actor": row.user_id = "someone-else"
        elif tamper == "delete_context": db.delete(db.get(CanvasContext, "own-context"))
        else:
            meta = json.loads(row.metadata_json)
            if tamper == "request": meta["request_digest"] = "forged"
            else: meta["extra"]["changed"] = True
            row.metadata_json = json.dumps(meta)
        db.commit()
    response = recover_clear(canvas)
    assert response.status_code == (404 if tamper == "other_actor" else 503), response.text


def test_lost_clear_confirmation_recovers_without_second_write(canvas, monkeypatch):
    assert submit(canvas).status_code == 200
    original = SASession.commit
    def lose(db):
        pending = any(isinstance(row, AuditLog) and row.action == "canvas_chat_feedback_cleared" for row in db.new)
        original(db)
        if pending: raise RuntimeError("Synthetic private lost clear")
    with monkeypatch.context() as scope:
        scope.setattr(SASession, "commit", lose)
        response = clear(canvas)
    assert response.status_code == 503, response.text
    operation = response.json()["detail"]["operation_id"]
    before = snapshot(canvas)
    recovered = recover_clear(canvas, operation=operation)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["cleared"] is True
    assert snapshot(canvas) == before


@pytest.mark.parametrize("change,expected_status", [
    ({"is_active": False}, 403), ({"tenant_id": "moved-account"}, 404),
    ({"workspace_id": "moved-workspace"}, 503),
])
def test_clear_recovery_requires_current_authority(canvas, change, expected_status):
    assert clear(canvas).status_code == 200
    with canvas[0].Session() as db:
        db.execute(update(User).where(User.id == "reviewer").values(**change))
        db.commit()
    response = recover_clear(canvas)
    assert response.status_code == expected_status, response.text


def test_clear_recovery_does_not_certify_deactivation_during_readback(canvas, monkeypatch):
    assert clear(canvas).status_code == 200
    import services.canvas_context_service as contexts
    original = contexts.chat_feedback_context_material
    def changed(db, **kwargs):
        with canvas[0].Session() as peer:
            peer.execute(update(User).where(User.id == "reviewer").values(is_active=False))
            peer.commit()
        return original(db, **kwargs)
    monkeypatch.setattr(contexts, "chat_feedback_context_material", changed)
    response = recover_clear(canvas)
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["verification"]["effect"] == "committed"


def test_clear_recovery_preserves_caller_pending_work(canvas):
    assert clear(canvas).status_code == 200
    from services.canvas_context_service import recover_chat_feedback_decision
    with canvas[0].Session() as db:
        actor = db.get(User, "reviewer")
        actor.first_name = "Pending caller edit"
        result = recover_chat_feedback_decision(db, user_id=actor.id,
            canvas_id="own-canvas", operation_id="clear-one")
        assert result["status"] == "already_applied"
        assert actor in db.dirty
        with canvas[0].Session() as peer:
            assert peer.get(User, "reviewer").first_name != "Pending caller edit"
        db.commit()


def test_clear_refuses_intent_for_a_different_viewer(canvas):
    before = snapshot(canvas)
    response = canvas[2].post('/api/canvas/own-canvas/chat-feedback/clear',
        params={'operation_id': 'viewer-bound', 'expected_actor_id': 'previous-viewer'},
        json={'input_summary': 'Synthetic question'})
    assert response.status_code == 403, response.text
    assert snapshot(canvas) == before


def test_clear_accepts_current_viewer_binding(canvas):
    response = canvas[2].post('/api/canvas/own-canvas/chat-feedback/clear',
        params={'operation_id': 'viewer-bound', 'expected_actor_id': 'reviewer'},
        json={'input_summary': 'Synthetic question'})
    assert response.status_code == 200, response.text
    assert snapshot(canvas)[1:] == (0, 0, 1)
