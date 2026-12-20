"""Run a compiled, persisted generated classifier with actual durable state."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from ai.workflow_scheduler import WorkflowScheduler
from core import workflow_endpoints, workflow_qualification_strict_adapter
from core.agents.workflow_blueprint import compile_blueprint
from core.database import get_db_session
from core.llm.model_evidence_comparison import task_scope_digest
from core.models import Workflow, WorkflowModelQualificationEvidence
from core.workflow_blueprint_service import persist_blueprint
from core.workflow_engine import WorkflowEngine, get_workflow_engine
from tests.test_orch01_workflow_blueprint import _draft
from tests.test_workflow_public_approval_flow import (
    _app, _wait_execution_for_workflow, _wait_status, public_world,
)
from tests.test_workflow_qualification_atomic_pause_probe import _clean_reviews, identity


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["manual", "scheduled"])
async def test_canonical_qualified_workflow_runs_to_a_review(public_world, monkeypatch, source):
    scope = identity(public_world)
    classifier = {
        "id": "classify", "type": "agent", "name": "Classify fictional message",
        "action": {"kind": "compute", "service": "ai", "action": "classify_text"},
        "metadata": {"require_qualified_model": True, "categories": ["Billing", "Scheduling"]},
    }
    nodes = [classifier]
    mode = "one_off"
    if source == "scheduled":
        mode = "recurring_automation"
        classifier["dependencies"] = ["start"]
        nodes.insert(0, {"id": "start", "type": "trigger", "name": "Fictional schedule",
                         "metadata": {"schedule": "0 9 * * *"}})
    compiled = compile_blueprint(_draft(mode=mode, nodes=nodes))
    compiled["workflow_id"] = public_world["workflow_id"]
    with get_db_session() as db:
        view = persist_blueprint(db, compiled=compiled, **scope)
    deployment = {"canonical_workflow_id": view["workflow_id"], "definition_digest": view["definition_digest"],
                  "tenant_id": scope["tenant_id"], "workspace_id": scope["workspace_id"]}
    catalog = workflow_endpoints._project_blueprint_to_catalog(view, deployment=deployment)
    monkeypatch.setattr(workflow_endpoints, "load_workflows_strict", lambda: [catalog])
    provider = AsyncMock(side_effect=AssertionError("no qualification means no model dispatch"))
    monkeypatch.setattr(workflow_qualification_strict_adapter, "qualified_classifier_response", provider)
    inputs = {"message": "Fictional billing request"}
    evidence_id = "generated-recheck-fixture-" + view["workflow_id"]
    previous_loader = workflow_endpoints.load_workflows
    workflow_endpoints.load_workflows = lambda: [catalog]
    try:
        if source == "manual":
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=_app(public_world)), base_url="http://test",
            ) as client:
                response = await client.post(f"/workflows/{view['workflow_id']}/execute", json=inputs)
                assert response.status_code == 200, response.text
                execution_id = response.json()["execution_id"]
        else:
            await WorkflowScheduler._execute_generated_job(
                catalog, inputs, authorized=True, actor_user_id=scope["user_id"],
            )
            execution_id = await _wait_execution_for_workflow(view["workflow_id"])
        paused = await _wait_status(get_workflow_engine().state_manager, execution_id, "PAUSED", timeout=8)
        assert paused["input_data"]["message"] == inputs["message"]
        assert paused["steps"]["classify"]["status"] == "PAUSED"
        assert paused["context"]["_atom_qualification_review"]["review_id"]
        provider.assert_not_awaited()
        approval = paused["context"]["_atom_qualification_review"]["review_id"]
        digest = paused["context"]["_atom_definition_binding"]["definition_digest"]
        endpoint = f"/api/agents/approvals/{approval}/qualification-decision"
        task_scope = {
            "task_policy": "Classify or abstain.",
            "decision_options": ["Billing", "Scheduling"],
            "subject_field": "message",
        }
        profile = {
            "rubric_version": "r1", "contract_version": "c1", "dataset_sha256": "b" * 64,
            "min_accuracy": 0.9, "task_scope": task_scope,
        }
        from core import workflow_qualification_profile
        monkeypatch.setattr(
            workflow_qualification_profile, "resolve_workflow_qualification_profile",
            AsyncMock(return_value=profile),
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app(public_world)), base_url="http://test",
        ) as client:
            from core.workflow_qualification_campaign_command import _prepare

            saved_digest = catalog["deployment"]["definition_digest"]
            catalog["deployment"]["definition_digest"] = "a" * 64
            stale = await client.post(endpoint, json={"decision": "recheck"})
            assert stale.status_code == 200, stale.text
            assert stale.json()["recheck"]["status"] == "pending_definition", stale.text
            assert await _prepare(execution_id) is None
            provider.assert_not_awaited()
            catalog["deployment"]["definition_digest"] = saved_digest

            binding, categories = await _prepare(execution_id)
            assert binding["definition_digest"] == digest
            assert binding["workflow_id"] == view["workflow_id"]
            assert categories == ["Billing", "Scheduling"]
            pending = await client.post(endpoint, json={"decision": "recheck"})
            assert pending.status_code == 200, pending.text
            assert pending.json()["recheck"]["status"] == "pending_evidence", pending.text
            provider.assert_not_awaited()
            build = "gpt-4o-2024-08-06"
            now = datetime.now(timezone.utc)
            with get_db_session() as db:
                db.add(WorkflowModelQualificationEvidence(
                    id=evidence_id, tenant_id=scope["tenant_id"], workspace_id=scope["workspace_id"],
                    workflow_id=view["workflow_id"], definition_digest=digest, classifier_step_id="classify",
                    task_scope_digest=task_scope_digest(task_scope),
                    benchmark_dataset_digest=profile["dataset_sha256"],
                    rubric_version="r1", contract_version="c1", served_provider="openai",
                    served_route="openai/gpt-4o", served_model="gpt-4o", served_model_build=build,
                    observed_at=now - timedelta(minutes=1), expires_at=now + timedelta(hours=1),
                    accuracy=0.99, passed=True,
                ))
                db.commit()
            qualified = AsyncMock(return_value={
                "success": True, "content": '{"category":"Billing"}', "provider": "openai",
                "model": "gpt-4o", "response_model_build": build,
                "response_model_identity": "verified", "served_route": "openai/gpt-4o",
            })
            monkeypatch.setattr(workflow_qualification_strict_adapter, "qualified_classifier_response", qualified)
            fresh_engine = WorkflowEngine()
            import core.workflow_engine as engine_module
            monkeypatch.setattr(engine_module, "get_workflow_engine", lambda: fresh_engine)
            retry = await client.post(endpoint, json={"decision": "recheck"})
            assert retry.status_code == 200, retry.text
            assert retry.json()["recheck"]["status"] == "activated", retry.text
            done = await _wait_status(fresh_engine.state_manager, execution_id, "COMPLETED", timeout=8)
            assert done["outputs"]["classify"]["result"]["result"]["category"] == "Billing"
            assert "_atom_qualification_active_recheck" not in done["context"]
            qualified.assert_awaited_once()
    finally:
        workflow_endpoints.load_workflows = previous_loader
        _clean_reviews(public_world)
        with get_db_session() as db:
            db.query(WorkflowModelQualificationEvidence).filter_by(id=evidence_id).delete()
            db.query(Workflow).filter_by(id=view["workflow_id"]).delete()
            db.commit()
