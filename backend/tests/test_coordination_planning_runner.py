"""Private phase consumer checks, controlled transports; no live model or app DB."""
import asyncio
import json
from types import SimpleNamespace
import pytest
from sqlalchemy import create_engine
from core.coordination_planning import execute_planning_phase
from core.governance_tier import admitted_action_boundary


def world(monkeypatch):
    from core.agent_governance_service import AgentGovernanceService
    async def allowed(*a, **k): return {'allowed': True}
    monkeypatch.setattr(AgentGovernanceService, 'can_perform_action_async', allowed)
    monkeypatch.setattr(AgentGovernanceService, 'can_perform_action', lambda *a, **k: {'allowed': True})
    calls, denials, uncertain = [], [], []
    async def structured(**kwargs):
        calls.append(('descriptor', kwargs))
        return {'query_need': 'need evidence', 'key_offer': 'offer analysis'}
    async def embeddings(texts, **kwargs):
        calls.append(('embedding', kwargs))
        return [[1.0, 0.0] for _ in texts]
    agent = SimpleNamespace(id='a', name='Evidence specialist', system_prompt='Use approved sources',
        allowed_tools=['read_source'], workspace_id='w', tenant_id=None,
        _coordination_bind=create_engine('sqlite://'),
        llm=SimpleNamespace(generate_structured_response=structured,
                            generate_embeddings_batch=embeddings),
        _record_terminal_authority_denial=lambda *a: denials.append(a),
        _record_uncertain_operation=lambda *a: uncertain.append(a),
        _remember_model_provenance=lambda: None)
    return agent, calls, denials, uncertain


def test_unbound_or_forged_context_keeps_ordinary_reasoning(monkeypatch):
    agent, calls, denials, _ = world(monkeypatch)
    assert asyncio.run(execute_planning_phase(agent, 'task', {}, '',
        {'_trusted_coordination_phase': 'descriptor'})) is None
    assert not calls and not denials


def test_descriptor_preserves_full_input_and_named_transport_attribution(monkeypatch):
    agent, calls, denials, uncertain = world(monkeypatch)
    with admitted_action_boundary(agent_id='a', workspace_id='w', tenant_id=None,
            verify=lambda db: 'intern', coordination_phase='descriptor'):
        result = asyncio.run(execute_planning_phase(agent, 'original task',
            {'source': 'retained context'}, 'full prior history', {'actor_id': 'owner'}))
    assert json.loads(result.final_answer)['key_offer'] == 'offer analysis'
    kwargs = calls[0][1]
    assert kwargs['agent_id'] == 'a' and kwargs['tenant_id'] is None and kwargs['user_id'] == 'owner'
    prompt = json.loads(kwargs['prompt'])
    assert prompt['task_input'] == 'original task' and prompt['history'] == 'full prior history'
    assert prompt['memory'] == {'source': 'retained context'}
    assert prompt['specialist'] == {'id': 'a', 'name': 'Evidence specialist',
        'instructions': 'Use approved sources', 'allowed_tools': ['read_source']}
    assert not denials and not uncertain


def test_revocation_during_budget_await_prevents_transport(monkeypatch):
    from core.agent_governance_service import AgentGovernanceService
    agent, calls, denials, _ = world(monkeypatch)
    authority = ['intern']
    async def revoke(*a, **k):
        authority[0] = None
        return {'allowed': True}
    monkeypatch.setattr(AgentGovernanceService, 'can_perform_action_async', revoke)
    with admitted_action_boundary(agent_id='a', workspace_id='w', tenant_id=None,
            verify=lambda db: authority[0], coordination_phase='descriptor'):
        asyncio.run(execute_planning_phase(agent, 'task', {}, '', {}))
    assert not calls and denials


def test_unknown_generation_does_not_retry_or_fall_back(monkeypatch):
    agent, calls, denials, uncertain = world(monkeypatch)
    async def lost(**kwargs):
        calls.append(('lost', kwargs))
        raise RuntimeError('private transport detail')
    agent.llm.generate_structured_response = lost
    with admitted_action_boundary(agent_id='a', workspace_id='w', tenant_id=None,
            verify=lambda db: 'intern', coordination_phase='descriptor'):
        result = asyncio.run(execute_planning_phase(agent, 'task', {}, '', {}))
    assert len(calls) == 1 and uncertain and not denials
    assert 'private transport' not in result.final_answer


def test_topology_uses_two_named_batches_and_supplier_first_graph(monkeypatch):
    agent, calls, denials, uncertain = world(monkeypatch)
    task = json.dumps({'coordination_roster': ['a', 'b'], 'prior_specialist_outputs': [
        {'agent_id': n, 'output': json.dumps({'query_need': 'needs', 'key_offer': 'offers'})}
        for n in ['a', 'b']]})
    with admitted_action_boundary(agent_id='a', workspace_id='w', tenant_id=None,
            verify=lambda db: 'intern', coordination_phase='topology'):
        result = asyncio.run(execute_planning_phase(agent, task, {}, '', {}))
    value = json.loads(result.final_answer)
    assert value['adjacency'] == {'a': ['b'], 'b': []}
    assert value['work_order'] == ['b', 'a']
    assert len(calls) == 2 and all(c[1]['agent_id'] == 'a' for c in calls)
    assert not denials and not uncertain


@pytest.mark.parametrize('vectors', [[], [[float('nan')], [1.0]], [[0.0], [0.0]], [[1.0], [True]]])
def test_invalid_embedding_batch_never_certifies_or_attempts_second_batch(monkeypatch, vectors):
    agent, calls, denials, uncertain = world(monkeypatch)
    async def malformed(texts, **kwargs):
        calls.append(('embedding', kwargs))
        return vectors
    agent.llm.generate_embeddings_batch = malformed
    task = json.dumps({'coordination_roster': ['a', 'b'], 'prior_specialist_outputs': [
        {'agent_id': n, 'output': json.dumps({'query_need': 'needs', 'key_offer': 'offers'})}
        for n in ['a', 'b']]})
    with admitted_action_boundary(agent_id='a', workspace_id='w', tenant_id=None,
            verify=lambda db: 'intern', coordination_phase='topology'):
        result = asyncio.run(execute_planning_phase(agent, task, {}, '', {}))
    assert len(calls) == 1 and uncertain
    assert 'adjacency' not in result.final_answer


def test_review_requirement_is_not_permission_for_planning(monkeypatch):
    from core.agent_governance_service import AgentGovernanceService
    agent, calls, denials, _ = world(monkeypatch)
    async def review(*a, **k): return {'allowed': True, 'requires_human_approval': True}
    monkeypatch.setattr(AgentGovernanceService, 'can_perform_action_async', review)
    with admitted_action_boundary(agent_id='a', workspace_id='w', tenant_id=None,
            verify=lambda db: 'student', coordination_phase='descriptor'):
        asyncio.run(execute_planning_phase(agent, 'task', {}, '', {}))
    assert not calls and denials


def test_current_proof_after_generation_required_before_certification(monkeypatch):
    agent, calls, denials, _ = world(monkeypatch)
    authority = ['intern']
    async def revoked(**kwargs):
        calls.append(('descriptor', kwargs))
        authority[0] = None
        return {'query_need': 'needs', 'key_offer': 'offers'}
    agent.llm.generate_structured_response = revoked
    with admitted_action_boundary(agent_id='a', workspace_id='w', tenant_id=None,
            verify=lambda db: authority[0], coordination_phase='descriptor'):
        result = asyncio.run(execute_planning_phase(agent, 'task', {}, '', {}))
    assert len(calls) == 1 and denials
    assert 'query_need' not in result.final_answer


def test_demotion_to_valid_lower_tier_cannot_certify_completed_descriptor(monkeypatch):
    from core.agent_governance_service import AgentGovernanceService
    agent, calls, denials, _ = world(monkeypatch)
    authority = ['intern']
    def policy(*args, **kwargs):
        return {'allowed': authority[0] == 'intern',
                'requires_human_approval': authority[0] == 'student'}
    monkeypatch.setattr(AgentGovernanceService, 'can_perform_action', policy)
    async def demote(**kwargs):
        calls.append(('descriptor', kwargs))
        authority[0] = 'student'  # Valid proof, insufficient current maturity.
        return {'query_need': 'needs', 'key_offer': 'offers'}
    agent.llm.generate_structured_response = demote
    with admitted_action_boundary(agent_id='a', workspace_id='w', tenant_id=None,
            verify=lambda db: authority[0], coordination_phase='descriptor'):
        result = asyncio.run(execute_planning_phase(agent, 'task', {}, '', {}))
    assert len(calls) == 1 and denials
    assert 'query_need' not in result.final_answer
