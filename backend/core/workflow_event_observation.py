"""Encrypted first observations in existing settings/audit storage.

Internal proof only: the trusted caller supplies a current source guard. Reads
and claims never commit/rollback their caller. No queue or provider I/O lives
here; admission must repeat the observation claim in its own transaction.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import inspect
import uuid
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from core.models import TenantSetting, AuditLog
from core.connection_service import ConnectionService
from core import outbound_operation_claim as operations
from core import workflow_event_source_registration as registry

_SCHEMA = 'workflow.source_observation.v1'
_EVENT = 'workflow_event_observation_stored'
_ACTION = 'observe_workflow_event_source'
_PREFIX = 'workflow_event_observation:'


def is_assignment_reply_subject(subject):
    return isinstance(subject, str) and "[atom-reply:" in subject


class ObservationError(ValueError):
    def __init__(self, code='SOURCE_OBSERVATION_UNVERIFIED'):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Observation:
    setting_id: str
    key: str
    document_json: str
    payload_json: str
    occurred_at: str
    event_type: str
    provider_event_id: str

    @property
    def event(self):
        return dict(event_type=self.event_type, provider_event_id=self.provider_event_id,
                    payload=json.loads(self.payload_json), occurred_at=self.occurred_at)


def _text(value):
    return type(value) is str and bool(value.strip())


def _parse(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ObservationError()
            result[key] = value
        return result
    if type(raw) is not str:
        raise ObservationError()
    value = json.loads(raw, object_pairs_hook=pairs)
    normalized = operations.strict_json_roundtrip(value)
    if normalized is None:
        raise ObservationError()
    return normalized


def _scope(document, event_type, provider_event_id):
    identity = document.get('identity')
    if (document.get('phase') != 'registered' or document.get('enabled') is not True
            or type(document.get('event_observation_version')) is not int
            or document['event_observation_version'] != 1
            or not isinstance(identity, dict)
            or set(identity) != {'tenant_id', 'workspace_id', 'user_id'}):
        raise ObservationError()
    scope = dict(identity, connection_id=document.get('connection_id'), source=document.get('source'),
                 event_type=event_type, provider_event_id=provider_event_id)
    if not all(_text(v) for v in scope.values()) or not _text(document.get('operation_id')):
        raise ObservationError()
    return scope


def _key(scope):
    return _PREFIX + registry._digest(scope)


def _audit_id(key):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'atom:source-observation:' + key))


def _time(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ObservationError('SOURCE_OBSERVATION_TIME_UNAVAILABLE')
    return value.astimezone(timezone.utc).isoformat()


def _ciphertext(value):
    if not _text(value) or value.lstrip().startswith(('{', '[')):
        return False
    try:
        json.loads(value)
    except ValueError:
        return True
    return False


def _metadata(key, material):
    return dict(observation_key=key, source_operation_id=material['source_operation_id'],
                result_digest=registry._digest(material))


def _audit_fields(scope):
    return dict(event_type=_EVENT, security_level='INFO', threat_level='NONE',
        user_id=scope['user_id'], tenant_id=scope['tenant_id'], workspace_id=scope['workspace_id'],
        resource=scope['connection_id'], action=_ACTION, description='Workflow source event observation',
        success=True, user_email=None, ip_address=None, user_agent=None, error_message=None)


def _claim_audit(db, scope, key, material):
    fields = _audit_fields(scope)
    columns = [AuditLog.id, AuditLog.metadata_json] + [getattr(AuditLog, k) for k in fields]
    row = db.query(*columns).filter(AuditLog.id == _audit_id(key)).one_or_none()
    if (row is None or not all(type(row._mapping[k]) is type(v) and row._mapping[k] == v
                              for k, v in fields.items())
            or _parse(row.metadata_json) != _metadata(key, material)):
        raise ObservationError()
    changed = db.execute(update(AuditLog).where(AuditLog.id == row.id,
        *(getattr(AuditLog, k) == v for k, v in fields.items()),
        AuditLog.metadata_json == row.metadata_json,
    ).values(metadata_json=AuditLog.metadata_json).execution_options(synchronize_session=False))
    if changed.rowcount != 1:
        raise ObservationError()


def _decode(row, scope, key, document):
    try:
        material = _parse(row.setting_value)
        if (not isinstance(material, dict)
                or set(material) != {'schema', 'observation_id', 'scope', 'source_operation_id', 'ciphertext'}
                or material['schema'] != _SCHEMA or material['observation_id'] != row.id
                or material['scope'] != scope
                or material['source_operation_id'] != document['operation_id']
                or not _ciphertext(material['ciphertext'])):
            raise ObservationError()
        envelope = ConnectionService()._decrypt(material['ciphertext'])
        if not isinstance(envelope, dict) or set(envelope) != {'schema', 'payload', 'occurred_at'}:
            raise ObservationError()
        payload = operations.strict_json_roundtrip(envelope['payload'])
        if envelope['schema'] != _SCHEMA or not isinstance(payload, dict):
            raise ObservationError()
        at = _time(envelope['occurred_at'])
        if type(envelope['occurred_at']) is not str or envelope['occurred_at'] != at:
            raise ObservationError()
        return material, Observation(row.id, key, registry._json(material), registry._json(payload),
                                    at, scope['event_type'], scope['provider_event_id'])
    except Exception:
        raise ObservationError() from None


def _guard(db, guard):
    if not callable(guard):
        raise ObservationError()
    result = guard(db)
    if inspect.isawaitable(result) or inspect.isgenerator(result) or inspect.isasyncgen(result):
        if inspect.iscoroutine(result) or inspect.isgenerator(result):
            result.close()
        raise ObservationError()


def _read_observation(db, *, document, event_type, provider_event_id, guard):
    """Read/claim exact private material; caller owns commit and rollback."""
    if not callable(guard):
        raise ObservationError()
    scope = _scope(document, event_type, provider_event_id)
    key = _key(scope)
    with db.no_autoflush:
        _guard(db, guard)
        row = db.query(TenantSetting.id, TenantSetting.setting_value).filter(
            TenantSetting.tenant_id == scope['tenant_id'], TenantSetting.setting_key == key).one_or_none()
        if row is None:
            # Audit identity is deterministic and indexed. Moving/corrupting its
            # scope/type cannot make an absent cache look never observed.
            if db.query(AuditLog.id).filter(AuditLog.id == _audit_id(key)).first() is not None:
                raise ObservationError('SOURCE_OBSERVATION_MISSING')
            return None
        material, observation = _decode(row, scope, key, document)
        changed = db.execute(update(TenantSetting).where(TenantSetting.id == row.id,
            TenantSetting.tenant_id == scope['tenant_id'], TenantSetting.setting_key == key,
            TenantSetting.setting_value == row.setting_value,
        ).values(setting_value=TenantSetting.setting_value, updated_at=TenantSetting.updated_at)
          .execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            raise ObservationError()
        _claim_audit(db, scope, key, material)
        return observation


def read_observation(db, **arguments):
    try:
        return _read_observation(db, **arguments)
    except ObservationError:
        raise
    except Exception:
        raise ObservationError('SOURCE_OBSERVATION_UNAVAILABLE') from None


def claim_observation(db, *, expected, **arguments):
    current = read_observation(db, **arguments)
    if not isinstance(expected, Observation) or current != expected:
        raise ObservationError('SOURCE_OBSERVATION_CHANGED')
    return current


def store_observation(*, db_factory, document, event_type, provider_event_id, payload, occurred_at, guard):
    """Commit one first winner, then verify in a fresh guarded transaction."""
    scope = _scope(document, event_type, provider_event_id)
    arguments = dict(document=document, event_type=event_type, provider_event_id=provider_event_id, guard=guard)
    key = _key(scope)
    written = None
    try:
        with db_factory() as db:
            original = read_observation(db, **arguments)
            if original is not None:
                db.commit()
                return original
            normalized = operations.strict_json_roundtrip(payload)
            if not isinstance(normalized, dict):
                raise ObservationError('SOURCE_OBSERVATION_INVALID_PAYLOAD')
            at = _time(occurred_at)
            ciphertext = ConnectionService()._encrypt(dict(schema=_SCHEMA, payload=normalized, occurred_at=at))
            if not _ciphertext(ciphertext):
                raise ObservationError()
            identifier = str(uuid.uuid4())
            material = dict(schema=_SCHEMA, observation_id=identifier, scope=scope,
                source_operation_id=document['operation_id'], ciphertext=ciphertext)
            db.add(TenantSetting(id=identifier, tenant_id=scope['tenant_id'], setting_key=key,
                                 setting_value=registry._json(material)))
            db.add(AuditLog(id=_audit_id(key), **_audit_fields(scope),
                            metadata_json=registry._json(_metadata(key, material))))
            written = Observation(identifier, key, registry._json(material), registry._json(normalized),
                                  at, event_type, provider_event_id)
            db.commit()
    except IntegrityError:
        written = None
        # This is not automatically a duplicate. Only a freshly verified winner
        # can reconcile a constraint failure; absence/corruption stays refused.
        pass
    except ObservationError:
        raise
    except Exception:
        raise ObservationError('SOURCE_OBSERVATION_UNAVAILABLE') from None
    with db_factory() as db:
        result = read_observation(db, **arguments)
        if result is None or (written is not None and result != written):
            raise ObservationError('SOURCE_OBSERVATION_UNAVAILABLE')
        db.commit()
        return result
