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
