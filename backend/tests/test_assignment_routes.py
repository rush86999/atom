"""Public assignment-route approval authority controls.

These exercise the real FastAPI assignment routes with a scratch database,
not the executor helper directly.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from datetime import datetime, timedelta
from functools import lru_cache
from tempfile import TemporaryDirectory

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("TESTING", "1")

from core.assignment_executor import (
    AssignmentExecutor,
    NeedsContext,
    WaitingForExternal,
    default_adapter_registry,
)
from core.assignment_plan import new_assignment, new_step, new_teaching_snapshot
from core.auth import get_current_user
from core.base_routes import BaseAPIRouter
from core.database import get_db
import core.assignment_controlled_transport  # noqa: F401,E402
from core.goals.goal_run_service import GoalRunService
from core.goals.goal_service import GoalService
from core.models import (
    Base, DatasetEntry, GoalRun, HITLAction, HITLActionStatus,
    IngestedDocument, IntegrationToken, User,
)
from core.task_lifecycle import TaskLifecycle
from tests.source_authority_fixtures import (
    SourceAuthority,
    bind_applied_read,
)


def _run(coro):
    return asyncio.run(coro)


from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world


@lru_cache(maxsize=1)
def _empty_assignment_schema():
    """Cache a blank database image for this fixture and its importers."""
    with TemporaryDirectory(prefix="assignment-schema-") as directory:
        path = Path(directory) / "routes.db"
        engine = create_engine(f"sqlite:///{path}")
        try:
            Base.metadata.create_all(engine)
        finally:
            engine.dispose()
        return path.read_bytes()


@pytest.fixture()
def route_env(tmp_path, monkeypatch, request):
    actor_id, workspace_id, tenant_id = getattr(
        request, "param", ("lead-1", "ws-1", "tenant-1"),
    )
    monkeypatch.setenv(
        "ATOM_ASSIGNMENT_OUTBOX", str(tmp_path / "controlled-outbox.jsonl"))
    monkeypatch.setenv("ATOM_OFFICE_DIR", str(tmp_path))
    monkeypatch.setenv("ATOM_ASSIGNMENT_ALLOW_INTERNAL_PATHS", "1")
    monkeypatch.setenv("ATOM_ASSIGNMENT_INTERNAL_FIXTURE_ROOT", str(tmp_path))
    path = tmp_path / "routes.db"
    path.write_bytes(_empty_assignment_schema())
    engine = create_engine(f"sqlite:///{path}")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
    users = {
        "member": User(
            id="member-1", email="member@example.com", hashed_password="x",
            first_name="M", last_name="One", role="member", status="active",
            workspace_id=workspace_id, tenant_id=tenant_id, is_active=True),
        "lead": User(
            id=actor_id, email="lead@example.com", hashed_password="x",
            first_name="L", last_name="One", role="team_lead",
            status="active", workspace_id=workspace_id, tenant_id=tenant_id,
            is_active=True),
        "other": User(
            id="lead-2", email="other@example.com", hashed_password="x",
            first_name="O", last_name="Two", role="team_lead",
            status="active", workspace_id="ws-2", tenant_id="tenant-2",
            is_active=True),
    }
    for user in users.values():
        db.add(user)
    db.commit()

    runs = GoalRunService(
        workspace_id=workspace_id, tenant_id=tenant_id,
        session_factory=factory)
    goals = GoalService(
        workspace_id=workspace_id, tenant_id=tenant_id,
        session_factory=factory)
    lifecycle = TaskLifecycle(runs, goals)
    registry = default_adapter_registry.clone()
    executor = AssignmentExecutor(lifecycle, adapters=registry)

    # Route-created services use the application session factory.
    monkeypatch.setattr("core.database.get_db_session", factory)

    async def fake_request_intervention(**kwargs):
        action = HITLAction(
            id=f"hitl-{uuid.uuid4().hex[:8]}",
            workspace_id=kwargs.get("workspace_id"),
            tenant_id=kwargs.get("tenant_id"),
            action_type=kwargs.get("action_type"),
            platform=kwargs.get("platform"),
            params=kwargs.get("params") or {},
            reason=kwargs.get("reason"),
            status=HITLActionStatus.PENDING.value,
            user_id=kwargs.get("user_id"),
        )
        db.add(action)
        db.commit()
        db.refresh(action)
        return {"status": "PAUSED", "action_id": action.id}

    monkeypatch.setattr(
        "core.intervention_service.intervention_service.request_intervention",
        fake_request_intervention)

    from api.assignment_routes import router

    app = FastAPI()
    app.include_router(router)
    current = {"user": users["lead"]}
    app.dependency_overrides[get_current_user] = lambda: current["user"]
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)

    calls = {"send": 0}

    async def send(inputs, context):
        calls["send"] += 1
        return {
            "status": "applied", "summary": "route provider accepted",
            "provider_state": "sent", "provider_ref": "provider-1",
        }

    def prepare(inputs, context):
        return {
            "payload": {
                "to": inputs.get("to"),
                "subject": inputs.get("subject"),
                "body": inputs.get("body"),
            },
            "artifact_revision": inputs.get("draft_revision"),
            "requested_by": "owner-1",
        }

    registry.register("test.route.send", send, prepare=prepare)
    default_adapter_registry.register(
        "test.route.send", send, prepare=prepare)

    yield {
        "db": db,
        "factory": factory,
        "users": users,
        "current": current,
        "client": client,
        "runs": runs,
        "lifecycle": lifecycle,
        "executor": executor,
        "calls": calls,
    }
    db.close()


def _awaiting_assignment(env):
    plan = new_assignment(
        objective="Route approval",
        employee_id="owner-1",
        workspace_id="ws-1",
        tenant_id="tenant-1",
        teaching_snapshot=new_teaching_snapshot(revision="route-r1"),
        steps=[new_step(
            step_id="send", title="Send the prepared effect",
            operation_type="outbound", adapter="test.route.send",
            inputs={"to": ["test@example.invalid"], "subject": "S",
                    "body": "B", "draft_revision": "draft-r1"},
            effect="external", approval_required=True,
            approval_purpose="Send the route-controlled effect")],
    )
    record = env["executor"].create_assignment(
        "conv-route", "Route approval", assignment=plan)
    _run(env["executor"].execute(record["run_id"]))
    action = env["db"].query(HITLAction).filter(
        HITLAction.action_type == "assignment_approval").order_by(
            HITLAction.created_at.desc()).first()
    return record["run_id"], action.id


def test_authorized_team_lead_approves_once(route_env):
    run_id, action_id = _awaiting_assignment(route_env)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/approve/send", json={"note": "ok"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "approved"
    assert body["assignment"]["assignment"]["status"] == "completed"
    assert route_env["calls"]["send"] == 1
    route_env["db"].refresh(route_env["db"].query(HITLAction).filter(
        HITLAction.id == action_id).first())
    assert route_env["db"].query(HITLAction).filter(
        HITLAction.id == action_id).first().status == (
            HITLActionStatus.APPROVED.value)

    # A duplicate decision cannot run the effect twice.
    again = route_env["client"].post(
        f"/api/assignments/{run_id}/approve/send", json={})
    assert again.status_code in (404, 409)
    assert route_env["calls"]["send"] == 1


def test_same_workspace_member_cannot_approve(route_env):
    run_id, _ = _awaiting_assignment(route_env)
    route_env["current"]["user"] = route_env["users"]["member"]
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/approve/send", json={})
    assert response.status_code == 403
    assert route_env["calls"]["send"] == 0


def test_wrong_workspace_approver_is_refused(route_env):
    run_id, _ = _awaiting_assignment(route_env)
    route_env["current"]["user"] = route_env["users"]["other"]
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/approve/send", json={})
    assert response.status_code == 404
    assert route_env["calls"]["send"] == 0


def test_changed_payload_is_not_approved_under_old_request(route_env):
    run_id, _ = _awaiting_assignment(route_env)

    def compute(record, assignment):
        step = next(item for item in assignment["steps"]
                    if item["step_id"] == "send")
        step["inputs"]["body"] = "Changed after request"
        return assignment, {}

    route_env["lifecycle"].mutate_assignment(
        run_id, compute, rationale="changed payload")
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/approve/send", json={})
    assert response.status_code == 409
    assert route_env["calls"]["send"] == 0


def test_cancelled_assignment_cannot_be_approved(route_env):
    run_id, _ = _awaiting_assignment(route_env)
    route_env["executor"].cancel(
        run_id, reason="cancelled", cancelled_by="owner-1")
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/approve/send", json={})
    assert response.status_code == 409
    assert route_env["calls"]["send"] == 0


def _teaching_agent(route_env, name: str, font: str, audience: str) -> str:
    from core.models import AgentRegistry
    from core.student_learning_service import deliver_teacher_lesson

    db = route_env["db"]
    agent = AgentRegistry(
        id=f"agent-{uuid.uuid4().hex[:8]}", name=name,
        category="operations", description="planner test",
        module_path="core.generic_agent", class_name="GenericAgent",
        status="intern", confidence_score=0.5, configuration={},
        capabilities=[], workspace_id="ws-1", tenant_id="tenant-1",
    )
    db.add(agent)
    db.commit()
    deliver_teacher_lesson(
        db, agent.id, "Use the approved document standard",
        topic="document standard", applies_to=["document"],
        format_spec={"font_name": font, "font_size": 11},
        context={"audience": audience},
        workspace_id="ws-1",
    )
    deliver_teacher_lesson(
        db, agent.id, "Use the approved presentation standard",
        topic="presentation standard", applies_to=["presentation"],
        format_spec={"font_name": font, "font_size": 18},
        context={"audience": audience},
        workspace_id="ws-1",
    )
    return agent.id


def _multi_quote_catalog(route_env, tmp_path, monkeypatch):
    """A raw CSV materialized exactly as the ordinary upload path does.

    The fixture on disk is a plain CSV; the catalog entry points at the same
    product materialization (Parquet) the upload pipeline creates.  No quote
    reader, compiler or calculator is mocked.
    """
    import pandas as pd

    monkeypatch.setenv("ATOM_DATA_DIR", str(tmp_path))
    root = tmp_path / "sheet_datasets"
    root.mkdir(parents=True, exist_ok=True)
    raw = tmp_path / "multi_quote_parts.csv"
    raw.write_text(
        "Item,Category,Quantity,Unit Price,Currency\n"
        "A,A,2,100.00,USD\n"
        "B,B,3,50.00,USD\n",
        encoding="utf-8",
    )
    frame = pd.read_csv(raw)
    frame["__sheet_row"] = list(range(2, len(frame) + 2))
    parquet = root / "multi-quote-parts.parquet"
    frame.to_parquet(parquet, index=False)
    columns = [
        {"name": column,
         "samples": [value.item() if hasattr(value, "item") else value
                     for value in frame[column].head(2).tolist()]}
        for column in frame.columns
    ]
    coverage = {
        "known": True, "source_row_count": len(frame),
        "materialized_row_count": len(frame), "truncated": False,
    }
    entry = DatasetEntry(
        id="multi-quote-entry",
        workspace_id="ws-1", tenant_id="tenant-1", created_by="lead-1",
        source_kind="file", source="onedrive",
        external_id="multi-quote-drive-1",
        file_name="multi_quote_parts.csv", content_hash="c" * 40,
        entity_name="Parts", dataset_name="multi_quote_parts",
        parquet_path=str(parquet), row_count=len(frame),
        column_count=len(frame.columns),
        columns_json={"columns": columns, "coverage": coverage},
        ingested_at=datetime.now() + timedelta(minutes=5),
        status="active",
    )
    route_env["db"].add(entry)
    existing = route_env["db"].query(IntegrationToken).filter(
        IntegrationToken.user_id == "lead-1",
        IntegrationToken.provider == "onedrive",
    ).first()
    if existing is None:
        route_env["db"].add(IntegrationToken(
            id="token-multi-quote", tenant_id="tenant-1",
            user_id="lead-1", workspace_id="ws-1", provider="onedrive",
            access_token="controlled-acceptance-not-a-secret",
            status="active"))
    route_env["db"].commit()
    return entry


def _multi_quote_agreement(tmp_path, rate: str, name: str):
    import docx

    path = tmp_path / name
    document = docx.Document()
    document.add_paragraph("Customer: Acme Fabrication")
    document.add_paragraph("Governing agreement: AF-2026")
    document.add_paragraph(
        f"Contract term: category B lines carry a {rate}% contract discount.")
    document.add_paragraph(
        "This document supplies the governing commercial term; no customer "
        "delivery date is stated.")
    document.save(path)
    return path


def _scotch_catalog(route_env, tmp_path, monkeypatch):
    """A real scoped catalog entry backed by a real Parquet frame.

    No reader or catalog function is mocked. The only controlled substitution
    is the non-secret active integration token, which stands in for an owner
    grant during an isolated acceptance run.
    """
    import pandas as pd

    monkeypatch.setenv("ATOM_DATA_DIR", str(tmp_path))
    root = tmp_path / "sheet_datasets"
    root.mkdir(parents=True, exist_ok=True)
    parquet = root / "scotch-parts.parquet"
    frame = pd.DataFrame({
        "Item Number": ["SC-1", "SC-2", "SC-3"],
        "Description": ["Scotch A", "Scotch B", "Scotch C"],
        "Quantity": [2, 3, 1],
        "Unit Price": [10.0, 20.0, 5.0],
        "Total": [20.0, 60.0, 5.0],
        "Currency": ["USD", "USD", "USD"],
        "__sheet_row": [2, 3, 4],
    })
    frame.to_parquet(parquet, index=False)
    columns = [
        {"name": column,
         "samples": [value.item() if hasattr(value, "item") else value
                     for value in frame[column].head(2).tolist()]}
        for column in frame.columns
    ]
    coverage = {
        "known": True, "source_row_count": len(frame),
        "materialized_row_count": len(frame), "truncated": False,
    }
    entry = DatasetEntry(
        id="scotch-entry",
        workspace_id="ws-1", tenant_id="tenant-1", created_by="lead-1",
        source_kind="file", source="onedrive", external_id="scotch-drive-1",
        file_name="scotch-parts.xlsx", content_hash="a" * 40,
        entity_name="US$ SCOTCH PARTS",
        dataset_name="scotch_parts_price_list",
        parquet_path=str(parquet), row_count=len(frame),
        column_count=len(frame.columns),
        columns_json={"columns": columns, "coverage": coverage},
        ingested_at=datetime.now() + timedelta(minutes=5),
        status="active",
    )
    route_env["db"].add(entry)
    existing = route_env["db"].query(IntegrationToken).filter(
        IntegrationToken.user_id == "lead-1",
        IntegrationToken.provider == "onedrive",
    ).first()
    if existing is None:
        route_env["db"].add(IntegrationToken(
            id="token-scotch", tenant_id="tenant-1", user_id="lead-1",
            workspace_id="ws-1", provider="onedrive",
            access_token="controlled-acceptance-not-a-secret",
            status="active"))
    route_env["db"].commit()
    return entry


def _scoped_quote_catalog(route_env, tmp_path, monkeypatch):
    """A Parquet price source with one valid target and one invalid marker row."""
    import pandas as pd

    monkeypatch.setenv("ATOM_DATA_DIR", str(tmp_path))
    root = tmp_path / "sheet_datasets"
    root.mkdir(parents=True, exist_ok=True)
    parquet = root / "scoped-quote-parts.parquet"
    frame = pd.DataFrame({
        "Item Number": ["SC-1", "SC-2"],
        "Description": ["Valid target part", "Invalid marker row"],
        "Quantity": [2, 1],
        "Unit Price": [10.0, 999.0],
        "Currency": ["USD", "USD"],
        "__sheet_row": [2, 1],
    })
    frame.to_parquet(parquet, index=False)
    columns = [
        {"name": column,
         "samples": [value.item() if hasattr(value, "item") else value
                     for value in frame[column].head(2).tolist()]}
        for column in frame.columns
    ]
    coverage = {
        "known": True, "source_row_count": len(frame),
        "materialized_row_count": len(frame), "truncated": False,
    }
    entry = DatasetEntry(
        id="scoped-quote-entry",
        workspace_id="ws-1", tenant_id="tenant-1", created_by="lead-1",
        source_kind="file", source="onedrive",
        external_id="scoped-quote-drive-1",
        file_name="scoped-parts.xlsx", content_hash="d" * 40,
        entity_name="Scoped Parts", dataset_name="scoped_quote_parts",
        parquet_path=str(parquet), row_count=len(frame),
        column_count=len(frame.columns),
        columns_json={"columns": columns, "coverage": coverage},
        ingested_at=datetime.now() + timedelta(minutes=5),
        status="active",
    )
    route_env["db"].add(entry)
    existing = route_env["db"].query(IntegrationToken).filter(
        IntegrationToken.user_id == "lead-1",
        IntegrationToken.provider == "onedrive",
    ).first()
    if existing is None:
        route_env["db"].add(IntegrationToken(
            id="token-scoped-quote", tenant_id="tenant-1",
            user_id="lead-1", workspace_id="ws-1", provider="onedrive",
            access_token="controlled-acceptance-not-a-secret",
            status="active"))
    route_env["db"].commit()
    return entry


def _add_distractor(route_env, tmp_path):
    import pandas as pd

    root = tmp_path / "sheet_datasets"
    root.mkdir(parents=True, exist_ok=True)
    parquet = root / "unrelated.parquet"
    frame = pd.DataFrame({
        "Label": ["X"],
        "Price": [1.0],
        "__sheet_row": [2],
    })
    frame.to_parquet(parquet, index=False)
    route_env["db"].add(DatasetEntry(
        id="distractor-entry",
        workspace_id="ws-1", tenant_id="tenant-1", created_by="lead-1",
        source_kind="file", source="onedrive", external_id="other-drive-1",
        file_name="unrelated-notes.xlsx", content_hash="b" * 40,
        entity_name="Notes", dataset_name="unrelated_notes",
        parquet_path=str(parquet), row_count=1, column_count=3,
        columns_json={
            "columns": [{"name": column} for column in frame.columns],
            "coverage": {"known": True, "source_row_count": 1,
                         "materialized_row_count": 1, "truncated": False},
        },
        ingested_at=datetime.now() + timedelta(minutes=30),
        status="active",
    ))
    route_env["db"].commit()


def test_start_from_chat_objective_uses_registered_plan_and_teaching(
        route_env, tmp_path):
    import openpyxl

    source = tmp_path / "connected-records.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Records"
    sheet.append(["Item", "Quantity", "Unit Price"])
    sheet.append(["A-1", 2, 10])
    sheet.append(["B-2", 3, 20])
    workbook.save(source)

    agent_id = _teaching_agent(
        route_env, "Document employee", "Times New Roman", "customer")
    from core.student_learning_service import list_agent_lessons

    lessons = list_agent_lessons(route_env["db"], agent_id)
    assert lessons and lessons[0].get("format_spec"), lessons[0]
    from core.artifact_teaching import resolve_artifact_teaching

    resolved = resolve_artifact_teaching(
        route_env["db"], agent_id, "document",
        task_context={"audience": "customer"}, workspace_id="ws-1")
    assert resolved["status"] == "applicable", resolved
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Prepare a commercial response from the connected records",
        "agent_id": agent_id,
        "sources": [{
            "kind": "workbook", "path": str(source), "sheet": "Records",
            "columns": ["Item", "Quantity", "Unit Price"],
        }],
        "deliverables": [{
            "kind": "document",
            "description": "Commercial response",
            "path": str(tmp_path / "commercial.docx"),
            "content": (
                "## Summary\n\nTotal ${calculate.value}\n\n"
                "## Sources\n\n- Connected records"),
        }],
        "calculation": {"expression": "2*10 + 3*20", "output_unit": "USD"},
        "wait": {"correlation_id": "corr-A",
                 "party": "external source"},
        "outbound": {
            "to": ["test-recipient@example.invalid"],
            "subject": "Commercial response",
            "body": "Please see the prepared result.",
        },
        "task_context": {"audience": "customer"},
        "transport": "controlled",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["assignment"]["assignment"]["status"] == "waiting", body
    assert body["teaching_revision"].startswith("")
    assignment = body["assignment"]["assignment"]
    assert assignment["plan_revision"] == 1
    assert any(step["adapter"] == "workbook.read"
               for step in assignment["steps"])
    assert any(step["adapter"] == "formula.calculate"
               for step in assignment["steps"])
    assert any(step["adapter"] == "artifact.document"
               for step in assignment["steps"])

    responded = route_env["client"].post(
        "/api/assignments/" + body["run_id"] + "/responses/corr-A",
        json={"response": "REF-9", "source": "controlled reply",
              "evidence": "authorized message"},
    )
    assert responded.status_code == 200, responded.text
    assert responded.json()["assignment"]["status"] == "waiting"
    assignment = responded.json()["assignment"]

    # The teaching format reaches the saved document.
    doc_step = next(step for step in assignment["steps"]
                    if step["step_id"] == "deliverable-1")
    assert doc_step["status"] == "applied"
    doc_deliverable = next(
        item for item in assignment["deliverables"]
        if item.get("kind") == "document")
    doc_path = doc_deliverable.get("artifact_path")
    assert doc_path, doc_deliverable
    import docx

    document = docx.Document(str(doc_path))
    assert document.styles["Normal"].font.name == "Times New Roman"

    run_id = body["run_id"]
    action = route_env["db"].query(HITLAction).filter(
        HITLAction.action_type == "assignment_approval"
    ).order_by(HITLAction.created_at.desc()).first()
    assert action is not None
    assert action.params.get("run_id") == run_id
    approved = route_env["client"].post(
        f"/api/assignments/{run_id}/approve/send", json={"note": "ok"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["assignment"]["assignment"]["status"] == "completed"


def test_start_rejects_unregistered_proposed_adapter(route_env, tmp_path, monkeypatch):
    monkeypatch.setenv("ATOM_ASSIGNMENT_ALLOW_PROPOSED_STEPS", "1")
    source = tmp_path / "a.txt"
    source.write_text("source")
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Unsafe plan",
        "sources": [{"kind": "document", "path": str(source)}],
        "deliverables": [{
            "kind": "document", "path": str(tmp_path / "out.docx"),
            "content": "body",
        }],
        "proposed_steps": [{
            "step_id": "bad", "title": "Bad", "operation_type": "retrieve",
            "adapter": "invented.adapter", "depends_on": [],
            "inputs": {}, "instruction": "", "required": True,
            "effect": "read_only",
            "approval": {"required": False, "purpose": ""},
            "standing_authorization": None, "max_attempts": 3,
            "invalidate_on_revision_change": True, "status": "pending",
            "operation_id": None, "attempts": 0, "result": None,
            "evidence_refs": [], "gap_ids": [], "artifact_revision": None,
            "prior_results": [], "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
        }],
    })
    assert response.status_code == 422
    assert "unregistered adapter" in response.text


def test_guided_discovery_mode_needs_no_paths(route_env, tmp_path, monkeypatch):
    source = tmp_path / "discovered.txt"
    source.write_text("Subject: discovered\nStatus: active\n")
    monkeypatch.setattr(
        "core.sheet_dataset_service.find_entries_sync",
        lambda **kwargs: [{
            "dataset_name": "discovered-doc",
            "file_name": "discovered.txt",
            "entity_name": "Sheet1",
            "content_hash": "v1",
        }],
    )
    monkeypatch.setattr(
        "api.assignment_routes.resolve_assignment_source",
        lambda db, user, ref, allow_internal=False: {
            "kind": "document", "path": str(source),
            "resource_id": "discovered-doc", "dataset_name": "discovered-doc",
            "source_version": "v1",
            "coverage": {"known": True, "truncated": False},
        },
    )
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Prepare a narrative for the permitted source",
        "discover": True,
        "source_scope": {"query": "discovered"},
        "deliverables": [{"kind": "document",
                          "description": "Narrative"}],
    })
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "artifact_content_required"
    assert "generic" in detail["message"].lower()


def test_public_proposed_steps_are_gated(route_env, tmp_path):
    source = tmp_path / "gate.txt"
    source.write_text("source")
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Public proposed plan",
        "sources": [{"kind": "document", "path": str(source)}],
        "deliverables": [{
            "kind": "document", "path": str(tmp_path / "out.docx"),
            "content": "body",
        }],
        "proposed_steps": [],
    })
    assert response.status_code == 422
    assert "cannot submit executable steps" in response.text


def test_guided_connected_aggregate_is_grounded_and_survives_restart(
        route_env, tmp_path, monkeypatch):
    _scotch_catalog(route_env, tmp_path, monkeypatch)
    _add_distractor(route_env, tmp_path)
    agent_id = _teaching_agent(
        route_env, "Connected document employee", "Times New Roman",
        "procurement")
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Sum the total for the scotch parts price list",
        "agent_id": agent_id,
        "discover": True,
        "source_scope": {"query": "scotch parts price list"},
        "deliverables": [{
            "kind": "document",
            "description": "Scotch parts total",
        }],
        "outbound": {
            "to": ["acceptance@example.invalid"],
            "subject": "Scotch parts total",
        },
        "task_context": {"audience": "procurement"},
        "transport": "controlled",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assignment = body["assignment"]["assignment"]
    assert assignment["status"] == "waiting", body
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    source_step = next(
        step for step in internal["steps"]
        if step["step_id"] == "source-1")
    assert source_step["adapter"] == "dataset.aggregate", source_step
    binding = source_step["inputs"]["resource_binding"]
    assert binding["representation"] == "parquet_frame"
    assert binding["dataset_name"] == "scotch_parts_price_list"
    assert binding["sheet"] == "US$ SCOTCH PARTS"
    assert "path" not in binding
    assert "path" not in source_step["inputs"]
    doc = next(item for item in assignment["deliverables"]
               if item["kind"] == "document")
    assert doc["artifact_path"], doc

    import docx

    document = docx.Document(doc["artifact_path"])
    text = " | ".join(paragraph.text for paragraph in document.paragraphs)
    for table in document.tables:
        for row in table.rows:
            text += " | " + " | ".join(cell.text for cell in row.cells)
    assert "85.00" in text, text
    assert "scotch-parts.xlsx" in text
    assert "US$ SCOTCH PARTS" in text
    assert "SC-1" in text and "20.00" in text
    assert document.styles["Normal"].font.name == "Times New Roman"

    action = route_env["db"].query(HITLAction).filter(
        HITLAction.action_type == "assignment_approval"
    ).order_by(HITLAction.created_at.desc()).first()
    assert action is not None
    approved = route_env["client"].post(
        f"/api/assignments/{body['run_id']}/approve/send", json={})
    assert approved.status_code == 200, approved.text
    assert approved.json()["assignment"]["assignment"]["status"] == "completed"
    outbox = (tmp_path / "controlled-outbox.jsonl").read_text()
    assert "85.00" in outbox
    assert "scotch-parts.xlsx" in outbox

    # Rebuild the executor from durable state; no in-memory handoff.
    runs = GoalRunService(
        workspace_id="ws-1", tenant_id="tenant-1",
        session_factory=route_env["factory"])
    reopened = AssignmentExecutor(TaskLifecycle(
        runs, GoalService(
            workspace_id="ws-1", tenant_id="tenant-1",
            session_factory=route_env["factory"])))
    status = reopened.status(body["run_id"])
    assert status["assignment"]["status"] == "completed"
    reopened_doc = next(
        item for item in status["assignment"]["deliverables"]
        if item["kind"] == "document")
    assert reopened_doc["artifact_path"] == doc["artifact_path"]
    assert os.path.isfile(reopened_doc["artifact_path"])


def test_guided_connected_count_presentation(route_env, tmp_path, monkeypatch):
    _scotch_catalog(route_env, tmp_path, monkeypatch)
    _add_distractor(route_env, tmp_path)
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Count the records in the scotch parts price list",
        "discover": True,
        "source_scope": {"query": "scotch parts price list"},
        "deliverables": [{
            "kind": "presentation",
            "description": "Scotch record count",
        }],
    })
    assert response.status_code == 200, response.text
    assignment = response.json()["assignment"]["assignment"]
    assert assignment["status"] == "completed", assignment
    internal = route_env["lifecycle"].get_assignment(
        response.json()["run_id"])
    source_step = next(
        step for step in internal["steps"]
        if step["step_id"] == "source-1")
    assert source_step["adapter"] == "dataset.aggregate", source_step
    assert source_step["inputs"]["operation"] == "count"
    deck = next(item for item in assignment["deliverables"]
                if item["kind"] == "presentation")
    assert deck["artifact_path"], deck
    import pptx

    presentation = pptx.Presentation(deck["artifact_path"])
    text = " | ".join(
        shape.text for slide in presentation.slides
        for shape in slide.shapes if getattr(shape, "text", "")
    )
    # The count is measured in rows: the currency column only groups the
    # counted rows, so it must not turn "3 rows" into "3.00 USD".
    assert "count of rows: 3" in text, text
    assert "3.00 USD" not in text, text
    assert "scotch-parts.xlsx" in text


def test_supervisor_assignment_rechecks_requester_source_grant(
        route_env, tmp_path, monkeypatch):
    _scotch_catalog(route_env, tmp_path, monkeypatch)
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Sum the total for the scotch parts price list",
        "employee_id": "member-1",
        "discover": True,
        "source_scope": {"query": "scotch parts price list"},
        "deliverables": [{"kind": "document", "description": "Total"}],
    })
    assert response.status_code == 200, response.text
    assignment = response.json()["assignment"]["assignment"]
    assert assignment["employee_id"] == "member-1", assignment
    assert assignment["status"] == "completed", assignment
    internal = route_env["lifecycle"].get_assignment(
        response.json()["run_id"])
    source_step = next(
        step for step in internal["steps"]
        if step["step_id"] == "source-1")
    assert source_step["status"] == "applied", source_step
    assert source_step["inputs"]["resource_binding"]["access_scope"][
        "user_id"] == "lead-1"


@pytest.mark.parametrize("owned_launch", [False, True], ids=["legacy", "owned"])
def test_bounded_taught_method_job_with_wait_and_draft(
        route_env, tmp_path, monkeypatch, owned_launch):
    import docx
    from core.student_learning_service import (
        deliver_teacher_lesson, list_agent_lessons,
    )

    _scotch_catalog(route_env, tmp_path, monkeypatch)
    note = tmp_path / "email-note.docx"
    document = docx.Document()
    document.add_paragraph("Customer: Acme")
    document.add_paragraph("Approval reference: REF-9")
    document.add_paragraph("Message: please review the corrected line total.")
    document.save(note)

    agent_id = _teaching_agent(
        route_env, "Taught method employee", "Arial", "reviewer")
    deliver_teacher_lesson(
        route_env["db"], agent_id,
        "Use the taught line-total method",
        topic="calculation method", applies_to=["document"],
        format_spec={
            "calculation_expression": "line_total * correction_factor",
            "calculation_fields": ["line_total=Total"],
            "calculation_wait_variable": "correction_factor",
            "calculation_unit": "USD",
        },
        context={"audience": "reviewer"}, workspace_id="ws-1")
    deliver_teacher_lesson(
        route_env["db"], agent_id,
        "Use the reviewer email protocol",
        topic="email standard", applies_to=["email"],
        format_spec={
            "greeting": "Dear reviewer,",
            "signature": "Regards,\nOperations",
            "subject_prefix": "[Review]",
        },
        context={"audience": "reviewer"}, workspace_id="ws-1")
    lessons = list_agent_lessons(route_env["db"], agent_id)
    assert any(
        (lesson.get("format_spec") or {}).get("calculation_expression")
        for lesson in lessons), lessons

    response = route_env["client"].post("/api/assignments", json={
        "objective": "Prepare the bounded review package using the taught method",
        **({"idempotency_key": "bounded-review-draft"} if owned_launch else {}),
        "agent_id": agent_id,
        "sources": [
            {
                "kind": "workbook",
                "dataset_name": "scotch_parts_price_list",
                "sheet": "US$ SCOTCH PARTS",
                "columns": ["Total"],
            },
            {"kind": "document", "path": str(note)},
        ],
        "deliverables": [
            {"kind": "document", "description": "Bounded review"},
            {"kind": "email_draft", "description": "Reviewer note"},
        ],
        "wait": {
            "correlation_id": "bounded-correction",
            "party": "reviewer",
            "detail": "correction factor",
        },
        "task_context": {"audience": "reviewer"},
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assignment = body["assignment"]["assignment"]
    assert assignment["status"] == "waiting", assignment
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    calc_step = next(
        step for step in internal["steps"]
        if step["step_id"] == "calculate")
    assert calc_step["inputs"]["expression"] == (
        "line_total * correction_factor")
    assert calc_step["inputs"]["bindings"]["line_total"] == {
        "$ref": "source-1.rows.0.Total"}
    assert calc_step["inputs"]["bindings"]["correction_factor"] == {
        "$ref": "wait.value"}

    responded = route_env["client"].post(
        "/api/assignments/" + body["run_id"]
        + "/responses/bounded-correction",
        json={"response": "1.2", "source": "reviewer",
              "evidence": "corrected factor"},
    )
    assert responded.status_code == 200, responded.text
    completed = responded.json()["assignment"]
    assert completed["status"] == "completed", completed
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    calc_step = next(
        step for step in internal["steps"]
        if step["step_id"] == "calculate")
    assert str(calc_step["result"]["value"]) in ("24", "24.0", "24.00")
    doc = next(item for item in completed["deliverables"]
               if item["kind"] == "document")
    assert doc["artifact_path"], doc
    text = "\n".join(
        paragraph.text for paragraph in docx.Document(
            doc["artifact_path"]).paragraphs)
    for table in docx.Document(doc["artifact_path"]).tables:
        for row in table.rows:
            text += "\n" + " | ".join(cell.text for cell in row.cells)
    assert "24" in text, text
    assert "scotch-parts.xlsx" in text, text
    assert "email-note.docx" in text, text
    assert "REF-9" in text, text
    draft_step = next(
        step for step in internal["steps"]
        if step["adapter"] == "email.draft")
    draft = draft_step["result"]["draft"]
    assert "Dear reviewer," in draft["body"]
    assert "Regards" in draft["body"]
    assert "24" in draft["body"]
    assert draft["subject"].startswith("[Review]")

    run_id = body["run_id"]
    output, = (item for item in completed["deliverables"] if item["kind"] == "email_draft")
    url = f"/api/assignments/{run_id}/deliverables/{output['deliverable_id']}/download"
    saved = route_env["client"].get(url)
    assert saved.status_code == (200 if owned_launch else 404), saved.text
    if owned_launch:
        assert saved.headers["cache-control"] == "no-store"
        assert saved.headers["content-disposition"] == 'attachment; filename="email-draft.txt"'
        assert saved.text == f"Subject: {draft['subject']}\n\n{draft['body']}"
        from api.assignment_routes import _saved_email_draft_response
        from fastapi import HTTPException

        changed = copy.deepcopy(internal)
        saved_step = next(step for step in changed["steps"] if step["adapter"] == "email.draft")
        saved_step["result"]["draft"]["body"] = "Changed after the receipt"
        with pytest.raises(HTTPException) as unverified:
            _saved_email_draft_response(changed, output["deliverable_id"])
        assert unverified.value.status_code == 409
    with monkeypatch.context() as scoped:
        scoped.setitem(route_env["current"], "user", route_env["users"]["member"])
        assert route_env["client"].get(url).status_code == 404
    assert route_env["calls"]["send"] == 0

    # Rebuild the executor from durable state only.
    rebuilt = AssignmentExecutor(TaskLifecycle(
        GoalRunService(
            workspace_id="ws-1", tenant_id="tenant-1",
            session_factory=route_env["factory"]),
        GoalService(
            workspace_id="ws-1", tenant_id="tenant-1",
            session_factory=route_env["factory"])))
    reopened = rebuilt.status(body["run_id"])
    assert reopened["assignment"]["status"] == "completed"
    reopened_doc = next(
        item for item in reopened["assignment"]["deliverables"]
        if item["kind"] == "document")
    assert reopened_doc["artifact_path"] == doc["artifact_path"]
    assert os.path.isfile(reopened_doc["artifact_path"])

    evidence_dir = os.getenv("ATOM_ASSIGNMENT_BOUNDED_EVIDENCE_DIR")
    if evidence_dir:
        os.makedirs(evidence_dir, exist_ok=True)
        stored_doc = os.path.join(evidence_dir, "bounded-review.docx")
        shutil.copy2(doc["artifact_path"], stored_doc)
        payload = {
            "slice": "bounded-taught-method-job",
            "controlled": True,
            "live_connected": False,
            "objective": (
                "Prepare the bounded review package using the taught method"),
            "plan_revision": completed["plan_revision"],
            "teaching_revision": completed["teaching_revision"],
            "sources": internal.get("sources") or [],
            "calculation": {
                "expression": calc_step["inputs"]["expression"],
                "bindings": calc_step["inputs"]["bindings"],
                "value": calc_step["result"]["value"],
                "unit": calc_step["result"]["unit"],
            },
            "wait_response": "1.2",
            "artifact_path": doc["artifact_path"],
            "stored_artifact": stored_doc,
            "artifact_sha256": doc.get("sha256"),
            "artifact_text": text,
            "draft": draft,
            "draft_revision": draft.get("draft_revision"),
            "reopened_status": reopened["assignment"]["status"],
        }
        with open(os.path.join(
                evidence_dir, "bounded_taught_job.json"), "w") as handle:
            json.dump(payload, handle, indent=2, default=str)



def test_taught_method_missing_wait_is_a_clarification(
        route_env, tmp_path, monkeypatch):
    from core.student_learning_service import deliver_teacher_lesson

    _scotch_catalog(route_env, tmp_path, monkeypatch)
    agent_id = _teaching_agent(
        route_env, "Taught wait employee", "Arial", "reviewer")
    deliver_teacher_lesson(
        route_env["db"], agent_id,
        "Use the taught line-total method",
        topic="calculation method", applies_to=["document"],
        format_spec={
            "calculation_expression": "line_total * correction_factor",
            "calculation_fields": ["line_total=Total"],
            "calculation_wait_variable": "correction_factor",
            "calculation_unit": "USD",
        },
        context={"audience": "reviewer"}, workspace_id="ws-1")
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Prepare the bounded review package using the taught method",
        "agent_id": agent_id,
        "sources": [{
            "kind": "workbook",
            "dataset_name": "scotch_parts_price_list",
            "sheet": "US$ SCOTCH PARTS",
        }],
        "deliverables": [{"kind": "document", "description": "Bounded review"}],
        "task_context": {"audience": "reviewer"},
    })
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"] == (
        "calculation_method_unresolved")


def test_unsupported_taught_method_is_a_clarification(
        route_env, tmp_path, monkeypatch):
    from core.student_learning_service import deliver_teacher_lesson

    _scotch_catalog(route_env, tmp_path, monkeypatch)
    agent_id = _teaching_agent(
        route_env, "Taught invalid employee", "Arial", "reviewer")
    deliver_teacher_lesson(
        route_env["db"], agent_id,
        "Use the taught line-total method",
        topic="calculation method", applies_to=["document"],
        format_spec={
            "calculation_expression": "line_total *",
            "calculation_fields": ["line_total=Total"],
            "calculation_unit": "USD",
        },
        context={"audience": "reviewer"}, workspace_id="ws-1")
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Prepare the bounded review package using the taught method",
        "agent_id": agent_id,
        "sources": [{
            "kind": "workbook",
            "dataset_name": "scotch_parts_price_list",
            "sheet": "US$ SCOTCH PARTS",
        }],
        "deliverables": [{"kind": "document", "description": "Bounded review"}],
        "task_context": {"audience": "reviewer"},
    })
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"] in (
        "calculation_method_unresolved", "calculation_method_unsupported")


def test_guided_no_match_is_explicit_pending_work(
        route_env, tmp_path, monkeypatch):
    _scotch_catalog(route_env, tmp_path, monkeypatch)
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Summarize the quarterly tax filings",
        "discover": True,
        "source_scope": {"query": "quarterly tax filings"},
        "deliverables": [{"kind": "document", "description": "Tax summary"}],
    })
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "resource_discovery_empty"


def test_guided_wrong_workspace_scope_is_refused(route_env, tmp_path, monkeypatch):
    _scotch_catalog(route_env, tmp_path, monkeypatch)
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Sum the total for the scotch parts price list",
        "discover": True,
        "source_scope": {"query": "scotch parts price list",
                         "workspace_id": "ws-2"},
        "deliverables": [{"kind": "document", "description": "Total"}],
    })
    assert response.status_code == 403, response.text
    assert response.json()["detail"]["error"] == "resource_workspace_mismatch"


def test_real_catalog_resource_from_another_workspace_is_refused(
        route_env, tmp_path, monkeypatch):
    _scotch_catalog(route_env, tmp_path, monkeypatch)
    route_env["current"]["user"] = route_env["users"]["other"]
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Sum the total for the scotch parts price list",
        "sources": [{
            "dataset_name": "scotch_parts_price_list",
            "sheet": "US$ SCOTCH PARTS",
        }],
        "deliverables": [{"kind": "document", "description": "Total"}],
    })
    assert response.status_code == 403, response.text
    assert response.json()["detail"]["error"] == "resource_workspace_mismatch"


def test_client_cannot_choose_an_output_path(route_env, tmp_path, monkeypatch):
    _scotch_catalog(route_env, tmp_path, monkeypatch)
    foreign = tmp_path / "other-user" / "owned-by-other.docx"
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Sum the total for the scotch parts price list",
        "discover": True,
        "source_scope": {"query": "scotch parts price list"},
        "deliverables": [{
            "kind": "document",
            "description": "Total",
            "path": str(foreign),
        }],
    })
    assert response.status_code == 200, response.text
    doc = next(item for item in response.json()["assignment"]["assignment"][
        "deliverables"] if item["kind"] == "document")
    assert doc["artifact_path"] != str(foreign)
    assert not foreign.exists()
    assert str(route_env["users"]["lead"].id) in doc["artifact_path"]



def test_start_second_domain_presentation_completes(route_env, tmp_path):
    source = tmp_path / "qualification.txt"
    source.write_text("Subject: record-2\nStatus: active\n")
    agent_id = _teaching_agent(
        route_env, "Presentation employee", "Georgia", "reviewer")
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Prepare an eligibility presentation for the reviewer",
        "agent_id": agent_id,
        "sources": [{"kind": "document", "path": str(source)}],
        "deliverables": [{
            "kind": "presentation",
            "description": "Eligibility deck",
            "path": str(tmp_path / "eligibility.pptx"),
            "content": (
                "Slide 1: Overview\n- Record record-2\n\n"
                "Slide 2: Findings\n- Subject: record-2\n- Status: active\n\n"
                "Slide 3: Sources\n- qualification.txt"),
        }],
        "task_context": {"audience": "reviewer"},
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["assignment"]["assignment"]["status"] == "completed", body
    presentation_deliverable = next(
        item for item in body["assignment"]["assignment"]["deliverables"]
        if item.get("kind") == "presentation")
    presentation_path = presentation_deliverable.get("artifact_path")
    assert presentation_path, presentation_deliverable
    import pptx

    presentation = pptx.Presentation(str(presentation_path))
    assert presentation.slides[0].shapes.title.text == "Overview"




def _mapping_correction_plan(
    route_env,
    tmp_path,
    *,
    mappings=None,
    execute=False,
):
    """A real aggregate plan with one confirmed Price mapping.

    The source is an allowed controlled fixture, so the route still exercises
    the real source resolver (monkeypatched to the same typed binding) and the
    real dataset aggregate adapter.
    """
    import pandas as pd

    parquet = tmp_path / "correction-source.parquet"
    pd.DataFrame({
        "Item": ["R-1", "R-2"],
        "List Price": [60.0, 40.0],
        "Contract Price": [45.0, 35.0],
        "Renewal Price": [40.0, 30.0],
        "Tax": [5.0, 3.0],
        "Currency": ["USD", "USD"],
        "__sheet_row": [2, 3],
    }).to_parquet(parquet, index=False)
    binding = {
        "resource_id": "fixture:correction-source.parquet",
        "dataset_name": "correction_source",
        "source": "outlook",
        "external_id": "correction-source",
        "original_file_name": "correction-source.xlsx",
        "representation": "parquet_frame",
        "source_version": "v1",
        "sheet": "Sheet1",
        "columns": [
            "Item", "List Price", "Contract Price", "Renewal Price",
            "Tax", "Currency", "__sheet_row",
        ],
        "numeric_columns": [
            "List Price", "Contract Price", "Renewal Price", "Tax",
        ],
        "workspace_id": "ws-1",
        "tenant_id": "tenant-1",
        "access_scope": {
            "user_id": "lead-1", "workspace_id": "ws-1",
            "tenant_id": "tenant-1",
        },
        "internal_fixture": True,
        "path": str(parquet),
    }
    confirmed = [{
        "concept": "Price", "sheet": "Sheet1", "column": "List Price",
        "unit": "USD", "unit_authority": "source_evidence",
        "required_unit": "USD", "source_unit": "USD",
        "source_unit_column": "Currency", "source_version": "v1",
        "revision": 2,
    }, {
        "concept": "Tax", "sheet": "Sheet1", "column": "Tax",
        "unit": "USD", "unit_authority": "source_evidence",
        "required_unit": "USD", "source_unit": "USD",
        "source_unit_column": "Currency", "source_version": "v1",
        "revision": 1,
    }]
    if mappings is not None:
        confirmed = mappings
    from core.models import AgentRegistry

    agent = AgentRegistry(
        id="correction-agent", name="Correction Agent", category="operations",
        description="Mapping correction fixture",
        module_path="core.generic_agent", class_name="GenericAgent",
        status="intern", confidence_score=0.5, configuration={},
        capabilities=[], workspace_id="ws-1", tenant_id="tenant-1",
    )
    route_env["db"].add(agent)
    route_env["db"].commit()
    plan = new_assignment(
        objective="Correct the price mapping",
        employee_id="lead-1",
        workspace_id="ws-1",
        tenant_id="tenant-1",
        teaching_snapshot=new_teaching_snapshot(
            revision="corr-r1", field_mappings=confirmed),
        steps=[new_step(
            step_id="source-1", title="Aggregate the mapped price",
            operation_type="calculate", adapter="dataset.aggregate",
            inputs={
                "resource_binding": binding,
                "operation": "sum",
                "value_column": "List Price",
            },
            effect="local")],
        sources=[{"kind": "workbook", "binding": binding}],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[{"kind": "required_work_complete"}],
        provenance={"agent_id": "correction-agent"},
    )
    record = route_env["executor"].create_assignment(
        "conv-correction", "Correct the price mapping", assignment=plan,
        employee_id="lead-1", workspace_id="ws-1", tenant_id="tenant-1")
    if execute:
        _run(route_env["executor"].execute(record["run_id"]))
    return record["run_id"], binding


def _source_resolver(binding):
    def resolve(db, user, reference, allow_internal=False):
        return dict(binding)

    return resolve


def _route_source_authority(tmp_path):
    """A controlled source bound to the route's authenticated lead reader."""
    return SourceAuthority(
        tmp_path, user_id="lead-1", workspace_id="ws-1",
        tenant_id="tenant-1")


def _durable_assignment_route(route_env, run_id):
    record = route_env["lifecycle"].get_task(run_id) or {}
    return copy.deepcopy(record.get("assignment") or {})


def _correction_payload(**overrides):
    payload = {
        "concept": "Price",
        "expected_revision": 2,
        "column": "Contract Price",
        "unit": "USD",
        "evidence": "route acceptance correction",
        "sheet": "Sheet1",
        "source_version": "v1",
    }
    payload.update(overrides)
    return payload


def test_mapping_correction_route_applies_and_resumes(route_env, tmp_path,
                                                      monkeypatch):
    run_id, binding = _mapping_correction_plan(
        route_env, tmp_path, execute=True)
    before = _durable_assignment_route(route_env, run_id)
    assert before["steps"][0]["result"]["value"] == "100.00"
    monkeypatch.setattr(
        "api.assignment_routes.resolve_assignment_source",
        _source_resolver(binding))
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/mappings/correct",
        json=_correction_payload())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["assignment"]["status"] == "completed", body
    mapping = next(
        item for item in body["assignment"]["mappings"]
        if item["concept"] == "Price")
    assert mapping["column"] == "Contract Price"
    assert mapping["revision"] == 3
    assert mapping["source_version"] == "v1"
    assert mapping["unit_authority"] == "source_evidence"
    step = next(
        item for item in body["assignment"]["steps"]
        if item["step_id"] == "source-1")
    assert step["result_value"] == "80.00"
    assert step["prior_result_count"] == 1
    durable = _durable_assignment_route(route_env, run_id)
    assert durable["steps"][0]["prior_results"][0]["result"]["value"] == (
        "100.00")
    assert durable["mapping_history"][0]["column"] == "List Price"
    assert durable["mapping_history"][0]["revision"] == 2
    assert next(
        item for item in durable["teaching_snapshot"]["field_mappings"]
        if item["concept"] == "Tax") == next(
            item for item in before["teaching_snapshot"]["field_mappings"]
            if item["concept"] == "Tax")


def test_stale_mapping_correction_is_refused_before_source_resolution(
        route_env, tmp_path, monkeypatch):
    run_id, _binding = _mapping_correction_plan(route_env, tmp_path)
    before = _durable_assignment_route(route_env, run_id)
    called = {"resolve": 0}

    def unexpected_resolve(*args, **kwargs):
        called["resolve"] += 1
        raise AssertionError("stale correction must not resolve the source")

    monkeypatch.setattr(
        "api.assignment_routes.resolve_assignment_source",
        unexpected_resolve)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/mappings/correct",
        json=_correction_payload(expected_revision=1))
    assert response.status_code == 409, response.text
    assert "stale mapping revision" in response.json()["detail"]
    assert called["resolve"] == 0
    assert _durable_assignment_route(route_env, run_id) == before


def test_wrong_workspace_mapping_correction_is_refused(route_env, tmp_path,
                                                       monkeypatch):
    run_id, binding = _mapping_correction_plan(route_env, tmp_path)
    before = _durable_assignment_route(route_env, run_id)
    monkeypatch.setattr(
        "api.assignment_routes.resolve_assignment_source",
        _source_resolver(binding))
    route_env["current"]["user"] = route_env["users"]["other"]
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/mappings/correct",
        json=_correction_payload())
    assert response.status_code == 404, response.text
    assert _durable_assignment_route(route_env, run_id) == before


def test_ambiguous_mapping_correction_requires_source_identity(
        route_env, tmp_path, monkeypatch):
    first = {
        "concept": "Price", "sheet": "Sheet1", "column": "List Price",
        "unit": "USD", "unit_authority": "source_evidence",
        "required_unit": "USD", "source_unit": "USD",
        "source_unit_column": "Currency", "source_version": "v1",
        "revision": 2,
    }
    second = {
        **first, "sheet": "Sheet2", "column": "Renewal Price",
        "revision": 1,
    }
    run_id, binding = _mapping_correction_plan(
        route_env, tmp_path, mappings=[first, second])
    before = _durable_assignment_route(route_env, run_id)
    called = {"resolve": 0}

    def unexpected_resolve(*args, **kwargs):
        called["resolve"] += 1
        raise AssertionError("ambiguous correction must not resolve a source")

    monkeypatch.setattr(
        "api.assignment_routes.resolve_assignment_source",
        unexpected_resolve)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/mappings/correct",
        json=_correction_payload(sheet="", source_version=""))
    assert response.status_code == 409, response.text
    assert "more than one confirmed mapping" in response.json()["detail"]
    assert called["resolve"] == 0
    assert _durable_assignment_route(route_env, run_id) == before


def _mapping_gap_assignment(route_env, tmp_path):
    """Execute a real aggregate against a frame missing the taught measure."""
    import pandas as pd
    from core.models import AgentRegistry
    from core.student_learning_service import journal_standing_lesson_entry

    parquet = tmp_path / "gap-source.parquet"
    pd.DataFrame({
        "Item": ["B-1", "B-2"],
        "Amount": [15.0, 20.0],
        "Discount": [1.0, 2.0],
        "Currency": ["USD", "USD"],
        "__sheet_row": [2, 3],
    }).to_parquet(parquet, index=False)
    binding = {
        "resource_id": "fixture:gap-source.parquet",
        "dataset_name": "gap_source",
        "source": "outlook",
        "external_id": "gap-source",
        "original_file_name": "gap-source.xlsx",
        "representation": "parquet_frame",
        "source_version": "v1",
        "sheet": "Sheet1",
        "columns": [
            "Item", "Amount", "Discount", "Currency", "__sheet_row"],
        "numeric_columns": ["Amount", "Discount"],
        "workspace_id": "ws-1",
        "tenant_id": "tenant-1",
        "access_scope": {
            "user_id": "lead-1", "workspace_id": "ws-1",
            "tenant_id": "tenant-1",
        },
        "internal_fixture": True,
        "path": str(parquet),
    }
    agent_id = f"gap-agent-{uuid.uuid4().hex[:8]}"
    agent = AgentRegistry(
        id=agent_id, name="Gap Agent", category="operations",
        description="mapping gap authority control",
        module_path="core.generic_agent", class_name="GenericAgent",
        status="intern", confidence_score=0.5, configuration={},
        capabilities=[], workspace_id="ws-1", tenant_id="tenant-1")
    route_env["db"].add(agent)
    route_env["db"].commit()
    lesson = journal_standing_lesson_entry(
        route_env["db"], agent_id,
        "Price is a monetary amount and must be mapped explicitly.",
        source="teacher", topic="price gap mapping",
        applies_to=["document"],
        context={"field_mappings": [{
            "concept": "Price", "sheet": "Sheet1", "column": "Price",
            "unit": "USD", "source_version": "a" * 40, "revision": 1,
        }]}, workspace_id="ws-1")
    assert lesson and lesson.get("id"), lesson
    plan = new_assignment(
        objective="Map the missing price measure",
        employee_id="lead-1",
        workspace_id="ws-1",
        tenant_id="tenant-1",
        teaching_snapshot=new_teaching_snapshot(
            revision="gap-r1",
            field_mappings=[{
                "concept": "Price", "sheet": "Sheet1", "column": "Price",
                "unit": "USD", "source_version": "a" * 40,
                "revision": 1, "lesson_id": lesson["id"],
            }]),
        steps=[new_step(
            step_id="source-1", title="Aggregate the missing price",
            operation_type="calculate", adapter="dataset.aggregate",
            inputs={
                "resource_binding": binding,
                "operation": "sum",
                "value_column": "Price",
            },
            effect="local")],
        sources=[{"kind": "workbook", "binding": binding}],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[{"kind": "required_work_complete"}],
        provenance={"agent_id": agent_id},
    )
    record = route_env["executor"].create_assignment(
        "conv-gap", "Map the missing price measure", assignment=plan,
        employee_id="lead-1", workspace_id="ws-1", tenant_id="tenant-1")
    _run(route_env["executor"].execute(record["run_id"]))
    status = route_env["executor"].status(record["run_id"])
    gap = next(
        item for item in status["open_gaps"]
        if (item.get("inputs") or {}).get("mapping"))
    return record["run_id"], plan["assignment_id"], gap, binding, agent_id


def _agent_configuration(route_env, agent_id):
    from core.models import AgentRegistry

    route_env["db"].expire_all()
    agent = route_env["db"].query(AgentRegistry).filter(
        AgentRegistry.id == agent_id).first()
    assert agent is not None
    return copy.deepcopy(agent.configuration)


def _gap_resolution(gap, assignment_id, column, *, unit=None,
                    source_version="v1", teaching_revision="gap-r1",
                    request_id=None, target_assignment_id=None):
    payload = {
        "request_id": request_id or gap["question_id"],
        "assignment_id": target_assignment_id or assignment_id,
        "column": column,
        "source_version": source_version,
        "teaching_revision": teaching_revision,
    }
    if unit is not None:
        payload["unit"] = unit
    return json.dumps(payload)


def test_mapping_gap_authority_controls_and_idempotent_replay(
        route_env, tmp_path, monkeypatch):
    run_id, assignment_id, gap, binding, agent_id = _mapping_gap_assignment(
        route_env, tmp_path)
    monkeypatch.setattr(
        "api.assignment_routes.resolve_assignment_source",
        _source_resolver(binding))
    params_before = route_env["lifecycle"].get_task(run_id)
    params_before = copy.deepcopy(params_before)
    lesson_before = _agent_configuration(route_env, agent_id)
    mapping = gap["inputs"]["mapping"]
    assert mapping["source_version"] == "v1"
    assert mapping["teaching_revision"] == "gap-r1"
    assert "Amount" in [
        item["column"] for item in mapping["candidates"]]
    assert mapping["source_unit"] == "USD"

    rejected = route_env["client"].post(
        f"/api/assignments/{run_id}/gaps/{gap['question_id']}/resolve",
        json={"resolution": json.dumps({
            "rejected": True,
            "request_id": gap["question_id"],
            "assignment_id": assignment_id,
        })})
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected_candidates"
    assert copy.deepcopy(
        route_env["lifecycle"].get_task(run_id)) == params_before
    assert _agent_configuration(route_env, agent_id) == lesson_before

    def assert_refused(payload, *, expected_status=409, contains=""):
        response = route_env["client"].post(
            f"/api/assignments/{run_id}/gaps/{gap['question_id']}/resolve",
            json={"resolution": payload})
        assert response.status_code == expected_status, response.text
        if contains:
            assert contains in response.text.lower(), response.text
        assert copy.deepcopy(
            route_env["lifecycle"].get_task(run_id)) == params_before
        assert _agent_configuration(route_env, agent_id) == lesson_before
        durable = _durable_assignment_route(route_env, run_id)
        assert durable["objective"] == "Map the missing price measure"
        assert durable["status"] != "completed"
        assert not any(step.get("result") for step in durable["steps"])
        return response

    assert_refused(
        _gap_resolution(gap, assignment_id, "Amount",
                        request_id="wrong-request"),
        contains="outstanding mapping request")
    assert_refused(
        _gap_resolution(gap, assignment_id, "Amount",
                        target_assignment_id="wrong-assignment"),
        contains="different assignment")
    assert_refused(
        _gap_resolution(gap, assignment_id, "Forged"),
        contains="current schema candidates")
    assert_refused(
        _gap_resolution(gap, assignment_id, "Amount",
                        source_version="v0"),
        contains="stale source version")
    monkeypatch.setattr(
        "api.assignment_routes.resolve_assignment_source",
        _source_resolver({**binding, "source_version": "v2"}))
    assert_refused(
        _gap_resolution(gap, assignment_id, "Amount"),
        contains="stale source version")
    monkeypatch.setattr(
        "api.assignment_routes.resolve_assignment_source",
        _source_resolver(binding))
    assert_refused(
        _gap_resolution(gap, assignment_id, "Amount",
                        teaching_revision="gap-r0"),
        contains="stale teaching revision")
    assert_refused(
        _gap_resolution(gap, assignment_id, "Amount", unit="EUR"),
        contains="conflict")
    route_env["current"]["user"] = route_env["users"]["other"]
    assert_refused(
        _gap_resolution(gap, assignment_id, "Amount"),
        expected_status=404)
    route_env["current"]["user"] = route_env["users"]["lead"]

    accepted = _gap_resolution(
        gap, assignment_id, "Amount", unit="USD")
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/gaps/{gap['question_id']}/resolve",
        json={"resolution": accepted})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["assignment"]["status"] == "completed", body
    assert body["assignment"]["assignment_id"] == assignment_id
    durable_after = copy.deepcopy(
        route_env["lifecycle"].get_task(run_id))
    assignment = durable_after["assignment"]
    source_step = next(
        step for step in assignment["steps"]
        if step["step_id"] == "source-1")
    assert source_step["result"]["value"] == "35.00"
    assert source_step["result"]["unit"] == "USD"
    mappings = [
        item for item in assignment["teaching_snapshot"]["field_mappings"]
        if item["concept"] == "Price"
    ]
    assert len(mappings) == 1
    assert mappings[0]["column"] == "Amount"
    assert mappings[0]["revision"] == 2
    assert mappings[0]["unit_authority"] == "source_evidence"
    applied_operations = [
        op for op in durable_after["operations"]
        if op.get("status") == "applied"]
    assert len(applied_operations) == 1
    lesson_after = _agent_configuration(route_env, agent_id)
    lesson_mappings = [
        item for item in (
            (lesson_after.get("learning") or {}).get("log") or [{}]
        )[0].get("context", {}).get("field_mappings") or []
        if item.get("concept") == "Price"
    ]
    assert len(lesson_mappings) == 1
    assert lesson_mappings[0]["column"] == "Amount"
    assert lesson_mappings[0]["revision"] == 2

    # An identical replay is idempotent: no new operation, result or teaching
    # revision. A conflicting replay is refused with no mutation.
    replay = route_env["client"].post(
        f"/api/assignments/{run_id}/gaps/{gap['question_id']}/resolve",
        json={"resolution": accepted})
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_resolved"
    assert copy.deepcopy(
        route_env["lifecycle"].get_task(run_id)) == durable_after
    assert _agent_configuration(route_env, agent_id) == lesson_after

    conflict = route_env["client"].post(
        f"/api/assignments/{run_id}/gaps/{gap['question_id']}/resolve",
        json={"resolution": _gap_resolution(
            gap, assignment_id, "Discount", unit="USD")})
    assert conflict.status_code == 409, conflict.text
    assert copy.deepcopy(
        route_env["lifecycle"].get_task(run_id)) == durable_after
    assert _agent_configuration(route_env, agent_id) == lesson_after


def test_incomplete_inline_evidence_cannot_resume_route(route_env, monkeypatch):
    """A public response cannot complete a wait when inline rows do not
    cover the accepted identities exactly."""
    async def source(inputs, context):
        return {
            "status": "applied",
            "summary": "inline accepted rows 2 and 3",
            "rows": [{"__sheet_row": 2, "Currency": "USD"}],
            "selected_count": 2,
            "evidence": [{
                "sheet_rows": [2, 3],
                "selected_count": 2,
                "coverage": {"known": True, "source_row_count": 2,
                             "truncated": False},
            }],
        }

    async def wait_fact(inputs, context):
        raise WaitingForExternal({
            "event": "email",
            "state": "waiting_for_external",
            "party": "owner",
            "correlation_id": "inline-corr",
            "resume_on": "response",
            "detail": "currency",
            "fact": "currency",
        })

    route_env["executor"].adapters.register("test.inline.source", source)
    route_env["executor"].adapters.register("test.inline.wait", wait_fact)
    monkeypatch.setattr(
        "api.assignment_routes._executor",
        lambda run: route_env["executor"])
    plan = new_assignment(
        objective="Incomplete inline evidence",
        employee_id="owner-1",
        workspace_id="ws-1",
        tenant_id="tenant-1",
        teaching_snapshot=new_teaching_snapshot(revision="inline-r1"),
        steps=[
            new_step(
                step_id="source", title="Read inline rows",
                operation_type="retrieve", adapter="test.inline.source",
                inputs={"resource_binding": {
                    "columns": ["Currency", "__sheet_row"]}},
                effect="read_only"),
            new_step(
                step_id="wait", title="Wait for currency",
                operation_type="retrieve", adapter="test.inline.wait",
                depends_on=["source"], effect="read_only"),
        ],
    )
    record = route_env["executor"].create_assignment(
        "conv-inline", "Incomplete inline evidence", assignment=plan)
    run_id = record["run_id"]
    _run(route_env["executor"].execute(run_id))
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/responses/inline-corr",
        json={"response": "USD", "source": "owner"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "incomplete", body
    detail = route_env["executor"].status(run_id)
    assert detail["assignment"]["status"] == "waiting"
    wait_step = next(step for step in detail["assignment"]["steps"]
                     if step["step_id"] == "wait")
    assert wait_step["status"] == "waiting"
    assert wait_step["waiting"]["conflicts"][-1]["reason"] == (
        "source_fact_incomplete")


def test_assignment_consumes_contextual_conversation_method(
        route_env, tmp_path, monkeypatch):
    """Normal assignment start consumes a promoted method, not /apply."""
    from decimal import Decimal

    from core.conversation_learning import MethodInput, MethodSpec
    from core.models import AgentRegistry
    from core.student_learning_service import journal_standing_lesson_entry

    _scotch_catalog(route_env, tmp_path, monkeypatch)
    db = route_env["db"]
    agent = AgentRegistry(
        id="agent-context-method", name="Context Method Employee",
        category="operations", module_path="core.generic_agent",
        class_name="GenericAgent", status="supervised",
        confidence_score=0.6, configuration={}, capabilities=[],
        workspace_id="ws-1", tenant_id="tenant-1",
    )
    db.add(agent)
    db.commit()
    method = MethodSpec(
        intended_outcome="Price the order",
        operation="multiply_sum",
        inputs=[
            MethodInput(concept="quantity", column="Quantity", unit="units"),
            MethodInput(concept="unit_price", column="Unit Price", unit="USD"),
        ],
        output_unit="USD",
        transformation="quantity * unit_price",
        rounding={"places": 2, "stage": "final"},
    )
    lesson = journal_standing_lesson_entry(
        db, agent.id, "Use the licensed customer pricing method",
        source="teacher", topic="pricing",
        context={"audience": "customer"},
        details={"conversation_learning": {
            "candidate_id": "lc-assignment-test",
            "method": method.model_dump(mode="json"),
        }},
        workspace_id="ws-1",
    )
    assert lesson is not None

    base_payload = {
        "objective": "Use the pricing method for the customer order",
        "agent_id": agent.id,
        "sources": [{
            "kind": "workbook",
            "dataset_name": "scotch_parts_price_list",
            "sheet": "US$ SCOTCH PARTS",
            "columns": ["Quantity", "Unit Price"],
        }],
        "deliverables": [{
            "kind": "document",
            "description": "Priced order",
        }],
    }

    wrong = route_env["client"].post(
        "/api/assignments",
        json={**base_payload, "task_context": {"audience": "other"}})
    assert wrong.status_code == 409, wrong.text
    assert wrong.json()["detail"]["error"] == "teaching_context_mismatch"

    missing = route_env["client"].post(
        "/api/assignments",
        json={**base_payload, "task_context": {}})
    assert missing.status_code == 409, missing.text
    assert missing.json()["detail"]["error"] == "teaching_context_unresolved"
    assert "audience" in missing.json()["detail"]["missing"]

    matching = route_env["client"].post(
        "/api/assignments",
        json={**base_payload, "task_context": {"audience": "customer"}})
    assert matching.status_code == 200, matching.text
    assignment = matching.json()["assignment"]["assignment"]
    assert assignment["status"] == "completed", {
        "status": assignment.get("status"),
        "steps": [
            {"id": step.get("step_id"), "status": step.get("status"),
             "adapter": step.get("adapter"),
             "failure": step.get("failure"),
             "waiting": step.get("waiting"),
             "gap_ids": step.get("gap_ids"),
             "result": step.get("result")}
            for step in assignment.get("steps") or []
        ],
        "open_gaps": matching.json().get("open_gaps"),
    }
    formula = next(step for step in assignment["steps"]
                   if step["adapter"] == "formula.calculate")
    assert Decimal(str(formula["result_value"])) == Decimal("20")
    effective = assignment.get("effective_lesson_ids") or []
    assert any(item.get("id") == lesson["id"] and item.get("revision") == 1
               for item in effective), effective
    status = route_env["client"].get(
        f"/api/assignments/{matching.json()['run_id']}")
    assert status.status_code == 200, status.text
    persisted = status.json()["assignment"].get("effective_lesson_ids") or []
    assert any(item.get("id") == lesson["id"] and item.get("revision") == 1
               for item in persisted), persisted


def _uncertain_assignment(env):
    from core.assignment_executor import ExternalOutcomeUnknown

    calls = {"count": 0, "effects": 0}

    async def uncertain(inputs, context):
        calls["count"] += 1
        if calls["count"] == 1:
            calls["effects"] += 1
            raise ExternalOutcomeUnknown(
                "provider may have accepted the effect",
                evidence="outbox: row-1")
        return {
            "status": "applied", "summary": "provider accepted",
            "provider_state": "sent", "provider_ref": "provider-2",
        }

    def prepare(inputs, context):
        return {
            "payload": {"to": inputs.get("to"),
                        "subject": inputs.get("subject"),
                        "body": inputs.get("body")},
            "requested_by": "owner-1",
        }

    registry = default_adapter_registry
    registry.register("test.route.uncertain", uncertain, prepare=prepare)
    env["executor"].adapters.register(
        "test.route.uncertain", uncertain, prepare=prepare)
    plan = new_assignment(
        objective="Route uncertain effect",
        employee_id="owner-1", workspace_id="ws-1", tenant_id="tenant-1",
        teaching_snapshot=new_teaching_snapshot(revision="route-r1"),
        steps=[new_step(
            step_id="send", title="Uncertain send",
            operation_type="outbound", adapter="test.route.uncertain",
            inputs={"to": ["test@example.invalid"], "subject": "S",
                    "body": "B"},
            effect="external", approval_required=True,
            approval_purpose="Send the uncertain effect")],
    )
    record = env["executor"].create_assignment(
        "conv-route", "Route uncertain effect", assignment=plan)
    run_id = record["run_id"]
    _run(env["executor"].execute(run_id))
    env["executor"].approve_step(run_id, "send", approved_by="lead-1")
    _run(env["executor"].execute(run_id))
    return run_id, calls


def test_route_reconcile_applied_never_resends(route_env):
    run_id, calls = _uncertain_assignment(route_env)
    record = route_env["lifecycle"].get_assignment(run_id)
    step = next(item for item in record["steps"]
                if item["step_id"] == "send")
    assert step["status"] == "uncertain"

    response = route_env["client"].post(
        f"/api/assignments/{run_id}/reconcile/send",
        json={"verdict": "applied",
              "evidence": "the outbox row proves provider acceptance",
              "evidence_ref": "outbox: row-1"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["verdict"] == "applied"
    assert body["assignment"]["assignment"]["status"] == "completed"
    assert calls["count"] == 1
    assert calls["effects"] == 1


def test_route_reconcile_insufficient_keeps_uncertain_and_never_resends(
        route_env):
    run_id, calls = _uncertain_assignment(route_env)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/reconcile/send",
        json={"verdict": "insufficient",
              "evidence": "the provider audit returned no row"})
    assert response.status_code == 200, response.text
    assert response.json()["verdict"] == "insufficient"
    record = route_env["lifecycle"].get_assignment(run_id)
    step = next(item for item in record["steps"]
                if item["step_id"] == "send")
    assert step["status"] == "uncertain"
    assert calls["count"] == 1


def test_route_reconcile_not_applied_allows_one_new_operation(route_env):
    run_id, calls = _uncertain_assignment(route_env)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/reconcile/send",
        json={"verdict": "not_applied",
              "evidence": "the provider audit proves no row was created"})
    assert response.status_code == 200, response.text
    assert response.json()["verdict"] == "not_applied"
    # The retry is a NEW operation and still needs approval; the failed
    # evidence is preserved.
    assert calls["count"] == 1
    record = route_env["lifecycle"].get_assignment(run_id)
    send = next(item for item in record["steps"]
                if item["step_id"] == "send")
    assert send["status"] == "awaiting_approval"
    assert send["attempts"] == 1
    operations = [
        item for item in route_env["lifecycle"].get_task(run_id)["operations"]
        if item.get("step_id") == "send"]
    assert len(operations) == 2

    approved = route_env["client"].post(
        f"/api/assignments/{run_id}/approve/send", json={})
    assert approved.status_code == 200, approved.text
    assert calls["count"] == 2
    record = route_env["lifecycle"].get_assignment(run_id)
    assert record["status"] == "completed"
    send = next(item for item in record["steps"]
                if item["step_id"] == "send")
    assert send["status"] == "applied"


def test_route_reconcile_requires_evidence_and_authority(route_env):
    run_id, _ = _uncertain_assignment(route_env)
    missing = route_env["client"].post(
        f"/api/assignments/{run_id}/reconcile/send",
        json={"verdict": "applied", "evidence": ""})
    assert missing.status_code == 409, missing.text

    route_env["current"]["user"] = route_env["users"]["member"]
    denied = route_env["client"].post(
        f"/api/assignments/{run_id}/reconcile/send",
        json={"verdict": "applied", "evidence": "outbox row"})
    assert denied.status_code == 403, denied.text


def test_standing_authority_requires_a_real_bound():
    from core.assignment_plan import normalize_standing_authority
    from core.task_lifecycle import TaskLifecycleError

    with pytest.raises(TaskLifecycleError):
        normalize_standing_authority(
            {"actions": ["outbound"], "max_effects": 0,
             "recipients": ["a@example.invalid"]}, granted_by="owner-1")
    with pytest.raises(TaskLifecycleError):
        normalize_standing_authority(
            {"actions": ["outbound"], "max_effects": 1},
            granted_by="owner-1")
    with pytest.raises(TaskLifecycleError):
        normalize_standing_authority(
            {"actions": ["crm_write"], "max_effects": 1,
             "recipients": ["a@example.invalid"]}, granted_by="owner-1")
    grant = normalize_standing_authority(
        {"actions": ["outbound"], "max_effects": 2,
         "recipients": ["A@Example.invalid"]}, granted_by="owner-1")
    assert grant["recipients"] == ["a@example.invalid"]
    assert grant["used_effects"] == 0
    assert grant["status"] == "active"


def test_over_limit_outbound_body_is_rejected_before_run_creation(
        route_env, tmp_path, monkeypatch):
    """A 20,001-byte executable body is a 422, not a truncated 20,000 body."""
    monkeypatch.setenv("ATOM_ASSIGNMENT_ALLOW_LIVE_SEND", "1")
    source = tmp_path / "records.csv"
    source.write_text("Item,Price\nA-1,10\nA-2,20\n", encoding="utf-8")
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Oversized outbound payload must be refused",
        "sources": [{
            "kind": "workbook", "path": str(source),
            "sheet": "records", "columns": ["Item", "Price"],
        }],
        "outbound": {
            "to": ["owner@example.invalid"],
            "subject": "Oversized body",
            "body": "x" * 20_001,
            "canvas_id": "canvas-oversized",
        },
    })
    assert response.status_code == 422
    assert "20000 UTF-8 bytes" in response.text


def _waiting_route_assignment(env, *, adapter: str, waiting: dict) -> str:
    async def wait_step(inputs, context):
        raise WaitingForExternal(waiting)

    env["executor"].adapters.register(adapter, wait_step)
    default_adapter_registry.register(adapter, wait_step)
    plan = new_assignment(
        objective=f"Route cancel {uuid.uuid4().hex[:8]}",
        employee_id="owner-1",
        workspace_id="ws-1",
        tenant_id="tenant-1",
        teaching_snapshot=new_teaching_snapshot(revision="route-cancel-r1"),
        steps=[new_step(
            step_id="wait", title="Wait for an authorized reply",
            operation_type="retrieve", adapter=adapter, effect="read_only")],
    )
    record = env["executor"].create_assignment(
        "conv-cancel-route", plan["objective"], assignment=plan)
    _run(env["executor"].execute(record["run_id"]))
    return record["run_id"]


def _outbox_empty() -> bool:
    outbox = Path(os.environ["ATOM_ASSIGNMENT_OUTBOX"])
    return not outbox.exists() or not outbox.read_text().strip()


def test_budget_extension_raises_limits_without_restarting_the_job(route_env):
    env = route_env
    run_id = _waiting_route_assignment(
        env, adapter="test.route.cancel.correlated",
        waiting={
            "event": "email", "state": "waiting_for_external",
            "party": "supplier", "correlation_id": "corr-budget-route",
            "resume_on": "response", "detail": "reply on thread-budget",
        })
    before = env["lifecycle"].get_assignment(run_id)
    response = env["client"].post(
        f"/api/assignments/{run_id}/budget",
        json={"max_wall_seconds": 1800, "max_steps": 12,
              "reason": "held-out continuation recovery"})
    assert response.status_code == 200, response.text
    budget = response.json()["budget"]
    assert budget["max_wall_seconds"] >= 1800
    assert budget["max_steps"] >= 12
    assert budget["budget_extended_by"]
    assert budget["budget_extension_reason"] == (
        "held-out continuation recovery")
    after = env["lifecycle"].get_assignment(run_id)
    assert after["objective"] == before["objective"]
    assert [step["step_id"] for step in after["steps"]] == [
        step["step_id"] for step in before["steps"]]
    assert after["status"] == before["status"]

    # An increase-only route never lowers the owner's existing budget.
    lowered = env["client"].post(
        f"/api/assignments/{run_id}/budget",
        json={"max_wall_seconds": 1, "max_steps": 1})
    assert lowered.status_code == 200, lowered.text
    assert lowered.json()["budget"]["max_wall_seconds"] >= 1800
    assert lowered.json()["budget"]["max_steps"] >= 12


def test_cancel_clears_correlated_wait_and_refuses_late_reply(route_env):
    env = route_env
    run_id = _waiting_route_assignment(
        env, adapter="test.route.cancel.correlated",
        waiting={
            "event": "email", "state": "waiting_for_external",
            "party": "supplier", "correlation_id": "corr-cancel-route",
            "resume_on": "response", "detail": "reply on thread-route",
        })
    run = env["runs"].get_run(run_id)
    assert run["status"] == "waiting" and run["waiting_on"], run

    cancelled = env["client"].post(
        f"/api/assignments/{run_id}/cancel",
        json={"reason": "owner cancel"})
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["assignment"]["status"] == "cancelled"

    run = env["runs"].get_run(run_id)
    assert run["status"] == "cancelled", run
    assert run["waiting_on"] is None, run
    detail = env["executor"].status(run_id)
    assert detail["assignment"]["status"] == "cancelled"
    wait_step = next(step for step in detail["assignment"]["steps"]
                     if step["step_id"] == "wait")
    assert wait_step["status"] == "cancelled"
    # Historical wait record is preserved; only the live projection is cleared.
    assert (wait_step.get("waiting") or {}).get("correlation_id") == (
        "corr-cancel-route")

    # Fresh session, not the route dependency session.
    with env["factory"]() as fresh:
        row = fresh.query(GoalRun).filter(GoalRun.id == run_id).first()
        assert row is not None and row.status == "cancelled"
        assert row.waiting_on is None

    late = env["client"].post(
        f"/api/assignments/{run_id}/responses/corr-cancel-route",
        json={"response": "late reply after cancellation"})
    assert late.status_code == 409, late.text
    assert "cancelled" in late.json()["detail"].lower()
    run = env["runs"].get_run(run_id)
    assert run["status"] == "cancelled" and run["waiting_on"] is None
    assert _outbox_empty()

    again = env["client"].post(
        f"/api/assignments/{run_id}/cancel", json={"reason": "again"})
    assert again.status_code == 200
    assert again.json()["assignment"]["status"] == "cancelled"
    decisions = env["runs"].get_run(run_id)["decision_log"]
    assert sum(1 for item in decisions
               if item.get("kind") == "external_response_refused") == 1
    assert sum(1 for item in decisions
               if item.get("rationale") == "assignment cancelled: owner cancel"
               ) == 1
    assert all(item["id"] != run_id for item in
               env["runs"].list_runs(include_terminal=False))
    # The active-task consumer must not find cancelled work.
    assert env["lifecycle"].find_active_task("conv-cancel-route") is None

    read = env["client"].get(f"/api/assignments/{run_id}")
    assert read.status_code == 200, read.text
    assert read.json()["assignment"]["status"] == "cancelled"

    resumed = env["client"].post(f"/api/assignments/{run_id}/resume")
    assert resumed.status_code in (200, 409), resumed.text
    if resumed.status_code == 200:
        assert resumed.json()["assignment"]["status"] == "cancelled"
    assert _outbox_empty()


def test_cancel_clears_mapping_wait_and_refuses_gap_and_reply(route_env):
    env = route_env

    async def mapping_gap(inputs, context):
        raise NeedsContext({
            "concept": "column",
            "reason": "required column not found: Price",
            "question": "Which column should supply Price?",
            "checked_evidence": ["columns=['Item', 'Quantity', 'Unit Price']"],
            "next_retrieval": "confirm the column mapping",
            "kind": "missing_evidence",
            "inputs": {"mapping": {
                "concept": "Price", "sheet": "Records",
                "source_version": "v1",
                "candidates": [{"column": "Unit Price"}],
            }},
            "waiting": {
                "state": "waiting_for_person", "party": "owner",
                "resume_on": "answer", "correlation_id": "corr-map-cancel",
                "detail": "which column supplies Price",
            },
        })

    env["executor"].adapters.register("test.route.cancel.mapping", mapping_gap)
    default_adapter_registry.register(
        "test.route.cancel.mapping", mapping_gap)
    plan = new_assignment(
        objective="Route mapping cancel",
        employee_id="owner-1",
        workspace_id="ws-1",
        tenant_id="tenant-1",
        teaching_snapshot=new_teaching_snapshot(revision="route-cancel-r2"),
        steps=[new_step(
            step_id="read", title="Read the sheet",
            operation_type="retrieve",
            adapter="test.route.cancel.mapping", effect="read_only")],
    )
    record = env["executor"].create_assignment(
        "conv-cancel-route-map", plan["objective"], assignment=plan)
    run_id = record["run_id"]
    _run(env["executor"].execute(run_id))
    detail = env["executor"].status(run_id)
    assert detail["assignment"]["status"] == "waiting"
    gap = detail["open_gaps"][0]
    assert gap["kind"] == "missing_evidence"
    run = env["runs"].get_run(run_id)
    assert run["status"] == "waiting" and run["waiting_on"], run

    cancelled = env["client"].post(
        f"/api/assignments/{run_id}/cancel",
        json={"reason": "mapping run cancelled"})
    assert cancelled.status_code == 200, cancelled.text
    run = env["runs"].get_run(run_id)
    assert run["status"] == "cancelled" and run["waiting_on"] is None, run
    with env["factory"]() as fresh:
        row = fresh.query(GoalRun).filter(GoalRun.id == run_id).first()
        assert row.status == "cancelled" and row.waiting_on is None

    revived = env["client"].post(
        f"/api/assignments/{run_id}/gaps/{gap['question_id']}/resolve",
        json={"resolution": "Unit Price"})
    assert revived.status_code == 409, revived.text
    assert "cancelled" in revived.json()["detail"].lower()

    late = env["client"].post(
        f"/api/assignments/{run_id}/responses/corr-map-cancel",
        json={"response": "late mapping reply"})
    assert late.status_code == 409, late.text
    assert _outbox_empty()
    assert env["executor"].status(run_id)["assignment"]["status"] == (
        "cancelled")


def test_quote_journey_uses_sources_and_taught_line_discount(
        route_env, tmp_path, monkeypatch):
    """Multi-source quote with a taught exception yields the 362.50 fixture.

    Independent expected arithmetic:
      A 2 x 100.00            = 200.00
      B 3 x 50.00, 5% on B    = 142.50
      freight                 =  20.00
      explicit no tax         =   0.00
      total                   = 362.50
    """
    import docx
    from core.student_learning_service import deliver_teacher_lesson

    _scotch_catalog(route_env, tmp_path, monkeypatch)
    agreement = tmp_path / "brennan-customer-agreement.docx"
    document = docx.Document()
    document.add_paragraph("Customer: Acme Fabrication")
    document.add_paragraph("Agreement: AF-2026")
    document.add_paragraph(
        "Taught exception: category B lines carry a 5% contract discount.")
    document.save(agreement)

    agent_id = _teaching_agent(
        route_env, "Quote employee", "Arial", "quote-reviewer")
    deliver_teacher_lesson(
        route_env["db"], agent_id,
        "Apply the customer agreement discount exception",
        topic="quote discount", applies_to=["document"],
        format_spec={
            "font_name": "Arial",
            "line_discount_rules": [{
                "lesson_id": "quote-category-b",
                "revision": 1,
                "name": "category B contract discount",
                "when": {"category": "B"},
                "rate": "0.05",
            }],
        },
        context={"audience": "quote-reviewer"}, workspace_id="ws-1")

    response = route_env["client"].post("/api/assignments", json={
        "objective": "Prepare the Acme quote using the governing agreement",
        "agent_id": agent_id,
        "sources": [
            {
                "kind": "workbook",
                "dataset_name": "scotch_parts_price_list",
                "sheet": "US$ SCOTCH PARTS",
            },
            {"kind": "document", "path": str(agreement)},
        ],
        "calculation": {
            "line_items": [
                {"item_id": "A", "category": "A", "quantity": "2",
                 "unit": "each", "pack_size": "1",
                 "unit_price": "100.00", "price_basis": "contract",
                 "currency": "USD"},
                {"item_id": "B", "category": "B", "quantity": "3",
                 "unit": "each", "pack_size": "1",
                 "unit_price": "50.00", "price_basis": "contract",
                 "currency": "USD"},
            ],
            "currency": "USD",
            "freight": "20.00",
            "tax": {"basis": "none"},
            "rounding": "half_up",
            "scale": 2,
            "rounding_authority": "customer agreement AF-2026",
        },
        "deliverables": [{"kind": "document", "description": "Acme quote"}],
        "task_context": {"audience": "quote-reviewer"},
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assignment = body["assignment"]["assignment"]
    assert assignment["status"] == "completed", assignment
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    calc = next(step for step in internal["steps"]
                if step["step_id"] == "calculate")
    assert calc["result"]["value"] == "362.50"
    receipt = calc["result"]["calculation_receipt"]
    assert receipt["subtotal"] == "342.50"
    assert receipt["total"] == "362.50"
    assert receipt["tax"]["basis"] == "none"
    assert receipt["rounding_authority"] == "customer agreement AF-2026"
    assert receipt["discount_rules"][0]["lesson_id"] == "quote-category-b"
    assert [row["discount_rate"] for row in calc["result"]["rows"]] == [
        "0", "0.05"]

    deliverable = next(item for item in assignment["deliverables"]
                       if item["kind"] == "document")
    text = "\n".join(
        paragraph.text for paragraph in docx.Document(
            deliverable["artifact_path"]).paragraphs)
    for table in docx.Document(deliverable["artifact_path"]).tables:
        for row in table.rows:
            text += "\n" + " | ".join(cell.text for cell in row.cells)
    assert "362.50" in text, text
    assert "scotch-parts.xlsx" in text, text
    assert "brennan-customer-agreement.docx" in text, text

    evidence_dir = os.getenv("ATOM_BRENNAN_EVIDENCE_DIR")
    if evidence_dir:
        os.makedirs(evidence_dir, exist_ok=True)
        stored = os.path.join(evidence_dir, "acme-quote.docx")
        shutil.copy2(deliverable["artifact_path"], stored)
        payload = {
            "slice": "controlled-quote-journey",
            "controlled": True,
            "live_connected": False,
            "objective": "Prepare the Acme quote using the governing agreement",
            "run_id": body["run_id"],
            "assignment_id": assignment["assignment_id"],
            "plan_revision": assignment["plan_revision"],
            "teaching_revision": body.get("teaching_revision"),
            "teaching_fingerprint": assignment.get("teaching_fingerprint"),
            "sources": internal.get("sources") or [],
            "calculation_receipt": receipt,
            "calculation_rows": calc["result"]["rows"],
            "expected_total_independent": "362.50",
            "artifact_path": deliverable["artifact_path"],
            "stored_artifact": stored,
            "artifact_sha256": deliverable.get("sha256"),
            "artifact_text": text,
            "status_after_build": assignment["status"],
        }
        with open(os.path.join(
                evidence_dir, "quote_journey.json"), "w") as handle:
            json.dump(payload, handle, indent=2, default=str)


def test_service_proposal_route_uses_the_same_assignment_api(
        route_env, tmp_path, monkeypatch):
    """Portability: hours/rates/CAD through the public route, no quote lesson.

    Independent arithmetic: 4 x 120.00 + 2 x 75.00 = 630.00 CAD.
    """
    import docx

    scope = tmp_path / "service-scope.txt"
    scope.write_text(
        "Service scope: four consulting hours and two site trips.\n")
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Prepare a service proposal for the site visit",
        "sources": [{"kind": "document", "path": str(scope)}],
        "calculation": {
            "line_items": [
                {"item_id": "consulting-hours", "quantity": "4",
                 "unit": "hour", "pack_size": "1", "unit_price": "120.00",
                 "price_basis": "rate", "currency": "CAD"},
                {"item_id": "site-trips", "quantity": "2", "unit": "trip",
                 "pack_size": "1", "unit_price": "75.00",
                 "price_basis": "rate", "currency": "CAD"},
            ],
            "currency": "CAD", "freight": "0", "tax": {"basis": "none"},
            "rounding": "half_up", "scale": 2,
            "rounding_authority": "service rate card",
        },
        "deliverables": [{"kind": "document",
                          "description": "Service proposal"}],
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assignment = body["assignment"]["assignment"]
    assert assignment["status"] == "completed", assignment
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    calc = next(step for step in internal["steps"]
                if step["step_id"] == "calculate")
    assert calc["result"]["value"] == "630.00"
    assert calc["result"]["calculation_receipt"]["currency"] == "CAD"
    deliverable = next(item for item in assignment["deliverables"]
                       if item["kind"] == "document")
    text = "\n".join(
        paragraph.text for paragraph in docx.Document(
            deliverable["artifact_path"]).paragraphs)
    for table in docx.Document(deliverable["artifact_path"]).tables:
        for row in table.rows:
            text += "\n" + " | ".join(cell.text for cell in row.cells)
    assert "630.00" in text, text
    assert "consulting-hours" in text or "Service" in text


def _start_quote(route_env, tmp_path, monkeypatch, agent_id, *, customer="Acme",
                 actions=None, email_draft=False):
    import docx

    if route_env["db"].query(DatasetEntry).filter(
            DatasetEntry.id == "scotch-entry").first() is None:
        _scotch_catalog(route_env, tmp_path, monkeypatch)
    agreement = tmp_path / f"{customer.lower()}-agreement.docx"
    document = docx.Document()
    document.add_paragraph(f"Customer: {customer}")
    document.add_paragraph("Agreement: AF-2026")
    document.save(agreement)
    return route_env["client"].post("/api/assignments", json={
        "objective": f"Prepare the {customer} quote",
        "agent_id": agent_id,
        "sources": [
            {"kind": "workbook",
             "dataset_name": "scotch_parts_price_list",
             "sheet": "US$ SCOTCH PARTS"},
            {"kind": "document", "path": str(agreement)},
        ],
        "calculation": {
            "line_items": [
                {"item_id": "A", "category": "A", "quantity": "2",
                 "unit": "each", "pack_size": "1",
                 "unit_price": "100.00", "price_basis": "contract",
                 "currency": "USD"},
                {"item_id": "B", "category": "B", "quantity": "3",
                 "unit": "each", "pack_size": "1",
                 "unit_price": "50.00", "price_basis": "contract",
                 "currency": "USD"},
            ],
            "currency": "USD", "freight": "20.00",
            "tax": {"basis": "none"}, "rounding": "half_up", "scale": 2,
            "rounding_authority": "agreement AF-2026",
        },
        "actions": list(actions or []),
        "deliverables": (
            [{"kind": "document", "description": "Quote"}]
            + ([{"kind": "email_draft", "step_id": "email-draft",
                 "description": "Quote email",
                 "to": ["buyer@example.invalid"],
                 "subject": "Acme quote"}] if email_draft else [])),
        "task_context": {"audience": "quote-reviewer"},
    })


def _quote_lesson(route_env, agent_id, rate, name):
    from core.student_learning_service import deliver_teacher_lesson

    deliver_teacher_lesson(
        route_env["db"], agent_id, name,
        topic="quote discount", applies_to=["document"],
        format_spec={
            "font_name": "Arial",
            "line_discount_rules": [{
                "lesson_id": "quote-category-b",
                "revision": 1,
                "name": name,
                "when": {"category": "B"},
                "rate": rate,
            }],
        },
        context={"audience": "quote-reviewer"}, workspace_id="ws-1")


def test_teaching_correction_preserves_snapshot_and_reassessment_invalidates(
        route_env, tmp_path, monkeypatch):
    from core.student_learning_service import (
        list_agent_lessons, update_teaching_point,
    )

    agent_id = _teaching_agent(
        route_env, "Correctable quote employee", "Arial", "quote-reviewer")
    _quote_lesson(route_env, agent_id, "0.05", "5% category B")
    first = _start_quote(route_env, tmp_path, monkeypatch, agent_id)
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["assignment"]["assignment"]["status"] == "completed"
    run_id = first_body["run_id"]
    before = route_env["lifecycle"].get_assignment(run_id)
    before_calc = next(step for step in before["steps"]
                       if step["step_id"] == "calculate")
    assert before_calc["result"]["value"] == "362.50"
    before_revision = before["teaching_snapshot"]["revision"]

    point = next(
        item for item in list_agent_lessons(route_env["db"], agent_id)
        if item.get("topic") == "quote discount")
    corrected = update_teaching_point(
        route_env["db"], agent_id, point["id"],
        text="Use the corrected 10% category B exception",
        format_spec={"line_discount_rules": [{
            "lesson_id": "quote-category-b", "revision": 2,
            "name": "10% category B", "when": {"category": "B"},
            "rate": "0.10"}]})
    assert corrected["status"] == "ok", corrected

    # Active/completed work keeps its accepted snapshot.
    retained = route_env["lifecycle"].get_assignment(run_id)
    assert retained["teaching_snapshot"]["revision"] == before_revision
    assert retained["steps"][-1]["status"] in ("applied", "pending")
    assert next(step for step in retained["steps"]
                if step["step_id"] == "calculate"
                )["result"]["value"] == "362.50"

    # New work adopts the correction.
    second = _start_quote(
        route_env, tmp_path, monkeypatch, agent_id, customer="Acme Two")
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert second_body["assignment"]["assignment"]["status"] == "completed"
    second_calc = next(
        step for step in route_env["lifecycle"].get_assignment(
            second_body["run_id"])["steps"]
        if step["step_id"] == "calculate")
    assert second_calc["result"]["value"] == "355.00", second_calc["result"]

    # Explicit reassessment adopts the correction for the old job and
    # invalidates its derived calculation/deliverable, preserving prior work.
    reassessed = route_env["client"].post(
        f"/api/assignments/{run_id}/reassess",
        json={"reason": "pricing owner corrected the exception"})
    assert reassessed.status_code == 200, reassessed.text
    body = reassessed.json()
    assert body["status"] == "reassessed"
    assert "calculate" in body["affected_steps"]
    assert "source-1" in body["preserved_steps"]
    after = route_env["lifecycle"].get_assignment(run_id)
    assert after["plan_revision"] == retained["plan_revision"] + 1
    calc = next(step for step in after["steps"]
                if step["step_id"] == "calculate")
    assert calc["status"] == "applied"
    assert calc["result"]["value"] == "355.00"
    assert calc["prior_results"], calc
    assert calc["prior_results"][-1]["result"]["value"] == "362.50"
    assert after["teaching_snapshot"]["revision"] != before_revision
    assert after["teaching_history"], after
    assert after["teaching_history"][-1]["revision"] == before_revision
    deliverable = next(item for item in after["deliverables"]
                       if item["kind"] == "document")
    assert deliverable["artifact_path"].endswith(".docx")
    assert deliverable["status"] == "applied"

    evidence_dir = os.getenv("ATOM_BRENNAN_EVIDENCE_DIR")
    if evidence_dir:
        os.makedirs(evidence_dir, exist_ok=True)
        stored = os.path.join(evidence_dir, "acme-quote-corrected.docx")
        shutil.copy2(deliverable["artifact_path"], stored)
        payload = {
            "slice": "teaching-correction-reassessment",
            "controlled": True,
            "before_teaching_revision": before_revision,
            "after_teaching_revision": after["teaching_snapshot"]["revision"],
            "old_plan_revision": retained["plan_revision"],
            "new_plan_revision": after["plan_revision"],
            "teaching_history": after.get("teaching_history") or [],
            "affected_steps": body["affected_steps"],
            "preserved_steps": body["preserved_steps"],
            "before_total": calc["prior_results"][-1]["result"]["value"],
            "after_total": calc["result"]["value"],
            "new_work_total": second_calc["result"]["value"],
            "stored_artifact": stored,
            "artifact_revision": deliverable.get("artifact_revision"),
        }
        with open(os.path.join(
                evidence_dir, "teaching_correction.json"), "w") as handle:
            json.dump(payload, handle, indent=2, default=str)


def test_quote_controlled_commercial_update_duplicate_and_uncertain(
        route_env, tmp_path, monkeypatch):
    """Document -> registered commercial update -> email draft.

    The controlled action stands in for Agent 2's Zoho write; the executor
    operation id is the idempotency identity. A lost provider response is
    uncertain and must reconcile without a second call.
    """
    from core.action_registry import action_registry
    from core.assignment_executor import ExternalOutcomeUnknown

    action_name = f"test.quote.update.{uuid.uuid4().hex[:8]}"
    calls = []

    async def controlled_update(args, context):
        calls.append({"args": dict(args), "run_id": context.get("run_id"),
                      "operation": context.get("assignment_id")})
        if args.get("mode") == "uncertain":
            raise ExternalOutcomeUnknown(
                "provider accepted the update then lost the response",
                "controlled-readback:deal-1:v2")
        return {
            "status": "applied",
            "record_id": "deal-1",
            "version": "v2",
            "readback": {
                "record_id": "deal-1",
                "quote_total": args.get("quote_total"),
                "version": "v2",
            },
        }

    action_registry.register(
        action_name, controlled_update,
        description="Controlled commercial record update",
        effects=[{"effect": "record_created", "object": "deal"}])

    async def verify_update(ctx):
        from core.oracle import OracleResult

        return OracleResult(
            action_name,
            ctx.get("status") == "applied"
            and ctx.get("record_id") == "deal-1"
            and (ctx.get("readback") or {}).get("version") == "v2",
            "controlled readback version v2 for deal-1",
        )

    from core.oracle import register_postcondition

    register_postcondition(action_name)(verify_update)

    agent_id = _teaching_agent(
        route_env, "Commercial quote employee", "Arial", "quote-reviewer")
    _quote_lesson(route_env, agent_id, "0.05", "5% category B")

    def update_spec(**overrides):
        spec = {
            "step_id": "commercial-update",
            "action": action_name,
            "title": "Create the Zoho commercial record",
            "arguments": {"quote_total": "362.50", "deal": "deal-1"},
            "target": {"record_id": "deal-1"},
            "permitted_fields": ["quote_total", "validity"],
            "expected_version": "v1",
            "approval_purpose": "Create the quote in Zoho",
        }
        spec.update(overrides)
        return spec

    started = _start_quote(
        route_env, tmp_path, monkeypatch, agent_id,
        actions=[update_spec()], email_draft=True)
    assert started.status_code == 200, started.text
    body = started.json()
    run_id = body["run_id"]
    assignment = body["assignment"]["assignment"]
    assert assignment["status"] == "waiting", assignment
    action_step = next(step for step in assignment["steps"]
                       if step["step_id"] == "commercial-update")
    assert action_step["status"] == "awaiting_approval", action_step
    assert action_step["depends_on"] == ["source-1", "source-2",
                                         "calculate", "deliverable-1"]
    draft_step = next(step for step in assignment["steps"]
                      if step["step_id"] == "email-draft")
    assert "commercial-update" in draft_step["depends_on"]
    assert calls == []

    approved = route_env["client"].post(
        f"/api/assignments/{run_id}/approve/commercial-update",
        json={"note": "bounded commercial update"})
    assert approved.status_code == 200, approved.text
    completed = approved.json()["assignment"]
    assert completed["assignment"]["status"] == "completed", completed
    assert len(calls) == 1, calls
    internal_completed = route_env["lifecycle"].get_assignment(run_id)
    updated = next(step for step in internal_completed["steps"]
                   if step["step_id"] == "commercial-update")
    assert updated["result"]["data"]["readback"]["record_id"] == "deal-1"
    draft = next(step for step in internal_completed["steps"]
                 if step["step_id"] == "email-draft")
    assert draft["status"] == "applied"
    assert "362.50" in str(draft["result"].get("draft") or
                           draft["result"].get("body") or "")

    # Duplicate resume/approval replay must not repeat the effect.
    again = route_env["client"].post(
        f"/api/assignments/{run_id}/resume", json={})
    assert again.status_code == 200, again.text
    assert len(calls) == 1, calls

    # Uncertain provider outcome: one call, marked uncertain, reconciled
    # against the existing operation without a resend.
    uncertain = _start_quote(
        route_env, tmp_path, monkeypatch, agent_id, customer="Acme Uncertain",
        actions=[update_spec(arguments={"quote_total": "362.50",
                                        "deal": "deal-1",
                                        "mode": "uncertain"})])
    assert uncertain.status_code == 200, uncertain.text
    uncertain_run = uncertain.json()["run_id"]
    approved = route_env["client"].post(
        f"/api/assignments/{uncertain_run}/approve/commercial-update",
        json={"note": "bounded commercial update"})
    assert approved.status_code == 200, approved.text
    status = route_env["client"].get(
        f"/api/assignments/{uncertain_run}").json()
    assert status["assignment"]["status"] == "blocked", status
    uncertain_step = next(step for step in status["assignment"]["steps"]
                          if step["step_id"] == "commercial-update")
    assert uncertain_step["status"] == "uncertain"
    assert len(calls) == 2, calls

    reconciled = route_env["client"].post(
        f"/api/assignments/{uncertain_run}/reconcile/commercial-update",
        json={"verdict": "applied",
              "evidence": "provider readback shows deal-1 at v2",
              "evidence_ref": "controlled-readback:deal-1:v2"})
    assert reconciled.status_code == 200, reconciled.text
    assert len(calls) == 2, calls

    # Cancellation before approval: no late event revives the commercial
    # effect, and no provider call occurs.
    cancelled = _start_quote(
        route_env, tmp_path, monkeypatch, agent_id, customer="Acme Cancel",
        actions=[update_spec(step_id="commercial-update")])
    assert cancelled.status_code == 200, cancelled.text
    cancelled_run = cancelled.json()["run_id"]
    before_cancel_calls = len(calls)
    stopped = route_env["client"].post(
        f"/api/assignments/{cancelled_run}/cancel",
        json={"reason": "customer withdrew the RFQ"})
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["assignment"]["status"] == "cancelled"
    late = route_env["client"].post(
        f"/api/assignments/{cancelled_run}/approve/commercial-update",
        json={"note": "late approval"})
    assert late.status_code in (404, 409), late.text
    assert len(calls) == before_cancel_calls


def test_quote_resolves_missing_freight_and_tax_on_the_same_run(
        route_env, tmp_path, monkeypatch):
    _scotch_catalog(route_env, tmp_path, monkeypatch)
    agent_id = _teaching_agent(
        route_env, "Clarifying quote employee", "Arial", "quote-reviewer")
    _quote_lesson(route_env, agent_id, "0.05", "5% category B")
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Prepare a quote with unstated freight and tax",
        "agent_id": agent_id,
        "sources": [
            {"kind": "workbook",
             "dataset_name": "scotch_parts_price_list",
             "sheet": "US$ SCOTCH PARTS"},
        ],
        "calculation": {
            "line_items": [{
                "item_id": "A", "category": "A", "quantity": "1",
                "unit": "each", "pack_size": "1", "unit_price": "10.00",
                "price_basis": "contract", "currency": "USD"}],
            "currency": "USD",
            "rounding": "half_up", "scale": 2,
            "rounding_authority": "agreement",
        },
        "deliverables": [{"kind": "document", "description": "Quote"}],
        "task_context": {"audience": "quote-reviewer"},
    })
    assert response.status_code == 200, response.text
    client = route_env["client"]
    run_id = response.json()["run_id"]
    url = f"/api/assignments/{run_id}"
    initial = client.get(url).json()
    assignment = initial["assignment"]
    assert assignment["status"] == "waiting"
    freight, = initial["open_gaps"]
    assert "freight" in freight["question"].lower()
    quote_file, = assignment["deliverables"]
    download = f"{url}/deliverables/{quote_file['deliverable_id']}/download"
    assert client.get(download).status_code == 404
    freight_url = f"{url}/gaps/{freight['question_id']}/resolve"
    for bad_answer in ("about two dollars", "2.00 CAD"):
        assert client.post(freight_url, json={"resolution": bad_answer}).status_code == 409
        assert client.get(url).json()["open_gaps"] == [freight]

    answer = {"resolution": "2.00 USD"}
    assert client.post(freight_url, json=answer).status_code == 200
    waiting = client.get(url).json()
    assert waiting["assignment"]["status"] == "waiting"
    tax, = waiting["open_gaps"]
    assert "tax" in tax["question"].lower()
    assert tax["question_id"] != freight["question_id"]
    assert client.post(freight_url, json=answer).json()["status"] == "already_resolved"
    assert client.post(freight_url, json={"resolution": "3.00 USD"}).status_code == 409
    assert client.get(download).status_code == 404

    tax_url = f"{url}/gaps/{tax['question_id']}/resolve"
    assert client.post(tax_url, json={"resolution": "1.00 USD"}).status_code == 200
    final = client.get(url).json()
    assert final["assignment"]["assignment_id"] == assignment["assignment_id"]
    assert final["assignment"]["status"] == "completed"
    assert final["open_gaps"] == []
    steps = final["assignment"]["steps"]
    assert all(step["adapter"] != "email.send" for step in steps)
    calculation = next(step for step in steps if step["adapter"] == "quote.calculate")
    assert calculation["result_value"] == "13.00"
    assert client.get(download).status_code == 200



def test_source_revision_change_invalidates_dependent_artifact(
        route_env, tmp_path, monkeypatch):
    import pandas as pd

    agent_id = _teaching_agent(
        route_env, "Source change employee", "Arial", "quote-reviewer")
    _quote_lesson(route_env, agent_id, "0.05", "5% category B")
    started = _start_quote(route_env, tmp_path, monkeypatch, agent_id)
    assert started.status_code == 200, started.text
    body = started.json()
    run_id = body["run_id"]
    before = route_env["lifecycle"].get_assignment(run_id)
    before_doc = next(item for item in before["deliverables"]
                      if item["kind"] == "document")
    assert before_doc["status"] == "applied"
    before_revision = before_doc["artifact_revision"]

    # The authorized source is revised while the job is retained.
    parquet = tmp_path / "sheet_datasets" / "scotch-parts.parquet"
    frame = pd.read_parquet(parquet)
    frame.loc[0, "Description"] = "Changed Scotch A"
    frame.to_parquet(parquet, index=False)

    invalidated = route_env["client"].post(
        f"/api/assignments/{run_id}/invalidate/source-1",
        json={"reason": "authorized source revision changed"})
    assert invalidated.status_code == 200, invalidated.text
    result = invalidated.json()
    assert "source-1" in result["affected_steps"]
    status = result["assignment"]
    assert status["assignment"]["status"] == "completed", status
    after = route_env["lifecycle"].get_assignment(run_id)
    assert after["plan_revision"] == before["plan_revision"] + 1
    source_step = next(step for step in after["steps"]
                       if step["step_id"] == "source-1")
    assert source_step["status"] == "applied"
    before_rows = next(step for step in before["steps"]
                       if step["step_id"] == "source-1")["result"]["rows"]
    assert source_step["result"]["rows"] != before_rows
    after_doc = next(item for item in after["deliverables"]
                     if item["kind"] == "document")
    assert after_doc["status"] == "applied"
    assert after_doc["artifact_revision"] != before_revision
    calc = next(step for step in after["steps"]
                if step["step_id"] == "calculate")
    assert calc["result"]["value"] == "362.50"
    assert calc["prior_results"], calc
    deliverable_step = next(step for step in after["steps"]
                            if step["step_id"] == "deliverable-1")
    assert deliverable_step["prior_results"], deliverable_step
    text = "\n".join(
        paragraph.text for paragraph in __import__("docx").Document(
            after_doc["artifact_path"]).paragraphs)
    for table in __import__("docx").Document(
            after_doc["artifact_path"]).tables:
        for row in table.rows:
            text += "\n" + " | ".join(cell.text for cell in row.cells)
    assert "Changed Scotch A" in text, text


def test_quote_same_sku_different_pack_asks_before_arithmetic(
        route_env, tmp_path, monkeypatch):
    _scotch_catalog(route_env, tmp_path, monkeypatch)
    agent_id = _teaching_agent(
        route_env, "Ambiguity quote employee", "Arial", "quote-reviewer")
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Quote the ambiguous SKU",
        "agent_id": agent_id,
        "sources": [
            {"kind": "workbook",
             "dataset_name": "scotch_parts_price_list",
             "sheet": "US$ SCOTCH PARTS"},
        ],
        "calculation": {
            "line_items": [
                {"item_id": "SKU-1", "category": "A", "quantity": "1",
                 "unit": "each", "pack_size": "10", "unit_price": "10.00",
                 "price_basis": "contract", "currency": "USD"},
                {"item_id": "SKU-1", "category": "A", "quantity": "1",
                 "unit": "case", "pack_size": "25", "unit_price": "20.00",
                 "price_basis": "contract", "currency": "USD"},
            ],
            "currency": "USD", "freight": "0", "tax": {"basis": "none"},
            "rounding": "half_up", "scale": 2,
            "rounding_authority": "agreement",
        },
        "deliverables": [{"kind": "document", "description": "Quote"}],
        "task_context": {"audience": "quote-reviewer"},
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assignment = body["assignment"]["assignment"]
    assert assignment["status"] == "waiting", assignment
    gap = next(item for item in body["assignment"]["open_gaps"]
               if item.get("concept") == "packaging_identity")
    assert "SKU-1" in gap["question"]
    calc = next(step for step in assignment["steps"]
                if step["step_id"] == "calculate")
    assert calc["status"] == "waiting"
    assert calc["result_value"] is None
    deliverable = next(step for step in assignment["steps"]
                       if step["step_id"] == "deliverable-1")
    assert deliverable["status"] == "pending"


def test_unsupported_pricing_rule_refuses_public_plan_and_effect(
        route_env, tmp_path):
    """A cap/fixed rule cannot produce a completed quote or action call."""
    from core.action_registry import action_registry
    import uuid

    calls = []

    async def commercial_update(args, context):
        calls.append(dict(args))
        return {"status": "applied", "remote_id": "should-not-run"}

    action_name = f"test.pricing.unsupported.{uuid.uuid4().hex[:8]}"
    action_registry.register(
        action_name, commercial_update,
        effects=[{"effect": "create", "object": "estimate"}])
    agent_id = _teaching_agent(
        route_env, "Pricing rejection employee", "Arial", "quote-reviewer")
    agreement = tmp_path / "agreement.txt"
    agreement.write_text("Customer: Acme\n", encoding="utf-8")

    response = route_env["client"].post("/api/assignments", json={
        "objective": "Prepare a quote with an unsupported capped discount",
        "agent_id": agent_id,
        "sources": [{
            "kind": "document", "representation": "file",
            "internal_fixture": True, "path": str(agreement),
            "resource_id": "agreement-1",
        }],
        "calculation": {
            "line_items": [{
                "item_id": "B", "category": "B", "quantity": "2",
                "unit": "each", "pack_size": "1",
                "unit_price": "100.00", "price_basis": "contract",
                "currency": "USD",
            }],
            "currency": "USD", "freight": "0",
            "tax": {"basis": "none"},
            "discount_rules": [{
                "name": "capped", "when": {"category": "B"},
                "rate": "0.10", "cap": "5.00",
            }],
        },
        "actions": [{
            "action": action_name,
            "arguments": {"quote_total": "190.00"},
            "approval_purpose": "Create the quote",
        }],
        "deliverables": [{"kind": "document", "description": "Quote"}],
        "task_context": {"audience": "quote-reviewer"},
    })

    assert response.status_code in (400, 422), response.text
    assert "unsupported" in response.text.lower()
    assert calls == []


def test_onedrive_xlsx_public_route_uses_production_parser(
        route_env, tmp_path, monkeypatch):
    import io
    import openpyxl
    from core import connected_actions

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["sku", "category", "quantity", "unit", "pack",
                  "unit_price", "currency", "discount_percent"])
    sheet.append(["A", "A", 2, "each", 1, "10.00", "USD", 0])
    sheet.append(["B", "B", 3, "each", 1, "20.00", "USD", 0])
    buffer = io.BytesIO()
    workbook.save(buffer)
    content = buffer.getvalue()

    class FakeOneDrive:
        async def get_access_token_resolution(self, user_id):
            return "token", {"state": "ok"}

        async def get_file_metadata(self, token, file_id):
            return {"status": "success",
                    "data": {"id": file_id, "name": "price-list.xlsx",
                             "version": "v1"}}

        async def download_file_bytes(self, token, file_id):
            return content

    async def fake_service(ids):
        return FakeOneDrive()

    monkeypatch.setattr(connected_actions, "_onedrive_service", fake_service)
    monkeypatch.setenv("ATOM_ASSIGNMENT_ALLOW_PROPOSED_STEPS", "1")
    source = tmp_path / "agreement.txt"
    source.write_text("Customer: Acme\n", encoding="utf-8")

    read = new_step(
        step_id="read", title="Read the OneDrive price workbook",
        operation_type="retrieve", adapter="action.registry",
        effect="read_only",
        inputs={"action": "connected.onedrive.read_file",
                "arguments": {"file_id": "xlsx-1",
                              "evidence_kind": "price_rows"}})
    map_rows = new_step(
        step_id="map", title="Map workbook rows",
        operation_type="calculate", adapter="quote.lines_from_rows",
        depends_on=["read"], effect="local",
        inputs={
            "rows": {"$ref": "read.data.rows"},
            "columns": {
                "item_id": "sku", "quantity": "quantity", "unit": "unit",
                "pack_size": "pack", "unit_price": "unit_price",
                "currency": "currency", "description": "sku",
                "category": "category", "discount": "discount_percent",
            },
            "defaults": {"price_basis": "contract"},
            "discount_mode": "percent",
            "discount_authority": "price-list:v1",
            "source_identity": {
                "resource_id": {"$ref": "read.data.read_receipt.resource_id"},
                "version": {"$ref": "read.data.read_receipt.version"},
                "sha256": {"$ref": "read.data.read_receipt.fields.sha256"},
            },
        })
    calculate = new_step(
        step_id="calculate", title="Calculate the workbook quote",
        operation_type="calculate", adapter="quote.calculate",
        depends_on=["map"], effect="local",
        inputs={"line_items": {"$ref": "map.line_items"},
                "currency": "USD", "freight": "0",
                "tax": {"basis": "none"}, "discount_rules": []})
    email = new_step(
        step_id="email-draft", title="Prepare the quote email",
        operation_type="present", adapter="email.draft",
        depends_on=["calculate"], effect="local",
        inputs={"to": ["buyer@example.invalid"], "subject": "Quote",
                "body": "Total ${calculate.value} USD"})

    response = route_env["client"].post("/api/assignments", json={
        "objective": "Quote from a OneDrive workbook",
        "agent_id": _teaching_agent(
            route_env, "OneDrive employee", "Arial", "quote-reviewer"),
        "sources": [{
            "kind": "document", "representation": "file",
            "internal_fixture": True, "path": str(source),
            "resource_id": "agreement-1",
        }],
        "proposed_steps": [read, map_rows, calculate, email],
        "authorized_actions": ["retrieve", "calculate", "edit"],
        "deliverables": [{
            "kind": "email_draft", "step_id": "email-draft",
            "description": "Quote email", "to": ["buyer@example.invalid"],
            "subject": "Quote", "body": "Total ${calculate.value} USD",
        }],
        "task_context": {"audience": "quote-reviewer"},
    })
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    assignment = route_env["lifecycle"].get_assignment(run_id)
    read_step = next(step for step in assignment["steps"]
                     if step["step_id"] == "read")
    returned = read_step["result"]["data"]
    assert returned["read_receipt"]["version"] == "v1"
    assert returned["read_receipt"]["coverage"] == "complete"
    assert returned["read_receipt"]["fields"]["sha256"]
    assert len(returned["rows"]) == 2
    calc = next(step for step in assignment["steps"]
                if step["step_id"] == "calculate")
    assert calc["result"]["value"] == "80.00"
    assert all(row["source_ref"]["version"] == "v1"
               for row in calc["result"]["rows"])


def _qualified_discount_quote(route_env, tmp_path, *, label, rules, idempotency_key=None):
    scope = tmp_path / f"{label}.txt"
    scope.write_text("Customer: Acme\\nQualification: pending\\n")
    return route_env["client"].post("/api/assignments", json={
        "objective": f"Qualify the {label} line",
        **({"idempotency_key": idempotency_key} if idempotency_key else {}),
        "sources": [{"kind": "document", "path": str(scope)}],
        "calculation": {
            "line_items": [{
                "item_id": "B", "category": "B", "quantity": "1",
                "unit": "each", "pack_size": "1", "unit_price": "100.00",
                "price_basis": "contract", "currency": "USD"}],
            "currency": "USD", "freight": "0", "tax": {"basis": "none"},
            "discount_rules": rules,
            "rounding": "half_up", "scale": 2,
            "rounding_authority": "agreement AF-2026",
        },
        "deliverables": [{"kind": "document",
                          "description": "Qualified quote"}],
        "task_context": {"audience": "quote-reviewer"},
    })


def test_quote_missing_qualification_waits_and_resolves_through_route(
        route_env, tmp_path):
    """Missing qualification is a public-route gap, not an assumed answer.

    Independent arithmetic: 1 x 100.00 less the licensed 10% = 90.00.
    """
    rules = [
        {"lesson_id": "general-b", "revision": 1, "name": "general B",
         "when": {"category": "B"}, "rate": "0.05"},
        {"lesson_id": "licensed-b", "revision": 1, "name": "licensed B",
         "when": {"category": "B", "qualification": "licensed"},
         "rate": "0.10"},
    ]
    response = _qualified_discount_quote(
        route_env, tmp_path, label="licensed", rules=rules)
    assert response.status_code == 200, response.text
    body = response.json()
    run_id = body["run_id"]
    assignment = body["assignment"]["assignment"]
    assert assignment["status"] == "waiting", assignment
    gap = next(item for item in body["assignment"]["open_gaps"]
               if item.get("concept") == "discount_scope")
    assert "qualification" in gap["question"].lower(), gap
    calc = next(step for step in assignment["steps"]
                if step["step_id"] == "calculate")
    assert calc["status"] == "waiting"
    assert calc["result_value"] is None

    resolved = route_env["client"].post(
        f"/api/assignments/{run_id}/gaps/{gap['question_id']}/resolve",
        json={"resolution": "licensed",
              "resolved_by": "pricing owner",
              "evidence": "accepted customer qualification: licensed"})
    assert resolved.status_code == 200, resolved.text
    completed = resolved.json()["assignment"]
    assert completed["status"] == "completed", completed
    internal = route_env["lifecycle"].get_assignment(run_id)
    calc = next(step for step in internal["steps"]
                if step["step_id"] == "calculate")
    assert calc["result"]["value"] == "90.00"
    assert calc["result"]["rows"][0]["discount_rate"] == "0.10"
    assert calc["result"]["rows"][0]["discount_rule"]["lesson_id"] == (
        "licensed-b")
    assert calc["result"]["calculation_receipt"]["rounding_authority"] == (
        "agreement AF-2026")

    replay = route_env["client"].post(
        f"/api/assignments/{run_id}/gaps/{gap['question_id']}/resolve",
        json={"resolution": "licensed"})
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_resolved"
    conflict = route_env["client"].post(
        f"/api/assignments/{run_id}/gaps/{gap['question_id']}/resolve",
        json={"resolution": "unlicensed"})
    assert conflict.status_code == 409, conflict.text
    assert "different answer" in conflict.text.lower()
    durable = route_env["lifecycle"].get_assignment(run_id)
    assert next(step for step in durable["steps"]
                if step["step_id"] == "calculate"
                )["result"]["value"] == "90.00"


def test_quote_ambiguous_discount_refuses_unrecognized_resolution(
        route_env, tmp_path):
    """Equally specific rules conflict; an unknown answer buys no arithmetic."""
    rules = [
        {"lesson_id": "five", "revision": 1, "name": "five percent",
         "when": {"category": "B"}, "rate": "0.05"},
        {"lesson_id": "ten", "revision": 1, "name": "ten percent",
         "when": {"category": "B"}, "rate": "0.10"},
    ]
    response = _qualified_discount_quote(
        route_env, tmp_path, label="conflict", rules=rules)
    assert response.status_code == 200, response.text
    body = response.json()
    run_id = body["run_id"]
    gap = next(item for item in body["assignment"]["open_gaps"]
               if item.get("concept") == "discount_rule_conflict")
    calc = next(step for step in body["assignment"]["assignment"]["steps"]
                if step["step_id"] == "calculate")
    assert calc["result_value"] is None

    refused = route_env["client"].post(
        f"/api/assignments/{run_id}/gaps/{gap['question_id']}/resolve",
        json={"resolution": "the cheaper one"})
    assert refused.status_code == 200, refused.text
    after = route_env["lifecycle"].get_assignment(run_id)
    calc = next(step for step in after["steps"]
                if step["step_id"] == "calculate")
    assert calc["status"] == "waiting"
    assert calc["result"] is None
    # A refused candidate answer returns the rejection record, not a run
    # projection; read the durable gap state from the assignment route.
    durable_state = route_env["client"].get(
        f"/api/assignments/{run_id}")
    assert durable_state.status_code == 200, durable_state.text
    open_gaps = durable_state.json()["open_gaps"]
    replacement = next(item for item in open_gaps
                       if item.get("concept") == "discount_rule_conflict")
    assert replacement["question_id"] != gap["question_id"]

    accepted = route_env["client"].post(
        f"/api/assignments/{run_id}/gaps/{replacement['question_id']}/resolve",
        json={"resolution": "ten percent"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["assignment"]["status"] == "completed"
    calc = next(step for step in route_env["lifecycle"].get_assignment(
        run_id)["steps"] if step["step_id"] == "calculate")
    assert calc["result"]["value"] == "90.00"


def test_expense_reconciliation_uses_the_same_assignment_route(
        route_env, tmp_path):
    """Non-sales portability: miles/nights, no quote lesson or discount.

    Independent arithmetic: 120 x 0.67 + 1 x 180.00 = 260.40 USD.
    """
    import docx

    policy = tmp_path / "travel-policy.txt"
    policy.write_text(
        "Travel policy 2026: mileage 0.67 USD per mile; lodging 180.00 "
        "USD per night.\n")
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Reconcile the submitted travel expenses",
        "sources": [{"kind": "document", "path": str(policy)}],
        "calculation": {
            "line_items": [
                {"item_id": "mileage", "quantity": "120", "unit": "mile",
                 "pack_size": "1", "unit_price": "0.67",
                 "price_basis": "rate", "currency": "USD"},
                {"item_id": "lodging", "quantity": "1", "unit": "night",
                 "pack_size": "1", "unit_price": "180.00",
                 "price_basis": "rate", "currency": "USD"},
            ],
            "currency": "USD", "freight": "0", "tax": {"basis": "none"},
            "rounding": "half_up", "scale": 2,
            "rounding_authority": "travel policy 2026",
            "discount_rules": [],
        },
        "deliverables": [{"kind": "document",
                          "description": "Expense reconciliation"}],
        "task_context": {"audience": "finance reviewer"},
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assignment = body["assignment"]["assignment"]
    assert assignment["status"] == "completed", assignment
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    calc = next(step for step in internal["steps"]
                if step["step_id"] == "calculate")
    assert calc["result"]["value"] == "260.40"
    assert calc["result"]["measure"] == "quote_total"
    receipt = calc["result"]["calculation_receipt"]
    assert receipt["currency"] == "USD"
    assert receipt["total"] == "260.40"
    assert len(receipt["line_evidence"]) == 2
    assert {row["item_id"] for row in calc["result"]["rows"]} == {
        "mileage", "lodging"}
    deliverable = next(item for item in assignment["deliverables"]
                       if item["kind"] == "document")
    text = "\n".join(
        paragraph.text for paragraph in docx.Document(
            deliverable["artifact_path"]).paragraphs)
    for table in docx.Document(deliverable["artifact_path"]).tables:
        for row in table.rows:
            text += "\n" + " | ".join(cell.text for cell in row.cells)
    assert "260.40" in text, text
    assert "mileage" in text and "lodging" in text, text


def test_objective_only_reads_authorized_evidence(route_env, tmp_path, monkeypatch):
    """An ordinary objective can start useful read-only work without a DAG."""
    note = tmp_path / "commercial-notes.txt"
    note.write_text("Approved commercial note: delivery within ten days.\n")

    async def proposal(context, **_kwargs):
        source_id = context["sources"][0]["source_id"]
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the authorized commercial note first.",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the commercial note",
                    "source_id": source_id,
                }],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", proposal)
    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json={
            "objective": "Prepare a delivery answer for the customer",
            "sources": [{"path": str(note), "kind": "document"}],
            "use_model": False,
        })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["proposal_source"] == "model"
    assert body["plan_revision"] == 1
    steps = body["assignment"]["assignment"]["steps"]
    assert steps[0]["status"] == "applied"
    assert body["employee_job"]["identity"]["execution_owner"] == "assignment"
    assert body["employee_job"]["objective"] == (
        "Prepare a delivery answer for the customer")
    assert body["employee_job"]["business_outcome"]["state"] == "unresolved"

    # G1: the same root job/criteria/identity survives a fresh session.
    fresh_runs = GoalRunService(
        workspace_id="ws-1", tenant_id="tenant-1",
        session_factory=route_env["factory"])
    fresh_goals = GoalService(
        workspace_id="ws-1", tenant_id="tenant-1",
        session_factory=route_env["factory"])
    fresh_lifecycle = TaskLifecycle(fresh_runs, fresh_goals)
    fresh_record = fresh_lifecycle.get_task(body["run_id"])
    assert fresh_record["assignment"]["objective"] == (
        "Prepare a delivery answer for the customer")
    assert fresh_record["assignment"]["employee_id"]
    assert fresh_record["assignment"]["completion_criteria"]
    assert fresh_record["assignment"]["sources"]


def test_requested_output_uses_matching_reviewed_lesson(
        route_env, tmp_path, monkeypatch):
    from core.artifact_teaching import resolve_artifact_teaching

    agent_id = _teaching_agent(
        route_env, "Quote employee", "Georgia", "wholesale")
    resolution = resolve_artifact_teaching(
        route_env["db"], agent_id, "document",
        task_context={"audience": "wholesale"}, workspace_id="ws-1")
    assert resolution["status"] == "applicable", resolution
    assert resolution["spec"]["font_name"] == "Georgia", resolution
    note = tmp_path / "source.txt"
    note.write_text("The customer requested two units.\n")
    inspected = {}

    async def capture(context, **_kwargs):
        inspected.update(context["teaching"])
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the selected source.",
                "evidence_reads": [{
                    "step_id": "evidence-1", "title": "Read the source",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", capture)
    response = route_env["client"].post(
        "/api/assignments/from-objective", json={
            "objective": "Prepare a document for the customer",
            "agent_id": agent_id,
            "sources": [{"path": str(note), "kind": "document"}],
            "task_context": {"audience": "wholesale"},
            "requested_output": "document",
            "use_model": False,
        })
    assert response.status_code == 200, response.text
    lesson_id = resolution["sources"][0]["id"]
    assert any(
        item.get("id") == lesson_id
        for item in inspected["effective_lesson_ids"]), inspected
    run_id = response.json()["run_id"]
    snapshot = route_env["lifecycle"].get_assignment(run_id)["teaching_snapshot"]
    assert snapshot["output_requirements"]["font_name"] == "Georgia", snapshot


def test_requested_output_ignores_lesson_with_other_context(
        route_env, tmp_path, monkeypatch):
    from core.artifact_teaching import resolve_artifact_teaching

    agent_id = _teaching_agent(
        route_env, "Other context employee", "Georgia", "procurement")
    resolution = resolve_artifact_teaching(
        route_env["db"], agent_id, "document",
        task_context={"audience": "wholesale"}, workspace_id="ws-1")
    assert resolution["status"] == "not_applicable", resolution
    note = tmp_path / "source.txt"
    note.write_text("The customer requested two units.\n")
    inspected = {}

    async def capture(context, **_kwargs):
        inspected.update(context["teaching"])
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the selected source.",
                "evidence_reads": [{
                    "step_id": "evidence-1", "title": "Read the source",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", capture)
    response = route_env["client"].post(
        "/api/assignments/from-objective", json={
            "objective": "Prepare a document for the customer",
            "agent_id": agent_id,
            "sources": [{"path": str(note), "kind": "document"}],
            "task_context": {"audience": "wholesale"},
            "requested_output": "document",
            "use_model": False,
        })
    assert response.status_code == 200, response.text
    assert inspected["effective_lesson_ids"] == [], inspected
    run_id = response.json()["run_id"]
    snapshot = route_env["lifecycle"].get_assignment(run_id)["teaching_snapshot"]
    assert snapshot["effective_lesson_ids"] == [], snapshot
    assert snapshot["output_requirements"] == {}, snapshot


def test_objective_without_requested_output_keeps_artifact_teaching_unset(
        route_env, tmp_path, monkeypatch):
    agent_id = _teaching_agent(
        route_env, "No artifact employee", "Georgia", "wholesale")
    note = tmp_path / "source.txt"
    note.write_text("The customer requested two units.\n")
    inspected = {}

    async def capture(context, **_kwargs):
        inspected.update(context["teaching"])
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the selected source.",
                "evidence_reads": [{
                    "step_id": "evidence-1", "title": "Read the source",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", capture)
    response = route_env["client"].post(
        "/api/assignments/from-objective", json={
            "objective": "Read the customer source",
            "agent_id": agent_id,
            "sources": [{"path": str(note), "kind": "document"}],
            "task_context": {"audience": "wholesale"},
            "teaching_terms": {"currency": "USD"},
            "use_model": False,
        })
    assert response.status_code == 200, response.text
    assert inspected["effective_lesson_ids"] == [], inspected
    assert inspected["terms"]["currency"] == "USD", inspected
    run_id = response.json()["run_id"]
    assignment = route_env["lifecycle"].get_assignment(run_id)
    snapshot = assignment["teaching_snapshot"]
    assert snapshot["effective_lesson_ids"] == [], snapshot
    assert snapshot["output_requirements"] == {}, snapshot
    assert not any(
        step.get("step_id") == "requested-artifact"
        for step in assignment["steps"]), assignment["steps"]


def test_objective_uploaded_document_is_selectable_and_readable(
        route_env, tmp_path, monkeypatch):
    payload = tmp_path / "purchase-order.json"
    payload.write_text(
        '{"po_id": "PO-9", "vendor_id": "V-2", "quantity": "2", '
        '"unit_price": "10.00", "currency": "USD"}')
    doc = IngestedDocument(
        id="doc-upload-1", workspace_id="ws-1", tenant_id="tenant-1",
        file_name="purchase-order.json", file_path=str(payload),
        file_type="json", integration_id="upload", external_id="upload-1",
        source_content_hash="v1", freshness_status="fresh")
    route_env["db"].add(doc)
    route_env["db"].commit()

    sources = route_env["client"].get("/api/assignments/sources")
    assert sources.status_code == 200, sources.text
    uploaded = next(
        item for item in sources.json()
        if item.get("document_id") == "doc-upload-1")
    assert uploaded["kind"] == "document"

    async def proposal(context, **_kwargs):
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the uploaded purchase order.",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read purchase order",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", proposal)
    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json={
            "objective": "Read the uploaded purchase order",
            "sources": [{"document_id": "doc-upload-1"}],
            "authorized_actions": ["retrieve"],
            "use_model": False,
        })
    assert response.status_code == 200, response.text
    body = response.json()
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    step = internal["steps"][0]
    assert step["status"] == "applied", step
    assert step["result"]["data"]["po_id"] == "PO-9"


def test_uploaded_text_passage_attribution_completes_and_refuses_invented(
        route_env, tmp_path):
    import docx

    passage = "Fixture order A-17 has three packages ready for collection."
    filename = "fixture-order-A-17.txt"
    source_path = tmp_path / filename
    source_path.write_text(
        "Title: Fixture order A-17 collection notice\n"
        "Source URL: https://example.invalid/orders/A-17\n\n"
        f"{passage}\n",
        encoding="utf-8",
    )
    route_env["db"].add(IngestedDocument(
        id="doc-upload-text-1", workspace_id="ws-1", tenant_id="tenant-1",
        file_name=filename, file_path=str(source_path),
        file_type="txt", integration_id="upload",
        external_id="upload-text-1", source_content_hash="v1",
        freshness_status="fresh"))
    second_filename = "fixture-order-A-17-addendum.txt"
    second_passage = "Loading dock B is open until 17:00."
    second_source_path = tmp_path / second_filename
    second_source_path.write_text(
        "Title: Fixture order A-17 addendum\n\n"
        f"{passage}\n\n"
        f"{second_passage}\n",
        encoding="utf-8",
    )
    route_env["db"].add(IngestedDocument(
        id="doc-upload-text-2", workspace_id="ws-1", tenant_id="tenant-1",
        file_name=second_filename, file_path=str(second_source_path),
        file_type="txt", integration_id="upload",
        external_id="upload-text-2", source_content_hash="v2",
        freshness_status="fresh"))
    route_env["db"].commit()

    def start(content, document_ids=("doc-upload-text-1",)):
        response = route_env["client"].post("/api/assignments", json={
            "objective": "Prepare a collection notice for fixture order A-17",
            "sources": [{"kind": "document", "document_id": document_id}
                        for document_id in document_ids],
            "deliverables": [{
                "kind": "document",
                "description": "Collection notice",
                "content": content,
            }],
        })
        assert response.status_code == 200, response.text
        return response.json()

    def assert_refused(content, document_ids=("doc-upload-text-1",)):
        result = start(content, document_ids)
        assert result["assignment"]["assignment"]["status"] != "completed"
        detail = route_env["client"].get(
            f"/api/assignments/{result['run_id']}")
        assert detail.status_code == 200, detail.text
        state = detail.json()
        assert state["assignment"]["status"] != "completed", state
        steps = {
            step["adapter"]: step
            for step in state["assignment"]["steps"]
        }
        assert steps["document.text"]["status"] == "applied"
        assert steps["artifact.document"]["status"] == "waiting"
        gap = next(item for item in state["open_gaps"]
                   if item.get("concept") == "artifact_substance")
        assert gap["step_id"] == steps["artifact.document"]["step_id"]
        deliverable = next(
            item for item in state["assignment"]["deliverables"]
            if item["kind"] == "document")
        assert deliverable["status"] != "applied", deliverable

    # Run every negative before the positive assertion, so a positive-state
    # regression cannot hide an accepted invented claim.
    assert_refused(
        "## Summary\n\n"
        "Fixture order A-17 has nine packages ready for collection.\n\n"
        f"Source: {filename}\n")
    assert_refused(
        "## Summary\n\n"
        f"{passage}\n\n"
        "Fixture order A-17 includes expedited delivery.\n\n"
        f"Source: {filename}\n")
    assert_refused(
        "## Summary\n\n"
        "## Delivery schedule\n\n"
        f"{passage}\n\n"
        f"Source: {filename}\n")
    # The second upload shares the first excerpt but also carries a passage
    # that only it verifies. One citation to the first upload cannot support
    # that additional passage.
    assert_refused(
        "## Summary\n\n"
        f"{passage}\n\n"
        f"{second_passage}\n\n"
        f"Source: {filename}\n",
        ("doc-upload-text-1", "doc-upload-text-2"))
    # Even with two uploads sharing the excerpt, omitting attribution fails.
    assert_refused(
        "## Summary\n\n"
        f"{passage}\n",
        ("doc-upload-text-1", "doc-upload-text-2"))

    attributed = start(
        "## Summary\n\n"
        f"{passage}\n\n"
        f"Source: {filename}\n")
    assignment = attributed["assignment"]["assignment"]
    assert assignment["status"] == "completed", assignment
    internal = route_env["lifecycle"].get_assignment(attributed["run_id"])
    steps = {step["adapter"]: step for step in internal["steps"]}
    text_step = steps["document.text"]
    assert text_step["status"] == "applied", text_step
    assert passage in text_step["result"]["text"]
    artifact_step = steps["artifact.document"]
    assert artifact_step["status"] == "applied", artifact_step
    assert artifact_step["result"]["substantive"]["ok"] is True
    deliverable = next(item for item in assignment["deliverables"]
                       if item["kind"] == "document")
    document = docx.Document(deliverable["artifact_path"])
    text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    for table in document.tables:
        for row in table.rows:
            text += "\n" + " | ".join(cell.text for cell in row.cells)
    assert passage in text, text
    assert filename in text, text

    # Two verified uploads contain the same excerpt. One valid citation to a
    # supporting upload is enough for that excerpt, and both reads remain
    # evidenced.
    shared = start(
        "## Summary\n\n"
        f"{passage}\n\n"
        f"Source: {filename}\n",
        ("doc-upload-text-1", "doc-upload-text-2"))
    shared_assignment = shared["assignment"]["assignment"]
    assert shared_assignment["status"] == "completed", shared_assignment
    shared_internal = route_env["lifecycle"].get_assignment(shared["run_id"])
    shared_text_steps = [
        step for step in shared_internal["steps"]
        if step["adapter"] == "document.text"]
    assert len(shared_text_steps) == 2, shared_text_steps
    assert all(
        step["status"] == "applied" and passage in step["result"]["text"]
        for step in shared_text_steps), shared_text_steps
    shared_deliverable = next(
        item for item in shared_assignment["deliverables"]
        if item["kind"] == "document")
    shared_text = "\n".join(
        paragraph.text for paragraph in docx.Document(
            shared_deliverable["artifact_path"]).paragraphs)
    assert passage in shared_text, shared_text
    assert filename in shared_text, shared_text

    # Citing the second upload as well supports the mixed passage and
    # completes.
    mixed = start(
        "## Summary\n\n"
        f"{passage}\n\n"
        f"{second_passage}\n\n"
        f"Source: {filename}\n\n"
        f"Source: {second_filename}\n",
        ("doc-upload-text-1", "doc-upload-text-2"))
    mixed_assignment = mixed["assignment"]["assignment"]
    assert mixed_assignment["status"] == "completed", mixed_assignment
    mixed_deliverable = next(
        item for item in mixed_assignment["deliverables"]
        if item["kind"] == "document")
    mixed_text = "\n".join(
        paragraph.text for paragraph in docx.Document(
            mixed_deliverable["artifact_path"]).paragraphs)
    assert passage in mixed_text, mixed_text
    assert second_passage in mixed_text, mixed_text
    assert filename in mixed_text, mixed_text
    assert second_filename in mixed_text, mixed_text


def test_assignment_sources_filters_uploaded_documents_before_limit(
        route_env):
    def add(document_id, file_name, *, workspace_id="ws-1",
            freshness="fresh", minutes=0):
        route_env["db"].add(IngestedDocument(
            id=document_id, workspace_id=workspace_id, tenant_id="tenant-1",
            file_name=file_name, file_path=f"/tmp/{document_id}",
            file_type="txt", integration_id="upload",
            external_id=f"upload-{document_id}",
            source_content_hash=f"hash-{document_id}",
            freshness_status=freshness,
            ingested_at=datetime.now() + timedelta(minutes=minutes)))

    add("doc-other-workspace", "Quarterly OLDER workspace report.txt",
        workspace_id="ws-2", minutes=30)
    add("doc-stale-match", "Quarterly OLDER stale report.txt",
        freshness="stale", minutes=20)
    add("doc-newer-unrelated", "newer notes.txt", minutes=10)
    add("doc-older-match", "Quarterly OLDER report.txt", minutes=1)
    route_env["db"].commit()

    response = route_env["client"].get(
        "/api/assignments/sources", params={"query": "older", "limit": 1})
    assert response.status_code == 200, response.text
    documents = [
        item for item in response.json() if item.get("document_id")]
    assert [item["document_id"] for item in documents] == ["doc-older-match"]
    assert documents[0]["file_name"] == "Quarterly OLDER report.txt"
    assert documents[0]["kind"] == "document"


def test_assignment_sources_treats_uploaded_filename_wildcards_literally(
        route_env):
    def add(document_id, file_name, minutes):
        route_env["db"].add(IngestedDocument(
            id=document_id, workspace_id="ws-1", tenant_id="tenant-1",
            file_name=file_name, file_path=f"/tmp/{document_id}",
            file_type="txt", integration_id="upload",
            external_id=f"upload-{document_id}",
            source_content_hash=f"hash-{document_id}",
            freshness_status="fresh",
            ingested_at=datetime.now() + timedelta(minutes=minutes)))

    add("doc-newest-plain", "plain notes.txt", 3)
    add("doc-percent", "100% complete.txt", 2)
    add("doc-underscore", "draft_final.txt", 1)
    route_env["db"].commit()

    percent = route_env["client"].get(
        "/api/assignments/sources", params={"query": "%", "limit": 1})
    assert percent.status_code == 200, percent.text
    assert [item["document_id"] for item in percent.json()
            if item.get("document_id")] == ["doc-percent"]

    underscore = route_env["client"].get(
        "/api/assignments/sources", params={"query": "_", "limit": 1})
    assert underscore.status_code == 200, underscore.text
    assert [item["document_id"] for item in underscore.json()
            if item.get("document_id")] == ["doc-underscore"]


def test_assignment_sources_matches_unicode_filename_case_insensitively(
        route_env):
    def add(document_id, file_name, minutes):
        route_env["db"].add(IngestedDocument(
            id=document_id, workspace_id="ws-1", tenant_id="tenant-1",
            file_name=file_name, file_path=f"/tmp/{document_id}",
            file_type="pdf", integration_id="upload",
            external_id=f"upload-{document_id}",
            source_content_hash=f"hash-{document_id}",
            freshness_status="fresh",
            ingested_at=datetime.now() + timedelta(minutes=minutes)))

    add("doc-newest-unrelated", "newer notes.txt", 10)
    add("doc-unicode-match", "RÉSUMÉ Client.pdf", 1)
    route_env["db"].commit()

    response = route_env["client"].get(
        "/api/assignments/sources",
        params={"query": "résumé", "limit": 1})
    assert response.status_code == 200, response.text
    assert [item["document_id"] for item in response.json()
            if item.get("document_id")] == ["doc-unicode-match"]


def test_objective_only_returns_one_targeted_business_question(
        route_env, tmp_path, monkeypatch):
    async def proposal(_context, **_kwargs):
        return {
            "proposal": {
                "proposal_kind": "clarification",
                "reason": "The delivery requirement changes the answer.",
                "clarification": {
                    "question": "What delivery date has the customer accepted?",
                    "concept": "delivery_deadline",
                    "unblocks": "Selecting an eligible delivery option.",
                    "expected_answer_type": "date",
                },
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", proposal)
    note = tmp_path / "notes.txt"
    note.write_text("source\n")
    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json={
            "objective": "Prepare a delivery answer",
            "sources": [{"path": str(note), "kind": "document"}],
            "use_model": False,
        })
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "employee_clarification_required"
    assert detail["clarification"]["question"] == (
        "What delivery date has the customer accepted?")


def test_objective_only_unknown_qualification_blocks_dependent_read(
        route_env, tmp_path, monkeypatch):
    note = tmp_path / "eligibility-notes.txt"
    note.write_text("Eligibility is not stated in this note.\n")

    async def proposal(context, **_kwargs):
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "The price answer depends on eligibility.",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the pricing note",
                    "source_id": context["sources"][0]["source_id"],
                    "requires": [{
                        "kind": "fact", "fact_id": "agreement_eligible",
                        "equals": True,
                    }],
                }],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", proposal)
    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json={
            "objective": "Prepare the agreement price",
            "sources": [{"path": str(note), "kind": "document"}],
            "use_model": False,
        })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["employee_job"]["business_outcome"]["state"] in (
        "unresolved", "unsatisfied")
    assert body["employee_job"]["business_outcome"]["state"] != "satisfied"
    step = body["employee_job"]["steps"][0]
    assert step["status"] == "pending"
    assert step["requires"] == [{
        "kind": "fact", "fact_id": "agreement_eligible", "equals": True}]
    assert body["assignment"]["assignment"]["status"] in (
        "blocked", "planned", "partial")


def test_plan_patch_route_adopts_fact_and_refuses_stale_proposal(
        route_env, tmp_path):
    step = new_step(
        step_id="read", title="Read the source",
        operation_type="retrieve", adapter="document.read",
        inputs={"path": str(tmp_path / "patch.txt")},
        effect="read_only")
    step["status"] = "applied"
    step["operation_id"] = "op-patch-read"
    step["result"] = {"value": "evidence", "summary": "read"}
    plan = new_assignment(
        objective="Apply a bounded plan patch",
        employee_id="lead-1", workspace_id="ws-1", tenant_id="tenant-1",
        teaching_snapshot=new_teaching_snapshot(revision="patch-r1"),
        steps=[step], authorized_actions=["retrieve"],
        completion_criteria=[{"kind": "required_work_complete"}])
    record = route_env["executor"].create_assignment(
        "conv-patch-route", "Apply a bounded plan patch", assignment=plan)
    run_id = record["run_id"]
    task = route_env["lifecycle"].get_task(run_id)
    payload = {
        "patch_id": "route-patch-1",
        "base_task_version": int(task.get("task_version") or 0),
        "base_plan_revision": task["assignment"]["plan_revision"],
        "reason": "qualification evidence arrived",
        "observations": [{"kind": "qualification", "id": "eligible"}],
        "add_facts": [{
            "fact_id": "eligible", "value": True,
            "evidence_state": "established",
            "subject": {"kind": "customer", "id": "cust-1"},
            "source_refs": [{"resource_id": "agreement-1",
                             "version": "v3"}],
            "authority_ref": "agreement:eligibility",
        }],
    }
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/patch", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "applied"
    fresh = route_env["lifecycle"].get_assignment(run_id)
    assert fresh["plan_revision"] == 2
    assert fresh["facts"][0]["fact_id"] == "eligible"

    stale = dict(payload)
    stale["patch_id"] = "route-patch-stale"
    stale["base_task_version"] = 0
    refused = route_env["client"].post(
        f"/api/assignments/{run_id}/patch", json=stale)
    assert refused.status_code == 409, refused.text


def test_objective_only_runs_typed_adaptive_follow_up(
        route_env, tmp_path, monkeypatch):
    import openpyxl

    prices = tmp_path / "heldout-prices.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Prices"
    sheet.append(["Item", "Qty", "Price", "Currency"])
    sheet.append(["A", 2, 100.00, "USD"])
    sheet.append(["B", 3, 50.00, "USD"])
    workbook.save(prices)

    async def initial(context, **_kwargs):
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the authorized price rows.",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read held-out prices",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    from core.employee_adaptation import WorkAdaptationProposal
    from core.employee_work_requests import (
        MoneyTerm, QuoteCalculationRequest, QuoteColumns, TaxTerm,
    )

    async def adaptation(context, observations, **_kwargs):
        assert context["work_request_schemas"]
        assert observations
        request = QuoteCalculationRequest(
            operation="quote_calculation",
            source_step_id="source-1",
            columns=QuoteColumns(
                item_id="Item", quantity="Qty", unit_price="Price",
                currency="Currency"),
            currency="USD",
            freight=MoneyTerm(value="20.00", authority_ref="freight"),
            tax=TaxTerm(basis="none", authority_ref="tax_basis"),
            reason="calculate the held-out quote")
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan", reason="accepted rows support the quote",
                observation_ids=[observations[0]["observation_id"]],
                work_request=request).model_dump(),
            "source": "model",
            "technical_fallback": False,
            "errors": [],
            "attempt_id": "route-adaptive-1",
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", initial)
    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", adaptation)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())

    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json={
            "objective": "Quote the held-out customer request",
            "sources": [{
                "kind": "workbook", "path": str(prices),
                "sheet": "Prices",
            }],
            "authorized_actions": ["retrieve", "calculate"],
            "teaching_terms": {
                "currency": "USD", "freight": "20.00",
                "tax_basis": "none",
            },
            "use_model": True,
        })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["adaptive_rounds"], (
        body["assignment"]["assignment"]["status"],
        [s.get("status") for s in body["assignment"]["assignment"]["steps"]],
        body["employee_job"]["business_outcome"],
        body.get("proposal_source"),
    )
    round_zero = body["adaptive_rounds"][0]
    assert round_zero["source"] == "model"
    assert round_zero.get("work_request_operation") == "quote_calculation", round_zero
    assert round_zero["adoption_status"] == "applied"
    assert body["assignment"]["assignment"]["status"] == "completed", body
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    calc = next(step for step in internal["steps"]
                if step.get("adapter") == "quote.calculate")
    assert calc["status"] == "applied"
    assert calc["result"]["value"] == "370.00"


def _commercial_terms_agent(route_env, name="Reviewed terms employee"):
    from core.models import AgentRegistry

    agent = AgentRegistry(
        id=f"agent-terms-{uuid.uuid4().hex[:8]}", name=name,
        category="operations", module_path="core.generic_agent",
        class_name="GenericAgent", status="intern",
        confidence_score=0.5, configuration={}, capabilities=[],
        workspace_id="ws-1", tenant_id="tenant-1",
    )
    route_env["db"].add(agent)
    route_env["db"].commit()
    return agent.id


def _journal_commercial_terms(
        route_env, agent_id, terms, *, context=None, references=None,
        candidate_id=None, revision=1, digest=None, reviewed_by="owner-1"):
    from core.student_learning_service import journal_standing_lesson_entry

    lesson = journal_standing_lesson_entry(
        route_env["db"], agent_id,
        f"Use the reviewed commercial terms {uuid.uuid4().hex[:8]}",
        source="teacher", topic="commercial terms",
        context=dict(context or {}),
        details={"conversation_learning": {
            "candidate_id": (
                candidate_id
                or f"lc-commercial-{uuid.uuid4().hex[:8]}"),
            "reviewed_by": reviewed_by,
            "workspace_id": "ws-1",
            "tenant_id": "tenant-1",
            "agent_id": agent_id,
            "revision": revision,
            "digest": digest or f"digest-{uuid.uuid4().hex}",
            "commercial_terms": terms,
            **({"references": references} if references else {}),
        }},
        workspace_id="ws-1",
    )
    assert lesson is not None
    return lesson


@pytest.mark.parametrize(
    "margin, echo_in_request", [(None, False), ("0.20", True), ("0.20", False)])
def test_employee_objective_consumes_reviewed_commercial_terms(
        route_env, tmp_path, monkeypatch, margin, echo_in_request):
    """A matched reviewed term reaches the proposal and the quote receipt."""
    from core.conversation_learning import normalize_commercial_terms
    from core.employee_adaptation import WorkAdaptationProposal
    from core.employee_work_requests import (
        GrossMarginTerm, MoneyTerm, QuoteCalculationRequest, QuoteColumns, TaxTerm,
    )

    _scotch_catalog(route_env, tmp_path, monkeypatch)
    agent_id = _commercial_terms_agent(route_env)
    terms_to_review = {
        "currency": {"value": "USD"},
        "freight": {"value": "20.00", "currency": "USD"},
        "tax_basis": {"value": "none"},
    }
    if margin is not None:
        terms_to_review["gross_margin"] = {"value": margin}
    lesson = _journal_commercial_terms(
        route_env, agent_id, normalize_commercial_terms(terms_to_review),
        context={"customer": "Acme"})

    async def initial(context, **_kwargs):
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the authorized price rows.",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the price list",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    async def adaptation(context, observations, **_kwargs):
        terms = context["teaching"]["terms"]
        assert terms["freight"]["lesson_id"] == lesson["id"], terms
        # The typed request schema requires non-empty values. Read them from
        # the captured context teaching rather than the public request, which
        # stays free of term values so reviewed teaching remains authority.
        currency = terms["currency"]["value"]
        freight_value = terms["freight"]["value"]
        margin_request = None
        if margin is not None:
            assert terms["gross_margin"]["lesson_id"] == lesson["id"], terms
            if echo_in_request:
                margin_request = GrossMarginTerm(
                    value=terms["gross_margin"]["value"], authority_ref="gross_margin")
        request = QuoteCalculationRequest(
            operation="quote_calculation",
            source_step_id="source-1",
            columns=QuoteColumns(
                item_id="Item Number", description="Description",
                quantity="Quantity", unit_price="Unit Price",
                currency="Currency"),
            currency=currency,
            freight=MoneyTerm(
                value=freight_value, currency=currency,
                authority_ref="freight"),
            tax=TaxTerm(basis="none", authority_ref="tax_basis"),
            gross_margin=margin_request,
            reason="calculate the reviewed quote",
        )
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason="accepted rows support the reviewed quote",
                observation_ids=[
                    item["observation_id"] for item in observations],
                work_request=request).model_dump(),
            "source": "model",
            "technical_fallback": False,
            "errors": [],
            "attempt_id": "reviewed-terms-1",
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", initial)
    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", adaptation)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())

    response = route_env["client"].post(
        "/api/assignments/from-objective", json={
            "objective": "Quote the reviewed customer request",
            "agent_id": agent_id,
            "sources": [{
                "kind": "workbook",
                "dataset_name": "scotch_parts_price_list",
                "sheet": "US$ SCOTCH PARTS",
            }],
            "task_context": {"customer": "Acme"},
            "authorized_actions": ["retrieve", "calculate"],
            "use_model": True,
        })
    assert response.status_code == 200, response.text
    body = response.json()
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    assert internal["status"] == "completed", internal
    snapshot = internal["teaching_snapshot"]
    assert snapshot["terms"]["freight"]["value"] == "20.00"
    assert snapshot["terms"]["freight"]["lesson_id"] == lesson["id"]
    assert snapshot["terms"]["freight"]["lesson_revision"] == (
        lesson.get("revision") or 1)
    assert snapshot["terms"]["freight"]["lesson_digest"]
    assert snapshot["terms_digest"]
    assert snapshot["fingerprint"]
    assert any(
        item.get("id") == lesson["id"]
        for item in snapshot["effective_lesson_ids"])

    calc = next(step for step in internal["steps"]
                if step.get("adapter") == "quote.calculate")
    assert calc["result"]["value"] == ("131.25" if margin is not None else "105.00")
    receipt = calc["inputs"]["term_receipt"]
    assert receipt["freight"]["lesson_id"] == lesson["id"]
    assert receipt["freight"]["lesson_digest"]
    assert receipt["freight"]["provenance"]["kind"] == (
        "reviewed_commercial_terms")
    assert receipt["freight"]["provenance"]["reviewed_by"] == "owner-1"
    assert receipt["freight"]["provenance"]["candidate_id"]

    if margin is not None:
        assert receipt["gross_margin"]["lesson_id"] == lesson["id"]
        assert receipt["gross_margin"]["value"] == margin
        assert calc["result"]["calculation_receipt"]["landed_cost"] == "105.00"


def test_employee_objective_term_context_mismatch_keeps_run_local_terms(
        route_env, tmp_path, monkeypatch):
    """A reviewed term for another context neither applies nor overrides."""
    note = tmp_path / "term-source.txt"
    note.write_text("Customer source for the local terms.\n")
    agent_id = _commercial_terms_agent(route_env, "Other context terms")
    lesson = _journal_commercial_terms(
        route_env, agent_id, {
            "currency": {"value": "USD"},
            "freight": {"value": "20.00", "currency": "USD"},
            "tax_basis": {"value": "none"},
        }, context={"audience": "buyer"})

    async def proposal(context, **_kwargs):
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the local source.",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the local source",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", proposal)
    response = route_env["client"].post(
        "/api/assignments/from-objective", json={
            "objective": "Read the local source",
            "agent_id": agent_id,
            "sources": [{"path": str(note), "kind": "document"}],
            "task_context": {"audience": "seller"},
            "teaching_terms": {
                "currency": "CAD", "freight": "5.00",
                "tax_basis": "none",
            },
            "use_model": False,
        })
    assert response.status_code == 200, response.text
    snapshot = route_env["lifecycle"].get_assignment(
        response.json()["run_id"])["teaching_snapshot"]
    assert snapshot["terms"] == {
        "currency": "CAD", "freight": "5.00", "tax_basis": "none",
    }, snapshot["terms"]
    assert not any(
        item.get("id") == lesson["id"]
        for item in snapshot["effective_lesson_ids"])


def test_employee_objective_conflicting_reviewed_terms_clarify(
        route_env, tmp_path, monkeypatch):
    """Equally specific reviewed values are a clarification, not recency."""
    note = tmp_path / "conflict-source.txt"
    note.write_text("Customer source for conflicting terms.\n")
    agent_id = _commercial_terms_agent(route_env, "Conflicting terms")
    first = _journal_commercial_terms(route_env, agent_id, {
        "freight": {"value": "20.00", "currency": "USD"},
    })
    second = _journal_commercial_terms(route_env, agent_id, {
        "freight": {"value": "25.00", "currency": "USD"},
    })

    response = route_env["client"].post(
        "/api/assignments/from-objective", json={
            "objective": "Read the conflicting source",
            "agent_id": agent_id,
            "sources": [{"path": str(note), "kind": "document"}],
            "use_model": False,
        })
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "commercial_terms_conflict"
    conflict = next(
        item for item in detail["conflicts"]
        if item.get("role") == "freight_amount")
    assert sorted(
        candidate["value"] for candidate in conflict["candidates"]
    ) == ["20.00", "25.00"]
    assert {
        candidate["lesson_id"] for candidate in conflict["candidates"]
    } == {first["id"], second["id"]}
    assert detail["clarifications"][0]["concept"] == "freight"


def test_employee_objective_conflicting_run_local_term_is_refused(
        route_env, tmp_path, monkeypatch):
    """An explicit local value cannot silently replace an approved term."""
    note = tmp_path / "override-source.txt"
    note.write_text("Customer source for the approved term.\n")
    agent_id = _commercial_terms_agent(route_env, "Approved term employee")
    lesson = _journal_commercial_terms(route_env, agent_id, {
        "freight": {"value": "20.00", "currency": "USD"},
    }, context={"customer": "Acme"})

    response = route_env["client"].post(
        "/api/assignments/from-objective", json={
            "objective": "Read the approved source",
            "agent_id": agent_id,
            "sources": [{"path": str(note), "kind": "document"}],
            "task_context": {"customer": "Acme"},
            "teaching_terms": {"freight": "25.00"},
            "use_model": False,
        })
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "commercial_terms_conflict"
    conflict = detail["conflicts"][0]
    assert conflict["reason"] == "run_local_override_conflict"
    assert conflict["approved"]["lesson_id"] == lesson["id"]
    assert conflict["approved"]["revision"] == (lesson.get("revision") or 1)
    assert conflict["approved"]["digest"]
    assert conflict["approved"]["role"] == "freight_amount"
    assert conflict["approved"]["key"] == "freight"
    assert conflict["requested"]["value"] == "25.00"


def test_employee_objective_newer_reviewed_term_revision_corrects(
        route_env, tmp_path, monkeypatch):
    """A corrected promotion revision supersedes its older journal row."""
    note = tmp_path / "corrected-source.txt"
    note.write_text("Customer source for the corrected term.\n")
    agent_id = _commercial_terms_agent(route_env, "Corrected term employee")
    candidate_id = f"lc-corrected-{uuid.uuid4().hex[:8]}"
    first = _journal_commercial_terms(route_env, agent_id, {
        "freight": {"value": "20.00", "currency": "USD"},
    }, candidate_id=candidate_id, revision=1)
    second = _journal_commercial_terms(route_env, agent_id, {
        "freight": {"value": "25.00", "currency": "USD"},
    }, candidate_id=candidate_id, revision=2)

    response = route_env["client"].post(
        "/api/assignments/from-objective", json={
            "objective": "Read the corrected source",
            "agent_id": agent_id,
            "sources": [{"path": str(note), "kind": "document"}],
            "use_model": False,
        })
    assert response.status_code == 200, response.text
    snapshot = route_env["lifecycle"].get_assignment(
        response.json()["run_id"])["teaching_snapshot"]
    freight = snapshot["terms"]["freight"]
    assert freight["value"] == "25.00"
    assert freight["lesson_id"] == second["id"]
    assert freight["lesson_revision"] == 2
    assert freight["lesson_id"] != first["id"]


def _start_public_multi_quote(
        route_env, tmp_path, monkeypatch, rates):
    """Drive the public objective route with raw CSV + DOCX sources.

    The model-owned proposal supplies only source selection and column names.
    It never supplies line items, a discount rule or a rate; the rate exists
    only in the DOCX fixture text.
    """
    _multi_quote_catalog(route_env, tmp_path, monkeypatch)
    agreements = [
        _multi_quote_agreement(
            tmp_path, rate, f"multi_quote_agreement_{rate}.docx")
        for rate in rates
    ]

    async def initial(context, **_kwargs):
        unread = [
            source for source in context.get("sources") or []
            if not source.get("read")
        ]
        if not unread:
            return {
                "proposal": {
                    "proposal_kind": "evidence_read",
                    "reason": "all authorized evidence is read",
                    "evidence_reads": [],
                },
                "source": "model",
                "technical_fallback": False,
                "errors": [],
            }
        chosen = unread[0]
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": f"Read {chosen.get('file_name') or 'authorized source'}",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read an authorized source",
                    "source_id": chosen["source_id"],
                }],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    from core.employee_adaptation import WorkAdaptationProposal
    from core.employee_work_requests import (
        MoneyTerm, QuoteCalculationRequest, QuoteColumns, TaxTerm,
    )

    async def adaptation(context, observations, **_kwargs):
        tabular = next(
            observation for observation in observations
            if observation.get("shape") == "tabular")
        request = QuoteCalculationRequest(
            operation="quote_calculation",
            source_step_id=str(tabular["step_id"]),
            columns=QuoteColumns(
                item_id="Item", quantity="Quantity", unit_price="Unit Price",
                currency="Currency", category="Category"),
            currency="USD",
            freight=MoneyTerm(value="20.00", authority_ref="freight"),
            tax=TaxTerm(basis="none", authority_ref="tax_basis"),
            reason="calculate the quote from the accepted rows and agreement")
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason="accepted rows and agreement support the quote",
                observation_ids=[
                    observation["observation_id"]
                    for observation in observations],
                work_request=request).model_dump(),
            "source": "model",
            "technical_fallback": False,
            "errors": [],
            "attempt_id": "public-multi-quote-1",
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", initial)
    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", adaptation)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())

    payload = {
        "objective": (
            "Prepare the Acme quote from the authorized price rows and "
            "governing agreement"),
        "sources": [
            *[{"kind": "document", "path": str(path)}
              for path in agreements],
            {"kind": "workbook", "dataset_name": "multi_quote_parts",
             "sheet": "Parts"},
        ],
        "authorized_actions": ["retrieve", "calculate"],
        "teaching_terms": {
            "currency": "USD", "freight": "20.00", "tax_basis": "none",
        },
        "use_model": True,
    }
    response = route_env["client"].post(
        "/api/assignments/from-objective", json=payload)
    return response, agreements, payload


@pytest.mark.parametrize(
    "rate,expected_rate,expected_total",
    [("5", "0.05", "362.50"), ("7", "0.07", "359.50")],
)
def test_public_from_objective_extracts_docx_discount(
        route_env, tmp_path, monkeypatch, rate, expected_rate,
        expected_total):
    """The public route reads the rate from the DOCX, not from the request.

    Independent arithmetic (5% control):
      A 2 x 100.00            = 200.00
      B 3 x 50.00, 5% on B    = 142.50
      freight                 =  20.00
      explicit no tax         =   0.00
      total                   = 362.50
    The 7% control changes only the document text: 359.50.
    """
    response, agreements, payload = _start_public_multi_quote(
        route_env, tmp_path, monkeypatch, [rate])
    assert response.status_code == 200, response.text
    body = response.json()
    assignment = body["assignment"]["assignment"]
    assert assignment["status"] == "completed", (
        assignment, body["adaptive_rounds"], body["proposal_errors"])

    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    calc = next(
        step for step in internal["steps"]
        if step.get("adapter") == "quote.calculate")
    receipt = calc["result"]["calculation_receipt"]
    assert receipt["total"] == expected_total, receipt
    assert [row["discount_rate"] for row in calc["result"]["rows"]] == [
        "0", expected_rate]

    rule = receipt["discount_rules"][0]
    docx_sha = hashlib.sha256(agreements[0].read_bytes()).hexdigest()
    assert rule["rate"] == expected_rate
    assert rule["when"] == {"category": "B"}
    assert rule["source_ref"]["resource_id"] == (
        f"fixture:{agreements[0].name}")
    assert rule["source_ref"]["version"] == docx_sha
    assert rule["source_ref"].get("sha256") == docx_sha, rule["source_ref"]
    assert rule["authority"].endswith(docx_sha)
    assert any(
        item.get("resource_id") == f"fixture:{agreements[0].name}"
        and item.get("source_version") == docx_sha
        for item in receipt["source_evidence"]), receipt["source_evidence"]
    assert any(
        item.get("resource_id") == "multi-quote-entry"
        for item in receipt["source_evidence"]), receipt["source_evidence"]

    # The request carried no line items, discount rule or rate.
    encoded = json.dumps(payload).lower()
    assert "discount" not in encoded
    assert "line_items" not in encoded


def test_public_docx_discount_conflict_asks_for_clarification(
        route_env, tmp_path, monkeypatch):
    """Two authorized agreements disagree; the run asks, never picks one."""
    response, agreements, _payload = _start_public_multi_quote(
        route_env, tmp_path, monkeypatch, ["5", "7"])
    assert response.status_code == 200, response.text
    body = response.json()
    assignment = body["assignment"]["assignment"]
    assert assignment["status"] == "waiting", (
        assignment, body["adaptive_rounds"], body["proposal_errors"])

    gaps = body["assignment"]["open_gaps"]
    conflict = next(
        gap for gap in gaps
        if gap.get("concept") == "discount_rule_conflict")
    binding = (conflict.get("inputs") or {}).get("quote_discount") or {}
    assert sorted(
        candidate["rate"]
        for candidate in binding.get("candidate_rules") or []) == [
            "0.05", "0.07"]
    candidate_sources = {
        candidate["source_ref"]["resource_id"]
        for candidate in binding.get("candidate_rules") or []
    }
    assert candidate_sources == {
        f"fixture:{path.name}" for path in agreements}
    assert "Which discount governs" in conflict["question"]


def test_advance_route_adopts_typed_work_from_applied_evidence(
        route_env, tmp_path, monkeypatch):
    from core.employee_adaptation import WorkAdaptationProposal
    from tests.test_employee_work_requests import (
        _quote_request, _verified_quote_evidence,
    )

    read = bind_applied_read(
        _verified_quote_evidence(), _route_source_authority(tmp_path),
        "heldout-prices.json")
    teaching = new_teaching_snapshot(revision="route-advance-1")
    teaching["terms"] = {
        "currency": "USD", "freight": "20.00", "tax_basis": "none",
    }
    plan = new_assignment(
        objective="Quote the accepted customer request",
        employee_id="owner-1", workspace_id="ws-1", tenant_id="tenant-1",
        teaching_snapshot=teaching, steps=[read],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[
            {"kind": "required_work_complete", "required": True},
            {"criterion_id": "employee_result:objective",
             "kind": "employee_result", "required": True,
             "verifier": "employee_result"},
        ])
    record = route_env["executor"].create_assignment(
        "conv-route-advance", plan["objective"], assignment=plan)
    run_id = record["run_id"]

    async def proposal(
        _context, observations, *, assignment, **_kwargs,
    ):
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason="the accepted rows support an exact quote",
                observation_ids=[observations[0]["observation_id"]],
                work_request=_quote_request()).model_dump(),
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", proposal)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/advance",
        json={"use_model": False, "deadline_seconds": 30})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rounds"][0]["source"] == "model"
    internal = route_env["lifecycle"].get_assignment(run_id)
    calculate = next(
        step for step in internal["steps"]
        if step["adapter"] == "quote.calculate")
    assert calculate["status"] == "applied"
    assert calculate["result"]["value"] == "370.00"


def test_advance_route_accepts_model_wait_choice_source(
        route_env, tmp_path, monkeypatch):
    from core.employee_adaptation import WorkAdaptationProposal
    from tests.test_employee_work_requests import (
        _quote_request, _verified_quote_evidence,
    )

    read = bind_applied_read(
        _verified_quote_evidence(), _route_source_authority(tmp_path),
        "heldout-prices.json")
    teaching = new_teaching_snapshot(revision="route-wait-choice-1")
    teaching["terms"] = {
        "currency": "USD", "freight": "20.00", "tax_basis": "none",
    }
    plan = new_assignment(
        objective="Quote the accepted customer request",
        employee_id="owner-1", workspace_id="ws-1", tenant_id="tenant-1",
        teaching_snapshot=teaching, steps=[read],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[
            {"kind": "required_work_complete", "required": True},
            {"criterion_id": "employee_result:objective",
             "kind": "employee_result", "required": True,
             "verifier": "employee_result"},
        ])
    record = route_env["executor"].create_assignment(
        "conv-route-wait-choice", plan["objective"], assignment=plan)
    run_id = record["run_id"]

    async def proposal(
        _context, observations, *, assignment, **_kwargs,
    ):
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason="the accepted rows support an exact quote",
                observation_ids=[observations[0]["observation_id"]],
                work_request=_quote_request()).model_dump(),
            "source": "model_wait_choice",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", proposal)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/advance",
        json={"use_model": False, "deadline_seconds": 30})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rounds"][0]["source"] == "model_wait_choice"
    internal = route_env["lifecycle"].get_assignment(run_id)
    calculate = next(
        step for step in internal["steps"]
        if step["adapter"] == "quote.calculate")
    assert calculate["status"] == "applied"
    assert calculate["result"]["value"] == "370.00"


def test_rejected_wait_leaves_independent_quote_ready_to_advance(
        route_env, tmp_path, monkeypatch):
    from core.employee_adaptation import (
        WorkAdaptationProposal, _compact_single_request_context,
    )
    from core.task_lifecycle import open_unresolved_questions
    from tests.test_employee_work_requests import (
        _quote_request, _terms_teaching, _verified_invoice_evidence,
        _verified_quote_evidence,
    )

    authority = _route_source_authority(tmp_path)
    quote = bind_applied_read(
        _verified_quote_evidence(), authority, "prices.json")
    po, invoice, _ = _verified_invoice_evidence(sources={
        "po": (authority, "po.json"),
        "invoice": (authority, "invoice.json"),
    })
    plan = new_assignment(
        objective=("Prepare the independent customer quote. Reconcile invoice "
                   "INV-1 against PO-1 after warehouse confirmation."),
        employee_id="owner-1", workspace_id="ws-1", tenant_id="tenant-1",
        teaching_snapshot=_terms_teaching(), steps=[quote, po, invoice],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[
            {"kind": "required_work_complete", "required": True},
            {"criterion_id": "employee_result:objective",
             "kind": "employee_result", "required": True,
             "verifier": "employee_result"},
        ],
    )
    lifecycle = route_env["lifecycle"]
    run_id = route_env["executor"].create_assignment(
        "conv-rejected-wait", plan["objective"], assignment=plan)["run_id"]
    proposals = []

    async def proposal(context, observations, **_kwargs):
        missing = next(item for item in context["missing_prerequisites"]
                       if item["operation"] == "invoice_reconciliation")
        assert "quote_calculation" in context["ready_operations"]
        if not proposals:
            proposals.append("rejected_wait")
            return {
                "proposal": {"decision": "clarify", "clarification": {
                    "question": missing["question_hint"],
                    "concept": "invoice reconciliation",
                }},
                "source": "deterministic", "failure_stage": "wait_choice_policy",
                "errors": ["await_policy:already_ready: the quote is ready"],
            }
        questions = open_unresolved_questions(lifecycle.get_task(run_id))
        assert len(questions) == 1
        assert questions[0]["inputs"]["operation"] == "invoice_reconciliation"
        compact = _compact_single_request_context(
            context, observations, require_unresolved_requirement=True)
        assert compact and compact["operation"] == "quote_calculation"
        proposals.append("ready_quote")
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan", reason="quote from verified evidence",
                observation_ids=[observations[0]["observation_id"]],
                work_request=_quote_request()).model_dump(),
            "source": "model",
        }

    monkeypatch.setattr("api.assignment_routes.propose_adaptation", proposal)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/advance",
        json={"use_model": True, "max_adaptations": 2, "deadline_seconds": 30},
    )
    assert response.status_code == 200, response.text
    assert proposals == ["rejected_wait", "ready_quote"]
    assignment = lifecycle.get_assignment(run_id)
    calculated, = [step for step in assignment["steps"]
                   if step["adapter"] == "quote.calculate"]
    assert calculated["result"]["value"] == "370.00"
    assert not any(step["adapter"] == "assignment.wait"
                   for step in assignment["steps"])
    assert len(open_unresolved_questions(lifecycle.get_task(run_id))) == 1


def test_advance_route_does_not_adopt_a_policy_forbidden_wait(
        route_env, tmp_path, monkeypatch):
    from core.employee_adaptation import propose_adaptation as real_propose
    from core.task_lifecycle import open_unresolved_questions

    monkeypatch.setenv("ATOM_ASSIGNMENT_ALLOW_INTERNAL_PATHS", "1")
    monkeypatch.setenv(
        "ATOM_ASSIGNMENT_INTERNAL_FIXTURE_ROOT", str(tmp_path))
    authority = _route_source_authority(tmp_path)

    def applied(step_id, data):
        step = new_step(
            step_id=step_id, title=step_id, operation_type="retrieve",
            adapter="document.read", inputs={}, effect="read_only")
        step.update(
            status="applied", operation_id=f"op-{step_id}",
            result={
                "data": data, "resource_id": step_id,
                "source_version": "v1",
                "coverage": {"complete": True, "known": True,
                             "truncated": False},
                "verification": {
                    "status": "verified", "resource_id": step_id,
                    "version": "v1"},
            })
        authority.bind(step, f"{step_id}.json")
        return step

    plan = new_assignment(
        objective="Reconcile the supplier invoice for PO-ROUTE-77",
        employee_id="owner-1", workspace_id="ws-1", tenant_id="tenant-1",
        teaching_snapshot=new_teaching_snapshot(revision="route-guard-1"),
        steps=[
            applied("purchase-order", {
                "po_id": "PO-ROUTE-77", "vendor_id": "V-9"}),
            applied("receiving", {
                "po_id": "PO-ROUTE-77", "received_quantity": "2"}),
            # Two accepted invoices make the role ambiguous, matching the
            # captured replay's trusted state: no missing role, no ready
            # operation, and only clarify/retain allowed.
            applied("invoice-a", {
                "invoice_id": "INV-ROUTE-A", "po_id": "PO-ROUTE-77",
                "quantity": "2", "unit_price": "10.00"}),
            applied("invoice-b", {
                "invoice_id": "INV-ROUTE-B", "po_id": "PO-ROUTE-77",
                "quantity": "2", "unit_price": "11.00"}),
        ],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[
            {"kind": "required_work_complete", "required": True},
            {"criterion_id": "employee_result:objective",
             "kind": "employee_result", "required": True,
             "verifier": "employee_result"},
        ])
    record = route_env["executor"].create_assignment(
        "conv-route-guard", plan["objective"], assignment=plan)
    run_id = record["run_id"]

    async def fake_pinned(_llm, *, response_model, **_kwargs):
        if response_model.__name__ == "AdaptationProposal":
            return response_model.model_validate({
                "decision": "replan",
                "reason": "await the missing invoice",
                "observation_ids": [],
                "work_request": {
                    "operation": "await_evidence",
                    "fact": "the supplier invoice for PO-ROUTE-77",
                    "subject": "purchase order PO-ROUTE-77",
                    "expected_from": "authorized procurement source",
                    "expected_answer_type": "text",
                    "blocks": "invoice reconciliation",
                    "blocks_operation": "invoice_reconciliation",
                },
            })
        return response_model.model_validate({
            "decision": "replan",
            "reason": "await the missing invoice",
            "fact": "the supplier invoice for PO-ROUTE-77",
            "subject": "purchase order PO-ROUTE-77",
            "expected_from": "authorized procurement source",
            "expected_answer_type": "text",
            "blocks_operation": "invoice_reconciliation",
        })

    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", fake_pinned)

    async def guarded_propose(
        context, observations, *, assignment, **kwargs,
    ):
        kwargs.pop("llm_service", None)
        return await real_propose(
            context, observations, assignment=assignment,
            llm_service=object(), **kwargs)

    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", guarded_propose)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/advance",
        json={"use_model": True, "deadline_seconds": 30})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body.get("rounds"), body
    round_record = body["rounds"][0]
    assert round_record["source"] == "deterministic", round_record
    assert round_record["failure_stage"] == "wait_choice_policy", round_record
    assert round_record["decision"] in ("clarify", "retain"), round_record
    assert any(
        "replan_not_allowed" in item
        for item in round_record["errors"]), round_record
    assert round_record["decision"] == "clarify", round_record

    internal = route_env["lifecycle"].get_assignment(run_id)
    steps = {step["step_id"]: step for step in internal["steps"]}
    assert "assignment.wait" not in {
        step.get("adapter") for step in internal["steps"]}
    assert steps["purchase-order"]["status"] == "applied"
    assert steps["purchase-order"]["result"]["data"]["po_id"] == (
        "PO-ROUTE-77")
    assert steps["receiving"]["status"] == "applied"
    assert internal["status"] != "waiting"
    questions = open_unresolved_questions(
        route_env["lifecycle"].get_task(run_id))
    assert questions, "the rejected wait must leave a targeted question"
    assert "invoice" in str(questions[0]).lower()


@pytest.mark.parametrize("concept", ["invoice_reconciliation", "invoice reconciliation"])
def test_source_addition_settles_missing_prerequisite_without_duplicates(
        route_env, tmp_path, monkeypatch, concept):
    from core.task_lifecycle import (
        add_unresolved_questions, open_unresolved_questions,
    )

    monkeypatch.setenv("ATOM_ASSIGNMENT_ALLOW_INTERNAL_PATHS", "1")
    monkeypatch.setenv(
        "ATOM_ASSIGNMENT_INTERNAL_FIXTURE_ROOT", str(tmp_path))
    authority = _route_source_authority(tmp_path)

    def applied(step_id, data):
        step = new_step(
            step_id=step_id, title=step_id, operation_type="retrieve",
            adapter="document.read", inputs={}, effect="read_only")
        step.update(
            status="applied", operation_id=f"op-{step_id}",
            result={
                "data": data, "resource_id": step_id,
                "source_version": "v1",
                "coverage": {"complete": True, "known": True,
                             "truncated": False},
                "verification": {
                    "status": "verified", "resource_id": step_id,
                    "version": "v1"},
            })
        authority.bind(step, f"{step_id}.json")
        return step

    plan = new_assignment(
        objective="Reconcile the supplier invoice for PO-7",
        employee_id="owner-1", workspace_id="ws-1", tenant_id="tenant-1",
        teaching_snapshot=new_teaching_snapshot(revision="source-settle-1"),
        steps=[
            applied("purchase-order", {
                "po_id": "PO-7", "vendor_id": "V-9"}),
            applied("receiving", {
                "po_id": "PO-7", "received_quantity": "2"}),
        ],
        authorized_actions=["retrieve", "calculate"])
    record = route_env["executor"].create_assignment(
        "conv-source-settle", plan["objective"], assignment=plan)
    run_id = record["run_id"]
    add_unresolved_questions(route_env["lifecycle"], run_id, [{
        "kind": "missing_evidence",
        "item": "invoice reconciliation",
        "question": "Which authorized source contains the invoice for PO-7?",
        "concept": concept,
        "next_action": "Authorize the invoice source.",
        "inputs": {"operation": "invoice_reconciliation",
                   "missing": ["invoice"]},
    }])
    invoice = tmp_path / "invoice.json"
    invoice.write_text(json.dumps({
        "invoice_id": "INV-7", "po_id": "PO-7", "quantity": "2",
        "unit_price": "120.00", "freight": "30.00", "currency": "USD"}))
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/sources",
        json={"source": {"kind": "document", "path": str(invoice)},
              "reason": "the user supplied the invoice"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["resolved_question_ids"]
    assert open_unresolved_questions(
        route_env["lifecycle"].get_task(run_id)) == []
    steps_before = len(
        route_env["lifecycle"].get_assignment(run_id)["steps"])

    duplicate = route_env["client"].post(
        f"/api/assignments/{run_id}/sources",
        json={"source": {"kind": "document", "path": str(invoice)},
              "reason": "same invoice again"})
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["status"] == "already_present"
    assert len(route_env["lifecycle"].get_assignment(
        run_id)["steps"]) == steps_before


def test_retained_authorized_scope_supports_later_evidence_reads(
        route_env, tmp_path, monkeypatch):
    from core.employee_adaptation import WorkAdaptationProposal
    from core.employee_work_requests import (
        InvoiceReconciliationRequest,
    )

    monkeypatch.setenv("ATOM_ASSIGNMENT_ALLOW_INTERNAL_PATHS", "1")
    monkeypatch.setenv("ATOM_ASSIGNMENT_INTERNAL_FIXTURE_ROOT", str(tmp_path))
    po = tmp_path / "purchase-order.json"
    po.write_text(json.dumps({
        "po_id": "PO-7", "vendor_id": "V-9", "quantity": "2",
        "unit_price": "120.00", "freight": "30.00", "currency": "USD"}))
    invoice = tmp_path / "invoice.json"
    invoice.write_text(json.dumps({
        "invoice_id": "INV-7", "po_id": "PO-7", "quantity": "2",
        "unit_price": "120.00", "freight": "30.00", "currency": "USD"}))
    receiving = tmp_path / "receiving.json"
    receiving.write_text(json.dumps({
        "po_id": "PO-7", "received_quantity": "2"}))
    source_paths = [str(receiving), str(po), str(invoice)]

    async def fake_work(context, **_kwargs):
        if context.get("stage") == "discovery":
            chosen = list(context["sources"][1:])
        else:
            chosen = [context["sources"][0]]
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "read the next authorized evidence",
                "evidence_reads": [{
                    "step_id": f"evidence-{index}",
                    "title": "Read authorized evidence",
                    "source_id": source["source_id"],
                } for index, source in enumerate(chosen, start=1)],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    async def fake_adaptation(context, observations, **_kwargs):
        assert context["work_request_schemas"]
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason="all authorized evidence is now read",
                observation_ids=[
                    item["observation_id"] for item in observations],
                work_request=InvoiceReconciliationRequest(
                    operation="invoice_reconciliation",
                    invoice_step_id="source-3",
                    purchase_order_step_id="source-2",
                    receiving_step_id="source-1",
                )).model_dump(),
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    # The context does not expose step IDs directly; the compiler derives them
    # in assignment order: receiving first, then PO and invoice from discovery.
    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", fake_work)
    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", fake_adaptation)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())

    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json={
            "objective": "Reconcile the invoice from authorized sources",
            "sources": [{"path": path} for path in source_paths],
            "authorized_actions": ["retrieve", "calculate"],
            "use_model": True,
        })
    assert response.status_code == 200, response.text
    body = response.json()
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    assert len(internal["sources"]) == 3
    steps = {step["step_id"]: step for step in internal["steps"]}
    assert [step["step_id"] for step in internal["steps"]] == [
        "source-1", "source-2", "source-3", "invoice-reconcile"]
    assert steps["source-2"]["adapter"] == "document.read"
    assert steps["source-3"]["adapter"] == "document.read"
    assert internal["status"] == "completed", internal["status"]
    assert next(
        step for step in internal["steps"]
        if step["adapter"] == "invoice.reconcile")["result"]["value"] == (
            "270.00")


def test_discovery_outside_scope_asks_one_actionable_question(
        route_env, tmp_path, monkeypatch):
    from core.task_lifecycle import open_unresolved_questions

    monkeypatch.setenv("ATOM_ASSIGNMENT_ALLOW_INTERNAL_PATHS", "1")
    monkeypatch.setenv("ATOM_ASSIGNMENT_INTERNAL_FIXTURE_ROOT", str(tmp_path))
    note = tmp_path / "commercial-notes.txt"
    note.write_text("No invoice, purchase order or receiving data is here.\n")

    async def fake_work(context, **_kwargs):
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "read the only authorized note",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the authorized note",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model", "technical_fallback": False,
            "errors": [],
        }

    async def fake_adaptation(context, observations, **_kwargs):
        from core.employee_adaptation import AdaptationProposal

        assert not context.get("work_request_schemas")
        return {
            "proposal": AdaptationProposal(
                decision="clarify",
                reason="the corrected invoice is outside the authorized scope",
                observation_ids=[
                    item["observation_id"] for item in observations],
                clarification={
                    "question": (
                        "Which authorized source contains the corrected "
                        "invoice for purchase order PO-7?"),
                    "concept": "invoice_reconciliation",
                    "unblocks": "invoice reconciliation",
                }).model_dump(),
            "source": "model", "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", fake_work)
    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", fake_adaptation)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())
    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json={
            "objective": "Reconcile the supplier invoice",
            "sources": [{"path": str(note)}],
            "authorized_actions": ["retrieve", "calculate"],
            "use_model": True,
        })
    assert response.status_code == 200, response.text
    body = response.json()
    questions = open_unresolved_questions(
        route_env["lifecycle"].get_task(body["run_id"]))
    assert questions
    assert questions[0]["kind"] == "missing_evidence"
    assert "invoice" in questions[0]["question"].lower()
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    assert [step["step_id"] for step in internal["steps"]] == ["source-1"]
    assert internal["steps"][0]["status"] == "applied"


def test_discovery_repeated_read_falls_back_to_unread_authorized_scope(
        route_env, tmp_path, monkeypatch):
    from core.employee_adaptation import WorkAdaptationProposal
    from core.employee_work_requests import InvoiceReconciliationRequest

    monkeypatch.setenv("ATOM_ASSIGNMENT_ALLOW_INTERNAL_PATHS", "1")
    monkeypatch.setenv("ATOM_ASSIGNMENT_INTERNAL_FIXTURE_ROOT", str(tmp_path))
    payloads = {
        "purchase-order.json": {
            "po_id": "PO-7", "vendor_id": "V-9", "quantity": "2",
            "unit_price": "120.00", "freight": "30.00", "currency": "USD"},
        "invoice.json": {
            "invoice_id": "INV-7", "po_id": "PO-7", "quantity": "2",
            "unit_price": "120.00", "freight": "30.00", "currency": "USD"},
        "receiving.json": {
            "po_id": "PO-7", "received_quantity": "2"},
    }
    for name, payload in payloads.items():
        (tmp_path / name).write_text(json.dumps(payload))
    order = ["receiving.json", "invoice.json", "purchase-order.json"]

    async def fake_work(context, **_kwargs):
        if context.get("stage") == "discovery":
            # The consumer contract exposes the already-authorized unread
            # handles explicitly; the fallback then reads them instead of
            # asking the user to upload them again.
            assert context["unread_sources"]
            assert context["unread_source_count"] == len(
                context["unread_sources"])
            assert all(
                source.get("read") is False
                for source in context["unread_sources"])
            chosen = [context["sources"][0]]
        else:
            chosen = [context["sources"][0]]
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "read the next authorized evidence",
                "evidence_reads": [{
                    "step_id": f"evidence-{index}",
                    "title": "Read authorized evidence",
                    "source_id": source["source_id"],
                } for index, source in enumerate(chosen, start=1)],
            },
            "source": "model", "technical_fallback": False,
            "errors": [],
        }

    async def fake_adaptation(context, observations, **_kwargs):
        assert context["work_request_schemas"]
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason="all authorized evidence is applied",
                observation_ids=[
                    item["observation_id"] for item in observations],
                work_request=InvoiceReconciliationRequest(
                    operation="invoice_reconciliation",
                    invoice_step_id="source-2",
                    purchase_order_step_id="source-3",
                    receiving_step_id="source-1")).model_dump(),
            "source": "model", "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", fake_work)
    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", fake_adaptation)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())
    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json={
            "objective": "Reconcile the supplier invoice from authorized scope",
            "sources": [
                {"path": str(tmp_path / name)} for name in order],
            "authorized_actions": ["retrieve", "calculate"],
            "use_model": True,
        })
    assert response.status_code == 200, response.text
    body = response.json()
    rounds = body.get("adaptive_rounds") or []
    assert any(
        round_item.get("repair") == "unread_scope"
        for round_item in rounds), rounds
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    steps = {step["step_id"]: step for step in internal["steps"]}
    assert steps["source-1"]["status"] == "applied"
    assert steps["source-2"]["status"] == "applied"
    assert steps["source-3"]["status"] == "applied"
    assert internal["status"] == "completed", internal["status"]
    assert next(
        step for step in internal["steps"]
        if step["adapter"] == "invoice.reconcile")["result"]["value"] == (
            "270.00")


def test_requested_document_compiles_after_verified_evidence_quote(
        route_env, tmp_path, monkeypatch):
    import docx

    from core.employee_adaptation import WorkAdaptationProposal
    from core.employee_work_requests import (
        MoneyTerm, QuoteCalculationRequest, QuoteColumns, TaxTerm,
    )

    _scotch_catalog(route_env, tmp_path, monkeypatch)

    async def fake_work(context, **_kwargs):
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "read the authorized price list",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the price list",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model", "technical_fallback": False, "errors": [],
        }

    async def fake_adaptation(context, observations, **_kwargs):
        assert context["work_request_schemas"]
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason="derive the quote from the accepted price rows",
                observation_ids=[
                    item["observation_id"] for item in observations],
                work_request=QuoteCalculationRequest(
                    operation="quote_calculation",
                    source_step_id="source-1",
                    columns=QuoteColumns(
                        item_id="Item Number",
                        description="Description",
                        quantity="Quantity",
                        unit_price="Unit Price",
                        currency="Currency"),
                    currency="USD",
                    freight=MoneyTerm(
                        value="20.00", authority_ref="freight"),
                    tax=TaxTerm(
                        basis="none", authority_ref="tax_basis"),
                )).model_dump(),
            "source": "model", "technical_fallback": False, "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", fake_work)
    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", fake_adaptation)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())
    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json={
            "objective": (
                "Prepare the customer quote document from the authorized "
                "price list"),
            "sources": [{
                "kind": "workbook",
                "dataset_name": "scotch_parts_price_list",
                "sheet": "US$ SCOTCH PARTS",
            }],
            "authorized_actions": ["retrieve", "calculate"],
            "teaching_terms": {
                "currency": "USD", "freight": "20.00",
                "tax_basis": "none"},
            "requested_output": "document",
            "use_model": True,
        })
    assert response.status_code == 200, response.text
    body = response.json()
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    assert internal["status"] == "completed", internal["status"]
    steps = {step["step_id"]: step for step in internal["steps"]}
    assert "requested-artifact" in steps, steps
    artifact_step = steps["requested-artifact"]
    assert artifact_step["status"] == "applied"
    assert artifact_step["depends_on"] == ["quote-total"]
    assert artifact_step["inputs"]["compose_from_results"] is True
    deliverable = internal["deliverables"][0]
    assert deliverable["kind"] == "document"
    assert deliverable["status"] == "applied"
    artifact_path = Path(deliverable["artifact_path"])
    assert artifact_path.is_file()
    text = "\n".join(
        paragraph.text for paragraph in docx.Document(
            str(artifact_path)).paragraphs)
    for table in docx.Document(str(artifact_path)).tables:
        for row in table.rows:
            text += "\n" + " | ".join(cell.text for cell in row.cells)
    assert "105.00" in text, text
    assert "scotch-parts.xlsx" in text, text
    criteria = (body.get("employee_job") or {}).get("criteria") or []
    assert any(
        item.get("kind") == "artifact_verified"
        and item.get("deliverable_id") == deliverable["deliverable_id"]
        for item in criteria), criteria


def test_requested_document_compiles_after_verified_invoice_reconciliation(
        route_env, tmp_path, monkeypatch):
    """The same compiler renders the requested output for procurement.

    The artifact must follow the verified reconciliation receipt and draw its
    content from that durable result, not from an explicit body supplied by
    the caller.
    """
    import docx

    from core.employee_adaptation import WorkAdaptationProposal
    from core.employee_work_requests import InvoiceReconciliationRequest

    monkeypatch.setenv("ATOM_ASSIGNMENT_ALLOW_INTERNAL_PATHS", "1")
    monkeypatch.setenv("ATOM_ASSIGNMENT_INTERNAL_FIXTURE_ROOT", str(tmp_path))
    po = tmp_path / "purchase-order.json"
    po.write_text(json.dumps({
        "po_id": "PO-7", "vendor_id": "V-9", "quantity": "2",
        "unit_price": "120.00", "freight": "30.00", "currency": "USD"}))
    invoice = tmp_path / "invoice.json"
    invoice.write_text(json.dumps({
        "invoice_id": "INV-7", "po_id": "PO-7", "quantity": "2",
        "unit_price": "120.00", "freight": "30.00", "currency": "USD"}))
    receiving = tmp_path / "receiving.json"
    receiving.write_text(json.dumps({
        "po_id": "PO-7", "received_quantity": "2"}))
    source_paths = [str(receiving), str(po), str(invoice)]

    async def fake_work(context, **_kwargs):
        if context.get("stage") == "discovery":
            chosen = list(context["sources"][0:])
        else:
            chosen = [context["sources"][0]]
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "read the authorized procurement evidence",
                "evidence_reads": [{
                    "step_id": f"evidence-{index}",
                    "title": "Read authorized evidence",
                    "source_id": source["source_id"],
                } for index, source in enumerate(chosen, start=1)],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    async def fake_adaptation(context, observations, **_kwargs):
        assert context["work_request_schemas"]
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason="reconcile the invoice then render the review",
                observation_ids=[
                    item["observation_id"] for item in observations],
                work_request=InvoiceReconciliationRequest(
                    operation="invoice_reconciliation",
                    invoice_step_id="source-3",
                    purchase_order_step_id="source-2",
                    receiving_step_id="source-1")).model_dump(),
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", fake_work)
    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", fake_adaptation)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())

    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json={
            "objective": "Reconcile the invoice and issue the review document",
            "sources": [{"path": path} for path in source_paths],
            "authorized_actions": ["retrieve", "calculate"],
            "requested_output": "document",
            "use_model": True,
        })
    assert response.status_code == 200, response.text
    body = response.json()
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    assert internal["status"] == "completed", internal["status"]
    steps = {step["step_id"]: step for step in internal["steps"]}
    artifact_step = steps["requested-artifact"]
    assert artifact_step["status"] == "applied"
    assert artifact_step["depends_on"] == ["invoice-reconcile"]
    assert artifact_step["inputs"]["compose_from_results"] is True
    assert steps["invoice-reconcile"]["result"]["value"] == "270.00"
    deliverable = internal["deliverables"][0]
    assert deliverable["status"] == "applied"
    artifact_path = Path(deliverable["artifact_path"])
    assert artifact_path.is_file()
    document = docx.Document(str(artifact_path))
    text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    for table in document.tables:
        for row in table.rows:
            text += "\n" + " | ".join(cell.text for cell in row.cells)
    assert "270.00" in text, text
    assert "purchase-order.json" in text, text
    assert "Invoice INV-7" in text, text
    assert "for purchase order PO-7" in text, text
    assert "quantity 2" in text, text
    assert "unit price 120.00" in text, text
    assert "freight 30.00" in text, text
    assert "total: 270.00" in text, text
    assert text.count("270.00") == 1, text
    criteria = (body.get("employee_job") or {}).get("criteria") or []
    assert any(
        item.get("kind") == "artifact_verified"
        and item.get("deliverable_id") == deliverable["deliverable_id"]
        for item in criteria), criteria


def test_invoice_reconciliation_compacts_long_identifiers_in_label():
    """The registered adapter keeps long identifiers and the calculation."""
    import core.assignment_invoice

    invoice_tail = "-invoice-end"
    po_tail = "-purchase-end"
    invoice_id = "INV-" + ("a" * 140) + invoice_tail
    po_id = "PO-" + ("b" * 140) + po_tail

    handler = default_adapter_registry.get("invoice.reconcile").handler
    result = asyncio.run(handler({
        "invoice": {
            "invoice_id": invoice_id,
            "po_id": po_id,
            "quantity": "2",
            "unit_price": "120.00",
            "freight": "30.00",
            "currency": "USD",
        },
        "purchase_order": {
            "po_id": po_id,
            "vendor_id": "V-9",
        },
        "receiving": {
            "po_id": po_id,
            "received_quantity": "2",
        },
    }, {}))

    label = result["result_label"]
    assert invoice_id not in label
    assert po_id not in label
    assert label.count("...") == 2
    assert invoice_id[:25] in label
    assert po_id[:25] in label
    assert invoice_tail in label
    assert po_tail in label
    assert "quantity 2" in label
    assert "unit price 120.00" in label
    assert "freight 30.00" in label
    assert "total" in label
    assert result["data"]["invoice_id"] == invoice_id
    assert result["data"]["po_id"] == po_id
    assert result["data"]["bill"]["invoice_id"] == invoice_id
    assert result["verification"]["resource_id"] == invoice_id


def test_no_suitable_reasoning_route_is_durable_and_business_safe(
        route_env, tmp_path, monkeypatch):
    note = tmp_path / "commercial-notes.txt"
    note.write_text("Approved commercial note: delivery within ten days.\n")

    async def proposal(context, **_kwargs):
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "read the authorized note",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the commercial note",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "deterministic",
            "technical_fallback": True,
            "errors": ["no configured model was eligible"],
            "routing": {
                "mode": "pinned",
                "requested_route": {
                    "provider": "local", "model": "weak-candidate"},
                "served_route": None,
                "resolved_model": None,
                "profile": {
                    "name": "employee_evidence_selection",
                    "version": "2026-11-04.1",
                },
                "error": {
                    "code": "no_suitable_configured_model",
                    "detail": "raw provider exception must not surface",
                },
            },
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", proposal)
    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json={
            "objective": "Prepare a delivery answer for the customer",
            "sources": [{"path": str(note), "kind": "document"}],
            "use_model": False,
        })
    assert response.status_code == 200, response.text
    body = response.json()
    run_id = body["run_id"]
    notice = body["employee_job"]["routing_notice"]
    assert notice["state"] == "configuration_required"
    assert notice["code"] == "no_suitable_configured_model"
    assert "settings" in notice["next_action"].lower()
    rendered = json.dumps(body)
    assert "raw provider exception" not in rendered
    assert "weak-candidate" not in json.dumps(notice)

    # The route outcome belongs to this assignment and survives a fresh read.
    detail = route_env["client"].get(
        f"/api/assignments/{run_id}").json()
    assert detail["employee_routing"]["error"]["code"] == (
        "no_suitable_configured_model")
    assert detail["employee_routing"]["requested_route"] == {
        "provider": "local", "model": "weak-candidate"}
    assert detail["employee_routing"]["served_route"] is None
    assert detail["employee_job"]["routing_notice"] == notice
    decisions = route_env["lifecycle"].runs.get_decisions(run_id)
    routes = [
        item for item in decisions if item.get("kind") == "employee_route"]
    assert routes and routes[-1]["stage"] == "employee_proposal"
    assert routes[-1]["error_code"] == "no_suitable_configured_model"
    assert routes[-1]["served_route"] is None
    assert route_env["lifecycle"].get_assignment(run_id)["status"] != (
        "cancelled")

    review = detail["model_review"]
    assert [item["state"] for item in review] == ["rejected"]
    assert review[0]["stage"] == "employee_proposal"
    assert review[0]["profile"] == "employee_evidence_selection"
    assert review[0]["version"] == "2026-11-04.1"
    assert review[0]["provider"] is None
    assert review[0]["model"] is None
    assert "raw provider exception" not in json.dumps(review)
    assert "weak-candidate" not in json.dumps(review)

    route_env["lifecycle"].runs.append_decision(run_id, {
        "kind": "employee_route",
        "stage": "employee_repair",
        "profile": {
            "name": "employee_evidence_selection",
            "version": "2026-11-04.2",
        },
        "attempt_id": "attempt-accepted",
        "routing_result_id": "generation-accepted",
        "accepted": True,
        "requested_route": {
            "provider": "local", "model": "weak-candidate"},
        "served_route": {
            "provider": "served-route-provider",
            "model": "served-route-model"},
        "response_identity": {
            "provider": "accepted-provider",
            "model": "accepted-model"},
    })
    detail = route_env["client"].get(
        f"/api/assignments/{run_id}").json()
    review = detail["model_review"]
    assert [item["state"] for item in review] == [
        "rejected", "reported"]
    assert [item["stage"] for item in review] == [
        "employee_proposal", "employee_repair"]
    assert review[-1] == {
        "stage": "employee_repair",
        "profile": "employee_evidence_selection",
        "version": "2026-11-04.2",
        "provider": "accepted-provider",
        "model": "accepted-model",
        "attempt_id": "attempt-accepted",
        "generation_id": "generation-accepted",
        "state": "reported",
    }
    assert "weak-candidate" not in json.dumps(review)
    assert "served-route-model" not in json.dumps(review)


@pytest.mark.parametrize("item, confirmed, expected, mailbox, restart", [
    ("SC-1", "10.00", "131.25", False, False),
    ("SC-1", "10.00", "131.25", False, True),
    ("SC-1", "10.00", "131.25", True, False),
    ("SC-1", "91.00", None, False, False),
    ("SC-01", "10.00", None, False, False),
    ("SC-1", "Supplier confirms USD 10.00 per unit", None, False, False),
])
def test_reviewed_quote_binds_confirmed_supplier_price(
        route_env, tmp_path, monkeypatch, request, item, confirmed, expected, mailbox, restart):
    import docx

    from core.employee_adaptation import WorkAdaptationProposal
    from core.employee_work_requests import (
        AwaitEvidenceRequest, MoneyTerm, QuoteCalculationRequest, TaxTerm,
    )

    _scotch_catalog(route_env, tmp_path, monkeypatch)
    supplier = "supplier@example.invalid" if mailbox else "named supplier contact"
    if mailbox:
        import asyncio
        from datetime import datetime, timedelta, timezone
        from core.connection_service import ConnectionService
        from core.models import UserConnection
        from core.workflow_event_source_enrollment import enroll_source
        from core.workflow_event_source_registration import read_delivery_registration

        # Reuse the repository's controlled Outlook transport in the assignment DB.
        _, _, args, _ = request.getfixturevalue("enrollment_world")
        lifecycle = route_env["lifecycle"]
        scope = lifecycle.runs
        factory = scope._sessions()
        user = route_env["current"]["user"]
        connection_id = "supplier-mailbox-connection"
        with factory() as db:
            db.add(UserConnection(
                id=connection_id, user_id=user.id, tenant_id=scope.tenant_id,
                workspace_id=scope.workspace_id, integration_id="outlook",
                connection_name="Supplier mailbox", status="active",
                credentials=ConnectionService()._encrypt({"access_token": "synthetic"}),
            ))
            db.commit()
        monkeypatch.setattr("core.connection_service.get_db_session", factory)
        enrollment = asyncio.run(enroll_source(**{
            **args, "actor_id": user.id, "connection_id": connection_id, "db_factory": factory,
        }))
        assert enrollment["status"] == "registered", enrollment
        document = read_delivery_registration(
            connection_id, enrollment["operation_id"], db_factory=factory)
        expires = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        monkeypatch.setattr("api.assignment_routes._employee_llm_for_scope", lambda *a: object())


    requests = [
        AwaitEvidenceRequest(
            operation="await_evidence",
            fact="supplier unit price", subject=item,
            expected_from=supplier, expected_answer_type="price",
            blocks="quote calculation", blocks_operation="quote_calculation",
        ),
        AwaitEvidenceRequest(
            operation="await_evidence",
            fact="supplier delivery lead time", subject=item,
            expected_from=supplier, expected_answer_type="lead_time",
            blocks="quote calculation", blocks_operation="quote_calculation",
        ),
        QuoteCalculationRequest(
            operation="quote_calculation", source_step_id="source-1",
            columns={
                "item_id": "Item Number", "description": "Description",
                "quantity": "Quantity", "unit_price": "Unit Price", "currency": "Currency",
            },
            currency="USD", freight=MoneyTerm(value="20.00", authority_ref="freight"),
            tax=TaxTerm(basis="none", authority_ref="tax_basis"),
        ),
    ]

    async def discovery(context, **kwargs):
        return {"proposal": {"proposal_kind": "evidence_read", "reason": "inspect authorized catalogue",
            "evidence_reads": [{"step_id": "catalogue", "title": "Read catalogue",
                                "source_id": context["sources"][0]["source_id"]}]},
            "source": "model", "technical_fallback": False, "errors": []}

    called = []
    async def adaptation(context, observations, *, assignment, **kwargs):
        waiting = [step for step in assignment["steps"] if step["adapter"] == "assignment.wait"]
        if any(step["status"] in {"waiting", "pending"} for step in waiting):
            return {"proposal": {"decision": "retain"}, "source": "model",
                    "technical_fallback": False, "errors": []}
        request = requests[len(waiting)]
        called.append(request.operation)
        return {"proposal": WorkAdaptationProposal(
            decision="replan", reason="advance only the authorized work",
            observation_ids=[row["observation_id"] for row in observations],
            work_request=request).model_dump(),
            "source": "model", "technical_fallback": False, "errors": []}

    monkeypatch.setattr("api.assignment_routes.propose_employee_work", discovery)
    monkeypatch.setattr("api.assignment_routes.propose_adaptation", adaptation)
    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *a, **k: object())

    client = route_env["client"]
    lifecycle = route_env["lifecycle"]
    start = client.post("/api/assignments/from-objective", json={
        "objective": "Quote the customer after confirmed supplier price and lead time",
        "sources": [{"kind": "workbook", "dataset_name": "scotch_parts_price_list",
                     "sheet": "US$ SCOTCH PARTS"}],
        "teaching_terms": {"currency": "USD", "freight": "20.00",
                           "tax_basis": "none", "gross_margin": "0.20"},
        "authorized_actions": ["retrieve", "calculate"], "use_model": True,
        "requested_output": "document",
        **({"idempotency_key": "verified-supplier-quote-test"} if mailbox else {}),
    })
    assert start.status_code == 200, start.text
    run_id = start.json()["run_id"]

    def active_wait():
        assignment = lifecycle.get_assignment(run_id)
        active = [step for step in assignment["steps"]
                  if step["adapter"] == "assignment.wait" and step["status"] == "waiting"]
        assert len(active) == 1
        return active[0]["inputs"]["correlation_id"]

    def bind_wait(correlation, answer_kind):
        step = next(step for step in lifecycle.get_assignment(run_id)["steps"]
                    if (step.get("waiting") or {}).get("correlation_id") == correlation)
        task_version = lifecycle.get_task(run_id)["task_version"]
        setup = client.post(
            f"/api/assignments/{run_id}/questions/{step['step_id']}/reply-source",
            json={
                "connection_id": connection_id, "registration_id": enrollment["operation_id"],
                "expected_sender": supplier, "answer_kind": answer_kind,
                "expires_at": expires, "expected_task_version": task_version,
            },
        )
        assert setup.status_code == 200
        return setup.json()["correlation_token"]

    def observe(token, message_id, answer, sender):
        from core.assignment_executor import _EVIDENCE_RECOVERY_WAKES
        from core.workflow_event_intake import admit_verified_observation
        from core.workflow_event_observation import store_observation
        from core.workflow_event_source_registration import claim_delivery_registration

        arguments = {
            "document": document, "event_type": "message.created",
            "provider_event_id": message_id,
            "guard": lambda db: claim_delivery_registration(db, document),
        }
        observation = store_observation(
            db_factory=factory, **arguments,
            payload={
                "subject": f"Re: Quote [atom-reply:{token}]",
                "from": {"emailAddress": {"address": sender}},
                "body": {"contentType": "text", "content": f"Answer: {answer}"},
            },
            occurred_at=mail_times.setdefault(message_id, datetime.now(timezone.utc)),
        )

        async def accept():
            with factory() as db:
                outputs = await admit_verified_observation(
                    db, observation=observation,
                    observation_arguments=arguments, session_factory=factory)
            pending = _EVIDENCE_RECOVERY_WAKES.get(run_id)
            if pending is not None:
                await pending
            return outputs[0]["status"]

        return asyncio.run(accept())

    mail_times = {}
    price_wait = active_wait()
    if mailbox:
        price_token = bind_wait(price_wait, "number")
        assert observe(price_token, "wrong-sender", confirmed, "peer@example.invalid") == "ignored"
        assert active_wait() == price_wait
        assert observe(price_token, "supplier-price", confirmed, supplier) == "assignment_reply_accepted"
        lead_wait = active_wait()
        assert lead_wait != price_wait
        lead_token = bind_wait(lead_wait, "text")
        assert observe(price_token, "supplier-price", confirmed, supplier) == "already_applied"
        assert active_wait() == lead_wait
        assert observe(lead_token, "supplier-lead", "7 business days", supplier) == "assignment_reply_accepted"
    else:
        price = {
            "response": confirmed, "source": "named supplier contact",
            "reply_id": "supplier-confirmed-price",
        }
        response = client.post(f"/api/assignments/{run_id}/responses/{price_wait}", json=price)
        assert response.status_code == 200, response.text
        if confirmed.startswith("Supplier"):
            assert response.json()["conflict"]
            assert active_wait() == price_wait
            assert called == ["await_evidence"]
            return
        lead_wait = active_wait()
        assert lead_wait != price_wait, response.json()

        replay = client.post(f"/api/assignments/{run_id}/responses/{price_wait}", json=price)
        assert replay.status_code == 200, replay.text
        assert replay.json()["status"] == "already_applied"
        assert active_wait() == lead_wait
        ambiguous_lead = client.post(f"/api/assignments/{run_id}/responses/{lead_wait}", json={
            "response": "7 days", "source": "named supplier contact",
            "reply_id": "supplier-ambiguous-lead",
        })
        assert ambiguous_lead.status_code == 200, ambiguous_lead.text
        assert ambiguous_lead.json()["conflict"]
        assert active_wait() == lead_wait
        lead_reply = {
            "response": "7 business days", "source": "named supplier contact",
            "reply_id": "supplier-confirmed-lead",
        }
        if restart:
            import os
            from tests.test_task_wait_process_recovery import _spawn

            before = lifecycle.get_assignment(run_id)
            price_step, = (
                step for step in before["steps"]
                if (step.get("external_response") or {}).get("correlation_id") == price_wait
            )
            saved_price = price_step["external_response"]
            (tmp_path / "supplier-quote-resume.json").write_text(json.dumps({
                "correlation_id": lead_wait, "reply": lead_reply,
                "request": requests[-1].model_dump(mode="json"),
            }))
            child, report, _ = _spawn(tmp_path, "quote-lead-reply", run_id=run_id)
            assert child.returncode == 0, child.stderr
            assert report["pid"] != os.getpid()
            assert report["status_code"] == 200, report
            assert report["adaptation_calls"] == ["quote_calculation"], report
        else:
            lead = client.post(f"/api/assignments/{run_id}/responses/{lead_wait}", json=lead_reply)
            assert lead.status_code == 200, lead.text
    final = lifecycle.get_assignment(run_id)
    quote = next((step for step in final["steps"] if step["adapter"] == "quote.calculate"), None)
    assert called == ["await_evidence", "await_evidence"] + ([] if restart else ["quote_calculation"])
    assert quote is not None
    if expected is None:
        assert quote["status"] == "waiting"
        assert quote["result"] is None
        assert final["status"] != "completed"
        assert all(item["status"] != "applied" for item in final["deliverables"])
    else:
        assert final["status"] == "completed"
        assert quote["result"]["value"] == expected
        receipts = quote["result"]["calculation_receipt"]["confirmed_supplier_prices"]
        receipt, = receipts
        if mailbox:
            assert receipt["reply_id"].startswith("provider-observation:")
        else:
            assert receipt["reply_id"] == "supplier-confirmed-price"
        assert receipt["correlation_id"] == price_wait
        assert receipt["item_id"] == item
        assert receipt["material_sha256"]
        if restart:
            assert receipt["material_sha256"] == saved_price["material_sha256"]
            assert receipt["reply_id"] == saved_price["reply_id"]
        lead_receipt, = quote["result"]["calculation_receipt"][
            "confirmed_supplier_lead_times"]
        assert lead_receipt["correlation_id"] == lead_wait
        assert lead_receipt["lead_time"] == "7 business days"
        deliverable, = final["deliverables"]
        quote_document = docx.Document(deliverable["artifact_path"])
        contents = "\n".join(paragraph.text for paragraph in quote_document.paragraphs)
        assert "Lead time for SC-1: 7 business days" in contents
        assert "131.25 USD" in contents
        assert "landed_cost" not in contents
        assert "supplier-confirmed-lead" not in contents

        # A sender can miss the acknowledgement after the quote is durable.
        # Retrying that last reply must leave the same document and receipt.
        artifact = Path(deliverable["artifact_path"])
        original_bytes = artifact.read_bytes()
        if mailbox:
            assert observe(lead_token, "supplier-lead", "7 business days", supplier) == "already_applied"
        else:
            replay = client.post(
                f"/api/assignments/{run_id}/responses/{lead_wait}", json=lead_reply)
            assert replay.status_code == 200, replay.text
            assert replay.json()["status"] == "already_applied"
        reloaded = lifecycle.get_assignment(run_id)
        assert reloaded["status"] == "completed"
        assert reloaded["deliverables"] == [deliverable]
        replayed_quote, = (
            step for step in reloaded["steps"] if step["adapter"] == "quote.calculate")
        assert replayed_quote["result"] == quote["result"]
        assert artifact.read_bytes() == original_bytes
        assert called == ["await_evidence", "await_evidence"] + ([] if restart else ["quote_calculation"])


def test_external_reply_returns_status_after_adaptive_round(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from api import assignment_routes as routes

    before = {"run_id": "original", "assignment": {"status": "blocked"}}
    after = {"run_id": "original", "assignment": {"status": "waiting"}}
    rounds = [{"execution_status": "waiting"}]

    async def resume(_):
        return before

    async def advance(*args, **kwargs):
        return rounds

    executor = SimpleNamespace(
        record_external_response=lambda *args, **kwargs: {"status": "resumed"},
        lifecycle=SimpleNamespace(get_task=lambda _: {"assignment": after["assignment"]}),
        resume=resume,
        status=lambda _: after,
    )
    monkeypatch.setattr(routes, "_scoped_run", lambda *args: {})
    monkeypatch.setattr(routes, "_executor", lambda _: executor)
    monkeypatch.setattr(routes, "_answer_model_enabled", lambda _: True)
    monkeypatch.setattr(routes, "_employee_llm", lambda *args: None)
    monkeypatch.setattr(routes, "_advance_employee_work", advance)
    result = asyncio.run(routes.record_assignment_response(
        "original", "response-scope",
        routes.AssignmentExternalResponse(response="Confirmed"),
        current_user=SimpleNamespace(id="owner"), db=None,
    ))
    assert result == {**after, "adaptive_rounds": rounds}


@pytest.mark.parametrize("model_available", [True, False])
@pytest.mark.parametrize("value,expected", [("11.40", "120.50"), ("0", "106.25")])
def test_quote_waits_for_owner_freight_and_resumes_original(
        route_env, tmp_path, monkeypatch, value, expected, model_available):
    from core.task_lifecycle import open_unresolved_questions

    _scotch_catalog(route_env, tmp_path, monkeypatch)
    agent_id = _commercial_terms_agent(route_env)
    _journal_commercial_terms(route_env, agent_id, {
        "currency": {"value": "USD"},
        "tax_basis": {"value": "none"},
        "gross_margin": {"value": "0.20"},
    }, context={"customer": "Acme"})
    calls = []
    wire_models = []
    transport_available = model_available

    async def discovery(context, **kwargs):
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the authorized price list.",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the price list",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    async def compact(_llm, *, response_model, **kwargs):
        calls.append(1)
        wire_models.append(response_model.__name__)
        return response_model.model_validate({
            "decision": "replan",
            "work_request": {
                "operation": "quote_calculation",
                "source_step_id": "source-1",
                "item_id": "Item Number",
                "quantity": "Quantity",
                "unit_price": "Unit Price",
                "currency": "USD",
                "freight_ref": "freight",
                "tax_basis": "none",
            },
        })

    from api import assignment_routes as routes

    original_adaptation = routes.propose_adaptation

    async def adapt(*args, **kwargs):
        if transport_available:
            return await original_adaptation(*args, **kwargs)
        calls.append("unavailable")
        return {
            "proposal": {"decision": "retain"},
            "source": "deterministic",
            "technical_fallback": True,
            "errors": ["provider unavailable"],
        }

    monkeypatch.setattr(routes, "propose_adaptation", adapt)
    monkeypatch.setenv("ATOM_EMPLOYEE_PROVIDER_MODEL", "ollama:fixture")
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", discovery)
    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *_: object())
    monkeypatch.setattr("core.llm.pinned_planning.pinned_structured_call", compact)
    client = route_env["client"]
    lifecycle = route_env["lifecycle"]
    started = client.post("/api/assignments/from-objective", json={
        "objective": "Quote the reviewed customer request",
        "agent_id": agent_id,
        "sources": [{
            "kind": "workbook",
            "dataset_name": "scotch_parts_price_list",
            "sheet": "US$ SCOTCH PARTS",
        }],
        "task_context": {"customer": "Acme"},
        "authorized_actions": ["retrieve", "calculate"],
        "use_model": True,
    })
    assert started.status_code == 200, started.text
    run_id = started.json()["run_id"]
    waiting = lifecycle.get_task(run_id)
    original = waiting["assignment"]["assignment_id"]
    question, = open_unresolved_questions(waiting)
    assert question["concept"] == "quote_freight"
    assert waiting["assignment"]["status"] == "blocked"
    assert waiting["assignment"]["budget"]["idle_open"]["reason"] == (
        "waiting for an information answer")
    assert not any(s["adapter"] == "quote.calculate"
                   for s in waiting["assignment"]["steps"])
    calls_while_waiting = len(calls)
    assert calls_while_waiting == 0

    url = f"/api/assignments/{run_id}/gaps/{question['question_id']}/resolve"
    answer = {"resolution": f"{value} USD"}
    invalid = client.post(url, json={"resolution": "about eleven dollars"})
    assert invalid.status_code == 409, invalid.text
    wrong_currency = client.post(url, json={"resolution": f"{value} EUR"})
    assert wrong_currency.status_code == 409, wrong_currency.text
    with monkeypatch.context() as scoped:
        scoped.setitem(route_env["current"], "user", route_env["users"]["member"])
        peer = client.post(url, json=answer)
        assert peer.status_code == 404, peer.text
    assert len(calls) == calls_while_waiting
    assert open_unresolved_questions(lifecycle.get_task(run_id)) == [question]

    transport_available = True
    wire_models.clear()
    accepted = client.post(url, json=answer)
    assert accepted.status_code == 200, accepted.text
    assert wire_models[0] == "CompactEmployeeWorkProposal"
    record = lifecycle.get_task(run_id)
    assert open_unresolved_questions(record) == []
    completed = record["assignment"]
    assert completed["assignment_id"] == original
    assert completed["status"] == "completed"
    quote, = [step for step in completed["steps"] if step["adapter"] == "quote.calculate"]
    assert quote["result"]["value"] == expected
    freight = quote["inputs"]["term_receipt"]["freight"]
    assert freight["source"] == "fact"
    assert freight["source_refs"][0]["id"] == question["question_id"]
    calls_after_answer = len(calls)
    assert calls_after_answer > calls_while_waiting
    replay = client.post(url, json=answer)
    assert replay.status_code == 200 and replay.json()["status"] == "already_resolved"
    assert client.post(url, json={"resolution": "12.00 USD"}).status_code == 409
    assert len(calls) == calls_after_answer
    assert lifecycle.get_assignment(run_id) == completed


@pytest.mark.parametrize(
    "actor_scope, run_scope, requester_id, started_from, allowed",
    [
        ((None, None), ("default", "default"), "lead-1",
         "employee_objective", True),
        ((None, None), ("ws-2", "default"), "lead-1",
         "employee_objective", False),
        ((None, None), ("default", "tenant-2"), "lead-1",
         "employee_objective", False),
        ((None, None), ("ws-2", "tenant-2"), "lead-1",
         "employee_objective", False),
        (("ws-2", "tenant-2"), ("default", "default"), "lead-1",
         "employee_objective", False),
        ((None, None), ("default", "default"), "lead-2",
         "employee_objective", False),
        ((None, None), ("default", "default"), "lead-1", "chat", False),
    ],
    ids=[
        "null-scope-default-owner",
        "other-run-workspace",
        "other-run-tenant",
        "other-run-scope",
        "other-actor-scope",
        "other-requester",
        "non-employee-launch",
    ],
)
def test_quote_freight_gap_scope_uses_default_for_null_actor_scope(
        monkeypatch, actor_scope, run_scope, requester_id, started_from,
        allowed):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from api import assignment_routes as routes
    import core.audit_access as audit_access

    actor = SimpleNamespace(
        id="lead-1", workspace_id=actor_scope[0], tenant_id=actor_scope[1])
    run = {
        "workspace_id": run_scope[0],
        "tenant_id": run_scope[1],
        "created_by": actor.id,
    }
    record = {
        "task_revision": {"unresolved": [{
            "question_id": "freight-gap",
            "status": "open",
            "inputs": {"answer_contract": "quote_freight_amount_v1"},
        }]},
        "assignment": {"provenance": {
            "started_from": started_from,
            "requester_id": requester_id,
        }},
    }
    resolve_calls = []

    def resolve_gap(*args, **kwargs):
        resolve_calls.append((args, kwargs))
        return {"status": "probe_passed"}

    executor = SimpleNamespace(
        lifecycle=SimpleNamespace(get_task=lambda _run_id: record),
        resolve_gap=resolve_gap,
        status=lambda _run_id: {"assignment": {"status": "waiting"},
                                "open_gaps": []},
    )
    monkeypatch.setattr(
        audit_access, "authoritative_actor", lambda _db, _user: actor)
    monkeypatch.setattr(routes, "_scoped_run", lambda *_args: run)
    monkeypatch.setattr(routes, "_executor", lambda *_args: executor)
    current_user = SimpleNamespace(
        id=actor.id, workspace_id=None, tenant_id=None)

    async def resolve():
        return await routes.resolve_assignment_gap(
            "run-default-scope", "freight-gap",
            routes.AssignmentGapResolution(resolution="2.00 USD"),
            current_user=current_user, db=None)

    if allowed:
        assert _run(resolve()) == {"status": "probe_passed"}
        assert len(resolve_calls) == 1
    else:
        with pytest.raises(HTTPException) as denied:
            _run(resolve())
        assert denied.value.status_code == 404
        assert denied.value.detail == "Gap not found"
        assert resolve_calls == []


def test_plain_quote_item_gap_uses_standard_resolution(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from api import assignment_routes as routes

    actor = SimpleNamespace(id="requester")
    record = {"task_revision": {"unresolved": [{
        "question_id": "item-gap",
        "concept": "quote_item",
        "status": "open",
        "inputs": {},
    }]}}
    resolve_gap = Mock(return_value={"status": "probe_passed"})
    executor = SimpleNamespace(
        lifecycle=SimpleNamespace(get_task=lambda _run_id: record),
        resolve_gap=resolve_gap,
    )
    monkeypatch.setattr(routes, "_scoped_run", lambda *_args: {})
    monkeypatch.setattr(routes, "_executor", lambda *_args: executor)

    response = _run(routes.resolve_assignment_gap(
        "run-1", "item-gap",
        routes.AssignmentGapResolution(resolution="Use the hourly visit"),
        current_user=actor, db=None,
    ))

    assert response == {"status": "probe_passed"}
    resolve_gap.assert_called_once_with(
        "run-1", "item-gap", resolution="Use the hourly visit",
        resolved_by=actor.id, evidence="", current_source=None,
    )


@pytest.mark.parametrize(
    "requested_ids, expect_verified_read, expect_completed_quote",
    [
        (["SC-1"], True, True),
        (["SC-2"], False, False),
        (["SC-1", "SC-3"], None, False),
    ],
    ids=["valid-target", "invalid-marker", "missing-requested-id"],
)
def test_quote_item_column_filters_unrelated_invalid_marker_row(
        route_env, tmp_path, monkeypatch, requested_ids,
        expect_verified_read, expect_completed_quote):
    from core.employee_adaptation import WorkAdaptationProposal
    from core.employee_work_requests import (
        MoneyTerm, QuoteCalculationRequest, TaxTerm,
    )

    _scoped_quote_catalog(route_env, tmp_path, monkeypatch)

    async def discovery(context, **kwargs):
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the single authorized scoped price source.",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the scoped price list",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model", "technical_fallback": False, "errors": [],
        }

    async def adaptation(context, observations, *, assignment, **kwargs):
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason="calculate the exact accepted quote lines",
                observation_ids=[
                    item["observation_id"] for item in observations],
                work_request=QuoteCalculationRequest(
                    operation="quote_calculation",
                    mode="catalog",
                    source_step_id="source-1",
                    price_lookup={
                        "item_column": "Item Number",
                        "price_column": "Unit Price",
                        "currency_column": "Currency",
                    },
                    currency="USD",
                    freight=MoneyTerm(value="20.00", authority_ref="freight"),
                    tax=TaxTerm(basis="none", authority_ref="tax_basis"),
                )).model_dump(),
            "source": "model", "technical_fallback": False, "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", discovery)
    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", adaptation)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())
    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json={
            "objective": "Quote the reviewed customer request",
            "sources": [{
                "kind": "workbook",
                "dataset_name": "scoped_quote_parts",
                "sheet": "Scoped Parts",
            }],
            "teaching_terms": {
                "currency": "USD", "freight": "20.00",
                "tax_basis": "none",
            },
            "authorized_actions": ["retrieve", "calculate"],
            "use_model": True,
            "quote_lines": [{
                "item_id": item_id, "quantity": "2", "unit": "each",
                "price_basis": "contract", "pack_size": 1,
                "currency": "USD",
            } for item_id in requested_ids],
            "quote_item_column": "Item Number",
        })
    assert response.status_code == 200, response.text
    assignment = route_env["lifecycle"].get_assignment(
        response.json()["run_id"])
    assert assignment["provenance"]["quote_item_column"] == "Item Number"
    source_step = next(
        step for step in assignment["steps"]
        if step["adapter"] == "dataset.read")
    assert source_step["inputs"]["filters"] == [{
        "column": "Item Number",
        "operator": "in",
        "value": requested_ids,
    }]
    verification = (
        (source_step.get("result") or {}).get("verification") or {})
    if expect_verified_read is True:
        assert verification.get("status") == "verified", source_step
    elif expect_verified_read is False:
        assert verification.get("status") != "verified", source_step
    calculations = [
        step for step in assignment["steps"]
        if step["adapter"] == "quote.calculate"]
    if expect_completed_quote:
        assert assignment["status"] == "completed", assignment
        assert [row["Item Number"]
                for row in source_step["result"]["rows"]] == ["SC-1"]
        calculation, = calculations
        assert calculation["status"] == "applied"
        assert calculation["result"]["value"] == "40.00"
    else:
        assert assignment["status"] != "completed", assignment
        assert all(
            step["status"] != "applied" for step in calculations)
        assert all(
            not step.get("result")
            or step["result"].get("value") is None
            for step in calculations)


def test_catalog_quote_missing_tax_persists_actionable_clarification(
        route_env, tmp_path, monkeypatch):
    from core.task_lifecycle import open_unresolved_questions

    _scotch_catalog(route_env, tmp_path, monkeypatch)
    agent_id = _commercial_terms_agent(route_env)
    _journal_commercial_terms(route_env, agent_id, {
        "currency": {"value": "USD"},
        "freight": {"value": "20.00", "currency": "USD"},
    }, context={"customer": "Acme"})

    async def discovery(context, **kwargs):
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the authorized price list.",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the price list",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model", "technical_fallback": False, "errors": [],
        }

    async def compact(_llm, *, response_model, **kwargs):
        return response_model.model_validate({
            "decision": "replan",
            "work_request": {
                "operation": "quote_calculation",
                "source_step_id": "source-1",
                "item_id": "Item Number",
                "unit_price": "Unit Price",
                "currency": "Currency",
                "freight_ref": "freight",
                "tax_basis": "none",
            },
        })

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", discovery)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm", lambda *_args, **_kwargs: object())
    monkeypatch.setenv("ATOM_EMPLOYEE_PROVIDER_MODEL", "ollama:fixture")
    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", compact)
    client = route_env["client"]
    lifecycle = route_env["lifecycle"]
    response = client.post("/api/assignments/from-objective", json={
        "objective": "Quote the reviewed customer request",
        "agent_id": agent_id,
        "sources": [{
            "kind": "workbook",
            "dataset_name": "scotch_parts_price_list",
            "sheet": "US$ SCOTCH PARTS",
        }],
        "task_context": {"customer": "Acme"},
        "authorized_actions": ["retrieve", "calculate"],
        "use_model": True,
        "quote_lines": [{
            "item_id": "SC-1", "quantity": "2", "unit": "each",
            "price_basis": "contract", "pack_size": 1, "currency": "USD",
        }],
    })
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    waiting = lifecycle.get_task(run_id)
    question, = open_unresolved_questions(waiting)
    assert question["concept"] == "quote_tax"
    assert "Quote before tax" in question["question"]
    assert "Quote before tax" in question["next_action"]
    assert "teaching terms" in question["next_action"]
    assert "checkbox" in question["next_action"]
    assert "Catalog" in question["next_action"]
    assert ";" not in question["question"]
    assert ";" not in question["next_action"]
    assert question["inputs"].get("requires_authorized_tax_terms") is True
    assert "quote_tax_basis_v1" not in str(question.get("inputs"))
    assignment = waiting["assignment"]
    assert assignment["status"] == "blocked"
    assert "tax_basis" not in assignment["teaching_snapshot"]["terms"]
    assert not any(
        str(fact.get("fact_id") or "") in ("tax_basis", "tax_rate", "tax_amount")
        for fact in assignment.get("facts") or [])
    assert not any(
        step.get("adapter") == "quote.calculate"
        for step in assignment.get("steps") or [])
    before_terms = copy.deepcopy(assignment["teaching_snapshot"]["terms"])
    before_facts = copy.deepcopy(assignment.get("facts") or [])
    before_question_id = question["question_id"]

    advanced = client.post(
        f"/api/assignments/{run_id}/advance",
        json={"use_model": False, "max_adaptations": 1,
              "deadline_seconds": 10})
    assert advanced.status_code == 200, advanced.text
    assert [item["question_id"] for item in open_unresolved_questions(
        lifecycle.get_task(run_id))] == [before_question_id]

    url = f"/api/assignments/{run_id}/gaps/{before_question_id}/resolve"
    refused = client.post(url, json={"resolution": "none"})
    assert refused.status_code == 409, refused.text
    assert "Quote before tax" in refused.text
    assert "teaching terms" in refused.text
    record = lifecycle.get_task(run_id)
    assert [item["question_id"] for item in open_unresolved_questions(
        record)] == [before_question_id]
    after = record["assignment"]
    assert after["teaching_snapshot"]["terms"] == before_terms
    assert (after.get("facts") or []) == before_facts
    assert not any(
        step.get("adapter") == "quote.calculate"
        for step in after.get("steps") or [])


def test_quote_tax_question_requires_authorized_terms_not_generic_contract():
    from api.assignment_routes import _quote_tax_question

    question = _quote_tax_question()
    assert question["kind"] == "business_decision"
    assert question["concept"] == "quote_tax"
    assert "Quote before tax" in question["next_action"]
    assert "teaching terms" in question["next_action"]
    assert question["inputs"] == {
        "operation": "quote_calculation",
        "missing": ["tax_basis"],
        "requires_authorized_tax_terms": True,
    }


@pytest.mark.parametrize("peer_change", [False, True])
def test_route_marker_does_not_invalidate_next_evidence_read(
        route_env, tmp_path, monkeypatch, peer_change):
    from api import assignment_routes as routes

    paths = [tmp_path / name for name in ("first.json", "second.json")]
    for path in paths:
        path.write_text(json.dumps({"name": path.stem}))
    calls = []

    async def select_evidence(context, **kwargs):
        source = next(item for item in context["sources"] if not item.get("read"))
        calls.append(source["source_id"])
        return {"proposal": {"proposal_kind": "evidence_read",
            "reason": "Read the next authorized source.",
            "evidence_reads": [{"step_id": "evidence-next", "title": "Read source",
                                "source_id": source["source_id"]}]},
            "source": "model", "errors": []}

    def resolve(executor, run_id, record, llm):
        decision = {"route_state": "supervised", "agent_id": agent_id}
        routes._record_route_marker(executor, run_id, decision)
        if peer_change:
            def revise_task(_, current):
                return {**current, "objective": "An intervening edit"}, True

            executor.lifecycle.mutate_assignment(run_id, revise_task)
        return {"decision": decision, "pin": None}

    agent_id = _commercial_terms_agent(route_env)
    monkeypatch.setattr(routes, "propose_employee_work", select_evidence)
    monkeypatch.setattr(routes, "_employee_llm", lambda *args, **kwargs: object())
    monkeypatch.setattr(routes, "_resolve_assignment_graduation_route", resolve)
    response = route_env["client"].post("/api/assignments/from-objective", json={
        "objective": "Read both authorized current procurement records",
        "agent_id": agent_id,
        "sources": [{"kind": "document", "path": str(path)} for path in paths],
        "authorized_actions": ["retrieve"], "use_model": True,
    })
    assert response.status_code == 200, response.text
    plan = route_env["lifecycle"].get_assignment(response.json()["run_id"])
    assert plan["repeat_task_route"]["route_state"] == "supervised"
    applied_reads = [step for step in plan["steps"]
                     if step["adapter"] == "document.read" and step["status"] == "applied"]
    expected_reads = 1 if peer_change else 2
    assert len(applied_reads) == expected_reads
    assert len(calls) == expected_reads


def _make_search_entry(
        entry_id, *, file_name, entity_name="Sheet", dataset_name=None,
        workspace_id="ws-1", ingested_at=None, source_document_id=None):
    return DatasetEntry(
        id=entry_id,
        workspace_id=workspace_id,
        tenant_id="tenant-1",
        created_by="lead-1",
        source_kind="file",
        source="upload",
        external_id=f"ext-{entry_id}",
        file_name=file_name,
        source_document_id=source_document_id,
        content_hash=f"hash-{entry_id}",
        entity_name=entity_name,
        dataset_name=dataset_name or f"dataset_{entry_id}",
        parquet_path=f"/tmp/{entry_id}.parquet",
        row_count=1,
        column_count=1,
        columns_json=[],
        ingested_at=ingested_at or datetime.now(),
        status="active",
    )


def _make_search_document(
        document_id, file_name, *, workspace_id="ws-1", freshness="fresh",
        minutes=0):
    return IngestedDocument(
        id=document_id,
        workspace_id=workspace_id,
        tenant_id="tenant-1",
        file_name=file_name,
        file_path=f"/tmp/{document_id}",
        file_type="xlsx",
        integration_id="upload",
        external_id=f"upload-{document_id}",
        source_content_hash=f"doc-hash-{document_id}",
        freshness_status=freshness,
        ingested_at=datetime.now() + timedelta(minutes=minutes),
    )


def test_picker_explicit_search_finds_relevant_sheet_older_than_500(route_env):
    db = route_env["db"]
    now = datetime.now()
    db.add(_make_search_entry(
        "older-beyond-500",
        file_name="Quarterly OLDER report.xlsx",
        entity_name="Older report",
        dataset_name="quarterly_older",
        ingested_at=now - timedelta(days=2),
    ))
    db.add_all([
        _make_search_entry(
            f"newer-{index}",
            file_name=f"newer notes {index}.xlsx",
            entity_name="Notes",
            dataset_name=f"newer_notes_{index}",
            ingested_at=now + timedelta(seconds=index),
        )
        for index in range(505)
    ])
    db.commit()

    response = route_env["client"].get(
        "/api/assignments/sources", params={"query": "older", "limit": 10})
    assert response.status_code == 200, response.text
    assert [item["file_name"] for item in response.json()] == [
        "Quarterly OLDER report.xlsx"]


def test_picker_explicit_search_matches_japanese_without_unrelated_results(
        route_env):
    db = route_env["db"]
    now = datetime.now()
    db.add(_make_search_entry(
        "japanese-match",
        file_name="売上報告.xlsx",
        entity_name="売上",
        dataset_name="売上データ",
        ingested_at=now - timedelta(minutes=5),
    ))
    db.add_all([
        _make_search_entry(
            f"japanese-unrelated-{index}",
            file_name=f"misc notes {index}.xlsx",
            entity_name="Notes",
            dataset_name=f"misc_{index}",
            ingested_at=now + timedelta(seconds=index),
        )
        for index in range(3)
    ])
    db.commit()

    response = route_env["client"].get(
        "/api/assignments/sources", params={"query": "売上", "limit": 10})
    assert response.status_code == 200, response.text
    assert [item["file_name"] for item in response.json()] == [
        "売上報告.xlsx"]

    punctuation_response = route_env["client"].get(
        "/api/assignments/sources", params={"query": "!!!", "limit": 10})
    assert punctuation_response.status_code == 200, punctuation_response.text
    assert punctuation_response.json() == []


def test_picker_explicit_search_excludes_stale_source_and_other_workspace(
        route_env):
    db = route_env["db"]
    now = datetime.now()
    db.add_all([
        _make_search_document(
            "stale-doc", "revoked stale.xlsx", freshness="stale", minutes=-30),
        _make_search_document(
            "live-doc", "revoked live.xlsx", minutes=-10),
        _make_search_document(
            "other-workspace-doc", "revoked other.xlsx",
            workspace_id="ws-2", minutes=-5),
    ])
    db.add_all([
        _make_search_entry(
            "stale-entry",
            file_name="revoked stale.xlsx",
            entity_name="Stale",
            dataset_name="revoked_stale",
            source_document_id="stale-doc",
            ingested_at=now - timedelta(minutes=30),
        ),
        _make_search_entry(
            "other-workspace-entry",
            file_name="revoked other.xlsx",
            entity_name="Other",
            dataset_name="revoked_other",
            workspace_id="ws-2",
            source_document_id="other-workspace-doc",
            ingested_at=now - timedelta(minutes=5),
        ),
        _make_search_entry(
            "live-entry",
            file_name="revoked live.xlsx",
            entity_name="Live",
            dataset_name="revoked_live",
            source_document_id="live-doc",
            ingested_at=now - timedelta(minutes=10),
        ),
    ])
    db.commit()

    response = route_env["client"].get(
        "/api/assignments/sources", params={"query": "revoked", "limit": 10})
    assert response.status_code == 200, response.text
    file_names = [item["file_name"] for item in response.json()]
    assert "revoked live.xlsx" in file_names
    assert "revoked stale.xlsx" not in file_names
    assert "revoked other.xlsx" not in file_names


def test_picker_explicit_search_prefers_exact_sheet_or_filename(route_env):
    db = route_env["db"]
    now = datetime.now()
    db.add_all([
        _make_search_entry(
            "exact-file",
            file_name="budget.xlsx",
            entity_name="Data",
            dataset_name="budget_exact_file",
            ingested_at=now - timedelta(minutes=10),
        ),
        _make_search_entry(
            "exact-sheet",
            file_name="sheet export.xlsx",
            entity_name="budget",
            dataset_name="budget_exact_sheet",
            ingested_at=now - timedelta(minutes=5),
        ),
        _make_search_entry(
            "partial",
            file_name="budget report.xlsx",
            entity_name="Data",
            dataset_name="budget_partial",
            ingested_at=now,
        ),
    ])
    db.commit()

    response = route_env["client"].get(
        "/api/assignments/sources", params={"query": "budget", "limit": 10})
    assert response.status_code == 200, response.text
    file_names = [item["file_name"] for item in response.json()]
    assert set(file_names[:2]) == {"sheet export.xlsx", "budget.xlsx"}
    assert file_names[2] == "budget report.xlsx"


def test_picker_blank_query_keeps_newest_first_order(route_env):
    db = route_env["db"]
    now = datetime.now()
    db.add_all([
        _make_search_entry(
            "blank-oldest",
            file_name="oldest.xlsx",
            entity_name="Old",
            dataset_name="blank_oldest",
            ingested_at=now - timedelta(minutes=30),
        ),
        _make_search_entry(
            "blank-middle",
            file_name="middle.xlsx",
            entity_name="Middle",
            dataset_name="blank_middle",
            ingested_at=now - timedelta(minutes=20),
        ),
        _make_search_entry(
            "blank-newest",
            file_name="newest.xlsx",
            entity_name="New",
            dataset_name="blank_newest",
            ingested_at=now - timedelta(minutes=10),
        ),
    ])
    db.commit()

    response = route_env["client"].get("/api/assignments/sources")
    assert response.status_code == 200, response.text
    assert [item["file_name"] for item in response.json()] == [
        "newest.xlsx", "middle.xlsx", "oldest.xlsx"]


def test_picker_projects_uploaded_workbook_source_document_id_without_paths(
        route_env):
    db = route_env["db"]
    now = datetime.now()
    db.add_all([
        _make_search_entry(
            "lineage-workbook",
            file_name="lineage budget.xlsx",
            entity_name="Budget",
            dataset_name="lineage_budget",
            source_document_id="upload-doc-lineage",
            ingested_at=now,
        ),
        _make_search_entry(
            "plain-workbook",
            file_name="plain budget.xlsx",
            entity_name="Plain",
            dataset_name="plain_budget",
            ingested_at=now - timedelta(minutes=1),
        ),
    ])
    db.commit()

    response = route_env["client"].get("/api/assignments/sources")
    assert response.status_code == 200, response.text
    rows = {item["file_name"]: item for item in response.json()}
    workbook = rows["lineage budget.xlsx"]
    assert workbook["kind"] == "workbook"
    assert workbook["source_document_id"] == "upload-doc-lineage"
    assert "document_id" not in workbook
    assert not any("path" in key.lower() for key in workbook)
    assert "/tmp/" not in response.text
    assert ".parquet" not in response.text
    plain = rows["plain budget.xlsx"]
    assert "source_document_id" not in plain
    assert "document_id" not in plain


def test_assignment_sources_explicit_ids_find_old_documents_beyond_windows(
        route_env):
    db = route_env["db"]
    now = datetime.now()
    db.add_all([
        _make_search_document(
            "old-attachment-a", "same attachment.txt", minutes=-1000),
        _make_search_document(
            "old-attachment-b", "same attachment.txt", minutes=-999),
    ])
    db.add_all([
        _make_search_document(
            f"newer-document-{index}", f"newer {index}.txt", minutes=index)
        for index in range(505)
    ])
    db.commit()

    response = route_env["client"].get(
        "/api/assignments/sources",
        params=[("document_id", "old-attachment-a"),
                ("document_id", "old-attachment-b"), ("limit", "1")],
    )
    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["document_id"] for row in rows] == [
        "old-attachment-a", "old-attachment-b"]
    assert [row["file_name"] for row in rows] == [
        "same attachment.txt", "same attachment.txt"]
    assert all(row["kind"] == "document" for row in rows)
    assert not any("path" in key.lower() for row in rows for key in row)


def test_assignment_sources_explicit_workbook_returns_all_tabs_over_text(
        route_env):
    db = route_env["db"]
    now = datetime.now()
    db.add(_make_search_document(
        "workbook-attachment", "pricing.xlsx", minutes=-1000))
    db.add_all([
        _make_search_entry(
            "workbook-cover",
            file_name="pricing.xlsx",
            entity_name="Cover",
            dataset_name="pricing_cover",
            source_document_id="workbook-attachment",
            ingested_at=now - timedelta(days=2),
        ),
        _make_search_entry(
            "workbook-prices",
            file_name="pricing.xlsx",
            entity_name="Prices",
            dataset_name="pricing_prices",
            source_document_id="workbook-attachment",
            ingested_at=now - timedelta(days=1),
        ),
    ])
    db.add_all([
        _make_search_entry(
            f"newer-sheet-{index}",
            file_name=f"newer {index}.xlsx",
            entity_name="Newer",
            dataset_name=f"newer_sheet_{index}",
            ingested_at=now + timedelta(seconds=index),
        )
        for index in range(505)
    ])
    db.commit()

    response = route_env["client"].get(
        "/api/assignments/sources",
        params={"document_id": "workbook-attachment"},
    )
    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["sheet"] for row in rows] == ["Cover", "Prices"]
    assert all(row["kind"] == "workbook" for row in rows)
    assert all(
        row["source_document_id"] == "workbook-attachment" for row in rows)
    assert all("document_id" not in row for row in rows)
    assert not any("path" in key.lower() for row in rows for key in row)
    assert "/tmp/" not in response.text
    assert ".parquet" not in response.text


def test_assignment_sources_explicit_ids_omit_missing_foreign_and_stale(
        route_env):
    db = route_env["db"]
    db.add_all([
        _make_search_document("available-doc", "shared.txt", minutes=1),
        _make_search_document(
            "foreign-doc", "shared.txt", workspace_id="ws-2", minutes=2),
        _make_search_document(
            "stale-doc", "shared.txt", freshness="stale", minutes=3),
    ])
    db.commit()

    response = route_env["client"].get(
        "/api/assignments/sources",
        params=[
            ("document_id", "missing-doc"),
            ("document_id", "foreign-doc"),
            ("document_id", "stale-doc"),
            ("document_id", "available-doc"),
        ],
    )
    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row.get("document_id") for row in rows] == ["available-doc"]
    assert rows[0]["file_name"] == "shared.txt"

    unavailable = route_env["client"].get(
        "/api/assignments/sources",
        params=[
            ("document_id", "missing-doc"),
            ("document_id", "foreign-doc"),
            ("document_id", "stale-doc"),
        ],
    )
    assert unavailable.status_code == 200, unavailable.text
    assert unavailable.json() == []


def test_assignment_sources_explicit_ids_fail_closed_for_sheet_problems(
        route_env):
    db = route_env["db"]
    now = datetime.now()
    db.add(_make_search_document(
        "broken-workbook", "broken.xlsx", minutes=-10))
    removed_sheet = _make_search_entry(
        "removed-sheet",
        file_name="broken.xlsx",
        entity_name="Removed",
        dataset_name="broken_removed",
        source_document_id="broken-workbook",
        ingested_at=now - timedelta(minutes=10),
    )
    removed_sheet.status = "removed"
    db.add(removed_sheet)
    db.add(_make_search_document(
        "many-tabs-workbook", "many.xlsx", minutes=-9))
    db.add_all([
        _make_search_entry(
            f"many-tab-{index}",
            file_name="many.xlsx",
            entity_name=f"Tab {index:03d}",
            dataset_name=f"many_tab_{index}",
            source_document_id="many-tabs-workbook",
            ingested_at=now + timedelta(seconds=index),
        )
        for index in range(101)
    ])
    db.commit()

    broken = route_env["client"].get(
        "/api/assignments/sources",
        params={"document_id": "broken-workbook"},
    )
    assert broken.status_code == 409, broken.text

    excessive = route_env["client"].get(
        "/api/assignments/sources",
        params={"document_id": "many-tabs-workbook"},
    )
    assert excessive.status_code == 409, excessive.text
    assert "too many" in excessive.json()["detail"].lower()

    mixed = route_env["client"].get(
        "/api/assignments/sources",
        params={"document_id": "broken-workbook", "query": "broken"},
    )
    assert mixed.status_code == 422, mixed.text

    blank = route_env["client"].get(
        "/api/assignments/sources",
        params={"document_id": " "},
    )
    assert blank.status_code == 422, blank.text

    too_many_ids = route_env["client"].get(
        "/api/assignments/sources",
        params=[("document_id", f"doc-{index}") for index in range(33)],
    )
    assert too_many_ids.status_code == 422, too_many_ids.text


@pytest.mark.parametrize("extension", ("csv", "xlsx", "xls", "xlsm"))
def test_assignment_sources_explicit_upload_workbook_without_sheets_fails_closed(
        route_env, extension):
    db = route_env["db"]
    document_id = f"pending-workbook-{extension}"
    db.add(_make_search_document(
        document_id, f"pending workbook.{extension}", minutes=-1))
    db.commit()

    response = route_env["client"].get(
        "/api/assignments/sources",
        params={"document_id": document_id},
    )
    assert response.status_code == 409, response.text
    assert "workbook" in response.json()["detail"].lower()

    manual_upload = _make_search_document(
        "manual-upload-workbook", "manual upload.xlsx", minutes=-1)
    manual_upload.integration_id = "manual_upload"
    db.add(manual_upload)
    db.commit()
    response = route_env["client"].get(
        "/api/assignments/sources",
        params={"document_id": "manual-upload-workbook"},
    )
    assert response.status_code == 409, response.text
    assert "workbook" in response.json()["detail"].lower()


def _formula_quote_world(
        route_env, tmp_path, monkeypatch, *, category="standard",
        with_unrelated=False, existing_freight=False):
    """A durable quote blocked on quote_freight with one formula proof."""
    from api import assignment_routes as routes
    from core.assignment_plan import new_assignment, new_teaching_snapshot
    from core.employee_adaptation import WorkAdaptationProposal
    from core.task_lifecycle import (
        add_unresolved_questions, open_unresolved_questions,
    )
    from tests.test_employee_work_requests import (
        _quote_request, _verified_quote_evidence,
    )
    import core.mentor_formula_guidance as mentor
    import core.reviewed_formula_terms as reviewed

    def fake_build_guidance(
            proof, resource_id, task, category, unit, maximum,
            measurement_cell):
        cell = str(proof.get("cell") or "")
        sheet = cell.rsplit("!", 1)[0] if "!" in cell else cell
        return {
            "task": task,
            "category": category,
            "unit": unit,
            "maximum": str(maximum),
            "measurement_cell": measurement_cell,
            "resource_id": resource_id,
            "sheet": sheet,
            "cell": proof.get("cell"),
            "revision": proof.get("workbook_revision"),
            "formula": proof.get("formula"),
            "value": "20.00",
        }

    def fake_evaluate_guidance(guidance, proof, resource_id, **scope):
        if guidance.get("resource_id") != resource_id:
            return None
        if guidance.get("cell") != proof.get("cell"):
            return None
        for key in ("task", "category", "unit"):
            if scope.get(key) != guidance.get(key):
                return None
        return guidance.get("value")

    monkeypatch.setattr(
        mentor, "build_guidance", fake_build_guidance)
    monkeypatch.setattr(
        mentor, "evaluate_guidance", fake_evaluate_guidance)
    monkeypatch.setattr(
        reviewed, "evaluate_guidance", fake_evaluate_guidance)

    def fake_recheck_binding(binding, context):
        return {
            "status": "verified",
            "resource_id": binding.get("resource_id"),
            "version": binding.get("source_version"),
        }

    monkeypatch.setattr(
        "core.assignment_executor._recheck_binding",
        fake_recheck_binding)

    agent_id = _commercial_terms_agent(
        route_env, "Formula follow-through employee")
    _journal_commercial_terms(route_env, agent_id, {
        "currency": {"value": "USD"},
        "tax_basis": {"value": "none"},
    }, context={"customer": "Acme"})
    teaching = new_teaching_snapshot(
        revision=f"formula-follow-{uuid.uuid4().hex[:8]}")
    teaching = routes._resolve_employee_teaching_terms(
        teaching,
        db=route_env["db"],
        agent_id=agent_id,
        workspace_id="ws-1",
        tenant_id="tenant-1",
        task_context={"customer": "Acme"},
        local_terms={},
        objective="Quote the reviewed customer request",
        now=None,
    )
    assert "freight" not in (teaching.get("terms") or {})

    authority = _route_source_authority(tmp_path)
    read = bind_applied_read(
        _verified_quote_evidence(), authority, "formula-prices.json")
    binding = read["inputs"]["resource_binding"]
    resource_id = binding["resource_id"]
    version = binding["source_version"]
    result = read.setdefault("result", {})
    result["rows"] = [{
        "__sheet_row": 2, "Item": "SC-1", "Qty": 2, "Price": 175,
        "Currency": "USD", "Freight": 20,
    }]
    result["schema"] = [*result.get("schema", []), {"column": "Freight"}]
    result["row_numbers"] = [2]
    verification = dict(result.get("verification") or {})
    verification.update({
        "status": "verified",
        "resource_id": resource_id,
        "version": version,
    })
    result["verification"] = verification
    result["formula_proof"] = {
        "cell": "Sheet1!E2",
        "workbook_revision": version,
        "formula": "=B2*10",
        "computation": "20.00",
        "dependencies": [{"sheet": "Sheet1", "cell": "B2", "role": "input", "value": "2"}],
        "cached_value": "20.00",
    }
    source_step_id = str(read["step_id"])

    if existing_freight:
        teaching["terms"] = {
            key: (value.get("value")
                  if isinstance(value, dict) and "value" in value else value)
            for key, value in (teaching.get("terms") or {}).items()
        }
        teaching["terms"]["freight"] = "99.00"

    plan = new_assignment(
        objective="Quote the customer with the workbook freight formula",
        employee_id="lead-1",
        workspace_id="ws-1",
        tenant_id="tenant-1",
        teaching_snapshot=teaching,
        steps=[read],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[
            {"kind": "required_work_complete", "required": True},
            {"criterion_id": "employee_result:objective",
             "kind": "employee_result", "required": True,
             "verifier": "employee_result",
             "scope": {"workspace_id": "ws-1"}},
        ],
        provenance={
            "agent_id": agent_id,
            "started_from": "employee_objective",
            "use_model": True,
            "requester_id": "lead-1",
            "formula_scope": {
                "task": "quote",
                "category": category,
                "unit": "each",
            },
        },
    )
    record = route_env["executor"].create_assignment(
        f"conv-formula-{uuid.uuid4().hex[:8]}",
        plan["objective"], assignment=plan,
        employee_id="lead-1", workspace_id="ws-1", tenant_id="tenant-1")
    run_id = record["run_id"]
    added = add_unresolved_questions(
        route_env["lifecycle"], run_id, [{
            "kind": "business_decision",
            "concept": "quote_freight",
            "question": (
                "Does the workbook formula at Sheet1!E2 apply to freight "
                "for this quote?"),
            "reason": "The quote has no authorized freight term.",
            "next_action": (
                "Enter an approved amount and currency such as 12.50 USD."),
            "inputs": {"answer_contract": "quote_freight_amount_v1"},
        }])
    assert added and added[0].get("question_id")
    question_id = added[0]["question_id"]
    unrelated_id = None
    if with_unrelated:
        unrelated = add_unresolved_questions(
            route_env["lifecycle"], run_id, [{
                "kind": "business_decision",
                "concept": "tax_basis",
                "question": "Which tax basis applies to this quote?",
                "reason": "The quote has no accepted tax basis.",
                "next_action": "Confirm the tax basis.",
                "inputs": {"answer_contract": "quote_tax_basis_v1"},
            }])
        assert unrelated and unrelated[0].get("question_id")
        unrelated_id = unrelated[0]["question_id"]
    _run(route_env["executor"].execute(run_id))
    task = route_env["lifecycle"].get_task(run_id) or {}
    assert {
        item["question_id"]
        for item in open_unresolved_questions(task)
    } >= {question_id}

    adaptation_calls = []

    async def adaptation(context, observations, *, assignment, **kwargs):
        adaptation_calls.append({
            "assignment_id": assignment.get("assignment_id"),
            "facts": copy.deepcopy(assignment.get("facts") or []),
        })
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason="quote from reviewed formula freight",
                observation_ids=[
                    item["observation_id"] for item in observations],
                work_request=_quote_request()).model_dump(),
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", adaptation)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())

    def payload(**overrides):
        current = route_env["lifecycle"].get_task(run_id) or {}
        data = {
            "source_step_id": source_step_id,
            "task": "quote",
            "category": category,
            "measurement_cell": "B2",
            "unit": "each",
            "output_currency": "USD",
            "output_role": "freight_amount",
            "maximum": "100.00",
            "expected_task_version": int(
                current.get("task_version") or 1),
        }
        data.update(overrides)
        return data

    return {
        "run_id": run_id,
        "assignment_id": plan["assignment_id"],
        "question_id": question_id,
        "unrelated_question_id": unrelated_id,
        "agent_id": agent_id,
        "source_step_id": source_step_id,
        "resource_id": resource_id,
        "version": version,
        "adaptation_calls": adaptation_calls,
        "payload": payload,
    }


def test_formula_guidance_approval_settles_original_quote_and_continues(
        route_env, tmp_path, monkeypatch):
    from core.task_lifecycle import open_unresolved_questions

    world = _formula_quote_world(route_env, tmp_path, monkeypatch)
    client = route_env["client"]
    lifecycle = route_env["lifecycle"]
    run_id = world["run_id"]

    stale = world["payload"](
        expected_task_version=world["payload"]()["expected_task_version"] - 1)
    refused = client.post(
        f"/api/assignments/{run_id}/formula-guidance", json=stale)
    assert refused.status_code == 409, refused.text
    task = lifecycle.get_task(run_id)
    assert any(
        item["question_id"] == world["question_id"]
        for item in open_unresolved_questions(task))
    assert not any(
        item.get("fact_id") == "freight"
        for item in task["assignment"].get("facts") or [])
    assert world["adaptation_calls"] == []

    response = client.post(
        f"/api/assignments/{run_id}/formula-guidance",
        json=world["payload"]())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ok"
    lesson_id = body["lesson_id"]
    assert lesson_id
    assert body["resolved_question_ids"] == [world["question_id"]]
    assert body["follow_through"]["status"] == "resolved"
    assert body["follow_through"]["question_id"] == world["question_id"]

    task = lifecycle.get_task(run_id)
    assert all(
        item["question_id"] != world["question_id"]
        for item in open_unresolved_questions(task))
    assignment = task["assignment"]
    assert assignment["assignment_id"] == world["assignment_id"]
    facts = [
        item for item in assignment.get("facts") or []
        if item.get("fact_id") == "freight"
    ]
    assert len(facts) == 1, facts
    fact = facts[0]
    assert fact["value"] == "20.00"
    assert fact["validity"] == {"currency": "USD"}
    source_ref, = fact["source_refs"]
    assert source_ref["kind"] == "reviewed_workbook_formula_v1"
    assert source_ref["id"] == lesson_id
    assert source_ref["resource_id"] == world["resource_id"]
    assert source_ref["source_version"] == world["version"]
    assert source_ref["step_id"] == world["source_step_id"]
    assert source_ref["sha256"]

    decisions = route_env["runs"].get_decisions(run_id)
    receipts = [
        item for item in decisions
        if item.get("kind") == "formula_guidance_followthrough"
    ]
    assert receipts
    assert receipts[-1]["question_id"] == world["question_id"]
    assert receipts[-1]["lesson_id"] == lesson_id
    assert receipts[-1]["approved_by"] == "lead-1"
    assert receipts[-1]["source_refs"][0]["id"] == lesson_id

    assert world["adaptation_calls"], body
    assert any(
        item.get("fact_id") == "freight"
        for item in world["adaptation_calls"][0]["facts"])
    assert body["assignment"]["assignment"]["status"] == "completed", body
    calculate = next(
        step for step in assignment["steps"]
        if step.get("adapter") == "quote.calculate")
    assert calculate["result"]["value"] == "370.00"
    freight_term = calculate["inputs"]["term_receipt"]["freight"]
    assert freight_term["source"] == "fact"
    assert freight_term["source_refs"][0]["id"] == lesson_id


def test_formula_guidance_followthrough_leaves_unrelated_obligation_open(
        route_env, tmp_path, monkeypatch):
    from core.task_lifecycle import open_unresolved_questions

    world = _formula_quote_world(
        route_env, tmp_path, monkeypatch, with_unrelated=True)
    response = route_env["client"].post(
        f"/api/assignments/{world['run_id']}/formula-guidance",
        json=world["payload"]())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["follow_through"]["status"] == "resolved"
    assert body["resolved_question_ids"] == [world["question_id"]]

    task = route_env["lifecycle"].get_task(world["run_id"])
    open_ids = {
        item["question_id"] for item in open_unresolved_questions(task)
    }
    assert world["question_id"] not in open_ids
    assert world["unrelated_question_id"] in open_ids
    facts = [
        item for item in task["assignment"].get("facts") or []
        if item.get("fact_id") == "freight"
    ]
    assert len(facts) == 1


def test_formula_guidance_refuses_existing_freight_and_cross_category(
        route_env, tmp_path, monkeypatch):
    from core.reviewed_formula_terms import current_reviewed_freight
    from core.task_lifecycle import open_unresolved_questions

    existing = _formula_quote_world(
        route_env, tmp_path, monkeypatch, existing_freight=True)
    response = route_env["client"].post(
        f"/api/assignments/{existing['run_id']}/formula-guidance",
        json=existing["payload"]())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ok"
    assert body["follow_through"]["status"] == "refused"
    assert body["follow_through"]["reason"] == "existing_freight"
    task = route_env["lifecycle"].get_task(existing["run_id"])
    assert any(
        item["question_id"] == existing["question_id"]
        for item in open_unresolved_questions(task))
    assert not any(
        item.get("fact_id") == "freight"
        for item in task["assignment"].get("facts") or [])
    assert task["assignment"]["teaching_snapshot"]["terms"]["freight"] == (
        "99.00")
    assert existing["adaptation_calls"] == []

    cross = _formula_quote_world(
        route_env, tmp_path, monkeypatch, category="standard")
    response = route_env["client"].post(
        f"/api/assignments/{cross['run_id']}/formula-guidance",
        json=cross["payload"](category="other"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ok"
    assert body["follow_through"]["status"] == "refused"
    assert body["follow_through"]["reason"] == "reviewed_fact_unavailable"
    task = route_env["lifecycle"].get_task(cross["run_id"])
    assert any(
        item["question_id"] == cross["question_id"]
        for item in open_unresolved_questions(task))
    assert not any(
        item.get("fact_id") == "freight"
        for item in task["assignment"].get("facts") or [])
    assert cross["adaptation_calls"] == []

    # The committed lesson remains reusable by the scoped matcher only for
    # an assignment whose reviewed formula scope matches exactly.
    future = copy.deepcopy(task["assignment"])
    future["provenance"]["formula_scope"] = {
        "task": "quote", "category": "other", "unit": "each"}
    fact = current_reviewed_freight(future)
    assert fact is not None
    assert fact["source_refs"][0]["id"] == body["lesson_id"]
    future["provenance"]["formula_scope"]["category"] = "standard"
    assert current_reviewed_freight(future) is None


def test_formula_guidance_retry_after_committed_lesson_settles_task(
        route_env, tmp_path, monkeypatch):
    from core.student_learning_service import get_agent_lessons
    from core.task_lifecycle import (
        TaskLifecycle, TaskLifecycleError, open_unresolved_questions,
    )

    world = _formula_quote_world(route_env, tmp_path, monkeypatch)
    original = TaskLifecycle.mutate_assignment_and_task
    calls = {"count": 0}

    def flaky_task_update(self, run_id, compute, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise TaskLifecycleError("simulated task update failure")
        return original(self, run_id, compute, **kwargs)

    monkeypatch.setattr(
        TaskLifecycle, "mutate_assignment_and_task", flaky_task_update)
    client = route_env["client"]
    run_id = world["run_id"]
    first = client.post(
        f"/api/assignments/{run_id}/formula-guidance",
        json=world["payload"]())
    assert first.status_code == 409, first.text

    task = route_env["lifecycle"].get_task(run_id)
    assert any(
        item["question_id"] == world["question_id"]
        for item in open_unresolved_questions(task))
    assert not any(
        item.get("fact_id") == "freight"
        for item in task["assignment"].get("facts") or [])
    route_env["db"].expire_all()
    committed = [
        item for item in get_agent_lessons(
            route_env["db"], world["agent_id"], include_workspace=False,
            include_context_bound=True, limit=50)
        if (item.get("provenance") or {}).get("kind")
        == "reviewed_workbook_formula_v1"
    ]
    assert len(committed) == 1

    second = client.post(
        f"/api/assignments/{run_id}/formula-guidance",
        json=world["payload"]())
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["status"] == "duplicate"
    assert body["lesson_id"] == committed[0]["id"]
    assert body["resolved_question_ids"] == [world["question_id"]]

    task = route_env["lifecycle"].get_task(run_id)
    assert all(
        item["question_id"] != world["question_id"]
        for item in open_unresolved_questions(task))
    facts = [
        item for item in task["assignment"].get("facts") or []
        if item.get("fact_id") == "freight"
    ]
    assert len(facts) == 1
    assert facts[0]["source_refs"][0]["id"] == body["lesson_id"]
    route_env["db"].expire_all()
    reusable = [
        item for item in get_agent_lessons(
            route_env["db"], world["agent_id"], include_workspace=False,
            include_context_bound=True, limit=50)
        if (item.get("provenance") or {}).get("kind")
        == "reviewed_workbook_formula_v1"
    ]
    assert len(reusable) == 1


def _auto_formula_catalog(route_env, tmp_path, monkeypatch):
    """Synthetic scoped catalog workbook with unique and duplicate items."""
    import hashlib
    from io import BytesIO
    from unittest.mock import AsyncMock

    import pandas as pd
    from openpyxl import Workbook

    from core.models import IntegrationToken

    entry = _scotch_catalog(route_env, tmp_path, monkeypatch)
    frame = pd.DataFrame({
        "Item Number": ["AUTO-1", "AUTO-2", "AUTO-DUP", "AUTO-DUP", "AUTO-OTHER"],
        "Weight": [350, 175, 150, 140, 100],
        "Total": [210.0, 105.0, 90.0, 84.0, 60.0],
        "__sheet_row": [2, 3, 4, 5, 6],
    })
    frame.to_parquet(entry.parquet_path, index=False)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Auto Rates"
    sheet.append(["Item Number", "Weight", "Total"])
    for row_index, (item, weight) in enumerate(zip(
            frame["Item Number"].tolist(), frame["Weight"].tolist()), start=2):
        sheet[f"A{row_index}"] = item
        sheet[f"B{row_index}"] = weight
        sheet[f"C{row_index}"] = f"=$H$1*B{row_index}"
    sheet["H1"] = 0.6
    with BytesIO() as stream:
        workbook.save(stream)
        content = stream.getvalue()
    workbook.close()
    content_hash = hashlib.sha1(content).hexdigest()
    entry.source = "zoho_workdrive"
    entry.content_hash = content_hash
    entry.entity_name = "Auto Rates"
    entry.dataset_name = "auto_formula_rates"
    entry.file_name = "auto-formula-rates.xlsx"
    entry.row_count = len(frame)
    entry.column_count = len(frame.columns)
    entry.columns_json = {
        "columns": [
            {"name": column, "samples": [
                value.item() if hasattr(value, "item") else value
                for value in frame[column].head(2).tolist()]}
            for column in frame.columns
        ],
        "coverage": {
            "known": True, "source_row_count": len(frame),
            "materialized_row_count": len(frame), "truncated": False,
        },
    }
    db = route_env["db"]
    db.query(IntegrationToken).filter_by(
        user_id="lead-1", provider="onedrive").one().provider = "zoho_workdrive"
    db.commit()
    monkeypatch.setattr(
        "core.pricing_calculation._download_workbook_bytes",
        AsyncMock(return_value=content))
    return entry, content_hash


def _stub_auto_formula_discovery(monkeypatch):
    async def discovery(context, **kwargs):
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the authorized catalog price source.",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the catalog source",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model", "technical_fallback": False, "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", discovery)


def _auto_formula_request(
    entry, item_id="AUTO-2", *, quote_lines=None, quote_item_column="Item Number",
    source_overrides=None,
):
    line = {
        "item_id": item_id, "quantity": "1", "unit": "each",
        "price_basis": "list", "pack_size": 1, "currency": "CAD",
    }
    source = {
        "kind": "workbook",
        "dataset_name": entry.dataset_name,
        "sheet": entry.entity_name,
        "formula_column": "Total",
    }
    for key, value in (source_overrides or {}).items():
        if value is None:
            source.pop(key, None)
        else:
            source[key] = value
    return {
        "objective": "Quote the selected catalog item with its workbook formula",
        "sources": [source],
        "quote_lines": [line] if quote_lines is None else quote_lines,
        "quote_item_column": quote_item_column,
        "task_context": {
            "formula_scope": {
                "task": "quote", "category": "machinery", "unit": "lb"}},
        "authorized_actions": ["retrieve", "calculate"],
        "use_model": False,
    }


def test_employee_start_auto_binds_approved_freight_formula_column(
        route_env, tmp_path, monkeypatch):
    import core.reviewed_formula_terms as reviewed

    entry, content_hash = _auto_formula_catalog(
        route_env, tmp_path, monkeypatch)
    _stub_auto_formula_discovery(monkeypatch)
    calls = []

    def approved_freight_column(assignment, source, sheet_columns, *, db):
        calls.append({
            "assignment": copy.deepcopy(assignment),
            "source": copy.deepcopy(source),
            "sheet_columns": list(sheet_columns),
            "db": db,
        })
        return "Total"

    monkeypatch.setattr(
        reviewed, "approved_freight_column", approved_freight_column)
    payload = _auto_formula_request(
        entry, "AUTO-2", source_overrides={"formula_column": None})
    response = route_env["client"].post(
        "/api/assignments/from-objective", json=payload)
    assert response.status_code == 200, response.text
    assert len(calls) == 1
    call = calls[0]
    assert call["assignment"] == {
        "workspace_id": "ws-1",
        "tenant_id": "tenant-1",
        "provenance": {
            "agent_id": None,
            "formula_scope": {
                "task": "quote", "category": "machinery", "unit": "lb"},
        },
    }
    assert call["source"]["kind"] == "workbook"
    assert call["source"]["representation"] == "parquet_frame"
    assert call["source"]["resource_id"] == str(entry.id)
    assert call["source"]["source_version"] == content_hash
    assert call["sheet_columns"] == ["Item Number", "Weight", "Total"]
    assert "__sheet_row" not in call["sheet_columns"]
    assert call["db"] is route_env["db"]

    assignment = route_env["lifecycle"].get_assignment(
        response.json()["run_id"])
    source_step = next(
        step for step in assignment["steps"] if step["step_id"] == "source-1")
    assert source_step["adapter"] == "dataset.read"
    assert source_step["status"] == "applied", source_step
    assert source_step["inputs"]["formula_column"] == "Total"
    assert source_step["inputs"]["formula_row_from_quote_item"] is True
    assert "formula_row" not in source_step["inputs"]
    assert source_step["inputs"]["filters"] == [{
        "column": "Item Number", "operator": "in", "value": ["AUTO-2"],
    }]
    result = source_step["result"]
    assert [row["Item Number"] for row in result["rows"]] == ["AUTO-2"]
    assert result["formula_proof"]["cell"] == "Auto Rates!C3"
    assert assignment["provenance"]["quote_item_formula"] == {
        "mode": "quote_item",
        "step_id": "source-1",
        "formula_column": "Total",
        "quote_item_column": "Item Number",
        "item_id": "AUTO-2",
        "resource_id": str(entry.id),
        "source_version": content_hash,
        "sheet": entry.entity_name,
    }


@pytest.mark.parametrize(
    "case",
    ["missing_column", "internal_column", "multi_line", "no_item_column",
     "no_quote_lines", "two_sources"],
)
def test_quote_item_formula_column_rejects_unsafe_request_shapes(
        route_env, tmp_path, monkeypatch, case):
    entry, _content_hash = _auto_formula_catalog(
        route_env, tmp_path, monkeypatch)
    _stub_auto_formula_discovery(monkeypatch)
    second_line = {
        "item_id": "AUTO-1", "quantity": "1", "unit": "each",
        "price_basis": "list", "pack_size": 1, "currency": "CAD",
    }
    if case == "missing_column":
        payload = _auto_formula_request(
            entry, source_overrides={"formula_column": "Not A Column"})
    elif case == "internal_column":
        payload = _auto_formula_request(
            entry, source_overrides={"formula_column": "__sheet_row"})
    elif case == "multi_line":
        payload = _auto_formula_request(entry, quote_lines=[second_line, {
            **second_line, "item_id": "AUTO-2"}])
    elif case == "no_item_column":
        payload = _auto_formula_request(entry, quote_item_column=None)
    elif case == "no_quote_lines":
        payload = _auto_formula_request(entry, quote_lines=[])
    else:
        payload = _auto_formula_request(entry)
        payload["sources"].append(dict(payload["sources"][0]))
    response = route_env["client"].post(
        "/api/assignments/from-objective", json=payload)
    assert response.status_code == 422, response.text
    assert response.json()["detail"].get("error") == "invalid_formula_selection"


def test_quote_item_formula_column_derives_original_row_from_catalog_read(
        route_env, tmp_path, monkeypatch):
    from decimal import Decimal

    entry, content_hash = _auto_formula_catalog(
        route_env, tmp_path, monkeypatch)
    _stub_auto_formula_discovery(monkeypatch)
    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json=_auto_formula_request(entry, "AUTO-2"))
    assert response.status_code == 200, response.text
    assignment = route_env["lifecycle"].get_assignment(
        response.json()["run_id"])
    source_step = next(
        step for step in assignment["steps"] if step["step_id"] == "source-1")
    assert source_step["adapter"] == "dataset.read"
    assert source_step["status"] == "applied", source_step
    assert source_step["inputs"]["formula_column"] == "Total"
    assert source_step["inputs"]["formula_row_from_quote_item"] is True
    assert "formula_row" not in source_step["inputs"]
    assert source_step["inputs"]["filters"] == [{
        "column": "Item Number", "operator": "in", "value": ["AUTO-2"],
    }]
    assert "path" not in source_step["inputs"]["resource_binding"]
    result = source_step["result"]
    assert result["matched_count"] == 1
    assert [row["Item Number"] for row in result["rows"]] == ["AUTO-2"]
    assert result["rows"][0]["__sheet_row"] == 3
    proof = result["formula_proof"]
    assert proof["cell"] == "Auto Rates!C3"
    assert proof["formula"] == "=$H$1*B3"
    assert Decimal(proof["computation"]) == Decimal("105")
    assert proof["workbook_revision"] == content_hash
    provenance = assignment["provenance"]
    assert provenance["quote_item_formula"] == {
        "mode": "quote_item",
        "step_id": "source-1",
        "formula_column": "Total",
        "quote_item_column": "Item Number",
        "item_id": "AUTO-2",
        "resource_id": str(entry.id),
        "source_version": content_hash,
        "sheet": entry.entity_name,
    }
    assert provenance["formula_scope"] == {
        "task": "quote", "category": "machinery", "unit": "lb"}


@pytest.mark.parametrize(
    "item_id, expected_fragment",
    [("AUTO-DUP", "matched=2"), ("AUTO-MISSING", "matched=0")],
    ids=["duplicate-item-row", "missing-item-row"],
)
def test_quote_item_formula_column_pauses_without_unique_original_row(
        route_env, tmp_path, monkeypatch, item_id, expected_fragment):
    from core.task_lifecycle import open_unresolved_questions

    entry, _content_hash = _auto_formula_catalog(
        route_env, tmp_path, monkeypatch)
    _stub_auto_formula_discovery(monkeypatch)
    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json=_auto_formula_request(entry, item_id))
    assert response.status_code == 200, response.text
    record = route_env["lifecycle"].get_task(response.json()["run_id"])
    assignment = record["assignment"]
    source_step = next(
        step for step in assignment["steps"] if step["step_id"] == "source-1")
    assert source_step["status"] == "waiting", source_step
    assert not source_step.get("result")
    assert assignment["status"] != "completed"
    gaps = open_unresolved_questions(record)
    gap = next(
        item for item in gaps if item.get("concept") == "formula_result")
    assert "exactly one unique selected source row" in gap["reason"]
    assert expected_fragment in gap["reason"]


def test_explicit_formula_row_behavior_is_unchanged_for_multi_line_quote(
        route_env, tmp_path, monkeypatch):
    from decimal import Decimal

    entry, _content_hash = _auto_formula_catalog(
        route_env, tmp_path, monkeypatch)
    _stub_auto_formula_discovery(monkeypatch)
    lines = [
        {"item_id": "AUTO-1", "quantity": "1", "unit": "each",
         "price_basis": "list", "pack_size": 1, "currency": "CAD"},
        {"item_id": "AUTO-2", "quantity": "1", "unit": "each",
         "price_basis": "list", "pack_size": 1, "currency": "CAD"},
    ]
    response = route_env["client"].post(
        "/api/assignments/from-objective",
        json=_auto_formula_request(
            entry, quote_lines=lines, source_overrides={"formula_row": 2}))
    assert response.status_code == 200, response.text
    assignment = route_env["lifecycle"].get_assignment(
        response.json()["run_id"])
    source_step = next(
        step for step in assignment["steps"] if step["step_id"] == "source-1")
    assert source_step["status"] == "applied", source_step
    assert source_step["inputs"]["formula_row"] == 2
    assert "formula_row_from_quote_item" not in source_step["inputs"]
    assert source_step["inputs"]["filters"] == [
        {"column": "__sheet_row", "operator": "eq", "value": 2},
        {"column": "Item Number", "operator": "in",
         "value": ["AUTO-1", "AUTO-2"]},
    ]
    result = source_step["result"]
    assert [row["Item Number"] for row in result["rows"]] == ["AUTO-1"]
    assert result["formula_proof"]["cell"] == "Auto Rates!C2"
    assert Decimal(result["formula_proof"]["computation"]) == Decimal("210")
    assert "quote_item_formula" not in assignment["provenance"]


def test_unsealed_derived_formula_selection_pauses_without_proof(
        route_env, tmp_path, monkeypatch):
    from core.assignment_planner import plan_assignment
    from core.assignment_resources import resolve_assignment_source
    from core.task_lifecycle import open_unresolved_questions

    entry, _content_hash = _auto_formula_catalog(
        route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    source = resolve_assignment_source(
        route_env["db"], lead, {
            "kind": "workbook",
            "dataset_name": entry.dataset_name,
            "sheet": entry.entity_name,
        })
    # Simulate a model/foreign step naming the same formula column and mode
    # without the route's server-sealed source-step identity.
    source["formula_column"] = "Total"
    source["formula_row_from_quote_item"] = True
    plan = plan_assignment(
        objective="Unsealed model formula selection",
        sources=[source],
        authorized_actions=["retrieve"],
        employee_id=lead.id,
        workspace_id=lead.workspace_id,
        tenant_id=lead.tenant_id,
        provenance={
            "quote_item_column": "Item Number",
            "requested_quote_lines": {
                "lines": [{"item_id": "AUTO-2"}]},
        },
    )
    record = route_env["executor"].create_assignment(
        "model-formula", plan["objective"], assignment=plan)
    _run(route_env["executor"].execute(record["run_id"]))
    step = route_env["lifecycle"].get_assignment(
        record["run_id"])["steps"][0]
    assert step["inputs"]["formula_column"] == "Total"
    assert step["status"] == "waiting", step
    assert not step.get("result")
    gaps = open_unresolved_questions(route_env["lifecycle"].get_task(
        record["run_id"]))
    gap = next(
        item for item in gaps if item.get("concept") == "formula_result")
    assert "not bound to this authorized source step" in gap["reason"]


def _freight_candidate_plan():
    binding = {
        "resource_id": "auto-formula-entry",
        "source_version": "hash-auto-1",
        "dataset_name": "auto_formula_rates",
        "sheet": "Auto Rates",
        "external_id": "auto-drive-1",
    }
    formulas = {"C3": "=$H$1*B3", "D3": "=C3*0.1"}
    step = new_step(
        step_id="source-1", title="Read the quoted item",
        operation_type="retrieve", adapter="dataset.read", effect="read_only",
        inputs={
            "resource_binding": binding,
            "filters": [{
                "column": "Item Number", "operator": "in",
                "value": ["AUTO-2"],
            }],
        })
    step.update(
        status="applied", operation_id="op-auto-read",
        result={
            "matched_count": 1,
            "rows": [{
                "Item Number": "AUTO-2", "Weight": 175,
                "Total": 105.0, "__sheet_row": 3,
            }],
            "schema": [
                {"column": "Item Number"}, {"column": "Weight"},
                {"column": "Total"}, {"column": "__sheet_row"},
            ],
            "formulas": formulas,
            "coverage": {
                "known": True, "complete": True, "truncated": False,
            },
            "verification": {
                "status": "verified",
                "resource_id": "auto-formula-entry",
                "version": "hash-auto-1",
            },
        })
    plan = new_assignment(
        objective="Quote the selected item",
        employee_id="lead-1", workspace_id="ws-1", tenant_id="tenant-1",
        teaching_snapshot=new_teaching_snapshot(
            revision="freight-candidates-1"),
        sources=[{"kind": "workbook", "binding": binding}],
        steps=[step],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[{"kind": "required_work_complete"}],
        provenance={
            "started_from": "employee_objective",
            "requester_id": "lead-1",
            "requested_quote_lines": {
                "requester_id": "lead-1",
                "lines": [{
                    "item_id": "AUTO-2", "quantity": "1", "unit": "each",
                    "price_basis": "list", "pack_size": 1, "currency": "CAD",
                }],
            },
            "quote_item_column": "Item Number",
        })
    return plan, formulas


def test_quote_freight_question_projects_same_row_formula_candidates(
        monkeypatch):
    from api import assignment_routes as routes
    from core import assignment_formula_evidence

    plan, formulas = _freight_candidate_plan()
    calls = []

    def fake_candidates(sidecar, sheet, row, columns):
        calls.append((sidecar, sheet, row, columns))
        return [{
            "header": "Weight", "sheet": "Auto Rates",
            "cell": "B3", "relationship": "same_row",
            "expression": "=B3", "amount": "175",
        }]

    monkeypatch.setattr(
        assignment_formula_evidence, "row_formula_review_candidates",
        fake_candidates)
    question = routes._quote_freight_question(plan)
    assert calls == [(
        formulas, "Auto Rates", 3, ["Item Number", "Weight", "Total"])]
    assert question["concept"] == "quote_freight"
    assert question["inputs"] == {
        "answer_contract": "quote_freight_amount_v1",
        "source_step_id": "source-1",
        "source_version": "hash-auto-1",
        "formula_candidates": [{
            "header": "Weight", "sheet": "Auto Rates",
            "cell": "B3", "relationship": "same_row",
        }],
    }
    assert "none is asserted to be freight" in question["next_action"]
    assert "12.50 USD" in question["next_action"]


@pytest.mark.parametrize(
    "case",
    ["truncated", "stale", "ambiguous", "multiple_source", "ownerless",
     "binding_mismatch", "item_mismatch", "predicate_mismatch"])
def test_quote_freight_question_refuses_unsafe_candidate_receipts(
        monkeypatch, case):
    from api import assignment_routes as routes
    from core import assignment_formula_evidence

    plan, _formulas = _freight_candidate_plan()
    if case == "truncated":
        plan["steps"][0]["result"]["coverage"]["truncated"] = True
    elif case == "stale":
        plan["steps"][0]["result"]["verification"]["version"] = "hash-old"
    elif case == "ambiguous":
        duplicate = copy.deepcopy(plan["steps"][0])
        duplicate["step_id"] = "source-2"
        plan["steps"].append(duplicate)
    elif case == "multiple_source":
        plan["sources"] = [
            *(plan.get("sources") or []),
            copy.deepcopy(plan["sources"][0]),
        ]
    elif case == "binding_mismatch":
        plan["steps"][0]["inputs"]["resource_binding"]["resource_id"] = (
            "other-entry")
    elif case == "item_mismatch":
        plan["steps"][0]["result"]["rows"][0]["Item Number"] = "AUTO-9"
    elif case == "predicate_mismatch":
        plan["steps"][0]["inputs"]["filters"][0]["value"] = ["AUTO-9"]
    else:
        plan["provenance"].pop("requester_id")
    calls = []

    def fake_candidates(*args):
        calls.append(args)
        return [{
            "header": "Weight", "sheet": "Auto Rates",
            "cell": "B3", "relationship": "same_row",
        }]

    monkeypatch.setattr(
        assignment_formula_evidence, "row_formula_review_candidates",
        fake_candidates)
    question = routes._quote_freight_question(plan)
    assert calls == []
    assert question["inputs"] == {"answer_contract": "quote_freight_amount_v1"}
    assert question["next_action"] == (
        "Enter an approved amount and currency such as 12.50 USD, "
        "or 0 USD if freight does not apply.")


def _formula_candidate_world(route_env, tmp_path, monkeypatch):
    from api import assignment_routes as routes
    from core import assignment_formula_evidence
    from core.task_lifecycle import add_unresolved_questions

    plan, _formulas = _freight_candidate_plan()
    raw_candidates = [
        {"header": "Weight", "sheet": "Auto Rates",
         "cell": "B3", "relationship": "same_row",
         "expression": "=B3", "amount": "175"},
        {"header": "Total", "sheet": "Auto Rates",
         "cell": "C3", "relationship": "same_row",
         "expression": "=$H$1*B3", "amount": "105.0"},
    ]
    monkeypatch.setattr(
        assignment_formula_evidence, "row_formula_review_candidates",
        lambda *_args: copy.deepcopy(raw_candidates))

    authoritative_binding = {
        **dict(plan["steps"][0]["inputs"]["resource_binding"]),
        "resolved_by": "recheck",
    }

    def fake_recheck(binding, context):
        return copy.deepcopy(authoritative_binding)

    monkeypatch.setattr(
        "core.assignment_executor._recheck_binding", fake_recheck)
    evaluator_calls = []

    async def fake_evidence(resolved, row_number, column_position):
        evaluator_calls.append((
            copy.deepcopy(dict(resolved)), row_number, column_position))
        if (row_number, column_position) == (3, 2):
            cell, formula, value = "Auto Rates!B3", "=B3", "175"
        elif (row_number, column_position) == (3, 3):
            cell, formula, value = "Auto Rates!C3", "=$H$1*B3", "105"
        else:
            raise AssertionError(
                f"unexpected candidate position: {row_number}, {column_position}")
        return {
            "cell": cell,
            "workbook_revision": resolved["source_version"],
            "formula": formula,
            "computation": value,
            "dependencies": [],
            "cached_value": value,
        }

    monkeypatch.setattr(
        assignment_formula_evidence,
        "connected_workbook_formula_evidence",
        fake_evidence)

    record = route_env["executor"].create_assignment(
        f"conv-formula-candidate-{uuid.uuid4().hex[:8]}",
        plan["objective"], assignment=plan,
        employee_id="lead-1", workspace_id="ws-1", tenant_id="tenant-1")
    run_id = record["run_id"]
    assignment = route_env["lifecycle"].get_assignment(run_id)
    question = routes._quote_freight_question(assignment)
    assert question["inputs"] == {
        "answer_contract": "quote_freight_amount_v1",
        "source_step_id": "source-1",
        "source_version": "hash-auto-1",
        "formula_candidates": [
            {"header": "Weight", "sheet": "Auto Rates",
             "cell": "B3", "relationship": "same_row"},
            {"header": "Total", "sheet": "Auto Rates",
             "cell": "C3", "relationship": "same_row"},
        ],
    }
    added = add_unresolved_questions(
        route_env["lifecycle"], run_id, [question])
    assert added and added[0].get("question_id")
    return {
        "run_id": run_id,
        "question_id": added[0]["question_id"],
        "evaluator_calls": evaluator_calls,
        "authoritative_binding": authoritative_binding,
    }


def test_formula_candidate_selection_persists_proof_and_corrects(
        route_env, tmp_path, monkeypatch):
    from core.task_lifecycle import open_unresolved_questions

    world = _formula_candidate_world(route_env, tmp_path, monkeypatch)
    client = route_env["client"]
    lifecycle = route_env["lifecycle"]
    run_id = world["run_id"]
    task = lifecycle.get_task(run_id)
    payload = {
        "question_id": world["question_id"],
        "source_step_id": "source-1",
        "cell": "B3",
        "expected_task_version": task["task_version"],
    }
    response = client.post(
        f"/api/assignments/{run_id}/formula-candidate", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "selected"
    assert body["cell"] == "B3"
    assert len(world["evaluator_calls"]) == 1
    assert world["evaluator_calls"][0][0] == world["authoritative_binding"]
    assert world["evaluator_calls"][0][1:] == (3, 2)
    source = next(
        step for step in lifecycle.get_assignment(run_id)["steps"]
        if step["step_id"] == "source-1")
    proof = source["result"]["formula_proof"]
    assert proof["cell"] == "Auto Rates!B3"
    assert proof["workbook_revision"] == "hash-auto-1"
    assert proof["formula"] == "=B3"
    assert proof["provenance"]["selected_by"] == "lead-1"
    assert proof["provenance"]["cell"] == "B3"
    assert proof["provenance"]["question_id"] == world["question_id"]
    assert source["result"]["matched_count"] == 1
    assert source["result"]["rows"][0]["Item Number"] == "AUTO-2"
    task = lifecycle.get_task(run_id)
    assert world["question_id"] in {
        item["question_id"] for item in open_unresolved_questions(task)}
    assert not any(
        item.get("fact_id") == "freight"
        for item in task["assignment"].get("facts") or [])
    assert not any(
        step.get("adapter") == "quote.calculate"
        for step in task["assignment"].get("steps") or [])

    corrected = client.post(
        f"/api/assignments/{run_id}/formula-candidate",
        json={**payload, "cell": "C3",
              "expected_task_version": task["task_version"]})
    assert corrected.status_code == 200, corrected.text
    source = next(
        step for step in lifecycle.get_assignment(run_id)["steps"]
        if step["step_id"] == "source-1")
    assert source["result"]["formula_proof"]["cell"] == "Auto Rates!C3"
    assert source["result"]["formula_proof"]["provenance"]["cell"] == "C3"
    assert len(world["evaluator_calls"]) == 2
    assert world["evaluator_calls"][1][0] == world["authoritative_binding"]
    assert world["evaluator_calls"][1][1:] == (3, 3)


def test_formula_candidate_stale_request_is_refused_without_evaluation(
        route_env, tmp_path, monkeypatch):
    from core.task_lifecycle import open_unresolved_questions

    world = _formula_candidate_world(route_env, tmp_path, monkeypatch)
    lifecycle = route_env["lifecycle"]
    run_id = world["run_id"]
    before = copy.deepcopy(lifecycle.get_assignment(run_id))
    task = lifecycle.get_task(run_id)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/formula-candidate",
        json={
            "question_id": world["question_id"],
            "source_step_id": "source-1",
            "cell": "B3",
            "expected_task_version": task["task_version"] - 1,
        })
    assert response.status_code == 409, response.text
    assert world["evaluator_calls"] == []
    assert lifecycle.get_assignment(run_id) == before
    assert world["question_id"] in {
        item["question_id"] for item in open_unresolved_questions(
            lifecycle.get_task(run_id))}


def test_formula_candidate_invalid_candidate_is_refused_without_evaluation(
        route_env, tmp_path, monkeypatch):
    from core.task_lifecycle import open_unresolved_questions

    world = _formula_candidate_world(route_env, tmp_path, monkeypatch)
    lifecycle = route_env["lifecycle"]
    run_id = world["run_id"]
    before = copy.deepcopy(lifecycle.get_assignment(run_id))
    task = lifecycle.get_task(run_id)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/formula-candidate",
        json={
            "question_id": world["question_id"],
            "source_step_id": "source-1",
            "cell": "Z99",
            "expected_task_version": task["task_version"],
        })
    assert response.status_code == 409, response.text
    assert world["evaluator_calls"] == []
    assert lifecycle.get_assignment(run_id) == before
    assert world["question_id"] in {
        item["question_id"] for item in open_unresolved_questions(
            lifecycle.get_task(run_id))}


@pytest.mark.parametrize("error_code", [
    "no_suitable_configured_model",
    "pin_failed",
    "provider_failure",
])
def test_advance_configuration_pause_resumes_without_idle_work_charge(
        route_env, tmp_path, monkeypatch, error_code):
    from core.employee_adaptation import WorkAdaptationProposal
    from tests.test_employee_work_requests import (
        _quote_request, _verified_quote_evidence,
    )

    read = bind_applied_read(
        _verified_quote_evidence(), _route_source_authority(tmp_path),
        "heldout-prices.json")
    teaching = new_teaching_snapshot(revision="route-config-pause-1")
    teaching["terms"] = {
        "currency": "USD", "freight": "20.00", "tax_basis": "none",
    }
    plan = new_assignment(
        objective="Quote the accepted customer request",
        employee_id="owner-1", workspace_id="ws-1", tenant_id="tenant-1",
        teaching_snapshot=teaching, steps=[read],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[
            {"kind": "required_work_complete", "required": True},
            {"criterion_id": "employee_result:objective",
             "kind": "employee_result", "required": True,
             "verifier": "employee_result"},
        ])
    record = route_env["executor"].create_assignment(
        "conv-route-config-pause", plan["objective"], assignment=plan)
    run_id = record["run_id"]

    async def blocked_adaptation(
        _context, observations, *, assignment, **_kwargs,
    ):
        return {
            "proposal": WorkAdaptationProposal(
                decision="retain",
                reason="model configuration is required before replanning",
                observation_ids=[observations[0]["observation_id"]],
            ).model_dump(),
            "source": "model",
            "technical_fallback": False,
            "errors": ["no configured model was eligible"],
            "routing": {
                "mode": "pinned",
                "requested_route": {
                    "provider": "local", "model": "weak-candidate"},
                "served_route": None,
                "resolved_model": None,
                "profile": {
                    "name": "employee_work_adaptation",
                    "version": "2026-11-04.1",
                },
                "error": {
                    "code": error_code,
                    "detail": "no configured model for adaptation",
                },
            },
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", blocked_adaptation)
    executor = route_env["executor"]
    now = [executor.clock()]
    monkeypatch.setattr(executor, "clock", lambda: now[0])
    monkeypatch.setattr(
        "core.assignment_executor._utc_now_iso",
        lambda: executor._clock_iso(now[0]))
    monkeypatch.setattr(
        "api.assignment_routes._executor",
        lambda *_args, **_kwargs: executor)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())

    response = route_env["client"].post(
        f"/api/assignments/{run_id}/advance",
        json={"use_model": True, "deadline_seconds": 30})
    assert response.status_code == 200, response.text

    paused = route_env["client"].get(
        f"/api/assignments/{run_id}").json()
    if error_code == "provider_failure":
        assert paused["employee_routing"]["error"]["code"] == error_code
        assert not paused["assignment"]["budget"].get("idle_open")
        return
    assert paused["assignment"]["status"] == "blocked"
    paused_budget = paused["assignment"]["budget"]
    assert paused_budget["idle_open"]["reason"] == (
        "waiting for model configuration")
    working_seconds = paused_budget["working_seconds"]
    paused_seconds = paused_budget["paused_seconds"]

    now[0] += 3600
    waited = route_env["client"].get(
        f"/api/assignments/{run_id}").json()
    assert waited["assignment"]["status"] == "blocked"
    waited_budget = waited["assignment"]["budget"]
    assert waited_budget["working_seconds"] == pytest.approx(
        working_seconds, abs=1)
    assert waited_budget["paused_seconds"] == pytest.approx(
        paused_seconds + 3600, abs=1)

    response = route_env["client"].post(
        f"/api/assignments/{run_id}/advance",
        json={"use_model": True, "deadline_seconds": 30})
    assert response.status_code == 200, response.text
    retried = route_env["client"].get(
        f"/api/assignments/{run_id}").json()
    assert retried["assignment"]["status"] == "blocked"

    now[0] += 1200

    async def working_adaptation(
        _context, observations, *, assignment, **_kwargs,
    ):
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason="the accepted rows support an exact quote",
                observation_ids=[observations[0]["observation_id"]],
                work_request=_quote_request()).model_dump(),
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", working_adaptation)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/advance",
        json={"use_model": True, "deadline_seconds": 30})
    assert response.status_code == 200, response.text
    internal = route_env["lifecycle"].get_assignment(run_id)
    assert internal["budget"]["paused_seconds"] == pytest.approx(
        4800, abs=1)
    calculate = next(
        step for step in internal["steps"]
        if step["adapter"] == "quote.calculate")
    assert calculate["status"] == "applied"
    assert calculate["result"]["value"] == "370.00"
    fresh = route_env["client"].get(
        f"/api/assignments/{run_id}").json()
    budget = fresh["assignment"]["budget"]
    assert not budget.get("idle_open")
    idle_intervals = budget.get("idle_intervals") or {}
    assert len(idle_intervals) == 2
    assert all(
        item["reason"] == "waiting for model configuration"
        for item in idle_intervals.values())
    assert all(
        item["closed_by"] == "model planning resumed"
        for item in idle_intervals.values())
    assert budget["paused_seconds"] == pytest.approx(4800, abs=1)


def test_public_research_attaches_sources_to_the_open_mentor_question(
        route_env, tmp_path, monkeypatch):
    from integrations.mcp_service import mcp_service

    world = _formula_candidate_world(route_env, tmp_path, monkeypatch)
    client = route_env["client"]
    lifecycle = route_env["lifecycle"]
    run_id = world["run_id"]
    question_id = world["question_id"]
    query = "public manufacturer specifications"
    calls = []

    async def search(*, query, tenant_id, include_domains, evidence_only):
        calls.append((query, tenant_id, include_domains, evidence_only))
        return {"results": [{
            "url": "https://example.org/specification",
            "title": "Manufacturer specification",
            "content": "A public product specification.",
        }, {
            "url": "https://example.org.other-domain.net/specification",
            "title": "Out-of-scope publisher",
            "content": "This excerpt must be filtered out.",
        }]}

    monkeypatch.setattr(mcp_service, "web_search", search)
    detail_url = f"/api/assignments/{run_id}"
    before = client.get(detail_url).json()
    assert before["can_research_questions"] is True
    body = {
        "public_query": query,
        "publisher_domain": "example.org",
        "expected_task_version": lifecycle.get_task(run_id)["task_version"],
    }
    route = f"{detail_url}/gaps/{question_id}/research"
    response = client.post(route, json=body)
    assert response.status_code == 200, response.text
    assert len(response.json()["sources"]) == 1
    assert response.json()["sources"][0]["url"] == "https://example.org/specification"
    detail = client.get(detail_url).json()
    gap = next(item for item in detail["open_gaps"] if item["question_id"] == question_id)
    assert gap["status"] == "open"
    assert gap["research_evidence"][-1] == response.json()
    assert client.post(route, json=body).status_code == 409
    assert len(calls) == 1 and calls[0][0] == query and calls[0][1]
    assert calls[0][2:] == (["example.org"], True)


def _default_scope_research_world(route_env):
    from api import assignment_routes as routes
    from core.task_lifecycle import add_unresolved_questions

    runs = GoalRunService(
        workspace_id="default", tenant_id="default",
        session_factory=route_env["factory"])
    goals = GoalService(
        workspace_id="default", tenant_id="default",
        session_factory=route_env["factory"])
    lifecycle = TaskLifecycle(runs, goals)
    executor = AssignmentExecutor(lifecycle)
    plan, _formulas = _freight_candidate_plan()
    plan["workspace_id"] = "default"
    plan["tenant_id"] = "default"
    record = executor.create_assignment(
        f"conv-default-research-{uuid.uuid4().hex[:8]}",
        plan["objective"],
        assignment=plan,
        employee_id="lead-1",
        workspace_id="default",
        tenant_id="default",
    )
    run_id = record["run_id"]
    question = routes._quote_freight_question(plan)
    added = add_unresolved_questions(lifecycle, run_id, [question])
    assert added and added[0].get("question_id")
    return run_id, added[0]["question_id"], lifecycle


def _add_research_user(
        route_env, *, user_id, email, role, workspace_id, tenant_id):
    user = User(
        id=user_id, email=email, hashed_password="x",
        first_name="R", last_name="User", role=role, status="active",
        workspace_id=workspace_id, tenant_id=tenant_id, is_active=True)
    route_env["db"].add(user)
    route_env["db"].commit()
    return user


def test_default_bootstrap_admin_can_research_default_run_with_explicit_scope(
        route_env, monkeypatch):
    from integrations.mcp_service import mcp_service

    run_id, question_id, lifecycle = _default_scope_research_world(route_env)
    admin = _add_research_user(
        route_env, user_id="bootstrap-admin", email="admin@example.com",
        role="workspace_admin", workspace_id=None, tenant_id=None)
    route_env["current"]["user"] = admin
    query = "exact approved public manufacturing standard"
    calls = []

    async def search(*, query, tenant_id, include_domains, evidence_only):
        calls.append((query, tenant_id, include_domains, evidence_only))
        return {"results": [{
            "url": "https://example.org/default-guide",
            "title": "Default guide",
            "content": "A public guide for the default workspace.",
        }]}

    monkeypatch.setattr(mcp_service, "web_search", search)
    detail_url = f"/api/assignments/{run_id}"
    before = lifecycle.get_task(run_id)
    detail = route_env["client"].get(detail_url)
    assert detail.status_code == 200, detail.text
    assert detail.json()["can_research_questions"] is True
    response = route_env["client"].post(
        f"{detail_url}/gaps/{question_id}/research",
        json={
            "public_query": query,
            "publisher_domain": "example.org",
            "expected_task_version": before["task_version"],
        },
    )
    assert response.status_code == 200, response.text
    assert calls == [(query, "default", ["example.org"], True)]
    assert response.json()["sources"][0]["url"] == (
        "https://example.org/default-guide")
    after = lifecycle.get_task(run_id)
    assert after["operations"] == before["operations"]
    assert after["assignment"] == before["assignment"]
    gap = next(
        item for item in route_env["client"].get(detail_url).json()[
            "open_gaps"]
        if item["question_id"] == question_id)
    assert gap["status"] == "open"
    assert gap["research_evidence"][-1] == response.json()


def test_unbound_non_bootstrap_cannot_research_default_run(
        route_env, monkeypatch):
    from integrations.mcp_service import mcp_service

    run_id, question_id, lifecycle = _default_scope_research_world(route_env)
    calls = []

    async def search(**kwargs):
        calls.append(kwargs)
        raise AssertionError("provider must not be called")

    monkeypatch.setattr(mcp_service, "web_search", search)
    detail_url = f"/api/assignments/{run_id}"
    before = lifecycle.get_task(run_id)
    unbound_users = [
        _add_research_user(
            route_env, user_id="unbound-admin",
            email="unbound-admin@example.com", role="workspace_admin",
            workspace_id=None, tenant_id=None),
        _add_research_user(
            route_env, user_id="partial-admin",
            email="partial-admin@example.com", role="workspace_admin",
            workspace_id="default", tenant_id=None),
    ]
    for user in unbound_users:
        route_env["current"]["user"] = user
        detail = route_env["client"].get(detail_url)
        assert detail.status_code == 200, detail.text
        assert detail.json()["can_research_questions"] is False
        response = route_env["client"].post(
            f"{detail_url}/gaps/{question_id}/research",
            json={
                "public_query": "exact approved public query",
                "expected_task_version": before["task_version"],
            },
        )
        assert response.status_code == 403, response.text
        assert response.json()["detail"] == "Assignment scope unavailable"
    assert calls == []
    after = lifecycle.get_task(run_id)
    assert after["task_version"] == before["task_version"]
    assert after["task_revision"] == before["task_revision"]


def test_explicit_nondefault_bootstrap_email_keeps_its_own_scope(
        route_env, monkeypatch):
    from integrations.mcp_service import mcp_service

    run_id, question_id, lifecycle = _default_scope_research_world(route_env)
    explicit = _add_research_user(
        route_env, user_id="explicit-admin", email="admin@example.com",
        role="workspace_admin", workspace_id="ws-2", tenant_id="tenant-2")
    route_env["current"]["user"] = explicit
    calls = []

    async def search(**kwargs):
        calls.append(kwargs)
        raise AssertionError("provider must not be called")

    monkeypatch.setattr(mcp_service, "web_search", search)
    detail_url = f"/api/assignments/{run_id}"
    before = lifecycle.get_task(run_id)
    assert route_env["client"].get(detail_url).status_code == 404
    response = route_env["client"].post(
        f"{detail_url}/gaps/{question_id}/research",
        json={
            "public_query": "exact approved public query",
            "expected_task_version": before["task_version"],
        },
    )
    assert response.status_code == 404, response.text
    assert calls == []
    after = lifecycle.get_task(run_id)
    assert after["task_version"] == before["task_version"]


def test_public_research_bounds_unicode_sources_and_keeps_urls_exact(
        route_env, tmp_path, monkeypatch):
    from integrations.mcp_service import mcp_service

    world = _formula_candidate_world(route_env, tmp_path, monkeypatch)
    run_id = world["run_id"]
    question_id = world["question_id"]
    lifecycle = route_env["lifecycle"]
    urls = [
        "https://example.org/" + f"{index}-" + "é" * 1880
        for index in range(5)
    ]
    calls = []

    async def search(*, query, tenant_id, include_domains, evidence_only):
        calls.append((query, tenant_id, include_domains, evidence_only))
        return {"results": [{
            "url": url,
            "title": f"Unicode guide {index}",
            "content": "A public excerpt for the reviewer.",
        } for index, url in enumerate(urls)]}

    monkeypatch.setattr(mcp_service, "web_search", search)
    detail_url = f"/api/assignments/{run_id}"
    before = lifecycle.get_task(run_id)
    query = "exact approved public unicode query"
    response = route_env["client"].post(
        f"{detail_url}/gaps/{question_id}/research",
        json={
            "public_query": query,
            "publisher_domain": "example.org",
            "expected_task_version": before["task_version"],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert 1 <= len(body["sources"]) < 5
    assert [source["url"] for source in body["sources"]] == (
        urls[:len(body["sources"])])
    assert calls == [(query, "tenant-1", ["example.org"], True)]
    detail = route_env["client"].get(detail_url).json()
    gap = next(
        item for item in detail["open_gaps"]
        if item["question_id"] == question_id)
    saved = gap["research_evidence"][-1]
    assert saved == body
    assert [source["url"] for source in saved["sources"]] == (
        urls[:len(saved["sources"])])
    assert len(json.dumps(
        saved, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True).encode("utf-8")) <= 16 * 1024
    assert gap["status"] == "open"
    after = lifecycle.get_task(run_id)
    assert after["operations"] == before["operations"]
    assert after["assignment"] == before["assignment"]


def test_public_research_evidence_size_is_not_reported_as_stale(
        route_env, tmp_path, monkeypatch):
    from core import public_research

    world = _formula_candidate_world(route_env, tmp_path, monkeypatch)
    run_id = world["run_id"]
    question_id = world["question_id"]
    lifecycle = route_env["lifecycle"]
    before = lifecycle.get_task(run_id)
    oversized = {
        "status": "sources_found",
        "notice": "Review notice.",
        "sources": [{
            "url": "https://example.org/" + f"{index}-" + "é" * 1880,
            "title": "Guide",
            "publisher_host": "example.org",
            "excerpt": "Public excerpt.",
        } for index in range(5)],
    }

    async def search(*args, **kwargs):
        return oversized

    monkeypatch.setattr(public_research, "search_public_citations", search)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/gaps/{question_id}/research",
        json={
            "public_query": "exact approved public query",
            "expected_task_version": before["task_version"],
        },
    )
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "research_evidence_too_large"
    assert "16 KiB" in detail["message"]
    assert "changed" not in detail["message"].lower()
    after = lifecycle.get_task(run_id)
    assert after["task_version"] == before["task_version"]
    assert after["task_revision"] == before["task_revision"]


def test_public_research_stale_version_conflict_skips_provider(
        route_env, tmp_path, monkeypatch):
    from integrations.mcp_service import mcp_service

    world = _formula_candidate_world(route_env, tmp_path, monkeypatch)
    run_id = world["run_id"]
    question_id = world["question_id"]
    lifecycle = route_env["lifecycle"]
    calls = []

    async def search(**kwargs):
        calls.append(kwargs)
        raise AssertionError("provider must not be called")

    monkeypatch.setattr(mcp_service, "web_search", search)
    before = lifecycle.get_task(run_id)
    response = route_env["client"].post(
        f"/api/assignments/{run_id}/gaps/{question_id}/research",
        json={
            "public_query": "exact approved public query",
            "expected_task_version": before["task_version"] - 1,
        },
    )
    assert response.status_code == 409, response.text
    assert "Refresh the assignment" in response.json()["detail"]
    assert calls == []
    after = lifecycle.get_task(run_id)
    assert after["task_version"] == before["task_version"]
    assert after["task_revision"] == before["task_revision"]
def test_public_research_assignment_start_exposes_exact_query_for_review(
    route_env, monkeypatch,
):
    from unittest.mock import AsyncMock
    from integrations.mcp_service import mcp_service

    url = "https://example.org/service"
    search = AsyncMock(return_value={"results": [{
        "url": url, "title": "Service reference", "content": "Published service procedure.",
    }]})
    monkeypatch.setattr(mcp_service, "web_search", search)
    agent_id = _teaching_agent(
        route_env, "Public evidence employee", "Arial", "reviewer")
    query = "Synthetic vendor service manual"
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Find the published service manual",
        "agent_id": agent_id,
        "authorized_actions": ["retrieve"],
        "public_search": {"query": query, "publisher_domain": "example.org"},
    })
    assert response.status_code == 200, response.text
    result = response.json()["assignment"]
    assignment = result["assignment"]
    step = next(step for step in assignment["steps"] if step["step_id"] == "public-search")
    assert step["status"] == "awaiting_approval"
    assert step["public_search_preview"] == {
        "query": query, "publisher_domain": "example.org",
    }
    search.assert_not_awaited()
    approved = route_env["client"].post(
        f"/api/assignments/{result['run_id']}/approve/public-search",
        json={"note": "Approve the synthetic public query"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["assignment"]["assignment"]["status"] == "completed"
    assert search.await_count == 1
    assert search.await_args.kwargs["query"] == query
    assert search.await_args.kwargs["include_domains"] == ["example.org"]
