"""Explicit legacy-cutover preparation on the existing source and operation ledgers.

The preparation transaction pauses new admission and freezes owner consent,
server cutoff, native target and successor plan. Native deletion/creation and
activation are separate steps; preparation alone never claims an upgrade.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from sqlalchemy import update
from core.models import TaskOperationRecord, AuditLog
import hashlib
import secrets
import uuid
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from core import workflow_event_source_registration as registry
from core import workflow_event_source_renewal as renewal
from core import outbound_operation_claim as operations
from core.workflow_event_source_binding import snapshot, claim
from core.workflow_event_source_receipt import (verify_enrollment_receipt, source_claim,
    source_claim_record_id, claim_source_operation)
from core.workflow_event_source_enrollment import verify_source_subscription, EnrollmentRefused
from core.connection_service import ConnectionService

_SCHEMA = 'workflow.source_contract_upgrade.v1'
_EVENT = 'workflow_event_source_upgrade_prepared'
_ACTION = 'prepare_workflow_event_source_upgrade'
_STAGES = {'delete': 'delete_legacy_workflow_event_source', 'create': 'create_canonical_workflow_event_source'}


def _fail(code='SOURCE_UPGRADE_UNVERIFIED'):
    raise registry.SourceRegistrationError(code)


def _id(document, stage):
    if stage in ('create','create-audit'):
        from core import workflow_event_upgrade_attempts as attempts
        if attempts.attempts(document):
            operation_id=attempts.operation_id(document)
            return operation_id if stage=='create' else str(uuid.uuid5(uuid.NAMESPACE_URL,operation_id+':audit'))
    return str(uuid.uuid5(uuid.NAMESPACE_URL,
        'atom:source-contract-upgrade:' + document['operation_id'] + ':' + stage))


def _stage_authority_matches(grant,intent,status):
    # Dispatch binds the exact original grant. Confirmation performs no new
    # native mutation and may use a restored token for the same frozen actor
    # and raw connection scope; native account/folder is independently read.
    authority=intent['authority']
    return (all(grant[key]==authority[key] for key in ('actor','connection'))
        and (status!=operations.CLAIMED or grant['credential_commitment']==authority['credential_commitment']))


def _hash(document, intent, stage):
    if stage=='create':
        from core.workflow_event_upgrade_attempts import effective
        intent=effective(document,intent)
    identity = document['identity']
    return operations.operation_payload_sha256(workspace_id=identity['workspace_id'],
        tenant_id=identity['tenant_id'], actor_id=identity['user_id'], agent_id=None,
        execution_id=_id(document,stage), actor_kind='user', execution_kind='source_contract_upgrade',
        action=_STAGES[stage], frozen_args={'intent':intent,'stage':stage})


def _legacy_binding(db, document):
    """Derive successor scope without rewriting the original enrollment."""
    from core.workflow_event_source_adapters import adapter_for_document
    adapter=adapter_for_document(document)
    if document.get('provider_binding'):
        return adapter.provider_binding(document['provider_binding'])
    from core.workflow_event_source_ownership import verify_ownership_proof
    return adapter.provider_binding(verify_ownership_proof(db,document)['binding'])


def _verify_legacy_native_owner(document,binding,observed,issuer):
    if document.get('provider_binding'):return
    if (not isinstance(observed,dict)
            or type(observed.get('creatorId')) is not str
            or type(observed.get('applicationId')) is not str
            or observed['creatorId']!=binding['user_id']
            or observed['applicationId']!=issuer['application']['client_id']):
        _fail('SOURCE_OWNERSHIP_REFUTED')


def _claim_legacy_issuer(db,document,grant,adapter):
    if document.get('provider_binding'):return
    from core.workflow_event_source_ownership import verify_ownership_proof,_current_issuer
    proof=verify_ownership_proof(db,document)
    current=_current_issuer(db,document,grant,adapter)
    if current['application']!=proof['issuer']['application']:
        _fail('SOURCE_OWNERSHIP_ISSUER_REFUTED')
    return current


def verify_pending_upgrade(db, document):
    """Claim the frozen intent and both original operation rows, never allocate on replay."""
    try:
        pending = document['pending_contract_upgrade']
        if set(pending) not in ({'intent','claims'},{'intent','claims','creation_attempts'}) or set(pending['claims']) != set(_STAGES): _fail()
        intent = pending['intent']
        fields = {'schema','operation_id','source_operation_id','origin_ciphertext','origin_digest',
                  'cutoff','history_mode','acknowledge_history_gap','authority','plan_document'}
        if (set(intent) != fields or intent['schema'] != _SCHEMA
                or intent['operation_id'] != _id(document,'upgrade')
                or intent['source_operation_id'] != document['operation_id']
                or intent['history_mode'] != 'from_now' or intent['acknowledge_history_gap'] is not True
                or document['enabled'] is not False): _fail()
        renewal._time(intent['cutoff'])
        origin = ConnectionService()._decrypt(intent['origin_ciphertext'])
        if not isinstance(origin,dict) or 'pending_contract_upgrade' in origin or 'current_contract' in origin: _fail()
        expected = dict(origin, enabled=False, pending_contract_upgrade=pending)
        if document != expected or registry._digest(origin) != intent['origin_digest']: _fail()
        if origin.get('enabled') is not True or origin.get('phase') != 'registered': _fail()
        if any(key in origin for key in ('source_options','event_observation_version','event_reservation_version',
                                         'current_transport','pending_transport','pending_lease')): _fail()
        if set(intent['authority']) != {'actor','connection','credential_commitment'}: _fail()
        verify_enrollment_receipt(db,origin)
        # The successor material is independent of the original enrollment.
        plan = intent['plan_document']
        from core.workflow_event_source_adapters import adapter_for_document
        adapter_for_document(document).material(plan)
        if (plan.get('source_options') != {'message_id_type':'immutable'}
                or type(plan.get('event_observation_version')) is not int or plan['event_observation_version'] != 1
                or type(plan.get('event_reservation_version')) is not int or plan['event_reservation_version'] != 1
                or plan['prepared_at'] != intent['cutoff']): _fail()
        if plan.get('provider_binding') != _legacy_binding(db,origin): _fail()
        for key in ('identity','operation_id','source','connection_id','request_digest','event_types','callback_base_url'):
            if plan.get(key) != origin.get(key): _fail()
        _prove_preparation(db,document,intent)
        for stage in _STAGES:
            _inspect_stage(db,document,intent,stage)
        return intent
    except registry.SourceRegistrationError: raise
    except Exception: _fail()


def _outcome(document,native_effect='none'):
    intent=document['pending_contract_upgrade']['intent']
    return dict(status='upgrade_prepared',registration_id=document['operation_id'],
        operation_id=intent['operation_id'],do_not_repeat=True,
        verification={'effect':'committed','status':'verified','native_effect':native_effect})


async def prepare_contract_upgrade(*, actor_id, connection_id, registration_id,
        expected_contract_version, acknowledge_history_gap, history_mode, adapter, db_factory,
        domain=None):
    if (type(expected_contract_version) is not int or expected_contract_version != 0
            or acknowledge_history_gap is not True or history_mode != 'from_now'):
        _fail('SOURCE_UPGRADE_REQUEST_INVALID')
    document=registry.read_delivery_registration(connection_id,registration_id,
        domain=domain,db_factory=db_factory)
    if document['identity']['user_id'] != str(actor_id): _fail('SOURCE_CONNECTION_UNAVAILABLE')
    with db_factory() as db:
        grant=snapshot(db,str(actor_id),connection_id,document['source'])
        claim(db,grant);registry.claim_delivery_registration(db,document)
        if 'pending_contract_upgrade' in document:
            intent=verify_pending_upgrade(db,document)
            deletion_status=_inspect_stage(db,document,intent,'delete')[1]
            db.commit()
            return _outcome(document,'absent' if deletion_status==operations.SUCCEEDED else
                'none' if deletion_status==operations.CLAIMED else 'unknown')
        verify_enrollment_receipt(db,document,adapter=adapter)
        binding=_legacy_binding(db,document)
        issuer=_claim_legacy_issuer(db,document,grant,adapter)
        db.commit()
    if (document.get('enabled') is not True or document.get('phase') != 'registered'
            or any(k in document for k in ('source_options','event_observation_version','event_reservation_version',
                'current_transport','pending_transport','pending_lease','current_contract'))): _fail('SOURCE_UPGRADE_NOT_AVAILABLE')
    private=grant['credentials']
    try:
        actual=adapter.provider_binding(await adapter.resolve_delta_binding(private))
        if actual != binding: _fail('SOURCE_PROVIDER_BINDING_REFUTED')
        observed=await adapter.read(document['provider_subscription_id'],private)
        _verify_legacy_native_owner(document,binding,observed,issuer)
        if verify_source_subscription(adapter,document,{'subscription_id':document['provider_subscription_id']},observed,db_factory) is not True:
            _fail('SOURCE_UPGRADE_NATIVE_UNVERIFIED')
    except registry.SourceRegistrationError: raise
    except Exception: _fail('SOURCE_UPGRADE_NATIVE_UNVERIFIED')
    # The cutoff is selected only after claiming current authority and source
    # inside the transaction that serializes with callback reservation.
    with db_factory() as db:
        claim(db,grant);registry.claim_delivery_registration(db,document)
        if _legacy_binding(db,document)!=binding: _fail('SOURCE_PROVIDER_BINDING_REFUTED')
        _claim_legacy_issuer(db,document,grant,adapter)
        cutoff=datetime.now(timezone.utc).isoformat()
        service=ConnectionService();secret=secrets.token_urlsafe(32)
        plan=dict(document,provider_binding=binding,source_options={'message_id_type':'immutable'},event_observation_version=1,
                  event_reservation_version=1,prepared_at=cutoff,lifecycle_events=list(adapter.lifecycle_events))
        url=urlsplit(document['callback_base_url'])
        plan.update(receiver_state_ciphertext=service._encrypt({'client_state':secret}),
            receiver_state_digest=hashlib.sha256(secret.encode()).hexdigest(),
            callback_url=urlunsplit((url.scheme,url.netloc,url.path,urlencode(parse_qsl(url.query)+[
                ('registration',registration_id),('delivery',_id(document,'upgrade'))]),'')))
        intent=dict(schema=_SCHEMA,operation_id=_id(document,'upgrade'),source_operation_id=registration_id,
            origin_ciphertext=service._encrypt(document),origin_digest=registry._digest(document),cutoff=cutoff,
            history_mode='from_now',acknowledge_history_gap=True,plan_document=plan,
            authority={key:grant[key] for key in ('actor','connection','credential_commitment')})
        claims={}
        for stage,action in _STAGES.items():
            row=operations.allocate_generic_operation_record(db,workspace_id=document['identity']['workspace_id'],
                tenant_id=document['identity']['tenant_id'],operation_id=_id(document,stage),action=action,
                payload_hash=_hash(document,intent,stage),execution_id=_id(document,stage))
            claims[stage]=source_claim(row)
        after=dict(document,enabled=False,pending_contract_upgrade={'intent':intent,'claims':claims})
        renewal._write(db,document,after,_EVENT,_ACTION)
        db.flush();verify_pending_upgrade(db,after);db.commit()
    current=registry.read_delivery_registration(connection_id,registration_id,
        domain=registry.document_domain(document),db_factory=db_factory)
    with db_factory() as db:
        claim(db,grant);registry.claim_delivery_registration(db,current);verify_pending_upgrade(db,current);db.commit()
    return _outcome(current)


def _deleted_receipt(document,intent):
    return dict(operation_id=_id(document,'delete'),source_operation_id=document['operation_id'],
        subscription_id=document['provider_subscription_id'],native_state='missing',
        origin_digest=intent['origin_digest'],cutoff=intent['cutoff'])


def _audit_fields(document,event_type,action):
    return dict(event_type=event_type,action=action,
        user_id=document['identity']['user_id'],tenant_id=document['identity']['tenant_id'],
        workspace_id=document['identity']['workspace_id'],resource=document['connection_id'],
        success=True,security_level='INFO',threat_level='NONE')


def _deletion_audit_fields(document):
    return _audit_fields(document,'workflow_event_source_upgrade_deleted',_STAGES['delete'])


def _prove_deletion_audit(db,document,intent):
    record=db.get(AuditLog,_id(document,'delete-audit'))
    fields=_deletion_audit_fields(document)
    metadata=registry.audit_metadata(document,{'receipt_digest':registry._digest(_deleted_receipt(document,intent))})
    if (record is None or any(type(getattr(record,k)) is not type(v) or getattr(record,k)!=v for k,v in fields.items())
            or json.loads(record.metadata_json)!=metadata): _fail('SOURCE_UPGRADE_DELETION_UNVERIFIED')
    changed=db.execute(update(AuditLog).where(AuditLog.id==record.id,AuditLog.metadata_json==record.metadata_json,
        *(getattr(AuditLog,k)==v for k,v in fields.items())).values(metadata_json=AuditLog.metadata_json)
        .execution_options(synchronize_session=False))
    if changed.rowcount!=1: _fail('SOURCE_UPGRADE_DELETION_UNVERIFIED')


def _inspect_stage(db,document,intent,stage):
    action=_STAGES[stage]
    from core import workflow_event_upgrade_attempts as attempts
    if stage=='create':attempts.verify(db,document,intent)
    stage_claim=attempts.current_claim(document) if stage=='create' else document['pending_contract_upgrade']['claims'][stage]
    record_id=source_claim_record_id(stage_claim,
        _id(document,stage),action,_hash(document,intent,stage))
    row=db.get(TaskOperationRecord,record_id)
    allowed=(operations.CLAIMED,operations.DISPATCHING,operations.UNCERTAIN_EFFECT,operations.SUCCEEDED)
    if stage=='create': allowed=allowed+(operations.FAILED_BEFORE_EFFECT,)
    if row is None or row.status not in allowed: _fail('SOURCE_UPGRADE_STAGE_UNVERIFIED')
    receipt=None
    if row.status==operations.SUCCEEDED:
        if stage=='delete':
            receipt=_deleted_receipt(document,intent)
            _prove_deletion_audit(db,document,intent)
        else:
            subscription_id=row.result_json.get('subscription_id') if isinstance(row.result_json,dict) else None
            if type(subscription_id) is not str or not subscription_id: _fail()
            receipt=_created_receipt(document,intent,subscription_id)
            _prove_creation_audit(db,document,intent,receipt)
    if stage=='create' and row.status!=operations.CLAIMED:
        previous=db.get(TaskOperationRecord,document['pending_contract_upgrade']['claims']['delete']['record_id'])
        if previous is None or previous.status!=operations.SUCCEEDED: _fail()
    claim_source_operation(db,document['identity'],_id(document,stage),action,
        _hash(document,intent,stage),row.status,receipt,record_id)
    return record_id,row.status


@contextmanager
def _stage_factory(document,grant,stage,expected,db_factory):
    with db_factory() as db:
        claim(db,grant)
        intent=verify_pending_upgrade(db,document)
        registry.claim_delivery_registration(db,document)
        if _inspect_stage(db,document,intent,stage)[1]!=expected: _fail('SOURCE_UPGRADE_STAGE_CHANGED')
        from core.workflow_event_source_adapters import adapter_for_document
        _claim_legacy_issuer(db,document,grant,adapter_for_document(document))
        yield db


def _deletion_outcome(document,status,native_effect):
    return dict(status=status,registration_id=document['operation_id'],
        operation_id=_id(document,'upgrade'),delete_operation_id=_id(document,'delete'),do_not_repeat=True,
        verification={'effect':'committed' if status=='legacy_absence_verified' else 'unknown',
                      'status':'verified' if status=='legacy_absence_verified' else 'unverified',
                      'native_effect':native_effect})


async def reconcile_legacy_deletion(*,actor_id,connection_id,registration_id,adapter,db_factory,
        domain=None):
    """At most one DELETE; interrupted dispatches reconcile by exact GET only.

    This is an internal continuation of persisted consent, not another public
    mutation endpoint. It does not create or activate the successor.
    """
    document=registry.read_delivery_registration(connection_id,registration_id,
        domain=domain,db_factory=db_factory)
    if document['identity']['user_id']!=str(actor_id): _fail('SOURCE_CONNECTION_UNAVAILABLE')
    with db_factory() as db:
        grant=snapshot(db,str(actor_id),connection_id,document['source'])
        claim(db,grant);registry.claim_delivery_registration(db,document)
        intent=verify_pending_upgrade(db,document)
        record_id,status=_inspect_stage(db,document,intent,'delete')
        if not _stage_authority_matches(grant,intent,status): _fail('SOURCE_AUTHORITY_CHANGED')
        expected_binding=adapter.provider_binding(intent['plan_document']['provider_binding'])
        issuer=_claim_legacy_issuer(db,document,grant,adapter)
        db.commit()
    private=grant['credentials']
    try:
        actual=adapter.provider_binding(await adapter.resolve_delta_binding(private))
        if actual!=expected_binding: _fail('SOURCE_PROVIDER_BINDING_REFUTED')
        native_state=await adapter.inspect_subscription(document['provider_subscription_id'],private)
    except registry.SourceRegistrationError: raise
    except Exception:
        return _deletion_outcome(document,'delete_confirmation_pending','unknown')
    if native_state!='missing':
        if status!=operations.CLAIMED or native_state!='present':
            return _deletion_outcome(document,'delete_confirmation_pending','unknown')
        # Presence alone is insufficient: bind resource, callback and the full
        # native lease before the one allowed destructive transport call.
        observed=await adapter.read(document['provider_subscription_id'],private)
        _verify_legacy_native_owner(document,expected_binding,observed,issuer)
        if verify_source_subscription(adapter,document,{'subscription_id':document['provider_subscription_id']},observed,db_factory) is not True:
            _fail('SOURCE_UPGRADE_NATIVE_UNVERIFIED')
        if not operations.mark_status(record_id,operations.DISPATCHING,expected_status=status,
                expected_payload_sha256=_hash(document,intent,'delete'),
                db_factory=lambda:_stage_factory(document,grant,'delete',status,db_factory)):
            return _deletion_outcome(document,'delete_confirmation_pending','unknown')
        status=operations.DISPATCHING
        try:
            await adapter.service.delete_subscription(private['access_token'],document['provider_subscription_id'])
        except Exception:
            pass  # Lost confirmation is resolved only by the exact read below.
        try:
            native_state=await adapter.inspect_subscription(document['provider_subscription_id'],private)
        except Exception:
            native_state='unavailable'
    if native_state!='missing':
        if status==operations.DISPATCHING:
            operations.mark_status(record_id,operations.UNCERTAIN_EFFECT,expected_status=status,
                expected_payload_sha256=_hash(document,intent,'delete'),
                db_factory=lambda:_stage_factory(document,grant,'delete',status,db_factory))
        return _deletion_outcome(document,'delete_confirmation_pending','unknown')
    if status!=operations.SUCCEEDED:
        def effect(db):
            db.add(AuditLog(id=_id(document,'delete-audit'),description='Exact legacy subscription absence confirmed',
                metadata_json=registry._json(registry.audit_metadata(document,{'receipt_digest':registry._digest(_deleted_receipt(document,intent))})),
                **_deletion_audit_fields(document)))
        if not operations.mark_status(record_id,operations.SUCCEEDED,expected_status=status,
                expected_payload_sha256=_hash(document,intent,'delete'),result=_deleted_receipt(document,intent),
                db_factory=lambda:_stage_factory(document,grant,'delete',status,db_factory),transition_effect=effect):
            return _deletion_outcome(document,'delete_confirmation_pending','unknown')
    try:
        current=registry.read_delivery_registration(connection_id,registration_id,
            domain=registry.document_domain(document),db_factory=db_factory)
        with db_factory() as db:
            claim(db,grant);registry.claim_delivery_registration(db,current)
            verify_pending_upgrade(db,current);_prove_deletion_audit(db,current,intent);db.commit()
    except Exception:
        return _deletion_outcome(document,'delete_confirmation_pending','unknown')
    return _deletion_outcome(document,'legacy_absence_verified','absent')


def _claim_audit(db,rows,fields,metadata):
    matches=[row for row in rows if all(type(getattr(row,k)) is type(v) and getattr(row,k)==v for k,v in fields.items())
             and json.loads(row.metadata_json)==metadata]
    if len(matches)!=1: _fail('SOURCE_UPGRADE_AUDIT_UNVERIFIED')
    row=matches[0]
    changed=db.execute(update(AuditLog).where(AuditLog.id==row.id,AuditLog.metadata_json==row.metadata_json,
        *(getattr(AuditLog,k)==v for k,v in fields.items())).values(metadata_json=AuditLog.metadata_json)
        .execution_options(synchronize_session=False))
    if changed.rowcount!=1: _fail('SOURCE_UPGRADE_AUDIT_UNVERIFIED')


def _prove_preparation(db,document,intent):
    from core.workflow_event_upgrade_attempts import original_document
    document=original_document(document)
    fields=_audit_fields(document,_EVENT,_ACTION)
    metadata=registry.audit_metadata(document,dict(operation_id=document['operation_id'],source=document['source'],
        request_digest=document['request_digest'],result_digest=registry._digest(document)))
    rows=db.query(AuditLog).filter(AuditLog.event_type==_EVENT,
        AuditLog.resource==document['connection_id']).all()
    _claim_audit(db,rows,fields,metadata)


def _created_receipt(document,intent,subscription_id):
    from core.workflow_event_upgrade_attempts import effective
    intent=effective(document,intent)
    return dict(operation_id=_id(document,'create'),source_operation_id=document['operation_id'],
        subscription_id=subscription_id,plan_digest=registry._digest(intent['plan_document']),
        origin_digest=intent['origin_digest'],cutoff=intent['cutoff'])


def _creation_fields(document):
    return _audit_fields(document,'workflow_event_source_upgrade_created',_STAGES['create'])


def _prove_creation_audit(db,document,intent,receipt):
    row=db.get(AuditLog,_id(document,'create-audit'))
    _claim_audit(db,[row] if row else [],_creation_fields(document),
        registry.audit_metadata(document,{'receipt_digest':registry._digest(receipt)}))


def verify_current_contract(db,document):
    """Join the unchanged legacy enrollment to the separate canonical receipt."""
    try:
        holder=document['current_contract']
        if set(holder) not in ({'intent','claims','subscription_id','receipt_digest'},{'intent','claims','subscription_id','receipt_digest','creation_attempts'}): _fail()
        intent=holder['intent'];origin=ConnectionService()._decrypt(intent['origin_ciphertext'])
        pending=dict(origin,enabled=False,pending_contract_upgrade={k:v for k,v in holder.items() if k not in ('subscription_id','receipt_digest')})
        verify_pending_upgrade(db,pending)
        for stage in _STAGES:
            if _inspect_stage(db,pending,intent,stage)[1]!=operations.SUCCEEDED: _fail()
        receipt=_created_receipt(pending,intent,holder['subscription_id'])
        if holder['receipt_digest']!=registry._digest(receipt): _fail()
        _prove_creation_audit(db,pending,intent,receipt)
        from core.workflow_event_source_transport import _PLAN
        from core.workflow_event_upgrade_attempts import effective
        if (document.get('phase')!='registered' or document['provider_subscription_id']!=holder['subscription_id']
                or document.get('provider_receipt_digest')!=registry._digest(receipt)
                or any(document.get(k)!=effective(document,intent)['plan_document'].get(k) for k in _PLAN)):
            _fail('SOURCE_UPGRADE_CONTRACT_REFUTED')
        return receipt
    except registry.SourceRegistrationError: raise
    except Exception: _fail('SOURCE_UPGRADE_CONTRACT_UNVERIFIED')


def _activate_contract(document,intent,subscription_id):
    def effect(db):
        receipt=_created_receipt(document,intent,subscription_id)
        db.add(AuditLog(id=_id(document,'create-audit'),description='Canonical native subscription verified',
            metadata_json=registry._json(registry.audit_metadata(document,{'receipt_digest':registry._digest(receipt)})),**_creation_fields(document)))
        db.flush()
        holder=dict(document['pending_contract_upgrade'],subscription_id=subscription_id,
                    receipt_digest=registry._digest(receipt))
        from core.workflow_event_upgrade_attempts import effective
        after=dict(effective(document,intent)['plan_document'],provider_subscription_id=subscription_id,
            provider_receipt_digest=registry._digest(receipt),enabled=True,current_contract=holder)
        after.pop('current_lease',None)
        after.pop('pending_lease',None)
        after.pop('pending_lease_claim',None)
        renewal._write(db,document,after,'workflow_event_source_upgrade_activated','upgrade_workflow_event_source')
    return effect


def _creation_outcome(document,status,effect):
    return dict(status=status,registration_id=document['operation_id'],operation_id=_id(document,'upgrade'),
        create_operation_id=_id(document,'create'),do_not_repeat=status not in ('registered','already_applied'),
        verification={'effect':effect,'status':'verified' if status in ('registered','already_applied') else 'unverified'})


async def reconcile_canonical_creation(*,actor_id,connection_id,registration_id,adapter,db_factory,
        observed_subscription_id=None,observed_state=None,domain=None):
    """Create at most once; uncertain POSTs need authenticated callback/GET proof."""
    document=registry.read_delivery_registration(connection_id,registration_id,
        domain=domain,db_factory=db_factory)
    if document['identity']['user_id']!=str(actor_id): _fail('SOURCE_CONNECTION_UNAVAILABLE')
    with db_factory() as db:
        grant=snapshot(db,str(actor_id),connection_id,document['source'])
        claim(db,grant);registry.claim_delivery_registration(db,document)
        if 'current_contract' in document:
            verify_current_contract(db,document)
            expected_binding=adapter.provider_binding(document['provider_binding'])
            db.commit();replay=True
        else:
            intent=verify_pending_upgrade(db,document)
            if _inspect_stage(db,document,intent,'delete')[1]!=operations.SUCCEEDED:
                _fail('SOURCE_UPGRADE_DELETION_UNVERIFIED')
            record_id,status=_inspect_stage(db,document,intent,'create')
            from core.workflow_event_upgrade_attempts import effective
            intent=effective(document,intent)
            if not _stage_authority_matches(grant,intent,status): _fail('SOURCE_AUTHORITY_CHANGED')
            expected_binding=adapter.provider_binding(intent['plan_document']['provider_binding'])
            _claim_legacy_issuer(db,document,grant,adapter)
            db.commit();replay=False
    if not replay and status==operations.FAILED_BEFORE_EFFECT:
        return _creation_outcome(document,'not_applied','none')
    private=grant['credentials']
    try:
        binding=adapter.provider_binding(await adapter.resolve_delta_binding(private))
        if binding!=expected_binding: _fail('SOURCE_PROVIDER_BINDING_REFUTED')
    except registry.SourceRegistrationError: raise
    except Exception: return _creation_outcome(document,'effect_unknown','unknown')
    if replay:
        observed=await adapter.read(document['provider_subscription_id'],private)
        if verify_source_subscription(adapter,document,{'subscription_id':document['provider_subscription_id']},observed,db_factory) is not True:
            return _creation_outcome(document,'committed_unverified','committed')
        with db_factory() as db:
            claim(db,grant);registry.claim_delivery_registration(db,document);verify_current_contract(db,document);db.commit()
        return _creation_outcome(document,'already_applied','committed')
    subscription_id=observed_subscription_id
    if status==operations.CLAIMED:
        if observed_subscription_id is not None: return _creation_outcome(document,'effect_unknown','unknown')
        # Re-prove absence immediately before new native creation. Outages,
        # authentication failures or an externally restored legacy target refuse.
        if await adapter.inspect_subscription(document['provider_subscription_id'],private)!='missing':
            _fail('SOURCE_UPGRADE_DELETION_UNVERIFIED')
        if renewal._time(adapter.material(intent['plan_document'])['expires_at'])<=datetime.now(timezone.utc):
            _fail('SOURCE_UPGRADE_PLAN_EXPIRED')
        secret=ConnectionService()._decrypt(intent['plan_document']['receiver_state_ciphertext']).get('client_state')
        if not registry.receiver_state_matches(intent['plan_document'],secret): _fail()
        if not operations.mark_status(record_id,operations.DISPATCHING,expected_status=status,
                expected_payload_sha256=_hash(document,intent,'create'),
                db_factory=lambda:_stage_factory(document,grant,'create',status,db_factory)):
            return _creation_outcome(document,'effect_unknown','unknown')
        status=operations.DISPATCHING
        try:
            created=await adapter.create(intent['plan_document'],private,secret)
            subscription_id=created.get('subscription_id') if isinstance(created,dict) else None
            if type(subscription_id) is not str or not subscription_id: raise ValueError()
        except EnrollmentRefused:
            saved=operations.mark_status(record_id,operations.FAILED_BEFORE_EFFECT,expected_status=status,
                expected_payload_sha256=_hash(document,intent,'create'),
                db_factory=lambda:_stage_factory(document,grant,'create',status,db_factory))
            return _creation_outcome(document,'not_applied' if saved else 'effect_unknown','none' if saved else 'unknown')
        except Exception:
            operations.mark_status(record_id,operations.UNCERTAIN_EFFECT,expected_status=status,
                expected_payload_sha256=_hash(document,intent,'create'),
                db_factory=lambda:_stage_factory(document,grant,'create',status,db_factory))
            return _creation_outcome(document,'effect_unknown','unknown')
    elif (type(subscription_id) is not str or not subscription_id
            or not registry.receiver_state_matches(intent['plan_document'],observed_state)):
        return _creation_outcome(document,'effect_unknown','unknown')
    try:
        observed=await adapter.read(subscription_id,private)
        if adapter.verify(intent['plan_document'],{'subscription_id':subscription_id},observed) is not True:
            return _creation_outcome(document,'committed_unverified','committed')
        saved=operations.mark_status(record_id,operations.SUCCEEDED,expected_status=status,
            expected_payload_sha256=_hash(document,intent,'create'),result=_created_receipt(document,intent,subscription_id),
            db_factory=lambda:_stage_factory(document,grant,'create',status,db_factory),
            transition_effect=_activate_contract(document,intent,subscription_id))
        if not saved: return _creation_outcome(document,'committed_unverified','committed')
        current=registry.read_delivery_registration(connection_id,registration_id,
            domain=registry.document_domain(document),db_factory=db_factory)
        with db_factory() as db:
            claim(db,grant);registry.claim_delivery_registration(db,current);verify_current_contract(db,current);db.commit()
        return _creation_outcome(current,'registered','committed')
    except Exception:
        return _creation_outcome(document,'committed_unverified','committed')


def contract_epoch(document):
    """Local projection of an already-verified source's canonical epoch.

    The caller must claim the source and its enrollment/transport receipts in
    its transaction before using this projection to authorize any effect.
    """
    try:
        epoch=document
        if 'current_transport' in document or 'enrollment_origin' in document:
            # Later transport proof owns the immutable origin, not incidental
            # copies of a prior contract on the latest delivery document.
            from core.workflow_event_source_transport import _validate_intent
            epoch=_validate_intent(document,document['current_transport']['intent'])
        return epoch if 'current_contract' in epoch else None
    except Exception: _fail('SOURCE_UPGRADE_CUTOFF_UNVERIFIED')


def is_historical_observation(document,occurred_at):
    """Shared callback/catch-up projection; no legacy timestamp inference."""
    try:
        epoch=contract_epoch(document)
        if epoch is None:return False
        cutoff=renewal._time(epoch['current_contract']['intent']['cutoff'])
        return renewal._time(occurred_at)<cutoff
    except Exception: _fail('SOURCE_UPGRADE_CUTOFF_UNVERIFIED')


async def upgrade_source_contract(**kwargs):
    """One public consent path, reusing the same bounded internal stage calls."""
    actor_id=kwargs['actor_id'];connection_id=kwargs['connection_id'];registration_id=kwargs['registration_id']
    adapter=kwargs['adapter'];factory=kwargs['db_factory'];domain=kwargs.get('domain')
    document=registry.read_delivery_registration(connection_id,registration_id,
        domain=domain,db_factory=factory)
    common=dict(actor_id=actor_id,connection_id=connection_id,registration_id=registration_id,
                adapter=adapter,db_factory=factory,domain=domain)
    if 'current_contract' in document:
        return await reconcile_canonical_creation(**common)
    await prepare_contract_upgrade(**kwargs)
    document=registry.read_delivery_registration(connection_id,registration_id,
        domain=registry.document_domain(document),db_factory=factory)
    with factory() as db:
        intent=verify_pending_upgrade(db,document)
        create_status=_inspect_stage(db,document,intent,'create')[1];db.commit()
    if create_status==operations.FAILED_BEFORE_EFFECT:
        from core.workflow_event_upgrade_attempts import replan_if_needed
        document=await replan_if_needed(**common)
        with factory() as db:
            intent=verify_pending_upgrade(db,document)
            unchanged=_inspect_stage(db,document,intent,'create')[1]==operations.FAILED_BEFORE_EFFECT;db.commit()
        if unchanged:return _creation_outcome(document,'not_applied','none')
    deleted=await reconcile_legacy_deletion(**common)
    if deleted['status']!='legacy_absence_verified': return deleted
    from core.workflow_event_upgrade_attempts import replan_if_needed
    await replan_if_needed(**common)
    return await reconcile_canonical_creation(**common)


async def resume_source_upgrade_once(connection_id,registration_id,adapter,*,db_factory,
                                     domain=None):
    """Resume persisted consent on the existing bounded maintenance lane.

    An uncertain create without a native identity stays SQL-only until a
    signed callback supplies its identity; it never consumes another POST.
    """
    document=registry.read_delivery_registration(connection_id,registration_id,
        domain=domain,db_factory=db_factory)
    if 'pending_contract_upgrade' not in document: return {'pending':False,'status':'not_pending'}
    actor_id=document['identity']['user_id']
    with db_factory() as db:
        actor,identity,connection=registry._authority(db,actor_id,connection_id,document['source'])
        registry._claim(db,actor,connection);registry.claim_delivery_registration(db,document)
        intent=verify_pending_upgrade(db,document)
        if identity!=document['identity'] or actor!=intent['authority']['actor'] or connection!=intent['authority']['connection']:
            _fail('SOURCE_AUTHORITY_CHANGED')
        create_status=_inspect_stage(db,document,intent,'create')[1];db.commit()
    if create_status in (operations.DISPATCHING,operations.UNCERTAIN_EFFECT):
        return {'pending':True,'status':'confirmation_pending'}
    common=dict(actor_id=actor_id,connection_id=connection_id,registration_id=registration_id,adapter=adapter,db_factory=db_factory)
    if create_status==operations.FAILED_BEFORE_EFFECT:
        from core.workflow_event_upgrade_attempts import replan_if_needed
        document=await replan_if_needed(**common)
        with db_factory() as db:
            intent=verify_pending_upgrade(db,document)
            unchanged=_inspect_stage(db,document,intent,'create')[1]==operations.FAILED_BEFORE_EFFECT;db.commit()
        if unchanged:return {'pending':True,'status':'not_applied'}
    deleted=await reconcile_legacy_deletion(**common)
    if deleted['status']!='legacy_absence_verified': return {'pending':True,'status':deleted['status']}
    from core.workflow_event_upgrade_attempts import replan_if_needed
    await replan_if_needed(**common)
    created=await reconcile_canonical_creation(**common)
    return {'pending':created['status'] not in ('registered','already_applied'),'status':created['status']}
