"""Lost database confirmation must not delete a committed skill package."""
from pathlib import Path
import pytest
from core.auto_dev.models import SkillCandidate
from core.models import Skill, SkillExecution
from tests.test_reviewed_skill_apply_authority import memory_env, _reviewed_env
from tests.test_reviewed_executable_skill import review_env, _autodev_client, _pending_candidate


@pytest.mark.parametrize("surface", ["apply", "apply-executable"])
def test_lost_commit_confirmation_preserves_committed_package(review_env, monkeypatch, surface):
    env = review_env
    candidate = _pending_candidate(env, name="lost_confirmation")
    client = _autodev_client(env, user=env["user"])
    assert client.post(f"/api/autodev/skills/{candidate.id}/approve").status_code == 200
    real_commit = env["db"].commit
    calls = []

    def commit_then_lose_confirmation():
        real_commit()
        calls.append(True)
        raise ConnectionError("synthetic commit confirmation unavailable")

    monkeypatch.setattr(env["db"], "commit", commit_then_lose_confirmation)
    # Freeze actual product behavior separately from the durable invariant.
    # This checkpoint does not treat a raised error as a verified rollback.
    with pytest.raises(ConnectionError, match="synthetic commit confirmation"):
        client.post(f"/api/autodev/skills/{candidate.id}/{surface}")
    assert calls == [True]
    with env["factory"]() as fresh:
        row = fresh.get(SkillCandidate, candidate.id)
        assert row.validation_status == "promoted"
        assert fresh.query(Skill).count() == 1
        assert fresh.query(SkillExecution).count() == 1
        applied = row.validation_result["applied"]
        package = Path(applied["package_path"]) / "SKILL.md"
        assert package.is_file(), "committed skill package was deleted after lost confirmation"
