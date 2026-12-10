"""Reviewed improvement lifecycle: review, explicit typed apply, consumption.

Pending is not permission. Validation alone changes nothing. An explicit
authorized apply writes only the prompt skill (no generated code) and ordinary
work retrieval must see it after a new session.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from core.auto_dev.models import SkillCandidate
from core.database import Base, get_db
from core.models import AgentRegistry, SkillExecution, Tenant, User, Workspace
from core.reviewed_improvement import apply_reviewed_skill, mark_reviewed
from core.skill_builder_service import SkillBuilderService
from core.skill_registry_service import SkillRegistryService


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("TESTING", "1")
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
    tenant = Tenant(
        id="tenant-review", name="Review Tenant", subdomain="review")
    workspace = Workspace(
        id="ws-review", name="Review Workspace", tenant_id=tenant.id)
    agent = AgentRegistry(
        id="agent-review", name="Review Employee", category="operations",
        module_path="core.generic_agent", class_name="GenericAgent",
        status="intern", confidence_score=0.5,
        configuration={"system_prompt": "original"},
        capabilities=[], workspace_id=workspace.id, tenant_id=tenant.id)
    user = User(
        id="reviewer", email="reviewer@example.invalid",
        hashed_password="x", first_name="R", last_name="V",
        role="workspace_admin", status="active",
        workspace_id=workspace.id, tenant_id=tenant.id, is_active=True)
    db.add_all([tenant, workspace, agent, user])
    db.commit()
    try:
        yield {
            "db": db, "factory": factory, "engine": engine,
            "tenant": tenant, "workspace": workspace, "agent": agent,
            "user": user, "tmp_path": tmp_path,
        }
    finally:
        db.close()
        engine.dispose()


def _candidate(env, status="validated", name="repair_outlook_search",
               failure_pattern=None):
    db = env["db"]
    if failure_pattern is None:
        failure_pattern = {
            "failure_summary": "outlook search failed on the customer email"}
    row = SkillCandidate(
        id=f"cand-{name}", tenant_id=env["tenant"].id,
        agent_id=env["agent"].id, source_episode_id="episode-1",
        skill_name=name,
        skill_description="repair outlook customer email search failures",
        generated_code="def repair_outlook_search():\n    return []",
        failure_pattern=failure_pattern,
        validation_status=status,
    )
    db.add(row)
    db.flush()
    if status == "validated":
        mark_reviewed(
            row, reviewer_id="reviewer", tenant_id=env["tenant"].id,
            workspace_id=env["workspace"].id)
    db.commit()
    return row


def _apply(env, candidate):
    return asyncio.run(apply_reviewed_skill(
        env["db"], candidate, tenant_id=env["tenant"].id,
        workspace_id=env["workspace"].id,
        builder=SkillBuilderService(workspace_root=str(env["tmp_path"])),
        registry=SkillRegistryService(env["db"]),
    ))


def test_pending_candidate_cannot_be_applied(env):
    candidate = _candidate(env, status="pending")
    with pytest.raises(ValueError, match="candidate_not_reviewed"):
        _apply(env, candidate)
    assert env["db"].query(SkillExecution).count() == 0
    assert not list(env["tmp_path"].rglob("SKILL.md"))


def test_validation_alone_changes_nothing(env):
    candidate = _candidate(env, status="validated")
    assert candidate.validation_status == "validated"
    assert env["db"].query(SkillExecution).count() == 0
    assert not list(env["tmp_path"].rglob("SKILL.md"))
    db = env["db"]
    db.refresh(env["agent"])
    assert env["agent"].configuration == {"system_prompt": "original"}


def test_apply_writes_typed_skill_and_ordinary_work_consumes_it(env):
    from core.skill_retrieval_service import SkillRetrievalService

    candidate = _candidate(env)
    result = _apply(env, candidate)
    assert result["status"] == "promoted"
    assert result["generated_code_applied"] is False
    assert result["skill_id"]

    package = next(
        (env["tmp_path"] / env["tenant"].id / "skills").glob(
            "repair_outlook_search_r*"))
    markdown = (package / "SKILL.md").read_text()
    assert "repair outlook customer email search failures" in markdown
    assert "def repair_outlook_search" not in markdown
    assert not list(package.rglob("*.py"))

    text = SkillRetrievalService().retrieve_top_skills(
        env["db"], env["tenant"].id, env["workspace"].id,
        "outlook customer email search")
    assert "repair_outlook_search" in text

    env["db"].refresh(env["agent"])
    assert env["agent"].configuration == {"system_prompt": "original"}
    env["db"].refresh(candidate)
    assert candidate.validation_status == "promoted"

    # Restart: a new session still sees the promoted skill and retrieval works.
    fresh = env["factory"]()
    try:
        assert fresh.query(SkillCandidate).filter(
            SkillCandidate.id == candidate.id,
            SkillCandidate.validation_status == "promoted").one()
        assert "repair_outlook_search" in (
            SkillRetrievalService().retrieve_top_skills(
                fresh, env["tenant"].id, env["workspace"].id,
                "outlook customer email search"))
    finally:
        fresh.close()


def test_duplicate_apply_is_idempotent(env):
    candidate = _candidate(env)
    first = _apply(env, candidate)
    second = _apply(env, candidate)
    assert first["already_applied"] is False
    assert second["already_applied"] is True
    assert second["skill_id"] == first["skill_id"]
    assert env["db"].query(SkillExecution).count() == 1


def test_route_requires_reviewer_authority(env, monkeypatch):
    from api.autodev_review_routes import router
    from core.auth import get_current_tenant, get_current_user

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: env["db"]

    def _client(role):
        user = SimpleNamespace(
            id=f"{role}-user", role=role,
            workspace_id=env["workspace"].id,
            tenant_id=env["tenant"].id, email=f"{role}@example.invalid")
        # Transport doubles identify a real current principal, as production
        # authentication does. A role-shaped object alone is not authority.
        env["db"].add(User(
            id=user.id, email=user.email, hashed_password="synthetic",
            first_name="Apply", last_name="Reviewer", role=role,
            workspace_id=user.workspace_id, tenant_id=user.tenant_id,
            status="active", is_active=True))
        env["db"].commit()
        app.dependency_overrides[get_current_user] = lambda: user
        return TestClient(app)

    candidate = _candidate(env, name="viewer_candidate")
    viewer = _client("viewer")
    response = viewer.post(f"/api/autodev/skills/{candidate.id}/apply")
    assert response.status_code == 403, response.text

    candidate2 = _candidate(env, name="admin_candidate")
    admin = _client("workspace_admin")
    app.dependency_overrides[get_current_tenant] = lambda: env["tenant"]
    response = admin.post(f"/api/autodev/skills/{candidate2.id}/apply")
    assert response.status_code == 200, response.text
    assert response.json()["data"]["status"] == "promoted"


def test_reviewed_applicability_binds_exact_subject_and_preserves_legacy(env):
    from core.models import Skill
    from core.skill_retrieval_service import (
        REVIEWED_APPLICABILITY_SCHEMA,
        ReviewedApplicabilityContext,
        SkillRetrievalService,
    )

    request = "outlook customer email search"
    matching_subject = "customer-42"
    scoped = _candidate(
        env, name="scoped_outlook_search",
        failure_pattern={
            "failure_summary": "outlook search failed on the customer email",
            "applicability": {
                "schema": REVIEWED_APPLICABILITY_SCHEMA,
                "subject": matching_subject,
            },
        })
    applied = _apply(env, scoped)
    skill = env["db"].query(Skill).filter(Skill.id == applied["skill_id"]).one()
    assert skill.config["reviewed_applicability"] == {
        "schema": REVIEWED_APPLICABILITY_SCHEMA,
        "subject": matching_subject,
    }

    # Same request/material, but no applicability field: legacy behavior.
    legacy = _candidate(env, name="legacy_outlook_search")
    _apply(env, legacy)

    # Present but malformed: never rendered, even with a matching subject.
    malformed = _candidate(
        env, name="malformed_outlook_search",
        failure_pattern={
            "failure_summary": "outlook search failed on the customer email",
            "applicability": {
                "subject": matching_subject, "unexpected": "not a dimension"},
        })
    _apply(env, malformed)

    service = SkillRetrievalService()

    def retrieve(subject):
        return service.retrieve_top_skills(
            env["db"], env["tenant"].id, env["workspace"].id, request,
            applicability_context=ReviewedApplicabilityContext(
                subject=subject))

    matching = retrieve(matching_subject)
    assert "scoped_outlook_search" in matching
    assert "legacy_outlook_search" in matching
    assert "malformed_outlook_search" not in matching

    neighboring = retrieve("customer-43")
    assert "scoped_outlook_search" not in neighboring
    assert "legacy_outlook_search" in neighboring

    missing = retrieve(None)
    assert "scoped_outlook_search" not in missing
    assert "legacy_outlook_search" in missing


def test_reviewed_applicability_uses_trusted_task_profile_dimensions(env):
    from core.skill_retrieval_service import (
        REVIEWED_APPLICABILITY_SCHEMA,
        ReviewedApplicabilityContext,
        SkillRetrievalService,
    )
    from core.task_classification import TaskProfile

    scoped = _candidate(
        env, name="dimension_outlook_search",
        failure_pattern={
            "failure_summary": "outlook search failed on the customer email",
            "applicability": {
                "schema": REVIEWED_APPLICABILITY_SCHEMA,
                "dimensions": {
                    "difficulty": ["moderate"],
                    "category": ["code"],
                    "domain": ["sales"],
                },
            },
        })
    _apply(env, scoped)
    service = SkillRetrievalService()
    request = "outlook customer email search"

    matching = TaskProfile(
        difficulty="moderate", category="code", domain="sales")
    block = service.retrieve_top_skills(
        env["db"], env["tenant"].id, env["workspace"].id, request,
        applicability_context=ReviewedApplicabilityContext(
            task_profile=matching))
    assert "dimension_outlook_search" in block

    neighboring = TaskProfile(
        difficulty="moderate", category="qa", domain="sales")
    block = service.retrieve_top_skills(
        env["db"], env["tenant"].id, env["workspace"].id, request,
        applicability_context=ReviewedApplicabilityContext(
            task_profile=neighboring))
    assert "dimension_outlook_search" not in block


def test_reviewed_applicability_rejects_alternate_shape_and_mapping(env):
    from core.skill_retrieval_service import (
        REVIEWED_APPLICABILITY_SCHEMA,
        ReviewedApplicabilityContext,
        SkillRetrievalService,
    )

    request = "outlook customer email search"
    canonical = _candidate(
        env, name="canonical_outlook_search",
        failure_pattern={
            "failure_summary": "outlook search failed on the customer email",
            "applicability": {
                "schema": REVIEWED_APPLICABILITY_SCHEMA,
                "subject": "customer-42",
            },
        })
    _apply(env, canonical)
    alternate = _candidate(
        env, name="alternate_outlook_search",
        failure_pattern={
            "failure_summary": "outlook search failed on the customer email",
            "applicability": {
                "schema": REVIEWED_APPLICABILITY_SCHEMA,
                "subjects": ["customer-42"],
            },
        })
    _apply(env, alternate)
    service = SkillRetrievalService()

    typed = service.retrieve_top_skills(
        env["db"], env["tenant"].id, env["workspace"].id, request,
        applicability_context=ReviewedApplicabilityContext(
            subject="customer-42"))
    assert "canonical_outlook_search" in typed
    assert "alternate_outlook_search" not in typed

    mapped = service.retrieve_top_skills(
        env["db"], env["tenant"].id, env["workspace"].id, request,
        applicability_context={"subject": "customer-42"})
    assert "canonical_outlook_search" not in mapped
    assert "alternate_outlook_search" not in mapped


def test_scoped_workspace_read_outage_withholds_all_guidance(
        env, monkeypatch):
    from sqlalchemy import event
    from sqlalchemy.exc import OperationalError

    from core.models import workspace_skills
    from core.skill_retrieval_service import SkillRetrievalService

    # Real scratch Session: the registry succeeds and returns a matching
    # candidate before the scoped workspace lookup is attempted.
    candidate = _candidate(env, name="outage_outlook_search")
    _apply(env, candidate)
    registry_candidates = SkillRegistryService(env["db"]).list_skills(
        status="Active", limit=50)
    assert any(
        skill.get("skill_name") == "outage_outlook_search"
        for skill in registry_candidates)
    # Keep registry success independent of the injected failure so the outage
    # occurs only during the scoped workspace read.
    monkeypatch.setattr(
        SkillRegistryService, "list_skills",
        lambda self, **kwargs: list(registry_candidates))

    def _read_outage(conn, cursor, statement, parameters, context,
                     executemany):
        if workspace_skills.name in statement:
            raise OperationalError(
                statement, parameters,
                RuntimeError("synthetic scoped workspace read outage"))

    event.listen(env["engine"], "before_cursor_execute", _read_outage)
    try:
        result = SkillRetrievalService().retrieve_top_skills(
            env["db"], env["tenant"].id, env["workspace"].id,
            "outlook customer email search")
    finally:
        event.remove(env["engine"], "before_cursor_execute", _read_outage)

    # Applicability is unknown when the scoped read fails, so this call must
    # not render any lesson content even though registry candidates matched.
    assert result == ""
    assert "outage_outlook_search" not in result
