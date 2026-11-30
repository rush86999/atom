"""New receipt-backed reviews cannot become permission through binding alone."""
import pytest
from core.models import AuditLog, Skill, SkillExecution
from tests.test_reviewed_skill_apply_authority import memory_env, _reviewed_env
from tests.test_reviewed_executable_skill import review_env, _autodev_client, _pending_candidate


@pytest.mark.parametrize("surface", ["apply", "apply-executable"])
@pytest.mark.parametrize("fault", [None, "missing", "scope", "metadata"])
def test_apply_requires_original_review_receipt(review_env, surface, fault):
    env = review_env
    candidate = _pending_candidate(env, name="apply_review_receipt")
    client = _autodev_client(env, user=env["user"])
    reviewed = client.post(f"/api/autodev/skills/{candidate.id}/approve?operation_id=apply-review")
    assert reviewed.status_code == 200, reviewed.text
    audit_id = reviewed.json()["data"]["audit_id"]
    if fault:
        with env["factory"]() as peer:
            audit = peer.get(AuditLog, audit_id)
            if fault == "missing": peer.delete(audit)
            elif fault == "scope": audit.workspace_id = "wrong-workspace"
            elif fault == "metadata": audit.metadata_json = "{}"
            peer.commit()
    response = client.post(f"/api/autodev/skills/{candidate.id}/{surface}")
    if fault:
        assert response.status_code in (409, 503), response.text
        assert env["db"].query(Skill).count() == 0
        assert env["db"].query(SkillExecution).count() == 0
        assert not list(env["tmp_path"].rglob("SKILL.md"))
    else:
        assert response.status_code == 200, response.text
        assert env["db"].query(Skill).count() == 1
