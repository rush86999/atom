"""Explicit transport successors on existing source/operation/audit ledgers.

Stable source identity owns observations and business receipts. Each replacement
has a separate frozen operation; uncertain creates are callback/GET reconciled,
never repeated. Graph lifecycle guidance requires replacement plus delta recovery:
https://learn.microsoft.com/en-us/graph/change-notifications-lifecycle-events
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
import hashlib
import json
import secrets
import uuid
from core import workflow_event_source_registration as registry
from core import workflow_event_source_renewal as renewal
from core import workflow_event_source_catchup as catchup
from core import outbound_operation_claim as operations
from core.workflow_event_source_binding import snapshot, claim
from core.workflow_event_source_enrollment import source_credentials, EnrollmentRefused
from core.workflow_event_source_receipt import source_claim, source_claim_record_id, claim_source_operation
from core.connection_service import ConnectionService
from core.models import TaskOperationRecord, AuditLog
from sqlalchemy import update

_ACTION = 'replace_workflow_event_source'
_SCHEMA = 'workflow.source_transport.v2'
_STABLE = ('identity','operation_id','source','connection_id','request_digest','event_types',
           'provider_binding','source_options','event_observation_version','event_reservation_version','lifecycle_events','callback_base_url')
_PLAN = _STABLE + ('prepared_at','callback_url','receiver_state_ciphertext','receiver_state_digest')


def _fail(code='SOURCE_TRANSPORT_UNVERIFIED'):
    raise registry.SourceRegistrationError(code)


def _operation_id(document, generation, attempt=0):
    # Preserve the published attempt-zero identity: changing it could strand an
    # existing uncertain create and accidentally permit another native POST.
    name='atom:source-transport:'+registry._digest(catchup._binding(document))+':'+str(generation)
    if attempt:name+=':attempt:'+str(attempt)
    return str(uuid.uuid5(uuid.NAMESPACE_URL,name))


def generation(document):
    holder=document.get('current_transport')
    if holder is None:
        if 'enrollment_origin' in document or 'transport_history' in document:
            _fail()
        return 0
    try:
        value=holder['intent']['generation']
        if type(value) is not int or value<1:_fail()
        return value
    except Exception:_fail()


def _hash(document,intent):
    identity=document['identity']
    return operations.operation_payload_sha256(workspace_id=identity['workspace_id'],tenant_id=identity['tenant_id'],
        actor_id=identity['user_id'],agent_id=None,execution_id=intent['operation_id'],actor_kind='user',
        execution_kind='source_transport',action=_ACTION,frozen_args={'source_operation_id':document['operation_id'],'intent':intent})


def preparation_audit_id(intent):
    return str(uuid.uuid5(uuid.NAMESPACE_URL,'atom:source-transport-preparation:'+intent['operation_id']))


def expected_predecessor(intent):
    return {key:intent[key] for key in ('previous_source_digest','previous_subscription_id','previous_generation','origin_digest')}


def predecessor_from_source(document):
    ciphertext=document.get('enrollment_origin')
    if ciphertext is None and 'pending_transport' in document:
        ciphertext=document['pending_transport']['intent']['origin_ciphertext']
    origin=ConnectionService()._decrypt(ciphertext) if ciphertext is not None else document
    return dict(previous_source_digest=registry._digest(document),previous_subscription_id=document['provider_subscription_id'],
        previous_generation=generation(document),origin_digest=registry._digest(origin))


def validate_predecessor(value):
    if (not isinstance(value,dict) or set(value)!={'previous_source_digest','previous_subscription_id','previous_generation','origin_digest'}
            or type(value['previous_generation']) is not int or value['previous_generation']<0
            or type(value['previous_subscription_id']) is not str or not value['previous_subscription_id']
            or any(type(value[k]) is not str or len(value[k])!=64
                or any(c not in '0123456789abcdef' for c in value[k]) for k in ('previous_source_digest','origin_digest'))):
        _fail('SOURCE_TRANSPORT_PREDECESSOR_REFUTED')
    return value


def prove_preparation(db,document,intent):
    identity=document['identity']
    fields=dict(event_type='workflow_event_source_transport_prepared',action='prepare_workflow_event_source_transport',
        user_id=identity['user_id'],tenant_id=identity['tenant_id'],workspace_id=identity['workspace_id'],
        resource=document['connection_id'],success=True,security_level='INFO',threat_level='NONE')
    row=db.get(AuditLog,preparation_audit_id(intent))
    if row is None:_fail('SOURCE_TRANSPORT_PREPARATION_MISSING')
    metadata=json.loads(row.metadata_json)
    expected=registry.audit_metadata(document,dict(operation_id=document['operation_id'],
        source=document['source'],request_digest=document['request_digest'],
        source_predecessor=expected_predecessor(intent)))
    if (any(type(getattr(row,k)) is not type(v) or getattr(row,k)!=v for k,v in fields.items())
            or not isinstance(metadata,dict) or set(metadata)!=set(expected)|{'result_digest'}
            or any(metadata[key]!=value for key,value in expected.items())
            or type(metadata['result_digest']) is not str or len(metadata['result_digest'])!=64
            or registry._json(validate_predecessor(metadata['source_predecessor']))!=registry._json(expected_predecessor(intent))):
        _fail('SOURCE_TRANSPORT_PREPARATION_REFUTED')
    changed=db.execute(update(AuditLog).where(AuditLog.id==row.id,AuditLog.metadata_json==row.metadata_json,
        *(getattr(AuditLog,k)==v for k,v in fields.items())).values(metadata_json=AuditLog.metadata_json)
        .execution_options(synchronize_session=False))
    if changed.rowcount!=1:_fail('SOURCE_TRANSPORT_PREPARATION_CHANGED')
    return registry._digest(dict(id=row.id,fields=fields,metadata=metadata))


def _receipt(document,intent,subscription_id,preparation_digest):
    return dict(operation_id=intent['operation_id'],source_operation_id=document['operation_id'],source=document['source'],
        connection_id=document['connection_id'],generation=intent['generation'],subscription_id=subscription_id,
        plan_digest=registry._digest(intent['plan_document']),preparation_digest=preparation_digest)


def _validate_intent(document,intent):
    required={'schema','operation_id','generation','previous_generation','previous_subscription_id','previous_source_digest',
        'source_operation_id','requested_at','origin_ciphertext','origin_digest','authority','plan_document','acknowledge_history_gap'}
    if (not isinstance(intent,dict) or set(intent) not in (required,required|{'attempt','supersedes'}) or intent['schema']!=_SCHEMA
            or type(intent['generation']) is not int or intent['generation']<1
            or type(intent['previous_generation']) is not int or intent['previous_generation']!=intent['generation']-1
            or type(intent.get('attempt',0)) is not int or intent.get('attempt',0)<0
            or intent['operation_id']!=_operation_id(document,intent['previous_generation'],intent.get('attempt',0))
            or intent['source_operation_id']!=document['operation_id'] or intent['acknowledge_history_gap'] is not True
            or type(intent['previous_subscription_id']) is not str or not intent['previous_subscription_id']
            or type(intent['previous_source_digest']) is not str or len(intent['previous_source_digest'])!=64
            or not isinstance(intent['authority'],dict) or set(intent['authority'])!={'actor','connection','credential_commitment'}
            or not isinstance(intent['plan_document'],dict) or set(intent['plan_document'])!=set(_PLAN)):
        _fail()
    if 'attempt' in intent:
        link=intent['supersedes']
        if (intent['attempt']<1 or not isinstance(link,dict) or set(link)!={'operation_id','payload_sha256'}
                or type(link['operation_id']) is not str or type(link['payload_sha256']) is not str
                or len(link['payload_sha256'])!=64):_fail()
    if any(intent['plan_document'][key]!=document.get(key) for key in _STABLE):_fail()
    if renewal._time(intent['requested_at'])!=renewal._time(intent['plan_document']['prepared_at']):_fail()
    origin=ConnectionService()._decrypt(intent['origin_ciphertext'])
    if (not isinstance(origin,dict) or 'enrollment_origin' in origin or 'current_transport' in origin
            or registry._digest(origin)!=intent['origin_digest']
            or any(origin.get(key)!=document.get(key) for key in _STABLE)):_fail()
    return origin


def _prove_holder(db,document,holder,expected_generation):
    if not isinstance(holder,dict) or set(holder)!={'intent','claim','subscription_id','receipt_digest','preparation_digest'}:_fail()
    intent=holder['intent'];origin=_validate_intent(document,intent)
    if intent['origin_ciphertext']!=document.get('enrollment_origin'):_fail()
    previous=(origin['provider_subscription_id'] if expected_generation==1
        else (document['transport_history']+[document['current_transport']])[expected_generation-2]['subscription_id'])
    if intent['previous_subscription_id']!=previous:_fail()
    if expected_generation==1 and intent.get('attempt',0)==0 and intent['previous_source_digest']!=intent['origin_digest']:_fail()
    _verify_retirements(db,document,intent)
    if prove_preparation(db,document,intent)!=holder['preparation_digest']:_fail()
    if intent['generation']!=expected_generation or type(holder['subscription_id']) is not str or not holder['subscription_id']:_fail()
    receipt=_receipt(document,intent,holder['subscription_id'],holder['preparation_digest'])
    if holder['receipt_digest']!=registry._digest(receipt):_fail()
    record_id=source_claim_record_id(holder['claim'],intent['operation_id'],_ACTION,_hash(document,intent))
    claim_source_operation(db,document['identity'],intent['operation_id'],_ACTION,_hash(document,intent),operations.SUCCEEDED,receipt,record_id)


def verify_current_transport(db,document,adapter=None):
    """Independent local proof; never substitute a new plan for original enrollment."""
    try:
        current=generation(document)
        if current<1:_fail()
        history=document.get('transport_history')
        if not isinstance(history,list) or len(history)!=current-1:_fail()
        holder=document['current_transport'];origin=_validate_intent(document,holder['intent'])
        if document.get('enrollment_origin')!=holder['intent']['origin_ciphertext']:_fail()
        from core.workflow_event_source_receipt import verify_enrollment_receipt
        verify_enrollment_receipt(db,origin,adapter=adapter)
        for index,previous in enumerate(history,1):_prove_holder(db,document,previous,index)
        _prove_holder(db,document,holder,current)
        if (document.get('provider_subscription_id')!=holder['subscription_id']
                or any(document.get(key)!=value for key,value in holder['intent']['plan_document'].items())):_fail()
        return _receipt(document,holder['intent'],holder['subscription_id'],holder['preparation_digest'])
    except registry.SourceRegistrationError:raise
    except Exception:_fail()


def _inspect_pending(db,document):
    pending=document.get('pending_transport')
    if not isinstance(pending,dict) or set(pending)!={'intent','claim'}:_fail()
    intent=pending['intent'];_validate_intent(document,intent)
    if intent['previous_generation']!=generation(document) or intent['previous_subscription_id']!=document['provider_subscription_id']:_fail()
    _verify_retirements(db,document,intent)
    record_id=source_claim_record_id(pending['claim'],intent['operation_id'],_ACTION,_hash(document,intent))
    row=db.get(TaskOperationRecord,record_id)
    if row is None or row.status not in (operations.CLAIMED,operations.DISPATCHING,operations.UNCERTAIN_EFFECT,operations.FAILED_BEFORE_EFFECT):_fail()
    preparation_digest=prove_preparation(db,document,intent)
    claim_source_operation(db,document['identity'],intent['operation_id'],_ACTION,_hash(document,intent),row.status,
        {'preparation_digest':preparation_digest},record_id)
    return record_id,row.status,preparation_digest


def _retirement_receipt(document,prior,following,preparation_digest):
    return dict(preparation_digest=preparation_digest,effect='none',
        superseded_by=following['operation_id'],successor_payload_sha256=_hash(document,following))


def _verify_retirements(db,document,intent):
    """Prove every prior known-none attempt against its original physical row.

    Flat holders avoid recursively embedding the pending source at every
    reconnect. Every retirement is linked to the exact succeeding request.
    """
    rows=document.get('transport_retirements',[])
    if not isinstance(rows,list):_fail()
    prior=[]
    limit=generation(document)+(1 if 'pending_transport' in document else 0)
    for holder in rows:
        if not isinstance(holder,dict) or set(holder)!={'intent','claim','preparation_digest'}:_fail()
        item=holder['intent'];_validate_intent(document,item)
        if not 1<=item['generation']<=limit:_fail()
        if item['generation']==intent['generation']:prior.append(holder)
    if len(prior)!=intent.get('attempt',0):_fail()
    for index,holder in enumerate(prior):
        item=holder['intent'];following=(prior[index+1]['intent'] if index+1<len(prior) else intent)
        if (item.get('attempt',0)!=index or following.get('attempt',0)!=index+1
                or item['origin_ciphertext']!=intent['origin_ciphertext']
                or item['previous_subscription_id']!=intent['previous_subscription_id']
                or following.get('supersedes')!={'operation_id':item['operation_id'],'payload_sha256':_hash(document,item)}):_fail()
        if index==0 and item['generation']==1 and item['previous_source_digest']!=item['origin_digest']:_fail()
        digest=prove_preparation(db,document,item)
        if digest!=holder['preparation_digest']:_fail()
        record_id=source_claim_record_id(holder['claim'],item['operation_id'],_ACTION,_hash(document,item))
        claim_source_operation(db,document['identity'],item['operation_id'],_ACTION,_hash(document,item),
            operations.FAILED_BEFORE_EFFECT,_retirement_receipt(document,item,following,digest),record_id)


def _new_intent(document,grant,prior=None):
    current=generation(document);attempt=prior.get('attempt',0)+1 if prior else 0
    now=datetime.now(timezone.utc).isoformat();operation_id=_operation_id(document,current,attempt)
    secret=secrets.token_urlsafe(32);service=ConnectionService()
    plan={key:document[key] for key in _PLAN}
    url=urlsplit(document['callback_base_url'])
    plan.update(prepared_at=now,receiver_state_ciphertext=service._encrypt({'client_state':secret}),
        receiver_state_digest=hashlib.sha256(secret.encode()).hexdigest(),
        callback_url=urlunsplit((url.scheme,url.netloc,url.path,urlencode(parse_qsl(url.query)+[
            ('registration',document['operation_id']),('delivery',operation_id)]),'')))
    origin=(prior['origin_ciphertext'] if prior else document.get('enrollment_origin') or service._encrypt(document))
    intent=dict(schema=_SCHEMA,operation_id=operation_id,generation=current+1,previous_generation=current,
        previous_subscription_id=document['provider_subscription_id'],previous_source_digest=registry._digest(document),
        source_operation_id=document['operation_id'],requested_at=now,origin_ciphertext=origin,
        origin_digest=registry._digest(service._decrypt(origin)),authority=_authority(grant),plan_document=plan,
        acknowledge_history_gap=True)
    if prior:intent.update(attempt=attempt,supersedes={'operation_id':prior['operation_id'],'payload_sha256':_hash(document,prior)})
    _validate_intent(document,intent)
    return intent


def _prepare(db,document,intent,retired=None):
    if db.query(TaskOperationRecord.id).filter(TaskOperationRecord.operation_id==intent['operation_id']).first() is not None:_fail()
    row=operations.allocate_generic_operation_record(db,workspace_id=document['identity']['workspace_id'],
        tenant_id=document['identity']['tenant_id'],operation_id=intent['operation_id'],action=_ACTION,
        payload_hash=_hash(document,intent),execution_id=intent['operation_id'])
    after=dict(document,pending_transport={'intent':intent,'claim':source_claim(row)})
    if retired is not None:after['transport_retirements']=list(document.get('transport_retirements',[]))+[retired]
    renewal._write(db,document,after,'workflow_event_source_transport_prepared','prepare_workflow_event_source_transport',
        audit_id=preparation_audit_id(intent))
    db.flush();row.result_json={'preparation_digest':prove_preparation(db,after,intent)}
    return after


def _supersede(document,intent,record_id,status,preparation_digest,grant,db_factory):
    # Only a known-none row can enter this transaction. The factory claims the
    # actual source/authority/credential bytes before the status CAS; allocation,
    # retirement receipt, source CAS and both audits commit together.
    if status not in (operations.CLAIMED,operations.FAILED_BEFORE_EFFECT):_fail()
    replacement=_new_intent(document,grant,intent);prepared={}
    retired=dict(intent=intent,claim=document['pending_transport']['claim'],preparation_digest=preparation_digest)
    def effect(db):
        prepared['document']=_prepare(db,document,replacement,retired)
    saved=operations.mark_status(record_id,operations.FAILED_BEFORE_EFFECT,expected_status=status,
        expected_payload_sha256=_hash(document,intent),
        result=_retirement_receipt(document,intent,replacement,preparation_digest),
        db_factory=lambda:_factory(document,status,db_factory,grant),transition_effect=effect)
    if not saved:return None
    return prepared['document']


def _outcome(document,status,effect,intent=None,**extra):
    return dict(registry.public_registration(document),status=status,effect=effect,
        do_not_repeat=effect in ('unknown','committed'),
        **({'replacement_operation_id':intent['operation_id'],'delivery_generation':intent['generation']} if intent else {}),**extra)


def _authority(grant):
    return {key:grant[key] for key in ('actor','connection','credential_commitment')}


@contextmanager
def _factory(document,status,factory,grant=None,frozen=False):
    with factory() as db:
        if grant is not None:
            if frozen and _authority(grant)!=document['pending_transport']['intent']['authority']:_fail('SOURCE_AUTHORITY_CHANGED')
            claim(db,grant)
        else:
            actor,identity,connection=registry._authority(db,document['identity']['user_id'],document['connection_id'],document['source'])
            if identity!=document['identity']:_fail('SOURCE_AUTHORITY_CHANGED')
            registry._claim(db,actor,connection)
        registry.claim_delivery_registration(db,document)
        _,observed,_=_inspect_pending(db,document)
        if observed!=status:_fail()
        yield db


def _finish(document,subscription_id,preparation_digest):
    def effect(db):
        pending=document['pending_transport'];intent=pending['intent']
        holder=dict(intent=intent,claim=pending['claim'],subscription_id=subscription_id,preparation_digest=preparation_digest,
                    receipt_digest=registry._digest(_receipt(document,intent,subscription_id,preparation_digest)))
        history=list(document.get('transport_history',[]))
        if 'current_transport' in document:history.append(document['current_transport'])
        after=dict(document,**intent['plan_document'],provider_subscription_id=subscription_id,
            enrollment_origin=intent['origin_ciphertext'],current_transport=holder,transport_history=history)
        after.pop('pending_transport',None);after.pop('current_lease',None)
        lifecycle=list(document.get('lifecycle_history',[]))
        for request in document.get('lifecycle_requests',{}).values():
            if request['digest'] not in lifecycle:lifecycle.append(request['digest'])
        after.update(lifecycle_requests={},lifecycle_history=lifecycle[-32:])
        renewal._write(db,document,after,'workflow_event_source_transport_activated',_ACTION)
    return effect


async def _replace_source_transport(*,actor_id,connection_id,registration_id,expected_generation,
        acknowledge_history_gap,adapter,db_factory,observed_subscription_id=None,observed_state=None,
        domain=None):
    if type(expected_generation) is not int or expected_generation<0 or acknowledge_history_gap is not True:_fail('SOURCE_TRANSPORT_REQUEST_INVALID')
    document=registry.read_delivery_registration(connection_id,registration_id,
        domain=domain,db_factory=db_factory)
    if document['identity']['user_id']!=str(actor_id):_fail('SOURCE_CONNECTION_UNAVAILABLE')
    if (document.get('phase')!='registered' or document.get('enabled') is not True
            or type(document.get('event_observation_version')) is not int or document['event_observation_version']!=1
            or type(document.get('event_reservation_version')) is not int or document['event_reservation_version']!=1
            or not registry.source_options_match(document,adapter)):
        _fail('SOURCE_TRANSPORT_NOT_AVAILABLE')
    current=generation(document)
    replay_holder=None
    with db_factory() as db:
        grant=snapshot(db,str(actor_id),connection_id,document['source']);claim(db,grant)
        registry.claim_delivery_registration(db,document);catchup._prove_checkpoint(db,document)
        if expected_generation<current:
            holders=document['transport_history']+[document['current_transport']]
            holder=holders[expected_generation];_prove_holder(db,document,holder,expected_generation+1)
            db.commit()
            superseded=expected_generation+1<current
            if superseded:return _outcome(document,'superseded','committed',holder['intent'],superseded=True)
            replay_holder=holder
        elif expected_generation!=current:_fail('SOURCE_TRANSPORT_STALE')
        db.commit()
    if replay_holder is not None:
        # A durable historical create does not prove the current native target.
        # Reconcile exact current transport/lease by GET, never repeat creation.
        try:
            from core.workflow_event_source_enrollment import verify_source_subscription
            private=await source_credentials(document,adapter,db_factory)
            if not private:raise ValueError()
            with db_factory() as db:
                replay_grant=snapshot(db,str(actor_id),connection_id,document['source'],expected_credentials=private)
            observed=await adapter.read(document['provider_subscription_id'],private)
            if verify_source_subscription(adapter,document,{'subscription_id':document['provider_subscription_id']},observed,db_factory) is not True:
                raise ValueError()
            with db_factory() as db:
                claim(db,replay_grant);registry.claim_delivery_registration(db,document)
                catchup._prove_checkpoint(db,document);_prove_holder(db,document,replay_holder,current);db.commit()
            return _outcome(document,'already_applied','committed',replay_holder['intent'])
        except Exception:
            return _outcome(document,'committed_unverified','committed',replay_holder['intent'])
    if 'pending_transport' not in document:
        if (document.get('phase')!='registered' or document.get('enabled') is not True
                or type(document.get('event_observation_version')) is not int or document['event_observation_version']!=1
                or type(document.get('event_reservation_version')) is not int or document['event_reservation_version']!=1
                or not registry.source_options_match(document,adapter) or document.get('pending_lease') is not None):
            _fail('SOURCE_TRANSPORT_NOT_AVAILABLE')
        # Absence and expiry are different from an unavailable/mismatched GET.
        private=await source_credentials(document,adapter,db_factory)
        if not private:return _outcome(document,'credentials_unavailable','none')
        with db_factory() as db:grant=snapshot(db,str(actor_id),connection_id,document['source'],expected_credentials=private)
        # Local expiry cannot prove absence: another provider writer may have
        # extended that target. Only a native missing-target response authorizes
        # replacement; outages, authentication failures and live targets refuse.
        state=await adapter.inspect_subscription(document['provider_subscription_id'],private)
        if state!='missing':_fail('SOURCE_TRANSPORT_NOT_AVAILABLE')
        intent=_new_intent(document,grant)
        with db_factory() as db:
            claim(db,grant);registry.claim_delivery_registration(db,document);catchup._prove_checkpoint(db,document)
            after=_prepare(db,document,intent);db.commit()
        document=registry.read_delivery_registration(connection_id,registration_id,
            domain=registry.document_domain(document),db_factory=db_factory)
        if document!=after:_fail()
    intent=document['pending_transport']['intent']
    with db_factory() as db:
        registry.claim_delivery_registration(db,document);record_id,status,preparation_digest=_inspect_pending(db,document);db.commit()
    with db_factory() as db:grant=snapshot(db,str(actor_id),connection_id,document['source'])
    private=grant['credentials'];subscription_id=observed_subscription_id
    # A reconnected token must still resolve to the original native account and
    # folder before an uncertain target is read/certified. A local connection ID
    # alone is not provider authority.
    try:
        if await adapter.resolve_delta_binding(private) != document['provider_binding']:
            return _outcome(document,'effect_unknown','unknown',intent)
    except Exception:
        return _outcome(document,'effect_unknown','unknown',intent)
    if status in (operations.CLAIMED,operations.FAILED_BEFORE_EFFECT):
        changed=_authority(grant)!=intent['authority']
        expired=renewal._time(adapter.material(intent['plan_document'])['expires_at'])<=datetime.now(timezone.utc)
        if changed or expired:
            if (observed_subscription_id is not None
                    or not renewal._same_source_scope(document,intent,grant['identity'],grant['actor'],grant['connection'])):
                return _outcome(document,'authority_unavailable','none',intent)
            if await adapter.inspect_subscription(document['provider_subscription_id'],private)!='missing':
                return _outcome(document,'transport_unavailable','none',intent)
            updated=_supersede(document,intent,record_id,status,preparation_digest,grant,db_factory)
            if updated is None:return _outcome(document,'effect_unknown','unknown',intent)
            document=registry.read_delivery_registration(connection_id,registration_id,
                domain=registry.document_domain(document),db_factory=db_factory)
            if document!=updated:_fail()
            intent=document['pending_transport']['intent']
            with db_factory() as db:
                registry.claim_delivery_registration(db,document)
                record_id,status,preparation_digest=_inspect_pending(db,document);db.commit()
        elif status==operations.FAILED_BEFORE_EFFECT:return _outcome(document,'not_applied','none',intent)
    if status==operations.CLAIMED:
        if observed_subscription_id is not None:
            return _outcome(document,'effect_unknown','unknown',intent)
        secret=ConnectionService()._decrypt(intent['plan_document']['receiver_state_ciphertext']).get('client_state')
        if not registry.receiver_state_matches(intent['plan_document'],secret):_fail()
        if not operations.mark_status(record_id,operations.DISPATCHING,expected_status=status,
            expected_payload_sha256=_hash(document,intent),
            db_factory=lambda:_factory(document,status,db_factory,grant,frozen=True)):
            return _outcome(document,'effect_unknown','unknown',intent)
        status=operations.DISPATCHING
        try:
            created=await adapter.create(intent['plan_document'],private,secret)
            subscription_id=created.get('subscription_id') if isinstance(created,dict) else None
            if type(subscription_id) is not str or not subscription_id:raise ValueError()
        except EnrollmentRefused:
            saved=operations.mark_status(record_id,operations.FAILED_BEFORE_EFFECT,expected_status=status,
                expected_payload_sha256=_hash(document,intent),db_factory=lambda:_factory(document,status,db_factory))
            return _outcome(document,'not_applied' if saved else 'effect_unknown','none' if saved else 'unknown',intent)
        except Exception:
            operations.mark_status(record_id,operations.UNCERTAIN_EFFECT,expected_status=status,
                expected_payload_sha256=_hash(document,intent),db_factory=lambda:_factory(document,status,db_factory))
            return _outcome(document,'effect_unknown','unknown',intent)
    elif (type(subscription_id) is not str or not subscription_id
            or not registry.receiver_state_matches(intent['plan_document'],observed_state)):
        return _outcome(document,'effect_unknown','unknown',intent)
    try:
        observed=await adapter.read(subscription_id,private)
        if adapter.verify(intent['plan_document'],{'subscription_id':subscription_id},observed) is not True:
            return _outcome(document,'committed_unverified','committed',intent)
        receipt=_receipt(document,intent,subscription_id,preparation_digest)
        saved=operations.mark_status(record_id,operations.SUCCEEDED,expected_status=status,
            expected_payload_sha256=_hash(document,intent),result=receipt,
            db_factory=lambda:_factory(document,status,db_factory,grant),transition_effect=_finish(document,subscription_id,preparation_digest))
        if not saved:return _outcome(document,'committed_unverified','committed',intent)
        verified=registry.read_delivery_registration(connection_id,registration_id,
            domain=registry.document_domain(document),db_factory=db_factory)
        with db_factory() as db:verify_current_transport(db,verified,adapter);db.commit()
        return _outcome(verified,'registered','committed',intent)
    except Exception:return _outcome(document,'committed_unverified','committed',intent)


async def replace_source_transport(**kwargs):
    """No database/provider exception text escapes the authenticated boundary."""
    try:
        return await _replace_source_transport(**kwargs)
    except registry.SourceRegistrationError:
        raise
    except Exception:
        try:
            document=registry.read_delivery_registration(kwargs['connection_id'],kwargs['registration_id'],
                domain=kwargs.get('domain'),db_factory=kwargs['db_factory'])
            pending=document.get('pending_transport',{})
            intent=pending.get('intent') if isinstance(pending,dict) else None
            if intent is not None:
                with kwargs['db_factory']() as db:_inspect_pending(db,document);db.commit()
                return _outcome(document,'effect_unknown','unknown',intent)
        except Exception:
            pass
        _fail('SOURCE_TRANSPORT_UNAVAILABLE')


async def resume_source_transport_once(connection_id,registration_id,adapter,*,db_factory,
                                       domain=None):
    """Resume persisted owner consent on the existing bounded maintenance lane.

    An uncertain create has no retryable transport authority. It remains a
    SQL-only wait for exact callback/readback evidence, including after a token
    returns. Known-none work may continue after the same scoped grant returns;
    the public operation implementation still owns every claim and native check.
    """
    document=registry.read_delivery_registration(connection_id,registration_id,
        domain=domain,db_factory=db_factory)
    if 'pending_transport' not in document:return {'status':'transport_not_pending'}
    with db_factory() as db:
        registry.claim_delivery_registration(db,document)
        _,status,_=_inspect_pending(db,document);db.commit()
    if status not in (operations.CLAIMED,operations.FAILED_BEFORE_EFFECT):
        return {'status':'transport_waiting_confirmation'}
    intent=document['pending_transport']['intent']
    expired=renewal._time(adapter.material(intent['plan_document'])['expires_at'])<=datetime.now(timezone.utc)
    with db_factory() as db:
        actor,identity,connection=registry._authority(db,document['identity']['user_id'],connection_id,document['source'])
        if not renewal._same_source_scope(document,intent,identity,actor,connection):
            return {'status':'transport_waiting_authority'}
        registry._claim(db,actor,connection);registry.claim_delivery_registration(db,document)
        _,live_status,_=_inspect_pending(db,document)
        if live_status!=status:return {'status':'transport_waiting_confirmation'}
        try:available=snapshot(db,document['identity']['user_id'],connection_id,document['source'])
        except registry.SourceRegistrationError:available=None
        if (status==operations.FAILED_BEFORE_EFFECT and available is not None
                and _authority(available)==intent['authority'] and not expired):
            return {'status':'transport_not_applied'}
        db.commit()
    # _inspect_pending validates the persisted explicit acknowledgement and
    # exact original preparation. Refresh only known-none work, never unknowns.
    # Current management authority is bound before any credential/provider I/O.
    private=await source_credentials(document,adapter,db_factory)
    if not private:return {'status':'transport_waiting_credentials'}
    with db_factory() as db:
        grant=snapshot(db,document['identity']['user_id'],connection_id,document['source'],expected_credentials=private)
        claim(db,grant);registry.claim_delivery_registration(db,document)
        _,live_status,_=_inspect_pending(db,document)
        if live_status!=status:return {'status':'transport_waiting_confirmation'}
        db.commit()
    if not renewal._same_source_scope(document,intent,grant['identity'],grant['actor'],grant['connection']):
        return {'status':'transport_waiting_authority'}
    expired=renewal._time(adapter.material(intent['plan_document'])['expires_at'])<=datetime.now(timezone.utc)
    if status==operations.FAILED_BEFORE_EFFECT and _authority(grant)==intent['authority'] and not expired:
        return {'status':'transport_not_applied'}
    # At most one owner-authorized attempt per existing maintenance visit.
    # Re-read inside the canonical callable: a peer/later action must win.
    return await replace_source_transport(actor_id=document['identity']['user_id'],connection_id=connection_id,
        registration_id=registration_id,expected_generation=generation(document),acknowledge_history_gap=True,
        adapter=adapter,db_factory=db_factory)
