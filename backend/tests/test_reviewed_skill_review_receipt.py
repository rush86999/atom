"""Review decisions must retain one original durable operation receipt."""
import pytest
from core.models import AuditLog
from tests.test_reviewed_skill_apply_authority import memory_env, _reviewed_env
from tests.test_reviewed_executable_skill import review_env, _autodev_client, _pending_candidate


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_review_decision_has_one_atomic_receipt(review_env, decision):
    env = review_env
    row = _pending_candidate(env, name="decision_receipt")
    client = _autodev_client(env, user=env["user"])
    response = client.post(f"/api/autodev/skills/{row.id}/{decision}?operation_id=receipt-one")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data.get("operation_id") and data.get("audit_id"), response.text
    with env["factory"]() as fresh:
        assert fresh.query(AuditLog).filter(AuditLog.id == data["audit_id"]).count() == 1


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_same_review_operation_replays_without_another_revision(review_env, decision):
    env = review_env
    row = _pending_candidate(env, name="decision_replay")
    client = _autodev_client(env, user=env["user"])
    url = f"/api/autodev/skills/{row.id}/{decision}?operation_id=replay-one"
    first = client.post(url)
    assert first.status_code == 200, first.text
    second = client.post(url)
    assert second.status_code == 200, second.text
    assert second.json()["data"].get("already_applied") is True, second.text
    assert second.json()["data"].get("review_revision") == first.json()["data"].get("review_revision")
