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
