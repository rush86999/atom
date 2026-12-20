from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select

from core.llm.model_evidence_comparison import task_scope_digest
from core.models import WorkflowModelQualificationEvidence

REQUIRED_KEYS = (
    "tenant_id", "workspace_id", "workflow_id", "definition_digest",
    "classifier_step_id", "provider", "model",
)
TIE_FIELDS = (
    "accuracy", "passed", "served_route", "served_model_build",
    "benchmark_dataset_digest", "rubric_version", "contract_version",
    "expires_at", "revoked_at",
)
MAX_TIES = 32


def _sqlite_utc(session, value):
    if not isinstance(value, datetime) or value.tzinfo is not None:
        return value
    if session.get_bind().dialect.name == "sqlite":
        return value.replace(tzinfo=timezone.utc)
    return value


def load_workflow_candidate(
    session, expected: Mapping, scope: Mapping
) -> dict[str, Any] | None:
    if not isinstance(expected, Mapping):
        return None
    bindings = {}
    for key in REQUIRED_KEYS:
        value = expected.get(key)
        if not isinstance(value, str) or not value.strip():
            return None
        bindings[key] = value
    digest = task_scope_digest(scope)
    evidence = WorkflowModelQualificationEvidence
    predicates = (
        evidence.tenant_id == bindings["tenant_id"],
        evidence.workspace_id == bindings["workspace_id"],
        evidence.workflow_id == bindings["workflow_id"],
        evidence.definition_digest == bindings["definition_digest"],
        evidence.classifier_step_id == bindings["classifier_step_id"],
        evidence.served_provider == bindings["provider"],
        evidence.served_model == bindings["model"],
        evidence.task_scope_digest == digest,
    )
    newest = (
        select(func.max(evidence.observed_at))
        .where(*predicates)
        .correlate(None)
        .scalar_subquery()
    )
    statement = (
        select(evidence)
        .where(*predicates, evidence.observed_at == newest)
        .limit(MAX_TIES + 1)
    )
    rows = session.execute(statement).scalars().all()
    if not rows or len(rows) > MAX_TIES:
        return None
    current = rows[0]
    expected_tie = tuple(getattr(current, field) for field in TIE_FIELDS)
    for row in rows[1:]:
        if tuple(getattr(row, field) for field in TIE_FIELDS) != expected_tie:
            return None
    if not current.passed or current.revoked_at is not None:
        return None
    evidence_id = current.evidence_id if hasattr(current, "evidence_id") else current.id
    dataset_sha256 = current.benchmark_dataset_digest
    return {
        "tenant_id": current.tenant_id,
        "workspace_id": current.workspace_id,
        "workflow_id": current.workflow_id,
        "definition_digest": current.definition_digest,
        "classifier_step_id": current.classifier_step_id,
        "provider": current.served_provider,
        "model": current.served_model,
        "served_route": current.served_route,
        "model_build": current.served_model_build,
        "task_scope_digest": current.task_scope_digest,
        "task_scope": scope,
        "evidence_id": evidence_id,
        "dataset_sha256": dataset_sha256,
        "dataset_id": f"sha256:{dataset_sha256}",
        "rubric_version": current.rubric_version,
        "contract_version": current.contract_version,
        "scoring_version": current.rubric_version,
        "source": "assessment_qualification",
        "accuracy": current.accuracy,
        "passed": current.passed,
        "observed_at": _sqlite_utc(session, current.observed_at),
        "expires_at": _sqlite_utc(session, current.expires_at),
        "revoked_at": _sqlite_utc(session, current.revoked_at),
    }
