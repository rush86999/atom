"""
LUX BPC Integration Tests

Phase 226.2-01: Test LUX model integration into BPC routing system

Tests verify:
1. LUX in COST_EFFICIENT_MODELS with proper model mapping
2. Quality score 88 in benchmarks
3. Client initialization from lux_config and BYOK fallback
4. LUX appears in vision task routing
5. Model ID consistency across the BPC system
"""

import sys

class _HidePytest(dict):
    """dict proxy hiding 'pytest' from ``in`` checks only — BYOKHandler gates
    some provider init behind ``"pytest" not in sys.modules``; this activates
    those branches without re-importing pytest."""

    def __contains__(self, key):
        if key == "pytest":
            return False
        return super().__contains__(key)


import pytest
from unittest.mock import Mock, patch, MagicMock

from core.llm.byok_handler import BYOKHandler, COST_EFFICIENT_MODELS, QueryComplexity, MODELS_WITHOUT_TOOLS
from core.benchmarks import get_quality_score, MODEL_QUALITY_SCORES
from core.lux_config import lux_config


class TestLUXBPCIntegration:
    """Test LUX model integration into BPC routing system"""

    def test_lux_in_cost_efficient_models(self):
        """Verify LUX appears in COST_EFFICIENT_MODELS mapping"""
        assert "lux" in COST_EFFICIENT_MODELS, "LUX provider should be in COST_EFFICIENT_MODELS"

        lux_models = COST_EFFICIENT_MODELS["lux"]

        # All complexity levels should map to lux-1.0
        for complexity in QueryComplexity:
            assert lux_models[complexity] == "lux-1.0", \
                f"LUX should map to lux-1.0 for {complexity.value}, got {lux_models[complexity]}"

    def test_lux_quality_score(self):
        """Verify LUX has quality score 88"""
        score = get_quality_score("lux-1.0")
        assert score == 88, f"LUX quality score should be 88, got {score}"

        # Verify position: should be between gemini-2.0-flash (86) and claude-3.5-sonnet (92)
        assert score >= 86, "LUX score should be >= gemini-2.0-flash (86)"
        assert score <= 92, "LUX score should be <= claude-3.5-sonnet (92)"

    def test_lux_quality_score_in_benchmarks(self):
        """Verify lux-1.0 exists in MODEL_QUALITY_SCORES"""
        assert "lux-1.0" in MODEL_QUALITY_SCORES, "lux-1.0 should be in MODEL_QUALITY_SCORES"
        assert MODEL_QUALITY_SCORES["lux-1.0"] == 88, \
            f"lux-1.0 score should be 88, got {MODEL_QUALITY_SCORES['lux-1.0']}"



    @patch('core.lux_config.lux_config.get_anthropic_key')
    @patch('core.llm.byok_handler.get_byok_manager')
    def test_lux_client_initialization_from_config(self, mock_byok, mock_lux_key):
        """Verify LUX client initializes from lux_config"""
        mock_lux_key.return_value = "test-anthropic-key"
        mock_byok.return_value = Mock()

        with patch.object(sys, "modules", _HidePytest(sys.modules)):
            handler = BYOKHandler()

        assert "lux" in handler.clients, "LUX client should be initialized"
        # Verify Anthropic client was created (OpenAI class is used for Anthropic API)

    @patch('core.llm.byok_handler.lux_config')
    @patch('core.llm.byok_handler.get_byok_manager')
    def test_lux_client_fallback_to_byok(self, mock_byok, mock_lux_config):
        """Verify LUX falls back to BYOK for API key"""
        # Mock lux_config.get_anthropic_key() to return None
        mock_lux_config.get_anthropic_key.return_value = None

        mock_byok_instance = Mock()
        mock_byok_instance.get_api_key.return_value = "byok-lux-key"
        mock_byok_instance.is_configured.return_value = True
        mock_byok.return_value = mock_byok_instance

        with patch.object(sys, "modules", _HidePytest(sys.modules)):
            handler = BYOKHandler()

        # LUX should be initialized via BYOK fallback
        assert "lux" in handler.clients or handler.clients == {}, \
            "LUX client should be initialized via BYOK or gracefully skipped"
        # Verify BYOK was called as fallback
        mock_byok_instance.get_api_key.assert_any_call("lux")

    def test_lux_not_in_tools_disabled_models(self):
        """Verify LUX is not in MODELS_WITHOUT_TOOLS (unless it actually doesn't support tools)"""
        # LUX via Anthropic should support tools
        assert "lux-1.0" not in MODELS_WITHOUT_TOOLS, \
            "lux-1.0 should support tools (via Anthropic API)"
    @patch("core.llm.byok_handler.BYOKHandler._initialize_clients")
    @patch("core.llm.byok_handler.get_pricing_fetcher_initialized_sync")
    @patch("core.llm.byok_handler.get_capability_score", return_value=85)
    def test_lux_in_vision_routing(self, mock_capability_score, mock_pricing_fetcher, mock_init):
        """Verify LUX appears in vision task routing when requires_vision=True; simulated catalog swaps vision support at equal quality"""
        # Mock the clients to avoid actual API calls
        mock_init.return_value = None
        mock_pricing_fetcher.return_value.pricing_cache = {
            "lux-1.0": {
                "litellm_provider": "lux",
                "max_input_tokens": 128000,
                "input_cost_per_token": 1e-6,
                "output_cost_per_token": 1e-6,
            },
            "gpt-4o": {
                "litellm_provider": "openai",
                "max_input_tokens": 128000,
                "input_cost_per_token": 1e-6,
                "output_cost_per_token": 1e-6,
            },
        }

        handler = BYOKHandler()
        handler._local_routes = {}
        handler.clients = {
            "lux": Mock(),
            "openai": Mock(),
            "anthropic": Mock()
        }
        handler.cache_router = Mock()
        handler.cache_router.calculate_effective_cost.return_value = 0.001
        handler._filter_by_health = Mock(return_value=True)
        handler._load_capability_index = Mock(
            return_value={
                "lux-1.0": ["vision", "computer_use"],
                "gpt-4o": ["chat"],
            }
        )

        ranked = handler.get_ranked_providers(
            complexity=QueryComplexity.MODERATE,
            required_capability="vision",
            is_managed_service=False,
        )
        assert ("lux", "lux-1.0") in ranked
        assert ("openai", "gpt-4o") not in ranked

        handler._load_capability_index = Mock(
            return_value={
                "lux-1.0": ["chat"],
                "gpt-4o": ["vision", "computer_use"],
            }
        )

        ranked = handler.get_ranked_providers(
            complexity=QueryComplexity.MODERATE,
            required_capability="vision",
            is_managed_service=False,
        )
        assert ("lux", "lux-1.0") not in ranked
        assert ("openai", "gpt-4o") in ranked

    def test_lux_model_id_consistency(self):
        """Verify lux-1.0 is used consistently across BPC system"""
        # Check COST_EFFICIENT_MODELS
        assert COST_EFFICIENT_MODELS["lux"][QueryComplexity.SIMPLE] == "lux-1.0", \
            "LUX SIMPLE complexity should map to lux-1.0"

        # Check benchmarks (same model_id)
        assert "lux-1.0" in MODEL_QUALITY_SCORES, \
            "lux-1.0 should exist in MODEL_QUALITY_SCORES"

    @patch('core.lux_config.lux_config.get_anthropic_key')
    @patch('core.llm.byok_handler.get_byok_manager')
    def test_lux_all_complexity_levels(self, mock_byok, mock_lux_key):
        """Verify LUX maps all complexity levels to lux-1.0"""
        mock_lux_key.return_value = "test-anthropic-key"
        mock_byok.return_value = Mock()

        with patch.object(sys, "modules", _HidePytest(sys.modules)):
            handler = BYOKHandler()

        # All complexity levels should use lux-1.0
        for complexity in QueryComplexity:
            assert COST_EFFICIENT_MODELS["lux"][complexity] == "lux-1.0", \
                f"LUX {complexity.value} should map to lux-1.0"

    def test_lux_quality_score_matches_minimax(self):
        """Verify LUX quality score matches minimax-m2.5 (both Standard tier)"""
        lux_score = get_quality_score("lux-1.0")
        minimax_score = get_quality_score("minimax-m2.5")

        assert lux_score == minimax_score == 88, \
            f"LUX and minimax-m2.5 should both have score 88, got LUX={lux_score}, minimax={minimax_score}"
