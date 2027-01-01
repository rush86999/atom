"""Reference-bound learning from conversations.

This module is the bounded successor to the local-core teaching system. It
does NOT add a second knowledge store: candidates and their review history
are append-only ``ConversationEvent`` rows, resource identity reuses the
assignment catalog/binding contract, and accepted lessons are written through
``student_learning_service.journal_standing_lesson_entry``.

The three questions stay separate:

1. reference resolution — which resource did the speaker mean?
2. evidence sufficiency — does that resource actually support the claim?
3. teaching authority — is this speaker/statement allowed to become guidance?

A resolved attachment is not automatically correct evidence, and an
authorized speaker can still be ambiguous. ``resolve_reference_edges`` only
answers (1); ``derive_dependencies`` and ``candidate_readiness`` answer (2)
and (3) and keep the candidate blocked until the user confirms the missing
pieces.
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from core.orm_transaction_ownership import caller_has_orm_writes
from core.assignment_plan import canonical_sha256
from core.employee_money_terms import (
    ROLE_CURRENCY,
    ROLE_FREIGHT_AMOUNT,
    ROLE_GROSS_MARGIN,
    ROLE_TAX_AMOUNT,
    ROLE_TAX_EXEMPTION,
    ROLE_TAX_RATE,
    TermContractError,
    validate_role_value,
)

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "conversation-learning-1"

SOURCE_KIND_EMAIL = "email"
SOURCE_KIND_NATIVE_CHAT = "native_chat"
SOURCE_KINDS = {SOURCE_KIND_EMAIL, SOURCE_KIND_NATIVE_CHAT}

REFERENCE_RELATIONS = {
    "attachment",
    "reply",
    "supersedes",
    "example",
    "calculation_input",
    "method_reference",
    "policy_reference",
    "context",
}

RESOLUTION_STATUSES = {
    "resolved",
    "ambiguous",
    "missing",
    "access_denied",
    "stale",
    "incomplete",
    "conflicting",
    "not_applicable",
}

DEPENDENCY_STATUSES = {
    "resolved",
    "ambiguous",
    "missing",
    "access_denied",
    "stale",
    "incomplete",
    "conflicting",
    "not_applicable",
}

METHOD_STATUSES = {
    "explicit",
    "example_only",
    "partially_inferred",
    "unresolved",
    # A promoted conversation lesson may be pure guidance (style, protocol,
    # preference, approach). It has no executable arithmetic method; the
    # absence of a method is intentional, not an unresolved calculation.
    "not_applicable",
}

CANDIDATE_STATUSES = {
    "draft",
    "needs_clarification",
    "review_ready",
    "confirmed",
    "promoted",
    "rejected",
    "invalidated",
}

_LEARNING_EVENT_KINDS = {
    "learning_candidate_created",
    "learning_candidate_revised",
    "learning_candidate_dependency_resolved",
    "learning_candidate_confirmed",
    "learning_candidate_promoted",
    "learning_candidate_rejected",
    "learning_candidate_invalidated",
}

_WORKBOOK_SUFFIXES = (
    ".xlsx", ".xlsm", ".xlsb", ".xls", ".csv", ".tsv", ".parquet",
)
_DOCUMENT_SUFFIXES = (
    ".pdf", ".docx", ".doc", ".pptx", ".ppt", ".txt", ".md", ".eml",
)

_ATTACHMENT_RE = re.compile(
    r"\b(attached|attachment|attachments|enclosed)\b", re.IGNORECASE)
_PREVIOUS_RE = re.compile(
    r"\b(previous|earlier|last)\s+(message|email|workbook|file|spreadsheet|"
    r"attachment)\b", re.IGNORECASE)
_METHOD_RE = re.compile(
    r"\b(same|usual|standard|approved)\s+(approach|method|way|calculation|"
    r"formula|process)\b|\blike\s+last\s+time\b|\bdo\s+it\s+like\b",
    re.IGNORECASE)
_SUPERSEDES_RE = re.compile(
    r"\b(supersedes?|revised|updated|newest|new\s+version|latest\s+version)\b",
    re.IGNORECASE)
_EXAMPLE_RE = re.compile(
    r"\b(for\s+example|e\.g\.|example|sample)\b", re.IGNORECASE)
_POLICY_RE = re.compile(
    r"\b(approved|current|official|standing)\s+"
    r"(rates?|prices?|schedule|policy|method)\b", re.IGNORECASE)
_QUOTE_SPLIT_RE = re.compile(
    r"(?im)^(?:-{2,}\s*original message\s*-{2,}|on .+ wrote:|from:\s+.+)$")
_PERMISSION_EXPANSION_RE = re.compile(
    r"\b(?:grant|give|allow|enable)\b.{0,60}\b(?:admin|administrator|root|"
    r"superuser|access|permission|approval)\b|"
    r"\b(?:disable|bypass|skip)\b.{0,60}\b(?:approval|review|policy|"
    r"security|guard)\b",
    re.IGNORECASE | re.DOTALL)


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _bounded(value: Any, limit: int = 2000) -> str:
    return " ".join(str(value or "").split())[:limit]


def _norm(value: Any) -> str:
    return " ".join(
        re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).split())


# Commercial terms are a CLOSED vocabulary. These are semantic roles, not a
# free-form key/value bag: an arbitrary key could silently become money
# authority the user never taught. The canonical spellings map directly to
# the roles the employee money-term consumer already understands.
_COMMERCIAL_TERM_ROLES = {
    "currency": ROLE_CURRENCY,
    "freight": ROLE_FREIGHT_AMOUNT,
    "gross_margin": ROLE_GROSS_MARGIN,
    "tax_rate": ROLE_TAX_RATE,
    "tax_amount": ROLE_TAX_AMOUNT,
    "tax_basis": ROLE_TAX_EXEMPTION,
}
# Only money amounts carry an optional unit. A rate, an exemption decision and
# the currency term itself have no currency field of their own.
_COMMERCIAL_MONEY_TERMS = {"freight", "tax_amount"}
# ``service_unit_price`` is not an untyped money alias: it has no entry in
# _COMMERCIAL_TERM_ROLES or employee_money_terms.TERM_ROLE_ALIASES and is
# accepted only through its own closed, typed record below.
_SERVICE_UNIT_PRICE_TERM = "service_unit_price"
_SERVICE_UNIT_PRICE_FIELDS = {"value", "currency", "unit"}
_SERVICE_UNIT_PRICE_VALUE_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)?$")
_SERVICE_UNIT_RE = re.compile(r"^[a-z][a-z0-9_-]*(?: [a-z0-9_-]+)*$")
_ISO_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_SERVICE_UNIT_TEXT_LIMIT = 40
_COMMERCIAL_TERM_FIELDS = {"value", "currency"}
_COMMERCIAL_TERM_LIMIT = len(_COMMERCIAL_TERM_ROLES) + 1
_COMMERCIAL_TEXT_LIMIT = 80
# Reject exponent bombs before formatting a Decimal into a giant string.
_COMMERCIAL_EXPONENT_LIMIT = 30


def _bounded_commercial_value(term: str, role: str, value: Any) -> str:
    """Validate one scalar against its existing money-term role."""
    if value is None:
        raise ValueError(f"commercial_term_value_invalid:{term}")
    if isinstance(value, (dict, list, tuple, set)):
        raise ValueError(f"commercial_term_value_invalid:{term}")
    if isinstance(value, bool) and role != ROLE_TAX_EXEMPTION:
        # False is a legitimate exemption value in the existing contract;
        # True is not. Booleans never stand in for money/rate/currency.
        raise ValueError(f"commercial_term_value_invalid:{term}")
    if len(str(value)) > _COMMERCIAL_TEXT_LIMIT:
        raise ValueError(f"commercial_term_value_too_long:{term}")
    try:
        validated = validate_role_value(role, value)
    except TermContractError as exc:
        raise ValueError(f"commercial_term_invalid:{term}:{exc}") from exc
    if isinstance(validated, Decimal):
        # employee_money_terms already refuses NaN/Infinity; this bound keeps
        # the persisted record small and refuses exponent-bomb inputs
        # (including zero with an extreme negative exponent).
        if abs(validated.adjusted()) > _COMMERCIAL_EXPONENT_LIMIT:
            raise ValueError(f"commercial_term_value_out_of_range:{term}")
        text = format(validated, "f")
        if len(text) > _COMMERCIAL_TEXT_LIMIT:
            raise ValueError(f"commercial_term_value_too_long:{term}")
        return text
    return str(validated)


def _normalize_service_unit_price(record: Any) -> Dict[str, str]:
    """Admit the typed price record; no field is inferred from aliases."""
    key = _SERVICE_UNIT_PRICE_TERM
    if not isinstance(record, Mapping) or not record:
        raise ValueError(f"commercial_term_record_required:{key}")
    fields = {str(field) for field in record}
    unsupported = sorted(fields - _SERVICE_UNIT_PRICE_FIELDS)
    if unsupported:
        raise ValueError(
            f"commercial_term_field_unsupported:{key}:{unsupported[0]}")
    if "value" not in record:
        raise ValueError(f"commercial_term_value_required:{key}")
    raw_value = record.get("value")
    if not isinstance(raw_value, str):
        raise ValueError(f"commercial_term_value_invalid:{key}")
    text = raw_value.strip()
    if (not text or len(text) > _COMMERCIAL_TEXT_LIMIT
            or not _SERVICE_UNIT_PRICE_VALUE_RE.fullmatch(text)):
        raise ValueError(f"commercial_term_value_invalid:{key}")
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"commercial_term_value_invalid:{key}") from exc
    if not number.is_finite():
        raise ValueError(f"commercial_term_value_invalid:{key}")
    if number <= 0:
        raise ValueError(f"commercial_term_value_not_positive:{key}")
    if abs(number.adjusted()) > _COMMERCIAL_EXPONENT_LIMIT:
        raise ValueError(f"commercial_term_value_out_of_range:{key}")
    value = format(number, "f")
    if len(value) > _COMMERCIAL_TEXT_LIMIT:
        raise ValueError(f"commercial_term_value_too_long:{key}")
    raw_currency = record.get("currency")
    if raw_currency is None or (
            isinstance(raw_currency, str) and not raw_currency.strip()):
        raise ValueError(f"commercial_term_currency_required:{key}")
    if not isinstance(raw_currency, str):
        raise ValueError(f"commercial_term_currency_invalid:{key}")
    currency = raw_currency.strip().upper()
    if not _ISO_CURRENCY_RE.fullmatch(currency):
        raise ValueError(f"commercial_term_currency_invalid:{key}")
    raw_unit = record.get("unit")
    if raw_unit is None or (
            isinstance(raw_unit, str) and not raw_unit.strip()):
        raise ValueError(f"commercial_term_service_unit_required:{key}")
    if not isinstance(raw_unit, str):
        raise ValueError(f"commercial_term_service_unit_invalid:{key}")
    service_unit = " ".join(raw_unit.strip().lower().split())
    if (len(service_unit) > _SERVICE_UNIT_TEXT_LIMIT
            or not _SERVICE_UNIT_RE.fullmatch(service_unit)):
        raise ValueError(f"commercial_term_service_unit_invalid:{key}")
    return {
        "value": value,
        "currency": currency,
        "unit": service_unit,
    }


def normalize_commercial_terms(raw: Any) -> Dict[str, Dict[str, str]]:
    """Validate a proposed commercial-term mapping.

    Accepted shape::

        {"freight": {"value": "12.50", "currency": "USD"},
         "tax_rate": {"value": "0.20"}}

    Each canonical key accepts a bounded record
    whose only fields are ``value`` and (for money) ``currency``. Provenance,
    formulas, validity windows and role overrides are deliberately refused:
    the reviewed candidate, its source provenance and the existing
    employee_money_terms contract are the only authority for a term.
    The single typed exception is ``service_unit_price``: it uses its own
    closed ``value``/``currency``/``unit`` record and is never
    resolved through a generic role or alias.
    """
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ValueError("commercial_terms_must_be_mapping")
    if len(raw) > _COMMERCIAL_TERM_LIMIT:
        raise ValueError("commercial_terms_too_many")
    normalized: Dict[str, Dict[str, str]] = {}
    for raw_key, record in raw.items():
        key = str(raw_key or "").strip().lower()
        if key == _SERVICE_UNIT_PRICE_TERM:
            normalized[key] = _normalize_service_unit_price(record)
            continue
        role = _COMMERCIAL_TERM_ROLES.get(key)
        if role is None:
            raise ValueError(f"commercial_term_unsupported:{key or raw_key}")
        if not isinstance(record, Mapping) or not record:
            raise ValueError(f"commercial_term_record_required:{key}")
        fields = {str(field) for field in record}
        unsupported = sorted(fields - _COMMERCIAL_TERM_FIELDS)
        if unsupported:
            raise ValueError(
                f"commercial_term_field_unsupported:{key}:{unsupported[0]}")
        if "value" not in record:
            raise ValueError(f"commercial_term_value_required:{key}")
        value = _bounded_commercial_value(key, role, record.get("value"))
        term: Dict[str, str] = {"value": value}
        if "currency" in record:
            if key not in _COMMERCIAL_MONEY_TERMS:
                raise ValueError(f"commercial_term_currency_not_allowed:{key}")
            term["currency"] = _bounded_commercial_value(
                key, ROLE_CURRENCY, record.get("currency"))
        normalized[key] = term
    return normalized


def split_authored_quoted(body: str) -> Tuple[str, str]:
    """Split an email body into authored and quoted text.

    Quoted text is never teaching authority. The split is deliberately
    conservative: a reply header or a ``>`` block starts the quoted tail.
    """
    text = str(body or "").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        return "", ""
    match = _QUOTE_SPLIT_RE.search(text)
    if match:
        authored = text[:match.start()].strip()
        quoted = text[match.start():].strip()
        return authored, quoted
    lines = text.splitlines()
    authored_lines: List[str] = []
    quoted_lines: List[str] = []
    in_quote = False
    for line in lines:
        if line.lstrip().startswith(">"):
            in_quote = True
            quoted_lines.append(line.lstrip()[1:].lstrip())
        elif in_quote and not line.strip():
            quoted_lines.append("")
        elif in_quote:
            quoted_lines.append(line)
        else:
            authored_lines.append(line)
    return "\n".join(authored_lines).strip(), "\n".join(quoted_lines).strip()


class AttachmentEvidence(BaseModel):
    attachment_id: str
    provider: str = ""
    message_id: str = ""
    filename: str = ""
    content_type: str = ""
    size: int = 0
    sha256: str = ""
    resource_id: Optional[str] = None
    ingestion_status: str = "unknown"
    inline: bool = False


class MessageEvidence(BaseModel):
    message_id: str
    provider: str = ""
    source_kind: str = SOURCE_KIND_EMAIL
    role: str = ""
    revision: str = ""
    content_sha256: str = ""
    mailbox_owner: str = ""
    sender: str = ""
    recipients: List[str] = Field(default_factory=list)
    cc: List[str] = Field(default_factory=list)
    sent_at: str = ""
    received_at: str = ""
    body: str = ""
    authored_segments: List[str] = Field(default_factory=list)
    quoted_segments: List[str] = Field(default_factory=list)
    attachments: List[AttachmentEvidence] = Field(default_factory=list)
    reply_to_message_id: str = ""
    references: List[str] = Field(default_factory=list)
    source_access_status: str = "available"

    @model_validator(mode="after")
    def _derive_segments(self):
        if (not self.authored_segments and self.body
                and not (self.source_kind == SOURCE_KIND_NATIVE_CHAT
                         and self.role != "user")):
            authored, quoted = split_authored_quoted(self.body)
            self.authored_segments = [authored] if authored else []
            if not self.quoted_segments and quoted:
                self.quoted_segments = [quoted]
        if not self.content_sha256 and self.body:
            self.content_sha256 = hashlib.sha256(
                self.body.encode("utf-8")).hexdigest()
        if not self.revision and self.content_sha256:
            self.revision = self.content_sha256[:16]
        return self

    @property
    def authored_text(self) -> str:
        return "\n".join(self.authored_segments).strip()

    @property
    def quoted_text(self) -> str:
        return "\n".join(self.quoted_segments).strip()


class ResourceBinding(BaseModel):
    resource_id: str
    document_id: str = ""
    dataset_name: str = ""
    source: str = ""
    source_kind: str = ""
    external_id: str = ""
    original_file_name: str = ""
    representation: str = ""
    source_version: str = ""
    sheet: str = ""
    locator: Dict[str, Any] = Field(default_factory=dict)
    columns: List[str] = Field(default_factory=list)
    numeric_columns: List[str] = Field(default_factory=list)
    row_count: Optional[int] = None
    coverage: Dict[str, Any] = Field(default_factory=dict)
    access_scope: Dict[str, Any] = Field(default_factory=dict)
    workspace_id: str = ""
    tenant_id: str = ""
    status: str = "active"
    internal_fixture: bool = False

    @classmethod
    def from_source(cls, source: Dict[str, Any]) -> "ResourceBinding":
        from core.assignment_resources import resource_binding

        return cls.model_validate(resource_binding(source))

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump(mode="json")


class ReferenceEdge(BaseModel):
    edge_id: str = ""
    origin_message_id: str
    origin_span: str = ""
    reference_text: str
    relation: str = "context"
    resolution_status: str = "missing"
    target_binding: Optional[ResourceBinding] = None
    candidates: List[ResourceBinding] = Field(default_factory=list)
    resolution_basis: Optional[str] = None
    confirmed_by: Optional[str] = None
    detail: str = ""

    @model_validator(mode="after")
    def _defaults(self):
        if self.relation not in REFERENCE_RELATIONS:
            self.relation = "context"
        if self.resolution_status not in RESOLUTION_STATUSES:
            self.resolution_status = "missing"
        if not self.edge_id:
            self.edge_id = edge_key(self)
        return self


def edge_key(edge: ReferenceEdge | Dict[str, Any]) -> str:
    if isinstance(edge, ReferenceEdge):
        message_id = edge.origin_message_id
        span = edge.origin_span
        relation = edge.relation
        text = edge.reference_text
    else:
        message_id = str(edge.get("origin_message_id") or "")
        span = str(edge.get("origin_span") or "")
        relation = str(edge.get("relation") or "context")
        text = str(edge.get("reference_text") or "")
    raw = f"{message_id}|{span}|{relation}|{_norm(text)}"
    return "ref-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class EvidenceCoverage(BaseModel):
    messages_known: bool = True
    messages_truncated: bool = False
    attachments_complete: bool = True
    resources_known: bool = True
    source_access: str = "available"
    message_count: int = 0
    messages_loaded: int = 0
    max_reference_depth: int = 1
    depth_reached: int = 0
    message_limit: int = 200
    resource_limit: int = 400
    cycles_detected: List[str] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)


class ConversationEvidence(BaseModel):
    schema_version: str = SCHEMA_VERSION
    workspace_id: str
    tenant_id: str = ""
    account_id: str = ""
    source_kind: str = SOURCE_KIND_EMAIL
    source_scope: str = "workspace"
    source_revision: str = ""
    thread_id: str
    messages: List[MessageEvidence] = Field(default_factory=list)
    resources: List[ResourceBinding] = Field(default_factory=list)
    references: List[ReferenceEdge] = Field(default_factory=list)
    coverage: EvidenceCoverage = Field(default_factory=EvidenceCoverage)
    built_at: str = Field(default_factory=_now_iso)


class MethodInput(BaseModel):
    concept: str
    column: str = ""
    unit: str = ""
    unit_required: bool = True
    required: bool = True


class MethodSpec(BaseModel):
    intended_outcome: str = ""
    operation: str = ""
    inputs: List[MethodInput] = Field(default_factory=list)
    output_unit: str = ""
    transformation: str = ""
    decision_conditions: List[Dict[str, Any]] = Field(default_factory=list)
    exceptions: List[Dict[str, Any]] = Field(default_factory=list)
    required_evidence: List[str] = Field(default_factory=list)
    output_requirements: Dict[str, Any] = Field(default_factory=dict)
    assumptions: List[str] = Field(default_factory=list)
    rounding: Dict[str, Any] = Field(default_factory=dict)


class LearningDependency(BaseModel):
    dependency_id: str
    kind: str
    required: bool = True
    status: str = "missing"
    binding: Optional[ResourceBinding] = None
    question: str = ""
    detail: str = ""
    edge_id: str = ""
    concept: str = ""

    @model_validator(mode="after")
    def _defaults(self):
        if self.status not in DEPENDENCY_STATUSES:
            self.status = "missing"
        if not self.dependency_id:
            raw = f"{self.kind}|{self.status}|{self.question}"
            self.dependency_id = "dep-" + hashlib.sha256(
                raw.encode("utf-8")).hexdigest()[:16]
        return self


class EmailSourceCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: str = Field(min_length=1, max_length=200)
    revision: str = Field(min_length=1, max_length=200)
    excerpt: str = Field(min_length=1, max_length=500)


class EmailSourceBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_revision: str = Field(min_length=1, max_length=200)
    citations: List[EmailSourceCitation] = Field(min_length=1, max_length=2)


class LearningCandidate(BaseModel):
    schema_version: str = SCHEMA_VERSION
    candidate_id: str
    workspace_id: str
    tenant_id: str = ""
    agent_id: str
    source_kind: str = SOURCE_KIND_EMAIL
    source_scope: str = "workspace"
    source_owner_id: str = ""
    source_revision: str = ""
    thread_id: str
    proposed_lesson: str
    intended_outcome: str = ""
    applies_to: List[str] = Field(default_factory=list)
    context: Dict[str, Any] = Field(default_factory=dict)
    # Artifact/communication teaching travels on the same candidate so a
    # promoted conversation lesson reaches the artifact lanes, not only the
    # chat prompt. These are optional; pure guidance lessons omit them.
    format_spec: Dict[str, Any] = Field(default_factory=dict)
    conditions: Dict[str, Any] = Field(default_factory=dict)
    decision_options: List[str] = Field(default_factory=list)
    # Optional reviewed commercial terms. Empty on legacy candidates and on
    # ordinary lessons; only the canonical keys in normalize_commercial_terms
    # are ever stored here.
    commercial_terms: Dict[str, Any] = Field(default_factory=dict)
    method: MethodSpec = Field(default_factory=MethodSpec)
    method_status: str = "unresolved"
    dependencies: List[LearningDependency] = Field(default_factory=list)
    references: List[ReferenceEdge] = Field(default_factory=list)
    evidence_message_ids: List[str] = Field(default_factory=list)
    evidence_resource_ids: List[str] = Field(default_factory=list)
    evidence_coverage: Dict[str, Any] = Field(default_factory=dict)
    authority_message_id: str = ""
    authority_excerpt: str = ""
    exact_authority_revision: str = ""
    # Optional reviewed email citation binding, validated at create time and
    # revalidated against the authorized thread before review/promotion.
    email_source_binding: Dict[str, Any] = Field(default_factory=dict)
    status: str = "draft"
    revision: int = 1
    digest: str = ""
    created_by: str = ""
    created_at: str = Field(default_factory=_now_iso)
    confirmed_by: Optional[str] = None
    confirmed_revision: Optional[int] = None
    confirmed_digest: Optional[str] = None
    rejected_by: Optional[str] = None
    rejected_reason: str = ""
    promoted_entry_id: Optional[str] = None
    invalidated_reason: str = ""

    @model_validator(mode="after")
    def _defaults(self):
        if self.method_status not in METHOD_STATUSES:
            self.method_status = "unresolved"
        if self.status not in CANDIDATE_STATUSES:
            self.status = "draft"
        return self

    def review_payload(self) -> Dict[str, Any]:
        return review_payload(self)


def _method_is_empty(method: MethodSpec) -> bool:
    """True when the candidate carries no executable/partial method at all."""
    return not any((
        method.intended_outcome,
        method.operation,
        method.inputs,
        method.output_unit,
        method.transformation,
        method.decision_conditions,
        method.exceptions,
        method.required_evidence,
        method.output_requirements,
        method.assumptions,
        method.rounding,
    ))


def _pure_commercial_terms(candidate: LearningCandidate) -> bool:
    """A terms-only lesson: structured terms and no arithmetic method."""
    return bool(candidate.commercial_terms) and _method_is_empty(candidate.method)


def _effective_method_status(candidate: LearningCandidate) -> str:
    """Terms-only lessons are guidance, not an unresolved calculation."""
    if (
        candidate.method_status in ("", "unresolved")
        and _pure_commercial_terms(candidate)
    ):
        return "not_applicable"
    return candidate.method_status


# ---------------------------------------------------------------------------
# Reference resolution
# ---------------------------------------------------------------------------

def _scope_column(column, value: str):
    """Match the explicit scope, treating NULL as the default scope."""
    if str(value or "default") == "default":
        return or_(column == value, column.is_(None))
    return column == value


def _in_scope(resource: ResourceBinding, workspace_id: str,
              tenant_id: str) -> bool:
    scope = resource.access_scope or {}
    resource_workspace = (
        resource.workspace_id or scope.get("workspace_id") or "")
    resource_tenant = resource.tenant_id or scope.get("tenant_id") or ""
    if resource_workspace and str(resource_workspace) != str(workspace_id):
        return False
    if resource_tenant and str(resource_tenant) != str(tenant_id):
        return False
    return True


def _resource_unavailable_reason(resource: ResourceBinding) -> Optional[str]:
    if str(resource.status or "active") not in ("active", "current"):
        return "stale"
    coverage = resource.coverage or {}
    if coverage.get("known") is False or coverage.get("truncated") is True:
        return "incomplete"
    if not str(resource.source_version or "").strip():
        return "incomplete"
    return None


def _candidate_payload(resource: ResourceBinding) -> Dict[str, Any]:
    return {
        "resource_id": resource.resource_id,
        "dataset_name": resource.dataset_name,
        "original_file_name": resource.original_file_name,
        "sheet": resource.sheet,
        "locator": resource.locator,
        "source_version": resource.source_version,
        "status": resource.status,
        "workspace_id": resource.workspace_id,
        "tenant_id": resource.tenant_id,
    }


def _find_by_attachment(
    attachment: AttachmentEvidence,
    catalog: Sequence[ResourceBinding],
) -> List[ResourceBinding]:
    """All catalog rows matching an attachment identity.

    Provider ids win; a filename is only a name, so every same-name catalog
    row is returned and the caller must treat more than one as ambiguous.
    """
    external = f"{attachment.message_id}:{attachment.attachment_id}"
    exact: List[ResourceBinding] = []
    for resource in catalog:
        if attachment.resource_id and str(resource.resource_id) == str(
                attachment.resource_id):
            exact.append(resource)
        elif str(resource.external_id or "") == external:
            exact.append(resource)
    if exact:
        return exact
    return [
        resource for resource in catalog
        if attachment.filename
        and _norm(resource.original_file_name) == _norm(attachment.filename)
    ]


def _attachment_candidates(
    attachments: Sequence[AttachmentEvidence],
    catalog: Sequence[ResourceBinding],
    *,
    workspace_id: str,
    tenant_id: str,
) -> List[ResourceBinding]:
    out: List[ResourceBinding] = []
    for attachment in attachments:
        for resource in _find_by_attachment(attachment, catalog):
            if _in_scope(resource, workspace_id, tenant_id):
                out.append(resource)
    return out


def _named_matches(
    text: str,
    catalog: Sequence[ResourceBinding],
) -> List[ResourceBinding]:
    """Exact identity mentions only.

    Punctuation is part of an identifier: ``rates-2026.xlsx`` is not the same
    name as ``rates 2026.xlsx``. Fuzzy similarity is deliberately absent —
    an uncertain name stays unresolved rather than silently binding.
    """
    lowered = str(text or "").lower()
    file_tokens = re.findall(
        r"[^\s/\\]+\.(?:xlsx|xlsm|xlsb|xls|csv|tsv|parquet|pdf|docx?)"
        r"(?![\w])", lowered, re.IGNORECASE)
    out: List[ResourceBinding] = []
    if file_tokens:
        # A filename mention is a file identity, not a sheet-name cue. The
        # punctuation must match exactly; no fuzzy fallback.
        for resource in catalog:
            name = str(resource.original_file_name or "").strip().lower()
            if name and name in file_tokens:
                out.append(resource)
        return out
    for resource in catalog:
        names = [
            resource.resource_id,
            resource.external_id,
            resource.dataset_name,
            resource.sheet,
        ]
        for name in names:
            value = str(name or "").strip()
            if not value:
                continue
            pattern = re.compile(
                rf"(?<![A-Za-z0-9]){re.escape(value.lower())}"
                rf"(?![A-Za-z0-9])", re.IGNORECASE)
            if pattern.search(lowered):
                out.append(resource)
                break
    return out


def _set_edge(
    edge: ReferenceEdge,
    *,
    status: str,
    binding: Optional[ResourceBinding] = None,
    candidates: Optional[Sequence[ResourceBinding]] = None,
    basis: Optional[str] = None,
    detail: str = "",
    confirmed_by: Optional[str] = None,
) -> ReferenceEdge:
    edge.resolution_status = status
    edge.target_binding = binding
    edge.candidates = list(candidates or [])
    edge.resolution_basis = basis
    edge.detail = _bounded(detail, 500)
    edge.confirmed_by = confirmed_by
    return edge


def _resolve_named_edge(
    edge: ReferenceEdge,
    catalog: Sequence[ResourceBinding],
    *,
    workspace_id: str,
    tenant_id: str,
) -> ReferenceEdge:
    matches = _named_matches(edge.reference_text, catalog)
    if not matches:
        return _set_edge(
            edge, status="missing", basis="no_catalog_match",
            detail="No catalog resource matches the reference text.")
    in_scope = [r for r in matches if _in_scope(r, workspace_id, tenant_id)]
    if not in_scope:
        return _set_edge(
            edge, status="access_denied", basis="outside_authenticated_scope",
            candidates=[], detail="The referenced resource is outside the "
            "requesting user's workspace/tenant scope.")
    active = [r for r in in_scope if str(r.status or "active") == "active"]
    pool = active or in_scope
    distinct = {str(r.resource_id): r for r in pool}
    if len(distinct) > 1:
        return _set_edge(
            edge, status="ambiguous", basis="multiple_catalog_matches",
            candidates=list(distinct.values()),
            detail="More than one active resource matches this reference.")
    resource = next(iter(distinct.values()))
    unavailable = _resource_unavailable_reason(resource)
    if unavailable:
        return _set_edge(
            edge, status=unavailable, binding=resource,
            basis="catalog_match_unavailable",
            detail="The matched resource is not usable as current evidence.")
    return _set_edge(
        edge, status="resolved", binding=resource,
        basis="catalog_exact_name",
        detail="Resolved by exact catalog name inside the authenticated scope.")


def _resolve_attachment_edge(
    edge: ReferenceEdge,
    message: MessageEvidence,
    messages: Sequence[MessageEvidence],
    catalog: Sequence[ResourceBinding],
    *,
    workspace_id: str,
    tenant_id: str,
) -> ReferenceEdge:
    text_norm = _norm(edge.reference_text)
    origin_attachments = list(message.attachments)
    if any(token in text_norm for token in ("previous", "earlier", "last")):
        prior: List[AttachmentEvidence] = []
        for item in messages:
            if item.message_id == message.message_id:
                break
            prior.extend(item.attachments)
        origin_attachments = prior
    named = [
        item for item in origin_attachments
        if _norm(item.filename) and _norm(item.filename) in text_norm
    ]
    attachments = named or origin_attachments
    if not attachments:
        return _set_edge(
            edge, status="missing", basis="no_attachment_in_message",
            detail="The message names an attachment but carries none.")
    resources = _attachment_candidates(
        attachments, catalog, workspace_id=workspace_id, tenant_id=tenant_id)
    distinct = {str(r.resource_id): r for r in resources}
    if len(distinct) > 1:
        return _set_edge(
            edge, status="ambiguous", basis="multiple_attachments",
            candidates=list(distinct.values()),
            detail="More than one attachment could be the referent.")
    if not distinct:
        # An attachment that was never materialized into the catalog is not
        # evidence. It stays incomplete with a concrete next step.
        return _set_edge(
            edge, status="incomplete", basis="attachment_not_materialized",
            detail="The attachment exists in the message but has no catalog "
                   "binding; materialize it before using it as evidence.")
    resource = next(iter(distinct.values()))
    unavailable = _resource_unavailable_reason(resource)
    if unavailable:
        return _set_edge(
            edge, status=unavailable, binding=resource,
            basis="attachment_unavailable",
            detail="The attached resource is not usable as current evidence.")
    return _set_edge(
        edge, status="resolved", binding=resource,
        basis="provider_attachment_id",
        detail="Resolved through the provider attachment identity.")


def _resolve_previous_edge(
    edge: ReferenceEdge,
    message: MessageEvidence,
    messages: Sequence[MessageEvidence],
    catalog: Sequence[ResourceBinding],
    *,
    workspace_id: str,
    tenant_id: str,
) -> ReferenceEdge:
    prior_messages = []
    for item in messages:
        if item.message_id == message.message_id:
            break
        prior_messages.append(item)
    attachments = [a for item in prior_messages for a in item.attachments]
    resources = _attachment_candidates(
        attachments, catalog, workspace_id=workspace_id, tenant_id=tenant_id)
    for item in prior_messages:
        for resource in _named_matches(item.authored_text, catalog):
            if _in_scope(resource, workspace_id, tenant_id):
                resources.append(resource)
    distinct = {str(r.resource_id): r for r in resources}
    if len(distinct) == 1:
        resource = next(iter(distinct.values()))
        unavailable = _resource_unavailable_reason(resource)
        if unavailable:
            return _set_edge(
                edge, status=unavailable, binding=resource,
                basis="thread_prior_resource_unavailable",
                detail="The prior resource is no longer current.")
        return _set_edge(
            edge, status="resolved", binding=resource,
            basis="thread_prior_resource",
            detail="Resolved to the only prior resource in the thread.")
    if len(distinct) > 1:
        return _set_edge(
            edge, status="ambiguous", basis="multiple_prior_resources",
            candidates=list(distinct.values()),
            detail="More than one prior resource could be the referent.")
    return _set_edge(
        edge, status="missing", basis="no_prior_resource",
        detail="No prior workbook or attachment exists in this thread.")


def _resolve_edge(
    edge: ReferenceEdge,
    message: MessageEvidence,
    messages: Sequence[MessageEvidence],
    catalog: Sequence[ResourceBinding],
    *,
    workspace_id: str,
    tenant_id: str,
    confirmed_targets: Dict[str, str],
) -> ReferenceEdge:
    confirmed = (
        confirmed_targets.get(edge.edge_id)
        or confirmed_targets.get(edge_key(edge))
    )
    if confirmed:
        target = next(
            (r for r in catalog if str(r.resource_id) == str(confirmed)),
            None)
        if target is None:
            return _set_edge(
                edge, status="missing", basis="confirmed_target_not_found",
                detail="The confirmed resource no longer exists.")
        if not _in_scope(target, workspace_id, tenant_id):
            return _set_edge(
                edge, status="access_denied",
                basis="confirmed_target_outside_scope",
                detail="The confirmed resource is outside the authenticated "
                       "scope.")
        unavailable = _resource_unavailable_reason(target)
        if unavailable:
            return _set_edge(
                edge, status=unavailable, binding=target,
                basis="confirmed_target_unavailable",
                detail="The confirmed resource is not current evidence.")
        return _set_edge(
            edge, status="resolved", binding=target,
            basis="user_confirmed", confirmed_by="user",
            detail="Resolved by explicit user confirmation.")

    if edge.relation in ("example", "supersedes",
                         "calculation_input", "policy_reference"):
        named = _resolve_named_edge(
            edge, catalog, workspace_id=workspace_id, tenant_id=tenant_id)
        if named.resolution_status != "missing":
            return named
        if message.attachments:
            resolved = _resolve_attachment_edge(
                edge, message, messages, catalog,
                workspace_id=workspace_id, tenant_id=tenant_id)
            if resolved.resolution_status != "missing":
                return resolved
        if any(token in _norm(edge.reference_text)
               for token in ("previous", "earlier", "last")):
            return _resolve_previous_edge(
                edge, message, messages, catalog,
                workspace_id=workspace_id, tenant_id=tenant_id)
        return named

    if edge.relation == "attachment":
        if message.attachments:
            resolved = _resolve_attachment_edge(
                edge, message, messages, catalog,
                workspace_id=workspace_id, tenant_id=tenant_id)
            if resolved.resolution_status != "missing":
                return resolved
        if any(token in _norm(edge.reference_text)
               for token in ("previous", "earlier", "last")):
            return _resolve_previous_edge(
                edge, message, messages, catalog,
                workspace_id=workspace_id, tenant_id=tenant_id)
        return _resolve_named_edge(
            edge, catalog, workspace_id=workspace_id, tenant_id=tenant_id)

    if edge.relation == "method_reference":
        return _set_edge(
            edge, status="missing", basis="method_not_established",
            detail="A method reference is not executable until the user "
                   "confirms which method and resource it means.")

    return _resolve_named_edge(
        edge, catalog, workspace_id=workspace_id, tenant_id=tenant_id)


def _detect_message_edges(message: MessageEvidence) -> List[ReferenceEdge]:
    text = message.authored_text
    if not text:
        return []
    edges: List[ReferenceEdge] = []

    def add(pattern: re.Pattern, relation: str) -> None:
        for match in pattern.finditer(text):
            edges.append(ReferenceEdge(
                origin_message_id=message.message_id,
                origin_span=f"{match.start()}:{match.end()}",
                reference_text=match.group(0),
                relation=relation,
            ))

    add(_ATTACHMENT_RE, "attachment")
    add(_PREVIOUS_RE, "attachment")
    add(_METHOD_RE, "method_reference")
    add(_SUPERSEDES_RE, "supersedes")
    add(_EXAMPLE_RE, "example")
    add(_POLICY_RE, "policy_reference")
    # Deduplicate by relation + normalized text + span.
    seen: set = set()
    out: List[ReferenceEdge] = []
    for edge in edges:
        key = (edge.relation, _norm(edge.reference_text), edge.origin_span)
        if key in seen:
            continue
        seen.add(key)
        out.append(edge)
    return out


def resolve_reference_edges(
    evidence: ConversationEvidence,
    catalog: Sequence[ResourceBinding | Dict[str, Any]],
    *,
    confirmed_targets: Optional[Dict[str, str]] = None,
) -> ConversationEvidence:
    """Resolve authored references against the authorized catalog.

    Order is identity-first: provider attachment ids, exact catalog refs,
    exact names inside the authenticated scope, then contextual candidates.
    Ambiguity is never resolved by recency or similarity.
    """
    resources = [
        item if isinstance(item, ResourceBinding)
        else ResourceBinding.model_validate(item)
        for item in (catalog or [])
    ]
    targets = dict(confirmed_targets or {})
    messages = list(evidence.messages)
    edges: List[ReferenceEdge] = []
    for message in messages:
        detected = _detect_message_edges(message)
        # Named catalog resources are explicit identity mentions. They are
        # added as edges so the review can show the exact binding.
        for resource in _named_matches(message.authored_text, resources):
            for name in (
                resource.original_file_name,
                resource.dataset_name,
                resource.sheet,
            ):
                if not name:
                    continue
                pattern = re.compile(
                    rf"(?<![A-Za-z0-9]){re.escape(str(name))}"
                    rf"(?![A-Za-z0-9])", re.IGNORECASE)
                match = pattern.search(message.authored_text)
                if match:
                    detected.append(ReferenceEdge(
                        origin_message_id=message.message_id,
                        origin_span=f"{match.start()}:{match.end()}",
                        reference_text=match.group(0),
                        relation="calculation_input",
                    ))
                    break
        # Resolve in message order; prior resources are visible to later
        # messages through the already-built message list.
        for edge in detected:
            edges.append(_resolve_edge(
                edge, message, messages, resources,
                workspace_id=evidence.workspace_id,
                tenant_id=evidence.tenant_id or evidence.workspace_id,
                confirmed_targets=targets,
            ))
    # A repeated reference to the same resource is not a conflict; two
    # different targets for the same normalized reference are.
    grouped: Dict[Tuple[str, str], List[ReferenceEdge]] = {}
    for edge in edges:
        grouped.setdefault((_norm(edge.reference_text), edge.relation), []).append(
            edge)
    for group in grouped.values():
        resolved_ids = {
            str(edge.target_binding.resource_id)
            for edge in group
            if edge.target_binding is not None
        }
        if len(resolved_ids) > 1:
            for edge in group:
                edge.resolution_status = "conflicting"
                edge.detail = (
                    "The same reference resolves to different resources in "
                    "this thread.")
    return evidence.model_copy(update={"references": edges})


# ---------------------------------------------------------------------------
# Dependencies, readiness and methods
# ---------------------------------------------------------------------------

def _dependency_question(kind: str, status: str, edge: ReferenceEdge) -> str:
    if status == "ambiguous":
        return (
            f"Which resource did '{edge.reference_text}' mean? "
            "Choose one of the listed candidates.")
    if status == "access_denied":
        return (
            f"The resource for '{edge.reference_text}' is not available to "
            "this user. Choose an authorized resource or ask for access.")
    if status == "stale":
        return (
            f"The resource for '{edge.reference_text}' has a newer version. "
            "Choose the current version and confirm the method again.")
    if status == "incomplete":
        return (
            f"The resource for '{edge.reference_text}' is not complete or not "
            "materialized. Supply the missing evidence before promotion.")
    if kind == "method_reference":
        return (
            f"What method does '{edge.reference_text}' refer to? State the "
            "inputs, calculation and exceptions explicitly.")
    return (
        f"Which resource did '{edge.reference_text}' mean? No authorized "
        "catalog resource matched it.")


def validate_method(method: MethodSpec) -> List[Dict[str, str]]:
    """Return explicit method issues; never infer a missing behavior."""
    issues: List[Dict[str, str]] = []
    if not _bounded(method.intended_outcome):
        issues.append({
            "kind": "method",
            "status": "missing",
            "question": "What outcome should this method produce?",
        })
    if not _bounded(method.operation):
        issues.append({
            "kind": "method",
            "status": "missing",
            "question": "Which calculation or decision operation is intended?",
        })
    elif method.operation not in {
            "sum", "count", "multiply_sum", "percentage", "ratio"}:
        issues.append({
            "kind": "method",
            "status": "ambiguous",
            "question": (
                f"The operation '{method.operation}' is not a supported "
                "explicit operation. State one of: sum, count, multiply_sum, "
                "percentage, ratio."),
        })
    if not method.inputs:
        issues.append({
            "kind": "method",
            "status": "missing",
            "question": "Which inputs does the method require?",
        })
    for item in method.inputs:
        if not _bounded(item.concept):
            issues.append({
                "kind": "method",
                "status": "incomplete",
                "question": "An input is missing its semantic concept.",
            })
        if item.unit_required and not _bounded(item.unit):
            issues.append({
                "kind": "unit",
                "status": "missing",
                "concept": item.concept,
                "question": (
                    f"What unit does input '{item.concept}' use? A numerical "
                    "conclusion is blocked until the unit is explicit."),
            })
    if method.operation in {"multiply_sum", "percentage", "ratio"} and not (
            _bounded(method.transformation) or method.assumptions):
        issues.append({
            "kind": "method",
            "status": "incomplete",
            "question": (
                "State the transformation or its assumptions explicitly; "
                "the operation alone does not establish the method."),
        })
    return issues


def derive_dependencies(candidate: LearningCandidate) -> List[LearningDependency]:
    deps: List[LearningDependency] = []
    seen: set = set()

    def add(kind: str, status: str, question: str,
            binding: Optional[ResourceBinding] = None,
            detail: str = "", edge_id: str = "",
            concept: str = "") -> None:
        key = (kind, status, _norm(question), str(
            binding.resource_id) if binding else "", edge_id, concept)
        if key in seen:
            return
        seen.add(key)
        deps.append(LearningDependency(
            dependency_id="",
            kind=kind,
            required=True,
            status=status,
            binding=binding,
            question=question,
            detail=detail,
            edge_id=edge_id,
            concept=concept,
        ))

    for edge in candidate.references:
        if edge.resolution_status == "resolved":
            continue
        add(
            edge.relation,
            edge.resolution_status,
            _dependency_question(edge.relation, edge.resolution_status, edge),
            binding=edge.target_binding,
            detail=edge.detail,
            edge_id=edge.edge_id,
        )

    effective_method_status = _effective_method_status(candidate)
    if effective_method_status not in ("explicit", "not_applicable"):
        status = (
            "missing" if effective_method_status == "unresolved"
            else "ambiguous")
        add(
            "method",
            status,
            "The governing method is not explicit. Confirm the inputs, "
            "calculation, conditions and exceptions before promotion.",
        )

    if effective_method_status != "not_applicable":
        for issue in validate_method(candidate.method):
            add(
                issue["kind"], issue["status"], issue["question"],
                concept=str(issue.get("concept") or ""))

    # Artifact/communication teaching is validated by the same contract the
    # renderers consume. A malformed format is a review blocker, never a
    # silently ignored field.
    if candidate.format_spec:
        from core.artifact_teaching import normalize_artifact_teaching

        normalized_format = normalize_artifact_teaching(
            candidate.applies_to, candidate.format_spec,
            candidate.conditions)
        for error in normalized_format.get("errors") or []:
            add("format", "incomplete", f"Artifact teaching is invalid: {error}")
        for unsupported in normalized_format.get("unsupported") or []:
            add(
                "format",
                "incomplete",
                f"Artifact teaching key '{unsupported}' is not supported.",
            )

    if candidate.decision_options and len(candidate.decision_options) < 2:
        add(
            "decisions",
            "incomplete",
            "A review decision schema needs at least two allowed decisions.",
        )

    if not candidate.authority_message_id:
        add(
            "authority",
            "missing",
            "Which authored message authorizes this lesson? Quoted text and "
            "source content are not teaching authority.",
        )

    if (candidate.email_source_binding
            and not email_source_binding_context_ready(candidate.context)):
        add(
            "email_source_binding",
            "missing",
            "Which customer or qualification does this email-bound lesson "
            "apply to? Confirm a structured customer or qualification "
            "context before promotion.",
        )

    if not candidate.applies_to and not candidate.context:
        add(
            "applicability",
            "missing",
            "Where does this lesson apply? State the task, output, topic or "
            "context conditions.",
        )

    if candidate.commercial_terms:
        from core.artifact_teaching import positive_context_keys

        if not positive_context_keys(candidate.context):
            add(
                "commercial_terms",
                "missing",
                "Where do these commercial terms apply? Confirm at least one "
                "task qualification (for example a named customer or task "
                "type); workspace/tenant, dates, exceptions, replacements "
                "and field mappings do not identify the task.",
            )

    if _has_service_unit_price(candidate.commercial_terms):
        for _, question in _service_unit_price_scope_issues(
                context=candidate.context,
                email_source_binding=candidate.email_source_binding,
                source_kind=candidate.source_kind):
            add("service_unit_price", "missing", question)

    for key, value in (candidate.context or {}).items():
        if isinstance(value, dict) and "value" in value:
            field = _bounded(value.get("field"))
            if not field:
                add(
                    "mapping",
                    "missing",
                    f"Which dataset field or value identifies "
                    f"'{key}' = '{_bounded(value.get('value'), 120)}'?",
                )
        elif isinstance(value, str) and value.strip().lower() in {
                "northern", "southern", "regional", "north", "south"}:
            add(
                "mapping",
                "missing",
                f"Which dataset field/value defines '{value}' for '{key}'?",
            )

    # Conflicting references for the same text are a blocking dependency.
    by_ref: Dict[Tuple[str, str], set] = {}
    for edge in candidate.references:
        if edge.target_binding is None:
            continue
        by_ref.setdefault(
            (_norm(edge.reference_text), edge.relation), set()).add(
                str(edge.target_binding.resource_id))
    for (text, relation), ids in by_ref.items():
        if len(ids) > 1:
            add(
                "conflict",
                "conflicting",
                f"The reference '{text}' resolves to different resources; "
                "choose one before promotion.",
            )

    return deps


_EXACT_MONEY_ASSERTION = re.compile(
    r"Approved (?P<term>freight|tax amount) for (?P<customer>[^:\r\n]+): "
    r"(?P<currency>[A-Z]{3}) (?P<value>[0-9]{1,16}(?:\.[0-9]{1,2})?)\."
)


def _screen_commercial_terms(candidate: LearningCandidate) -> Dict[str, str]:
    """Compare only a whole, versioned assertion with the same typed scope."""
    verdicts = dict.fromkeys(candidate.commercial_terms, "unresolved")
    if (not candidate.exact_authority_revision
            or candidate.status == "invalidated"):
        return verdicts
    match = _EXACT_MONEY_ASSERTION.fullmatch(candidate.authority_excerpt)
    if not match or match["customer"] != candidate.context.get("customer"):
        return verdicts
    key = match["term"].replace(" ", "_")
    term = candidate.commercial_terms.get(key)
    if not term or not term.get("currency") or not term.get("value"):
        return verdicts
    verdicts[key] = (
        "matches_source"
        if term["currency"].upper() == match["currency"]
        and Decimal(term["value"]) == Decimal(match["value"])
        else "conflicts_with_source"
    )
    return verdicts


def candidate_readiness(candidate: LearningCandidate) -> Dict[str, Any]:
    dependencies = derive_dependencies(candidate)
    blocking = [
        dep for dep in dependencies
        if dep.required and dep.status not in ("resolved", "not_applicable")
    ]
    evidence_screen = _screen_commercial_terms(candidate)
    source_conflict = "conflicts_with_source" in evidence_screen.values()
    source_ready = True
    if candidate.source_kind == SOURCE_KIND_NATIVE_CHAT:
        coverage = candidate.evidence_coverage if isinstance(
            candidate.evidence_coverage, dict) else {}
        source_ready = bool(
            coverage.get("source_access") == "available"
            and coverage.get("messages_known") is True
            and coverage.get("messages_truncated") is not True
            and candidate.source_revision
        )
    review_ready = (
        source_ready
        and not blocking
        and not source_conflict
        and _effective_method_status(candidate) in (
            "explicit", "not_applicable")
        and bool(candidate.proposed_lesson.strip())
        and bool(candidate.applies_to or candidate.context)
        and candidate.status not in ("rejected", "invalidated")
    )
    if candidate.status in ("rejected", "invalidated"):
        status = candidate.status
    elif review_ready:
        status = "review_ready"
    elif blocking or source_conflict:
        status = "needs_clarification"
    else:
        status = "draft"
    return {
        "review_ready": review_ready,
        "status": status,
        "dependencies": dependencies,
        "blocking": blocking,
        "evidence_screen": evidence_screen,
    }


def is_private_learning_source(source_kind: Any, source_scope: Any) -> bool:
    return source_kind == SOURCE_KIND_NATIVE_CHAT or source_scope == "user_global"


def candidate_visible_to_user(candidate: LearningCandidate,
                               user_id: str) -> bool:
    """One shared candidate-access decision for every review surface.

    Private (user-global) sources belong to their persisted server-owned
    owner. A missing owner fails closed: old/ambiguous rows need fresh review
    rather than being blessed by a workspace peer. Workspace-scoped email
    candidates keep their historical workspace/tenant policy.
    """
    if not is_private_learning_source(candidate.source_kind, candidate.source_scope):
        return True
    owner = str(candidate.source_owner_id or "")
    return bool(owner) and owner == str(user_id or "")


def _candidate_digest(candidate: LearningCandidate) -> str:
    payload = {
        "schema": SCHEMA_VERSION,
        "candidate_id": candidate.candidate_id,
        "revision": candidate.revision,
        "agent_id": candidate.agent_id,
        "thread_id": candidate.thread_id,
        "proposed_lesson": candidate.proposed_lesson,
        "intended_outcome": candidate.intended_outcome,
        "authority_message_id": candidate.authority_message_id,
        "authority_excerpt": candidate.authority_excerpt,
        "applies_to": list(candidate.applies_to),
        "context": candidate.context,
        "method": candidate.method.model_dump(mode="json"),
        "method_status": candidate.method_status,
        "references": [
            {
                "edge_id": edge.edge_id,
                "origin_message_id": edge.origin_message_id,
                "origin_span": edge.origin_span,
                "reference_text": edge.reference_text,
                "relation": edge.relation,
                "resolution_status": edge.resolution_status,
                "target_resource_id": (
                    edge.target_binding.resource_id
                    if edge.target_binding else None),
                "target_source_version": (
                    edge.target_binding.source_version
                    if edge.target_binding else None),
            }
            for edge in candidate.references
        ],
        "dependencies": [
            {
                "dependency_id": dep.dependency_id,
                "kind": dep.kind,
                "required": dep.required,
                "status": dep.status,
                "binding_resource_id": (
                    dep.binding.resource_id if dep.binding else None),
                "question": dep.question,
            }
            for dep in candidate.dependencies
        ],
    }
    # Backward-compatible identity: older candidates predate these fields and
    # must keep their stored digest. Only a non-empty new field changes the
    # payload, which is exactly when the candidate content changed.
    if candidate.source_owner_id:
        payload["source_owner_id"] = candidate.source_owner_id
    if candidate.format_spec:
        payload["format_spec"] = candidate.format_spec
    if candidate.conditions:
        payload["conditions"] = candidate.conditions
    if candidate.decision_options:
        payload["decision_options"] = list(candidate.decision_options)
    if candidate.commercial_terms:
        payload["commercial_terms"] = candidate.commercial_terms
    if candidate.exact_authority_revision:
        payload["exact_authority_revision"] = candidate.exact_authority_revision
    if candidate.email_source_binding:
        payload["email_source_binding"] = candidate.email_source_binding
    return canonical_sha256(payload)


def refresh_candidate(candidate: LearningCandidate) -> LearningCandidate:
    # Persist only the validated, canonical terms shape even when a caller
    # constructed the candidate directly instead of using build_candidate.
    candidate.commercial_terms = normalize_commercial_terms(
        candidate.commercial_terms)
    _require_service_unit_price_admission(
        commercial_terms=candidate.commercial_terms,
        context=candidate.context,
        email_source_binding=candidate.email_source_binding,
        source_kind=candidate.source_kind,
    )
    # A terms-only lesson has no executable method by design. Normalizing the
    # status here keeps the confirmation digest and the journal provenance
    # consistent with what readiness already accepts.
    candidate.method_status = _effective_method_status(candidate)
    readiness = candidate_readiness(candidate)
    candidate.dependencies = readiness["dependencies"]
    candidate.status = readiness["status"]
    candidate.digest = _candidate_digest(candidate)
    return candidate


def validate_authority(
    evidence: ConversationEvidence,
    *,
    message_id: str,
    excerpt: str = "",
    proposed_lesson: str = "",
    exact_excerpt: bool = False,
) -> MessageEvidence:
    """The authority must come from an authored, accessible message segment.

    Quoted text and resource content are evidence, never a teaching grant.
    A lesson that expands permissions must itself be stated in the authored
    authority excerpt; a source document cannot grant it.
    """
    message = next(
        (item for item in evidence.messages
         if item.message_id == str(message_id or "")), None)
    if message is None:
        raise ValueError("authority_message_not_found")
    if message.source_access_status != "available":
        raise ValueError("authority_message_unavailable")
    if (evidence.source_kind == SOURCE_KIND_NATIVE_CHAT
            and str(message.role or "") != "user"):
        raise ValueError("authority_not_user_authored")
    # Role alone is not a teaching grant. The message must contain an actual
    # authored segment (not quoted text, not an empty body), even when the
    # caller omitted the excerpt and only named the message.
    if not message.authored_text:
        raise ValueError("authority_no_authored_segment")
    # Legacy callers keep bounded whitespace normalization. Email binding
    # validation opts into literal matching, where whitespace, tabs and line
    # breaks are part of the authorized source text.
    wanted = (
        str(excerpt or "")[:500] if exact_excerpt
        else _bounded(excerpt, 500)
    )
    lesson = _bounded(proposed_lesson, 2000)
    if lesson and _PERMISSION_EXPANSION_RE.search(lesson):
        if not wanted or not _PERMISSION_EXPANSION_RE.search(wanted):
            raise ValueError("authority_cannot_expand_permissions")
    if not wanted:
        return message
    if wanted in message.authored_text:
        return message
    if wanted in message.quoted_text:
        raise ValueError("authority_is_quoted")
    raise ValueError("authority_excerpt_not_in_authored_segment")


def email_source_binding_context_ready(context: Any) -> bool:
    """A binding needs a normalized structured customer/qualification."""
    try:
        from core.artifact_teaching import (
            normalize_lesson_context,
            positive_context_keys,
        )

        normalized = normalize_lesson_context(dict(context or {}))
        if not normalized:
            return False
        keys = {
            str(key).strip().lower()
            for key in positive_context_keys(normalized)
        }
        return bool(keys & {"customer", "qualification"})
    except Exception:
        return False


def normalize_email_source_binding(raw: Any) -> Dict[str, Any]:
    """Canonical shape for the optional email citation binding."""
    if raw is None or (isinstance(raw, Mapping) and not raw):
        return {}
    if isinstance(raw, EmailSourceBinding):
        data = raw.model_dump()
    elif isinstance(raw, Mapping):
        data = dict(raw)
    else:
        raise ValueError("email_source_binding_invalid")
    if set(data) - {"source_revision", "citations"}:
        raise ValueError("email_source_binding_invalid")
    source_revision = str(data.get("source_revision") or "").strip()
    raw_citations = data.get("citations")
    if (not source_revision or not isinstance(raw_citations, (list, tuple))
            or not 1 <= len(raw_citations) <= 2):
        raise ValueError("email_source_binding_citations_required")
    citations = []
    for raw_citation in raw_citations:
        if isinstance(raw_citation, EmailSourceCitation):
            citation = raw_citation.model_dump()
        elif isinstance(raw_citation, Mapping):
            citation = dict(raw_citation)
        else:
            raise ValueError("email_source_binding_invalid")
        if set(citation) != {"message_id", "revision", "excerpt"}:
            raise ValueError("email_source_binding_invalid")
        message_id = str(citation.get("message_id") or "").strip()
        revision = str(citation.get("revision") or "").strip()
        excerpt_raw = citation.get("excerpt")
        if not isinstance(excerpt_raw, str) or len(excerpt_raw) > 500:
            raise ValueError("email_source_binding_invalid")
        # Keep the literal quote so validation and later re-checks match the
        # exact authorized text, including multiline/tab/repeated whitespace.
        excerpt = excerpt_raw
        if not message_id or not revision or not excerpt.strip():
            raise ValueError("email_source_binding_citation_required")
        citations.append({
            "message_id": message_id,
            "revision": revision,
            "excerpt": excerpt,
        })
    return {"source_revision": source_revision, "citations": citations}


def _has_service_unit_price(terms: Any) -> bool:
    if not isinstance(terms, Mapping):
        return False
    return any(
        str(key or "").strip().lower() == _SERVICE_UNIT_PRICE_TERM
        for key in terms)


def _service_unit_price_scope_issues(
    *,
    context: Any,
    email_source_binding: Any,
    source_kind: Any,
) -> List[Tuple[str, str]]:
    """Missing/invalid typed scope or source for a service unit price.

    Qualification and the effective window come only from explicit
    applicability context, never from lesson or email prose.
    """
    issues: List[Tuple[str, str]] = []
    current_context = context if isinstance(context, Mapping) else {}
    raw_qualification = current_context.get("qualification")
    qualification = (
        " ".join(raw_qualification.split())
        if isinstance(raw_qualification, str) else "")
    if (not qualification
            or len(qualification) > _COMMERCIAL_TEXT_LIMIT):
        issues.append((
            "service_unit_price_qualification_required",
            "Enter an explicit bounded qualification for this service unit "
            "price (for example the credential or license it applies to).",
        ))
    parsed: Dict[str, datetime] = {}
    for key in ("effective_from", "effective_to"):
        raw = current_context.get(key)
        if raw in (None, ""):
            continue
        text = raw.strip() if isinstance(raw, str) else ""
        try:
            if not text:
                raise ValueError
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            issues.append((
                f"service_unit_price_{key}_invalid",
                f"{key} must be an ISO-8601 date or timestamp.",
            ))
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        parsed[key] = moment
    if (len(parsed) == 2
            and parsed["effective_from"] >= parsed["effective_to"]):
        issues.append((
            "service_unit_price_effective_window_invalid",
            "effective_from must precede effective_to.",
        ))
    if source_kind != SOURCE_KIND_EMAIL:
        issues.append((
            "service_unit_price_email_source_required",
            "Bind this service unit price to an authored email source.",
        ))
        return issues
    try:
        binding = normalize_email_source_binding(email_source_binding)
    except ValueError:
        issues.append((
            "service_unit_price_email_source_invalid",
            "Repair the email source binding before this price is reviewed.",
        ))
        return issues
    if not binding:
        issues.append((
            "service_unit_price_email_source_required",
            "Bind this service unit price to an authored email source.",
        ))
    return issues


def _require_service_unit_price_admission(
    *,
    commercial_terms: Any,
    context: Any,
    email_source_binding: Any,
    source_kind: Any,
) -> None:
    if not _has_service_unit_price(commercial_terms):
        return
    issues = _service_unit_price_scope_issues(
        context=context,
        email_source_binding=email_source_binding,
        source_kind=source_kind,
    )
    if issues:
        raise ValueError(issues[0][0])


def validate_email_source_binding(
    evidence: ConversationEvidence,
    raw: Any,
    *,
    proposed_lesson: str = "",
) -> Dict[str, Any]:
    """Verify a binding against current authorized email evidence."""
    binding = normalize_email_source_binding(raw)
    if not binding:
        return {}
    if evidence.source_kind != SOURCE_KIND_EMAIL:
        raise ValueError("email_source_binding_requires_email")
    coverage = evidence.coverage
    if coverage.source_access != "available":
        raise ValueError("source_missing")
    if not coverage.messages_known or coverage.messages_truncated:
        raise ValueError("source_changed")
    current_revision = str(evidence.source_revision or "")
    if not current_revision or binding["source_revision"] != current_revision:
        raise ValueError("source_revision_changed")
    messages = {message.message_id: message for message in evidence.messages}
    for citation in binding["citations"]:
        message = messages.get(citation["message_id"])
        if message is None or message.source_access_status != "available":
            raise ValueError("email_source_binding_message_unavailable")
        if str(message.revision or "") != citation["revision"]:
            raise ValueError("email_source_binding_revision_changed")
        validate_authority(
            evidence,
            message_id=citation["message_id"],
            excerpt=citation["excerpt"],
            proposed_lesson=proposed_lesson,
            exact_excerpt=True,
        )
    return binding


def build_candidate(
    *,
    workspace_id: str,
    tenant_id: str,
    agent_id: str,
    thread_id: str,
    proposed_lesson: str,
    method: Optional[MethodSpec | Dict[str, Any]] = None,
    method_status: str = "unresolved",
    applies_to: Optional[Sequence[str]] = None,
    context: Optional[Dict[str, Any]] = None,
    format_spec: Optional[Dict[str, Any]] = None,
    conditions: Optional[Dict[str, Any]] = None,
    decision_options: Optional[Sequence[str]] = None,
    commercial_terms: Optional[Dict[str, Any]] = None,
    evidence: Optional[ConversationEvidence] = None,
    references: Optional[Sequence[ReferenceEdge | Dict[str, Any]]] = None,
    authority_message_id: str = "",
    authority_excerpt: str = "",
    email_source_binding: Optional[EmailSourceBinding | Dict[str, Any]] = None,
    created_by: str = "",
    candidate_id: Optional[str] = None,
) -> LearningCandidate:
    if authority_message_id and evidence is None:
        raise ValueError("authority_evidence_required")
    # The ordinary native-chat form names neither the authority message nor an
    # excerpt. Capture that intent before the server infers the message id, so
    # a caller-supplied id or excerpt (including an explicit blank alongside a
    # named message) is never rewritten. The derived citation only replaces an
    # omission; it is never a substitute for the caller's own quote.
    automatic_excerpt = bool(
        evidence is not None
        and evidence.source_kind == SOURCE_KIND_NATIVE_CHAT
        and not authority_message_id
        and not authority_excerpt
    )
    if evidence is not None and not authority_message_id:
        # The authority is the most recent authored segment, never a quoted
        # tail. A thread with only quoted content has no authority.
        authority_message_id = next(
            (message.message_id for message in reversed(evidence.messages)
             if message.authored_text), "")
    exact_authority_revision = ""
    if evidence is not None and authority_message_id:
        authority_message = validate_authority(
            evidence, message_id=authority_message_id,
            excerpt=authority_excerpt,
            proposed_lesson=proposed_lesson)
        # Validate the caller's original excerpt/lesson first. Only after that
        # succeeds may the server quote the message it selected, so a derived
        # excerpt can never satisfy the permission-expansion guard. The
        # authored segment already excludes quoted text and is bounded by the
        # same length policy as a caller-supplied excerpt.
        if automatic_excerpt:
            authority_excerpt = _bounded(authority_message.authored_text, 500)
        if (
            authority_excerpt == authority_message.authored_text
            and len(authority_excerpt) <= 500
            and _EXACT_MONEY_ASSERTION.fullmatch(authority_excerpt)
            and evidence.coverage.source_access == "available"
            and evidence.coverage.messages_known
            and not evidence.coverage.messages_truncated
            and evidence.workspace_id == workspace_id
            and (evidence.tenant_id or evidence.workspace_id) == tenant_id
            and evidence.thread_id == thread_id
        ):
            exact_authority_revision = authority_message.revision
    validated_binding: Dict[str, Any] = {}
    if not (email_source_binding is None
            or (isinstance(email_source_binding, Mapping)
                and not email_source_binding)):
        if evidence is None or evidence.source_kind != SOURCE_KIND_EMAIL:
            raise ValueError("email_source_binding_requires_email")
        if (evidence.workspace_id != str(workspace_id or "")
                or (evidence.tenant_id or evidence.workspace_id)
                != str(tenant_id or "")
                or evidence.thread_id != str(thread_id or "")):
            raise ValueError("email_source_binding_scope_mismatch")
        validated_binding = validate_email_source_binding(
            evidence, email_source_binding, proposed_lesson=proposed_lesson)
        if not email_source_binding_context_ready(context):
            raise ValueError("email_source_binding_context_required")
    method_model = (
        method if isinstance(method, MethodSpec)
        else MethodSpec.model_validate(method or {}))
    normalized_terms = normalize_commercial_terms(commercial_terms)
    _require_service_unit_price_admission(
        commercial_terms=normalized_terms,
        context=dict(context or {}),
        email_source_binding=validated_binding,
        source_kind=(evidence.source_kind if evidence else SOURCE_KIND_EMAIL),
    )
    if (
        normalized_terms
        and method_status in ("", "unresolved")
        and _method_is_empty(method_model)
    ):
        # A pure terms lesson is structured guidance, not an unresolved
        # calculation. Requiring a dummy arithmetic operation would fabricate
        # executable behavior the speaker never taught.
        method_status = "not_applicable"
    candidate = LearningCandidate(
        candidate_id=candidate_id or f"lc-{uuid.uuid4().hex[:16]}",
        workspace_id=str(workspace_id or ""),
        tenant_id=str(tenant_id or ""),
        agent_id=str(agent_id or ""),
        source_kind=(evidence.source_kind if evidence else SOURCE_KIND_EMAIL),
        source_scope=(evidence.source_scope if evidence else "workspace"),
        source_owner_id=(evidence.account_id if evidence else ""),
        source_revision=(evidence.source_revision if evidence else ""),
        thread_id=str(thread_id or ""),
        proposed_lesson=_bounded(proposed_lesson, 2000),
        intended_outcome=_bounded(
            method_model.intended_outcome or proposed_lesson, 500),
        applies_to=[_bounded(item, 80) for item in (applies_to or []) if
                    _bounded(item, 80)],
        context=dict(context or {}),
        format_spec=dict(format_spec or {}),
        conditions=dict(conditions or {}),
        decision_options=[
            _bounded(item, 80) for item in (decision_options or [])
            if _bounded(item, 80)
        ][:20],
        commercial_terms=normalized_terms,
        method=method_model,
        method_status=method_status,
        references=[
            item if isinstance(item, ReferenceEdge)
            else ReferenceEdge.model_validate(item)
            for item in (
                references if references is not None
                else (evidence.references if evidence else []))
        ],
        evidence_message_ids=[
            message.message_id for message in (evidence.messages if evidence
                                               else [])
        ],
        evidence_resource_ids=[
            resource.resource_id for resource in (evidence.resources if evidence
                                                  else [])
        ],
        evidence_coverage=(
            evidence.coverage.model_dump(mode="json") if evidence else {}),
        authority_message_id=str(authority_message_id or ""),
        authority_excerpt=_bounded(authority_excerpt, 500),
        exact_authority_revision=exact_authority_revision,
        email_source_binding=validated_binding,
        created_by=str(created_by or ""),
    )
    return refresh_candidate(candidate)


# ---------------------------------------------------------------------------
# Durable candidate ledger (reuses ConversationEvent, no new table)
# ---------------------------------------------------------------------------

def _event_payload(candidate: LearningCandidate,
                   extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    payload = {"candidate": candidate.model_dump(mode="json")}
    if extra:
        payload.update(extra)
    return payload


def _append_candidate_event(
    db: Session,
    kind: str,
    candidate: LearningCandidate,
    *,
    extra: Optional[Dict[str, Any]] = None,
    commit: bool = True,
    event_id: Optional[str] = None,
) -> str:
    from core.models import ConversationEvent

    row = ConversationEvent(
        **({"id": event_id} if event_id else {}),
        conversation_id=str(candidate.thread_id or ""),
        kind=kind,
        payload_json=json.dumps(
            _event_payload(candidate, extra), default=str),
        workspace_id=candidate.workspace_id or None,
        tenant_id=candidate.tenant_id or None,
    )
    db.add(row)
    if commit:
        db.commit()
    else:
        # The caller owns the surrounding transaction (candidate write
        # fence); flush makes the event id available without committing.
        db.flush()
    return str(row.id)


class LearningAuthorityChanged(ValueError):
    def __init__(self):
        super().__init__("authority_changed")


class LearningWriteUnknown(RuntimeError):
    def __init__(self, identity):
        super().__init__('learning_write_unconfirmed')
        self.detail = {**identity, 'error': 'LEARNING_WRITE_UNCONFIRMED',
            'do_not_repeat': True,
            'verification': {'status': 'unavailable', 'effect': 'unknown'}}


def _learning_write_identity(candidate):
    return {'candidate_id': candidate.candidate_id,
            'thread_id': candidate.thread_id, 'source_kind': candidate.source_kind,
            'revision': candidate.revision}


def _learning_write_cleanup(db):
    try:
        db.rollback()
        return True
    except Exception:
        return False


def learning_actor_snapshot(user):
    """Freeze server-read fields only; this DTO is never client authority."""
    return {key: getattr(user, key, None) for key in
            ('id', 'role', 'status', 'is_active', 'tenant_id', 'workspace_id')}


def _claim_learning_authority(db, candidate, authority):
    # Direct internal service calls retain their explicit trusted semantics.
    # Every public writer passes a frozen server-read principal below.
    if authority is None:
        return
    from sqlalchemy import update
    from core.models import User, UserRole, AgentRegistry
    from core.security.rbac import user_meets_role
    actor = db.query(User).filter(User.id == authority['id']).populate_existing().first()
    if (actor is None or learning_actor_snapshot(actor) != authority
            or not actor.is_active or str(actor.status or '').strip().lower() != 'active'
            or not user_meets_role(actor, UserRole.MEMBER)
            or str(actor.workspace_id or 'default') != candidate.workspace_id
            or str(actor.tenant_id or 'default') != candidate.tenant_id):
        raise LearningAuthorityChanged()
    def exact(column, value):
        return column.is_(None) if value is None else column == value
    predicates = [exact(getattr(User, key), value) for key, value in authority.items()]
    claimed = db.execute(update(User).where(*predicates).values(updated_at=User.updated_at)
                         .execution_options(synchronize_session=False))
    if claimed.rowcount != 1:
        raise LearningAuthorityChanged()
    agent = db.query(AgentRegistry).filter(AgentRegistry.id == candidate.agent_id).populate_existing().first()
    if (agent is None or str(agent.workspace_id or 'default') != candidate.workspace_id
            or str(agent.tenant_id or 'default') != candidate.tenant_id):
        raise LearningAuthorityChanged()
    claimed = db.execute(update(AgentRegistry).where(AgentRegistry.id == candidate.agent_id,
        exact(AgentRegistry.workspace_id, agent.workspace_id),
        exact(AgentRegistry.tenant_id, agent.tenant_id)).values(updated_at=AgentRegistry.updated_at)
        .execution_options(synchronize_session=False))
    if claimed.rowcount != 1:
        raise LearningAuthorityChanged()


def _begin_candidate_write_guard(
    db: Session,
    candidate: LearningCandidate,
) -> None:
    """Acquire the existing durable write fence for a candidate mutation.

    PostgreSQL: lock the AgentRegistry row that also owns the lesson log, so
    event append, promotion and stale-marking cannot interleave. SQLite
    ignores ``FOR UPDATE``; its only cross-connection serialization is the
    single writer transaction, acquired with ``BEGIN IMMEDIATE`` before the
    authoritative read. This is the same supported pattern already used for
    spend admission and canvas CAS — no process-only mutex and no second
    registry.
    """
    try:
        dialect = str(db.get_bind().dialect.name or "")
    except Exception:
        dialect = ""
    # Release only a clean caller read snapshot; never take caller writes.
    # Public write entries checked caller ownership before taking cleanup ownership.
    db.rollback()
    if dialect == "sqlite":
        conn = db.connection()
        conn.exec_driver_sql("PRAGMA busy_timeout=30000")
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        return
    from core.models import AgentRegistry

    locked = (
        db.query(AgentRegistry)
        .filter(AgentRegistry.id == candidate.agent_id)
        .with_for_update()
        .first()
    )
    if locked is None:
        raise ValueError("candidate_agent_missing")


def _authoritative_candidate(
    db: Session,
    candidate: LearningCandidate,
) -> LearningCandidate:
    """Latest candidate reconstructed while the write guard is held.

    Candidate state is the append-only event ledger, so reading it again under
    the fence is the authoritative compare source. The identity fields are
    checked before any mutation so a forged/stale object cannot retarget a
    different candidate, source or scope.
    """
    latest = load_candidate(
        db, candidate.thread_id, candidate.candidate_id, candidate.source_kind)
    if latest is None:
        raise ValueError("candidate_not_found")
    if (
        str(latest.candidate_id) != str(candidate.candidate_id)
        or str(latest.thread_id) != str(candidate.thread_id)
        or str(latest.source_kind) != str(candidate.source_kind)
        or str(latest.agent_id) != str(candidate.agent_id)
        or str(latest.workspace_id) != str(candidate.workspace_id)
        or str(latest.tenant_id) != str(candidate.tenant_id)
    ):
        raise ValueError("candidate_identity_changed")
    return latest


def _adopt_authoritative_candidate(
    candidate: LearningCandidate,
    latest: LearningCandidate,
) -> LearningCandidate:
    """Refresh the caller's object in place from the guarded read.

    Services historically mutated the passed candidate in place; tests and
    callers rely on that. The values come only from the guarded re-read.
    """
    candidate.__dict__.update(latest.__dict__)
    return candidate


def _guarded_candidate_mutation(func):
    """Run a candidate mutation as one guarded transaction.

    The write fence is acquired BEFORE the authoritative event-ledger read,
    so a completed peer correction is visible and a loser cannot append its
    event, retire a lesson or partially write anything: the wrapper rolls
    back and re-raises the service's typed ValueError.
    """

    @functools.wraps(func)
    def wrapper(db: Session, candidate: LearningCandidate, *args, **kwargs):
        # Refuse before entering rollback ownership: caller edits remain theirs.
        if caller_has_orm_writes(db):
            raise ValueError('caller_transaction_pending')
        authority = kwargs.pop('authority', None)
        identity = _learning_write_identity(candidate)
        commit_attempted = False
        try:
            _begin_candidate_write_guard(db, candidate)
            _claim_learning_authority(db, candidate, authority)
            latest = _authoritative_candidate(db, candidate)
            # Any state transition since the caller's scoped read (a peer
            # confirmation, promotion, rejection or invalidation) is a
            # conflict even when the content revision did not change.
            if int(latest.revision) != int(candidate.revision):
                raise ValueError("candidate_revision_changed")
            if str(latest.status) != str(candidate.status):
                raise ValueError("candidate_status_changed")
            _adopt_authoritative_candidate(candidate, latest)
            result = func(db, candidate, *args, **kwargs)
            commit_attempted = True
            db.commit()
            return result
        except Exception:
            cleaned = _learning_write_cleanup(db)
            if commit_attempted or not cleaned:
                raise LearningWriteUnknown(identity) from None
            raise

    return wrapper


def _proposal_event_id(actor_id: str, operation_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", operation_id):
        raise ValueError("invalid_proposal_operation")
    return "learning-proposal-" + canonical_sha256([actor_id, operation_id])


def load_proposal_candidate(db, *, actor_id, operation_id, thread_id,
                            source_kind, workspace_id, tenant_id, agent_id,
                            material_digest=None):
    """Read the original intent, then current candidate; never recreate it."""
    from core.models import ConversationEvent
    row = db.get(ConversationEvent, _proposal_event_id(actor_id, operation_id))
    if row is None:
        return None
    try:
        payload = json.loads(row.payload_json)
        original = LearningCandidate.model_validate(payload['candidate'])
        intent = payload['proposal_intent']
    except (ValueError, TypeError, KeyError):
        raise ValueError('proposal_state_unavailable') from None
    if (row.kind != 'learning_candidate_created'
            or original.created_by != actor_id
            or original.thread_id != thread_id
            or original.source_kind != source_kind
            or original.workspace_id != workspace_id
            or original.tenant_id != tenant_id
            or original.agent_id != agent_id
            or intent.get('actor_id') != actor_id
            or intent.get('operation_id') != operation_id):
        raise ValueError('proposal_intent_conflict')
    if material_digest is not None and intent.get('material_digest') != material_digest:
        raise ValueError('proposal_intent_conflict')
    current = load_candidate(db, thread_id, original.candidate_id, source_kind)
    if current is None or any(getattr(current, k) != getattr(original, k)
                              for k in ('candidate_id', 'thread_id', 'source_kind', 'created_by', 'workspace_id', 'tenant_id', 'agent_id')):
        raise LearningWriteUnknown(_learning_write_identity(original))
    return current


def save_candidate(
    db: Session,
    candidate: LearningCandidate,
    *,
    kind: str = "learning_candidate_created",
    authority=None,
    operation_id: Optional[str] = None,
    proposal_material: Optional[Dict[str, Any]] = None,
) -> LearningCandidate:
    # Trusted authorization never grants ownership of unrelated caller work.
    if caller_has_orm_writes(db):
        raise ValueError('caller_transaction_pending')
    identity = _learning_write_identity(candidate)
    commit_attempted = False
    try:
        _begin_candidate_write_guard(db, candidate)
        _claim_learning_authority(db, candidate, authority)
        extra = None
        event_id = None
        if operation_id is not None:
            if authority is None or kind != 'learning_candidate_created' or proposal_material is None:
                raise ValueError('proposal_intent_conflict')
            actor_id = str(authority['id'])
            material_digest = canonical_sha256(proposal_material)
            existing = load_proposal_candidate(db, actor_id=actor_id,
                operation_id=operation_id, thread_id=candidate.thread_id,
                source_kind=candidate.source_kind, workspace_id=candidate.workspace_id,
                tenant_id=candidate.tenant_id, agent_id=candidate.agent_id,
                material_digest=material_digest)
            if existing is not None:
                identity = _learning_write_identity(existing)
                db.rollback()  # release only this guard's no-op authority claims
                return existing
            event_id = _proposal_event_id(actor_id, operation_id)
            extra = {'proposal_intent': {'actor_id': actor_id,
                'operation_id': operation_id, 'material_digest': material_digest}}
        candidate = refresh_candidate(candidate)
        _append_candidate_event(db, kind, candidate, extra=extra,
                                event_id=event_id, commit=False)
        commit_attempted = True
        db.commit()
    except Exception as exc:
        cleaned = _learning_write_cleanup(db)
        if commit_attempted or not cleaned:
            raise LearningWriteUnknown(identity) from None
        from sqlalchemy.exc import IntegrityError
        if operation_id is not None and isinstance(exc, IntegrityError):
            raise ValueError('proposal_intent_conflict') from None
        raise
    return candidate


def load_candidate(
    db: Session,
    thread_id: str,
    candidate_id: str,
    source_kind: str = SOURCE_KIND_EMAIL,
) -> Optional[LearningCandidate]:
    from core.models import ConversationEvent

    rows = (
        db.query(ConversationEvent)
        .filter(
            ConversationEvent.conversation_id == str(thread_id or ""),
            ConversationEvent.kind.in_(sorted(_LEARNING_EVENT_KINDS)),
        )
        .order_by(ConversationEvent.created_at.desc(),
                  ConversationEvent.id.desc())
        .yield_per(100)
    )
    # Stream newest first: a fixed oldest-row cap can revive superseded state.
    for row in rows:
        try:
            payload = json.loads(row.payload_json or "{}")
        except (TypeError, ValueError):
            continue
        raw = payload.get("candidate")
        if not isinstance(raw, dict):
            continue
        if str(raw.get("candidate_id") or "") != str(candidate_id or ""):
            continue
        if str(raw.get("source_kind") or SOURCE_KIND_EMAIL) != str(source_kind):
            continue
        try:
            current = LearningCandidate.model_validate(raw)
        except Exception:
            continue
        if current.thread_id == str(thread_id or ""):
            return current
    return None


def list_candidates(
    db: Session,
    thread_id: str,
    *,
    workspace_id: str = "",
    tenant_id: str = "",
    source_kind: str = SOURCE_KIND_EMAIL,
) -> List[LearningCandidate]:
    from core.models import ConversationEvent

    rows = (
        db.query(ConversationEvent)
        .filter(
            ConversationEvent.conversation_id == str(thread_id or ""),
            ConversationEvent.kind.in_(sorted(_LEARNING_EVENT_KINDS)),
        )
        .order_by(ConversationEvent.created_at.asc(),
                  ConversationEvent.id.asc())
        .yield_per(100)
    )
    latest: Dict[str, LearningCandidate] = {}
    for row in rows:
        try:
            payload = json.loads(row.payload_json or "{}")
        except (TypeError, ValueError):
            continue
        raw = payload.get("candidate")
        if not isinstance(raw, dict):
            continue
        try:
            candidate = LearningCandidate.model_validate(raw)
        except Exception:
            continue
        if candidate.thread_id != str(thread_id or ""):
            continue
        if str(candidate.source_kind or SOURCE_KIND_EMAIL) != str(source_kind):
            continue
        if workspace_id and candidate.workspace_id != str(workspace_id):
            continue
        if tenant_id and candidate.tenant_id != str(tenant_id):
            continue
        latest[candidate.candidate_id] = candidate
    return list(latest.values())


# ---------------------------------------------------------------------------
# Read-only revision history (projection of the same append-only ledger)
# ---------------------------------------------------------------------------

HISTORY_DEFAULT_LIMIT = 20
HISTORY_MAX_LIMIT = 50
# The ledger has no candidate column, so a candidate's rows are selected by
# scanning this thread's learning events. The scan is bounded and the response
# reports when the bound was reached instead of implying full coverage.
HISTORY_SCAN_LIMIT = 2000
_HISTORY_VALUE_CHARS = 1200

# Fields the reader may compare between two stored snapshots. Values are only
# surfaced through the bounded summary below, never as raw source content.
_HISTORY_DIFF_FIELDS = (
    "proposed_lesson",
    "method_status",
    "applies_to",
    "context",
    "format_spec",
    "conditions",
    "decision_options",
    "commercial_terms",
    "method",
    "status",
)

# kind -> (payload key holding the recorded actor, actor role)
_HISTORY_ACTORS = {
    "learning_candidate_created": ("created_by", "author"),
    "learning_candidate_revised": ("changed_by", "author"),
    "learning_candidate_dependency_resolved": ("resolved_by", "author"),
    "learning_candidate_confirmed": ("reviewer", "reviewer"),
    "learning_candidate_promoted": ("reviewer", "reviewer"),
    "learning_candidate_rejected": ("reviewer", "reviewer"),
}

_HISTORY_CONTENT_KINDS = {
    "learning_candidate_revised",
    "learning_candidate_dependency_resolved",
}


def _recorded_at(value: Any) -> str:
    """Event time as stored. The column default is naive UTC."""
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return moment.isoformat()
    return str(value or "")


def _bounded_record(value: Any, limit: int = _HISTORY_VALUE_CHARS) -> Any:
    """Stored value when it fits; an explicit size marker when it does not.

    History stays bounded and never dumps more of a stored value than the
    review already shows. Truncation is reported, never silently cut.
    """
    try:
        encoded = json.dumps(value, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return {"_truncated": True}
    if len(encoded) <= limit:
        return value
    return {"_truncated": True, "_stored_chars": len(encoded)}


def _snapshot_summary(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Bounded, review-shaped projection of one stored candidate snapshot."""
    method = raw.get("method") if isinstance(raw.get("method"), dict) else {}
    applies_to = raw.get("applies_to") if isinstance(
        raw.get("applies_to"), list) else []
    decisions = raw.get("decision_options") if isinstance(
        raw.get("decision_options"), list) else []
    return {
        "revision": int(raw.get("revision") or 0),
        "status": str(raw.get("status") or ""),
        # Digest exactly as recorded at that write; it is not recomputed, so a
        # historical snapshot is never re-verified against current content.
        "recorded_digest": str(raw.get("digest") or ""),
        "proposed_lesson": _bounded(raw.get("proposed_lesson"), 2000),
        "method_status": str(raw.get("method_status") or ""),
        "applies_to": [_bounded(item, 80) for item in applies_to][:20],
        "decision_options": [_bounded(item, 80) for item in decisions][:20],
        "context": _bounded_record(raw.get("context") or {}),
        "format_spec": _bounded_record(raw.get("format_spec") or {}),
        "conditions": _bounded_record(raw.get("conditions") or {}),
        "commercial_terms": _bounded_record(
            raw.get("commercial_terms") or {}),
        "method": _bounded_record(method),
    }


def candidate_history(
    db: Session,
    *,
    thread_id: str,
    candidate_id: str,
    source_kind: str = SOURCE_KIND_EMAIL,
    workspace_id: str = "",
    tenant_id: str = "",
    limit: int = HISTORY_DEFAULT_LIMIT,
    offset: int = 0,
    export_all: bool = False,
    viewer_user_id: Optional[str] = None,
    private_source: bool = False,
) -> Dict[str, Any]:
    """Read the candidate's stored revision history. Writes nothing.

    Every row is selected by the exact candidate identity, thread, source kind
    and the caller's current workspace/tenant. A snapshot bound to another
    scope is excluded (and counted), so one workspace's revisions can never be
    read through another workspace's candidate. No current-state check is
    re-run here: an old snapshot keeps the status/digest it was written with.
    """
    from core.models import ConversationEvent

    try:
        kind = normalize_source_kind(source_kind)
    except ValueError:
        kind = ""
    try:
        page_limit = max(1, min(int(limit), HISTORY_MAX_LIMIT))
    except (TypeError, ValueError):
        page_limit = HISTORY_DEFAULT_LIMIT
    try:
        page_offset = max(0, int(offset))
    except (TypeError, ValueError):
        page_offset = 0

    if export_all:
        page_limit, page_offset = HISTORY_SCAN_LIMIT, 0

    rows = (
        db.query(ConversationEvent)
        .filter(
            ConversationEvent.conversation_id == str(thread_id or ""),
            ConversationEvent.kind.in_(sorted(_LEARNING_EVENT_KINDS)),
        )
        .order_by(ConversationEvent.created_at.desc(),
                  ConversationEvent.id.desc())
        .limit(HISTORY_SCAN_LIMIT + 1)
        .all()
    )
    scan_truncated = len(rows) > HISTORY_SCAN_LIMIT
    # Take the NEWEST rows when the scan bound is hit, then restore recorded
    # order for the before/after comparison.
    rows = list(reversed(rows[:HISTORY_SCAN_LIMIT]))

    matched: List[Tuple[Any, Dict[str, Any], Dict[str, Any]]] = []
    out_of_scope = 0
    for row in rows:
        try:
            payload = json.loads(row.payload_json or "{}")
        except (TypeError, ValueError):
            continue
        raw = payload.get("candidate")
        if not isinstance(raw, dict):
            continue
        if str(raw.get("candidate_id") or "") != str(candidate_id or ""):
            continue
        if str(raw.get("thread_id") or "") != str(thread_id or ""):
            continue
        if str(raw.get("source_kind") or SOURCE_KIND_EMAIL) != kind:
            continue
        if (str(raw.get("workspace_id") or "") != str(workspace_id or "")
                or str(raw.get("tenant_id") or "") != str(tenant_id or "")
                or row.workspace_id not in (None, "", workspace_id)
                or row.tenant_id not in (None, "", tenant_id)):
            out_of_scope += 1
            continue
        if private_source or is_private_learning_source(kind, raw.get("source_scope")):
            if not viewer_user_id or raw.get("source_owner_id") != viewer_user_id:
                out_of_scope += 1
                continue
        matched.append((row, payload, raw))

    events: List[Dict[str, Any]] = []
    previous_raw: Optional[Dict[str, Any]] = None
    for row, payload, raw in matched:
        kind_name = str(row.kind or "")
        actor_key, actor_role = _HISTORY_ACTORS.get(
            kind_name, ("", "system"))
        actor_value = payload.get(actor_key) if actor_key else None
        actor = str(actor_value or "").strip()
        reason_value = payload.get("reason")
        if not reason_value:
            if kind_name == "learning_candidate_invalidated":
                reason_value = raw.get("invalidated_reason")
            elif kind_name == "learning_candidate_rejected":
                reason_value = raw.get("rejected_reason")
        reason_text = _bounded(reason_value, 500)
        summary = _snapshot_summary(raw)
        changed_fields: List[str] = []
        if previous_raw is not None:
            changed_fields = sorted(
                field for field in _HISTORY_DIFF_FIELDS
                if previous_raw.get(field) != raw.get(field))
        is_content_change = kind_name in _HISTORY_CONTENT_KINDS
        events.append({
            "event_id": str(row.id),
            "kind": kind_name,
            "recorded_at": _recorded_at(row.created_at),
            "revision": summary["revision"],
            "status": summary["status"],
            "recorded_digest": summary["recorded_digest"],
            "actor": actor or None,
            "actor_role": actor_role,
            # Missing means it genuinely was not recorded at that write.
            "reason": reason_text or None,
            "reason_recorded": bool(reason_text),
            "changed_fields": changed_fields,
            "before": (
                _snapshot_summary(previous_raw)
                if is_content_change and previous_raw is not None else None),
            "after": summary if is_content_change else None,
        })
        previous_raw = raw

    events.reverse()  # newest recorded first
    total = len(events)
    page = events[page_offset:page_offset + page_limit]
    return {
        "thread_id": str(thread_id or ""),
        "source_kind": kind,
        "candidate_id": str(candidate_id or ""),
        "events": page,
        "coverage": {
            "history_complete": bool(
                not scan_truncated
                and not out_of_scope
                and page_offset == 0
                and len(page) == total),
            "scan_limit": HISTORY_SCAN_LIMIT,
            "scan_truncated": scan_truncated,
            "out_of_scope_events_excluded": out_of_scope,
            "total_events": total,
            "returned": len(page),
            "limit": page_limit,
            "offset": page_offset,
            "has_more": page_offset + len(page) < total,
        },
        # This ledger has no signature or hash-chain mechanism; say so rather
        # than implying tamper evidence that does not exist.
        "signatures": {
            "present": False,
            "detail": (
                "Append-only ConversationEvent rows. This ledger has no "
                "signature or hash-chain mechanism."),
        },
        "read_only": True,
    }


def _find_edge(candidate: LearningCandidate,
               dep: LearningDependency) -> Optional[ReferenceEdge]:
    if dep.edge_id:
        return next(
            (edge for edge in candidate.references
             if edge.edge_id == dep.edge_id), None)
    return next(
        (edge for edge in candidate.references
         if edge.relation == dep.kind
         and edge.resolution_status != "resolved"), None)


@_guarded_candidate_mutation
def resolve_dependency(
    db: Session,
    candidate: LearningCandidate,
    dependency_id: str,
    *,
    catalog: Sequence[ResourceBinding | Dict[str, Any]] = (),
    resource_id: str = "",
    column: str = "",
    unit: str = "",
    value: Any = None,
    method_status: Optional[str] = None,
    confirmed_by: str = "",
    expected_revision: Optional[int] = None,
    expected_status: Optional[str] = None,
) -> LearningCandidate:
    """Apply one user answer to a dependency, then require review again."""
    if expected_revision is not None and int(expected_revision) != int(
            candidate.revision):
        raise ValueError("candidate_revision_changed")
    if expected_status and str(expected_status) != str(candidate.status):
        raise ValueError("candidate_status_changed")
    dep = next(
        (item for item in candidate.dependencies
         if item.dependency_id == str(dependency_id)), None)
    if dep is None:
        raise ValueError("dependency_not_found")

    resources = [
        item if isinstance(item, ResourceBinding)
        else ResourceBinding.model_validate(item)
        for item in (catalog or [])
    ]

    if dep.kind in ("attachment", "calculation_input", "policy_reference",
                    "example", "supersedes", "context", "method_reference"):
        if not resource_id:
            raise ValueError("resource_id_required")
        target = next(
            (item for item in resources
             if str(item.resource_id) == str(resource_id)), None)
        if target is None:
            raise ValueError("resource_not_found")
        if not _in_scope(target, candidate.workspace_id, candidate.tenant_id):
            raise ValueError("resource_outside_scope")
        unavailable = _resource_unavailable_reason(target)
        if unavailable:
            raise ValueError(f"resource_{unavailable}")
        edge = _find_edge(candidate, dep)
        if edge is None:
            raise ValueError("reference_edge_not_found")
        edge.target_binding = target
        edge.resolution_status = "resolved"
        edge.resolution_basis = "user_confirmed"
        edge.confirmed_by = confirmed_by or "user"
        edge.detail = "Resolved by explicit user confirmation."
    elif dep.kind in ("method", "unit"):
        target_concept = dep.concept
        if not target_concept:
            target_concept = next(
                (item.concept for item in candidate.method.inputs
                 if item.unit_required and not item.unit), "")
        if column:
            for item in candidate.method.inputs:
                if (not target_concept or item.concept == target_concept) \
                        and not item.column:
                    item.column = _bounded(column, 120)
                    break
        if unit:
            for item in candidate.method.inputs:
                if (not target_concept or item.concept == target_concept) \
                        and not item.unit:
                    item.unit = _bounded(unit, 40)
                    break
        if value is not None:
            if isinstance(value, dict):
                candidate.method = MethodSpec.model_validate(value)
                candidate.method_status = method_status or "explicit"
            else:
                candidate.method.assumptions.append(
                    _bounded(f"{dep.question} -> {value}", 300))
        if method_status is not None:
            candidate.method_status = method_status
        if not column and not unit and value is None and method_status is None:
            raise ValueError("dependency_answer_required")
    elif dep.kind == "mapping":
        key = next(
            (k for k, v in (candidate.context or {}).items()
             if isinstance(v, dict) and "value" in v
             and not _bounded(v.get("field"))),
            None)
        if not key:
            raise ValueError("mapping_context_not_found")
        candidate.context[key] = {
            **dict(candidate.context.get(key) or {}),
            "field": _bounded(column or value, 120),
        }
    elif dep.kind == "applicability":
        if value is None:
            raise ValueError("dependency_answer_required")
        candidate.applies_to.append(_bounded(value, 80))
    else:
        raise ValueError(f"unsupported_dependency_kind:{dep.kind}")

    # Any dependency change invalidates a prior approval.
    candidate.revision += 1
    candidate.confirmed_by = None
    candidate.confirmed_revision = None
    candidate.confirmed_digest = None
    candidate.status = "draft"
    candidate = refresh_candidate(candidate)
    _append_candidate_event(
        db, "learning_candidate_dependency_resolved", candidate,
        extra={"dependency_id": dependency_id,
               "resolved_by": confirmed_by or "user"},
        commit=False)
    return candidate


@_guarded_candidate_mutation
def revise_candidate(
    db: Session,
    candidate: LearningCandidate,
    *,
    proposed_lesson: Optional[str] = None,
    method: Optional[MethodSpec | Dict[str, Any]] = None,
    method_status: Optional[str] = None,
    applies_to: Optional[Sequence[str]] = None,
    context: Optional[Dict[str, Any]] = None,
    format_spec: Optional[Dict[str, Any]] = None,
    conditions: Optional[Dict[str, Any]] = None,
    decision_options: Optional[Sequence[str]] = None,
    commercial_terms: Optional[Dict[str, Any]] = None,
    expected_revision: Optional[int] = None,
    expected_status: Optional[str] = None,
    changed_by: str = "",
    reason: str = "",
) -> LearningCandidate:
    """Change candidate content; any prior approval is no longer valid.

    A correction keeps the candidate identity, source and every field that
    was not passed, so it cannot silently fork a second proposal. Rejected
    and invalidated candidates are terminal: their evidence must produce a
    fresh proposal instead of resurrecting the old one. Revising an already
    promoted candidate retires the promoted lesson through the existing
    revalidation channel before the new revision becomes reviewable.

    ``reason`` is optional, reviewer-authored plain text. It is recorded on
    the revised event only when the caller actually supplied one; no default
    rationale is invented. ``changed_by`` must be the server-derived actor.
    """
    if candidate.status in ("rejected", "invalidated"):
        raise ValueError(f"candidate_{candidate.status}")
    if expected_revision is not None and int(expected_revision) != int(
            candidate.revision):
        raise ValueError("candidate_revision_changed")
    if expected_status and str(expected_status) != str(candidate.status):
        raise ValueError("candidate_status_changed")
    # Validate a terms correction BEFORE any promoted-lesson retirement or
    # other mutation. An invalid proposal writes nothing at all.
    normalized_terms = (
        normalize_commercial_terms(commercial_terms)
        if commercial_terms is not None else None)
    _require_service_unit_price_admission(
        commercial_terms=(
            normalized_terms if commercial_terms is not None
            else candidate.commercial_terms),
        context=(dict(context) if context is not None else candidate.context),
        email_source_binding=candidate.email_source_binding,
        source_kind=candidate.source_kind,
    )
    if candidate.status == "promoted" and candidate.promoted_entry_id:
        _mark_promoted_lesson_stale(
            db, candidate, "candidate_revised", commit=False, strict=True)
    if proposed_lesson is not None:
        candidate.proposed_lesson = _bounded(proposed_lesson, 2000)
    if method is not None:
        candidate.method = (
            method if isinstance(method, MethodSpec)
            else MethodSpec.model_validate(method))
    if method_status is not None:
        candidate.method_status = method_status
    if applies_to is not None:
        candidate.applies_to = [
            _bounded(item, 80) for item in applies_to if _bounded(item, 80)]
    if context is not None:
        candidate.context = dict(context)
    if format_spec is not None:
        candidate.format_spec = dict(format_spec)
    if conditions is not None:
        candidate.conditions = dict(conditions)
    if decision_options is not None:
        candidate.decision_options = [
            _bounded(item, 80) for item in decision_options
            if _bounded(item, 80)
        ][:20]
    if commercial_terms is not None:
        # Omitted terms keep the reviewed mapping; an explicit empty mapping
        # is a correction that clears it. Both are visible in history.
        candidate.commercial_terms = normalized_terms or {}
    candidate.revision += 1
    candidate.confirmed_by = None
    candidate.confirmed_revision = None
    candidate.confirmed_digest = None
    candidate.status = "draft"
    candidate = refresh_candidate(candidate)
    revision_extra: Dict[str, Any] = {
        # The actor is server-derived by the route, never a client claim, and
        # the timestamp is the server clock at this write.
        "changed_by": changed_by,
        "changed_at": _now_iso(),
    }
    recorded_reason = _bounded(reason, 500)
    if recorded_reason:
        revision_extra["reason"] = recorded_reason
    _append_candidate_event(
        db, "learning_candidate_revised", candidate,
        extra=revision_extra, commit=False)
    return candidate


@_guarded_candidate_mutation
def confirm_candidate(
    db: Session,
    candidate: LearningCandidate,
    *,
    reviewer: str,
    expected_revision: Optional[int] = None,
    expected_status: Optional[str] = None,
) -> LearningCandidate:
    if expected_revision is not None and int(expected_revision) != int(
            candidate.revision):
        raise ValueError("candidate_revision_changed")
    if expected_status and str(expected_status) != str(candidate.status):
        raise ValueError("candidate_status_changed")
    readiness = candidate_readiness(candidate)
    if not readiness["review_ready"]:
        raise ValueError("candidate_not_review_ready")
    candidate.status = "confirmed"
    candidate.confirmed_by = str(reviewer or "")
    candidate.confirmed_revision = candidate.revision
    candidate.confirmed_digest = _candidate_digest(candidate)
    _append_candidate_event(
        db, "learning_candidate_confirmed", candidate,
        extra={"reviewer": reviewer}, commit=False)
    return candidate


@_guarded_candidate_mutation
def reject_candidate(
    db: Session,
    candidate: LearningCandidate,
    *,
    reviewer: str,
    reason: str = "",
    expected_revision: Optional[int] = None,
    expected_status: Optional[str] = None,
) -> LearningCandidate:
    if expected_revision is not None and int(expected_revision) != int(
            candidate.revision):
        raise ValueError("candidate_revision_changed")
    if expected_status and str(expected_status) != str(candidate.status):
        raise ValueError("candidate_status_changed")
    candidate.status = "rejected"
    candidate.rejected_by = str(reviewer or "")
    candidate.rejected_reason = _bounded(reason, 500)
    _append_candidate_event(
        db, "learning_candidate_rejected", candidate,
        extra={"reviewer": reviewer, "reason": candidate.rejected_reason},
        commit=False)
    return candidate


@_guarded_candidate_mutation
def promote_candidate(
    db: Session,
    candidate: LearningCandidate,
    *,
    reviewer: str,
    expected_revision: Optional[int] = None,
    expected_digest: Optional[str] = None,
    expected_status: Optional[str] = None,
    catalog: Sequence[ResourceBinding | Dict[str, Any]] = (),
) -> Dict[str, Any]:
    """Write an approved candidate through the one teaching journal."""
    if candidate.status in ("rejected", "invalidated"):
        raise ValueError(f"candidate_{candidate.status}")
    if expected_revision is not None and int(expected_revision) != int(
            candidate.revision):
        raise ValueError("candidate_revision_changed")
    if expected_status and str(expected_status) != str(candidate.status):
        raise ValueError("candidate_status_changed")
    if (candidate.confirmed_revision != candidate.revision
            or candidate.confirmed_digest != _candidate_digest(candidate)):
        raise ValueError("candidate_not_confirmed_at_current_revision")
    if expected_digest and str(expected_digest) != _candidate_digest(candidate):
        raise ValueError("candidate_digest_changed")
    readiness = candidate_readiness(candidate)
    if not readiness["review_ready"]:
        raise ValueError("candidate_not_review_ready")
    if catalog:
        resources = [
            item if isinstance(item, ResourceBinding)
            else ResourceBinding.model_validate(item)
            for item in catalog
        ]
        current = {str(item.resource_id): item for item in resources}
        for edge in candidate.references:
            if edge.target_binding is None:
                continue
            binding = current.get(str(edge.target_binding.resource_id))
            if binding is None:
                raise ValueError(
                    f"candidate_reference_missing:"
                    f"{edge.target_binding.resource_id}")
            if str(binding.source_version) != str(
                    edge.target_binding.source_version):
                raise ValueError(
                    f"candidate_reference_stale:"
                    f"{edge.target_binding.resource_id}")
            unavailable = _resource_unavailable_reason(binding)
            if unavailable:
                raise ValueError(
                    f"candidate_reference_{unavailable}:"
                    f"{edge.target_binding.resource_id}")

    from core.student_learning_service import journal_standing_lesson_entry

    details = {
        "conversation_learning": {
            "schema": SCHEMA_VERSION,
            "candidate_id": candidate.candidate_id,
            "revision": candidate.revision,
            "digest": _candidate_digest(candidate),
            "thread_id": candidate.thread_id,
            "source_kind": candidate.source_kind,
            "source_scope": candidate.source_scope,
            "source_owner_id": candidate.source_owner_id,
            "source_revision": candidate.source_revision,
            "agent_id": candidate.agent_id,
            "workspace_id": candidate.workspace_id,
            "tenant_id": candidate.tenant_id,
            "applies_to": list(candidate.applies_to),
            "context": candidate.context,
            "format_spec": dict(candidate.format_spec),
            "conditions": dict(candidate.conditions),
            "decision_options": list(candidate.decision_options),
            "method": candidate.method.model_dump(mode="json"),
            "method_status": candidate.method_status,
            "references": [
                {
                    "edge_id": edge.edge_id,
                    "origin_message_id": edge.origin_message_id,
                    "origin_span": edge.origin_span,
                    "reference_text": edge.reference_text,
                    "relation": edge.relation,
                    "resolution_status": edge.resolution_status,
                    "resolution_basis": edge.resolution_basis,
                    "resource_id": (
                        edge.target_binding.resource_id
                        if edge.target_binding else None),
                    "source_version": (
                        edge.target_binding.source_version
                        if edge.target_binding else None),
                }
                for edge in candidate.references
            ],
            "dependencies": [
                dep.model_dump(mode="json") for dep in candidate.dependencies
            ],
            "reviewed_by": reviewer,
            "promoted_at": _now_iso(),
        }
    }
    if candidate.commercial_terms:
        details["conversation_learning"]["commercial_terms"] = dict(
            candidate.commercial_terms)
    if candidate.email_source_binding:
        details["conversation_learning"]["email_source_binding"] = dict(
            candidate.email_source_binding)
    if candidate.source_kind == SOURCE_KIND_EMAIL and candidate.exact_authority_revision:
        details["conversation_learning"]["screened_email_statement"] = {
            "message_id": candidate.authority_message_id,
            "revision": candidate.exact_authority_revision,
            "authored_sha256": hashlib.sha256(
                candidate.authority_excerpt.encode("utf-8")).hexdigest(),
        }
    entry = journal_standing_lesson_entry(
        db,
        candidate.agent_id,
        candidate.proposed_lesson,
        source="teacher",
        topic=f"conversation:{candidate.thread_id}",
        teacher_agent_id=str(reviewer or "human_supervisor"),
        details=details,
        context=dict(candidate.context),
        applies_to=(
            list(candidate.applies_to) if candidate.format_spec else None),
        format_spec=dict(candidate.format_spec) or None,
        conditions=dict(candidate.conditions) or None,
        decision_options=list(candidate.decision_options) or None,
        workspace_id=candidate.workspace_id,
        commit=False,
    )
    if entry is None:
        raise ValueError("lesson_not_journaled")
    candidate.status = "promoted"
    candidate.promoted_entry_id = str(entry.get("id") or "")
    _append_candidate_event(
        db, "learning_candidate_promoted", candidate,
        extra={"reviewer": reviewer, "entry_id": candidate.promoted_entry_id},
        commit=False)
    return {
        "candidate": candidate,
        "entry": entry,
        "lesson_id": candidate.promoted_entry_id,
    }


def method_from_lesson(entry: Dict[str, Any]) -> Optional[MethodSpec]:
    """Read the structured method a promoted lesson carries.

    Returns None for ordinary lessons or malformed provenance. The lesson
    text remains the human-authored rule; the method is the validated
    executable part.
    """
    if not isinstance(entry, dict):
        return None
    details = entry.get("details") if isinstance(entry.get("details"),
                                                dict) else {}
    learning = details.get("conversation_learning") if isinstance(
        details.get("conversation_learning"), dict) else {}
    if str(learning.get("method_status") or "") == "not_applicable":
        return None
    method = learning.get("method")
    if not isinstance(method, dict):
        return None
    try:
        return MethodSpec.model_validate(method)
    except Exception:
        return None


def apply_lesson_method(
    entry: Dict[str, Any],
    rows: Sequence[Dict[str, Any]],
    *,
    field_mapping: Optional[Dict[str, str]] = None,
    context: Optional[Dict[str, Any]] = None,
    workspace_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Apply a promoted lesson's validated method, or refuse if it has none.

    Applicability is evaluated from the journal entry's top-level context,
    not from provenance metadata alone. A wrong or incomplete task context
    blocks the calculation before any arithmetic runs.
    """
    from core.artifact_teaching import evaluate_lesson_context

    applicability = evaluate_lesson_context(
        entry.get("context") or {},
        context or {},
        workspace_id=workspace_id or entry.get("workspace_id"),
    )
    if applicability.get("status") == "not_applicable":
        return {
            "status": "blocked",
            "reason": "teaching_context_mismatch",
            "applicability": applicability,
        }
    if applicability.get("status") == "needs_context":
        return {
            "status": "blocked",
            "reason": "teaching_context_required",
            "applicability": applicability,
        }
    if applicability.get("status") == "conflict":
        return {
            "status": "blocked",
            "reason": "teaching_context_conflict",
            "applicability": applicability,
        }
    method = method_from_lesson(entry)
    if method is None:
        return {
            "status": "blocked",
            "reason": "lesson_has_no_confirmed_method",
            "applicability": applicability,
        }
    return apply_confirmed_method(
        method, rows, field_mapping=field_mapping, context=context)



def applicable_method_lessons(
    db: Session,
    agent_id: str,
    task_context: Optional[Dict[str, Any]],
    *,
    workspace_id: Optional[str] = None,
    limit: int = 50,
) -> Dict[str, Any]:
    """Applicable method lessons at the highest matching specificity.

    Equally specific, different methods are a real conflict; recency never
    chooses one. A more specific lesson outranks a global one.
    """
    from core.artifact_teaching import evaluate_lesson_context
    from core.student_learning_service import get_agent_lessons

    lessons = get_agent_lessons(
        db, str(agent_id), limit=limit, include_context_bound=True)
    applicable: List[Dict[str, Any]] = []
    for entry in lessons:
        method = method_from_lesson(entry)
        if method is None:
            continue
        evaluation = evaluate_lesson_context(
            entry.get("context") or {},
            task_context or {},
            workspace_id=workspace_id or entry.get("workspace_id"),
        )
        if evaluation.get("status") != "applicable":
            continue
        applicable.append({
            "entry": entry,
            "method": method,
            "specificity": int(evaluation.get("specificity") or 0),
            "applicability": evaluation,
        })
    if not applicable:
        return {"status": "not_applicable", "lessons": []}
    top = max(item["specificity"] for item in applicable)
    top_items = [item for item in applicable if item["specificity"] == top]
    signatures = {
        json.dumps(item["method"].model_dump(mode="json"), sort_keys=True)
        for item in top_items
    }
    status = "conflict" if len(signatures) > 1 else "applicable"
    return {"status": status, "specificity": top, "lessons": top_items}


@_guarded_candidate_mutation
def invalidate_candidate(
    db: Session,
    candidate: LearningCandidate,
    *,
    reason: str,
    mark_lesson_stale: bool = False,
) -> LearningCandidate:
    if mark_lesson_stale:
        _mark_promoted_lesson_stale(db, candidate, reason, commit=False, strict=True)
    candidate.status = "invalidated"
    candidate.invalidated_reason = _bounded(reason, 500)
    _append_candidate_event(
        db, "learning_candidate_invalidated", candidate,
        extra={"reason": candidate.invalidated_reason}, commit=False)
    return candidate


def _mark_promoted_lesson_stale(
    db: Session,
    candidate: LearningCandidate,
    reason: str,
    *,
    commit: bool = True,
    strict: bool = False,
) -> None:
    """Mark the promoted lesson for revalidation without deleting it.

    The raw journal keeps the old lesson and its provenance; work-time
    retrieval skips entries whose structured provenance says revalidation is
    required. The candidate remains the review handle for the new version.
    """
    if not candidate.promoted_entry_id:
        return
    try:
        from sqlalchemy.orm.attributes import flag_modified

        from core.models import AgentRegistry

        agent = db.query(AgentRegistry).filter(
            AgentRegistry.id == candidate.agent_id).first()
        if agent is None:
            return
        config = agent.configuration if isinstance(
            agent.configuration, dict) else {}
        learning = dict(config.get("learning") or {})
        log = list(learning.get("log") or [])
        changed = False
        for entry in log:
            if str(entry.get("id") or "") != str(
                    candidate.promoted_entry_id):
                continue
            details = dict(entry.get("details") or {})
            provenance = dict(
                details.get("conversation_learning") or {})
            provenance["revalidation_required"] = True
            provenance["revalidation_reason"] = _bounded(reason, 500)
            details["conversation_learning"] = provenance
            entry["details"] = details
            entry["stale"] = True
            changed = True
        if changed:
            learning["log"] = log
            config = {**config, "learning": learning}
            agent.configuration = config
            flag_modified(agent, "configuration")
            if commit:
                db.commit()
            else:
                db.flush()
    except Exception as exc:  # noqa: BLE001 — staleness must not break review
        if strict:
            # A correction promises to retire the old guidance atomically.
            # If that write cannot be staged, abort the correction instead of
            # committing new content while the old lesson stays usable.
            raise
        logger.debug("promoted lesson revalidation mark skipped: %s", exc)


def revalidate_source_candidate(
    db: Session,
    candidate: LearningCandidate,
    *,
    reason: str,
    authority=None,
) -> LearningCandidate:
    """Bound source changed or disappeared: invalidate review and mark lesson stale.

    The promoted human-reviewed lesson remains in the journal with provenance;
    the normal get_agent_lessons consumer skips it while revalidation is
    required. This is the same staleness channel used by resource changes.
    """
    return invalidate_candidate(db, candidate, reason=reason,
                                mark_lesson_stale=True, authority=authority)


def revalidate_candidate(
    db: Session,
    candidate: LearningCandidate,
    catalog: Sequence[ResourceBinding | Dict[str, Any]],
    *, authority=None,
) -> LearningCandidate:
    """Invalidate reuse when a governing resource changed; keep the lesson."""
    resources = [
        item if isinstance(item, ResourceBinding)
        else ResourceBinding.model_validate(item)
        for item in (catalog or [])
    ]
    current = {str(item.resource_id): item for item in resources}
    for edge in candidate.references:
        if edge.target_binding is None:
            continue
        binding = current.get(str(edge.target_binding.resource_id))
        reason = ""
        if binding is None:
            reason = f"resource_missing:{edge.target_binding.resource_id}"
        elif str(binding.source_version) != str(
                edge.target_binding.source_version):
            reason = (
                f"source_version_changed:"
                f"{edge.target_binding.resource_id}")
        else:
            unavailable = _resource_unavailable_reason(binding)
            if unavailable:
                reason = (
                    f"resource_{unavailable}:"
                    f"{edge.target_binding.resource_id}")
        if reason:
            return invalidate_candidate(db, candidate, reason=reason,
                                        mark_lesson_stale=True, authority=authority)
    return candidate


def review_payload(candidate: LearningCandidate) -> Dict[str, Any]:
    readiness = candidate_readiness(candidate)
    payload = {
        "candidate_id": candidate.candidate_id,
        "status": candidate.status,
        "revision": candidate.revision,
        "digest": _candidate_digest(candidate),
        "review_ready": readiness["review_ready"],
        "evidence_screen": readiness["evidence_screen"],
        "source_kind": candidate.source_kind,
        "source_scope": candidate.source_scope,
        "source_owner_id": candidate.source_owner_id,
        "source_revision": candidate.source_revision,
        "evidence_coverage": candidate.evidence_coverage,
        "proposed_lesson": candidate.proposed_lesson,
        "where_it_applies": {
            "applies_to": list(candidate.applies_to),
            "context": candidate.context,
        },
        "commercial_terms": dict(candidate.commercial_terms),
        "artifact_and_protocol": {
            "format_spec": dict(candidate.format_spec),
            "conditions": dict(candidate.conditions),
            "decision_options": list(candidate.decision_options),
        },
        "referenced_data_and_versions": [
            {
                "reference": edge.reference_text,
                "relation": edge.relation,
                "status": edge.resolution_status,
                "basis": edge.resolution_basis,
                "resource_id": (
                    edge.target_binding.resource_id
                    if edge.target_binding else None),
                "file_name": (
                    edge.target_binding.original_file_name
                    if edge.target_binding else None),
                "sheet": (
                    edge.target_binding.sheet
                    if edge.target_binding else None),
                "locator": (
                    edge.target_binding.locator
                    if edge.target_binding else {}),
                "source_version": (
                    edge.target_binding.source_version
                    if edge.target_binding else None),
                "candidates": [
                    _candidate_payload(item) for item in edge.candidates
                ],
            }
            for edge in candidate.references
        ],
        "method_and_assumptions": {
            "method_status": candidate.method_status,
            "method": candidate.method.model_dump(mode="json"),
        },
        "exceptions": list(candidate.method.exceptions),
        "unresolved_questions": [
            {
                "dependency_id": dep.dependency_id,
                "kind": dep.kind,
                "status": dep.status,
                "question": dep.question,
                "resource_id": (
                    dep.binding.resource_id if dep.binding else None),
            }
            for dep in readiness["dependencies"]
            if dep.required and dep.status not in ("resolved", "not_applicable")
        ],
        "supporting_messages": [
            {
                "message_id": message_id,
                "is_authority": message_id == candidate.authority_message_id,
            }
            for message_id in candidate.evidence_message_ids
        ],
        "authority": {
            "message_id": candidate.authority_message_id,
            "excerpt": candidate.authority_excerpt,
        },
        "confirmed_by": candidate.confirmed_by,
        "confirmed_revision": candidate.confirmed_revision,
        "rejected_by": candidate.rejected_by,
        "rejected_reason": candidate.rejected_reason,
        "invalidated_reason": candidate.invalidated_reason,
        "promoted_entry_id": candidate.promoted_entry_id,
    }
    if candidate.email_source_binding:
        payload["email_source_binding"] = dict(candidate.email_source_binding)
    return payload


# ---------------------------------------------------------------------------
# Deterministic method application (allowlisted, no eval)
# ---------------------------------------------------------------------------

_OPERATIONS = {"sum", "count", "multiply_sum", "percentage", "ratio"}


def _dec(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip().replace(",", "")
    if not text or text.lower() in {
            "nan", "none", "null", "n/a", "na", "-", "—"}:
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def _row_matches(row: Dict[str, Any], condition: Dict[str, Any]) -> bool:
    field = str(condition.get("field") or "")
    if not field:
        return True
    actual = row.get(field)
    if "equals" in condition:
        return str(actual) == str(condition.get("equals"))
    if "not_equals" in condition:
        return str(actual) != str(condition.get("not_equals"))
    if "in" in condition and isinstance(condition.get("in"), (list, tuple)):
        return str(actual) in {str(item) for item in condition["in"]}
    if "not_in" in condition and isinstance(condition.get("not_in"),
                                            (list, tuple)):
        return str(actual) not in {str(item) for item in condition["not_in"]}
    if "contains" in condition:
        return str(condition.get("contains")) in str(actual)
    return True


def apply_confirmed_method(
    method: MethodSpec | Dict[str, Any],
    rows: Sequence[Dict[str, Any]],
    *,
    method_status: str = "explicit",
    field_mapping: Optional[Dict[str, str]] = None,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Apply an explicit method to rows with Decimal arithmetic.

    This is a bounded allowlist (sum/count/multiply_sum/percentage/ratio),
    never ``eval`` and never a model-generated program. It refuses to guess
    a unit, a missing input or an unsupported operation.
    """
    if method_status != "explicit":
        return {
            "status": "blocked",
            "reason": "method_not_explicit",
            "method_status": method_status,
        }
    model = (method if isinstance(method, MethodSpec)
             else MethodSpec.model_validate(method or {}))
    mapping = dict(field_mapping or {})
    if model.operation not in _OPERATIONS:
        return {
            "status": "blocked",
            "reason": "unsupported_operation",
            "operation": model.operation,
        }
    if not model.inputs:
        return {"status": "blocked", "reason": "no_inputs"}

    resolved_inputs: List[Tuple[MethodInput, str]] = []
    missing: List[str] = []
    for item in model.inputs:
        column = mapping.get(item.concept) or item.column
        if not column:
            missing.append(f"column:{item.concept}")
            continue
        if item.unit_required and not _bounded(item.unit):
            missing.append(f"unit:{item.concept}")
            continue
        resolved_inputs.append((item, column))
    if missing:
        return {
            "status": "blocked",
            "reason": "missing_required_inputs",
            "missing": missing,
        }

    selected = []
    for row in rows:
        if not all(_row_matches(row, cond)
                   for cond in model.decision_conditions):
            continue
        if any(_row_matches(row, exc) for exc in model.exceptions):
            continue
        selected.append(row)

    values: Dict[str, List[Decimal]] = {}
    missing_values: Dict[str, int] = {}
    for item, column in resolved_inputs:
        numbers: List[Decimal] = []
        absent = 0
        for row in selected:
            number = _dec(row.get(column))
            if number is None:
                absent += 1
            else:
                numbers.append(number)
        if item.required and absent:
            missing_values[item.concept] = absent
        values[item.concept] = numbers
    if missing_values:
        return {
            "status": "blocked",
            "reason": "missing_required_values",
            "missing_values": missing_values,
            "selected_rows": len(selected),
        }

    if model.operation == "count":
        result = Decimal(len(selected))
    elif model.operation == "sum":
        result = sum(values[resolved_inputs[0][0].concept], Decimal("0"))
    elif model.operation == "multiply_sum":
        if len(resolved_inputs) < 2:
            return {"status": "blocked", "reason": "two_inputs_required"}
        left = values[resolved_inputs[0][0].concept]
        right = values[resolved_inputs[1][0].concept]
        result = sum((a * b for a, b in zip(left, right)), Decimal("0"))
    elif model.operation == "percentage":
        if len(resolved_inputs) < 2:
            return {"status": "blocked", "reason": "two_inputs_required"}
        base = sum(values[resolved_inputs[0][0].concept], Decimal("0"))
        rate = sum(values[resolved_inputs[1][0].concept], Decimal("0"))
        result = base * rate / Decimal("100")
    else:  # ratio
        if len(resolved_inputs) < 2:
            return {"status": "blocked", "reason": "two_inputs_required"}
        numerator = sum(values[resolved_inputs[0][0].concept], Decimal("0"))
        denominator = sum(values[resolved_inputs[1][0].concept], Decimal("0"))
        if denominator == 0:
            return {"status": "blocked", "reason": "zero_denominator"}
        result = numerator / denominator

    places = model.rounding.get("places")
    if places is not None:
        try:
            places = int(places)
            quantum = Decimal("1").scaleb(-places)
            result = result.quantize(quantum, rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError):
            return {"status": "blocked", "reason": "invalid_rounding"}

    return {
        "status": "applied",
        "operation": model.operation,
        "value": format(result.normalize(), "f"),
        "unit": model.output_unit,
        "selected_rows": len(selected),
        "input_totals": {
            concept: format(sum(numbers, Decimal("0")).normalize(), "f")
            for concept, numbers in values.items()
        },
        "assumptions": list(model.assumptions),
        "context": dict(context or {}),
    }


# ---------------------------------------------------------------------------
# Local email-canvas evidence collection (no live mailbox access)
# ---------------------------------------------------------------------------

def _resource_from_dataset_entry(entry: Any) -> ResourceBinding:
    columns = list(getattr(entry, "columns_json", None) or [])
    return ResourceBinding(
        resource_id=str(getattr(entry, "id", "") or ""),
        dataset_name=str(getattr(entry, "dataset_name", "") or ""),
        source=str(getattr(entry, "source", "") or ""),
        source_kind=str(getattr(entry, "source_kind", "") or ""),
        external_id=str(getattr(entry, "external_id", "") or ""),
        original_file_name=str(getattr(entry, "file_name", "") or ""),
        representation="parquet",
        source_version=str(getattr(entry, "content_hash", "") or ""),
        sheet=str(getattr(entry, "entity_name", "") or ""),
        locator={"sheet": str(getattr(entry, "entity_name", "") or "")},
        columns=columns,
        numeric_columns=[],
        row_count=getattr(entry, "row_count", None),
        coverage={"known": True, "truncated": False},
        access_scope={
            "workspace_id": str(getattr(entry, "workspace_id", "") or ""),
            "tenant_id": str(getattr(entry, "tenant_id", "") or ""),
            "user_id": str(getattr(entry, "created_by", "") or ""),
        },
        workspace_id=str(getattr(entry, "workspace_id", "") or ""),
        tenant_id=str(getattr(entry, "tenant_id", "") or ""),
        status=str(getattr(entry, "status", "") or "active"),
    )


def _message_from_canvas_dict(raw: Dict[str, Any], *,
                              mailbox_owner: str) -> MessageEvidence:
    attachments = []
    for item in raw.get("attachments") or []:
        if not isinstance(item, dict):
            continue
        ingestion = item.get("ingestion") if isinstance(
            item.get("ingestion"), dict) else {}
        attachments.append(AttachmentEvidence(
            attachment_id=str(item.get("attachment_id") or ""),
            provider=str(item.get("provider") or ""),
            message_id=str(item.get("message_id") or raw.get("message_id") or ""),
            filename=str(item.get("filename") or ""),
            content_type=str(item.get("content_type") or ""),
            size=int(item.get("size") or 0),
            sha256=str(item.get("sha256") or ""),
            resource_id=(
                str(ingestion.get("doc_id"))
                if ingestion.get("doc_id") else None),
            ingestion_status=str(ingestion.get("status") or "unknown"),
            inline=bool(item.get("is_inline")),
        ))
    body = str(raw.get("body") or "")
    authored, quoted = split_authored_quoted(body)
    return MessageEvidence(
        message_id=str(raw.get("message_id") or ""),
        provider=str(raw.get("provider") or "email_canvas"),
        content_sha256=hashlib.sha256(body.encode("utf-8")).hexdigest()
        if body else "",
        mailbox_owner=mailbox_owner,
        sender=str(raw.get("from_email") or ""),
        recipients=[str(item) for item in raw.get("to_emails") or []],
        cc=[str(item) for item in raw.get("cc_emails") or []],
        sent_at=str(raw.get("timestamp") or raw.get("sent_at") or ""),
        received_at=str(raw.get("received_at") or ""),
        body=body,
        authored_segments=[authored] if authored else [],
        quoted_segments=[quoted] if quoted else [],
        attachments=attachments,
        reply_to_message_id=str(
            raw.get("in_reply_to") or raw.get("reply_to_message_id") or ""),
        references=[str(item) for item in raw.get("references") or []],
        source_access_status="available",
    )


def list_email_threads(
    db: Session,
    user: Any,
    *,
    limit: int = 50,
    audit_limit: int = 500,
) -> List[Dict[str, Any]]:
    """Local email threads available for review, without a provider call."""
    from core.models import Canvas, CanvasAudit

    workspace_id = str(getattr(user, "workspace_id", "") or "default")
    tenant_id = str(getattr(user, "tenant_id", "") or "default")
    canvas_ids = {
        str(row.id)
        for row in (
            db.query(Canvas.id)
            .filter(
                _scope_column(Canvas.workspace_id, workspace_id),
                _scope_column(Canvas.tenant_id, tenant_id),
            )
            .limit(2000)
            .all()
        )
    }
    if not canvas_ids:
        # An empty authorized scope is not "no filter": it is no data.
        return []
    rows = (
        db.query(CanvasAudit)
        .filter(
            CanvasAudit.canvas_type == "email",
            CanvasAudit.tenant_id == tenant_id,
            CanvasAudit.canvas_id.in_(sorted(canvas_ids)),
        )
        .order_by(CanvasAudit.created_at.desc())
        .limit(audit_limit)
        .all()
    )
    threads: Dict[str, Dict[str, Any]] = {}
    for audit in rows:
        details = audit.details_json if isinstance(
            audit.details_json, dict) else {}
        thread_id = str(details.get("thread_id") or "").strip()
        if not thread_id:
            continue
        messages = [
            item for item in (details.get("messages") or [])
            if isinstance(item, dict)
        ]
        imported = details.get("imported_message")
        if isinstance(imported, dict):
            messages.append(imported)
        subject = str(
            details.get("subject")
            or next((item.get("subject") for item in messages
                     if item.get("subject")), "")
            or "(no subject)")
        last_at = (
            audit.created_at.isoformat() if audit.created_at else "")
        entry = threads.setdefault(thread_id, {
            "thread_id": thread_id,
            "source_kind": SOURCE_KIND_EMAIL,
            "subject": subject[:200],
            "message_count": 0,
            "last_at": last_at,
        })
        entry["message_count"] = max(entry["message_count"], len(messages))
        if last_at > entry["last_at"]:
            entry["last_at"] = last_at
    ordered = sorted(
        threads.values(), key=lambda item: item["last_at"], reverse=True)
    return ordered[:max(1, int(limit or 50))]


def collect_email_thread_evidence(
    db: Session,
    user: Any,
    thread_id: str,
    *,
    catalog_limit: int = 400,
    audit_limit: int = 200,
) -> ConversationEvidence:
    """Build evidence from persisted email-canvas audits only.

    No provider call is made. If the thread is not present locally, coverage
    says so instead of silently returning an empty, authoritative-looking
    conversation.
    """
    from sqlalchemy import JSON, cast

    from core.models import Canvas, CanvasAudit, DatasetEntry
    from core.sql_json import is_postgres, json_field_equals

    workspace_id = str(getattr(user, "workspace_id", "") or "default")
    tenant_id = str(getattr(user, "tenant_id", "") or "default")
    user_id = str(getattr(user, "id", "") or "")

    thread_id = str(thread_id or "")
    scope = (
        _scope_column(Canvas.workspace_id, workspace_id),
        _scope_column(Canvas.tenant_id, tenant_id),
    )
    if db.query(Canvas.id).filter(*scope).first() is None:
        return ConversationEvidence(
            workspace_id=workspace_id,
            tenant_id=tenant_id,
            account_id=user_id,
            thread_id=str(thread_id or ""),
            messages=[],
            resources=[],
            coverage=EvidenceCoverage(
                messages_known=False,
                messages_truncated=False,
                attachments_complete=False,
                resources_known=False,
                source_access="access_denied",
                message_count=0,
                max_reference_depth=1,
                depth_reached=0,
                message_limit=audit_limit,
                resource_limit=catalog_limit,
                notes=[
                    "No authorized canvas exists in this workspace; no "
                    "thread data or catalog was read.",
                ],
            ),
        )
    # Apply the exact thread filter before the audit cap. Unrelated threads
    # cannot consume the evidence window or supply an unbound statement.
    details_column = CanvasAudit.details_json
    if is_postgres(db):
        details_column = cast(details_column, JSON)
    audits = (
        db.query(CanvasAudit.details_json)
        .join(Canvas, Canvas.id == CanvasAudit.canvas_id)
        .filter(
            *scope,
            CanvasAudit.canvas_type == "email",
            CanvasAudit.tenant_id == tenant_id,
            json_field_equals(db, details_column, "$.thread_id", thread_id),
        )
        .order_by(CanvasAudit.created_at.asc(), CanvasAudit.id.asc())
        .limit(audit_limit + 1)
        .all()
    )
    messages_by_id: Dict[str, MessageEvidence] = {}
    seen_thread = bool(audits)
    for audit in audits[:audit_limit]:
        details = audit.details_json if isinstance(
            audit.details_json, dict) else {}
        raw_messages = list(details.get("messages") or [])
        imported = details.get("imported_message")
        if isinstance(imported, dict):
            raw_messages.append(imported)
        for raw in raw_messages:
            if not isinstance(raw, dict):
                continue
            message = _message_from_canvas_dict(
                raw, mailbox_owner=user_id)
            if message.message_id:
                messages_by_id[message.message_id] = message

    catalog_rows = (
        db.query(DatasetEntry)
        .filter(
            _scope_column(DatasetEntry.workspace_id, workspace_id),
            _scope_column(DatasetEntry.tenant_id, tenant_id),
        )
        .order_by(DatasetEntry.ingested_at.desc())
        .limit(catalog_limit)
        .all()
    )
    resources = [_resource_from_dataset_entry(row) for row in catalog_rows]

    coverage = EvidenceCoverage(
        messages_known=bool(messages_by_id),
        messages_truncated=len(audits) > audit_limit,
        attachments_complete=all(
            attachment.ingestion_status not in ("error", "unknown")
            for message in messages_by_id.values()
            for attachment in message.attachments
        ),
        resources_known=True,
        source_access="available" if seen_thread else "missing",
        message_count=len(messages_by_id),
        messages_loaded=len(messages_by_id),
        max_reference_depth=1,
        depth_reached=0,
        message_limit=audit_limit,
        resource_limit=catalog_limit,
        notes=[] if seen_thread else [
            "No persisted email canvas audit matched this thread; the "
            "evidence package is not authoritative."],
    )
    email_messages = list(messages_by_id.values())
    evidence = ConversationEvidence(
        workspace_id=workspace_id,
        tenant_id=tenant_id,
        account_id=user_id,
        source_kind=SOURCE_KIND_EMAIL,
        source_scope="email_canvas_workspace",
        source_revision=_source_revision(
            SOURCE_KIND_EMAIL, str(thread_id or ""), user_id,
            workspace_id, tenant_id, email_messages),
        thread_id=str(thread_id or ""),
        messages=email_messages,
        resources=resources,
        coverage=coverage,
    )
    return resolve_reference_edges(evidence, resources)


def _source_revision(
    source_kind: str,
    thread_id: str,
    owner_id: str,
    workspace_id: str,
    tenant_id: str,
    messages: Sequence[MessageEvidence],
) -> str:
    """Hash identity/order/roles/current content/scope; no read timestamps."""
    digest = hashlib.sha256()
    digest.update(json.dumps({
        "source_kind": source_kind,
        "thread_id": str(thread_id or ""),
        "owner_id": str(owner_id or ""),
        "workspace_id": str(workspace_id or ""),
        "tenant_id": str(tenant_id or ""),
    }, sort_keys=True).encode("utf-8"))
    for message in messages:
        digest.update(json.dumps({
            "message_id": str(message.message_id or ""),
            "role": str(message.role or ""),
            "content_sha256": str(message.content_sha256 or ""),
        }, sort_keys=True).encode("utf-8"))
    return digest.hexdigest()


def normalize_source_kind(value: Any) -> str:
    kind = str(value or SOURCE_KIND_EMAIL).strip().lower()
    if kind not in SOURCE_KINDS:
        raise ValueError("unknown_source_kind")
    return kind


def list_native_chat_threads(
    db: Session,
    user: Any,
    *,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """Ordinary ChatSession threads owned by the current active user.

    Scope contract: ChatSession stores only owner (no tenant/workspace column);
    in the personal single-tenant app a session is intentionally user-global.
    Metadata is display-only and never authority. No fake email identity and
    no GoalRun internal decisions are projected.
    """
    from core.models import ChatMessage, ChatSession

    user_id = str(getattr(user, "id", "") or "")
    if not user_id:
        return []
    sessions = (
        db.query(ChatSession)
        .filter(ChatSession.user_id == user_id)
        .order_by(ChatSession.updated_at.desc(), ChatSession.id.desc())
        .limit(max(1, int(limit or 50)))
        .all()
    )
    out: List[Dict[str, Any]] = []
    for session in sessions:
        total = int(
            db.query(func.count(ChatMessage.id))
            .filter(ChatMessage.conversation_id == str(session.id))
            .scalar() or 0
        )
        if total == 0:
            continue
        last = (
            db.query(ChatMessage)
            .filter(ChatMessage.conversation_id == str(session.id))
            .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
            .first()
        )
        last_at = (last.created_at.isoformat()
                   if last is not None and last.created_at else "")
        out.append({
            "thread_id": str(session.id),
            "source_kind": SOURCE_KIND_NATIVE_CHAT,
            "subject": (str(session.title or "Untitled chat"))[:200],
            "message_count": total,
            "last_at": last_at,
        })
    return out


def screened_email_statement_is_current(
    db: Session, *, owner_id: str, thread_id: str, workspace_id: str,
    tenant_id: str, message_id: str, revision: str, authored_sha256: str,
) -> bool:
    """Read the persisted statement without changing either journal or caller."""
    from core.models import User, UserRole
    from core.security.rbac import role_level

    if not all((owner_id, thread_id, workspace_id, tenant_id,
                message_id, revision, authored_sha256)):
        return False
    with db.no_autoflush:
        owner = db.query(
            User.workspace_id, User.tenant_id, User.status, User.is_active, User.role,
        ).filter(User.id == owner_id).first()
        if (owner is None or not owner.is_active
                or str(owner.status or "").strip().lower() != "active"
                or role_level(owner.role) < role_level(UserRole.MEMBER)
                or str(owner.workspace_id or "default") != workspace_id
                or str(owner.tenant_id or "default") != tenant_id):
            return False
        evidence = collect_email_thread_evidence(
            db, SimpleNamespace(id=owner_id, workspace_id=workspace_id,
                                tenant_id=tenant_id), thread_id, catalog_limit=0)
    coverage = evidence.coverage
    return (
        coverage.source_access == "available" and coverage.messages_known
        and not coverage.messages_truncated and any(
            message.message_id == message_id
            and message.source_access_status == "available"
            and message.revision == revision
            and hashlib.sha256(message.authored_text.encode("utf-8")).hexdigest()
            == authored_sha256
            for message in evidence.messages
        )
    )


def email_source_binding_is_current(
    db: Session, *, owner_id: str, thread_id: str, workspace_id: str,
    tenant_id: str, binding: Any,
) -> bool:
    """Read the authorized email thread and verify the reviewed binding."""
    from core.models import User, UserRole
    from core.security.rbac import role_level

    if (not all((owner_id, thread_id, workspace_id, tenant_id))
            or not isinstance(binding, Mapping)):
        return False
    try:
        normalized = normalize_email_source_binding(binding)
    except ValueError:
        return False
    if not normalized:
        return False
    with db.no_autoflush:
        owner = db.query(
            User.workspace_id, User.tenant_id, User.status, User.is_active, User.role,
        ).filter(User.id == owner_id).first()
        if (owner is None or not owner.is_active
                or str(owner.status or "").strip().lower() != "active"
                or role_level(owner.role) < role_level(UserRole.MEMBER)
                or str(owner.workspace_id or "default") != workspace_id
                or str(owner.tenant_id or "default") != tenant_id):
            return False
        evidence = collect_email_thread_evidence(
            db, SimpleNamespace(id=owner_id, workspace_id=workspace_id,
                                tenant_id=tenant_id), thread_id, catalog_limit=0)
    try:
        validate_email_source_binding(evidence, normalized)
    except ValueError:
        return False
    return True


def native_chat_source_is_current(
    db: Session, *, owner_id: str, thread_id: str, workspace_id: str,
    tenant_id: str, source_revision: str, message_limit: int = 200,
) -> bool:
    """Read the existing native revision without review writes or ORM refresh.

    Scalar columns avoid a cached ORM identity certifying an old source and
    avoid replacing the caller's pending object edits. This is a source check,
    not permission to execute a task or a transfer of the owner's authority.
    """
    from core.models import ChatMessage, ChatSession, User, UserRole
    from core.security.rbac import role_level

    if not all((owner_id, thread_id, workspace_id, tenant_id, source_revision)):
        return False
    with db.no_autoflush:
        owner = db.query(
            User.workspace_id, User.tenant_id, User.status,
            User.is_active, User.role,
        ).filter(User.id == owner_id).first()
        if (owner is None or not owner.is_active
                or str(owner.status or "").strip().lower() != "active"
                or role_level(owner.role) < role_level(UserRole.MEMBER)
                or str(owner.workspace_id or "default") != workspace_id
                or str(owner.tenant_id or "default") != tenant_id):
            return False
        session = db.query(ChatSession.id).filter(
            ChatSession.id == thread_id, ChatSession.user_id == owner_id,
        ).first()
        if session is None:
            return False
        rows = db.query(
            ChatMessage.id, ChatMessage.role, ChatMessage.content,
        ).filter(ChatMessage.conversation_id == thread_id).order_by(
            ChatMessage.created_at.asc(), ChatMessage.id.asc(),
        ).limit(message_limit + 1).all()
        if not rows or len(rows) > message_limit:
            return False
        messages = [MessageEvidence(
            message_id=str(row.id), source_kind=SOURCE_KIND_NATIVE_CHAT,
            role=str(row.role or "").strip().lower(),
            body=str(row.content or ""),
        ) for row in rows]
        return _source_revision(
            SOURCE_KIND_NATIVE_CHAT, thread_id, owner_id,
            workspace_id, tenant_id, messages,
        ) == source_revision


def collect_native_chat_thread_evidence(
    db: Session,
    user: Any,
    thread_id: str,
    *,
    message_limit: int = 200,
    catalog_limit: int = 400,
) -> ConversationEvidence:
    """Build evidence from one ordinary ChatSession/ChatMessage thread.

    Scope contract: the session is authorized by its stored owner and the
    current active user; ChatSession has no tenant/workspace column, so this
    adapter explicitly reports source_scope='user_global' and does not claim
    source-workspace isolation. ChatMessage tenant is not used as session
    authority. Metadata is display-only and never authority. A missing/deleted
    session is missing coverage and never falls back to email.
    """
    from core.models import ChatMessage, ChatSession, DatasetEntry

    workspace_id = str(getattr(user, "workspace_id", "") or "default")
    tenant_id = str(getattr(user, "tenant_id", "") or "default")
    user_id = str(getattr(user, "id", "") or "")
    session = (
        db.query(ChatSession)
        .filter(
            ChatSession.id == str(thread_id or ""),
            ChatSession.user_id == user_id,
        )
        .first()
    )
    if session is None:
        return ConversationEvidence(
            workspace_id=workspace_id,
            tenant_id=tenant_id,
            account_id=user_id,
            source_kind=SOURCE_KIND_NATIVE_CHAT,
            source_scope="user_global",
            source_revision="",
            thread_id=str(thread_id or ""),
            messages=[],
            resources=[],
            coverage=EvidenceCoverage(
                messages_known=False,
                messages_truncated=False,
                attachments_complete=True,
                resources_known=False,
                source_access="missing",
                message_count=0,
                max_reference_depth=1,
                depth_reached=0,
                message_limit=message_limit,
                resource_limit=catalog_limit,
                notes=["Native chat session is missing or not owned by the current user."],
            ),
        )
    total = int(
        db.query(func.count(ChatMessage.id))
        .filter(ChatMessage.conversation_id == str(session.id))
        .scalar() or 0
    )
    rows = (
        db.query(ChatMessage)
        .filter(ChatMessage.conversation_id == str(session.id))
        .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
        .limit(message_limit + 1)
        .all()
    )
    truncated = total > message_limit
    loaded = rows[:message_limit]
    last = (
        db.query(ChatMessage)
        .filter(ChatMessage.conversation_id == str(session.id))
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .first()
    )
    messages: List[MessageEvidence] = []
    for row in loaded:
        role = str(row.role or "").strip().lower()
        body = str(row.content or "")
        messages.append(MessageEvidence(
            message_id=str(row.id),
            provider=SOURCE_KIND_NATIVE_CHAT,
            source_kind=SOURCE_KIND_NATIVE_CHAT,
            role=role,
            mailbox_owner=user_id,
            sender="",
            recipients=[],
            cc=[],
            sent_at=row.created_at.isoformat() if row.created_at else "",
            received_at=row.created_at.isoformat() if row.created_at else "",
            body=body,
            # The shared segmenter decides authored vs quoted for a user
            # message; role=user never bypasses quoted-text refusal.
            authored_segments=[],
            quoted_segments=[],
            source_access_status="available",
        ))
    catalog_rows = (
        db.query(DatasetEntry)
        .filter(
            _scope_column(DatasetEntry.workspace_id, workspace_id),
            _scope_column(DatasetEntry.tenant_id, tenant_id),
        )
        .order_by(DatasetEntry.ingested_at.desc())
        .limit(catalog_limit)
        .all()
    )
    resources = [_resource_from_dataset_entry(row) for row in catalog_rows]
    coverage = EvidenceCoverage(
        messages_known=total > 0,
        messages_truncated=truncated,
        attachments_complete=True,
        resources_known=True,
        source_access=("available" if total > 0 else "missing"),
        message_count=total,
        messages_loaded=len(messages),
        max_reference_depth=1,
        depth_reached=0,
        message_limit=message_limit,
        resource_limit=catalog_limit,
        notes=([] if not truncated else [
            f"Native chat has {total} messages; only the first {message_limit} were loaded."])
        if total else ["Native chat session has no messages."],
    )
    evidence = ConversationEvidence(
        workspace_id=workspace_id,
        tenant_id=tenant_id,
        account_id=user_id,
        source_kind=SOURCE_KIND_NATIVE_CHAT,
        source_scope="user_global",
        source_revision=_source_revision(
            SOURCE_KIND_NATIVE_CHAT, str(session.id), user_id,
            workspace_id, tenant_id, messages),
        thread_id=str(session.id),
        messages=messages,
        resources=resources,
        coverage=coverage,
    )
    return resolve_reference_edges(evidence, resources)


def list_learning_threads(db: Session, user: Any, *,
                          limit: int = 50) -> List[Dict[str, Any]]:
    """Merge typed email and native-chat sources; never prefix-decide."""
    rows = list_email_threads(db, user, limit=limit)
    rows.extend(list_native_chat_threads(db, user, limit=limit))
    return sorted(
        rows, key=lambda item: str(item.get("last_at") or ""), reverse=True
    )[:max(1, int(limit or 50))]


def collect_thread_evidence(
    db: Session,
    user: Any,
    thread_id: str,
    source_kind: str = SOURCE_KIND_EMAIL,
) -> ConversationEvidence:
    """Dispatch on explicit source kind; unknown/missing never falls back."""
    kind = normalize_source_kind(source_kind)
    if kind == SOURCE_KIND_NATIVE_CHAT:
        return collect_native_chat_thread_evidence(db, user, thread_id)
    return collect_email_thread_evidence(db, user, thread_id)
