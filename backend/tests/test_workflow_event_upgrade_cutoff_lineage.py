"""The user-consented from-now cutoff survives later native transport epochs."""
from datetime import datetime,timezone
from urllib.parse import urlsplit
import pytest
from core import workflow_event_source_registration as registry
from core.models import WorkflowExecution
from tests.test_workflow_event_upgrade_creation_contract import deleted
from tests.test_workflow_event_upgrade_replan import reconnect,continue_owner
from tests.test_workflow_event_source_http import http_world,save_rule
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


def replaced(http_world):
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    save_rule(client);reconnect(factory,provider)
    assert continue_owner(factory,adapter,body)['status']=='registered'
    sent=[c[2] for c in provider['calls'] if c[0]=='POST' and c[1].endswith('/subscriptions')][-1]
    url=urlsplit(sent['notificationUrl'])
    notice={'subscriptionId':'canonical-subscription','clientState':sent['clientState'],'lifecycleEvent':'subscriptionRemoved','subscriptionExpirationDateTime':provider['record']['expirationDateTime']}
    assert client.post(url.path+'?'+url.query,json={'value':[notice]}).status_code==202
    previous=adapter.service._make_graph_request.side_effect
    async def wire(method,url,token,data=None,**options):
        if method=='GET' and url.endswith('/subscriptions/canonical-subscription'):
            provider['calls'].append((method,url,None));return {'status':'error','code':404}
        result=await previous(method,url,token,data,**options)
        if method=='POST' and url.endswith('/subscriptions'):
            result['data']['id']='cutoff-successor';provider['record']['id']='cutoff-successor'
        return result
    adapter.service._make_graph_request.side_effect=wire
    request={'registration_id':old['operation_id'],'expected_generation':0,'acknowledge_history_gap':True}
    result=client.post('/api/v1/workflows/event-sources/connection/replace',json=request)
    assert result.status_code==200,result.text
    sent=[c[2] for c in provider['calls'] if c[0]=='POST' and c[1].endswith('/subscriptions')][-1]
    url=urlsplit(sent['notificationUrl'])
    return client,factory,provider,adapter,old,url,sent


@pytest.mark.parametrize('historical',[True,False])
def test_actual_callback_after_replacement_still_uses_original_cutoff(http_world,historical):
    client,factory,provider,adapter,old,url,sent=replaced(http_world)
    provider['received_at']='2000-01-01T00:00:00Z' if historical else datetime.now(timezone.utc).isoformat()
    event={'subscriptionId':'cutoff-successor','clientState':sent['clientState'],'changeType':'created','resourceData':{'id':'message-one'}}
    response=client.post(url.path+'?'+url.query,json={'value':[event]})
    assert response.status_code==200,response.text
    result=response.json()
    assert result['admitted']==(0 if historical else 1),result
    if historical:assert result['ignored']==1,result
    with factory() as db:assert db.query(WorkflowExecution).count()==(0 if historical else 1)
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==3


@pytest.mark.parametrize('damage',['missing_copy','changed_copy'])
def test_current_source_copy_cannot_override_the_verified_origin_cutoff(http_world,damage):
    import json
    from core.models import TenantSetting,AuditLog
    client,factory,provider,adapter,old,url,sent=replaced(http_world)
    document=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    before=registry._digest(document)
    if damage=='missing_copy':document.pop('current_contract')
    else:document['current_contract']['intent']['cutoff']='1999-01-01T00:00:00+00:00'
    # Coherent later source-writer material, without changing the genuine
    # canonical origin, its preparation/stage receipts or its transport proof.
    # This models a broken projection writer, not external database access.
    with factory() as db:
        row=db.query(TenantSetting).filter_by(setting_key=registry._key('connection','outlook')).one()
        row.setting_value=registry._json(document)
        for audit in db.query(AuditLog).filter_by(resource='connection').all():
            metadata=json.loads(audit.metadata_json)
            if metadata.get('result_digest')==before:
                metadata['result_digest']=registry._digest(document);audit.metadata_json=registry._json(metadata)
        db.commit()
    provider['received_at']='2000-01-01T00:00:00Z'
    event={'subscriptionId':'cutoff-successor','clientState':sent['clientState'],'changeType':'created','resourceData':{'id':'message-one'}}
    response=client.post(url.path+'?'+url.query,json={'value':[event]})
    assert response.status_code==200,response.text
    assert response.json()['admitted']==0,response.json()
    assert response.json()['ignored']==1,response.json()
    with factory() as db:assert db.query(WorkflowExecution).count()==0
    from tests.test_workflow_event_source_status import public
    view=public(client)
    assert view['contract_upgrade_completed'] is True
    assert view['history_gap_acknowledged'] is True


@pytest.mark.parametrize('damage',['missing_copy','changed_copy'])
def test_catchup_after_copy_drift_uses_same_authoritative_cutoff(http_world,damage):
    import asyncio,json
    from core.models import TenantSetting,AuditLog
    from core.workflow_event_source_catchup import catchup_source_once
    client,factory,provider,adapter,old,url,sent=replaced(http_world)
    document=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    before=registry._digest(document)
    if damage=='missing_copy':document.pop('current_contract')
    else:document['current_contract']['intent']['cutoff']='1999-01-01T00:00:00+00:00'
    with factory() as db:
        row=db.query(TenantSetting).filter_by(setting_key=registry._key('connection','outlook')).one()
        row.setting_value=registry._json(document)
        for audit in db.query(AuditLog).filter_by(resource='connection').all():
            value=json.loads(audit.metadata_json)
            if value.get('result_digest')==before:value['result_digest']=registry._digest(document);audit.metadata_json=registry._json(value)
        db.commit()
    fresh=datetime.now(timezone.utc).isoformat();previous=adapter.service._make_graph_request.side_effect
    async def delta(method,url,token,data=None,**options):
        if '/messages/delta' in url:
            return {'status':'success','data':{'value':[{'id':'immutable-old','createdDateTime':'2000-01-01T00:00:00Z'},{'id':'immutable-fresh','createdDateTime':fresh}],'@odata.deltaLink':'https://graph.microsoft.com/v1.0/users/mailbox-one/mailFolders/inbox-one/messages/delta?$deltatoken=cutoff-lineage'}}
        if '/messages/immutable-' in url:
            identifier=urlsplit(url).path.rsplit('/',1)[-1]
            return {'status':'success','data':{'id':identifier,'subject':'invoice','body':{'contentType':'text','content':'Synthetic'},'receivedDateTime':'2000-01-01T00:00:00Z' if identifier=='immutable-old' else fresh}}
        return await previous(method,url,token,data,**options)
    adapter.service._make_graph_request.side_effect=delta
    result=asyncio.run(catchup_source_once('connection',old['operation_id'],adapter,db_factory=factory))
    assert result['status']=='caught_up',result
    with factory() as db:
        assert db.query(WorkflowExecution).count()==1
        assert 'immutable-fresh' in json.loads(db.query(WorkflowExecution).one().input_data)['event']['provider_event_id']
