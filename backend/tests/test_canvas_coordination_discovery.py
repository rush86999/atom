"""Current-owner navigation to durable original canvas work; reads never run it."""
import json
from core.models import AuditLog, AgentJob, AgentExecution, TaskOperationRecord
from tests.test_agent_run_outcome_join_contract import real_env
from tests.test_agent_complete_output_readback import no_network_transport
from tests.test_canvas_coordination_canonical_work import _prepare
from tests.test_canvas_coordination_public_work import _public_client


def test_current_owner_discovers_original_admission_without_browser_locator(real_env, monkeypatch, tmp_path):
    _, calls, _, original = _prepare(real_env, monkeypatch)
    client = _public_client(real_env)
    response = client.get('/api/agent-coordination/canvas/work-canvas/coordination/operations')
    with real_env.SessionLocal() as db:
        counts = {'jobs': db.query(AgentJob).count(), 'executions': db.query(AgentExecution).count(),
                  'groups': db.query(TaskOperationRecord).count(), 'audits': db.query(AuditLog).count()}
    (tmp_path/'discovery-public-read.json').write_text(json.dumps({
        'http_status':response.status_code, 'body':response.json(), 'counts':counts,
        'reasoning_calls':calls}, indent=2)+'\n')
    assert response.status_code == 200, response.text
    data = response.json()['data']
    assert data['actor_id'] == 'member-1' and data['canvas_id'] == 'work-canvas'
    assert [item['operation_id'] for item in data['items']] == [original['operation_id']]
    assert data['items'][0]['status'] == 'admitted'
    assert data['requires_reconciliation'] is False and data['has_more'] is False
    assert counts == {'jobs':0,'executions':0,'groups':1,'audits':1}
    assert calls == []
