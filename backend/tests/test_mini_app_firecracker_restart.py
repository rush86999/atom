"""Replay a reviewed generated controller across two real Firecracker boots.

The public API flow uses disposable state. Both runs must return the expected
total and the Canvas history must bind each state advance to the controller.
"""

import hashlib
import json
import os
import secrets
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from tests import test_mini_app_records_process_restart as fixture


# Byte-exact generated controller (reviewed-controller.txt, no trailing newline).
CONTROLLER_SOURCE = """def get_total():
    global amounts
    total = sum(amounts)
    state['total'] = total

get_total()"""
CONTROLLER_SHA256 = (
    "ea671d9202cf92c7d44607eea3706606c3b98aab62ede22afcb67f905da13479"
)

# First run is deliberately nonzero; the post-restart run is zero so a
# stale state value or a skipped second transition is visible.
FIRST_AMOUNTS = [11, 13, 17]
SECOND_AMOUNTS = []


def _controller_digest() -> str:
    digest = hashlib.sha256(CONTROLLER_SOURCE.encode("utf-8")).hexdigest()
    assert digest == CONTROLLER_SHA256, "generated controller source is not byte-exact"
    return digest


def _check_total(base, token, action, canvas_id, amounts, expected_total):
    params = {"canvas_id": canvas_id}
    if amounts is not None:
        params["inputs"] = {"amounts": amounts}
    status, envelope = fixture._rpc(base, token, action, params)
    assert status == 200, (action, status)
    assert envelope.get("success") is True, action
    result = envelope.get("data") or {}
    assert result.get("success") is True, (action, result.get("error_code"))
    state = result.get("state") or {}
    assert state.get("total") == expected_total, (
        action, state.get("total"), expected_total)
    return result


def _check_history(base, token, canvas_id, source_digest, expected_runs):
    status, body = fixture._request("GET", f"{base}/api/canvas/{canvas_id}/history", token)
    assert status == 200 and body["success"] is True
    runs = [row for row in body["history"] if row["action_type"] == "mini_app_run"]
    assert len(runs) == expected_runs
    assert all(
        row["details"]["controller_sha256"] == source_digest
        and row["restorable"] is False
        for row in runs
    )
    transitions = sorted((row["details"]["prior_version"], row["details"]["new_version"]) for row in runs)
    assert transitions == [(version, version + 1) for version in range(1, expected_runs + 1)]
    return transitions


@pytest.mark.skipif(
    os.environ.get("ATOM_REAL_FIRECRACKER_RESTART") != "1",
    reason="requires a disposable Linux host with Firecracker and a guest image",
)
def test_generated_inventory_controller_survives_api_restart(tmp_path, monkeypatch):
    from core.database import Base
    import core.models  # noqa: F401
    from core.auto_dev import models  # noqa: F401

    source_digest = _controller_digest()
    db_path = tmp_path / "firecracker-generated-restart.db"
    env = fixture._scratch_child_env(tmp_path, db_path, secrets.token_urlsafe(48))
    fixture._assert_scratch(env, tmp_path)
    assert Path(env["FIRECRACKER_KERNEL_IMAGE"]).is_file()
    assert Path(env["FIRECRACKER_ROOTFS_TEMPLATE"]).is_file()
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
        email = "generated-firecracker@test.example.com"
        password = secrets.token_urlsafe(16) + "!Aa1"
        first_total = sum(FIRST_AMOUNTS)
        second_total = sum(SECOND_AMOUNTS)
        assert first_total != 0 and second_total == 0

        child = fixture._boot_child(tmp_path, env, "generated_before")
        try:
            base = child["base_url"]
            first_pid = child["pid"]
            token = fixture._register(base, email, password)
            code, payload = fixture._request("POST", f"{base}/api/mini-apps/scaffold", token, {
                "name": "Generated inventory sum", "spec": {},
                "declared_scopes": ["canvas_render"], "dependencies": [],
            })
            assert code == 200 and payload.get("success") is True, code
            app_path = f"{base}/api/mini-apps/{payload['app']['id']}"
            code, payload = fixture._request("POST", f"{app_path}/logic", token, {
                "source": CONTROLLER_SOURCE,
            })
            assert code == 200 and payload.get("success") is True, code
            code, payload = fixture._request("POST", f"{app_path}/publish", token)
            assert code == 200 and payload.get("success") is True, code
            code, payload = fixture._request("POST", f"{app_path}/install", token)
            assert code == 200 and payload.get("success") is True, code
            canvas_id = payload["canvas_id"]

            _check_total(base, token, "mini_app_run", canvas_id,
                         FIRST_AMOUNTS, first_total)
            _check_total(base, token, "mini_app_get_state", canvas_id,
                         None, first_total)
            _check_history(base, token, canvas_id, source_digest, expected_runs=1)
        finally:
            fixture._stop_child(child)

        child = fixture._boot_child(tmp_path, env, "generated_after")
        try:
            assert child["pid"] != first_pid
            base = child["base_url"]
            token = fixture._login(base, email, password)
            _check_total(base, token, "mini_app_get_state", canvas_id,
                         None, first_total)
            _check_total(base, token, "mini_app_run", canvas_id,
                         SECOND_AMOUNTS, second_total)
            _check_total(base, token, "mini_app_get_state", canvas_id,
                         None, second_total)
            _check_history(base, token, canvas_id, source_digest, expected_runs=2)
        finally:
            fixture._stop_child(child)

        proof_path = Path(env["ATOM_FIRECRACKER_TEST_PROOF"])
        receipts = [json.loads(line) for line in proof_path.read_text().splitlines()]
        assert len(receipts) == 2
        assert {receipt["pid"] for receipt in receipts} == {first_pid, child["pid"]}
        assert len({receipt["vm_id"] for receipt in receipts}) == 2
        assert {receipt["backend"] for receipt in receipts} == {"firecracker"}
        assert not Path(env["MINI04_EXECUTION_MARKER"]).exists()
        print(json.dumps({
            "guest_backend": "firecracker",
            "controller_sha256": source_digest,
            "process_count": 2,
            "guest_count": 2,
            "totals": [first_total, second_total],
            "history_versions": [[1, 2], [2, 3]],
        }, sort_keys=True))
    finally:
        engine.dispose()
