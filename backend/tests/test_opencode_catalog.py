"""OpenCode / OpenCode Go must be first-class API Keys page providers.

The BYOK handler has routed provider id "opencode-go" (env OPENCODE_API_KEY)
with quota accounting and model maps since the OpenCode Go integration — but
neither provider catalog listed it, so the API Keys page had no card for it
and store_tenant_api_key raised ValueError for those ids. These tests pin
catalog presence in BOTH catalogs (the UI's /api/ai/providers iterates
api.byok_routes' manager; core.byok_endpoints serves other surfaces), the
storable-key path, and the handler client base_url for the "opencode" alias
(its own Zen endpoint — without it a UI-stored key would build a client
against the OpenAI default URL). Each provider has its own endpoint:
"opencode" uses https://opencode.ai/zen/v1 and "opencode-go" uses
https://opencode.ai/inference/go/openai/v1.
"""
import os
os.environ.setdefault("TESTING", "1")

import pytest


@pytest.fixture(autouse=True)
def isolate_byok_storage(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)

    from api import byok_routes
    from core import byok_endpoints

    config_file = tmp_path / "byok_config.json"
    keys_file = tmp_path / "byok_keys.json"
    enc_key_file = tmp_path / "byok_enc_key"

    for module in (byok_routes, byok_endpoints):
        monkeypatch.setattr(module, "BYOK_CONFIG_FILE", config_file)
        monkeypatch.setattr(module, "BYOK_KEYS_FILE", keys_file)
        monkeypatch.setattr(module, "BYOK_ENC_KEY_FILE", enc_key_file)


def test_byok_routes_catalog_lists_opencode():
    from api.byok_routes import BYOKManager

    mgr = BYOKManager()
    expected_base_urls = {
        "opencode": "https://opencode.ai/zen/v1",
        "opencode-go": "https://opencode.ai/inference/go/openai/v1",
    }
    for pid, expected_base_url in expected_base_urls.items():
        assert pid in mgr.providers, f"{pid} missing from api.byok_routes catalog"
        cfg = mgr.providers[pid]
        assert cfg.api_key_env_var == "OPENCODE_API_KEY"
        assert cfg.base_url == expected_base_url


def test_byok_endpoints_catalog_lists_opencode():
    from core.byok_endpoints import BYOKManager as EndpointBYOKManager

    mgr = EndpointBYOKManager()
    for pid in ("opencode", "opencode-go"):
        assert pid in mgr.providers, f"{pid} missing from core.byok_endpoints catalog"


def test_status_and_store_accept_opencode_ids():
    """The API Keys page flow: status must not 404 and a stored key must
    register (the old catalog raised ValueError in store_tenant_api_key)."""
    from api.byok_routes import BYOKManager

    mgr = BYOKManager()
    for pid in ("opencode", "opencode-go"):
        status = mgr.get_tenant_provider_status("tenant_test", pid, db=None)
        assert status["has_api_keys"] is False  # nothing stored in test env

        key_id = mgr.store_tenant_api_key("tenant_test", pid, "sk-test-opencode-12345678")
        assert key_id
        assert mgr.get_tenant_api_key("tenant_test", pid, db=None) == "sk-test-opencode-12345678"

        status = mgr.get_tenant_provider_status("tenant_test", pid, db=None)
        assert status["has_api_keys"] is True
        assert status["status"] == "active"


def test_handler_builds_opencode_alias_client_with_zen_base_url(monkeypatch):
    """A key stored under provider id "opencode" must produce a client
    pointed at the Zen gateway, not the OpenAI default."""
    monkeypatch.setenv("OPENCODE_API_KEY", "sk-test-opencode-12345678")
    from core.llm.byok_handler import BYOKHandler

    handler = BYOKHandler()
    client = handler.clients.get("opencode")
    assert client is not None, "opencode client should build from the env key"
    base = str(getattr(client, "base_url", ""))
    assert "opencode.ai/zen" in base
    assert "opencode-go" in handler.env_key_providers
    assert "opencode" in handler.env_key_providers
