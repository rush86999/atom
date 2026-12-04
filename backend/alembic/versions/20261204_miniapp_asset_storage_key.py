"""Bind a published MiniApp asset to its immutable storage key."""

from alembic import op
import sqlalchemy as sa

revision = "20261204_miniapp_asset_storage_key"
down_revision = "20261121_canvas_grade_runs"
branch_labels = None
depends_on = None


def upgrade():
    columns = sa.inspect(op.get_bind()).get_columns("mini_app_assets")
    if not any(column["name"] == "storage_key" for column in columns):
        op.add_column("mini_app_assets", sa.Column("storage_key", sa.String(500), nullable=True))


def downgrade():
    assets = sa.table("mini_app_assets", sa.column("storage_key"))
    if op.get_bind().execute(
        sa.select(assets.c.storage_key).where(assets.c.storage_key.is_not(None)).limit(1)
    ).first():
        raise RuntimeError("Cannot downgrade while published mini-app asset generations exist")
    with op.batch_alter_table("mini_app_assets") as batch:
        batch.drop_column("storage_key")
