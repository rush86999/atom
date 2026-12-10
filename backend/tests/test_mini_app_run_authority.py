"""Mini-app run authority — an actor must not cross into someone else's canvas.

Reported hole: ``tools.mini_app_tool.mini_app_run`` passed a caller-supplied
``canvas_id`` straight into ``core.mini_app_service.run_stateful`` with no
canvas authorization, so actor B could read actor A's ``CanvasState``, execute
the app, and write state/storage/records/broadcasts on A's instance.

These are integration regressions: a real file-backed scratch SQLite database,
the ACTUAL ``tools.mini_app_tool`` handlers (dispatched exactly as the agent
loop / RPC surface does), and the real ``core.canvas_authority`` gate. Only the
Firecracker guest is faked — the host executor is the code under test.

Every denial asserts the full effect surface is untouched:
  * no ``CanvasState`` read (``_read_state`` spy),
  * no asset/record/data-source/integration injection,
  * no policy/FS allocation (the per-canvas rootfs is never created),
  * no runtime call,
  * no storage/record execution,
  * no state/record commit, no ``canvas:update`` broadcast, no audit receipt.

Scratch DB only: ``TESTING=1`` + an explicit per-test SQLite file. No live DB,
no credentials, no network, no VM.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("TESTING", "1")

from core.models import (  # noqa: E402
    Canvas,
    CanvasAudit,
    CanvasLogic,
    CanvasRecord,
    CanvasState,
    MiniApp,
    MiniAppAsset,
    Tenant,
    User,
    Workspace,
)
from core.models_registration import Base  # noqa: E402


# ---------------------------------------------------------------------------
# Scratch world
# ---------------------------------------------------------------------------
class World:
    """One scratch SQLite file per test; every actor/canvas is a real row."""

    def __init__(self, tmp_path):
        self.tmp_path = tmp_path
        self.engine = create_engine(
            f"sqlite:///{tmp_path}/miniapp_authority.db",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        suffix = uuid.uuid4().hex[:8]
        with self.Session() as db:
            for tenant_id in ("tenant-a", "tenant-b"):
                db.add(Tenant(
                    id=tenant_id, name=tenant_id,
                    subdomain=f"{tenant_id}-{suffix}",
                    edition="personal", is_active=True,
                ))
            db.add_all([
                Workspace(id="ws-a", name="A", tenant_id="tenant-a"),
                Workspace(id="ws-a-other", name="A other", tenant_id="tenant-a"),
                Workspace(id="ws-b", name="B", tenant_id="tenant-b"),
            ])
            db.commit()

    def actor(self, user_id, *, tenant_id, workspace_id, active=True):
        with self.Session() as db:
            db.add(User(
                id=user_id,
                tenant_id=tenant_id,
                workspace_id=workspace_id,
                email=f"{user_id}@authority.test",
                hashed_password="x",
                first_name="Test",
                last_name="Actor",
                role="member",
                status="active",
                is_active=active,
            ))
            db.commit()

    def app(self, *, author, tenant_id, workspace_id, manifest=None,
            canvas_id=None, blueprint_of=None, status="draft"):
        """Create a MiniApp (+ its blueprint canvas/logic/audit) and return ids."""
        app_id = f"app-{uuid.uuid4().hex[:10]}"
        blueprint_id = canvas_id or f"cv-{uuid.uuid4().hex[:10]}"
        manifest = dict(manifest or {
            "declared_scopes": ["*"],
            "skills": [], "mcp_servers": [], "integrations": [],
            "entrypoint": "logic", "dependencies": [],
            "base_image": "python:3.11-slim", "assets": [],
            "storage": {"enabled": True, "backend": "local",
                        "max_bytes_per_object": 1024 * 1024},
            "db": {"enabled": True, "max_records_per_series": 100,
                   "max_record_bytes": 4096, "record_queries": []},
            "data_sources": [],
            "initial_state": {}, "blueprint": {},
        })
        with self.Session() as db:
            db.add(MiniApp(
                id=app_id, tenant_id=tenant_id, workspace_id=workspace_id,
                created_by=author, name="Counter", manifest=manifest,
                blueprint_canvas_id=blueprint_of or blueprint_id,
                status=status, runtime_version=0,
            ))
            if blueprint_of is None:
                db.add(Canvas(
                    id=blueprint_id, tenant_id=tenant_id,
                    workspace_id=workspace_id, created_by=author,
                    name="Counter", canvas_type="mini_app",
                    content={"blocks": []}, style={}, status="active",
                    mini_app_id=app_id,
                ))
                db.add(CanvasLogic(
                    canvas_id=blueprint_id, language="python",
                    source="state = state", created_by=author,
                ))
                db.add(CanvasAudit(
                    id=str(uuid.uuid4()), canvas_id=blueprint_id,
                    tenant_id=tenant_id, user_id=author,
                    canvas_type="mini_app", action_type="mini_app_scaffold",
                    details_json={"title": "Counter", "content": {"blocks": []}},
                ))
            db.commit()
        return app_id, blueprint_id

    def instance(self, *, app_id, installer, tenant_id, workspace_id):
        """Create an installed copy (canvas owner = installer, as ``install`` does)."""
        canvas_id = f"cv-{uuid.uuid4().hex[:10]}"
        with self.Session() as db:
            db.add(Canvas(
                id=canvas_id, tenant_id=tenant_id, workspace_id=workspace_id,
                created_by=installer, name="Counter", canvas_type="mini_app",
                content={"blocks": []}, style={}, status="active",
                mini_app_id=app_id,
            ))
            db.add(CanvasLogic(
                canvas_id=canvas_id, language="python",
                source="state = state", created_by=installer,
            ))
            db.add(CanvasState(
                canvas_id=canvas_id, tenant_id=tenant_id, state={"n": 0},
                version=1, created_by=installer,
            ))
            db.add(CanvasAudit(
                id=str(uuid.uuid4()), canvas_id=canvas_id,
                tenant_id=tenant_id, user_id=installer,
                canvas_type="mini_app", action_type="mini_app_install",
                details_json={"app_id": app_id, "canvas_type": "mini_app"},
            ))
            db.commit()
        return canvas_id

    def canvas(self, canvas_id):
        with self.Session() as db:
            return db.query(Canvas).filter(Canvas.id == canvas_id).first()

    def state(self, canvas_id):
        with self.Session() as db:
            return db.query(CanvasState).filter(
                CanvasState.canvas_id == canvas_id).first()

    def counts(self, canvas_id):
        with self.Session() as db:
            return {
                "state": db.query(CanvasState).filter(
                    CanvasState.canvas_id == canvas_id).count(),
                "assets": db.query(MiniAppAsset).filter(
                    MiniAppAsset.canvas_id == canvas_id).count(),
                "records": db.query(CanvasRecord).filter(
                    CanvasRecord.canvas_id == canvas_id).count(),
                "audits": db.query(CanvasAudit).filter(
                    CanvasAudit.canvas_id == canvas_id).count(),
            }


class FakeRuntime:
    """Deterministic guest: bumps ``n``, proposes one asset + one record row."""

    def __init__(self):
        self.calls = []

    async def execute_python(self, code, *, policy=None, inputs=None, cwd=None,
                             image=None, callback_handler=None, **kwargs):
        self.calls.append({"policy": policy, "inputs": inputs})
        state = dict((inputs or {}).get("state") or {})
        state["n"] = int(state.get("n", 0)) + 1
        return SimpleNamespace(
            success=True, stdout="", stderr="", exit_code=0, truncated=False,
            metadata={"state_envelope": {
                "state": state,
                "storage_ops": [
                    {"op": "put", "key": "run.txt", "data": "hello",
                     "content_type": "text/plain"},
                ],
                "record_ops": [
                    {"op": "append", "series": "runs", "data": {"n": state["n"]}},
                ],
            }},
        )


_EFFECT_SPIES = {
    "_read_state": False,
    "_inject_assets": False,
    "_inject_record_queries": False,
    "_inject_data_sources": True,
    "_inject_integration_sources": True,
    "_make_callback_handler": False,
    "_execute_storage_op": False,
    "_execute_record_op": False,
}


@pytest.fixture
def world(tmp_path, monkeypatch):
    import core.mini_app_service as svc

    w = World(tmp_path)

    @contextlib.contextmanager
    def _session():
        db = w.Session()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr("core.database.get_db_session", _session)
    monkeypatch.setenv("MINIAPP_STORAGE_LOCAL_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("MINIAPP_ROOTFS_DIR", str(tmp_path / "rootfs"))

    w.runtime = FakeRuntime()
    monkeypatch.setattr(svc, "get_miniapp_runtime", lambda: w.runtime)
    w.broadcast_state = AsyncMock()
    w.broadcast_db = AsyncMock()
    monkeypatch.setattr(svc, "_broadcast_state", w.broadcast_state)
    monkeypatch.setattr(svc, "_broadcast_db", w.broadcast_db)

    w.spies = {}
    for name, is_async in _EFFECT_SPIES.items():
        cls = AsyncMock if is_async else MagicMock
        spy = cls(wraps=getattr(svc, name))
        monkeypatch.setattr(svc, name, spy)
        w.spies[name] = spy
    return w


def assert_no_effects(world, canvas_id, *, before_audits=None):
    """Nothing past authorization may have happened."""
    for name, spy in world.spies.items():
        assert spy.call_count == 0, f"{name} ran before/without authority"
    assert world.runtime.calls == [], "runtime executed without authority"
    world.broadcast_state.assert_not_awaited()
    world.broadcast_db.assert_not_awaited()
    counts = world.counts(canvas_id)
    assert counts["assets"] == 0
    assert counts["records"] == 0
    if before_audits is not None:
        assert counts["audits"] == before_audits
    # No policy/FS allocation: run_stateful creates the per-run rootfs dir
    # only after the gate.
    assert not (world.tmp_path / "rootfs").exists(), "run FS was allocated"
    assert not (world.tmp_path / "storage").exists(), "storage backend was touched"


def _tool():
    from tools import mini_app_tool

    return mini_app_tool


# ---------------------------------------------------------------------------
# Denial: foreign owner
# ---------------------------------------------------------------------------
class TestForeignOwnerDenied:
    @pytest.mark.asyncio
    async def test_actor_b_cannot_run_actor_a_instance(self, world):
        """The reported exploit: tools.mini_app_run actorB → A-owned canvas."""
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        world.actor("bob", tenant_id="tenant-b", workspace_id="ws-b")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        before = world.state(instance)
        before_audits = world.counts(instance)["audits"]

        result = await _tool().mini_app_run(
            {"canvas_id": instance, "inputs": {}}, {"user_id": "bob"})

        assert result["success"] is False
        assert result["http_status"] == 404
        assert result["error_code"] == "CANVAS_NOT_AUTHORIZED"
        # Non-owner gets the accepted canvas "not found" wording (no oracle).
        assert "not found" in result["error"].lower()
        assert_no_effects(world, instance, before_audits=before_audits)
        after = world.state(instance)
        assert after.version == before.version
        assert after.state == before.state
        assert world.canvas(instance).created_by == "alice"

    @pytest.mark.asyncio
    async def test_service_dry_run_is_also_gated(self, world):
        """persist=False (dev-run/acceptance semantics) must not leak state."""
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        world.actor("bob", tenant_id="tenant-b", workspace_id="ws-b")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        before_audits = world.counts(instance)["audits"]

        result = await run_stateful(instance, user_id="bob", persist=False)

        assert result["success"] is False
        assert result["error_code"] == "CANVAS_NOT_AUTHORIZED"
        assert_no_effects(world, instance, before_audits=before_audits)


# ---------------------------------------------------------------------------
# Denial: missing / contradictory identity
# ---------------------------------------------------------------------------
class TestIdentityRefused:
    @pytest.mark.asyncio
    async def test_tool_requires_an_authenticated_actor(self, world):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        before_audits = world.counts(instance)["audits"]

        result = await _tool().mini_app_run({"canvas_id": instance}, {})

        assert result["success"] is False
        assert "Authenticated user" in result["error"]
        assert_no_effects(world, instance, before_audits=before_audits)

    @pytest.mark.asyncio
    async def test_service_rejects_missing_actor_and_unknown_actor(self, world):
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        before_audits = world.counts(instance)["audits"]

        missing = await run_stateful(instance, user_id=None)
        assert missing["success"] is False
        assert missing["error_code"] == "CANVAS_ACTOR_REFUSED"
        assert_no_effects(world, instance, before_audits=before_audits)

        unknown = await run_stateful(instance, user_id="ghost-user")
        assert unknown["success"] is False
        assert unknown["error_code"] == "CANVAS_ACTOR_REFUSED"
        assert_no_effects(world, instance, before_audits=before_audits)

    @pytest.mark.asyncio
    async def test_inactive_actor_is_refused(self, world):
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        world.actor("frozen", tenant_id="tenant-a", workspace_id="ws-a",
                    active=False)
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="frozen",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        before_audits = world.counts(instance)["audits"]

        result = await run_stateful(instance, user_id="frozen")

        assert result["success"] is False
        assert result["error_code"] == "CANVAS_ACTOR_REFUSED"
        assert "not active" in result["error"].lower()
        assert_no_effects(world, instance, before_audits=before_audits)

    @pytest.mark.asyncio
    async def test_contradictory_viewer_and_user_id_refused(self, world):
        """A caller-body viewer must never override/contradict the actor id."""
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        world.actor("bob", tenant_id="tenant-b", workspace_id="ws-b")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        before_audits = world.counts(instance)["audits"]

        result = await run_stateful(
            instance, user_id="alice",
            viewer=SimpleNamespace(id="bob", tenant_id="tenant-a",
                                   workspace_id="ws-a"))

        assert result["success"] is False
        assert result["error_code"] == "CANVAS_ACTOR_MISMATCH"
        assert_no_effects(world, instance, before_audits=before_audits)


# ---------------------------------------------------------------------------
# Denial: same actor id, authoritative scope differs (existing mechanism)
# ---------------------------------------------------------------------------
class TestScopeMismatchDenied:
    @pytest.mark.asyncio
    async def test_owner_id_in_foreign_tenant_is_refused(self, world):
        """Canvas.created_by matches, but the User row lives in another tenant.

        The caller's own claimed tenant/workspace (viewer body) must not turn
        this into a grant — the authoritative User row decides.
        """
        from core.mini_app_service import run_stateful

        world.actor("bob", tenant_id="tenant-b", workspace_id="ws-b")
        app_id, _ = world.app(author="bob", tenant_id="tenant-a",
                              workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="bob",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        before_audits = world.counts(canvas_id)["audits"]

        result = await run_stateful(
            canvas_id, user_id="bob", persist=False,
            viewer=SimpleNamespace(id="bob", tenant_id="tenant-a",
                                   workspace_id="ws-a"))

        assert result["success"] is False
        assert result["http_status"] == 403
        assert "tenant" in result["error"].lower()
        assert_no_effects(world, canvas_id, before_audits=before_audits)

    @pytest.mark.asyncio
    async def test_owner_id_in_other_workspace_is_refused(self, world):
        from core.mini_app_service import run_stateful

        world.actor("carol", tenant_id="tenant-a", workspace_id="ws-a-other")
        app_id, _ = world.app(author="carol", tenant_id="tenant-a",
                              workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="carol",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        before_audits = world.counts(canvas_id)["audits"]

        result = await run_stateful(canvas_id, user_id="carol")

        assert result["success"] is False
        assert result["http_status"] == 403
        assert "workspace" in result["error"].lower()
        assert_no_effects(world, canvas_id, before_audits=before_audits)


# ---------------------------------------------------------------------------
# Legitimate paths (the gate must not block the real operator)
# ---------------------------------------------------------------------------
class TestLegitimateRuns:
    @pytest.mark.asyncio
    async def test_owner_runs_and_persists_through_the_tool(self, world):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")

        result = await _tool().mini_app_run(
            {"canvas_id": instance, "inputs": {}}, {"user_id": "alice"})

        assert result["success"] is True, result
        assert result["version"] == 2
        assert len(world.runtime.calls) == 1
        row = world.state(instance)
        assert row.version == 2 and row.state == {"n": 1}
        assert row.created_by == "alice"
        counts = world.counts(instance)
        assert counts["assets"] == 1 and counts["records"] == 1
        assert counts["audits"] == 2
        with world.Session() as db:
            run_audit = db.query(CanvasAudit).filter_by(
                canvas_id=instance, action_type="mini_app_run").one()
            details = run_audit.details_json
            assert run_audit.user_id == "alice"
            assert details["prior_version"] == 1
            assert details["new_version"] == 2
            assert details["actor_id"] == "alice"
            from core.mini_app_service import logic_source_sha256

            assert details["controller_sha256"] == logic_source_sha256("state = state")
            for forbidden in ("state", "inputs", "outputs", "op_results",
                              "record_results", "content"):
                assert forbidden not in details
        world.broadcast_state.assert_awaited_once()
        world.broadcast_db.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_original_operation_claim_blocks_duplicate_prefetch_and_guest(self, world, monkeypatch):
        from core import mini_app_service
        from core.models import TaskOperationRecord

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")

        async def observe_claim_before_prefetch(*args, **kwargs):
            with world.Session() as db:
                claim = db.query(TaskOperationRecord).filter_by(
                    operation_id="run-a", operation_type="mini_app:run",
                ).one()
                assert claim.status == "claimed"
                assert (claim.tenant_id, claim.workspace_id) == ("tenant-a", "ws-a")
            return {}

        prefetch = AsyncMock(side_effect=observe_claim_before_prefetch)
        monkeypatch.setattr(mini_app_service, "_inject_data_sources", prefetch)
        request = {"canvas_id": canvas_id}
        context = {"user_id": "alice", "operation_id": "run-a"}
        first = await _tool().mini_app_run(request, context)
        assert first["success"] is True, first
        first_audits = world.counts(canvas_id)["audits"]
        assert first_audits == 2
        with world.Session() as db:
            run_audit = db.query(CanvasAudit).filter_by(
                canvas_id=canvas_id, action_type="mini_app_run").one()
            assert run_audit.details_json["operation_id"] == "run-a"

        duplicate = await _tool().mini_app_run(request, context)
        assert duplicate["success"] is True and duplicate["replayed"] is True
        changed = await _tool().mini_app_run({**request, "inputs": {"changed": True}}, context)
        assert changed["error_code"] == "MINI_APP_OPERATION_RECONCILIATION_REQUIRED"
        assert changed["action_result"] == "uncertain"
        assert world.counts(canvas_id)["audits"] == first_audits

        prefetch.assert_awaited_once()
        assert len(world.runtime.calls) == 1
        assert world.state(canvas_id).version == 2
        assert world.counts(canvas_id)["records"] == 1

    @pytest.mark.asyncio
    async def test_workspace_move_cannot_reclaim_original_operation(self, world):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        args = {"canvas_id": canvas_id}
        context = {"user_id": "alice", "operation_id": "moved-instance"}
        assert (await _tool().mini_app_run(args, context))["success"] is True

        with world.Session() as peer:
            peer.get(User, "alice").workspace_id = "ws-a-other"
            peer.get(Canvas, canvas_id).workspace_id = "ws-a-other"
            peer.commit()

        duplicate = await _tool().mini_app_run(args, context)
        assert duplicate["error_code"] == "MINI_APP_OPERATION_RECONCILIATION_REQUIRED"
        assert len(world.runtime.calls) == 1

        fresh = await _tool().mini_app_run(args, {**context, "operation_id": "new-intent"})
        assert fresh["success"] is True, fresh
        assert len(world.runtime.calls) == 2

    @pytest.mark.asyncio
    @pytest.mark.parametrize("commit_fault", [None, "before", "after"])
    @pytest.mark.parametrize("effects", ["state", "records", "assets_and_records"])
    async def test_local_replay_reads_exact_original_commit(self, world, monkeypatch, commit_fault, effects):
        with_assets = effects == "assets_and_records"
        with_records = effects != "state"
        from core.models import TaskOperationRecord
        from core.oracle import validate
        from core.oracle.request_expectations import build_request_expectations

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        execute = world.runtime.execute_python

        async def state_only(*args, **kwargs):
            result = await execute(*args, **kwargs)
            if not with_assets:
                result.metadata["state_envelope"].pop("storage_ops")
            if not with_records:
                result.metadata["state_envelope"].pop("record_ops")
            return result

        monkeypatch.setattr(world.runtime, "execute_python", state_only)
        request = {"canvas_id": canvas_id}
        context = {"user_id": "alice", "operation_id": "state-only"}
        loss_injected = False
        if commit_fault:
            @event.listens_for(world.Session, "before_commit")
            def detect_terminal_receipt(db):
                nonlocal loss_injected
                if not loss_injected and db.query(TaskOperationRecord).filter_by(
                    operation_id="state-only", status="succeeded",
                ).first() is not None:
                    if commit_fault == "before":
                        loss_injected = True
                        raise RuntimeError("injected failure before state and receipt commit")
                    db.info["lose_response"] = True

            @event.listens_for(world.Session, "after_commit")
            def lose_committed_response(db):
                nonlocal loss_injected
                if db.info.pop("lose_response", False):
                    loss_injected = True
                    raise RuntimeError("injected loss after state and receipt commit")

        first = await _tool().mini_app_run(request, context)
        assert first["success"] is (commit_fault is None)
        if commit_fault:
            assert first["error_code"] == "MINI_APP_STATE_EFFECT_UNKNOWN"

        replay = await _tool().mini_app_run(request, context)
        if commit_fault == "before":
            assert replay["error_code"] == "MINI_APP_OPERATION_RECONCILIATION_REQUIRED"
            assert world.state(canvas_id).version == 1
            assert world.counts(canvas_id)["records"] == 0
            assert world.counts(canvas_id)["assets"] == 0
            assert len(world.runtime.calls) == 1
            world.broadcast_state.assert_not_awaited()
            with world.Session() as db:
                claim = db.query(TaskOperationRecord).filter_by(operation_id="state-only").one()
                assert claim.status == "claimed"
                assert claim.result_json is None
            return

        assert replay["success"] is True
        assert replay["replayed"] is True
        assert replay["version"] == 2
        assert replay["state"] == {"n": 1}
        assert replay["operation_id"] == "state-only"
        if with_assets:
            assert replay["op_results"][0]["ok"] is True
            assert world.counts(canvas_id)["assets"] == 1
        if with_records:
            assert replay["record_results"][0]["ok"] is True
            assert world.counts(canvas_id)["records"] == 1
        expected = build_request_expectations(
            "mini_app_run", request, operation_id="state-only",
            tenant_id="tenant-a", workspace_id="ws-a", actor_id="alice",
        )
        reported = {**replay, **expected}
        verified = await validate("mini_app_run", reported)
        assert verified.verified, verified.evidence
        assert (await validate("mini_app_run", expected)).verified
        for mismatch in (
            {"_oracle_expected_request_sha256": "0" * 64},
            {"state": {"n": 99}},
            {"version": 99},
        ):
            assert not (await validate("mini_app_run", {**reported, **mismatch})).verified

        with world.Session() as peer:
            if with_records:
                peer.query(CanvasRecord).filter_by(canvas_id=canvas_id).one().data = {"n": 80}
            else:
                peer.query(CanvasState).filter_by(canvas_id=canvas_id).one().state = {"n": 80}
            peer.commit()
        mismatch = await _tool().mini_app_run(request, context)
        assert mismatch["error_code"] == "MINI_APP_OPERATION_RECONCILIATION_REQUIRED"
        assert not (await validate("mini_app_run", expected)).verified
        assert len(world.runtime.calls) == 1
        assert world.broadcast_state.await_count == (0 if commit_fault else 1)

    @pytest.mark.parametrize("with_asset", [False, True])
    def test_process_exit_after_local_commit_recovers_in_fresh_process(self, world, with_asset):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        child = r'''
import asyncio
import json
import os
import socket
import subprocess
import sys
from types import SimpleNamespace

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

original_connect = socket.socket.connect
def forbid_network(sock, address):
    if sock.family in (socket.AF_INET, socket.AF_INET6):
        raise AssertionError("Process recovery test attempted network I/O")
    return original_connect(sock, address)
socket.socket.connect = forbid_network

from core import database, mini_app_service
from core.models import TaskOperationRecord
from tools.mini_app_tool import mini_app_run

phase, canvas_id, with_asset = sys.argv[1:]
engine = create_engine(os.environ["DATABASE_URL"])
sessions = sessionmaker(bind=engine, expire_on_commit=False)
database.get_db_session = sessions

class Guest:
    async def execute_python(self, *args, **kwargs):
        assert phase == "commit", "Another worker entered the guest"
        peer = subprocess.run(
            [sys.executable, __file__, "overlap", canvas_id, with_asset],
            capture_output=True, text=True, timeout=45,
        )
        assert peer.returncode == 0, peer.stderr[-3000:]
        line = next(line for line in peer.stdout.splitlines() if line.startswith("MINI_APP_PROCESS "))
        result = json.loads(line.removeprefix("MINI_APP_PROCESS "))
        assert result["error_code"] == "MINI_APP_OPERATION_RECONCILIATION_REQUIRED", result
        print("MINI_APP_OVERLAP_REFUSED", flush=True)
        return SimpleNamespace(
            stdout="", stderr="", exit_code=0,
            metadata={"state_envelope": {
                "state": {"n": 7},
                "record_ops": [{"op": "append", "series": "runs", "data": {"n": 7}}],
                "storage_ops": [{"op": "put", "key": "run.txt", "data": "restart proof"}]
                if with_asset == "yes" else [],
            }},
        )

mini_app_service.get_miniapp_runtime = Guest
if phase == "commit":
    @event.listens_for(sessions, "before_commit")
    def observe_final_receipt(db):
        db.info["terminal"] = db.query(TaskOperationRecord).filter_by(
            operation_id="process-recovery", status="succeeded",
        ).first() is not None

    @event.listens_for(sessions, "after_commit")
    def drop_response(db):
        if db.info.get("terminal"):
            os._exit(73)

result = asyncio.run(mini_app_run(
    {"canvas_id": canvas_id}, {"user_id": "alice", "operation_id": "process-recovery"},
))
print("MINI_APP_PROCESS " + json.dumps(result), flush=True)
'''
        scratch = world.tmp_path
        child_path = scratch / "operation_worker.py"
        child_path.write_text(child, encoding="utf-8")
        env = {key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR") if key in os.environ}
        env.update(
            TESTING="1", PYTHONDONTWRITEBYTECODE="1",
            PYTHONPATH=str(Path(__file__).resolve().parents[1]),
            DATABASE_URL=f"sqlite:///{scratch / 'miniapp_authority.db'}",
            ATOM_DATA_DIR=str(scratch / "data"),
            MINIAPP_ROOTFS_DIR=str(scratch / "rootfs"),
            MINIAPP_STORAGE_LOCAL_ROOT=str(scratch / "storage"),
        )
        asset_arg = "yes" if with_asset else "no"
        first = subprocess.run(
            [sys.executable, str(child_path), "commit", canvas_id, asset_arg],
            cwd=scratch, env=env, capture_output=True, text=True, timeout=90,
        )
        assert first.returncode == 73, first.stderr[-3000:]
        assert "MINI_APP_PROCESS " not in first.stdout
        assert first.stdout.count("MINI_APP_OVERLAP_REFUSED") == 1

        second = subprocess.run(
            [sys.executable, str(child_path), "replay", canvas_id, asset_arg],
            cwd=scratch, env=env, capture_output=True, text=True, timeout=90,
        )
        assert second.returncode == 0, second.stderr[-3000:]
        line = next(line for line in second.stdout.splitlines() if line.startswith("MINI_APP_PROCESS "))
        replay = json.loads(line.removeprefix("MINI_APP_PROCESS "))
        assert replay["success"] is True and replay["replayed"] is True, replay
        assert replay["state"] == {"n": 7} and replay["version"] == 2
        assert replay["record_results"][0]["ok"] is True
        assert world.counts(canvas_id)["records"] == 1
        if with_asset:
            from core.mini_app_storage import get_mini_app_storage

            assert replay["op_results"][0]["ok"] is True
            with world.Session() as db:
                asset = db.query(MiniAppAsset).filter_by(canvas_id=canvas_id, key="run.txt").one()
                assert get_mini_app_storage("tenant-a", canvas_id).retrieve(asset.storage_key) == b"restart proof"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("guest_finishes", [True, False])
    async def test_run_claim_survives_overlap_and_transport_loss(self, world, monkeypatch, guest_finishes):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        args = {"canvas_id": canvas_id}
        context = {"user_id": "alice", "operation_id": "overlap"}
        entered = asyncio.Event()
        resume = asyncio.Event()
        execute = world.runtime.execute_python

        async def wait_in_guest(*args, **kwargs):
            entered.set()
            await resume.wait()
            if not guest_finishes:
                raise RuntimeError("injected transport loss")
            return await execute(*args, **kwargs)

        guest_dispatch = AsyncMock(side_effect=wait_in_guest)
        monkeypatch.setattr(world.runtime, "execute_python", guest_dispatch)
        task = asyncio.create_task(_tool().mini_app_run(args, context))
        try:
            await asyncio.wait_for(entered.wait(), timeout=10)
            during = await asyncio.wait_for(_tool().mini_app_run(args, context), timeout=10)
            assert during["error_code"] == "MINI_APP_OPERATION_RECONCILIATION_REQUIRED"
        finally:
            resume.set()
            original = await asyncio.wait_for(task, timeout=10)

        assert original["success"] is guest_finishes
        after = await _tool().mini_app_run(args, context)
        if guest_finishes:
            assert after["success"] is True and after["replayed"] is True
        else:
            assert after["error_code"] == "MINI_APP_OPERATION_RECONCILIATION_REQUIRED"
        guest_dispatch.assert_awaited_once()
        assert world.state(canvas_id).version == (2 if guest_finishes else 1)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("peer_version", [1, 7])
    async def test_stale_guest_preserves_peer_state_before_local_effects(
        self, world, monkeypatch, peer_version,
    ):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        original_execute = world.runtime.execute_python

        async def guest(*args, **kwargs):
            result = await original_execute(*args, **kwargs)
            with world.Session() as peer:
                row = peer.query(CanvasState).filter_by(canvas_id=canvas_id).one()
                row.version = peer_version
                row.state = {"n": 20}
                peer.commit()
            return result

        monkeypatch.setattr(world.runtime, "execute_python", guest)
        outcome = await _tool().mini_app_run({"canvas_id": canvas_id}, {"user_id": "alice"})

        assert outcome["success"] is False
        assert outcome["error_code"] == "MINI_APP_STALE_STATE"
        assert outcome["http_status"] == 409
        state = world.state(canvas_id)
        assert (state.version, state.state) == (peer_version, {"n": 20})
        counts = world.counts(canvas_id)
        assert counts["assets"] == counts["records"] == 0
        world.broadcast_state.assert_not_awaited()
        world.broadcast_db.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_peer_state_after_effect_commit_keeps_partial_results(self, world, monkeypatch):
        from core import mini_app_service

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        original_record = mini_app_service._execute_record_op

        def record_then_peer(*args, **kwargs):
            result = original_record(*args, **kwargs)
            assert result["ok"] is True
            with world.Session() as peer:
                row = peer.query(CanvasState).filter_by(canvas_id=canvas_id).one()
                row.version = 7
                row.state = {"n": 20}
                peer.commit()
            return result

        monkeypatch.setattr(mini_app_service, "_execute_record_op", record_then_peer)
        outcome = await _tool().mini_app_run({"canvas_id": canvas_id}, {"user_id": "alice"})

        assert outcome["success"] is False
        assert outcome["error_code"] == "MINI_APP_STALE_STATE"
        assert outcome["op_results"][0]["ok"] is True
        assert outcome["record_results"][0]["ok"] is True
        state = world.state(canvas_id)
        assert (state.version, state.state) == (7, {"n": 20})
        counts = world.counts(canvas_id)
        assert counts["assets"] == counts["records"] == 1
        world.broadcast_state.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("peer_inserts", [False, True])
    async def test_first_state_write_does_not_replace_peer_insert(
        self, world, monkeypatch, peer_inserts,
    ):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        with world.Session() as db:
            db.query(CanvasState).filter_by(canvas_id=canvas_id).delete()
            db.commit()

        if peer_inserts:
            from core import mini_app_service

            original_record = mini_app_service._execute_record_op

            def record_then_peer(*args, **kwargs):
                result = original_record(*args, **kwargs)
                assert result["ok"] is True
                with world.Session() as peer:
                    peer.add(CanvasState(canvas_id=canvas_id, tenant_id="tenant-a",
                                         created_by="alice", version=7, state={"n": 20}))
                    peer.commit()
                return result

            monkeypatch.setattr(mini_app_service, "_execute_record_op", record_then_peer)

        outcome = await _tool().mini_app_run({"canvas_id": canvas_id}, {"user_id": "alice"})
        state = world.state(canvas_id)
        if peer_inserts:
            assert outcome["error_code"] == "MINI_APP_STALE_STATE"
            assert outcome["op_results"][0]["ok"] is True
            assert outcome["record_results"][0]["ok"] is True
            assert (state.version, state.state) == (7, {"n": 20})
            world.broadcast_state.assert_not_awaited()
        else:
            assert outcome["success"] is True
            assert (state.version, state.state) == (1, {"n": 1})
            world.broadcast_state.assert_awaited_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("committed_effect", ["storage", "record"])
    async def test_revocation_after_local_commit_refuses_later_writes(
        self, world, monkeypatch, committed_effect,
    ):
        from core import mini_app_service

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        handler = f"_execute_{committed_effect}_op"
        original_handler = getattr(mini_app_service, handler)

        def commit_then_revoke(*args, **kwargs):
            result = original_handler(*args, **kwargs)
            assert result["ok"] is True
            with world.Session() as peer:
                peer.get(User, "alice").is_active = False
                peer.commit()
            return result

        monkeypatch.setattr(mini_app_service, handler, commit_then_revoke)
        outcome = await _tool().mini_app_run({"canvas_id": canvas_id}, {"user_id": "alice"})

        assert outcome["success"] is False, outcome
        assert outcome["error_code"] == "CANVAS_ACTOR_REFUSED"
        assert outcome["op_results"][0]["ok"] is True
        if committed_effect == "record":
            assert outcome["record_results"][0]["ok"] is True
        else:
            assert outcome["record_results"] == []
        assert world.counts(canvas_id)["records"] == (committed_effect == "record")
        assert world.state(canvas_id).version == 1
        world.broadcast_state.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("commit_event", ["before_commit", "after_commit"])
    @pytest.mark.parametrize("effect", ["storage", "record", "state"])
    async def test_commit_failure_stops_later_effects(self, world, commit_event, effect):
        from core.mini_app_storage import get_mini_app_storage

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")

        @event.listens_for(world.Session, "before_commit")
        def mark_effect_commit(db):
            writes_record = any(isinstance(row, CanvasRecord) for row in db.new)
            if effect == "storage":
                is_target = any(isinstance(row, MiniAppAsset) for row in db.new)
            elif effect == "record":
                is_target = writes_record
            else:
                is_target = db.info.get("record_commit_done", False)
                if writes_record:
                    db.info["record_commit_done"] = True
            if is_target:
                if commit_event == "before_commit":
                    raise RuntimeError("injected effect commit failure")
                db.info["effect_commit"] = True

        @event.listens_for(world.Session, "after_commit")
        def fail_after_effect_commit(db):
            if db.info.pop("effect_commit", False):
                raise RuntimeError("injected effect response loss")

        result = await _tool().mini_app_run({"canvas_id": canvas_id}, {"user_id": "alice"})

        assert result["success"] is False
        assert result["error_code"] == f"MINI_APP_{effect.upper()}_EFFECT_UNKNOWN"
        assert result["effect"] == "unknown"
        if effect == "state":
            assert result["op_results"][0]["ok"] is True
            assert result["record_results"][0]["ok"] is True
        else:
            outcomes = result["op_results"] if effect == "storage" else result["record_results"]
            assert len(outcomes) == 1
            assert outcomes[0]["ok"] is False
            assert outcomes[0]["effect"] == "unknown"
        storage = get_mini_app_storage("tenant-a", canvas_id)
        generation, = storage.list_keys()
        assert storage.retrieve(generation) == b"hello"
        counts = world.counts(canvas_id)
        assert counts["assets"] == (effect != "storage" or commit_event == "after_commit")
        assert counts["records"] == (effect == "state" or (effect == "record" and commit_event == "after_commit"))
        assert world.state(canvas_id).version == (2 if effect == "state" and commit_event == "after_commit" else 1)
        assert len(world.runtime.calls) == 1
        world.broadcast_state.assert_not_awaited()
        world.broadcast_db.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("commit_event", ["before_commit", "after_commit"])
    async def test_asset_upload_returns_unknown_after_commit_failure(self, world, commit_event):
        from io import BytesIO

        from api.mini_app_routes import download_instance_asset, upload_instance_asset
        from core.mini_app_storage import get_mini_app_storage
        from fastapi import HTTPException, UploadFile

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")

        @event.listens_for(world.Session, "before_commit")
        def mark_upload(db):
            if any(isinstance(row, MiniAppAsset) for row in db.new):
                if commit_event == "before_commit":
                    raise RuntimeError("injected upload metadata failure")
                db.info["upload_committed"] = True

        @event.listens_for(world.Session, "after_commit")
        def drop_upload_response(db):
            if db.info.pop("upload_committed", False):
                raise RuntimeError("injected loss after upload commit")

        with world.Session() as db, pytest.raises(HTTPException) as exc:
            await upload_instance_asset(
                canvas_id, "report.txt", UploadFile(file=BytesIO(b"report")), db.get(User, "alice"), db,
            )
        assert exc.value.status_code == 503
        assert exc.value.detail["code"] == "MINI_APP_STORAGE_EFFECT_UNKNOWN"
        assert exc.value.detail["effect"] == "unknown"
        storage = get_mini_app_storage("tenant-a", canvas_id)
        generation, = storage.list_keys()
        assert storage.retrieve(generation) == b"report"

        with world.Session() as db:
            actor = db.get(User, "alice")
            if commit_event == "before_commit":
                assert world.counts(canvas_id)["assets"] == 0
                with pytest.raises(HTTPException) as missing:
                    await download_instance_asset(canvas_id, "report.txt", actor, db)
                assert missing.value.status_code == 404
            else:
                assert world.counts(canvas_id)["assets"] == 1
                response = await download_instance_asset(canvas_id, "report.txt", actor, db)
                assert response.body == b"report"

    @pytest.mark.asyncio
    async def test_failed_overwrite_keeps_previous_generation_readable(self, world):
        from io import BytesIO

        from api.mini_app_routes import download_instance_asset, upload_instance_asset
        from fastapi import HTTPException, UploadFile

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")

        async def upload(data):
            with world.Session() as db:
                return await upload_instance_asset(
                    canvas_id, "report.txt", UploadFile(file=BytesIO(data)), db.get(User, "alice"), db,
                )

        await upload(b"old")
        with world.Session() as db:
            previous_key = db.query(MiniAppAsset).filter_by(canvas_id=canvas_id).one().storage_key

        @event.listens_for(world.Session, "before_commit")
        def fail_pointer_commit(db):
            if any(isinstance(row, MiniAppAsset) for row in db.dirty):
                raise RuntimeError("injected failure before publishing the new generation")

        with pytest.raises(HTTPException) as exc:
            await upload(b"new")
        assert exc.value.status_code == 503
        with world.Session() as db:
            asset = db.query(MiniAppAsset).filter_by(canvas_id=canvas_id).one()
            assert asset.storage_key == previous_key
            response = await download_instance_asset(canvas_id, "report.txt", db.get(User, "alice"), db)
            assert response.body == b"old"
            from core.mini_app_service import _inject_assets

            assert _inject_assets(
                {"assets": ["report.txt"]}, "tenant-a", canvas_id, db=db,
            ) == {"report.txt": "old"}

    @pytest.mark.asyncio
    async def test_download_requires_published_asset_metadata(self, world):
        from api.mini_app_routes import download_instance_asset
        from core.mini_app_service import _execute_storage_op, _inject_assets
        from core.mini_app_storage import get_mini_app_storage
        from fastapi import HTTPException

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        storage = get_mini_app_storage("tenant-a", canvas_id)
        uri = storage.store("orphan.txt", b"pending")
        with world.Session() as db, pytest.raises(HTTPException) as exc:
            await download_instance_asset(canvas_id, "orphan.txt", db.get(User, "alice"), db)
        assert exc.value.status_code == 404

        with world.Session() as db:
            canvas = db.get(Canvas, canvas_id)
            app = db.get(MiniApp, app_id)
            manifest = {"assets": ["orphan.txt"]}
            read_op = {"op": "get", "key": "orphan.txt"}
            assert _inject_assets(manifest, "tenant-a", canvas_id, db=db) == {}
            assert _execute_storage_op(read_op, storage, db, canvas, app)["error"] == "not_found"

            db.add(MiniAppAsset(
                canvas_id=canvas_id, tenant_id="tenant-a", key="orphan.txt",
                uri=uri, size=7, content_type="text/plain", created_by="alice",
            ))
            db.commit()
            result = await download_instance_asset(canvas_id, "orphan.txt", db.get(User, "alice"), db)
            assert result.body == b"pending"
            assert result.media_type == "text/plain"
            assert _inject_assets(manifest, "tenant-a", canvas_id, db=db) == {"orphan.txt": "pending"}
            assert _execute_storage_op(read_op, storage, db, canvas, app)["data"] == "cGVuZGluZw=="

            row = db.query(MiniAppAsset).filter_by(canvas_id=canvas_id).one()
            row.storage_key = ".atom-miniapp-generations/invalid"
            db.commit()
            with pytest.raises(HTTPException) as corrupt:
                await download_instance_asset(canvas_id, "orphan.txt", db.get(User, "alice"), db)
            assert corrupt.value.status_code == 503
            assert _inject_assets(manifest, "tenant-a", canvas_id, db=db) == {}
            assert _execute_storage_op(read_op, storage, db, canvas, app)["error"] == "failed"
            assert storage.retrieve("orphan.txt") == b"pending"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("entry_point", ["guest", "route"])
    @pytest.mark.parametrize("asset_kind", ["unpublished", "legacy", "generation"])
    async def test_delete_requires_published_asset(self, world, entry_point, asset_kind):
        from io import BytesIO

        from api.mini_app_routes import (
            delete_instance_asset,
            download_instance_asset,
            upload_instance_asset,
        )
        from core.mini_app_service import _execute_storage_op
        from core.mini_app_storage import get_mini_app_storage
        from fastapi import HTTPException, UploadFile

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(
            app_id=app_id, installer="alice", tenant_id="tenant-a", workspace_id="ws-a",
        )
        storage = get_mini_app_storage("tenant-a", canvas_id)
        key = "asset.txt"
        data = b"retained bytes"
        published = asset_kind != "unpublished"

        with world.Session() as db:
            actor = db.get(User, "alice")
            if asset_kind == "generation":
                await upload_instance_asset(canvas_id, key, UploadFile(file=BytesIO(data)), actor, db)
                physical_key = db.query(MiniAppAsset).filter_by(canvas_id=canvas_id).one().storage_key
                assert physical_key != key
                assert (await download_instance_asset(canvas_id, key, actor, db)).body == data
            else:
                physical_key = key
                uri = storage.store(key, data)
                if asset_kind == "legacy":
                    db.add(MiniAppAsset(
                        canvas_id=canvas_id, tenant_id="tenant-a", key=key,
                        uri=uri, size=len(data), created_by="alice",
                    ))
                    db.commit()
                    assert (await download_instance_asset(canvas_id, key, actor, db)).body == data

            if entry_point == "route":
                outcome = await delete_instance_asset(canvas_id, key, actor, db)
                assert outcome["deleted"] is published
            else:
                outcome = _execute_storage_op(
                    {"op": "delete", "key": key}, storage, db,
                    db.get(Canvas, canvas_id), db.get(MiniApp, app_id),
                )
                assert outcome["ok"] is published
                if not published:
                    assert outcome["error"] == "not_found"

            with pytest.raises(HTTPException) as missing:
                await download_instance_asset(canvas_id, key, actor, db)
            assert missing.value.status_code == 404
            assert storage.retrieve(physical_key) == data
            assert db.query(MiniAppAsset).filter_by(canvas_id=canvas_id).count() == 0

    @pytest.mark.asyncio
    @pytest.mark.parametrize("entry_point", ["guest", "route"])
    @pytest.mark.parametrize("committed", [False, True])
    async def test_unconfirmed_legacy_asset_delete_preserves_bytes(
        self, world, monkeypatch, entry_point, committed
    ):
        from api import mini_app_routes
        from core import mini_app_storage
        from fastapi import HTTPException
        from sqlalchemy.exc import SQLAlchemyError

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(
            app_id=app_id, installer="alice", tenant_id="tenant-a", workspace_id="ws-a",
        )
        storage = mini_app_storage.get_mini_app_storage("tenant-a", canvas_id)
        key = "run.txt"
        data = b"legacy content"
        uri = storage.store(key, data)
        with world.Session() as db:
            db.add(MiniAppAsset(
                canvas_id=canvas_id, tenant_id="tenant-a", key=key,
                uri=uri, size=len(data), created_by="alice",
            ))
            db.commit()

        original_commit = world.Session.class_.commit

        def unconfirmed_commit(db):
            if not any(isinstance(row, MiniAppAsset) for row in db.deleted):
                return original_commit(db)
            if committed:
                original_commit(db)
            raise SQLAlchemyError("controlled asset commit failure")

        monkeypatch.setattr(world.Session.class_, "commit", unconfirmed_commit)
        if entry_point == "guest":
            execute = world.runtime.execute_python

            async def delete_asset(*args, **kwargs):
                response = await execute(*args, **kwargs)
                response.metadata["state_envelope"]["storage_ops"] = [{"op": "delete", "key": key}]
                return response

            monkeypatch.setattr(world.runtime, "execute_python", delete_asset)
            result = await _tool().mini_app_run({"canvas_id": canvas_id}, {"user_id": "alice"})
            assert result["success"] is False
            assert result["error_code"] == "MINI_APP_STORAGE_EFFECT_UNKNOWN"
            assert result["op_results"][0]["effect"] == "unknown"
        else:
            with world.Session() as db, pytest.raises(HTTPException) as exc:
                await mini_app_routes.delete_instance_asset(canvas_id, key, db.get(User, "alice"), db)
            assert exc.value.status_code == 503
            assert exc.value.detail["code"] == "MINI_APP_STORAGE_EFFECT_UNKNOWN"
            assert exc.value.detail["effect"] == "unknown"

        assert storage.retrieve(key) == data
        with world.Session() as db:
            actor = db.get(User, "alice")
            if committed:
                with pytest.raises(HTTPException) as missing:
                    await mini_app_routes.download_instance_asset(canvas_id, key, actor, db)
                assert missing.value.status_code == 404
            else:
                response = await mini_app_routes.download_instance_asset(canvas_id, key, actor, db)
                assert response.body == data
        assert world.counts(canvas_id)["assets"] == (0 if committed else 1)
        assert world.counts(canvas_id)["records"] == 0
        assert world.state(canvas_id).version == 1
        world.broadcast_state.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_peer_state_after_asset_commit_refuses_record_write(self, world, monkeypatch):
        from core import mini_app_service
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice", tenant_id="tenant-a", workspace_id="ws-a")
        original_asset = mini_app_service._execute_storage_op

        def asset_then_update(*args, **kwargs):
            result = original_asset(*args, **kwargs)
            assert result["ok"] is True
            with world.Session() as peer:
                row = peer.query(CanvasState).filter_by(canvas_id=canvas_id).one()
                row.version, row.state = 7, {"n": 20}
                peer.commit()
            return result

        monkeypatch.setattr(mini_app_service, "_execute_storage_op", asset_then_update)
        outcome = await _tool().mini_app_run({"canvas_id": canvas_id}, {"user_id": "alice"})
        assert outcome["success"] is False, outcome
        assert outcome["error_code"] == "MINI_APP_STALE_STATE"
        assert outcome["op_results"][0]["ok"] is True
        assert outcome["record_results"] == []
        state = world.state(canvas_id)
        assert (state.version, state.state) == (7, {"n": 20})
        assert world.counts(canvas_id)["records"] == 0
        world.broadcast_state.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_installer_runs_copy_of_foreign_authored_app(self, world):
        """Installed-copy owner wins even though MiniApp.created_by differs."""
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        world.actor("bob", tenant_id="tenant-b", workspace_id="ws-b")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a", status="published")
        instance = world.instance(app_id=app_id, installer="bob",
                                  tenant_id="tenant-b", workspace_id="ws-b")

        result = await _tool().mini_app_run(
            {"canvas_id": instance, "inputs": {}}, {"user_id": "bob"})

        assert result["success"] is True, result
        assert len(world.runtime.calls) == 1
        row = world.state(instance)
        assert row.created_by == "bob"
        assert row.version == 2
        with world.Session() as db:
            assert db.query(MiniApp).filter(
                MiniApp.id == app_id).one().created_by == "alice"

    @pytest.mark.asyncio
    async def test_coeditor_authorship_still_authorizes(self, world):
        """Existing rule: historical (non-event) audit authorship is an owner."""
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        world.actor("dana", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        with world.Session() as db:
            db.add(CanvasAudit(
                id=str(uuid.uuid4()), canvas_id=instance,
                tenant_id="tenant-a", user_id="dana",
                canvas_type="mini_app", action_type="update",
                details_json={"title": "Counter"},
            ))
            db.commit()

        result = await _tool().mini_app_run(
            {"canvas_id": instance, "inputs": {}}, {"user_id": "dana"})

        assert result["success"] is True, result
        assert len(world.runtime.calls) == 1

    @pytest.mark.asyncio
    async def test_acquired_runtime_failure_reports_generic_run_failure(
        self, world, monkeypatch,
    ):
        """A post-acquisition RuntimeError is a run failure, not host setup.

        The runtime is successfully acquired and the guest is dispatched, then
        execution raises. The response must use the sanitized generic failure
        (never the pre-dispatch setup refusal), expose no exception text, and
        leave all durable state untouched.
        """
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        before = world.state(canvas_id)
        dispatched = False

        async def fail_after_acquisition(*args, **kwargs):
            nonlocal dispatched
            dispatched = True
            raise RuntimeError("SECRET host path /tmp/private-runtime-detail")

        monkeypatch.setattr(world.runtime, "execute_python", fail_after_acquisition)
        result = await _tool().mini_app_run(
            {"canvas_id": canvas_id, "inputs": {}}, {"user_id": "alice"})

        assert dispatched is True, "runtime acquisition did not reach the guest"
        assert result["success"] is False
        assert result["error"] == "Mini-app run failed"
        assert "reason" not in result
        assert "runtime unavailable" not in result["error"].lower()
        assert "setup" not in result["error"].lower()
        assert "SECRET" not in result["error"]
        after = world.state(canvas_id)
        assert (after.version, after.state) == (before.version, before.state)
        counts = world.counts(canvas_id)
        assert counts["assets"] == counts["records"] == 0
        assert counts["audits"] == 1
        world.broadcast_state.assert_not_awaited()
        world.broadcast_db.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_runtime_acquisition_refusal_keeps_setup_guidance(
        self, world, monkeypatch,
    ):
        """The distinct pre-dispatch refusal keeps its exact copy + typed reason."""
        from core import mini_app_service
        from core.mini_app_service import RUNTIME_UNAVAILABLE_REASON

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        before = world.state(canvas_id)

        def refuse_acquisition():
            raise RuntimeError("SECRET host path /tmp/private-runtime-detail")

        monkeypatch.setattr(
            mini_app_service, "get_miniapp_runtime", refuse_acquisition)
        result = await _tool().mini_app_run(
            {"canvas_id": canvas_id, "inputs": {}}, {"user_id": "alice"})

        assert result["success"] is False
        assert result["error"] == (
            "Mini-app runtime unavailable on this host. Probe "
            "mini_app_status for the reason; host setup: "
            "docs/deployment/FIRECRACKER_HOST_SETUP.md"
        )
        assert result["reason"] == RUNTIME_UNAVAILABLE_REASON
        assert world.runtime.calls == []
        after = world.state(canvas_id)
        assert (after.version, after.state) == (before.version, before.state)
        world.broadcast_state.assert_not_awaited()
        world.broadcast_db.assert_not_awaited()


# ---------------------------------------------------------------------------
# dev-run (dry) + acceptance-test call paths
# ---------------------------------------------------------------------------
class TestDryRunAndAcceptancePaths:
    @pytest.mark.asyncio
    async def test_dev_run_owner_dry_runs_without_effect(self, world):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, blueprint = world.app(author="alice", tenant_id="tenant-a",
                                      workspace_id="ws-a")
        before = world.counts(blueprint)

        result = await _tool().mini_app_dev_run(
            {"app_id": app_id, "inputs": {}}, {"user_id": "alice"})

        assert result["success"] is True, result
        assert result["state"] == {"n": 1}
        assert len(world.runtime.calls) == 1
        assert result["op_results"][0]["proposed"] is True
        # Dry-run commits/proposes nothing and never broadcasts.
        world.broadcast_state.assert_not_awaited()
        world.broadcast_db.assert_not_awaited()
        assert world.counts(blueprint) == before

    @pytest.mark.asyncio
    async def test_dev_run_foreign_app_denied_before_runtime(self, world):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        world.actor("bob", tenant_id="tenant-b", workspace_id="ws-b")
        app_id, blueprint = world.app(author="alice", tenant_id="tenant-a",
                                      workspace_id="ws-a")
        before = world.counts(blueprint)

        result = await _tool().mini_app_dev_run(
            {"app_id": app_id, "inputs": {}}, {"user_id": "bob"})

        assert result["success"] is False
        assert "owner" in result["error"].lower()
        assert world.runtime.calls == []
        assert world.counts(blueprint) == before

    @pytest.mark.asyncio
    async def test_acceptance_run_tests_owner_grades_dry(self, world):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, blueprint = world.app(
            author="alice", tenant_id="tenant-a", workspace_id="ws-a",
            manifest={
                "declared_scopes": ["*"], "skills": [], "mcp_servers": [],
                "integrations": [], "entrypoint": "logic", "dependencies": [],
                "base_image": "python:3.11-slim", "assets": [],
                "storage": {"enabled": True, "backend": "local"},
                "db": {"enabled": True}, "data_sources": [],
                "initial_state": {},
                "tests": [
                    {"name": "increments", "inputs": {},
                     "initial_state": {"n": 0}, "expect_state": {"n": 1}},
                ],
            })
        before = world.counts(blueprint)

        result = await _tool().mini_app_run_tests(
            {"app_id": app_id}, {"user_id": "alice"})

        assert result["success"] is True, result
        assert result["total"] == 1 and result["passed"] == 1
        assert len(world.runtime.calls) == 1
        world.broadcast_state.assert_not_awaited()
        assert world.counts(blueprint) == before

    @pytest.mark.asyncio
    async def test_acceptance_path_denies_foreign_actor_without_runtime(self, world):
        """Service-level acceptance denial: every case fails closed, no VM."""
        from core.mini_app_service import run_tests

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        world.actor("bob", tenant_id="tenant-b", workspace_id="ws-b")
        app_id, blueprint = world.app(author="alice", tenant_id="tenant-a",
                                      workspace_id="ws-a")
        before_audits = world.counts(blueprint)["audits"]

        report = await run_tests(
            app_id, blueprint,
            [{"name": "case", "initial_state": {"n": 0},
              "expect_state": {"n": 1}}],
            viewer=SimpleNamespace(id="bob", tenant_id="tenant-b",
                                   workspace_id="ws-b"),
        )

        assert report["passed"] == 0
        assert report["total"] == 1
        assert report["results"][0]["passed"] is False
        assert "not found" in report["results"][0]["error"].lower()
        assert_no_effects(world, blueprint, before_audits=before_audits)


# ---------------------------------------------------------------------------
# In-run external dispatch: the pre-run grant is not reused
# ---------------------------------------------------------------------------
class MutatingRuntime:
    """Runs one guest, mutates authority mid-run, then fires one callback."""

    def __init__(self, world, mutate, *, service="notion"):
        self.world = world
        self.mutate = mutate
        self.service = service
        self.calls = 0
        self.callback_result = None

    async def execute_python(self, code, *, policy=None, inputs=None, cwd=None,
                             image=None, callback_handler=None, **kwargs):
        self.calls += 1
        self.mutate()
        self.callback_result = await callback_handler({
            "kind": "fetch_integration", "service": self.service,
            "action": "search", "params": {"q": "x"},
        })
        state = dict((inputs or {}).get("state") or {})
        state["n"] = int(state.get("n", 0)) + 1
        return SimpleNamespace(
            success=True, stdout="", stderr="", exit_code=0, truncated=False,
            metadata={"state_envelope": {
                "state": state,
                "storage_ops": [],
                "record_ops": [],
            }},
        )


def _deactivate(world, user_id):
    def mutate():
        with world.Session() as db:
            db.query(User).filter(User.id == user_id).one().is_active = False
            db.commit()
    return mutate


def _move_workspace(world, canvas_id, workspace_id):
    def mutate():
        with world.Session() as db:
            db.query(Canvas).filter(Canvas.id == canvas_id).one().workspace_id = workspace_id
            db.commit()
    return mutate


def _dispatch_spies(monkeypatch):
    from core import mini_app_integration_dispatch as dispatch_mod

    resolve = AsyncMock(return_value=("native", None, None))
    dispatch = AsyncMock(return_value={"ok": True, "data": {"v": 1},
                                       "backend": "native"})
    monkeypatch.setattr(dispatch_mod, "resolve_backend", resolve)
    monkeypatch.setattr(dispatch_mod, "dispatch", dispatch)
    return resolve, dispatch


class TestCompoundRunReconciliation:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("effect", ["storage", "callback"])
    async def test_state_match_does_not_certify_unattributed_effect(self, world, monkeypatch, effect):
        from core.mini_app_storage import get_mini_app_storage
        from core.oracle import validate
        from core.oracle.request_expectations import build_request_expectations

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        canvas_id = world.instance(app_id=app_id, installer="alice",
                                   tenant_id="tenant-a", workspace_id="ws-a")
        if effect == "callback":
            from core import mini_app_service

            _, dispatch = _dispatch_spies(monkeypatch)
            monkeypatch.setattr(mini_app_service, "resolve_effective_scopes", lambda *a, **k: ("*",))
            world.runtime = MutatingRuntime(world, lambda: None)

        args = {"canvas_id": canvas_id}
        ctx = {"user_id": "alice", "operation_id": "unattributed"}
        original = await _tool().mini_app_run(args, ctx)
        if effect == "callback":
            assert original["success"] is False
            assert original["action_result"] == "uncertain"
            assert original["error_code"] == "MINI_APP_OPERATION_RECONCILIATION_REQUIRED"
        else:
            assert original["success"] is True, original
        expected = build_request_expectations(
            "mini_app_run", args, operation_id="unattributed", tenant_id="tenant-a",
            workspace_id="ws-a", actor_id="alice",
        )
        if effect == "storage":
            assert (await validate("mini_app_run", {**original, **expected})).verified
            replay = await _tool().mini_app_run(args, ctx)
            assert replay["success"] and replay["replayed"]
            assert replay["op_results"] == original["op_results"]
            storage = get_mini_app_storage("tenant-a", canvas_id)
            generation, = storage.list_keys()
            assert storage.retrieve(generation) == b"hello"
            from io import BytesIO
            from fastapi import UploadFile
            from api.mini_app_routes import upload_instance_asset

            with world.Session() as db:
                await upload_instance_asset(
                    canvas_id, "run.txt", UploadFile(file=BytesIO(b"hello")), db.get(User, "alice"), db,
                )
            with world.Session() as db:
                assert db.query(MiniAppAsset).filter_by(canvas_id=canvas_id).one().storage_key != generation
        else:
            dispatch.assert_awaited_once()

        assert not (await validate("mini_app_run", {**original, **expected})).verified
        retry = await _tool().mini_app_run(args, ctx)
        assert retry["error_code"] == "MINI_APP_OPERATION_RECONCILIATION_REQUIRED"
        assert world.state(canvas_id).version == 2
        if effect == "callback":
            dispatch.assert_awaited_once()
        else:
            assert len(world.runtime.calls) == 1


class TestInRunDispatchReauthorized:
    @pytest.mark.asyncio
    async def test_actor_deactivated_mid_guest_blocks_callback_dispatch(self, world, monkeypatch):
        """A callback fired after the actor was deactivated dispatches nothing.

        The persisting run's write gate then re-claims the stale actor and
        refuses, so the whole run leaves no state/storage/record/broadcast.
        """
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        before = world.state(instance)
        before_counts = world.counts(instance)
        resolve, dispatch = _dispatch_spies(monkeypatch)
        world.runtime = MutatingRuntime(world, _deactivate(world, "alice"))

        result = await run_stateful(
            instance, user_id="alice", persist=True, scopes=("*",))

        assert world.runtime.calls == 1  # one guest execution
        assert world.runtime.callback_result == {
            "ok": False, "error": "authority_denied"}
        resolve.assert_not_awaited()
        dispatch.assert_not_awaited()
        assert result["success"] is False
        # The pre-effect recheck sees the deactivated actor before the write
        # claim; the claim would also have refused (CANVAS_AUTHORITY_CHANGED).
        assert result["error_code"] == "CANVAS_ACTOR_REFUSED"
        world.broadcast_state.assert_not_awaited()
        world.broadcast_db.assert_not_awaited()
        after = world.state(instance)
        assert (after.version, after.state) == (before.version, before.state)
        assert world.counts(instance) == before_counts

    @pytest.mark.asyncio
    async def test_workspace_moved_mid_guest_blocks_callback_dispatch(self, world, monkeypatch):
        """A canvas scope move after the pre-run gate revokes mid-run dispatch."""
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        before = world.state(instance)
        resolve, dispatch = _dispatch_spies(monkeypatch)
        world.runtime = MutatingRuntime(
            world, _move_workspace(world, instance, "ws-a-other"))

        result = await run_stateful(
            instance, user_id="alice", persist=True, scopes=("*",))

        assert world.runtime.callback_result == {
            "ok": False, "error": "authority_denied"}
        assert world.runtime.calls == 1
        resolve.assert_not_awaited()
        dispatch.assert_not_awaited()
        # The post-guest write gate refuses: a fresh scope read sees the moved
        # target (CANVAS_NOT_AUTHORIZED), or — when the run session's
        # pre-guest snapshot is still identity-mapped — the guarded write
        # claim detects the move and matches zero rows (CANVAS_TARGET_CHANGED).
        # Both are the existing fail-closed mechanisms; neither writes.
        assert result["success"] is False
        assert result["error_code"] in {
            "CANVAS_NOT_AUTHORIZED", "CANVAS_TARGET_CHANGED"}
        assert result["http_status"] in (403, 409)
        after = world.state(instance)
        assert (after.version, after.state) == (before.version, before.state)
        assert world.counts(instance)["assets"] == 0
        assert world.counts(instance)["records"] == 0
        world.broadcast_state.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_dry_run_rechecks_callbacks_and_stays_effect_free(self, world, monkeypatch):
        """Dry-run contract: revoked mid-run → callback denied, still no writes."""
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        before = world.state(instance)
        before_counts = world.counts(instance)
        resolve, dispatch = _dispatch_spies(monkeypatch)
        world.runtime = MutatingRuntime(world, _deactivate(world, "alice"))

        result = await run_stateful(
            instance, user_id="alice", persist=False, scopes=("*",))

        assert world.runtime.callback_result == {
            "ok": False, "error": "authority_denied"}
        resolve.assert_not_awaited()
        dispatch.assert_not_awaited()
        # The dry-run itself is proposal-only: nothing committed/broadcast.
        assert result["success"] is True
        assert result["proposed_ops"] == []
        world.broadcast_state.assert_not_awaited()
        world.broadcast_db.assert_not_awaited()
        after = world.state(instance)
        assert (after.version, after.state) == (before.version, before.state)
        assert world.counts(instance) == before_counts

    @pytest.mark.asyncio
    async def test_callback_revoked_during_resolution_does_not_dispatch(self, world, monkeypatch):
        from core import mini_app_integration_dispatch as dispatcher
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a", workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        world.runtime = MutatingRuntime(world, lambda: None)

        async def resolve(service, action):
            with world.Session() as db:
                db.get(User, "alice").is_active = False
                db.commit()
            return "native", None, None

        dispatch = AsyncMock()
        monkeypatch.setattr(dispatcher, "resolve_backend", resolve)
        monkeypatch.setattr(dispatcher, "dispatch", dispatch)
        await run_stateful(instance, user_id="alice", persist=False, scopes=("integrations.notion",))

        assert world.runtime.callback_result == {"ok": False, "error": "authority_denied"}
        dispatch.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_callback_dispatches_while_authority_holds(self, world, monkeypatch):
        """Positive control: the recheck must not block a legitimate dispatch."""
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        from core import mini_app_integration_dispatch as dispatcher

        resolve = AsyncMock(side_effect=[("native", None, None), ("mcp", "unapproved-server", "search")])
        native = AsyncMock(return_value={"ok": True, "data": {"v": 1}, "backend": "native"})
        mcp = AsyncMock()
        monkeypatch.setattr(dispatcher, "resolve_backend", resolve)
        monkeypatch.setattr(dispatcher, "execute_native", native)
        monkeypatch.setattr(dispatcher, "execute_mcp", mcp)
        world.runtime = MutatingRuntime(world, lambda: None)

        result = await run_stateful(
            instance, user_id="alice", persist=False, scopes=("integrations.notion",))

        assert world.runtime.callback_result == {
            "ok": True, "data": {"v": 1}, "backend": "native"}
        resolve.assert_awaited_once()
        native.assert_awaited_once()
        mcp.assert_not_awaited()
        assert result["success"] is True


# ---------------------------------------------------------------------------
# Mid-guest revocation twins (root receipt cases)
# ---------------------------------------------------------------------------
def _tombstone(world, canvas_id, user_id="alice"):
    """Append an honest delete tombstone AFTER the existing audit rows."""
    from datetime import datetime, timedelta, timezone

    def mutate():
        with world.Session() as db:
            db.add(CanvasAudit(
                id=str(uuid.uuid4()), canvas_id=canvas_id,
                tenant_id=world.canvas(canvas_id).tenant_id,
                user_id=user_id, canvas_type="mini_app",
                action_type="delete",
                details_json={"canvas_id": canvas_id},
                created_at=datetime.now(timezone.utc) + timedelta(seconds=30),
            ))
            db.commit()
    return mutate


def _paired_scope_move(world, canvas_id, user_id, tenant_id, workspace_id):
    """Atomically move BOTH the actor and the canvas to a new scope."""
    def mutate():
        with world.Session() as db:
            db.query(User).filter(User.id == user_id).one().tenant_id = tenant_id
            db.query(User).filter(User.id == user_id).one().workspace_id = workspace_id
            db.query(Canvas).filter(Canvas.id == canvas_id).one().tenant_id = tenant_id
            db.query(Canvas).filter(Canvas.id == canvas_id).one().workspace_id = workspace_id
            db.commit()
    return mutate


class TestMidGuestRevocationTwins:
    @pytest.mark.asyncio
    async def test_deleted_canvas_mid_guest_blocks_callback_and_persist(self, world, monkeypatch):
        """require_canvas_active must fire for callbacks AND local persist."""
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        before = world.state(instance)
        before_counts = world.counts(instance)
        resolve, dispatch = _dispatch_spies(monkeypatch)
        world.runtime = MutatingRuntime(
            world, _tombstone(world, instance))

        result = await run_stateful(
            instance, user_id="alice", persist=True, scopes=("*",))

        assert world.runtime.callback_result == {
            "ok": False, "error": "authority_denied"}
        resolve.assert_not_awaited()
        dispatch.assert_not_awaited()
        # Tombstoned target: no local persist, no broadcast, no state change.
        assert result["success"] is False
        assert result["error_code"] == "CANVAS_DELETED"
        assert result["http_status"] == 404
        after = world.state(instance)
        assert (after.version, after.state) == (before.version, before.state)
        assert world.counts(instance)["assets"] == before_counts["assets"]
        assert world.counts(instance)["records"] == before_counts["records"]
        world.broadcast_state.assert_not_awaited()
        world.broadcast_db.assert_not_awaited()
        assert world.runtime.calls == 1  # guest ran; effects were denied

    @pytest.mark.asyncio
    async def test_paired_actor_canvas_scope_move_blocks_callback_and_persist(self, world, monkeypatch):
        """A consistent User+Canvas move still must not use the OLD scope.

        The fresh policy check passes (owner, matching new scope), so only the
        frozen actor/target identity binding catches it.
        """
        from core.canvas_authority import require_active_actor, require_canvas_read
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        before = world.state(instance)
        before_counts = world.counts(instance)
        resolve, dispatch = _dispatch_spies(monkeypatch)
        world.runtime = MutatingRuntime(
            world,
            _paired_scope_move(world, instance, "alice", "tenant-b", "ws-b"),
        )

        result = await run_stateful(
            instance, user_id="alice", persist=True, scopes=("*",))

        # Evidence the fresh policy gate ALONE would have allowed the effect:
        with world.Session() as db:
            fresh_actor = require_active_actor(db, "alice")
            assert fresh_actor["tenant_id"] == "tenant-b"
            require_canvas_read(db, instance, fresh_actor)
        # ... but the frozen dispatch material no longer matches → denied.
        assert world.runtime.callback_result == {
            "ok": False, "error": "authority_denied"}
        resolve.assert_not_awaited()
        dispatch.assert_not_awaited()
        assert result["success"] is False
        assert result["error_code"] == "CANVAS_SCOPE_CHANGED"
        assert result["http_status"] == 409
        after = world.state(instance)
        assert (after.version, after.state) == (before.version, before.state)
        assert world.counts(instance)["assets"] == before_counts["assets"]
        assert world.counts(instance)["records"] == before_counts["records"]
        world.broadcast_state.assert_not_awaited()
        world.broadcast_db.assert_not_awaited()


# ---------------------------------------------------------------------------
# Pre-fetch: authority is checked at EVERY internal dispatch boundary
# ---------------------------------------------------------------------------
class TestPrefetchPerDispatch:
    def _manifest(self, integrations):
        return {
            "declared_scopes": ["*"], "skills": [], "mcp_servers": [],
            "integrations": integrations, "entrypoint": "logic",
            "dependencies": [], "base_image": "python:3.11-slim", "assets": [],
            "storage": {"enabled": True, "backend": "local"},
            "db": {"enabled": True}, "data_sources": [],
            "initial_state": {}, "blueprint": {},
        }

    @pytest.mark.asyncio
    async def test_revoked_between_first_and_second_prefetch_stops_later_dispatch(
            self, world, monkeypatch):
        from core import mini_app_integration_dispatch as dispatch_mod
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(
            author="alice", tenant_id="tenant-a", workspace_id="ws-a",
            manifest=self._manifest([
                {"service": "svc-one", "action": "read"},
                {"service": "svc-two", "action": "read"},
            ]))
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        before = world.state(instance)
        before_counts = world.counts(instance)
        calls = []

        async def _dispatch(service, action, params, tenant_id=None, db=None, resolved_backend=None):
            calls.append(service)
            if service == "svc-one":
                with world.Session() as db2:
                    db2.query(User).filter(User.id == "alice").one().is_active = False
                    db2.commit()
            return {"ok": True, "data": {"v": 1}, "backend": "native"}

        monkeypatch.setattr(dispatch_mod, "dispatch", _dispatch)
        monkeypatch.setattr(dispatch_mod, "resolve_backend",
                            AsyncMock(return_value=("native", None, None)))

        result = await run_stateful(
            instance, user_id="alice", persist=True,
            scopes=("integrations.svc-one", "integrations.svc-two"),
        )

        assert calls == ["svc-one"], calls  # second source never dispatched
        assert world.runtime.calls == []    # guest never started
        assert result["success"] is False
        assert result["error_code"] == "CANVAS_ACTOR_REFUSED"
        after = world.state(instance)
        assert (after.version, after.state) == (before.version, before.state)
        assert world.counts(instance)["assets"] == before_counts["assets"]
        assert world.counts(instance)["records"] == before_counts["records"]
        world.broadcast_state.assert_not_awaited()
        world.broadcast_db.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("limited", [False, True])
    async def test_each_prefetch_dispatches_while_authority_holds(self, world, monkeypatch, limited):
        from core import mini_app_integration_dispatch as dispatch_mod
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(
            author="alice", tenant_id="tenant-a", workspace_id="ws-a",
            manifest=self._manifest([
                {"service": "svc-one", "action": "read"},
                {"service": "svc-two", "action": "read"},
            ]))
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        calls = []

        async def _dispatch(service, action, params, tenant_id=None, db=None, resolved_backend=None):
            calls.append((service, tenant_id))
            return {"ok": True, "data": {"v": service}, "backend": "native"}

        monkeypatch.setattr(dispatch_mod, "dispatch", _dispatch)
        monkeypatch.setattr(dispatch_mod, "resolve_backend",
                            AsyncMock(return_value=("native", None, None)))

        scopes = ("integrations.svc-one",) if limited else ("*",)
        result = await run_stateful(instance, user_id="alice", persist=True, scopes=scopes)

        expected_services = ["svc-one"] if limited else ["svc-one", "svc-two"]
        assert calls == [(service, "tenant-a") for service in expected_services]
        assert result["success"] is True
        assert len(world.runtime.calls) == 1
        injected = world.runtime.calls[0]["inputs"]["data_sources"]
        assert injected == {service: {"v": service} for service in expected_services}

    @pytest.mark.asyncio
    async def test_data_source_prefetch_boundary_stops_later_dispatch(self, world, monkeypatch):
        import core.action_registry as registry_mod
        from core.mini_app_service import run_stateful

        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        manifest = self._manifest([])
        manifest["data_sources"] = [
            {"type": "documents.search", "query": "one"},
            {"type": "documents.search", "query": "two"},
        ]
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a", manifest=manifest)
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        queries = []

        async def _exec(name, args, ctx):
            queries.append(args.get("query"))
            if args.get("query") == "one":
                with world.Session() as db2:
                    db2.query(User).filter(User.id == "alice").one().is_active = False
                    db2.commit()
            return {"success": True, "data": {"results": [{"q": args.get("query")}]}}

        monkeypatch.setattr(
            registry_mod.action_registry, "execute_action", _exec)

        result = await run_stateful(instance, user_id="alice", persist=True)

        assert queries == ["one"], queries
        assert world.runtime.calls == []
        assert result["success"] is False
        assert result["error_code"] == "CANVAS_ACTOR_REFUSED"


# ---------------------------------------------------------------------------
# mini_app_get_state — same authority neighborhood
# ---------------------------------------------------------------------------
class TestGetStateAuthority:
    @staticmethod
    def _seed_state(world, canvas_id, value):
        with world.Session() as db:
            row = db.query(CanvasState).filter(
                CanvasState.canvas_id == canvas_id).one()
            row.state = value
            row.version = (row.version or 0) + 1
            db.commit()

    @pytest.mark.asyncio
    async def test_legit_installer_reads_own_instance(self, world):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        world.actor("bob", tenant_id="tenant-b", workspace_id="ws-b")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="bob",
                                  tenant_id="tenant-b", workspace_id="ws-b")
        self._seed_state(world, instance, {"n": 7})

        result = await _tool().mini_app_get_state(
            {"canvas_id": instance}, {"user_id": "bob"})

        assert result["success"] is True, result
        assert result["state"] == {"n": 7}
        assert result["version"] == 2

    @pytest.mark.asyncio
    async def test_cross_owner_cannot_read_state(self, world):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        world.actor("bob", tenant_id="tenant-b", workspace_id="ws-b")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        self._seed_state(world, instance, {"secret": 1})

        result = await _tool().mini_app_get_state(
            {"canvas_id": instance}, {"user_id": "bob"})

        assert result["success"] is False
        assert result["http_status"] == 404
        assert result["error_code"] == "CANVAS_NOT_AUTHORIZED"
        assert "state" not in result

    @pytest.mark.asyncio
    async def test_app_author_gets_no_shortcut_on_installers_copy(self, world):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        world.actor("bob", tenant_id="tenant-b", workspace_id="ws-b")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="bob",
                                  tenant_id="tenant-b", workspace_id="ws-b")
        self._seed_state(world, instance, {"n": 1})

        result = await _tool().mini_app_get_state(
            {"canvas_id": instance}, {"user_id": "alice"})

        assert result["success"] is False
        assert result["error_code"] == "CANVAS_NOT_AUTHORIZED"
        assert "state" not in result

    @pytest.mark.asyncio
    async def test_missing_and_inactive_actor_cannot_read_state(self, world):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        world.actor("frozen", tenant_id="tenant-a", workspace_id="ws-a",
                    active=False)
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        self._seed_state(world, instance, {"secret": 2})

        missing = await _tool().mini_app_get_state({"canvas_id": instance}, {})
        assert missing["success"] is False
        assert "Authenticated user" in missing["error"]

        inactive = await _tool().mini_app_get_state(
            {"canvas_id": instance}, {"user_id": "frozen"})
        assert inactive["success"] is False
        assert inactive["error_code"] == "CANVAS_ACTOR_REFUSED"
        assert "state" not in inactive

    @pytest.mark.asyncio
    async def test_deleted_canvas_state_not_served(self, world):
        world.actor("alice", tenant_id="tenant-a", workspace_id="ws-a")
        app_id, _ = world.app(author="alice", tenant_id="tenant-a",
                              workspace_id="ws-a")
        instance = world.instance(app_id=app_id, installer="alice",
                                  tenant_id="tenant-a", workspace_id="ws-a")
        self._seed_state(world, instance, {"secret": 3})
        _tombstone(world, instance)()

        result = await _tool().mini_app_get_state(
            {"canvas_id": instance}, {"user_id": "alice"})

        assert result["success"] is False
        assert result["error_code"] == "CANVAS_DELETED"
        assert result["http_status"] == 404
        assert "state" not in result
