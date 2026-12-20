"""Create durable workspace-scoped Automation Tables storage.

This revision intentionally extends the current workspace branch only:
parent is 20261207_component_workspace (no merge of the other existing heads).
"""

from alembic import op
import sqlalchemy as sa

revision = "20261219_workspace_tables"
down_revision = "20261207_component_workspace"
branch_labels = None
depends_on = None


def _has_table(inspector, name: str) -> bool:
    return inspector.has_table(name)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not _has_table(inspector, "workspace_tables"):
        op.create_table(
            "workspace_tables",
            sa.Column("id", sa.String(36), primary_key=True, nullable=False),
            sa.Column(
                "workspace_id",
                sa.String(36),
                sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "tenant_id",
                sa.String(36),
                sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("version_id", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("created_by_user_id", sa.String(64), nullable=True),
            sa.Column("updated_by_user_id", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_workspace_tables_workspace_id", "workspace_tables", ["workspace_id"])
        op.create_index("ix_workspace_tables_tenant_id", "workspace_tables", ["tenant_id"])
        op.create_index("ix_workspace_tables_scope", "workspace_tables", ["workspace_id", "tenant_id"])

    if not _has_table(inspector, "workspace_table_columns"):
        op.create_table(
            "workspace_table_columns",
            sa.Column("id", sa.String(36), primary_key=True, nullable=False),
            sa.Column(
                "table_id",
                sa.String(36),
                sa.ForeignKey("workspace_tables.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "workspace_id",
                sa.String(36),
                sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "tenant_id",
                sa.String(36),
                sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("column_type", sa.String(32), nullable=False),
            sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("table_id", "name", name="uq_workspace_table_column_name"),
        )
        op.create_index("ix_workspace_table_columns_table_id", "workspace_table_columns", ["table_id"])
        op.create_index("ix_workspace_table_columns_workspace_id", "workspace_table_columns", ["workspace_id"])
        op.create_index("ix_workspace_table_columns_tenant_id", "workspace_table_columns", ["tenant_id"])
        op.create_index(
            "ix_workspace_table_columns_scope",
            "workspace_table_columns",
            ["workspace_id", "tenant_id", "table_id"],
        )

    if not _has_table(inspector, "workspace_table_rows"):
        op.create_table(
            "workspace_table_rows",
            sa.Column("id", sa.String(36), primary_key=True, nullable=False),
            sa.Column(
                "table_id",
                sa.String(36),
                sa.ForeignKey("workspace_tables.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "workspace_id",
                sa.String(36),
                sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "tenant_id",
                sa.String(36),
                sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("data_json", sa.JSON(), nullable=False),
            sa.Column("created_by_user_id", sa.String(64), nullable=True),
            sa.Column("updated_by_user_id", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_workspace_table_rows_table_id", "workspace_table_rows", ["table_id"])
        op.create_index("ix_workspace_table_rows_workspace_id", "workspace_table_rows", ["workspace_id"])
        op.create_index("ix_workspace_table_rows_tenant_id", "workspace_table_rows", ["tenant_id"])
        op.create_index(
            "ix_workspace_table_rows_scope",
            "workspace_table_rows",
            ["workspace_id", "tenant_id", "table_id"],
        )

    if not _has_table(inspector, "workspace_table_correction_receipts"):
        op.create_table(
            "workspace_table_correction_receipts",
            sa.Column("id", sa.String(36), primary_key=True, nullable=False),
            sa.Column(
                "workspace_id",
                sa.String(36),
                sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "tenant_id",
                sa.String(36),
                sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "table_id",
                sa.String(36),
                sa.ForeignKey("workspace_tables.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("row_id", sa.String(36), nullable=False),
            sa.Column("action", sa.String(32), nullable=False),
            sa.Column("event_type", sa.String(64), nullable=False),
            sa.Column("source", sa.String(64), nullable=False, server_default="api"),
            sa.Column("actor_user_id", sa.String(64), nullable=True),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("before_state", sa.JSON(), nullable=True),
            sa.Column("after_state", sa.JSON(), nullable=True),
            sa.Column("before_revision", sa.Integer(), nullable=True),
            sa.Column("after_revision", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index(
            "ix_workspace_table_correction_receipts_workspace_id",
            "workspace_table_correction_receipts",
            ["workspace_id"],
        )
        op.create_index(
            "ix_workspace_table_correction_receipts_tenant_id",
            "workspace_table_correction_receipts",
            ["tenant_id"],
        )
        op.create_index(
            "ix_workspace_table_correction_receipts_table_id",
            "workspace_table_correction_receipts",
            ["table_id"],
        )
        op.create_index(
            "ix_workspace_table_correction_receipts_row_id",
            "workspace_table_correction_receipts",
            ["row_id"],
        )
        op.create_index(
            "ix_workspace_table_correction_receipts_created_at",
            "workspace_table_correction_receipts",
            ["created_at"],
        )
        op.create_index(
            "ix_workspace_table_receipts_scope",
            "workspace_table_correction_receipts",
            ["workspace_id", "tenant_id", "table_id", "row_id", "created_at"],
        )

    if not _has_table(inspector, "workspace_table_trigger_intents"):
        op.create_table(
            "workspace_table_trigger_intents",
            sa.Column("id", sa.String(36), primary_key=True, nullable=False),
            sa.Column(
                "workspace_id",
                sa.String(36),
                sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "tenant_id",
                sa.String(36),
                sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "table_id",
                sa.String(36),
                sa.ForeignKey("workspace_tables.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("row_id", sa.String(36), nullable=False),
            sa.Column(
                "receipt_id",
                sa.String(36),
                sa.ForeignKey("workspace_table_correction_receipts.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("binding_id", sa.String(128), nullable=True),
            sa.Column("event_type", sa.String(64), nullable=False),
            sa.Column("source", sa.String(64), nullable=False, server_default="api"),
            sa.Column("actor_user_id", sa.String(64), nullable=True),
            sa.Column("status", sa.String(32), nullable=False, server_default="unbound"),
            sa.Column("idempotency_key", sa.String(255), nullable=False),
            sa.Column("payload_json", sa.JSON(), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint(
                "idempotency_key",
                name="uq_workspace_table_trigger_intent_idempotency",
            ),
        )
        op.create_index(
            "ix_workspace_table_trigger_intents_workspace_id",
            "workspace_table_trigger_intents",
            ["workspace_id"],
        )
        op.create_index(
            "ix_workspace_table_trigger_intents_tenant_id",
            "workspace_table_trigger_intents",
            ["tenant_id"],
        )
        op.create_index(
            "ix_workspace_table_trigger_intents_table_id",
            "workspace_table_trigger_intents",
            ["table_id"],
        )
        op.create_index(
            "ix_workspace_table_trigger_intents_row_id",
            "workspace_table_trigger_intents",
            ["row_id"],
        )
        op.create_index(
            "ix_workspace_table_trigger_intents_binding_id",
            "workspace_table_trigger_intents",
            ["binding_id"],
        )
        op.create_index(
            "ix_workspace_table_trigger_intents_status",
            "workspace_table_trigger_intents",
            ["status"],
        )
        op.create_index(
            "ix_workspace_table_trigger_intents_created_at",
            "workspace_table_trigger_intents",
            ["created_at"],
        )
        op.create_index(
            "ix_workspace_table_trigger_intents_scope",
            "workspace_table_trigger_intents",
            ["workspace_id", "tenant_id", "table_id", "status"],
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table_name in (
        "workspace_table_trigger_intents",
        "workspace_table_correction_receipts",
        "workspace_table_rows",
        "workspace_table_columns",
        "workspace_tables",
    ):
        if inspector.has_table(table_name):
            op.drop_table(table_name)
