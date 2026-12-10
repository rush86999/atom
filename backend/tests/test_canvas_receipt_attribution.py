"""Synthetic checks for exact Canvas presentation receipt attribution.

These tests do not need a live database or the whole application: they exercise
the producer-owned extraction contract and the exact-row validator directly.
The production route that must still be exercised end-to-end is documented in
the accompanying change notes (GenericAgent ``_step_act`` / parallel batch ->
integrations or core MCP registry dispatch -> present_* -> CanvasAudit).
"""
import importlib.util
import logging
import sys
import types
from pathlib import Path

import pytest


def _ensure_module(name, **attrs):
    if name not in sys.modules:
        module = types.ModuleType(name)
        for key, value in attrs.items():
            setattr(module, key, value)
        sys.modules[name] = module
    return sys.modules[name]


def _load_canvas_tool():
    try:
        from tools import canvas_tool  # type: ignore

        return canvas_tool
    except Exception:
        pass

    # Minimal import stubs so the pure helpers can be exercised in isolation.
    _ensure_module("sqlalchemy")
    _ensure_module("sqlalchemy.orm", Session=object)
    _ensure_module("core.agent_context_resolver", AgentContextResolver=object)
    _ensure_module("core.canvas_type_registry", canvas_type_registry=object)
    _ensure_module(
        "core.chat_session_context",
        audit_agent_id=lambda value: value,
        audit_session_id=lambda value: value,
    )
    _ensure_module("core.feature_flags", FeatureFlags=object)

    class AgentExecution:
        pass

    class CanvasAudit:
        pass

    class Canvas:
        pass

    _ensure_module(
        "core.models",
        AgentExecution=AgentExecution,
        CanvasAudit=CanvasAudit,
        Canvas=Canvas,
    )
    _ensure_module(
        "core.presentation_material",
        material_sha256=lambda value: "",
        presentation_material=lambda *args, **kwargs: {},
    )
    _ensure_module(
        "core.structured_logger",
        get_logger=logging.getLogger,
    )
    _ensure_module("core.websockets", manager=object)

    path = Path(__file__).resolve().parents[1] / "tools" / "canvas_tool.py"
    spec = importlib.util.spec_from_file_location(
        "canvas_tool_receipt_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


canvas_tool = _load_canvas_tool()


class _Row:
    id = "audit-1"
    canvas_id = "canvas-1"
    action_type = "present"
    agent_id = "agent-1"
    tenant_id = "tenant-1"
    details_json = {
        "tenant_id": "tenant-1",
        "workspace_id": "workspace-1",
        "operation_id": "op-1",
        "agent_execution_id": "nested-execution-1",
    }


class _Canvas:
    tenant_id = "tenant-1"
    workspace_id = "workspace-1"


class _DB:
    def get(self, model, key):
        if key == "audit-1":
            return _Row()
        if key == "canvas-1":
            return _Canvas()
        return None


def _verified_result(**overrides):
    result = {
        "success": True,
        "audit_id": "audit-1",
        "canvas_id": "canvas-1",
        "operation_id": "op-1",
        "agent_execution_id": "nested-execution-1",
        "verification": {"status": "verified", "effect": "committed"},
    }
    result.update(overrides)
    return result


def test_receipt_copies_only_server_returned_ids():
    receipt = canvas_tool.presentation_receipt(
        "present_form",
        _verified_result(execution_id="generic-run-must-not-be-copied"),
    )
    assert receipt == {
        "audit_id": "audit-1",
        "canvas_id": "canvas-1",
        "operation_id": "op-1",
        "agent_execution_id": "nested-execution-1",
    }
    assert "execution_id" not in receipt


def test_unverified_or_non_presentation_results_are_not_receipts():
    assert canvas_tool.presentation_receipt(
        "present_form",
        _verified_result(verification={"status": "committed"}),
    ) is None
    assert canvas_tool.presentation_receipt(
        "not_a_presentation",
        _verified_result(),
    ) is None
    assert canvas_tool.presentation_receipt(
        "present_form",
        _verified_result(success=False),
    ) is None


def test_validator_requires_exact_agent_scope_and_operation():
    receipt = canvas_tool.presentation_receipt(
        "present_form", _verified_result())

    assert canvas_tool.validate_presentation_receipt(
        _DB(), receipt,
        agent_id="agent-1",
        tenant_id="tenant-1",
        workspace_id="workspace-1",
        operation_id="op-1",
    ) is not None

    assert canvas_tool.validate_presentation_receipt(
        _DB(), receipt,
        agent_id="agent-other",
        tenant_id="tenant-1",
        workspace_id="workspace-1",
        operation_id="op-1",
    ) is None
    assert canvas_tool.validate_presentation_receipt(
        _DB(), receipt,
        agent_id="agent-1",
        tenant_id="tenant-other",
        workspace_id="workspace-1",
        operation_id="op-1",
    ) is None
    assert canvas_tool.validate_presentation_receipt(
        _DB(), receipt,
        agent_id="agent-1",
        tenant_id="tenant-1",
        workspace_id="workspace-other",
        operation_id="op-1",
    ) is None
    assert canvas_tool.validate_presentation_receipt(
        _DB(), receipt,
        agent_id="agent-1",
        tenant_id="tenant-1",
        workspace_id="workspace-1",
        operation_id="op-other",
    ) is None


def test_result_cannot_relabel_the_frozen_server_operation():
    forged = canvas_tool.presentation_receipt(
        "present_form", _verified_result(operation_id="forged-op"))
    assert canvas_tool.validate_presentation_receipt(
        _DB(), forged,
        agent_id="agent-1",
        tenant_id="tenant-1",
        workspace_id="workspace-1",
        operation_id="op-1",
    ) is None


def test_resolver_requires_the_exact_retained_execution_id():
    receipt = {
        "audit_id": "audit-1",
        "canvas_id": "canvas-1",
        "operation_id": "op-1",
        "execution_id": "run-1",
    }
    assert canvas_tool.resolve_retained_presentation_receipts(
        _DB(), [receipt],
        execution_id="run-1",
        agent_id="agent-1",
        tenant_id="tenant-1",
        workspace_id="workspace-1",
    )
    # Another run in the same chat session cannot claim this row.
    assert canvas_tool.resolve_retained_presentation_receipts(
        _DB(), [receipt],
        execution_id="run-2",
        agent_id="agent-1",
        tenant_id="tenant-1",
        workspace_id="workspace-1",
    ) == []


def test_resolver_rejects_receipt_without_the_frozen_operation():
    receipt = {
        "audit_id": "audit-1",
        "canvas_id": "canvas-1",
        "execution_id": "run-1",
    }
    assert canvas_tool.resolve_retained_presentation_receipts(
        _DB(), [receipt],
        execution_id="run-1",
        agent_id="agent-1",
        tenant_id="tenant-1",
        workspace_id="workspace-1",
    ) == []
