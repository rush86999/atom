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


def test_component_access_uses_stored_scope_and_legacy_owner():
    from sqlalchemy.orm import Session

    from core.custom_components_service import CustomComponentsService
    from core.models import ComponentVersion, CustomComponent

    engine = sa.create_engine("sqlite://")
    CustomComponent.__table__.create(engine)
    ComponentVersion.__table__.create(engine)
    with Session(engine) as db:
        db.add_all([
            CustomComponent(
                id=identity, name=identity, display_name=identity, slug=identity,
                component_type="custom", created_by="creator", is_public=True,
                workspace_id=workspace, tenant_id=tenant,
            )
            for identity, workspace, tenant in [
                ("shared", "workspace-a", "tenant-a"),
                ("legacy", None, None),
                ("foreign", "workspace-a", "tenant-b"),
            ]
        ])
        db.commit()
        local = CustomComponentsService(db, caller_scope=("workspace-a", "tenant-a"))
        moved = CustomComponentsService(db, caller_scope=("workspace-b", "tenant-a"))

        assert local.get_component(component_id="shared", user_id="peer")["component_id"] == "shared"
        assert "error" in local.get_component(slug="foreign", user_id="peer")
        assert "error" in local.get_component(slug="legacy", user_id="peer")
        assert "error" in moved.get_component(component_id="shared", user_id="creator")
        assert "error" in moved.get_component_versions("shared", "creator")
        assert "error" in moved.delete_component("shared", "creator")
        assert "error" in moved.get_component_usage_stats("shared", "creator")
        assert local.get_component(component_id="legacy", user_id="creator")["component_id"] == "legacy"

        assert "error" not in local.update_component("legacy", "creator", is_public=True)
        db.expire_all()
        assert local.get_component(component_id="legacy", user_id="peer")["component_id"] == "legacy"
        assert db.get(CustomComponent, "legacy").workspace_id == "workspace-a"
        assert db.get(CustomComponent, "legacy").tenant_id == "tenant-a"
