"""Deterministic compilation of typed employee work requests.

Business requests become existing assignment-plan patches: unique step IDs,
adapters, dependencies, result references, effect classes and readiness
predicates are issued here. The model never writes execution mechanics.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Mapping, Optional, Sequence

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from core.assignment_executor import NeedsContext
from core.assignment_plan import canonical_sha256, step_by_id
from core.assignment_readiness import evaluate_step_readiness
from core.employee_money_terms import (
    ROLE_CURRENCY,
    ROLE_FREIGHT_AMOUNT,
    ROLE_GROSS_MARGIN,
    ROLE_TAX_AMOUNT,
    ROLE_TAX_EXEMPTION,
    ROLE_TAX_RATE,
    TermContractError,
    applicable_gross_margin_key,
    canonical_role,
    resolve_accepted_term,
    role_dimension,
    validate_role_value,
)
from core.employee_business_outcomes import (
    BUSINESS_RESULT_PROFILES,
    bind_subject_identity,
    business_wait_answer_type,
    normalize_business_requirement,
    quote_wait_steps,
    requirement_id_for,
    result_profile,
)
from core.employee_work_requests import (
    AwaitEvidenceRequest,
    GroundedTextDocumentRequest,
    InvoiceReconciliationRequest,
    QuoteCalculationRequest,
    QuoteLine,
    ReviewedQuantityCalculationRequest,
)
from core.quote_discount import (
    discount_rules_from_text,
    discount_source_ref,
)
from core.quote_rows import (
    _exact_currency_code,
    _header_currency_codes_and_field_key,
    _obvious_currency_header,
    current_quote_rows,
    is_quote_price_candidate,
    price_date_columns,
    price_status_columns,
    price_term_columns,
    repeated_columns,
)
from core.formula_output_contract import ROLE_REPLENISHMENT_QUANTITY
from core.reviewed_formula_terms import current_reviewed_quantity
from core.reviewed_quantity_request import (
    ReviewedQuantityRequest,
    ReviewedQuantityRequestError,
)

_DOCUMENT_READ_ADAPTERS = frozenset({"document.read", "document.text"})


class WorkRequestCompileError(ValueError):
    pass


def _step_result(assignment: Mapping[str, Any], step_id: str) -> Dict:
    step = step_by_id(dict(assignment), step_id)
    if step is None:
        raise WorkRequestCompileError(f"unknown evidence step {step_id!r}")
    if step.get("status") != "applied":
        raise WorkRequestCompileError(
            f"evidence step {step_id!r} is {step.get('status')}, not applied")
    result = step.get("result")
    if not isinstance(result, dict) or not result:
        raise WorkRequestCompileError(
            f"evidence step {step_id!r} has no durable result")
    return result


def _columns(result: Mapping[str, Any]) -> List[str]:
    columns = []
    for item in result.get("schema") or []:
        if isinstance(item, Mapping):
            name = item.get("column") or item.get("name")
            if name and str(name) not in columns:
                columns.append(str(name))
    for row in result.get("rows") or []:
        if isinstance(row, Mapping):
            for key in row:
                if str(key) not in columns:
                    columns.append(str(key))
    return columns


def _require_verified(assignment: Mapping[str, Any], step_id: str) -> None:
    probe = {
        "step_id": "__request_probe__",
        "requires": [{"kind": "receipt", "step_id": step_id,
                      "require": "verified"}],
    }
    decision = evaluate_step_readiness(
        probe, dict(assignment), task_authorization="read_only")
    if not decision.get("eligible"):
        raise WorkRequestCompileError(
            f"evidence step {step_id!r} does not carry verified proof: "
            + "; ".join(
                str(item.get("reason") or item.get("kind"))
                for item in decision.get("blockers") or []))


def _unique_id(assignment: Mapping[str, Any], base: str) -> str:
    existing = {
        str(step.get("step_id") or "")
        for step in assignment.get("steps") or []
    }
    if base not in existing:
        return base
    index = 2
    while f"{base}-{index}" in existing:
        index += 1
    return f"{base}-{index}"


def _evidence_ids(request: Any) -> List[str]:
    if isinstance(request, AwaitEvidenceRequest):
        return []
    if isinstance(request, QuoteCalculationRequest):
        return [request.source_step_id]
    if isinstance(request, ReviewedQuantityCalculationRequest):
        return [request.source_step_id]
    if isinstance(request, GroundedTextDocumentRequest):
        return [request.source_step_id] if request.source_step_id else []
    if isinstance(request, InvoiceReconciliationRequest):
        return [
            item for item in (
                request.invoice_step_id,
                request.purchase_order_step_id,
                request.receiving_step_id,
                *(getattr(request, "additional_receipt_steps", []) or []),
                request.vendor_step_id,
                request.coa_step_id,
                request.period_step_id,
            ) if item
        ]
    return []


def _base_patch(
    assignment: Mapping[str, Any], request: Any, context: Mapping[str, Any],
) -> Dict[str, Any]:
    digest = canonical_sha256(request.model_dump())
    return {
        "patch_id": f"work-{digest[:20]}",
        "base_task_version": int(context.get("task_version") or 0),
        "base_plan_revision": int(
            context.get("plan_revision")
            or assignment.get("plan_revision") or 1),
        "reason": f"Compiled {request.operation} request from typed work",
        "observations": [
            {"kind": "work_request", "operation": request.operation},
            *[
                {"kind": "evidence", "step_id": step_id}
                for step_id in _evidence_ids(request)
            ],
        ],
        "invalidate_steps": [],
        "remove_steps": [],
        "add_steps": [],
        "add_facts": [],
        "set_requires": {},
    }


def _term_candidate(
    assignment: Mapping[str, Any], context: Mapping[str, Any],
    authority_ref: str, label: str,
) -> Dict[str, Any]:
    """Resolve one term id against the job's accepted teaching/facts."""
    teaching = (
        assignment.get("teaching_snapshot")
        or context.get("teaching") or {})
    facts = assignment.get("facts") or context.get("facts") or []
    try:
        return resolve_accepted_term(
            authority_ref, teaching=teaching, facts=facts,
            assignment=assignment, now=datetime.now(timezone.utc))
    except TermContractError as exc:
        raise WorkRequestCompileError(f"{label} {exc}") from exc


def _require_role(
    term: Mapping[str, Any], roles: Any, label: str,
) -> str:
    """Compare normalized roles, never raw alias spellings.

    ``resolve_accepted_term`` already canonicalizes the term's declared role
    (for example ``freight_amount``/``shipping`` -> freight). Normalizing the
    expected set the same way means a valid alias can never be rejected just
    because the two sides spell the same business role differently.
    """
    allowed = (roles,) if isinstance(roles, str) else tuple(roles or ())
    canonical_allowed = {
        canonical for canonical in (
            canonical_role(role) for role in allowed)
        if canonical
    }
    actual = canonical_role(term.get("role"))
    if actual is None or actual not in canonical_allowed:
        raise WorkRequestCompileError(
            f"{label} term {term.get('term_id')!r} has semantic role "
            f"{term.get('role')!r}; expected one of "
            f"{sorted(canonical_allowed)!r}. A money term cannot authorize "
            "a different field.")
    return actual


def _resolved_money(
    assignment: Mapping[str, Any], context: Mapping[str, Any],
    authority_ref: str, label: str, currency: str, roles: Any,
) -> Dict[str, Any]:
    term = _term_candidate(assignment, context, authority_ref, label)
    canonical = _require_role(term, roles, label)
    ref = str(term.get("term_id") or "")
    term_currency = str(term.get("currency") or "").strip().upper()
    if term_currency and str(currency or "").strip().upper() != term_currency:
        raise WorkRequestCompileError(
            f"{label} authority {ref!r} is denominated in {term_currency!r}, "
            f"not the quote currency {currency!r}")
    try:
        value = validate_role_value(canonical, term.get("value"))
    except TermContractError as exc:
        raise WorkRequestCompileError(f"{label} {exc}") from exc
    term["value"] = str(value)
    term["currency"] = term_currency or str(currency or "").strip().upper()
    term["role"] = canonical
    term["dimension"] = role_dimension(canonical)
    return term


def _resolved_currency(
    assignment: Mapping[str, Any], context: Mapping[str, Any],
    authority_ref: str, label: str,
) -> Dict[str, Any]:
    term = _term_candidate(assignment, context, authority_ref, label)
    canonical = _require_role(term, (ROLE_CURRENCY,), label)
    try:
        value = validate_role_value(ROLE_CURRENCY, term.get("value"))
    except TermContractError as exc:
        raise WorkRequestCompileError(f"{label} {exc}") from exc
    term["value"] = value
    term["currency"] = value
    term["role"] = canonical
    term["dimension"] = "currency"
    return term


def _resolved_exemption(
    assignment: Mapping[str, Any], context: Mapping[str, Any],
    authority_ref: str, label: str,
) -> Dict[str, Any]:
    term = _term_candidate(assignment, context, authority_ref, label)
    canonical = _require_role(term, (ROLE_TAX_EXEMPTION,), label)
    try:
        value = validate_role_value(
            ROLE_TAX_EXEMPTION, term.get("value"))
    except TermContractError as exc:
        raise WorkRequestCompileError(f"{label} {exc}") from exc
    term["value"] = value
    term["currency"] = ""
    term["role"] = canonical
    term["dimension"] = "exemption"
    return term


def _same_money(left: Any, right: Any) -> bool:
    try:
        return Decimal(str(left)) == Decimal(str(right))
    except (InvalidOperation, ValueError):
        return False


def _quote_column_values(
    rows: Sequence[Mapping[str, Any]], column: str,
) -> List[str]:
    return [
        str(row.get(column)).strip()
        for row in rows
        if row.get(column) not in (None, "")
    ]


def _is_numeric_values(values: Sequence[str]) -> bool:
    if not values:
        return False
    try:
        return all(Decimal(value).is_finite() for value in values)
    except (InvalidOperation, ValueError):
        return False


def _resolve_quote_columns(
    requested: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    available: Sequence[str],
    *,
    currency: str,
) -> Dict[str, str]:
    """Resolve semantic quote roles from value shape when the model swaps them.

    The model still chooses the operation and the evidence step. This helper
    repairs only mechanical column roles (text item, numeric quantity/price)
    when its mapping is type-incompatible and a unique value-shape assignment
    exists. Ambiguous shapes are refused for one bounded model repair.
    """
    columns = {
        str(key): str(value) for key, value in dict(requested or {}).items()
        if value not in (None, "")
    }
    available = [str(item) for item in available]
    rows = [row for row in rows if isinstance(row, Mapping)]
    by_column = {
        column: _quote_column_values(rows, column) for column in available
    }
    numeric = [
        column for column, values in by_column.items()
        if _is_numeric_values(values)
    ]
    text = [
        column for column, values in by_column.items()
        if values and not _is_numeric_values(values)
    ]

    # Item identity must be a non-empty text/identity column when one exists.
    # Currency-code columns are units, not item identities.
    identity_text = [
        column for column in text
        if not all(
            len(value) == 3 and value.isalpha()
            for value in by_column[column])
    ]
    item = columns.get("item_id")
    if item not in available or not by_column.get(item):
        item = None
    if (item in numeric or item in text and identity_text
            and item not in identity_text):
        item = identity_text[0] if len(identity_text) == 1 else item

    # A mapped currency column is observed evidence. Never discard it to
    # make the request default apply; preserve it so the caller can refuse a
    # conflict or the calculator can reject it before arithmetic.
    currency_column = columns.get("currency")
    if currency_column not in available:
        currency_column = None

    candidates = [
        column for column in numeric
        if column != item and column != currency_column
    ]
    quantity = columns.get("quantity")
    price = columns.get("unit_price")
    if quantity not in candidates:
        quantity = None
    if price not in candidates or price == quantity:
        price = None
    if (quantity is None or price is None) and len(candidates) == 2:
        first, second = candidates

        def _integer_ratio(column: str) -> float:
            values = by_column[column]
            if not values:
                return 0.0
            return sum(
                1 for value in values
                if Decimal(value) == Decimal(value).to_integral_value()
            ) / len(values)

        def _mean(column: str) -> Decimal:
            values = by_column[column]
            if not values:
                return Decimal("0")
            return sum((Decimal(value) for value in values), Decimal("0")) / Decimal(
                len(values))

        first_integer = _integer_ratio(first)
        second_integer = _integer_ratio(second)
        if first_integer > second_integer:
            quantity, price = first, second
        elif second_integer > first_integer:
            quantity, price = second, first
        elif _mean(first) <= _mean(second):
            quantity, price = first, second
        else:
            quantity, price = second, first
    if quantity is None or price is None:
        raise WorkRequestCompileError(
            "quote mapping cannot be resolved to distinct numeric quantity "
            "and unit-price columns; name the semantic columns explicitly")
    columns["item_id"] = item or columns.get("item_id")
    columns["quantity"] = quantity
    columns["unit_price"] = price
    if currency_column:
        columns["currency"] = currency_column
    elif "currency" in columns:
        columns.pop("currency", None)
    return {
        key: value for key, value in columns.items()
        if value not in (None, "") and key in {
            "item_id", "quantity", "unit_price", "currency", "description",
            "unit", "pack_size", "price_basis", "category", "discount",
        }
    }


def _discount_signature(
    rules: Sequence[Mapping[str, Any]],
) -> List[tuple[str, str, str, str, str, str, str]]:
    return sorted(
        (
            str(rule.get("rule_id") or rule.get("lesson_id") or ""),
            str(rule.get("source") or ""),
            str(rule.get("source_version") or rule.get("revision") or ""),
            str(rule.get("rate") or ""),
            json.dumps(
                rule.get("when") or {}, sort_keys=True, default=str),
            str(rule.get("effective_from") or ""),
            str(rule.get("effective_to") or ""),
        )
        for rule in rules or []
        if isinstance(rule, Mapping)
    )


def _evidence_source_ref(result: Mapping[str, Any]) -> Dict[str, Any]:
    """Path-free source identity carried into the calculation receipt."""
    verification = (
        result.get("verification")
        if isinstance(result.get("verification"), Mapping) else {})
    source = result.get("source") if isinstance(
        result.get("source"), Mapping) else {}
    return {
        "resource_id": str(
            verification.get("resource_id") or result.get("resource_id")
            or source.get("resource_id") or ""),
        "dataset_name": str(
            result.get("dataset_name") or source.get("dataset_name") or ""),
        "source_version": str(
            result.get("source_version") or result.get("version")
            or verification.get("version") or ""),
        "sha256": str(
            result.get("sha256") or result.get("content_sha256")
            or source.get("sha256") or source.get("content_sha256")
            or result.get("content_hash")
            or result.get("source_version") or ""),
        "sheet": str(
            verification.get("sheet") or result.get("sheet")
            or source.get("sheet") or ""),
    }


def _document_discount_evidence(
    assignment: Mapping[str, Any],
    request: QuoteCalculationRequest,
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Extract explicit discount terms from accepted document evidence.

    The model names no rate.  When it names document steps, only those steps
    are consulted; otherwise every accepted, verified document-text read in
    this job is considered.  The extracted rules carry the exact read receipt
    identity (resource id, version/hash, step and paragraph) so a clarification
    or a later revision can be traced to the governing source.
    """
    requested = [
        str(item) for item in (request.discount_evidence_steps or [])
        if str(item or "").strip()
    ]
    steps = {
        str(step.get("step_id") or ""): step
        for step in assignment.get("steps") or []
        if isinstance(step, Mapping)
    }
    candidates: List[tuple[str, Dict[str, Any]]] = []
    if requested:
        for step_id in dict.fromkeys(requested):
            step = steps.get(step_id)
            if step is None:
                raise WorkRequestCompileError(
                    f"unknown discount evidence step {step_id!r}")
            if str(step.get("adapter") or "") not in _DOCUMENT_READ_ADAPTERS:
                raise WorkRequestCompileError(
                    f"discount evidence step {step_id!r} is not a document "
                    "text read")
            _require_verified(assignment, step_id)
            result = _step_result(assignment, step_id)
            if not str(result.get("text") or "").strip():
                raise WorkRequestCompileError(
                    f"discount evidence step {step_id!r} has no document text")
            candidates.append((step_id, result))
    else:
        for step in assignment.get("steps") or []:
            if not isinstance(step, Mapping):
                continue
            if str(step.get("adapter") or "") not in _DOCUMENT_READ_ADAPTERS:
                continue
            if str(step.get("status") or "") != "applied":
                continue
            result = step.get("result")
            if not isinstance(result, Mapping):
                continue
            if not str(result.get("text") or "").strip():
                continue
            verification = result.get("verification")
            if isinstance(verification, Mapping) and str(
                    verification.get("status") or "").lower() not in (
                        "", "verified"):
                continue
            step_id = str(step.get("step_id") or "")
            try:
                _require_verified(assignment, step_id)
            except WorkRequestCompileError:
                # An unverified read is not authority for a commercial term.
                continue
            candidates.append((step_id, dict(result)))

    rules: List[Dict[str, Any]] = []
    sources: List[Dict[str, Any]] = []
    for step_id, result in candidates:
        identity = discount_source_ref(result, step_id=step_id)
        extracted = discount_rules_from_text(
            str(result.get("text") or ""), source=identity)
        if not extracted:
            continue
        rules.extend(extracted)
        sources.append({
            **identity,
            "source": "document",
            "coverage": dict(result.get("coverage") or {}),
        })
    return rules, sources


def _select_scoped_quote_source(
    request: QuoteCalculationRequest, assignment: Mapping[str, Any],
) -> tuple[QuoteCalculationRequest, dict[str, str] | None]:
    """Bind a current exact-item quote to one verified eligible register."""
    objective = str(assignment.get("objective") or "")
    if not re.search(
        r"\b(?:active|current) (?:approved )?(?:entry|price)\b"
        r"|\bexclude superseded\b", objective, re.IGNORECASE,
    ):
        return request, None

    def identifiers(label: str) -> set[str]:
        return {
            value for value in re.findall(
                rf"\b(?:{label})\s*[:#]?\s+([A-Za-z0-9][A-Za-z0-9_-]*)",
                objective, re.IGNORECASE)
            if any(character.isdigit() for character in value)
        }

    items = identifiers(r"item(?: id)?|sku")
    suppliers = identifiers(r"supplier(?: id)?|vendor(?: id)?")
    if len(items) != 1 or len(suppliers) != 1:
        return request, None
    item, = items
    supplier, = suppliers

    eligible = []
    item_column = request.columns.item_id
    for step in assignment.get("steps") or []:
        step_id = str(step.get("step_id") or "")
        if not step_id or step.get("status") != "applied":
            continue
        result = step.get("result") or {}
        rows = result.get("rows")
        if not isinstance(rows, list):
            continue
        try:
            _require_verified(assignment, step_id)
        except WorkRequestCompileError:
            continue
        candidates = [item_column]
        available = _columns(result)
        if item_column == item and item_column not in available:
            # A model may repeat the exact objective identity instead of the
            # header. Repair only from verified item-identity columns.
            candidates = [
                column for column in available
                if _await_key(column) in {"item", "item id", "sku", "product", "product id"}
            ]
        for candidate in candidates:
            scope = {"item_column": candidate, "item": item, "supplier": supplier}
            try:
                selected = current_quote_rows(rows, **scope)
            except NeedsContext as exc:
                raise WorkRequestCompileError(
                    f'{exc.gap["reason"]}; {exc.gap["question"]}') from exc
            eligible.extend((step_id, scope) for _ in selected)
    if len(eligible) != 1:
        raise WorkRequestCompileError(
            "Current quote requires exactly one verified source for the "
            "requested item and supplier; confirm the active price register.")
    (step_id, scope), = eligible
    available = _columns(_step_result(assignment, step_id))
    columns = request.columns.model_dump(exclude_none=True)
    columns["item_id"] = scope["item_column"]
    semantic_headers = {
        "quantity": {"quantity", "qty", "units"},
        "unit_price": {"unit price", "price", "approved price", "approved cost"},
        "currency": {"currency", "currency code"},
    }
    for role, names in semantic_headers.items():
        if columns.get(role) in available:
            continue
        candidates = [column for column in available if _await_key(column) in names]
        if len(candidates) == 1:
            columns[role] = candidates[0]
        elif len(candidates) > 1:
            raise WorkRequestCompileError(
                f"current quote has ambiguous {role!r} columns in verified evidence")
    return request.model_copy(update={
        "source_step_id": step_id,
        "columns": request.columns.model_copy(update=columns),
    }), scope


def _is_catalog_quote(request: QuoteCalculationRequest) -> bool:
    return str(getattr(request, "mode", "workbook") or "workbook") == "catalog"


_REQUESTED_QUOTE_LINES_KEYS = (
    "requested_quote_lines",
    "requester_quote_lines",
    "quote_lines",
)


def _has_explicit_requester_quote_lines(
    assignment: Mapping[str, Any],
) -> bool:
    """Detect authenticated requester demand stored under any provenance alias."""
    provenance = assignment.get("provenance")
    if not isinstance(provenance, Mapping):
        return False
    for key in _REQUESTED_QUOTE_LINES_KEYS:
        record = provenance.get(key)
        if record is None:
            continue
        if isinstance(record, Mapping):
            line_fields = [
                field for field in ("lines", "quote_lines") if field in record]
            if not line_fields:
                # Malformed demand must fail closed, never fall through to a
                # row quote that could take quantities from source columns.
                return True
            for field in line_fields:
                lines = record.get(field)
                if not (isinstance(lines, list) and not lines):
                    return True
            continue
        if isinstance(record, list) and not record:
            continue
        # Non-empty or malformed demand must fail closed, never fall through
        # to a row quote that could take quantities from source columns.
        return True
    return False


def _requested_catalog_quote_lines(
    assignment: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    """Read immutable requester demand from server-owned provenance only."""
    provenance = assignment.get("provenance")
    if not isinstance(provenance, Mapping):
        raise WorkRequestCompileError(
            "catalog quote requires authenticated requested quote_lines in "
            "server-owned provenance")
    assignment_requester = str(provenance.get("requester_id") or "").strip()
    record = next((
        provenance.get(key) for key in _REQUESTED_QUOTE_LINES_KEYS
        if provenance.get(key) is not None
    ), None)
    if record is None:
        raise WorkRequestCompileError(
            "catalog quote requires authenticated requested quote_lines; the "
            "requester did not supply an exact line set")
    if isinstance(record, Mapping):
        stored_requester = str(record.get("requester_id") or "").strip()
        raw_lines = record.get("lines")
        if raw_lines is None:
            raw_lines = record.get("quote_lines")
    elif isinstance(record, list):
        stored_requester = assignment_requester
        raw_lines = record
    else:
        raise WorkRequestCompileError(
            "requested quote_lines provenance is invalid")
    if not stored_requester:
        raise WorkRequestCompileError(
            "requested quote_lines have no authenticated requester")
    if assignment_requester and stored_requester != assignment_requester:
        raise WorkRequestCompileError(
            "requested quote_lines requester does not match the "
            "authenticated assignment requester")
    if not isinstance(raw_lines, list) or not raw_lines:
        raise WorkRequestCompileError(
            "catalog quote requires at least one exact requested quote line")
    if len(raw_lines) > 500:
        raise WorkRequestCompileError(
            "catalog quote accepts at most 500 requested quote lines")
    lines: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_lines):
        if not isinstance(raw, Mapping):
            raise WorkRequestCompileError(
                f"requested quote_lines[{index}] must be an object")
        try:
            parsed = QuoteLine.model_validate(dict(raw))
        except Exception as exc:  # noqa: BLE001 - schema boundary
            raise WorkRequestCompileError(
                f"requested quote_lines[{index}] is invalid: {exc}") from exc
        if parsed.item_id in seen:
            raise WorkRequestCompileError(
                f"requested quote_lines contain duplicate item {parsed.item_id!r}")
        seen.add(parsed.item_id)
        lines.append(parsed.manual_line())
    return lines


def _requested_quote_item_column(
    assignment: Mapping[str, Any],
) -> Optional[str]:
    """Read the server-owned item-column scope for requester quote lines."""
    provenance = assignment.get("provenance")
    if not isinstance(provenance, Mapping):
        return None
    candidates = []
    if provenance.get("quote_item_column") is not None:
        candidates.append(provenance.get("quote_item_column"))
    for key in ("requested_quote_lines", "requester_quote_lines"):
        record = provenance.get(key)
        if (isinstance(record, Mapping)
                and record.get("quote_item_column") is not None):
            candidates.append(record.get("quote_item_column"))
    if not candidates:
        return None
    accepted: List[str] = []
    for raw in candidates:
        if not isinstance(raw, str) or not raw.strip():
            raise WorkRequestCompileError(
                "requested quote_item_column in server-owned provenance "
                "must be a non-empty string")
        if raw == "__sheet_row" or raw.startswith("__"):
            raise WorkRequestCompileError(
                "requested quote_item_column must not select an internal "
                "marker column")
        if raw not in accepted:
            accepted.append(raw)
    if len(accepted) != 1:
        raise WorkRequestCompileError(
            "requested quote_item_column conflicts across provenance")
    return accepted[0]


def _require_quote_item_filter(
    assignment: Mapping[str, Any],
    step_id: str,
    column: str,
    item_ids: Sequence[str],
) -> None:
    step = step_by_id(dict(assignment), step_id) or {}
    if str(step.get("adapter") or "") != "dataset.read":
        raise WorkRequestCompileError(
            f"scoped quote source step {step_id!r} is not a dataset.read")
    inputs = step.get("inputs")
    filters = inputs.get("filters") if isinstance(inputs, Mapping) else None
    expected = {
        "column": column,
        "operator": "in",
        "value": list(item_ids),
    }
    if not isinstance(filters, (list, tuple)) or expected not in filters:
        raise WorkRequestCompileError(
            "scoped quote requires the exact quote_item_column filter "
            f"{expected!r} on dataset.read step {step_id!r}")


def _requested_confirmed_price_currency(
    assignment: Mapping[str, Any],
) -> Optional[str]:
    """Read requester currency confirmation from server-owned provenance only."""
    provenance = assignment.get("provenance")
    if not isinstance(provenance, Mapping):
        return None
    record = provenance.get("requested_quote_lines")
    if record is None:
        record = provenance.get("requester_quote_lines")
    candidates = []
    if isinstance(record, Mapping) and "confirmed_price_currency" in record:
        candidates.append(record.get("confirmed_price_currency"))
    if "confirmed_price_currency" in provenance:
        candidates.append(provenance.get("confirmed_price_currency"))
    if not candidates:
        return None
    accepted = []
    for raw in candidates:
        if not _exact_currency_code(raw):
            raise WorkRequestCompileError(
                "requested confirmed price currency must be exactly three "
                "uppercase ASCII letters")
        if raw not in accepted:
            accepted.append(raw)
    if len(accepted) != 1:
        raise WorkRequestCompileError(
            "requested confirmed price currency conflicts across provenance")
    return accepted[0]


def _catalog_quote_mapping(
    request: QuoteCalculationRequest, result: Mapping[str, Any],
) -> Dict[str, str]:
    """Resolve only explicit price_lookup columns; never guess values."""
    raw_lookup = getattr(request, "price_lookup", None)
    if raw_lookup is None:
        raise WorkRequestCompileError(
            "catalog quote requires an explicit price_lookup mapping")
    values = (
        raw_lookup.model_dump(exclude_none=True)
        if hasattr(raw_lookup, "model_dump") else dict(raw_lookup))
    if "confirmed_price_currency" in values:
        raise WorkRequestCompileError(
            "confirmed_price_currency is requester-owned provenance, not a "
            "model price_lookup field")
    item_column = str(values.get("item_column") or "").strip()
    price_column = str(values.get("price_column") or "").strip()
    currency_column = str(values.get("currency_column") or "").strip()
    mapping = {
        "item_column": item_column,
        "price_column": price_column,
    }
    if currency_column:
        mapping["currency_column"] = currency_column
    columns = [item_column, price_column] + (
        [currency_column] if currency_column else [])
    if (not item_column or not price_column
            or len(set(columns)) != len(columns)):
        raise WorkRequestCompileError(
            "catalog price_lookup requires distinct item and price columns "
            "and an optional distinct currency column")
    real_columns = _columns(result)
    real_set = set(real_columns)
    missing_columns = [
        column for column in columns if column not in real_set]
    if missing_columns:
        raise WorkRequestCompileError(
            "catalog quote mapping names column(s) absent from the accepted "
            f"source schema: {missing_columns}")
    if not is_quote_price_candidate(price_column, real_columns):
        raise WorkRequestCompileError(
            "catalog quote price column is not an approved selling price: "
            f"{price_column!r}")
    return mapping


def _validate_confirmed_catalog_source(
    mapping: Mapping[str, str],
    result: Mapping[str, Any],
    lines: Sequence[Mapping[str, Any]],
    confirmed_currency: str,
) -> None:
    """Apply the verified quote_rows confirmed-currency conflict rules."""
    if not _exact_currency_code(confirmed_currency):
        raise WorkRequestCompileError(
            "requested confirmed price currency must be exactly three "
            "uppercase ASCII letters")
    mismatched = [
        str(line.get("item_id")) for line in lines
        if str(line.get("currency") or "").strip().upper() != confirmed_currency
    ]
    if mismatched:
        raise WorkRequestCompileError(
            f"requested confirmed price currency {confirmed_currency!r} "
            f"conflicts with requested quote lines currency for {mismatched}; "
            "the confirmation does not match every requested line")
    real_columns = _columns(result)
    obvious_currency_columns = [
        column for column in real_columns
        if _obvious_currency_header(column)
    ]
    if obvious_currency_columns:
        raise WorkRequestCompileError(
            "requested confirmed price currency cannot be used when the "
            "verified price read has an obvious Currency or Currency Code "
            f"column {obvious_currency_columns!r}; use price_lookup."
            "currency_column")
    price_column = mapping["price_column"]
    price_currency_codes, _ = _header_currency_codes_and_field_key(
        price_column)
    if (price_currency_codes
            and set(price_currency_codes) != {confirmed_currency}):
        raise WorkRequestCompileError(
            f"price column {price_column!r} lists "
            f"{', '.join(price_currency_codes)}, which conflicts with and does "
            f"not match the requested confirmed price currency "
            f"{confirmed_currency}")


def _catalog_source_identity(
    assignment: Mapping[str, Any], step_id: str, result: Mapping[str, Any],
) -> tuple[str, str, Dict[str, Any]]:
    """Validate the named verified price read and build its proof identity."""
    verification = result.get("verification")
    if (not isinstance(verification, Mapping)
            or str(verification.get("status") or "").strip() != "verified"):
        raise WorkRequestCompileError(
            f"catalog quote source step {step_id!r} does not carry verified "
            "price proof")
    rows = result.get("rows")
    if not isinstance(rows, list) or not rows:
        raise WorkRequestCompileError(
            f"catalog quote source step {step_id!r} returned no price rows")
    if "truncated" in result and result.get("truncated") is not False:
        raise WorkRequestCompileError(
            f"catalog quote source step {step_id!r} is truncated")
    if "coverage" in result:
        coverage = result.get("coverage")
        if not isinstance(coverage, Mapping) or coverage.get("complete") is not True:
            raise WorkRequestCompileError(
                f"catalog quote source step {step_id!r} does not cover every "
                "requested price row")
    if "matched_count" in result:
        matched_count = result.get("matched_count")
        if type(matched_count) is not int or matched_count != len(rows):
            raise WorkRequestCompileError(
                f"catalog quote source step {step_id!r} row count is "
                "incomplete")
    step = step_by_id(dict(assignment), step_id) or {}
    if str(step.get("adapter") or "") != "dataset.read":
        raise WorkRequestCompileError(
            f"catalog quote source step {step_id!r} is not a verified "
            "dataset.read price source")
    inputs = step.get("inputs") if isinstance(
        step.get("inputs"), Mapping) else {}
    binding = inputs.get("resource_binding") if isinstance(
        inputs.get("resource_binding"), Mapping) else {}
    result_source = result.get("source") if isinstance(
        result.get("source"), Mapping) else {}
    resource_id = str(
        verification.get("resource_id") or result.get("resource_id")
        or result_source.get("resource_id")
        or binding.get("resource_id") or "").strip()
    version = str(
        verification.get("version") or result.get("source_version")
        or result.get("version") or result_source.get("source_version")
        or result_source.get("version")
        or binding.get("source_version") or binding.get("version")
        or "").strip()
    if not resource_id or not version:
        raise WorkRequestCompileError(
            f"catalog quote source step {step_id!r} has no verified resource "
            "binding or source version")
    for value in (
            verification.get("resource_id"), result.get("resource_id"),
            result_source.get("resource_id")):
        if value not in (None, "") and str(value).strip() != resource_id:
            raise WorkRequestCompileError(
                f"catalog quote source step {step_id!r} has conflicting "
                "resource identity")
    for value in (
            verification.get("version"), result.get("source_version"),
            result.get("version"), result_source.get("source_version"),
            result_source.get("version")):
        if value not in (None, "") and str(value).strip() != version:
            raise WorkRequestCompileError(
                f"catalog quote source step {step_id!r} has conflicting "
                "source versions")
    sheet = str(
        verification.get("sheet") or result.get("sheet")
        or result_source.get("sheet") or binding.get("sheet") or "").strip()
    reference = _evidence_source_ref(result)
    sha256 = str(
        result.get("sha256") or result.get("content_sha256")
        or result_source.get("sha256") or result_source.get("content_sha256")
        or reference.get("sha256") or "").strip()
    source_binding = {
        key: value for key, value in {
            "resource_id": resource_id,
            "source_version": version,
            "version": version,
            "sha256": sha256,
            "sheet": sheet,
        }.items() if value
    }
    return resource_id, version, source_binding


def _require_catalog_price_rows(
    lines: Sequence[Mapping[str, Any]],
    result: Mapping[str, Any],
    mapping: Mapping[str, str],
) -> None:
    """Require the verified read to contain the complete exact line set."""
    rows = result.get("rows")
    if not isinstance(rows, list) or not rows:
        raise WorkRequestCompileError(
            "catalog quote requires a complete verified price read")
    item_column = mapping["item_column"]
    rows_by_item: Dict[str, Mapping[str, Any]] = {}
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise WorkRequestCompileError(
                f"verified price row {index + 1} is not an object")
        raw_item = row.get(item_column)
        if not isinstance(raw_item, str) or not raw_item:
            raise WorkRequestCompileError(
                f"verified price row {index + 1} has no exact string "
                f"{item_column!r} item")
        if raw_item in rows_by_item:
            raise WorkRequestCompileError(
                f"verified price read contains duplicate item {raw_item!r}")
        rows_by_item[raw_item] = row
    missing = [
        str(line.get("item_id")) for line in lines
        if str(line.get("item_id")) not in rows_by_item
    ]
    if missing:
        raise WorkRequestCompileError(
            "verified price read is missing requested item(s) "
            f"{missing}; catalog quote requires the complete exact line set")
    required_columns = [mapping["price_column"]]
    if mapping.get("currency_column"):
        required_columns.append(mapping["currency_column"])
    for line in lines:
        item_id = str(line.get("item_id"))
        row = rows_by_item[item_id]
        for column in required_columns:
            if column not in row:
                raise WorkRequestCompileError(
                    f"verified price row for {item_id!r} is missing column "
                    f"{column!r}")


def _quote_patch(
    request: QuoteCalculationRequest,
    assignment: Mapping[str, Any],
    context: Mapping[str, Any],
) -> Dict[str, Any]:
    catalog = _is_catalog_quote(request)
    quote_item_column = _requested_quote_item_column(assignment)
    scoped_item_ids: List[str] = []
    if quote_item_column is not None:
        scoped_item_ids = [
            line["item_id"]
            for line in _requested_catalog_quote_lines(assignment)
        ]
    if catalog:
        current_price_scope = None
    else:
        if _has_explicit_requester_quote_lines(assignment):
            raise WorkRequestCompileError(
                "authenticated requester supplied explicit quote_lines; a "
                "non-catalog row quote may not replace requester quantities "
                "with source spreadsheet fields. Retry in catalog mode with "
                "an explicit price_lookup mapping; never take quantity from "
                "source rows.")
        request, current_price_scope = _select_scoped_quote_source(
            request, assignment)
    result = _step_result(assignment, request.source_step_id)
    # Governed business operations always require verified evidence; this is
    # a server policy, not a model-selectable option.
    _require_verified(assignment, request.source_step_id)
    catalog_lines: List[Dict[str, Any]] = []
    catalog_mapping: Dict[str, str] = {}
    catalog_lookup: Dict[str, Any] = {}
    catalog_binding: Dict[str, Any] = {}
    confirmed_currency: Optional[str] = None
    if catalog:
        catalog_lines = _requested_catalog_quote_lines(assignment)
        confirmed_currency = _requested_confirmed_price_currency(assignment)
        catalog_mapping = _catalog_quote_mapping(request, result)
        if quote_item_column is not None:
            if catalog_mapping["item_column"] != quote_item_column:
                raise WorkRequestCompileError(
                    "catalog quote item mapping "
                    f"{catalog_mapping['item_column']!r} differs from the "
                    f"accepted quote_item_column {quote_item_column!r}")
            _require_quote_item_filter(
                assignment,
                request.source_step_id,
                quote_item_column,
                scoped_item_ids,
            )
        if "currency_column" in catalog_mapping:
            if confirmed_currency is not None:
                raise WorkRequestCompileError(
                    "requested confirmed price currency cannot be combined "
                    "with price_lookup.currency_column; choose one currency "
                    "authority")
        else:
            if confirmed_currency is None:
                raise WorkRequestCompileError(
                    "catalog price_lookup with no currency_column requires an "
                    "explicit requester confirmed_price_currency in "
                    "server-owned provenance")
            _validate_confirmed_catalog_source(
                catalog_mapping, result, catalog_lines, confirmed_currency)
            catalog_mapping["confirmed_price_currency"] = confirmed_currency
        resource_id, version, catalog_binding = _catalog_source_identity(
            assignment, request.source_step_id, result)
        _require_catalog_price_rows(catalog_lines, result, catalog_mapping)
        catalog_lookup = {
            **catalog_mapping,
            "resource_id": resource_id,
            "source_version": version,
        }
        source_columns = _columns(result)
        status_columns = price_status_columns(source_columns)
        if status_columns:
            catalog_lookup["status_columns"] = status_columns
        date_columns = price_date_columns(source_columns)
        if date_columns:
            catalog_lookup["date_columns"] = date_columns
        term_columns = price_term_columns(source_columns)
        if term_columns:
            catalog_lookup["term_columns"] = term_columns
        mapped_columns = {}
        mapped_headers = [
            ("item", catalog_mapping["item_column"]),
            ("price", catalog_mapping["price_column"]),
        ]
        if "currency_column" in catalog_mapping:
            mapped_headers.append(
                ("currency", catalog_mapping["currency_column"]))
        for kind, column in mapped_headers:
            headers = repeated_columns(column, source_columns)
            if len(headers) > 1:
                mapped_columns[kind] = headers
        if mapped_columns:
            catalog_lookup["mapped_columns"] = mapped_columns
    discount_rules, discount_sources = _document_discount_evidence(
        assignment, request)
    source_evidence: List[Dict[str, Any]] = []
    for raw in [_evidence_source_ref(result), *[
            {key: source.get(key) for key in (
                "resource_id", "dataset_name", "source_version", "sha256",
                "sheet")}
            for source in discount_sources]]:
        cleaned = {
            key: value for key, value in raw.items()
            if str(value or "").strip()
        }
        identity = (
            cleaned.get("resource_id"), cleaned.get("source_version"),
            cleaned.get("sha256"))
        if identity in {
                (item.get("resource_id"), item.get("source_version"),
                 item.get("sha256")) for item in source_evidence}:
            continue
        if cleaned:
            source_evidence.append(cleaned)
    available = set(_columns(result))
    requested_columns = (
        request.columns.model_dump(exclude_none=True)
        if getattr(request, "columns", None) is not None
        and hasattr(request.columns, "model_dump")
        else dict(getattr(request, "columns", None) or {}))
    if catalog:
        columns = {
            "item_id": catalog_mapping["item_column"],
            "unit_price": catalog_mapping["price_column"],
            **({"currency": catalog_mapping["currency_column"]}
               if "currency_column" in catalog_mapping else {}),
        }
    else:
        columns = (
            request.columns.model_dump(exclude_none=True)
            if hasattr(request.columns, "model_dump")
            else dict(request.columns or {}))
        required = {"item_id", "quantity", "unit_price"}
        missing = sorted(key for key in required if not columns.get(key))
        if missing:
            raise WorkRequestCompileError(
                f"quote mapping is missing required fields {missing}")
        allowed = {
            "item_id", "quantity", "unit_price", "currency", "description",
            "unit", "pack_size", "price_basis", "category", "discount",
        }
        for key, column in columns.items():
            if key not in allowed:
                raise WorkRequestCompileError(
                    f"unsupported quote field mapping {key!r}")
            if available and str(column) not in available:
                raise WorkRequestCompileError(
                    f"quote mapping {key!r} names column {column!r} absent from "
                    f"the accepted source schema")
    # One accepted evidence population must not be turned into the same
    # quote chain twice. A changed term/column set is a reassessment; an
    # identical chain is duplicate work, usually from a repeated review of a
    # durable wait.
    rows_ref = f"${{{request.source_step_id}.rows}}"
    existing_calculate_steps = [
        step for step in assignment.get("steps") or []
        if str(step.get("adapter") or "") == "quote.calculate"
        and str(step.get("status") or "") in (
            "applied", "pending", "waiting", "running")
    ]
    if catalog:
        for step in existing_calculate_steps:
            inputs = step.get("inputs") or {}
            existing_lookup = inputs.get("price_lookup")
            if not isinstance(existing_lookup, Mapping):
                continue
            if (
                list(inputs.get("line_items") or []) == catalog_lines
                and all(
                    existing_lookup.get(key) == catalog_lookup.get(key)
                    for key in (
                        "item_column", "price_column", "currency_column",
                        "confirmed_price_currency", "resource_id",
                        "source_version"))
                and _discount_signature(inputs.get("discount_rules") or [])
                == _discount_signature(discount_rules)
            ):
                raise WorkRequestCompileError(
                    "an equivalent quote calculation from this evidence is "
                    "already present; resolve the durable wait or continue "
                    "different work instead of repeating it")
    else:
        for step in assignment.get("steps") or []:
            if str(step.get("adapter") or "") != "quote.lines_from_rows":
                continue
            if str(step.get("status") or "") not in (
                    "applied", "pending", "waiting", "running"):
                continue
            inputs = step.get("inputs") or {}
            linked_discount_rules = None
            line_items_ref = f"${{{step.get('step_id')}.line_items}}"
            for calculate_step in existing_calculate_steps:
                calculate_inputs = calculate_step.get("inputs") or {}
                if (str(calculate_inputs.get("line_items") or "")
                        == line_items_ref):
                    if "discount_rules" in calculate_inputs:
                        linked_discount_rules = (
                            calculate_inputs.get("discount_rules") or [])
                    break
            if linked_discount_rules is None:
                linked_discount_rules = inputs.get("discount_rules") or []
            if (str(inputs.get("rows") or "") == rows_ref
                    and inputs.get("current_price_scope") == current_price_scope
                    and dict(inputs.get("columns") or {}) == dict(columns)
                    and _discount_signature(linked_discount_rules)
                    == _discount_signature(discount_rules)):
                raise WorkRequestCompileError(
                    "an equivalent quote calculation from this evidence is "
                    "already present; resolve the durable wait or continue "
                    "different work instead of repeating it")
    # Resolve the accepted currency after the mapping/duplicate diagnostics so
    # an invalid column keeps the parent ordering. The currency term and any
    # explicit request/source currency are still validated before source rows
    # are inspected, so a request that omitted values still binds the
    # reviewed/local term without weakening authority.
    currency_term = _resolved_currency(
        assignment, context, "currency", "quote currency")
    quote_currency = currency_term["value"]
    requested_currency = str(request.currency or "").strip().upper()
    if requested_currency and requested_currency != quote_currency:
        raise WorkRequestCompileError(
            f"quote currency {request.currency!r} does not match the "
            f"accepted teaching currency {quote_currency!r}")
    if catalog:
        if (confirmed_currency is not None
                and confirmed_currency != quote_currency):
            raise WorkRequestCompileError(
                f"requested confirmed price currency {confirmed_currency!r} "
                f"does not match the accepted quote currency "
                f"{quote_currency!r}")
        for line in catalog_lines:
            line_currency = str(line.get("currency") or "").strip().upper()
            if line_currency != quote_currency:
                raise WorkRequestCompileError(
                    f"requested quote line {line.get('item_id')!r} currency "
                    f"{line.get('currency')!r} does not match the accepted "
                    f"quote currency {quote_currency!r}")
    if not catalog:
        source_rows = result.get("rows") or []
        if current_price_scope is not None:
            source_rows = current_quote_rows(
                source_rows, **current_price_scope)
        sample_rows = [
            row for row in source_rows
            if isinstance(row, Mapping)
        ][:25]
        resolved_columns = _resolve_quote_columns(
            columns, sample_rows, list(available), currency=quote_currency)
        if resolved_columns != columns:
            columns = resolved_columns
        currency_column = columns.get("currency")
        if currency_column:
            currency_values = [
                str(row.get(currency_column)).strip()
                for row in sample_rows
                if row.get(currency_column) not in (None, "")
            ]
            if not currency_values:
                raise WorkRequestCompileError(
                    f"quote mapping 'currency' column {currency_column!r} has no "
                    "explicit values in the accepted rows")
            malformed = sorted({
                value for value in currency_values
                if len(value) != 3 or not value.isalpha()
            })
            if malformed:
                raise WorkRequestCompileError(
                    f"quote currency column {currency_column!r} contains "
                    f"malformed value(s) {malformed}; no default substitution")
            conflicts = sorted({
                value.upper() for value in currency_values
                if value.upper() != quote_currency
            })
            if conflicts:
                raise WorkRequestCompileError(
                    f"source currency {conflicts!r} conflicts with the accepted "
                    f"quote currency {quote_currency!r}; implicit FX or default "
                    "substitution is not allowed")
        for semantic, column in columns.items():
            if semantic in ("quantity", "unit_price", "discount"):
                for index, row in enumerate(sample_rows):
                    value = row.get(column)
                    if semantic == "discount" and value in (None, ""):
                        continue
                    try:
                        number = Decimal(str(value))
                    except (InvalidOperation, ValueError) as exc:
                        raise WorkRequestCompileError(
                            f"quote mapping {semantic!r} column {column!r} is not "
                            f"numeric in accepted row {index + 1}") from exc
                    if not number.is_finite():
                        raise WorkRequestCompileError(
                            f"quote mapping {semantic!r} column {column!r} is not "
                            f"finite in accepted row {index + 1}")
            if semantic in ("unit", "pack_size", "price_basis"):
                empty = [
                    index + 1 for index, row in enumerate(sample_rows)
                    if str(row.get(column) or "").strip() == ""
                ]
                if empty:
                    raise WorkRequestCompileError(
                        f"quote mapping {semantic!r} column {column!r} is empty "
                        f"in accepted row(s) {empty}; no default substitution")
        if "item_id" in columns:
            for index, row in enumerate(sample_rows):
                if str(row.get(columns["item_id"]) or "").strip() == "":
                    raise WorkRequestCompileError(
                        f"quote mapping 'item_id' column "
                        f"{columns['item_id']!r} is empty in accepted row "
                        f"{index + 1}")
    freight = _resolved_money(
        assignment, context, request.freight.authority_ref, "quote freight",
        quote_currency, (ROLE_FREIGHT_AMOUNT,))
    requested_freight = str(request.freight.value or "").strip()
    if requested_freight and not _same_money(
            requested_freight, freight["value"]):
        raise WorkRequestCompileError(
            f"quote freight {request.freight.value!r} does not match the "
            f"accepted term {freight['value']!r}")
    if request.freight.currency and str(
            request.freight.currency).strip().upper() != quote_currency:
        raise WorkRequestCompileError(
            "quote freight currency must match the quote currency")
    if request.tax.basis == "none":
        tax = _resolved_exemption(
            assignment, context, request.tax.authority_ref,
            "quote tax none")
        tax_input = {"basis": "none"}
    elif request.tax.basis == "rate":
        tax = _resolved_money(
            assignment, context, request.tax.authority_ref,
            "quote tax rate", quote_currency, (ROLE_TAX_RATE,))
        requested_tax = str(request.tax.value or "").strip()
        if requested_tax and not _same_money(requested_tax, tax["value"]):
            raise WorkRequestCompileError(
                f"quote tax rate {request.tax.value!r} does not match the "
                f"accepted term {tax['value']!r}")
        tax_input = {"basis": "rate", "rate": tax["value"],
                     "authority_ref": request.tax.authority_ref}
    else:
        tax = _resolved_money(
            assignment, context, request.tax.authority_ref,
            "quote tax amount", quote_currency, (ROLE_TAX_AMOUNT,))
        requested_tax = str(request.tax.value or "").strip()
        if requested_tax and not _same_money(requested_tax, tax["value"]):
            raise WorkRequestCompileError(
                f"quote tax amount {request.tax.value!r} does not match the "
                f"accepted term {tax['value']!r}")
        tax_input = {"basis": "amount", "amount": tax["value"],
                     "authority_ref": request.tax.authority_ref}
    term_receipt = {
        "currency": dict(currency_term),
        "freight": dict(freight),
        "tax": dict(tax),
    }
    teaching_snapshot = assignment.get("teaching_snapshot") or {}
    try:
        taught_margin = applicable_gross_margin_key(
            teaching_snapshot or context.get("teaching") or {})
    except TermContractError as exc:
        raise WorkRequestCompileError(str(exc)) from exc
    margin_request = request.gross_margin
    margin_ref = margin_request.authority_ref if margin_request else taught_margin
    margin_inputs = {}
    if margin_ref:
        margin = _resolved_money(
            assignment, context, margin_ref, "quote gross margin",
            quote_currency, (ROLE_GROSS_MARGIN,))
        if taught_margin and (margin.get("source") != "teaching"
                              or margin.get("basis") != taught_margin):
            raise WorkRequestCompileError(
                "quote gross margin must use the applicable taught authority")
        if margin_request and not _same_money(margin_request.value, margin["value"]):
            raise WorkRequestCompileError(
                "quote gross margin does not match the accepted term")
        term_receipt["gross_margin"] = margin
        margin_inputs["gross_margin"] = margin["value"]
    for key, receipt_key in (
        ("revision", "teaching_revision"),
        ("fingerprint", "teaching_fingerprint"),
        ("terms_digest", "terms_digest"),
    ):
        value = teaching_snapshot.get(key)
        if value not in (None, ""):
            term_receipt[receipt_key] = value
    map_id = _unique_id(assignment, "quote-lines")
    calc_id = _unique_id(assignment, "quote-total")
    patch = _base_patch(assignment, request, context)
    if discount_rules:
        patch["observations"].append({
            "kind": "document_discount_evidence",
            "rules": [
                {
                    "rule_id": rule.get("rule_id"),
                    "rate": rule.get("rate"),
                    "when": dict(rule.get("when") or {}),
                    "authority": rule.get("authority"),
                    "source_ref": dict(rule.get("source_ref") or {}),
                    **(
                        {"effective_from": rule["effective_from"]}
                        if rule.get("effective_from") is not None else {}
                    ),
                    **(
                        {"effective_to": rule["effective_to"]}
                        if rule.get("effective_to") is not None else {}
                    ),
                }
                for rule in discount_rules
            ],
            "sources": source_evidence,
        })
    discount_step_ids = sorted({
        str(source.get("step_id") or "")
        for source in discount_sources if source.get("step_id")
    })
    supplier_wait_ids = [
        str(step["step_id"]) for step in quote_wait_steps(assignment)
    ]
    if catalog:
        patch["observations"].append({
            "kind": "catalog_quote_request",
            "source_step_id": request.source_step_id,
            "requester_line_count": len(catalog_lines),
            **({"confirmed_price_currency": confirmed_currency}
               if confirmed_currency else {}),
        })
        patch["add_steps"] = [{
            "step_id": calc_id,
            "title": "Calculate requester quantities from verified prices",
            "operation_type": "calculate",
            "adapter": "quote.calculate",
            "depends_on": list(dict.fromkeys([
                request.source_step_id, *supplier_wait_ids,
                *discount_step_ids])),
            "inputs": {
                "line_items": [dict(line) for line in catalog_lines],
                "price_lookup": dict(catalog_lookup),
                "source_binding": dict(catalog_binding),
                "currency": currency_term["value"],
                "freight": freight["value"],
                "tax": tax_input,
                "discount_rules": discount_rules,
                "source_evidence": source_evidence,
                "term_receipt": term_receipt,
                **margin_inputs,
                "term_binding_required": True,
            },
            "effect": "local",
            "requires": [
                {"kind": "receipt", "step_id": request.source_step_id,
                 "require": "verified"},
                *[
                    {"kind": "receipt", "step_id": step_id,
                     "require": "verified"}
                    for step_id in discount_step_ids
                ],
            ],
            "required": True,
        }]
        return patch
    if columns != requested_columns:
        patch["observations"].append({
            "kind": "resolved_quote_columns",
            "columns": dict(columns),
        })
    map_inputs = {
        "rows": f"${{{request.source_step_id}.rows}}",
        "columns": columns,
        "defaults": {"currency": quote_currency},
    }
    source_ref = _evidence_source_ref(result)
    map_inputs["source_identity"] = {
        key: value for key, value in {
            "resource_id": source_ref["resource_id"],
            "version": source_ref["source_version"],
            "sha256": source_ref["sha256"],
            "sheet": source_ref["sheet"],
        }.items() if value
    }
    if result.get("row_numbers") is not None:
        map_inputs["row_numbers"] = f"${{{request.source_step_id}.row_numbers}}"
    if current_price_scope is not None:
        map_inputs["current_price_scope"] = current_price_scope
    patch["add_steps"] = [
        {
            "step_id": map_id,
            "title": "Map accepted evidence to quote lines",
            "operation_type": "calculate",
            "adapter": "quote.lines_from_rows",
            "depends_on": [request.source_step_id],
            "inputs": map_inputs,
            "effect": "local",
            "requires": [{
                "kind": "receipt", "step_id": request.source_step_id,
                "require": "verified"}],
            "required": True,
        },
        {
            "step_id": calc_id,
            "title": "Calculate the evidence-backed quote total",
            "operation_type": "calculate",
            "adapter": "quote.calculate",
            "depends_on": [map_id, *supplier_wait_ids],
            "inputs": {
                "line_items": f"${{{map_id}.line_items}}",
                "currency": currency_term["value"],
                "freight": freight["value"],
                "tax": tax_input,
                "discount_rules": discount_rules,
                "source_evidence": source_evidence,
                "term_receipt": term_receipt,
                **margin_inputs,
                # Marks this as a compiled typed request so removing the
                # receipt cannot silently downgrade it to a legacy caller.
                "term_binding_required": True,
            },
            "effect": "local",
            # A document discount is authority for the arithmetic. Requiring
            # its verified receipt keeps a source replacement from silently
            # changing (or dropping) the rate.
            "requires": [
                {"kind": "receipt", "step_id": step_id,
                 "require": "verified"}
                for step_id in discount_step_ids
            ],
            "required": True,
        },
    ]
    return patch


def _resolve_current_reviewed_quantity(
    assignment: Mapping[str, Any], source_step_id: str,
) -> Any:
    """Read the authoritative current review, failing closed on read errors."""
    try:
        return current_reviewed_quantity(
            assignment, source_step_id=source_step_id)
    except SQLAlchemyError as exc:
        raise WorkRequestCompileError(
            "could not resolve the current approved reviewed quantity for "
            f"source step {source_step_id!r}") from exc


def _reviewed_quantity_patch(
    request: ReviewedQuantityCalculationRequest,
    assignment: Mapping[str, Any],
    context: Mapping[str, Any],
) -> Dict[str, Any]:
    """Compile reviewed quantity work onto the existing formula.calculate path."""
    result = _step_result(assignment, request.source_step_id)
    _require_verified(assignment, request.source_step_id)
    proof = result.get("formula_proof")
    if not isinstance(proof, Mapping) or not proof:
        raise WorkRequestCompileError(
            f"source step {request.source_step_id!r} has no reviewed formula "
            "proof")
    fact = _resolve_current_reviewed_quantity(
        assignment, request.source_step_id)
    if fact is None:
        raise WorkRequestCompileError(
            "no unique current approved reviewed replenishment quantity "
            f"applies to source step {request.source_step_id!r}; the current "
            "supervisor review is missing or ambiguous, so obtain explicit "
            "review before calculating")
    if not isinstance(fact, Mapping):
        raise WorkRequestCompileError(
            "current reviewed quantity authority for source step "
            f"{request.source_step_id!r} is not a valid established fact")
    field_role = str(fact.get("field_id") or "").strip()
    authority_role = str(fact.get("authority_ref") or "").strip()
    if field_role != ROLE_REPLENISHMENT_QUANTITY or (
            authority_role and authority_role != ROLE_REPLENISHMENT_QUANTITY):
        raise WorkRequestCompileError(
            "current reviewed quantity authority for source step "
            f"{request.source_step_id!r} has role "
            f"{(field_role or authority_role or '(missing)')!r}; expected "
            f"{ROLE_REPLENISHMENT_QUANTITY!r}")
    validity = fact.get("validity")
    validity = validity if isinstance(validity, Mapping) else {}
    raw_unit = validity.get("unit")
    output_unit = raw_unit if isinstance(raw_unit, str) else ""
    if not output_unit.strip() or len(output_unit) > 64:
        raise WorkRequestCompileError(
            "current reviewed quantity authority for source step "
            f"{request.source_step_id!r} has no valid output unit in its "
            "validity")
    try:
        reviewed_inputs = ReviewedQuantityRequest(
            source_step_id=request.source_step_id,
            output_role=ROLE_REPLENISHMENT_QUANTITY,
            output_unit=output_unit,
        ).as_inputs()
    except (ReviewedQuantityRequestError, TypeError, ValueError) as exc:
        raise WorkRequestCompileError(
            "current reviewed quantity authority for source step "
            f"{request.source_step_id!r} cannot be bound: {exc}") from exc
    reviewed = reviewed_inputs["reviewed_quantity"]
    for step in assignment.get("steps") or []:
        if str(step.get("adapter") or "") != "formula.calculate":
            continue
        if str(step.get("status") or "") not in (
                "applied", "pending", "waiting", "running"):
            continue
        inputs = step.get("inputs") or {}
        if inputs.get("reviewed_quantity") == reviewed:
            raise WorkRequestCompileError(
                "an equivalent reviewed quantity calculation from this "
                "evidence is already present; continue from the existing "
                "step instead of repeating it")
    calc_id = _unique_id(assignment, "reviewed-quantity")
    patch = _base_patch(assignment, request, context)
    patch["add_steps"] = [{
        "step_id": calc_id,
        "title": "Apply the reviewed quantity result",
        "operation_type": "calculate",
        "adapter": "formula.calculate",
        "depends_on": [request.source_step_id],
        "inputs": reviewed_inputs,
        "effect": "local",
        "requires": [{
            "kind": "receipt", "step_id": request.source_step_id,
            "require": "verified",
        }],
        "required": True,
    }]
    return patch


def _primary_calculation_step(patch: Mapping[str, Any]) -> tuple[str, str]:
    """The verified calculation/reconciliation the artifact must follow."""
    for step in patch.get("add_steps") or []:
        adapter = str((step or {}).get("adapter") or "")
        if adapter in ("quote.calculate", "invoice.reconcile"):
            return str(step.get("step_id") or ""), adapter
    return "", ""


def _requested_artifact_step(
    assignment: Mapping[str, Any], calculation_step: str,
    calculation_adapter: str = "",
    *,
    context: Optional[Mapping[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Render the user-requested output after the verified calculation.

    The model chooses the business calculation; the deterministic compiler
    owns the output mechanics. The output path, deliverable identity and
    artifact criterion were fixed when the objective was accepted.
    """
    if not str(calculation_step or "").strip():
        # A wait/read-only intent has no verified calculation to render; the
        # artifact is compiled with the business calculation that follows.
        return None
    if any(
        str(item.get("status") or "open") == "open"
        for item in (context or {}).get("open_obligations") or []
        if isinstance(item, Mapping)
    ):
        # An open information obligation means the job is still waiting, even
        # when an independent branch produced a verified result. Compiling the
        # whole-objective artifact now would render a partial document and
        # leave a second copy to be compiled after the answer arrives.
        return None
    if any(
        str(step.get("adapter") or "") == "assignment.wait"
        and str(step.get("status") or "") == "waiting"
        for step in assignment.get("steps") or []
        if isinstance(step, Mapping)
    ):
        # The requested output describes the whole objective. Rendering it
        # while a blocking external fact is still open produces a partial
        # document; compile it with the calculation/reconciliation that the
        # accepted reply makes possible.
        return None
    provenance = assignment.get("provenance") or {}
    kind = str(provenance.get("requested_output") or "").strip().lower()
    adapters = {
        "document": "artifact.document",
        "document_reply": "artifact.document",
        "presentation": "artifact.presentation",
    }
    adapter = adapters.get(kind)
    if not adapter:
        return None
    path = str(provenance.get("requested_output_path") or "").strip()
    deliverable_id = str(
        provenance.get("requested_output_deliverable_id") or "").strip()
    if not path or not deliverable_id:
        return None
    result_adapters = {
        profile["adapter"] for profile in BUSINESS_RESULT_PROFILES.values()
    }
    # One current result per business operation: a later recalculated version
    # supersedes the earlier document content, while the earlier receipt stays
    # in durable history.
    latest_by_adapter: Dict[str, str] = {}
    for step in assignment.get("steps") or []:
        if not isinstance(step, Mapping):
            continue
        step_adapter = str(step.get("adapter") or "")
        if (str(step.get("status") or "") == "applied"
                and step_adapter in result_adapters
                and step.get("step_id")):
            latest_by_adapter[step_adapter] = str(step.get("step_id"))
    if calculation_step:
        latest_by_adapter[calculation_adapter or "_current"] = (
            calculation_step)
    intent = provenance.get("registered_employee_work")
    if isinstance(intent, Mapping):
        from core.employee_benchmark_evidence import registered_employee_assignment_workload

        workload = registered_employee_assignment_workload(
            str(intent.get("task_id") or ""))
        if (workload and workload["dataset_sha256"] == intent.get("dataset_sha256")
                and workload["scope"] == intent.get("scope")):
            for group in workload["required_adapter_groups"]:
                if group <= result_adapters and not group.intersection(latest_by_adapter):
                    # The requested document represents the whole registered
                    # workload. Keep the artifact criterion open until every
                    # required business result can be included.
                    return None
    result_step_ids = list(latest_by_adapter.values())
    return {
        "step_id": _unique_id(assignment, "requested-artifact"),
        "title": f"Render the requested {kind}",
        "operation_type": "present",
        "adapter": adapter,
        "depends_on": [calculation_step],
        "inputs": {
            "path": path,
            "title": str(assignment.get("objective") or "")[:200],
            "deliverable_id": deliverable_id,
            "content": "",
            "compose_from_results": True,
            # Render the verified business results required by the objective
            # (plus the calculation this patch is adding), never a stale or
            # superseded result.
            "result_step_ids": result_step_ids,
        },
        "effect": "local",
        "requires": [
            {"kind": "receipt", "step_id": step_id,
             "require": "verified"}
            for step_id in result_step_ids
        ],
        "required": True,
    }


_TEXT_DOCUMENT_OUTPUT_ADAPTERS = frozenset({
    "artifact.document", "artifact.presentation", "email.draft",
})
_TEXT_DOCUMENT_DIRECT_FIELDS = (
    "accepted_text", "accepted_answer", "answer_text", "text_result",
    "extracted_text", "transcript", "text", "answer", "response", "content",
    "body", "value",
)
_TEXT_DOCUMENT_PASSAGE_FIELDS = ("passage", "excerpt", "quote")
_TEXT_DOCUMENT_LIST_FIELDS = (
    "passages", "paragraphs", "pages", "segments", "spans", "excerpts",
    "quotes",
)
_TEXT_DOCUMENT_UNIT_TEXT_FIELDS = (
    "text", "content", "quote", "excerpt", "passage", "value",
    "paragraph_text",
)
_TEXT_DOCUMENT_CITATION_KEYS = (
    "citation", "citations", "stored_citation", "evidence_ref",
    "evidence_refs", "source_ref", "source_refs", "reference", "references",
    "quote_citation",
)


def _text_citation_items(value: Any) -> List[Any]:
    """Preserve actual stored citation values without inventing identity."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, Mapping):
        keys = set(value)
        if keys and keys <= {"citations", "items", "references"}:
            items: List[Any] = []
            for key in value:
                items.extend(_text_citation_items(value.get(key)))
            return items
        return [dict(value)]
    if isinstance(value, (list, tuple)):
        items = []
        for item in value:
            items.extend(_text_citation_items(item))
        return items
    return []


def _text_citation_key(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"),
                          default=str)
    except (TypeError, ValueError):
        return repr(value)


def _unique_text_citations(values: Sequence[Any]) -> List[Any]:
    unique: List[Any] = []
    seen: set[str] = set()
    for value in values:
        key = _text_citation_key(value)
        if key not in seen:
            seen.add(key)
            unique.append(value)
    return unique


def _stored_citations(
    container: Mapping[str, Any], *, include_evidence: bool = False,
) -> List[Any]:
    keys = list(_TEXT_DOCUMENT_CITATION_KEYS)
    if include_evidence:
        keys.append("evidence")
    values: List[Any] = []
    for key in keys:
        if key in container:
            values.extend(_text_citation_items(container.get(key)))
    return _unique_text_citations(values)


def _text_document_units(
    result: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    """Collect accepted text units and their own stored passage citations."""
    units: List[Dict[str, Any]] = []
    seen: set[tuple[str, str, bool]] = set()

    def add(
        text: Any, citations: Sequence[Any], *, primary: bool,
    ) -> None:
        if not isinstance(text, str) or not text.strip():
            return
        citation_values = _unique_text_citations(list(citations))
        key = (
            text,
            _text_citation_key(citation_values),
            bool(primary),
        )
        if key in seen:
            return
        seen.add(key)
        units.append({
            "text": text,
            "citations": citation_values,
            "primary": bool(primary),
        })

    containers: List[Mapping[str, Any]] = [result]
    data = result.get("data")
    if isinstance(data, Mapping):
        containers.append(data)
    for container in containers:
        container_citations = _stored_citations(
            container, include_evidence=True)
        for key in _TEXT_DOCUMENT_DIRECT_FIELDS:
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                add(value, container_citations, primary=True)
        for key in _TEXT_DOCUMENT_PASSAGE_FIELDS:
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                add(value, container_citations, primary=False)
            elif isinstance(value, Mapping):
                text = next((
                    value.get(field)
                    for field in _TEXT_DOCUMENT_UNIT_TEXT_FIELDS
                    if isinstance(value.get(field), str)
                    and value.get(field).strip()
                ), None)
                citations = (
                    _stored_citations(value, include_evidence=True)
                    or container_citations
                )
                add(text, citations, primary=False)
        for key in _TEXT_DOCUMENT_LIST_FIELDS:
            items = container.get(key)
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, str):
                    add(item, container_citations, primary=False)
                elif isinstance(item, Mapping):
                    text = next((
                        item.get(field)
                        for field in _TEXT_DOCUMENT_UNIT_TEXT_FIELDS
                        if isinstance(item.get(field), str)
                        and item.get(field).strip()
                    ), None)
                    citations = (
                        _stored_citations(item, include_evidence=True)
                        or container_citations
                    )
                    add(text, citations, primary=False)
    return units


def _text_result_is_accepted(result: Mapping[str, Any]) -> bool:
    if result.get("accepted") is False:
        return False
    status = str(result.get("status") or "").strip().lower()
    if status in {
            "rejected", "refused", "failed", "error", "cancelled", "canceled",
            "pending", "waiting", "open", "incomplete", "conflict",
            "unavailable", "partial"}:
        return False
    verification = result.get("verification")
    if isinstance(verification, Mapping):
        verification_status = str(
            verification.get("status") or "").strip().lower()
        if verification_status and verification_status not in {
                "verified", "accepted", "ok", "complete", "passed"}:
            return False
    return True


def _text_result_source_identity(
    step: Mapping[str, Any], result: Mapping[str, Any],
) -> Dict[str, Any]:
    """Path-free stored source identity used only when no citation is stored."""
    identity = {
        key: value for key, value in _evidence_source_ref(result).items()
        if str(value or "").strip()
    }
    inputs = step.get("inputs") if isinstance(step.get("inputs"), Mapping) else {}
    binding = (
        inputs.get("resource_binding")
        if isinstance(inputs.get("resource_binding"), Mapping) else {})
    for target, sources in {
        "resource_id": (binding.get("resource_id"),),
        "dataset_name": (binding.get("dataset_name"),),
        "source_version": (
            binding.get("source_version"), binding.get("version")),
        "sha256": (
            binding.get("sha256"), binding.get("content_sha256")),
        "sheet": (binding.get("sheet"),),
    }.items():
        if identity.get(target):
            continue
        for value in sources:
            if value not in (None, ""):
                identity[target] = str(value)
                break
    verification = (
        result.get("verification")
        if isinstance(result.get("verification"), Mapping) else {})
    source = result.get("source") if isinstance(
        result.get("source"), Mapping) else {}
    for key in ("document_id", "page", "page_number", "paragraph",
                "paragraph_number"):
        if identity.get(key):
            continue
        for container in (result, verification, binding, source):
            value = container.get(key) if isinstance(container, Mapping) else None
            if value not in (None, ""):
                identity[key] = value
                break
    if any(str(value or "").strip() for value in identity.values()):
        identity["step_id"] = str(step.get("step_id") or "")
    return identity


def _bound_grounded_text(
    step: Mapping[str, Any],
    result: Mapping[str, Any],
    requested_passage: Optional[str],
) -> tuple[str, List[Any], Dict[str, Any]]:
    """Bind one exact accepted passage to its actual stored citation."""
    units = _text_document_units(result)
    if not units:
        raise WorkRequestCompileError(
            "accepted evidence step has no verified textual result to render")
    if requested_passage is not None:
        matched = [
            unit for unit in units if requested_passage in unit["text"]
        ]
        if not matched:
            raise WorkRequestCompileError(
                "requested passage is not an exact substring of the verified "
                "accepted textual result")
        passage_text = requested_passage
        passage_units = [
            unit for unit in matched
            if not unit["primary"] and unit["citations"]
        ]
        bound_units = passage_units or matched
        citation_signatures = {
            tuple(_text_citation_key(item) for item in unit["citations"])
            for unit in bound_units if unit["citations"]
        }
        if len(citation_signatures) > 1:
            raise WorkRequestCompileError(
                "requested passage matches more than one stored citation; "
                "bind one exact passage with an unambiguous stored citation")
    else:
        primary = [unit for unit in units if unit["primary"]]
        if primary:
            passage_text = "\n\n".join(unit["text"] for unit in primary)
            bound_units = primary
        else:
            passage_text = "\n\n".join(unit["text"] for unit in units)
            bound_units = units
    citations = _unique_text_citations([
        citation for unit in bound_units for citation in unit["citations"]
    ])
    if not citations:
        citations = _stored_citations(result, include_evidence=True)
        data = result.get("data")
        if isinstance(data, Mapping):
            citations = _unique_text_citations([
                *citations,
                *_stored_citations(data, include_evidence=True),
            ])
    identity = _text_result_source_identity(step, result)
    if not citations:
        if identity:
            citations = [identity]
        else:
            raise WorkRequestCompileError(
                "accepted textual evidence has no stored citation or source "
                "identity; refusing to invent a source")
    return passage_text, citations, identity


def _text_document_safe_filename(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    candidate = value.strip()
    if (not candidate or len(candidate) > 255
            or candidate in {".", ".."}
            or any(character in "{}[]" or ord(character) < 32
                   or ord(character) == 127 for character in candidate)
            or "/" in candidate or "\\" in candidate
            or "://" in candidate):
        return ""
    return candidate


def _text_document_safe_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    candidate = value.strip()
    if (not candidate or len(candidate) > 2048 or "\\" in candidate
            or any(character.isspace() or ord(character) < 32
                   or ord(character) == 127 for character in candidate)):
        return ""
    try:
        from urllib.parse import urlsplit
        from ipaddress import ip_address

        parsed = urlsplit(candidate)
        parsed.port
        hostname = (parsed.hostname or "").rstrip(".")
        if (parsed.scheme.lower() not in {"http", "https"}
                or not parsed.netloc or not hostname
                or parsed.username is not None
                or parsed.password is not None):
            return ""
        if (hostname == "localhost"
                or hostname.endswith((".localhost", ".local"))):
            return ""
        try:
            address = ip_address(hostname)
        except ValueError:
            address = None
        if address is not None and (
                address.is_private or address.is_loopback
                or address.is_link_local or address.is_reserved
                or address.is_multicast or address.is_unspecified):
            return ""
    except ValueError:
        return ""
    return candidate


def _text_document_path_basename(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    candidate = value.strip()
    if not candidate or any(
            ord(character) < 32 or ord(character) == 127
            for character in candidate):
        return ""
    basename = re.split(r"[\\/]", candidate)[-1]
    return _text_document_safe_filename(basename)


def _text_document_source_lines(
    citations: Sequence[Any], source_result: Optional[Mapping[str, Any]] = None,
) -> List[str]:
    identifiers: List[str] = []
    seen: set[str] = set()

    def add(identifier: str) -> None:
        if identifier and identifier not in seen:
            seen.add(identifier)
            identifiers.append(identifier)

    def visit(value: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(value, str):
            candidate = value.strip()
            if candidate.startswith(("{", "[")):
                return
            if _text_document_safe_url(candidate):
                add(candidate)
            elif _text_document_safe_filename(candidate):
                add(candidate)
            elif ("/" in candidate or "\\" in candidate) and not any(
                    character.isspace() for character in candidate):
                add(_text_document_path_basename(candidate))
            return
        if isinstance(value, Mapping):
            found = False
            for key in (
                    "file_name", "filename", "file", "document_name",
                    "source_file", "source_file_name", "source_name"):
                filename = _text_document_safe_filename(value.get(key))
                if filename:
                    add(filename)
                    found = True
            for key in (
                    "captured_url", "capture_url", "url", "source_url",
                    "final_url", "resolved_url", "document_url", "href", "uri"):
                url = _text_document_safe_url(value.get(key))
                if url:
                    add(url)
                    found = True
            if not found:
                for key in (
                        "path", "file_path", "local_path", "source_path",
                        "document_path"):
                    basename = _text_document_path_basename(value.get(key))
                    if basename:
                        add(basename)
                        break
            for nested in value.values():
                if isinstance(nested, (Mapping, list, tuple)):
                    visit(nested, depth + 1)
            return
        if isinstance(value, (list, tuple)):
            for item in value:
                visit(item, depth + 1)

    for citation in citations:
        visit(citation)
    if not identifiers and source_result is not None:
        visit(source_result)
    return [f"Source: {identifier}" for identifier in identifiers]


def _text_document_source_text_intent(
    assignment: Mapping[str, Any],
) -> bool:
    """Positive gate on the stored proposal output intent for text rendering."""
    provenance = assignment.get("provenance")
    if not isinstance(provenance, Mapping):
        return False
    return provenance.get("output_intent") == "source_text_document"


def _has_active_commercial_business_requirement(
    assignment: Mapping[str, Any],
) -> bool:
    """An unsatisfied business requirement still needs its verified result."""
    for requirement in assignment.get("business_requirements") or []:
        if not isinstance(requirement, Mapping):
            continue
        status = str(requirement.get("status") or "").strip().lower()
        if status == "satisfied":
            continue
        operation = str(requirement.get("operation") or "").strip()
        if operation and operation not in BUSINESS_RESULT_PROFILES:
            continue
        return True
    return False


def _text_document_artifact_step(
    assignment: Mapping[str, Any],
    *,
    source_step_id: Optional[str],
    passage: Optional[str],
    context: Optional[Mapping[str, Any]] = None,
) -> tuple[Dict[str, Any], Dict[str, Any]]:
    """Compile one requested local document from accepted textual evidence."""
    if any(
        str(item.get("status") or "open") == "open"
        for item in (context or {}).get("open_obligations") or []
        if isinstance(item, Mapping)
    ):
        raise WorkRequestCompileError(
            "an information obligation is still open; the requested document "
            "cannot be rendered from a partial result")
    if any(
        str(step.get("adapter") or "") == "assignment.wait"
        and str(step.get("status") or "") == "waiting"
        for step in assignment.get("steps") or []
        if isinstance(step, Mapping)
    ):
        raise WorkRequestCompileError(
            "a blocking external fact is still awaited; the requested "
            "document cannot be rendered before it is accepted")
    if not _text_document_source_text_intent(assignment):
        raise WorkRequestCompileError(
            "the source-text document path requires stored proposal intent "
            "output_intent 'source_text_document'")
    provenance = assignment.get("provenance") or {}
    kind = str(provenance.get("requested_output") or "").strip().lower()
    if kind != "document":
        raise WorkRequestCompileError(
            "the source-text document path only renders requested_output "
            "'document'")
    if _has_active_commercial_business_requirement(assignment):
        raise WorkRequestCompileError(
            "an active commercial business requirement still requires its "
            "verified calculation; accepted source text alone cannot render "
            "the requested document")
    if _has_explicit_requester_quote_lines(assignment):
        raise WorkRequestCompileError(
            "authenticated requester quote_lines require the verified "
            "commercial calculation path; accepted source text alone cannot "
            "render the requested document")
    adapter = "artifact.document"
    path = str(provenance.get("requested_output_path") or "").strip()
    deliverable_id = str(
        provenance.get("requested_output_deliverable_id") or "").strip()
    if not path or not deliverable_id:
        raise WorkRequestCompileError(
            "no accepted requested document deliverable exists for this "
            "textual evidence")
    authorized = {
        str(action) for action in assignment.get("authorized_actions") or []
    }
    if "present" not in authorized:
        raise WorkRequestCompileError(
            "rendering the requested document requires accepted present "
            "capability")
    if source_step_id is not None:
        step = step_by_id(dict(assignment), source_step_id)
        if step is None:
            raise WorkRequestCompileError(
                f"unknown evidence step {source_step_id!r}")
        if str(step.get("adapter") or "") in _TEXT_DOCUMENT_OUTPUT_ADAPTERS:
            raise WorkRequestCompileError(
                f"evidence step {source_step_id!r} is already an output "
                "artifact, not accepted textual evidence")
        result = _step_result(assignment, source_step_id)
        _require_verified(assignment, source_step_id)
        if not _text_result_is_accepted(result):
            raise WorkRequestCompileError(
                f"evidence step {source_step_id!r} is not an accepted textual "
                "result")
        source_step = step
        source_result = result
        bound_source_step_id = source_step_id
    else:
        candidates: List[tuple[str, Mapping[str, Any], Mapping[str, Any]]] = []
        for step in assignment.get("steps") or []:
            if not isinstance(step, Mapping):
                continue
            step_id = str(step.get("step_id") or "")
            if (not step_id or str(step.get("status") or "") != "applied"
                    or str(step.get("adapter") or "")
                    in _TEXT_DOCUMENT_OUTPUT_ADAPTERS):
                continue
            result = step.get("result")
            if (not isinstance(result, Mapping) or not result
                    or not _text_document_units(result)):
                continue
            try:
                resolved_result = _step_result(assignment, step_id)
                _require_verified(assignment, step_id)
                if not _text_result_is_accepted(resolved_result):
                    continue
            except WorkRequestCompileError:
                continue
            candidates.append((step_id, step, resolved_result))
        if not candidates:
            raise WorkRequestCompileError(
                "no verified accepted textual result exists in this assignment")
        if len(candidates) > 1:
            raise WorkRequestCompileError(
                "more than one verified accepted textual result exists; name "
                "the exact source_step_id and passage")
        bound_source_step_id, source_step, source_result = candidates[0]
    passage_text, citations, identity = _bound_grounded_text(
        source_step, source_result, passage)
    rendered_citations = _text_document_source_lines(citations, source_result)
    content = passage_text
    if rendered_citations:
        content = f"{passage_text}\n\n" + "\n".join(rendered_citations)
    artifact_step = {
        "step_id": _unique_id(assignment, "requested-artifact"),
        "title": f"Render the requested {kind}",
        "operation_type": "present",
        "adapter": adapter,
        "depends_on": [bound_source_step_id],
        "inputs": {
            "path": path,
            "title": "Source note",
            "deliverable_id": deliverable_id,
            "content": content,
            "literal_evidence_text": passage_text,
            "literal_evidence_sources": rendered_citations,
            "compose_from_results": False,
            "result_step_ids": [bound_source_step_id],
        },
        "effect": "local",
        "requires": [{
            "kind": "receipt", "step_id": bound_source_step_id,
            "require": "verified",
        }],
        "required": True,
    }
    receipt = {
        "source_step_id": bound_source_step_id,
        "deliverable_id": deliverable_id,
        "passage": passage_text,
        "citations": citations,
        "source_identity": identity,
    }
    return artifact_step, receipt


def _text_document_patch(
    request: GroundedTextDocumentRequest,
    assignment: Mapping[str, Any],
    context: Mapping[str, Any],
) -> Dict[str, Any]:
    artifact_step, receipt = _text_document_artifact_step(
        assignment,
        source_step_id=request.source_step_id,
        passage=request.passage,
        context=context,
    )
    patch = _base_patch(assignment, request, context)
    if not request.source_step_id:
        patch["observations"].insert(
            1, {"kind": "evidence", "step_id": receipt["source_step_id"]})
    patch["observations"].append({
        "kind": "grounded_text_document_request",
        "source_step_id": receipt["source_step_id"],
        "deliverable_id": receipt["deliverable_id"],
        "passage_sha256": hashlib.sha256(
            str(receipt["passage"]).encode("utf-8")).hexdigest(),
        "citation_count": len(receipt["citations"]),
        "citations": list(receipt["citations"]),
        "source_identity": dict(receipt["source_identity"]),
    })
    patch["add_steps"] = [artifact_step]
    return patch


def compile_requested_text_document_patch(
    assignment: Mapping[str, Any],
    *,
    context: Optional[Mapping[str, Any]] = None,
    source_step_id: Optional[str] = None,
    passage: Optional[str] = None,
) -> Dict[str, Any]:
    """Public bounded compiler seam for one requested text-grounded document."""
    request = GroundedTextDocumentRequest(
        operation="text_document",
        source_step_id=source_step_id,
        passage=passage,
    )
    return _text_document_patch(request, assignment, dict(context or {}))


def _requested_reply_draft_step(
    assignment: Mapping[str, Any],
    calculation_step: str,
    calculation_adapter: str,
    requested_step: Mapping[str, Any],
) -> Optional[Dict[str, Any]]:
    """Pair an explicitly requested local reply draft with the quote document.

    The reply is only emitted after the typed verified quote calculation and
    its requested Word document exist in this same patch. It carries no
    recipient, cc, attachments, custom body or send authority; the existing
    planner reply-from-total mechanics read the calculation receipt and the
    current document.
    """
    provenance = assignment.get("provenance") or {}
    kind = str(provenance.get("requested_output") or "").strip().lower()
    if kind != "document_reply":
        return None
    if calculation_adapter != "quote.calculate" or not calculation_step:
        return None
    if str(requested_step.get("adapter") or "") != "artifact.document":
        return None
    requested_step_id = str(requested_step.get("step_id") or "").strip()
    if not requested_step_id:
        return None
    base_step_id = str(
        provenance.get("requested_reply_step_id") or "").strip() or (
            "requested-reply-draft")
    deliverable_id = str(
        provenance.get("requested_reply_deliverable_id") or "").strip() or (
            "del-requested-reply")
    reply_step_id = _unique_id(assignment, base_step_id)
    requires = [
        {"kind": "receipt", "step_id": calculation_step,
         "require": "verified"},
        {"kind": "receipt", "step_id": requested_step_id,
         "require": "verified"},
    ]
    from core.assignment_planner import _deliverable_step

    steps = _deliverable_step(
        {
            "kind": "email_draft",
            "step_id": reply_step_id,
            "deliverable_id": deliverable_id,
            "description": "the requested quote reply draft",
            "reply_from_total": True,
            "requires": requires,
        },
        index=1,
        depends_on=[calculation_step, requested_step_id],
        teaching=dict(assignment.get("teaching_snapshot") or {}),
        objective=str(assignment.get("objective") or ""),
        calculation_step=calculation_step,
        source_step=None,
        transport_adapter=None,
        reply_document_step=requested_step_id,
    )
    if not steps:
        return None
    step = steps[0]
    patch = {
        "step_id": step.get("step_id") or reply_step_id,
        "title": step.get("title"),
        "operation_type": step.get("operation_type"),
        "adapter": step.get("adapter"),
        "depends_on": [calculation_step, requested_step_id],
        "inputs": step.get("inputs"),
        "effect": "local",
        "requires": requires,
        "required": True,
    }
    if step.get("approval_required"):
        patch["approval_required"] = step["approval_required"]
        if step.get("approval_purpose") is not None:
            patch["approval_purpose"] = step["approval_purpose"]
    return patch


def _invoice_role_name(required_keys: Sequence[str]) -> str:
    for role, keys in INVOICE_ROLE_REQUIREMENTS.items():
        if tuple(required_keys) == tuple(keys):
            return role
    return ""


def _invoice_line_items(data: Mapping[str, Any]) -> Any:
    value = data.get("line_items")
    if isinstance(value, (list, tuple)) and value:
        return list(value)
    return None


def _invoice_missing_required(
    data: Mapping[str, Any],
    fields: Mapping[str, str],
    required_keys: Sequence[str],
) -> List[str]:
    line_items = _invoice_line_items(data)
    if line_items is None:
        return [
            key for key in required_keys
            if not fields.get(key)
            or fields[key] not in data
            or data.get(fields[key]) in (None, "")
        ]
    line_keys = INVOICE_LINE_ITEM_REQUIREMENTS.get(
        _invoice_role_name(required_keys), ())
    missing = [
        key for key in required_keys
        if key not in line_keys and (
            not fields.get(key)
            or fields[key] not in data
            or data.get(fields[key]) in (None, "")
        )
    ]
    for index, line in enumerate(line_items, start=1):
        if not isinstance(line, Mapping):
            missing.extend(
                f"line_items[{index}].{key}" for key in line_keys)
            continue
        for key in line_keys:
            source_key = fields.get(key) or key
            if (not source_key or source_key not in line
                    or line.get(source_key) in (None, "")):
                missing.append(f"line_items[{index}].{key}")
    return missing


def _invoice_is_non_po_evidence(data: Mapping[str, Any]) -> bool:
    keys = (
        "invoice_id", "invoice_number", "receive_id",
        "received_status", "received_quantity",
    )
    if any(data.get(key) not in (None, "") for key in keys):
        return True
    line_items = _invoice_line_items(data) or ()
    return any(
        isinstance(line, Mapping)
        and any(line.get(key) not in (None, "") for key in keys)
        for line in line_items
    )


def _invoice_evidence_shape(
    assignment: Mapping[str, Any],
    step_id: str,
    mapping: Mapping[str, Any],
    defaults: Mapping[str, str],
    required_keys: Sequence[str],
    label: str,
) -> Dict[str, Any]:
    step = step_by_id(assignment, step_id)
    result = (step or {}).get("result")
    data = result.get("data") if isinstance(result, Mapping) else None
    if not isinstance(data, Mapping):
        raise WorkRequestCompileError(
            f"{label} step {step_id!r} has no structured evidence data")
    fields = {
        key: str(mapping.get(key) or defaults[key])
        for key in defaults if key in defaults
    }
    missing = _invoice_missing_required(data, fields, required_keys)
    if missing:
        raise WorkRequestCompileError(
            f"{label} step {step_id!r} is missing required field(s) "
            f"{sorted(missing)}; bind the step that contains this record")
    return dict(data)


def _invoice_role_candidates(
    assignment: Mapping[str, Any],
    fields: Mapping[str, str],
    required_keys: Sequence[str],
) -> List[str]:
    candidates = []
    seen_sources = set()
    for step in assignment.get("steps") or []:
        if not isinstance(step, Mapping) or step.get("status") != "applied":
            continue
        result = step.get("result")
        data = result.get("data") if isinstance(result, Mapping) else None
        if not isinstance(data, Mapping):
            continue
        if (
            tuple(required_keys) == INVOICE_ROLE_REQUIREMENTS[
                "purchase_order"]
            and _invoice_is_non_po_evidence(data)
        ):
            # An invoice or receipt can name the same supplier and order.
            # Those references, including line-level receipts, do not make
            # it purchase-order evidence.
            continue
        if not _invoice_missing_required(data, fields, required_keys):
            inputs = step.get("inputs") if isinstance(
                step.get("inputs"), Mapping) else {}
            binding = inputs.get("resource_binding") if isinstance(
                inputs.get("resource_binding"), Mapping) else {}
            identity = "|".join(str(binding.get(key) or "") for key in (
                "resource_id", "dataset_name", "source", "external_id",
                "source_version", "sheet"))
            if identity:
                if identity in seen_sources:
                    # A duplicate read of the exact same source version is
                    # the same evidence, not an ambiguous business role.
                    continue
                seen_sources.add(identity)
            candidates.append(str(step.get("step_id") or ""))
    return [item for item in candidates if item]


def _bind_invoice_role(
    assignment: Mapping[str, Any],
    bound: str,
    fields: Mapping[str, str],
    required_keys: Sequence[str],
    label: str,
) -> str:
    candidates = _invoice_role_candidates(
        assignment, fields, required_keys)
    if bound in candidates:
        return bound
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise WorkRequestCompileError(
            f"no accepted evidence step contains the {label} fields "
            f"{list(required_keys)}; add or read the correct source")
    raise WorkRequestCompileError(
        f"{label} binding is ambiguous across accepted steps {candidates}; "
        "name the exact step")


INVOICE_FIELD_DEFAULTS = {
    "po_id": "po_id", "invoice_id": "invoice_id",
    "quantity": "quantity", "unit_price": "unit_price",
    "freight": "freight", "currency": "currency",
    "version": "version", "resource_id": "resource_id",
}
PURCHASE_ORDER_FIELD_DEFAULTS = {
    "po_id": "po_id", "vendor_id": "vendor_id",
}
RECEIVING_FIELD_DEFAULTS = {
    "po_id": "po_id", "received_quantity": "received_quantity",
    "version": "version",
}
INVOICE_ROLE_REQUIREMENTS = {
    "invoice": ("invoice_id", "po_id", "quantity", "unit_price"),
    "purchase_order": ("po_id", "vendor_id"),
    "receiving": ("po_id", "received_quantity"),
}
INVOICE_LINE_ITEM_REQUIREMENTS = {
    "invoice": ("item_id", "unit", "quantity", "unit_price"),
    "purchase_order": ("item_id", "unit", "quantity", "unit_price"),
    "receiving": ("item_id", "unit", "received_quantity"),
}


def _invoice_requirement_identity(
    assignment: Mapping[str, Any],
) -> Dict[str, str]:
    """Exact invoice/PO identity the unresolved requirement must satisfy."""
    for requirement in assignment.get("business_requirements") or []:
        if not isinstance(requirement, Mapping):
            continue
        if str(requirement.get("operation") or "") != (
                "invoice_reconciliation"):
            continue
        if str(requirement.get("status") or "") == "satisfied":
            continue
        identity = dict(
            requirement.get("subject_identity") or {})
        provenance = (
            assignment.get("provenance") or {}).get(
                "objective_identities") or {}
        if isinstance(provenance, Mapping):
            for key in ("invoice_id", "po_id"):
                value = str(provenance.get(key) or "").strip()
                if value and not identity.get(key):
                    identity[key] = value
        return {
            str(key): str(value)
            for key, value in identity.items()
            if value not in (None, "")
        }
    provenance = (
        assignment.get("provenance") or {}).get(
            "objective_identities") or {}
    if isinstance(provenance, Mapping):
        return {
            str(key): str(value)
            for key, value in provenance.items()
            if key in ("invoice_id", "po_id")
            and value not in (None, "")
        }
    return {}


def _invoice_patch(
    request: InvoiceReconciliationRequest,
    assignment: Mapping[str, Any],
    context: Mapping[str, Any],
) -> Dict[str, Any]:
    invoice_fields = dict(
        request.invoice_fields) or dict(INVOICE_FIELD_DEFAULTS)
    po_fields = dict(
        request.purchase_order_fields) or dict(
            PURCHASE_ORDER_FIELD_DEFAULTS)
    receiving_fields = dict(
        request.receiving_fields) or dict(RECEIVING_FIELD_DEFAULTS)
    additional_receipt_steps = list(
        request.additional_receipt_steps)
    if additional_receipt_steps:
        primary_receiving_step_id = request.receiving_step_id
        if not isinstance(primary_receiving_step_id, str):
            raise WorkRequestCompileError(
                "additional receiving steps require an explicit primary "
                "receiving_step_id")
        if not primary_receiving_step_id.strip():
            raise WorkRequestCompileError(
                "additional receiving steps require an explicit primary "
                "receiving_step_id")
        if primary_receiving_step_id != primary_receiving_step_id.strip() or any(
                character.isspace()
                for character in primary_receiving_step_id) or len(
                    primary_receiving_step_id) > 80:
            raise WorkRequestCompileError(
                f"malformed primary receiving step ID "
                f"{primary_receiving_step_id!r}")
        if request.receiving_fields and dict(
                request.receiving_fields) != dict(RECEIVING_FIELD_DEFAULTS):
            raise WorkRequestCompileError(
                "split deliveries do not support custom receiving_fields")
        normalized_additional_receipt_steps = []
        for raw_step_id in additional_receipt_steps:
            if not isinstance(raw_step_id, str):
                raise WorkRequestCompileError(
                    "additional receiving step IDs must be strings")
            step_id = raw_step_id.strip()
            if not step_id:
                raise WorkRequestCompileError(
                    "additional receiving step IDs must not be blank")
            if step_id != raw_step_id or any(
                    character.isspace() for character in step_id):
                raise WorkRequestCompileError(
                    f"malformed additional receiving step ID {raw_step_id!r}")
            if len(step_id) > 80:
                raise WorkRequestCompileError(
                    f"malformed additional receiving step ID {step_id!r}")
            if step_id in normalized_additional_receipt_steps:
                raise WorkRequestCompileError(
                    f"duplicate additional receiving step ID {step_id!r}")
            normalized_additional_receipt_steps.append(step_id)
        additional_receipt_steps = (
            normalized_additional_receipt_steps)
    invoice_step_id = _bind_invoice_role(
        assignment, request.invoice_step_id or "", invoice_fields,
        INVOICE_ROLE_REQUIREMENTS["invoice"], "invoice")
    purchase_order_step_id = _bind_invoice_role(
        assignment, request.purchase_order_step_id or "", po_fields,
        INVOICE_ROLE_REQUIREMENTS["purchase_order"], "purchase order")
    receiving_step_id = _bind_invoice_role(
        assignment, request.receiving_step_id or "", receiving_fields,
        INVOICE_ROLE_REQUIREMENTS["receiving"], "receiving")
    if additional_receipt_steps:
        requested_step_ids = {
            "invoice_step_id": request.invoice_step_id or "",
            "purchase_order_step_id": request.purchase_order_step_id or "",
            "receiving_step_id": request.receiving_step_id or "",
        }
        bound_step_ids = {
            "invoice_step_id": invoice_step_id,
            "purchase_order_step_id": purchase_order_step_id,
            "receiving_step_id": receiving_step_id,
        }
        for field_name, requested_step_id in requested_step_ids.items():
            bound_step_id = bound_step_ids[field_name]
            if bound_step_id != requested_step_id:
                raise WorkRequestCompileError(
                    f"split deliveries must bind {field_name} exactly; "
                    f"requested {requested_step_id!r}, bound "
                    f"{bound_step_id!r}")
    for step_id in (
            invoice_step_id, purchase_order_step_id, receiving_step_id):
        _step_result(assignment, step_id)
        _require_verified(assignment, step_id)
    invoice_data = _invoice_evidence_shape(
        assignment, invoice_step_id, invoice_fields, invoice_fields,
        INVOICE_ROLE_REQUIREMENTS["invoice"], "invoice")
    po_data = _invoice_evidence_shape(
        assignment, purchase_order_step_id, po_fields, po_fields,
        INVOICE_ROLE_REQUIREMENTS["purchase_order"], "purchase order")
    receiving_data = _invoice_evidence_shape(
        assignment, receiving_step_id, receiving_fields,
        receiving_fields, INVOICE_ROLE_REQUIREMENTS["receiving"], "receiving")
    additional_receiving_data = []
    for step_id in additional_receipt_steps:
        _step_result(assignment, step_id)
        _require_verified(assignment, step_id)
        additional_receiving_data.append(_invoice_evidence_shape(
            assignment, step_id, receiving_fields, receiving_fields,
            INVOICE_ROLE_REQUIREMENTS["receiving"], "receiving"))
    line_modes = [
        _invoice_line_items(data) is not None
        for data in (invoice_data, po_data, receiving_data)
    ]
    line_modes.extend(
        _invoice_line_items(data) is not None
        for data in additional_receiving_data)
    if any(line_modes) and not all(line_modes):
        raise WorkRequestCompileError(
            "invoice, purchase order and receiving evidence must all use "
            "line_items records or all use scalar records")
    if additional_receipt_steps and not all(line_modes):
        raise WorkRequestCompileError(
            "split deliveries require invoice, purchase order and all "
            "receiving evidence to use line_items records")
    if len({
            invoice_step_id, purchase_order_step_id,
            receiving_step_id}) != 3:
        raise WorkRequestCompileError(
            "invoice, purchase order and receiving must be bound to distinct "
            "evidence steps")
    if additional_receipt_steps and {
            invoice_step_id, purchase_order_step_id,
            receiving_step_id}.intersection(additional_receipt_steps):
        raise WorkRequestCompileError(
            "additional receiving steps must not reuse the invoice, purchase "
            "order or primary receiving step")
    if (any(line_modes) or additional_receipt_steps) and (
            request.bill_action):
        raise WorkRequestCompileError(
            "bill creation is not supported for line_items invoices; "
            "review the reconciled evidence only")
    required_identity = _invoice_requirement_identity(assignment)
    if required_identity:
        expected_invoice = str(
            required_identity.get("invoice_id") or "").strip()
        expected_po = str(
            required_identity.get("po_id") or "").strip()
        actual_invoice = str(
            invoice_data.get(invoice_fields["invoice_id"]) or "").strip()
        actual_invoice_po = str(
            invoice_data.get(invoice_fields["po_id"]) or "").strip()
        actual_po = str(po_data.get(po_fields["po_id"]) or "").strip()
        actual_receiving_po = str(
            receiving_data.get(receiving_fields["po_id"]) or "").strip()
        if expected_invoice and actual_invoice != expected_invoice:
            raise WorkRequestCompileError(
                f"selected invoice {actual_invoice!r} does not match the "
                f"required invoice identity {expected_invoice!r}")
        if expected_po and (
                actual_invoice_po != expected_po
                or actual_po != expected_po
                or actual_receiving_po != expected_po):
            raise WorkRequestCompileError(
                "the selected invoice, purchase order and receiving evidence "
                f"must all belong to purchase order {expected_po!r}")
    po_identity = str(po_data.get(po_fields["po_id"]) or "").strip()
    for label, data, fields in (
            ("invoice", invoice_data, invoice_fields),
            ("receiving", receiving_data, receiving_fields)):
        identity = str(data.get(fields["po_id"]) or "").strip()
        if po_identity and identity and identity != po_identity:
            raise WorkRequestCompileError(
                f"{label} belongs to purchase order {identity!r}, not the "
                f"accepted purchase order {po_identity!r}")
    if additional_receipt_steps:
        canonical_po_identity = po_identity or str(
            receiving_data.get(receiving_fields["po_id"]) or "").strip()
        if not canonical_po_identity:
            raise WorkRequestCompileError(
                "split deliveries require receiving evidence with a purchase "
                "order identity")
        primary_receiving_po = str(
            receiving_data.get(receiving_fields["po_id"]) or "").strip()
        if primary_receiving_po != canonical_po_identity:
            raise WorkRequestCompileError(
                "primary receiving evidence must belong to purchase order "
                f"{canonical_po_identity!r}")
        for step_id, data in zip(
                additional_receipt_steps, additional_receiving_data):
            identity = str(
                data.get(receiving_fields["po_id"]) or "").strip()
            if identity != canonical_po_identity:
                raise WorkRequestCompileError(
                    f"additional receiving step {step_id!r} belongs to "
                    f"purchase order {identity!r}, not the accepted purchase "
                    f"order {canonical_po_identity!r}")
    if request.bill_action:
        from core.action_registry import action_registry
        from core.assignment_planner import _registered_action_effect
        action = action_registry.get_action(request.bill_action)
        if action is None:
            raise WorkRequestCompileError(
                f"bill action {request.bill_action!r} is not registered")
        if _registered_action_effect(action) != "external":
            raise WorkRequestCompileError(
                f"bill action {request.bill_action!r} is not an external "
                "mutation capability")
        if "outbound" not in set(
                assignment.get("authorized_actions") or []):
            raise WorkRequestCompileError(
                "bill creation requires outbound authority")
    reconcile_id = _unique_id(assignment, "invoice-reconcile")
    patch = _base_patch(assignment, request, context)
    observation = {
        "kind": "resolved_invoice_evidence",
        "invoice_step_id": invoice_step_id,
        "purchase_order_step_id": purchase_order_step_id,
        "receiving_step_id": receiving_step_id,
    }
    if additional_receipt_steps:
        observation["additional_receipt_steps"] = list(
            additional_receipt_steps)
    patch["observations"].append(observation)
    patch["add_steps"] = [{
        "step_id": reconcile_id,
        "title": "Reconcile invoice against purchase and receiving evidence",
        "operation_type": "calculate",
        "adapter": "invoice.reconcile",
        "depends_on": list(dict.fromkeys([
            invoice_step_id, purchase_order_step_id, receiving_step_id,
            *additional_receipt_steps,
            *([request.vendor_step_id] if request.vendor_step_id else []),
            *([request.coa_step_id] if request.coa_step_id else []),
            *([request.period_step_id] if request.period_step_id else []),
        ])),
        "inputs": {
            "invoice": f"${{{invoice_step_id}.data}}",
            "purchase_order": f"${{{purchase_order_step_id}.data}}",
            "receiving": f"${{{receiving_step_id}.data}}",
            "invoice_fields": dict(request.invoice_fields) or {
                "po_id": "po_id", "invoice_id": "invoice_id",
                "quantity": "quantity", "unit_price": "unit_price",
                "freight": "freight", "currency": "currency",
                "version": "version", "resource_id": "resource_id",
            },
            "purchase_order_fields": (
                dict(request.purchase_order_fields) or {
                    "po_id": "po_id", "vendor_id": "vendor_id"}),
            "receiving_fields": (
                dict(request.receiving_fields) or {
                    "po_id": "po_id",
                    "received_quantity": "received_quantity",
                    "version": "version"}),
            "currency": request.currency or "",
            **({
                "additional_receiving": [
                    f"${{{step_id}.data}}"
                    for step_id in additional_receipt_steps],
            } if additional_receipt_steps else {}),
        },
        "effect": "local",
        "requires": [
            {"kind": "receipt", "step_id": step_id, "require": "verified"}
            for step_id in (
                invoice_step_id, purchase_order_step_id, receiving_step_id,
                *additional_receipt_steps)
        ],
        "required": True,
    }]
    if request.bill_action:
        bill_id = _unique_id(assignment, "create-bill")
        patch["add_steps"].append({
            "step_id": bill_id,
            "title": "Create the supported reviewed bill",
            "operation_type": "outbound",
            "adapter": "action.registry",
            "depends_on": [reconcile_id],
            "inputs": {
                "action": request.bill_action,
                "arguments": f"${{{reconcile_id}.data.bill}}",
            },
            "effect": "external",
            "requires": [{
                "kind": "receipt", "step_id": reconcile_id,
                "require": "verified"}],
            "approval_required": True,
            "approval_purpose": (
                "Create one bill after reconciliation to accepted purchase "
                "and receiving evidence"),
            "required": True,
        })
    return patch


def _await_key(value: Any) -> str:
    return " ".join(
        str(value or "").lower().replace("_", " ").split())


def _await_correlation(
    assignment: Mapping[str, Any], request: AwaitEvidenceRequest,
    expected_from: str,
) -> str:
    """Server-derived durable identity; the model never authors it."""
    provenance = assignment.get("provenance") or {}
    run_id = str(
        provenance.get("run_id") or assignment.get("assignment_id") or "")
    payload = {
        "run_id": run_id,
        "fact": _await_key(request.fact),
        "subject": _await_key(request.subject),
        "expected_from": _await_key(expected_from),
    }
    digest = hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:20]
    return f"await-{digest}"


def _await_patch(
    request: AwaitEvidenceRequest,
    assignment: Mapping[str, Any],
    context: Mapping[str, Any],
) -> Dict[str, Any]:
    if not _await_key(request.fact):
        raise WorkRequestCompileError("await_evidence requires a material fact")
    if not _await_key(request.subject):
        raise WorkRequestCompileError("await_evidence requires a subject")
    # Bind the subject to the job's own accepted identities when the blocked
    # capability exposes them. A model cannot invent a PO/invoice/item id for
    # a wait; when no identity is known yet, the human-readable subject is
    # still bounded by the declared blocked work.
    from core.employee_proposal import operation_capabilities

    blocked = [
        item for item in operation_capabilities(dict(assignment))
        if str(item.get("status") or "") in ("missing", "ambiguous")
    ]
    dependent_operation = str(request.blocks_operation or "")
    if not dependent_operation and len(blocked) == 1:
        # One supported blocked capability is unambiguous: bind its result
        # requirement in server code instead of treating the human label as
        # executable proof.
        dependent_operation = str(blocked[0].get("operation") or "")
    if not dependent_operation and len(blocked) > 1:
        raise WorkRequestCompileError(
            "await_evidence must name blocks_operation when more than one "
            "dependent capability is blocked")
    if dependent_operation:
        profile = result_profile(dependent_operation)
        if profile is None:
            raise WorkRequestCompileError(
                "await_evidence names an unsupported dependent operation")
        if blocked and not any(
                str(item.get("operation") or "") == dependent_operation
                for item in blocked):
            raise WorkRequestCompileError(
                "await_evidence dependent operation is not a blocked "
                "capability of this job")
    known_identities: Dict[str, Any] = {}
    for item in blocked:
        if item.get("operation") == dependent_operation:
            known_identities.update(item.get("known_identities") or {})
    subject_identity = bind_subject_identity(
        dependent_operation, known_identities, subject=request.subject)

    if dependent_operation == "invoice_reconciliation":
        qualified_receiving = re.fullmatch(
            r"receiving(?: quantity)?\s+for\s+(?:purchase order\s+)?(.+)",
            request.fact.strip(), re.IGNORECASE)
        if qualified_receiving:
            order = subject_identity.get("po_id")
            if (not order or qualified_receiving.group(1) != order
                    or request.subject not in {order, f"purchase order {order}"}):
                raise WorkRequestCompileError(
                    "receiving quantity must refer to the verified purchase order")
            # Put the exact PO in the subject and the canonical fact in the
            # durable wait, including its answer type and replay identity.
            request = request.model_copy(update={"fact": "receiving quantity"})

    expected_from = _await_key(request.expected_from)
    if not expected_from:
        raise WorkRequestCompileError(
            "await_evidence requires the authorized source or channel that "
            "is expected to answer")
    if expected_from in {
            "authorized source", "authorized", "any source", "source",
            "unknown", "external", "external source", "someone"}:
        role = next((
            str(role).strip()
            for item in blocked
            for role in (item.get("missing") or [])
            if str(role).strip()), "")
        if not role:
            raise WorkRequestCompileError(
                "await_evidence must name the specific authorized source or "
                "channel expected to answer (for example warehouse receiving), "
                "not a generic placeholder")
        # Ground the human label in the declared missing role instead of a
        # generic placeholder; the model still chose the fact/subject.
        expected_from = f"authorized {_await_key(role)} source"
    if (
        dependent_operation == "invoice_reconciliation"
        and request.fact.strip().casefold() in {"receiving", "receiving quantity"}
        and re.search(
            r"\bafter (?:the )?warehouse confirmation\b"
            r"|\bwait for (?:the )?warehouse to confirm\b",
            str(assignment.get("objective") or ""), re.IGNORECASE,
        )
    ):
        # The objective's explicit receiving party is a scope constraint.
        # It does not grant authority or select a mailbox connection.
        expected_from = "warehouse"
    if not _await_key(request.blocks):
        raise WorkRequestCompileError(
            "await_evidence must explain which dependent work it blocks")
    known_subjects = set()
    for item in blocked:
        for value in (item.get("known_identities") or {}).values():
            normalized = _await_key(value)
            if normalized:
                known_subjects.add(normalized)
    subject_tokens = set(_await_key(request.subject).split())
    if known_subjects and not any(
            set(known.split()).issubset(subject_tokens)
            for known in known_subjects):
        raise WorkRequestCompileError(
            "await_evidence subject does not match an accepted identity for "
            f"the blocked work: {sorted(known_subjects)[:6]}")
    if blocked:
        blocked_tokens = set()
        for item in blocked:
            blocked_tokens.update(_await_key(
                item.get("label") or item.get("operation")).split())
        blocks_tokens = set(_await_key(request.blocks).split())
        if blocked_tokens and not (blocked_tokens & blocks_tokens):
            raise WorkRequestCompileError(
                "await_evidence blocks must name the dependent work it "
                f"blocks: {sorted(blocked_tokens)[:6]}")
    wanted = (
        _await_key(request.fact), _await_key(request.subject))
    for step in assignment.get("steps") or []:
        if str(step.get("adapter") or "") != "assignment.wait":
            continue
        inputs = step.get("inputs") or {}
        if str(step.get("status") or "") in ("pending", "waiting"):
            raise WorkRequestCompileError(
                "one external fact is already awaited; resolve that durable "
                "wait or continue independent work instead of creating a "
                "second wait")
        existing = (
            _await_key(inputs.get("fact")), _await_key(inputs.get("subject")))
        if existing == wanted and str(step.get("status") or "") == "applied":
            raise WorkRequestCompileError(
                "an equivalent external fact was already awaited for this "
                "subject; renew it only with a new material change")
    expected_answer_type = business_wait_answer_type(
        dependent_operation, request.fact, request.expected_answer_type)
    correlation = _await_correlation(assignment, request, expected_from)
    step_id = _unique_id(assignment, "await")
    patch = _base_patch(assignment, request, context)
    patch["observations"].append({
        "kind": "await_evidence",
        "fact": request.fact,
        "subject": request.subject,
        "expected_from": expected_from,
        "expected_answer_type": expected_answer_type,
        "correlation_id": correlation,
    })
    patch["add_steps"] = [{
        "step_id": step_id,
        "title": f"Wait for {request.fact} for {request.subject}"[:200],
        "operation_type": "retrieve",
        "adapter": "assignment.wait",
        "depends_on": [],
        "inputs": {
            "correlation_id": correlation,
            "party": expected_from,
            "detail": f"{request.fact} for {request.subject}"[:300],
            "fact": request.fact,
            "subject": request.subject,
            "expected_answer_type": expected_answer_type,
            "blocks": request.blocks,
            "deadline": request.deadline or "",
            "validity": request.validity or "",
        },
        "effect": "read_only",
        "requires": [],
        "required": True,
    }]
    if dependent_operation:
        profile = result_profile(dependent_operation)
        requirement_id = requirement_id_for(
            operation=dependent_operation,
            subject=request.subject,
            correlation_id=correlation)
        requirement = normalize_business_requirement({
            "requirement_id": requirement_id,
            "operation": dependent_operation,
            "label": request.blocks,
            "subject": request.subject,
            "subject_identity": subject_identity,
            "fact": request.fact,
            "correlation_id": correlation,
            "receipt_adapter": profile["adapter"],
        })
        patch["add_business_requirements"] = [requirement]
        patch["add_criteria"] = [{
            "criterion_id": f"business_result:{requirement_id}",
            "kind": "business_result",
            "required": True,
            "verifier": "business_result",
            "requirement_id": requirement_id,
            "scope": {
                "workspace_id": assignment.get("workspace_id"),
                "tenant_id": assignment.get("tenant_id"),
                "operation": dependent_operation,
            },
        }]
        patch["observations"][-1]["blocks_operation"] = dependent_operation
        patch["add_steps"][0]["inputs"]["blocks_operation"] = (
            dependent_operation)
    return patch


def compile_work_request_patch(
    request: Any,
    assignment: Mapping[str, Any],
    *,
    context: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Compile one typed request into a plan patch.

    Raises ``WorkRequestCompileError`` for an invalid request/reference or a
    source that does not carry the required proof.
    """
    context = dict(context or {})
    if isinstance(request, QuoteCalculationRequest):
        patch = _quote_patch(request, assignment, context)
    elif isinstance(request, ReviewedQuantityCalculationRequest):
        patch = _reviewed_quantity_patch(request, assignment, context)
    elif isinstance(request, GroundedTextDocumentRequest):
        patch = _text_document_patch(request, assignment, context)
        return patch
    elif isinstance(request, InvoiceReconciliationRequest):
        patch = _invoice_patch(request, assignment, context)
    elif isinstance(request, AwaitEvidenceRequest):
        patch = _await_patch(request, assignment, context)
    else:
        try:
            if isinstance(request, Mapping):
                operation = str(request.get("operation") or "")
                if operation == "quote_calculation":
                    patch = _quote_patch(
                        QuoteCalculationRequest.model_validate(dict(request)),
                        assignment, context)
                elif operation in ("text_document", "grounded_text_document"):
                    patch = _text_document_patch(
                        GroundedTextDocumentRequest.model_validate(
                            dict(request)),
                        assignment, context)
                    return patch
                elif operation == "reviewed_quantity_calculation":
                    patch = _reviewed_quantity_patch(
                        ReviewedQuantityCalculationRequest.model_validate(
                            dict(request)), assignment, context)
                elif operation == "invoice_reconciliation":
                    patch = _invoice_patch(
                        InvoiceReconciliationRequest.model_validate(
                            dict(request)), assignment, context)
                elif operation == "await_evidence":
                    patch = _await_patch(
                        AwaitEvidenceRequest.model_validate(
                            dict(request)), assignment, context)
                else:
                    raise WorkRequestCompileError(
                        "unsupported work request operation; expected "
                        "quote_calculation, invoice_reconciliation, "
                        "reviewed_quantity_calculation, await_evidence or "
                        "text_document")
            else:
                raise WorkRequestCompileError(
                    "unsupported work request operation; expected "
                    "quote_calculation, invoice_reconciliation, "
                    "reviewed_quantity_calculation, await_evidence or "
                    "text_document")
        except ValidationError as exc:
            raise WorkRequestCompileError(
                f"invalid work request: {exc}") from exc
    # The requested output renders only after the typed calculation or
    # reconciliation it belongs to has produced a verified receipt. A reviewed
    # quantity calculation (formula.calculate) has no primary calculation
    # step, so its artifact is suppressed.
    calculation_step, calculation_adapter = _primary_calculation_step(patch)
    requested = _requested_artifact_step(
        assignment, calculation_step, calculation_adapter, context=context)
    if requested:
        patch["add_steps"].append(requested)
        reply_draft = _requested_reply_draft_step(
            assignment, calculation_step, calculation_adapter, requested)
        if reply_draft:
            patch["add_steps"].append(reply_draft)
    return patch
