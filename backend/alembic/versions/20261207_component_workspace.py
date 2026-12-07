"""Record the creation workspace on custom components."""

from alembic import op
import sqlalchemy as sa

revision = "20261207_component_workspace"
down_revision = "20261204_miniapp_asset_key"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("custom_components"):
        columns = {column["name"] for column in inspector.get_columns("custom_components")}
        if "workspace_id" not in columns:
            op.add_column("custom_components", sa.Column("workspace_id", sa.String(255)))


def downgrade():
    # The column also exists on a legacy schema. Retain its source data.
    pass
