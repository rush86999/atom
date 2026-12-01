"""Owned operation admission precedes CAS; local effects require the winner."""
import pytest
from sqlalchemy import update
from core import outbound_operation_claim as ops
from core.models import UserConnection,TaskOperationRecord
from core.orm_transaction_ownership import caller_has_orm_writes
from tests.test_operation_transition_effect import pending
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


def test_clean_admission_and_winner_effect_share_one_transaction(pending):
    factory,record,material=pending;calls=[]
    def admit(db):
        assert not caller_has_orm_writes(db)
        calls.append('admit')
        db.execute(update(UserConnection).where(UserConnection.id=='connection').values(connection_name=UserConnection.connection_name))
    def effect(db):
        assert caller_has_orm_writes(db)
        calls.append('effect')
        db.get(UserConnection,'connection').connection_name='admitted winner'
    assert ops.mark_status(record,ops.SUCCEEDED,expected_status=ops.DISPATCHING,
        expected_payload_sha256=material,result={'proof':'admitted'},db_factory=factory,
        transition_admission=admit,transition_effect=effect)
    assert calls==['admit','effect']
    with factory() as db:
        assert db.get(UserConnection,'connection').connection_name=='admitted winner'
        row=db.get(TaskOperationRecord,record)
        assert row.status==ops.SUCCEEDED and row.result_json=={'proof':'admitted'}


def test_peer_winner_after_admission_read_rolls_back_losing_claims(pending):
    factory,record,material=pending;effects=[]
    def admit(db):
        assert ops.mark_status(record,ops.UNCERTAIN_EFFECT,expected_status=ops.DISPATCHING,
            expected_payload_sha256=material,result={'peer':'winner'},db_factory=factory)
        db.execute(update(UserConnection).where(UserConnection.id=='connection').values(connection_name='losing claim'))
    assert not ops.mark_status(record,ops.SUCCEEDED,expected_status=ops.DISPATCHING,
        expected_payload_sha256=material,result={'loser':'never'},db_factory=factory,
        transition_admission=admit,transition_effect=lambda db:effects.append('forbidden'))
    assert effects==[]
    with factory() as db:
        assert db.get(UserConnection,'connection').connection_name=='Synthetic'
        row=db.get(TaskOperationRecord,record)
        assert row.status==ops.UNCERTAIN_EFFECT and row.result_json=={'peer':'winner'}


def test_refused_admission_rolls_back_its_sql_and_skips_effect(pending):
    factory,record,material=pending;effects=[]
    def admit(db):
        db.execute(update(UserConnection).where(UserConnection.id=='connection').values(connection_name='refused'))
        return False
    assert not ops.mark_status(record,ops.SUCCEEDED,expected_status=ops.DISPATCHING,
        expected_payload_sha256=material,db_factory=factory,transition_admission=admit,
        transition_effect=lambda db:effects.append('forbidden'))
    assert effects==[]
    with factory() as db:
        assert db.get(UserConnection,'connection').connection_name=='Synthetic'
        assert db.get(TaskOperationRecord,record).status==ops.DISPATCHING


@pytest.mark.parametrize('mismatch',['status','payload'])
def test_obvious_stale_transition_never_invokes_admission(pending,mismatch):
    factory,record,material=pending;calls=[]
    assert not ops.mark_status(record,ops.SUCCEEDED,
        expected_status=ops.CLAIMED if mismatch=='status' else ops.DISPATCHING,
        expected_payload_sha256='different' if mismatch=='payload' else material,
        db_factory=factory,transition_admission=lambda db:calls.append('forbidden'))
    assert calls==[]


@pytest.mark.parametrize('kind',['coroutine','async_generator'])
def test_async_admission_cannot_certify_unexecuted_authority(pending,kind):
    factory,record,material=pending
    async def admit(db):raise AssertionError('must not execute')
    async def generator(db):yield 'unexecuted'
    assert not ops.mark_status(record,ops.SUCCEEDED,expected_status=ops.DISPATCHING,
        expected_payload_sha256=material,db_factory=factory,
        transition_admission=admit if kind=='coroutine' else generator)
    with factory() as db:assert db.get(TaskOperationRecord,record).status==ops.DISPATCHING


def test_unconditional_legacy_update_cannot_attach_admission(pending):
    factory,record,_=pending;calls=[]
    assert not ops.mark_status(record,ops.SUCCEEDED,db_factory=factory,
        transition_admission=lambda db:calls.append('forbidden'))
    assert calls==[]


def test_manual_namespace_stages_without_execution_or_credit(pending):
    from core.contribution_credit import _verified_operation
    factory,_,material=pending
    with factory() as db:
        row=ops.allocate_generic_operation_record(db,workspace_id='workspace',tenant_id='tenant',
            operation_id='manual-correction-original',action='correction_distillation',payload_hash=material,
            operation_type='canvas:correction:distillation:v1')
        assert row in db.new and row.status==ops.CLAIMED
        assert _verified_operation(row,{}) is None
        db.rollback()
    with factory() as db:
        assert db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id=='manual-correction-original').count()==0
