"""Public task permission must gate memory work as well as model output."""
import pytest

from tests.test_agent_job_task_approval_continuation import approval_world, start_wait
from tests.test_agent_run_outcome_join_contract import real_env, _client


@pytest.fixture
def memory_calls(monkeypatch):
    from api import agent_routes
    import core.generic_agent as generic
    class MemoryCalls(list):
        records = None
    calls = MemoryCalls()
    calls.records = []
    class TrackedMemory:
        def __init__(self, workspace_id='default'):
            self.workspace_id = workspace_id
        async def recall_experiences(self, *args, **kwargs):
            calls.append(self.workspace_id)
            return {'experiences': []}
        async def record_experience(self, experience, **kwargs):
            calls.records.append(experience.outcome)
    monkeypatch.setattr(agent_routes, 'WorldModelService', TrackedMemory)
    monkeypatch.setattr(generic, 'WorldModelService', TrackedMemory)
    return calls


def test_public_task_permission_pauses_before_memory_recall(approval_world, memory_calls):
    state, calls = approval_world
    with _client(state) as client:
        start_wait(client, state, calls)
        assert memory_calls == [], 'a pending permission must precede memory/model work'
        assert memory_calls.records == []


def test_approved_task_uses_the_existing_scoped_runtime_recall_once(approval_world, memory_calls):
    state, calls = approval_world
    with _client(state) as client:
        job_id, execution, action_id = start_wait(client, state, calls)
        result = client.post('/api/agents/approvals/' + action_id, json={'decision': 'approved'})
        assert result.status_code == 200 and len(calls) == 1, result.text
        assert memory_calls == ['ws1'], 'the preflight wrapper must not duplicate runtime recall'
        assert memory_calls.records == ['success']
