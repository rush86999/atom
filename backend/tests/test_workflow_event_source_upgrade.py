"""Explicit legacy contract cutover must preserve original business receipts."""
import copy
import asyncio
from datetime import datetime,timezone
from urllib.parse import urlsplit
from core import workflow_event_source_registration as registry
from core.workflow_event_source_binding import snapshot
from core.models import TaskOperationRecord,WorkflowExecution,Notification
from tests.test_workflow_event_source_http import http_world,setup_source,save_rule
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_status import public
from tests.test_workflow_event_source_catchup import document


def test_explicit_legacy_cutover_preserves_prior_work_and_starts_at_confirmed_cutoff(http_world):
    client,factory,provider,_,adapter=http_world
    with factory() as db:grant=snapshot(db,'owner','connection','outlook')
    legacy=registry.prepare_source_registration(actor_id='owner',connection_id='connection',source='outlook',
        event_types=['message.created'],callback_base_url='https://example.invalid/api/v1/workflows/event-sources/connection/notifications',
        provider_binding={'user_id':'mailbox-one','folder_id':'inbox-one'},credential_snapshot=grant,
        allocate_operation=True,db_factory=factory)
    setup,callback,item=setup_source(client,provider);save_rule(client)
    assert public(client)['recovery_status']=='legacy_limited'
    assert client.post(callback,json={'value':[item]}).json()['admitted']==1
    with factory() as db:
        original=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==legacy['operation_id']).one()
        enrollment_before={col.name:getattr(original,col.name) for col in original.__table__.columns}
        assert db.query(WorkflowExecution).count()==1
    previous=adapter.service._make_graph_request.side_effect
    provider['legacy_removed']=False
    async def wire(method,url,token,data=None,**options):
        if url.endswith('/subscriptions/provider-subscription'):
            if method=='DELETE':
                provider['calls'].append((method,url,None));provider['legacy_removed']=True
                return {'status':'success','data':None}
            if method=='GET' and provider['legacy_removed']:
                provider['calls'].append((method,url,None));return {'status':'error','code':404}
        if method=='GET' and '/messages/immutable-' in url:
            provider['calls'].append((method,url,None))
            assert options.get('prefer_immutable_id') is True
            identifier='immutable-new' if '/messages/immutable-new' in url else 'immutable-one'
            stamp=provider['fresh_received_at'] if identifier=='immutable-new' else provider['received_at']
            return {'status':'success','data':{'id':identifier,'subject':provider['subject'],
                'body':{'contentType':'text','content':'Synthetic source text'},'receivedDateTime':stamp,'isRead':False}}
        result=await previous(method,url,token,data,**options)
        if method=='POST' and url.endswith('/subscriptions'):
            assert options.get('prefer_immutable_id') is True
            result['data']['id']='upgraded-subscription';provider['record']['id']='upgraded-subscription'
        return result
    adapter.service._make_graph_request.side_effect=wire
    body={'registration_id':legacy['operation_id'],'expected_contract_version':0,'acknowledge_history_gap':True,'history_mode':'from_now'}
    upgraded=client.post('/api/v1/workflows/event-sources/connection/upgrade',json=body)
    assert upgraded.status_code==200,upgraded.text
    assert upgraded.json()['status']=='registered'
    current=document(factory)
    assert current['operation_id']==legacy['operation_id']
    assert current['source_options']=={'message_id_type':'immutable'}
    assert current['event_observation_version']==1 and current['event_reservation_version']==1
    with factory() as db:
        original=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==legacy['operation_id']).one()
        assert {col.name:getattr(original,col.name) for col in original.__table__.columns}==enrollment_before
    created=[call[2] for call in provider['calls'] if call[0]=='POST' and call[1].endswith('/subscriptions')][-1]
    url=urlsplit(created['notificationUrl'])
    replay_event={'subscriptionId':'upgraded-subscription','clientState':created['clientState'],
        'changeType':'created','resourceData':{'id':'immutable-one'}}
    duplicate=client.post(url.path+'?'+url.query,json={'value':[replay_event]})
    assert duplicate.status_code==200 and duplicate.json()['ignored']==1,duplicate.text
    with factory() as db:assert db.query(WorkflowExecution).count()==1
    provider['fresh_received_at']=datetime.now(timezone.utc).isoformat()
    new_event=dict(replay_event,resourceData={'id':'immutable-new'})
    admitted=client.post(url.path+'?'+url.query,json={'value':[new_event]})
    assert admitted.status_code==200 and admitted.json()['admitted']==1,admitted.text
    with factory() as db:assert db.query(WorkflowExecution).count()==2
    from core.workflow_engine import WorkflowEngine
    from core.execution_state_manager import ExecutionStateManager
    from core.workflow_event_worker import process_pending_event_executions_once
    async def drain():
        engine=WorkflowEngine();engine.state_manager=ExecutionStateManager()
        assert await process_pending_event_executions_once(engine=engine)==2
        await asyncio.gather(*list(engine._background_tasks))
    asyncio.run(drain())
    with factory() as db:
        assert all(row.status=='COMPLETED' for row in db.query(WorkflowExecution).all())
        assert db.query(Notification).count()==2
        assert all(row.user_id=='owner' for row in db.query(Notification).all())
    deletes=sum(c[0]=='DELETE' for c in provider['calls'])
    creates=sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])
    repeated=client.post('/api/v1/workflows/event-sources/connection/upgrade',json=body)
    assert repeated.status_code==200 and repeated.json()['status']=='already_applied',repeated.text
    assert sum(c[0]=='DELETE' for c in provider['calls'])==deletes==1
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==creates==2
