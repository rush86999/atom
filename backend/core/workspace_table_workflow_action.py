from __future__ import annotations

"""Durable internal workflow action for creating an Automation Tables row.

The workflow definition supplies only ``table_id`` and row ``data``. Scope and
actor identity come exclusively from the dispatcher-installed execution
identity marker. The current actor is reloaded through the existing
``WorkspaceTableService.require_scope`` resolver and must still match the
frozen tenant/workspace/user scope. Every write carries a durable effect
identity in the same transaction as the row, receipt and trigger intent, so a
step replay after commit returns the original persisted result.
"""

import json
import logging
from typing import Any, Dict, Mapping, Optional

from fastapi import HTTPException

import core.database as _database
from core.execution_state_manager import (
    normalize_execution_identity,
    normalize_scope_token,
)
from core.workspace_table_service import WorkspaceTableService

logger = logging.getLogger(__name__)

EXECUTION_IDENTITY_KEY = "_atom_execution_identity"
WORKFLOW_TABLE_SERVICE_NAMES = frozenset({
    "workspace_table",
    "workspace_tables",
})
WORKFLOW_TABLE_ACTIONS = frozenset({"create_row"})

# Kept as a module attribute so callers/tests can replace the session factory.
get_db_session = _database.get_db_session
_DEFAULT_GET_DB_SESSION = get_db_session


def _resolve_db_factory(db_factory: Any = None) -> Any:
    if db_factory is not None:
        return db_factory
    if get_db_session is not _DEFAULT_GET_DB_SESSION:
        return get_db_session
    return _database.get_db_session


def _step_execution_identity(step: Optional[Mapping[str, Any]]) -> Dict[str, str]:
    step_data = step if isinstance(step, Mapping) else {}
    raw = step_data.get(EXECUTION_IDENTITY_KEY)
    if not isinstance(raw, Mapping):
        return {}
    identity = normalize_execution_identity(dict(raw))
    if not isinstance(identity, dict):
        identity = {}
    for key in ("execution_id", "step_id"):
        token = normalize_scope_token(raw.get(key))
        if token:
            identity[key] = token
    return identity


def _http_exception_message(exc: HTTPException) -> str:
    detail = exc.detail
    if isinstance(detail, str):
        return detail
    if isinstance(detail, Mapping):
        message = detail.get("message") or detail.get("error")
        if message:
            field = detail.get("column") or detail.get("field")
            suffix = ""
            if field:
                suffix = f" ({field})"
            columns = detail.get("columns")
            if columns:
                suffix = f": {', '.join(str(item) for item in columns)}"
            return f"{message}{suffix}"
        return json.dumps(dict(detail), sort_keys=True, default=str)
    return str(detail)


def _error_result(
    action: str,
    message: str,
    *,
    status_code: Optional[int] = None,
    error_code: Optional[str] = None,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "action": action,
        "status": "error",
        "error": message,
        "created": False,
        "replayed": False,
        "row": None,
        "result": None,
        "row_id": None,
    }
    if status_code is not None:
        result["status_code"] = status_code
    if error_code:
        result["error_code"] = error_code
    return result


def execute_workspace_table_action(
    action: str,
    params: Optional[Mapping[str, Any]],
    *,
    step: Optional[Mapping[str, Any]] = None,
    db_factory: Any = None,
) -> Dict[str, Any]:
    """Execute the durable workspace-table workflow action.

    ``create_row`` is the only supported action. Missing/forged identity,
    invalid definition input, a stale or moved actor, cross-workspace table
    access, changed effect material for the same step identity, or a failed
    commit all return a truthful ``status: error`` envelope and perform no
    durable write.
    """
    if action not in WORKFLOW_TABLE_ACTIONS:
        return _error_result(
            str(action),
            f"Unknown workspace_table action: {action}",
            status_code=400,
            error_code="unsupported_action",
        )

    identity = _step_execution_identity(step)
    workspace_id = str(identity.get("workspace_id") or "").strip()
    tenant_id = str(identity.get("tenant_id") or "").strip()
    user_id = str(identity.get("user_id") or "").strip()
    execution_id = str(identity.get("execution_id") or "").strip()
    step_id = str(identity.get("step_id") or "").strip()
    if not all((workspace_id, tenant_id, user_id, execution_id, step_id)):
        return _error_result(
            action,
            (
                "Missing caller-frozen execution identity for create_row "
                "(tenant/workspace/user/execution/step)"
            ),
            status_code=400,
            error_code="misconfigured_action",
        )

    definition = params if isinstance(params, Mapping) else {}
    table_id = definition.get("table_id")
    if not isinstance(table_id, str) or not table_id.strip():
        return _error_result(
            action,
            "create_row requires a nonblank 'table_id' parameter",
            status_code=422,
            error_code="misconfigured_action",
        )
    table_id = table_id.strip()

    if "data" in definition:
        row_data = definition.get("data")
    elif "row_data" in definition:
        row_data = definition.get("row_data")
    elif "row" in definition:
        row_data = definition.get("row")
    else:
        row_data = {}
    if row_data is not None and not isinstance(row_data, Mapping):
        return _error_result(
            action,
            "create_row requires 'data' to be an object of typed cell values",
            status_code=422,
            error_code="misconfigured_action",
        )

    trusted_identity = {
        "workspace_id": workspace_id,
        "tenant_id": tenant_id,
        "user_id": user_id,
        "execution_id": execution_id,
        "step_id": step_id,
    }

    try:
        factory = _resolve_db_factory(db_factory)
        with factory() as db:
            service = WorkspaceTableService(db, actor_user_id=user_id)
            scope = service.require_scope()
            if (
                scope.workspace_id != workspace_id
                or scope.tenant_id != tenant_id
                or scope.actor_user_id != user_id
            ):
                raise HTTPException(
                    status_code=403,
                    detail={
                        "error": "stale_actor",
                        "message": (
                            "Workflow table action actor scope no longer "
                            "matches the frozen execution identity"
                        ),
                    },
                )
            outcome = service.create_row_with_effect(
                table_id,
                {} if row_data is None else dict(row_data),
                trusted_identity=trusted_identity,
                source="workflow",
                commit=True,
            )
    except HTTPException as exc:
        logger.warning(
            "Workspace table workflow action refused (execution=%s step=%s): %s",
            execution_id,
            step_id,
            _http_exception_message(exc),
        )
        error_code = (
            exc.detail.get("error")
            if isinstance(exc.detail, Mapping)
            else None
        )
        return _error_result(
            action,
            _http_exception_message(exc),
            status_code=exc.status_code,
            error_code=str(error_code) if error_code else None,
        )
    except Exception as exc:  # noqa: BLE001 — report, never fake success
        logger.error(
            "Workspace table workflow action failed (execution=%s step=%s): %s",
            execution_id,
            step_id,
            exc,
        )
        return _error_result(
            action,
            f"Workspace table create_row failed: {exc}",
            error_code="action_failed",
        )

    row = outcome.get("row") if isinstance(outcome.get("row"), Mapping) else {}
    created = bool(outcome.get("created"))
    return {
        "action": action,
        "status": "success",
        "created": created,
        "replayed": not created,
        "row": dict(row),
        "result": dict(row),
        "row_id": str(row.get("id") or outcome.get("row_id") or ""),
        "table_id": str(row.get("table_id") or table_id),
        "workspace_id": str(row.get("workspace_id") or workspace_id),
        "tenant_id": str(row.get("tenant_id") or tenant_id),
        "revision": row.get("revision"),
        "data": dict(row.get("data") or {}),
        "effect_id": outcome.get("effect_id"),
        "effect_digest": outcome.get("effect_digest"),
        "receipt_id": outcome.get("receipt_id"),
    }


# Readable aliases for callers that use the full module/feature name.
execute_workspace_table_workflow_action = execute_workspace_table_action
run_workspace_table_action = execute_workspace_table_action
