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


_COORDINATED_NO_TOOLS = (
    "Text only. Do not use tools or search. "
    "Do not send email, forward, publish or contact anyone."
)

_BARE_NO_TOOLS_OR_SEARCH = (
    "Synthetic arithmetic only. Reply in chat only. No tools or search. "
    "Compute 25 plus 17."
)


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
async def test_coordinated_no_tools_skips_discovery_and_llm(monkeypatch):
    monkeypatch.setattr(planner, "get_connected_services", _reach_discovery)
    requirement = {"required": True, "obligation": True, "source_kinds": ["memory"]}

    plan = await planner.plan_tool_use(
        _COORDINATED_NO_TOOLS,
        history=[],
        user_id="user-1",
        llm_service=_ExplodingLLM(),
        evidence_requirement=requirement,
        planning_timeout=0.01,
    )

    assert plan is None
    assert requirement == {"required": True, "obligation": True, "source_kinds": ["memory"]}


@pytest.mark.asyncio
async def test_bare_no_tools_or_search_skips_planning_and_llm(monkeypatch):
    monkeypatch.setattr(planner, "get_connected_services", _reach_discovery)
    requirement = {"required": True, "obligation": True, "source_kinds": ["memory"]}

    plan = await planner.plan_tool_use(
        _BARE_NO_TOOLS_OR_SEARCH,
        history=[],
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
async def test_required_read_fallback_is_blocked_by_coordinated_no_tools():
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
        message=_COORDINATED_NO_TOOLS,
    )

    assert plan is None
    assert requirement["obligation"] is True


@pytest.mark.asyncio
async def test_required_read_fallback_is_blocked_by_bare_no_tools_or_search():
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
        message=_BARE_NO_TOOLS_OR_SEARCH,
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


@pytest.mark.parametrize(
    "message",
    [
        "Separate fictional request, no tools or external actions. "
        "Earlier prices do not apply.",
        "For this exercise only, do not use any tools.",
        "No tools.",
        "No tools or external actions.",
        "No tools or search.",
        _COORDINATED_NO_TOOLS,
        _BARE_NO_TOOLS_OR_SEARCH,
        "Do not use any tools or search the web.",
        "Don't use tools or look things up.",
        "Do not search the web or use any tools.",
        "Do not use tools or browse the internet.",
    ],
)
def test_inline_and_plain_no_tools_controls_are_recognized(message):
    assert planner._explicit_no_tools_requested(message)


@pytest.mark.parametrize(
    "message",
    [
        'The task is titled "No tools or external actions" — find the matching email.',
        "Create a reminder titled 'No tools'.",
        "Create a reminder titled 'No tools, or external actions'.",
        "Look up the memo titled No Tools.",
        "Find invoices for clients with no tools coverage.",
        'The task is titled "Do not use tools or search" — find the matching email.',
        "Create a reminder titled 'Do not use tools or search'.",
        "Do not use tools for anything else; search the web for this invoice.",
        "Do not use tools unless you need to look up the invoice.",
        "Do not use tools or search the web for other clients' invoices.",
        "Do not use tools or search — use the web search tool instead.",
        'The task is titled "No tools or search" — compute 25 plus 17.',
        "Create a reminder titled 'No tools or search'.",
        "No tools or search results were found.",
        "No tools or search were used for this arithmetic.",
        "No tools or searches were performed.",
        "Find invoices for clients with no tools or search coverage.",
    ],
)
def test_quoted_and_prose_no_tools_controls_are_ignored(message):
    assert not planner._explicit_no_tools_requested(message)
