"""Public feedback must use the caller's current scope, never default authority."""
from types import SimpleNamespace
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, update
from sqlalchemy.orm import sessionmaker
from api.agent_routes import router
from core.auth import get_current_user
from core.database import get_db
from core.models import User, AgentRegistry, AgentFeedback
from core.agent_governance_service import AgentGovernanceService

@pytest.fixture
def feedback_world(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/feedback.db", connect_args={"check_same_thread": False})
    for table in [User.__table__, AgentRegistry.__table__, AgentFeedback.__table__]:
        table.create(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as db:
        actor = User(id="reviewer", email="reviewer@example.invalid", first_name="Test", last_name="Reviewer", role="member", status="active", is_active=True, tenant_id="account-own", workspace_id="workspace-own")
        db.add(actor)
        db.add_all([
            AgentRegistry(id="own-agent", name="Own", category="operations", module_path="test", class_name="Test", status="student", tenant_id="account-own", workspace_id="workspace-own"),
            AgentRegistry(id="foreign-agent", name="Foreign", category="operations", module_path="test", class_name="Test", status="student", tenant_id="account-foreign", workspace_id="default"),
        ])
        db.commit()
    async def no_external_adjudication(self, feedback):
        # Keep real route/service lookup and durable submission. This scope
        # negative does not qualify model adjudication or confidence updates.
        feedback.ai_reasoning = "Controlled adjudication not exercised"
    monkeypatch.setattr(AgentGovernanceService, "_adjudicate_feedback", no_external_adjudication)
    app = FastAPI(); app.include_router(router)
    def own_db():
        with Session() as db: yield db
    app.dependency_overrides[get_db] = own_db
    app.dependency_overrides[get_current_user] = lambda: actor
    with TestClient(app, raise_server_exceptions=False) as client:
        yield SimpleNamespace(client=client, Session=Session, actor=actor)
    engine.dispose()

def submit(world, agent):
    return world.client.post(f"/api/agents/{agent}/feedback", json={"original_output":"Synthetic result", "user_correction":"thumbs_up", "input_context":"Synthetic context"})

def test_own_nondefault_workspace_feedback_is_accepted(feedback_world):
    response = submit(feedback_world, "own-agent")
    assert response.status_code == 200, response.text
    with feedback_world.Session() as db:
        rows = db.query(AgentFeedback).all()
        assert len(rows) == 1
        assert rows[0].agent_id == "own-agent"
        assert rows[0].tenant_id == "account-own"

def test_foreign_default_workspace_feedback_is_refused(feedback_world):
    response = submit(feedback_world, "foreign-agent")
    assert response.status_code == 404, response.text
    with feedback_world.Session() as db:
        assert db.query(AgentFeedback).count() == 0

@pytest.mark.parametrize("peer_change", [
    {"is_active": False},
    {"tenant_id": "account-moved"},
    {"workspace_id": "workspace-moved"},
])
def test_stale_authenticated_principal_cannot_submit_after_authority_change(feedback_world, peer_change):
    # Start with a target that the legacy default constructor accepts, then
    # change only durable authority. The request retains the old principal.
    feedback_world.actor.workspace_id = "default"
    with feedback_world.Session() as db:
        db.execute(update(User).where(User.id == "reviewer").values(workspace_id="default"))
        db.execute(update(AgentRegistry).where(AgentRegistry.id == "foreign-agent").values(tenant_id="account-own"))
        db.commit()
    with feedback_world.Session() as peer:
        peer.execute(update(User).where(User.id == "reviewer").values(**peer_change))
        peer.commit()
    response = submit(feedback_world, "foreign-agent")
    assert response.status_code in (401, 403, 404, 409), response.text
    with feedback_world.Session() as db:
        assert db.query(AgentFeedback).count() == 0
