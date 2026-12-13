"""Regression tests for explicit no-tools requests in the tool planner."""

import pytest

import core.chat_tool_planner as planner


class _DiscoveryReached(Exception):
    """Sentinel proving planning continued past the no-tools guard."""


class _ExplodingLLM:
    def __getattr__(self, name):
        raise AssertionError(f"LLM service must not be touched ({name})")


def _reach_discovery(_user_id):
    raise _DiscoveryReached


@pytest.mark.asyncio
async def test_explicit_no_tools_skips_discovery_and_llm(monkeypatch):
    monkeypatch.setattr(planner, "get_connected_services", _reach_discovery)
    requirement = {"required": True, "obligation": True, "source_kinds": ["memory"]}

    plan = await planner.plan_tool_use(
        "Use only these facts. No tools or external actions. "
        "Which of Pine-71 and Pine-17 need reordering?",
        history=[{"role": "user", "content": "Earlier we discussed Pine-71."}],
        user_id="user-1",
        llm_service=_ExplodingLLM(),
        evidence_requirement=requirement,
        planning_timeout=0.01,
    )

    assert plan is None
    assert requirement == {"required": True, "obligation": True, "source_kinds": ["memory"]}


@pytest.mark.asyncio
async def test_required_read_timeout_path_returns_none_under_no_tools():
    requirement = {
        "required": True,
        "obligation": True,
        "source_kinds": ["memory"],
        "source_kind": "memory",
    }

    plan = planner.enforce_required_read(
        None,
        evidence_requirement=requirement,
        connected=["memory"],
        message=(
            "Use only these facts. No tools or external actions. "
            "Which of Pine-71 and Pine-17 need reordering?"
        ),
    )

    assert plan is None
    assert requirement["obligation"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message",
    [
        "Look up the latest invoice for Pine-71.",
        'The task is titled "No tools or external actions" — find the matching email.',
        "Read the attached facts and summarize them. Do not change anything.",
        "Use only these facts. No external actions. Which of Pine-71 and Pine-17 need reordering?",
        "Find invoices for clients with no tools coverage.",
        "No tools are installed.",
        "Look up the memo titled No Tools.",
    ],
)
async def test_control_messages_still_reach_discovery(monkeypatch, message):
    monkeypatch.setattr(planner, "get_connected_services", _reach_discovery)

    with pytest.raises(_DiscoveryReached):
        await planner.plan_tool_use(
            message,
            history=[],
            user_id="user-1",
            llm_service=object(),
            evidence_requirement={"required": True, "obligation": True},
        )


@pytest.mark.asyncio
async def test_no_tools_in_history_does_not_suppress_current_lookup(monkeypatch):
    monkeypatch.setattr(planner, "get_connected_services", _reach_discovery)

    with pytest.raises(_DiscoveryReached):
        await planner.plan_tool_use(
            "Which of Pine-71 and Pine-17 need reordering?",
            history=[{"role": "user", "content": "No tools or external actions."}],
            user_id="user-1",
            llm_service=object(),
        )
