"""Tests for the first-run runtime_settings bootstrap."""

import pytest
from sqlalchemy import create_engine, create_mock_engine, inspect, text
from sqlalchemy.exc import OperationalError

from core.first_run_settings import ensure_first_run_settings
from core.models import RuntimeSetting

TEST_FLAGS = ("TESTING", "PYTEST_CURRENT_TEST", "PYTEST_VERSION")


def fresh_sqlite():
    return create_engine("sqlite:///:memory:")


def assert_skipped(env):
    engine = fresh_sqlite()
    assert ensure_first_run_settings(engine, env=env) is False
    assert inspect(engine).get_table_names() == []


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"ENVIRONMENT": ""},
        {"ENVIRONMENT": "development"},
        {"ENVIRONMENT": "local"},
        {"ENVIRONMENT": " Development "},
    ],
)
def test_creates_table_for_local_environment(env):
    engine = fresh_sqlite()
    assert ensure_first_run_settings(engine, env=env) is True
    assert "runtime_settings" in inspect(engine).get_table_names()


def test_created_table_round_trips_runtime_settings():
    engine = fresh_sqlite()
    assert ensure_first_run_settings(engine, env={"ENVIRONMENT": "development"})
    with engine.begin() as conn:
        conn.execute(
            RuntimeSetting.__table__.insert().values(
                key="policy.example", value_json={"allowed": True}, updated_by="tester"
            )
        )
    with engine.connect() as conn:
        row = (
            conn.execute(
                RuntimeSetting.__table__.select().where(
                    RuntimeSetting.__table__.c.key == "policy.example"
                )
            )
            .mappings()
            .one()
        )
    assert row["value_json"] == {"allowed": True} and row["updated_by"] == "tester"


@pytest.mark.parametrize(
    "env", [{"ENVIRONMENT": x} for x in ("production", "PRODUCTION", "staging", "prod")]
)
def test_skips_non_local_environments(env):
    assert_skipped(env)


@pytest.mark.parametrize(
    "env",
    [
        {"ENVIRONMENT": "development", f: v}
        for f in TEST_FLAGS
        for v in ("1", "true", "")
    ]
    + [{f: "1"} for f in TEST_FLAGS],
)
def test_skips_when_test_flag_is_set(env):
    assert_skipped(env)


def test_existing_schema_without_runtime_settings_is_untouched():
    engine = fresh_sqlite()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE existing_table (id INTEGER PRIMARY KEY)"))
    assert (
        ensure_first_run_settings(engine, env={"ENVIRONMENT": "development"}) is False
    )
    assert inspect(engine).get_table_names() == ["existing_table"]
    with pytest.raises(OperationalError, match="runtime_settings"):
        with engine.connect() as conn:
            conn.execute(text("SELECT * FROM runtime_settings"))


def test_existing_runtime_settings_are_retained():
    engine = fresh_sqlite()
    RuntimeSetting.__table__.create(bind=engine)
    with engine.begin() as conn:
        conn.execute(
            RuntimeSetting.__table__.insert().values(
                key="policy.retained", value_json={"allowed": False}, updated_by="admin"
            )
        )
    assert ensure_first_run_settings(engine, env={"ENVIRONMENT": "local"}) is False
    with engine.connect() as conn:
        rows = conn.execute(RuntimeSetting.__table__.select()).mappings().all()
    assert len(rows) == 1
    assert rows[0]["key"] == "policy.retained"
    assert rows[0]["value_json"] == {"allowed": False}
    assert rows[0]["updated_by"] == "admin"


def test_skips_non_sqlite_without_connecting():
    engine = create_mock_engine("postgresql://", lambda *args, **kwargs: None)
    assert (
        ensure_first_run_settings(engine, env={"ENVIRONMENT": "development"}) is False
    )
