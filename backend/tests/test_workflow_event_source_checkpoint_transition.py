"""Source lifecycle writes must not invalidate unchanged cursor proof."""
from tests.test_workflow_event_source_catchup import catchup_world
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_lifecycle import report
from tests.test_workflow_event_source_status import public


def test_missed_report_after_completed_page_keeps_prior_cursor_verifiable(catchup_world):
    client,_,provider,_,callback,content,run=catchup_world
    assert run()['status']=='caught_up'
    assert client.post(callback,json={'value':[report(provider,content,'missed')]}).status_code==202
    view=public(client)
    assert view['recovery_status']=='pending',view
    assert run()['status']=='caught_up'
    assert public(client)['recovery_status']=='caught_up'

import asyncio
import json
import pytest
from datetime import datetime, timedelta
from core import workflow_event_source_catchup as catchup
from core import workflow_event_source_renewal as renewal
from core.models import AuditLog
from tests.test_workflow_event_source_catchup import document
from tests.test_workflow_event_source_status import fingerprint


def test_renewed_lease_preserves_completed_cursor_and_original_coverage(catchup_world,monkeypatch):
    client,factory,provider,adapter,_,_,run=catchup_world
    run();before=document(factory);state=catchup._state(before)
    expiry=renewal._time(renewal._current_plan(before,adapter)['expires_at'])
    at=expiry-timedelta(hours=12)
    class ClockMeta(type):
        def __instancecheck__(cls,value):return isinstance(value,datetime)
    class Clock(datetime,metaclass=ClockMeta):
        @classmethod
        def now(cls,tz=None):return at.astimezone(tz) if tz else at.replace(tzinfo=None)
    monkeypatch.setattr('core.workflow_event_source_adapters.datetime',Clock)
    result=asyncio.run(renewal.renew_source('connection',before['operation_id'],adapter,
        db_factory=factory,now=expiry-timedelta(hours=12)))
    assert result['status']=='renewed',result
    after=catchup._state(document(factory))
    assert after['revision']==state['revision']+2
    assert {k:v for k,v in after.items() if k!='revision'}=={k:v for k,v in state.items() if k!='revision'}
    assert public(client)['recovery_status']=='caught_up'
    assert run()['status']=='caught_up'
    assert sum(call[0]=='POST' for call in provider['calls'])==1


@pytest.mark.parametrize('damage',['checkpoint_missing','parent_missing','parent_scope','parent_material',
    'alias_scope','alias_material','alias_target','alias_type'])
def test_transition_requires_both_exact_audit_rows(catchup_world,damage):
    client,factory,provider,_,callback,content,run=catchup_world
    run();assert client.post(callback,json={'value':[report(provider,content,'missed')]}).status_code==202
    current=document(factory);state=catchup._state(current)
    with factory() as db:
        row=db.get(AuditLog,catchup._checkpoint_id(current,state['revision']))
        metadata=json.loads(row.metadata_json)
        parent=db.get(AuditLog,metadata['source_transition']['audit_id'])
        if damage=='checkpoint_missing':db.delete(row)
        elif damage=='parent_missing':db.delete(parent)
        elif damage=='parent_scope':parent.workspace_id='foreign'
        elif damage=='parent_material':parent.metadata_json='{}'
        elif damage=='alias_scope':row.workspace_id='foreign'
        elif damage=='alias_material':metadata['result_digest']='0'*64;row.metadata_json=json.dumps(metadata)
        elif damage=='alias_target':metadata['source_transition']['audit_id']='absent';row.metadata_json=json.dumps(metadata)
        else:metadata['source_transition']['event_type']=None;metadata['source_transition']['action']=None;row.metadata_json=json.dumps(metadata)
        db.commit()
    before=fingerprint(factory);calls=list(provider['calls'])
    assert public(client)['recovery_status']=='unverified'
    with pytest.raises(ValueError):run()
    assert fingerprint(factory)==before and provider['calls']==calls


def test_missing_original_coverage_blocks_lifecycle_write_instead_of_certifying_new_checkpoint(catchup_world):
    from core.models import WorkflowExecution
    client,factory,_,_,callback,content,run=catchup_world
    run()
    with factory() as db:db.query(WorkflowExecution).delete();db.commit()
    before=fingerprint(factory)
    assert client.post(callback,json={'value':[report(catchup_world[2],content,'missed')]}).status_code==503
    assert fingerprint(factory)==before


def test_bridge_insert_failure_rolls_back_lifecycle_and_cursor_together(catchup_world):
    from sqlalchemy import event
    client,factory,provider,_,callback,content,run=catchup_world
    run();before=fingerprint(factory)
    def fail(mapper,connection,target):
        if target.event_type=='workflow_event_source_catchup_checkpoint':raise RuntimeError('synthetic bridge audit failure')
    event.listen(AuditLog,'before_insert',fail)
    try:response=client.post(callback,json={'value':[report(provider,content,'missed')]})
    finally:event.remove(AuditLog,'before_insert',fail)
    assert response.status_code==503 and 'synthetic bridge' not in response.text
    assert fingerprint(factory)==before


def test_recovery_after_lifecycle_transition_verifies_historical_parent_checkpoint(catchup_world):
    client,factory,provider,_,callback,content,run=catchup_world
    run();provider['reset']=True;run()
    assert client.post(callback,json={'value':[report(provider,content,'missed')]}).status_code==202
    current=document(factory);revision=catchup._state(current)['revision']
    body={'registration_id':current['operation_id'],'expected_revision':revision,'acknowledge_history_gap':True}
    response=client.post('/api/v1/workflows/event-sources/connection/recover',json=body)
    assert response.status_code==200,response.text
    provider['reset']=False;run()
    assert public(client)['history_gap_acknowledged'] is True
    assert client.post('/api/v1/workflows/event-sources/connection/recover',json=body).json()['status']=='already_applied'
