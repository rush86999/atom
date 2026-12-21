import asyncio

import pytest

from integrations.chat_orchestrator import (
    _NoRankedChatReply,
    _UseRegisteredChatCompletion,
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


def test_returns_primary_and_two_fallbacks_deduplicating_provider_model_pairs():
    handler = FakeHandler(
        [
            ("provider-a", "model-a"),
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
        ("provider-b", "model-a"),
        ("provider-c", "model-b"),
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


def test_registered_local_primary_without_streaming_flag_uses_completion():
    handler = FakeHandler([("local_ws", "local-model")])
    handler._local_served_models = (
        lambda provider: ["local-model"] if provider == "local_ws" else None
    )
    handler._local_routes = {
        "local-model": {"provider_key": "local_ws"},
    }
    service = FakeService(handler)
    scope = {"workspace_id": "workspace-1", "tenant_id": "tenant-2"}

    with pytest.raises(_UseRegisteredChatCompletion) as exc_info:
        run_rank(service, scope, [{"content": "hello"}], 1200)

    error = exc_info.value
    assert type(error) is _UseRegisteredChatCompletion
    assert isinstance(error, Exception)
    assert not isinstance(error, _NoRankedChatReply)
    assert not isinstance(error, ValueError)


def test_registered_local_primary_with_streaming_true_returns_route():
    handler = FakeHandler([("local_ws", "local-model")])
    handler._local_served_models = (
        lambda provider: ["local-model"] if provider == "local_ws" else None
    )
    handler._local_routes = {
        "local-model": {
            "provider_key": "local_ws",
            "supports_streaming": True,
        },
    }
    service = FakeService(handler)
    scope = {"workspace_id": "workspace-1", "tenant_id": "tenant-2"}

    primary, fallbacks = run_rank(
        service, scope, [{"content": "hello"}], 1200
    )

    assert primary == ("local_ws", "local-model")
    assert fallbacks == []


def test_registered_local_primary_with_nonmatching_provider_returns_route():
    handler = FakeHandler([("local_ws", "local-model")])
    handler._local_served_models = (
        lambda provider: ["local-model"] if provider == "local_ws" else None
    )
    handler._local_routes = {
        "local-model": {"provider_key": "local_other"},
    }
    service = FakeService(handler)
    scope = {"workspace_id": "workspace-1", "tenant_id": "tenant-2"}

    primary, fallbacks = run_rank(
        service, scope, [{"content": "hello"}], 1200
    )

    assert primary == ("local_ws", "local-model")
    assert fallbacks == []


def test_registered_local_backup_does_not_change_primary_route():
    handler = FakeHandler(
        [
            ("provider-a", "model-a"),
            ("local_ws", "local-model"),
        ]
    )
    handler._local_served_models = (
        lambda provider: ["local-model"] if provider == "local_ws" else None
    )
    handler._local_routes = {
        "local-model": {"provider_key": "local_ws"},
    }
    service = FakeService(handler)
    scope = {"workspace_id": "workspace-1", "tenant_id": "tenant-2"}

    primary, fallbacks = run_rank(
        service, scope, [{"content": "hello"}], 1200
    )

    assert primary == ("provider-a", "model-a")
    assert fallbacks == [("local_ws", "local-model")]


def test_accepted_reply_route_returns_stripped_provider_and_model_after_correction():
    from integrations.chat_orchestrator import _accepted_reply_route

    replies = [
        {"provider": "anthropic", "model": "claude-sonnet-4"},
        {"provider": "  openai  ", "model": "  gpt-5  "},
        {"provider": "\tgoogle\n", "model": " gemini-2.5-pro "},
    ]
    for reply in replies:
        assert _accepted_reply_route(reply) == (
            reply["provider"].strip(),
            reply["model"].strip(),
        )


def test_accepted_reply_route_rejects_invalid_or_requested_only_replies_after_correction():
    from integrations.chat_orchestrator import _accepted_reply_route

    planned_model = "planned-fallback-model"
    invalid_replies = [
        {"provider": "openai"},
        {"model": "gpt-5"},
        {"provider": "   ", "model": "gpt-5"},
        {"provider": "openai", "model": "\t\n"},
        {"provider": 123, "model": "gpt-5"},
        {"provider": "openai", "model": None},
        {"requested_provider": "openai", "requested_model": planned_model},
        "provider=openai&model=gpt-5",
        None,
    ]
    for reply in invalid_replies:
        assert _accepted_reply_route(reply) == (None, None)
