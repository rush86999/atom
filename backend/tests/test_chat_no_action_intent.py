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
    ],
)
async def test_no_action_instruction_skips_nlp(message):
    orch, nlp = _orch_with_nlp()

    result = await orch._analyze_intent(message, {})

    nlp.parse_command.assert_not_awaited()
    assert result == orch._fallback_intent_analysis(message)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message",
    [
        "Create a reminder titled 'take no action until Friday'.",
        'Create a reminder titled "No tools".',
        "Create a reminder to take no action.",
        "Find the latest sales report.",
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
