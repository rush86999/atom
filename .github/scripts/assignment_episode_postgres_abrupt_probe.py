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
    with (root / "crash-worker.log").open("w") as log:
        worker = subprocess.run([sys.executable, __file__, "worker"], stdout=log,
                                stderr=subprocess.STDOUT, timeout=75)
    assert worker.returncode == 79, worker.returncode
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
    from core import episode_service
    original = episode_service.stage_assignment_completion_episode

    def exit_after_flush(db, run, assignment):
        original(db, run, assignment)
        db.flush()
        assert db.query(AgentEpisode).count() == 1
        with (root / "before-exit.json").open("w") as marker:
            json.dump({"run_id": run.id, "pid": os.getpid(), "flushed_episode": True}, marker)
            marker.flush()
            os.fsync(marker.fileno())
        os._exit(79)

    episode_service.stage_assignment_completion_episode = exit_after_flush
    with TestClient(app) as client:
        client.post("/api/assignments", json=request)
    raise AssertionError("did not reach the pre-commit fault boundary")

assert mode == "reader"
marker = json.loads((root / "before-exit.json").read_text())
assert marker["flushed_episode"] and marker["pid"] != os.getpid()
run_id = marker["run_id"]
with sessions() as session:
    run, = session.query(GoalRun).all()
    assert run.id == run_id and run.status != "achieved"
    lifecycle = run.parameters["task_lifecycle"]
    assert lifecycle["assignment"]["status"] != "completed"
    assert session.query(AgentEpisode).count() == 0
    operations = [op["operation_id"] for op in lifecycle["operations"]]
    assert operations
with TestClient(app) as client:
    status = client.post(f"/api/assignments/{run_id}/advance", json={
        "use_model": False, "max_adaptations": 0,
    })
    assert status.status_code == 200, status.status_code
    assert status.json()["assignment"]["assignment"]["status"] == "completed"
    readback = client.get(f"/api/assignments/{run_id}")
    assert readback.status_code == 200
    assert readback.json()["assignment"]["status"] == "completed"
with sessions() as session:
    run, = session.query(GoalRun).all()
    episode, = session.query(AgentEpisode).all()
    version = session.scalar(text("SHOW server_version"))
    assert run.id == run_id == episode.metadata_json["assignment_run_id"]
    assert run.status == "achieved" and episode.success and episode.status == "completed"
    assert (episode.agent_id, episode.tenant_id, episode.workspace_id) == (
        run.agent_id, run.tenant_id, run.workspace_id)
    assert operations == [op["operation_id"] for op in run.parameters["task_lifecycle"]["operations"]]
    assert episode.constitutional_score is None and episode.step_efficiency is None
proof = {"postgres_version": version, "exit_after_episode_flush": 79,
         "no_terminal_state_or_episode_before_recovery": True,
         "fresh_advance_and_readback": True, "original_operations_preserved": len(operations),
         "one_verified_scoped_episode": True, "run_id": run_id}
(root / "proof.json").write_text(json.dumps(proof, indent=2) + "\n")
