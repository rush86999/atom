"""Exact receipt recovery, current authority and safe uncertainty twins."""
import json
import pytest
from core.auto_dev.models import SkillCandidate
from core.models import AuditLog, User
from tests.test_reviewed_skill_apply_authority import memory_env, _reviewed_env
from tests.test_reviewed_executable_skill import review_env, _autodev_client, _pending_candidate


@pytest.mark.parametrize("decision", ["approve", "reject"])
@pytest.mark.parametrize("fault", ["missing_audit", "wrong_audit", "target_change", "authority", "opposite"])
def test_review_replay_refuses_unverified_or_changed_decision(review_env, decision, fault):
    env = review_env
    row = _pending_candidate(env, name="receipt_fault")
    client = _autodev_client(env, user=env["user"])
    url = f"/api/autodev/skills/{row.id}/{decision}?operation_id=receipt-fault"
    first = client.post(url)
    assert first.status_code == 200, first.text
    original = first.json()["data"]
    with env["factory"]() as peer:
        if fault == "missing_audit": peer.delete(peer.get(AuditLog, original["audit_id"]))
        elif fault == "wrong_audit": peer.get(AuditLog, original["audit_id"]).workspace_id = "wrong-workspace"
        elif fault == "target_change": peer.get(SkillCandidate, row.id).generated_code = "def execute(inputs): return 999"
        elif fault == "authority": peer.get(User, "reviewer").is_active = False
        peer.commit()
    if fault == "opposite":
        url = url.replace("/" + decision + "?", "/" + ("reject" if decision == "approve" else "approve") + "?")
    response = client.post(url)
    expected = 403 if fault == "authority" else 409 if fault == "opposite" else 503
    assert response.status_code == expected, response.text
    if expected == 503:
        assert response.json()["detail"]["verification"]["effect"] == "committed"
    with env["factory"]() as fresh:
        saved = fresh.get(SkillCandidate, row.id)
        assert saved.validation_status == original["status"]
        assert (saved.validation_result or {}).get("review", {}).get("review_revision", 0) == original["review_revision"]
        assert fresh.query(AuditLog).count() == (0 if fault == "missing_audit" else 1)


@pytest.mark.parametrize("decision", ["approve", "reject"])
@pytest.mark.parametrize("fault", ["lost_commit", "lost_integrity", "rollback", "readback"])
def test_review_commit_truth_and_reconciliation(review_env, monkeypatch, decision, fault):
    import core.reviewed_improvement as service
    from sqlalchemy.exc import IntegrityError
    env = review_env
    row = _pending_candidate(env, name="commit_fault")
    client = _autodev_client(env, user=env["user"])
    url = f"/api/autodev/skills/{row.id}/{decision}?operation_id=commit-fault"
    commit = env["db"].commit
    inspector = service._inspect_skill_review_receipt
    marker = "SYNTHETIC_PRIVATE_REVIEW_DIAGNOSTIC"
    if fault == "readback":
        monkeypatch.setattr(service, "_inspect_skill_review_receipt", lambda *a, **k: ("unavailable", None))
    else:
        def broken_commit():
            if fault in ("lost_commit", "lost_integrity"):
                commit()
                if fault == "lost_commit":
                    raise ConnectionError(marker)
                raise IntegrityError("synthetic SQL " + marker, {"value": marker}, RuntimeError(marker))
            raise IntegrityError("synthetic SQL " + marker, {"value": marker}, RuntimeError(marker))
        monkeypatch.setattr(env["db"], "commit", broken_commit)
    if fault == "lost_integrity":
        monkeypatch.setattr(service, "_inspect_skill_review_receipt", lambda *a, **k: ("unavailable", None))
    response = client.post(url)
    assert response.status_code == (409 if fault == "rollback" else 503), response.text
    assert marker not in response.text and "synthetic SQL" not in response.text
    assert response.json()["detail"]["verification"]["effect"] == {
        "rollback": "none", "lost_commit": "unknown", "lost_integrity": "unknown", "readback": "committed"}[fault]
    with env["factory"]() as fresh:
        assert fresh.query(AuditLog).count() == (0 if fault == "rollback" else 1)
        assert fresh.get(SkillCandidate, row.id).validation_status == (
            "pending" if fault == "rollback" else "validated" if decision == "approve" else "rejected")
    monkeypatch.setattr(env["db"], "commit", commit)
    monkeypatch.setattr(service, "_inspect_skill_review_receipt", inspector)
    reconciled = client.post(url)
    assert reconciled.status_code == 200, reconciled.text
    assert reconciled.json()["data"]["already_applied"] is (fault != "rollback")
    with env["factory"]() as fresh: assert fresh.query(AuditLog).count() == 1


@pytest.mark.parametrize("decision", ["approve", "reject"])
@pytest.mark.parametrize("stage", ["snapshot", "target"])
def test_preflight_db_error_is_safe_and_has_no_effect(review_env, monkeypatch, caplog, decision, stage):
    from api import autodev_review_routes as routes
    from sqlalchemy.exc import OperationalError
    env = review_env
    row = _pending_candidate(env, name="safe_snapshot")
    client = _autodev_client(env, user=env["user"])
    marker = "SYNTHETIC_PRIVATE_REVIEW_PREFLIGHT"
    def unavailable(*a, **k):
        raise OperationalError("synthetic SQL " + marker, {"value": marker}, RuntimeError(marker))
    monkeypatch.setattr(routes, "skill_review_material_snapshot" if stage == "snapshot" else "_candidate_agent", unavailable)
    response = client.post(f"/api/autodev/skills/{row.id}/{decision}")
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["verification"]["effect"] == "none"
    assert marker not in response.text and marker not in caplog.text
    with env["factory"]() as fresh:
        assert fresh.get(SkillCandidate, row.id).validation_status == "pending"
        assert fresh.query(AuditLog).count() == 0
