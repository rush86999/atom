"""Priority/context tests for ChatOrchestrator turn-fact extraction dispatch.

The real (unbound) ``ChatOrchestrator._dispatch_turn_fact_extraction`` is
exercised with ``self=None``.  Its runtime feature-flag helper and extractor
factory are patched, while the extractor itself is a small fake.  No database
or real provider is involved.
"""

import asyncio
from contextlib import suppress

import pytest

import integrations.chat_orchestrator as chat_orchestrator
from integrations.chat_orchestrator import ChatOrchestrator

from core.llm import interactive_context
from core import turn_fact_extractor
from core.llm.interactive_context import (
    is_interactive_chat,
    mark_interactive_chat,
    reset_interactive_chat,
)
from core.request_scope import (
    current_request_scope,
    reset_request_scope,
    set_request_scope,
)


class _FakeExtractor:
    """Records the exact awaited call and the context visible to the child."""

    def __init__(self, state):
        self.state = state

    async def extract_from_turn(
        self, *, user_request, final_answer, session_id, user_id
    ):
        self.state["extractor_kwargs"] = {
            "user_request": user_request,
            "final_answer": final_answer,
            "session_id": session_id,
            "user_id": user_id,
        }
        self.state["child_scope"] = current_request_scope()
        self.state["child_interactive"] = is_interactive_chat()
        self.state["child_task"] = asyncio.current_task()

        started = self.state.get("started")
        if started is not None:
            started.set()

        gate = self.state.get("gate")
        if gate is not None:
            await gate.wait()

        exc = self.state.get("exc")
        if exc is not None:
            raise exc
        return []


def _install_fakes(monkeypatch, state):
    """Patch the dispatch's runtime helpers and deterministically capture tasks."""

    def fake_get_turn_fact_extractor(**kwargs):
        state.setdefault("factory_calls", []).append(kwargs)
        return _FakeExtractor(state)

    monkeypatch.setattr(
        turn_fact_extractor,
        "extraction_enabled",
        lambda: bool(state["enabled"]),
    )
    monkeypatch.setattr(
        turn_fact_extractor,
        "get_turn_fact_extractor",
        fake_get_turn_fact_extractor,
    )

    created_tasks = []
    real_create_task = asyncio.create_task

    def capture_create_task(coro, *args, **kwargs):
        task = real_create_task(coro, *args, **kwargs)
        created_tasks.append(task)
        return task

    # The production module imports ``asyncio``; patching the module attribute
    # captures only the dispatch-created task, never any timer/sleep helper.
    monkeypatch.setattr(chat_orchestrator.asyncio, "create_task", capture_create_task)
    return created_tasks


def _record_child_resets(monkeypatch):
    """Observe the child's finally-reset without replacing its real behavior."""
    resets = []
    real_reset = interactive_context.reset_interactive_chat

    def recording_reset(token):
        resets.append(token)
        real_reset(token)

    monkeypatch.setattr(
        interactive_context, "reset_interactive_chat", recording_reset
    )
    return resets


def test_runtime_toggle_scope_arguments_and_background_child(monkeypatch):
    state = {"enabled": False}
    created_tasks = _install_fakes(monkeypatch, state)
    resets = _record_child_resets(monkeypatch)

    async def scenario():
        parent_token = mark_interactive_chat()
        scope_token = set_request_scope("ws-request", "tenant-request")
        try:
            created_tasks.clear()

            # Disabled at runtime in this process: no factory lookup and no task.
            ChatOrchestrator._dispatch_turn_fact_extraction(
                None, "request text", "answer text", "session-1", "user-1"
            )
            assert created_tasks == []
            assert state.get("factory_calls") is None
            assert is_interactive_chat() is True

            # Enabled later in the same process: dispatch now runs.
            state["enabled"] = True
            ChatOrchestrator._dispatch_turn_fact_extraction(
                None, "request text", "answer text", "session-1", "user-1"
            )
            assert len(created_tasks) == 1
            assert is_interactive_chat() is True

            # Deterministic completion: await the actual task the dispatch made.
            await created_tasks[0]
            assert len(resets) == 1
            assert is_interactive_chat() is True

            # Disabled again at runtime: no additional dispatch/factory call.
            state["enabled"] = False
            ChatOrchestrator._dispatch_turn_fact_extraction(
                None, "ignored", "ignored", None, None
            )
            assert len(created_tasks) == 1
            assert len(state["factory_calls"]) == 1
        finally:
            reset_request_scope(scope_token)
            reset_interactive_chat(parent_token)

    asyncio.run(scenario())

    assert state["factory_calls"] == [
        {"workspace_id": "ws-request", "tenant_id": "tenant-request"}
    ]
    assert state["child_scope"] == {
        "workspace_id": "ws-request",
        "tenant_id": "tenant-request",
    }
    assert state["child_interactive"] is False
    assert state["extractor_kwargs"] == {
        "user_request": "request text",
        "final_answer": "answer text",
        "session_id": "session-1",
        "user_id": "user-1",
    }


def test_extractor_failure_is_contained_and_reset_still_runs(monkeypatch):
    failure = RuntimeError("fake extraction failed")
    state = {"enabled": True, "exc": failure}
    created_tasks = _install_fakes(monkeypatch, state)
    resets = _record_child_resets(monkeypatch)

    async def scenario():
        parent_token = mark_interactive_chat()
        scope_token = set_request_scope("ws-failure", "tenant-failure")
        try:
            ChatOrchestrator._dispatch_turn_fact_extraction(
                None, "request", "answer", "session-2", "user-2"
            )
            assert len(created_tasks) == 1
            assert is_interactive_chat() is True

            with pytest.raises(RuntimeError, match="fake extraction failed"):
                await created_tasks[0]

            assert created_tasks[0].exception() is failure
            assert len(resets) == 1
            assert is_interactive_chat() is True
        finally:
            reset_request_scope(scope_token)
            reset_interactive_chat(parent_token)

    asyncio.run(scenario())


def test_cancellation_is_contained_and_reset_still_runs(monkeypatch):
    state = {"enabled": True}
    created_tasks = _install_fakes(monkeypatch, state)
    resets = _record_child_resets(monkeypatch)

    async def scenario():
        state["started"] = asyncio.Event()
        state["gate"] = asyncio.Event()
        parent_token = mark_interactive_chat()
        scope_token = set_request_scope("ws-cancel", "tenant-cancel")
        try:
            ChatOrchestrator._dispatch_turn_fact_extraction(
                None, "request", "answer", "session-3", "user-3"
            )
            assert len(created_tasks) == 1
            task = created_tasks[0]

            # Wait until the child has actually entered its awaited extraction.
            await state["started"].wait()
            assert state["child_interactive"] is False
            assert is_interactive_chat() is True

            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

            assert task.cancelled()
            assert len(resets) == 1
            assert is_interactive_chat() is True
        finally:
            reset_request_scope(scope_token)
            reset_interactive_chat(parent_token)

    asyncio.run(scenario())
