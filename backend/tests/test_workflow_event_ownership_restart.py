"""A fresh interpreter verifies the sealed historical ownership ledgers locally."""
import json
import os
import subprocess
import sys
from tests.test_workflow_event_upgrade_ownership import (
    ownership_world, verify, http_world, enrollment_world, source_world, event_db,
)


def test_fresh_process_verifies_sealed_ownership_without_native_transport(ownership_world):
    client,factory,provider,adapter,old,body,frozen,args=ownership_world
    response=verify(ownership_world)
    assert response.status_code==200,response.text
    with factory() as db:database=db.bind.url.database
    before=list(provider['calls'])
    script='''
import json,sys
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from core import workflow_event_source_registration as registry
from core.workflow_event_source_ownership import verify_ownership_proof
from unittest.mock import AsyncMock
from integrations.microsoft365_service import Microsoft365Service
transport=AsyncMock(side_effect=AssertionError('Native transport forbidden in restart proof'))
Microsoft365Service._make_graph_request=transport
engine=create_engine('sqlite:///'+sys.argv[1])
factory=lambda:Session(engine)
document=registry.read_delivery_registration('connection',sys.argv[2],db_factory=factory)
with factory() as db:
    registry.claim_delivery_registration(db,document)
    proof=verify_ownership_proof(db,document)
    assert proof['operation_id']==sys.argv[3]
    assert proof['binding']['user_id']=='mailbox-one'
    assert document['enabled'] is True and 'provider_binding' not in document
    db.commit()
transport.assert_not_called()
print('OWNERSHIP_RESTART_PROOF='+json.dumps({'verified':True,'original_unbound':True,'native_mutation':False}))
engine.dispose()
'''
    result=subprocess.run([sys.executable,'-c',script,database,old['operation_id'],response.json()['operation_id']],
        env={**os.environ,'TESTING':'1','DATABASE_URL':'sqlite:///'+database},
        capture_output=True,text=True,timeout=90)
    assert result.returncode==0,result.stderr[-1500:]
    record=json.loads(next(line.split('=',1)[1] for line in result.stdout.splitlines() if line.startswith('OWNERSHIP_RESTART_PROOF=')))
    assert record=={'verified':True,'original_unbound':True,'native_mutation':False}
    assert provider['calls']==before
