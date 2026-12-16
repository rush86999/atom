"""Focused tests for the spreadsheet_selection capability profile."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from core.llm.capability_profiles import (
    get_profile,
    parse_evidence_rows,
    resolve_capability_profile,
    select_profile_candidates,
)

SHEET_LABELS = (
    "sheet dataset NL→SQL",
    "sheet dataset aggregate selection",
)


def _candidate(provider, model, quality, cost):
    return {
        "provider": provider,
        "model": model,
        "quality": quality,
        "cost": cost,
        "context_window": 32768,
        "supports_structured": True,
        "supports_tools": True,
    }


def _feedback_row(
    profile,
    model_id,
    *,
    provider="fast",
    workspace="ws-a",
    tenant="t-a",
    success=False,
    failure_kind="semantic_failure",
    feedback_id=None,
):
    features = {
        "capability_profile": profile.name,
        "profile_version": profile.version,
        "workspace_id": workspace,
        "tenant_id": tenant,
        "route_provider": provider,
        "failure_kind": failure_kind,
        "business_outcome": "succeeded" if success else "failed",
    }
    return {
        "feedback_id": feedback_id,
        "tenant_id": tenant,
        "model_id": model_id,
        "success": success,
        "quality_satisfied": success,
        "actual_latency_ms": 1000,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "prompt_features": features,
    }


@pytest.mark.parametrize("label", SHEET_LABELS)
def test_sheet_labels_select_spreadsheet_profile_for_nl2sql(label):
    profile = resolve_capability_profile(task_type="nl2sql", log_label=label)
    assert profile == get_profile("spreadsheet_selection")
    assert profile.name == "spreadsheet_selection"
    assert profile.version == "2026-12-15.1"
    assert profile.min_quality == 85
    assert profile.policy == "quality_critical"
    assert profile.preference == "economy"
    assert profile.allow_cost_relaxation is False
    assert profile.allow_escalation is False


def test_freeform_nl2sql_without_sheet_label_is_unchanged():
    assert resolve_capability_profile(task_type="nl2sql") is None
    assert resolve_capability_profile(
        task_type="nl2sql", log_label="freeform nl2sql") is None


def test_explicit_profile_overrides_registry_label():
    assert resolve_capability_profile(
        explicit="document_drafting",
        task_type="nl2sql",
        log_label="sheet dataset NL→SQL",
    ) == get_profile("document_drafting")
    assert resolve_capability_profile(
        explicit="spreadsheet_selection",
        log_label="unrelated log label",
    ) == get_profile("spreadsheet_selection")
    with pytest.raises(ValueError):
        resolve_capability_profile(explicit="unknown_profile")


def test_unrelated_callers_are_not_mapped_to_spreadsheet_selection():
    assert resolve_capability_profile(
        log_label="document drafting") == get_profile("document_drafting")
    assert resolve_capability_profile(
        task_type="nl2sql", log_label="document drafting"
    ) == get_profile("document_drafting")
    assert resolve_capability_profile(
        task_type="nl2sql", log_label="sheet dataset export") is None


def test_below_floor_route_is_not_relaxed_or_fallen_back_to():
    profile = get_profile("spreadsheet_selection")
    cheap_below = _candidate("fast", "flash", 84, 0.5)
    qualified = _candidate("premium", "pro", 85, 5.0)
    selection = select_profile_candidates(profile, [cheap_below, qualified])
    assert selection["outcome"] == "selected"
    assert [c["model"] for c in selection["ranked"]] == ["pro"]
    assert selection["excluded"] == [
        {"route": "fast/flash", "reasons": ["below_quality_prior"]}
    ]

    only_below = select_profile_candidates(profile, [cheap_below])
    assert only_below["outcome"] == "no_suitable"
    assert only_below["ranked"] == []
    assert only_below["excluded"][0]["reasons"] == ["below_quality_prior"]


def test_economy_chooses_eligible_cheaper_route():
    profile = get_profile("spreadsheet_selection")
    selection = select_profile_candidates(
        profile,
        [
            _candidate("premium", "pro", 99, 9.0),
            _candidate("fast", "flash", 85, 1.0),
        ],
    )
    assert selection["outcome"] == "selected"
    assert selection["preference"] == "economy"
    assert [c["model"] for c in selection["ranked"]] == ["flash", "pro"]


def test_same_workspace_spreadsheet_failures_exclude_cheap_route():
    profile = get_profile("spreadsheet_selection")
    rows = [
        _feedback_row(
            profile, "flash", success=True, failure_kind="",
            feedback_id="sheet-ok"),
        _feedback_row(profile, "flash", feedback_id="sheet-fail-1"),
        _feedback_row(profile, "flash", feedback_id="sheet-fail-2"),
    ]
    evidence = parse_evidence_rows(
        rows, profile, workspace_id="ws-a", tenant_id="t-a")
    assert evidence["fast/flash"]["samples"] == 3
    assert evidence["fast/flash"]["successes"] == 1

    selection = select_profile_candidates(
        profile,
        [
            _candidate("fast", "flash", 95, 1.0),
            _candidate("premium", "pro", 95, 5.0),
        ],
        evidence=evidence,
    )
    assert selection["outcome"] == "selected"
    assert [c["model"] for c in selection["ranked"]] == ["pro"]
    assert any(
        item["route"] == "fast/flash"
        and "measured_failure_rate" in item["reasons"]
        for item in selection["excluded"]
    )


def test_unrelated_drafting_failures_stay_out_of_spreadsheet_evidence():
    profile = get_profile("spreadsheet_selection")
    drafting = get_profile("document_drafting")
    rows = [
        _feedback_row(drafting, "flash", feedback_id="draft-fail-1"),
        _feedback_row(drafting, "flash", feedback_id="draft-fail-2"),
        _feedback_row(drafting, "flash", feedback_id="draft-fail-3"),
        _feedback_row(
            profile, "flash", workspace="ws-b",
            feedback_id="other-workspace-fail"),
    ]
    evidence = parse_evidence_rows(
        rows, profile, workspace_id="ws-a", tenant_id="t-a")
    assert evidence == {}

    selection = select_profile_candidates(
        profile,
        [
            _candidate("fast", "flash", 90, 1.0),
            _candidate("premium", "pro", 95, 5.0),
        ],
        evidence=evidence,
    )
    assert selection["outcome"] == "selected"
    assert [c["model"] for c in selection["ranked"]] == ["flash", "pro"]
    assert selection["excluded"] == []
