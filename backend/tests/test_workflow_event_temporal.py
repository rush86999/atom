"""A source event before server activation cannot start new work."""
from datetime import datetime
from core.models import WorkflowExecution
from core import workflow_endpoints as workflows
from tests.test_workflow_event_source_http import http_world,setup_source,save_rule
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db

def test_known_pre_activation_delivery_cannot_create_new_work(http_world):
    client,factory,provider,_,_=http_world
    _,callback,item=setup_source(client,provider);save_rule(client)
    rule=workflows.load_workflows_strict()[0]
    cutoff=next(iter(rule['event_activation'].values()))['active_since']
    assert datetime.fromisoformat(cutoff)>datetime.fromisoformat('2026-11-23T12:00:00+00:00')
    response=client.post(callback,json={'value':[item]})
    assert response.status_code==200 and response.json()['admitted']==0,response.text
    with factory() as db:assert db.query(WorkflowExecution).count()==0


import pytest


@pytest.fixture(autouse=True)
def explicit_old_provider_time(http_world):
    # Keep the original public negative's Nov23 source datum explicit while
    # ordinary positive HTTP fixtures represent a fresh provider delivery.
    http_world[2]['received_at']='2026-11-23T12:00:00Z'


import json
from datetime import timedelta


def current_rule():return workflows.load_workflows_strict()[0]


def current_cutoff():return next(iter(current_rule()['event_activation'].values()))['active_since']


def test_exact_cutoff_is_durable_and_duplicate_remains_one(http_world):
    client,factory,provider,_,_=http_world
    _,callback,item=setup_source(client,provider);save_rule(client)
    provider['received_at']=current_cutoff()
    first=client.post(callback,json={'value':[item]})
    assert first.status_code==200 and first.json()['admitted']==1,first.text
    with factory() as db:
        row=db.query(WorkflowExecution).one()
        context=json.loads(row.context) if isinstance(row.context,str) else row.context
        inputs=json.loads(row.input_data) if isinstance(row.input_data,str) else row.input_data
        assert context['_atom_event_admission']['occurred_at']==inputs['event']['occurred_at']==provider['received_at']
    second=client.post(callback,json={'value':[item]})
    assert second.status_code==200 and second.json()['duplicates']==1,second.text
    with factory() as db:assert db.query(WorkflowExecution).count()==1


def test_missing_activation_proof_does_not_infer_history(http_world):
    client,factory,provider,_,_=http_world
    _,callback,item=setup_source(client,provider);save_rule(client)
    provider['received_at']=current_cutoff()
    catalog=workflows.load_workflows_strict();catalog[0].pop('event_activation');workflows.save_workflows(catalog)
    result=client.post(callback,json={'value':[item]})
    assert result.status_code==200 and result.json()['admitted']==0,result.text
    with factory() as db:assert db.query(WorkflowExecution).count()==0


def test_late_rule_does_not_turn_a_duplicate_into_historical_work(http_world):
    client,factory,provider,_,_=http_world
    _,callback,item=setup_source(client,provider);save_rule(client)
    provider['received_at']=current_cutoff()
    assert client.post(callback,json={'value':[item]}).json()['admitted']==1
    new=dict(current_rule(),id='late-rule',workflow_id='late-rule',name='Later source rule')
    created=client.post('/api/v1/workflows/workflows',json=new)
    assert created.status_code==200,created.text
    late=next(row for row in workflows.load_workflows_strict() if row['id']=='late-rule')
    assert datetime.fromisoformat(next(iter(late['event_activation'].values()))['active_since'])>datetime.fromisoformat(provider['received_at'])
    replay=client.post(callback,json={'value':[item]})
    assert replay.status_code==200 and replay.json()['admitted']==0 and replay.json()['duplicates']==1,replay.text
    with factory() as db:assert db.query(WorkflowExecution).count()==1


def test_known_receipt_survives_public_disable_and_reenable(http_world):
    client,factory,provider,_,_=http_world
    _,callback,item=setup_source(client,provider);save_rule(client)
    provider['received_at']=current_cutoff()
    assert client.post(callback,json={'value':[item]}).json()['admitted']==1
    for enabled in (False,True):
        response=client.put('/api/v1/workflows/workflows/mail-rule',json=dict(current_rule(),enabled=enabled))
        assert response.status_code==200,response.text
        replay=client.post(callback,json={'value':[item]})
        assert replay.status_code==200 and replay.json()['duplicates']==1 and replay.json()['admitted']==0,replay.text
    with factory() as db:assert db.query(WorkflowExecution).count()==1


def test_policy_changed_before_actual_reservation_refuses_without_row(http_world,monkeypatch):
    from core.execution_state_manager import ExecutionStateManager
    client,factory,provider,_,_=http_world
    _,callback,item=setup_source(client,provider);save_rule(client)
    provider['received_at']=current_cutoff()
    reserve=ExecutionStateManager.reserve_event_execution;changed=[]
    async def rearmed(self,*args,**kwargs):
        if not changed:
            changed.append(True)
            catalog=workflows.load_workflows_strict()
            entry=next(iter(catalog[0]['event_activation'].values()))
            entry['active_since']=(datetime.fromisoformat(provider['received_at'])+timedelta(days=1)).isoformat()
            workflows.save_workflows(catalog)
        return await reserve(self,*args,**kwargs)
    monkeypatch.setattr(ExecutionStateManager,'reserve_event_execution',rearmed)
    result=client.post(callback,json={'value':[item]})
    assert changed and result.status_code==409,result.text
    with factory() as db:assert db.query(WorkflowExecution).count()==0
    assert datetime.fromisoformat(current_cutoff())>datetime.fromisoformat(provider['received_at'])


@pytest.mark.parametrize('change',['drop_context','null_context','wrong_context','drop_input','wrong_input'])
def test_corrupt_durable_time_never_acknowledges_or_replaces(http_world,change):
    client,factory,provider,_,_=http_world
    _,callback,item=setup_source(client,provider);save_rule(client)
    provider['received_at']=current_cutoff()
    assert client.post(callback,json={'value':[item]}).json()['admitted']==1
    with factory() as db:
        row=db.query(WorkflowExecution).one()
        context=json.loads(row.context) if isinstance(row.context,str) else row.context
        inputs=json.loads(row.input_data) if isinstance(row.input_data,str) else row.input_data
        if change=='drop_context':context['_atom_event_admission'].pop('occurred_at')
        elif change=='null_context':context['_atom_event_admission']['occurred_at']=None
        elif change=='wrong_context':context['_atom_event_admission']['occurred_at']='2026-12-01T00:00:00+00:00'
        elif change=='drop_input':inputs['event'].pop('occurred_at')
        else:inputs['event']['occurred_at']='2026-12-01T00:00:00+00:00'
        row.context=json.dumps(context);row.input_data=json.dumps(inputs);db.commit()
    replay=client.post(callback,json={'value':[item]})
    assert replay.status_code==503,replay.text
    with factory() as db:assert db.query(WorkflowExecution).count()==1


def test_legacy_native_plan_cannot_bypass_cutoff_for_new_work(http_world):
    from core import workflow_event_source_registration as registry
    from tests.test_workflow_event_source_binding import _seed_legacy_claim
    client,factory,provider,_,adapter=http_world
    legacy=registry.prepare_source_registration(actor_id='owner',connection_id='connection',source='outlook',
        event_types=['message.created'],callback_base_url='https://example.invalid/api/v1/workflows/event-sources/connection/notifications',db_factory=factory)
    _seed_legacy_claim(factory,legacy,adapter)
    _,callback,item=setup_source(client,provider);save_rule(client)
    result=client.post(callback,json={'value':[item]})
    assert result.status_code==200 and result.json()['admitted']==0,result.text
    with factory() as db:assert db.query(WorkflowExecution).count()==0
