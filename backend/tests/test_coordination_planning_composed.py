"""Five original canonical children, controlled generation/embedding transports.

No live provider or semantic quality claim; common authority/maturity/task policy
and canonical plan/job/execution/result consumers are real. Budget is controlled.
"""
import asyncio
import json
from core.generic_agent import GenericAgent
from core.governance_tier import admitted_coordination_declaration
from core.models import AgentRegistry, AgentJob, AgentExecution, TaskOperationRecord
from core.canvas_coordination_execution import admit_coordination_plan, execute_original_sequential
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_canvas_coordination_canonical_work import _prepare

ORIGINAL_STEP = GenericAgent._react_step


def prepare_planning_world(real_env, monkeypatch, *, mature=True, audit=False):
    from core.llm_service import LLMService
    from core.agent_governance_service import AgentGovernanceService
    task, work_calls, inputs, _ = _prepare(real_env, monkeypatch, admit=False)
    work_step = GenericAgent._react_step
    async def phase_or_work(self, *args, **kwargs):
        if admitted_coordination_declaration(agent_id=self.id) is not None:
            return await ORIGINAL_STEP(self, *args, **kwargs)
        return await work_step(self, *args, **kwargs)
    monkeypatch.setattr(GenericAgent, '_react_step', phase_or_work)
    with real_env.SessionLocal() as db:
        for agent in db.query(AgentRegistry).filter(AgentRegistry.id.in_(['a1', 'coord-own2'])):
            agent.status = 'intern' if mature else 'student'
            if audit:
                agent.configuration = {**(agent.configuration or {}), 'audit_mode': True}
        db.commit()
    async def controlled_budget(*args, **kwargs):
        return {'allowed': True}
    monkeypatch.setattr(AgentGovernanceService, '_check_budget_async', controlled_budget)
    from core.episode_service import EpisodeService
    outcome_calls = []
    original_outcome = AgentGovernanceService.record_outcome
    async def record_outcome(self, agent_id, *args, **kwargs):
        outcome_calls.append(agent_id)
        return await original_outcome(self, agent_id, *args, **kwargs)
    monkeypatch.setattr(AgentGovernanceService, 'record_outcome', record_outcome)
    transport_entries = []
    audit_calls = []
    if audit:
        # Optional auditor is not installed in this release profile. Supply
        # its existing consumer interface as an explicit controlled double.
        import sys
        from types import ModuleType, SimpleNamespace
        async def audit_trace(*args, **kwargs):
            audit_calls.append(True)
            return {'score': 1.0}
        audit_module = ModuleType('core.agent_auditor')
        audit_module.auditor = SimpleNamespace(audit_trace=audit_trace)
        monkeypatch.setitem(sys.modules, 'core.agent_auditor', audit_module)
    def transport_entry(kind):
        with real_env.SessionLocal() as db:
            transport_entries.append({'kind': kind, 'plans': db.query(TaskOperationRecord).filter_by(
                operation_type='canvas:coordination').count(), 'jobs': db.query(AgentJob).count(),
                'executions': db.query(AgentExecution).count()})
    planning_calls = []
    planning_snapshots = []
    uncertainty_categories = []
    original_uncertain = GenericAgent._record_uncertain_operation
    def capture_uncertain(self, context, tool, operation, evidence):
        uncertainty_categories.append(evidence)
        return original_uncertain(self, context, tool, operation, evidence)
    monkeypatch.setattr(GenericAgent, '_record_uncertain_operation', capture_uncertain)
    async def structured(self, prompt, response_model, **kwargs):
        transport_entry("descriptor")
        with real_env.SessionLocal() as db:
            planning_snapshots.append({'plans': db.query(TaskOperationRecord).filter_by(
                operation_type='canvas:coordination').count(), 'jobs': db.query(AgentJob).count(),
                'executions': db.query(AgentExecution).count()})
            assert db.query(TaskOperationRecord).filter_by(operation_type='canvas:coordination').count() == 1
            assert db.query(AgentJob).count() == db.query(AgentExecution).count() >= 1
        planning_calls.append(('descriptor', kwargs['agent_id']))
        return response_model(query_need='needs source evidence', key_offer='offers source evidence')
    async def embeddings(self, texts, **kwargs):
        transport_entry("embedding")
        with real_env.SessionLocal() as db:
            assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 3
        planning_calls.append(('embedding', kwargs['agent_id']))
        return [[1.0, 0.0] for text in texts]
    monkeypatch.setattr(LLMService, 'generate_structured_response', structured)
    monkeypatch.setattr(LLMService, 'generate_embeddings_batch', embeddings)
    return (task, work_calls, inputs, planning_calls, planning_snapshots,
            uncertainty_categories, outcome_calls, transport_entries, audit_calls)


def test_original_planning_children_join_real_work_and_replay(real_env, monkeypatch, tmp_path):
    from core.episode_service import EpisodeService
    (task, work_calls, inputs, planning_calls, planning_snapshots,
     uncertainty_categories, outcome_calls, transport_entries, audit_calls) = prepare_planning_world(real_env, monkeypatch)
    with real_env.db_session() as db:
        admitted = admit_coordination_plan(db, user_id='member-1', canvas_id='work-canvas',
            task=task, requested_targets=['a1', 'coord-own2'], agent_ids=['a1', 'coord-own2'],
            strategy='dynamic', execution_mode='governed_dynamic', operation_id='governed-five-child')
        assert admitted['status'] == 'verified', admitted
    result = asyncio.run(execute_original_sequential(user_id='member-1',
        operation_id=admitted['operation_id'], db_factory=real_env.db_session))
    (tmp_path / 'composed-capture.json').write_text(json.dumps({'result': result,
        'planning_calls': planning_calls, 'work_calls': work_calls,
        'planning_snapshots': planning_snapshots,
        'uncertainty_categories': uncertainty_categories, 'business_outcome_calls': outcome_calls,
        'episode_execution_ids': [x.kwargs['execution_id'] for x in EpisodeService.create_episode_from_execution.call_args_list]}, indent=2)+'\n')
    assert result['status'] == 'verified', result
    report = result['data']
    assert report['status'] == 'completed', result
    assert len(report['planning_results']) == 3 and len(report['agent_results']) == 2
    assert report['parallel_execution'] is False
    assert work_calls == ['coord-own2', 'a1']
    assert outcome_calls == work_calls, outcome_calls
    assert {x.kwargs['execution_id'] for x in EpisodeService.create_episode_from_execution.call_args_list} == {
        x['execution_id'] for x in report['agent_results']}
    assert EpisodeService.create_episode_from_execution.call_count == 2
    assert planning_calls == [('descriptor', 'a1'), ('descriptor', 'coord-own2'),
                               ('embedding', 'a1'), ('embedding', 'a1')]
    assert inputs['coord-own2']['prior_specialist_outputs'] == []
    assert inputs['a1']['prior_specialist_outputs'] == [{
        'agent_id': 'coord-own2', 'output': 'Actual controlled output: coord-own2'}]
    assert 'query_need' not in report['final_output'] and 'adjacency' not in report['final_output']
    with real_env.SessionLocal() as db:
        assert db.query(AgentJob).count() == db.query(AgentExecution).count() == 5
    again = asyncio.run(execute_original_sequential(user_id='member-1',
        operation_id=admitted['operation_id'], db_factory=real_env.db_session))
    assert again['data'] == report
    assert work_calls == ['coord-own2', 'a1'] and len(planning_calls) == 4
