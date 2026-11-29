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


@pytest.mark.parametrize('damage',['retired_status','retired_receipt','missing_retired_row','missing_preparation_audit','missing_delete_audit'])
def test_missing_retirement_chain_proof_cannot_certify_or_mutate(http_world,damage):
    from core.models import AuditLog
    import uuid
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    reconnect(factory,provider)
    assert continue_owner(factory,adapter,body)['status']=='registered'
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    last=current['current_contract']['creation_attempts'][-1]
    with factory() as db:
        row=db.query(TaskOperationRecord).filter_by(operation_id=upgrade._id(old,'create')).one()
        if damage=='retired_status':row.status=operations.DISPATCHING
        elif damage=='retired_receipt':row.result_json={'effect':'none'}
        elif damage=='missing_retired_row':db.delete(row)
        elif damage=='missing_preparation_audit':db.delete(db.get(AuditLog,str(uuid.uuid5(uuid.NAMESPACE_URL,last['operation_id']+':prepared'))))
        else:db.delete(db.get(AuditLog,upgrade._id(old,'delete-audit')))
        db.commit()
    calls=list(provider['calls'])
    with pytest.raises(registry.SourceRegistrationError):continue_owner(factory,adapter,body)
    assert provider['calls']==calls


def test_replan_audit_fault_rolls_back_retirement_allocation_and_source(http_world,monkeypatch):
    from core import workflow_event_source_renewal as renewal
    from core.models import AuditLog
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    reconnect(factory,provider)
    before=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    with factory() as db:counts=(db.query(TaskOperationRecord).count(),db.query(AuditLog).count())
    real=renewal._write
    def fail(db,prior,following,event,*args,**kwargs):
        result=real(db,prior,following,event,*args,**kwargs)
        if event=='workflow_event_source_upgrade_replanned':raise RuntimeError('synthetic retirement audit failure')
        return result
    monkeypatch.setattr(renewal,'_write',fail)
    with pytest.raises(registry.SourceRegistrationError):continue_owner(factory,adapter,body)
    assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)==before
    with factory() as db:
        assert (db.query(TaskOperationRecord).count(),db.query(AuditLog).count())==counts
        assert db.query(TaskOperationRecord).filter_by(operation_id=upgrade._id(old,'create')).one().status==operations.CLAIMED
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==1


def test_peer_dispatch_winner_refuses_retirement_without_allocating(http_world,monkeypatch):
    from core.models import AuditLog
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    reconnect(factory,provider)
    before=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    with factory() as db:counts=(db.query(TaskOperationRecord).count(),db.query(AuditLog).count())
    real=operations.mark_status
    def peer(record_id,status,**kwargs):
        if status==operations.FAILED_BEFORE_EFFECT:
            with factory() as db:
                db.query(TaskOperationRecord).filter_by(id=record_id).update({'status':operations.DISPATCHING})
                db.commit()
        return real(record_id,status,**kwargs)
    monkeypatch.setattr(operations,'mark_status',peer)
    with pytest.raises(registry.SourceRegistrationError):continue_owner(factory,adapter,body)
    assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)==before
    with factory() as db:
        assert (db.query(TaskOperationRecord).count(),db.query(AuditLog).count())==counts
        assert db.query(TaskOperationRecord).filter_by(operation_id=upgrade._id(old,'create')).one().status==operations.DISPATCHING
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==1



def test_unchanged_native_refusal_is_sql_only_until_scoped_grant_returns(http_world,monkeypatch):
    from core.workflow_event_source_enrollment import EnrollmentRefused
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    real=adapter.create
    async def refused(*args,**kwargs):raise EnrollmentRefused('synthetic known-none refusal')
    monkeypatch.setattr(adapter,'create',refused)
    assert create(factory,adapter,old)['status']=='not_applied'
    calls=list(provider['calls'])
    assert continue_owner(factory,adapter,body)['status']=='not_applied'
    assert asyncio.run(upgrade.resume_source_upgrade_once('connection',old['operation_id'],adapter,db_factory=factory))['status']=='not_applied'
    assert provider['calls']==calls
    monkeypatch.setattr(adapter,'create',real)
    reconnect(factory,provider)
    assert continue_owner(factory,adapter,body)['status']=='registered'
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1


def test_replanned_unknown_creation_uses_new_state_and_never_posts_again(http_world):
    from urllib.parse import urlsplit
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    initial=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    stale_state=ConnectionService()._decrypt(initial['pending_contract_upgrade']['intent']['plan_document']['receiver_state_ciphertext'])['client_state']
    reconnect(factory,provider);provider['creation_timeout']=True
    assert continue_owner(factory,adapter,body)['status']=='effect_unknown'
    sent=[c[2] for c in provider['calls'] if c[0]=='POST' and c[1].endswith('/subscriptions')][-1]
    url=urlsplit(sent['notificationUrl'])
    event={'subscriptionId':'canonical-subscription','clientState':stale_state,'changeType':'created','resourceData':{'id':'message-one'}}
    assert client.post(url.path+'?'+url.query,json={'value':[event]}).status_code==401
    event['clientState']=sent['clientState']
    assert client.post(url.path+'?'+url.query,json={'value':[event]}).status_code==200
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2
