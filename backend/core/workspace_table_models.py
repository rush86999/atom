from __future__ import annotations

"""Durable, workspace-scoped Automation Tables storage models.

Every domain row carries both ``workspace_id`` and ``tenant_id`` scope columns.
``tenant_id`` is only ever populated from the authenticated actor's database
workspace/tenant binding; it is never accepted from a caller.  Row mutations
increment ``revision`` through SQLAlchemy's mapper version counter and write a
before/after correction receipt plus a non-dispatched trigger intent in the
same transaction.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
)
from sqlalchemy.orm import relationship

from core.database import Base
from core.models import JSONColumn


def _new_id() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class WorkspaceTable(Base):
    """A named Automation Table owned by exactly one workspace/tenant scope."""

    __tablename__ = "workspace_tables"

    id = Column(String(36), primary_key=True, default=_new_id)
    workspace_id = Column(
        String(36),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id = Column(
        String(36),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    version_id = Column(Integer, nullable=False, default=1, server_default="1")
    created_by_user_id = Column(String(64), nullable=True)
    updated_by_user_id = Column(String(64), nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )

    columns = relationship(
        "WorkspaceTableColumn",
        back_populates="table",
        cascade="all, delete-orphan",
        order_by="WorkspaceTableColumn.position",
    )
    rows = relationship(
        "WorkspaceTableRow",
        back_populates="table",
        cascade="all, delete-orphan",
    )
    bindings = relationship(
        "WorkspaceTableTriggerBinding",
        back_populates="table",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index("ix_workspace_tables_scope", "workspace_id", "tenant_id"),
    )


class WorkspaceTableColumn(Base):
    """A typed column definition belonging to a workspace table."""

    __tablename__ = "workspace_table_columns"

    id = Column(String(36), primary_key=True, default=_new_id)
    table_id = Column(
        String(36),
        ForeignKey("workspace_tables.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    workspace_id = Column(
        String(36),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id = Column(
        String(36),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = Column(String(255), nullable=False)
    # Canonical simple UI types: text | number | checkbox | date.
    column_type = Column(String(32), nullable=False)
    position = Column(Integer, nullable=False, default=0)
    required = Column(Boolean, nullable=False, default=False)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )

    table = relationship("WorkspaceTable", back_populates="columns")

    __table_args__ = (
        UniqueConstraint("table_id", "name", name="uq_workspace_table_column_name"),
        Index(
            "ix_workspace_table_columns_scope",
            "workspace_id",
            "tenant_id",
            "table_id",
        ),
    )

    @property
    def type(self) -> str:
        return self.column_type


class WorkspaceTableRow(Base):
    """A row in a workspace table.

    ``revision`` is managed by SQLAlchemy as a mapper version column, so every
    UPDATE/DELETE carries ``WHERE revision = <expected>`` at the SQL boundary.
    A stale writer cannot overwrite a newer row even under races.
    """

    __tablename__ = "workspace_table_rows"

    id = Column(String(36), primary_key=True, default=_new_id)
    table_id = Column(
        String(36),
        ForeignKey("workspace_tables.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    workspace_id = Column(
        String(36),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id = Column(
        String(36),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    data_json = Column(JSONColumn, nullable=False, default=dict)
    created_by_user_id = Column(String(64), nullable=True)
    updated_by_user_id = Column(String(64), nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )

    table = relationship("WorkspaceTable", back_populates="rows")
    __mapper_args__ = {"version_id_col": revision}

    __table_args__ = (
        Index(
            "ix_workspace_table_rows_scope",
            "workspace_id",
            "tenant_id",
            "table_id",
        ),
    )

    @property
    def data(self) -> dict:
        return dict(self.data_json or {})


class WorkspaceTableCorrectionReceipt(Base):
    """Append-only before/after receipt for every row mutation.

    Receipts have no update/delete service path.  The ORM listeners below also
    refuse mutation so correction history cannot be silently rewritten.
    """

    __tablename__ = "workspace_table_correction_receipts"

    id = Column(String(36), primary_key=True, default=_new_id)
    workspace_id = Column(
        String(36),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id = Column(
        String(36),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    table_id = Column(
        String(36),
        ForeignKey("workspace_tables.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Deliberately not a FK to workspace_table_rows: history survives deletes.
    row_id = Column(String(36), nullable=False, index=True)
    action = Column(String(32), nullable=False)  # create | update | delete
    event_type = Column(String(64), nullable=False)  # row_created | row_updated | row_deleted
    source = Column(String(64), nullable=False, default="api")
    actor_user_id = Column(String(64), nullable=True)
    reason = Column(Text, nullable=True)
    before_state = Column(JSONColumn, nullable=True)
    after_state = Column(JSONColumn, nullable=True)
    before_revision = Column(Integer, nullable=True)
    after_revision = Column(Integer, nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
        index=True,
    )

    __table_args__ = (
        Index(
            "ix_workspace_table_receipts_scope",
            "workspace_id",
            "tenant_id",
            "table_id",
            "row_id",
            "created_at",
        ),
    )


@event.listens_for(WorkspaceTableCorrectionReceipt, "before_update")
@event.listens_for(WorkspaceTableCorrectionReceipt, "before_delete")
def _refuse_receipt_mutation(mapper, connection, target):  # pragma: no cover - guard
    raise ValueError("workspace table correction receipts are append-only")


class WorkspaceTableTriggerIntent(Base):
    """Durable placeholder for later row-trigger delivery.

    This slice intentionally does not dispatch anything.  Each row mutation
    records one intent in the same transaction as its correction receipt.  A
    manual change without an enabled trigger binding is stored as ``unbound``;
    a future workflow binding can pass a binding id to create a ``pending``
    intent whose unique ``idempotency_key`` lets a future dispatcher claim it
    exactly once.  No worker/dispatcher is started here.
    """

    __tablename__ = "workspace_table_trigger_intents"

    id = Column(String(36), primary_key=True, default=_new_id)
    workspace_id = Column(
        String(36),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id = Column(
        String(36),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    table_id = Column(
        String(36),
        ForeignKey("workspace_tables.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    row_id = Column(String(36), nullable=False, index=True)
    receipt_id = Column(
        String(36),
        ForeignKey("workspace_table_correction_receipts.id", ondelete="CASCADE"),
        nullable=False,
    )
    binding_id = Column(String(128), nullable=True, index=True)
    binding_revision = Column(Integer, nullable=True)
    event_type = Column(String(64), nullable=False)
    source = Column(String(64), nullable=False, default="api")
    actor_user_id = Column(String(64), nullable=True)
    status = Column(String(32), nullable=False, default="unbound", index=True)
    idempotency_key = Column(String(255), nullable=False)
    payload_json = Column(JSONColumn, nullable=False, default=dict)
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(Text, nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
        index=True,
    )
    delivered_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "idempotency_key",
            name="uq_workspace_table_trigger_intent_idempotency",
        ),
        Index(
            "ix_workspace_table_trigger_intents_scope",
            "workspace_id",
            "tenant_id",
            "table_id",
            "status",
        ),
    )


class WorkspaceTableTriggerBinding(Base):
    """Explicit, workspace-scoped row-trigger binding for one table.

    A binding records which workflow trigger node should eventually receive
    matching row mutation events.  New bindings always start disabled and
    carry a mapper-managed ``revision``; each pending intent snapshots that
    revision so later edits or disabling can stop an older delivery.
    """

    __tablename__ = "workspace_table_bindings"

    id = Column(String(36), primary_key=True, default=_new_id)
    workspace_id = Column(
        String(36),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id = Column(
        String(36),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    table_id = Column(
        String(36),
        ForeignKey("workspace_tables.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    owner_user_id = Column(String(64), nullable=False, index=True)
    workflow_id = Column(String(180), nullable=False, index=True)
    trigger_node_id = Column(String(180), nullable=False, index=True)
    event_type = Column(String(64), nullable=False, index=True)
    enabled = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
        index=True,
    )
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )

    table = relationship("WorkspaceTable", back_populates="bindings")
    __mapper_args__ = {"version_id_col": revision}

    @property
    def owner_id(self) -> str:
        return self.owner_user_id

    @property
    def created_by_user_id(self) -> str:
        return self.owner_user_id

    __table_args__ = (
        Index(
            "ix_workspace_table_bindings_scope",
            "workspace_id",
            "tenant_id",
            "table_id",
        ),
    )


class WorkspaceTableWorkflowEffect(Base):
    """Durable idempotency identity for one workflow-created table row.

    The effect is written in the same transaction as the row, correction
    receipt and trigger intent. Its uniqueness key binds the trusted
    tenant/workspace/user/execution/step identity to one canonical typed
    effect, so replaying a committed workflow step returns the original row
    result without creating another row or receipt.
    """

    __tablename__ = "workspace_table_workflow_effects"

    id = Column(String(36), primary_key=True, default=_new_id)
    workspace_id = Column(
        String(36),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id = Column(
        String(36),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    actor_user_id = Column(String(64), nullable=False, index=True)
    execution_id = Column(String(180), nullable=False, index=True)
    step_id = Column(String(180), nullable=False, index=True)
    table_id = Column(
        String(36),
        ForeignKey("workspace_tables.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    row_id = Column(String(36), nullable=False, index=True)
    receipt_id = Column(String(36), nullable=False, index=True)
    action = Column(String(32), nullable=False)
    effect_digest = Column(String(64), nullable=False)
    effect_material_json = Column(JSONColumn, nullable=False)
    result_json = Column(JSONColumn, nullable=False)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
        index=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "workspace_id",
            "actor_user_id",
            "execution_id",
            "step_id",
            name="uq_workspace_table_workflow_effect_identity",
        ),
        Index(
            "ix_workspace_table_workflow_effects_scope",
            "workspace_id",
            "tenant_id",
            "table_id",
        ),
    )

    @property
    def user_id(self) -> str:
        return self.actor_user_id


# Friendly aliases for callers that use the shorter receipt/intent names.
WorkspaceTableReceipt = WorkspaceTableCorrectionReceipt
WorkspaceTableIntent = WorkspaceTableTriggerIntent
WorkspaceTableDeliveryIntent = WorkspaceTableTriggerIntent
WorkspaceTableEffect = WorkspaceTableWorkflowEffect
WorkspaceTableBinding = WorkspaceTableTriggerBinding
WorkspaceTableRowTriggerBinding = WorkspaceTableTriggerBinding
