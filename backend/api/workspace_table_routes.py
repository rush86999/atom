from __future__ import annotations

"""Authenticated API routes for workspace-scoped Automation Tables.

Every endpoint derives the actor id from ``get_current_user`` and lets
``WorkspaceTableService`` resolve the database workspace/tenant scope.  No
request body, query parameter, or header can select a tenant or workspace.
"""

from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from core.database import get_db
from core.models import User
from core.workspace_table_models import (
    WorkspaceTable,
    WorkspaceTableColumn,
    WorkspaceTableCorrectionReceipt,
    WorkspaceTableRow,
    WorkspaceTableTriggerBinding,
    WorkspaceTableTriggerIntent,
)
from core.workspace_table_service import WorkspaceTableService
from core import workspace_table_trigger_activation as trigger_activation

try:  # matches api.board_routes; fallback keeps imports resilient in tests
    from core.auth import get_current_user
except Exception:  # pragma: no cover - import fallback
    from core.security_dependencies import get_current_user


router = APIRouter(prefix="/api/workspace-tables", tags=["workspace-tables"])


# --------------------------------------------------------------------------- #
# Request / response schemas
# --------------------------------------------------------------------------- #
class ColumnCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    name: str
    type: str = Field(alias="column_type")
    position: Optional[int] = None
    required: bool = False


class TableCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    description: Optional[str] = None
    columns: list[ColumnCreate] = Field(default_factory=list)


class ColumnRead(BaseModel):
    id: str
    table_id: str
    workspace_id: str
    tenant_id: str
    name: str
    type: str
    column_type: str
    position: int
    required: bool
    created_at: Any
    updated_at: Any


class TableRead(BaseModel):
    id: str
    workspace_id: str
    tenant_id: str
    name: str
    description: Optional[str] = None
    version_id: int
    created_by_user_id: Optional[str] = None
    updated_by_user_id: Optional[str] = None
    created_at: Any
    updated_at: Any
    columns: list[ColumnRead] = Field(default_factory=list)


class RowCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data: dict[str, Any] = Field(default_factory=dict)


class RowUpdate(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    expected_revision: Optional[int] = None
    data: Optional[dict[str, Any]] = None
    values: Optional[dict[str, Any]] = None
    patch: Optional[dict[str, Any]] = None
    reason: Optional[str] = None


class RowDelete(BaseModel):
    model_config = ConfigDict(extra="ignore")

    expected_revision: Optional[int] = None
    reason: Optional[str] = None


class RowRead(BaseModel):
    id: str
    table_id: str
    workspace_id: str
    tenant_id: str
    revision: int
    data: dict[str, Any]
    created_by_user_id: Optional[str] = None
    updated_by_user_id: Optional[str] = None
    created_at: Any
    updated_at: Any


class ReceiptRead(BaseModel):
    id: str
    workspace_id: str
    tenant_id: str
    table_id: str
    row_id: str
    action: str
    event_type: str
    source: str
    actor_user_id: Optional[str] = None
    reason: Optional[str] = None
    before_state: Optional[dict[str, Any]] = None
    after_state: Optional[dict[str, Any]] = None
    before_revision: Optional[int] = None
    after_revision: Optional[int] = None
    created_at: Any


class TriggerIntentRead(BaseModel):
    id: str
    workspace_id: str
    tenant_id: str
    table_id: str
    row_id: str
    receipt_id: str
    binding_id: Optional[str] = None
    event_type: str
    source: str
    actor_user_id: Optional[str] = None
    status: str
    idempotency_key: str
    payload_json: dict[str, Any]
    attempts: int
    created_at: Any
    delivered_at: Any = None


class BindingCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    workflow_id: str
    trigger_node_id: Optional[str] = None
    node_id: Optional[str] = None
    event_type: str


class BindingTransition(BaseModel):
    model_config = ConfigDict(extra="ignore")

    expected_revision: Optional[int] = None


class BindingStateUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool
    expected_revision: Optional[int] = None


class BindingRead(BaseModel):
    id: str
    workspace_id: str
    tenant_id: str
    table_id: str
    owner_user_id: str
    workflow_id: str
    trigger_node_id: str
    event_type: str
    enabled: bool
    revision: int
    created_at: Any
    updated_at: Any


# --------------------------------------------------------------------------- #
# Serializers / helpers
# --------------------------------------------------------------------------- #
def _service(db: Session, current_user: User) -> WorkspaceTableService:
    actor_id = getattr(current_user, "id", None)
    if not actor_id:
        raise HTTPException(status_code=401, detail="Authentication required")
    return WorkspaceTableService(db, actor_user_id=str(actor_id))


def _serialize_column(column: WorkspaceTableColumn) -> ColumnRead:
    return ColumnRead(
        id=str(column.id),
        table_id=str(column.table_id),
        workspace_id=str(column.workspace_id),
        tenant_id=str(column.tenant_id),
        name=column.name,
        type=column.column_type,
        column_type=column.column_type,
        position=int(column.position),
        required=bool(column.required),
        created_at=column.created_at,
        updated_at=column.updated_at,
    )


def _serialize_table(
    db: Session,
    table: WorkspaceTable,
    *,
    include_columns: bool = True,
) -> TableRead:
    columns: list[ColumnRead] = []
    if include_columns:
        columns = [
            _serialize_column(column)
            for column in db.query(WorkspaceTableColumn)
            .filter(
                WorkspaceTableColumn.table_id == table.id,
                WorkspaceTableColumn.workspace_id == table.workspace_id,
                WorkspaceTableColumn.tenant_id == table.tenant_id,
            )
            .order_by(
                WorkspaceTableColumn.position.asc(),
                WorkspaceTableColumn.created_at.asc(),
                WorkspaceTableColumn.id.asc(),
            )
            .all()
        ]
    return TableRead(
        id=str(table.id),
        workspace_id=str(table.workspace_id),
        tenant_id=str(table.tenant_id),
        name=table.name,
        description=table.description,
        version_id=int(table.version_id),
        created_by_user_id=table.created_by_user_id,
        updated_by_user_id=table.updated_by_user_id,
        created_at=table.created_at,
        updated_at=table.updated_at,
        columns=columns,
    )


def _serialize_row(row: WorkspaceTableRow) -> RowRead:
    return RowRead(
        id=str(row.id),
        table_id=str(row.table_id),
        workspace_id=str(row.workspace_id),
        tenant_id=str(row.tenant_id),
        revision=int(row.revision),
        data=dict(row.data_json or {}),
        created_by_user_id=row.created_by_user_id,
        updated_by_user_id=row.updated_by_user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _serialize_receipt(receipt: WorkspaceTableCorrectionReceipt) -> ReceiptRead:
    return ReceiptRead(
        id=str(receipt.id),
        workspace_id=str(receipt.workspace_id),
        tenant_id=str(receipt.tenant_id),
        table_id=str(receipt.table_id),
        row_id=str(receipt.row_id),
        action=receipt.action,
        event_type=receipt.event_type,
        source=receipt.source,
        actor_user_id=receipt.actor_user_id,
        reason=receipt.reason,
        before_state=receipt.before_state,
        after_state=receipt.after_state,
        before_revision=receipt.before_revision,
        after_revision=receipt.after_revision,
        created_at=receipt.created_at,
    )


def _serialize_intent(intent: WorkspaceTableTriggerIntent) -> TriggerIntentRead:
    return TriggerIntentRead(
        id=str(intent.id),
        workspace_id=str(intent.workspace_id),
        tenant_id=str(intent.tenant_id),
        table_id=str(intent.table_id),
        row_id=str(intent.row_id),
        receipt_id=str(intent.receipt_id),
        binding_id=intent.binding_id,
        event_type=intent.event_type,
        source=intent.source,
        actor_user_id=intent.actor_user_id,
        status=intent.status,
        idempotency_key=intent.idempotency_key,
        payload_json=dict(intent.payload_json or {}),
        attempts=int(intent.attempts),
        created_at=intent.created_at,
        delivered_at=intent.delivered_at,
    )


def _serialize_binding(binding: WorkspaceTableTriggerBinding) -> BindingRead:
    return BindingRead(
        id=str(binding.id),
        workspace_id=str(binding.workspace_id),
        tenant_id=str(binding.tenant_id),
        table_id=str(binding.table_id),
        owner_user_id=str(binding.owner_user_id),
        workflow_id=str(binding.workflow_id),
        trigger_node_id=str(binding.trigger_node_id),
        event_type=str(binding.event_type),
        enabled=bool(binding.enabled),
        revision=int(binding.revision),
        created_at=binding.created_at,
        updated_at=binding.updated_at,
    )


def _resolve_expected_revision(
    payload_revision: Optional[int],
    query_revision: Optional[int],
    if_match: Optional[str],
) -> int:
    for candidate in (payload_revision, query_revision):
        if candidate is not None:
            return candidate
    if if_match:
        token = if_match.strip()
        if token.startswith("W/"):
            token = token[2:].strip()
        token = token.strip('"')
        try:
            return int(token)
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail={"error": "validation_error", "field": "expected_revision", "message": "invalid If-Match revision"},
            ) from exc
    raise HTTPException(
        status_code=422,
        detail={"error": "validation_error", "field": "expected_revision", "message": "expected_revision is required"},
    )


# --------------------------------------------------------------------------- #
# Tables
# --------------------------------------------------------------------------- #
@router.post("", response_model=TableRead, status_code=201)
async def create_table(
    payload: TableCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    columns = [
        {
            "name": column.name,
            "type": column.type,
            "position": column.position,
            "required": column.required,
        }
        for column in payload.columns
    ]
    table = service.create_table(
        payload.name,
        description=payload.description,
        columns=columns,
    )
    return _serialize_table(db, table)


@router.get("", response_model=list[TableRead])
async def list_tables(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    return [_serialize_table(db, table) for table in service.list_tables()]


@router.get("/{table_id}", response_model=TableRead)
async def get_table(
    table_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    table = service.get_table(table_id)
    return _serialize_table(db, table)


# --------------------------------------------------------------------------- #
# Columns
# --------------------------------------------------------------------------- #
@router.post("/{table_id}/columns", response_model=ColumnRead, status_code=201)
async def create_column(
    table_id: str,
    payload: ColumnCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    column = service.create_column(
        table_id,
        payload.name,
        payload.type,
        position=payload.position,
        required=payload.required,
    )
    return _serialize_column(column)


@router.get("/{table_id}/columns", response_model=list[ColumnRead])
async def list_columns(
    table_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    return [_serialize_column(column) for column in service.list_columns(table_id)]


@router.get("/{table_id}/columns/{column_id}", response_model=ColumnRead)
async def get_column(
    table_id: str,
    column_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    return _serialize_column(service.get_column(table_id, column_id))


# --------------------------------------------------------------------------- #
# Rows
# --------------------------------------------------------------------------- #
@router.post("/{table_id}/rows", response_model=RowRead, status_code=201)
async def create_row(
    table_id: str,
    payload: RowCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    row = service.create_row(table_id, payload.data, source="api")
    return _serialize_row(row)


@router.get("/{table_id}/rows", response_model=list[RowRead])
async def list_rows(
    table_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    return [_serialize_row(row) for row in service.list_rows(table_id)]


@router.get("/{table_id}/rows/{row_id}", response_model=RowRead)
async def get_row(
    table_id: str,
    row_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    return _serialize_row(service.get_row(table_id, row_id))


@router.patch("/{table_id}/rows/{row_id}", response_model=RowRead)
@router.put("/{table_id}/rows/{row_id}", response_model=RowRead)
async def update_row(
    table_id: str,
    row_id: str,
    payload: RowUpdate,
    expected_revision: Optional[int] = Query(default=None),
    if_match: Optional[str] = Header(default=None, alias="If-Match"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    expected = _resolve_expected_revision(
        payload.expected_revision, expected_revision, if_match
    )
    incoming = payload.data
    if incoming is None:
        incoming = payload.values if payload.values is not None else payload.patch
    if incoming is None:
        incoming = {}
    row = service.update_row(
        table_id,
        row_id,
        expected,
        incoming,
        source="api",
        reason=payload.reason,
    )
    return _serialize_row(row)


@router.delete("/{table_id}/rows/{row_id}", status_code=204)
async def delete_row(
    table_id: str,
    row_id: str,
    payload: Optional[RowDelete] = Body(default=None),
    expected_revision: Optional[int] = Query(default=None),
    if_match: Optional[str] = Header(default=None, alias="If-Match"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    expected = _resolve_expected_revision(
        payload.expected_revision if payload is not None else None,
        expected_revision,
        if_match,
    )
    service.delete_row(
        table_id,
        row_id,
        expected,
        source="api",
        reason=payload.reason if payload is not None else None,
    )
    return Response(status_code=204)


# --------------------------------------------------------------------------- #
# Correction receipts / history
# --------------------------------------------------------------------------- #
@router.get("/{table_id}/receipts", response_model=list[ReceiptRead])
async def list_receipts(
    table_id: str,
    row_id: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    return [
        _serialize_receipt(receipt)
        for receipt in service.list_receipts(table_id, row_id=row_id)
    ]


@router.get("/{table_id}/receipts/{receipt_id}", response_model=ReceiptRead)
async def get_receipt(
    table_id: str,
    receipt_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    return _serialize_receipt(service.get_receipt(table_id, receipt_id))


@router.get("/{table_id}/rows/{row_id}/receipts", response_model=list[ReceiptRead])
async def list_row_receipts(
    table_id: str,
    row_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    return [
        _serialize_receipt(receipt)
        for receipt in service.list_row_receipts(table_id, row_id)
    ]


# --------------------------------------------------------------------------- #
# Trigger intents (read-only; no dispatch in this slice)
# --------------------------------------------------------------------------- #
@router.get("/{table_id}/intents", response_model=list[TriggerIntentRead])
async def list_trigger_intents(
    table_id: str,
    row_id: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    return [
        _serialize_intent(intent)
        for intent in service.list_trigger_intents(table_id, row_id=row_id)
    ]


# --------------------------------------------------------------------------- #
# Trigger bindings (explicit activation only; no dispatch in this slice)
# --------------------------------------------------------------------------- #
@router.post("/{table_id}/bindings", response_model=BindingRead, status_code=201)
async def create_trigger_binding(
    table_id: str,
    payload: BindingCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    binding = await trigger_activation.create_disabled_trigger_binding(
        service,
        table_id=table_id,
        workflow_id=payload.workflow_id,
        trigger_node_id=payload.trigger_node_id,
        node_id=payload.node_id,
        event_type=payload.event_type,
        user=current_user,
    )
    return _serialize_binding(binding)


@router.get("/{table_id}/bindings", response_model=list[BindingRead])
async def list_trigger_bindings(
    table_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    return [
        _serialize_binding(binding)
        for binding in service.list_bindings(table_id)
    ]


@router.get("/{table_id}/bindings/{binding_id}", response_model=BindingRead)
async def get_trigger_binding(
    table_id: str,
    binding_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    return _serialize_binding(service.get_binding(table_id, binding_id))


@router.post("/{table_id}/bindings/{binding_id}/enable", response_model=BindingRead)
async def enable_trigger_binding(
    table_id: str,
    binding_id: str,
    payload: Optional[BindingTransition] = Body(default=None),
    expected_revision: Optional[int] = Query(default=None),
    if_match: Optional[str] = Header(default=None, alias="If-Match"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    expected = _resolve_expected_revision(
        payload.expected_revision if payload is not None else None,
        expected_revision,
        if_match,
    )
    binding = await trigger_activation.enable_trigger_binding(
        service,
        table_id=table_id,
        binding_id=binding_id,
        expected_revision=expected,
        user=current_user,
    )
    return _serialize_binding(binding)


@router.post("/{table_id}/bindings/{binding_id}/disable", response_model=BindingRead)
async def disable_trigger_binding(
    table_id: str,
    binding_id: str,
    payload: Optional[BindingTransition] = Body(default=None),
    expected_revision: Optional[int] = Query(default=None),
    if_match: Optional[str] = Header(default=None, alias="If-Match"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    expected = _resolve_expected_revision(
        payload.expected_revision if payload is not None else None,
        expected_revision,
        if_match,
    )
    binding = trigger_activation.disable_trigger_binding(
        service,
        table_id=table_id,
        binding_id=binding_id,
        expected_revision=expected,
        user=current_user,
    )
    return _serialize_binding(binding)


@router.patch("/{table_id}/bindings/{binding_id}", response_model=BindingRead)
@router.put("/{table_id}/bindings/{binding_id}", response_model=BindingRead)
async def update_trigger_binding_state(
    table_id: str,
    binding_id: str,
    payload: BindingStateUpdate,
    expected_revision: Optional[int] = Query(default=None),
    if_match: Optional[str] = Header(default=None, alias="If-Match"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    service = _service(db, current_user)
    expected = _resolve_expected_revision(
        payload.expected_revision,
        expected_revision,
        if_match,
    )
    if payload.enabled:
        binding = await trigger_activation.enable_trigger_binding(
            service,
            table_id=table_id,
            binding_id=binding_id,
            expected_revision=expected,
            user=current_user,
        )
    else:
        binding = trigger_activation.disable_trigger_binding(
            service,
            table_id=table_id,
            binding_id=binding_id,
            expected_revision=expected,
            user=current_user,
        )
    return _serialize_binding(binding)
