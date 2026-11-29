"""The actual source catalogue must distinguish a durable missed report."""
from tests.test_workflow_event_source_http import http_world,setup_source
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_lifecycle import report


def test_missed_source_status_exposes_pending_recovery_without_provider_io(http_world):
    client,_,provider,_,_=http_world
    _,callback,content=setup_source(client,provider)
    assert client.post(callback,json={'value':[report(provider,content,'missed')]}).status_code==202
    before=list(provider['calls'])
    response=client.get('/api/v1/workflows/event-sources')
    assert response.status_code==200,response.text
    registration=response.json()['sources'][0]['registration']
    assert provider['calls']==before
    assert registration.get('recovery_status')=='pending', registration


import json
import hashlib
from datetime import datetime, timezone, timedelta
import pytest
from core import workflow_event_source_status as status
from core import workflow_event_source_renewal as renewal
from core import workflow_event_source_registration as registry
from core.models import User, UserConnection, TenantSetting, AuditLog, TaskOperationRecord
from core import outbound_operation_claim as operations
from tests.test_workflow_event_source_catchup import catchup_world, document


def public(client):
    response=client.get('/api/v1/workflows/event-sources')
    assert response.status_code==200,response.text
    return response.json()['sources'][0]['registration']


def fingerprint(factory):
    with factory() as db:
        values=[]
        for model in (User,UserConnection,TenantSetting,AuditLog,TaskOperationRecord):
            columns=list(model.__table__.columns)
            rows=db.query(model).order_by(*model.__table__.primary_key.columns).all()
            values.append((model.__tablename__,[[getattr(row,c.name) for c in columns] for row in rows]))
        return hashlib.sha256(json.dumps(values,sort_keys=True,default=str).encode()).hexdigest()


def test_registered_transport_and_pending_recovery_are_distinct_readonly_facts(catchup_world):
    client,factory,provider,_,callback,content,_=catchup_world
    assert client.post(callback,json={'value':[report(provider,content,'missed')]}).status_code==202
    before=fingerprint(factory);calls=len(provider['calls'])
    view=public(client)
    assert view['phase']=='registered' and view['enabled'] is True
    assert view['delivery_status']=='registered' and view['recovery_status']=='pending'
    assert view['setup_repeat_allowed'] is False
    assert fingerprint(factory)==before and len(provider['calls'])==calls
    assert set(view)=={'operation_id','source','connection_id','event_types','phase','enabled',
                       'delivery_status','recovery_status','setup_repeat_allowed',
                       'event_contract_version','contract_upgrade_allowed','contract_upgrade_completed'}
    assert type(view['event_contract_version']) is int and view['event_contract_version']==1
    assert view['contract_upgrade_allowed'] is False and view['contract_upgrade_completed'] is False


def test_partial_completed_and_reset_status_use_current_checkpoint_proof(catchup_world,monkeypatch):
    from core import workflow_event_source_catchup as catchup
    client,factory,provider,_,_,_,run=catchup_world
    provider['pages'][0]['value'].append({'id':'message-two','createdDateTime':'2020-01-01T00:00:00Z'})
    monkeypatch.setattr(catchup,'MAX_ITEMS_PER_TICK',1)
    run();assert public(client)['recovery_status']=='catching_up'
    run();assert public(client)['recovery_status']=='caught_up'
    provider['reset']=True;run()
    before=fingerprint(factory);calls=len(provider['delta_reads'])
    assert public(client)['recovery_status']=='reset_required'
    assert fingerprint(factory)==before and len(provider['delta_reads'])==calls


@pytest.mark.parametrize('damage',['row','audit','receipt'])
def test_missing_checkpoint_proof_is_unverified_not_a_healthy_registration(catchup_world,damage):
    from core import workflow_event_source_catchup as catchup
    from core.models import WorkflowExecution
    client,factory,_,_,_,_,run=catchup_world
    run();current=document(factory)
    with factory() as db:
        if damage=='row':
            db.query(TenantSetting).filter(TenantSetting.setting_key.startswith('workflow_event_observation:',autoescape=True)).delete(synchronize_session=False)
        elif damage=='audit':
            db.delete(db.get(AuditLog,catchup._checkpoint_id(current,catchup._state(current)['revision'])))
        else:db.query(WorkflowExecution).delete()
        db.commit()
    view=public(client)
    assert view['delivery_status']=='unverified' and view['recovery_status']=='unverified'
    assert view['setup_repeat_allowed'] is False


@pytest.mark.parametrize('damage',['missing','plaintext','malformed','expired'])
def test_credentials_need_attention_without_refresh_or_secret_response(catchup_world,damage,caplog):
    client,factory,provider,_,_,_,_=catchup_world
    private='private-status-credential'
    with factory() as db:
        row=db.get(UserConnection,'connection')
        if damage=='missing':row.credentials=None
        elif damage=='plaintext':row.credentials=json.dumps({'access_token':private})
        elif damage=='malformed':row.credentials=private
        else:row.expires_at=datetime.now(timezone.utc)-timedelta(seconds=10)
        db.commit()
    before=fingerprint(factory);calls=len(provider['calls'])
    view=public(client)
    assert view['delivery_status']=='waiting_credentials' and view['setup_repeat_allowed'] is False
    assert private not in json.dumps(view)+caplog.text
    assert len(provider['calls'])==calls and fingerprint(factory)==before


def test_expired_lease_is_not_displayed_as_current_registered_delivery(catchup_world,monkeypatch):
    client,_,provider,adapter,_,_,_=catchup_world
    # Server clock only; a caller cannot supply a backdated health time.
    expiry=renewal._time(adapter.material(document(catchup_world[1]))['expires_at'])
    class Clock:
        @classmethod
        def now(cls,tz=None):return (expiry+timedelta(seconds=1)).astimezone(tz or timezone.utc)
    monkeypatch.setattr(status,'datetime',Clock)
    calls=len(provider['calls']);view=public(client)
    assert view['phase']=='registered' and view['delivery_status']=='expired'
    assert view['setup_repeat_allowed'] is False and len(provider['calls'])==calls


def test_current_authority_change_before_status_claim_is_unverified_and_preserves_peer(catchup_world,monkeypatch):
    client,factory,provider,_,_,_,_=catchup_world
    original=status.source_status;changed=[]
    def peer(document,adapter,**kwargs):
        if not changed:
            changed.append(True)
            with factory() as db:db.get(User,'owner').role='member';db.commit()
        return original(document,adapter,**kwargs)
    monkeypatch.setattr(status,'source_status',peer)
    calls=len(provider['calls']);view=public(client)
    assert view['delivery_status']=='unverified' and view['setup_repeat_allowed'] is False
    assert len(provider['calls'])==calls
    with factory() as db:assert db.get(User,'owner').role=='member'


def prepared(http_world):
    from core.workflow_event_source_binding import snapshot
    client,factory,provider,_,adapter=http_world
    with factory() as db:grant=snapshot(db,'owner','connection','outlook')
    doc=registry.prepare_source_registration(actor_id='owner',connection_id='connection',source='outlook',
        event_types=['message.created'],callback_base_url='https://example.invalid/api/v1/workflows/event-sources/connection/notifications',
        db_factory=factory,allocate_operation=True,credential_snapshot=grant,
        provider_binding={'user_id':'mailbox-one','folder_id':'inbox-one'},source_options=adapter.registration_options,
        event_observation_version=1,event_reservation_version=1)
    return client,factory,provider,adapter,doc


@pytest.mark.parametrize('state',[operations.CLAIMED,operations.DISPATCHING,operations.UNCERTAIN_EFFECT,
                                  operations.FAILED_BEFORE_EFFECT,'missing'])
def test_prepared_setup_repeat_requires_verified_never_dispatched_intent(http_world,state):
    client,factory,provider,_,_=prepared(http_world)
    with factory() as db:
        row=db.query(TaskOperationRecord).one()
        if state=='missing':db.delete(row)
        else:row.status=state
        db.commit()
    before=fingerprint(factory);view=public(client)
    assert view['phase']=='prepared' and view['enabled'] is False
    assert view['setup_repeat_allowed'] is (state==operations.CLAIMED)
    expected={operations.CLAIMED:'setup_pending',operations.DISPATCHING:'confirmation_pending',
              operations.UNCERTAIN_EFFECT:'confirmation_pending',operations.FAILED_BEFORE_EFFECT:'setup_refused',
              'missing':'unverified'}
    assert view['delivery_status']==expected[state]
    assert fingerprint(factory)==before and len(provider['calls'])==0


@pytest.mark.parametrize('state',[operations.CLAIMED,operations.UNCERTAIN_EFFECT,operations.FAILED_BEFORE_EFFECT,'missing'])
def test_pending_renewal_is_not_current_confirmation_or_a_setup_retry(catchup_world,state):
    client,factory,provider,adapter,_,_,_=catchup_world
    current=document(factory)
    at=renewal._time(current['prepared_at'])+timedelta(hours=49)
    updated=renewal._prepare(current,adapter,at,factory)
    with factory() as db:
        row=db.query(TaskOperationRecord).filter(TaskOperationRecord.operation_id==updated['pending_lease']['operation_id']).one()
        if state=='missing':db.delete(row)
        else:row.status=state
        db.commit()
    before=fingerprint(factory);calls=len(provider['calls']);view=public(client)
    expected='unverified' if state=='missing' else 'renewal_refused' if state==operations.FAILED_BEFORE_EFFECT else 'renewal_pending'
    assert view['delivery_status']==expected and view['setup_repeat_allowed'] is False
    assert fingerprint(factory)==before and len(provider['calls'])==calls


def test_cursor_scope_in_state_is_not_certified_by_a_matching_storage_digest(catchup_world):
    from core import workflow_event_source_catchup as catchup
    from core.connection_service import ConnectionService
    client,factory,provider,_,_,_,run=catchup_world
    run();current=document(factory);state=catchup._state(current)
    state['cursor']='https://foreign.invalid/private-cursor'
    changed=dict(current,catchup={'schema':catchup._SCHEMA,'ciphertext':ConnectionService()._encrypt(state)})
    with factory() as db:
        row=db.query(TenantSetting).filter(TenantSetting.setting_key==registry._key('connection','outlook')).one()
        row.setting_value=registry._json(changed)
        audit=db.get(AuditLog,catchup._checkpoint_id(current,state['revision']))
        metadata=json.loads(audit.metadata_json);metadata['result_digest']=registry._digest(changed)
        audit.metadata_json=registry._json(metadata);db.commit()
    calls=len(provider['calls']);view=public(client)
    assert view['delivery_status']=='unverified' and view['recovery_status']=='unverified'
    assert len(provider['calls'])==calls


def test_succeeded_prepared_operation_still_needs_activation_confirmation(http_world):
    from core.workflow_event_source_receipt import enrollment_material
    client,factory,provider,adapter,doc=prepared(http_world)
    plan,_=enrollment_material(doc,adapter)
    with factory() as db:
        row=db.query(TaskOperationRecord).one();row.status=operations.SUCCEEDED
        row.result_json={'subscription_id':'provider-subscription','operation_id':doc['operation_id'],
            'source':doc['source'],'connection_id':doc['connection_id'],
            'request_digest':doc['request_digest'],'plan_digest':registry._digest(plan)}
        db.commit()
    before=fingerprint(factory);view=public(client)
    assert view['phase']=='prepared' and view['delivery_status']=='confirmation_pending'
    assert view['setup_repeat_allowed'] is False and fingerprint(factory)==before
    assert len(provider['calls'])==0


def test_status_is_readonly_with_production_style_commit_on_exit(catchup_world,monkeypatch):
    from contextlib import contextmanager
    from core import workflow_event_source_routes as routes
    client,factory,provider,_,_,_,run=catchup_world
    run()
    @contextmanager
    def committed():
        with factory() as db:
            yield db
            db.commit()
    monkeypatch.setattr(routes,'_database_factory',lambda:committed)
    before=fingerprint(factory);calls=len(provider['calls']);view=public(client)
    assert view['recovery_status']=='caught_up'
    assert fingerprint(factory)==before and len(provider['calls'])==calls


def test_legacy_registered_source_discloses_recovery_limit_without_upgrading(http_world):
    from tests.test_workflow_event_source_binding import _seed_legacy_claim
    client,factory,provider,_,adapter=http_world
    legacy=registry.prepare_source_registration(actor_id='owner',connection_id='connection',source='outlook',
        event_types=['message.created'],callback_base_url='https://example.invalid/api/v1/workflows/event-sources/connection/notifications',db_factory=factory)
    _seed_legacy_claim(factory,legacy,adapter);setup_source(client,provider)
    before=fingerprint(factory);calls=len(provider['calls']);view=public(client)
    assert view['delivery_status']=='registered' and view['recovery_status']=='legacy_limited'
    assert view['setup_repeat_allowed'] is False
    assert fingerprint(factory)==before and len(provider['calls'])==calls
    assert 'event_reservation_version' not in document(factory)


def test_verified_never_dispatched_setup_resumes_same_original_operation_once(http_world):
    client,factory,provider,_,original=prepared(http_world)
    assert public(client)['setup_repeat_allowed'] is True
    result=client.post('/api/v1/workflows/event-sources/connection/enroll',json={})
    assert result.status_code==200 and result.json()['status']=='registered',result.text
    current=document(factory)
    assert current['operation_id']==original['operation_id']
    assert current['enrollment_claim']==original['enrollment_claim']
    assert sum(call[0]=='POST' for call in provider['calls'])==1
    assert public(client)['setup_repeat_allowed'] is False
    with factory() as db:assert db.query(TaskOperationRecord).count()==1
