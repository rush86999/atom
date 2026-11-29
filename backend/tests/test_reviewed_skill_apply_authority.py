"""Public apply boundary: current actor must survive entry-to-write races.

Only auth transport and import scanner are doubled. Real route, reviewed
candidate, DB rows and package generation; no generated skill execution.
"""
import pytest

from core.models import Skill, SkillExecution, User
from tests.test_reviewed_improvement_apply import env as _reviewed_env
from tests.test_reviewed_executable_skill import (
    review_env, _autodev_client, _pending_candidate,
)


@pytest.mark.parametrize("surface", ["apply", "apply-executable"])
@pytest.mark.parametrize("disable", [False, True])
def test_current_actor_at_apply_boundary(review_env, monkeypatch, surface, disable):
    from api import autodev_review_routes as routes

    env = review_env
    candidate = _pending_candidate(env, name="authority_boundary")
    client = _autodev_client(env, user=env["user"])
    reviewed = client.post(f"/api/autodev/skills/{candidate.id}/approve")
    assert reviewed.status_code == 200, reviewed.text
    original = routes.apply_reviewed_skill
    observed = []

    async def race(db, row, **kwargs):
        # Route authorization has completed. Release its read snapshot, then
        # commit the peer authority change before the production consumer.
        db.rollback()
        if disable:
            with env["factory"]() as peer:
                assert peer.query(User).filter(User.id == "reviewer").update(
                    {"is_active": False}, synchronize_session=False) == 1
                peer.commit()
        observed.append(True)
        return await original(db, row, **kwargs)

    monkeypatch.setattr(routes, "apply_reviewed_skill", race)
    response = client.post(f"/api/autodev/skills/{candidate.id}/{surface}")
    assert observed == [True], response.text
    env["db"].expire_all()
    if disable:
        assert response.status_code in (403, 409), response.text
        assert env["db"].query(Skill).count() == 0
        assert env["db"].query(SkillExecution).count() == 0
        assert not list(env["tmp_path"].rglob("SKILL.md"))
        env["db"].refresh(candidate)
        assert candidate.validation_status == "validated"
    else:
        assert response.status_code == 200, response.text
        assert response.json()["data"]["status"] == "promoted"
        assert env["db"].query(Skill).count() == 1
        assert list(env["tmp_path"].rglob("SKILL.md"))
