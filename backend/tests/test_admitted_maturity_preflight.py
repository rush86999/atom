"""Frozen namespace reads and fresh worker authority are different boundaries."""
import json
import pytest
from core.models import AgentRegistry, AgentJob, AgentExecution
from core.react_models import ReActStep
from tests.test_agent_run_outcome_join_contract import real_env, _run
from tests.test_agent_complete_output_readback import no_network_transport


@pytest.mark.parametrize('move', [False, True])
def test_scope_change_before_runner_never_enters_reasoning(real_env, monkeypatch, tmp_path, move):
    import api.agent_routes as routes
    remember = routes._remember_admitted_task_input
    calls = []
    deliveries = []

    def freeze_then_peer_move(*args, **kwargs):
        result = remember(*args, **kwargs)
        if move:
            with real_env.SessionLocal() as peer:
                peer.get(AgentRegistry, 'a1').workspace_id = 'ws2'
                peer.commit()
        return result

    async def reasoning(self, *args, **kwargs):
        calls.append(self.id)
        return ReActStep(thought='Controlled preflight boundary', final_answer='Safe controlled completion')

    async def deliver(*args, **kwargs):
        deliveries.append(True)

    monkeypatch.setattr('core.agent_integration_gateway.agent_integration_gateway.execute_action', deliver)
    monkeypatch.setattr(routes, '_remember_admitted_task_input', freeze_then_peer_move)
    monkeypatch.setattr('core.generic_agent.GenericAgent._react_step', reasoning)
    response = _run(real_env, parameters={'sync': True, 'task_input': 'Synthetic preflight work',
                    'source_platform': 'slack', 'recipient_id': 'synthetic-recipient'},
                    operation_id='preflight-peer-' + str(move))
    with real_env.SessionLocal() as db:
        evidence = {'moved': move, 'http_status': response.status_code, 'body': response.json(),
                    'reasoning_entered': calls, 'deliveries': deliveries, 'peer_workspace': db.get(AgentRegistry, 'a1').workspace_id,
                    'job_statuses': [r.status for r in db.query(AgentJob).all()],
                    'execution_statuses': [r.status for r in db.query(AgentExecution).all()]}
    (tmp_path / 'preflight-boundary.json').write_text(json.dumps(evidence, indent=2) + '\n')
    assert calls == ([] if move else ['a1']), evidence
    assert deliveries == ([] if move else [True]), evidence
    assert evidence['peer_workspace'] == ('ws2' if move else 'ws1'), evidence
    if move:
        assert evidence['job_statuses'] == ['failed'], evidence
        assert 'success' not in evidence['execution_statuses'], evidence
    else:
        assert response.status_code == 200 and evidence['job_statuses'] == ['success'], evidence
