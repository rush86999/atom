"""Exercise explicit event binding and normal dispatch preflight."""
import asyncio
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta

import pytest

from core import workflow_endpoints
from core.connection_service import ConnectionService
from core.workflow_event_activation import activation_cutoff
from core.workflow_event_admission import WorkflowEventAdmissionCoordinator
from core.workflow_event_worker import _PermanentRefusal, _validate_definition
from tests.test_generated_workflow_handoff import AGENT_AUTO, _catalog_rows, _deploy, _generate, harness
from tests.test_workflow_event_admission import _ReceiptStore, _event


def test_generated_event_binding_preserves_deploy_authority_and_frozen_admission(harness, monkeypatch):
    harness.drafts["draft"] = {
        "architecture_name": "Fictional generated event classifier",
        "execution_mode": "recurring_automation",
        "nodes": [
            {"id": "event", "type": "trigger", "name": "Generated event trigger",
             "metadata": {"trigger_event": "message.created"}},
            {"id": "classify", "type": "agent", "name": "Classify fictional topic",
             "dependencies": ["event"],
             "action": {"kind": "compute", "service": "ai", "action": "classify_text"},
             "metadata": {"require_qualified_model": True, "categories": ["Billing"]}},
        ],
    }
    generated = _generate(harness, agent_id=AGENT_AUTO, prompt="recurring fictional event classifier")
    workflow_id = generated["workflow_id"]
    deployed = _deploy(harness, workflow_id, generated["definition_digest"], agent_id=AGENT_AUTO)
    assert deployed.status_code == 200, deployed.text
    initial = _catalog_rows(harness)[0]
    assert deployed.json()["event_setup"] == {
        "event_type": "message.created", "revision": workflow_endpoints._workflow_revision(initial),
    }
    assert not initial.get("event_subscriptions")
    assert harness.recorder.calls == []
    monkeypatch.setattr(ConnectionService, "get_scoped_connection_metadata",
                        lambda db, **kwargs: {"id": kwargs["connection_id"]})
    endpoint = f"/api/v1/workflows/workflows/{workflow_id}/generated-event-binding"
    body = {
        "expected_revision": workflow_endpoints._workflow_revision(initial),
        "definition_digest": generated["definition_digest"], "connection_id": "synthetic-connection",
        "source": "synthetic-mail", "event_type": "message.created", "enabled": True,
        "text_field": "subject",
    }
    bound = harness.client.post(endpoint, json=body)
    assert bound.status_code == 200, bound.text
    active = _catalog_rows(harness)[0]
    assert active["deployment"] == initial["deployment"]
    assert active["generated_event_binding"]["enabled"] is True
    subscription = active["event_subscriptions"][0]
    assert activation_cutoff(active, subscription) is not None
    assert bound.json()["active_since"]
    assert harness.client.post(endpoint, json=body).status_code == 409
    replay = harness.client.post(endpoint, json={**body, "expected_revision": bound.json()["revision"]})
    assert replay.status_code == 200, replay.text
    assert replay.json() == bound.json()
    assert _catalog_rows(harness)[0] == active
    deploy_replay = _deploy(harness, workflow_id, generated["definition_digest"], agent_id=AGENT_AUTO)
    assert deploy_replay.status_code == 200, deploy_replay.text
    assert deploy_replay.json()["event_setup"] == {
        "event_type": "message.created", "revision": bound.json()["revision"],
        "binding": {
            "connection_id": "synthetic-connection", "source": "synthetic-mail",
            "event_type": "message.created", "enabled": True, "text_field": "subject",
        },
    }

    with harness.Session() as db:
        asyncio.run(_validate_definition(db, harness.user_a, workflow_id, active))
        changed = deepcopy(active)
        changed["nodes"][1]["config"]["parameters"]["text"] = "${input.event.payload.unselected}"
        with pytest.raises(_PermanentRefusal, match="workflow_definition_changed"):
            asyncio.run(_validate_definition(db, harness.user_a, workflow_id, changed))

    async def admit_event():
        store = _ReceiptStore()
        coordinator = WorkflowEventAdmissionCoordinator(store.lookup, store.reserve)
        event = _event(tenant=active["tenant_id"], workspace=active["workspace_id"],
                       connection=subscription["connection_id"], source=subscription["source"],
                       event_type=subscription["event_type"], owner=active["created_by"])
        cutoff = activation_cutoff(active, subscription)
        assert await coordinator.admit(
            replace(event, occurred_at=cutoff - timedelta(seconds=1)), active,
        ) is None
        event = replace(event, occurred_at=cutoff + timedelta(seconds=1))
        first = await coordinator.admit(event, active)
        second = await coordinator.admit(event, active)
        assert first and second and second.duplicate and first.event_id == second.event_id
        assert first.workflow_snapshot == active
        assert len(store.rows) == 1

    asyncio.run(admit_event())
    disabled = harness.client.post(endpoint, json={**body, "expected_revision": bound.json()["revision"], "enabled": False})
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["active_since"] is None
    stopped = _catalog_rows(harness)[0]
    assert stopped["generated_event_binding"]["enabled"] is False
    assert stopped["enabled"] is True
    assert stopped["event_subscriptions"][0]["enabled"] is False
    assert harness.recorder.calls == []
