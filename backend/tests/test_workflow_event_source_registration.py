"""Source preparation uses real scoped rows, encrypted state, and atomic audit."""
import hashlib
import json
import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from core.models import User, UserConnection, TenantSetting, AuditLog
from core import workflow_event_source_registration as service
from core.connection_service import ConnectionService
from tests.test_workflow_event_reservation import event_db


@pytest.fixture
def source_world(event_db, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'workflow_event_reservations.db'}")
    with Session(engine) as db:
        db.add(User(id='owner', email='owner@example.invalid', first_name='Synthetic', last_name='Owner',
                    tenant_id='tenant', workspace_id='workspace', role='workspace_admin', status='active', is_active=True))
        db.add(UserConnection(id='connection', user_id='owner', tenant_id='tenant', workspace_id='workspace',
                              integration_id='synthetic-source', connection_name='Synthetic', status='active', credentials={}))
        db.commit()
    factory = lambda: Session(engine)
    params = dict(actor_id='owner', connection_id='connection', source='synthetic-source',
                  event_types=['record.created'], callback_base_url='https://example.invalid/source/connection',
                  db_factory=factory)
    try:
        yield factory, params
    finally:
        engine.dispose()


def test_preparation_is_durable_replay_with_private_encrypted_receiver_state(source_world):
    factory, params = source_world
    first = service.prepare_source_registration(**params)
    second = service.prepare_source_registration(**params)
    assert first == second
    assert first['phase'] == 'prepared' and first['enabled'] is False
    assert first['operation_id'] in first['callback_url']
    secret = ConnectionService()._decrypt(first['receiver_state_ciphertext'])['client_state']
    assert secret and secret not in json.dumps(first)
    public = service.public_registration(first)
    assert not any(k in public for k in ('receiver_state_ciphertext', 'receiver_state_digest', 'identity', 'request_digest'))
    with factory() as db:
        assert db.query(TenantSetting).count() == 1
        audit = db.query(AuditLog).one()
        assert secret not in audit.metadata_json
        assert first['receiver_state_ciphertext'] not in audit.metadata_json
        assert first['receiver_state_digest'] not in audit.metadata_json
        assert json.loads(audit.metadata_json)['operation_id'] == first['operation_id']


def test_default_domain_key_digest_and_audit_remain_historical(source_world):
    factory, params = source_world
    first = service.prepare_source_registration(**params)
    expected_key = 'workflow_event_source:' + hashlib.sha256(
        json.dumps(['connection', 'synthetic-source'], sort_keys=True,
                   separators=(',', ':')).encode()).hexdigest()
    expected_birth = str(uuid.uuid5(uuid.NAMESPACE_URL, 'atom:source-birth:' + expected_key))
    assert service._key('connection', 'synthetic-source') == expected_key
    assert service.source_birth_audit_id('connection', 'synthetic-source') == expected_birth
    assert service.prepare_source_registration(**params) == first
    with factory() as db:
        row = db.query(TenantSetting).one()
        audit = db.query(AuditLog).one()
        assert row.setting_key == expected_key
        assert 'domain' not in json.loads(row.setting_value)
        assert audit.id == expected_birth
        assert set(json.loads(audit.metadata_json)) == {
            'operation_id', 'source', 'request_digest', 'result_digest'}


def test_one_connection_owns_independent_domain_documents_and_selected_reads(source_world, monkeypatch):
    factory, params = source_world
    default = service.prepare_source_registration(**params)
    calendar = service.prepare_source_registration(**params, domain='calendar')
    assert default['operation_id'] != calendar['operation_id']
    assert 'domain' not in default and calendar['domain'] == 'calendar'
    assert service._key('connection', 'synthetic-source') != service._key(
        'connection', 'synthetic-source', 'calendar')
    assert service.prepare_source_registration(**params, domain='calendar') == calendar
    with factory() as db:
        assert db.query(TenantSetting).count() == 2
        assert db.query(AuditLog).count() == 2
        assert db.get(AuditLog, service.source_birth_audit_id(
            'connection', 'synthetic-source')).id != db.get(AuditLog,
            service.source_birth_audit_id('connection', 'synthetic-source', 'calendar')).id
    # Unqualified delivery lookup is only the historical legacy mail key. A
    # calendar registration id is not discoverable without its domain.
    assert service.read_delivery_registration(
        'connection', default['operation_id'], db_factory=factory) == default
    with pytest.raises(service.SourceRegistrationError,
                       match='SOURCE_REGISTRATION_UNAVAILABLE'):
        service.read_delivery_registration(
            'connection', calendar['operation_id'], db_factory=factory)
    # A caller holding the domain selects the exact row directly. Observing
    # only that key proves the read never scans sibling registrations.
    read_keys = []
    original_read = service._read_document
    def selected_read(row):
        read_keys.append(row.setting_key)
        return original_read(row)
    monkeypatch.setattr(service, '_read_document', selected_read)
    assert service.read_delivery_registration(
        'connection', calendar['operation_id'], domain='calendar',
        db_factory=factory) == calendar
    assert read_keys and set(read_keys) == {
        service._key('connection', 'synthetic-source', 'calendar')}
    with pytest.raises(service.SourceRegistrationError,
                       match='SOURCE_REGISTRATION_UNAVAILABLE'):
        service.read_delivery_registration(
            'connection', calendar['operation_id'], domain='tasks', db_factory=factory)
    with pytest.raises(service.SourceRegistrationError,
                       match='SOURCE_REGISTRATION_CONFLICT'):
        service.prepare_source_registration(
            **dict(params, event_types=['record.updated']), domain='calendar')
    assert service.prepare_source_registration(**params) == default


def test_unqualified_read_never_falls_back_to_an_existing_domain_document(source_world):
    factory, params = source_world
    calendar = service.prepare_source_registration(**params, domain='calendar')
    with pytest.raises(service.SourceRegistrationError,
                       match='SOURCE_REGISTRATION_UNAVAILABLE'):
        service.read_delivery_registration(
            'connection', calendar['operation_id'], db_factory=factory)
    assert service.read_delivery_registration(
        'connection', calendar['operation_id'], domain='calendar',
        db_factory=factory) == calendar


@pytest.mark.parametrize('first_domain', [None, 'calendar'])
def test_domain_history_is_isolated_from_default_and_sibling_domains(source_world, first_domain):
    factory, params = source_world
    first = service.prepare_source_registration(
        **params, **({'domain': first_domain} if first_domain else {}))
    with factory() as db:
        db.query(TenantSetting).filter(TenantSetting.setting_key == service._key(
            'connection', 'synthetic-source', first_domain)).delete()
        db.commit()
    with pytest.raises(service.SourceRegistrationError, match='SOURCE_REGISTRATION_MISSING'):
        service.prepare_source_registration(
            **params, **({'domain': first_domain} if first_domain else {}))
    second_domain = 'tasks' if first_domain == 'calendar' else 'calendar'
    second = service.prepare_source_registration(**params, domain=second_domain)
    assert second['domain'] == second_domain
    # The retained first-domain audit is still present, but it does not claim
    # the default domain or a sibling domain.
    with factory() as db:
        assert db.get(AuditLog, service.source_birth_audit_id(
            'connection', 'synthetic-source', first_domain)) is not None
        assert db.query(TenantSetting).count() == 1


def test_retained_domain_history_does_not_suppress_the_default_domain(source_world):
    factory, params = source_world
    calendar = service.prepare_source_registration(**params, domain='calendar')
    with factory() as db:
        db.query(TenantSetting).filter(TenantSetting.setting_key == service._key(
            'connection', 'synthetic-source', 'calendar')).delete()
        db.commit()
    default = service.prepare_source_registration(**params)
    assert 'domain' not in default
    with factory() as db:
        assert db.get(AuditLog, service.source_birth_audit_id(
            'connection', 'synthetic-source', 'calendar')) is not None
        default_birth = db.get(AuditLog, service.source_birth_audit_id(
            'connection', 'synthetic-source'))
        assert default_birth is not None
        assert 'domain' not in json.loads(default_birth.metadata_json)
        assert calendar['operation_id'] != default['operation_id']


def test_worker_accepts_only_the_domain_key_its_document_names(source_world):
    from core import workflow_event_worker as worker
    factory, params = source_world
    calendar = service.prepare_source_registration(**params, domain='calendar')
    with factory() as db:
        row = db.query(TenantSetting).filter(TenantSetting.setting_key == service._key(
            'connection', 'synthetic-source', 'calendar')).one()
        document = json.loads(row.setting_value)
        document.update(phase='registered', enabled=True)
        row.setting_value = json.dumps(document)
        db.commit()
        assert worker._source_reference(row) == (
            'connection', calendar['operation_id'], 'synthetic-source', 'calendar')
        document.pop('domain')
        row.setting_value = json.dumps(document)
        db.commit()
        assert worker._source_reference(row) is None


def test_invalid_explicit_domain_writes_nothing(source_world):
    factory, params = source_world
    with pytest.raises(service.SourceRegistrationError, match='INVALID_SOURCE_DOMAIN'):
        service.prepare_source_registration(**params, domain=' ')
    with factory() as db:
        assert db.query(TenantSetting).count() == 0
        assert db.query(AuditLog).count() == 0


def test_changed_material_does_not_overwrite_registration(source_world):
    factory, params = source_world
    before = service.prepare_source_registration(**params)
    with pytest.raises(service.SourceRegistrationError, match='SOURCE_REGISTRATION_CONFLICT'):
        service.prepare_source_registration(**dict(params, event_types=['record.updated']))
    assert service.prepare_source_registration(**params) == before
    with factory() as db:
        assert db.query(AuditLog).count() == 1


@pytest.mark.parametrize('case', ['foreign', 'revoked', 'inactive', 'moved', 'unmanaged'])
def test_unavailable_source_has_no_registration_or_audit(source_world, case):
    factory, params = source_world
    with factory() as db:
        if case == 'foreign': db.get(UserConnection, 'connection').user_id = 'other'
        elif case == 'revoked': db.get(UserConnection, 'connection').status = 'revoked'
        elif case == 'inactive': db.get(User, 'owner').is_active = False
        elif case == 'unmanaged': db.get(User, 'owner').role = 'member'
        else: db.get(User, 'owner').workspace_id = 'other'
        db.commit()
    with pytest.raises(service.SourceRegistrationError):
        service.prepare_source_registration(**params)
    with factory() as db:
        assert db.query(TenantSetting).count() == 0
        assert db.query(AuditLog).count() == 0


@pytest.mark.parametrize('case', ['actor', 'connection'])
def test_authority_change_between_read_and_claim_preserves_peer(source_world, monkeypatch, case):
    factory, params = source_world
    original = service._claim
    def changed(db, actor, connection):
        with factory() as peer:
            if case == 'actor': peer.get(User, 'owner').is_active = False
            else: peer.get(UserConnection, 'connection').workspace_id = 'peer-workspace'
            peer.commit()
        return original(db, actor, connection)
    monkeypatch.setattr(service, '_claim', changed)
    with pytest.raises(service.SourceRegistrationError, match='SOURCE_AUTHORITY_CHANGED'):
        service.prepare_source_registration(**params)
    with factory() as db:
        assert db.query(TenantSetting).count() == 0
        assert db.query(AuditLog).count() == 0
        if case == 'actor': assert db.get(User, 'owner').is_active is False
        else: assert db.get(UserConnection, 'connection').workspace_id == 'peer-workspace'


@pytest.mark.parametrize('case', ['duplicate_events', 'insecure_callback'])
def test_invalid_setup_refuses_before_write(source_world, case):
    factory, params = source_world
    if case == 'duplicate_events': params['event_types'] = ['record.created', 'record.created']
    else: params['callback_base_url'] = 'http://example.invalid/source'
    with pytest.raises(service.SourceRegistrationError):
        service.prepare_source_registration(**params)
    with factory() as db:
        assert db.query(TenantSetting).count() == 0
        assert db.query(AuditLog).count() == 0


def test_competing_preparations_reconcile_one_durable_registration(source_world, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Lock
    factory, params = source_world
    barrier, lock = Barrier(2), Lock()
    calls = 0
    original = service._claim
    def compete(db, actor, connection):
        nonlocal calls
        with lock:
            calls += 1
            initial = calls <= 2
        if initial:
            barrier.wait(timeout=5)
        return original(db, actor, connection)
    monkeypatch.setattr(service, '_claim', compete)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(service.prepare_source_registration, **params) for _ in range(2)]
        outcomes = []
        for future in futures:
            try:
                outcomes.append(future.result(timeout=20))
            except service.SourceRegistrationError as exc:
                # SQLite may refuse lock contention; a later safe retry reconciles it.
                assert exc.code == 'SOURCE_REGISTRATION_UNAVAILABLE'
    canonical = service.prepare_source_registration(**params)
    assert outcomes and all(item == canonical for item in outcomes)
    with factory() as db:
        assert db.query(TenantSetting).count() == 1
        assert db.query(AuditLog).count() == 1


def test_audit_write_failure_rolls_back_preparation_and_returns_safe_error(source_world):
    from sqlalchemy import event
    factory, params = source_world
    def refuse_audit(mapper, connection, target):
        raise RuntimeError('synthetic audit write failure')
    event.listen(AuditLog, 'before_insert', refuse_audit)
    try:
        with pytest.raises(service.SourceRegistrationError, match='SOURCE_REGISTRATION_UNAVAILABLE') as exc:
            service.prepare_source_registration(**params)
        assert 'synthetic audit' not in str(exc.value)
    finally:
        event.remove(AuditLog, 'before_insert', refuse_audit)
    with factory() as db:
        assert db.query(TenantSetting).count() == 0
        assert db.query(AuditLog).count() == 0
        assert db.get(User, 'owner').is_active is True
        assert db.get(UserConnection, 'connection').status == 'active'


@pytest.mark.parametrize('field', ['identity', 'operation_id', 'receiver_state_ciphertext', 'enabled', 'audit_action'])
def test_corrupted_prepared_material_is_not_recertified_by_its_request_digest(source_world, field):
    factory, params = source_world
    service.prepare_source_registration(**params)
    with factory() as db:
        row = db.query(TenantSetting).one()
        material = json.loads(row.setting_value)
        if field == 'audit_action':
            db.query(AuditLog).one().action = 'different-action'
        else:
            material[field] = {'user_id': 'other'} if field == 'identity' else (True if field == 'enabled' else 'changed')
            row.setting_value = json.dumps(material)
        db.commit()
    with pytest.raises(service.SourceRegistrationError, match='SOURCE_REGISTRATION_UNVERIFIED'):
        service.prepare_source_registration(**params)
    with factory() as db:
        assert db.query(AuditLog).count() == 1
