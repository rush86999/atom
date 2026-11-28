"""Atomic intent/claim proof uses the existing source/audit/operation stores."""
import asyncio
import uuid
import pytest
from core import outbound_operation_claim as operations
from core import workflow_event_source_registration as registry
from core import workflow_event_source_renewal as renewal
from core.workflow_event_source_enrollment import enroll_source
from core.workflow_event_source_receipt import enrollment_material
from core.models import TaskOperationRecord, TenantSetting, AuditLog, User
from tests.test_workflow_event_source_renewal import due_world, document, count
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


def test_prepare_commits_exact_claim_pointer_without_provider_call(enrollment_world):
    factory, params, _, provider = enrollment_world
    first = registry.prepare_source_registration(**params, allocate_operation=True)
    assert registry.prepare_source_registration(**params, allocate_operation=True) == first
    _, digest = enrollment_material(first)
    with factory() as db:
        row = db.query(TaskOperationRecord).one()
        assert row.id == first['enrollment_claim']['record_id']
        assert row.payload_sha256 == digest == first['enrollment_claim']['payload_sha256']
        assert row.operation_id == first['operation_id'] and row.status == operations.CLAIMED
        assert db.query(TenantSetting).count() == db.query(AuditLog).count() == 1
    assert provider['calls'] == []
    assert 'enrollment_claim' not in registry.public_registration(first)


def test_audit_failure_rolls_back_new_source_and_original_claim(enrollment_world,monkeypatch):
    factory, params, _, provider = enrollment_world
    def fail(**kwargs): raise RuntimeError('synthetic preparation audit unavailable')
    monkeypatch.setattr(registry,'AuditLog',fail)
    with pytest.raises(registry.SourceRegistrationError):
        registry.prepare_source_registration(**params,allocate_operation=True)
    with factory() as db:
        assert db.query(TaskOperationRecord).count() == db.query(TenantSetting).count() == db.query(AuditLog).count() == 0
    assert provider['calls'] == []


def test_staging_never_commits_or_rolls_back_caller_edits(enrollment_world):
    factory, _, _, _ = enrollment_world
    with factory() as db:
        old = db.get(User,'owner').first_name
        db.get(User,'owner').first_name = 'caller-owned edit'
        row = operations.allocate_generic_operation_record(db,workspace_id='workspace',tenant_id='tenant',
            operation_id='staged-only',action='synthetic',payload_hash='0'*64)
        assert row.id and row in db.new and db.get(User,'owner').first_name == 'caller-owned edit'
        db.rollback()
    with factory() as db:
        assert db.get(User,'owner').first_name == old and db.query(TaskOperationRecord).count() == 0


def corrupt_original(factory,record_id,kind):
    with factory() as db:
        row = db.get(TaskOperationRecord,record_id)
        if kind == 'moved_all':
            row.workspace_id='peer-workspace';row.tenant_id='peer-tenant'
            row.operation_id='peer-operation';row.run_id='peer-run';row.idempotency_key='peer-key'
        else:
            material={key:getattr(row,key) for key in ('workspace_id','tenant_id','operation_id','run_id',
                'idempotency_key','operation_type','payload_sha256','status','result_json')}
            db.delete(row);db.flush()
            if kind == 'replaced':db.add(TaskOperationRecord(id=str(uuid.uuid4()),**material))
        db.commit()


@pytest.mark.parametrize('kind',['missing','moved_all','replaced'])
def test_enrollment_never_adopts_lost_or_replaced_claim(enrollment_world,kind):
    factory,params,args,provider=enrollment_world
    before=registry.prepare_source_registration(**params,allocate_operation=True)
    corrupt_original(factory,before['enrollment_claim']['record_id'],kind)
    result=asyncio.run(enroll_source(**args))
    assert result['effect']=='unknown' and result['operation_id']==before['operation_id'],result
    assert count(provider,'POST')==0
    with factory() as db:assert db.query(TaskOperationRecord).count()==(0 if kind=='missing' else 1)


@pytest.mark.parametrize('kind',['missing','moved_all','replaced'])
def test_renewal_never_adopts_lost_or_replaced_claim(due_world,kind):
    factory,args,provider,original,call=due_world
    pending=renewal._prepare(original,args['adapter'],call['now'],factory)
    corrupt_original(factory,pending['pending_lease_claim']['record_id'],kind)
    result=asyncio.run(renewal.renew_source(**call))
    assert result['effect']=='unknown' and result['renewal_operation_id']==pending['pending_lease']['operation_id'],result
    assert document(factory)==pending and count(provider,'PATCH')==0
    with factory() as db:assert db.query(TaskOperationRecord).count()==(1 if kind=='missing' else 2)


def test_renewal_audit_failure_rolls_back_new_claim_and_intent(due_world,monkeypatch):
    factory,args,provider,original,call=due_world
    def fail(*args,**kwargs):raise RuntimeError('synthetic audit unavailable')
    monkeypatch.setattr(renewal,'_audit',fail)
    with pytest.raises(RuntimeError):renewal._prepare(original,args['adapter'],call['now'],factory)
    assert document(factory)==original and count(provider,'PATCH')==0
    with factory() as db:assert db.query(TaskOperationRecord).count()==1


def test_current_lease_rejects_replaced_physical_claim(due_world):
    factory,_,provider,_,call=due_world
    assert asyncio.run(renewal.renew_source(**call))['status']=='renewed'
    lease=document(factory)['current_lease']
    corrupt_original(factory,lease['claim']['record_id'],'replaced')
    with pytest.raises(registry.SourceRegistrationError):
        registry.read_delivery_registration(call['connection_id'],call['registration_id'],db_factory=factory)
    assert count(provider,'PATCH')==1


def test_commit_constraint_failure_rolls_back_all_co_staged_rows(enrollment_world,monkeypatch):
    factory,params,_,provider=enrollment_world
    with factory() as db:
        db.add(AuditLog(id='existing-control',event_type='synthetic_control',security_level='INFO',
            threat_level='NONE',description='Synthetic retained control',user_id='owner',
            tenant_id='tenant',workspace_id='workspace',action='control',resource='connection',
            success=True,metadata_json='{}'))
        db.commit()
    original=registry.AuditLog
    monkeypatch.setattr(registry,'AuditLog',lambda **kwargs:original(id='existing-control',**kwargs))
    with pytest.raises(registry.SourceRegistrationError):
        registry.prepare_source_registration(**params,allocate_operation=True)
    with factory() as db:
        assert db.query(TaskOperationRecord).count()==db.query(TenantSetting).count()==0
        assert db.query(AuditLog).count()==1
    assert provider['calls']==[]


def test_missing_between_inspection_and_generic_claim_cannot_reallocate(enrollment_world,monkeypatch):
    factory,params,args,provider=enrollment_world
    prepared=registry.prepare_source_registration(**params,allocate_operation=True)
    claim=operations.claim_generic_operation
    def peer(**kwargs):
        with factory() as db:
            db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==prepared['operation_id']).delete()
            db.commit()
        return claim(**kwargs)
    monkeypatch.setattr(operations,'claim_generic_operation',peer)
    result=asyncio.run(enroll_source(**args))
    assert result['effect']=='unknown'
    assert sum(c[0]=='POST' for c in provider['calls'])==0
    with factory() as db:assert db.query(TaskOperationRecord).count()==0
