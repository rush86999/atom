"""Independent advisory findings must reproduce against the public consumer."""
import json

import pytest

from core.models import AuditLog, AgentJob
from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client, _job_payload
from tests.test_generic_information_wait_recovery import world, _wait, _recover


@pytest.mark.parametrize('change', ['delete', 'material'])
def test_original_admission_audit_is_claimed_with_the_resume(approval_world, monkeypatch, change):
    import core.agent_task_admission_resume as continuation
    state, calls = approval_world
    prepare = continuation._prepared
    seen = []
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        def raced(*args, **kwargs):
            result = prepare(*args, **kwargs)
            seen.append(True)
            if len(seen) == 2:  # After the in-transaction read, before its DML claims.
                with state.SessionLocal() as db:
                    payload = json.loads(db.get(AgentJob, job_id).result_summary)
                    receipt = db.get(AuditLog, payload['operation_id'])
                    if change == 'delete':
                        db.delete(receipt)
                    else:
                        material = json.loads(receipt.metadata_json)
                        material['target_workspace_id'] = 'peer-workspace'
                        receipt.metadata_json = json.dumps(material)
                    db.commit()
            return result
        monkeypatch.setattr(continuation, '_prepared', raced)
        response = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert response.status_code == 200, response.text
        assert len(seen) >= 2
        assert not calls, 'an original admission receipt changed before the claim'
        job, payload = _job_payload(state, job_id)
        assert job.status == 'waiting' and payload['execution_id'] == execution
        with state.SessionLocal() as db:
            receipt = db.get(AuditLog, payload['operation_id'])
            assert receipt is None if change == 'delete' else json.loads(receipt.metadata_json)['target_workspace_id'] == 'peer-workspace'


def test_old_execution_owner_cannot_certify_an_unowned_resume_claim_dead(world, monkeypatch):
    import core.execution_ownership as ownership
    target = _wait(world, job_status='running', execution_status='waiting',
        resume_claim=True, owner={'pid': 999999, 'token': 'original-wait-owner', 'host': 'test'})
    monkeypatch.setattr(ownership, 'owner_liveness', lambda *args: ('dead', {'verified': True}))
    result, calls = _recover(monkeypatch)
    assert not calls and result['uncertain'] == 0, result
    assert result['details'][0]['reason'] == 'resume_claim_owner_unverified', result
    with world.SessionLocal() as db:
        assert db.get(AgentJob, target.job_id).status == 'running'
