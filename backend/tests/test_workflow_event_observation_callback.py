"""Callback replay must reconcile the original verified event content."""
import pytest
from core.models import WorkflowExecution
from tests.test_workflow_event_source_http import http_world, setup_source, save_rule
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db

@pytest.mark.parametrize('later', ['unchanged', 'changed', 'unavailable'])
def test_original_event_replay_uses_durable_first_observation(http_world, later):
    client, factory, provider, _, _ = http_world
    _, callback, item = setup_source(client, provider)
    save_rule(client)
    first = client.post(callback, json={'value':[item]})
    assert first.status_code == 200 and first.json()['admitted'] == 1
    if later == 'changed': provider['subject'] = 'changed after original event'
    elif later == 'unavailable': provider['content_unavailable'] = True
    retry = client.post(callback, json={'value':[item]})
    assert retry.status_code == 200 and retry.json()['duplicates'] == 1, retry.text
    with factory() as db:
        assert db.query(WorkflowExecution).count() == 1
