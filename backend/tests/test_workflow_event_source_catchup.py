"""Real mounted lifecycle -> existing maintenance must recover missed work."""
import asyncio
from datetime import datetime, timezone
from core.models import WorkflowExecution
from core import workflow_event_worker as worker
from tests.test_workflow_event_source_http import http_world, setup_source, save_rule
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_lifecycle import report


def test_missed_delivery_reaches_original_workflow_through_existing_maintenance(http_world):
    client, factory, provider, principal, adapter = http_world
    _, callback, content = setup_source(client, provider)
    save_rule(client)
    provider['received_at'] = datetime.now(timezone.utc).isoformat()
    service = adapter.service
    original = service._make_graph_request.side_effect
    reads = []
    async def wire(method, url, token, data=None, **options):
        if '/messages/delta' in url:
            reads.append(url)
            return {'status': 'success', 'data': {'value': [
                {'id': 'message-one', 'createdDateTime': provider['received_at']}],
                '@odata.deltaLink': 'https://graph.microsoft.com/v1.0/users/mailbox-one/mailFolders/inbox-one/messages/delta?$deltatoken=synthetic'}}
        return await original(method, url, token, data, **options)
    service._make_graph_request.side_effect = wire
    principal['signed_in'] = False
    received = client.post(callback, json={'value': [report(provider, content, 'missed')]})
    assert received.status_code == 202, received.text
    asyncio.run(worker.maintain_source_leases_once(db_factory=factory, adapter_factory=lambda source: adapter))
    with factory() as db:
        assert db.query(WorkflowExecution).count() == 1, 'missed event still has no durable workflow reservation'
    assert reads, 'existing maintenance never reads provider catch-up'
