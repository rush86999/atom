"""A failed rollback must not replace the safe lost-confirmation response."""
import pytest
from core.models import AuditLog
from tests.test_reviewed_skill_apply_authority import memory_env, _reviewed_env
from tests.test_reviewed_executable_skill import review_env, _autodev_client, _pending_candidate


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_lost_confirmation_and_rollback_failure_stays_typed(review_env, monkeypatch, caplog, decision):
    env = review_env
    row = _pending_candidate(env, name="rollback_diagnostic")
    client = _autodev_client(env, user=env["user"])
    commit, rollback = env["db"].commit, env["db"].rollback
    committed = []
    marker = "SYNTHETIC_PRIVATE_ROLLBACK_DIAGNOSTIC"
    def lose_confirmation():
        commit()
        committed.append(True)
        raise ConnectionError(marker)
    def unavailable_rollback():
        if committed: raise OSError(marker)
        rollback()
    monkeypatch.setattr(env["db"], "commit", lose_confirmation)
    monkeypatch.setattr(env["db"], "rollback", unavailable_rollback)
    url = f"/api/autodev/skills/{row.id}/{decision}?operation_id=rollback-diagnostic"
    response = client.post(url)
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["verification"]["effect"] == "unknown"
    assert marker not in response.text and marker not in caplog.text
    assert committed == [True]
    monkeypatch.setattr(env["db"], "commit", commit)
    monkeypatch.setattr(env["db"], "rollback", rollback)
    reconciled = client.post(url)
    assert reconciled.status_code == 200, reconciled.text
    assert reconciled.json()["data"]["already_applied"] is True
    with env["factory"]() as fresh: assert fresh.query(AuditLog).count() == 1
