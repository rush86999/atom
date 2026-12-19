from __future__ import annotations

"""Explicit Atom Tables trigger binding activation.

Internal trigger node config
============================

An internal Atom Tables trigger is a saved workflow node with this exact
configuration (inside the workflow's ordinary ``nodes`` list)::

    {
        "id": "<non-empty unique workflow node id>",
        "type": "trigger",
        "config": {
            "workspace_table_trigger": {
                "table_id": "<workspace table id>",
                "event_type": "row_created"
            }
        }
    }

``workspace_table_trigger`` is an object containing exactly two keys:

* ``table_id``: the durable ``WorkspaceTable.id`` in the binding's workspace
  and tenant scope, as a non-empty string.
* ``event_type``: exactly one of ``row_created``, ``row_updated`` or
  ``row_deleted`` (the canonical row-trigger event names; aliases are not
  accepted in the saved node config).

The node must have ``type == "trigger"`` and exactly one node in the workflow
may carry the requested node id.  This internal contract is deliberately
separate from the external connector trigger config
``config.event_subscription``: a node with ``event_subscription`` is never an
internal table trigger, and a node may not carry both configurations.

The saved workflow row must also carry exact persisted, non-empty top-level
``created_by``, ``tenant_id`` and ``workspace_id`` values.  They must match
the binding owner and the table's authoritative workspace/tenant scope before
a binding can be created or enabled.  Legacy visibility without those authored
fields does not establish ownership, and caller input or deployment metadata
is never used to infer them.

The node config only declares which table event the node represents.  The
on/off state lives exclusively on the durable
``WorkspaceTableTriggerBinding`` row and is changed through the
revision-checked activation API.  The matching binding is uniquely described
by ``(workspace_id, tenant_id, table_id, workflow_id, trigger_node_id,
event_type, owner_user_id)``.

Editor and upcoming dispatch wiring should read::

    node["type"] == "trigger"
    node["config"]["workspace_table_trigger"]["table_id"]
    node["config"]["workspace_table_trigger"]["event_type"]

and must not treat this slice as a connector or dispatcher.  Creating or
enabling a binding only validates the saved workflow/node and updates the
durable binding row; it never executes, dispatches, schedules or loops a
workflow and never creates a trigger intent.
"""

import copy
import inspect
from collections.abc import Mapping
from typing import Any, Optional

from fastapi import HTTPException

from core.workspace_table_models import WorkspaceTableTriggerBinding
from core.workspace_table_service import (
    ROW_TRIGGER_EVENT_TYPES,
    WorkspaceScope,
    WorkspaceTableService,
)

WORKSPACE_TABLE_TRIGGER_CONFIG_KEY = "workspace_table_trigger"
EXTERNAL_EVENT_SUBSCRIPTION_CONFIG_KEY = "event_subscription"
SUPPORTED_WORKSPACE_TABLE_TRIGGER_EVENT_TYPES = tuple(ROW_TRIGGER_EVENT_TYPES)
_EXACT_TRIGGER_CONFIG_KEYS = frozenset({"table_id", "event_type"})

# Friendly exported aliases for editor/dispatch consumers.
WORKSPACE_TABLE_TRIGGER_KEY = WORKSPACE_TABLE_TRIGGER_CONFIG_KEY
WORKSPACE_TABLE_TRIGGER_EVENT_TYPES = ROW_TRIGGER_EVENT_TYPES
SUPPORTED_EVENT_TYPES = ROW_TRIGGER_EVENT_TYPES


def _endpoints():
    # Imported lazily so importing this module never forces the workflow
    # catalog/editor stack to load, while tests and callers still patch the
    # normal ``core.workflow_endpoints`` functions.
    from core import workflow_endpoints

    return workflow_endpoints


def _refuse(status_code: int, error: str, message: str, **extra: Any):
    detail: dict[str, Any] = {"error": error, "message": message}
    detail.update(extra)
    raise HTTPException(status_code=status_code, detail=detail)


def _normalise_binding_text(value: Any, field: str) -> str:
    return WorkspaceTableService._normalise_binding_text(value, field)


def _require_exact_event_type(value: Any) -> str:
    if not isinstance(value, str) or value not in ROW_TRIGGER_EVENT_TYPES:
        detail: dict[str, Any] = {
            "error": "validation_error",
            "field": "event_type",
            "message": "must be exactly one supported workspace table trigger event type",
            "allowed": list(ROW_TRIGGER_EVENT_TYPES),
        }
        raise HTTPException(status_code=422, detail=detail)
    return value


def _resolve_requested_node_id(trigger_node_id: Any, node_id: Any) -> str:
    if trigger_node_id is not None and node_id is not None:
        left = _normalise_binding_text(trigger_node_id, "trigger_node_id")
        right = _normalise_binding_text(node_id, "trigger_node_id")
        if left != right:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "validation_error",
                    "field": "trigger_node_id",
                    "message": "trigger_node_id and node_id must agree when both are supplied",
                },
            )
        return left
    value = trigger_node_id if trigger_node_id is not None else node_id
    if value is None:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "validation_error",
                "field": "trigger_node_id",
                "message": "trigger_node_id is required",
            },
        )
    return _normalise_binding_text(value, "trigger_node_id")


def _load_visible_workflow(workflow_id: str, user: Any) -> dict[str, Any]:
    endpoints = _endpoints()
    workflow = endpoints._find_visible_workflow(workflow_id, user)
    if workflow is None or not isinstance(workflow, Mapping):
        raise HTTPException(status_code=404, detail="Workflow not found")
    # Never mutate the catalog row (or a test-provided list entry) through
    # validation/linearisation helpers that cache derived steps on the dict.
    return copy.deepcopy(dict(workflow))


def _check_workflow_owner_and_scope(
    workflow: Mapping[str, Any],
    *,
    scope: WorkspaceScope,
    owner_user_id: str,
    user: Any,
) -> None:
    actor_id = str(scope.actor_user_id)
    if getattr(user, "id", None) is not None and str(user.id) != actor_id:
        _refuse(403, "forbidden", "Actor does not match the workspace table scope")
    expected_owner = str(owner_user_id)

    created_by = workflow.get("created_by")
    tenant_id = workflow.get("tenant_id")
    workspace_id = workflow.get("workspace_id")

    if not isinstance(created_by, str) or not created_by.strip():
        _refuse(
            409,
            "binding_mismatch",
            "Saved workflow is missing exact persisted authored created_by",
            reason="workflow_owner_missing",
            field="created_by",
        )
    if created_by != expected_owner:
        _refuse(
            409,
            "binding_mismatch",
            "Saved workflow owner does not match the binding owner",
            reason="workflow_owner_mismatch",
            field="created_by",
        )
    if (
        not isinstance(tenant_id, str)
        or not tenant_id.strip()
        or tenant_id != str(scope.tenant_id)
        or not isinstance(workspace_id, str)
        or not workspace_id.strip()
        or workspace_id != str(scope.workspace_id)
    ):
        raise HTTPException(status_code=404, detail="Workflow not found")


def resolve_workspace_table_trigger_node(
    workflow: Mapping[str, Any],
    *,
    table_id: str,
    trigger_node_id: str,
    event_type: Optional[str] = None,
) -> dict[str, Any]:
    """Validate one saved internal trigger node and return its exact config.

    Rejects malformed, missing, duplicate/multiple and mismatched nodes as
    well as external ``event_subscription`` trigger nodes.
    """
    if not isinstance(workflow, Mapping):
        raise HTTPException(status_code=404, detail="Workflow not found")
    clean_node_id = _normalise_binding_text(trigger_node_id, "trigger_node_id")
    expected_table_id = str(table_id)
    expected_event_type = (
        _require_exact_event_type(event_type)
        if event_type is not None
        else None
    )

    nodes = workflow.get("nodes")
    if not isinstance(nodes, list):
        _refuse(
            409,
            "workspace_table_trigger_mismatch",
            "Saved workflow has no node list",
            reason="nodes_missing",
        )

    matches: list[Mapping[str, Any]] = []
    for node in nodes:
        if not isinstance(node, Mapping):
            _refuse(
                409,
                "workspace_table_trigger_mismatch",
                "Saved workflow contains a malformed node",
                reason="node_malformed",
            )
        node_id = node.get("id")
        if isinstance(node_id, str) and node_id == clean_node_id:
            matches.append(node)

    if not matches:
        raise HTTPException(status_code=404, detail="Trigger node not found")
    if len(matches) > 1:
        _refuse(
            409,
            "trigger_node_ambiguous",
            "Saved workflow contains multiple nodes with this trigger node id",
            trigger_node_id=clean_node_id,
        )

    node = matches[0]
    if node.get("type") != "trigger":
        _refuse(
            409,
            "workspace_table_trigger_mismatch",
            "Saved target node is not a trigger node",
            reason="node_type_mismatch",
            trigger_node_id=clean_node_id,
        )

    config = node.get("config")
    if not isinstance(config, Mapping):
        _refuse(
            409,
            "workspace_table_trigger_mismatch",
            "Saved trigger node has no config object",
            reason="config_missing",
            trigger_node_id=clean_node_id,
        )
    if EXTERNAL_EVENT_SUBSCRIPTION_CONFIG_KEY in config:
        _refuse(
            409,
            "workspace_table_trigger_mismatch",
            "External event_subscription trigger nodes are not internal workspace table triggers",
            reason="external_event_subscription",
            trigger_node_id=clean_node_id,
        )

    raw_trigger = config.get(WORKSPACE_TABLE_TRIGGER_CONFIG_KEY)
    if raw_trigger is None:
        _refuse(
            409,
            "workspace_table_trigger_mismatch",
            "Saved trigger node has no workspace_table_trigger config",
            reason="workspace_table_trigger_missing",
            trigger_node_id=clean_node_id,
        )
    if not isinstance(raw_trigger, Mapping):
        _refuse(
            409,
            "workspace_table_trigger_mismatch",
            "workspace_table_trigger config must be an object",
            reason="workspace_table_trigger_invalid",
            trigger_node_id=clean_node_id,
        )
    if set(raw_trigger.keys()) != _EXACT_TRIGGER_CONFIG_KEYS:
        _refuse(
            409,
            "workspace_table_trigger_mismatch",
            "workspace_table_trigger config must contain exactly table_id and event_type",
            reason="workspace_table_trigger_keys",
            trigger_node_id=clean_node_id,
        )

    node_table_id = raw_trigger.get("table_id")
    if (
        not isinstance(node_table_id, str)
        or not node_table_id
        or node_table_id != node_table_id.strip()
    ):
        _refuse(
            409,
            "workspace_table_trigger_mismatch",
            "workspace_table_trigger.table_id must be a non-empty exact string",
            reason="table_id_invalid",
            trigger_node_id=clean_node_id,
        )
    if node_table_id != expected_table_id:
        _refuse(
            409,
            "workspace_table_trigger_mismatch",
            "Trigger node targets a different workspace table",
            reason="table_id_mismatch",
            trigger_node_id=clean_node_id,
        )

    node_event_type = raw_trigger.get("event_type")
    if (
        not isinstance(node_event_type, str)
        or node_event_type not in ROW_TRIGGER_EVENT_TYPES
    ):
        _refuse(
            409,
            "workspace_table_trigger_mismatch",
            "workspace_table_trigger.event_type must be exactly one supported row trigger event type",
            reason="event_type_unsupported",
            allowed=list(ROW_TRIGGER_EVENT_TYPES),
            trigger_node_id=clean_node_id,
        )
    if expected_event_type is not None and node_event_type != expected_event_type:
        _refuse(
            409,
            "workspace_table_trigger_mismatch",
            "Trigger node event_type does not match the binding event_type",
            reason="event_type_mismatch",
            trigger_node_id=clean_node_id,
        )

    return {
        "trigger_node_id": clean_node_id,
        "workspace_table_trigger": {
            "table_id": node_table_id,
            "event_type": node_event_type,
        },
    }


async def _run_normal_execute_checks(
    workflow: Mapping[str, Any],
    *,
    user: Any,
) -> None:
    endpoints = _endpoints()
    if not endpoints.RBACService.check_permission(
        user, endpoints.Permission.WORKFLOW_RUN
    ):
        _refuse(
            403,
            "forbidden",
            "Actor lacks workflow run permission for trigger activation",
        )

    validation_copy = copy.deepcopy(dict(workflow))
    endpoints._validate_workflow_dag(validation_copy)
    endpoints._validate_required_action_inputs(validation_copy)
    steps = endpoints._resolve_workflow_steps(validation_copy)
    gate_result = endpoints.require_workflow_executor(user, steps)
    if inspect.isawaitable(gate_result):
        await gate_result


def _require_binding_owner(
    binding: WorkspaceTableTriggerBinding,
    *,
    scope: WorkspaceScope,
    user: Any,
) -> None:
    actor_id = str(scope.actor_user_id)
    if getattr(user, "id", None) is not None and str(user.id) != actor_id:
        _refuse(403, "forbidden", "Actor does not match the workspace table scope")
    if str(binding.owner_user_id) != actor_id:
        _refuse(
            403,
            "forbidden",
            "Only the binding owner may change this binding",
        )


def _check_binding_scope_and_table(
    binding: WorkspaceTableTriggerBinding,
    *,
    scope: WorkspaceScope,
    table_id: str,
) -> None:
    if (
        str(binding.workspace_id) != str(scope.workspace_id)
        or str(binding.tenant_id) != str(scope.tenant_id)
        or str(binding.table_id) != str(table_id)
    ):
        raise HTTPException(status_code=404, detail="Binding not found")


def _require_current_binding_revision(
    binding: WorkspaceTableTriggerBinding,
    expected_revision: int,
) -> None:
    actual_revision = int(binding.revision)
    if actual_revision != expected_revision:
        raise WorkspaceTableService._stale_error(expected_revision, actual_revision)


async def create_disabled_trigger_binding(
    service: WorkspaceTableService,
    *,
    table_id: str,
    workflow_id: Any,
    trigger_node_id: Any = None,
    event_type: Any = None,
    user: Any,
    node_id: Any = None,
) -> WorkspaceTableTriggerBinding:
    """Validate a saved internal trigger node and create a disabled binding.

    The binding is always created disabled and owned by the authenticated
    actor through ``WorkspaceTableService.create_binding``.  No row mutation,
    trigger intent, dispatch or execution is performed.
    """
    scope = service.require_scope()
    table = service.get_table(str(table_id))
    clean_node_id = _resolve_requested_node_id(trigger_node_id, node_id)
    clean_event_type = (
        _require_exact_event_type(event_type)
        if event_type is not None
        else None
    )
    clean_workflow_id = _normalise_binding_text(workflow_id, "workflow_id")

    workflow = _load_visible_workflow(clean_workflow_id, user)
    _check_workflow_owner_and_scope(
        workflow,
        scope=scope,
        owner_user_id=scope.actor_user_id,
        user=user,
    )
    trigger = resolve_workspace_table_trigger_node(
        workflow,
        table_id=str(table.id),
        trigger_node_id=clean_node_id,
        event_type=clean_event_type,
    )
    await _run_normal_execute_checks(workflow, user=user)

    return service.create_binding(
        str(table.id),
        clean_workflow_id,
        clean_node_id,
        trigger["workspace_table_trigger"]["event_type"],
    )


async def enable_trigger_binding(
    service: WorkspaceTableService,
    *,
    table_id: str,
    binding_id: str,
    expected_revision: Any,
    user: Any,
) -> WorkspaceTableTriggerBinding:
    """Enable an owned binding only when the current saved node still agrees."""
    expected = WorkspaceTableService._coerce_expected_revision(expected_revision)
    scope = service.require_scope()
    table = service.get_table(str(table_id))
    binding = service.get_binding(str(table_id), str(binding_id))
    _require_binding_owner(binding, scope=scope, user=user)
    _check_binding_scope_and_table(binding, scope=scope, table_id=str(table.id))
    _require_current_binding_revision(binding, expected)

    clean_workflow_id = _normalise_binding_text(
        binding.workflow_id, "workflow_id"
    )
    clean_node_id = _normalise_binding_text(
        binding.trigger_node_id, "trigger_node_id"
    )
    try:
        binding_event_type = _require_exact_event_type(binding.event_type)
    except HTTPException:
        _refuse(
            409,
            "binding_mismatch",
            "Stored binding event_type is not an exact supported row trigger event type",
            reason="event_type_unsupported",
        )

    workflow = _load_visible_workflow(clean_workflow_id, user)
    _check_workflow_owner_and_scope(
        workflow,
        scope=scope,
        owner_user_id=str(binding.owner_user_id),
        user=user,
    )
    workflow_ids = {
        str(value)
        for value in (workflow.get("id"), workflow.get("workflow_id"))
        if value not in (None, "")
    }
    if clean_workflow_id not in workflow_ids:
        _refuse(
            409,
            "binding_mismatch",
            "Saved workflow identity does not match the binding workflow_id",
            reason="workflow_id_mismatch",
        )
    resolve_workspace_table_trigger_node(
        workflow,
        table_id=str(table.id),
        trigger_node_id=clean_node_id,
        event_type=binding_event_type,
    )
    await _run_normal_execute_checks(workflow, user=user)

    return service.enable_binding(
        str(table.id),
        str(binding.id),
        expected_revision=expected,
    )


def disable_trigger_binding(
    service: WorkspaceTableService,
    *,
    table_id: str,
    binding_id: str,
    expected_revision: Any,
    user: Any,
) -> WorkspaceTableTriggerBinding:
    """Disable an owned binding without reading or requiring its workflow."""
    expected = WorkspaceTableService._coerce_expected_revision(expected_revision)
    scope = service.require_scope()
    table = service.get_table(str(table_id))
    binding = service.get_binding(str(table_id), str(binding_id))
    _require_binding_owner(binding, scope=scope, user=user)
    _check_binding_scope_and_table(binding, scope=scope, table_id=str(table.id))
    _require_current_binding_revision(binding, expected)
    return service.disable_binding(
        str(table.id),
        str(binding.id),
        expected_revision=expected,
    )
