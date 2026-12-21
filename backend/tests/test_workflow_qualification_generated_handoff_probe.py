"""Probe canonical persistence and the qualified runtime handoff."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from advanced_workflow_orchestrator import get_orchestrator
from ai.workflow_scheduler import WorkflowScheduler
from core import workflow_engine
from tests.test_generated_workflow_handoff import (
    AGENT_AUTO, TENANT_A, USER_A, WS_A, _catalog_rows, _deploy, _generate, harness,
)


@pytest.mark.parametrize("source", ["manual", "scheduled"])
def test_generated_classifier_dispatches_the_qualified_graph(harness, monkeypatch, source):
    classifier = {
        "id": "classify", "type": "agent", "name": "Classify fictional message",
        "action": {"kind": "compute", "service": "ai", "action": "classify_text"},
        "metadata": {"require_qualified_model": True, "categories": ["Billing", "Scheduling"]},
    }
    nodes = [classifier]
    mode = "one_off"
    if source == "scheduled":
        mode = "recurring_automation"
        classifier["dependencies"] = ["start"]
        nodes.insert(0, {"id": "start", "type": "trigger", "name": "Fictional schedule",
                         "metadata": {"schedule": "0 9 * * *"}})
    harness.drafts["draft"] = {
        "architecture_name": "Fictional qualified workflow", "execution_mode": mode, "nodes": nodes,
    }
    generated = _generate(
        harness, agent_id=AGENT_AUTO, prompt="Design a " + mode + " fictional classifier.",
    )
    workflow_id = generated["workflow_id"]
    deployed = _deploy(harness, workflow_id, generated["definition_digest"], agent_id=AGENT_AUTO)
    assert deployed.status_code == 200, deployed.text
    assert deployed.json()["input_fields"] == ["message"]
    replay = _deploy(harness, workflow_id, generated["definition_digest"], agent_id=AGENT_AUTO)
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_deployed"
    assert replay.json()["input_fields"] == ["message"]
    assert harness.recorder.calls == []
    start = AsyncMock(return_value="qualified-fixture-run")
    monkeypatch.setattr(workflow_engine, "get_workflow_engine", lambda: SimpleNamespace(start_workflow=start))
    legacy = AsyncMock(side_effect=AssertionError("qualified classifier cannot use the legacy runner"))
    monkeypatch.setattr(get_orchestrator(), "execute_workflow", legacy)
    inputs = {"message": "Fictional billing request"}
    if source == "manual":
        response = harness.client.post(f"/api/v1/workflows/workflows/{workflow_id}/execute", json=inputs)
        assert response.status_code == 200, response.text
        assert response.json()["execution_id"] == "qualified-fixture-run"
    else:
        asyncio.run(WorkflowScheduler._execute_generated_job(
            _catalog_rows(harness)[0], inputs, authorized=True, actor_user_id=USER_A,
        ))
    start.assert_awaited_once()
    legacy.assert_not_awaited()
    graph = start.call_args.args[0]
    assert graph["id"] == workflow_id
    assert graph["nodes"][0]["id"] == "classify"
    config = graph["nodes"][0]["config"]
    assert config["require_qualified_model"] is True
    assert config["parameters"] == {"text": "${input.message}", "categories": ["Billing", "Scheduling"]}
    assert start.call_args.kwargs["scope"] == {
        "tenant_id": TENANT_A, "workspace_id": WS_A, "user_id": USER_A,
    }


def test_qualified_schedule_requires_message_before_installing_job(harness):
    harness.drafts["draft"] = {
        "architecture_name": "Fictional scheduled classifier",
        "execution_mode": "recurring_automation",
        "nodes": [
            {"id": "start", "type": "trigger", "name": "Fictional schedule",
             "metadata": {"schedule": "0 9 * * *"}},
            {"id": "classify", "type": "agent", "name": "Classify fictional message",
             "dependencies": ["start"],
             "action": {"kind": "compute", "service": "ai", "action": "classify_text"},
             "metadata": {"require_qualified_model": True, "categories": ["Billing"]}},
        ],
    }
    generated = _generate(harness, agent_id=AGENT_AUTO, prompt="recurring fictional classifier")
    workflow_id = generated["workflow_id"]
    assert _deploy(harness, workflow_id, generated["definition_digest"], agent_id=AGENT_AUTO).status_code == 200
    endpoint = f"/api/v1/workflows/workflows/{workflow_id}/schedule"
    schedule = {"trigger_type": "cron", "trigger_config": {"cron_expr": "0 9 * * *"}}
    blocked = harness.client.post(endpoint, json=schedule)
    assert blocked.status_code == 422, blocked.text
    assert blocked.json()["detail"]["error"] == "message_required"
    assert harness.recorder.calls == []
    accepted = harness.client.post(endpoint, json={
        **schedule, "input_data": {"message": "Fictional billing query"},
    })
    assert accepted.status_code == 200, accepted.text
    assert len(harness.recorder.calls) == 1
    assert harness.recorder.calls[0][0][3]["message"] == "Fictional billing query"
