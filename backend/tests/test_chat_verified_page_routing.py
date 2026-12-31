import asyncio
import copy
from types import SimpleNamespace

import pytest

from ai.nlp_engine import CommandType
from integrations import chat_orchestrator


URL = "https://example.com/grounded-report"
CONTENT = f"The grounded report is available at {URL}."
RECEIPT = {
    "type": "web_page",
    "url": URL,
    "source": "approved_public_page",
    "excerpt": "Grounded excerpt from the approved page.",
    "content_hash": "a" * 64,
    "read_at": "2026-12-30T00:00:00Z",
}


class _Task:
    def __init__(self, plan=None, *, done=True, exc=None):
        self.plan = plan
        self._done = done
        self._exc = exc
        self.result_calls = 0

    def done(self):
        return self._done

    def result(self):
        self.result_calls += 1
        if self._exc is not None:
            raise self._exc
        return self.plan


def _plan(**overrides):
    values = {
        "service": "web_fetch",
        "query": URL,
        "intent": "search",
        "suggested_intent": None,
        "routing_confidence": 0.0,
        "_result_meta": {"structured_result": copy.deepcopy(RECEIPT)},
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _intent(command_type=CommandType.UNKNOWN):
    return {
        "primary_intent": "general",
        "confidence": 0.73,
        "entities": [{"type": "topic", "value": "report"}],
        "platforms": ["web"],
        "command_type": command_type,
        "raw_nlp": "raw nlu payload",
        "source": "nlu",
    }


def _decision(**overrides):
    value = {
        "requested_actions": [{"kind": "conversation"}, {"kind": "research"}],
    }
    value.update(overrides)
    return value


def _orchestrator():
    return object.__new__(chat_orchestrator.ChatOrchestrator)


def _run(
    *,
    intent=None,
    plan=None,
    task=None,
    decision=None,
    executed_block=f"Shared tool output: {URL}",
    ai_response=None,
):
    if intent is None:
        intent = _intent()
    if plan is None:
        plan = _plan()
    if task is None:
        task = _Task(plan)
    if decision is None:
        decision = _decision()
    if ai_response is None:
        ai_response = {"content": CONTENT}
    shared_tool = {"executed_tool_block": executed_block}
    return _orchestrator()._grounded_search_fallback_intent(
        intent, task, decision, shared_tool, ai_response
    )


def test_unknown_nlu_is_routed_to_search_with_grounded_receipt():
    intent = _intent()
    result = _run(intent=intent)

    assert result["primary_intent"] == chat_orchestrator.ChatIntent.SEARCH_REQUEST
    assert result["command_type"] == "search"
    assert result["confidence"] == pytest.approx(0.73)
    assert result["entities"] == intent["entities"]
    assert result["platforms"] == intent["platforms"]
    assert result is not intent


def test_unknown_command_type_accepts_real_enum_value():
    result = _run(intent=_intent(CommandType.UNKNOWN))
    assert result["primary_intent"] == chat_orchestrator.ChatIntent.SEARCH_REQUEST
    assert result["command_type"] == "search"


@pytest.mark.parametrize(
    "command_type",
    ["search", "general", "", SimpleNamespace(value="other")],
)
def test_non_unknown_nlu_is_not_rewritten(command_type):
    intent = _intent(command_type)
    result = _run(intent=intent)
    assert result is intent


@pytest.mark.parametrize(
    "overrides",
    [
        {"suggested_intent": "search"},
        {"suggested_intent": "research"},
        {"intent": "conversation"},
        {"intent": SimpleNamespace(value="other")},
    ],
)
def test_explicit_plan_labels_and_non_search_intent_fail_closed(overrides):
    intent = _intent()
    result = _run(intent=intent, plan=_plan(**overrides))
    assert result is intent


def test_unfinished_plan_task_fails_closed_without_calling_result():
    intent = _intent()
    task = _Task(_plan(), done=False)
    result = _run(intent=intent, task=task)
    assert result is intent
    assert task.result_calls == 0


@pytest.mark.parametrize(
    "exc",
    [asyncio.CancelledError("planner deadline"), RuntimeError("planner failed")],
)
def test_cancelled_or_failed_plan_task_fails_closed(exc):
    intent = _intent()
    result = _run(intent=intent, task=_Task(exc=exc))
    assert result is intent


@pytest.mark.parametrize(
    "meta",
    [
        None,
        {},
        {"structured_result": {}},
        {"structured_result": {**RECEIPT, "excerpt": ""}},
        {"structured_result": {**RECEIPT, "url": "https://other.example/page"}},
        {"structured_result": {**RECEIPT, "content_hash": "not-a-hash"}},
        {"structured_result": {**RECEIPT, "read_at": "2026-12-30T00:00:00"}},
    ],
)
def test_invalid_web_page_receipt_fails_closed(meta):
    intent = _intent()
    result = _run(intent=intent, plan=_plan(_result_meta=meta))
    assert result is intent


def test_url_must_appear_in_shared_executed_tool_block():
    intent = _intent()
    result = _run(
        intent=intent,
        executed_block="Shared tool output without the grounded URL.",
    )
    assert result is intent


def test_url_must_appear_in_validated_final_text():
    intent = _intent()
    result = _run(intent=intent, ai_response={"content": "An ungrounded answer."})
    assert result is intent


def test_blank_final_text_fails_closed():
    intent = _intent()
    result = _run(intent=intent, ai_response={"content": "   \n  "})
    assert result is intent


@pytest.mark.parametrize(
    "actions",
    [
        None,
        [],
        "research",
        ["research"],
        [None],
        [{"kind": "collaboration"}],
        [{"kind": "canvas"}],
        [{"kind": "calendar"}],
        [
            {"kind": "conversation"},
            {"kind": "research"},
            {"kind": "canvas"},
        ],
    ],
)
def test_decision_actions_must_be_nonempty_dicts_of_conversation_or_research(
    actions,
):
    intent = _intent()
    result = _run(intent=intent, decision=_decision(requested_actions=actions))
    assert result is intent


def test_ai_response_review_required_fails_closed():
    intent = _intent()
    result = _run(
        intent=intent,
        ai_response={"content": CONTENT, "review_required": True},
    )
    assert result is intent


@pytest.mark.parametrize(
    "actions",
    [
        [{"kind": "conversation"}],
        [{"kind": "research"}],
        [{"kind": "conversation"}, {"kind": "research"}],
    ],
)
def test_allowed_decision_action_combinations_still_route(actions):
    result = _run(decision=_decision(requested_actions=actions))
    assert result["primary_intent"] == chat_orchestrator.ChatIntent.SEARCH_REQUEST
    assert result["command_type"] == "search"
