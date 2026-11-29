"""Canonical native creation joins a new receipt without changing legacy proof."""
import asyncio
import copy
import pytest
from core import workflow_event_source_registration as registry
from core.models import TaskOperationRecord,AuditLog
from core.workflow_event_source_upgrade import reconcile_canonical_creation, verify_current_contract, _id
from core.workflow_event_source_receipt import verify_enrollment_receipt
from core.connection_service import ConnectionService
from tests.test_workflow_event_upgrade_deletion_contract import prepared,wire,run
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


def deleted(http_world):
    client,factory,provider,adapter,old,body=prepared(http_world)
    with factory() as db:
        original=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        before={c.name:getattr(original,c.name) for c in original.__table__.columns}
    wire(provider,adapter,'confirmed')
    assert run(factory,adapter,old)['status']=='legacy_absence_verified'
    previous=adapter.service._make_graph_request.side_effect
    async def native(method,url,token,data=None,**options):
        if method=='POST' and url.endswith('/subscriptions'):
            assert options.get('prefer_immutable_id') is True
            result=await previous(method,url,token,data,**options)
            if result['status']=='success':
                result['data']['id']='canonical-subscription'
                provider['record']['id']='canonical-subscription'
                if provider.get('creation_timeout'): raise TimeoutError('synthetic lost create confirmation')
            return result
        return await previous(method,url,token,data,**options)
    adapter.service._make_graph_request.side_effect=native
    return client,factory,provider,adapter,old,body,before


def create(factory,adapter,old,**observed):
    return asyncio.run(reconcile_canonical_creation(actor_id='owner',connection_id='connection',
        registration_id=old['operation_id'],adapter=adapter,db_factory=factory,**observed))


def test_canonical_activation_and_replay_preserve_original_enrollment(http_world):
    client,factory,provider,adapter,old,body,before=deleted(http_world)
    result=create(factory,adapter,old)
    assert result['status']=='registered',result
    document=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    assert document['enabled'] is True and document['provider_subscription_id']=='canonical-subscription'
    assert 'pending_contract_upgrade' not in document
    assert document['source_options']=={'message_id_type':'immutable'}
    with factory() as db:
        assert verify_current_contract(db,document)==verify_enrollment_receipt(db,document)
        original=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        assert {c.name:getattr(original,c.name) for c in original.__table__.columns}==before
    assert create(factory,adapter,old)['status']=='already_applied'
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1


def test_lost_create_confirmation_requires_signed_observation_and_never_another_post(http_world):
    client,factory,provider,adapter,old,body,before=deleted(http_world)
    provider['creation_timeout']=True
    assert create(factory,adapter,old)['status']=='effect_unknown'
    assert create(factory,adapter,old)['status']=='effect_unknown'
    assert create(factory,adapter,old,observed_subscription_id='canonical-subscription',observed_state='wrong')['status']=='effect_unknown'
    pending=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    plan=pending['pending_contract_upgrade']['intent']['plan_document']
    state=ConnectionService()._decrypt(plan['receiver_state_ciphertext'])['client_state']
    assert create(factory,adapter,old,observed_subscription_id='canonical-subscription',observed_state=state)['status']=='registered'
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2


def test_missing_original_preparation_audit_refutes_canonical_bridge(http_world):
    client,factory,provider,adapter,old,body,before=deleted(http_world)
    assert create(factory,adapter,old)['status']=='registered'
    with factory() as db:
        row=db.query(AuditLog).filter_by(event_type='workflow_event_source_upgrade_prepared',resource='connection').one()
        db.delete(row);db.commit()
    calls=list(provider['calls'])
    with pytest.raises(registry.SourceRegistrationError): create(factory,adapter,old)
    assert provider['calls']==calls


def test_real_callback_recovers_unknown_create_without_second_post(http_world):
    client,factory,provider,adapter,old,body,before=deleted(http_world)
    from tests.test_workflow_event_source_http import save_rule
    from urllib.parse import urlsplit
    save_rule(client)
    provider['creation_timeout']=True
    assert create(factory,adapter,old)['status']=='effect_unknown'
    created=[c[2] for c in provider['calls'] if c[0]=='POST' and c[1].endswith('/subscriptions')][-1]
    callback=urlsplit(created['notificationUrl'])
    endpoint=callback.path+'?'+callback.query
    item={'subscriptionId':'canonical-subscription','clientState':'wrong',
          'changeType':'created','resourceData':{'id':'message-one'}}
    calls=list(provider['calls'])
    assert client.post(endpoint,json={'value':[item]}).status_code==401
    assert provider['calls']==calls
    item['clientState']=created['clientState']
    response=client.post(endpoint,json={'value':[item]})
    assert response.status_code==200,response.text
    assert response.json()['admitted']==1,response.text
    assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)['enabled'] is True
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2
