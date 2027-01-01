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
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from core.canvas_logic_service import CanvasLogicService
from core.mini_app_service import logic_source_sha256
from core.models import MiniApp
from tests import test_mini_app_records_process_restart as fixture

# Byte-exact recorded proposal from the signed synthetic Go CLI authoring run.
CONTROLLER_SOURCE = 'amounts_value = globals().get("amounts", [])\nif amounts_value is None:\n    amounts_value = []\nstate["total"] = sum(amounts_value)'
CONTROLLER_SHA256 = 'd790fa764d0e5a44ae8c0966a70b9641a182537abc7a6af4b642533195f5380b'

# Owner correction: add 5 to the generated total expression.
CORRECTED_CONTROLLER_SOURCE = 'amounts_value = globals().get("amounts", [])\nif amounts_value is None:\n    amounts_value = []\nstate["total"] = sum(amounts_value) + 5'

# First run is deliberately nonzero; the post-restart run is zero so a
# stale state value or a skipped second transition is visible.
FIRST_AMOUNTS = [11, 13, 17]
SECOND_AMOUNTS = []
# Corrected controller yields 5 even with empty amounts.
CORRECTED_AMOUNTS = []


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


def _check_logic_history(base, token, app_id, expected_digests):
    status, envelope = fixture._rpc(
        base, token, "mini_app_logic_history", {"app_id": app_id})
    assert status == 200, status
    assert envelope.get("success") is True, envelope
    result = envelope.get("data") or {}
    assert result.get("success") is True, result
    history = result.get("history") or []
    # list_logic_history returns a 200-char source preview; both controllers
    # are shorter, so each preview covers the full source and its digest.
    assert len(history) == len(expected_digests), history
    assert [
        logic_source_sha256(row.get("preview") or "") for row in history
    ] == list(expected_digests)
    return history


CHAT_HOOK = r'''
import os
from core.llm_service import LLMService

async def synthetic_completion(self, messages=None, *args, **kwargs):
    if isinstance(messages, list) and any(
        item.get("role") == "system"
        and item.get("content") == "You write small, correct Python. Return only code."
        for item in messages if isinstance(item, dict)
    ):
        return {"content": os.environ["ATOM_CHAT_CONTROLLER_SOURCE"]}
    return {"content": ""}

LLMService.generate_completion = synthetic_completion
'''

@pytest.mark.skipif(
    os.environ.get("ATOM_REAL_FIRECRACKER_RESTART") != "1",
    reason="requires a disposable Linux host with Firecracker and a guest image",
)
def test_generated_inventory_controller_survives_api_restart(tmp_path, monkeypatch):
    from core.database import Base
    import core.models  # noqa: F401
    from core.auto_dev import models  # noqa: F401

    source_digest = _controller_digest()
    corrected_digest = logic_source_sha256(CORRECTED_CONTROLLER_SOURCE)
    assert corrected_digest != source_digest
    db_path = tmp_path / "firecracker-generated-restart.db"
    env = fixture._scratch_child_env(tmp_path, db_path, secrets.token_urlsafe(48))
    fixture._assert_scratch(env, tmp_path)
    assert Path(env["FIRECRACKER_KERNEL_IMAGE"]).is_file()
    assert Path(env["FIRECRACKER_ROOTFS_TEMPLATE"]).is_file()
    env["ATOM_FIRECRACKER_TEST_PROOF"] = str(tmp_path / "guest-proof.jsonl")
    env["ATOM_CHAT_CONTROLLER_SOURCE"] = CONTROLLER_SOURCE
    env["HF_HUB_OFFLINE"] = "1"

    anchor = "import main_api_app"
    assert fixture._CHILD_BOOTSTRAP.count(anchor) == 1
    bootstrap = fixture._CHILD_BOOTSTRAP.replace(
        anchor, anchor + "\n" + CHAT_HOOK, 1)
    old = "for runtime in (FirecrackerRuntime, MiniAppDevRuntime):"
    assert bootstrap.count(old) == 1
    capture = '''
from contextvars import ContextVar

original_execute = FirecrackerRuntime.execute_python
original_teardown = FirecrackerRuntime._teardown_vm
reaped_guests = ContextVar("reaped_guests", default=None)

async def record_teardown(self, proc):
    await original_teardown(self, proc)
    guest_processes = reaped_guests.get()
    if guest_processes is not None:
        assert proc.returncode is not None
        guest_processes.append(proc.pid)

async def record_guest(self, *args, **kwargs):
    guest_processes = []
    reset_token = reaped_guests.set(guest_processes)
    try:
        result = await original_execute(self, *args, **kwargs)
    finally:
        reaped_guests.reset(reset_token)
    if result.success:
        assert len(guest_processes) == 1
        with open(os.environ["ATOM_FIRECRACKER_TEST_PROOF"], "a") as proof:
            proof.write(json.dumps({
                "pid": os.getpid(), "vm_id": result.metadata["vm_id"],
                "guest_process_pid": guest_processes[0],
                "backend": result.metadata["backend"],
            }) + "\\n")
    return result

FirecrackerRuntime._teardown_vm = record_teardown
FirecrackerRuntime.execute_python = record_guest
for runtime in (MiniAppDevRuntime,):'''
    monkeypatch.setattr(
        fixture, "_CHILD_BOOTSTRAP", bootstrap.replace(old, capture))

    engine = create_engine(f"sqlite:///{db_path}")
    try:
        Base.metadata.create_all(bind=engine)
        email = "generated-firecracker@test.example.com"
        password = secrets.token_urlsafe(16) + "!Aa1"
        first_total = sum(FIRST_AMOUNTS)
        second_total = sum(SECOND_AMOUNTS)
        corrected_total = sum(CORRECTED_AMOUNTS) + 5
        assert first_total != 0 and second_total == 0 and corrected_total == 5

        proof_path = Path(env["ATOM_FIRECRACKER_TEST_PROOF"])

        def read_receipts():
            if not proof_path.exists():
                return []
            return [
                json.loads(line)
                for line in proof_path.read_text().splitlines()
                if line.strip()
            ]

        child = fixture._boot_child(tmp_path, env, "generated_before")
        try:
            base = child["base_url"]
            first_pid = child["pid"]
            token = fixture._register(base, email, password)
            code, profile = fixture._request("GET", f"{base}/api/auth/me", token)
            assert code == 200, profile
            user_id = profile.get("data", profile)["id"]
            code, body = fixture._request("POST", f"{base}/api/chat/message", token, {
                "message": "Build a mini app inventory tracker.",
                "user_id": user_id,
            })
            assert code == 200, body
            metadata = body.get("metadata") or {}
            assert metadata.get("requested_logic_generated") is True, body
            assert metadata.get("requested_behavior_verified") is False, body

            with Session(engine) as db:
                drafts = db.scalars(
                    select(MiniApp).where(
                        MiniApp.created_by == user_id,
                        MiniApp.status == "draft",
                    )
                ).all()
                assert len(drafts) == 1
                draft = drafts[0]
                assert not draft.is_public
                logic = CanvasLogicService(db).load_logic(
                    draft.blueprint_canvas_id)
                assert logic["source"] == CONTROLLER_SOURCE
                assert logic_source_sha256(logic["source"]) == source_digest
                app_id = draft.id

            app_path = f"{base}/api/mini-apps/{app_id}"
            code, payload = fixture._request("POST", f"{app_path}/publish", token)
            assert code == 200 and payload.get("success") is True, code
            code, payload = fixture._request("POST", f"{app_path}/install", token)
            assert code == 200 and payload.get("success") is True, code
            canvas_id = payload["canvas_id"]

            before = len(read_receipts())
            _check_total(base, token, "mini_app_run", canvas_id,
                         FIRST_AMOUNTS, first_total)
            after = read_receipts()
            assert len(after) == before + 1, (before, len(after))
            first_receipt = after[-1]

            _check_total(base, token, "mini_app_get_state", canvas_id,
                         None, first_total)
            _check_history(base, token, canvas_id, source_digest, expected_runs=1)
        finally:
            fixture._stop_child(child)

        child = fixture._boot_child(tmp_path, env, "generated_after")
        second_pid = child["pid"]
        try:
            assert second_pid != first_pid
            base = child["base_url"]
            app_path = f"{base}/api/mini-apps/{app_id}"
            token = fixture._login(base, email, password)
            _check_total(base, token, "mini_app_get_state", canvas_id,
                         None, first_total)
            before = len(read_receipts())
            _check_total(base, token, "mini_app_run", canvas_id,
                         SECOND_AMOUNTS, second_total)
            after = read_receipts()
            assert len(after) == before + 1, (before, len(after))
            second_receipt = after[-1]
            _check_total(base, token, "mini_app_get_state", canvas_id,
                         None, second_total)
            _check_history(base, token, canvas_id, source_digest, expected_runs=2)

            # The signed owner corrects the blueprint, then re-publishes and
            # installs a fresh canvas instead of mutating the old installation.
            status, envelope = fixture._rpc(base, token, "mini_app_write_logic", {
                "app_id": app_id,
                "source": CORRECTED_CONTROLLER_SOURCE,
                "expected_source_present": True,
                "expected_source_sha256": source_digest,
            })
            assert status == 200, status
            assert envelope.get("success") is True, envelope
            write = envelope.get("data") or {}
            assert write.get("success") is True, write
            assert write.get("source_present") is True, write
            assert write.get("source_sha256") == corrected_digest, write
            _check_logic_history(
                base, token, app_id, [source_digest, corrected_digest])

            code, payload = fixture._request(
                "POST", f"{app_path}/publish", token)
            assert code == 200 and payload.get("success") is True, payload
            with Session(engine) as db:
                republished = db.scalars(
                    select(MiniApp).where(MiniApp.id == app_id)
                ).first()
                assert republished is not None and not republished.is_public
            code, payload = fixture._request("POST", f"{app_path}/install", token)
            assert code == 200 and payload.get("success") is True, payload
            corrected_canvas_id = payload["canvas_id"]
            assert corrected_canvas_id != canvas_id

            # The old installation keeps its state and history.
            _check_total(base, token, "mini_app_get_state", canvas_id,
                         None, second_total)
            _check_history(base, token, canvas_id, source_digest, expected_runs=2)

            before = len(read_receipts())
            _check_total(base, token, "mini_app_run", corrected_canvas_id,
                         CORRECTED_AMOUNTS, corrected_total)
            after = read_receipts()
            assert len(after) == before + 1, (before, len(after))
            corrected_receipt = after[-1]
            _check_total(base, token, "mini_app_get_state", corrected_canvas_id,
                         None, corrected_total)
            _check_history(base, token, corrected_canvas_id, corrected_digest,
                           expected_runs=1)
            _check_logic_history(
                base, token, app_id, [source_digest, corrected_digest])
        finally:
            fixture._stop_child(child)

        child = fixture._boot_child(tmp_path, env, "generated_third")
        third_pid = child["pid"]
        try:
            assert third_pid not in {first_pid, second_pid}
            base = child["base_url"]
            token = fixture._login(base, email, password)
            _check_total(base, token, "mini_app_get_state", canvas_id,
                         None, second_total)
            _check_history(base, token, canvas_id, source_digest, expected_runs=2)
            _check_total(base, token, "mini_app_get_state", corrected_canvas_id,
                         None, corrected_total)
            _check_history(base, token, corrected_canvas_id, corrected_digest,
                           expected_runs=1)
            _check_logic_history(
                base, token, app_id, [source_digest, corrected_digest])
        finally:
            fixture._stop_child(child)

        run_receipts = [first_receipt, second_receipt, corrected_receipt]
        assert {receipt["pid"] for receipt in run_receipts} == {
            first_pid, second_pid
        }
        assert third_pid not in {receipt["pid"] for receipt in run_receipts}
        assert len({receipt["guest_process_pid"] for receipt in run_receipts}) == 3
        assert {receipt["backend"] for receipt in run_receipts} == {"firecracker"}
        assert not Path(env["MINI04_EXECUTION_MARKER"]).exists()
        print(json.dumps({
            "guest_backend": "firecracker",
            "controller_sha256": source_digest,
            "corrected_controller_sha256": corrected_digest,
            "process_count": 3,
            "guest_count": len(run_receipts),
            "guest_process_pids": [receipt["guest_process_pid"] for receipt in run_receipts],
            "installation_count": 2,
            "totals": [first_total, second_total, corrected_total],
            "history_versions": [[1, 2], [2, 3]],
            "corrected_history_versions": [[1, 2]],
        }, sort_keys=True))
    finally:
        engine.dispose()
