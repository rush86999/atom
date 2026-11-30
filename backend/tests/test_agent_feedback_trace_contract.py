"""Trace-linked feedback must preserve exact source and outcome boundaries."""
import json
from contextlib import contextmanager
import pytest
from core.models import AgentExecution,AgentReasoningStep,AgentFeedback,AuditLog
from core.agent_governance_service import AgentGovernanceService
_REAL_ADJUDICATE = AgentGovernanceService._adjudicate_feedback
from tests.test_agent_feedback_public_surfaces import surfaces,body,path,feedback_world

@pytest.fixture
def traced(surfaces,monkeypatch):
    import core.database as database
    w,client=surfaces
    @contextmanager
    def scratch_audit_session():
        with w.Session() as db:yield db
    monkeypatch.setattr(database,"get_db_session",scratch_audit_session)
    with w.Session() as db:
        for table in [AgentExecution.__table__,AgentReasoningStep.__table__]:table.create(db.get_bind(),checkfirst=True)
        db.add(AgentExecution(id="own-execution",agent_id="own-agent",tenant_id="account-own",workspace_id="workspace-own",status="completed"))
        db.add(AgentReasoningStep(id="own-step",execution_id="own-execution",tenant_id="account-own",step_number=1,step_type="thought",thought="Synthetic thought",feedback_score=-1,feedback_text="Old negative comment"))
        db.add(AuditLog(id="owned-subject",event_type="agent_action",action="tool:read",security_level="low",threat_level="none",user_id="reviewer",tenant_id="account-own",workspace_id="workspace-own",resource="own-agent",description="Synthetic event",metadata_json=json.dumps({"agent_id":"own-agent","agent_execution_id":"own-execution"}),success=True))
        db.commit()
    return w,client

def payload():
    p=body("reasoning","own-agent")
    p.update(run_id="own-execution",execution_id="own-execution",step_number=1)
    return p

def test_correction_reason_is_part_of_the_same_dedup_material(traced):
    w,client=traced
    p=payload();p.update(correction_requested=True,subject_audit_id="owned-subject",correction_reason="Recheck the arithmetic",feedback_type="thumbs_down",comment=None)
    first=client.post(path("reasoning"),json=p)
    assert first.status_code==200,first.text
    again=client.post(path("reasoning"),json=p)
    assert again.status_code==200,again.text
    with w.Session() as db:
        assert db.query(AgentFeedback).count()==1
        assert db.query(AuditLog).filter(AuditLog.action=="correction_requested").count()==1

def test_new_polarity_without_comment_clears_previous_comment(traced):
    w,client=traced
    response=client.post(path("reasoning"),json=payload())
    assert response.status_code==200,response.text
    with w.Session() as db:
        step=db.get(AgentReasoningStep,"own-step")
        assert step.feedback_score==1
        assert step.feedback_text is None

@pytest.mark.parametrize("polarity,positive,negative",[("thumbs_up",1,0),("thumbs_down",0,1)])
def test_commented_feedback_keeps_counter_polarity(traced,monkeypatch,polarity,positive,negative):
    import sys
    from types import SimpleNamespace
    from sqlalchemy import update
    from core.models import User,AgentRegistry,AgentLearning
    from core.agent_governance_service import AgentGovernanceService
    w,client=traced
    monkeypatch.setattr(AgentGovernanceService,"_adjudicate_feedback",_REAL_ADJUDICATE)
    monkeypatch.setitem(sys.modules,"core.bpe.trust_bridge",SimpleNamespace(record_adjudication=lambda *a,**k:None))
    monkeypatch.setitem(sys.modules,"core.maturity_broadcast",SimpleNamespace(schedule_maturity_broadcast=lambda **k:None))
    with w.Session() as db:
        db.execute(update(User).where(User.id=="reviewer").values(role="admin"))
        db.execute(update(AgentRegistry).where(AgentRegistry.id=="own-agent").values(confidence_score=.30));db.commit()
    p=payload();p.update(feedback_type=polarity,comment="Synthetic reviewer explanation")
    response=client.post(path("reasoning"),json=p)
    assert response.status_code==200,response.text
    with w.Session() as db:
        learning=db.query(AgentLearning).one()
        assert (learning.total_feedback,learning.positive_feedback,learning.negative_feedback)==(1,positive,negative)


def test_reasoning_chain_reads_original_durable_execution_subject(traced):
    w, client = traced
    response = client.get('/api/reasoning/chain/own-execution')
    assert response.status_code == 200, response.text
    chain = response.json()['data']
    assert chain['execution_id'] == 'own-execution'
    assert chain['agent_id'] == 'own-agent'
    assert chain['steps'][0]['id'] == 'own-step'
    assert chain['steps'][0]['step_number'] == 1
    assert chain['steps'][0]['thought'] == 'Synthetic thought'


def test_reasoning_chain_never_exposes_unowned_process_global_tracker(traced, monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from core.reasoning_chain import ReasoningChain
    w, client = traced
    chain = ReasoningChain(execution_id='peer-execution', agent_id='foreign-agent', started_at=datetime.now(timezone.utc))
    monkeypatch.setattr('core.reasoning_chain.get_reasoning_tracker', lambda: SimpleNamespace(get_chain=lambda _id: chain))
    response = client.get('/api/reasoning/chain/peer-execution')
    assert response.status_code == 404, response.text


def test_reasoning_chain_rereads_active_principal(traced):
    from sqlalchemy import update
    from core.models import User
    w, client = traced
    with w.Session() as db:
        db.execute(update(User).where(User.id == 'reviewer').values(is_active=False)); db.commit()
    response = client.get('/api/reasoning/chain/own-execution')
    assert response.status_code == 403, response.text


def test_reasoning_chain_refuses_foreign_step_material(traced):
    from sqlalchemy import update
    w, client = traced
    with w.Session() as db:
        db.execute(update(AgentReasoningStep).where(AgentReasoningStep.id == 'own-step').values(tenant_id='foreign-account')); db.commit()
    response = client.get('/api/reasoning/chain/own-execution')
    assert response.status_code == 404, response.text


def test_reasoning_chain_read_writes_no_receipt_or_training(traced):
    from sqlalchemy import event
    w, client = traced
    writes = []
    def capture(_conn, _cursor, statement, _params, _context, _many):
        if statement.lstrip().split(' ', 1)[0].upper() in {'INSERT', 'UPDATE', 'DELETE', 'REPLACE'}:
            writes.append(statement)
    with w.Session() as db:
        engine = db.get_bind()
    event.listen(engine, 'before_cursor_execute', capture)
    try:
        response = client.get('/api/reasoning/chain/own-execution')
        assert response.status_code == 200, response.text
        assert writes == []
    finally:
        event.remove(engine, 'before_cursor_execute', capture)
    with w.Session() as db:
        assert db.query(AgentFeedback).count() == 0
        assert db.query(AuditLog).count() == 1
