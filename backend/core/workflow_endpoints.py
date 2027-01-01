from contextlib import contextmanager
import copy
from datetime import datetime
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
from typing import Any, Dict, List, Optional

from core.workflow_qualification_preference import (
    project_qualified_model_preference,
    validate_workflow_qualified_model_preferences,
)
import uuid
from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Response
from pydantic import BaseModel
from core.workflow_generated_event_binding import GeneratedEventBindingRequest
from sqlalchemy.orm import Session

from core.database import get_db
from core.execution_state_manager import frozen_execution_identity
from core.models import User
from core.personal_scope import (
    PERSONAL_TENANT_ID,
    PERSONAL_WORKSPACE_ID,
    is_bootstrap_identity,
    resolve_execution_scope,
)
from core.rbac_service import Permission, RBACService
from core.security_dependencies import require_permission
from core.scheduler_store import SchedulerStoreUnavailable
from core.workflow_security import require_workflow_executor

# Import AI workflow editor for natural language processing
logger = logging.getLogger(__name__)

try:
    from ai.workflow_nlu_editor import get_workflow_editor
    AI_EDITOR_AVAILABLE = True
except ImportError as e:
    logger.warning(f"AI workflow editor not available: {e}")
    AI_EDITOR_AVAILABLE = False

router = APIRouter()

# R67/R68: Workflows whose steps contain critical MCP actions (local machine
# exec, browser automation, messaging) execute the same tools the agent
# governance layer gates to AUTONOMOUS maturity (core/mcp_service.py
# critical_tools). The workflow trigger routes are role-routed only
# (WORKFLOW_RUN is granted to every member), so these steps must require
# the same role as workflow creation (WORKFLOW_MANAGE, TEAM_LEAD+). The gate
# lives in core/workflow_security.py so every trigger path shares it.

# Simple file-based storage for MVP
from core.workflow_catalog_path import workflow_catalog_path
WORKFLOWS_FILE = workflow_catalog_path()

# Shared writer guard for the catalog.
#
# Every JSON writer in this module goes through ``save_workflows`` (atomic
# replace) and the deployment/create/delete paths also hold the shared
# read-modify-write transaction below. The lock file is an advisory POSIX
# ``flock`` beside the single anchored catalog path; it is not a new data
# store. It serialises cooperating processes that use this module. It cannot
# make the SQL blueprint row and the JSON catalog one transaction, and it is
# not an exactly-once arbiter for non-cooperating writers — callers must
# reconcile the persisted row instead of claiming a rollback after a commit.
_STORE_THREAD_LOCK = threading.RLock()
_STORE_LOCAL = threading.local()


class WorkflowStoreError(RuntimeError):
    """Base class for shared catalog failures."""


class WorkflowStoreUnreadable(WorkflowStoreError):
    """An existing catalog file is corrupt/unreadable/wrong-shaped.

    Mutations must refuse without touching the existing bytes.
    """


class WorkflowStoreLockError(WorkflowStoreError):
    """A required filesystem lock exists but could not be acquired."""


@contextmanager
def _workflow_store_guard():
    depth = getattr(_STORE_LOCAL, "depth", 0)
    if depth:
        _STORE_LOCAL.depth = depth + 1
        try:
            yield
        finally:
            _STORE_LOCAL.depth -= 1
        return
    with _STORE_THREAD_LOCK:
        try:
            import fcntl
        except ImportError:
            # True platform limitation (no POSIX flock). The in-process RLock
            # still serialises this module's writers; cross-process
            # contention is truthful but not asserted as exactly-once.
            fcntl = None
        lock_handle = None
        acquired = False
        try:
            if fcntl is not None:
                lock_path = WORKFLOWS_FILE + ".lock"
                parent = os.path.dirname(os.path.abspath(lock_path))
                # A failure to create/open the lock must surface; never
                # continue writing unguarded after a failed lock attempt.
                try:
                    os.makedirs(parent, exist_ok=True)
                    lock_handle = open(lock_path, "a+")
                except OSError as exc:
                    raise WorkflowStoreLockError(
                        "catalog lock could not be opened; no write was "
                        "attempted") from exc
                try:
                    fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
                    acquired = True
                except OSError as exc:
                    raise WorkflowStoreLockError(
                        "catalog lock could not be acquired; no write was "
                        "attempted") from exc
            _STORE_LOCAL.depth = 1
            yield
        finally:
            _STORE_LOCAL.depth = 0
            if lock_handle is not None:
                try:
                    if acquired:
                        import fcntl as acquired_fcntl
                        acquired_fcntl.flock(
                            lock_handle.fileno(), acquired_fcntl.LOCK_UN)
                finally:
                    lock_handle.close()


def _read_existing_store_payload() -> Optional[List[Dict]]:
    """Strict read of the existing catalog.

    Returns ``None`` when there is no existing regular file (absent or a
    special target such as a device). Raises ``WorkflowStoreUnreadable`` for
    an existing regular file that cannot be read, is not valid JSON, is not a
    list, or contains non-object rows. Read-only callers may opt into the
    tolerant compatibility wrapper instead.
    """
    import stat

    try:
        file_stat = os.stat(WORKFLOWS_FILE)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise WorkflowStoreUnreadable(
            f"catalog {WORKFLOWS_FILE!r} cannot be inspected") from exc
    if not stat.S_ISREG(file_stat.st_mode):
        return None
    try:
        with open(WORKFLOWS_FILE, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        raise WorkflowStoreUnreadable(
            f"catalog {WORKFLOWS_FILE!r} cannot be read") from exc
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WorkflowStoreUnreadable(
            f"catalog {WORKFLOWS_FILE!r} is not valid JSON") from exc
    if not isinstance(payload, list) or not all(
            isinstance(item, dict) for item in payload):
        raise WorkflowStoreUnreadable(
            f"catalog {WORKFLOWS_FILE!r} is not a JSON list of objects")
    return payload


def _atomic_write_workflows(workflows: List[Dict]):
    """Write the whole catalog through one temp file + os.replace."""
    import stat

    try:
        target_stat = os.stat(WORKFLOWS_FILE)
    except FileNotFoundError:
        target_stat = None
    if target_stat is not None and not stat.S_ISREG(target_stat.st_mode):
        # Special files (device/FIFO) cannot be atomically replaced and hold
        # no authoritative catalog bytes; direct write is the general
        # contract for them.
        with open(WORKFLOWS_FILE, "w") as handle:
            json.dump(workflows, handle, indent=2)
        return
    directory = os.path.dirname(os.path.abspath(WORKFLOWS_FILE)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        prefix=".workflows.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(workflows, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, WORKFLOWS_FILE)
        try:
            dir_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    finally:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass


def load_workflows() -> List[Dict]:
    """Tolerant read path for existing display/read consumers.

    Corruption is logged and treated as an empty read here for compatibility;
    mutations never use this path and refuse instead.
    """
    try:
        payload = _read_existing_store_payload()
    except WorkflowStoreUnreadable as exc:
        logger.error("Failed to load workflows: %s", exc, exc_info=True)
        return []
    return list(payload or [])


def load_workflows_strict() -> List[Dict]:
    """Strict read used by every shared mutation."""
    return list(_read_existing_store_payload() or [])


def save_workflows(workflows: List[Dict]):
    with _workflow_store_guard():
        # Legacy writers call load_workflows() (tolerant) before this. Refuse
        # here rather than replacing an existing unreadable authoritative
        # file with the empty list they may have observed.
        _read_existing_store_payload()
        _atomic_write_workflows(workflows)


def mutate_workflows(mutator):
    """Shared read-modify-write over the one catalog path.

    ``mutator(workflows)`` returns ``(changed, value)``. The write happens
    only when ``changed`` is true, inside the shared guard, so a refusal is a
    true no-write and a committed write can be reconciled by the caller.
    """
    with _workflow_store_guard():
        workflows = load_workflows_strict()
        changed, value = mutator(workflows)
        if changed:
            # Re-check under the same guard immediately before replace.
            _read_existing_store_payload()
            _atomic_write_workflows(workflows)
        return value


# Internal Tables event workflows are server-owned catalog rows. A node opts
# into that ownership only through the exact trigger config object below; the
# marker is persisted separately from the external event-binding version so
# existing event triggers and ordinary legacy graphs keep their behavior.
WORKSPACE_TABLE_TRIGGER_CONFIG_KEY = "workspace_table_trigger"
WORKSPACE_TABLE_BINDING_MARKER = "workspace_table_binding_version"
_WORKSPACE_TABLE_SCOPE_FIELDS = ("created_by", "tenant_id", "workspace_id")
_WORKSPACE_TABLE_ROW_EVENT_TYPES = frozenset({
    "row_created",
    "row_updated",
    "row_deleted",
    "row.created",
    "row.updated",
    "row.deleted",
})


class WorkflowNode(BaseModel):
    id: str
    type: str
    title: str
    description: str
    position: Dict[str, float]
    config: Dict[str, Any]
    connections: List[str]

class WorkflowConnection(BaseModel):
    id: str
    source: str
    target: str
    condition: Optional[str] = None

class WorkflowDefinition(BaseModel):
    id: Optional[str] = None
    name: str
    description: str
    version: str
    nodes: List[WorkflowNode]
    connections: List[WorkflowConnection]
    triggers: List[str]
    # Kept readable for legacy rows; writes validate against the existing
    # typed EventSubscription contract and current connection metadata.
    event_subscriptions: Optional[List[Dict[str, Any]]] = None
    tenant_id: Optional[str] = None
    workspace_id: Optional[str] = None
    created_by: Optional[str] = None
    event_binding_version: Optional[int] = None
    # Server-owned marker for internal Tables event workflows. Public
    # create/update inputs cannot set or clear it; it is accepted as Any here
    # only so caller-supplied values can be stripped instead of validated.
    workspace_table_binding_version: Optional[Any] = None
    # Server-owned cutoffs; editor-supplied activation cannot authorize backfill.
    event_activation: Optional[Dict[str, Any]] = None
    enabled: bool
    createdAt: Optional[str] = None
    updatedAt: Optional[str] = None
    # Derived step-based dialect (populated on read for node-based defs) so
    # the step-based UI/frontend can render and execute node-based workflows.
    steps: Optional[List[Dict[str, Any]]] = None
    steps_count: Optional[int] = None
    # Server-owned deployment metadata for generated blueprints. Public
    # create/update callers cannot set or clear it; only the deploy adapter
    # writes it. Absence means a legacy/unscoped row (preserved as-is).
    deployment: Optional[Dict[str, Any]] = None
    # Deterministic opaque revision exposed by GET and required by structured
    # visual-editor saves. It is derived from the row material, so it is stable
    # across processes and changes whenever any persisted field changes.
    revision: Optional[str] = None
    # Ordered correction records written under the catalog update lock. Each
    # record carries the actor, timestamp, reason and before/after revisions.
    corrections: Optional[List[Dict[str, Any]]] = None
    # Editor-neutral workflow metadata remains part of the row and is never
    # rewritten by a structured save.
    metadata: Optional[Any] = None

class WorkflowDefinitionResponse(WorkflowDefinition):
    """Read-only GET projection with the derived ``can_edit`` hint.

    ``can_edit`` is computed per request from the current actor and the
    returned row. It is deliberately absent from the input models
    (``WorkflowDefinition`` and ``WorkflowSaveRequest``), so create/save
    callers can neither supply nor persist it.
    """

    can_edit: bool = False

class WorkflowEditRequest(BaseModel):
    command: str
    user_id: Optional[str] = None
    session_id: Optional[str] = None

class WorkflowEditResponse(BaseModel):
    success: bool
    message: str
    modified_workflow: Optional[Dict[str, Any]] = None
    changes: List[Dict[str, Any]] = []


class WorkflowSaveRequest(BaseModel):
    """Flat body for the visual-editor PUT save.

    Every editor field is optional so an omitted field keeps the stored value.
    Identity, audit fields and deployment metadata are not part of this
    request.
    """

    revision: Optional[str] = None
    reason: Optional[str] = None
    name: Optional[str] = None
    description: Optional[str] = None
    version: Optional[str] = None
    nodes: Optional[List[WorkflowNode]] = None
    connections: Optional[List[WorkflowConnection]] = None
    triggers: Optional[List[str]] = None
    event_subscriptions: Optional[List[Dict[str, Any]]] = None
    enabled: Optional[bool] = None
    steps: Optional[List[Dict[str, Any]]] = None


def _linearize_nodes(workflow: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Convert a node-based (graph) workflow dict into linear steps.

    Mirrors the engine's graph→steps linearization (Kahn topological sort) so
    read paths and the security gate can reason about node-based definitions
    without instantiating the engine. Node ``config`` drives the step's
    ``service``/``action``/``parameters`` — the same fields
    ``core.workflow_security`` inspects for critical MCP actions.
    """
    nodes = {n["id"]: n for n in workflow.get("nodes", [])}
    connections = workflow.get("connections", [])

    adj = {nid: [] for nid in nodes}
    in_degree = {nid: 0 for nid in nodes}
    for conn in connections:
        source = conn.get("source")
        target = conn.get("target")
        if source in adj and target in in_degree:
            adj[source].append(target)
            in_degree[target] += 1

    queue = [nid for nid in nodes if in_degree[nid] == 0]
    sorted_ids: List[str] = []
    while queue:
        u = queue.pop(0)
        sorted_ids.append(u)
        for v in adj[u]:
            in_degree[v] -= 1
            if in_degree[v] == 0:
                queue.append(v)

    # Cycles: the engine raises; read paths must not crash on a bad graph,
    # so fall back to insertion order.
    if len(sorted_ids) != len(nodes):
        logger.error(
            f"Workflow contains cycle; falling back to insertion order. "
            f"Nodes in cycle: {[n for n in nodes if n not in sorted_ids]}"
        )
        sorted_ids = list(nodes.keys())

    steps = []
    for i, node_id in enumerate(sorted_ids):
        node = nodes[node_id]
        config = node.get("config", {}) or {}
        step = {
            "id": node_id,
            "type": "trigger" if node.get("type") == "trigger" else "action",
            "name": node.get("title", node_id),
            "sequence_order": i + 1,
            "service": config.get("service", "default"),
            "action": config.get("action", "default"),
            "parameters": config.get("parameters", {}),
        }
        steps.append(project_qualified_model_preference(step, node))
    return steps


def _resolve_workflow_steps(workflow: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Resolve the effective step list for a workflow definition.

    Step-based definitions already carry ``steps``; node-based (graph)
    definitions are linearized on demand. The converted list is cached on the
    workflow dict so the security gate and the engine share one list.
    """
    if workflow.get("steps"):
        return workflow["steps"]
    if workflow.get("nodes"):
        steps = _linearize_nodes(workflow)
        workflow["steps"] = steps
        return steps
    return []


# Revision/correction fields are runtime bookkeeping, not editor material.
# Excluding them from the digest keeps the opaque revision deterministic while
# allowing the corrections list to grow on every save.
_REVISION_EXCLUDED_KEYS = (
    "revision",
    "corrections",
    # GET-only derived edit hint: never part of the stored row or digest.
    "can_edit",
)


def _workflow_revision(workflow: Dict[str, Any]) -> str:
    """Return the deterministic opaque revision for one workflow row.

    The digest is computed over the same normalized material every read path
    exposes (including derived ``steps`` for graph definitions), excluding the
    server-owned revision and corrections list. It therefore survives process
    restarts and a GET round-trip without changing.
    """
    material = copy.deepcopy(workflow)
    for key in _REVISION_EXCLUDED_KEYS:
        material.pop(key, None)
    _enrich_workflow(material, include_revision=False)
    return hashlib.sha256(json.dumps(
        material, sort_keys=True, default=str,
        separators=(",", ":")).encode("utf-8")).hexdigest()


def _enrich_workflow(
    workflow: Dict[str, Any], *, include_revision: bool = True,
) -> Dict[str, Any]:
    """Add the step-based dialect (``steps`` + ``steps_count``) to a workflow
    dict so step-based UI consumers can render/execute node-based definitions.

    Also normalizes step-based "Dynamic Workflow" rows (written by the
    agent-driven create flow with no node dialect) to the response contract:
    ``nodes``/``connections``/``triggers``/``enabled`` are required by
    ``WorkflowDefinition``, so a row without them 500s the whole list with
    ResponseValidationError (the primary workflow list was broken whenever a
    dynamic workflow existed).
    """
    workflow.setdefault("nodes", [])
    workflow.setdefault("connections", [])
    workflow.setdefault("triggers", [])
    workflow.setdefault("enabled", True)
    # R81: the response models require `description`/`version` — a stored row
    # missing either (e.g. an agent-driven "Dynamic Workflow" row written
    # without the node dialect, or a hand-edited file entry) 500s the whole
    # list with ResponseValidationError. Normalize defaults so one malformed
    # row can't break every consumer of the workflow list.
    workflow.setdefault("description", "")
    workflow.setdefault("version", "1")
    steps = _resolve_workflow_steps(workflow)
    workflow["steps"] = steps
    workflow["steps_count"] = len(steps)
    if include_revision:
        workflow["revision"] = _workflow_revision(workflow)
    return workflow


def _load_template_definition(
    workflow_id: str,
    user: Optional[User] = None,
    db: Optional[Session] = None,
) -> Optional[Dict[str, Any]]:
    """Resolve a DB template (``WorkflowTemplate``) into an executable definition.

    The UI lists templates from template stores and executes them via
    ``/workflows/{id}/execute``; neither store's rows live in
    ``workflows.json``, so the durable-store lookup alone 404s. Two
    resolvers run in order:

    * the DB ``WorkflowTemplate`` table (editor/imported templates keyed
      on the UUID ``id`` column), scoped to the same visibility policy as
      ``GET /api/user/templates``: the author's own rows plus public rows.
      A private row belonging to another user is treated as absent (404);
    * the file-backed template system — the rows ``GET
      /api/workflow-templates`` serves, with ids like
      ``template_personal_candidate_pipeline``. This is the store the
      Workflows page's "Use Template → Execute" flow posts, which 404'd
      here (issue #618).

    DB resolution uses the request ``db`` supplied by the execute/schedule
    callers; it never opens its own session. ``user`` is optional: without
    an actor (legacy jobs with no frozen user) only public rows resolve,
    while private rows stay absent (404) exactly as for an unrelated user.
    If ``db`` is absent the DB lookup is skipped (fail-closed), while the
    file-backed catalog remains available as before.
    """
    if db is not None:
        try:
            from core.models import WorkflowTemplate

            # The ORM WorkflowTemplate keys on `id` (a UUID PK) —
            # `template_id` lives on the file-backed template system, not
            # this model.
            template = (
                db.query(WorkflowTemplate)
                .filter(WorkflowTemplate.id == workflow_id)
                .first()
            )
            if template is not None:
                # Same policy as the user-template listing: public rows plus
                # the author's own rows. A hidden row must stop here rather
                # than falling through to a same-id file-backed template.
                current_user_id = getattr(user, "id", None)
                visible = bool(getattr(template, "is_public", False))
                if current_user_id and (
                        getattr(template, "author_id", None)
                        == current_user_id):
                    visible = True
                if not visible:
                    return None
                return {
                    "id": template.id,
                    "name": template.name,
                    "description": template.description or "",
                    "steps": template.steps or [],
                    # Internal provenance marker: execution admission applies
                    # to catalog templates, not to ordinary stored workflows.
                    "_template_catalog": True,
                }
        except Exception as e:
            logger.error(
                f"Failed to resolve template definition '{workflow_id}': {e}")

    # File-backed template system. The shared normalizer keeps this route and
    # the editor's canonical dispatch on the same engine contract
    # (service/action/parameters — see WorkflowEngine._execute_step).
    try:
        from core.workflow_template_system import (
            WorkflowTemplateManager,
            normalize_template_execution_definition,
        )

        template = WorkflowTemplateManager().get_template(workflow_id)
        if template is None:
            return None
        return normalize_template_execution_definition(template)
    except Exception as e:
        logger.error(f"Failed to resolve file-backed template '{workflow_id}': {e}")
        return None


_REQUIRED_ACTION_INPUTS = {
    ("goal_management", "create_goal"): ("title", "target_date"),
    ("workflow_notification", "notify_caller"): ("title", "message"),
    ("ai", "classify_text"): ("text", "categories"),
}


def _validate_required_action_inputs(workflow: Dict[str, Any]) -> None:
    """Reject known actions whose steps omit required parameter fields.

    Dispatch reads only the string ``service`` and ``action`` fields, after
    stripping surrounding whitespace, and reads ``parameters`` only. Unknown
    actions, non-string bindings, and trigger steps are ignored. Missing,
    null, or non-dict ``parameters`` values are treated as an empty mapping
    for known actions, so the error names every required field without
    exposing parameter values.
    """
    try:
        validate_workflow_qualified_model_preferences(workflow)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    steps = _resolve_workflow_steps(copy.deepcopy(workflow))
    if not isinstance(steps, list):
        return
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        if step.get("type") == "trigger":
            continue
        service = step.get("service")
        action = step.get("action")
        if not isinstance(service, str) or not isinstance(action, str):
            continue
        service = service.strip()
        action = action.strip()
        required = _REQUIRED_ACTION_INPUTS.get((service, action))
        if not required:
            continue
        parameters = step.get("parameters")
        if not isinstance(parameters, dict):
            parameters = {}
        missing = [
            field
            for field in required
            if (value := parameters.get(field)) is None
            or (isinstance(value, str) and not value.strip())
            or (isinstance(value, list) and not value)
        ]
        if missing:
            step_id = (
                step.get("id") or step.get("step_id") or f"index {index}")
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Step {step_id} ({service}.{action}) needs these fields "
                    f"before it can run: {', '.join(missing)}."
                ),
            )

        if (service, action) == ("ai", "classify_text"):
            text = parameters.get("text")
            if not isinstance(text, str) or not text.strip():
                step_id = (
                    step.get("id")
                    or step.get("step_id")
                    or f"index {index}"
                )
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Step {step_id} text must be a nonblank string"
                    ),
                )

            from core.workflow_engine import (
                _validate_classify_text_categories,
            )

            _, category_error = _validate_classify_text_categories(
                parameters.get("categories"),
                allow_variables=True,
            )
            if category_error is not None:
                step_id = (
                    step.get("id")
                    or step.get("step_id")
                    or f"index {index}"
                )
                raise HTTPException(
                    status_code=400,
                    detail=f"Step {step_id} {category_error}",
                )

        if (service, action) == ("goal_management", "create_goal"):
            from core.workflow_engine import (
                WorkflowEngine,
                parse_goal_target_date,
            )

            target_date = parameters.get("target_date")
            if not (
                isinstance(target_date, str)
                and WorkflowEngine.var_pattern.search(target_date)
            ):
                try:
                    parse_goal_target_date(target_date)
                except ValueError:
                    step_id = (
                        step.get("id")
                        or step.get("step_id")
                        or f"index {index}"
                    )
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"Step {step_id} (goal_management.create_goal) "
                            "has an invalid target_date; use YYYY-MM-DD."
                        ),
                    ) from None


def _validate_workflow_dag(workflow: Dict[str, Any]) -> None:
    """Reject cyclic node graphs using the engine's authoritative linearization.

    R81: the lenient read-path linearization (``_linearize_nodes``) falls back
    to insertion order when a graph contains a cycle, so cyclic workflows
    previously CREATED and EXECUTED in an arbitrary order instead of being
    rejected. Create + execute now validate the graph up front and return 400
    with the engine's circular-dependency message.
    """
    if not workflow.get("nodes"):
        return
    from core.workflow_engine import WorkflowEngine
    try:
        WorkflowEngine()._convert_nodes_to_steps(workflow)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _workspace_table_triggers(material: Dict[str, Any]) -> List[Dict[str, str]]:
    """Validate and return explicitly authored internal Tables trigger nodes.

    Only a trigger node whose config carries the exact
    ``workspace_table_trigger`` object with a concrete server ``table_id`` and
    a supported row ``event_type`` qualifies. A malformed declaration is
    refused instead of being silently downgraded to a legacy graph.
    """
    triggers: List[Dict[str, str]] = []
    nodes = material.get("nodes") if isinstance(material, dict) else None
    if not isinstance(nodes, list):
        return triggers
    for node in nodes:
        if not isinstance(node, dict):
            continue
        config = node.get("config")
        if (not isinstance(config, dict)
                or WORKSPACE_TABLE_TRIGGER_CONFIG_KEY not in config):
            continue
        node_id = node.get("id")
        trigger = config.get(WORKSPACE_TABLE_TRIGGER_CONFIG_KEY)
        if (node.get("type") != "trigger"
                or not isinstance(node_id, str) or not node_id.strip()
                or not isinstance(trigger, dict)):
            raise HTTPException(
                status_code=400, detail="Invalid workspace table trigger")
        table_id = trigger.get("table_id")
        event_type = trigger.get("event_type")
        if (not isinstance(table_id, str)
                or not table_id
                or table_id != table_id.strip()
                or "*" in table_id or "?" in table_id
                or not isinstance(event_type, str)
                or event_type not in _WORKSPACE_TABLE_ROW_EVENT_TYPES):
            raise HTTPException(
                status_code=400, detail="Invalid workspace table trigger")
        triggers.append({
            "node_id": node_id,
            "table_id": table_id,
            "event_type": event_type,
        })
    return triggers


def _workspace_table_claim_conflict() -> HTTPException:
    return HTTPException(status_code=409, detail={
        "error": "workspace_table_trigger_claim_conflict",
        "message": "A workspace table trigger can only be authored on a newly "
                   "saved workflow; an existing unscoped workflow cannot be "
                   "claimed.",
        "possible_effect": False,
    })


def _preserve_workspace_table_authority(
    material: Dict[str, Any], baseline: Dict[str, Any],
) -> None:
    """Copy server-owned table identity from an already-scoped row."""
    if not baseline.get(WORKSPACE_TABLE_BINDING_MARKER):
        return
    for field in _WORKSPACE_TABLE_SCOPE_FIELDS + (
            WORKSPACE_TABLE_BINDING_MARKER,):
        if field in baseline:
            material[field] = copy.deepcopy(baseline[field])
        else:
            material.pop(field, None)


# ---------------------------------------------------------------------------
# Generated-blueprint handoff helpers
# ---------------------------------------------------------------------------

def _caller_scope(user: User) -> Dict[str, str]:
    """Authoritative scope from the token/User object only."""
    return {
        "tenant_id": str(getattr(user, "tenant_id", None) or "default"),
        "workspace_id": str(getattr(user, "workspace_id", None) or "default"),
        "user_id": str(getattr(user, "id", None) or ""),
    }


def _is_visible_to_user(workflow: Dict[str, Any], user: User) -> bool:
    """Strict for new generated rows; legacy rows keep their old behavior.

    A row with server-owned deployment metadata is only visible inside its
    recorded tenant/workspace. A row without that metadata is a legacy row:
    it stays visible (A7), and its global catalog limitation is not certified
    or silently rewritten. Rows carrying the dedicated internal Tables
    binding marker use exact actor/tenant/workspace scope whenever it is set.
    """
    if (workflow.get("event_binding_version") == 1
            or workflow.get(WORKSPACE_TABLE_BINDING_MARKER)):
        scope = _caller_scope(user)
        if (workflow.get("created_by") != scope["user_id"]
                or workflow.get("tenant_id") != scope["tenant_id"]
                or workflow.get("workspace_id") != scope["workspace_id"]):
            return False
    deployment = workflow.get("deployment")
    if not isinstance(deployment, dict) or not deployment.get("tenant_id"):
        return True
    scope = _caller_scope(user)
    return (
        str(deployment.get("tenant_id")) == scope["tenant_id"]
        and str(deployment.get("workspace_id")) == scope["workspace_id"]
    )


def _visible_workflows(user: User) -> List[Dict]:
    return [w for w in load_workflows() if _is_visible_to_user(w, user)]


def _is_canonical_generated_workflow(workflow: Dict[str, Any]) -> bool:
    """True for generated catalog projections owned by a canonical blueprint.

    These rows keep their design in the durable SQL blueprint and must not be
    edited through the catalog. Shared by the structured edit route and the
    read-only ``can_edit`` projection so the two cannot drift.
    """
    deployment = workflow.get("deployment")
    return bool(
        isinstance(deployment, dict)
        and deployment.get("canonical_workflow_id")
    )


def _can_edit_workflow(workflow: Dict[str, Any], user: User) -> bool:
    """Derive read-only editability exactly like the structured save route.

    Eligibility mirrors ``save_structured_workflow``: the current actor needs
    ``WORKFLOW_MANAGE``, the row must be visible to that actor, and generated
    rows with a canonical SQL owner stay read-only. Ordinary rows remain
    editable under the existing route's ownership policy (no extra owner
    check is introduced here).
    """
    if not RBACService.check_permission(user, Permission.WORKFLOW_MANAGE):
        return False
    if not _is_visible_to_user(workflow, user):
        return False
    return not _is_canonical_generated_workflow(workflow)


def _workflow_response(workflow: Dict[str, Any], user: User) -> Dict[str, Any]:
    """Enrich one visible definition for GET and attach its edit hint."""
    enriched = _enrich_workflow(workflow)
    # Attach only after enrichment/revision so ``can_edit`` never participates
    # in the deterministic revision or the stored row material.
    enriched["can_edit"] = _can_edit_workflow(workflow, user)
    return enriched



def _find_visible_workflow(workflow_id: str, user: User) -> Optional[Dict[str, Any]]:
    for workflow in load_workflows():
        if (workflow.get("id") == workflow_id
                or workflow.get("workflow_id") == workflow_id):
            if _is_visible_to_user(workflow, user):
                return workflow
            return None
    return None


def _generated_definition_scope(workflow_id: str) -> Dict[str, Any]:
    """Resolve the authoritative scope for a generated definition.

    ``generated`` carries exact tenant/workspace. ``legacy`` is returned only
    when an existing legacy row is positively identified. When neither the
    catalog deployment projection nor the SQL blueprint is readable, the
    result is ``unknown`` — never an implicit legacy/global grant.
    """
    catalog_row_found = False
    catalog_scope = None
    for row in load_workflows():
        if (row.get("id") == workflow_id
                or row.get("workflow_id") == workflow_id):
            catalog_row_found = True
            deployment = row.get("deployment")
            if isinstance(deployment, dict) and deployment.get(
                    "canonical_workflow_id"):
                catalog_scope = (
                    str(deployment.get("tenant_id") or ""),
                    str(deployment.get("workspace_id") or ""),
                )
            break

    sql_row_found = False
    sql_scope = None
    sql_generated = False
    sql_available = True
    try:
        from core.database import get_db_session
        from core.models import Workflow

        with get_db_session() as db:
            workflow = db.query(Workflow).filter(
                Workflow.id == workflow_id).first()
            if workflow is not None:
                sql_row_found = True
                configuration = workflow.configuration
                if isinstance(configuration, dict):
                    generation = configuration.get("generation") or {}
                    sql_generated = bool(
                        configuration.get("schema")
                        == "orch-workflow-blueprint-1"
                        or configuration.get("blueprint_id")
                        or (isinstance(generation, dict)
                            and generation.get("profile")
                            == "workflow_blueprint"))
                    if sql_generated:
                        sql_scope = (
                            str(workflow.tenant_id or ""),
                            str(configuration.get("workspace_id") or ""),
                        )
    except Exception as exc:  # noqa: BLE001 — missing authority is unknown
        logger.warning(
            "Could not resolve workflow scope %s: %s", workflow_id, exc)
        sql_available = False

    if catalog_scope is not None:
        if sql_row_found and not sql_generated:
            return {"kind": "generated", "tenant_id": "",
                    "workspace_id": "", "contradictory": True}
        if sql_scope is not None and catalog_scope != sql_scope:
            return {"kind": "generated", "tenant_id": "",
                    "workspace_id": "", "contradictory": True}
        return {"kind": "generated", "tenant_id": catalog_scope[0],
                "workspace_id": catalog_scope[1]}
    if sql_generated:
        if catalog_row_found:
            return {"kind": "generated", "tenant_id": "",
                    "workspace_id": "", "contradictory": True}
        if sql_scope is None:
            return {"kind": "generated", "tenant_id": "",
                    "workspace_id": "", "contradictory": True}
        return {"kind": "generated", "tenant_id": sql_scope[0],
                "workspace_id": sql_scope[1]}
    if catalog_row_found or sql_row_found:
        # Positively identified existing legacy row: preserve compatibility.
        return {"kind": "legacy"}
    if not sql_available:
        return {"kind": "unknown", "reason": "authority_lookup_unavailable"}
    return {"kind": "unknown", "reason": "no_authoritative_row"}


def _scope_matches_user(user: User, tenant_id: str, workspace_id: str) -> bool:
    if not tenant_id or not workspace_id:
        return False
    scope = _caller_scope(user)
    return (str(tenant_id) == scope["tenant_id"]
            and str(workspace_id) == scope["workspace_id"])


def _authorize_generated_read(user: User, workflow_id: str) -> bool:
    """Refuse foreign/unknown generated reads; legacy only when positive."""
    resolved = _generated_definition_scope(workflow_id)
    kind = resolved.get("kind")
    if kind == "generated":
        return _scope_matches_user(
            user, resolved.get("tenant_id"), resolved.get("workspace_id"))
    if kind == "legacy":
        return True
    # Unknown/missing authority is not a positive legacy grant.
    return False


def _row_server_scope(row: Any) -> tuple:
    """Server-bound execution scope from the durable row/context."""
    tenant_id = str(getattr(row, "tenant_id", None) or "")
    workspace_id = ""
    try:
        context = json.loads(getattr(row, "context", None) or "{}")
        variables = context.get("variables") if isinstance(
            context, dict) else None
        if isinstance(variables, dict):
            tenant_id = str(variables.get("tenant_id") or tenant_id or "")
            workspace_id = str(variables.get("workspace_id") or "")
    except (TypeError, ValueError):
        pass
    return tenant_id, workspace_id


def _authorize_execution_row(user: User, row: Any) -> bool:
    resolved = _generated_definition_scope(str(row.workflow_id))
    kind = resolved.get("kind")
    if kind == "generated":
        return _scope_matches_user(
            user, resolved.get("tenant_id"), resolved.get("workspace_id"))
    if kind == "legacy":
        return True
    tenant_id, workspace_id = _row_server_scope(row)
    if is_bootstrap_identity(user):
        # Rows persisted before first-run launches were stamped carry NULL
        # scope. Normalize a NULL row scope onto Personal only for a row that
        # is provably this bootstrap user's own; other callers, and rows with
        # a different/absent owner, keep the exact raw comparison.
        row_owner = str(
            getattr(row, "owner_id", None)
            or getattr(row, "user_id", None)
            or "")
        if row_owner and row_owner == str(getattr(user, "id", "") or ""):
            tenant_id = tenant_id or PERSONAL_TENANT_ID
            workspace_id = workspace_id or PERSONAL_WORKSPACE_ID
    return _scope_matches_user(user, tenant_id, workspace_id)


def _authorize_runtime_scope(user: User, definition_id: str, variables: Any) -> bool:
    resolved = _generated_definition_scope(definition_id)
    kind = resolved.get("kind")
    if kind == "generated":
        return _scope_matches_user(
            user, resolved.get("tenant_id"), resolved.get("workspace_id"))
    if kind == "legacy":
        return True
    if not isinstance(variables, dict):
        return False
    return _scope_matches_user(
        user, variables.get("tenant_id"), variables.get("workspace_id"))


def _authorize_workflow_history(user: User, workflow_id: str, rows: List[Any]) -> bool:
    resolved = _generated_definition_scope(workflow_id)
    kind = resolved.get("kind")
    if kind == "generated":
        return _scope_matches_user(
            user, resolved.get("tenant_id"), resolved.get("workspace_id"))
    if kind == "legacy":
        return True
    # Unknown authority: every durable row must carry a server-bound scope
    # that matches; a mixed or unscoped history is refused.
    if not rows:
        return False
    return all(_authorize_execution_row(user, row) for row in rows)


def _definition_material_from_view(view: Dict[str, Any]) -> Dict[str, Any]:
    """Rebuild the exact compiler material from a persisted blueprint view."""
    return {
        "architecture_name": view.get("architecture_name"),
        "description": view.get("description") or "",
        "execution_mode": view.get("execution_mode"),
        "start_step": view.get("start_step"),
        "nodes": list(view.get("nodes") or []),
        "steps": list(view.get("steps") or []),
        "triggers": list(view.get("triggers") or []),
        "required_integrations": list(
            view.get("required_integrations") or []),
        "execution_ready": bool(view.get("execution_ready", True)),
        "execution_blockers": list(view.get("execution_blockers") or []),
    }


def _recompute_definition_digest(view: Dict[str, Any]) -> str:
    material = _definition_material_from_view(view)
    return hashlib.sha256(json.dumps(
        material, sort_keys=True, default=str).encode()).hexdigest()


def _compiled_from_view(view: Dict[str, Any]) -> Dict[str, Any]:
    """Minimal compiled shape accepted by register_compiled_workflow."""
    return {
        "workflow_id": str(view.get("workflow_id") or ""),
        "architecture_name": str(view.get("architecture_name") or ""),
        "description": str(view.get("description") or ""),
        "steps": list(view.get("steps") or []),
        "start_step": str(view.get("start_step") or ""),
        "definition_digest": str(view.get("definition_digest") or ""),
        "execution_ready": bool(view.get("execution_ready", True)),
        "execution_blockers": list(view.get("execution_blockers") or []),
    }


def _project_blueprint_to_catalog(
    view: Dict[str, Any], *, deployment: Dict[str, Any],
) -> Dict[str, Any]:
    """A display projection plus a reference to the canonical SQL blueprint.

    The projection is not execution authority. The execute/schedule paths
    detect ``deployment.canonical_workflow_id`` and reload the scoped SQL
    definition through the compiler/orchestrator.
    """
    steps = list(view.get("steps") or [])
    nodes = []
    connections = []
    for index, raw in enumerate(steps):
        nodes.append({
            "id": str(raw.get("step_id")),
            "type": str(raw.get("step_type") or "action"),
            "title": str(raw.get("description") or raw.get("step_id")),
            "description": str(raw.get("description") or ""),
            "position": {"x": 100.0, "y": 100.0 + (index * 120.0)},
            "config": {},
            "connections": list(raw.get("next_steps") or []),
        })
        for target in raw.get("next_steps") or []:
            connections.append({
                "id": f"{raw.get('step_id')}->{target}",
                "source": str(raw.get("step_id")),
                "target": str(target),
            })
    trigger_labels = []
    for trigger in view.get("triggers") or []:
        label = (trigger.get("schedule")
                 or trigger.get("trigger_event")
                 or trigger.get("condition")
                 or "manual")
        trigger_labels.append(str(label))
    return {
        "id": str(view.get("workflow_id") or ""),
        "name": str(view.get("architecture_name") or "Generated workflow"),
        "description": str(view.get("description") or ""),
        "version": "1.0",
        "nodes": nodes,
        "connections": connections,
        "triggers": trigger_labels or ["manual"],
        "enabled": True,
        "deployment": dict(deployment),
    }


def _deploy_operation_id(
    *, tenant_id: str, workspace_id: str, workflow_id: str,
    definition_digest: str, approval_id: Optional[str],
) -> str:
    material = "|".join([
        tenant_id, workspace_id, workflow_id, definition_digest,
        str(approval_id or ""),
    ])
    return "deploy_" + hashlib.sha256(material.encode()).hexdigest()[:24]


def _read_catalog_row(workflow_id: str) -> Optional[Dict[str, Any]]:
    # Strict: deployment replay/readback must never treat an unreadable
    # authoritative catalog as empty.
    for row in load_workflows_strict():
        if row.get("id") == workflow_id or row.get("workflow_id") == workflow_id:
            return row
    return None


def _row_matches_deployment(
    row: Optional[Dict[str, Any]], *, workflow_id: str,
    definition_digest: str, tenant_id: str, workspace_id: str,
    operation_id: str,
) -> bool:
    if not row:
        return False
    deployment = row.get("deployment")
    if not isinstance(deployment, dict):
        return False
    return (
        str(row.get("id") or row.get("workflow_id")) == workflow_id
        and str(deployment.get("definition_digest")) == definition_digest
        and str(deployment.get("tenant_id")) == tenant_id
        and str(deployment.get("workspace_id")) == workspace_id
        and str(deployment.get("operation_id")) == operation_id
    )


def _deploy_approval_material(
    view: Dict[str, Any], *, scope: Dict[str, str],
    agent_id: str, trigger_type: str,
) -> Dict[str, Any]:
    return {
        "workflow_id": str(view.get("workflow_id")),
        "blueprint_id": view.get("blueprint_id"),
        "definition_digest": str(view.get("definition_digest")),
        "tenant_id": scope["tenant_id"],
        "workspace_id": scope["workspace_id"],
        "requested_by": scope["user_id"],
        "executor_agent_id": agent_id,
        "execution_mode": str(view.get("execution_mode") or "one_off"),
        "trigger_type": trigger_type,
        "deployment_action": "deploy_generated_workflow",
    }


def _find_or_create_deploy_approval(
    db: Session, *, material: Dict[str, Any], reason: str,
) -> str:
    from core.agent_governance_service import AgentGovernanceService
    from core.models import HITLAction

    existing = db.query(HITLAction).filter(
        HITLAction.action_type == "deploy_workflow",
        HITLAction.status == "pending",
        HITLAction.tenant_id == material["tenant_id"],
        HITLAction.workspace_id == material["workspace_id"],
    ).all()
    for row in existing:
        params = row.params or {}
        if (str(params.get("workflow_id")) == material["workflow_id"]
                and str(params.get("definition_digest"))
                == material["definition_digest"]
                and str(params.get("executor_agent_id"))
                == material["executor_agent_id"]):
            return row.id
    governance = AgentGovernanceService(
        db,
        workspace_id=material["workspace_id"],
        tenant_id=material["tenant_id"],
    )
    return governance.request_approval(
        agent_id=material["executor_agent_id"],
        action_type="deploy_workflow",
        params=dict(material),
        reason=reason,
        user_id=material["requested_by"] or None,
    )


def _check_deploy_approval(
    db: Session, *, approval_id: str, material: Dict[str, Any],
) -> Dict[str, Any]:
    """Read-only decision check; no mutation."""
    from core.models import HITLAction

    row = db.query(HITLAction).filter(
        HITLAction.id == approval_id,
        HITLAction.action_type == "deploy_workflow",
        HITLAction.tenant_id == material["tenant_id"],
        HITLAction.workspace_id == material["workspace_id"],
    ).first()
    if row is None:
        return {"decision": "not_found"}
    params = row.params or {}
    for key in ("workflow_id", "definition_digest", "executor_agent_id"):
        if str(params.get(key)) != str(material.get(key)):
            return {"decision": "mismatch", "approval_id": row.id}
    if params.get("deployment_consumed"):
        return {"decision": "already_consumed", "approval_id": row.id}
    if row.status != "approved":
        return {"decision": str(row.status or "unknown"),
                "approval_id": row.id}
    return {"decision": "approved", "approval_id": row.id}


def _consume_deploy_approval(
    db: Session, *, approval_id: str, material: Dict[str, Any],
) -> Dict[str, Any]:
    """Mark an already-verified approved material as consumed (idempotent)."""
    from core.models import HITLAction

    row = db.query(HITLAction).filter(
        HITLAction.id == approval_id,
        HITLAction.action_type == "deploy_workflow",
        HITLAction.tenant_id == material["tenant_id"],
        HITLAction.workspace_id == material["workspace_id"],
    ).first()
    if row is None:
        return {"decision": "not_found"}
    params = row.params or {}
    for key in ("workflow_id", "definition_digest", "executor_agent_id"):
        if str(params.get(key)) != str(material.get(key)):
            return {"decision": "mismatch", "approval_id": row.id}
    if params.get("deployment_consumed"):
        return {"decision": "already_consumed", "approval_id": row.id,
                "consumed": True}
    if row.status != "approved":
        return {"decision": str(row.status or "unknown"),
                "approval_id": row.id}
    updated = dict(params)
    updated["deployment_consumed"] = dict(material)
    row.params = updated
    db.commit()
    return {"decision": "consumed", "approval_id": row.id,
            "consumed": True}


def _scoped_agent(db: Session, agent_id: str, scope: Dict[str, str]):
    from core.models import AgentRegistry

    agent = db.query(AgentRegistry).filter(
        AgentRegistry.id == agent_id).first()
    if agent is None:
        return None
    agent_tenant = str(agent.tenant_id or "default")
    agent_workspace = str(agent.workspace_id or "default")
    if agent_tenant != scope["tenant_id"]:
        return None
    if agent_workspace not in (scope["workspace_id"], "default"):
        return None
    if not bool(getattr(agent, "enabled", True)):
        return None
    if str(getattr(agent, "status", "") or "").lower() in (
            "inactive", "disabled", "archived"):
        return None
    return agent


def _verify_existing_deployment(
    db: Session, existing: Dict[str, Any], *,
    workflow_id: str, view: Dict[str, Any], scope: Dict[str, str],
    stored_digest: str, recorded_agent: str, requested_agent: str,
) -> Dict[str, Any]:
    """Verify every binding before replaying already_deployed.

    Same digest alone is not enough: the canonical id, exact operation id,
    executor agent, owner, approval material and current authority must all
    still match. Any mismatch refuses without a write.
    """
    deployment = existing.get("deployment")
    if not isinstance(deployment, dict):
        return {"ok": False, "status": "not_deployed"}
    if (str(deployment.get("tenant_id")) != scope["tenant_id"]
            or str(deployment.get("workspace_id")) != scope["workspace_id"]):
        return {"ok": False, "status": "not_found"}
    reasons = []
    if str(deployment.get("canonical_workflow_id")) != workflow_id:
        reasons.append("canonical_workflow_id")
    if str(deployment.get("definition_digest")) != stored_digest:
        reasons.append("definition_digest")
    approval_id = deployment.get("approval_id")
    expected_operation = _deploy_operation_id(
        tenant_id=scope["tenant_id"], workspace_id=scope["workspace_id"],
        workflow_id=workflow_id, definition_digest=stored_digest,
        approval_id=approval_id)
    if str(deployment.get("operation_id")) != expected_operation:
        reasons.append("operation_id")
    deployed_agent = str(deployment.get("executor_agent_id") or "")
    current_agent = recorded_agent or requested_agent
    if not deployed_agent or deployed_agent != current_agent:
        reasons.append("executor_agent_id")
    if str(deployment.get("owner_user_id") or "") != scope["user_id"]:
        reasons.append("owner_user_id")

    agent = _scoped_agent(db, deployed_agent, scope) if deployed_agent else None
    if agent is None:
        reasons.append("executor_agent_unavailable")
    elif approval_id is None and not _can_deploy_directly(agent):
        reasons.append("authority_changed")

    if approval_id:
        approval_material = {
            "workflow_id": workflow_id,
            "definition_digest": stored_digest,
            "tenant_id": scope["tenant_id"],
            "workspace_id": scope["workspace_id"],
            "executor_agent_id": deployed_agent,
            "requested_by": str(deployment.get("owner_user_id") or ""),
        }
        decision = _check_deploy_approval(
            db, approval_id=str(approval_id), material=approval_material)
        if decision.get("decision") != "already_consumed":
            reasons.append(f"approval_{decision.get('decision')}")

    try:
        current_authority = _observe_deployment_authority(
            db, scope, deployed_agent, require_direct=(approval_id is None))
    except HTTPException:
        reasons.append("current_authority_changed")
    else:
        recorded_authority = deployment.get("authority")
        if not isinstance(recorded_authority, dict):
            reasons.append("authority_claim_missing")
        else:
            for key in (
                    "actor_user_id", "actor_role", "executor_agent_id",
                    "executor_maturity"):
                if str(recorded_authority.get(key)) != str(
                        current_authority.get(key)):
                    reasons.append(f"authority_{key}")
    if reasons:
        return {"ok": False, "status": "binding_mismatch",
                "reasons": reasons}
    return {"ok": True, "status": "already_deployed"}


def _current_actor(db: Session, scope: Dict[str, str]):
    """Reload the acting user from the database, not the request snapshot."""
    actor = db.query(User).filter(User.id == scope["user_id"]).first()
    if actor is None:
        return None, "actor_not_found"
    if not bool(getattr(actor, "is_active", True)):
        return None, "actor_inactive"
    if str(getattr(actor, "status", "") or "").lower() not in ("", "active"):
        return None, "actor_inactive"
    if str(actor.tenant_id or "default") != scope["tenant_id"]:
        return None, "actor_tenant_changed"
    if str(actor.workspace_id or "default") != scope["workspace_id"]:
        return None, "actor_workspace_changed"
    if not RBACService.check_permission(actor, Permission.WORKFLOW_MANAGE):
        return None, "actor_permission_revoked"
    return actor, None


def _nullsafe_condition(column, value):
    return column.is_(None) if value is None else column == value


def _load_deployment_authority(
    db: Session, scope: Dict[str, str], agent_id: str,
    *, require_direct: bool,
) -> Dict[str, Any]:
    """Validate the current actor/executor in the session's transaction."""
    from api.agent_governance_routes import get_maturity_level_from_score

    actor, denial = _current_actor(db, scope)
    if actor is None:
        raise HTTPException(status_code=403, detail={
            "error": "current_authority_changed",
            "reason": denial,
            "message": "the current actor no longer holds deployment "
                       "authority; no catalog write was attempted",
            "possible_effect": False,
        })
    agent = _scoped_agent(db, agent_id, scope) if agent_id else None
    if agent is None:
        raise HTTPException(status_code=409, detail={
            "error": "executor_authority_changed",
            "reason": "executor_agent_unavailable",
            "message": "the executor agent is no longer available in this "
                       "scope; no catalog write was attempted",
            "possible_effect": False,
        })
    maturity = get_maturity_level_from_score(
        agent.confidence_score if agent.confidence_score is not None else 0.5)
    if require_direct and not _can_deploy_directly(agent):
        raise HTTPException(status_code=409, detail={
            "error": "executor_authority_changed",
            "reason": "maturity_no_longer_allows_direct_deploy",
            "message": "the executor's current maturity requires approval; "
                       "no catalog write was attempted",
            "possible_effect": False,
        })
    return {
        "actor_user_id": str(actor.id),
        "actor_role": str(getattr(actor, "role", "") or ""),
        "actor_status": str(getattr(actor, "status", "") or ""),
        "actor_is_active": bool(getattr(actor, "is_active", False)),
        "actor_tenant_id": str(actor.tenant_id or "default"),
        "actor_workspace_id": str(actor.workspace_id or "default"),
        "executor_agent_id": str(agent.id),
        "executor_agent_status": str(getattr(agent, "status", "") or ""),
        "executor_agent_enabled": bool(getattr(agent, "enabled", False)),
        "executor_confidence_score": float(
            agent.confidence_score if agent.confidence_score is not None
            else 0.5),
        "executor_maturity": maturity,
        "observed_at": datetime.utcnow().isoformat() + "Z",
        # Exact raw values used by the conditional DML claim. Scope aliases
        # are not normalized here: a NULL scope must pin IS NULL, not
        # "default".
        "actor_raw_is_active": actor.is_active,
        "actor_raw_status": actor.status,
        "actor_raw_role": actor.role,
        "actor_raw_tenant_id": actor.tenant_id,
        "actor_raw_workspace_id": actor.workspace_id,
        "executor_raw_enabled": agent.enabled,
        "executor_raw_status": agent.status,
        "executor_raw_tenant_id": agent.tenant_id,
        "executor_raw_workspace_id": agent.workspace_id,
        "executor_raw_confidence_score": agent.confidence_score,
    }


def _observe_deployment_authority(
    db: Session, scope: Dict[str, str], agent_id: str,
    *, require_direct: bool,
) -> Dict[str, Any]:
    """Fresh-read observation used by replay/verification.

    Read-only: it does not claim and is not the write linearization point.
    """
    # End any prior read transaction so this observation sees concurrent
    # commits, then re-read. The request may have loaded these rows for its
    # first eligibility check; a stale identity map or snapshot is not
    # authority.
    db.rollback()
    db.expire_all()
    return _load_deployment_authority(
        db, scope, agent_id, require_direct=require_direct)


def _current_read_actor(db: Session, scope: Dict[str, str]):
    """Re-check a read actor's current active state, scope and view permission."""
    db.expire_all()
    actor = db.query(User).filter(User.id == scope["user_id"]).first()
    if actor is None:
        return None
    if not bool(getattr(actor, "is_active", True)):
        return None
    if str(getattr(actor, "status", "") or "").lower() not in ("", "active"):
        return None
    if str(actor.tenant_id or "default") != scope["tenant_id"]:
        return None
    if str(actor.workspace_id or "default") != scope["workspace_id"]:
        return None
    if not RBACService.check_permission(actor, Permission.WORKFLOW_VIEW):
        return None
    return actor


def _reauthorize_deployment(
    db: Session, scope: Dict[str, str], agent_id: str,
    *, require_direct: bool, approval_id: Optional[str] = None,
    workflow_id: Optional[str] = None,
    definition_digest: Optional[str] = None,
) -> Dict[str, Any]:
    """Claim the exact observed authority with guarded conditional DML.

    The claim is a no-op UPDATE whose WHERE clause pins the observed actor
    id/status/is_active/role/raw scope and executor enabled/status/maturity
    inputs/raw scope. The resulting write transaction is held across the
    catalog file RMW, so a peer revocation that commits before this claim
    makes the claim match zero rows and refuses; a peer revocation that
    commits after this authorized transaction commits is not retroactive.

    This is the honest linearization boundary: the SQL claim commit, not the
    read and not the file write alone.
    """
    from sqlalchemy import update
    from core.models import AgentRegistry, HITLAction

    # Defined authority entry for a route-owned session: end any stale read
    # transaction, then make exactly one validated raw observation. The
    # conditional UPDATE pins that exact snapshot; there is no second
    # observation and no test-only read.
    db.rollback()
    db.expire_all()
    observed = _load_deployment_authority(
        db, scope, agent_id, require_direct=require_direct)

    actor_claim = db.execute(
        update(User).where(
            User.id == observed["actor_user_id"],
            _nullsafe_condition(
                User.is_active, observed["actor_raw_is_active"]),
            _nullsafe_condition(
                User.status, observed["actor_raw_status"]),
            _nullsafe_condition(User.role, observed["actor_raw_role"]),
            _nullsafe_condition(
                User.tenant_id, observed["actor_raw_tenant_id"]),
            _nullsafe_condition(
                User.workspace_id, observed["actor_raw_workspace_id"]),
        ).values(id=User.id).execution_options(synchronize_session=False)
    )
    if actor_claim.rowcount != 1:
        raise HTTPException(status_code=403, detail={
            "error": "current_authority_changed",
            "reason": "actor_claim_mismatch",
            "message": "the acting user changed before the catalog commit; "
                       "no catalog write was attempted",
            "possible_effect": False,
        })

    agent_claim = db.execute(
        update(AgentRegistry).where(
            AgentRegistry.id == observed["executor_agent_id"],
            _nullsafe_condition(
                AgentRegistry.enabled, observed["executor_raw_enabled"]),
            _nullsafe_condition(
                AgentRegistry.status, observed["executor_raw_status"]),
            _nullsafe_condition(
                AgentRegistry.tenant_id, observed["executor_raw_tenant_id"]),
            _nullsafe_condition(
                AgentRegistry.workspace_id,
                observed["executor_raw_workspace_id"]),
            _nullsafe_condition(
                AgentRegistry.confidence_score,
                observed["executor_raw_confidence_score"]),
        ).values(id=AgentRegistry.id).execution_options(
            synchronize_session=False)
    )
    if agent_claim.rowcount != 1:
        raise HTTPException(status_code=409, detail={
            "error": "executor_authority_changed",
            "reason": "executor_claim_mismatch",
            "message": "the executor agent changed before the catalog "
                       "commit; no catalog write was attempted",
            "possible_effect": False,
        })

    if approval_id:
        approval_claim = db.execute(
            update(HITLAction).where(
                HITLAction.id == approval_id,
                HITLAction.action_type == "deploy_workflow",
                HITLAction.status == "approved",
                _nullsafe_condition(
                    HITLAction.tenant_id, observed["actor_raw_tenant_id"]),
                _nullsafe_condition(
                    HITLAction.workspace_id,
                    observed["actor_raw_workspace_id"]),
            ).values(id=HITLAction.id).execution_options(
                synchronize_session=False)
        )
        if approval_claim.rowcount != 1:
            raise HTTPException(status_code=409, detail={
                "error": "approval_binding_changed",
                "reason": "approval_claim_mismatch",
                "message": "the approval changed before the catalog commit; "
                           "no catalog write was attempted",
                "possible_effect": False,
            })
        row = db.query(HITLAction).filter(
            HITLAction.id == approval_id).populate_existing().one()
        params = row.params or {}
        expected = {
            "workflow_id": workflow_id,
            "definition_digest": definition_digest,
            "executor_agent_id": observed["executor_agent_id"],
        }
        for key, value in expected.items():
            if value is not None and str(params.get(key)) != str(value):
                raise HTTPException(status_code=409, detail={
                    "error": "approval_binding_changed",
                    "reason": "approval_params_mismatch",
                    "message": "the approval material changed before the "
                               "catalog commit; no catalog write was attempted",
                    "possible_effect": False,
                })

    observed.update({
        "claim": "guarded-conditional-noop-dml",
        "claimed_at": datetime.utcnow().isoformat() + "Z",
        "linearization": (
            "conditional SQL claim held across the catalog replace; peer "
            "revocation committed before the claim refuses; revocation after "
            "the authorized claim commit is not retroactive"),
        "approval_claimed": bool(approval_id),
    })
    return observed


def _commit_authority_claim(db: Session) -> None:
    """Release the held claim. A failure here happens after a file commit."""
    db.commit()


def _can_deploy_directly(agent) -> bool:
    from api.agent_governance_routes import (
        can_deploy_directly, get_maturity_level_from_score,
    )
    score = (agent.confidence_score
             if agent.confidence_score is not None else 0.5)
    return can_deploy_directly(
        get_maturity_level_from_score(score), score)


@router.get("/workflows", response_model=List[WorkflowDefinitionResponse])
async def get_workflows(user: User = Depends(require_permission(Permission.WORKFLOW_VIEW))):
    return [_workflow_response(w, user) for w in _visible_workflows(user)]

@router.get("/workflows/{workflow_id}", response_model=WorkflowDefinitionResponse)
async def get_workflow(
    workflow_id: str,
    response: Response,
    user: User = Depends(require_permission(Permission.WORKFLOW_VIEW)),
):
    workflow = _find_visible_workflow(workflow_id, user)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    enriched = _workflow_response(workflow, user)
    # The body carries the opaque revision used by the visual-editor save; the
    # ETag mirrors it for cache/read consumers.
    response.headers["ETag"] = f'"{enriched["revision"]}"'
    return enriched

def _graph_event_subscriptions(material):
    """Project registered trigger config; None preserves legacy graph semantics."""
    subscriptions = []
    for node in material.get("nodes") or []:
        config = node.get("config") or {}
        if "event_subscription" not in config:
            continue
        binding = config["event_subscription"]
        node_id = node.get("id")
        if (node.get("type") != "trigger" or not isinstance(binding, dict)
                or not isinstance(node_id, str) or not node_id.strip()):
            raise HTTPException(status_code=400, detail="Invalid registered event trigger")
        if "id" in binding and binding["id"] != node_id:
            raise HTTPException(status_code=400, detail="Event trigger identity differs from its node")
        subscriptions.append(dict(binding, id=node_id))
    return subscriptions if subscriptions else None


def _reconcile_graph_event_subscriptions(material, provided, baseline=None):
    """Graph registrations own their projection, including removing the last node."""
    derived = _graph_event_subscriptions(material)
    was_registered = baseline is not None and _graph_event_subscriptions(baseline) is not None
    if derived is None and not was_registered:
        return provided
    derived = derived or []
    if provided is not None and provided != derived:
        raise HTTPException(status_code=400, detail="Event subscriptions differ from the saved trigger graph")
    return derived


def _bind_event_subscriptions(material, subscriptions, user, db):
    """Bind saved trigger material to the current owner and exact source."""
    from dataclasses import asdict
    from core.connection_service import ConnectionService
    from core.workflow_event_admission import _subscription

    normalized = []
    seen_ids = set()
    seen_bindings = set()
    for raw in subscriptions:
        subscription = _subscription(raw)
        if (subscription is None or type(raw.get("enabled")) is not bool
                or any(not isinstance(raw.get(k), str) for k in (
                    "id", "connection_id", "source", "event_type"))):
            raise HTTPException(status_code=400, detail="Invalid event subscription")
        binding = (subscription.connection_id, subscription.source, subscription.event_type)
        if subscription.id in seen_ids or binding in seen_bindings:
            raise HTTPException(status_code=400, detail="Duplicate or ambiguous event subscription")
        metadata = ConnectionService.get_scoped_connection_metadata(
            db, user_id=str(user.id), tenant_id=getattr(user, "tenant_id", None),
            workspace_id=getattr(user, "workspace_id", None),
            connection_id=subscription.connection_id, integration_id=subscription.source)
        if metadata is None:
            raise HTTPException(status_code=400, detail="Event source connection is unavailable in this scope")
        seen_ids.add(subscription.id)
        seen_bindings.add(binding)
        normalized.append(asdict(subscription))
    material["event_subscriptions"] = normalized
    if normalized:
        scope = _caller_scope(user)
        material.update(tenant_id=scope["tenant_id"], workspace_id=scope["workspace_id"],
                        created_by=scope["user_id"], event_binding_version=1)


@router.post("/workflows", response_model=WorkflowDefinition)
async def create_workflow(workflow: WorkflowDefinition, user: User = Depends(require_permission(Permission.WORKFLOW_MANAGE)), db: Session = Depends(get_db)):
    # R81: reject cyclic graphs at composition time (the engine would otherwise
    # execute them in arbitrary insertion order).
    _validate_workflow_dag(workflow.dict())

    # Generate ID if new
    if not workflow.id:
        workflow.id = str(uuid.uuid4())
        workflow.createdAt = datetime.now().isoformat()

    workflow.updatedAt = datetime.now().isoformat()

    workflow_dict = workflow.dict()
    if workflow_dict.get("enabled"):
        _validate_required_action_inputs(workflow_dict)
    # GET-only derived hint; never trust a caller-supplied value even if a
    # request model config ever admits extra fields.
    workflow_dict.pop("can_edit", None)
    for identity_field in (
            "tenant_id", "workspace_id", "created_by",
            "event_binding_version", "event_activation",
            WORKSPACE_TABLE_BINDING_MARKER):
        workflow_dict.pop(identity_field, None)
    table_triggers = _workspace_table_triggers(workflow_dict)
    has_table_trigger = bool(table_triggers)
    subscriptions_provided = ("event_subscriptions" in workflow.model_fields_set
                              and workflow.event_subscriptions is not None)
    subscriptions = _reconcile_graph_event_subscriptions(
        workflow_dict, workflow.event_subscriptions if subscriptions_provided else None)
    subscriptions_provided = subscriptions is not None
    if subscriptions_provided:
        _bind_event_subscriptions(workflow_dict, subscriptions, user, db)
    else:
        workflow_dict.pop("event_subscriptions", None)
    # Deployment metadata is server-owned. A public create/update must never
    # grant scope, digest, agent or approval binding.
    workflow_dict.pop("deployment", None)
    # Revision/correction bookkeeping is server-owned too. Metadata is retained
    # when supplied but a missing value must not replace a real row value with
    # an explicit null in the legacy create/update path.
    workflow_dict.pop("revision", None)
    workflow_dict.pop("corrections", None)
    if workflow_dict.get("metadata") is None:
        workflow_dict.pop("metadata", None)

    def mutator(workflows: List[Dict]):
        existing_index = next(
            (i for i, w in enumerate(workflows)
             if w.get('id') == workflow.id
             or w.get('workflow_id') == workflow.id), -1)
        if existing_index >= 0:
            prior = workflows[existing_index]
            if not _is_visible_to_user(prior, user):
                raise HTTPException(status_code=404, detail="Workflow not found")
            if subscriptions_provided or prior.get("event_binding_version") == 1:
                raise HTTPException(status_code=409, detail="Use the revision-bound workflow save to change event workflows")
            if (has_table_trigger
                    and not prior.get(WORKSPACE_TABLE_BINDING_MARKER)):
                raise _workspace_table_claim_conflict()
            if not subscriptions_provided:
                for field in (
                        "event_subscriptions", "tenant_id", "workspace_id",
                        "created_by", "event_binding_version",
                        WORKSPACE_TABLE_BINDING_MARKER):
                    if field in prior:
                        workflow_dict[field] = copy.deepcopy(prior[field])
            # A scoped internal Tables row keeps its server-owned authority
            # on every same-ID edit, including edits that remove or change
            # the trigger or attempt to spoof owner fields.
            _preserve_workspace_table_authority(workflow_dict, prior)
            if isinstance(prior.get("deployment"), dict):
                workflow_dict["deployment"] = prior["deployment"]
            # A retained same-ID legacy write replaces the editor material but
            # must carry forward the server-owned audit history and any omitted
            # metadata. Caller-supplied correction data was dropped above.
            if "metadata" not in workflow_dict and "metadata" in prior:
                workflow_dict["metadata"] = copy.deepcopy(prior["metadata"])
            if "corrections" in prior:
                workflow_dict["corrections"] = copy.deepcopy(
                    prior["corrections"])
            workflows[existing_index] = workflow_dict
        else:
            if has_table_trigger:
                scope = _caller_scope(user)
                workflow_dict.update(
                    created_by=scope["user_id"],
                    tenant_id=scope["tenant_id"],
                    workspace_id=scope["workspace_id"],
                )
                workflow_dict[WORKSPACE_TABLE_BINDING_MARKER] = 1
            workflows.append(workflow_dict)
        if workflow_dict.get("event_binding_version") == 1:
            from core.workflow_event_activation import bind_activation
            bind_activation(workflow_dict)
        workflow_dict["revision"] = _workflow_revision(workflow_dict)
        return True, workflow_dict

    try:
        return mutate_workflows(mutator)
    except WorkflowStoreUnreadable as exc:
        raise HTTPException(status_code=503, detail={
            "error": "workflow_store_unreadable",
            "message": "the workflow catalog is unreadable; no write was "
                       "attempted and existing bytes were preserved",
            "possible_effect": False,
        }) from exc
    except WorkflowStoreLockError as exc:
        raise HTTPException(status_code=503, detail={
            "error": "workflow_store_lock_unavailable",
            "message": "the workflow catalog lock is unavailable; no write "
                       "was attempted",
            "possible_effect": False,
        }) from exc

@router.delete("/workflows/{workflow_id}")
async def delete_workflow(workflow_id: str, user: User = Depends(require_permission(Permission.WORKFLOW_MANAGE))):
    existing = next(
        (w for w in load_workflows()
         if w.get('id') == workflow_id or w.get('workflow_id') == workflow_id),
        None)
    if existing is not None and not _is_visible_to_user(existing, user):
        raise HTTPException(status_code=404, detail="Workflow not found")

    def mutator(workflows: List[Dict]):
        remaining = [
            w for w in workflows
            if w.get('id') != workflow_id and w.get('workflow_id') != workflow_id
        ]
        return len(remaining) != len(workflows), {"status": "success"}

    try:
        return mutate_workflows(mutator)
    except WorkflowStoreUnreadable as exc:
        raise HTTPException(status_code=503, detail={
            "error": "workflow_store_unreadable",
            "message": "the workflow catalog is unreadable; no write was "
                       "attempted and existing bytes were preserved",
            "possible_effect": False,
        }) from exc
    except WorkflowStoreLockError as exc:
        raise HTTPException(status_code=503, detail={
            "error": "workflow_store_lock_unavailable",
            "message": "the workflow catalog lock is unavailable; no write "
                       "was attempted",
            "possible_effect": False,
        }) from exc


# ---------------------------------------------------------------------------
# Structured visual-editor saves
# ---------------------------------------------------------------------------

# Fields the visual editor owns. Every other persisted field (identity,
# creation time, metadata, deployment bindings, unknown legacy fields) is
# copied from the current row and cannot be changed by a structured save.
_EDITOR_OWNED_FIELDS = (
    "name", "description", "version", "nodes", "connections", "triggers",
    "enabled", "steps", "event_subscriptions",
)


def _revision_conflict(
    expected_revision: Optional[str], current_revision: str,
) -> HTTPException:
    return HTTPException(status_code=409, detail={
        "error": "workflow_revision_conflict",
        "code": "stale_revision",
        "status": "stale",
        "reason": "stale_revision",
        "message": "Workflow changed while it was being edited; nothing was "
                   "overwritten. Reload the workflow and retry with its "
                   "current revision.",
        "provided_revision": expected_revision,
        "current_revision": current_revision,
        "possible_effect": False,
    })


def _commit_structured_workflow_save(
    workflow_id: str,
    baseline: Dict[str, Any],
    modified: Dict[str, Any],
    *,
    expected_revision: str,
    actor_id: str,
    reason: str,
) -> Dict[str, Any]:
    """Commit one same-ID save under the shared RMW and exact snapshot check.

    The current row is re-read under the lock and must equal the snapshot the
    save was based on, and its deterministic revision must equal the revision
    the client read from GET. The correction record is appended in the same
    row while that lock is held.
    """
    def mutator(rows: List[Dict]):
        index = next(
            (i for i, row in enumerate(rows)
             if row.get('id') == workflow_id
             or row.get('workflow_id') == workflow_id), -1)
        if index < 0:
            return False, {"status": "missing"}
        current = rows[index]
        if _is_canonical_generated_workflow(current):
            return False, {"status": "canonical"}
        if current != baseline:
            return False, {
                "status": "stale",
                "current_revision": _workflow_revision(current),
            }
        current_revision = _workflow_revision(current)
        if current_revision != expected_revision:
            return False, {
                "status": "stale",
                "current_revision": current_revision,
            }

        final = copy.deepcopy(modified)
        final.pop("correction_history", None)
        # GET-only derived hint must never be written back to the catalog.
        final.pop("can_edit", None)
        now = datetime.now().isoformat()
        final["updatedAt"] = now
        if "updated_at" in current:
            final["updated_at"] = now
        if final.get("event_binding_version") == 1:
            from core.workflow_event_activation import bind_activation
            bind_activation(final, current)
        after_revision = _workflow_revision(final)
        record = {
            "who": str(actor_id or ""),
            "when": now,
            "reason": str(reason or ""),
            "before_revision": current_revision,
            "after_revision": after_revision,
        }
        history = final.get("corrections")
        history = list(history) if isinstance(history, list) else []
        history.append(record)
        final["corrections"] = history
        final["revision"] = after_revision
        rows[index] = final
        return True, {
            "status": "committed",
            "workflow": final,
            "revision": after_revision,
            "correction": record,
        }

    try:
        return mutate_workflows(mutator)
    except WorkflowStoreUnreadable as exc:
        logger.error("Structured workflow save refused unreadable catalog: %s", exc)
        return {"status": "unreadable"}
    except WorkflowStoreLockError as exc:
        logger.error("Structured workflow save refused unavailable lock: %s", exc)
        return {"status": "locked"}


# Historical snapshots may be full active-definition material or the older
# get_workflow_data() envelope (definition fields under metadata). Only these
# definition fields are restorable; owner, activation, revision, deployment and
# correction/audit fields always remain with the current active row.
_SNAPSHOT_DEFINITION_FIELDS = (
    "name", "description", "version", "nodes", "connections", "triggers",
    "enabled", "steps", "event_subscriptions",
)


def _snapshot_definition_fields(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """Extract restorable definition fields from one historical snapshot."""
    if not isinstance(snapshot, dict):
        raise HTTPException(status_code=400, detail="Invalid workflow snapshot")
    fields: Dict[str, Any] = {}
    for key in _SNAPSHOT_DEFINITION_FIELDS:
        if key in snapshot:
            fields[key] = copy.deepcopy(snapshot[key])
    metadata = snapshot.get("metadata")
    if isinstance(metadata, dict):
        for key in ("name", "description"):
            if key not in fields and key in metadata:
                fields[key] = copy.deepcopy(metadata[key])
        for key in ("nodes", "connections"):
            if key not in fields and key in metadata:
                fields[key] = copy.deepcopy(metadata[key])
    return fields


def prepare_event_bound_workflow_restore(
    snapshot: Dict[str, Any],
    *,
    baseline: Dict[str, Any],
    user: User,
    db: Session,
) -> Dict[str, Any]:
    """Build current-authority active material from a historical snapshot.

    This is the shared event-binding validation path used by active rollback.
    It reuses the structured save's graph projection, reconciliation and
    scoped connection binding against the current actor/session. Stored
    activation metadata from the snapshot is never copied or trusted; the
    active commit recomputes activation from the current baseline after this
    validation succeeds.
    """
    fields = _snapshot_definition_fields(snapshot)
    candidate = copy.deepcopy(baseline)
    for key, value in fields.items():
        candidate[key] = value

    has_graph = "nodes" in fields and isinstance(fields.get("nodes"), list)
    graph_nodes = fields.get("nodes") if has_graph else None
    graph_nonempty = bool(has_graph and graph_nodes)
    explicit_subscriptions = "event_subscriptions" in fields
    raw_subscriptions = fields.get("event_subscriptions")
    if (explicit_subscriptions and raw_subscriptions is not None
            and not isinstance(raw_subscriptions, list)):
        raise HTTPException(status_code=400, detail="Invalid event subscription")

    baseline_subscriptions = baseline.get("event_subscriptions")
    baseline_event_bound = bool(
        _graph_event_subscriptions(baseline) is not None
        or baseline.get("event_binding_version") == 1
        or baseline.get("event_activation") is not None
        or (isinstance(baseline_subscriptions, list) and baseline_subscriptions)
    )
    snapshot_event_metadata = bool(
        snapshot.get("event_binding_version") not in (None, "")
        or snapshot.get("event_activation") is not None
    )
    if not graph_nonempty and not explicit_subscriptions:
        if baseline_event_bound or snapshot_event_metadata:
            raise HTTPException(status_code=409, detail={
                "error": "event_snapshot_incomplete",
                "message": (
                    "the target snapshot does not contain enough event-binding "
                    "or trigger-graph detail to restore this event-bound "
                    "workflow safely; no active or historical write was "
                    "attempted"
                ),
                "possible_effect": False,
            })

    # Never carry activation metadata from the snapshot (or stale current
    # activation for a now non-event row). bind_activation in the active commit
    # rebuilds it from the current baseline and current owner scope.
    candidate.pop("event_activation", None)

    if explicit_subscriptions:
        if raw_subscriptions is None:
            # An explicit null means no event subscriptions. Only bind the
            # empty projection when current authority actually has event state
            # to clear; ordinary legacy rows keep their existing shape.
            provided = [] if baseline_event_bound else None
        else:
            provided = copy.deepcopy(raw_subscriptions)
    else:
        provided = None
        if (graph_nonempty and baseline_event_bound
                and _graph_event_subscriptions(candidate) is None):
            # A complete target graph with no event trigger owns the removal
            # of the last registration, matching the structured save path.
            provided = []
    try:
        subscriptions = _reconcile_graph_event_subscriptions(
            candidate, provided, baseline)
    except HTTPException as exc:
        derived = _graph_event_subscriptions(candidate)
        if derived is None or provided is None:
            raise
        # A full-row snapshot stores the normalized subscription projection
        # while the trigger graph stores the raw binding. Accept them only when
        # both canonicalize to the same shared subscription contract; any real
        # binding difference still refuses with the reconcile error.
        try:
            from dataclasses import asdict
            from core.workflow_event_admission import _subscription

            def _canonical(items):
                if not isinstance(items, list):
                    return None
                canonical = []
                for raw in items:
                    if not isinstance(raw, dict):
                        return None
                    subscription = _subscription(raw)
                    if subscription is None:
                        return None
                    canonical.append(asdict(subscription))
                return canonical

            same_projection = _canonical(provided) == _canonical(derived)
        except Exception:
            raise exc
        if not same_projection:
            raise exc
        subscriptions = derived
    if subscriptions is not None:
        _bind_event_subscriptions(candidate, subscriptions, user, db)
    return candidate


# ---------------------------------------------------------------------------
# Active-catalog rollback authority
# ---------------------------------------------------------------------------


def _rollback_snapshot_metadata(snapshot: Dict[str, Any]):
    """Return the legacy version-projection metadata wrapper, if present."""
    metadata = snapshot.get("metadata")
    if isinstance(metadata, dict):
        return metadata
    return None


def _snapshot_lookup(snapshot: Dict[str, Any], key: str):
    """Prefer direct row fields, falling back to the legacy projection wrapper."""
    if key in snapshot:
        return True, snapshot[key]
    metadata = _rollback_snapshot_metadata(snapshot)
    if metadata is not None and key in metadata:
        return True, metadata[key]
    return False, None


def _steps_are_node_projection(
    steps: Any, nodes: List[Dict[str, Any]],
) -> bool:
    """True when a projection's steps merely mirror its node graph.

    Historical snapshots created by ``get_workflow_data`` synthesize one step
    per node in insertion order. Storing that synthesized list back would make
    the graph's canonical topological linearization stale, so it is dropped
    and re-derived on read instead.
    """
    if not isinstance(steps, list) or not isinstance(nodes, list):
        return False
    if len(steps) != len(nodes):
        return False
    nodes_by_id = {
        node.get("id"): node for node in nodes if isinstance(node, dict)
    }
    if len(nodes_by_id) != len(steps):
        return False
    for step in steps:
        if not isinstance(step, dict):
            return False
        node = nodes_by_id.get(step.get("id"))
        if not isinstance(node, dict):
            return False
        config = node.get("config")
        if not isinstance(config, dict):
            config = {}
        if (step.get("name") != node.get("title", node.get("id"))
                or step.get("service") != config.get("service", "default")
                or step.get("action") != config.get("action", "default")
                or step.get("parameters", {}) != config.get("parameters", {})):
            return False
    return True


def _rollback_snapshot_event_material(snapshot: Dict[str, Any]) -> bool:
    """Detect event-bound workflow material in a historical snapshot."""
    if not isinstance(snapshot, dict):
        return False
    if snapshot.get("event_binding_version") is not None:
        return True
    direct_subscriptions = snapshot.get("event_subscriptions")
    if isinstance(direct_subscriptions, list) and direct_subscriptions:
        return True
    metadata = _rollback_snapshot_metadata(snapshot)
    if metadata is not None:
        legacy_subscriptions = metadata.get("event_subscriptions")
        if isinstance(legacy_subscriptions, list) and legacy_subscriptions:
            return True
    nodes = snapshot.get("nodes")
    if not isinstance(nodes, list) and metadata is not None:
        nodes = metadata.get("nodes")
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        config = node.get("config")
        if isinstance(config, dict) and "event_subscription" in config:
            return True
    return False


def rollback_event_authority_conflict(
    current: Dict[str, Any], snapshot: Dict[str, Any],
) -> bool:
    """Detect event-bound material that must use event-binding authority.

    Restoring a graph with registered event triggers requires binding exact
    current connections/owner scope through the shared event preparation
    path. The history-first coordinator routes material detected here through
    that preparation instead of reviving stale bindings or bypassing the
    admission gate.
    """
    if current.get("event_binding_version") == 1:
        return True
    if current.get("event_subscriptions"):
        return True
    try:
        if _graph_event_subscriptions(current) is not None:
            return True
    except HTTPException:
        return True
    return _rollback_snapshot_event_material(snapshot)


def _rollback_requires_event_preparation(
    current: Dict[str, Any], snapshot: Dict[str, Any],
) -> bool:
    """True when rollback material carries event state needing preparation."""
    if current.get("event_activation") is not None:
        return True
    if isinstance(snapshot, dict):
        if snapshot.get("event_activation") is not None:
            return True
        if "event_subscriptions" in snapshot:
            raw_subscriptions = snapshot.get("event_subscriptions")
            if (raw_subscriptions is not None
                    and not isinstance(raw_subscriptions, list)):
                # Malformed historical subscription input is still
                # event-binding material; shared preparation refuses it
                # explicitly.
                return True
    return rollback_event_authority_conflict(current, snapshot)


def _prepare_event_rollback_candidate(
    current: Dict[str, Any],
    snapshot: Dict[str, Any],
    *,
    user: User,
    db: Session,
) -> Dict[str, Any]:
    """Run shared current-owner event preparation for a rollback candidate.

    Historical subscription material is only input to graph reconciliation
    and current-owner scope binding; it is never trusted as current authority.
    The returned candidate carries no snapshot activation metadata and has
    not been activated yet; the active commit recomputes activation from the
    current baseline only after this preparation and definition validation
    succeed.
    """
    try:
        candidate = prepare_event_bound_workflow_restore(
            snapshot, baseline=current, user=user, db=db)
    except HTTPException as exc:
        # Preserve the shared event-validation refusal detail for callers;
        # the route re-raises marked refusals without rewriting them.
        try:
            exc._event_binding_refusal = True
        except Exception:
            pass
        raise
    candidate.pop("steps_count", None)
    candidate.pop("can_edit", None)
    _validate_restored_workflow_definition(candidate)
    return candidate


def _rollback_revision_without_activation(row: Dict[str, Any]) -> str:
    """Revision of a row with server-owned activation metadata excluded."""
    material = copy.deepcopy(row)
    material.pop("event_activation", None)
    return _workflow_revision(material)


_ROLLBACK_DB_UNSET = object()


def build_workflow_rollback_candidate(
    current: Dict[str, Any], snapshot: Dict[str, Any],
) -> Dict[str, Any]:
    """Project a historical snapshot onto the current authoritative row.

    Only editor-owned definition material is restored. Identity, scope,
    deployment bindings, event activation cutoffs, top-level editor-neutral
    metadata, unknown legacy fields, creation timestamps, revision and the
    correction audit are preserved from the current row.
    """
    if not isinstance(snapshot, dict):
        raise HTTPException(
            status_code=422,
            detail="Target version does not contain a workflow definition",
        )
    candidate = copy.deepcopy(current)

    for field in ("name", "description", "version", "enabled", "triggers"):
        present, value = _snapshot_lookup(snapshot, field)
        if present and value is not None:
            candidate[field] = copy.deepcopy(value)

    nodes_present, nodes_value = _snapshot_lookup(snapshot, "nodes")
    connections_present, connections_value = _snapshot_lookup(
        snapshot, "connections")
    if nodes_present and nodes_value is not None:
        candidate["nodes"] = copy.deepcopy(nodes_value)
    if connections_present and connections_value is not None:
        candidate["connections"] = copy.deepcopy(connections_value)

    steps_present, steps_value = _snapshot_lookup(snapshot, "steps")
    graph_has_content = bool(candidate.get("nodes"))
    if steps_present:
        if steps_value is None:
            if nodes_present:
                candidate.pop("steps", None)
        elif isinstance(steps_value, list):
            if (nodes_present and graph_has_content
                    and _steps_are_node_projection(
                        steps_value, candidate.get("nodes") or [])):
                candidate.pop("steps", None)
            else:
                candidate["steps"] = copy.deepcopy(steps_value)
        else:
            candidate["steps"] = copy.deepcopy(steps_value)
    elif nodes_present and graph_has_content:
        # A graph snapshot without a step projection replaced the graph;
        # never keep the old definition's cached/stored steps.
        candidate.pop("steps", None)
    candidate.pop("steps_count", None)
    candidate.pop("can_edit", None)

    if "parameters" in snapshot:
        if snapshot.get("parameters") or "parameters" in current:
            candidate["parameters"] = copy.deepcopy(
                snapshot.get("parameters") or {})
    if "dependencies" in snapshot:
        if snapshot.get("dependencies") or "dependencies" in current:
            candidate["dependencies"] = copy.deepcopy(
                snapshot.get("dependencies"))

    # These are explicitly current-authority material. Even a full-row
    # historical snapshot cannot rewrite them through rollback.
    for field in (
        "id", "workflow_id", "tenant_id", "workspace_id", "created_by",
        "event_binding_version", "event_activation", "deployment",
        "metadata", "revision", "corrections", "createdAt", "created_at",
    ):
        if field in current:
            candidate[field] = copy.deepcopy(current[field])
        else:
            candidate.pop(field, None)
    return candidate


def _validate_restored_workflow_definition(candidate: Dict[str, Any]) -> None:
    _validate_workflow_dag(candidate)
    if candidate.get("enabled"):
        _validate_required_action_inputs(candidate)


def preview_workflow_rollback(
    current: Dict[str, Any], snapshot: Dict[str, Any],
    user: Optional[User] = None, db: Optional[Session] = None,
) -> Dict[str, Any]:
    """Validate a rollback against the current row without mutating anything.

    Event-bound material is prepared through the shared current-owner
    validation path when the acting user and database session are supplied.
    Preparation never activates the candidate; activation belongs to the
    active commit after validation succeeds.
    """
    if _is_canonical_generated_workflow(current):
        return {"status": "canonical"}
    current_revision = _workflow_revision(current)
    event_prepared = False
    if _rollback_requires_event_preparation(current, snapshot):
        if user is None:
            return {"status": "event_bound"}
        candidate = _prepare_event_rollback_candidate(
            current, snapshot, user=user, db=db)
        event_prepared = True
    else:
        candidate = build_workflow_rollback_candidate(current, snapshot)
        _validate_restored_workflow_definition(candidate)
    if event_prepared:
        already_current = (
            _rollback_revision_without_activation(candidate)
            == _rollback_revision_without_activation(current)
        )
    else:
        already_current = _workflow_revision(candidate) == current_revision
    if already_current:
        return {
            "status": "already_current",
            "revision": current_revision,
            "workflow": current,
        }
    return {
        "status": "changes",
        "current_revision": current_revision,
        "candidate": candidate,
    }


def workflow_row_has_rollback_operation(
    row: Optional[Dict[str, Any]], operation_id: str,
) -> bool:
    if not row or not operation_id:
        return False
    corrections = row.get("corrections")
    if not isinstance(corrections, list):
        return False
    return any(
        isinstance(record, dict)
        and record.get("kind") == "rollback"
        and record.get("operation_id") == operation_id
        for record in corrections
    )


def commit_workflow_rollback(
    workflow_id: str,
    baseline: Dict[str, Any],
    snapshot: Dict[str, Any],
    *,
    user: User,
    expected_revision: str,
    actor_id: str,
    reason: str,
    target_version: str,
    history_version: str,
    operation_id: str,
    db: Any = _ROLLBACK_DB_UNSET,
) -> Dict[str, Any]:
    """Commit one active rollback under the shared catalog RMW.

    No historical write happens here: the caller records history first, then
    this function performs the single active transition (or refuses without
    touching the catalog). Event-bound material is revalidated through the
    shared current-owner event preparation path against the exact row read
    under the lock, and activation is recomputed from that current baseline
    only after validation succeeds. The correction record is appended in the
    same row and atomic replace, carrying the rollback operation identity so
    retries and post-restart reconciliation can tie the active transition to
    its history.
    """
    committed: Optional[Dict[str, Any]] = None

    def mutator(rows: List[Dict]):
        nonlocal committed
        index = next(
            (i for i, row in enumerate(rows)
             if row.get('id') == workflow_id
             or row.get('workflow_id') == workflow_id), -1)
        if index < 0:
            return False, {"status": "missing"}
        current = rows[index]
        if not _is_visible_to_user(current, user):
            return False, {"status": "missing"}
        current_revision = _workflow_revision(current)
        if current != baseline:
            return False, {
                "status": "stale",
                "current_revision": current_revision,
            }
        if expected_revision and current_revision != expected_revision:
            return False, {
                "status": "stale",
                "current_revision": current_revision,
            }
        if _is_canonical_generated_workflow(current):
            return False, {"status": "canonical"}
        event_prepared = False
        if _rollback_requires_event_preparation(current, snapshot):
            if db is _ROLLBACK_DB_UNSET:
                # No session was supplied, so current-owner connections
                # cannot be validated; refuse without touching the catalog.
                return False, {"status": "event_bound"}
            candidate = _prepare_event_rollback_candidate(
                current, snapshot, user=user, db=db)
            event_prepared = True
        else:
            candidate = build_workflow_rollback_candidate(current, snapshot)
            _validate_restored_workflow_definition(candidate)
        if event_prepared:
            already_current = (
                _rollback_revision_without_activation(candidate)
                == _rollback_revision_without_activation(current)
            )
        else:
            already_current = _workflow_revision(candidate) == current_revision
        if already_current:
            return False, {
                "status": "already_current",
                "revision": current_revision,
                "workflow": current,
            }

        now = datetime.now().isoformat()
        candidate["updatedAt"] = now
        if "updated_at" in current:
            candidate["updated_at"] = now
        candidate.pop("can_edit", None)
        if event_prepared and candidate.get("event_binding_version") == 1:
            # Server-owned activation is recomputed from the current baseline
            # only after event preparation and definition validation succeed.
            from core.workflow_event_activation import bind_activation
            bind_activation(candidate, current)
        after_revision = _workflow_revision(candidate)
        record = {
            "who": str(actor_id or ""),
            "when": now,
            "reason": str(reason or ""),
            "before_revision": current_revision,
            "after_revision": after_revision,
            "kind": "rollback",
            "operation_id": operation_id,
            "target_version": target_version,
            "history_version": history_version,
            "source": "workflow_version_rollback",
        }
        history = candidate.get("corrections")
        history = list(history) if isinstance(history, list) else []
        history.append(record)
        candidate["corrections"] = history
        candidate["revision"] = after_revision
        rows[index] = candidate
        committed = {
            "status": "committed",
            "workflow": candidate,
            "revision": after_revision,
            "before_revision": current_revision,
            "correction": record,
            "operation_id": operation_id,
            "history_version": history_version,
            "target_version": target_version,
        }
        return True, committed

    try:
        result = mutate_workflows(mutator)
    except HTTPException:
        raise
    except WorkflowStoreUnreadable as exc:
        logger.error("Workflow rollback refused unreadable catalog: %s", exc)
        return {"status": "unreadable"}
    except WorkflowStoreLockError as exc:
        logger.error("Workflow rollback refused unavailable lock: %s", exc)
        return {"status": "locked"}
    except Exception as exc:  # noqa: BLE001 — reconcile; never claim rollback
        logger.error("Workflow rollback catalog write failed: %s", exc)
        if committed is not None:
            result = dict(committed)
            result["status"] = "write_error"
            result["error"] = str(exc)
            return result
        return {"status": "write_error", "error": str(exc)}
    return result


@router.put("/workflows/{workflow_id}", response_model=WorkflowDefinition)
async def save_structured_workflow(
    workflow_id: str,
    response: Response,
    body: WorkflowSaveRequest = Body(...),
    user: User = Depends(require_permission(Permission.WORKFLOW_MANAGE)),
    db: Session = Depends(get_db),
):
    """Save a visual-editor definition onto its existing same-ID ordinary row.

    GET exposes ``revision``; the save must send that exact value. Every
    omitted editor field keeps its stored value. Generated rows keep their
    canonical SQL owner and are refused here.
    """
    provided = {
        key: value for key, value in body.dict(exclude_unset=True).items()
        if value is not None
    }
    expected_revision = str(provided.get("revision") or "").strip()
    reason = str(provided.get("reason") or "")

    try:
        baseline = next(
            (row for row in load_workflows_strict()
             if row.get('id') == workflow_id
             or row.get('workflow_id') == workflow_id),
            None)
    except WorkflowStoreUnreadable as exc:
        raise HTTPException(status_code=503, detail={
            "error": "workflow_store_unreadable",
            "message": "the workflow catalog is unreadable; no write was "
                       "attempted and existing bytes were preserved",
            "possible_effect": False,
        }) from exc
    if baseline is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if not _is_visible_to_user(baseline, user):
        raise HTTPException(status_code=404, detail="Workflow not found")

    if _is_canonical_generated_workflow(baseline):
        raise HTTPException(status_code=409, detail={
            "error": "canonical_workflow",
            "code": "canonical_workflow",
            "status": "canonical",
            "reason": "generated_canonical_owner",
            "message": "Generated workflows keep their canonical design; "
                       "change them through their deploy owner. Nothing was "
                       "overwritten.",
            "possible_effect": False,
        })

    if not expected_revision:
        raise HTTPException(status_code=400, detail={
            "error": "workflow_revision_required",
            "message": "a structured save must include the revision read from "
                       "GET",
            "possible_effect": False,
        })

    current_revision = _workflow_revision(baseline)
    if expected_revision != current_revision:
        raise _revision_conflict(expected_revision, current_revision)

    modified = copy.deepcopy(baseline)
    for field in _EDITOR_OWNED_FIELDS:
        if field in provided:
            modified[field] = copy.deepcopy(provided[field])
    table_triggers = _workspace_table_triggers(modified)
    baseline_table_scoped = bool(baseline.get(WORKSPACE_TABLE_BINDING_MARKER))
    if table_triggers and not baseline_table_scoped:
        # A legacy row cannot be turned into a scoped Tables workflow by a
        # revision-bound save; only a newly authored graph gets that identity.
        raise _workspace_table_claim_conflict()
    subscriptions = _reconcile_graph_event_subscriptions(
        modified, provided.get("event_subscriptions"), baseline)
    if subscriptions is not None:
        _bind_event_subscriptions(modified, subscriptions, user, db)
    # Preserve the original server-owned identity when an existing Tables row
    # is edited, even if the trigger was removed or changed in the graph.
    _preserve_workspace_table_authority(modified, baseline)
    # A graph save clears the cached/derived step projection unless the caller
    # changed steps too, so GET re-linearizes the new nodes instead of
    # returning a stale step list. Step-based rows also carry ``nodes: []`` in
    # GET bodies, so an empty graph must not erase an explicit step list.
    baseline_steps = _resolve_workflow_steps(copy.deepcopy(baseline))
    baseline_has_steps = bool(baseline.get("steps"))
    graph_supplied = "nodes" in provided or "connections" in provided
    graph_changed = (
        ("nodes" in provided
         and provided.get("nodes") != baseline.get("nodes"))
        or ("connections" in provided
            and provided.get("connections") != baseline.get("connections"))
    )
    graph_has_content = bool(provided.get("nodes")) or bool(
        provided.get("connections"))
    if graph_supplied and (
            not baseline_has_steps
            or (graph_has_content and graph_changed)):
        if "steps" not in provided or provided.get("steps") == baseline_steps:
            modified.pop("steps", None)
            modified.pop("steps_count", None)
    if "steps" in provided:
        modified.pop("steps_count", None)

    if modified.get("enabled"):
        _validate_required_action_inputs(modified)

    result = _commit_structured_workflow_save(
        workflow_id, baseline, modified,
        expected_revision=expected_revision,
        actor_id=str(getattr(user, "id", "") or ""),
        reason=reason,
    )
    status = result.get("status")
    if status == "committed":
        enriched = _enrich_workflow(result["workflow"])
        response.headers["ETag"] = f'"{enriched["revision"]}"'
        return enriched
    if status == "missing":
        raise HTTPException(status_code=404, detail="Workflow not found")
    if status == "canonical":
        raise HTTPException(status_code=409, detail={
            "error": "canonical_workflow",
            "code": "canonical_workflow",
            "status": "canonical",
            "reason": "generated_canonical_owner",
            "message": "Generated workflows keep their canonical design; "
                       "nothing was overwritten.",
            "possible_effect": False,
        })
    if status == "stale":
        raise _revision_conflict(
            expected_revision, str(result.get("current_revision") or ""))
    if status == "unreadable":
        raise HTTPException(status_code=503, detail={
            "error": "workflow_store_unreadable",
            "message": "the workflow catalog is unreadable; no write was "
                       "attempted and existing bytes were preserved",
            "possible_effect": False,
        })
    if status == "locked":
        raise HTTPException(status_code=503, detail={
            "error": "workflow_store_lock_unavailable",
            "message": "the workflow catalog lock is unavailable; no write "
                       "was attempted",
            "possible_effect": False,
        })
    raise HTTPException(status_code=409, detail={
        "error": "workflow_save_conflict",
        "message": "the workflow save did not commit; reload and retry",
        "possible_effect": False,
    })


class DeployWorkflowRequest(BaseModel):
    definition_digest: str
    agent_id: Optional[str] = None
    approval_id: Optional[str] = None


@router.post("/workflows/{workflow_id}/deploy")
async def deploy_generated_workflow(
    workflow_id: str,
    request: DeployWorkflowRequest,
    user: User = Depends(require_permission(Permission.WORKFLOW_MANAGE)),
    db: Session = Depends(get_db),
):
    """Save one authorized generated design as a manually runnable workflow.

    This is the additive deployment command. It never executes and never
    schedules. The durable SQL blueprint remains the execution authority; the
    JSON catalog row is a scoped projection plus reference. Pending approval
    records exactly one durable HITL row and does not write the catalog.
    """
    from core.workflow_blueprint_service import (
        load_blueprint, project_qualified_classifier_graph, register_compiled_workflow,
    )

    scope = _caller_scope(user)
    view = load_blueprint(
        db,
        workflow_id=workflow_id,
        tenant_id=scope["tenant_id"],
        workspace_id=scope["workspace_id"],
    )
    if view is None:
        raise HTTPException(status_code=404, detail={
            "error": "workflow_not_found",
            "message": "workflow not found",
        })

    stored_digest = str(view.get("definition_digest") or "")
    request_digest = str(request.definition_digest or "")
    recomputed_digest = _recompute_definition_digest(view)
    if (not request_digest or not stored_digest
            or request_digest != stored_digest
            or recomputed_digest != stored_digest):
        raise HTTPException(status_code=409, detail={
            "error": "definition_digest_mismatch",
            "message": "the requested material does not match the persisted "
                       "canonical blueprint",
            "stored_digest": stored_digest,
            "recomputed_digest": recomputed_digest,
        })

    blockers = list(view.get("execution_blockers") or [])
    if not view.get("execution_ready", True):
        raise HTTPException(status_code=422, detail={
            "error": "execution_blocked",
            "message": "the blueprint is reviewable but not executable",
            "blockers": blockers,
        })

    try:
        classifier_graph = project_qualified_classifier_graph(view)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={
            "error": "malformed_generated_entry",
            "message": "The generated classifier definition is malformed.",
        }) from exc
    def deployment_controls(row):
        if classifier_graph is None:
            return {}
        from core.workflow_generated_event_binding import generated_event_setup

        controls = {"input_fields": ["message"]}
        setup = generated_event_setup(view, row)
        if setup is not None:
            controls["event_setup"] = setup
        return controls

    provenance = view.get("provenance") or {}
    recorded_agent = str(
        provenance.get("requested_executor_agent_id") or "").strip()
    requested_agent = str(request.agent_id or "").strip()
    if recorded_agent and requested_agent and requested_agent != recorded_agent:
        raise HTTPException(status_code=409, detail={
            "error": "agent_binding_mismatch",
            "message": "the requested agent does not match the recorded "
                       "executor provenance",
            "recorded_agent_id": recorded_agent,
        })
    agent_id = recorded_agent or requested_agent

    # Old requests without a recorded agent remain reviewable designs. They
    # can only deploy through a fresh explicit matching review; a UI-supplied
    # higher-maturity agent never grants direct authority.
    direct = False
    if recorded_agent:
        agent = _scoped_agent(db, recorded_agent, scope)
        if agent is None:
            raise HTTPException(status_code=404, detail={
                "error": "executor_agent_unavailable",
                "message": "the recorded executor agent is not available in "
                           "this scope",
            })
        direct = _can_deploy_directly(agent)

    trigger_type = "manual"
    for trigger in view.get("triggers") or []:
        trigger_type = str(
            trigger.get("schedule") or trigger.get("trigger_event")
            or trigger.get("condition") or "manual")
        break

    # Idempotency/conflict against the existing catalog row. Replay requires
    # every binding to still match; the digest alone is not authority.
    try:
        existing = _read_catalog_row(workflow_id)
    except WorkflowStoreUnreadable as exc:
        raise HTTPException(status_code=503, detail={
            "error": "workflow_store_unreadable",
            "message": "the workflow catalog is unreadable; no write was "
                       "attempted and existing bytes were preserved",
            "possible_effect": False,
        }) from exc
    if existing is not None:
        deployment = existing.get("deployment") or {}
        if str(deployment.get("definition_digest")) != stored_digest:
            raise HTTPException(status_code=409, detail={
                "error": "workflow_material_conflict",
                "message": "a different deployed material already owns this id",
            })
        verified = _verify_existing_deployment(
            db, existing, workflow_id=workflow_id, view=view, scope=scope,
            stored_digest=stored_digest, recorded_agent=recorded_agent,
            requested_agent=requested_agent)
        if verified.get("status") == "not_found":
            raise HTTPException(status_code=404, detail={
                "error": "workflow_not_found",
                "message": "workflow not found",
            })
        if not verified.get("ok"):
            raise HTTPException(status_code=409, detail={
                "error": "deployment_binding_mismatch",
                "message": "the existing deployment no longer matches the "
                           "current actor/agent/approval bindings",
                "reasons": verified.get("reasons") or [],
            })
        return {
            "status": "already_deployed",
            **deployment_controls(existing),
            "workflow_id": workflow_id,
            "definition_digest": stored_digest,
            "execution_mode": view.get("execution_mode") or "one_off",
            "manual_run_endpoint":
                f"/api/v1/workflows/workflows/{workflow_id}/execute",
            "approval_id": deployment.get("approval_id"),
            "operation_id": deployment.get("operation_id"),
            "scheduler_job_id": None,
            "message": "This design is already saved and manually "
                       "runnable; no new run or schedule was started.",
        }

    material = _deploy_approval_material(
        view, scope=scope, agent_id=agent_id or "system_default_agent",
        trigger_type=trigger_type)

    approval_id = request.approval_id
    if approval_id:
        checked = _check_deploy_approval(
            db, approval_id=approval_id, material=material)
        decision = checked["decision"]
        if decision == "not_found":
            raise HTTPException(status_code=404, detail={
                "error": "approval_not_found",
                "message": "approval not found in this scope",
            })
        if decision == "mismatch":
            raise HTTPException(status_code=409, detail={
                "error": "approval_binding_mismatch",
                "message": "the approval is not bound to this exact material",
            })
        if decision == "already_consumed":
            # Catalog should already exist; reaching here means the stores
            # disagree. Report the uncertainty instead of claiming a rollback
            # or blindly re-deploying.
            return {
                "status": "committed_unverified",
                "workflow_id": workflow_id,
                "definition_digest": stored_digest,
                "approval_id": approval_id,
                "scheduler_job_id": None,
                "message": "The approval was already consumed but the catalog "
                           "row could not be verified. Reconcile before retry.",
            }
        if decision != "approved":
            raise HTTPException(status_code=409, detail={
                "error": "approval_not_approved",
                "message": f"approval is {decision}, not approved",
                "approval_id": approval_id,
            })
    elif direct:
        pass
    else:
        approval_id = _find_or_create_deploy_approval(
            db, material=material,
            reason=(
                "Generated workflow deployment requires exact human review: "
                f"{workflow_id} ({stored_digest})."),
        )
        return {
            "status": "pending_approval",
            "workflow_id": workflow_id,
            "definition_digest": stored_digest,
            "execution_mode": view.get("execution_mode") or "one_off",
            "manual_run_endpoint":
                f"/api/v1/workflows/workflows/{workflow_id}/execute",
            "approval_id": approval_id,
            "scheduler_job_id": None,
            "message": "Submitted for approval. No workflow was activated, "
                       "executed or scheduled.",
        }

    operation_id = _deploy_operation_id(
        tenant_id=scope["tenant_id"],
        workspace_id=scope["workspace_id"],
        workflow_id=workflow_id,
        definition_digest=stored_digest,
        approval_id=approval_id,
    )
    committed_at = datetime.utcnow().isoformat() + "Z"
    deployment = {
        "schema": "generated-workflow-deployment-1",
        "operation_id": operation_id,
        "canonical_workflow_id": workflow_id,
        "canonical_blueprint_id": view.get("blueprint_id"),
        "definition_digest": stored_digest,
        "executor_agent_id": agent_id or "system_default_agent",
        "tenant_id": scope["tenant_id"],
        "workspace_id": scope["workspace_id"],
        "owner_user_id": scope["user_id"],
        "approval_id": approval_id,
        "execution_mode": view.get("execution_mode") or "one_off",
        "triggers_activated": False,
        "committed_at": committed_at,
    }
    projection = _project_blueprint_to_catalog(view, deployment=deployment)

    def mutator(workflows: List[Dict]):
        # Closest point to the atomic replace: reload actor/executor and
        # record the visible conditional claim that authorized this commit.
        deployment["authority"] = _reauthorize_deployment(
            db, scope, agent_id or "system_default_agent",
            require_direct=direct, approval_id=approval_id,
            workflow_id=workflow_id, definition_digest=stored_digest)
        projection["deployment"] = deployment
        for index, row in enumerate(workflows):
            if (row.get("id") == workflow_id
                    or row.get("workflow_id") == workflow_id):
                prior = row.get("deployment") or {}
                if str(prior.get("definition_digest")) == stored_digest:
                    return False, {"status": "already_deployed"}
                return False, {"status": "conflict"}
        workflows.append(projection)
        return True, {"status": "deployed"}

    try:
        result = mutate_workflows(mutator)
    except HTTPException:
        raise
    except WorkflowStoreUnreadable as exc:
        logger.error("Generated workflow write refused unreadable catalog: %s", exc)
        raise HTTPException(status_code=503, detail={
            "error": "workflow_store_unreadable",
            "message": "the workflow catalog is unreadable; no write was "
                       "attempted and existing bytes were preserved",
            "possible_effect": False,
        }) from exc
    except WorkflowStoreLockError as exc:
        logger.error("Generated workflow write refused unavailable lock: %s", exc)
        raise HTTPException(status_code=503, detail={
            "error": "workflow_store_lock_unavailable",
            "message": "the workflow catalog lock is unavailable; no write "
                       "was attempted",
            "possible_effect": False,
        }) from exc
    except Exception as exc:  # noqa: BLE001 — reconcile, never assume rollback
        logger.error("Generated workflow catalog write failed: %s", exc)
        try:
            row = _read_catalog_row(workflow_id)
        except WorkflowStoreUnreadable:
            row = None
        if _row_matches_deployment(
                row, workflow_id=workflow_id,
                definition_digest=stored_digest,
                tenant_id=scope["tenant_id"],
                workspace_id=scope["workspace_id"],
                operation_id=operation_id):
            return {
                "status": "committed_unverified",
                "workflow_id": workflow_id,
                "definition_digest": stored_digest,
                "approval_id": approval_id,
                "operation_id": operation_id,
                "possible_effect": True,
                "scheduler_job_id": None,
                "message": "The catalog write committed but its exact readback "
                           "raised. Reconcile before retry; this is not a "
                           "rollback or an exactly-once claim.",
            }
        raise HTTPException(status_code=503, detail={
            "error": "deployment_write_unknown",
            "message": "the catalog write raised and its exact readback did "
                       "not verify. A write may have committed; reconcile "
                       "using the operation id instead of assuming rollback "
                       "or retrying blindly",
            "operation_id": operation_id,
            "possible_effect": True,
        }) from exc

    if result["status"] == "conflict":
        raise HTTPException(status_code=409, detail={
            "error": "workflow_material_conflict",
            "message": "a different deployed material already owns this id",
        })
    if result["status"] == "already_deployed":
        try:
            concurrent = _read_catalog_row(workflow_id)
        except WorkflowStoreUnreadable as exc:
            raise HTTPException(status_code=503, detail={
                "error": "workflow_store_unreadable",
                "message": "the workflow catalog became unreadable; no "
                           "success is claimed",
                "possible_effect": True,
            }) from exc
        replay = _verify_existing_deployment(
            db, concurrent or {}, workflow_id=workflow_id, view=view,
            scope=scope, stored_digest=stored_digest,
            recorded_agent=recorded_agent, requested_agent=requested_agent)
        if not replay.get("ok"):
            raise HTTPException(status_code=409, detail={
                "error": "deployment_binding_mismatch",
                "message": "a concurrent deployment exists but does not "
                           "match the current actor/agent/approval bindings",
                "reasons": replay.get("reasons") or [],
            })
        return {
            "status": "already_deployed",
            **deployment_controls(concurrent),
            "workflow_id": workflow_id,
            "definition_digest": stored_digest,
            "execution_mode": view.get("execution_mode") or "one_off",
            "manual_run_endpoint":
                f"/api/v1/workflows/workflows/{workflow_id}/execute",
            "approval_id": approval_id,
            "scheduler_job_id": None,
            "message": "Already saved and manually runnable.",
        }

    try:
        persisted_row = _read_catalog_row(workflow_id)
    except WorkflowStoreUnreadable:
        persisted_row = None
    verified = _row_matches_deployment(
        persisted_row, workflow_id=workflow_id,
        definition_digest=stored_digest,
        tenant_id=scope["tenant_id"],
        workspace_id=scope["workspace_id"],
        operation_id=operation_id)
    if not verified:
        raise HTTPException(status_code=503, detail={
            "error": "deployment_write_unknown",
            "message": "the catalog write returned but its exact readback did "
                       "not verify. A write may have committed; reconcile "
                       "using the operation id instead of assuming rollback",
            "operation_id": operation_id,
            "possible_effect": True,
        })

    registered = False
    try:
        registered = register_compiled_workflow(_compiled_from_view(view))
    except Exception as exc:  # noqa: BLE001 — durable catalog is primary
        logger.warning("Generated workflow stored but not registered: %s", exc)

    if approval_id:
        try:
            consumed = _consume_deploy_approval(
                db, approval_id=approval_id, material=material)
        except Exception as exc:  # noqa: BLE001
            logger.error("Deployment stored but approval marker failed: %s", exc)
            return {
                "status": "committed_unverified",
                "workflow_id": workflow_id,
                "definition_digest": stored_digest,
                "approval_id": approval_id,
                "operation_id": operation_id,
                "possible_effect": True,
                "scheduler_job_id": None,
                "message": "The workflow was saved but the approval marker "
                           "did not verify. Reconcile before retry.",
            }
        if consumed.get("decision") not in ("consumed", "already_consumed"):
            return {
                "status": "committed_unverified",
                "workflow_id": workflow_id,
                "definition_digest": stored_digest,
                "approval_id": approval_id,
                "operation_id": operation_id,
                "possible_effect": True,
                "scheduler_job_id": None,
                "message": "The workflow was saved but the approval binding "
                           "could not be consumed exactly.",
            }
    else:
        try:
            _commit_authority_claim(db)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "Deployment stored but authority claim commit failed: %s", exc)
            return {
                "status": "committed_unverified",
                "workflow_id": workflow_id,
                "definition_digest": stored_digest,
                "approval_id": None,
                "operation_id": operation_id,
                "possible_effect": True,
                "scheduler_job_id": None,
                "message": "The catalog file was written but the authority "
                           "claim did not commit. Reconcile before retry; this "
                           "is a file effect, not a rollback.",
            }

    return {
        "status": "deployed",
        **deployment_controls(persisted_row),
        "workflow_id": workflow_id,
        "definition_digest": stored_digest,
        "execution_mode": view.get("execution_mode") or "one_off",
        "manual_run_endpoint":
            f"/api/v1/workflows/workflows/{workflow_id}/execute",
        "approval_id": approval_id,
        "operation_id": operation_id,
        "registered": bool(registered),
        "scheduler_job_id": None,
        "message": "Saved and manually runnable. No run or schedule was "
                   "started.",
    }


@router.post("/workflows/{workflow_id}/generated-event-binding")
def update_generated_event_binding(
    workflow_id: str,
    request: GeneratedEventBindingRequest,
    user: User = Depends(require_permission(Permission.WORKFLOW_MANAGE)),
    db: Session = Depends(get_db),
):
    from core.workflow_generated_event_binding import set_generated_event_binding

    return set_generated_event_binding(workflow_id, request, user, db)


def _commit_workflow_edit(
    workflow_id: str, baseline: Dict[str, Any], modified: Dict[str, Any],
) -> Dict[str, Any]:
    """Commit one edited row under the shared RMW, never a stale list.

    The row is re-read under the lock and compared to the exact snapshot the
    edit was based on. A concurrent writer therefore wins (the edit refuses)
    instead of the edit replacing the whole old catalog and dropping rows that
    were committed during an awaited model call.
    """
    def mutator(rows: List[Dict]):
        index = next(
            (i for i, row in enumerate(rows)
             if row.get('id') == workflow_id
             or row.get('workflow_id') == workflow_id), -1)
        if index < 0:
            return False, {"status": "missing"}
        current = rows[index]
        if current != baseline:
            return False, {"status": "stale"}
        if _is_canonical_generated_workflow(current):
            return False, {"status": "canonical"}
        if current.get(WORKSPACE_TABLE_BINDING_MARKER):
            _preserve_workspace_table_authority(modified, current)
        elif _workspace_table_triggers(modified):
            return False, {"status": "claim_conflict"}
        modified.pop("can_edit", None)
        rows[index] = modified
        return True, {"status": "committed"}

    try:
        return mutate_workflows(mutator)
    except WorkflowStoreUnreadable as exc:
        logger.error("Workflow edit refused unreadable catalog: %s", exc)
        return {"status": "unreadable"}
    except WorkflowStoreLockError as exc:
        logger.error("Workflow edit refused unavailable lock: %s", exc)
        return {"status": "locked"}


def _edit_refusal(response: WorkflowEditResponse, status: str) -> WorkflowEditResponse:
    messages = {
        "missing": "Workflow no longer exists; nothing was overwritten.",
        "stale": (
            "Workflow changed while it was being edited; nothing was "
            "overwritten. Reload and retry."),
        "canonical": (
            "Generated workflows keep their canonical design; this editor "
            "does not change execution. Nothing was overwritten."),
        "claim_conflict": (
            "A workspace table trigger cannot be added to an existing "
            "unscoped workflow; nothing was overwritten."),
        "unreadable": (
            "The workflow catalog is unreadable; nothing was overwritten."),
        "locked": (
            "The workflow catalog is locked; nothing was overwritten."),
    }
    return WorkflowEditResponse(
        success=False,
        message=messages.get(status, "Edit was not committed."),
        modified_workflow=None,
        changes=[],
    )


async def _legacy_rule_based_edit(
    workflow_id: str,
    request: WorkflowEditRequest,
    workflows: List[Dict],
    workflow: Dict[str, Any]
) -> WorkflowEditResponse:
    """
    Original rule-based parsing for natural language workflow editing.
    Used as fallback when AI parsing is not available or fails.

    Pure with respect to the shared catalog: it edits the supplied candidate
    only. The route commits exactly one row under the shared read-modify-write
    so a stale snapshot can never replace newer rows.
    """
    command = request.command.lower()
    changes = []

    # Add step pattern
    add_step_match = re.search(r'add (?:a |an )?(\w+) step', command)
    if add_step_match:
        service = add_step_match.group(1)
        # Generate new node ID
        new_node_id = f"node_{str(uuid.uuid4())[:8]}"
        new_node = {
            "id": new_node_id,
            "type": "action",
            "title": f"{service.capitalize()} Action",
            "description": f"Added via natural language command: {request.command}",
            "position": {"x": 100, "y": 100},  # Default position
            "config": {
                "service": service,
                "action": "default",
                "parameters": {}
            },
            "connections": []
        }
        workflow['nodes'].append(new_node)
        changes.append({
            "type": "add_step",
            "step_id": new_node_id,
            "service": service
        })
        # Caller commits exactly this row under the shared RMW.
        return WorkflowEditResponse(
            success=True,
            message=f"Added {service} step to workflow",
            modified_workflow=workflow,
            changes=changes
        )

    # Remove step pattern
    remove_step_match = re.search(r'remove step (\w+)', command)
    if remove_step_match:
        step_id = remove_step_match.group(1)
        # Find and remove node
        original_count = len(workflow['nodes'])
        workflow['nodes'] = [n for n in workflow['nodes'] if n['id'] != step_id]
        if len(workflow['nodes']) < original_count:
            # Also remove connections involving this node
            workflow['connections'] = [c for c in workflow['connections']
                                     if c['source'] != step_id and c['target'] != step_id]
            changes.append({
                "type": "remove_step",
                "step_id": step_id
            })
            return WorkflowEditResponse(
                success=True,
                message=f"Removed step {step_id} from workflow",
                modified_workflow=workflow,
                changes=changes
            )
        else:
            return WorkflowEditResponse(
                success=False,
                message=f"Step {step_id} not found in workflow",
                modified_workflow=None,
                changes=[]
            )

    # Update condition pattern
    update_condition_match = re.search(r'update condition (?:of )?connection (\w+) to (.+)', command)
    if update_condition_match:
        connection_id = update_condition_match.group(1)
        new_condition = update_condition_match.group(2)
        # Find connection
        for conn in workflow['connections']:
            if conn['id'] == connection_id:
                conn['condition'] = new_condition
                changes.append({
                    "type": "update_condition",
                    "connection_id": connection_id,
                    "new_condition": new_condition
                })
                return WorkflowEditResponse(
                    success=True,
                    message=f"Updated condition for connection {connection_id}",
                    modified_workflow=workflow,
                    changes=changes
                )
        return WorkflowEditResponse(
            success=False,
            message=f"Connection {connection_id} not found",
            modified_workflow=None,
            changes=[]
        )

    # If no pattern matched
    return WorkflowEditResponse(
        success=False,
        message="Could not understand the command. Supported commands: add step, remove step, update condition",
        modified_workflow=None,
        changes=[]
    )


@router.post("/workflows/{workflow_id}/edit", response_model=WorkflowEditResponse)
async def edit_workflow_natural_language(
    workflow_id: str,
    request: WorkflowEditRequest,
    user: User = Depends(require_permission(Permission.WORKFLOW_MANAGE))
):
    """
    Edit a workflow using natural language commands with AI-powered parsing.
    Enhanced with BYOK AI model integration for better understanding.

    Examples:
    - "add a slack step that sends message to #general when a new issue is created in GitHub"
    - "remove the email notification step from the workflow"
    - "update the condition on connection X to check if amount > 1000"
    - "add a delay of 5 minutes before sending the slack message"
    """
    try:
        workflows = load_workflows_strict()
    except WorkflowStoreUnreadable as exc:
        logger.error("Workflow edit refused unreadable catalog: %s", exc)
        return _edit_refusal(WorkflowEditResponse(
            success=False, message="", modified_workflow=None, changes=[]),
            "unreadable")
    workflow = next((w for w in workflows if w.get('id') == workflow_id or w.get('workflow_id') == workflow_id), None)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if not _is_visible_to_user(workflow, user):
        raise HTTPException(status_code=404, detail="Workflow not found")
    if _is_canonical_generated_workflow(workflow):
        return _edit_refusal(WorkflowEditResponse(
            success=False, message="", modified_workflow=None, changes=[]),
            "canonical")

    baseline = copy.deepcopy(workflow)
    candidate = copy.deepcopy(workflow)
    command = request.command
    changes = []

    def commit_or_refuse(modified_workflow, message, change_list=None):
        table_triggers = _workspace_table_triggers(modified_workflow)
        if (table_triggers
                and not baseline.get(WORKSPACE_TABLE_BINDING_MARKER)):
            raise _workspace_table_claim_conflict()
        _preserve_workspace_table_authority(modified_workflow, baseline)
        commit = _commit_workflow_edit(
            workflow_id, baseline, modified_workflow)
        if commit.get("status") != "committed":
            return _edit_refusal(WorkflowEditResponse(
                success=False, message="", modified_workflow=None,
                changes=[]), str(commit.get("status")))
        return WorkflowEditResponse(
            success=True,
            message=message,
            modified_workflow=modified_workflow,
            changes=change_list if change_list is not None else changes,
        )

    try:
        # Use AI-powered editor if available, otherwise fallback to rule-based
        if AI_EDITOR_AVAILABLE:
            editor = await get_workflow_editor()

            # Parse command with AI
            edit_plan = await editor.parse_workflow_edit_command(command, candidate)

            if edit_plan.confidence < 0.3:
                logger.warning(f"AI parsing low confidence: {edit_plan.confidence}. Command: {command}")
                # Fallback to rule-based parsing
                edit_plan = editor._rule_based_parse(command.lower(), candidate)

            # Apply edit plan
            modified_workflow = await editor.apply_edit_plan(edit_plan, candidate)

            # Convert operations to change log format
            for operation in edit_plan.operations:
                if operation.operation_type == "add_node":
                    changes.append({
                        "type": "add_step",
                        "step_id": operation.target_id or "unknown",
                        "service": operation.data.get("config", {}).get("service", "unknown") if operation.data else "unknown"
                    })
                elif operation.operation_type == "remove_node":
                    changes.append({
                        "type": "remove_step",
                        "step_id": operation.target_id or "unknown"
                    })
                elif operation.operation_type == "update_condition":
                    changes.append({
                        "type": "update_condition",
                        "connection_id": operation.target_id or "unknown",
                        "new_condition": operation.data.get("condition") if operation.data else "unknown"
                    })
                elif operation.operation_type == "add_connection":
                    changes.append({
                        "type": "add_connection",
                        "connection_id": operation.target_id or "unknown",
                        "source": operation.data.get("source") if operation.data else "unknown",
                        "target": operation.data.get("target") if operation.data else "unknown"
                    })
                elif operation.operation_type == "remove_connection":
                    changes.append({
                        "type": "remove_connection",
                        "connection_id": operation.target_id or "unknown"
                    })
                elif operation.operation_type == "update_node":
                    changes.append({
                        "type": "update_node",
                        "node_id": operation.target_id or "unknown"
                    })

            # Build success message
            if edit_plan.reasoning:
                message = f"Workflow edited successfully. AI reasoning: {edit_plan.reasoning}"
            else:
                message = f"Workflow edited successfully. Confidence: {edit_plan.confidence:.2f}"

            return commit_or_refuse(modified_workflow, message)
        else:
            # Fallback to original rule-based parsing if AI editor not available
            logger.warning("AI editor not available, using rule-based parsing")
            result = await _legacy_rule_based_edit(
                workflow_id, request, workflows, candidate)
            if result.success and result.modified_workflow is not None:
                return commit_or_refuse(
                    result.modified_workflow, result.message,
                    change_list=result.changes)
            return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error editing workflow with AI: {e}")
        # Fallback to rule-based parsing on error
        try:
            result = await _legacy_rule_based_edit(
                workflow_id, request, workflows, candidate)
            if result.success and result.modified_workflow is not None:
                return commit_or_refuse(
                    result.modified_workflow, result.message,
                    change_list=result.changes)
            return result
        except HTTPException:
            raise
        except Exception as fallback_error:
            logger.error(f"Fallback parsing also failed: {fallback_error}")
            return WorkflowEditResponse(
                success=False,
                message="Could not understand the command.",
                modified_workflow=None,
                changes=[]
            )

class ExecutionResult(BaseModel):
    execution_id: str
    workflow_id: str
    status: str
    started_at: str
    completed_at: Optional[str] = None
    results: List[Dict[str, Any]] = []
    errors: List[str] = []

# R67 route-shadowing fix: this static path MUST be registered before
# /workflows/{workflow_id}/execute — otherwise "conductor" is captured as a
# workflow_id and the route is unreachable (404 "Workflow not found").
@router.post("/workflows/conductor/execute")
async def execute_with_conductor(
    steps: List[Dict[str, Any]] = Body(...),
    start_step: str = Body(""),
    strategy: str = Body("sequential"),
    context: Optional[Dict[str, Any]] = Body(None),
    user: User = Depends(require_permission(Permission.WORKFLOW_RUN))
):
    """Execute a workflow using the Phase 5 Conductor Agent.

    Supports 5 execution strategies: SEQUENTIAL, PARALLEL, HYBRID, ADAPTIVE,
    ROLLBACK_SAFE. The Conductor wraps the live WorkflowEngine step executor,
    adding strategy-aware dispatch (parallel, adaptive selection) and rollback
    on failure (ROLLBACK_SAFE).
    """
    from core.orchestration.conductor_agent import (
        get_conductor_agent, ExecutionStrategy, WorkflowStep,
    )

    try:
        # R67: enum values are lowercase — upper() could never match, so the
        # conductor route 422'd on every request even with a valid strategy.
        strategy_enum = ExecutionStrategy(strategy.lower())
    except ValueError:
        valid = [s.value for s in ExecutionStrategy]
        raise HTTPException(
            status_code=422,
            detail=f"Invalid strategy '{strategy}'. Must be one of: {valid}",
        )

    # R67: the conductor executes raw caller-supplied steps through the live
    # engine — gate critical MCP steps exactly like workflow execution.
    await require_workflow_executor(user, steps)

    conductor = get_conductor_agent()

    # Inject the real WorkflowEngine step executor so the Conductor runs
    # actual AI/webhook/tool steps instead of the mock stub.
    try:
        from core.workflow_engine import get_workflow_engine
        engine = get_workflow_engine()
        conductor.set_step_executor(engine._execute_step)
    except Exception:
        pass  # Falls back to mock executor if engine isn't available

    # Build WorkflowStep objects from the raw step dicts. Map common field
    # names (id → step_id) and default step_type to AGENT.
    from core.orchestration.conductor_agent import StepType
    wf_steps = []
    for s in steps:
        step_kwargs = {k: v for k, v in s.items() if k in {
            "step_id", "name", "description", "agent_id", "capability",
            "parameters", "depends_on", "next_steps", "condition",
            "parallel_group", "is_parallel_root",
        }}
        if "step_id" not in step_kwargs and "id" in s:
            step_kwargs["step_id"] = s["id"]
        step_kwargs.setdefault("step_type", StepType.AGENT)
        wf_steps.append(WorkflowStep(**step_kwargs))

    # The route accepts a plain JSON object, but the conductor works on a
    # WorkflowExecutionContext. Passing the dict through (the old behavior)
    # reached `context.started_at = ...` inside execute_workflow and 500'd every
    # conductor call that supplied context — the documented `context` field was
    # therefore unusable. Build the real execution context and keep the caller's
    # object as input/shared data.
    from core.orchestration.conductor_agent import WorkflowExecutionContext

    exec_context = WorkflowExecutionContext(
        tenant_id=getattr(user, "tenant_id", None) or "default",
        user_id=str(getattr(user, "id", "") or ""),
        workspace_id=getattr(user, "workspace_id", None) or "default",
        input_data=dict(context or {}),
        shared_context=dict(context or {}),
    )

    result = await conductor.execute_workflow(
        steps=wf_steps,
        start_step=start_step,
        context=exec_context,
        strategy=strategy_enum,
    )

    return {
        "execution_id": getattr(result, "execution_id", ""),
        "status": getattr(result, "status", "unknown"),
        "completed_steps": getattr(result, "completed_steps", 0),
        "failed_steps": getattr(result, "failed_steps", 0),
        "results": getattr(result, "step_results", []),
        "strategy_used": strategy_enum.value,
    }

async def _execute_generated_workflow(
    workflow: Dict[str, Any], *, workflow_id: str,
    input_data: Optional[Dict[str, Any]], user: User, db: Session,
    background_tasks: BackgroundTasks,
) -> "ExecutionResult":
    """Run one generated design through the canonical compiled engine.

    The JSON row is only a reference. The scoped SQL blueprint is reloaded,
    its exact compiler digest is recomputed, it is re-registered through the
    existing blueprint consumer (so a fresh process can run it), and the real
    orchestrator dispatches the supported handler. HITL checkpoints inside the
    compiled definition remain mandatory.
    """
    from core.workflow_blueprint_service import (
        load_blueprint, project_qualified_classifier_graph, register_compiled_workflow,
    )

    scope = _caller_scope(user)
    deployment = workflow.get("deployment") or {}
    view = load_blueprint(
        db,
        workflow_id=workflow_id,
        tenant_id=scope["tenant_id"],
        workspace_id=scope["workspace_id"],
    )
    if view is None:
        raise HTTPException(status_code=404, detail={
            "error": "workflow_not_found",
            "message": "workflow not found",
        })

    stored_digest = str(view.get("definition_digest") or "")
    recomputed_digest = _recompute_definition_digest(view)
    if (not stored_digest
            or recomputed_digest != stored_digest
            or str(deployment.get("definition_digest")) != stored_digest):
        raise HTTPException(status_code=409, detail={
            "error": "definition_changed",
            "message": "the deployed reference no longer matches the "
                       "canonical blueprint; re-deploy after review",
        })

    if not view.get("execution_ready", True):
        raise HTTPException(status_code=422, detail={
            "error": "execution_blocked",
            "message": "the blueprint is not executable",
            "blockers": list(view.get("execution_blockers") or []),
        })

    # Same critical-action gate, now over the canonical compiled steps.
    await require_workflow_executor(user, list(view.get("steps") or []))

    try:
        graph = project_qualified_classifier_graph(view)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={
            "error": "malformed_generated_entry",
            "message": "The generated classifier definition is malformed.",
        }) from exc
    if graph is not None:
        message = (input_data or {}).get("message")
        if not isinstance(message, str) or not message.strip():
            raise HTTPException(status_code=422, detail={
                "error": "message_required",
                "message": "Enter a non-empty message to classify.",
            })
        from core.workflow_engine import get_workflow_engine

        execution_id = await get_workflow_engine().start_workflow(
            graph, input_data, background_tasks, scope=scope)
        return ExecutionResult(
            execution_id=execution_id, workflow_id=workflow_id, status="running",
            started_at=datetime.now().isoformat(), completed_at=None,
            results=[], errors=[],
        )

    registered = register_compiled_workflow(_compiled_from_view(view))
    if not registered:
        raise HTTPException(status_code=503, detail={
            "error": "canonical_registration_unavailable",
            "message": "the canonical blueprint could not be registered for "
                       "manual execution; nothing was run",
        })

    from advanced_workflow_orchestrator import get_orchestrator

    context = await get_orchestrator().execute_workflow(
        workflow_id,
        input_data or {},
        execution_context={
            "tenant_id": scope["tenant_id"],
            "workspace_id": scope["workspace_id"],
            "user_id": scope["user_id"],
        },
    )
    status = getattr(context, "status", None)
    status_value = str(getattr(status, "value", status) or "unknown")
    raw_results = getattr(context, "results", {}) or {}
    results: List[Dict[str, Any]] = []
    for step_id, value in raw_results.items():
        if isinstance(value, dict):
            results.append({"step_id": step_id, **value})
        else:
            results.append({"step_id": step_id, "result": value})
    started = getattr(context, "started_at", None)
    completed = getattr(context, "completed_at", None)
    error_message = getattr(context, "error_message", None)
    return ExecutionResult(
        execution_id=str(getattr(context, "workflow_id", "") or ""),
        workflow_id=workflow_id,
        status=status_value,
        started_at=started.isoformat() if started else datetime.now().isoformat(),
        completed_at=completed.isoformat() if completed else None,
        results=results,
        errors=[str(error_message)] if error_message else [],
    )


@router.post("/workflows/{workflow_id}/execute", response_model=ExecutionResult)
async def execute_workflow(
    workflow_id: str, 
    background_tasks: BackgroundTasks,
    input_data: Optional[Dict[str, Any]] = None,
    user: User = Depends(require_permission(Permission.WORKFLOW_RUN)),
    db: Session = Depends(get_db),
):
    """Execute a workflow by ID"""
    from core.workflow_engine import get_workflow_engine

    # Load workflow; generated rows are scope-checked before use.
    workflow = _find_visible_workflow(workflow_id, user)
    if not workflow:
        # UI templates (DB WorkflowTemplate) execute through this endpoint;
        # resolve them on the fly so "Use Template → Execute" works end to end.
        # Pass the request principal and session so the resolver applies the
        # same own-or-public visibility policy as the template listing.
        workflow = _load_template_definition(workflow_id, user, db)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")

    if _is_canonical_generated_workflow(workflow):
        return await _execute_generated_workflow(
            workflow, workflow_id=workflow_id, input_data=input_data,
            user=user, db=db, background_tasks=background_tasks)

    # R81: reject cyclic graphs at execution time (read-path linearization
    # falls back to insertion order, so cycles used to execute anyway).
    _validate_workflow_dag(workflow)
    _validate_required_action_inputs(workflow)

    # R67: critical MCP steps (terminal, browser, messaging) execute local
    # machine actions — the same tool set agent governance gates. Members
    # may run ordinary workflows only. Node-based definitions have no
    # top-level `steps`, so resolve them (nodes → steps) before gating —
    # otherwise critical actions bypass the gate.
    await require_workflow_executor(user, _resolve_workflow_steps(workflow))

    # Truthful admission for catalog templates: the canonical engine dispatches
    # strictly by service/action. Refuse unsupported/missing bindings BEFORE
    # creating a durable execution row, instead of persisting a FAILED run at
    # the first step the catalog cannot resolve.
    if workflow.get("_template_catalog"):
        from core.workflow_template_preflight import (
            blockers_detail,
            preflight_template_steps,
        )

        blockers = preflight_template_steps(
            _resolve_workflow_steps(workflow),
            target="workflow_engine",
        )
        if blockers:
            raise HTTPException(
                status_code=422, detail=blockers_detail(blockers))

    # Create execution record
    started_at = datetime.now().isoformat()
    
    try:
        # Initialize engine
        engine = get_workflow_engine()
        
        # Execute workflow (starts in background). Freeze the authenticated
        # caller's scope into the durable execution so a governance-created
        # approval lands in the reviewer's real queue and survives a resume.
        execution_id = await engine.start_workflow(
            workflow,
            input_data or {},
            background_tasks,
            scope=resolve_execution_scope(user),
            # Only this authorized normal graph POST opts into the compact
            # manual branch receipt. Generated/compiled, event, scheduled and
            # legacy resume paths call the engine without this keyword.
            manual_branch_proof=bool(workflow.get("nodes")),
        )
        
        return ExecutionResult(
            execution_id=execution_id,
            workflow_id=workflow_id,
            status="running",
            started_at=started_at,
            completed_at=None,
            results=[],
            errors=[]
        )
    except Exception as e:
        logger.error(f"Workflow execution failed: {e}")
        # BUG-126: Previously returned HTTP 200 with a phantom execution_id
        # that was never persisted → frontend showed "Started" + spun forever.
        # Now returns a proper error response. (HTTPException is module-level;
        # a local `from fastapi import HTTPException` here would shadow it for
        # the whole function and make the 404 raises above UnboundLocalError.)
        raise HTTPException(status_code=500, detail="Workflow execution failed")

@router.post("/workflows/{execution_id}/resume")
async def resume_workflow(
    execution_id: str, 
    input_data: Dict[str, Any] = Body(...),
    user: User = Depends(require_permission(Permission.WORKFLOW_RUN))
):
    """Resume a paused workflow execution"""
    from core.execution_state_manager import get_state_manager
    from core.workflow_engine import get_workflow_engine
    from advanced_workflow_orchestrator import get_orchestrator

    engine = get_workflow_engine()
    state_manager = get_state_manager()

    # Get current state to find workflow definition
    state = await state_manager.get_execution_state(execution_id)
    if not state:
        # The durable engine has no record of this execution — fall back to the
        # advanced orchestrator (workflow UI path). It owns executions whose
        # steps are waiting for human approval.
        orchestrator = get_orchestrator()
        context = orchestrator.active_contexts.get(execution_id)
        if context is None:
            raise HTTPException(status_code=404, detail="Execution not found")

        results = getattr(context, "results", {}) or {}
        approvable = next(
            (step_id for step_id, st in results.items()
             if isinstance(st, dict) and st.get("status") == "waiting_approval"),
            None,
        )
        if approvable is None:
            raise HTTPException(
                status_code=400,
                detail="Execution has no step waiting for approval",
            )
        await orchestrator.resume_workflow(execution_id, approvable)
        return {"status": "resumed", "execution_id": execution_id}

    # Load workflow definition
    # In a real app, we might store the definition snapshot with the execution
    # For now, load current definition
    workflows = load_workflows()
    workflow = next((w for w in workflows if w.get('id') == state['workflow_id'] or w.get('workflow_id') == state['workflow_id']), None)
    
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow definition not found")

    # R67: resuming re-executes the remaining steps — same critical-tool gate.
    # Node-based definitions: resolve nodes → steps before gating.
    await require_workflow_executor(user, _resolve_workflow_steps(workflow))

    success = await engine.resume_workflow(execution_id, workflow, input_data)
    
    if not success:
        raise HTTPException(status_code=400, detail="Failed to resume workflow")
        
    return {"status": "resumed", "execution_id": execution_id}



def _safe_json(text) -> Any:
    """Parse a Text-JSON column, tolerating null/invalid values."""
    if not text:
        return {}
    try:
        return json.loads(text)
    except Exception:
        return {}


def _event_recovery_reconciliation_projection(row) -> Dict[str, Any]:
    """Project only the public reconciliation hint for uncertain failed events.

    The raw ``_atom_event_recovery`` marker is internal state and is never
    copied into a response. Malformed or incomplete markers omit the field.
    """
    if not str(getattr(row, "execution_id", "") or "").startswith("evt_"):
        return {}
    if str(getattr(row, "status", "") or "").strip().lower() != "failed":
        return {}
    raw_context = getattr(row, "context", None)
    context = raw_context if isinstance(raw_context, dict) else _safe_json(raw_context)
    if not isinstance(context, dict):
        return {}
    recovery = context.get("_atom_event_recovery")
    if not isinstance(recovery, dict):
        return {}
    if (
        recovery.get("event") is True
        and recovery.get("crashed") is True
        and recovery.get("requires_reconciliation") is True
        and recovery.get("action_outcome_uncertain") is True
        and recovery.get("action_outcome_status") == "action-outcome-uncertain"
    ):
        return {"requires_reconciliation": True}
    return {}


def _manual_graph_receipt_context(row) -> Optional[Dict[str, Any]]:
    if str(row.execution_id or "").startswith("evt_"):
        return None
    if str(row.status or "").lower() not in {"completed", "partial"}:
        return None
    context = _safe_json(row.context)
    if not isinstance(context, dict):
        return None
    graph = context.get("_atom_manual_graph")
    variables = context.get("variables")
    if isinstance(variables, dict) and (
        variables.get("_workflow_definition_id")
        or variables.get("_workflow_definition_digest")
    ):
        return None
    if (
        isinstance(graph, dict)
        and graph.get("execution_id") == row.execution_id
        and graph.get("workflow_id") == row.workflow_id
        and row.completed_at is not None
    ):
        return context
    return None


def _db_execution_row_to_dict(row) -> Dict[str, Any]:
    """Map a DB WorkflowExecution row to the legacy AutomationEngine shape."""
    steps = _safe_json(getattr(row, "steps", None))
    actions_executed = []
    if isinstance(steps, dict):
        for step_key, step in steps.items():
            if not isinstance(step, dict):
                continue
            status = step.get("status")
            if isinstance(status, str) and status.lower() == "completed":
                actions_executed.append(step_key)

    duration_ms = 0.0
    if row.created_at is not None and row.completed_at is not None:
        try:
            duration_ms = max(
                0.0, (row.completed_at - row.created_at).total_seconds() * 1000.0
            )
        except (TypeError, OverflowError):
            duration_ms = 0.0

    return {
        "execution_id": row.execution_id,
        "workflow_id": row.workflow_id,
        "trigger_data": _safe_json(row.input_data),
        "start_time": row.created_at.isoformat() if row.created_at else None,
        "end_time": row.completed_at.isoformat() if row.completed_at else None,
        "status": (row.status or "unknown").lower(),
        "actions_executed": actions_executed,
        "errors": [row.error] if row.error else [],
        "results": _safe_json(row.outputs),
        "duration_ms": duration_ms,
        **({"receipt_kind": "manual_graph"} if _manual_graph_receipt_context(row) else {}),
        **_event_recovery_reconciliation_projection(row),
    }


def _orchestrator_execution_to_dict(execution_id: str, context) -> Dict[str, Any]:
    """Map an advanced-orchestrator context to the legacy shape."""
    results = getattr(context, "results", {}) or {}
    waiting = any(
        isinstance(st, dict) and st.get("status") == "waiting_approval"
        for st in results.values()
    )
    return {
        "execution_id": execution_id,
        "workflow_id": getattr(context, "workflow_id", ""),
        "trigger_data": getattr(context, "input_data", {}) or {},
        "start_time": None,
        "end_time": None,
        "status": "waiting" if waiting else "running",
        "actions_executed": [],
        "errors": [],
        "results": results,
        "duration_ms": 0.0,
    }


@router.get("/workflows/{workflow_id}/executions", response_model=List[Dict[str, Any]])
async def get_workflow_executions(
    workflow_id: str,
    user: User = Depends(require_permission(Permission.WORKFLOW_VIEW))
):
    """Get execution history for a workflow in the caller's scope."""
    from core.models import WorkflowExecution as WorkflowExecutionRow

    rows = []
    try:
        db = next(get_db())
        try:
            rows = db.query(WorkflowExecutionRow).filter(
                WorkflowExecutionRow.workflow_id == workflow_id
            ).all()
        finally:
            db.close()
    except Exception:
        logger.exception("Failed to read persisted execution history")

    if not _authorize_workflow_history(user, workflow_id, rows):
        raise HTTPException(status_code=404, detail="Workflow not found")

    from ai.automation_engine import AutomationEngine
    engine = AutomationEngine()
    executions = [e.to_dict() for e in engine.get_execution_history(workflow_id)]

    # Durable-engine fallback: merge DB rows already loaded for the scope
    # check, deduping against the legacy AutomationEngine executions.
    seen = {e["execution_id"] for e in executions}
    for row in rows:
        if row.execution_id in seen:
            continue
        executions.append(_db_execution_row_to_dict(row))
        seen.add(row.execution_id)

    return executions

@router.get("/workflows/executions/{execution_id}", response_model=Dict[str, Any])
async def get_execution_details(
    execution_id: str,
    user: User = Depends(require_permission(Permission.WORKFLOW_VIEW))
):
    """Get details of a specific execution in the caller's authorized scope."""
    from core.models import WorkflowExecution as WorkflowExecutionRow

    # Resolve the durable row first: cache/orchestrator fallbacks must not
    # bypass the generated workflow's authoritative scope.
    row = None
    try:
        db = next(get_db())
        try:
            row = db.query(WorkflowExecutionRow).filter(
                WorkflowExecutionRow.execution_id == execution_id
            ).first()
        finally:
            db.close()
    except Exception:
        logger.exception("Failed to read persisted execution details")
    if row is not None:
        if not _authorize_execution_row(user, row):
            raise HTTPException(status_code=404, detail="Execution not found")
        return _db_execution_row_to_dict(row)

    # Orchestrator fallback (workflow UI path).
    from advanced_workflow_orchestrator import get_orchestrator
    context = get_orchestrator().active_contexts.get(execution_id)
    if context is not None:
        variables = getattr(context, "variables", {}) or {}
        definition_id = str(
            variables.get("_workflow_definition_id")
            or getattr(context, "workflow_id", "") or "")
        if not definition_id or not _authorize_runtime_scope(
                user, definition_id, variables):
            raise HTTPException(status_code=404, detail="Execution not found")
        return _orchestrator_execution_to_dict(execution_id, context)

    # Legacy in-memory engine. An unknown/absent workflow identity fails
    # closed rather than exposing an unscoped cache entry.
    from ai.automation_engine import AutomationEngine
    engine = AutomationEngine()
    if execution_id in engine.executions:
        data = engine.executions[execution_id].to_dict()
        workflow_id = str(data.get("workflow_id") or "")
        if not workflow_id or not _authorize_generated_read(user, workflow_id):
            raise HTTPException(status_code=404, detail="Execution not found")
        return data

    raise HTTPException(status_code=404, detail="Execution not found")


def _export_token(value: Any, fallback: str) -> str:
    token = re.sub(r"[^A-Za-z0-9_-]+", "-", str(value or "")).strip("-")
    return (token[:48] or fallback)


_EXPORT_SECRET_KEY_HINTS = (
    "password", "passwd", "secret", "token", "api_key", "apikey",
    "authorization", "credential", "private_key", "access_key",
)
_EXPORT_TOKEN_VALUE = re.compile(
    r"(?i)(?:sk-[a-z0-9]{8,}|ghp_[a-z0-9]{8,}|akia[0-9a-z]{12,}|"
    r"xox[baprs]-[a-z0-9-]{8,}|bearer\s+[a-z0-9._-]{8,})")
_EXPORT_LOCAL_PATH = re.compile(
    r"^(?:/(?:Users|home|private|tmp|var|opt|mnt|srv)/|"
    r"[A-Za-z]:\\|file://)")


def _export_sensitive_fields(value: Any, path: str = "results") -> List[str]:
    """Return field paths containing credential-shaped material or local paths."""
    found: List[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            name = str(key)
            child = f"{path}.{name}"
            lowered = name.lower()
            if any(hint in lowered for hint in _EXPORT_SECRET_KEY_HINTS):
                found.append(child)
                continue
            found.extend(_export_sensitive_fields(item, child))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_export_sensitive_fields(item, f"{path}[{index}]"))
    elif isinstance(value, str):
        if _EXPORT_TOKEN_VALUE.search(value) or _EXPORT_LOCAL_PATH.match(value):
            found.append(path)
    return found


def _export_completion_contract(
    db: Session, row: Any,
) -> Dict[str, Any]:
    """Validate the execution against its canonical compiled definition.

    Completion is not trusted from the row's top-level status. The persisted
    compiled step list is the authority for required coverage; history and
    outputs must be well-formed, unique, known and mutually consistent.
    """
    from advanced_workflow_orchestrator import WorkflowStatus
    from core.models import Workflow

    workflow = db.query(Workflow).filter(
        Workflow.id == str(row.workflow_id)).first()
    if workflow is None:
        raise HTTPException(status_code=409, detail={
            "error": "execution_definition_unavailable",
            "message": "the canonical workflow definition is unavailable; no "
                       "completion document is offered",
        })
    configuration = workflow.configuration
    raw_steps = configuration.get("steps") if isinstance(
        configuration, dict) else None
    if not isinstance(raw_steps, list) or not raw_steps:
        raise HTTPException(status_code=409, detail={
            "error": "execution_definition_malformed",
            "message": "the canonical definition has no step contract",
        })

    # Bind the export to the definition revision that actually executed.
    # The orchestrator freezes its registered definition id/digest into
    # context.variables; the authoritative Workflow row must match that exact
    # revision. Never relabel a different current definition as the original.
    context = _safe_json(row.context)
    if not isinstance(context, dict):
        raise HTTPException(status_code=409, detail={
            "error": "execution_history_missing",
            "message": "the execution has no readable persisted context",
        })
    variables = context.get("variables")
    if not isinstance(variables, dict):
        variables = {}
    executed_id = str(variables.get("_workflow_definition_id") or "").strip()
    executed_digest = str(
        variables.get("_workflow_definition_digest") or "").strip()
    if not executed_id or not executed_digest:
        raise HTTPException(status_code=409, detail={
            "error": "execution_definition_binding_missing",
            "message": "the durable execution did not persist its executed "
                       "definition identity/digest; export is refused",
        })
    if executed_id != str(row.workflow_id):
        raise HTTPException(status_code=409, detail={
            "error": "execution_definition_binding_mismatch",
            "message": "the executed definition identity does not match the "
                       "durable execution's workflow identity",
        })
    authoritative_digest = str(
        configuration.get("definition_digest") or "").strip()
    if not authoritative_digest:
        raise HTTPException(status_code=409, detail={
            "error": "execution_definition_binding_missing",
            "message": "the authoritative workflow definition has no digest; "
                       "export is refused",
        })
    digest_view = dict(configuration)
    digest_view["description"] = workflow.description or ""
    digest_view["architecture_name"] = (
        configuration.get("architecture_name") or workflow.name)
    recomputed_digest = _recompute_definition_digest(digest_view)
    if recomputed_digest != authoritative_digest:
        raise HTTPException(status_code=409, detail={
            "error": "execution_definition_binding_mismatch",
            "message": "the authoritative workflow configuration does not "
                       "match its own definition digest; export is refused",
        })
    if executed_digest != authoritative_digest:
        raise HTTPException(status_code=409, detail={
            "error": "execution_definition_binding_mismatch",
            "message": "the authoritative definition revision differs from the "
                       "revision that actually executed; export is refused",
        })

    expected: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    optional: set = set()
    for raw in raw_steps:
        if not isinstance(raw, dict):
            raise HTTPException(status_code=409, detail={
                "error": "execution_definition_malformed",
                "message": "the canonical definition contains a malformed step",
            })
        step_id = str(raw.get("step_id") or "").strip()
        if not step_id or step_id in expected:
            raise HTTPException(status_code=409, detail={
                "error": "execution_definition_malformed",
                "message": "the canonical definition has a missing or duplicate "
                           "step identity",
            })
        expected[step_id] = raw
        order.append(step_id)
        if bool((raw.get("parameters") or {}).get("optional")):
            optional.add(step_id)

    allowed_execution = {WorkflowStatus.COMPLETED.value}
    allowed_steps = {"completed", "success"}
    if str(row.status or "").lower() not in allowed_execution:
        raise HTTPException(status_code=409, detail={
            "error": "execution_not_completed",
            "status": str(row.status or "unknown"),
            "message": "only a completed execution has a downloadable result",
        })
    if row.error:
        raise HTTPException(status_code=409, detail={
            "error": "execution_has_error",
            "message": "the execution recorded an error; no success document "
                       "is available",
        })

    history = context.get("execution_history") if isinstance(
        context, dict) else None
    if not isinstance(history, list) or not history:
        raise HTTPException(status_code=409, detail={
            "error": "execution_history_missing",
            "message": "the execution has no complete step history",
        })
    by_step: Dict[str, Any] = {}
    unknowns = []
    for entry in history:
        if not isinstance(entry, dict):
            raise HTTPException(status_code=409, detail={
                "error": "execution_history_malformed",
                "message": "a step history entry has no identity",
            })
        step_id = str(entry.get("step_id") or entry.get("step") or "").strip()
        if not step_id:
            raise HTTPException(status_code=409, detail={
                "error": "execution_history_malformed",
                "message": "a step history entry has no step identity",
            })
        if step_id in by_step:
            raise HTTPException(status_code=409, detail={
                "error": "execution_history_contradictory",
                "message": "a step appears more than once in the history",
                "step_id": step_id,
            })
        if step_id not in expected:
            unknowns.append(step_id)
            continue
        step_status = str(entry.get("status") or "").strip().lower()
        if not step_status:
            raise HTTPException(status_code=409, detail={
                "error": "execution_history_malformed",
                "message": "a step has no status",
                "step_id": step_id,
            })
        if step_status not in allowed_steps:
            if step_status == "skipped" and step_id in optional:
                pass
            else:
                raise HTTPException(status_code=409, detail={
                    "error": "execution_not_completed",
                    "step_id": step_id,
                    "step_status": step_status,
                    "message": "the execution contains a non-successful step",
                })
        by_step[step_id] = {
            "step_id": step_id,
            "step_type": expected[step_id].get("step_type"),
            "status": step_status,
            "error": (str(entry.get("error"))[:500]
                      if entry.get("error") else None),
        }
    if unknowns:
        raise HTTPException(status_code=409, detail={
            "error": "execution_history_unknown_step",
            "message": "the execution history contains steps outside the "
                       "canonical definition",
            "step_ids": sorted(unknowns),
        })
    missing = [
        step_id for step_id in order
        if step_id not in by_step and step_id not in optional
    ]
    if missing:
        raise HTTPException(status_code=409, detail={
            "error": "execution_partial",
            "message": "the execution history does not cover every required "
                       "canonical step",
            "missing_step_ids": missing,
        })

    try:
        outputs = json.loads(row.outputs or "{}")
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail={
            "error": "execution_output_unreadable",
            "message": "the persisted output is unreadable",
        }) from exc
    if not isinstance(outputs, dict) or not outputs:
        raise HTTPException(status_code=409, detail={
            "error": "execution_has_no_output",
            "message": "the completed execution has no final business output",
        })
    unknown_outputs = sorted(set(outputs) - set(expected))
    if unknown_outputs:
        raise HTTPException(status_code=409, detail={
            "error": "execution_output_unknown_step",
            "message": "the final output contains steps outside the canonical "
                       "definition",
            "step_ids": unknown_outputs,
        })
    for step_id in order:
        if step_id not in by_step:
            if step_id in optional:
                continue
            raise HTTPException(status_code=409, detail={
                "error": "execution_output_partial",
                "message": "a required canonical step has no final output",
                "step_id": step_id,
            })
        if step_id not in outputs:
            if by_step[step_id]["status"] == "skipped":
                continue
            raise HTTPException(status_code=409, detail={
                "error": "execution_output_partial",
                "message": "a completed step has no final output",
                "step_id": step_id,
            })
        value = outputs[step_id]
        if not isinstance(value, dict):
            raise HTTPException(status_code=409, detail={
                "error": "execution_output_contradictory",
                "message": "a step output is not a result object",
                "step_id": step_id,
            })
        output_status = str(value.get("status") or "").strip().lower()
        if output_status not in allowed_steps:
            if output_status == "skipped" and step_id in optional:
                continue
            raise HTTPException(status_code=409, detail={
                "error": "execution_output_contradictory",
                "message": "a step output status is not a known success state",
                "step_id": step_id,
                "step_status": output_status or "missing",
            })
        if output_status != by_step[step_id]["status"]:
            raise HTTPException(status_code=409, detail={
                "error": "execution_output_contradictory",
                "message": "a step history status and final output disagree",
                "step_id": step_id,
            })

    sensitive = _export_sensitive_fields(outputs)
    if sensitive:
        raise HTTPException(status_code=409, detail={
            "error": "execution_output_sensitive",
            "message": "the output contains credential-shaped fields or local "
                       "paths; export is refused rather than silently "
                       "rewriting business values",
            "fields": sorted(set(sensitive)),
        })
    return {
        "workflow": workflow,
        "configuration": configuration,
        "outputs": outputs,
        "steps": [by_step[step_id] for step_id in order if step_id in by_step],
        "definition_steps": order,
        "executed_definition_id": executed_id,
        "executed_definition_digest": executed_digest,
        "authoritative_definition_digest": authoritative_digest,
    }


_EVENT_ADMISSION_CONTEXT_KEY = "_atom_event_admission"
_EVENT_STEP_COMPLETED = "COMPLETED"
_EVENT_TRIGGER_METHOD = "durable_event_admission"
_EVENT_CONNECTOR_METHOD = "service_registry"
_EVENT_PROVIDER_BOOLEAN_KEYS = ("provider_accepted", "effect_uncertain")
_EVENT_BRANCH_CONTEXT_KEY = "_atom_branch_decisions"
_EVENT_BRANCH_OUTCOMES = frozenset({"matched", "not_matched", "unavailable"})

# Manual graph context contract for the exporter (no manual export handling is
# added here yet): ``context._atom_manual_graph`` exists only on ordinary
# manual graph runs that opted in after authorization and holds
# {execution_id, workflow_id, definition_digest, nodes: [node_id],
# edges: [{ordinal, id, source, target, conditional}]} only — never conditions,
# inputs or parameters. A proved branch adds a separate
# ``context._atom_manual_branch_decisions`` list of {ordinal, outcome} entries.
# Missing keys mean the run is legacy/event/compiled or branch proof was
# unavailable, so an exporter must not infer a manual branch receipt.


def _event_refusal(error: str, message: str, **detail: Any) -> None:
    raise HTTPException(status_code=409, detail={
        "error": error,
        "message": message,
        **detail,
    })


def _event_json(value: Any) -> Any:
    """Parse a durable JSON column without changing decoded values."""
    if isinstance(value, str):
        return _safe_json(value)
    return value if value is not None else {}


def _event_admission_from_context(context: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(context, dict):
        return None
    admission = context.get(_EVENT_ADMISSION_CONTEXT_KEY)
    return admission if isinstance(admission, dict) else None


def _event_provider_outcomes(
        steps: Dict[str, Any], node_by_id: Dict[str, Dict[str, Any]],
) -> Dict[str, Dict[str, bool]]:
    """Return immediate typed booleans keyed by their exact connector step."""
    outcomes: Dict[str, Dict[str, bool]] = {}
    for step_id, entry in steps.items():
        envelope = entry.get("output") if isinstance(entry, dict) else None
        if (not isinstance(envelope, dict)
                or envelope.get("execution_method") != _EVENT_CONNECTOR_METHOD):
            continue
        config = node_by_id[step_id].get("config")
        config = config if isinstance(config, dict) else {}
        if (str(envelope.get("service") or "").strip()
                != str(config.get("service") or "").strip()
                or str(envelope.get("action") or "").strip()
                != str(config.get("action") or "").strip()):
            _event_refusal(
                "event_step_mismatch",
                "a connector receipt does not match the frozen snapshot step",
                step_id=step_id,
            )
        result = envelope.get("result")
        if isinstance(result, dict):
            step_outcomes = {
                key: result[key]
                for key in _EVENT_PROVIDER_BOOLEAN_KEYS
                if isinstance(result.get(key), bool)
            }
            if step_outcomes:
                outcomes[step_id] = step_outcomes
    return outcomes


def _event_branch_decisions(
    context: Dict[str, Any],
    connections: List[Any],
    node_by_id: Dict[str, Dict[str, Any]],
    raw_steps: Dict[str, Any],
    root_id: str,
) -> List[Dict[str, Any]]:
    """Resolve persisted branch ordinals into frozen conditional edges.

    The engine records only an edge ordinal and a typed outcome. The frozen
    snapshot remains the authority for the edge identity, so an ordinal must
    address a real conditional connection whose endpoints are snapshot nodes.
    The source must also be a recorded completed step inside the admitted
    root's reachable graph.
    """
    raw = context.get(_EVENT_BRANCH_CONTEXT_KEY)
    if raw is None:
        return []
    if not isinstance(raw, list):
        _event_refusal(
            "event_branch_decisions_invalid",
            "the durable branch decisions are malformed",
        )
    if not raw:
        return []

    reachable = {root_id}
    while True:
        expanded = reachable | {
            str(connection.get("target") or "")
            for connection in connections
            if isinstance(connection, dict)
            and str(connection.get("source") or "") in reachable
        }
        if expanded == reachable:
            break
        reachable = expanded

    decisions: List[Dict[str, Any]] = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            _event_refusal(
                "event_branch_decisions_invalid",
                "a durable branch decision is not an object",
            )
        ordinal = item.get("ordinal")
        if (type(ordinal) is not int or ordinal < 0
                or ordinal >= len(connections)):
            _event_refusal(
                "event_branch_decisions_invalid",
                "a durable branch ordinal is outside the frozen snapshot",
            )
        if ordinal in seen:
            _event_refusal(
                "event_branch_decisions_invalid",
                "a durable branch ordinal appears more than once",
            )
        seen.add(ordinal)
        connection = connections[ordinal]
        if (not isinstance(connection, dict)
                or not str(connection.get("condition") or "").strip()):
            _event_refusal(
                "event_branch_decisions_invalid",
                "a durable branch ordinal is not a conditional snapshot edge",
            )
        source = str(connection.get("source") or "").strip()
        target = str(connection.get("target") or "").strip()
        if (not source or source not in node_by_id
                or not target or target not in node_by_id):
            _event_refusal(
                "event_branch_decisions_invalid",
                "a durable branch edge does not join frozen snapshot steps",
            )
        source_entry = raw_steps.get(source)
        if (not isinstance(source_entry, dict)
                or str(source_entry.get("status") or "").strip().upper()
                != _EVENT_STEP_COMPLETED):
            _event_refusal(
                "event_branch_decisions_invalid",
                "a durable branch source was not recorded as a completed step",
            )
        if source not in reachable or target not in reachable:
            _event_refusal(
                "event_branch_decisions_invalid",
                "a durable branch edge is outside the admitted root graph",
            )
        outcome = item.get("outcome")
        if not isinstance(outcome, str) or outcome not in _EVENT_BRANCH_OUTCOMES:
            _event_refusal(
                "event_branch_decisions_invalid",
                "a durable branch outcome is not matched, not_matched or "
                "unavailable",
            )
        connection_id = connection.get("id")
        if not isinstance(connection_id, str) or not connection_id:
            connection_id = None
        decisions.append({
            "ordinal": ordinal,
            "connection_id": connection_id,
            "source": source,
            "target": target,
            "outcome": outcome,
        })
    return decisions


def _export_event_receipt_contract(row: Any) -> Dict[str, Any]:
    """Validate one completed or partial durable ``evt_`` run against its frozen receipt.

    Event executions persist their executed graph in
    ``context._atom_event_admission`` (the same material the engine launches),
    not in a compiled SQL ``Workflow.configuration``. This contract therefore
    reads only the durable receipt, verifies that the receipt, row and frozen
    scope describe the same execution, and returns a bounded projection.
    """
    execution_status = str(row.status or "").lower()
    if execution_status not in {"completed", "partial"}:
        _event_refusal(
            "execution_not_completed",
            "only a completed or partial execution has a downloadable receipt",
            status=execution_status or "unknown",
        )
    if row.error:
        _event_refusal(
            "execution_has_error",
            "the execution recorded an error; no successful receipt is "
            "available",
        )

    context = _event_json(row.context)
    admission = _event_admission_from_context(context)
    if admission is None:
        _event_refusal(
            "event_receipt_unavailable",
            "the completed event run has no durable frozen receipt; "
            "no receipt document is offered",
        )

    execution_id = str(row.execution_id or "").strip()
    workflow_id = str(row.workflow_id or "").strip()
    identity = frozen_execution_identity(_event_json(row.input_data))
    if not isinstance(identity, dict):
        identity = {}
    receipt_identity = {
        "execution_id": execution_id,
        "workflow_id": workflow_id,
        "owner_id": str(identity.get("user_id") or "").strip(),
        "tenant_id": str(identity.get("tenant_id") or "").strip(),
        "workspace_id": str(identity.get("workspace_id") or "").strip(),
    }
    if (not execution_id or not workflow_id
            or not receipt_identity["owner_id"]
            or not receipt_identity["tenant_id"]
            or not receipt_identity["workspace_id"]
            or any(
                str(admission.get(key) or "").strip() != value
                for key, value in receipt_identity.items())):
        _event_refusal(
            "event_receipt_mismatch",
            "the durable receipt does not name this exact execution, "
            "owner, workflow and frozen execution scope",
        )
    row_owner_id = str(row.owner_id or row.user_id or "").strip()
    if row_owner_id and row_owner_id != receipt_identity["owner_id"]:
        _event_refusal(
            "event_receipt_mismatch",
            "the frozen execution owner differs from the execution owner",
        )
    row_tenant_id = str(getattr(row, "tenant_id", None) or "").strip()
    if row_tenant_id and row_tenant_id != receipt_identity["tenant_id"]:
        _event_refusal(
            "event_receipt_mismatch",
            "the frozen execution tenant differs from the execution tenant",
        )
    row_workspace_id = str(getattr(row, "workspace_id", None) or "").strip()
    if (row_workspace_id
            and row_workspace_id != receipt_identity["workspace_id"]):
        _event_refusal(
            "event_receipt_mismatch",
            "the frozen execution workspace differs from the execution "
            "workspace",
        )

    snapshot = admission.get("workflow_snapshot")
    if not isinstance(snapshot, dict):
        _event_refusal(
            "event_snapshot_mismatch",
            "the durable receipt has no frozen workflow snapshot",
        )
    nodes = snapshot.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        _event_refusal(
            "event_snapshot_mismatch",
            "the frozen workflow snapshot has no node contract",
        )
    node_by_id: Dict[str, Dict[str, Any]] = {}
    for node in nodes:
        if not isinstance(node, dict):
            _event_refusal(
                "event_snapshot_mismatch",
                "the frozen workflow snapshot contains a malformed node",
            )
        node_id = str(node.get("id") or "").strip()
        if not node_id or node_id in node_by_id:
            _event_refusal(
                "event_snapshot_mismatch",
                "the frozen workflow snapshot has a missing or duplicate "
                "node identity",
            )
        node_by_id[node_id] = node

    root_id = str(admission.get("subscription_id") or "").strip()
    root = node_by_id.get(root_id)
    if root is None or str(root.get("type") or "") != "trigger":
        _event_refusal(
            "event_snapshot_mismatch",
            "the admitted trigger is not the frozen snapshot's trigger node",
        )
    config = root.get("config")
    binding = config.get("event_subscription") if isinstance(
        config, dict) else None
    if not isinstance(binding, dict) or binding.get("enabled") is not True:
        _event_refusal(
            "event_snapshot_mismatch",
            "the admitted trigger binding is not enabled in the frozen "
            "snapshot",
        )
    for key in ("connection_id", "source", "event_type"):
        expected = str(admission.get(key) or "").strip()
        actual = str(binding.get(key) or "").strip()
        if not expected or actual != expected:
            _event_refusal(
                "event_snapshot_mismatch",
                "the admitted trigger binding differs from the frozen snapshot",
            )
    connections = snapshot.get("connections")
    if connections is None:
        connections = []
    if not isinstance(connections, list):
        _event_refusal(
            "event_snapshot_mismatch",
            "the frozen workflow snapshot has no connection contract",
        )
    if any(
            isinstance(connection, dict)
            and str(connection.get("target") or "").strip() == root_id
            for connection in connections):
        _event_refusal(
            "event_snapshot_mismatch",
            "the admitted trigger is not a root of the frozen snapshot graph",
        )

    for key in ("id", "workflow_id"):
        value = snapshot.get(key)
        if value not in (None, "") and str(value) != workflow_id:
            _event_refusal(
                "event_snapshot_mismatch",
                "the frozen snapshot names a different workflow",
            )

    raw_steps = _event_json(row.steps)
    if not isinstance(raw_steps, dict) or not raw_steps:
        _event_refusal(
            "event_steps_missing",
            "the completed event run has no durable step receipts",
        )
    steps: List[Dict[str, str]] = []
    for raw_step_id, entry in raw_steps.items():
        step_id = str(raw_step_id or "").strip()
        if not step_id or step_id not in node_by_id:
            _event_refusal(
                "event_step_unknown",
                "the durable steps contain a step outside the frozen snapshot",
                step_ids=[step_id] if step_id else [],
            )
        if not isinstance(entry, dict):
            _event_refusal(
                "event_steps_malformed",
                "a durable step receipt is not an object",
                step_id=step_id,
            )
        status = str(entry.get("status") or "").strip().upper()
        if status != _EVENT_STEP_COMPLETED:
            _event_refusal(
                "event_trigger_not_successful"
                if step_id == root_id else "event_step_not_completed",
                "a durable step did not complete successfully",
                step_id=step_id,
                step_status=status or "missing",
            )
        if not isinstance(entry.get("output"), dict):
            _event_refusal(
                "event_steps_malformed",
                "a durable step has no output envelope",
                step_id=step_id,
            )
        steps.append({"step_id": step_id, "status": status.lower()})

    root_entry = raw_steps.get(root_id)
    if not isinstance(root_entry, dict):
        _event_refusal(
            "event_trigger_not_recorded",
            "the admitted trigger root has no recorded step receipt",
            step_id=root_id,
        )
    root_output = root_entry.get("output")
    if (not isinstance(root_output, dict)
            or root_output.get("execution_method") != _EVENT_TRIGGER_METHOD):
        _event_refusal(
            "event_trigger_marker_mismatch",
            "the admitted trigger root is not the frozen durable admission "
            "step",
            step_id=root_id,
        )

    try:
        snapshot_digest = _workflow_revision(snapshot)
    except Exception:  # noqa: BLE001 — malformed snapshot is refused
        _event_refusal(
            "event_snapshot_mismatch",
            "the frozen workflow snapshot is not digestible",
        )

    from core.workflow_manual_graph_receipt import project_classifier_model_outcomes

    classifier_steps = [
        step_id for step_id, node in node_by_id.items()
        if isinstance(config := node.get("config"), dict)
        and config.get("service") == "ai" and config.get("action") == "classify_text"
    ]
    return {
        "snapshot_digest": snapshot_digest,
        "triggered_root": root_id,
        "steps": steps,
        "provider_outcomes": _event_provider_outcomes(raw_steps, node_by_id),
        "model_outcomes": project_classifier_model_outcomes(raw_steps, classifier_steps),
        "branch_decisions": _event_branch_decisions(
            context, connections, node_by_id, raw_steps, root_id),
    }


def _export_attachment(document: Dict[str, Any], workflow_id: Any,
                       execution_id: Any) -> Response:
    """Return the deterministic read-only attachment shared by both exports."""
    body = (json.dumps(
        document, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    ).encode("utf-8")
    digest = hashlib.sha256(body).hexdigest()
    filename = (
        "workflow-"
        + _export_token(workflow_id, "workflow")
        + "-execution-"
        + _export_token(execution_id, "execution")
        + ".json"
    )
    return Response(
        content=body,
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "ETag": f'"sha256:{digest}"',
        },
    )


@router.get("/workflows/executions/{execution_id}/export")
async def export_execution_result(
    execution_id: str,
    user: User = Depends(require_permission(Permission.WORKFLOW_VIEW)),
    db: Session = Depends(get_db),
):
    """Download completed results or a completed or partial event receipt.

    Compiled executions return ``atom.workflow.execution-result.v1``.
    Completed and partial durable ``evt_`` executions return the separate
    ``atom.workflow.event-run-receipt.v1`` document, because their executed
    graph is frozen in ``context._atom_event_admission`` rather than a
    compiled SQL workflow configuration.

    This is a read-only projection of the fresh durable row. It never executes,
    forks, resumes, promotes or schedules anything, and it never exposes the
    stored context blob, raw graph/config, event payload, step outputs,
    filesystem paths or credentials.
    """
    from core.models import WorkflowExecution as WorkflowExecutionRow

    row = db.query(WorkflowExecutionRow).filter(
        WorkflowExecutionRow.execution_id == execution_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Execution not found")
    if not _authorize_execution_row(user, row):
        raise HTTPException(status_code=404, detail="Execution not found")
    if _current_read_actor(db, _caller_scope(user)) is None:
        raise HTTPException(status_code=404, detail="Execution not found")

    owner_id = str(row.owner_id or row.user_id or "")
    if owner_id:
        if owner_id != str(user.id):
            raise HTTPException(status_code=404, detail="Execution not found")
    else:
        resolved = _generated_definition_scope(str(row.workflow_id))
        if resolved.get("kind") != "legacy":
            # A generated execution without an owner binding is not export
            # authority; do not fall back to a workspace/global grant.
            raise HTTPException(status_code=404, detail="Execution not found")

    def iso(value):
        return value.isoformat() if value is not None else None

    if str(execution_id or "").startswith("evt_"):
        event_contract = _export_event_receipt_contract(row)
        document = {
            "schema": "atom.workflow.event-run-receipt.v1",
            "execution": {
                "execution_id": row.execution_id,
                "workflow_id": row.workflow_id,
                "status": str(row.status or "").lower(),
                "created_at": iso(row.created_at),
                "completed_at": iso(row.completed_at),
            },
            "workflow": {
                "workflow_id": row.workflow_id,
                "snapshot_digest": event_contract["snapshot_digest"],
            },
            "triggered_root": event_contract["triggered_root"],
            "steps": event_contract["steps"],
        }
        if event_contract["provider_outcomes"]:
            document["provider_outcomes"] = event_contract["provider_outcomes"]
        if event_contract["model_outcomes"]:
            document["model_outcomes"] = event_contract["model_outcomes"]
        if event_contract["branch_decisions"]:
            document["branch_decisions"] = event_contract["branch_decisions"]
        return _export_attachment(
            document, row.workflow_id, row.execution_id)

    manual_context = _manual_graph_receipt_context(row)
    if manual_context is not None:
        from core.workflow_manual_graph_receipt import project_manual_graph_receipt

        document = project_manual_graph_receipt(row, manual_context, _safe_json(row.steps))
        if document is None:
            raise HTTPException(status_code=409, detail={
                "error": "manual_graph_receipt_unavailable",
                "message": "The stored branch evidence could not substantiate this receipt",
            })
        return _export_attachment(document, row.workflow_id, row.execution_id)

    contract = _export_completion_contract(db, row)
    outputs = contract["outputs"]
    steps = contract["steps"]
    workflow = contract["workflow"]
    configuration = contract["configuration"]
    generation = (configuration.get("generation")
                  if isinstance(configuration, dict) else None)
    executor_agent_id = (
        generation.get("requested_executor_agent_id")
        if isinstance(generation, dict) else None)

    document = {
        "schema": "atom.workflow.execution-result.v1",
        "execution": {
            "execution_id": row.execution_id,
            "workflow_id": row.workflow_id,
            "status": str(row.status or "").lower(),
            "created_at": iso(row.created_at),
            "completed_at": iso(row.completed_at),
            "user_id": row.user_id,
            "owner_id": row.owner_id,
        },
        "workflow": {
            "workflow_id": row.workflow_id,
            "name": getattr(workflow, "name", None),
        },
        "results": outputs,
        "steps": steps,
        "provenance": {
            "source": "durable_workflow_execution",
            "result_field": "outputs",
            "document_version": 2,
            "completion_contract": "compiled-step-coverage-v1",
            "workflow_id": row.workflow_id,
            "execution_id": row.execution_id,
            "definition_digest": contract["authoritative_definition_digest"],
            "executed_definition_id": contract["executed_definition_id"],
            "executed_definition_digest": contract["executed_definition_digest"],
            "definition_binding": (
                "executed-context-vs-authoritative-configuration"),
            "definition_status": getattr(workflow, "status", None),
            "executor_agent_id": executor_agent_id,
        },
    }
    return _export_attachment(document, row.workflow_id, row.execution_id)


# Scheduling Endpoints

def _resolve_visible_workflow_for_schedule(
    workflow_id: str,
    user: User,
    db: Optional[Session] = None,
) -> Optional[Dict[str, Any]]:
    """Resolve a workflow visible for scheduling, including template stores.

    Shared by schedule admission and the read-only weekly-match lookup so both
    routes see the same catalog, DB template and file-backed template
    definitions without performing any admission or mutation work here.
    """
    workflow = _find_visible_workflow(workflow_id, user)
    if workflow:
        return workflow
    # DB templates (WorkflowTemplate) and file-backed templates live outside
    # workflows.json — the same fallback execute_workflow uses, so templates
    # are schedulable and matchable. Pass the request principal and session so
    # private rows from another user remain absent (reported as not found).
    return _load_template_definition(workflow_id, user, db)


async def _admit_workflow_schedule(
    workflow_id: str,
    schedule_config: Dict[str, Any],
    user: User,
    db: Session,
) -> Dict[str, Any]:
    """Shared schedule admission used by create and resume."""
    # R67: scheduling defers execution with no per-run auth — gate critical
    # MCP steps up front so members cannot queue terminal workflows.
    workflow = _resolve_visible_workflow_for_schedule(
        workflow_id, user, db)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    critical = False
    if _is_canonical_generated_workflow(workflow):
        from core.workflow_blueprint_service import load_blueprint, project_qualified_classifier_graph
        scope = _caller_scope(user)
        view = load_blueprint(
            db, workflow_id=workflow_id,
            tenant_id=scope["tenant_id"],
            workspace_id=scope["workspace_id"],
        )
        if view is None:
            raise HTTPException(status_code=404, detail="Workflow not found")
        if _recompute_definition_digest(view) != str(
                view.get("definition_digest") or ""):
            raise HTTPException(status_code=409, detail={
                "error": "definition_changed",
                "message": "re-deploy the changed design before scheduling",
            })
        steps = list(view.get("steps") or [])
        await require_workflow_executor(user, steps)
        from core.workflow_security import has_critical_step
        critical = bool(has_critical_step(steps))
        try:
            graph = project_qualified_classifier_graph(view)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail={
                "error": "malformed_generated_entry",
                "message": "The generated classifier definition is malformed.",
            }) from exc
        if graph is not None:
            input_data = schedule_config.get("input_data")
            message = input_data.get("message") if isinstance(input_data, dict) else None
            if not isinstance(message, str) or not message.strip():
                raise HTTPException(status_code=422, detail={
                    "error": "message_required",
                    "message": "Enter a non-empty message for this scheduled classifier.",
                })
    else:
        # Node-based definitions: resolve nodes → steps before gating.
        steps = _resolve_workflow_steps(workflow)
        await require_workflow_executor(user, steps)
        from core.workflow_security import (
            has_critical_automation_nodes,
            has_critical_definition,
        )
        critical = bool(
            has_critical_definition(workflow)
            or has_critical_automation_nodes(workflow))

    # Truthful admission for catalog templates: the deferred fire dispatches
    # strictly by service/action. Refuse unsupported/missing bindings here —
    # after visibility and the critical-step gate — BEFORE installing a job,
    # instead of queuing a schedule that can only no-op or fail at fire time.
    if workflow.get("_template_catalog"):
        from core.workflow_template_preflight import (
            blockers_detail,
            preflight_template_steps,
        )

        blockers = preflight_template_steps(
            _resolve_workflow_steps(workflow),
            target="workflow_engine",
        )
        if blockers:
            raise HTTPException(
                status_code=422, detail=blockers_detail(blockers))
    return {"workflow": workflow, "critical": critical}


def _caller_frozen_scope(user: User) -> Dict[str, str]:
    from core.workflow_engine import freeze_execution_scope, frozen_execution_scope
    scope = resolve_execution_scope(user)
    frozen = freeze_execution_scope(
        {},
        workspace_id=scope["workspace_id"],
        tenant_id=scope["tenant_id"],
        user_id=scope["user_id"],
    )
    return frozen_execution_scope(frozen)


def _schedule_control_public(info: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "job_id": info["job_id"],
        "workflow_id": info["workflow_id"],
        "state": info["state"],
        "next_run_time": info["next_run_time"],
    }


def _schedule_control_http_error(exc: Any) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail={
        "error": exc.code,
        "message": exc.message,
    })


def _mark_schedule_history_gap(
    scope: Dict[str, str], workflow_id: str, job_id: str, action: str,
) -> None:
    """Best effort persistent warning after a failed audit insert."""
    try:
        from ai.workflow_scheduler import workflow_scheduler

        workflow_scheduler.mark_workflow_schedule_history_incomplete(
            job_id, workflow_id, expected_scope=scope)
    except Exception as exc:
        logger.warning(
            "Could not persist schedule history gap after %s for workflow %s "
            "job %s: %s",
            action, workflow_id, job_id, exc,
        )


def _record_schedule_history_event(
    scope: Dict[str, str], workflow_id: str, job_id: str, action: str,
) -> bool:
    """Record one successful change; True means history was unavailable."""
    try:
        from core.workflow_schedule_history import record_schedule_change

        record_schedule_change(
            tenant_id=scope["tenant_id"],
            workspace_id=scope["workspace_id"],
            actor_id=scope["user_id"],
            workflow_id=workflow_id,
            job_id=job_id,
            action=action,
        )
    except Exception:
        logger.warning(
            "Schedule history unavailable after %s for workflow %s job %s",
            action, workflow_id, job_id,
        )
        _mark_schedule_history_gap(scope, workflow_id, job_id, action)
        return True
    return False


class _ScheduleReviewMessageInvalid(Exception):
    """The supplied review message is not a trusted current-scope review."""


class _ScheduleReviewStoreUnavailable(Exception):
    """The review message authority could not be read."""


@contextmanager
def _schedule_review_db(db: Any):
    if db is not None and hasattr(db, "query"):
        yield db
        return
    from core.database import get_db_session

    with get_db_session() as session:
        yield session


def _verify_schedule_review_message(
    db: Any, message_id: Any, scope: Dict[str, str],
):
    """Verify one durable assistant review message in the current scope.

    Validation is strict and read-only: the message must be a durable
    assistant ChatMessage with a trusted ``schedule_review_request`` marker in
    its own metadata_json, its exact tenant must equal the current scope
    tenant, and its durable ChatSession must be owned by the current actor.
    Message text is never inspected or used as authority.
    """
    if not isinstance(message_id, str) or not message_id.strip():
        raise _ScheduleReviewMessageInvalid()
    try:
        with _schedule_review_db(db) as session:
            from core.models import ChatMessage, ChatSession

            message = session.query(ChatMessage).filter(
                ChatMessage.id == message_id).first()
            if message is None:
                raise _ScheduleReviewMessageInvalid()
            role = getattr(message, "role", None)
            if not isinstance(role, str) or role.strip().lower() != "assistant":
                raise _ScheduleReviewMessageInvalid()
            raw_metadata = getattr(message, "metadata_json", None)
            if isinstance(raw_metadata, dict):
                metadata = raw_metadata
            elif isinstance(raw_metadata, str):
                try:
                    metadata = json.loads(raw_metadata)
                except (TypeError, ValueError) as exc:
                    raise _ScheduleReviewMessageInvalid() from exc
            else:
                raise _ScheduleReviewMessageInvalid()
            if not isinstance(metadata, dict):
                raise _ScheduleReviewMessageInvalid()
            marker = metadata.get("schedule_review_request")
            if not isinstance(marker, str) or not marker.strip():
                raise _ScheduleReviewMessageInvalid()
            message_tenant = getattr(message, "tenant_id", None)
            if (not isinstance(message_tenant, str)
                    or message_tenant != scope["tenant_id"]):
                raise _ScheduleReviewMessageInvalid()
            message_workspace = getattr(message, "workspace_id", None)
            if (message_workspace is not None
                    and str(message_workspace).strip()
                    and str(message_workspace) != scope["workspace_id"]):
                raise _ScheduleReviewMessageInvalid()
            message_user = getattr(message, "user_id", None)
            if (message_user is not None and str(message_user).strip()
                    and str(message_user) != scope["user_id"]):
                raise _ScheduleReviewMessageInvalid()
            conversation_id = getattr(message, "conversation_id", None)
            if (not isinstance(conversation_id, str)
                    or not conversation_id.strip()):
                raise _ScheduleReviewMessageInvalid()
            chat_session = session.query(ChatSession).filter(
                ChatSession.id == conversation_id).first()
            if chat_session is None:
                raise _ScheduleReviewMessageInvalid()
            owner = getattr(chat_session, "user_id", None)
            if not isinstance(owner, str) or owner != scope["user_id"]:
                raise _ScheduleReviewMessageInvalid()
            for field in ("tenant_id", "workspace_id"):
                value = getattr(chat_session, field, None)
                if (value is not None and str(value).strip()
                        and str(value) != scope[field]):
                    raise _ScheduleReviewMessageInvalid()
            return message
    except _ScheduleReviewMessageInvalid:
        raise
    except Exception as exc:
        logger.warning(
            "Schedule review message authority unavailable for %s: %s",
            message_id, exc,
        )
        raise _ScheduleReviewStoreUnavailable() from exc


@router.post("/workflows/{workflow_id}/schedule")
async def schedule_workflow(
    workflow_id: str,
    schedule_config: Dict[str, Any] = Body(...),
    user: User = Depends(require_permission(Permission.WORKFLOW_RUN)),
    db: Session = Depends(get_db),
):
    """
    Schedule a workflow execution.

    schedule_config should contain:
    - trigger_type: 'cron', 'interval', or 'date'
    - trigger_config: Dict with trigger params (e.g. {'minutes': 30} for interval)
    - input_data: Optional input data
    """
    from ai.workflow_scheduler import workflow_scheduler

    admission = await _admit_workflow_schedule(
        workflow_id, schedule_config, user, db)

    if "expected_revision" in schedule_config:
        from ai.workflow_scheduler import (
            ScheduleControlError,
            normalize_weekly_trigger_config,
        )

        current = _find_visible_workflow(workflow_id, user)
        if current is None and isinstance(admission, dict):
            candidate = admission.get("workflow")
            if isinstance(candidate, dict):
                current = candidate
        current_revision = (
            _workflow_response(current, user).get("revision")
            if isinstance(current, dict) else None
        )
        expected_revision = schedule_config.get("expected_revision")
        if (not isinstance(expected_revision, str)
                or not expected_revision
                or not isinstance(current_revision, str)
                or expected_revision != current_revision):
            raise _revision_conflict(
                expected_revision if isinstance(expected_revision, str) else None,
                current_revision if isinstance(current_revision, str) else "",
            )
        if "input_data" in schedule_config:
            raise HTTPException(
                status_code=400,
                detail="Weekly review schedules do not accept input_data",
            )
        if schedule_config.get("trigger_type") != "cron":
            raise HTTPException(
                status_code=400,
                detail="Weekly review schedules require a cron trigger",
            )
        try:
            trigger_config = normalize_weekly_trigger_config(
                schedule_config.get("trigger_config"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        scope = _caller_frozen_scope(user)
        review_message_id = schedule_config.get("schedule_review_message_id")
        if ("schedule_review_message_id" in schedule_config
                and review_message_id is not None):
            if (not isinstance(review_message_id, str)
                    or not review_message_id.strip()):
                raise HTTPException(
                    status_code=400,
                    detail="schedule_review_message_id must be a non-empty "
                           "message id",
                )
            try:
                _verify_schedule_review_message(db, review_message_id, scope)
            except _ScheduleReviewMessageInvalid as exc:
                raise HTTPException(
                    status_code=404,
                    detail="Schedule review message not found",
                ) from exc
            except _ScheduleReviewStoreUnavailable as exc:
                raise HTTPException(
                    status_code=503,
                    detail={
                        "error": "schedule_review_unavailable",
                        "message": "Schedule review message is unavailable",
                    },
                ) from exc
        try:
            job_id, created = workflow_scheduler.schedule_weekly_workflow(
                workflow_id,
                trigger_config,
                scope,
                authorized=RBACService.check_permission(
                    user, Permission.WORKFLOW_MANAGE),
                critical=bool(
                    isinstance(admission, dict)
                    and admission.get("critical")),
                return_created=True,
            )
        except ScheduleControlError as exc:
            raise _schedule_control_http_error(exc) from exc
        except SchedulerStoreUnavailable:
            raise
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        response = {
            "success": True,
            "job_id": job_id,
            "message": f"Workflow scheduled with ID {job_id}",
        }
        if created and _record_schedule_history_event(
                scope, workflow_id, job_id, "created"):
            response["history_unavailable"] = True
        if review_message_id is not None:
            try:
                from core.workflow_schedule_history import (
                    record_schedule_review_link,
                )

                record_schedule_review_link(
                    tenant_id=scope["tenant_id"],
                    workspace_id=scope["workspace_id"],
                    actor_id=scope["user_id"],
                    workflow_id=workflow_id,
                    job_id=job_id,
                    message_id=review_message_id,
                    trigger_config=trigger_config,
                )
            except Exception:
                logger.warning(
                    "Schedule review link unavailable after scheduling "
                    "workflow %s job %s",
                    workflow_id, job_id,
                )
                response["review_link_unavailable"] = True
        return response

    try:
        trigger_type = schedule_config.get('trigger_type')
        trigger_config = schedule_config.get('trigger_config')
        input_data = schedule_config.get('input_data')

        # Freeze the scheduling user's authoritative scope into the persisted
        # job args: the deferred fire has no request principal, and a later
        # approval and the durable execution's owner/user/tenant receipt must
        # still resolve to that user's tenant/workspace.
        from core.workflow_engine import freeze_execution_scope
        scope = resolve_execution_scope(user)
        input_data = freeze_execution_scope(
            input_data,
            workspace_id=scope["workspace_id"],
            tenant_id=scope["tenant_id"],
            user_id=scope["user_id"],
        )
        
        if not trigger_type or not trigger_config:
            raise HTTPException(status_code=400, detail="Missing trigger_type or trigger_config")    
        # R69: record whether the scheduling user may run critical definitions.
        # The scheduler fire skips critical defs unless authorized was captured
        # as True (WORKFLOW_MANAGE) at schedule time.
        authorized = RBACService.check_permission(user, Permission.WORKFLOW_MANAGE)
        job_id = workflow_scheduler.schedule_workflow(workflow_id, trigger_type, trigger_config, input_data, authorized=authorized)
        
        return {"success": True, "job_id": job_id, "message": f"Workflow scheduled with ID {job_id}"}
        
    except HTTPException:
        # R79: the missing-config 400 must not be masked as a 500 by the
        # broad handler below.
        raise
    except SchedulerStoreUnavailable:
        # Known-unsafe storage must surface as the shared 503, not the broad
        # 500 below. The other schedule/list/remove consumers let this
        # exception reach the same handler directly.
        raise
    except (ValueError, TypeError) as e:
        # R81: invalid trigger configs (e.g. CronTrigger kwargs with an
        # unknown key) raise TypeError from APScheduler — previously only
        # ValueError was mapped to 400, so bad user input surfaced as a 500.
        raise HTTPException(status_code=400, detail="Internal error")
    except Exception as e:
        logger.error(f"Scheduling failed: {e}")
        raise HTTPException(status_code=500, detail="Internal error")

@router.get("/schedule-reviews/{message_id}")
async def get_schedule_review(
    message_id: str,
    user: User = Depends(require_permission(Permission.WORKFLOW_RUN)),
    db: Optional[Session] = Depends(get_db),
):
    """Read a confirmed review message's current verified weekly job pointer."""
    from ai.workflow_scheduler import ScheduleControlError, workflow_scheduler
    from core.workflow_schedule_history import (
        ScheduleReviewUnavailable,
        get_schedule_review_link,
    )

    scope = _caller_frozen_scope(user)
    try:
        _verify_schedule_review_message(db, message_id, scope)
    except _ScheduleReviewMessageInvalid as exc:
        raise HTTPException(
            status_code=404, detail="Schedule review not found") from exc
    except _ScheduleReviewStoreUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "schedule_review_unavailable",
                "message": "Schedule review is unavailable",
            },
        ) from exc
    try:
        link = get_schedule_review_link(
            tenant_id=scope["tenant_id"],
            workspace_id=scope["workspace_id"],
            actor_id=scope["user_id"],
            message_id=message_id,
        )
    except ScheduleReviewUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "schedule_review_unavailable",
                "message": "Schedule review is unavailable",
            },
        ) from exc
    if link is None:
        raise HTTPException(
            status_code=404, detail="Schedule review not found")
    request_db = db if db is not None and hasattr(db, "query") else None
    workflow = _resolve_visible_workflow_for_schedule(
        link["workflow_id"], user, request_db)
    if not workflow:
        raise HTTPException(
            status_code=404, detail="Schedule review not found")
    try:
        current_job_id = workflow_scheduler.find_weekly_workflow_schedule(
            link["workflow_id"],
            link["trigger_config"],
            scope,
        )
    except ScheduleControlError as exc:
        raise _schedule_control_http_error(exc) from exc
    except SchedulerStoreUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Scheduler store unavailable") from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=404, detail="Schedule review not found") from exc
    if (not isinstance(current_job_id, str)
            or current_job_id != link["job_id"]):
        raise HTTPException(
            status_code=404, detail="Schedule review not found")
    return {
        "workflow_id": link["workflow_id"],
        "job_id": link["job_id"],
        "day_of_week": link["day_of_week"],
        "hour": link["hour"],
        "minute": link["minute"],
        "timezone": link["timezone"],
    }


@router.get("/workflows/{workflow_id}/schedule/weekly-match")
async def get_workflow_weekly_match(
    workflow_id: str,
    day_of_week: int,
    hour: int,
    minute: int,
    timezone: str,
    user: User = Depends(require_permission(Permission.WORKFLOW_RUN)),
    db: Optional[Session] = Depends(get_db),
):
    from ai.workflow_scheduler import (
        ScheduleControlError,
        normalize_weekly_trigger_config,
        workflow_scheduler,
    )

    workflow = _resolve_visible_workflow_for_schedule(
        workflow_id, user, db)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    try:
        trigger_config = normalize_weekly_trigger_config({
            "day_of_week": day_of_week,
            "hour": hour,
            "minute": minute,
            "timezone": timezone,
        })
        job_id = workflow_scheduler.find_weekly_workflow_schedule(
            workflow_id,
            trigger_config,
            _caller_frozen_scope(user),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ScheduleControlError as exc:
        raise _schedule_control_http_error(exc) from exc
    except SchedulerStoreUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Scheduler store unavailable") from exc
    return {"job_id": job_id}


@router.get("/workflows/{workflow_id}/schedule/weekly-list")
async def list_workflow_weekly_schedules(
    workflow_id: str,
    user: User = Depends(require_permission(Permission.WORKFLOW_RUN)),
    db: Optional[Session] = Depends(get_db),
):
    from ai.workflow_scheduler import ScheduleControlError, workflow_scheduler

    workflow = _resolve_visible_workflow_for_schedule(
        workflow_id, user, db)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    try:
        return workflow_scheduler.list_weekly_workflow_schedules(
            workflow_id, _caller_frozen_scope(user))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ScheduleControlError as exc:
        raise _schedule_control_http_error(exc) from exc
    except SchedulerStoreUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Scheduler store unavailable") from exc


@router.get("/workflows/{workflow_id}/schedule/{job_id}")
async def get_workflow_schedule_state(
    workflow_id: str,
    job_id: str,
    user: User = Depends(require_permission(Permission.WORKFLOW_RUN)),
):
    from ai.workflow_scheduler import ScheduleControlError, workflow_scheduler

    try:
        info = workflow_scheduler.inspect_workflow_schedule_control(
            job_id, workflow_id)
    except ScheduleControlError as exc:
        raise _schedule_control_http_error(exc) from exc
    except SchedulerStoreUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Scheduler store unavailable") from exc
    if info["scope"] != _caller_frozen_scope(user):
        raise HTTPException(status_code=404, detail="Schedule not found")
    response = _schedule_control_public(info)
    if info.get("history_incomplete") is True:
        response["history_unavailable"] = True
    return response


@router.get("/workflows/{workflow_id}/schedule/{job_id}/history")
async def get_workflow_schedule_history(
    workflow_id: str,
    job_id: str,
    user: User = Depends(require_permission(Permission.WORKFLOW_RUN)),
):
    from ai.workflow_scheduler import ScheduleControlError, workflow_scheduler
    from core.workflow_schedule_history import (
        ScheduleHistoryUnavailable,
        list_schedule_history,
    )

    try:
        info = workflow_scheduler.inspect_workflow_schedule_control(
            job_id, workflow_id)
    except ScheduleControlError as exc:
        raise _schedule_control_http_error(exc) from exc
    except SchedulerStoreUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Scheduler store unavailable") from exc
    scope = _caller_frozen_scope(user)
    if info["scope"] != scope:
        raise HTTPException(status_code=404, detail="Schedule not found")
    try:
        return list_schedule_history(
            tenant_id=scope["tenant_id"],
            workspace_id=scope["workspace_id"],
            actor_id=scope["user_id"],
            workflow_id=workflow_id,
            job_id=job_id,
        )
    except ScheduleHistoryUnavailable as exc:
        raise HTTPException(status_code=503, detail={
            "error": "history_unavailable",
            "message": "Schedule history is unavailable",
        }) from exc


@router.post("/workflows/{workflow_id}/schedule/{job_id}/pause")
async def pause_workflow_schedule(
    workflow_id: str,
    job_id: str,
    user: User = Depends(require_permission(Permission.WORKFLOW_RUN)),
):
    from ai.workflow_scheduler import ScheduleControlError, workflow_scheduler

    scope = _caller_frozen_scope(user)
    try:
        info = workflow_scheduler.inspect_workflow_schedule_control(
            job_id, workflow_id)
        if info["scope"] != scope:
            raise HTTPException(status_code=404, detail="Schedule not found")
        result, changed = workflow_scheduler.pause_workflow_schedule(
            job_id, workflow_id, expected_scope=scope, return_changed=True)
    except ScheduleControlError as exc:
        raise _schedule_control_http_error(exc) from exc
    except SchedulerStoreUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Scheduler store unavailable") from exc
    response = _schedule_control_public(result)
    if changed and _record_schedule_history_event(
            scope, workflow_id, job_id, "paused"):
        response["history_unavailable"] = True
    return response


@router.post("/workflows/{workflow_id}/schedule/{job_id}/resume")
async def resume_workflow_schedule(
    workflow_id: str,
    job_id: str,
    user: User = Depends(require_permission(Permission.WORKFLOW_RUN)),
    db: Session = Depends(get_db),
):
    from ai.workflow_scheduler import ScheduleControlError, workflow_scheduler

    scope = _caller_frozen_scope(user)
    try:
        info = workflow_scheduler.inspect_workflow_schedule_control(
            job_id, workflow_id)
    except ScheduleControlError as exc:
        raise _schedule_control_http_error(exc) from exc
    except SchedulerStoreUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Scheduler store unavailable") from exc
    if info["scope"] != scope:
        raise HTTPException(status_code=404, detail="Schedule not found")

    admission = await _admit_workflow_schedule(
        workflow_id, {"input_data": info["input_data"]}, user, db)
    if admission.get("critical") and not info["authorized"]:
        raise HTTPException(
            status_code=409,
            detail=(
                "This critical schedule was created without WORKFLOW_MANAGE "
                "authorization and cannot be resumed; reschedule it to "
                "authorize future runs."
            ),
        )
    if (info["authorized"] and admission.get("critical")
            and not RBACService.check_permission(
                user, Permission.WORKFLOW_MANAGE)):
        raise HTTPException(
            status_code=403,
            detail="WORKFLOW_MANAGE is required to resume this critical schedule",
        )
    try:
        result, changed = workflow_scheduler.resume_workflow_schedule(
            job_id, workflow_id, expected_scope=scope, return_changed=True)
    except ScheduleControlError as exc:
        raise _schedule_control_http_error(exc) from exc
    except SchedulerStoreUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Scheduler store unavailable") from exc
    response = _schedule_control_public(result)
    if changed and _record_schedule_history_event(
            scope, workflow_id, job_id, "resumed"):
        response["history_unavailable"] = True
    return response


@router.delete("/workflows/{workflow_id}/schedule/{job_id}")
async def unschedule_workflow(
    workflow_id: str, 
    job_id: str,
    user: User = Depends(require_permission(Permission.WORKFLOW_RUN))
):
    """Remove a scheduled workflow job"""
    from ai.workflow_scheduler import workflow_scheduler
    workflow_scheduler.remove_schedule(job_id)
    return {"success": True, "message": "Schedule removed"}

@router.get("/scheduler/jobs")
async def list_scheduled_jobs(user: User = Depends(require_permission(Permission.WORKFLOW_VIEW))):
    """List all scheduled jobs"""
    from ai.workflow_scheduler import workflow_scheduler
    return workflow_scheduler.list_jobs()

@router.post("/scheduler/reload")
async def reload_scheduler_jobs(user: User = Depends(require_permission(Permission.WORKFLOW_MANAGE))):
    """Reload system jobs from user preferences"""
    from ai.workflow_scheduler import workflow_scheduler
    try:
        workflow_scheduler.reload_system_jobs()
        return {"status": "success", "message": "System pipelines reloaded from preferences"}
    except Exception as e:
        logger.error(f"Failed to reload scheduler: {e}")
        raise HTTPException(status_code=500, detail="Internal error")


# Same advertised workflow router; no parallel application or callback engine.
from core.workflow_event_source_routes import router as workflow_event_source_router
router.include_router(workflow_event_source_router)
