"""Fictional campaign results are stored and replayed from the durable DB."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from core.database import get_db_session
from core.models import WorkflowModelQualificationEvidence
from tests.test_workflow_public_approval_flow import public_world
from tests.test_workflow_qualification_campaign_probe import (
    BUILD, DATASET, MODEL, PROVIDER, registered, reply,
)

pytestmark = pytest.mark.asyncio


async def test_completed_campaign_reuses_one_stored_evidence_record(public_world):
    from core.workflow_qualification_campaign_persistence import complete_workflow_qualification_campaign

    profile = registered()
    binding = {
        "tenant_id": public_world["tenant_id"], "workspace_id": public_world["workspace_id"],
        "workflow_id": public_world["workflow_id"], "definition_digest": "a" * 64,
        "classifier_step_id": "classifier",
    }
    classify = AsyncMock(side_effect=[reply("Billing"), reply("Scheduling"), reply(None)])
    arguments = {
        "trusted_campaign_id": public_world["workflow_id"] + "-fixture-campaign", "binding": binding,
        "profile": profile, "dataset": DATASET, "provider": PROVIDER, "model": MODEL, "expected_build": BUILD,
        "classify_case": classify, "get_current_profile": AsyncMock(return_value=profile),
        "utc_now": lambda: datetime(2026, 12, 19, 23, tzinfo=timezone.utc),
        "expires_after": timedelta(days=1),
    }
    try:
        first = await complete_workflow_qualification_campaign(**arguments)
        assert first
        with get_db_session() as db:
            matching = db.query(WorkflowModelQualificationEvidence).filter_by(
                workflow_id=public_world["workflow_id"],
            ).one()
            assert matching.passed is True
            assert matching.accuracy == 1.0
            assert matching.benchmark_dataset_digest == profile["dataset_sha256"]
            assert matching.served_model_build == BUILD
            evidence_id = matching.id
        second = await complete_workflow_qualification_campaign(**arguments)
        assert second
        assert classify.await_count == 3
        with get_db_session() as db:
            assert db.query(WorkflowModelQualificationEvidence).filter_by(
                workflow_id=public_world["workflow_id"],
            ).one().id == evidence_id
    finally:
        with get_db_session() as db:
            db.query(WorkflowModelQualificationEvidence).filter_by(
                workflow_id=public_world["workflow_id"],
            ).delete()
            db.commit()
