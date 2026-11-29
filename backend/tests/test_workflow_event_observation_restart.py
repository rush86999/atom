"""Fresh-process callback reloads the original encrypted observation and receipt."""
import os
import subprocess
import sys
from pathlib import Path
from tests.test_workflow_event_source_http import http_world, setup_source, save_rule
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db

CHILD = r'''
import asyncio, json, sys
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from fastapi import FastAPI
from fastapi.testclient import TestClient
from core.models import TenantSetting, WorkflowExecution
from core import workflow_event_source_routes as routes
from core import workflow_endpoints as workflows
from core import workflow_event_source_registration as registry
from core import execution_state_manager as esm
from core.connection_service import ConnectionService
from core.workflow_event_source_adapters import OutlookMailSourceAdapter
from integrations.microsoft365_service import Microsoft365Service
path=sys.argv[1]
assert 'pytest-' in path and path.endswith('workflow_event_reservations.db')
engine=create_engine('sqlite:///'+path)
factory=lambda:Session(engine)
async_engine=create_async_engine('sqlite+aiosqlite:///'+path)
async_factory=async_sessionmaker(async_engine,expire_on_commit=False)
@asynccontextmanager
async def async_db():
    async with async_factory() as db:yield db
esm.get_async_db_session=async_db
with factory() as db:
    row=db.query(TenantSetting).filter(TenantSetting.setting_key.startswith('workflow_event_source:',autoescape=True)).one()
    document=registry._read_document(row)
    assert db.query(WorkflowExecution).count()==1
service=Microsoft365Service(config={});adapter=OutlookMailSourceAdapter(service=service)
plan=adapter.material(document)
record={'id':document['provider_subscription_id'],'resource':plan['resource'],'changeType':plan['change_type'],
        'notificationUrl':plan['callback_url'],'expirationDateTime':plan['expires_at'],'clientState':None}
if 'lifecycle_callback_url' in plan:record['lifecycleNotificationUrl']=plan['lifecycle_callback_url']
requests=[]
async def wire(method,url,token,data=None,**options):
    requests.append((method,url))
    if method!='GET':raise AssertionError('restart must not mutate provider')
    if url.endswith('/me?$select=id'):value={'id':document['provider_binding']['user_id']}
    elif url.endswith('/me/mailFolders/Inbox?$select=id'):value={'id':document['provider_binding']['folder_id']}
    elif '/subscriptions/' in url:value=record
    else:raise AssertionError('message content unavailable after restart')
    return {'status':'success','data':value}
service._make_graph_request=wire
routes._database_factory=lambda:factory
routes.source_adapter=lambda source:adapter
workflows.WORKFLOWS_FILE=sys.argv[2]
parts=urlsplit(document['callback_url'])
secret=ConnectionService()._decrypt(document['receiver_state_ciphertext'])['client_state']
app=FastAPI();app.include_router(workflows.router,prefix='/api/v1/workflows')
with TestClient(app) as client:
    response=client.post(parts.path+'?'+parts.query,json={'value':[{
        'subscriptionId':document['provider_subscription_id'],'clientState':secret,
        'changeType':'created','resourceData':{'id':'message-one'}}]})
    assert response.status_code==200,response.text
    assert response.json()['duplicates']==1 and response.json()['admitted']==0,response.text
assert not any('/messages/' in url for _,url in requests)
with factory() as db:assert db.query(WorkflowExecution).count()==1
asyncio.run(async_engine.dispose());engine.dispose()
print('fresh-process callback verified; one original execution; zero message-content requests')
'''


def test_fresh_process_callback_uses_original_ciphertext_without_content(http_world):
    from core import workflow_endpoints as workflows
    client,factory,provider,_,_=http_world
    _,callback,item=setup_source(client,provider);save_rule(client)
    first=client.post(callback,json={'value':[item]})
    assert first.status_code==200 and first.json()['admitted']==1,first.text
    with factory() as db:path=db.get_bind().url.database
    assert 'pytest-' in path
    result=subprocess.run([sys.executable,'-c',CHILD,path,workflows.WORKFLOWS_FILE],
        cwd=Path(workflows.__file__).resolve().parents[1],
        env={**os.environ,'TESTING':'1','DATABASE_URL':'sqlite:///'+path,
             'PYTHONPATH':str(Path(workflows.__file__).resolve().parents[1])},capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stdout[-4000:]+'\n'+result.stderr[-4000:]
    assert 'fresh-process callback verified' in result.stdout
