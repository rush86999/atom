"""Legacy local Canvas presenters get a server-owned operation identity.

The bare ``present_form`` / ``present_markdown`` / ``present_chart`` tools are
ToolRegistry entries, not ``action_registry`` writes. Normal GenericAgent
dispatch therefore never derived the operation id their producers accept.
These tests exercise the dispatch seam directly (no model/provider/network):
the same execution dedupes to one stable id, while separate executions get
separate ids.
"""
from __future__ import annotations

import asyncio

import pytest

from core.generic_agent import GenericAgent, _new_dispatch_evidence

WORKSPACE = "ws-legacy-canvas"
TENANT = "tenant-legacy-canvas"
USER = "user-legacy-canvas"

_ARGS = {
    "present_form": {
        "form_schema": {"fields": [
            {"name": "email", "type": "email", "required": True},
        ]},
        "title": "Contact info",
    },
    "present_markdown": {
        "content": "# Status\n\nAll checks passed.",
        "title": "Status",
    },
    "present_chart": {
        "chart_type": "bar_chart",
        "data": [{"x": "Alpha", "y": 1}, {"x": "Beta", "y": 2}],
        "title": "Totals",
    },
}


class _RecorderMCP:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict, dict]] = []

    async def call_tool(self, tool_name, arguments, context=None):
        self.calls.append((tool_name, dict(arguments), dict(context or {})))
        return {"success": True, "status": "applied"}


def _agent() -> GenericAgent:
    agent = object.__new__(GenericAgent)
    agent.id = "legacy-canvas-agent"
    agent.name = "Legacy Canvas Agent"
    agent.workspace_id = WORKSPACE
    agent.tenant_id = TENANT
    agent._custom_actions = {}
    agent._custom_action_specs = {}
    agent.mcp = _RecorderMCP()
    return agent


def _context(execution: str) -> dict:
    return {
        "workspace_id": WORKSPACE,
        "tenant_id": TENANT,
        "user_id": USER,
        "actor_id": USER,
        "agent_id": "legacy-canvas-agent",
        "execution_id": execution,
        "run_id": execution,
        "tier": "autonomous",
    }


@pytest.fixture(autouse=True)
def _isolate_dispatch(monkeypatch):
    # The admission refresh is unrelated to this seam and may need durable
    # state; keep the test on the normal pre-approved dispatch path.
    monkeypatch.setattr(
        GenericAgent, "_admitted_authority_denial", lambda self: None)


def _dispatch(agent, tool_name, context):
    evidence = _new_dispatch_evidence(tool_name)
    result = asyncio.run(agent._step_act_unaudited(
        tool_name, dict(_ARGS[tool_name]), context=context,
        pre_approved=True, dispatch_evidence=evidence))
    return result, evidence


@pytest.mark.parametrize("tool_name", sorted(_ARGS))
def test_normal_dispatch_mints_operation_id_without_explicit_one(tool_name):
    agent = _agent()
    context = _context("legacy-presentation-run")

    result, evidence = _dispatch(agent, tool_name, context)

    assert result.get("success") is True, result
    assert len(agent.mcp.calls) == 1
    sent_tool, _sent_args, sent_context = agent.mcp.calls[0]
    expected = agent._server_operation_id(
        tool_name, _ARGS[tool_name], context)

    assert sent_tool == tool_name
    assert expected.startswith("auto-"), expected
    assert sent_context.get("operation_id") == expected
    assert evidence.get("operation_id") == expected
    assert evidence.get("dispatched") is True


def test_operation_identity_is_stable_per_execution_and_separate_between_runs():
    agent = _agent()
    tool_name = "present_form"
    run_one = _context("legacy-presentation-run-one")

    _result, first_evidence = _dispatch(agent, tool_name, dict(run_one))
    _result, retry_evidence = _dispatch(agent, tool_name, dict(run_one))
    _result, other_run_evidence = _dispatch(
        agent, tool_name, _context("legacy-presentation-run-two"))

    first_id = first_evidence["operation_id"]
    assert retry_evidence["operation_id"] == first_id
    assert other_run_evidence["operation_id"] != first_id
    assert first_id.startswith("auto-")
    assert agent.mcp.calls[0][2]["operation_id"] == first_id
    assert agent.mcp.calls[1][2]["operation_id"] == first_id
    assert agent.mcp.calls[2][2]["operation_id"] == (
        other_run_evidence["operation_id"])


def test_other_legacy_tools_are_not_opted_in():
    agent = _agent()
    evidence = _new_dispatch_evidence("present_table")

    asyncio.run(agent._step_act_unaudited(
        "present_table", {"title": "Not a Canvas presenter"},
        context=_context("legacy-presentation-run"), pre_approved=True,
        dispatch_evidence=evidence))

    assert "operation_id" not in agent.mcp.calls[0][2]
    assert "operation_id" not in evidence
