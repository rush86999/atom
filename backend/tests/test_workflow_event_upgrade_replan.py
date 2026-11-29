"""Frozen product continuation: known-none creation recovery preserves cutover proof."""
import asyncio
from datetime import datetime, timedelta
import pytest
from core import workflow_event_source_upgrade as upgrade
from core import workflow_event_source_registration as registry
from core import outbound_operation_claim as operations
from core.connection_service import ConnectionService
from core.models import TaskOperationRecord, UserConnection
from tests.test_workflow_event_upgrade_creation_contract import deleted, create
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


def reconnect(factory, provider):
    with factory() as db:
        db.get(UserConnection, 'connection').credentials = ConnectionService()._encrypt({'access_token':'synthetic-restored-upgrade'})
        db.commit()
    provider['expected_token'] = 'synthetic-restored-upgrade'


def continue_owner(factory, adapter, body):
    return asyncio.run(upgrade.upgrade_source_contract(actor_id='owner',connection_id='connection',adapter=adapter,db_factory=factory,**body))


@pytest.mark.parametrize('reason', ['restored_grant', 'expired_plan'])
def test_known_never_dispatched_creation_recovers_without_redeleting_or_moving_cutoff(http_world, monkeypatch, reason):
    client, factory, provider, adapter, old, body, enrollment = deleted(http_world)
    pending = registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    initial_intent = pending['pending_contract_upgrade']['intent']
    with factory() as db:
        row = db.query(TaskOperationRecord).filter_by(operation_id=upgrade._id(old,'delete')).one()
        deletion = {c.name:getattr(row,c.name) for c in row.__table__.columns}
    if reason == 'restored_grant':
        reconnect(factory,provider)
    else:
        at=datetime.fromisoformat(initial_intent['cutoff'])+timedelta(hours=72)
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return at.astimezone(tz) if tz else at.replace(tzinfo=None)
        monkeypatch.setattr(upgrade,'datetime',Clock)
    result=continue_owner(factory,adapter,body)
    assert result['status']=='registered',result
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    assert current['enabled'] is True
    assert current['current_contract']['intent']['cutoff']==initial_intent['cutoff']
    assert current['current_contract']['intent']['origin_digest']==initial_intent['origin_digest']
    with factory() as db:
        row=db.query(TaskOperationRecord).filter_by(operation_id=upgrade._id(old,'delete')).one()
        assert {c.name:getattr(row,c.name) for c in row.__table__.columns}==deletion
        row=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        assert {c.name:getattr(row,c.name) for c in row.__table__.columns}==enrollment
        prior=db.query(TaskOperationRecord).filter_by(operation_id=upgrade._id(old,'create')).one()
        assert prior.status==operations.FAILED_BEFORE_EFFECT
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2
    assert continue_owner(factory,adapter,body)['status']=='already_applied'
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2


def test_same_account_return_never_supersedes_an_unknown_creation(http_world):
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    provider['creation_timeout']=True
    assert create(factory,adapter,old)['status']=='effect_unknown'
    pending=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    reconnect(factory,provider)
    assert continue_owner(factory,adapter,body)['status']=='effect_unknown'
    assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)==pending
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2
