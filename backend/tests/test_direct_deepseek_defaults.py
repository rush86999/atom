"""Regression tests for direct DeepSeek defaults.

The direct DeepSeek API serves ``deepseek-flash`` and ``deepseek-v4-pro``.
New direct setups and static tier defaults must use ``deepseek-flash`` so
callers are not silently upgraded to V4 Pro pricing.
"""

import os

os.environ.setdefault("TESTING", "1")

from api import byok_routes
from core import byok_endpoints
from core.llm.byok_handler import COST_EFFICIENT_MODELS, QueryComplexity


def _route_provider_defaults(monkeypatch):
    manager = byok_routes.BYOKManager.__new__(byok_routes.BYOKManager)
    manager.providers = {}
    monkeypatch.setattr(manager, "_save_configuration", lambda: None)
    manager._initialize_default_providers()
    return manager.providers


def _endpoint_provider_defaults(monkeypatch):
    manager = byok_endpoints.BYOKManager.__new__(byok_endpoints.BYOKManager)
    manager.providers = {}
    monkeypatch.setattr(manager, "_save_configuration", lambda: None)
    monkeypatch.setattr(manager, "update_provider_costs", lambda: None)
    manager._initialize_default_providers()
    return manager.providers


def test_route_setup_defaults_direct_deepseek_to_flash(monkeypatch):
    provider = _route_provider_defaults(monkeypatch)["deepseek"]

    assert provider.model == "deepseek-flash"
    assert provider.bundled_model_id == "deepseek-flash"
    assert "deepseek-flash" in provider.description
    assert "deepseek-v4-pro" in provider.description
    assert "DeepSeek-V3" not in provider.description
    assert "DeepSeek-R1" not in provider.description


def test_endpoint_setup_defaults_direct_deepseek_to_flash(monkeypatch):
    provider = _endpoint_provider_defaults(monkeypatch)["deepseek"]

    assert provider.model == "deepseek-flash"
    assert provider.bundled_model_id == "deepseek-flash"
    assert provider.name == "DeepSeek"
    assert "deepseek-flash" in provider.description
    assert "deepseek-v4-pro" in provider.description
    assert "Commoditized" not in provider.description


def test_direct_deepseek_static_tiers_all_use_flash():
    tiers = COST_EFFICIENT_MODELS["deepseek"]

    assert set(tiers) == set(QueryComplexity)
    assert {tiers[level] for level in QueryComplexity} == {"deepseek-flash"}
