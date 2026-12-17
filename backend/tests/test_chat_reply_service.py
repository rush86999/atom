import asyncio

import pytest

from core.llm_service import LLMService
from core.llm.capability_profiles import CapabilityProfile, get_profile


MESSAGES = [{"role": "user", "content": "hello there"}]


class _RecordingHandler:
    def __init__(self):
        self.calls = []

    async def stream_completion(self, **kwargs):
        self.calls.append(kwargs)
        yield "first"
        yield "second"


class _StubService:
    def __init__(self, handler):
        self._handler = handler

    def _get_handler(self, workspace_id=None, tenant_id=None):
        return self._handler


def _run_stream(extra_kwargs):
    handler = _RecordingHandler()
    stub = _StubService(handler)

    async def collect():
        return [
            token
            async for token in LLMService.stream_completion(
                stub,
                messages=MESSAGES,
                model="explicit-model",
                provider_id="explicit-provider",
                **extra_kwargs,
            )
        ]

    tokens = asyncio.run(collect())
    return tokens, handler


@pytest.mark.parametrize(
    "extra_kwargs",
    [{}, {"ranked_routes_only": False}],
    ids=["omitted", "explicit_false"],
)
def test_default_stream_completion_does_not_forward_ladder_sweep_override(extra_kwargs):
    tokens, handler = _run_stream(extra_kwargs)

    assert tokens == ["first", "second"]
    assert len(handler.calls) == 1
    call = handler.calls[0]
    assert call["messages"] == MESSAGES
    assert call["model"] == "explicit-model"
    assert call["provider_id"] == "explicit-provider"
    assert "_allow_ladder_sweep" not in call
    assert "_ranked_routes_only" not in call


def test_ranked_routes_only_forwards_allow_ladder_sweep_false():
    tokens, handler = _run_stream({"ranked_routes_only": True})

    assert tokens == ["first", "second"]
    assert len(handler.calls) == 1
    call = handler.calls[0]
    assert call["messages"] == MESSAGES
    assert call["model"] == "explicit-model"
    assert call["provider_id"] == "explicit-provider"
    assert call["_allow_ladder_sweep"] is False
    assert call["_ranked_routes_only"] is True


def test_chat_reply_capability_profile_contract():
    profile = get_profile("chat_reply")

    assert isinstance(profile, CapabilityProfile)
    assert profile.name == "chat_reply"
    assert profile.version == "2026-12-15.1"
    assert profile.min_quality == 85
    assert profile.policy == "quality_critical"
    assert profile.preference == "economy"
    assert profile.required_capabilities == ()
    assert isinstance(profile.required_capabilities, tuple)
    assert profile.allow_cost_relaxation is False
