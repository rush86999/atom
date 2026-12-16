"""Ollama availability gating — route to the local runtime only when it's up.

The local runtime answers /api/tags; routing (BPC candidates and the
cross-provider fallback chain) must include Ollama ONLY in that case. Free
local models rank well on value, so an unreachable runtime sitting in the
pool made every request pay its connection-failure tax before failing over.
"""
import time
from unittest.mock import MagicMock

import httpx
import pytest


@pytest.fixture()
def handler():
    from core.llm.byok_handler import BYOKHandler

    return BYOKHandler()


@pytest.fixture(autouse=True)
def _reset_shared_down_memo():
    """Each test starts with no process-wide DOWN memo (see
    BYOKHandler._OLLAMA_DOWN_MEMO) — otherwise verdicts leak between tests."""
    from core.llm.byok_handler import BYOKHandler

    BYOKHandler._OLLAMA_DOWN_MEMO = None
    yield
    BYOKHandler._OLLAMA_DOWN_MEMO = None


def _fake_tags_response(models):
    resp = MagicMock()
    resp.raise_for_status = MagicMock()
    resp.json = MagicMock(return_value={"models": [{"name": n} for n in models]})
    return resp


def _fake_ps_response(models):
    resp = MagicMock()
    resp.raise_for_status = MagicMock()
    resp.json = MagicMock(return_value={"models": models})
    return resp


def _prepare_runtime_admission(handler, monkeypatch, model="llama3:8b"):
    monkeypatch.setattr(handler, "clients", {"ollama": object()})
    monkeypatch.setattr(handler, "_local_routes", {})
    monkeypatch.setattr(handler, "workspace_id", "ws-test")
    monkeypatch.setattr(handler, "_local_only_active", lambda: True)
    monkeypatch.setattr(handler, "_policy_is_local_only", lambda: False)
    monkeypatch.setattr(
        handler, "_served_local_models_for", lambda _provider: [model]
    )
    monkeypatch.setattr(handler, "_runtime_context_cache", {}, raising=False)
    monkeypatch.setenv("OLLAMA_MODEL", model)
    monkeypatch.delenv("OLLAMA_CONTEXT_WINDOW", raising=False)
    monkeypatch.delenv("OLLAMA_QUALITY_SCORE", raising=False)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434/v1/")


class TestRuntimeContextWindow:
    def test_positive_uses_runtime_context_window(self, handler, monkeypatch):
        _prepare_runtime_admission(handler, monkeypatch)
        get = MagicMock(return_value=_fake_ps_response([
            {"model": "llama3:8b", "name": "llama3:8b",
             "context_length": 32768},
        ]))
        monkeypatch.setattr(httpx, "get", get)
        handler._admit_runtime_local_route()
        route = handler._local_routes["llama3:8b"]
        assert route["context_window"] == 32768
        assert route["runtime_declared"] is True
        get.assert_called_once_with(
            "http://localhost:11434/api/ps", timeout=0.5
        )

    @pytest.mark.parametrize("result", [
        {"models": [{"name": "llama3:8b", "context_length": True}]},
        {"models": [{"name": "llama3:8b", "context_length": 0}]},
        {"models": [{"name": "llama3:8b", "context_length": "32768"}]},
        {"models": [{"name": "llama3:8b"}]},
        {"models": [{"name": "other:1b", "context_length": 32768}]},
        {"models": "not-a-list"},
        httpx.TimeoutException("timeout"),
    ])
    def test_fallback_when_context_unknown_or_malformed(
        self, handler, monkeypatch, result
    ):
        _prepare_runtime_admission(handler, monkeypatch)
        if isinstance(result, Exception):
            get = MagicMock(side_effect=result)
        else:
            resp = MagicMock()
            resp.raise_for_status = MagicMock()
            resp.json = MagicMock(return_value=result)
            get = MagicMock(return_value=resp)
        monkeypatch.setattr(httpx, "get", get)
        handler._admit_runtime_local_route()
        assert handler._local_routes["llama3:8b"]["context_window"] == 8192

    def test_stale_cache_refreshes_reduced_context(
        self, handler, monkeypatch
    ):
        _prepare_runtime_admission(handler, monkeypatch)
        now = [100.0]
        monkeypatch.setattr(time, "monotonic", lambda: now[0])
        get = MagicMock(side_effect=[
            _fake_ps_response([
                {"name": "llama3:8b", "context_length": 32768}
            ]),
            _fake_ps_response([
                {"name": "llama3:8b", "context_length": 16384}
            ]),
        ])
        monkeypatch.setattr(httpx, "get", get)
        handler._admit_runtime_local_route()
        assert handler._local_routes["llama3:8b"]["context_window"] == 32768
        now[0] += 5.0
        handler._admit_runtime_local_route()
        assert handler._local_routes["llama3:8b"]["context_window"] == 32768
        assert get.call_count == 1
        now[0] += 5.1
        handler._admit_runtime_local_route()
        assert handler._local_routes["llama3:8b"]["context_window"] == 16384
        assert get.call_count == 2

    def test_explicit_registration_is_not_overridden(self, handler, monkeypatch):
        _prepare_runtime_admission(handler, monkeypatch)
        explicit = {
            "provider_key": "ollama",
            "workspace_id": "ws-test",
            "context_window": 4096,
            "quality_score": 0.4,
            "supports_tools": False,
        }
        handler._local_routes["llama3:8b"] = dict(explicit)
        get = MagicMock(return_value=_fake_ps_response([
            {"name": "llama3:8b", "context_length": 32768},
        ]))
        monkeypatch.setattr(httpx, "get", get)
        handler._admit_runtime_local_route()
        assert handler._local_routes["llama3:8b"] == explicit
        get.assert_not_called()

    def test_explicit_context_window_env_skips_probe(
        self, handler, monkeypatch
    ):
        _prepare_runtime_admission(handler, monkeypatch)
        monkeypatch.setenv("OLLAMA_CONTEXT_WINDOW", "12345")
        get = MagicMock()
        monkeypatch.setattr(httpx, "get", get)
        handler._admit_runtime_local_route()
        assert handler._local_routes["llama3:8b"]["context_window"] == 12345
        get.assert_not_called()

    @pytest.mark.parametrize("entry", [
        {"model": "llama3:8b", "context_length": 32768},
        {"name": "llama3:8b", "context_length": 32768},
    ])
    def test_exact_runtime_model_match(self, handler, monkeypatch, entry):
        _prepare_runtime_admission(handler, monkeypatch)
        resp = _fake_ps_response([
            {"model": "llama3:8b:latest", "name": "llama3:8b:latest",
             "context_length": 65536},
            entry,
        ])
        monkeypatch.setattr(httpx, "get", MagicMock(return_value=resp))
        handler._admit_runtime_local_route()
        assert handler._local_routes["llama3:8b"]["context_window"] == 32768


class TestRuntimeState:
    def test_up_returns_pulled_names_with_base_names(self, handler, monkeypatch):
        calls = []

        def fake_get(url, **kw):
            calls.append(url)
            return _fake_tags_response(["llama3.1:8b", "qwen2.5vl:3b"])

        monkeypatch.setattr(httpx, "get", fake_get)
        state, pulled = handler._ollama_runtime_state()
        assert state == "up"
        # Tagged names AND tag-stripped base names (catalog ids often carry
        # no tag: 'llama3.1' must match the pulled 'llama3.1:8b').
        assert {"llama3.1:8b", "llama3.1", "qwen2.5vl:3b", "qwen2.5vl"} <= pulled
        assert calls == ["http://localhost:11434/api/tags"]

    def test_down_runtime_reports_down(self, handler, monkeypatch):
        def refused(url, **kw):
            raise httpx.ConnectError("connection refused")

        monkeypatch.setattr(httpx, "get", refused)
        state, pulled = handler._ollama_runtime_state()
        assert state == "down"
        assert pulled is None

    def test_probe_is_cached_while_down(self, handler, monkeypatch):
        calls = []

        def refused(url, **kw):
            calls.append(url)
            raise httpx.ConnectError("connection refused")

        monkeypatch.setattr(httpx, "get", refused)
        handler._ollama_runtime_state()
        handler._ollama_runtime_state()
        handler._ollama_runtime_state()
        # One probe per down-window (60 s TTL) — routing must not re-probe
        # per call or a dead runtime would stall every routing decision.
        assert len(calls) == 1

    def test_down_cache_expires_and_reprobes(self, handler, monkeypatch):
        from core.llm.byok_handler import BYOKHandler

        def refused(url, **kw):
            raise httpx.ConnectError("connection refused")

        monkeypatch.setattr(httpx, "get", refused)
        handler._ollama_runtime_state()
        # Age the cached probe past the down TTL — the runtime must be
        # re-checked (a restarted Ollama rejoins without a backend restart).
        # The shared DOWN memo must be aged too, or it answers before the
        # probe can re-run.
        checked_at, _, _ = handler._ollama_probe_cache
        handler._ollama_probe_cache = (
            checked_at - (handler._OLLAMA_PROBE_TTL_DOWN + 1),
            "down",
            None,
        )
        BYOKHandler._OLLAMA_DOWN_MEMO = (
            time.time() - (handler._OLLAMA_DOWN_MEMO_TTL + 1)
        )
        monkeypatch.setattr(
            httpx, "get", lambda url, **kw: _fake_tags_response(["llama3.1:8b"])
        )
        state, pulled = handler._ollama_runtime_state()
        assert state == "up"
        assert "llama3.1:8b" in pulled
        assert BYOKHandler._OLLAMA_DOWN_MEMO is None

    def test_down_memo_shared_across_instances(self, monkeypatch):
        """The chat path builds several BYOKHandlers per message; a dead
        Ollama must be probed once for all of them, not once per handler
        (each probe is blocking sync httpx inside the request path)."""
        from core.llm.byok_handler import BYOKHandler

        calls = []

        def refused(url, **kw):
            calls.append(url)
            raise httpx.ConnectError("connection refused")

        monkeypatch.setattr(httpx, "get", refused)
        first = BYOKHandler()
        first._ollama_runtime_state()
        second = BYOKHandler()
        state, pulled = second._ollama_runtime_state()
        assert state == "down"
        assert pulled is None
        assert len(calls) == 1

    def test_unreachable_runtime_excluded_from_fallback_order(self, handler, monkeypatch):
        handler.clients = {"openai": MagicMock(), "ollama": MagicMock()}
        monkeypatch.setattr(
            handler, "_ollama_runtime_state", lambda: ("down", None)
        )
        order = handler._get_provider_fallback_order("openai")
        assert "openai" in order
        assert "ollama" not in order

    def test_available_runtime_stays_in_fallback_order(self, handler, monkeypatch):
        handler.clients = {"openai": MagicMock(), "ollama": MagicMock()}
        monkeypatch.setattr(
            handler,
            "_ollama_runtime_state",
            lambda: ("up", {"llama3.1:8b", "llama3.1"}),
        )
        order = handler._get_provider_fallback_order("openai")
        assert "ollama" in order
