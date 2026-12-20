import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from core.execution_state_manager import ExecutionStateManager
from core.models import Notification, WorkflowExecution
from core.workflow_engine import WorkflowEngine
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_registration import source_world


_ABSENT_BUILD = object()


@pytest.mark.parametrize(
    "category,expected,match_condition,review_condition,expected_status,expected_steps,"
    "model_build,expected_model_build",
    [
        ("billing", "Matched", "${classify.result.result.matched}", "not ${classify.result.result.matched}", "completed", {"classify", "match"}, "gpt-4o-2024-08-06", "gpt-4o-2024-08-06"),
        (None, "Review", "${classify.result.result.matched}", "not ${classify.result.result.matched}", "completed", {"classify", "review"}, "gpt-4o-2024-08-06", None),
        (None, None, "${classify.result.result.matched}", "${classify.result.result.matched}", "partial", {"classify"}, "gpt-4o-2024-08-06", None),
        ("billing", "Matched", "${classify.result.result.matched}", "${classify.result.result.undeclared_field}", "partial", {"classify", "match"}, "bad build!", None),
        ("billing", "Matched", '${classify.result.result.category} == "billing"', "not ${classify.result.result.matched}", "completed", {"classify", "match"}, "gpt-4o-latest", None),
        (None, "Review", '${classify.result.result.category} == "billing"', "not ${classify.result.result.matched}", "completed", {"classify", "review"}, "gpt-4o-2024-08-06", None),
        ("billing", "Matched", "${classify.result.result.matched}", "not ${classify.result.result.matched}", "completed", {"classify", "match"}, _ABSENT_BUILD, None),
    ],
)
def test_manual_topic_routing(
    http_world, monkeypatch, category, expected, match_condition, review_condition,
    expected_status, expected_steps, model_build, expected_model_build,
):
    client, factory, provider, _, _ = http_world
    calls_before = list(provider["calls"])
    completion_result = {
        "success": True, "content": json.dumps({"category": category}),
        "provider": "synthetic", "model": "classification-fixture",
        "response_model_identity": "verified" if category else "missing",
    }
    if model_build is not _ABSENT_BUILD:
        completion_result["response_model_build"] = model_build
    completion = AsyncMock(return_value=completion_result)
    service = type("StubClassifier", (), {"generate_completion": completion})()
    monkeypatch.setattr("core.llm_service.get_llm_service", lambda **kwargs: service)
    engine = WorkflowEngine()
    engine.state_manager = ExecutionStateManager()
    monkeypatch.setattr("core.workflow_engine.get_workflow_engine", lambda: engine)

    def action(identifier, service, action, parameters):
        return {
            "id": identifier, "type": "action", "title": identifier, "description": "Synthetic manual preset",
            "position": {"x": 0, "y": 0}, "connections": [],
            "config": {"service": service, "action": action, "parameters": parameters},
        }

    payload = {
        "id": "manual-topic-preset", "name": "Topic routing", "description": "Synthetic test",
        "version": "1", "enabled": True, "triggers": [],
        "nodes": [
            action("classify", "ai", "classify_text", {
                "text": "A customer requests a copy of their invoice.",
                "categories": ["billing", "technical support"],
            }),
            action("match", "workflow_notification", "notify_caller", {
                "title": "Matched", "message": "Synthetic classification",
            }),
            action("review", "workflow_notification", "notify_caller", {
                "title": "Review", "message": "Synthetic classification",
            }),
        ],
        "connections": [
            {"id": "matched", "source": "classify", "target": "match",
             "condition": match_condition},
            {"id": "unmatched", "source": "classify", "target": "review",
             "condition": review_condition},
        ],
    }
    saved = client.post("/api/v1/workflows/workflows", json=payload)
    assert saved.is_success, saved.text
    assert provider["calls"] == calls_before
    completion.assert_not_called()
    run = client.post("/api/v1/workflows/workflows/manual-topic-preset/execute", json={})
    assert run.is_success, run.text
    assert run.json()["execution_id"]
    with factory() as db:
        titles = [row.title for row in db.query(Notification).all()]
        assert titles == ([expected] if expected else [])
        execution = db.query(WorkflowExecution).one()
        assert execution.execution_id == run.json()["execution_id"]
        assert execution.workflow_id == "manual-topic-preset"
        assert execution.status.lower() == expected_status
        steps = json.loads(execution.steps)
        assert set(steps) == expected_steps
    assert provider["calls"] == calls_before
    completion.assert_awaited_once()
    execution_id = run.json()["execution_id"]
    receipt_url = f"/api/v1/workflows/workflows/executions/{execution_id}/export"
    export = client.get(receipt_url)
    assert export.status_code == 200, export.text
    receipt = export.json()
    assert receipt["schema"] == "atom.workflow.graph-run-receipt.v1"
    assert receipt["execution"]["execution_id"] == execution_id
    assert receipt["execution"]["status"] == expected_status
    assert {step["step_id"] for step in receipt["steps"]
            if step["status"] == "completed"} == expected_steps
    outcomes = {decision["connection_id"]: decision["outcome"]
                for decision in receipt["branch_decisions"]}
    assert len(outcomes) == 2
    assert outcomes["matched"] == ("matched" if category else "not_matched")
    assert outcomes["unmatched"] == (
        "unavailable" if "undeclared_field" in review_condition else
        "matched" if expected == "Review" else "not_matched")
    if category:
        expected_outcome = {"provider": "synthetic", "model": "classification-fixture"}
        if expected_model_build is not None:
            expected_outcome["model_build"] = expected_model_build
        assert receipt["model_outcomes"] == {"classify": expected_outcome}
    else:
        assert "model_outcomes" not in receipt
    assert "A customer requests" not in export.text
    assert "undeclared_field" not in export.text
    from core import workflow_endpoints
    catalog = Path(workflow_endpoints.WORKFLOWS_FILE)
    prior = catalog.read_bytes()
    changed = json.loads(prior)
    workflow = next(item for item in changed if item["id"] == "manual-topic-preset")
    workflow["name"] = "Changed current workflow"
    workflow["connections"][0]["id"] = "changed-current-condition"
    catalog.write_text(json.dumps(changed))
    try:
        repeated = client.get(receipt_url)
        assert repeated.status_code == 200
        assert repeated.content == export.content
        assert repeated.headers["ETag"] == export.headers["ETag"]
    finally:
        catalog.write_bytes(prior)
    completion.assert_awaited_once()
    with factory() as db:
        assert db.query(Notification).count() == int(expected is not None)


def test_manual_draft_create_goal_requires_target_date(http_world):
    client, factory, provider, _, _ = http_world
    payload = {
        "id": "manual-goal-draft", "name": "Goal draft", "description": "Synthetic test",
        "version": "1", "enabled": False, "triggers": [],
        "nodes": [
            {
                "id": "notify", "type": "action", "title": "notify", "description": "Synthetic notification",
                "position": {"x": 0, "y": 0}, "connections": [],
                "config": {"service": "workflow_notification", "action": "notify_caller",
                           "parameters": {"title": "Notify", "message": "Synthetic notification"}},
            },
            {
                "id": "create-goal", "type": "action", "title": "create-goal", "description": "Synthetic goal",
                "position": {"x": 200, "y": 0}, "connections": [],
                "config": {"service": "goal_management", "action": "create_goal",
                           "parameters": {"title": "Synthetic goal"}},
            },
        ],
        "connections": [{"id": "notify-to-goal", "source": "notify", "target": "create-goal"}],
    }
    saved = client.post("/api/v1/workflows/workflows", json=payload)
    assert saved.is_success, saved.text
    run = client.post("/api/v1/workflows/workflows/manual-goal-draft/execute", json={})
    assert run.status_code == 400, run.text
    detail = str(run.json()["detail"])
    assert "create-goal" in detail
    assert "target_date" in detail
    with factory() as db:
        assert db.query(WorkflowExecution).count() == 0
        assert db.query(Notification).count() == 0
