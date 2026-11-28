"""Known-never-dispatched plans must recover after scoped reconnection."""
from tests.test_workflow_event_source_replacement import removed, replace
from tests.test_workflow_event_source_catchup import catchup_world, document
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from core import outbound_operation_claim as operations
from core.connection_service import ConnectionService
from core.models import UserConnection, TaskOperationRecord


def test_never_dispatched_plan_recovers_after_same_native_account_reconnection(catchup_world, monkeypatch):
    body = removed(catchup_world)
    client, factory, provider, _, _, _, _ = catchup_world
    real = operations.mark_status

    def lose_dispatch(record_id, status, **kwargs):
        if status == operations.DISPATCHING:
            return False
        return real(record_id, status, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(operations, 'mark_status', lose_dispatch)
        first = replace(catchup_world, body)
    assert first.status_code == 503, first.text
    first_id = first.json()['replacement_operation_id']
    with factory() as db:
        operation = db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id == first_id).one()
        assert operation.status == operations.CLAIMED
        connection = db.get(UserConnection, 'connection')
        connection.credentials = ConnectionService()._encrypt({'access_token': 'synthetic-reconnected'})
        db.commit()
    assert sum(c[0] == 'POST' for c in provider['calls']) == 1
    provider['expected_token'] = 'synthetic-reconnected'
    response = replace(catchup_world, body)
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'registered'
    assert response.json()['replacement_operation_id'] != first_id
    assert document(factory)['operation_id'] == body['registration_id']
    assert sum(c[0] == 'POST' for c in provider['calls']) == 2
    with factory() as db:
        original = db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id == first_id).one()
        assert original.status == operations.FAILED_BEFORE_EFFECT
    replay = replace(catchup_world, body)
    assert replay.status_code == 200 and replay.json()['status'] == 'already_applied'
    assert sum(c[0] == 'POST' for c in provider['calls']) == 2
