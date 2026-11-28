"""Real mounted lifecycle -> existing maintenance must recover missed work."""
import asyncio
from datetime import datetime, timezone
from core.models import WorkflowExecution
from core import workflow_event_worker as worker
from tests.test_workflow_event_source_http import http_world, setup_source, save_rule
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_lifecycle import report


def test_missed_delivery_reaches_original_workflow_through_existing_maintenance(http_world):
    client, factory, provider, principal, adapter = http_world
    _, callback, content = setup_source(client, provider)
    save_rule(client)
    provider['received_at'] = datetime.now(timezone.utc).isoformat()
    service = adapter.service
    original = service._make_graph_request.side_effect
    reads = []
    async def wire(method, url, token, data=None, **options):
        if '/messages/delta' in url:
            reads.append(url)
            return {'status': 'success', 'data': {'value': [
                {'id': 'message-one', 'createdDateTime': provider['received_at']}],
                '@odata.deltaLink': 'https://graph.microsoft.com/v1.0/users/mailbox-one/mailFolders/inbox-one/messages/delta?$deltatoken=synthetic'}}
        return await original(method, url, token, data, **options)
    service._make_graph_request.side_effect = wire
    principal['signed_in'] = False
    received = client.post(callback, json={'value': [report(provider, content, 'missed')]})
    assert received.status_code == 202, received.text
    asyncio.run(worker.maintain_source_leases_once(db_factory=factory, adapter_factory=lambda source: adapter))
    with factory() as db:
        assert db.query(WorkflowExecution).count() == 1, 'missed event still has no durable workflow reservation'
    assert reads, 'existing maintenance never reads provider catch-up'


import copy
import json
from urllib.parse import urlsplit, unquote
import pytest
from core import workflow_event_source_catchup as catchup
from core import workflow_event_source_renewal as renewal
from core import workflow_event_source_registration as registry
from core.connection_service import ConnectionService
from core.models import AuditLog, TenantSetting
def document(factory):
    with factory() as db:
        row=db.query(TenantSetting).filter(TenantSetting.setting_key==registry._key('connection','outlook')).one()
        return json.loads(row.setting_value)

BASE='https://graph.microsoft.com/v1.0/users/mailbox-one/mailFolders/inbox-one/messages/delta'
NEXT=BASE+'?$skiptoken=opaque-private-page'
DONE=BASE+'?$deltatoken=opaque-private-done'


@pytest.fixture
def catchup_world(http_world):
    client,factory,provider,principal,adapter=http_world
    _,callback,content=setup_source(client,provider);save_rule(client)
    provider['received_at']=datetime.now(timezone.utc).isoformat()
    provider['pages']=[{'value':[{'id':'message-one','createdDateTime':'2020-01-01T00:00:00Z'}],
                        '@odata.deltaLink':DONE}]
    provider['delta_reads']=[];provider['content_reads']=[];provider['unavailable_ids']=set()
    service=adapter.service;original=service._make_graph_request.side_effect
    async def wire(method,url,token,data=None,**options):
        if '/messages/delta' in url:
            provider['delta_reads'].append(url)
            if provider.get('before_delta_return'):provider['before_delta_return']()
            if provider.get('reset'):return {'status':'error','code':410}
            page=provider['pages'].pop(0) if provider['pages'] else {'value':[],'@odata.deltaLink':DONE}
            return {'status':'success','data':copy.deepcopy(page)}
        if '/users/mailbox-one/messages/' in url:
            identifier=unquote(urlsplit(url).path.rsplit('/',1)[-1]);provider['content_reads'].append(identifier)
            if identifier in provider['unavailable_ids']:return {'status':'error','code':503}
            return {'status':'success','data':{'id':identifier,'subject':provider.get('subject','invoice'),
                'body':{'contentType':'text','content':'Private source text'},
                'receivedDateTime':provider['received_at']}}
        return await original(method,url,token,data,**options)
    service._make_graph_request.side_effect=wire
    def run():
        current=document(factory)
        return asyncio.run(catchup.catchup_source_once('connection',current['operation_id'],adapter,db_factory=factory))
    return client,factory,provider,adapter,callback,content,run


def test_catchup_callback_and_empty_poll_share_original_observation_and_receipt(catchup_world):
    client,factory,provider,_,callback,content,run=catchup_world
    assert run()['status']=='caught_up'
    current=document(factory);state=catchup._state(current)
    assert state['cursor']==DONE and state['complete'] and state['pending'] is None
    assert len(state['last_coverage']['receipts'])==1
    # createdDateTime was years earlier; eligibility uses verified received time.
    with factory() as db:
        row=db.query(WorkflowExecution).one();context=json.loads(row.context)
        assert context['_atom_event_admission']['occurred_at']==provider['received_at']
        assert DONE not in db.query(TenantSetting).filter(TenantSetting.setting_key.like('workflow_event_source:%')).one().setting_value
        assert not any(DONE in (a.metadata_json or '') for a in db.query(AuditLog).all())
    provider['subject']='changed';provider['unavailable_ids'].add('message-one')
    assert client.post(callback,json={'value':[content]}).json()['duplicates']==1
    assert provider['content_reads']==['message-one']
    before=document(factory)
    assert run()=={'status':'caught_up','items':0,'reservations':0}
    assert document(factory)==before  # no empty terminal audit churn
    with factory() as db:assert db.query(WorkflowExecution).count()==1


def test_partial_page_restart_replays_first_receipt_without_refetch_or_cursor_advance(catchup_world):
    _,factory,provider,_,_,_,run=catchup_world
    provider['pages'][0]['value'].append({'id':'message-two','createdDateTime':'2020-01-01T00:00:00Z'})
    provider['unavailable_ids'].add('message-two')
    with pytest.raises(ValueError):run()
    pending=document(factory);state=catchup._state(pending)
    assert state['cursor'] is None and state['pending']['items']==['message-one','message-two']
    with factory() as db:assert db.query(WorkflowExecution).count()==1
    provider['unavailable_ids'].clear()
    assert run()['reservations']==2
    assert len(provider['delta_reads'])==1
    assert provider['content_reads']==['message-one','message-two','message-two']
    with factory() as db:assert db.query(WorkflowExecution).count()==2
    assert catchup._state(document(factory))['cursor']==DONE


def test_audit_failure_rolls_back_cursor_but_keeps_original_pending_page_and_receipt(catchup_world,monkeypatch):
    _,factory,provider,_,_,_,run=catchup_world
    original=renewal._audit
    def fail(db,value,event,action,**kwargs):
        if event=='workflow_event_source_catchup_checkpoint' and catchup._state(value)['pending'] is None:
            raise RuntimeError('private audit failure')
        return original(db,value,event,action,**kwargs)
    monkeypatch.setattr(renewal,'_audit',fail)
    with pytest.raises(ValueError):run()
    state=catchup._state(document(factory));assert state['cursor'] is None and state['pending']
    with factory() as db:assert db.query(WorkflowExecution).count()==1
    monkeypatch.setattr(renewal,'_audit',original)
    assert run()['status']=='caught_up'
    assert len(provider['delta_reads'])==1 and provider['content_reads']==['message-one']


@pytest.mark.parametrize('damage',['execution','audit','audit_scope','audit_material'])
def test_missing_original_reservation_proof_never_advances_or_recreates(catchup_world,monkeypatch,damage):
    client,factory,provider,_,callback,content,run=catchup_world
    original=catchup._save;changed=[]
    def damage_before_checkpoint(doc,state,grant,factory_arg,coverage=None):
        if coverage is not None and not changed:
            changed.append(True)
            with factory() as db:
                if damage=='execution':db.query(WorkflowExecution).delete()
                else:
                    audit=db.query(AuditLog).filter(AuditLog.event_type=='workflow_event_reserved').one()
                    if damage=='audit':db.delete(audit)
                    elif damage=='audit_scope':audit.workspace_id='peer-workspace'
                    else:audit.metadata_json='{}'
                db.commit()
        return original(doc,state,grant,factory_arg,coverage)
    monkeypatch.setattr(catchup,'_save',damage_before_checkpoint)
    with pytest.raises(ValueError):run()
    pending=catchup._state(document(factory));assert pending['cursor'] is None and pending['pending']
    with pytest.raises(ValueError):run()
    assert len(provider['delta_reads'])==1 and provider['content_reads']==['message-one']
    assert client.post(callback,json={'value':[content]}).status_code==503
    with factory() as db:assert db.query(WorkflowExecution).count()==(0 if damage=='execution' else 1)


def test_empty_next_page_continues_and_empty_terminal_page_completes(catchup_world):
    _,factory,provider,_,_,_,run=catchup_world
    provider['pages']=[{'value':[],'@odata.nextLink':NEXT},{'value':[],'@odata.deltaLink':DONE}]
    assert run()['status']=='catching_up'
    first=catchup._state(document(factory));assert first['cursor']==NEXT and not first['complete']
    assert run()['status']=='caught_up'
    assert provider['delta_reads'][1]==NEXT and not provider['content_reads']
    with factory() as db:assert db.query(WorkflowExecution).count()==0


def test_provider_reset_is_durable_without_silent_rebootstrap(catchup_world):
    _,factory,provider,_,_,_,run=catchup_world
    provider['reset']=True
    assert run()['status']=='reset_required'
    state=catchup._state(document(factory));assert state['reset_required']=='provider_reset' and state['cursor'] is None
    before=list(provider['delta_reads']);provider['reset']=False
    assert run()['status']=='reset_required' and provider['delta_reads']==before
    with factory() as db:assert db.query(WorkflowExecution).count()==0


@pytest.mark.parametrize('damage',['missing','old_revision','audit','ciphertext'])
def test_cursor_checkpoint_loss_or_rollback_never_restarts_history(catchup_world,monkeypatch,damage):
    _,factory,provider,_,_,_,run=catchup_world
    original=document(factory);saved=[];real=catchup._save
    def remember(*args,**kwargs):
        result=real(*args,**kwargs);saved.append(result[0]);return result
    monkeypatch.setattr(catchup,'_save',remember)
    run();current=document(factory)
    with factory() as db:
        row=db.query(TenantSetting).filter(TenantSetting.setting_key==registry._key('connection','outlook')).one()
        if damage=='missing':row.setting_value=registry._json(original)
        elif damage=='old_revision':row.setting_value=registry._json(saved[0])
        elif damage=='ciphertext':
            changed=dict(current,catchup=dict(current['catchup'],ciphertext='malformed'))
            row.setting_value=registry._json(changed)
        else:
            audit=db.get(AuditLog,catchup._checkpoint_id(current,catchup._state(current)['revision']));db.delete(audit)
        db.commit()
    before=list(provider['delta_reads'])
    with pytest.raises(ValueError):run()
    assert provider['delta_reads']==before


def test_old_source_without_reservation_contract_is_not_silently_upgraded(http_world):
    from tests.test_workflow_event_source_binding import _seed_legacy_claim
    client,factory,provider,_,adapter=http_world
    legacy=registry.prepare_source_registration(actor_id='owner',connection_id='connection',source='outlook',
        event_types=['message.created'],callback_base_url='https://example.invalid/api/v1/workflows/event-sources/connection/notifications',db_factory=factory)
    _seed_legacy_claim(factory,legacy,adapter)
    setup_source(client,provider)
    current=document(factory);before=list(provider['calls'])
    assert 'event_reservation_version' not in current
    assert asyncio.run(catchup.catchup_source_once('connection',current['operation_id'],adapter,db_factory=factory))=={'status':'unsupported'}
    assert document(factory)==current and provider['calls']==before


def test_fresh_os_process_resumes_pending_page_without_delta_or_first_content(catchup_world):
    import os,subprocess,sys
    from pathlib import Path
    from core import workflow_endpoints as workflows
    from tests.test_workflow_event_observation_restart import CHILD
    _,factory,provider,_,_,_,run=catchup_world
    provider['pages'][0]['value'].append({'id':'message-two','createdDateTime':'2020-01-01T00:00:00Z'})
    provider['unavailable_ids'].add('message-two')
    with pytest.raises(ValueError):run()
    with factory() as db:path=db.get_bind().url.database
    child=CHILD.split('parts=urlsplit')[0]
    child=child.replace("    else:raise AssertionError('message content unavailable after restart')", """    elif '/messages/message-two?' in url:
        value={'id':'message-two','subject':'invoice','body':{'contentType':'text','content':'Second private source'},'receivedDateTime':sys.argv[3]}
    else:raise AssertionError('restart cannot reread delta or original content')""")
    child+='''
from core.workflow_event_source_catchup import catchup_source_once, _state
result=asyncio.run(catchup_source_once(document['connection_id'],document['operation_id'],adapter,db_factory=factory))
assert result['status']=='caught_up' and result['reservations']==2,result
with factory() as db:
    assert db.query(WorkflowExecution).count()==2
    row=db.query(TenantSetting).filter(TenantSetting.setting_key.startswith('workflow_event_source:',autoescape=True)).one()
    assert _state(registry._read_document(row))['pending'] is None
assert not any('/messages/delta' in url or '/messages/message-one?' in url for _,url in requests)
assert sum('/messages/message-two?' in url for _,url in requests)==1
asyncio.run(async_engine.dispose());engine.dispose()
print('fresh-process catch-up verified; original receipt reused; pending page completed')
'''
    result=subprocess.run([sys.executable,'-c',child,path,workflows.WORKFLOWS_FILE,provider['received_at']],
        cwd=__import__('pathlib').Path(workflows.__file__).resolve().parents[1],
        env={**os.environ,'TESTING':'1','DATABASE_URL':'sqlite:///'+path,
             'PYTHONPATH':str(Path(workflows.__file__).resolve().parents[1])},capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stdout[-2500:]+'\n'+result.stderr[-2500:]
    assert 'fresh-process catch-up verified' in result.stdout
    with factory() as db:assert db.query(WorkflowExecution).count()==2


def test_competing_page_writers_preserve_one_cursor_and_original_execution(catchup_world):
    _,factory,_,adapter,_,_,_=catchup_world
    current=document(factory)
    async def race():
        return await asyncio.gather(*[catchup.catchup_source_once('connection',current['operation_id'],adapter,db_factory=factory)
            for _ in range(2)],return_exceptions=True)
    results=asyncio.run(race())
    assert any(isinstance(r,dict) and r['status']=='caught_up' for r in results),results
    assert all(isinstance(r,(dict,registry.SourceRegistrationError)) for r in results)
    with factory() as db:assert db.query(WorkflowExecution).count()==1
    assert catchup._state(document(factory))['cursor']==DONE


@pytest.mark.parametrize('damage',['execution','observation'])
def test_completed_page_proof_loss_refuses_further_cursor_reads(catchup_world,damage):
    _,factory,provider,_,_,_,run=catchup_world
    run();before=list(provider['delta_reads'])
    with factory() as db:
        if damage=='execution':db.query(WorkflowExecution).delete()
        else:db.query(TenantSetting).filter(TenantSetting.setting_key.startswith('workflow_event_observation:',autoescape=True)).delete(synchronize_session=False)
        db.commit()
    with pytest.raises(ValueError):run()
    assert provider['delta_reads']==before


def test_lost_cursor_commit_confirmation_reconciles_exact_checkpoint(catchup_world,monkeypatch):
    from sqlalchemy.orm import Session
    _,factory,provider,_,_,_,run=catchup_world
    commit=Session.commit;lost=[]
    def uncertain(db):
        audit=next((r for r in db.new if isinstance(r,AuditLog) and r.event_type=='workflow_event_source_catchup_checkpoint'),None)
        should_lose=False
        if audit is not None and not lost:
            row=db.query(TenantSetting.setting_value).filter(TenantSetting.setting_key==registry._key('connection','outlook')).one()
            should_lose=catchup._state(json.loads(row.setting_value))['pending'] is None
        commit(db)
        if should_lose:
            lost.append(True);raise RuntimeError('private lost confirmation')
    monkeypatch.setattr(Session,'commit',uncertain)
    assert run()['status']=='caught_up'
    assert lost and catchup._state(document(factory))['cursor']==DONE
    assert len(provider['delta_reads'])==1
    with factory() as db:assert db.query(WorkflowExecution).count()==1


def test_only_complete_verified_round_consumes_exact_missed_report(catchup_world):
    client,factory,provider,_,callback,content,run=catchup_world
    item=report(provider,content,'missed')
    assert client.post(callback,json={'value':[item]}).status_code==202
    challenge=document(factory)['lifecycle_requests']['missed']
    provider['pages']=[{'value':[],'@odata.nextLink':NEXT},{'value':[],'@odata.deltaLink':DONE}]
    assert run()['status']=='catching_up'
    assert document(factory)['lifecycle_requests']['missed']==challenge
    assert run()['status']=='caught_up'
    current=document(factory)
    assert 'missed' not in current['lifecycle_requests']
    assert current['lifecycle_history'].count(challenge['digest'])==1
    assert client.post(callback,json={'value':[item]}).json()['lifecycle_duplicates']==1


def test_reset_keeps_missed_report_pending(catchup_world):
    client,factory,provider,_,callback,content,run=catchup_world
    assert client.post(callback,json={'value':[report(provider,content,'missed')]}).status_code==202
    challenge=document(factory)['lifecycle_requests']['missed']
    provider['reset']=True
    assert run()['status']=='reset_required'
    assert document(factory)['lifecycle_requests']['missed']==challenge


def test_native_reservation_audit_failure_rolls_back_execution_and_allows_one_retry(catchup_world,caplog):
    from sqlalchemy import event
    from sqlalchemy.orm import Session
    client,factory,_,_,callback,content,_=catchup_world
    def fail(session,*args):
        if any(isinstance(row,AuditLog) and row.event_type=='workflow_event_reserved' for row in session.new):
            raise RuntimeError('private receipt SQL parameters')
    event.listen(Session,'before_flush',fail)
    try:
        response=client.post(callback,json={'value':[content]})
        assert response.status_code==503
        assert 'private receipt SQL parameters' not in response.text+caplog.text
        with factory() as db:
            assert db.query(WorkflowExecution).count()==0
            assert db.query(AuditLog).filter(AuditLog.event_type=='workflow_event_reserved').count()==0
    finally:event.remove(Session,'before_flush',fail)
    assert client.post(callback,json={'value':[content]}).json()['admitted']==1
    assert client.post(callback,json={'value':[content]}).json()['duplicates']==1
    with factory() as db:
        assert db.query(WorkflowExecution).count()==1
        audit=db.query(AuditLog).filter(AuditLog.event_type=='workflow_event_reserved').one()
        assert set(json.loads(audit.metadata_json))=={'execution_id','result_digest'}


def test_changed_authority_before_pending_page_is_stored_preserves_peer_and_zero_work(catchup_world):
    from core.models import User
    _,factory,provider,_,_,_,run=catchup_world
    before=document(factory)
    def peer():
        with factory() as db:
            db.get(User,'owner').is_active=False;db.commit()
    provider['before_delta_return']=peer
    with pytest.raises(ValueError):run()
    with factory() as db:
        assert db.get(User,'owner').is_active is False
        assert db.query(WorkflowExecution).count()==0
        row=db.query(TenantSetting).filter(TenantSetting.setting_key==registry._key('connection','outlook')).one()
        assert json.loads(row.setting_value)==before


def test_bounded_ticks_checkpoint_item_progress_without_replaying_first_rows(catchup_world,monkeypatch):
    _,factory,provider,_,_,_,run=catchup_world
    provider['pages'][0]['value']=[{'id':'message-'+str(i),'createdDateTime':'2020-01-01T00:00:00Z'} for i in range(3)]
    monkeypatch.setattr(catchup,'MAX_ITEMS_PER_TICK',1)
    for index in range(2):
        result=run();assert result['status']=='catching_up'
        state=catchup._state(document(factory))
        assert state['cursor'] is None and state['pending']['processed']==index+1
        with factory() as db:assert db.query(WorkflowExecution).count()==index+1
    assert run()['status']=='caught_up'
    assert provider['content_reads']==['message-0','message-1','message-2']
    assert len(provider['delta_reads'])==1
    with factory() as db:assert db.query(WorkflowExecution).count()==3


def test_cancellation_after_item_commit_resumes_from_that_checkpoint(catchup_world,monkeypatch):
    _,factory,provider,_,_,_,run=catchup_world
    provider['pages'][0]['value'].append({'id':'message-two','createdDateTime':'2020-01-01T00:00:00Z'})
    original=catchup._save;cancelled=[]
    def cancel_after_item(*args,**kwargs):
        result=original(*args,**kwargs)
        pending=result[1]['pending']
        if pending and pending['processed']==1 and not cancelled:
            cancelled.append(True);raise asyncio.CancelledError()
        return result
    monkeypatch.setattr(catchup,'_save',cancel_after_item)
    with pytest.raises(asyncio.CancelledError):run()
    assert catchup._state(document(factory))['pending']['processed']==1
    assert run()['status']=='caught_up'
    assert provider['content_reads']==['message-one','message-two']
    with factory() as db:assert db.query(WorkflowExecution).count()==2


@pytest.mark.parametrize('pending',[False,True])
def test_stored_cursor_scope_is_independently_validated_even_with_matching_storage_digest(catchup_world,pending):
    _,factory,provider,_,_,_,run=catchup_world
    if pending:
        provider['unavailable_ids'].add('message-one')
        with pytest.raises(ValueError):run()
    else:run()
    current=document(factory);state=catchup._state(current)
    bad='https://untrusted.invalid/opaque-private-cursor'
    if pending:
        state['pending']['cursor']=bad
        basis={k:v for k,v in state['pending'].items() if k not in ('processed','coverage')}
        state['pending']['coverage']['page_digest']=registry._digest(basis)
    else:state['cursor']=bad
    forged=dict(current,catchup={'schema':catchup._SCHEMA,'ciphertext':ConnectionService()._encrypt(state)})
    with factory() as db:
        row=db.query(TenantSetting).filter(TenantSetting.setting_key==registry._key('connection','outlook')).one()
        row.setting_value=registry._json(forged)
        audit=db.get(AuditLog,catchup._checkpoint_id(current,state['revision']))
        metadata=json.loads(audit.metadata_json);metadata['result_digest']=registry._digest(forged)
        audit.metadata_json=registry._json(metadata);db.commit()
    before=list(provider['delta_reads'])
    with pytest.raises(ValueError) as error:run()
    assert bad not in str(error.value) and provider['delta_reads']==before
