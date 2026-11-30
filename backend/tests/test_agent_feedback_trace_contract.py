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
    p["step_content"]["thought"] = "Synthetic thought"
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


def test_linked_feedback_cannot_train_a_fabricated_original_subject(traced):
    w, client = traced
    p = payload()
    p['step_content']['thought'] = 'Fabricated text never produced by this execution'
    p['step_content']['subject_kind'] = 'correction_request'  # Cannot select an internal bypass from caller data.
    response = client.post(path('reasoning'), json=p)
    assert response.status_code == 422, response.text
    assert 'FEEDBACK_SOURCE_MISMATCH' in response.text
    assert '"effect":"none"' in response.text.replace(' ', '')
    with w.Session() as db:
        assert db.query(AgentFeedback).count() == 0
        assert db.query(AuditLog).filter(AuditLog.action == 'agent_feedback_submitted').count() == 0
        assert db.get(AgentReasoningStep, 'own-step').feedback_score == -1


def test_linked_feedback_exact_original_subject_is_still_accepted(traced):
    w, client = traced
    p = payload()
    p['step_content']['thought'] = 'Synthetic thought'
    response = client.post(path('reasoning'), json=p)
    assert response.status_code == 200, response.text
    with w.Session() as db:
        row = db.query(AgentFeedback).one()
        assert json.loads(row.original_output) == 'Synthetic thought'
        assert row.agent_execution_id == 'own-execution'
        assert db.get(AgentReasoningStep, 'own-step').feedback_score == 1


@pytest.mark.parametrize('material', [
    {'thought': None, 'action': {'tool': 'synthetic-read', 'params': {'key': 'value'}}, 'observation': 'Later observation'},
    {'thought': '', 'action': None, 'observation': 'Original observation'},
])
def test_linked_feedback_action_and_observation_subject_twins(traced, material):
    from sqlalchemy import update
    w, client = traced
    with w.Session() as db:
        db.execute(update(AgentReasoningStep).where(AgentReasoningStep.id == 'own-step').values(**material)); db.commit()
    original = next(value for value in (material['thought'], material['action'], material['observation']) if value is not None and value != '')
    p = payload(); p['step_content'] = {**material, 'thought': original}
    response = client.post(path('reasoning'), json=p)
    assert response.status_code == 200, response.text
    with w.Session() as db:
        assert json.loads(db.query(AgentFeedback).one().original_output) == original
        assert db.get(AgentReasoningStep, 'own-step').feedback_score == 1


def test_authorized_correction_request_keeps_its_audit_quote_contract(traced):
    w, client = traced
    p = payload()
    p.update(correction_requested=True, subject_audit_id='owned-subject', correction_reason='Review the event decision')
    p['step_content']['thought'] = 'Quoted audit event description, not ordinary step training'
    response = client.post(path('reasoning'), json=p)
    assert response.status_code == 200, response.text
    data = response.json()['data']
    assert data['correction_status'] == 'recorded'
    assert data['applied'] is False and data['verified'] is False
    with w.Session() as db:
        assert db.query(AuditLog).filter(AuditLog.action == 'correction_requested').count() == 1


def test_foreign_step_refusal_precedes_subject_comparison(traced):
    from sqlalchemy import update
    w, client = traced
    with w.Session() as db:
        db.execute(update(AgentReasoningStep).where(AgentReasoningStep.id == 'own-step').values(tenant_id='foreign-account', thought='Peer private source')); db.commit()
    response = client.post(path('reasoning'), json=payload())
    assert response.status_code == 404, response.text
    assert 'FEEDBACK_SOURCE_MISMATCH' not in response.text


def test_recovery_cannot_certify_an_old_receipt_with_a_wrong_original_quote(traced, monkeypatch):
    import core.agent_decision_write_service as decisions
    w, client = traced
    original = decisions._feedback_original_matches_step
    from api.agent_routes import router as agent_router
    client.app.include_router(agent_router)
    # Reproduce the earlier writer semantics without weakening authority/CAS,
    # receipt sealing, transaction or result-state verification.
    monkeypatch.setattr(decisions, '_feedback_original_matches_step', lambda *_: True)
    p = payload(); p['step_content']['thought'] = 'Legacy fabricated original quote'
    first = client.post(path('reasoning'), params={'operation_id': 'old-source'}, json=p)
    assert first.status_code == 200, first.text
    operation = first.json()['data']['operation_id']
    monkeypatch.setattr(decisions, '_feedback_original_matches_step', original)
    response = client.get('/api/agents/own-agent/feedback/operations/' + operation)
    assert response.status_code == 503, response.text
    assert response.json()['detail']['error']['code'] == 'AGENT_COMMITTED_UNVERIFIED'
    assert response.json()['detail']['verification']['effect'] == 'committed'
    assert response.json()['detail']['verification']['replay'] == 'do_not_repeat'
    with w.Session() as db:
        assert db.query(AgentFeedback).count() == 1
        assert json.loads(db.query(AgentFeedback).one().original_output) == 'Legacy fabricated original quote'
        assert db.query(AuditLog).filter(AuditLog.action == 'agent_feedback_submitted').count() == 1


def test_run_summary_feedback_does_not_invent_a_durable_step(traced):
    w, client = traced
    p = payload(); p['step_number'] = None
    p['step_content'] = {'thought': 'Aggregate summary is not retained step one', 'metadata': {'source_kind': 'reasoning_summary'}}
    response = client.post(path('reasoning'), json=p)
    assert response.status_code == 200, response.text
    with w.Session() as db:
        row = db.query(AgentFeedback).one()
        assert row.agent_execution_id == 'own-execution'
        assert json.loads(row.original_output) == 'Aggregate summary is not retained step one'
        assert db.get(AgentReasoningStep, 'own-step').feedback_score == -1
        receipt = db.query(AuditLog).filter(AuditLog.action == 'agent_feedback_submitted').one()
        assert json.loads(receipt.metadata_json)['extra']['trace']['step_id'] is None


@pytest.mark.parametrize('retained, quoted, expected', [
    (3.0, 3, 200), (-0.0, 0, 200),
    (1.2345678901234568e20, 123456789012345680000, 200),
    (True, 1, 422), (3.0, '3', 422),
    (9007199254740993, 9007199254740992, 422),
])
def test_original_action_quote_preserves_json_number_value_and_type(traced, retained, quoted, expected):
    from sqlalchemy import update
    w, client = traced
    with w.Session() as db:
        db.execute(update(AgentReasoningStep).where(AgentReasoningStep.id == 'own-step').values(
            thought=None, action={'tool': 'synthetic-read', 'params': {'value': retained}}, observation=None)); db.commit()
    p = payload(); p['step_content']['thought'] = {'tool': 'synthetic-read', 'params': {'value': quoted}}
    response = client.post(path('reasoning'), json=p)
    assert response.status_code == expected, response.text
    with w.Session() as db:
        assert db.query(AgentFeedback).count() == (1 if expected == 200 else 0)
        assert db.get(AgentReasoningStep, 'own-step').feedback_score == (1 if expected == 200 else -1)
