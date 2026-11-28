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
from urllib.parse import parse_qs, urlsplit


def reconnect(factory, provider):
    with factory() as db:
        connection = db.get(UserConnection, 'connection')
        connection.credentials = ConnectionService()._encrypt({'access_token': 'synthetic-reconnected'})
        db.commit()
    provider['expected_token'] = 'synthetic-reconnected'


def test_never_dispatched_plan_recovers_after_same_native_account_reconnection(catchup_world, monkeypatch):
    body = removed(catchup_world)
    client, factory, provider, adapter, _, _, _ = catchup_world
    real = operations.mark_status
    native_attempts = []
    create = adapter.create

    async def capture_create(plan, credentials, client_state):
        native_attempts.append(parse_qs(urlsplit(plan['callback_url']).query)['delivery'][0])
        return await create(plan, credentials, client_state)

    monkeypatch.setattr(adapter, 'create', capture_create)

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
    assert sum(c[0] == 'POST' for c in provider['calls']) == 1
    assert native_attempts == []
    reconnect(factory, provider)
    response = replace(catchup_world, body)
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'registered'
    assert response.json()['replacement_operation_id'] != first_id
    assert native_attempts == [response.json()['replacement_operation_id']]
    assert document(factory)['operation_id'] == body['registration_id']
    assert sum(c[0] == 'POST' for c in provider['calls']) == 2
    with factory() as db:
        original = db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id == first_id).one()
        assert original.status == operations.FAILED_BEFORE_EFFECT
    replay = replace(catchup_world, body)
    assert replay.status_code == 200 and replay.json()['status'] == 'already_applied'
    assert native_attempts == [response.json()['replacement_operation_id']]
    assert sum(c[0] == 'POST' for c in provider['calls']) == 2


def test_reconnection_never_replans_an_uncertain_native_create(catchup_world):
    body = removed(catchup_world)
    _, factory, provider, _, _, _, _ = catchup_world
    provider['transport_timeout'] = True
    first = replace(catchup_world, body)
    assert first.status_code == 503 and first.json()['effect'] == 'unknown'
    first_id = first.json()['replacement_operation_id']
    with factory() as db:
        original = db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id == first_id).one()
        assert original.status == operations.UNCERTAIN_EFFECT
    reconnect(factory, provider)
    second = replace(catchup_world, body)
    assert second.status_code == 503 and second.json()['effect'] == 'unknown'
    assert second.json()['replacement_operation_id'] == first_id
    assert sum(c[0] == 'POST' for c in provider['calls']) == 2
    with factory() as db:
        original = db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id == first_id).one()
        assert original.status == operations.UNCERTAIN_EFFECT
