"""Ordinary reviewer view: complete content, scope and stale-view refusal."""
import pytest
from core.models import AuditLog
from tests.test_reviewed_skill_apply_authority import memory_env, _reviewed_env
from tests.test_reviewed_executable_skill import review_env, _autodev_client, _pending_candidate


@pytest.mark.parametrize("role,expected", [("team_lead", 0), ("workspace_admin", 0), ("admin", 1)])
def test_missing_workspace_does_not_expand_workspace_reviewer_read(review_env, role, expected):
    env = review_env
    _pending_candidate(env, name="view_scope")
    env["user"].role = role
    env["user"].workspace_id = None
    env["db"].commit()
    response = _autodev_client(env, user=env["user"]).get('/api/autodev/candidates?status=pending')
    assert response.status_code == 200, response.text
    assert len(response.json()["data"]["candidates"]) == expected


def test_complete_skill_view_has_bound_version(review_env):
    env = review_env
    code = 'def execute(inputs):\n' + '    # complete review context\n' * 200 + '    return 3\n'
    row = _pending_candidate(env, name="complete_view", code=code)
    response = _autodev_client(env, user=env["user"]).get('/api/autodev/candidates?status=pending')
    assert response.status_code == 200, response.text
    candidate = response.json()["data"]["candidates"][0]
    assert candidate["id"] == row.id and candidate["code"] == code
    assert candidate["code_complete"] is True and candidate["review_version"]


def test_review_context_uses_server_principal(review_env):
    env = review_env
    response = _autodev_client(env, user=env["user"]).get('/api/autodev/candidates?status=pending')
    assert response.status_code == 200, response.text
    assert response.json()["data"].get("review_context") == {
        "principal_id": env["user"].id, "tenant_id": env["tenant"].id,
        "workspace_id": env["workspace"].id}


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_explicit_stale_view_cannot_be_acknowledged_as_current(review_env, decision):
    env = review_env
    row = _pending_candidate(env, name="stale_view")
    client = _autodev_client(env, user=env["user"])
    version = '0' * 64  # Syntactically valid, never minted by this fixture.
    response = client.post(f'/api/autodev/skills/{row.id}/{decision}', params={
        'operation_id': 'view-refusal', 'expected_review_version': version})
    assert response.status_code == 409, response.text
    env["db"].refresh(row)
    assert row.validation_status == "pending"
    assert env["db"].query(AuditLog).count() == 0
