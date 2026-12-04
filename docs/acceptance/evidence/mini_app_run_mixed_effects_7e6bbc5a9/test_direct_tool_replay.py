import pytest
from tests.test_mini_app_run_authority import _tool, world

@pytest.mark.asyncio
async def test_repeated_request_commits_twice_without_durable_admission(world):
    world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
    app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
    canvas = world.instance(app_id=app_id, installer="alice", tenant_id="tenant-a", workspace_id="ws-a")
    tool = _tool()
    args = {"canvas_id": canvas, "inputs": {}}
    context = {"user_id": "alice"}
    await tool.mini_app_run(args, context)
    after_first = world.state(canvas)
    assert after_first.version == 2 and after_first.state == {"n": 1}
    assert world.counts(canvas)["records"] == 1
    retry = await tool.mini_app_run(args, context)
    assert retry["success"] is True and retry["version"] == 3
    assert world.state(canvas).state == {"n": 2}
    assert world.counts(canvas)["records"] == 2
    assert len(world.runtime.calls) == 2
