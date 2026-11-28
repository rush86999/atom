"""A removed delivery needs an explicit successor, preserving event identity."""
from tests.test_workflow_event_source_catchup import catchup_world, document
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_lifecycle import report
from core.models import WorkflowExecution


def test_removed_delivery_can_be_replaced_without_replaying_prior_business_work(catchup_world):
    client,factory,provider,adapter,callback,content,run=catchup_world
    assert run()['status']=='caught_up'
    original=document(factory)
    assert client.post(callback,json={'value':[report(provider,content,'subscriptionRemoved')]}).status_code==202
    prior=adapter.service._make_graph_request.side_effect
    async def wire(method,url,token,data=None,**options):
        if method=='GET' and url.endswith('/subscriptions/provider-subscription'):
            provider['calls'].append((method,url,None))
            return {'status':'error','code':404}
        response=await prior(method,url,token,data,**options)
        if method=='POST':
            response['data']['id']='provider-subscription-successor'
            provider['record']['id']='provider-subscription-successor'
        return response
    adapter.service._make_graph_request.side_effect=wire
    body={'registration_id':original['operation_id'],'expected_generation':0,'acknowledge_history_gap':True}
    response=client.post('/api/v1/workflows/event-sources/connection/replace',json=body)
    assert response.status_code==200,response.text
    assert response.json()['status']=='registered'
    assert document(factory)['operation_id']==original['operation_id']
    assert sum(call[0]=='POST' for call in provider['calls'])==2
    assert run()['status']=='caught_up'
    with factory() as db:assert db.query(WorkflowExecution).count()==1
    replay=client.post('/api/v1/workflows/event-sources/connection/replace',json=body)
    assert replay.status_code==200 and replay.json()['status']=='already_applied'
    assert sum(call[0]=='POST' for call in provider['calls'])==2

import asyncio
import copy
import json
import pytest
from core import workflow_event_source_transport as transport
from core import workflow_event_source_registration as registry
from core import outbound_operation_claim as operations
from core.models import TaskOperationRecord,AuditLog,User
from tests.test_workflow_event_source_status import fingerprint,public


def removed(world):
    client,factory,provider,adapter,callback,content,run=world
    run();original=document(factory)
    assert client.post(callback,json={'value':[report(provider,content,'subscriptionRemoved')]}).status_code==202
    prior=adapter.service._make_graph_request.side_effect
    provider['transport_records']={}
    async def wire(method,url,token,data=None,**options):
        if method=='GET' and '/subscriptions/' in url:
            identifier=url.rsplit('/',1)[-1]
            if identifier in provider.get('missing_transports',set()):
                provider['calls'].append((method,url,None))
                return {'status':'error','code':404}
            if identifier=='provider-subscription':
                provider['calls'].append((method,url,None))
                return {'status':'error','code':provider.get('old_status',404)}
            if identifier in provider['transport_records']:
                provider['calls'].append((method,url,None))
                record=copy.deepcopy(provider['transport_records'][identifier])
                if provider.get('bad_transport_read'):record['resource']='foreign-resource'
                return {'status':'success','data':record}
        if method=='POST':
            provider['calls'].append((method,url,copy.deepcopy(data)))
            if provider.get('transport_refused'):return {'status':'error','code':403}
            identifier='transport-'+str(len(provider['transport_records'])+1)
            record=dict(data,id=identifier,clientState=None)
            provider['transport_records'][identifier]=record
            if provider.get('transport_timeout'):raise TimeoutError('synthetic-private-transport-failure')
            return {'status':'success','data':copy.deepcopy(record)}
        return await prior(method,url,token,data,**options)
    adapter.service._make_graph_request.side_effect=wire
    return {'registration_id':original['operation_id'],'expected_generation':0,'acknowledge_history_gap':True}


def replace(world,body):return world[0].post('/api/v1/workflows/event-sources/connection/replace',json=body)


@pytest.mark.parametrize('status',[401,403,429,500,503])
def test_unavailable_original_target_never_authorizes_recreation(catchup_world,status):
    body=removed(catchup_world);factory=catchup_world[1];provider=catchup_world[2];provider['old_status']=status
    before=fingerprint(factory);response=replace(catchup_world,body)
    assert response.status_code==409,response.text
    assert fingerprint(factory)==before and sum(c[0]=='POST' for c in provider['calls'])==1


def test_unknown_create_never_repeats_and_signed_callback_reconciles(catchup_world):
    client,factory,provider,_,_,_,_=catchup_world
    body=removed(catchup_world);provider['transport_timeout']=True
    first=replace(catchup_world,body)
    assert first.status_code==503 and first.json()['status']=='effect_unknown',first.text
    retry=replace(catchup_world,body)
    assert retry.status_code==503 and retry.json()['replacement_operation_id']==first.json()['replacement_operation_id']
    assert sum(c[0]=='POST' for c in provider['calls'])==2
    from urllib.parse import urlsplit
    data=[c[2] for c in provider['calls'] if c[0]=='POST'][-1]
    url=urlsplit(data['notificationUrl'])
    callback={'subscriptionId':'transport-1','clientState':data['clientState'],
        'changeType':'created','resourceData':{'id':'message-one'}}
    response=client.post(url.path+'?'+url.query,json={'value':[callback]})
    assert response.status_code==200,response.text
    assert response.json()['duplicates']==1
    assert replace(catchup_world,body).json()['status']=='already_applied'
    assert document(factory)['operation_id']==body['registration_id']
    assert sum(c[0]=='POST' for c in provider['calls'])==2
    with factory() as db:assert db.query(WorkflowExecution).count()==1


@pytest.mark.parametrize('field,value',[('acknowledge_history_gap',False),('expected_generation',True),
    ('expected_generation',-1),('expected_generation','0'),('extra','refuse')])
def test_invalid_replace_request_writes_nothing(catchup_world,field,value):
    body=removed(catchup_world);body[field]=value;before=fingerprint(catchup_world[1])
    response=replace(catchup_world,body)
    assert response.status_code in (409,422) and fingerprint(catchup_world[1])==before
    assert sum(c[0]=='POST' for c in catchup_world[2]['calls'])==1


def test_refused_create_retains_original_intent_and_zero_new_subscription(catchup_world):
    body=removed(catchup_world);provider=catchup_world[2];provider['transport_refused']=True
    first=replace(catchup_world,body);assert first.status_code==409,first.text
    assert first.json()['effect']=='none'
    again=replace(catchup_world,body);assert again.json()['status']=='not_applied'
    assert again.json()['replacement_operation_id']==first.json()['replacement_operation_id']
    assert sum(c[0]=='POST' for c in provider['calls'])==2 and not provider['transport_records']


@pytest.mark.parametrize('damage',['operation_missing','claim_id','receipt','origin','original_operation'])
def test_transport_proof_loss_cannot_create_another_subscription(catchup_world,damage):
    body=removed(catchup_world);client,factory,provider,_,_,_,_=catchup_world
    first=replace(catchup_world,body);assert first.status_code==200,first.text
    current=document(factory)
    with factory() as db:
        row=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==first.json()['replacement_operation_id']).one()
        if damage=='operation_missing':db.delete(row)
        elif damage=='claim_id':row.id='foreign-row-id'
        elif damage=='receipt':row.result_json={}
        elif damage=='origin':
            from core.models import TenantSetting
            source=db.query(TenantSetting).filter(TenantSetting.setting_key==registry._key('connection','outlook')).one()
            value=json.loads(source.setting_value);value['enrollment_origin']='malformed';source.setting_value=json.dumps(value)
        else:
            original=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==body['registration_id']).one();db.delete(original)
        db.commit()
    before=fingerprint(factory);response=replace(catchup_world,body)
    assert response.status_code==503,response.text
    assert fingerprint(factory)==before and sum(c[0]=='POST' for c in provider['calls'])==2
    assert public(client)['delivery_status']=='unverified'


def test_original_enroll_replays_current_transport_without_rehashing_original_receipt(catchup_world):
    body=removed(catchup_world);client,_,provider,_,_,_,_=catchup_world
    assert replace(catchup_world,body).status_code==200
    response=client.post('/api/v1/workflows/event-sources/connection/enroll',json={})
    assert response.status_code==200 and response.json()['status']=='already_applied',response.text
    assert sum(c[0]=='POST' for c in provider['calls'])==2


def test_reconnected_foreign_provider_account_cannot_certify_unknown_transport(catchup_world):
    body=removed(catchup_world);_,factory,provider,_,_,_,_=catchup_world
    provider['transport_timeout']=True
    first=replace(catchup_world,body);assert first.status_code==503
    provider['mailbox']='foreign-mailbox'
    before=fingerprint(factory)
    again=replace(catchup_world,body)
    assert again.status_code==503 and again.json()['effect']=='unknown'
    assert fingerprint(factory)==before and sum(c[0]=='POST' for c in provider['calls'])==2


def test_removed_target_without_authoritative_absence_cannot_be_recreated(catchup_world):
    client,factory,provider,_,callback,content,run=catchup_world
    run();original=document(factory)
    assert client.post(callback,json={'value':[report(provider,content,'subscriptionRemoved')]}).status_code==202
    before=fingerprint(factory)
    response=replace(catchup_world,{'registration_id':original['operation_id'],'expected_generation':0,
        'acknowledge_history_gap':True})
    assert response.status_code==409 and fingerprint(factory)==before
    assert sum(c[0]=='POST' for c in provider['calls'])==1


def test_replacement_status_is_readonly_and_unknown_create_is_not_repeatable(catchup_world):
    body=removed(catchup_world);client,factory,provider,_,_,_,_=catchup_world
    calls=list(provider['calls']);before=fingerprint(factory)
    view=public(client)
    assert view['replacement_allowed'] is True and view['delivery_generation']==0
    assert provider['calls']==calls and fingerprint(factory)==before
    provider['transport_timeout']=True
    assert replace(catchup_world,body).status_code==503
    calls=list(provider['calls']);before=fingerprint(factory)
    view=public(client)
    assert view['delivery_status']=='replacement_pending' and view['replacement_continue_allowed'] is False
    assert provider['calls']==calls and fingerprint(factory)==before


def test_current_authority_change_before_transport_prepare_preserves_peer(catchup_world,monkeypatch):
    body=removed(catchup_world);_,factory,provider,adapter,_,_,_=catchup_world
    original=adapter.inspect_subscription
    async def changed(*args,**kwargs):
        result=await original(*args,**kwargs)
        with factory() as db:db.get(User,'owner').role='member';db.commit()
        return result
    monkeypatch.setattr(adapter,'inspect_subscription',changed)
    response=replace(catchup_world,body)
    assert response.status_code==403,response.text
    assert sum(c[0]=='POST' for c in provider['calls'])==1
    with factory() as db:
        assert db.get(User,'owner').role=='member'
        assert db.query(TaskOperationRecord).count()==1


def test_competing_owner_requests_create_only_one_successor(catchup_world):
    body=removed(catchup_world);_,factory,provider,adapter,_,_,_=catchup_world
    args=dict(actor_id='owner',connection_id='connection',adapter=adapter,db_factory=factory,**body)
    async def race():return await asyncio.gather(transport.replace_source_transport(**args),
        transport.replace_source_transport(**args),return_exceptions=True)
    results=asyncio.run(race())
    assert any(isinstance(result,dict) and result['status'] in ('registered','already_applied') for result in results)
    assert sum(c[0]=='POST' for c in provider['calls'])==2
    assert document(factory)['current_transport']['intent']['generation']==1
    assert replace(catchup_world,body).json()['status']=='already_applied'


def test_cursor_restart_does_not_interfere_with_unknown_transport(catchup_world):
    body=removed(catchup_world);client,factory,provider,_,_,_,run=catchup_world
    provider['transport_timeout']=True
    assert replace(catchup_world,body).status_code==503
    current=document(factory)
    from core import workflow_event_source_catchup as catchup
    before=fingerprint(factory);reads=list(provider['calls'])
    response=client.post('/api/v1/workflows/event-sources/connection/recover',json={
        'registration_id':body['registration_id'],'expected_revision':catchup._state(current)['revision'],
        'acknowledge_history_gap':True})
    assert response.status_code==409 and fingerprint(factory)==before
    assert provider['calls']==reads
    assert run()['status']=='transport_pending'


def test_expired_local_lease_cannot_override_a_still_live_provider_target(catchup_world,monkeypatch):
    from datetime import datetime,timedelta
    from core import workflow_event_source_renewal as renewal
    client,factory,provider,adapter,_,_,run=catchup_world
    run();current=document(factory)
    at=renewal._time(renewal._current_plan(current,adapter)['expires_at'])+timedelta(seconds=1)
    # Another provider writer renewed it; the local plan alone is not absence.
    provider['record']['expirationDateTime']=(at+timedelta(hours=70)).isoformat()
    class ClockMeta(type):
        def __instancecheck__(cls,value):return isinstance(value,datetime)
    class Clock(datetime,metaclass=ClockMeta):
        @classmethod
        def now(cls,tz=None):return at.astimezone(tz) if tz else at.replace(tzinfo=None)
    monkeypatch.setattr(transport,'datetime',Clock)
    monkeypatch.setattr('core.workflow_event_source_adapters.datetime',Clock)
    before=fingerprint(factory)
    response=replace(catchup_world,{'registration_id':current['operation_id'],'expected_generation':0,
        'acknowledge_history_gap':True})
    assert response.status_code==409,response.text
    assert fingerprint(factory)==before and sum(c[0]=='POST' for c in provider['calls'])==1


def test_second_transport_generation_preserves_origin_and_refuses_stale_success(catchup_world):
    from urllib.parse import urlsplit
    body=removed(catchup_world);client,factory,provider,_,_,_,run=catchup_world
    first=replace(catchup_world,body);assert first.status_code==200,first.text
    original_origin=document(factory)['enrollment_origin']
    data=[c[2] for c in provider['calls'] if c[0]=='POST'][-1]
    url=urlsplit(data['notificationUrl'])
    notice={'subscriptionId':'transport-1','clientState':data['clientState'],
        'lifecycleEvent':'subscriptionRemoved',
        'subscriptionExpirationDateTime':provider['transport_records']['transport-1']['expirationDateTime']}
    assert client.post(url.path+'?'+url.query,json={'value':[notice]}).status_code==202
    provider['missing_transports']={'transport-1'}
    second=replace(catchup_world,dict(body,expected_generation=1))
    assert second.status_code==200,second.text
    current=document(factory)
    assert current['operation_id']==body['registration_id'] and current['enrollment_origin']==original_origin
    assert current['current_transport']['intent']['generation']==2 and len(current['transport_history'])==1
    assert run()['status']=='caught_up'
    before=fingerprint(factory)
    stale=replace(catchup_world,body)
    assert stale.status_code==503 and stale.json()['status']=='superseded'
    assert stale.json()['replacement_operation_id']==first.json()['replacement_operation_id']
    assert stale.json()['do_not_repeat'] is True and fingerprint(factory)==before
    assert sum(c[0]=='POST' for c in provider['calls'])==3
    with factory() as db:assert db.query(WorkflowExecution).count()==1


def test_current_transport_replay_requires_fresh_exact_native_target(catchup_world):
    body=removed(catchup_world);factory=catchup_world[1];provider=catchup_world[2]
    first=replace(catchup_world,body);assert first.status_code==200
    provider['bad_transport_read']=True
    before=fingerprint(factory)
    replay=replace(catchup_world,body)
    assert replay.status_code==503 and replay.json()['status']=='committed_unverified'
    assert replay.json()['effect']=='committed' and replay.json()['do_not_repeat'] is True
    assert replay.json()['replacement_operation_id']==first.json()['replacement_operation_id']
    assert fingerprint(factory)==before and sum(c[0]=='POST' for c in provider['calls'])==2


@pytest.mark.parametrize('field',['event_observation_version','event_reservation_version'])
@pytest.mark.parametrize('value',[True,1.0])
def test_canonical_contract_types_are_checked_beyond_self_consistent_audit_hashes(catchup_world,field,value):
    from core.models import TenantSetting
    body=removed(catchup_world);factory=catchup_world[1];provider=catchup_world[2]
    current=document(factory);before_digest=registry._digest(current);current[field]=value
    after_digest=registry._digest(current)
    with factory() as db:
        row=db.query(TenantSetting).filter(TenantSetting.setting_key==registry._key('connection','outlook')).one()
        row.setting_value=registry._json(current)
        for audit in db.query(AuditLog).filter(AuditLog.resource=='connection').all():
            metadata=json.loads(audit.metadata_json)
            if metadata.get('result_digest')==before_digest:
                metadata['result_digest']=after_digest;audit.metadata_json=registry._json(metadata)
        db.commit()
    before=fingerprint(factory);calls=list(provider['calls'])
    response=replace(catchup_world,body)
    assert response.status_code==409 and response.json()['detail']['code']=='SOURCE_TRANSPORT_NOT_AVAILABLE'
    assert fingerprint(factory)==before and provider['calls']==calls
