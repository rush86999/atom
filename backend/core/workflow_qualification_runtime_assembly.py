"""Bind workflow classifier qualification to persisted execution and model evidence."""
from copy import deepcopy
import logging

from core.database import get_async_db_session, get_db_session
from core.execution_state_manager import frozen_execution_identity
from core.llm.model_evidence_comparison import task_scope_digest
from core.llm.provider_policy import resolve_provider_policy
from core.workflow_qualification_atomic_pause import create_pause
from core.workflow_qualification_recheck_dispatch import claim_recheck_dispatch
from core.workflow_qualification_recheck_runtime import make_qualification_recheck_callbacks
from core.workflow_qualification_runtime_service import evaluate_workflow_classifier_qualification
from core.workflow_qualification_stored_selection import select_workflow_evidence

logger = logging.getLogger(__name__)


async def run_workflow_qualification(
    *, binding, messages, categories, resolve_profile, read_state,
    load_candidate, evaluate_candidate, classify_once, notify_after_commit=None,
):
    scope = {key: binding[key] for key in ("tenant_id", "workspace_id", "user_id")}
    definition = {key: binding[key] for key in ("execution_id", "workflow_id", "definition_digest")}

    async def current_run():
        state = await read_state(binding["execution_id"])
        if (
            not isinstance(state, dict)
            or state.get("status") != "RUNNING"
            or any(state.get(key) != definition[key] for key in ("execution_id", "workflow_id"))
            or (state.get("context") or {}).get("_atom_definition_binding") != definition
            or frozen_execution_identity(state.get("input_data")) != scope
            or type(state.get("version")) is not int
        ):
            return None
        return state

    async def profile_for(current, options):
        return deepcopy(await resolve_profile(current, options))

    async def lookup(_binding, profile, now):
        if await current_run() is None or await resolve_profile(binding, categories) != profile:
            return None
        task_scope = profile["task_scope"]
        lookup_binding = {
            key: binding[key]
            for key in ("tenant_id", "workspace_id", "workflow_id", "definition_digest", "classifier_step_id")
        }
        lookup_binding.update({
            "task_scope_digest": task_scope_digest(task_scope),
            **{key: profile[key] for key in ("dataset_sha256", "rubric_version", "contract_version")},
        })
        policy = resolve_provider_policy(workspace_id=scope["workspace_id"], tenant_id=scope["tenant_id"])
        with get_db_session() as db:
            selected = select_workflow_evidence(
                db, binding=lookup_binding, task_scope=task_scope, now=now,
                min_accuracy=profile["min_accuracy"], policy=policy,
                load_candidate=load_candidate, evaluate_candidate=evaluate_candidate,
            )
        return selected if await current_run() is not None else None

    async def classify(**request):
        if "caller_deadline" in binding:
            request["caller_deadline"] = binding["caller_deadline"]
        return await classify_once(**request)

    async def write_pause(_binding, reason, *, expected_version, generation):
        async with get_async_db_session() as db:
            review_id = await create_pause(
                db, execution_id=binding["execution_id"], expected_version=expected_version,
                step_id=binding["classifier_step_id"], definition_digest=binding["definition_digest"],
                generation=generation, reason=reason,
            )
        if review_id and notify_after_commit is not None:
            try:
                await notify_after_commit(binding, review_id, reason)
            except Exception:
                logger.warning("Qualification review saved but in-app notice was unavailable")
        return review_id

    async def commit_dispatch(**claim):
        async with get_async_db_session() as db:
            return await claim_recheck_dispatch(db, **claim)

    recheck_lookup, recheck_classify, recheck_pause = make_qualification_recheck_callbacks(
        execution_id=binding["execution_id"],
        definition_digest=binding["definition_digest"],
        step_id=binding["classifier_step_id"],
        current_run=current_run,
        lookup=lookup,
        classify=classify,
        claim_dispatch=commit_dispatch,
        write_pause=write_pause,
    )
    return await evaluate_workflow_classifier_qualification(
        binding=binding, messages=messages, categories=categories, resolve_profile=profile_for,
        lookup=recheck_lookup, classify=recheck_classify, pause=recheck_pause,
    )
