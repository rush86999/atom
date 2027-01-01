"""Durable assignment status, resume, approval and cancellation.

The UI reads this durable projection; it never reconstructs progress from
chat transcript wording. Scope is the authenticated workspace/tenant and the
run's own workspace binding.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import mimetypes
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Dict, List, Mapping, Optional

from core.local_paths import resolve_local_path

from fastapi import Query
from fastapi import Depends, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)
from sqlalchemy import func
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from core.auth import User, get_current_user
from core.assignment_planner import (
    AssignmentPlanError,
    _is_canonical_public_citation_step,
    _registered_action_effect,
    plan_assignment,
    validate_proposed_plan,
)
from core.employee_adaptation import adopt_adaptation, propose_adaptation
from core.employee_patch import PlanPatchError, PlanPatchProposal, apply_plan_patch
from core.employee_proposal import (
    build_employee_context,
    compile_employee_proposal,
    context_from_record,
    employee_job_view,
    objective_identity_hints,
    propose_employee_work,
    validate_employee_proposal,
)
from core.employee_work_requests import QuoteLine
from core.assignment_plan import (
    StepInputError,
    canonical_sha256,
    new_teaching_snapshot,
    normalize_standing_authority,
)
from core.task_lifecycle import (
    QuestionResearchEvidenceError,
    QuestionResearchEvidenceTooLarge,
    TaskLifecycleError,
)
from core.assignment_resources import same_business_source as _same_business_source
from core.assignment_resources import (
    AssignmentResourceError,
    allocate_output_path,
    derive_aggregate_spec,
    resolve_assignment_source,
    resource_binding,
    select_resource_candidates,
    source_fingerprint,
)
import core.assignment_teaching  # noqa: F401,E402  (installs taught-calc schema)
from core.assignment_teaching import (  # noqa: E402
    TaughtCalculationError,
    build_conversation_calculation,
    build_taught_calculation,
)
from core.base_routes import BaseAPIRouter
from core.database import get_db
from core.goals.goal_run_service import GoalRunService
from core.goals.goal_service import GoalService
from core.intervention_service import intervention_service
from core.models import AgentRegistry, HITLAction, HITLActionStatus, UserRole
from core.security.rbac import user_meets_role
from core.task_lifecycle import TaskLifecycle

logger = logging.getLogger(__name__)

router = BaseAPIRouter(prefix="/api/assignments", tags=["Assignments"])


class AssignmentCancel(BaseModel):
    reason: str = ""


class AssignmentApproval(BaseModel):
    note: str = ""


class AssignmentReconciliation(BaseModel):
    verdict: str
    # ``verify_outlook`` derives its evidence from the provider and therefore
    # does not accept caller evidence. Human verdicts still require it in the
    # executor, so the empty default never weakens the generic route.
    evidence: str = ""
    evidence_ref: Optional[str] = None
    provider_ref: Optional[str] = None


class AssignmentQuestionRecipient(BaseModel):
    recipient_id: Optional[str] = Field(default=None, min_length=1, max_length=255)
    recipient_email: Optional[EmailStr] = None
    expected_task_version: int = Field(ge=1)


class AssignmentGapResolution(BaseModel):
    resolution: str = ""
    evidence: str = ""
    # Explicit quote-item correction: ``{"OLD_ITEM_ID": "NEW_ITEM_ID"}``.
    # No free-text guessing or alias fields are interpreted for this action.
    item_ids: Optional[Dict[str, str]] = None

    @model_validator(mode="after")
    def _requires_an_answer(self) -> "AssignmentGapResolution":
        if not str(self.resolution or "").strip() and self.item_ids is None:
            raise ValueError("resolution or item_ids is required")
        return self


class AssignmentGapResearch(BaseModel):
    """Explicit user-initiated public web research for one open gap."""

    public_query: str = Field(min_length=1, max_length=400)
    expected_task_version: int = Field(strict=True, ge=1)
    publisher_domain: Optional[str] = Field(default=None, max_length=253)

    @field_validator("public_query")
    @classmethod
    def _nonblank_public_query(cls, value: str) -> str:
        query = value.strip()
        if not query:
            raise ValueError("public_query must be nonblank")
        return query

    @field_validator("publisher_domain")
    @classmethod
    def _valid_publisher_domain(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        from core.public_research import is_public_publisher_domain

        if not is_public_publisher_domain(value):
            raise ValueError(
                "publisher_domain must be a lowercase ASCII public DNS "
                "domain name")
        return value


class AssignmentFormulaGuidance(BaseModel):
    """Explicit supervisor review of one durable workbook formula proof."""

    source_step_id: str = Field(min_length=1, max_length=255)
    task: str = Field(min_length=1, max_length=500)
    category: str = Field(min_length=1, max_length=200)
    measurement_cell: str = Field(min_length=1, max_length=128)
    unit: str = Field(min_length=1, max_length=64)
    #: Legacy freight supplies a currency; typed quantity supplies output_unit.
    output_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    output_role: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    #: Explicit output unit, independent of ``unit`` (the measurement unit).
    output_unit: str | None = Field(default=None, min_length=1, max_length=64)
    freight_status: str | None = Field(default=None, pattern="^estimate$")
    #: Passed through exactly as reviewed; ``build_guidance`` owns its
    #: numerical/domain validation so this route never coerces a bound.
    maximum: str = Field(min_length=1, max_length=80)
    #: Optional explicit supervisor choice for a verified dependent price cell
    #: on quote freight guidance. Both fields are absent together for legacy
    #: guidance, or present together for one exact eligible local A1 cell.
    price_treatment: str | None = Field(
        default=None, pattern=r"^(included|separate)$")
    price_cell: str | None = Field(
        default=None, pattern=r"^[A-Z]{1,3}[1-9][0-9]{0,6}$")
    expected_task_version: int = Field(strict=True, ge=1)

    @model_validator(mode="after")
    def _paired_price_treatment(self) -> "AssignmentFormulaGuidance":
        if (self.price_treatment is None) != (self.price_cell is None):
            raise ValueError(
                "price_treatment and price_cell must be provided together")
        return self


class AssignmentFormulaCandidate(BaseModel):
    """Select one same-row workbook formula candidate for review."""

    question_id: str = Field(min_length=1, max_length=255)
    source_step_id: str = Field(min_length=1, max_length=255)
    cell: str = Field(min_length=1, max_length=128)
    expected_task_version: int = Field(strict=True, ge=1)


class AssignmentRetry(BaseModel):
    reason: str = "retry a failed step after the cause was repaired"
    expected_operation_id: Optional[str] = None
    correction_note: Optional[str] = Field(default=None, max_length=300)


class AssignmentReadDisposition(BaseModel):
    expected_operation_id: Optional[str] = None
    disposition: str = ""
    note: str = ""


class AssignmentBudgetExtension(BaseModel):
    max_wall_seconds: Optional[float] = None
    max_steps: Optional[int] = None
    reason: str = "owner extended the assignment budget"


class AssignmentMappingCorrection(BaseModel):
    concept: str
    expected_revision: int
    column: str
    unit: str = ""
    evidence: str = ""
    # Optional identity when the same concept is confirmed on more than one
    # sheet or source version. Never used to widen the lookup.
    sheet: str = ""
    source_version: str = ""


class AssignmentReassessment(BaseModel):
    reason: str = ""
    task_context: Dict[str, Any] = {}


class AssignmentInvalidation(BaseModel):
    reason: str = "authorized evidence changed"


class AssignmentReplySource(BaseModel):
    connection_id: str = Field(min_length=1, max_length=128)
    registration_id: str = Field(min_length=1, max_length=128)
    expected_sender: str = Field(min_length=1, max_length=254)
    expires_at: str = Field(min_length=1, max_length=64)
    expected_task_version: int = Field(strict=True, gt=0)
    answer_kind: str = Field(default="text", max_length=16)


class AssignmentExternalResponse(BaseModel):
    response: str
    source: str = ""
    evidence: str = ""
    value: Optional[Any] = None
    # Opaque caller identity for this reply. It is deliberately not stripped,
    # case-folded or otherwise normalized; ``None`` means the legacy omitted-ID
    # path. It is identity, never authentication or authority.
    reply_id: Optional[str] = None


class InvoiceCommitmentWrite(BaseModel):
    """One reviewed commitment judgment for a verified invoice reply.

    Fields are intentionally accepted as ``Any`` and then checked exactly in
    the route: a revision, verdict or identity is never obtained by coercing
    a string/int/bool from the request.
    """

    #: Required. ``0`` creates the first revision; a correction must name the
    #: exact current revision or the write is refused as stale.
    expected_revision: Any
    #: ``confirmed`` | ``no_commitment`` | ``unclear``.
    verdict: Any
    #: Required (strict ``YYYY-MM-DD``) only for ``confirmed``.
    commitment_date: Any = None
    #: Required for a correction (any write after the first revision).
    reason: Any = None
    #: Optional stale check against the published reply identity. It is never
    #: used to find or select the reply.
    expected_reply_id: Any = None


_INTERNAL_QUOTE_COLUMN_MARKERS = frozenset({"__sheet_row"})


def _is_internal_quote_column(column: Any) -> bool:
    return isinstance(column, str) and (
        column in _INTERNAL_QUOTE_COLUMN_MARKERS or column.startswith("__"))


class EmployeeObjectiveStart(BaseModel):
    objective: str
    corrects_run_id: Optional[str] = None
    idempotency_key: Optional[Any] = None
    original_scope: Optional[Any] = None
    conversation_id: Optional[str] = None
    agent_id: Optional[str] = None
    employee_id: Optional[str] = None
    sources: List[Dict[str, Any]] = []
    source_scope: Optional[Dict[str, Any]] = None
    task_context: Dict[str, Any] = {}
    authorized_actions: List[str] = ["retrieve"]
    budget: Optional[Dict[str, Any]] = None
    teaching_terms: Dict[str, Any] = {}
    requested_output: Optional[str] = None
    use_model: bool = True
    #: Explicit requester opt-in for a new source-free assignment: ask for
    #: public-only search terms. It is not a query and does not grant a
    #: provider call.
    request_public_terms: bool = False
    public_search_publisher_domain: Optional[str] = Field(default=None, max_length=253)
    #: Optional immutable requester demand lines. Each line follows the
    #: existing manual price_lookup line contract and never carries price,
    #: source or evidence fields; the server persists only accepted values
    #: with the authenticated requester on the assignment provenance.
    quote_lines: List[QuoteLine] = Field(default_factory=list)
    #: Optional exact item-identity column for scoped requester quote_lines.
    #: Only valid for one authorized Parquet source whose rows are filtered
    #: to the accepted line IDs before any read executes.
    quote_item_column: Optional[str] = None
    #: Optional explicit requester confirmation of the currency applicable to
    #: quote_lines when the verified price source has no standalone currency
    #: column. This is requester-owned provenance, never a model input.
    confirmed_price_currency: Optional[str] = None
    #: Explicit requester opt-in for one accepted quote line to resolve
    #: through the approved reviewed-price authority before a local draft
    #: document_reply. It is not model input and grants no source, lookup,
    #: connected-read, outbound, or correction authority.
    use_reviewed_service_price: bool = False
    #: Reference to a SERVER-registered repeat task; the scope is resolved
    #: server-side only (see ``_registered_workload_scope``) and stamped
    #: only when the objective restates the registered workload.
    registered_task_id: Optional[str] = None

    @model_validator(mode="after")
    def _validate_public_search_publisher(self):
        if self.public_search_publisher_domain is None:
            return self
        from core.public_research import is_public_publisher_domain

        if not self.request_public_terms:
            raise ValueError("A publisher domain requires starting with public research.")
        if not is_public_publisher_domain(self.public_search_publisher_domain):
            raise ValueError("Enter a public publisher domain such as example.org.")
        return self

    @field_validator("quote_lines")
    @classmethod
    def _unique_quote_lines(cls, lines: List[QuoteLine]) -> List[QuoteLine]:
        seen = set()
        for line in lines or []:
            if line.item_id in seen:
                raise ValueError(
                    f"duplicate quote line item_id {line.item_id!r}")
            seen.add(line.item_id)
        return lines

    @field_validator("confirmed_price_currency", mode="before")
    @classmethod
    def _exact_confirmed_price_currency(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        if (not isinstance(value, str) or len(value) != 3
                or any(not ("A" <= character <= "Z") for character in value)):
            raise ValueError(
                "confirmed_price_currency must be exactly three uppercase "
                "ASCII letters")
        return value

    @field_validator("quote_item_column", mode="before")
    @classmethod
    def _exact_quote_item_column(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise ValueError("quote_item_column must be a non-empty string")
        if _is_internal_quote_column(value):
            raise ValueError(
                "quote_item_column must not select an internal marker column")
        return value

    @model_validator(mode="after")
    def _confirmed_currency_matches_quote_lines(
            self) -> "EmployeeObjectiveStart":
        confirmed = self.confirmed_price_currency
        if confirmed is None:
            return self
        if not self.quote_lines:
            raise ValueError(
                "confirmed_price_currency requires quote_lines")
        mismatched = [
            line.item_id for line in self.quote_lines
            if line.currency != confirmed
        ]
        if mismatched:
            raise ValueError(
                "confirmed_price_currency does not match quote_lines "
                f"currency for {mismatched}")
        return self

    @model_validator(mode="after")
    def _reviewed_service_price_is_explicit_reply_only(self):
        if not self.use_reviewed_service_price:
            return self
        if self.idempotency_key is None:
            raise ValueError(
                "use_reviewed_service_price requires idempotency_key")
        if len(self.quote_lines or []) != 1:
            raise ValueError(
                "use_reviewed_service_price requires exactly one quote line")
        if str(self.requested_output or "").strip().lower() != "document_reply":
            raise ValueError(
                "use_reviewed_service_price requires requested_output "
                "'document_reply'")
        if self.corrects_run_id is not None:
            raise ValueError(
                "use_reviewed_service_price cannot correct an earlier run")
        if (self.sources or self.source_scope is not None
                or self.quote_item_column is not None
                or self.request_public_terms
                or self.public_search_publisher_domain is not None):
            raise ValueError(
                "use_reviewed_service_price cannot combine sources, source "
                "filters, public discovery, or connected reads")
        if any(action != "retrieve"
               for action in (self.authorized_actions or [])):
            raise ValueError(
                "use_reviewed_service_price cannot authorize outbound, "
                "edit, present, or connected actions")
        return self

class EmployeeAdvance(BaseModel):
    use_model: bool = True
    max_adaptations: int = 1
    deadline_seconds: float = 240.0


class EmployeeSourceAdd(BaseModel):
    source: Dict[str, Any]
    reason: str = "authorized source added to answer the employee question"


class AssignmentPublicSearch(BaseModel):
    """Explicit literal public-citation lookup for one assignment."""

    model_config = {"extra": "forbid"}

    query: str
    publisher_domain: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _literal_public_search(cls, value: Any) -> Any:
        if not isinstance(value, Mapping):
            raise ValueError("public_search must be an object")
        allowed = {"query", "publisher_domain", "publisher"}
        if any(key not in allowed for key in value):
            raise ValueError("public_search contains unsupported fields")
        if "publisher" in value:
            if "publisher_domain" in value:
                raise ValueError(
                    "public_search must not supply both publisher and "
                    "publisher_domain")
            value = {
                **{key: item for key, item in value.items()
                   if key != "publisher"},
                "publisher_domain": value["publisher"],
            }
        from core.public_research import (
            validate_literal_public_search_arguments,
        )

        try:
            query, publisher_domain = (
                validate_literal_public_search_arguments(value))
        except ValueError as exc:
            raise ValueError(str(exc)) from None
        return {"query": query, "publisher_domain": publisher_domain}


class AssignmentStart(BaseModel):
    objective: str
    corrects_run_id: Optional[str] = None
    #: Optional opaque original-launch identity; omission retains legacy launches.
    idempotency_key: Optional[Any] = None
    original_scope: Optional[Any] = None
    conversation_id: Optional[str] = None
    agent_id: Optional[str] = None
    employee_id: Optional[str] = None
    sources: List[Dict[str, Any]] = []
    source_scope: Optional[Dict[str, Any]] = None
    discover: bool = False
    deliverables: List[Dict[str, Any]] = []
    calculation: Optional[Dict[str, Any]] = None
    outbound: Optional[Dict[str, Any]] = None
    actions: List[Dict[str, Any]] = []
    public_search: Optional[AssignmentPublicSearch] = None
    wait: Optional[Dict[str, Any]] = None
    task_context: Dict[str, Any] = {}
    transport: Optional[str] = None
    proposed_steps: Optional[List[Dict[str, Any]]] = None
    authorized_actions: List[str] = []
    standing_authority: Optional[Dict[str, Any]] = None
    budget: Optional[Dict[str, Any]] = None
    #: Reference to a SERVER-registered repeat task. Only the reference is
    #: accepted; the workload scope itself is resolved from the
    #: server-controlled registry (never from request payload), and it is
    #: stamped only when the objective restates the registered workload.
    registered_task_id: Optional[str] = None


def _registered_workload_scope(
    task_id: Optional[str], work: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Resolve the server-owned workload scope of a registered task.

    The caller may only name the task AND must actually request the
    registered task's work: the canonical scope comes from the
    server-controlled registry via the existing capability service, and it
    is stamped only when the caller's own objective restates the registered
    workload (see ``registered_workload_scope``). A caller-asserted scope
    anywhere in the request payload is never read here; an unknown or
    revoked reference leaves the assignment workload-unknown, and so does a
    valid registration ID named alongside unrelated work — the normal
    supervised path, never a qualification shortcut.
    """
    try:
        from core.canvas_capability_service import registered_workload_scope

        return registered_workload_scope(task_id, work=work)
    except Exception as exc:  # noqa: BLE001 — fail closed to unknown
        logger.warning(
            "registered task %r scope lookup unavailable: %s", task_id, exc)
        return None


def _bind_compiled_workload(
    plan: Dict[str, Any], task_id: Optional[str],
) -> None:
    """Stamp-time compiled-work hold on the server-composed plan.

    Matching the caller's objective does not bind the compiled work: the
    server composes the actual executable steps from the caller's
    descriptors (or an explicit proposed plan, or a model proposal). The
    stamped workload scope survives only when those ACTUAL compiled steps
    satisfy the registered task's server-owned contract, and the validated
    work is fingerprint-bound so the executor's effect gate revalidates the
    SAME work before any autonomous effect after a plan change or restart.
    If the hold itself is unavailable, the scope is stripped — the
    assignment is never stamped without the contract.
    """
    try:
        from core.canvas_capability_service import (
            bind_compiled_registered_work,
        )

        bind_compiled_registered_work(plan, task_id)
    except Exception as exc:  # noqa: BLE001 — fail closed to unknown
        logger.warning(
            "registered task %r compiled-work hold unavailable: %s",
            task_id, exc)
        if isinstance(plan, dict):
            plan["workload_scope"] = None


def _scoped_run(run_id: str, current_user: User) -> Dict[str, Any]:
    run = GoalRunService(
        workspace_id=current_user.workspace_id or "default",
        tenant_id=current_user.tenant_id or "default",
    ).get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Assignment not found")
    return run


def _research_effective_scope(user: Any) -> Optional[tuple]:
    """Return ``(tenant_id, workspace_id)`` for public gap research.

    Reuses Personal Edition's guarded bootstrap fallback: only the
    server-owned bootstrap identity (raw NULL tenant/workspace bindings, as
    created by ``admin_bootstrap``) resolves to the Personal default. An
    account with explicit bindings keeps exactly those bindings, and any
    other unbound or partially bound account is refused instead of being
    silently placed in the shared default workspace.
    """
    from core.personal_scope import resolve_execution_scope

    resolved = resolve_execution_scope(user)
    tenant_raw = resolved.get("tenant_id")
    workspace_raw = resolved.get("workspace_id")
    tenant_id = str(tenant_raw) if tenant_raw not in (None, "") else ""
    workspace_id = str(workspace_raw) if workspace_raw not in (None, "") else ""
    if not tenant_id.strip() or not workspace_id.strip():
        return None
    return tenant_id, workspace_id


def _executor(run: Dict[str, Any]):
    from core.assignment_executor import AssignmentExecutor

    svc = GoalRunService(
        workspace_id=run.get("workspace_id") or "default",
        tenant_id=run.get("tenant_id") or "default",
    )
    goals = GoalService(
        workspace_id=run.get("workspace_id") or "default",
        tenant_id=run.get("tenant_id") or "default",
    )
    return AssignmentExecutor(TaskLifecycle(svc, goals))


def _teaching_snapshot_for_start(
    db,
    *,
    agent_id: Optional[str],
    workspace_id: str,
    output_types: List[str],
    task_context: Dict[str, Any],
    recipient: Optional[str] = None,
    task_scope: Optional[str] = None,
    now: Optional[str] = None,
) -> Dict[str, Any]:
    from core.artifact_teaching import resolve_artifact_teaching

    merged: Dict[str, Any] = {}
    output_format_by_type: Dict[str, Dict[str, Any]] = {}
    sources: List[Dict[str, Any]] = []
    revisions: List[str] = []
    field_mappings: List[Dict[str, Any]] = []
    unresolved: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []
    for output_type in sorted(set(output_types)):
        resolution = resolve_artifact_teaching(
            db, agent_id, output_type,
            recipient=recipient,
            task_scope=task_scope,
            task_context=task_context or {},
            workspace_id=workspace_id or "default",
            now=now,
        )
        status = str(resolution.get("status") or "")
        if status in ("needs_context", "conflict"):
            unresolved.extend(resolution.get("clarifications") or [])
            conflicts.extend(resolution.get("conflicts") or [])
            continue
        # Pin one entry per requested output, even when that output resolved
        # to no format requirements. The legacy flat field stays additive for
        # calculation/discount consumers and older readers.
        resolved_spec = resolution.get("spec")
        output_format_by_type[output_type] = (
            dict(resolved_spec) if isinstance(resolved_spec, Mapping) else {})
        merged.update(resolved_spec or {})
        field_mappings.extend(resolution.get("field_mappings") or [])
        sources.extend(resolution.get("sources") or [])
        if resolution.get("revision"):
            revisions.append(str(resolution["revision"]))
    if unresolved or conflicts:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "teaching_context_unresolved",
                "message": (
                    "Teaching cannot govern this assignment until the "
                    "missing context is confirmed."),
                "clarifications": unresolved[:20],
                "conflicts": conflicts[:20],
            },
        )
    return new_teaching_snapshot(
        revision="+".join(sorted(set(revisions))) or "untrained",
        effective_lesson_ids=[
            {"id": item.get("id"), "revision": item.get("revision")}
            for item in sources if item.get("id")
        ][:40],
        matched_context=dict(task_context or {}),
        field_mappings=field_mappings,
        output_requirements=merged,
        output_format_by_type=output_format_by_type,
        source_versions={
            str(item.get("id")): item.get("revision")
            for item in sources if item.get("id")
        },
    )


#: Journal key -> the snapshot term key the existing money-term consumer
#: already asks for (``currency``/``freight``/``tax_basis``).
_COMMERCIAL_TERM_KEY_BY_ROLE = {
    "currency": "currency",
    "freight_amount": "freight",
    "gross_margin": "gross_margin",
    "tax_rate": "tax_rate",
    "tax_amount": "tax_amount",
    "tax_exemption": "tax_basis",
}


def _with_teaching_terms(
    teaching: Mapping[str, Any],
    terms: Mapping[str, Any],
    lesson_refs: Optional[List[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """Attach accepted terms and re-fingerprint the whole snapshot."""
    import hashlib

    updated = dict(teaching or {})
    updated["terms"] = dict(terms or {})
    updated["terms_digest"] = hashlib.sha256(json.dumps(
        updated["terms"], sort_keys=True, default=str,
        separators=(",", ":")).encode()).hexdigest()
    if lesson_refs or "effective_lesson_ids" in updated:
        effective = [
            dict(item) for item in updated.get("effective_lesson_ids") or []
            if isinstance(item, Mapping)
        ]
        seen = {(str(item.get("id") or ""), str(item.get("revision") or ""))
                for item in effective}
        for item in lesson_refs or []:
            key = (str(item.get("id") or ""),
                   str(item.get("revision") or ""))
            if key[0] and key not in seen:
                effective.append({"id": item.get("id"),
                                  "revision": item.get("revision") or 1})
                seen.add(key)
        updated["effective_lesson_ids"] = effective
    payload = {key: value for key, value in updated.items()
               if key != "fingerprint"}
    updated["fingerprint"] = hashlib.sha256(json.dumps(
        payload, sort_keys=True, default=str,
        separators=(",", ":")).encode()).hexdigest()
    return updated


def _lesson_learning(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    details = entry.get("details")
    details = details if isinstance(details, Mapping) else {}
    learning = details.get("conversation_learning")
    return learning if isinstance(learning, Mapping) else {}


def _lesson_scope_value(
    entry: Mapping[str, Any], learning: Mapping[str, Any], key: str,
) -> str:
    """Promotion scope on the learning record, with the journal workspace."""
    value = learning.get(key)
    if value in (None, ""):
        value = entry.get(key)
    return str(value or "").strip()


def _lesson_revision(
    entry: Mapping[str, Any], learning: Mapping[str, Any],
) -> int:
    value = learning.get("revision")
    if value in (None, ""):
        value = entry.get("revision")
    try:
        return int(value or 1)
    except (TypeError, ValueError):
        return 1


def _lesson_digest(
    entry: Mapping[str, Any], learning: Mapping[str, Any],
) -> str:
    """The promotion digest, or a stable digest of the journal identity."""
    import hashlib

    declared = learning.get("digest")
    if declared not in (None, ""):
        return str(declared)
    payload = {
        "lesson_id": entry.get("id"),
        "revision": _lesson_revision(entry, learning),
        "journal_revision": entry.get("revision") or 1,
        "candidate_id": learning.get("candidate_id"),
        "reviewed_by": learning.get("reviewed_by"),
        "topic": entry.get("topic"),
        "text": entry.get("lesson") or entry.get("summary"),
        "context": entry.get("context") or {},
        "commercial_terms": learning.get("commercial_terms"),
        "references": learning.get("references") or [],
        "workspace_id": _lesson_scope_value(entry, learning, "workspace_id"),
        "tenant_id": _lesson_scope_value(entry, learning, "tenant_id"),
        "agent_id": _lesson_scope_value(entry, learning, "agent_id"),
        "source": entry.get("source"),
    }
    return hashlib.sha256(json.dumps(
        payload, sort_keys=True, default=str,
        separators=(",", ":")).encode("utf-8")).hexdigest()


def _term_candidates_from_lesson(
    entry: Mapping[str, Any],
    *,
    specificity: int,
    agent_id: Optional[str],
) -> List[Dict[str, Any]]:
    """Project the canonical mapping at ``conversation_learning`` terms."""
    from core.employee_money_terms import (
        ROLE_DIMENSIONS,
        TermContractError,
        canonical_role,
        validate_role_value,
    )

    learning = _lesson_learning(entry)
    raw_terms = learning.get("commercial_terms")
    if not isinstance(raw_terms, Mapping):
        return []
    lesson_revision = _lesson_revision(entry, learning)
    identity = {
        "candidate_id": str(learning.get("candidate_id") or ""),
        "reviewed_by": str(learning.get("reviewed_by") or ""),
        "lesson_id": str(entry.get("id") or ""),
        "lesson_revision": lesson_revision,
        "lesson_digest": _lesson_digest(entry, learning),
        "agent_id": (
            _lesson_scope_value(entry, learning, "agent_id")
            or str(agent_id or "")),
        "workspace_id": _lesson_scope_value(entry, learning, "workspace_id"),
        "tenant_id": _lesson_scope_value(entry, learning, "tenant_id"),
    }
    source_refs = [
        dict(item) for item in (learning.get("references") or [])
        if isinstance(item, Mapping)
    ]
    provenance = {
        "kind": "reviewed_commercial_terms",
        **identity,
        "revision": lesson_revision,
        "digest": identity["lesson_digest"],
        "lesson_source": str(entry.get("source") or ""),
        "source_refs": source_refs,
    }
    candidates: List[Dict[str, Any]] = []
    for raw_key, raw_term in raw_terms.items():
        role = canonical_role(raw_key)
        if role not in ROLE_DIMENSIONS:
            continue
        record = dict(raw_term) if isinstance(raw_term, Mapping) else {}
        if not record and raw_term is not None:
            record = {"value": raw_term}
        try:
            canonical_value = validate_role_value(role, record.get("value"))
        except TermContractError:
            # A malformed reviewed value is not authority. The run-local
            # path remains available; it is never guessed from this record.
            continue
        currency = str(record.get("currency") or "").strip().upper()
        if role == "currency":
            currency = str(canonical_value)
        term = {
            **identity,
            "value": str(canonical_value),
            "currency": currency,
            "role": role,
            "source": "reviewed_commercial_terms",
            "source_kind": "commercial_terms",
            "revision": lesson_revision,
            "digest": identity["lesson_digest"],
            "source_refs": source_refs,
            "provenance": provenance,
        }
        candidates.append({
            "key": _COMMERCIAL_TERM_KEY_BY_ROLE.get(role, role),
            "role": role,
            "candidate_id": identity["candidate_id"],
            "revision": lesson_revision,
            "term": term,
            "specificity": int(specificity or 0),
        })
    return candidates


def _term_value_signature(term: Mapping[str, Any]) -> str:
    value = str(term.get("value") or "").strip()
    currency = str(term.get("currency") or "").strip().upper()
    if term.get("role") == "currency":
        return value.upper()
    return f"{value}|{currency}" if currency else value


def _terms_equivalent(
    role: str, left: Mapping[str, Any], right: Mapping[str, Any],
) -> bool:
    from core.employee_money_terms import (
        ROLE_FREIGHT_AMOUNT,
        ROLE_TAX_AMOUNT,
        same_role_value,
    )

    left_term = left.get("term") if isinstance(left.get("term"), Mapping) else left
    right_term = (
        right.get("term") if isinstance(right.get("term"), Mapping) else right)
    if not same_role_value(
            role, left_term.get("value"), right_term.get("value")):
        return False
    if role in (ROLE_FREIGHT_AMOUNT, ROLE_TAX_AMOUNT):
        left_currency = str(left_term.get("currency") or "").strip().upper()
        right_currency = str(right_term.get("currency") or "").strip().upper()
        if left_currency and right_currency and (
                left_currency != right_currency):
            return False
    return True


def _term_public(candidate: Mapping[str, Any]) -> Dict[str, Any]:
    term = candidate.get("term") if isinstance(
        candidate.get("term"), Mapping) else {}
    return {
        "key": candidate.get("key"),
        "role": candidate.get("role"),
        "value": term.get("value"),
        "currency": term.get("currency") or "",
        "specificity": int(candidate.get("specificity") or 0),
        "lesson_id": term.get("lesson_id"),
        "revision": term.get("lesson_revision"),
        "digest": term.get("lesson_digest"),
        "source_refs": list(term.get("source_refs") or []),
        "provenance": dict(term.get("provenance") or {}),
    }


def _term_conflict_detail(
    role: str, candidates: List[Dict[str, Any]],
) -> Dict[str, Any]:
    label = _COMMERCIAL_TERM_KEY_BY_ROLE.get(role, role).replace("_", " ")
    public = [_term_public(item) for item in candidates]
    values = list(dict.fromkeys(
        _term_value_signature(item.get("term") or {})
        for item in candidates))
    question = (
        f"Which approved {label} term governs; the reviewed values "
        f"{', '.join(repr(value) for value in values)} are equally specific?"
    )
    return {
        "key": role,
        "role": role,
        "specificity": int(candidates[0].get("specificity") or 0),
        "values": values,
        "candidates": public,
        "question": question,
        "reason": "equally_specific_reviewed_terms",
    }


def _terms_conflict_http(
    message: str, conflicts: List[Dict[str, Any]],
) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "error": "commercial_terms_conflict",
            "code": "commercial_terms_conflict",
            "teaching_error": "teaching_terms_conflict",
            "message": message,
            "conflicts": conflicts,
            "clarifications": [{
                "concept": _COMMERCIAL_TERM_KEY_BY_ROLE.get(
                    item["role"], item["role"]),
                "key": item["key"],
                "question": item["question"],
                "candidates": item["candidates"],
            } for item in conflicts],
        },
    )


def _local_term_candidate(
    key: Any, value: Any,
) -> Optional[Dict[str, Any]]:
    from core.employee_money_terms import (
        ROLE_DIMENSIONS,
        TermContractError,
        canonical_role,
        validate_role_value,
    )

    role = canonical_role(key)
    if role not in ROLE_DIMENSIONS:
        return None
    record = dict(value) if isinstance(value, Mapping) else {}
    raw_value = record.get("value") if "value" in record else value
    try:
        canonical_value = validate_role_value(role, raw_value)
    except TermContractError:
        # Previously supported scalar run-local input is preserved verbatim
        # when it cannot be canonicalized; reviewed terms never take this path.
        canonical_value = raw_value
    currency = str(record.get("currency") or "").strip().upper()
    if role == "currency":
        currency = str(canonical_value)
    return {
        "key": str(key or ""),
        "role": role,
        "term": {
            **record,
            "value": str(canonical_value),
            "currency": currency,
            "role": role,
            "source": "run_local",
        },
        "specificity": 0,
    }


def _reviewed_commercial_terms(
    db: Session,
    *,
    agent_id: Optional[str],
    workspace_id: str,
    tenant_id: str,
    task_context: Optional[Mapping[str, Any]],
    objective: str,
    now: Optional[str],
) -> tuple:
    """Select current reviewed terms through the published lesson accessors.

    Returns ``(terms_by_role, lesson_refs)``. The keys are canonical semantic
    roles (``freight_amount``), never the permitted snapshot spelling, so the
    merged teaching path can compare run-local overrides by role and
    materialize the permitted keys exactly once.
    """
    if not agent_id:
        return {}, []
    from core.artifact_teaching import evaluate_lesson_context
    from core.student_learning_service import get_agent_lessons

    lessons = get_agent_lessons(
        db, str(agent_id), query=objective or None, limit=50,
        task_context=dict(task_context or {}),
        workspace_id=workspace_id or None,
        include_workspace=False, include_context_bound=True)
    # Authenticated scope is established context, not a missing qualification.
    context = {**dict(task_context or {}),
               "workspace_id": workspace_id, "tenant_id": tenant_id}
    candidates: List[Dict[str, Any]] = []
    for entry in lessons:
        learning = _lesson_learning(entry)
        if not isinstance(learning.get("commercial_terms"), Mapping):
            continue
        lesson_agent = _lesson_scope_value(entry, learning, "agent_id")
        if lesson_agent and lesson_agent != str(agent_id):
            continue
        lesson_context = dict(entry.get("context") or {})
        for key in ("workspace_id", "tenant_id"):
            value = _lesson_scope_value(entry, learning, key)
            if value:
                lesson_context[key] = value
        evaluation = evaluate_lesson_context(
            lesson_context, context,
            workspace_id=workspace_id or None, now=now)
        if evaluation.get("status") == "applicable":
            candidates.extend(_term_candidates_from_lesson(
                entry,
                specificity=int(evaluation.get("specificity") or 0),
                agent_id=str(agent_id)))

    # A newer promotion revision corrects the older journal row for the same
    # candidate. Different candidates at equal specificity still conflict.
    latest: Dict[str, int] = {}
    for item in candidates:
        if item["candidate_id"]:
            latest[item["candidate_id"]] = max(
                latest.get(item["candidate_id"], 0), item["revision"])
    candidates = [
        item for item in candidates
        if not item["candidate_id"]
        or item["revision"] == latest[item["candidate_id"]]]

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for item in candidates:
        grouped.setdefault(item["role"], []).append(item)
    selected: Dict[str, Dict[str, Any]] = {}
    conflicts: List[Dict[str, Any]] = []
    for role, items in sorted(grouped.items()):
        top = max(item["specificity"] for item in items)
        best = sorted(
            (item for item in items if item["specificity"] == top),
            key=lambda item: (
                str(item["term"].get("lesson_id") or ""),
                item["term"].get("lesson_revision") or 1,
                str(item["term"].get("lesson_digest") or "")))
        distinct: List[Dict[str, Any]] = []
        for item in best:
            if not any(_terms_equivalent(role, item, other)
                       for other in distinct):
                distinct.append(item)
        if len(distinct) > 1:
            conflicts.append(_term_conflict_detail(role, distinct))
        else:
            selected[role] = distinct[0]
    if conflicts:
        raise _terms_conflict_http(
            "Equally specific reviewed commercial terms conflict; "
            "confirm which approved term governs. Recency is not used "
            "to choose.", conflicts)

    # Keep semantic roles as the internal identity. Override comparison in
    # ``_resolve_employee_teaching_terms`` is role-based (for example
    # ``freight_amount``); the permitted snapshot key (``freight``) is
    # materialized exactly once, when the merged teaching snapshot is built.
    resolved = {role: item["term"] for role, item in selected.items()}
    refs: List[Dict[str, Any]] = []
    for term in resolved.values():
        key = (str(term.get("lesson_id") or ""),
               str(term.get("lesson_revision") or ""))
        if key[0] and key not in {(str(ref["id"]), str(ref["revision"]))
                                  for ref in refs}:
            refs.append({"id": term.get("lesson_id"),
                         "revision": term.get("lesson_revision") or 1,
                         "digest": term.get("lesson_digest")})
    return resolved, refs


def _resolve_employee_teaching_terms(
    teaching: Mapping[str, Any],
    *,
    db: Session,
    agent_id: Optional[str],
    workspace_id: str,
    tenant_id: str,
    task_context: Optional[Mapping[str, Any]],
    local_terms: Optional[Mapping[str, Any]],
    objective: str,
    now: Optional[str],
) -> Dict[str, Any]:
    """Merge reviewed terms with explicit run-local terms without overrides.

    Reviewed terms are keyed by semantic role, so a run-local alias such as
    ``shipping`` is compared against ``freight_amount`` and refused as an
    override. Only after that comparison is the permitted snapshot key
    materialized.
    """
    reviewed, lesson_refs = _reviewed_commercial_terms(
        db,
        agent_id=agent_id,
        workspace_id=workspace_id,
        tenant_id=tenant_id,
        task_context=task_context,
        objective=objective,
        now=now,
    )
    local = dict(local_terms or {})
    existing = dict((teaching or {}).get("terms") or {})
    if not reviewed and not local and not existing:
        return dict(teaching or {})
    terms = {**existing, **local}
    local_candidates = [
        candidate for candidate in (
            _local_term_candidate(key, value)
            for key, value in terms.items())
        if candidate
    ]
    local_by_role = {
        candidate["role"]: candidate for candidate in local_candidates}
    for role, reviewed_term in reviewed.items():
        requested = local_by_role.get(role)
        if requested is None or _terms_equivalent(
                role, requested, {"term": reviewed_term}):
            continue
        label = _COMMERCIAL_TERM_KEY_BY_ROLE.get(role, role).replace("_", " ")
        approved = {
            "key": _COMMERCIAL_TERM_KEY_BY_ROLE.get(role, role),
            "role": role, "term": reviewed_term, "specificity": 0,
        }
        conflict = _term_conflict_detail(role, [requested, approved])
        conflict.update({
            "reason": "run_local_override_conflict",
            "approved": _term_public(approved),
            "requested": _term_public(requested),
        })
        raise _terms_conflict_http(
            f"The explicit run-local {label} term conflicts with the "
            "approved reviewed term; it is not a silent override. "
            "Confirm the intended value.",
            [conflict])
    if reviewed:
        reviewed_roles = set(reviewed)
        for local_candidate in local_candidates:
            if local_candidate["role"] in reviewed_roles:
                terms.pop(local_candidate["key"], None)
        for role, term in reviewed.items():
            terms[_COMMERCIAL_TERM_KEY_BY_ROLE.get(role, role)] = term
    return _with_teaching_terms(teaching, terms, lesson_refs)


def _resolve_objective_sources(
    body: "EmployeeObjectiveStart",
    current_user: User,
    db: Session,
) -> List[Dict[str, Any]]:
    """Resolve an objective-only request's authorized source scope."""
    references = [dict(item) for item in (body.sources or [])
                  if isinstance(item, dict)]
    if not references and body.source_scope:
        from core.sheet_dataset_service import find_entries_sync

        scope = dict(body.source_scope or {})
        scope_workspace = str(scope.get("workspace_id") or "").strip()
        workspace_id = current_user.workspace_id or "default"
        if scope_workspace and scope_workspace != workspace_id:
            raise HTTPException(
                status_code=403,
                detail={
                    "error": "resource_workspace_mismatch",
                    "message": "The permitted source scope names a "
                               "different workspace.",
                },
            )
        entries = find_entries_sync(
            query=str(scope.get("query") or ""),
            workspace_id=workspace_id,
            limit=max(1, min(int(scope.get("limit") or 20), 50)),
        )
        try:
            chosen = select_resource_candidates(
                entries,
                objective=body.objective,
                scope_query=str(scope.get("query") or ""),
                explicit_sheet=scope.get("sheet"),
                required_count=max(
                    1, min(int(scope.get("required_count") or 1), 5)),
            )
        except AssignmentResourceError as exc:
            raise HTTPException(
                status_code=exc.status,
                detail={
                    "error": exc.code,
                    "message": str(exc),
                    "candidates": [
                        {
                            "dataset_name": item.get("dataset_name"),
                            "sheet": item.get("entity_name"),
                            "file_name": item.get("file_name"),
                            "columns": item.get("columns") or [],
                            "row_count": item.get("row_count"),
                            "coverage": item.get("coverage") or {},
                        }
                        for item in (exc.candidates or [])[:10]
                    ],
                },
            )
        if not chosen:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "resource_discovery_empty",
                    "message": (
                        "No authorized active resource matched the requested "
                        "scope. Name a permitted source or refresh the "
                        "connected catalog."),
                },
            )
        references = [{
            "dataset_name": item.get("dataset_name"),
            "sheet": item.get("entity_name"),
            "source_version": item.get("content_hash"),
            "kind": "workbook" if str(
                item.get("file_name") or "").lower().endswith(
                    (".xlsx", ".xls", ".csv")) else "document",
        } for item in chosen]
    if not references:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "source_scope_required",
                "message": (
                    "An objective-only employee request needs authorized "
                    "source access or a permitted discovery scope."),
            },
        )
    quote_item_formula_column = _validated_quote_item_formula_column(
        body, references)
    allow_internal = os.getenv("ATOM_ASSIGNMENT_ALLOW_INTERNAL_PATHS") == "1"
    resolved = []
    for index, reference in enumerate(references):
        resolution_reference = reference
        if quote_item_formula_column is not None and index == 0:
            # Do not hand the unresolved formula column to the generic
            # resolver: explicit-row validation remains strict for every
            # other caller. The route binds the validated column to the same
            # server-resolved catalog source below.
            resolution_reference = {
                key: value for key, value in reference.items()
                if key != "formula_column"
            }
        try:
            resolved_source = resolve_assignment_source(
                db, current_user, resolution_reference,
                allow_internal=allow_internal)
        except AssignmentResourceError as exc:
            raise HTTPException(
                status_code=exc.status,
                detail={"error": exc.code, "message": str(exc)})
        if quote_item_formula_column is not None and index == 0:
            resolved_source = _bind_quote_item_formula_source(
                resolved_source, quote_item_formula_column)
        resolved.append(resolved_source)
    return resolved


def _accepted_requested_quote_lines(
    body: "EmployeeObjectiveStart", current_user: User,
) -> Optional[Dict[str, Any]]:
    """Validate and seal requester demand lines with the authenticated actor.

    Only the accepted manual price-lookup line fields are persisted. Any
    price, source reference, evidence or other injected field fails closed,
    and duplicates are refused before the plan or launch record is written.
    """
    raw_lines = list(getattr(body, "quote_lines", None) or [])
    confirmed_currency = getattr(body, "confirmed_price_currency", None)
    if not raw_lines:
        if confirmed_currency is not None:
            raise HTTPException(
                status_code=422,
                detail="confirmed_price_currency requires quote_lines")
        return None
    accepted: List[Dict[str, Any]] = []
    seen = set()
    for index, raw in enumerate(raw_lines):
        try:
            line = (
                raw if isinstance(raw, QuoteLine)
                else QuoteLine.model_validate(raw))
        except Exception as exc:  # noqa: BLE001 - schema boundary
            raise HTTPException(
                status_code=422,
                detail=f"quote_lines[{index}] is invalid: {exc}") from exc
        if line.item_id in seen:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"duplicate quote_lines item_id {line.item_id!r}"))
        seen.add(line.item_id)
        accepted.append(line.manual_line())
    if len(accepted) > 500:
        raise HTTPException(
            status_code=422,
            detail="at most 500 quote_lines are accepted")
    if confirmed_currency is not None:
        if (not isinstance(confirmed_currency, str)
                or len(confirmed_currency) != 3
                or any(not ("A" <= character <= "Z")
                       for character in confirmed_currency)):
            raise HTTPException(
                status_code=422,
                detail=(
                    "confirmed_price_currency must be exactly three "
                    "uppercase ASCII letters"))
        mismatched = [
            line["item_id"] for line in accepted
            if line["currency"] != confirmed_currency
        ]
        if mismatched:
            raise HTTPException(
                status_code=422,
                detail=(
                    "confirmed_price_currency "
                    f"{confirmed_currency!r} does not match quote_lines "
                    f"currency for {mismatched}"))
    sealed: Dict[str, Any] = {
        "requester_id": current_user.id,
        "lines": accepted,
    }
    if confirmed_currency is not None:
        sealed["confirmed_price_currency"] = confirmed_currency
    return sealed


def _source_field(source: Mapping[str, Any], key: str) -> Any:
    value = source.get(key)
    if value not in (None, ""):
        return value
    binding = source.get("binding")
    if isinstance(binding, Mapping):
        return binding.get(key)
    return None


def _authorized_source_columns(
        source: Mapping[str, Any], path_value: Any) -> List[str]:
    metadata_columns: List[str] = []
    containers = [source]
    binding = source.get("binding")
    if isinstance(binding, Mapping):
        containers.append(binding)
    for container in containers:
        for key in ("columns", "schema"):
            raw_columns = container.get(key)
            if not isinstance(raw_columns, (list, tuple)):
                continue
            for item in raw_columns:
                if isinstance(item, Mapping):
                    item = item.get("column") or item.get("name")
                if isinstance(item, str) and item not in metadata_columns:
                    metadata_columns.append(item)
    actual_columns: List[str] = []
    if path_value:
        path = Path(str(path_value))
        if path.is_file() and path.suffix.lower() == ".parquet":
            try:
                from core.assignment_resources import _parquet_schema

                actual, _numeric = _parquet_schema(path)
            except Exception:  # noqa: BLE001 - metadata remains the fallback
                actual = []
            actual_columns = list(dict.fromkeys(
                str(column) for column in (actual or [])
                if column is not None))
    return actual_columns or metadata_columns


def _validated_quote_item_column(
    column: Any,
    resolved_sources: List[Dict[str, Any]],
    requested_quote_lines: Optional[Dict[str, Any]],
) -> Optional[str]:
    if column is None:
        return None
    if not isinstance(column, str) or not column.strip():
        raise HTTPException(
            status_code=422,
            detail="quote_item_column must be a non-empty string")
    if _is_internal_quote_column(column):
        raise HTTPException(
            status_code=422,
            detail=(
                "quote_item_column must name an authorized source column, "
                "not an internal marker"))
    if not requested_quote_lines:
        raise HTTPException(
            status_code=422,
            detail="quote_item_column requires exact accepted quote_lines")
    if len(resolved_sources or []) != 1:
        raise HTTPException(
            status_code=422,
            detail="quote_item_column requires exactly one authorized source")
    source = resolved_sources[0]
    if not isinstance(source, Mapping):
        raise HTTPException(
            status_code=422,
            detail="quote_item_column requires one authorized Parquet source")
    path_value = (
        _source_field(source, "path")
        or _source_field(source, "parquet_path"))
    representation = str(
        _source_field(source, "representation") or "").strip().lower()
    path_is_parquet = (
        bool(path_value)
        and Path(str(path_value)).suffix.lower() == ".parquet")
    if representation != "parquet_frame" and not path_is_parquet:
        raise HTTPException(
            status_code=422,
            detail="quote_item_column requires one authorized Parquet source")
    columns = _authorized_source_columns(source, path_value)
    allowed = [
        item for item in columns
        if not _is_internal_quote_column(item)
    ]
    if column not in allowed:
        raise HTTPException(
            status_code=422,
            detail=(
                f"quote_item_column {column!r} is missing or invalid for "
                "the authorized source schema"))
    return column


def _validated_quote_item_formula_column(
    body: "EmployeeObjectiveStart",
    references: List[Dict[str, Any]],
) -> Optional[str]:
    """Return an opt-in formula column whose row must be read from one item.

    A source reference with ``formula_column`` and no ``formula_row`` is a
    request to derive the original row from the server-scoped catalog read
    for one exact requested quote item. The row is never caller-supplied in
    this mode. Explicit ``formula_column`` + ``formula_row`` requests keep
    their existing behavior and return ``None`` here.
    """
    requests = [
        (index, reference.get("formula_column"))
        for index, reference in enumerate(references)
        if reference.get("formula_column") is not None
        and reference.get("formula_row") is None
    ]
    if not requests:
        return None

    def refused(message: str) -> HTTPException:
        return HTTPException(
            status_code=422,
            detail={
                "error": "invalid_formula_selection",
                "message": message,
            },
        )

    if len(references) != 1 or len(requests) != 1 or requests[0][0] != 0:
        raise refused(
            "formula_column without formula_row requires exactly one "
            "authorized source and one exact requested item.")
    formula_column = requests[0][1]
    if (not isinstance(formula_column, str) or not formula_column
            or _is_internal_quote_column(formula_column)):
        raise refused(
            "formula_column must name an exact non-internal physical source "
            "column.")
    quote_item_column = getattr(body, "quote_item_column", None)
    if (not isinstance(quote_item_column, str)
            or not quote_item_column.strip()
            or _is_internal_quote_column(quote_item_column)):
        raise refused(
            "formula_column without formula_row requires quote_item_column "
            "for one exact requested item.")
    if len(list(getattr(body, "quote_lines", None) or [])) != 1:
        raise refused(
            "formula_column without formula_row requires exactly one "
            "quote_lines item; multi-line requests need an explicit "
            "formula_row.")
    return formula_column


def _bind_quote_item_formula_source(
    resolved_source: Any,
    formula_column: str,
) -> Dict[str, Any]:
    """Validate and mark one catalog source for item-derived formula rows."""
    if (not isinstance(resolved_source, Mapping)
            or str(resolved_source.get("kind") or "") != "workbook"
            or str(resolved_source.get("representation") or "") != "parquet_frame"
            or resolved_source.get("internal_fixture")):
        raise HTTPException(
            status_code=422,
            detail={
                "error": "invalid_formula_selection",
                "message": (
                    "formula_column without formula_row requires a "
                    "server-resolved catalog workbook Parquet source."),
            },
        )
    raw_columns = resolved_source.get("columns")
    columns = raw_columns if isinstance(raw_columns, (list, tuple)) else []
    sheet_columns = [
        column for column in columns if column != "__sheet_row"
    ]
    if sheet_columns.count(formula_column) != 1:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "invalid_formula_selection",
                "message": (
                    f"formula_column {formula_column!r} is missing or "
                    "ambiguous for the authorized source schema."),
            },
        )
    marked = dict(resolved_source)
    marked["formula_column"] = formula_column
    marked["formula_row_from_quote_item"] = True
    return marked


def _quote_item_formula_provenance(
    resolved_sources: List[Dict[str, Any]],
    quote_item_column: Optional[str],
    requested_quote_lines: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Seal the server-authorized source identity for a derived formula row."""
    marked = [
        source for source in (resolved_sources or [])
        if isinstance(source, Mapping)
        and source.get("formula_row_from_quote_item") is True
    ]
    if not marked:
        return None
    lines = (
        requested_quote_lines.get("lines")
        if isinstance(requested_quote_lines, Mapping) else None
    )
    if (len(marked) != 1 or len(resolved_sources or []) != 1
            or not isinstance(quote_item_column, str) or not quote_item_column
            or not isinstance(lines, list) or len(lines) != 1
            or not isinstance(lines[0], Mapping)):
        raise HTTPException(
            status_code=422,
            detail={
                "error": "invalid_formula_selection",
                "message": (
                    "formula_column without formula_row requires exactly one "
                    "authorized source and one exact requested quote item."),
            },
        )
    source = marked[0]
    item_id = lines[0].get("item_id")
    formula_column = source.get("formula_column")
    if (not isinstance(item_id, str) or not item_id
            or not isinstance(formula_column, str) or not formula_column):
        raise HTTPException(
            status_code=422,
            detail={
                "error": "invalid_formula_selection",
                "message": (
                    "formula_column without formula_row requires one exact "
                    "requested item and one exact formula column."),
            },
        )
    return {
        "mode": "quote_item",
        "step_id": "source-1",
        "formula_column": formula_column,
        "quote_item_column": quote_item_column,
        "item_id": item_id,
        "resource_id": str(source.get("resource_id") or ""),
        "source_version": str(source.get("source_version") or ""),
        "sheet": str(source.get("sheet") or ""),
    }


_SOURCE_IDENTITY_KEYS = (
    "resource_id", "source_version", "dataset_name", "sheet", "external_id",
)


def _source_identity(binding: Any) -> Optional[Dict[str, str]]:
    if not isinstance(binding, Mapping):
        return None
    return {
        key: "" if binding.get(key) in (None, "") else str(binding.get(key))
        for key in _SOURCE_IDENTITY_KEYS
    }


def _same_resolved_source(
        binding: Mapping[str, Any], source: Mapping[str, Any]) -> bool:
    if not isinstance(binding, Mapping) or not isinstance(source, Mapping):
        return False
    try:
        canonical = resource_binding(source)
    except Exception:  # noqa: BLE001 - unresolvable source has no identity
        return False
    expected = _source_identity(canonical)
    actual = _source_identity(binding)
    if expected is None or actual is None or not any(expected.values()):
        return False
    return expected == actual


def _apply_quote_item_filter(
    plan: Dict[str, Any],
    source: Mapping[str, Any],
    column: str,
    item_ids: List[str],
) -> None:
    candidates = [
        step for step in plan.get("steps") or []
        if isinstance(step, Mapping)
        and str(step.get("adapter") or "") == "dataset.read"
    ]
    if not candidates:
        raise HTTPException(
            status_code=422,
            detail=(
                "quote_item_column requires a corresponding dataset.read "
                "source step"))
    matched = []
    for step in candidates:
        inputs = step.get("inputs")
        if not isinstance(inputs, Mapping):
            continue
        binding = inputs.get("resource_binding")
        if not isinstance(binding, Mapping):
            continue
        if _same_resolved_source(binding, source):
            matched.append(step)
    if not matched:
        raise HTTPException(
            status_code=422,
            detail=(
                "quote_item_column requires a corresponding dataset.read "
                "source step"))
    predicate = {
        "column": column,
        "operator": "in",
        "value": list(item_ids),
    }
    prepared = []
    for step in matched:
        inputs = step.get("inputs")
        if not isinstance(inputs, Mapping):
            continue
        existing = inputs.get("filters")
        if existing is None:
            predicates: List[Any] = []
        elif isinstance(existing, list):
            predicates = list(existing)
        elif isinstance(existing, Mapping):
            predicates = [dict(existing)]
        elif isinstance(existing, (tuple, set)):
            predicates = list(existing)
        else:
            raise HTTPException(
                status_code=422,
                detail=(
                    "quote_item_column requires dataset.read filters "
                    "to be a list, mapping, tuple or set"))
        if predicate not in predicates:
            predicates.append(predicate)
        prepared.append((step, predicates))
    for step, predicates in prepared:
        inputs = step.get("inputs")
        if not isinstance(inputs, dict):
            inputs = dict(inputs)
            step["inputs"] = inputs
        inputs["filters"] = predicates


def _apply_quote_item_formula_column(
    plan: Dict[str, Any],
    source: Mapping[str, Any],
    formula_column: str,
) -> None:
    """Bind the auto-derived formula column to the matching source step."""
    candidates = [
        step for step in plan.get("steps") or []
        if isinstance(step, Mapping)
        and str(step.get("adapter") or "") == "dataset.read"
    ]
    matched = []
    for step in candidates:
        inputs = step.get("inputs")
        if not isinstance(inputs, Mapping):
            continue
        binding = inputs.get("resource_binding")
        if isinstance(binding, Mapping) and _same_resolved_source(binding, source):
            matched.append(step)
    if len(matched) != 1:
        raise HTTPException(
            status_code=422,
            detail=(
                "formula_column without formula_row requires one matching "
                "dataset.read source step"))
    step = matched[0]
    inputs = step.get("inputs")
    if not isinstance(inputs, dict):
        inputs = dict(inputs or {})
        step["inputs"] = inputs
    if inputs.get("formula_row") is not None or (
            inputs.get("formula_column") not in (None, formula_column)):
        raise HTTPException(
            status_code=422,
            detail=(
                "formula_column without formula_row cannot be combined with "
                "an explicit formula selection"))
    inputs["formula_column"] = formula_column
    inputs["formula_row_from_quote_item"] = True


@router.get("/connected-reads")
async def connected_reads(
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    from core.action_registry import action_registry
    from core.employee_connected_reads import connected_read_view

    definitions = action_registry.get_all_definitions()
    if isinstance(definitions, dict):
        definitions = definitions.values()

    actions = []
    for action in definitions or []:
        view = connected_read_view(action)
        if view is not None:
            actions.append(view)
    return {"actions": actions}


def _employee_action_views(
    authorized_actions: List[str],
) -> List[Dict[str, Any]]:
    from core.action_registry import action_registry
    from core.employee_connected_reads import connected_read_view

    views: List[Dict[str, Any]] = []
    for name in authorized_actions:
        name = str(name or "").strip()
        if not name or name in (
                "retrieve", "calculate", "present", "outbound", "send",
                "edit", "delete"):
            continue
        action = action_registry.get_action(name)
        if action is None:
            raise HTTPException(
                status_code=422,
                detail=f"registered action '{name}' is not available")
        view = {
            "action": name,
            "effect": _registered_action_effect(action),
            "description": getattr(action, "description", "") or "",
        }
        connected_read = connected_read_view(action)
        if connected_read is not None:
            view["parameters_schema"] = connected_read["parameters_schema"]
        views.append(view)
    return views


def _employee_llm_for_scope(db: Session, workspace_id: str, tenant_id: str):
    """Build the employee consumer for an already-authorized scope.

    The interactive route has a ``User``; restart recovery only has the run's
    durable workspace/tenant binding. Both paths must use the SAME consumer,
    so the scope-based builder is the single implementation and the route is a
    thin adapter over it.
    """
    try:
        from core.llm_service import LLMService
        return LLMService(
            db=db,
            workspace_id=workspace_id or "default",
            tenant_id=tenant_id or "default",
        )
    except Exception:  # noqa: BLE001 — deterministic fallback remains
        return None


def _employee_llm(current_user: User, db: Session):
    return _employee_llm_for_scope(
        db,
        current_user.workspace_id or "default",
        current_user.tenant_id or "default",
    )


def _employee_provider_model() -> Optional[tuple]:
    """Operator-declared employee serving pin, e.g. ollama:llama3.1:8b."""
    raw = os.getenv("ATOM_EMPLOYEE_PROVIDER_MODEL", "").strip()
    if ":" not in raw:
        return None
    provider, model = raw.split(":", 1)
    provider, model = provider.strip(), model.strip()
    return (provider, model) if provider and model else None


def _record_graduation_route_decision(
    executor: Any, run_id: str, decision: Optional[Mapping[str, Any]],
) -> None:
    """Append the durable repeat-task route decision (audit + effect gate).

    The assignment executor's autonomy re-check reads this entry back after a
    durable wait/restart, so the log — not a cache — carries the decision.
    The full comparison payload stays in the decision object; the log carries
    its digest for audit without bloating the run record.
    """
    if not isinstance(decision, Mapping):
        return
    entry = dict(decision)
    comparison = entry.pop("comparison", None)
    if comparison is not None:
        import hashlib

        entry["comparison_digest"] = hashlib.sha256(json.dumps(
            comparison, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
    try:
        executor.lifecycle.runs.append_decision(run_id, entry)
    except Exception:  # noqa: BLE001 — routing attribution cannot break the job
        pass


def _record_route_identity(
    executor: Any,
    run_id: str,
    route_pin: tuple,
    route_decision: Optional[Dict[str, Any]],
    result: Any,
) -> None:
    """Validate the provider response identity of one graduation-pinned call.

    A missing or conflicting served identity makes the result ineligible for
    autonomous use; the classification is appended durably so the assignment
    executor's effect gate reads it back after any wait/restart.
    """
    from core.llm.graduation_route import (
        STATE_PINNED, IDENTITY_VERIFIED, response_build_identity,
        validate_served_identity,
    )

    if not isinstance(route_decision, Mapping):
        return
    routing = (result or {}).get("routing") if isinstance(result, Mapping) else None
    # The benchmark build bound at resolution is what the accepted response
    # must echo. The callable route stays the pin; the build is a separate
    # identity. Recording both lets the durable effect gate reject a missing
    # or changed echo after a restart.
    identity_state = validate_served_identity(
        route_pin, routing,
        expected_build=route_decision.get("selected_build"))
    route_decision["identity_state"] = identity_state
    route_decision["identity_build"] = response_build_identity(routing)
    route_decision["autonomous_eligible"] = (
        identity_state == IDENTITY_VERIFIED
        and route_decision.get("route_state") == STATE_PINNED)
    _record_graduation_route_decision(executor, run_id, route_decision)


def _route_expected_identity(
    route_pin: Optional[tuple],
    route_decision: Optional[Mapping[str, Any]],
) -> tuple:
    """The SERVER-bound expected route/build for one qualification dispatch.

    Only a durable repeat-task decision that actually produced a dispatchable
    pin has an expected identity. The values come from the CURRENT decision
    (``selected_route``/``selected_build``) — never from a prior response's
    ``identity_build`` and never from client plan metadata. A raw operator pin
    without a server benchmark decision keeps its historical contract (no
    expected identity), so it is not narrowed by this gate.
    """
    if not route_pin or not isinstance(route_decision, Mapping):
        return None, None
    return tuple(route_pin), route_decision.get("selected_build")


def _record_route_marker(
    executor: Any, run_id: str, decision: Optional[Mapping[str, Any]],
) -> None:
    """Bind repeat-task applicability to independently durable plan state.

    The marker is written onto the assignment plan itself (CAS-validated),
    so the assignment executor's effect gate can require supervision even
    when the run's decision log is lost, truncated or unreadable after a
    restart. A failed marker write keeps the decision log as the remaining
    applicability source and is logged, never swallowed silently.
    """
    if not isinstance(decision, Mapping):
        return
    from core.llm.graduation_route import ROUTE_DECISION_KIND

    marker = {
        "schema": "atom-repeat-task-route-marker-1",
        "kind": str(decision.get("kind") or ROUTE_DECISION_KIND),
        "agent_id": str(decision.get("agent_id") or ""),
        "route_state": str(decision.get("route_state") or ""),
        "selected_route": copy.deepcopy(decision.get("selected_route")),
        "selected_build": decision.get("selected_build"),
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }

    def compute(record, current):
        updated = copy.deepcopy(current)
        updated["repeat_task_route"] = marker
        return updated, marker

    try:
        executor.lifecycle.mutate_assignment(
            run_id, compute, rationale="repeat-task route marker")
    except Exception as exc:  # noqa: BLE001 — decision log stays the backup
        logger.warning(
            "assignment %s: durable repeat-task route marker not persisted: "
            "%s", decision.get("assignment_id") or run_id, exc)


def _repeat_task_route_economics_provider(record: Mapping[str, Any]):
    """Trusted current economics for the repeat-task resolver.

    Kept as a small seam so tests can inject a fake price authority without
    reading a developer/owner pricing cache. Production uses the existing
    configured per-token pricing authority with an explicit workload basis.
    """
    from core.llm.route_economics import provider_for_assignment

    assignment = (record or {}).get("assignment") or {}
    return provider_for_assignment(assignment)


def _repeat_task_candidate_filter(
    llm: Any, workspace_id: str, tenant_id: str,
):
    """Existing provider/credential/policy scope check before economic pinning.

    This is not a new credential reader: it reuses the same
    ``build_provider_model_pin`` gate the pinned dispatch uses. Budget
    admission remains the BYOK hard-stop authority at dispatch time.
    """
    if llm is None or not callable(getattr(llm, "_get_handler", None)):
        return None
    from core.llm.pinned_planning import build_provider_model_pin

    def _filter(item: Mapping[str, Any]):
        provider = str(item.get("provider") or "").strip()
        model = str(item.get("model") or "").strip()
        pin = build_provider_model_pin(
            llm, provider, model,
            workspace_id=workspace_id or None,
            tenant_id=tenant_id or None,
        )
        if pin.get("provider_model"):
            return True
        return {
            "eligible": False,
            "reason": "provider_scope_ineligible",
        }

    return _filter


def _resolve_assignment_graduation_route(
    executor: Any,
    run_id: str,
    record: Mapping[str, Any],
    llm: Any,
) -> Dict[str, Any]:
    """Resolve the repeat-task route from durable graduation evidence.

    Reads the agent's committed qualification baseline and benchmark binding,
    requires the current assignment's server-derived workload identity to
    match that binding, revalidates fresh same-benchmark evidence for every
    evidenced route against the established baseline (the receipt's original
    serving model), and filters the selected route through the existing
    capability profile plus the structured qualification pin before any
    attempt. The durable evidence governs the repeat-task scope; the
    caller/operator pin only keeps governing when no comparable receipt pins
    a route. Returns ``{"decision": ..., "pin": ...}``.
    """
    from core.llm.graduation_route import (
        ROUTE_DECISION_KIND, STATE_PINNED, STATE_UNROUTED,
        filter_route_for_attempt, resolve_repeat_task_route,
    )

    assignment = record.get("assignment") or {}
    provenance = assignment.get("provenance") or {}
    agent_id = str(provenance.get("agent_id") or "").strip()
    if not agent_id:
        return {"decision": None, "pin": None}
    decision: Optional[Dict[str, Any]] = None
    pin: Optional[tuple] = None
    qualification_authority: Any = None
    try:
        with executor.lifecycle.runs._sessions()() as db:
            from core.models import AgentRegistry

            agent = db.get(AgentRegistry, agent_id)
            if agent is None:
                return {"decision": None, "pin": None}
            workspace_id = (
                str(assignment.get("workspace_id") or "")
                or str(getattr(agent, "workspace_id", "") or ""))
            tenant_id = (
                str(assignment.get("tenant_id") or "")
                or str(getattr(agent, "tenant_id", "") or ""))
            # Discovery measured evidence: the same profile-scoped feedback
            # layer the attempt filter consults, so a quarantined route is
            # excluded from discovery instead of winning selection and
            # demoting the resolution. Unknown evidence is the prior.
            try:
                from core.llm.capability_profiles import (
                    load_feedback_evidence,
                    resolve_capability_profile,
                )
                from core.llm.graduation_route import ROUTE_PROFILE

                measured = load_feedback_evidence(
                    resolve_capability_profile(ROUTE_PROFILE, None, ""),
                    workspace_id=workspace_id, tenant_id=tenant_id,
                )
            except Exception as exc:  # noqa: BLE001 — evidence is the prior
                logger.debug(
                    "assignment %s: discovery evidence lookup skipped: %s",
                    assignment.get("assignment_id"), exc)
                measured = {}
            decision = resolve_repeat_task_route(
                db, agent, assignment=record.get("assignment"),
                measured_evidence=measured,
                route_economics_provider=(
                    _repeat_task_route_economics_provider(record)),
                candidate_filter=_repeat_task_candidate_filter(
                    llm, workspace_id, tenant_id),
            )
            if decision.get("route_state") == STATE_PINNED:
                selected = decision.get("selected_route") or {}
                ranked = {
                    f"{item.get('provider')}/{item.get('model')}": item
                    for item in decision.get("ranked_routes") or []
                }
                score = (ranked.get(
                    f"{selected.get('provider')}/"
                    f"{selected.get('model')}") or {}).get("score")
                allowed = filter_route_for_attempt(
                    selected,
                    quality=score,
                    workspace_id=workspace_id,
                    tenant_id=tenant_id,
                    llm_service=llm,
                )
                decision["capability_filter"] = {
                    "allowed": allowed.get("allowed"),
                    "reasons": allowed.get("reasons") or [],
                }
                if allowed.get("allowed") and allowed.get("pin"):
                    pin = tuple(allowed["pin"])
                    # SERVER-MINTED MEASURED AUTHORITY. The resolver has
                    # already proven the measured route/receipt/binding; this
                    # reference lets the dispatch floor revalidate the SAME
                    # measurement instead of re-deriving a static prior. It
                    # carries identifiers only -- the handler re-reads every
                    # value from durable state and refuses stale/foreign/
                    # tampered material.
                    try:
                        from core.llm.qualification_authority import (
                            authority_from_route_decision,
                        )
                        from core.llm.graduation_route import ROUTE_PROFILE

                        qualification_authority = (
                            authority_from_route_decision(
                                decision, profile_name=ROUTE_PROFILE))
                    except Exception as exc:  # noqa: BLE001 — no authority
                        logger.debug(
                            "assignment %s: qualification authority not "
                            "minted: %s",
                            assignment.get("assignment_id"), exc)
                        qualification_authority = None
                    if qualification_authority is not None:
                        authority_payload = (
                            qualification_authority.as_dict())
                        decision["qualification_authority"] = (
                            authority_payload)
                        # Dispatch carries the serializable reference, not
                        # the in-process dataclass; the handler revalidates
                        # from durable state either way.
                        qualification_authority = authority_payload
                else:
                    decision["route_state"] = "supervised"
                    decision["selected_route"] = None
                    decision["reasons"] = list(decision.get("reasons") or [])
                    decision["reasons"].extend(
                        allowed.get("reasons") or ["capability_filter_refused"])
                    decision["autonomous_eligible"] = False
    except Exception as exc:  # noqa: BLE001 — fail closed to the normal path
        logger.warning(
            "assignment %s: graduation route resolution unavailable: %s",
            assignment.get("assignment_id"), exc)
        decision = {
            "kind": ROUTE_DECISION_KIND,
            "route_state": "supervised",
            "agent_id": agent_id,
            "reasons": ["route_resolution_unavailable"],
            "identity_state": None,
            "autonomous_eligible": False,
        }
    if decision is not None and decision.get("route_state") != STATE_UNROUTED:
        decision["kind"] = ROUTE_DECISION_KIND
        decision.setdefault("agent_id", agent_id)
        decision.setdefault("identity_state", None)
        decision.setdefault("autonomous_eligible", False)
        _record_graduation_route_decision(executor, run_id, decision)
        _record_route_marker(executor, run_id, decision)
    return {
        "decision": decision,
        "pin": pin,
        "qualification_authority": qualification_authority,
    }


@router.get("/launch-scope")
def assignment_launch_scope(
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    from core.assignment_launch_write_service import current_launch_scope
    return {"scope": current_launch_scope(db, current_user)}


@router.post("")
async def start_assignment(
    body: AssignmentStart,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Start a new task, or inspect the same explicitly identified launch."""
    if body.idempotency_key is not None:
        return await _original_assignment_launch(body, current_user, db)
    plan, employee_id = await _prepare_assignment(body, current_user, db)
    executor = _executor({
        "workspace_id": current_user.workspace_id or "default",
        "tenant_id": current_user.tenant_id or "default",
    })
    record = executor.create_assignment(
        body.conversation_id or f"chat-assignment-{uuid.uuid4().hex[:12]}",
        body.objective,
        assignment=plan,
        employee_id=employee_id,
        workspace_id=current_user.workspace_id or "default",
        tenant_id=current_user.tenant_id or "default",
        entities=[],
        requested_fields=[],
    )
    status = await executor.execute(record["run_id"], max_steps=12)
    return {
        "run_id": record["run_id"],
        "assignment": status,
        "plan_revision": plan.get("plan_revision"),
        "teaching_revision": (
            plan.get("teaching_snapshot") or {}).get("revision"),
    }


@router.post("/reconcile-launch")
async def reconcile_assignment_launch(
    body: AssignmentStart,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Inspect only the original admission; never prepare or dispatch work."""
    if body.idempotency_key is None:
        raise HTTPException(status_code=422, detail="Original idempotency_key is required")
    return await _original_assignment_launch(body, current_user, db, read_only=True)


@router.post("/cancel-launch")
async def cancel_assignment_launch_request(
    body: AssignmentStart, current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Seal the original request or return its already-committed task; never undo work."""
    if body.idempotency_key is None:
        raise HTTPException(status_code=422, detail="Original idempotency_key is required")
    return await _original_assignment_launch(body, current_user, db, cancel_only=True)


async def _original_assignment_launch(body, current_user, db, *, read_only=False, cancel_only=False):
    from core.assignment_launch_write_service import admit_original_launch

    payload = body.model_dump(exclude={"idempotency_key", "original_scope"})
    if payload.get("corrects_run_id") is None:
        payload.pop("corrects_run_id", None)

    async def prepare(principal):
        return await _prepare_assignment(body.model_copy(deep=True), principal, db)

    result = await admit_original_launch(
        db, actor_user=current_user, key=body.idempotency_key, payload=payload,
        prepare=prepare, executor_factory=_executor, read_only=read_only,
        cancel_only=cancel_only, expected_scope=body.original_scope)
    if result.get("status") not in ("verified", "already_applied"):
        raise HTTPException(status_code=int(result.get("http_status") or 503), detail=result)
    data = result["data"]
    identity = {"request_id": body.idempotency_key, "actor_id": data["actor_id"],
                "workspace_id": data["workspace_id"], "tenant_id": data["tenant_id"]}
    if data.get("cancelled") is True:
        return {"status": "cancelled", "cancelled": True, "original_effect": "none", "run_id": None,
                "launch_identity": identity, "launch_operation_id": data["operation_id"],
                "launch_verification": {**data["verification"], "effect_scope": "request_cancellation"}}
    executor = _executor(data)
    # A receipt replay is inspection, including cancelled/terminal/planned work.
    # Existing startup recovery owns a crash before the initial dispatch.
    status = (await executor.execute(data["run_id"], max_steps=12)
              if result["status"] == "verified" and not read_only and not cancel_only
              else executor.status(data["run_id"]))
    return {"run_id": data["run_id"], "assignment": status,
            "plan_revision": data["plan_revision"], "teaching_revision": data["teaching_revision"],
            "launch_verification": data["verification"], "launch_operation_id": data["operation_id"],
            "launch_identity": identity}


def _can_link_correction(record: Mapping[str, Any]) -> bool:
    """One durable predicate shared by validation and the list projection."""
    assignment = record.get("assignment") if isinstance(record, Mapping) else None
    if not isinstance(assignment, Mapping):
        return False
    status = assignment.get("status")
    if status == "completed":
        return True
    if status != "waiting":
        return False
    steps = assignment.get("steps")
    revision = record.get("task_revision") or {}
    unresolved = revision.get("unresolved") or [] if isinstance(revision, Mapping) else None
    if (
        not isinstance(steps, list) or not steps
        or not isinstance(revision, Mapping)
        or not isinstance(unresolved, list)
    ):
        return False
    from core.task_lifecycle import open_unresolved_questions
    questions = open_unresolved_questions(record)
    open_questions = [
        (question_id, question_step_id)
        for question in questions if isinstance(question, Mapping)
        if (question_id := question.get("question_id"))
        and isinstance(question_id, str) and question_id.strip()
        if (question_step_id := question.get("step_id"))
        and isinstance(question_step_id, str) and question_step_id.strip()
        if question.get("kind") in ("missing_evidence", "missing_prerequisite")
    ]
    for step in steps:
        if not isinstance(step, Mapping) or step.get("status") != "waiting":
            continue
        waiting = step.get("waiting")
        if not isinstance(waiting, Mapping):
            continue
        if (waiting.get("state"), waiting.get("party"), waiting.get("resume_on")) != (
                "waiting_for_person", "owner", "answer"):
            continue
        step_id, gap_ids = step.get("step_id"), step.get("gap_ids")
        if not isinstance(step_id, str) or not step_id.strip() or not isinstance(gap_ids, list):
            continue
        gap_question_ids = [item for item in gap_ids if isinstance(item, str) and item.strip()]
        if not gap_question_ids:
            continue
        for question_id, question_step_id in open_questions:
            if question_step_id == step_id and question_id in gap_question_ids:
                return True
    return False


def _validate_corrects_run_id(value: Optional[str], current_user: User) -> Optional[str]:
    if value is None:
        return None
    run_id = str(value).strip()
    if not run_id or len(run_id) > 128:
        raise HTTPException(status_code=422, detail="corrects_run_id is invalid")
    run = _scoped_run(run_id, current_user)
    if (
        run.get("tenant_id") != (current_user.tenant_id or "default")
        or run.get("workspace_id") != (current_user.workspace_id or "default")
        or run.get("created_by") != current_user.id
    ):
        raise HTTPException(status_code=404, detail="Assignment not found")
    record = _executor(run).lifecycle.get_task(run_id) or {}
    if not _can_link_correction(record):
        raise HTTPException(
            status_code=422,
            detail=(
                "Corrected assignment must be completed or waiting on an "
                "owner answer for a missing-evidence or missing-prerequisite gap"
            ),
        )
    return run_id


async def _prepare_assignment(body: AssignmentStart, current_user: User, db: Session):
    """Existing source, teaching and planner preparation; no task dispatch."""
    # Only an explicit reviewed-quantity calculation carries the reviewed
    # formula scope into provenance. The planner/executor still validates the
    # calculation, source binding and role/scope match; this route does not
    # authorize any of them.
    reviewed_quantity_launch = bool(
        isinstance(body.calculation, Mapping)
        and "reviewed_quantity" in body.calculation)
    corrects_run_id = _validate_corrects_run_id(body.corrects_run_id, current_user)
    if not str(body.objective or "").strip():
        raise HTTPException(status_code=422, detail="objective is required")
    proposed_public_only = bool(
        body.proposed_steps
        and all(_is_canonical_public_citation_step(step)
                for step in body.proposed_steps))
    public_lookup_requested = (
        body.public_search is not None or proposed_public_only)
    if body.discover and not body.sources:
        from core.sheet_dataset_service import find_entries_sync

        scope = dict(body.source_scope or {})
        scope_workspace = str(scope.get("workspace_id") or "").strip()
        workspace_id = current_user.workspace_id or "default"
        if scope_workspace and scope_workspace != workspace_id:
            raise HTTPException(
                status_code=403,
                detail={
                    "error": "resource_workspace_mismatch",
                    "message": (
                        "The permitted source scope names a different "
                        "workspace."),
                },
            )
        entries = find_entries_sync(
            query=str(scope.get("query") or ""),
            workspace_id=workspace_id,
            limit=max(1, min(int(scope.get("limit") or 20), 50)),
        )
        try:
            chosen_entries = select_resource_candidates(
                entries,
                objective=body.objective,
                scope_query=str(scope.get("query") or ""),
                explicit_sheet=scope.get("sheet"),
                required_count=max(
                    1, min(int(scope.get("required_count") or 1), 5)),
            )
        except AssignmentResourceError as exc:
            raise HTTPException(
                status_code=exc.status,
                detail={
                    "error": exc.code,
                    "message": str(exc),
                    "candidates": [
                        {
                            "dataset_name": item.get("dataset_name"),
                            "sheet": item.get("entity_name"),
                            "file_name": item.get("file_name"),
                            "columns": item.get("columns") or [],
                            "row_count": item.get("row_count"),
                            "coverage": item.get("coverage") or {},
                        }
                        for item in (exc.candidates or [])[:10]
                    ],
                },
            )
        if not chosen_entries:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "resource_discovery_empty",
                    "message": (
                        "No authorized active resource matched the requested "
                        "scope. Name a permitted source or refresh the "
                        "connected catalog."),
                    "next_action": "Refresh the connected source or widen "
                                    "the permitted scope explicitly.",
                },
            )
        body.sources = [{
            "dataset_name": chosen.get("dataset_name"),
            "sheet": chosen.get("entity_name"),
            "source_version": chosen.get("content_hash"),
            "kind": "workbook" if str(
                chosen.get("file_name") or "").lower().endswith(
                    (".xlsx", ".xls", ".csv")) else "document",
        } for chosen in chosen_entries]
    if not body.sources and not public_lookup_requested:
        raise HTTPException(
            status_code=422,
            detail="at least one authorized source is required")
    has_proposed_external = any(
        str((step or {}).get("effect") or "") == "external"
        for step in (body.proposed_steps or []))
    if (not body.deliverables and not body.outbound
            and not has_proposed_external
            and not public_lookup_requested):
        raise HTTPException(
            status_code=422,
            detail=(
                "at least one deliverable, outbound action or proposed "
                "external step is required"))
    employee = current_user
    # Bootstrap admin rows can carry NULL workspace/tenant columns while the
    # rest of the app resolves them to "default". Compare against the same
    # effective scope so the default employee is selectable on a fresh install.
    workspace_id = current_user.workspace_id or "default"
    tenant_id = current_user.tenant_id or "default"
    if body.employee_id and body.employee_id != current_user.id:
        employee = db.query(User).filter(
            User.id == body.employee_id,
            User.workspace_id == workspace_id,
            User.tenant_id == tenant_id,
        ).first()
        if employee is None:
            raise HTTPException(status_code=404, detail="Employee not found")
        if not user_meets_role(current_user, UserRole.TEAM_LEAD):
            raise HTTPException(
                status_code=403,
                detail="Only a supervisor may assign work to another employee")
    if body.agent_id:
        agent = db.query(AgentRegistry).filter(
            AgentRegistry.id == body.agent_id,
            AgentRegistry.workspace_id == workspace_id,
            AgentRegistry.tenant_id == tenant_id,
        ).first()
        if agent is None:
            raise HTTPException(status_code=404, detail="Employee agent not found")

    allow_internal = os.getenv("ATOM_ASSIGNMENT_ALLOW_INTERNAL_PATHS") == "1"
    resolved_sources = []
    for reference in body.sources:
        try:
            resolved_sources.append(resolve_assignment_source(
                db, current_user, reference, allow_internal=allow_internal))
        except AssignmentResourceError as exc:
            raise HTTPException(
                status_code=exc.status,
                detail={"error": exc.code, "message": str(exc)})
    if not resolved_sources and not public_lookup_requested:
        raise HTTPException(
            status_code=422, detail="no authorized source resolved")

    _method_lessons: List[Dict[str, Any]] = []
    if body.calculation is None and body.agent_id:
        from core.conversation_learning import applicable_method_lessons
        from core.student_learning_service import lesson_context_requirements

        _workspace = current_user.workspace_id or "default"
        _method_resolution = applicable_method_lessons(
            db, body.agent_id, body.task_context, workspace_id=_workspace)
        if _method_resolution.get("status") == "conflict":
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "teaching_context_conflict",
                    "message": (
                        "Equally specific taught methods conflict for this "
                        "context; confirm which scope governs."),
                    "lessons": [
                        {"lesson_id": item["entry"].get("id"),
                         "topic": item["entry"].get("topic")}
                        for item in _method_resolution.get("lessons") or []
                    ],
                },
            )
        if _method_resolution.get("status") == "applicable":
            _method_lessons = list(_method_resolution.get("lessons") or [])
            try:
                body.calculation = build_conversation_calculation(
                    _method_lessons[0]["entry"], resolved_sources)
            except TaughtCalculationError as exc:
                raise HTTPException(
                    status_code=exc.status,
                    detail={
                        "error": exc.code,
                        "message": str(exc),
                        **dict(exc.detail or {}),
                    },
                )
        else:
            _requirements = lesson_context_requirements(
                db, body.agent_id, body.task_context,
                workspace_id=_workspace, query=body.objective)
            if _requirements.get("mismatch"):
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": "teaching_context_mismatch",
                        "message": (
                            "The established task context does not match the "
                            "taught guidance for this assignment."),
                        "conflicts": list(
                            _requirements.get("conflicts") or []),
                    },
                )
            if _requirements.get("needs_context"):
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": "teaching_context_unresolved",
                        "message": (
                            "Taught guidance cannot govern this assignment "
                            "until the missing context is confirmed."),
                        "missing": list(_requirements.get("missing") or []),
                        "lesson_ids": list(
                            _requirements.get("lesson_ids") or []),
                    },
                )

    if body.calculation is None and resolved_sources:
        try:
            body.calculation = derive_aggregate_spec(
                body.objective, resolved_sources)
        except AssignmentResourceError as exc:
            raise HTTPException(
                status_code=exc.status,
                detail={
                    "error": exc.code,
                    "message": str(exc),
                    "candidates": list(exc.candidates or [])[:20],
                },
            )
        if body.calculation == {"aggregate": {"operation": "count"}}:
            if any(
                item.get("reply_from_total") is True
                for item in body.deliverables
            ):
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": "explicit_row_count_required",
                        "message": (
                            "Choose Count source rows to count rows including "
                            "duplicates."
                        ),
                    },
                )

    output_types = [
        {
            "document": "document",
            "spreadsheet": "spreadsheet",
            "presentation": "presentation",
            "email_draft": "email",
        }.get(str(item.get("kind") or "").lower(), "")
        for item in body.deliverables
    ]
    if body.outbound:
        output_types.append("email")
    outbound_recipients = list((body.outbound or {}).get("to") or [])
    teaching_recipient = str(
        (outbound_recipients[0] if outbound_recipients else "")
        or (body.task_context or {}).get("recipient") or "") or None
    teaching_scope = str(
        (body.task_context or {}).get("task_scope") or "") or None
    teaching = _teaching_snapshot_for_start(
        db,
        agent_id=body.agent_id,
        workspace_id=current_user.workspace_id or "default",
        output_types=[item for item in output_types if item],
        task_context=body.task_context,
        recipient=teaching_recipient,
        task_scope=teaching_scope,
        now=datetime.now(timezone.utc).isoformat(),
    )
    if _method_lessons:
        _effective = list(teaching.get("effective_lesson_ids") or [])
        for _item in _method_lessons:
            _effective.append({
                "id": _item["entry"].get("id"),
                "revision": _item["entry"].get("revision") or 1,
            })
        teaching["effective_lesson_ids"] = _effective
    if body.calculation is None and resolved_sources:
        try:
            body.calculation = build_taught_calculation(
                teaching, resolved_sources, body.wait)
        except TaughtCalculationError as exc:
            raise HTTPException(
                status_code=exc.status,
                detail={
                    "error": exc.code,
                    "message": str(exc),
                    **dict(exc.detail or {}),
                },
            )

    deliverables = []
    accepted_actions = ["retrieve"]
    if body.calculation:
        accepted_actions.append("calculate")
    for action_name in body.authorized_actions:
        action_name = str(action_name or "").strip()
        if action_name and action_name not in accepted_actions:
            accepted_actions.append(action_name)
    if body.deliverables:
        accepted_actions.append("present")
    for index, raw in enumerate(body.deliverables):
        deliverable = dict(raw)
        deliverable.pop("path", None)
        kind = str(deliverable.get("kind") or "").lower()
        if kind not in ("document", "presentation", "spreadsheet",
                        "email_draft"):
            raise HTTPException(
                status_code=422,
                detail=f"unsupported deliverable kind '{kind}'")
        if kind == "email_draft":
            accepted_actions.append("edit")
            if not str(deliverable.get("body") or "").strip(
                    ) and not body.calculation:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": "artifact_content_required",
                        "message": (
                            "The email draft needs a body or a validated "
                            "result to compose from."),
                        "clarifications": [{
                            "concept": "email_content",
                            "question": "What should the email draft say?",
                        }],
                    },
                )
        elif kind in ("document", "presentation"):
            if not str(deliverable.get("content") or "").strip(
                    ) and not body.calculation:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": "artifact_content_required",
                        "message": (
                            "The artifact needs explicit content or a "
                            "validated result to compose from; generic "
                            "prose is not a grounded deliverable."),
                        "clarifications": [{
                            "concept": "artifact_content",
                            "question": (
                                "Which facts or calculation should the "
                                "artifact contain?"),
                        }],
                    },
                )
        elif kind == "spreadsheet":
            rows = deliverable.get("rows")
            if not isinstance(rows, list) or not rows:
                if not resolved_sources:
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "error": "artifact_rows_required",
                            "message": (
                                "The spreadsheet needs rows or a validated "
                                "source read."),
                        },
                    )
        title = str(deliverable.get("description")
                    or body.objective)[:200]
        deliverable["path"] = allocate_output_path(
            current_user, kind=kind, title=title,
            assignment_id=f"draft-{uuid.uuid4().hex[:12]}")
        deliverables.append(deliverable)
    if body.actions:
        from core.action_registry import action_registry

        for spec in body.actions:
            name = str((spec or {}).get("action") or "").strip()
            action = action_registry.get_action(name)
            if action is None:
                raise HTTPException(
                    status_code=422,
                    detail=f"registered action '{name}' is not available")
            required = ("outbound" if _registered_action_effect(action)
                        == "external" else "retrieve")
            if required not in accepted_actions:
                accepted_actions.append(required)
    if body.outbound:
        accepted_actions.append("outbound")
        if not str((body.outbound or {}).get("body") or "").strip(
                ) and not body.calculation:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "outbound_content_required",
                    "message": (
                        "The outbound message needs a body or a validated "
                        "result to compose from."),
                },
            )
    if body.proposed_steps is not None and os.getenv(
            "ATOM_ASSIGNMENT_ALLOW_PROPOSED_STEPS") != "1":
        raise HTTPException(
            status_code=422,
            detail=(
                "public proposals cannot submit executable steps directly; "
                "use the capability planner"))

    transport_adapter = None
    if body.transport == "controlled":
        from core.assignment_executor import default_adapter_registry

        if default_adapter_registry.get("assignment.controlled_outbox"):
            transport_adapter = "assignment.controlled_outbox"
        else:
            raise HTTPException(
                status_code=409,
                detail="controlled transport is not enabled in this runtime")

    reviewed_quantity_scope = None
    if reviewed_quantity_launch:
        from core.reviewed_formula_terms import formula_scope

        reviewed_quantity_scope = formula_scope(
            (body.task_context or {}).get("formula_scope"))
    try:
        standing_authority = normalize_standing_authority(
            body.standing_authority, granted_by=current_user.id)
    except Exception as exc:  # noqa: BLE001 — a bad grant is a client error
        raise HTTPException(status_code=422, detail=str(exc))
    try:
        plan = plan_assignment(
            objective=body.objective,
            sources=resolved_sources,
            deliverables=deliverables,
            calculation=body.calculation,
            outbound=body.outbound,
            actions=body.actions,
            public_search=(
                body.public_search.model_dump()
                if body.public_search is not None else None),
            wait=body.wait,
            standing_authority=standing_authority,
            budget=body.budget,
            teaching_snapshot=teaching,
            authorized_actions=accepted_actions,
            employee_id=employee.id,
            workspace_id=current_user.workspace_id or "default",
            tenant_id=current_user.tenant_id or "default",
            agent_id=body.agent_id,
            transport_adapter=transport_adapter,
            provenance={
                "conversation_id": body.conversation_id,
                "started_from": "chat",
                "requester_id": current_user.id,
                "source_fingerprint": source_fingerprint(resolved_sources),
                **({"formula_scope": reviewed_quantity_scope}
                   if reviewed_quantity_scope is not None else {}),
                **({"corrects_run_id": corrects_run_id}
                   if current_user.id and corrects_run_id else {}),
            },
            proposed_steps=body.proposed_steps,
            workload_scope=_registered_workload_scope(
                body.registered_task_id, body.objective),
        )
        if body.proposed_steps is not None:
            validate_proposed_plan(plan)
    except (AssignmentPlanError, StepInputError, TaskLifecycleError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    # Server-owned compiled-work hold: the stamped scope survives only when
    # the plan's ACTUAL compiled steps satisfy the registered task's
    # contract, and the validated work is fingerprint-bound for effect-time
    # revalidation.
    _bind_compiled_workload(plan, body.registered_task_id)

    return plan, employee.id


def _consumed_observation_ids(assignment: Dict[str, Any]) -> set:
    consumed = set()
    for item in assignment.get("patch_history") or []:
        for observed in item.get("observations") or []:
            value = (observed.get("observation_id")
                     if isinstance(observed, dict) else observed)
            if value:
                consumed.add(str(value))
    return consumed


def _mark_wait_reviewed(
    executor: Any, run_id: str, step_id: str,
) -> None:
    """Bound independent-work review to one attempt per durable wait."""
    from core.assignment_plan import step_by_id

    def compute(record, assignment):
        new_plan = copy.deepcopy(assignment)
        step = step_by_id(new_plan, step_id)
        if step is not None and isinstance(step.get("waiting"), dict):
            waiting = dict(step["waiting"])
            waiting["reviewed_at"] = datetime.now(timezone.utc).isoformat()
            waiting["reviewed_by"] = "employee"
            step["waiting"] = waiting
        return new_plan, {}

    try:
        executor.lifecycle.mutate_assignment(
            run_id, compute,
            rationale="employee reviewed independent work during a wait")
    except Exception:  # noqa: BLE001 — review marker is advisory
        pass


def _waiting_observations(
    assignment: Dict[str, Any],
    *,
    allow_reviewed: bool = False,
) -> List[Dict[str, Any]]:
    """Fresh reasoning observation for a durable wait with ready work.

    The observation carries the blocked fact and the operations that remain
    ready. Its id is server-derived from the durable wait, so a consumed wait
    observation cannot drive a second identical proposal.
    """
    observations: List[Dict[str, Any]] = []
    consumed = set()
    for history in assignment.get("patch_history") or []:
        for observed in history.get("observations") or []:
            value = (
                observed.get("observation_id") or observed.get("id")
                if isinstance(observed, dict) else observed)
            if value:
                consumed.add(str(value))
    for step in assignment.get("steps") or []:
        if str(step.get("status") or "") != "waiting":
            continue
        if str(step.get("adapter") or "") != "assignment.wait":
            continue
        waiting = step.get("waiting") or {}
        if waiting.get("reviewed_at") and not allow_reviewed:
            # The employee already considered independent work for this
            # durable wait; only fresh evidence or an explicit user advance
            # may ask again.
            continue
        correlation = str(waiting.get("correlation_id") or "").strip()
        if not correlation:
            continue
        observation_id = f"waiting-{correlation}"
        if observation_id in consumed:
            continue
        from core.employee_proposal import operation_capabilities

        ready = [
            str(item.get("label") or item.get("operation"))
            for item in operation_capabilities(assignment)
            if str(item.get("status") or "") == "ready"
        ]
        observations.append({
            "observation_id": observation_id,
            "kind": "waiting_state",
            "step_id": step.get("step_id"),
            "reason": (
                f"waiting for {waiting.get('fact') or 'an external fact'} "
                f"for {waiting.get('subject') or 'the subject'} from "
                f"{waiting.get('party') or 'the authorized source'}; "
                f"blocks {waiting.get('blocks') or 'dependent work'}; "
                f"ready independent work: {', '.join(ready) or 'none'}"),
        })
        break
    return observations


def _routing_history_entry(
    routing: Any, *, stage: str, attempt_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Persist route attribution without raw provider text.

    Requested/served identity is internal audit data; the business-facing
    notice is derived separately and never carries model branding or scores.
    """
    if not isinstance(routing, Mapping):
        return None
    error = routing.get("error")
    error_code = (
        str(error.get("code") or "")
        if isinstance(error, Mapping) else "")
    transport = routing.get("transport")
    transport = transport if isinstance(transport, Mapping) else {}
    if not error_code and not routing.get("mode") \
            and not transport.get("accepted"):
        return None
    accepted: Optional[bool] = None
    response_identity = None
    if isinstance(transport.get("accepted"), bool):
        accepted = transport["accepted"]
    if isinstance(transport.get("response_identity"), Mapping):
        response_identity = dict(transport["response_identity"])
    served = routing.get("served_route")
    if accepted is None:
        # Legacy/other transports may not emit the explicit transport block.
        # Their accepted served route is audit telemetry only: it is not a
        # provider echo, so it must not become ``response_identity`` (intake
        # rejects the call instead of scoring a fabricated identity).
        if isinstance(served, Mapping) and served.get("provider") \
                and served.get("model"):
            accepted = True
        elif error_code:
            accepted = False
    return {
        "kind": "employee_route",
        "stage": str(stage or "employee")[:80],
        "attempt_id": str(attempt_id or "")[:120] or None,
        "mode": routing.get("mode"),
        "requested_route": routing.get("requested_route"),
        "served_route": routing.get("served_route"),
        "resolved_model": routing.get("resolved_model"),
        "profile": routing.get("profile"),
        "routing_result_id": routing.get("routing_result_id"),
        "error_code": error_code or None,
        # Transport evidence for campaign benchmark intake: only an accepted
        # provider echo is identity; the requested route stays audit-only.
        "accepted": accepted,
        "response_identity": response_identity,
    }


def _record_employee_routing(
    executor: Any, run_id: str, routing: Any, *,
    stage: str, attempt_id: Optional[str] = None,
) -> None:
    entry = _routing_history_entry(
        routing, stage=stage, attempt_id=attempt_id)
    if entry is None:
        return
    try:
        executor.lifecycle.runs.append_decision(run_id, entry)
    except Exception:  # noqa: BLE001 — attribution cannot break the job
        pass


async def _record_round_business_outcome(
    executor: Any,
    run_id: str,
    result: Any,
    *,
    stage: str,
    assignment: Optional[Mapping[str, Any]] = None,
    extra_features: Optional[Mapping[str, Any]] = None,
    outcome_override: Optional[Mapping[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Annotate the round's model attempt with the task's explicit outcome.

    The outcome is read from durable task state, not from a model label. The
    recorder skips deterministic fallbacks and unknown verdicts; a model-owned
    attempt is credited/debited only when ``objective_met`` is True/False.
    """
    try:
        record = executor.lifecycle.get_task(run_id) or {}
        current = record.get("assignment") or {}
        outcome = (
            dict(outcome_override)
            if outcome_override is not None
            else (current.get("outcome") or {}))
        scope = assignment or current
        from core.employee_routing_feedback import record_business_outcome

        return await record_business_outcome(
            result,
            stage=stage,
            outcome=outcome,
            workspace_id=scope.get("workspace_id"),
            tenant_id=scope.get("tenant_id"),
            extra_features=extra_features,
        )
    except Exception:  # noqa: BLE001 — evidence must not break the job
        return None


def _employee_route_decisions(
    executor: Any, run_id: str,
) -> list:
    try:
        decisions = executor.lifecycle.runs.get_decisions(run_id)
    except Exception:  # noqa: BLE001 — a read view must not crash
        return []
    return [
        decision for decision in (decisions or [])
        if isinstance(decision, Mapping)
        and decision.get("kind") == "employee_route"
    ]


def _latest_employee_routing(
    executor: Any,
    run_id: str,
    decisions: Optional[list] = None,
) -> Optional[Dict[str, Any]]:
    if decisions is None:
        decisions = _employee_route_decisions(executor, run_id)
    for decision in reversed(decisions):
        return {
            "mode": decision.get("mode"),
            "requested_route": decision.get("requested_route"),
            "served_route": decision.get("served_route"),
            "resolved_model": decision.get("resolved_model"),
            "profile": decision.get("profile"),
            "error": (
                {"code": decision.get("error_code")}
                if decision.get("error_code") else None),
        }
    return None


def _model_review(decisions: list) -> list:
    def text(value: Any) -> Optional[str]:
        return value if isinstance(value, str) else None

    review: list = []
    for decision in decisions:
        if not isinstance(decision, Mapping):
            continue
        if decision.get("kind") != "employee_route":
            continue
        profile = decision.get("profile")
        if not isinstance(profile, Mapping):
            profile = {}
        identity = decision.get("response_identity")
        if not isinstance(identity, Mapping):
            identity = {}
        accepted = decision.get("accepted")
        provider = None
        model = None
        if accepted is False or bool(decision.get("error_code")):
            state = "rejected"
        elif accepted is True:
            identity_provider = identity.get("provider")
            identity_model = identity.get("model")
            if (
                isinstance(identity_provider, str)
                and identity_provider.strip()
                and isinstance(identity_model, str)
                and identity_model.strip()
            ):
                state = "reported"
                provider = identity_provider
                model = identity_model
            else:
                state = "unconfirmed"
        else:
            state = "unconfirmed"
        review.append({
            "stage": text(decision.get("stage")),
            "profile": text(profile.get("name")),
            "version": text(profile.get("version")),
            "provider": provider,
            "model": model,
            "attempt_id": text(decision.get("attempt_id")),
            "generation_id": text(decision.get("routing_result_id")),
            "state": state,
        })
    return review


async def _record_information_wait(
    executor: Any, run_id: str, entries: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Persist a targeted obligation and settle its durable idle interval.

    Recording the question IS the wait. Re-entering the existing executor
    opens the assignment-level idle interval when no branch can progress, so a
    prolonged information wait does not consume active wall budget. This is
    the same executor boundary used by ordinary work; it makes no model call
    and adds no task, engine or authority.
    """
    from core.task_lifecycle import add_unresolved_questions

    added = add_unresolved_questions(executor.lifecycle, run_id, entries)
    await executor.execute(run_id, max_steps=12)
    return added


_QUOTE_FREIGHT_CANDIDATE_FIELDS = (
    "header", "sheet", "cell", "relationship",
)
_QUOTE_FREIGHT_CANDIDATE_LIMIT = 8


def _quote_freight_formula_candidates(
    assignment: Optional[Mapping[str, Any]],
    projection: Optional[Mapping[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Bounded same-row formula candidates for the manual freight question.

    Only the exact current applied quote-item read produced from the sealed
    request provenance can contribute. Missing, stale, ambiguous, incomplete,
    multi-source or owner-less receipts return no candidates; no new read or
    download is performed and the manual amount contract is unchanged.
    """
    if not isinstance(assignment, Mapping):
        return None
    provenance = assignment.get("provenance")
    if not isinstance(provenance, Mapping):
        return None
    requester_id = provenance.get("requester_id")
    requested = provenance.get("requested_quote_lines")
    item_column = provenance.get("quote_item_column")
    if (not isinstance(requester_id, str) or not requester_id.strip()
            or not isinstance(requested, Mapping)
            or requested.get("requester_id") != requester_id
            or not isinstance(item_column, str) or not item_column.strip()
            or _is_internal_quote_column(item_column)):
        return None
    lines = requested.get("lines")
    if not isinstance(lines, list) or len(lines) != 1:
        return None
    line = lines[0]
    if not isinstance(line, Mapping):
        return None
    item_id = line.get("item_id")
    if not isinstance(item_id, str) or not item_id.strip():
        return None

    sources = assignment.get("sources")
    if not isinstance(sources, list) or len(sources) != 1:
        return None
    raw_source = sources[0]
    if not isinstance(raw_source, Mapping):
        return None
    source_binding = raw_source.get("binding")
    if not isinstance(source_binding, Mapping):
        return None
    source_identity = _source_identity(source_binding)
    if (source_identity is None
            or not source_identity.get("resource_id")
            or not source_identity.get("source_version")
            or not source_identity.get("sheet")):
        return None
    resource_id = source_identity["resource_id"]
    source_version = source_identity["source_version"]
    sheet = source_identity["sheet"]

    steps = assignment.get("steps")
    if not isinstance(steps, list):
        return None
    reads = [
        step for step in steps
        if isinstance(step, Mapping)
        and str(step.get("adapter") or "") == "dataset.read"
    ]
    if len(reads) != 1:
        return None
    step = reads[0]
    step_id = step.get("step_id")
    if (not isinstance(step_id, str) or not step_id.strip()
            or step.get("historical_result")
            or step.get("status") != "applied"):
        return None
    if isinstance(projection, Mapping):
        visible = [
            item for item in projection.get("steps") or []
            if isinstance(item, Mapping) and item.get("step_id") == step_id
        ]
        if len(visible) != 1 or visible[0].get("historical_result"):
            return None
    inputs = step.get("inputs")
    if not isinstance(inputs, Mapping):
        return None
    binding = inputs.get("resource_binding")
    if _source_identity(binding) != source_identity:
        return None
    filters = inputs.get("filters")
    if (not isinstance(filters, list) or len(filters) != 1
            or not isinstance(filters[0], Mapping)
            or dict(filters[0]) != {
                "column": item_column,
                "operator": "in",
                "value": [item_id],
            }):
        return None

    result = step.get("result")
    if not isinstance(result, Mapping):
        return None
    coverage = result.get("coverage")
    if (not isinstance(coverage, Mapping)
            or coverage.get("truncated") is not False
            or coverage.get("complete") is False
            or coverage.get("known") is False):
        return None
    rows = result.get("rows")
    if (not isinstance(rows, list) or len(rows) != 1
            or result.get("matched_count") != 1):
        return None
    row = rows[0]
    if not isinstance(row, Mapping):
        return None
    row_number = row.get("__sheet_row")
    if type(row_number) is not int or row_number < 1:
        return None
    if row.get(item_column) != item_id:
        return None
    verification = result.get("verification")
    if not isinstance(verification, Mapping):
        return None
    if (verification.get("status") != "verified"
            or verification.get("resource_id") != resource_id
            or verification.get("version") != source_version):
        return None
    schema = result.get("schema")
    if not isinstance(schema, (list, tuple)) or not schema:
        return None
    sheet_columns: List[str] = []
    for entry in schema:
        if isinstance(entry, Mapping):
            column = entry.get("column")
            if column is None:
                column = entry.get("name")
        elif isinstance(entry, str):
            column = entry
        else:
            column = None
        if not isinstance(column, str) or not column:
            return None
        if column == "__sheet_row":
            continue
        sheet_columns.append(column)
    if (not sheet_columns
            or len(set(sheet_columns)) != len(sheet_columns)):
        return None
    formulas = result.get("formulas")
    if not isinstance(formulas, Mapping) or not formulas:
        return None
    try:
        from core.assignment_formula_evidence import (
            row_formula_review_candidates,
        )

        raw_candidates = row_formula_review_candidates(
            formulas, sheet, row_number, sheet_columns)
    except Exception:  # noqa: BLE001 - no helper means no candidate proof
        return None
    if not isinstance(raw_candidates, (list, tuple)) or not raw_candidates:
        return None
    candidates: List[Dict[str, Any]] = []
    for item in raw_candidates[:_QUOTE_FREIGHT_CANDIDATE_LIMIT]:
        if not isinstance(item, Mapping):
            return None
        projected: Dict[str, Any] = {}
        for key in _QUOTE_FREIGHT_CANDIDATE_FIELDS:
            value = item.get(key)
            if value in (None, ""):
                return None
            projected[key] = value
        candidates.append(projected)
    if not candidates:
        return None
    return {
        "source_step_id": step_id,
        "source_version": source_version,
        "formula_candidates": candidates,
    }


def _quote_freight_question(assignment: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from core.assignment_plan import assignment_projection

    projection = assignment_projection(assignment or {})
    steps = (
        projection.get("steps", [])
        if isinstance(projection, Mapping) else []
    )
    proofs = [
        step["formula_proof"] for step in steps
        if isinstance(step, Mapping)
        and step.get("formula_proof") and not step.get("historical_result")
    ]
    selected = proofs[0] if len(proofs) == 1 else None
    inputs: Dict[str, Any] = {
        "answer_contract": "quote_freight_amount_v1",
    }
    next_action = (
        "Enter an approved amount and currency such as 12.50 USD, "
        "or 0 USD if freight does not apply.")
    if selected:
        question_text = (
            f"Does the workbook formula at {selected['cell']} apply "
            "to freight for this quote?"
        )
    else:
        question_text = (
            "What approved freight amount and currency apply to this quote?")
        evidence = (
            _quote_freight_formula_candidates(assignment, projection)
            if not proofs else None
        )
        if evidence:
            inputs.update(evidence)
            next_action = (
                "The formula candidates are same-row workbook calculations "
                "shown for review only; none is asserted to be freight. "
                "Enter an approved amount and currency such as 12.50 USD, "
                "or 0 USD if freight does not apply.")
    return {
        "kind": "business_decision",
        "concept": "quote_freight",
        "question": question_text,
        "reason": "The quote has no authorized freight term.",
        "next_action": next_action,
        "inputs": inputs,
    }


def _quote_tax_question(assignment: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    next_action = (
        "Start a new Catalog quote and select the existing \"Quote before "
        "tax\" checkbox only if you want pricing before tax. That checkbox "
        "does not by itself establish the tax treatment. If tax must be "
        "included, ask for the authorized teaching terms for the tax that "
        "applies before retrying. A free-text reply does not become tax "
        "authority.")
    return {
        "kind": "business_decision",
        "concept": "quote_tax",
        "question": (
            "Which tax treatment applies to this quote? The existing "
            "\"Quote before tax\" option is a checkbox when starting a new "
            "Catalog quote. If tax must be included, authorized teaching "
            "terms are required."),
        "reason": (
            "The quote has no authorized tax term or fact, and a missing "
            "tax treatment is not assumed."),
        "next_action": next_action,
        "next_retrieval": next_action,
        "missing_roles": ["tax_basis"],
        "inputs": {
            "operation": "quote_calculation",
            "missing": ["tax_basis"],
            "requires_authorized_tax_terms": True,
        },
    }


def _quote_item_match_question(
    assignment: Optional[Mapping[str, Any]],
    projection: Optional[Mapping[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Ask one fix question when the exact quote-item read cannot cover items.

    Only the sealed requester lines, exact item column, one bound applied
    read of the single authorized source, an exact IN filter and a complete,
    verified result can identify zero or duplicate item matches. Truncated,
    partial or inconsistent evidence is left to the existing validation; no
    price, amount or error text is inspected.
    """
    if not isinstance(assignment, Mapping):
        return None
    provenance = assignment.get("provenance")
    if not isinstance(provenance, Mapping):
        return None
    if str(provenance.get("started_from") or "") != "employee_objective":
        return None
    requester_id = provenance.get("requester_id")
    requested = provenance.get("requested_quote_lines")
    item_column = provenance.get("quote_item_column")
    if (not isinstance(requester_id, str) or not requester_id.strip()
            or not isinstance(requested, Mapping)
            or requested.get("requester_id") != requester_id
            or not isinstance(item_column, str) or not item_column.strip()
            or _is_internal_quote_column(item_column)):
        return None
    lines = requested.get("lines")
    if not isinstance(lines, list) or not lines or len(lines) > 500:
        return None
    item_ids: List[str] = []
    for line in lines:
        if not isinstance(line, Mapping):
            return None
        item_id = line.get("item_id")
        if (not isinstance(item_id, str) or not item_id.strip()
                or item_id in item_ids):
            return None
        item_ids.append(item_id)

    sources = assignment.get("sources")
    if not isinstance(sources, list) or len(sources) != 1:
        return None
    raw_source = sources[0]
    if not isinstance(raw_source, Mapping):
        return None
    source_binding = raw_source.get("binding")
    if not isinstance(source_binding, Mapping):
        return None
    source_identity = _source_identity(source_binding)
    if (source_identity is None
            or not source_identity.get("resource_id")
            or not source_identity.get("source_version")
            or not source_identity.get("sheet")):
        return None

    steps = assignment.get("steps")
    if not isinstance(steps, list):
        return None
    reads = [
        step for step in steps
        if isinstance(step, Mapping)
        and str(step.get("adapter") or "") == "dataset.read"
    ]
    if len(reads) != 1:
        return None
    step = reads[0]
    step_id = step.get("step_id")
    if (not isinstance(step_id, str) or not step_id.strip()
            or step.get("historical_result")
            or step.get("status") != "applied"):
        return None
    if projection is None:
        try:
            from core.assignment_plan import assignment_projection

            projection = assignment_projection(assignment)
        except Exception:  # noqa: BLE001 - projection errors fail closed
            return None
    if not isinstance(projection, Mapping):
        return None
    try:
        visible = [
            item for item in projection.get("steps") or []
            if isinstance(item, Mapping) and item.get("step_id") == step_id
        ]
    except Exception:  # noqa: BLE001 - malformed projection fails closed
        return None
    if len(visible) != 1 or visible[0].get("historical_result"):
        return None
    inputs = step.get("inputs")
    if not isinstance(inputs, Mapping):
        return None
    binding = inputs.get("resource_binding")
    if _source_identity(binding) != source_identity:
        return None
    predicate = {
        "column": item_column,
        "operator": "in",
        "value": list(item_ids),
    }
    filters = inputs.get("filters")
    if (not isinstance(filters, list) or len(filters) != 1
            or not isinstance(filters[0], Mapping)
            or dict(filters[0]) != predicate):
        return None

    result = step.get("result")
    if not isinstance(result, Mapping):
        return None
    coverage = result.get("coverage")
    if not isinstance(coverage, Mapping):
        return None
    complete = coverage.get("complete")
    expected_count = coverage.get("expected_count")
    observed_count = coverage.get("observed_count")
    if (coverage.get("known") is not True
            or coverage.get("truncated") is not False
            or not isinstance(complete, bool)
            or type(expected_count) is not int
            or type(observed_count) is not int
            or expected_count < 0
            or observed_count < 0):
        return None
    resource_id = source_identity["resource_id"]
    source_version = source_identity["source_version"]
    verification = result.get("verification")
    if (not isinstance(verification, Mapping)
            or verification.get("status") != "verified"
            or verification.get("resource_id") != resource_id
            or verification.get("version") != source_version):
        return None
    if (result.get("resource_id") != resource_id
            or result.get("source_version") != source_version):
        return None
    rows = result.get("rows")
    matched_count = result.get("matched_count")
    if (not isinstance(rows, list)
            or not isinstance(matched_count, int)
            or isinstance(matched_count, bool)
            or matched_count != len(rows)):
        return None
    occurrences = {item_id: 0 for item_id in item_ids}
    for row in rows:
        if not isinstance(row, Mapping):
            return None
        value = row.get(item_column)
        if not isinstance(value, str) or value not in occurrences:
            return None
        occurrences[value] += 1
    missing = [item_id for item_id in item_ids if occurrences[item_id] == 0]
    duplicate_counts = {
        item_id: occurrences[item_id]
        for item_id in item_ids if occurrences[item_id] > 1
    }
    if (expected_count != len(item_ids)
            or expected_count != len(occurrences)
            or observed_count != sum(
                1 for count in occurrences.values() if count > 0)
            or matched_count != sum(occurrences.values())
            or complete != (not missing)):
        return None
    if not missing and not duplicate_counts:
        return None

    question_item_limit = 5

    def _question_items(values: List[str]) -> str:
        shown = ", ".join(
            str(item_id) for item_id in values[:question_item_limit])
        remaining = len(values) - question_item_limit
        if remaining > 0:
            return f"{shown} (+{remaining} more)"
        return shown

    place = f"{source_identity.get('sheet') or 'source'} ({item_column})"
    clauses: List[str] = []
    if missing:
        verb = "has" if len(missing) == 1 else "have"
        noun = "row" if len(missing) == 1 else "rows"
        clauses.append(
            f"{_question_items(missing)} {verb} no matching {noun} in "
            f"{place}")
    if duplicate_counts:
        duplicate_ids = list(duplicate_counts)
        verb = "has" if len(duplicate_ids) == 1 else "have"
        clauses.append(
            f"{_question_items(duplicate_ids)} {verb} multiple matching "
            f"rows in {place}")
    question_text = (
        f"{'. '.join(clauses)}. Which ID should I use, or should the rate "
        "card be corrected?")
    next_action = (
        "Fix the authorized source so each requested item has exactly one "
        "matching row, or correct the requested quote item IDs or item "
        "column to match the source, then retry.")
    return {
        "kind": "business_decision",
        "concept": "quote_item",
        "question": question_text,
        "reason": (
            f"The exact quote-item read for step {step_id} cannot provide "
            "exactly one verified row for every requested item."),
        "next_action": next_action,
        "next_retrieval": (
            "An authorized source row for each requested quote item, or a "
            "corrected quote item selection."),
        "inputs": {
            "source_step_id": step_id,
            "resource_id": resource_id,
            "source_version": source_version,
            "sheet": source_identity.get("sheet") or "",
            "item_column": item_column,
            "requested_items": list(item_ids),
            "requested_item_count": len(item_ids),
            "observed_distinct_matched_count": sum(
                1 for count in occurrences.values() if count > 0),
            "missing_items": missing,
            "duplicate_items": list(duplicate_counts),
            "duplicate_match_counts": duplicate_counts,
        },
    }


class _QuoteItemCorrectionRefused(Exception):
    """A requester-supplied quote-item correction is not verified."""

    def __init__(self, message: str, **detail: Any):
        super().__init__(message)
        self.message = message
        self.detail = {
            "error": "quote_item_correction_refused",
            "message": message,
            **detail,
        }


class _QuoteItemCorrectionReplay(Exception):
    """A concurrent writer already resolved this exact correction."""


def _quote_item_correction_refused(
    message: str, **detail: Any,
) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "error": "quote_item_correction_refused",
            "message": message,
            **detail,
        },
    )


def _quote_item_correction_mapping(
    body: Any,
    requested_items: List[str],
    affected_items: List[str],
) -> Dict[str, str]:
    """Read one explicit old->new item-ID mapping without guessing.

    The structured request field ``item_ids`` is the contract. For older
    callers that only populate ``resolution``, an exact JSON object
    ``{"item_ids": {"OLD": "NEW"}}`` is accepted. Arbitrary prose, aliases,
    positional lists and keyword variants are deliberately refused.
    """
    raw_mapping = getattr(body, "item_ids", None)
    if raw_mapping is None:
        resolution = str(getattr(body, "resolution", "") or "").strip()
        if not resolution:
            raise _quote_item_correction_refused(
                "Provide item_ids as an object mapping requested item IDs "
                "to corrected item IDs.")
        try:
            parsed = json.loads(resolution)
        except (TypeError, ValueError):
            raise _quote_item_correction_refused(
                "Provide item_ids as an object mapping requested item IDs "
                "to corrected item IDs.") from None
        if (not isinstance(parsed, Mapping)
                or set(parsed) != {"item_ids"}):
            raise _quote_item_correction_refused(
                "The resolution must be the exact JSON object "
                '{"item_ids": {"OLD_ID": "NEW_ID"}} or use the item_ids '
                "request field.")
        raw_mapping = parsed.get("item_ids")
    if not isinstance(raw_mapping, Mapping) or not raw_mapping:
        raise _quote_item_correction_refused(
            "item_ids must be a non-empty object mapping requested item IDs "
            "to corrected item IDs.")

    mapping: Dict[str, str] = {}
    for raw_old, raw_new in raw_mapping.items():
        if (not isinstance(raw_old, str) or not raw_old.strip()
                or not isinstance(raw_new, str) or not raw_new.strip()):
            raise _quote_item_correction_refused(
                "Corrected quote item IDs must be non-empty strings.")
        old, new = raw_old.strip(), raw_new.strip()
        if old in mapping and mapping[old] != new:
            raise _quote_item_correction_refused(
                f"Conflicting replacements for {old!r}.")
        mapping[old] = new

    requested_set = set(requested_items)
    unknown = [old for old in mapping if old not in requested_set]
    if unknown:
        raise _quote_item_correction_refused(
            "The correction names item IDs that are not requested lines.",
            unknown_items=unknown)
    missing = [item_id for item_id in affected_items
               if item_id not in mapping]
    if missing:
        raise _quote_item_correction_refused(
            "Every missing or ambiguous requested item needs a replacement "
            "item ID.",
            missing_corrections=missing)
    return mapping


def _quote_item_exact_row_counts(
    path: Path, column: str, item_ids: List[str],
) -> Dict[str, int]:
    """Count exact string matches in the current authorized Parquet source."""
    import pyarrow.parquet as pq

    try:
        table = pq.read_table(str(path), columns=[column])
    except Exception as exc:  # noqa: BLE001 - unreadable source is unverified
        raise _quote_item_correction_refused(
            "The current authorized source column could not be read for "
            "verification.") from exc
    counts = {item_id: 0 for item_id in item_ids}
    for value in table.column(column).to_pylist():
        if isinstance(value, str) and value in counts:
            counts[value] += 1
    return counts


class _FormulaFollowThroughRefused(Exception):
    """A reviewed formula fact cannot settle this run's open freight question."""

    def __init__(self, reason: str, message: str = ""):
        super().__init__(message or reason)
        self.reason = reason
        self.message = message or reason


def _open_quote_freight_questions(
    record: Optional[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    from core.task_lifecycle import open_unresolved_questions

    return [
        question for question in open_unresolved_questions(dict(record or {}))
        if isinstance(question, Mapping)
        and question.get("concept") == "quote_freight"
        and isinstance(question.get("inputs"), Mapping)
        and question["inputs"].get("answer_contract")
        == "quote_freight_amount_v1"
    ]


def _quote_freight_already_accepted(assignment: Mapping[str, Any]) -> bool:
    """Whether an accepted freight term/fact already governs this plan."""
    from core.employee_money_terms import (
        ROLE_FREIGHT_AMOUNT,
        TermContractError,
        resolve_accepted_term,
    )

    try:
        if resolve_accepted_term(
                ROLE_FREIGHT_AMOUNT, assignment=dict(assignment)):
            return True
    except TermContractError:
        pass
    except Exception:  # noqa: BLE001 — explicit plan checks still apply below
        pass
    for fact in assignment.get("facts") or []:
        if not isinstance(fact, Mapping):
            continue
        if (str(fact.get("fact_id") or "") in ("freight", "freight_amount")
                or fact.get("field_id") == ROLE_FREIGHT_AMOUNT
                or str(fact.get("authority_ref") or "") in (
                    "freight", "freight_amount")):
            return True
    terms = (assignment.get("teaching_snapshot") or {}).get("terms") or {}
    if isinstance(terms, Mapping):
        for key in terms:
            if str(key).strip().lower() in ("freight", "freight_amount"):
                return True
    return False


def _quote_has_explicit_requester_lines(
    assignment: Mapping[str, Any],
) -> bool:
    """Whether the sealed requester demand lines govern this quote."""
    provenance = assignment.get("provenance")
    if not isinstance(provenance, Mapping):
        return False
    requested = provenance.get("requested_quote_lines")
    if isinstance(requested, Mapping):
        lines = requested.get("lines")
    elif isinstance(requested, list):
        lines = requested
    else:
        lines = provenance.get("quote_lines")
    return (
        isinstance(lines, list)
        and bool(lines)
        and all(isinstance(line, Mapping) for line in lines)
    )


def _formula_fact_matches_lesson(
    fact: Mapping[str, Any],
    *,
    lesson: Mapping[str, Any],
    source_step_id: Optional[str],
    resource_id: Optional[str],
    source_version: Optional[str],
    scope: Optional[Mapping[str, Any]] = None,
) -> bool:
    lesson_id = str(lesson.get("id") or "")
    lesson_revision = str(lesson.get("revision") or "")
    if not lesson_id or not lesson_revision:
        return False
    approval = lesson.get("provenance") or {}
    if not isinstance(approval, Mapping):
        return False
    if (approval.get("kind") != "reviewed_workbook_formula_v1"
            or approval.get("output_role") != "freight_amount"):
        return False
    if resource_id and approval.get("resource_id") != resource_id:
        return False
    if source_version and approval.get("source_version") != source_version:
        return False
    scope = dict(scope or {})
    # Never let a lesson approved for another task/category settle this
    # quote's question even if a custom evaluator returns a value.
    lesson_context = lesson.get("context") or {}
    if isinstance(lesson_context, Mapping):
        for key in ("task", "category", "unit"):
            declared = str(lesson_context.get(key) or "").strip()
            expected = str(scope.get(key) or "").strip()
            if declared and expected and declared != expected:
                return False
    guidance = approval.get("guidance") or {}
    if isinstance(guidance, Mapping):
        for key in ("task", "category", "unit"):
            declared = str(guidance.get(key) or "").strip()
            expected = str(scope.get(key) or "").strip()
            if declared and expected and declared != expected:
                return False
    for ref in fact.get("source_refs") or []:
        if not isinstance(ref, Mapping):
            continue
        if (ref.get("kind") == "reviewed_workbook_formula_v1"
                and str(ref.get("id") or "") == lesson_id
                and str(ref.get("lesson_revision") or "") == lesson_revision
                and (not resource_id
                     or ref.get("resource_id") == resource_id)
                and (not source_version
                     or ref.get("source_version") == source_version)
                and (not source_step_id
                     or ref.get("step_id") == source_step_id)):
            return True
    return False


def _settle_reviewed_formula_quote_freight(
    executor: Any,
    run_id: str,
    *,
    expected_task_version: Optional[int] = None,
    source_step_id: Optional[str] = None,
    resource_id: Optional[str] = None,
    source_version: Optional[str] = None,
    lesson: Optional[Mapping[str, Any]] = None,
    rationale: str = "Apply approved workbook freight guidance",
) -> Dict[str, Any]:
    """Apply one scoped reviewed formula fact and resolve only quote_freight.

    The assignment facts and the task's unresolved ledger are changed in one
    version-guarded CAS mutation. No other obligation, operation or accepted
    freight term is touched.
    """
    from core.reviewed_formula_terms import (
        current_reviewed_freight,
        formula_scope,
    )

    def compute(record, assignment):
        if (expected_task_version is not None
                and record.get("task_version") != expected_task_version):
            raise _FormulaFollowThroughRefused(
                "stale_task_version",
                "The assignment changed during review.")
        authorization = str(
            (record.get("task_revision") or {}).get("authorization")
            or "").lower()
        if (authorization == "cancelled"
                or str(assignment.get("status") or "").lower() == "cancelled"):
            raise _FormulaFollowThroughRefused(
                "cancelled", "The assignment is cancelled.")
        questions = _open_quote_freight_questions(record)
        if not questions:
            raise _FormulaFollowThroughRefused(
                "no_open_question",
                "The assignment has no open quote_freight question.")
        if len(questions) != 1:
            raise _FormulaFollowThroughRefused(
                "ambiguous_question",
                "More than one open quote_freight question exists.")
        if _quote_freight_already_accepted(assignment):
            raise _FormulaFollowThroughRefused(
                "existing_freight",
                "The quote already has an accepted freight decision.")
        fact = current_reviewed_freight(assignment)
        if not isinstance(fact, Mapping):
            raise _FormulaFollowThroughRefused(
                "reviewed_fact_unavailable",
                "No exact currently applicable reviewed freight fact matches.")
        if lesson is not None and not _formula_fact_matches_lesson(
                fact, lesson=lesson, source_step_id=source_step_id,
                resource_id=resource_id, source_version=source_version,
                scope=formula_scope(
                    (assignment.get("provenance") or {}).get(
                        "formula_scope"))):
            raise _FormulaFollowThroughRefused(
                "stale_lesson",
                "The reviewed lesson no longer matches this formula source.")
        question_id = str(questions[0].get("question_id") or "")
        if not question_id:
            raise _FormulaFollowThroughRefused(
                "missing_question_id",
                "The open quote_freight question has no identity.")
        refs = [
            dict(ref) for ref in fact.get("source_refs") or []
            if isinstance(ref, Mapping)
        ]
        primary_ref = refs[0] if refs else {}
        currency = str(
            ((fact.get("validity") or {}).get("currency")
             if isinstance(fact.get("validity"), Mapping) else "") or "")
        resolution = (
            f"Approved workbook formula guidance lesson "
            f"{primary_ref.get('id')} revision "
            f"{primary_ref.get('lesson_revision')} establishes quote freight "
            f"{fact.get('value')} {currency}"
        ).strip()
        new_assignment = copy.deepcopy(assignment)
        new_assignment["facts"] = [
            *(new_assignment.get("facts") or []), copy.deepcopy(dict(fact))]
        transition = {
            "kind": "record_unresolved",
            "requested_change": rationale,
            "resolutions": [{
                "question_id": question_id,
                "resolution": resolution,
            }],
        }
        receipt = {
            "status": "resolved",
            "question_id": question_id,
            "lesson_id": primary_ref.get("id"),
            "lesson_revision": primary_ref.get("lesson_revision"),
            "fact": copy.deepcopy(dict(fact)),
            "resolution": resolution,
            "source_refs": copy.deepcopy(refs),
        }
        return new_assignment, receipt, transition

    return executor.lifecycle.mutate_assignment_and_task(
        run_id, compute, rationale=rationale)


def _answer_model_enabled(assignment: Dict[str, Any]) -> bool:
    """An answer continues an opted-in job; it never opts an explicit plan in."""
    provenance = assignment.get("provenance") or {}
    if provenance.get("use_model") is False:
        return False
    return (provenance.get("started_from") == "employee_objective"
            or provenance.get("use_model") is True)


_IDLE_MODEL_CONFIGURATION_REASON = "waiting for model configuration"
_IDLE_MODEL_PLANNING_RESUMED_REASON = "model planning resumed"


def _configuration_pause(executor, run_id, *, resume=False, routing=None):
    from core.employee_proposal import business_routing_notice
    from core.task_lifecycle import open_unresolved_questions

    lifecycle = getattr(executor, "lifecycle", None)
    mutate = getattr(lifecycle, "mutate_assignment", None)
    update = getattr(executor, "_close_idle" if resume else "_open_idle", None)
    if lifecycle is None or not callable(mutate) or not callable(update):
        return False
    record = lifecycle.get_task(run_id) or {}
    assignment = record.get("assignment") or {}
    if assignment.get("status") != "blocked":
        return False
    budget = assignment.get("budget")
    idle_open = budget.get("idle_open") if isinstance(budget, Mapping) else None
    if resume:
        if (not isinstance(idle_open, Mapping) or idle_open.get("reason")
                != _IDLE_MODEL_CONFIGURATION_REASON):
            return False
        reason = _IDLE_MODEL_PLANNING_RESUMED_REASON
    else:
        notice = business_routing_notice(routing) if routing is not None else None
        if (not isinstance(notice, Mapping)
                or notice.get("state") != "configuration_required"):
            return False
        steps = assignment.get("steps")
        if not steps or not all(
                isinstance(step, Mapping) and step.get("status") == "applied"
                for step in steps):
            return False
        if idle_open or open_unresolved_questions(record):
            return False
        latest_notice = business_routing_notice(
            _latest_employee_routing(executor, run_id) or {})
        code = notice.get("error_code") or notice.get("code")
        if (not isinstance(latest_notice, Mapping)
                or latest_notice.get("state") != "configuration_required"
                or (latest_notice.get("error_code")
                    or latest_notice.get("code")) != code):
            return False
        reason = _IDLE_MODEL_CONFIGURATION_REASON
    task_version = record.get("task_version")
    plan_revision = assignment.get("plan_revision")
    class _Stale(Exception): pass
    def compute(fresh, current):
        if (fresh.get("task_version") != task_version
                or current.get("plan_revision") != plan_revision
                or current != assignment):
            raise _Stale
        return update(current, reason=reason), True
    try:
        return bool(lifecycle.mutate_assignment(run_id, compute, rationale=reason))
    except _Stale:
        return False


async def _advance_employee_work(
    executor: Any, run_id: str, llm: Any, *, max_rounds: int = 3,
    deadline_seconds: float = 240.0,
    provider_model: Optional[tuple] = None,
    allow_completed_evidence: bool = False,
    force_wait_review: bool = False,
) -> List[Dict[str, Any]]:
    """Run the ordinary objective's typed follow-up through the product.

    The initial proposal chooses read-only evidence. This loop hands the
    durable evidence result back to the same adaptation contract used by the
    served smokes, adopts the compiled work request, and lets the existing
    executor own execution. It never invents evidence or a plan patch.

    ``allow_completed_evidence`` is set only when new authorized evidence
    arrived after a completed job: the employee may reassess that evidence
    and choose supported next work again. Consumed observations are excluded,
    so a completed job with no fresh evidence still stops immediately.
    """
    from core.employee_job_runner import (
        action_views, compile_evidence_read_patch,
        deterministic_unread_evidence_proposal, evidence_observations,
        missing_prerequisite_question, quote_lacks_freight_authority,
        quote_lacks_tax_authority,
        receiving_wait_covers_prerequisites,
        scoped_missing_roles,
        unread_authorized_sources,
    )
    from core.employee_proposal import operation_capabilities
    from core.task_lifecycle import open_unresolved_questions

    if max_rounds > 0 and llm is not None:
        _configuration_pause(executor, run_id, resume=True)

    deadline = time.monotonic() + max(0.0, float(deadline_seconds))
    rounds: List[Dict[str, Any]] = []
    #: Repeat-task graduation route. Resolved for each compiled revision from durable
    #: evidence; when a route is pinned it supersedes the caller/operator pin
    #: and dispatches strictly (exact route or failure). Otherwise the
    #: existing routing is untouched and the effect gate supervises.
    #: The pin ALSO carries the CURRENT decision's selected build into every
    #: consumer stage, so an accepted response must prove that exact
    #: server-resolved route/build before it can become model work.
    route_pin: Optional[tuple] = None
    route_decision: Optional[Dict[str, Any]] = None
    #: Request-owned measured authority for the SAME qualification pin. It is
    #: valid only for THIS advance's exact route and is never cached on the
    #: executor or consulted by a later/other request.
    route_authority: Any = None
    route_plan_revision = None
    operator_pin = provider_model
    for _ in range(max_rounds):
        record = executor.lifecycle.get_task(run_id) or {}
        assignment = record.get("assignment") or {}
        plan_revision = assignment.get("plan_revision")
        if route_decision is None or plan_revision != route_plan_revision:
            route_plan_revision = plan_revision
            route_pin = None
            route_authority = None
            provider_model = operator_pin
            resolution = _resolve_assignment_graduation_route(
                executor, run_id, record, llm)
            route_decision = resolution.get("decision")
            if route_decision is not None and resolution.get("pin"):
                route_pin = resolution["pin"]
                route_authority = resolution.get(
                    "qualification_authority")
                provider_model = route_pin
            # Persisting the route marker advances the task version. Compile
            # discovery against that post-marker version, while refusing to
            # reuse a decision derived from changed evidence or plan material.
            current = executor.lifecycle.get_task(run_id) or {}
            if current.get("task_version") != record.get("task_version"):
                current_plan = current.get("assignment") or {}
                comparable = lambda plan: {
                    key: value for key, value in plan.items()
                    if key != "repeat_task_route"
                }
                if (comparable(current_plan) != comparable(assignment)
                        or current.get("task_revision") != record.get("task_revision")
                        or current.get("operations") != record.get("operations")):
                    break
                record, assignment = current, current_plan
        status = str(assignment.get("status") or "")
        if status in ("failed", "cancelled"):
            break
        # Existing reviewed formula authority can settle its own open
        # quote_freight question on the original run (including a retry after
        # the lesson commit outlived a failed task update). Only that exact
        # question is resolved and only the scoped reviewed fact is added.
        if _open_quote_freight_questions(record):
            try:
                receipt = _settle_reviewed_formula_quote_freight(
                    executor, run_id,
                    expected_task_version=record.get("task_version"),
                    rationale=(
                        "Apply existing approved workbook freight guidance"),
                )
            except (_FormulaFollowThroughRefused, TaskLifecycleError):
                receipt = None
            if receipt:
                record = executor.lifecycle.get_task(run_id) or {}
                assignment = record.get("assignment") or {}
                context = context_from_record(
                    record, action_views=action_views(assignment))
        # An open obligation blocks its dependent scope, not the whole job.
        # Independent work may proceed while another capability waits for a
        # material fact; the compiled request and readiness predicates still
        # decide what is executable.
        ready_operations = [
            item for item in operation_capabilities(assignment)
            if str(item.get("status") or "") == "ready"
        ]
        if open_unresolved_questions(record) and not ready_operations:
            break
        observations = evidence_observations(record)
        if not observations and status == "waiting" and ready_operations:
            observations = _waiting_observations(
                assignment, allow_reviewed=force_wait_review)
        if status == "completed" and not (
                allow_completed_evidence and observations):
            break
        # Only new evidence reads can drive a proposal; a business calculation
        # result is not fresh evidence and must not cause the model to repeat
        # the same work.
        context = context_from_record(
            record, action_views=action_views(assignment))
        unread = unread_authorized_sources(assignment)
        # The discovery prompt already tells the model to use
        # context.unread_sources when it is non-empty. Populate that contract
        # from the same bounded source views the model can already see; this
        # does not add authority or raw content.
        unread_views = [
            dict(source) for source in context.get("sources") or []
            if isinstance(source, Mapping) and not source.get("read")
        ]
        if unread_views:
            context["unread_sources"] = unread_views
            context["unread_source_count"] = len(unread_views)
        waiting_open = any(
            str(step.get("status") or "") == "waiting"
            and str(step.get("adapter") or "") == "assignment.wait"
            for step in assignment.get("steps") or [])
        # Discovery continuation: let the model choose an additional read from
        # the retained handles when no supported operation is ready yet, or
        # when a declared prerequisite is a business record that the remaining
        # authorized scope can still supply. The compiler validates the handle;
        # no upload or new authority.
        needs_more_evidence = any(
            str(item.get("status") or "") in (
                "unavailable", "missing", "ambiguous")
            for item in context.get("available_business_operations") or []
            if isinstance(item, dict))
        connected_read_answer = next(
            (observation for observation in observations
             if isinstance(observation, Mapping)
             and observation.get("kind") == "connected_read_answer"),
            None)
        if connected_read_answer is not None:
            context["connected_read_answer"] = connected_read_answer
        if (unread or connected_read_answer is not None) and (
                not context.get("work_request_schemas")
                or (needs_more_evidence and not waiting_open)):
            remaining = max(0.0, deadline - time.monotonic())
            expected_route, expected_build = _route_expected_identity(
                route_pin, route_decision)
            discovery = await propose_employee_work(
                context, llm_service=llm,
                deadline_seconds=remaining,
                provider_model=provider_model,
                strict_pin=True if route_pin else None,
                expected_route=expected_route,
                expected_build=expected_build,
                qualification_authority=(
                    route_authority if route_pin else None))
            if route_pin:
                _record_route_identity(
                    executor, run_id, route_pin, route_decision, discovery)
            proposal = discovery.get("proposal") or {}
            round_record = {
                "source": discovery.get("source"),
                "technical_fallback": discovery.get(
                    "technical_fallback", False),
                "decision": "evidence_read",
                "errors": discovery.get("errors") or [],
                "failure_stage": discovery.get("failure_stage"),
                "attempt_id": discovery.get("attempt_id"),
                "routing": discovery.get("routing"),
                "unread_source_count": len(unread),
                "proposal_kind": proposal.get("proposal_kind"),
                "proposal_reason": proposal.get("reason"),
                "proposal_sources": [
                    read.get("source_id")
                    for read in proposal.get("evidence_reads") or []
                ],
                "proposal_clarification": (
                    proposal.get("clarification") or {}),
                "observation_ids": [
                    item["observation_id"] for item in observations],
            }
            rounds.append(round_record)
            _record_employee_routing(
                executor, run_id, discovery.get("routing"),
                stage="employee_evidence_selection",
                attempt_id=discovery.get("attempt_id"))
            reads = list(proposal.get("evidence_reads") or [])

            def _compile_reads(candidate):
                try:
                    compiled = compile_evidence_read_patch(
                        assignment, candidate, context)
                except Exception as exc:  # noqa: BLE001 - typed refusal
                    round_record.setdefault(
                        "adoption_errors", []).append(
                            f"{type(exc).__name__}: {exc}")
                    return None
                round_record.setdefault("selected_sources", []).extend(
                    compiled.get("selected") or [])
                return compiled

            compiled = _compile_reads(proposal) if reads else None
            if compiled is None or not compiled.get("patch"):
                # One bounded repair sees only the unread handles, so the
                # model cannot repeat a source it already read. It still
                # selects through the same proposal/compiler contract.
                repair_sources = [
                    dict(source) for source in context.get("sources") or []
                    if isinstance(source, Mapping) and not source.get("read")
                ]
                remaining = max(0.0, deadline - time.monotonic())
                if repair_sources and remaining > 0:
                    repair_context = dict(context)
                    repair_context["sources"] = repair_sources
                    repair_context["unread_sources"] = repair_sources
                    repair_context["unread_source_count"] = len(
                        repair_sources)
                    repair_context["repair"] = (
                        "Select only from the unread authorized sources.")
                    expected_route, expected_build = (
                        _route_expected_identity(route_pin, route_decision))
                    repaired = await propose_employee_work(
                        repair_context, llm_service=llm,
                        deadline_seconds=remaining,
                        provider_model=provider_model,
                        strict_pin=True if route_pin else None,
                        expected_route=expected_route,
                        expected_build=expected_build,
                        qualification_authority=(
                            route_authority if route_pin else None))
                    if route_pin:
                        _record_route_identity(
                            executor, run_id, route_pin, route_decision,
                            repaired)
                    repair_proposal = repaired.get("proposal") or {}
                    round_record["repair_source"] = repaired.get("source")
                    round_record["repair_sources"] = [
                        read.get("source_id")
                        for read in repair_proposal.get("evidence_reads") or []
                    ]
                    if repair_proposal.get("evidence_reads"):
                        repaired_compiled = _compile_reads(repair_proposal)
                        if (repaired_compiled
                                and repaired_compiled.get("patch")):
                            compiled = repaired_compiled
                            round_record["repair"] = "unread_scope"
                if compiled is None or not compiled.get("patch"):
                    # The authorized scope still has unread handles. A model
                    # proposal that only re-reads known sources (or asks
                    # without reading) must not become a user question while
                    # the scope can satisfy the need. This fallback is labeled
                    # and uses the same handle/compiler path; it grants no new
                    # permission.
                    fallback_proposal = deterministic_unread_evidence_proposal(
                        unread)
                    if fallback_proposal:
                        round_record["fallback"] = (
                            "deterministic_unread_scope")
                        fallback_compiled = _compile_reads(fallback_proposal)
                        if (fallback_compiled
                                and fallback_compiled.get("patch")):
                            compiled = fallback_compiled
            if compiled is not None and compiled.get("patch"):
                try:
                    adopted = apply_plan_patch(
                        executor.lifecycle, run_id, compiled["patch"],
                        rationale=(
                            "employee selected additional authorized evidence"))
                except Exception as exc:  # noqa: BLE001
                    round_record["adoption_error"] = (
                        f"{type(exc).__name__}: {exc}")
                    break
                round_record["adoption_status"] = adopted.get("status")
                execution = await executor.execute(run_id, max_steps=12)
                round_record["execution_status"] = (
                    (execution.get("assignment") or {}).get("status"))
                round_record["evaluation"] = (
                    await _record_round_business_outcome(
                        executor, run_id, discovery,
                        stage="employee_evidence_selection",
                        assignment=assignment,
                        extra_features={
                            "adoption_status": adopted.get("status"),
                            "selected_sources": list(
                                round_record.get("selected_sources") or []),
                            "attempt_id": round_record.get("attempt_id"),
                            "repair_source": round_record.get(
                                "repair_source"),
                            "repair_sources": list(
                                round_record.get("repair_sources") or []),
                        }))
                if round_record["execution_status"] in (
                        "completed", "failed", "cancelled"):
                    break
                continue
            round_record["progress"] = "no_progress"
            fallback = missing_prerequisite_question(context)
            if fallback:
                await _record_information_wait(
                    executor, run_id, [fallback])
                round_record["obligation"] = fallback
                round_record["obligation_source"] = (
                    "deterministic_missing_prerequisite")
            break
        if not observations or (
            waiting_open and not unread and not context.get("ready_operations")
            and receiving_wait_covers_prerequisites(
                assignment, context.get("missing_prerequisites") or [])
        ):
            break
        if (not unread and not waiting_open
                and not open_unresolved_questions(record)
                and (assignment.get("provenance") or {}).get("started_from")
                == "employee_objective"
                and quote_lacks_freight_authority(assignment, context)):
            from core.reviewed_formula_terms import current_reviewed_freight

            fact = await run_in_threadpool(current_reviewed_freight, assignment)
            if fact:
                def add_formula_fact(fresh, plan):
                    if fresh.get("task_version") != record.get("task_version"):
                        raise TaskLifecycleError("The quote changed while reviewing formula guidance.")
                    if any(item.get("fact_id") == "freight" for item in plan.get("facts") or []):
                        raise TaskLifecycleError("The quote freight already has a recorded decision.")
                    plan["facts"] = [*(plan.get("facts") or []), fact]
                    return plan, None

                try:
                    executor.lifecycle.mutate_assignment_and_task(
                        run_id, add_formula_fact, rationale="Apply approved workbook freight guidance")
                except TaskLifecycleError:
                    break
                record = executor.lifecycle.get_task(run_id) or {}
                assignment = record.get("assignment") or {}
                context = context_from_record(record, action_views=action_views(assignment))
            else:
                question = _quote_freight_question(assignment)
                await _record_information_wait(executor, run_id, [question])
                rounds.append({
                    "source": "deterministic",
                    "decision": "clarify",
                    "obligation": question,
                    "obligation_source": "deterministic_missing_prerequisite",
                    "progress": "no_progress",
                })
                break
        if (not unread and not waiting_open
                and not open_unresolved_questions(record)
                and (assignment.get("provenance") or {}).get("started_from")
                == "employee_objective"):
            item_question = _quote_item_match_question(assignment)
            if item_question:
                await _record_information_wait(
                    executor, run_id, [item_question])
                rounds.append({
                    "source": "deterministic",
                    "decision": "clarify",
                    "obligation": item_question,
                    "obligation_source": "deterministic_missing_prerequisite",
                    "progress": "no_progress",
                })
                break
        expected_route, expected_build = _route_expected_identity(
            route_pin, route_decision)
        proposal_result = await propose_adaptation(
            context, observations, assignment=assignment, llm_service=llm,
            provider_model=provider_model,
            deadline=deadline,
            strict_pin=True if route_pin else None,
            expected_route=expected_route,
            expected_build=expected_build,
            qualification_authority=(
                route_authority if route_pin else None))
        if route_pin:
            _record_route_identity(
                executor, run_id, route_pin, route_decision, proposal_result)
        for observed in observations:
            if observed.get("kind") == "waiting_state" and observed.get(
                    "step_id"):
                _mark_wait_reviewed(
                    executor, run_id, str(observed["step_id"]))
        proposal = proposal_result.get("proposal") or {}
        round_record = {
            "source": proposal_result.get("source"),
            "technical_fallback": proposal_result.get(
                "technical_fallback", False),
            "decision": proposal.get("decision"),
            "errors": proposal_result.get("errors") or [],
            "failure_stage": proposal_result.get("failure_stage"),
            "attempt_id": proposal_result.get("attempt_id"),
            "routing": proposal_result.get("routing"),
            "observation_ids": [item["observation_id"]
                                for item in observations],
        }
        rounds.append(round_record)
        _record_employee_routing(
            executor, run_id, proposal_result.get("routing"),
            stage="employee_adaptation",
            attempt_id=proposal_result.get("attempt_id"))
        if proposal_result.get("source") == "model_wait_choice":
            # A parsed wait/clarify/retain is not a business success. Record
            # the decision's policy state before any adoption branch; a later
            # explicit task outcome may annotate the same generation.
            round_record["evaluation"] = await _record_round_business_outcome(
                executor, run_id, proposal_result,
                stage="employee_wait_choice", assignment=assignment,
                outcome_override={"objective_met": None},
                extra_features={
                    "attempt_id": round_record.get("attempt_id"),
                    "business_decision": (
                        proposal_result.get("business_decision")
                        or proposal.get("decision") or "wait"),
                })
        if not proposal or proposal.get("decision") in ("retain",):
            question = missing_prerequisite_question(assignment)
            started_from = str(
                (assignment.get("provenance") or {}).get("started_from") or "")
            if (question is None
                    and started_from == "employee_objective"):
                freight_missing = (
                    proposal_result.get("missing_quote_freight") is True
                    or (proposal_result.get("technical_fallback") is True
                        and not unread and not waiting_open
                        and quote_lacks_freight_authority(assignment, context)))
                tax_missing = (
                    proposal_result.get("technical_fallback") is True
                    and not unread and not waiting_open
                    and _quote_has_explicit_requester_lines(assignment)
                    and _quote_freight_already_accepted(assignment)
                    and quote_lacks_tax_authority(assignment, context))
                if freight_missing:
                    question = _quote_freight_question()
                elif tax_missing:
                    question = _quote_tax_question(assignment)
            if question and not open_unresolved_questions(
                    executor.lifecycle.get_task(run_id) or {}):
                await _record_information_wait(
                    executor, run_id, [question])
                round_record["obligation"] = question
                round_record["obligation_source"] = (
                    "deterministic_missing_prerequisite")
                round_record["progress"] = "no_progress"
            break
        if proposal_result.get("source") not in (
                "model", "model_repaired", "model_compact",
                "model_wait_choice"):
            # A semantic wait rejection returns a deterministic, targeted
            # clarification. It is not model work, but the question must
            # still be persisted so the rejected wait cannot silently
            # abandon the missing prerequisite. Other deterministic
            # fallbacks remain inert here.
            if not (
                    proposal.get("decision") == "clarify"
                    and proposal_result.get("failure_stage")
                    == "wait_choice_policy"):
                break
        if proposal.get("decision") == "clarify":
            clarification = proposal.get("clarification") or {}
            question = str(clarification.get("question") or "").strip()
            if not question:
                # A bare "clarify" is not actionable. Fall back to the
                # capability's declared missing prerequisite instead of
                # silently abandoning the objective.
                fallback = missing_prerequisite_question(assignment)
                if fallback and not open_unresolved_questions(
                        executor.lifecycle.get_task(run_id) or {}):
                    await _record_information_wait(
                        executor, run_id, [fallback])
                    round_record["obligation"] = fallback
                    round_record["obligation_source"] = (
                        "deterministic_empty_clarification")
                    round_record["progress"] = "no_progress"
                break
            if question:
                missing = [
                    dict(item) for item in (
                        context.get("missing_prerequisites") or [])
                    if isinstance(item, Mapping)
                ]
                chosen = next((
                    item for item in missing
                    if str(item.get("question_hint") or "").strip()
                    == question), None)
                if chosen is None and missing:
                    chosen = next((
                        item for item in missing
                        if str(item.get("operation") or "").replace(
                            "_", " ") in question.lower()), missing[0])
                entry = {
                    "kind": "business_decision",
                    "question": question,
                    "concept": clarification.get("concept") or None,
                    "reason": clarification.get("unblocks") or None,
                    "next_action": "Confirm the missing business fact.",
                    "next_retrieval": clarification.get("unblocks") or None,
                }
                if chosen:
                    # Scope the durable obligation to the fact this question
                    # explicitly requests. A capability missing two roles keeps
                    # the unrequested role blocking (it is still absent from
                    # the compiler's role binding); it must not become part of
                    # this question's settlement identity.
                    requested_roles = scoped_missing_roles(
                        chosen, clarification)
                    entry["kind"] = "missing_evidence"
                    entry["concept"] = (
                        entry["concept"] or chosen.get("operation"))
                    entry["item"] = chosen.get("label")
                    entry["missing_roles"] = list(requested_roles)
                    entry["inputs"] = {
                        "operation": chosen.get("operation"),
                        "missing": list(requested_roles),
                        "known_identities": dict(
                            chosen.get("known_identities") or {}),
                    }
                    entry["reason"] = (
                        entry["reason"] or (
                            "missing prerequisite: "
                            + ", ".join(requested_roles)))
                    entry["next_retrieval"] = (
                        chosen.get("question_hint")
                        or entry["next_retrieval"])
                added = await _record_information_wait(
                    executor, run_id, [entry])
                round_record["clarification"] = clarification
                if (added and chosen
                        and proposal_result.get("failure_stage") == "wait_choice_policy"
                        and any(item.get("operation") != chosen.get("operation")
                                for item in ready_operations)):
                    # Only a newly persisted scoped question permits a
                    # subsequent round, within the original request budget.
                    continue
            break
        if proposal.get("decision") not in ("replan", "work_request"):
            break
        if not proposal.get("work_request"):
            break
        try:
            adopted = adopt_adaptation(
                executor.lifecycle, run_id, proposal,
                rationale="ordinary objective adaptive follow-up")
        except Exception as exc:  # noqa: BLE001 - typed refusal
            round_record["adoption_error"] = f"{type(exc).__name__}: {exc}"
            break
        round_record["adoption_status"] = adopted.get("status")
        round_record["work_request_operation"] = (
            (proposal.get("work_request") or {}).get("operation"))
        if adopted.get("status") != "applied":
            break
        execution = await executor.execute(run_id, max_steps=12)
        round_record["execution_status"] = (
            (execution.get("assignment") or {}).get("status"))
        round_record["evaluation"] = await _record_round_business_outcome(
            executor, run_id, proposal_result,
            stage="employee_adaptation", assignment=assignment,
            extra_features={
                "adoption_status": adopted.get("status"),
                "work_request_operation": (
                    (proposal.get("work_request") or {}).get("operation")),
                "repair": proposal_result.get("repair"),
                "attempt_id": round_record.get("attempt_id"),
            })
        if round_record["execution_status"] in (
                "completed", "failed", "cancelled"):
            break
    if rounds and isinstance(rounds[-1], Mapping):
        _configuration_pause(
            executor, run_id, routing=rounds[-1].get("routing"))
    return rounds


@router.post("/from-objective")
async def start_employee_objective(
    body: EmployeeObjectiveStart,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Start employee work; an optional key retains the exact original."""
    if body.idempotency_key is not None:
        return await _original_employee_objective(body, current_user, db)
    prepared = await _prepare_employee_objective(body, current_user, db)
    plan, employee_id = prepared["plan"], prepared["employee_id"]
    workspace_id, tenant_id = plan["workspace_id"], plan["tenant_id"]
    executor = _executor({
        "workspace_id": workspace_id,
        "tenant_id": tenant_id,
    })
    record = executor.create_assignment(
        body.conversation_id or f"chat-assignment-{uuid.uuid4().hex[:12]}",
        body.objective,
        assignment=plan,
        employee_id=employee_id,
        workspace_id=workspace_id,
        tenant_id=tenant_id,
        entities=[],
        requested_fields=[],
    )
    return await _finish_employee_objective(executor, record, prepared)


@router.post("/from-objective/reconcile-launch")
async def reconcile_employee_launch(body: EmployeeObjectiveStart,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return await _original_employee_objective(body, current_user, db, read_only=True)


@router.post("/from-objective/cancel-launch")
async def cancel_employee_launch(body: EmployeeObjectiveStart,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return await _original_employee_objective(body, current_user, db, cancel_only=True)


async def _original_employee_objective(body, current_user, db, *, read_only=False, cancel_only=False):
    from core.assignment_launch_write_service import admit_original_launch
    from core.employee_launch_preparation import prepare_original
    from core import agent_decision_write_service as decisions

    if body.idempotency_key is None:
        raise HTTPException(422, detail="Original idempotency_key is required")
    if body.request_public_terms and body.corrects_run_id is not None:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "request_public_terms_conflict",
                "message": (
                    "request_public_terms is only valid for a new source-free "
                    "assignment, not a correction."
                ),
            },
        )
    payload = {**body.model_dump(exclude={"idempotency_key", "original_scope"}),
               "launch_kind": "employee_objective"}
    if not payload.get("request_public_terms"):
        # Omit false so existing canonical request digests and receipts replay
        # byte-for-byte; an explicit true remains part of the digest.
        payload.pop("request_public_terms", None)
    if not payload.get("use_reviewed_service_price"):
        # Omit the default too so old canonical launch digests are unchanged.
        payload.pop("use_reviewed_service_price", None)
    if payload.get("public_search_publisher_domain") is None:
        payload.pop("public_search_publisher_domain", None)
    if payload.get("corrects_run_id") is None:
        payload.pop("corrects_run_id", None)
    operation_id = 'assignment-launch:' + str(uuid.uuid5(uuid.NAMESPACE_URL,
        decisions._canonical([str(current_user.id), body.idempotency_key])))
    warm = {}

    async def prepare(principal):
        value = await prepare_original(db, principal=principal,
            operation_id=operation_id, payload=payload,
            prepare=lambda actor: _prepare_employee_objective(body.model_copy(deep=True), actor, db))
        warm.update(value)
        plan = value["plan"]
        metadata = {k: value[k] for k in ("proposal", "proposal_result", "clarification", "provider_model", "dispatch_operation_id")}
        plan.setdefault("provenance", {})["original_employee_proposal"] = metadata
        return plan, value["employee_id"]

    result = await admit_original_launch(db, actor_user=current_user,
        key=body.idempotency_key, payload=payload, prepare=prepare,
        executor_factory=_executor, read_only=read_only, cancel_only=cancel_only,
        expected_scope=body.original_scope)
    if result.get("status") not in ("verified", "already_applied"):
        detail = {**result}
        if isinstance(detail.get("verification"), dict):
            detail["verification"] = {**detail["verification"], "effect_scope": "task_admission"}
        raise HTTPException(int(result.get("http_status") or 503), detail=detail)
    data = result["data"]
    proof = {"launch_kind": "employee_objective", "launch_operation_id": data["operation_id"],
        "launch_identity": {"request_id": body.idempotency_key, "actor_id": data["actor_id"],
            "workspace_id": data["workspace_id"], "tenant_id": data["tenant_id"]},
        "launch_verification": {**data["verification"], "effect_scope": "task_admission"}}
    if data.get("cancelled") is True:
        return {**proof, "status": "cancelled", "cancelled": True,
            "original_effect": "none", "run_id": None,
            "preparation_effect": "not_certified_by_task_cancellation",
            "launch_verification": {**proof["launch_verification"], "effect_scope": "request_cancellation"}}
    executor = _executor(data)
    record = executor.lifecycle.get_task(data["run_id"]) or {}
    plan = record.get("assignment") or {}
    metadata = (plan.get("provenance") or {}).get("original_employee_proposal")
    if not isinstance(metadata, dict):
        raise HTTPException(503, detail="Original employee preparation is unverified")
    prepared = {**metadata, "plan": plan}
    if result["status"] == "verified" and not read_only and not cancel_only:
        prepared["llm"] = warm.get("llm")
        if (body.use_model and not body.use_reviewed_service_price
                and plan.get("sources") and prepared["llm"] is None):
            prepared["llm"] = _employee_llm(current_user, db)
        response = await _finish_employee_objective(executor, {"run_id": data["run_id"]}, prepared)
    else:
        response = _employee_objective_response(executor, data["run_id"], prepared)
    return {**response, **proof}


async def _prepare_employee_objective(body, current_user, db):
    """Existing proposal/compiler path; no task creation or executor dispatch."""
    corrects_run_id = _validate_corrects_run_id(body.corrects_run_id, current_user)
    if not str(body.objective or "").strip():
        raise HTTPException(status_code=422, detail="objective is required")
    workspace_id = current_user.workspace_id or "default"
    tenant_id = current_user.tenant_id or "default"
    employee = current_user
    if body.employee_id and body.employee_id != current_user.id:
        employee = db.query(User).filter(
            User.id == body.employee_id,
            User.workspace_id == workspace_id,
            User.tenant_id == tenant_id,
        ).first()
        if employee is None:
            raise HTTPException(status_code=404, detail="Employee not found")
        if not user_meets_role(current_user, UserRole.TEAM_LEAD):
            raise HTTPException(
                status_code=403,
                detail="Only a supervisor may assign work to another employee")
    if body.agent_id:
        agent = db.query(AgentRegistry).filter(
            AgentRegistry.id == body.agent_id,
            AgentRegistry.workspace_id == workspace_id,
            AgentRegistry.tenant_id == tenant_id,
        ).first()
        if agent is None:
            raise HTTPException(status_code=404, detail="Employee agent not found")

    requested_output = str(body.requested_output or "").strip().lower()
    if requested_output and requested_output not in (
            "document", "presentation", "document_reply", "research_brief"):
        raise HTTPException(
            status_code=422,
            detail=(
                "requested_output must be document, presentation or "
                "document_reply or research_brief for employee-decided artifact work"))
    requested_quote_lines = _accepted_requested_quote_lines(
        body, current_user)
    research_brief = requested_output == "research_brief"
    if research_brief and not body.request_public_terms:
        raise HTTPException(
            status_code=422,
            detail="A research brief requires starting with public research.")
    requested_reply = requested_output == "document_reply"
    if requested_reply and body.idempotency_key is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "requested_output 'document_reply' requires idempotency_key"))
    if requested_reply and not requested_quote_lines:
        raise HTTPException(
            status_code=422,
            detail=(
                "requested_output 'document_reply' requires explicit accepted "
                "requester quote_lines; it is not a generic reply output"))
    requested_artifact_kind = (
        "document" if requested_reply or research_brief else requested_output)
    confirmed_price_currency = (
        requested_quote_lines.get("confirmed_price_currency")
        if requested_quote_lines else None)
    initial_wait_allowed = body.idempotency_key is not None
    action_views = _employee_action_views(body.authorized_actions)
    has_explicit_connected_read = any(
        view.get("parameters_schema") is not None for view in action_views)
    can_wait_without_source = (
        initial_wait_allowed or has_explicit_connected_read)
    if body.use_reviewed_service_price and has_explicit_connected_read:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "reviewed_service_price_scope_conflict",
                "message": (
                    "use_reviewed_service_price is limited to one accepted "
                    "quote line and a local draft reply; connected reads are "
                    "not authorized."
                ),
            },
        )
    # No declared source is missing information, not permission to discover
    # or read arbitrary data. Explicit references/scopes keep the same resolver.
    # An explicitly authorized connected read may be proposed without a file.
    resolved_sources = ([] if (not body.sources and not body.source_scope
                        and can_wait_without_source) else
                        _resolve_objective_sources(body, current_user, db))
    quote_item_column = _validated_quote_item_column(
        getattr(body, "quote_item_column", None),
        resolved_sources,
        requested_quote_lines,
    )
    # A single catalog-item quote with an explicit reviewed freight scope may
    # reuse the exact approved workbook freight formula column. User-supplied
    # formula coordinates always take precedence; no exact match leaves the
    # normal freight review path active.
    formula_scope_value = (body.task_context or {}).get("formula_scope")
    explicit_freight_scope = (
        isinstance(formula_scope_value, Mapping)
        and isinstance(formula_scope_value.get("task"), str)
        and formula_scope_value["task"].strip().lower() == "quote"
        and isinstance(formula_scope_value.get("category"), str)
        and bool(formula_scope_value["category"].strip())
        and isinstance(formula_scope_value.get("unit"), str)
        and bool(formula_scope_value["unit"].strip())
    )
    requested_lines = (
        requested_quote_lines.get("lines")
        if isinstance(requested_quote_lines, Mapping) else None)
    single_catalog_item = (
        quote_item_column is not None
        and isinstance(requested_lines, list)
        and len(requested_lines) == 1
        and isinstance(requested_lines[0], Mapping)
        and isinstance(requested_lines[0].get("item_id"), str)
        and bool(requested_lines[0].get("item_id"))
    )
    user_formula_coordinates = any(
        isinstance(reference, Mapping)
        and any(reference.get(key) is not None
                for key in ("formula_column", "formula_row"))
        for reference in (body.sources or [])
    )
    selected_source = (
        resolved_sources[0]
        if len(resolved_sources) == 1
        and isinstance(resolved_sources[0], Mapping)
        else None)
    if selected_source is not None and (
            selected_source.get("formula_column") is not None
            or selected_source.get("formula_row") is not None):
        user_formula_coordinates = True
    selected_workbook_parquet = (
        selected_source is not None
        and str(selected_source.get("kind") or "") == "workbook"
        and str(selected_source.get("representation") or "") == "parquet_frame"
        and not selected_source.get("internal_fixture")
    )
    if (selected_workbook_parquet and single_catalog_item
            and explicit_freight_scope and not user_formula_coordinates):
        raw_columns = selected_source.get("columns")
        columns = raw_columns if isinstance(raw_columns, (list, tuple)) else []
        sheet_columns = [
            column for column in columns if column != "__sheet_row"
        ]
        from core.reviewed_formula_terms import approved_freight_column

        approved_column = approved_freight_column(
            {
                "workspace_id": workspace_id,
                "tenant_id": tenant_id,
                "provenance": {
                    "agent_id": body.agent_id,
                    "formula_scope": formula_scope_value,
                },
            },
            selected_source,
            sheet_columns,
            db=db,
        )
        if approved_column and sheet_columns.count(approved_column) == 1:
            resolved_sources = [_bind_quote_item_formula_source(
                selected_source, approved_column)]
    quote_item_formula = _quote_item_formula_provenance(
        resolved_sources, quote_item_column, requested_quote_lines)
    teaching_recipient = str(
        (body.task_context or {}).get("recipient") or "") or None
    teaching_scope = str(
        (body.task_context or {}).get("task_scope") or "") or None
    teaching_now = datetime.now(timezone.utc).isoformat()
    if requested_reply:
        requested_output_types = ["document", "email"]
    elif requested_artifact_kind:
        requested_output_types = [requested_artifact_kind]
    else:
        requested_output_types = []
    teaching = _teaching_snapshot_for_start(
        db,
        agent_id=body.agent_id,
        workspace_id=workspace_id,
        output_types=requested_output_types,
        task_context=body.task_context,
        recipient=teaching_recipient,
        task_scope=teaching_scope,
        now=teaching_now,
    )
    if body.request_public_terms and (
            body.corrects_run_id is not None
            or body.sources
            or body.source_scope
            or has_explicit_connected_read
            or resolved_sources):
        raise HTTPException(
            status_code=422,
            detail={
                "error": "request_public_terms_conflict",
                "message": (
                    "request_public_terms is only valid for a new source-free "
                    "assignment and cannot be combined with corrections, "
                    "sources, or connected-read requests."
                ),
            },
        )
    teaching = _resolve_employee_teaching_terms(
        teaching,
        db=db,
        agent_id=body.agent_id,
        workspace_id=workspace_id,
        tenant_id=tenant_id,
        task_context=body.task_context,
        local_terms=body.teaching_terms,
        objective=body.objective,
        now=teaching_now,
    )
    context = build_employee_context(
        objective=body.objective,
        employee_id=employee.id,
        agent_id=body.agent_id,
        workspace_id=workspace_id,
        tenant_id=tenant_id,
        teaching=teaching,
        sources=resolved_sources,
        task_context=body.task_context,
        criteria=[],
        facts=[],
        open_obligations=[],
        authorized_actions=body.authorized_actions,
        action_views=action_views,
        budget=body.budget or {},
        quote_lines=(
            requested_quote_lines["lines"]
            if requested_quote_lines else None),
        confirmed_price_currency=confirmed_price_currency,
    )
    reviewed_service_price = None
    reviewed_calculation = None
    reviewed_term_receipt = None
    reviewed_deliverables = []
    if body.use_reviewed_service_price:
        reviewed_service_price = _reviewed_service_price_for_launch(
            db,
            agent_id=body.agent_id,
            workspace_id=workspace_id,
            tenant_id=tenant_id,
            task_context=body.task_context,
            quote_line=dict(requested_lines[0]),
            now=teaching_now,
        )
        reviewed_calculation = {
            "line_items": [dict(reviewed_service_price["line_item"])],
        }
        reviewed_line_currency = (
            reviewed_service_price["line_item"].get("currency"))
        reviewed_currency = (
            confirmed_price_currency or reviewed_line_currency)
        if (confirmed_price_currency and reviewed_line_currency
                and str(confirmed_price_currency).strip().upper()
                != str(reviewed_line_currency).strip().upper()):
            _raise_reviewed_service_price_terms(
                "confirmed quote currency conflicts with the reviewed "
                "service price currency")
        reviewed_calculation_terms, reviewed_term_receipt = (
            _reviewed_service_price_terms(
                teaching, context=context, quote_currency=reviewed_currency,
                now=teaching_now))
        reviewed_calculation.update(reviewed_calculation_terms)
        if requested_reply:
            reviewed_artifact_path = allocate_output_path(
                employee, kind=requested_artifact_kind, title=body.objective,
                assignment_id=f"draft-{uuid.uuid4().hex[:12]}")
            reviewed_deliverables = [
                {
                    "deliverable_id": "del-requested-output",
                    "kind": requested_artifact_kind,
                    "description": body.objective,
                    "required": True,
                    "step_id": "requested-artifact",
                    "path": reviewed_artifact_path,
                },
                {
                    "deliverable_id": "del-requested-reply",
                    "kind": "email_draft",
                    "description": body.objective,
                    "required": True,
                    "step_id": "requested-reply-draft",
                    "reply_from_total": True,
                },
            ]
        # The reviewed price is server authority. This arm never calls a
        # model or opens a source; plan_assignment still owns quote, tax,
        # freight, and draft-output admission below.
        llm = None
        provider_model = _employee_provider_model()
        proposal = {
            "proposal_kind": "plan",
            "reason": (
                "Draft a local reply from the accepted quote line and its "
                "verified reviewed service price."
            ),
            "output_intent": "document_reply",
        }
        proposal_result = {
            "proposal": proposal,
            "source": "reviewed_service_price",
            "technical_fallback": False,
            "errors": [],
        }
        compiled_plan_kwargs = {"sources": [], "actions": [], "facts": []}
        clarification = None
    else:
        source_free = not resolved_sources and not has_explicit_connected_read
        requester_public_terms = (
            source_free and body.corrects_run_id is None
            and body.request_public_terms)
        allow_no_file_model_proposal = (
            body.use_model and has_explicit_connected_read)
        if requester_public_terms:
            # No model lookup, availability check, or proposal call on this arm.
            llm = None
            provider_model = None
            proposal_result = {
                "proposal": {
                    "proposal_kind": "clarification",
                    "reason": "The requester asked for public-only search terms.",
                    "clarification": {
                        "question": (
                            "Provide public-only search terms for finding a public "
                            "reference."
                        ),
                        "concept": "public_search_terms",
                        "unblocks": "Find a public reference.",
                        "expected_answer_type": "text",
                    },
                },
                "source": "requester_public_terms",
                "technical_fallback": False,
                "errors": [],
            }
        elif not resolved_sources and not allow_no_file_model_proposal:
            llm = None
            provider_model = _employee_provider_model()
            from core.employee_proposal import deterministic_employee_proposal
            proposal_result = {
                "proposal": deterministic_employee_proposal(context),
                "source": "deterministic", "technical_fallback": False,
                "errors": [],
            }
        else:
            llm = (_employee_llm(current_user, db)
                   if body.use_model else None)
            provider_model = _employee_provider_model()
            proposal_result = await propose_employee_work(
                context, llm_service=llm, provider_model=provider_model,
                deadline_seconds=float(os.getenv(
                    "ATOM_EMPLOYEE_ADVANCE_DEADLINE_SECONDS", "240")))
        question_proposal = proposal_result.get("proposal")
        question_clarification = (
            question_proposal.get("clarification")
            if isinstance(question_proposal, dict)
            else None)
        question_text = (
            question_clarification.get("question")
            if isinstance(question_clarification, dict)
            else None)
        missing_field_question_only = (
            proposal_result.get("missing_field_question") is True
            and isinstance(question_proposal, dict)
            and question_proposal.get("proposal_kind") == "clarification"
            and not question_proposal.get("evidence_reads")
            and llm is not None
            and isinstance(question_text, str)
            and bool(question_text.strip())
        )
        if (body.use_model and has_explicit_connected_read
                and not body.sources and not body.source_scope
                and not resolved_sources
                and not (initial_wait_allowed and missing_field_question_only)
                and proposal_result.get("source") == "deterministic"
                and (llm is None or proposal_result.get(
                    "technical_fallback", False))):
            routing = proposal_result.get("routing")
            routing_error = (
                routing.get("error") if isinstance(routing, dict) else None
            )
            routing_error_code = (
                routing_error.get("code")
                if isinstance(routing_error, dict)
                else None
            )
            if (isinstance(routing_error_code, str)
                    and routing_error_code == "no_suitable_configured_model"):
                message = (
                    "Selected connected read could not be planned. "
                    "No records were read. No configured model meets the "
                    "requirements for selecting records. In AI Settings, enable "
                    "a suitable model approved for this data, then retry.")
            else:
                message = (
                    "Selected connected read could not be planned. "
                    "No records were read. Check model availability in AI "
                    "Settings and retry.")
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "connected_read_planning_unavailable",
                    "message": message,
                },
            )
        checked = validate_employee_proposal(
            proposal_result.get("proposal"), context)
        if not checked["valid"]:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "employee_proposal_invalid",
                    "message": "The employee proposal was not executable.",
                    "errors": checked["errors"],
                },
            )
        proposal = checked["proposal"]
        compiled = compile_employee_proposal(
            proposal, context, sources=resolved_sources, facts=[])
        if not compiled["valid"]:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "employee_proposal_compile_failed",
                    "message": "The employee proposal could not be compiled.",
                    "errors": compiled["errors"],
                },
            )
        compiled_plan_kwargs = compiled["plan_kwargs"] or {}
        clarification = compiled_plan_kwargs.get("clarification")
        if (not initial_wait_allowed and not proposal.get("evidence_reads") and clarification):
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "employee_clarification_required",
                    "message": clarification.get("question"),
                    "clarification": clarification,
                    "proposal_source": proposal_result.get("source"),
                    "technical_fallback": proposal_result.get(
                        "technical_fallback", False),
                },
            )
    accepted_actions = list(dict.fromkeys(
        ["retrieve", *list(body.authorized_actions or [])]))
    if requested_output:
        accepted_actions = list(dict.fromkeys(
            [*accepted_actions, "present"]))
    if body.use_reviewed_service_price:
        accepted_actions = list(dict.fromkeys([*accepted_actions, "calculate"]))
    if requested_reply:
        # Only the explicitly requested local reply draft needs edit authority;
        # this grants no connector or send action and is not exposed to model
        # action admission.
        accepted_actions = list(dict.fromkeys(
            [*accepted_actions, "edit"]))
    from core.reviewed_formula_terms import formula_scope

    plan = plan_assignment(
        objective=body.objective,
        sources=list(compiled_plan_kwargs.get("sources") or []),
        authorized_sources=list(resolved_sources),
        initial_questions=([_employee_clarification_question(clarification)]
                           if initial_wait_allowed and clarification else []),
        deliverables=reviewed_deliverables,
        calculation=reviewed_calculation,
        _verified_reviewed_service_price={
            **reviewed_service_price,
            "calculation": reviewed_calculation,
            "term_receipt": reviewed_term_receipt,
        } if reviewed_service_price else None,
        outbound=None,
        actions=list(compiled_plan_kwargs.get("actions") or []),
        wait=None,
        teaching_snapshot=teaching,
        authorized_actions=accepted_actions,
        employee_id=employee.id,
        workspace_id=workspace_id,
        tenant_id=tenant_id,
        agent_id=body.agent_id,
        budget=body.budget,
        facts=list(compiled_plan_kwargs.get("facts") or []),
        provenance={
            "conversation_id": body.conversation_id,
            "started_from": "employee_objective",
            **({"public_search_publisher_domain": body.public_search_publisher_domain}
               if body.request_public_terms and body.public_search_publisher_domain else {}),
            "formula_scope": formula_scope((body.task_context or {}).get("formula_scope")),
            "requester_id": current_user.id,
            **({"corrects_run_id": corrects_run_id}
               if current_user.id and corrects_run_id else {}),
            "proposal_source": proposal_result.get("source"),
            "proposal_reason": proposal.get("reason"),
            "technical_fallback": proposal_result.get(
                "technical_fallback", False),
            "use_model": (
                False if body.use_reviewed_service_price
                else bool(body.use_model)),
            "source_fingerprint": source_fingerprint(resolved_sources),
            "objective_identities": objective_identity_hints(
                body.objective),
            **({
                "requested_quote_lines": requested_quote_lines,
                "quote_lines": [
                    dict(line) for line in requested_quote_lines["lines"]],
                **({"quote_item_column": quote_item_column}
                   if quote_item_column is not None else {}),
                **({"confirmed_price_currency": confirmed_price_currency}
                   if confirmed_price_currency else {}),
            } if requested_quote_lines else {}),
            **({
                "reviewed_service_price": {
                    "quote_item_id": requested_lines[0]["item_id"],
                    "receipt": reviewed_service_price["receipt"],
                    **({"term_receipt": reviewed_term_receipt}
                       if reviewed_term_receipt else {}),
                },
            } if reviewed_service_price else {}),
            **({"quote_item_formula": quote_item_formula}
               if quote_item_formula is not None else {}),
            **({"output_intent": proposal["output_intent"]}
               if requested_output == "document"
               and proposal.get("output_intent") else {}),
        },
        workload_scope=_registered_workload_scope(
            body.registered_task_id, body.objective),
    )
    if body.use_reviewed_service_price and reviewed_deliverables:
        plan["provenance"].update({
            "requested_output": requested_output,
            "requested_output_path": reviewed_deliverables[0]["path"],
            "requested_output_deliverable_id": "del-requested-output",
            "requested_reply_step_id": "requested-reply-draft",
            "requested_reply_deliverable_id": "del-requested-reply",
        })
    if quote_item_formula is not None:
        _apply_quote_item_formula_column(
            plan,
            resolved_sources[0],
            quote_item_formula["formula_column"],
        )
    if quote_item_column is not None:
        _apply_quote_item_filter(
            plan,
            resolved_sources[0],
            quote_item_column,
            [line["item_id"] for line in requested_quote_lines["lines"]],
        )
    if body.registered_task_id and plan.get("workload_scope"):
        from core.canvas_capability_service import employee_workload_intent

        intent = employee_workload_intent(body.registered_task_id, body.objective)
        if intent:
            plan["provenance"]["registered_employee_work"] = intent
    # Server-owned compiled-work hold on the model-compiled plan (same
    # contract as the direct creation path).
    _bind_compiled_workload(plan, body.registered_task_id)
    if requested_output and not body.use_reviewed_service_price:
        from core.assignment_plan import new_deliverable

        artifact_path = allocate_output_path(
            employee, kind=requested_artifact_kind, title=body.objective,
            assignment_id=f"draft-{uuid.uuid4().hex[:12]}")
        deliverable_id = "del-requested-output"
        plan["deliverables"].append(new_deliverable(
            deliverable_id=deliverable_id,
            kind=requested_artifact_kind,
            description=body.objective,
            required=True,
            step_id="requested-artifact",
        ))
        plan["provenance"].update({
            "requested_output": requested_output,
            "requested_output_path": artifact_path,
            "requested_output_deliverable_id": deliverable_id,
        })
        plan["completion_criteria"].insert(0, {
            "criterion_id": f"artifact_verified:{deliverable_id}",
            "kind": "artifact_verified",
            "required": True,
            "verifier": "artifact_verified",
            "scope": {"workspace_id": workspace_id},
            "deliverable_id": deliverable_id,
        })
        if requested_reply:
            reply_step_id = "requested-reply-draft"
            reply_deliverable_id = "del-requested-reply"
            plan["deliverables"].append(new_deliverable(
                deliverable_id=reply_deliverable_id,
                kind="email_draft",
                description=body.objective,
                required=True,
                step_id=reply_step_id,
            ))
            plan["provenance"].update({
                "requested_reply_step_id": reply_step_id,
                "requested_reply_deliverable_id": reply_deliverable_id,
            })
            plan["completion_criteria"].insert(1, {
                "criterion_id": f"draft_saved:{reply_deliverable_id}",
                "kind": "draft_saved",
                "required": True,
                "verifier": "draft_saved",
                "scope": {"workspace_id": workspace_id},
                "deliverable_id": reply_deliverable_id,
            })
    plan["completion_criteria"].append({
        "criterion_id": "employee_result:objective",
        "kind": "employee_result",
        "required": True,
        "verifier": "employee_result",
        "scope": {"workspace_id": workspace_id},
    })
    return {"plan": plan, "employee_id": employee.id, "proposal": proposal,
            "proposal_result": proposal_result, "clarification": clarification,
            "llm": llm, "provider_model": provider_model}


def _raise_reviewed_service_price_unavailable():
    raise HTTPException(
        status_code=422,
        detail={
            "error": "reviewed_service_price_unavailable",
            "message": (
                "No verified reviewed service price is available for the "
                "accepted quote line. No worksheet or reply draft was created. "
                "Use an approved price or the ordinary quote path."
            ),
        },
    )


def _reviewed_service_price_for_launch(
    db, *, agent_id, workspace_id, tenant_id, task_context, quote_line, now
):
    """Resolve the one accepted quote line through the reviewed-price core.

    The scope arguments are launch-authenticated only: workspace and tenant
    come from the authenticated principal, and agent is the launch agent
    already checked in that scope. The validated accepted quote line and
    task context are passed without model text. ``now`` is the same UTC
    ISO-8601 instant used for the teaching snapshot.

    The core returns ``None`` (no verified price) or exactly
    ``{"line_item": Mapping, "receipt": Mapping}``. ``line_item`` is the
    quote-valid verified line for that item; ``receipt`` is the durable,
    JSON-serializable evidence for the approved price and is stored on the
    plan provenance. A malformed return is refused like ``None``: the route
    never derives either member from prose or invents a worksheet.
    """
    from core.reviewed_service_price import resolve_reviewed_service_price

    resolved = resolve_reviewed_service_price(
        db,
        agent_id=agent_id,
        workspace_id=workspace_id,
        tenant_id=tenant_id,
        task_context=task_context,
        quote_line=quote_line,
        now=now,
    )
    if resolved is None:
        _raise_reviewed_service_price_unavailable()
    if (not isinstance(resolved, Mapping)
            or not isinstance(resolved.get("line_item"), Mapping)
            or not isinstance(resolved.get("receipt"), Mapping)):
        _raise_reviewed_service_price_unavailable()
    if (str(resolved["line_item"].get("item_id") or "")
            != str(quote_line.get("item_id") or "")):
        _raise_reviewed_service_price_unavailable()
    return {
        "line_item": dict(resolved["line_item"]),
        "receipt": dict(resolved["receipt"]),
    }


def _raise_reviewed_service_price_terms(message):
    raise HTTPException(
        status_code=422,
        detail={
            "error": "reviewed_service_price_terms_invalid",
            "message": message,
        },
    )


def _reviewed_service_price_terms(teaching, *, context, quote_currency, now):
    """Resolve accepted currency, freight and tax terms for the quote."""
    from decimal import Decimal, InvalidOperation
    from core.employee_money_terms import (
        ROLE_CURRENCY, ROLE_FREIGHT_AMOUNT, ROLE_TAX_AMOUNT,
        ROLE_TAX_EXEMPTION, ROLE_TAX_RATE, TermContractError,
        applicable_gross_margin_key, resolve_accepted_term, role_for_record,
    )

    def fail(message):
        _raise_reviewed_service_price_terms(message)

    def single(role, label):
        terms = by_role.get(role) or []
        if not terms:
            fail(f"reviewed service price requires an accepted {label} term")
        return terms

    source = teaching if isinstance(teaching, Mapping) else {}
    terms = source.get("terms")
    if not isinstance(terms, Mapping):
        terms = source
    try:
        if applicable_gross_margin_key({"terms": terms}):
            fail("reviewed service price cannot bypass an approved gross margin")
    except TermContractError as exc:
        fail(str(exc))
    assignment = dict(context or {})
    assignment.setdefault("teaching_snapshot", teaching)
    assignment.setdefault("facts", [])
    facts = list(assignment.get("facts") or [])
    now = datetime.fromisoformat(now)
    by_role = {}
    roles = {
        ROLE_CURRENCY, ROLE_FREIGHT_AMOUNT, ROLE_TAX_AMOUNT,
        ROLE_TAX_EXEMPTION, ROLE_TAX_RATE,
    }
    tax_selectors = set()
    for term_id, raw in terms.items():
        record = dict(raw) if isinstance(raw, Mapping) else {}
        try:
            role = role_for_record(record, str(term_id))
            if role not in roles:
                continue
            if term_id == "tax_basis" and record.get("value", raw) in ("rate", "amount"):
                # Plain requester selectors corroborate a resolved tax term.
                # Structured records must establish real authority.
                if record:
                    fail("reviewed service price requires a resolved tax term")
                tax_selectors.add(raw)
                continue
            term = resolve_accepted_term(
                term_id, teaching=teaching, facts=facts,
                assignment=assignment, now=now)
        except TermContractError as exc:
            fail(f"reviewed service price term {term_id!r}: {exc}")
        if term.get("role") != role:
            fail(f"reviewed service price term {term_id!r} changed role")
        by_role.setdefault(role, []).append(term)

    def values(terms, label):
        numbers = []
        for term in terms:
            try:
                value = Decimal(str(term.get("value")))
            except (InvalidOperation, ValueError):
                fail(f"reviewed service price {label} "
                     f"{term.get('term_id')!r} is not numeric")
            if not value.is_finite() or value < 0:
                fail(f"reviewed service price {label} "
                     f"{term.get('term_id')!r} must be finite and non-negative")
            numbers.append(value)
        return numbers

    currency_terms = single(ROLE_CURRENCY, "currency")
    currencies = []
    for term in currency_terms:
        value = str(term.get("value") or "").strip().upper()
        if len(value) != 3 or not value.isascii() or not value.isalpha():
            fail(f"reviewed service price currency term "
                 f"{term.get('term_id')!r} is malformed: {term.get('value')!r}")
        currencies.append(value)
    if len(set(currencies)) != 1:
        fail(f"reviewed service price currency terms conflict: "
             f"{sorted(set(currencies))!r}")
    currency = currencies[0]
    if quote_currency not in (None, ""):
        requested_currency = str(quote_currency).strip().upper()
        if requested_currency != currency:
            fail(f"reviewed service price currency {requested_currency!r} "
                 f"conflicts with the accepted currency {currency!r}")
    for role, terms in by_role.items():
        if role == ROLE_CURRENCY:
            continue
        for term in terms:
            value = term.get("currency")
            if value not in (None, "") and (
                    str(value).strip().upper() != currency):
                fail(f"reviewed service price {role} term "
                     f"{term.get('term_id')!r} currency {value!r} "
                     f"conflicts with accepted currency {currency!r}")

    freight_terms = single(ROLE_FREIGHT_AMOUNT, "freight")
    freight_values = values(freight_terms, "freight")
    if len(set(freight_values)) != 1:
        fail("reviewed service price freight terms conflict")

    rate_terms = by_role.get(ROLE_TAX_RATE) or []
    amount_terms = by_role.get(ROLE_TAX_AMOUNT) or []
    modes, exemptions = tax_selectors, []
    for term in by_role.get(ROLE_TAX_EXEMPTION) or []:
        value = term.get("value")
        selector = (
            "none" if value is True else
            value.strip().lower() if isinstance(value, str) else None)
        if selector in ("none", "exempt", "exemption"):
            modes.add("none")
            exemptions.append(term)
        else:
            fail(f"reviewed service price tax term "
                 f"{term.get('term_id')!r} has unsupported value {value!r}")
    if rate_terms:
        modes.add("rate")
    if amount_terms:
        modes.add("amount")
    if not modes:
        fail("reviewed service price requires accepted tax terms")
    if len(modes) != 1:
        fail(f"reviewed service price tax terms conflict: {sorted(modes)!r}")
    mode = next(iter(modes))
    if mode == "none":
        if not exemptions:
            fail("reviewed service price tax basis none requires an "
                 "accepted exemption term")
        tax_term = exemptions[0]
        tax_input = {"basis": "none"}
    else:
        tax_terms = rate_terms if mode == "rate" else amount_terms
        if not tax_terms:
            fail(f"reviewed service price tax basis {mode} requires an "
                 f"accepted tax {mode} term")
        tax_values = values(tax_terms, f"tax {mode}")
        if len(set(tax_values)) != 1:
            fail(f"reviewed service price tax {mode} terms conflict")
        tax_term = tax_terms[0]
        tax_input = {
            "basis": mode,
            mode: tax_term.get("value"),
            "authority_ref": tax_term.get("term_id"),
        }

    term_receipt = {
        "currency": dict(currency_terms[0]),
        "freight": dict(freight_terms[0]),
        "tax": dict(tax_term),
    }
    for key, receipt_key in (
        ("revision", "teaching_revision"),
        ("fingerprint", "teaching_fingerprint"),
        ("terms_digest", "terms_digest"),
    ):
        value = source.get(key)
        if value not in (None, ""):
            term_receipt[receipt_key] = value
    return {
        "currency": currency,
        "freight": freight_terms[0].get("value"),
        "tax": tax_input,
    }, term_receipt


def _employee_clarification_question(clarification):
    """Same obligation before admission and on ordinary continuation."""
    concept = clarification.get("concept")
    source_access = concept == "source_access"
    public_search_terms = concept == "public_search_terms"
    if public_search_terms:
        kind = "external_research"
        inputs = {"initial_obligation": "public_search_terms"}
        question = (
            "Provide public-only search terms for finding a public reference. "
            "Do not include private facts; this request does not authorize a "
            "provider call."
        )
    elif source_access:
        kind = "missing_evidence"
        inputs = {"initial_obligation": "authorized_source"}
        question = clarification.get("question")
    else:
        kind = "business_decision"
        inputs = None
        question = clarification.get("question")
    return {
        "kind": kind,
        "inputs": inputs,
        "question": question,
        "concept": concept or None,
        "reason": clarification.get("unblocks") or None,
        "next_action": ("Enter public search terms." if public_search_terms
                        else "Confirm the missing business fact."),
        "next_retrieval": clarification.get("unblocks") or None,
    }


async def _complete_requested_text_output(executor, run_id):
    """Render one requested local document from pure verified textual evidence.

    This is a bounded deterministic fallback only after all ordinary model
    adaptation has finished. It never touches commercial calculation,
    reconciliation, dataset, invoice, formula or outbound branches, and it
    refuses whenever any obligation is open. The compiler binds the stored
    citation and exact accepted text; this route only adopts its local patch.
    """
    try:
        record = executor.lifecycle.get_task(run_id) or {}
        assignment = record.get("assignment") or {}
        provenance = assignment.get("provenance") or {}
        kind = str(provenance.get("requested_output") or "").strip().lower()
        if kind not in ("document", "presentation", "document_reply"):
            return None
        if str(assignment.get("status") or "").lower() in (
                "failed", "cancelled"):
            return None
        path = str(provenance.get("requested_output_path") or "").strip()
        deliverable_id = str(
            provenance.get("requested_output_deliverable_id") or "").strip()
        if not path or not deliverable_id:
            return None
        if "present" not in {
            str(action) for action in assignment.get("authorized_actions") or []
        }:
            return None
        steps = [
            step for step in assignment.get("steps") or []
            if isinstance(step, Mapping)
        ]
        if any(
            str(step.get("adapter") or "") in (
                "artifact.document", "artifact.presentation")
            and (step.get("status") or "") in (
                "applied", "pending", "running", "waiting", "awaiting_approval")
            and str((step.get("inputs") or {}).get("deliverable_id") or "")
            == deliverable_id
            for step in steps
        ):
            return None
        non_text_adapters = {
            "dataset.read", "quote.calculate", "quote.lines_from_rows",
            "invoice.reconcile", "formula.calculate", "invoice.send_reminder",
            "invoice.wait_for_reply", "assignment.controlled_outbox",
        }
        if any(
            str(step.get("adapter") or "") in non_text_adapters
            or str(step.get("operation_type") or "") in (
                "calculate", "outbound")
            or str(step.get("effect") or "") == "external"
            for step in steps
        ):
            return None
        from core.task_lifecycle import open_unresolved_questions

        obligations = open_unresolved_questions(record)
        if obligations:
            return None
        if any(
            str(step.get("adapter") or "") == "assignment.wait"
            and str(step.get("status") or "") == "waiting"
            for step in steps
        ):
            return None
        context = context_from_record(record, action_views=[])
        context["open_obligations"] = list(obligations)
        from core.employee_work_compiler import (
            WorkRequestCompileError,
            compile_requested_text_document_patch,
        )

        try:
            patch = compile_requested_text_document_patch(
                assignment, context=context)
        except WorkRequestCompileError:
            return None
        from core.employee_patch import apply_plan_patch

        adopted = apply_plan_patch(
            executor.lifecycle, run_id, patch,
            rationale=(
                "render requested local document from verified accepted "
                "textual evidence"))
        if adopted.get("status") not in ("applied", "already_applied"):
            return None
        execution = await executor.execute(run_id, max_steps=12)
        return {
            "source": "deterministic",
            "decision": "text_document",
            "adoption_status": adopted.get("status"),
            "execution_status": (
                (execution.get("assignment") or {}).get("status")),
        }
    except Exception as exc:  # noqa: BLE001 - deterministic fallback is inert
        logger.warning(
            "assignment %s: requested text document fallback did not apply: %s",
            run_id, exc)
        return None


async def _finish_employee_objective(executor, record, prepared):
    plan, proposal = prepared["plan"], prepared["proposal"]
    proposal_result, clarification = prepared["proposal_result"], prepared["clarification"]
    llm, provider_model = prepared["llm"], prepared["provider_model"]
    if isinstance(provider_model, list):
        provider_model = tuple(provider_model)
    run_id = record["run_id"]
    _record_employee_routing(
        executor, run_id, proposal_result.get("routing"),
        stage="employee_proposal",
        attempt_id=proposal_result.get("attempt_id"))
    if clarification:
        await _record_information_wait(
            executor, run_id,
            [_employee_clarification_question(clarification)],
        )
    status = await executor.execute(run_id, max_steps=12)
    adaptive_rounds = []
    if llm is not None:
        deadline_seconds = float(os.getenv(
            "ATOM_EMPLOYEE_ADVANCE_DEADLINE_SECONDS", "240"))
        adaptive_rounds = await _advance_employee_work(
            executor, run_id, llm, provider_model=provider_model,
            deadline_seconds=deadline_seconds, max_rounds=4)
        # The follow-up calls the executor again; the response must reflect
        # the resulting steps/status, not the pre-adaptation snapshot.
        status = executor.status(run_id)
        # If no round already evaluated an explicit business outcome, the
        # initial model proposal owns this job's result. A deterministic
        # fallback is skipped by the recorder, never credited as model work.
        if not any(
                isinstance(item, Mapping)
                and isinstance(item.get("evaluation"), Mapping)
                and item["evaluation"].get("recorded")
                for item in adaptive_rounds):
            await _record_round_business_outcome(
                executor, run_id, proposal_result,
                stage="employee_proposal", assignment=plan,
                extra_features={
                    "attempt_id": proposal_result.get("attempt_id"),
                })
    text_output_round = await _complete_requested_text_output(executor, run_id)
    if text_output_round:
        adaptive_rounds = [*adaptive_rounds, text_output_round]
        status = executor.status(run_id)
    if not adaptive_rounds and not text_output_round:
        if _configuration_pause(
                executor, run_id, routing=proposal_result.get("routing")):
            status = executor.status(run_id)
    return _employee_objective_response(executor, run_id, prepared,
        status=status, adaptive_rounds=adaptive_rounds)


def _employee_objective_response(executor, run_id, prepared, *, status=None, adaptive_rounds=None):
    plan, proposal = prepared["plan"], prepared["proposal"]
    proposal_result = prepared["proposal_result"]
    if status is None:
        status = executor.status(run_id)
    if adaptive_rounds is None:
        adaptive_rounds = []
    current = executor.lifecycle.get_task(run_id) or {}
    from core.task_lifecycle import open_unresolved_questions
    employee_routing = _latest_employee_routing(executor, run_id)
    job = employee_job_view(
        current.get("assignment") or {},
        record=current,
        open_obligations=open_unresolved_questions(current),
        routing=employee_routing,
    )
    return {
        "run_id": run_id,
        "assignment": status,
        "employee_job": job,
        "proposal": proposal,
        "proposal_source": proposal_result.get("source"),
        "technical_fallback": proposal_result.get(
            "technical_fallback", False),
        "proposal_errors": proposal_result.get("errors") or [],
        "employee_routing": employee_routing,
        "adaptive_rounds": adaptive_rounds,
        "plan_revision": plan.get("plan_revision"),
        "teaching_revision": (
            plan.get("teaching_snapshot") or {}).get("revision"),
    }


@router.get("")
async def list_assignments(
    include_terminal: bool = False,
    current_user: User = Depends(get_current_user),
) -> List[Dict[str, Any]]:
    from datetime import datetime, timezone

    svc = GoalRunService(
        workspace_id=current_user.workspace_id or "default",
        tenant_id=current_user.tenant_id or "default",
    )
    from core.assignment_executor import (
        legacy_failed_single_registered_read_operation_id,
    )

    rows = svc.list_runs(
        include_terminal=include_terminal, limit=100)
    results = []
    current_user_id = getattr(current_user, "id", None)
    workspace_id = current_user.workspace_id or "default"
    tenant_id = current_user.tenant_id or "default"
    lifecycle = TaskLifecycle(svc)
    for run in rows:
        record = lifecycle.get_task(run.get("id"))
        if record is None or record.get("assignment") is None:
            continue
        assignment = record["assignment"]
        provenance = assignment.get("provenance") or {}
        steps = assignment.get("steps") or []
        required = [step for step in steps if step.get("required", True)]
        legacy_failed = (
            legacy_failed_single_registered_read_operation_id(
                record, assignment) is not None)
        assignment_state = (
            "failed" if legacy_failed else assignment.get("status"))
        current_action = None if legacy_failed else next((
            step.get("title")
            for step in steps
            if step.get("status") in (
                "running", "waiting", "awaiting_approval")), None)
        owned = bool(
            current_user_id
            and run.get("tenant_id") == tenant_id
            and run.get("workspace_id") == workspace_id
            and run.get("created_by") == current_user_id
        )
        created_at = None
        raw_created_at = run.get("created_at")
        if raw_created_at is not None:
            try:
                parsed_created_at = datetime.fromisoformat(raw_created_at)
                if parsed_created_at.tzinfo is None:
                    parsed_created_at = parsed_created_at.replace(
                        tzinfo=timezone.utc)
                created_at = parsed_created_at.astimezone(
                    timezone.utc).isoformat()
            except (TypeError, ValueError):
                created_at = None
        item = {
            "run_id": run.get("id"),
            "created_at": created_at,
            "status": run.get("status"),
            "assignment": {
                "assignment_id": assignment.get("assignment_id"),
                "objective": assignment.get("objective"),
                "state": assignment_state,
                "plan_revision": assignment.get("plan_revision"),
                "current_action": current_action,
                "progress": {
                    "completed_steps": sum(
                        1 for step in required
                        if step.get("status") in ("applied", "skipped")),
                    "required_steps": len(required),
                    "waiting_steps": sum(
                        1 for step in steps
                        if step.get("status") in (
                            "waiting", "awaiting_approval")),
                },
            },
        }
        if owned and _can_link_correction(record):
            item["can_link_correction"] = True
        persisted_corrects_run_id = provenance.get("corrects_run_id")
        if isinstance(persisted_corrects_run_id, str):
            persisted_corrects_run_id = persisted_corrects_run_id.strip()
        else:
            persisted_corrects_run_id = None
        if (
            owned
            and persisted_corrects_run_id
            and len(persisted_corrects_run_id) <= 128
            and provenance.get("requester_id") in (None, current_user_id)
        ):
            item["corrects_run_id"] = persisted_corrects_run_id
        results.append(item)
    return results


_WORKBOOK_SOURCE_EXTENSIONS = (".xlsx", ".xls", ".xlsm", ".csv")
_STALE_DOCUMENT_STATUSES = ("removed", "superseded", "outdated", "stale")
_EXPLICIT_SOURCE_ID_MAX_COUNT = 32
_EXPLICIT_SOURCE_ID_MAX_LENGTH = 128
_EXPLICIT_SOURCE_MAX_MATCHES = 100


def _assignment_source_row(
    entry: Mapping[str, Any], workspace_id: str,
) -> Optional[Dict[str, Any]]:
    """Existing path-free projection of one catalog entry for the picker."""
    from core.assignment_resources import _parquet_schema
    from core.quote_rows import is_quote_price_candidate

    if str(entry.get("workspace_id") or "") not in ("", workspace_id):
        return None
    parquet_path = str(entry.get("parquet_path") or "")
    numeric_columns: List[str] = []
    actual_columns: List[str] = []
    if parquet_path and Path(parquet_path).is_file():
        actual_columns, numeric_columns = _parquet_schema(Path(parquet_path))
    source_columns = list(entry.get("columns") or [])
    candidate_columns = actual_columns or source_columns
    quote_price_columns = [
        column
        for column in candidate_columns
        if is_quote_price_candidate(column, candidate_columns)
    ]
    file_name = str(entry.get("file_name") or "")
    kind = "workbook" if file_name.lower().endswith(
        _WORKBOOK_SOURCE_EXTENSIONS) else "document"
    row = {
        "dataset_name": entry.get("dataset_name"),
        "sheet": entry.get("entity_name"),
        "file_name": file_name,
        "source": entry.get("source"),
        "external_id": entry.get("external_id"),
        "source_version": entry.get("content_hash"),
        "kind": kind,
        "columns": source_columns,
        "numeric_columns": numeric_columns,
        "quote_price_columns": quote_price_columns,
        "row_count": int(entry.get("row_count") or 0),
        "coverage": entry.get("coverage") or {},
        "ingested_at": entry.get("ingested_at"),
    }
    source_document_id = entry.get("source_document_id")
    if (
        kind == "workbook"
        and str(entry.get("source") or "").strip().lower() == "upload"
        and source_document_id is not None
        and str(source_document_id).strip()
    ):
        row["source_document_id"] = source_document_id
    return row


def _assignment_document_row(row: Any) -> Dict[str, Any]:
    """Existing path-free projection of one authorized IngestedDocument."""
    freshness = str(row.freshness_status or "fresh").lower()
    return {
        "document_id": row.id,
        "dataset_name": None,
        "sheet": None,
        "file_name": row.file_name,
        "source": row.integration_id or "upload",
        "external_id": row.external_id,
        "source_version": row.source_content_hash or row.external_id,
        "kind": "document",
        "columns": [],
        "numeric_columns": [],
        "row_count": 0,
        "coverage": {"known": True, "freshness": freshness},
        "ingested_at": row.ingested_at.isoformat()
        if row.ingested_at else None,
    }


def _is_upload_workbook_document(row: Any) -> bool:
    """True for an uploaded workbook whose tabs must resolve as sheets."""
    source = str(row.integration_id or "upload").strip().lower()
    file_name = str(row.file_name or "").lower()
    return source in {"upload", "manual_upload"} and file_name.endswith(
        _WORKBOOK_SOURCE_EXTENSIONS)


@router.get("/sources")
async def list_assignment_sources(
    query: str = "",
    limit: int = 50,
    document_id: Optional[List[str]] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Authorized catalog sources the ordinary assignment form can name.

    The assignment proposal never accepts a filesystem path. This projection
    is deliberately smaller than the catalog row: no parquet path, no source
    metadata, and only the workspace's active entries.
    """
    from core.sheet_dataset_service import find_entries_sync

    workspace_id = current_user.workspace_id or "default"
    if document_id is not None:
        if query:
            raise HTTPException(
                status_code=422,
                detail="query and document_id cannot be combined",
            )
        if not 1 <= len(document_id) <= _EXPLICIT_SOURCE_ID_MAX_COUNT:
            raise HTTPException(
                status_code=422,
                detail="document_id must be repeated between 1 and 32 times",
            )
        requested_ids: List[str] = []
        for raw_value in document_id:
            value = str(raw_value or "").strip()
            if (
                not value
                or len(value) > _EXPLICIT_SOURCE_ID_MAX_LENGTH
            ):
                raise HTTPException(
                    status_code=422,
                    detail="document_id must be a nonempty bounded identifier",
                )
            if value not in requested_ids:
                requested_ids.append(value)

        from core.models import DatasetEntry, IngestedDocument
        from core.sheet_dataset_service import (
            _entry_to_dict,
            _filter_live_entries,
        )

        documents = db.query(
            IngestedDocument.id,
            IngestedDocument.file_name,
            IngestedDocument.integration_id,
            IngestedDocument.external_id,
            IngestedDocument.source_content_hash,
            IngestedDocument.freshness_status,
            IngestedDocument.ingested_at,
        ).filter(
            IngestedDocument.id.in_(requested_ids),
            IngestedDocument.workspace_id == workspace_id,
        ).all()
        authorized_documents = {}
        for document in documents:
            freshness = str(
                document.freshness_status or "fresh").strip().lower()
            if freshness in _STALE_DOCUMENT_STATUSES:
                continue
            authorized_documents[str(document.id)] = document

        sheets_by_document: Dict[str, List[Dict[str, Any]]] = {}
        documents_with_sheet_rows: set = set()
        authorized_ids = list(authorized_documents)
        if authorized_ids:
            try:
                # Bound the active tab query before projecting metadata or
                # opening any Parquet artifact.
                active_sheets = db.query(DatasetEntry).filter(
                    DatasetEntry.source == "upload",
                    DatasetEntry.source_document_id.in_(authorized_ids),
                    DatasetEntry.workspace_id == workspace_id,
                    DatasetEntry.status == "active",
                ).limit(_EXPLICIT_SOURCE_MAX_MATCHES + 1).all()
                if len(active_sheets) > _EXPLICIT_SOURCE_MAX_MATCHES:
                    raise HTTPException(
                        status_code=409,
                        detail="too many matching sources; narrow document_id",
                    )
                # Keep inactive lineage visible so a document whose only
                # tabs were retired cannot masquerade as a text document.
                documents_with_sheet_rows = {
                    str(doc_id)
                    for (doc_id,) in db.query(
                        DatasetEntry.source_document_id,
                    ).filter(
                        DatasetEntry.source == "upload",
                        DatasetEntry.source_document_id.in_(authorized_ids),
                        DatasetEntry.workspace_id == workspace_id,
                    ).distinct().all()
                    if doc_id not in (None, "")
                }
                live_sheets = _filter_live_entries(db, active_sheets)
                live_ids = {str(row.id) for row in live_sheets}
                # An active workbook sheet whose lineage cannot be proven is
                # unavailable, not absent: reject instead of silently dropping
                # tabs or falling back to text.
                if any(str(row.id) not in live_ids for row in active_sheets):
                    raise HTTPException(
                        status_code=409,
                        detail="authorized workbook sheets are unavailable",
                    )
                for row in live_sheets:
                    source_document_id = str(row.source_document_id or "")
                    if source_document_id not in authorized_documents:
                        continue
                    sheets_by_document.setdefault(
                        source_document_id, []).append(_entry_to_dict(row))
            except HTTPException:
                raise
            except Exception as exc:  # noqa: BLE001 - fail closed, never fallback
                logger.warning(
                    "assignment sources: workbook sheet lookup unavailable: %s",
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=409,
                    detail="authorized workbook sheets are unavailable",
                ) from exc

        ordered_sheets: Dict[str, List[Dict[str, Any]]] = {}
        for source_document_id, entries in sheets_by_document.items():
            ordered_sheets[source_document_id] = sorted(
                entries,
                key=lambda entry: (
                    str(entry.get("entity_name") or "").casefold(),
                    str(entry.get("id") or ""),
                ),
            )

        projected_rows: List[Dict[str, Any]] = []
        for requested_id in requested_ids:
            document = authorized_documents.get(requested_id)
            if document is None:
                continue
            sheet_entries = ordered_sheets.get(requested_id) or []
            if sheet_entries:
                for entry in sheet_entries:
                    row = _assignment_source_row(entry, workspace_id)
                    if row is None:
                        raise HTTPException(
                            status_code=409,
                            detail="authorized workbook sheets are unavailable",
                        )
                    projected_rows.append(row)
                continue
            if (
                requested_id in documents_with_sheet_rows
                or _is_upload_workbook_document(document)
            ):
                raise HTTPException(
                    status_code=409,
                    detail="authorized workbook sheets are unavailable",
                )
            projected_rows.append(_assignment_document_row(document))
        if len(projected_rows) > _EXPLICIT_SOURCE_MAX_MATCHES:
            raise HTTPException(
                status_code=409,
                detail="too many matching sources; narrow document_id",
            )
        return projected_rows

    bounded_limit = max(1, min(int(limit or 50), 100))
    entries = find_entries_sync(
        query=query,
        workspace_id=workspace_id,
        limit=bounded_limit,
        exhaustive=bool(query),
    )
    rows: List[Dict[str, Any]] = []
    existing_files = {
        str(entry.get("file_name") or "").lower()
        for entry in entries if entry.get("file_name")
    }
    seen_source_versions = {
        (str(entry.get("file_name") or "").lower(),
         str(entry.get("content_hash") or ""))
        for entry in entries if entry.get("file_name")
    }
    for entry in entries:
        row = _assignment_source_row(entry, workspace_id)
        if row is None:
            continue
        rows.append(row)
    # Ordinary uploaded documents are authorized sources too. They are
    # selected by durable document_id, never by a caller-supplied path.
    import itertools

    from core.models import IngestedDocument

    stale_statuses = _STALE_DOCUMENT_STATUSES
    # Project only the metadata needed to build a source row; the catalog may
    # hold much larger document payloads.
    documents_query = db.query(
        IngestedDocument.id,
        IngestedDocument.file_name,
        IngestedDocument.integration_id,
        IngestedDocument.external_id,
        IngestedDocument.source_content_hash,
        IngestedDocument.freshness_status,
        IngestedDocument.ingested_at,
    ).filter(
        IngestedDocument.workspace_id == workspace_id,
    )
    # SQLite's lower() only folds ASCII, so a non-ASCII search is matched in
    # Python to keep Unicode case-insensitive substring behavior intact.
    unicode_search = bool(query) and not query.isascii()
    if query:
        # During search, discard stale rows before applying the bounded limit
        # so stale matches cannot crowd fresh ones out of the result.
        documents_query = documents_query.filter(
            func.lower(func.coalesce(
                IngestedDocument.freshness_status, "fresh")).notin_(
                    stale_statuses),
        )
    if query and not unicode_search:
        escaped_query = (
            query.lower()
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        documents_query = documents_query.filter(
            func.lower(IngestedDocument.file_name).like(
                f"%{escaped_query}%", escape="\\"))
    documents = documents_query.order_by(
        IngestedDocument.ingested_at.desc())
    if unicode_search:
        folded_query = query.lower()
        documents = itertools.islice(
            (
                row for row in documents.yield_per(100)
                if folded_query in str(row.file_name or "").lower()
            ),
            bounded_limit,
        )
    else:
        documents = documents.limit(bounded_limit).all()
    for row in documents:
        freshness = str(row.freshness_status or "fresh").lower()
        if freshness in stale_statuses:
            continue
        if str(row.file_name or "").lower() in existing_files:
            # A workbook upload also materializes a sheet dataset; expose the
            # tabular source once, not the same file as a text document too.
            continue
        source_key = (
            str(row.file_name or "").lower(),
            str(row.source_content_hash or row.external_id or ""))
        if source_key in seen_source_versions:
            # Repeated uploads of the same authorized file/version must not
            # create duplicate source steps or ambiguous evidence roles.
            continue
        seen_source_versions.add(source_key)
        rows.append(_assignment_document_row(row))
    return rows


def _saved_email_draft_response(
    assignment: Dict[str, Any], deliverable_id: str,
) -> Response:
    """Read the applied draft from the current durable assignment snapshot."""
    output = next((
        item for item in assignment.get("deliverables") or []
        if item.get("deliverable_id") == deliverable_id
        and item.get("kind") == "email_draft"
        and item.get("status") == "applied"
    ), None)
    if output is None:
        raise HTTPException(status_code=404, detail="Email draft is unavailable")
    step = next((
        item for item in assignment.get("steps") or []
        if item.get("step_id") == output.get("step_id")
        and item.get("adapter") == "email.draft"
        and item.get("status") == "applied"
    ), {})
    draft = (step.get("result") or {}).get("draft")
    if (not isinstance(draft, dict)
        or draft.get("draft_only") is not True
        or draft.get("send_performed") is not False
        or not output.get("artifact_revision")
        or draft.get("draft_revision") != output["artifact_revision"]
        or canonical_sha256(draft) != output.get("sha256")
        or not isinstance(draft.get("subject"), str)
        or not isinstance(draft.get("body"), str)):
        raise HTTPException(status_code=409, detail="Saved email draft could not be verified")
    inputs = step.get("inputs") or {}
    reply_from_total = inputs.get("reply_from_total") is True
    reply_document_step = inputs.get("reply_document_step")
    filename = "email-draft.txt"
    if (reply_from_total and isinstance(reply_document_step, str)
            and reply_document_step):
        import re
        matches = [
            item for item in assignment.get("deliverables") or []
            if item.get("step_id") == reply_document_step
            and item.get("kind") == "document"
            and item.get("status") == "applied"
        ]
        if len(matches) == 1:
            name = Path(str(matches[0].get("artifact_path") or "")).name
            if re.fullmatch(r"[a-z0-9_-]+-[0-9a-f]{8}\.docx", name):
                filename = f"{Path(name).stem}-reply.txt"
    return Response(
        content=f"Subject: {draft['subject']}\n\n{draft['body']}",
        media_type="text/plain",
        headers={"Cache-Control": "no-store",
                 "Content-Disposition": f'attachment; filename="{filename}"'},
    )


class AssignmentModelReviewRequest(BaseModel):
    """Validate a supervisor's model-review flag or withdrawal decision."""

    model_config = {"extra": "forbid"}

    attempt_id: str = Field(..., min_length=1, max_length=240)
    generation_id: str = Field(..., min_length=1, max_length=240)
    expected_revision: int = Field(..., ge=0, strict=True)
    action: str
    reason: str

    @field_validator("attempt_id", "generation_id")
    @classmethod
    def _validate_identifier(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("action")
    @classmethod
    def _validate_action(cls, value: str) -> str:
        if value not in {"flag", "withdraw"}:
            raise ValueError("action must be flag or withdraw")
        return value

    @field_validator("reason")
    @classmethod
    def _validate_reason(cls, value: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= 300:
            raise ValueError("reason must be between 1 and 300 characters")
        return value


def _model_review_actor(actor, run):
    from core.employee_model_review import _field

    actor_id = _field(actor, "id")
    tenant_id = _field(actor, "tenant_id")
    workspace_id = _field(actor, "workspace_id")
    tenant_missing = tenant_id in (None, "")
    workspace_missing = workspace_id in (None, "")

    if not tenant_missing and not workspace_missing:
        return actor

    if (
        tenant_missing
        and workspace_missing
        and isinstance(actor_id, str)
        and actor_id.strip()
        and actor_id == run.get("created_by")
        and run.get("tenant_id") == "default"
        and run.get("workspace_id") == "default"
    ):
        return {
            "id": actor_id,
            "tenant_id": "default",
            "workspace_id": "default",
        }

    raise ValueError("unlinked actor")


def _assignment_model_review(
    db, current_user, run_id, attempt_id, generation_id, **kwargs
):
    from core.audit_access import AuditAccessDenied, authoritative_actor
    from core.employee_model_review import review_model

    try:
        actor = authoritative_actor(db, current_user)
    except AuditAccessDenied as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None
    if not user_meets_role(actor, UserRole.TEAM_LEAD):
        raise HTTPException(
            status_code=403,
            detail="Only a supervisor may review model decisions.",
        )
    run = _scoped_run(run_id, actor)
    executor = _executor(run)
    decisions = _model_review(_employee_route_decisions(executor, run_id))
    try:
        review_actor = _model_review_actor(actor, run)
        return review_model(
            db, review_actor, run_id, decisions, attempt_id, generation_id, **kwargs
        )
    except ValueError:
        raise HTTPException(
            status_code=409,
            detail="Model review is stale or unlinked.",
            headers={"Cache-Control": "no-store"},
        ) from None


@router.get("/{run_id}/model-review")
async def get_model_review(
    run_id: str,
    response: Response,
    attempt_id: str = Query(..., min_length=1, max_length=240),
    generation_id: str = Query(..., min_length=1, max_length=240),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Return model-review history for one reported attempt generation."""
    response.headers["Cache-Control"] = "no-store"
    if not attempt_id.strip() or not generation_id.strip():
        raise HTTPException(
            status_code=422,
            detail="attempt_id and generation_id must not be blank.",
        )
    return _assignment_model_review(
        db, current_user, run_id, attempt_id, generation_id
    )


@router.post("/{run_id}/model-review")
async def update_model_review(
    run_id: str,
    body: AssignmentModelReviewRequest,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Flag or withdraw a model response with optimistic revision checking."""
    response.headers["Cache-Control"] = "no-store"
    return _assignment_model_review(
        db,
        current_user,
        run_id,
        body.attempt_id,
        body.generation_id,
        action=body.action,
        reason=body.reason,
        expected_revision=body.expected_revision,
    )


@router.get("/{run_id}")
async def assignment_status(
    run_id: str,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    status = executor.status(run_id)
    record = executor.lifecycle.get_task(run_id) or {}
    provenance = (record.get("assignment") or {}).get("provenance") or {}
    persisted_corrects_run_id = provenance.get("corrects_run_id")
    decisions = _employee_route_decisions(executor, run_id)
    employee_routing = _latest_employee_routing(executor, run_id, decisions)
    can_review = user_meets_role(current_user, UserRole.TEAM_LEAD)
    status["can_review_formula"] = can_review
    run_workspace_id = str(run.get("workspace_id") or "").strip()
    run_tenant_id = str(run.get("tenant_id") or "").strip()
    research_scope = _research_effective_scope(current_user)
    status["can_research_questions"] = bool(
        can_review
        and research_scope is not None
        and run_workspace_id
        and run_tenant_id
        and run_tenant_id == research_scope[0]
        and run_workspace_id == research_scope[1]
    )
    status["task_version"] = record.get("task_version")
    status["can_assign_question_recipient"] = run.get("created_by") == current_user.id
    status["can_download_email_drafts"] = run.get("created_by") == current_user.id
    status["model_planning_enabled"] = _answer_model_enabled(record.get("assignment") or {})
    if (
        persisted_corrects_run_id
        and current_user.id
        and run.get("created_by") == current_user.id
        and provenance.get("requester_id") in (None, current_user.id)
    ):
        status["corrects_run_id"] = persisted_corrects_run_id
    status["employee_routing"] = employee_routing
    if can_review:
        status["model_review"] = _model_review(decisions)
    status["employee_job"] = employee_job_view(
        record.get("assignment") or {},
        record=record,
        open_obligations=status.get("open_gaps") or [],
        routing=employee_routing,
    )
    return status


class _VerifiedDeliverableResponse(FileResponse):
    def __init__(
        self, directory: TemporaryDirectory, *, media_type: str, filename: str, digest: str,
    ):
        self.directory = directory
        super().__init__(
            Path(directory.name) / "snapshot",
            media_type=media_type, filename=filename,
            headers={"Cache-Control": "no-store", "ETag": f'"{digest}"'},
        )

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.directory.cleanup()


def _snapshot_verified_deliverable(path: Path, expected: str) -> TemporaryDirectory:
    """Verify a private snapshot before the response can send any bytes."""
    directory = TemporaryDirectory(prefix="assignment-download-")
    try:
        digest = hashlib.sha256()
        with path.open("rb") as source, (Path(directory.name) / "snapshot").open("wb") as snapshot:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
                snapshot.write(chunk)
        if digest.hexdigest() != expected:
            raise HTTPException(status_code=409, detail="Artifact changed since verification")
        return directory
    except BaseException:
        directory.cleanup()
        raise


@router.get("/{run_id}/deliverables/{deliverable_id}/download")
async def download_assignment_deliverable(
    run_id: str,
    deliverable_id: str,
    current_user: User = Depends(get_current_user),
):
    """Download an artifact this run owns, without exposing a local path."""
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    detail = executor.status(run_id)
    assignment = detail.get("assignment") or {}
    deliverable = next((
        item for item in assignment.get("deliverables") or []
        if str(item.get("deliverable_id") or "") == deliverable_id), None)
    if deliverable is None:
        raise HTTPException(status_code=404, detail="Deliverable not found")
    is_email_draft = deliverable.get("kind") == "email_draft"
    if is_email_draft and run.get("created_by") != current_user.id:
        raise HTTPException(status_code=404, detail="Deliverable not found")
    if deliverable.get("status") == "outdated":
        raise HTTPException(
            status_code=409,
            detail=(
                "Deliverable is outdated after a source revision; wait for "
                "reassessment to complete and download it again"
            ),
        )
    if is_email_draft:
        return _saved_email_draft_response(
            executor.lifecycle.get_assignment(run_id) or {}, deliverable_id,
        )
    raw_path = str(deliverable.get("artifact_path") or "").strip()
    if not raw_path:
        raise HTTPException(status_code=404, detail="Deliverable has no artifact")
    root = resolve_local_path(os.getenv("ATOM_ASSIGNMENT_OUTPUT_DIR")
                or os.getenv("ATOM_OFFICE_DIR")
                or "data/office/assignments")
    path = resolve_local_path(raw_path)
    if path != root and root not in path.parents:
        raise HTTPException(
            status_code=403,
            detail="Artifact is outside the assignment output store",
        )
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Artifact file is missing")
    media = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    expected = deliverable.get("sha256")
    if expected:
        try:
            snapshot = await run_in_threadpool(_snapshot_verified_deliverable, path, expected)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Artifact file is missing") from exc
        return _VerifiedDeliverableResponse(
            snapshot, media_type=media, filename=path.name, digest=expected,
        )
    return FileResponse(
        str(path), media_type=media, filename=path.name,
        headers={"Cache-Control": "no-store"},
    )


@router.post("/{run_id}/budget")
async def extend_assignment_budget(
    run_id: str,
    body: AssignmentBudgetExtension,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Increase a live assignment's bounded step/wall budget.

    The executor's own failure message tells the owner to increase the budget
    or resolve the work explicitly. This route is that owner action: it never
    restarts the job, grants authority or changes the objective. Existing
    limits can only be raised, never lowered, and the audit fields identify
    the owner and reason on the durable assignment.
    """
    if body.max_wall_seconds is None and body.max_steps is None:
        raise HTTPException(
            status_code=422,
            detail="max_wall_seconds or max_steps is required")
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)

    def compute(record, assignment):
        budget = dict(assignment.get("budget") or {})
        if body.max_wall_seconds is not None:
            budget["max_wall_seconds"] = max(
                float(budget.get("max_wall_seconds") or 0.0),
                min(float(body.max_wall_seconds), 86400.0),
            )
        if body.max_steps is not None:
            budget["max_steps"] = max(
                int(budget.get("max_steps") or 0),
                min(int(body.max_steps), 200),
            )
        budget["budget_extended_by"] = current_user.id
        budget["budget_extended_at"] = datetime.now(
            timezone.utc).isoformat()
        budget["budget_extension_reason"] = str(
            body.reason or "owner extended the assignment budget")[:300]
        assignment["budget"] = budget
        return assignment, {"budget": budget}

    try:
        result = executor.lifecycle.mutate_assignment(
            run_id, compute,
            rationale="owner extended the assignment budget")
    except Exception as exc:  # noqa: BLE001 — durable state remains
        raise HTTPException(status_code=409, detail=str(exc))
    return {
        "assignment": executor.status(run_id),
        "budget": result["budget"],
    }


@router.post("/{run_id}/disposition/{step_id}")
async def disposition_assignment_step(
    run_id: str,
    step_id: str,
    body: AssignmentReadDisposition,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Record a local reviewer disposition for one failed registered read.

    The decision is bound to the current failed operation and the
    authenticated reviewer. It is audit metadata only: no connector is
    called, no step is retried or resumed, and no authority is granted.
    """
    from core.audit_access import AuditAccessDenied, authoritative_actor

    try:
        actor = authoritative_actor(db, current_user)
    except AuditAccessDenied as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None
    if not user_meets_role(actor, UserRole.TEAM_LEAD):
        raise HTTPException(status_code=403, detail="Only a supervisor may record a read disposition.")
    run = _scoped_run(run_id, actor)
    if str(run.get("status") or "").strip().casefold() == "cancelled":
        raise HTTPException(
            status_code=409,
            detail="The assignment is cancelled; a reviewer disposition "
                   "cannot change it")
    reviewer_id = str(getattr(actor, "id", "") or "").strip()
    if not reviewer_id:
        raise HTTPException(
            status_code=403, detail="Authenticated reviewer required")
    executor = _executor(run)
    try:
        result = executor.disposition_step(
            run_id, step_id,
            expected_operation_id=body.expected_operation_id,
            disposition=body.disposition,
            note=body.note,
            reviewer_id=reviewer_id)
    except Exception as exc:  # noqa: BLE001 - durable state remains unchanged
        raise HTTPException(status_code=409, detail=str(exc))
    projection = executor.status(run_id)
    return {
        **projection,
        "status": result.get("status"),
        "replayed": bool(result.get("replayed")),
        "step_id": result.get("step_id"),
        "operation_id": result.get("operation_id"),
        "disposition": result.get("disposition"),
    }


record_assignment_read_disposition = disposition_assignment_step


@router.post("/{run_id}/retry/{step_id}")
async def retry_assignment_step(
    run_id: str,
    step_id: str,
    body: AssignmentRetry,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Retry one failed step as a new attempt, then resume the same run.

    Used when a failure cause (for example an exhausted wall budget during a
    legitimate durable wait) has been repaired. The step's attempt counter and
    the operation history keep the failed attempt visible.
    """
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    try:
        executor.retry_step(
            run_id, step_id, reason=body.reason,
            expected_operation_id=body.expected_operation_id,
            correction_note=body.correction_note,
            reviewer_id=current_user.id)
    except Exception as exc:  # noqa: BLE001 — durable state remains
        raise HTTPException(status_code=409, detail=str(exc))
    return await executor.resume(run_id)


@router.post("/{run_id}/resume")
async def resume_assignment(
    run_id: str,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    try:
        return await executor.resume(run_id)
    except Exception as exc:  # noqa: BLE001 — durable state remains
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/{run_id}/advance")
async def advance_assignment(
    run_id: str,
    body: EmployeeAdvance,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Continue from applied evidence to model-chosen supported work.

    The initial objective call owns evidence discovery. This endpoint hands
    the accepted observations to the same adaptation consumer, adopts one
    typed work request (or persists one targeted clarification), and advances
    the existing executor. No caller-supplied plan, rows or step mechanics are
    accepted here.
    """
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    llm = _employee_llm(current_user, db) if body.use_model else None
    try:
        await executor.execute(run_id, max_steps=12)
        rounds = await _advance_employee_work(
            executor, run_id, llm,
            max_rounds=max(0, min(int(body.max_adaptations), 3)),
            deadline_seconds=max(0.0, float(body.deadline_seconds)),
            provider_model=_employee_provider_model(),
            force_wait_review=True)
        text_output_round = await _complete_requested_text_output(
            executor, run_id)
        if text_output_round:
            rounds = [*rounds, text_output_round]
        return {
            "run_id": run_id,
            "assignment": executor.status(run_id),
            "rounds": rounds,
        }
    except Exception as exc:  # noqa: BLE001 — durable state remains
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{run_id}/sources")
async def add_assignment_source(
    run_id: str,
    body: EmployeeSourceAdd,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Add one authorized source after a targeted evidence question.

    The source is resolved through the same connected/internal binding as the
    objective start, read by the normal adapter, and then the existing
    adaptive consumer decides whether the new evidence supports business work.
    No rows, expected values or step mechanics are supplied by the caller.
    """
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    record = executor.lifecycle.get_task(run_id) or {}
    assignment = record.get("assignment") or {}
    if (str(assignment.get("status") or "") == "cancelled"
            or str((record.get("task_revision") or {}).get("authorization") or "") == "cancelled"):
        raise HTTPException(status_code=409, detail="A cancelled assignment cannot accept a source answer")
    allow_internal = os.getenv(
        "ATOM_ASSIGNMENT_ALLOW_INTERNAL_PATHS") == "1"
    try:
        resolved = resolve_assignment_source(
            db, current_user, dict(body.source or {}),
            allow_internal=allow_internal)
    except AssignmentResourceError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"error": exc.code, "message": str(exc)}) from exc
    was_completed = str(assignment.get("status") or "") == "completed"
    # A real change is a different version of the business source this job
    # already depended on: either the same resource id, or the same named
    # file uploaded as a new document version. Adding an unrelated authorized
    # source is not a change and must not make the employee repeat accepted
    # business work.
    resolved_version = str(resolved.get("source_version") or "")
    same_resource_previous_version = False
    prior_source_step = None
    for existing_step in assignment.get("steps") or []:
        inputs = (existing_step.get("inputs")
                  if isinstance(existing_step.get("inputs"), dict) else {})
        binding = inputs.get("resource_binding")
        if not isinstance(binding, dict):
            continue
        previous_version = str(binding.get("source_version") or "")
        if previous_version and previous_version == resolved_version:
            continue
        if _same_business_source(binding, resolved):
            same_resource_previous_version = True
            if previous_version and previous_version != resolved_version:
                prior_source_step = existing_step
            break
    # A duplicate source addition must not add another read step or cause
    # duplicate arithmetic/effects later. Same resource identity/version is
    # already present: skip the write, but keep the continuation path below
    # available so a delivery that was accepted before an interruption can
    # still finish the same task instead of stranding it.
    existing = None
    for step in assignment.get("steps") or []:
        binding = ((step.get("inputs") or {}).get("resource_binding")
                   if isinstance(step.get("inputs"), dict) else None)
        if not isinstance(binding, dict):
            continue
        if str(binding.get("resource_id") or "") == str(
                resolved.get("resource_id") or "") and str(
                binding.get("source_version") or "") == str(
                resolved.get("source_version") or ""):
            existing = step
            break
    from core.assignment_planner import _source_step
    from core.employee_patch import apply_plan_patch
    import hashlib as _hashlib

    reassessment_rounds: List[Dict[str, Any]] = []
    if existing is not None:
        step = dict(existing)
        status = executor.status(run_id)
        if str((record.get("assignment") or {}).get("status") or "") not in (
                "completed", "failed", "cancelled"):
            # Replaying an accepted source is not a new effect. Run the same
            # executor so any already-compiled work can finish; operation
            # receipts/CAS make this idempotent.
            try:
                status = await executor.execute(run_id, max_steps=12)
            except Exception as exc:  # noqa: BLE001 — durable state remains
                raise HTTPException(
                    status_code=409, detail=str(exc)) from exc
        adopted: Dict[str, Any] = {
            "status": "already_present",
            "reason": "the authorized source version is already present",
            "step_id": step.get("step_id"),
        }
    else:
        # The caller explicitly supplied a newer version of the same
        # authorized source. Reuse the existing source step and its
        # descendants; do not add a second source identity or silently keep
        # the stale cached result. Existing invalidation/CAS preserves the
        # prior result for audit and reopens only the affected branch.
        prior_path = ""
        if prior_source_step is not None:
            prior_inputs = prior_source_step.get("inputs")
            prior_path = str(
                (prior_inputs or {}).get("path") or "") if isinstance(
                    prior_inputs, dict) else ""
        resolved_path = str(resolved.get("path") or "")
        if (prior_source_step is not None and not was_completed
                and prior_path and resolved_path
                and os.path.realpath(prior_path) == os.path.realpath(
                    resolved_path)):
            try:
                executor.invalidate_step(
                    run_id, prior_source_step["step_id"],
                    reason=(
                        "explicitly authorized newer source version; "
                        "re-reading the current accepted source"))
                status = await executor.execute(run_id, max_steps=12)
            except Exception as exc:  # noqa: BLE001 — durable state remains
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            step = prior_source_step
            adopted = {
                "status": "source_replaced",
                "reason": "explicitly authorized newer source version",
                "step_id": step.get("step_id"),
            }
        else:
            indexes = []
            for step in assignment.get("steps") or []:
                step_id = str(step.get("step_id") or "")
                if step_id.startswith("source-"):
                    try:
                        indexes.append(int(step_id.split("-", 1)[1]))
                    except ValueError:
                        pass
            raw_step = _source_step(
                resolved, (max(indexes) if indexes else 0) + 1)
            step = {
                key: raw_step.get(key) for key in (
                    "step_id", "title", "operation_type", "adapter", "depends_on",
                    "inputs", "effect", "requires", "required")
                if raw_step.get(key) is not None
            }
            identity = _hashlib.sha256(json.dumps(
                {"resource_id": resolved.get("resource_id"),
                 "source_version": resolved.get("source_version")},
                sort_keys=True, default=str).encode()).hexdigest()[:16]
            patch = {
                "patch_id": f"source-add-{identity}",
                "base_task_version": int(record.get("task_version") or 0),
                "base_plan_revision": int(assignment.get("plan_revision") or 1),
                "reason": body.reason,
                "observations": [{
                    "kind": "authorized_source_added",
                    "resource_id": resolved.get("resource_id"),
                    "source_version": resolved.get("source_version"),
                }],
                "invalidate_steps": [],
                "remove_steps": [],
                "add_steps": [step],
                "update_steps": [],
                "add_facts": [],
                "set_requires": {},
            }
            # A completed model job that reauthorizes the SAME resource and
            # sheet at a DIFFERENT nonempty version retires the old applied
            # read receipt instead of leaving it to fail stale revalidation.
            revision_source = None
            provenance = assignment.get("provenance") or {}
            if (was_completed and str(provenance.get("proposal_source") or "")
                    in ("model", "model_repaired")):
                from core.employee_patch import same_source_revision

                revision_prior_step = None
                for candidate in assignment.get("steps") or []:
                    if candidate.get("status") != "applied":
                        continue
                    if same_source_revision(candidate, raw_step):
                        revision_prior_step = candidate
                        break
                if revision_prior_step is not None:
                    revision_source = {
                        "previous_step_id": revision_prior_step.get("step_id"),
                        "replacement_step_id": step.get("step_id"),
                        "resolved": dict(resolved),
                    }
            try:
                adopted = apply_plan_patch(
                    executor.lifecycle, run_id, patch, rationale=body.reason,
                    **({"resolved_revision_source": revision_source}
                       if revision_source is not None else {}))
                status = await executor.execute(run_id, max_steps=12)
            except Exception as exc:  # noqa: BLE001 — durable state remains
                raise HTTPException(status_code=409, detail=str(exc)) from exc
    # A genuinely new authorized version on a completed job is fresh
    # evidence: let the same employee adaptation contract decide whether the
    # changed evidence supports more work or a material clarification. The
    # loop only runs for model-driven jobs and only while an unconsumed
    # evidence observation exists, so duplicate adds and calculation-only
    # results stay inert.
    provenance = assignment.get("provenance") or {}
    added_now = next((
        item for item in (
            executor.lifecycle.get_assignment(run_id) or {}).get("steps") or []
        if item.get("step_id") == step.get("step_id")), {})
    if (was_completed and existing is None and same_resource_previous_version
            and str(provenance.get("proposal_source") or "") in (
                "model", "model_repaired")
            and added_now.get("status") == "applied"):
        try:
            llm = _employee_llm(current_user, db)
            reassessment_rounds = await _advance_employee_work(
                executor, run_id, llm, max_rounds=1,
                deadline_seconds=180.0,
                provider_model=_employee_provider_model(),
                allow_completed_evidence=True)
            status = executor.status(run_id)
        except Exception as exc:  # noqa: BLE001 — source add already durable
            reassessment_rounds = [{
                "source": "error",
                "decision": "reassessment_failed",
                "error": f"{type(exc).__name__}: {exc}",
            }]
    # Settle only obligations that this accepted source actually made ready.
    current = executor.lifecycle.get_task(run_id) or {}
    current_assignment = current.get("assignment") or {}
    from core.employee_job_runner import capability_roles_satisfied
    from core.employee_proposal import operation_capabilities
    from core.task_lifecycle import (
        open_unresolved_questions, resolve_unresolved_questions,
    )
    capabilities = {
        str(item.get("operation") or ""): item
        for item in operation_capabilities(current_assignment)
    }
    added_step = next((
        item for item in current_assignment.get("steps") or []
        if item.get("step_id") == step.get("step_id")), {})
    added_data = ((added_step.get("result") or {}).get("data")
                  if isinstance(added_step.get("result"), dict) else {})
    observed_po = str(
        (added_data or {}).get("po_id") or "").strip()
    settled = []
    mismatched = []
    question_ids = []
    for question in open_unresolved_questions(current):
        if question.get("kind") not in (
                "missing_prerequisite", "missing_evidence"):
            continue
        inputs = question.get("inputs") if isinstance(question.get("inputs"), dict) else {}
        if (inputs.get("initial_obligation") == "authorized_source"
                and question.get("concept") == "source_access"
                and added_step.get("status") == "applied"):
            # The existing endpoint already reauthorized and actually read
            # this source. An initial access obligation is now met; this does
            # not settle unrelated business facts or certify the final result.
            question_ids.append(question["question_id"])
            continue
        inputs = question.get("inputs") if isinstance(
            question.get("inputs"), dict) else {}
        operation = str(inputs.get("operation") or question.get("operation")
                        or question.get("concept") or "")
        capability = capabilities.get(operation)
        if capability is None:
            continue
        known = inputs.get("known_identities") if isinstance(
            inputs.get("known_identities"), dict) else {}
        expected_po = str(known.get("purchase_order.po_id") or "").strip()
        if expected_po and observed_po and expected_po != observed_po:
            mismatched.append(question.get("question_id"))
            continue
        requested_roles = [
            str(role) for role in (
                inputs.get("missing")
                or question.get("missing_roles")
                or [])
            if str(role).strip()
        ]
        # Role-scoped settlement: an answer settles the question whose named
        # role(s) it actually supplied. A capability still missing another
        # declared role stays non-ready, so dependent execution remains
        # blocked and the same consumer asks for the next fact. Legacy broad
        # questions (no role scope) keep whole-capability readiness.
        if not capability_roles_satisfied(capability, requested_roles):
            continue
        question_ids.append(str(question.get("question_id")))
    if question_ids:
        settled = resolve_unresolved_questions(
            executor.lifecycle, run_id, question_ids=question_ids,
            resolution=(
                "authorized source "
                f"{resolved.get('resource_id')} version "
                f"{resolved.get('source_version')} supplied the requested "
                "evidence role(s)"))
        status = executor.status(run_id)
    # Source-triggered continuation. A source answer that settled a targeted
    # obligation is itself the wake-up: hand the fresh accepted evidence to
    # the SAME adaptation consumer and executor that /advance uses. A replay
    # whose source was durably accepted before an interruption may have no
    # open question left, so it recovers when the applied source still has an
    # unconsumed evidence observation. Arrival/question settlement alone never
    # marks the business objective complete; only an executed, verified
    # result can.
    continuation_rounds: List[Dict[str, Any]] = []
    current = executor.lifecycle.get_task(run_id) or {}
    current_assignment = current.get("assignment") or {}
    current_status = str(current_assignment.get("status") or "")
    open_after = open_unresolved_questions(current)
    source_step_id = str(step.get("step_id") or "")
    from core.employee_job_runner import evidence_observations
    fresh_source_observation = any(
        str(item.get("step_id") or "") == source_step_id
        for item in evidence_observations(current))
    use_model = provenance.get("use_model", True) is not False
    recovered_replay = (
        existing is not None
        and not open_after
        and fresh_source_observation
        and current_status not in ("completed", "failed", "cancelled"))
    should_continue = (
        use_model
        and not was_completed
        and not reassessment_rounds
        and current_status not in ("completed", "failed", "cancelled")
        and (bool(question_ids) or recovered_replay))
    if should_continue:
        try:
            async def continue_work():
                llm = _employee_llm(current_user, db)
                return await _advance_employee_work(
                    executor, run_id, llm, max_rounds=1,
                    deadline_seconds=180.0,
                    provider_model=_employee_provider_model())

            # Once all questions are settled, source delivery and startup
            # compete for the same accepted-evidence continuation claim.
            if (provenance.get("started_from") == "employee_objective"
                    and not open_after):
                outcome = await executor._recover_accepted_evidence(
                    run_id, continue_work=continue_work)
                continuation_rounds = (outcome or {}).get("rounds", [])
            else:
                continuation_rounds = await continue_work()
            status = executor.status(run_id)
        except Exception as exc:  # noqa: BLE001 — source add already durable
            continuation_rounds = [{
                "source": "error",
                "decision": "source_continuation_failed",
                "error": f"{type(exc).__name__}: {exc}",
            }]
    return {**adopted, "assignment": status,
            "resolved_question_ids": [
                item.get("question_id") for item in settled],
            "mismatched_question_ids": [
                item for item in mismatched if item],
            "observed_purchase_order": observed_po or None,
            "reassessment_rounds": reassessment_rounds,
            "continuation_rounds": continuation_rounds}


@router.post("/{run_id}/reassess")
async def reassess_assignment(
    run_id: str,
    body: AssignmentReassessment,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Explicitly adopt corrected teaching for active work.

    Historical results/artifacts stay in the assignment's prior_results.
    Only teaching-dependent steps and their descendants are reopened under a
    new plan revision; current access/authority is rechecked on execution.
    """
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    assignment = executor.lifecycle.get_assignment(run_id) or {}
    provenance = assignment.get("provenance") or {}
    agent_id = str(provenance.get("agent_id") or "") or None
    task_context = dict(
        (assignment.get("teaching_snapshot") or {}).get(
            "matched_context") or {})
    task_context.update(dict(body.task_context or {}))
    output_types: List[str] = []
    for item in assignment.get("deliverables") or []:
        mapped = {
            "document": "document", "spreadsheet": "spreadsheet",
            "presentation": "presentation", "email_draft": "email",
            "email": "email",
        }.get(str(item.get("kind") or ""))
        if mapped and mapped not in output_types:
            output_types.append(mapped)
    if not output_types:
        output_types = ["document"]
    recipients = [
        str(item) for item in (
            (assignment.get("provenance") or {}).get("email_to") or [])
        if str(item).strip()]
    try:
        teaching_now = datetime.now(timezone.utc).isoformat()
        teaching = _teaching_snapshot_for_start(
            db,
            agent_id=agent_id,
            workspace_id=current_user.workspace_id or "default",
            output_types=output_types,
            task_context=task_context,
            recipient=recipients[0] if recipients else None,
            task_scope=str(task_context.get("task_scope") or "") or None,
            now=teaching_now,
        )
        # Reviewed terms are current at reassessment time. Keep only the
        # run-local values from the accepted snapshot; reviewed values are
        # re-resolved (and may be corrected/withdrawn) rather than pinned to
        # their old journal entry.
        previous_terms = dict(
            (assignment.get("teaching_snapshot") or {}).get("terms") or {})
        local_terms = {
            key: value for key, value in previous_terms.items()
            if not (
                isinstance(value, Mapping)
                and value.get("source") == "reviewed_commercial_terms")
        }
        teaching = _resolve_employee_teaching_terms(
            teaching,
            db=db,
            agent_id=agent_id,
            workspace_id=current_user.workspace_id or "default",
            tenant_id=current_user.tenant_id or "default",
            task_context=task_context,
            local_terms=local_terms,
            objective=str(assignment.get("objective") or ""),
            now=teaching_now,
        )
        result = executor.reassess_teaching(
            run_id, teaching,
            reason=body.reason or "explicit reassessment")
        status = await executor.execute(run_id, max_steps=12)
    except (AssignmentPlanError, TaskLifecycleError) as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {**result, "assignment": status}


@router.post("/{run_id}/invalidate/{step_id}")
async def invalidate_assignment_step(
    run_id: str,
    step_id: str,
    body: AssignmentInvalidation,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Explicitly reopen one branch after its evidence changed.

    Prior results/artifacts remain in the audit history. The step and every
    descendant run under a new plan revision, so old approvals/payloads do
    not ride the changed evidence.
    """
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    try:
        result = executor.invalidate_step(
            run_id, step_id, reason=body.reason or "evidence changed")
        status = await executor.execute(run_id, max_steps=12)
    except TaskLifecycleError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {**result, "assignment": status}


@router.post("/{run_id}/patch")
async def patch_assignment_plan(
    run_id: str,
    body: PlanPatchProposal,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Adopt one validated plan patch atomically, then advance ready work."""
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    try:
        result = apply_plan_patch(
            executor.lifecycle, run_id, body.model_dump(),
            rationale=body.reason or "explicit employee plan patch")
        status = await executor.execute(run_id, max_steps=12)
    except PlanPatchError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {**result, "assignment": status}


@router.post("/{run_id}/cancel")
async def cancel_assignment(
    run_id: str,
    body: AssignmentCancel,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    executor.cancel(
        run_id, reason=body.reason or "cancelled by user",
        cancelled_by=str(current_user.id))
    return executor.status(run_id)


@router.get("/{run_id}/questions/{question_id}/reply-source")
def recover_assignment_reply_source(
    run_id: str,
    question_id: str,
    response: Response,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    from core.assignment_observation_binding import recover_question_source
    from core.workflow_event_source_registration import SourceRegistrationError

    run = _scoped_run(run_id, current_user)
    actor_id = str(current_user.id)
    if run.get("created_by") != actor_id:
        raise HTTPException(status_code=404, detail="Assignment not found")
    try:
        result = recover_question_source(_executor(run).lifecycle, run_id, question_id, actor_id=actor_id)
    except (TaskLifecycleError, SourceRegistrationError) as exc:
        raise HTTPException(status_code=409, detail="Verified reply source is unavailable or changed") from exc
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post("/{run_id}/questions/{question_id}/reply-source")
def bind_assignment_reply_source(
    run_id: str,
    question_id: str,
    body: AssignmentReplySource,
    response: Response,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    from core.assignment_observation_binding import bind_question_source
    from core.workflow_event_source_registration import SourceRegistrationError

    run = _scoped_run(run_id, current_user)
    actor_id = str(current_user.id)
    if run.get("created_by") != actor_id:
        raise HTTPException(status_code=404, detail="Assignment not found")
    try:
        result = bind_question_source(
            _executor(run).lifecycle, run_id, question_id, actor_id=actor_id,
            event_type="message.created", **body.model_dump(),
        )
    except (TaskLifecycleError, SourceRegistrationError) as exc:
        raise HTTPException(status_code=409, detail="Verified reply source is unavailable or changed") from exc
    response.headers["Cache-Control"] = "no-store"
    return result


async def _continue_employee_after_answer(executor, run_id, current_user, db):
    """Share active employee continuations with accepted-evidence recovery."""
    from core.task_lifecycle import open_unresolved_questions

    record = executor.lifecycle.get_task(run_id) or {}
    assignment = record.get("assignment") or {}
    rounds: List[Dict[str, Any]] = []
    if _answer_model_enabled(assignment):
        async def continue_work():
            return await _advance_employee_work(
                executor, run_id, _employee_llm(current_user, db),
                max_rounds=1, deadline_seconds=180.0,
                provider_model=_employee_provider_model(),
                allow_completed_evidence=True)

        if ((assignment.get("provenance") or {}).get("started_from")
                == "employee_objective"
                and assignment.get("status") != "completed"
                and not open_unresolved_questions(record)):
            outcome = await executor._recover_accepted_evidence(
                run_id, continue_work=continue_work)
            rounds = list((outcome or {}).get("rounds", []))
        else:
            rounds = list(await continue_work())
    text_output_round = await _complete_requested_text_output(executor, run_id)
    if text_output_round:
        rounds = [*rounds, text_output_round]
    return rounds


@router.post("/{run_id}/responses/{correlation_id}")
async def record_assignment_response(
    run_id: str,
    correlation_id: str,
    body: AssignmentExternalResponse,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    from core.assignment_executor import AssignmentError

    try:
        result = executor.record_external_response(
            run_id, correlation_id,
            response=body.response,
            source=body.source or str(current_user.id),
            evidence=body.evidence,
            value=body.value,
            reply_id=body.reply_id,
        )
    except AssignmentError as exc:
        # A refused question/mapping confirmation is a conflict with durable
        # state, not a server failure. The settlement validates before any
        # lifecycle write.
        raise HTTPException(status_code=409, detail=str(exc))
    if result.get("status") == "terminal":
        # The run exists and is terminal; the reply is refused rather than
        # matched to a historical wait and woken.
        raise HTTPException(status_code=409, detail=result.get("message"))
    if result.get("status") == "unmatched":
        raise HTTPException(status_code=404, detail=result.get("message"))
    if result.get("status") in (
            "reply_conflict", "reply_identity_conflict",
            "reply_scope_conflict"):
        # One opaque reply identity cannot change material or move to another
        # wait. Refuse before any state transition, wake or execute.
        raise HTTPException(status_code=409, detail=result)
    if result.get("status") in (
            "conflict", "partial", "unavailable", "incomplete",
            "rejected_candidates"):
        # The reply was retained as a durable conflict or record-specific
        # partial/rejected answer and the wait remains open. Do not resume and
        # do not turn it into a generic assignment projection the UI cannot
        # explain.
        return result
    if result.get("status") == "already_applied" or result.get("replayed"):
        # Exact replay (explicit or legacy) is idempotent: it must not execute
        # or advance the same job a second time.
        return result
    resumed = await executor.resume(run_id)
    # An authorized reply can make a previously blocked capability ready.
    # Hand the fresh evidence to the same adaptation contract so the model,
    # not the route, chooses the supported next work.
    if result.get("status") in ("resumed", "resolved"):
        rounds = await _continue_employee_after_answer(
            executor, run_id, current_user, db)
        if rounds:
            return {**executor.status(run_id), "adaptive_rounds": rounds}
    return resumed


@router.post("/{run_id}/gaps/{question_id}/recipient")
async def assign_question_recipient(
    run_id: str,
    question_id: str,
    body: AssignmentQuestionRecipient,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    from core.audit_access import AuditAccessDenied, authoritative_actor

    try:
        actor = authoritative_actor(db, current_user)
    except AuditAccessDenied as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None
    if not actor.workspace_id or not actor.tenant_id:
        raise HTTPException(status_code=403, detail="Assignment scope unavailable")
    run = _scoped_run(run_id, actor)
    if run.get("created_by") != actor.id:
        raise HTTPException(status_code=403, detail="Only the assignment owner may assign a recipient")
    if bool(body.recipient_id) == bool(body.recipient_email):
        raise HTTPException(status_code=422, detail="Specify one recipient")
    recipient_id = body.recipient_id
    recipient_email = str(body.recipient_email).lower() if body.recipient_email else None
    if recipient_email:
        rows = db.query(User.id).filter(
            User.tenant_id == actor.tenant_id,
            func.lower(User.email) == recipient_email,
        ).limit(2).all()
        if len(rows) != 1:
            raise HTTPException(status_code=409, detail="Recipient is not active in this workspace")
        recipient_id = str(rows[0][0])
    try:
        return _executor(run).lifecycle.assign_question_recipient(
            run_id, question_id, recipient_id=recipient_id,
            actor_id=str(actor.id), expected_task_version=body.expected_task_version,
            recipient_email=recipient_email,
        )
    except TaskLifecycleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


def _quote_item_correction_question(question: Mapping[str, Any]) -> bool:
    """Whether a quote_item gap is the verified item-match correction question."""
    if (not isinstance(question, Mapping)
            or question.get("concept") != "quote_item"):
        return False
    inputs = question.get("inputs")
    if not isinstance(inputs, Mapping):
        return False
    for key in ("missing_items", "duplicate_items"):
        value = inputs.get(key)
        if isinstance(value, str) and value.strip():
            return True
        if isinstance(value, Mapping) and bool(value):
            return True
        if isinstance(value, (list, tuple, set)) and bool(value):
            return True
    return False


def _quote_item_correction_request(body: Any) -> bool:
    """Whether an answer carries explicit structured quote-item corrections."""
    if getattr(body, "item_ids", None) is not None:
        return True
    resolution = str(getattr(body, "resolution", "") or "").strip()
    if not resolution.startswith("{"):
        return False
    try:
        parsed = json.loads(resolution)
    except (TypeError, ValueError):
        return False
    return (
        isinstance(parsed, Mapping)
        and set(parsed) == {"item_ids"}
        and isinstance(parsed.get("item_ids"), Mapping)
    )


async def _resolve_quote_item_gap_correction(
    db: Session,
    current_user: User,
    run: Mapping[str, Any],
    run_id: str,
    question: Mapping[str, Any],
    question_id: str,
    body: AssignmentGapResolution,
    executor: Any,
) -> Dict[str, Any]:
    """Correct requester quote-item IDs through one quote_item gap answer.

    The answer is accepted only for the authenticated original requester and
    is verified against the current authorized source before any durable
    change. Corrected lines, provenance/audit history, question resolution and
    downstream invalidation commit together in one ``mutate_assignment_and_task``
    CAS transition. Quantities, units, currency/pack fields and teaching terms
    are copied unchanged; prior results remain in ``prior_results``.
    """
    from core.assignment_executor import (
        AssignmentError,
        _gap_question_binding_valid,
        _invalidate_step_in_plan,
        _operation_id_for_step,
        _reopen_resolved_gap_steps,
        _step_for_gap_question,
        resolution_matches,
    )
    from core.audit_access import AuditAccessDenied, authoritative_actor
    from core.task_lifecycle import TaskLifecycleError

    try:
        actor = authoritative_actor(db, current_user)
    except AuditAccessDenied as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.message) from None
    record = executor.lifecycle.get_task(run_id) or {}
    assignment = record.get("assignment") or {}
    provenance = assignment.get("provenance") or {}
    if (provenance.get("started_from") != "employee_objective"
            or provenance.get("requester_id") != actor.id
            or run.get("workspace_id") != actor.workspace_id
            or run.get("tenant_id") != actor.tenant_id):
        raise HTTPException(status_code=404, detail="Gap not found")
    effective_resolution = str(body.resolution or "").strip()
    raw_structured_mapping: Any = None
    structured_resolution = body.item_ids is not None
    if structured_resolution:
        raw_structured_mapping = body.item_ids
    elif effective_resolution.startswith("{"):
        try:
            parsed_structured = json.loads(effective_resolution)
        except (TypeError, ValueError):
            parsed_structured = None
        if (isinstance(parsed_structured, Mapping)
                and set(parsed_structured) == {"item_ids"}
                and isinstance(parsed_structured.get("item_ids"), Mapping)):
            raw_structured_mapping = parsed_structured.get("item_ids")
            structured_resolution = True

    def _normalized_item_mapping(value: Any) -> Optional[Dict[str, str]]:
        if not isinstance(value, Mapping) or not value:
            return None
        normalized: Dict[str, str] = {}
        for raw_old, raw_new in value.items():
            if not isinstance(raw_old, str) or not isinstance(raw_new, str):
                return None
            old, new = raw_old.strip(), raw_new.strip()
            if not old or not new:
                return None
            if old in normalized and normalized[old] != new:
                return None
            normalized[old] = new
        return normalized

    def _resolution_identity(
            normalized_mapping: Optional[Mapping[str, str]],
    ) -> str:
        text = str(body.resolution or "").strip()
        if not text and normalized_mapping is not None:
            text = (
                "Corrected quote item IDs "
                + json.dumps(dict(normalized_mapping), sort_keys=True))
        if not text:
            return ""
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _saved_correction_matches(saved_assignment: Mapping[str, Any]) -> bool:
        if not structured_resolution:
            return False
        incoming_mapping = _normalized_item_mapping(raw_structured_mapping)
        if incoming_mapping is None:
            return False
        incoming_identity = _resolution_identity(incoming_mapping)
        saved_provenance = (
            saved_assignment.get("provenance")
            if isinstance(saved_assignment, Mapping) else None)
        history = (
            saved_provenance.get("quote_item_corrections")
            if isinstance(saved_provenance, Mapping) else None)
        if not isinstance(history, list) or not incoming_identity:
            return False
        incoming_canonical = json.dumps(
            incoming_mapping, sort_keys=True, separators=(",", ":"))
        for entry in reversed(history):
            if not isinstance(entry, Mapping):
                continue
            if str(entry.get("question_id") or "") != question_id:
                continue
            if str(entry.get("corrected_by") or "") != str(actor.id):
                continue
            saved_mapping = _normalized_item_mapping(
                entry.get("item_corrections"))
            if saved_mapping is None:
                saved_mapping = _normalized_item_mapping(
                    entry.get("corrected_item_ids"))
            if saved_mapping is None:
                continue
            if (json.dumps(saved_mapping, sort_keys=True, separators=(",", ":"))
                    != incoming_canonical):
                continue
            saved_identity = entry.get("resolution_identity")
            if isinstance(saved_identity, str) and saved_identity:
                if saved_identity != incoming_identity:
                    continue
                return True
            # Older durable entries predate the exact identity field. The
            # normalized resolution derived solely from the canonical mapping
            # is still exact; a custom resolution cannot be proven untruncated.
            if not str(body.resolution or "").strip():
                return True
        return False

    if question.get("status") != "open":
        if structured_resolution:
            already_resolved = _saved_correction_matches(assignment)
        else:
            already_resolved = resolution_matches(
                question.get("resolution"), effective_resolution,
                question.get("resolution_value"))
        if already_resolved:
            current = executor.status(run_id)
            return {
                "status": "already_resolved",
                "assignment": current.get("assignment"),
                "open_gaps": current.get("open_gaps") or [],
            }
        raise HTTPException(
            status_code=409,
            detail="The gap was already resolved with a different answer")
    if str((record.get("task_revision") or {}).get("authorization")
           or "").lower() == "cancelled":
        raise HTTPException(
            status_code=409,
            detail="The assignment is cancelled; a gap cannot revive it")

    inputs = (
        question.get("inputs") if isinstance(question.get("inputs"), Mapping)
        else {}
    )
    generated = _quote_item_match_question(assignment)
    if not generated:
        raise _quote_item_correction_refused(
            "The exact quote-item read is no longer verifiably missing or "
            "ambiguous; refresh the assignment before correcting it.")
    generated_inputs = generated.get("inputs") or {}
    compare_keys = (
        "source_step_id", "resource_id", "source_version", "sheet",
        "item_column", "requested_items", "requested_item_count",
        "observed_distinct_matched_count", "missing_items",
        "duplicate_items", "duplicate_match_counts",
    )
    if any(inputs.get(key) != generated_inputs.get(key)
           for key in compare_keys):
        raise _quote_item_correction_refused(
            "The quote-item gap no longer matches the current verified read; "
            "refresh the assignment before correcting it.")
    requested_items = list(generated_inputs.get("requested_items") or [])
    missing_items = list(generated_inputs.get("missing_items") or [])
    duplicate_items = list(generated_inputs.get("duplicate_items") or [])
    affected_items = [
        item_id for item_id in requested_items
        if item_id in set(missing_items) | set(duplicate_items)
    ]
    if not affected_items:
        raise _quote_item_correction_refused(
            "The quote-item gap has no missing or ambiguous item to correct.")
    mapping = _quote_item_correction_mapping(
        body, requested_items, affected_items)
    effective_resolution = str(body.resolution or "").strip()
    if not effective_resolution:
        effective_resolution = (
            "Corrected quote item IDs "
            + json.dumps(mapping, sort_keys=True))
    resolution_identity = hashlib.sha256(
        effective_resolution.encode("utf-8")).hexdigest()

    requested = provenance.get("requested_quote_lines")
    lines = requested.get("lines") if isinstance(requested, Mapping) else None
    if not isinstance(lines, list) or len(lines) != len(requested_items):
        raise _quote_item_correction_refused(
            "The sealed requester quote lines are unavailable for correction.")
    final_lines: List[Dict[str, Any]] = []
    final_ids: List[str] = []
    for line in lines:
        if not isinstance(line, Mapping):
            raise _quote_item_correction_refused(
                "The sealed requester quote lines are malformed.")
        old_id = line.get("item_id")
        if not isinstance(old_id, str) or not old_id:
            raise _quote_item_correction_refused(
                "A requested quote line has no item ID.")
        new_id = mapping.get(old_id, old_id)
        if new_id in final_ids:
            raise _quote_item_correction_refused(
                "Corrected quote item IDs must remain unique.",
                duplicate_items=[new_id])
        copied = copy.deepcopy(dict(line))
        copied["item_id"] = new_id
        final_lines.append(copied)
        final_ids.append(new_id)
    if final_ids != [
            mapping.get(item_id, item_id) for item_id in requested_items]:
        raise _quote_item_correction_refused(
            "The requested quote line order no longer matches the verified "
            "read.")

    source_step_id = str(generated_inputs.get("source_step_id") or "")
    item_column = str(generated_inputs.get("item_column") or "")
    raw_sources = assignment.get("sources")
    if not isinstance(raw_sources, list) or len(raw_sources) != 1:
        raise _quote_item_correction_refused(
            "The quote-item correction requires one authorized source.")
    raw_source = raw_sources[0]
    if not isinstance(raw_source, Mapping):
        raise _quote_item_correction_refused(
            "The quote-item correction source is malformed.")
    binding = raw_source.get("binding")
    old_identity = _source_identity(binding)
    if (old_identity is None
            or old_identity.get("resource_id") != inputs.get("resource_id")
            or old_identity.get("source_version") != inputs.get("source_version")
            or old_identity.get("sheet") != inputs.get("sheet")):
        raise _quote_item_correction_refused(
            "The assignment source no longer matches the verified quote-item "
            "read.")
    reference = {
        "dataset_name": binding.get("dataset_name"),
        "source": raw_source.get("source"),
        "external_id": binding.get("external_id"),
        "sheet": binding.get("sheet"),
    }
    allow_internal = os.getenv(
        "ATOM_ASSIGNMENT_ALLOW_INTERNAL_PATHS") == "1"
    try:
        resolved = resolve_assignment_source(
            db, current_user, reference, allow_internal=allow_internal)
    except AssignmentResourceError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"error": exc.code, "message": str(exc)}) from exc
    fresh_binding = resource_binding(resolved)
    fresh_identity = _source_identity(fresh_binding)
    if (fresh_identity is None
            or not fresh_identity.get("resource_id")
            or not fresh_identity.get("source_version")
            or fresh_identity.get("resource_id")
            != old_identity.get("resource_id")
            or fresh_identity.get("sheet") != old_identity.get("sheet")
            or (old_identity.get("dataset_name")
                and fresh_identity.get("dataset_name")
                != old_identity.get("dataset_name"))
            or (old_identity.get("external_id")
                and fresh_identity.get("external_id")
                != old_identity.get("external_id"))):
        raise _quote_item_correction_refused(
            "The current authorized source no longer matches this assignment.")
    path_value = (
        _source_field(resolved, "path")
        or _source_field(resolved, "parquet_path"))
    representation = str(
        _source_field(resolved, "representation") or "").strip().lower()
    path_is_parquet = (
        bool(path_value)
        and Path(str(path_value)).suffix.lower() == ".parquet")
    if not path_value or (
            representation != "parquet_frame" and not path_is_parquet):
        raise _quote_item_correction_refused(
            "The current authorized source is not a readable Parquet catalog "
            "source.")
    source_path = Path(str(path_value))
    if not source_path.is_file():
        raise _quote_item_correction_refused(
            "The current authorized source file is unavailable.")
    if item_column not in _authorized_source_columns(resolved, path_value):
        raise _quote_item_correction_refused(
            "The exact quote-item column is unavailable in the current "
            "authorized source.")
    counts = _quote_item_exact_row_counts(
        source_path, item_column, final_ids)
    unverified_missing = [
        item_id for item_id in final_ids if counts.get(item_id) == 0
    ]
    unverified_duplicates = {
        item_id: counts.get(item_id)
        for item_id in final_ids if (counts.get(item_id) or 0) > 1
    }
    if unverified_missing or unverified_duplicates:
        raise _quote_item_correction_refused(
            "Each corrected requested item must have exactly one verified "
            "matching row in the current authorized source.",
            missing_items=unverified_missing,
            duplicate_items=list(unverified_duplicates),
            duplicate_match_counts=unverified_duplicates,
            source_version=fresh_identity.get("source_version"),
        )

    def compute(fresh_record, fresh_assignment):
        if str((fresh_record.get("task_revision") or {}).get(
                "authorization") or "").lower() == "cancelled":
            raise _QuoteItemCorrectionRefused(
                "The assignment is cancelled; a gap cannot revive it.")
        fresh_provenance = fresh_assignment.get("provenance") or {}
        if (fresh_provenance.get("started_from") != "employee_objective"
                or fresh_provenance.get("requester_id") != actor.id
                or fresh_assignment.get("workspace_id")
                != actor.workspace_id
                or fresh_assignment.get("tenant_id") != actor.tenant_id):
            raise _QuoteItemCorrectionRefused("Gap not found")
        open_questions = [
            item for item in (
                (fresh_record.get("task_revision") or {}).get("unresolved")
                or [])
            if isinstance(item, Mapping)
            and item.get("question_id") == question_id
            and item.get("status") == "open"
        ]
        if len(open_questions) != 1:
            resolved_questions = [
                item for item in (
                    (fresh_record.get("task_revision") or {}).get(
                        "unresolved") or [])
                if isinstance(item, Mapping)
                and item.get("question_id") == question_id
                and item.get("status") == "resolved"
            ]
            if (len(resolved_questions) == 1
                    and (
                        _saved_correction_matches(fresh_assignment)
                        if structured_resolution else
                        resolution_matches(
                            resolved_questions[0].get("resolution"),
                            effective_resolution,
                            resolved_questions[0].get("resolution_value")))):
                raise _QuoteItemCorrectionReplay()
            raise _QuoteItemCorrectionRefused(
                "The quote-item gap is no longer open.")
        fresh_question = open_questions[0]
        if (str(fresh_question.get("concept") or "") != "quote_item"
                or not isinstance(fresh_question.get("inputs"), Mapping)
                or dict(fresh_question.get("inputs") or {}) != dict(inputs)):
            raise _QuoteItemCorrectionRefused(
                "The quote-item gap changed while the correction was being "
                "applied.")
        if not _gap_question_binding_valid(
                fresh_record, fresh_assignment, fresh_question,
                _step_for_gap_question(fresh_assignment, fresh_question)):
            raise _QuoteItemCorrectionRefused(
                "The quote-item gap's declared step/operation binding is "
                "unavailable.")
        fresh_generated = _quote_item_match_question(fresh_assignment)
        if (not fresh_generated
                or any((fresh_generated.get("inputs") or {}).get(key)
                       != inputs.get(key) for key in compare_keys)):
            raise _QuoteItemCorrectionRefused(
                "The quote-item read changed while the correction was being "
                "applied.")
        fresh_requested = fresh_provenance.get("requested_quote_lines")
        fresh_lines = (
            fresh_requested.get("lines")
            if isinstance(fresh_requested, Mapping) else None)
        if (not isinstance(fresh_lines, list)
                or [line.get("item_id") for line in fresh_lines
                    if isinstance(line, Mapping)] != requested_items):
            raise _QuoteItemCorrectionRefused(
                "The sealed requester quote lines changed during correction.")
        fresh_sources = fresh_assignment.get("sources")
        fresh_raw = (
            fresh_sources[0]
            if isinstance(fresh_sources, list) and len(fresh_sources) == 1
            and isinstance(fresh_sources[0], Mapping) else None)
        if (fresh_raw is None
                or _source_identity(fresh_raw.get("binding")) != old_identity):
            raise _QuoteItemCorrectionRefused(
                "The assignment source changed during correction.")

        fresh_old_read = next((
            step for step in fresh_assignment.get("steps") or []
            if isinstance(step, Mapping)
            and step.get("step_id") == source_step_id
        ), {})
        fresh_old_result = fresh_old_read.get("result") if isinstance(
            fresh_old_read, Mapping) else None
        fresh_old_result_digest = (
            canonical_sha256(fresh_old_result)
            if isinstance(fresh_old_result, Mapping) else None)
        corrected_at = datetime.now(timezone.utc).isoformat()
        correction_entry: Dict[str, Any] = {
            "question_id": question_id,
            "source_step_id": source_step_id,
            "resource_id": fresh_identity.get("resource_id"),
            "source_version": fresh_identity.get("source_version"),
            "previous_source_version": old_identity.get("source_version"),
            "sheet": fresh_identity.get("sheet"),
            "item_column": item_column,
            "previous_requested_items": list(requested_items),
            "requested_items": list(final_ids),
            "item_corrections": dict(mapping),
            "corrected_item_ids": dict(mapping),
            "previous_read_result_digest": fresh_old_result_digest,
            "corrected_by": str(actor.id),
            "corrected_at": corrected_at,
            "resolution_identity": resolution_identity,
            "evidence": body.evidence,
        }

        new_assignment = copy.deepcopy(fresh_assignment)
        new_provenance = new_assignment.get("provenance") or {}
        new_requested = copy.deepcopy(dict(new_provenance.get(
            "requested_quote_lines") or {}))
        new_requested["lines"] = copy.deepcopy(final_lines)
        new_provenance["requested_quote_lines"] = new_requested
        legacy_lines = new_provenance.get("quote_lines")
        if isinstance(legacy_lines, list):
            updated_legacy = []
            for item in legacy_lines:
                if isinstance(item, Mapping):
                    copied = copy.deepcopy(dict(item))
                    old_id = copied.get("item_id")
                    if old_id in mapping:
                        copied["item_id"] = mapping[old_id]
                    updated_legacy.append(copied)
                else:
                    updated_legacy.append(copy.deepcopy(item))
            new_provenance["quote_lines"] = updated_legacy
        try:
            new_provenance["source_fingerprint"] = source_fingerprint(
                [resolved])
        except Exception:  # noqa: BLE001 - identity remains bound on steps
            pass
        formula_provenance = new_provenance.get("quote_item_formula")
        if isinstance(formula_provenance, Mapping):
            updated_formula = copy.deepcopy(dict(formula_provenance))
            old_item = updated_formula.get("item_id")
            if old_item in mapping:
                updated_formula["item_id"] = mapping[old_item]
            updated_formula.update({
                "resource_id": fresh_identity.get("resource_id"),
                "source_version": fresh_identity.get("source_version"),
                "sheet": fresh_identity.get("sheet"),
            })
            new_provenance["quote_item_formula"] = updated_formula
        new_assignment["provenance"] = new_provenance

        new_sources = copy.deepcopy(new_assignment.get("sources") or [])
        updated_source = copy.deepcopy(dict(new_sources[0]))
        updated_source["binding"] = copy.deepcopy(fresh_binding)
        for key in _SOURCE_IDENTITY_KEYS:
            if key in updated_source:
                updated_source[key] = fresh_identity.get(key)
        if "columns" in updated_source and isinstance(
                resolved.get("columns"), (list, tuple)):
            updated_source["columns"] = copy.deepcopy(
                list(resolved.get("columns")))
        new_sources[0] = updated_source
        new_assignment["sources"] = new_sources

        target = next((
            step for step in new_assignment.get("steps") or []
            if isinstance(step, dict)
            and step.get("step_id") == source_step_id
        ), None)
        if target is None:
            raise _QuoteItemCorrectionRefused(
                "The affected exact quote-item read step is unavailable.")
        old_inputs = (
            target.get("inputs") if isinstance(target.get("inputs"), Mapping)
            else {})
        from core.assignment_planner import _source_step

        try:
            source_index = int(source_step_id.rsplit("-", 1)[-1])
        except (TypeError, ValueError):
            source_index = 1
        raw_step = _source_step(resolved, max(1, source_index))
        fresh_inputs = copy.deepcopy(dict(raw_step.get("inputs") or {}))
        if not fresh_inputs:
            fresh_inputs = copy.deepcopy(dict(old_inputs))
            fresh_inputs["resource_binding"] = copy.deepcopy(fresh_binding)
        for key in (
                "formula_column", "formula_row_from_quote_item",
                "formula_row"):
            if key in old_inputs:
                fresh_inputs[key] = copy.deepcopy(old_inputs[key])
        fresh_inputs["filters"] = [{
            "column": item_column,
            "operator": "in",
            "value": list(final_ids),
        }]
        target["inputs"] = fresh_inputs
        _reopen_resolved_gap_steps(
            new_assignment, question_id, mapping={}, mapping_applied=False,
            confirmed_mapping={})
        invalidation_reason = (
            f"Requester correction for quote-item gap {question_id}; "
            "re-read the current authorized source with corrected items")
        new_assignment, affected_steps = _invalidate_step_in_plan(
            new_assignment, source_step_id, reason=invalidation_reason)
        correction_entry = {
            **copy.deepcopy(correction_entry),
            "plan_revision": new_assignment.get("plan_revision"),
        }
        durable_provenance = new_assignment.setdefault("provenance", {})
        history = durable_provenance.get("quote_item_corrections")
        history = list(history) if isinstance(history, list) else []
        history.append(copy.deepcopy(correction_entry))
        durable_provenance["quote_item_corrections"] = history
        waiting_operation_id = ""
        for step in fresh_assignment.get("steps") or []:
            if question_id not in (step.get("gap_ids") or []):
                continue
            waiting_operation_id = _operation_id_for_step(
                fresh_record, step) or ""
            break
        resolution_text = (
            f"{effective_resolution}"
            + (f" [by {actor.id}]" if actor.id else "")
            + (f" [evidence: {body.evidence}]" if body.evidence else "")
        )[:400]
        transition: Dict[str, Any] = {
            "kind": "record_unresolved",
            "requested_change": f"resolved {question_id}",
            "resolutions": [{
                "question_id": question_id,
                "resolution": resolution_text,
                "value": str(effective_resolution)[:400],
            }],
        }
        if waiting_operation_id:
            operation = next((
                op for op in fresh_record.get("operations") or []
                if isinstance(op, Mapping)
                and op.get("operation_id") == waiting_operation_id
            ), {})
            if operation.get("status") == "waiting":
                transition["supersede_operations"] = [waiting_operation_id]
        receipt = {
            **copy.deepcopy(correction_entry),
            "status": "corrected",
            "affected_steps": list(affected_steps),
        }
        return new_assignment, receipt, transition

    rationale = (
        f"Requester corrected quote item IDs for gap {question_id}: "
        + ", ".join(f"{old} -> {new}" for old, new in mapping.items()))
    try:
        lifecycle_receipt = executor.lifecycle.mutate_assignment_and_task(
            run_id, compute, rationale=rationale)
    except _QuoteItemCorrectionReplay:
        current = executor.status(run_id)
        return {
            "status": "already_resolved",
            "assignment": current.get("assignment"),
            "open_gaps": current.get("open_gaps") or [],
        }
    except _QuoteItemCorrectionRefused as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from None
    except TaskLifecycleError as exc:
        logger.warning(
            "assignment %s: quote-item correction conflict for gap %s: %s",
            run_id, question_id, exc)
        raise HTTPException(
            status_code=409,
            detail=(
                "The assignment changed while the quote-item correction "
                "was being saved; refresh the assignment and retry."),
        ) from None

    waiting = question.get("waiting") if isinstance(
        question.get("waiting"), Mapping) else {}
    executor._wake_run(run_id, {
        "event": str(waiting.get("event") or "human_input"),
        "correlation_id": waiting.get("correlation_id"),
        "question_id": question_id,
        "source": "assignment_gap_resolution",
    })
    correction_receipt = (
        copy.deepcopy(lifecycle_receipt)
        if isinstance(lifecycle_receipt, Mapping) else {})
    try:
        status_view = await executor.execute(run_id, max_steps=12)
        current_assignment = (
            executor.lifecycle.get_assignment(run_id) or {})
        if current_assignment.get("status") == "completed":
            if not isinstance(status_view, dict):
                status_view = executor.status(run_id)
            return {
                **status_view,
                "quote_item_correction": correction_receipt,
            }
        resumed = await executor.resume(run_id)
        rounds = await _continue_employee_after_answer(
            executor, run_id, actor, db)
    except Exception as exc:  # noqa: BLE001 - correction is already durable
        logger.exception(
            "assignment %s: quote-item correction saved for gap %s but "
            "continuation failed: %s", run_id, question_id, exc)
        raise HTTPException(
            status_code=409,
            detail=(
                "The quote-item correction was saved, but the assignment "
                "could not continue; refresh the assignment to see its "
                "current state."),
        ) from None
    if rounds:
        projection = executor.status(run_id)
        return {
            **projection,
            "adaptive_rounds": rounds,
            "quote_item_correction": correction_receipt,
        }
    if isinstance(resumed, dict):
        return {**resumed, "quote_item_correction": correction_receipt}
    return resumed


@router.post("/{run_id}/gaps/{question_id}/research")
async def research_assignment_gap(
    run_id: str,
    question_id: str,
    body: AssignmentGapResearch,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Attach optional, user-initiated public research to an open gap.

    The query is explicit and public: question text, assignment context and
    business data are never sent to the provider. Research remains
    informational and never resolves, retries, resumes or approves work.
    """
    from core.audit_access import AuditAccessDenied, authoritative_actor
    from core.public_research import search_public_citations
    from integrations.mcp_service import mcp_service

    try:
        actor = authoritative_actor(db, current_user)
    except AuditAccessDenied as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.message) from None
    research_scope = _research_effective_scope(actor)
    if research_scope is None:
        raise HTTPException(status_code=403, detail="Assignment scope unavailable")
    provider_tenant_id, effective_workspace_id = research_scope
    if not user_meets_role(actor, UserRole.TEAM_LEAD):
        raise HTTPException(
            status_code=403,
            detail="Only a supervisor may research an assignment gap.")
    run = _scoped_run(run_id, actor)
    workspace_id = str(run.get("workspace_id") or "").strip()
    tenant_id = str(run.get("tenant_id") or "").strip()
    if not workspace_id or not tenant_id or (
            workspace_id != effective_workspace_id
            or tenant_id != provider_tenant_id):
        raise HTTPException(status_code=404, detail="Assignment not found")

    executor = _executor(run)
    lifecycle = executor.lifecycle
    record = lifecycle.get_task(run_id) or {}
    if record.get("task_version") != body.expected_task_version:
        raise HTTPException(
            status_code=409,
            detail="Refresh the assignment before researching this gap.")
    assignment = record.get("assignment") or {}
    if (str(assignment.get("status") or "").lower()
            in ("completed", "failed", "cancelled")
            or str((record.get("task_revision") or {}).get(
                "authorization") or "").lower() == "cancelled"):
        raise HTTPException(
            status_code=409,
            detail="Research is unavailable for a closed assignment.")
    question = next((
        item for item in (record.get("task_revision") or {}).get(
            "unresolved") or []
        if item.get("question_id") == question_id), None)
    if question is None:
        raise HTTPException(status_code=404, detail="Gap not found")
    if str(question.get("status") or "") != "open":
        raise HTTPException(
            status_code=409,
            detail="Research is only available for an open gap.")
    if str(question.get("kind") or "") not in (
            "business_decision", "missing_evidence", "external_research"):
        raise HTTPException(
            status_code=409,
            detail=(
                "Research is only available for business_decision, "
                "missing_evidence or external_research gaps."))

    result = await search_public_citations(
        mcp_service, body.public_query, provider_tenant_id,
        body.publisher_domain,
    )

    try:
        return lifecycle.attach_question_research_evidence(
            run_id, question_id, evidence=result,
            actor_id=str(actor.id),
            expected_task_version=body.expected_task_version)
    except QuestionResearchEvidenceError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "error": (
                    "research_evidence_too_large"
                    if isinstance(exc, QuestionResearchEvidenceTooLarge)
                    else "research_evidence_invalid"
                ),
                "message": str(exc),
            },
        ) from None
    except TaskLifecycleError:
        raise HTTPException(
            status_code=409,
            detail="The assignment changed before research could be saved.") from None


@router.post("/{run_id}/gaps/{question_id}/resolve")
async def resolve_assignment_gap(
    run_id: str,
    question_id: str,
    body: AssignmentGapResolution,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    record = executor.lifecycle.get_task(run_id) or {}
    question = next((
        item for item in (record.get("task_revision") or {}).get(
            "unresolved") or []
        if item.get("question_id") == question_id), None)
    if question is None:
        raise HTTPException(status_code=404, detail="Gap not found")
    from core.assignment_executor import AssignmentError, resolution_matches

    if (question.get("concept") == "quote_item"
            and (_quote_item_correction_question(question)
                 or _quote_item_correction_request(body))):
        return await _resolve_quote_item_gap_correction(
            db, current_user, run, run_id, question, question_id, body,
            executor)

    if (question.get("inputs") or {}).get("answer_contract") == "quote_freight_amount_v1":
        from core.audit_access import AuditAccessDenied, authoritative_actor

        try:
            actor = authoritative_actor(db, current_user)
        except AuditAccessDenied as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from None
        provenance = (record.get("assignment") or {}).get("provenance") or {}
        workspace_id = str(run.get("workspace_id") or "").strip()
        tenant_id = str(run.get("tenant_id") or "").strip()
        if (provenance.get("started_from") != "employee_objective"
                or provenance.get("requester_id") != actor.id
                or not workspace_id or not tenant_id
                or workspace_id != (actor.workspace_id or "default")
                or tenant_id != (actor.tenant_id or "default")):
            raise HTTPException(status_code=404, detail="Gap not found")

    if question.get("status") != "open":
        if resolution_matches(
                question.get("resolution"), body.resolution,
                question.get("resolution_value")):
            current = executor.status(run_id)
            return {"status": "already_resolved",
                    "assignment": current.get("assignment"),
                    "open_gaps": current.get("open_gaps") or []}
        raise HTTPException(
            status_code=409,
            detail="The gap was already resolved with a different answer")
    if str((record.get("task_revision") or {}).get("authorization")
           or "").lower() == "cancelled":
        raise HTTPException(
            status_code=409,
            detail="The assignment is cancelled; a gap cannot revive it")

    mapping = dict((question.get("inputs") or {}).get("mapping") or {})
    parsed: Dict[str, Any] = {}
    if mapping:
        try:
            loaded = json.loads(str(body.resolution))
            parsed = loaded if isinstance(loaded, dict) else {}
        except (TypeError, ValueError):
            parsed = {}
    current_source = None
    if mapping and parsed.get("rejected") is not True:
        source_binding = {}
        for raw_source in (record.get("assignment") or {}).get(
                "sources") or []:
            binding = dict(raw_source.get("binding") or {})
            if str(binding.get("sheet") or "") != str(
                    mapping.get("sheet") or ""):
                continue
            mapped_version = str(mapping.get("source_version") or "")
            if mapped_version and str(
                    binding.get("source_version") or "") != mapped_version:
                continue
            source_binding = binding
            break
        if source_binding:
            try:
                current_source = resolve_assignment_source(
                    db, current_user,
                    {
                        "dataset_name": source_binding.get("dataset_name"),
                        "source": source_binding.get("source"),
                        "external_id": source_binding.get("external_id"),
                        "sheet": source_binding.get("sheet"),
                        "source_version": mapping.get("source_version"),
                    })
            except AssignmentResourceError as exc:
                raise HTTPException(
                    status_code=exc.status,
                    detail={"error": exc.code, "message": str(exc)})

    try:
        result = executor.resolve_gap(
            run_id, question_id,
            resolution=body.resolution,
            resolved_by=str(current_user.id),
            evidence=body.evidence,
            current_source=current_source,
        )
    except AssignmentError as exc:
        # A refused confirmation is a conflict with durable state, not a
        # server failure. resolve_gap validates before any lifecycle write.
        raise HTTPException(status_code=409, detail=str(exc))
    if result.get("status") != "resolved":
        return result
    resumed = await executor.resume(run_id)
    rounds = await _continue_employee_after_answer(
        executor, run_id, current_user, db)
    if rounds:
        projection = executor.status(run_id)
        return {**projection, "adaptive_rounds": rounds}
    return resumed


@router.post("/{run_id}/mappings/correct")
async def correct_assignment_mapping(
    run_id: str,
    body: AssignmentMappingCorrection,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Correct a confirmed mapping against the current authorized source.

    The expected mapping revision is required and checked under the lifecycle
    CAS. The route re-resolves the source with the authenticated principal so
    a stale/foreign resource cannot be substituted, then the executor applies
    the mapping change, invalidates only dependent work and resumes it.
    """
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    record = executor.lifecycle.get_task(run_id) or {}
    assignment = record.get("assignment") or {}
    concept = str(body.concept or "").strip()
    from core.assignment_executor import (
        AssignmentError,
        select_confirmed_mapping,
    )

    mappings = [
        dict(item) for item in (
            assignment.get("teaching_snapshot") or {}
        ).get("field_mappings") or []
        if isinstance(item, dict)
    ]
    selection, selection_problem = select_confirmed_mapping(
        mappings, concept=concept, sheet=body.sheet,
        source_version=body.source_version)
    if selection_problem == "ambiguous":
        raise HTTPException(
            status_code=409,
            detail=(
                f"more than one confirmed mapping exists for concept "
                f"'{concept}'; name the sheet or source version"))
    if selection is None:
        raise HTTPException(status_code=404, detail="Mapping not found")
    _index, mapping = selection
    current_revision = int(mapping.get("revision") or 1)
    if int(body.expected_revision) != current_revision:
        # Refuse before resolving/reading the source: a stale token must not
        # mutate or even re-enter the resource path.
        raise HTTPException(
            status_code=409,
            detail=(
                f"stale mapping revision: expected "
                f"{body.expected_revision}, current {current_revision}"))
    source_binding = {}
    for raw_source in assignment.get("sources") or []:
        binding = dict(raw_source.get("binding") or {})
        if str(binding.get("sheet") or "") != str(
                mapping.get("sheet") or ""):
            continue
        mapped_version = str(mapping.get("source_version") or "")
        if mapped_version and str(
                binding.get("source_version") or "") != mapped_version:
            continue
        source_binding = binding
        break
    if not source_binding:
        raise HTTPException(
            status_code=409,
            detail="The mapping's authorized source is no longer available")
    try:
        current_source = resolve_assignment_source(
            db, current_user,
            {
                "dataset_name": source_binding.get("dataset_name"),
                "source": source_binding.get("source"),
                "external_id": source_binding.get("external_id"),
                "sheet": source_binding.get("sheet"),
                "source_version": mapping.get("source_version"),
            })
    except AssignmentResourceError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"error": exc.code, "message": str(exc)})

    try:
        executor.correct_mapping(
            run_id,
            concept=concept,
            expected_revision=body.expected_revision,
            column=body.column,
            unit=body.unit,
            corrected_by=str(current_user.id),
            current_source=current_source,
            evidence=body.evidence,
            sheet=body.sheet,
            source_version=body.source_version,
        )
    except AssignmentError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return await executor.resume(run_id)


@router.post("/{run_id}/approve/{step_id}")
async def approve_assignment_step(
    run_id: str,
    step_id: str,
    body: AssignmentApproval,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    record = executor.lifecycle.get_task(run_id) or {}
    assignment = record.get("assignment") or {}
    step = next((
        item for item in assignment.get("steps") or []
        if item.get("step_id") == step_id), None)
    if step is None:
        raise HTTPException(status_code=404, detail="Assignment step not found")
    if str((record.get("task_revision") or {}).get("authorization")
           or "").lower() == "cancelled":
        raise HTTPException(
            status_code=409,
            detail="The assignment is cancelled; approval cannot revive it")
    request = step.get("approval_request") or {}
    if not request.get("hitl_action_id"):
        raise HTTPException(
            status_code=409, detail="No prepared approval request for this step")

    action = db.query(HITLAction).filter(
        HITLAction.id == request["hitl_action_id"],
        HITLAction.workspace_id == run.get("workspace_id"),
        HITLAction.tenant_id == run.get("tenant_id"),
        HITLAction.status == HITLActionStatus.PENDING.value,
    ).first()
    if action is None:
        raise HTTPException(
            status_code=404, detail="Approval request not found")
    params = action.params or {}
    expected = {
        "run_id": run_id,
        "step_id": step_id,
        "operation_id": step.get("operation_id"),
        "payload_sha256": request.get("payload_sha256"),
        "artifact_revision": request.get("artifact_revision"),
        "authorization_revision": request.get("authorization_revision"),
    }
    for key, value in expected.items():
        if str(params.get(key) or "") != str(value or ""):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Approval binding '{key}' no longer matches the "
                    f"prepared effect"))

    user = db.query(User).filter(User.id == current_user.id).first()
    if user is None:
        raise HTTPException(status_code=403, detail="Approver not found")
    denial = intervention_service._required_role_denial(db, action, user.id)
    if denial:
        raise HTTPException(status_code=403, detail=denial)
    if not user_meets_role(user, UserRole.TEAM_LEAD):
        raise HTTPException(
            status_code=403,
            detail="Insufficient approval authority for this assignment")

    try:
        result = executor.approve_step(
            run_id, step_id, approved_by=str(current_user.id),
            note=body.note)
    except Exception as exc:  # noqa: BLE001 — approval stays pending
        raise HTTPException(status_code=409, detail=str(exc))
    if result.get("status") == "approval_refreshed":
        raise HTTPException(
            status_code=409,
            detail=(
                "The prepared effect changed; review and approve the new "
                "payload explicitly"))
    if result.get("status") == "approved":
        from datetime import datetime, timezone

        action.status = HITLActionStatus.APPROVED.value
        action.reviewed_by = str(current_user.id)
        action.reviewed_at = datetime.now(timezone.utc)
        db.commit()
        from core.assignment_planner import _is_canonical_public_citation_step

        provenance = assignment.get("provenance") or {}
        if (_is_canonical_public_citation_step(step)
                and provenance.get("started_from") == "employee_objective"
                and _answer_model_enabled(assignment)
                and provenance.get("requested_output") != "research_brief"):
            result["assignment"] = await executor.resume_from_verified_evidence(run_id)
        else:
            result["assignment"] = await executor.resume(run_id)
    return result


@router.post("/{run_id}/reconcile/{step_id}")
async def reconcile_assignment_step(
    run_id: str,
    step_id: str,
    body: AssignmentReconciliation,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Settle one uncertain external effect against durable evidence.

    ``applied`` records completion and advances; ``not_applied`` permits a
    NEW operation on the next resume; ``insufficient`` leaves the uncertain
    state intact and never resends. Human verdicts require evidence.
    ``verify_outlook`` is the scoped exception: it reads Sent Items evidence
    for the exact durable staged-invoice operation and accepts no caller
    evidence, provider reference, send or retry.
    """
    run = _scoped_run(run_id, current_user)
    executor = _executor(run)
    record = executor.lifecycle.get_task(run_id) or {}
    if str((record.get("task_revision") or {}).get("authorization")
           or "").lower() == "cancelled":
        raise HTTPException(
            status_code=409,
            detail="The assignment is cancelled; reconciliation cannot revive it")
    user = db.query(User).filter(User.id == current_user.id).first()
    if user is None or not user_meets_role(user, UserRole.TEAM_LEAD):
        raise HTTPException(
            status_code=403,
            detail="Insufficient reconciliation authority for this assignment")
    if body.verdict == "verify_outlook":
        assignment = record.get("assignment") or {}
        step = next((
            item for item in assignment.get("steps") or []
            if item.get("step_id") == step_id), None)
        operation = None
        if step is not None and step.get("operation_id"):
            operation = next((
                item for item in record.get("operations") or []
                if item.get("operation_id") == step.get("operation_id")), None)
        binding = operation.get("operation_binding") if isinstance(
            operation, Mapping) else None
        bound_actor = (
            str((binding or {}).get("account_id") or "").strip()
            if isinstance(binding, Mapping) else "")
        bound_actor = (
            bound_actor
            or str(assignment.get("employee_id") or "").strip())
        if not bound_actor or bound_actor != str(current_user.id):
            raise HTTPException(
                status_code=403,
                detail=(
                    "Only the employee bound to this mailbox operation may "
                    "verify its Outlook Sent Items evidence"))
        try:
            # Evidence, provider identity, and provider references are never
            # read from the request for this verdict: the executor probes the
            # exact durable operation with the authenticated scope.
            result = await executor.reconcile_outlook_step(
                run_id, step_id,
                actor_id=str(current_user.id),
                tenant_id=str(
                    run.get("tenant_id")
                    or assignment.get("tenant_id") or "default"),
                workspace_id=str(
                    run.get("workspace_id")
                    or assignment.get("workspace_id") or "default"),
            )
        except Exception as exc:  # noqa: BLE001 — the uncertain state stays
            raise HTTPException(status_code=409, detail=str(exc))
        if result.get("verdict") != "applied":
            return result
        result["assignment"] = await executor.resume(run_id)
        return result

    try:
        result = executor.reconcile_step(
            run_id, step_id, body.verdict,
            evidence=body.evidence,
            evidence_ref=body.evidence_ref,
            provider_ref=body.provider_ref,
        )
    except Exception as exc:  # noqa: BLE001 — keep the uncertain state
        raise HTTPException(status_code=409, detail=str(exc))
    if body.verdict == "insufficient":
        return result
    result["assignment"] = await executor.resume(run_id)
    return result


@router.post("/{run_id}/formula-guidance")
async def approve_formula_guidance(
    run_id: str,
    body: AssignmentFormulaGuidance,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Store a supervisor's scoped approval of a durable workbook calculation."""
    from core.assignment_executor import NeedsContext, _recheck_binding
    from core.assignment_plan import (
        _eligible_price_proof_identities,
        assignment_projection,
        step_by_id,
    )
    from core.audit_access import AuditAccessDenied, authoritative_actor
    from core.formula_output_contract import (
        FormulaOutputContract,
        OutputContractError,
        REVIEWED_FORMULA,
        ROLE_FREIGHT_AMOUNT,
        ROLE_REPLENISHMENT_QUANTITY,
    )
    from core.mentor_formula_guidance import build_guidance
    from core.reviewed_formula_terms import formula_category_conflict
    from core.student_learning_service import deliver_teacher_lesson, get_agent_lessons

    try:
        actor = authoritative_actor(db, current_user)
    except AuditAccessDenied as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None
    if not user_meets_role(actor, UserRole.TEAM_LEAD):
        raise HTTPException(status_code=403, detail="Only a supervisor may teach formula guidance.")
    run = _scoped_run(run_id, actor)
    workspace_id = str(run.get("workspace_id") or "").strip()
    tenant_id = str(run.get("tenant_id") or "").strip()
    if not workspace_id or not tenant_id or (
            workspace_id != (actor.workspace_id or "default")
            or tenant_id != (actor.tenant_id or "default")):
        raise HTTPException(status_code=404, detail="Assignment not found")
    executor = _executor(run)
    lifecycle = executor.lifecycle
    record = lifecycle.get_task(run_id) or {}
    assignment = record.get("assignment") or {}
    if record.get("task_version") != body.expected_task_version or assignment.get("status") == "cancelled":
        raise HTTPException(status_code=409, detail="Refresh the assignment before reviewing its formula.")
    step = step_by_id(assignment, body.source_step_id) or {}
    visible_step = step_by_id(assignment_projection(assignment), body.source_step_id) or {}
    if not visible_step.get("formula_proof") or visible_step.get("historical_result"):
        raise HTTPException(status_code=409, detail="The current step has no reviewable formula evidence.")
    binding = (step.get("inputs") or {}).get("resource_binding") or {}
    proof = (step.get("result") or {}).get("formula_proof") or {}
    resource_id = binding.get("resource_id")
    version = binding.get("source_version")
    if not resource_id or not version or version != proof.get("workbook_revision"):
        raise HTTPException(status_code=409, detail="The workbook proof is no longer bound to the source.")
    rows = (step.get("result") or {}).get("rows") or []
    category_conflict = formula_category_conflict(rows, body.category)
    if category_conflict:
        raise HTTPException(status_code=409, detail=category_conflict)
    context = {
        "workspace_id": workspace_id,
        "tenant_id": tenant_id,
        "employee_id": str(actor.id),
        "actor_id": str(actor.id),
    }
    try:
        await run_in_threadpool(_recheck_binding, binding, context)
        guidance = build_guidance(
            proof, resource_id, body.task, body.category,
            body.unit, body.maximum, body.measurement_cell,
        )
    except NeedsContext:
        raise HTTPException(status_code=409, detail="Recheck access to the current workbook before approving.") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if (lifecycle.get_task(run_id) or {}).get("task_version") != body.expected_task_version:
        raise HTTPException(status_code=409, detail="The assignment changed during review.")
    approval_projection = {
        "kind": REVIEWED_FORMULA,
        "output_role": body.output_role,
        "output_currency": body.output_currency,
        "output_unit": body.output_unit,
    }
    if body.freight_status is not None and body.output_role != ROLE_FREIGHT_AMOUNT:
        raise HTTPException(
            status_code=422,
            detail="freight_status is only valid for freight output roles.",
        )
    try:
        if body.output_role == ROLE_FREIGHT_AMOUNT:
            FormulaOutputContract.legacy_freight(approval_projection)
        elif body.output_role == ROLE_REPLENISHMENT_QUANTITY:
            FormulaOutputContract.replenishment_quantity(approval_projection)
        else:
            raise OutputContractError("Output role is not registered.")
    except OutputContractError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    agent_id = (assignment.get("provenance") or {}).get("agent_id")
    agent = db.query(AgentRegistry).filter(
        AgentRegistry.id == agent_id,
        AgentRegistry.workspace_id == workspace_id,
        AgentRegistry.tenant_id == tenant_id,
    ).with_for_update().first()
    if agent is None:
        raise HTTPException(status_code=404, detail="Employee agent not found.")
    price_record = None
    price_identity = None
    if body.price_treatment is not None or body.price_cell is not None:
        if body.task != "quote" or body.output_role != ROLE_FREIGHT_AMOUNT:
            raise HTTPException(
                status_code=422,
                detail=(
                    "price_treatment and price_cell are only valid for "
                    "quote freight guidance."),
            )
        if body.price_treatment is None or body.price_cell is None:
            raise HTTPException(
                status_code=422,
                detail=(
                    "price_treatment and price_cell must be provided "
                    "together."),
            )
        # Derive eligibility only from the raw stored applied proof, never
        # from the request or the bounded projection.
        identities = _eligible_price_proof_identities(proof)
        identity = identities.get(body.price_cell)
        if identity is None or identity.get("workbook_revision") != version:
            raise HTTPException(
                status_code=409,
                detail=(
                    "The selected price cell is not an eligible computed "
                    "same-row dependent price in the applied workbook proof."),
            )
        price_identity = {
            "resource_id": resource_id,
            "workbook_revision": version,
            "source_version": version,
            "sheet": identity["sheet"],
            "column": identity["column"],
            "formula_fingerprint": identity["formula_fingerprint"],
            "anchor_row": identity["anchor_row"],
        }
        price_record = {
            "price_treatment": body.price_treatment,
            "price_cell": body.price_cell,
            "price_proof": price_identity,
        }
    output_identity = [body.output_currency, body.output_role]
    if body.output_unit is not None:
        output_identity.append(body.output_unit)
    if body.freight_status is not None:
        output_identity.append({"freight_status": body.freight_status})
    fingerprint_parts = [guidance, *output_identity]
    if price_record is not None:
        fingerprint_parts.append(price_record)
    fingerprint = canonical_sha256(fingerprint_parts)
    base_identity = [body.output_currency, body.output_role]
    if body.output_unit is not None:
        base_identity.append(body.output_unit)
    base_fingerprint = canonical_sha256([guidance, *base_identity])
    opposite_freight_fingerprint = None
    if body.output_role == ROLE_FREIGHT_AMOUNT:
        opposite_identity = [body.output_currency, body.output_role]
        if body.output_unit is not None:
            opposite_identity.append(body.output_unit)
        if body.freight_status is None:
            opposite_identity.append({"freight_status": "estimate"})
        if price_record is not None:
            opposite_identity.append(price_record)
        opposite_freight_fingerprint = canonical_sha256(
            [guidance, *opposite_identity])
    lesson_agent_id = str(agent.id)

    def _entry_base_fingerprint(entry: Mapping[str, Any]) -> Optional[str]:
        provenance = entry.get("provenance")
        if not isinstance(provenance, Mapping):
            return None
        existing_guidance = provenance.get("guidance")
        if (provenance.get("kind") != REVIEWED_FORMULA
                or not isinstance(existing_guidance, Mapping)):
            return None
        parts: List[Any] = [
            dict(existing_guidance),
            provenance.get("output_currency"),
            provenance.get("output_role"),
        ]
        if provenance.get("output_unit") is not None:
            parts.append(provenance.get("output_unit"))
        try:
            return canonical_sha256(parts)
        except ValueError:
            return None

    def matching_lessons():
        entries = get_agent_lessons(
            db, lesson_agent_id, include_workspace=False,
            include_context_bound=True, limit=50,
            workspace_id=workspace_id)
        if opposite_freight_fingerprint is not None and any(
            not entry.get("edited_at")
            and (entry.get("provenance") or {}).get("guidance_fingerprint")
            == opposite_freight_fingerprint
            for entry in entries
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "Withdraw existing guidance before changing freight "
                    "estimate status."
                ),
            )
        # Explicit price treatment is never silently widened onto older
        # guidance or swapped for another option/price proof on the same
        # reviewed formula. The earlier guidance must be withdrawn first.
        for entry in entries:
            if entry.get("edited_at"):
                continue
            provenance = entry.get("provenance") or {}
            if provenance.get("guidance_fingerprint") == fingerprint:
                continue
            if _entry_base_fingerprint(entry) != base_fingerprint:
                continue
            raise HTTPException(
                status_code=409,
                detail=(
                    "Withdraw existing guidance before changing price "
                    "treatment or other freight guidance options."
                ),
            )
        return [
            entry for entry in entries
            if (entry.get("provenance") or {}).get("guidance_fingerprint")
            == fingerprint
        ]

    previous = matching_lessons()
    approved = next(
        (entry for entry in previous if not entry.get("edited_at")), None)
    if approved:
        delivered_status = "duplicate"
        lesson = approved
        # An earlier request may have committed this exact lesson before its
        # task settlement failed. Make it visible to the fresh scoped matcher
        # on the safe retry without writing a second lesson.
        db.commit()
    else:
        review_identity = canonical_sha256([fingerprint, [
            [entry["id"], entry.get("edited_at")] for entry in previous
        ]])
        provenance = {
            "kind": REVIEWED_FORMULA,
            "guidance": guidance,
            "guidance_fingerprint": fingerprint,
            "output_currency": body.output_currency,
            "output_role": body.output_role,
            "actor_id": str(actor.id),
            "agent_id": lesson_agent_id,
            "workspace_id": workspace_id,
            "tenant_id": tenant_id,
            "source_run_id": run_id,
            "source_step_id": body.source_step_id,
            "resource_id": resource_id,
            "source_version": version,
        }
        if body.output_unit is not None:
            provenance["output_unit"] = body.output_unit
        if body.freight_status is not None:
            provenance["freight_status"] = body.freight_status
        if price_record is not None:
            provenance["price_treatment"] = body.price_treatment
            provenance["price_cell"] = body.price_cell
            provenance["price_proof"] = copy.deepcopy(price_identity)
            provenance["price_proof_identity"] = copy.deepcopy(price_identity)
            provenance["price_formula_fingerprint"] = price_identity[
                "formula_fingerprint"]

        delivered = deliver_teacher_lesson(
            db, lesson_agent_id,
            f"Reviewed workbook formula guidance [{review_identity[:24]}]",
            topic="formula_guidance", teacher_agent_id="human_supervisor",
            context={"task": body.task, "category": body.category},
            workspace_id=workspace_id,
            provenance=provenance,
        )
        if delivered.get("status") not in ("ok", "duplicate"):
            raise HTTPException(
                status_code=409,
                detail="Formula guidance could not be saved.")
        delivered_status = delivered["status"]
        # Commit the lesson before the assignment/task settlement so a
        # failure of the latter leaves a reusable committed lesson and a
        # safe duplicate retry.
        db.commit()
        lesson = next(
            (entry for entry in matching_lessons()
             if not entry.get("edited_at")), {})

    lesson_id = lesson.get("id") if isinstance(lesson, Mapping) else None
    response: Dict[str, Any] = {
        "status": delivered_status,
        "lesson_id": lesson_id,
    }
    if price_record is not None:
        response["price_treatment"] = body.price_treatment
        response["price_cell"] = body.price_cell
        response["price_proof"] = copy.deepcopy(price_identity)
    open_questions = _open_quote_freight_questions(record)
    follow_through: Optional[Dict[str, Any]] = None
    if body.output_role == ROLE_FREIGHT_AMOUNT and lesson_id:
        if not open_questions:
            follow_through = None
        elif len(open_questions) > 1:
            follow_through = {
                "status": "refused",
                "reason": "ambiguous_quote_freight_question",
            }
        else:
            try:
                receipt = _settle_reviewed_formula_quote_freight(
                    executor, run_id,
                    expected_task_version=body.expected_task_version,
                    source_step_id=body.source_step_id,
                    resource_id=resource_id,
                    source_version=version,
                    lesson=lesson,
                    rationale=(
                        f"Apply approved workbook formula guidance lesson "
                        f"{lesson_id} to quote freight"),
                )
            except _FormulaFollowThroughRefused as exc:
                if exc.reason == "stale_task_version":
                    raise HTTPException(
                        status_code=409,
                        detail="The assignment changed during review.",
                    ) from None
                follow_through = {
                    "status": "refused",
                    "reason": exc.reason,
                    "message": exc.message,
                }
            except TaskLifecycleError as exc:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": "formula_followthrough_conflict",
                        "message": (
                            "Formula guidance was saved, but the assignment "
                            "changed before it could be applied; retry is "
                            "safe."),
                        "lesson_id": lesson_id,
                    },
                ) from exc
            else:
                question_id = str(receipt.get("question_id") or "")
                fact = receipt.get("fact") if isinstance(
                    receipt.get("fact"), Mapping) else {}
                audit_receipt = {
                    "kind": "formula_guidance_followthrough",
                    "rationale": (
                        f"Approved workbook formula lesson {lesson_id} "
                        f"resolved quote_freight question {question_id}"),
                    "question_id": question_id,
                    "resolved_question_ids": [question_id],
                    "lesson_id": lesson_id,
                    "lesson_revision": receipt.get("lesson_revision"),
                    "fact_id": "freight",
                    "authority_ref": fact.get("authority_ref"),
                    "value": fact.get("value"),
                    "currency": (
                        (fact.get("validity") or {}).get("currency")
                        if isinstance(fact.get("validity"), Mapping) else None
                    ),
                    "source_refs": copy.deepcopy(
                        receipt.get("source_refs") or []),
                    "source_run_id": run_id,
                    "source_step_id": body.source_step_id,
                    "resource_id": resource_id,
                    "source_version": version,
                    "approved_by": str(actor.id),
                    "resolution": receipt.get("resolution"),
                }
                try:
                    executor.lifecycle.runs.append_decision(
                        run_id, audit_receipt)
                except Exception as exc:  # noqa: BLE001 — facts stay durable
                    logger.warning(
                        "assignment %s: formula follow-through audit receipt "
                        "not appended: %s", run_id, exc)
                continuation_rounds: List[Dict[str, Any]] = []
                continuation_error = None
                try:
                    await executor.resume(run_id)
                    continuation_rounds = (
                        await _continue_employee_after_answer(
                            executor, run_id, actor, db))
                except Exception as exc:  # noqa: BLE001 — settlement durable
                    continuation_error = f"{type(exc).__name__}: {exc}"
                    logger.warning(
                        "assignment %s: formula follow-through continuation "
                        "failed: %s", run_id, exc)
                projection = executor.status(run_id)
                follow_through = {
                    "status": "resolved",
                    "question_id": question_id,
                    "lesson_id": lesson_id,
                    "lesson_revision": receipt.get("lesson_revision"),
                    "fact": copy.deepcopy(fact),
                    "resolution": receipt.get("resolution"),
                    "source_refs": copy.deepcopy(
                        receipt.get("source_refs") or []),
                    "continuation_rounds": continuation_rounds,
                }
                if continuation_error:
                    follow_through["continuation_error"] = continuation_error
                response.update({
                    "follow_through": follow_through,
                    "resolved_question_ids": [question_id],
                    "question_id": question_id,
                    "receipt": audit_receipt,
                    "continuation_rounds": continuation_rounds,
                    "assignment": projection,
                })
                return response
    if follow_through is not None:
        response["follow_through"] = follow_through
    return response


class _FormulaCandidateRefused(Exception):
    """The selected formula candidate no longer matches current task state."""


def _formula_candidate_selection(record, assignment, body):
    from core.assignment_plan import assignment_projection, step_by_id

    if (record.get("task_version") != body.expected_task_version
            or str(assignment.get("status") or "").lower() == "cancelled"
            or str((record.get("task_revision") or {}).get("authorization")
                   or "").lower() == "cancelled"):
        raise _FormulaCandidateRefused()
    questions = [
        question for question in _open_quote_freight_questions(record)
        if question.get("question_id") == body.question_id
    ]
    if len(questions) != 1:
        raise _FormulaCandidateRefused()
    inputs = questions[0].get("inputs")
    if (not isinstance(inputs, Mapping)
            or inputs.get("answer_contract") != "quote_freight_amount_v1"
            or inputs.get("source_step_id") != body.source_step_id):
        raise _FormulaCandidateRefused()
    if _quote_freight_already_accepted(assignment):
        raise _FormulaCandidateRefused()
    projection = assignment_projection(assignment)
    step = step_by_id(assignment, body.source_step_id) or {}
    visible = step_by_id(projection, body.source_step_id) or {}
    result = step.get("result")
    if (step.get("status") != "applied"
            or step.get("historical_result")
            or not visible or visible.get("historical_result")
            or not isinstance(result, Mapping)):
        raise _FormulaCandidateRefused()
    evidence = _quote_freight_formula_candidates(assignment, projection)
    if (not isinstance(evidence, Mapping)
            or evidence.get("source_step_id") != body.source_step_id
            or evidence.get("source_version") != inputs.get("source_version")
            or not isinstance(evidence.get("formula_candidates"), list)):
        raise _FormulaCandidateRefused()
    matches = [
        dict(item) for item in evidence["formula_candidates"]
        if isinstance(item, Mapping) and item.get("cell") == body.cell
    ]
    if len(matches) != 1:
        raise _FormulaCandidateRefused()
    candidate = matches[0]
    persisted = [
        dict(item) for item in inputs.get("formula_candidates") or []
        if isinstance(item, Mapping)
    ]
    if candidate not in persisted:
        raise _FormulaCandidateRefused()
    step_inputs = step.get("inputs")
    binding = (
        step_inputs.get("resource_binding")
        if isinstance(step_inputs, Mapping) else None
    )
    if not isinstance(binding, Mapping):
        raise _FormulaCandidateRefused()
    resource_id = str(binding.get("resource_id") or "")
    version = str(binding.get("source_version") or "")
    if (not resource_id or not version
            or version != evidence.get("source_version")):
        raise _FormulaCandidateRefused()
    existing = result.get("formula_proof")
    if existing:
        provenance = (
            existing.get("provenance") if isinstance(existing, Mapping) else None
        )
        if (not isinstance(provenance, Mapping)
                or not provenance.get("selected_by")
                or provenance.get("question_id") != body.question_id):
            raise _FormulaCandidateRefused()
    return {
        "candidate": candidate,
        "binding": binding,
        "resource_id": resource_id,
        "version": version,
    }


def _formula_candidate_cell_position(cell: Any) -> tuple[int, int]:
    """Parse one strict Excel A1 reference as (row, one-based column)."""
    from openpyxl.utils.cell import (
        column_index_from_string,
        coordinate_from_string,
    )

    if not isinstance(cell, str) or not cell:
        raise ValueError("cell must be a strict Excel A1 reference")
    try:
        column_letters, row_value = coordinate_from_string(cell)
    except (TypeError, ValueError):
        raise ValueError("cell must be a strict Excel A1 reference") from None
    row_text = str(row_value)
    if (
        not row_text.isdigit()
        or row_text.startswith("0")
        or cell != f"{column_letters}{row_text}"
    ):
        raise ValueError("cell must be a strict Excel A1 reference")
    try:
        row_number = int(row_text)
        column_position = column_index_from_string(column_letters)
    except (TypeError, ValueError):
        raise ValueError("cell must be a strict Excel A1 reference") from None
    if (not 1 <= row_number <= 1048576
            or not 1 <= column_position <= 16384):
        raise ValueError("cell must be a strict Excel A1 reference")
    return row_number, column_position


async def _connected_formula_proof(
    resolved, row_number, column_position, context=None,
):
    from core.assignment_formula_evidence import (
        connected_workbook_formula_evidence,
    )
    if (str((resolved or {}).get("source") or "").strip().lower() in {
            "upload", "manual_upload"} and context is not None):
        return await connected_workbook_formula_evidence(
            resolved, row_number, column_position, context=context)
    return await connected_workbook_formula_evidence(
        resolved, row_number, column_position)


@router.post("/{run_id}/formula-candidate")
async def select_formula_candidate(
    run_id: str,
    body: AssignmentFormulaCandidate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Record one supervisor-selected same-row formula as independent proof."""
    from core.assignment_executor import NeedsContext, _recheck_binding
    from core.assignment_formula_evidence import FormulaEvidenceError
    from core.assignment_plan import step_by_id
    from core.audit_access import AuditAccessDenied, authoritative_actor

    refused = HTTPException(
        status_code=409,
        detail="Refresh the assignment before selecting a formula candidate.",
    )
    try:
        actor = authoritative_actor(db, current_user)
    except AuditAccessDenied as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.message) from None
    if not user_meets_role(actor, UserRole.TEAM_LEAD):
        raise HTTPException(
            status_code=403,
            detail="Only a supervisor may select a formula candidate.",
        )
    run = _scoped_run(run_id, actor)
    workspace_id = str(run.get("workspace_id") or "").strip()
    tenant_id = str(run.get("tenant_id") or "").strip()
    if not workspace_id or not tenant_id or (
            workspace_id != (actor.workspace_id or "default")
            or tenant_id != (actor.tenant_id or "default")):
        raise HTTPException(status_code=404, detail="Assignment not found")
    executor = _executor(run)
    lifecycle = executor.lifecycle
    record = lifecycle.get_task(run_id) or {}
    assignment = record.get("assignment") or {}
    try:
        selected = _formula_candidate_selection(record, assignment, body)
    except _FormulaCandidateRefused:
        raise refused from None
    context = {
        "workspace_id": workspace_id,
        "tenant_id": tenant_id,
        "employee_id": str(actor.id),
        "actor_id": str(actor.id),
    }
    try:
        row_number, column_position = _formula_candidate_cell_position(
            selected["candidate"]["cell"])
    except ValueError:
        raise refused from None
    try:
        resolved = await run_in_threadpool(
            _recheck_binding, selected["binding"], context)
        if str(resolved.get("source") or "").strip().lower() in {
                "upload", "manual_upload"}:
            independent = await _connected_formula_proof(
                resolved, row_number, column_position, context=context)
        else:
            independent = await _connected_formula_proof(
                resolved, row_number, column_position)
    except (FormulaEvidenceError, NeedsContext):
        raise refused from None
    qualified_cell = (
        f"{selected['candidate']['sheet']}!{selected['candidate']['cell']}")
    if (not isinstance(independent, Mapping)
            or independent.get("cell") != qualified_cell
            or independent.get("workbook_revision") != selected["version"]):
        raise refused
    stored_proof = copy.deepcopy(dict(independent))
    provenance = (
        dict(stored_proof.get("provenance"))
        if isinstance(stored_proof.get("provenance"), Mapping) else {}
    )
    provenance.update({
        "kind": "formula_candidate_selection",
        "selected_by": str(actor.id),
        "actor_id": str(actor.id),
        "question_id": body.question_id,
        "source_step_id": body.source_step_id,
        "cell": selected["candidate"]["cell"],
        "resource_id": selected["resource_id"],
        "source_version": selected["version"],
    })
    stored_proof["provenance"] = provenance

    def compute(record, assignment):
        fresh = _formula_candidate_selection(record, assignment, body)
        fresh_qualified_cell = (
            f"{fresh['candidate']['sheet']}!{fresh['candidate']['cell']}")
        if (stored_proof.get("cell") != fresh_qualified_cell
                or stored_proof.get("workbook_revision") != fresh["version"]):
            raise _FormulaCandidateRefused()
        new_assignment = copy.deepcopy(assignment)
        target = step_by_id(new_assignment, body.source_step_id)
        result = copy.deepcopy(dict(target.get("result") or {}))
        result["formula_proof"] = copy.deepcopy(stored_proof)
        target["result"] = result
        return new_assignment, {
            "formula_proof": copy.deepcopy(stored_proof),
            "question_id": body.question_id,
            "cell": selected["candidate"]["cell"],
        }

    try:
        receipt = lifecycle.mutate_assignment_and_task(
            run_id, compute,
            rationale="Record selected workbook formula candidate for review")
    except (_FormulaCandidateRefused, TaskLifecycleError):
        raise refused from None
    return {
        "status": "selected",
        "formula_proof": receipt.get("formula_proof", stored_proof),
        "question_id": receipt.get("question_id", body.question_id),
        "cell": receipt.get("cell", selected["candidate"]["cell"]),
        "assignment": executor.status(run_id),
    }


# ---------------------------------------------------------------------------
# Invoice commitment review
#
# The only source is the published result packet of one exact, applied
# ``invoice.wait_for_reply`` step. These routes never read or write a mail
# provider, never send/pay/settle, and never accept a reply body, operation id
# or reply id as a source lookup. A reviewer records a verdict against the
# published operation + reply identity; corrections append revisions.
# ---------------------------------------------------------------------------

_INVOICE_REPLY_OPERATION = "invoice.wait_for_reply"
_INVOICE_COMMITMENT_FIELD = "invoice_commitments"
_INVOICE_COMMITMENT_SCHEMA = "atom-invoice-commitment-1"
_INVOICE_COMMITMENT_VERDICTS = frozenset(
    {"confirmed", "no_commitment", "unclear"})


class _InvoiceCommitmentConflict(Exception):
    """A scoped source/revision conflict, mapped to its HTTP status."""

    def __init__(self, detail: Any, *, status_code: int = 409):
        super().__init__(str(detail))
        self.detail = detail
        self.status_code = status_code


def _invoice_commitment_fail(
    detail: Any, *, status_code: int = 409,
) -> None:
    raise _InvoiceCommitmentConflict(detail, status_code=status_code)


def _invoice_reply_text(
    value: Any, field: str, *, required: bool = False,
) -> Optional[str]:
    """Read one identity exactly; never coerce or fall back to another id."""
    if value is None:
        if required:
            _invoice_commitment_fail(
                f"invoice reply evidence is missing {field}")
        return None
    if type(value) is not str:
        _invoice_commitment_fail(
            f"invoice reply evidence {field} must be an exact string")
    if not value:
        if required:
            _invoice_commitment_fail(
                f"invoice reply evidence is missing {field}")
        return None
    return value


def _invoice_reply_require_false(
    packet: Mapping[str, Any], field: str,
) -> None:
    if packet.get(field) is not False:
        _invoice_commitment_fail(
            f"invoice reply evidence must record {field}=false")


def _invoice_commitment_packet(
    record: Mapping[str, Any], step_id: str,
) -> Dict[str, Any]:
    """Derive the published source packet for one verified invoice reply.

    The step must be the exact applied ``invoice.wait_for_reply`` retrieve step
    and its ``evidence_refs`` must carry one unique, complete, verified typed
    item bound to the applied ``invoice.send_reminder`` predecessor that the
    step depends on. Every value is read from the fresh durable lifecycle
    record; the caller supplies no source identity.
    """
    assignment = record.get("assignment")
    if not isinstance(assignment, Mapping):
        _invoice_commitment_fail("Assignment plan not found", status_code=404)
    steps = assignment.get("steps")
    if not isinstance(steps, list):
        _invoice_commitment_fail("Assignment step not found", status_code=404)
    matches = [
        item for item in steps
        if isinstance(item, Mapping) and item.get("step_id") == step_id
    ]
    if not matches:
        _invoice_commitment_fail("Assignment step not found", status_code=404)
    if len(matches) != 1:
        _invoice_commitment_fail("Assignment step identity is ambiguous")
    step = matches[0]
    if step.get("adapter") != _INVOICE_REPLY_OPERATION:
        _invoice_commitment_fail(
            "Step is not an invoice.wait_for_reply operation")
    if step.get("operation_type") != "retrieve":
        _invoice_commitment_fail(
            "Step is not an invoice.wait_for_reply retrieve operation")
    if step.get("status") != "applied":
        _invoice_commitment_fail(
            "invoice.wait_for_reply step is not applied")

    reply_operation_id = _invoice_reply_text(
        step.get("operation_id"), "step operation_id", required=True)
    operations = record.get("operations")
    if not isinstance(operations, list):
        _invoice_commitment_fail(
            "Source operation not found", status_code=404)
    operation_matches = [
        item for item in operations
        if isinstance(item, Mapping)
        and item.get("operation_id") == reply_operation_id
    ]
    if not operation_matches:
        _invoice_commitment_fail(
            "Source operation not found", status_code=404)
    if len(operation_matches) != 1:
        _invoice_commitment_fail("Source operation identity is ambiguous")
    operation = operation_matches[0]
    if operation.get("adapter") != _INVOICE_REPLY_OPERATION:
        _invoice_commitment_fail(
            "Source operation is not an invoice.wait_for_reply operation")
    if operation.get("operation_type") != "retrieve":
        _invoice_commitment_fail(
            "Source operation is not a retrieve operation")
    if operation.get("status") != "applied":
        _invoice_commitment_fail("Source operation is not applied")

    result = step.get("result")
    if not isinstance(result, Mapping):
        _invoice_commitment_fail(
            "invoice.wait_for_reply result is missing")

    evidence = step.get("evidence_refs")
    if not isinstance(evidence, list) or len(evidence) != 1:
        _invoice_commitment_fail(
            "invoice reply evidence is not unique")
    typed = evidence[0]
    if not isinstance(typed, Mapping):
        _invoice_commitment_fail(
            "invoice reply evidence is not typed")
    if typed.get("kind") != "invoice_reply":
        _invoice_commitment_fail(
            "invoice reply evidence has the wrong type")
    if typed.get("verified") is not True:
        _invoice_commitment_fail(
            "invoice reply evidence is not verified")
    if typed.get("reply_seen") is not True:
        _invoice_commitment_fail(
            "invoice reply evidence did not record a seen reply")
    for field in ("commitment", "payment", "settled", "send_performed"):
        _invoice_reply_require_false(typed, field)

    dispatch_operation_id = _invoice_reply_text(
        typed.get("operation_id"), "evidence operation_id", required=True)
    if dispatch_operation_id == reply_operation_id:
        _invoice_commitment_fail(
            "invoice reply evidence does not name a distinct dispatch "
            "operation")
    correlation_id = _invoice_reply_text(
        typed.get("correlation_id"), "evidence correlation_id",
        required=True)
    if correlation_id != f"invoice-reply:{dispatch_operation_id}":
        _invoice_commitment_fail(
            "invoice reply evidence correlation is not bound to the "
            "dispatch operation")
    message_id = _invoice_reply_text(
        typed.get("message_id"), "evidence message_id", required=True)
    reply_message_id = _invoice_reply_text(
        typed.get("reply_message_id"), "evidence reply_message_id",
        required=True)
    if message_id == reply_message_id:
        _invoice_commitment_fail(
            "invoice reply evidence does not name distinct sent and reply "
            "messages")
    invoice_id = _invoice_reply_text(
        typed.get("invoice_id"), "evidence invoice_id", required=True)
    if not invoice_id.strip():
        _invoice_commitment_fail(
            "invoice reply evidence is missing invoice_id")
    conversation_id = _invoice_reply_text(
        typed.get("conversation_id"), "evidence conversation_id",
        required=True)
    if not conversation_id.strip():
        _invoice_commitment_fail(
            "invoice reply evidence is missing conversation_id")
    reply_sender = _invoice_reply_text(
        typed.get("reply_sender"), "evidence reply_sender", required=True)
    if not reply_sender.strip():
        _invoice_commitment_fail(
            "invoice reply evidence is missing reply_sender")

    depends_on = step.get("depends_on")
    if not isinstance(depends_on, list):
        _invoice_commitment_fail(
            "invoice.wait_for_reply step has no predecessor")
    predecessor_matches = [
        item for item in steps
        if isinstance(item, Mapping)
        and item.get("operation_id") == dispatch_operation_id
    ]
    if not predecessor_matches:
        _invoice_commitment_fail(
            "Invoice reply dispatch step not found", status_code=404)
    if len(predecessor_matches) != 1:
        _invoice_commitment_fail(
            "Invoice reply dispatch step identity is ambiguous")
    predecessor = predecessor_matches[0]
    if predecessor.get("adapter") != "invoice.send_reminder":
        _invoice_commitment_fail(
            "Invoice reply evidence does not point to an "
            "invoice.send_reminder step")
    if predecessor.get("operation_type") != "outbound":
        _invoice_commitment_fail(
            "Invoice reply evidence does not point to an outbound step")
    if predecessor.get("status") != "applied":
        _invoice_commitment_fail(
            "Invoice reply dispatch step is not applied")
    if predecessor.get("step_id") not in depends_on:
        _invoice_commitment_fail(
            "invoice.wait_for_reply step does not depend on the reply "
            "dispatch step")

    dispatch_matches = [
        item for item in operations
        if isinstance(item, Mapping)
        and item.get("operation_id") == dispatch_operation_id
    ]
    if not dispatch_matches:
        _invoice_commitment_fail(
            "Invoice reply dispatch operation not found", status_code=404)
    if len(dispatch_matches) != 1:
        _invoice_commitment_fail(
            "Invoice reply dispatch operation identity is ambiguous")
    dispatch_operation = dispatch_matches[0]
    if dispatch_operation.get("adapter") != "invoice.send_reminder":
        _invoice_commitment_fail(
            "Invoice reply dispatch operation is not an "
            "invoice.send_reminder operation")
    if dispatch_operation.get("operation_type") != "outbound":
        _invoice_commitment_fail(
            "Invoice reply dispatch operation is not outbound")
    if dispatch_operation.get("status") != "applied":
        _invoice_commitment_fail(
            "Invoice reply dispatch operation is not applied")

    verification = result.get("verification")
    if not isinstance(verification, Mapping) \
            or verification.get("status") != "verified":
        _invoice_commitment_fail(
            "invoice reply verification is not verified")
    coverage = verification.get("coverage")
    if not isinstance(coverage, Mapping) \
            or coverage.get("complete") is not True \
            or coverage.get("truncated") is not False:
        _invoice_commitment_fail(
            "invoice reply verification is not complete")

    source = {
        "operation_id": dispatch_operation_id,
        "reply_operation_id": reply_operation_id,
        "correlation_id": correlation_id,
        "reply_message_id": reply_message_id,
        "message_id": message_id,
        "draft_id": _invoice_reply_text(
            typed.get("draft_id"), "evidence draft_id"),
        "reply_sender": reply_sender,
        "invoice_id": invoice_id,
        "invoice_number": _invoice_reply_text(
            typed.get("invoice_number"), "evidence invoice_number"),
        "conversation_id": conversation_id,
        "evidence_kind": "invoice_reply",
    }
    return {"step": step, "operation": operation, "source": source}


def _invoice_commitment_revisions(
    assignment: Mapping[str, Any], step_id: str,
) -> List[Dict[str, Any]]:
    """Read one step's append-only revisions and verify their integrity."""
    store = assignment.get(_INVOICE_COMMITMENT_FIELD)
    if store is None:
        return []
    if not isinstance(store, Mapping) \
            or store.get("schema") != _INVOICE_COMMITMENT_SCHEMA:
        _invoice_commitment_fail(
            "Invoice commitment history is malformed")
    revisions = store.get("revisions")
    if not isinstance(revisions, list):
        _invoice_commitment_fail(
            "Invoice commitment history is malformed")
    selected: List[Dict[str, Any]] = []
    for raw in revisions:
        if not isinstance(raw, Mapping):
            _invoice_commitment_fail(
                "Invoice commitment history is malformed")
        raw_step_id = raw.get("step_id")
        revision = raw.get("revision")
        if type(raw_step_id) is not str or not raw_step_id:
            _invoice_commitment_fail(
                "Invoice commitment history is malformed")
        if type(revision) is not int or revision < 1:
            _invoice_commitment_fail(
                "Invoice commitment history is malformed")
        if raw.get("verdict") not in _INVOICE_COMMITMENT_VERDICTS:
            _invoice_commitment_fail(
                "Invoice commitment history is malformed")
        if type(raw.get("reviewed_by")) is not str \
                or not raw.get("reviewed_by"):
            _invoice_commitment_fail(
                "Invoice commitment history is malformed")
        if type(raw.get("reviewed_at")) is not str \
                or not raw.get("reviewed_at"):
            _invoice_commitment_fail(
                "Invoice commitment history is malformed")
        if not isinstance(raw.get("source"), Mapping):
            _invoice_commitment_fail(
                "Invoice commitment history is malformed")
        if raw_step_id == step_id:
            selected.append(dict(raw))
    for index, item in enumerate(selected, start=1):
        if item.get("revision") != index:
            _invoice_commitment_fail(
                "Invoice commitment revisions are not contiguous")
    return selected


def _invoice_commitment_require_not_cancelled(
    record: Mapping[str, Any],
    run: Optional[Mapping[str, Any]] = None,
) -> None:
    authorization = (record.get("task_revision") or {}).get("authorization")
    if isinstance(authorization, str) \
            and authorization.lower() == "cancelled":
        _invoice_commitment_fail(
            "The assignment is cancelled; an invoice commitment cannot "
            "change")
    assignment = record.get("assignment")
    if isinstance(assignment, Mapping) \
            and str(assignment.get("status") or "").lower() == "cancelled":
        _invoice_commitment_fail(
            "The assignment is cancelled; an invoice commitment cannot "
            "change")
    if isinstance(run, Mapping) \
            and str(run.get("status") or "").lower() == "cancelled":
        _invoice_commitment_fail(
            "The assignment is cancelled; an invoice commitment cannot "
            "change")


def _invoice_commitment_reviewer(
    run: Mapping[str, Any], current_user: User, db: Session,
) -> User:
    """Re-read the active, workspace-scoped reviewer and require authority."""
    workspace_id = str(
        run.get("workspace_id") or current_user.workspace_id or "default")
    tenant_id = str(
        run.get("tenant_id") or current_user.tenant_id or "default")
    if (current_user.workspace_id or "default") != workspace_id \
            or (current_user.tenant_id or "default") != tenant_id:
        raise HTTPException(
            status_code=403,
            detail="The assignment belongs to a different workspace")
    user = db.query(User).filter(User.id == current_user.id).first()
    if user is None:
        raise HTTPException(status_code=403, detail="Reviewer not found")
    if getattr(user, "is_active", True) is False:
        raise HTTPException(status_code=403, detail="Reviewer is not active")
    if (user.workspace_id or "default") != workspace_id \
            or (user.tenant_id or "default") != tenant_id:
        raise HTTPException(
            status_code=403,
            detail="The reviewer is outside the assignment workspace")
    if not user_meets_role(user, UserRole.TEAM_LEAD):
        raise HTTPException(
            status_code=403,
            detail="Insufficient invoice commitment authority for this "
                   "assignment")
    return user


def _invoice_commitment_validate_body(
    body: "InvoiceCommitmentWrite",
) -> tuple:
    """Strictly validate the request without coercing any value."""
    expected_revision = body.expected_revision
    if type(expected_revision) is not int or expected_revision < 0:
        raise HTTPException(
            status_code=422,
            detail=(
                "expected_revision must be an exact non-negative integer"))
    verdict = body.verdict
    if type(verdict) is not str \
            or verdict not in _INVOICE_COMMITMENT_VERDICTS:
        raise HTTPException(
            status_code=422,
            detail=(
                "verdict must be one of: confirmed, no_commitment, unclear"))

    if body.reason is None:
        reason = None
    elif type(body.reason) is not str:
        raise HTTPException(
            status_code=422, detail="reason must be an exact string")
    else:
        reason = body.reason.strip() or None

    commitment_date = body.commitment_date
    if commitment_date is not None and type(commitment_date) is not str:
        raise HTTPException(
            status_code=422,
            detail="commitment_date must be an exact date string")
    if verdict == "confirmed":
        if not commitment_date or not commitment_date.strip():
            raise HTTPException(
                status_code=422,
                detail=(
                    "commitment_date is required for a confirmed "
                    "commitment"))
        try:
            normalized_date = datetime.strptime(
                commitment_date.strip(), "%Y-%m-%d").date().isoformat()
        except ValueError:
            raise HTTPException(
                status_code=422,
                detail="commitment_date must be YYYY-MM-DD")
    else:
        if commitment_date not in (None, ""):
            raise HTTPException(
                status_code=422,
                detail=(
                    "commitment_date is only valid for a confirmed "
                    "commitment"))
        normalized_date = None

    expected_reply_id = body.expected_reply_id
    if expected_reply_id is not None:
        if type(expected_reply_id) is not str \
                or not expected_reply_id.strip():
            raise HTTPException(
                status_code=422,
                detail="expected_reply_id must be an exact non-empty string")
    return (
        expected_revision, verdict, normalized_date, reason,
        expected_reply_id,
    )


def _invoice_commitment_assert_recorded_source(
    packet: Mapping[str, Any], history: List[Dict[str, Any]],
) -> None:
    """Keep every revision bound to the one published operation/reply pair."""
    source = packet["source"]
    for item in history:
        recorded = item.get("source")
        if recorded.get("operation_id") != source["operation_id"] \
                or recorded.get("reply_operation_id") \
                != source["reply_operation_id"] \
                or recorded.get("reply_message_id") \
                != source["reply_message_id"]:
            _invoice_commitment_fail(
                "The published invoice reply no longer matches the recorded "
                "commitment source")


def _invoice_commitment_write_check(
    record: Mapping[str, Any],
    assignment: Mapping[str, Any],
    step_id: str,
    *,
    expected_revision: int,
    reason: Optional[str],
    expected_reply_id: Optional[str],
) -> tuple:
    """Validate the fresh source and revision contract inside the CAS."""
    packet = _invoice_commitment_packet(record, step_id)
    history = _invoice_commitment_revisions(assignment, step_id)
    _invoice_commitment_assert_recorded_source(packet, history)
    current_revision = history[-1]["revision"] if history else 0
    if expected_revision != current_revision:
        _invoice_commitment_fail(
            f"stale invoice commitment revision: expected "
            f"{expected_revision}, current {current_revision}")
    if current_revision and not reason:
        _invoice_commitment_fail(
            "A reason is required to correct an invoice commitment")
    if expected_reply_id is not None \
            and expected_reply_id != packet["source"]["reply_message_id"]:
        _invoice_commitment_fail(
            "The published invoice reply no longer matches the expected "
            "reply identity")
    return packet, history


@router.get("/{run_id}/invoice-commitment/{step_id}")
async def read_invoice_commitment(
    run_id: str,
    step_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Read the current review and append-only history for one step.

    The run is resolved through the authenticated workspace/tenant scope, the
    reviewer is re-read and authorized, and the source is revalidated against
    the fresh durable lifecycle before any revision is returned.
    """
    run = _scoped_run(run_id, current_user)
    _invoice_commitment_reviewer(run, current_user, db)
    executor = _executor(run)
    record = executor.lifecycle.get_task(run_id) or {}
    try:
        _invoice_commitment_require_not_cancelled(record, run)
        packet = _invoice_commitment_packet(record, step_id)
        history = _invoice_commitment_revisions(
            record.get("assignment") or {}, step_id)
        _invoice_commitment_assert_recorded_source(packet, history)
    except _InvoiceCommitmentConflict as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail)
    current = history[-1] if history else None
    return {
        "run_id": run_id,
        "step_id": step_id,
        "revision": current.get("revision") if current else 0,
        "current": current,
        "history": history,
    }


@router.put("/{run_id}/invoice-commitment/{step_id}")
async def write_invoice_commitment(
    run_id: str,
    step_id: str,
    body: InvoiceCommitmentWrite,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Append one reviewed commitment verdict to a verified invoice reply.

    ``expected_revision`` is required (``0`` only for the first revision and
    the exact current revision for a correction). Corrections also require a
    reason. ``confirmed`` requires an explicit ``YYYY-MM-DD`` date. The
    published operation/reply identity is captured with the reviewer and UTC
    timestamp in an append-only revision; no provider is read or written.
    """
    run = _scoped_run(run_id, current_user)
    reviewer = _invoice_commitment_reviewer(run, current_user, db)
    executor = _executor(run)
    record = executor.lifecycle.get_task(run_id) or {}
    try:
        _invoice_commitment_require_not_cancelled(record, run)
    except _InvoiceCommitmentConflict as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail)

    (
        expected_revision, verdict, commitment_date, reason,
        expected_reply_id,
    ) = _invoice_commitment_validate_body(body)

    # A clean pre-check gives the caller the right 404/409 without entering
    # the CAS; the same check runs again against the fresh record inside it.
    try:
        _invoice_commitment_write_check(
            record, record.get("assignment") or {}, step_id,
            expected_revision=expected_revision,
            reason=reason,
            expected_reply_id=expected_reply_id)
    except _InvoiceCommitmentConflict as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail)

    reviewer_id = str(reviewer.id)

    def compute(record, assignment):
        packet, history = _invoice_commitment_write_check(
            record, assignment, step_id,
            expected_revision=expected_revision,
            reason=reason,
            expected_reply_id=expected_reply_id)
        entry = {
            "kind": "invoice_commitment",
            "revision": history[-1]["revision"] + 1 if history else 1,
            "step_id": step_id,
            "verdict": verdict,
            "commitment_date": commitment_date,
            "reason": reason,
            "reviewed_by": reviewer_id,
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
            "operation_id": packet["source"]["operation_id"],
            "reply_operation_id": packet["source"]["reply_operation_id"],
            "reply_message_id": packet["source"]["reply_message_id"],
            "source": copy.deepcopy(packet["source"]),
        }
        new_assignment = copy.deepcopy(assignment)
        store = new_assignment.get(_INVOICE_COMMITMENT_FIELD)
        if store is None:
            store = {
                "schema": _INVOICE_COMMITMENT_SCHEMA,
                "revisions": [],
            }
        elif not isinstance(store, Mapping):
            _invoice_commitment_fail(
                "Invoice commitment history is malformed")
        else:
            store = copy.deepcopy(dict(store))
        revisions = store.get("revisions")
        if not isinstance(revisions, list):
            _invoice_commitment_fail(
                "Invoice commitment history is malformed")
        revisions.append(entry)
        store["revisions"] = revisions
        new_assignment[_INVOICE_COMMITMENT_FIELD] = store
        return new_assignment, {
            "revision": entry["revision"],
            "current": entry,
            "history": history + [entry],
        }

    try:
        result = executor.lifecycle.mutate_assignment_and_task(
            run_id, compute,
            rationale="invoice commitment reviewed")
    except _InvoiceCommitmentConflict as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail)
    except Exception as exc:  # noqa: BLE001 — durable state remains
        raise HTTPException(status_code=409, detail=str(exc))
    return {
        "run_id": run_id,
        "step_id": step_id,
        "revision": result["revision"],
        "current": result["current"],
        "history": result["history"],
    }
