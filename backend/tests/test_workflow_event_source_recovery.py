"""Owner-approved rescan keeps the original source and event receipts."""
from tests.test_workflow_event_source_catchup import catchup_world, document
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from core import workflow_event_source_catchup as catchup
from core.models import WorkflowExecution


def test_owner_can_restart_expired_cursor_without_recreating_subscription(catchup_world):
    client,factory,provider,_,_,_,run=catchup_world
    assert run()['status']=='caught_up'
    original=document(factory);provider['reset']=True
    assert run()['status']=='reset_required'
    current=document(factory);revision=catchup._state(current)['revision']
    calls=list(provider['calls']);reads=list(provider['delta_reads'])
    response=client.post('/api/v1/workflows/event-sources/connection/recover',json={
        'registration_id':original['operation_id'],'expected_revision':revision,
        'acknowledge_history_gap':True})
    assert response.status_code==200,response.text
    assert provider['calls']==calls and provider['delta_reads']==reads
    assert document(factory)['operation_id']==original['operation_id']
    provider['reset']=False
    assert run()['status']=='caught_up'
    with factory() as db:assert db.query(WorkflowExecution).count()==1

import pytest
from core import workflow_event_source_recovery as recovery
from core import workflow_event_source_renewal as renewal
from core.models import AuditLog,User
from tests.test_workflow_event_source_status import fingerprint


def ready(world):
    _,factory,provider,_,_,_,run=world
    run();provider['reset']=True;run()
    doc=document(factory)
    return dict(registration_id=doc['operation_id'],expected_revision=catchup._state(doc)['revision'],
                acknowledge_history_gap=True)


def recover(world,body):
    return world[0].post('/api/v1/workflows/event-sources/connection/recover',json=body)


def test_recovery_replay_after_progress_never_rewinds_cursor_or_dispatches(catchup_world):
    body=ready(catchup_world);_,factory,provider,_,_,_,run=catchup_world
    first=recover(catchup_world,body);assert first.status_code==200,first.text
    provider['reset']=False;run()
    before=fingerprint(factory);calls=list(provider['calls']);reads=list(provider['delta_reads'])
    replay=recover(catchup_world,body)
    assert replay.status_code==200 and replay.json()['status']=='already_applied'
    assert replay.json()['recovery_id']==first.json()['recovery_id']
    assert fingerprint(factory)==before and provider['calls']==calls and provider['delta_reads']==reads
    with factory() as db:
        assert db.query(AuditLog).filter(AuditLog.event_type==recovery._EVENT).count()==1


@pytest.mark.parametrize('field,value',[('acknowledge_history_gap',False),('expected_revision',0),
    ('expected_revision',True),('expected_revision','2'),('extra','not-allowed')])
def test_invalid_or_unacknowledged_recovery_has_zero_effect(catchup_world,field,value):
    body=ready(catchup_world);body[field]=value
    before=fingerprint(catchup_world[1]);calls=list(catchup_world[2]['calls'])
    response=recover(catchup_world,body)
    assert response.status_code in (409,422)
    assert fingerprint(catchup_world[1])==before and catchup_world[2]['calls']==calls


@pytest.mark.parametrize('damage',['demote','inactive','connection_scope','stale_revision'])
def test_current_authority_and_exact_checkpoint_are_required(catchup_world,damage):
    from core.models import UserConnection
    body=ready(catchup_world);_,factory,_,_,_,_,_=catchup_world
    with factory() as db:
        if damage=='demote':db.get(User,'owner').role='member'
        elif damage=='inactive':db.get(User,'owner').is_active=False
        elif damage=='connection_scope':db.get(UserConnection,'connection').workspace_id='foreign'
        else:body['expected_revision']-=1
        db.commit()
    before=fingerprint(factory)
    response=recover(catchup_world,body)
    assert response.status_code in (403,404,409),response.text
    assert fingerprint(factory)==before


def test_authority_change_at_atomic_claim_preserves_peer(catchup_world,monkeypatch):
    body=ready(catchup_world);_,factory,_,_,_,_,_=catchup_world
    original=catchup._guard;changed=[]
    def guarded(doc,grant):
        check=original(doc,grant)
        def claim(db):
            if not changed:
                changed.append(True)
                with factory() as peer:peer.get(User,'owner').role='member';peer.commit()
            return check(db)
        return claim
    monkeypatch.setattr(catchup,'_guard',guarded)
    response=recover(catchup_world,body)
    assert response.status_code==403,response.text
    with factory() as db:
        assert db.get(User,'owner').role=='member'
        assert db.query(AuditLog).filter(AuditLog.event_type==recovery._EVENT).count()==0
    assert catchup._state(document(factory))['reset_required']=='provider_reset'


def test_checkpoint_audit_failure_rolls_back_reset(catchup_world,monkeypatch):
    body=ready(catchup_world);factory=catchup_world[1];before=fingerprint(factory)
    def fail(*args,**kwargs):raise RuntimeError('synthetic-private-audit-error')
    monkeypatch.setattr(renewal,'_audit',fail)
    response=recover(catchup_world,body)
    assert response.status_code==409,response.text
    assert response.json()['detail']['verification']['effect']=='none'
    assert 'synthetic-private' not in response.text
    assert fingerprint(factory)==before


@pytest.mark.parametrize('damage',['missing','scope','material','checkpoint'])
def test_recovery_receipt_damage_is_unverified_not_repeatable(catchup_world,damage):
    body=ready(catchup_world);factory=catchup_world[1]
    response=recover(catchup_world,body);assert response.status_code==200,response.text
    with factory() as db:
        receipt=db.get(AuditLog,response.json()['recovery_id'])
        if damage=='missing':db.delete(receipt)
        elif damage=='scope':receipt.workspace_id='foreign'
        elif damage=='material':receipt.metadata_json='{}'
        else:db.delete(db.get(AuditLog,catchup._checkpoint_id(document(factory),body['expected_revision']+1)))
        db.commit()
    before=fingerprint(factory);again=recover(catchup_world,body)
    assert again.status_code in (409,503),again.text
    assert fingerprint(factory)==before


def test_catalogue_offers_only_proven_restart_and_retains_gap_after_completion(catchup_world):
    from tests.test_workflow_event_source_status import public
    body=ready(catchup_world);client,factory,provider,_,_,_,run=catchup_world
    before=fingerprint(factory);calls=list(provider['calls'])
    view=public(client)
    assert view['recovery_restart_allowed'] is True and view['recovery_revision']==body['expected_revision']
    assert fingerprint(factory)==before and provider['calls']==calls
    assert recover(catchup_world,body).status_code==200
    assert public(client)['history_gap_acknowledged'] is True
    provider['reset']=False;run()
    assert public(client)['recovery_status']=='caught_up'
    assert public(client)['history_gap_acknowledged'] is True


def test_lost_commit_confirmation_reconciles_original_recovery(catchup_world,monkeypatch):
    body=ready(catchup_world);client,factory,_,_,_,_,_=catchup_world
    from contextlib import contextmanager
    lost=[]
    @contextmanager
    def uncertain():
        with factory() as db:
            original=db.commit
            def commit():
                original()
                if not lost and db.info.get('recovering'):
                    lost.append(True);raise RuntimeError('synthetic lost confirmation')
            db.commit=commit
            yield db
    original_write=renewal._write
    def write(db,*args,**kwargs):
        db.info['recovering']=True
        return original_write(db,*args,**kwargs)
    monkeypatch.setattr(renewal,'_write',write)
    result=recovery.restart_source_recovery(actor_id='owner',connection_id='connection',adapter=catchup_world[3],
        db_factory=uncertain,**body)
    assert lost and result['status']=='recovery_requested'
    assert recover(catchup_world,body).json()['status']=='already_applied'


def test_missing_acknowledgement_receipt_blocks_maintenance_before_provider_io(catchup_world):
    body=ready(catchup_world);_,factory,provider,_,_,_,run=catchup_world
    response=recover(catchup_world,body);assert response.status_code==200,response.text
    with factory() as db:db.delete(db.get(AuditLog,response.json()['recovery_id']));db.commit()
    calls=list(provider['calls']);reads=list(provider['delta_reads'])
    with pytest.raises(ValueError):run()
    assert provider['calls']==calls and provider['delta_reads']==reads


def test_readback_loss_keeps_original_identity_and_replay_reconciles(catchup_world,monkeypatch):
    body=ready(catchup_world);factory=catchup_world[1]
    original=registry_read=recovery.registry.read_delivery_registration
    reads=[]
    def lose_after_commit(*args,**kwargs):
        reads.append(True)
        if len(reads)>1:raise RuntimeError('synthetic-private-readback-error')
        return original(*args,**kwargs)
    monkeypatch.setattr(recovery.registry,'read_delivery_registration',lose_after_commit)
    response=recover(catchup_world,body)
    assert response.status_code==503,response.text
    result=response.json()
    assert result['status']=='effect_unknown' and result['do_not_repeat'] is True
    assert result['registration_id']==body['registration_id']
    assert 'synthetic-private' not in response.text
    monkeypatch.setattr(recovery.registry,'read_delivery_registration',registry_read)
    before=fingerprint(factory)
    again=recover(catchup_world,body)
    assert again.status_code==200 and again.json()['status']=='already_applied'
    assert again.json()['recovery_id']==result['recovery_id']
    assert fingerprint(factory)==before


def test_no_reset_condition_is_not_a_recovery_permission(catchup_world):
    _,factory,_,_,_,_,run=catchup_world
    run();doc=document(factory)
    body=dict(registration_id=doc['operation_id'],expected_revision=catchup._state(doc)['revision'],
              acknowledge_history_gap=True)
    before=fingerprint(factory)
    response=recover(catchup_world,body)
    assert response.status_code==409 and response.json()['detail']['code']=='SOURCE_RECOVERY_NOT_AVAILABLE'
    assert fingerprint(factory)==before
