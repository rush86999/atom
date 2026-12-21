"""Real synthetic callback, durable qualification review and one model dispatch."""
import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

from api import approvals_routes
from core import database, execution_state_manager, workflow_endpoints, workflow_engine
from core import workflow_event_worker, workflow_qualification_profile, workflow_qualification_recheck_entry
from core import workflow_qualification_recheck_service, workflow_qualification_strict_adapter
from core import workflow_qualification_runtime_assembly
from core.agents.workflow_blueprint import compile_blueprint
from core.llm.model_evidence_comparison import task_scope_digest
from core.models import AgentRegistry, User, WorkflowExecution, WorkflowModelQualificationEvidence
from core.workflow_blueprint_service import persist_blueprint
from tests.test_orch01_workflow_blueprint import _draft
from tests.test_workflow_event_source_http import http_world, setup_source
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


def test_generated_source_callback_reaches_durable_qualification_review(http_world, monkeypatch):
    client, factory, source_provider, principal, _ = http_world
    agent_id = "synthetic-event-agent"
    compiled = compile_blueprint(_draft(mode="recurring_automation", nodes=[
        {"id": "incoming", "type": "trigger", "name": "Fictional event",
         "metadata": {"trigger_event": "message.created"}},
        {"id": "classify", "type": "agent", "name": "Classify fictional topic",
         "dependencies": ["incoming"],
         "action": {"kind": "compute", "service": "ai", "action": "classify_text"},
         "metadata": {"require_qualified_model": True, "categories": ["Billing", "Scheduling"]}},
    ]))
    with factory() as db:
        db.add(AgentRegistry(
            id=agent_id, name="Synthetic classifier", category="Operations", module_path="core.agents.queen_agent",
            class_name="QueenAgent", confidence_score=0.95, status="active", tenant_id="tenant",
            workspace_id="workspace", enabled=True, required_role_for_autonomy="team_lead",
        ))
        db.commit()
        view = persist_blueprint(
            db, compiled=compiled, tenant_id="tenant", workspace_id="workspace", user_id="owner",
            provenance={"requested_executor_agent_id": agent_id},
        )
        db.expunge_all()
    route = f"/api/v1/workflows/workflows/{view['workflow_id']}"
    deployed = client.post(route + "/deploy", json={"agent_id": agent_id, "definition_digest": view["definition_digest"]})
    assert deployed.status_code == 200, deployed.text
    _, callback, item = setup_source(client, source_provider)
    catalog = workflow_endpoints.load_workflows_strict()[0]
    bound = client.post(route + "/generated-event-binding", json={
        "expected_revision": workflow_endpoints._workflow_revision(catalog),
        "definition_digest": view["definition_digest"], "connection_id": "connection",
        "source": "outlook", "event_type": "message.created", "enabled": True, "text_field": "subject",
    })
    assert bound.status_code == 200, bound.text

    source_provider["subject"] = "Fictional billing subject"
    source_provider["message_body"] = {"contentType": "text", "content": "SYNTHETIC_UNSELECTED_FIELD"}
    source_provider["received_at"] = (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
    principal["signed_in"] = False
    first = client.post(callback, json={"value": [item]})
    assert first.status_code == 200 and first.json()["admitted"] == 1, first.text
    duplicate = client.post(callback, json={"value": [item]})
    assert duplicate.status_code == 200 and duplicate.json()["duplicates"] == 1, duplicate.text

    scratch_session = execution_state_manager.get_async_db_session

    @asynccontextmanager
    async def async_session():
        async with scratch_session() as session:
            try:
                yield session
                await session.commit()
            except BaseException:
                await session.rollback()
                raise

    for module in (database, approvals_routes, workflow_qualification_recheck_entry,
                   workflow_qualification_recheck_service, workflow_qualification_runtime_assembly):
        monkeypatch.setattr(module, "get_async_db_session", async_session)
    monkeypatch.setattr(workflow_qualification_recheck_service, "get_db_session", factory)
    monkeypatch.setattr(workflow_qualification_runtime_assembly, "get_db_session", factory)
    no_provider = AsyncMock(side_effect=AssertionError("proof is required before dispatch"))
    monkeypatch.setattr(workflow_qualification_strict_adapter, "qualified_classifier_response", no_provider)

    async def drain():
        engine = workflow_engine.WorkflowEngine()
        assert await workflow_event_worker.process_pending_event_executions_once(engine=engine) == 1
        await asyncio.gather(*list(engine._background_tasks))
        return engine

    asyncio.run(asyncio.wait_for(drain(), timeout=30))
    with factory() as db:
        row = db.query(WorkflowExecution).one()
        assert str(row.status).upper() == "PAUSED", (row.steps, sorted(json.loads(row.context)))
        execution_id = row.execution_id
        context = json.loads(row.context)
        approval_id = context["_atom_qualification_review"]["review_id"]
        digest = context["_atom_definition_binding"]["definition_digest"]
    no_provider.assert_not_awaited()

    # Use the mounted production approval route and a new engine instance.
    principal["signed_in"] = True
    client.app.include_router(approvals_routes.router)
    with factory() as db:
        reviewer = db.get(User, "owner")
        db.expunge(reviewer)
    client.app.dependency_overrides[approvals_routes.get_current_user] = lambda: reviewer
    monkeypatch.setattr(workflow_engine, "get_workflow_engine", lambda: workflow_engine.WorkflowEngine())
    endpoint = f"/api/agents/approvals/{approval_id}/qualification-decision"
    task_scope = {"task_policy": "Classify or abstain.", "decision_options": ["Billing", "Scheduling"],
                  "subject_field": "subject"}
    profile = {"rubric_version": "r1", "contract_version": "c1", "dataset_sha256": "b" * 64,
               "min_accuracy": 0.9, "task_scope": task_scope}
    monkeypatch.setattr(workflow_qualification_profile, "resolve_workflow_qualification_profile",
                        AsyncMock(return_value=profile))
    pending = client.post(endpoint, json={"decision": "recheck"})
    assert pending.status_code == 200, pending.text
    assert pending.json()["recheck"]["status"] == "pending_evidence", pending.text
    build = "gpt-4o-2024-08-06"
    now = datetime.now(timezone.utc)
    with factory() as db:
        db.add(WorkflowModelQualificationEvidence(
            id="synthetic-event-proof", tenant_id="tenant", workspace_id="workspace",
            workflow_id=view["workflow_id"], definition_digest=digest, classifier_step_id="classify",
            task_scope_digest=task_scope_digest(task_scope), benchmark_dataset_digest=profile["dataset_sha256"],
            rubric_version="r1", contract_version="c1", served_provider="openai", served_route="openai/gpt-4o",
            served_model="gpt-4o", served_model_build=build, observed_at=now - timedelta(minutes=1),
            expires_at=now + timedelta(hours=1), accuracy=0.99, passed=True,
        ))
        db.commit()
    dispatch = AsyncMock(return_value={
        "success": True, "content": '{"category":"Billing"}', "provider": "openai", "model": "gpt-4o",
        "response_model_identity": "verified", "response_model_build": build, "served_route": "openai/gpt-4o",
    })
    monkeypatch.setattr(workflow_qualification_strict_adapter, "qualified_classifier_response", dispatch)
    fresh = workflow_engine.WorkflowEngine()
    monkeypatch.setattr(workflow_engine, "get_workflow_engine", lambda: fresh)
    retry = client.post(endpoint, json={"decision": "recheck"})
    assert retry.status_code == 200 and retry.json()["recheck"]["status"] == "activated", retry.text

    async def settle():
        await asyncio.gather(*list(fresh._background_tasks))
        return await fresh.state_manager.get_execution_state(execution_id)

    final = client.portal.call(settle)
    assert final["status"] == "COMPLETED"
    assert final["outputs"]["classify"]["result"]["result"]["category"] == "Billing"
    assert final["outputs"]["incoming"]["execution_method"] == "durable_event_admission"
    dispatch.assert_awaited_once()
    assert "Fictional billing subject" in dispatch.call_args.kwargs["prompt"]
    assert "SYNTHETIC_UNSELECTED_FIELD" not in dispatch.call_args.kwargs["prompt"]
    assert all(method == "GET" or "/subscriptions" in url
               for method, url, _ in source_provider["calls"])
