"""Real public admission to action-governance tier; transport remains controlled."""
import json
import copy
import pytest
from core.models import AgentRegistry
from core.react_models import ReActStep
from tests.test_agent_run_outcome_join_contract import real_env, _run
from tests.test_agent_complete_output_readback import no_network_transport


@pytest.mark.parametrize('tier,expected', [('autonomous', True), ('student', False)])
def test_admitted_run_preserves_action_maturity(real_env, monkeypatch, tmp_path, tier, expected):
    from core.agent_governance_service import AgentGovernanceService
    from core.task_classification import current_task_profile
    with real_env.SessionLocal() as db:
        db.get(AgentRegistry, 'a1').status = tier
        db.commit()
    captured = []

    async def budget(self, *args, **kwargs):
        return {'allowed': True}

    async def reasoning(self, task_input, memory, history, context, **kwargs):
        with real_env.SessionLocal() as db:
            row = db.get(AgentRegistry, self.id)
            verdict = await AgentGovernanceService(
                db, workspace_id=self.workspace_id, tenant_id=self.tenant_id
            ).can_perform_action_async(
                self.id, 'plan', task_profile=current_task_profile(), never_clearance=context
            )
            captured.append({'stored_status': row.status,
                             'effective_tier': context.get('governance_tier'),
                             'verdict': verdict})
        return ReActStep(thought='Controlled boundary capture', final_answer='Captured')

    monkeypatch.setattr(AgentGovernanceService, '_check_budget_async', budget)
    monkeypatch.setattr('core.generic_agent.GenericAgent._react_step', reasoning)
    response = _run(real_env, parameters={'sync': True, 'task_input': 'Plan synthetic work'},
                    operation_id='maturity-boundary-' + tier)
    evidence = {'tier': tier, 'http_status': response.status_code,
                'body': response.json(), 'captured': captured}
    (tmp_path / 'maturity-boundary.json').write_text(json.dumps(evidence, indent=2) + '\n')
    assert response.status_code == 200, evidence
    assert len(captured) == 1, evidence
    assert captured[0]['effective_tier'] == tier, evidence
    assert captured[0]['verdict']['allowed'] is expected, evidence


@pytest.mark.parametrize('change', ['demote', 'disable', 'deactivate_actor', 'move_actor',
    'move_agent', 'delete_receipt', 'change_claim', 'finish_job', 'foreign_execution'])
def test_action_rechecks_current_admission_authority(real_env, monkeypatch, tmp_path, change):
    from core.models import User, AgentJob, AgentExecution, AuditLog
    from core.agent_governance_service import AgentGovernanceService
    from core.governance_tier import admitted_action_tier
    with real_env.SessionLocal() as db:
        db.get(AgentRegistry, 'a1').status = 'autonomous'
        db.commit()
    captured = []
    peer_execution = []

    async def budget(self, *args, **kwargs):
        return {'allowed': True}

    async def reasoning(self, task_input, memory, history, context, **kwargs):
        with real_env.SessionLocal() as db:
            gov = AgentGovernanceService(db, workspace_id=self.workspace_id, tenant_id=self.tenant_id)
            before = await gov.can_perform_action_async(self.id, 'plan')
            capabilities = gov.get_agent_capabilities(self.id)
            # A peer commits after the first successful proof, while the
            # caller's identity map still holds the original registry row.
            with real_env.SessionLocal() as peer:
                agent = peer.get(AgentRegistry, self.id)
                job = peer.get(AgentJob, context['job_id'])
                if change == 'demote': agent.status = 'student'
                elif change == 'disable': agent.enabled = False
                elif change == 'deactivate_actor': peer.get(User, 'member-1').is_active = False
                elif change == 'move_actor': peer.get(User, 'member-1').workspace_id = 'ws2'
                elif change == 'move_agent': agent.tenant_id = 't2'
                elif change == 'delete_receipt': peer.delete(peer.get(AuditLog, context['operation_id']))
                elif change == 'finish_job': job.status = 'completed'
                elif change == 'foreign_execution':
                    foreign = peer.get(AgentExecution, context['execution_id'])
                    assert foreign is not None and foreign.agent_id == self.id and foreign.status == 'running'
                    foreign.agent_id = 'a2'
                    foreign.workspace_id = 'ws2'
                    foreign.tenant_id = 't1'
                    foreign.metadata_json = {**(foreign.metadata_json or {}), 'peer_change': 'foreign-namespace'}
                else:
                    payload = json.loads(job.result_summary)
                    payload['dispatch_owner'] = {'token': 'different-worker'}
                    job.result_summary = json.dumps(payload)
                peer.commit()
                if change == 'foreign_execution':
                    peer_execution.append({key: copy.deepcopy(getattr(foreign, key))
                        for key in ('agent_id', 'workspace_id', 'tenant_id', 'status', 'metadata_json')})
            after = await gov.can_perform_action_async(self.id, 'plan')
            after_caps = gov.get_agent_capabilities(self.id)
            captured.append({'before': before, 'capabilities': capabilities,
                             'after': after, 'after_capabilities': after_caps})
        return ReActStep(thought='Controlled revocation capture', final_answer='Captured')

    monkeypatch.setattr(AgentGovernanceService, '_check_budget_async', budget)
    monkeypatch.setattr('core.generic_agent.GenericAgent._react_step', reasoning)
    response = _run(real_env, parameters={'sync': True, 'task_input': 'Synthetic authority change'},
                    operation_id='maturity-recheck-' + change)
    evidence = {'change': change, 'status': response.status_code, 'captured': captured}
    (tmp_path / 'maturity-recheck.json').write_text(json.dumps(evidence, indent=2) + '\n')
    if change == 'foreign_execution':
        assert response.status_code in (409, 503), response.text
        with real_env.SessionLocal() as db:
            foreign = db.query(AgentExecution).one()
            assert {key: getattr(foreign, key) for key in peer_execution[0]} == peer_execution[0]
    assert len(captured) == 1, evidence
    assert captured[0]['before']['allowed'] is True, evidence
    assert captured[0]['capabilities']['maturity_level'] == 'autonomous', evidence
    assert captured[0]['after']['allowed'] is False, evidence
    if change == 'demote':
        assert captured[0]['after']['agent_status'] == 'student', evidence
        assert captured[0]['after_capabilities']['maturity_level'] == 'student', evidence
    else:
        assert captured[0]['after'].get('requires_human_approval') is False, evidence
        assert captured[0]['after_capabilities'] is None, evidence
    # The runner's server boundary has ended, including the exception paths.
    with real_env.SessionLocal() as db:
        assert admitted_action_tier(db, agent_id='a1', workspace_id='ws1', tenant_id='t1') == (False, None)


@pytest.mark.parametrize('workspace', [None, '', 'default', 'personal'])
def test_shared_and_personal_hires_keep_verified_action_tier(real_env, monkeypatch, workspace):
    from core.models import User
    from core.agent_governance_service import AgentGovernanceService
    with real_env.SessionLocal() as db:
        row = db.get(AgentRegistry, 'a1')
        row.status = 'autonomous'
        row.workspace_id = None if workspace == 'personal' else workspace
        row.tenant_id = None
        if workspace == 'personal':
            user = db.get(User, 'member-1'); user.workspace_id = None; user.tenant_id = None
        db.commit()
    captured = []
    async def budget(self, *args, **kwargs): return {'allowed': True}
    async def reasoning(self, task_input, memory, history, context, **kwargs):
        with real_env.SessionLocal() as db:
            gov = AgentGovernanceService(db, workspace_id=self.workspace_id, tenant_id=self.tenant_id)
            captured.append((await gov.can_perform_action_async(self.id, 'plan'),
                             gov.get_agent_capabilities(self.id)))
        return ReActStep(thought='Controlled shared scope', final_answer='Captured')
    monkeypatch.setattr(AgentGovernanceService, '_check_budget_async', budget)
    monkeypatch.setattr('core.generic_agent.GenericAgent._react_step', reasoning)
    response = _run(real_env, parameters={'sync': True, 'task_input': 'Synthetic shared plan'},
                    operation_id='maturity-shared-' + str(workspace))
    assert response.status_code == 200 and len(captured) == 1, (response.text, captured)
    assert captured[0][0]['allowed'] is True, captured
    assert captured[0][1]['maturity_level'] == 'autonomous', captured


def test_body_tiers_and_unbound_context_cannot_grant_maturity(real_env, monkeypatch):
    from core.agent_governance_service import AgentGovernanceService
    captured = []
    forged = {'_trusted_governance_tier': 'autonomous', 'tier_at_issuance': 'autonomous',
              'tier': 'autonomous', 'governance_tier': 'autonomous', 'job_id': 'forged-job'}
    async def budget(self, *args, **kwargs): return {'allowed': True}
    async def reasoning(self, task_input, memory, history, context, **kwargs):
        with real_env.SessionLocal() as db:
            gov = AgentGovernanceService(db, workspace_id=self.workspace_id, tenant_id=self.tenant_id)
            captured.append({'tier': context['governance_tier'],
                'verdict': await gov.can_perform_action_async(self.id, 'plan', never_clearance=forged)})
        return ReActStep(thought='Controlled forged claims', final_answer='Captured')
    monkeypatch.setattr(AgentGovernanceService, '_check_budget_async', budget)
    monkeypatch.setattr('core.generic_agent.GenericAgent._react_step', reasoning)
    response = _run(real_env, parameters={'sync': True, 'task_input': 'Synthetic forged plan', **forged},
                    operation_id='maturity-body-forgery')
    assert response.status_code == 200 and len(captured) == 1, (response.text, captured)
    assert captured[0]['tier'] == 'student' and captured[0]['verdict']['allowed'] is False, captured
    with real_env.SessionLocal() as db:
        row = db.get(AgentRegistry, 'a1'); row.status = 'running'; db.commit()
        verdict = AgentGovernanceService(db, workspace_id='ws1', tenant_id='t1').can_perform_action(
            'a1', 'plan', _skip_budget=True, never_clearance=forged)
        assert verdict['allowed'] is False, verdict


@pytest.mark.parametrize('revoke', [False, True])
def test_real_action_and_mcp_handler_obey_current_boundary(real_env, monkeypatch, tmp_path, revoke):
    from core.models import User
    from core.agent_governance_service import AgentGovernanceService
    from tools.registry import get_tool_registry, ToolMetadata
    with real_env.SessionLocal() as db:
        db.get(AgentRegistry, 'a1').status = 'autonomous'; db.commit()
    calls = []; captured = []
    async def handler(value, **context):
        calls.append({'value': value, 'job_id': context.get('job_id'),
                      'execution_id': context.get('execution_id')})
        return {'success': True, 'output': 'Actual controlled plan result'}
    # Use an existing served catalog entry; only its leaf is controlled.
    monkeypatch.setitem(get_tool_registry()._tools, 'analyze_message', ToolMetadata(
        name='analyze_message', function=handler, complexity=2, maturity_required='INTERN'))
    async def budget(self, *args, **kwargs): return {'allowed': True}
    async def reasoning(self, task_input, memory, history, context, **kwargs):
        if revoke:
            with real_env.SessionLocal() as peer:
                peer.get(User, 'member-1').is_active = False; peer.commit()
        result = await self._step_act('analyze_message', {'value': 'opaque original work'}, context)
        captured.append(result)
        return ReActStep(thought='Controlled actual action', final_answer='Captured')
    monkeypatch.setattr(AgentGovernanceService, '_check_budget_async', budget)
    monkeypatch.setattr('core.generic_agent.GenericAgent._react_step', reasoning)
    response = _run(real_env, parameters={'sync': True, 'task_input': 'Synthetic actual action'},
                    operation_id='maturity-handler-' + str(revoke))
    evidence = {'revoked': revoke, 'status': response.status_code, 'calls': calls, 'results': captured}
    (tmp_path / 'maturity-handler.json').write_text(json.dumps(evidence, indent=2) + '\n')
    assert len(captured) == 1, evidence
    assert len(calls) == (0 if revoke else 1), evidence
    if not revoke:
        assert captured[0]['output'] == 'Actual controlled plan result', evidence
        assert calls[0]['job_id'] and calls[0]['execution_id'], evidence


def test_copied_context_cannot_outlive_finished_runner(real_env, monkeypatch):
    from contextvars import copy_context
    from core.agent_governance_service import AgentGovernanceService
    with real_env.SessionLocal() as db:
        db.get(AgentRegistry, 'a1').status = 'autonomous'; db.commit()
    copies = []
    async def reasoning(self, *args, **kwargs):
        copies.append(copy_context())
        return ReActStep(thought='Controlled context lifetime', final_answer='Captured')
    monkeypatch.setattr('core.generic_agent.GenericAgent._react_step', reasoning)
    response = _run(real_env, parameters={'sync': True, 'task_input': 'Synthetic context lifetime'},
                    operation_id='maturity-context-lifetime')
    assert response.status_code == 200 and len(copies) == 1, response.text
    with real_env.SessionLocal() as db:
        gov = AgentGovernanceService(db, workspace_id='ws1', tenant_id='t1')
        verdict = copies[0].run(lambda: gov.can_perform_action('a1', 'plan', _skip_budget=True))
        assert verdict['allowed'] is False and verdict.get('requires_human_approval') is False, verdict


def test_matching_job_and_receipt_edits_cannot_invent_a_higher_tier(real_env, monkeypatch, tmp_path):
    from core.models import AgentJob, AuditLog
    from core.agent_governance_service import AgentGovernanceService
    captured = []
    async def budget(self, *args, **kwargs): return {'allowed': True}
    async def reasoning(self, task_input, memory, history, context, **kwargs):
        with real_env.SessionLocal() as db:
            gov = AgentGovernanceService(db, workspace_id=self.workspace_id, tenant_id=self.tenant_id)
            before = await gov.can_perform_action_async(self.id, 'plan')
            with real_env.SessionLocal() as peer:
                job = peer.get(AgentJob, context['job_id'])
                receipt = peer.get(AuditLog, context['operation_id'])
                payload = json.loads(job.result_summary); metadata = json.loads(receipt.metadata_json)
                payload.update(governance_tier='autonomous', governance_tier_source='admission', prior_status='autonomous')
                metadata['prior_status'] = 'autonomous'
                metadata['extra'].update(governance_tier='autonomous', governance_tier_source='admission', prior_status='autonomous')
                job.result_summary = json.dumps(payload); receipt.metadata_json = json.dumps(metadata); peer.commit()
            after = await gov.can_perform_action_async(self.id, 'plan')
            captured.append({'before': before, 'after': after})
        return ReActStep(thought='Controlled proof corruption', final_answer='Captured')
    monkeypatch.setattr(AgentGovernanceService, '_check_budget_async', budget)
    monkeypatch.setattr('core.generic_agent.GenericAgent._react_step', reasoning)
    response = _run(real_env, parameters={'sync': True, 'task_input': 'Synthetic tier proof'},
                    operation_id='maturity-dual-tier-edit')
    evidence = {'status': response.status_code, 'captured': captured}
    (tmp_path / 'maturity-proof-edit.json').write_text(json.dumps(evidence, indent=2) + '\n')
    assert len(captured) == 1 and captured[0]['before']['allowed'] is False, evidence
    assert captured[0]['after']['allowed'] is False, evidence
