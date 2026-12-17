"""Owner-scoped audit reads + correction-request linkage (F1/F2/F3).

Real SQLite tables + a real bearer JWT (``core.auth.get_current_user`` runs
against the same overridden session). The route still re-reads the ``User``
row, so a stale token/role/workspace is never authority.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api import audit_routes, reasoning_routes
from core.auth import create_access_token, get_current_user
from core.database import get_db as core_get_db
from core.models import (
    AgentExecution,
    AgentFeedback,
    AgentLearning,
    AgentReasoningStep,
    AgentRegistry,
    AuditLog,
    CanvasContext,
    RevokedToken,
    TokenUsage,
    User,
    UserRole,
    UserStatus,
)


def _event(
    *,
    row_id: str,
    user_id: str | None,
    workspace_id: str | None,
    execution_id: str | None,
    action: str = "tool:read",
    agent_id: str | None = "agent-ws1",
    event_type: str = "agent_action",
    success: bool = True,
    metadata: dict | None = None,
) -> AuditLog:
    meta = dict(metadata or {})
    if agent_id:
        meta.setdefault("agent_id", agent_id)
    if execution_id:
        meta["agent_execution_id"] = execution_id
    return AuditLog(
        id=row_id,
        event_type=event_type,
        security_level="low",
        threat_level="none",
        timestamp=datetime.now(timezone.utc),
        user_id=user_id,
        workspace_id=workspace_id,
        resource=agent_id,
        action=action,
        description=f"event {action}",
        metadata_json=json.dumps(meta),
        success=success,
    )


@pytest.fixture()
def audit_app(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    # Tripwire: this suite must never write to the live dev DB. The fixture
    # owns an in-memory engine; a URL change here is a test bug, not a target.
    assert "memory" in str(engine.url).lower()
    for table in (
        User.__table__,
        RevokedToken.__table__,
        AgentRegistry.__table__,
        AgentExecution.__table__,
        AgentReasoningStep.__table__,
        AgentFeedback.__table__,
        AgentLearning.__table__,
        TokenUsage.__table__,
        AuditLog.__table__,
        CanvasContext.__table__,
    ):
        table.create(engine, checkfirst=True)

    session = sessionmaker(bind=engine)()
    session.add_all([
        User(
            id="member", email="member@test.local", first_name="M",
            last_name="B", hashed_password="h", role=UserRole.MEMBER.value,
            status=UserStatus.ACTIVE.value, workspace_id="ws-1", tenant_id="t-1",
        ),
        User(
            id="member2", email="member2@test.local", first_name="M",
            last_name="2", hashed_password="h", role=UserRole.MEMBER.value,
            status=UserStatus.ACTIVE.value, workspace_id="ws-1", tenant_id="t-1",
        ),
        User(
            id="lead", email="lead@test.local", first_name="L",
            last_name="D", hashed_password="h", role=UserRole.TEAM_LEAD.value,
            status=UserStatus.ACTIVE.value, workspace_id="ws-1", tenant_id="t-1",
        ),
        User(
            id="foreign", email="foreign@test.local", first_name="F",
            last_name="W", hashed_password="h", role=UserRole.MEMBER.value,
            status=UserStatus.ACTIVE.value, workspace_id="ws-2", tenant_id="t-2",
        ),
        User(
            id="personal", email="personal@test.local", first_name="P",
            last_name="N", hashed_password="h", role=UserRole.MEMBER.value,
            status=UserStatus.ACTIVE.value, workspace_id=None, tenant_id=None,
        ),
        User(
            id="gone", email="gone@test.local", first_name="G",
            last_name="X", hashed_password="h", role=UserRole.MEMBER.value,
            status=UserStatus.SUSPENDED.value, workspace_id="ws-1", tenant_id="t-1",
        ),
        AgentRegistry(
            id="agent-1", name="Bookkeeper", category="Finance",
            module_path="agents.bookkeeper", class_name="Bookkeeper",
            workspace_id=None, tenant_id=None,
        ),
        # Reviewed employees in a REAL workspace: the registry is keyed by
        # workspace_id, and the tenant is a separate account key. The ids
        # deliberately differ so a tenant/workspace swap cannot pass.
        AgentRegistry(
            id="agent-ws1", name="Workspace Bookkeeper", category="Finance",
            module_path="agents.workspace_bookkeeper",
            class_name="WorkspaceBookkeeper",
            workspace_id="ws-1", tenant_id="t-1",
        ),
        AgentRegistry(
            id="agent-ws2", name="Foreign Bookkeeper", category="Finance",
            module_path="agents.foreign_bookkeeper",
            class_name="ForeignBookkeeper",
            workspace_id="ws-2", tenant_id="t-2",
        ),
        # Existing shared/legacy registry forms a real-workspace member can
        # still act on. ``default`` is the Personal-Edition shared alias.
        AgentRegistry(
            id="agent-default", name="Default Shared Bookkeeper",
            category="Finance",
            module_path="agents.default_shared_bookkeeper",
            class_name="DefaultSharedBookkeeper",
            workspace_id="default", tenant_id="default",
        ),
        # Own workspace but a FOREIGN tenant: the workspace matches, the
        # account key does not, so the shared reader must still refuse it.
        AgentRegistry(
            id="agent-ws1-t2", name="Wrong Tenant Bookkeeper",
            category="Finance",
            module_path="agents.wrong_tenant_bookkeeper",
            class_name="WrongTenantBookkeeper",
            workspace_id="ws-1", tenant_id="t-2",
        ),
    ])
    session.add_all([
        _event(row_id="ev-member-start", user_id="member", workspace_id="ws-1",
               execution_id="exec-member", action="execution_start",
               metadata={"task_input": "reconcile Q3"}),
        _event(row_id="ev-member-tool", user_id="member", workspace_id="ws-1",
               execution_id="exec-member",
               metadata={"args": {"api_key": "sk-live-SECRET-VALUE", "q": "payroll"}}),
        _event(row_id="ev-other", user_id="member2", workspace_id="ws-1",
               execution_id="exec-other",
               metadata={"prompt_excerpt": "OTHER-USER-PROMPT"}),
        _event(row_id="ev-foreign", user_id="foreign", workspace_id="ws-2",
               execution_id="exec-foreign", agent_id="agent-ws2",
               metadata={"prompt_excerpt": "FOREIGN-WORKSPACE-PROMPT"}),
        _event(row_id="ev-unbound", user_id=None, workspace_id="default",
               execution_id="exec-unbound",
               metadata={"prompt_excerpt": "UNBOUND-HISTORICAL-ROW"}),
        _event(row_id="ev-personal", user_id="personal", workspace_id="default",
               execution_id="exec-personal", agent_id="agent-1",
               metadata={"task_input": "personal task"}),
        _event(row_id="ev-member-llm", user_id="member", workspace_id="ws-1",
               execution_id="exec-member", event_type="llm_call",
               action="llm_call:tier:auto",
               metadata={"model": "tier:auto", "provider": "route"}),
    ])
    session.add_all([
        AgentExecution(id="exec-member", agent_id="agent-ws1",
                       workspace_id="ws-1", tenant_id="t-1", status="completed",
                       metadata_json={}),
        AgentExecution(id="exec-other", agent_id="agent-ws1",
                       workspace_id="ws-1", tenant_id="t-1", status="completed"),
        AgentExecution(id="exec-foreign", agent_id="agent-ws2",
                       workspace_id="ws-2", tenant_id="t-2", status="completed"),
        AgentExecution(id="legacy-ws1", agent_id="agent-ws1",
                       workspace_id="ws-1", tenant_id="t-1", status="completed",
                       input_summary="legacy run"),
    ])
    session.add_all([
        AgentReasoningStep(
            id=str(uuid.uuid4()), execution_id="exec-member", step_number=0,
            step_type="action", requested_model="requested-x",
            resolved_model="served-y", verified="verified",
            verification_evidence="db read-back matched",
        ),
        AgentReasoningStep(
            id=str(uuid.uuid4()), execution_id="exec-member", step_number=1,
            step_type="action", verified="unverified",
        ),
        TokenUsage(
            id=str(uuid.uuid4()), execution_id="exec-member", agent_id="agent-1",
            workspace_id="ws-1", tenant_id="t-1", cost_usd=0.02,
            pricing_status="priced", total_tokens=10,
        ),
        TokenUsage(
            id=str(uuid.uuid4()), execution_id="exec-member", agent_id="agent-1",
            workspace_id="ws-1", tenant_id="t-1", cost_usd=None,
            pricing_status="unknown", total_tokens=5,
        ),
        TokenUsage(
            id=str(uuid.uuid4()), execution_id="exec-other", agent_id="agent-1",
            workspace_id="ws-1", tenant_id="t-1", cost_usd=0.5,
            pricing_status="priced", total_tokens=100,
        ),
    ])
    session.commit()

    app = FastAPI()
    app.include_router(audit_routes.router)
    app.include_router(reasoning_routes.router)
    app.dependency_overrides[core_get_db] = lambda: session

    # The audit writer intentionally opens its OWN durable session. Point that
    # at this in-memory test world so the correction receipt is readable here
    # (production uses the real engine; no test row can reach it).
    from contextlib import contextmanager
    import core.database as core_database

    @contextmanager
    def _audit_session():
        yield session

    monkeypatch.setattr(core_database, "get_db_session", _audit_session)

    client = TestClient(app)
    yield SimpleNamespace(client=client, app=app, session=session, engine=engine)
    session.close()
    engine.dispose()


def _token(session, user_id: str) -> str:
    user = session.query(User).filter(User.id == user_id).one()
    return create_access_token({"sub": user.id}, user=user)


def _headers(session, user_id: str) -> dict:
    return {"Authorization": f"Bearer {_token(session, user_id)}"}


def _ids(resp) -> set:
    return {item["id"] for item in resp.json().get("items", [])}


# --------------------------------------------------------------------------- #
# F1: one general read scope for all four endpoints
# --------------------------------------------------------------------------- #
def test_member_reads_own_events_only_and_secrets_are_redacted(audit_app):
    resp = audit_app.client.get(
        "/api/audit/events", headers=_headers(audit_app.session, "member"))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    ids = _ids(resp)
    assert {"ev-member-start", "ev-member-tool", "ev-member-llm"} <= ids
    assert "ev-other" not in ids
    assert "ev-foreign" not in ids
    assert "ev-unbound" not in ids
    assert "ev-personal" not in ids
    assert body["read_scope"]["kind"] == "owner"
    # Read-side redaction reuses the existing helpers; no secret is echoed.
    assert "sk-live-SECRET-VALUE" not in resp.text
    tool = next(i for i in body["items"] if i["id"] == "ev-member-tool")
    assert "api_key" not in tool["metadata"]


def test_member_timeline_requires_provable_ownership(audit_app):
    ok = audit_app.client.get(
        "/api/audit/executions/exec-member",
        headers=_headers(audit_app.session, "member"),
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert {event["id"] for event in body["events"]} == {
        "ev-member-start", "ev-member-tool", "ev-member-llm"}
    assert "OTHER-USER-PROMPT" not in ok.text
    assert "FOREIGN-WORKSPACE-PROMPT" not in ok.text

    for foreign_execution in (
        "exec-other",          # same workspace, other user's run
        "exec-foreign",        # other workspace
        "exec-unbound",        # unbound historical rows
        "legacy-ws1",          # AgentExecution only, no ownership evidence
    ):
        resp = audit_app.client.get(
            f"/api/audit/executions/{foreign_execution}",
            headers=_headers(audit_app.session, "member"),
        )
        assert resp.status_code == 404, (foreign_execution, resp.text)


def test_member_execution_list_and_summary_are_owner_scoped(audit_app):
    headers = _headers(audit_app.session, "member")
    executions = audit_app.client.get("/api/audit/executions", headers=headers)
    assert executions.status_code == 200
    body = executions.json()
    assert [item["execution_id"] for item in body["items"]] == ["exec-member"]
    assert body["read_scope"]["kind"] == "owner"

    summary = audit_app.client.get("/api/audit/summary", headers=headers)
    assert summary.status_code == 200
    assert summary.json()["total_events"] == 3
    assert summary.json()["read_scope"]["kind"] == "owner"


def test_supervisor_is_workspace_scoped_not_global(audit_app):
    headers = _headers(audit_app.session, "lead")
    events = audit_app.client.get("/api/audit/events", headers=headers)
    assert events.status_code == 200
    ids = _ids(events)
    assert {"ev-member-start", "ev-other"} <= ids
    assert "ev-foreign" not in ids
    assert events.json()["read_scope"]["kind"] == "workspace"

    own_workspace_foreign_user = audit_app.client.get(
        "/api/audit/executions/exec-other", headers=headers)
    assert own_workspace_foreign_user.status_code == 200
    other_workspace = audit_app.client.get(
        "/api/audit/executions/exec-foreign", headers=headers)
    assert other_workspace.status_code == 404
    # Legacy fallback stays available to a supervisor in the same workspace.
    fallback = audit_app.client.get(
        "/api/audit/executions/legacy-ws1", headers=headers)
    assert fallback.status_code == 200
    assert fallback.json()["found_events"] is False

    summary = audit_app.client.get("/api/audit/summary", headers=headers)
    assert summary.status_code == 200
    # ws-1 rows only: member start + member tool + other + member llm.
    assert summary.json()["total_events"] == 4


def test_cross_workspace_member_cannot_read_by_guess(audit_app):
    resp = audit_app.client.get(
        "/api/audit/executions/exec-member",
        headers=_headers(audit_app.session, "foreign"),
    )
    assert resp.status_code == 404
    resp = audit_app.client.get(
        "/api/audit/events", headers=_headers(audit_app.session, "foreign"))
    assert resp.status_code == 200
    assert _ids(resp) == {"ev-foreign"}


def test_stale_client_role_and_owner_fields_are_not_authority(audit_app):
    stale = SimpleNamespace(id="member", role=UserRole.SUPER_ADMIN.value,
                            workspace_id="ws-2", tenant_id="t-2")
    audit_app.app.dependency_overrides[get_current_user] = lambda: stale
    try:
        resp = audit_app.client.get("/api/audit/events")
        assert resp.status_code == 200
        assert _ids(resp) == {"ev-member-start", "ev-member-tool", "ev-member-llm"}
        assert "ev-foreign" not in _ids(resp)
        assert resp.json()["read_scope"]["kind"] == "owner"
    finally:
        audit_app.app.dependency_overrides.pop(get_current_user, None)


def test_deactivated_account_is_refused_by_fresh_authority(audit_app):
    stale = SimpleNamespace(id="gone", role=UserRole.TEAM_LEAD.value,
                            workspace_id="ws-1", tenant_id="t-1")
    audit_app.app.dependency_overrides[get_current_user] = lambda: stale
    try:
        resp = audit_app.client.get("/api/audit/events")
        assert resp.status_code == 403
        assert resp.json()["detail"]["code"] == "ACCOUNT_NOT_ACTIVE"
    finally:
        audit_app.app.dependency_overrides.pop(get_current_user, None)


def test_nonexistent_actor_is_401(audit_app):
    stale = SimpleNamespace(id="does-not-exist")
    audit_app.app.dependency_overrides[get_current_user] = lambda: stale
    try:
        assert audit_app.client.get("/api/audit/events").status_code == 401
    finally:
        audit_app.app.dependency_overrides.pop(get_current_user, None)


def test_execution_id_wildcards_do_not_broaden(audit_app):
    headers = _headers(audit_app.session, "lead")
    for value in ("%", "exec-1%", "exec%member", "exec/member", "exec-member["):
        resp = audit_app.client.get(
            "/api/audit/events", params={"execution_id": value}, headers=headers)
        assert resp.status_code == 422, (value, resp.text)
    for path in ("exec-member%25", "%25", "exec-member%25%25"):
        resp = audit_app.client.get(
            f"/api/audit/executions/{path}", headers=headers)
        assert resp.status_code == 404, (path, resp.text)
    # Exact match does not include the longer prefix-sharing id.
    audit_app.session.add(_event(
        row_id="ev-prefix", user_id="member", workspace_id="ws-1",
        execution_id="exec-member-extra", action="execution_start"))
    audit_app.session.commit()
    exact = audit_app.client.get(
        "/api/audit/executions/exec-member", headers=headers)
    assert "ev-prefix" not in {e["id"] for e in exact.json()["events"]}


def test_personal_default_semantics_and_no_global_default_bypass(audit_app):
    personal_headers = _headers(audit_app.session, "personal")
    resp = audit_app.client.get("/api/audit/events", headers=personal_headers)
    assert resp.status_code == 200
    ids = _ids(resp)
    assert ids == {"ev-personal"}
    assert "ev-unbound" not in ids

    # A real-workspace member never inherits the shared default bucket.
    resp = audit_app.client.get(
        "/api/audit/events", headers=_headers(audit_app.session, "member"))
    assert "ev-personal" not in _ids(resp)
    assert "ev-unbound" not in _ids(resp)


# --------------------------------------------------------------------------- #
# F2: correction request is linked, truthful and never applied
# --------------------------------------------------------------------------- #
def _correction_payload(**overrides) -> dict:
    payload = {
        "agent_id": "agent-ws1",
        "run_id": "exec-member",
        "step_index": 1,
        "step_content": {"step": 1, "thought": "wrong tool args"},
        "feedback_type": "thumbs_down",
        "comment": "Wrong report opened",
        "execution_id": "exec-member",
        "subject_audit_id": "ev-member-tool",
        "subject_step_number": 1,
        "correction_requested": True,
        "correction_reason": "Wrong action taken",
    }
    payload.update(overrides)
    return payload


def test_correction_request_links_feedback_to_actual_audit_subject(audit_app):
    headers = _headers(audit_app.session, "member")
    resp = audit_app.client.post(
        "/api/reasoning/feedback", json=_correction_payload(), headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["correction_status"] == "recorded"
    assert data["applied"] is False
    assert data["verified"] is False
    assert data["correction_audit_id"]

    feedback = (
        audit_app.session.query(AgentFeedback)
        .filter(AgentFeedback.id == data["feedback_id"])
        .one()
    )
    assert feedback.user_id == "member"
    assert feedback.agent_execution_id == "exec-member"

    receipt = (
        audit_app.session.query(AuditLog)
        .filter(AuditLog.id == data["correction_audit_id"])
        .one()
    )
    assert receipt.action == "correction_requested"
    assert receipt.user_id == "member"
    assert receipt.workspace_id == "ws-1"
    meta = json.loads(receipt.metadata_json)
    assert meta["feedback_id"] == data["feedback_id"]
    assert meta["subject_audit_id"] == "ev-member-tool"
    assert meta["subject_execution_id"] == "exec-member"
    assert meta["applied"] is False
    assert meta["verified"] is False
    assert meta["status"] == "requested"

    # The timeline shows the receipt inline, still as requested — not applied.
    timeline = audit_app.client.get(
        "/api/audit/executions/exec-member", headers=headers)
    receipt_event = next(
        e for e in timeline.json()["events"]
        if e["action"] == "correction_requested")
    assert receipt_event["correction"]["applied"] is False
    assert receipt_event["correction"]["verified"] is False
    assert receipt_event["correction"]["feedback_id"] == data["feedback_id"]


def test_real_workspace_correction_links_feedback_and_denies_cross_workspace(
    audit_app,
):
    """2026-11-17 correction-writer scope regression.

    The audited run, the actor and the reviewed employee all live in a REAL
    workspace (``ws-1``), never the Personal-Edition ``default`` bucket.
    ``AgentRegistry`` is keyed by ``workspace_id``; ``tenant_id`` is a
    separate account key, so the two values differ here. The correction
    writer must use the already-revalidated actor workspace rather than the
    service's default scope (which cannot see this agent at all).
    """
    session = audit_app.session
    member = session.query(User).filter(User.id == "member").one()
    agent = (
        session.query(AgentRegistry)
        .filter(AgentRegistry.id == "agent-ws1")
        .one()
    )
    assert member.workspace_id == agent.workspace_id == "ws-1"
    assert member.tenant_id == agent.tenant_id == "t-1"
    assert member.workspace_id != member.tenant_id
    assert "default" not in (member.workspace_id, member.tenant_id)

    before_feedback = session.query(AgentFeedback).count()
    before_receipts = _correction_receipt_count(session)

    resp = audit_app.client.post(
        "/api/reasoning/feedback",
        json=_correction_payload(),
        headers=_headers(session, "member"),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["correction_status"] == "recorded"
    assert data["applied"] is False
    assert data["verified"] is False

    feedback = (
        session.query(AgentFeedback)
        .filter(AgentFeedback.id == data["feedback_id"])
        .one()
    )
    assert feedback.agent_id == agent.id
    assert feedback.user_id == "member"
    assert feedback.agent_execution_id == "exec-member"
    # The durable ACCOUNT key is the tenant, not the workspace id: putting
    # the workspace here would point the row (and its learning key) at a
    # non-existent tenant in a real deployment.
    assert feedback.tenant_id == member.tenant_id == "t-1"

    receipt = (
        session.query(AuditLog)
        .filter(AuditLog.id == data["correction_audit_id"])
        .one()
    )
    assert receipt.action == "correction_requested"
    assert receipt.user_id == "member"
    assert receipt.workspace_id == "ws-1"
    meta = json.loads(receipt.metadata_json)
    assert meta["feedback_id"] == feedback.id
    assert meta["agent_id"] == agent.id
    assert meta["subject_audit_id"] == "ev-member-tool"
    assert meta["subject_execution_id"] == "exec-member"
    assert meta["applied"] is False
    assert meta["verified"] is False
    assert meta["status"] == "requested"
    assert session.query(AgentFeedback).count() == before_feedback + 1
    assert _correction_receipt_count(session) == before_receipts + 1

    # A user from another workspace cannot reach that subject at all — no
    # feedback row and no receipt may be created, even with the right ids.
    foreign_headers = _headers(session, "foreign")
    for override in (
        {"subject_audit_id": "ev-member-tool",
         "execution_id": "exec-member",
         "run_id": "exec-member"},
        {"subject_audit_id": None,
         "execution_id": "exec-member",
         "run_id": "exec-member"},
    ):
        denied = audit_app.client.post(
            "/api/reasoning/feedback",
            json=_correction_payload(**override),
            headers=foreign_headers,
        )
        assert denied.status_code == 404, (override, denied.text)
    assert session.query(AgentFeedback).count() == before_feedback + 1
    assert _correction_receipt_count(session) == before_receipts + 1


def _add_member_agent_run(
    session,
    *,
    execution_id: str,
    row_id: str,
    agent_id: str,
    workspace_id: str = "ws-1",
    tenant_id: str = "t-1",
) -> None:
    """A member-owned run whose audit event and execution name ``agent_id``.

    The execution is stamped with the ACTOR's workspace so subject visibility
    passes independently of the registry row; the registry row is what the
    writer lookup must scope.
    """
    session.add(_event(
        row_id=row_id,
        user_id="member",
        workspace_id=workspace_id,
        execution_id=execution_id,
        agent_id=agent_id,
        metadata={"task_input": f"run {execution_id}"},
    ))
    session.add(AgentExecution(
        id=execution_id,
        agent_id=agent_id,
        workspace_id=workspace_id,
        tenant_id=tenant_id,
        status="completed",
        metadata_json={},
    ))
    session.commit()


def test_real_workspace_actor_correction_on_shared_null_agent(audit_app):
    """2026-11-17 shared-compat regression.

    A real-workspace member's already-authorized subject may reference a
    shared/legacy registry row (``workspace_id=None``). That correction used
    to succeed through the historical default scope; the writer must keep
    admitting it while still refusing foreign workspaces/tenants.
    """
    session = audit_app.session
    _add_member_agent_run(
        session, execution_id="exec-member-shared",
        row_id="ev-member-shared", agent_id="agent-1",
    )
    # No duplicate registry row may shadow the shared id.
    assert (
        session.query(AgentRegistry)
        .filter(AgentRegistry.id == "agent-1")
        .count()
    ) == 1

    before_feedback = session.query(AgentFeedback).count()
    before_receipts = _correction_receipt_count(session)
    headers = _headers(session, "member")
    payload = _correction_payload(
        agent_id="agent-1",
        subject_audit_id="ev-member-shared",
        execution_id="exec-member-shared",
        run_id="exec-member-shared",
        subject_step_number=None,
        comment="shared agent correction",
    )

    resp = audit_app.client.post(
        "/api/reasoning/feedback", json=payload, headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["correction_status"] == "recorded"
    assert data["applied"] is False
    assert data["verified"] is False
    assert data["correction_audit_id"]

    feedback = (
        session.query(AgentFeedback)
        .filter(AgentFeedback.id == data["feedback_id"])
        .one()
    )
    assert feedback.agent_id == "agent-1"
    assert feedback.user_id == "member"
    assert feedback.agent_execution_id == "exec-member-shared"
    # The actor's durable ACCOUNT key still wins over the shared row's NULL.
    assert feedback.tenant_id == "t-1"

    receipt = (
        session.query(AuditLog)
        .filter(AuditLog.id == data["correction_audit_id"])
        .one()
    )
    assert receipt.action == "correction_requested"
    assert receipt.user_id == "member"
    assert receipt.workspace_id == "ws-1"
    meta = json.loads(receipt.metadata_json)
    assert meta["feedback_id"] == feedback.id
    assert meta["agent_id"] == "agent-1"
    assert meta["subject_audit_id"] == "ev-member-shared"
    assert meta["subject_execution_id"] == "exec-member-shared"
    assert meta["applied"] is False
    assert meta["verified"] is False
    assert meta["status"] == "requested"

    # Replay is still idempotent and claims nothing was applied.
    replay = audit_app.client.post(
        "/api/reasoning/feedback", json=payload, headers=headers)
    assert replay.status_code == 200, replay.text
    assert replay.json()["data"]["correction_status"] == "already_recorded"
    assert replay.json()["data"]["applied"] is False
    assert session.query(AgentFeedback).count() == before_feedback + 1
    assert _correction_receipt_count(session) == before_receipts + 1


def test_real_workspace_actor_correction_on_shared_default_agent(audit_app):
    """The other existing shared form — literal ``default`` workspace/tenant —
    stays usable by a real-workspace actor, exactly as ``GET /api/agents``
    lists it."""
    session = audit_app.session
    _add_member_agent_run(
        session, execution_id="exec-member-default-agent",
        row_id="ev-member-default-agent", agent_id="agent-default",
    )
    before_feedback = session.query(AgentFeedback).count()

    resp = audit_app.client.post(
        "/api/reasoning/feedback",
        json=_correction_payload(
            agent_id="agent-default",
            subject_audit_id="ev-member-default-agent",
            execution_id="exec-member-default-agent",
            run_id="exec-member-default-agent",
            subject_step_number=None,
            comment="default shared agent correction",
        ),
        headers=_headers(session, "member"),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["correction_status"] == "recorded"
    feedback = (
        session.query(AgentFeedback)
        .filter(AgentFeedback.id == data["feedback_id"])
        .one()
    )
    assert feedback.agent_id == "agent-default"
    assert feedback.tenant_id == "t-1"
    assert session.query(AgentFeedback).count() == before_feedback + 1

    receipt = (
        session.query(AuditLog)
        .filter(AuditLog.id == data["correction_audit_id"])
        .one()
    )
    assert receipt.workspace_id == "ws-1"
    assert json.loads(receipt.metadata_json)["agent_id"] == "agent-default"


def test_duplicate_shared_and_workspace_rows_resolve_by_exact_agent_id(
    audit_app,
):
    """A real workspace may legitimately hold a shared row and a scoped row
    for the same role. The writer must follow the subject's exact agent id
    (never a workspace fallback), so each receipt names its own row."""
    session = audit_app.session
    session.add_all([
        AgentRegistry(
            id="agent-dupe-shared", name="Shared Duplicate", category="Finance",
            module_path="agents.dupe_shared", class_name="DupeShared",
            workspace_id=None, tenant_id=None,
        ),
        AgentRegistry(
            id="agent-dupe-ws1", name="Workspace Duplicate", category="Finance",
            module_path="agents.dupe_ws1", class_name="DupeWs1",
            workspace_id="ws-1", tenant_id="t-1",
        ),
    ])
    session.commit()
    _add_member_agent_run(
        session, execution_id="exec-dupe-shared",
        row_id="ev-dupe-shared", agent_id="agent-dupe-shared",
    )
    _add_member_agent_run(
        session, execution_id="exec-dupe-ws1",
        row_id="ev-dupe-ws1", agent_id="agent-dupe-ws1",
    )

    headers = _headers(session, "member")
    for suffix, agent_id in (
        ("shared", "agent-dupe-shared"),
        ("ws1", "agent-dupe-ws1"),
    ):
        resp = audit_app.client.post(
            "/api/reasoning/feedback",
            json=_correction_payload(
                agent_id=agent_id,
                subject_audit_id=f"ev-dupe-{suffix}",
                execution_id=f"exec-dupe-{suffix}",
                run_id=f"exec-dupe-{suffix}",
                subject_step_number=None,
                comment=f"duplicate check {suffix}",
            ),
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        feedback = (
            session.query(AgentFeedback)
            .filter(AgentFeedback.id == data["feedback_id"])
            .one()
        )
        assert feedback.agent_id == agent_id
        receipt = (
            session.query(AuditLog)
            .filter(AuditLog.id == data["correction_audit_id"])
            .one()
        )
        assert json.loads(receipt.metadata_json)["agent_id"] == agent_id


@pytest.mark.parametrize(
    "agent_id,row_id,execution_id",
    [
        # Registry row lives in another workspace.
        ("agent-ws2", "ev-member-foreign-agent", "exec-member-foreign-agent"),
        # Registry row shares the workspace but belongs to another tenant.
        ("agent-ws1-t2", "ev-member-foreign-tenant", "exec-member-foreign-tenant"),
    ],
)
def test_correction_refuses_registry_row_outside_actor_scope(
    audit_app, agent_id, row_id, execution_id,
):
    """An owned subject cannot smuggle a foreign registry row into the writer.

    The audit subject is genuinely the member's (its event/execution are
    workspace-visible), but the agent it names is not in the actor's registry
    read scope. The request must refuse before any feedback or receipt row is
    written.
    """
    session = audit_app.session
    _add_member_agent_run(
        session, execution_id=execution_id, row_id=row_id, agent_id=agent_id,
    )
    before_feedback = session.query(AgentFeedback).count()
    before_receipts = _correction_receipt_count(session)

    resp = audit_app.client.post(
        "/api/reasoning/feedback",
        json=_correction_payload(
            agent_id=agent_id,
            subject_audit_id=row_id,
            execution_id=execution_id,
            run_id=execution_id,
            subject_step_number=None,
        ),
        headers=_headers(session, "member"),
    )
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"]["code"] == "CORRECTION_AGENT_NOT_FOUND"
    assert session.query(AgentFeedback).count() == before_feedback
    assert _correction_receipt_count(session) == before_receipts
    assert (
        session.query(AgentFeedback)
        .filter(AgentFeedback.agent_id == agent_id)
        .count()
    ) == 0


def test_correction_request_is_idempotent_on_replay(audit_app):
    headers = _headers(audit_app.session, "member")
    first = audit_app.client.post(
        "/api/reasoning/feedback", json=_correction_payload(), headers=headers)
    second = audit_app.client.post(
        "/api/reasoning/feedback", json=_correction_payload(), headers=headers)
    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["data"]["correction_status"] == "already_recorded"
    assert (
        audit_app.session.query(AuditLog)
        .filter(AuditLog.action == "correction_requested")
        .count()
    ) == 1


def test_correction_request_cannot_target_foreign_audit_rows(audit_app):
    headers = _headers(audit_app.session, "member")
    before = audit_app.session.query(AgentFeedback).count()
    for overrides in (
        {"subject_audit_id": "ev-other"},       # same workspace, other user
        {"subject_audit_id": "ev-foreign"},     # other workspace
        {"subject_audit_id": "ev-unbound"},     # unbound historical row
        {"subject_audit_id": None, "execution_id": "exec-other"},
        {"subject_audit_id": "ev-prefix-does-not-exist"},
    ):
        resp = audit_app.client.post(
            "/api/reasoning/feedback",
            json=_correction_payload(**overrides),
            headers=headers,
        )
        assert resp.status_code in (404, 422), (overrides, resp.text)
    assert audit_app.session.query(AgentFeedback).count() == before


def test_correction_request_rejects_mismatched_identity_and_channel(audit_app):
    headers = _headers(audit_app.session, "member")
    cases = [
        {"execution_id": "exec-other"},                       # id mismatch
        {"agent_id": "someone-else"},                         # agent mismatch
        {"correction_channel": "unknown-channel"},
        {"correction_channel": "activity",
         "correction_target_id": "https://evil.example/x"},
        {"subject_audit_id": None, "execution_id": None},     # no subject
    ]
    for overrides in cases:
        resp = audit_app.client.post(
            "/api/reasoning/feedback",
            json=_correction_payload(**overrides),
            headers=headers,
        )
        assert resp.status_code == 422, (overrides, resp.text)


# --------------------------------------------------------------------------- #
# F2 follow-up: the COMPLETE subject must be a linked, server-proven object.
# --------------------------------------------------------------------------- #
def _correction_receipt_count(session) -> int:
    return (
        session.query(AuditLog)
        .filter(AuditLog.action == "correction_requested")
        .count()
    )


def test_owned_unbound_event_cannot_authorize_foreign_execution(audit_app):
    """Root counter (2026-11-17): a member-owned event with no recorded
    execution must not bind a caller-supplied foreign execution."""
    session = audit_app.session
    session.add(_event(
        row_id="owned-unbound-execution", user_id="member",
        workspace_id="ws-1", execution_id=None))
    session.commit()
    before_feedback = session.query(AgentFeedback).count()
    before_receipts = _correction_receipt_count(session)

    resp = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=_headers(session, "member"),
        json=_correction_payload(
            subject_audit_id="owned-unbound-execution",
            execution_id="exec-foreign",
            run_id="exec-foreign",
        ),
    )

    assert resp.status_code in (404, 422), resp.text
    assert session.query(AgentFeedback).count() == before_feedback
    assert _correction_receipt_count(session) == before_receipts
    assert (
        session.query(AgentFeedback)
        .filter(AgentFeedback.agent_execution_id == "exec-foreign")
        .count()
    ) == 0


def test_unbound_event_cannot_borrow_an_authorized_execution(audit_app):
    """Even an execution the actor can read is not proof that an unbound event
    belongs to it; the event/execution link must be recorded, not inferred."""
    session = audit_app.session
    session.add(_event(
        row_id="owned-unbound-execution", user_id="member",
        workspace_id="ws-1", execution_id=None))
    session.commit()
    before_feedback = session.query(AgentFeedback).count()
    before_receipts = _correction_receipt_count(session)

    resp = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=_headers(session, "member"),
        json=_correction_payload(
            subject_audit_id="owned-unbound-execution",
            execution_id="exec-member",
            run_id="exec-member",
        ),
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "CORRECTION_SUBJECT_UNBOUND"
    assert session.query(AgentFeedback).count() == before_feedback
    assert _correction_receipt_count(session) == before_receipts


def test_event_only_owned_correction_is_recorded_without_execution(audit_app):
    """Documented legacy/event-only positive: an owned event with no recorded
    execution is still correctable; no execution is invented for it."""
    session = audit_app.session
    session.add(_event(
        row_id="ev-member-eventonly", user_id="member",
        workspace_id="ws-1", execution_id=None))
    session.commit()
    before_feedback = session.query(AgentFeedback).count()

    resp = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=_headers(session, "member"),
        json=_correction_payload(
            subject_audit_id="ev-member-eventonly",
            execution_id=None,
            run_id="",
            subject_step_number=None,
        ),
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["correction_status"] == "recorded"
    assert data["applied"] is False and data["verified"] is False
    assert session.query(AgentFeedback).count() == before_feedback + 1

    feedback = (
        session.query(AgentFeedback)
        .filter(AgentFeedback.id == data["feedback_id"])
        .one()
    )
    assert feedback.agent_execution_id is None
    receipt = (
        session.query(AuditLog)
        .filter(AuditLog.id == data["correction_audit_id"])
        .one()
    )
    meta = json.loads(receipt.metadata_json)
    assert meta["subject_audit_id"] == "ev-member-eventonly"
    assert "subject_execution_id" not in meta

    # Replay is still idempotent and still claims nothing was applied.
    replay = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=_headers(session, "member"),
        json=_correction_payload(
            subject_audit_id="ev-member-eventonly",
            execution_id=None,
            run_id="",
            subject_step_number=None,
        ),
    )
    assert replay.status_code == 200
    assert replay.json()["data"]["correction_status"] == "already_recorded"
    assert replay.json()["data"]["applied"] is False
    assert _correction_receipt_count(session) == 1


def test_supplied_execution_is_authorized_independently_of_the_event(audit_app):
    """A supplied execution that matches the event's recorded (foreign) id is
    still refused: matching strings do not make a foreign run readable."""
    session = audit_app.session
    session.add(_event(
        row_id="ev-member-contradictory", user_id="member",
        workspace_id="ws-1", execution_id="exec-foreign"))
    session.commit()
    before_feedback = session.query(AgentFeedback).count()
    before_receipts = _correction_receipt_count(session)

    resp = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=_headers(session, "member"),
        json=_correction_payload(
            subject_audit_id="ev-member-contradictory",
            execution_id="exec-foreign",
            run_id="exec-foreign",
        ),
    )

    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"]["code"] == "AUDIT_SUBJECT_NOT_FOUND"
    assert session.query(AgentFeedback).count() == before_feedback
    assert _correction_receipt_count(session) == before_receipts


def test_execution_only_correction_refuses_unowned_runs(audit_app):
    headers = _headers(audit_app.session, "member")
    before_feedback = audit_app.session.query(AgentFeedback).count()
    for execution_id in ("exec-other", "exec-foreign", "legacy-ws1"):
        resp = audit_app.client.post(
            "/api/reasoning/feedback",
            json=_correction_payload(
                subject_audit_id=None,
                execution_id=execution_id,
                run_id=execution_id,
            ),
            headers=headers,
        )
        assert resp.status_code == 404, (execution_id, resp.text)
    assert audit_app.session.query(AgentFeedback).count() == before_feedback


def test_correction_run_id_must_match_the_proven_execution(audit_app):
    before_feedback = audit_app.session.query(AgentFeedback).count()
    resp = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=_headers(audit_app.session, "member"),
        json=_correction_payload(run_id="exec-other"),
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "CORRECTION_SUBJECT_MISMATCH"
    assert audit_app.session.query(AgentFeedback).count() == before_feedback


def test_correction_subject_step_must_belong_to_the_proven_execution(audit_app):
    session = audit_app.session
    before_feedback = session.query(AgentFeedback).count()

    unknown = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=_headers(session, "member"),
        json=_correction_payload(subject_step_number=999),
    )
    assert unknown.status_code == 422, unknown.text
    assert unknown.json()["detail"]["code"] == "CORRECTION_STEP_NOT_FOUND"

    session.add(_event(
        row_id="ev-member-eventonly", user_id="member",
        workspace_id="ws-1", execution_id=None))
    session.commit()
    no_execution = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=_headers(session, "member"),
        json=_correction_payload(
            subject_audit_id="ev-member-eventonly",
            execution_id=None,
            run_id="",
            subject_step_number=1,
        ),
    )
    assert no_execution.status_code == 422, no_execution.text
    assert no_execution.json()["detail"]["code"] == "CORRECTION_STEP_UNVERIFIED"
    assert session.query(AgentFeedback).count() == before_feedback


def test_refused_correction_does_not_mutate_a_foreign_step(audit_app):
    from core.models import AgentReasoningStep

    session = audit_app.session
    session.add(_event(
        row_id="owned-unbound-execution", user_id="member",
        workspace_id="ws-1", execution_id=None))
    session.add(AgentReasoningStep(
        id=str(uuid.uuid4()), execution_id="exec-other", step_number=1,
        step_type="action"))
    session.commit()

    resp = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=_headers(session, "member"),
        json=_correction_payload(
            subject_audit_id="owned-unbound-execution",
            execution_id="exec-other",
            run_id="exec-other",
            step_number=1,
            subject_step_number=1,
        ),
    )
    assert resp.status_code in (404, 422), resp.text

    foreign_step = (
        session.query(AgentReasoningStep)
        .filter(
            AgentReasoningStep.execution_id == "exec-other",
            AgentReasoningStep.step_number == 1,
        )
        .one()
    )
    session.refresh(foreign_step)
    assert foreign_step.feedback_score is None
    assert foreign_step.feedback_text is None


def test_correction_request_never_stamps_a_canvas(audit_app, monkeypatch):
    """Canvas chat-feedback is ordinary-thumbs behaviour. A correction request
    must not write into a caller-named (possibly foreign) canvas context."""
    calls = []
    from services import canvas_context_service
    original_snapshot = canvas_context_service.chat_feedback_context_snapshot

    def observed_snapshot(*args, **kwargs):
        calls.append((args, kwargs))
        return original_snapshot(*args, **kwargs)

    monkeypatch.setattr(
        canvas_context_service, "chat_feedback_context_snapshot", observed_snapshot,
    )
    headers = _headers(audit_app.session, "member")

    correction = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=headers,
        json=_correction_payload(step_content={
            "source": "canvas_chat",
            "canvas_id": "canvas-foreign",
            "input_summary": "correction-msg",
            "thought": "wrong tool args",
        }),
    )
    assert correction.status_code == 200, correction.text
    assert calls == []

    ordinary = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=headers,
        json={
            "agent_id": "agent-1",
            "run_id": "exec-member",
            "step_index": 0,
            "step_content": {
                "source": "canvas_chat",
                "canvas_id": "canvas-foreign",
                "input_summary": "thumbs-msg",
                "thought": "fine",
            },
            "feedback_type": "thumbs_up",
            "comment": "looks right",
        },
    )
    # Ordinary thumbs must now resolve an owned durable context too; the
    # foreign canvas above cannot be silently stamped or accepted.
    assert ordinary.status_code == 404, ordinary.text
    assert len(calls) == 1


def test_channel_target_is_proven_only_when_server_recorded(audit_app):
    session = audit_app.session
    session.add(_event(
        row_id="ev-member-goal", user_id="member", workspace_id="ws-1",
        execution_id="exec-member", metadata={"goal_run_id": "goal-123"}))
    session.commit()
    headers = _headers(session, "member")

    proven = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=headers,
        json=_correction_payload(
            subject_audit_id="ev-member-goal",
            correction_channel="activity",
            correction_target_id="goal-123",
        ),
    )
    assert proven.status_code == 200, proven.text
    proven_data = proven.json()["data"]
    assert proven_data["channel_target_basis"] == "recorded_subject_target"
    assert proven_data["repair_link_proven"] is True
    proven_meta = json.loads(
        session.query(AuditLog)
        .filter(AuditLog.id == proven_data["correction_audit_id"])
        .one()
        .metadata_json
    )
    assert proven_meta["channel_target_basis"] == "recorded_subject_target"
    assert proven_meta["repair_link_proven"] is True

    forged = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=headers,
        json=_correction_payload(
            subject_audit_id="ev-member-goal",
            comment="pointing at a different target",
            correction_channel="activity",
            correction_target_id="goal-forged",
        ),
    )
    assert forged.status_code == 200, forged.text
    forged_data = forged.json()["data"]
    assert forged_data["channel_target_basis"] == "caller_asserted_unverified"
    assert forged_data["repair_link_proven"] is False
    assert forged_data["applied"] is False
    assert forged_data["verified"] is False
    assert "not presented as a proven repair link" in forged_data["status_note"]

    timeline = audit_app.client.get(
        "/api/audit/executions/exec-member", headers=headers).json()
    receipt_event = next(
        event for event in timeline["events"]
        if event["id"] == forged_data["correction_audit_id"])
    assert receipt_event["correction"]["repair_link_proven"] is False
    assert (
        receipt_event["correction"]["channel_target_basis"]
        == "caller_asserted_unverified"
    )


def test_execution_only_correction_with_own_step_still_records(audit_app):
    """AgentWorkspace path: no audit id, own execution + own step."""
    resp = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=_headers(audit_app.session, "member"),
        json=_correction_payload(
            subject_audit_id=None,
            execution_id="exec-member",
            run_id="exec-member",
            subject_step_number=1,
        ),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["correction_status"] == "recorded"
    meta = json.loads(
        audit_app.session.query(AuditLog)
        .filter(AuditLog.id == data["correction_audit_id"])
        .one()
        .metadata_json
    )
    assert meta["subject_execution_id"] == "exec-member"
    assert meta["subject_step_number"] == 1
    assert "subject_audit_id" not in meta


def test_supervisor_correction_stays_inside_the_current_workspace(audit_app):
    resp = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=_headers(audit_app.session, "lead"),
        json=_correction_payload(
            subject_audit_id="ev-other",
            execution_id="exec-other",
            run_id="exec-other",
            subject_step_number=None,
        ),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    receipt = (
        audit_app.session.query(AuditLog)
        .filter(AuditLog.id == data["correction_audit_id"])
        .one()
    )
    assert receipt.user_id == "lead"
    assert receipt.workspace_id == "ws-1"
    assert json.loads(receipt.metadata_json)["subject_execution_id"] == "exec-other"


def test_personal_scope_event_correction_keeps_default_compatibility(audit_app):
    """Personal/null workspace keeps the documented default bucket, and an
    event whose execution has no AgentExecution row is still a valid subject."""
    resp = audit_app.client.post(
        "/api/reasoning/feedback",
        headers=_headers(audit_app.session, "personal"),
        json=_correction_payload(
            agent_id="agent-1",
            subject_audit_id="ev-personal",
            execution_id=None,
            run_id="",
            subject_step_number=None,
        ),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    receipt = (
        audit_app.session.query(AuditLog)
        .filter(AuditLog.id == data["correction_audit_id"])
        .one()
    )
    assert receipt.user_id == "personal"
    assert receipt.workspace_id == "default"
    meta = json.loads(receipt.metadata_json)
    assert meta["subject_audit_id"] == "ev-personal"
    assert meta["subject_execution_id"] == "exec-personal"
    feedback = (
        audit_app.session.query(AgentFeedback)
        .filter(AgentFeedback.id == data["feedback_id"])
        .one()
    )
    # No AgentExecution row exists, so no binding is invented.
    assert feedback.agent_execution_id is None


def test_correction_request_refuses_deactivated_actor(audit_app):
    stale = SimpleNamespace(id="gone", role=UserRole.MEMBER.value,
                            workspace_id="ws-1", tenant_id="t-1")
    audit_app.app.dependency_overrides[get_current_user] = lambda: stale
    try:
        resp = audit_app.client.post(
            "/api/reasoning/feedback", json=_correction_payload())
        assert resp.status_code == 403
        assert resp.json()["detail"]["code"] == "ACCOUNT_NOT_ACTIVE"
    finally:
        audit_app.app.dependency_overrides.pop(get_current_user, None)


def test_supported_channel_is_recorded_without_applying_it(audit_app):
    headers = _headers(audit_app.session, "member")
    resp = audit_app.client.post(
        "/api/reasoning/feedback",
        json=_correction_payload(
            correction_channel="activity",
            correction_target_id="goal-123",
        ),
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["applied"] is False and data["verified"] is False
    assert data["channel"] == "activity"
    receipt = (
        audit_app.session.query(AuditLog)
        .filter(AuditLog.id == data["correction_audit_id"])
        .one()
    )
    meta = json.loads(receipt.metadata_json)
    assert meta["channel"] == "activity"
    assert meta["channel_target_id"] == "goal-123"
    assert meta["channel_status"] == "requested"


def test_correction_request_cannot_spoof_actor_or_survive_cold_read(audit_app):
    headers = _headers(audit_app.session, "member")
    payload = _correction_payload()
    payload["user_id"] = "lead"          # body field must not become authority
    payload["workspace_id"] = "ws-2"
    resp = audit_app.client.post(
        "/api/reasoning/feedback", json=payload, headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]

    # Cold read: a fresh session sees the durable feedback + receipt.
    audit_app.session.expire_all()
    fresh = sessionmaker(bind=audit_app.engine)()
    try:
        feedback = (
            fresh.query(AgentFeedback)
            .filter(AgentFeedback.id == data["feedback_id"])
            .one()
        )
        receipt = (
            fresh.query(AuditLog)
            .filter(AuditLog.id == data["correction_audit_id"])
            .one()
        )
        assert feedback.user_id == "member"
        assert receipt.user_id == "member"
        assert receipt.workspace_id == "ws-1"
        assert json.loads(receipt.metadata_json)["feedback_id"] == feedback.id
    finally:
        fresh.close()

    # The member can read the receipt back through the authorized timeline.
    timeline = audit_app.client.get(
        "/api/audit/executions/exec-member", headers=headers).json()
    assert any(
        event["id"] == data["correction_audit_id"]
        for event in timeline["events"]
    )


def test_correction_audit_write_failure_is_reported_not_hidden(audit_app, monkeypatch):
    monkeypatch.setattr(
        reasoning_routes, "log_correction_request", lambda **kwargs: None)
    headers = _headers(audit_app.session, "member")
    resp = audit_app.client.post(
        "/api/reasoning/feedback", json=_correction_payload(), headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["correction_status"] == "feedback_recorded_audit_unavailable"
    assert data["correction_audit_id"] is None
    assert data["applied"] is False
    assert data["verified"] is False
    assert (
        audit_app.session.query(AgentFeedback)
        .filter(AgentFeedback.id == data["feedback_id"])
        .count()
    ) == 1


# --------------------------------------------------------------------------- #
# F3: evidence / identity / outcome honesty
# --------------------------------------------------------------------------- #
def test_llm_label_is_not_presented_as_served_model(audit_app):
    headers = _headers(audit_app.session, "member")
    timeline = audit_app.client.get(
        "/api/audit/executions/exec-member", headers=headers).json()
    llm_event = next(e for e in timeline["events"] if e["event_type"] == "llm_call")
    identity = llm_event["model_identity"]
    assert identity["recorded_label"] == "tier:auto"
    assert identity["label_kind"] == "router_tier_or_alias"
    assert identity["served_model"] is None
    assert identity["provenance"] == "recorded_label_only"

    # Execution-level provenance is surfaced only from recorded server data.
    exec_identity = timeline["execution"]["model_identity"]
    assert exec_identity["requested_models"] == ["requested-x"]
    assert exec_identity["resolved_models"] == ["served-y"]
    assert exec_identity["execution_provenance"] is None


def test_verification_is_tri_state_and_not_green_from_run_success(audit_app):
    headers = _headers(audit_app.session, "member")
    timeline = audit_app.client.get(
        "/api/audit/executions/exec-member", headers=headers).json()
    verification = timeline["execution"]["verification"]
    assert verification["status"] == "partially_verified"
    assert verification["counts"] == {
        "verified": 1, "unverified": 1, "failed_verification": 0}
    assert verification["evidence"][0]["evidence"] == "db read-back matched"
    assert timeline["execution"]["outcome"]["verification"] == "partially_verified"
    assert timeline["execution"]["outcome"]["status"] == "completed"


def test_cost_is_recorded_estimate_or_explicitly_unavailable(audit_app):
    headers = _headers(audit_app.session, "member")
    timeline = audit_app.client.get(
        "/api/audit/executions/exec-member", headers=headers).json()
    usage = timeline["execution"]["usage"]
    assert usage["status"] == "partial"
    assert usage["basis"] == "recorded_usage_estimate"
    assert usage["unpriced_rows"] == 1
    assert "incomplete" in usage["note"]
    assert "invoice" not in usage["note"]

    executions = audit_app.client.get(
        "/api/audit/executions", headers=headers).json()
    assert executions["items"][0]["usage"]["status"] == "partial"

    # No TokenUsage rows for the legacy run → honest unavailable, not free.
    lead_headers = _headers(audit_app.session, "lead")
    legacy = audit_app.client.get(
        "/api/audit/executions/legacy-ws1", headers=lead_headers).json()
    assert legacy["execution"]["usage"]["status"] == "unavailable"
    assert legacy["execution"]["usage"]["cost_usd"] is None


def test_evidence_limits_are_explicit(audit_app):
    headers = _headers(audit_app.session, "member")
    timeline = audit_app.client.get(
        "/api/audit/executions/exec-member", headers=headers).json()
    limits = timeline["evidence_limits"]
    assert limits["signed"] is False
    assert limits["hash_chain"] is False
    assert "not tamper-evident" in limits["note"]


# --------------------------------------------------------------------------- #
# F4: task/project decision receipts
# --------------------------------------------------------------------------- #
def _receipt(
    *,
    row_id: str,
    action: str,
    user_id: str | None,
    workspace_id: str | None = "ws-1",
    tenant_id: str | None = "t-1",
    target_id: str = "task-1",
    target_type: str = "task",
    timestamp: datetime | None = None,
    resource: str | None = None,
    event_type: str = "update",
    success: bool = True,
    metadata_overrides: dict | None = None,
) -> AuditLog:
    resource_value = (
        resource if resource is not None else f"{target_type}:{target_id}"
    )
    meta = {
        "schema": "atom-agent-decision-1",
        "actor_id": user_id,
        "operation_id": row_id,
        "action": action,
        "target_id": target_id,
        "resource": resource_value,
        "tenant_id": tenant_id,
        "target_tenant_id": tenant_id,
    }
    if metadata_overrides:
        meta.update(metadata_overrides)
    return AuditLog(
        id=row_id,
        event_type=event_type,
        security_level="low",
        threat_level="none",
        timestamp=timestamp or datetime.now(timezone.utc),
        user_id=user_id,
        workspace_id=workspace_id,
        tenant_id=tenant_id,
        resource=resource_value,
        action=action,
        description=f"receipt {action}",
        metadata_json=json.dumps(meta),
        success=success,
    )


def test_task_project_receipts_project_only_valid_rows_without_metadata(audit_app):
    session = audit_app.session
    now = datetime.now(timezone.utc)
    session.add_all([
        _receipt(
            row_id="op-task-create", action="task_create", user_id="member",
            target_id="task-1", target_type="task", timestamp=now,
            metadata_overrides={"secret_note": "RAW-RECEIPT-SECRET"},
        ),
        _receipt(
            row_id="op-project-update", action="project_update",
            user_id="member", target_id="proj-1", target_type="project",
            timestamp=now + timedelta(seconds=1),
        ),
        _receipt(
            row_id="op-project-create", action="project_create",
            user_id="member", target_id="proj-2", target_type="project",
            timestamp=now + timedelta(seconds=2),
        ),
        _receipt(
            row_id="op-task-delete", action="task_delete", user_id="member",
            target_id="task-2", target_type="task",
            timestamp=now + timedelta(seconds=3),
        ),
        _receipt(
            row_id="op-not-update", action="task_update", user_id="member",
            target_id="task-3", event_type="agent_action",
            timestamp=now + timedelta(seconds=4),
        ),
    ])
    session.commit()

    resp = audit_app.client.get(
        "/api/audit/task-project-receipts", headers=_headers(session, "member"))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"items", "has_more"}
    assert body["has_more"] is False
    assert [item["operation_id"] for item in body["items"]] == [
        "op-task-delete", "op-project-create", "op-project-update",
        "op-task-create",
    ]
    expected = [
        ("op-task-delete", "task_delete", "task-2", "task",
         now + timedelta(seconds=3)),
        ("op-project-create", "project_create", "proj-2", "project",
         now + timedelta(seconds=2)),
        ("op-project-update", "project_update", "proj-1", "project",
         now + timedelta(seconds=1)),
        ("op-task-create", "task_create", "task-1", "task", now),
    ]
    for item, (
        row_id, action, target_id, target_type, expected_timestamp
    ) in zip(body["items"], expected):
        assert set(item) == {
            "audit_id", "operation_id", "action", "recorded_at",
            "target_id", "target_type",
        }
        assert item["audit_id"] == item["operation_id"] == row_id
        assert item["action"] == action
        assert item["target_id"] == target_id
        assert item["target_type"] == target_type
        recorded_at = datetime.fromisoformat(item["recorded_at"])
        assert recorded_at.tzinfo is not None
        assert recorded_at.utcoffset() == timedelta(0)
        assert recorded_at == expected_timestamp
    assert "RAW-RECEIPT-SECRET" not in resp.text
    assert "secret_note" not in resp.text
    assert "metadata" not in body["items"][0]

    from core.audit_access import _task_project_receipt_item

    naive_item = _task_project_receipt_item(_receipt(
        row_id="op-naive-timestamp", action="task_create", user_id="member",
        target_id="task-naive",
        timestamp=datetime(2026, 1, 1, 12, 0),
    ))
    assert naive_item["recorded_at"] == "2026-01-01T12:00:00+00:00"

    aware_timestamp = datetime(
        2026, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))
    aware_item = _task_project_receipt_item(_receipt(
        row_id="op-aware-timestamp", action="task_update", user_id="member",
        target_id="task-aware", timestamp=aware_timestamp,
    ))
    assert aware_item["recorded_at"] == aware_timestamp.isoformat()


def test_task_project_receipts_require_raw_metadata_to_match_the_row(audit_app):
    session = audit_app.session
    base = datetime.now(timezone.utc)
    session.add(_receipt(
        row_id="op-valid", action="task_update", user_id="member",
        target_id="task-valid", timestamp=base,
    ))
    bad_specs = [
        ("op-bad-schema", "task_create", "task", {}, {"schema": "atom-other"}),
        ("op-bad-actor", "task_create", "task", {}, {"actor_id": "lead"}),
        ("op-bad-operation", "task_update", "task", {}, {
            "operation_id": "op-other"}),
        ("op-bad-action", "task_update", "task", {}, {
            "action": "task_delete"}),
        ("op-bad-target", "task_delete", "task", {}, {
            "target_id": "task-other"}),
        ("op-bad-resource-metadata", "project_update", "project", {}, {
            "resource": "project:other"}),
        ("op-bad-resource-row", "task_create", "task", {
            "resource": "project:task-row"}, {}),
        ("op-bad-tenant-metadata", "task_create", "task", {}, {
            "tenant_id": "t-other"}),
        ("op-bad-target-tenant-metadata", "task_create", "task", {}, {
            "target_tenant_id": "t-other"}),
        ("op-wrong-type-action", "task_create", "project", {}, {}),
        ("op-failed", "task_delete", "task", {"success": False}, {}),
        ("op-wrong-event", "project_create", "project", {
            "event_type": "llm_call"}, {}),
    ]
    for index, (
        row_id, action, target_type, row_overrides, meta_overrides
    ) in enumerate(bad_specs):
        session.add(_receipt(
            row_id=row_id, action=action, user_id="member",
            target_id=f"{target_type}-{index}", target_type=target_type,
            timestamp=base + timedelta(seconds=index + 1),
            metadata_overrides=meta_overrides, **row_overrides,
        ))
    session.commit()

    resp = audit_app.client.get(
        "/api/audit/task-project-receipts", headers=_headers(session, "member"))
    assert resp.status_code == 200, resp.text
    assert [item["operation_id"] for item in resp.json()["items"]] == [
        "op-valid"]
    assert resp.json()["has_more"] is False


def test_task_project_receipts_enforce_tenant_workspace_owner_and_personal_actor(
    audit_app,
):
    session = audit_app.session
    now = datetime.now(timezone.utc)
    session.add(User(
        id="personal-lead", email="personal-lead@test.local", first_name="P",
        last_name="L", hashed_password="h", role=UserRole.TEAM_LEAD.value,
        status=UserStatus.ACTIVE.value, workspace_id=None, tenant_id=None,
    ))
    session.add_all([
        _receipt(
            row_id="op-member-ws1", action="task_create", user_id="member",
            workspace_id="ws-1", tenant_id="t-1", target_id="t1",
            timestamp=now + timedelta(seconds=1),
        ),
        _receipt(
            row_id="op-member2-ws1", action="task_update", user_id="member2",
            workspace_id="ws-1", tenant_id="t-1", target_id="t2",
            timestamp=now + timedelta(seconds=2),
        ),
        _receipt(
            row_id="op-member-wrong-tenant", action="task_update",
            user_id="member", workspace_id="ws-1", tenant_id="t-2",
            target_id="t3", timestamp=now + timedelta(seconds=3),
        ),
        _receipt(
            row_id="op-member-wrong-workspace", action="task_update",
            user_id="member", workspace_id="ws-2", tenant_id="t-1",
            target_id="t4", timestamp=now + timedelta(seconds=4),
        ),
        _receipt(
            row_id="op-foreign", action="project_create", user_id="foreign",
            workspace_id="ws-2", tenant_id="t-2", target_type="project",
            target_id="p1", timestamp=now + timedelta(seconds=5),
        ),
        _receipt(
            row_id="op-personal", action="project_update", user_id="personal",
            workspace_id="default", tenant_id="default",
            target_type="project", target_id="p2",
            timestamp=now + timedelta(seconds=6),
        ),
        _receipt(
            row_id="op-personal-lead", action="task_delete",
            user_id="personal-lead", workspace_id="default",
            tenant_id="default", target_id="t5",
            timestamp=now + timedelta(seconds=7),
        ),
    ])
    session.commit()

    def receipt_ids(user_id: str) -> set:
        resp = audit_app.client.get(
            "/api/audit/task-project-receipts",
            headers=_headers(session, user_id),
        )
        assert resp.status_code == 200, resp.text
        return {item["operation_id"] for item in resp.json()["items"]}

    assert receipt_ids("member") == {"op-member-ws1"}
    assert receipt_ids("lead") == {"op-member-ws1", "op-member2-ws1"}
    assert receipt_ids("foreign") == {"op-foreign"}
    assert receipt_ids("personal") == {"op-personal"}
    assert receipt_ids("personal-lead") == {"op-personal-lead"}


def test_task_project_receipts_paginate_deterministically_and_skip_invalid(
    audit_app,
):
    session = audit_app.session
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for second, row_id in (
        (1, "op-1"), (2, "op-2"), (2, "op-3"), (3, "op-4"),
    ):
        session.add(_receipt(
            row_id=row_id, action="task_update", user_id="member",
            target_id=f"task-{row_id}",
            timestamp=base + timedelta(seconds=second),
        ))
    session.add(_receipt(
        row_id="op-invalid", action="task_create", user_id="member",
        target_id="task-bad", timestamp=base + timedelta(seconds=4),
        metadata_overrides={"schema": "wrong"},
    ))
    session.commit()
    headers = _headers(session, "member")

    def page(limit: int, offset: int):
        resp = audit_app.client.get(
            "/api/audit/task-project-receipts",
            params={"limit": limit, "offset": offset}, headers=headers,
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    first = page(2, 0)
    assert [item["operation_id"] for item in first["items"]] == [
        "op-4", "op-3"]
    assert first["has_more"] is True
    assert page(2, 0) == first
    second = page(2, 2)
    assert [item["operation_id"] for item in second["items"]] == [
        "op-2", "op-1"]
    assert second["has_more"] is False
    third = page(2, 3)
    assert [item["operation_id"] for item in third["items"]] == ["op-1"]
    assert third["has_more"] is False
    assert page(2, 4) == {"items": [], "has_more": False}

    for params in (
        {"limit": 0}, {"limit": 101}, {"offset": -1},
    ):
        invalid = audit_app.client.get(
            "/api/audit/task-project-receipts", params=params,
            headers=headers,
        )
        assert invalid.status_code == 422, (params, invalid.text)


def test_task_project_receipts_preserve_agent_feeds_and_fresh_authority(
    audit_app,
):
    session = audit_app.session
    headers = _headers(session, "member")
    before_events = audit_app.client.get(
        "/api/audit/events", headers=headers).json()
    before_summary = audit_app.client.get(
        "/api/audit/summary", headers=headers).json()
    session.add(_receipt(
        row_id="op-feed-check", action="task_create", user_id="member",
        target_id="task-feed", timestamp=datetime.now(timezone.utc),
    ))
    session.commit()
    after_events = audit_app.client.get(
        "/api/audit/events", headers=headers).json()
    after_summary = audit_app.client.get(
        "/api/audit/summary", headers=headers).json()
    assert {item["id"] for item in after_events["items"]} == {
        item["id"] for item in before_events["items"]}
    assert "op-feed-check" not in {
        item["id"] for item in after_events["items"]}
    assert before_summary["total_events"] == 3
    assert after_summary["total_events"] == 3

    stale = SimpleNamespace(
        id="gone", role=UserRole.MEMBER.value,
        workspace_id="ws-1", tenant_id="t-1",
    )
    audit_app.app.dependency_overrides[get_current_user] = lambda: stale
    try:
        denied = audit_app.client.get("/api/audit/task-project-receipts")
        assert denied.status_code == 403
        assert denied.json()["detail"]["code"] == "ACCOUNT_NOT_ACTIVE"
    finally:
        audit_app.app.dependency_overrides.pop(get_current_user, None)
