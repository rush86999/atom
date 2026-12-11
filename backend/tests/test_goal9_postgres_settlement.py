"""Goal 9 durable settlement on PostgreSQL 14.

``test_settle_exact_intent_once`` and
``test_pending_cas_two_sessions_actual_survives_stale_writers`` are imported
unchanged from ``tests.test_goal9_durable_settlement``. They run against
PostgreSQL SQLAlchemy sessions instead of the SQLite scratch store.

Isolation: every case receives its own scratch schema in the dedicated
fixture database. The fixture reads only ``ATOM_GOAL9_POSTGRES_URL`` and
rejects any database other than ``budget_settlement_test``; it never reads the
application's PostgreSQL configuration. The tests use no provider, model,
network or pricing call.
"""
from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from core.models import Base, Tenant, User, Workspace
from tests.test_goal9_durable_settlement import (
    USER,
    test_pending_cas_two_sessions_actual_survives_stale_writers,
    test_settle_exact_intent_once,
)

# Re-exported unchanged; pytest collects them with this module's host fixture.
__all__ = [
    "test_pending_cas_two_sessions_actual_survives_stale_writers",
    "test_settle_exact_intent_once",
]

FIXTURE_DSN_ENV = "ATOM_GOAL9_POSTGRES_URL"
EXPECTED_DATABASE = "budget_settlement_test"
SUPPORT_TENANT = "goal9-postgres-support-tenant"
SUPPORT_WORKSPACE = "goal9-postgres-support-workspace"


def _scratch_schema(case_name: str) -> str:
    slug = "".join(
        character if character.isalnum() else "_"
        for character in case_name.lower()
    ).strip("_")[:20]
    return f"goal9_{slug}_{uuid.uuid4().hex[:8]}"


def _seed_support_user(Session) -> None:
    """Satisfy owner foreign keys without altering the reused test seeding."""
    with Session() as db:
        db.add(Tenant(
            id=SUPPORT_TENANT, name="Goal9 PostgreSQL fixture",
            subdomain="goal9-postgres-fixture"))
        db.flush()
        db.add(Workspace(
            id=SUPPORT_WORKSPACE, name="Goal9 PostgreSQL fixture",
            tenant_id=SUPPORT_TENANT))
        db.flush()
        db.add(User(
            id=USER, tenant_id=SUPPORT_TENANT,
            workspace_id=SUPPORT_WORKSPACE,
            email="goal9-postgres-fixture@example.com",
            hashed_password="x", first_name="Goal9", last_name="Fixture",
            role="member", status="active", is_active=True))
        db.commit()


@pytest.fixture()
def host(request, monkeypatch):
    """PostgreSQL 14 sessions isolated in a per-case scratch schema."""
    dsn = os.environ.get(FIXTURE_DSN_ENV)
    if not dsn:
        pytest.skip(f"{FIXTURE_DSN_ENV} is not set")

    url = make_url(dsn)
    assert url.get_backend_name() == "postgresql", (
        f"{FIXTURE_DSN_ENV} must be a PostgreSQL DSN; "
        f"got {url.get_backend_name()!r}")
    assert url.database == EXPECTED_DATABASE, (
        f"{FIXTURE_DSN_ENV} must target the scratch database "
        f"{EXPECTED_DATABASE!r}; got {url.database!r}")

    schema = _scratch_schema(request.node.name)
    admin_engine = create_engine(dsn, pool_pre_ping=True)
    schema_engine = None
    try:
        with admin_engine.begin() as connection:
            actual_database = connection.exec_driver_sql(
                "SELECT current_database()").scalar_one()
            assert actual_database == EXPECTED_DATABASE, (
                f"fixture DSN connected to {actual_database!r}, expected "
                f"{EXPECTED_DATABASE!r}")
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')

        schema_engine = create_engine(
            dsn,
            connect_args={"options": f"-csearch_path={schema},public"},
            pool_pre_ping=True,
        )
        with schema_engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT current_schema()").scalar_one() == schema
        Base.metadata.create_all(schema_engine)
        Session = sessionmaker(bind=schema_engine, expire_on_commit=False)
        _seed_support_user(Session)

        @contextmanager
        def scratch_session():
            session = Session()
            try:
                yield session
            finally:
                session.close()

        # Production settlement helpers open their own sessions through these
        # attributes; bind them to this case's schema only.
        monkeypatch.setattr("core.database.get_db_session", scratch_session)
        monkeypatch.setattr("core.database.SessionLocal", Session)
        monkeypatch.setattr("core.database.engine", schema_engine)

        yield SimpleNamespace(
            engine=schema_engine,
            Session=Session,
            session=scratch_session,
            schema=schema,
        )
    finally:
        if schema_engine is not None:
            schema_engine.dispose()
        try:
            with admin_engine.begin() as connection:
                connection.exec_driver_sql(
                    f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        finally:
            admin_engine.dispose()
