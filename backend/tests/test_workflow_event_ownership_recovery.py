"""Unbound ownership must survive scoped refresh without repeating native effects."""
import asyncio
from datetime import datetime,timedelta,timezone
from urllib.parse import urlsplit
import pytest
from core import workflow_event_source_registration as registry
from core import workflow_event_source_upgrade as upgrade
from core import outbound_operation_claim as operations
from core.connection_service import ConnectionService
from core.models import TaskOperationRecord,UserConnection
from core.workflow_event_source_enrollment import EnrollmentRefused
from core.workflow_event_source_receipt import verify_enrollment_receipt
from tests.test_workflow_event_upgrade_ownership import (
    ownership_world,verify,http_world,enrollment_world,source_world,event_db,
)


@pytest.mark.parametrize('mode',['known_none','unknown','foreign_issuer'])
def test_scoped_refresh_reconciles_original_unbound_cutover(ownership_world,monkeypatch,mode):
    client,factory,provider,adapter,old,body,frozen,refresh_args=ownership_world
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
            result['data']['id']='owned-recovery-subscription';provider['record']['id']='owned-recovery-subscription'
        return result
    adapter.service._make_graph_request.side_effect=wire
    common=dict(actor_id='owner',connection_id='connection',registration_id=old['operation_id'],adapter=adapter,db_factory=factory)
    consent=dict(expected_contract_version=0,acknowledge_history_gap=True,history_mode='from_now')
    asyncio.run(upgrade.prepare_contract_upgrade(**common,**consent))
    assert asyncio.run(upgrade.reconcile_legacy_deletion(**common))['status']=='legacy_absence_verified'
    original_create=adapter.create
    async def interrupted(*args,**kwargs):
        if mode=='unknown':
            await original_create(*args,**kwargs)
            raise TimeoutError('Synthetic lost creation confirmation')
        raise EnrollmentRefused('Synthetic known-none creation refusal')
    adapter.create=interrupted
    first=asyncio.run(upgrade.reconcile_canonical_creation(**common))
    assert first['status']==('effect_unknown' if mode=='unknown' else 'not_applied')
    adapter.create=original_create
    pending=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    original_intent=pending['pending_contract_upgrade']['intent']
    with factory() as db:
        deletion=db.query(TaskOperationRecord).filter_by(operation_id=upgrade._id(old,'delete')).one()
        delete_snapshot={c.name:getattr(deletion,c.name) for c in deletion.__table__.columns}
        db.get(UserConnection,'connection').expires_at=datetime.now(timezone.utc)-timedelta(minutes=1)
        db.commit()
    if mode=='foreign_issuer':monkeypatch.setenv('OWNERSHIP_TEST_CLIENT_ID','synthetic-other-issuer')
    assert asyncio.run(ConnectionService().ensure_scoped_connection_credentials(**refresh_args))['access_token']=='synthetic-owned-access'
    before_posts=sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])
    if mode=='foreign_issuer':
        with pytest.raises(registry.SourceRegistrationError,match='SOURCE_OWNERSHIP_ISSUER_REFUTED'):
            asyncio.run(upgrade.upgrade_source_contract(**common,**consent))
        assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)==pending
    elif mode=='known_none':
        result=asyncio.run(upgrade.upgrade_source_contract(**common,**consent))
        assert result['status']=='registered',result
        current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
        assert len(current['current_contract']['creation_attempts'])==1
        assert current['current_contract']['intent']==original_intent
        with factory() as db:verify_enrollment_receipt(db,current)
        assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==before_posts+1
    else:
        result=asyncio.run(upgrade.upgrade_source_contract(**common,**consent))
        assert result['status']=='effect_unknown',result
        assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)==pending
        assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==before_posts
        sent=[c[2] for c in provider['calls'] if c[0]=='POST' and c[1].endswith('/subscriptions')][-1]
        url=urlsplit(sent['notificationUrl'])
        event={'subscriptionId':'owned-recovery-subscription','clientState':sent['clientState'],
            'changeType':'created','resourceData':{'id':'message-one'}}
        response=client.post(url.path+'?'+url.query,json={'value':[event]})
        assert response.status_code==200,response.text
        current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
        assert current['enabled'] is True and current['current_contract']['intent']==original_intent
        with factory() as db:verify_enrollment_receipt(db,current)
        assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==before_posts
    with factory() as db:
        original=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        assert {c.name:getattr(original,c.name) for c in original.__table__.columns}==frozen
        deletion=db.query(TaskOperationRecord).filter_by(operation_id=upgrade._id(old,'delete')).one()
        assert {c.name:getattr(deletion,c.name) for c in deletion.__table__.columns}==delete_snapshot
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1
