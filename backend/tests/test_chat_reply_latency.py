import pytest


@pytest.mark.parametrize(
    ("profile", "requires_structured", "expected_first_model"),
    [
        # Plain-text chat_reply does not need the structured-only latency gate.
        ("chat_reply", False, "flash"),
        # Structured calls still gate out the slow structured route.
        ("chat_reply", True, "expensive"),
        ("employee_adaptive_planning", True, "expensive"),
    ],
)
def test_production_bpc_interactive_structured_latency_gate(
        monkeypatch, profile, requires_structured, expected_first_model):
    """Structured-only latency gates structured calls, not plain chat_reply."""
    from unittest.mock import MagicMock, patch

    from core.llm import byok_handler
    from core.llm.byok_handler import QueryComplexity
    from core.llm.interactive_context import (
        mark_interactive_chat, reset_interactive_chat)
    from tests.test_bpc_frontier_reserved_gate import _handler_cm

    monkeypatch.setattr(
        byok_handler, "_MODEL_STRUCTURED_LATENCY",
        {"fast/flash": 31.16})
    monkeypatch.setenv("ATOM_INTERACTIVE_STRUCTURED_MAX_SECONDS", "25")

    fetcher = MagicMock()
    fetcher.pricing_cache = {
        "flash": {
            "litellm_provider": "fast", "input_cost_per_token": 1e-7,
            "output_cost_per_token": 1e-7, "max_input_tokens": 32768,
            "max_output_tokens": 8192,
            "supports_tools": True, "supports_structured": True,
        },
        "expensive": {
            "litellm_provider": "frontier", "input_cost_per_token": 2e-6,
            "output_cost_per_token": 2e-6, "max_input_tokens": 32768,
            "max_output_tokens": 8192,
            "supports_tools": True, "supports_structured": True,
        },
    }
    qualities = {"flash": 90, "expensive": 90}
    token = mark_interactive_chat()
    try:
        with _handler_cm() as handler:
            handler.provider_policy = None
            handler.clients = {"fast": MagicMock(), "frontier": MagicMock()}
            handler.env_key_providers = {"fast", "frontier"}
            handler.excluded_models = set()
            handler.cache_router.calculate_effective_cost = MagicMock(
                side_effect=lambda model, provider, estimated_tokens,
                turn_index=0, **kw: fetcher.pricing_cache[model][
                    "input_cost_per_token"] * estimated_tokens)
            with patch(
                    "core.llm.byok_handler."
                    "get_pricing_fetcher_initialized_sync",
                    return_value=fetcher), patch(
                    "core.llm.byok_handler.get_quality_score",
                    side_effect=lambda model: qualities.get(model, 0)):
                ranked = list(handler.get_ranked_providers(
                    QueryComplexity.MODERATE, None, True, "free", False,
                    requires_tools=False,
                    requires_structured=requires_structured,
                    estimated_tokens=3000,
                    capability_profile=profile))
    finally:
        reset_interactive_chat(token)

    providers = {"flash": "fast", "expensive": "frontier"}
    assert ranked, "controlled pool must produce a route"
    assert ranked[0] == (
        providers[expected_first_model], expected_first_model), ranked
    if expected_first_model == "expensive":
        assert all(model != "flash" for _, model in ranked), ranked
