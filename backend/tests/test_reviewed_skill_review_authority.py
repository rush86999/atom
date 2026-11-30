"""Public review decisions must not borrow revoked entry authority."""
import pytest
from core.auto_dev.models import SkillCandidate
from core.models import User, Skill, SkillExecution
from tests.test_reviewed_skill_apply_authority import memory_env, _reviewed_env
from tests.test_reviewed_executable_skill import review_env, _autodev_client, _pending_candidate


@pytest.mark.parametrize("decision", ["approve", "reject"])
@pytest.mark.parametrize("disable", [False, True])
def test_reviewer_authority_is_current_at_review_write(review_env, monkeypatch, decision, disable):
    from api import autodev_review_routes as routes
    env = review_env
    row = _pending_candidate(env, name="review_authority")
    client = _autodev_client(env, user=env["user"])
    original = routes._candidate_agent
    calls = []

    def authorize_then_peer_disables(db, tenant, user, candidate):
        agent = original(db, tenant, user, candidate)
        db.rollback()
        if disable:
            with env["factory"]() as peer:
                peer.query(User).filter(User.id == user.id).update(
                    {"is_active": False}, synchronize_session=False)
                peer.commit()
        calls.append(True)
        return agent

    monkeypatch.setattr(routes, "_candidate_agent", authorize_then_peer_disables)
    response = client.post(f"/api/autodev/skills/{row.id}/{decision}")
    assert calls == [True], response.text
    with env["factory"]() as fresh:
        saved = fresh.get(SkillCandidate, row.id)
        assert fresh.query(Skill).count() == fresh.query(SkillExecution).count() == 0
        if disable:
            assert response.status_code in (403, 409), response.text
            assert saved.validation_status == "pending"
            assert not (saved.validation_result or {}).get("review")
            assert fresh.get(User, "reviewer").is_active is False
        else:
            assert response.status_code == 200, response.text
            assert saved.validation_status == ("validated" if decision == "approve" else "rejected")
