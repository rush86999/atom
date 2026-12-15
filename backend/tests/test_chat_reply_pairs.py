import asyncio

import pytest

from integrations.chat_orchestrator import (
    _NoRankedChatReply,
    _rank_chat_reply_routes,
)


class FakeHandler:
    def __init__(self, ranked):
        self.ranked = ranked
        self.complexity_calls = []
        self.rank_calls = []

    def analyze_query_complexity(self, content):
        self.complexity_calls.append(content)
        return "moderate"

    async def get_ranked_providers(self, complexity, **kwargs):
        self.rank_calls.append((complexity, kwargs))
        return self.ranked


class FakeService:
    def __init__(self, handler):
        self._handler = handler
        self.get_handler_calls = []

    def _get_handler(self, **kwargs):
        self.get_handler_calls.append(kwargs)
        return self._handler


def run_rank(service, scope, messages, estimated_tokens):
    return asyncio.run(
        _rank_chat_reply_routes(service, scope, messages, estimated_tokens)
    )


def test_uses_scoped_handler_and_ranks_once():
    handler = FakeHandler([("provider-a", "model-a")])
    service = FakeService(handler)
    scope = {"workspace_id": "workspace-1", "tenant_id": "tenant-2"}

    (provider, model), fallbacks = run_rank(
        service,
        scope,
        [{"content": "hello"}, {"content": "world"}],
        1500,
    )

    assert service.get_handler_calls == [
        {"workspace_id": "workspace-1", "tenant_id": "tenant-2"}
    ]
    assert handler.complexity_calls == ["hello world"]
    assert len(handler.rank_calls) == 1
    assert handler.rank_calls[0] == (
        "moderate",
        {
            "capability_profile": "chat_reply",
            "workspace_id": "workspace-1",
            "estimated_tokens": 1500,
        },
    )
    assert (provider, model) == ("provider-a", "model-a")
    assert fallbacks == []


def test_measured_positive_tokens_override_content_estimate():
    handler = FakeHandler([("provider-a", "model-a")])
    service = FakeService(handler)
    scope = {"workspace_id": "workspace-1", "tenant_id": "tenant-2"}

    run_rank(service, scope, [{"content": "x" * 8000}], 321)

    assert handler.rank_calls[0][1]["estimated_tokens"] == 321


@pytest.mark.parametrize(
    "estimated_tokens,content,expected",
    [
        (None, "short", 1000),
        (0, "short", 1000),
        (-5, "short", 1000),
        (None, "x" * 8000, 2000),
        (0, "x" * 8000, 2000),
    ],
)
def test_missing_or_nonpositive_tokens_use_conservative_estimate(
    estimated_tokens, content, expected
):
    handler = FakeHandler([("provider-a", "model-a")])
    service = FakeService(handler)
    scope = {"workspace_id": "workspace-1", "tenant_id": "tenant-2"}

    run_rank(service, scope, [{"content": content}], estimated_tokens)

    assert handler.rank_calls[0][1]["estimated_tokens"] == expected


def test_returns_primary_and_two_fallbacks_filtering_duplicate_models():
    handler = FakeHandler(
        [
            ("provider-a", "model-a"),
            ("provider-b", "model-a"),
            ("provider-c", "model-b"),
            ("provider-d", "model-c"),
            ("provider-e", "model-d"),
        ]
    )
    service = FakeService(handler)
    scope = {"workspace_id": "workspace-1", "tenant_id": "tenant-2"}

    primary, fallbacks = run_rank(
        service, scope, [{"content": "hello"}], 1200
    )

    assert primary == ("provider-a", "model-a")
    assert fallbacks == [
        ("provider-c", "model-b"),
        ("provider-d", "model-c"),
    ]


def test_empty_ranked_routes_raise_no_suitable_configured_model_error():
    handler = FakeHandler([])
    service = FakeService(handler)
    scope = {"workspace_id": "workspace-1", "tenant_id": "tenant-2"}

    with pytest.raises(_NoRankedChatReply) as exc_info:
        run_rank(service, scope, [{"content": "hello"}], 1200)

    error = exc_info.value
    assert type(error) is _NoRankedChatReply
    assert isinstance(error, ValueError)
    assert error.as_response() == {
        "success": False,
        "content": (
            "No suitable AI model is configured for chat replies. "
            "Open Settings → AI to add or enable a model, then try again."
        ),
        "error_code": "no_suitable_configured_model",
        "no_suitable_configured_model": True,
        "model": None,
        "provider": None,
    }


def test_missing_handler_raises_ordinary_value_error():
    service = FakeService(None)
    scope = {"workspace_id": "workspace-1", "tenant_id": "tenant-2"}

    with pytest.raises(ValueError) as exc_info:
        run_rank(service, scope, [{"content": "hello"}], 1200)

    assert type(exc_info.value) is ValueError
    assert not isinstance(exc_info.value, _NoRankedChatReply)
