"""Scope storage upgrades preserve historical component ownership."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import os
import uuid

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
    engine = sa.create_engine(os.getenv("ATOM_COMPONENT_SCOPE_MIGRATION_DB", "sqlite://"))
    with engine.connect() as db, db.begin() as transaction:
        if db.dialect.name == "postgresql":
            schema = f"component_scope_{uuid.uuid4().hex}"
            db.exec_driver_sql(f"CREATE SCHEMA {schema}")
            db.exec_driver_sql(f"SET LOCAL search_path TO {schema}")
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
        transaction.rollback()
    engine.dispose()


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


def test_component_routes_use_the_authenticated_scope():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    from api.custom_components import get_current_user, get_db, router
    from core.models import ComponentUsage, CustomComponent, User

    engine = sa.create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )
    CustomComponent.__table__.create(engine)
    ComponentUsage.__table__.create(engine)
    with Session(engine) as db:
        db.add_all([
            CustomComponent(
                id=identifier, name=identifier, slug=identifier, display_name=identifier,
                component_type="custom", created_by="creator", is_public=True,
                workspace_id=workspace, tenant_id="tenant-a",
            )
            for identifier, workspace in [("in-scope", "workspace-a"), ("other", "workspace-b")]
        ])
        db.commit()

    def database():
        with Session(engine) as db:
            yield db

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_user] = lambda: User(
        id="peer", workspace_id="workspace-a", tenant_id="tenant-a",
    )
    with TestClient(app) as client:
        directory = client.get("/api/components")
        assert directory.status_code == 200
        assert [item["component_id"] for item in directory.json()["data"]] == ["in-scope"]
        assert client.get("/api/components/in-scope").status_code == 200
        assert client.get("/api/components/other").status_code == 404
        assert client.post(
            "/api/components/in-scope/record-usage", json={"canvas_id": "canvas"},
        ).status_code == 200
        assert client.post(
            "/api/components/other/record-usage", json={"canvas_id": "canvas"},
        ).status_code == 404

    with Session(engine) as db:
        usage = db.query(ComponentUsage).one()
        assert usage.component_id == "in-scope"
        assert usage.execution_context["user_id"] == "peer"
