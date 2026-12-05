import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

import core.database
from api.assignment_routes import router
from core.auth import get_current_user
from core.database import get_db
from core.models import AgentEpisode, AgentRegistry, Base, GoalRun, Tenant, User, Workspace

root = Path(os.environ["ATOM_EPISODE_PROBE_ROOT"])
root.mkdir(parents=True, exist_ok=True)
engine = create_engine(os.environ["ATOM_EPISODE_POSTGRES_URL"])
sessions = sessionmaker(bind=engine, expire_on_commit=False)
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


if mode == "parent":
    seed()
    source=root/"eligibility.txt"
    source.write_text("Subject: record-2\nStatus: active\n")
    request={"agent_id":"agent","objective":"Prepare a source-backed eligibility presentation",
        "conversation_id":"postgres-episode-proof","idempotency_key":"postgres-episode-proof",
        "sources":[{"kind":"document","path":str(source)}],
        "deliverables":[{"kind":"presentation","description":"Eligibility deck",
        "content":"Slide 1: Findings\n- Subject: record-2\n- Status: active\n\nSlide 2: Sources\n- eligibility.txt"}]}

    (root / "request.json").write_text(json.dumps(request))
    with (root / "worker-1.log").open("w") as log1, (root / "worker-2.log").open("w") as log2:
        workers = [
            subprocess.Popen([sys.executable, __file__, "worker", str(index)], stdout=log,
                             stderr=subprocess.STDOUT)
            for index, log in ((1, log1), (2, log2))
        ]
        try:
            deadline = time.monotonic() + 30
            while not all((root / f"ready-{index}").exists() for index in (1, 2)):
                assert all(worker.poll() is None for worker in workers), "worker exited before launch"
                assert time.monotonic() < deadline, "worker startup timed out"
                time.sleep(0.05)
            (root / "begin").touch()
            assert all(worker.wait(timeout=75) == 0 for worker in workers)
        finally:
            for worker in workers:
                if worker.poll() is None:
                    worker.terminate()
                    worker.wait(timeout=15)
    with (root / "reader.log").open("w") as log:
        subprocess.run([sys.executable, __file__, "reader"], stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=75)
    raise SystemExit(0)

core.database.get_db_session=sessions
app=FastAPI()
app.include_router(router)
def session_dependency():
    with sessions() as session:
        yield session


app.dependency_overrides[get_db] = session_dependency
with sessions() as session:
    owner = session.get(User, "owner")
    session.expunge(owner)
app.dependency_overrides[get_current_user]=lambda:owner

request = json.loads((root / "request.json").read_text())
if mode == "worker":
    number = sys.argv[2]
    with TestClient(app) as client:
        (root / f"ready-{number}").write_text(str(os.getpid()))
        deadline = time.monotonic() + 35
        while not (root / "begin").exists():
            assert time.monotonic() < deadline
            time.sleep(0.05)
        response = client.post("/api/assignments", json=request)
    assert response.status_code in (200, 409), response.status_code
    (root / f"worker-{number}.json").write_text(json.dumps({
        "pid": os.getpid(), "http": response.status_code,
        "run_id": response.json().get("run_id"),
    }))
    raise SystemExit(0)

assert mode == "reader"
attempts = [json.loads((root / f"worker-{number}.json").read_text()) for number in (1, 2)]
assert len({attempt["pid"] for attempt in attempts} | {os.getpid()}) == 3
run_ids = {attempt["run_id"] for attempt in attempts if attempt["http"] == 200}
assert len(run_ids) == 1 and None not in run_ids
run_id, = run_ids
with TestClient(app) as client:
    status = client.get(f"/api/assignments/{run_id}")
    replay = client.post("/api/assignments", json=request)
assert status.status_code == replay.status_code == 200
assert status.json()["assignment"]["status"] == "completed"
assert replay.json()["run_id"] == run_id
with sessions() as session:
    run, = session.query(GoalRun).all()
    episode, = session.query(AgentEpisode).all()
    version = session.scalar(text("SHOW server_version"))
    assert run.id == run_id == episode.metadata_json["assignment_run_id"]
    assert episode.success and episode.status == "completed"
    assert (episode.agent_id, episode.tenant_id, episode.workspace_id) == (
        run.agent_id, run.tenant_id, run.workspace_id)
    assert episode.constitutional_score is None and episode.step_efficiency is None
proof = {
    "postgres_version": version, "worker_statuses": [item["http"] for item in attempts],
    "independent_app_processes": 3, "fresh_read_and_replay": True,
    "one_run": True, "one_verified_scoped_episode": True, "run_id": run_id,
}
(root / "proof.json").write_text(json.dumps(proof, indent=2) + "\n")
