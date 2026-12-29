from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from integrations import chat_orchestrator as chat


def _orch_with_nlp(nlp_result=None):
    orch = chat.ChatOrchestrator()
    nlp = AsyncMock()
    nlp.parse_command = AsyncMock(return_value=nlp_result)
    orch.ai_engines = {"nlp": nlp}
    return orch, nlp


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message",
    [
        "Do not take any action.",
        "PLEASE\nDO NOT TAKE ANY ACTION",
        "No tools or external actions.",
        "Correction for this exercise only. The count for Pine-71 is 12. "
        "Keep the same threshold and the other count unchanged. Give both "
        "codes, counts and updated decisions in two short lines. Do not "
        "take any action.",
        "Write an internal update. No tools or external actions.",
        "Write an internal update. Do not use tools, send anything, or "
        "modify records.",
    ],
)
async def test_no_action_instruction_skips_nlp(message):
    orch, nlp = _orch_with_nlp()

    result = await orch._analyze_intent(message, {})

    nlp.parse_command.assert_not_awaited()
    assert result == orch._fallback_intent_analysis(message)
    assert result["primary_intent"] == chat.ChatIntent.AGENT_REQUEST
    assert result["command_type"] == "agent"


def test_fallback_direct_call_keeps_no_action_textual():
    message = (
        "Write an internal update. Do not use tools, send anything, or "
        "modify records."
    )
    result = chat.ChatOrchestrator()._fallback_intent_analysis(message)

    assert result["primary_intent"] == chat.ChatIntent.AGENT_REQUEST
    assert result["command_type"] == "agent"


def test_fallback_positive_send_remains_message_send():
    result = chat.ChatOrchestrator()._fallback_intent_analysis(
        "Send the internal update to the team."
    )

    assert result["primary_intent"] == chat.ChatIntent.MESSAGE_SEND


@pytest.mark.parametrize(
    "message",
    [
        "Find the latest sales report.",
        "Do not take any action. Find the latest sales report.",
    ],
)
def test_fallback_search_read_intent_is_preserved(message):
    result = chat.ChatOrchestrator()._fallback_intent_analysis(message)

    assert result["primary_intent"] == chat.ChatIntent.SEARCH_REQUEST


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message",
    [
        "Create a reminder titled 'take no action until Friday'.",
        'Create a reminder titled "No tools".',
        "Create a reminder to take no action.",
        "Find the latest sales report.",
        'Create a reminder titled "Reply with text only".',
        "Create a task for review only.",
        "Create a task to follow up with the client. Respond with text only.",
        "Create a task to draft the release notes. Produce text for review "
        "only.",
        "Create a task to review the quarterly report. Return text only for "
        "review.",
    ],
)
async def test_regular_messages_parse_with_nlp(message):
    nlp_result = SimpleNamespace(
        confidence=0.92,
        entities=[{"type": "reminder", "value": "take no action until Friday"}],
        platforms=["chat"],
        command_type="agent",
    )
    orch, nlp = _orch_with_nlp(nlp_result)

    with patch.object(
        orch,
        "_classify_intent",
        return_value=chat.ChatIntent.AGENT_REQUEST,
    ) as classify:
        result = await orch._analyze_intent(message, {})

    nlp.parse_command.assert_awaited_once_with(message)
    classify.assert_called_once_with(nlp_result)
    assert result == {
        "primary_intent": chat.ChatIntent.AGENT_REQUEST,
        "confidence": 0.92,
        "entities": [{"type": "reminder", "value": "take no action until Friday"}],
        "platforms": ["chat"],
        "command_type": "agent",
        "raw_nlp": nlp_result,
    }


@pytest.mark.asyncio
async def test_text_reply_format_does_not_block_task_handler():
    orchestrator, _ = _orch_with_nlp()
    task = AsyncMock(return_value={"success": True, "handled": True})
    orchestrator.feature_handlers = {chat.FeatureType.TASKS: task}
    message = "Create a task to call the vendor tomorrow. Respond with text only."
    result = await orchestrator._route_to_features(
        message,
        {"primary_intent": chat.ChatIntent.TASK_MANAGEMENT, "confidence": 1.0},
        {"id": "test-session"},
        None,
    )

    task.assert_awaited_once()
    assert result[chat.FeatureType.TASKS]["success"] is True
