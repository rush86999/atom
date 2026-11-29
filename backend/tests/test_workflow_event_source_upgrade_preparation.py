"""Cutover preparation is atomic and never masquerades as native activation."""
import pytest
from core import workflow_event_source_registration as registry
from core.workflow_event_source_binding import snapshot
from core.workflow_event_source_upgrade import verify_pending_upgrade
from core.models import TaskOperationRecord, WorkflowExecution
from tests.test_workflow_event_source_http import http_world,setup_source,save_rule
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


@pytest.fixture(autouse=True)
def preparation_stage_boundary(monkeypatch):
    # These six controls isolate the atomic preparation prefix. The separate
    # frozen full-upgrade contract exercises the complete public controller.
    from core import workflow_event_source_upgrade as upgrade
    monkeypatch.setattr(upgrade,'upgrade_source_contract',upgrade.prepare_contract_upgrade)


def test_prepare_freezes_cutoff_and_both_operations_without_repeating_native_effects(http_world):
    client,factory,provider,_,adapter=http_world
    with factory() as db: grant=snapshot(db,'owner','connection','outlook')
    old=registry.prepare_source_registration(actor_id='owner',connection_id='connection',source='outlook',
        event_types=['message.created'],callback_base_url='https://example.invalid/api/v1/workflows/event-sources/connection/notifications',
        provider_binding={'user_id':'mailbox-one','folder_id':'inbox-one'},credential_snapshot=grant,
        allocate_operation=True,db_factory=factory)
    _,callback,item=setup_source(client,provider);save_rule(client)
    assert client.post(callback,json={'value':[item]}).json()['admitted']==1
    with factory() as db:
        row=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        original={col.name:getattr(row,col.name) for col in row.__table__.columns}
    before=list(provider['calls'])
    body=dict(registration_id=old['operation_id'],expected_contract_version=0,
              acknowledge_history_gap=True,history_mode='from_now')
    result=client.post('/api/v1/workflows/event-sources/connection/upgrade',json=body)
    assert result.status_code==503,result.text
    assert result.json()['status']=='upgrade_prepared',result.text
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    assert current['enabled'] is False
    with factory() as db:
        intent=verify_pending_upgrade(db,current)
        assert intent['history_mode']=='from_now'
        assert len(current['pending_contract_upgrade']['claims'])==2
        row=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        assert {col.name:getattr(row,col.name) for col in row.__table__.columns}==original
        assert db.query(WorkflowExecution).count()==1
    assert client.post(callback,json={'value':[item]}).status_code==503
    repeated=client.post('/api/v1/workflows/event-sources/connection/upgrade',json=body)
    assert repeated.json()==result.json()
    assert sum(c[0] in ('POST','DELETE') for c in provider['calls'])==sum(c[0] in ('POST','DELETE') for c in before)
    assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)==current


def legacy(http_world):
    client,factory,provider,_,adapter=http_world
    with factory() as db: grant=snapshot(db,'owner','connection','outlook')
    original=registry.prepare_source_registration(actor_id='owner',connection_id='connection',source='outlook',
        event_types=['message.created'],callback_base_url='https://example.invalid/api/v1/workflows/event-sources/connection/notifications',
        provider_binding={'user_id':'mailbox-one','folder_id':'inbox-one'},credential_snapshot=grant,
        allocate_operation=True,db_factory=factory)
    setup_source(client,provider)
    document=registry.read_delivery_registration('connection',original['operation_id'],db_factory=factory)
    body=dict(registration_id=original['operation_id'],expected_contract_version=0,
              acknowledge_history_gap=True,history_mode='from_now')
    return client,factory,provider,adapter,document,body


def test_invalid_public_request_cannot_pause_source(http_world):
    client,factory,provider,adapter,old,body=legacy(http_world)
    calls=list(provider['calls'])
    for changes in ({'expected_contract_version':False},{'acknowledge_history_gap':False},
                    {'history_mode':'replay_history'},{'cutoff':'caller-selected'}):
        result=client.post('/api/v1/workflows/event-sources/connection/upgrade',json=dict(body,**changes))
        assert result.status_code==422,result.text
    assert provider['calls']==calls
    assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)==old


def test_foreign_native_binding_cannot_pause_or_allocate(http_world):
    client,factory,provider,adapter,old,body=legacy(http_world)
    from unittest.mock import AsyncMock
    adapter.resolve_delta_binding=AsyncMock(return_value={'user_id':'foreign-mailbox','folder_id':'inbox-one'})
    result=client.post('/api/v1/workflows/event-sources/connection/upgrade',json=body)
    assert result.status_code==503,result.text
    assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)==old
    with factory() as db: assert db.query(TaskOperationRecord).count()==1


def test_preparation_audit_failure_rolls_back_pause_and_both_claims(http_world,monkeypatch):
    client,factory,provider,adapter,old,body=legacy(http_world)
    from core import workflow_event_source_upgrade as upgrade
    original_write=upgrade.renewal._write
    def failed_write(*args,**kwargs):
        original_write(*args,**kwargs)
        raise RuntimeError('synthetic preparation audit failure')
    monkeypatch.setattr(upgrade.renewal,'_write',failed_write)
    result=client.post('/api/v1/workflows/event-sources/connection/upgrade',json=body)
    assert result.status_code==503,result.text
    assert result.json()['detail']['code']=='SOURCE_UPGRADE_OUTCOME_UNVERIFIED'
    assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)==old
    with factory() as db: assert db.query(TaskOperationRecord).count()==1


def test_authority_change_after_native_read_refuses_preparation(http_world):
    client,factory,provider,adapter,old,body=legacy(http_world)
    from core.models import User
    from core import workflow_event_source_renewal as renewal
    original_read=adapter.read
    async def demoted_read(*args,**kwargs):
        observed=await original_read(*args,**kwargs)
        with factory() as db:
            db.get(User,'owner').role='member';db.commit()
        return observed
    adapter.read=demoted_read
    response=client.post('/api/v1/workflows/event-sources/connection/upgrade',json=body)
    assert response.status_code==403,response.text
    assert response.json()['detail']['code']=='SOURCE_OWNER_UNAVAILABLE'
    with factory() as db:
        assert db.get(User,'owner').role=='member'
        assert registry._read_document(renewal._row(db,old))==old
        assert db.query(TaskOperationRecord).count()==1


def test_missing_original_stage_claim_never_allocates_replacement(http_world):
    client,factory,provider,adapter,old,body=legacy(http_world)
    from core import workflow_event_source_renewal as renewal
    result=client.post('/api/v1/workflows/event-sources/connection/upgrade',json=body)
    assert result.json()['status']=='upgrade_prepared'
    document=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    claim_id=document['pending_contract_upgrade']['claims']['delete']['record_id']
    with factory() as db:
        db.delete(db.get(TaskOperationRecord,claim_id));db.commit()
    calls=list(provider['calls'])
    refused=client.post('/api/v1/workflows/event-sources/connection/upgrade',json=body)
    assert refused.status_code==503,refused.text
    assert provider['calls']==calls
    with factory() as db:
        assert registry._read_document(renewal._row(db,old))==document
        assert db.get(TaskOperationRecord,claim_id) is None
        assert db.query(TaskOperationRecord).count()==2
