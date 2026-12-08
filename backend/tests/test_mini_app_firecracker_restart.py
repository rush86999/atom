"""Opt-in real guest restart check for a disposable, pre-provisioned Linux host."""

import json
import os
import secrets
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from tests import test_mini_app_records_process_restart as fixture


@pytest.mark.skipif(
    os.environ.get("ATOM_REAL_FIRECRACKER_RESTART") != "1",
    reason="requires a disposable Linux host with Firecracker and a guest image",
)
def test_firecracker_state_survives_api_restart(tmp_path, monkeypatch):
    from core.database import Base
    from core.models import User
    from core.auto_dev import models  # noqa: F401

    db_path = tmp_path / "firecracker-restart.db"
    env = fixture._scratch_child_env(tmp_path, db_path, secrets.token_urlsafe(48))
    fixture._assert_scratch(env, tmp_path)
    assert Path(env["FIRECRACKER_KERNEL_IMAGE"]).is_file()
    assert Path(env["FIRECRACKER_ROOTFS_TEMPLATE"]).is_file()
    env["ADDITIONAL_ALLOWED_ORIGINS"] = "http://127.0.0.1:18380"
    env["ATOM_FIRECRACKER_TEST_PROOF"] = str(tmp_path / "guest-proof.jsonl")

    old = "for runtime in (FirecrackerRuntime, MiniAppDevRuntime):"
    assert fixture._CHILD_BOOTSTRAP.count(old) == 1
    capture = '''
original_execute = FirecrackerRuntime.execute_python

async def record_guest(self, *args, **kwargs):
    result = await original_execute(self, *args, **kwargs)
    if result.success:
        with open(os.environ["ATOM_FIRECRACKER_TEST_PROOF"], "a") as proof:
            proof.write(json.dumps({
                "pid": os.getpid(), "vm_id": result.metadata["vm_id"],
                "backend": result.metadata["backend"],
            }) + "\\n")
    return result

FirecrackerRuntime.execute_python = record_guest
for runtime in (MiniAppDevRuntime,):'''
    monkeypatch.setattr(fixture, "_CHILD_BOOTSTRAP", fixture._CHILD_BOOTSTRAP.replace(old, capture))
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        Base.metadata.create_all(bind=engine)
        email = "firecracker-restart@test.example.com"
        password = secrets.token_urlsafe(16) + "!Aa1"
        child = fixture._boot_child(tmp_path, env, "firecracker_before")
        try:
            base = child["base_url"]
            first_pid = child["pid"]
            token = fixture._register(base, email, password)
            # The scratch account represents a returning user. Onboarding is
            # covered separately and must not intercept the Canvas navigation.
            with Session(engine) as db:
                owner = db.query(User).filter_by(email=email).one()
                owner.onboarding_completed = True
                owner.onboarding_step = "completed"
                db.commit()
            code, payload = fixture._request("POST", f"{base}/api/mini-apps/scaffold", token, {
                "name": "Guest restart counter", "spec": {},
                "declared_scopes": ["canvas_render"], "dependencies": [],
            })
            assert code == 200 and payload["success"], payload
            app_path = f"{base}/api/mini-apps/{payload['app']['id']}"
            code, payload = fixture._request("POST", f"{app_path}/logic", token, {
                "source": "state['boot_count'] = state.get('boot_count', 0) + 1",
            })
            assert code == 200 and payload["success"], payload
            code, payload = fixture._request("POST", f"{app_path}/publish", token)
            assert code == 200 and payload["success"], payload
            code, payload = fixture._request("POST", f"{app_path}/install", token)
            assert code == 200 and payload["success"], payload
            canvas_id = payload["canvas_id"]
            _check_state(base, token, "mini_app_run", canvas_id, 1)
        finally:
            fixture._stop_child(child)

        child = fixture._boot_child(tmp_path, env, "firecracker_after")
        try:
            assert child["pid"] != first_pid
            base = child["base_url"]
            token = fixture._login(base, email, password)
            saved = _check_state(base, token, "mini_app_get_state", canvas_id, 1)
            from tests.miniapp_browser_readback import verify_restarted_instance
            version = verify_restarted_instance(
                base, email, password, canvas_id, saved["state"], tmp_path
            )
            assert version == saved["version"] >= 1
            assert len(Path(env["ATOM_FIRECRACKER_TEST_PROOF"]).read_text().splitlines()) == 1
            _check_state(base, token, "mini_app_run", canvas_id, 2)
            _check_state(base, token, "mini_app_get_state", canvas_id, 2)
        finally:
            fixture._stop_child(child)

        proof_path = Path(env["ATOM_FIRECRACKER_TEST_PROOF"])
        receipts = [json.loads(line) for line in proof_path.read_text().splitlines()]
        assert len(receipts) == 2
        assert {receipt["pid"] for receipt in receipts} == {first_pid, child["pid"]}
        assert len({receipt["vm_id"] for receipt in receipts}) == 2
        assert {receipt["backend"] for receipt in receipts} == {"firecracker"}
        assert not Path(env["MINI04_EXECUTION_MARKER"]).exists()
    finally:
        engine.dispose()


def _check_state(base, token, action, canvas_id, count):
    status, envelope = fixture._rpc(base, token, action, {"canvas_id": canvas_id})
    assert status == 200 and envelope["success"], envelope
    result = envelope["data"]
    assert result["success"], result
    assert result["state"]["boot_count"] == count, result
    return result
