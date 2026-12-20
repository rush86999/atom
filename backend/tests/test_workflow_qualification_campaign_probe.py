"""Score a frozen fictional workload without sending provider traffic."""
import copy
from datetime import datetime, timezone
from hashlib import sha256
import json
from unittest.mock import AsyncMock

import pytest

pytestmark = pytest.mark.asyncio
BINDING = {
    "tenant_id": "fixture-tenant", "workspace_id": "fixture-workspace",
    "workflow_id": "fixture-workflow", "definition_digest": "a" * 64,
    "classifier_step_id": "classifier",
}
DATASET = {"cases": [
    {"id": "billing", "text": "Fictional duplicate invoice", "category": "Billing"},
    {"id": "scheduling", "text": "Fictional appointment change", "category": "Scheduling"},
    {"id": "mixed", "text": "Fictional mixed payment and appointment request", "category": None},
]}
PROVIDER = "fixture-provider"
MODEL = "fixture-model"
BUILD = "fixture-model-2026-12-01"


def registered(dataset=DATASET, **changes):
    digest = sha256(json.dumps(dataset, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {
        "dataset_sha256": digest, "rubric_version": "r1", "contract_version": "c1",
        "min_accuracy": 1.0,
        "task_scope": {
            "task_policy": "Classify or abstain.", "decision_options": ["Billing", "Scheduling"],
            "subject_field": "message",
        },
        **changes,
    }


def reply(category, **changes):
    return {
        "success": True, "content": json.dumps({"category": category}),
        "provider": PROVIDER, "model": MODEL, "response_model_identity": "verified",
        "response_model_build": BUILD, "served_route": f"{PROVIDER}/{MODEL}",
        **changes,
    }


async def run(classify, *, dataset=DATASET, profile=None, current=None):
    from core.workflow_qualification_campaign import run_workflow_classifier_campaign

    profile = profile or registered(dataset)
    return await run_workflow_classifier_campaign(
        binding=dict(BINDING), profile=copy.deepcopy(profile), dataset=copy.deepcopy(dataset),
        provider=PROVIDER, model=MODEL, expected_build=BUILD,
        classify_case=classify,
        get_current_profile=AsyncMock(return_value=profile if current is None else current),
        utc_now=lambda: datetime(2026, 12, 19, 19, tzinfo=timezone.utc),
    )


def evidence(outcome):
    if isinstance(outcome, dict):
        return outcome.get("evidence")
    return getattr(outcome, "evidence", None)


async def test_frozen_campaign_uses_actual_results_and_no_answer_leak():
    responses = [reply("Billing"), reply("Scheduling"), reply(None)]
    classify = AsyncMock(side_effect=responses)
    outcome = await run(classify)
    record = evidence(outcome)
    assert record is not None
    assert record["passed"] is True and record["accuracy"] == 1.0
    assert record["served_model_build"] == BUILD
    assert classify.await_count == len(DATASET["cases"])
    for call, case in zip(classify.await_args_list, DATASET["cases"]):
        assert call.kwargs.get("text") == case["text"]
        assert call.kwargs["expected_build"] == BUILD
        assert {"category", "expected_category", "answer", "case"}.isdisjoint(call.kwargs)


async def test_tampered_or_oversize_datasets_do_not_call_provider():
    tampered = copy.deepcopy(DATASET)
    tampered["cases"][0]["text"] = "Unregistered changed text"
    classify = AsyncMock()
    outcome = await run(classify, dataset=tampered, profile=registered(DATASET))
    assert evidence(outcome) is None
    over_cap = {"cases": DATASET["cases"] + [
        {"id": f"extra-{i}", "text": "Fictional extra case", "category": "Billing"}
        for i in range(15)
    ]}
    assert evidence(await run(classify, dataset=over_cap)) is None
    classify.assert_not_awaited()


async def test_guessing_on_ambiguous_case_cannot_pass_at_lower_accuracy_threshold():
    classify = AsyncMock(side_effect=[reply("Billing"), reply("Scheduling"), reply("Billing")])
    result = evidence(await run(classify, profile=registered(min_accuracy=0.5)))
    assert result is not None and result["passed"] is False


async def test_wrong_served_build_or_revoked_profile_does_not_issue_material():
    wrong = AsyncMock(return_value=reply("Billing", response_model_build="different-build"))
    assert evidence(await run(wrong)) is None
    assert wrong.await_count == 1
    classify = AsyncMock(side_effect=[reply("Billing"), reply("Scheduling"), reply(None)])
    assert evidence(await run(classify, current={**registered(), "contract_version": "changed"})) is None
    assert classify.await_count == 3


async def test_campaign_cannot_certify_labels_that_runtime_would_reject():
    classify = AsyncMock(side_effect=[reply("billing"), reply("Scheduling"), reply(None)])
    record = evidence(await run(classify))
    assert record is not None
    assert record["passed"] is False
    assert record["accuracy"] == 2 / 3
