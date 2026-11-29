"""Known-never-dispatched plans must recover after scoped reconnection."""
from tests.test_workflow_event_source_replacement import removed, replace
from tests.test_workflow_event_source_catchup import catchup_world, document
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from core import outbound_operation_claim as operations
from core.connection_service import ConnectionService
from core.models import UserConnection, TaskOperationRecord
from urllib.parse import parse_qs, urlsplit


def reconnect(factory, provider):
    with factory() as db:
        connection = db.get(UserConnection, 'connection')
        connection.credentials = ConnectionService()._encrypt({'access_token': 'synthetic-reconnected'})
        db.commit()
    provider['expected_token'] = 'synthetic-reconnected'


def test_never_dispatched_plan_recovers_after_same_native_account_reconnection(catchup_world, monkeypatch):
    body = removed(catchup_world)
    client, factory, provider, adapter, _, _, _ = catchup_world
    real = operations.mark_status
    native_attempts = []
    create = adapter.create

    async def capture_create(plan, credentials, client_state):
        native_attempts.append(parse_qs(urlsplit(plan['callback_url']).query)['delivery'][0])
        return await create(plan, credentials, client_state)

    monkeypatch.setattr(adapter, 'create', capture_create)

    def lose_dispatch(record_id, status, **kwargs):
        if status == operations.DISPATCHING:
            return False
        return real(record_id, status, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(operations, 'mark_status', lose_dispatch)
        first = replace(catchup_world, body)
    assert first.status_code == 503, first.text
    first_id = first.json()['replacement_operation_id']
    with factory() as db:
        operation = db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id == first_id).one()
        assert operation.status == operations.CLAIMED
    assert sum(c[0] == 'POST' for c in provider['calls']) == 1
    assert native_attempts == []
    reconnect(factory, provider)
    response = replace(catchup_world, body)
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'registered'
    assert response.json()['replacement_operation_id'] != first_id
    assert native_attempts == [response.json()['replacement_operation_id']]
    assert document(factory)['operation_id'] == body['registration_id']
    assert sum(c[0] == 'POST' for c in provider['calls']) == 2
    with factory() as db:
        original = db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id == first_id).one()
        assert original.status == operations.FAILED_BEFORE_EFFECT
    replay = replace(catchup_world, body)
    assert replay.status_code == 200 and replay.json()['status'] == 'already_applied'
    assert native_attempts == [response.json()['replacement_operation_id']]
    assert sum(c[0] == 'POST' for c in provider['calls']) == 2


def test_reconnection_never_replans_an_uncertain_native_create(catchup_world):
    body = removed(catchup_world)
    _, factory, provider, _, _, _, _ = catchup_world
    provider['transport_timeout'] = True
    first = replace(catchup_world, body)
    assert first.status_code == 503 and first.json()['effect'] == 'unknown'
    first_id = first.json()['replacement_operation_id']
    with factory() as db:
        original = db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id == first_id).one()
        assert original.status == operations.UNCERTAIN_EFFECT
    reconnect(factory, provider)
    second = replace(catchup_world, body)
    assert second.status_code == 503 and second.json()['effect'] == 'unknown'
    assert second.json()['replacement_operation_id'] == first_id
    assert sum(c[0] == 'POST' for c in provider['calls']) == 2
    with factory() as db:
        original = db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id == first_id).one()
        assert original.status == operations.UNCERTAIN_EFFECT

import pytest,json
from datetime import datetime,timedelta
from core import workflow_event_source_transport as transport
from core import workflow_event_source_renewal as renewal
from core.models import AuditLog,TenantSetting
from tests.test_workflow_event_source_status import public,fingerprint


def prepared(world,monkeypatch):
    body=removed(world);real=operations.mark_status
    def lose(record_id,status,**kwargs):
        return False if status==operations.DISPATCHING else real(record_id,status,**kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(operations,'mark_status',lose)
        response=replace(world,body)
    assert response.status_code==503,response.text
    return body,response.json()['replacement_operation_id']


def test_refusal_requires_changed_grant_and_catalog_is_readonly(catchup_world):
    body=removed(catchup_world);client,factory,provider,_,_,_,_=catchup_world
    provider['transport_refused']=True
    first=replace(catchup_world,body);assert first.status_code==409
    before=fingerprint(factory);calls=list(provider['calls'])
    assert public(client)['replacement_continue_allowed'] is False
    assert fingerprint(factory)==before and provider['calls']==calls
    assert replace(catchup_world,body).json()['status']=='not_applied'
    assert sum(c[0]=='POST' for c in provider['calls'])==2
    reconnect(factory,provider);provider['transport_refused']=False
    before=fingerprint(factory);calls=list(provider['calls']);view=public(client)
    assert view['replacement_continue_allowed'] is True and view['delivery_status']=='replacement_ready'
    assert fingerprint(factory)==before and provider['calls']==calls
    restored=replace(catchup_world,body);assert restored.status_code==200,restored.text
    assert sum(c[0]=='POST' for c in provider['calls'])==3
    current=document(factory)
    assert current['current_transport']['intent']['supersedes']['operation_id']==first.json()['replacement_operation_id']
    assert public(client)['delivery_status']=='registered'


@pytest.mark.parametrize('unavailable',[401,403,429,500])
def test_replan_requires_fresh_native_absence(catchup_world,monkeypatch,unavailable):
    body,_=prepared(catchup_world,monkeypatch);_,factory,provider,_,_,_,_=catchup_world
    reconnect(factory,provider);provider['old_status']=unavailable
    before=fingerprint(factory);response=replace(catchup_world,body)
    assert response.status_code in (409,503) and response.json()['effect']=='none',response.text
    assert fingerprint(factory)==before and sum(c[0]=='POST' for c in provider['calls'])==1


def test_foreign_native_account_cannot_retire_original(catchup_world,monkeypatch):
    body,old=prepared(catchup_world,monkeypatch);_,factory,provider,_,_,_,_=catchup_world
    reconnect(factory,provider);provider['mailbox']='foreign-mailbox'
    before=fingerprint(factory);response=replace(catchup_world,body)
    assert response.status_code==503 and response.json()['replacement_operation_id']==old
    assert fingerprint(factory)==before and sum(c[0]=='POST' for c in provider['calls'])==1


def test_replan_audit_failure_rolls_back_entire_transition(catchup_world,monkeypatch):
    body,old=prepared(catchup_world,monkeypatch);_,factory,provider,_,_,_,_=catchup_world
    reconnect(factory,provider);before=fingerprint(factory);audit=renewal._audit
    def fail(db,document,event_type,*args,**kwargs):
        if event_type=='workflow_event_source_transport_prepared':raise RuntimeError('synthetic-audit-failure')
        return audit(db,document,event_type,*args,**kwargs)
    monkeypatch.setattr(renewal,'_audit',fail)
    assert replace(catchup_world,body).status_code==503
    assert fingerprint(factory)==before and sum(c[0]=='POST' for c in provider['calls'])==1
    with factory() as db:assert db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==old).one().status==operations.CLAIMED


def test_peer_dispatch_wins_against_stale_retirement(catchup_world,monkeypatch):
    body,old=prepared(catchup_world,monkeypatch);_,factory,provider,_,_,_,_=catchup_world
    reconnect(factory,provider);supersede=transport._supersede;peer={}
    def dispatch(document,intent,record_id,*args,**kwargs):
        with factory() as db:
            db.query(TaskOperationRecord).filter(TaskOperationRecord.id==record_id).update({'status':operations.DISPATCHING})
            db.commit()
        peer['fingerprint']=fingerprint(factory)
        return supersede(document,intent,record_id,*args,**kwargs)
    monkeypatch.setattr(transport,'_supersede',dispatch)
    response=replace(catchup_world,body)
    assert response.status_code==503 and response.json()['replacement_operation_id']==old
    assert fingerprint(factory)==peer['fingerprint'] and sum(c[0]=='POST' for c in provider['calls'])==1


def test_repeated_reconnections_preserve_flat_original_origin(catchup_world,monkeypatch):
    body,_=prepared(catchup_world,monkeypatch);_,factory,provider,_,_,_,_=catchup_world
    origin=document(factory)['pending_transport']['intent']['origin_ciphertext'];real=operations.mark_status
    reconnect(factory,provider)
    def lose(record_id,status,**kwargs):return False if status==operations.DISPATCHING else real(record_id,status,**kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(operations,'mark_status',lose)
        assert replace(catchup_world,body).status_code==503
    with factory() as db:
        db.get(UserConnection,'connection').credentials=ConnectionService()._encrypt({'access_token':'synthetic-second-reconnect'})
        db.commit()
    provider['expected_token']='synthetic-second-reconnect'
    response=replace(catchup_world,body);assert response.status_code==200,response.text
    current=document(factory)
    assert current['enrollment_origin']==origin and current['current_transport']['intent']['attempt']==2
    assert [h['intent'].get('attempt',0) for h in current['transport_retirements']]==[0,1]
    assert all(h['intent']['origin_ciphertext']==origin for h in current['transport_retirements'])
    assert sum(c[0]=='POST' for c in provider['calls'])==2
    assert public(catchup_world[0])['delivery_status']=='registered'


def test_expired_undispatched_plan_recovers_without_credential_change(catchup_world,monkeypatch):
    body,old=prepared(catchup_world,monkeypatch);_,factory,provider,_,_,_,_=catchup_world
    intent=document(factory)['pending_transport']['intent'];at=datetime.fromisoformat(intent['requested_at'])+timedelta(hours=72)
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return at.astimezone(tz) if tz else at.replace(tzinfo=None)
    monkeypatch.setattr(transport,'datetime',Clock)
    response=replace(catchup_world,body)
    assert response.status_code==200 and response.json()['replacement_operation_id']!=old,response.text
    assert sum(c[0]=='POST' for c in provider['calls'])==2


@pytest.mark.parametrize('damage',['status','receipt','audit','retirement_missing','link'])
def test_retirement_proof_loss_refuses_replay(catchup_world,monkeypatch,damage):
    body,old=prepared(catchup_world,monkeypatch);client,factory,provider,_,_,_,_=catchup_world
    reconnect(factory,provider);assert replace(catchup_world,body).status_code==200
    current=document(factory);prior=current['transport_retirements'][0]
    with factory() as db:
        operation=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==old).one()
        if damage=='status':operation.status=operations.DISPATCHING
        elif damage=='receipt':operation.result_json={'effect':'none'}
        elif damage=='audit':db.delete(db.get(AuditLog,transport.preparation_audit_id(prior['intent'])))
        else:
            before=transport.registry._digest(current)
            if damage=='retirement_missing':current['transport_retirements']=[]
            else:current['current_transport']['intent']['supersedes']['operation_id']='unrelated'
            db.query(TenantSetting).filter(TenantSetting.setting_key==transport.registry._key('connection','outlook')).one().setting_value=transport.registry._json(current)
            for audit in db.query(AuditLog).filter(AuditLog.resource=='connection').all():
                metadata=json.loads(audit.metadata_json)
                if metadata.get('result_digest')==before:
                    metadata['result_digest']=transport.registry._digest(current);audit.metadata_json=transport.registry._json(metadata)
        db.commit()
    before=fingerprint(factory);calls=list(provider['calls'])
    assert public(client)['delivery_status']=='unverified'
    assert replace(catchup_world,body).status_code==503
    assert fingerprint(factory)==before and provider['calls']==calls
