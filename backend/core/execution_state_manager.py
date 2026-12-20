"""
Execution State Manager

Handles persistence of workflow execution state using SQLAlchemy async ORM.
Supports both SQLite and PostgreSQL backends.

MIGRATED: Now uses SQLAlchemy async ORM instead of raw SQL via database_manager
"""

from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from typing import Any, Dict, List, Optional, Tuple
import uuid
from sqlalchemy import case, func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.database import get_async_db_session
from core.models import WorkflowExecution
import threading

logger = logging.getLogger(__name__)

# Reserved execution-input key carrying the authenticated caller's frozen
# scope. The durable writer only persists it from the explicit, trusted
# ``identity`` argument; a copy already present in caller-supplied
# ``input_data`` is stripped. Defined here because the state manager is the
# component that stamps the persisted row and owns the durable channel.
EXECUTION_SCOPE_KEY = "_atom_execution_scope"

# Reserved execution-context key carrying the server-authored event admission
# for a deterministically reserved event receipt. Production recovery reads
# this key to claim the run. A caller-supplied copy in ``input_data`` is
# stripped; only the explicit ``admission`` argument is persisted, and it is
# never duplicated into the event input.
EVENT_ADMISSION_KEY = "_atom_event_admission"

# Reserved execution-context key carrying resume values for an admitted event
# run. The original event ``input_data`` is immutable reservation proof, so
# resume inputs are persisted here and overlaid only for execution.
EVENT_RESUME_INPUTS_CONTEXT_KEY = "_atom_event_resume_inputs"

# Reserved execution-context receipt for ordinary manual graph runs that opted
# into branch proof through the normal execute POST. ``create_execution`` stamps
# it in the same INSERT as the execution row:
#   execution_id, workflow_id, definition_digest, nodes (node-id list), and
#   edges ({ordinal, id, source, target, conditional} only).
# Conditions, step inputs and parameters are intentionally not persisted.
# Terminal proof evidence is a separate compact
# ``_atom_manual_branch_decisions`` list of {ordinal, outcome} entries; neither
# key exists for legacy, event, compiled or scheduled runs.
MANUAL_GRAPH_CONTEXT_KEY = "_atom_manual_graph"
MANUAL_BRANCH_CONTEXT_KEY = "_atom_manual_branch_decisions"

# Reserved execution-context receipt binding an ordinary manual/scheduled run
# to the canonical saved workflow definition it started from. The durable
# writer stamps only {execution_id, workflow_id, definition_digest} from an
# explicit non-empty server-supplied digest; caller input_data never creates
# or changes it, and it coexists with the manual-graph and event receipts.
DEFINITION_BINDING_CONTEXT_KEY = "_atom_definition_binding"

_SCOPE_KEYS = ("tenant_id", "workspace_id", "user_id")

_TERMINAL_EXECUTION_STATUSES = (
    "COMPLETED", "PARTIAL", "FAILED", "CANCELLED",
)

_EVENT_ID_PREFIX = "evt_"


INVOICE_LAUNCH_WORKFLOW_ID = "htn_invoice_followup"
_INVOICE_LAUNCH_CONTEXT_KEY = "_atom_stock_invoice_launch"
_INVOICE_LAUNCH_SCHEMA = "stock_invoice_launch.v1"
# Reserved execution-input key for the server-stamped invoice intent digest.
INVOICE_INTENT_KEY = "_atom_invoice_intent"
#: The exact invoice number reserved with an invoice-launch execution.
INVOICE_NUMBER_KEY = "invoice_number"
#: Reserved execution-context key for the explicit stock-invoice owner.
INVOICE_ACCOUNT_OWNER_CONTEXT_KEY = "_atom_account_owner_user_id"
INVOICE_LAUNCH_NAMESPACE = uuid.uuid5(
    uuid.NAMESPACE_URL, "atom:invoice-launch:htn_invoice_followup"
)
_MAX_IDEMPOTENCY_KEY_LENGTH = 255


class InvoiceLaunchConflict(RuntimeError, ValueError):
    """An invoice idempotency slot is already bound to another intent.

    ``ValueError`` is kept in the base list for older callers that classified
    an owner/intent conflict as a value error.  New code can catch the exact
    typed conflict for both a sequential reread and a primary-key race.
    """


_INVOICE_LAUNCH_CONFLICT_MESSAGE = (
    "idempotency key is already bound to another invoice or account owner"
)


def _invoice_intent_digest(invoice_number: str) -> str:
    return hashlib.sha256(
        invoice_number.encode("utf-8", "surrogatepass")
    ).hexdigest()


def _invoice_launch_slot(identity: Dict[str, str], idempotency_key: str) -> str:
    """Return the deterministic execution id for a scoped idempotency key."""
    material = json.dumps(
        [
            identity["tenant_id"],
            identity["workspace_id"],
            identity["user_id"],
            idempotency_key,
        ],
        separators=(",", ":"),
    )
    return str(uuid.uuid5(INVOICE_LAUNCH_NAMESPACE, material))


def _is_execution_id_primary_key_violation(error: IntegrityError) -> bool:
    """True only for a duplicate ``execution_id`` primary-key conflict.

    ``str(IntegrityError)`` names every INSERT column and exposes its
    parameters, including on an unrelated constraint, so the text of the
    wrapped error is never used for classification. SQLite is matched by the
    original driver error's exact duplicate-column list. PostgreSQL is
    matched by the driver's ``23505`` SQLSTATE together with the exact
    primary-key constraint name, including an asyncpg exception supplied as
    ``orig.__cause__``.
    """
    orig = getattr(error, "orig", None)
    if orig is None:
        return False

    table = getattr(WorkflowExecution, "__table__", None)
    table_name = getattr(WorkflowExecution, "__tablename__", None) or getattr(
        table, "name", None
    )
    table_name = str(table_name or "workflow_executions")

    if str(orig).strip() == (
        f"UNIQUE constraint failed: {table_name}.execution_id"
    ):
        return True

    candidates = [orig]
    cause = getattr(orig, "__cause__", None)
    if cause is not None:
        candidates.append(cause)

    expected_constraint = getattr(
        getattr(table, "primary_key", None), "name", None
    ) or f"{table_name}_pkey"
    for candidate in candidates:
        sqlstate = (
            getattr(candidate, "sqlstate", None)
            or getattr(candidate, "pgcode", None)
            or getattr(candidate, "code", None)
        )
        if str(sqlstate) != "23505":
            continue
        constraint_name = getattr(candidate, "constraint_name", None)
        if not constraint_name:
            diag = getattr(candidate, "diag", None)
            constraint_name = getattr(diag, "constraint_name", None)
        if constraint_name == expected_constraint:
            return True
    return False


def _normalize_invoice_account_owner(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(
            "account_owner_user_id must be a non-empty string")
    owner = value.strip()
    if not owner:
        raise ValueError(
            "account_owner_user_id must be a non-empty string")
    return owner


def _prepare_invoice_launch_slot(
    invoice_number: str,
    identity: Optional[Dict[str, Any]],
    idempotency_key: str,
    account_owner_user_id: Optional[str],
) -> Tuple[str, Dict[str, str], Optional[str], str]:
    """Validate a launch request and derive its deterministic slot.

    Shared by the write reservation and the read-only replay lookup so both
    reject malformed requests identically and address the same slot.
    """
    if type(invoice_number) is not str or not invoice_number.strip():
        raise ValueError("invoice_number must be a non-blank string")
    if type(idempotency_key) is not str or not idempotency_key.strip():
        raise ValueError("idempotency_key must be a non-blank string")
    if len(idempotency_key) > _MAX_IDEMPOTENCY_KEY_LENGTH:
        raise ValueError("idempotency_key is too long")
    account_owner = _normalize_invoice_account_owner(
        account_owner_user_id)

    trusted = normalize_execution_identity(identity)
    if any(not trusted.get(key) for key in _SCOPE_KEYS):
        raise ValueError(
            "identity must include tenant_id, workspace_id and user_id"
        )

    digest = _invoice_intent_digest(invoice_number)
    execution_id = _invoice_launch_slot(trusted, idempotency_key)
    return digest, trusted, account_owner, execution_id


def _stored_invoice_account_owner(execution: Any) -> Optional[str]:
    raw_context = getattr(execution, "context", None)
    if isinstance(raw_context, dict):
        context = dict(raw_context)
    else:
        try:
            context = json.loads(raw_context) if raw_context else {}
        except (TypeError, ValueError) as exc:
            raise ValueError("workflow execution context is malformed") from exc
    if not isinstance(context, dict):
        raise ValueError("workflow execution context is malformed")
    value = context.get(INVOICE_ACCOUNT_OWNER_CONTEXT_KEY)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(
            "workflow execution account owner binding is malformed")
    owner = value.strip()
    if not owner or owner != value:
        raise ValueError(
            "workflow execution account owner binding is malformed")
    return owner


def _is_matching_invoice_reservation(
    execution: Optional[WorkflowExecution],
    digest: str,
    trusted: Dict[str, str],
    account_owner_user_id: Optional[str] = None,
) -> bool:
    """Validate the raw durable row owns the replaying caller's frozen scope."""
    if execution is None:
        return False
    if execution.workflow_id != INVOICE_LAUNCH_WORKFLOW_ID:
        return False
    context = decode_json_object(execution.context)
    if context.get(_INVOICE_LAUNCH_CONTEXT_KEY) != {
        "schema": _INVOICE_LAUNCH_SCHEMA,
        "execution_id": execution.execution_id,
    }:
        return False

    actor = trusted.get("user_id") or ""
    tenant = trusted.get("tenant_id") or ""
    if not actor or not tenant:
        return False
    if normalize_scope_token(execution.user_id) != actor:
        return False
    if normalize_scope_token(execution.owner_id) != actor:
        return False
    if normalize_scope_token(execution.tenant_id) != tenant:
        return False

    try:
        inputs = json.loads(execution.input_data) if execution.input_data else {}
    except (TypeError, ValueError):
        return False
    if not isinstance(inputs, dict):
        return False
    number = inputs.get(INVOICE_NUMBER_KEY)
    if (type(number) is not str or inputs.get(INVOICE_INTENT_KEY) != digest
            or _invoice_intent_digest(number) != digest):
        return False
    if normalize_execution_identity(inputs.get(EXECUTION_SCOPE_KEY)) != trusted:
        return False
    try:
        stored_owner = _stored_invoice_account_owner(execution)
    except ValueError:
        return False
    return stored_owner == account_owner_user_id


def _active_invoice_account_owner_scope(tenant_id: str):
    from core.models import User

    return (
        User.tenant_id == tenant_id,
        User.is_active.is_(True),
        func.lower(User.status) == "active",
    )


def read_invoice_account_owner_options(db: Session, identity: Dict[str, str]):
    """List currently eligible owners without making a launch reservation."""
    from core.models import User, Workspace, user_workspaces
    from core.workflow_event_worker import _actor_has_run_permission, _actor_is_active

    user_id = identity.get("user_id")
    workspace_id = identity.get("workspace_id")
    tenant_id = identity.get("tenant_id")
    if not all((user_id, workspace_id, tenant_id)):
        raise PermissionError("Invoice launch scope is required")
    with db.no_autoflush:
        actor = db.get(User, user_id, populate_existing=True)
        if (actor is None or actor.tenant_id != tenant_id
                or actor.workspace_id != workspace_id or not _actor_is_active(actor)
                or not _actor_has_run_permission(actor)):
            raise PermissionError("Invoice launch caller authority changed")
        workspace = db.scalar(select(Workspace.id).where(
            Workspace.id == workspace_id,
            Workspace.tenant_id == tenant_id,
            func.lower(func.trim(func.coalesce(Workspace.status, ""))).in_(
                ("", "active", "trial")),
        ))
        if workspace is None:
            raise PermissionError("Invoice launch workspace is unavailable")
        membership = select(user_workspaces.c.user_id).where(
            user_workspaces.c.user_id == User.id,
            user_workspaces.c.workspace_id == workspace_id,
        ).exists()
        rows = db.execute(select(User.id, User.first_name, User.last_name).where(
            *_active_invoice_account_owner_scope(tenant_id),
            (User.workspace_id == workspace_id) | membership,
        ).order_by(User.first_name, User.last_name, User.id)).all()
    return [
        {"id": row.id, "label": " ".join(
            name for name in (row.first_name, row.last_name) if name
        ).strip() or row.id}
        for row in rows
    ]


def _claim_invoice_launch_authority(
    db: Session, identity: Dict[str, str], account_owner: Optional[str],
) -> None:
    """Bind current invoice launch authority in the reservation transaction."""
    from core.models import User, Workspace, user_workspaces
    from core.workflow_event_worker import _actor_has_run_permission, _actor_is_active

    tenant_id = identity["tenant_id"]
    workspace_id = identity["workspace_id"]
    workspace = db.execute(
        update(Workspace).where(
            Workspace.id == workspace_id,
            Workspace.tenant_id == tenant_id,
            func.lower(func.trim(func.coalesce(Workspace.status, ""))).in_(
                ("", "active", "trial")),
        ).values(status=Workspace.status, updated_at=Workspace.updated_at)
    )
    if workspace.rowcount != 1:
        raise PermissionError("Invoice launch workspace is unavailable")

    result = db.execute(select(User).where(User.id == identity["user_id"]))
    actor = result.scalar_one_or_none()
    if (actor is None or actor.tenant_id != tenant_id
            or actor.workspace_id != workspace_id or not _actor_is_active(actor)
            or not _actor_has_run_permission(actor)):
        raise PermissionError("Invoice launch caller authority changed")
    caller = db.execute(update(User).where(
        User.id == actor.id,
        User.workspace_id == workspace_id,
        User.tenant_id == tenant_id,
        User.status == actor.status,
        User.is_active.is_(True),
        User.role == actor.role,
    ).values(status=User.status, updated_at=User.updated_at))
    if caller.rowcount != 1:
        raise PermissionError("Invoice launch caller authority changed")

    if account_owner is None:
        return
    result = db.execute(select(User.workspace_id).where(
        User.id == account_owner,
        *_active_invoice_account_owner_scope(tenant_id),
    ))
    owner = result.one_or_none()
    if owner is None:
        raise PermissionError("Invoice account owner is unavailable")
    claimed_owner = db.execute(update(User).where(
        User.id == account_owner,
        User.tenant_id == tenant_id,
        User.workspace_id == owner.workspace_id,
        User.is_active.is_(True),
        func.lower(User.status) == "active",
    ).values(status=User.status, updated_at=User.updated_at))
    if claimed_owner.rowcount != 1:
        raise PermissionError("Invoice account owner is unavailable")
    if owner.workspace_id == workspace_id:
        return
    membership = db.execute(update(user_workspaces).where(
        user_workspaces.c.user_id == account_owner,
        user_workspaces.c.workspace_id == workspace_id,
    ).values(user_id=user_workspaces.c.user_id))
    if membership.rowcount != 1:
        raise PermissionError("Invoice account owner is unavailable")


def _claim_invoice_launch_snapshot(
    db: Session, execution_id: str,
) -> Optional[Dict[str, Any]]:
    """Attest the stock reservation using the caller's transaction."""
    statement = select(WorkflowExecution).where(
        WorkflowExecution.execution_id == execution_id)
    original = (db.execute(statement)).scalar_one_or_none()
    if original is None or original.workflow_id != INVOICE_LAUNCH_WORKFLOW_ID:
        return None
    inputs = decode_json_object(original.input_data)
    trusted = frozen_execution_identity(inputs)
    if not all(trusted.get(key) for key in _SCOPE_KEYS):
        raise InvoiceLaunchConflict("Invoice reservation scope is invalid")
    digest = inputs.get(INVOICE_INTENT_KEY)
    try:
        account_owner = _stored_invoice_account_owner(original)
    except ValueError as exc:
        raise InvoiceLaunchConflict("Invoice reservation context is invalid") from exc
    if not _is_matching_invoice_reservation(original, digest, trusted, account_owner):
        raise InvoiceLaunchConflict("Invoice reservation is not verified")

    _claim_invoice_launch_authority(db, trusted, account_owner)
    current = (db.execute(
        statement.with_for_update().execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if not _is_matching_invoice_reservation(current, digest, trusted, account_owner):
        raise InvoiceLaunchConflict("Invoice reservation changed during readback")
    snapshot = {
        "execution_id": execution_id,
        "invoice_number": inputs[INVOICE_NUMBER_KEY],
        "identity": trusted,
        "account_owner_user_id": account_owner,
        "status": current.status,
        "version": current.version,
    }
    return snapshot


def normalize_scope_token(value: Any) -> str:
    """Normalize an authoritative identity value to a JSON/pickle-safe token.

    Auth providers hand ids back as strings, ints or UUIDs. Anything else
    (an ORM object, a claim container, a boolean) is not a provable identity
    and is dropped instead of being stringified into the frozen scope.
    """
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (str, int, uuid.UUID)):
        return str(value).strip()
    return ""


def normalize_execution_identity(
    identity: Optional[Dict[str, Any]],
) -> Dict[str, str]:
    """Normalize an explicit, trusted execution identity mapping.

    Only the scope keys are read. Missing or non-provable values are dropped;
    they are never invented from caller input.
    """
    if not isinstance(identity, dict):
        return {}
    normalized: Dict[str, str] = {}
    for key in _SCOPE_KEYS:
        token = normalize_scope_token(identity.get(key))
        if token:
            normalized[key] = token
    return normalized


def frozen_execution_identity(
    input_data: Optional[Dict[str, Any]],
) -> Dict[str, str]:
    """Return the trusted, server-frozen identity from execution inputs.

    Only the reserved scope key is read; plain caller keys named ``user_id``,
    ``owner_id`` or ``tenant_id`` in job input are never identity.
    """
    if not isinstance(input_data, dict):
        return {}
    return normalize_execution_identity(input_data.get(EXECUTION_SCOPE_KEY))


# ---------------------------------------------------------------------------
# Workflow event admissions
#
# Event runs are ordinary WorkflowExecution rows with a reserved id prefix and
# a server-owned admission record in the JSON ``context`` column.  Keeping the
# admission in ``context`` means no schema migration is needed; the prefix is
# also the fast, indexed discriminator used by the dispatcher lookup.
# ---------------------------------------------------------------------------

EVENT_EXECUTION_ID_PREFIX = "evt_"
EVENT_ADMISSION_CONTEXT_KEY = "_atom_event_admission"
EVENT_CLAIM_CONTEXT_KEY = "_atom_event_claim"

#: The dispatcher page is deliberately bounded even when a caller asks for more.
EVENT_LIST_MAX_LIMIT = 500
_EVENT_LIST_BATCH_SIZE = 100


def is_event_execution_id(execution_id: Any) -> bool:
    """Whether ``execution_id`` belongs to the reserved workflow-event space."""
    if execution_id is None:
        return False
    return str(execution_id).startswith(EVENT_EXECUTION_ID_PREFIX)


def decode_json_object(value: Any) -> Dict[str, Any]:
    """Return a persisted JSON value as a dict, tolerating every stored shape."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {}
    return dict(value) if isinstance(value, dict) else {}


def event_admission(context: Any) -> Optional[Dict[str, Any]]:
    """Return the server-owned event admission record from a context value."""
    admission = decode_json_object(context).get(EVENT_ADMISSION_CONTEXT_KEY)
    return dict(admission) if isinstance(admission, dict) else None


def event_admission_matches(context: Any, execution_id: Any) -> bool:
    """Whether a persisted context carries the exact receipt for this row."""
    admission = event_admission(context)
    if admission is None:
        return False
    return str(admission.get("execution_id") or "") == str(execution_id or "")


def _current_event_owner(now: datetime) -> Dict[str, Any]:
    """Identify this process for a claim, without introducing a new table.

    Ownership metadata is advisory: recovery only acts on it when the normal
    ``owner_liveness`` check can prove the owner dead.  If the ownership module
    is unavailable the hostname still makes the claim auditable, while recovery
    treats the owner as UNKNOWN and leaves the row alone.
    """
    host = ""
    try:
        from core.execution_ownership import HOSTNAME
        host = HOSTNAME
    except Exception:  # noqa: BLE001 - ownership is optional for the claim itself
        import socket
        host = socket.gethostname()
    return {
        "pid": os.getpid(),
        "host": host,
        "token": str(uuid.uuid4()),
        "claimed_at": now.isoformat(),
    }


def _require_event_execution_id(execution_id: Any) -> str:
    """Return a valid ``evt_...`` row identity or reject the reservation."""
    if (
        not isinstance(execution_id, str)
        or not execution_id.startswith(_EVENT_ID_PREFIX)
        or len(execution_id) <= len(_EVENT_ID_PREFIX)
        or any(character.isspace() for character in execution_id)
    ):
        raise ValueError("execution_id must be a valid evt_ identity")
    return execution_id


def _require_event_admission(
    execution_id: str,
    admission: Any,
) -> Dict[str, Any]:
    """Copy the server-authored admission and require the exact row identity."""
    if not isinstance(admission, dict):
        raise ValueError("admission must be a dict")
    admitted_id = admission.get("execution_id")
    if not isinstance(admitted_id, str) or admitted_id != execution_id:
        raise ValueError(
            "admission.execution_id must exactly match the reserved execution id"
        )
    return dict(admission)


def _require_event_scope(
    identity: Optional[Dict[str, Any]],
) -> Dict[str, str]:
    """Require the complete normalized trusted tenant/workspace/user scope."""
    trusted = normalize_execution_identity(identity)
    if any(not trusted.get(key) for key in _SCOPE_KEYS):
        raise ValueError(
            "trusted execution scope must include tenant_id, workspace_id and user_id"
        )
    return trusted


def _validate_existing_reservation(
    existing: Dict[str, Any],
    *,
    execution_id: str,
    workflow_id: str,
    trusted: Dict[str, str],
    receipt: Dict[str, Any],
    stored_receipt: Optional[Dict[str, Any]],
) -> None:
    """Reject a duplicate row that does not describe the same reservation.

    A collision is only an idempotent replay when the stored row is the same
    workflow, carries exactly the requested trusted scope and receipt, and its
    context names this same event admission. The winning event payload and
    subscription are intentionally not compared: the first writer owns them.
    """
    if existing.get("workflow_id") != workflow_id:
        raise ValueError(
            f"Reservation collision for {execution_id}: stored workflow "
            "does not match the requested workflow"
        )

    stored_scope = frozen_execution_identity(existing.get("input_data"))
    if stored_scope != trusted:
        raise ValueError(
            f"Reservation collision for {execution_id}: stored trusted scope "
            "does not match the requested trusted scope"
        )

    if stored_receipt != receipt:
        raise ValueError(
            f"Reservation collision for {execution_id}: stored receipt "
            "does not match the requested receipt"
        )

    stored_context = existing.get("context")
    stored_admission = (
        stored_context.get(EVENT_ADMISSION_KEY)
        if isinstance(stored_context, dict)
        else None
    )
    stored_admission_id = (
        stored_admission.get("execution_id")
        if isinstance(stored_admission, dict)
        else None
    )
    if stored_admission_id != execution_id:
        raise ValueError(
            f"Reservation collision for {execution_id}: stored event admission "
            "id does not match the requested admission id"
        )


class ExecutionStateManager:
    """
    Manages the state of workflow executions.
    Persists state to database to allow resuming after restarts.

    Migrated to use SQLAlchemy async ORM instead of raw SQL.
    """

    async def create_execution(
        self,
        workflow_id: str,
        input_data: Dict[str, Any],
        *,
        identity: Optional[Dict[str, Any]] = None,
        manual_graph: Optional[Dict[str, Any]] = None,
        definition_digest: Optional[str] = None,
    ) -> str:
        """Initialize a new execution state.

        ``identity`` is the explicit, trusted scope supplied by the caller that
        authenticated the run (``WorkflowEngine.start_workflow``). It is the
        only source of durable ownership; a reserved marker already present in
        ``input_data`` is untrusted and stripped, so a direct caller cannot
        stamp a receipt by crafting job input. The normalized trusted scope is
        kept in the persisted inputs for the engine (and every later resume).

        ``definition_digest`` is the canonical workflow definition digest
        computed server-side by ``WorkflowEngine.start_workflow`` from the
        exact saved definition being executed. Only an explicit non-empty
        string is persisted, under its own compact context key with this
        row's execution and workflow ids; ``input_data`` never supplies or
        alters it.

        ``manual_graph`` is the already-validated compact plan built by the
        engine for the normal manual graph POST only. When present it is
        stamped with this row's execution/workflow identity and written in the
        same INSERT; no caller-supplied context is accepted here.

        The row's ``user_id``/``owner_id``/``tenant_id`` are stamped only when
        the trusted scope proves an actor together with both tenant and
        workspace. A trusted ownerless scope (a legacy schedule with no actor)
        keeps its tenant/workspace in the inputs but leaves all receipt columns
        NULL: stamping the tenant alone would turn it into tenant-wide
        visibility in the read filter.
        """
        execution_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)

        durable_inputs = dict(input_data) if isinstance(input_data, dict) else {}
        durable_inputs.pop(EXECUTION_SCOPE_KEY, None)
        durable_inputs.pop(INVOICE_INTENT_KEY, None)
        durable_inputs.pop(DEFINITION_BINDING_CONTEXT_KEY, None)
        trusted = normalize_execution_identity(identity)
        if trusted:
            durable_inputs[EXECUTION_SCOPE_KEY] = trusted

        actor_user_id = trusted.get("user_id") or ""
        tenant_id = trusted.get("tenant_id") or ""
        workspace_id = trusted.get("workspace_id") or ""
        if actor_user_id and tenant_id and workspace_id:
            receipt = {
                "user_id": actor_user_id,
                "owner_id": actor_user_id,
                "tenant_id": tenant_id,
            }
        else:
            receipt = {"user_id": None, "owner_id": None, "tenant_id": None}

        durable_context: Dict[str, Any] = {}
        digest = (
            definition_digest.strip()
            if isinstance(definition_digest, str) else ""
        )
        if digest:
            durable_context[DEFINITION_BINDING_CONTEXT_KEY] = {
                "execution_id": execution_id,
                "workflow_id": workflow_id,
                "definition_digest": digest,
            }
        if (isinstance(manual_graph, dict)
                and manual_graph.get("definition_digest")):
            # Copy only the compact receipt fields. Nothing else from a plan
            # (conditions, inputs, parameters) can leak into the context.
            durable_context[MANUAL_GRAPH_CONTEXT_KEY] = {
                "execution_id": execution_id,
                "workflow_id": workflow_id,
                "definition_digest": str(
                    manual_graph.get("definition_digest") or ""),
                "nodes": list(manual_graph.get("nodes") or []),
                "edges": [
                    {
                        "ordinal": edge.get("ordinal"),
                        "id": edge.get("id"),
                        "source": edge.get("source"),
                        "target": edge.get("target"),
                        "conditional": bool(edge.get("conditional")),
                    }
                    for edge in (manual_graph.get("edges") or [])
                    if isinstance(edge, dict)
                ],
            }
            if manual_graph.get("classifier_steps"):
                durable_context[MANUAL_GRAPH_CONTEXT_KEY]["classifier_steps"] = list(
                    manual_graph["classifier_steps"])

        async with get_async_db_session() as db:
            execution = WorkflowExecution(
                execution_id=execution_id,
                workflow_id=workflow_id,
                status="PENDING",
                input_data=json.dumps(durable_inputs),
                steps=json.dumps({}),  # steps
                outputs=json.dumps({}),  # outputs
                context=json.dumps(durable_context),  # context
                version=1,  # initial version
                created_at=now,
                updated_at=now,
                **receipt,
            )

            db.add(execution)
            await db.commit()

        logger.debug(f"Created execution {execution_id} for workflow {workflow_id}")
        return execution_id

    async def reserve_invoice_launch(
        self,
        invoice_number: str,
        *,
        identity: Optional[Dict[str, Any]],
        idempotency_key: str,
        account_owner_user_id: Optional[str] = None,
    ) -> Tuple[str, bool]:
        """Reserve one deterministic invoice-launch execution.

        Returns ``(execution_id, created)``. Replaying the same scoped
        idempotency key and invoice returns the existing execution; reusing the
        key for another invoice or explicit account owner raises
        :class:`InvoiceLaunchConflict`.

        When supplied, the account owner is bound to the reservation before
        any review or assignment exists, so a later competing retry cannot
        silently substitute a different owner for the same approved review.
        """
        digest, trusted, account_owner, execution_id = (
            _prepare_invoice_launch_slot(
                invoice_number, identity, idempotency_key, account_owner_user_id
            )
        )

        now = datetime.now(timezone.utc)
        receipt = {
            "user_id": trusted["user_id"],
            "owner_id": trusted["user_id"],
            "tenant_id": trusted["tenant_id"],
        }
        try:
            async with get_async_db_session() as db:
                await db.run_sync(_claim_invoice_launch_authority, trusted, account_owner)
                execution = WorkflowExecution(
                    execution_id=execution_id,
                    workflow_id=INVOICE_LAUNCH_WORKFLOW_ID,
                    status="PENDING",
                    input_data=json.dumps(
                        {
                            "invoice_number": invoice_number,
                            EXECUTION_SCOPE_KEY: trusted,
                            INVOICE_INTENT_KEY: digest,
                        }
                    ),
                    steps=json.dumps({}),
                    outputs=json.dumps({}),
                    context=json.dumps({
                        _INVOICE_LAUNCH_CONTEXT_KEY: {
                            "schema": _INVOICE_LAUNCH_SCHEMA,
                            "execution_id": execution_id,
                        },
                        **({INVOICE_ACCOUNT_OWNER_CONTEXT_KEY: account_owner}
                           if account_owner is not None else {}),
                    }),
                    version=1,
                    created_at=now,
                    updated_at=now,
                    **receipt,
                )
                db.add(execution)
                await db.commit()
        except IntegrityError as error:
            if not _is_execution_id_primary_key_violation(error):
                raise
            original = await self.find_invoice_launch_reservation(
                invoice_number, identity=trusted, idempotency_key=idempotency_key,
                account_owner_user_id=account_owner)
            if original is None:
                raise
            return original, False

        original = await self.find_invoice_launch_reservation(
            invoice_number, identity=trusted, idempotency_key=idempotency_key,
            account_owner_user_id=account_owner)
        if original is None:
            raise RuntimeError("Committed invoice reservation could not be read back")
        return original, True

    async def find_invoice_launch_reservation(
        self,
        invoice_number: str,
        *,
        identity: Optional[Dict[str, Any]],
        idempotency_key: str,
        account_owner_user_id: Optional[str] = None,
    ) -> Optional[str]:
        """Find the durable execution already reserved for this exact intent.

        Returns the scoped execution id, or ``None`` when the slot is absent.
        The lookup only reads: it never inserts, changes status, commits or
        dispatches a review. An occupied slot bound to another invoice, owner
        or scope raises the same :class:`InvoiceLaunchConflict` as
        :meth:`reserve_invoice_launch`.
        """
        digest, trusted, account_owner, execution_id = (
            _prepare_invoice_launch_slot(
                invoice_number, identity, idempotency_key, account_owner_user_id
            )
        )

        async with get_async_db_session() as db:
            await db.run_sync(_claim_invoice_launch_authority, trusted, account_owner)
            result = await db.execute(select(WorkflowExecution).where(
                WorkflowExecution.execution_id == execution_id))
            existing = result.scalar_one_or_none()
            if existing is None:
                await db.rollback()
                return None
            if not _is_matching_invoice_reservation(
                existing, digest, trusted, account_owner
            ):
                raise InvoiceLaunchConflict(_INVOICE_LAUNCH_CONFLICT_MESSAGE)
            await db.rollback()
            return execution_id

    async def read_invoice_launch_snapshot(
        self, execution_id: str,
    ) -> Optional[Dict[str, Any]]:
        """Reconstruct a server-owned reservation for approval or recovery.

        A normal execution sharing the public catalogue ID has no stock
        reservation marker and cannot enter this continuation.
        """
        async with get_async_db_session() as db:
            snapshot = await db.run_sync(_claim_invoice_launch_snapshot, execution_id)
            await db.rollback()
            return snapshot

    async def verify_event_authority(self, authority_guard) -> None:
        """Recheck receipt-only source authority against this store's session factory."""
        async with get_async_db_session() as db:
            await authority_guard(db)
            await db.commit()

    async def reserve_event_execution(
        self,
        workflow_id: str,
        input_data: Dict[str, Any],
        *,
        execution_id: str,
        identity: Optional[Dict[str, Any]] = None,
        admission: Dict[str, Any],
        reservation_guard=None,
    ) -> Tuple[Dict[str, Any], bool]:
        """Atomically reserve one durable execution row for an event receipt.

        The caller owns the deterministic ``evt_...`` execution id, derived
        from the stable logical receipt key, so editing a subscription does
        not create a second execution for the same receipt. The primary key
        insert is the uniqueness test: the first writer persists its complete
        event input and server-authored admission context, and every later
        writer receives that same persisted state unchanged with
        ``created=False``.

        The admission is stored only in the row ``context`` because production
        recovery reads
        ``WorkflowExecution.context["_atom_event_admission"]["execution_id"]``
        to claim the run. The event input is kept separately and never carries
        a copy of the admission. A duplicate is only treated as an
        already-reserved receipt when the stored workflow, trusted scope,
        receipt columns and admission id all describe this same reservation.
        No queuing or execution is performed here; this method only reserves
        the row.
        """
        execution_id = _require_event_execution_id(execution_id)
        durable_admission = _require_event_admission(execution_id, admission)
        durable_admission["execution_id"] = execution_id
        trusted = _require_event_scope(identity)

        now = datetime.now(timezone.utc)

        durable_inputs = dict(input_data) if isinstance(input_data, dict) else {}
        durable_inputs.pop(EXECUTION_SCOPE_KEY, None)
        durable_inputs.pop(INVOICE_INTENT_KEY, None)
        durable_inputs.pop(EVENT_ADMISSION_KEY, None)
        durable_inputs[EXECUTION_SCOPE_KEY] = trusted

        durable_context = {EVENT_ADMISSION_KEY: durable_admission}
        if durable_admission.get("workflow_snapshot") is not None:
            from core.workflow_endpoints import _workflow_revision
            from core.workflow_qualification_event_binding import bind_event_definition

            durable_context = bind_event_definition(
                durable_context, execution_id=execution_id, workflow_id=workflow_id,
                revision=_workflow_revision,
            )

        actor_user_id = trusted["user_id"]
        tenant_id = trusted["tenant_id"]
        receipt = {
            "user_id": actor_user_id,
            "owner_id": actor_user_id,
            "tenant_id": tenant_id,
        }

        try:
            async with get_async_db_session() as db:
                # Trusted source adapters can claim their current authority in
                # this same transaction, before a new reservation is written.
                if reservation_guard is not None:
                    await reservation_guard(db)
                await db.execute(
                    insert(WorkflowExecution).values(
                        execution_id=execution_id,
                        workflow_id=workflow_id,
                        status="PENDING",
                        input_data=json.dumps(durable_inputs),
                        steps=json.dumps({}),
                        outputs=json.dumps({}),
                        context=json.dumps(durable_context),
                        version=1,
                        created_at=now,
                        updated_at=now,
                        **receipt,
                    )
                )
                await db.commit()
        except IntegrityError:
            existing = await self.get_execution_state(execution_id)
            if existing is None:
                raise
            stored_receipt = await self._get_execution_receipt(execution_id)
            if stored_receipt is None:
                raise
            _validate_existing_reservation(
                existing,
                execution_id=execution_id,
                workflow_id=workflow_id,
                trusted=trusted,
                receipt=receipt,
                stored_receipt=stored_receipt,
            )
            return existing, False

        state = await self.get_execution_state(execution_id)
        if state is None:
            raise RuntimeError(
                f"Reserved execution {execution_id} could not be read back"
            )
        return state, True

    async def _get_execution_receipt(
        self, execution_id: str
    ) -> Optional[Dict[str, Any]]:
        """Read only the durable receipt columns for a duplicate check."""
        async with get_async_db_session() as db:
            result = await db.execute(
                select(
                    WorkflowExecution.user_id,
                    WorkflowExecution.owner_id,
                    WorkflowExecution.tenant_id,
                ).where(WorkflowExecution.execution_id == execution_id)
            )
            row = result.one_or_none()

        if row is None:
            return None
        return {
            "user_id": row.user_id,
            "owner_id": row.owner_id,
            "tenant_id": row.tenant_id,
        }

    async def update_step_status(
        self,
        execution_id: str,
        step_id: str,
        status: str,
        output: Optional[Dict[str, Any]] = None,
        error: Optional[str] = None
    ):
        """Update the status and output of a specific step"""
        state = await self.get_execution_state(execution_id)
        if not state:
            raise ValueError(f"Execution {execution_id} not found")

        # Update steps map
        steps = state["steps"]
        if step_id not in steps:
            steps[step_id] = {
                "id": step_id,
                "created_at": datetime.now(timezone.utc).isoformat()
            }

        step_state = steps[step_id]
        step_state["status"] = status
        step_state["updated_at"] = datetime.now(timezone.utc).isoformat()

        if output is not None:
            step_state["output"] = output
            state["outputs"][step_id] = output

        if error is not None:
            step_state["error"] = error

        # Update DB with version increment
        async with get_async_db_session() as db:
            await db.execute(
                update(WorkflowExecution)
                .where(WorkflowExecution.execution_id == execution_id)
                .values(
                    steps=json.dumps(steps),
                    outputs=json.dumps(state["outputs"]),
                    version=WorkflowExecution.version + 1,
                    updated_at=datetime.now(timezone.utc)
                )
            )
            await db.commit()

    async def update_execution_status(
        self,
        execution_id: str,
        status: str,
        error: Optional[str] = None,
        *,
        context_patch: Optional[Dict[str, Any]] = None,
        expected_version: Optional[int] = None,
    ) -> bool:
        """Update the overall execution status and report whether it matched.

        A durable ``CANCELLED`` is authoritative over later runner writes.
        Cancellation may be accepted by a different engine instance (or by an
        API/UI surface) than the one still executing the workflow, so a late
        ``RUNNING``, ``PAUSED``, ``COMPLETED``, ``PARTIAL`` or ``FAILED`` write
        must not replace it. Repeating the cancellation itself stays allowed.
        The check is part of the SQL update so two workers cannot race between
        reading the status and writing it.

        ``context_patch`` optionally merges server-authored values into the
        existing execution context in the same version-guarded UPDATE as the
        status. That path also refuses to touch an already terminal row. With
        no patch the historical status-only write is unchanged.

        Terminal statuses also record ``completed_at`` atomically with the
        same UTC timestamp used for ``updated_at``. Repeating the same terminal
        status preserves an already-recorded completion time (including a
        legacy NULL) instead of backfilling one, while a genuine retry back to
        a nonterminal status clears the stale completion metadata.

        Returns ``True`` when the conditional UPDATE matched a row. ``False``
        means the write was rejected (for example the row is already
        ``CANCELLED``): callers must not publish or announce the status change
        they attempted. Older/fake managers that return ``None`` remain
        compatible; only an explicit ``False`` is a rejection.
        """
        normalized_status = str(status or "").strip().upper()
        is_terminal = normalized_status in {
            "COMPLETED", "PARTIAL", "FAILED", "CANCELLED",
        }
        now = datetime.now(timezone.utc)

        if expected_version is not None and (
            context_patch is None
            or isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 0
        ):
            return False

        values = {
            "status": status,
            "error": error,
            "version": WorkflowExecution.version + 1,
            "updated_at": now,
        }
        if is_terminal:
            values["completed_at"] = case(
                (
                    func.upper(WorkflowExecution.status)
                    == normalized_status,
                    WorkflowExecution.completed_at,
                ),
                else_=now,
            )
        else:
            # A retry moved the row back to a live status; do not leave a
            # completion time from its previous terminal attempt behind.
            values["completed_at"] = None

        async with get_async_db_session() as db:
            if context_patch is not None:
                # CAS on the observed version so a concurrent context/status
                # writer is never overwritten. Terminal rows (including a
                # durable CANCELLED) fail closed before any bytes change.
                for _ in range(3):
                    observed = await db.execute(select(
                        WorkflowExecution.context,
                        WorkflowExecution.version,
                    ).where(
                        WorkflowExecution.execution_id == execution_id
                    ))
                    row = observed.first()
                    if row is None:
                        return False
                    stored_context, observed_version = row
                    if (
                        expected_version is not None
                        and observed_version != expected_version
                    ):
                        return False
                    if isinstance(stored_context, dict):
                        merged_context = dict(stored_context)
                    elif isinstance(stored_context, str):
                        if not stored_context:
                            merged_context = {}
                        else:
                            try:
                                merged_context = json.loads(stored_context)
                            except (TypeError, ValueError):
                                return False
                            if not isinstance(merged_context, dict):
                                return False
                    elif stored_context is None:
                        merged_context = {}
                    else:
                        return False
                    merged_context.update(context_patch)
                    statement = update(WorkflowExecution).where(
                        WorkflowExecution.execution_id == execution_id,
                        WorkflowExecution.version == observed_version,
                        func.coalesce(
                            func.upper(WorkflowExecution.status), ""
                        ).notin_(_TERMINAL_EXECUTION_STATUSES),
                    )
                    patched_values = dict(values)
                    patched_values["context"] = json.dumps(merged_context)
                    result = await db.execute(
                        statement.values(**patched_values))
                    await db.commit()
                    rowcount = getattr(result, "rowcount", 0)
                    if rowcount and rowcount > 0:
                        return True
                    if expected_version is not None:
                        return False
                return False

            statement = update(WorkflowExecution).where(
                WorkflowExecution.execution_id == execution_id
            )
            if normalized_status != "CANCELLED":
                statement = statement.where(
                    func.coalesce(
                        func.upper(WorkflowExecution.status), ""
                    ) != "CANCELLED"
                )
            result = await db.execute(statement.values(**values))
            await db.commit()
            rowcount = getattr(result, "rowcount", 0)
            return bool(rowcount and rowcount > 0)

    async def claim_event_execution(
        self,
        execution_id: str,
        owner: Optional[Dict[str, Any]] = None,
        *,
        now: Optional[datetime] = None,
    ) -> bool:
        """Atomically claim one admitted event run by moving PENDING -> RUNNING.

        This is deliberately separate from :meth:`update_execution_status`:
        the manual/resume write is a general status assignment, while an event
        dispatch claim must be a single-winner compare-and-set.  Exactly one
        caller can observe ``True`` for a given PENDING row; every later or
        concurrent caller observes ``False`` and performs no work.

        Only the reserved ``evt_`` id space is eligible, and the persisted
        context must carry the exact server-owned admission receipt for this
        execution id.  Manual/cron rows (and evt_ rows with a missing or
        mismatched receipt) are never touched here.

        The winner records lightweight ownership in ``context``.  Because that
        rewrites a field read before the update, the CAS includes the observed
        version (and the observed context when it is stored as text) so a
        concurrent context writer makes the claim lose instead of being
        overwritten.  Nothing about an interrupted RUNNING run is replayed here.
        """
        execution_id = str(execution_id or "")
        if not is_event_execution_id(execution_id):
            return False

        timestamp = now or datetime.now(timezone.utc)
        claim_owner = owner
        if claim_owner is None:
            claim_owner = _current_event_owner(timestamp)
        if not isinstance(claim_owner, dict) or not claim_owner:
            return False

        async with get_async_db_session() as db:
            stored = await db.execute(
                select(
                    WorkflowExecution.execution_id,
                    WorkflowExecution.context,
                    WorkflowExecution.version,
                ).where(WorkflowExecution.execution_id == execution_id)
            )
            observed = stored.first()
            if observed is None:
                return False
            observed_id, observed_context, observed_version = observed

            # The receipt is the persisted admission record, not the id prefix
            # or anything supplied by this caller.
            if str(observed_id) != execution_id:
                return False
            if not event_admission_matches(observed_context, execution_id):
                return False

            context = decode_json_object(observed_context)
            context[EVENT_CLAIM_CONTEXT_KEY] = dict(claim_owner)

            conditions = [
                WorkflowExecution.execution_id == execution_id,
                func.upper(WorkflowExecution.status) == "PENDING",
                WorkflowExecution.version == observed_version,
            ]
            if observed_context is None:
                conditions.append(WorkflowExecution.context.is_(None))
            elif not isinstance(observed_context, (dict, list)):
                conditions.append(WorkflowExecution.context == observed_context)

            result = await db.execute(
                update(WorkflowExecution)
                .where(*conditions)
                .values(
                    status="RUNNING",
                    error=None,
                    version=WorkflowExecution.version + 1,
                    updated_at=timestamp,
                    context=json.dumps(context),
                )
            )
            await db.commit()
            rowcount = getattr(result, "rowcount", 0)
            return bool(rowcount and rowcount > 0)

    async def refuse_pending_event_execution(
        self,
        execution_id: str,
        *,
        expected_version: int,
        failure_code: str,
    ) -> bool:
        """Refuse only the observed PENDING event, preserving peer winners.

        A durable admission receipt and exact observed version are required.
        Temporary preflight failures must not call this method. No RUNNING,
        cancelled or newer row can be changed by a stale refusal.
        """
        if (not is_event_execution_id(execution_id)
                or type(expected_version) is not int or expected_version < 1
                or not isinstance(failure_code, str) or not failure_code.strip()):
            return False
        async with get_async_db_session() as db:
            result = await db.execute(select(
                WorkflowExecution.context, WorkflowExecution.version,
            ).where(WorkflowExecution.execution_id == execution_id))
            row = result.first()
            if row is None:
                return False
            context, version = row
            if version != expected_version or not event_admission_matches(context, execution_id):
                return False
            conditions = [
                WorkflowExecution.execution_id == execution_id,
                func.upper(WorkflowExecution.status) == "PENDING",
                WorkflowExecution.version == expected_version,
            ]
            if context is None:
                conditions.append(WorkflowExecution.context.is_(None))
            elif not isinstance(context, (dict, list)):
                conditions.append(WorkflowExecution.context == context)
            timestamp = datetime.now(timezone.utc)
            updated = await db.execute(update(WorkflowExecution).where(*conditions).values(
                status="FAILED", error=failure_code,
                version=WorkflowExecution.version + 1,
                updated_at=timestamp, completed_at=timestamp,
            ))
            await db.commit()
            return bool(getattr(updated, "rowcount", 0))

    async def list_admitted_event_executions(
        self,
        limit: int = 100,
        *,
        after_execution_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return admitted, unclaimed event runs using bounded keyset paging.

        A run is eligible only when all of the following hold:

        * ``execution_id`` starts with the reserved ``evt_`` prefix;
        * its durable status is still ``PENDING`` (nothing has claimed it);
        * its persisted ``context`` contains the server-owned
          ``_atom_event_admission`` record; and
        * that record names this exact ``execution_id``.

        Prefix and status are the only SQL filters.  Admission equality is
        parsed from the persisted JSON in Python rather than matched as a
        substring, because a malformed or mismatched admission can contain a
        nested ``execution_id`` that happens to equal a later valid row.  A
        plain ``LIMIT`` after such a prefilter would let those rows starve the
        valid one forever.

        Paging is therefore a keyset walk ordered by the unique execution id.
        Every batch advances the cursor even when rows are rejected, so a page
        full of invalid receipts cannot stall the scan.  The requested limit is
        capped, and each SQL page is independently bounded.

        ``after_execution_id`` continues a bounded scan after the last
        returned opaque id. A polling consumer can preserve this cursor across
        ticks and wrap after exhaustion, so temporarily deferred first pages
        do not permanently hide later runnable events. Omission retains the
        existing first-page behavior.

        This method only looks; it never claims, requeues or replays anything.
        A separate dispatcher is responsible for calling
        :meth:`claim_event_execution` for each returned id.
        """
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 100
        if limit <= 0:
            return []
        limit = min(limit, EVENT_LIST_MAX_LIMIT)
        batch_size = min(max(limit, 1), _EVENT_LIST_BATCH_SIZE)

        runs: List[Dict[str, Any]] = []
        cursor_id: Optional[str] = after_execution_id

        async with get_async_db_session() as db:
            while len(runs) < limit:
                statement = select(WorkflowExecution).where(
                    func.substr(
                        WorkflowExecution.execution_id,
                        1,
                        len(EVENT_EXECUTION_ID_PREFIX),
                    ) == EVENT_EXECUTION_ID_PREFIX,
                    func.upper(WorkflowExecution.status) == "PENDING",
                )
                if cursor_id is not None:
                    statement = statement.where(
                        WorkflowExecution.execution_id > cursor_id
                    )
                statement = (
                    statement.order_by(WorkflowExecution.execution_id.asc())
                    .limit(batch_size)
                )

                result = await db.execute(statement)
                rows = result.scalars().all()
                if not rows:
                    break

                for row in rows:
                    execution_id = getattr(row, "execution_id", None)
                    cursor_id = str(execution_id)
                    if not event_admission_matches(
                        getattr(row, "context", None), execution_id
                    ):
                        continue

                    context = decode_json_object(
                        getattr(row, "context", None)
                    )
                    admission = context[EVENT_ADMISSION_CONTEXT_KEY]
                    created_at = getattr(row, "created_at", None)
                    updated_at = getattr(row, "updated_at", None)
                    completed_at = getattr(row, "completed_at", None)
                    runs.append({
                        "execution_id": execution_id,
                        "workflow_id": getattr(row, "workflow_id", None),
                        "status": getattr(row, "status", None),
                        "version": getattr(row, "version", None),
                        "input_data": decode_json_object(
                            getattr(row, "input_data", None)
                        ),
                        "steps": decode_json_object(
                            getattr(row, "steps", None)
                        ),
                        "outputs": decode_json_object(
                            getattr(row, "outputs", None)
                        ),
                        "context": context,
                        "created_at": (
                            created_at.isoformat() if created_at else None
                        ),
                        "updated_at": (
                            updated_at.isoformat() if updated_at else None
                        ),
                        "completed_at": (
                            completed_at.isoformat() if completed_at else None
                        ),
                        "error": getattr(row, "error", None),
                        "admission": dict(admission),
                    })
                    if len(runs) >= limit:
                        break

                # A short page proves the scan reached the end; a full page
                # always made forward progress through the cursor above.
                if len(rows) < batch_size:
                    break

        return runs

    async def update_execution_inputs(self, execution_id: str, new_inputs: Dict[str, Any]):
        """Update execution inputs (e.g. for resume).

        An admitted event row keeps its original ``input_data`` byte-for-byte:
        that value is part of the durable reservation proof. Resume values are
        persisted separately in the execution context and are overlaid only by
        the execution runner, so the proof, duplicate replay and audit checks
        still see the exact event payload that was reserved.
        """
        state = await self.get_execution_state(execution_id)
        if not state:
            raise ValueError(f"Execution {execution_id} not found")

        current_inputs = state["input_data"]
        incoming = dict(new_inputs)
        incoming.pop(EXECUTION_SCOPE_KEY, None)
        incoming.pop(INVOICE_INTENT_KEY, None)
        incoming.pop(DEFINITION_BINDING_CONTEXT_KEY, None)
        if state["context"].get(_INVOICE_LAUNCH_CONTEXT_KEY) == {
            "schema": _INVOICE_LAUNCH_SCHEMA,
            "execution_id": execution_id,
        }:
            incoming.pop(INVOICE_NUMBER_KEY, None)

        if (is_event_execution_id(execution_id)
                and event_admission_matches(
                    state.get("context"), execution_id)):
            # Never merge into the reserved event input. A CAS on the observed
            # version keeps concurrent claim/cancellation context writes from
            # being overwritten while the separate resume values are recorded.
            incoming.pop(EVENT_ADMISSION_KEY, None)
            async with get_async_db_session() as db:
                for _ in range(3):
                    observed = await db.execute(select(
                        WorkflowExecution.context,
                        WorkflowExecution.version,
                    ).where(
                        WorkflowExecution.execution_id == execution_id
                    ))
                    row = observed.first()
                    if row is None:
                        raise ValueError(
                            f"Execution {execution_id} not found")
                    stored_context, observed_version = row
                    if not event_admission_matches(
                            stored_context, execution_id):
                        raise RuntimeError(
                            f"Execution {execution_id} lost its event "
                            "admission while persisting resume inputs")
                    context = decode_json_object(stored_context)
                    resume = context.get(EVENT_RESUME_INPUTS_CONTEXT_KEY)
                    resume = dict(resume) if isinstance(resume, dict) else {}
                    resume.update(incoming)
                    context[EVENT_RESUME_INPUTS_CONTEXT_KEY] = resume
                    result = await db.execute(
                        update(WorkflowExecution)
                        .where(
                            WorkflowExecution.execution_id == execution_id,
                            WorkflowExecution.version == observed_version,
                        )
                        .values(
                            context=json.dumps(context),
                            version=WorkflowExecution.version + 1,
                            updated_at=datetime.now(timezone.utc),
                        )
                    )
                    await db.commit()
                    if getattr(result, "rowcount", 0):
                        return
                raise RuntimeError(
                    f"Execution {execution_id} changed while persisting "
                    "resume inputs")

        current_inputs.update(incoming)

        async with get_async_db_session() as db:
            await db.execute(
                update(WorkflowExecution)
                .where(WorkflowExecution.execution_id == execution_id)
                .values(
                    input_data=json.dumps(current_inputs),
                    version=WorkflowExecution.version + 1,
                    updated_at=datetime.now(timezone.utc)
                )
            )
            await db.commit()

    async def get_execution_state(self, execution_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve execution state from storage"""
        async with get_async_db_session() as db:
            result = await db.execute(
                select(WorkflowExecution).where(WorkflowExecution.execution_id == execution_id)
            )
            execution = result.scalar_one_or_none()

            if not execution:
                return None

            # Deserialize JSON fields
            try:
                return {
                    "execution_id": execution.execution_id,
                    "workflow_id": execution.workflow_id,
                    "status": execution.status,
                    "version": execution.version,
                    "input_data": json.loads(execution.input_data) if execution.input_data else {},
                    "steps": json.loads(execution.steps) if execution.steps else {},
                    "outputs": json.loads(execution.outputs) if execution.outputs else {},
                    "context": json.loads(execution.context) if execution.context else {},
                    "created_at": execution.created_at.isoformat() if execution.created_at else None,
                    "updated_at": execution.updated_at.isoformat() if execution.updated_at else None,
                    "error": execution.error
                }
            except Exception as e:
                logger.error(f"Error deserializing execution state {execution_id}: {e}")
                return None

    async def get_step_output(self, execution_id: str, step_id: str) -> Optional[Dict[str, Any]]:
        """Get the output of a specific step"""
        state = await self.get_execution_state(execution_id)
        if not state:
            return None
        return state["outputs"].get(step_id)


# Global instance
_state_manager = None
_state_manager_lock = __import__('threading').Lock()
def get_state_manager() -> ExecutionStateManager:
    global _state_manager
    if _state_manager is None:
        with _state_manager_lock:
            if _state_manager is None:
                _state_manager = ExecutionStateManager()
    return _state_manager
