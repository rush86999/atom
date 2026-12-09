import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from core import workflow_event_worker as worker
from core.execution_state_manager import ExecutionStateManager
from core.models import Notification, WorkflowExecution
from core.workflow_endpoints import _export_event_receipt_contract
from core.workflow_engine import WorkflowEngine
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_http import http_world, setup_source
from tests.test_workflow_event_source_registration import source_world


@pytest.mark.parametrize("response, expected", [
    ('{"category":"procurement"}', "Routed"),
    ('{"category":null}', "Review"),
])
def test_topic_routing_at_workflow_boundary(http_world, monkeypatch, response, expected):
    client, factory, provider, principal, _ = http_world
    completion = AsyncMock(return_value={
        "success": True, "content": response, "provider": "synthetic", "model": "classification-fixture",
    })
    service = type("StubClassifier", (), {"generate_completion": completion})()
    monkeypatch.setattr("core.llm_service.get_llm_service", lambda **kwargs: service)
    _, callback, item = setup_source(client, provider)

    def node(identifier, kind, service, action, **config):
        return {
            "id": identifier, "type": kind, "title": identifier, "description": "Synthetic topic routing",
            "position": {"x": 0, "y": 0}, "connections": [],
            "config": {"service": service, "action": action, **config},
        }

    def notify(identifier, title):
        return node(identifier, "action", "workflow_notification", "notify_caller",
                    parameters={"title": title, "message": "Synthetic classification"})

    saved = client.post("/api/v1/workflows/workflows", json={
        "id": "topic-rule", "name": "Topic routing", "description": "Synthetic test",
        "version": "1", "enabled": True, "triggers": ["event"],
        "nodes": [
            node("source-trigger", "trigger", "outlook", "message.created", event_subscription={
                "connection_id": "connection", "source": "outlook", "event_type": "message.created",
                "enabled": True,
            }),
            node("classify", "action", "ai", "classify_text", parameters={
                "text": "${input.event.payload.subject}", "categories": ["procurement", "support"],
            }),
            notify("route", "Routed"), notify("review", "Review"),
        ],
        "connections": [
            {"id": "source", "source": "source-trigger", "target": "classify"},
            {"id": "matched", "source": "classify", "target": "route",
             "condition": "${classify.result.result.matched}"},
            {"id": "unmatched", "source": "classify", "target": "review",
             "condition": "not ${classify.result.result.matched}"},
        ],
    })
    assert saved.status_code == 200, saved.text
    principal["signed_in"] = False
    result = client.post(callback, json={"value": [item]})
    assert result.status_code == 200 and result.json()["admitted"] == 1, result.text
    duplicate = client.post(callback, json={"value": [item]})
    assert duplicate.status_code == 200 and duplicate.json()["duplicates"] == 1, duplicate.text

    async def drain():
        engine = WorkflowEngine()
        engine.state_manager = ExecutionStateManager()
        assert await worker.process_pending_event_executions_once(engine=engine) == 1
        await asyncio.gather(*list(engine._background_tasks))

    asyncio.run(asyncio.wait_for(drain(), timeout=30))
    routed = response == '{"category":"procurement"}'
    with factory() as db:
        record = db.query(Notification).one()
        assert record.title == expected
        execution = db.query(WorkflowExecution).one()
        assert execution.execution_id.startswith("evt_")
        assert execution.status.lower() == "completed"
        steps = json.loads(execution.steps)
        assert ("route" if routed else "review") in steps
        assert ("review" if routed else "route") not in steps
        assert all(
            str(step.get("status") or "").upper() == "COMPLETED"
            for step in steps.values())
        context = json.loads(execution.context)
        assert context["_atom_branch_decisions"] == [
            {"ordinal": 1, "outcome": "matched" if routed else "not_matched"},
            {"ordinal": 2, "outcome": "not_matched" if routed else "matched"},
        ]
        receipt = _export_event_receipt_contract(execution)
    assert receipt["steps"] == [
        {"step_id": step_id, "status": "completed"} for step_id in steps]
    assert receipt["branch_decisions"] == [
        {
            "ordinal": 1,
            "connection_id": "matched",
            "source": "classify",
            "target": "route",
            "outcome": "matched" if routed else "not_matched",
        },
        {
            "ordinal": 2,
            "connection_id": "unmatched",
            "source": "classify",
            "target": "review",
            "outcome": "not_matched" if routed else "matched",
        },
    ]
    completion.assert_awaited_once()
    assert completion.call_args.kwargs["tenant_id"] == "tenant"
    assert completion.call_args.kwargs["workspace_id"] == "workspace"
