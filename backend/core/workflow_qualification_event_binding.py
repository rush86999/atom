"""Bind qualification to the exact workflow saved with an admitted event."""
from copy import deepcopy


def bind_event_definition(context, *, execution_id, workflow_id, revision):
    admission = context.get("_atom_event_admission")
    if not isinstance(admission, dict):
        raise ValueError("Missing event admission")
    snapshot = admission.get("workflow_snapshot")
    if snapshot is None:
        return dict(context)
    if (
        not execution_id.startswith("evt_")
        or admission.get("execution_id") != execution_id
        or admission.get("workflow_id") != workflow_id
        or not isinstance(snapshot, dict)
        or (snapshot.get("id") or snapshot.get("workflow_id")) != workflow_id
        or any(snapshot[key] != workflow_id for key in ("id", "workflow_id") if snapshot.get(key))
    ):
        raise ValueError("Inconsistent event workflow snapshot")
    digest = revision(snapshot)
    if not isinstance(digest, str) or not digest:
        raise ValueError("Invalid saved workflow revision")
    binding = {"execution_id": execution_id, "workflow_id": workflow_id, "definition_digest": digest}
    if context.get("_atom_definition_binding", binding) != binding:
        raise ValueError("Event definition binding differs from snapshot")
    return {**context, "_atom_definition_binding": binding}


def event_recheck_snapshot(state, *, execution_id, workflow_id, required_digest, revision):
    context = state.get("context")
    if not isinstance(context, dict) or context.get("_atom_definition_binding") != {
        "execution_id": execution_id, "workflow_id": workflow_id, "definition_digest": required_digest,
    }:
        return None
    try:
        validated = bind_event_definition(
            context, execution_id=execution_id, workflow_id=workflow_id, revision=revision,
        )
    except (TypeError, ValueError):
        return None
    snapshot = validated["_atom_event_admission"].get("workflow_snapshot")
    return deepcopy(snapshot) if snapshot is not None else None
