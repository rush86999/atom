"""Focused tests for typed condition results and frozen branch receipts."""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from core.workflow_endpoints import _export_event_receipt_contract
from core.workflow_engine import ConditionOutcome, WorkflowEngine


def _engine() -> WorkflowEngine:
    engine = WorkflowEngine.__new__(WorkflowEngine)
    engine.var_pattern = re.compile(r"\${([^}]+)}")
    return engine


@pytest.mark.parametrize(("condition", "expected"), [
    ("${input.count} > 5", ConditionOutcome.MATCHED),
    ("${input.count} > 9", ConditionOutcome.NOT_MATCHED),
    ("${input.missing} > 9", ConditionOutcome.UNAVAILABLE),
])
def test_condition_result_is_typed_and_bool_api_is_stable(condition, expected):
    engine = _engine()
    state = {"input_data": {"count": 6}, "outputs": {}}
    assert engine._evaluate_condition_result(condition, state) is expected
    assert engine._evaluate_condition(condition, state) is (
        expected is ConditionOutcome.MATCHED)


def _event_row(decisions, step_ids=None):
    event_id = "evt_test"
    workflow_id = "wf"
    snapshot = {
        "id": workflow_id,
        "nodes": [
            {
                "id": "trigger",
                "type": "trigger",
                "config": {"event_subscription": {
                    "enabled": True,
                    "connection_id": "connection-1",
                    "source": "provider",
                    "event_type": "record.completed",
                }},
            },
            {"id": "a", "type": "action", "config": {}},
            {"id": "b", "type": "action", "config": {}},
        ],
        "connections": [
            {"id": "edge-0", "source": "trigger", "target": "a"},
            {
                "id": "edge-1",
                "source": "a",
                "target": "b",
                "condition": "${input.ok} == true",
            },
        ],
    }
    admission = {
        "execution_id": event_id,
        "workflow_id": workflow_id,
        "owner_id": "user-1",
        "tenant_id": "tenant-1",
        "workspace_id": "workspace-1",
        "subscription_id": "trigger",
        "connection_id": "connection-1",
        "source": "provider",
        "event_type": "record.completed",
        "workflow_snapshot": snapshot,
    }
    context = {"_atom_event_admission": admission}
    if decisions is not None:
        context["_atom_branch_decisions"] = decisions
    steps = {
        "trigger": {
            "status": "COMPLETED",
            "output": {"execution_method": "durable_event_admission"},
        },
        "a": {"status": "COMPLETED", "output": {}},
        "b": {"status": "COMPLETED", "output": {}},
    }
    if step_ids is not None:
        steps = {step_id: steps[step_id] for step_id in step_ids}
    return SimpleNamespace(
        execution_id=event_id,
        workflow_id=workflow_id,
        status="completed",
        error=None,
        context=json.dumps(context),
        input_data=json.dumps({
            "_atom_execution_scope": {
                "user_id": "user-1",
                "tenant_id": "tenant-1",
                "workspace_id": "workspace-1",
            },
        }),
        steps=json.dumps(steps),
        owner_id="user-1",
        user_id="user-1",
        tenant_id="tenant-1",
        workspace_id="workspace-1",
    )


def test_export_resolves_ordinal_to_frozen_conditional_edge():
    contract = _export_event_receipt_contract(
        _event_row([{"ordinal": 1, "outcome": "matched"}]))
    assert contract["branch_decisions"] == [{
        "ordinal": 1,
        "connection_id": "edge-1",
        "source": "a",
        "target": "b",
        "outcome": "matched",
    }]


def test_export_refuses_branch_source_not_recorded_completed():
    with pytest.raises(HTTPException) as error:
        _export_event_receipt_contract(
            _event_row(
                [{"ordinal": 1, "outcome": "matched"}],
                step_ids=["trigger", "b"],
            ))
    assert error.value.status_code == 409
    assert error.value.detail["error"] == "event_branch_decisions_invalid"


def test_export_omits_absent_branch_decisions():
    contract = _export_event_receipt_contract(_event_row(None))
    assert contract["branch_decisions"] == []


@pytest.mark.parametrize("decisions", [
    [{"ordinal": 0, "outcome": "matched"}],
    [{"ordinal": 2, "outcome": "matched"}],
    [{"ordinal": 1, "outcome": "maybe"}],
    [{"ordinal": 1, "outcome": "matched"},
     {"ordinal": 1, "outcome": "not_matched"}],
])
def test_export_refuses_invalid_branch_decisions(decisions):
    with pytest.raises(HTTPException) as error:
        _export_event_receipt_contract(_event_row(decisions))
    assert error.value.status_code == 409
    assert error.value.detail["error"] == "event_branch_decisions_invalid"


def test_export_omits_absent_pruned_step_without_claiming_success():
    contract = _export_event_receipt_contract(_event_row(
        [{"ordinal": 1, "outcome": "not_matched"}],
        step_ids=["trigger", "a"]))
    assert [step["step_id"] for step in contract["steps"]] == [
        "trigger", "a"]
    assert contract["branch_decisions"] == [{
        "ordinal": 1,
        "connection_id": "edge-1",
        "source": "a",
        "target": "b",
        "outcome": "not_matched",
    }]


def _branch_proof(step_status, connections, decisions):
    reverse = {step_id: [] for step_id in step_status}
    for connection in connections:
        reverse[connection["target"]].append(connection)
    ordinals = {
        id(connection): index
        for index, connection in enumerate(connections)
        if connection.get("condition")
    }
    edges = {
        index: connection
        for index, connection in enumerate(connections)
        if connection.get("condition")
    }
    return WorkflowEngine._prove_branch_completion(
        step_status, reverse, decisions, ordinals, edges)


def test_proven_not_matched_branch_prunes_descendants():
    connections = [
        {"source": "root", "target": "classify"},
        {"source": "classify", "target": "route",
         "condition": "${classify.result.result.matched}"},
        {"source": "classify", "target": "review",
         "condition": "not ${classify.result.result.matched}"},
        {"source": "review", "target": "review_log"},
    ]
    assert _branch_proof(
        {
            "root": "COMPLETED",
            "classify": "COMPLETED",
            "route": "COMPLETED",
            "review": "PENDING",
            "review_log": "PENDING",
        },
        connections,
        {1: "matched", 2: "not_matched"},
    ) is True


def test_unproven_cycle_stays_partial_without_hanging():
    connections = [
        {"source": "root", "target": "taken",
         "condition": "${input.taken}"},
        {"source": "root", "target": "left",
         "condition": "${input.left}"},
        {"source": "left", "target": "right"},
        {"source": "right", "target": "left"},
    ]
    assert _branch_proof(
        {
            "root": "COMPLETED",
            "taken": "COMPLETED",
            "left": "PENDING",
            "right": "PENDING",
        },
        connections,
        {0: "matched", 1: "not_matched"},
    ) is False


def test_join_with_all_unselected_incoming_is_pruned_after_sources():
    connections = [
        {"source": "root", "target": "taken",
         "condition": "${input.taken}"},
        {"source": "root", "target": "left",
         "condition": "${input.left}"},
        {"source": "root", "target": "right",
         "condition": "${input.right}"},
        {"source": "left", "target": "join"},
        {"source": "right", "target": "join"},
    ]
    assert _branch_proof(
        {
            "root": "COMPLETED",
            "taken": "COMPLETED",
            "left": "PENDING",
            "right": "PENDING",
            "join": "PENDING",
        },
        connections,
        {0: "matched", 1: "not_matched", 2: "not_matched"},
    ) is True


def test_mixed_active_and_pruned_incoming_join_is_not_completed():
    connections = [
        {"source": "root", "target": "chosen"},
        {"source": "root", "target": "unselected",
         "condition": "${input.take_other}"},
        {"source": "chosen", "target": "join",
         "condition": "${input.join}"},
        {"source": "unselected", "target": "join"},
        {"source": "chosen", "target": "done",
         "condition": "${input.done}"},
    ]
    assert _branch_proof(
        {
            "root": "COMPLETED",
            "chosen": "COMPLETED",
            "unselected": "PENDING",
            "join": "PENDING",
            "done": "COMPLETED",
        },
        connections,
        {1: "not_matched", 2: "matched", 4: "matched"},
    ) is False


def test_unavailable_or_missing_evidence_stays_partial():
    connections = [
        {"source": "root", "target": "classify"},
        {"source": "classify", "target": "route",
         "condition": "${classify.result.result.category} == 'procurement'"},
        {"source": "classify", "target": "review",
         "condition": "not ${classify.result.result.matched}"},
    ]
    assert _branch_proof(
        {
            "root": "COMPLETED",
            "classify": "COMPLETED",
            "route": "PENDING",
            "review": "COMPLETED",
        },
        connections,
        {1: "unavailable", 2: "matched"},
    ) is False


def test_root_only_no_match_has_no_matched_edge_to_completed_step():
    connections = [
        {"source": "root", "target": "route",
         "condition": "${input.take_route}"},
    ]
    assert _branch_proof(
        {"root": "COMPLETED", "route": "PENDING"},
        connections,
        {0: "not_matched"},
    ) is False


def test_failed_source_cannot_prune_its_descendants():
    connections = [
        {"source": "root", "target": "chosen",
         "condition": "${input.take_chosen}"},
        {"source": "chosen", "target": "broken"},
        {"source": "broken", "target": "descendant",
         "condition": "${input.take_descendant}"},
    ]
    assert _branch_proof(
        {
            "root": "COMPLETED",
            "chosen": "COMPLETED",
            "broken": "FAILED",
            "descendant": "PENDING",
        },
        connections,
        {0: "matched", 2: "not_matched"},
    ) is False
