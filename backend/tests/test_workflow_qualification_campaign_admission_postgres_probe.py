"""Synthetic PostgreSQL compilation regression for campaign finalization CAS."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql, sqlite

from core.workflow_qualification_campaign_admission import (
    IDENTITY_FIELDS, _metadata_guards, finalize_campaign,
)


IDENTITY = {
    "workflow_id": "synthetic-workflow",
    "definition_digest": "a" * 64,
    "classifier_step_id": "classifier",
    "task_scope_digest": "b" * 64,
    "benchmark_dataset_digest": "c" * 64,
    "rubric_version": "r1",
    "contract_version": "c1",
    "served_provider": "synthetic-provider",
    "served_route": "synthetic-provider/synthetic-model",
    "served_model": "synthetic-model",
    "served_model_build": "synthetic-build",
    "tenant_id": "synthetic-tenant",
    "workspace_id": "synthetic-workspace",
}


class _FakeDb:
    def __init__(self, name):
        self._bind = SimpleNamespace(
            dialect=SimpleNamespace(name=name),
        )

    def get_bind(self):
        return self._bind


class _Result:
    def __init__(self, *, scalar=None, rowcount=0):
        self._scalar = scalar
        self.rowcount = rowcount

    def scalar_one_or_none(self):
        return self._scalar


class _CapturingDb(_FakeDb):
    def __init__(self, name, stored):
        super().__init__(name)
        self.stored = stored
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        if len(self.statements) == 1:
            return _Result(scalar=self.stored)
        return _Result(rowcount=1)


def _compile(statement, dialect):
    return str(statement.compile(
        dialect=dialect, compile_kwargs={"literal_binds": True},
    ))


def test_postgresql_metadata_guards_use_text_scalar_for_every_identity_field():
    guards = _metadata_guards(_FakeDb("postgresql"), IDENTITY)
    assert len(guards) == len(IDENTITY_FIELDS)
    dialect = postgresql.dialect()
    for field, guard in zip(IDENTITY_FIELDS, guards):
        bound_sql = str(guard.compile(dialect=dialect))
        assert "->>" not in bound_sql
        assert "::JSONB" not in bound_sql
        sql = _compile(guard, dialect)
        assert "->>" not in sql
        assert "::JSONB" not in sql
        assert (
            "jsonb_extract_path_text(CAST(agent_executions.metadata_json AS JSONB)"
            in sql
        )
        assert f"'{field}'" in sql
        assert f"'{IDENTITY[field]}'" in sql


def test_sqlite_metadata_guards_keep_exact_json_extract_cas():
    guards = _metadata_guards(_FakeDb("sqlite"), IDENTITY)
    assert len(guards) == len(IDENTITY_FIELDS)
    for field, guard in zip(IDENTITY_FIELDS, guards):
        sql = _compile(guard, sqlite.dialect())
        assert "json_valid(agent_executions.metadata_json) = 1" in sql
        assert f"json_extract(agent_executions.metadata_json, '$.{field}')" in sql
        assert f"'{IDENTITY[field]}'" in sql


@pytest.mark.asyncio
async def test_postgresql_finalize_update_compiles_with_exact_cas_predicates():
    db = _CapturingDb("postgresql", dict(IDENTITY))
    outcome = await finalize_campaign(
        db,
        campaign_id="synthetic-campaign",
        identity=IDENTITY,
        now=datetime(2026, 12, 19, 23, tzinfo=timezone.utc),
        evidence_id=None,
        case_results=[],
    )
    assert outcome == "failed"
    assert len(db.statements) == 2
    dialect = postgresql.dialect()
    update_statement = db.statements[1]
    bound_sql = str(update_statement.compile(dialect=postgresql.asyncpg.dialect()))
    assert bound_sql.startswith("UPDATE agent_executions SET")
    where_sql = bound_sql.partition(" WHERE ")[2]
    assert "->>" not in where_sql
    assert "::JSONB" not in where_sql
    sql = _compile(update_statement.whereclause, dialect)
    assert "agent_executions.id = 'synthetic-campaign'" in sql
    assert "agent_executions.tenant_id = 'synthetic-tenant'" in sql
    assert "agent_executions.workspace_id = 'synthetic-workspace'" in sql
    assert "agent_executions.triggered_by = 'workflow_qualification_campaign'" in sql
    assert "agent_executions.status = 'running'" in sql
    assert (
        sql.count(
            "jsonb_extract_path_text(CAST(agent_executions.metadata_json AS JSONB)"
        )
        == len(IDENTITY_FIELDS)
    )
    for field in IDENTITY_FIELDS:
        assert f"'{field}'" in sql
        assert f"'{IDENTITY[field]}'" in sql
