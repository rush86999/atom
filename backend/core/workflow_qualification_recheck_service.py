"""Continue a recorded review using the saved workflow and current evidence."""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone

from core.database import get_async_db_session, get_db_session
from core.execution_state_manager import frozen_execution_identity
from core.llm.model_evidence_comparison import task_scope_digest
from core.llm.provider_policy import resolve_provider_policy
from core.workflow_qualification_event_binding import event_recheck_snapshot
from core.workflow_qualification_evidence_loader import load_workflow_candidate
from core.workflow_qualification_evidence_validator import evaluate_campaign_candidate
from core.workflow_qualification_preference import PREFERENCE_KEY
from core.workflow_qualification_recheck_activation import activate_recheck
from core.workflow_qualification_recheck_claim import claim_workflow_recheck
from core.workflow_qualification_recheck_coordinator import advance_approved_recheck
from core.workflow_qualification_recheck_entry import read_approved_recheck
from core.workflow_qualification_stored_selection import select_workflow_evidence


def resolve_qualification_catalog_graph(row, scope):
    """Reload canonical generated SQL material for both review and campaigns."""
    from core.workflow_blueprint_service import load_blueprint, project_qualified_classifier_graph
    from core.workflow_endpoints import _is_canonical_generated_workflow, _recompute_definition_digest

    if not _is_canonical_generated_workflow(row):
        return deepcopy(row)
    deployment = row["deployment"]
    workflow_id = row.get("id") or row.get("workflow_id")
    if (
        deployment.get("canonical_workflow_id") != workflow_id
        or deployment.get("tenant_id") != scope["tenant_id"]
        or deployment.get("workspace_id") != scope["workspace_id"]
    ):
        return None
    with get_db_session() as db:
        view = load_blueprint(
            db, workflow_id=workflow_id, tenant_id=scope["tenant_id"],
            workspace_id=scope["workspace_id"],
        )
    if not view or view.get("execution_ready") is not True:
        return None
    digest = view.get("definition_digest")
    if not digest or digest != deployment.get("definition_digest") or digest != _recompute_definition_digest(view):
        return None
    try:
        return project_qualified_classifier_graph(view)
    except ValueError:
        return None


async def request_workflow_recheck(approval_id, reviewer_id):
    from core.workflow_endpoints import (
        WorkflowStoreUnreadable, _resolve_workflow_steps, _workflow_revision, load_workflows_strict,
    )
    from core.workflow_engine import _validate_classify_text_categories, get_workflow_engine
    from core.workflow_qualification_profile import resolve_workflow_qualification_profile

    engine = get_workflow_engine()

    async def read_approved(action_id):
        return await read_approved_recheck(action_id, reviewer_id)

    async def resolve_plan(state):
        is_event = state["execution_id"].startswith("evt_")
        if is_event:
            current = await engine.state_manager.get_execution_state(state["execution_id"])
            if not current or current["status"] != "PAUSED" or current["version"] != state["version"]:
                return None
            workflow = event_recheck_snapshot(
                current, execution_id=state["execution_id"], workflow_id=state["workflow_id"],
                required_digest=state["definition_digest"], revision=_workflow_revision,
            )
            if workflow is None:
                return None
            try:
                engine._reserved_event_policy_owner(state["execution_id"], workflow, current)
                normalized = await engine._project_admitted_event_graph(deepcopy(workflow), current)
            except (TypeError, ValueError):
                return None
            digest = state["definition_digest"]
        else:
            try:
                rows = [
                    row for row in load_workflows_strict()
                    if (row.get("id") or row.get("workflow_id")) == state["workflow_id"]
                ]
            except WorkflowStoreUnreadable:
                return None
            if len(rows) != 1 or rows[0].get("_template_catalog"):
                return None
            workflow = resolve_qualification_catalog_graph(rows[0], state["scope"])
            if workflow is None:
                return None
            digest = _workflow_revision(workflow)
            if digest != state["definition_digest"]:
                return None
            workflow.setdefault("id", state["workflow_id"])
            normalized = workflow
        steps = [step for step in _resolve_workflow_steps(normalized) if step.get("id") == state["step_id"]]
        if len(steps) != 1:
            return None
        step = steps[0]
        if (step.get("service"), step.get("action")) != ("ai", "classify_text"):
            return None
        if step.get(PREFERENCE_KEY) is not True:
            return None
        return {"workflow": workflow, "definition_digest": digest, "step_id": step["id"], "step": step}

    async def current_proof(state, plan):
        run = await engine.state_manager.get_execution_state(state["execution_id"])
        scope = state["scope"]
        if (
            not run or run["status"] != "PAUSED" or run["version"] != state["version"]
            or frozen_execution_identity(run["input_data"]) != scope
        ):
            return None
        parameters = engine._resolve_parameters(plan["step"].get("parameters", {}), run)
        categories, error = _validate_classify_text_categories(parameters.get("categories"))
        if error:
            return None
        binding = {
            **scope, "execution_id": state["execution_id"], "workflow_id": state["workflow_id"],
            "definition_digest": plan["definition_digest"], "classifier_step_id": plan["step_id"],
        }
        profile = await resolve_workflow_qualification_profile(binding, categories)
        if profile is None:
            return None
        lookup = {
            key: binding[key] for key in (
                "tenant_id", "workspace_id", "workflow_id", "definition_digest", "classifier_step_id",
            )
        }
        lookup.update({key: profile[key] for key in ("dataset_sha256", "rubric_version", "contract_version")})
        lookup["task_scope_digest"] = task_scope_digest(profile["task_scope"])
        policy = resolve_provider_policy(workspace_id=scope["workspace_id"], tenant_id=scope["tenant_id"])
        with get_db_session() as db:
            return select_workflow_evidence(
                db, binding=lookup, task_scope=profile["task_scope"], now=datetime.now(timezone.utc),
                min_accuracy=profile["min_accuracy"], policy=policy,
                load_candidate=load_workflow_candidate, evaluate_candidate=evaluate_campaign_candidate,
            )

    async def transition(operation, state, proof):
        async with get_async_db_session() as db:
            return await operation(
                db, execution_id=state["execution_id"], review_id=state["review_id"],
                expected_version=state["version"], current_definition_digest=state["definition_digest"],
                current_evidence=proof,
            )

    async def claim(state, proof):
        return await transition(claim_workflow_recheck, state, proof)

    async def activate(state, proof):
        return await transition(activate_recheck, state, proof)

    async def launch(execution_id, workflow):
        task = asyncio.create_task(engine._run_execution(execution_id, workflow))
        engine._background_tasks.add(task)
        task.add_done_callback(engine._background_tasks.discard)
        return True

    return await advance_approved_recheck(
        approval_id=approval_id, read_approved=read_approved, resolve_plan=resolve_plan,
        current_proof=current_proof, claim=claim, activate=activate, launch=launch,
    )
