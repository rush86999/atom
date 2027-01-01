"""Public-route coverage for reference-bound conversation learning."""
from __future__ import annotations

import os

os.environ.setdefault("TESTING", "1")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api.conversation_learning_routes import router
from core.auth import get_current_user
from core.database import get_db
from core.models import (
    AgentRegistry, Base, Canvas, CanvasAudit, DatasetEntry, User,
)


@pytest.fixture()
def route_env(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/learning-routes.db")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
    user = User(
        id="user-1", email="member@example.com", hashed_password="x",
        first_name="M", last_name="One", role="member", status="active",
        workspace_id="ws-1", tenant_id="t-1", is_active=True)
    empty_user = User(
        id="user-empty", email="empty@example.com", hashed_password="x",
        first_name="E", last_name="Empty", role="member", status="active",
        workspace_id="ws-empty", tenant_id="t-1", is_active=True)
    viewer = User(
        id="user-viewer", email="viewer@example.com", hashed_password="x",
        first_name="V", last_name="Viewer", role="viewer", status="active",
        workspace_id="ws-1", tenant_id="t-1", is_active=True)
    agent = AgentRegistry(
        id="agent-1", name="Learning Agent", category="sales",
        role="sales_assistant", type="worker", capabilities=[],
        module_path="x", class_name="X", status="supervised",
        confidence_score=0.6, configuration={},
        workspace_id="ws-1", tenant_id="t-1",
    )
    foreign_agent = AgentRegistry(
        id="agent-foreign", name="Foreign Agent", category="sales",
        role="sales_assistant", type="worker", capabilities=[],
        module_path="x", class_name="X", status="supervised",
        confidence_score=0.6, configuration={},
        workspace_id="ws-2", tenant_id="t-1",
    )
    canvas = Canvas(
        id="canvas-1", tenant_id="t-1", workspace_id="ws-1",
        created_by="user-1", name="Thread", canvas_type="email",
    )
    audit = CanvasAudit(
        id="audit-1", canvas_id="canvas-1", tenant_id="t-1",
        user_id="user-1", canvas_type="email", action_type="import_eml",
        details_json={
            "thread_id": "thread-1",
            "messages": [{
                "message_id": "m1",
                "from_email": "owner@example.com",
                "to_emails": ["agent@example.com"],
                "subject": "Rates",
                "body": "Use the attached workbook to price this order.",
                "timestamp": "2026-10-30T10:00:00+00:00",
                "attachments": [{
                    "attachment_id": "a1",
                    "message_id": "m1",
                    "provider": "outlook",
                    "filename": "rates.xlsx",
                    "content_type": "application/vnd.openxmlformats-"
                                    "officedocument.spreadsheetml.sheet",
                    "size": 10,
                    "ingestion": {"status": "indexed"},
                }],
            }],
        },
    )
    dataset = DatasetEntry(
        id="ds-1", workspace_id="ws-1", tenant_id="t-1",
        created_by="user-1", source_kind="file", source="upload",
        external_id="m1:a1", file_name="rates.xlsx",
        content_hash="v1", entity_name="Rates", dataset_name="rates",
        parquet_path=str(tmp_path / "rates.parquet"),
        row_count=2, column_count=3,
        columns_json=["Price", "Quantity", "Region"],
        status="active",
    )
    db.add_all([
        user, empty_user, viewer, agent, foreign_agent,
        canvas, audit, dataset,
    ])
    db.commit()

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    client = TestClient(app)
    try:
        yield {
            "db": db,
            "factory": factory,
            "client": client,
            "user": user,
            "empty_user": empty_user,
            "viewer": viewer,
            "agent": agent,
            "foreign_agent": foreign_agent,
        }
    finally:
        db.close()
        engine.dispose()


def _create_candidate(env, *, lesson="Use the confirmed rates workbook.",
                      context=None, method=None, commercial_terms=None,
                      method_status="explicit"):
    payload = {
        "thread_id": "thread-1",
        "agent_id": "agent-1",
        "proposed_lesson": lesson,
        "method": method if method is not None else {
            "intended_outcome": "Price the order",
            "operation": "multiply_sum",
            "inputs": [
                {"concept": "quantity", "column": "Qty", "unit": "units"},
                {"concept": "unit_price", "column": "Price",
                 "unit": "USD"},
            ],
            "output_unit": "USD",
            "transformation": "quantity * unit_price",
            "rounding": {"places": 2, "stage": "final"},
        },
        "method_status": method_status,
        "applies_to": ["pricing"],
        "context": context or {},
        "authority_message_id": "m1",
        "authority_excerpt": "Use the attached workbook",
    }
    if commercial_terms is not None:
        payload["commercial_terms"] = commercial_terms
    response = env["client"].post(
        "/api/conversation-learning/candidates",
        json=payload,
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_empty_workspace_sees_no_threads_or_evidence(route_env):
    route_env["client"].app.dependency_overrides[get_current_user] = (
        lambda: route_env["empty_user"])
    threads = route_env["client"].get(
        "/api/conversation-learning/threads")
    assert threads.status_code == 200, threads.text
    assert threads.json()["threads"] == []

    evidence = route_env["client"].post(
        "/api/conversation-learning/evidence",
        json={"thread_id": "thread-1"},
    )
    assert evidence.status_code == 200, evidence.text
    body = evidence.json()
    assert body["messages"] == []
    assert body["resources"] == []
    assert body["coverage"]["source_access"] == "access_denied"

    direct = route_env["client"].get(
        "/api/conversation-learning/threads/thread-1/evidence")
    assert direct.status_code == 200, direct.text
    assert direct.json()["messages"] == []
    assert direct.json()["resources"] == []

    candidates = route_env["client"].get(
        "/api/conversation-learning/threads/thread-1/candidates")
    assert candidates.status_code == 200, candidates.text
    assert candidates.json()["candidates"] == []


def test_foreign_employee_cannot_be_targeted(route_env):
    response = route_env["client"].post(
        "/api/conversation-learning/candidates",
        json={
            "thread_id": "thread-1",
            "agent_id": "agent-foreign",
            "proposed_lesson": "Teach the foreign employee.",
            "method_status": "unresolved",
            "applies_to": ["pricing"],
        },
    )
    assert response.status_code == 404, response.text

    created = _create_candidate(route_env)
    candidate_id = created["candidate"]["candidate_id"]
    route_env["agent"].workspace_id = "ws-2"
    route_env["db"].commit()
    confirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={
            "thread_id": "thread-1",
            "reviewer": "forged-owner",
            "expected_revision": 1,
        },
    )
    assert confirmed.status_code == 404, confirmed.text


def test_viewer_cannot_create_or_promote(route_env):
    route_env["client"].app.dependency_overrides[get_current_user] = (
        lambda: route_env["viewer"])
    response = route_env["client"].post(
        "/api/conversation-learning/candidates",
        json={
            "thread_id": "thread-1",
            "agent_id": "agent-1",
            "proposed_lesson": "Viewer lesson.",
            "method_status": "unresolved",
            "applies_to": ["pricing"],
        },
    )
    assert response.status_code == 403, response.text


def test_reviewer_identity_comes_from_authentication(route_env):
    created = _create_candidate(route_env)
    candidate_id = created["candidate"]["candidate_id"]
    confirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={
            "thread_id": "thread-1",
            "reviewer": "forged-owner",
            "expected_revision": 1,
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["candidate"]["confirmed_by"] == (
        "member@example.com")


def test_source_change_blocks_work_time_reuse_without_manual_revalidation(
        route_env):
    from core.student_learning_service import get_agent_lessons

    created = _create_candidate(route_env)
    candidate_id = created["candidate"]["candidate_id"]
    route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "forged-owner",
              "expected_revision": 1})
    promoted = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={"thread_id": "thread-1", "reviewer": "forged-owner",
              "expected_revision": 1})
    assert promoted.status_code == 200, promoted.text
    lesson_id = promoted.json()["lesson_id"]
    assert any(entry.get("id") == lesson_id
               for entry in get_agent_lessons(route_env["db"], "agent-1"))

    dataset = route_env["db"].query(DatasetEntry).filter(
        DatasetEntry.id == "ds-1").first()
    dataset.content_hash = "v2"
    route_env["db"].commit()
    assert not any(entry.get("id") == lesson_id
                   for entry in get_agent_lessons(route_env["db"], "agent-1"))

    fetched = route_env["client"].get(
        f"/api/conversation-learning/candidates/{candidate_id}",
        params={"thread_id": "thread-1"})
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["candidate"]["status"] == "invalidated"
    applied = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/apply",
        json={"thread_id": "thread-1", "rows": [{"Qty": 1, "Price": "10"}]})
    assert applied.status_code == 409, applied.text

    agent_row = route_env["db"].query(AgentRegistry).filter(
        AgentRegistry.id == "agent-1").first()
    raw = next(entry for entry in agent_row.configuration["learning"]["log"]
               if entry.get("id") == lesson_id)
    assert raw["stale"] is True


def test_promotion_blocks_after_source_change(route_env):
    from core.student_learning_service import get_agent_lessons

    created = _create_candidate(route_env)
    candidate_id = created["candidate"]["candidate_id"]
    route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "forged-owner",
              "expected_revision": 1})
    dataset = route_env["db"].query(DatasetEntry).filter(
        DatasetEntry.id == "ds-1").first()
    dataset.content_hash = "v2"
    route_env["db"].commit()
    promoted = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={"thread_id": "thread-1", "reviewer": "forged-owner",
              "expected_revision": 1})
    assert promoted.status_code == 409, promoted.text
    assert get_agent_lessons(route_env["db"], "agent-1") == []




def _promote_context_candidate(env, *, context, lesson, method=None):
    created = _create_candidate(
        env, lesson=lesson, context=context, method=method)
    candidate_id = created["candidate"]["candidate_id"]
    confirmed = env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "forged-owner",
              "expected_revision": 1})
    assert confirmed.status_code == 200, confirmed.text
    promoted = env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={"thread_id": "thread-1", "reviewer": "forged-owner",
              "expected_revision": 1})
    assert promoted.status_code == 200, promoted.text
    return candidate_id, promoted.json()


def test_apply_context_matching_wrong_missing(route_env):
    context = {"customer": "Customer-A", "qualification": "licensed"}
    candidate_id, promoted = _promote_context_candidate(
        route_env, context=context,
        lesson="Use the Customer-A licensed pricing method.")
    lesson_id = promoted["lesson_id"]

    matching = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/apply",
        json={"thread_id": "thread-1", "context": context,
              "rows": [{"Qty": 2, "Price": "7.50",
                        "Status": "approved", "Region": "south"}]})
    assert matching.status_code == 200, matching.text
    assert matching.json()["result"]["value"] == "15"

    wrong = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/apply",
        json={"thread_id": "thread-1",
              "context": {"customer": "Customer-B",
                          "qualification": "unlicensed"},
              "rows": [{"Qty": 1, "Price": "10"}]})
    assert wrong.status_code == 409, wrong.text
    assert wrong.json()["detail"]["reason"] == "teaching_context_mismatch"

    missing = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/apply",
        json={"thread_id": "thread-1",
              "context": {"customer": "Customer-A"},
              "rows": [{"Qty": 1, "Price": "10"}]})
    assert missing.status_code == 409, missing.text
    detail = missing.json()["detail"]
    assert detail["reason"] == "teaching_context_required"
    assert "qualification" in detail["applicability"]["missing"]

    fetched = route_env["client"].get(
        f"/api/conversation-learning/candidates/{candidate_id}",
        params={"thread_id": "thread-1"})
    assert fetched.json()["candidate"]["status"] == "promoted"
    assert fetched.json()["candidate"]["promoted_entry_id"] == lesson_id
    agent = route_env["db"].query(AgentRegistry).filter(
        AgentRegistry.id == "agent-1").first()
    assert len(agent.configuration["learning"]["log"]) == 1


def test_apply_conflicting_applicable_teaching(route_env):
    context = {"customer": "Customer-A", "qualification": "licensed"}
    first_id, _ = _promote_context_candidate(
        route_env, context=context,
        lesson="Use the Customer-A licensed sum method.",
        method={
            "intended_outcome": "Sum the order",
            "operation": "sum",
            "inputs": [{"concept": "amount", "column": "Price",
                        "unit": "USD"}],
            "output_unit": "USD",
            "transformation": "sum of Price",
            "rounding": {"places": 2, "stage": "final"},
        })
    _promote_context_candidate(
        route_env, context=context,
        lesson="Use the Customer-A licensed multiply method.",
        method={
            "intended_outcome": "Price the order",
            "operation": "multiply_sum",
            "inputs": [
                {"concept": "quantity", "column": "Qty", "unit": "units"},
                {"concept": "unit_price", "column": "Price", "unit": "USD"},
            ],
            "output_unit": "USD",
            "transformation": "quantity * unit_price",
            "rounding": {"places": 2, "stage": "final"},
        })
    applied = route_env["client"].post(
        f"/api/conversation-learning/candidates/{first_id}/apply",
        json={"thread_id": "thread-1", "context": context,
              "rows": [{"Qty": 2, "Price": "7.50"}]})
    assert applied.status_code == 409, applied.text
    assert applied.json()["detail"]["error"] == "teaching_context_conflict"


def test_context_survives_route_restart(route_env):
    context = {"customer": "Customer-A", "qualification": "licensed"}
    candidate_id, _ = _promote_context_candidate(
        route_env, context=context,
        lesson="Use the restart-safe Customer-A method.")
    bind = route_env["db"].get_bind()
    route_env["db"].close()
    factory = sessionmaker(bind=bind, expire_on_commit=False)
    db2 = factory()
    try:
        route_env["client"].app.dependency_overrides[get_db] = lambda: db2
        wrong = route_env["client"].post(
            f"/api/conversation-learning/candidates/{candidate_id}/apply",
            json={"thread_id": "thread-1",
                  "context": {"customer": "Customer-B",
                              "qualification": "unlicensed"},
                  "rows": [{"Qty": 1, "Price": "10"}]})
        assert wrong.status_code == 409, wrong.text
        matching = route_env["client"].post(
            f"/api/conversation-learning/candidates/{candidate_id}/apply",
            json={"thread_id": "thread-1", "context": context,
                  "rows": [{"Qty": 1, "Price": "10"}]})
        assert matching.status_code == 200, matching.text
        assert matching.json()["result"]["value"] == "10"
    finally:
        db2.close()


def test_route_lists_local_email_threads(route_env):
    response = route_env["client"].get(
        "/api/conversation-learning/threads")
    assert response.status_code == 200, response.text
    threads = response.json()["threads"]
    assert threads[0]["thread_id"] == "thread-1"
    assert threads[0]["subject"] == "Rates"
    assert threads[0]["message_count"] == 1


def test_route_evidence_resolves_attachment(route_env):
    response = route_env["client"].post(
        "/api/conversation-learning/evidence",
        json={"thread_id": "thread-1"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["coverage"]["messages_known"] is True
    assert body["coverage"]["max_reference_depth"] == 1
    assert body["coverage"]["depth_reached"] == 0
    edge = next(item for item in body["references"]
                if item["relation"] == "attachment")
    assert edge["resolution_status"] == "resolved"
    assert edge["target_binding"]["resource_id"] == "ds-1"
    assert edge["target_binding"]["source_version"] == "v1"


def test_route_candidate_review_confirm_promote(route_env):
    created = _create_candidate(route_env)
    assert created["review_ready"] is True, created
    candidate = created["candidate"]
    candidate_id = candidate["candidate_id"]
    assert candidate["revision"] == 1

    confirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={
            "thread_id": "thread-1",
            "reviewer": "owner",
            "expected_revision": 1,
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["candidate"]["status"] == "confirmed"

    promoted = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={
            "thread_id": "thread-1",
            "reviewer": "owner",
            "expected_revision": 1,
            "expected_digest": confirmed.json()["review"]["digest"],
        },
    )
    assert promoted.status_code == 200, promoted.text
    body = promoted.json()
    assert body["lesson_id"]
    assert body["candidate"]["status"] == "promoted"

    from core.student_learning_service import get_agent_lessons

    lessons = get_agent_lessons(route_env["db"], "agent-1")
    assert any(entry.get("lesson") ==
               "Use the confirmed rates workbook." for entry in lessons)

    applied = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/apply",
        json={"thread_id": "thread-1",
              "rows": [{"Qty": 2, "Price": "7.50",
                        "Status": "approved", "Region": "south"}]})
    assert applied.status_code == 200, applied.text
    assert applied.json()["result"]["value"] == "15"


def test_route_revise_is_revision_bound_and_clears_confirmation(route_env):
    created = _create_candidate(route_env)
    candidate_id = created["candidate"]["candidate_id"]
    confirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={
            "thread_id": "thread-1",
            "reviewer": "owner",
            "expected_revision": 1,
        },
    )
    assert confirmed.status_code == 200, confirmed.text

    missing_revision = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/revise",
        json={
            "thread_id": "thread-1",
            "proposed_lesson": "Use the corrected rates workbook.",
        },
    )
    assert missing_revision.status_code == 422, missing_revision.text

    revised = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/revise",
        json={
            "thread_id": "thread-1",
            "expected_revision": 1,
            "proposed_lesson": "Use the corrected rates workbook.",
        },
    )
    assert revised.status_code == 200, revised.text
    body = revised.json()
    assert body["candidate"]["candidate_id"] == candidate_id
    assert body["candidate"]["revision"] == 2
    assert body["candidate"]["status"] == "review_ready"
    assert body["candidate"]["confirmed_by"] is None
    assert body["candidate"]["confirmed_revision"] is None
    assert body["review"]["proposed_lesson"] == (
        "Use the corrected rates workbook.")
    # Unedited method and scope survive the correction byte-for-byte.
    method = body["review"]["method_and_assumptions"]["method"]
    assert method["operation"] == "multiply_sum"
    assert [item["column"] for item in method["inputs"]] == ["Qty", "Price"]
    assert method["rounding"] == {"places": 2, "stage": "final"}
    assert body["review"]["where_it_applies"]["applies_to"] == ["pricing"]

    stale = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/revise",
        json={
            "thread_id": "thread-1",
            "expected_revision": 1,
            "proposed_lesson": "Silent stale overwrite.",
        },
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"] == "candidate_revision_changed"

    current = route_env["client"].get(
        f"/api/conversation-learning/candidates/{candidate_id}",
        params={"thread_id": "thread-1"},
    )
    assert current.status_code == 200, current.text
    assert current.json()["candidate"]["revision"] == 2
    assert current.json()["review"]["proposed_lesson"] == (
        "Use the corrected rates workbook.")

    unconfirmed_promotion = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={
            "thread_id": "thread-1",
            "reviewer": "owner",
            "expected_revision": 2,
            "expected_digest": body["review"]["digest"],
        },
    )
    assert unconfirmed_promotion.status_code == 409, unconfirmed_promotion.text
    assert "candidate_not_confirmed" in unconfirmed_promotion.json()["detail"]

    reconfirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={
            "thread_id": "thread-1",
            "reviewer": "owner",
            "expected_revision": 2,
        },
    )
    assert reconfirmed.status_code == 200, reconfirmed.text
    promoted = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={
            "thread_id": "thread-1",
            "reviewer": "owner",
            "expected_revision": 2,
            "expected_digest": reconfirmed.json()["review"]["digest"],
        },
    )
    assert promoted.status_code == 200, promoted.text

    from core.student_learning_service import get_agent_lessons

    lessons = [entry.get("lesson") for entry in get_agent_lessons(
        route_env["db"], "agent-1")]
    assert "Use the corrected rates workbook." in lessons
    assert "Use the confirmed rates workbook." not in lessons


def test_route_correcting_promoted_lesson_retires_old_guidance(route_env):
    created = _create_candidate(route_env)
    candidate_id = created["candidate"]["candidate_id"]
    route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1},
    )
    promoted = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1,
              "expected_digest": created["review"]["digest"]},
    )
    assert promoted.status_code == 200, promoted.text

    from core.student_learning_service import get_agent_lessons

    assert [entry.get("lesson") for entry in get_agent_lessons(
        route_env["db"], "agent-1")] == ["Use the confirmed rates workbook."]

    revised = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/revise",
        json={"thread_id": "thread-1", "expected_revision": 1,
              "proposed_lesson": "Use the corrected rates workbook."},
    )
    assert revised.status_code == 200, revised.text
    assert revised.json()["candidate"]["status"] == "review_ready"
    # The old lesson is no longer work-time usable while the correction is
    # under review, and the same candidate remains the review handle.
    assert get_agent_lessons(route_env["db"], "agent-1") == []

    applied = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/apply",
        json={"thread_id": "thread-1",
              "rows": [{"Qty": 2, "Price": "7.50"}]},
    )
    assert applied.status_code == 409, applied.text
    assert applied.json()["detail"] == "candidate_review_ready_not_promoted"

    reconfirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 2},
    )
    assert reconfirmed.status_code == 200, reconfirmed.text
    repromoted = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 2,
              "expected_digest": reconfirmed.json()["review"]["digest"]},
    )
    assert repromoted.status_code == 200, repromoted.text
    assert [entry.get("lesson") for entry in get_agent_lessons(
        route_env["db"], "agent-1")] == ["Use the corrected rates workbook."]


def test_route_revise_denies_terminal_foreign_and_viewer(route_env):
    rejected = _create_candidate(route_env, lesson="Rejected rates rule.")
    rejected_id = rejected["candidate"]["candidate_id"]
    response = route_env["client"].post(
        f"/api/conversation-learning/candidates/{rejected_id}/reject",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "reason": "not applicable", "expected_revision": 1},
    )
    assert response.status_code == 200, response.text

    terminal = route_env["client"].post(
        f"/api/conversation-learning/candidates/{rejected_id}/revise",
        json={"thread_id": "thread-1", "expected_revision": 1,
              "proposed_lesson": "Revive the rejected rule."},
    )
    assert terminal.status_code == 409, terminal.text
    assert terminal.json()["detail"] == "candidate_rejected"

    foreign = _create_candidate(route_env, lesson="Scoped rates rule.")
    foreign_id = foreign["candidate"]["candidate_id"]
    route_env["client"].app.dependency_overrides[get_current_user] = (
        lambda: route_env["empty_user"])
    hidden = route_env["client"].post(
        f"/api/conversation-learning/candidates/{foreign_id}/revise",
        json={"thread_id": "thread-1", "expected_revision": 1,
              "proposed_lesson": "Overwrite another workspace's lesson."},
    )
    assert hidden.status_code == 404, hidden.text

    route_env["client"].app.dependency_overrides[get_current_user] = (
        lambda: route_env["viewer"])
    denied = route_env["client"].post(
        f"/api/conversation-learning/candidates/{foreign_id}/revise",
        json={"thread_id": "thread-1", "expected_revision": 1,
              "proposed_lesson": "Viewer overwrite."},
    )
    assert denied.status_code == 403, denied.text

    route_env["client"].app.dependency_overrides[get_current_user] = (
        lambda: route_env["user"])


def test_route_stale_correction_after_peer_commit_is_409(route_env, monkeypatch):
    """Mounted route: read rev1, peer commits rev2, stale POST must lose."""
    from core.conversation_learning import load_candidate, revise_candidate

    created = _create_candidate(route_env)
    candidate_id = created["candidate"]["candidate_id"]
    stale = load_candidate(route_env["db"], "thread-1", candidate_id)
    assert stale is not None and stale.revision == 1

    peer = sessionmaker(
        bind=route_env["db"].get_bind(), expire_on_commit=False)()
    try:
        peer_candidate = load_candidate(peer, "thread-1", candidate_id)
        peer_revised = revise_candidate(
            peer, peer_candidate, proposed_lesson="Peer correction.",
            expected_revision=1)
        assert peer_revised.revision == 2
    finally:
        peer.close()

    import api.conversation_learning_routes as learning_routes

    # Reproduce the real stale-tab interleaving: the route's scoped load
    # already happened before the peer transaction committed.
    monkeypatch.setattr(
        learning_routes, "_load_scoped", lambda *args, **kwargs: stale)
    response = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/revise",
        json={
            "thread_id": "thread-1",
            "expected_revision": 1,
            "expected_status": "review_ready",
            "proposed_lesson": "Stale tab overwrite.",
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "candidate_revision_changed"

    check = sessionmaker(
        bind=route_env["db"].get_bind(), expire_on_commit=False)()
    try:
        fresh = load_candidate(check, "thread-1", candidate_id)
        assert fresh is not None
        assert fresh.revision == 2
        assert fresh.proposed_lesson == "Peer correction."
    finally:
        check.close()


def test_route_stale_correction_cannot_retire_newer_promotion(
    route_env, monkeypatch,
):
    from core.conversation_learning import load_candidate, promote_candidate

    created = _create_candidate(route_env)
    candidate_id = created["candidate"]["candidate_id"]
    confirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1},
    )
    assert confirmed.status_code == 200, confirmed.text
    stale = load_candidate(route_env["db"], "thread-1", candidate_id)
    assert stale is not None and stale.status == "confirmed"

    peer = sessionmaker(
        bind=route_env["db"].get_bind(), expire_on_commit=False)()
    try:
        peer_candidate = load_candidate(peer, "thread-1", candidate_id)
        promoted = promote_candidate(
            peer, peer_candidate, reviewer="owner", expected_revision=1)
        old_entry_id = promoted["lesson_id"]
    finally:
        peer.close()

    import api.conversation_learning_routes as learning_routes

    monkeypatch.setattr(
        learning_routes, "_load_scoped", lambda *args, **kwargs: stale)
    response = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/revise",
        json={
            "thread_id": "thread-1",
            "expected_revision": 1,
            "expected_status": "confirmed",
            "proposed_lesson": "Stale correction.",
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "candidate_status_changed"

    # The newer promotion is untouched: its lesson is usable and not stale.
    from core.student_learning_service import get_agent_lessons

    check = sessionmaker(
        bind=route_env["db"].get_bind(), expire_on_commit=False)()
    try:
        assert [entry["lesson"] for entry in get_agent_lessons(
            check, "agent-1")] == ["Use the confirmed rates workbook."]
        agent = check.query(AgentRegistry).filter(
            AgentRegistry.id == "agent-1").first()
        entry = next(
            item for item in agent.configuration["learning"]["log"]
            if str(item.get("id")) == str(old_entry_id))
        assert entry.get("stale") is not True
        assert entry["details"]["conversation_learning"].get(
            "revalidation_required") is not True
    finally:
        check.close()


def test_route_resolve_is_revision_bound(route_env):
    from core.conversation_learning import load_candidate, revise_candidate

    created = _create_candidate(
        route_env, context={"region": {"value": "north"}})
    candidate_id = created["candidate"]["candidate_id"]
    dep = created["review"]["unresolved_questions"][0]

    missing = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/resolve",
        json={"thread_id": "thread-1", "dependency_id": dep["dependency_id"],
              "column": "Region"},
    )
    assert missing.status_code == 422, missing.text

    peer = sessionmaker(
        bind=route_env["db"].get_bind(), expire_on_commit=False)()
    try:
        peer_candidate = load_candidate(peer, "thread-1", candidate_id)
        revise_candidate(
            peer, peer_candidate, proposed_lesson="Peer correction.",
            expected_revision=1)
    finally:
        peer.close()

    stale = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/resolve",
        json={"thread_id": "thread-1", "dependency_id": dep["dependency_id"],
              "column": "Region", "expected_revision": 1},
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"] == "candidate_revision_changed"

    fresh = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/resolve",
        json={"thread_id": "thread-1", "dependency_id": dep["dependency_id"],
              "column": "Region", "expected_revision": 2},
    )
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["candidate"]["revision"] == 3


def test_route_stale_confirm_promote_reject_after_peer_commit_lose(
    route_env, monkeypatch,
):
    """All candidate mutations read the peer's latest revision under guard."""
    from core.conversation_learning import load_candidate, revise_candidate
    from core.models import ConversationEvent

    created = _create_candidate(route_env)
    candidate_id = created["candidate"]["candidate_id"]
    stale = load_candidate(route_env["db"], "thread-1", candidate_id)
    assert stale is not None and stale.revision == 1

    peer = sessionmaker(
        bind=route_env["db"].get_bind(), expire_on_commit=False)()
    try:
        peer_candidate = load_candidate(peer, "thread-1", candidate_id)
        revise_candidate(
            peer, peer_candidate, proposed_lesson="Peer correction.",
            expected_revision=1)
    finally:
        peer.close()

    import api.conversation_learning_routes as learning_routes

    monkeypatch.setattr(
        learning_routes, "_load_scoped", lambda *args, **kwargs: stale)
    confirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1},
    )
    assert confirmed.status_code == 409, confirmed.text
    assert confirmed.json()["detail"] == "candidate_revision_changed"

    promoted = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1, "expected_digest": stale.digest},
    )
    assert promoted.status_code == 409, promoted.text
    assert promoted.json()["detail"] == "candidate_revision_changed"

    rejected = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/reject",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "reason": "stale rejection", "expected_revision": 1},
    )
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["detail"] == "candidate_revision_changed"

    check = sessionmaker(
        bind=route_env["db"].get_bind(), expire_on_commit=False)()
    try:
        fresh = load_candidate(check, "thread-1", candidate_id)
        assert fresh is not None
        assert fresh.revision == 2
        assert fresh.status == "review_ready"
        assert fresh.proposed_lesson == "Peer correction."
        kinds = [
            row.kind for row in check.query(ConversationEvent).filter(
                ConversationEvent.conversation_id == "thread-1").all()
        ]
        assert kinds.count("learning_candidate_revised") == 1
        assert "learning_candidate_confirmed" not in kinds
        assert "learning_candidate_promoted" not in kinds
        assert "learning_candidate_rejected" not in kinds
    finally:
        check.close()


def test_route_rejects_unreviewed_candidate(route_env):
    created = _create_candidate(route_env, lesson="Use the unreviewed rule.")
    candidate_id = created["candidate"]["candidate_id"]
    promoted = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={
            "thread_id": "thread-1",
            "reviewer": "owner",
            "expected_revision": 1,
        },
    )
    assert promoted.status_code == 409, promoted.text
    assert "candidate_not_confirmed" in promoted.json()["detail"]


def test_route_scope_hides_foreign_candidate(route_env):
    created = _create_candidate(route_env)
    candidate_id = created["candidate"]["candidate_id"]
    route_env["client"].app.dependency_overrides[get_current_user] = (
        lambda: route_env["empty_user"])
    response = route_env["client"].get(
        f"/api/conversation-learning/candidates/{candidate_id}",
        params={"thread_id": "thread-1"},
    )
    assert response.status_code == 404, response.text


def _route_commercial_terms():
    return {
        "currency": {"value": "usd"},
        "freight": {"value": "12.50", "currency": "usd"},
        "tax_rate": {"value": "0.20"},
        "tax_amount": {"value": "2.50", "currency": "usd"},
        "tax_basis": {"value": "exempt"},
    }


def _route_expected_terms():
    return {
        "currency": {"value": "USD"},
        "freight": {"value": "12.50", "currency": "USD"},
        "tax_rate": {"value": "0.20"},
        "tax_amount": {"value": "2.50", "currency": "USD"},
        "tax_basis": {"value": "exempt"},
    }


def test_route_commercial_terms_review_promote_and_revision_patch(route_env):
    from core.student_learning_service import get_agent_lessons

    created = _create_candidate(
        route_env, lesson="Apply the reviewed freight and tax terms.",
        method={}, method_status="unresolved",
        context={"customer": "Customer-A"},
        commercial_terms=_route_commercial_terms())
    assert created["review_ready"] is True, created
    candidate = created["candidate"]
    candidate_id = candidate["candidate_id"]
    expected = _route_expected_terms()
    assert candidate["method_status"] == "not_applicable"
    assert candidate["commercial_terms"] == expected
    assert created["review"]["commercial_terms"] == expected

    confirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1},
    )
    assert confirmed.status_code == 200, confirmed.text
    promoted = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1,
              "expected_digest": confirmed.json()["review"]["digest"]},
    )
    assert promoted.status_code == 200, promoted.text
    details = promoted.json()["entry"]["details"]["conversation_learning"]
    assert details["commercial_terms"] == expected
    assert details["reviewed_by"] == "member@example.com"
    lesson_id = promoted.json()["lesson_id"]
    visible = get_agent_lessons(
        route_env["db"], "agent-1", include_context_bound=True)
    assert [entry["id"] for entry in visible] == [lesson_id]

    # Omitting commercial_terms preserves the reviewed mapping.
    preserved = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/revise",
        json={"thread_id": "thread-1", "expected_revision": 1,
              "proposed_lesson": "Apply the reviewed terms exactly."},
    )
    assert preserved.status_code == 200, preserved.text
    assert preserved.json()["candidate"]["commercial_terms"] == expected
    assert get_agent_lessons(
        route_env["db"], "agent-1", include_context_bound=True) == []

    # An explicit empty mapping clears it.
    cleared = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/revise",
        json={"thread_id": "thread-1", "expected_revision": 2,
              "commercial_terms": {}},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["candidate"]["commercial_terms"] == {}
    assert cleared.json()["review"]["commercial_terms"] == {}


def test_route_commercial_terms_require_reviewed_context(route_env):
    created = _create_candidate(
        route_env, lesson="Apply unscoped terms.",
        method={}, method_status="unresolved", context={},
        commercial_terms=_route_commercial_terms())
    assert created["review_ready"] is False, created
    assert any(
        dep["kind"] == "commercial_terms"
        for dep in created["blocking"]
    )
    candidate_id = created["candidate"]["candidate_id"]
    confirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1},
    )
    assert confirmed.status_code == 409, confirmed.text
    assert confirmed.json()["detail"] == "candidate_not_review_ready"


def test_route_rejects_invalid_commercial_terms_without_writing(route_env):
    invalid = route_env["client"].post(
        "/api/conversation-learning/candidates",
        json={
            "thread_id": "thread-1",
            "agent_id": "agent-1",
            "proposed_lesson": "Apply invalid terms.",
            "method_status": "not_applicable",
            "applies_to": ["pricing"],
            "context": {"customer": "Customer-A"},
            "commercial_terms": {
                "freight": {"value": "10", "formula": "a+b"},
            },
            "authority_message_id": "m1",
            "authority_excerpt": "Use the attached workbook",
        },
    )
    assert invalid.status_code == 400, invalid.text
    assert "commercial_term_field_unsupported" in invalid.json()["detail"]

    created = _create_candidate(
        route_env, lesson="Apply valid terms.", method={},
        method_status="unresolved", context={"customer": "Customer-A"},
        commercial_terms=_route_commercial_terms())
    candidate_id = created["candidate"]["candidate_id"]
    invalid_revision = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/revise",
        json={"thread_id": "thread-1", "expected_revision": 1,
              "commercial_terms": {"duty": {"value": "1"}}},
    )
    assert invalid_revision.status_code == 400, invalid_revision.text
    current = route_env["client"].get(
        f"/api/conversation-learning/candidates/{candidate_id}",
        params={"thread_id": "thread-1"},
    )
    assert current.status_code == 200, current.text
    assert current.json()["candidate"]["revision"] == 1
    assert current.json()["candidate"]["commercial_terms"] == (
        _route_expected_terms())


def _history_url(candidate_id: str) -> str:
    return f"/api/conversation-learning/candidates/{candidate_id}/history"


def test_route_correction_reason_and_history_survive_confirm_promote(
        route_env):
    import json

    created = _create_candidate(route_env, lesson="Use the first workbook.")
    candidate_id = created["candidate"]["candidate_id"]

    revised = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/revise",
        json={
            "thread_id": "thread-1",
            "expected_revision": 1,
            "proposed_lesson": "Use the corrected workbook.",
            "reason": "First workbook was superseded.",
        },
    )
    assert revised.status_code == 200, revised.text
    assert revised.json()["candidate"]["revision"] == 2

    history = route_env["client"].get(
        _history_url(candidate_id), params={"thread_id": "thread-1"})
    assert history.status_code == 200, history.text
    body = history.json()
    assert body["read_only"] is True
    assert body["signatures"]["present"] is False
    newest = body["events"][0]
    assert newest["kind"] == "learning_candidate_revised"
    # The actor is the authenticated caller, not the body's changed_by field.
    assert newest["actor"] == "member@example.com"
    assert newest["reason"] == "First workbook was superseded."
    assert newest["before"]["proposed_lesson"] == "Use the first workbook."
    assert newest["after"]["proposed_lesson"] == "Use the corrected workbook."
    assert newest["recorded_at"]
    # The raw source message body is never dumped through history.
    serialized = json.dumps(body)
    assert "Use the attached workbook to price this order." not in serialized

    bounded = route_env["client"].get(
        _history_url(candidate_id),
        params={"thread_id": "thread-1", "limit": 1})
    assert bounded.status_code == 200, bounded.text
    assert bounded.json()["coverage"]["returned"] == 1
    assert bounded.json()["coverage"]["has_more"] is True
    assert bounded.json()["coverage"]["history_complete"] is False

    # Reading history did not mutate the candidate: the normal review path
    # still confirms and promotes the same revision.
    current = route_env["client"].get(
        f"/api/conversation-learning/candidates/{candidate_id}",
        params={"thread_id": "thread-1"})
    assert current.status_code == 200, current.text
    assert current.json()["candidate"]["revision"] == 2

    confirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 2},
    )
    assert confirmed.status_code == 200, confirmed.text
    promoted = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 2,
              "expected_digest": confirmed.json()["review"]["digest"]},
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["candidate"]["status"] == "promoted"

    after = route_env["client"].get(
        _history_url(candidate_id), params={"thread_id": "thread-1"})
    assert after.status_code == 200, after.text
    after_body = after.json()
    assert [event["kind"] for event in after_body["events"]] == [
        "learning_candidate_promoted",
        "learning_candidate_confirmed",
        "learning_candidate_revised",
        "learning_candidate_created",
    ]
    # Earlier rows are untouched by later decisions (append-only).
    revised_row = next(
        event for event in after_body["events"]
        if event["kind"] == "learning_candidate_revised")
    assert revised_row["event_id"] == newest["event_id"]
    assert revised_row["reason"] == newest["reason"]
    assert revised_row["status"] == "review_ready"


def test_route_history_negatives_use_current_scope_and_authority(route_env):
    created = _create_candidate(route_env, lesson="Scoped history lesson.")
    candidate_id = created["candidate"]["candidate_id"]
    route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/revise",
        json={"thread_id": "thread-1", "expected_revision": 1,
              "proposed_lesson": "Scoped corrected lesson.",
              "reason": "scope run"},
    )

    missing_thread = route_env["client"].get(
        _history_url(candidate_id), params={"thread_id": "thread-missing"})
    assert missing_thread.status_code == 404, missing_thread.text

    missing_candidate = route_env["client"].get(
        _history_url("lc-missing"), params={"thread_id": "thread-1"})
    assert missing_candidate.status_code == 404, missing_candidate.text

    route_env["client"].app.dependency_overrides[get_current_user] = (
        lambda: route_env["empty_user"])
    foreign_workspace = route_env["client"].get(
        _history_url(candidate_id), params={"thread_id": "thread-1"})
    assert foreign_workspace.status_code == 404, foreign_workspace.text

    route_env["client"].app.dependency_overrides[get_current_user] = (
        lambda: route_env["viewer"])
    denied_role = route_env["client"].get(
        _history_url(candidate_id), params={"thread_id": "thread-1"})
    assert denied_role.status_code == 403, denied_role.text

    route_env["client"].app.dependency_overrides[get_current_user] = (
        lambda: route_env["user"])
    route_env["user"].is_active = False
    route_env["db"].commit()
    try:
        deactivated = route_env["client"].get(
            _history_url(candidate_id), params={"thread_id": "thread-1"})
        assert deactivated.status_code == 403, deactivated.text
    finally:
        route_env["user"].is_active = True
        route_env["db"].commit()

    restored = route_env["client"].get(
        _history_url(candidate_id), params={"thread_id": "thread-1"})
    assert restored.status_code == 200, restored.text
    assert restored.json()["coverage"]["total_events"] == 2

    # No credentials at all: the route's normal dependency refuses (401).
    route_env["client"].app.dependency_overrides.pop(get_current_user)
    try:
        unauthenticated = route_env["client"].get(
            _history_url(candidate_id), params={"thread_id": "thread-1"})
        assert unauthenticated.status_code == 401, unauthenticated.text
    finally:
        route_env["client"].app.dependency_overrides[get_current_user] = (
            lambda: route_env["user"])


def test_history_export_reads_beyond_one_page_and_reports_scope_and_scan_limits(
        route_env, monkeypatch):
    import json
    from datetime import timedelta

    from core import conversation_learning as learning
    from core.models import ConversationEvent

    created = _create_candidate(route_env)
    candidate = created["candidate"]
    db = route_env["db"]
    first = db.query(ConversationEvent).filter_by(kind="learning_candidate_created").one()

    def append_record(index, workspace, lesson, *, recorded_scope=None, **source):
        db.add(ConversationEvent(
            conversation_id="thread-1", kind="learning_candidate_revised",
            workspace_id=recorded_scope or workspace, tenant_id="t-1",
            created_at=first.created_at - timedelta(seconds=index),
            payload_json=json.dumps({"candidate": {
                **candidate, "workspace_id": workspace, "proposed_lesson": lesson, **source,
            }}),
        ))

    append_record(1, "ws-foreign", "Foreign revision should never export")
    append_record(2, "ws-1", "Conflicting ledger scope should never export", recorded_scope="ws-foreign")
    append_record(3, "ws-1", "Private revision should never export",
                  source_scope="user_global", source_owner_id="different-member")
    append_record(4, "ws-1", "Owners can export their private revision",
                  source_scope="user_global", source_owner_id="user-1")
    for index in range(5, 57):
        append_record(index, "ws-1", f"Recorded history entry {index}")
    db.commit()
    original_count = db.query(ConversationEvent).count()
    endpoint = _history_url(candidate["candidate_id"])
    page = route_env["client"].get(
        endpoint, params={"thread_id": "thread-1", "limit": 50},
    ).json()
    assert page["coverage"]["returned"] == 50
    assert page["coverage"]["has_more"] is True

    download = route_env["client"].get(
        endpoint + "/export", params={"thread_id": "thread-1", "limit": 1, "offset": 1},
    )
    assert download.status_code == 200
    assert download.headers["cache-control"] == "no-store"
    assert download.headers["content-disposition"] == 'attachment; filename="learning-revision-history.json"'
    exported = download.json()
    assert len(exported["events"]) == 54
    assert exported["events"][:50] == page["events"]
    assert exported["coverage"]["out_of_scope_events_excluded"] == 3
    assert exported["coverage"]["history_complete"] is False
    assert exported["coverage"]["has_more"] is False
    assert "Foreign revision should never export" not in download.text

    assert "Conflicting ledger scope should never export" not in download.text
    assert "Private revision should never export" not in download.text
    assert "Owners can export their private revision" in download.text

    monkeypatch.setattr(learning, "HISTORY_SCAN_LIMIT", 54)
    limited = route_env["client"].get(endpoint + "/export", params={"thread_id": "thread-1"})
    assert limited.status_code == 200
    limited_events = limited.json()["events"]
    assert limited_events[:-1] == exported["events"][:50]
    assert limited_events[-1]["event_id"] == exported["events"][50]["event_id"]
    assert limited_events[-1]["after"] == exported["events"][50]["after"]
    assert limited_events[-1]["before"] is None
    assert limited.json()["coverage"]["scan_truncated"] is True
    assert limited.json()["coverage"]["history_complete"] is False
    assert db.query(ConversationEvent).count() == original_count


@pytest.mark.parametrize("change_source", [False, True])
def test_exact_source_conflict_blocks_confirmation_and_stale_source_blocks_promotion(
    route_env, change_source,
):
    from core.student_learning_service import _workspace_lessons, get_agent_lessons

    db = route_env["db"]
    client = route_env["client"]
    audit = db.get(CanvasAudit, "audit-1")
    assertion = "Approved freight for Customer A: USD 12.50."
    message = {**audit.details_json["messages"][0], "body": assertion, "attachments": []}
    audit.details_json = {**audit.details_json, "messages": [message]}
    db.commit()

    created = client.post("/api/conversation-learning/candidates", json={
        "thread_id": "thread-1", "agent_id": "agent-1",
        "proposed_lesson": "Use the reviewed freight.",
        "context": {"customer": "Customer A"},
        "commercial_terms": {"freight": {"value": "91.00", "currency": "USD"}},
        "authority_message_id": "m1", "authority_excerpt": assertion,
    })
    assert created.status_code == 200, created.text
    payload = created.json()
    assert payload["review"]["evidence_screen"] == {"freight": "conflicts_with_source"}
    path = f"/api/conversation-learning/candidates/{payload['candidate']['candidate_id']}"
    request = {"thread_id": "thread-1", "reviewer": "owner", "expected_revision": 1}
    blocked = client.post(f"{path}/confirm", json=request)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"] == "candidate_not_review_ready"
    assert get_agent_lessons(db, "agent-1", include_context_bound=True) == []

    corrected = client.post(f"{path}/revise", json={
        **request, "commercial_terms": {"freight": {"value": "12.50", "currency": "USD"}},
    })
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["review"]["evidence_screen"] == {"freight": "matches_source"}
    request["expected_revision"] = 2
    confirmed = client.post(f"{path}/confirm", json=request)
    assert confirmed.status_code == 200, confirmed.text

    if change_source:
        amended = {**message, "body": "Approved freight for Customer A: USD 15.00."}
        audit.details_json = {**audit.details_json, "messages": [amended]}
        db.commit()
    promoted = client.post(f"{path}/promote", json={
        **request, "expected_digest": confirmed.json()["review"]["digest"],
    })
    lessons = get_agent_lessons(db, "agent-1", include_context_bound=True)
    assert promoted.status_code == (409 if change_source else 200), promoted.text
    if change_source:
        assert lessons == []
    else:
        lesson_id = promoted.json()["lesson_id"]
        assert [lesson["id"] for lesson in lessons] == [lesson_id]
        db.add(AgentRegistry(
            id="agent-sibling", name="Sibling", category="sales",
            role="sales_assistant", type="worker", capabilities=[],
            module_path="x", class_name="X", status="supervised",
            workspace_id="ws-1", tenant_id="t-1",
        ))
        db.commit()
        assert [lesson["id"] for lesson in _workspace_lessons(
            db, "agent-sibling")] == [lesson_id]
        audit.details_json = {
            **audit.details_json,
            "messages": [{
                **message, "body": "Approved freight for Customer A: USD 15.00.",
            }],
        }
        db.commit()
        with sessionmaker(bind=db.get_bind())() as fresh_db:
            assert get_agent_lessons(
                fresh_db, "agent-1", include_context_bound=True,
            ) == []
            assert _workspace_lessons(fresh_db, "agent-sibling") == []


def test_email_evidence_budget_applies_to_the_requested_thread(route_env):
    from datetime import datetime, timezone

    from core.conversation_learning import collect_email_thread_evidence

    db = route_env["db"]
    db.add_all([
        CanvasAudit(
            id=f"other-thread-audit-{index}", canvas_id="canvas-1", tenant_id="t-1",
            user_id="user-1", canvas_type="email", action_type="import_eml",
            created_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
            details_json={"thread_id": f"other-thread-{index}", "messages": [{
                "message_id": f"other-message-{index}", "body": "Unrelated email",
            }]},
        )
        for index in range(201)
    ])
    db.commit()

    client = route_env["client"]
    response = client.get("/api/conversation-learning/threads/thread-1/evidence")
    assert response.status_code == 200, response.text
    evidence = response.json()
    assert evidence["coverage"]["source_access"] == "available", evidence
    assert evidence["coverage"]["messages_truncated"] is False
    assert [message["message_id"] for message in evidence["messages"]] == ["m1"]


    user = db.get(User, "user-1")
    exact_limit = collect_email_thread_evidence(db, user, "thread-1", audit_limit=1)
    assert exact_limit.coverage.messages_truncated is False
    db.add(CanvasAudit(
        id="same-thread-old-audit", canvas_id="canvas-1", tenant_id="t-1",
        user_id="user-1", canvas_type="email", action_type="import_eml",
        created_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
        details_json={"thread_id": "thread-1", "messages": [{
            "message_id": "old-message", "body": "Earlier related email",
        }]},
    ))
    db.commit()
    genuinely_truncated = collect_email_thread_evidence(db, user, "thread-1", audit_limit=1)
    assert genuinely_truncated.coverage.messages_truncated is True


def _email_preview_evidence(route_env):
    from core.conversation_learning import (
        SOURCE_KIND_EMAIL,
        collect_thread_evidence,
    )

    return collect_thread_evidence(
        route_env["db"],
        route_env["user"],
        "thread-1",
        SOURCE_KIND_EMAIL,
    )


def _install_preview_model(monkeypatch, on_call):
    import core.llm_service as llm_service
    from core.llm import pinned_planning

    calls = []

    class FakeLLMService:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    async def fake_pinned_call(service, **kwargs):
        calls.append(kwargs)
        return on_call(kwargs)

    monkeypatch.setattr(llm_service, "LLMService", FakeLLMService)
    monkeypatch.setattr(
        pinned_planning, "pinned_structured_call", fake_pinned_call,
    )
    return calls


def _literal_preview_result(excerpt):
    return {
        "suggestions": [{
            "classification": "observed_fact",
            "statement": "Use the attached workbook to price this order.",
            "scope": "Order pricing in this email thread.",
            "citations": [{"ref": 1, "excerpt": excerpt}],
        }],
    }


def test_email_fact_suggestions_preview_valid_literal_citation_and_no_writes(
        route_env, monkeypatch):
    from core.models import ConversationEvent

    db = route_env["db"]
    client = route_env["client"]
    evidence = _email_preview_evidence(route_env)
    message = evidence.messages[0]
    assert message.source_access_status == "available"
    assert "Use the attached workbook" in message.authored_text
    before_events = db.query(ConversationEvent).count()
    before_candidates = client.get(
        "/api/conversation-learning/threads/thread-1/candidates")
    assert before_candidates.status_code == 200, before_candidates.text
    assert before_candidates.json()["candidates"] == []
    calls = _install_preview_model(
        monkeypatch,
        lambda kwargs: _literal_preview_result("Use the attached workbook"),
    )

    response = client.post(
        "/api/conversation-learning/email-fact-suggestions/preview",
        json={
            "agent_id": "agent-1",
            "thread_id": "thread-1",
            "source_revision": evidence.source_revision,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True
    assert body["source_revision"] == evidence.source_revision
    assert len(body["suggestions"]) == 1
    citation = body["suggestions"][0]["citations"][0]
    assert citation["excerpt"] == "Use the attached workbook"
    assert citation["message_id"] == message.message_id
    assert citation["revision"] == message.revision
    assert "sent_at" in citation
    if isinstance(message.sent_at, str):
        assert citation["sent_at"] == message.sent_at
    assert len(calls) == 1
    assert "Use the attached workbook" in calls[0]["prompt"]
    assert db.query(ConversationEvent).count() == before_events
    after_candidates = client.get(
        "/api/conversation-learning/threads/thread-1/candidates")
    assert after_candidates.status_code == 200, after_candidates.text
    assert after_candidates.json() == before_candidates.json()
    assert after_candidates.json()["candidates"] == []


def test_email_fact_suggestions_preview_ignores_quoted_only_and_unavailable_evidence(
        route_env, monkeypatch):
    import api.conversation_learning_routes as learning_routes

    client = route_env["client"]
    evidence = _email_preview_evidence(route_env)
    message = evidence.messages[0]
    quoted_only = message.model_copy(update={
        "source_access_status": "available",
        "authored_segments": [],
        "quoted_segments": [
            "Quoted: Use the attached workbook to price this order."],
        "body": "> Quoted: Use the attached workbook to price this order.",
    })
    unavailable = message.model_copy(update={
        "message_id": "m-unavailable",
        "source_access_status": "unavailable",
        "authored_segments": [
            "Unavailable body text should never be evidence."],
        "body": "Unavailable body text should never be evidence.",
    })
    assert quoted_only.authored_text == ""
    assert quoted_only.quoted_text
    synthetic = evidence.model_copy(
        update={"messages": [quoted_only, unavailable]},
    )
    monkeypatch.setattr(
        learning_routes, "_evidence", lambda *args, **kwargs: synthetic,
    )
    calls = _install_preview_model(
        monkeypatch,
        lambda kwargs: _literal_preview_result(
            "Use the attached workbook"),
    )

    response = client.post(
        "/api/conversation-learning/email-fact-suggestions/preview",
        json={
            "agent_id": "agent-1",
            "thread_id": "thread-1",
            "source_revision": evidence.source_revision,
        },
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "available": False,
        "source_revision": evidence.source_revision,
        "suggestions": [],
    }
    assert calls == []


def test_email_fact_suggestions_preview_rejects_fabricated_citation(
        route_env, monkeypatch):
    client = route_env["client"]
    evidence = _email_preview_evidence(route_env)
    calls = _install_preview_model(
        monkeypatch,
        lambda kwargs: _literal_preview_result(
            "Fabricated rates claim not authored in the email."),
    )

    response = client.post(
        "/api/conversation-learning/email-fact-suggestions/preview",
        json={
            "agent_id": "agent-1",
            "thread_id": "thread-1",
            "source_revision": evidence.source_revision,
        },
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "available": False,
        "source_revision": evidence.source_revision,
        "suggestions": [],
    }
    assert len(calls) == 1


def test_email_fact_suggestions_preview_refuses_non_member_role(
        route_env, monkeypatch):
    client = route_env["client"]
    evidence = _email_preview_evidence(route_env)
    calls = _install_preview_model(
        monkeypatch,
        lambda kwargs: _literal_preview_result(
            "Use the attached workbook"),
    )
    client.app.dependency_overrides[get_current_user] = (
        lambda: route_env["viewer"])

    response = client.post(
        "/api/conversation-learning/email-fact-suggestions/preview",
        json={
            "agent_id": "agent-1",
            "thread_id": "thread-1",
            "source_revision": evidence.source_revision,
        },
    )

    assert response.status_code == 403, response.text
    assert calls == []


def test_email_fact_suggestions_preview_rejects_stale_revision_before_call(
        route_env, monkeypatch):
    client = route_env["client"]
    evidence = _email_preview_evidence(route_env)
    calls = _install_preview_model(
        monkeypatch,
        lambda kwargs: _literal_preview_result(
            "Use the attached workbook"),
    )

    response = client.post(
        "/api/conversation-learning/email-fact-suggestions/preview",
        json={
            "agent_id": "agent-1",
            "thread_id": "thread-1",
            "source_revision": f"{evidence.source_revision}-stale",
        },
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "source_revision_changed"
    assert calls == []


def test_email_fact_suggestions_preview_rejects_stale_revision_after_await(
        route_env, monkeypatch):
    from core.models import ConversationEvent

    db = route_env["db"]
    client = route_env["client"]
    evidence = _email_preview_evidence(route_env)

    def mutate_source_then_return(kwargs):
        db.add(CanvasAudit(
            id="audit-2",
            canvas_id="canvas-1",
            tenant_id="t-1",
            user_id="user-1",
            canvas_type="email",
            action_type="import_eml",
            details_json={
                "thread_id": "thread-1",
                "messages": [{
                    "message_id": "m2",
                    "from_email": "owner@example.com",
                    "to_emails": ["agent@example.com"],
                    "subject": "Rates follow-up",
                    "body": "Use the revised workbook to price this order.",
                    "timestamp": "2026-10-30T11:00:00+00:00",
                    "attachments": [],
                }],
            },
        ))
        db.commit()
        return _literal_preview_result("Use the attached workbook")

    calls = _install_preview_model(monkeypatch, mutate_source_then_return)

    response = client.post(
        "/api/conversation-learning/email-fact-suggestions/preview",
        json={
            "agent_id": "agent-1",
            "thread_id": "thread-1",
            "source_revision": evidence.source_revision,
        },
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "source_revision_changed"
    assert len(calls) == 1
    updated = _email_preview_evidence(route_env)
    assert updated.source_revision != evidence.source_revision
    assert db.query(ConversationEvent).count() == 0


def test_email_fact_suggestions_preview_timeout_is_bounded_and_unavailable(
        route_env, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    import api.conversation_learning_routes as learning_routes

    client = route_env["client"]
    evidence = _email_preview_evidence(route_env)
    calls = _install_preview_model(
        monkeypatch,
        lambda kwargs: _literal_preview_result(
            "Use the attached workbook"),
    )
    seen_timeouts = []

    async def simulated_wait_for(awaitable, timeout):
        seen_timeouts.append(timeout)
        awaitable.close()
        raise asyncio.TimeoutError

    monkeypatch.setattr(
        learning_routes,
        "asyncio",
        SimpleNamespace(
            wait_for=simulated_wait_for,
            TimeoutError=asyncio.TimeoutError,
        ),
    )

    response = client.post(
        "/api/conversation-learning/email-fact-suggestions/preview",
        json={
            "agent_id": "agent-1",
            "thread_id": "thread-1",
            "source_revision": evidence.source_revision,
        },
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "available": False,
        "source_revision": evidence.source_revision,
        "suggestions": [],
    }
    assert seen_timeouts == [50]
    assert calls == []


def test_email_suggestion_schema_bounds_suggestions_and_citations():
    from pydantic import ValidationError

    from core.email_fact_suggestions import EmailSuggestionOutput

    citation = {"ref": 1, "excerpt": "literal"}
    suggestion = {
        "classification": "observed_fact",
        "statement": "Statement",
        "scope": "Scope",
    }
    parsed = EmailSuggestionOutput.model_validate({
        "suggestions": [
            {**suggestion, "citations": [citation, citation]}
            for _ in range(3)
        ],
    })
    assert len(parsed.suggestions) == 3
    with pytest.raises(ValidationError):
        EmailSuggestionOutput.model_validate({
            "suggestions": [{
                **suggestion,
                "citations": [citation, citation, citation],
            }],
        })
    with pytest.raises(ValidationError):
        EmailSuggestionOutput.model_validate({
            "suggestions": [{**suggestion, "citations": []}],
        })
    with pytest.raises(ValidationError):
        EmailSuggestionOutput.model_validate({
            "suggestions": [
                {**suggestion, "citations": [citation]}
                for _ in range(4)
            ],
        })


def _email_binding_payload(evidence, *, excerpt="Use the attached workbook"):
    message = evidence.messages[0]
    return {
        "source_revision": evidence.source_revision,
        "citations": [{
            "message_id": message.message_id,
            "revision": message.revision,
            "excerpt": excerpt,
        }],
    }


def _create_email_bound_candidate(env, evidence, binding, *,
                                  context=None, lesson="Use the workbook."):
    return env["client"].post(
        "/api/conversation-learning/candidates",
        json={
            "thread_id": "thread-1", "agent_id": "agent-1",
            "proposed_lesson": lesson,
            "method_status": "not_applicable",
            "applies_to": ["pricing"],
            "context": context if context is not None else {
                "customer": "Customer-A", "qualification": "licensed"},
            "authority_message_id": "m1",
            "authority_excerpt": "Use the attached workbook",
            "email_source_binding": binding,
        },
    )


def test_route_email_source_binding_is_reviewed_and_promoted(route_env):
    from core.student_learning_service import get_agent_lessons

    evidence = _email_preview_evidence(route_env)
    binding = _email_binding_payload(evidence)
    created = _create_email_bound_candidate(route_env, evidence, binding)
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["candidate"]["email_source_binding"] == binding
    assert body["review"]["email_source_binding"] == binding
    assert body["review_ready"] is True, body
    candidate_id = body["candidate"]["candidate_id"]

    confirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1},
    )
    assert confirmed.status_code == 200, confirmed.text
    promoted = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1,
              "expected_digest": confirmed.json()["review"]["digest"]},
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["review"]["email_source_binding"] == binding
    details = promoted.json()["entry"]["details"]["conversation_learning"]
    assert details["email_source_binding"] == binding
    lesson_id = promoted.json()["lesson_id"]
    assert any(entry.get("id") == lesson_id for entry in get_agent_lessons(
        route_env["db"], "agent-1", include_context_bound=True))


def test_route_email_source_binding_preserves_literal_multiline_quote(
        route_env):
    from core.models import CanvasAudit
    from core.student_learning_service import get_agent_lessons
    from core.conversation_learning import normalize_email_source_binding

    db = route_env["db"]
    client = route_env["client"]
    audit = db.get(CanvasAudit, "audit-1")
    body = (
        "Use the attached workbook  \n"
        "\tto price   this order.\n"
        "  Keep aligned\tcolumns  as written."
    )
    excerpt = "Use the attached workbook  \n\tto price   this order."
    audit.details_json = {
        **audit.details_json,
        "messages": [{
            **audit.details_json["messages"][0],
            "body": body,
        }],
    }
    db.commit()

    evidence = _email_preview_evidence(route_env)
    assert excerpt in evidence.messages[0].authored_text
    binding = _email_binding_payload(evidence, excerpt=excerpt)
    assert normalize_email_source_binding(binding) == binding

    created = _create_email_bound_candidate(route_env, evidence, binding)
    assert created.status_code == 200, created.text
    created_body = created.json()
    assert created_body["candidate"]["email_source_binding"] == binding
    assert created_body["review"]["email_source_binding"] == binding
    candidate_id = created_body["candidate"]["candidate_id"]

    reopened = client.get(
        f"/api/conversation-learning/candidates/{candidate_id}",
        params={"thread_id": "thread-1"},
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["candidate"]["status"] == "review_ready"
    assert reopened.json()["candidate"]["email_source_binding"] == binding

    confirmed = client.post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1},
    )
    assert confirmed.status_code == 200, confirmed.text
    promoted = client.post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1,
              "expected_digest": confirmed.json()["review"]["digest"]},
    )
    assert promoted.status_code == 200, promoted.text
    lesson_id = promoted.json()["lesson_id"]
    details = promoted.json()["entry"]["details"]["conversation_learning"]
    assert details["email_source_binding"] == binding
    assert any(entry.get("id") == lesson_id for entry in get_agent_lessons(
        db, "agent-1", include_context_bound=True))

    # Once the authorized text changes, the literal quote no longer matches
    # and work-time recall withholds the promoted lesson.
    audit.details_json = {
        **audit.details_json,
        "messages": [{
            **audit.details_json["messages"][0],
            "body": (
                "Use the attached workbook to price this order. "
                "Keep aligned columns as written."
            ),
        }],
    }
    db.commit()
    assert all(entry.get("id") != lesson_id for entry in get_agent_lessons(
        db, "agent-1", include_context_bound=True))
    stale = client.get(
        f"/api/conversation-learning/candidates/{candidate_id}",
        params={"thread_id": "thread-1"},
    )
    assert stale.status_code == 200, stale.text
    assert stale.json()["candidate"]["status"] == "invalidated"


def test_route_email_source_binding_rejects_unacceptable_altered_quote(
        route_env):
    from core.conversation_learning import normalize_email_source_binding
    from core.models import CanvasAudit, ConversationEvent

    db = route_env["db"]
    audit = db.get(CanvasAudit, "audit-1")
    body = "Use the attached workbook  \n\tto price   this order."
    audit.details_json = {
        **audit.details_json,
        "messages": [{
            **audit.details_json["messages"][0],
            "body": body,
            "attachments": [],
        }],
    }
    db.commit()
    evidence = _email_preview_evidence(route_env)
    before = db.query(ConversationEvent).count()

    with pytest.raises(ValueError):
        normalize_email_source_binding({
            "source_revision": evidence.source_revision,
            "citations": [{
                "message_id": evidence.messages[0].message_id,
                "revision": evidence.messages[0].revision,
                "excerpt": "x" * 501,
            }],
        })

    for altered in (
        "Use the attached workbook to price this order.",
        "Use the attached workbook  \n    to price   this order.",
        "Use the attached workbook  \n\tto price this order.",
    ):
        rejected = _create_email_bound_candidate(
            route_env, evidence,
            _email_binding_payload(evidence, excerpt=altered),
        )
        assert rejected.status_code == 400, rejected.text
        assert rejected.json()["detail"] == (
            "authority_excerpt_not_in_authored_segment")
    assert db.query(ConversationEvent).count() == before


def test_route_email_source_binding_rejects_stale_unauthored_and_unscoped(
        route_env):
    from core.models import ConversationEvent

    evidence = _email_preview_evidence(route_env)
    valid = _email_binding_payload(evidence)
    before = route_env["db"].query(ConversationEvent).count()

    stale = _create_email_bound_candidate(
        route_env, evidence,
        {"source_revision": "stale-revision", "citations": valid["citations"]})
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"] == "source_revision_changed"

    unauthored = _create_email_bound_candidate(
        route_env, evidence,
        _email_binding_payload(evidence, excerpt="Fabricated authored claim"))
    assert unauthored.status_code == 400, unauthored.text
    assert unauthored.json()["detail"] == (
        "authority_excerpt_not_in_authored_segment")

    unscoped = _create_email_bound_candidate(
        route_env, evidence, valid, context={"workspace_id": "ws-1"})
    assert unscoped.status_code == 400, unscoped.text
    assert unscoped.json()["detail"] == (
        "email_source_binding_context_required")

    too_many = _create_email_bound_candidate(
        route_env, evidence,
        {"source_revision": valid["source_revision"],
         "citations": valid["citations"] * 3})
    assert too_many.status_code == 422, too_many.text
    assert route_env["db"].query(ConversationEvent).count() == before


def test_route_email_source_binding_refuses_stale_and_filters_runtime_reuse(
        route_env):
    from core.models import CanvasAudit, ConversationEvent
    from core.student_learning_service import get_agent_lessons

    db = route_env["db"]
    client = route_env["client"]
    evidence = _email_preview_evidence(route_env)
    binding = _email_binding_payload(evidence)
    lesson_id = None

    first = _create_email_bound_candidate(route_env, evidence, binding)
    assert first.status_code == 200, first.text
    first_id = first.json()["candidate"]["candidate_id"]
    assert client.post(
        f"/api/conversation-learning/candidates/{first_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1}).status_code == 200
    promoted = client.post(
        f"/api/conversation-learning/candidates/{first_id}/promote",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1,
              "expected_digest": first.json()["review"]["digest"]})
    assert promoted.status_code == 200, promoted.text
    lesson_id = promoted.json()["lesson_id"]
    assert any(entry.get("id") == lesson_id for entry in get_agent_lessons(
        db, "agent-1", include_context_bound=True))

    to_confirm = _create_email_bound_candidate(route_env, evidence, binding)
    to_revise = _create_email_bound_candidate(route_env, evidence, binding)
    to_promote = _create_email_bound_candidate(route_env, evidence, binding)
    assert to_confirm.status_code == to_revise.status_code == 200
    assert to_promote.status_code == 200
    promote_id = to_promote.json()["candidate"]["candidate_id"]
    assert client.post(
        f"/api/conversation-learning/candidates/{promote_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1}).status_code == 200

    audit = db.get(CanvasAudit, "audit-1")
    audit.details_json = {
        **audit.details_json,
        "messages": [{
            **audit.details_json["messages"][0],
            "body": "Use the attached workbook to price this order. Updated.",
        }],
    }
    db.commit()

    confirm_id = to_confirm.json()["candidate"]["candidate_id"]
    confirm = client.post(
        f"/api/conversation-learning/candidates/{confirm_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1})
    assert confirm.status_code == 409, confirm.text
    assert confirm.json()["detail"] == "candidate_invalidated"

    revise_id = to_revise.json()["candidate"]["candidate_id"]
    revise = client.post(
        f"/api/conversation-learning/candidates/{revise_id}/revise",
        json={"thread_id": "thread-1", "expected_revision": 1,
              "proposed_lesson": "Use the updated workbook."})
    assert revise.status_code == 409, revise.text
    assert revise.json()["detail"] == "candidate_invalidated"

    promote = client.post(
        f"/api/conversation-learning/candidates/{promote_id}/promote",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1,
              "expected_digest": to_promote.json()["review"]["digest"]})
    assert promote.status_code == 409, promote.text

    assert all(entry.get("id") != lesson_id for entry in get_agent_lessons(
        db, "agent-1", include_context_bound=True))
    fetched = client.get(
        f"/api/conversation-learning/candidates/{first_id}",
        params={"thread_id": "thread-1"})
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["candidate"]["status"] == "invalidated"
    assert db.query(ConversationEvent).filter(
        ConversationEvent.kind == "learning_candidate_promoted").count() == 1


def _add_same_workspace_mentor(env):
    mentor = User(
        id="user-mentor", email="mentor@example.com", hashed_password="x",
        first_name="M", last_name="Mentor", role="member", status="active",
        workspace_id="ws-1", tenant_id="t-1", is_active=True)
    env["db"].add(mentor)
    env["db"].commit()
    return mentor


def test_email_bound_candidate_same_workspace_mentor_can_confirm(route_env):
    from core.conversation_learning import (
        SOURCE_KIND_EMAIL,
        collect_thread_evidence,
    )

    db = route_env["db"]
    mentor = _add_same_workspace_mentor(route_env)
    evidence = _email_preview_evidence(route_env)
    created = _create_email_bound_candidate(
        route_env, evidence, _email_binding_payload(evidence))
    assert created.status_code == 200, created.text
    assert created.json()["candidate"]["source_owner_id"] == "user-1"
    mentor_evidence = collect_thread_evidence(
        db, mentor, "thread-1", SOURCE_KIND_EMAIL)
    assert mentor_evidence.source_revision != evidence.source_revision
    route_env["client"].app.dependency_overrides[get_current_user] = (
        lambda: mentor)
    candidate_id = created.json()["candidate"]["candidate_id"]
    confirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "mentor",
              "expected_revision": 1})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["candidate"]["confirmed_by"] == (
        "mentor@example.com")


def test_email_bound_candidate_original_owner_change_is_stale(route_env):
    db = route_env["db"]
    mentor = _add_same_workspace_mentor(route_env)
    evidence = _email_preview_evidence(route_env)
    created = _create_email_bound_candidate(
        route_env, evidence, _email_binding_payload(evidence))
    assert created.status_code == 200, created.text
    route_env["user"].workspace_id = "ws-other"
    db.commit()
    route_env["client"].app.dependency_overrides[get_current_user] = (
        lambda: mentor)
    candidate_id = created.json()["candidate"]["candidate_id"]
    confirmed = route_env["client"].post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "mentor",
              "expected_revision": 1})
    assert confirmed.status_code == 409, confirmed.text
    assert confirmed.json()["detail"] == "candidate_invalidated"


@pytest.mark.parametrize("marker", [{}, [], None, "malformed"])
def test_work_time_withholds_invalid_explicit_email_binding_marker(
        route_env, marker):
    from sqlalchemy.orm.attributes import flag_modified

    from core.student_learning_service import get_agent_lessons

    db = route_env["db"]
    client = route_env["client"]
    evidence = _email_preview_evidence(route_env)
    created = _create_email_bound_candidate(
        route_env, evidence, _email_binding_payload(evidence))
    assert created.status_code == 200, created.text
    candidate_id = created.json()["candidate"]["candidate_id"]
    assert client.post(
        f"/api/conversation-learning/candidates/{candidate_id}/confirm",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1}).status_code == 200
    promoted = client.post(
        f"/api/conversation-learning/candidates/{candidate_id}/promote",
        json={"thread_id": "thread-1", "reviewer": "owner",
              "expected_revision": 1,
              "expected_digest": created.json()["review"]["digest"]})
    assert promoted.status_code == 200, promoted.text
    lesson_id = promoted.json()["lesson_id"]
    assert any(entry.get("id") == lesson_id for entry in get_agent_lessons(
        db, "agent-1", include_context_bound=True))

    agent = db.query(AgentRegistry).filter(
        AgentRegistry.id == "agent-1").first()
    entry = next(item for item in agent.configuration["learning"]["log"]
                 if item.get("id") == lesson_id)
    learning = entry["details"]["conversation_learning"]
    learning["email_source_binding"] = marker
    flag_modified(agent, "configuration")
    db.commit()
    assert all(entry.get("id") != lesson_id for entry in get_agent_lessons(
        db, "agent-1", include_context_bound=True))

    # Legacy journals with no explicit marker key keep their prior behavior.
    del learning["email_source_binding"]
    flag_modified(agent, "configuration")
    db.commit()
    assert any(entry.get("id") == lesson_id for entry in get_agent_lessons(
        db, "agent-1", include_context_bound=True))


_SERVICE_BODY = (
    "For licensed Customer A, apply the reviewed hourly service rate "
    "shown in this schedule."
)


def _set_authored_email_body(route_env, body):
    audit = route_env["db"].get(CanvasAudit, "audit-1")
    audit.details_json = {
        **audit.details_json,
        "messages": [{
            **audit.details_json["messages"][0],
            "body": body,
            "attachments": [],
        }],
    }
    route_env["db"].commit()


def _service_price_context(**overrides):
    context = {
        "customer": "Customer A",
        "qualification": "licensed",
        "effective_from": "2020-01-01T00:00:00Z",
        "effective_to": "2099-01-01T00:00:00Z",
    }
    context.update(overrides)
    return context


def _service_price_terms(**overrides):
    term = {
        "value": "125.00",
        "currency": "usd",
        "unit": " Hour ",
    }
    term.update(overrides)
    return {"service_unit_price": term}


def _post_service_price(route_env, evidence, *, terms=None, context=None,
                        binding=None, include_binding=True, body=None):
    body = _SERVICE_BODY if body is None else body
    payload = {
        "thread_id": "thread-1",
        "agent_id": "agent-1",
        "proposed_lesson": "Apply the reviewed service unit price.",
        "method": {},
        "method_status": "unresolved",
        "applies_to": ["pricing"],
        "context": (context if context is not None
                    else _service_price_context()),
        "commercial_terms": (terms if terms is not None
                             else _service_price_terms()),
        "authority_message_id": "m1",
        "authority_excerpt": body,
    }
    if include_binding:
        payload["email_source_binding"] = (
            binding if binding is not None
            else _email_binding_payload(evidence, excerpt=body))
    return route_env["client"].post(
        "/api/conversation-learning/candidates", json=payload)


def test_route_typed_service_unit_price_review_confirm_promote_and_source(
        route_env, tmp_path, monkeypatch):
    from api.assignment_routes import router as assignment_router
    from core.student_learning_service import get_agent_lessons

    route_env["client"].app.include_router(assignment_router)
    monkeypatch.setattr("core.database.get_db_session", route_env["factory"])
    monkeypatch.setenv("ATOM_ASSIGNMENT_OUTBOX", str(tmp_path / "outbox.jsonl"))
    monkeypatch.setenv("ATOM_OFFICE_DIR", str(tmp_path))

    _set_authored_email_body(route_env, _SERVICE_BODY)
    evidence = _email_preview_evidence(route_env)
    expected_binding = _email_binding_payload(evidence, excerpt=_SERVICE_BODY)
    created = _post_service_price(route_env, evidence)
    assert created.status_code == 200, created.text
    payload = created.json()
    expected_terms = {"service_unit_price": {
        "value": "125.00", "currency": "USD", "unit": "hour",
    }}
    assert payload["candidate"]["commercial_terms"] == expected_terms
    assert payload["review"]["commercial_terms"] == expected_terms
    assert payload["candidate"]["method_status"] == "not_applicable"
    assert payload["review_ready"] is True, payload
    assert payload["review"]["evidence_screen"] == {
        "service_unit_price": "unresolved"}
    assert payload["candidate"]["email_source_binding"] == expected_binding
    assert payload["candidate"]["context"] == _service_price_context()
    candidate_id = payload["candidate"]["candidate_id"]
    path = f"/api/conversation-learning/candidates/{candidate_id}"

    confirmed = route_env["client"].post(f"{path}/confirm", json={
        "thread_id": "thread-1", "reviewer": "owner",
        "expected_revision": 1,
    })
    assert confirmed.status_code == 200, confirmed.text
    first_digest = confirmed.json()["review"]["digest"]

    revised = route_env["client"].post(f"{path}/revise", json={
        "thread_id": "thread-1", "expected_revision": 1,
        "commercial_terms": {"service_unit_price": {
            "value": "130.00", "currency": "USD", "unit": "visit",
        }},
    })
    assert revised.status_code == 200, revised.text
    revised_body = revised.json()
    assert revised_body["candidate"]["revision"] == 2
    assert revised_body["candidate"]["confirmed_revision"] is None
    assert revised_body["candidate"]["commercial_terms"] == {
        "service_unit_price": {
            "value": "130.00", "currency": "USD", "unit": "visit",
        }}
    assert revised_body["candidate"]["email_source_binding"] == expected_binding
    assert revised_body["candidate"]["context"] == _service_price_context()
    assert revised_body["review"]["digest"] != first_digest

    stale = route_env["client"].post(f"{path}/promote", json={
        "thread_id": "thread-1", "reviewer": "owner",
        "expected_revision": 2, "expected_digest": first_digest,
    })
    assert stale.status_code == 409, stale.text

    reconfirmed = route_env["client"].post(f"{path}/confirm", json={
        "thread_id": "thread-1", "reviewer": "owner",
        "expected_revision": 2,
    })
    assert reconfirmed.status_code == 200, reconfirmed.text
    promoted = route_env["client"].post(f"{path}/promote", json={
        "thread_id": "thread-1", "reviewer": "owner",
        "expected_revision": 2,
        "expected_digest": reconfirmed.json()["review"]["digest"],
    })
    assert promoted.status_code == 200, promoted.text
    details = promoted.json()["entry"]["details"]["conversation_learning"]
    assert details["commercial_terms"] == (
        revised_body["candidate"]["commercial_terms"])
    assert details["email_source_binding"] == expected_binding
    assert details["context"] == _service_price_context()
    lesson_id = promoted.json()["lesson_id"]
    assert any(entry.get("id") == lesson_id for entry in get_agent_lessons(
        route_env["db"], "agent-1", include_context_bound=True))

    import asyncio
    from fastapi import HTTPException
    from api.assignment_routes import EmployeeObjectiveStart, _prepare_employee_objective
    from core.assignment_quote import _quote_calculate
    from core.reviewed_service_price import resolve_reviewed_service_price

    arguments = {
        "agent_id": "agent-1",
        "workspace_id": "ws-1",
        "tenant_id": "t-1",
        "task_context": {"customer": "Customer A", "qualification": "licensed"},
        "quote_line": {
            "item_id": "licensed", "quantity": "3", "unit": "visit",
            "price_basis": "rate", "pack_size": 1, "currency": "USD",
        },
        "now": "2027-01-05T00:00:00Z",
    }
    resolved = resolve_reviewed_service_price(route_env["db"], **arguments)
    assert resolved is not None, details
    assert resolved["line_item"]["unit_price"] == "130.00"
    assert resolved["receipt"]["lesson_id"] == lesson_id
    assert resolved["receipt"]["revision"] == 2

    request = {
        "objective": "Prepare an inspection service quote and local draft reply.",
        "agent_id": "agent-1",
        "requested_output": "document_reply",
        "idempotency_key": "reviewed-rate-persisted-probe",
        "use_reviewed_service_price": True,
        "quote_lines": [arguments["quote_line"]],
        "task_context": arguments["task_context"],
        "use_model": False,
        "teaching_terms": {
            "currency": "USD", "freight": "0", "tax_basis": "none",
        },
    }

    def prepare(**overrides):
        return asyncio.run(_prepare_employee_objective(
            EmployeeObjectiveStart.model_validate({**request, **overrides}),
            route_env["user"], route_env["db"],
        ))

    plan = prepare()["plan"]
    assert all(step["effect"] == "local" for step in plan["steps"])
    calculation = next(
        step["inputs"] for step in plan["steps"]
        if step["adapter"] == "quote.calculate"
    )
    assert {item["kind"] for item in plan["deliverables"]} >= {
        "document", "email_draft",
    }
    assert plan["provenance"]["reviewed_service_price"]["receipt"][
        "lesson_id"] == lesson_id
    result = asyncio.run(_quote_calculate(calculation, {"assignment": plan}))
    assert result["calculation_receipt"]["total"] == "390.00", result
    assert calculation["reviewed_service_price_receipt"]["email_source_binding"] == (
        expected_binding)

    with pytest.raises(HTTPException) as missing:
        prepare(teaching_terms={"currency": "USD"})
    assert missing.value.status_code == 422

    launch = route_env["client"].post("/api/assignments/from-objective", json=request)
    assert launch.status_code == 200, launch.text
    from api.assignment_routes import _executor
    launched = launch.json()
    executor = _executor({"workspace_id": "ws-1", "tenant_id": "t-1"})
    assignment = executor.lifecycle.get_assignment(launched["run_id"])
    assert assignment["status"] == "completed", {
        "status": assignment["status"],
        "steps": [(step["adapter"], step["status"]) for step in assignment["steps"]],
        "deliverables": [(item["kind"], item["status"])
                         for item in assignment["deliverables"]],
    }
    assert {item["kind"] for item in assignment["deliverables"]
            if item["status"] == "applied"} >= {"document", "email_draft"}

    from io import BytesIO
    from pathlib import Path

    from docx import Document

    draft = next(step["result"]["draft"] for step in assignment["steps"]
                 if step["adapter"] == "email.draft")
    assert draft["draft_only"] is True
    assert draft["send_performed"] is False
    assert "390.00" in draft["body"]
    assert all(step["effect"] == "local" for step in assignment["steps"])
    outbox = Path(os.environ["ATOM_ASSIGNMENT_OUTBOX"])
    assert not outbox.exists() or not outbox.read_text().strip()

    document = next(item for item in assignment["deliverables"]
                    if item["kind"] == "document")
    run_id = launched["run_id"]
    document_id = document["deliverable_id"]
    downloaded = route_env["client"].get(
        f"/api/assignments/{run_id}/deliverables/{document_id}/download"
    )
    assert downloaded.status_code == 200, downloaded.text
    word = Document(BytesIO(downloaded.content))
    text = [paragraph.text for paragraph in word.paragraphs]
    text.extend(cell.text for table in word.tables for row in table.rows
                for cell in row.cells)
    assert "390.00" in "\n".join(text)
    assert "130.00" in "\n".join(text)

    status = route_env["client"].get(f"/api/assignments/{run_id}")
    assert status.status_code == 200, status.text
    projected_step = next(step for step in status.json()["assignment"]["steps"]
                          if step["adapter"] == "quote.calculate")
    assert projected_step["reviewed_service_price"] == {
        "value": "130.00", "currency": "USD", "unit": "visit",
        "lesson_id": lesson_id, "lesson_revision": "2",
        "digest": reconfirmed.json()["review"]["digest"],
        "source_revision": expected_binding["source_revision"],
    }

    def launch_quote(**overrides):
        return route_env["client"].post(
            "/api/assignments/from-objective", json={**request, **overrides},
        )

    replay = launch_quote()
    assert replay.status_code == 200, replay.text
    assert replay.json()["run_id"] == run_id

    repeat = launch_quote(
        objective="Prepare a second service quote and local reply.",
        idempotency_key="reviewed-rate-second-quote",
        quote_lines=[{**arguments["quote_line"], "quantity": "2"}],
        teaching_terms={
            "currency": "USD", "freight": "20.00",
            "tax_basis": "rate", "tax_rate": "0.13",
        },
    )
    assert repeat.status_code == 200, repeat.text
    repeat_assignment = executor.lifecycle.get_assignment(repeat.json()["run_id"])
    assert repeat_assignment["status"] == "completed", repeat_assignment["status"]
    repeat_quote = next(step for step in repeat_assignment["steps"]
                        if step["adapter"] == "quote.calculate")
    assert repeat_quote["result"]["calculation_receipt"]["total"] == "313.80"
    assert repeat_quote["inputs"]["reviewed_service_price_receipt"]["lesson_id"] == lesson_id
    excluded = launch_quote(
        idempotency_key="reviewed-rate-outside-qualification",
        quote_lines=[{**arguments["quote_line"], "item_id": "unlicensed"}],
        task_context={**arguments["task_context"], "qualification": "unlicensed"},
    )
    assert excluded.status_code == 422, excluded.text
    assert excluded.json()["detail"]["error"] == "reviewed_service_price_unavailable"
    assert resolve_reviewed_service_price(
        route_env["db"], **{**arguments, "now": "2100-01-01T00:00:00Z"}
    ) is None

    _set_authored_email_body(route_env, _SERVICE_BODY + " Updated.")
    assert resolve_reviewed_service_price(route_env["db"], **arguments) is None
    stale = launch_quote(idempotency_key="reviewed-rate-stale-price")
    assert stale.status_code == 422, stale.text
    assert stale.json()["detail"]["error"] == "reviewed_service_price_unavailable"
    assert all(entry.get("id") != lesson_id for entry in get_agent_lessons(
        route_env["db"], "agent-1", include_context_bound=True))
    invalidated = route_env["client"].get(
        path, params={"thread_id": "thread-1"})
    assert invalidated.status_code == 200, invalidated.text
    assert invalidated.json()["candidate"]["status"] == "invalidated"


@pytest.mark.parametrize("term, detail", [
    ({"currency": "USD", "unit": "hour"},
     "commercial_term_value_required:service_unit_price"),
    ({"value": "0", "currency": "USD", "unit": "hour"},
     "commercial_term_value_not_positive:service_unit_price"),
    ({"value": "-5", "currency": "USD", "unit": "hour"},
     "commercial_term_value_invalid:service_unit_price"),
    ({"value": "1e3", "currency": "USD", "unit": "hour"},
     "commercial_term_value_invalid:service_unit_price"),
    ({"value": "NaN", "currency": "USD", "unit": "hour"},
     "commercial_term_value_invalid:service_unit_price"),
    ({"value": 125.0, "currency": "USD", "unit": "hour"},
     "commercial_term_value_invalid:service_unit_price"),
    ({"value": "125.00", "unit": "hour"},
     "commercial_term_currency_required:service_unit_price"),
    ({"value": "125.00", "currency": "US", "unit": "hour"},
     "commercial_term_currency_invalid:service_unit_price"),
    ({"value": "125.00", "currency": "USD"},
     "commercial_term_service_unit_required:service_unit_price"),
    ({"value": "125.00", "currency": "USD", "unit": "per/hour"},
     "commercial_term_service_unit_invalid:service_unit_price"),
    ({"value": "125.00", "currency": "USD", "unit": "x" * 41},
     "commercial_term_service_unit_invalid:service_unit_price"),
    ({"value": "125.00", "currency": "USD", "unit": "hour",
      "formula": "a/b"},
     "commercial_term_field_unsupported:service_unit_price:formula"),
])
def test_route_typed_service_unit_price_rejects_invalid_fields(
        route_env, term, detail):
    from core.models import ConversationEvent

    _set_authored_email_body(route_env, _SERVICE_BODY)
    evidence = _email_preview_evidence(route_env)
    before = route_env["db"].query(ConversationEvent).count()
    response = _post_service_price(
        route_env, evidence, terms={"service_unit_price": term})
    assert response.status_code == 400, response.text
    assert detail in response.json()["detail"]
    assert route_env["db"].query(ConversationEvent).count() == before


def test_route_typed_service_unit_price_requires_typed_qualification_and_scope(
        route_env):
    from core.models import ConversationEvent

    _set_authored_email_body(route_env, _SERVICE_BODY)
    evidence = _email_preview_evidence(route_env)
    before = route_env["db"].query(ConversationEvent).count()
    cases = [
        ({"customer": "Customer A",
          "effective_from": "2020-01-01T00:00:00Z",
          "effective_to": "2099-01-01T00:00:00Z"},
         "service_unit_price_qualification_required"),
        (_service_price_context(qualification=["licensed"]),
         "service_unit_price_qualification_required"),
        (_service_price_context(qualification="   "),
         "service_unit_price_qualification_required"),
        (_service_price_context(effective_from="not-a-date"),
         "service_unit_price_effective_from_invalid"),
        (_service_price_context(effective_to="not-a-date"),
         "service_unit_price_effective_to_invalid"),
        (_service_price_context(
            effective_from="2027-01-01T00:00:00Z",
            effective_to="2026-01-01T00:00:00Z"),
         "service_unit_price_effective_window_invalid"),
    ]
    for context, detail in cases:
        response = _post_service_price(
            route_env, evidence, context=context)
        assert response.status_code == 400, response.text
        assert response.json()["detail"] == detail
    assert route_env["db"].query(ConversationEvent).count() == before


def test_route_typed_service_unit_price_requires_current_authored_email_source(
        route_env):
    from core.models import ConversationEvent

    _set_authored_email_body(route_env, _SERVICE_BODY)
    evidence = _email_preview_evidence(route_env)
    before = route_env["db"].query(ConversationEvent).count()

    missing = _post_service_price(route_env, evidence, include_binding=False)
    assert missing.status_code == 400, missing.text
    assert missing.json()["detail"] == (
        "service_unit_price_email_source_required")

    stale_binding = {
        **_email_binding_payload(evidence, excerpt=_SERVICE_BODY),
        "source_revision": "stale-revision",
    }
    stale = _post_service_price(route_env, evidence, binding=stale_binding)
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"] == "source_revision_changed"

    unauthored = _post_service_price(
        route_env, evidence,
        binding=_email_binding_payload(
            evidence, excerpt="Fabricated service rate."))
    assert unauthored.status_code == 400, unauthored.text
    assert unauthored.json()["detail"] == (
        "authority_excerpt_not_in_authored_segment")
    assert route_env["db"].query(ConversationEvent).count() == before


def test_route_typed_service_unit_price_revision_cannot_drop_required_scope(
        route_env):
    from core.models import ConversationEvent

    _set_authored_email_body(route_env, _SERVICE_BODY)
    evidence = _email_preview_evidence(route_env)
    created = _post_service_price(route_env, evidence)
    assert created.status_code == 200, created.text
    candidate_id = created.json()["candidate"]["candidate_id"]
    path = f"/api/conversation-learning/candidates/{candidate_id}"
    before = route_env["db"].query(ConversationEvent).count()

    rejected = route_env["client"].post(f"{path}/revise", json={
        "thread_id": "thread-1", "expected_revision": 1,
        "context": {"customer": "Customer A"},
    })
    assert rejected.status_code == 400, rejected.text
    assert rejected.json()["detail"] == (
        "service_unit_price_qualification_required")
    assert route_env["db"].query(ConversationEvent).count() == before
    current = route_env["client"].get(
        path, params={"thread_id": "thread-1"})
    assert current.status_code == 200, current.text
    assert current.json()["candidate"]["revision"] == 1
    assert current.json()["candidate"]["context"] == _service_price_context()


@pytest.mark.parametrize("terms, expected_tax", [
    ({"tax_basis": "none"}, {"basis": "none"}),
    ({"tax_basis": "rate", "tax_rate": "0.13"},
     {"basis": "rate", "rate": "0.13", "authority_ref": "tax_rate"}),
    ({"tax_basis": "amount", "tax_amount": "12.50"},
     {"basis": "amount", "amount": "12.50", "authority_ref": "tax_amount"}),
])
def test_reviewed_rate_quote_terms(terms, expected_tax):
    from api.assignment_routes import _reviewed_service_price_terms

    snapshot = {"terms": {"currency": "USD", "freight": "0", **terms}}
    calculation, receipt = _reviewed_service_price_terms(
        snapshot, context={}, quote_currency="USD", now="2027-01-01T00:00:00Z",
    )
    assert calculation == {
        "currency": "USD", "freight": "0", "tax": expected_tax,
    }
    assert receipt["freight"]["role"] == "freight_amount"


@pytest.mark.parametrize("terms", [
    {"currency": "USD", "tax_basis": "none"},
    {"currency": "USD", "freight": "0"},
    {"currency": "CAD", "freight": "0", "tax_basis": "none"},
    {"currency": "USD", "freight": "0", "tax_basis": "none", "tax_rate": "0.13"},
    {"currency": "USD", "freight": "0", "tax_basis": "none", "gross_margin": "0.1"},
    {"currency": "USD", "freight": "0", "tax_basis": "rate"},
    {"currency": "USD", "freight": "0", "tax_basis": {"value": "amount"},
     "tax_amount": "12.50"},
])
def test_reviewed_rate_quote_terms_reject_missing_or_conflicting_inputs(terms):
    from fastapi import HTTPException
    from api.assignment_routes import _reviewed_service_price_terms

    with pytest.raises(HTTPException) as caught:
        _reviewed_service_price_terms(
            {"terms": terms}, context={}, quote_currency="USD", now="2027-01-01T00:00:00Z",
        )
    assert caught.value.status_code == 422
