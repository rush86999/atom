"""Add nullable workspace ownership columns and indexes to marketing tables."""

from alembic import op
import sqlalchemy as sa

revision = "20261220_marketing_workspace"
down_revision = "20261218_user_preferences"
branch_labels = None
depends_on = None

TABLE_NAMES = (
    "marketing_channels",
    "marketing_ad_spend",
    "marketing_attribution_events",
)
WORKSPACE_COLUMN = "workspace_id"


def upgrade():
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table_name in TABLE_NAMES:
        inspector = sa.inspect(bind)
        if not inspector.has_table(table_name):
            raise RuntimeError(f"Required marketing table is missing: {table_name}")

        existing_columns = {
            column["name"] for column in inspector.get_columns(table_name)
        }
        if WORKSPACE_COLUMN not in existing_columns:
            op.add_column(
                table_name,
                sa.Column(WORKSPACE_COLUMN, sa.String(), nullable=True),
            )
            op.create_foreign_key(
                f"fk_{table_name}_workspace_id", table_name, "workspaces",
                [WORKSPACE_COLUMN], ["id"],
            )
            inspector = sa.inspect(bind)

        existing_indexes = inspector.get_indexes(table_name)
        index_name = f"ix_{table_name}_{WORKSPACE_COLUMN}"
        existing_index_names = {
            index["name"] for index in existing_indexes if index.get("name")
        }
        existing_index_columns = {
            tuple(index.get("column_names") or ()) for index in existing_indexes
        }
        if (
            index_name in existing_index_names
            or (WORKSPACE_COLUMN,) in existing_index_columns
        ):
            continue
        op.create_index(index_name, table_name, [WORKSPACE_COLUMN], unique=False)


def downgrade():
    # Ownership may be populated after upgrade, so downgrading must not drop the
    # columns or indexes.
    pass
