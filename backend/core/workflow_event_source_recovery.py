"""Explicit owner-approved cursor restart; never repeats provider setup.

Graph delta reset guidance requires fresh enumeration, not reconstructed history:
https://learn.microsoft.com/en-us/graph/delta-query-overview
The existing checkpoint/audit transaction owns this local action. Maintenance
performs subsequent bounded reads and reuses original observations/receipts.
"""
import json
import uuid
from datetime import datetime, timezone
from sqlalchemy import update
from core import workflow_event_source_registration as registry
from core import workflow_event_source_catchup as catchup
from core import workflow_event_source_renewal as renewal
from core.workflow_event_source_binding import snapshot, claim
from core.connection_service import ConnectionService
from core.models import AuditLog

_EVENT = 'workflow_event_source_recovery_requested'
_ACTION = 'recover_workflow_event_source'


def _id(document, revision):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'atom:source-recovery:' +
        registry._digest(catchup._binding(document)) + ':' + str(revision)))


def _fields(document):
    identity = document['identity']
    return dict(event_type=_EVENT, action=_ACTION, user_id=identity['user_id'],
        tenant_id=identity['tenant_id'], workspace_id=identity['workspace_id'],
        resource=document['connection_id'], success=True, security_level='INFO', threat_level='NONE')


def _prove_receipt(db, document, revision):
    fields = _fields(document)
    row = db.get(AuditLog, _id(document, revision))
    if row is None:
        return False
    try:
        def require(condition):
            if not condition:
                raise ValueError()
        material = json.loads(row.metadata_json)
        require(all(type(getattr(row,k)) is type(v) and getattr(row,k) == v for k,v in fields.items()))
        require(set(material) == {'registration_id','previous_revision','previous_digest','result_digest','reason','acknowledge_history_gap'})
        require(material['registration_id'] == document['operation_id'])
        require(type(material['previous_revision']) is int and material['previous_revision'] == revision)
        require(material['acknowledge_history_gap'] is True)
        require(material['reason'] in ('provider_reset','cursor_loop'))
        require(all(type(material[k]) is str and len(material[k]) == 64 for k in ('previous_digest','result_digest')))
        checkpoint = db.get(AuditLog, catchup._checkpoint_id(document, revision + 1))
        require(checkpoint is not None)
        expected = dict(operation_id=document['operation_id'], source=document['source'],
            request_digest=document['request_digest'], result_digest=material['result_digest'])
        require(json.loads(checkpoint.metadata_json) == expected)
        expected_fields = dict(fields, event_type='workflow_event_source_catchup_checkpoint',
            action='checkpoint_workflow_event_source_catchup')
        require(all(type(getattr(checkpoint,k)) is type(v) and getattr(checkpoint,k) == v for k,v in expected_fields.items()))
        previous = db.get(AuditLog, catchup._checkpoint_id(document, revision))
        require(previous is not None)
        require(json.loads(previous.metadata_json) == dict(expected,result_digest=material['previous_digest']))
        require(all(type(getattr(previous,k)) is type(v) and getattr(previous,k) == v for k,v in expected_fields.items()))
        require(catchup._state(document)['revision'] >= revision + 1)
        gap = document.get('recovery_gap')
        if isinstance(gap,dict) and gap.get('previous_revision') == revision:
            require(gap == dict(recovery_id=row.id, reason=material['reason'],
                previous_revision=revision, history_unavailable=True))
    except Exception:
        raise registry.SourceRegistrationError('SOURCE_RECOVERY_RECEIPT_REFUTED') from None
    for record, predicates in ((row,fields),(checkpoint,expected_fields),(previous,expected_fields)):
        result = db.execute(update(AuditLog).where(AuditLog.id == record.id,
            AuditLog.metadata_json == record.metadata_json,
            *(getattr(AuditLog,k) == v for k,v in predicates.items())).values(
                metadata_json=AuditLog.metadata_json).execution_options(synchronize_session=False))
        if result.rowcount != 1:
            raise registry.SourceRegistrationError('SOURCE_RECOVERY_RECEIPT_CHANGED')
    return True


def restart_source_recovery(*, actor_id, connection_id, registration_id, expected_revision,
                            acknowledge_history_gap, adapter, db_factory):
    if (type(expected_revision) is not int or expected_revision < 1
            or acknowledge_history_gap is not True):
        raise registry.SourceRegistrationError('SOURCE_RECOVERY_REQUEST_INVALID')
    document = registry.read_delivery_registration(connection_id, registration_id, db_factory=db_factory)
    if str(actor_id) != document['identity']['user_id']:
        raise registry.SourceRegistrationError('SOURCE_CONNECTION_UNAVAILABLE')
    with db_factory() as db:
        grant = snapshot(db, str(actor_id), connection_id, document['source'], require_manage=True)
        catchup._guard(document, grant)(db)
        replay = _prove_receipt(db, document, expected_revision)
        db.commit()
    recovery_id = _id(document, expected_revision)
    def result(status):
        return dict(status=status, registration_id=registration_id, recovery_id=recovery_id,
                    history_gap_acknowledged=True, verification={'effect':'committed','status':'verified'})
    if replay:
        return result('already_applied')
    state = catchup._state(document)
    if state['revision'] != expected_revision:
        raise registry.SourceRegistrationError('SOURCE_RECOVERY_STALE')
    if (document.get('phase') != 'registered' or document.get('enabled') is not True
            or document.get('event_observation_version') != 1
            or document.get('event_reservation_version') != 1
            or document.get('source_options') != {'message_id_type':'immutable'}
            or state['reset_required'] is None or state['pending'] is not None
            or document.get('pending_lease') is not None
            or 'subscriptionRemoved' in document.get('lifecycle_requests',{})
            or renewal._time(renewal._current_plan(document,adapter)['expires_at']) <= datetime.now(timezone.utc)):
        raise registry.SourceRegistrationError('SOURCE_RECOVERY_NOT_AVAILABLE')
    if state['cursor'] is not None:
        adapter.validate_delta_cursor(document['provider_binding'],state['cursor'])
    # Preserve original coverage proof and source identity. Clearing only the
    # invalid transport position cannot erase observations or execution receipts.
    restarted = dict(state, revision=state['revision']+1, cursor=None, complete=False,
                     reset_required=None, visited=[])
    after = dict(document, catchup={'schema':catchup._SCHEMA,
        'ciphertext':ConnectionService()._encrypt(restarted)},
        recovery_gap={'recovery_id':recovery_id,'reason':state['reset_required'],
                      'previous_revision':expected_revision,'history_unavailable':True})
    if catchup._state(after) != restarted:
        raise registry.SourceRegistrationError('SOURCE_RECOVERY_INVALID_STATE')
    material = dict(registration_id=registration_id, previous_revision=expected_revision,
        previous_digest=registry._digest(document), result_digest=registry._digest(after),
        reason=state['reset_required'], acknowledge_history_gap=True)
    attempted = False
    try:
        with db_factory() as db:
            catchup._guard(document,grant)(db)
            renewal._write(db,document,after,'workflow_event_source_catchup_checkpoint',
                'checkpoint_workflow_event_source_catchup',
                audit_id=catchup._checkpoint_id(document,restarted['revision']))
            db.add(AuditLog(id=recovery_id, description='Owner acknowledged unavailable history and requested source rescan',
                metadata_json=registry._json(material), **_fields(document)))
            db.flush()
            attempted = True
            db.commit()
    except registry.SourceRegistrationError:
        raise
    except Exception:
        if not attempted:
            raise registry.SourceRegistrationError('SOURCE_RECOVERY_NOT_APPLIED') from None
    try:
        current = registry.read_delivery_registration(connection_id,registration_id,db_factory=db_factory)
        with db_factory() as db:
            catchup._guard(current,grant)(db)
            if not _prove_receipt(db,current,expected_revision):
                raise ValueError()
            db.commit()
    except Exception:
        return dict(status='effect_unknown',registration_id=registration_id,recovery_id=recovery_id,
            do_not_repeat=True,verification={'effect':'unknown','status':'unverified'})
    return result('recovery_requested')


def prove_current_gap(db, document):
    if 'recovery_gap' not in document:
        return
    gap = document['recovery_gap']
    if (not isinstance(gap,dict) or set(gap) != {'recovery_id','reason','previous_revision','history_unavailable'}
            or type(gap.get('previous_revision')) is not int or gap['previous_revision'] < 1
            or gap['history_unavailable'] is not True
            or not _prove_receipt(db,document,gap['previous_revision'])):
        raise registry.SourceRegistrationError('SOURCE_RECOVERY_RECEIPT_REFUTED')
