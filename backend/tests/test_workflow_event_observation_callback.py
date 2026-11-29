"""Callback replay must reconcile the original verified event content."""
import pytest
from core.models import WorkflowExecution
from tests.test_workflow_event_source_http import http_world, setup_source, save_rule
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db

@pytest.mark.parametrize('later', ['unchanged', 'changed', 'unavailable'])
def test_original_event_replay_uses_durable_first_observation(http_world, later):
    client, factory, provider, _, _ = http_world
    _, callback, item = setup_source(client, provider)
    save_rule(client)
    first = client.post(callback, json={'value':[item]})
    assert first.status_code == 200 and first.json()['admitted'] == 1
    if later == 'changed': provider['subject'] = 'changed after original event'
    elif later == 'unavailable': provider['content_unavailable'] = True
    retry = client.post(callback, json={'value':[item]})
    assert retry.status_code == 200 and retry.json()['duplicates'] == 1, retry.text
    with factory() as db:
        assert db.query(WorkflowExecution).count() == 1


from core.models import TenantSetting, AuditLog
from core import workflow_event_observation as observations
import json


def content_reads(provider):
    return sum('/messages/' in call[1] for call in provider['calls'])


def test_cached_replay_never_fetches_replacement_content(http_world):
    client,factory,provider,_,_=http_world
    _,callback,item=setup_source(client,provider);save_rule(client)
    assert client.post(callback,json={'value':[item]}).status_code==200
    reads=content_reads(provider);provider['content_unavailable']=True
    replay=client.post(callback,json={'value':[item]})
    assert replay.status_code==200 and replay.json()['duplicates']==1,replay.text
    assert content_reads(provider)==reads==1
    with factory() as db:
        state=db.query(WorkflowExecution).one()
        assert json.loads(state.input_data)['event']['payload']['subject']=='invoice'
        row=db.query(TenantSetting).filter(TenantSetting.setting_key.startswith(observations._PREFIX,autoescape=True)).one()
        assert 'invoice' not in row.setting_value


@pytest.mark.parametrize('target',['cache','audit'])
def test_corrupt_cached_proof_never_fetches_or_replaces_original(http_world,target):
    client,factory,provider,_,_=http_world
    _,callback,item=setup_source(client,provider);save_rule(client)
    assert client.post(callback,json={'value':[item]}).status_code==200
    reads=content_reads(provider)
    with factory() as db:
        row=db.query(TenantSetting).filter(TenantSetting.setting_key.startswith(observations._PREFIX,autoescape=True)).one()
        if target=='cache':db.delete(row)
        else:db.get(AuditLog,observations._audit_id(row.setting_key)).metadata_json='{}'
        db.commit()
    result=client.post(callback,json={'value':[item]})
    assert result.status_code==503 and content_reads(provider)==reads,result.text
    with factory() as db:assert db.query(WorkflowExecution).count()==1


@pytest.mark.parametrize('target',['cache','audit'])
def test_observation_claim_repeats_inside_actual_reservation(http_world,monkeypatch,target):
    from core.execution_state_manager import ExecutionStateManager
    client,factory,provider,_,_=http_world
    _,callback,item=setup_source(client,provider);save_rule(client)
    original=ExecutionStateManager.reserve_event_execution;changed=[]
    async def moved(self,*args,**kwargs):
        if not changed:
            changed.append(True)
            with factory() as db:
                row=db.query(TenantSetting).filter(TenantSetting.setting_key.startswith(observations._PREFIX,autoescape=True)).one()
                if target=='audit':db.get(AuditLog,observations._audit_id(row.setting_key)).metadata_json='{}'
                else:
                    value=json.loads(row.setting_value);value['ciphertext']='changed peer material'
                    row.setting_value=json.dumps(value)
                db.commit()
        return await original(self,*args,**kwargs)
    monkeypatch.setattr(ExecutionStateManager,'reserve_event_execution',moved)
    result=client.post(callback,json={'value':[item]})
    assert changed and result.status_code==503,result.text
    with factory() as db:assert db.query(WorkflowExecution).count()==0


def test_other_message_identity_cannot_reuse_cached_body(http_world):
    client,factory,provider,_,_=http_world
    _,callback,item=setup_source(client,provider);save_rule(client)
    assert client.post(callback,json={'value':[item]}).status_code==200
    item['resourceData']['id']='another-message'
    result=client.post(callback,json={'value':[item]})
    assert result.status_code==503,result.text
    with factory() as db:assert db.query(WorkflowExecution).count()==1


def test_legacy_source_receipt_and_payload_contract_not_reinterpreted(http_world):
    from core import workflow_event_source_registration as registry
    from tests.test_workflow_event_source_binding import _seed_legacy_claim
    client,factory,provider,_,adapter=http_world
    legacy=registry.prepare_source_registration(actor_id='owner',connection_id='connection',source='outlook',
        event_types=['message.created'],callback_base_url='https://example.invalid/api/v1/workflows/event-sources/connection/notifications',db_factory=factory)
    _seed_legacy_claim(factory,legacy,adapter)
    _,callback,item=setup_source(client,provider);save_rule(client)
    assert client.post(callback,json={'value':[item]}).status_code==200
    provider['subject']='changed legacy material'
    assert client.post(callback,json={'value':[item]}).status_code==409
    with factory() as db:
        assert db.query(TenantSetting).count()==1 and db.query(WorkflowExecution).count()==1
        source=json.loads(db.query(TenantSetting).one().setting_value)
        assert 'event_observation_version' not in source and 'source_options' not in source
