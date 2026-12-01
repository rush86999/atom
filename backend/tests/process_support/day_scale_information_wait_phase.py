"""Finite phases of a real-clock wait. Never leave the application worker idle.

Uses the accepted GenericAgent process harness, real HTTP/SQL/registry/oracle,
synthetic authentication and scripted generation. No production database or
external transport. Start, inspect and resume run in separate OS processes.
"""
from pathlib import Path
import argparse
import json
import sys
import time

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
from tests import test_agent_generic_information_wait_process as harness  # noqa: E402

harness.PROJECT_PYTHON = sys.executable
harness.WORKER = Path(__file__).with_name("day_scale_information_wait_worker.py")
MINIMUM_SECONDS = 48 * 60 * 60


def write(path, value):
    temporary = path.with_suffix(".pending")
    temporary.write_text(json.dumps(value, indent=2, default=str) + "\n")
    temporary.replace(path)


def waiting(scratch, initial):
    state = harness._state(scratch)
    assert len(state["jobs"]) == len(state["executions"]) == len(state["waits"]) == 1
    assert state["jobs"][0]["id"] == initial["job_id"]
    assert state["executions"][0]["id"] == initial["execution_id"]
    assert state["waits"][0]["id"] == initial["receipt"]["hitl_action_id"]
    assert state["jobs"][0]["status"] == state["executions"][0]["status"] == "waiting"
    assert state["waits"][0]["status"] == "pending" and state["tasks"] == []
    assert json.loads((scratch / "phase.json").read_text())["step"] == 1
    return state


def run(scratch, phase):
    initial_path = scratch / "INITIAL.json"
    if phase == "start":
        if initial_path.exists():
            initial = json.loads(initial_path.read_text())
            waiting(scratch, initial)
            return initial
        assert not (scratch / "probe.db").exists(), "Unreconciled original: do not create replacement work"
        job, execution, receipt, pid, log, deadline = harness._begin_wait(
            scratch, "initial-worker.private.log")
        initial = {"job_id": job, "execution_id": execution, "receipt": receipt,
                   "initial_pid": pid, "waiting_confirmed_at": time.time(),
                   "minimum_seconds": MINIMUM_SECONDS, "deadline": deadline}
        initial["not_before"] = initial["waiting_confirmed_at"] + MINIMUM_SECONDS
        waiting(scratch, initial)
        write(initial_path, initial)
        return initial

    initial = json.loads(initial_path.read_text())
    if phase == "resume":
        assert time.time() - initial["waiting_confirmed_at"] >= MINIMUM_SECONDS, "48 actual hours have not elapsed"
    proc, port, log, log_path = harness._start(scratch, phase + "-worker.private.log")
    try:
        assert proc.pid != initial["initial_pid"]
        if phase == "checkpoint":
            state = waiting(scratch, initial)
            status, response = harness._call(port, f"/api/agents/a1/jobs/{initial['job_id']}")
            assert status == 200 and response["data"]["job_status"] == "waiting"
            return {"pid": proc.pid, "elapsed_seconds": time.time() - initial["waiting_confirmed_at"],
                    "same_original_wait": True, "model_calls_since_wait": 0,
                    "jobs": len(state["jobs"]), "tasks": len(state["tasks"])}
        assert phase == "resume"
        answer = {"answer": harness.ANSWER, "correlation_id": initial["receipt"]["correlation_id"]}
        url = f"/api/agents/a1/jobs/{initial['job_id']}"
        status, response = harness._call(port, url + "/answer", answer)
        assert status == 200, response
        if response["data"].get("already_resumed"):
            status, response = harness._call(port, url)
            assert status == 200, response
        body = response["data"]
        assert body["job_status"] == "success" and body["execution_id"] == initial["execution_id"]
        effects = [step for step in body["result"].get("steps", [])
                   if (step.get("action") or {}).get("tool") == "tasks.create"]
        assert effects and effects[0]["output"].get("oracle_verified") is True
        replay_status, replay = harness._call(port, url + "/answer", answer)
        assert replay_status == 200 and replay["data"].get("already_resumed") is True
        changed_status, _ = harness._call(port, url + "/answer", dict(answer, answer="Different late fact"))
        assert changed_status == 409
        state = harness._state(scratch)
        assert len(state["jobs"]) == len(state["executions"]) == len(state["tasks"]) == 1
        assert state["jobs"][0]["id"] == initial["job_id"]
        assert state["executions"][0]["id"] == initial["execution_id"]
        assert state["tasks"][0]["title"] == harness.ANSWER
        assert json.loads((scratch / "phase.json").read_text())["step"] == 3
        return {"elapsed_seconds": time.time() - initial["waiting_confirmed_at"], "pid": proc.pid,
                "same_job_and_execution": True, "tasks": 1, "oracle_verified": True,
                "duplicate_inert": True, "changed_answer_http": changed_status}
    finally:
        harness._stop(proc, log, kill=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--scratch", required=True, type=Path)
    parser.add_argument("--phase", required=True, choices=("start", "checkpoint", "resume"))
    args = parser.parse_args()
    scratch = args.scratch.resolve()
    assert str(scratch).startswith("/private/tmp/atom-day-scale-information-wait-"), "Scratch-only qualification"
    scratch.mkdir(parents=True, exist_ok=True)
    result = run(scratch, args.phase)
    write(scratch / (args.phase.upper() + "_RESULT.json"), result)
    print(json.dumps(result, default=str))
