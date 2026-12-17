# -*- coding: utf-8 -*-
"""F5 — local planning eligibility (Phase D finding, repaired).

Failing shape (candidate 68729ebe4, ``ATOM_LOCAL_ONLY=true``, healthy
``llama3.1:8b``): the structured/planning leg ranked ZERO candidates
("BPC cost-priority: NO candidate clears quality floor 85 ... ranking all
0 candidates by cost") and the turn ended with the ``no_llm_provider``
sentinel — while the SAME turn's explicit stream leg served from ollama in
the same window. Root cause: the auto-initialized local runtime never
entered the BPC candidate pool (the public pricing cache carries no entry
attributable to it).

Repair contract pinned here THROUGH the real ranking/dispatch path:

* healthy runtime (probe UP + the declared model actually pulled) → the
  route enters the pool, survives the quality/capability/plan gates, and
  is returned by ``get_optimal_provider``;
* probe DOWN, model not pulled, unknown model → nothing is admitted; an
  unavailable local runtime stays a truthful no-provider outcome;
* mixed mode (local-only off) → ranking unchanged (no silent admission);
* the LOCAL-ONLY boundary still blocks cloud providers on the fallback path.
"""
import asyncio
import os

os.environ.setdefault("TESTING", "1")

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from tests.test_oracle_mini_app_host_mutations import host
from core.models import Tenant, Workspace, TokenUsage

from core.llm.byok_handler import (
    BYOKHandler,
    NoProvidersConfiguredError,
    QueryComplexity,
)
from core.llm.provider_policy import ProviderPolicy

LOCAL_MODEL = "llama3.1:8b"
LOCAL_PROVIDER = "ollama"
DEFAULT_MODEL = "llama3:8b"
PLANNING_MODEL = "qwen2.5-coder:14b"
COMPACT_PROFILE = "employee_adaptive_planning_compact"


def _handler(workspace_id="ws-f5") -> BYOKHandler:
    return BYOKHandler(
        workspace_id=workspace_id, tenant_id="tenant-f5", provider_id="auto")


def _set_local_only(value: bool) -> None:
    os.environ["ATOM_LOCAL_ONLY"] = "true" if value else "false"
    from core.privsec.local_only_guard import LocalOnlyGuard

    LocalOnlyGuard.reset_cache()


@pytest.fixture(autouse=True)
def _restore_local_only():
    yield
    os.environ.pop("ATOM_LOCAL_ONLY", None)
    from core.privsec.local_only_guard import LocalOnlyGuard

    LocalOnlyGuard.reset_cache()


def _freeze_pool(handler: BYOKHandler, monkeypatch, models=None):
    """Deterministic offline pricing pool (same pattern as
    ``test_structured_dispatch_policy``): no network source, no DB reload."""
    from core.dynamic_pricing_fetcher import get_pricing_fetcher

    fetcher = get_pricing_fetcher()

    async def _empty():
        return {}

    monkeypatch.setattr(fetcher, "fetch_litellm_pricing", _empty)
    monkeypatch.setattr(fetcher, "fetch_openrouter_pricing", _empty)
    monkeypatch.setattr(fetcher, "fetch_opencode_pricing", _empty)
    fetcher.last_fetch = None
    fetcher.pricing_cache = dict(models or {})
    monkeypatch.setattr(
        "core.dynamic_pricing_fetcher._pricing_initialized", True)
    monkeypatch.setattr(
        "core.llm.byok_handler.get_pricing_fetcher_initialized_sync",
        lambda auto_refresh=True, force_refresh=False: fetcher,
    )
    monkeypatch.setattr(handler, "_load_local_providers", lambda: None)
    handler.clients = {}
    handler.async_clients = {}
    return fetcher


def _set_probe(handler: BYOKHandler, monkeypatch, state, pulled):
    monkeypatch.setattr(
        handler, "_ollama_runtime_state", lambda: (state, set(pulled)))


def _plan(handler: BYOKHandler, capability_profile=None):
    kwargs = {}
    if capability_profile is not None:
        kwargs["capability_profile"] = capability_profile
    return handler.get_ranked_providers(
        QueryComplexity.SIMPLE,
        task_type="planning",
        tenant_plan="free",
        is_managed_service=True,
        requires_tools=True,
        requires_structured=True,
        **kwargs,
    )


def _planning_handler(monkeypatch, served, context_window=8192):
    handler = _handler()
    _freeze_pool(handler, monkeypatch)
    handler.clients[LOCAL_PROVIDER] = MagicMock()
    handler.async_clients[LOCAL_PROVIDER] = MagicMock()
    handler.provider_policy = ProviderPolicy()
    _set_local_only(True)
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("OLLAMA_CONTEXT_WINDOW", raising=False)
    _set_probe(handler, monkeypatch, "up", served)
    monkeypatch.setattr(
        handler,
        "_probe_runtime_context_window",
        lambda model: context_window,
    )
    return handler


def _assert_default_route(routes) -> None:
    assert routes[0] == (LOCAL_PROVIDER, LOCAL_MODEL)


def test_compact_planning_prefers_exact_qwen_and_does_not_leak(monkeypatch):
    models = {LOCAL_MODEL, DEFAULT_MODEL, PLANNING_MODEL}
    handler = _planning_handler(monkeypatch, models, context_window=32768)

    normal_before = list(_plan(handler))
    compact = list(_plan(handler, capability_profile=COMPACT_PROFILE))
    normal_after = list(_plan(handler))

    assert compact[0] == (LOCAL_PROVIDER, PLANNING_MODEL)
    assert (LOCAL_PROVIDER, PLANNING_MODEL) not in normal_before
    assert (LOCAL_PROVIDER, PLANNING_MODEL) not in normal_after
    _assert_default_route(normal_before)
    _assert_default_route(normal_after)

    handler._local_routes.pop(PLANNING_MODEL, None)
    normal_without_own = list(_plan(handler))
    assert normal_without_own[0] == (LOCAL_PROVIDER, LOCAL_MODEL)
    assert (LOCAL_PROVIDER, PLANNING_MODEL) not in normal_without_own


def test_compact_planning_requires_sufficient_live_context(monkeypatch):
    models = {LOCAL_MODEL, DEFAULT_MODEL, PLANNING_MODEL}
    handler = _planning_handler(monkeypatch, models, context_window=8192)

    compact = list(_plan(handler, capability_profile=COMPACT_PROFILE))

    assert compact[0] == (LOCAL_PROVIDER, LOCAL_MODEL)
    assert (LOCAL_PROVIDER, PLANNING_MODEL) not in compact


def test_compact_planning_requires_exact_full_tag(monkeypatch):
    models = {
        LOCAL_MODEL,
        DEFAULT_MODEL,
        "qwen2.5-coder",
        "qwen2.5-coder:7b",
    }
    handler = _planning_handler(monkeypatch, models, context_window=32768)

    compact = list(_plan(handler, capability_profile=COMPACT_PROFILE))

    assert compact[0] == (LOCAL_PROVIDER, LOCAL_MODEL)
    assert (LOCAL_PROVIDER, "qwen2.5-coder") not in compact
    assert (LOCAL_PROVIDER, "qwen2.5-coder:7b") not in compact
    assert (LOCAL_PROVIDER, PLANNING_MODEL) not in compact


def test_compact_planning_respects_env_pins(monkeypatch):
    models = {LOCAL_MODEL, DEFAULT_MODEL, PLANNING_MODEL}

    handler_pinned_model = _planning_handler(
        monkeypatch, models, context_window=32768)
    monkeypatch.setenv("OLLAMA_MODEL", LOCAL_MODEL)
    pinned = list(
        _plan(handler_pinned_model, capability_profile=COMPACT_PROFILE))
    assert pinned[0] == (LOCAL_PROVIDER, LOCAL_MODEL)
    assert (LOCAL_PROVIDER, PLANNING_MODEL) not in pinned

    handler_low_context = _planning_handler(
        monkeypatch, models, context_window=32768)
    monkeypatch.setenv("OLLAMA_CONTEXT_WINDOW", "16384")
    low_context = list(
        _plan(handler_low_context, capability_profile=COMPACT_PROFILE))
    assert low_context[0] == (LOCAL_PROVIDER, LOCAL_MODEL)
    assert (LOCAL_PROVIDER, PLANNING_MODEL) not in low_context

    handler_ok_context = _planning_handler(
        monkeypatch, models, context_window=32768)
    monkeypatch.setenv("OLLAMA_CONTEXT_WINDOW", "32768")
    ok_context = list(
        _plan(handler_ok_context, capability_profile=COMPACT_PROFILE))
    assert ok_context[0] == (LOCAL_PROVIDER, PLANNING_MODEL)


def test_saved_preference_ranks_first(monkeypatch):
    models = {LOCAL_MODEL, DEFAULT_MODEL, PLANNING_MODEL}
    handler = _planning_handler(monkeypatch, models, context_window=32768)
    monkeypatch.setattr(
        handler, "_preference_pair", lambda: (LOCAL_PROVIDER, LOCAL_MODEL))

    routes = list(_plan(handler, capability_profile=COMPACT_PROFILE))

    assert routes[0] == (LOCAL_PROVIDER, LOCAL_MODEL)
    assert (LOCAL_PROVIDER, PLANNING_MODEL) not in routes


class TestHealthyLocalPositive:
    def test_local_only_planning_ranks_the_healthy_runtime(self, monkeypatch):
        _set_local_only(True)
        handler = _handler()
        _freeze_pool(handler, monkeypatch)
        handler.clients[LOCAL_PROVIDER] = MagicMock()
        _set_probe(handler, monkeypatch, "up", {LOCAL_MODEL, "llama3.1"})

        pairs = [(p, m) for p, m in _plan(handler)]
        assert (LOCAL_PROVIDER, LOCAL_MODEL) in pairs, (
            "the healthy local runtime's declared, pulled model must reach "
            f"the planning pool; got {pairs}")

    def test_optimal_provider_returns_the_local_route(self, monkeypatch):
        _set_local_only(True)
        handler = _handler()
        _freeze_pool(handler, monkeypatch)
        handler.clients[LOCAL_PROVIDER] = MagicMock()
        _set_probe(handler, monkeypatch, "up", {LOCAL_MODEL, "llama3.1"})

        chosen = handler.get_optimal_provider(
            QueryComplexity.SIMPLE, "planning", True, "free", True,
            requires_tools=True, requires_structured=True,
        )
        assert tuple(chosen) == (LOCAL_PROVIDER, LOCAL_MODEL), (
            f"the planning dispatch must select the local route; got {chosen}")

    def test_provider_serves_model_agrees_with_the_probe(self, monkeypatch):
        _set_local_only(True)
        handler = _handler()
        _freeze_pool(handler, monkeypatch)
        handler.clients[LOCAL_PROVIDER] = MagicMock()
        _set_probe(handler, monkeypatch, "up", {LOCAL_MODEL, "llama3.1"})
        assert handler._provider_serves_model(LOCAL_PROVIDER, LOCAL_MODEL)
        assert not handler._provider_serves_model(
            LOCAL_PROVIDER, "mixtral:8x7b"), (
            "an identifier the runtime does not advertise stays excluded")


class TestUnavailableNegatives:
    def test_probe_down_admits_nothing(self, monkeypatch):
        _set_local_only(True)
        handler = _handler()
        _freeze_pool(handler, monkeypatch)
        handler.clients[LOCAL_PROVIDER] = MagicMock()
        _set_probe(handler, monkeypatch, "down", set())

        pairs = [(p, m) for p, m in _plan(handler)]
        assert (LOCAL_PROVIDER, LOCAL_MODEL) not in pairs
        with pytest.raises(NoProvidersConfiguredError):
            tuple(handler.get_optimal_provider(
                QueryComplexity.SIMPLE, "planning", True, "free", True,
                requires_tools=True, requires_structured=True))

    def test_model_not_pulled_is_not_admitted(self, monkeypatch):
        _set_local_only(True)
        handler = _handler()
        _freeze_pool(handler, monkeypatch)
        handler.clients[LOCAL_PROVIDER] = MagicMock()
        _set_probe(handler, monkeypatch, "up", {"qwen3:4b"})

        pairs = [(p, m) for p, m in _plan(handler)]
        assert (LOCAL_PROVIDER, LOCAL_MODEL) not in pairs, (
            "the declared model is only admitted when the runtime actually "
            f"serves it; got {pairs}")
        assert not handler._provider_serves_model(LOCAL_PROVIDER, LOCAL_MODEL)


class TestDocumentedDefaultModel:
    def test_ollama_model_unset_admits_the_documented_default(self, monkeypatch):
        """The quickstart-generated .env does not set OLLAMA_MODEL; the
        product's documented default for the auto runtime is llama3:8b
        (settings_catalog / byok_endpoints). With that model pulled and
        OLLAMA_MODEL unset, the planning pool must contain it — the exact
        documented configuration the F5 regression covers."""
        _set_local_only(True)
        monkeypatch.delenv("OLLAMA_MODEL", raising=False)
        handler = _handler()
        _freeze_pool(handler, monkeypatch)
        handler.clients[LOCAL_PROVIDER] = MagicMock()
        _set_probe(handler, monkeypatch, "up", {"llama3", "llama3:8b"})

        pairs = [(p, m) for p, m in _plan(handler)]
        assert (LOCAL_PROVIDER, "llama3:8b") in pairs, (
            f"the documented default must be admitted when pulled; got {pairs}")

    def test_fallback_never_returns_an_unserved_local_pair(self, monkeypatch):
        """Probe up but the declared model NOT pulled: the absolute fallback
        must skip the pair (a local probe is authoritative — 'unserved', not
        'unknown'), so the turn reports truthful unavailability."""
        _set_local_only(True)
        monkeypatch.delenv("OLLAMA_MODEL", raising=False)
        handler = _handler()
        _freeze_pool(handler, monkeypatch)
        handler.clients[LOCAL_PROVIDER] = MagicMock()
        _set_probe(handler, monkeypatch, "up", {"qwen3:4b"})

        with pytest.raises(NoProvidersConfiguredError):
            tuple(handler.get_optimal_provider(
                QueryComplexity.SIMPLE, "planning", True, "free", True,
                requires_tools=False, requires_structured=False))


class TestMixedModeUnchanged:
    def test_no_admission_outside_local_only(self, monkeypatch):
        _set_local_only(False)
        handler = _handler()
        _freeze_pool(handler, monkeypatch, models={
            "gpt-4o-mini": {
                "litellm_provider": "openai",
                "max_input_tokens": 128000,
                "supports_tools": True,
            },
        })
        handler.clients[LOCAL_PROVIDER] = MagicMock()
        handler.clients["openai"] = MagicMock()
        _set_probe(handler, monkeypatch, "up", {LOCAL_MODEL, "llama3.1"})

        pairs = [(p, m) for p, m in _plan(handler)]
        assert ("openai", "gpt-4o-mini") in pairs, (
            f"mixed-mode ranking is unchanged; got {pairs}")
        assert (LOCAL_PROVIDER, LOCAL_MODEL) not in pairs, (
            "the runtime stamp is scoped to local-only mode — mixed-mode "
            f"routing must not silently change; got {pairs}")

    def test_cloud_fallback_blocked_under_local_only(self, monkeypatch):
        _set_local_only(True)
        handler = _handler()
        _freeze_pool(handler, monkeypatch, models={
            "gpt-4o-mini": {
                "litellm_provider": "openai",
                "max_input_tokens": 128000,
                "supports_tools": True,
            },
        })
        handler.clients[LOCAL_PROVIDER] = MagicMock()
        handler.clients["openai"] = MagicMock()
        _set_probe(handler, monkeypatch, "down", set())

        with pytest.raises(NoProvidersConfiguredError):
            tuple(handler.get_optimal_provider(
                QueryComplexity.SIMPLE, "planning", True, "free", True,
                requires_tools=False, requires_structured=False)), (
                "with the local runtime down, the fallback path must not "
                "re-admit a cloud provider under local-only policy")

    def test_local_route_is_plan_exempt_in_mixed_mode(self, monkeypatch):
        """Local hardware bills nobody: the free-plan allowlist must not
        hide it — the registered-local rule, applied to the auto runtime
        (pinned; review finding 10)."""
        _set_local_only(False)
        handler = _handler()
        _freeze_pool(handler, monkeypatch, models={
            "llama-3.3-70b-versatile": {
                "litellm_provider": "ollama",
                "max_input_tokens": 128000,
                "supports_tools": True,
            },
        })
        handler.clients[LOCAL_PROVIDER] = MagicMock()
        _set_probe(handler, monkeypatch, "up", {"llama-3.3-70b-versatile"})

        pairs = [(p, m) for p, m in _plan(handler)]
        assert (LOCAL_PROVIDER, "llama-3.3-70b-versatile") in pairs, (
            "the free-plan allowlist must not hide the workspace's own "
            f"local hardware; got {pairs}")


def _registered_route_handler(monkeypatch, *, supports_tools=False):
    """A registered local route whose declared quality is below the floor."""
    _set_local_only(True)
    handler = _handler()
    _freeze_pool(handler, monkeypatch)
    provider_key = "local_abc12345"
    client = MagicMock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(
            message=SimpleNamespace(content="PONG"),
            finish_reason="stop")],
        usage=SimpleNamespace(
            prompt_tokens=4, completion_tokens=1, total_tokens=5),
        model=LOCAL_MODEL,
    )
    handler.clients = {provider_key: client}
    handler.async_clients = {}
    handler._local_routes = {LOCAL_MODEL: {
        "provider_key": provider_key,
        "workspace_id": "ws-f5",
        "provider_id": "registered-local",
        "provider_type": "ollama",
        "supports_tools": supports_tools,
        "supports_vision": False,
        "supports_reasoning": False,
        "quality_score": 0.5,
        "context_window": 131072,
    }}
    monkeypatch.setattr(handler, "_load_local_providers", lambda: None)
    return handler, provider_key, client


def _run_generate(handler, *, task_type="chat"):
    db = MagicMock()
    db.__enter__.return_value = db
    db.query.return_value.filter.return_value.first.return_value = None
    with patch.object(handler, "_is_trial_restricted",
                      return_value=False), \
         patch("core.llm.byok_handler.llm_usage_tracker") as tracker, \
         patch("core.llm.byok_handler.get_db_session", return_value=db):
        tracker.is_budget_exceeded.return_value = False
        return asyncio.run(handler.generate_response(
            "hello", task_type=task_type))


class TestNonStreamingAbsoluteFallback:
    def test_registered_local_route_below_floor_is_dispatchable(
            self, monkeypatch, host):
        """Non-streaming calls must use the same absolute fallback as the
        stream leg.

        The acceptance review retry (2026-10-27) called generate_response
        while the primary stream leg served Ollama. The workspace had
        registered llama3.1:8b at the product-default quality 0.5, below the
        planning floor, so BPC ranked zero candidates; the static fallback
        was cloud-only and local-only removed it, and generate_response
        returned the 54-char "No eligible LLM providers" sentinel without
        ever reaching the healthy route. The stream leg worked because
        get_optimal_provider already carries this absolute fallback.
        """
        with host.Session() as db:
            db.add(Tenant(id="tenant-f5", name="Fixture", subdomain="f5-scratch"))
            db.add(Workspace(
                id="ws-f5", name="Fixture", tenant_id="tenant-f5"))
            db.commit()

        handler, provider_key, client = _registered_route_handler(monkeypatch)

        out = _run_generate(handler)

        assert out == "PONG", (
            "a healthy registered local route must be used by the "
            f"non-streaming fallback; got {out!r}")
        assert handler._last_used_provider == provider_key
        client.chat.completions.create.assert_called_once()
        with host.Session() as db:
            rows = db.query(TokenUsage).filter(
                TokenUsage.tenant_id == "tenant-f5",
                TokenUsage.workspace_id == "ws-f5",
                TokenUsage.model_name == LOCAL_MODEL,
            ).all()
        assert len(rows) == 1

    def test_registered_local_route_below_floor_without_seeded_tenant_is_refused(
            self, monkeypatch, host):
        """Without the seeded tenant/workspace, admission must refuse before
        dispatching and settle no usage rows."""
        handler, provider_key, client = _registered_route_handler(monkeypatch)

        out = _run_generate(handler)

        assert "budget/pricing" in out
        client.chat.completions.create.assert_not_called()
        with host.Session() as db:
            rows = db.query(TokenUsage).filter(
                TokenUsage.tenant_id == "tenant-f5",
            ).all()
        assert rows == []

    def test_policy_denied_local_route_is_not_used(self, monkeypatch):
        from core.llm.provider_policy import ProviderPolicy

        handler, _provider, client = _registered_route_handler(monkeypatch)
        handler.provider_policy = ProviderPolicy(
            mode="selected", allowed_providers=frozenset({"openai"}))

        out = _run_generate(handler)

        assert "No eligible LLM providers" in out
        client.chat.completions.create.assert_not_called()

    def test_cooling_down_local_route_is_not_used(self, monkeypatch):
        handler, provider_key, client = _registered_route_handler(monkeypatch)
        handler._bench_provider(
            provider_key, cause="quota_exhausted", seconds=60)

        out = _run_generate(handler)

        assert "No eligible LLM providers" in out
        client.chat.completions.create.assert_not_called()

    def test_unavailable_local_route_is_not_used(self, monkeypatch):
        handler, _provider, client = _registered_route_handler(monkeypatch)
        monkeypatch.setattr(handler, "_provider_serves_model",
                            lambda p, m: False)
        monkeypatch.setattr(handler, "_ranked_model_is_known_unserved",
                            lambda p, m: True)

        out = _run_generate(handler)

        assert "No eligible LLM providers" in out
        client.chat.completions.create.assert_not_called()

    def test_capability_incompatible_local_route_is_not_used(
            self, monkeypatch):
        handler, _provider, client = _registered_route_handler(
            monkeypatch, supports_tools=False)

        out = _run_generate(handler, task_type="agentic")

        assert "No eligible LLM providers" in out
        client.chat.completions.create.assert_not_called()

    def test_no_surviving_route_is_an_explicit_failure(self, monkeypatch):
        handler, _provider, client = _registered_route_handler(monkeypatch)
        # A configured local client with no registered route cannot be
        # invented as a fallback target.
        handler._local_routes = {}

        out = _run_generate(handler)

        assert "No eligible LLM providers" in out
        client.chat.completions.create.assert_not_called()
