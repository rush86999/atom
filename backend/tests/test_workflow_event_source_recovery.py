"""Owner-approved rescan keeps the original source and event receipts."""
from tests.test_workflow_event_source_catchup import catchup_world, document
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from core import workflow_event_source_catchup as catchup
from core.models import WorkflowExecution


def test_owner_can_restart_expired_cursor_without_recreating_subscription(catchup_world):
    client,factory,provider,_,_,_,run=catchup_world
    assert run()['status']=='caught_up'
    original=document(factory);provider['reset']=True
    assert run()['status']=='reset_required'
    current=document(factory);revision=catchup._state(current)['revision']
    calls=list(provider['calls']);reads=list(provider['delta_reads'])
    response=client.post('/api/v1/workflows/event-sources/connection/recover',json={
        'registration_id':original['operation_id'],'expected_revision':revision,
        'acknowledge_history_gap':True})
    assert response.status_code==200,response.text
    assert provider['calls']==calls and provider['delta_reads']==reads
    assert document(factory)['operation_id']==original['operation_id']
    provider['reset']=False
    assert run()['status']=='caught_up'
    with factory() as db:assert db.query(WorkflowExecution).count()==1
