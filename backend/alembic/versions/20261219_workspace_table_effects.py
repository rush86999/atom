"""Add durable workflow effect identity for Automation Tables row writes.

Successor to 20261219_workspace_tables. The PR 1713 migration is intentionally
left untouched. This revision adds the durable per-execution/step effect record
used to replay committed workflow row-create actions idempotently.
"""

from alembic import op
import sqlalchemy as sa

revision = "20261219_workspace_table_effects"
down_revision = "20261219_workspace_tables"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("workspace_table_workflow_effects"):
        op.create_table(
            "workspace_table_workflow_effects",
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
            sa.Column("actor_user_id", sa.String(64), nullable=False),
            sa.Column("execution_id", sa.String(180), nullable=False),
            sa.Column("step_id", sa.String(180), nullable=False),
            sa.Column(
                "table_id",
                sa.String(36),
                sa.ForeignKey("workspace_tables.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("row_id", sa.String(36), nullable=False),
            sa.Column("receipt_id", sa.String(36), nullable=False),
            sa.Column("action", sa.String(32), nullable=False),
            sa.Column("effect_digest", sa.String(64), nullable=False),
            sa.Column("effect_material_json", sa.JSON(), nullable=False),
            sa.Column("result_json", sa.JSON(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.UniqueConstraint(
                "tenant_id",
                "workspace_id",
                "actor_user_id",
                "execution_id",
                "step_id",
                name="uq_workspace_table_workflow_effect_identity",
            ),
        )
        op.create_index(
            "ix_workspace_table_workflow_effects_workspace_id",
            "workspace_table_workflow_effects",
            ["workspace_id"],
        )
        op.create_index(
            "ix_workspace_table_workflow_effects_tenant_id",
            "workspace_table_workflow_effects",
            ["tenant_id"],
        )
        op.create_index(
            "ix_workspace_table_workflow_effects_actor_user_id",
            "workspace_table_workflow_effects",
            ["actor_user_id"],
        )
        op.create_index(
            "ix_workspace_table_workflow_effects_execution_id",
            "workspace_table_workflow_effects",
            ["execution_id"],
        )
        op.create_index(
            "ix_workspace_table_workflow_effects_step_id",
            "workspace_table_workflow_effects",
            ["step_id"],
        )
        op.create_index(
            "ix_workspace_table_workflow_effects_table_id",
            "workspace_table_workflow_effects",
            ["table_id"],
        )
        op.create_index(
            "ix_workspace_table_workflow_effects_row_id",
            "workspace_table_workflow_effects",
            ["row_id"],
        )
        op.create_index(
            "ix_workspace_table_workflow_effects_receipt_id",
            "workspace_table_workflow_effects",
            ["receipt_id"],
        )
        op.create_index(
            "ix_workspace_table_workflow_effects_created_at",
            "workspace_table_workflow_effects",
            ["created_at"],
        )
        op.create_index(
            "ix_workspace_table_workflow_effects_scope",
            "workspace_table_workflow_effects",
            ["workspace_id", "tenant_id", "table_id"],
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("workspace_table_workflow_effects"):
        op.drop_table("workspace_table_workflow_effects")
