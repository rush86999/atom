import pytest
from tests.test_mini_app_run_authority import _tool, world

@pytest.mark.asyncio
async def test_rejected_record_with_committed_state_and_asset(world, monkeypatch):
    from core import mini_app_db_service
    monkeypatch.setattr(mini_app_db_service, "db_store_enabled", lambda: False)
    world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
    app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
    canvas = world.instance(app_id=app_id, installer="alice", tenant_id="tenant-a", workspace_id="ws-a")
    result = await _tool().mini_app_run({"canvas_id": canvas}, {"user_id": "alice"})
    assert result["success"] is True
    assert result["op_results"][0]["ok"] is True
    assert result["record_results"][0]["error"] == "db_disabled"
    state = world.state(canvas)
    assert state.version == result["version"] == 2
    assert state.state == {"n": 1}
    counts = world.counts(canvas)
    assert counts["assets"] == 1
    assert counts["records"] == 0
    assert len(world.runtime.calls) == 1
    assert "operation_id" not in result
