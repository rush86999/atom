"""Add workflow model qualification evidence storage."""

from alembic import op
import sqlalchemy as sa

revision = "20261219_workflow_model_evidence"
down_revision = "20261207_component_workspace"
branch_labels = None
depends_on = None

TABLE_NAME = "workflow_model_qualification_evidence"
INDEX_NAME = "ix_workflow_model_qualification_evidence_lookup"
INDEX_COLUMNS = [
    "tenant_id",
    "workspace_id",
    "workflow_id",
    "classifier_step_id",
]


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table(TABLE_NAME):
        indexes = {index["name"] for index in inspector.get_indexes(TABLE_NAME)}
        if INDEX_NAME not in indexes:
            op.create_index(INDEX_NAME, TABLE_NAME, INDEX_COLUMNS)
        return

    op.create_table(
        TABLE_NAME,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            sa.String(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("workflow_id", sa.String(), nullable=False),
        sa.Column("definition_digest", sa.String(), nullable=False),
        sa.Column("classifier_step_id", sa.String(), nullable=False),
        sa.Column("task_scope_digest", sa.String(), nullable=False),
        sa.Column("benchmark_dataset_digest", sa.String(), nullable=False),
        sa.Column("rubric_version", sa.String(), nullable=False),
        sa.Column("contract_version", sa.String(), nullable=False),
        sa.Column("served_provider", sa.String(), nullable=False),
        sa.Column("served_route", sa.String(), nullable=False),
        sa.Column("served_model", sa.String(), nullable=False),
        sa.Column("served_model_build", sa.String(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accuracy", sa.Float(), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
    )
    op.create_index(INDEX_NAME, TABLE_NAME, INDEX_COLUMNS)


def downgrade():
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table(TABLE_NAME):
        op.drop_table(TABLE_NAME)
