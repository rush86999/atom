"""
Round 62 — BYOK admin config load: unknown fields brick the whole store
(Red-Green-Refactor).

api/byok_routes.BYOKManager._load_configuration does `AIProviderConfig(**p_data)`
and `APIKey(**k_data)` with NO field filtering — a single unknown field in the
shared config/keys files (e.g. `tenant_id` written by the runtime manager, or
`supports_vision` from an older version) raises TypeError and the ENTIRE
provider/key store silently fails to load. The sibling manager
(core/byok_endpoints) filters to known dataclass fields; the admin manager
does not.

Fix: mirror the field-filtering pattern.
"""

import json

import pytest


def _setup(monkeypatch, tmp_path):
    import api.byok_routes as mod

    config = tmp_path / "byok_config.json"
    keys = tmp_path / "byok_keys.json"
    monkeypatch.setattr(mod, "BYOK_CONFIG_FILE", str(config))
    monkeypatch.setattr(mod, "BYOK_KEYS_FILE", str(keys))
    monkeypatch.setattr(mod, "BYOK_ENC_KEY_FILE", str(tmp_path / "byok_encryption_key"))
    monkeypatch.delenv("BYOK_ENCRYPTION_KEY", raising=False)
    import api.byok_routes as m2

    m2._byok_manager = None
    return config, keys


class TestByokConfigForwardCompat:
    def test_provider_with_extra_fields_still_loads(self, monkeypatch, tmp_path):
        config, keys = _setup(monkeypatch, tmp_path)
        config.write_text(json.dumps({"providers": [{
            "id": "custom-provider-x",
            "name": "CustomX",
            "description": "Custom provider",
            "api_key_env_var": "CUSTOM_X_KEY",
            "base_url": "https://custom.example/v1",
            "model": "custom-model",
            "cost_per_token": 0.001,
            "supported_tasks": ["chat"],
            "max_requests_per_minute": 60,
            "rate_limit_window": 60,
            "is_active": True,
            "requires_encryption": True,
            "reasoning_level": "high",
            "supports_vision": True,  # unknown field from an older version
        }]}))
        keys.write_text(json.dumps({"keys": {}}))

        from api.byok_routes import BYOKManager

        m = BYOKManager()
        assert "custom-provider-x" in m.providers, (
            "a single unknown provider field bricked the whole config load"
        )
        assert m.providers["custom-provider-x"].name == "CustomX"

    def test_keys_with_extra_fields_still_load(self, monkeypatch, tmp_path):
        config, keys = _setup(monkeypatch, tmp_path)
        config.write_text(json.dumps({"providers": []}))
        from datetime import datetime

        keys.write_text(json.dumps({"keys": {
            "openai_default_production": {
                "provider_id": "openai",
                "key_name": "default",
                "encrypted_key": "gAAAAAxyz",
                "key_hash": "deadbeef",
                "created_at": datetime.utcnow().isoformat(),
                "last_used": None,
                "is_active": True,
                "usage_count": 0,
                "environment": "production",
                "tenant_id": "tenant-1",  # written by the runtime manager
                "rotation_count": 3,  # unknown field from a future version
            }
        }}))

        from api.byok_routes import BYOKManager

        m = BYOKManager()
        assert "openai_default_production" in m.api_keys, (
            "a single unknown key field bricked the whole keys load"
        )

    def test_both_managers_load_each_others_keys(self, monkeypatch, tmp_path):
        """The shared keys store must round-trip across both managers."""
        config, keys = _setup(monkeypatch, tmp_path)
        import core.byok_endpoints as core_mod

        monkeypatch.setattr(core_mod, "BYOK_CONFIG_FILE", str(config))
        monkeypatch.setattr(core_mod, "BYOK_KEYS_FILE", str(keys))
        monkeypatch.setattr(core_mod, "BYOK_ENC_KEY_FILE", str(tmp_path / "byok_encryption_key"))

        from api.byok_routes import BYOKManager as AdminManager

        admin = AdminManager()
        key_id = admin.store_api_key("openai", "sk-cross-111", "default", "production")

        # Runtime manager loads the file the admin manager wrote
        from core.byok_endpoints import BYOKManager as RuntimeManager

        runtime = RuntimeManager()
        assert key_id in runtime.api_keys, (
            "runtime manager could not load keys written by the admin manager"
        )


def _setup_both(monkeypatch, tmp_path):
    import api.byok_routes as routes_mod
    import core.byok_endpoints as endpoints_mod

    config = tmp_path / "byok_config.json"
    keys = tmp_path / "byok_keys.json"
    enc = tmp_path / "byok_encryption_key"
    for mod in (routes_mod, endpoints_mod):
        monkeypatch.setattr(mod, "BYOK_CONFIG_FILE", str(config))
        monkeypatch.setattr(mod, "BYOK_KEYS_FILE", str(keys))
        monkeypatch.setattr(mod, "BYOK_ENC_KEY_FILE", str(enc))
    monkeypatch.delenv("BYOK_ENCRYPTION_KEY", raising=False)
    routes_mod._byok_manager = None
    return config, keys


def _manager_class(module_name):
    import importlib

    return importlib.import_module(module_name).BYOKManager


class TestBundledModelId:
    @pytest.mark.parametrize(
        "module_name, expected_openai_model",
        [
            ("api.byok_routes", "gpt-5.3"),
            ("core.byok_endpoints", "gpt-4o"),
        ],
    )
    def test_fresh_initialization_records_exact_default_model(
        self, monkeypatch, tmp_path, module_name, expected_openai_model
    ):
        config, _ = _setup_both(monkeypatch, tmp_path)
        manager = _manager_class(module_name)()

        assert manager.providers["openai"].model == expected_openai_model
        assert manager.providers["openai"].bundled_model_id == expected_openai_model
        assert all(
            p.bundled_model_id == p.model for p in manager.providers.values()
        )
        saved = json.loads(config.read_text())
        assert all(
            p["bundled_model_id"] == p["model"] for p in saved["providers"]
        )

    @pytest.mark.parametrize(
        "module_name, expected_openai_model",
        [
            ("api.byok_routes", "gpt-5.3"),
            ("core.byok_endpoints", "gpt-4o"),
        ],
    )
    def test_restart_preserves_bundled_model_id(
        self, monkeypatch, tmp_path, module_name, expected_openai_model
    ):
        config, _ = _setup_both(monkeypatch, tmp_path)
        manager_cls = _manager_class(module_name)
        manager_cls()

        saved = json.loads(config.read_text())
        for record in saved["providers"]:
            if record["id"] == "openai":
                record["model"] = "changed-active-model"
        config.write_text(json.dumps(saved))

        restarted = manager_cls()
        assert restarted.providers["openai"].model == "changed-active-model"
        assert (
            restarted.providers["openai"].bundled_model_id
            == expected_openai_model
        )
        resaved = json.loads(config.read_text())
        by_id = {p["id"]: p for p in resaved["providers"]}
        assert by_id["openai"]["bundled_model_id"] == expected_openai_model

    def test_cross_manager_roundtrip_preserves_bundled_model_id(
        self, monkeypatch, tmp_path
    ):
        config, _ = _setup_both(monkeypatch, tmp_path)
        from api.byok_routes import BYOKManager as AdminManager
        from core.byok_endpoints import BYOKManager as RuntimeManager

        admin = AdminManager()
        assert admin.providers["openai"].bundled_model_id == "gpt-5.3"

        runtime = RuntimeManager()
        assert runtime.providers["openai"].model == "gpt-5.3"
        assert runtime.providers["openai"].bundled_model_id == "gpt-5.3"
        assert runtime.providers["xai"].bundled_model_id == "grok-3-mini"

        runtime._save_configuration()
        saved = json.loads(config.read_text())
        by_id = {p["id"]: p for p in saved["providers"]}
        assert by_id["openai"]["bundled_model_id"] == "gpt-5.3"
        assert by_id["xai"]["bundled_model_id"] == "grok-3-mini"

        reloaded_admin = AdminManager()
        assert reloaded_admin.providers["openai"].bundled_model_id == "gpt-5.3"
        assert reloaded_admin.providers["xai"].bundled_model_id == "grok-3-mini"

    @pytest.mark.parametrize(
        "module_name, fresh_provider_id",
        [
            ("api.byok_routes", "deepseek"),
            ("core.byok_endpoints", "xai"),
        ],
    )
    def test_legacy_config_never_infers_bundled_model_id(
        self, monkeypatch, tmp_path, module_name, fresh_provider_id
    ):
        config, keys = _setup_both(monkeypatch, tmp_path)
        keys.write_text(json.dumps({"keys": {}}))
        config.write_text(json.dumps({"providers": [{
            "id": "openai",
            "name": "OpenAI",
            "description": "Legacy built-in entry",
            "api_key_env_var": "OPENAI_API_KEY",
            "model": "legacy-active-model",
        }]}))
        manager_cls = _manager_class(module_name)

        manager = manager_cls()
        assert manager.providers["openai"].model == "legacy-active-model"
        assert manager.providers["openai"].bundled_model_id is None
        fresh = manager.providers[fresh_provider_id]
        assert fresh.bundled_model_id == fresh.model

        saved = json.loads(config.read_text())
        by_id = {p["id"]: p for p in saved["providers"]}
        assert "bundled_model_id" in by_id["openai"]
        assert by_id["openai"]["bundled_model_id"] is None

        restarted = manager_cls()
        assert restarted.providers["openai"].bundled_model_id is None
