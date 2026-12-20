"""The actual Approvals endpoint can resume a frozen synthetic workflow."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from core import workflow_endpoints
from core.database import get_async_db_session, get_db_session
from core.llm.model_evidence_comparison import task_scope_digest
from core.models import WorkflowModelQualificationEvidence
from core.workflow_engine import get_workflow_engine
from core.workflow_qualification_atomic_pause import create_pause
from tests.test_workflow_event_trigger_dispatch import admitted
from tests.test_workflow_public_approval_flow import _app, _wait_status, public_world
from tests.test_workflow_qualification_atomic_pause_probe import _clean_reviews, identity


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["manual", "event"])
async def test_reviewer_post_resumes_saved_classifier_once(public_world, monkeypatch, source):
    from core import workflow_qualification_profile, workflow_qualification_strict_adapter

    engine = get_workflow_engine()
    manager = engine.state_manager
    workflow_id = public_world["workflow_id"]
    scope = identity(public_world)
    categories = ["Billing", "Scheduling"]
    step_id = "classify-fixture"
    workflow = {
        "id": workflow_id, "name": "Synthetic review continuation", "created_by": scope["user_id"],
        "steps": [{
            "id": step_id, "name": "Classify", "service": "ai", "action": "classify_text",
            "require_qualified_model": True, "sequence_order": 1,
            "parameters": {"text": "Fictional invoice query", "categories": categories},
        }],
    }
    if source == "event":
        trigger, fixture = admitted()
        admission = fixture["context"]["_atom_event_admission"]
        event = fixture["input_data"]["event"]
        run = f"evt_qualification_{uuid4().hex}"
        step_config = workflow.pop("steps")[0]
        workflow["nodes"] = [
            admission["workflow_snapshot"]["nodes"][0],
            {"id": step_id, "type": "action", "config": step_config},
        ]
        workflow["connections"] = [{"source": "trigger", "target": step_id}]
        event.update(tenant_id=scope["tenant_id"], workspace_id=scope["workspace_id"], owner_id=scope["user_id"])
        admission.update(
            execution_id=run, workflow_id=workflow_id, workflow_snapshot=workflow,
            tenant_id=scope["tenant_id"], workspace_id=scope["workspace_id"], owner_id=scope["user_id"],
        )
        reserved, created = await manager.reserve_event_execution(
            workflow_id, {"event": event}, execution_id=run, identity=scope, admission=admission,
        )
        assert created
        await manager.update_execution_status(run, "RUNNING")
        trigger_output = await engine._execute_dispatched_step(trigger, {}, reserved)
        await manager.update_step_status(run, "trigger", "COMPLETED", output=trigger_output)
        monkeypatch.setattr(workflow_endpoints, "load_workflows_strict", lambda: [])
    else:
        monkeypatch.setattr(workflow_endpoints, "load_workflows_strict", lambda: [workflow])
        run = await manager.create_execution(
            workflow_id, {}, identity=scope, definition_digest=workflow_endpoints._workflow_revision(workflow),
        )
        await manager.update_execution_status(run, "RUNNING")
    digest = workflow_endpoints._workflow_revision(workflow)
    before = await manager.get_execution_state(run)
    async with get_async_db_session() as db:
        approval = await create_pause(
            db, execution_id=run, expected_version=before["version"], step_id=step_id,
            definition_digest=digest, generation=1, reason="evidence_missing",
        )
    assert approval
    task_scope = {
        "task_policy": "Classify or abstain.", "decision_options": categories, "subject_field": "message",
    }
    profile = {
        "rubric_version": "r1", "contract_version": "c1", "dataset_sha256": "b" * 64,
        "min_accuracy": 0.9, "task_scope": task_scope,
    }
    monkeypatch.setattr(
        workflow_qualification_profile, "resolve_workflow_qualification_profile",
        AsyncMock(return_value=profile),
    )
    build = "gpt-4o-2024-08-06"
    provider = AsyncMock(return_value={
        "success": True, "content": '{"category":"Billing"}', "provider": "openai",
        "model": "gpt-4o", "response_model_build": build,
        "response_model_identity": "verified", "served_route": "openai/gpt-4o",
    })
    monkeypatch.setattr(workflow_qualification_strict_adapter, "qualified_classifier_response", provider)
    evidence_id = "public-review-proof-" + run
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(public_world)), base_url="http://test",
        ) as client:
            endpoint = f"/api/agents/approvals/{approval}/qualification-decision"
            pending = await client.post(endpoint, json={"decision": "recheck"})
            assert pending.status_code == 200, pending.text
            assert pending.json()["recheck"]["status"] == "pending_evidence"
            provider.assert_not_awaited()
            now = datetime.now(timezone.utc)
            with get_db_session() as db:
                db.add(WorkflowModelQualificationEvidence(
                    id=evidence_id, tenant_id=scope["tenant_id"], workspace_id=scope["workspace_id"],
                    workflow_id=workflow_id, definition_digest=digest, classifier_step_id=step_id,
                    task_scope_digest=task_scope_digest(task_scope),
                    benchmark_dataset_digest=profile["dataset_sha256"],
                    rubric_version="r1", contract_version="c1", served_provider="openai",
                    served_route="openai/gpt-4o", served_model="gpt-4o", served_model_build=build,
                    observed_at=now-timedelta(minutes=1), expires_at=now+timedelta(hours=1),
                    accuracy=0.99, passed=True,
                ))
                db.commit()
            retry = await client.post(endpoint, json={"decision": "recheck"})
            assert retry.status_code == 200, retry.text
            assert retry.json()["recheck"]["status"] == "activated"
            finished = await _wait_status(manager, run, "COMPLETED", timeout=8)
            assert finished["outputs"][step_id]["result"]["category"] == "Billing"
            assert "_atom_qualification_active_recheck" not in finished["context"]
            provider.assert_awaited_once()
            if source == "event":
                assert finished["outputs"]["trigger"] == trigger_output
                assert finished["context"]["_atom_event_admission"]["workflow_snapshot"] == workflow
    finally:
        _clean_reviews(public_world)
        with get_db_session() as db:
            db.query(WorkflowModelQualificationEvidence).filter_by(id=evidence_id).delete()
            db.commit()
