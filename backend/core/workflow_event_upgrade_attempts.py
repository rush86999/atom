"""Creation-only retirement chain; original cutover/deletion material stays frozen."""
from contextlib import contextmanager
from datetime import timezone
import copy
import hashlib
import secrets
import uuid
from core import workflow_event_source_registration as registry
from core import outbound_operation_claim as operations
from core.workflow_event_source_binding import snapshot, claim
from core.workflow_event_source_receipt import source_claim, source_claim_record_id, claim_source_operation
from core.connection_service import ConnectionService
from core.models import TaskOperationRecord, AuditLog

_EVENT='workflow_event_source_upgrade_replanned'
_ACTION='replan_workflow_event_source_upgrade_creation'


def holder(document):
    return document.get('pending_contract_upgrade',document.get('current_contract',{}))


def attempts(document):
    value=holder(document).get('creation_attempts',[])
    if not isinstance(value,list):raise registry.SourceRegistrationError('SOURCE_UPGRADE_ATTEMPTS_UNVERIFIED')
    return value


def effective(document,intent):
    rows=attempts(document)
    return dict(intent,plan_document=rows[-1]['plan_document'],authority=rows[-1]['authority']) if rows else intent


def operation_id(document):
    rows=attempts(document)
    return rows[-1]['operation_id'] if rows else str(uuid.uuid5(uuid.NAMESPACE_URL,'atom:source-contract-upgrade:'+document['operation_id']+':create'))


def current_claim(document):
    rows=attempts(document)
    return rows[-1]['claim'] if rows else holder(document)['claims']['create']


def original_document(document):
    pending=holder(document);origin=ConnectionService()._decrypt(pending['intent']['origin_ciphertext'])
    return dict(origin,enabled=False,pending_contract_upgrade={k:pending[k] for k in ('intent','claims')})


def prefix(document,count):
    after=original_document(document)
    if count:after['pending_contract_upgrade']['creation_attempts']=attempts(document)[:count]
    return after


def retirement(document,following):
    from core import workflow_event_source_upgrade as upgrade
    return dict(effect='none',superseded_by=operation_id(following),successor_payload_sha256=upgrade._hash(following,holder(following)['intent'],'create'))


def verify(db,document,intent):
    from core import workflow_event_source_upgrade as upgrade
    from core import workflow_event_source_renewal as renewal
    from core.workflow_event_source_adapters import adapter_for_document
    for index,item in enumerate(attempts(document)):
        if not isinstance(item,dict) or set(item)!={'operation_id','authority','plan_document','claim'}:upgrade._fail()
        before=prefix(document,index);after=prefix(document,index+1)
        expected_id=str(uuid.uuid5(uuid.NAMESPACE_URL,'atom:source-upgrade-create-attempt:'+intent['operation_id']+':'+str(index+1)))
        if item['operation_id']!=expected_id or set(item['authority'])!=set(intent['authority']):upgrade._fail()
        if any(item['authority'][k]!=intent['authority'][k] for k in ('actor','connection')):upgrade._fail('SOURCE_AUTHORITY_CHANGED')
        plan=item['plan_document'];prior=effective(before,intent)['plan_document']
        if set(plan)!=set(prior) or any(plan.get(k)!=v for k,v in prior.items() if k not in ('prepared_at','receiver_state_ciphertext','receiver_state_digest')):upgrade._fail()
        if renewal._time(plan['prepared_at'])<renewal._time(prior['prepared_at']):upgrade._fail()
        service=ConnectionService();secret=service._decrypt(plan['receiver_state_ciphertext']).get('client_state')
        if not registry.receiver_state_matches(plan,secret):upgrade._fail()
        adapter_for_document(document).material(plan)
        record_id=source_claim_record_id(current_claim(before),operation_id(before),upgrade._STAGES['create'],upgrade._hash(before,intent,'create'))
        claim_source_operation(db,document['identity'],operation_id(before),upgrade._STAGES['create'],upgrade._hash(before,intent,'create'),operations.FAILED_BEFORE_EFFECT,retirement(before,after),record_id)
        fields=upgrade._audit_fields(after,_EVENT,_ACTION)
        metadata=registry.audit_metadata(after,dict(operation_id=after['operation_id'],source=after['source'],request_digest=after['request_digest'],result_digest=registry._digest(after)))
        audit=db.get(AuditLog,str(uuid.uuid5(uuid.NAMESPACE_URL,expected_id+':prepared')))
        upgrade._claim_audit(db,[audit] if audit else [],fields,metadata)


async def replan_if_needed(*,actor_id,connection_id,registration_id,adapter,db_factory,
                           domain=None):
    from core import workflow_event_source_upgrade as upgrade
    from core import workflow_event_source_renewal as renewal
    document=registry.read_delivery_registration(connection_id,registration_id,
        domain=domain,db_factory=db_factory)
    if 'pending_contract_upgrade' not in document:return document
    with db_factory() as db:
        grant=snapshot(db,str(actor_id),connection_id,document['source'])
        claim(db,grant);registry.claim_delivery_registration(db,document)
        intent=upgrade.verify_pending_upgrade(db,document)
        record_id,status=upgrade._inspect_stage(db,document,intent,'create')
        if status not in (operations.CLAIMED,operations.FAILED_BEFORE_EFFECT):db.commit();return document
        active=effective(document,intent)
        if any(grant[k]!=intent['authority'][k] for k in ('actor','connection')):upgrade._fail('SOURCE_AUTHORITY_CHANGED')
        changed=grant['credential_commitment']!=active['authority']['credential_commitment']
        expired=renewal._time(adapter.material(active['plan_document'])['expires_at'])<=upgrade.datetime.now(timezone.utc)
        if not changed and not expired:db.commit();return document
        if upgrade._inspect_stage(db,document,intent,'delete')[1]!=operations.SUCCEEDED:upgrade._fail('SOURCE_UPGRADE_DELETION_UNVERIFIED')
        expected_binding=adapter.provider_binding(active['plan_document']['provider_binding'])
        upgrade._claim_legacy_issuer(db,document,grant,adapter)
        db.commit()
    if adapter.provider_binding(await adapter.resolve_delta_binding(grant['credentials']))!=expected_binding:upgrade._fail('SOURCE_PROVIDER_BINDING_REFUTED')
    if await adapter.inspect_subscription(document['provider_subscription_id'],grant['credentials'])!='missing':upgrade._fail('SOURCE_UPGRADE_DELETION_UNVERIFIED')
    after=copy.deepcopy(document);pending=after['pending_contract_upgrade'];number=len(attempts(document))+1
    next_id=str(uuid.uuid5(uuid.NAMESPACE_URL,'atom:source-upgrade-create-attempt:'+intent['operation_id']+':'+str(number)))
    secret=secrets.token_urlsafe(32);service=ConnectionService()
    plan=dict(active['plan_document'],prepared_at=upgrade.datetime.now(timezone.utc).isoformat(),receiver_state_ciphertext=service._encrypt({'client_state':secret}),receiver_state_digest=hashlib.sha256(secret.encode()).hexdigest())
    entry=dict(operation_id=next_id,plan_document=plan,authority={k:grant[k] for k in ('actor','connection','credential_commitment')})
    # Provisional descriptor is used only to derive the new immutable request hash.
    pending['creation_attempts']=list(attempts(document))+[entry]
    payload=upgrade._hash(after,intent,'create')
    @contextmanager
    def transaction():
        with db_factory() as db:
            claim(db,grant);registry.claim_delivery_registration(db,document)
            upgrade.verify_pending_upgrade(db,document)
            upgrade._claim_legacy_issuer(db,document,grant,adapter)
            if upgrade._inspect_stage(db,document,intent,'create')[1]!=status:upgrade._fail('SOURCE_UPGRADE_STAGE_CHANGED')
            row=operations.allocate_generic_operation_record(db,workspace_id=document['identity']['workspace_id'],tenant_id=document['identity']['tenant_id'],operation_id=next_id,action=upgrade._STAGES['create'],payload_hash=payload,execution_id=next_id)
            entry['claim']=source_claim(row)
            # Source proof is read before retirement changes its original row;
            # the target, allocation and audit remain provisional until CAS wins.
            renewal._write(db,document,after,_EVENT,_ACTION,audit_id=str(uuid.uuid5(uuid.NAMESPACE_URL,next_id+':prepared')))
            yield db
    saved=operations.mark_status(record_id,operations.FAILED_BEFORE_EFFECT,expected_status=status,expected_payload_sha256=upgrade._hash(document,intent,'create'),result=retirement(document,after),db_factory=transaction,transition_effect=lambda db:upgrade.verify_pending_upgrade(db,after))
    if not saved:upgrade._fail('SOURCE_UPGRADE_REPLAN_UNVERIFIED')
    return registry.read_delivery_registration(connection_id,registration_id,
        domain=registry.document_domain(document),db_factory=db_factory)
