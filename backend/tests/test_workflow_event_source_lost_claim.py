"""Lost original operation proof must never allocate or repeat an effect."""
import asyncio
import pytest
from core.models import TaskOperationRecord
from core.workflow_event_source_enrollment import enroll_source
from core.workflow_event_source_renewal import renew_source
from core import workflow_event_source_registration as registry
from tests.test_workflow_event_source_renewal import due_world, document, count
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


@pytest.mark.parametrize('mode', ['timeout','refused'])
def test_missing_original_enrollment_claim_stays_unknown_without_create(enrollment_world,mode):
    factory, _, args, provider = enrollment_world
    provider['mode'] = mode
    first = asyncio.run(enroll_source(**args))
    with factory() as db:
        db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id == first['operation_id']).delete()
        db.commit()
    before = count(provider,'POST')
    provider['mode'] = 'normal'
    retry = asyncio.run(enroll_source(**args))
    observed = dict(result=retry, before_posts=before, after_posts=count(provider,'POST'))
    assert retry['effect'] == 'unknown' and retry['do_not_repeat'] is True,observed
    assert retry['operation_id'] == first['operation_id'] and count(provider,'POST') == before,observed
    with factory() as db: assert db.query(TaskOperationRecord).count() == 0


@pytest.mark.parametrize('mode', ['timeout','refused'])
def test_missing_original_renewal_claim_stays_unknown_without_reallocation(due_world,mode):
    factory, _, provider, _, call = due_world
    provider['mode'] = mode
    first = asyncio.run(renew_source(**call))
    pending_id = document(factory)['pending_lease']['operation_id']
    with factory() as db:
        db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id == pending_id).delete()
        db.commit()
    before = count(provider,'PATCH')
    provider['mode'] = 'normal'
    retry = asyncio.run(renew_source(**call))
    observed=dict(result=retry,before_patches=before,after_patches=count(provider,'PATCH'))
    assert retry['effect'] == 'unknown' and retry['do_not_repeat'] is True,observed
    assert retry['renewal_operation_id'] == pending_id and count(provider,'PATCH') == before,observed
    with factory() as db: assert db.query(TaskOperationRecord).count() == 1


def test_legacy_prepared_without_claim_cannot_invent_no_effect(enrollment_world):
    factory, params, args, provider = enrollment_world
    legacy = registry.prepare_source_registration(**params)
    result = asyncio.run(enroll_source(**args))
    assert result['effect'] == 'unknown' and result['operation_id'] == legacy['operation_id'],result
    assert count(provider,'POST') == 0
    with factory() as db: assert db.query(TaskOperationRecord).count() == 0
