"""Explicitly bind a generated classifier to an existing event source."""
from copy import deepcopy

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from core.workflow_blueprint_service import load_blueprint, project_qualified_classifier_graph
from core.workflow_event_activation import activation_cutoff, bind_activation


class GeneratedEventBindingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: str = Field(min_length=1)
    definition_digest: str = Field(min_length=1)
    connection_id: str = Field(min_length=1)
    source: str = Field(min_length=1)
    event_type: str = Field(min_length=1)
    enabled: StrictBool
    text_field: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def generated_event_setup(view, catalog_row):
    """Expose only the event configuration controls for a deployed typed design."""
    from core.workflow_endpoints import _workflow_revision

    triggers = view.get("triggers") or []
    if view.get("execution_mode") != "recurring_automation" or len(triggers) != 1:
        return None
    event_type = triggers[0].get("trigger_event")
    if not isinstance(event_type, str) or not event_type.strip() or triggers[0].get("schedule"):
        return None
    binding = catalog_row.get("generated_event_binding")
    setup = {"event_type": event_type, "revision": _workflow_revision(catalog_row)}
    if isinstance(binding, dict):
        setup["binding"] = {
            key: binding.get(key)
            for key in ("connection_id", "source", "event_type", "enabled", "text_field")
        }
    return setup


def set_generated_event_binding(workflow_id, request, user, db):
    from core import workflow_endpoints as workflows

    scope = workflows._caller_scope(user)
    binding = request.model_dump(exclude={"expected_revision"})
    binding.update(
        owner_id=scope["user_id"], tenant_id=scope["tenant_id"], workspace_id=scope["workspace_id"],
    )

    def mutate(rows):
        for index, row in enumerate(rows):
            if (row.get("id") or row.get("workflow_id")) == workflow_id:
                break
        else:
            raise HTTPException(404, detail="Generated workflow not found")
        deployment = row.get("deployment") or {}
        if (
            not isinstance(deployment, dict)
            or deployment.get("canonical_workflow_id") != workflow_id
            or deployment.get("owner_user_id") != scope["user_id"]
            or deployment.get("tenant_id") != scope["tenant_id"]
            or deployment.get("workspace_id") != scope["workspace_id"]
        ):
            raise HTTPException(404, detail="Generated workflow not found")
        if workflows._workflow_revision(row) != request.expected_revision:
            raise HTTPException(409, detail={"error": "workflow_save_conflict",
                                             "message": "Reload the workflow before changing its event source."})
        db.expire_all()
        actor, _ = workflows._current_actor(db, scope)
        if actor is None:
            raise HTTPException(403, detail="Workflow management access changed")
        view = load_blueprint(
            db, workflow_id=workflow_id, tenant_id=scope["tenant_id"], workspace_id=scope["workspace_id"],
        )
        if (
            not view or view.get("execution_ready") is not True
            or request.definition_digest != deployment.get("definition_digest")
            or request.definition_digest != view.get("definition_digest")
            or request.definition_digest != workflows._recompute_definition_digest(view)
        ):
            raise HTTPException(409, detail={"error": "definition_changed",
                                             "message": "The saved design changed. Deploy it again before binding an event."})
        if request.enabled and row.get("enabled") is not True:
            raise HTTPException(409, detail="Enable the workflow before activating an event binding")
        prior = row.get("generated_event_binding")
        if not request.enabled and (not isinstance(prior, dict) or {**prior, "enabled": False} != binding):
            raise HTTPException(409, detail="There is no matching event binding to disable")
        try:
            graph = project_qualified_classifier_graph(view, event_binding=binding, event_scope=scope)
        except ValueError as exc:
            raise HTTPException(422, detail={"error": "invalid_generated_event_binding",
                                             "message": str(exc)}) from exc
        if graph is None:
            raise HTTPException(422, detail="The generated design has no typed event classifier")

        candidate = {
            **deepcopy(row), **graph,
            "enabled": row.get("enabled", True),
            "generated_event_binding": binding,
        }
        for key in ("steps", "steps_count", "revision", "can_edit"):
            candidate.pop(key, None)
        if request.enabled:
            workflows._bind_event_subscriptions(candidate, graph["event_subscriptions"], actor, db)
        bind_activation(candidate, baseline=row if prior == binding else None)
        cutoff = activation_cutoff(candidate, candidate["event_subscriptions"][0])
        response = {
            "workflow_id": workflow_id, "enabled": request.enabled,
            "revision": workflows._workflow_revision(candidate),
            "active_since": cutoff.isoformat() if cutoff else None,
        }
        rows[index] = candidate
        return candidate != row, response

    try:
        return workflows.mutate_workflows(mutate)
    except (workflows.WorkflowStoreUnreadable, workflows.WorkflowStoreLockError) as exc:
        raise HTTPException(503, detail="The workflow catalog is unavailable") from exc
