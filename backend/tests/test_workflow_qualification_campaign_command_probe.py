"""Operator CLI scope, preview, and replay against an isolated workflow."""
import json
from unittest.mock import AsyncMock

import pytest

from core import workflow_endpoints
from core.database import get_async_db_session, get_db_session
from core.execution_state_manager import ExecutionStateManager
from core.models import AgentExecution, WorkflowModelQualificationEvidence
from core.workflow_engine import _classify_text_request
from core.workflow_qualification_atomic_pause import create_pause
from tests.test_workflow_public_approval_flow import public_world
from tests.test_workflow_qualification_atomic_pause_probe import _clean_reviews, identity
from tests.test_workflow_qualification_campaign_probe import DATASET, registered, reply


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["none", "workflow", "provider_policy"])
async def test_operator_campaign_previews_then_scores_once(public_world, monkeypatch, tmp_path, capsys, change):
    from core import workflow_qualification_campaign_driver as driver
    from core.workflow_qualification_campaign_command import main

    scope = identity(public_world)
    step_id, workflow_id = "fictional-classifier", public_world["workflow_id"]
    categories = ["Billing", "Scheduling"]
    provider, model, build = "openai", "gpt-4o", "gpt-4o-2024-08-06"
    workflow = {
        "id": workflow_id,
        "steps": [{
            "id": step_id, "service": "ai", "action": "classify_text",
            "require_qualified_model": True,
            "parameters": {"text": "Fictional business request", "categories": categories},
        }],
    }
    monkeypatch.setattr(workflow_endpoints, "load_workflows_strict", lambda: [workflow])
    digest = workflow_endpoints._workflow_revision(workflow)
    profile = registered()
    registry = tmp_path / "registered.json"
    registry.write_text(json.dumps({
        "schema": "atom-employee-benchmark-registry-1",
        "workflow_classifier_profiles": [{
            **profile, "enabled": True, "tenant_id": scope["tenant_id"],
            "workspace_id": scope["workspace_id"], "workflow_id": workflow_id,
            "definition_digest": digest, "classifier_step_id": step_id,
        }],
    }))
    monkeypatch.setenv("ATOM_EMPLOYEE_BENCHMARK_FILE", str(registry))
    dataset = tmp_path / "fixture.json"
    dataset.write_text(json.dumps(DATASET))
    owner = ExecutionStateManager()
    run = await owner.create_execution(workflow_id, {}, identity=scope, definition_digest=digest)
    await owner.update_execution_status(run, "RUNNING")
    state = await owner.get_execution_state(run)
    async with get_async_db_session() as db:
        assert await create_pause(
            db, execution_id=run, expected_version=state["version"], step_id=step_id,
            definition_digest=digest, generation=1, reason="evidence_missing",
        )

    responses = iter(
        reply(case["category"], provider=provider, model=model,
              response_model_build=build, served_route=f"{provider}/{model}")
        for case in DATASET["cases"]
    )

    async def classify(*args, **kwargs):
        response = next(responses)
        if change == "workflow":
            workflow["name"] = "Changed during scoring"
        elif change == "provider_policy":
            monkeypatch.setenv("ATOM_LLM_PROVIDER_POLICY", '{"mode":"selected","allowed_providers":[]}')
        return response

    calls = AsyncMock(side_effect=classify)
    monkeypatch.setattr(driver, "get_llm_service", lambda **_: object())
    monkeypatch.setattr(driver, "qualified_classifier_response", calls)
    args = [
        "--execution-id", run, "--provider", provider, "--model", model, "--expected-build", build,
        "--campaign-id", workflow_id + "-operator", "--dataset", str(dataset),
    ]

    def read_counts():
        with get_db_session() as db:
            campaigns = db.query(AgentExecution).filter_by(
                tenant_id=scope["tenant_id"], triggered_by="workflow_qualification_campaign",
            ).count()
            proofs = db.query(WorkflowModelQualificationEvidence).filter_by(workflow_id=workflow_id).count()
        return campaigns, proofs

    try:
        assert await main(args) == 0
        assert read_counts() == (0, 0)
        calls.assert_not_awaited()
        dataset.write_text(json.dumps({"cases": [dict(DATASET["cases"][0], text="Changed fixture")]}))
        assert await main([*args, "--execute"]) != 0
        assert read_counts() == (0, 0)
        calls.assert_not_awaited()
        dataset.write_text(json.dumps(DATASET))
        if change != "none":
            assert await main([*args, "--execute"]) != 0
            assert read_counts() == (1, 0)
            calls.assert_awaited_once()
            assert await main([*args, "--execute"]) != 0
            calls.assert_awaited_once()
            assert (await owner.get_execution_state(run))["status"] == "PAUSED"
            return
        assert await main([*args, "--execute"]) == 0
        assert read_counts() == (1, 1)
        assert calls.await_count == 3
        for attempted, case in zip(calls.await_args_list, DATASET["cases"], strict=True):
            messages, expected_categories, error = _classify_text_request({
                "text": case["text"], "categories": categories,
            })
            assert error is None
            assert attempted.kwargs["prompt"] == messages[0]["content"]
            assert attempted.kwargs["system_instruction"] is None
            assert attempted.kwargs["categories"] == tuple(expected_categories)
            assert attempted.kwargs["expected_build"] == build
            assert "category" not in attempted.kwargs
        assert await main([*args, "--execute"]) == 0
        assert calls.await_count == 3 and read_counts() == (1, 1)
        assert (await owner.get_execution_state(run))["status"] == "PAUSED"
        transcript = capsys.readouterr()
        for case in DATASET["cases"]:
            assert case["text"] not in transcript.out + transcript.err
    finally:
        _clean_reviews(public_world)
        with get_db_session() as db:
            db.query(AgentExecution).filter_by(
                tenant_id=scope["tenant_id"], triggered_by="workflow_qualification_campaign",
            ).delete()
            db.query(WorkflowModelQualificationEvidence).filter_by(workflow_id=workflow_id).delete()
            db.commit()
