"""Exact-target deletion is a separate operation, never replayed after uncertainty."""
import asyncio
import pytest
from core import workflow_event_source_registration as registry
from core import outbound_operation_claim as operations
from core.models import TaskOperationRecord, AuditLog
from core.workflow_event_source_upgrade import reconcile_legacy_deletion, _id
from tests.test_workflow_event_source_upgrade_preparation import legacy
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


def prepared(http_world):
    client,factory,provider,adapter,old,body=legacy(http_world)
    from core.workflow_event_source_upgrade import prepare_contract_upgrade
    result=asyncio.run(prepare_contract_upgrade(actor_id='owner',connection_id='connection',adapter=adapter,db_factory=factory,**body))
    assert result['status']=='upgrade_prepared',result
    return client,factory,provider,adapter,old,body


def run(factory,adapter,old):
    return asyncio.run(reconcile_legacy_deletion(actor_id='owner',connection_id='connection',
        registration_id=old['operation_id'],adapter=adapter,db_factory=factory))


def wire(provider,adapter,mode):
    previous=adapter.service._make_graph_request.side_effect
    provider['removed']=False
    async def request(method,url,token,data=None,**options):
        if url.endswith('/subscriptions/provider-subscription'):
            if method=='DELETE':
                provider['calls'].append((method,url,None))
                if mode!='pending': provider['removed']=True
                if mode=='lost_response': raise TimeoutError('synthetic lost delete confirmation')
                return {'status':'success','data':None}
            if method=='GET':
                if mode=='outage': return {'status':'error','code':503}
                if provider['removed']:
                    provider['calls'].append((method,url,None));return {'status':'error','code':404}
        return await previous(method,url,token,data,**options)
    adapter.service._make_graph_request.side_effect=request


@pytest.mark.parametrize('mode',['confirmed','lost_response'])
def test_delete_confirmation_and_timeout_reconcile_without_second_delete(http_world,mode):
    client,factory,provider,adapter,old,body=prepared(http_world)
    wire(provider,adapter,mode)
    result=run(factory,adapter,old)
    assert result['status']=='legacy_absence_verified',result
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    assert current['enabled'] is False
    with factory() as db:
        row=db.query(TaskOperationRecord).filter_by(operation_id=_id(old,'delete')).one()
        assert row.status==operations.SUCCEEDED
        assert row.result_json['subscription_id']=='provider-subscription'
        assert db.get(AuditLog,_id(old,'delete-audit')) is not None
        assert db.query(TaskOperationRecord).filter_by(operation_id=_id(old,'create')).one().status==operations.CLAIMED
    assert run(factory,adapter,old)['status']=='legacy_absence_verified'
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==1
    from core.workflow_event_source_upgrade import prepare_contract_upgrade
    replay=asyncio.run(prepare_contract_upgrade(actor_id='owner',connection_id='connection',adapter=adapter,db_factory=factory,**body))
    assert replay['verification']['native_effect']=='absent'


def test_uncertain_delete_never_repeats_when_target_still_present(http_world):
    client,factory,provider,adapter,old,body=prepared(http_world)
    wire(provider,adapter,'pending')
    assert run(factory,adapter,old)['status']=='delete_confirmation_pending'
    assert run(factory,adapter,old)['status']=='delete_confirmation_pending'
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1
    with factory() as db:
        assert db.query(TaskOperationRecord).filter_by(operation_id=_id(old,'delete')).one().status==operations.UNCERTAIN_EFFECT
    provider['removed']=True
    assert run(factory,adapter,old)['status']=='legacy_absence_verified'
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1


def test_native_outage_is_not_absence_and_does_not_dispatch(http_world):
    client,factory,provider,adapter,old,body=prepared(http_world)
    wire(provider,adapter,'outage')
    assert run(factory,adapter,old)['status']=='delete_confirmation_pending'
    assert not any(c[0]=='DELETE' for c in provider['calls'])
    with factory() as db:
        assert db.query(TaskOperationRecord).filter_by(operation_id=_id(old,'delete')).one().status==operations.CLAIMED


def test_missing_deletion_audit_cannot_certify_or_repeat_effect(http_world):
    client,factory,provider,adapter,old,body=prepared(http_world)
    wire(provider,adapter,'confirmed');assert run(factory,adapter,old)['status']=='legacy_absence_verified'
    with factory() as db:
        db.delete(db.get(AuditLog,_id(old,'delete-audit')));db.commit()
    calls=list(provider['calls'])
    with pytest.raises(registry.SourceRegistrationError): run(factory,adapter,old)
    assert provider['calls']==calls


def test_audit_failure_preserves_unknown_dispatch_and_reconciles_without_delete_replay(http_world,monkeypatch):
    client,factory,provider,adapter,old,body=prepared(http_world)
    wire(provider,adapter,'confirmed')
    from core import workflow_event_source_upgrade as upgrade
    real=upgrade._deletion_audit_fields
    def fail_once(document):
        raise RuntimeError('synthetic audit unavailable')
    monkeypatch.setattr(upgrade,'_deletion_audit_fields',fail_once)
    assert run(factory,adapter,old)['status']=='delete_confirmation_pending'
    with factory() as db:
        assert db.query(TaskOperationRecord).filter_by(operation_id=_id(old,'delete')).one().status==operations.DISPATCHING
        assert db.get(AuditLog,_id(old,'delete-audit')) is None
    monkeypatch.setattr(upgrade,'_deletion_audit_fields',real)
    assert run(factory,adapter,old)['status']=='legacy_absence_verified'
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1


def test_wrong_native_target_material_refuses_before_delete(http_world):
    client,factory,provider,adapter,old,body=prepared(http_world)
    wire(provider,adapter,'confirmed')
    provider['record']['notificationUrl']='https://foreign.invalid/callback'
    with pytest.raises(registry.SourceRegistrationError): run(factory,adapter,old)
    assert not any(c[0]=='DELETE' for c in provider['calls'])
    with factory() as db:
        assert db.query(TaskOperationRecord).filter_by(operation_id=_id(old,'delete')).one().status==operations.CLAIMED
