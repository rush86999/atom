"""Explicit legacy-cutover preparation on the existing source and operation ledgers.

The preparation transaction pauses new admission and freezes owner consent,
server cutoff, native target and successor plan. Native deletion/creation and
activation are separate steps; preparation alone never claims an upgrade.
"""
from datetime import datetime, timezone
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
from core.workflow_event_source_enrollment import verify_source_subscription
from core.connection_service import ConnectionService

_SCHEMA = 'workflow.source_contract_upgrade.v1'
_EVENT = 'workflow_event_source_upgrade_prepared'
_ACTION = 'prepare_workflow_event_source_upgrade'
_STAGES = {'delete': 'delete_legacy_workflow_event_source', 'create': 'create_canonical_workflow_event_source'}


def _fail(code='SOURCE_UPGRADE_UNVERIFIED'):
    raise registry.SourceRegistrationError(code)


def _id(document, stage):
    return str(uuid.uuid5(uuid.NAMESPACE_URL,
        'atom:source-contract-upgrade:' + document['operation_id'] + ':' + stage))


def _hash(document, intent, stage):
    identity = document['identity']
    return operations.operation_payload_sha256(workspace_id=identity['workspace_id'],
        tenant_id=identity['tenant_id'], actor_id=identity['user_id'], agent_id=None,
        execution_id=_id(document,stage), actor_kind='user', execution_kind='source_contract_upgrade',
        action=_STAGES[stage], frozen_args={'intent':intent,'stage':stage})


def verify_pending_upgrade(db, document):
    """Claim the frozen intent and both original operation rows, never allocate on replay."""
    try:
        pending = document['pending_contract_upgrade']
        if set(pending) != {'intent','claims'} or set(pending['claims']) != set(_STAGES): _fail()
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
        from core.workflow_event_source_adapters import source_adapter
        source_adapter(document['source']).material(plan)
        if (plan.get('source_options') != {'message_id_type':'immutable'}
                or type(plan.get('event_observation_version')) is not int or plan['event_observation_version'] != 1
                or type(plan.get('event_reservation_version')) is not int or plan['event_reservation_version'] != 1
                or plan['prepared_at'] != intent['cutoff']): _fail()
        for key in ('identity','operation_id','source','connection_id','request_digest','provider_binding','event_types','callback_base_url'):
            if plan.get(key) != origin.get(key): _fail()
        for stage,action in _STAGES.items():
            record_id=source_claim_record_id(pending['claims'][stage],_id(document,stage),action,_hash(document,intent,stage))
            claim_source_operation(db,document['identity'],_id(document,stage),action,
                _hash(document,intent,stage),operations.CLAIMED,None,record_id)
        return intent
    except registry.SourceRegistrationError: raise
    except Exception: _fail()


def _outcome(document):
    intent=document['pending_contract_upgrade']['intent']
    return dict(status='upgrade_prepared',registration_id=document['operation_id'],
        operation_id=intent['operation_id'],do_not_repeat=True,
        verification={'effect':'committed','status':'verified','native_effect':'none'})


async def prepare_contract_upgrade(*, actor_id, connection_id, registration_id,
        expected_contract_version, acknowledge_history_gap, history_mode, adapter, db_factory):
    if (type(expected_contract_version) is not int or expected_contract_version != 0
            or acknowledge_history_gap is not True or history_mode != 'from_now'):
        _fail('SOURCE_UPGRADE_REQUEST_INVALID')
    document=registry.read_delivery_registration(connection_id,registration_id,db_factory=db_factory)
    if document['identity']['user_id'] != str(actor_id): _fail('SOURCE_CONNECTION_UNAVAILABLE')
    with db_factory() as db:
        grant=snapshot(db,str(actor_id),connection_id,document['source'])
        claim(db,grant);registry.claim_delivery_registration(db,document)
        if 'pending_contract_upgrade' in document:
            verify_pending_upgrade(db,document);db.commit();return _outcome(document)
        verify_enrollment_receipt(db,document,adapter=adapter);db.commit()
    if (document.get('enabled') is not True or document.get('phase') != 'registered'
            or any(k in document for k in ('source_options','event_observation_version','event_reservation_version',
                'current_transport','pending_transport','pending_lease','current_contract'))
            or not document.get('provider_binding')): _fail('SOURCE_UPGRADE_NOT_AVAILABLE')
    private=grant['credentials']
    try:
        actual=adapter.provider_binding(await adapter.resolve_delta_binding(private))
        if actual != adapter.provider_binding(document['provider_binding']): _fail('SOURCE_PROVIDER_BINDING_REFUTED')
        observed=await adapter.read(document['provider_subscription_id'],private)
        if verify_source_subscription(adapter,document,{'subscription_id':document['provider_subscription_id']},observed,db_factory) is not True:
            _fail('SOURCE_UPGRADE_NATIVE_UNVERIFIED')
    except registry.SourceRegistrationError: raise
    except Exception: _fail('SOURCE_UPGRADE_NATIVE_UNVERIFIED')
    # The cutoff is selected only after claiming current authority and source
    # inside the transaction that serializes with callback reservation.
    with db_factory() as db:
        claim(db,grant);registry.claim_delivery_registration(db,document)
        cutoff=datetime.now(timezone.utc).isoformat()
        service=ConnectionService();secret=secrets.token_urlsafe(32)
        plan=dict(document,source_options={'message_id_type':'immutable'},event_observation_version=1,
                  event_reservation_version=1,prepared_at=cutoff,lifecycle_events=['reauthorizationRequired','subscriptionRemoved','missed'])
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
    current=registry.read_delivery_registration(connection_id,registration_id,db_factory=db_factory)
    with db_factory() as db:
        claim(db,grant);registry.claim_delivery_registration(db,current);verify_pending_upgrade(db,current);db.commit()
    return _outcome(current)
