"""Regression coverage for reviewer replacement drafts.

The predecessor is an ordinary applied prompt skill. A replacement request may
only create a new pending, prompt-only candidate; it never mutates the applied
predecessor or its review receipt.
"""
import copy
import re

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.autodev_review_routes import router
from core.auth import get_current_tenant, get_current_user
from core.auto_dev.models import SkillCandidate
from core.database import get_db
from core.models import AuditLog
from tests.test_reviewed_improvement_apply import _candidate, env


APPLICABILITY_SCHEMA = "atom-reviewed-applicability-1"


def _app(env):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: env["db"]
    app.dependency_overrides[get_current_user] = lambda: env["user"]
    app.dependency_overrides[get_current_tenant] = lambda: env["tenant"]
    return app


def _row(client, candidate_id, status):
    response = client.get("/api/autodev/candidates", params={"status": status})
    assert response.status_code == 200, response.text
    return next(item for item in response.json()["data"]["candidates"]
                if item["id"] == candidate_id)


def _predecessor(env, client, name, instructions):
    candidate = _candidate(env, status="pending", name=name)
    candidate.failure_pattern = {
        **candidate.failure_pattern,
        "failure_summary": instructions,
        "applicability": {
            "schema": APPLICABILITY_SCHEMA,
            "dimensions": {"domain": ["support"]},
        },
    }
    candidate.skill_description = "original description"
    env["db"].commit()
    candidate_id = candidate.id

    pending = _row(client, candidate_id, "pending")
    approved = client.post(
        f"/api/autodev/skills/{candidate_id}/approve",
        params={
            "operation_id": name + "-approve",
            "expected_review_version": pending["review_version"],
        })
    assert approved.status_code == 200, approved.text
    validated = _row(client, candidate_id, "validated")

    applied = client.post(f"/api/autodev/skills/{candidate_id}/apply")
    assert applied.status_code == 200, applied.text
    env["db"].expire_all()
    promoted = _row(client, candidate_id, "promoted")
    return candidate_id, validated, promoted


def _replacement_payload(instructions, version, operation_id):
    return {
        "instructions": instructions,
        "expected_review_version": version,
        "operation_id": operation_id,
    }


def _replacement_successors(env, predecessor_id):
    return [
        row for row in env["db"].query(SkillCandidate).all()
        if (row.failure_pattern or {}).get("replacement", {}).get(
            "candidate_id") == predecessor_id
    ]


def test_replacement_creates_pending_prompt_draft_and_preserves_predecessor(env):
    corrected = "Corrected reviewer instructions for the replacement."
    with TestClient(_app(env)) as client:
        candidate_id, _, promoted = _predecessor(
            env, client, "replacement_predecessor", "Applied instructions")
        assert promoted["replacement_eligible"] is True
        assert promoted["reviewed_instructions"] == "Applied instructions"

        env["db"].expire_all()
        before = env["db"].get(SkillCandidate, candidate_id)
        before_status = before.validation_status
        before_result = copy.deepcopy(before.validation_result)
        before_audits = env["db"].query(AuditLog).filter(
            AuditLog.resource == "skill_candidate:" + candidate_id).count()

        response = client.post(
            f"/api/autodev/skills/{candidate_id}/replacement",
            json=_replacement_payload(
                corrected, promoted["review_version"], "replacement-fixed"))
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["verification"] == "verified"
        assert data["candidate_id"]
        assert data["audit_id"]

        env["db"].expire_all()
        successor = env["db"].get(SkillCandidate, data["candidate_id"])
        predecessor = env["db"].get(SkillCandidate, candidate_id)
        assert successor.validation_status == "pending"
        assert successor.generated_code == ""
        assert successor.skill_description == corrected
        assert successor.failure_pattern["failure_summary"] == corrected
        assert successor.failure_pattern["applicability"] == {
            "schema": APPLICABILITY_SCHEMA,
            "dimensions": {"domain": ["support"]},
        }
        assert successor.skill_name != predecessor.skill_name
        assert re.fullmatch(r"[a-z0-9_-]+", successor.skill_name)
        assert successor.agent_id == predecessor.agent_id

        link = successor.failure_pattern["replacement"]
        review = predecessor.validation_result["review"]
        assert link == {
            "schema": "atom-reviewed-skill-replacement-1",
            "candidate_id": candidate_id,
            "review_revision": review["review_revision"],
            "review_digest": review["digest"],
        }

        # The applied predecessor and its original decision receipt are intact.
        assert predecessor.validation_status == before_status == "promoted"
        assert predecessor.validation_result == before_result
        assert env["db"].query(AuditLog).filter(
            AuditLog.resource == "skill_candidate:" + candidate_id).count() == (
                before_audits)
        receipt = env["db"].get(AuditLog, data["audit_id"])
        assert receipt is not None
        assert receipt.action == "skill_candidate_replacement"
        assert receipt.resource == "skill_candidate:" + data["candidate_id"]


def test_replacement_retry_is_exact_and_conflicts_on_changed_instructions(env):
    corrected = "First reviewed correction."
    with TestClient(_app(env)) as client:
        candidate_id, _, promoted = _predecessor(
            env, client, "replacement_retry", "Applied instructions")
        payload = _replacement_payload(
            corrected, promoted["review_version"], "replacement-retry")
        first = client.post(
            f"/api/autodev/skills/{candidate_id}/replacement", json=payload)
        assert first.status_code == 200, first.text
        first_data = first.json()["data"]

        replay = client.post(
            f"/api/autodev/skills/{candidate_id}/replacement", json=payload)
        assert replay.status_code == 200, replay.text
        replay_data = replay.json()["data"]
        assert replay_data["candidate_id"] == first_data["candidate_id"]
        assert replay_data["audit_id"] == first_data["audit_id"]
        assert replay_data["verification"] == "verified"
        assert replay_data["already_applied"] is True

        conflict = client.post(
            f"/api/autodev/skills/{candidate_id}/replacement",
            json={**payload, "instructions": "A different correction."})
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["detail"]["error"]["code"] == (
            "REPLACEMENT_OPERATION_CONFLICT")

        env["db"].expire_all()
        assert len(_replacement_successors(env, candidate_id)) == 1
        assert env["db"].query(AuditLog).filter(
            AuditLog.id == first_data["audit_id"]).count() == 1


def test_replacement_rejects_stale_review_version_without_writing(env):
    corrected = "Correction from a stale view."
    with TestClient(_app(env)) as client:
        candidate_id, validated, _ = _predecessor(
            env, client, "replacement_stale", "Applied instructions")
        env["db"].expire_all()
        before = env["db"].get(SkillCandidate, candidate_id)
        before_result = copy.deepcopy(before.validation_result)
        before_audits = env["db"].query(AuditLog).filter(
            AuditLog.resource == "skill_candidate:" + candidate_id).count()

        stale = client.post(
            f"/api/autodev/skills/{candidate_id}/replacement",
            json=_replacement_payload(
                corrected, validated["review_version"], "replacement-stale"))
        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"]["error"]["code"] == "STALE_REVIEW_VIEW"

        env["db"].expire_all()
        after = env["db"].get(SkillCandidate, candidate_id)
        assert after.validation_status == "promoted"
        assert after.validation_result == before_result
        assert env["db"].query(AuditLog).filter(
            AuditLog.resource == "skill_candidate:" + candidate_id).count() == (
                before_audits)
        assert _replacement_successors(env, candidate_id) == []
