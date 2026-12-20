"""Repair workspace Automation Tables schema omitted by fast initialization.

Fresh initialization is handled separately. Databases that were incorrectly
stamped at 20261219_table_bindings without the workspace table schema are
repaired here by replaying the frozen historical upgrade functions in their
actual chronological order. Each historical upgrade is guarded and only adds
missing objects, so existing schema and data remain untouched. Downgrade is a
no-op because the original migrations own this schema.
"""

from alembic import op

revision = "20261220_repair_workspace_tables"
down_revision = "20261219_table_bindings"
branch_labels = None
depends_on = None

# Chronological order matters: workspace_tables creates the trigger-intents
# table before table_bindings checks it for the binding_revision column.
_REPAIR_REVISIONS = (
    "20261219_workspace_tables",
    "20261219_workspace_table_effects",
    "20261219_table_bindings",
)


def _online_script_directory():
    migration_context = op.get_context()
    if getattr(migration_context, "as_sql", False):
        raise RuntimeError(
            "20261220_repair_workspace_tables requires an online migration"
        )

    script_directory = getattr(migration_context, "script", None)
    if script_directory is None:
        script_directory = getattr(migration_context, "script_directory", None)
    if script_directory is None:
        environment_context = getattr(migration_context, "environment_context", None)
        if environment_context is not None:
            script_directory = getattr(environment_context, "script", None)
            if script_directory is None:
                script_directory = getattr(
                    environment_context, "script_directory", None
                )
    if script_directory is None:
        raise RuntimeError(
            "Online migration context does not expose a ScriptDirectory"
        )
    return script_directory


def upgrade():
    script_directory = _online_script_directory()
    for revision_id in _REPAIR_REVISIONS:
        historical_revision = script_directory.get_revision(revision_id)
        if historical_revision is None:
            raise RuntimeError(f"Missing historical revision {revision_id}")
        historical_revision.module.upgrade()


def downgrade():
    # No-op: the original workspace table migrations own this schema.
    pass
