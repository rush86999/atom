"""Historical ownership remains required after canonical lease/transport changes."""
import asyncio
import os
import subprocess
import sys
from datetime import datetime,timedelta
from urllib.parse import urlsplit
import pytest
from core import workflow_event_source_registration as registry
from core import workflow_event_source_renewal as renewal
from core.connection_service import ConnectionService
from core.models import AuditLog,TaskOperationRecord
from core.workflow_event_source_receipt import verify_enrollment_receipt
from tests.test_workflow_event_upgrade_ownership import (
    ownership_world,verify,http_world,enrollment_world,source_world,event_db,
)
from tests.test_workflow_event_source_status import public


@pytest.fixture
def upgraded_unbound(ownership_world):
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    assert verify(ownership_world).status_code==200
    previous=adapter.service._make_graph_request.side_effect
    provider['legacy_removed']=False
    async def wire(method,url,token,data=None,**options):
        if url.endswith('/subscriptions/provider-subscription'):
            if method=='DELETE':
                provider['calls'].append((method,url,None));provider['legacy_removed']=True
                return {'status':'success','data':None}
            if method=='GET' and provider['legacy_removed']:
                provider['calls'].append((method,url,None));return {'status':'error','code':404}
        result=await previous(method,url,token,data,**options)
        if method=='POST' and url.endswith('/subscriptions'):
            assert options.get('prefer_immutable_id') is True
            result['data']['id']='owned-canonical-subscription';provider['record']['id']='owned-canonical-subscription'
        return result
    adapter.service._make_graph_request.side_effect=wire
    request=dict(registration_id=old['operation_id'],expected_contract_version=0,
        acknowledge_history_gap=True,history_mode='from_now')
    response=client.post('/api/v1/workflows/event-sources/connection/upgrade',json=request)
    assert response.status_code==200,response.text
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    origin=ConnectionService()._decrypt(current['current_contract']['intent']['origin_ciphertext'])
    assert 'provider_binding' not in origin and 'legacy_upgrade_ownership' in origin
    with factory() as db:
        verify_enrollment_receipt(db,current)
        original=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        assert {c.name:getattr(original,c.name) for c in original.__table__.columns}==frozen
    return client,factory,provider,adapter,old,current,frozen


def test_canonical_ownership_is_independently_verified_in_fresh_process(upgraded_unbound):
    client,factory,provider,adapter,old,current,frozen=upgraded_unbound
    with factory() as db:database=db.bind.url.database
    script='''
import sys
from unittest.mock import AsyncMock
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from integrations.microsoft365_service import Microsoft365Service
from core import workflow_event_source_registration as registry
from core.workflow_event_source_receipt import verify_enrollment_receipt
from core.workflow_event_source_upgrade import verify_current_contract
transport=AsyncMock(side_effect=AssertionError('Native transport forbidden'))
Microsoft365Service._make_graph_request=transport
engine=create_engine('sqlite:///'+sys.argv[1]);factory=lambda:Session(engine)
document=registry.read_delivery_registration('connection',sys.argv[2],db_factory=factory)
with factory() as db:
    assert verify_enrollment_receipt(db,document)==verify_current_contract(db,document)
    assert document['enabled'] is True
    db.commit()
transport.assert_not_called()
print('CANONICAL_OWNERSHIP_RESTART_VERIFIED')
engine.dispose()
'''
    before=list(provider['calls'])
    result=subprocess.run([sys.executable,'-c',script,database,old['operation_id']],
        env={**os.environ,'TESTING':'1','DATABASE_URL':'sqlite:///'+database},capture_output=True,text=True,timeout=90)
    assert result.returncode==0,result.stderr[-1500:]
    assert 'CANONICAL_OWNERSHIP_RESTART_VERIFIED' in result.stdout
    assert provider['calls']==before


def test_renewal_preserves_original_unbound_ownership(upgraded_unbound,monkeypatch):
    client,factory,provider,adapter,old,current,frozen=upgraded_unbound
    at=datetime.fromisoformat(current['prepared_at'])+timedelta(hours=60)
    class ClockMeta(type):
        def __instancecheck__(cls,value):return isinstance(value,datetime)
    class Clock(datetime,metaclass=ClockMeta):
        @classmethod
        def now(cls,tz=None):return at.astimezone(tz) if tz else at.replace(tzinfo=None)
    monkeypatch.setattr('core.workflow_event_source_adapters.datetime',Clock)
    result=asyncio.run(renewal.renew_source('connection',old['operation_id'],adapter,db_factory=factory,now=at))
    assert result['status']=='renewed',result
    after=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    with factory() as db:verify_enrollment_receipt(db,after)
    assert after['current_contract']==current['current_contract']
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1


def test_transport_descendant_preserves_unbound_ownership_and_cutoff(upgraded_unbound):
    client,factory,provider,adapter,old,current,frozen=upgraded_unbound
    sent=[c[2] for c in provider['calls'] if c[0]=='POST' and c[1].endswith('/subscriptions')][-1]
    url=urlsplit(sent['notificationUrl'])
    notice={'subscriptionId':'owned-canonical-subscription','clientState':sent['clientState'],
        'lifecycleEvent':'subscriptionRemoved','subscriptionExpirationDateTime':provider['record']['expirationDateTime']}
    assert client.post(url.path+'?'+url.query,json={'value':[notice]}).status_code==202
    previous=adapter.service._make_graph_request.side_effect
    async def wire(method,url,token,data=None,**options):
        if method=='GET' and url.endswith('/subscriptions/owned-canonical-subscription'):
            provider['calls'].append((method,url,None));return {'status':'error','code':404}
        result=await previous(method,url,token,data,**options)
        if method=='POST' and url.endswith('/subscriptions'):
            result['data']['id']='owned-replacement-subscription';provider['record']['id']='owned-replacement-subscription'
        return result
    adapter.service._make_graph_request.side_effect=wire
    request={'registration_id':old['operation_id'],'expected_generation':0,'acknowledge_history_gap':True}
    response=client.post('/api/v1/workflows/event-sources/connection/replace',json=request)
    assert response.status_code==200,response.text
    after=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    with factory() as db:verify_enrollment_receipt(db,after)
    origin=ConnectionService()._decrypt(after['enrollment_origin'])
    assert origin['current_contract']==current['current_contract']
    before=list(provider['calls']);view=public(client)
    assert view['contract_upgrade_completed'] is True and view['history_gap_acknowledged'] is True
    assert provider['calls']==before
    assert client.post('/api/v1/workflows/event-sources/connection/replace',json=request).json()['status']=='already_applied'
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==3
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1


@pytest.mark.parametrize('missing',['ownership_audit','issuer_audit','ownership_receipt','issuer_receipt'])
def test_missing_historical_ownership_cannot_certify_canonical_status(upgraded_unbound,missing):
    client,factory,provider,adapter,old,current,frozen=upgraded_unbound
    with factory() as db:
        if missing.endswith('audit'):
            event='workflow_event_source_ownership_verified' if missing.startswith('ownership') else 'connection_credential_refreshed'
            db.delete(db.query(AuditLog).filter_by(event_type=event).one())
        else:
            action='verify_legacy_workflow_event_source_ownership' if missing.startswith('ownership') else 'refresh_connection_credentials'
            db.delete(db.query(TaskOperationRecord).filter_by(operation_type='generic:agent:'+action).one())
        db.commit()
    before=list(provider['calls']);view=public(client)
    assert view['delivery_status']=='unverified',view
    assert view.get('contract_upgrade_completed') is not True
    assert provider['calls']==before


@pytest.mark.parametrize('changes',[
    {'registration_id':''},{'registration_id':'unsafe\nregistration'},
    {'expected_contract_version':False},{'expected_contract_version':1},
    {'client_id':'untrusted-client'},{'provider_binding':{'user_id':'untrusted-user'}},
    {'acknowledge_history_gap':True},
])
def test_verification_request_rejects_coercion_and_caller_ownership_material(ownership_world,changes):
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    with factory() as db:before=(db.query(TaskOperationRecord).count(),db.query(AuditLog).count())
    calls=list(provider['calls'])
    response=client.post('/api/v1/workflows/event-sources/connection/verify-upgrade-ownership',json=dict(body,**changes))
    assert response.status_code==422,response.text
    assert provider['calls']==calls
    with factory() as db:assert before==(db.query(TaskOperationRecord).count(),db.query(AuditLog).count())


@pytest.mark.parametrize('missing_proof',[False,True])
def test_unbound_catchup_requires_ownership_and_preserves_original_cutoff(upgraded_unbound,missing_proof):
    import json
    from datetime import timezone
    from urllib.parse import unquote
    from core.models import WorkflowExecution
    from core.workflow_event_source_catchup import catchup_source_once,_state
    from tests.test_workflow_event_source_http import save_rule
    client,factory,provider,adapter,old,current,frozen=upgraded_unbound
    save_rule(client)
    if missing_proof:
        with factory() as db:
            db.delete(db.query(AuditLog).filter_by(event_type='workflow_event_source_ownership_verified').one());db.commit()
        before=list(provider['calls'])
        with pytest.raises(registry.SourceRegistrationError):
            asyncio.run(catchup_source_once('connection',old['operation_id'],adapter,db_factory=factory))
        assert provider['calls']==before
        with factory() as db:assert db.query(WorkflowExecution).count()==0
        return
    fresh=datetime.now(timezone.utc).isoformat();previous=adapter.service._make_graph_request.side_effect
    async def delta(method,url,token,data=None,**options):
        if '/messages/delta' in url:
            assert options.get('prefer_immutable_id') is True
            return {'status':'success','data':{'value':[
                {'id':'immutable-old','createdDateTime':'2000-01-01T00:00:00Z'},
                {'id':'immutable-fresh','createdDateTime':fresh}],
                '@odata.deltaLink':'https://graph.microsoft.com/v1.0/users/mailbox-one/mailFolders/inbox-one/messages/delta?$deltatoken=owned-upgrade'}}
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
    after=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    assert _state(after)['complete'] is True
    assert after['current_contract']==current['current_contract']
    with factory() as db:
        assert db.query(WorkflowExecution).count()==1
        assert 'immutable-fresh' in json.loads(db.query(WorkflowExecution).one().input_data)['event']['provider_event_id']
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2
