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
        receipt=dict(row.result_json);receipt['generation']=True;row.result_json=receipt;db.commit()
    before=fingerprint(factory);calls=list(provider['calls'])
    assert public(client)['delivery_status']=='unverified'
    assert fingerprint(factory)==before and provider['calls']==calls
