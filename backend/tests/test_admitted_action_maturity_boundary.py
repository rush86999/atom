"""Real public admission to action-governance tier; transport remains controlled."""
import json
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
                    peer.add(AgentExecution(id=context['execution_id'], agent_id='a2',
                        workspace_id='ws2', tenant_id='t1', status='running'))
                else:
                    payload = json.loads(job.result_summary)
                    payload['dispatch_owner'] = {'token': 'different-worker'}
                    job.result_summary = json.dumps(payload)
                peer.commit()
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
