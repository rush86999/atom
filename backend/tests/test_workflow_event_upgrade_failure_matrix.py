"""Late authority and atomic receipt failures at the actual native cutover seam."""
import pytest
from core import workflow_event_source_upgrade as upgrade
from core import workflow_event_source_registration as registry
from core import outbound_operation_claim as operations
from core.models import User, TaskOperationRecord, AuditLog
from tests.test_workflow_event_upgrade_creation_contract import deleted, create
from tests.test_workflow_event_upgrade_deletion_contract import prepared, wire, run
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


@pytest.mark.parametrize('stage', ['delete', 'create'])
def test_authority_change_during_native_read_cannot_dispatch(stage, http_world):
    if stage == 'delete':
        client, factory, provider, adapter, old, body = prepared(http_world)
        wire(provider, adapter, 'confirmed')
    else:
        client, factory, provider, adapter, old, body, original = deleted(http_world)
    inspect = adapter.inspect_subscription
    async def deactivate(*args, **kwargs):
        state = await inspect(*args, **kwargs)
        with factory() as db:
            db.get(User, 'owner').is_active = False
            db.commit()
        return state
    adapter.inspect_subscription = deactivate
    calls = list(provider['calls'])
    result = (run if stage == 'delete' else create)(factory, adapter, old)
    assert result['status'] == ('delete_confirmation_pending' if stage == 'delete' else 'effect_unknown')
    assert result['do_not_repeat'] is True
    assert sum(c[0] in ('POST', 'DELETE') for c in provider['calls']) == sum(c[0] in ('POST', 'DELETE') for c in calls)
    with factory() as db:
        assert db.get(User, 'owner').is_active is False
        assert db.query(TaskOperationRecord).filter_by(operation_id=upgrade._id(old, stage)).one().status == operations.CLAIMED
        assert db.get(AuditLog, upgrade._id(old, stage + '-audit')) is None


def test_creation_audit_failure_leaves_unknown_and_signed_reconciliation_never_reposts(http_world, monkeypatch):
    client, factory, provider, adapter, old, body, original = deleted(http_world)
    real = upgrade._creation_fields
    def unavailable(document):
        raise RuntimeError('synthetic creation audit unavailable')
    monkeypatch.setattr(upgrade, '_creation_fields', unavailable)
    assert create(factory, adapter, old)['status'] == 'committed_unverified'
    current = registry.read_delivery_registration('connection', old['operation_id'], db_factory=factory)
    assert current['enabled'] is False and 'current_contract' not in current
    with factory() as db:
        assert db.query(TaskOperationRecord).filter_by(operation_id=upgrade._id(old, 'create')).one().status == operations.DISPATCHING
        assert db.get(AuditLog, upgrade._id(old, 'create-audit')) is None
    monkeypatch.setattr(upgrade, '_creation_fields', real)
    posted = [c[2] for c in provider['calls'] if c[0] == 'POST' and c[1].endswith('/subscriptions')][-1]
    assert create(factory, adapter, old, observed_subscription_id='canonical-subscription', observed_state=posted['clientState'])['status'] == 'registered'
    assert sum(c[0] == 'POST' and c[1].endswith('/subscriptions') for c in provider['calls']) == 2
    with factory() as db:
        row = db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        assert {c.name: getattr(row, c.name) for c in row.__table__.columns} == original


@pytest.mark.parametrize('field', ['resource', 'notificationUrl'])
def test_wrong_created_native_material_does_not_activate_or_repeat(http_world, field):
    client, factory, provider, adapter, old, body, original = deleted(http_world)
    read = adapter.read
    async def refuted(identifier, private):
        value = await read(identifier, private)
        if identifier == 'canonical-subscription':
            value = dict(value, **{field: 'https://foreign.invalid/target'})
        return value
    adapter.read = refuted
    assert create(factory, adapter, old)['status'] == 'committed_unverified'
    assert create(factory, adapter, old)['status'] == 'effect_unknown'
    current = registry.read_delivery_registration('connection', old['operation_id'], db_factory=factory)
    assert current['enabled'] is False and 'current_contract' not in current
    assert sum(c[0] == 'POST' and c[1].endswith('/subscriptions') for c in provider['calls']) == 2
