from contextlib import contextmanager
from datetime import timedelta
from threading import Thread
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from fastapi import FastAPI
import httpx
import uvicorn
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from api.assignment_routes import router
from core.auth import create_access_token
from core.database import engine
from core.models import AgentEpisode, AgentRegistry, Base, GoalRun, Tenant, User, Workspace

root = Path(os.environ["ATOM_EPISODE_PROBE_ROOT"])
root.mkdir(parents=True, exist_ok=True)
assert engine.url.host == "127.0.0.1"
assert engine.url.database == "atom_assignment_sustained"
sessions = sessionmaker(bind=engine, expire_on_commit=False)
duration = int(os.environ.get("ATOM_PROBE_DURATION_SECONDS", "3600"))
assert 30 <= duration <= 3600
mode = sys.argv[1] if len(sys.argv) > 1 else "parent"


def seed():
    with engine.begin() as connection:
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        version=connection.scalar(text("SHOW server_version"))
    Base.metadata.create_all(engine)
    with sessions() as db:
        db.add(Tenant(id="tenant",name="Scratch tenant",subdomain="scratch"))
        db.commit()
        db.add(Workspace(id="workspace",name="Scratch workspace",tenant_id="tenant"))
        db.commit()
        owner=User(id="owner",email="owner@example.invalid",first_name="Scratch",
            last_name="Owner",role="team_lead",status="active",workspace_id="workspace",
            tenant_id="tenant",is_active=True)
        agent=AgentRegistry(id="agent",name="Scratch agent",category="operations",
            module_path="core.generic_agent",class_name="GenericAgent",status="intern",
            confidence_score=0.5,configuration={},capabilities=[],workspace_id="workspace",
            tenant_id="tenant",user_id="owner")
        db.add(owner); db.commit()
        db.add(agent); db.commit()



def request_for(index):
    operation = f"postgres-stability-{index}"
    return {
        "agent_id": "agent", "objective": "Prepare a source-backed eligibility presentation",
        "conversation_id": operation, "idempotency_key": operation,
        "sources": [{"kind": "document", "path": str(root / "eligibility.txt")}],
        "deliverables": [{"kind": "presentation", "description": "Eligibility deck",
                          "content": "Slide 1: Findings\n- Subject: record-2\n- Status: active\nSlide 2: Sources\n- eligibility.txt"}],
    }


def wait_for(path, workers=()):
    deadline = time.monotonic() + 75
    while not path.exists():
        assert all(worker.poll() is None for worker in workers), "worker exited"
        assert time.monotonic() < deadline, f"timed out waiting for {path.name}"
        time.sleep(0.05)


def write_receipt(path, material):
    pending = path.with_suffix(".pending")
    pending.write_text(json.dumps(material) + "\n")
    pending.replace(path)


if mode == "parent":
    seed()
    (root / "eligibility.txt").write_text("Subject: record-2\nStatus: active\n")
    workers = []
    started = time.monotonic()
    try:
        for worker_id in (1, 2):
            with (root / f"worker-{worker_id}.log").open("w") as log:
                workers.append(subprocess.Popen(
                    [sys.executable, __file__, "worker", str(worker_id)],
                    stdout=log, stderr=subprocess.STDOUT,
                ))
        for worker_id in (1, 2):
            wait_for(root / f"ready-{worker_id}", workers)
        started = time.monotonic()
        index = 0
        while time.monotonic() - started < duration:
            cycle_started = time.monotonic()
            (root / f"begin-{index}").touch()
            for worker_id in (1, 2):
                wait_for(root / f"receipt-{worker_id}-{index}.json", workers)
            index += 1
            if index % 30 == 0:
                print(f"{index} paired rounds completed", flush=True)
            time.sleep(max(0, 10 - (time.monotonic() - cycle_started)))
        elapsed = time.monotonic() - started
        assert elapsed >= duration and index >= duration // 20, (elapsed, index)
        (root / "stop").touch()
        assert all(worker.wait(timeout=30) == 0 for worker in workers)
        write_receipt(root / "rounds.json", {"rounds": index, "elapsed_seconds": elapsed})
        subprocess.run([sys.executable, __file__, "reader"], check=True, timeout=600)
    finally:
        for worker in workers:
            if worker.poll() is None:
                worker.terminate()
                worker.wait(timeout=15)
    raise SystemExit(0)

app = FastAPI()
app.include_router(router)

with sessions() as session:
    owner = session.get(User, "owner")
    assert owner is not None
    token = create_access_token({"sub": owner.id}, expires_delta=timedelta(hours=2), user=owner)
headers = {"Authorization": f"Bearer {token}"}


@contextmanager
def loopback_client():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(0.02)
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}",
                headers=headers,
                timeout=45,
                trust_env=False,
            ) as client:
                yield client
        finally:
            server.should_exit = True
            thread.join(timeout=15)
            assert not thread.is_alive(), "loopback worker did not stop"


if mode == "worker":
    number = int(sys.argv[2])
    index = 0
    with loopback_client() as client:
        (root / f"ready-{number}").touch()
        while not (root / "stop").exists():
            trigger = root / f"begin-{index}"
            if not trigger.exists():
                time.sleep(0.05)
                continue
            response = client.post("/api/assignments", json=request_for(index))
            assert response.status_code in (200, 409), response.status_code
            write_receipt(root / f"receipt-{number}-{index}.json", {
                "pid": os.getpid(), "http": response.status_code,
                "run_id": response.json().get("run_id"),
            })
            index += 1
    raise SystemExit(0)

assert mode == "reader"
summary = json.loads((root / "rounds.json").read_text())
expected = set()
worker_pids = {1: set(), 2: set()}
with loopback_client() as client:
    for index in range(summary["rounds"]):
        attempts = []
        for number in (1, 2):
            attempt = json.loads((root / f"receipt-{number}-{index}.json").read_text())
            worker_pids[number].add(attempt["pid"])
            attempts.append(attempt)
        run_ids = {item["run_id"] for item in attempts if item["http"] == 200}
        assert len(run_ids) == 1 and None not in run_ids
        run_id, = run_ids
        assert run_id not in expected
        expected.add(run_id)
        status = client.get(f"/api/assignments/{run_id}")
        replay = client.post("/api/assignments", json=request_for(index))
        assert status.status_code == replay.status_code == 200
        assert status.json()["assignment"]["status"] == "completed"
        assert replay.json()["run_id"] == run_id
assert all(len(pids) == 1 for pids in worker_pids.values())
assert len(set.union(*worker_pids.values(), {os.getpid()})) == 3
with sessions() as session:
    runs = {run.id: run for run in session.query(GoalRun).all()}
    episodes = session.query(AgentEpisode).all()
    version = session.scalar(text("SHOW server_version"))
    assert set(runs) == expected and len(episodes) == len(expected)
    assert {episode.metadata_json["assignment_run_id"] for episode in episodes} == expected
    for episode in episodes:
        run = runs[episode.metadata_json["assignment_run_id"]]
        assert episode.success and episode.status == "completed"
        assert (episode.agent_id, episode.tenant_id, episode.workspace_id) == (
            run.agent_id, run.tenant_id, run.workspace_id)
write_receipt(root / "proof.json", {
    **summary, "postgres_version": version, "independent_app_processes": 3,
    "distinct_completed_runs": len(expected), "verified_scoped_episodes": len(episodes),
    "fresh_read_and_replay": True, "transport": "loopback-http-uvicorn",
})
