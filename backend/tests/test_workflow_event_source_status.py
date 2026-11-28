"""The actual source catalogue must distinguish a durable missed report."""
from tests.test_workflow_event_source_http import http_world,setup_source
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_lifecycle import report


def test_missed_source_status_exposes_pending_recovery_without_provider_io(http_world):
    client,_,provider,_,_=http_world
    _,callback,content=setup_source(client,provider)
    assert client.post(callback,json={'value':[report(provider,content,'missed')]}).status_code==202
    before=list(provider['calls'])
    response=client.get('/api/v1/workflows/event-sources')
    assert response.status_code==200,response.text
    registration=response.json()['sources'][0]['registration']
    assert provider['calls']==before
    assert registration.get('recovery_status')=='pending', registration
