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
