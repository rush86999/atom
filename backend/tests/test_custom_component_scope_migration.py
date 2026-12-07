"""Scope storage upgrades preserve historical component ownership."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
import sqlalchemy as sa


@pytest.mark.parametrize("has_workspace", [False, True])
def test_upgrade_preserves_existing_scope_or_leaves_it_unknown(has_workspace):
    path = Path(__file__).resolve().parents[1] / "alembic/versions/20261207_component_workspace.py"
    spec = spec_from_file_location("component_workspace_migration", path)
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as db:
        scope_column = ", workspace_id VARCHAR(255)" if has_workspace else ""
        db.exec_driver_sql(
            f"CREATE TABLE custom_components (id VARCHAR(255), tenant_id VARCHAR(255){scope_column})"
        )
        if has_workspace:
            db.exec_driver_sql(
                "INSERT INTO custom_components VALUES ('component', 'tenant', 'original-workspace')"
            )
        else:
            db.exec_driver_sql("INSERT INTO custom_components VALUES ('component', 'tenant')")
        with Operations.context(MigrationContext.configure(db)):
            migration.upgrade()
            migration.upgrade()
            migration.downgrade()
        assert db.exec_driver_sql(
            "SELECT tenant_id, workspace_id FROM custom_components"
        ).one() == ("tenant", "original-workspace" if has_workspace else None)
