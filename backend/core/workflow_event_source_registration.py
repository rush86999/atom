"""Private source-registration state in existing settings and audit storage.

Preparing a registration performs no provider call. Subsequent enrollment must
use the existing outbound operation arbiter; it is not implemented here. This
record preserves the same operation and encrypted receiver state across
restarts and retries.
"""
from __future__ import annotations
import hashlib
import hmac
import json
import secrets
import uuid
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from core.models import User, UserConnection, TenantSetting, AuditLog
from core.connection_service import ConnectionService
from core.workflow_event_worker import _actor_is_active, _actor_has_run_permission


class SourceRegistrationError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _domain_value(value):
    """Validate an explicitly selected non-default event domain.

    ``None`` is the pre-existing default domain and intentionally has no
    distinct name: every legacy key, digest and audit remains byte-identical.
    """
    if value is None:
        return None
    if (type(value) is not str or not value or value != value.strip()
            or len(value) > 64
            or any(c.isspace() or ord(c) < 33 or ord(c) == 127 for c in value)):
        raise SourceRegistrationError('INVALID_SOURCE_DOMAIN')
    return value


def document_domain(document):
    """Return the validated domain carried by a durable document, if selected."""
    return _domain_value(document.get('domain')) if isinstance(document, dict) else None


def audit_metadata(document, values):
    """Add the domain to private source audit proof only when it is selected.

    Default-domain metadata stays exactly the historical shape.
    """
    domain = document_domain(document)
    return dict(values, domain=domain) if domain is not None else values


def receiver_state_matches(document, value):
    expected = document.get('receiver_state_digest')
    return (isinstance(value, str) and isinstance(expected, str)
            and hmac.compare_digest(hashlib.sha256(value.encode()).hexdigest(), expected))


def source_options_match(document, adapter):
    """Strictly compare persisted options to the adapter's selected declaration.

    ``registration_options`` is the single value already selected at enrollment.
    Missing, empty or malformed declarations and every stored shape that is not
    an exact canonical match are refused; this never supplies a default.
    """
    declared = getattr(adapter, 'registration_options', None)
    if type(declared) is not dict or not declared:
        return False
    stored = document.get('source_options') if isinstance(document, dict) else None
    if type(stored) is not dict or not stored:
        return False
    try:
        return _json(stored) == _json(declared)
    except (TypeError, ValueError):
        return False


def _key(connection_id, source, domain=None):
    domain = _domain_value(domain)
    material = [connection_id, source] if domain is None else [connection_id, source, domain]
    return 'workflow_event_source:' + _digest(material)


def _document_key(document):
    return _key(document['connection_id'], document['source'], document_domain(document))


def _authority(db, actor_id, connection_id, source, *, require_manage=True):
    from core.workflow_endpoints import _caller_scope
    from core.rbac_service import Permission, RBACService
    if type(require_manage) is not bool:
        raise SourceRegistrationError('SOURCE_OWNER_UNAVAILABLE')
    actor = db.query(User).filter(User.id == actor_id).first()
    if (actor is None or not _actor_is_active(actor) or not _actor_has_run_permission(actor)
            or (require_manage and not RBACService.check_permission(actor, Permission.WORKFLOW_MANAGE))):
        raise SourceRegistrationError('SOURCE_OWNER_UNAVAILABLE')
    raw = {field: getattr(actor, field) for field in
           ('id', 'role', 'status', 'is_active', 'tenant_id', 'workspace_id')}
    connection = ConnectionService.get_scoped_connection_metadata(
        db, user_id=str(actor.id), tenant_id=actor.tenant_id, workspace_id=actor.workspace_id,
        connection_id=connection_id, integration_id=source)
    if connection is None:
        raise SourceRegistrationError('SOURCE_CONNECTION_UNAVAILABLE')
    return raw, _caller_scope(actor), connection


def _claim(db, actor, connection):
    principal = db.execute(update(User).where(*(
        getattr(User, k) == v for k, v in actor.items()
    )).values(status=User.status, updated_at=User.updated_at).execution_options(synchronize_session=False))
    target = db.execute(update(UserConnection).where(*(
        getattr(UserConnection, k) == v for k, v in connection.items()
    )).values(status=UserConnection.status, updated_at=UserConnection.updated_at).execution_options(synchronize_session=False))
    if principal.rowcount != 1 or target.rowcount != 1:
        raise SourceRegistrationError('SOURCE_AUTHORITY_CHANGED')



def _claim_registration_authority(db, actor, identity, connection, credential_snapshot=None):
    if credential_snapshot is None:
        return _claim(db, actor, connection)
    from core.workflow_event_source_binding import claim
    if (credential_snapshot['actor'] != actor or credential_snapshot['identity'] != identity
            or credential_snapshot['connection'] != connection):
        raise SourceRegistrationError('SOURCE_AUTHORITY_CHANGED')
    claim(db, credential_snapshot)

def _read_document(row):
    try:
        value = json.loads(row.setting_value)
        if not isinstance(value, dict) or value.get('schema') != 'workflow.event_source.v1':
            raise ValueError()
        if 'domain' in value:
            _domain_value(value['domain'])
        return value
    except (ValueError, TypeError, SourceRegistrationError):
        raise SourceRegistrationError('SOURCE_REGISTRATION_UNREADABLE') from None


def _verified_replay(db, row, request_digest, identity, connection_id, source):
    document = _read_document(row)
    if document.get('request_digest') != request_digest:
        raise SourceRegistrationError('SOURCE_REGISTRATION_CONFLICT')
    expected = audit_metadata(document, dict(operation_id=document.get('operation_id'), source=source,
                    request_digest=request_digest, result_digest=_digest(document)))
    matches = 0
    for audit in db.query(AuditLog).filter(
            AuditLog.event_type.in_(['workflow_event_source_prepared', 'workflow_event_source_activated',
                'workflow_event_source_renewal_prepared', 'workflow_event_source_renewed',
                'workflow_event_source_lifecycle_received', 'workflow_event_source_catchup_checkpoint',
                'workflow_event_source_transport_prepared','workflow_event_source_transport_activated',
                'workflow_event_source_upgrade_prepared','workflow_event_source_upgrade_activated','workflow_event_source_upgrade_replanned','workflow_event_source_ownership_verified']),
            AuditLog.user_id == identity['user_id'], AuditLog.tenant_id == identity['tenant_id'],
            AuditLog.workspace_id == identity['workspace_id'], AuditLog.resource == connection_id,
            AuditLog.success.is_(True)).all():
        try:
            expected_action = {
                'workflow_event_source_prepared': 'prepare_workflow_event_source',
                'workflow_event_source_activated': 'activate_workflow_event_source',
                'workflow_event_source_renewal_prepared': 'prepare_workflow_event_source_renewal',
                'workflow_event_source_renewed': 'renew_workflow_event_source',
                'workflow_event_source_lifecycle_received': 'record_workflow_event_source_lifecycle',
                'workflow_event_source_catchup_checkpoint': 'checkpoint_workflow_event_source_catchup',
                'workflow_event_source_transport_prepared':'prepare_workflow_event_source_transport',
                'workflow_event_source_transport_activated':'replace_workflow_event_source',
                'workflow_event_source_upgrade_prepared':'prepare_workflow_event_source_upgrade',
                'workflow_event_source_upgrade_activated':'upgrade_workflow_event_source',
                'workflow_event_source_upgrade_replanned':'replan_workflow_event_source_upgrade_creation',
                'workflow_event_source_ownership_verified':'verify_legacy_workflow_event_source_ownership',
            }[audit.event_type]
            if audit.action != expected_action:
                continue
            expected_row=dict(expected)
            if audit.event_type=='workflow_event_source_transport_prepared':
                from core.workflow_event_source_transport import expected_predecessor
                expected_row['source_predecessor']=expected_predecessor(document['pending_transport']['intent'])
            if _json(json.loads(audit.metadata_json)) == _json(expected_row):
                matches += 1
        except (ValueError, TypeError, KeyError):
            continue
    if matches != 1:
        raise SourceRegistrationError('SOURCE_REGISTRATION_UNVERIFIED')
    if 'pending_contract_upgrade' in document:
        from core.workflow_event_source_upgrade import verify_pending_upgrade
        verify_pending_upgrade(db,document)
    if document.get('current_lease') is not None:
        from core.workflow_event_source_renewal import verify_current_lease
        verify_current_lease(db, document)
    # Bind the actual document observed before returning a verified replay.
    result = db.execute(update(TenantSetting).where(
        TenantSetting.id == row.id, TenantSetting.tenant_id == identity['tenant_id'],
        TenantSetting.setting_key == row.setting_key,
        TenantSetting.setting_value == row.setting_value,
    ).values(setting_value=TenantSetting.setting_value, updated_at=TenantSetting.updated_at).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise SourceRegistrationError('SOURCE_REGISTRATION_CHANGED')
    return document


def source_birth_audit_id(connection_id, source, domain=None):
    return str(uuid.uuid5(uuid.NAMESPACE_URL,
        'atom:source-birth:' + _key(connection_id, source, domain)))


def _retained_domain(value):
    """Historical audits without a domain belong to the legacy default domain."""
    try:
        material = json.loads(value)
    except (TypeError, ValueError):
        return None
    if not isinstance(material, dict) or material.get('domain') is None:
        return None
    try:
        return _domain_value(material['domain'])
    except SourceRegistrationError:
        return None


def source_history_exists(db, connection_id, source, domain=None):
    """A missing local document does not erase a prior source intent.

    Connection ids are server-owned. Any retained source transition on that
    exact physical target and selected domain requires recovery, not a newly
    allocated provider operation. Do not scope this absence proof to mutable
    audit actor fields. A non-default domain only answers for its own history;
    legacy audits without a domain stay in the default domain.
    """
    domain = _domain_value(domain)
    birth_id = source_birth_audit_id(connection_id, source, domain)
    retained = ((AuditLog.resource == connection_id) &
                AuditLog.event_type.startswith('workflow_event_source_', autoescape=True))
    rows = db.query(AuditLog.id, AuditLog.metadata_json).filter(
        (AuditLog.id == birth_id) | retained).all()
    if any(row.id == birth_id for row in rows):
        return True
    return any(_retained_domain(row.metadata_json) == domain for row in rows)


def prepare_source_registration(*, actor_id, connection_id, source, event_types,
                                callback_base_url, db_factory=None, lifecycle_events=None,
                                probe_only=False, provider_binding=None, credential_snapshot=None, source_options=None, allocate_operation=False, event_observation_version=None, event_reservation_version=None,
                                domain=None):
    """Prepare once; changed enrollment material requires explicit correction.

    The caller supplies a server-generated callback URL and adapter-owned event
    types, not arbitrary client destinations. No caller transaction is committed.
    """
    if any(not isinstance(v, str) or not v.strip() for v in
           (actor_id, connection_id, source, callback_base_url)):
        raise SourceRegistrationError('INVALID_SOURCE_REGISTRATION')
    if (not isinstance(event_types, list) or not event_types
            or any(not isinstance(v, str) or not v.strip() for v in event_types)
            or len(set(event_types)) != len(event_types)):
        raise SourceRegistrationError('INVALID_SOURCE_EVENTS')
    if lifecycle_events is not None and (not isinstance(lifecycle_events, list)
            or any(not isinstance(v, str) or not v.strip() for v in lifecycle_events)
            or len(set(lifecycle_events)) != len(lifecycle_events)):
        raise SourceRegistrationError('INVALID_SOURCE_LIFECYCLE_EVENTS')
    if type(probe_only) is not bool or type(allocate_operation) is not bool:
        raise SourceRegistrationError('INVALID_SOURCE_REGISTRATION')
    domain = _domain_value(domain)
    if event_observation_version is not None and (type(event_observation_version) is not int or event_observation_version != 1):
        raise SourceRegistrationError('INVALID_SOURCE_OBSERVATION_VERSION')
    if event_reservation_version is not None and (type(event_reservation_version) is not int
            or event_reservation_version != 1 or event_observation_version != 1):
        raise SourceRegistrationError('INVALID_SOURCE_RESERVATION_VERSION')
    if provider_binding is not None and (not isinstance(provider_binding, dict) or not provider_binding
            or credential_snapshot is None):
        raise SourceRegistrationError('INVALID_SOURCE_PROVIDER_BINDING')
    if source_options is not None:
        if not isinstance(source_options, dict) or not source_options:
            raise SourceRegistrationError('INVALID_SOURCE_OPTIONS')
        try:
            source_options = json.loads(_json(source_options))
        except (ValueError, TypeError):
            raise SourceRegistrationError('INVALID_SOURCE_OPTIONS') from None
    url = urlsplit(callback_base_url)
    if url.scheme != 'https' or not url.netloc or url.username or url.password or url.fragment:
        raise SourceRegistrationError('INVALID_SOURCE_CALLBACK')
    if any(k == 'registration' for k, v in parse_qsl(url.query)):
        raise SourceRegistrationError('INVALID_SOURCE_CALLBACK')
    if db_factory is None:
        from core.database import get_db_session
        db_factory = get_db_session
    key = _key(connection_id, source, domain)
    with db_factory() as db:
        try:
            actor, identity, connection = _authority(db, actor_id, connection_id, source)
            material = dict(identity=identity, raw_actor=actor, connection=connection,
                            event_types=sorted(event_types), callback_base_url=callback_base_url)
            if domain is not None:
                material['domain'] = domain
            request_digest = _digest(material)
            row = db.query(TenantSetting).filter(
                TenantSetting.tenant_id == identity['tenant_id'], TenantSetting.setting_key == key).first()
            if row is not None:
                _claim_registration_authority(db, actor, identity, connection, credential_snapshot)
                document = _verified_replay(db, row, request_digest, identity, connection_id, source)
                db.commit()
                return document
            if source_history_exists(db, connection_id, source, domain):
                raise SourceRegistrationError('SOURCE_REGISTRATION_MISSING')
            if probe_only:
                return None
            _claim_registration_authority(db, actor, identity, connection, credential_snapshot)
            operation_id = str(uuid.uuid4())
            receiver_state = secrets.token_urlsafe(32)
            encrypted_state = ConnectionService()._encrypt({'client_state': receiver_state})
            if not isinstance(encrypted_state, str) or not encrypted_state:
                raise SourceRegistrationError('SOURCE_STATE_UNAVAILABLE')
            query = parse_qsl(url.query) + [('registration', operation_id)]
            callback_url = urlunsplit((url.scheme, url.netloc, url.path, urlencode(query), ''))
            document = dict(schema='workflow.event_source.v1', phase='prepared', enabled=False,
                            prepared_at=datetime.now(timezone.utc).isoformat(),
                            operation_id=operation_id, source=source, connection_id=connection_id,
                            identity=identity, request_digest=request_digest,
                            event_types=sorted(event_types), callback_url=callback_url,
                            callback_base_url=callback_base_url,
                            receiver_state_ciphertext=encrypted_state,
                            receiver_state_digest=hashlib.sha256(receiver_state.encode()).hexdigest())
            if domain is not None:
                document['domain'] = domain
            if lifecycle_events:
                document['lifecycle_events'] = sorted(lifecycle_events)
            if provider_binding is not None:
                document['provider_binding'] = json.loads(_json(provider_binding))
            if source_options is not None:
                document['source_options'] = source_options
            if event_observation_version is not None:
                document['event_observation_version'] = event_observation_version
            if event_reservation_version is not None:
                document['event_reservation_version'] = event_reservation_version
            if allocate_operation:
                from core.workflow_event_source_receipt import allocate_enrollment_operation
                document['enrollment_claim'] = allocate_enrollment_operation(db, document)
            db.add(TenantSetting(tenant_id=identity['tenant_id'], setting_key=key,
                                 setting_value=_json(document)))
            db.add(AuditLog(id=source_birth_audit_id(connection_id, source, domain), event_type='workflow_event_source_prepared', security_level='INFO',
                threat_level='NONE', user_id=actor_id, tenant_id=identity['tenant_id'],
                workspace_id=identity['workspace_id'], resource=connection_id,
                action='prepare_workflow_event_source', description='Workflow event source prepared',
                success=True, metadata_json=_json(audit_metadata(document, {'operation_id': operation_id,
                    'source': source, 'request_digest': request_digest,
                    'result_digest': _digest(document)}))))
            db.commit()
            return document
        except IntegrityError:
            db.rollback()
            # A concurrent initializer may have won the unique settings key.
            # Retry in a fresh session; never overwrite its state or identity.
        except SourceRegistrationError:
            db.rollback()
            raise
        except Exception as exc:
            db.rollback()
            raise SourceRegistrationError('SOURCE_REGISTRATION_UNAVAILABLE') from exc
    with db_factory() as db:
        actor, identity, connection = _authority(db, actor_id, connection_id, source)
        current_digest = _digest(dict(identity=identity, raw_actor=actor, connection=connection,
            event_types=sorted(event_types), callback_base_url=callback_base_url,
            **({'domain': domain} if domain is not None else {})))
        row = db.query(TenantSetting).filter(
            TenantSetting.tenant_id == identity['tenant_id'], TenantSetting.setting_key == key).first()
        if row is not None:
            if current_digest == request_digest:
                _claim_registration_authority(db, actor, identity, connection, credential_snapshot)
                document = _verified_replay(db, row, request_digest, identity, connection_id, source)
                db.commit()
                return document
    raise SourceRegistrationError('SOURCE_REGISTRATION_CONFLICT')


def public_registration(document):
    """No receiver secret, commitment, raw authority, or operation digest leaves the service."""
    value = {key: document.get(key) for key in (
        'operation_id', 'source', 'connection_id', 'event_types', 'phase', 'enabled')}
    # Keep the default mail response byte-shape unchanged; only an explicitly
    # selected non-default domain adds its selector.
    domain = document_domain(document)
    if domain is not None:
        value['domain'] = domain
    return value


def activate_source_registration(document, receipt, *, db_factory=None, credential_snapshot=None):
    """CAS the observed registration and its activation audit in one transaction."""
    if db_factory is None:
        from core.database import get_db_session
        db_factory = get_db_session
    identity = document['identity']
    with db_factory() as db:
        try:
            actor, current_identity, connection = _authority(
                db, identity['user_id'], document['connection_id'], document['source'])
            if current_identity != identity:
                raise SourceRegistrationError('SOURCE_AUTHORITY_CHANGED')
            _claim_registration_authority(db, actor, current_identity, connection, credential_snapshot)
            row = db.query(TenantSetting).filter(
                TenantSetting.tenant_id == identity['tenant_id'],
                TenantSetting.setting_key == _document_key(document)).first()
            if row is None:
                raise SourceRegistrationError('SOURCE_REGISTRATION_CHANGED')
            current = _verified_replay(db, row, document['request_digest'], identity,
                                       document['connection_id'], document['source'])
            if current != document:
                raise SourceRegistrationError('SOURCE_REGISTRATION_CHANGED')
            from core.workflow_event_source_receipt import verify_enrollment_receipt
            verify_enrollment_receipt(db, document, receipt=receipt)
            if document.get('phase') == 'registered':
                if document.get('provider_subscription_id') != receipt['subscription_id']:
                    raise SourceRegistrationError('SOURCE_REGISTRATION_CONFLICT')
                db.commit()
                return current
            activated = dict(document, phase='registered', enabled=True,
                             provider_subscription_id=receipt['subscription_id'],
                             provider_receipt_digest=_digest(receipt))
            changed = db.execute(update(TenantSetting).where(
                TenantSetting.id == row.id, TenantSetting.setting_value == row.setting_value,
            ).values(setting_value=_json(activated)).execution_options(synchronize_session=False))
            if changed.rowcount != 1:
                raise SourceRegistrationError('SOURCE_REGISTRATION_CHANGED')
            db.add(AuditLog(event_type='workflow_event_source_activated', security_level='INFO',
                threat_level='NONE', user_id=identity['user_id'], tenant_id=identity['tenant_id'],
                workspace_id=identity['workspace_id'], resource=document['connection_id'],
                action='activate_workflow_event_source', description='Workflow event source activated',
                success=True, metadata_json=_json(audit_metadata(activated, {'operation_id': document['operation_id'],
                    'source': document['source'], 'request_digest': document['request_digest'],
                    'result_digest': _digest(activated)}))))
            db.commit()
            return activated
        except SourceRegistrationError:
            db.rollback()
            raise
        except Exception:
            db.rollback()
            raise SourceRegistrationError('SOURCE_ACTIVATION_UNAVAILABLE') from None


def read_delivery_registration(connection_id, registration_id, *, domain=None, db_factory=None):
    """Independent-session read of current source ownership and receipt proof.

    Without an explicit domain this is the historical default-domain lookup of
    the one legacy key. A caller that already holds a non-default document (or
    its selected domain) passes that domain to select the exact durable row;
    there is no tenant-wide search when the default key does not own the id.
    """
    if db_factory is None:
        from core.database import get_db_session
        db_factory = get_db_session
    with db_factory() as db:
        return _delivery_registration(db, connection_id, registration_id, domain=domain)


def claim_delivery_registration(db, document):
    """Join the exact source proof to a caller-owned admission transaction."""
    current = _delivery_registration(db, document['connection_id'], document['operation_id'],
                                     domain=document_domain(document))
    if current != document:
        raise SourceRegistrationError('SOURCE_REGISTRATION_CHANGED')
    return current


def _registration_setting(db, tenant_id, connection_id, source, domain):
    return db.query(TenantSetting).filter(
        TenantSetting.tenant_id == tenant_id,
        TenantSetting.setting_key == _key(connection_id, source, domain)).first()


def _delivery_registration(db, connection_id, registration_id, *, domain=None):
    from core.workflow_endpoints import _caller_scope
    from core.workflow_event_worker import _load_current_actor
    row = db.query(UserConnection.id, UserConnection.user_id,
                   UserConnection.integration_id).filter(
        UserConnection.id == connection_id, UserConnection.status == 'active').first()
    if row is None:
        raise SourceRegistrationError('SOURCE_CONNECTION_UNAVAILABLE')
    actor = _load_current_actor(db, row.user_id)
    if actor is None or not _actor_is_active(actor) or not _actor_has_run_permission(actor):
        raise SourceRegistrationError('SOURCE_OWNER_UNAVAILABLE')
    identity = _caller_scope(actor)
    if ConnectionService.get_scoped_connection_metadata(db, user_id=str(actor.id),
            tenant_id=actor.tenant_id, workspace_id=actor.workspace_id,
            connection_id=connection_id, integration_id=row.integration_id) is None:
        raise SourceRegistrationError('SOURCE_AUTHORITY_CHANGED')
    domain = _domain_value(domain)
    setting = _registration_setting(db, identity['tenant_id'], connection_id,
                                    row.integration_id, domain)
    if setting is None:
        raise SourceRegistrationError('SOURCE_REGISTRATION_UNAVAILABLE')
    document = _read_document(setting)
    if (document_domain(document) != domain
            or document.get('operation_id') != registration_id
            or document.get('identity') != identity
            or document.get('source') != row.integration_id
            or document.get('connection_id') != connection_id):
        raise SourceRegistrationError('SOURCE_REGISTRATION_UNAVAILABLE')
    document = _verified_replay(db, setting, document['request_digest'], identity,
                                connection_id, row.integration_id)
    if document.get('phase') == 'registered':
        from core.workflow_event_source_receipt import verify_enrollment_receipt
        verify_enrollment_receipt(db, document)
    return document
