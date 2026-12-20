"""Run a qualified classifier through real admission and reviewer recheck."""
from copy import deepcopy
import json
"""The actual Approvals endpoint can resume a frozen synthetic workflow."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from core import workflow_endpoints
from core.database import get_db_session
from core.llm.model_evidence_comparison import task_scope_digest
from core.models import WorkflowModelQualificationEvidence
from core.workflow_engine import get_workflow_engine
from tests.test_workflow_event_trigger_dispatch import admitted
from tests.test_workflow_public_approval_flow import _app, _wait_status, public_world
from tests.test_workflow_qualification_atomic_pause_probe import _clean_reviews, identity


@pytest.mark.asyncio
@pytest.mark.parametrize("source, category", [("manual", "Billing"), ("event", "Billing"), ("event", None)])
async def test_qualified_classifier_preserves_branches_after_recheck(public_world, monkeypatch, source, category):
    from core import workflow_qualification_profile, workflow_qualification_strict_adapter

    engine = get_workflow_engine()
    manager = engine.state_manager
    workflow_id = public_world["workflow_id"]
    scope = identity(public_world)
    categories = ["Billing", "Scheduling"]
    step_id = "classify-fixture"
    workflow = {
        "id": workflow_id, "name": "Synthetic projected classifier",
        "nodes": [{
            "id": step_id, "title": "Classify", "type": "action",
            "config": {
                "service": "ai", "action": "classify_text",
                "require_qualified_model": True,
                "parameters": {"text": "${input.message}", "categories": categories},
            },
        }],
        "connections": [],
    }
    monkeypatch.setattr(workflow_endpoints, "load_workflows_strict", lambda: [workflow])
    first_call = AsyncMock(side_effect=AssertionError("no proof should mean no model call"))
    monkeypatch.setattr(workflow_qualification_strict_adapter, "qualified_classifier_response", first_call)
    if source == "event":
        from core.workflow_event_admission import payload_digest

        _, fixture = admitted()
        admission = fixture["context"]["_atom_event_admission"]
        event = fixture["input_data"]["event"]
        event.update(tenant_id=scope["tenant_id"], workspace_id=scope["workspace_id"],
                     owner_id=scope["user_id"], payload={"message": "Fictional invoice query"})
        workflow["nodes"].insert(0, admission["workflow_snapshot"]["nodes"][0])
        workflow["nodes"][1]["config"]["parameters"]["text"] = "${input.event.payload.message}"
        workflow["connections"] = [{"id": "trigger-classify", "source": "trigger", "target": step_id}]
        for branch, prefix in [("matched", ""), ("abstained", "not ")]:
            variable = "${" + step_id + ".result.result.matched}"
            workflow["nodes"].append({
                "id": branch, "title": branch, "type": "action",
                "config": {"service": "workflow_notification", "action": "notify_caller",
                           "parameters": {"title": branch, "message": "Synthetic workflow test"}},
            })
            workflow["connections"].append({
                "id": f"classify-{branch}", "source": step_id, "target": branch,
                "condition": prefix + variable,
            })
        run = f"evt_generated_projection_{uuid4().hex}"
        admission.update(
            execution_id=run, workflow_id=workflow_id, workflow_snapshot=deepcopy(workflow),
            tenant_id=scope["tenant_id"], workspace_id=scope["workspace_id"], owner_id=scope["user_id"],
            payload_digest=payload_digest(event["payload"]),
        )
        reserved, created = await manager.reserve_event_execution(
            workflow_id, {"event": event}, execution_id=run, identity=scope, admission=admission,
        )
        assert created
        assert await engine.launch_reserved_event_execution(
            run, reserved, AsyncMock(return_value=True),
        )
    else:
        run = await engine.start_workflow(deepcopy(workflow), {"message": "Fictional invoice query"}, scope=scope)
    paused = await _wait_status(manager, run, "PAUSED", timeout=8)
    approval = paused["context"]["_atom_qualification_review"]["review_id"]
    digest = workflow_endpoints._workflow_revision(workflow)
    first_call.assert_not_awaited()
    if source == "event":
        assert paused["outputs"]["trigger"]["execution_method"] == "durable_event_admission"
        monkeypatch.setattr(workflow_endpoints, "load_workflows_strict", lambda: [])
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
        "success": True, "content": json.dumps({"category": category}), "provider": "openai",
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
            assert finished["outputs"][step_id]["result"]["result"]["category"] == category
            assert "_atom_qualification_active_recheck" not in finished["context"]
            provider.assert_awaited_once()
            if source == "event":
                expected = "matched" if category is not None else "abstained"
                assert set(finished["outputs"]) == {"trigger", step_id, expected}
                assert finished["outputs"]["trigger"] == paused["outputs"]["trigger"]
                assert finished["context"]["_atom_event_admission"]["workflow_snapshot"] == workflow
    finally:
        _clean_reviews(public_world)
        with get_db_session() as db:
            db.query(WorkflowModelQualificationEvidence).filter_by(id=evidence_id).delete()
            db.commit()
