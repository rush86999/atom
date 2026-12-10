"""Review-gated Outlook forward through the public approval surface.

The contract under test is intentionally narrow: a configured manual workflow
must not forward anything until a human approves the exact pending material,
must forward exactly once after that approval, and must never forward when the
same public surface rejects it. No live mailbox, provider, or network is used.

The test reuses the supplied public fixtures/helpers:

* ``public_world`` supplies the authenticated TEAM_LEAD actor, the
  tenant/workspace scope, and a registry-backed student agent. Its real
  ``WorkflowEngine`` governance interlock is what pauses ``outlook.forward_email``
  and files the durable ``HITLAction``.
* ``_app``, ``_start``, ``_pending``, ``_decide``, ``_wait_status`` and
  ``_dispatch_count`` drive the real ``POST /workflows/{id}/execute`` and the
  real ``GET/POST /api/agents/approvals`` UI contract.
* ``install_forward_graph_wire`` doubles the existing one-shot Outlook Graph
  transport (``OutlookService._make_graph_request``). It records each call and
  returns the provider's documented 202 acceptance, so the real
  ``forward_email`` adapter and effect envelope still run.

Assumptions (all are synthetic test-only material):

* The workflow is a manual ``steps`` definition, not an event-triggered run, so
  the existing scoped public-workflow approval flow is the authority surface.
* The step names the synthetic connection ``connection``; its delegated token
  is served by the existing global ``token_storage`` seam. This avoids putting a
  credential in workflow parameters and never contacts a token endpoint.
* ``owner`` is the synthetic mailbox alias required by
  ``install_forward_graph_wire``; it is not a database user in this world and
  is never resolved against a real mailbox.
* ``ai.classify_text`` is intentionally omitted. It would add an unrelated
  model-dispatch boundary; the subject here is the approval gate and the one
  forward transport call.
"""
from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest

from core.database import get_db_session
from core.execution_state_manager import ExecutionStateManager
from core.models import HITLAction
from core.token_storage import token_storage
from core.workflow_engine import WorkflowEngine, get_workflow_engine
from tests.test_workflow_event_source_http import (
    MANAGER,
    install_forward_graph_wire,
)
from tests.test_workflow_public_approval_flow import (
    _app,
    _decide,
    _dispatch_count,
    _pending,
    _start,
    _wait_status,
    public_world,
)

pytestmark = pytest.mark.asyncio

_FORWARD_STEP_ID = "forward"
_CONNECTION_ID = "connection"
_MESSAGE_ID = "message-one"
_SYNTHETIC_MAILBOX = "owner"
_SYNTHETIC_TOKEN = "synthetic-delegated-token"


def _bind_forward_workflow(world: dict) -> dict:
    """Swap the fixture's harmless step for the real Outlook forward action.

    ``public_world`` already froze the workflow definition source via
    ``workflow_endpoints.load_workflows``; mutating this one object means the
    start and the approval resume read the same exact definition.
    """
    workflow = world["workflow"]
    workflow["name"] = "Review-gated Outlook forward"
    workflow["description"] = (
        "Forward one invoice only after the public approval is granted")
    workflow["steps"] = [{
        "id": _FORWARD_STEP_ID,
        "name": "Forward invoice to manager",
        "service": "outlook",
        "action": "forward_email",
        "connection_id": _CONNECTION_ID,
        "parameters": {
            "user_id": _SYNTHETIC_MAILBOX,
            "message_id": _MESSAGE_ID,
            "to_recipients": [MANAGER],
        },
        "continue_on_error": False,
        "timeout": None,
        "input_schema": {},
        "output_schema": {},
    }]
    return workflow


def _bind_synthetic_delegated_token(monkeypatch) -> None:
    """Serve only this synthetic connection's token through the existing seam."""

    def _get_token(provider: str):
        if provider != _CONNECTION_ID:
            return None
        return {"access_token": _SYNTHETIC_TOKEN}

    monkeypatch.setattr(token_storage, "get_token", _get_token)


async def _start_paused_forward(client, world: dict, state_manager,
                                calls: list) -> tuple:
    """Start the manual workflow and prove the wire is untouched while paused."""
    execution_id = await _start(client, world["workflow_id"])
    paused = await _wait_status(state_manager, execution_id, "PAUSED")

    assert paused["steps"][_FORWARD_STEP_ID]["status"] == "PAUSED"
    assert paused["outputs"] == {}
    assert _dispatch_count(execution_id) == 0
    assert calls == [], "no Graph request may precede the human decision"

    pending = await _pending(client)
    assert len(pending) == 1, pending
    approval = pending[0]
    assert approval["action_type"] == "forward_email"
    assert approval["agent_id"] == world["agent_id"]
    assert approval["params"]["execution_id"] == execution_id
    assert approval["params"]["step_id"] == _FORWARD_STEP_ID

    reviewed = approval["params"]["parameters"]
    assert reviewed["message_id"] == _MESSAGE_ID
    assert reviewed["to_recipients"] == [MANAGER]
    assert reviewed["user_id"] == _SYNTHETIC_MAILBOX

    # Still zero after the reviewer has fetched the material.
    assert calls == []
    return execution_id, approval


async def test_approved_forward_calls_graph_wire_exactly_once(
        public_world, monkeypatch):
    _bind_forward_workflow(public_world)
    calls = install_forward_graph_wire(monkeypatch, _SYNTHETIC_TOKEN)
    _bind_synthetic_delegated_token(monkeypatch)

    state_manager = ExecutionStateManager()
    transport = httpx.ASGITransport(app=_app(public_world))
    with patch.object(WorkflowEngine, "_notify_workflow_paused",
                      new=lambda *a, **k: None):
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            execution_id, approval = await _start_paused_forward(
                client, public_world, state_manager, calls)

            decision = await _decide(client, approval["id"], "approved")
            assert decision.status_code == 200, decision.text
            assert decision.json()["resume"]["resumed"] is True, decision.json()

            completed = await _wait_status(
                state_manager, execution_id, "COMPLETED")
            assert completed["steps"][_FORWARD_STEP_ID]["status"] == "COMPLETED"
            assert set(completed["outputs"]) == {_FORWARD_STEP_ID}
            assert _dispatch_count(execution_id) == 1

            # Exactly one isolated Graph transport call, with the reviewed
            # message, recipient, mailbox alias and delegated token.
            assert len(calls) == 1, calls
            call = calls[0]
            assert call["method"] == "POST"
            assert call["endpoint"] == "/me/messages/message-one/forward"
            assert call["user_id"] == _SYNTHETIC_MAILBOX
            assert call["access_token"] == _SYNTHETIC_TOKEN
            assert call["data"] == {
                "toRecipients": [
                    {"emailAddress": {"address": MANAGER}},
                ],
            }

            # The real adapter envelope records provider acceptance, not a
            # claim that the recipient received the message.
            accepted = completed["steps"][_FORWARD_STEP_ID]["output"]["result"]
            assert accepted["provider_accepted"] is True
            assert accepted["outcome"] == "provider_accepted"
            assert accepted["effect_uncertain"] is False

            with get_db_session() as db:
                row = db.query(HITLAction).filter(
                    HITLAction.id == approval["id"]).first()
                assert row.status == "approved"
                assert row.tenant_id == public_world["tenant_id"]
                assert row.workspace_id == public_world["workspace_id"]

            consumed = (
                completed["input_data"].get("consumed_hitl_action_ids") or [])
            assert approval["id"] in consumed

            # A duplicate continuation of the same durable execution must not
            # submit a second forward request.
            await get_workflow_engine()._run_execution(
                execution_id, public_world["workflow"])
            assert len(calls) == 1
            assert _dispatch_count(execution_id) == 1


async def test_rejected_forward_never_calls_graph_wire(
        public_world, monkeypatch):
    _bind_forward_workflow(public_world)
    calls = install_forward_graph_wire(monkeypatch, _SYNTHETIC_TOKEN)
    _bind_synthetic_delegated_token(monkeypatch)

    state_manager = ExecutionStateManager()
    transport = httpx.ASGITransport(app=_app(public_world))
    with patch.object(WorkflowEngine, "_notify_workflow_paused",
                      new=lambda *a, **k: None):
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            execution_id, approval = await _start_paused_forward(
                client, public_world, state_manager, calls)

            decision = await _decide(client, approval["id"], "rejected")
            assert decision.status_code == 200, decision.text

            failed = await _wait_status(state_manager, execution_id, "FAILED")
            assert failed["outputs"] == {}
            assert _dispatch_count(execution_id) == 0
            assert calls == [], "a rejected review must not touch Graph"

            with get_db_session() as db:
                row = db.query(HITLAction).filter(
                    HITLAction.id == approval["id"]).first()
                assert row.status == "rejected"
