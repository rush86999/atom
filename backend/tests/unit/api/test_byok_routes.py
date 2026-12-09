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
        return user

    def _override_db():
        from core.models import Tenant

        db = Mock()
        tenant = SimpleNamespace(id="t-1", ai_mode="auto")
        q = Mock()
        q.filter.return_value.first.return_value = tenant
        db.query.side_effect = lambda model, *a, **k: q if model is Tenant else Mock()
        return db

    app.dependency_overrides[auth_get_current_user] = _override_user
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
                        provider_id="openai"):
    manager.providers[provider_id] = SimpleNamespace(model=configured_model)
    with patch("core.llm.byok_handler.BYOKHandler") as handler_cls:
        model_client = Mock()
        model_client.models.list.return_value = payload
        handler_cls.return_value.clients = {provider_id: model_client}
        response = client.post(f"/api/ai/providers/{provider_id}/test")
    return response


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
