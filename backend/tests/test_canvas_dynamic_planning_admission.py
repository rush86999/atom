"""Public dynamic execution: governed transport and no-cost refusal twins.

Original bare-planner negative remains in its immutable evidence bundle.
Only generation/embedding and budget transports are controlled here.
"""
import json
from core.models import AgentJob, AgentExecution
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_coordination_planning_composed import prepare_planning_world
from tests.test_canvas_coordination_public_work import _public_client


def test_enabled_embedding_planning_has_original_durable_execution(real_env, monkeypatch, tmp_path):
    import core.dytopo_router as topology
    monkeypatch.setattr(topology, 'DYTOPO_ROUTING_ENABLED', True)
    (task, work, inputs, planning, snapshots, uncertain, outcomes, entries, audits) = prepare_planning_world(
        real_env, monkeypatch, audit=True)
    client = _public_client(real_env)
    params = {'task': task, 'coordination_strategy': 'dynamic', 'operation_id': 'public-governed-dynamic'}
    response = client.post('/api/agent-coordination/canvas/work-canvas/coordinate', params=params,
                           json=['a1', 'coord-own2'])
    (tmp_path/'public-dynamic.json').write_text(json.dumps({'http': response.status_code,
        'body': response.json(), 'transport_entries': entries, 'work': work, 'audit_count': len(audits)}, indent=2)+'\n')
    assert entries and all(x['plans'] == 1 and x['jobs'] == x['executions'] >= 1 for x in entries), entries
    assert response.status_code == 200, response.text
    report = response.json()['data']
    assert report['status'] == 'completed' and report['success'] is True, report
    assert len(report['planning_results']) == 3 and len(report['agent_results']) == 2
    assert work == ['coord-own2', 'a1'] and outcomes == work and len(audits) == 2
    assert len(planning) == 4 and not uncertain
    replay = client.post('/api/agent-coordination/canvas/work-canvas/coordinate', params=params,
                         json=['a1', 'coord-own2'])
    assert replay.status_code == 200 and replay.json()['data'] == report
    assert len(entries) == 4 and len(audits) == 2 and len(work) == 2
    with real_env.SessionLocal() as db:
        assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 5


def test_student_planning_refusal_precedes_memory_and_transport(real_env, monkeypatch, tmp_path):
    import core.dytopo_router as topology
    import core.generic_agent as generic
    monkeypatch.setattr(topology, 'DYTOPO_ROUTING_ENABLED', True)
    task, work, _, planning, _, _, outcomes, entries, audits = prepare_planning_world(
        real_env, monkeypatch, mature=False)
    memory_calls = []
    original = generic.WorldModelService.recall_experiences
    async def recall(self, *args, **kwargs):
        memory_calls.append(True)
        return await original(self, *args, **kwargs)
    monkeypatch.setattr(generic.WorldModelService, 'recall_experiences', recall)
    response = _public_client(real_env).post('/api/agent-coordination/canvas/work-canvas/coordinate',
        params={'task': task, 'coordination_strategy': 'dynamic', 'operation_id': 'public-student-dynamic'},
        json=['a1', 'coord-own2'])
    (tmp_path/'public-student.json').write_text(json.dumps({'http': response.status_code,
        'body': response.json(), 'transport_entries': entries, 'memory_count': len(memory_calls)}, indent=2)+'\n')
    assert not entries and not planning and not memory_calls
    assert not work and not outcomes and not audits
    assert response.status_code == 200, response.text
    report = response.json()['data']
    assert report['success'] is False and report['status'] == 'failed', report
    assert all(x['status'] == 'not_started' for x in report['agent_results'])


def test_cancellation_during_descriptor_preserves_peer_and_stops_descendants(real_env, monkeypatch):
    import copy
    import core.dytopo_router as topology
    from core.llm_service import LLMService
    monkeypatch.setattr(topology, 'DYTOPO_ROUTING_ENABLED', True)
    task, work, _, planning, _, _, outcomes, entries, _ = prepare_planning_world(real_env, monkeypatch)
    original=LLMService.generate_structured_response
    peers={}
    async def cancel_during_generation(self,*args,**kwargs):
        result=await original(self,*args,**kwargs)
        with real_env.SessionLocal() as db:
            job=db.query(AgentJob).one(); job.status='cancelled'
            execution=db.query(AgentExecution).one(); execution.status='cancelled'
            execution.metadata_json={**(execution.metadata_json or {}),'peer_cancel':'preserve'}
            db.commit(); peers['id']=execution.id; peers['metadata']=copy.deepcopy(execution.metadata_json)
        return result
    monkeypatch.setattr(LLMService,'generate_structured_response',cancel_during_generation)
    client=_public_client(real_env)
    params={'task':task,'coordination_strategy':'dynamic','operation_id':'public-cancel-descriptor'}
    response=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['a1','coord-own2'])
    assert len(entries)==1 and len(planning)==1, response.text
    assert not work and not outcomes
    with real_env.SessionLocal() as db:
        execution=db.get(AgentExecution,peers['id'])
        assert execution.status=='cancelled'
        assert execution.metadata_json==peers['metadata']
        assert db.query(AgentJob).count()==db.query(AgentExecution).count()==1
    replay=client.post('/api/agent-coordination/canvas/work-canvas/coordinate',params=params,json=['a1','coord-own2'])
    assert len(entries)==1 and not work, replay.text
