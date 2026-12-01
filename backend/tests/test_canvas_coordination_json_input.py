"""Public JSON input keeps private task content out of the request target."""
import pytest
from core.models import AgentJob, TaskOperationRecord
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_canvas_coordination_canonical_work import _prepare
from tests.test_canvas_coordination_public_work import _public_client


def test_json_task_runs_original_work_and_replays_without_url_content(real_env, monkeypatch):
    task,calls,inputs,_=_prepare(real_env,monkeypatch,admit=False)
    client=_public_client(real_env)
    body={'task':task,'required_agents':['a1','coord-own2'],
          'coordination_strategy':'sequential','operation_id':'json-task-original','expected_actor_id':'member-1'}
    response=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',json=body)
    assert response.status_code==200,response.text
    assert not response.request.url.query
    report=response.json()['data']
    assert report['status']=='completed' and report['success'] is True
    assert calls==['a1','coord-own2']
    assert all(value['task']==task for value in inputs.values())
    replay=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',json=body)
    assert replay.status_code==200 and replay.json()['data']==report
    assert calls==['a1','coord-own2']


def test_conflicting_json_and_query_task_refuses_without_work(real_env, monkeypatch):
    task,calls,_,_=_prepare(real_env,monkeypatch,admit=False)
    response=_public_client(real_env).post('/api/agent-coordination/canvas/work-canvas/coordinate',
        params={'task':'different task'},json={'task':task,'required_agents':['a1','coord-own2'],
        'operation_id':'json-conflict'})
    assert response.status_code==422,response.text
    assert calls==[]
    with real_env.SessionLocal() as db:
        assert db.query(AgentJob).count()==0
        assert db.query(TaskOperationRecord).filter_by(operation_type='canvas:coordination').count()==0


def test_empty_legacy_strategy_is_not_defaulted_to_work(real_env, monkeypatch):
    task,calls,_,_=_prepare(real_env,monkeypatch,admit=False)
    response=_public_client(real_env).post('/api/agent-coordination/canvas/work-canvas/coordinate',
        params={'task':task,'coordination_strategy':''},json=['a1','coord-own2'])
    assert response.status_code==422,response.text
    assert calls==[]


@pytest.mark.parametrize('field,value',[('actor_id','foreign'),('tenant_id','foreign'),('task',123)])
def test_json_input_cannot_add_authority_or_coerce_task(real_env, monkeypatch, field, value):
    task,calls,_,_=_prepare(real_env,monkeypatch,admit=False)
    body={'task':task,'required_agents':['a1','coord-own2'],'operation_id':'json-invalid'}
    body[field]=value
    response=_public_client(real_env).post('/api/agent-coordination/canvas/work-canvas/coordinate',json=body)
    assert response.status_code==422,response.text
    assert calls==[]


def test_json_expected_actor_change_refuses_before_admission(real_env, monkeypatch):
    task,calls,_,_=_prepare(real_env,monkeypatch,admit=False)
    response=_public_client(real_env).post('/api/agent-coordination/canvas/work-canvas/coordinate',
        json={'task':task,'required_agents':['a1','coord-own2'],'operation_id':'json-stale-actor',
              'expected_actor_id':'different-actor'})
    assert response.status_code==403,response.text
    assert calls==[]
    with real_env.SessionLocal() as db:
        assert db.query(AgentJob).count()==0


def test_fresh_typed_refusal_carries_exact_operation_and_no_effect(real_env, monkeypatch, tmp_path):
    task,calls,_,_=_prepare(real_env,monkeypatch,admit=False)
    operation='agent:canvas-coordinate:json-known-refusal'
    response=_public_client(real_env).post('/api/agent-coordination/canvas/work-canvas/coordinate',
        params={'task':task,'coordination_strategy':'unsupported','operation_id':operation},json=['a1'])
    assert response.status_code==422,response.text
    detail=response.json()['detail']
    assert detail['operation_id']==operation
    assert detail['verification']['effect']=='none'
    assert detail['verification']['status']=='not_attempted'
    assert detail['verification'].get('replay')!='do_not_repeat'
    import json
    (tmp_path/'fresh_refusal_wire.json').write_text(json.dumps({'http_status':response.status_code,'detail':detail},indent=2)+'\n')
    assert calls==[]
    with real_env.SessionLocal() as db:
        assert db.query(AgentJob).count()==0
        assert db.query(TaskOperationRecord).filter_by(operation_type='canvas:coordination').count()==0
