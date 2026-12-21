"""Isolated regressions for full pricing-source outages.

All sources are mocked (no network), cache/stat paths point at ``tmp_path``,
and every async scenario is driven synchronously via ``asyncio.run``.
"""

import asyncio
import copy
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import core.dynamic_pricing_fetcher as dpf


OPENCODE_FALLBACK = {
    "opencode-fallback": {
        "input_cost_per_token": 0.000001,
        "output_cost_per_token": 0.000002,
        "max_input_tokens": 200000,
        "name": "opencode-fallback",
        "source": "opencode-zen",
        "litellm_provider": "opencode-go",
        "supports_cache": False,
    },
}

OPENCODE_RECOVERED = {
    "opencode-live": {
        "input_cost_per_token": 0.000003,
        "output_cost_per_token": 0.000006,
        "max_input_tokens": 200000,
        "name": "opencode-live",
        "source": "opencode-zen",
        "litellm_provider": "opencode-go",
        "supports_cache": False,
    },
}

RECOVERED_LITELLM = {
    "gpt-recovered": {
        "input_cost_per_token": 0.000002,
        "output_cost_per_token": 0.000004,
        "max_tokens": 128000,
        "max_input_tokens": 128000,
        "max_output_tokens": 16000,
        "litellm_provider": "openai",
        "mode": "chat",
        "source": "litellm",
        "supports_cache": True,
    },
}

RECOVERED_OPENROUTER = {
    "vendor/recovered": {
        "input_cost_per_token": 0.0000005,
        "output_cost_per_token": 0.0000015,
        "max_tokens": 64000,
        "name": "Recovered via OpenRouter",
        "description": "",
        "source": "openrouter",
        "expiration_date": None,
        "created": None,
        "litellm_provider": "openrouter",
    },
}

PREVIOUS_CATALOG = {
    "gpt-previous": {
        "input_cost_per_token": 0.000009,
        "output_cost_per_token": 0.000018,
        "max_tokens": 64000,
        "litellm_provider": "openai",
        "mode": "chat",
        "source": "litellm",
        "supports_cache": True,
    },
    "vendor/previous": {
        "input_cost_per_token": 0.0000009,
        "output_cost_per_token": 0.0000018,
        "max_tokens": 32000,
        "name": "Previous via OpenRouter",
        "description": "",
        "source": "openrouter",
        "expiration_date": None,
        "created": None,
        "litellm_provider": "openrouter",
    },
    "opencode-previous": {
        "input_cost_per_token": 0.000007,
        "output_cost_per_token": 0.000014,
        "max_input_tokens": 200000,
        "name": "opencode-previous",
        "source": "opencode-zen",
        "litellm_provider": "opencode-go",
        "supports_cache": False,
    },
}


RESERVATION_CATALOG = {
    "gpt-4o": {
        "input_cost_per_token": 0.000002,
        "output_cost_per_token": 0.000004,
        "max_tokens": 128000,
        "litellm_provider": "openai",
        "mode": "chat",
        "source": "litellm",
        "supports_cache": True,
    },
    "whisper-stale": {
        "input_cost_per_second": 0.0003,
        "litellm_provider": "openai",
        "mode": "audio_transcription",
        "source": "litellm",
        "supports_cache": False,
    },
    "embedding-stale": {
        "input_cost_per_token": 0.0000001,
        "litellm_provider": "openai",
        "mode": "embedding",
        "source": "litellm",
        "supports_cache": False,
    },
}


def _handler_for_fetcher(monkeypatch, fetcher):
    from core.llm import byok_handler as bh

    monkeypatch.setattr(bh, "get_pricing_fetcher", lambda: fetcher)
    monkeypatch.setenv("ATOM_LLM_RESERVATION_MARGIN", "1.25")
    handler = object.__new__(bh.BYOKHandler)
    handler.workspace_id = "ws-pricing-outage"
    handler.tenant_id = "tenant-pricing-outage"
    return bh, handler


class FakeSources:
    """Mutable mocked source responses with per-source call counters."""

    def __init__(self, *, litellm=None, openrouter=None, opencode=None):
        self.responses = {
            "litellm": {} if litellm is None else litellm,
            "openrouter": {} if openrouter is None else openrouter,
            "opencode": {} if opencode is None else opencode,
        }
        self.calls = {"litellm": 0, "openrouter": 0, "opencode": 0}

    def install(self, monkeypatch):
        sources = self

        async def fetch_litellm_pricing(_self):
            sources.calls["litellm"] += 1
            return copy.deepcopy(sources.responses["litellm"])

        async def fetch_openrouter_pricing(_self):
            sources.calls["openrouter"] += 1
            return copy.deepcopy(sources.responses["openrouter"])

        async def fetch_opencode_pricing(_self):
            sources.calls["opencode"] += 1
            return copy.deepcopy(sources.responses["opencode"])

        monkeypatch.setattr(
            dpf.DynamicPricingFetcher,
            "fetch_litellm_pricing",
            fetch_litellm_pricing,
        )
        monkeypatch.setattr(
            dpf.DynamicPricingFetcher,
            "fetch_openrouter_pricing",
            fetch_openrouter_pricing,
        )
        monkeypatch.setattr(
            dpf.DynamicPricingFetcher,
            "fetch_opencode_pricing",
            fetch_opencode_pricing,
        )
        return self


def _write_disk_cache(path, pricing, last_fetch):
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "pricing": pricing,
        "last_fetch": last_fetch.isoformat() if last_fetch is not None else None,
        "source": "litellm+openrouter",
    }
    path.write_text(json.dumps(payload, indent=2))


@pytest.fixture
def isolated_pricing(tmp_path, monkeypatch):
    cache_path = tmp_path / "ai_pricing_cache.json"
    stats_path = tmp_path / "pricing_staleness_stats.json"
    monkeypatch.setattr(dpf, "PRICING_CACHE_PATH", cache_path)
    monkeypatch.setattr(dpf, "STALENESS_STATS_PATH", stats_path)
    monkeypatch.setattr(dpf, "_pricing_fetcher", None)
    monkeypatch.setattr(dpf, "_pricing_initialized", False)
    return cache_path, stats_path


def _lazy_call(path, *, auto_refresh=True, force_refresh=False):
    if path == "async":
        return asyncio.run(
            dpf.get_pricing_fetcher_initialized(
                auto_refresh=auto_refresh, force_refresh=force_refresh
            )
        )
    return dpf.get_pricing_fetcher_initialized_sync(
        auto_refresh=auto_refresh, force_refresh=force_refresh
    )


@pytest.mark.parametrize("path", ["async", "sync"])
def test_lazy_fresh_cache_does_no_work(isolated_pricing, monkeypatch, path):
    sources = FakeSources(
        litellm=RECOVERED_LITELLM,
        openrouter=RECOVERED_OPENROUTER,
        opencode=OPENCODE_RECOVERED,
    ).install(monkeypatch)

    fetcher = _lazy_call(path)
    assert dpf._pricing_initialized is True
    assert sources.calls == {"litellm": 1, "openrouter": 1, "opencode": 1}

    again = _lazy_call(path)
    assert again is fetcher
    assert sources.calls == {"litellm": 1, "openrouter": 1, "opencode": 1}


@pytest.mark.parametrize("path", ["async", "sync"])
def test_lazy_auto_refresh_opt_out_and_force_refresh(
    isolated_pricing, monkeypatch, path
):
    sources = FakeSources(
        litellm=RECOVERED_LITELLM,
        openrouter=RECOVERED_OPENROUTER,
        opencode=OPENCODE_RECOVERED,
    ).install(monkeypatch)
    fetcher = _lazy_call(path)
    stale_time = datetime.now() - timedelta(hours=48)
    fetcher.last_fetch = stale_time

    unchanged = _lazy_call(path, auto_refresh=False)
    assert unchanged is fetcher
    assert fetcher.last_fetch == stale_time
    assert sources.calls == {"litellm": 1, "openrouter": 1, "opencode": 1}

    forced = _lazy_call(path, auto_refresh=False, force_refresh=True)
    assert forced is fetcher
    assert fetcher.last_fetch > stale_time
    assert sources.calls == {"litellm": 2, "openrouter": 2, "opencode": 2}


@pytest.mark.parametrize("path", ["async", "sync"])
def test_lazy_natural_expiry_refreshes_then_fresh_does_no_work(
    isolated_pricing, monkeypatch, path
):
    sources = FakeSources(
        litellm=RECOVERED_LITELLM,
        openrouter=RECOVERED_OPENROUTER,
        opencode=OPENCODE_RECOVERED,
    ).install(monkeypatch)
    fetcher = _lazy_call(path)
    stale_time = datetime.now() - timedelta(hours=25)
    fetcher.last_fetch = stale_time

    sources.responses.update(litellm=PREVIOUS_CATALOG, openrouter={}, opencode={})
    refreshed = _lazy_call(path)
    assert refreshed is fetcher
    assert set(fetcher.pricing_cache) == set(PREVIOUS_CATALOG)
    assert fetcher.last_fetch > stale_time
    refreshed_at = fetcher.last_fetch
    assert sources.calls == {"litellm": 2, "openrouter": 2, "opencode": 2}

    fresh = _lazy_call(path)
    assert fresh is fetcher
    assert fetcher.last_fetch == refreshed_at
    assert sources.calls == {"litellm": 2, "openrouter": 2, "opencode": 2}


@pytest.mark.parametrize("path", ["async", "sync"])
def test_lazy_expired_cache_outage_respects_cooldown(
    isolated_pricing, monkeypatch, path
):
    sources = FakeSources(
        litellm=RECOVERED_LITELLM,
        openrouter=RECOVERED_OPENROUTER,
        opencode=OPENCODE_RECOVERED,
    ).install(monkeypatch)
    fetcher = _lazy_call(path)
    stale_time = datetime.now() - timedelta(hours=48)
    fetcher.last_fetch = stale_time
    sources.responses.update(
        litellm={}, openrouter={}, opencode=OPENCODE_FALLBACK
    )

    # One immediate retry is allowed, then the circuit opens until cooldown.
    for _ in range(4):
        assert _lazy_call(path) is fetcher
        assert "gpt-recovered" in fetcher.pricing_cache
        assert fetcher.last_fetch == stale_time
    assert sources.calls == {"litellm": 3, "openrouter": 3, "opencode": 3}

    fetcher._last_outage_at = datetime.now() - timedelta(
        seconds=dpf.PRICING_OUTAGE_RETRY_SECONDS + 1
    )
    sources.responses.update(
        litellm=RECOVERED_LITELLM,
        openrouter=RECOVERED_OPENROUTER,
        opencode=OPENCODE_RECOVERED,
    )
    recovered = _lazy_call(path)
    assert recovered is fetcher
    assert fetcher.last_fetch > stale_time
    assert set(fetcher.pricing_cache) == {
        "gpt-recovered",
        "vendor/recovered",
        "opencode-live",
    }
    assert sources.calls == {"litellm": 4, "openrouter": 4, "opencode": 4}

    assert _lazy_call(path) is fetcher
    assert sources.calls == {"litellm": 4, "openrouter": 4, "opencode": 4}


def test_explicit_refresh_outage_preserves_catalog_and_timestamp_on_disk(
    isolated_pricing, monkeypatch
):
    cache_path, stats_path = isolated_pricing
    old_time = datetime.now() - timedelta(hours=2)
    _write_disk_cache(cache_path, PREVIOUS_CATALOG, old_time)
    before = cache_path.read_bytes()

    sources = FakeSources(
        litellm={}, openrouter={}, opencode=OPENCODE_FALLBACK
    ).install(monkeypatch)
    fetcher = dpf.DynamicPricingFetcher()
    assert fetcher.pricing_cache == PREVIOUS_CATALOG
    assert fetcher.last_fetch == old_time
    assert fetcher._is_cache_valid() is True

    with pytest.raises(dpf.PricingSourcesOutageError):
        asyncio.run(fetcher.refresh_pricing(force=True))

    assert fetcher.pricing_cache == PREVIOUS_CATALOG
    assert fetcher.last_fetch == old_time
    assert fetcher._is_cache_valid() is True
    assert cache_path.read_bytes() == before
    assert not stats_path.exists()
    assert sources.calls == {"litellm": 1, "openrouter": 1, "opencode": 1}

    reloaded = dpf.DynamicPricingFetcher()
    assert reloaded.pricing_cache == PREVIOUS_CATALOG
    assert reloaded.last_fetch == old_time


def test_empty_startup_outage_keeps_opencode_fallback_without_freshness(
    isolated_pricing, monkeypatch
):
    cache_path, _ = isolated_pricing
    assert not cache_path.exists()
    FakeSources(litellm={}, openrouter={}, opencode=OPENCODE_FALLBACK).install(
        monkeypatch
    )
    fetcher = dpf.DynamicPricingFetcher()
    assert fetcher.pricing_cache == {}
    assert fetcher.last_fetch is None

    with pytest.raises(dpf.PricingSourcesOutageError):
        asyncio.run(fetcher.refresh_pricing(force=True))

    assert fetcher.pricing_cache == OPENCODE_FALLBACK
    assert fetcher.last_fetch is None
    assert fetcher._is_cache_valid() is False

    persisted = json.loads(cache_path.read_text())
    assert persisted["pricing"] == OPENCODE_FALLBACK
    assert persisted["last_fetch"] is None

    reloaded = dpf.DynamicPricingFetcher()
    assert reloaded.pricing_cache == OPENCODE_FALLBACK
    assert reloaded.last_fetch is None
    assert reloaded._is_cache_valid() is False


def test_lazy_init_tolerates_empty_startup_outage_then_recovers_without_force(
    isolated_pricing, monkeypatch
):
    cache_path, _ = isolated_pricing
    sources = FakeSources(
        litellm={}, openrouter={}, opencode=OPENCODE_FALLBACK
    ).install(monkeypatch)

    fetcher = asyncio.run(dpf.get_pricing_fetcher_initialized())

    assert fetcher.pricing_cache == OPENCODE_FALLBACK
    assert fetcher.last_fetch is None
    assert dpf._pricing_initialized is False
    assert sources.calls == {"litellm": 1, "openrouter": 1, "opencode": 1}

    # Sources recover; a plain unforced lazy call must pick up the new rates
    # and replace the non-fresh fallback.
    sources.responses.update(
        litellm=RECOVERED_LITELLM,
        openrouter=RECOVERED_OPENROUTER,
        opencode=OPENCODE_RECOVERED,
    )
    recovered = asyncio.run(dpf.get_pricing_fetcher_initialized())

    assert recovered is fetcher
    assert dpf._pricing_initialized is True
    assert fetcher.last_fetch is not None
    assert set(fetcher.pricing_cache) == {
        "gpt-recovered",
        "vendor/recovered",
        "opencode-live",
    }
    assert "opencode-fallback" not in fetcher.pricing_cache
    assert fetcher.pricing_cache["gpt-recovered"]["input_cost_per_token"] == (
        pytest.approx(0.000002)
    )
    assert fetcher.pricing_cache["vendor/recovered"]["output_cost_per_token"] == (
        pytest.approx(0.0000015)
    )
    assert fetcher.pricing_cache["opencode-live"]["input_cost_per_token"] == (
        pytest.approx(0.000003)
    )
    assert sources.calls == {"litellm": 2, "openrouter": 2, "opencode": 2}

    reloaded = dpf.DynamicPricingFetcher()
    assert reloaded.pricing_cache == fetcher.pricing_cache
    assert reloaded.last_fetch == fetcher.last_fetch


def test_lazy_init_previous_catalog_survives_outage_and_reload(
    isolated_pricing, monkeypatch
):
    cache_path, _ = isolated_pricing
    old_time = datetime.now() - timedelta(hours=48)
    _write_disk_cache(cache_path, PREVIOUS_CATALOG, old_time)
    before = cache_path.read_bytes()
    sources = FakeSources(
        litellm={}, openrouter={}, opencode=OPENCODE_FALLBACK
    ).install(monkeypatch)

    fetcher = asyncio.run(dpf.get_pricing_fetcher_initialized())

    assert fetcher.pricing_cache == PREVIOUS_CATALOG
    assert fetcher.last_fetch == old_time
    assert cache_path.read_bytes() == before
    assert dpf._pricing_initialized is False
    assert sources.calls == {"litellm": 1, "openrouter": 1, "opencode": 1}

    reloaded = dpf.DynamicPricingFetcher()
    assert reloaded.pricing_cache == PREVIOUS_CATALOG
    assert reloaded.last_fetch == old_time


def test_lazy_outage_retries_are_bounded_and_recover_after_cooldown(
    isolated_pricing, monkeypatch
):
    sources = FakeSources(
        litellm={}, openrouter={}, opencode=OPENCODE_FALLBACK
    ).install(monkeypatch)

    fetcher = asyncio.run(dpf.get_pricing_fetcher_initialized())
    assert fetcher.pricing_cache == OPENCODE_FALLBACK
    assert fetcher.last_fetch is None

    # One immediate retry is permitted; subsequent rapid calls are suppressed
    # while the circuit is open (no retry storm).
    for _ in range(5):
        same = asyncio.run(dpf.get_pricing_fetcher_initialized())
        assert same is fetcher

    assert sources.calls == {"litellm": 2, "openrouter": 2, "opencode": 2}
    assert dpf._pricing_initialized is False
    assert fetcher.pricing_cache == OPENCODE_FALLBACK
    assert fetcher.last_fetch is None

    # Simulate cooldown expiry; recovery is picked up without forcing.
    fetcher._last_outage_at = datetime.now() - timedelta(
        seconds=dpf.PRICING_OUTAGE_RETRY_SECONDS + 1
    )
    sources.responses.update(
        litellm=RECOVERED_LITELLM,
        openrouter=RECOVERED_OPENROUTER,
        opencode=OPENCODE_RECOVERED,
    )
    recovered = asyncio.run(dpf.get_pricing_fetcher_initialized())

    assert recovered is fetcher
    assert dpf._pricing_initialized is True
    assert fetcher.last_fetch is not None
    assert set(fetcher.pricing_cache) == {
        "gpt-recovered",
        "vendor/recovered",
        "opencode-live",
    }
    assert sources.calls == {"litellm": 3, "openrouter": 3, "opencode": 3}

    reloaded = dpf.DynamicPricingFetcher()
    assert reloaded.pricing_cache == fetcher.pricing_cache
    assert reloaded.last_fetch == fetcher.last_fetch


def test_sync_lazy_init_tolerates_outage_and_retries_once(
    isolated_pricing, monkeypatch
):
    sources = FakeSources(
        litellm={}, openrouter={}, opencode=OPENCODE_FALLBACK
    ).install(monkeypatch)

    fetcher = dpf.get_pricing_fetcher_initialized_sync()

    assert fetcher.pricing_cache == OPENCODE_FALLBACK
    assert fetcher.last_fetch is None
    assert dpf._pricing_initialized is False
    assert sources.calls == {"litellm": 1, "openrouter": 1, "opencode": 1}

    sources.responses.update(
        litellm=RECOVERED_LITELLM,
        openrouter=RECOVERED_OPENROUTER,
        opencode=OPENCODE_RECOVERED,
    )
    recovered = dpf.get_pricing_fetcher_initialized_sync()

    assert recovered is fetcher
    assert dpf._pricing_initialized is True
    assert fetcher.last_fetch is not None
    assert set(fetcher.pricing_cache) == {
        "gpt-recovered",
        "vendor/recovered",
        "opencode-live",
    }
    assert sources.calls == {"litellm": 2, "openrouter": 2, "opencode": 2}


@pytest.mark.parametrize(
    "litellm_response, openrouter_response, expected_ids",
    [
        (RECOVERED_LITELLM, {}, {"gpt-recovered", "opencode-live"}),
        ({}, RECOVERED_OPENROUTER, {"vendor/recovered", "opencode-live"}),
    ],
    ids=["litellm-only", "openrouter-only"],
)
def test_partial_source_success_refreshes_and_applies_delistings(
    isolated_pricing,
    monkeypatch,
    litellm_response,
    openrouter_response,
    expected_ids,
):
    cache_path, _ = isolated_pricing
    old_time = datetime.now() - timedelta(hours=48)
    _write_disk_cache(cache_path, PREVIOUS_CATALOG, old_time)
    FakeSources(
        litellm=litellm_response,
        openrouter=openrouter_response,
        opencode=OPENCODE_RECOVERED,
    ).install(monkeypatch)

    fetcher = dpf.DynamicPricingFetcher()
    result = asyncio.run(fetcher.refresh_pricing())

    assert set(result) == expected_ids
    assert set(fetcher.pricing_cache) == expected_ids
    assert "gpt-previous" not in result
    assert "vendor/previous" not in result
    assert "opencode-previous" not in result
    assert fetcher.last_fetch is not None
    assert fetcher.last_fetch > old_time
    assert fetcher.pricing_cache["opencode-live"]["source"] == "opencode-zen"

    if litellm_response:
        assert fetcher.pricing_cache["gpt-recovered"]["source"] == "litellm"
        assert fetcher.pricing_cache["gpt-recovered"][
            "input_cost_per_token"
        ] == pytest.approx(0.000002)
    else:
        assert fetcher.pricing_cache["vendor/recovered"]["source"] == "openrouter"
        assert fetcher.pricing_cache["vendor/recovered"][
            "output_cost_per_token"
        ] == pytest.approx(0.0000015)

    reloaded = dpf.DynamicPricingFetcher()
    assert reloaded.pricing_cache == fetcher.pricing_cache
    assert reloaded.last_fetch == fetcher.last_fetch


@pytest.mark.parametrize(
    "cold_start", [False, True], ids=["stale-cache", "cold-start"]
)
def test_slow_outage_never_overwrites_newer_refresh(
    isolated_pricing, monkeypatch, cold_start
):
    cache_path, _ = isolated_pricing
    if not cold_start:
        _write_disk_cache(
            cache_path, PREVIOUS_CATALOG, datetime.now() - timedelta(hours=48)
        )

    async def run():
        started = asyncio.Event()
        release = asyncio.Event()
        outage_task = None

        async def fetch_litellm(_self):
            if asyncio.current_task() is outage_task:
                started.set()
                await release.wait()
                return {}
            return copy.deepcopy(RECOVERED_LITELLM)

        async def fetch_openrouter(_self):
            if asyncio.current_task() is outage_task:
                return {}
            return copy.deepcopy(RECOVERED_OPENROUTER)

        async def fetch_opencode(_self):
            if asyncio.current_task() is outage_task:
                return copy.deepcopy(OPENCODE_FALLBACK)
            return copy.deepcopy(OPENCODE_RECOVERED)

        monkeypatch.setattr(
            dpf.DynamicPricingFetcher, "fetch_litellm_pricing", fetch_litellm
        )
        monkeypatch.setattr(
            dpf.DynamicPricingFetcher, "fetch_openrouter_pricing", fetch_openrouter
        )
        monkeypatch.setattr(
            dpf.DynamicPricingFetcher, "fetch_opencode_pricing", fetch_opencode
        )

        fetcher = dpf.DynamicPricingFetcher()
        outage_task = asyncio.create_task(fetcher.refresh_pricing(force=True))
        await started.wait()
        await fetcher.refresh_pricing(force=True)
        fresh_cache = copy.deepcopy(fetcher.pricing_cache)
        fresh_time = fetcher.last_fetch
        release.set()
        with pytest.raises(dpf.PricingSourcesOutageError):
            await outage_task
        return fetcher, fresh_cache, fresh_time

    fetcher, fresh_cache, fresh_time = asyncio.run(run())

    assert "gpt-recovered" in fresh_cache
    assert fetcher.pricing_cache == fresh_cache
    assert fetcher.last_fetch == fresh_time
    assert fetcher._is_cache_valid() is True
    persisted = json.loads(cache_path.read_text())
    assert persisted["pricing"] == fresh_cache
    assert persisted["last_fetch"] == fresh_time.isoformat()


def test_initialized_stale_lazy_path_recovers_after_explicit_outage_cooldown(
    isolated_pricing, monkeypatch
):
    sources = FakeSources(
        litellm=RECOVERED_LITELLM,
        openrouter=RECOVERED_OPENROUTER,
        opencode=OPENCODE_RECOVERED,
    ).install(monkeypatch)

    fetcher = asyncio.run(dpf.get_pricing_fetcher_initialized())
    assert dpf._pricing_initialized is True
    assert sources.calls == {"litellm": 1, "openrouter": 1, "opencode": 1}

    stale_time = datetime.now() - timedelta(hours=48)
    fetcher.last_fetch = stale_time
    sources.responses.update(
        litellm={}, openrouter={}, opencode=OPENCODE_FALLBACK
    )
    with pytest.raises(dpf.PricingSourcesOutageError):
        asyncio.run(fetcher.refresh_pricing(force=True))
    assert fetcher.last_fetch == stale_time
    assert "gpt-recovered" in fetcher.pricing_cache

    # A stale initialized lazy path retries, then opens the circuit once that
    # retry also fails; recovery happens after the cooldown.
    asyncio.run(dpf.get_pricing_fetcher_initialized())
    asyncio.run(dpf.get_pricing_fetcher_initialized())
    assert sources.calls == {"litellm": 3, "openrouter": 3, "opencode": 3}

    fetcher._last_outage_at = datetime.now() - timedelta(
        seconds=dpf.PRICING_OUTAGE_RETRY_SECONDS + 1
    )
    sources.responses.update(
        litellm=RECOVERED_LITELLM,
        openrouter=RECOVERED_OPENROUTER,
        opencode=OPENCODE_RECOVERED,
    )
    recovered = asyncio.run(dpf.get_pricing_fetcher_initialized())

    assert recovered is fetcher
    assert fetcher.last_fetch is not None
    assert fetcher.last_fetch > stale_time
    assert set(fetcher.pricing_cache) == {
        "gpt-recovered",
        "vendor/recovered",
        "opencode-live",
    }
    assert sources.calls == {"litellm": 4, "openrouter": 4, "opencode": 4}


def test_stale_dynamic_price_withheld_from_new_text_reservations_after_reload(
    isolated_pricing, monkeypatch
):
    from core.cost_config import get_llm_cost

    cache_path, _ = isolated_pricing
    stale_time = datetime.now() - timedelta(days=30)
    _write_disk_cache(cache_path, RESERVATION_CATALOG, stale_time)
    FakeSources(
        litellm={}, openrouter={}, opencode=OPENCODE_FALLBACK
    ).install(monkeypatch)

    fetcher = dpf.DynamicPricingFetcher()
    with pytest.raises(dpf.PricingSourcesOutageError):
        asyncio.run(fetcher.refresh_pricing(force=True))

    assert fetcher.pricing_cache == RESERVATION_CATALOG
    assert fetcher.last_fetch == stale_time
    assert fetcher._is_cache_valid() is False
    # The retained catalog still serves display/settlement estimates.
    assert fetcher.estimate_cost("gpt-4o", 100, 100) == pytest.approx(
        100 * 0.000002 + 100 * 0.000004)

    reloaded = dpf.DynamicPricingFetcher()
    assert reloaded.pricing_cache == RESERVATION_CATALOG
    assert reloaded.last_fetch == stale_time
    assert reloaded._is_cache_valid() is False
    assert get_llm_cost("gpt-4o", 100, 100) is not None

    _bh, handler = _handler_for_fetcher(monkeypatch, reloaded)
    assert handler._estimate_reservation_bound(
        "openai", "gpt-4o", ["hello"], 100
    ) is None


def test_fresh_dynamic_prices_remain_reservation_authority(
    isolated_pricing, monkeypatch
):
    cache_path, _ = isolated_pricing
    fresh_time = datetime.now() - timedelta(hours=1)
    _write_disk_cache(cache_path, RESERVATION_CATALOG, fresh_time)

    fetcher = dpf.DynamicPricingFetcher()
    assert fetcher._is_cache_valid() is True
    bh, handler = _handler_for_fetcher(monkeypatch, fetcher)

    text_bound = handler._estimate_reservation_bound(
        "openai", "gpt-4o", ["hello"], 100
    )
    assert text_bound is not None and text_bound > 0
    embed_bound = handler._estimate_reservation_bound(
        "openai", "embedding-stale", ["hello"], 0, output_token_quantity=0
    )
    assert embed_bound is not None and embed_bound > 0
    assert bh._configured_audio_cost(
        fetcher, "whisper-stale", 10, require_fresh_dynamic=True
    ) == pytest.approx(0.0003 * 10)


def test_recovered_pricing_restores_reservation_authority_after_outage(
    isolated_pricing, monkeypatch
):
    cache_path, _ = isolated_pricing
    stale_time = datetime.now() - timedelta(days=30)
    _write_disk_cache(cache_path, PREVIOUS_CATALOG, stale_time)
    sources = FakeSources(
        litellm={}, openrouter={}, opencode=OPENCODE_FALLBACK
    ).install(monkeypatch)

    fetcher = asyncio.run(dpf.get_pricing_fetcher_initialized())
    assert fetcher.pricing_cache == PREVIOUS_CATALOG
    assert fetcher.last_fetch == stale_time
    assert fetcher._is_cache_valid() is False
    bh, handler = _handler_for_fetcher(monkeypatch, fetcher)
    assert handler._estimate_reservation_bound(
        "openai", "gpt-previous", ["hello"], 100
    ) is None

    sources.responses.update(
        litellm=RECOVERED_LITELLM,
        openrouter=RECOVERED_OPENROUTER,
        opencode=OPENCODE_RECOVERED,
    )
    recovered = asyncio.run(dpf.get_pricing_fetcher_initialized())
    assert recovered is fetcher
    assert recovered._is_cache_valid() is True
    assert recovered.last_fetch > stale_time
    bound = handler._estimate_reservation_bound(
        "openai", "gpt-recovered", ["hello"], 100
    )
    assert bound is not None and bound > 0

    reloaded = dpf.DynamicPricingFetcher()
    assert reloaded._is_cache_valid() is True
    monkeypatch.setattr(bh, "get_pricing_fetcher", lambda: reloaded)
    assert handler._estimate_reservation_bound(
        "openai", "gpt-recovered", ["hello"], 100
    ) is not None


def test_stale_cache_absent_row_keeps_static_catalog_and_test_double(
    isolated_pricing, monkeypatch
):
    cache_path, _ = isolated_pricing
    stale_time = datetime.now() - timedelta(days=30)
    _write_disk_cache(cache_path, PREVIOUS_CATALOG, stale_time)

    fetcher = dpf.DynamicPricingFetcher()
    assert fetcher._is_cache_valid() is False
    bh, handler = _handler_for_fetcher(monkeypatch, fetcher)

    # Absent from the stale catalog: the static catalog still fills the gap.
    assert fetcher.get_model_price("gpt-4o") is None
    assert handler._estimate_reservation_bound(
        "openai", "gpt-4o", ["hello"], 100
    ) is not None

    class _DoublePricing:
        def estimate_cost(self, model, input_tokens, output_tokens):
            return 2.0

    monkeypatch.setattr(bh, "get_pricing_fetcher", lambda: _DoublePricing())
    assert handler._estimate_reservation_bound(
        "openai", "any-model", ["hello"], 100
    ) == pytest.approx(2.5)

    # Genuine local loopback ollama stays unmetered under a stale cache.
    handler._local_routes = {"isolated-local-model": {
        "workspace_id": "ws-pricing-outage",
        "provider_key": "ollama",
        "runtime_declared": True,
    }}
    handler.clients = {"ollama": SimpleNamespace(
        base_url=SimpleNamespace(host="127.0.0.1"))}
    monkeypatch.setattr(bh, "get_pricing_fetcher", lambda: fetcher)
    assert handler._estimate_reservation_bound(
        "ollama", "isolated-local-model", ["test"], 10
    ) == 0.0


def test_stale_dynamic_audio_and_embedding_paths_withhold_but_keep_local_rate(
    isolated_pricing, monkeypatch
):
    cache_path, _ = isolated_pricing
    stale_time = datetime.now() - timedelta(days=30)
    _write_disk_cache(cache_path, RESERVATION_CATALOG, stale_time)

    fetcher = dpf.DynamicPricingFetcher()
    assert fetcher._is_cache_valid() is False
    bh, handler = _handler_for_fetcher(monkeypatch, fetcher)

    assert handler._estimate_reservation_bound(
        "openai", "embedding-stale", ["hello"], 0, output_token_quantity=0
    ) is None
    # Settlement/display cost for the retained row is unchanged.
    assert fetcher.estimate_cost("embedding-stale", 100, 0) == pytest.approx(
        100 * 0.0000001)
    assert bh._configured_audio_cost(
        fetcher, "whisper-stale", 10, require_fresh_dynamic=True
    ) is None
    assert bh._configured_audio_cost(
        fetcher, "whisper-stale", 10
    ) == pytest.approx(0.0003 * 10)

    captured = {}

    def _capture_intent(**kwargs):
        captured.clear()
        captured.update(kwargs)
        return "intent-id"

    import core.spend_aggregation_service as spend_module

    monkeypatch.setattr(spend_module, "begin_llm_usage", _capture_intent)

    _req, _attempt, bound = handler._admit_transcription_attempt(
        provider_id="openai", model="whisper-stale", audio_seconds=10)
    assert bound is None
    assert captured["reserved_cost_usd"] is None

    _req, _attempt, bound = handler._admit_transcription_attempt(
        provider_id="local_deadbeef", model="whisper-stale",
        audio_seconds=10, audio_rate_per_second=0.02)
    assert bound == pytest.approx(0.02 * 10 * 1.25)
    assert captured["reserved_cost_usd"] == pytest.approx(bound)

    _req, _attempt, bound = handler._admit_embedding_attempt(
        provider="openai", model="embedding-stale", texts=["hello"])
    assert bound is None
    assert captured["reserved_cost_usd"] is None
