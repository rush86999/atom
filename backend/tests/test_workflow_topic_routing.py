import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from core import workflow_event_worker as worker
from core.execution_state_manager import ExecutionStateManager
from core.models import Notification, WorkflowExecution
from core.workflow_endpoints import _export_event_receipt_contract
from core.workflow_engine import ConditionOutcome, WorkflowEngine
from core.workflow_manual_graph_receipt import project_classifier_model_outcomes
from tests.test_workflow_event_reservation import event_db
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_http import http_world, setup_source
from tests.test_workflow_event_source_registration import source_world


MATCH_BRANCHES = [
    {"id": "matched", "target": "route", "title": "Routed",
     "condition": "${classify.result.result.matched}"},
    {"id": "unmatched", "target": "review", "title": "Review",
     "condition": "not ${classify.result.result.matched}"},
]
CATEGORY_BRANCHES = [
    {"id": "matched", "target": "route", "title": "Routed",
     "condition": '${classify.result.result.category} == "procurement"'},
    {"id": "unmatched", "target": "review", "title": "Review",
     "condition": "not ${classify.result.result.matched}"},
]
THREE_WAY_BRANCHES = [
    {"id": "quote-review", "target": "quote", "title": "Quote review",
     "condition": '${classify.result.result.category} == "quote review"'},
    {"id": "service-request", "target": "service", "title": "Service request",
     "condition": '${classify.result.result.category} == "service request"'},
    {"id": "unmatched", "target": "review", "title": "Review",
     "condition": "not ${classify.result.result.matched}"},
]


_ABSENT_BUILD = object()


@pytest.mark.parametrize(
    "response, expected, chosen, categories, route_branches, model_build, expected_model_build", [
    # Existing two-way cases: boolean match, then exact-category match.
    ('{"category":"procurement"}', "Routed", "route",
     ["procurement", "support"], MATCH_BRANCHES,
     "gpt-4o-2024-08-06", "gpt-4o-2024-08-06"),
    ('{"category":null}', "Review", "review",
     ["procurement", "support"], MATCH_BRANCHES, "gpt-4o-2024-08-06", None),
    ('{"category":"procurement"}', "Routed", "route",
     ["procurement", "support"], CATEGORY_BRANCHES, "bad build!", None),
    ('{"category":null}', "Review", "review",
     ["procurement", "support"], CATEGORY_BRANCHES, "gpt-4o-2024-08-06", None),
    # Three-way exact multiword categories; null falls through to review.
    ('{"category":"quote review"}', "Quote review", "quote",
     ["quote review", "service request"], THREE_WAY_BRANCHES,
     "gpt-4o-2024-08-06", "gpt-4o-2024-08-06"),
    ('{"category":"service request"}', "Service request", "service",
     ["quote review", "service request"], THREE_WAY_BRANCHES, _ABSENT_BUILD, None),
    ('{"category":null}', "Review", "review",
     ["quote review", "service request"], THREE_WAY_BRANCHES, "gpt-4o-2024-08-06", None),
    ('{"category":"procurement"}', "Routed", "route",
     ["procurement", "support"], MATCH_BRANCHES, "gpt-4o-latest", None),
])
def test_topic_routing_at_workflow_boundary(
    http_world, monkeypatch, response, expected, chosen, categories, route_branches,
    model_build, expected_model_build,
):
    client, factory, provider, principal, _ = http_world
    completion_result = {
        "success": True, "content": response, "provider": "synthetic", "model": "classification-fixture",
        "response_model_identity": "verified" if chosen != "review" else "missing",
    }
    if model_build is not _ABSENT_BUILD:
        completion_result["response_model_build"] = model_build
    completion = AsyncMock(return_value=completion_result)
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
                "text": "${input.event.payload.subject}", "categories": categories,
            }),
            *[notify(branch["target"], branch["title"]) for branch in route_branches],
        ],
        "connections": [
            {"id": "source", "source": "source-trigger", "target": "classify"},
            *[
                {
                    "id": branch["id"], "source": "classify", "target": branch["target"],
                    "condition": branch["condition"],
                }
                for branch in route_branches
            ],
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
    with factory() as db:
        record = db.query(Notification).one()
        assert record.title == expected
        execution = db.query(WorkflowExecution).one()
        assert execution.execution_id.startswith("evt_")
        assert execution.status.lower() == "completed"
        steps = json.loads(execution.steps)
        targets = [branch["target"] for branch in route_branches]
        assert chosen in steps
        assert all(target not in steps for target in targets if target != chosen)
        assert all(
            str(step.get("status") or "").upper() == "COMPLETED"
            for step in steps.values())
        expected_decisions = [
            {
                "ordinal": ordinal,
                "connection_id": branch["id"],
                "source": "classify",
                "target": branch["target"],
                "outcome": "matched" if branch["target"] == chosen else "not_matched",
            }
            for ordinal, branch in enumerate(route_branches, 1)
        ]
        context = json.loads(execution.context)
        assert context["_atom_branch_decisions"] == [
            {"ordinal": decision["ordinal"], "outcome": decision["outcome"]}
            for decision in expected_decisions
        ]
        receipt = _export_event_receipt_contract(execution)
    assert receipt["steps"] == [
        {"step_id": step_id, "status": "completed"} for step_id in steps]
    assert receipt["branch_decisions"] == expected_decisions
    principal["signed_in"] = True
    exported = client.get(f"/api/v1/workflows/workflows/executions/{execution.execution_id}/export")
    assert exported.status_code == 200, exported.text
    document = exported.json()
    if chosen == "review":
        assert "model_outcomes" not in document
    else:
        expected_outcome = {"provider": "synthetic", "model": "classification-fixture"}
        if expected_model_build is not None:
            expected_outcome["model_build"] = expected_model_build
        assert document["model_outcomes"] == {"classify": expected_outcome}
    assert '"response_model_identity"' not in exported.text

    completion.assert_awaited_once()
    assert completion.call_args.kwargs["tenant_id"] == "tenant"
    assert completion.call_args.kwargs["workspace_id"] == "workspace"


@pytest.mark.parametrize("result_fields, expected", [
    ({"response_model_build": "gpt-4o-2024-08-06"},
     {"classify": {"provider": "synthetic", "model": "classification-fixture",
                   "model_build": "gpt-4o-2024-08-06"}}),
    ({}, {"classify": {"provider": "synthetic", "model": "classification-fixture"}}),
    ({"response_model_build": None},
     {"classify": {"provider": "synthetic", "model": "classification-fixture"}}),
    ({"response_model_build": 123},
     {"classify": {"provider": "synthetic", "model": "classification-fixture"}}),
    ({"response_model_build": "gpt-4o-latest"},
     {"classify": {"provider": "synthetic", "model": "classification-fixture"}}),
    ({"response_model_build": "bad build!"},
     {"classify": {"provider": "synthetic", "model": "classification-fixture"}}),
    ({"response_model_identity": "missing"}, {}),
    ({"response_model_identity": "verified "}, {}),
    ({"provider": "bad provider!"}, {}),
    ({"model": "bad model!"}, {}),
])
def test_classifier_model_build_receipt_compatibility(result_fields, expected):
    result = {
        "action": "classify_text",
        "status": "success",
        "response_model_identity": "verified",
        "provider": "synthetic",
        "model": "classification-fixture",
    }
    result.update(result_fields)
    steps = {
        "classify": {
            "status": "COMPLETED",
            "output": {
                "execution_method": "service_registry",
                "service": "ai",
                "action": "classify_text",
                "status": "success",
                "result": result,
            },
        },
    }
    assert project_classifier_model_outcomes(steps, ["classify"]) == expected


_ABSENT_CATEGORY = object()


def _classifier_category_state(category=_ABSENT_CATEGORY):
    leaf = {} if category is _ABSENT_CATEGORY else {"category": category}
    return {"outputs": {"classify": {"result": {"result": leaf}}}}


@pytest.mark.parametrize("category,expected", [
    ("procurement", ConditionOutcome.MATCHED),
    ("support", ConditionOutcome.NOT_MATCHED),
    (None, ConditionOutcome.NOT_MATCHED),
])
def test_category_string_equality_outcomes(category, expected):
    engine = WorkflowEngine()
    condition = '${classify.result.result.category} == "procurement"'
    assert engine._evaluate_condition_result(
        condition, _classifier_category_state(category)) is expected


@pytest.mark.parametrize("condition", [
    '"procurement" == ${classify.result.result.category}',
    "${classify.result.result.category} == 'procurement'",
])
def test_reversed_and_single_quoted_null_equality_is_not_matched(condition):
    engine = WorkflowEngine()
    state = _classifier_category_state(None)
    assert engine._evaluate_condition_result(
        condition, state) is ConditionOutcome.NOT_MATCHED
    assert engine._evaluate_condition(condition, state) is False


@pytest.mark.parametrize("condition", [
    '${classify.result.result.category} != "procurement"',
    "not ${classify.result.result.category}",
    'not (${classify.result.result.category} == "procurement")',
    "${classify.result.result.category}",
    '${classify.result.result.category} == 1',
    '${classify.result.result.category} == "procurement" and true',
    '${classify.result.result.category} == "procurement" == "procurement"',
    '${classify.result.result.category} == ',
])
def test_other_explicit_null_condition_shapes_remain_unavailable(condition):
    engine = WorkflowEngine()
    assert engine._evaluate_condition_result(
        condition, _classifier_category_state(None)
    ) is ConditionOutcome.UNAVAILABLE


@pytest.mark.parametrize("state", [
    {},
    {"outputs": {}},
    {"outputs": {"classify": None}},
    {"outputs": {"classify": {}}},
    {"outputs": {"classify": {"result": {}}}},
    {"outputs": {"classify": {"result": {"result": None}}}},
    {"outputs": {"classify": {"result": {"result": {}}}}},
])
def test_absent_or_unavailable_category_remains_unavailable(state):
    engine = WorkflowEngine()
    condition = '${classify.result.result.category} == "procurement"'
    assert engine._evaluate_condition_result(
        condition, state) is ConditionOutcome.UNAVAILABLE
    assert engine._evaluate_condition(condition, state) is False


def test_multiple_references_with_a_null_leaf_remain_unavailable():
    engine = WorkflowEngine()
    state = {"outputs": {
        "classify": {"result": {"result": {"category": None}}},
        "other": {"category": "procurement"},
    }}
    condition = (
        '${classify.result.result.category} == "procurement" and '
        '${other.category} == "procurement"'
    )
    assert engine._evaluate_condition_result(
        condition, state) is ConditionOutcome.UNAVAILABLE

@pytest.mark.parametrize("result,expected", [
    ({}, ConditionOutcome.MATCHED),
    ({"response_model_identity": None}, ConditionOutcome.MATCHED),
    ({"response_model_identity": "missing"}, ConditionOutcome.NOT_MATCHED),
    ({"response_model_identity": "verified"}, ConditionOutcome.NOT_MATCHED),
    ({"response_model_identity": False}, ConditionOutcome.NOT_MATCHED),
])
def test_missing_field_condition_only_matches_absent_or_null_values(result, expected):
    state = {"outputs": {"classify": {"result": result}}}
    condition = "is_missing(${classify.result.response_model_identity})"
    assert WorkflowEngine()._evaluate_condition_result(condition, state) is expected


@pytest.mark.parametrize("condition", [
    "is_missing()",
    "is_missing(classify.result.response_model_identity)",
    "is_missing(${classify..response_model_identity})",
    "is_missing(${classify.result.response_model_identity}) or true",
])
def test_invalid_missing_field_condition_stays_unavailable(condition):
    assert WorkflowEngine()._evaluate_condition_result(
        condition, {"outputs": {}}
    ) is ConditionOutcome.UNAVAILABLE
