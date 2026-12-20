"""Competing callers must not duplicate synthetic model work."""
import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from core.database import get_db_session
from core.models import AgentExecution, WorkflowModelQualificationEvidence
from core.workflow_qualification_campaign_persistence import complete_workflow_qualification_campaign
from tests.test_workflow_public_approval_flow import public_world
from tests.test_workflow_qualification_campaign_probe import (
    BUILD, DATASET, MODEL, PROVIDER, registered, reply,
)


@pytest.mark.asyncio
async def test_campaign_claim_precedes_calls_and_commits_audit_with_evidence(public_world):
    reached_model = asyncio.Event()
    release_model = asyncio.Event()
    submitted = []
    profile = registered()
    binding = {
        "tenant_id": public_world["tenant_id"],
        "workspace_id": public_world["workspace_id"],
        "workflow_id": public_world["workflow_id"],
        "definition_digest": "a" * 64,
        "classifier_step_id": "classifier",
    }

    async def classify(**request):
        index = len(submitted)
        submitted.append(request)
        if index == 0:
            reached_model.set()
            await release_model.wait()
        return reply(("Billing", "Scheduling", None)[index])

    arguments = {
        "trusted_campaign_id": public_world["workflow_id"] + "-concurrent",
        "binding": binding, "profile": profile, "dataset": DATASET,
        "provider": PROVIDER, "model": MODEL, "expected_build": BUILD,
        "classify_case": classify, "get_current_profile": AsyncMock(return_value=profile),
        "utc_now": lambda: datetime(2026, 12, 19, 23, tzinfo=timezone.utc),
        "expires_after": timedelta(days=1),
    }
    first = asyncio.create_task(complete_workflow_qualification_campaign(**arguments))
    try:
        await asyncio.wait_for(reached_model.wait(), timeout=5)
        with get_db_session() as db:
            row = db.query(AgentExecution).filter_by(
                tenant_id=public_world["tenant_id"], triggered_by="workflow_qualification_campaign",
            ).one()
            assert row.status == "running"
        duplicate = await asyncio.wait_for(
            complete_workflow_qualification_campaign(**arguments), timeout=5,
        )
        assert duplicate is None
        assert len(submitted) == 1
        release_model.set()
        result = await first
        assert result["passed"] is True
        assert len(submitted) == len(DATASET["cases"])
        with get_db_session() as db:
            row = db.query(AgentExecution).filter_by(
                tenant_id=public_world["tenant_id"], triggered_by="workflow_qualification_campaign",
            ).one()
            evidence = db.get(WorkflowModelQualificationEvidence, result["id"])
            assert row.status == "completed"
            assert row.metadata_json["evidence_id"] == str(evidence.id)
            assert row.metadata_json["case_results"] == [
                {"id": case["id"], "correct": True} for case in DATASET["cases"]
            ]
            assert all(case["text"] not in str(row.metadata_json) for case in DATASET["cases"])
    finally:
        release_model.set()
        await asyncio.gather(first, return_exceptions=True)
        with get_db_session() as db:
            db.query(WorkflowModelQualificationEvidence).filter_by(
                workflow_id=public_world["workflow_id"],
            ).delete()
            db.query(AgentExecution).filter_by(
                tenant_id=public_world["tenant_id"], triggered_by="workflow_qualification_campaign",
            ).delete()
            db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [TimeoutError, asyncio.CancelledError])
async def test_interrupted_campaign_never_automatically_retries(public_world, failure):
    profile = registered()
    binding = {
        "tenant_id": public_world["tenant_id"],
        "workspace_id": public_world["workspace_id"],
        "workflow_id": public_world["workflow_id"],
        "definition_digest": "a" * 64,
        "classifier_step_id": "classifier",
    }
    classify = AsyncMock(side_effect=failure("fictional provider text"))
    arguments = {
        "trusted_campaign_id": public_world["workflow_id"] + "-interrupted",
        "binding": binding, "profile": profile, "dataset": DATASET,
        "provider": PROVIDER, "model": MODEL, "expected_build": BUILD,
        "classify_case": classify, "get_current_profile": AsyncMock(return_value=profile),
        "utc_now": lambda: datetime(2026, 12, 19, 23, tzinfo=timezone.utc),
        "expires_after": timedelta(days=1),
    }
    try:
        if failure is asyncio.CancelledError:
            with pytest.raises(asyncio.CancelledError):
                await complete_workflow_qualification_campaign(**arguments)
        else:
            assert await complete_workflow_qualification_campaign(**arguments) is None
        assert await complete_workflow_qualification_campaign(**arguments) is None
        classify.assert_awaited_once()
        with get_db_session() as db:
            row = db.query(AgentExecution).filter_by(
                tenant_id=public_world["tenant_id"], triggered_by="workflow_qualification_campaign",
            ).one()
            assert row.status == ("running" if failure is asyncio.CancelledError else "failed")
            assert "fictional provider text" not in str(row.metadata_json)
            assert not db.query(WorkflowModelQualificationEvidence).filter_by(
                workflow_id=public_world["workflow_id"],
            ).count()
    finally:
        with get_db_session() as db:
            db.query(AgentExecution).filter_by(
                tenant_id=public_world["tenant_id"], triggered_by="workflow_qualification_campaign",
            ).delete()
            db.commit()


@pytest.mark.asyncio
async def test_campaign_rolls_back_evidence_if_final_audit_fails(public_world, monkeypatch):
    from core import workflow_qualification_campaign_persistence as persistence

    profile = registered()
    binding = {
        "tenant_id": public_world["tenant_id"],
        "workspace_id": public_world["workspace_id"],
        "workflow_id": public_world["workflow_id"],
        "definition_digest": "a" * 64,
        "classifier_step_id": "classifier",
    }
    classify = AsyncMock(side_effect=[reply("Billing"), reply("Scheduling"), reply(None)])
    arguments = {
        "trusted_campaign_id": public_world["workflow_id"] + "-audit-rollback",
        "binding": binding, "profile": profile, "dataset": DATASET,
        "provider": PROVIDER, "model": MODEL, "expected_build": BUILD,
        "classify_case": classify, "get_current_profile": AsyncMock(return_value=profile),
        "utc_now": lambda: datetime(2026, 12, 19, 23, tzinfo=timezone.utc),
        "expires_after": timedelta(days=1),
    }
    delegate = persistence.finalize_campaign

    async def fail_after_writing(*args, **kwargs):
        await delegate(*args, **kwargs)
        raise RuntimeError("synthetic audit commit failure")

    monkeypatch.setattr(persistence, "finalize_campaign", fail_after_writing)
    try:
        with pytest.raises(RuntimeError, match="synthetic audit commit failure"):
            await complete_workflow_qualification_campaign(**arguments)
        assert await complete_workflow_qualification_campaign(**arguments) is None
        assert classify.await_count == len(DATASET["cases"])
        with get_db_session() as db:
            row = db.query(AgentExecution).filter_by(
                tenant_id=public_world["tenant_id"], triggered_by="workflow_qualification_campaign",
            ).one()
            assert row.status == "running"
            assert "evidence_id" not in row.metadata_json
            assert not db.query(WorkflowModelQualificationEvidence).filter_by(
                workflow_id=public_world["workflow_id"],
            ).count()
    finally:
        with get_db_session() as db:
            db.query(WorkflowModelQualificationEvidence).filter_by(
                workflow_id=public_world["workflow_id"],
            ).delete()
            db.query(AgentExecution).filter_by(
                tenant_id=public_world["tenant_id"], triggered_by="workflow_qualification_campaign",
            ).delete()
            db.commit()


@pytest.mark.asyncio
async def test_campaign_claim_cannot_finalize_with_different_identity(public_world):
    from core.database import get_async_db_session
    from core.workflow_qualification_campaign_admission import (
        CampaignConflictError, claim_campaign, finalize_campaign,
    )

    campaign_id = "fixture-guard:" + public_world["workflow_id"]
    identity = {
        "tenant_id": public_world["tenant_id"], "workspace_id": public_world["workspace_id"],
        "workflow_id": public_world["workflow_id"], "definition_digest": "a" * 64,
        "classifier_step_id": "classifier", "task_scope_digest": "b" * 64,
        "benchmark_dataset_digest": "c" * 64, "rubric_version": "r1", "contract_version": "c1",
        "served_provider": PROVIDER, "served_route": f"{PROVIDER}/{MODEL}",
        "served_model": MODEL, "served_model_build": BUILD,
    }
    now = datetime(2026, 12, 19, 23, tzinfo=timezone.utc)
    try:
        async with get_async_db_session() as db:
            assert await claim_campaign(db, campaign_id=campaign_id, identity=identity, now=now)
        for field in ("workspace_id", "definition_digest", "served_model_build"):
            with pytest.raises(CampaignConflictError):
                async with get_async_db_session() as db:
                    await finalize_campaign(
                        db, campaign_id=campaign_id, identity={**identity, field: "different"},
                        now=now, evidence_id=None, case_results=[],
                    )
        with get_db_session() as db:
            row = db.get(AgentExecution, campaign_id)
            assert row.status == "running"
            assert row.metadata_json == identity
            assert row.completed_at is None
    finally:
        with get_db_session() as db:
            db.query(AgentExecution).filter_by(id=campaign_id).delete()
            db.commit()
