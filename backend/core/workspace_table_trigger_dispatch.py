"""Durable dispatch for committed internal Automation Tables row trigger intents.

This module adds no queue: committed ``WorkspaceTableTriggerIntent`` rows are
claimed into the existing durable event execution receipt space and then run
by the existing pending event worker.  Internal Tables triggers never create or
consume ``UserConnection`` rows.  The event receipt's existing ``connection_id``
slot carries the actual ``WorkspaceTableTriggerBinding`` id only inside a
private, run-specific projection of the exactly scoped saved workflow, under a
distinct server-only source name.
"""
from __future__ import annotations

import asyncio
import copy
import logging
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# Distinct server-only source for internal Automation Tables row triggers.
# This value never represents an external provider connection.
WORKSPACE_TABLE_TRIGGER_SOURCE = "workspace_table_trigger"
INTERNAL_WORKSPACE_TABLE_TRIGGER_SOURCE = WORKSPACE_TABLE_TRIGGER_SOURCE
WORKSPACE_TABLE_SOURCE = WORKSPACE_TABLE_TRIGGER_SOURCE

WORKSPACE_TABLE_TRIGGER_BATCH_LIMIT = 25
WORKSPACE_TABLE_TRIGGER_MAX_BATCH_LIMIT = 100

INTENT_STATUS_UNBOUND = "unbound"
INTENT_STATUS_PENDING = "pending"
INTENT_STATUS_RESERVED = "reserved"
INTENT_STATUS_DELIVERED = "delivered"
INTENT_STATUS_REFUSED = "refused"

REFUSAL_WORKFLOW_ORIGIN = "workspace_table_trigger_workflow_origin_refused"
REFUSAL_BINDING_MISSING = "workspace_table_trigger_binding_missing"
REFUSAL_BINDING_DISABLED = "workspace_table_trigger_binding_disabled"
REFUSAL_BINDING_CHANGED = "workspace_table_trigger_binding_changed"
REFUSAL_BINDING_SCOPE = "workspace_table_trigger_binding_scope_mismatch"
REFUSAL_BINDING_OWNER = "workspace_table_trigger_binding_owner_invalid"
REFUSAL_SOURCE_MISSING = "workspace_table_trigger_source_missing"
REFUSAL_SOURCE_MISMATCH = "workspace_table_trigger_source_mismatch"
REFUSAL_CORRECTION_RECEIPT_MISSING = "workspace_table_trigger_receipt_missing"
REFUSAL_CORRECTION_RECEIPT_MISMATCH = "workspace_table_trigger_receipt_mismatch"
REFUSAL_WORKFLOW_MISSING = "workspace_table_trigger_workflow_missing"
REFUSAL_WORKFLOW_UNOWNED = "workspace_table_trigger_workflow_unowned"
REFUSAL_WORKFLOW_UNSCOPED = "workspace_table_trigger_workflow_unscoped"
REFUSAL_WORKFLOW_CHANGED = "workspace_table_trigger_workflow_changed"
REFUSAL_WORKFLOW_DISABLED = "workspace_table_trigger_workflow_disabled"
REFUSAL_TRIGGER_NOT_ROOT = "workspace_table_trigger_not_root"
REFUSAL_TRIGGER_CHANGED = "workspace_table_trigger_node_changed"
REFUSAL_SNAPSHOT_MISSING = "workspace_table_trigger_snapshot_missing"
REFUSAL_SNAPSHOT_CHANGED = "workspace_table_trigger_snapshot_changed"
REFUSAL_RESERVATION_RECEIPT_MISSING = (
    "workspace_table_trigger_reservation_receipt_missing"
)
REFUSAL_RESERVATION_RECEIPT_MISMATCH = (
    "workspace_table_trigger_reservation_receipt_mismatch"
)
REFUSAL_ACTOR_UNAVAILABLE = "workspace_table_trigger_owner_unavailable"
REFUSAL_NOT_ADMITTED = "workspace_table_trigger_not_admitted"
REFUSAL_PAYLOAD_INVALID = "workspace_table_trigger_payload_invalid"
REFUSAL_INTENT_MISSING = "workspace_table_trigger_intent_missing"
REFUSAL_AUTHORIZATION_REVOKED = "workflow_authorization_revoked"


class WorkspaceTableTriggerRefusal(Exception):
    """Permanent refusal for one internal row-trigger intent or receipt."""

    def __init__(self, failure_code: str, detail: Any = None):
        self.failure_code = str(failure_code)
        self.detail = detail
        super().__init__(self.failure_code)


def _token(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (str, int)):
        return str(value).strip()
    return ""


def _now():
    return datetime.now(timezone.utc)


def _is_workflow_origin(source: Any) -> bool:
    text = _token(source).casefold()
    return bool(
        text == "workflow"
        or text.startswith("workflow_")
        or text in ("workflow_engine", "workflow_execution", "workflow_action")
    )


def _is_internal_source(source: Any) -> bool:
    return _token(source) == WORKSPACE_TABLE_TRIGGER_SOURCE


def is_workspace_table_trigger_source(source: Any) -> bool:
    """True only for the server-owned internal Tables trigger source."""
    return _is_internal_source(source)


def _supported_event_types():
    try:
        from core.workspace_table_trigger_activation import (
            SUPPORTED_WORKSPACE_TABLE_TRIGGER_EVENT_TYPES,
        )

        return tuple(SUPPORTED_WORKSPACE_TABLE_TRIGGER_EVENT_TYPES)
    except Exception:  # noqa: BLE001 - explicit canonical fallback
        return ("row_created", "row_updated", "row_deleted")


def _eligible_intent(intent: Any) -> bool:
    """Only new bound, revision-snapshotted pending/reserved intents qualify."""
    status = _token(getattr(intent, "status", None))
    if status not in (INTENT_STATUS_PENDING, INTENT_STATUS_RESERVED):
        return False
    if not _token(getattr(intent, "binding_id", None)):
        return False
    revision = getattr(intent, "binding_revision", None)
    if type(revision) is not int or revision < 1:
        return False
    if not _token(getattr(intent, "receipt_id", None)):
        return False
    if not _token(getattr(intent, "idempotency_key", None)):
        return False
    return True


def _receipt_from_state(state: Mapping[str, Any]) -> Any:
    """Read the durable event receipt from an execution state mapping."""
    from dataclasses import fields

    from core.workflow_event_admission import (
        EventAdmissionError,
        EventAdmissionReceipt,
    )

    if not isinstance(state, Mapping):
        raise EventAdmissionError("Stored event receipt is unavailable")
    context = state.get("context")
    if isinstance(context, str):
        import json

        try:
            context = json.loads(context)
        except (TypeError, ValueError):
            context = None
    admission = (
        context.get("_atom_event_admission")
        if isinstance(context, Mapping) else None
    )
    if (not isinstance(admission, dict)
            or admission.get("execution_id") != state.get("execution_id")):
        raise EventAdmissionError("Stored event receipt is unavailable")
    inputs = state.get("input_data")
    event_inputs = inputs.get("event") if isinstance(inputs, Mapping) else None
    has_input_time = (
        isinstance(event_inputs, Mapping) and "occurred_at" in event_inputs)
    if has_input_time != ("occurred_at" in admission):
        raise EventAdmissionError("Stored event occurrence proof is incomplete")
    try:
        material = {
            field.name: admission[field.name]
            for field in fields(EventAdmissionReceipt)
            if field.name not in ("input_data", "occurred_at")
        }
        if "occurred_at" in admission:
            if (not isinstance(admission["occurred_at"], str)
                    or not admission["occurred_at"]):
                raise EventAdmissionError(
                    "Stored event occurrence time is incomplete")
            if event_inputs["occurred_at"] != admission["occurred_at"]:
                raise EventAdmissionError(
                    "Stored event occurrence material differs")
            material["occurred_at"] = admission["occurred_at"]
        return EventAdmissionReceipt(
            **material, input_data=(dict(inputs) if isinstance(inputs, Mapping) else {}))
    except (KeyError, TypeError) as exc:
        raise EventAdmissionError("Stored event receipt is incomplete") from exc


def _validate_binding_fields(
    binding: Any,
    *,
    binding_id: str,
    workspace_id: str,
    tenant_id: str,
    table_id: str,
    revision: Optional[int] = None,
    owner_id: Optional[str] = None,
    workflow_id: Optional[str] = None,
    trigger_node_id: Optional[str] = None,
    event_type: Optional[str] = None,
    require_enabled: bool = True,
) -> None:
    if binding is None or _token(getattr(binding, "id", None)) != binding_id:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_MISSING)
    if require_enabled and getattr(binding, "enabled", None) is not True:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_DISABLED)

    current_workspace = _token(getattr(binding, "workspace_id", None))
    current_tenant = _token(getattr(binding, "tenant_id", None))
    current_table = _token(getattr(binding, "table_id", None))
    if (not current_workspace or not current_tenant or not current_table
            or current_workspace != workspace_id
            or current_tenant != tenant_id
            or current_table != table_id):
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_SCOPE)

    current_owner = _token(getattr(binding, "owner_user_id", None))
    if not current_owner or (owner_id is not None and current_owner != owner_id):
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_OWNER)

    current_workflow = _token(getattr(binding, "workflow_id", None))
    current_node = _token(getattr(binding, "trigger_node_id", None))
    current_event = _token(getattr(binding, "event_type", None))
    if not current_workflow or not current_node or not current_event:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_CHANGED)
    if workflow_id is not None and current_workflow != workflow_id:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_CHANGED)
    if trigger_node_id is not None and current_node != trigger_node_id:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_CHANGED)
    if event_type is not None and current_event != event_type:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_CHANGED)
    if current_event not in _supported_event_types():
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_CHANGED)

    current_revision = getattr(binding, "revision", None)
    if type(current_revision) is not int or current_revision < 1:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_CHANGED)
    if revision is not None and current_revision != revision:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_CHANGED)


def _load_scoped_saved_workflow(binding: Any, actor: Any) -> Dict[str, Any]:
    """Read exactly one visible saved workflow owned in the binding's scope."""
    from core import workflow_endpoints

    workflow_id = _token(getattr(binding, "workflow_id", None))
    if not workflow_id:
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_CHANGED)
    workflows = workflow_endpoints.load_workflows_strict()
    matches = []
    for candidate in workflows:
        if not isinstance(candidate, Mapping):
            continue
        ids = {
            _token(candidate.get("id")),
            _token(candidate.get("workflow_id")),
        }
        ids.discard("")
        if workflow_id in ids:
            matches.append(dict(candidate))
    if not matches:
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_MISSING)
    if len(matches) != 1:
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_CHANGED)

    workflow = matches[0]
    ids = {
        _token(workflow.get("id")),
        _token(workflow.get("workflow_id")),
    }
    ids.discard("")
    if workflow_id not in ids or len(ids) > 1:
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_CHANGED)

    created_by = workflow.get("created_by")
    tenant_id = workflow.get("tenant_id")
    workspace_id = workflow.get("workspace_id")
    if not isinstance(created_by, str) or not created_by.strip():
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_UNOWNED)
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_UNSCOPED)
    if not isinstance(workspace_id, str) or not workspace_id.strip():
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_UNSCOPED)

    binding_owner = _token(getattr(binding, "owner_user_id", None))
    binding_tenant = _token(getattr(binding, "tenant_id", None))
    binding_workspace = _token(getattr(binding, "workspace_id", None))
    if (not binding_owner or created_by.strip() != binding_owner):
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_UNOWNED)
    if (tenant_id.strip() != binding_tenant
            or workspace_id.strip() != binding_workspace):
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_UNSCOPED)
    if not workflow_endpoints._is_visible_to_user(workflow, actor):
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_UNOWNED)
    return workflow


def _build_internal_projection(
    workflow: Mapping[str, Any], binding: Any,
) -> Dict[str, Any]:
    """Build the private run-local projection; never mutate the catalog row."""
    from fastapi import HTTPException

    from core.workspace_table_trigger_activation import (
        resolve_workspace_table_trigger_node,
    )

    if not isinstance(workflow, Mapping):
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_MISSING)

    table_id = _token(getattr(binding, "table_id", None))
    trigger_node_id = _token(getattr(binding, "trigger_node_id", None))
    event_type = _token(getattr(binding, "event_type", None))
    binding_id = _token(getattr(binding, "id", None))
    revision = getattr(binding, "revision", None)
    if (not table_id or not trigger_node_id or not event_type
            or not binding_id or type(revision) is not int or revision < 1):
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_CHANGED)

    projected = copy.deepcopy(dict(workflow))
    try:
        resolve_workspace_table_trigger_node(
            projected,
            table_id=table_id,
            trigger_node_id=trigger_node_id,
            event_type=event_type,
        )
    except HTTPException as exc:
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_TRIGGER_CHANGED, getattr(exc, "detail", None)) from exc

    connections = projected.get("connections") or []
    if not isinstance(connections, list):
        raise WorkspaceTableTriggerRefusal(REFUSAL_TRIGGER_CHANGED)
    if any(
        isinstance(connection, Mapping)
        and _token(connection.get("target")) == trigger_node_id
        for connection in connections
    ):
        raise WorkspaceTableTriggerRefusal(REFUSAL_TRIGGER_NOT_ROOT)

    nodes = projected.get("nodes")
    if not isinstance(nodes, list):
        raise WorkspaceTableTriggerRefusal(REFUSAL_TRIGGER_CHANGED)
    target = None
    for node in nodes:
        if (isinstance(node, Mapping)
                and _token(node.get("id")) == trigger_node_id):
            if target is not None:
                raise WorkspaceTableTriggerRefusal(REFUSAL_TRIGGER_CHANGED)
            target = node
    if not isinstance(target, dict) or not isinstance(target.get("config"), dict):
        raise WorkspaceTableTriggerRefusal(REFUSAL_TRIGGER_CHANGED)

    binding_material = {
        "id": trigger_node_id,
        "connection_id": binding_id,
        "source": WORKSPACE_TABLE_TRIGGER_SOURCE,
        "event_type": event_type,
        "enabled": True,
        # The binding is revision-guarded. Keeping the observed revision in
        # the private projection makes any later binding edit a snapshot
        # mismatch even if it is later toggled back to the same enabled state.
        "binding_revision": int(revision),
    }
    target["config"]["event_subscription"] = copy.deepcopy(binding_material)
    projected["event_subscriptions"] = [copy.deepcopy(binding_material)]
    return projected


def _prepare_intent_context(db: Any, intent: Any) -> Dict[str, Any]:
    """Read and validate one intent/binding/receipt/saved-workflow snapshot."""
    from core import workflow_endpoints
    from core.models import User
    from core.workspace_table_models import (
        WorkspaceTableCorrectionReceipt,
        WorkspaceTableTriggerBinding,
        WorkspaceTableTriggerIntent,
    )
    from core.workflow_event_worker import (
        _actor_has_run_permission,
        _actor_is_active,
        _load_current_actor,
    )

    intent_id = _token(getattr(intent, "id", None))
    workspace_id = _token(getattr(intent, "workspace_id", None))
    tenant_id = _token(getattr(intent, "tenant_id", None))
    table_id = _token(getattr(intent, "table_id", None))
    row_id = _token(getattr(intent, "row_id", None))
    receipt_id = _token(getattr(intent, "receipt_id", None))
    binding_id = _token(getattr(intent, "binding_id", None))
    revision = getattr(intent, "binding_revision", None)
    event_type = _token(getattr(intent, "event_type", None))
    raw_source = getattr(intent, "source", None)
    if not isinstance(raw_source, str) or not raw_source.strip():
        raise WorkspaceTableTriggerRefusal(REFUSAL_SOURCE_MISSING)
    source = raw_source.strip()
    if _is_workflow_origin(source):
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_ORIGIN)
    if not intent_id:
        raise WorkspaceTableTriggerRefusal(REFUSAL_INTENT_MISSING)
    if not binding_id:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_MISSING)
    if not receipt_id:
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_CORRECTION_RECEIPT_MISSING)
    if not workspace_id or not tenant_id or not table_id or not row_id:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_SCOPE)

    binding = (
        db.query(WorkspaceTableTriggerBinding)
        .filter(WorkspaceTableTriggerBinding.id == binding_id)
        .one_or_none()
    )
    _validate_binding_fields(
        binding,
        binding_id=binding_id,
        workspace_id=workspace_id,
        tenant_id=tenant_id,
        table_id=table_id,
        revision=revision if type(revision) is int else None,
    )
    # The intent's event type must agree with the current binding.
    if not event_type or _token(binding.event_type) != event_type:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_CHANGED)

    receipt = (
        db.query(WorkspaceTableCorrectionReceipt)
        .filter(WorkspaceTableCorrectionReceipt.id == receipt_id)
        .one_or_none()
    )
    if receipt is None:
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_CORRECTION_RECEIPT_MISSING)
    receipt_source = getattr(receipt, "source", None)
    if not isinstance(receipt_source, str) or not receipt_source.strip():
        raise WorkspaceTableTriggerRefusal(REFUSAL_SOURCE_MISSING)
    receipt_source = receipt_source.strip()
    if _is_workflow_origin(receipt_source):
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_ORIGIN)
    if receipt_source != source:
        raise WorkspaceTableTriggerRefusal(REFUSAL_SOURCE_MISMATCH)
    if (
        _token(receipt.workspace_id) != workspace_id
        or _token(receipt.tenant_id) != tenant_id
        or _token(receipt.table_id) != table_id
        or _token(receipt.row_id) != row_id
        or _token(receipt.event_type) != event_type
    ):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_CORRECTION_RECEIPT_MISMATCH)

    owner_id = _token(binding.owner_user_id)
    if not owner_id:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_OWNER)
    actor = _load_current_actor(db, owner_id)
    if actor is None or not _actor_is_active(actor):
        raise WorkspaceTableTriggerRefusal(REFUSAL_ACTOR_UNAVAILABLE)
    if (
        _token(getattr(actor, "id", None)) != owner_id
        or _token(getattr(actor, "tenant_id", None)) != tenant_id
        or _token(getattr(actor, "workspace_id", None)) != workspace_id
    ):
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_SCOPE)
    if workflow_endpoints._caller_scope(actor) != {
        "tenant_id": tenant_id,
        "workspace_id": workspace_id,
        "user_id": owner_id,
    }:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_SCOPE)
    if not _actor_has_run_permission(actor):
        raise WorkspaceTableTriggerRefusal(REFUSAL_AUTHORIZATION_REVOKED)

    workflow = _load_scoped_saved_workflow(binding, actor)
    if workflow.get("enabled") is not True:
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_DISABLED)
    projection = _build_internal_projection(workflow, binding)

    raw_payload = getattr(intent, "payload_json", None)
    if raw_payload is None:
        payload: Dict[str, Any] = {}
    elif isinstance(raw_payload, Mapping):
        payload = copy.deepcopy(dict(raw_payload))
    else:
        raise WorkspaceTableTriggerRefusal(REFUSAL_PAYLOAD_INVALID)

    return {
        "intent_id": intent_id,
        "workspace_id": workspace_id,
        "tenant_id": tenant_id,
        "table_id": table_id,
        "row_id": row_id,
        "receipt_id": receipt_id,
        "binding_id": binding_id,
        "binding_revision": int(revision),
        "event_type": event_type,
        "source": source,
        "idempotency_key": _token(getattr(intent, "idempotency_key", None)),
        "owner_id": owner_id,
        "workflow_id": _token(binding.workflow_id),
        "trigger_node_id": _token(binding.trigger_node_id),
        "payload": payload,
        "identity": {
            "tenant_id": tenant_id,
            "workspace_id": workspace_id,
            "user_id": owner_id,
        },
        "projection": projection,
    }


async def _validate_intent_definition(ctx: Dict[str, Any]) -> None:
    """Run the same saved-definition validation as the execute/preflight path."""
    from core.workflow_event_worker import _PermanentRefusal, _validate_definition

    open_db = _open_sync_db()
    with open_db() as db:
        from core.models import User
        from core.workflow_event_worker import _load_current_actor

        actor = _load_current_actor(db, ctx["owner_id"])
        if actor is None:
            raise WorkspaceTableTriggerRefusal(REFUSAL_ACTOR_UNAVAILABLE)
        workflow = _load_scoped_saved_workflow(_workflow_binding_view(ctx), actor)
        try:
            await _validate_definition(
                db, actor, ctx["workflow_id"], workflow)
        except _PermanentRefusal as exc:
            raise WorkspaceTableTriggerRefusal(
                exc.failure_code, str(exc)) from exc


class _BindingView:
    """Lightweight binding view used when re-reading the saved workflow."""

    def __init__(self, ctx: Dict[str, Any]):
        self.id = ctx["binding_id"]
        self.workspace_id = ctx["workspace_id"]
        self.tenant_id = ctx["tenant_id"]
        self.table_id = ctx["table_id"]
        self.owner_user_id = ctx["owner_id"]
        self.workflow_id = ctx["workflow_id"]
        self.trigger_node_id = ctx["trigger_node_id"]
        self.event_type = ctx["event_type"]
        self.revision = ctx["binding_revision"]
        self.enabled = True


def _workflow_binding_view(ctx: Dict[str, Any]) -> _BindingView:
    return _BindingView(ctx)


def _open_sync_db():
    from core.database import get_db_session

    return get_db_session


def _claim_reservation_authority_sync(
    db: Any,
    ctx: Dict[str, Any],
    *,
    expected_snapshot: Mapping[str, Any],
) -> None:
    """Lock/claim the current binding revision and intent in this transaction."""
    from sqlalchemy import update

    from core import workflow_endpoints
    from core.models import User
    from core.workspace_table_models import (
        WorkspaceTableTriggerBinding,
        WorkspaceTableTriggerIntent,
    )
    from core.workflow_event_worker import (
        _actor_has_run_permission,
        _actor_is_active,
    )

    identity = ctx["identity"]
    actor = (
        db.query(User)
        .filter(User.id == identity["user_id"])
        .one_or_none()
    )
    if actor is None or not _actor_is_active(actor):
        raise WorkspaceTableTriggerRefusal(REFUSAL_ACTOR_UNAVAILABLE)
    if workflow_endpoints._caller_scope(actor) != identity:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_SCOPE)
    if not _actor_has_run_permission(actor):
        raise WorkspaceTableTriggerRefusal(REFUSAL_AUTHORIZATION_REVOKED)

    binding = (
        db.query(WorkspaceTableTriggerBinding)
        .filter(WorkspaceTableTriggerBinding.id == ctx["binding_id"])
        .with_for_update()
        .one_or_none()
    )
    _validate_binding_fields(
        binding,
        binding_id=ctx["binding_id"],
        workspace_id=ctx["workspace_id"],
        tenant_id=ctx["tenant_id"],
        table_id=ctx["table_id"],
        revision=ctx["binding_revision"],
        owner_id=ctx["owner_id"],
        workflow_id=ctx["workflow_id"],
        trigger_node_id=ctx["trigger_node_id"],
        event_type=ctx["event_type"],
        require_enabled=True,
    )

    # Revision-guarded no-op claim of the exact binding row. Use the mapped
    # Table directly so mapper versioning cannot turn this claim into an edit
    # that advances the binding revision.
    binding_table = WorkspaceTableTriggerBinding.__table__
    claimed_binding = db.execute(
        binding_table.update().where(
            binding_table.c.id == ctx["binding_id"],
            binding_table.c.revision == ctx["binding_revision"],
            binding_table.c.enabled.is_(True),
            binding_table.c.workspace_id == ctx["workspace_id"],
            binding_table.c.tenant_id == ctx["tenant_id"],
            binding_table.c.table_id == ctx["table_id"],
            binding_table.c.owner_user_id == ctx["owner_id"],
            binding_table.c.workflow_id == ctx["workflow_id"],
            binding_table.c.trigger_node_id == ctx["trigger_node_id"],
            binding_table.c.event_type == ctx["event_type"],
        ).values(
            enabled=binding_table.c.enabled,
            updated_at=binding_table.c.updated_at,
        ).execution_options(synchronize_session=False)
    )
    if getattr(claimed_binding, "rowcount", 0) != 1:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_CHANGED)

    intent = (
        db.query(WorkspaceTableTriggerIntent)
        .filter(WorkspaceTableTriggerIntent.id == ctx["intent_id"])
        .with_for_update()
        .one_or_none()
    )
    if intent is None:
        raise WorkspaceTableTriggerRefusal(REFUSAL_INTENT_MISSING)
    if (
        _token(intent.workspace_id) != ctx["workspace_id"]
        or _token(intent.tenant_id) != ctx["tenant_id"]
        or _token(intent.table_id) != ctx["table_id"]
        or _token(intent.receipt_id) != ctx["receipt_id"]
        or _token(intent.binding_id) != ctx["binding_id"]
        or intent.binding_revision != ctx["binding_revision"]
        or _token(intent.event_type) != ctx["event_type"]
        or _token(intent.source) != ctx["source"]
    ):
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_CHANGED)
    status = _token(intent.status)
    if status not in (
            INTENT_STATUS_PENDING, INTENT_STATUS_RESERVED,
            INTENT_STATUS_DELIVERED):
        raise WorkspaceTableTriggerRefusal(REFUSAL_INTENT_MISSING)
    if status == INTENT_STATUS_PENDING:
        claimed_intent = db.execute(
            update(WorkspaceTableTriggerIntent).where(
                WorkspaceTableTriggerIntent.id == ctx["intent_id"],
                WorkspaceTableTriggerIntent.status == INTENT_STATUS_PENDING,
                WorkspaceTableTriggerIntent.binding_id == ctx["binding_id"],
                WorkspaceTableTriggerIntent.binding_revision
                == ctx["binding_revision"],
            ).values(
                status=INTENT_STATUS_RESERVED,
                attempts=WorkspaceTableTriggerIntent.attempts + 1,
                last_error=None,
            ).execution_options(synchronize_session=False)
        )
        if getattr(claimed_intent, "rowcount", 0) != 1:
            raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_CHANGED)
    elif status == INTENT_STATUS_DELIVERED:
        # A concurrent retry may have completed acknowledgment already.
        pass

    workflow = _load_scoped_saved_workflow(binding, actor)
    if workflow.get("enabled") is not True:
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_DISABLED)
    projection = _build_internal_projection(workflow, binding)
    if (
        not isinstance(expected_snapshot, Mapping)
        or dict(expected_snapshot) != projection
    ):
        raise WorkspaceTableTriggerRefusal(REFUSAL_SNAPSHOT_CHANGED)


def _verify_correction_receipt_for_binding(
    db: Any, receipt: Any, *, binding: Any, identity: Dict[str, str],
) -> None:
    if receipt is None:
        raise WorkspaceTableTriggerRefusal(REFUSAL_CORRECTION_RECEIPT_MISSING)
    source = getattr(receipt, "source", None)
    if not isinstance(source, str) or not source.strip():
        raise WorkspaceTableTriggerRefusal(REFUSAL_SOURCE_MISSING)
    if _is_workflow_origin(source):
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_ORIGIN)
    if (
        _token(receipt.workspace_id) != identity["workspace_id"]
        or _token(receipt.tenant_id) != identity["tenant_id"]
        or _token(receipt.table_id) != _token(binding.table_id)
        or _token(receipt.event_type) != _token(binding.event_type)
    ):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_CORRECTION_RECEIPT_MISMATCH)


async def validate_workspace_table_trigger_preflight(
    db: Any,
    execution_id: str,
    state: Mapping[str, Any],
    admission: Mapping[str, Any],
    identity: Dict[str, str],
    actor: Any,
    workflow: Any,
) -> bool:
    """Reject a frozen internal trigger receipt that no longer matches reality."""
    from core import workflow_endpoints
    from core.execution_state_manager import EVENT_ADMISSION_KEY
    from core.models import AuditLog, User
    from core.workflow_event_admission import EventAdmissionError, payload_digest
    from core.workflow_event_reservation_audit import audit_id, verify
    from core.workflow_event_worker import (
        _actor_has_run_permission,
        _actor_is_active,
    )
    from core.workspace_table_models import (
        WorkspaceTableCorrectionReceipt,
        WorkspaceTableTriggerBinding,
    )

    execution_id = _token(execution_id)
    if not execution_id or not isinstance(admission, Mapping):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISSING)
    if not _is_internal_source(admission.get("source")):
        raise WorkspaceTableTriggerRefusal(REFUSAL_SOURCE_MISSING)
    if any(not _token(identity.get(key))
           for key in ("user_id", "tenant_id", "workspace_id")):
        raise WorkspaceTableTriggerRefusal(REFUSAL_ACTOR_UNAVAILABLE)
    if (
        actor is None
        or _token(getattr(actor, "id", None)) != identity["user_id"]
        or not _actor_is_active(actor)
        or not _actor_has_run_permission(actor)
    ):
        raise WorkspaceTableTriggerRefusal(REFUSAL_AUTHORIZATION_REVOKED)
    if workflow_endpoints._caller_scope(actor) != identity:
        raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_SCOPE)

    workflow_id = _token(state.get("workflow_id"))
    binding_id = _token(admission.get("connection_id"))
    subscription_id = _token(admission.get("subscription_id"))
    event_type = _token(admission.get("event_type"))
    receipt_id = _token(admission.get("provider_event_id"))
    if (not binding_id or not subscription_id or not event_type
            or not receipt_id):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH)
    if (
        _token(admission.get("execution_id")) != execution_id
        or _token(admission.get("workflow_id")) != workflow_id
        or _token(admission.get("tenant_id")) != identity["tenant_id"]
        or _token(admission.get("workspace_id")) != identity["workspace_id"]
        or _token(admission.get("owner_id")) != identity["user_id"]
    ):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH)

    binding = (
        db.query(WorkspaceTableTriggerBinding)
        .filter(WorkspaceTableTriggerBinding.id == binding_id)
        .one_or_none()
    )
    _validate_binding_fields(
        binding,
        binding_id=binding_id,
        workspace_id=identity["workspace_id"],
        tenant_id=identity["tenant_id"],
        table_id=_token(getattr(binding, "table_id", None)),
        owner_id=identity["user_id"],
        workflow_id=workflow_id,
        trigger_node_id=subscription_id,
        event_type=event_type,
        require_enabled=True,
    )

    receipt = (
        db.query(WorkspaceTableCorrectionReceipt)
        .filter(WorkspaceTableCorrectionReceipt.id == receipt_id)
        .one_or_none()
    )
    _verify_correction_receipt_for_binding(
        db, receipt, binding=binding, identity=identity)

    if not isinstance(workflow, Mapping):
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_MISSING)
    saved_ids = {
        _token(workflow.get("id")),
        _token(workflow.get("workflow_id")),
    }
    saved_ids.discard("")
    if workflow_id not in saved_ids or len(saved_ids) > 1:
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_CHANGED)
    created_by = workflow.get("created_by")
    tenant_id = workflow.get("tenant_id")
    workspace_id = workflow.get("workspace_id")
    if not isinstance(created_by, str) or not created_by.strip():
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_UNOWNED)
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_UNSCOPED)
    if not isinstance(workspace_id, str) or not workspace_id.strip():
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_UNSCOPED)
    if created_by.strip() != identity["user_id"]:
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_UNOWNED)
    if (tenant_id.strip() != identity["tenant_id"]
            or workspace_id.strip() != identity["workspace_id"]):
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_UNSCOPED)
    if not workflow_endpoints._is_visible_to_user(workflow, actor):
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_UNOWNED)
    if workflow.get("enabled") is not True:
        raise WorkspaceTableTriggerRefusal(REFUSAL_WORKFLOW_DISABLED)

    projection = _build_internal_projection(workflow, binding)
    snapshot = admission.get("workflow_snapshot")
    if not isinstance(snapshot, Mapping):
        raise WorkspaceTableTriggerRefusal(REFUSAL_SNAPSHOT_MISSING)
    if dict(snapshot) != projection:
        raise WorkspaceTableTriggerRefusal(REFUSAL_SNAPSHOT_CHANGED)

    inputs = state.get("input_data")
    if not isinstance(inputs, Mapping):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH)
    event = inputs.get("event")
    if not isinstance(event, Mapping):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH)
    if (
        _token(event.get("tenant_id")) != identity["tenant_id"]
        or _token(event.get("workspace_id")) != identity["workspace_id"]
        or _token(event.get("owner_id")) != identity["user_id"]
        or _token(event.get("connection_id")) != binding_id
        or _token(event.get("source")) != WORKSPACE_TABLE_TRIGGER_SOURCE
        or _token(event.get("event_type")) != event_type
        or _token(event.get("provider_event_id")) != receipt_id
    ):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH)
    try:
        if payload_digest(dict(event.get("payload") or {})) != admission.get(
                "payload_digest"):
            raise WorkspaceTableTriggerRefusal(
                REFUSAL_RESERVATION_RECEIPT_MISMATCH)
    except EventAdmissionError as exc:
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH) from exc

    marker = audit_id(execution_id)
    audit_row = db.query(AuditLog).filter(AuditLog.id == marker).one_or_none()
    if audit_row is None:
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISSING)
    if admission.get("reservation_audit_id") != marker:
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH)
    try:
        verify(db, execution_id, state, identity)
    except EventAdmissionError as exc:
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH) from exc
    return True


async def preflight_workspace_table_trigger_event(
    db: Any,
    execution_id: str,
    state: Mapping[str, Any],
    admission: Mapping[str, Any],
    identity: Dict[str, str],
    actor: Any,
    workflow: Any,
) -> bool:
    return await validate_workspace_table_trigger_preflight(
        db,
        execution_id,
        state,
        admission,
        identity,
        actor,
        workflow,
    )


async def _verify_persisted_reservation(
    manager: Any,
    event_id: str,
    ctx: Dict[str, Any],
    *,
    reservation_audit: bool = True,
) -> Dict[str, Any]:
    from core.execution_state_manager import frozen_execution_identity
    from core.workflow_event_admission import EventAdmissionError, payload_digest
    from core.workflow_event_reservation_audit import audit_id, verify

    state = await manager.get_execution_state(event_id)
    if not isinstance(state, dict):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISSING)
    context = state.get("context")
    if isinstance(context, str):
        import json

        try:
            context = json.loads(context)
        except (TypeError, ValueError):
            context = None
    admission = (
        context.get("_atom_event_admission")
        if isinstance(context, Mapping) else None
    )
    if not isinstance(admission, dict):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISSING)
    expected = {
        "execution_id": event_id,
        "workflow_id": ctx["workflow_id"],
        "tenant_id": ctx["tenant_id"],
        "workspace_id": ctx["workspace_id"],
        "owner_id": ctx["owner_id"],
        "subscription_id": ctx["trigger_node_id"],
        "connection_id": ctx["binding_id"],
        "source": WORKSPACE_TABLE_TRIGGER_SOURCE,
        "event_type": ctx["event_type"],
        "provider_event_id": ctx["receipt_id"],
    }
    if any(
        _token(admission.get(key)) != _token(value)
        for key, value in expected.items()
    ):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH)
    snapshot = admission.get("workflow_snapshot")
    if not isinstance(snapshot, Mapping):
        raise WorkspaceTableTriggerRefusal(REFUSAL_SNAPSHOT_MISSING)
    try:
        if (
            dict(snapshot) != ctx["projection"]
            or payload_digest(dict(snapshot))
            != payload_digest(ctx["projection"])
        ):
            raise WorkspaceTableTriggerRefusal(REFUSAL_SNAPSHOT_CHANGED)
    except EventAdmissionError as exc:
        raise WorkspaceTableTriggerRefusal(REFUSAL_SNAPSHOT_CHANGED) from exc

    inputs = state.get("input_data")
    if frozen_execution_identity(inputs) != ctx["identity"]:
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH)
    event = inputs.get("event") if isinstance(inputs, Mapping) else None
    if not isinstance(event, Mapping):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH)
    if (
        _token(event.get("tenant_id")) != ctx["tenant_id"]
        or _token(event.get("workspace_id")) != ctx["workspace_id"]
        or _token(event.get("owner_id")) != ctx["owner_id"]
        or _token(event.get("connection_id")) != ctx["binding_id"]
        or _token(event.get("source")) != WORKSPACE_TABLE_TRIGGER_SOURCE
        or _token(event.get("event_type")) != ctx["event_type"]
        or _token(event.get("provider_event_id")) != ctx["receipt_id"]
    ):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH)
    try:
        if payload_digest(dict(event.get("payload") or {})) != admission.get(
                "payload_digest"):
            raise WorkspaceTableTriggerRefusal(
                REFUSAL_RESERVATION_RECEIPT_MISMATCH)
    except EventAdmissionError as exc:
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH) from exc

    if reservation_audit:
        if _token(admission.get("reservation_audit_id")) != audit_id(event_id):
            raise WorkspaceTableTriggerRefusal(
                REFUSAL_RESERVATION_RECEIPT_MISMATCH)

        async def proof(session):
            def run(sync_db):
                verify(sync_db, event_id, state, ctx["identity"])

            await session.run_sync(run)

        try:
            await manager.verify_event_authority(proof)
        except EventAdmissionError as exc:
            raise WorkspaceTableTriggerRefusal(
                REFUSAL_RESERVATION_RECEIPT_MISMATCH) from exc
    return state


def _acknowledge_intent(
    ctx: Dict[str, Any], db_factory: Any,
) -> bool:
    """Acknowledge only after the persisted reservation has been verified."""
    from core.workspace_table_models import (
        WorkspaceTableTriggerBinding,
        WorkspaceTableTriggerIntent,
    )

    with db_factory() as db:
        intent = (
            db.query(WorkspaceTableTriggerIntent)
            .filter(WorkspaceTableTriggerIntent.id == ctx["intent_id"])
            .with_for_update()
            .one_or_none()
        )
        if intent is None:
            return False
        if _token(intent.status) == INTENT_STATUS_DELIVERED:
            return True
        if _token(intent.status) not in (
                INTENT_STATUS_PENDING, INTENT_STATUS_RESERVED):
            return False
        if (
            _token(intent.binding_id) != ctx["binding_id"]
            or intent.binding_revision != ctx["binding_revision"]
            or _token(intent.receipt_id) != ctx["receipt_id"]
        ):
            raise WorkspaceTableTriggerRefusal(REFUSAL_BINDING_CHANGED)
        binding = (
            db.query(WorkspaceTableTriggerBinding)
            .filter(WorkspaceTableTriggerBinding.id == ctx["binding_id"])
            .one_or_none()
        )
        _validate_binding_fields(
            binding,
            binding_id=ctx["binding_id"],
            workspace_id=ctx["workspace_id"],
            tenant_id=ctx["tenant_id"],
            table_id=ctx["table_id"],
            revision=ctx["binding_revision"],
            owner_id=ctx["owner_id"],
            workflow_id=ctx["workflow_id"],
            trigger_node_id=ctx["trigger_node_id"],
            event_type=ctx["event_type"],
            require_enabled=True,
        )
        intent.status = INTENT_STATUS_DELIVERED
        intent.delivered_at = _now()
        intent.last_error = None
        db.commit()
        return True


def _mark_intent_refused(
    db_factory: Any, intent_id: str, failure_code: str,
) -> None:
    from core.workspace_table_models import WorkspaceTableTriggerIntent

    try:
        with db_factory() as db:
            intent = (
                db.query(WorkspaceTableTriggerIntent)
                .filter(WorkspaceTableTriggerIntent.id == intent_id)
                .with_for_update()
                .one_or_none()
            )
            if intent is None:
                return
            if _token(intent.status) not in (
                    INTENT_STATUS_PENDING, INTENT_STATUS_RESERVED):
                return
            intent.status = INTENT_STATUS_REFUSED
            intent.last_error = str(failure_code)
            db.commit()
    except Exception as exc:  # noqa: BLE001 - refusal recording is best effort
        logger.warning(
            "Workspace table trigger refusal record deferred (%s)",
            type(exc).__name__)


def _record_deferred_failure(
    db_factory: Any, intent_id: str, exc: BaseException,
) -> None:
    from core.workspace_table_models import WorkspaceTableTriggerIntent

    try:
        with db_factory() as db:
            intent = (
                db.query(WorkspaceTableTriggerIntent)
                .filter(WorkspaceTableTriggerIntent.id == intent_id)
                .one_or_none()
            )
            if intent is None:
                return
            if _token(intent.status) not in (
                    INTENT_STATUS_PENDING, INTENT_STATUS_RESERVED):
                return
            intent.last_error = f"deferred:{type(exc).__name__}"
            db.commit()
    except Exception:  # noqa: BLE001 - transient path must stay non-fatal
        pass


async def _dispatch_one_intent(
    intent_id: str,
    *,
    db_factory: Any,
    manager: Any,
) -> str:
    from core import workflow_endpoints
    from core.models import User
    from core.workspace_table_models import (
        WorkspaceTableTriggerBinding,
        WorkspaceTableTriggerIntent,
    )
    from core.workflow_event_admission import (
        EventAdmissionError,
        EventScopeConflict,
        ReservationResult,
        WorkflowEvent,
        WorkflowEventAdmissionCoordinator,
        payload_digest,
    )
    from core.workflow_event_reservation_audit import (
        MARKER,
        audit_id,
        stage,
        verify,
    )
    from core.workflow_event_worker import (
        _PermanentRefusal,
        _actor_has_run_permission,
        _actor_is_active,
        _load_current_actor,
        _validate_definition,
    )

    with db_factory() as db:
        intent = (
            db.query(WorkspaceTableTriggerIntent)
            .filter(WorkspaceTableTriggerIntent.id == intent_id)
            .one_or_none()
        )
        if intent is None or not _eligible_intent(intent):
            return "skipped"
        try:
            ctx = _prepare_intent_context(db, intent)
            actor = _load_current_actor(db, ctx["owner_id"])
            workflow = _load_scoped_saved_workflow(
                _workflow_binding_view(ctx), actor)
            try:
                await _validate_definition(
                    db, actor, ctx["workflow_id"], workflow)
            except _PermanentRefusal as exc:
                raise WorkspaceTableTriggerRefusal(
                    exc.failure_code, str(exc)) from exc
        except WorkspaceTableTriggerRefusal:
            raise
        except Exception:
            raise

    identity = ctx["identity"]
    projection = ctx["projection"]
    event = WorkflowEvent(
        tenant_id=ctx["tenant_id"],
        workspace_id=ctx["workspace_id"],
        owner_id=ctx["owner_id"],
        connection_id=ctx["binding_id"],
        source=WORKSPACE_TABLE_TRIGGER_SOURCE,
        event_type=ctx["event_type"],
        provider_event_id=ctx["receipt_id"],
        payload=ctx["payload"],
        occurred_at=None,
    )

    async def lookup(key):
        state = await manager.get_execution_state(key.event_id)
        if state is None:
            async def missing_proof(session):
                def run(sync_db):
                    try:
                        verify(sync_db, key.event_id, None, identity)
                    except EventAdmissionError as exc:
                        raise WorkspaceTableTriggerRefusal(
                            REFUSAL_RESERVATION_RECEIPT_MISSING) from exc

                await session.run_sync(run)

            await manager.verify_event_authority(missing_proof)
            return None

        context = state.get("context")
        if isinstance(context, str):
            import json

            try:
                context = json.loads(context)
            except (TypeError, ValueError):
                context = None
        admission = (
            context.get("_atom_event_admission")
            if isinstance(context, Mapping) else None
        )
        expected_snapshot = (
            admission.get("workflow_snapshot")
            if isinstance(admission, Mapping) else None
        )
        if not isinstance(expected_snapshot, Mapping):
            raise WorkspaceTableTriggerRefusal(REFUSAL_SNAPSHOT_MISSING)

        async def existing_proof(session):
            def run(sync_db):
                _claim_reservation_authority_sync(
                    sync_db, ctx, expected_snapshot=expected_snapshot)
                try:
                    verify(sync_db, key.event_id, state, identity)
                except EventAdmissionError as exc:
                    raise WorkspaceTableTriggerRefusal(
                        REFUSAL_RESERVATION_RECEIPT_MISMATCH) from exc

            await session.run_sync(run)

        await manager.verify_event_authority(existing_proof)
        receipt = _receipt_from_state(state)
        if receipt.owner_id != identity["user_id"]:
            raise EventScopeConflict(
                "Original event receipt belongs to a different owner")
        return receipt

    async def reserve(candidate):
        admission = candidate.admission_context
        admission = dict(admission, **{MARKER: audit_id(candidate.event_id)})

        async def claim_reservation(session):
            def run(sync_db):
                _claim_reservation_authority_sync(
                    sync_db, ctx, expected_snapshot=projection)
                stage(sync_db, candidate, identity)

            await session.run_sync(run)

        state, created = await manager.reserve_event_execution(
            candidate.workflow_id,
            dict(candidate.input_data),
            execution_id=candidate.event_id,
            identity=identity,
            admission=admission,
            reservation_guard=claim_reservation,
        )

        async def proof(session):
            def run(sync_db):
                try:
                    verify(sync_db, candidate.event_id, state, identity)
                except EventAdmissionError as exc:
                    raise WorkspaceTableTriggerRefusal(
                        REFUSAL_RESERVATION_RECEIPT_MISMATCH) from exc

            await session.run_sync(run)

        await manager.verify_event_authority(proof)
        winner = _receipt_from_state(state)
        if winner.owner_id != identity["user_id"]:
            raise EventScopeConflict(
                "Original event receipt belongs to a different owner")
        return ReservationResult(winner, created=created)

    coordinator = WorkflowEventAdmissionCoordinator(lookup, reserve)
    try:
        admitted = await coordinator.admit(event, projection)
    except WorkspaceTableTriggerRefusal:
        raise
    except EventAdmissionError as exc:
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH, str(exc)) from exc
    if admitted is None:
        raise WorkspaceTableTriggerRefusal(REFUSAL_NOT_ADMITTED)

    winner = admitted.receipt
    if (
        _token(winner.workflow_id) != ctx["workflow_id"]
        or _token(winner.connection_id) != ctx["binding_id"]
        or _token(winner.source) != WORKSPACE_TABLE_TRIGGER_SOURCE
        or _token(winner.event_type) != ctx["event_type"]
        or _token(winner.provider_event_id) != ctx["receipt_id"]
        or _token(winner.subscription_id) != ctx["trigger_node_id"]
        or _token(winner.owner_id) != ctx["owner_id"]
    ):
        raise WorkspaceTableTriggerRefusal(
            REFUSAL_RESERVATION_RECEIPT_MISMATCH)
    try:
        if (
            dict(winner.workflow_snapshot) != projection
            or payload_digest(dict(winner.workflow_snapshot))
            != payload_digest(projection)
        ):
            raise WorkspaceTableTriggerRefusal(REFUSAL_SNAPSHOT_CHANGED)
    except (TypeError, ValueError, EventAdmissionError) as exc:
        raise WorkspaceTableTriggerRefusal(REFUSAL_SNAPSHOT_CHANGED) from exc

    await _verify_persisted_reservation(
        manager, admitted.event_id, ctx, reservation_audit=True)
    if not _acknowledge_intent(ctx, db_factory):
        raise RuntimeError("Intent acknowledgment did not match the current row")
    return "delivered"


async def dispatch_workspace_table_trigger_intents_once(
    limit: int = WORKSPACE_TABLE_TRIGGER_BATCH_LIMIT,
    db_factory: Any = None,
    manager: Any = None,
    *,
    db: Any = None,
) -> int:
    """One bounded pass over eligible committed row-trigger intents.

    A single intent's transient failure is deferred without touching later
    intents or the external source worker.  Permanent refusals are recorded on
    the intent while retaining its append-only correction receipt.
    """
    from core.workspace_table_models import WorkspaceTableTriggerIntent

    if not isinstance(limit, int) or isinstance(limit, bool):
        candidate = limit
        limit = WORKSPACE_TABLE_TRIGGER_BATCH_LIMIT
        if db_factory is None and db is None:
            if hasattr(candidate, "query"):
                db = candidate
            elif callable(candidate):
                db_factory = candidate
    if db_factory is None and db is not None:
        if callable(db) and not hasattr(db, "query"):
            db_factory = db
        else:
            @contextmanager
            def _db_session_factory():
                yield db

            db_factory = _db_session_factory
    if db_factory is None:
        from core.database import get_db_session

        db_factory = get_db_session
    if manager is None:
        from core.execution_state_manager import get_state_manager

        manager = get_state_manager()
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = WORKSPACE_TABLE_TRIGGER_BATCH_LIMIT
    if limit <= 0:
        return 0
    limit = min(limit, WORKSPACE_TABLE_TRIGGER_MAX_BATCH_LIMIT)

    with db_factory() as db:
        intents = (
            db.query(WorkspaceTableTriggerIntent)
            .filter(
                WorkspaceTableTriggerIntent.status.in_(
                    (INTENT_STATUS_PENDING, INTENT_STATUS_RESERVED)),
                WorkspaceTableTriggerIntent.binding_id.isnot(None),
                WorkspaceTableTriggerIntent.binding_revision.isnot(None),
            )
            .order_by(
                WorkspaceTableTriggerIntent.created_at.asc(),
                WorkspaceTableTriggerIntent.id.asc(),
            )
            .limit(limit)
            .all()
        )
        intent_ids = [str(item.id) for item in intents if _eligible_intent(item)]

    processed = 0
    for intent_id in intent_ids:
        try:
            result = await _dispatch_one_intent(
                intent_id, db_factory=db_factory, manager=manager)
            if result == "delivered":
                processed += 1
        except asyncio.CancelledError:
            raise
        except WorkspaceTableTriggerRefusal as exc:
            _mark_intent_refused(db_factory, intent_id, exc.failure_code)
        except Exception as exc:  # noqa: BLE001 - one row must not block peers
            logger.warning(
                "Workspace table trigger intent %s deferred (%s)",
                intent_id, type(exc).__name__)
            _record_deferred_failure(db_factory, intent_id, exc)
    return processed


# Compatibility aliases used by callers/tests that name the bounded pass
# differently.
process_workspace_table_trigger_intents_once = (
    dispatch_workspace_table_trigger_intents_once
)
process_pending_workspace_table_trigger_intents_once = (
    dispatch_workspace_table_trigger_intents_once
)
dispatch_pending_workspace_table_trigger_intents_once = (
    dispatch_workspace_table_trigger_intents_once
)
run_workspace_table_trigger_dispatch_once = (
    dispatch_workspace_table_trigger_intents_once
)
workspace_table_trigger_dispatch_once = (
    dispatch_workspace_table_trigger_intents_once
)
preflight_workspace_table_trigger_dispatch = (
    preflight_workspace_table_trigger_event
)
workspace_table_trigger_preflight = preflight_workspace_table_trigger_event
preflight_workspace_table_trigger = preflight_workspace_table_trigger_event
project_workspace_table_trigger_workflow = _build_internal_projection
build_workspace_table_trigger_projection = _build_internal_projection
