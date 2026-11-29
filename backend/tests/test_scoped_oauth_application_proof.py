"""Issuer association must come from the exact successful scoped refresh receipt."""
import asyncio
import json
import pytest
from core.models import UserConnection,TaskOperationRecord,AuditLog
from tests.test_scoped_connection_refresh import refresh_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


def application(service,args,**changes):
    return service.get_scoped_oauth_application(**dict(args,**changes))


def test_successful_refresh_retains_exact_application_without_another_provider_call(refresh_world):
    factory,service,args,wire,old=refresh_world
    first=asyncio.run(service.ensure_scoped_connection_credentials(**args))
    assert first['access_token']=='synthetic-new-access'
    with factory() as db:
        row=db.get(UserConnection,'connection')
        frozen=(row.credentials,row.updated_at,db.query(TaskOperationRecord).count(),db.query(AuditLog).count())
    result=application(service,args)
    assert result=={'provider':'microsoft','client_id':'synthetic-config-value','token_url':'https://provider.invalid/token'}
    assert wire['calls']==1
    with factory() as db:
        row=db.get(UserConnection,'connection')
        assert (row.credentials,row.updated_at,db.query(TaskOperationRecord).count(),db.query(AuditLog).count())==frozen


def test_legacy_or_client_supplied_descriptor_cannot_certify_issuer(refresh_world):
    factory,service,args,wire,old=refresh_world
    assert application(service,args) is None
    with factory() as db:
        db.get(UserConnection,'connection').credentials=service._encrypt({'access_token':'synthetic-old-access','_oauth_application':{'provider':'microsoft','client_id':'forged','token_url':'https://provider.invalid/token'}})
        db.commit()
    assert application(service,args) is None
    assert wire['calls']==0


@pytest.mark.parametrize('damage',['receipt','audit','operation','credentials','token','scope','inactive'])
def test_broken_current_grant_proof_is_unavailable_not_repaired(refresh_world,damage):
    from core.models import User
    factory,service,args,wire,old=refresh_world
    asyncio.run(service.ensure_scoped_connection_credentials(**args))
    with factory() as db:
        row=db.get(UserConnection,'connection');operation=db.query(TaskOperationRecord).one();audit=db.query(AuditLog).one()
        if damage=='receipt':operation.result_json={'connection_id':'connection'}
        elif damage=='audit':db.delete(audit)
        elif damage=='operation':operation.status='uncertain_effect'
        elif damage=='credentials':row.credentials=service._encrypt(service._decrypt(row.credentials))
        elif damage=='token':
            value=service._decrypt(row.credentials);value['access_token']='synthetic-changed-access';row.credentials=service._encrypt(value)
        elif damage=='scope':row.workspace_id='foreign'
        else:db.get(User,'owner').is_active=False
        db.commit()
        original=(row.credentials,db.query(TaskOperationRecord).count(),db.query(AuditLog).count())
    assert application(service,args) is None
    assert wire['calls']==1
    with factory() as db:
        row=db.get(UserConnection,'connection')
        assert (row.credentials,db.query(TaskOperationRecord).count(),db.query(AuditLog).count())==original


def test_current_configuration_cannot_relabel_an_already_issued_grant(refresh_world,monkeypatch):
    factory,service,args,wire,old=refresh_world
    asyncio.run(service.ensure_scoped_connection_credentials(**args))
    monkeypatch.setenv('TEST_REFRESH_CLIENT_ID','synthetic-different-app')
    result=application(service,args)
    assert result['client_id']=='synthetic-config-value'
    assert application(service,args,provider='google') is None
    assert application(service,args,workspace_id='foreign') is None
    assert wire['calls']==1


def test_provider_metadata_and_midflight_configuration_cannot_choose_application(refresh_world,monkeypatch,caplog):
    factory,service,args,wire,old=refresh_world
    wire['grant']['_oauth_application']={'client_id':'synthetic-forged-app','client_secret':'synthetic-forged-secret'}
    wire['after']=lambda:monkeypatch.setenv('TEST_REFRESH_CLIENT_ID','synthetic-midflight-app')
    result=asyncio.run(service.ensure_scoped_connection_credentials(**args))
    assert application(service,args)['client_id']=='synthetic-config-value'
    assert result['_oauth_application']['client_id']=='synthetic-config-value'
    assert 'client_secret' not in result['_oauth_application']
    with factory() as db:
        operation=db.query(TaskOperationRecord).one();audit=db.query(AuditLog).one()
        public=json.dumps(operation.result_json)+audit.metadata_json+caplog.text
        for value in ['synthetic-new-access','synthetic-new-refresh','synthetic-forged-secret','synthetic-config-value']:
            assert value not in public
    assert wire['calls']==1


def test_proof_can_be_bound_to_the_observed_ciphertext_without_refresh(refresh_world):
    factory,service,args,wire,old=refresh_world
    asyncio.run(service.ensure_scoped_connection_credentials(**args))
    with factory() as db:encrypted=db.get(UserConnection,'connection').credentials
    assert application(service,args,expected_encrypted_credentials=encrypted)['provider']=='microsoft'
    assert application(service,args,expected_encrypted_credentials=old) is None
    assert application(service,args,expected_encrypted_credentials=True) is None
    assert wire['calls']==1


def test_expired_connection_has_no_current_application_proof(refresh_world):
    from datetime import datetime,timedelta,timezone
    factory,service,args,wire,old=refresh_world
    asyncio.run(service.ensure_scoped_connection_credentials(**args))
    with factory() as db:
        db.get(UserConnection,'connection').expires_at=datetime.now(timezone.utc)-timedelta(seconds=1)
        db.commit()
    assert application(service,args) is None
    assert wire['calls']==1


def test_duplicate_or_foreign_audit_is_not_unique_issuance_proof(refresh_world):
    factory,service,args,wire,old=refresh_world
    asyncio.run(service.ensure_scoped_connection_credentials(**args))
    with factory() as db:
        row=db.query(AuditLog).one()
        fields={column.name:getattr(row,column.name) for column in row.__table__.columns if column.name not in ('id','timestamp')}
        db.add(AuditLog(id='duplicate-issuance-audit',**fields));db.commit()
    assert application(service,args) is None
    with factory() as db:
        db.delete(db.get(AuditLog,'duplicate-issuance-audit'))
        db.query(AuditLog).update({'workspace_id':'foreign'});db.commit()
    assert application(service,args) is None
    assert wire['calls']==1


def test_alias_operation_row_is_not_unambiguous_issuance_proof(refresh_world):
    factory,service,args,wire,old=refresh_world
    asyncio.run(service.ensure_scoped_connection_credentials(**args))
    with factory() as db:
        row=db.query(TaskOperationRecord).one()
        values={column.name:getattr(row,column.name) for column in row.__table__.columns if column.name not in ('id','created_at','updated_at','run_id','idempotency_key')}
        db.add(TaskOperationRecord(id='alias-issuance-operation',run_id='different-run',idempotency_key='different-key',**values))
        db.commit()
    assert application(service,args) is None
    assert wire['calls']==1
