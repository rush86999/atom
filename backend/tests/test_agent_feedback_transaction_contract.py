"""Real local adjudication, exact operation replay, and commit outcome twins."""
import sys
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from sqlalchemy import update, null
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as SASession
from core.models import User, AgentRegistry, AgentFeedback, AgentLearning, AuditLog
from core.agent_governance_service import AgentGovernanceService
import core.agent_decision_write_service as decisions
from tests.test_agent_feedback_authority_contract import feedback_world

_REAL_ADJUDICATE = AgentGovernanceService._adjudicate_feedback

@pytest.fixture
def world(feedback_world, monkeypatch):
    w = feedback_world
    w.effects = []
    monkeypatch.setattr(AgentGovernanceService, "_adjudicate_feedback", _REAL_ADJUDICATE)
    monkeypatch.setitem(sys.modules, "core.bpe.trust_bridge", SimpleNamespace(record_adjudication=lambda *a, **k: w.effects.append((a, k))))
    monkeypatch.setitem(sys.modules, "core.maturity_broadcast", SimpleNamespace(schedule_maturity_broadcast=lambda **k: None))
    with w.Session() as db:
        db.execute(update(User).where(User.id == "reviewer").values(role="admin"))
        db.execute(update(AgentRegistry).where(AgentRegistry.id == "own-agent").values(confidence_score=.30))
        db.commit()
    return w

def post(w, operation="one", correction="thumbs_up"):
    return w.client.post(f"/api/agents/own-agent/feedback?operation_id={operation}", json={"original_output":"Synthetic result", "user_correction":correction, "input_context":"Synthetic context"})

def state(w):
    with w.Session() as db:
        agent = db.get(AgentRegistry, "own-agent")
        learning = db.query(AgentLearning).all()
        return {"feedback": db.query(AgentFeedback).count(), "audits": db.query(AuditLog).count(), "confidence": agent.confidence_score, "learning": [(r.total_feedback,r.positive_feedback,r.negative_feedback) for r in learning]}

@pytest.mark.parametrize("trusted,correction,score,counters", [
    (True,"thumbs_up",.35,[(1,1,0)]),
    (True,"thumbs_down",.20,[(1,0,1)]),
    (False,"thumbs_up",.30,[]),
    (False,"thumbs_down",.28,[]),
])
def test_real_adjudication_preserves_polarity_and_learning(world,trusted,correction,score,counters):
    if not trusted:
        with world.Session() as db:
            db.execute(update(User).where(User.id == "reviewer").values(role="member")); db.commit()
    response = post(world, correction=correction)
    assert response.status_code == 200, response.text
    assert state(world) == {"feedback":1,"audits":1,"confidence":score,"learning":counters}
    assert len(world.effects) == (1 if trusted else 0)
    again=post(world,correction=correction)
    assert again.status_code == 200, again.text
    assert again.json()["data"]["verification"]["status"] == "already_applied"
    assert state(world) == {"feedback":1,"audits":1,"confidence":score,"learning":counters}
    assert len(world.effects) == (1 if trusted else 0)

def test_changed_material_conflicts_without_second_learning(world):
    assert post(world).status_code == 200
    response=post(world,correction="A different correction")
    assert response.status_code == 409, response.text
    assert state(world)=={"feedback":1,"audits":1,"confidence":.35,"learning":[(1,1,0)]}
    assert len(world.effects)==1

@pytest.mark.parametrize("change", [{"is_active":False},{"tenant_id":"moved"},{"workspace_id":"moved"}])
def test_authority_change_after_resolution_loses_claim(world,monkeypatch,change):
    original=decisions._claim_actor
    def peer(db, authority):
        with world.Session() as other:
            other.execute(update(User).where(User.id=="reviewer").values(**change)); other.commit()
        return original(db,authority)
    monkeypatch.setattr(decisions,"_claim_actor",peer)
    response=post(world)
    assert response.status_code==409,response.text
    assert "AUTHORITY_CHANGED" in response.text
    assert state(world)=={"feedback":0,"audits":0,"confidence":.30,"learning":[]}
    assert not world.effects

@pytest.mark.parametrize("change", [{"confidence_score":.42},{"category":"changed"},{"workspace_id":"moved"}])
def test_target_change_preserves_peer_and_refuses_feedback(world,monkeypatch,change):
    original=decisions._claim_actor
    def peer(db,authority):
        with world.Session() as other:
            other.execute(update(AgentRegistry).where(AgentRegistry.id=="own-agent").values(**change));other.commit()
        return original(db,authority)
    monkeypatch.setattr(decisions,"_claim_actor",peer)
    response=post(world)
    assert response.status_code==409,response.text
    assert "STALE_TARGET" in response.text
    assert state(world)["feedback"]==0
    assert state(world)["audits"]==0
    with world.Session() as db:
        for key,value in change.items():assert getattr(db.get(AgentRegistry,"own-agent"),key)==value
    assert not world.effects

@pytest.mark.parametrize("field", ["configuration","schedule_config","capabilities"])
@pytest.mark.parametrize("sql_null", [True,False])
def test_physical_nullable_material_is_not_a_false_stale_target(world,field,sql_null):
    with world.Session() as db:
        statement=update(AgentRegistry).where(AgentRegistry.id=="own-agent").values(**{field:null() if sql_null else None})
        if sql_null and field == "capabilities":
            # Capabilities is NOT NULL in the current schema. Preserve that
            # refusal, then qualify the unchanged valid row; JSON null is
            # independently exercised by the False-capabilities twin.
            with pytest.raises(IntegrityError): db.execute(statement)
            db.rollback()
        else:
            db.execute(statement);db.commit()
    response=post(world)
    assert response.status_code==200,response.text
    assert state(world)["feedback"]==1

def test_confirmed_commit_rollback_is_none(world,monkeypatch):
    original=SASession.commit
    def fail(db):
        if any(isinstance(row,AuditLog) for row in db.new):
            raise IntegrityError("synthetic",{},Exception("private failure material"))
        return original(db)
    monkeypatch.setattr(SASession,"commit",fail)
    response=post(world)
    assert response.status_code==409,response.text
    assert response.json()["detail"]["verification"]["effect"]=="none"
    assert "private failure material" not in response.text
    assert state(world)=={"feedback":0,"audits":0,"confidence":.30,"learning":[]}
    assert not world.effects

def test_lost_confirmation_keeps_original_and_never_replays_callbacks(world,monkeypatch):
    original=SASession.commit
    def fail(db):
        has_receipt=any(isinstance(row,AuditLog) for row in db.new)
        original(db)
        if has_receipt:raise RuntimeError("private confirmation text")
    with monkeypatch.context() as m:
        m.setattr(SASession,"commit",fail)
        response=post(world)
    assert response.status_code==503,response.text
    assert response.json()["detail"]["verification"]["effect"]=="unknown"
    assert "private confirmation text" not in response.text
    assert state(world)=={"feedback":1,"audits":1,"confidence":.35,"learning":[(1,1,0)]}
    assert not world.effects
    replay=post(world)
    assert replay.status_code==200,replay.text
    assert state(world)=={"feedback":1,"audits":1,"confidence":.35,"learning":[(1,1,0)]}
    assert not world.effects

def test_failed_audit_readback_is_committed_unverified(world,monkeypatch):
    monkeypatch.setattr(decisions,"_verify_audit",lambda *a,**k:{"status":"unavailable"})
    response=post(world)
    assert response.status_code==503,response.text
    assert response.json()["detail"]["verification"]["effect"]=="committed"
    assert state(world)["feedback"]==1
    assert not world.effects

def test_local_learning_failure_rolls_back_feedback_score_and_receipt(world,monkeypatch):
    from core.continuous_learning_service import ContinuousLearningService
    def fail(*a,**k):raise RuntimeError("private learning failure")
    monkeypatch.setattr(ContinuousLearningService,"_adjust_parameters",fail)
    response=post(world)
    assert response.status_code==409,response.text
    assert "private learning failure" not in response.text
    assert state(world)=={"feedback":0,"audits":0,"confidence":.30,"learning":[]}
    assert not world.effects

@pytest.mark.asyncio
@pytest.mark.parametrize("flushed", [False,True])
async def test_feedback_never_owns_unrelated_caller_work(world,flushed):
    with world.Session() as db:
        user=db.get(User,"reviewer");user.first_name="Caller chooses commit"
        if flushed:db.flush()
        with pytest.raises(HTTPException) as error:
            await AgentGovernanceService(db).submit_feedback("own-agent","reviewer","Synthetic result","thumbs_up")
        assert error.value.status_code==409
        assert db.get(User,"reviewer").first_name=="Caller chooses commit"
        db.commit()
    assert state(world)=={"feedback":0,"audits":0,"confidence":.30,"learning":[]}
    with world.Session() as db:assert db.get(User,"reviewer").first_name=="Caller chooses commit"

@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["orm_dml","text_session","text_connection"])
async def test_feedback_preserves_caller_sql_until_caller_commits(world,transport):
    from sqlalchemy import text
    with world.Session() as db:
        if transport=="orm_dml":
            db.execute(update(User).where(User.id=="reviewer").values(first_name="Caller SQL"))
        else:
            destination=db if transport=="text_session" else db.connection()
            destination.execute(text("UPDATE users SET first_name=:name WHERE id=:id"),{"name":"Caller SQL","id":"reviewer"})
        with pytest.raises(HTTPException) as error:
            await AgentGovernanceService(db).submit_feedback("own-agent","reviewer","Synthetic result","thumbs_up")
        assert error.value.status_code==409
        assert db.execute(text("SELECT first_name FROM users WHERE id=:id"),{"id":"reviewer"}).scalar_one()=="Caller SQL"
        db.commit()
    with world.Session() as db:assert db.get(User,"reviewer").first_name=="Caller SQL"
    assert state(world)=={"feedback":0,"audits":0,"confidence":.30,"learning":[]}

def test_changed_original_feedback_is_unverified_and_never_overwritten(world):
    assert post(world).status_code==200
    with world.Session() as db:
        db.execute(update(AgentFeedback).values(user_correction="Peer corrected material"));db.commit()
    response=post(world)
    assert response.status_code==503,response.text
    assert response.json()["detail"]["verification"]["effect"]=="committed"
    with world.Session() as db:assert db.query(AgentFeedback).one().user_correction=="Peer corrected material"
    assert state(world)["feedback"]==1 and state(world)["audits"]==1
    assert len(world.effects)==1

def test_lost_confirmation_and_failed_rollback_keep_safe_original_identity(world,monkeypatch):
    original=SASession.commit
    def fail(db):
        receipt=any(isinstance(row,AuditLog) for row in db.new)
        original(db)
        if receipt:
            def fail_rollback():raise RuntimeError("private rollback material")
            db.rollback=fail_rollback
            raise RuntimeError("private confirmation material")
    monkeypatch.setattr(SASession,"commit",fail)
    response=post(world)
    assert response.status_code==503,response.text
    detail=response.json()["detail"]
    assert detail["operation_id"]=="agent:feedback:one"
    assert detail["verification"]["effect"]=="unknown"
    assert "private" not in response.text
    assert state(world)=={"feedback":1,"audits":1,"confidence":.35,"learning":[(1,1,0)]}
    assert not world.effects

def test_replay_never_relabels_agent_receipt_as_another_resource(world):
    import json
    assert post(world).status_code==200
    with world.Session() as db:
        audit=db.query(AuditLog).one()
        metadata=json.loads(audit.metadata_json)
        metadata["resource"]="canvas_context:unrelated-context"
        audit.resource=metadata["resource"];audit.metadata_json=json.dumps(metadata)
        db.commit()
    response=post(world)
    assert response.status_code==503,response.text
    assert state(world)=={"feedback":1,"audits":1,"confidence":.35,"learning":[(1,1,0)]}
    assert len(world.effects)==1

def test_feedback_receipt_records_the_actual_atomic_demotion(world):
    import json
    with world.Session() as db:
        db.execute(update(AgentRegistry).where(AgentRegistry.id=="own-agent").values(status="supervised",confidence_score=.72));db.commit()
    response=post(world,correction="thumbs_down")
    assert response.status_code==200,response.text
    with world.Session() as db:
        agent=db.get(AgentRegistry,"own-agent")
        receipt=json.loads(db.query(AuditLog).one().metadata_json)
        assert agent.status=="intern" and agent.confidence_score==.62
        assert receipt["prior_status"]=="supervised"
        assert receipt["result_status"]==agent.status
    replay=post(world,correction="thumbs_down")
    assert replay.status_code==200,replay.text
    assert state(world)=={"feedback":1,"audits":1,"confidence":.62,"learning":[(1,0,1)]}


@pytest.mark.parametrize("tamper", ["request_digest", "extra", "description", "timestamp", "missing_seal"])
def test_feedback_receipt_authenticates_stored_intent_for_recovery(world, tamper):
    import json
    from datetime import timedelta
    assert post(world).status_code == 200
    with world.Session() as db:
        audit = db.query(AuditLog).one()
        metadata = json.loads(audit.metadata_json)
        expected = decisions._expected_from_metadata(metadata, operation_id=audit.id)
        assert decisions._verify_audit(db, expected)["status"] == "verified"
        if tamper == "request_digest":
            metadata["request_digest"] = "forged-intent"
        elif tamper == "extra":
            metadata["extra"]["new_feedback"] = False
        elif tamper == "description":
            audit.description = "Altered decision"
        elif tamper == "timestamp":
            audit.timestamp += timedelta(seconds=1)
        else:
            metadata.pop("receipt_seal")
        audit.metadata_json = json.dumps(metadata)
        db.commit()
        # Even reconstructing expectations from altered stored metadata cannot
        # authenticate that metadata as the original operation's intent.
        expected = decisions._expected_from_metadata(metadata, operation_id=audit.id)
        assert decisions._verify_audit(db, expected)["status"] == "refuted"
    assert state(world)["feedback"] == 1
