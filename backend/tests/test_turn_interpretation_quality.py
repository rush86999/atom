"""Routing and qualification tests for turn interpretation."""
from __future__ import annotations

import pytest

from core.llm.capability_profiles import (
    get_profile,
    resolve_capability_profile,
    select_profile_candidates,
)


def _candidate(provider, model, quality, cost, *, context=32768,
               structured=True, tools=True):
    return {
        "provider": provider, "model": model, "quality": quality,
        "cost": cost, "context_window": context,
        "supports_structured": structured, "supports_tools": tools,
    }


def test_turn_interpretation_profile_contract():
    profile = get_profile("turn_interpretation")
    assert profile.name == "turn_interpretation"
    assert profile.version == "2026-12-15.1"
    assert profile.min_quality == 80
    assert profile.policy == "quality_critical"
    assert profile.preference == "economy"
    assert profile.allow_cost_relaxation is False
    assert profile.allow_escalation is False
    assert profile.required_capabilities == ("structured",)
    assert profile.min_context_tokens == 8000
    assert profile.min_output_tokens == 512


@pytest.mark.parametrize("label", [
    "turn interpretation",
    "  TURN INTERPRETATION  ",
    "turn interpretation:",
    "turn interpretation:req-123",
    "Turn Interpretation:extraction-request",
    "turn interpretation:employee adaptation",
    "turn interpretation:alignment judge",
])
def test_turn_label_and_request_id_prefix_resolve_profile(label):
    profile = get_profile("turn_interpretation")
    assert resolve_capability_profile(log_label=label) is profile
    assert resolve_capability_profile(
        task_type="planning", log_label=label) is profile


def test_turn_label_wins_over_conflicting_task_type():
    profile = get_profile("turn_interpretation")
    assert resolve_capability_profile(
        task_type="extraction",
        log_label="turn interpretation:extraction") is profile


def test_explicit_profile_precedence_is_preserved():
    extraction = get_profile("extraction")
    turn = get_profile("turn_interpretation")
    assert resolve_capability_profile(
        explicit="extraction",
        task_type="planning",
        log_label="turn interpretation:req-123",
    ) is extraction
    assert resolve_capability_profile(
        explicit="turn_interpretation",
        task_type="employee_adaptive_planning",
        log_label="employee adaptation",
    ) is turn


def test_unrelated_labels_keep_existing_routing():
    assert resolve_capability_profile(
        log_label="knowledge extraction") is get_profile("extraction")
    assert resolve_capability_profile(
        log_label="extraction") is get_profile("extraction")
    assert resolve_capability_profile(
        log_label="employee adaptation") is get_profile(
            "employee_adaptive_planning")
    assert resolve_capability_profile(
        log_label="employee adaptation compact") is get_profile(
            "employee_adaptive_planning_compact")
    assert resolve_capability_profile(
        log_label="employee work proposal") is get_profile(
            "employee_evidence_selection")
    assert resolve_capability_profile(
        log_label="goal planning") is get_profile("goal_replanning")
    assert resolve_capability_profile(
        log_label="unrelated label",
        task_type="turn_interpretation") is get_profile(
            "turn_interpretation")


@pytest.mark.parametrize("label", [
    "turn interpretations",
    "turn interpretation summary",
    "prefix turn interpretation:req-123",
    "other turn interpretation:req-123",
    "turn_interpretation",
])
def test_lookalike_labels_do_not_select_turn_profile(label):
    assert resolve_capability_profile(log_label=label) is None


def test_cheap_below_floor_candidate_is_filtered_without_relaxation():
    profile = get_profile("turn_interpretation")
    selection = select_profile_candidates(
        profile,
        [
            _candidate("budget", "small", 79, 0.05),
            _candidate("value", "standard", 80, 1.0),
            _candidate("premium", "large", 95, 8.0),
        ])
    assert selection["outcome"] == "selected"
    assert [
        f"{c['provider']}/{c['model']}" for c in selection["ranked"]
    ] == ["value/standard", "premium/large"]
    assert selection["excluded"] == [{
        "route": "budget/small",
        "reasons": ["below_quality_prior"],
    }]


def test_economy_prefers_cheapest_qualified_route_not_a_brand():
    profile = get_profile("turn_interpretation")
    selection = select_profile_candidates(
        profile,
        [
            _candidate("premium", "large", 99, 12.0),
            _candidate("budget", "small", 80, 0.5),
        ])
    assert selection["outcome"] == "selected"
    assert [
        f"{c['provider']}/{c['model']}" for c in selection["ranked"]
    ] == ["budget/small", "premium/large"]


def test_all_weak_candidates_return_no_suitable():
    profile = get_profile("turn_interpretation")
    selection = select_profile_candidates(
        profile,
        [
            _candidate("budget", "tiny", 79, 0.01),
            _candidate("premium", "large", 62, 3.0),
        ])
    assert selection["outcome"] == "no_suitable"
    assert selection["ranked"] == []
    assert {entry["route"] for entry in selection["excluded"]} == {
        "budget/tiny", "premium/large"}
    assert all(
        entry["reasons"] == ["below_quality_prior"]
        for entry in selection["excluded"])
