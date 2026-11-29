"""Owner-requested native verification precedes the explicit destructive cutover."""
import asyncio
from datetime import datetime,timedelta,timezone
from urllib.parse import urlsplit
import httpx
import pytest
from core.connection_service import ConnectionService
from core.models import UserConnection,TaskOperationRecord,AuditLog
from core import workflow_event_source_registration as registry
from core.oauth_handler import OAuthConfig,PROVIDER_CONFIGS
from tests.test_workflow_event_source_http import http_world,setup_source
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


@pytest.fixture
def ownership_world(http_world,monkeypatch):
    client,factory,provider,principal,adapter=http_world
    old=registry.prepare_source_registration(actor_id='owner',connection_id='connection',source='outlook',event_types=['message.created'],callback_base_url='https://example.invalid/api/v1/workflows/event-sources/connection/notifications',allocate_operation=True,db_factory=factory)
    setup_source(client,provider)
    with factory() as db:
        operation=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        frozen={column.name:getattr(operation,column.name) for column in operation.__table__.columns}
        row=db.get(UserConnection,'connection');row.credentials=ConnectionService()._encrypt({'access_token':'synthetic','refresh_token':'synthetic-legacy-refresh'});row.expires_at=datetime.now(timezone.utc)-timedelta(hours=1);db.commit()
    for key in ['CLIENT_ID','CLIENT_SECRET','REDIRECT_URI']:monkeypatch.setenv('OWNERSHIP_TEST_'+key,'synthetic-ownership-config')
    config=OAuthConfig(client_id_env='OWNERSHIP_TEST_CLIENT_ID',client_secret_env='OWNERSHIP_TEST_CLIENT_SECRET',redirect_uri_env='OWNERSHIP_TEST_REDIRECT_URI',auth_url='https://provider.invalid/authorize',token_url='https://provider.invalid/token',scopes=[])
    monkeypatch.setitem(PROVIDER_CONFIGS,'microsoft',config)
    async def refresh(client,url,*,data,headers):
        assert url=='https://provider.invalid/token'
        provider['expected_token']='synthetic-owned-access'
        return httpx.Response(200,json={'access_token':'synthetic-owned-access','refresh_token':'synthetic-owned-refresh','expires_in':3600})
    monkeypatch.setattr(httpx.AsyncClient,'post',refresh)
    args=dict(user_id='owner',tenant_id='tenant',workspace_id='workspace',connection_id='connection',integration_id='outlook',provider='microsoft',db_factory=factory)
    assert asyncio.run(ConnectionService().ensure_scoped_connection_credentials(**args))['access_token']=='synthetic-owned-access'
    provider['record'].update(creatorId='mailbox-one',applicationId='synthetic-ownership-config')
    body={'registration_id':old['operation_id'],'expected_contract_version':0}
    return client,factory,provider,adapter,old,body,frozen,args


def verify(world):
    return world[0].post('/api/v1/workflows/event-sources/connection/verify-upgrade-ownership',json=world[5])


def test_native_ownership_verification_commits_only_its_proof_and_replays_without_native_mutation(ownership_world):
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    response=verify(ownership_world)
    assert response.status_code==200,response.text
    result=response.json()
    assert result['status']=='ownership_verified'
    assert result['verification']=={'effect':'committed','status':'verified','native_effect':'none'}
    assert result['registration_id']==old['operation_id']
    with factory() as db:
        operation=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        assert {column.name:getattr(operation,column.name) for column in operation.__table__.columns}==frozen
    replay=verify(ownership_world)
    assert replay.status_code==200,replay.text
    assert replay.json()['status']=='already_verified'
    assert replay.json()['operation_id']==result['operation_id']
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==1
    assert not any(c[0]=='DELETE' for c in provider['calls'])
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    assert current['enabled'] is True and 'provider_binding' not in current
    for value in ['synthetic-owned-access','synthetic-owned-refresh','synthetic-ownership-config']:
        assert value not in response.text


def counts(factory):
    with factory() as db:return db.query(TaskOperationRecord).count(),db.query(AuditLog).count()


@pytest.mark.parametrize('key,value,expected',[
    ('creatorId',None,503),('applicationId',None,503),
    ('creatorId',False,409),('applicationId',7,409),
    ('creatorId','',409),('applicationId','foreign-application',409),
    ('creatorId','foreign-principal',409),('resource','/foreign/messages',409),
    ('notificationUrl','https://foreign.invalid/callback',409)])
def test_native_missing_or_refuted_evidence_never_writes_or_mutates(ownership_world,key,value,expected):
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    before=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory);before_counts=counts(factory)
    provider['record'][key]=value
    response=verify(ownership_world)
    assert response.status_code==expected,response.text
    assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)==before
    assert counts(factory)==before_counts
    assert not any(c[0]=='DELETE' for c in provider['calls'])
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==1
    assert 'legacy_upgrade_ownership' not in before


def test_unproven_issuer_never_relabels_from_current_configuration(ownership_world):
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    with factory() as db:
        row=db.get(UserConnection,'connection');row.credentials=ConnectionService()._encrypt({'access_token':'synthetic-owned-access'});db.commit()
    before=counts(factory);calls=list(provider['calls'])
    response=verify(ownership_world)
    assert response.status_code==503,response.text
    assert response.json()['detail']['code']=='SOURCE_OWNERSHIP_ISSUER_UNAVAILABLE'
    assert counts(factory)==before and provider['calls']==calls


@pytest.mark.parametrize('change',['actor','grant','issuer_audit','issuer_operation'])
def test_peer_changes_after_native_read_refuse_the_proof(ownership_world,change):
    from core.models import User
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    previous=adapter.read;peer={}
    async def changed(*values,**options):
        observed=await previous(*values,**options)
        with factory() as db:
            if change=='actor':db.get(User,'owner').is_active=False
            elif change=='grant':
                row=db.get(UserConnection,'connection');row.credentials=ConnectionService()._encrypt({'access_token':'peer-owned-access'});peer['credentials']=row.credentials
            elif change=='issuer_audit':db.delete(db.query(AuditLog).filter_by(event_type='connection_credential_refreshed').one())
            else:db.query(TaskOperationRecord).filter_by(operation_type='generic:agent:refresh_connection_credentials').update({'status':'uncertain_effect'})
            db.commit()
        return observed
    adapter.read=changed
    response=verify(ownership_world)
    assert response.status_code in (403,503),response.text
    with factory() as db:
        assert db.query(TaskOperationRecord).filter_by(operation_type='generic:agent:verify_legacy_workflow_event_source_ownership').count()==0
        assert db.query(AuditLog).filter_by(event_type='workflow_event_source_ownership_verified').count()==0
        if change=='actor':assert db.get(User,'owner').is_active is False
        if change=='grant':assert db.get(UserConnection,'connection').credentials==peer['credentials']
        original=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        assert {c.name:getattr(original,c.name) for c in original.__table__.columns}==frozen
    assert not any(c[0]=='DELETE' for c in provider['calls'])
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==1


def test_target_peer_write_survives_losing_ownership_claim(ownership_world):
    from core import workflow_event_source_renewal as renewal
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    document=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    previous=adapter.read;peer=dict(document,peer_note='preserved')
    async def changed(*values,**options):
        observed=await previous(*values,**options)
        with factory() as db:
            renewal._write(db,document,peer,'workflow_event_source_lifecycle_received','record_workflow_event_source_lifecycle');db.commit()
        return observed
    adapter.read=changed
    assert verify(ownership_world).status_code==503
    assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)==peer
    with factory() as db:
        assert db.query(TaskOperationRecord).filter_by(operation_type='generic:agent:verify_legacy_workflow_event_source_ownership').count()==0


def test_proof_audit_failure_rolls_back_only_the_attempt(ownership_world,monkeypatch):
    from core import workflow_event_source_renewal as renewal
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    before=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory);before_counts=counts(factory);write=renewal._write
    def failed(db,prior,after,event,*values,**options):
        result=write(db,prior,after,event,*values,**options)
        if event=='workflow_event_source_ownership_verified':raise RuntimeError('synthetic ownership audit failure')
        return result
    monkeypatch.setattr(renewal,'_write',failed)
    response=verify(ownership_world)
    assert response.status_code==409,response.text
    assert response.json()['verification']['effect']=='none'
    assert response.json()['status']=='not_applied'
    assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)==before
    assert counts(factory)==before_counts
    assert not any(c[0]=='DELETE' for c in provider['calls'])


@pytest.mark.parametrize('mode',['rollback','lost_confirmation'])
def test_proof_commit_boundaries_report_the_original_identity(ownership_world,monkeypatch,mode):
    from sqlalchemy.orm import Session
    from sqlalchemy.exc import IntegrityError
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    commit=Session.commit;fired=[]
    def uncertain(db):
        row=db.query(TaskOperationRecord).filter_by(operation_type='generic:agent:verify_legacy_workflow_event_source_ownership').first()
        if row is not None and row.status=='succeeded' and not fired:
            fired.append(row.operation_id)
            if mode=='rollback':
                db.rollback();raise IntegrityError('synthetic constraint',{},Exception('synthetic rollback'))
            commit(db);raise RuntimeError('synthetic lost confirmation')
        return commit(db)
    monkeypatch.setattr(Session,'commit',uncertain)
    response=verify(ownership_world)
    assert fired
    assert response.status_code==(409 if mode=='rollback' else 503),response.text
    assert response.json()['operation_id']==fired[0]
    assert response.json()['verification']['effect']==('none' if mode=='rollback' else 'unknown')
    with factory() as db:
        proof_count=db.query(TaskOperationRecord).filter_by(operation_type='generic:agent:verify_legacy_workflow_event_source_ownership').count()
        audit_count=db.query(AuditLog).filter_by(event_type='workflow_event_source_ownership_verified').count()
        assert proof_count==audit_count==(0 if mode=='rollback' else 1)
    retry=verify(ownership_world)
    assert retry.status_code==200,retry.text
    assert retry.json()['status']==('ownership_verified' if mode=='rollback' else 'already_verified')
    assert retry.json()['operation_id']==fired[0]
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==1
    assert not any(c[0]=='DELETE' for c in provider['calls'])


def test_readback_failure_is_committed_unverified_and_does_not_repeat_reads(ownership_world,monkeypatch):
    from core import workflow_event_source_ownership as ownership
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    real=ownership.verify_ownership_proof;seen=[]
    def fail_once(db,document):
        seen.append(True)
        if len(seen)==2:raise RuntimeError('synthetic readback failure')
        return real(db,document)
    monkeypatch.setattr(ownership,'verify_ownership_proof',fail_once)
    response=verify(ownership_world)
    assert response.status_code==503,response.text
    assert response.json()['status']=='committed_unverified'
    assert response.json()['verification']['effect']=='committed'
    calls=list(provider['calls'])
    retry=verify(ownership_world)
    assert retry.status_code==200 and retry.json()['status']=='already_verified'
    assert retry.json()['operation_id']==response.json()['operation_id']
    assert provider['calls']==calls


def test_sealed_historical_issuer_context_survives_a_later_grant_version(ownership_world):
    from core import workflow_event_source_ownership as ownership
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    assert verify(ownership_world).status_code==200
    with factory() as db:
        db.get(UserConnection,'connection').credentials=ConnectionService()._encrypt({'access_token':'synthetic-later-token'})
        db.commit()
    document=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    with factory() as db:
        intent=ownership.verify_ownership_proof(db,document)
        assert intent['issuer']['application']['client_id']=='synthetic-ownership-config'
    calls=list(provider['calls'])
    assert verify(ownership_world).status_code==503
    assert provider['calls']==calls


def test_verified_unbound_owner_can_prepare_separate_consented_cutover(ownership_world):
    from core import workflow_event_source_upgrade as upgrade
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    assert verify(ownership_world).status_code==200
    result=asyncio.run(upgrade.prepare_contract_upgrade(actor_id='owner',connection_id='connection',
        registration_id=old['operation_id'],expected_contract_version=0,
        acknowledge_history_gap=True,history_mode='from_now',adapter=adapter,db_factory=factory))
    assert result['status']=='upgrade_prepared'
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    assert current['enabled'] is False
    assert 'provider_binding' not in current
    with factory() as db:
        intent=upgrade.verify_pending_upgrade(db,current)
        assert intent['plan_document']['provider_binding']['user_id']=='mailbox-one'
        operation=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        assert {c.name:getattr(operation,c.name) for c in operation.__table__.columns}==frozen
    assert not any(c[0]=='DELETE' for c in provider['calls'])
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==1


@pytest.mark.parametrize('field,value',[('creatorId','other-owner'),('applicationId','other-application'),('creatorId',None),('applicationId',None)])
def test_changed_native_owner_after_proof_cannot_prepare(ownership_world,field,value):
    from core import workflow_event_source_upgrade as upgrade
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    assert verify(ownership_world).status_code==200
    before=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    provider['record'][field]=value
    with pytest.raises(registry.SourceRegistrationError,match='SOURCE_OWNERSHIP_REFUTED'):
        asyncio.run(upgrade.prepare_contract_upgrade(actor_id='owner',connection_id='connection',
            registration_id=old['operation_id'],expected_contract_version=0,
            acknowledge_history_gap=True,history_mode='from_now',adapter=adapter,db_factory=factory))
    assert registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)==before
    assert not any(c[0]=='DELETE' for c in provider['calls'])


def test_verified_unbound_cutover_creates_once_and_replays(ownership_world):
    from core import workflow_event_source_upgrade as upgrade
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    assert verify(ownership_world).status_code==200
    previous=adapter.service._make_graph_request.side_effect
    provider['legacy_removed']=False
    async def wire(method,url,token,data=None,**options):
        if url.endswith('/subscriptions/provider-subscription'):
            if method=='DELETE':
                provider['calls'].append((method,url,None));provider['legacy_removed']=True
                return {'status':'success','data':None}
            if method=='GET' and provider['legacy_removed']:
                provider['calls'].append((method,url,None));return {'status':'error','code':404}
        result=await previous(method,url,token,data,**options)
        if method=='POST' and url.endswith('/subscriptions'):
            assert options.get('prefer_immutable_id') is True
            result['data']['id']='upgraded-subscription';provider['record']['id']='upgraded-subscription'
        return result
    adapter.service._make_graph_request.side_effect=wire
    kwargs=dict(actor_id='owner',connection_id='connection',registration_id=old['operation_id'],
        expected_contract_version=0,acknowledge_history_gap=True,history_mode='from_now',adapter=adapter,db_factory=factory)
    result=asyncio.run(upgrade.upgrade_source_contract(**kwargs))
    assert result['status']=='registered',result
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    with factory() as db:
        upgrade.verify_current_contract(db,current)
        original=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        assert {c.name:getattr(original,c.name) for c in original.__table__.columns}==frozen
    assert current['provider_binding']['user_id']=='mailbox-one'
    replay=asyncio.run(upgrade.upgrade_source_contract(**kwargs))
    assert replay['status']=='already_applied',replay
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2


@pytest.mark.parametrize('change',['creator','application','proof_audit','issuer_audit','issuer_after_read'])
def test_consented_unbound_delete_rechecks_ownership_before_dispatch(ownership_world,change):
    from core import workflow_event_source_upgrade as upgrade
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    assert verify(ownership_world).status_code==200
    common=dict(actor_id='owner',connection_id='connection',registration_id=old['operation_id'],adapter=adapter,db_factory=factory)
    asyncio.run(upgrade.prepare_contract_upgrade(**common,expected_contract_version=0,
        acknowledge_history_gap=True,history_mode='from_now'))
    before=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    if change=='creator':provider['record']['creatorId']='other-owner'
    elif change=='application':provider['record']['applicationId']='other-application'
    elif change in ('proof_audit','issuer_audit'):
        event='workflow_event_source_ownership_verified' if change=='proof_audit' else 'connection_credential_refreshed'
        with factory() as db:
            db.delete(db.query(AuditLog).filter_by(event_type=event).one());db.commit()
    else:
        read=adapter.read
        async def changed(*values,**options):
            observed=await read(*values,**options)
            with factory() as db:
                db.delete(db.query(AuditLog).filter_by(event_type='connection_credential_refreshed').one());db.commit()
            return observed
        adapter.read=changed
    if change=='issuer_after_read':
        # Existing operation arbiter rolls back its failed transition and returns
        # False; the controller conservatively reports pending confirmation.
        result=asyncio.run(upgrade.reconcile_legacy_deletion(**common))
        assert result['status']=='delete_confirmation_pending'
        assert result['do_not_repeat'] is True
    else:
        with pytest.raises(registry.SourceRegistrationError):
            asyncio.run(upgrade.reconcile_legacy_deletion(**common))
    assert not any(c[0]=='DELETE' for c in provider['calls'])
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==1
    with factory() as db:
        assert db.query(TaskOperationRecord).filter_by(operation_type='generic:agent:delete_legacy_workflow_event_source').one().status=='claimed'
        original=db.query(TaskOperationRecord).filter_by(operation_id=old['operation_id']).one()
        assert {c.name:getattr(original,c.name) for c in original.__table__.columns}==frozen


def test_public_status_requires_current_sealed_ownership_before_upgrade(ownership_world):
    from tests.test_workflow_event_source_status import public
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    calls=list(provider['calls'])
    before=public(client)
    assert before['ownership_verification_allowed'] is True
    assert before['ownership_verified'] is False
    assert before['contract_upgrade_allowed'] is False
    assert provider['calls']==calls
    result=verify(ownership_world).json()
    calls=list(provider['calls'])
    after=public(client)
    assert after['ownership_verified'] is True
    assert after['ownership_operation_id']==result['operation_id']
    assert after['ownership_verification_allowed'] is False
    assert after['contract_upgrade_allowed'] is True
    assert provider['calls']==calls
    with factory() as db:
        db.delete(db.query(AuditLog).filter_by(event_type='workflow_event_source_ownership_verified').one());db.commit()
    refused=public(client)
    assert refused.get('ownership_verified') is not True
    assert refused.get('contract_upgrade_allowed') is not True
    assert provider['calls']==calls


def test_public_ownership_status_cannot_adopt_a_later_unproven_grant(ownership_world):
    from tests.test_workflow_event_source_status import public
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    assert verify(ownership_world).status_code==200
    with factory() as db:
        db.get(UserConnection,'connection').credentials=ConnectionService()._encrypt({'access_token':'synthetic-unproven-peer-grant'})
        db.commit()
    calls=list(provider['calls'])
    view=public(client)
    assert view.get('ownership_verified') is not True
    assert view.get('ownership_verification_allowed') is not True
    assert view.get('contract_upgrade_allowed') is not True
    assert provider['calls']==calls
