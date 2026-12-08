"""Owner-requested legacy binding proof on existing source/operation/audit ledgers.

Native reads only. The original enrollment and legacy callback contract remain
unchanged; destructive upgrade requires a separate later consent transaction.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import uuid
from core import workflow_event_source_registration as registry
from core import workflow_event_source_renewal as renewal
from core import workflow_event_source_upgrade as upgrade
from core import outbound_operation_claim as operations
from core.connection_service import ConnectionService
from core.models import TaskOperationRecord, AuditLog
from sqlalchemy.exc import IntegrityError
from core.workflow_event_source_binding import snapshot, claim
from core.workflow_event_source_receipt import (verify_enrollment_receipt,
    claim_source_operation, source_claim, source_claim_record_id)
from core.workflow_event_source_enrollment import verify_source_subscription

_SLOT='legacy_upgrade_ownership'
_SCHEMA='workflow.legacy_ownership.v1'
_ACTION='verify_legacy_workflow_event_source_ownership'
_EVENT='workflow_event_source_ownership_verified'
_REFRESH='refresh_connection_credentials'
_STABLE=('identity','operation_id','request_digest','connection_id','source','event_types',
    'prepared_at','callback_base_url','callback_url','receiver_state_ciphertext',
    'receiver_state_digest','provider_subscription_id')


def _fail(code='SOURCE_OWNERSHIP_UNVERIFIED'):
    raise registry.SourceRegistrationError(code)


def _base(document):
    return {key:value for key,value in document.items() if key!=_SLOT}


def _id(document,authority,origin_digest):
    return str(uuid.uuid5(uuid.NAMESPACE_URL,'atom:legacy-source-ownership:'+registry._digest({
        'source':document['operation_id'],'grant':authority['credential_commitment'],'origin':origin_digest})))


def _hash(document,intent):
    identity=document['identity']
    return operations.operation_payload_sha256(workspace_id=identity['workspace_id'],tenant_id=identity['tenant_id'],
        actor_id=identity['user_id'],agent_id=None,execution_id=intent['operation_id'],actor_kind='user',
        execution_kind='source_ownership',action=_ACTION,frozen_args={'intent':intent})


def _receipt(intent):
    return dict(operation_id=intent['operation_id'],source_operation_id=intent['source_operation_id'],proof_digest=registry._digest(intent))


def _issuer_fields(document):
    return upgrade._audit_fields(document,'connection_credential_refreshed',_REFRESH)


def _claim_issuer(db,document,witness):
    if not isinstance(witness,dict) or set(witness)!={'application','claim','receipt','audit_id'}:_fail()
    app=witness['application'];receipt=witness['receipt'];record=witness['claim']
    if (not isinstance(app,dict) or set(app)!={'provider','client_id','token_url'}
            or not all(type(v) is str and v.strip() for v in app.values())
            or not isinstance(receipt,dict) or set(receipt)!={'connection_id','result_digest','expires_at'}
            or receipt['connection_id']!=document['connection_id']
            or not all(type(v) is str and v for v in receipt.values())):_fail()
    renewal._time(receipt['expires_at'])
    record_id=source_claim_record_id(record,record['operation_id'],_REFRESH,record['payload_sha256'])
    claim_source_operation(db,document['identity'],record['operation_id'],_REFRESH,record['payload_sha256'],operations.SUCCEEDED,receipt,record_id)
    metadata=dict(operation_id=record['operation_id'],provider=app['provider'],result_digest=receipt['result_digest'])
    rows=db.query(AuditLog).filter_by(event_type='connection_credential_refreshed',resource=document['connection_id']).all()
    fields=_issuer_fields(document)
    matching=[r for r in rows if all(type(getattr(r,k)) is type(v) and getattr(r,k)==v for k,v in fields.items())
        and json.loads(r.metadata_json)==metadata]
    if len(matching)!=1 or matching[0].id!=witness['audit_id']:_fail()
    upgrade._claim_audit(db,rows,fields,metadata)


def _current_issuer(db,document,grant,adapter):
    @contextmanager
    def same_session():yield db
    identity=document['identity'];service=ConnectionService()
    app=service.get_scoped_oauth_application(user_id=identity['user_id'],tenant_id=identity['tenant_id'],workspace_id=identity['workspace_id'],
        connection_id=document['connection_id'],integration_id=document['source'],provider=adapter.oauth_provider,
        expected_encrypted_credentials=grant['encrypted_credentials'],db_factory=same_session)
    if app is None:_fail('SOURCE_OWNERSHIP_ISSUER_UNAVAILABLE')
    marker=grant['credentials'].get('_oauth_application')
    row=db.get(TaskOperationRecord,marker['record_id'])
    receipt=operations.strict_json_roundtrip(row.result_json)
    fields=_issuer_fields(document);metadata=dict(operation_id=marker['operation_id'],provider=adapter.oauth_provider,result_digest=receipt['result_digest'])
    rows=db.query(AuditLog).filter_by(event_type='connection_credential_refreshed',resource=document['connection_id']).all()
    matching=[r for r in rows if all(type(getattr(r,k)) is type(v) and getattr(r,k)==v for k,v in fields.items()) and json.loads(r.metadata_json)==metadata]
    if len(matching)!=1:_fail()
    witness=dict(application=app,claim=source_claim(row),receipt=receipt,audit_id=matching[0].id)
    _claim_issuer(db,document,witness)
    return witness


def verify_ownership_proof(db,document):
    """Static historical proof; no current-token guess or ownership refresh."""
    try:
        holder=document[_SLOT]
        if set(holder)!={'schema','operation_id','ciphertext','claim','receipt_digest'} or holder['schema']!=_SCHEMA:_fail()
        intent=ConnectionService()._decrypt(holder['ciphertext'])
        if set(intent)!={'schema','operation_id','source_operation_id','origin_ciphertext','origin_digest','authority','issuer','binding','native','verified_at'}:_fail()
        origin=ConnectionService()._decrypt(intent['origin_ciphertext'])
        if (_SLOT in origin or registry._digest(origin)!=intent['origin_digest']
                or intent['schema']!=_SCHEMA or intent['source_operation_id']!=document['operation_id']
                or any(origin.get(key)!=document.get(key) for key in _STABLE)
                or intent['operation_id']!=_id(document,intent['authority'],intent['origin_digest'])
                or holder['operation_id']!=intent['operation_id']):_fail()
        verify_enrollment_receipt(db,origin)
        _claim_issuer(db,document,intent['issuer'])
        from core.workflow_event_source_adapters import adapter_for_document
        binding=adapter_for_document(document).provider_binding(intent['binding'])
        native=intent['native'];app=intent['issuer']['application']
        if app['provider']!=adapter_for_document(document).oauth_provider:_fail()
        if native['id']!=document['provider_subscription_id'] or native['creatorId']!=binding['user_id'] or native['applicationId']!=app['client_id']:_fail()
        renewal._time(intent['verified_at'])
        receipt=_receipt(intent)
        if holder['receipt_digest']!=registry._digest(receipt):_fail()
        record_id=source_claim_record_id(holder['claim'],intent['operation_id'],_ACTION,_hash(document,intent))
        claim_source_operation(db,document['identity'],intent['operation_id'],_ACTION,_hash(document,intent),operations.SUCCEEDED,receipt,record_id)
        after=dict(origin,**{_SLOT:holder})
        audit=db.get(AuditLog,str(uuid.uuid5(uuid.NAMESPACE_URL,intent['operation_id']+':audit')))
        fields=upgrade._audit_fields(document,_EVENT,_ACTION)
        metadata=registry.audit_metadata(document,dict(operation_id=document['operation_id'],source=document['source'],request_digest=document['request_digest'],result_digest=registry._digest(after)))
        upgrade._claim_audit(db,[audit] if audit else [],fields,metadata)
        return intent
    except registry.SourceRegistrationError:raise
    except Exception:_fail()


def _outcome(document,intent,status):
    return dict(status=status,registration_id=document['operation_id'],operation_id=intent['operation_id'],
        verification={'effect':'committed','status':'verified','native_effect':'none'})


def _unverified(document,intent,status,effect):
    return dict(status=status,registration_id=document['operation_id'],operation_id=intent['operation_id'],
        do_not_repeat=effect!='none',verification={'effect':effect,
            'status':'refused' if effect=='none' else 'unverified','native_effect':'none'})


async def verify_legacy_ownership(*,actor_id,connection_id,registration_id,expected_contract_version,adapter,db_factory,domain=None):
    if type(expected_contract_version) is not int or expected_contract_version!=0:_fail('SOURCE_UPGRADE_REQUEST_INVALID')
    document=registry.read_delivery_registration(connection_id,registration_id,
        domain=domain,db_factory=db_factory)
    if document['identity']['user_id']!=str(actor_id):_fail('SOURCE_CONNECTION_UNAVAILABLE')
    if (document.get('phase')!='registered' or document.get('enabled') is not True
            or any(k in document for k in ('provider_binding','source_options','event_observation_version','current_transport','pending_transport','pending_lease','pending_contract_upgrade','current_contract'))):
        _fail('SOURCE_OWNERSHIP_NOT_AVAILABLE')
    with db_factory() as db:
        grant=snapshot(db,str(actor_id),connection_id,document['source']);claim(db,grant)
        registry.claim_delivery_registration(db,document);verify_enrollment_receipt(db,document,adapter=adapter)
        issuer=_current_issuer(db,document,grant,adapter)
        if _SLOT in document:
            prior=verify_ownership_proof(db,document)
            if (prior['authority']=={k:grant[k] for k in ('actor','connection','credential_commitment')}
                    and prior['origin_digest']==registry._digest(_base(document))):
                db.commit();return _outcome(document,prior,'already_verified')
        db.commit()
    try:
        binding=adapter.provider_binding(await adapter.resolve_delta_binding(grant['credentials']))
        observed=await adapter.read(document['provider_subscription_id'],grant['credentials'])
        for key in ('creatorId','applicationId'):
            if key not in observed or observed[key] is None:_fail('SOURCE_OWNERSHIP_UNAVAILABLE')
            if type(observed[key]) is not str or not observed[key].strip():_fail('SOURCE_OWNERSHIP_REFUTED')
        if observed['creatorId']!=binding['user_id'] or observed['applicationId']!=issuer['application']['client_id']:_fail('SOURCE_OWNERSHIP_REFUTED')
        if verify_source_subscription(adapter,document,{'subscription_id':document['provider_subscription_id']},observed,db_factory) is not True:_fail('SOURCE_OWNERSHIP_REFUTED')
    except registry.SourceRegistrationError:raise
    except Exception:_fail('SOURCE_OWNERSHIP_UNAVAILABLE')
    service=ConnectionService();origin=_base(document);origin_digest=registry._digest(origin)
    authority={k:grant[k] for k in ('actor','connection','credential_commitment')}
    intent=dict(schema=_SCHEMA,operation_id=_id(document,authority,origin_digest),source_operation_id=registration_id,
        origin_ciphertext=service._encrypt(origin),origin_digest=origin_digest,authority=authority,issuer=issuer,binding=binding,
        native={k:observed[k] for k in ('id','creatorId','applicationId','resource','changeType','notificationUrl','expirationDateTime')},
        verified_at=datetime.now(timezone.utc).isoformat())
    commit_started=False
    try:
        with db_factory() as db:
            claim(db,grant);registry.claim_delivery_registration(db,document)
            if _current_issuer(db,document,grant,adapter)!=issuer:_fail('SOURCE_AUTHORITY_CHANGED')
            if db.query(TaskOperationRecord.id).filter_by(operation_id=intent['operation_id']).first() is not None:_fail()
            row=operations.allocate_generic_operation_record(db,workspace_id=document['identity']['workspace_id'],tenant_id=document['identity']['tenant_id'],
                operation_id=intent['operation_id'],action=_ACTION,payload_hash=_hash(document,intent),execution_id=intent['operation_id'])
            receipt=_receipt(intent);row.status=operations.SUCCEEDED;row.result_json=receipt
            holder=dict(schema=_SCHEMA,operation_id=intent['operation_id'],ciphertext=service._encrypt(intent),claim=source_claim(row),receipt_digest=registry._digest(receipt))
            after=dict(document,**{_SLOT:holder})
            renewal._write(db,document,after,_EVENT,_ACTION,audit_id=str(uuid.uuid5(uuid.NAMESPACE_URL,intent['operation_id']+':audit')))
            db.flush();verify_ownership_proof(db,after)
            commit_started=True
            db.commit()
    except IntegrityError:
        return _unverified(document,intent,'not_applied','none')
    except registry.SourceRegistrationError:
        if not commit_started:raise
        return _unverified(document,intent,'effect_unknown','unknown')
    except Exception:
        return _unverified(document,intent,'effect_unknown' if commit_started else 'not_applied',
            'unknown' if commit_started else 'none')
    try:
        current=registry.read_delivery_registration(connection_id,registration_id,
            domain=registry.document_domain(document),db_factory=db_factory)
        with db_factory() as db:
            claim(db,grant);registry.claim_delivery_registration(db,current);verify_ownership_proof(db,current);db.commit()
    except Exception:
        return _unverified(document,intent,'committed_unverified','committed')
    return _outcome(current,intent,'ownership_verified')
