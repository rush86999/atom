"""Real source/claim/audit/grant and encrypted cache, scratch SQLite only."""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
import pytest
from sqlalchemy import update
from core import workflow_event_observation as observations
from core import workflow_event_source_registration as registry
from core.workflow_event_source_binding import snapshot, claim
from core.workflow_event_source_enrollment import enroll_source
from core.connection_service import ConnectionService
from core.models import TenantSetting, AuditLog, TaskOperationRecord, User, UserConnection
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


@pytest.fixture
def observation_world(enrollment_world):
    factory,params,args,provider=enrollment_world
    assert asyncio.run(enroll_source(**args))['status']=='registered'
    with factory() as db:
        document=registry._read_document(db.query(TenantSetting).one())
        grant=snapshot(db,'owner','connection','outlook',expected_credentials={'access_token':'synthetic'},require_manage=False)
    def guard(db):
        claim(db,grant)
        registry.claim_delivery_registration(db,document)
    reference=dict(document=document,event_type='message.created',
        provider_event_id=args['adapter'].event_identity('unit-message',document=document),guard=guard)
    payload={'subject':'private-observation-text','message_id':'unit-message'}
    at=datetime(2026,11,28,10,tzinfo=timezone.utc)
    return factory,reference,payload,at


def stored(world):
    factory,arguments,payload,at=world
    return observations.store_observation(db_factory=factory,**arguments,payload=payload,occurred_at=at)


def cache_row(db):
    return db.query(TenantSetting).filter(TenantSetting.setting_key.startswith(observations._PREFIX,autoescape=True)).one()


def test_encrypted_first_winner_is_immutable_and_claimable(observation_world):
    factory,arguments,payload,at=observation_world
    first=stored(observation_world)
    second=observations.store_observation(db_factory=factory,**arguments,payload={'subject':'changed'},occurred_at=at)
    assert second==first and first.event['payload']==payload
    assert first.event['occurred_at']==first.occurred_at==at.isoformat()
    mutated=first.event;mutated['payload']['subject']='caller mutation'
    assert first.event['payload']==payload
    with factory() as db:
        assert observations.claim_observation(db,expected=first,**arguments)==first
        row=cache_row(db)
        assert payload['subject'] not in row.setting_value
        audit=db.get(AuditLog,observations._audit_id(first.key))
        assert all(v not in audit.metadata_json for v in (payload['subject'],'unit-message',arguments['provider_event_id']))
        assert db.query(TaskOperationRecord).count()==1 and db.query(AuditLog).count()==3
        assert db.query(TenantSetting).count()==2


@pytest.mark.parametrize('field',['user_id','tenant_id','workspace_id','resource','action','event_type',
    'security_level','threat_level','success','metadata_json','missing'])
def test_wrong_original_audit_never_repairs_or_rewrites(observation_world,field):
    factory,arguments,payload,at=observation_world
    first=stored(observation_world)
    with factory() as db:
        row=db.get(AuditLog,observations._audit_id(first.key))
        if field=='missing':db.delete(row)
        else:setattr(row,field,False if field=='success' else '{}' if field=='metadata_json' else 'wrong')
        db.commit()
    with factory() as db,pytest.raises(observations.ObservationError):observations.read_observation(db,**arguments)
    with pytest.raises(observations.ObservationError):
        observations.store_observation(db_factory=factory,**arguments,payload=payload,occurred_at=at)
    with factory() as db:
        assert db.query(TenantSetting).count()==2
        assert db.query(AuditLog).count()==(2 if field=='missing' else 3)


@pytest.mark.parametrize('move_audit',[False,True])
def test_missing_cache_retained_audit_refuses_recreation(observation_world,move_audit):
    factory,arguments,payload,at=observation_world
    first=stored(observation_world)
    with factory() as db:
        db.delete(cache_row(db))
        if move_audit:db.get(AuditLog,observations._audit_id(first.key)).tenant_id='peer'
        db.commit()
    with factory() as db,pytest.raises(observations.ObservationError):observations.read_observation(db,**arguments)
    with pytest.raises(observations.ObservationError):
        observations.store_observation(db_factory=factory,**arguments,payload=payload,occurred_at=at)
    with factory() as db:assert db.query(TenantSetting).count()==1 and db.query(AuditLog).count()==3


@pytest.mark.parametrize('change',['schema','scope','provenance','plaintext','ciphertext','time','payload'])
def test_malformed_private_material_refused(observation_world,change):
    factory,arguments,payload,at=observation_world
    first=stored(observation_world)
    with factory() as db:
        row=cache_row(db);material=json.loads(row.setting_value)
        if change=='schema':material['schema']='wrong'
        elif change=='scope':material['scope']['workspace_id']='peer'
        elif change=='provenance':material['source_operation_id']='wrong-original-operation'
        elif change=='plaintext':material['ciphertext']=json.dumps({'schema':observations._SCHEMA,'payload':payload,'occurred_at':at.isoformat()})
        elif change=='ciphertext':material['ciphertext']='malformed encrypted value'
        else:
            envelope=ConnectionService()._decrypt(material['ciphertext'])
            if change=='time':envelope['occurred_at']='2026-11-28T10:00:00'
            else:envelope['payload']=['invalid mapping']
            material['ciphertext']=ConnectionService()._encrypt(envelope)
        row.setting_value=registry._json(material)
        # Give the malformed material a matching digest to isolate envelope
        # validation from the independently tested audit mismatch refusal.
        audit=db.get(AuditLog,observations._audit_id(first.key))
        audit.metadata_json=registry._json(observations._metadata(first.key,material))
        db.commit()
    with factory() as db,pytest.raises(observations.ObservationError):observations.read_observation(db,**arguments)


def test_semantic_json_spacing_and_timestamps_preserved(observation_world):
    factory,arguments,_,_=observation_world
    first=stored(observation_world)
    with factory() as db:
        row=cache_row(db)
        row.setting_value=json.dumps(json.loads(row.setting_value),indent=2)
        raw=row.setting_value
        audit=db.get(AuditLog,observations._audit_id(first.key))
        audit.metadata_json=json.dumps(json.loads(audit.metadata_json),indent=2)
        audit_raw=audit.metadata_json
        db.commit()
    with factory() as db:before=cache_row(db).updated_at
    with factory() as db:
        assert observations.claim_observation(db,expected=first,**arguments)==first
        db.commit()
    with factory() as db:
        assert cache_row(db).setting_value==raw and cache_row(db).updated_at==before
        assert db.get(AuditLog,observations._audit_id(first.key)).metadata_json==audit_raw


@pytest.mark.parametrize('target',['actor','connection','grant'])
def test_cached_payload_does_not_grant_current_authority(observation_world,target):
    factory,arguments,_,_=observation_world
    stored(observation_world)
    with factory() as db:
        if target=='actor':db.get(User,'owner').is_active=False
        elif target=='connection':db.get(UserConnection,'connection').workspace_id='peer'
        else:db.get(UserConnection,'connection').credentials=ConnectionService()._encrypt({'access_token':'changed'})
        db.commit()
    with factory() as db,pytest.raises(Exception):observations.read_observation(db,**arguments)


def test_read_never_flushes_or_commits_unrelated_caller_edit(observation_world):
    factory,arguments,_,_=observation_world
    stored(observation_world)
    with factory() as db:
        actor=db.get(User,'owner');old=actor.first_name;actor.first_name='caller pending'
        assert observations.read_observation(db,**arguments) is not None
        assert actor.first_name=='caller pending' and actor in db.dirty
        with factory() as peer:assert peer.get(User,'owner').first_name==old
        db.rollback()


@pytest.mark.parametrize('payload',[{1:'wrong'}, {'value':float('nan')},{'value':b'bytes'}, {'value':Decimal('1.1')}])
def test_lossy_payload_refuses_atomically(observation_world,payload):
    factory,arguments,_,at=observation_world
    with pytest.raises(observations.ObservationError):
        observations.store_observation(db_factory=factory,**arguments,payload=payload,occurred_at=at)
    with factory() as db:assert db.query(TenantSetting).count()==1 and db.query(AuditLog).count()==2


@pytest.mark.parametrize('at',[None,True,'bad-time','2026-11-28T10:00:00',datetime(2026,11,28)])
def test_missing_or_naive_provider_time_never_guessed(observation_world,at):
    factory,arguments,payload,_=observation_world
    with pytest.raises(observations.ObservationError):
        observations.store_observation(db_factory=factory,**arguments,payload=payload,occurred_at=at)
    with factory() as db:assert db.query(TenantSetting).count()==1 and db.query(AuditLog).count()==2


def test_competing_observations_return_one_first_payload(observation_world):
    factory,arguments,_,at=observation_world
    def store(value):return observations.store_observation(db_factory=factory,**arguments,payload={'subject':value},occurred_at=at)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(store,['first candidate','second candidate']))
    assert results[0]==results[1]
    assert results[0].event['payload']['subject'] in ('first candidate','second candidate')
    with factory() as db:assert db.query(TenantSetting).count()==2 and db.query(AuditLog).count()==3


def test_async_guard_is_not_silently_unchecked(observation_world):
    factory,arguments,_,_=observation_world
    async def unchecked(db):return None
    arguments=dict(arguments,guard=unchecked)
    with factory() as db,pytest.raises(observations.ObservationError):observations.read_observation(db,**arguments)


@pytest.mark.parametrize('target',['cache','audit'])
def test_competing_sql_material_cannot_pass_a_noop_claim(observation_world,monkeypatch,target):
    from sqlalchemy.sql.dml import Update
    factory,arguments,_,_=observation_world
    first=stored(observation_world)
    with factory() as db:
        execute=db.execute;changed=[]
        def race(stmt,*args,**kwargs):
            if isinstance(stmt,Update) and not changed:
                params=stmt.compile().params
                wanted=first.setting_id if target=='cache' else observations._audit_id(first.key)
                table=TenantSetting.__table__ if target=='cache' else AuditLog.__table__
                if stmt.table.name==table.name and wanted in params.values():
                    changed.append(True)
                    if target=='cache':execute(update(TenantSetting).where(TenantSetting.id==wanted).values(setting_value='{}'))
                    else:execute(update(AuditLog).where(AuditLog.id==wanted).values(metadata_json='{}'))
            return execute(stmt,*args,**kwargs)
        monkeypatch.setattr(db,'execute',race)
        with pytest.raises(observations.ObservationError):observations.claim_observation(db,expected=first,**arguments)
        assert changed
        # Claim helper never rolls back its caller; the caller retains the
        # simulated winning SQL material until it deliberately rolls back.
        if target=='cache':assert db.get(TenantSetting,first.setting_id).setting_value=='{}'
        else:assert db.get(AuditLog,observations._audit_id(first.key)).metadata_json=='{}'
        db.rollback()


def test_store_audit_failure_leaves_no_partial_observation(observation_world,monkeypatch):
    from contextlib import contextmanager
    factory,arguments,payload,at=observation_world
    attempted=[]
    @contextmanager
    def failed():
        with factory() as db:
            add=db.add
            def refuse(row,*args,**kwargs):
                if isinstance(row,AuditLog):
                    attempted.append(True)
                    raise RuntimeError('synthetic audit refusal after cache was staged')
                return add(row,*args,**kwargs)
            monkeypatch.setattr(db,'add',refuse)
            yield db
    with pytest.raises(observations.ObservationError):
        observations.store_observation(db_factory=failed,**arguments,payload=payload,occurred_at=at)
    assert attempted
    with factory() as db:assert db.query(TenantSetting).count()==1 and db.query(AuditLog).count()==2


def test_new_store_readback_cannot_adopt_a_changed_winner(observation_world):
    from contextlib import contextmanager
    factory,arguments,payload,at=observation_world
    calls=[]
    @contextmanager
    def moved():
        calls.append(True)
        if len(calls)==2:
            with factory() as db:
                row=cache_row(db);material=json.loads(row.setting_value)
                envelope=ConnectionService()._decrypt(material['ciphertext'])
                envelope['payload']['subject']='changed after original store'
                material['ciphertext']=ConnectionService()._encrypt(envelope)
                row.setting_value=registry._json(material)
                db.get(AuditLog,observations._audit_id(row.setting_key)).metadata_json=registry._json(observations._metadata(row.setting_key,material))
                db.commit()
        with factory() as db:yield db
    with pytest.raises(observations.ObservationError):
        observations.store_observation(db_factory=moved,**arguments,payload=payload,occurred_at=at)
    with factory() as db:
        row=cache_row(db);envelope=ConnectionService()._decrypt(json.loads(row.setting_value)['ciphertext'])
        assert envelope['payload']['subject']=='changed after original store'
        assert db.query(AuditLog).count()==3


def test_lost_commit_confirmation_recovers_original_observation(observation_world,monkeypatch):
    from contextlib import contextmanager
    factory,arguments,payload,at=observation_world
    committed=[]
    @contextmanager
    def uncertain():
        with factory() as db:
            commit=db.commit
            def lost():
                commit();committed.append(True)
                raise RuntimeError('synthetic lost confirmation')
            monkeypatch.setattr(db,'commit',lost)
            yield db
    with pytest.raises(observations.ObservationError):
        observations.store_observation(db_factory=uncertain,**arguments,payload=payload,occurred_at=at)
    assert committed
    retry=observations.store_observation(db_factory=factory,**arguments,payload={'subject':'replacement'},occurred_at=at)
    assert retry.event['payload']==payload
    with factory() as db:assert db.query(TenantSetting).count()==2 and db.query(AuditLog).count()==3


@pytest.mark.parametrize('version',[None,True,2,'1'])
def test_missing_or_wrong_contract_version_never_invented(observation_world,version):
    factory,arguments,payload,at=observation_world
    document=dict(arguments['document'])
    if version is None:document.pop('event_observation_version')
    else:document['event_observation_version']=version
    arguments=dict(arguments,document=document)
    with factory() as db,pytest.raises(observations.ObservationError):observations.read_observation(db,**arguments)
    with pytest.raises(observations.ObservationError):
        observations.store_observation(db_factory=factory,**arguments,payload=payload,occurred_at=at)
    with factory() as db:assert db.query(TenantSetting).count()==1 and db.query(AuditLog).count()==2
