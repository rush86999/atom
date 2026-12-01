"""Low-resource real-clock supervisor; no model polling or live server while waiting.

Run explicitly, never in routine pytest/CI. A stopped supervisor can be resumed
against its existing INITIAL.json; the original operation is never recreated.
No elapsed-time projection, timestamp editing, provider or external delivery.
"""
from pathlib import Path
import argparse
import datetime
import fcntl
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time


def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def main(scratch):
    scratch = scratch.resolve()
    assert str(scratch).startswith("/private/tmp/atom-day-scale-information-wait-")
    scratch.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve().parents[3]
    phase_script = Path(__file__).with_name("day_scale_information_wait_phase.py")
    git = lambda *args: subprocess.check_output(["git", *args], cwd=source, text=True).strip()
    lock = (scratch / "SUPERVISOR.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    start = scratch / "SOURCE.json"
    binding = {"source": git("rev-parse", "HEAD"), "backend_tree": git("rev-parse", "HEAD:backend")}
    if start.exists():
        assert json.loads(start.read_text())["backend_tree"] == binding["backend_tree"], "Source drift"
    else:
        start.write_text(json.dumps(dict(binding, started_at=utc()), indent=2) + "\n")
    env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG") if k in os.environ}
    env.update(TESTING="1", PYTHONDONTWRITEBYTECODE="1")
    def status(phase, **extra):
        value = dict(phase=phase, at=utc(), source=binding["source"], model_polling=False,
                     app_worker_kept_running=False, **extra)
        (scratch / "STATUS.json").write_text(json.dumps(value, indent=2) + "\n")
        with (scratch / "history.jsonl").open("a") as f:
            f.write(json.dumps(value) + "\n")
        print(json.dumps(value), flush=True)
    def run_phase(phase):
        assert git("rev-parse", "HEAD:backend") == binding["backend_tree"], "Backend source drift"
        subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "backend"], cwd=source, check=True)
        assert shutil.disk_usage(scratch).free >= 6 * 2**30, "Low disk: preserve world without starting a worker"
        with (scratch / (phase + ".private.log")).open("a") as output:
            subprocess.run([sys.executable, str(phase_script), "--scratch", str(scratch), "--phase", phase],
                           cwd=source / "backend", env=env, stdout=output, stderr=subprocess.STDOUT,
                           check=True, timeout=300)
    try:
        if not (scratch / "INITIAL.json").exists():
            status("starting_original_wait")
            run_phase("start")
        initial = json.loads((scratch / "INITIAL.json").read_text())
        assert initial["minimum_seconds"] == 172800
        while time.time() < initial["not_before"]:
            assert not (scratch / "STOP").exists(), "Stopped by operator; retain original for later resumption"
            elapsed = time.time() - initial["waiting_confirmed_at"]
            with sqlite3.connect(f"file:{scratch / 'probe.db'}?mode=ro", uri=True) as db:
                assert db.execute("select status from agent_jobs where id=?", (initial["job_id"],)).fetchone() == ("waiting",)
                assert db.execute("select count(*) from board_tasks").fetchone() == (0,)
            if elapsed >= 86400 and not (scratch / "CHECKPOINT_RESULT.json").exists():
                status("24_hour_fresh_process_read")
                run_phase("checkpoint")
            status("waiting_real_elapsed_time", elapsed_seconds=round(elapsed),
                   not_before_utc=datetime.datetime.fromtimestamp(initial["not_before"], datetime.timezone.utc).isoformat())
            time.sleep(min(1800, max(1, initial["not_before"] - time.time())))
        status("48_hour_original_answer_and_replay_check")
        run_phase("resume")
        status("complete_controlled_48_hour_scope", result=json.loads((scratch / "RESUME_RESULT.json").read_text()))
    except BaseException as exc:
        status("stopped_preserve_original", error_class=type(exc).__name__)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--scratch", required=True, type=Path)
    main(parser.parse_args().scratch)
