"""Guarded, transaction-neutral campaign admission helpers."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from types import MappingProxyType
from typing import Any, Final, Literal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.models import AgentExecution

CAMPAIGN_TRIGGER: Final = "workflow_qualification_campaign"
RUNNING: Final = "running"
COMPLETED: Final = "completed"
FAILED: Final = "failed"

IDENTITY_FIELDS: Final[tuple[str, ...]] = (
    "workflow_id",
    "definition_digest",
    "classifier_step_id",
    "task_scope_digest",
    "benchmark_dataset_digest",
    "rubric_version",
    "contract_version",
    "served_provider",
    "served_route",
    "served_model",
    "served_model_build",
    "tenant_id",
    "workspace_id",
)
MAX_FIELD_CHARS: Final = 512
MAX_CASE_RESULTS: Final = 16

FinalizeOutcome = Literal["completed", "failed"]


class CampaignPayloadError(ValueError):
    """The supplied admission or finalization payload is invalid."""


class CampaignConflictError(RuntimeError):
    """The guarded campaign row is absent, changed, or already finalized."""


def _plain_string(value: object, name: str) -> str:
    if type(value) is not str:
        raise CampaignPayloadError(f"{name} must be a plain string")
    if not value or len(value) > MAX_FIELD_CHARS:
        raise CampaignPayloadError(f"{name} is empty or too long")
    if value != value.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise CampaignPayloadError(f"{name} contains padding or control characters")
    return value


def sanitize_identity(identity: Mapping[str, str]) -> Mapping[str, str]:
    """Return an immutable, exact, validated copy of the campaign identity."""
    if not isinstance(identity, Mapping):
        raise CampaignPayloadError("identity must be a mapping")
    if set(identity) != set(IDENTITY_FIELDS):
        raise CampaignPayloadError("identity must contain exactly the required fields")

    clean = {
        field: _plain_string(identity[field], f"identity.{field}")
        for field in IDENTITY_FIELDS
    }
    return MappingProxyType(clean)


def _require_now(now: object) -> datetime:
    if not isinstance(now, datetime):
        raise CampaignPayloadError("now must be a datetime")
    return now


def _dialect_name(db: AsyncSession) -> str:
    name = db.get_bind().dialect.name
    if name not in {"sqlite", "postgresql"}:
        raise RuntimeError("campaign admission supports only SQLite and PostgreSQL")
    return name


def _clean_case_results(case_results: object) -> list[dict[str, object]]:
    if type(case_results) is not list:
        raise CampaignPayloadError("case_results must be a list")
    if len(case_results) > MAX_CASE_RESULTS:
        raise CampaignPayloadError("case_results is too large")

    cleaned: list[dict[str, object]] = []
    seen: set[str] = set()
    for item in case_results:
        if type(item) is not dict or set(item) != {"id", "correct"}:
            raise CampaignPayloadError("each case result must be exactly {id, correct}")

        case_id = _plain_string(item["id"], "case_results[].id")
        correct = item["correct"]
        if type(correct) is not bool:
            raise CampaignPayloadError("case_results[].correct must be a plain bool")
        if case_id in seen:
            raise CampaignPayloadError("case_results ids must be unique")

        seen.add(case_id)
        cleaned.append({"id": case_id, "correct": correct})
    return cleaned


def _metadata_is_exact(value: object, identity: Mapping[str, str]) -> bool:
    if type(value) is not dict or len(value) != len(IDENTITY_FIELDS):
        return False
    return all(
        type(value.get(field)) is str and value.get(field) == identity[field]
        for field in IDENTITY_FIELDS
    )


def _metadata_guards(dialect: str, identity: Mapping[str, str]) -> list[Any]:
    """SQL predicates binding the guarded update to the exact stored identity."""
    if dialect == "sqlite":
        return [
            func.json_extract(AgentExecution.metadata_json, f"$.{field}") == identity[field]
            for field in IDENTITY_FIELDS
        ]
    return [
        AgentExecution.metadata_json.op("->>")(field) == identity[field]
        for field in IDENTITY_FIELDS
    ]


async def claim_campaign(
    db: AsyncSession,
    *,
    campaign_id: str,
    identity: Mapping[str, str],
    now: datetime,
) -> bool:
    """Insert a running claim before spending model calls.

    Returns True only when this caller inserted the row. The caller must commit
    before model calls. False means a row already exists and must not be retried.
    This function never commits or rolls back.
    """
    cid = _plain_string(campaign_id, "campaign_id")
    ident = sanitize_identity(identity)
    timestamp = _require_now(now)
    dialect = _dialect_name(db)

    values = {
        "id": cid,
        "agent_id": None,
        "tenant_id": ident["tenant_id"],
        "workspace_id": ident["workspace_id"],
        "triggered_by": CAMPAIGN_TRIGGER,
        "status": RUNNING,
        "started_at": timestamp,
        "completed_at": None,
        "metadata_json": dict(ident),
    }

    insert_fn = sqlite_insert if dialect == "sqlite" else postgresql_insert
    statement = (
        insert_fn(AgentExecution)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["id"])
    )
    result = await db.execute(statement)
    return result.rowcount == 1


async def finalize_campaign(
    db: AsyncSession,
    *,
    campaign_id: str,
    identity: Mapping[str, str],
    now: datetime,
    evidence_id: str | None,
    case_results: list[dict[str, object]],
) -> FinalizeOutcome:
    """Finalize exactly the matching running claim without committing.

    The caller must insert the evidence row for evidence_id in this same
    AsyncSession transaction before calling. The evidence insert, guarded update,
    and any rollback then share one transaction. Raises CampaignConflictError
    without updating anything if the row or its exact identity does not match.
    """
    cid = _plain_string(campaign_id, "campaign_id")
    ident = sanitize_identity(identity)
    timestamp = _require_now(now)
    dialect = _dialect_name(db)
    results = _clean_case_results(case_results)

    evidence = None if evidence_id is None else _plain_string(evidence_id, "evidence_id")
    if evidence is None:
        if results:
            raise CampaignPayloadError("case_results must be empty when evidence_id is None")
        outcome: FinalizeOutcome = FAILED
    else:
        outcome = COMPLETED

    final_metadata: dict[str, Any] = {
        **ident,
        "evidence_id": evidence,
        "case_results": results,
    }

    lookup = (
        select(AgentExecution.metadata_json)
        .where(
            AgentExecution.id == cid,
            AgentExecution.tenant_id == ident["tenant_id"],
            AgentExecution.workspace_id == ident["workspace_id"],
            AgentExecution.triggered_by == CAMPAIGN_TRIGGER,
            AgentExecution.status == RUNNING,
        )
    )
    if dialect == "postgresql":
        lookup = lookup.with_for_update()

    stored = (await db.execute(lookup)).scalar_one_or_none()
    if not _metadata_is_exact(stored, ident):
        raise CampaignConflictError("campaign claim does not match this payload")

    statement = (
        update(AgentExecution)
        .where(
            AgentExecution.id == cid,
            AgentExecution.tenant_id == ident["tenant_id"],
            AgentExecution.workspace_id == ident["workspace_id"],
            AgentExecution.triggered_by == CAMPAIGN_TRIGGER,
            AgentExecution.status == RUNNING,
            *_metadata_guards(dialect, ident),
        )
        .values(
            status=outcome,
            completed_at=timestamp,
            metadata_json=final_metadata,
        )
        .execution_options(synchronize_session=False)
    )
    result = await db.execute(statement)
    if result.rowcount != 1:
        raise CampaignConflictError("campaign claim changed before finalization")
    return outcome
