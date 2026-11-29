"""Public catalogue must refute coherently mislinked transport history."""
import json
from urllib.parse import urlsplit
import pytest
from core.models import AuditLog,TaskOperationRecord,TenantSetting
from core.connection_service import ConnectionService
from core import workflow_event_source_transport as transport
from core import workflow_event_source_registration as registry
from tests.test_workflow_event_source_replacement import removed,replace
from tests.test_workflow_event_source_catchup import catchup_world,document
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_status import public,fingerprint


def two_generations(world):
    body=removed(world);client,_,provider,_,_,_,_=world
    assert replace(world,body).status_code==200
    data=[c[2] for c in provider['calls'] if c[0]=='POST'][-1];url=urlsplit(data['notificationUrl'])
    notice={'subscriptionId':'transport-1','clientState':data['clientState'],'lifecycleEvent':'subscriptionRemoved',
        'subscriptionExpirationDateTime':provider['transport_records']['transport-1']['expirationDateTime']}
    assert client.post(url.path+'?'+url.query,json={'value':[notice]}).status_code==202
    provider['missing_transports']={'transport-1'}
    assert replace(world,dict(body,expected_generation=1)).status_code==200


@pytest.mark.parametrize('damage',['historical_origin','previous_subscription','previous_source_digest'])
def test_original_receipts_do_not_certify_inconsistent_lineage(catchup_world,damage):
    two_generations(catchup_world)
    client,factory,provider,_,_,_,_=catchup_world
    current=document(factory);old_digest=registry._digest(current)
    holder=current['transport_history'][0] if damage=='historical_origin' else current['current_transport']
    intent=holder['intent']
    if damage=='historical_origin':
        origin=ConnectionService()._decrypt(intent['origin_ciphertext'])
        origin['provider_subscription_id']='not-the-original-enrollment'
        intent['origin_ciphertext']=ConnectionService()._encrypt(origin)
        intent['origin_digest']=registry._digest(origin)
    elif damage=='previous_subscription':intent['previous_subscription_id']='unrelated-predecessor'
    else:intent['previous_source_digest']='0'*64
    payload_hash=transport._hash(current,intent)
    holder['claim']['payload_sha256']=payload_hash
    new_digest=registry._digest(current)
    # Deliberately coherent hashes model a mislinked writer. Preserve the
    # genuine original enrollment, other generation and all effect receipts.
    # This is a durable-proof negative, not a claim of an external SQL exploit.
    with factory() as db:
        operation=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==intent['operation_id']).one()
        operation.payload_sha256=payload_hash
        row=db.query(TenantSetting).filter(TenantSetting.setting_key==registry._key('connection','outlook')).one()
        row.setting_value=registry._json(current)
        for audit in db.query(AuditLog).filter(AuditLog.resource=='connection').all():
            metadata=json.loads(audit.metadata_json)
            if metadata.get('result_digest')==old_digest:
                metadata['result_digest']=new_digest;audit.metadata_json=registry._json(metadata)
        db.commit()
    before=fingerprint(factory);calls=list(provider['calls'])
    view=public(client)
    assert view['delivery_status']=='unverified',view
    assert fingerprint(factory)==before and provider['calls']==calls


def test_receipt_generation_boolean_is_not_an_integer_proof(catchup_world):
    body=removed(catchup_world);client,factory,provider,_,_,_,_=catchup_world
    first=replace(catchup_world,body);assert first.status_code==200
    with factory() as db:
        row=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==first.json()['replacement_operation_id']).one()
        receipt=dict(row.result_json);receipt['generation']=True
        # ORM dirty comparison also treats True == 1; force the intended
        # physical JSON corruption instead of silently retaining integer 1.
        from sqlalchemy import update
        db.execute(update(TaskOperationRecord).where(TaskOperationRecord.id==row.id).values(result_json=receipt)
            .execution_options(synchronize_session=False));db.commit()
        db.expire_all()
        assert type(db.get(TaskOperationRecord,row.id).result_json['generation']) is bool
    before=fingerprint(factory);calls=list(provider['calls'])
    assert public(client)['delivery_status']=='unverified'
    assert fingerprint(factory)==before and provider['calls']==calls


@pytest.mark.parametrize('damage',['missing','scope','request','request_type','result','stage_receipt'])
def test_pending_preparation_proof_survives_no_corruption_even_after_later_source_write(catchup_world,damage):
    from tests.test_workflow_event_source_lifecycle import report
    from sqlalchemy import update
    body=removed(catchup_world);client,factory,provider,_,callback,content,_=catchup_world
    provider['transport_timeout']=True
    response=replace(catchup_world,body);assert response.status_code==503
    # Make a different legitimate source audit current. Verification must
    # independently claim the older prepared row and its sealed stage receipt.
    assert client.post(callback,json={'value':[report(provider,content,'missed')]}).status_code==202
    current=document(factory);intent=current['pending_transport']['intent']
    with factory() as db:
        row=db.get(AuditLog,transport.preparation_audit_id(intent))
        if damage=='missing':db.delete(row)
        elif damage=='scope':row.workspace_id='foreign'
        elif damage=='stage_receipt':
            operation=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==intent['operation_id']).one()
            db.execute(update(TaskOperationRecord).where(TaskOperationRecord.id==operation.id).values(
                result_json={'preparation_digest':'0'*64}).execution_options(synchronize_session=False))
        else:
            metadata=json.loads(row.metadata_json)
            if damage=='request':metadata['source_predecessor']['previous_source_digest']='0'*64
            elif damage=='request_type':metadata['source_predecessor']['previous_generation']=False
            else:metadata['result_digest']='0'*64
            row.metadata_json=registry._json(metadata)
        db.commit()
    before=fingerprint(factory);calls=list(provider['calls'])
    assert public(client)['delivery_status']=='unverified'
    again=replace(catchup_world,body)
    assert again.status_code==503
    assert fingerprint(factory)==before and provider['calls']==calls


def test_original_enrollment_receipt_stays_byte_material_unchanged(catchup_world):
    body=removed(catchup_world);factory=catchup_world[1]
    with factory() as db:
        original=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==body['registration_id']).one()
        before={c.name:getattr(original,c.name) for c in original.__table__.columns}
    assert replace(catchup_world,body).status_code==200
    with factory() as db:
        original=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==body['registration_id']).one()
        assert {c.name:getattr(original,c.name) for c in original.__table__.columns}==before


def test_unqualified_v1_transport_is_not_silently_promoted(catchup_world):
    body=removed(catchup_world);client,factory,provider,_,_,_,_=catchup_world
    assert replace(catchup_world,body).status_code==200
    current=document(factory);old_digest=registry._digest(current)
    holder=current['current_transport'];holder['intent']['schema']='workflow.source_transport.v1'
    payload_hash=transport._hash(current,holder['intent']);holder['claim']['payload_sha256']=payload_hash
    new_digest=registry._digest(current)
    with factory() as db:
        operation=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==holder['intent']['operation_id']).one()
        operation.payload_sha256=payload_hash
        source=db.query(TenantSetting).filter(TenantSetting.setting_key==registry._key('connection','outlook')).one()
        source.setting_value=registry._json(current)
        for audit in db.query(AuditLog).filter(AuditLog.resource=='connection').all():
            metadata=json.loads(audit.metadata_json)
            if metadata.get('result_digest')==old_digest:
                metadata['result_digest']=new_digest;audit.metadata_json=registry._json(metadata)
        db.commit()
    before=fingerprint(factory);calls=list(provider['calls'])
    assert public(client)['delivery_status']=='unverified'
    assert replace(catchup_world,body).status_code==503
    assert fingerprint(factory)==before and provider['calls']==calls
