"""Add explicit workspace Table row-trigger bindings.

Successor to 20261219_workspace_table_effects. Bindings start disabled and
carry a durable revision; pending trigger intents also record the binding
revision they were generated from so later edits or disabling can stop an
older delivery. No dispatcher is introduced here.
"""

from alembic import op
import sqlalchemy as sa

revision = "20261219_table_bindings"
down_revision = "20261219_workspace_table_effects"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("workspace_table_bindings"):
        op.create_table(
            "workspace_table_bindings",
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
            sa.Column("owner_user_id", sa.String(64), nullable=False),
            sa.Column("workflow_id", sa.String(180), nullable=False),
            sa.Column("trigger_node_id", sa.String(180), nullable=False),
            sa.Column("event_type", sa.String(64), nullable=False),
            sa.Column(
                "enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column(
                "revision",
                sa.Integer(),
                nullable=False,
                server_default="1",
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )
        for column_name in (
            "workspace_id",
            "tenant_id",
            "table_id",
            "owner_user_id",
            "workflow_id",
            "trigger_node_id",
            "event_type",
            "enabled",
        ):
            op.create_index(
                f"ix_workspace_table_bindings_{column_name}",
                "workspace_table_bindings",
                [column_name],
            )
        op.create_index(
            "ix_workspace_table_bindings_scope",
            "workspace_table_bindings",
            ["workspace_id", "tenant_id", "table_id"],
        )

    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("workspace_table_trigger_intents"):
        intent_columns = {
            column["name"]
            for column in inspector.get_columns("workspace_table_trigger_intents")
        }
        if "binding_revision" not in intent_columns:
            op.add_column(
                "workspace_table_trigger_intents",
                sa.Column("binding_revision", sa.Integer(), nullable=True),
            )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("workspace_table_trigger_intents"):
        intent_columns = {
            column["name"]
            for column in inspector.get_columns("workspace_table_trigger_intents")
        }
        if "binding_revision" in intent_columns:
            with op.batch_alter_table("workspace_table_trigger_intents") as batch_op:
                batch_op.drop_column("binding_revision")

    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("workspace_table_bindings"):
        op.drop_table("workspace_table_bindings")
