from __future__ import annotations

"""Business logic for workspace-scoped Automation Tables.

Design notes
------------
* Authorization is resolved from the authenticated actor's database row
  (``User.workspace_id`` / ``User.tenant_id``), never from caller-supplied
  headers or payload fields.
* Every query filters on both ``workspace_id`` and ``tenant_id``.
* A row mutation, its append-only correction receipt, and a non-dispatched
  trigger intent are flushed and committed in one transaction.  Any failure
  (validation, stale revision, failed commit) rolls the whole transaction back.
* Row updates/deletes require an exact ``expected_revision``.  SQLAlchemy's
  mapper version counter also puts the revision into the UPDATE/DELETE WHERE
  clause, closing the read-then-write race.
* Trigger intents are only recorded here; no delivery/dispatch worker exists
  in this prerequisite.
"""

import copy
import hashlib
import json
import math
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Mapping, Optional, Union

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from core.models import Tenant, User, Workspace, user_workspaces
from core.workspace_table_models import (
    WorkspaceTable,
    WorkspaceTableColumn,
    WorkspaceTableCorrectionReceipt,
    WorkspaceTableRow,
    WorkspaceTableTriggerIntent,
    WorkspaceTableWorkflowEffect,
)

CANONICAL_COLUMN_TYPES: tuple[str, ...] = ("text", "number", "checkbox", "date")

_COLUMN_TYPE_ALIASES: dict[str, str] = {
    "text": "text",
    "string": "text",
    "str": "text",
    "number": "number",
    "numeric": "number",
    "integer": "number",
    "int": "number",
    "float": "number",
    "decimal": "number",
    "checkbox": "checkbox",
    "boolean": "checkbox",
    "bool": "checkbox",
    "date": "date",
    "datetime": "date",
    "timestamp": "date",
}

_INACTIVE_USER_STATUSES = {
    "inactive",
    "suspended",
    "deleted",
    "disabled",
    "locked",
}
_INACTIVE_WORKSPACE_STATUSES = {
    "suspended",
    "archived",
    "deleted",
    "expired",
}


@dataclass(frozen=True)
class WorkspaceScope:
    workspace_id: str
    tenant_id: str
    actor_user_id: str


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid.uuid4())


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _row_snapshot(row: WorkspaceTableRow) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "table_id": str(row.table_id),
        "workspace_id": str(row.workspace_id),
        "tenant_id": str(row.tenant_id),
        "revision": int(row.revision),
        "data": dict(row.data_json or {}),
        "created_by_user_id": row.created_by_user_id,
        "updated_by_user_id": row.updated_by_user_id,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


class WorkspaceTableService:
    """Stateless-ish service operating on a caller-owned SQLAlchemy session."""

    def __init__(
        self,
        db: Session,
        emitter: Any = None,
        *,
        actor_user_id: Optional[str] = None,
    ):
        self.db = db
        self.emitter = emitter
        self.actor_user_id = str(actor_user_id) if actor_user_id else None

    # ------------------------------------------------------------------ #
    # Scope / authorization
    # ------------------------------------------------------------------ #
    def require_scope(self) -> WorkspaceScope:
        """Resolve the actor's database workspace and tenant scope.

        The actor id is the only identity input.  Tenant/workspace values are
        read from persisted User/Workspace/Tenant rows and cross-checked.
        """
        if not self.actor_user_id:
            raise HTTPException(status_code=401, detail="Authentication required")

        actor = self.db.query(User).filter(User.id == self.actor_user_id).first()
        if actor is None:
            raise HTTPException(status_code=403, detail="Actor is not authorized")
        if getattr(actor, "is_active", True) is False:
            raise HTTPException(status_code=403, detail="Actor is not active")
        actor_status = (getattr(actor, "status", "") or "").strip().lower()
        if actor_status in _INACTIVE_USER_STATUSES:
            raise HTTPException(status_code=403, detail="Actor is not active")

        workspace: Optional[Workspace] = None
        if getattr(actor, "workspace_id", None):
            workspace = (
                self.db.query(Workspace)
                .filter(Workspace.id == str(actor.workspace_id))
                .first()
            )
            if workspace is None:
                raise HTTPException(status_code=403, detail="Workspace is not authorized")
        else:
            # Fallback for accounts that only have membership rows.  Still
            # narrowed by the actor's persisted tenant, never caller input.
            membership_query = (
                self.db.query(Workspace)
                .join(user_workspaces, user_workspaces.c.workspace_id == Workspace.id)
                .filter(user_workspaces.c.user_id == actor.id)
            )
            if getattr(actor, "tenant_id", None):
                membership_query = membership_query.filter(
                    Workspace.tenant_id == actor.tenant_id
                )
            workspace = membership_query.order_by(Workspace.created_at.asc()).first()
            if workspace is None:
                raise HTTPException(status_code=403, detail="Workspace is not authorized")

        actor_tenant_id = getattr(actor, "tenant_id", None)
        if actor_tenant_id and workspace.tenant_id and str(actor_tenant_id) != str(workspace.tenant_id):
            raise HTTPException(status_code=403, detail="Workspace tenant mismatch")

        tenant_id = workspace.tenant_id or actor_tenant_id
        if not tenant_id:
            raise HTTPException(status_code=403, detail="Tenant scope is not configured")
        tenant_id = str(tenant_id)
        if actor_tenant_id and str(actor_tenant_id) != tenant_id:
            raise HTTPException(status_code=403, detail="Workspace tenant mismatch")

        tenant = self.db.query(Tenant).filter(Tenant.id == tenant_id).first()
        if tenant is None or getattr(tenant, "is_active", True) is False:
            raise HTTPException(status_code=403, detail="Tenant is not active")

        workspace_status = (getattr(workspace, "status", "") or "").strip().lower()
        if workspace_status in _INACTIVE_WORKSPACE_STATUSES:
            raise HTTPException(status_code=403, detail="Workspace is not active")

        return WorkspaceScope(
            workspace_id=str(workspace.id),
            tenant_id=tenant_id,
            actor_user_id=str(actor.id),
        )

    # ------------------------------------------------------------------ #
    # Generic helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _normalise_name(value: Any, kind: str) -> str:
        if not isinstance(value, str):
            raise HTTPException(
                status_code=422,
                detail={"error": "validation_error", "field": f"{kind}_name", "message": "must be a string"},
            )
        cleaned = value.strip()
        if not cleaned:
            raise HTTPException(
                status_code=422,
                detail={"error": "validation_error", "field": f"{kind}_name", "message": "must not be empty"},
            )
        if len(cleaned) > 255:
            raise HTTPException(
                status_code=422,
                detail={"error": "validation_error", "field": f"{kind}_name", "message": "must be at most 255 characters"},
            )
        return cleaned

    @staticmethod
    def _normalise_column_type(value: Any) -> str:
        if not isinstance(value, str):
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "validation_error",
                    "field": "column_type",
                    "message": "column type must be a string",
                    "allowed": list(CANONICAL_COLUMN_TYPES),
                },
            )
        canonical = _COLUMN_TYPE_ALIASES.get(value.strip().lower())
        if canonical is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "validation_error",
                    "field": "column_type",
                    "message": f"Unknown column type {value!r}",
                    "allowed": list(CANONICAL_COLUMN_TYPES),
                },
            )
        return canonical

    @staticmethod
    def _normalise_source(source: Optional[str]) -> str:
        cleaned = (source or "api").strip()
        if not cleaned:
            cleaned = "api"
        return cleaned[:64]

    def _get_table(
        self,
        table_id: str,
        scope: WorkspaceScope,
        *,
        for_update: bool = False,
    ) -> WorkspaceTable:
        query = self.db.query(WorkspaceTable).filter(
            WorkspaceTable.id == str(table_id),
            WorkspaceTable.workspace_id == scope.workspace_id,
            WorkspaceTable.tenant_id == scope.tenant_id,
        )
        if for_update:
            query = query.with_for_update()
        table = query.first()
        if table is None:
            raise HTTPException(status_code=404, detail="Table not found")
        return table

    def _columns_for_table(
        self,
        table: WorkspaceTable,
        scope: WorkspaceScope,
    ) -> list[WorkspaceTableColumn]:
        return (
            self.db.query(WorkspaceTableColumn)
            .filter(
                WorkspaceTableColumn.table_id == table.id,
                WorkspaceTableColumn.workspace_id == scope.workspace_id,
                WorkspaceTableColumn.tenant_id == scope.tenant_id,
            )
            .order_by(
                WorkspaceTableColumn.position.asc(),
                WorkspaceTableColumn.created_at.asc(),
                WorkspaceTableColumn.id.asc(),
            )
            .all()
        )

    def _get_column(
        self,
        table: WorkspaceTable,
        column_id: str,
        scope: WorkspaceScope,
    ) -> WorkspaceTableColumn:
        column = (
            self.db.query(WorkspaceTableColumn)
            .filter(
                WorkspaceTableColumn.id == str(column_id),
                WorkspaceTableColumn.table_id == table.id,
                WorkspaceTableColumn.workspace_id == scope.workspace_id,
                WorkspaceTableColumn.tenant_id == scope.tenant_id,
            )
            .first()
        )
        if column is None:
            raise HTTPException(status_code=404, detail="Column not found")
        return column

    def _get_row(
        self,
        table: WorkspaceTable,
        row_id: str,
        scope: WorkspaceScope,
        *,
        for_update: bool = False,
    ) -> WorkspaceTableRow:
        query = self.db.query(WorkspaceTableRow).filter(
            WorkspaceTableRow.id == str(row_id),
            WorkspaceTableRow.table_id == table.id,
            WorkspaceTableRow.workspace_id == scope.workspace_id,
            WorkspaceTableRow.tenant_id == scope.tenant_id,
        )
        if for_update:
            query = query.with_for_update()
        row = query.first()
        if row is None:
            raise HTTPException(status_code=404, detail="Row not found")
        return row

    @staticmethod
    def _stale_error(expected_revision: int, actual_revision: Optional[int]) -> HTTPException:
        return HTTPException(
            status_code=409,
            detail={
                "error": "stale_version",
                "expected_version": expected_revision,
                "actual_version": actual_revision,
                "message": "Row was modified concurrently. Refresh and retry.",
            },
        )

    @staticmethod
    def _coerce_expected_revision(value: Any) -> int:
        if isinstance(value, bool) or value is None:
            raise HTTPException(
                status_code=422,
                detail={"error": "validation_error", "field": "expected_revision", "message": "must be an integer"},
            )
        try:
            revision = int(value)
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=422,
                detail={"error": "validation_error", "field": "expected_revision", "message": "must be an integer"},
            )
        if revision < 1:
            raise HTTPException(
                status_code=422,
                detail={"error": "validation_error", "field": "expected_revision", "message": "must be >= 1"},
            )
        return revision

    def _validate_cell(self, column: WorkspaceTableColumn, value: Any) -> Any:
        name = column.name
        if value is None:
            if column.required:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "error": "validation_error",
                        "column": name,
                        "message": "is required",
                    },
                )
            return None

        column_type = column.column_type
        if column_type == "text":
            if not isinstance(value, str):
                raise HTTPException(
                    status_code=422,
                    detail={
                        "error": "validation_error",
                        "column": name,
                        "expected": "text",
                        "message": "must be a string",
                    },
                )
            return value

        if column_type == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise HTTPException(
                    status_code=422,
                    detail={
                        "error": "validation_error",
                        "column": name,
                        "expected": "number",
                        "message": "must be a number",
                    },
                )
            if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
                raise HTTPException(
                    status_code=422,
                    detail={
                        "error": "validation_error",
                        "column": name,
                        "expected": "number",
                        "message": "must be a finite number",
                    },
                )
            return value

        if column_type == "checkbox":
            if not isinstance(value, bool):
                raise HTTPException(
                    status_code=422,
                    detail={
                        "error": "validation_error",
                        "column": name,
                        "expected": "checkbox",
                        "message": "must be a boolean",
                    },
                )
            return value

        if column_type == "date":
            if isinstance(value, datetime):
                return value.isoformat()
            if isinstance(value, date):
                return value.isoformat()
            if not isinstance(value, str) or not value.strip():
                raise HTTPException(
                    status_code=422,
                    detail={
                        "error": "validation_error",
                        "column": name,
                        "expected": "date",
                        "message": "must be an ISO date/datetime string",
                    },
                )
            candidate = value.strip()
            try:
                if len(candidate) == 10:
                    date.fromisoformat(candidate)
                else:
                    datetime.fromisoformat(candidate.replace("Z", "+00:00"))
            except ValueError:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "error": "validation_error",
                        "column": name,
                        "expected": "date",
                        "message": "must be an ISO date/datetime string",
                    },
                )
            return candidate

        # Defensive: unknown stored type should never reach here.
        raise HTTPException(
            status_code=422,
            detail={"error": "validation_error", "column": name, "message": "unsupported column type"},
        )

    def _validate_row_data(
        self,
        columns: list[WorkspaceTableColumn],
        data: Any,
    ) -> dict[str, Any]:
        if data is None:
            data = {}
        if not isinstance(data, Mapping):
            raise HTTPException(
                status_code=422,
                detail={"error": "validation_error", "field": "data", "message": "row data must be an object"},
            )
        if not all(isinstance(key, str) for key in data.keys()):
            raise HTTPException(
                status_code=422,
                detail={"error": "validation_error", "field": "data", "message": "column names must be strings"},
            )

        columns_by_name = {column.name: column for column in columns}
        unknown = sorted(set(data.keys()) - set(columns_by_name.keys()))
        if unknown:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "validation_error",
                    "field": "data",
                    "message": "unknown column(s)",
                    "columns": unknown,
                },
            )

        cleaned: dict[str, Any] = {}
        for column in columns:
            if column.name in data:
                cleaned[column.name] = self._validate_cell(column, data[column.name])
            elif column.required:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "error": "validation_error",
                        "column": column.name,
                        "message": "is required",
                    },
                )
        try:
            json.dumps(cleaned)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=422,
                detail={"error": "validation_error", "field": "data", "message": "row data must be JSON serializable"},
            ) from exc
        return cleaned

    def _append_mutation_records(
        self,
        scope: WorkspaceScope,
        table: WorkspaceTable,
        *,
        row_id: str,
        action: str,
        event_type: str,
        source: str,
        before: Optional[dict[str, Any]],
        after: Optional[dict[str, Any]],
        before_revision: Optional[int],
        after_revision: Optional[int],
        reason: Optional[str],
        trigger_binding_id: Optional[str],
    ) -> tuple[WorkspaceTableCorrectionReceipt, WorkspaceTableTriggerIntent]:
        now = _utcnow()
        receipt = WorkspaceTableCorrectionReceipt(
            id=_new_id(),
            workspace_id=scope.workspace_id,
            tenant_id=scope.tenant_id,
            table_id=str(table.id),
            row_id=str(row_id),
            action=action,
            event_type=event_type,
            source=source,
            actor_user_id=scope.actor_user_id,
            reason=reason,
            before_state=before,
            after_state=after,
            before_revision=before_revision,
            after_revision=after_revision,
            created_at=now,
        )
        self.db.add(receipt)
        self.db.flush()

        binding = str(trigger_binding_id) if trigger_binding_id else None
        status = "pending" if binding else "unbound"
        intent = WorkspaceTableTriggerIntent(
            id=_new_id(),
            workspace_id=scope.workspace_id,
            tenant_id=scope.tenant_id,
            table_id=str(table.id),
            row_id=str(row_id),
            receipt_id=str(receipt.id),
            binding_id=binding,
            event_type=event_type,
            source=source,
            actor_user_id=scope.actor_user_id,
            status=status,
            idempotency_key=f"{receipt.id}:{binding or 'unbound'}",
            payload_json={
                "workspace_id": scope.workspace_id,
                "tenant_id": scope.tenant_id,
                "table_id": str(table.id),
                "row_id": str(row_id),
                "receipt_id": str(receipt.id),
                "binding_id": binding,
                "action": action,
                "event_type": event_type,
                "source": source,
                "actor_user_id": scope.actor_user_id,
                "before": before,
                "after": after,
                "before_revision": before_revision,
                "after_revision": after_revision,
            },
            attempts=0,
            created_at=now,
        )
        self.db.add(intent)
        self.db.flush()
        return receipt, intent

    @staticmethod
    def _parse_column_spec(
        spec: Any,
        *,
        default_position: int,
    ) -> tuple[str, str, int, bool]:
        if isinstance(spec, Mapping):
            name = spec.get("name")
            raw_type = spec.get("column_type", spec.get("type"))
            position = spec.get("position")
            required = bool(spec.get("required", False))
        elif isinstance(spec, (tuple, list)) and len(spec) >= 2:
            name = spec[0]
            raw_type = spec[1]
            position = spec[2] if len(spec) > 2 else None
            required = bool(spec[3]) if len(spec) > 3 else False
        else:
            name = getattr(spec, "name", None)
            raw_type = getattr(spec, "column_type", getattr(spec, "type", None))
            position = getattr(spec, "position", None)
            required = bool(getattr(spec, "required", False))

        clean_name = WorkspaceTableService._normalise_name(name, "column")
        clean_type = WorkspaceTableService._normalise_column_type(raw_type)
        if position is None:
            clean_position = default_position
        else:
            if isinstance(position, bool):
                raise HTTPException(
                    status_code=422,
                    detail={"error": "validation_error", "field": "position", "message": "must be an integer"},
                )
            try:
                clean_position = int(position)
            except (TypeError, ValueError):
                raise HTTPException(
                    status_code=422,
                    detail={"error": "validation_error", "field": "position", "message": "must be an integer"},
                )
            if clean_position < 0:
                raise HTTPException(
                    status_code=422,
                    detail={"error": "validation_error", "field": "position", "message": "must be >= 0"},
                )
        return clean_name, clean_type, clean_position, required

    def _ensure_unique_column_name(
        self,
        table: WorkspaceTable,
        scope: WorkspaceScope,
        name: str,
    ) -> None:
        existing = (
            self.db.query(WorkspaceTableColumn)
            .filter(
                WorkspaceTableColumn.table_id == table.id,
                WorkspaceTableColumn.workspace_id == scope.workspace_id,
                WorkspaceTableColumn.tenant_id == scope.tenant_id,
                func.lower(WorkspaceTableColumn.name) == name.lower(),
            )
            .first()
        )
        if existing is not None:
            raise HTTPException(
                status_code=409,
                detail={"error": "column_exists", "column": name},
            )

    def _insert_column(
        self,
        table: WorkspaceTable,
        scope: WorkspaceScope,
        *,
        name: str,
        column_type: str,
        position: int,
        required: bool,
    ) -> WorkspaceTableColumn:
        self._ensure_unique_column_name(table, scope, name)
        column = WorkspaceTableColumn(
            id=_new_id(),
            table_id=str(table.id),
            workspace_id=scope.workspace_id,
            tenant_id=scope.tenant_id,
            name=name,
            column_type=column_type,
            position=int(position),
            required=bool(required),
            created_at=_utcnow(),
            updated_at=_utcnow(),
        )
        self.db.add(column)
        self.db.flush()
        return column

    def _actual_row_revision(
        self,
        table_id: str,
        row_id: str,
        scope: WorkspaceScope,
    ) -> Optional[int]:
        try:
            row = (
                self.db.query(WorkspaceTableRow)
                .filter(
                    WorkspaceTableRow.id == str(row_id),
                    WorkspaceTableRow.table_id == str(table_id),
                    WorkspaceTableRow.workspace_id == scope.workspace_id,
                    WorkspaceTableRow.tenant_id == scope.tenant_id,
                )
                .first()
            )
            return int(row.revision) if row is not None else None
        except Exception:  # pragma: no cover - best-effort diagnostic only
            return None

    # ------------------------------------------------------------------ #
    # Tables
    # ------------------------------------------------------------------ #
    def create_table(
        self,
        name: str,
        description: Optional[str] = None,
        columns: Optional[list[Any]] = None,
        *,
        commit: bool = True,
    ) -> WorkspaceTable:
        scope = self.require_scope()
        clean_name = self._normalise_name(name, "table")
        try:
            table = WorkspaceTable(
                id=_new_id(),
                workspace_id=scope.workspace_id,
                tenant_id=scope.tenant_id,
                name=clean_name,
                description=description,
                version_id=1,
                created_by_user_id=scope.actor_user_id,
                updated_by_user_id=scope.actor_user_id,
                created_at=_utcnow(),
                updated_at=_utcnow(),
            )
            self.db.add(table)
            self.db.flush()

            for index, spec in enumerate(columns or []):
                col_name, col_type, col_position, col_required = self._parse_column_spec(
                    spec, default_position=index
                )
                self._insert_column(
                    table,
                    scope,
                    name=col_name,
                    column_type=col_type,
                    position=col_position,
                    required=col_required,
                )

            self.db.flush()
            if commit:
                self.db.commit()
                self.db.refresh(table)
        except IntegrityError as exc:
            self.db.rollback()
            raise HTTPException(
                status_code=409,
                detail={"error": "conflict", "message": "Table or column conflicts with an existing record"},
            ) from exc
        except Exception:
            self.db.rollback()
            raise
        return table

    def list_tables(self) -> list[WorkspaceTable]:
        scope = self.require_scope()
        return (
            self.db.query(WorkspaceTable)
            .filter(
                WorkspaceTable.workspace_id == scope.workspace_id,
                WorkspaceTable.tenant_id == scope.tenant_id,
            )
            .order_by(WorkspaceTable.created_at.asc(), WorkspaceTable.id.asc())
            .all()
        )

    def get_table(self, table_id: str) -> WorkspaceTable:
        scope = self.require_scope()
        return self._get_table(table_id, scope)

    # ------------------------------------------------------------------ #
    # Columns
    # ------------------------------------------------------------------ #
    def create_column(
        self,
        table_id: str,
        name: Any = None,
        column_type: Optional[str] = None,
        *,
        type: Optional[str] = None,  # noqa: A002 - friendly API alias
        position: Optional[int] = None,
        required: bool = False,
        commit: bool = True,
        column: Optional[Any] = None,
    ) -> WorkspaceTableColumn:
        scope = self.require_scope()

        if isinstance(name, Mapping) and column is None and column_type is None and type is None:
            column = name
            name = None
        if column is not None:
            if isinstance(column, Mapping):
                name = column.get("name", name)
                column_type = column.get("column_type", column.get("type", column_type))
                position = column.get("position", position)
                required = bool(column.get("required", required))
            else:
                name = getattr(column, "name", name)
                column_type = getattr(column, "column_type", getattr(column, "type", column_type))
                position = getattr(column, "position", position)
                required = bool(getattr(column, "required", required))

        raw_type = column_type if column_type is not None else type
        clean_name = self._normalise_name(name, "column")
        clean_type = self._normalise_column_type(raw_type)

        try:
            table = self._get_table(table_id, scope, for_update=True)
            if position is None:
                max_position = (
                    self.db.query(func.max(WorkspaceTableColumn.position))
                    .filter(
                        WorkspaceTableColumn.table_id == table.id,
                        WorkspaceTableColumn.workspace_id == scope.workspace_id,
                        WorkspaceTableColumn.tenant_id == scope.tenant_id,
                    )
                    .scalar()
                )
                clean_position = int(max_position) + 1 if max_position is not None else 0
            else:
                if isinstance(position, bool):
                    raise HTTPException(
                        status_code=422,
                        detail={"error": "validation_error", "field": "position", "message": "must be an integer"},
                    )
                try:
                    clean_position = int(position)
                except (TypeError, ValueError) as exc:
                    raise HTTPException(
                        status_code=422,
                        detail={"error": "validation_error", "field": "position", "message": "must be an integer"},
                    ) from exc
                if clean_position < 0:
                    raise HTTPException(
                        status_code=422,
                        detail={"error": "validation_error", "field": "position", "message": "must be >= 0"},
                    )

            column_row = self._insert_column(
                table,
                scope,
                name=clean_name,
                column_type=clean_type,
                position=clean_position,
                required=bool(required),
            )
            table.updated_by_user_id = scope.actor_user_id
            table.updated_at = _utcnow()
            self.db.flush()
            if commit:
                self.db.commit()
                self.db.refresh(column_row)
        except IntegrityError as exc:
            self.db.rollback()
            raise HTTPException(
                status_code=409,
                detail={"error": "column_exists", "column": clean_name},
            ) from exc
        except Exception:
            self.db.rollback()
            raise
        return column_row

    def list_columns(self, table_id: str) -> list[WorkspaceTableColumn]:
        scope = self.require_scope()
        table = self._get_table(table_id, scope)
        return self._columns_for_table(table, scope)

    def get_column(self, table_id: str, column_id: str) -> WorkspaceTableColumn:
        scope = self.require_scope()
        table = self._get_table(table_id, scope)
        return self._get_column(table, column_id, scope)

    # ------------------------------------------------------------------ #
    # Rows
    # ------------------------------------------------------------------ #
    def create_row(
        self,
        table_id: str,
        data: Optional[Mapping[str, Any]] = None,
        *,
        source: str = "api",
        reason: Optional[str] = None,
        trigger_binding_id: Optional[str] = None,
        commit: bool = True,
    ) -> WorkspaceTableRow:
        scope = self.require_scope()
        clean_source = self._normalise_source(source)
        try:
            table = self._get_table(table_id, scope, for_update=True)
            columns = self._columns_for_table(table, scope)
            clean_data = self._validate_row_data(columns, {} if data is None else data)

            now = _utcnow()
            row = WorkspaceTableRow(
                id=_new_id(),
                table_id=str(table.id),
                workspace_id=scope.workspace_id,
                tenant_id=scope.tenant_id,
                revision=1,
                data_json=clean_data,
                created_by_user_id=scope.actor_user_id,
                updated_by_user_id=scope.actor_user_id,
                created_at=now,
                updated_at=now,
            )
            self.db.add(row)
            self.db.flush()
            after = _row_snapshot(row)

            self._append_mutation_records(
                scope,
                table,
                row_id=str(row.id),
                action="create",
                event_type="row_created",
                source=clean_source,
                before=None,
                after=after,
                before_revision=None,
                after_revision=int(row.revision),
                reason=reason,
                trigger_binding_id=trigger_binding_id,
            )
            self.db.flush()
            if commit:
                self.db.commit()
                self.db.refresh(row)
        except IntegrityError as exc:
            self.db.rollback()
            raise HTTPException(
                status_code=409,
                detail={"error": "conflict", "message": "Row could not be written"},
            ) from exc
        except Exception:
            self.db.rollback()
            raise
        return row

    @staticmethod
    def _normalise_effect_identity(identity: Any) -> dict[str, str]:
        if not isinstance(identity, Mapping):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "misconfigured_action",
                    "message": "Durable row effect identity is required",
                },
            )

        def _token(key: str, alias: Optional[str] = None) -> str:
            value = identity.get(key)
            if value is None and alias:
                value = identity.get(alias)
            if not isinstance(value, str) or not value.strip():
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "misconfigured_action",
                        "message": f"Durable row effect identity is missing '{key}'",
                    },
                )
            return value.strip()

        return {
            "workspace_id": _token("workspace_id"),
            "tenant_id": _token("tenant_id"),
            "user_id": _token("user_id", "actor_user_id"),
            "execution_id": _token("execution_id"),
            "step_id": _token("step_id"),
        }

    @staticmethod
    def _require_effect_scope_match(
        scope: WorkspaceScope,
        trusted: Mapping[str, str],
    ) -> None:
        if (
            scope.workspace_id != trusted["workspace_id"]
            or scope.tenant_id != trusted["tenant_id"]
            or scope.actor_user_id != trusted["user_id"]
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "error": "stale_actor",
                    "message": (
                        "Workflow table action actor scope no longer matches "
                        "the frozen execution identity"
                    ),
                },
            )

    @staticmethod
    def _canonical_effect_material(
        scope: WorkspaceScope,
        trusted: Mapping[str, str],
        table_id: str,
        typed_data: Mapping[str, Any],
    ) -> dict[str, Any]:
        return {
            "action": "create_row",
            "tenant_id": scope.tenant_id,
            "workspace_id": scope.workspace_id,
            "user_id": scope.actor_user_id,
            "execution_id": trusted["execution_id"],
            "step_id": trusted["step_id"],
            "table_id": str(table_id),
            "data": dict(typed_data),
        }

    @staticmethod
    def _canonical_effect_digest(material: Mapping[str, Any]) -> str:
        encoded = json.dumps(
            material,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def _find_workflow_effect(
        self,
        scope: WorkspaceScope,
        trusted: Mapping[str, str],
    ) -> Optional[WorkspaceTableWorkflowEffect]:
        return (
            self.db.query(WorkspaceTableWorkflowEffect)
            .filter(
                WorkspaceTableWorkflowEffect.tenant_id == scope.tenant_id,
                WorkspaceTableWorkflowEffect.workspace_id == scope.workspace_id,
                WorkspaceTableWorkflowEffect.actor_user_id == trusted["user_id"],
                WorkspaceTableWorkflowEffect.execution_id == trusted["execution_id"],
                WorkspaceTableWorkflowEffect.step_id == trusted["step_id"],
            )
            .first()
        )

    @staticmethod
    def _resolve_existing_workflow_effect(
        effect: WorkspaceTableWorkflowEffect,
        digest: str,
        material: Mapping[str, Any],
    ) -> dict[str, Any]:
        if (
            str(effect.effect_digest) != digest
            or effect.effect_material_json != material
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "effect_mismatch",
                    "message": (
                        "Workflow table action replay does not match the "
                        "original persisted effect"
                    ),
                },
            )
        return {
            "created": False,
            "row": copy.deepcopy(dict(effect.result_json or {})),
            "row_id": str(effect.row_id),
            "effect_id": str(effect.id),
            "effect_digest": str(effect.effect_digest),
            "receipt_id": str(effect.receipt_id),
        }

    def create_row_with_effect(
        self,
        table_id: str,
        data: Optional[Mapping[str, Any]] = None,
        *,
        trusted_identity: Mapping[str, Any],
        source: str = "workflow",
        reason: Optional[str] = None,
        trigger_binding_id: Optional[str] = None,
        commit: bool = True,
    ) -> dict[str, Any]:
        """Create a row once for one trusted workflow execution step.

        The normal UI/service ``create_row`` path is unchanged. This path
        reloads the actor scope, verifies it still matches the frozen
        execution identity, and writes the row, receipt, trigger intent and
        durable effect identity in the same transaction. Replaying the same
        identity with the same canonical typed effect returns the stored
        result without another row or receipt; changed effect material for the
        same identity fails with a conflict.
        """
        trusted = self._normalise_effect_identity(trusted_identity)
        scope = self.require_scope()
        self._require_effect_scope_match(scope, trusted)
        clean_source = self._normalise_source(source)
        material: Optional[dict[str, Any]] = None
        digest: Optional[str] = None

        try:
            table = self._get_table(table_id, scope, for_update=True)
            columns = self._columns_for_table(table, scope)
            clean_data = self._validate_row_data(
                columns, {} if data is None else data
            )
            material = self._canonical_effect_material(
                scope, trusted, str(table.id), clean_data
            )
            digest = self._canonical_effect_digest(material)

            existing = self._find_workflow_effect(scope, trusted)
            if existing is not None:
                return self._resolve_existing_workflow_effect(
                    existing, digest, material
                )

            now = _utcnow()
            row = WorkspaceTableRow(
                id=_new_id(),
                table_id=str(table.id),
                workspace_id=scope.workspace_id,
                tenant_id=scope.tenant_id,
                revision=1,
                data_json=clean_data,
                created_by_user_id=scope.actor_user_id,
                updated_by_user_id=scope.actor_user_id,
                created_at=now,
                updated_at=now,
            )
            self.db.add(row)
            self.db.flush()
            after = _row_snapshot(row)

            receipt, intent = self._append_mutation_records(
                scope,
                table,
                row_id=str(row.id),
                action="create",
                event_type="row_created",
                source=clean_source,
                before=None,
                after=after,
                before_revision=None,
                after_revision=int(row.revision),
                reason=reason,
                trigger_binding_id=trigger_binding_id,
            )
            effect = WorkspaceTableWorkflowEffect(
                id=_new_id(),
                workspace_id=scope.workspace_id,
                tenant_id=scope.tenant_id,
                actor_user_id=scope.actor_user_id,
                execution_id=trusted["execution_id"],
                step_id=trusted["step_id"],
                table_id=str(table.id),
                row_id=str(row.id),
                receipt_id=str(receipt.id),
                action="create_row",
                effect_digest=digest,
                effect_material_json=material,
                result_json=after,
                created_at=now,
            )
            self.db.add(effect)
            self.db.flush()
            if commit:
                self.db.commit()
            return {
                "created": True,
                "row": copy.deepcopy(after),
                "row_id": str(row.id),
                "effect_id": str(effect.id),
                "effect_digest": digest,
                "receipt_id": str(receipt.id),
            }
        except HTTPException:
            self.db.rollback()
            raise
        except IntegrityError as exc:
            self.db.rollback()
            if digest is not None and material is not None:
                try:
                    existing = self._find_workflow_effect(scope, trusted)
                except Exception:  # pragma: no cover - defensive lookup only
                    existing = None
                if existing is not None:
                    return self._resolve_existing_workflow_effect(
                        existing, digest, material
                    )
            raise HTTPException(
                status_code=409,
                detail={"error": "conflict", "message": "Row could not be written"},
            ) from exc
        except Exception:
            self.db.rollback()
            raise

    create_row_with_durable_effect = create_row_with_effect
    create_row_idempotent = create_row_with_effect

    def list_rows(self, table_id: str) -> list[WorkspaceTableRow]:
        scope = self.require_scope()
        table = self._get_table(table_id, scope)
        return (
            self.db.query(WorkspaceTableRow)
            .filter(
                WorkspaceTableRow.table_id == table.id,
                WorkspaceTableRow.workspace_id == scope.workspace_id,
                WorkspaceTableRow.tenant_id == scope.tenant_id,
            )
            .order_by(WorkspaceTableRow.created_at.asc(), WorkspaceTableRow.id.asc())
            .all()
        )

    def get_row(self, table_id: str, row_id: str) -> WorkspaceTableRow:
        scope = self.require_scope()
        table = self._get_table(table_id, scope)
        return self._get_row(table, row_id, scope)

    def update_row(
        self,
        table_id: str,
        row_id: str,
        expected_revision: Any,
        data: Optional[Mapping[str, Any]] = None,
        *,
        patch: Optional[Mapping[str, Any]] = None,
        values: Optional[Mapping[str, Any]] = None,
        source: str = "api",
        reason: Optional[str] = None,
        trigger_binding_id: Optional[str] = None,
        commit: bool = True,
    ) -> WorkspaceTableRow:
        scope = self.require_scope()
        expected = self._coerce_expected_revision(expected_revision)
        clean_source = self._normalise_source(source)
        incoming = data if data is not None else (patch if patch is not None else values)
        if incoming is None:
            incoming = {}
        if not isinstance(incoming, Mapping):
            raise HTTPException(
                status_code=422,
                detail={"error": "validation_error", "field": "data", "message": "row data must be an object"},
            )

        try:
            table = self._get_table(table_id, scope, for_update=True)
            columns = self._columns_for_table(table, scope)
            row = self._get_row(table, row_id, scope, for_update=True)
            if int(row.revision) != expected:
                raise self._stale_error(expected, int(row.revision))

            before = _row_snapshot(row)
            merged = dict(row.data_json or {})
            # Only validate keys supplied (plus required columns in merged state).
            for key, value in incoming.items():
                merged[key] = value
            clean_data = self._validate_row_data(columns, merged)

            now = _utcnow()
            row.data_json = clean_data
            row.updated_by_user_id = scope.actor_user_id
            row.updated_at = now
            # Mapper versioning increments row.revision on flush and includes
            # the old revision in the UPDATE WHERE clause.
            self.db.flush()
            self.db.refresh(row)
            new_revision = int(row.revision)
            after = _row_snapshot(row)

            self._append_mutation_records(
                scope,
                table,
                row_id=str(row.id),
                action="update",
                event_type="row_updated",
                source=clean_source,
                before=before,
                after=after,
                before_revision=expected,
                after_revision=new_revision,
                reason=reason,
                trigger_binding_id=trigger_binding_id,
            )
            self.db.flush()
            if commit:
                self.db.commit()
                self.db.refresh(row)
        except HTTPException:
            self.db.rollback()
            raise
        except StaleDataError as exc:
            self.db.rollback()
            actual = self._actual_row_revision(table_id, row_id, scope)
            raise self._stale_error(expected, actual) from exc
        except IntegrityError as exc:
            self.db.rollback()
            raise HTTPException(
                status_code=409,
                detail={"error": "conflict", "message": "Row could not be written"},
            ) from exc
        except Exception:
            self.db.rollback()
            raise
        return row

    # Friendly alias used by correction flows.
    def correct_row(
        self,
        table_id: str,
        row_id: str,
        expected_revision: Any,
        data: Optional[Mapping[str, Any]] = None,
        **kwargs: Any,
    ) -> WorkspaceTableRow:
        return self.update_row(table_id, row_id, expected_revision, data, **kwargs)

    def delete_row(
        self,
        table_id: str,
        row_id: str,
        expected_revision: Any,
        *,
        source: str = "api",
        reason: Optional[str] = None,
        trigger_binding_id: Optional[str] = None,
        commit: bool = True,
    ) -> dict[str, Any]:
        scope = self.require_scope()
        expected = self._coerce_expected_revision(expected_revision)
        clean_source = self._normalise_source(source)

        try:
            table = self._get_table(table_id, scope, for_update=True)
            row = self._get_row(table, row_id, scope, for_update=True)
            if int(row.revision) != expected:
                raise self._stale_error(expected, int(row.revision))

            before = _row_snapshot(row)
            deleted_row_id = str(row.id)
            self.db.delete(row)
            # Mapper versioning makes the DELETE conditional on revision.
            self.db.flush()

            self._append_mutation_records(
                scope,
                table,
                row_id=deleted_row_id,
                action="delete",
                event_type="row_deleted",
                source=clean_source,
                before=before,
                after=None,
                before_revision=expected,
                after_revision=None,
                reason=reason,
                trigger_binding_id=trigger_binding_id,
            )
            self.db.flush()
            if commit:
                self.db.commit()
        except HTTPException:
            self.db.rollback()
            raise
        except StaleDataError as exc:
            self.db.rollback()
            actual = self._actual_row_revision(table_id, row_id, scope)
            raise self._stale_error(expected, actual) from exc
        except IntegrityError as exc:
            self.db.rollback()
            raise HTTPException(
                status_code=409,
                detail={"error": "conflict", "message": "Row could not be deleted"},
            ) from exc
        except Exception:
            self.db.rollback()
            raise
        return before

    # ------------------------------------------------------------------ #
    # Correction receipts / history
    # ------------------------------------------------------------------ #
    def list_receipts(
        self,
        table_id: Optional[str] = None,
        *,
        row_id: Optional[str] = None,
    ) -> list[WorkspaceTableCorrectionReceipt]:
        scope = self.require_scope()
        query = self.db.query(WorkspaceTableCorrectionReceipt).filter(
            WorkspaceTableCorrectionReceipt.workspace_id == scope.workspace_id,
            WorkspaceTableCorrectionReceipt.tenant_id == scope.tenant_id,
        )
        if table_id is not None:
            table = self._get_table(table_id, scope)
            query = query.filter(WorkspaceTableCorrectionReceipt.table_id == table.id)
        if row_id is not None:
            query = query.filter(WorkspaceTableCorrectionReceipt.row_id == str(row_id))
        return query.order_by(
            WorkspaceTableCorrectionReceipt.created_at.asc(),
            WorkspaceTableCorrectionReceipt.id.asc(),
        ).all()

    def get_correction_history(
        self,
        table_id: str,
        row_id: Optional[str] = None,
    ) -> list[WorkspaceTableCorrectionReceipt]:
        return self.list_receipts(table_id, row_id=row_id)

    def list_row_receipts(
        self,
        table_id: str,
        row_id: str,
    ) -> list[WorkspaceTableCorrectionReceipt]:
        return self.list_receipts(table_id, row_id=row_id)

    def get_receipt(self, table_id: str, receipt_id: str) -> WorkspaceTableCorrectionReceipt:
        scope = self.require_scope()
        table = self._get_table(table_id, scope)
        receipt = (
            self.db.query(WorkspaceTableCorrectionReceipt)
            .filter(
                WorkspaceTableCorrectionReceipt.id == str(receipt_id),
                WorkspaceTableCorrectionReceipt.table_id == table.id,
                WorkspaceTableCorrectionReceipt.workspace_id == scope.workspace_id,
                WorkspaceTableCorrectionReceipt.tenant_id == scope.tenant_id,
            )
            .first()
        )
        if receipt is None:
            raise HTTPException(status_code=404, detail="Receipt not found")
        return receipt

    # ------------------------------------------------------------------ #
    # Trigger intents (read-only placeholder; no dispatch in this slice)
    # ------------------------------------------------------------------ #
    def list_trigger_intents(
        self,
        table_id: Optional[str] = None,
        *,
        row_id: Optional[str] = None,
    ) -> list[WorkspaceTableTriggerIntent]:
        scope = self.require_scope()
        query = self.db.query(WorkspaceTableTriggerIntent).filter(
            WorkspaceTableTriggerIntent.workspace_id == scope.workspace_id,
            WorkspaceTableTriggerIntent.tenant_id == scope.tenant_id,
        )
        if table_id is not None:
            table = self._get_table(table_id, scope)
            query = query.filter(WorkspaceTableTriggerIntent.table_id == table.id)
        if row_id is not None:
            query = query.filter(WorkspaceTableTriggerIntent.row_id == str(row_id))
        return query.order_by(
            WorkspaceTableTriggerIntent.created_at.asc(),
            WorkspaceTableTriggerIntent.id.asc(),
        ).all()

    def get_trigger_intent(
        self,
        table_id: str,
        intent_id: str,
    ) -> WorkspaceTableTriggerIntent:
        scope = self.require_scope()
        table = self._get_table(table_id, scope)
        intent = (
            self.db.query(WorkspaceTableTriggerIntent)
            .filter(
                WorkspaceTableTriggerIntent.id == str(intent_id),
                WorkspaceTableTriggerIntent.table_id == table.id,
                WorkspaceTableTriggerIntent.workspace_id == scope.workspace_id,
                WorkspaceTableTriggerIntent.tenant_id == scope.tenant_id,
            )
            .first()
        )
        if intent is None:
            raise HTTPException(status_code=404, detail="Trigger intent not found")
        return intent

    # Convenience aliases for common service callers.
    add_column = create_column
    add_row = create_row
    patch_row = update_row
    list_history = list_receipts
