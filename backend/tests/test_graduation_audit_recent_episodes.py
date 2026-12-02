"""Current-tier audit output retains real scoped episode evidence.

Mounted public route + SQLite; principal dependency and unrelated memory/POMDP
initialization are doubled. This is not canonical-auth or promotion acceptance.
"""
from datetime import datetime, timedelta, timezone
import pytest
import core.agent_graduation_service as graduation
from core.models import AgentEpisode, AgentStatus, AuditLog
from tests.test_graduation_readiness_tenant_scoping import db_session, make_agent, make_client, make_user

@pytest.fixture(autouse=True)
def no_optional_memory(monkeypatch):
    monkeypatch.setattr(graduation, "get_lancedb_handler", lambda: None)
    monkeypatch.setattr(graduation, "POMDP_AVAILABLE", False)

def add_episode(db, agent, identifier, maturity="intern", offset=0, tenant="company", workspace="ws-a"):
    db.add(AgentEpisode(id=identifier, agent_id=agent.id, tenant_id=tenant,
        workspace_id=workspace, task_description=identifier, maturity_at_time=maturity,
        outcome="success", status="completed", success=True,
        human_intervention_count=0, constitutional_score=1.0,
        started_at=datetime(2026, 12, 1, tzinfo=timezone.utc)+timedelta(seconds=offset), metadata_json={}))

def snapshot(db, agent):
    return (db.query(AgentEpisode).count(), db.query(AuditLog).count(), agent.status,
            [(e.id, e.maturity_at_time, e.task_description) for e in db.query(AgentEpisode).order_by(AgentEpisode.id)])

@pytest.mark.parametrize("status", ["intern", AgentStatus.INTERN], ids=["stored-string", "cached-enum"])
def test_public_audit_current_tier_is_not_empty(db_session, status):
    user=make_user(db_session,"recent-reader","company","ws-a")
    agent=make_agent(db_session,"company",status=status,workspace_id="ws-a")
    add_episode(db_session,agent,"current-evidence")
    db_session.commit()
    before=snapshot(db_session,agent)
    with make_client(db_session,user) as client:
        response=client.get(f"/api/episodes/graduation/audit/{agent.id}")
    assert response.status_code==200, response.text
    body=response.json()
    assert body["total_episodes"]==1 and body["episodes_by_maturity"]=={"intern":1}
    assert body["current_maturity"]=="intern"
    assert [e["id"] for e in body["recent_episodes"]]==["current-evidence"]
    assert snapshot(db_session,agent)==before

@pytest.mark.parametrize("foreign", ["workspace", "tenant"])
def test_recent_limit_and_order_preserve_scope_and_other_tiers(db_session, foreign):
    user=make_user(db_session,"ordered-reader","company","ws-a")
    agent=make_agent(db_session,"company",status=AgentStatus.INTERN,workspace_id="ws-a")
    for i in range(12): add_episode(db_session,agent,f"current-{i:02}",offset=i)
    add_episode(db_session,agent,"prior-tier",maturity="student",offset=100)
    add_episode(db_session,agent,"foreign-evidence",offset=200,
        tenant="peer" if foreign=="tenant" else "company",
        workspace="ws-b" if foreign=="workspace" else "ws-a")
    db_session.commit()
    before=snapshot(db_session,agent)
    with make_client(db_session,user) as client:
        response=client.get(f"/api/episodes/graduation/audit/{agent.id}")
    assert response.status_code==200,response.text
    body=response.json()
    assert body["total_episodes"]==13
    assert body["episodes_by_maturity"]=={"student":1,"intern":12}
    assert [e["id"] for e in body["recent_episodes"]]==[f"current-{i:02}" for i in range(11,1,-1)]
    assert "foreign-evidence" not in response.text and "prior-tier" not in str(body["recent_episodes"])
    assert snapshot(db_session,agent)==before

@pytest.mark.parametrize("foreign", ["workspace", "tenant", "missing"])
def test_audit_missing_or_foreign_target_is_not_disclosed(db_session, foreign):
    user=make_user(db_session,"scope-reader","company","ws-a")
    agent=make_agent(db_session,"peer" if foreign=="tenant" else "company",
        workspace_id="ws-b" if foreign=="workspace" else "ws-a")
    target="missing" if foreign=="missing" else agent.id
    with make_client(db_session,user) as client:
        response=client.get(f"/api/episodes/graduation/audit/{target}")
    assert response.status_code==404
    assert db_session.query(AgentEpisode).count()==0


def test_empty_current_tier_remains_empty_without_promoting(db_session):
    user=make_user(db_session,"empty-reader","company","ws-a")
    agent=make_agent(db_session,"company",status=AgentStatus.SUPERVISED,workspace_id="ws-a")
    add_episode(db_session,agent,"old-intern")
    db_session.commit()
    before=snapshot(db_session,agent)
    with make_client(db_session,user) as client:
        response=client.get(f"/api/episodes/graduation/audit/{agent.id}")
    assert response.status_code==200,response.text
    body=response.json()
    assert body["current_maturity"]=="supervised" and body["recent_episodes"]==[]
    assert body["episodes_by_maturity"]=={"intern":1}
    assert snapshot(db_session,agent)==before
