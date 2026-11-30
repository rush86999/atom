"""New receipt-backed reviews cannot become permission through binding alone."""
import pytest
from core.models import AuditLog, Skill, SkillExecution
from core.auto_dev.models import SkillCandidate
import copy
from tests.test_reviewed_skill_apply_authority import memory_env, _reviewed_env
from tests.test_reviewed_executable_skill import review_env, _autodev_client, _pending_candidate


@pytest.mark.parametrize("surface", ["apply", "apply-executable"])
@pytest.mark.parametrize("fault", [None, "missing", "scope", "metadata", "root_locator", "all_locators"])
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
            else:
                saved = peer.get(SkillCandidate, candidate.id)
                document = copy.deepcopy(saved.validation_result)
                document.pop("review_decision_operation", None)
                if fault == "all_locators":
                    document["review"].pop("decision_operation_id", None)
                saved.validation_result = document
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


@pytest.mark.parametrize("surface", ["apply", "apply-executable"])
def test_losing_audit_claim_refuses_before_install(review_env, monkeypatch, surface):
    from sqlalchemy.orm import Query
    env = review_env
    candidate = _pending_candidate(env, name="audit_claim")
    client = _autodev_client(env, user=env["user"])
    reviewed = client.post(f"/api/autodev/skills/{candidate.id}/approve")
    assert reviewed.status_code == 200, reviewed.text
    original = Query.update
    calls = []
    def lose_audit_claim(query, values, *args, **kwargs):
        if query.column_descriptions[0].get("entity") is AuditLog:
            calls.append(True)
            return 0  # Injected losing CAS, not a PostgreSQL concurrency claim.
        return original(query, values, *args, **kwargs)
    monkeypatch.setattr(Query, "update", lose_audit_claim)
    response = client.post(f"/api/autodev/skills/{candidate.id}/{surface}")
    assert response.status_code == 409 and calls == [True], response.text
    with env["factory"]() as fresh:
        assert fresh.get(SkillCandidate, candidate.id).validation_status == "validated"
        assert fresh.query(Skill).count() == fresh.query(SkillExecution).count() == 0
        assert fresh.query(AuditLog).count() == 1
    assert not list(env["tmp_path"].rglob("SKILL.md"))


@pytest.mark.parametrize("surface", ["apply", "apply-executable"])
@pytest.mark.parametrize("remove_audit", [False, True])
def test_promoted_replay_still_requires_original_review(review_env, surface, remove_audit):
    env = review_env
    candidate = _pending_candidate(env, name="promoted_witness")
    client = _autodev_client(env, user=env["user"])
    reviewed = client.post(f"/api/autodev/skills/{candidate.id}/approve")
    assert reviewed.status_code == 200, reviewed.text
    first = client.post(f"/api/autodev/skills/{candidate.id}/{surface}")
    assert first.status_code == 200, first.text
    if remove_audit:
        with env["factory"]() as peer:
            peer.delete(peer.get(AuditLog, reviewed.json()["data"]["audit_id"]))
            peer.commit()
    replay = client.post(f"/api/autodev/skills/{candidate.id}/{surface}")
    assert replay.status_code == (409 if remove_audit else 200), replay.text
    if not remove_audit:
        assert replay.json()["data"]["already_applied"] is True
        assert replay.json()["data"]["skill_id"] == first.json()["data"]["skill_id"]
    assert env["db"].query(Skill).count() == env["db"].query(SkillExecution).count() == 1
