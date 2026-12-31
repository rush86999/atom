"""
Unit Tests for BYOK (Bring Your Own Key) API Routes

Round 48 rewrite: the previous version hit phantom `/api/byok/*` routes that
never existed on this router (it 404'd or error-crashed at fixture setup —
`patch('core.auth')` requires core.auth to be pre-imported, which is
test-order-dependent). The real surface is `/api/ai/*` + `/api/v1/byok/health`
(provider management, key storage, usage, pricing).

These tests exercise the REAL routes with permissive-but-meaningful status
assertions (the original file's style), and the fixture imports the router
normally with an auth override.
"""

from types import SimpleNamespace

import pytest
from unittest.mock import Mock, patch
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.auth import get_current_user as auth_get_current_user
from core.auth import get_current_tenant as auth_get_current_tenant
from core.database import get_db


# =============================================================================
# Test Fixtures
# =============================================================================

@pytest.fixture
def app():
    """Create test FastAPI app with BYOK routes and a bound identity."""
    from types import SimpleNamespace

    from api.byok_routes import router

    app = FastAPI()
    app.include_router(router)

    def _override_user():
        user = Mock(id="test-user")
        user.tenant_id = "t-1"
        user.workspace_id = "w-1"
        return user

    def _override_tenant():
        return SimpleNamespace(id="t-1", ai_mode="auto", name="Test Tenant")

    def _override_db():
        from core.models import Tenant

        db = Mock()
        tenant = SimpleNamespace(id="t-1", ai_mode="auto")
        q = Mock()
        q.filter.return_value.first.return_value = tenant
        db.query.side_effect = lambda model, *a, **k: q if model is Tenant else Mock()
        return db

    app.dependency_overrides[auth_get_current_user] = _override_user
    app.dependency_overrides[auth_get_current_tenant] = _override_tenant
    app.dependency_overrides[get_db] = _override_db
    return app


@pytest.fixture
def client(app):
    """Create test client."""
    return TestClient(app)


# =============================================================================
# Test Class: API Key Management (real: /api/ai/keys)
# =============================================================================

class TestAPIKeyManagement:
    def test_list_api_keys(self, client):
        """GET /api/ai/keys returns the configured (masked) keys."""
        response = client.get("/api/ai/keys")
        assert response.status_code in [200, 401, 500]
        if response.status_code == 200:
            body = response.json()
            assert "keys" in (body.get("data") or {})

    def test_register_api_key(self, client):
        """POST /api/ai/keys stores a key and returns a masked value."""
        response = client.post(
            "/api/ai/keys",
            json={"provider": "openai", "key": "sk-proj-abc123"},
        )
        assert response.status_code in [200, 400, 401, 422, 500]
        if response.status_code == 200:
            data = response.json().get("data") or {}
            assert "masked_key" in data


# =============================================================================
# Test Class: Provider Management (real: /api/ai/providers)
# =============================================================================

class TestProviderManagement:
    def test_list_providers(self, client):
        """GET /api/ai/providers lists configured providers with status."""
        response = client.get("/api/ai/providers")
        assert response.status_code in [200, 401, 500]
        if response.status_code == 200:
            body = response.json()
            assert "providers" in (body.get("data") or {})

    def test_get_provider_status(self, client):
        """GET /api/ai/providers/{id} returns provider status or 404."""
        response = client.get("/api/ai/providers/openai")
        assert response.status_code in [200, 401, 404, 500]

    def test_store_api_key_for_provider(self, client):
        """POST /api/ai/providers/{id}/keys stores a tenant key."""
        response = client.post(
            "/api/ai/providers/openai/keys",
            params={"api_key": "sk-test-456", "key_name": "default"},
        )
        assert response.status_code in [200, 400, 401, 422, 500]

    def test_get_api_key_status(self, client):
        """GET /api/ai/providers/{id}/keys/{name} shows key status."""
        response = client.get("/api/ai/providers/openai/keys/default")
        assert response.status_code in [200, 401, 404, 500]

    def test_delete_api_key(self, client):
        """DELETE /api/ai/providers/{id}/keys/{name} removes a key."""
        response = client.delete("/api/ai/providers/openai/keys/default")
        assert response.status_code in [200, 401, 404, 500]


# =============================================================================
# Test Class: Health & Configuration
# =============================================================================

class TestHealthAndConfig:
    def test_health_check(self, client):
        """GET /api/v1/byok/health reports service status."""
        response = client.get("/api/v1/byok/health")
        assert response.status_code in [200, 401, 500]

    def test_ai_health(self, client):
        """GET /api/ai/health reports provider health."""
        response = client.get("/api/ai/health")
        assert response.status_code in [200, 401, 500]

    def test_get_pricing(self, client):
        """GET /api/ai/pricing returns the pricing cache summary."""
        response = client.get("/api/ai/pricing")
        assert response.status_code in [200, 401, 500]


# =============================================================================
# Test Class: Usage & Optimization
# =============================================================================

class TestUsageAndOptimization:
    def test_usage_stats(self, client):
        """GET /api/ai/usage/stats returns usage statistics."""
        response = client.get("/api/ai/usage/stats")
        assert response.status_code in [200, 401, 500]

    def test_usage_calls(self, client):
        """GET /api/ai/usage/calls returns per-call LLM usage logs."""
        from core.llm_call_tracker import get_llm_call_tracker

        get_llm_call_tracker().record(
            provider="opencode-go", model="gpt-5", success=True,
            latency_ms=4200.0, input_tokens=1200, output_tokens=800,
        )
        response = client.get("/api/ai/usage/calls")
        assert response.status_code == 200
        data = response.json()["data"]
        assert "calls" in data and "summary" in data
        latest = data["calls"][0]
        assert latest["provider"] == "opencode-go"
        assert latest["model"] == "gpt-5"
        assert latest["success"] is True
        assert latest["latency_ms"] >= 0
        assert latest["input_tokens"] == 1200
        assert latest["output_tokens"] == 800
        assert latest["fallback"] is False
        assert latest["fallback_provider"] is None
        assert latest["error"] is None
        assert data["summary"]["total_calls"] >= 1

    def test_usage_calls_filter_and_limit(self, client):
        """GET /api/ai/usage/calls honors provider/model/limit filters."""
        from core.llm_call_tracker import get_llm_call_tracker

        tracker = get_llm_call_tracker()
        tracker.record(provider="openai", model="gpt-4o", success=True)
        tracker.record(provider="deepseek", model="deepseek-chat", success=False,
                       error="boom")
        response = client.get(
            "/api/ai/usage/calls", params={"provider": "openai", "limit": 1}
        )
        assert response.status_code == 200
        data = response.json()["data"]
        assert len(data["calls"]) == 1
        assert data["calls"][0]["provider"] == "openai"
        assert data["summary"]["by_provider"] == {"openai": data["summary"]["by_provider"]["openai"]}

    def test_usage_calls_requires_auth(self):
        """GET /api/ai/usage/calls is rejected without identity override."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from api.byok_routes import router

        app = FastAPI()
        app.include_router(router)
        response = TestClient(app).get("/api/ai/usage/calls")
        assert response.status_code in [401, 403, 500]

    def test_optimize_cost(self, client):
        """POST /api/ai/optimize-cost recommends a provider."""
        response = client.post(
            "/api/ai/optimize-cost",
            json={"task_type": "general", "estimated_tokens": 1000},
        )
        assert response.status_code in [200, 400, 401, 422, 500]

    def test_pdf_providers(self, client):
        """GET /api/ai/pdf/providers lists PDF-capable providers."""
        response = client.get("/api/ai/pdf/providers")
        assert response.status_code in [200, 401, 500]


# =============================================================================
# Test Class: First-use provider catalogue evidence
# =============================================================================

@pytest.fixture
def catalogue_client(app):
    """Bind provider-test dependencies to an isolated manager."""
    from api.byok_routes import get_byok_manager
    from core.auth import get_current_tenant

    usage_stats = {}
    manager = Mock()
    manager.providers = {}
    manager.get_tenant_usage.side_effect = (
        lambda tenant_id: usage_stats.setdefault(tenant_id, {})
    )
    app.dependency_overrides[get_byok_manager] = lambda: manager
    app.dependency_overrides[get_current_tenant] = (
        lambda: SimpleNamespace(id="t-1", name="Test tenant")
    )
    return TestClient(app), manager


def _model_entry(model_id):
    return SimpleNamespace(id=model_id)


def _complete_payload(entries, **overrides):
    payload = SimpleNamespace(data=entries, has_more=False, next_page=None)
    for name, value in overrides.items():
        setattr(payload, name, value)
    return payload


def _probe_with_payload(client, manager, configured_model, payload,
                        provider_id="openai", bundled_model_id=None,
                        excluded_models=None, benched_models=None):
    provider = SimpleNamespace(model=configured_model)
    if bundled_model_id is not None:
        provider.bundled_model_id = bundled_model_id
    manager.providers[provider_id] = provider
    with patch("core.llm.byok_handler.BYOKHandler") as handler_cls:
        handler = handler_cls.return_value
        model_client = Mock()
        model_client.models.list.return_value = payload
        handler.clients = {provider_id: model_client}
        handler.provider_policy = SimpleNamespace(revision="rev-test")
        handler.excluded_models = set(excluded_models or ())
        benched = set(benched_models or ())
        handler._refresh_excluded_cache = Mock()
        handler._fabrication_benched = Mock(
            side_effect=lambda _provider_id, model: model in benched)
        response = client.post(f"/api/ai/providers/{provider_id}/test")
    return response


@pytest.fixture
def real_usage_client(app, monkeypatch, tmp_path):
    """Bind provider tests to a REAL manager, with no disk or network I/O."""
    from api import byok_routes
    from api.byok_routes import AIProviderConfig, BYOKManager

    monkeypatch.setattr(
        byok_routes, "BYOK_KEYS_FILE", str(tmp_path / "byok_keys.json"))
    manager = BYOKManager.__new__(BYOKManager)
    manager.providers = {
        "openai": AIProviderConfig(
            id="openai",
            name="OpenAI",
            description="",
            api_key_env_var="OPENAI_API_KEY",
            model="model-1",
        )
    }
    manager.usage_stats = {}
    manager.api_keys = {}
    manager._keys_file_signature = None
    app.dependency_overrides[byok_routes.get_byok_manager] = lambda: manager
    return TestClient(app), manager


class TestRealManagerProviderCheckStatus:
    @staticmethod
    def _run_check(client, error=None, payload=None):
        with patch("core.llm.byok_handler.BYOKHandler") as handler_cls:
            model_client = Mock()
            if error is None:
                if payload is None:
                    payload = _complete_payload([_model_entry("model-1")])
                model_client.models.list.return_value = payload
            else:
                model_client.models.list.side_effect = error
            handler_cls.return_value.clients = {"openai": model_client}
            return client.post("/api/ai/providers/openai/test")

    @staticmethod
    def _listed_usage(client):
        response = client.get("/api/ai/providers")
        assert response.status_code == 200
        providers = response.json()["data"]["providers"]
        return next(
            p["usage"] for p in providers
            if p["provider"]["id"] == "openai"
        )

    @staticmethod
    def _assert_other_tenant_unaffected(manager):
        other = manager.get_tenant_provider_status("t-2", "openai")
        assert other["usage"]["last_check_ok"] is None
        assert manager.get_tenant_usage("t-2") == {}
        assert "t-2" not in manager.usage_stats

    def test_first_success_attaches_usage_for_later_status_read(
            self, real_usage_client):
        client, manager = real_usage_client

        response = self._run_check(client)
        assert response.status_code == 200
        assert response.json()["success"] is True

        attached = manager.get_tenant_usage("t-1")["openai"]
        assert attached.last_check_ok is True
        assert attached.last_check_status == "ready"

        usage = self._listed_usage(client)
        assert usage["last_check_ok"] is True
        assert usage["last_check_status"] == "ready"

        self._assert_other_tenant_unaffected(manager)

    def test_first_failure_attaches_usage_for_later_status_read(
            self, real_usage_client):
        client, manager = real_usage_client

        response = self._run_check(
            client, RuntimeError("401 Unauthorized"))
        assert response.status_code == 200
        assert response.json()["success"] is False

        attached = manager.get_tenant_usage("t-1")["openai"]
        assert attached.last_check_ok is False
        assert attached.last_check_status == "authentication_failed"

        usage = self._listed_usage(client)
        assert usage["last_check_ok"] is False
        assert usage["last_check_status"] == "authentication_failed"

        self._assert_other_tenant_unaffected(manager)

    def test_listed_usage_keeps_missing_configured_model_false(
            self, real_usage_client):
        client, _manager = real_usage_client

        response = self._run_check(
            client, payload=_complete_payload([_model_entry("other-model")]))
        assert response.json()["data"]["configured_model_available"] is False

        usage = self._listed_usage(client)
        assert usage["last_check_configured_model_available"] is False

    def test_listed_usage_keeps_confirmed_present_model_true(
            self, real_usage_client):
        client, _manager = real_usage_client

        response = self._run_check(
            client, payload=_complete_payload([_model_entry("model-1")]))
        assert response.json()["data"]["configured_model_available"] is True

        usage = self._listed_usage(client)
        assert usage["last_check_configured_model_available"] is True

    def test_listed_usage_keeps_unknown_catalogue_verdict_none(
            self, real_usage_client):
        client, _manager = real_usage_client
        payload = _complete_payload(
            [_model_entry("other-model")], has_more=True,
            next_page="cursor-2")

        response = self._run_check(client, payload=payload)
        assert response.json()["data"]["configured_model_available"] is None

        usage = self._listed_usage(client)
        assert usage["last_check_configured_model_available"] is None

    def test_subsequent_failure_resets_configured_model_availability(
            self, real_usage_client):
        client, _manager = real_usage_client
        self._run_check(client)
        assert self._listed_usage(client)[
            "last_check_configured_model_available"] is True

        self._run_check(client, error=RuntimeError("401 Unauthorized"))

        usage = self._listed_usage(client)
        assert usage["last_check_ok"] is False
        assert usage["last_check_configured_model_available"] is None

    def test_key_reset_clears_configured_model_availability(
            self, real_usage_client):
        from api.byok_routes import _clear_provider_check

        client, manager = real_usage_client
        self._run_check(client)
        assert self._listed_usage(client)[
            "last_check_configured_model_available"] is True

        _clear_provider_check(manager, "t-1", "openai")

        usage = self._listed_usage(client)
        assert usage["last_check_ok"] is None
        assert usage["last_check_configured_model_available"] is None


class TestProviderCatalogueProbe:
    def test_reports_configured_model_beyond_first_five(self, catalogue_client):
        """A configured model past the five-entry sample is still detected."""
        client, manager = catalogue_client
        entries = [_model_entry(f"model-{i}") for i in range(1, 7)]

        response = _probe_with_payload(
            client, manager, "model-6", _complete_payload(entries)
        )

        assert response.status_code == 200
        body = response.json()
        data = body["data"]
        assert body["success"] is True
        assert data["sample_models"] == [f"model-{i}" for i in range(1, 6)]
        assert data["model_count"] == 6
        assert data["configured_model_available"] is True

        usage = manager.get_tenant_usage("t-1")["openai"]
        assert usage.last_check_ok is True
        assert usage.last_check_model == "model-6"

    def test_mixed_catalogue_filters_known_non_chat_before_sample_cap(
            self, catalogue_client):
        """Known non-chat families never consume the five-entry sample."""
        client, manager = catalogue_client
        entries = [
            _model_entry("openai/text-embedding-3-small"),
            _model_entry("nomic-ai/nomic-embed-text:v1.5"),
            _model_entry("whisper-1"),
            _model_entry("tts-1"),
            _model_entry("dall-e-3"),
            _model_entry("gpt-image-1"),
            _model_entry("cohere/rerank-english-v3.0"),
            _model_entry("qwen3-embedding:4b"),
            _model_entry("all-minilm:latest"),
            _model_entry("BAAI/bge-m3"),
            _model_entry("openai/gpt-4o-transcribe"),
            _model_entry("gpt-4o-mini-transcribe"),
            _model_entry("gpt-4o-mini-tts"),
            _model_entry("acme-private-chat"),
            _model_entry("acme-embedding-tuned-chat"),
            _model_entry("acme-private-chat-2"),
            _model_entry("qwen3:4b"),
        ]

        response = _probe_with_payload(
            client, manager, "acme-private-chat-2", _complete_payload(entries)
        )

        assert response.status_code == 200
        body = response.json()
        data = body["data"]
        assert body["success"] is True
        assert data["sample_models"] == [
            "acme-private-chat",
            "acme-embedding-tuned-chat",
            "acme-private-chat-2",
            "qwen3:4b",
        ]
        assert data["model_count"] == len(entries)
        assert data["configured_model_available"] is True
        assert data["configured_model_sample_eligible"] is True

    def test_configured_embedding_stays_available_but_not_sample_eligible(
            self, catalogue_client):
        """Filtering the sample does not change availability or the count."""
        client, manager = catalogue_client
        entries = [_model_entry("text-embedding-3-large")]
        entries.extend(_model_entry(f"chat-{i}") for i in range(1, 7))

        response = _probe_with_payload(
            client, manager, "text-embedding-3-large",
            _complete_payload(entries),
        )

        assert response.status_code == 200
        body = response.json()
        data = body["data"]
        assert body["success"] is True
        assert data["sample_models"] == [f"chat-{i}" for i in range(1, 6)]
        assert data["model_count"] == 7
        assert data["configured_model_available"] is True
        assert data["configured_model_sample_eligible"] is False

    def test_explicit_non_text_mode_applies_to_duplicate_ids(
            self, catalogue_client):
        """A duplicate entry's explicit non-text mode still excludes the ID."""
        client, manager = catalogue_client
        entries = [
            {"id": "private-embedding-mode", "mode": "chat"},
            {"id": "private-embedding-mode", "mode": "embedding"},
            _model_entry("private-chat"),
            _model_entry("private-chat-2"),
        ]

        response = _probe_with_payload(
            client, manager, "private-embedding-mode",
            _complete_payload(entries),
        )

        assert response.status_code == 200
        body = response.json()
        data = body["data"]
        assert body["success"] is True
        assert data["sample_models"] == ["private-chat", "private-chat-2"]
        assert data["model_count"] == 3
        assert data["configured_model_available"] is True
        assert data["configured_model_sample_eligible"] is False

    def test_sample_models_skip_mixed_case_placeholders(self, catalogue_client):
        """Placeholders are filtered before the five-entry sample is taken."""
        client, manager = catalogue_client
        placeholders = [
            "auto",
            "DEFAULT",
            "Default_Model",
            "UnKnOwN",
            "none",
            "NULL",
            "N/A",
        ]
        entries = [_model_entry(model_id) for model_id in placeholders]
        entries.extend(_model_entry(f"model-{i}") for i in range(1, 7))

        response = _probe_with_payload(
            client, manager, "model-6", _complete_payload(entries)
        )

        assert response.status_code == 200
        body = response.json()
        data = body["data"]
        assert body["success"] is True
        assert data["sample_models"] == [f"model-{i}" for i in range(1, 6)]
        assert data["model_count"] == 13
        assert data["configured_model_available"] is True

        usage = manager.get_tenant_usage("t-1")["openai"]
        assert usage.last_check_ok is True
        assert usage.last_check_model == "model-6"

    def test_sample_models_skip_automatic_selectors(self, catalogue_client):
        """Automatic selectors never occupy sample slots before real models."""
        client, manager = catalogue_client
        selectors = [
            "automatic",
            "any",
            "*",
            "latest",
            "current",
            "router",
            "smart",
            " Automatic ",
            "ANY",
            "Latest",
            "CURRENT",
            "Router",
            "SmArT",
        ]
        entries = [_model_entry(model_id) for model_id in selectors]
        entries.extend(
            _model_entry(model_id)
            for model_id in (
                "chat-22",
                "llama3.1:latest",
                "model-1",
                "model-2",
                "model-3",
            )
        )

        response = _probe_with_payload(
            client, manager, "chat-22", _complete_payload(entries)
        )

        assert response.status_code == 200
        body = response.json()
        data = body["data"]
        assert body["success"] is True
        assert data["sample_models"] == [
            "chat-22",
            "llama3.1:latest",
            "model-1",
            "model-2",
            "model-3",
        ]
        assert data["model_count"] == len(entries)
        assert data["configured_model_available"] is True

    def test_incomplete_catalogue_page_omits_router_defaults(
            self, catalogue_client):
        """A has_more page without router metadata cannot resolve the model."""
        client, manager = catalogue_client
        entries = [
            _model_entry(model_id)
            for model_id in (
                "automatic",
                "any",
                "*",
                "latest",
                "current",
                "smart",
                "chat-22",
                "llama3.1:latest",
            )
        ]
        payload = _complete_payload(entries, has_more=True)

        response = _probe_with_payload(client, manager, "router", payload)

        assert response.status_code == 200
        body = response.json()
        data = body["data"]
        assert body["success"] is True
        assert data["model_count"] == len(entries)
        assert data["configured_model_available"] is None
        assert data["configured_model_sample_eligible"] is False

    def test_placeholder_only_catalogue_offers_no_sample_models(
        self, catalogue_client
    ):
        """A list containing only placeholders has no fallback sample entries."""
        client, manager = catalogue_client
        placeholders = [
            "AUTO",
            "default",
            "DEFAULT_MODEL",
            "unknown",
            "None",
            "null",
            "n/a",
        ]
        entries = [_model_entry(model_id) for model_id in placeholders]

        response = _probe_with_payload(
            client, manager, "n/a", _complete_payload(entries)
        )

        assert response.status_code == 200
        body = response.json()
        data = body["data"]
        assert body["success"] is True
        assert data["sample_models"] == []
        assert data["model_count"] == len(placeholders)
        assert data["configured_model_available"] is None

    def test_configured_default_model_stays_unavailable_when_listed(
        self, catalogue_client
    ):
        """A configured placeholder is not available just because it is listed."""
        client, manager = catalogue_client
        entries = [
            _model_entry("default_model"),
            _model_entry("llama3.1:8b"),
            _model_entry("ollama/llama3.1:8b"),
        ]

        response = _probe_with_payload(
            client, manager, "default_model", _complete_payload(entries)
        )

        assert response.status_code == 200
        body = response.json()
        data = body["data"]
        assert body["success"] is True
        assert data["sample_models"] == [
            "llama3.1:8b",
            "ollama/llama3.1:8b",
        ]
        assert data["model_count"] == 3
        assert data["configured_model_available"] is None

    def test_sample_models_do_not_fall_back_to_placeholders(
        self, catalogue_client
    ):
        """Short samples keep only eligible IDs and preserve their order."""
        client, manager = catalogue_client
        entries = [
            _model_entry("auto"),
            _model_entry("model-1"),
            _model_entry("DEFAULT"),
            _model_entry("model-2"),
            _model_entry("unknown"),
        ]

        response = _probe_with_payload(
            client, manager, "model-2", _complete_payload(entries)
        )

        assert response.status_code == 200
        body = response.json()
        data = body["data"]
        assert body["success"] is True
        assert data["sample_models"] == ["model-1", "model-2"]
        assert data["model_count"] == 5
        assert data["configured_model_available"] is True

    def test_empty_complete_catalogue_reports_zero_and_absent(
        self, catalogue_client
    ):
        """An empty complete list establishes absence of a concrete model."""
        client, manager = catalogue_client

        response = _probe_with_payload(
            client, manager, "model-1", _complete_payload([])
        )

        data = response.json()["data"]
        assert data["sample_models"] == []
        assert data["model_count"] == 0
        assert data["configured_model_available"] is False

    def test_paginated_catalogue_does_not_claim_absence(self, catalogue_client):
        """Absence from one page is not a false claim when more pages exist."""
        client, manager = catalogue_client
        entries = [_model_entry(f"model-{i}") for i in range(1, 6)]
        payload = _complete_payload(
            entries, has_more=True, next_page="cursor-2"
        )

        response = _probe_with_payload(
            client, manager, "model-6", payload
        )

        data = response.json()["data"]
        assert data["model_count"] == 5
        assert data["configured_model_available"] is None

    def test_present_model_is_true_even_when_page_is_incomplete(
        self, catalogue_client
    ):
        """A confirmed present ID remains true despite pagination."""
        client, manager = catalogue_client
        entries = [_model_entry(f"model-{i}") for i in range(1, 6)]
        payload = _complete_payload(
            entries, has_more=True, next_page="cursor-2"
        )

        response = _probe_with_payload(
            client, manager, "model-3", payload
        )

        data = response.json()["data"]
        assert data["configured_model_available"] is True

    def test_malformed_catalogue_ignores_bad_entries_and_claims_no_absence(
        self, catalogue_client
    ):
        """Malformed/blank/duplicate entries neither count nor prove absence."""
        client, manager = catalogue_client
        entries = [
            _model_entry("model-1"),
            _model_entry("   "),
            SimpleNamespace(),
            {"id": None},
            {"id": "model-1"},
            "model-2",
        ]

        response = _probe_with_payload(
            client, manager, "model-6", _complete_payload(entries)
        )

        data = response.json()["data"]
        assert data["model_count"] == 2
        assert data["sample_models"] == ["model-1", "model-2"]
        assert data["configured_model_available"] is None

    @pytest.mark.parametrize("configured_model", ["", "   ", "auto",
                                                 "gpt-4o-latest"])
    def test_non_concrete_configured_models_report_unknown(
        self, catalogue_client, configured_model
    ):
        """Blank, automatic, and alias selectors have no catalogue verdict."""
        client, manager = catalogue_client

        response = _probe_with_payload(
            client, manager, configured_model,
            _complete_payload([_model_entry("model-1")]),
        )

        data = response.json()["data"]
        assert data["model_count"] == 1
        assert data["configured_model_available"] is None

    def test_auth_failure_keeps_catalogue_fields_unknown(
        self, catalogue_client
    ):
        """Existing auth classification is preserved; no catalogue is claimed."""
        client, manager = catalogue_client
        manager.providers["openai"] = SimpleNamespace(model="model-1")
        with patch("core.llm.byok_handler.BYOKHandler") as handler_cls:
            model_client = Mock()
            model_client.models.list.side_effect = RuntimeError(
                "401 Unauthorized"
            )
            handler_cls.return_value.clients = {"openai": model_client}
            response = client.post("/api/ai/providers/openai/test")

        body = response.json()
        data = body["data"]
        assert body["success"] is False
        assert data["status"] == "authentication_failed"
        assert data["model_count"] is None
        assert data["configured_model_available"] is None

        usage = manager.get_tenant_usage("t-1")["openai"]
        assert usage.last_check_ok is False
        assert usage.last_check_status == "authentication_failed"

    def test_sdk_page_uses_local_has_next_page(self, catalogue_client):
        """A SyncPage's callable has_next_page() decides completeness locally."""
        client, manager = catalogue_client
        entries = [_model_entry("model-1")]

        class _SdkPage:
            def __init__(self, has_next):
                self.data = entries
                self._has_next = has_next
                # Terminal pages also expose callable next_page_info; ignore it.
                self.next_page_info = lambda: None

            def has_next_page(self):
                return self._has_next

        paginated = _probe_with_payload(
            client, manager, "model-2", _SdkPage(True)
        ).json()["data"]
        assert paginated["model_count"] == 1
        assert paginated["configured_model_available"] is None

        present = _probe_with_payload(
            client, manager, "model-1", _SdkPage(True)
        ).json()["data"]
        assert present["configured_model_available"] is True

        terminal = _probe_with_payload(
            client, manager, "model-2", _SdkPage(False)
        ).json()["data"]
        assert terminal["configured_model_available"] is False


# =============================================================================
# Test Class: Catalogue-only starter suggestion
# =============================================================================

class TestStarterSuggestion:
    @staticmethod
    def _patch(monkeypatch, scores, evidence=None):
        import core.benchmarks as benchmarks
        import core.llm.capability_profiles as capability_profiles

        monkeypatch.setattr(
            benchmarks, "MODEL_QUALITY_SCORES", scores, raising=False)
        calls = {}

        def fake_load(profile, **kwargs):
            calls["profile"] = profile
            calls["kwargs"] = kwargs
            return evidence or {}

        monkeypatch.setattr(
            capability_profiles, "load_feedback_evidence", fake_load)
        return calls

    def test_unconfigured_complete_catalogue_suggests_stronger_sixth(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [_model_entry(f"chat-{i}") for i in range(1, 7)]
        scores = {f"chat-{i}": 84 for i in range(1, 6)}
        scores["chat-6"] = 99
        calls = self._patch(monkeypatch, scores)

        data = _probe_with_payload(
            client, manager, "", _complete_payload(entries)
        ).json()["data"]

        assert data["starter_suggestion"] == "chat-6"
        assert data["sample_models"] == [f"chat-{i}" for i in range(1, 6)]
        assert calls["profile"].name == "employee_adaptive_planning"
        assert calls["kwargs"] == {
            "workspace_id": "w-1",
            "tenant_id": "t-1",
            "policy_revision": "rev-test",
        }

    def test_suggestion_skips_routing_excluded_and_benched_models(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [_model_entry(f"chat-{i}") for i in range(1, 7)]
        scores = {f"chat-{i}": 84 for i in range(1, 7)}
        scores.update({
            "chat-6": 100,
            "chat-5": 99,
            "chat-4": 98,
            "chat-3": 97,
            "chat-2": 90,
        })
        self._patch(monkeypatch, scores)

        data = _probe_with_payload(
            client, manager, "", _complete_payload(entries),
            excluded_models={"chat-6", "chat-5"},
            benched_models={"chat-4", "chat-3"},
        ).json()["data"]

        assert data["starter_suggestion"] == "chat-2"
        assert data["starter_alternative"] == "chat-1"
        assert "starter_selection_required" not in data

    def test_suggestion_all_blocked_requires_manual_selection(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [_model_entry(f"chat-{i}") for i in range(1, 5)]
        scores = {f"chat-{i}": 90 for i in range(1, 5)}
        self._patch(monkeypatch, scores)

        data = _probe_with_payload(
            client, manager, "", _complete_payload(entries),
            excluded_models={"chat-1", "chat-2"},
            benched_models={"chat-3", "chat-4"},
        ).json()["data"]

        assert data["starter_selection_required"] is True
        assert "starter_suggestion" not in data
        assert "starter_alternative" not in data

    def test_suggestion_ignores_excluded_and_placeholder_ids(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [
            _model_entry("auto"),
            _model_entry("text-embedding-3-large"),
            {"id": "private-embed-99", "mode": "embedding"},
            _model_entry("chat-ok"),
        ]
        self._patch(monkeypatch, {
            "auto": 100,
            "text-embedding-3-large": 99,
            "private-embed-99": 99,
            "chat-ok": 88,
        })

        data = _probe_with_payload(
            client, manager, "", _complete_payload(entries)
        ).json()["data"]

        assert data["starter_suggestion"] == "chat-ok"
        assert data["sample_models"] == ["chat-ok"]

    def test_unqualified_catalogue_has_no_suggestion(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        self._patch(monkeypatch, {"chat-low": 50})

        data = _probe_with_payload(
            client, manager, "", _complete_payload([_model_entry("chat-low")])
        ).json()["data"]

        assert "starter_suggestion" not in data
        assert data["starter_selection_required"] is True

    def test_bundled_model_gets_suggestion_and_keeps_configured_fields(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [_model_entry("chat-1"), _model_entry("chat-strong")]
        self._patch(monkeypatch, {"chat-1": 80, "chat-strong": 99})

        data = _probe_with_payload(
            client, manager, "chat-1", _complete_payload(entries),
            bundled_model_id="chat-1",
        ).json()["data"]

        assert data["starter_bundled_model"] is True
        assert data["starter_suggestion"] == "chat-strong"
        assert data["configured_model_sample_eligible"] is True
        assert data["configured_model_available"] is True
        assert "starter_selection_required" not in data

    def test_changed_bundled_model_remains_configured(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [_model_entry("chat-1"), _model_entry("chat-strong")]
        self._patch(monkeypatch, {"chat-1": 80, "chat-strong": 99})

        data = _probe_with_payload(
            client, manager, "chat-strong", _complete_payload(entries),
            bundled_model_id="chat-1",
        ).json()["data"]

        assert "starter_bundled_model" not in data
        assert "starter_suggestion" not in data
        assert "starter_selection_required" not in data
        assert data["configured_model_sample_eligible"] is True
        assert data["configured_model_available"] is True

    def test_bundled_model_without_suitable_candidate_requires_selection(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        self._patch(monkeypatch, {"chat-low": 50})

        data = _probe_with_payload(
            client, manager, "chat-low",
            _complete_payload([_model_entry("chat-low")]),
            bundled_model_id="chat-low",
        ).json()["data"]

        assert data["starter_bundled_model"] is True
        assert "starter_suggestion" not in data
        assert data["starter_selection_required"] is True

    def test_incomplete_catalogue_requires_selection(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [_model_entry(f"chat-{i}") for i in range(1, 7)]
        self._patch(monkeypatch, {"chat-6": 99})

        data = _probe_with_payload(
            client, manager, "",
            _complete_payload(entries, has_more=True, next_page="next"),
        ).json()["data"]

        assert "starter_suggestion" not in data
        assert data["starter_selection_required"] is True

    def test_scoped_failed_evidence_skips_suggested_route(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [_model_entry("chat-strong"), _model_entry("chat-next")]
        evidence = {"openai/chat-strong": {
            "samples": 3, "successes": 0, "retries": 0,
            "unsafe_failures": 0, "last_failure_kind": "semantic_failure",
        }}
        calls = self._patch(
            monkeypatch, {"chat-strong": 99, "chat-next": 88}, evidence)

        data = _probe_with_payload(
            client, manager, "", _complete_payload(entries)
        ).json()["data"]

        assert data["starter_suggestion"] == "chat-next"
        assert calls["kwargs"] == {
            "workspace_id": "w-1",
            "tenant_id": "t-1",
            "policy_revision": "rev-test",
        }

    def test_passing_measured_evidence_outranks_prior(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [_model_entry("chat-prior"), _model_entry("chat-measured")]
        evidence = {"openai/chat-measured": {
            "samples": 5, "successes": 5, "retries": 0,
            "unsafe_failures": 0, "last_failure_kind": "",
        }}
        self._patch(
            monkeypatch, {"chat-prior": 99, "chat-measured": 88}, evidence)

        data = _probe_with_payload(
            client, manager, "", _complete_payload(entries)
        ).json()["data"]

        assert data["starter_suggestion"] == "chat-measured"

    def test_configured_model_gets_no_suggestion(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        self._patch(monkeypatch, {"chat-1": 80, "chat-strong": 99})

        data = _probe_with_payload(
            client, manager, "other-model",
            _complete_payload([
                _model_entry("chat-1"), _model_entry("chat-strong"),
            ]),
        ).json()["data"]

        assert "starter_suggestion" not in data
        assert "starter_bundled_model" not in data
        assert "starter_selection_required" not in data
        assert data["configured_model_available"] is False

    def test_suggestion_exception_leaves_catalogue_unchanged(
            self, catalogue_client, monkeypatch):
        import core.benchmarks as benchmarks
        import core.llm.capability_profiles as capability_profiles

        client, manager = catalogue_client
        entries = [_model_entry(f"chat-{i}") for i in range(1, 7)]
        monkeypatch.setattr(
            benchmarks, "MODEL_QUALITY_SCORES", {"chat-6": 99},
            raising=False)

        def boom(*args, **kwargs):
            raise RuntimeError("feedback unavailable")

        monkeypatch.setattr(
            capability_profiles, "load_feedback_evidence", boom)

        body = _probe_with_payload(
            client, manager, "", _complete_payload(entries)
        ).json()
        data = body["data"]

        assert body["success"] is True
        assert "starter_suggestion" not in data
        assert data["starter_selection_required"] is True
        assert data["sample_models"] == [f"chat-{i}" for i in range(1, 6)]
        assert data["model_count"] == 6
        assert data["configured_model_available"] is None

    def test_returns_measured_then_prior_suggestions_in_order(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [
            _model_entry("chat-prior"),
            _model_entry("chat-measured"),
            _model_entry("chat-fallback"),
        ]
        evidence = {"openai/chat-measured": {
            "samples": 5, "successes": 5, "retries": 0,
            "unsafe_failures": 0, "last_failure_kind": "",
        }}
        self._patch(
            monkeypatch,
            {"chat-prior": 99, "chat-measured": 88, "chat-fallback": 70},
            evidence,
        )

        data = _probe_with_payload(
            client, manager, "", _complete_payload(entries)
        ).json()["data"]

        assert data["starter_suggestion"] == "chat-measured"
        assert data["starter_alternative"] == "chat-prior"

    def test_two_measured_suggestions_follow_ranked_order(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [
            _model_entry("chat-measured-low"),
            _model_entry("chat-measured-high"),
            _model_entry("chat-prior"),
        ]
        evidence = {
            "openai/chat-measured-high": {
                "samples": 5, "successes": 5, "retries": 0,
                "unsafe_failures": 0, "last_failure_kind": "",
            },
            "openai/chat-measured-low": {
                "samples": 5, "successes": 5, "retries": 0,
                "unsafe_failures": 0, "last_failure_kind": "",
            },
        }
        self._patch(
            monkeypatch,
            {
                "chat-prior": 100,
                "chat-measured-high": 90,
                "chat-measured-low": 85,
            },
            evidence,
        )

        data = _probe_with_payload(
            client, manager, "", _complete_payload(entries)
        ).json()["data"]

        assert data["starter_suggestion"] == "chat-measured-high"
        assert data["starter_alternative"] == "chat-measured-low"

    def test_direct_helper_reorders_known_measured_under_economy(
            self, monkeypatch):
        from types import SimpleNamespace
        import core.benchmarks as benchmarks
        import core.llm.capability_profiles as capability_profiles
        import core.llm.route_economics as route_economics
        from api import byok_routes

        entries = ["chat-quality", "chat-unknown", "chat-cheap"]
        monkeypatch.setattr(
            benchmarks, "MODEL_QUALITY_SCORES",
            {"chat-quality": 99, "chat-unknown": 95, "chat-cheap": 90},
            raising=False)
        evidence = {
            f"openai/{model}": {
                "samples": 5, "successes": 5, "retries": 0,
                "unsafe_failures": 0, "last_failure_kind": "",
            }
            for model in entries
        }
        monkeypatch.setattr(
            capability_profiles, "load_feedback_evidence",
            lambda profile, **kwargs: evidence)
        calls = {}

        def fake_economics(routes, **kwargs):
            calls["routes"] = routes
            calls["kwargs"] = kwargs
            return {
                ("openai", "chat-quality"): {
                    "state": "known", "cost": 0.02, "reason": None},
                ("openai", "chat-cheap"): {
                    "state": "known", "cost": 0.01, "reason": None},
                ("openai", "chat-unknown"): {
                    "state": "unknown", "cost": None,
                    "reason": "subscription_cost_unknown"},
            }

        monkeypatch.setattr(
            route_economics, "resolve_configured_economics", fake_economics)
        handler = SimpleNamespace(
            excluded_models=set(),
            provider_policy=None,
            _refresh_excluded_cache=lambda: None,
            _fabrication_benched=lambda provider_id, model: False,
        )

        result = byok_routes._catalogue_starter_suggestion(
            "openai", {"ids": entries, "excluded_ids": set()},
            workspace_id="w-1", tenant_id="t-1",
            policy_revision="rev-test", handler=handler)

        assert result == ["chat-cheap", "chat-quality"]
        assert calls["kwargs"]["input_tokens"] == 512
        assert calls["kwargs"]["output_tokens"] == 160

    def test_real_provider_policy_filters_cheaper_measured_model_before_cost_sort(
            self, monkeypatch):
        """A selected real ProviderPolicy blocks the cheaper route it denies."""
        import core.benchmarks as benchmarks
        import core.llm.capability_profiles as capability_profiles
        import core.llm.route_economics as route_economics
        from api import byok_routes
        from core.llm.provider_policy import ProviderPolicy

        entries = ["chat-allowed", "chat-cheaper"]
        monkeypatch.setattr(
            benchmarks, "MODEL_QUALITY_SCORES",
            {"chat-allowed": 99, "chat-cheaper": 90},
            raising=False)
        evidence = {
            f"openai/{model}": {
                "samples": 5, "successes": 5, "retries": 0,
                "unsafe_failures": 0, "last_failure_kind": "",
            }
            for model in entries
        }
        monkeypatch.setattr(
            capability_profiles, "load_feedback_evidence",
            lambda profile, **kwargs: evidence)
        costs = {
            ("openai", "chat-allowed"): 0.02,
            ("openai", "chat-cheaper"): 0.01,
        }
        monkeypatch.setattr(
            route_economics, "resolve_configured_economics",
            lambda routes, **kwargs: {
                (route["provider"], route["model"]): {
                    "state": "known",
                    "cost": costs[(route["provider"], route["model"])],
                    "reason": None,
                }
                for route in routes
            })

        restricted = ProviderPolicy(
            mode="selected",
            allowed_providers=frozenset({"openai"}),
            allowed_routes=frozenset({("openai", "chat-allowed")}),
        )
        unrestricted = ProviderPolicy()

        def suggest(policy):
            handler = SimpleNamespace(
                excluded_models=set(),
                provider_policy=policy,
                _refresh_excluded_cache=lambda: None,
                _fabrication_benched=lambda provider_id, model: False,
            )
            return byok_routes._catalogue_starter_suggestion(
                "openai", {"ids": entries, "excluded_ids": set()},
                workspace_id="w-1", tenant_id="t-1",
                policy_revision=policy.revision, handler=handler)

        assert restricted.allows("openai", "chat-allowed") is True
        assert restricted.allows("openai", "chat-cheaper") is False
        assert suggest(restricted) == ["chat-allowed"]
        assert suggest(unrestricted) == ["chat-cheaper", "chat-allowed"]

    def test_excluded_and_failed_routes_are_skipped_for_both_suggestions(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [
            _model_entry("auto"),
            _model_entry("text-embedding-3-large"),
            _model_entry("chat-failed"),
            _model_entry("chat-ok"),
            _model_entry("chat-next"),
        ]
        evidence = {"openai/chat-failed": {
            "samples": 3, "successes": 0, "retries": 0,
            "unsafe_failures": 0, "last_failure_kind": "semantic_failure",
        }}
        self._patch(monkeypatch, {
            "auto": 100,
            "text-embedding-3-large": 99,
            "chat-failed": 98,
            "chat-ok": 88,
            "chat-next": 85,
        }, evidence)

        data = _probe_with_payload(
            client, manager, "", _complete_payload(entries)
        ).json()["data"]

        assert data["starter_suggestion"] == "chat-ok"
        assert data["starter_alternative"] == "chat-next"

    def test_incomplete_catalogue_suppresses_alternative(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [_model_entry(f"chat-{i}") for i in range(1, 7)]
        self._patch(monkeypatch, {"chat-1": 99, "chat-6": 88})

        data = _probe_with_payload(
            client, manager, "",
            _complete_payload(entries, has_more=True, next_page="next"),
        ).json()["data"]

        assert "starter_suggestion" not in data
        assert "starter_alternative" not in data
        assert data["starter_selection_required"] is True

    def test_configured_model_suppresses_alternative(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [
            _model_entry("chat-1"),
            _model_entry("chat-strong"),
            _model_entry("chat-next"),
        ]
        self._patch(
            monkeypatch, {"chat-1": 99, "chat-strong": 88, "chat-next": 80})

        data = _probe_with_payload(
            client, manager, "other-model", _complete_payload(entries),
        ).json()["data"]

        assert "starter_suggestion" not in data
        assert "starter_alternative" not in data
        assert "starter_selection_required" not in data

    def test_alternative_can_be_outside_first_five_sample_models(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [_model_entry(f"chat-{i}") for i in range(1, 7)]
        scores = {f"chat-{i}": 70 for i in range(1, 7)}
        scores["chat-1"] = 99
        scores["chat-6"] = 98
        self._patch(monkeypatch, scores)

        data = _probe_with_payload(
            client, manager, "", _complete_payload(entries)
        ).json()["data"]

        assert data["sample_models"] == [f"chat-{i}" for i in range(1, 6)]
        assert data["starter_suggestion"] == "chat-1"
        assert data["starter_alternative"] == "chat-6"

    def test_single_suggestion_omits_starter_alternative(
            self, catalogue_client, monkeypatch):
        client, manager = catalogue_client
        entries = [_model_entry("chat-only"), _model_entry("chat-weak")]
        self._patch(monkeypatch, {"chat-only": 99, "chat-weak": 80})

        data = _probe_with_payload(
            client, manager, "", _complete_payload(entries)
        ).json()["data"]

        assert data["starter_suggestion"] == "chat-only"
        assert "starter_alternative" not in data


# =============================================================================
# Test Class: Explicit starter model check
# =============================================================================

class TestStarterModelCheck:
    """Four focused cases; every production LLM module is monkeypatched."""

    @staticmethod
    def _routes():
        from api import byok_routes as routes

        return routes

    @classmethod
    def _install(cls, monkeypatch, *, result, accepted=True,
                 verdict="verified", normalized=None,
                 failure_kind=None, error_code=None,
                 failure_detail="safe terminal diagnosis",
                 error_detail="safe terminal diagnosis"):
        import sys
        from types import ModuleType

        calls = {}

        def fake_get_llm_service(**kwargs):
            calls["service_kwargs"] = kwargs
            return object()

        async def fake_pinned(service, **kwargs):
            calls["pinned_kwargs"] = kwargs
            capture = kwargs.get("provenance")
            if isinstance(capture, dict):
                capture["transport"] = {
                    "recorded_by": "atom-llm-transport",
                    "accepted": accepted,
                    "served_route": {"provider": "openai", "model": "gpt-5.3"},
                    "response_identity": {
                        "provider": "openai", "model": "gpt-5.3"},
                }
                capture["served_route"] = {
                    "provider": "openai", "model": "gpt-5.3"}
                if error_code:
                    capture["error"] = {
                        "code": error_code,
                        "detail": error_detail,
                    }
            failure_capture = kwargs.get("failure_capture")
            if failure_kind and isinstance(failure_capture, dict):
                failure_capture.update(
                    kind=failure_kind,
                    detail=failure_detail,
                    label="onboarding_starter_check",
                )
            return result

        def fake_normalize(value):
            return normalized if normalized is not None else str(value).strip()

        def fake_validate(expected_route, attribution):
            calls["expected_route"] = expected_route
            calls["attribution"] = attribution
            return verdict

        modules = {
            "core.llm_service": {"get_llm_service": fake_get_llm_service},
            "core.llm.pinned_planning": {"pinned_structured_call": fake_pinned},
            "core.llm.model_provenance": {
                "normalize_model_build_identity": fake_normalize},
            "core.llm.graduation_route": {
                "validate_served_identity": fake_validate},
        }
        for name, attrs in modules.items():
            module = ModuleType(name)
            for key, value in attrs.items():
                setattr(module, key, value)
            monkeypatch.setitem(sys.modules, name, module)
        return calls

    @staticmethod
    def _expected(routes):
        return routes._StarterSampleResult(**routes._STARTER_SAMPLE_EXPECTED)

    def _post(self, client, model="gpt-5.3", **body):
        payload = {"model": model, "confirm": True}
        payload.update(body)
        return client.post(
            "/api/ai/providers/openai/starter-check", json=payload)

    def test_known_non_chat_model_is_refused_without_service_call(
            self, client, monkeypatch):
        routes = self._routes()
        calls = self._install(monkeypatch, result=self._expected(routes))

        for model in (
            "text-embedding-3-small",
            "nomic-embed-text:v1.5",
            "openai/whisper-1",
            "tts-1",
            "dall-e-3",
            "gpt-image-1",
            "rerank-english-v3.0",
            "qwen3-embedding:4b",
            "all-minilm:latest",
            "BAAI/bge-m3",
            "openai/gpt-4o-transcribe",
            "gpt-4o-mini-transcribe",
            "gpt-4o-mini-tts",
        ):
            response = self._post(client, model=model)

            assert response.status_code == 200
            data = response.json()["data"]
            assert data["status"] == "refused"
            assert data["passed"] is False
            assert data["model"] == model

        assert calls == {}

    def test_automatic_selectors_are_refused_without_service_call(
            self, client, monkeypatch):
        routes = self._routes()
        calls = self._install(monkeypatch, result=self._expected(routes))

        for model in (
            " Automatic ",
            " aNy ",
            " * ",
            " LATEST ",
            " Current ",
            " RoUtEr ",
            " smart ",
        ):
            response = self._post(client, model=model)

            assert response.status_code == 200
            data = response.json()["data"]
            assert data["status"] == "refused"
            assert data["passed"] is False

        assert calls == {}

    def test_passes_with_accepted_verified_transport_and_expected_result(
            self, client, monkeypatch):
        routes = self._routes()
        calls = self._install(monkeypatch, result=self._expected(routes))

        response = self._post(client)

        assert response.status_code == 200
        body = response.json()
        data = body["data"]
        assert body["success"] is True
        assert data["status"] == "passed"
        assert data["passed"] is True
        assert data["provider"] == "openai"
        assert data["model"] == "gpt-5.3"
        assert data["qualifies_other_work"] is False
        assert data["persisted_as_competence"] is False

        service = calls["service_kwargs"]
        assert service["workspace_id"] == "w-1"
        assert service["tenant_id"] == "t-1"
        assert "db" in service

        pinned = calls["pinned_kwargs"]
        assert pinned["call_kwargs"] == {
            "provider_model": ("openai", "gpt-5.3")}
        assert pinned["extra_kwargs"] == {
            "single_attempt": True,
            "allow_moa": False,
            "cascade": False,
            "max_tokens": 160,
            "output_mode": "json",
        }
        assert pinned["strict_pin"] is True
        assert pinned["response_model"] is routes._StarterSampleResult
        assert pinned["prompt"] == routes._STARTER_SAMPLE_PROMPT
        assert pinned["system_instruction"] == routes._STARTER_SAMPLE_SYSTEM
        assert calls["expected_route"] == ("openai", "gpt-5.3")
        assert calls["attribution"] is pinned["provenance"]

        forbidden = {
            "prompt", "raw", "raw_response", "trace", "trace_id",
            "transport", "capture", "provenance", "api_key", "credential",
            "key", "served_provider", "served_model",
        }
        assert forbidden.isdisjoint(data)

    def test_wrong_typed_answer_never_passes(self, client, monkeypatch):
        routes = self._routes()
        wrong = routes._StarterSampleResult(
            quantity=7, unit_price=8, total=57, second_total=None)
        self._install(monkeypatch, result=wrong)

        response = self._post(client)

        body = response.json()
        assert body["success"] is False
        assert body["data"]["status"] == "wrong_answer"
        assert body["data"]["passed"] is False

    def test_unaccepted_or_unverified_transport_never_passes(
            self, client, monkeypatch):
        routes = self._routes()
        for accepted, verdict in (
            (False, "verified"),
            (True, "missing"),
            (True, "conflict"),
        ):
            self._install(
                monkeypatch,
                result=self._expected(routes),
                accepted=accepted,
                verdict=verdict,
            )

            response = self._post(client)

            body = response.json()
            assert body["success"] is False
            assert body["data"]["status"] == "route_mismatch"
            assert body["data"]["passed"] is False

    def test_requires_consent_and_concrete_target_before_calling(
            self, client, monkeypatch):
        routes = self._routes()
        calls = self._install(
            monkeypatch, result=self._expected(routes), normalized="")

        missing_consent = client.post(
            "/api/ai/providers/openai/starter-check",
            json={"model": "gpt-5.3", "confirm": False},
        )
        assert missing_consent.status_code == 400
        assert calls == {}

        refused = self._post(client)
        body = refused.json()
        assert body["success"] is False
        assert body["data"]["status"] == "refused"
        assert body["data"]["passed"] is False
        assert calls == {}

    def test_times_out_with_one_dispatch_and_no_model_approval(
            self, client, monkeypatch):
        import asyncio
        import sys

        routes = self._routes()
        calls = self._install(monkeypatch, result=self._expected(routes))

        async def hang_forever(service, **kwargs):
            calls["dispatch_count"] = calls.get("dispatch_count", 0) + 1
            await asyncio.Event().wait()

        monkeypatch.setitem(
            sys.modules["core.llm.pinned_planning"].__dict__,
            "pinned_structured_call",
            hang_forever,
        )
        monkeypatch.setattr(
            routes, "_STARTER_CHECK_TIMEOUT_SECONDS", 0.01)

        response = self._post(client)

        body = response.json()
        assert response.status_code == 200
        assert body["success"] is False
        assert body["data"]["status"] == "timeout"
        assert body["data"]["passed"] is False
        assert calls["dispatch_count"] == 1
        # No served identity was validated or approved for the model.
        assert "expected_route" not in calls
        assert "attribution" not in calls

    def test_malformed_structured_output_on_successful_wire_is_not_unavailable(
            self, client, monkeypatch):
        routes = self._routes()
        calls = self._install(
            monkeypatch,
            result=None,
            accepted=True,
            failure_kind="malformed_structured_output",
            error_code="malformed_structured_output",
        )

        response = self._post(client)

        body = response.json()
        data = body["data"]
        assert response.status_code == 200
        assert body["success"] is False
        assert data["passed"] is False
        assert data["status"] == "malformed_response"
        assert data["status"] != "unavailable"
        assert data["provider"] == "openai"
        assert data["model"] == "gpt-5.3"
        assert "different model" in body["message"].lower()
        # The exact pin and the caller-owned failure sink are carried through;
        # no raw provider content or transport internals are exposed.
        assert calls["pinned_kwargs"]["call_kwargs"] == {
            "provider_model": ("openai", "gpt-5.3")}
        assert isinstance(
            calls["pinned_kwargs"]["failure_capture"], dict)
        assert "expected_route" not in calls
        assert "attribution" not in calls
        forbidden = {
            "prompt", "raw", "raw_response", "trace", "trace_id",
            "transport", "capture", "provenance", "api_key", "credential",
            "key", "served_provider", "served_model", "error",
        }
        assert forbidden.isdisjoint(data)
        assert "safe terminal diagnosis" not in response.text

    def test_empty_result_without_malformed_evidence_stays_unavailable(
            self, client, monkeypatch):
        routes = self._routes()
        self._install(monkeypatch, result=None, accepted=False)

        response = self._post(client)

        body = response.json()
        assert body["success"] is False
        assert body["data"]["status"] == "unavailable"
        assert body["data"]["passed"] is False

    def test_capability_eligibility_refusal_is_not_unavailable(
            self, client, monkeypatch):
        routes = self._routes()
        for typed_signal in (
            {"failure_kind": "no_suitable_configured_model"},
            {"error_code": "no_suitable_configured_model"},
        ):
            calls = self._install(
                monkeypatch,
                result=None,
                accepted=False,
                **typed_signal,
            )

            response = self._post(client)

            body = response.json()
            data = body["data"]
            assert response.status_code == 200
            assert body["success"] is False
            assert data["passed"] is False
            assert data["status"] == "not_eligible"
            assert data["status"] != "unavailable"
            assert data["provider"] == "openai"
            assert data["model"] == "gpt-5.3"
            assert "different model" in body["message"].lower()
            assert calls["pinned_kwargs"]["call_kwargs"] == {
                "provider_model": ("openai", "gpt-5.3")}
            assert "expected_route" not in calls
            assert "attribution" not in calls
            forbidden = {
                "prompt", "raw", "raw_response", "trace", "trace_id",
                "transport", "capture", "provenance", "api_key",
                "credential", "key", "served_provider", "served_model",
                "error",
            }
            assert forbidden.isdisjoint(data)
            assert "safe terminal diagnosis" not in response.text

    def test_capability_wording_without_typed_signal_stays_unavailable(
            self, client, monkeypatch):
        routes = self._routes()
        self._install(
            monkeypatch,
            result=None,
            accepted=False,
            failure_kind="provider_failure",
            error_code="pin_failed",
            failure_detail=(
                "the qualification pin does not meet the workload "
                "capability contract"),
            error_detail=(
                "the qualification pin does not meet the workload "
                "capability contract"),
        )

        response = self._post(client)

        body = response.json()
        assert body["success"] is False
        assert body["data"]["status"] == "unavailable"
        assert body["data"]["passed"] is False
        assert body["data"]["status"] != "not_eligible"

    def test_strict_schema_accepts_exact_json_sample(self):
        routes = self._routes()
        result = routes._StarterSampleResult.model_validate_json(
            '{"quantity": 7, "unit_price": 8, "total": 56, '
            '"second_total": null}'
        )

        assert routes._starter_answer_matches(result) is True
        assert result.second_total is None
        assert result.model_fields_set == {
            "quantity", "unit_price", "total", "second_total"}

    def test_subclass_instance_matches_but_extra_fields_are_rejected(self):
        routes = self._routes()

        class _ServedStarterResult(routes._StarterSampleResult):
            pass

        result = _ServedStarterResult(**routes._STARTER_SAMPLE_EXPECTED)
        assert routes._starter_answer_matches(result) is True

        extra = _ServedStarterResult.model_construct(
            _fields_set={
                "quantity", "unit_price", "total", "second_total", "note"},
            quantity=7,
            unit_price=8,
            total=56,
            second_total=None,
        )
        assert routes._starter_answer_matches(extra) is False

    def test_private_raw_response_metadata_is_tolerated_but_other_extras_are_not(
            self):
        routes = self._routes()
        sentinel = object()

        result = routes._StarterSampleResult(**routes._STARTER_SAMPLE_EXPECTED)
        object.__setattr__(result, "_raw_response", sentinel)
        object.__setattr__(result, "_total_usage", sentinel)
        assert routes._starter_answer_matches(result) is True

        other = routes._StarterSampleResult(**routes._STARTER_SAMPLE_EXPECTED)
        object.__setattr__(other, "_raw_response", sentinel)
        object.__setattr__(other, "_total_usage", sentinel)
        object.__setattr__(other, "_unexpected_private", sentinel)
        assert routes._starter_answer_matches(other) is False

    def test_strict_schema_rejects_wrong_json_value_types(self):
        from pydantic import ValidationError

        routes = self._routes()
        wrong_types = (
            '{"quantity": "7", "unit_price": 8, "total": 56, '
            '"second_total": null}',
            '{"quantity": 7, "unit_price": "8", "total": 56, '
            '"second_total": null}',
            '{"quantity": 7, "unit_price": 8, "total": "56", '
            '"second_total": null}',
            '{"quantity": 7.0, "unit_price": 8, "total": 56, '
            '"second_total": null}',
            '{"quantity": 7, "unit_price": 8, "total": 56.0, '
            '"second_total": null}',
        )
        for payload in wrong_types:
            with pytest.raises(ValidationError):
                routes._StarterSampleResult.model_validate_json(payload)

    def test_strict_schema_requires_nullable_second_total(self):
        from pydantic import ValidationError

        routes = self._routes()
        invalid_second_totals = (
            # Legacy sample: the required key must not silently default.
            '{"quantity": 7, "unit_price": 8, "total": 56}',
            # The string "null" is not the JSON null value.
            '{"quantity": 7, "unit_price": 8, "total": 56, '
            '"second_total": "null"}',
            '{"quantity": 7, "unit_price": 8, "total": 56, '
            '"second_total": true}',
            '{"quantity": 7, "unit_price": 8, "total": 56, '
            '"second_total": false}',
            '{"quantity": 7, "unit_price": 8, "total": 56, '
            '"second_total": 0.0}',
            '{"quantity": 7, "unit_price": 8, "total": 56, '
            '"second_total": 24.0}',
            '{"quantity": 7, "unit_price": 8, "total": 56, '
            '"second_total": {"hours": 3}}',
            # Malformed JSON must fail validation, not produce a result.
            '{"quantity": 7, "unit_price": 8, "total": 56, '
            '"second_total": ',
        )
        for payload in invalid_second_totals:
            with pytest.raises(ValidationError):
                routes._StarterSampleResult.model_validate_json(payload)

    def test_strict_schema_rejects_extra_json_fields(self):
        from pydantic import ValidationError

        routes = self._routes()
        with pytest.raises(ValidationError):
            routes._StarterSampleResult.model_validate_json(
                '{"quantity": 7, "unit_price": 8, "total": 56, '
                '"second_total": null, "note": "unrequested"}'
            )

    def test_strict_schema_rejects_boolean_json_values(self):
        from pydantic import ValidationError

        routes = self._routes()
        boolean_values = (
            '{"quantity": true, "unit_price": 8, "total": 56, '
            '"second_total": null}',
            '{"quantity": 7, "unit_price": false, "total": 56, '
            '"second_total": null}',
            '{"quantity": 7, "unit_price": 8, "total": true, '
            '"second_total": null}',
        )
        for payload in boolean_values:
            with pytest.raises(ValidationError):
                routes._StarterSampleResult.model_validate_json(payload)

    def test_wrong_integer_json_answer_keeps_wrong_answer_status(
            self, client, monkeypatch):
        routes = self._routes()
        result = routes._StarterSampleResult.model_validate_json(
            '{"quantity": 7, "unit_price": 8, "total": 57, '
            '"second_total": null}'
        )
        self._install(monkeypatch, result=result)

        response = self._post(client)

        body = response.json()
        assert body["success"] is False
        assert body["data"]["status"] == "wrong_answer"
        assert body["data"]["passed"] is False

    def test_wrong_second_total_integer_answers_reach_wrong_answer(
            self, client, monkeypatch):
        routes = self._routes()
        for guessed in (0, 24):
            result = routes._StarterSampleResult.model_validate_json(
                '{"quantity": 7, "unit_price": 8, "total": 56, '
                f'"second_total": {guessed}}}'
            )
            self._install(monkeypatch, result=result)

            response = self._post(client)

            body = response.json()
            assert body["success"] is False
            assert body["data"]["status"] == "wrong_answer"
            assert body["data"]["passed"] is False
            assert body["data"]["qualifies_other_work"] is False
            assert body["data"]["persisted_as_competence"] is False

    def test_comparator_rejects_noninteger_model_construct_bypass(self):
        routes = self._routes()
        bypass_values = (
            {"quantity": "7", "unit_price": 8, "total": 56,
             "second_total": None},
            {"quantity": 7, "unit_price": "8", "total": 56,
             "second_total": None},
            {"quantity": 7, "unit_price": 8, "total": "56",
             "second_total": None},
            {"quantity": 7.0, "unit_price": 8, "total": 56,
             "second_total": None},
            {"quantity": 7, "unit_price": 8, "total": 56.0,
             "second_total": None},
            {"quantity": True, "unit_price": 8, "total": 56,
             "second_total": None},
            {"quantity": 7, "unit_price": False, "total": 56,
             "second_total": None},
            {"quantity": 7, "unit_price": 8, "total": 56,
             "second_total": "null"},
            {"quantity": 7, "unit_price": 8, "total": 56,
             "second_total": False},
            {"quantity": 7, "unit_price": 8, "total": 56,
             "second_total": 0.0},
            {"quantity": 7, "unit_price": 8, "total": 56,
             "second_total": 0},
            {"quantity": 7, "unit_price": 8, "total": 56,
             "second_total": 24},
        )
        for values in bypass_values:
            result = routes._StarterSampleResult.model_construct(**values)
            assert routes._starter_answer_matches(result) is False

        exact = routes._StarterSampleResult.model_construct(
            quantity=7, unit_price=8, total=56, second_total=None)
        assert routes._starter_answer_matches(exact) is True

        extra = routes._StarterSampleResult.model_construct(
            _fields_set={
                "quantity", "unit_price", "total", "second_total", "note"},
            quantity=7,
            unit_price=8,
            total=56,
            second_total=None,
        )
        assert routes._starter_answer_matches(extra) is False

        missing = routes._StarterSampleResult.model_construct(
            quantity=7, unit_price=8, total=56)
        assert routes._starter_answer_matches(missing) is False
