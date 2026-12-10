from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Text, cast

from api.autodev_review_routes import router
from core.auth import get_current_tenant, get_current_user
from core.auto_dev.models import SkillCandidate
from core.database import get_db
from core.models import AuditLog
from core.reviewed_improvement import mark_reviewed
from tests.test_reviewed_improvement_apply import _candidate, env


def test_scope_correction_receipt_requires_fresh_approval(env):
    schema = "atom-reviewed-applicability-1"
    candidate = _candidate(env, status="pending", name="reviewed_scope_revision")
    candidate.failure_pattern = {
        **candidate.failure_pattern,
        "applicability": {"schema": schema, "dimensions": {"domain": ["support"]}},
    }
    candidate.validation_status = "validated"
    mark_reviewed(candidate, reviewer_id=env["user"].id,
                  tenant_id=env["tenant"].id, workspace_id=env["workspace"].id)
    env["db"].commit()
    candidate_id = candidate.id
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: env["db"]
    app.dependency_overrides[get_current_user] = lambda: env["user"]
    app.dependency_overrides[get_current_tenant] = lambda: env["tenant"]
    route = f"/api/autodev/skills/{candidate_id}"
    scope = {"schema": schema, "dimensions": {"category": ["ticket routing"]}}

    def row(client, status):
        response = client.get("/api/autodev/candidates", params={"status": status})
        assert response.status_code == 200, response.text
        return next(item for item in response.json()["data"]["candidates"]
                    if item["id"] == candidate_id)

    with TestClient(app) as client:
        before = row(client, "validated")
        assert before["apply_eligible"] is True
        base_version = before["review_version"]
        params = {"expected_review_version": base_version, "operation_id": "scope-change-fixed"}
        first = client.put(route + "/applicability", params=params, json=scope)
        assert first.status_code == 200, first.text
        receipt = first.json()["data"]
        assert receipt["status"] == "pending"
        assert receipt["audit_id"]
        assert receipt["reviewed_version"] == base_version
        assert receipt["verification"] == {"effect": "committed", "status": "verified"}
        after = row(client, "pending")
        assert after["apply_eligible"] is False
        assert after["review_version"] != base_version
        assert after["applicability_summary"]["dimensions"] == {"category": ["ticket routing"]}
        replay = client.put(route + "/applicability", params=params, json=scope)
        assert replay.status_code == 200, replay.text
        assert replay.json()["data"]["audit_id"] == receipt["audit_id"]
        assert replay.json()["data"]["already_applied"] is True
        conflicting = client.put(route + "/applicability", params=params, json={
            "schema": schema, "dimensions": {"category": ["billing"]},
        })
        assert conflicting.status_code == 409, conflicting.text
        stale = client.post(route + "/approve", params={
            "operation_id": "stale-approval", "expected_review_version": base_version,
        })
        assert stale.status_code == 409, stale.text
        approved = client.post(route + "/approve", params={
            "operation_id": "fresh-approval", "expected_review_version": after["review_version"],
        })
        assert approved.status_code == 200, approved.text
        final = row(client, "validated")
        assert final["apply_eligible"] is True
        assert final["applicability_summary"]["dimensions"] == {"category": ["ticket routing"]}
    assert env["db"].query(AuditLog).filter(AuditLog.id == receipt["audit_id"]).count() == 1


def test_scope_correction_preserves_record_bound_scope(env):
    schema = "atom-reviewed-applicability-1"
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: env["db"]
    app.dependency_overrides[get_current_user] = lambda: env["user"]
    app.dependency_overrides[get_current_tenant] = lambda: env["tenant"]

    def raw_scope(candidate_id):
        return env["db"].query(cast(SkillCandidate.failure_pattern, Text)).filter(
            SkillCandidate.id == candidate_id).scalar()

    def receipt_count(candidate_id):
        return env["db"].query(AuditLog).filter(
            AuditLog.resource == "skill_candidate:" + candidate_id).count()

    with TestClient(app) as client:
        def row(candidate_id, status):
            response = client.get("/api/autodev/candidates", params={"status": status})
            assert response.status_code == 200, response.text
            return next(item for item in response.json()["data"]["candidates"]
                        if item["id"] == candidate_id)

        record_bound = _candidate(env, status="pending", name="reviewed_record_bound_scope")
        record_bound.failure_pattern = {
            **record_bound.failure_pattern,
            "applicability": {
                "schema": schema,
                "subject": "opaque-record-42",
                "dimensions": {"domain": ["support"]},
            },
        }
        record_bound.validation_status = "validated"
        mark_reviewed(record_bound, reviewer_id=env["user"].id,
                      tenant_id=env["tenant"].id, workspace_id=env["workspace"].id)
        env["db"].commit()
        record_bound_id = record_bound.id
        record_bound_scope = raw_scope(record_bound_id)
        assert receipt_count(record_bound_id) == 0
        assert row(record_bound_id, "validated")["apply_eligible"] is True

        blocked = client.put(
            f"/api/autodev/skills/{record_bound_id}/applicability",
            params={"expected_review_version": row(
                        record_bound_id, "validated")["review_version"],
                    "operation_id": "record-bound-scope-change"},
            json={"schema": schema, "dimensions": {"category": ["billing"]}},
        )
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["detail"]["error"]["code"] == (
            "APPLICABILITY_SCOPE_NOT_EDITABLE")
        env["db"].expire_all()
        assert raw_scope(record_bound_id) == record_bound_scope
        assert receipt_count(record_bound_id) == 0
        assert row(record_bound_id, "validated")["apply_eligible"] is True

        dimension_only = _candidate(env, status="pending", name="reviewed_dimension_only_scope")
        dimension_only.failure_pattern = {
            **dimension_only.failure_pattern,
            "applicability": {
                "schema": schema,
                "dimensions": {"domain": ["support"]},
            },
        }
        dimension_only.validation_status = "validated"
        mark_reviewed(dimension_only, reviewer_id=env["user"].id,
                      tenant_id=env["tenant"].id, workspace_id=env["workspace"].id)
        env["db"].commit()
        dimension_only_id = dimension_only.id
        dimension_only_scope = raw_scope(dimension_only_id)
        assert receipt_count(dimension_only_id) == 0

        subject_assertion = client.put(
            f"/api/autodev/skills/{dimension_only_id}/applicability",
            params={"expected_review_version": row(
                        dimension_only_id, "validated")["review_version"],
                    "operation_id": "incoming-subject-scope-change"},
            json={
                "schema": schema,
                "subject": "opaque-record-99",
                "dimensions": {"category": ["billing"]},
            },
        )
        assert subject_assertion.status_code == 422, subject_assertion.text
        assert subject_assertion.json()["detail"]["error"]["code"] == (
            "INVALID_APPLICABILITY")
        env["db"].expire_all()
        assert raw_scope(dimension_only_id) == dimension_only_scope
        assert receipt_count(dimension_only_id) == 0
        assert row(dimension_only_id, "validated")["apply_eligible"] is True
