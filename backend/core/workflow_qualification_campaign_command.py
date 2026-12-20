"""Preview or explicitly run a qualification campaign for a paused execution."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

async def _prepare(execution_id):
    from core.execution_state_manager import frozen_execution_identity
    from core.workflow_qualification_event_binding import event_recheck_snapshot
    from core.workflow_qualification_preference import PREFERENCE_KEY
    from core.workflow_endpoints import (
        WorkflowStoreUnreadable, _resolve_workflow_steps, _workflow_revision, load_workflows_strict,
    )
    from core.workflow_engine import _validate_classify_text_categories, get_workflow_engine

    engine = get_workflow_engine()
    state = await engine.state_manager.get_execution_state(execution_id)
    if not state or state["status"] != "PAUSED":
        return None
    context = state["context"]
    receipt = context.get("_atom_qualification_review")
    identity = frozen_execution_identity(state["input_data"])
    workflow_id = state["workflow_id"]
    if not isinstance(receipt, dict) or not identity:
        return None
    digest, step_id = receipt.get("definition_digest"), receipt.get("step_id")
    if (
        not digest or not step_id or receipt.get("review_execution_id") != execution_id
        or receipt.get("workflow_id") != workflow_id
        or context.get("_atom_definition_binding") != {
            "execution_id": execution_id, "workflow_id": workflow_id, "definition_digest": digest,
        }
    ):
        return None
    if execution_id.startswith("evt_"):
        workflow = event_recheck_snapshot(
            state, execution_id=execution_id, workflow_id=workflow_id,
            required_digest=digest, revision=_workflow_revision,
        )
        if workflow is None:
            return None
        try:
            workflow = await engine._project_admitted_event_graph(workflow, state)
        except (TypeError, ValueError):
            return None
    else:
        try:
            rows = [row for row in load_workflows_strict() if (row.get("id") or row.get("workflow_id")) == workflow_id]
        except WorkflowStoreUnreadable:
            return None
        if len(rows) != 1 or rows[0].get("_template_catalog"):
            return None
        from core.workflow_qualification_recheck_service import resolve_qualification_catalog_graph

        workflow = resolve_qualification_catalog_graph(rows[0], identity)
        if workflow is None or _workflow_revision(workflow) != digest:
            return None
    steps = [step for step in _resolve_workflow_steps(workflow) if step.get("id") == step_id]
    if len(steps) != 1:
        return None
    step = steps[0]
    if (step.get("service"), step.get("action")) != ("ai", "classify_text") or step.get(PREFERENCE_KEY) is not True:
        return None
    categories, error = _validate_classify_text_categories(step.get("parameters", {}).get("categories"))
    if error:
        return None
    return {
        "tenant_id": identity["tenant_id"], "workspace_id": identity["workspace_id"],
        "workflow_id": workflow_id, "definition_digest": digest, "classifier_step_id": step_id,
    }, categories


async def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("execution-id", "provider", "model", "expected-build", "dataset", "campaign-id"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--execute", action="store_true", help="Run the approved bounded model campaign")
    args = parser.parse_args(argv)

    target = await _prepare(args.execution_id)
    if target is None:
        print("No matching paused qualification review", file=sys.stderr)
        return 2
    try:
        with Path(args.dataset).open("rb") as handle:
            raw = handle.read(256 * 1024 + 1)
        dataset = json.loads(raw) if len(raw) <= 256 * 1024 else None
    except (OSError, ValueError):
        dataset = None
    if not isinstance(dataset, dict):
        print("Invalid qualification dataset", file=sys.stderr)
        return 2

    async def target_current():
        return await _prepare(args.execution_id) == target

    from core.workflow_qualification_campaign_driver import run_campaign

    binding, categories = target
    result = await run_campaign(
        binding=binding, categories=categories, dataset=dataset, provider=args.provider,
        model=args.model, expected_build=args.expected_build, campaign_id=args.campaign_id,
        execute=args.execute, target_current=target_current,
    )
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] in ("preview", "completed") else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
