"""Reviewed improvement lifecycle: review, explicit typed apply, consumption.

Pending is not permission. Validation alone changes nothing. An explicit
authorized apply writes only the prompt skill (no generated code) and ordinary
work retrieval must see it after a new session.
"""
from __future__ import annotations

import asyncio
import copy
from pathlib import Path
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


@pytest.fixture()
def file_env(tmp_path, monkeypatch):
    """Same seed on a file database so an independent connection can write."""
    monkeypatch.setenv("TESTING", "1")
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'reviewed-apply.sqlite').as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 0.25})
    Base.metadata.create_all(engine)
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA journal_mode=WAL")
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


def _replacement_candidate(
    env, predecessor, name, *, link_overrides=None, summary=None,
):
    env["db"].refresh(predecessor)
    applied = predecessor.validation_result["applied"]
    link = {
        "schema": "atom-reviewed-skill-replacement-1",
        "candidate_id": predecessor.id,
        "review_revision": applied["review_revision"],
        "review_digest": applied["review_digest"],
    }
    if link_overrides:
        link.update(link_overrides)
    if summary is None:
        source = predecessor.failure_pattern
        summary = (
            source.get("failure_summary")
            if isinstance(source, dict) else None
        ) or "replace the old reviewed lesson"
    return _candidate(
        env, name=name,
        failure_pattern={"failure_summary": summary, "replacement": link})


def _association_count(env, skill_id):
    from core.models import workspace_skills

    return env["db"].query(workspace_skills).filter(
        workspace_skills.c.workspace_id == env["workspace"].id,
        workspace_skills.c.skill_id == skill_id,
    ).count()


def test_replacement_serves_old_until_success_then_only_new(env):
    from core.models import Skill, SkillExecution
    from core.skill_retrieval_service import SkillRetrievalService

    old = _candidate(env, name="outlook_old_lesson")
    old_applied = _apply(env, old)
    old_package = Path(old_applied["package_path"])
    service = SkillRetrievalService()

    def retrieve():
        return service.retrieve_top_skills(
            env["db"], env["tenant"].id, env["workspace"].id,
            "outlook customer email search")

    # The old lesson is the only published association before replacement.
    assert "outlook_old_lesson" in retrieve()
    successor = _replacement_candidate(env, old, "outlook_new_lesson")
    assert "outlook_old_lesson" in retrieve()
    assert "outlook_new_lesson" not in retrieve()

    new_applied = _apply(env, successor)
    assert new_applied["already_applied"] is False
    assert new_applied["replaces"]["candidate_id"] == old.id
    assert (new_applied["replaces"]["review_revision"]
            == old_applied["review_revision"])
    assert (new_applied["replaces"]["review_digest"]
            == old_applied["review_digest"])
    assert new_applied["predecessor"]["skill_id"] == old_applied["skill_id"]
    assert (new_applied["predecessor"]["registry_execution_id"]
            == old_applied["registry_execution_id"])
    assert new_applied["package_path"] != old_applied["package_path"]

    # The old package/artifact survives; only its workspace association is
    # revoked. Retrieval now sees only the successor.
    assert old_package.is_dir()
    assert _association_count(env, old_applied["skill_id"]) == 0
    assert _association_count(env, new_applied["skill_id"]) == 1
    assert env["db"].get(Skill, old_applied["skill_id"]) is not None
    assert env["db"].get(
        SkillExecution, old_applied["registry_execution_id"]) is not None
    text = retrieve()
    assert "outlook_new_lesson" in text
    assert "outlook_old_lesson" not in text

    env["db"].refresh(old)
    assert old.validation_status == "promoted"


def test_replacement_replay_is_stable_and_retains_old_proposal(env):
    from core.models import Skill, SkillExecution

    old = _candidate(env, name="outlook_old_replay")
    old_applied = _apply(env, old)
    env["db"].refresh(old)
    old_receipt = copy.deepcopy(old.validation_result["applied"])
    successor = _replacement_candidate(env, old, "outlook_new_replay")
    first = _apply(env, successor)

    replay = _apply(env, successor)
    assert replay["already_applied"] is True
    assert replay["skill_id"] == first["skill_id"]
    assert replay["package_path"] == first["package_path"]
    assert replay["replaces"] == first["replaces"]
    assert _association_count(env, old_applied["skill_id"]) == 0
    assert _association_count(env, first["skill_id"]) == 1

    # The predecessor candidate, artifact and applied receipt are retained
    # unchanged; replaying the old application cannot republish it.
    fresh = env["factory"]()
    try:
        old_row = fresh.get(SkillCandidate, old.id)
        assert old_row.validation_status == "promoted"
        assert old_row.validation_result["applied"] == old_receipt
        assert fresh.get(Skill, old_applied["skill_id"]) is not None
        assert fresh.get(
            SkillExecution, old_applied["registry_execution_id"]) is not None
    finally:
        fresh.close()
    old_replay = _apply(env, old)
    assert old_replay["already_applied"] is True
    assert old_replay["skill_id"] == old_receipt["skill_id"]
    assert _association_count(env, old_applied["skill_id"]) == 0
    assert _association_count(env, first["skill_id"]) == 1


@pytest.mark.parametrize(
    "mode", ["stale_revision", "stale_digest", "changed", "withdrawn",
             "competing"])
def test_replacement_refuses_stale_withdrawn_or_competing(env, mode):
    from core.models import Skill, SkillExecution, workspace_skills

    old = _candidate(env, name=f"outlook_old_{mode}")
    old_applied = _apply(env, old)
    if mode == "stale_revision":
        successor = _replacement_candidate(
            env, old, f"outlook_stale_revision_{mode}",
            link_overrides={
                "review_revision": old_applied["review_revision"] + 1})
    elif mode == "stale_digest":
        successor = _replacement_candidate(
            env, old, f"outlook_stale_digest_{mode}",
            link_overrides={"review_digest": "0" * 64})
    elif mode == "changed":
        successor = _replacement_candidate(
            env, old, f"outlook_changed_{mode}")
        document = copy.deepcopy(old.validation_result)
        document["applied"]["review_digest"] = "f" * 64
        old.validation_result = document
        env["db"].commit()
    elif mode == "withdrawn":
        successor = _replacement_candidate(
            env, old, f"outlook_withdrawn_{mode}")
        env["db"].execute(workspace_skills.delete().where(
            workspace_skills.c.workspace_id == env["workspace"].id,
            workspace_skills.c.skill_id == old_applied["skill_id"],
        ))
        env["db"].commit()
    else:
        first = _replacement_candidate(
            env, old, f"outlook_competing_first_{mode}")
        _apply(env, first)
        successor = _replacement_candidate(
            env, old, f"outlook_competing_second_{mode}")

    with pytest.raises(ValueError, match="replacement_"):
        _apply(env, successor)

    env["db"].refresh(successor)
    assert successor.validation_status == "validated"
    expected_artifacts = 2 if mode == "competing" else 1
    assert env["db"].query(Skill).count() == expected_artifacts
    assert env["db"].query(SkillExecution).count() == expected_artifacts
    assert (len(list(env["tmp_path"].rglob("SKILL.md")))
            == expected_artifacts)
    assert env["db"].get(Skill, old_applied["skill_id"]) is not None
    assert env["db"].get(
        SkillExecution, old_applied["registry_execution_id"]) is not None
    assert (_association_count(env, old_applied["skill_id"])
            == (0 if mode in ("competing", "withdrawn") else 1))


def test_preparation_can_write_on_second_connection_before_claim(
        file_env, monkeypatch):
    from core.models import AuditLog
    from core.skill_security_scanner import SkillSecurityScanner

    probe_id = "preparation-second-connection-write"
    original_scan = SkillSecurityScanner.scan_skill
    scanned = []

    async def scan_with_independent_write(self, name, body):
        # This commits on a connection that is not the applying session. It
        # must not be blocked by an apply row/write claim.
        with file_env["factory"]() as second:
            second.add(AuditLog(
                id=probe_id, event_type="update", security_level="high",
                threat_level="none", user_id="reviewer",
                tenant_id=file_env["tenant"].id,
                workspace_id=file_env["workspace"].id,
                resource="reviewed-skill-preparation",
                action="preparation_write",
                description="synthetic preparation accounting write",
                metadata_json="{}", success=True))
            second.commit()
        scanned.append(name)
        return await original_scan(self, name, body)

    monkeypatch.setattr(
        SkillSecurityScanner, "scan_skill", scan_with_independent_write)
    candidate = _candidate(file_env, name="preparation_second_connection")

    result = _apply(file_env, candidate)

    assert result["status"] == "promoted"
    assert scanned == ["preparation_second_connection"]
    fresh = file_env["factory"]()
    try:
        assert fresh.get(AuditLog, probe_id) is not None
        assert fresh.query(SkillExecution).count() == 1
    finally:
        fresh.close()


@pytest.mark.parametrize("mode", ["stale_review", "withdrawn_predecessor"])
def test_preparation_refuses_state_changed_before_claim(
        file_env, monkeypatch, mode):
    from core.models import Skill, workspace_skills
    from core.skill_security_scanner import SkillSecurityScanner

    if mode == "stale_review":
        candidate = _candidate(
            file_env, name=f"preparation_stale_{mode}")
        expected_error = "stale_review"
        expected_artifacts = 0

        def mutate(second):
            row = second.get(SkillCandidate, candidate.id)
            document = copy.deepcopy(row.validation_result)
            document["review"]["digest"] = "f" * 64
            row.validation_result = document
            second.commit()
    else:
        old = _candidate(file_env, name=f"preparation_old_{mode}")
        old_applied = _apply(file_env, old)
        candidate = _replacement_candidate(
            file_env, old, f"preparation_withdrawn_{mode}")
        expected_error = "replacement_predecessor"
        expected_artifacts = 1

        def mutate(second):
            second.execute(workspace_skills.delete().where(
                workspace_skills.c.workspace_id == file_env["workspace"].id,
                workspace_skills.c.skill_id == old_applied["skill_id"],
            ))
            second.commit()

    original_scan = SkillSecurityScanner.scan_skill

    async def scan_and_mutate(self, name, body):
        with file_env["factory"]() as second:
            mutate(second)
        return await original_scan(self, name, body)

    monkeypatch.setattr(
        SkillSecurityScanner, "scan_skill", scan_and_mutate)

    with pytest.raises(ValueError, match=expected_error):
        _apply(file_env, candidate)

    file_env["db"].rollback()
    fresh = file_env["factory"]()
    try:
        assert fresh.query(Skill).count() == expected_artifacts
        assert fresh.query(SkillExecution).count() == expected_artifacts
        assert fresh.get(
            SkillCandidate, candidate.id).validation_status == "validated"
    finally:
        fresh.close()
    assert (len(list(file_env["tmp_path"].rglob("SKILL.md")))
            == expected_artifacts)


def test_preparation_refuses_competing_revision_promotion(
        file_env, monkeypatch):
    from core.models import Skill
    from core.skill_security_scanner import SkillSecurityScanner

    candidate = _candidate(
        file_env, name="preparation_competing_revision")
    original_scan = SkillSecurityScanner.scan_skill

    async def scan_and_promote_competing_revision(self, name, body):
        # A second connection promotes the same candidate under a new review
        # revision while this application is awaiting preparation.
        with file_env["factory"]() as second:
            row = second.get(SkillCandidate, candidate.id)
            document = copy.deepcopy(row.validation_result)
            review = document["review"]
            review["review_revision"] = int(review["review_revision"]) + 1
            document["applied"] = {
                "schema": "atom-reviewed-skill-apply-1",
                "candidate_id": candidate.id,
                "skill_id": "competing-skill",
                "registry_execution_id": "competing-execution",
                "package_path": "/competing/package",
                "applied_at": "2026-01-01T00:00:00+00:00",
                "generated_code_applied": False,
                "execution_kind": "prompt",
                "review_revision": review["review_revision"],
                "review_digest": review["digest"],
            }
            row.validation_result = document
            row.validation_status = "promoted"
            second.commit()
        return await original_scan(self, name, body)

    monkeypatch.setattr(
        SkillSecurityScanner, "scan_skill",
        scan_and_promote_competing_revision)

    with pytest.raises(ValueError, match="candidate_state_conflict"):
        _apply(file_env, candidate)

    file_env["db"].rollback()
    fresh = file_env["factory"]()
    try:
        row = fresh.get(SkillCandidate, candidate.id)
        assert row.validation_status == "promoted"
        assert (row.validation_result["applied"]["review_revision"]
                == row.validation_result["review"]["review_revision"])
        assert fresh.query(Skill).count() == 0
    finally:
        fresh.close()
    assert not list(file_env["tmp_path"].rglob("SKILL.md"))


def test_downgraded_reviewer_never_invokes_registry_preparation(
        env, monkeypatch):
    candidate = _candidate(env, name="downgraded_reviewer")
    reviewer = env["db"].get(User, "reviewer")
    reviewer.role = "viewer"
    env["db"].commit()

    prepared = []

    async def record_preparation(self, *args, **kwargs):
        prepared.append(True)
        raise AssertionError("registry preparation must not run")

    monkeypatch.setattr(
        SkillRegistryService, "prepare_import_skill", record_preparation)

    with pytest.raises(ValueError, match="applying_authority_changed"):
        _apply(env, candidate)

    assert prepared == []
    env["db"].refresh(candidate)
    assert candidate.validation_status == "validated"
    assert env["db"].query(SkillExecution).count() == 0
    assert not list(env["tmp_path"].rglob("SKILL.md"))
