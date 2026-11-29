"""Fresh-process proof of the creation-only retirement chain and maintenance join."""
import asyncio
import json
import os
import subprocess
import sys
import pytest
from core import workflow_event_source_upgrade as upgrade
from core import workflow_event_source_registration as registry
from core import outbound_operation_claim as operations
from tests.test_workflow_event_upgrade_replan import reconnect, continue_owner
from tests.test_workflow_event_upgrade_creation_contract import deleted
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


def test_separate_python_process_independently_claims_original_and_retired_receipts(http_world):
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    reconnect(factory,provider)
    assert continue_owner(factory,adapter,body)['status']=='registered'
    with factory() as db:database=db.bind.url.database
    script='''
import json,sys
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from core import workflow_event_source_registration as registry
from core import workflow_event_source_upgrade as upgrade
from core.workflow_event_source_receipt import verify_enrollment_receipt
from core.models import TaskOperationRecord
engine=create_engine('sqlite:///'+sys.argv[1])
factory=lambda:Session(engine)
document=registry.read_delivery_registration('connection',sys.argv[2],db_factory=factory)
with factory() as db:
    canonical=upgrade.verify_current_contract(db,document)
    assert verify_enrollment_receipt(db,document)==canonical
    initial=upgrade._id({'operation_id':sys.argv[2]},'create')
    original=db.query(TaskOperationRecord).filter_by(operation_id=initial).one()
    assert original.status=='failed_before_effect'
    current=db.query(TaskOperationRecord).filter_by(operation_id=canonical['operation_id']).one()
    assert current.status=='succeeded' and current.operation_id!=initial
    db.commit()
print('RESTART_PROOF='+json.dumps({'enabled':document['enabled'],'attempts':len(document['current_contract']['creation_attempts']),'original_retired':True,'current_verified':True}))
engine.dispose()
'''
    result=subprocess.run([sys.executable,'-c',script,database,old['operation_id']],env={**os.environ,'TESTING':'1','DATABASE_URL':'sqlite:///'+database},text=True,capture_output=True,timeout=90)
    assert result.returncode==0,result.stderr[-1500:]
    proof=json.loads(next(line.split('=',1)[1] for line in result.stdout.splitlines() if line.startswith('RESTART_PROOF=')))
    assert proof==dict(enabled=True,attempts=1,original_retired=True,current_verified=True)
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2


def test_existing_maintenance_recovers_known_none_with_restored_scope_without_owner_repost(http_world):
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    reconnect(factory,provider)
    result=asyncio.run(upgrade.resume_source_upgrade_once('connection',old['operation_id'],adapter,db_factory=factory))
    assert result=={'pending':False,'status':'registered'}
    document=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    assert len(document['current_contract']['creation_attempts'])==1
    assert sum(c[0]=='DELETE' for c in provider['calls'])==1
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2


def test_two_known_none_retirements_preserve_flat_original_proof(http_world,monkeypatch):
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    reconnect(factory,provider)
    real=operations.mark_status
    def stopped(record_id,status,**kwargs):
        return False if status==operations.DISPATCHING else real(record_id,status,**kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(operations,'mark_status',stopped)
        assert continue_owner(factory,adapter,body)['status']=='effect_unknown'
    from core.models import UserConnection
    from core.connection_service import ConnectionService
    with factory() as db:
        db.get(UserConnection,'connection').credentials=ConnectionService()._encrypt({'access_token':'synthetic-restored-twice'})
        db.commit()
    provider['expected_token']='synthetic-restored-twice'
    assert continue_owner(factory,adapter,body)['status']=='registered'
    document=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    assert len(document['current_contract']['creation_attempts'])==2
    assert continue_owner(factory,adapter,body)['status']=='already_applied'
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2


def test_later_lease_renewal_preserves_creation_retirement_proof(http_world,monkeypatch):
    from datetime import datetime,timedelta
    from core import workflow_event_source_renewal as renewal
    from core.workflow_event_source_receipt import verify_enrollment_receipt
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    reconnect(factory,provider)
    assert continue_owner(factory,adapter,body)['status']=='registered'
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    at=datetime.fromisoformat(current['prepared_at'])+timedelta(hours=60)
    class ClockMeta(type):
        def __instancecheck__(cls,value):return isinstance(value,datetime)
    class Clock(datetime,metaclass=ClockMeta):
        @classmethod
        def now(cls,tz=None):return at.astimezone(tz) if tz else at.replace(tzinfo=None)
    monkeypatch.setattr('core.workflow_event_source_adapters.datetime',Clock)
    result=asyncio.run(renewal.renew_source('connection',old['operation_id'],adapter,db_factory=factory,now=at))
    assert result['status']=='renewed',result
    after=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    with factory() as db:assert verify_enrollment_receipt(db,after)
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==2


def test_later_transport_replacement_retains_canonical_epoch_and_retirement_proof(http_world):
    from urllib.parse import urlsplit
    from core.workflow_event_source_receipt import verify_enrollment_receipt
    client,factory,provider,adapter,old,body,enrollment=deleted(http_world)
    reconnect(factory,provider)
    assert continue_owner(factory,adapter,body)['status']=='registered'
    current=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    sent=[c[2] for c in provider['calls'] if c[0]=='POST' and c[1].endswith('/subscriptions')][-1]
    url=urlsplit(sent['notificationUrl'])
    notice={'subscriptionId':'canonical-subscription','clientState':sent['clientState'],'lifecycleEvent':'subscriptionRemoved','subscriptionExpirationDateTime':provider['record']['expirationDateTime']}
    assert client.post(url.path+'?'+url.query,json={'value':[notice]}).status_code==202
    previous=adapter.service._make_graph_request.side_effect
    async def wire(method,url,token,data=None,**options):
        if method=='GET' and url.endswith('/subscriptions/canonical-subscription'):
            provider['calls'].append((method,url,None));return {'status':'error','code':404}
        result=await previous(method,url,token,data,**options)
        if method=='POST' and url.endswith('/subscriptions'):
            result['data']['id']='after-upgrade-transport';provider['record']['id']='after-upgrade-transport'
        return result
    adapter.service._make_graph_request.side_effect=wire
    request={'registration_id':old['operation_id'],'expected_generation':0,'acknowledge_history_gap':True}
    result=client.post('/api/v1/workflows/event-sources/connection/replace',json=request)
    assert result.status_code==200,result.text
    after=registry.read_delivery_registration('connection',old['operation_id'],db_factory=factory)
    with factory() as db:assert verify_enrollment_receipt(db,after)
    from core.connection_service import ConnectionService
    origin=ConnectionService()._decrypt(after['enrollment_origin'])
    assert origin['current_contract']['intent']['cutoff']==current['current_contract']['intent']['cutoff']
    assert len(origin['current_contract']['creation_attempts'])==1
    assert client.post('/api/v1/workflows/event-sources/connection/replace',json=request).json()['status']=='already_applied'
    assert sum(c[0]=='POST' and c[1].endswith('/subscriptions') for c in provider['calls'])==3
