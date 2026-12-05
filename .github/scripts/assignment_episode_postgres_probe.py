import hashlib
import json
import os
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
with engine.begin() as connection:
    connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    version=connection.scalar(text("SHOW server_version"))
Base.metadata.create_all(engine)
sessions=sessionmaker(bind=engine,expire_on_commit=False)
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

def session_dependency():
    with sessions() as db:
        yield db

core.database.get_db_session=sessions
app=FastAPI()
app.include_router(router)
app.dependency_overrides[get_db]=session_dependency
app.dependency_overrides[get_current_user]=lambda:owner
source=root/"eligibility.txt"
source.write_text("Subject: record-2\nStatus: active\n")
request={"agent_id":"agent","objective":"Prepare a source-backed eligibility presentation",
    "conversation_id":"postgres-episode-proof","idempotency_key":"postgres-episode-proof",
    "sources":[{"kind":"document","path":str(source)}],
    "deliverables":[{"kind":"presentation","description":"Eligibility deck",
    "content":"Slide 1: Findings\n- Subject: record-2\n- Status: active\n\nSlide 2: Sources\n- eligibility.txt"}]}
with TestClient(app) as client:
    outcomes=[client.post("/api/assignments",json=request) for _ in range(2)]
    for result in outcomes:
        assert result.status_code==200,(result.status_code,result.text[:1000])
initial,replay=(r.json() for r in outcomes)
assert initial["run_id"]==replay["run_id"]
assert initial["assignment"]["assignment"]["status"]=="completed"
with sessions() as db:
    run=db.get(GoalRun,initial["run_id"])
    episode,=db.query(AgentEpisode).all()
    checks={"postgres_version":version,"same_run":True,"exact_run_link":episode.metadata_json["assignment_run_id"]==run.id,
        "exact_scope":(episode.agent_id,episode.tenant_id,episode.workspace_id)==(run.agent_id,run.tenant_id,run.workspace_id),
        "episode_passed":episode.status=="completed" and episode.success,
        "constitutional_unmeasured":episode.constitutional_score is None,
        "efficiency_unmeasured":episode.step_efficiency is None,
        "one_episode":True}
assert all(checks.values())
(root/"proof.json").write_text(json.dumps(checks,indent=2)+"\n")
print(json.dumps(checks))
