"""Existing source maintenance resumes consented work when relevant grants return."""
import asyncio
from tests.test_workflow_event_transport_replan import prepared,reconnect
from tests.test_workflow_event_source_replacement import removed,replace
from tests.test_workflow_event_source_catchup import catchup_world,document
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_status import fingerprint
from core import workflow_event_worker as worker
from core import outbound_operation_claim as operations
from core.models import TaskOperationRecord


def test_relevant_reconnection_resumes_consented_undispatched_transport(catchup_world,monkeypatch):
    body,old=prepared(catchup_world,monkeypatch)
    _,factory,provider,adapter,_,_,_=catchup_world
    assert document(factory)['pending_transport']['intent']['acknowledge_history_gap'] is True
    reconnect(factory,provider)
    asyncio.run(worker.maintain_source_leases_once(db_factory=factory,adapter_factory=lambda source:adapter))
    assert sum(c[0]=='POST' for c in provider['calls'])==2
    current=document(factory)
    assert 'pending_transport' not in current
    assert current['current_transport']['intent']['supersedes']['operation_id']==old
    assert current['operation_id']==body['registration_id']
    asyncio.run(worker.maintain_source_leases_once(db_factory=factory,adapter_factory=lambda source:adapter))
    assert sum(c[0]=='POST' for c in provider['calls'])==2


def test_maintenance_does_not_guess_after_unknown_native_create(catchup_world):
    body=removed(catchup_world);_,factory,provider,adapter,_,_,_=catchup_world
    provider['transport_timeout']=True
    response=replace(catchup_world,body)
    assert response.status_code==503
    reconnect(factory,provider);before=fingerprint(factory);calls=list(provider['calls'])
    asyncio.run(worker.maintain_source_leases_once(db_factory=factory,adapter_factory=lambda source:adapter))
    assert fingerprint(factory)==before and provider['calls']==calls
    with factory() as db:
        row=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==response.json()['replacement_operation_id']).one()
        assert row.status==operations.UNCERTAIN_EFFECT

import pytest
from core.models import User,UserConnection


def test_unchanged_known_refusal_is_a_sql_only_wait(catchup_world):
    body=removed(catchup_world);_,factory,provider,adapter,_,_,_=catchup_world
    provider['transport_refused']=True
    assert replace(catchup_world,body).status_code==409
    before=fingerprint(factory);calls=list(provider['calls'])
    asyncio.run(worker.maintain_source_leases_once(db_factory=factory,adapter_factory=lambda source:adapter))
    assert fingerprint(factory)==before and provider['calls']==calls


@pytest.mark.parametrize('missing',['credentials','active_owner','manager_role'])
def test_missing_authority_information_waits_without_provider_effect(catchup_world,monkeypatch,missing):
    body,old=prepared(catchup_world,monkeypatch);_,factory,provider,adapter,_,_,_=catchup_world
    with factory() as db:
        if missing=='credentials':db.get(UserConnection,'connection').credentials=None
        elif missing=='active_owner':db.get(User,'owner').is_active=False
        else:db.get(User,'owner').role='member'
        db.commit()
    before=fingerprint(factory);calls=list(provider['calls'])
    asyncio.run(worker.maintain_source_leases_once(db_factory=factory,adapter_factory=lambda source:adapter))
    assert fingerprint(factory)==before and provider['calls']==calls
    with factory() as db:assert db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==old).one().status==operations.CLAIMED
