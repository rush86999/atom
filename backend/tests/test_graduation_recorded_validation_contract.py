"""Recorded ORM segments reach the real validator without inventing grade credit."""
import asyncio
from copy import deepcopy
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from core.models import Base, Tenant, Workspace, AgentRegistry, Episode, EpisodeSegment
from core.constitutional_validator import ConstitutionalValidator
import core.agent_graduation_service as graduation


@pytest.fixture
def store(tmp_path, monkeypatch):
    engine = create_engine('sqlite:///' + str(tmp_path / 'validation.db'))
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.add(Tenant(id='validation-tenant', name='Validation', subdomain='validation-contract'))
    session.flush()
    session.add(Workspace(id='validation-workspace', name='Validation', tenant_id='validation-tenant'))
    session.flush()
    session.add(AgentRegistry(id='validation-agent', name='Validation', category='operations', module_path='core.generic_agent', class_name='GenericAgent', status='student', confidence_score=0.35, tenant_id='validation-tenant', workspace_id='validation-workspace', configuration={}))
    session.flush()
    session.add(Episode(id='validation-episode', agent_id='validation-agent', tenant_id='validation-tenant', workspace_id='validation-workspace', maturity_at_time='student', outcome='success', metadata_json={'domain': 'financial'}))
    session.commit()
    # Optional memory/POMDP dependencies are unrelated to this read-only path.
    monkeypatch.setattr(graduation, 'get_lancedb_handler', lambda: None)
    monkeypatch.setattr(graduation, 'POMDP_AVAILABLE', False)
    service = graduation.AgentGraduationService(session)
    yield session, service
    session.close()
    engine.dispose()


def assert_no_graduation_credit(db):
    db.expire_all()
    assert db.get(Episode, 'validation-episode').constitutional_score is None
    agent = db.get(AgentRegistry, 'validation-agent')
    assert agent.status == 'student' and agent.confidence_score == 0.35


@pytest.mark.parametrize('content, pii', [('Public status note', False), ('Contact person@example.invalid', True)])
def test_persisted_episode_segments_are_checked_without_grade_writes(store, content, pii):
    db, service = store
    db.add(EpisodeSegment(id='validation-segment', episode_id='validation-episode', segment_type='conversation', sequence_order=0, content=content, source_type='chat_message', source_id='synthetic-message'))
    db.commit()
    result = asyncio.run(service.validate_constitutional_compliance('validation-episode'))
    assert result['total_actions'] == result['checked_actions'] == 1
    assert result['validation_scope'] == 'episode_segment_content'
    rules = [v['rule_id'] for v in result['violations']]
    assert ('safety_no_pii_exposure' in rules) is pii
    if pii:
        assert result['score'] < 1.0
    assert db.get(EpisodeSegment, 'validation-segment').content == content
    assert_no_graduation_credit(db)


def test_source_provenance_does_not_invent_payment_approval(store):
    db, service = store
    db.add(EpisodeSegment(id='payment-segment', episode_id='validation-episode', segment_type='payment', sequence_order=0, content='Synthetic payment record', source_type='audit_log', source_id='approved-looking-source'))
    db.commit()
    result = asyncio.run(service.validate_constitutional_compliance('validation-episode'))
    assert result['compliant'] is False
    assert {'financial_no_unauthorized_payments', 'governance_audit_trail'} <= {v['rule_id'] for v in result['violations']}
    assert result['checked_actions'] == 1
    assert_no_graduation_credit(db)


def test_empty_episode_has_explicit_zero_coverage_and_no_credit(store):
    db, service = store
    result = asyncio.run(service.validate_constitutional_compliance('validation-episode'))
    assert result['note'] == 'No segments to validate'
    assert result['total_actions'] == result['checked_actions'] == 0
    assert result['validation_scope'] == 'episode_segment_content'
    assert_no_graduation_credit(db)


def test_missing_episode_remains_a_refusal(store):
    db, service = store
    assert asyncio.run(service.validate_constitutional_compliance('missing')) == {'error': 'Episode not found'}
    assert_no_graduation_credit(db)


def test_native_action_contract_and_input_material_are_preserved():
    actions = [{'type': 'payment', 'content': 'Synthetic action', 'metadata': {'is_approved': True, 'audit_log_id': 'synthetic-audit'}}]
    before = deepcopy(actions)
    result = ConstitutionalValidator(None).validate_actions(actions, domain='financial')
    assert result['compliant'] is True and not result['violations']
    assert result['total_actions'] == result['checked_actions'] == 1
    assert actions == before


def test_skipped_null_record_does_not_inflate_checked_coverage():
    result = ConstitutionalValidator(None).validate_actions([None])
    assert result['total_actions'] == 1 and result['checked_actions'] == 0
