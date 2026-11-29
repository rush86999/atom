"""Server-owned upgrade display flags are proofs of local eligibility, not effects."""
from tests.test_workflow_event_source_http import http_world,setup_source
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_upgrade_preparation import legacy
from tests.test_workflow_event_upgrade_deletion_contract import prepared
from tests.test_workflow_event_upgrade_creation_contract import deleted,create
from tests.test_workflow_event_source_status import public
from core import workflow_event_source_registration as registry
from core.models import AuditLog


def test_only_bound_verified_legacy_source_offers_upgrade(http_world):
    client,factory,provider,adapter,old,body=legacy(http_world)
    calls=list(provider['calls']);view=public(client)
    assert view['contract_upgrade_allowed'] is True and view['event_contract_version']==0
    assert view['contract_upgrade_completed'] is False
    assert provider['calls']==calls


def test_unbound_legacy_never_invents_native_ownership_for_upgrade(http_world):
    client,factory,provider,_,adapter=http_world
    old=registry.prepare_source_registration(actor_id='owner',connection_id='connection',source='outlook',
        event_types=['message.created'],callback_base_url='https://example.invalid/api/v1/workflows/event-sources/connection/notifications',
        allocate_operation=True,db_factory=factory)
    setup_source(client,provider)
    view=public(client)
    assert view['recovery_status']=='legacy_limited'
    assert view['contract_upgrade_allowed'] is False


def test_paused_upgrade_never_advertises_setup_or_completion(http_world):
    client,factory,provider,adapter,old,body=prepared(http_world)
    calls=list(provider['calls']);view=public(client)
    assert view['delivery_status']=='upgrade_pending' and view['contract_upgrade_pending'] is True
    assert view['contract_upgrade_allowed'] is False and view['setup_repeat_allowed'] is False
    assert view.get('contract_upgrade_completed') is not True
    assert provider['calls']==calls


def test_completion_flag_requires_independent_canonical_bridge(http_world):
    client,factory,provider,adapter,old,body,before=deleted(http_world)
    assert create(factory,adapter,old)['status']=='registered'
    view=public(client)
    assert view['contract_upgrade_completed'] is True and view['event_contract_version']==1
    assert view['contract_upgrade_allowed'] is False and view['history_gap_acknowledged'] is True
    with factory() as db:
        db.delete(db.query(AuditLog).filter_by(event_type='workflow_event_source_upgrade_created').one());db.commit()
    damaged=public(client)
    assert damaged['delivery_status']=='unverified'
    assert damaged.get('contract_upgrade_completed') is not True
    assert damaged.get('contract_upgrade_allowed') is not True
