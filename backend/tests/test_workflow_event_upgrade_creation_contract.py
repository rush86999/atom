"""Canonical native creation joins a new receipt without changing legacy proof."""
import asyncio
import copy
import json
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


def test_existing_maintenance_resumes_confirmed_absence_without_another_owner_post(http_world):
    client,factory,provider,adapter,old,body,before=deleted(http_world)
    from core.workflow_event_worker import maintain_source_leases_once
    asyncio.run(maintain_source_leases_once(db_factory=factory,adapter_factory=lambda source:adapter))
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    assert current['enabled'] is True and current['provider_subscription_id']=='canonical-subscription'
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2


def test_existing_maintenance_unknown_create_is_sql_only(http_world):
    client,factory,provider,adapter,old,body,before=deleted(http_world)
    from core.workflow_event_worker import maintain_source_leases_once
    provider['creation_timeout']=True
    assert create(factory,adapter,old)['status']=='effect_unknown'
    calls=list(provider['calls'])
    asyncio.run(maintain_source_leases_once(db_factory=factory,adapter_factory=lambda source:adapter))
    assert provider['calls']==calls


def test_catchup_uses_same_cutoff_and_covers_old_observation_without_business_replay(http_world):
    client,factory,provider,adapter,old,body,before=deleted(http_world)
    from tests.test_workflow_event_source_http import save_rule
    from core.workflow_event_source_catchup import catchup_source_once,_state
    from core.models import WorkflowExecution
    from datetime import datetime,timezone
    from urllib.parse import urlsplit,unquote
    save_rule(client)
    assert create(factory,adapter,old)['status']=='registered'
    fresh=datetime.now(timezone.utc).isoformat();previous=adapter.service._make_graph_request.side_effect
    async def delta(method,url,token,data=None,**options):
        if '/messages/delta' in url:
            assert options.get('prefer_immutable_id') is True
            return {'status':'success','data':{'value':[
                {'id':'immutable-old','createdDateTime':'2000-01-01T00:00:00Z'},
                {'id':'immutable-fresh','createdDateTime':fresh}],
                '@odata.deltaLink':'https://graph.microsoft.com/v1.0/users/mailbox-one/mailFolders/inbox-one/messages/delta?$deltatoken=upgrade-test'}}
        if '/messages/immutable-' in url:
            assert options.get('prefer_immutable_id') is True
            identifier=unquote(urlsplit(url).path.rsplit('/',1)[-1])
            return {'status':'success','data':{'id':identifier,'subject':'invoice',
                'body':{'contentType':'text','content':'Synthetic source text'},
                'receivedDateTime':'2000-01-01T00:00:00Z' if identifier=='immutable-old' else fresh}}
        return await previous(method,url,token,data,**options)
    adapter.service._make_graph_request.side_effect=delta
    result=asyncio.run(catchup_source_once('connection',old['operation_id'],adapter,db_factory=factory))
    assert result['status']=='caught_up',result
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    assert _state(current)['complete'] is True
    with factory() as db:
        assert db.query(WorkflowExecution).count()==1
        assert 'immutable-fresh' in json.loads(db.query(WorkflowExecution).one().input_data)['event']['provider_event_id']


def test_ordinary_enrollment_replays_current_contract_without_rehashing_legacy_operation(http_world):
    client,factory,provider,adapter,old,body,before=deleted(http_world)
    assert create(factory,adapter,old)['status']=='registered'
    calls=list(provider['calls'])
    replay=client.post('/api/v1/workflows/event-sources/connection/enroll',json={})
    assert replay.status_code==200,replay.text
    assert replay.json()['status']=='already_applied',replay.text
    assert sum(c[0] in ('POST','DELETE') for c in provider['calls'])==sum(c[0] in ('POST','DELETE') for c in calls)
    with factory() as db:
        original=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        assert {c.name:getattr(original,c.name) for c in original.__table__.columns}==before


def test_ordinary_enrollment_cannot_certify_another_native_account(http_world):
    client,factory,provider,adapter,old,body,before=deleted(http_world)
    assert create(factory,adapter,old)['status']=='registered'
    provider['mailbox']='foreign-mailbox'
    calls=list(provider['calls'])
    replay=client.post('/api/v1/workflows/event-sources/connection/enroll',json={})
    assert replay.status_code==503,replay.text
    assert replay.json()['status']=='credentials_unavailable'
    assert sum(c[0] in ('POST','DELETE') for c in provider['calls'])==sum(c[0] in ('POST','DELETE') for c in calls)


@pytest.mark.parametrize('foreign_account',[False,True])
def test_restored_grant_can_only_confirm_original_unknown_create_in_same_native_account(http_world,foreign_account):
    client,factory,provider,adapter,old,body,before=deleted(http_world)
    from core.models import UserConnection
    from urllib.parse import urlsplit
    provider['creation_timeout']=True
    assert create(factory,adapter,old)['status']=='effect_unknown'
    created=[c[2] for c in provider['calls'] if c[0]=='POST' and c[1].endswith('/subscriptions')][-1]
    with factory() as db:
        db.get(UserConnection,'connection').credentials=ConnectionService()._encrypt({'access_token':'returned-synthetic'})
        db.commit()
    provider['expected_token']='returned-synthetic'
    if foreign_account: provider['mailbox']='foreign-mailbox'
    callback=urlsplit(created['notificationUrl'])
    item={'subscriptionId':'canonical-subscription','clientState':created['clientState'],
          'changeType':'created','resourceData':{'id':'message-one'}}
    response=client.post(callback.path+'?'+callback.query,json={'value':[item]})
    assert response.status_code==(503 if foreign_account else 200),response.text
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    assert current['enabled'] is (not foreign_account)
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2


def test_changed_grant_cannot_dispatch_a_still_claimed_creation(http_world):
    client,factory,provider,adapter,old,body,before=deleted(http_world)
    from core.models import UserConnection
    with factory() as db:
        db.get(UserConnection,'connection').credentials=ConnectionService()._encrypt({'access_token':'returned-synthetic'})
        db.commit()
    provider['expected_token']='returned-synthetic'
    calls=list(provider['calls'])
    with pytest.raises(registry.SourceRegistrationError,match='SOURCE_AUTHORITY_CHANGED'):
        create(factory,adapter,old)
    assert provider['calls']==calls
    with factory() as db:
        from core import outbound_operation_claim as operations
        assert db.query(TaskOperationRecord).filter_by(operation_id=_id(old,'create')).one().status==operations.CLAIMED
