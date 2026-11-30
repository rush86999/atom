"""A trace stamp is part of the same owned, verified feedback transaction."""
import json,sys
from types import SimpleNamespace
import pytest
from sqlalchemy import update,null
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as SASession
import core.agent_decision_write_service as decisions
from core.models import User,AgentRegistry,AgentFeedback,AgentLearning,AgentExecution,AgentReasoningStep,AuditLog
from core.agent_governance_service import AgentGovernanceService
from tests.test_agent_feedback_trace_contract import traced,payload,_REAL_ADJUDICATE
from tests.test_agent_feedback_public_surfaces import surfaces,feedback_world,path


def trace_state(w):
    with w.Session() as db:
        step=db.get(AgentReasoningStep,"own-step")
        learning=db.query(AgentLearning).all()
        return {"feedback":db.query(AgentFeedback).count(),
                "receipts":db.query(AuditLog).filter(AuditLog.action=="agent_feedback_submitted").count(),
                "score":db.get(AgentRegistry,"own-agent").confidence_score,
                "learning":[(r.total_feedback,r.positive_feedback,r.negative_feedback) for r in learning],
                "step":(step.feedback_score,step.feedback_text) if step else None}

def real_learning(w,monkeypatch):
    w.effects=[]
    monkeypatch.setattr(AgentGovernanceService,"_adjudicate_feedback",_REAL_ADJUDICATE)
    monkeypatch.setitem(sys.modules,"core.bpe.trust_bridge",SimpleNamespace(record_adjudication=lambda *a,**k:w.effects.append((a,k))))
    monkeypatch.setitem(sys.modules,"core.maturity_broadcast",SimpleNamespace(schedule_maturity_broadcast=lambda **k:None))
    with w.Session() as db:
        db.execute(update(User).where(User.id=="reviewer").values(role="admin"))
        db.execute(update(AgentRegistry).where(AgentRegistry.id=="own-agent").values(confidence_score=.30));db.commit()

@pytest.mark.parametrize("table,changes",[
    (AgentExecution,{"workspace_id":"peer-workspace"}),
    (AgentExecution,{"tenant_id":"peer-account"}),
    (AgentExecution,{"agent_id":"foreign-agent"}),
    (AgentExecution,{"status":"failed"}),
    (AgentReasoningStep,{"thought":"Peer source text"}),
    (AgentReasoningStep,{"action":{"tool":"peer-tool"}}),
    (AgentReasoningStep,{"feedback_text":"Peer correction"}),
    (AgentReasoningStep,{"feedback_score":0}),
    (AuditLog,{"action":"peer:edited"}),
    (AuditLog,{"metadata_json":json.dumps({"agent_execution_id":"another-execution"})}),
])
def test_peer_trace_execution_or_witness_change_preserves_peer(traced,monkeypatch,table,changes):
    w,client=traced
    original=decisions._claim_actor
    ids={AgentExecution:"own-execution",AgentReasoningStep:"own-step",AuditLog:"owned-subject"}
    def peer(db,authority):
        with w.Session() as other:
            other.execute(update(table).where(table.id==ids[table]).values(**changes));other.commit()
        return original(db,authority)
    monkeypatch.setattr(decisions,"_claim_actor",peer)
    response=client.post(path("reasoning"),json=payload())
    assert response.status_code==409,response.text
    assert "STALE_TRACE" in response.text
    with w.Session() as db:
        assert db.query(AgentFeedback).count()==0
        assert db.query(AuditLog).filter(AuditLog.action=="agent_feedback_submitted").count()==0
        for key,value in changes.items():assert getattr(db.get(table,ids[table]),key)==value

@pytest.mark.parametrize("sql_null",[False,True])
def test_trace_physical_nullable_action_is_not_false_stale(traced,sql_null):
    w,client=traced
    with w.Session() as db:
        db.execute(update(AgentReasoningStep).where(AgentReasoningStep.id=="own-step").values(action=null() if sql_null else None));db.commit()
    response=client.post(path("reasoning"),json=payload())
    assert response.status_code==200,response.text
    with w.Session() as db:
        feedback=db.query(AgentFeedback).one()
        assert feedback.agent_execution_id=="own-execution"
        step=db.get(AgentReasoningStep,"own-step")
        assert (step.feedback_score,step.feedback_text)==(1,None)

@pytest.mark.parametrize("ambiguous",[False,True])
def test_missing_or_ambiguous_durable_step_is_not_a_success(traced,ambiguous):
    w,client=traced
    with w.Session() as db:
        if ambiguous:
            db.add(AgentReasoningStep(id="ambiguous-step",execution_id="own-execution",tenant_id="account-own",step_number=1,step_type="thought"))
        else:db.delete(db.get(AgentReasoningStep,"own-step"))
        db.commit()
    response=client.post(path("reasoning"),json=payload())
    assert response.status_code==(409 if ambiguous else 404),response.text
    with w.Session() as db:
        assert db.query(AgentFeedback).count()==0
        assert db.query(AuditLog).filter(AuditLog.action=="agent_feedback_submitted").count()==0


def test_trace_feedback_learning_and_receipt_roll_back_together(traced,monkeypatch):
    w,client=traced;real_learning(w,monkeypatch)
    original=SASession.commit
    def fail(db):
        if any(isinstance(r,AuditLog) and r.action=="agent_feedback_submitted" for r in db.new):
            raise IntegrityError("synthetic",{},Exception("private failure"))
        return original(db)
    monkeypatch.setattr(SASession,"commit",fail)
    response=client.post(path("reasoning"),json=payload())
    assert response.status_code==409,response.text
    assert response.json()["detail"]["verification"]["effect"]=="none"
    assert trace_state(w)=={"feedback":0,"receipts":0,"score":.30,"learning":[],"step":(-1,"Old negative comment")}
    assert not w.effects


def test_trace_and_learning_survive_lost_confirmation_without_repeat(traced,monkeypatch):
    w,client=traced;real_learning(w,monkeypatch)
    original=SASession.commit
    def lost(db):
        receipt=any(isinstance(r,AuditLog) and r.action=="agent_feedback_submitted" for r in db.new)
        original(db)
        if receipt:raise RuntimeError("private lost confirmation")
    with monkeypatch.context() as m:
        m.setattr(SASession,"commit",lost)
        response=client.post(path("reasoning"),json=payload())
    assert response.status_code==503,response.text
    assert response.json()["detail"]["verification"]["effect"]=="unknown"
    assert "private lost" not in response.text
    expected={"feedback":1,"receipts":1,"score":.35,"learning":[(1,1,0)],"step":(1,None)}
    assert trace_state(w)==expected
    assert not w.effects
    original_operation=response.json()["detail"]["operation_id"]
    replay=client.post(path("reasoning"),params={"operation_id":original_operation},json=payload())
    assert replay.status_code==200,replay.text
    assert replay.json()["data"]["verification"]["status"]=="already_applied"
    assert replay.json()["data"]["duplicate"] is True
    assert trace_state(w)==expected
    assert not w.effects


def test_peer_stamp_after_commit_is_unverified_not_overwritten(traced,monkeypatch):
    w,client=traced;real_learning(w,monkeypatch)
    original=decisions._verify_audit
    def changed(db,expected):
        with w.Session() as peer:
            peer.execute(update(AgentReasoningStep).where(AgentReasoningStep.id=="own-step").values(feedback_text="New peer text"));peer.commit()
        return original(db,expected)
    monkeypatch.setattr(decisions,"_verify_audit",changed)
    response=client.post(path("reasoning"),json=payload())
    assert response.status_code==503,response.text
    assert response.json()["detail"]["verification"]["effect"]=="committed"
    assert trace_state(w)=={"feedback":1,"receipts":1,"score":.35,"learning":[(1,1,0)],"step":(1,"New peer text")}
    assert not w.effects
