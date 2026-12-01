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
