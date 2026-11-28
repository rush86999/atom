"""Source lifecycle writes must not invalidate unchanged cursor proof."""
from tests.test_workflow_event_source_catchup import catchup_world
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_lifecycle import report
from tests.test_workflow_event_source_status import public


def test_missed_report_after_completed_page_keeps_prior_cursor_verifiable(catchup_world):
    client,_,provider,_,callback,content,run=catchup_world
    assert run()['status']=='caught_up'
    assert client.post(callback,json={'value':[report(provider,content,'missed')]}).status_code==202
    view=public(client)
    assert view['recovery_status']=='pending',view
    assert run()['status']=='caught_up'
    assert public(client)['recovery_status']=='caught_up'
