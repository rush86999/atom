import asyncio
from types import SimpleNamespace
from tests.test_oracle_mini_app_host_mutations import host, _adapter, _run_executor, _seed_published_app
from tests.test_mini_app_run_authority import FakeRuntime
from core.models import CanvasRecord, CanvasState

def test_unverified_run_is_not_redispatched_on_continuation(host, monkeypatch, tmp_path):
    from core import mini_app_service
    seed = _seed_published_app(host)
    install = _adapter("mini_app_install", {"app_id": seed["app_id"]}, "op-install-run")
    assert install["success"] is True, install
    canvas = install["canvas_id"]
    runtime = FakeRuntime()
    monkeypatch.setattr(mini_app_service, "get_miniapp_runtime", lambda: runtime)
    monkeypatch.setenv("MINIAPP_STORAGE_LOCAL_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("MINIAPP_ROOTFS_DIR", str(tmp_path / "rootfs"))
    run = _run_executor(host, "mini_app_run", {"canvas_id": canvas, "inputs": {}})
    execution = run.operation.get("execution") or {}
    print("step", run.step["status"], "verified", execution.get("oracle_verified"), "calls", len(runtime.calls))
    assert execution.get("oracle_verified") is not True
    assert len(runtime.calls) == 1
    with host.session() as db:
        initial = (db.query(CanvasState).filter_by(canvas_id=canvas).one().version,
                   db.query(CanvasRecord).filter_by(canvas_id=canvas).count())
    asyncio.run(host.executor.execute(run.run_id))
    with host.session() as db:
        after = (db.query(CanvasState).filter_by(canvas_id=canvas).one().version,
                 db.query(CanvasRecord).filter_by(canvas_id=canvas).count())
    assert after == initial
    assert len(runtime.calls) == 1
