"""Event-delivered invoice forwarding pauses for an owner rule, then sends once.

This is one focused, offline acceptance slice over the existing production
pieces:

* ``http_world`` supplies the real source lifecycle, public callback receiver,
  synthetic Outlook connection, scratch SQLite world, and the already-doubled
  notification transport.
* A real owner never-autonomous rule (``create_never_rule``) is written to the
  scratch database. The real task-admission path matches it and pauses the
  admitted event execution before any forward action.
* The real public workflow approval router
  (``GET/POST /api/agents/approvals``) decides that exact task admission. Its
  existing resume bridge then resumes the event execution through the real
  ``WorkflowEngine``.
* Only the Outlook Graph wire for the forward action is replaced via the
  existing ``install_forward_graph_wire`` helper. No governance, admission,
  queue, approval, or state-manager behavior is patched.

The assertions prove:

1. one synthetic Outlook message is admitted through the callback and drained
   by the event worker;
2. the owner rule pauses the run with zero Graph forwards;
3. a duplicate callback still forwards nothing;
4. public approval resumes the exact event execution and produces exactly one
   simulated Graph forward;
5. another duplicate callback still produces no second forward.

No live mailbox, provider, network, or real external action is used.
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from api.approvals_routes import router as approvals_router
from core import autonomy_policy as ap
from core import workflow_event_worker as worker
from core.execution_state_manager import ExecutionStateManager
from core.models import HITLAction, WorkflowExecution
from core.workflow_engine import WorkflowEngine
from tests.test_workflow_event_reservation import event_db  # noqa: F401
from tests.test_workflow_event_source_enrollment import (  # noqa: F401
    enrollment_world,
)
from tests.test_workflow_event_source_http import (
    MANAGER,
    http_world,
    install_forward_graph_wire,
    setup_source,
)
from tests.test_workflow_event_source_registration import (  # noqa: F401
    source_world,
)
from tests.test_workflow_public_approval_flow import (
    _decide,
    _pending,
    _wait_status,
)

pytestmark = pytest.mark.asyncio

SYNTHETIC_OWNER = "owner"
SYNTHETIC_TENANT = "tenant"
SYNTHETIC_WORKSPACE = "workspace"
WORKFLOW_ID = "finance-invoice-forward-rule"
FORWARD_STEP_ID = "forward"
MESSAGE_ID = "message-one"

# Deliberately use the canonical finance material already exercised by the
# task-classification suite so the owner rule's domain match is unambiguous.
FINANCE_TASK = (
    "Reconcile the finance invoice billing expense and accounting records"
)


def _install_owner_never_rule(factory):
    """Write the owner's real opt-in rule to the scratch database."""
    with factory() as db:
        rule = ap.create_never_rule(
            db,
            SYNTHETIC_OWNER,
            name="Finance invoice forwarding requires review",
            match={"domain": ["finance"]},
            tenant_id=SYNTHETIC_TENANT,
            workspace_id=SYNTHETIC_WORKSPACE,
        )
    assert rule["enabled"] is True
    assert rule["scope"] == {
        "user_id": SYNTHETIC_OWNER,
        "workspace_id": SYNTHETIC_WORKSPACE,
        "tenant_id": SYNTHETIC_TENANT,
    }
    return rule


def _save_review_gated_forward_workflow(client):
    """Save the real event workflow that forwards one invoice to the manager."""
    def node(identifier, kind, config):
        return {
            "id": identifier,
            "type": kind,
            "title": identifier,
            "description": "Synthetic review-gated forward rule",
            "position": {"x": 0, "y": 0},
            "config": config,
            "connections": [],
        }

    response = client.post(
        "/api/v1/workflows/workflows",
        json={
            "id": WORKFLOW_ID,
            "name": "Finance invoice forward rule",
            "description": FINANCE_TASK + " then forward invoice mail",
            "version": "1",
            "enabled": True,
            "triggers": ["event"],
            "nodes": [
                node(
                    "source-trigger",
                    "trigger",
                    {
                        "service": "outlook",
                        "action": "message.created",
                        "event_subscription": {
                            "connection_id": "connection",
                            "source": "outlook",
                            "event_type": "message.created",
                            "enabled": True,
                        },
                    },
                ),
                node(
                    FORWARD_STEP_ID,
                    "action",
                    {
                        "service": "outlook",
                        "action": "forward_email",
                        "parameters": {
                            "message_id": "${input.event.payload.message_id}",
                            "to_recipients": [MANAGER],
                        },
                    },
                ),
            ],
            "connections": [
                {
                    "id": "invoice-only",
                    "source": "source-trigger",
                    "target": FORWARD_STEP_ID,
                    "condition": (
                        "${input.event.payload.subject} == 'invoice'"),
                },
            ],
        },
    )
    assert response.status_code == 200, response.text


def _execution_row(factory, execution_id):
    with factory() as db:
        return (
            db.query(WorkflowExecution)
            .filter(WorkflowExecution.execution_id == execution_id)
            .one()
        )


async def _drain_event_queue(engine):
    processed = await worker.process_pending_event_executions_once(engine=engine)
    await asyncio.gather(*list(engine._background_tasks))
    # Pause/success notifications are best-effort background tasks; let the
    # fixture-doubled transport settle without changing the assertions.
    await asyncio.sleep(0.05)
    return processed


async def test_event_owner_rule_pauses_forward_until_public_approval(
        http_world, monkeypatch):
    client, factory, provider, _principal, adapter = http_world

    rule = _install_owner_never_rule(factory)
    _, callback, item = setup_source(client, provider)
    _save_review_gated_forward_workflow(client)

    expected_token = provider.get("expected_token", "synthetic")
    calls = install_forward_graph_wire(monkeypatch, expected_token)

    provider["subject"] = "invoice"
    provider["message_id"] = MESSAGE_ID

    # The existing http_world app already owns the authenticated principal and
    # scratch DB overrides. Add only the public approval router to it.
    app = client.app
    app.include_router(approvals_router)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(
            transport=transport, base_url="http://test") as api:
        # --- one synthetic Outlook message through the public callback -----
        first = await api.post(callback, json={"value": [item]})
        assert first.status_code == 200, first.text
        assert first.json()["admitted"] == 1, first.text

        with factory() as db:
            rows = db.query(WorkflowExecution).all()
            assert len(rows) == 1, rows
            execution_id = rows[0].execution_id
            assert execution_id.startswith("evt_")

        # A duplicate delivery before the worker drains must not queue or send
        # anything else.
        duplicate = await api.post(callback, json={"value": [item]})
        assert duplicate.status_code == 200, duplicate.text
        assert duplicate.json()["duplicates"] == 1, duplicate.text
        with factory() as db:
            assert db.query(WorkflowExecution).count() == 1
        assert calls == [], "no forward may precede the human decision"

        # --- real event worker: the owner rule pauses the run ---------------
        engine = WorkflowEngine()
        engine.state_manager = ExecutionStateManager()
        assert await _drain_event_queue(engine) == 1
        assert calls == [], "the never-autonomous rule must block the forward"

        paused_row = _execution_row(factory, execution_id)
        assert paused_row.status == "PAUSED", paused_row.error
        assert "never-autonomous" in (paused_row.error or "").lower()
        payload = json.loads(paused_row.input_data)["event"]["payload"]
        assert payload["subject"] == "invoice"
        assert payload["message_id"] == MESSAGE_ID

        pending = await _pending(api)
        assert len(pending) == 1, pending
        approval = pending[0]
        assert approval["action_type"] == "never_autonomous_task"
        assert approval["params"]["execution_id"] == execution_id
        assert approval["params"]["rule_ids"] == [rule["id"]]
        assert approval["params"]["task_profile"]["domain"] == "finance"
        assert calls == []

        # --- real public approval resumes the exact event execution --------
        decision = await _decide(api, approval["id"], "approved")
        assert decision.status_code == 200, decision.text
        resume = decision.json().get("resume") or {}
        assert resume.get("resumed") is True, (
            "The public approval committed, but the event execution did not "
            "resume. First missing prerequisite: core.hitl_resume."
            "_resume_workflow must load the saved event workflow and call "
            "WorkflowEngine.resume_workflow for this never_autonomous_task "
            f"row. Response: {decision.json()}"
        )

        completed = await _wait_status(
            ExecutionStateManager(), execution_id, "COMPLETED", timeout=30.0)
        await asyncio.sleep(0.05)

        assert completed["steps"][FORWARD_STEP_ID]["status"] == "COMPLETED"
        assert FORWARD_STEP_ID in completed["outputs"]

        # --- exactly one simulated Graph forward ---------------------------
        assert len(calls) == 1, calls
        call = calls[0]
        assert call["service"] is not adapter.service
        assert call["method"] == "POST"
        assert call["endpoint"] == f"/me/messages/{MESSAGE_ID}/forward"
        assert call["user_id"] == SYNTHETIC_OWNER
        assert call["access_token"] == expected_token
        assert call["data"] == {
            "toRecipients": [{"emailAddress": {"address": MANAGER}}],
        }

        accepted = completed["steps"][FORWARD_STEP_ID]["output"]["result"]
        assert accepted["provider_accepted"] is True
        assert accepted["outcome"] == "provider_accepted"
        assert accepted["effect_uncertain"] is False

        with factory() as db:
            action = db.query(HITLAction).filter(
                HITLAction.id == approval["id"]).one()
            assert action.status == "approved"
            assert action.tenant_id == SYNTHETIC_TENANT
            assert action.workspace_id == SYNTHETIC_WORKSPACE
            assert db.query(WorkflowExecution).count() == 1

        # --- another duplicate callback still sends nothing ----------------
        replay = await api.post(callback, json={"value": [item]})
        assert replay.status_code == 200, replay.text
        assert replay.json()["duplicates"] == 1, replay.text
        assert await _drain_event_queue(engine) == 0
        assert len(calls) == 1, calls
        with factory() as db:
            assert db.query(WorkflowExecution).count() == 1
