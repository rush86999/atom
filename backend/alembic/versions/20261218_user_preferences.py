"""Ensure the user_preferences table exists on already-stamped installations."""

from alembic import op
import sqlalchemy as sa

revision = "20261218_user_preferences"
down_revision = "20261207_component_workspace"
branch_labels = None
depends_on = None

TABLE_NAME = "user_preferences"
UNIQUE_CONSTRAINT_NAME = "uix_user_workspace_key"
UNIQUE_COLUMNS = ("user_id", "workspace_id", "key")
INDEXES = (
    ("ix_user_preferences_user_id", "user_id"),
    ("ix_user_preferences_workspace_id", "workspace_id"),
)


def _has_unique_constraint(inspector):
    expected_columns = set(UNIQUE_COLUMNS)
    for constraint in inspector.get_unique_constraints(TABLE_NAME):
        if constraint.get("name") == UNIQUE_CONSTRAINT_NAME:
            return True
        if set(constraint.get("column_names") or ()) == expected_columns:
            return True

    for index in inspector.get_indexes(TABLE_NAME):
        if (
            index.get("unique")
            and set(index.get("column_names") or ()) == expected_columns
        ):
            return True

    return False


def _ensure_indexes(inspector):
    existing_indexes = inspector.get_indexes(TABLE_NAME)
    existing_names = {
        index["name"] for index in existing_indexes if index.get("name")
    }
    existing_columns = {
        tuple(index.get("column_names") or ()) for index in existing_indexes
    }

    for index_name, column_name in INDEXES:
        if index_name in existing_names or (column_name,) in existing_columns:
            continue
        op.create_index(index_name, TABLE_NAME, [column_name], unique=False)


def upgrade():
    inspector = sa.inspect(op.get_bind())

    if not inspector.has_table(TABLE_NAME):
        op.create_table(
            TABLE_NAME,
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("workspace_id", sa.String(), nullable=False),
            sa.Column("key", sa.String(), nullable=False),
            sa.Column("value", sa.Text(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=True,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=True,
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                *UNIQUE_COLUMNS,
                name=UNIQUE_CONSTRAINT_NAME,
            ),
        )
        inspector = sa.inspect(op.get_bind())

    if not _has_unique_constraint(inspector):
        with op.batch_alter_table(TABLE_NAME) as batch_op:
            batch_op.create_unique_constraint(
                UNIQUE_CONSTRAINT_NAME,
                list(UNIQUE_COLUMNS),
            )
        inspector = sa.inspect(op.get_bind())

    _ensure_indexes(inspector)


def downgrade():
    # Deployments may have created and populated this table independently of
    # this revision, so downgrading must not drop it or its data.
    pass
