"""Current applying principal policy, using independent file-backed sessions."""
import pytest
from core.models import User, Workspace, Skill
from tests.test_reviewed_skill_apply_authority import memory_env, _reviewed_env
from tests.test_reviewed_executable_skill import review_env, _autodev_client, _pending_candidate


@pytest.mark.parametrize("surface", ["apply", "apply-executable"])
@pytest.mark.parametrize("role", ["admin", "workspace_admin", "team_lead"])
def test_existing_within_tenant_cross_workspace_policy(review_env, surface, role):
    env = review_env
    candidate = _pending_candidate(env, name="policy_scope")
    client = _autodev_client(env, user=env["user"])
    assert client.post(f"/api/autodev/skills/{candidate.id}/approve").status_code == 200
    db = env["db"]
    db.add(Workspace(id="second-workspace", name="Second", tenant_id=env["tenant"].id))
    actor = db.get(User, "reviewer")
    actor.role = role
    actor.workspace_id = "second-workspace"
    db.commit()
    current_client = _autodev_client(env, user=actor)
    response = current_client.post(f"/api/autodev/skills/{candidate.id}/{surface}")
    assert response.status_code == (200 if role == "admin" else 403), response.text
    assert db.query(Skill).count() == (1 if role == "admin" else 0)


@pytest.mark.parametrize("surface", ["apply", "apply-executable"])
def test_explicit_applicant_is_not_replaced_with_original_reviewer(review_env, surface):
    env = review_env
    candidate = _pending_candidate(env, name="different_applicant")
    client = _autodev_client(env, user=env["user"])
    assert client.post(f"/api/autodev/skills/{candidate.id}/approve").status_code == 200
    db = env["db"]
    db.get(User, "reviewer").is_active = False
    actor = User(id="applicant", email="applicant@example.invalid", hashed_password="synthetic",
                 first_name="Current", last_name="Applicant", role="team_lead",
                 status="active", is_active=True, tenant_id=env["tenant"].id,
                 workspace_id=env["workspace"].id)
    db.add(actor)
    db.commit()
    applicant = _autodev_client(env, user=actor)
    response = applicant.post(f"/api/autodev/skills/{candidate.id}/{surface}")
    assert response.status_code == 200, response.text
    assert db.query(Skill).count() == 1
