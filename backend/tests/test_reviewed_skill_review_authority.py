"""Public review decisions must not borrow revoked entry authority."""
import pytest
from core.auto_dev.models import SkillCandidate
from core.models import User, Skill, SkillExecution
from tests.test_reviewed_skill_apply_authority import memory_env, _reviewed_env
from tests.test_reviewed_executable_skill import review_env, _autodev_client, _pending_candidate


@pytest.mark.parametrize("decision", ["approve", "reject"])
@pytest.mark.parametrize("change", [None, "disabled", "demoted", "suspended", "tenant", "workspace", "deleted"])
def test_reviewer_authority_is_current_at_review_write(review_env, monkeypatch, decision, change):
    from api import autodev_review_routes as routes
    env = review_env
    row = _pending_candidate(env, name="review_authority")
    client = _autodev_client(env, user=env["user"])
    original = routes._candidate_agent
    calls = []

    def authorize_then_peer_disables(db, tenant, user, candidate):
        agent = original(db, tenant, user, candidate)
        db.rollback()
        if change:
            with env["factory"]() as peer:
                actor = peer.get(User, "reviewer")
                if change == "disabled": actor.is_active = False
                elif change == "demoted": actor.role = "member"
                elif change == "suspended": actor.status = "suspended"
                elif change == "tenant": actor.tenant_id = "changed-tenant"
                elif change == "workspace": actor.workspace_id = "changed-workspace"
                elif change == "deleted": peer.delete(actor)
                peer.commit()
        calls.append(True)
        return agent

    monkeypatch.setattr(routes, "_candidate_agent", authorize_then_peer_disables)
    response = client.post(f"/api/autodev/skills/{row.id}/{decision}")
    assert calls == [True], response.text
    with env["factory"]() as fresh:
        saved = fresh.get(SkillCandidate, row.id)
        assert fresh.query(Skill).count() == fresh.query(SkillExecution).count() == 0
        if change:
            assert response.status_code in (403, 409), response.text
            assert saved.validation_status == "pending"
            assert not (saved.validation_result or {}).get("review")
            actor = fresh.get(User, "reviewer")
            if change == "deleted": assert actor is None
            elif change == "disabled": assert actor.is_active is False
            elif change == "demoted": assert actor.role == "member"
            elif change == "suspended": assert actor.status == "suspended"
            elif change == "tenant": assert actor.tenant_id == "changed-tenant"
            elif change == "workspace": assert actor.workspace_id == "changed-workspace"
        else:
            assert response.status_code == 200, response.text
            assert saved.validation_status == ("validated" if decision == "approve" else "rejected")


@pytest.mark.parametrize("decision", ["approve", "reject"])
@pytest.mark.parametrize("field,value", [
    ("skill_name", "peer-name"), ("skill_description", "peer-description"),
    ("generated_code", "def execute(inputs): return 7"),
    ("source_episode_id", "peer-episode"),
    ("failure_pattern", {"failure_summary": "peer material"}),
    ("validation_result", {"sandbox": "peer result"}),
])
def test_peer_material_after_entry_snapshot_is_preserved(review_env, monkeypatch, decision, field, value):
    from api import autodev_review_routes as routes
    env = review_env
    row = _pending_candidate(env, name="review_material")
    client = _autodev_client(env, user=env["user"])
    original = routes._candidate_agent
    def peer_changes_material(db, tenant, user, candidate):
        agent = original(db, tenant, user, candidate)
        db.rollback()
        with env["factory"]() as peer:
            setattr(peer.get(SkillCandidate, row.id), field, value)
            peer.commit()
        return agent
    monkeypatch.setattr(routes, "_candidate_agent", peer_changes_material)
    response = client.post(f"/api/autodev/skills/{row.id}/{decision}")
    assert response.status_code == 409, response.text
    with env["factory"]() as fresh:
        saved = fresh.get(SkillCandidate, row.id)
        assert getattr(saved, field) == value
        assert saved.validation_status == "pending"
        assert not (saved.validation_result or {}).get("review")
