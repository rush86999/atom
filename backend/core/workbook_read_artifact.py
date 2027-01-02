"""Structured workbook read artifacts and target coverage.

COVERAGE VOCABULARY (shared with ``core.hybrid_search.documents_hybrid``)
--------------------------------------------------------------------------
A source that could not be READ and a source that was read and did not contain
the item produce the same empty evidence list. Downstream that collapsed into
one answer — "no matching row in the indexed content searched" — which is an
absence claim about bytes nobody managed to read. Every scan therefore reports
its per-source read legs under ``coverage.read_legs`` with a status and a
non-leaking error CATEGORY, a source-level ``read_status``
(success | partial | failed), and ``absence_claimable``. Absence may only be
claimed when ``absence_claimable`` is true; a target with no evidence from a
source that failed to read is reported ``unavailable``, never ``absent``.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import operator
import os
import re
import zipfile
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from itertools import chain
from typing import Any, Dict, List, Optional, Sequence

from core.hybrid_search.documents_hybrid import error_category

logger = logging.getLogger(__name__)

# Per-source read-leg status (mirrors documents_hybrid LEG_*).
READ_LEG_OK = "ok"
READ_LEG_FAILED = "failed"
# Source-level read status (mirrors documents_hybrid STATUS_*).
READ_STATUS_SUCCESS = "success"
READ_STATUS_PARTIAL = "partial"
READ_STATUS_FAILED = "failed"
# Per-target status for "we looked and the source would not open".
TARGET_UNAVAILABLE = "unavailable"

_TARGET_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Za-z]{1,10}-[0-9](?![A-Za-z0-9])|"
    r"[A-Za-z]{1,10}(?:-[A-Za-z0-9]+)*[0-9][A-Za-z0-9-]*|"
    # COMMA-GROUPED NUMBERS ARE ONE TOKEN (2026-12-10): list this
    # alternative BEFORE the bare-numeric run so '56,100' is consumed
    # whole instead of yielding '56'/'100' subgroups. The same
    # value-position guard used for every other match rejects grouped
    # amounts and cents tails, and the single left-to-right scan
    # preserves input order.
    r"\b[0-9]{1,3}(?:,[0-9]{3})+\b|"
    r"[0-9]{2,6})(?![A-Za-z0-9])"
)
_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")
# Value-column vocabulary — GENERIC across domains: headers that carry a
# measurable figure. Price lookup is one use case; any requested field
# whose word appears in a header is selected too (see
# extract_attributes — the request's own words drive column selection).
_VALUE_HEADER_RE = re.compile(
    r"price|cost|amount|rate|value|msrp|list|wholesale|currency",
    re.IGNORECASE,
)
# Kept as an alias during transition; behavior identical.
_PRICE_HEADER_RE = _VALUE_HEADER_RE

_ATTRIBUTE_STOPWORDS = {
    "the", "and", "for", "with", "from", "this", "that", "these",
    "those", "find", "search", "check", "look", "what", "which", "where",
    "how", "much", "many", "does", "are", "is", "was", "were", "have",
    "has", "please", "file", "files", "sheet", "sheets", "workbook",
    "spreadsheet", "excel", "table", "row", "rows", "column", "columns",
    "prices", "price", "values", "value", "data", "list", "all", "any",
    "each", "per", "into", "about", "give", "show", "tell", "get",
    "xlsx", "xls", "csv", "tsv", "pdf", "docx", "doc",
}

_FIELD_ALIASES: Dict[str, Sequence[str]] = {
    "price": (
        "price", "cost", "amount", "value", "msrp", "list", "wholesale",
        "dealer price", "dealer cost", "factory price", "retail",
        "unit cost", "unit price", "selling price", "quote",
    ),
    "quantity": (
        "quantity", "qty", "stock", "on hand", "available", "units", "count",
        "quantity on hand", "available quantity",
    ),
    "weight": ("weight", "mass", "gross weight", "net weight"),
    "lead_time": (
        "lead time", "delivery time", "lead-time", "delivery", "duration",
    ),
    "date": ("date", "effective date", "start date", "end date"),
    "certification_date": (
        "certification date", "certification expiry", "certification expiration",
        "certification valid through", "certification valid until",
    ),
    "expiration_date": (
        "expiration date", "expiry date", "expires", "expire", "expiration",
        "valid through", "valid until", "expiry",
    ),
    "required_version": (
        "required version", "minimum version", "min version", "version requirement",
        "version requirements", "software version requirement",
        "software version requirements", "supported version",
        "required software version",
    ),
    "version": (
        "software version", "application version", "version", "release",
        "revision", "build",
    ),
    "organization": (
        "organization", "company", "manufacturer", "supplier", "vendor",
        "owner", "issuer", "brand", "make",
    ),
    "employee": ("employee", "staff", "worker", "person", "team member"),
    "category": ("category", "type", "class", "classification"),
    "location": ("location", "region", "site", "facility", "branch"),
    "status": ("status", "state", "condition"),
    "warranty": ("warranty", "warranty terms", "guarantee"),
    "material": ("material", "materials"),
    "payment_terms": (
        "payment terms", "payment term", "terms", "payment conditions",
    ),
    # RECORD-REVIEW FIELDS (2026-10-26 bounded repair): a review against a
    # policy needs the record's own decision fields, not only price/status.
    # These are generic business-record columns; the request's own words
    # establish which ones the review requires.
    "currency": (
        "currency", "currency code", "iso currency", "currency iso",
    ),
    "approval_1": (
        "approval 1", "first approval", "approval one", "approver 1",
    ),
    "approval_2": (
        "approval 2", "second approval", "approval two", "approver 2",
    ),
    "manager_exception": (
        "manager exception", "exception details", "exception detail",
        "exception approval", "manager approval",
    ),
    "notes": ("notes", "comments", "remarks"),
    "order_id": ("order id", "order number", "order no"),
}
_UNIT_TOKENS = {
    "kg", "g", "mg", "lb", "lbs", "oz", "cm", "mm", "m", "in", "ft",
    "day", "days", "week", "weeks", "hour", "hours", "minute", "minutes",
    "month", "months", "year", "years", "percent", "pct", "each", "unit",
    "units", "piece", "pieces", "item", "items", "usd", "cad", "eur", "gbp",
    "aud", "nzd", "jpy", "inr", "mxn", "brl", "zar",
}
def _normalize_field_text(value: Any) -> str:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(value or ""))
    text = re.sub(r"[^A-Za-z0-9]+", " ", text).lower()
    text = re.sub(r"\b([a-z])\s+(?=[a-z]\b)", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


_FIELD_ALIAS_ORDER = sorted(
    _FIELD_ALIASES,
    key=lambda key: max(
        (len(_normalize_field_text(alias)) for alias in _FIELD_ALIASES[key]),
        default=0,
    ),
    reverse=True,
)
_FIELD_REQUEST_GROUPS = {
    "price", "quantity", "weight", "lead_time", "date",
    "certification_date", "expiration_date", "required_version", "version",
    "category", "location", "status",
    # 2026-10-09 (owner correction): nonpricing asks derive their fields
    # through this general contract mechanism — leaving them empty would
    # preserve domain dependence. These groups are domain-general
    # business fields, not pricing-specific vocabulary.
    "warranty", "material",
    "currency", "approval_1", "approval_2", "manager_exception",
    "notes", "order_id",
}



def _field_base_and_unit(header: Any) -> tuple[str, Optional[str]]:
    text = str(header or "").strip()
    unit_match = re.search(r"\(([^()]*)\)", text)
    unit = None
    if unit_match:
        candidate = _normalize_field_text(unit_match.group(1))
        if candidate in _UNIT_TOKENS or re.fullmatch(
            r"[a-z]{3,5}\s*/\s*[a-z0-9]+", candidate
        ):
            unit = unit_match.group(1).strip()
            text = re.sub(r"\s*\([^()]*\)", "", text)
    normalized = _normalize_field_text(text)
    tokens = normalized.split()
    while tokens and tokens[-1] in _UNIT_TOKENS:
        unit = unit or tokens.pop()
        normalized = " ".join(tokens)
    return normalized, unit


def _field_aliases(field: Any) -> tuple[str, ...]:
    normalized = _normalize_field_text(field)
    for canonical, aliases in _FIELD_ALIASES.items():
        normalized_aliases = tuple(
            _normalize_field_text(alias) for alias in (canonical, *aliases)
        )
        if normalized in normalized_aliases:
            return (canonical, *normalized_aliases)
    return (normalized,) if normalized else ()


def _canonical_field_name(field: Any) -> str:
    aliases = _field_aliases(field)
    for alias in _FIELD_ALIAS_ORDER:
        if alias in aliases:
            return alias
    return aliases[0] if aliases else _normalize_field_text(field)


def _field_phrase_matches(header: Any, field: Any) -> bool:
    base, _unit = _field_base_and_unit(header)
    aliases = _field_aliases(field)
    if not base:
        return False
    for alias in aliases:
        alias = _normalize_field_text(alias)
        if not alias:
            continue
        if base == alias or base.startswith(alias + " "):
            return True
        if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", base):
            return True
    return False


def extract_field_requests(texts: Sequence[str]) -> List[str]:
    values: List[str] = []
    seen = set()
    for text in texts or []:
        normalized = _normalize_field_text(text)
        if not normalized:
            continue
        for canonical in _FIELD_ALIAS_ORDER:
            aliases = _field_aliases(canonical)
            if any(
                _alias_matches_request(alias, normalized)
                for alias in aliases
                if alias
            ):
                if (
                    canonical in _FIELD_REQUEST_GROUPS
                    and canonical not in seen
                ):
                    seen.add(canonical)
                    values.append(canonical)
    return [
        value for value in values
        if not any(
            value != other
            and _field_phrase_matches(other, value)
            for other in values
        )
    ]


#: Words that qualify a field label without being the field itself. A
#: preceding word is kept ONLY when it is one of these; otherwise the label
#: is the alias alone. This avoids sentence words ("policy cite order id")
#: leaking into a contract while preserving "Ask Amount" / "Unit Price".
_FIELD_LABEL_QUALIFIERS = frozenset({
    "ask", "requested", "request", "unit", "list", "quoted", "quote",
    "selling", "dealer", "factory", "retail", "wholesale", "gross", "net",
    "first", "second", "manager", "approval", "minimum", "maximum",
    "invoice", "line", "item", "order", "case", "employee", "customer",
    "supplier", "vendor", "required", "current", "original", "revised",
})


def extract_field_labels(texts: Sequence[str]) -> List[str]:
    """The request's OWN field labels, not canonical aliases.

    ``extract_field_requests`` canonicalises business vocabulary for column
    selection ("Ask Amount" -> "price"). That is correct for a read, but an
    accepted contract must not claim the user asked for a field they did not
    name. This preserves the literal phrase from the request (for example
    "Ask Amount") while still requiring it to match a known field alias.

    Only aliases that participate in field requests are considered, and ONE
    known qualifier is kept so column labels such as "Ask Amount",
    "Requested Amount" and "Unit Price" survive intact.
    """
    labels: List[str] = []
    for text in texts or []:
        original = str(text or "")
        if not original.strip():
            continue
        for canonical in _FIELD_ALIAS_ORDER:
            if canonical not in _FIELD_REQUEST_GROUPS:
                continue
            best: Optional[str] = None
            for alias in _field_aliases(canonical):
                if not alias:
                    continue
                match = re.search(
                    r"(?<![A-Za-z0-9])" + re.escape(alias)
                    + r"(?![A-Za-z0-9])",
                    original,
                    re.IGNORECASE,
                )
                if not match:
                    continue
                prefix = original[max(0, match.start() - 48):match.start()]
                # Only the clause immediately before the alias can qualify
                # it; punctuation ends the label.
                prefix = re.split(
                    r"[.;:,!?()\[\]\n]", prefix)[-1]
                words = re.findall(r"[A-Za-z][A-Za-z0-9_-]*", prefix)
                kept: List[str] = []
                if words and words[-1].casefold() in (
                        _FIELD_LABEL_QUALIFIERS - set(alias.split())):
                    kept = [words[-1]]
                label = " ".join(
                    kept + [original[match.start():match.end()]]).strip()
                label = re.sub(r"\s+", " ", label)
                if label and (best is None or len(label) > len(best)):
                    best = label
            if best:
                labels.append(best)
    out: List[str] = []
    seen = set()
    for label in labels:
        key = label.casefold()
        if not key or key in seen:
            continue
        # A longer label already contains the shorter alias ("Unit Price"
        # over "Price"); keep the specific one only.
        if any(
            label != other
            and re.search(
                r"(?<![a-z0-9])" + re.escape(label.casefold())
                + r"(?![a-z0-9])", other.casefold())
            for other in labels
        ):
            continue
        seen.add(key)
        out.append(label)
    return out[:20]


# Aliases whose +"s" plural is commonly a VERB ("lists the rows",
# "amounts to") rather than the requested field — plural matching
# stays off for these; the singular still matches. Verb forms that
# stay in-domain ("costs", "expires", "quotes") are intentionally
# allowed: they still signal the field being asked about.
_PLURAL_VERB_RISK = frozenset({"list", "amount"})


def _alias_matches_request(alias: str, normalized: str) -> bool:
    """An alias names a requested field when it occurs as a whole word —
    or as its plain +"s" plural (quote asks say "prices", "costs",
    "dates"; the singular-only rule left those contracts empty, which
    the live A-series jobs carried as requested_fields: [] and their
    row reads then bound nothing)."""
    if re.search(
            rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", normalized):
        return True
    if alias in _PLURAL_VERB_RISK or alias.endswith("s"):
        return False
    return bool(re.search(
        rf"(?<![a-z0-9]){re.escape(alias)}s(?![a-z0-9])", normalized))


def _column_descriptors(
    labels: Sequence[Any], *, positions: Optional[Sequence[int]] = None,
) -> List[Dict[str, Any]]:
    descriptors: List[Dict[str, Any]] = []
    for index, label in enumerate(labels):
        position = int(positions[index]) if positions else index
        base, unit = _field_base_and_unit(label)
        if re.search(r"(?:[_ ])\d+$", base):
            base = re.sub(r"(?:[_ ])\d+$", "", base)
        descriptors.append({
            "position": position,
            "label": str(label or "").strip(),
            "base": base,
            "unit": unit,
        })
    counts: Dict[str, int] = {}
    for item in descriptors:
        counts[item["base"]] = counts.get(item["base"], 0) + 1
    for item in descriptors:
        item["duplicate"] = counts.get(item["base"], 0) > 1
    return descriptors


def _select_value_columns(
    descriptors: Sequence[Dict[str, Any]],
    attributes: Sequence[str] = (),
    requested_fields: Sequence[str] = (),
    *,
    include_all: bool = False,
) -> Dict[str, Any]:
    requested = []
    for field in requested_fields or ():
        canonical = _canonical_field_name(field)
        if canonical and canonical not in requested:
            requested.append(canonical)
    inferred = []
    for field in attributes or ():
        canonical = _canonical_field_name(field)
        if canonical in _FIELD_ALIASES and canonical not in inferred:
            inferred.append(canonical)
    if not requested:
        requested = inferred
    raw_terms = [
        _normalize_field_text(field) for field in (attributes or ())
        if _normalize_field_text(field)
        and _canonical_field_name(field) not in _FIELD_ALIASES
    ]
    matches: Dict[str, List[Dict[str, Any]]] = {}
    selected: List[Dict[str, Any]] = []
    for item in descriptors:
        label = item.get("label") or ""
        matched = False
        if requested:
            for field in requested:
                if _field_phrase_matches(label, field):
                    matches.setdefault(field, []).append(item)
                    matched = True
        if include_all:
            # A record review needs the row, not a price-shaped projection.
            # Keep the requested-field matches above so an absent required
            # header still surfaces in unmatched_fields.
            selected.append(item)
        elif requested:
            if matched:
                selected.append(item)
        elif any(
            _stem(term) in _stem(_normalize_field_text(label))
            or _stem(_normalize_field_text(label)) in _stem(term)
            for term in raw_terms
        ):
            selected.append(item)
        elif _VALUE_HEADER_RE.search(str(label)):
            selected.append(item)
    if not requested and not raw_terms and not include_all:
        matches["generic_value"] = [
            item for item in selected
            if _VALUE_HEADER_RE.search(str(item.get("label") or ""))
        ]
    if not selected:
        # A PREFERENCE RANKS, IT NEVER ERASES (2026-09-30 domain
        # generalization): nothing matched the requested fields, the
        # ask's raw terms, or the value-header family — either the
        # domain is not pricing-shaped or the ask named no field. The
        # sheet's own leading columns still carry the row's content
        # (hydration, stock, lead time); "no selection" here previously
        # produced evidence with zero values, which rendered as "no
        # column matching price" on a row that had exactly what was
        # asked about. Bounded to the first few columns; bases stay
        # labeled so the answer always names what it is showing.
        selected = list(descriptors)[:4]
    selected_positions = {id(item) for item in selected}
    selected = [item for item in descriptors if id(item) in selected_positions]
    ambiguous_fields: List[str] = []
    for field, candidates in matches.items():
        if len(candidates) < 2:
            continue
        bases = {_normalize_field_text(item.get("base")) for item in candidates}
        units = {item.get("unit") for item in candidates}
        if len(bases) == 1 and len(units) > 1:
            continue
        if field in {"quantity", "date", "version"}:
            continue
        ambiguous_fields.append(field)
    label_groups: Dict[tuple[str, Optional[str]], int] = {}
    for item in selected:
        key = (str(item.get("base") or ""), item.get("unit"))
        label_groups[key] = label_groups.get(key, 0) + 1
    duplicate_labels = [
        base for (base, _unit), count in label_groups.items() if count > 1
    ]
    unmatched = [field for field in requested if not matches.get(field)]
    return {
        "requested_fields": requested,
        "selected": selected,
        "selected_columns": [item.get("label") for item in selected],
        "ambiguous": bool(ambiguous_fields or duplicate_labels),
        "ambiguous_fields": ambiguous_fields,
        "duplicate_labels": duplicate_labels,
        "unmatched_fields": unmatched,
        "matched_fields": {
            field: [item.get("label") for item in candidates]
            for field, candidates in matches.items()
        },
    }


def _header_candidate(
    values: Sequence[Any], *, require_label: bool = False,
) -> bool:
    from core.header_terms import has_header_label

    nonempty = [_cell_text(value) for value in values if _cell_text(value)]
    if len(nonempty) < 2:
        return False
    numeric = sum(
        bool(re.fullmatch(r"[-+]?\d+(?:\.\d+)?", value))
        for value in nonempty
    )
    if numeric > max(1, int(len(nonempty) * 0.4)):
        return False
    if require_label and not has_header_label(nonempty, extended=True):
        return False
    return True


def _infer_header_map(rows: Sequence[Sequence[Any]]) -> tuple[Dict[int, str], List[int]]:
    primary = None
    for index, row in enumerate(rows[:12]):
        if _header_candidate([cell.value for cell in row]):
            primary = index
            break
    if primary is None:
        return {}, []
    header_indices = [primary]
    for index in range(primary + 1, min(len(rows), primary + 4)):
        values = [cell.value for cell in rows[index]]
        if not _header_candidate(values, require_label=True):
            break
        header_indices.append(index)
    labels: Dict[int, List[str]] = {}
    for index in header_indices:
        for cell in rows[index]:
            value = _cell_text(cell.value)
            if value and (cell.column not in labels or value not in labels[cell.column]):
                labels.setdefault(cell.column, []).append(value)
    return {
        column: " ".join(values)
        for column, values in labels.items()
    }, [index + 1 for index in header_indices]


def extract_attributes(
    texts: Sequence[str], targets: Sequence[str],
) -> List[str]:
    """Request-supplied attribute words for entity disambiguation and
    field selection: distinctive words from the request, minus the target
    identifiers themselves and minus generic ask vocabulary (2026-09-24
    review: use attributes the request supplies — manufacturer, brand,
    category, version, field names — matched against the source schema;
    never business-specific lists)."""
    target_tokens = set()
    for target in targets or []:
        target_tokens.update(
            re.findall(r"[a-z0-9]+", str(target).lower()))
    out: List[str] = []
    seen = set()
    for text in texts or []:
        for word in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,24}", str(text or "")):
            cleaned = word.strip().lower()
            key = re.sub(r"[^a-z0-9]+", "", cleaned)
            if (
                len(key) >= 4
                and key not in seen
                and cleaned not in _ATTRIBUTE_STOPWORDS
                and not any(t in key.split() or key in t for t in (
                    target_tokens or set()))
            ):
                seen.add(key)
                out.append(cleaned)
    return out[:16]
_TARGET_EVIDENCE_CAP = 128
#: Extraction contract version. Bumped when target-construction rules
#: change semantics (2026-09-24: v2 — monetary amounts, cents tails, and
#: delivery durations excluded positionally; name targets merged
#: identity-like; filename words never entities; 2026-12-10: v4 —
#: comma-grouped numbers are one token in the single ordered target scan,
#: never price fragments or subgroup duplicates; 2027-01-02: v5 — a
#: leading prose quantity/article is not folded into a mined name target,
#: while explicit/quoted identifiers and multiword names stay intact;
#: 2027-01-02: v6 — explicit cell-read turns do not mine A1 addresses or
#: row references as item codes).
#: Persisted target lists stamped with an older version are RE-DERIVED,
#: not replayed.
TARGET_EXTRACTION_VERSION = 6
_CURRENCY_RE = re.compile(
    r"\b(?:CAD|USD|EUR|GBP|AUD|NZD|JPY|CHF|INR|MXN|BRL|ZAR)\b|"
    r"\[[$€£¥₹₩₽₺-][^\]]*\]",
    re.IGNORECASE,
)


def _canonical(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]+", "", str(value or "").upper())


def _is_year(value: str) -> bool:
    return bool(_YEAR_RE.fullmatch(str(value or "").strip()))


# VALUE CONTEXT: a numeric run that is part of a monetary amount or a
# duration is a VALUE, not an identity. Positional guards — never a
# blanket number filter (numeric identifiers like 381 stay valid).
_MONEY_BEFORE_RE = re.compile(
    r"[$€£¥₹₩₽₺]\s*$|\b(?:USD|CAD|EUR|GBP|INR|AUD)\s*$"
    r"|[$€£¥₹₩₽₺]\s*[\d,]*\s*$")  # symbol + leading digits/commas of the same amount
_DECIMAL_BEFORE_RE = re.compile(r"\d\s*[.,]\s*$")  # "2,902." then "00" = cents
_CENTS_AFTER_RE = re.compile(r"^\s*[.,]\s*\d{2}\b")
_DURATION_AFTER_RE = re.compile(
    r"^\s*(?:[–—-]\s*\d+\s*)?(?:weeks?|days?|months?|hrs?|hours?)\b",
    re.IGNORECASE,
)
# A COMPLETED monetary amount immediately before (whitespace-separated):
# '... $1,777.00 609' — the bare 609 is a value continuation (qty,
# another amount fragment), not an identifier. 'No. 381' differs: an
# IDENTIFIER MARKER precedes it.
_AMOUNT_BEFORE_RE = re.compile(
    r"\d[\d,]*[.,]\d+\s*$|[$€£¥₹₩₽₺]\s*[\d,]+\s*$")
_ID_MARKER_BEFORE_RE = re.compile(
    r"(?:\b(?:no|nr|num|model|item|part|sku|code|id|ref)\.?\s*$)",
    re.IGNORECASE,
)


def _is_value_position(
    text: str, start: int, end: int, match_run: str = "",
) -> bool:
    """Is the numeric run at text[start:end] part of a monetary amount or
    a delivery duration? (2026-09-24 review: 'No. 381 $2,902.00 10-11
    weeks' extracted 902/00/10/11 as identifiers.)"""
    match_run = match_run or text[start:end]
    match_run_is_numeric = match_run.isdigit()
    before = text[max(0, start - 8):start]
    after = text[end:end + 16]
    if _MONEY_BEFORE_RE.search(before):
        return True
    if _CENTS_AFTER_RE.match(after):
        return True
    if (
        _DECIMAL_BEFORE_RE.search(before)
        and match_run_is_numeric
        and len(match_run) <= 2
    ):
        return True  # the cents tail of a decimal amount
    if (
        match_run_is_numeric
        and _AMOUNT_BEFORE_RE.search(before)
        and not _ID_MARKER_BEFORE_RE.search(before)
    ):
        return True  # bare number trailing a completed amount
    if _DURATION_AFTER_RE.match(after):
        return True
    return False


# Leading prose counts/articles are request syntax, not item identity
# ("for one DAKE-TEST-A machinery item" names DAKE-TEST-A). Only lowercase
# prose forms are stripped so a proper name beginning with "One ..." and an
# explicit identifier supplied by the caller or quoted by the user survive.
_INCIDENTAL_QUANTITY_WORDS = frozenset({
    "a", "an", "zero", "one", "two", "three", "four", "five", "six",
    "seven", "eight", "nine", "ten", "eleven", "twelve", "single",
    "couple", "pair", "dozen", "several", "some", "any", "each",
    "every", "another", "multiple", "few", "both",
})


def _strip_leading_quantity(text: str) -> str:
    """Drop an incidental leading quantity/article from a mined phrase.

    A phrase that is ONLY an identifier ("381", "one") is not erased: at
    least one token must remain. Bare 1-2 digit counts are quantities;
    3+ digit bare codes stay identifiers (the same rule as ``add`` below).
    """
    words = str(text or "").split()
    while len(words) > 1:
        head = words[0]
        if (
            head in _INCIDENTAL_QUANTITY_WORDS
            or (head.isdigit() and len(head) < 3)
        ):
            words.pop(0)
            continue
        break
    return " ".join(words)


# EXPLICIT CELL-READ INTENT (2027-01-02): an ask that names cells, a cell's
# value, or a formula in a cell is reading addresses, not products. The cue
# must locally govern the A1 token (shared helper in table_selection):
# "Quote one H202" and "value of SKU AD16" keep their code.
def _has_explicit_cell_read_intent(text: Any) -> bool:
    from core.table_selection import has_explicit_cell_read

    return has_explicit_cell_read(text)


def _strip_explicit_cell_references(text: str) -> str:
    """Blank governed A1 addresses and row refs for explicit cell reads."""
    from core.table_selection import strip_explicit_cell_references

    return strip_explicit_cell_references(text)


def extract_targets(
    query: str = "", context_texts: Optional[Sequence[str]] = None,
    explicit: Optional[Sequence[str]] = None,
) -> List[str]:
    """Extract likely item/model identifiers without treating years,
    monetary amounts, or delivery durations as targets."""
    values: List[str] = []
    seen: set[str] = set()

    def add(value: Any, *, explicit_single_letter: bool = False) -> None:
        text = str(value or "").strip()
        if not text or _is_year(text):
            return
        # BARE 1-2 DIGIT NUMERICS ARE NEVER ITEM CODES (2026-10-01
        # three-domain confirmation): '10'/'12' ride from 'packs of 10',
        # 'cartons of 12', '(10-11 wks)' — every lane's own shape rule
        # drops them downstream; dropping at the source fixes every
        # caller at once. 3+ digit bare codes ('381', '6603') still ride.
        if text.isdigit() and len(text) < 3:
            return
        canonical = _canonical(text)
        if (
            len(canonical) < 2
            and not (
                explicit_single_letter and re.fullmatch(r"[A-Za-z]", text)
            )
        ) or canonical in seen:
            return
        seen.add(canonical)
        values.append(text)

    for value in explicit or []:
        add(value, explicit_single_letter=True)
    if values:
        return values[:64]
    # TITLE+DESIGNATOR SPANS ARE NOT ENTITIES (2026-10-01
    # fresh-domain finding): 'Lab Consumables Register 2026 file is the
    # canonical register…' — the cap-phrase lane mined the FILE TITLE as
    # the only item (the incident domain's title words were all in
    # _CAP_STOP; a new domain's are not). A capitalized run (with an
    # optional year or season/version token like Q3/FY26) directly
    # before a generic document designator names the SOURCE, never a row
    # item — same rule the extension-ful blanking already applies.
    _FILE_DESIGNATOR_SPAN_RE = re.compile(
        r"\b(?:[A-Z0-9][A-Za-z0-9_()\'\-]*"
        r"(?:\s+[A-Z0-9][A-Za-z0-9_()\'\-]*){0,7})"
        r"(?:\s+(?:[A-Z]{1,3}\d{1,4}|\d{2,4}))?"
        r"\s+(?:excel\s+)?"
        r"(?:files?|workbooks?|spreadsheets?|documents?|docs?)\b")

    for text in [query or "", *(context_texts or [])]:
        raw = _FILE_DESIGNATOR_SPAN_RE.sub(" ", str(text or ""))
        if _has_explicit_cell_read_intent(text):
            raw = _strip_explicit_cell_references(raw)
        # SINGLE ORDERED SCAN (2026-12-10): comma-grouped numbers are an
        # alternative in _TARGET_RE, so each is consumed once in input
        # order and checked by the same value-position guard. Enumeration
        # separators ("381, U-22") still have no digit after the comma.
        for match in _TARGET_RE.finditer(raw):
            if _is_value_position(
                    raw, match.start(), match.end(), match.group(0)):
                continue
            add(match.group(0))
    # ALWAYS run name extraction. Name-lane output is IDENTITY-SHAPED or
    # it does not ride — unconditionally, not only when numeric targets
    # already exist (live 2026-10-01: '…xlsx is the official price list
    # updated…' had no numeric targets, so the conditional merge let the
    # adjective 'official' ride as the ONLY item and the workbook read
    # answered 'official — no match' while losing the whole machinery
    # list). Same rule every other entity lane already applies: a digit
    # (model code), a hyphen (U-22), or a capitalized word (brand/product
    # name); lowercase prose fragments are never identifiers.
    _named: List[tuple[str, bool]] = []
    _quoted: List[str] = []

    def _span_inside(spans: Sequence[tuple[int, int]], start: int, end: int) -> bool:
        return any(s <= start and end <= e for s, e in spans)

    if True:
        # Clause patterns are scanned independently: the imperative Quote
        # capture must not consume an existing for/of clause and hide the
        # item it names ("Quote a price for PEXTO" -> PEXTO).
        named_patterns = (
            re.compile(
                r"\b(?:for|of|does|do|is|are)\s+"
                r"([A-Za-z][A-Za-z0-9_-]*(?:\s+[A-Za-z][A-Za-z0-9_-]*){0,3})"
            ),
            re.compile(
                r"(?:^|(?<=[.!?\n])\s*)(?:[Pp]lease\s+)?[Qq]uote\s+"
                r"([A-Za-z][A-Za-z0-9_-]*(?:\s+[A-Za-z][A-Za-z0-9_-]*){0,3})"
            ),
        )
        quoted_target = re.compile(r"[\"']([^\"']{2,80})[\"']")
        ignored_words = {
            "the", "require", "required", "in", "from", "of",
            "for", "version", "minimum", "maximum", "when", "does", "is",
            "what", "which", "how", "many", "expire", "expiration", "on",
            "hand", "certification", "date",
        }
        _FILENAME_TOKEN_RE = re.compile(
    r"\b(?:[A-Z0-9][A-Za-z0-9_()'\ -]*"
    r"(?:\s+[A-Z0-9][A-Za-z0-9_()'\ -]*){0,6})"
    r"\.(?:xlsx|xls|xlsm|csv|tsv|pdf|docx?|pptx?|txt|md|json)\b"
)


# Filename tokens: space-joined words each starting uppercase
        # or a digit (real filenames: 'Consolidated Price List
        # 2019.xlsx'); lowercase prose words terminate the token so the
        # blanking cannot swallow the sentence ('ingest-api is
        # supported in Platform Matrix.xlsx' keeps 'ingest-api').
        _FILENAME_RE = re.compile(
            r"\b(?:[A-Z0-9][A-Za-z0-9_()'\-]*"
            r"(?:\s+[A-Z0-9][A-Za-z0-9_()'\-]*){0,6})"
            r"\.(?:xlsx|xls|xlsm|csv|tsv|pdf|docx?|pptx?|txt|md|json)\b"
        )
        for text in [query or "", *(context_texts or [])]:
            # FILENAME WORDS ARE NOT ENTITIES: blank filename tokens
            # before name extraction so 'Stock Status.xlsx' cannot
            # contribute 'Stock'.
            value_text = _FILENAME_RE.sub(" ", str(text or ""))
            value_text = _FILE_DESIGNATOR_SPAN_RE.sub(" ", value_text)
            if _has_explicit_cell_read_intent(text):
                value_text = _strip_explicit_cell_references(value_text)
            quoted_matches = list(quoted_target.finditer(value_text))
            quoted_spans = [
                (match.start(1), match.end(1)) for match in quoted_matches
            ]
            for match in quoted_matches:
                quoted = match.group(1)
                _quoted.append(quoted)
                _named.append((quoted, True))
            for match in sorted(
                (match for pattern in named_patterns
                 for match in pattern.finditer(value_text)),
                key=lambda match: match.start(),
            ):
                inside_quoted = _span_inside(
                    quoted_spans, match.start(1), match.end(1))
                words = match.group(1).split()
                while words:
                    head = words[0]
                    if (
                        head.lower() in ignored_words
                        or head in _INCIDENTAL_QUANTITY_WORDS
                        or (head.isdigit() and len(head) < 3)
                    ):
                        words.pop(0)
                        continue
                    break
                kept: List[str] = []
                for word in words:
                    if word.lower() in ignored_words:
                        break
                    if kept and not (word[:1].isupper() or "-" in word):
                        break
                    kept.append(word)
                if kept:
                    _named.append((" ".join(kept), inside_quoted))
    # CAPITALIZED-PHRASE LANE (2026-09-24 reconfirmation): 'Manual
    # Flanger' — a 2+ word capitalized phrase not inside a filename and
    # not stopword-led — is an entity even mid-list and even when
    # numeric identifiers already exist.
    _cap_phrase = re.compile(
        r"\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){1,4})\b")
    _CAP_STOP = {
        "The", "This", "That", "These", "Those", "Find", "Check",
        "Search", "Please", "When", "Does", "What", "Which", "How",
        "And", "For", "With", "From", "List", "Price", "Prices",
        "Consolidated", "Stock", "Status", "Training", "Records",
        "Platform", "Matrix", "Warehouse", "Snapshot", "Spec",
    }
    _source_for_caps = [query or "", *(context_texts or [])]
    for source_text in _source_for_caps:
        raw_src = _FILENAME_TOKEN_RE.sub(" ", str(source_text or ""))
        raw_src = _FILE_DESIGNATOR_SPAN_RE.sub(" ", raw_src)
        if _has_explicit_cell_read_intent(source_text):
            raw_src = _strip_explicit_cell_references(raw_src)
        quoted_spans = [
            (match.start(1), match.end(1))
            for match in quoted_target.finditer(raw_src)
        ]
        for match in _cap_phrase.finditer(raw_src):
            phrase = match.group(1).strip()
            words = phrase.split()
            if words[0] in _CAP_STOP:
                continue
            _named.append((
                phrase,
                _span_inside(quoted_spans, match.start(1), match.end(1)),
            ))
    _quoted_canons = {_canonical(q) for q in _quoted}
    for name, inside_quoted in _named:
        text = str(name or "").strip()
        canonical = _canonical(text)
        if not text or len(canonical) < 2 or canonical in seen:
            continue
        if inside_quoted and canonical not in _quoted_canons:
            continue  # a sub-phrase alias mined from inside a quoted entry
        if not (
            any(ch.isdigit() for ch in text)
            or "-" in text
            or any(w[:1].isupper() for w in text.split())
        ):
            continue  # prose fragment, not an identity
        if len(text.split()) == 1 and text.isalpha() and len(text) <= 3:
            continue  # e.g. 'No' from 'No. 381'
        seen.add(canonical)
        values.append(text)
    return values[:64]


def identity_shaped_item(text: str) -> bool:
    """Whether a mined token is identity-shaped enough to be a REQUESTED
    ITEM — the one shared keep-rule for every lane that turns mined text
    into the read's item set (the orchestrator's requested_targets
    mining and the reader's item filter).

    An item is code-shaped when ANY word of it is: >=3 chars with a digit
    AND mostly ASCII-alphanumeric ('381', 'U-22', 'SLE24-16'), or a
    capitalized alpha >=4 chars ('PEXTO', 'Manual Flanger'). Short bare
    numerics ('36' from a 36" spec, '10'/'11' from '(10–11 wks)'
    delivery windows) and lowercase prose ('official') are never
    identifiers — live 2026-10-01, both classes rode trusted
    requested-target lanes and answered junk. The ASCII-density test
    keeps space-free PROSE runs with an incidental digit out
    ('2026年6月の価格' is a clause, not a code) without needing to know
    the script — non-Latin name-only entities stay the cheap-NLU
    residue layer's job, mined CJK prose must not ride as items.
    """
    for word in str(text or "").split():
        if (len(word) >= 3 and any(ch.isdigit() for ch in word)
                and sum(ch.isascii() and ch.isalnum() for ch in word)
                / max(1, len(word)) >= 0.7):
            return True
        if word[:1].isupper() and word.isalpha() and len(word) >= 4:
            return True
    return False


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _left_drop_aliases(targets: Sequence[str]) -> Dict[str, List[str]]:
    """Alias→targets map for multi-word targets (2026-09-25 review:
    the ask's 'TK Multi Wheel Gang Slitter' vs the catalog's 'TK Gang
    Slitter' — same machine, no shared substring). Catalog rows keep the
    product NOUN-PHRASE tail while the ask prepends brand/series words,
    so aliases are contiguous RIGHT tails of >= 2 significant words.
    Pure-numeric targets never alias (381 must stay exact)."""
    out: Dict[str, List[str]] = {}
    requested = {str(t).lower() for t in targets}
    for target in targets:
        text = str(target or "").strip()
        words = [
            w for w in re.findall(r"[A-Za-z]+|\d+(?:-\d+)?", text)
            if len(w) >= 2
        ]
        if len(words) < 3:
            continue  # a 2-word name has no qualifier head to drop
        for start in range(1, len(words) - 1):
            alias = " ".join(words[start:])
            if (
                len(alias) >= 6
                and alias.lower() not in requested
                and alias.lower() != text.lower()
            ):
                out.setdefault(alias, []).append(text)
    return out


_MERGED_RANGE_RE = re.compile(
    r"^([A-Z]{1,3})(\d{1,7}):([A-Z]{1,3})(\d{1,7})$")


_NAME_WORD_RE = re.compile(r"[A-Za-z]+|\d+(?:-\d+)?")


def _dropped_head_words(target: str, alias: str) -> List[str]:
    """The words of ``target`` that a left-dropped ``alias`` threw away.

    ``_left_drop_aliases`` synthesizes contiguous RIGHT tails, so the head
    is exactly the leading words the alias removed. Returned lowercase and
    empty when ``alias`` is not a tail of ``target`` (nothing to corroborate).
    """
    _words = lambda s: [
        w.lower() for w in _NAME_WORD_RE.findall(str(s or "")) if len(w) >= 2
    ]
    head, tail = _words(target), _words(alias)
    if not tail or len(tail) >= len(head):
        return []
    if head[len(head) - len(tail):] != tail:
        return []
    return head[:len(head) - len(tail)]


def _alias_head_corroborated(
    target: str, alias: str, *haystacks: Any
) -> bool:
    """Does the row/sheet corroborate the part of the name the alias dropped?

    A right tail is only a valid HANDLE for a name when the head it drops is
    corroborated somewhere on the row or on the sheet the workbook itself
    groups it under. Measured 2026-10-02 on a live quote: the tail
    "Rotary Machine" bound ``Roper Whitney No. 622`` to a LINMAC row whose
    cell reads "722 Rotary Machine", and the tail "Gang Slitter" bound
    ``Tin Knocker TK Multi Wheel Gang Slitter`` to a TENNSMITH row — each
    answer a DIFFERENT MACHINE's price, led as if it were the one asked
    for. A tail alias that carries no trace of the head it dropped is a
    noun phrase, not an identifier, and it may corroborate a candidate but
    never establish one.

    Provenance, not vocabulary: no product noun is listed, and the head
    tokens are whatever the asker's own string contained. The workbook's
    own sheet name counts as corroboration because a sheet IS the
    workbook's grouping of its rows.
    """
    head = _dropped_head_words(target, alias)
    if not head:
        return True
    blob = " ".join(str(part or "") for part in haystacks).lower()
    if not blob:
        return False
    return any(
        re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", blob)
        for word in head
    )


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def merged_anchor_for_cell(ranges: Sequence[str], cell: str) -> Optional[Dict[str, Any]]:
    """The anchor of the merged range containing ``cell``, or None.

    A merged cell's value lives in its top-left ANCHOR; every other cell in
    the range reads as empty. So a match reported at, say, B88 when B88 is
    inside a merged A88:D88 is really a match at the anchor A88, and
    citing the member cell would point at a cell that holds nothing.

    The anchor is read from workbook metadata — never inferred from a row
    number or assumed to be column A. When the source carries no merge
    metadata (a materialized dataset has none), this returns None and the
    caller records the identity binding as unverified rather than
    guessing an anchor.
    """
    m = re.match(r"^([A-Z]{1,3})(\d{1,7})$", str(cell or "").strip().upper())
    if not m:
        return None
    col, row = _col_index(m.group(1)), int(m.group(2))
    for raw in ranges or []:
        rm = _MERGED_RANGE_RE.match(str(raw or "").strip().upper())
        if not rm:
            continue
        c1, r1, c2, r2 = (_col_index(rm.group(1)), int(rm.group(2)),
                          _col_index(rm.group(3)), int(rm.group(4)))
        if min(c1, c2) <= col <= max(c1, c2) and \
                min(r1, r2) <= row <= max(r1, r2):
            # _column_letter is 1-indexed (see its definition).
            anchor = f"{_column_letter(min(c1, c2))}{min(r1, r2)}"
            return {"anchor": anchor, "range": f"{rm.group(0)}",
                    "is_anchor": anchor == str(cell or "").strip().upper()}
    return None


@lru_cache(maxsize=1024)
def _target_match_patterns(target: str) -> tuple:
    """Compiled word-boundary patterns for one requested target.

    The candidate expansion is unchanged: the literal target, a
    punctuation-stripped form, a comma-stripped number, and the bare form of
    a "No. 381" honorific. The patterns are compiled once per distinct
    target because a targeted read tests every cell of every sheet against
    every target (issue #620: eight targets over 46 sheets).
    """
    target_text = str(target or "").strip()
    if not target_text:
        return ()
    if re.fullmatch(r"[A-Za-z]", target_text):
        return (
            re.compile(rf"\A\s*{re.escape(target_text)}\s*\Z", re.IGNORECASE),
        )
    candidates = [target_text]
    # COMMA-FORMATTED PART NUMBERS (2026-10-02 live): the source sheet
    # writes '56,100' — the ask's '56,100' or '56100' must match both
    # forms; comma-stripped variants join the candidate set.
    _bare_num = re.sub(r"[^0-9A-Za-z-]", "", target_text)
    if _bare_num and _bare_num != target_text:
        candidates.append(_bare_num)
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+", target_text):
        candidates.append(target_text.replace(",", ""))
    # Number-abbreviation honorific ("No. 381" vs a cell holding "381"):
    # the designation is the same machine, so match the bare form too.
    # Display keeps the user's literal text; only matching normalizes.
    bare = re.sub(r"(?i)^no\.\s*", "", target_text)
    if bare and bare != target_text:
        candidates.append(bare)
    return tuple(
        re.compile(
            rf"(?<![A-Za-z0-9_-]){re.escape(candidate)}(?![A-Za-z0-9_-])",
            re.IGNORECASE,
        )
        for candidate in candidates
    )


def _patterns_match(text: str, patterns: Sequence[Any]) -> bool:
    return any(pattern.search(text) is not None for pattern in patterns)


def _target_match_matchers(targets: Sequence[str]) -> List[tuple]:
    return [(target, _target_match_patterns(target)) for target in targets]


def _alias_match_matchers(
    alias_map: Dict[str, List[str]],
) -> List[tuple]:
    return [
        (alias, list(alias_targets), _target_match_patterns(alias))
        for alias, alias_targets in alias_map.items()
    ]


def _matches_target(target: str, value: Any) -> bool:
    text = _cell_text(value)
    if not text:
        return False
    return _patterns_match(text, _target_match_patterns(target))



_QUANTITY_WITH_UNIT_RE = re.compile(
    r"^\s*[+-]?\d[\d,]*(?:\.\d+)?\s*([A-Za-z][A-Za-z0-9/]*)\s*$"
)


def _is_designation_match(
    text: str, column_header: str,
    first_data_column: bool = False,
) -> bool:
    """Is this match a plausible PRODUCT-ROW designation rather than a
    numeric coincidence?

    A numeric collision (the cell VALUE happens to be 381.6 in an
    exchange-rate or price column) is a CANDIDATE, not a product row
    (2026-09-24 review: use request/schema attribute corroboration; report
    ambiguity only when multiple plausible product rows remain). A match
    is a designation when the matched text carries letters (model codes
    like 'U-22', 'SLE24-16', '381mm') OR the cell sits outside every
    price-headed column (a model/part column), i.e. something in the ROW
    identifies it as a product row rather than a bare number.
    """
    header = str(column_header or "").strip()
    raw_text = _cell_text(text)
    quantity_unit = _QUANTITY_WITH_UNIT_RE.fullmatch(raw_text)
    if (
        quantity_unit
        and quantity_unit.group(1).casefold() in _UNIT_TOKENS
        and (
            _VALUE_HEADER_RE.search(header)
            or re.search(
                r"quantity|qty|stock|weight|mass|lead|delivery|date|time|"
                r"expiry|expiration|version|revision|release",
                header,
                re.IGNORECASE,
            )
        )
    ):
        return False
    # ALPHANUMERIC CODES ARE DESIGNATIONS wherever they appear (2026-09-24
    # review: entity search, not just product rows): 'RF-2' in a
    # Certificate column, 'U-22' in any text column — a code with letters
    # is an identifier, never a numeric coincidence. INCLUDING headerless
    # sheets, whose materialized columns are positional c1..cn: rejecting
    # codes there made every entity in a headerless sheet structurally
    # 'absent' (2026-09-25 trace). Only #REF! columns are junk. Pure-NUMERIC
    # matches still need the column-header corroboration below — a bare
    # number in a positional column cannot be told apart from a value.
    if any(ch.isalpha() for ch in raw_text):
        if re.fullmatch(r"#ref!", header, re.IGNORECASE):
            return False
        return True
    if re.fullmatch(r"(?:c\d+|#ref!|\d+)", header, re.IGNORECASE):
        return False
    if _VALUE_HEADER_RE.search(header) or re.search(
        r"quantity|qty|stock|weight|mass|lead|delivery|date|time|"
        r"expiry|expiration|version|revision|release",
        header,
        re.IGNORECASE,
    ):
        return False
    # FIRST-COLUMN IDENTITY (2026-10-01 fresh-domain finding): identity
    # columns overwhelmingly LEAD the sheet, and noun lists cannot
    # anticipate every domain's name for them — the price list's 'MODEL
    # NO.' was listed, a lab register's 'Ref' was not, and every
    # bare-code row rendered structurally absent. A bare-numeric match
    # in the sheet's first data column — already proven above to be no
    # value/quantity/positional column — is a designation. Positional
    # (headerless) sheets keep the old rejection: their first column is
    # c1 and the c\d+ check above has already returned.
    if first_data_column:
        return True
    return bool(re.search(
        r"model|part|item|sku|product|description|name|catalog|cat\.?\s*no|code|"
        r"employee|staff|worker|person|component|software|application|"
        r"certification|requirement",
        header,
        re.IGNORECASE,
    ))

def _criteria_values(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, dict):
        for key in ("value", "values", "name", "label"):
            if key in value:
                return _criteria_values(value.get(key))
        return []
    if isinstance(value, (list, tuple, set)):
        values: List[str] = []
        for item in value:
            values.extend(_criteria_values(item))
        return values
    text = _cell_text(value)
    return [text] if text else []


def _is_data_payload_value(text: str) -> bool:
    """Whether a mined constraint VALUE is actually a pasted data row.

    "here's the data: 381<TAB>167072381<TAB>Roll Bending Machine,
    $3,254.00" colon-mines as ``s_the_data = 381 167072381 …`` — a
    constraint no cell can satisfy, which filtered out every row and
    rendered the row the user themselves supplied as "absent" (2026-09-29
    row-338 incident). A real attribute value ("capacity is 22 tons",
    "organization is Brennan Machinery", "model: 381") carries at most
    ONE standalone number and no tab-separated columns; a value with a
    tab or two or more standalone numbers is the THING BEING LOOKED UP.
    """
    t = str(text or "")
    if "\t" in t:
        return True
    return len(re.findall(r"(?<![\w.,])\d[\d,]*(?:\.\d+)?(?![\w.])", t)) >= 2


def _add_criteria_value(
    criteria: Dict[str, List[str]], attribute: Any, value: Any,
) -> None:
    field = re.sub(r"[^a-z0-9]+", "_", str(attribute or "").strip().lower())
    field = field.strip("_")
    if not field:
        return
    values = criteria.setdefault(field, [])
    for text in _criteria_values(value):
        if _is_data_payload_value(text):
            continue
        if text.lower() not in {item.lower() for item in values}:
            values.append(text)


_INTERROGATIVE_GUARD = {
    "what", "which", "who", "whom", "whose", "when", "where", "why",
    "how", "the", "this", "that", "these", "those", "it", "there",
    "here", "name", "please", "kind", "sort", "type", "one", "find",
    "search", "check", "tell", "show", "give",
}

# A possessive over a COMMUNICATION-SOURCE noun — "Priya's text message",
# "Chandrakant's email", "Dana's slack thread" — names WHERE to look, not
# an attribute the rows carry (2026-09-29 row-338 incident, seam four: the
# prior turn's cross-source request mined organization="Priya", and that
# constraint filtered every workbook row to absence on the next read).
# GENERIC communication nouns only — no person, product or integration
# names. The noun list is the deterministic FLOOR; the residue is judged
# semantically by the cheap-NLU layer (core/llm/cheap_nlu.py), so the
# behavior does not depend on this list staying current.
_COMMUNICATION_SOURCE_NOUN_RE = re.compile(
    r"^\s*(?:e-?mails?|mails?|messages?|msgs?|texts?|chats?|threads?|dms?|"
    r"whats?apps?|slacks?|teams?|inbox(?:es)?|voicemails?|calendars?|"
    r"invites?|pings?|calls?|notes?|memos?|letters?|repl(?:y|ies)|"
    r"responses?|comments?|posts?|tickets?|announcements?|reminders?|"
    r"forwards?|attachments?|transcripts?)\b",
    re.IGNORECASE,
)

# The possessive miner's own regex, exposed so the candidate collector and
# the miner cannot drift apart.
_POSSESSIVE_RE = re.compile(
    r"(?<![\w])([A-Za-z][A-Za-z0-9&.'-]*(?:\s+[A-Za-z][A-Za-z0-9&.'-]*){0,3})'s\b",
    re.IGNORECASE,
)

# Explicitly labelled attributes ("organization is X", "vendor: Y") — the
# high-precision lane; never affected by source-reference filtering.
_POSSESSIVE_LABELLED_RE = re.compile(
    r"\b(organization|company|manufacturer|supplier|vendor|owner|brand)"
    r"\s*(?:is|=|:)\s*([A-Za-z0-9][A-Za-z0-9 ._&-]*)",
    re.IGNORECASE,
)


# A user ASSERTION of a concrete workbook location: "no. 381 is on
# Tennsmith sheet under row 338", "row 90 of the pricing sheet". Generic
# across sheets/domains; captures (sheet, row) only.
_ROW_ASSERTION_RE = re.compile(
    r"\b(?:on|in|at)\s+(?:the\s+)?"
    r"([A-Za-z][A-Za-z0-9 .&'/-]{1,40}?)\s+sheet\b"
    r"[^\n]{0,140}?\brow\s+(\d{1,6})\b",
    re.IGNORECASE,
)


def _canonical_item(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def finding_reuse_status(carried_version: Any,
                         current_version: Any) -> str:
    """Whether a persisted finding may serve claims about the CURRENT
    source (owner work order 2026-10-10 — reuse the workbook-binding
    hash mechanism, never a second freshness system).

      - both versions present and equal  -> "current" (reusable)
      - both present, different          -> "stale" (revalidation
        required for claims about the newer source; the old record
        STAYS as historical evidence — never erased)
      - either missing                   -> "unqualified" (no freshness
        claim may be made — silence, not "fresh")

    NOT applied to owner-decision findings: a manual quote's authority
    is the owner's instruction, independent of workbook revisions — a
    workbook change must never silently replace it. Callers gate
    workbook-sourced evidence only.
    """
    carried = str(carried_version or "").strip()
    current = str(current_version or "").strip()
    if not carried or not current:
        return "unqualified"
    return "current" if carried == current else "stale"


def capture_resolved_bindings(
    history_user_texts: Sequence[str],
    structured_result: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """User-asserted + read-verified row bindings, for the task's
    disambiguation container.

    A binding is captured ONLY when BOTH halves exist: the user's own
    text asserts a concrete location (sheet + row) for an item, and this
    read's artifact verifies a bound candidate at exactly that
    sheet!row for that item. A price match alone is never a binding
    (the user must have authored the location). The binding carries the
    workbook revision (content_hash) so a changed workbook expires it,
    the identity cells that anchored the row, and the value basis — so
    later reads, formatting turns and draft edits all cite the same
    provenance instead of re-litigating ambiguity.
    """
    result = structured_result or {}
    source_hash = str(
        (result.get("source_identity") or {}).get("content_hash") or "")
    if not source_hash:
        return []
    assertions: List[tuple] = []
    for text in history_user_texts or []:
        for m in _ROW_ASSERTION_RE.finditer(str(text or "")):
            sheet = m.group(1).strip(" .,;-")
            if sheet:
                assertions.append((sheet, int(m.group(2)), str(text)))
    if not assertions:
        return []
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for target in result.get("targets") or []:
        item = str((target or {}).get("item") or "").strip()
        if not item:
            continue
        item_key = _canonical_item(item)
        for cand in ((target.get("identity") or {}).get("candidates")
                     or []):
            ref = str((cand or {}).get("ref") or "")
            if "!" not in ref or not ref.upper().startswith("R", ref.find("!") + 1):
                continue
            cand_sheet, row_part = ref.split("!", 1)
            if not row_part.upper().lstrip("R").isdigit():
                continue
            row = int(row_part.upper().lstrip("R"))
            for sheet, arow, atext in assertions:
                if row != arow:
                    continue
                if _canonical_item(cand_sheet) != _canonical_item(sheet):
                    continue
                refs = [r for r in (
                    (cand.get("identity") or {}).get("references") or [])
                    if (r or {}).get("cell")]
                if not refs:
                    continue  # unbound candidate is not a verified row
                # THE ASSERTION MUST NAME THIS ITEM — token overlap, not
                # word-order substring ("sourdough loaf" must match an
                # assertion saying "sourdough hydration…"; exact-phrase
                # matching failed every paraphrase). Passes when at least
                # half the item's significant tokens appear, OR the row's
                # own matched-value token does (the identity cell content
                # the user was looking at). An assertion naming neither
                # binds nothing — the conservative direction.
                _a_tokens = {
                    t for t in re.findall(r"[a-z0-9]+", atext.lower())
                    if len(t) >= 2}
                _i_tokens = {
                    t for t in re.findall(r"[a-z0-9]+", item.lower())
                    if len(t) >= 2} or {item_key}
                _overlap_ok = (
                    len(_i_tokens & _a_tokens)
                    >= max(1, len(_i_tokens) // 2))
                _value_ok = any(
                    _canonical_item(str((r or {}).get("value") or ""))
                    and _canonical_item(str(r.get("value") or ""))
                    in _canonical_item(atext)
                    for r in refs)
                if not (_overlap_ok or _value_ok):
                    continue
                first_value = next(
                    (v for v in (cand.get("values") or [])
                     if str(v.get("display") or "").strip().lower()
                     not in ("", "blank", "unavailable")),
                    None)
                basis = ""
                if first_value:
                    basis = (f"{first_value.get('col')} '"
                             f"{first_value.get('basis')}'")
                key = (item_key, _canonical_item(sheet), row)
                if key in seen:
                    continue
                seen.add(key)
                out.append({
                    "item": item,
                    "sheet": str(cand_sheet).strip(),
                    "row": row,
                    "identity_cells": [r.get("cell") for r in refs[:3]],
                    "value_basis": basis,
                    "value": (first_value or {}).get("display") or "",
                    "content_hash": source_hash,
                    "confirmation": "user_supplied+verified_read",
                })
    return out[:16]


_SHEET_MENTION_RE = re.compile(
    r"\b(?:the\s+|on\s+the\s+|in\s+the\s+|from\s+the\s+)?"
    r"([A-Za-z][A-Za-z0-9 .&'/-]{2,30}?)\s+sheets?\b",
    re.IGNORECASE,
)


def _sheet_scope_from_text(
    texts: Sequence[str], known_sheets: Sequence[str],
) -> List[str]:
    """Explicit sheet-name mentions in the user's text ("show me the
    tennsmith sheet searches") as a SCOPE on the read.

    Generic: any named sheet whose name contains (or is contained in)
    the mentioned fragment, case-insensitive. Only fragments matching a
    sheet in THIS workbook apply — a mention of a sheet that does not
    exist is ignored (never a fabricated filter).
    """
    scope: List[str] = []
    known = [str(k or "").strip() for k in known_sheets or [] if str(
        k or "").strip()]
    if not known:
        return scope
    for text in texts or []:
        for m in _SHEET_MENTION_RE.finditer(str(text or "")):
            fragment = m.group(1).strip().lower()
            if len(fragment) < 3:
                continue
            for k in known:
                kl = k.lower()
                if fragment in kl or kl in fragment:
                    if k not in scope:
                        scope.append(k)
    return scope


def _possessor_phrase(group: str) -> Optional[str]:
    """Normalize a possessive match's holder to the entity phrase.

    Shared by the constraint miner and the cheap-NLU candidate collector
    so the two cannot drift: pops leading stopwords/interrogatives
    ("check Priya" -> "Priya") and strips glued conjunction tails
    ("email and Meera" -> "Meera" — the holder after the conjunction is
    the possessor). Returns None when nothing remains.
    """
    parts = [p for p in str(group or "").strip().split() if p]
    while parts and (
        parts[0].lower() in _ATTRIBUTE_STOPWORDS
        or parts[0].lower() in _INTERROGATIVE_GUARD
        or parts[0].lower() in {"does", "do", "did", "is", "are"}
    ):
        parts.pop(0)
    while len(parts) > 1 and parts[-1].lower() in {"and", "or", "the"}:
        parts.pop()
    for i in range(len(parts) - 2, -1, -1):
        if parts[i].lower() in {"and", "or"}:
            parts = parts[i + 1:]
            break
    if not parts or parts[0].lower() in _INTERROGATIVE_GUARD:
        return None
    return " ".join(parts)


def possessive_source_candidates(
    texts: Sequence[str],
) -> List[Dict[str, str]]:
    """Possessives NOT settled by the deterministic floor, for cheap-NLU.

    Each item is ``{"possessor": <joined phrase>, "noun": <following
    word>}`` for a possessive whose following noun is not a known
    communication source (those are already skipped) — e.g. "Meera's
    Notion page", "Sam's ticket queue". The LLM layer judges only this
    residue, so the noun list never has to anticipate every surface.
    """
    out: List[Dict[str, str]] = []
    seen: set = set()
    for text in texts or []:
        value_text = str(text or "")
        for match in _POSSESSIVE_RE.finditer(value_text):
            if _COMMUNICATION_SOURCE_NOUN_RE.match(value_text[match.end():]):
                continue
            possessor = _possessor_phrase(match.group(1))
            if not possessor:
                continue
            key = possessor.lower()
            if key in seen:
                continue
            seen.add(key)
            rest = value_text[match.end():].lstrip()
            noun = rest.split()[0].strip(",.;:!?") if rest.split() else ""
            out.append({"possessor": possessor, "noun": noun})
    return out


def extract_natural_language_criteria(
    texts: Sequence[str],
    source_reference_names: Optional[Sequence[str]] = None,
) -> Dict[str, List[str]]:
    """Mine attribute constraints from natural language.

    ``source_reference_names`` carries possessor phrases the cheap-NLU
    layer judged to be SOURCE references (where to look) rather than row
    attributes; they are skipped like the deterministic communication
    noun floor. Uncertain/absent verdicts keep the floor's behavior.
    """
    criteria: Dict[str, List[str]] = {}
    source_refs = {
        str(name or "").strip().lower()
        for name in (source_reference_names or [])
    }
    for text in texts or []:
        value_text = str(text or "")
        for match in _POSSESSIVE_RE.finditer(value_text):
            # SOURCE REFERENCE, NOT CONSTRAINT: "<name>'s email/message/
            # thread/…" scopes where to search — it never describes the
            # rows, so mining it as an organization value filters out
            # every candidate (live: "check Priya's text message … in
            # workbook" made the NEXT workbook read return absent).
            if _COMMUNICATION_SOURCE_NOUN_RE.match(
                    value_text[match.end():]):
                continue
            # INTERROGATIVE GUARD (2026-09-24, inside the shared
            # normalizer): "when does A. Kumar's certificate expire" is
            # a QUESTION — its possessive phrase must never become an
            # organization constraint (it filtered out the only match).
            possessor = _possessor_phrase(match.group(1))
            if possessor:
                if possessor.lower() in source_refs:
                    continue  # cheap-NLU verdict: source, not attribute
                _add_criteria_value(criteria, "organization", possessor)
        for match in _POSSESSIVE_LABELLED_RE.finditer(value_text):
            _add_criteria_value(criteria, match.group(1), match.group(2).strip())
    return criteria


def _disambiguation_criteria(
    query: str = "",
    context_texts: Optional[Sequence[str]] = None,
    explicit: Optional[Dict[str, Any]] = None,
    source_reference_names: Optional[Sequence[str]] = None,
) -> Dict[str, List[str]]:
    criteria: Dict[str, List[str]] = {}
    explicit = explicit or {}
    for container_key in ("attributes", "selectors", "fields", "filters",
                          "constraints"):
        container = explicit.get(container_key)
        if isinstance(container, dict):
            for attribute, value in container.items():
                _add_criteria_value(criteria, attribute, value)
        elif isinstance(container, list):
            for selector in container:
                if not isinstance(selector, dict):
                    _add_criteria_value(criteria, container_key, selector)
                    continue
                attribute = (
                    selector.get("attribute")
                    or selector.get("field")
                    or selector.get("name")
                )
                value = selector.get("value", selector.get("values"))
                _add_criteria_value(criteria, attribute, value)
    for attribute, value in explicit.items():
        if attribute in {
            "attributes", "selectors", "fields", "filters", "constraints",
            # RESOLVED BINDINGS ARE NOT CRITERIA (2026-10-01 root cause,
            # live-only U-22 false-miss): the bindings container is
            # DURABLE STATE crossing turns — mining it produced a bogus
            # 'resolved_bindings' criterion whose value (str()'d binding
            # dicts) matched nothing, and the elimination branch then
            # emptied every designation on any bound turn.
            "resolved_bindings",
        }:
            continue
        _add_criteria_value(criteria, attribute, value)

    pattern = re.compile(
        r"(?<![\w.])([A-Za-z][A-Za-z0-9 _-]{0,40}?)\s*(?:=|:|\bis\b)\s*"
        r"([^,;\n]+)",
        re.IGNORECASE,
    )
    # SOURCE-STATEMENT FIELDS (2026-10-01 live false-miss, e2e turn 4):
    # "…excel file is the official price list updated by the team…" — the
    # field names the SOURCE ("file"/"price list"/"workbook"), so the
    # assertion is a statement ABOUT WHERE TO LOOK, never an attribute
    # the rows carry. Mined as a criterion, its prose value matched no
    # row and the elimination branch emptied EVERY designation — a read
    # that had answered U-22/SLE24-16/GSL48-16 correctly one turn
    # earlier returned all-absent on the identical item set.
    _source_statement_field = re.compile(
        r"\b(?:excel\s+)?(?:files?|workbooks?|spreadsheets?|worksheets?|"
        r"sheets?|documents?|catalogs?|catalogues?|sources?|copies|copy|"
        r"versions?)\s*$"
        r"|\bprice\s+(?:lists?|books?)\s*$|\bpricebooks?\s*$|"
        r"\blists?\s*$|\bcatalogs?\s*$",
        re.IGNORECASE,
    )
    for text in [query or "", *(context_texts or [])]:
        for match in pattern.finditer(str(text or "")):
            field_text = match.group(1).strip()
            if re.search(
                r"\.(?:xlsx|xls|csv|tsv|pdf|docx?)\s*$",
                field_text,
                re.IGNORECASE,
            ):
                continue
            if _source_statement_field.search(field_text):
                continue
            # INTERROGATIVE GUARD (2026-09-24 review: ordinary requests
            # must not misparse as constraints): "what IS the weight" is a
            # question, not "what = the weight".
            if (not field_text
                    or field_text.lower().split()[0] in _INTERROGATIVE_GUARD
                    or len(field_text) < 3):
                continue
            # SENTENCE BOUNDARY + LENGTH (same incident): an attribute
            # value never spans sentences or runs a paragraph — cut at
            # the first sentence end (decimals like 2.5 stay intact) and
            # drop prose-length remainders.
            raw_value = match.group(2).strip(" \"'")
            raw_value = re.split(
                r"(?<!\d)\.\s+(?=[A-Z0-9])", raw_value, maxsplit=1)[0]
            if len(raw_value) > 80:
                continue
            _add_criteria_value(criteria, field_text, raw_value)
    for attribute, values in extract_natural_language_criteria(
        [query or "", *(context_texts or [])],
        source_reference_names=source_reference_names,
    ).items():
        for value in values:
            _add_criteria_value(criteria, attribute, value)
    return criteria



def _stem(word: str) -> str:
    """Light stem so 'expire' matches 'Expiry' and 'weight' matches
    'Weights': drop common English inflection suffixes from both sides of
    the comparison (field MEANING, not literal substring)."""
    w = re.sub(r"(?:ies|es|s|ion|ions|ing|ed|y)$", "", str(word or "").lower())
    return w if len(w) >= 3 else str(word or "").lower()


def _is_value_column(header: str, attributes: Sequence[str]) -> bool:
    """Does this column carry a requested VALUE? Generic value vocabulary
    (price/cost/rate/…) OR the request's own field words matching the
    header under light stemming (2026-09-24 review: requested fields
    drive selection — price lookup is one use case, not the pipeline)."""
    if _VALUE_HEADER_RE.search(str(header or "")):
        return True
    h = _stem(re.sub(r"[^a-z0-9 ]", " ", str(header or "").lower())).strip()
    for a in (attributes or []):
        sa = _stem(a)
        if sa and len(sa) >= 4 and (sa in h or h in sa):
            return True
    return bool(
        _select_value_columns(
            _column_descriptors([header]), attributes
        )["selected"]
    )


# Identity-headed columns: where an organization/brand/category attribute
# MEANS something (schema-driven; no business vocabulary).
_IDENTITY_HEADER_RE = re.compile(
    r"brand|vendor|manufacturer|supplier|make|company|organi[sz]ation|"
    r"category|type|family|owner|site|facility|name|source|provider",
    re.IGNORECASE,
)


def _row_identity_values(evidence: Dict[str, Any]) -> List[str]:
    headers = evidence.get("headers") or {}
    values: List[str] = []
    for item in evidence.get("row_context") or []:
        if not isinstance(item, dict):
            continue
        cell_ref = str(item.get("cell") or "")
        column_letter = re.match(r"([A-Z]+)", cell_ref)
        header = (
            headers.get(column_letter.group(1))
            if column_letter else None
        ) or item.get("field") or str(evidence.get("column") or "")
        if header and _IDENTITY_HEADER_RE.search(str(header)):
            value = str(item.get("value") or "").strip()
            if value:
                values.append(value)
    return values


def _attribute_corroborates(
    evidence: Dict[str, Any], attribute: str,
) -> bool:
    """Does this request-supplied attribute corroborate THIS hit? Only via
    the sheet name or a same-row cell in an identity-headed column —
    occurrence anywhere in the sheet is not corroboration (2026-09-24
    review: match attributes to their relevant fields)."""
    attr = str(attribute or "").strip().lower()
    if not attr:
        return False
    identity_values = _row_identity_values(evidence)
    if identity_values:
        return any(attr in value.lower() for value in identity_values)
    return attr in str(evidence.get("sheet") or "").lower()


def _explicit_criteria_fields(
    disambiguation: Optional[Dict[str, Any]],
) -> set:
    """Canonical field keys of the EXPLICIT disambiguation container.

    Explicit containers (caller-supplied ``attributes``/``selectors``/
    structured constraints) are trusted input — the ELIMINATION-vs-
    RANKING rule exempts them from every text-mining noise guard, schema
    anchoring included. Keys are canonicalized the same way
    ``_add_criteria_value`` canonicalizes fields.
    """
    out: set = set()
    for key, value in (disambiguation or {}).items():
        if key in ("attributes", "selectors", "fields", "filters",
                   "constraints") and isinstance(value, dict):
            for field in value.keys():
                canon = _canonical(field)
                if canon:
                    out.add(canon)
        elif key != "resolved_bindings":
            canon = _canonical(key)
            if canon:
                out.add(canon)
    return out


def _schema_anchored_criteria(
    criteria: Dict[str, List[str]],
    designations: List[Dict[str, Any]],
    exempt_fields: Optional[set] = None,
) -> Dict[str, List[str]]:
    """Criteria whose FIELD names something in the workbook's own surface.

    The brand-hint layer's SCHEMA VALIDATION principle (2026-09-25),
    applied to plain criteria (2026-10-01, the fresh-domain residue of
    the 'official price list' false miss): a criterion may ELIMINATE
    candidates only when its field is anchored — its canonical name
    appears in a candidate row's headers or sheet names ('capacity' in
    'Capacity (tons)', 'vendor' in 'Vendor Name'). A field the workbook
    never names ('the manifest', 'the excel file', a new domain's
    source noun the noun-list floor missed) is prose about the REQUEST
    or the SOURCE, not a row attribute: it may rank via corroboration
    but never disqualify — an unanchored criterion that matched nothing
    used to render every row absent. EXPLICIT container fields are
    exempt (trusted input, same rule as every other noise guard).
    """
    exempt = exempt_fields or set()
    surface: set = set()
    for item in designations or []:
        for header in ((item.get("headers") or {}) or {}).values():
            canon = _canonical(header)
            if canon:
                surface.add(canon)
        # The bytes lane carries no headers map — its row_context holds
        # the same header names as per-cell field labels.
        for cell in (item.get("row_context") or []):
            canon = _canonical((cell or {}).get("field"))
            if canon:
                surface.add(canon)
        canon_sheet = _canonical(item.get("sheet"))
        if canon_sheet:
            surface.add(canon_sheet)
    if not surface:
        return criteria  # nothing to anchor against — keep as-is

    anchored: Dict[str, List[str]] = {}
    for attribute, terms in criteria.items():
        # the same alias set the matcher uses — 'organization' anchors to
        # a 'Vendor' header exactly because _matches_disambiguation would
        # match it there
        names = {
            _canonical(alias)
            for alias in _field_aliases(attribute)
        } - {""}
        names.add(_canonical(attribute))
        if names and (names & exempt or any(
                name in canon or canon in name
                for name in names for canon in surface if canon)):
            anchored[attribute] = terms
    return anchored


def _matches_disambiguation(
    evidence: Dict[str, Any], criteria: Dict[str, List[str]],
) -> bool:
    row_context = [
        item for item in (evidence.get("row_context") or [])
        if isinstance(item, dict)
    ]
    all_values = _canonical(
        " ".join([
            str(evidence.get("sheet") or ""),
            *[
                str(item.get("value") or "")
                for item in row_context
            ],
        ])
    )

    def term_matches(term: str, haystack: str) -> bool:
        canonical = _canonical(term)
        if not canonical:
            return False
        if canonical in haystack:
            return True
        tokens = [
            token for token in re.findall(r"[a-z0-9]+", term.lower())
            if len(token) >= 3
        ]
        if not tokens:
            return False
        hits = sum(token in haystack.lower() for token in tokens)
        return hits >= max(1, (len(tokens) + 1) // 2)

    for attribute, terms in criteria.items():
        if not terms:
            continue
        field_values = [
            str(item.get("value") or "")
            for item in row_context
            if any(
                _field_phrase_matches(item.get("field"), alias)
                for alias in _field_aliases(attribute)
            )
        ]
        haystack = _canonical(" ".join(field_values)) if field_values else all_values
        if not any(term_matches(term, haystack) for term in terms):
            return False
    return True


def _currency_for(
    value: Any, number_format: str, header: str
) -> Dict[str, str]:
    header_text = str(header or "")
    format_text = str(number_format or "")
    explicit = _CURRENCY_RE.search(f"{header_text} {format_text}")
    if explicit:
        token = explicit.group(0).upper()
        for code in ("CAD", "USD", "EUR", "GBP", "AUD", "NZD", "JPY", "CHF", "INR", "MXN", "BRL", "ZAR"):
            if code in token:
                return {"currency": code, "currency_hint": token}
    if "$" in format_text or "$" in header_text:
        return {"currency": "unspecified", "currency_hint": "$"}
    if "€" in format_text or "€" in header_text:
        return {"currency": "unspecified", "currency_hint": "€"}
    if "£" in format_text or "£" in header_text:
        return {"currency": "unspecified", "currency_hint": "£"}
    return {"currency": "unspecified", "currency_hint": ""}


def _fallback_artifact(
    content: bytes,
    file_name: str,
    targets: Sequence[str],
    provider: Optional[str],
    resource_id: Optional[str],
    source_metadata: Optional[Dict[str, Any]],
    error: str,
    *,
    content_hash: Optional[str] = None,
    content_hash_algorithm: str = "sha256",
    ingested_at: Optional[str] = None,
    coverage_limits: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    digest = content_hash or (hashlib.sha256(content).hexdigest() if content else None)
    return {
        "provider": provider,
        "resource_id": resource_id,
        "file_name": file_name,
        "content_hash": digest,
        "content_hash_algorithm": content_hash_algorithm if digest else None,
        "ingested_at": ingested_at,
        "sha256": hashlib.sha256(content).hexdigest() if content else None,
        "byte_length": len(content) if content else None,
        "sheets": [],
        "sheet_count": 0,
        "all_sheets_searched": False,
        "truncated": True,
        "formula_status": "unavailable",
        "coverage": {
            "requested": list(targets),
            "outcomes": [
                {
                    "target": target,
                    "status": "incomplete",
                    "reason": error,
                    "evidence": [],
                }
                for target in targets
            ],
            "complete": False,
        },
        "source_metadata": dict(source_metadata or {}),
        "coverage_limits": dict(coverage_limits or {"error": error}),
    }


# GENERIC attribute vocabulary only — ask words, function words, and
# filename words. NO domain terms (2026-09-25 review round 5: the previous
# list embedded machinery vocabulary — slitter, flanger, rotary, …).
# Domain filtering is done by the DATA: phrases must validate against the
# workbook's schema (sheet names / identity-column values) before they can
# constrain, so a descriptor like 'Roll Bender' dies on validation, not on
# a hardcoded list.
_GENERIC_ATTRIBUTE_STOPWORDS = {
    "the", "and", "for", "with", "these", "those", "this", "that",
    "find", "check", "price", "prices", "quote", "list", "no", "nos",
    "model", "item", "part", "please", "when", "does", "do", "did",
    "what", "which", "where", "how", "much", "many", "are", "is", "was",
    "were", "have", "has", "had", "all", "any", "each", "per", "into",
    "about", "give", "show", "tell", "get", "file", "files", "sheet",
    "sheets", "workbook", "spreadsheet", "excel", "table", "row", "rows",
    "column", "columns", "value", "values", "data", "in", "on", "of",
    "to", "from", "by", "at", "or", "as", "an", "a",
}
_FILENAME_BLANK_RE = re.compile(
    r"\b[A-Z0-9][A-Za-z0-9_()'\ -]*"
    r"(?:\s+[A-Z0-9][A-Za-z0-9_()'\ -]*){0,6}"
    r"\.(?:xlsx|xls|xlsm|csv|tsv|pdf|docx?|pptx?|txt|md|json)\b",
    re.IGNORECASE,
)

#: Provenance grades for attribute phrases. ``user`` phrases come from
#: the user's own ask (supplied attributes); ``inferred`` phrases come
#: from assistant answers or canvas bodies (assertions, not verified
#: evidence) and therefore require ROW-identity schema confirmation —
#: a sheet-name match alone never verifies an inferred attribute.
_ATTRIBUTE_PROVENANCES = ("user", "inferred")


def _attribute_hints_near(text: str, target: str) -> tuple:
    """(brand candidates, type tokens) from the LINE naming the target.

    Brand candidates: capitalized non-function-word runs and their
    prefixes of 1-3 words ('Roper Whitney Rotary Machine' yields
    'Roper', 'Roper Whitney', 'Roper Whitney Rotary' — schema validation
    downstream picks the meaningful one; no domain vocabulary decides).
    Type tokens: the line's remaining descriptor words (>=4 chars,
    lowercased, generic stopwords and target tokens removed) — the
    ENTITY TYPE the user supplied ('rotary machine'), used only after
    brand validation removes the brand's own words."""
    brands: List[str] = []
    types: List[str] = []
    target_tokens = set(
        t.lower() for t in re.findall(r"[A-Za-z0-9]+", str(target or ""))
    )
    cleaned = _FILENAME_BLANK_RE.sub(" ", str(text or ""))
    for line in cleaned.splitlines():
        for match in re.finditer(
            rf"(?<![A-Za-z0-9_-]){re.escape(str(target))}(?![A-Za-z0-9_-])",
            line, re.IGNORECASE,
        ):
            words = re.findall(r"[A-Za-z][A-Za-z'&.-]*", line[:match.start()])
            run: List[str] = []
            runs: List[List[str]] = []
            for word in words:
                if word[:1].isupper() and word.strip(".-").lower() not in (
                        _GENERIC_ATTRIBUTE_STOPWORDS):
                    run.append(word.strip(".-"))
                else:
                    if run:
                        runs.append(run)
                    run = []
            if run:
                runs.append(run)
            for run in runs:
                for size in (2, 3, 1):  # prefer 2-word brands
                    if len(run) >= size:
                        phrase = " ".join(run[:size])
                        if (
                            len(_canonical(phrase)) >= 4
                            and phrase not in brands
                        ):
                            brands.append(phrase)
                # ENTITY-TYPE tail: the product-name words beyond the
                # brand prefix ('Roper Whitney | Rotary Machine') —
                # positional, not vocabulary-driven. Arbitrary line words
                # ('stock', 'machines') are not type tokens.
                for word in run[2:]:
                    lowered = word.lower()
                    if (
                        len(lowered) >= 4
                        and lowered not in _GENERIC_ATTRIBUTE_STOPWORDS
                        and lowered not in target_tokens
                        and lowered not in types
                    ):
                        types.append(lowered)
    return brands[:4], types[:4]


def _target_attribute_context(
    texts: Sequence[Any], targets: Sequence[str],
) -> Dict[str, Dict[str, List[Any]]]:
    """Per-target identity hints from the objective's own words, with
    PROVENANCE (2026-09-25 review round 5): entries are ``str`` (treated
    as user-supplied — the ask itself) or ``(text, source)`` where
    source is 'user' | 'inferred' (assistant answers and canvas bodies
    are assertions, not verified evidence). Validation against the
    workbook schema happens at USE time; unvalidated phrases stay
    unused (uncertain inferred attributes remain candidates, they never
    constrain)."""
    context: Dict[str, Dict[str, List[Any]]] = {}
    for target in targets:
        brands: List[tuple] = []
        types: List[tuple] = []
        seen_b: set = set()
        for entry in texts or []:
            if isinstance(entry, tuple):
                text, source = str(entry[0] or ""), str(entry[1] or "")
            else:
                text, source = str(entry or ""), "user"
            if source not in _ATTRIBUTE_PROVENANCES:
                source = "inferred"
            b, t = _attribute_hints_near(text, target)
            for phrase in b:
                key = (re.sub(r"[^A-Z0-9]+", "", phrase.upper()), source)
                if key[0] and key not in seen_b:
                    seen_b.add(key)
                    brands.append((phrase, source))
            for token in t:
                if token and token not in [tok for tok, _s in types]:
                    types.append((token, source))
        if brands or types:
            context[str(target)] = {"brand": brands, "type": types}
    return context


def _corroborates_brand(
    evidence: Dict[str, Any], phrases: Sequence[str],
    require_row_identity: bool = False, target: str = "",
) -> bool:
    """Does this candidate row carry one of the target's identity
    phrases — canonically, with ROW IDENTITY OUTRANKING THE SHEET NAME
    (2026-09-25 review round 5: a sheet-name match must never override
    an explicit conflicting row attribute — the contract closed on
    2026-09-24 and reintroduced by the earlier sheet-first order). When
    the row carries identity-column values, ONLY those verify; the sheet
    name corroborates solely when the row has no explicit identity.
    ``require_row_identity`` (inferred-provenance phrases) always
    demands row identity — an assistant assertion never verifies on a
    sheet name alone."""
    sheet = _canonical(evidence.get("sheet"))
    target_key = _canonical(target)
    # Row identity values that merely restate the TARGET'S OWN code are
    # the entity identifier, not an attribute — only genuinely
    # conflicting attributes (some OTHER identity value) can block the
    # sheet name.
    row_values = [
        _canonical(value)
        for value in _row_identity_values(evidence)
        if _canonical(value)
        and not (target_key and (
            target_key in _canonical(value)
            or _canonical(value) in target_key))
    ]
    has_conflicting_identity = any(row_values)

    def _row_carries(brand: str) -> bool:
        return any(
            brand in value or value in brand
            for value in row_values if value
        )

    for phrase in phrases or []:
        brand = _canonical(phrase)
        if not brand:
            continue
        if require_row_identity:
            # Inferred (assistant/canvas) assertion: only ROW identity
            # verifies — the sheet name never does.
            if _row_carries(brand):
                return True
            continue
        if has_conflicting_identity:
            # An explicit conflicting row attribute outranks the sheet
            # name (contract re-closed 2026-09-25).
            if _row_carries(brand):
                return True
            continue
        if brand in sheet:
            return True
    return False


def _row_contains_type(
    evidence: Dict[str, Any], tokens: Sequence[str],
) -> bool:
    """Does the row's own text carry the user-supplied ENTITY TYPE
    ('rotary machine' vs accessory rows)? Stemmed containment over the
    row's cells and sheet name; ALL tokens must hit."""
    haystack = " ".join(
        str(item.get("value") or "")
        for item in evidence.get("row_context") or []
        if isinstance(item, dict)
    ) + " " + str(evidence.get("sheet") or "") + " " + str(
        evidence.get("value") or "")
    return all(_stem(t) in _stem(haystack.lower()) for t in tokens if t)


_RELATIONSHIP_NS = (
    "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
)

# Bounds for the streamed OOXML scan — the same spirit as
# ``core.xlsx_openpyxl_compat``: bounded memory, explicit caps, and NO silent
# truncation. A cap violation raises, and the caller then restores the legacy
# openpyxl read, so a bound can only cost time, never correctness.
MAX_OOXML_SHARED_STRINGS_BYTES = 64 * 1024 * 1024
MAX_OOXML_WORKBOOK_BYTES = 16 * 1024 * 1024
MAX_OOXML_WORKSHEET_BYTES = 256 * 1024 * 1024
MAX_OOXML_STYLES_BYTES = 64 * 1024 * 1024
MAX_OOXML_SCAN_TOTAL_BYTES = 512 * 1024 * 1024

#: ``_infer_header_map`` reads at most the first 12 rows and may extend
#: through three more; buffering 15 logical rows is enough to decide a
#: header before the rest of the worksheet is streamed.
_OOXML_HEADER_SCAN_ROWS = 15
#: The artifact reports at most 200 merged ranges per sheet (see the
#: openpyxl lane), so the streamed lane keeps the same first-200 order.
_OOXML_MAX_MERGED_RANGES = 200

_CELL_REF_RE = re.compile(r"^([A-Za-z]{1,3})(\d{1,7})$")


class _OoxmlStreamDeclined(RuntimeError):
    """The package cannot be inspected by the bounded OOXML streaming lane.

    Declining is always safe: the caller keeps the openpyxl read, so a bound
    (or an unsupported construct) costs time, never correctness.
    """


def _ooxml_local_tag(tag: Any) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _ooxml_cast_number(text: str) -> Any:
    """Same rule as ``openpyxl.worksheet._reader._cast_number``."""
    if "." in text or "E" in text or "e" in text:
        return float(text)
    return int(text)


def _ooxml_detach(parent: Any, element: Any) -> None:
    """Drop ``element`` from ``parent`` so its subtree can be freed."""
    if parent is None:
        return
    try:
        parent.remove(element)
    except ValueError:
        pass  # not a direct child of the tracked parent


def _ooxml_rich_text(element: Any) -> str:
    """Concatenated plain text of a shared/inline string element.

    Mirrors ``openpyxl.cell.text.Text.content``: the plain ``<t>`` plus the
    ``<t>`` of every rich-text ``<r>`` run; phonetic runs (``<rPh>``) are
    ignored, exactly as openpyxl ignores them.
    """
    parts: List[str] = []
    for child in element:
        tag = _ooxml_local_tag(child.tag)
        if tag == "t":
            parts.append(child.text or "")
        elif tag == "r":
            for sub in child:
                if _ooxml_local_tag(sub.tag) == "t":
                    parts.append(sub.text or "")
    return "".join(parts)


def _ooxml_iterparse(handle: Any):
    """defusedxml iterparse over one part, dangerous features forbidden.

    DTDs, entity expansion and external references are rejected outright
    rather than resolved. If defusedxml cannot be imported the scan DECLINES;
    it never falls back to the stdlib parser, which would reopen the
    DTD/entity path (same contract as ``core.xlsx_openpyxl_compat``).
    """
    try:
        from defusedxml import ElementTree as SafeET
    except Exception as exc:  # noqa: BLE001 — DECLINE; never a stdlib parse
        raise _OoxmlStreamDeclined(
            "defusedxml unavailable; OOXML scan declined "
            f"({exc})") from exc
    return SafeET.iterparse(
        handle, events=("start", "end"),
        forbid_dtd=True, forbid_entities=True, forbid_external=True,
    )


def _ooxml_open_part(
    archive: Any, name: str, limit: int, budget: Dict[str, int],
):
    """Open one zip member under its per-part cap and the scan budget.

    The declared uncompressed size is checked before the stream starts, so an
    oversized part costs nothing to reject; ``zipfile`` enforces the declared
    size while reading.
    """
    info = archive.getinfo(name)  # KeyError -> scan declines
    size = int(info.file_size or 0)
    if size > limit:
        raise _OoxmlStreamDeclined(
            f"{name} expands to {size} bytes (cap {limit}); "
            "OOXML scan declined")
    if size > budget["remaining"]:
        raise _OoxmlStreamDeclined(
            f"OOXML scan budget exhausted at {name} "
            f"({budget['remaining']} of {budget['limit']} bytes remaining); "
            "OOXML scan declined")
    budget["remaining"] -= size
    return archive.open(info, "r")


def _ooxml_shared_strings(
    archive: Any, budget: Dict[str, int], limit: int,
) -> List[str]:
    """The workbook's shared-string table, streamed and bounded.

    ``x005F_`` escaping is stripped exactly as openpyxl's
    ``read_string_table`` does, so cell text is byte-comparable with a
    ``rich_text=False`` openpyxl load.
    """
    strings: List[str] = []
    if "xl/sharedStrings.xml" not in set(archive.namelist()):
        return strings
    with _ooxml_open_part(
        archive, "xl/sharedStrings.xml", limit, budget,
    ) as handle:
        sst = None
        for event, element in _ooxml_iterparse(handle):
            if event == "start":
                if _ooxml_local_tag(element.tag) == "sst":
                    sst = element
                continue
            if _ooxml_local_tag(element.tag) == "si":
                strings.append(
                    _ooxml_rich_text(element).replace("x005F_", ""))
                _ooxml_detach(sst, element)
    return strings


def _ooxml_relationship_targets(
    archive: Any, budget: Dict[str, int], limit: int,
) -> Dict[str, tuple]:
    """``{Id: (Target, TargetMode, Type)}`` for workbook-level relationships."""
    targets: Dict[str, tuple] = {}
    with _ooxml_open_part(
        archive, "xl/_rels/workbook.xml.rels", limit, budget,
    ) as handle:
        for event, rel in _ooxml_iterparse(handle):
            if event == "start" or _ooxml_local_tag(rel.tag) != "Relationship":
                continue
            rel_id = rel.get("Id")
            if rel_id:
                targets[rel_id] = (
                    rel.get("Target", ""),
                    (rel.get("TargetMode") or "Internal").strip().lower(),
                    rel.get("Type", ""),
                )
    return targets


def _ooxml_workbook_index(
    archive: Any,
    names: set,
    rel_targets: Dict[str, tuple],
    budget: Dict[str, int],
    limit: int,
    *,
    openpyxl_paths: bool,
) -> tuple:
    """Worksheet ``(title, part)`` pairs in workbook order, plus the epoch.

    Relationship resolution is normally the lenient one the cached-value scan
    has always used. ``openpyxl_paths=True`` reproduces
    ``openpyxl.packaging.relationship.get_dependents`` exactly (relative
    targets resolve against ``xl/``, absolute targets lose their leading
    slash) so a streamed read selects precisely the sheets a full openpyxl
    load selects; that mode also drops chartsheets, which ``load_workbook``
    keeps out of ``workbook.worksheets``.

    A sheet whose relationship is external declines the scan: silently
    skipping it would report its content as absent — a silent parity break.
    """
    import posixpath

    sheets: List[tuple] = []
    seen_titles = set()
    date1904 = False
    with _ooxml_open_part(
        archive, "xl/workbook.xml", limit, budget,
    ) as handle:
        for event, element in _ooxml_iterparse(handle):
            tag = _ooxml_local_tag(element.tag)
            if tag == "workbookPr":
                if event != "start":
                    raw = (element.get("date1904") or "").strip().lower()
                    date1904 = raw in ("1", "true")
                continue
            if event == "start" or tag != "sheet":
                continue
            title = element.get("name")
            rid = element.get(f"{_RELATIONSHIP_NS}id")
            target, mode, rel_type = rel_targets.get(rid) or ("", "", "")
            if not (title and target):
                continue
            if mode != "internal":
                raise _OoxmlStreamDeclined(
                    f"sheet {title!r} uses a TargetMode={mode!r} "
                    "relationship; external references are forbidden — "
                    "OOXML scan declined")
            if openpyxl_paths:
                if "chartsheet" in (rel_type or "").lower():
                    continue
                if target.startswith("/"):
                    part = target[1:]
                else:
                    part = posixpath.normpath(posixpath.join("xl", target))
            else:
                if target.startswith("/"):
                    part = posixpath.normpath(target.lstrip("/"))
                elif not target.startswith("xl/"):
                    part = posixpath.normpath(f"xl/{target}")
                else:
                    part = posixpath.normpath(target)
                if ".." in part.split("/"):
                    continue
            if part not in names:
                continue  # inert: never a member of this package
            if openpyxl_paths and title in seen_titles:
                # openpyxl de-duplicates worksheet titles by renaming; a
                # streamed read cannot reproduce that renaming faithfully.
                raise _OoxmlStreamDeclined(
                    f"duplicate worksheet title {title!r}; OOXML scan "
                    "declined")
            seen_titles.add(title)
            sheets.append((title, part))
    return sheets, date1904


def _ooxml_number_formats(
    archive: Any, budget: Dict[str, int], limit: int,
) -> tuple:
    """``(formats, date_styles, timedelta_styles)`` from ``xl/styles.xml``.

    Reproduces ``openpyxl.styles.stylesheet.Stylesheet._normalise_numbers``
    and the ``NumberFormatDescriptor`` lookup: custom format codes are
    re-based onto the builtin table when they equal a builtin code, otherwise
    indexed at 164+N in first-seen order. Numeric cells are converted to
    dates/times by STYLE INDEX, exactly as openpyxl's cell parser does, so the
    same serial becomes the same ``datetime``.
    """
    if "xl/styles.xml" not in set(archive.namelist()):
        return ["General"], set(), set()
    from openpyxl.styles.numbers import (
        BUILTIN_FORMATS,
        BUILTIN_FORMATS_MAX_SIZE,
        BUILTIN_FORMATS_REVERSE,
        is_date_format,
        is_timedelta_format,
    )

    custom: Dict[int, str] = {}
    xf_ids: List[Any] = []
    container = None
    with _ooxml_open_part(
        archive, "xl/styles.xml", limit, budget,
    ) as handle:
        for event, element in _ooxml_iterparse(handle):
            tag = _ooxml_local_tag(element.tag)
            if event == "start":
                if tag in ("numFmts", "cellStyleXfs", "cellXfs", "dxfs"):
                    container = tag
                continue
            if tag == "numFmt" and container == "numFmts":
                try:
                    custom[int(element.get("numFmtId"))] = (
                        element.get("formatCode") or "")
                except (TypeError, ValueError):
                    raise _OoxmlStreamDeclined(
                        "invalid numFmtId in stylesheet; OOXML scan declined")
            elif tag == "xf" and container == "cellXfs":
                xf_ids.append(element.get("numFmtId"))
            elif tag == container:
                container = None
    if not xf_ids:
        return ["General"], set(), set()

    external_formats: List[str] = []
    number_formats: List[str] = []
    date_formats = set()
    timedelta_formats = set()
    for raw in xf_ids:
        try:
            num_fmt_id = 0 if raw in (None, "") else int(raw)
        except (TypeError, ValueError):
            raise _OoxmlStreamDeclined(
                "invalid cellXfs numFmtId; OOXML scan declined")
        code = custom.get(num_fmt_id)
        if code is not None:
            if code in BUILTIN_FORMATS_REVERSE:
                num_fmt_id = BUILTIN_FORMATS_REVERSE[code]
            else:
                if code not in external_formats:
                    external_formats.append(code)
                num_fmt_id = (
                    external_formats.index(code) + BUILTIN_FORMATS_MAX_SIZE)
        if num_fmt_id < BUILTIN_FORMATS_MAX_SIZE:
            fmt = BUILTIN_FORMATS.get(num_fmt_id, "General")
        else:
            offset = num_fmt_id - BUILTIN_FORMATS_MAX_SIZE
            if offset >= len(external_formats):
                raise _OoxmlStreamDeclined(
                    "cellXfs references an undefined number format; OOXML "
                    "scan declined")
            fmt = external_formats[offset]
        number_formats.append(fmt)
        index = len(number_formats) - 1
        if is_date_format(fmt):
            date_formats.add(index)
        if is_timedelta_format(fmt):
            timedelta_formats.add(index)
    return number_formats, date_formats, timedelta_formats


def _ooxml_cached_value_map(content: bytes) -> Dict[str, Dict[str, tuple]]:
    """Cached FORMULA results read straight from the OOXML package.

    The structured reader needs each formula cell's last computed value — the
    value ``openpyxl.load_workbook(..., data_only=True)`` returns — but a
    second full workbook load doubles the parse cost of an exact-file
    inspection (issue #620: 157.52s for 46 sheets). The package already
    carries those values as ``<c><f>…</f><v>…</v></c>``, so this helper reads
    them straight from the package, in the same spirit as
    ``core.formula_engine._raw_xml_grid`` and the raw scanners in
    ``core.sheet_dataset_service`` — but preserving the ``<v>`` cell TYPE,
    which the string-only scanners drop.

    Decoding mirrors ``openpyxl.worksheet._reader.WorkSheetParser.parse_cell``
    with ``data_only=True``: shared-string indices, booleans, literal strings,
    error literals, ISO dates and numeric casting. Date-formatted serials are
    returned as ``("n", number)``; the caller converts them with the formula
    workbook's own epoch/number format, exactly as openpyxl does when it
    resolves the style's date format.

    Returns ``{sheet_title: {coordinate: (kind, value)}}``. Only cells that
    carry BOTH an ``<f>`` element and a non-empty ``<v>`` are included — this
    map answers the formula-cache question and nothing else, so it stays
    small even for large workbooks.

    Security and resource bounds (2026-11-12 hardening of issue #620):

    * PARSING IS DEFUSEDXML-ONLY (``_ooxml_iterparse``). Every part is parsed
      through ``defusedxml.ElementTree`` with ``forbid_dtd``,
      ``forbid_entities`` and ``forbid_external`` all set. If defusedxml
      cannot be imported the scan DECLINES (raises); it never falls back to
      the stdlib parser.
    * WORKSHEET PARTS ARE STREAMED. No part is materialised as a tree:
      cells are read from their own end event (so ``<f>``/``<v>`` text is
      still intact), then each cell is pruned from its row and cleared, and
      each completed row is pruned from ``sheetData``. Peak memory stays
      proportional to one row plus the worksheet's small framing elements,
      never to the part size.
    * EVERY PART IS BOUNDED (``_ooxml_open_part``). Per-part byte caps and a
      total scan budget are checked BEFORE a part is opened (from the zip's
      declared uncompressed size, which ``zipfile`` enforces on read). A cap
      violation raises; the scan never returns truncated results.
    * EXTERNAL RELATIONSHIPS ARE FORBIDDEN (``_ooxml_workbook_index``). A
      sheet whose workbook relationship carries ``TargetMode="External"``
      declines the scan; relationships no sheet references (for example an
      external hyperlink entry) are ignored and cannot change the map.
    * A shared-string index outside the table declines the scan rather than
      returning a wrong or silently wrapped value.

    Raises whenever the package cannot be scanned safely and completely; the
    caller then falls back to the legacy second openpyxl load rather than
    silently dropping cached values.
    """
    budget = {
        "remaining": MAX_OOXML_SCAN_TOTAL_BYTES,
        "limit": MAX_OOXML_SCAN_TOTAL_BYTES,
    }
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = set(archive.namelist())
        shared_strings = _ooxml_shared_strings(
            archive, budget, MAX_OOXML_SHARED_STRINGS_BYTES)
        rel_targets = _ooxml_relationship_targets(
            archive, budget, MAX_OOXML_WORKBOOK_BYTES)
        sheet_parts, _date1904 = _ooxml_workbook_index(
            archive, names, rel_targets, budget, MAX_OOXML_WORKBOOK_BYTES,
            openpyxl_paths=False)

        cached: Dict[str, Dict[str, tuple]] = {}
        for title, part in sheet_parts:
            values: Dict[str, tuple] = {}
            with _ooxml_open_part(
                archive, part, MAX_OOXML_WORKSHEET_BYTES, budget,
            ) as handle:
                row = None
                sheet_data = None
                for event, element in _ooxml_iterparse(handle):
                    tag = _ooxml_local_tag(element.tag)
                    if event == "start":
                        if tag == "row":
                            row = element
                        elif tag == "sheetData":
                            sheet_data = element
                        continue
                    if tag == "c":
                        # The cell's <f>/<v> children are complete and
                        # intact at its end event.
                        ref = (element.get("r") or "").upper()
                        if ref:
                            has_formula = False
                            raw = None
                            for child in element:
                                child_tag = _ooxml_local_tag(child.tag)
                                if child_tag == "f":
                                    has_formula = True
                                elif child_tag == "v":
                                    raw = child.text
                            if has_formula and raw not in (None, ""):
                                cell_type = element.get("t") or "n"
                                if cell_type == "s":
                                    try:
                                        index = int(raw)
                                    except ValueError:
                                        values[ref] = ("s", raw)
                                    else:
                                        if not 0 <= index < len(shared_strings):
                                            # A negative index would
                                            # silently wrap and an
                                            # out-of-range one is a
                                            # fabricated value; openpyxl's
                                            # own loader errors on this,
                                            # so decline and let the
                                            # legacy load decide.
                                            raise _OoxmlStreamDeclined(
                                                f"shared string index "
                                                f"{index} out of range; "
                                                "OOXML scan declined")
                                        values[ref] = (
                                            "s", shared_strings[index])
                                elif cell_type == "b":
                                    try:
                                        values[ref] = ("b", bool(int(raw)))
                                    except ValueError:
                                        values[ref] = ("s", raw)
                                elif cell_type == "e":
                                    values[ref] = ("e", raw)
                                elif cell_type == "str":
                                    values[ref] = ("s", raw)
                                elif cell_type == "d":
                                    try:
                                        from openpyxl.utils.datetime \
                                            import from_ISO8601

                                        values[ref] = (
                                            "d", from_ISO8601(raw))
                                    except Exception:  # noqa: BLE001
                                        values[ref] = ("s", raw)
                                else:
                                    try:
                                        values[ref] = (
                                            "n", _ooxml_cast_number(raw))
                                    except (TypeError, ValueError):
                                        values[ref] = ("s", raw)
                    if tag == "c":
                        # Release the consumed cell regardless of whether
                        # it contributed a cached value.
                        _ooxml_detach(row, element)
                        element.clear()
                    elif tag == "row":
                        if row is element:
                            row = None
                        _ooxml_detach(sheet_data, element)
                    elif tag == "sheetData":
                        element.clear()
            cached[title] = values
        return cached


class _StreamedCell:
    """The subset of ``openpyxl.cell.cell.Cell`` row evaluation reads."""

    __slots__ = ("row", "column", "coordinate", "value", "number_format")

    def __init__(
        self, row: int, column: int, coordinate: str, value: Any,
        number_format: str,
    ) -> None:
        self.row = row
        self.column = column
        self.coordinate = coordinate
        self.value = value
        self.number_format = number_format


def _ooxml_blank_cell(row: int, column: int) -> _StreamedCell:
    """The empty cell openpyxl materialises for a gap in a row."""
    return _StreamedCell(
        row, column, f"{_column_letter(column)}{row}", None, "General")


def _ooxml_cell_ref(ref: str) -> tuple:
    match = _CELL_REF_RE.match(str(ref or "").strip())
    if not match:
        raise _OoxmlStreamDeclined(
            f"invalid cell reference {ref!r}; OOXML scan declined")
    return int(match.group(2)), _col_index(match.group(1).upper())


def _ooxml_style_id(element: Any) -> int:
    raw = element.get("s")
    if raw in (None, ""):
        return 0
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise _OoxmlStreamDeclined(
            f"invalid style index {raw!r}; OOXML scan declined")


@lru_cache(maxsize=1)
def _openpyxl_value_helpers() -> tuple:
    """Lazily-bound openpyxl converters (one import, reused per cell)."""
    from openpyxl.formula.translate import Translator
    from openpyxl.utils.datetime import from_ISO8601, from_excel

    return from_excel, from_ISO8601, Translator


def _ooxml_cell_value(
    element: Any,
    *,
    coordinate: str,
    style_id: int,
    shared_strings: Sequence[str],
    number_formats: Sequence[str],
    date_formats: set,
    timedelta_formats: set,
    epoch: Any,
    shared_formulae: Dict[str, Any],
    value_helpers: tuple,
) -> Any:
    """One cell's ``data_only=False`` value, exactly as openpyxl parses it.

    Formula cells carry ``"=" + text`` (shared-formula followers are
    translated, as openpyxl's parser does). Literal cells apply the same
    shared-string / boolean / error / ISO-date / numeric casting, including
    the style-driven serial-to-date conversion.
    """
    from_excel, from_ISO8601, translator_cls = value_helpers

    data_type = element.get("t") or "n"
    formula = None
    raw = None
    inline = None
    for child in element:
        tag = _ooxml_local_tag(child.tag)
        if tag == "f":
            formula = child
        elif tag == "v":
            raw = child.text
        elif tag == "is":
            inline = child
    raw = raw or None

    if formula is not None:
        text = "="
        if formula.text is not None:
            text += formula.text
        formula_type = formula.get("t")
        if formula_type in ("array", "dataTable"):
            # openpyxl returns ArrayFormula/DataTableFormula objects here,
            # which no consumer of this artifact can interpret as a cell
            # value. Decline rather than fabricate a string form.
            raise _OoxmlStreamDeclined(
                f"{formula_type} formula at {coordinate}; OOXML scan "
                "declined")
        if formula_type == "shared":
            key = formula.get("si")
            translator = shared_formulae.get(key)
            if translator is not None:
                text = translator.translate_formula(coordinate)
            elif text != "=":
                shared_formulae[key] = translator_cls(text, coordinate)
        return text

    if data_type == "n":
        if raw is None:
            return None
        value = _ooxml_cast_number(raw)
        if style_id in date_formats:
            try:
                value = from_excel(
                    value, epoch, timedelta=style_id in timedelta_formats)
            except (OverflowError, ValueError):
                value = "#VALUE!"
        return value
    if data_type == "s":
        if raw is None:
            return None
        try:
            index = int(raw)
        except ValueError:
            raise _OoxmlStreamDeclined(
                f"invalid shared-string index {raw!r}; OOXML scan declined")
        if not 0 <= index < len(shared_strings):
            raise _OoxmlStreamDeclined(
                f"shared string index {index} out of range; OOXML scan "
                "declined")
        return shared_strings[index]
    if data_type == "b":
        if raw is None:
            return None
        return bool(int(raw))
    if data_type == "str":
        return raw
    if data_type == "e":
        return raw
    if data_type == "d":
        if raw is None:
            return None
        return from_ISO8601(raw)
    if data_type == "inlineStr":
        return _ooxml_rich_text(inline) if inline is not None else None
    return raw


def _ooxml_worksheet_rows(
    archive: Any,
    part: str,
    *,
    shared_strings: Sequence[str],
    number_formats: Sequence[str],
    date_formats: set,
    timedelta_formats: set,
    epoch: Any,
    budget: Dict[str, int],
    worksheet_cap: int,
    stats: Dict[str, Any],
):
    """Yield a worksheet's logical rows, one bounded row at a time.

    Each yielded row is a list of ``_StreamedCell`` in column order, matching
    ``openpyxl.worksheet.worksheet.Worksheet.iter_rows``. Leading row gaps are
    yielded as empty rows while the header window is open so
    ``_infer_header_map`` sees the same row indexes it sees after a full
    openpyxl load. ``stats`` receives ``max_row``/``max_column`` (including
    the cells a merged range materialises, exactly as openpyxl's merge
    cleaning does) and the first 200 merged ranges.
    """
    value_helpers = _openpyxl_value_helpers()
    row_counter = 0
    emitted = 0
    shared_formulae: Dict[str, Any] = {}
    with _ooxml_open_part(
        archive, part, worksheet_cap, budget,
    ) as handle:
        row_element = None
        sheet_data = None
        in_sheet_data = False
        cells: Dict[int, _StreamedCell] = {}
        current_row = 0
        for event, element in _ooxml_iterparse(handle):
            tag = _ooxml_local_tag(element.tag)
            if event == "start":
                if tag == "sheetData":
                    sheet_data = element
                    in_sheet_data = True
                elif tag == "row" and in_sheet_data:
                    raw = (element.get("r") or "").strip()
                    if raw:
                        try:
                            row_counter = int(raw)
                        except ValueError:
                            try:
                                numeric = float(raw)
                            except ValueError:
                                raise _OoxmlStreamDeclined(
                                    f"invalid row number {raw!r}; OOXML scan "
                                    "declined")
                            if not numeric.is_integer():
                                raise _OoxmlStreamDeclined(
                                    f"invalid row number {raw!r}; OOXML scan "
                                    "declined")
                            row_counter = int(numeric)
                    else:
                        row_counter += 1
                    while (
                        emitted < _OOXML_HEADER_SCAN_ROWS
                        and emitted + 1 < row_counter
                    ):
                        emitted += 1
                        yield []
                    current_row = row_counter
                    cells = {}
                    row_element = element
                continue

            if tag == "mergeCell":
                ref = (element.get("ref") or "").strip().upper()
                if ref:
                    if not _MERGED_RANGE_RE.match(ref):
                        raise _OoxmlStreamDeclined(
                            f"unsupported merged range {ref!r}; OOXML scan "
                            "declined")
                    if len(stats["merged_ranges"]) < _OOXML_MAX_MERGED_RANGES:
                        stats["merged_ranges"].append(ref)
                continue

            if tag == "c" and in_sheet_data and row_element is not None:
                raw_ref = element.get("r")
                if raw_ref:
                    cell_row, column = _ooxml_cell_ref(raw_ref)
                    if cell_row != current_row:
                        raise _OoxmlStreamDeclined(
                            f"cell {raw_ref!r} outside its row {current_row}; "
                            "OOXML scan declined")
                    coordinate = str(raw_ref).strip().upper()
                else:
                    column = len(cells) + 1
                    coordinate = f"{_column_letter(column)}{current_row}"
                style_id = _ooxml_style_id(element)
                if style_id >= len(number_formats):
                    raise _OoxmlStreamDeclined(
                        f"cell {coordinate} references undefined style "
                        f"{style_id}; OOXML scan declined")
                value = _ooxml_cell_value(
                    element,
                    coordinate=coordinate,
                    style_id=style_id,
                    shared_strings=shared_strings,
                    number_formats=number_formats,
                    date_formats=date_formats,
                    timedelta_formats=timedelta_formats,
                    epoch=epoch,
                    shared_formulae=shared_formulae,
                    value_helpers=value_helpers,
                )
                cells[column] = _StreamedCell(
                    current_row, column, coordinate, value,
                    number_formats[style_id])
                stats["max_row"] = max(stats["max_row"], current_row)
                stats["max_column"] = max(stats["max_column"], column)
                _ooxml_detach(row_element, element)
                element.clear()
                continue

            if tag == "row":
                if row_element is element:
                    ordered = [cells[column] for column in sorted(cells)]
                    row_element = None
                    cells = {}
                    emitted += 1
                    yield ordered
                    _ooxml_detach(sheet_data, element)
                    element.clear()
                continue

            if tag == "sheetData":
                in_sheet_data = False
                sheet_data = None
                element.clear()


def _decode_ooxml_cached_value(
    entry: tuple, number_format: Optional[str], epoch: Any,
) -> Any:
    """Typed cached value for a formula cell (``data_only=True`` equivalent).

    Openpyxl resolves a numeric cached value through the CELL's number
    format: a date format turns the serial into a date/datetime, a timedelta
    format into a duration, and anything else stays a number. The formula
    workbook already carries that format (the second load did not add
    information here), so only the serial conversion is applied.
    """
    kind, value = entry
    if kind != "n":
        return value
    from openpyxl.styles.numbers import is_date_format, is_timedelta_format

    if not is_date_format(number_format):
        return value
    from openpyxl.utils.datetime import WINDOWS_EPOCH, from_excel

    try:
        return from_excel(
            value,
            epoch if epoch is not None else WINDOWS_EPOCH,
            timedelta=is_timedelta_format(number_format),
        )
    except (OverflowError, ValueError):
        return "#VALUE!"


def _buffered_rows(rows, limit: int = _OOXML_HEADER_SCAN_ROWS) -> list:
    """The first ``limit`` rows, enough for ``_infer_header_map``."""
    head: List[Any] = []
    for row in rows:
        head.append(row)
        if len(head) >= limit:
            break
    return head


def _sheet_field_context(
    header_map: Dict[int, str],
    attributes: Sequence[str],
    requested_fields: Sequence[str],
) -> tuple:
    """Header-derived selection shared by the openpyxl and streamed lanes."""
    header_columns = sorted(header_map)
    first_header_column = header_columns[0] if header_columns else None
    header_descriptors = _column_descriptors(
        [header_map[column] for column in header_columns],
        positions=[column - 1 for column in header_columns],
    )
    field_selection = _select_value_columns(
        header_descriptors,
        attributes or (),
        requested_fields or (),
    )
    selected_columns = field_selection["selected"]
    # STRUCTURED field ambiguity (2026-09-24 review): the gross/net
    # distinction lives in the outcome DATA, not only the render.
    field_ambiguity_map: Dict[str, List[str]] = {}
    for _amb in field_selection.get("ambiguous_fields") or []:
        _cols = [
            str(d.get("label") or "")
            for d in selected_columns
            if _stem(str(_amb)) in _stem(str(d.get("label") or ""))
            or _stem(str(d.get("label") or "")) in _stem(str(_amb))
        ]
        if len(_cols) >= 2:
            field_ambiguity_map[str(_amb)] = _cols
    _ambiguous_labels = {
        label
        for _cols in field_ambiguity_map.values()
        for label in _cols
    }
    return (
        first_header_column,
        field_selection,
        field_ambiguity_map,
        _ambiguous_labels,
    )


def _evaluate_sheet_rows(
    *,
    sheet_title: str,
    rows: Any,
    header_map: Dict[int, str],
    header_rows: List[int],
    field_selection: Dict[str, Any],
    selected_columns: Sequence[Dict[str, Any]],
    field_ambiguity_map: Dict[str, List[str]],
    ambiguous_labels: set,
    first_header_column: Optional[int],
    requested: Sequence[str],
    target_matchers: Sequence[tuple],
    alias_matchers: Sequence[tuple],
    cached_value_fn: Any,
    evidence: Dict[str, List[Dict[str, Any]]],
    formula_states: List[str],
) -> None:
    """Evaluate one sheet's rows, identically for every read lane.

    ``rows`` is an iterable of rows of cell-like objects exposing ``value``,
    ``column``, ``coordinate``, ``row`` and ``number_format`` — an openpyxl
    ``Worksheet.iter_rows()`` row in the legacy lane, a streamed row in the
    bounded lane. Collects evidence (capped) and formula states; the caller
    owns memory of anything else.
    """
    for row in rows:
        row_number = row[0].row if row else 0
        by_column = {cell.column: cell for cell in row}
        row_values = [
            {
                "cell": cell.coordinate,
                "value": _cell_text(cell.value),
                "field": header_map.get(cell.column, ""),
            }
            for cell in row if _cell_text(cell.value)
        ]
        for cell in row:
            value = cell.value
            text = _cell_text(value)
            if not text:
                continue
            is_formula = isinstance(value, str) and value.startswith("=")
            if is_formula:
                cached = cached_value_fn(
                    sheet_title, cell.coordinate, cell.number_format)
                formula_state = "cached" if cached is not None else "unavailable"
                formula_states.append(formula_state)
            else:
                formula_state = "literal"
            _target_hits: List[tuple] = [
                (target, None)
                for target, patterns in target_matchers
                if _patterns_match(text, patterns)
            ]
            for alias, alias_targets, patterns in alias_matchers:
                if not _patterns_match(text, patterns):
                    continue
                for target in alias_targets:
                    if any(
                        _canonical(target) == _canonical(direct)
                        for direct, _ in _target_hits
                    ):
                        continue
                    if _alias_head_corroborated(
                        target, alias, text, sheet_title, *row_values
                    ):
                        _target_hits.append((target, alias))
            for target, matched_alias in _target_hits:
                values: List[Dict[str, Any]] = []
                for descriptor in selected_columns:
                    column = int(descriptor["position"]) + 1
                    label = str(descriptor.get("label") or "")
                    source_cell = by_column.get(column)
                    if source_cell is None:
                        # openpyxl materialises the gap as an empty cell; the
                        # streamed lane does the same on demand.
                        source_cell = _ooxml_blank_cell(row_number, column)
                    source_value = source_cell.value
                    source_is_formula = (
                        isinstance(source_value, str)
                        and source_value.startswith("="))
                    cached_value = (
                        cached_value_fn(
                            sheet_title, source_cell.coordinate,
                            source_cell.number_format)
                        if source_is_formula else None)
                    display_value = (
                        cached_value if source_is_formula else source_value)
                    values.append({
                        "cell": source_cell.coordinate,
                        "value": _cell_text(display_value),
                        "column": label,
                        "field": label,
                        "unit": descriptor.get("unit"),
                        "price_basis": _cell_text(label),
                        **_currency_for(
                            display_value, source_cell.number_format, label
                        ),
                        "formula_state": (
                            "cached" if source_is_formula
                            and cached_value is not None else "literal"
                        ),
                    })
                if len(evidence[target]) < _TARGET_EVIDENCE_CAP:
                    for _v in values:
                        _v["field_ambiguous"] = (
                            str(_v.get("column") or "") in ambiguous_labels
                        )
                    evidence[target].append({
                        "field_ambiguities": dict(field_ambiguity_map),
                        "sheet": sheet_title,
                        "row": row_number,
                        "cell": cell.coordinate,
                        "value": text,
                        "column": header_map.get(cell.column, ""),
                        "matched_alias": matched_alias,
                        "designation": _is_designation_match(
                            text, header_map.get(cell.column, ""),
                            first_data_column=(
                                cell.column == first_header_column)),
                        "formula": value if is_formula else None,
                        "formula_state": formula_state,
                        "row_context": row_values[:40],
                        "field_selection": field_selection,
                        "values": values,
                        "prices": values,
                    })


def _streamed_cached_value(
    cached_values: Dict[str, Dict[str, tuple]],
    sheet_title: str,
    epoch: Any,
):
    """``_cached_value`` over the streamed OOXML map for one sheet."""
    values = cached_values.get(sheet_title) or {}

    def cached_value(
        _sheet_title: str, coordinate: str,
        number_format: Optional[str] = None,
    ) -> Any:
        entry = values.get(str(coordinate or "").upper())
        if entry is None:
            return None
        return _decode_ooxml_cached_value(entry, number_format, epoch)

    return cached_value


def _extend_stream_stats_with_merges(stats: Dict[str, Any]) -> None:
    """Merged ranges materialise cells in openpyxl, extending its bounds."""
    for raw in stats.get("merged_ranges") or []:
        match = _MERGED_RANGE_RE.match(str(raw or "").strip().upper())
        if not match:
            continue
        stats["max_row"] = max(
            stats["max_row"], int(match.group(2)), int(match.group(4)))
        stats["max_column"] = max(
            stats["max_column"],
            _col_index(match.group(1)), _col_index(match.group(3)))


def _inspect_targeted_streaming(
    content: bytes,
    *,
    file_name: str,
    query: str,
    requested: Sequence[str],
    criteria: Dict[str, Any],
    alias_map: Dict[str, List[str]],
    target_attributes: Dict[str, Any],
    attributes: Sequence[str],
    requested_fields: Sequence[str],
    provider: Optional[str],
    resource_id: Optional[str],
    source_metadata: Optional[Dict[str, Any]],
    ingested_at: Optional[str],
    disambiguation: Optional[Dict[str, Any]],
    content_hash: str,
) -> Dict[str, Any]:
    """Targeted workbook inspection without a full in-memory workbook load.

    Nothing here is materialised per workbook: the cached formula values are
    the hardened OOXML scan's small map, shared strings are bounded by
    ``MAX_OOXML_SHARED_STRINGS_BYTES``, styles are a format-code list, and
    each worksheet is consumed one row at a time. Rows are evaluated by
    ``_evaluate_sheet_rows`` — the same function the openpyxl lane uses — so
    matches, ambiguity, designation anchoring, field selection/ambiguity,
    cell lineage, cached formula values and merged-range metadata keep their
    existing meaning.

    Raises ``_OoxmlStreamDeclined`` (or any parser error) when the package
    cannot be read faithfully; the caller then uses the openpyxl lane.
    """
    from openpyxl.utils.datetime import MAC_EPOCH, WINDOWS_EPOCH

    # The hardened cached-value scan is the SAME entry point the openpyxl
    # lane uses, so every bound and decline contract (defusedxml-only,
    # per-part caps, external relationships, shared-string indices) applies
    # to a targeted read too.
    cached_values = _ooxml_cached_value_map(content)

    evidence: Dict[str, List[Dict[str, Any]]] = {
        target: [] for target in requested
    }
    sheets: List[Dict[str, Any]] = []
    formula_states: List[str] = []
    target_matchers = _target_match_matchers(requested)
    alias_matchers = _alias_match_matchers(alias_map)
    budget = {
        "remaining": MAX_OOXML_SCAN_TOTAL_BYTES,
        "limit": MAX_OOXML_SCAN_TOTAL_BYTES,
    }

    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = set(archive.namelist())
        shared_strings = _ooxml_shared_strings(
            archive, budget, MAX_OOXML_SHARED_STRINGS_BYTES)
        rel_targets = _ooxml_relationship_targets(
            archive, budget, MAX_OOXML_WORKBOOK_BYTES)
        sheet_parts, date1904 = _ooxml_workbook_index(
            archive, names, rel_targets, budget, MAX_OOXML_WORKBOOK_BYTES,
            openpyxl_paths=True)
        number_formats, date_formats, timedelta_formats = (
            _ooxml_number_formats(
                archive, budget, MAX_OOXML_STYLES_BYTES))
        epoch = MAC_EPOCH if date1904 else WINDOWS_EPOCH

        for title, part in sheet_parts:
            stats: Dict[str, Any] = {
                "max_row": 0, "max_column": 0, "merged_ranges": [],
            }
            rows = _ooxml_worksheet_rows(
                archive, part,
                shared_strings=shared_strings,
                number_formats=number_formats,
                date_formats=date_formats,
                timedelta_formats=timedelta_formats,
                epoch=epoch,
                budget=budget,
                worksheet_cap=MAX_OOXML_WORKSHEET_BYTES,
                stats=stats,
            )
            head = _buffered_rows(rows)
            header_map, header_rows = _infer_header_map(head)
            (
                first_header_column,
                field_selection,
                field_ambiguity_map,
                ambiguous_labels,
            ) = _sheet_field_context(
                header_map, attributes, requested_fields)
            _evaluate_sheet_rows(
                sheet_title=title,
                rows=chain(head, rows),
                header_map=header_map,
                header_rows=header_rows,
                field_selection=field_selection,
                selected_columns=field_selection["selected"],
                field_ambiguity_map=field_ambiguity_map,
                ambiguous_labels=ambiguous_labels,
                first_header_column=first_header_column,
                requested=requested,
                target_matchers=target_matchers,
                alias_matchers=alias_matchers,
                cached_value_fn=_streamed_cached_value(
                    cached_values, title, epoch),
                evidence=evidence,
                formula_states=formula_states,
            )
            _extend_stream_stats_with_merges(stats)
            sheets.append({
                "name": title,
                "max_row": int(max(stats["max_row"], 1)),
                "max_column": int(max(stats["max_column"], 1)),
                "header_rows": header_rows,
                "headers": {
                    str(column): name
                    for column, name in header_map.items()
                },
                "field_selection": field_selection,
                "merged_ranges": list(stats["merged_ranges"]),
                "searched": True,
            })

    return _artifact_from_evidence(
        content_hash=content_hash,
        byte_length=len(content),
        file_name=file_name,
        query=query,
        provider=provider,
        resource_id=resource_id,
        source_metadata=source_metadata,
        ingested_at=ingested_at,
        requested=requested,
        criteria=criteria,
        target_attributes=target_attributes,
        attributes=attributes,
        disambiguation=disambiguation,
        evidence=evidence,
        sheets=sheets,
        formula_states=formula_states,
    )


def _normalize_row_marker(value: Any) -> Optional[int]:
    """Return a positive integral physical-row marker, or None.

    Parquet materialization (notably pandas 2.0 nullable/float round-trips)
    can surface an integer row as a float or a numpy scalar. Only finite,
    positive, integral markers normalize; missing, fractional, non-finite
    and boolean values return None so nothing is guessed.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        if re.fullmatch(r"[0-9]+", value):
            number = int(value)
            return number if number > 0 else None
        return None
    if type(value).__name__ in {"bool", "bool_"}:
        return None
    try:
        number = operator.index(value)
    except (TypeError, ValueError):
        pass
    else:
        return number if number > 0 else None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(numeric) or numeric <= 0 or not numeric.is_integer():
        return None
    return int(numeric)


def _row_identity_key(
    item: Any, provenance: Optional[Dict[int, Any]] = None,
) -> Optional[tuple]:
    if not isinstance(item, dict):
        return None
    sheet = str(item.get("sheet") or "").strip().lower()
    row = _normalize_row_marker(item.get("row"))
    if not sheet or row is None:
        return None
    source = provenance.get(id(item)) if provenance is not None else None
    return (source, sheet, row)


def _distinct_row_count(
    items: Sequence[Any], provenance: Optional[Dict[int, Any]] = None,
) -> int:
    keys = set()
    for item in items:
        key = _row_identity_key(item, provenance)
        keys.add(key if key is not None else ("unidentified", id(item)))
    return len(keys)


def _deduplicate_row_designations(
    designations: Sequence[Dict[str, Any]],
    *,
    provenance: Optional[Dict[int, Any]] = None,
    binding: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Collapse repeated identity-cell matches of ONE physical row.

    ``designations`` is already in the caller's filtered/ranked order, so
    the first equivalent match represents the row (an exact value already
    precedes fragments). Only the user-bound anchor cell may replace it.
    Candidates without a valid physical sheet/row, or differing in row
    evidence, matched alias or source entry, stay distinct.
    """
    if len(designations) < 2:
        return list(designations)
    binding = binding if isinstance(binding, dict) else {}
    anchor_sheet = str(binding.get("sheet") or "").strip().lower()
    anchor_row = _normalize_row_marker(binding.get("row"))
    anchor_cell = next((
        str(cell or "").strip().upper()
        for cell in binding.get("identity_cells") or ()
        if str(cell or "").strip()
    ), "")
    evidence_fields = (
        ("row_context", []),
        ("field_selection", {}),
        ("field_ambiguities", {}),
        ("headers", {}),
        ("row_formulas", {}),
    )
    kept: List[Dict[str, Any]] = []
    for item in designations:
        if not isinstance(item, dict):
            kept.append(item)
            continue
        sheet = str(item.get("sheet") or "").strip().lower()
        row = _normalize_row_marker(item.get("row"))
        if (
            not sheet
            or row is None
            or not item.get("designation")
        ):
            kept.append(item)
            continue
        source = provenance.get(id(item)) if provenance is not None else None
        alias = str(item.get("matched_alias") or "").strip().casefold()
        values = item.get("values")
        if values is None:
            values = item.get("prices")
        duplicate = next((
            index for index, other in enumerate(kept)
            if isinstance(other, dict)
            and other.get("designation")
            and str(other.get("sheet") or "").strip().lower() == sheet
            and _normalize_row_marker(other.get("row")) == row
            and str(other.get("matched_alias") or "").strip().casefold()
            == alias
            and (
                provenance.get(id(other)) if provenance is not None
                else None
            ) == source
            and (
                other.get("values") if other.get("values") is not None
                else other.get("prices")
            ) == values
            and all(
                (other.get(key) or empty) == (item.get(key) or empty)
                for key, empty in evidence_fields
            )
        ), None)
        if duplicate is None:
            kept.append(item)
        elif (
            sheet == anchor_sheet
            and row == anchor_row
            and str(item.get("cell") or "").strip().upper() == anchor_cell
        ):
            kept[duplicate] = item
    return kept


def _artifact_from_evidence(
    *,
    content_hash: str,
    byte_length: int,
    file_name: str,
    query: str,
    provider: Optional[str],
    resource_id: Optional[str],
    source_metadata: Optional[Dict[str, Any]],
    ingested_at: Optional[str],
    requested: Sequence[str],
    criteria: Dict[str, Any],
    target_attributes: Dict[str, Any],
    attributes: Sequence[str],
    disambiguation: Optional[Dict[str, Any]],
    evidence: Dict[str, List[Dict[str, Any]]],
    sheets: List[Dict[str, Any]],
    formula_states: List[str],
) -> Dict[str, Any]:
    """Derive the artifact (statuses, ambiguity, notes) from collected rows.

    Shared by every read lane so a streamed read and an openpyxl read answer
    from identical evidence in identical ways.
    """
    outcomes: List[Dict[str, Any]] = []
    # RESOLVED-ROW BINDINGS (2026-09-29 completion pass): a user-asserted,
    # read-verified binding on the task's disambiguation pins this item to
    # its sheet!row — but ONLY at the same workbook revision
    # (content_hash). A changed workbook expires the binding (the row
    # number alone is not a durable identity); a binding whose row is
    # absent from this revision's evidence is ignored (fall through to
    # normal ambiguity — never a fabricated pin).
    _bindings_by_item: Dict[str, Dict[str, Any]] = {}
    try:
        for b in (disambiguation or {}).get("resolved_bindings") or []:
            if (isinstance(b, dict) and b.get("content_hash") == content_hash
                    and b.get("item") and b.get("sheet") is not None
                    and b.get("row") is not None):
                _bindings_by_item[_canonical_item(str(b["item"]))] = b
    except Exception:  # noqa: BLE001 — bindings are an optimization
        _bindings_by_item = {}

    for target in requested:
        found = evidence[target]
        _target_capped = len(found) >= _TARGET_EVIDENCE_CAP
        # Direct (exact-target) hits outrank alias hits; an alias lane is
        # only consulted when the exact target matched nothing anywhere.
        direct_hits = [e for e in found if not e.get("matched_alias")]
        alias_hits = [e for e in found if e.get("matched_alias")]
        found = direct_hits or alias_hits
        designations = [e for e in found if e.get("designation")]
        _binding = _bindings_by_item.get(_canonical_item(target))
        if _binding is not None and designations:
            _pinned = [
                e for e in designations
                if str(e.get("sheet") or "").strip().lower()
                == str(_binding["sheet"]).strip().lower()
                and e.get("row") == _binding["row"]
            ]
            if _pinned:
                designations = _pinned
        coincidences = [e for e in found if not e.get("designation")]
        # ELIMINATION vs RANKING (2026-10-01 live-e2e finding): criteria
        # mined from HISTORY text ("note 3: filler turn…") once wiped
        # EVERY designation — an item that matched 10 rows rendered 'no
        # match in this copy' after a few off-topic turns. Text-mined
        # criteria from history may RANK (corroboration below), but only
        # criteria from THIS ask's own words — or explicit disambiguation
        # containers — may eliminate; a query-only pass that matches
        # nothing is treated as mining noise and keeps the designations.
        # SCHEMA ANCHORING (same day, the fresh-domain residue): only
        # criteria whose FIELD the workbook itself names may eliminate —
        # an unanchored field ('the manifest is the official register',
        # any new domain's source noun the noun-list floor missed) is
        # request/source prose, never a row attribute.
        if designations and any(criteria.values()):
            # ELIMINATION READS THE ASK, NOT THE ENVELOPE (2026-10-02, the
            # quote-canvas false miss): ``criteria`` also carries what was
            # mined from the CONTEXT texts, and for an email/HTML canvas
            # that context is a SERIALIZED DOCUMENT — every declaration in
            # `style="…margin: 0px 8px…"` became a `field = value` row
            # criterion. A criterion whose field the workbook happens to
            # name is exactly the dangerous one: `margin` anchors on
            # `DEALER MARGIN` / `BRENNAN MARGIN`, which restricted those
            # rows' haystack to numbers, matched no token, and DELETED
            # three priced rows — measured 3 of 8 rows of one quote
            # rendering 'no readable value' while holding 1631 / 8143 /
            # 12979 in the artifact. Schema anchoring cannot catch it: the
            # field was real, only the VALUE was markup.
            # So elimination is fed the ask's OWN words plus the explicit
            # containers — the rule the comment above already states.
            # Context-mined criteria still RANK (the corroboration lane
            # below) and still ride the reported payload; they just can no
            # longer delete a candidate row. Provenance, not vocabulary:
            # nothing here is specific to markup, CSS, or any domain.
            _ask_criteria = _disambiguation_criteria(
                query, [], disambiguation)
            _anchored = _schema_anchored_criteria(
                _ask_criteria, designations,
                exempt_fields=_explicit_criteria_fields(disambiguation))
            constrained = [
                item for item in designations
                if _matches_disambiguation(item, _anchored)
            ]
            if not constrained and any(_ask_criteria.values()):
                # Unanchored ask criteria (this ask's own words, with no
                # schema anchor) still get their pass, exactly as before.
                constrained = [
                    item for item in designations
                    if _matches_disambiguation(item, _ask_criteria)
                ]
            if constrained:
                designations = constrained
            else:
                designations = []
        elif designations and attributes:
            # Natural-language attributes ("find Acme's model 381"): the
            # request's distinctive words corroborate via identity-headed
            # fields or sheet names — no special syntax required.
            def _corroboration_count(item: Dict[str, Any]) -> int:
                return sum(
                    1 for a in attributes
                    if _attribute_corroborates(item, a)
                )

            scored = [(_corroboration_count(i), i) for i in designations]
            top = max(score for score, _ in scored)
            if top > 0:
                best = [i for score, i in scored if score == top]
                runner = max(
                    (score for score, _ in scored if score < top),
                    default=0,
                )
                if len(best) == 1 and top > runner:
                    designations = best
            elif any(
                _row_identity_values(item)
                and any(
                    str(attribute or "").strip().lower()
                    in str(item.get("sheet") or "").lower()
                    for attribute in attributes
                    if str(attribute or "").strip()
                )
                for item in designations
            ):
                designations = []
        # RETAINED IDENTITY CONSTRAINTS (2026-09-25 review round 4): the
        # objective itself names each item's manufacturer — apply that
        # BEFORE reporting ambiguity (381/622 are Roper Whitney per the
        # quote; the gang slitter is Tin Knocker). Keep ALL candidates
        # when none corroborate (an uninformative constraint never
        # disqualifies).
        hints = target_attributes.get(target) or {}
        brand_entries = hints.get("brand") or []
        type_entries = list(hints.get("type") or [])
        constrained_note: Optional[str] = None
        if brand_entries and len(designations) > 1:
            # SCHEMA VALIDATION (2026-09-25 review rounds 5-6): a phrase
            # is usable only when the candidates' own identity surface
            # carries it — identity-column values, or the sheet name.
            # USER-supplied phrases may then RESOLVE ambiguity; INFERRED
            # (assistant/canvas) phrases may only RANK candidates — a
            # workbook containing the brand does not prove the user
            # intended it, so an unsupported inference never silently
            # eliminates a candidate supplier.
            schema_sheets = {
                _canonical(item.get("sheet")) for item in designations
            }
            validated: List[tuple] = []
            for phrase, source in brand_entries:
                brand = _canonical(phrase)
                if not brand:
                    continue
                in_sheet = any(brand in s for s in schema_sheets if s)
                if in_sheet:
                    validated.append((phrase, source, in_sheet))

            def _corroborated_subset(entries: List[tuple]) -> List[Any]:
                return [
                    item for item in designations
                    if any(
                        _corroborates_brand(
                            item, [phrase],
                            require_row_identity=not in_sheet,
                            target=target,
                        )
                        for phrase, _s, in_sheet in entries
                    )
                ]

            user_validated = [
                e for e in validated if e[1] == "user"]
            inferred_validated = [
                e for e in validated if e[1] != "user"]
            if user_validated:
                corroborated = _corroborated_subset(user_validated)
                if corroborated and len(corroborated) < len(designations):
                    designations = corroborated
                    in_sheet_phrases = [
                        p for p, _s, v in user_validated if v
                    ] or [p for p, _s, _v in user_validated]
                    best_phrase = max(
                        in_sheet_phrases,
                        key=lambda p: len(_canonical(p)),
                    )
                    constrained_note = (
                        f"identity constrained by '{best_phrase}' "
                        "(from the request)")
                    brand_words = {
                        word.lower()
                        for phrase, _s, _v in user_validated
                        for word in str(phrase).split()
                    }
                    type_entries = [
                        (t, s) for t, s in type_entries
                        if t not in brand_words
                    ]
            elif inferred_validated and len(designations) > 1:
                ranked = _corroborated_subset(inferred_validated)
                if ranked and len(ranked) < len(designations):
                    # RANK ONLY: hinted candidates first, the rest kept —
                    # ambiguity survives an inferred hint.
                    designations = ranked + [
                        item for item in designations
                        if item not in ranked
                    ]
                    best_phrase = max(
                        (p for p, _s, _v in inferred_validated),
                        key=lambda p: len(_canonical(p)),
                    )
                    constrained_note = (
                        f"inferred identity hint '{best_phrase}' — "
                        "candidates ranked, ambiguity kept")
        user_types = [t for t, s in type_entries if s == "user"]
        if user_types and len(designations) > 1:
            # ENTITY-TYPE tiebreak (2026-09-25 review round 5): the
            # USER'S own type words ('rotary machine') resolve machine-
            # vs-accessory rows; inferred type words only rank.
            typed = [
                item for item in designations
                if _row_contains_type(item, user_types)
            ]
            if typed and len(typed) < len(designations):
                designations = typed
                type_note = (
                    "entity type matched from the request "
                    f"({' '.join(user_types[:3])})")
                constrained_note = (
                    f"{constrained_note}; {type_note}"
                    if constrained_note else type_note)
        else:
            inferred_types = [t for t, s in type_entries if s != "user"]
            if inferred_types and len(designations) > 1:
                typed = [
                    item for item in designations
                    if _row_contains_type(item, inferred_types)
                ]
                if typed and len(typed) < len(designations):
                    designations = typed + [
                        item for item in designations
                        if item not in typed
                    ]
                    constrained_note = (
                        f"{constrained_note}; inferred entity-type hint "
                        f"({' '.join(inferred_types[:3])}) — ranked, "
                        "ambiguity kept"
                        if constrained_note else
                        f"inferred entity-type hint "
                        f"({' '.join(inferred_types[:3])}) — ranked, "
                        "ambiguity kept")
        if len(designations) > 1:
            exact = [
                item for item in designations
                if _canonical(item.get("value")) == _canonical(target)
            ]
            exact_rows = _distinct_row_count(exact)
            if exact_rows == 1:
                designations = exact
            elif exact_rows > 1:
                # EXACT-CODE MATCHES OUTRANK FRAGMENTS (2026-10-01 live,
                # the 381/622 ambiguity) — same rule as the dataset lane:
                # rows whose identity cell IS the code are the real
                # machines; digit-fragments inside longer codes are noise.
                # Repeated exact cells on ONE physical row still count as
                # one exact row, so they outrank a fragment elsewhere.
                designations = exact + [
                    item for item in designations
                    if _canonical(item.get("value"))
                    != _canonical(target)
                ]
        designations = _deduplicate_row_designations(
            designations,
            binding=_binding,
        )
        selection: Dict[str, Any] = {}
        field_ambiguities: Dict[str, Any] = {}
        for candidate in [*designations, *found]:
            candidate_selection = candidate.get("field_selection")
            if isinstance(candidate_selection, dict):
                selection = candidate_selection
            candidate_ambiguities = candidate.get("field_ambiguities")
            if isinstance(candidate_ambiguities, dict):
                field_ambiguities = candidate_ambiguities
            if selection and field_ambiguities:
                break
        if not designations and _target_capped:
            cap_note = (
                "candidate evidence reached the scan cap; later matching "
                "rows may have been hidden"
            )
            if selection.get("ambiguous"):
                cap_note += "; requested fields are ambiguous"
            outcomes.append({
                "target": target,
                "status": "incomplete",
                "evidence": [],
                "note": cap_note,
                "disambiguation": criteria,
                "field_selection": selection,
                "field_ambiguities": field_ambiguities,
            })
            continue
        if not designations:
            absent_note = (
                f"{len(coincidences)} numeric coincidence(s) in "
                "price/rate columns; no model-designation cell matched "
                "— not treated as product rows"
            )
            if any(criteria.values()):
                absent_note = "no candidate matched the supplied attribute constraints"
            if selection.get("ambiguous"):
                absent_note += "; requested fields are ambiguous"
            outcomes.append({
                "target": target,
                "status": "absent",
                "evidence": [],
                "note": absent_note,
                "disambiguation": criteria,
                "field_selection": selection,
                "field_ambiguities": field_ambiguities,
            })
            continue
        status = "found" if len(designations) == 1 else "ambiguous"
        cap_note = None
        if _target_capped:
            if status == "found":
                status = "incomplete"
                cap_note = (
                    "candidate evidence reached the scan cap; later "
                    "matching rows may have been hidden"
                )
            else:
                cap_note = (
                    "multiple plausible product rows remain; candidate "
                    "evidence is capped at the scan limit"
                )
        note: Optional[str] = None
        if selection.get("ambiguous"):
            note = "requested fields map to multiple columns"
        if cap_note:
            note = f"{note}; {cap_note}" if note else cap_note
        alias_note = None
        if alias_hits and not direct_hits:
            alias_note = (
                f"matched via alias '{alias_hits[0].get('matched_alias')}' "
                "(the exact requested name has no cell in this copy)"
            )
            note = f"{note}; {alias_note}" if note else alias_note
        if constrained_note:
            note = f"{note}; {constrained_note}" if note else constrained_note
        outcomes.append({
            "target": target,
            "status": status,
            "evidence": (
                designations if status in ("ambiguous", "incomplete")
                else designations[:1]),
            "disambiguation": criteria,
            "field_selection": selection,
            "field_ambiguities": field_ambiguities,
            **({"note": note} if note else {}),
            **({"matched_alias": alias_hits[0].get("matched_alias")}
               if alias_hits and not direct_hits else {}),
        })

    return {
        "provider": provider,
        "resource_id": resource_id,
        "file_name": file_name,
        "content_hash": content_hash,
        "content_hash_algorithm": "sha256",
        "ingested_at": ingested_at,
        "sha256": content_hash,
        "byte_length": byte_length,
        "sheets": sheets,
        "sheet_count": len(sheets),
        "all_sheets_searched": True,
        "truncated": False,
        "formula_status": (
            "cached" if formula_states and all(s == "cached" for s in formula_states)
            else "mixed" if formula_states else "not_present"
        ),
        "coverage": {
            "requested": requested,
            "outcomes": outcomes,
            "complete": all(
                outcome["status"] in ("found", "ambiguous", "absent")
                for outcome in outcomes
            ),
        },
        "source_metadata": dict(source_metadata or {}),
        "coverage_limits": {
            "sheets_expected": len(sheets),
            "sheets_scanned": len(sheets),
            "target_evidence_cap": _TARGET_EVIDENCE_CAP,
        },
    }



def inspect_workbook_bytes(
    content: bytes,
    file_name: str,
    *,
    query: str = "",
    context_texts: Optional[Sequence[str]] = None,
    targets: Optional[Sequence[str]] = None,
    attributes: Optional[Sequence[str]] = None,
    requested_fields: Optional[Sequence[str]] = None,
    provider: Optional[str] = None,
    resource_id: Optional[str] = None,
    source_metadata: Optional[Dict[str, Any]] = None,
    ingested_at: Optional[str] = None,
    disambiguation: Optional[Dict[str, Any]] = None,
    attribute_texts: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Read every worksheet once and return one outcome per requested target.

    TARGETED READS ARE MEMORY-BOUNDED (issue #620 follow-up, 2026-11-12): a
    single 46-sheet, eight-target price lookup exceeded 3 GiB because a full
    openpyxl workbook — plus the row tuples derived from it — lived in memory
    at once. When the request names targets, the read now streams the OOXML
    package instead (``_ooxml_cached_value_map`` for cached formula results,
    ``_ooxml_worksheet_rows`` for the rows) and evaluates rows with the SAME
    ``_evaluate_sheet_rows`` logic the openpyxl lane uses. Matches,
    ambiguity, designation anchoring, field selection/ambiguity,
    merged-range metadata, cached formula values, cell lineage and the
    original-byte digest keep their existing meaning while peak memory
    tracks one row plus the bounded shared-string table.

    Anything the streamed lane cannot read faithfully (missing defusedxml, a
    part over its cap, a hostile part, an array/dataTable formula, a package
    shape it does not model) declines to the openpyxl lane below, which
    preserves the previous behavior — including the two-load cached-value
    fallback, the font-compatibility copy, and the unsupported-format
    artifact.
    """
    requested = extract_targets(query, context_texts, targets)
    criteria = _disambiguation_criteria(query, context_texts, disambiguation)
    alias_map = _left_drop_aliases(requested)
    # BRAND-CONTEXT CHANNEL (2026-09-25 review round 4): identity
    # constraints may be mined from ANY text — user asks, assistant
    # answers quoting the catalog/thread, the canvas body — because only
    # line-initial brand runs are collected (never entities). Entity
    # extraction still sees context_texts alone (assistant renders stay
    # out of the contamination-sensitive path).
    target_attributes = _target_attribute_context(
        list(attribute_texts or []) or [query or "", *(context_texts or [])],
        requested,
    )
    try:
        import openpyxl
    except Exception as exc:
        return _fallback_artifact(
            content, file_name, requested, provider, resource_id,
            source_metadata, f"openpyxl unavailable: {exc}",
            ingested_at=ingested_at,
        )

    content_hash = hashlib.sha256(content).hexdigest()
    if requested:
        # TARGETED LANE (issue #620 follow-up): no full workbook load for the
        # exact-file lookup shape. A decline here is not an error path — the
        # openpyxl lane below answers from the same bytes.
        try:
            return _inspect_targeted_streaming(
                content,
                file_name=file_name,
                query=query,
                requested=requested,
                criteria=criteria,
                alias_map=alias_map,
                target_attributes=target_attributes,
                attributes=attributes or (),
                requested_fields=requested_fields or (),
                provider=provider,
                resource_id=resource_id,
                source_metadata=source_metadata,
                ingested_at=ingested_at,
                disambiguation=disambiguation,
                content_hash=content_hash,
            )
        except Exception as exc:  # noqa: BLE001 — the legacy lane remains
            logger.info(
                "workbook targeted stream declined for %s; using the "
                "openpyxl read: %s", file_name, exc)

    def _load_formulas(package: bytes):
        return openpyxl.load_workbook(
            io.BytesIO(package), data_only=False, read_only=False,
            keep_links=False,
        )

    package = content
    try:
        workbook = _load_formulas(content)
    except Exception as exc:
        # COMPATIBILITY RETRY (live WorkDrive workbook, 2026-11-12): openpyxl
        # 3.1 validates font family ids as 0..14 in two independent readers.
        # The shared-string reader rejects a well-formed producer
        # `<rPr><family val="34">` even with rich_text=False; after that is
        # normalised the stylesheet reader rejects the same out-of-range id in
        # a direct `<styleSheet><fonts><font><family>` element. Both kill the
        # read before the first row. Retry from a private in-memory package
        # copy with only those font ids clamped. The artifact's hash / byte
        # length below still describe `content`.
        compatible = None
        try:
            from core.xlsx_openpyxl_compat import openpyxl_compatible_bytes

            compatible = openpyxl_compatible_bytes(content)
        except Exception as compat_err:  # noqa: BLE001 — keep the read failure
            logger.debug(
                f"workbook compat copy unavailable for {file_name}: {compat_err}")
        try:
            if compatible is None:
                return _fallback_artifact(
                    content, file_name, requested, provider, resource_id,
                    source_metadata, f"workbook parse failed: {exc}",
                    ingested_at=ingested_at,
                )
            package = compatible
            workbook = _load_formulas(compatible)
            logger.info(
                f"workbook read for {file_name} used the font compatibility "
                f"copy ({str(exc).splitlines()[0]})")
        except Exception as retry_exc:
            logger.debug(
                f"workbook compatibility retry failed for {file_name}: "
                f"{retry_exc}")
            return _fallback_artifact(
                content, file_name, requested, provider, resource_id,
                source_metadata, f"workbook parse failed: {exc}",
                ingested_at=ingested_at,
            )

    # ONE WORKBOOK LOAD (issue #620): the formula workbook above is the only
    # full openpyxl parse. Cached formula results are read from the OOXML
    # package instead of a second `data_only=True` load. The fallback keeps
    # the legacy behavior when the package cannot be scanned, so a workbook
    # is never reported with silently missing cached values.
    cached_values: Optional[Dict[str, Dict[str, tuple]]] = None
    values_workbook = None
    try:
        cached_values = _ooxml_cached_value_map(content)
        logger.debug(
            f"workbook read for {file_name} decoded cached formula values "
            f"from the OOXML package ({sum(len(v) for v in cached_values.values())} "
            "cells)")
    except Exception as cached_exc:  # noqa: BLE001 — fall back to openpyxl
        logger.warning(
            f"workbook cached-value scan failed for {file_name}; falling "
            f"back to a second openpyxl load: {cached_exc}")
        cached_values = None
        try:
            values_workbook = openpyxl.load_workbook(
                io.BytesIO(package), data_only=True, read_only=False,
                keep_links=False,
            )
        except Exception as values_exc:
            logger.debug(
                f"workbook cached-value fallback failed for {file_name}: "
                f"{values_exc}")

    def _cached_value(
        sheet_title: str, coordinate: str, number_format: Optional[str] = None,
    ) -> Any:
        if values_workbook is not None:
            return values_workbook[sheet_title][coordinate].value
        entry = (cached_values or {}).get(sheet_title, {}).get(
            str(coordinate or "").upper())
        if entry is None:
            return None
        return _decode_ooxml_cached_value(
            entry, number_format, workbook.epoch)

    evidence: Dict[str, List[Dict[str, Any]]] = {
        target: [] for target in requested
    }
    sheets: List[Dict[str, Any]] = []
    formula_states: List[str] = []
    target_matchers = _target_match_matchers(requested)
    alias_matchers = _alias_match_matchers(alias_map)

    for worksheet in workbook.worksheets:
        max_row = int(worksheet.max_row or 0)
        max_column = int(worksheet.max_column or 0)
        # Rows are consumed lazily (never `list(iter_rows())`): the previous
        # materialisation was a second full copy of every cell on top of the
        # loaded workbook. The header is decided from the first bounded
        # window, exactly as `_infer_header_map` did over the whole list.
        rows_iter = worksheet.iter_rows()
        head = _buffered_rows(rows_iter)
        header_map, header_rows = _infer_header_map(head)
        (
            first_header_column,
            field_selection,
            field_ambiguity_map,
            ambiguous_labels,
        ) = _sheet_field_context(
            header_map, attributes or (), requested_fields or ())
        _evaluate_sheet_rows(
            sheet_title=worksheet.title,
            rows=chain(head, rows_iter),
            header_map=header_map,
            header_rows=header_rows,
            field_selection=field_selection,
            selected_columns=field_selection["selected"],
            field_ambiguity_map=field_ambiguity_map,
            ambiguous_labels=ambiguous_labels,
            first_header_column=first_header_column,
            requested=requested,
            target_matchers=target_matchers,
            alias_matchers=alias_matchers,
            cached_value_fn=_cached_value,
            evidence=evidence,
            formula_states=formula_states,
        )
        sheets.append({
            "name": worksheet.title,
            "max_row": max_row,
            "max_column": max_column,
            "header_rows": header_rows,
            "headers": {
                str(column): name for column, name in header_map.items()
            },
            "field_selection": field_selection,
            "merged_ranges": [
                str(item)
                for item in list(worksheet.merged_cells.ranges)[:200]
            ],
            "searched": True,
        })

    return _artifact_from_evidence(
        content_hash=content_hash,
        byte_length=len(content),
        file_name=file_name,
        query=query,
        provider=provider,
        resource_id=resource_id,
        source_metadata=source_metadata,
        ingested_at=ingested_at,
        requested=requested,
        criteria=criteria,
        target_attributes=target_attributes,
        attributes=attributes or (),
        disambiguation=disambiguation,
        evidence=evidence,
        sheets=sheets,
        formula_states=formula_states,
    )


def _dominant_read_category(counts: Dict[str, int]) -> str:
    """The category that best explains a failed read, for user-visible text.

    A single damaged category outranks a tail of assorted ones; ties fall back
    to sorted order so the reported reason is stable across runs.
    """
    if not counts:
        return "unknown"
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]


def _column_letter(index: int) -> str:
    result = ""
    value = int(index)
    while value:
        value, remainder = divmod(value - 1, 26)
        result = chr(65 + remainder) + result
    return result or "A"


def inspect_dataset_entries(
    entries: Sequence[Dict[str, Any]],
    file_name: str,
    *,
    query: str = "",
    context_texts: Optional[Sequence[str]] = None,
    targets: Optional[Sequence[str]] = None,
    attributes: Optional[Sequence[str]] = None,
    requested_fields: Optional[Sequence[str]] = None,
    include_all_fields: bool = False,
    require_requested_fields: bool = False,
    provider: Optional[str] = None,
    resource_id: Optional[str] = None,
    source_metadata: Optional[Dict[str, Any]] = None,
    sha256: Optional[str] = None,
    content_hash: Optional[str] = None,
    content_hash_algorithm: str = "sha1",
    ingested_at: Optional[str] = None,
    disambiguation: Optional[Dict[str, Any]] = None,
    attribute_texts: Optional[Sequence[str]] = None,
    source_reference_names: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Build the same artifact from materialized sheet Parquet entries."""
    requested = extract_targets(query, context_texts, targets)
    criteria = _disambiguation_criteria(
        query, context_texts, disambiguation,
        source_reference_names=source_reference_names)
    # SHEET SCOPE (2026-09-30 'show me the tennsmith sheet' defect): an
    # explicit sheet-name mention scopes the read to matching sheets.
    _sheet_scope = _sheet_scope_from_text(
        [query or "", *(context_texts or [])],
        [str(e.get("entity_name") or e.get("sheet_name") or "")
         for e in entries])
    alias_map = _left_drop_aliases(requested)
    # BRAND-CONTEXT CHANNEL (2026-09-25 review round 4): identity
    # constraints may be mined from ANY text — user asks, assistant
    # answers quoting the catalog/thread, the canvas body — because only
    # line-initial brand runs are collected (never entities). Entity
    # extraction still sees context_texts alone (assistant renders stay
    # out of the contamination-sensitive path).
    target_attributes = _target_attribute_context(
        list(attribute_texts or []) or [query or "", *(context_texts or [])],
        requested,
    )
    evidence: Dict[str, List[Dict[str, Any]]] = {target: [] for target in requested}
    sheets: List[Dict[str, Any]] = []
    complete = bool(entries)
    formula_states: List[str] = []
    sheets_scanned = 0
    unreadable_sheets: List[str] = []
    unreadable_categories: Dict[str, int] = {}
    read_legs: Dict[str, Dict[str, Any]] = {}
    truncated_sheets: List[str] = []
    coverage_unknown_sheets: List[str] = []
    target_evidence_capped = False
    evidence_provenance: Dict[int, int] = {}

    def _read_leg_failed(name: str, exc: Optional[BaseException]) -> None:
        """One source we could not read, recorded with a CATEGORY.

        The category is what reaches the model and the user; the raw exception
        (which carries the file path, the reader library's internals and row
        bytes) stays in the log. Silently dropping the exception here is what
        let a total I/O failure render as a legitimate absence.
        """
        category = error_category(exc) if exc is not None else "source_missing"
        unreadable_categories[category] = unreadable_categories.get(category, 0) + 1
        logger.warning(
            "workbook scan could not read %s (%s)", name, category
        )
        read_legs[str(name)] = {
            "status": READ_LEG_FAILED,
            "required": True,
            "error_category": category,
            "rows_read": 0,
        }

    try:
        import pandas as pd
    except Exception as exc:
        return _fallback_artifact(
            b"", file_name, requested, provider, resource_id,
            source_metadata, f"pandas unavailable: {exc}",
            content_hash=content_hash,
            content_hash_algorithm=content_hash_algorithm,
            ingested_at=ingested_at,
        )

    for entry_index, entry in enumerate(entries):
        path = str(entry.get("parquet_path") or "")
        sheet_name = str(entry.get("entity_name") or entry.get("sheet_name") or "")
        if not path or not sheet_name:
            complete = False
            _read_leg_failed(sheet_name or path or "<unnamed sheet>", None)
            unreadable_sheets.append(sheet_name or path or "<unnamed sheet>")
            continue
        try:
            frame = pd.read_parquet(path)
        except Exception as exc:
            complete = False
            _read_leg_failed(sheet_name, exc)
            unreadable_sheets.append(sheet_name)
            continue
        sheets_scanned += 1
        read_legs[sheet_name] = {
            "status": READ_LEG_OK,
            "required": True,
            "error_category": None,
            "rows_read": int(len(frame.index)),
        }
        expected_rows = entry.get("row_count")
        if expected_rows is not None:
            try:
                if int(expected_rows) > len(frame.index):
                    complete = False
                    truncated_sheets.append(sheet_name)
            except (TypeError, ValueError):
                pass
        entry_coverage = entry.get("coverage") or {}
        if not isinstance(entry_coverage, dict) or not entry_coverage.get("known"):
            complete = False
            coverage_unknown_sheets.append(sheet_name)
        if isinstance(entry_coverage, dict) and entry_coverage.get("truncated"):
            complete = False
            truncated_sheets.append(sheet_name)
        all_columns = [str(column) for column in frame.columns]
        row_column = "__sheet_row" if "__sheet_row" in all_columns else None
        value_positions = [
            index for index, column in enumerate(all_columns)
            if column != row_column
        ]
        value_columns = [all_columns[index] for index in value_positions]
        header_descriptors = _column_descriptors(value_columns)
        field_selection = _select_value_columns(
            header_descriptors,
            attributes or (),
            requested_fields or (),
            include_all=include_all_fields,
        )
        selected_columns = field_selection["selected"]
        # STRUCTURED field ambiguity (2026-09-24 review): the gross/net
        # distinction lives in the outcome DATA, not only the render.
        field_ambiguity_map: Dict[str, List[str]] = {}
        for _amb in field_selection.get("ambiguous_fields") or []:
            _cols = [
                str(d.get("label") or "")
                for d in selected_columns
                if _stem(str(_amb)) in _stem(str(d.get("label") or ""))
                or _stem(str(d.get("label") or "")) in _stem(str(_amb))
            ]
            if len(_cols) >= 2:
                field_ambiguity_map[str(_amb)] = _cols
        _ambiguous_labels = {
            label
            for _cols in field_ambiguity_map.values()
            for label in _cols
        }
        formula_map: Dict[str, Any] = {}
        try:
            from core.sheet_dataset_service import load_formulas_for_parquet

            formula_map = load_formulas_for_parquet(path) or {}
        except Exception:
            formula_map = {}

        _diag_rows = 0
        _diag_token_cells = 0
        _diag_on = os.getenv("ATOM_SCAN_DIAG") == "1"
        for row_index, row in frame.iterrows():
            raw_row_marker = (
                row.get(row_column) if row_column else row_index + 1)
            normalized_row = _normalize_row_marker(raw_row_marker)
            row_number = (
                normalized_row if normalized_row is not None
                else raw_row_marker)
            row_values = row.tolist()
            value_values = [row_values[index] for index in value_positions]
            row_context = [
                {
                    "cell": f"{_column_letter(index + 1)}{row_number}",
                    "value": _cell_text(value),
                    "field": value_columns[index],
                }
                for index, value in enumerate(value_values)
                if _cell_text(value)
            ][:40]
            for column_index, (column, value) in enumerate(
                zip(value_columns, value_values), start=1
            ):
                text = _cell_text(value)
                if not text:
                    continue
                cell_ref = f"{_column_letter(column_index)}{row_number}"
                formula_states.append("cached" if cell_ref in formula_map else "literal")
                if _diag_on:
                    for _dt in requested:
                        if _matches_target(_dt, text):
                            _diag_token_cells += 1
                _target_hits: List[tuple] = [
                    (target, None)
                    for target in requested
                    if _matches_target(target, text)
                ]
                _target_hits.extend(
                    (target, alias)
                    for alias, alias_targets in alias_map.items()
                    if _matches_target(alias, text)
                    for target in alias_targets
                    if not any(
                        _canonical(target) == _canonical(direct)
                        for direct, _ in _target_hits
                    )
                    and _alias_head_corroborated(
                        target, alias, text, sheet_name, *row_values)
                )
                for target, matched_alias in _target_hits:
                    values: List[Dict[str, Any]] = []
                    for descriptor in selected_columns:
                        value_index = int(descriptor["position"])
                        source_value = value_values[value_index]
                        source_cell = f"{_column_letter(value_index + 1)}{row_number}"
                        label = str(descriptor.get("label") or "")
                        # FORMULA PER VALUE (2026-10-03, the every-row
                        # availability contract): the sidecar's formula for
                        # THIS cell rides the value into every consumer —
                        # evidence, presenter candidates, the editor's
                        # outcome-data section, chain evidence. Sidecars
                        # missing → None → consumers omit the key; the
                        # formula_state field already says "literal".
                        values.append({
                            "cell": source_cell,
                            "value": _cell_text(source_value),
                            "column": label,
                            "field": label,
                            "unit": descriptor.get("unit"),
                            "price_basis": label,
                            **_currency_for(source_value, "", label),
                            "formula": formula_map.get(source_cell),
                            "formula_state": (
                                "cached" if source_cell in formula_map else "literal"
                            ),
                        })
                    if len(evidence[target]) >= _TARGET_EVIDENCE_CAP:
                        target_evidence_capped = True
                        continue
                    for _v in values:
                        _v["field_ambiguous"] = (
                            str(_v.get("column") or "") in _ambiguous_labels
                        )
                    record = {
                        "field_ambiguities": dict(field_ambiguity_map),
                        "sheet": sheet_name,
                        "row": row_number,
                        "cell": cell_ref,
                        "value": text,
                        "column": column,
                        "matched_alias": matched_alias,
                        "headers": {
                            _column_letter(index + 1): label
                            for index, label in enumerate(value_columns)
                        },
                        "designation": _is_designation_match(
                            text, column,
                            first_data_column=(
                                column_index == 1
                                and not re.fullmatch(
                                    r"c\d+", column,
                                    re.IGNORECASE))),
                        "formula": formula_map.get(cell_ref),
                        # THE MATCHED ROW'S WHOLE FORMULA MAP (2026-10-03,
                        # every-row availability): selected_columns covers
                        # only the request's fields, but a computed row
                        # derives through cells the request never named
                        # (live: the BurrKing row's price chain lives in
                        # K5/L5/M5 while the request selected only AH5).
                        # Bounded — a price-list row carries ~6, a model
                        # sheet ~20; the cap guards pathological sheets.
                        "row_formulas": dict(list({
                            k: v for k, v in formula_map.items()
                            if k.endswith(str(row_number))
                        }.items())[:30]),
                        "formula_state": (
                            "cached" if cell_ref in formula_map else "literal"
                        ),
                        "row_context": row_context,
                        "field_selection": field_selection,
                        "values": values,
                        "prices": values,
                    }
                    evidence[target].append(record)
                    evidence_provenance[id(record)] = entry_index
        if _diag_on:
            logging.getLogger(__name__).info(
                "[scan-diag-sheet] %r rows=%d token-cells=%d requested=%r",
                sheet_name, _diag_rows, _diag_token_cells, list(requested))
        sheets.append({
            "name": sheet_name,
            "max_row": int(frame.shape[0]),
            "max_column": int(frame.shape[1]),
            "headers": {
                str(index + 1): label for index, label in enumerate(value_columns)
            },
            "header_rows": [],
            "field_selection": field_selection,
            "merged_ranges": [],
            "searched": True,
        })

    # SOURCE-LEVEL READ VERDICT (2026-09-26). Derived from the per-source legs,
    # never from the evidence count: "no evidence" and "no readable source"
    # both produce an empty list, and only the legs tell them apart.
    read_failed_legs = [
        name for name, leg in read_legs.items()
        if leg.get("status") == READ_LEG_FAILED
    ]
    read_status = (
        READ_STATUS_SUCCESS if not read_failed_legs
        else READ_STATUS_FAILED if not sheets_scanned
        else READ_STATUS_PARTIAL
    )
    absence_claimable = not read_failed_legs

    outcomes = []
    _bindings_by_item: Dict[str, Dict[str, Any]] = {}
    try:
        for _b in (disambiguation or {}).get("resolved_bindings") or []:
            if (isinstance(_b, dict)
                    and _b.get("content_hash") == content_hash
                    and _b.get("item") and _b.get("sheet") is not None
                    and _b.get("row") is not None):
                _bindings_by_item[_canonical_item(str(_b["item"]))] = _b
    except Exception:  # noqa: BLE001 — bindings are an optimization
        _bindings_by_item = {}

    for target in requested:
        found = evidence[target]
        _target_capped = len(found) >= _TARGET_EVIDENCE_CAP
        if _target_capped:
            target_evidence_capped = True
        # Direct (exact-target) hits outrank alias hits; an alias lane is
        # only consulted when the exact target matched nothing anywhere.
        direct_hits = [e for e in found if not e.get("matched_alias")]
        alias_hits = [e for e in found if e.get("matched_alias")]
        found = direct_hits or alias_hits
        designations = [e for e in found if e.get("designation")]
        _binding = _bindings_by_item.get(_canonical_item(target))
        if _binding is not None and designations:
            _pinned = [
                e for e in designations
                if str(e.get("sheet") or "").strip().lower()
                == str(_binding["sheet"]).strip().lower()
                and e.get("row") == _binding["row"]
            ]
            if _pinned:
                designations = _pinned
        coincidences = [e for e in found if not e.get("designation")]

        # SHEET SCOPE (see _sheet_scope_from_text): restrict designations
        # to sheets the user explicitly named. If none of the matched
        # designations sit on a named sheet, keep the unscoped set —
        # never fabricate absence from a scope that matched nothing.
        if _sheet_scope:
            _scoped = [
                e for e in designations
                if str(e.get("sheet") or "").strip() in _sheet_scope]
            if _scoped:
                designations = _scoped
        # ELIMINATION vs RANKING (2026-10-01 live-e2e finding): criteria
        # mined from HISTORY text ("note 3: filler turn…") once wiped
        # EVERY designation — an item that matched 10 rows rendered 'no
        # match in this copy' after a few off-topic turns. Text-mined
        # criteria from history may RANK (corroboration below), but only
        # criteria from THIS ask's own words — or explicit disambiguation
        # containers — may eliminate; a query-only pass that matches
        # nothing is treated as mining noise and keeps the designations.
        # SCHEMA ANCHORING (same day, the fresh-domain residue): only
        # criteria whose FIELD the workbook itself names may eliminate —
        # an unanchored field ('the manifest is the official register',
        # any new domain's source noun the noun-list floor missed) is
        # request/source prose, never a row attribute.
        if designations and any(criteria.values()):
            # ELIMINATION READS THE ASK, NOT THE ENVELOPE (2026-10-02, the
            # quote-canvas false miss): ``criteria`` also carries what was
            # mined from the CONTEXT texts, and for an email/HTML canvas
            # that context is a SERIALIZED DOCUMENT — every declaration in
            # `style="…margin: 0px 8px…"` became a `field = value` row
            # criterion. A criterion whose field the workbook happens to
            # name is exactly the dangerous one: `margin` anchors on
            # `DEALER MARGIN` / `BRENNAN MARGIN`, which restricted those
            # rows' haystack to numbers, matched no token, and DELETED
            # three priced rows — measured 3 of 8 rows of one quote
            # rendering 'no readable value' while holding 1631 / 8143 /
            # 12979 in the artifact. Schema anchoring cannot catch it: the
            # field was real, only the VALUE was markup.
            # So elimination is fed the ask's OWN words plus the explicit
            # containers — the rule the comment above already states.
            # Context-mined criteria still RANK (the corroboration lane
            # below) and still ride the reported payload; they just can no
            # longer delete a candidate row. Provenance, not vocabulary:
            # nothing here is specific to markup, CSS, or any domain.
            _ask_criteria = _disambiguation_criteria(
                query, [], disambiguation,
                source_reference_names=source_reference_names)
            _anchored = _schema_anchored_criteria(
                _ask_criteria, designations,
                exempt_fields=_explicit_criteria_fields(disambiguation))
            constrained = [
                item for item in designations
                if _matches_disambiguation(item, _anchored)
            ]
            if not constrained and any(_ask_criteria.values()):
                # Unanchored ask criteria (this ask's own words, with no
                # schema anchor) still get their pass, exactly as before.
                constrained = [
                    item for item in designations
                    if _matches_disambiguation(item, _ask_criteria)
                ]
            if constrained:
                designations = constrained
            else:
                designations = []
        elif designations and attributes:
            def _corroboration_count(item: Dict[str, Any]) -> int:
                return sum(
                    1 for attribute in attributes
                    if _attribute_corroborates(item, attribute)
                )

            scored = [(_corroboration_count(item), item) for item in designations]
            top = max(score for score, _item in scored)
            if top > 0:
                best = [
                    item for score, item in scored if score == top
                ]
                runner = max(
                    (score for score, _item in scored if score < top),
                    default=0,
                )
                if len(best) == 1 and top > runner:
                    designations = best
            elif any(
                _row_identity_values(item)
                and any(
                    str(attribute or "").strip().lower()
                    in str(item.get("sheet") or "").lower()
                    for attribute in attributes
                    if str(attribute or "").strip()
                )
                for item in designations
            ):
                designations = []
        # RETAINED IDENTITY CONSTRAINTS (2026-09-25 review round 4): the
        # objective itself names each item's manufacturer — apply that
        # BEFORE reporting ambiguity (381/622 are Roper Whitney per the
        # quote; the gang slitter is Tin Knocker). Keep ALL candidates
        # when none corroborate (an uninformative constraint never
        # disqualifies).
        hints = target_attributes.get(target) or {}
        brand_entries = hints.get("brand") or []
        type_entries = list(hints.get("type") or [])
        constrained_note: Optional[str] = None
        if brand_entries and len(designations) > 1:
            # SCHEMA VALIDATION (2026-09-25 review rounds 5-6): a phrase
            # is usable only when the candidates' own identity surface
            # carries it — identity-column values, or the sheet name.
            # USER-supplied phrases may then RESOLVE ambiguity; INFERRED
            # (assistant/canvas) phrases may only RANK candidates — a
            # workbook containing the brand does not prove the user
            # intended it, so an unsupported inference never silently
            # eliminates a candidate supplier.
            schema_sheets = {
                _canonical(item.get("sheet")) for item in designations
            }
            validated: List[tuple] = []
            for phrase, source in brand_entries:
                brand = _canonical(phrase)
                if not brand:
                    continue
                in_sheet = any(brand in s for s in schema_sheets if s)
                if in_sheet:
                    validated.append((phrase, source, in_sheet))

            def _corroborated_subset(entries: List[tuple]) -> List[Any]:
                return [
                    item for item in designations
                    if any(
                        _corroborates_brand(
                            item, [phrase],
                            require_row_identity=not in_sheet,
                            target=target,
                        )
                        for phrase, _s, in_sheet in entries
                    )
                ]

            user_validated = [
                e for e in validated if e[1] == "user"]
            inferred_validated = [
                e for e in validated if e[1] != "user"]
            if user_validated:
                corroborated = _corroborated_subset(user_validated)
                if corroborated and len(corroborated) < len(designations):
                    designations = corroborated
                    in_sheet_phrases = [
                        p for p, _s, v in user_validated if v
                    ] or [p for p, _s, _v in user_validated]
                    best_phrase = max(
                        in_sheet_phrases,
                        key=lambda p: len(_canonical(p)),
                    )
                    constrained_note = (
                        f"identity constrained by '{best_phrase}' "
                        "(from the request)")
                    brand_words = {
                        word.lower()
                        for phrase, _s, _v in user_validated
                        for word in str(phrase).split()
                    }
                    type_entries = [
                        (t, s) for t, s in type_entries
                        if t not in brand_words
                    ]
            elif inferred_validated and len(designations) > 1:
                ranked = _corroborated_subset(inferred_validated)
                if ranked and len(ranked) < len(designations):
                    # RANK ONLY: hinted candidates first, the rest kept —
                    # ambiguity survives an inferred hint.
                    designations = ranked + [
                        item for item in designations
                        if item not in ranked
                    ]
                    best_phrase = max(
                        (p for p, _s, _v in inferred_validated),
                        key=lambda p: len(_canonical(p)),
                    )
                    constrained_note = (
                        f"inferred identity hint '{best_phrase}' — "
                        "candidates ranked, ambiguity kept")
        user_types = [t for t, s in type_entries if s == "user"]
        if user_types and len(designations) > 1:
            # ENTITY-TYPE tiebreak (2026-09-25 review round 5): the
            # USER'S own type words ('rotary machine') resolve machine-
            # vs-accessory rows; inferred type words only rank.
            typed = [
                item for item in designations
                if _row_contains_type(item, user_types)
            ]
            if typed and len(typed) < len(designations):
                designations = typed
                type_note = (
                    "entity type matched from the request "
                    f"({' '.join(user_types[:3])})")
                constrained_note = (
                    f"{constrained_note}; {type_note}"
                    if constrained_note else type_note)
        else:
            inferred_types = [t for t, s in type_entries if s != "user"]
            if inferred_types and len(designations) > 1:
                typed = [
                    item for item in designations
                    if _row_contains_type(item, inferred_types)
                ]
                if typed and len(typed) < len(designations):
                    designations = typed + [
                        item for item in designations
                        if item not in typed
                    ]
                    constrained_note = (
                        f"{constrained_note}; inferred entity-type hint "
                        f"({' '.join(inferred_types[:3])}) — ranked, "
                        "ambiguity kept"
                        if constrained_note else
                        f"inferred entity-type hint "
                        f"({' '.join(inferred_types[:3])}) — ranked, "
                        "ambiguity kept")
        if len(designations) > 1:
            exact = [
                item for item in designations
                if _canonical(item.get("value")) == _canonical(target)
            ]
            exact_rows = _distinct_row_count(
                exact, provenance=evidence_provenance)
            if exact_rows == 1:
                designations = exact
            elif exact_rows > 1:
                # EXACT-CODE MATCHES OUTRANK FRAGMENTS (2026-10-01 live,
                # the 381/622 ambiguity): '381' matched 10 rows — two rows
                # whose MODEL NO. cell IS '381' (the real machines) and
                # eight where the digits sit inside longer codes ('381 700
                # 092') or numeric noise. Uniqueness could not resolve it,
                # so the presenter showed fragment rows first and the
                # user re-answered a settled question. Exact matches rank
                # first; ambiguity is kept (the user confirms among the
                # REAL model rows, not the noise). Repeated exact cells on
                # ONE physical row count as one exact row and still
                # outrank a fragment on another row.
                designations = exact + [
                    item for item in designations
                    if _canonical(item.get("value"))
                    != _canonical(target)
                ]
        designations = _deduplicate_row_designations(
            designations,
            provenance=evidence_provenance,
            binding=_binding,
        )
        if not designations and read_failed_legs:
            # READ FAILURE, NOT ABSENCE (2026-09-26). No candidate row was
            # found AND part of the source could not be opened, so "the item
            # is not in this workbook" is not a statement anybody can make.
            # ``incomplete`` used to cover this and rendered as the honest
            # absence sentence, which is how a corrupt parquet became a
            # confident negative.
            status = TARGET_UNAVAILABLE
        elif not complete:
            status = "incomplete"
        elif _target_capped:
            status = "ambiguous" if len(designations) > 1 else "incomplete"
        elif not designations:
            status = "absent"
        else:
            status = "found" if len(designations) == 1 else "ambiguous"
        selection: Dict[str, Any] = {}
        field_ambiguities: Dict[str, Any] = {}
        for candidate in [*designations, *found]:
            candidate_selection = candidate.get("field_selection")
            if isinstance(candidate_selection, dict):
                selection = candidate_selection
            candidate_ambiguities = candidate.get("field_ambiguities")
            if isinstance(candidate_ambiguities, dict):
                field_ambiguities = candidate_ambiguities
            if selection and field_ambiguities:
                break
        outcome = {
            "target": target,
            "status": status,
            "evidence": (
                designations
                if status in ("ambiguous", "incomplete")
                else designations[:1]),
            "disambiguation": criteria,
            "field_selection": selection,
            "field_ambiguities": field_ambiguities,
        }
        if (status == "found" and _binding is not None and designations
                and str(designations[0].get("sheet") or "").strip().lower()
                == str(_binding["sheet"]).strip().lower()
                and designations[0].get("row") == _binding["row"]):
            # BOUND BY THE USER'S OWN EARLIER ASSERTION: this row is not a
            # guess — the reader told us "row 338 on the Tennsmith sheet"
            # in an earlier turn and this read verified a bound candidate
            # exactly there. Carried so the ANSWER can say so ("the row
            # you confirmed") instead of re-opening a settled question.
            outcome["bound_by"] = "user_assertion"
        if status == TARGET_UNAVAILABLE:
            outcome["error_category"] = _dominant_read_category(unreadable_categories)
            outcome["absence_claimable"] = False
            outcome["note"] = (
                "the source could not be read, so no result is reported for "
                "this item — this is NOT a statement that the item is absent "
                "from the workbook"
            )
        if _target_capped and status == "ambiguous":
            outcome["note"] = (
                "multiple plausible product rows remain; candidate evidence "
                "is capped at the scan limit"
            )
        elif _target_capped and status == "incomplete":
            outcome["note"] = (
                "candidate evidence reached the scan cap; later matching "
                "rows may have been hidden"
            )
        elif status == "absent" and any(criteria.values()):
            outcome["note"] = (
                "no candidate matched the supplied attribute constraints"
            )
        elif status == "absent" and coincidences:
            outcome["note"] = (
                f"{len(coincidences)} numeric coincidence(s) in price/rate "
                "columns; no model-designation cell matched — not treated "
                "as product rows")
        if selection.get("ambiguous"):
            selection_note = "requested fields map to multiple columns"
            outcome["note"] = (
                f"{outcome['note']}; {selection_note}"
                if outcome.get("note") else selection_note
            )
        if alias_hits and not direct_hits:
            outcome["matched_alias"] = alias_hits[0].get("matched_alias")
            alias_note = (
                f"matched via alias '{outcome['matched_alias']}' "
                "(the exact requested name has no cell in this copy)"
            )
            outcome["note"] = (
                f"{outcome['note']}; {alias_note}"
                if outcome.get("note") else alias_note
            )
        if constrained_note:
            outcome["note"] = (
                f"{outcome.get('note')}; {constrained_note}"
                if outcome.get("note") else constrained_note
            )
        outcomes.append(outcome)
    digest = content_hash or sha256
    algorithm = content_hash_algorithm if content_hash else (
        "sha256" if sha256 else None
    )
    # A review's named fields are a contract: if the workbook has no matching
    # header, the read may still retrieve a row, but it cannot certify the
    # full review. Preserve the gaps as data (never silently drop them).
    required_field_gaps = (
        sorted({
            str(field)
            for outcome in outcomes
            if outcome.get("status") in ("found", "ambiguous")
            for field in (
                (outcome.get("field_selection") or {}).get(
                    "unmatched_fields") or []
            )
        })
        if require_requested_fields else []
    )
    return {
        "target_extraction_version": TARGET_EXTRACTION_VERSION,
        "provider": provider,
        "resource_id": resource_id,
        "file_name": file_name,
        "content_hash": digest,
        "content_hash_algorithm": algorithm,
        "ingested_at": ingested_at,
        "sha256": sha256,
        "byte_length": None,
        "sheets": sheets,
        "sheet_count": len(sheets),
        "all_sheets_searched": complete,
        "truncated": not complete or bool(truncated_sheets),
        "formula_status": (
            "cached" if formula_states and all(s == "cached" for s in formula_states)
            else "mixed" if formula_states else "not_present"
        ),
        "coverage": {
            "requested": requested,
            "outcomes": outcomes,
            "read_status": read_status,
            "absence_claimable": absence_claimable,
            "read_legs": read_legs,
            "unreadable_sheet_count": len(unreadable_sheets),
            "error_category": (
                _dominant_read_category(unreadable_categories)
                if read_failed_legs else None
            ),
            "required_fields": (
                list(requested_fields or [])
                if require_requested_fields else []
            ),
            "field_gaps": required_field_gaps,
            "complete": (
                complete
                and not required_field_gaps
                and all(
                    outcome["status"] in ("found", "ambiguous", "absent")
                    for outcome in outcomes
                )
            ),
        },
        "source_metadata": dict(source_metadata or {}),
        "coverage_limits": {
            "sheets_expected": len(entries),
            "sheets_scanned": sheets_scanned,
            "unreadable_sheets": unreadable_sheets,
            "unreadable_sheet_count": len(unreadable_sheets),
            "read_status": read_status,
            "absence_claimable": absence_claimable,
            "error_category": (
                _dominant_read_category(unreadable_categories)
                if read_failed_legs else None
            ),
            "coverage_unknown_sheets": coverage_unknown_sheets,
            "truncated_sheets": truncated_sheets,
            "target_evidence_cap": _TARGET_EVIDENCE_CAP,
            "target_evidence_capped": target_evidence_capped,
        },
    }


_SOURCE_COMPARISON_VERSION = 1
_PRICE_FIELDS = {"price", "cost", "amount", "rate", "value"}
_UNIT_FIELDS = {"quantity", "weight", "lead_time"}


def _comparison_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _explicit_unit(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text or _comparison_text(text) in {"unspecified", "unknown", "n/a", "none"}:
        return None
    return text


def _explicit_currency(value: Any) -> Optional[str]:
    text = str(value or "").strip().upper()
    if not text or text in {"UNSPECIFIED", "UNKNOWN", "N/A", "NONE"}:
        return None
    return text


def _comparison_number(value: Any) -> Optional[Decimal]:
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        decimal_tuple = value.as_tuple()
        if (
            len(decimal_tuple.digits) > 256
            or abs(int(decimal_tuple.exponent)) > 1000
        ):
            return None
        number = value
    else:
        text = str(value if value is not None else "").strip()
        if not text or len(text) > 256:
            return None
        negative = text.startswith("(") and text.endswith(")")
        if negative:
            text = text[1:-1].strip()
        leading_minus = bool(
            text.startswith("-")
            or re.match(r"^-\s*[$€£¥₹₩₽₺]", text)
            or re.match(r"^[$€£¥₹₩₽₺]\s*-", text)
        )
        matches = re.findall(
            r"(?<![\w.])[-+]?(?:\d{1,3}(?:[ ,]\d{3})+|\d+)"
            r"(?:\.\d+)?(?:[eE][-+]?\d{1,3})?(?![\w])",
            text,
        )
        normalized = {
            match.replace(" ", "").replace(",", "")
            for match in matches
        }
        if len(normalized) != 1:
            return None
        token = next(iter(normalized))
        try:
            number = Decimal(token)
        except InvalidOperation:
            return None
        if negative or leading_minus:
            number = -abs(number)
    if not number.is_finite():
        return None
    return number


def _comparison_source(observation: Dict[str, Any]) -> Dict[str, Any]:
    source = observation.get("source")
    return dict(source) if isinstance(source, dict) else {}


def _comparison_source_id(observation: Dict[str, Any]) -> str:
    source = _comparison_source(observation)
    return str(
        source.get("source_id")
        or source.get("id")
        or source.get("resource_id")
        or observation.get("source_id")
        or observation.get("resource_id")
        or "unknown"
    )


def _comparison_verified(observation: Dict[str, Any]) -> bool:
    return str(observation.get("verification") or "").lower() in {
        "verified",
        "stored",
        "calculated",
    }


def _text_target_match(text: str, target: str) -> Optional[re.Match[str]]:
    value = str(target or "").strip()
    if not value:
        return None
    return re.search(
        rf"(?<![A-Za-z0-9_-]){re.escape(value)}(?![A-Za-z0-9_-])",
        text,
        re.IGNORECASE,
    )


def _text_source_currency(text: str) -> Optional[str]:
    codes = {
        match.upper()
        for match in re.findall(
            r"\b(?:CAD|USD|EUR|GBP|AUD|NZD|JPY|CHF|INR|MXN|BRL|ZAR)\b",
            text or "",
            re.IGNORECASE,
        )
    }
    return next(iter(codes)) if len(codes) == 1 else None


def _text_source_basis(text: str) -> Optional[str]:
    parts: List[str] = []
    fob = re.search(
        r"\bFOB\s+([^.;\n]+)", text or "", re.IGNORECASE
    )
    if fob:
        parts.append("FOB " + fob.group(1).strip())
    if re.search(r"\b(?:excluding|ex\.?)\s+tax(?:es)?\b", text or "", re.IGNORECASE):
        parts.append("excluding taxes")
    return "; ".join(parts) or None


def _text_field_value(
    text: str, field: str, source_currency: Optional[str]
) -> Optional[str]:
    if field == "payment_terms":
        value = re.sub(r"\s+", " ", str(text or "").strip())
        return value[:80] if value else None
    if field in {"date", "certification_date", "expiration_date"}:
        match = re.search(
            r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\b",
            text,
        )
        return match.group(0) if match else None
    if field in {"version", "required_version"}:
        match = re.search(r"\b\d+(?:\.\d+){1,3}\b", text)
        return match.group(0) if match else None
    if field in _PRICE_FIELDS:
        patterns = (
            r"[$€£¥₹₩₽₺-]\s*-?\d[\d,]*(?:\.\d+)?",
            r"\b(?:CAD|USD|EUR|GBP|AUD|NZD|JPY|CHF|INR|MXN|BRL|ZAR)\s*"
            r"-?\d[\d,]*(?:\.\d+)?",
            r"-?\d[\d,]*\.\d{2}\b",
        )
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                return match.group(0)
        if source_currency:
            match = re.search(r"-?\d[\d,]*(?:\.\d+)?", text)
            if match:
                return f"{source_currency} {match.group(0)}"
        return None
    match = re.search(r"-?\d[\d,]*(?:\.\d+)?", text)
    return match.group(0).strip() if match else None


def _text_unit(text: str, field: str) -> Optional[str]:
    if field not in _UNIT_FIELDS and field not in _PRICE_FIELDS:
        return None
    source = str(text or "")
    per_unit = re.search(r"\bper\s+([A-Za-z%]+)\b", source, re.IGNORECASE)
    if per_unit:
        return per_unit.group(1)
    number = re.search(r"-?\d[\d,]*(?:\.\d+)?", source)
    if number is None:
        return None
    suffix = re.match(
        r"\s*([A-Za-z%]+)\b", source[number.end():]
    )
    if suffix and suffix.group(1).casefold() in _UNIT_TOKENS:
        return suffix.group(1)
    return None


def _text_organization(prefix: str) -> Optional[str]:
    text = re.sub(r"\b(?:no\.?|model|item|product|part)\b", " ", prefix or "")
    text = re.sub(r"[^A-Za-z0-9& -]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -:")
    if not text or len(text.split()) > 6:
        return None
    if _comparison_text(text) in {
        "requested",
        "requested machines",
        "requested items",
        "quote",
        "machine",
        "item",
        "product",
    }:
        return None
    return text


def observations_from_text(
    text: str,
    *,
    requested_entities: Sequence[str],
    requested_fields: Sequence[str],
    source: Dict[str, Any],
    verification: str = "verified",
) -> List[Dict[str, Any]]:
    source_data = dict(source or {})
    source_id = str(
        source_data.get("source_id")
        or source_data.get("id")
        or source_data.get("resource_id")
        or "text-source"
    )
    source_currency = _explicit_currency(
        source_data.get("currency") or _text_source_currency(text)
    )
    source_basis = str(
        source_data.get("basis") or _text_source_basis(text) or ""
    ).strip() or None
    received = str(
        source_data.get("effective_date")
        or source_data.get("received_date_time")
        or source_data.get("sent_date_time")
        or ""
    )
    effective_date = received[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", received) else None
    lines = str(text or "").splitlines()
    observations: List[Dict[str, Any]] = []
    for entity in requested_entities or []:
        entity_text = str(entity or "").strip()
        if not entity_text:
            continue
        for requested_field in requested_fields or []:
            field = _canonical_field_name(requested_field)
            for line_number, line in enumerate(lines, start=1):
                match = _text_target_match(line, entity_text)
                if match is None:
                    continue
                value_text = line[match.end():]
                raw_value = _text_field_value(
                    value_text, field, source_currency
                )
                if not raw_value:
                    continue
                organization = _text_organization(line[:match.start()])
                currency_match = re.search(
                    r"\b(CAD|USD|EUR|GBP|AUD|NZD|JPY|CHF|INR|MXN|BRL|ZAR)\b",
                    raw_value,
                    re.IGNORECASE,
                )
                line_currency = _text_source_currency(line)
                currency_symbols = set(
                    re.findall(r"[$€£¥₹₩₽₺]", raw_value)
                )
                if currency_match:
                    value_currency = currency_match.group(1).upper()
                elif line_currency:
                    value_currency = line_currency
                elif currency_symbols and currency_symbols != {"$"}:
                    value_currency = None
                else:
                    value_currency = source_currency
                line_basis = _text_source_basis(line) or source_basis
                observations.append(_normalise_comparison_observation({
                    "observation_id": f"{source_id}:{line_number}:{entity_text}:{field}",
                    "entity_id": entity_text,
                    "entity_attributes": (
                        {"organization": organization} if organization else {}
                    ),
                    "field": field,
                    "raw_value": raw_value,
                    "currency": value_currency,
                    "unit": _text_unit(value_text, field),
                    "basis": line_basis,
                    "field_meaning": field,
                    "effective_date": effective_date,
                    "observed_at": received or None,
                    "source": {
                        **source_data,
                        "source_id": source_id,
                        "source_type": source_data.get("source_type") or "text_source",
                        "version": source_data.get("version") or source_id,
                    },
                    "locator": {
                        "line": line_number,
                        "source_id": source_id,
                    },
                    "verification": verification,
                }))
    return observations


def _normalise_comparison_observation(observation: Dict[str, Any]) -> Dict[str, Any]:
    item = dict(observation or {})
    source = _comparison_source(item)
    field = _canonical_field_name(
        item.get("field") or item.get("column") or "value"
    )
    currency = _explicit_currency(item.get("currency"))
    unit = _explicit_unit(item.get("unit"))
    basis = str(
        item.get("basis")
        or item.get("price_basis")
        or ""
    ).strip() or None
    raw_value = str(
        item.get("raw_value")
        if item.get("raw_value") is not None
        else item.get("value") or ""
    )
    numeric = None if field in {
        "date", "certification_date", "expiration_date", "version",
        "required_version",
    } else _comparison_number(
        item.get("numeric_value")
        if item.get("numeric_value") is not None
        else raw_value
    )
    verification = str(item.get("verification") or "").strip().lower()
    if not verification:
        verification = "unverified" if raw_value else "field_missing"
    return {
        "observation_id": str(
            item.get("observation_id")
            or f"{_comparison_source_id(item)}:{item.get('entity_id')}:{field}"
        ),
        "entity_id": str(item.get("entity_id") or item.get("target") or ""),
        "entity_attributes": {
            str(key): str(value)
            for key, value in (item.get("entity_attributes") or {}).items()
            if value not in (None, "")
        },
        "field": field,
        "raw_value": raw_value,
        "numeric_value": str(numeric) if numeric is not None else None,
        "currency": currency,
        "unit": unit,
        "basis": basis,
        "effective_date": str(item.get("effective_date") or "").strip() or None,
        "observed_at": str(item.get("observed_at") or "").strip() or None,
        # SOURCE VERSION (owner correction 2026-10-10): the workbook
        # revision the observation was read at — carried THROUGH
        # normalization so reuse checks compare the same identity the
        # read recorded (finding_reuse_status).
        "source_version": (
            str(item.get("source_version") or "").strip() or None),
        "source_location": (
            str(item.get("source_location") or "").strip() or None),
        "field_meaning": str(
            item.get("field_meaning") or item.get("column") or ""
        ).strip() or None,
        "derivation": dict(item.get("derivation") or {}),
        "source": {
            **source,
            "source_id": _comparison_source_id(item),
            "source_type": source.get("source_type") or item.get("source_type"),
            "version": source.get("version") or item.get("version"),
            "temporal_role": source.get("temporal_role")
            or item.get("temporal_role"),
        },
        "locator": dict(item.get("locator") or {}),
        "verification": verification,
    }


def _entity_key(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).casefold()


def _entity_identity_reasons(
    left: Dict[str, Any], right: Dict[str, Any]
) -> List[str]:
    left_values = {
        _comparison_text(key): _comparison_text(value)
        for key, value in (left.get("entity_attributes") or {}).items()
    }
    right_values = {
        _comparison_text(key): _comparison_text(value)
        for key, value in (right.get("entity_attributes") or {}).items()
    }
    if not left_values and not right_values:
        return []
    if not left_values or not right_values:
        return ["identity_unresolved"]
    shared = set(left_values).intersection(right_values)
    if not shared:
        return ["identity_unresolved"]
    if any(left_values[key] != right_values[key] for key in shared):
        return ["identity_conflict"]
    return []


def _price_field_meaning(observation: Dict[str, Any]) -> str:
    text = _comparison_text(
        observation.get("field_meaning")
        or observation.get("column")
        or observation.get("field")
    ).replace("_", " ")
    if "wholesale" in text:
        return "wholesale"
    if "retail" in text:
        return "retail"
    if "msrp" in text or "list price" in text:
        return "list"
    if any(term in text for term in ("quote", "quoted", "supplier")):
        return "quoted"
    if text not in {"", "price", "cost", "amount", "value", "rate"}:
        return text
    source = observation.get("source") or {}
    if (
        str(source.get("source_type") or "") == "supplier_quote"
        or "quote" in _comparison_text(source.get("subject"))
    ):
        return "quoted"
    return "unspecified"


def _semantic_comparison_reasons(
    left: Dict[str, Any], right: Dict[str, Any]
) -> List[str]:
    reasons = list(_entity_identity_reasons(left, right))
    field = left.get("field")
    if field in _PRICE_FIELDS:
        left_meaning = _price_field_meaning(left)
        right_meaning = _price_field_meaning(right)
        if (
            left_meaning != right_meaning
            and "unspecified" not in {left_meaning, right_meaning}
        ):
            reasons.append("field_meaning_mismatch")
        left_currency = left.get("currency")
        right_currency = right.get("currency")
        if not left_currency or not right_currency:
            reasons.append("currency_unresolved")
        elif left_currency != right_currency:
            reasons.append("currency_mismatch")
        left_basis = _comparison_text(left.get("basis"))
        right_basis = _comparison_text(right.get("basis"))
        if not left_basis or not right_basis:
            reasons.append("basis_unresolved")
        elif left_basis != right_basis:
            reasons.append("basis_mismatch")
        left_unit = _comparison_text(left.get("unit"))
        right_unit = _comparison_text(right.get("unit"))
        if left_unit or right_unit:
            if not left_unit or not right_unit:
                reasons.append("unit_unresolved")
            elif left_unit != right_unit:
                reasons.append("unit_mismatch")
        source_types = {
            str(left.get("source", {}).get("source_type") or ""),
            str(right.get("source", {}).get("source_type") or ""),
        }
        if "artifact" not in source_types:
            if not left.get("effective_date") or not right.get("effective_date"):
                reasons.append("effective_date_unresolved")
            elif left.get("effective_date") != right.get("effective_date"):
                reasons.append("effective_date_differs")
    else:
        left_unit = _comparison_text(left.get("unit"))
        right_unit = _comparison_text(right.get("unit"))
        if left_unit or right_unit:
            if not left_unit or not right_unit:
                reasons.append("unit_unresolved")
            elif left_unit != right_unit:
                reasons.append("unit_mismatch")
    return list(dict.fromkeys(reasons))


def _numeric_relation(left: Dict[str, Any], right: Dict[str, Any]) -> str:
    left_number = left.get("numeric_value")
    right_number = right.get("numeric_value")
    if left_number is not None and right_number is not None:
        try:
            return "equal" if Decimal(str(left_number)) == Decimal(str(right_number)) else "different"
        except InvalidOperation:
            pass
    left_value = _comparison_text(left.get("raw_value"))
    right_value = _comparison_text(right.get("raw_value"))
    if not left_value or not right_value:
        return "unknown"
    return "equal" if left_value == right_value else "different"


def _compare_observation_pair(
    left: Dict[str, Any], right: Dict[str, Any]
) -> Dict[str, Any]:
    if (
        left.get("verification") == "field_missing"
        or right.get("verification") == "field_missing"
        or not left.get("raw_value")
        or not right.get("raw_value")
    ):
        status = "field_missing"
        reasons = ["field_missing"]
        comparable = False
        relation = "unknown"
    elif not _comparison_verified(left) or not _comparison_verified(right):
        status = "unverified"
        reasons = ["evidence_unverified"]
        comparable = False
        relation = _numeric_relation(left, right)
    else:
        reasons = _semantic_comparison_reasons(left, right)
        comparable = not reasons
        relation = _numeric_relation(left, right)
        if comparable and relation == "equal":
            status = "comparable_match"
        elif comparable and relation == "different":
            status = "comparable_changed"
        elif relation == "equal":
            status = "numeric_match_incomparable"
        elif relation == "different":
            status = "numeric_changed_incomparable"
        else:
            status = "unresolved"
            reasons.append("value_unresolved")
    return {
        "status": status,
        "comparable": comparable,
        "numeric_relation": relation,
        "reasons": list(dict.fromkeys(reasons)),
        "left_observation_id": left.get("observation_id"),
        "right_observation_id": right.get("observation_id"),
        "left_source_id": left.get("source", {}).get("source_id"),
        "right_source_id": right.get("source", {}).get("source_id"),
    }


def workbook_artifact_observations(
    artifact: Dict[str, Any]
) -> List[Dict[str, Any]]:
    source_metadata = dict((artifact or {}).get("source_metadata") or {})
    source = {
        "source_id": str(
            (artifact or {}).get("resource_id")
            or (artifact or {}).get("file_name")
            or "workbook"
        ),
        "source_type": "workbook",
        "version": (artifact or {}).get("content_hash"),
        "file_name": (artifact or {}).get("file_name"),
        "resource_id": (artifact or {}).get("resource_id"),
        "content_hash": (artifact or {}).get("content_hash"),
        "temporal_role": source_metadata.get("temporal_role"),
    }
    effective_date = (
        source_metadata.get("effective_date")
        or source_metadata.get("source_modified_at")
        or (artifact or {}).get("source_modified_at")
    )
    observations: List[Dict[str, Any]] = []
    coverage = (artifact or {}).get("coverage") or {}
    for outcome in coverage.get("outcomes") or []:
        if not isinstance(outcome, dict):
            continue
        target = str(outcome.get("target") or "")
        evidence_items = [
            item for item in outcome.get("evidence") or [] if isinstance(item, dict)
        ]
        selection = outcome.get("field_selection")
        if not isinstance(selection, dict):
            selection = (
                evidence_items[0].get("field_selection")
                if evidence_items else {}
            ) or {}
        requested_fields = [
            _canonical_field_name(field)
            for field in selection.get("requested_fields") or []
        ]
        value_records: List[Dict[str, Any]] = []
        for evidence in evidence_items:
            attributes: Dict[str, str] = {}
            for context in evidence.get("row_context") or []:
                if not isinstance(context, dict):
                    continue
                field_name = _canonical_field_name(context.get("field") or "")
                if field_name in {"organization", "category", "location"}:
                    attributes[field_name] = str(context.get("value") or "")
            for value in evidence.get("values") or evidence.get("prices") or []:
                if isinstance(value, dict):
                    value_records.append({
                        "value": value,
                        "evidence": evidence,
                        "attributes": attributes,
                    })
        if not value_records and requested_fields:
            for field in requested_fields:
                value_records.append({
                    "value": {"field": field, "value": ""},
                    "evidence": evidence_items[0] if evidence_items else {},
                    "attributes": {},
                })
        if not value_records:
            value_records.append({
                "value": {"field": "value", "value": ""},
                "evidence": evidence_items[0] if evidence_items else {},
                "attributes": {},
            })
        for record in value_records:
            value = record["value"]
            raw_value = str(
                value.get("value")
                if value.get("value") is not None
                else ""
            ).strip()
            field = _canonical_field_name(
                value.get("field") or value.get("column") or "value"
            )
            verification = "verified"
            if not raw_value or outcome.get("status") == "absent":
                verification = "field_missing"
            elif outcome.get("status") in {"ambiguous", "incomplete"}:
                verification = str(outcome.get("status"))
            evidence = record["evidence"]
            cell = str(value.get("cell") or evidence.get("cell") or "")
            sheet = str(evidence.get("sheet") or "")
            locator = {
                key: item
                for key, item in {
                    "sheet": sheet,
                    "cell": cell,
                    "row": evidence.get("row"),
                }.items()
                if item not in (None, "")
            }
            observations.append(_normalise_comparison_observation({
                "observation_id": (
                    f"workbook:{source['source_id']}:{target}:{field}:{cell or 'missing'}"
                ),
                "entity_id": target,
                "entity_attributes": record["attributes"],
                "field": field,
                "raw_value": raw_value,
                "currency": value.get("currency"),
                "unit": value.get("unit"),
                "basis": value.get("price_basis") or value.get("column"),
                "field_meaning": value.get("column"),
                "effective_date": effective_date,
                "observed_at": (artifact or {}).get("ingested_at"),
                "derivation": {
                    "formula": evidence.get("formula"),
                    "formula_state": value.get("formula_state")
                    or evidence.get("formula_state"),
                },
                "source": source,
                "locator": locator,
                "verification": verification,
            }))
    return observations


def designated_source_ids(
    text: str,
    observations: Sequence[Dict[str, Any]],
) -> List[str]:
    objective = _comparison_text(text)
    if not objective or re.search(
        r"\b(?:historical|archive|archived|old|prior|previous)\b|"
        r"\b(?:not|rather than|instead of|ignore|exclude|excluding|skip|"
        r"do not use|don't use|never use)\b",
        objective,
    ):
        return []
    designated: List[str] = []
    for observation in observations or []:
        if not isinstance(observation, dict):
            continue
        source = observation.get("source") or {}
        if (
            str(source.get("source_type") or "")
            not in {"message", "supplier_quote"}
            or not _comparison_verified(observation)
            or _comparison_text(source.get("temporal_role")) == "historical"
            or not source.get("source_id")
        ):
            continue
        descriptors = [
            source.get("source_id"),
            source.get("subject"),
            source.get("sender"),
            source.get("sender_name"),
            source.get("display_name"),
            *(
                (observation.get("entity_attributes") or {}).values()
                if isinstance(observation.get("entity_attributes"), dict)
                else ()
            ),
        ]
        normalized_descriptors = {
            _comparison_text(item)
            for item in descriptors
            if len(_comparison_text(item)) >= 3
        }
        if any(item in objective for item in normalized_descriptors):
            source_id = str(source.get("source_id"))
            if source_id not in designated:
                designated.append(source_id)
    return designated if len(designated) == 1 else []


def build_source_comparison(
    observations: Sequence[Dict[str, Any]],
    *,
    requested_entities: Sequence[str],
    requested_fields: Sequence[str],
    artifact_source_ids: Optional[Sequence[str]] = None,
    decision_source_ids: Optional[Sequence[str]] = None,
    authorized_actions: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    normalized = [
        _normalise_comparison_observation(item)
        for item in observations or []
        if isinstance(item, dict)
    ]
    artifact_ids = {str(item) for item in artifact_source_ids or [] if item}
    decision_ids = {str(item) for item in decision_source_ids or [] if item}
    actions_authorized = {
        str(item).strip().lower()
        for item in authorized_actions or []
        if str(item).strip()
    }
    edit_authorized = bool(
        actions_authorized.intersection({"edit_artifact", "update_artifact"})
    )
    outcomes: List[Dict[str, Any]] = []
    gaps: List[Dict[str, Any]] = []
    actions: List[Dict[str, Any]] = []
    blocked_actions: List[Dict[str, Any]] = []
    for entity in requested_entities or []:
        entity_key = _entity_key(entity)
        for requested_field in requested_fields or []:
            field = _canonical_field_name(requested_field)
            matching = [
                item
                for item in normalized
                if _entity_key(item.get("entity_id")) == entity_key
                and item.get("field") == field
            ]
            outcome: Dict[str, Any]
            if not matching:
                outcome = {
                    "entity_id": str(entity),
                    "field": field,
                    "status": "evidence_missing",
                    "comparisons": [],
                    "evidence": [],
                    "reasons": ["evidence_missing"],
                }
                outcomes.append(outcome)
                gaps.append({
                    "entity_id": str(entity),
                    "field": field,
                    "status": "evidence_missing",
                    "next_evidence_needed": f"verified {field} evidence for {entity}",
                })
                continue
            pairs: List[Dict[str, Any]] = []
            for index, left in enumerate(matching):
                for right in matching[index + 1:]:
                    pairs.append(_compare_observation_pair(left, right))
            statuses = [pair["status"] for pair in pairs]
            if not statuses and matching and all(
                item.get("verification") == "field_missing"
                for item in matching
            ):
                statuses = ["field_missing"]
            elif not statuses:
                statuses = ["evidence_missing"]
            has_comparable = any(
                status.startswith("comparable_") for status in statuses
            )
            has_incomparable = any(
                "incomparable" in status for status in statuses
            )
            if any(
                status in {"field_missing", "evidence_missing"}
                for status in statuses
            ):
                status = "partially_comparable" if has_comparable else (
                    "field_missing"
                    if "field_missing" in statuses
                    else "evidence_missing"
                )
            elif has_comparable and has_incomparable:
                status = "partially_comparable"
            elif any(status == "unverified" for status in statuses):
                status = (
                    "partially_comparable"
                    if has_comparable or has_incomparable
                    else "unverified"
                )
            elif "comparable_changed" in statuses:
                status = "comparable_changed"
            elif "comparable_match" in statuses:
                status = "comparable_match"
            elif "numeric_match_incomparable" in statuses:
                status = "numeric_match_incomparable"
            elif "numeric_changed_incomparable" in statuses:
                status = "numeric_changed_incomparable"
            elif any(status == "unverified" for status in statuses):
                status = "unverified"
            else:
                status = "unresolved"
            reasons = list(dict.fromkeys(
                reason for pair in pairs for reason in pair.get("reasons") or []
            ))
            if not reasons:
                reasons = (
                    ["field_missing"]
                    if status == "field_missing"
                    else ["evidence_missing"]
                    if status == "evidence_missing"
                    else ["value_unresolved"]
                    if status == "unresolved"
                    else []
                )
            outcome = {
                "entity_id": str(entity),
                "field": field,
                "status": status,
                "comparisons": pairs,
                "evidence": matching,
                "reasons": reasons,
            }
            outcomes.append(outcome)
            if status not in {"comparable_match", "comparable_changed"}:
                gaps.append({
                    "entity_id": str(entity),
                    "field": field,
                    "status": status,
                    "reasons": reasons,
                    "next_evidence_needed": (
                        f"matching currency, unit, basis, and effective date for {entity} {field}"
                    ),
                })
            artifact_obs = [
                item for item in matching
                if item.get("source", {}).get("source_id") in artifact_ids
            ]
            decision_obs = [
                item for item in matching
                if item.get("source", {}).get("source_id") in decision_ids
            ]
            if len(artifact_obs) == 1 and len(decision_obs) == 1:
                artifact_item = artifact_obs[0]
                decision_item = decision_obs[0]
                pair = _compare_observation_pair(artifact_item, decision_item)
                historical_pair = any(
                    _comparison_text(
                        item.get("source", {}).get("temporal_role")
                    ) == "historical"
                    for item in (artifact_item, decision_item)
                )
                if (
                    pair["status"] == "comparable_changed"
                    and not historical_pair
                    and _comparison_verified(artifact_item)
                    and _comparison_verified(decision_item)
                ):
                    action = {
                        "action_type": "edit_artifact",
                        "entity_id": str(entity),
                        "field": field,
                        "current_value": artifact_item.get("raw_value"),
                        "proposed_value": decision_item.get("raw_value"),
                        "expected": {
                            "raw_value": decision_item.get("raw_value"),
                            "currency": decision_item.get("currency"),
                            "unit": decision_item.get("unit"),
                            "basis": decision_item.get("basis"),
                            "field_meaning": _price_field_meaning(
                                decision_item
                            ),
                            "destination_field_meaning": (
                                _price_field_meaning(artifact_item)
                            ),
                            "entity_attributes": dict(
                                decision_item.get("entity_attributes") or {}
                            ),
                        },
                        "status": "ready" if edit_authorized else "not_authorized",
                        "authorized": edit_authorized,
                        "applied": False,
                        "evidence_ids": [
                            artifact_item.get("observation_id"),
                            decision_item.get("observation_id"),
                        ],
                    }
                    if edit_authorized:
                        actions.append(action)
                    else:
                        blocked_actions.append(action)
    historical = any(
        _comparison_text(item.get("source", {}).get("temporal_role")) == "historical"
        for item in normalized
    )
    implications: List[Dict[str, Any]] = []
    if not actions and not blocked_actions:
        historical_ids = [
            item.get("observation_id")
            for item in normalized
            if _comparison_text(
                item.get("source", {}).get("temporal_role")
            ) == "historical"
        ]
        implications.append({
            "statement": (
                "No draft value should change from the workbook evidence "
                "alone; the workbook is historical."
                if historical else (
                    "No draft value should change because the designated "
                    "source does not support a comparable change."
                    if decision_ids else
                    "No draft value should change because no source was "
                    "explicitly designated for the decision."
                )
            ),
            "verification": "derived",
            "evidence_ids": (
                historical_ids
                or [
                    item.get("observation_id")
                    for item in normalized
                ]
            )[:8],
        })
    if actions:
        implications.append({
            "statement": (
                f"{len(actions)} source-backed artifact change(s) are ready; "
                "none has been applied."
            ),
            "verification": "derived",
            "evidence_ids": list(dict.fromkeys(
                evidence_id
                for action in actions
                for evidence_id in action.get("evidence_ids") or []
            ))[:8],
        })
    if blocked_actions:
        implications.append({
            "statement": (
                f"{len(blocked_actions)} evidence-supported difference(s) were "
                "not converted into changes because no edit was authorized."
            ),
            "verification": "derived",
            "evidence_ids": list(dict.fromkeys(
                evidence_id
                for action in blocked_actions
                for evidence_id in action.get("evidence_ids") or []
            ))[:8],
        })
    outcome_count = len(outcomes)
    verified_numeric_matches = sum(
        outcome.get("status") == "numeric_match_incomparable"
        for outcome in outcomes
    )
    field_missing = sum(
        outcome.get("status") == "field_missing" for outcome in outcomes
    )
    return {
        "contract_version": _SOURCE_COMPARISON_VERSION,
        "coverage": {
            "requested_entities": [str(item) for item in requested_entities or []],
            "requested_fields": [
                _canonical_field_name(item) for item in requested_fields or []
            ],
            "outcome_count": outcome_count,
            "complete": bool(
                outcome_count
                and all(
                    outcome.get("status") in {"comparable_match", "comparable_changed"}
                    for outcome in outcomes
                )
            ),
            "verified_numeric_matches": verified_numeric_matches,
            "field_missing": field_missing,
            "outcomes": outcomes,
        },
        "evidence": normalized,
        "gaps": gaps,
        "implications": implications,
        "actions": actions,
        "blocked_actions": blocked_actions,
    }


def render_source_comparison(comparison: Dict[str, Any]) -> str:
    if not comparison:
        return ""
    coverage = comparison.get("coverage") or {}
    lines = [
        "SOURCE COMPARISON (structured evidence; no source is preferred "
        "unless the user explicitly designated it):",
        (
            f"coverage={coverage.get('outcome_count', 0)} requested outcome(s); "
            f"numeric matches with unresolved semantics="
            f"{coverage.get('verified_numeric_matches', 0)}; "
            f"field missing={coverage.get('field_missing', 0)}"
        ),
    ]
    for outcome in coverage.get("outcomes") or []:
        reasons = ", ".join(outcome.get("reasons") or []) or "none"
        lines.append(
            f"TARGET {outcome.get('entity_id')} / {outcome.get('field')}: "
            f"{str(outcome.get('status') or 'unresolved').upper()} "
            f"(reasons: {reasons})"
        )
        for pair in outcome.get("comparisons") or []:
            lines.append(
                "  "
                f"{pair.get('left_source_id')} vs {pair.get('right_source_id')}: "
                f"numeric={pair.get('numeric_relation')}; "
                f"comparable={pair.get('comparable')}"
            )
    for implication in comparison.get("implications") or []:
        lines.append(f"IMPLICATION: {implication.get('statement')}")
    for action in comparison.get("actions") or []:
        lines.append(
            "READY CHANGE (not applied): "
            f"{action.get('entity_id')} {action.get('field')} "
            f"{action.get('current_value')} -> {action.get('proposed_value')}"
        )
    for action in comparison.get("blocked_actions") or []:
        lines.append(
            "BLOCKED CHANGE (not authorized): "
            f"{action.get('entity_id')} {action.get('field')} "
            f"{action.get('current_value')} -> {action.get('proposed_value')}"
        )
    lines.append(
        "Use these comparisons to explain the decision. Do not silently convert "
        "currency or units, select a preferred source, treat recency as "
        "authority, or mutate an artifact without authorization."
    )
    return "\n".join(lines)


def render_workbook_artifact(artifact: Dict[str, Any]) -> str:
    """Render compact, citable coverage for the model evidence block."""
    if not artifact:
        return ""
    digest = artifact.get("content_hash") or artifact.get("sha256")
    algorithm = artifact.get("content_hash_algorithm")
    lines = [
        "WORKBOOK READ ARTIFACT: "
        f"{artifact.get('file_name') or 'unnamed file'} "
        f"(resource_id={artifact.get('resource_id')}, "
        f"content_hash={digest or 'unavailable'}"
        + (f" ({algorithm})" if algorithm else "")
        + f", ingested_at={artifact.get('ingested_at') or 'unavailable'}, "
        f"sheets={artifact.get('sheet_count')}, "
        f"all_sheets_searched={artifact.get('all_sheets_searched')}, "
        f"truncated={artifact.get('truncated')}, "
        f"formula_status={artifact.get('formula_status')})"
    ]
    coverage = artifact.get("coverage") or {}
    for outcome in coverage.get("outcomes") or []:
        target = outcome.get("target")
        status = outcome.get("status")
        refs = []
        for item in outcome.get("evidence") or []:
            ref = f"{item.get('sheet')}!{item.get('cell')}"
            value = item.get("value")
            if value:
                ref += f"={value}"
            refs.append(ref)
        lines.append(
            f"TARGET {target}: {status.upper()}"
            + (f" | {'; '.join(refs[:8])}" if refs else "")
        )
        if str(status or "") == TARGET_UNAVAILABLE:
            # Spelled out for the reply model: a bare "UNAVAILABLE" next to an
            # empty evidence list reads like an absence, and the model has no
            # other way to learn that the source would not open.
            lines.append(
                f"  RETRIEVAL FAILURE: the source could not be read (error "
                f"category: {outcome.get('error_category') or 'unknown'}). "
                f"Report a failed read for {target} — do NOT report it as "
                f"'not found' and do NOT claim it is absent."
            )
        for item in (outcome.get("evidence") or [])[:2]:
            selection = item.get("field_selection") or {}
            values = item.get("values") or item.get("prices") or []
            if selection.get("ambiguous"):
                _selection_labels = (
                    selection.get("duplicate_labels")
                    or selection.get("ambiguous_fields")
                    or []
                )
                lines.append(
                    "  FIELD SELECTION: AMBIGUOUS; requested fields map to "
                    f"multiple columns ({', '.join(_selection_labels)})"
                )
            for value in values:
                field = value.get("field") or value.get("column") or "value"
                unit = value.get("unit")
                unit_label = f" | unit={unit}" if unit else ""
                currency = value.get("currency")
                if currency and currency != "unspecified":
                    currency_label = f"currency={currency}"
                elif _VALUE_HEADER_RE.search(str(field)):
                    currency_label = (
                        "currency=UNLABELED (no ISO code or symbol in the "
                        "header/format; basis is the column header VERBATIM "
                        "— no conversion applied, do not infer one)"
                    )
                else:
                    currency_label = "currency=n/a"
                lines.append(
                    f"  VALUE {target} | {value.get('cell')} | "
                    f"{value.get('value')} | field={field} | "
                    f"basis={value.get('price_basis') or field}{unit_label} | "
                    f"{currency_label} | "
                    f"formula_state={value.get('formula_state')}"
                )
    if artifact.get("coverage_limits"):
        lines.append(
            "WORKBOOK COVERAGE LIMITS: "
            + json.dumps(artifact["coverage_limits"], sort_keys=True, default=str)
        )
    if coverage.get("field_gaps"):
        lines.append(
            "WORKBOOK FIELD GAPS: "
            + ", ".join(str(g) for g in coverage["field_gaps"])
            + " — the review's named field(s) have no matching header; do not "
              "certify the full review from this read."
        )
    if not coverage.get("complete", False):
        lines.append("WORKBOOK COVERAGE: INCOMPLETE")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# VERIFIED-FIELD COMPARISON REPLY (L2 narration defect, 2026-10-19)
#
# The served S3 comparison reply claimed a wrong approved date twice while
# the retrieved excerpt carried the correct guarded field. The typed-field
# machinery above can represent the values; these helpers adapt the
# document/canvas case to it and render a deterministic, user-facing
# comparison so free-form narration cannot replace verified values.
# No date-specific rule: every value comes from the typed field vocabulary
# (`_canonical_field_name` / `_text_field_value`) or the assembler's
# recorded `field_associations`.
# ---------------------------------------------------------------------------


_VERIFIED_COMPARISON_FIELDS = frozenset({
    "date", "certification_date", "expiration_date",
    "version", "required_version", "price", "quantity", "weight",
    "lead_time", "payment_terms",
})


def _canvas_body_text(content: Any) -> str:
    if isinstance(content, dict):
        for key in ("content", "body", "canvas_content"):
            value = content.get(key)
            if isinstance(value, str):
                return value
        return json.dumps(content, ensure_ascii=False, default=str)
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False, default=str)


def _display_text(value: Any) -> str:
    """User-facing value/name display without casefolding."""
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _field_values_in_text(text: Any, field: str) -> set:
    """Values of one typed field mentioned anywhere in a reply.

    Reuses the canonical field vocabulary's own extractor on sentence and
    clause chunks, collecting EVERY mention (a same-sentence correct-first/
    wrong-second contradiction must not depend on extraction order)."""
    values = set()
    chunks = re.split(
        r"[\n.!?;,]|\b(?:and|while|whereas|but|versus|vs\.?)\b",
        str(text or ""), flags=re.IGNORECASE)
    for chunk in chunks:
        value = _text_field_value(chunk, field, None)
        if value:
            values.add(str(value).strip())
    return values


def observations_from_key_value_text(
    text: str,
    *,
    entity_id: str,
    requested_fields: Sequence[str],
    source: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Typed observations from a single-entity key/value text (canvas).

    Reuses the same field vocabulary and value extractors as the workbook
    paths; a line is only read as a field when its label maps to a
    requested canonical field and the extractor returns a value."""
    fields = {_canonical_field_name(f) for f in requested_fields or []}
    source_data = dict(source or {})
    source_id = str(source_data.get("source_id") or "text-source")
    source_data.setdefault("source_type", "artifact")
    source_data.setdefault("version", source_id)
    out: List[Dict[str, Any]] = []
    for line_number, line in enumerate(str(text or "").splitlines(), start=1):
        match = re.match(
            r"\s*([A-Za-z][A-Za-z0-9 _()/.-]{0,60}?)\s*[:=]\s*(.+?)\s*$",
            line)
        if not match:
            continue
        label = match.group(1).strip()
        value_text = match.group(2)
        field = _canonical_field_name(label)
        line_entity = entity_id
        if field not in fields:
            # A subject may ride the label ("Machine A valid until: ..."):
            # try the longest trailing field-alias phrase and keep the
            # prefix as the subject. Still no date/field-specific rule —
            # the same canonical vocabulary decides.
            words = label.split()
            field = ""
            for take in range(min(6, len(words)), 0, -1):
                candidate = " ".join(words[-take:])
                candidate_field = _canonical_field_name(candidate)
                if candidate_field in fields:
                    field = candidate_field
                    prefix = " ".join(words[:-take]).strip()
                    if (prefix and prefix.casefold() not in {
                            "approved", "current", "draft", "the",
                            "our", "your"}):
                        line_entity = prefix
                    break
        if field not in fields:
            continue
        raw_value = _text_field_value(value_text, field, None)
        if not raw_value:
            continue
        out.append(_normalise_comparison_observation({
            "observation_id": (
                f"{source_id}:{line_number}:{line_entity}:{field}"),
            "entity_id": line_entity,
            "field": field,
            "raw_value": raw_value,
            "field_meaning": field,
            "source": {**source_data, "source_id": source_id},
            "locator": {"line": line_number, "source_id": source_id},
            "verification": "verified",
        }))
    return out


def observations_from_field_associations(
    entries: Sequence[Dict[str, Any]],
    *,
    entity_id: str,
    requested_fields: Sequence[str],
) -> List[Dict[str, Any]]:
    """Typed observations from the assembler's recorded associations.

    ``field_associations`` is the F-C2 verified evidence carrier
    (anchor -> value -> span); only associations with a value become
    observations, so a missing value stays missing (no invented match)."""
    fields = [str(f) for f in requested_fields or [] if str(f).strip()]
    out: List[Dict[str, Any]] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        assoc_map = entry.get("field_associations")
        if not isinstance(assoc_map, dict):
            continue
        file_name = str(entry.get("file_name") or entry.get("title") or "")
        source_id = str(
            entry.get("source_id") or entry.get("observation_id")
            or file_name or "source")
        for field in fields:
            key = field if field in assoc_map else _canonical_field_name(field)
            association = assoc_map.get(key)
            if not isinstance(association, dict) or not association.get("value"):
                continue
            subject = str(association.get("subject") or "").strip() or entity_id
            out.append(_normalise_comparison_observation({
                "observation_id": f"{source_id}:{subject}:{field}",
                "entity_id": subject,
                "field": field,
                "raw_value": association.get("value"),
                "field_meaning": field,
                "subject": association.get("subject"),
                "source": {
                    "source_id": file_name or source_id,
                    "source_type": entry.get("source") or "ingested",
                    "version": entry.get("content_hash") or file_name
                    or source_id,
                },
                "verification": "verified",
            }))
    return out


def render_verified_comparison_reply(
    comparison: Dict[str, Any], *, artifact_source_id: str,
    source_label: Optional[str] = None,
) -> str:
    """Deterministic user-facing text for a verified field comparison."""
    if not comparison:
        return ""
    coverage = comparison.get("coverage") or {}
    outcomes = [o for o in (coverage.get("outcomes") or [])
                if isinstance(o, dict)]
    if not outcomes:
        return ""
    lines = [
        "Verified comparison (the values below are read directly from the "
        "retrieved source; wording does not replace them):"
    ]
    if coverage.get("request_complete"):
        lines.append(
            "Scope: all requested typed fields below are compared.")
    elif coverage.get("broader_requested"):
        lines.append(
            "Scope: the fields below are compared; named gaps remain and "
            "the broader comparison is open.")
    else:
        lines.append(
            "Scope: only the requested typed field(s) below are compared; "
            "other differences are not assessed.")
    for outcome in outcomes:
        field = _display_text(outcome.get("field")).replace("_", " ")
        target = _display_text(outcome.get("entity_id"))
        target_prefix = f"{target} / " if target else ""
        status = str(outcome.get("status") or "unresolved")
        reasons = ", ".join(
            _display_text(r) for r in (outcome.get("reasons") or [])
            if _display_text(r)) or "none"
        evidence = [e for e in (outcome.get("evidence") or [])
                    if isinstance(e, dict)]
        draft = next(
            (e for e in evidence
             if _display_text(e.get("source", {}).get("source_id"))
             .casefold()
             == _display_text(artifact_source_id).casefold()), None)
        source_entry = next(
            (e for e in evidence
             if _display_text(e.get("source", {}).get("source_id"))
             .casefold()
             != _display_text(artifact_source_id).casefold()), None)
        source_name = (
            _display_text(source_entry.get("source", {}).get("source_id"))
            if source_entry else "")
        draft_value = (_display_text(draft.get("raw_value"))
                       if draft else "")
        source_value = (_display_text(source_entry.get("raw_value"))
                        if source_entry else "")
        if status == "comparable_match" and draft_value and source_value:
            lines.append(
                f"- {target_prefix}{field}: draft {draft_value} = "
                f"{source_name} {source_value} (match)")
        elif status in {"comparable_changed", "numeric_changed_incomparable"} \
                and draft_value and source_value:
            lines.append(
                f"- {target_prefix}{field}: draft {draft_value} vs "
                f"{source_name} {source_value} (difference)")
        elif status == "numeric_match_incomparable" \
                and draft_value and source_value:
            lines.append(
                f"- {target_prefix}{field}: draft {draft_value} = "
                f"{source_name} {source_value} (values equal; semantics "
                "not comparable)")
        elif (status in {"partially_comparable", "unverified", "unresolved"}
              and draft_value and source_value):
            lines.append(
                f"- {target_prefix}{field}: draft {draft_value} vs "
                f"{source_name or source_label or 'the retrieved source'} "
                f"{source_value} ({status}; reasons: {reasons}) — "
                "the comparison is not complete.")
        else:
            lines.append(
                f"- {target_prefix}{field}: no verified value from "
                f"{source_name or source_label or 'the retrieved source'} — "
                "a match or difference cannot be claimed.")
    lines.append("No canvas change was made by this comparison.")
    return "\n".join(lines)


def comparison_request_shaped(message: str) -> bool:
    """General comparison/verification intent (not a value/phrase blacklist)."""
    try:
        from core.turn_program import is_comparison_request

        if is_comparison_request(message):
            return True
    except Exception:  # noqa: BLE001 — classifier optional
        pass
    return bool(re.search(
        r"\b(?:compare|match|matches|differ|differs|difference|same|"
        r"consistent|align|discrepan|verify)\w*",
        str(message or ""), re.IGNORECASE))


def accepted_comparison_scope(
    accepted_request: Dict[str, Any], message: str = "",
) -> bool:
    """Whether the accepted request asks for a BROAD comparison.

    The accepted interpretation's requested-fields/constraints are the
    request contract. Broad means the contract names OTHER FIELDS to assess
    ("all comparable quotation fields", "any differing fields"), not merely
    that the turn contains comparison vocabulary or a generic difference
    check ("does it still match?", "flag anything that differs" about the
    requested date). This distinction keeps a date-only follow-up from
    inheriting an earlier turn's broader field obligation.

    Explicit narrowing/negation ("only compare the date", "do not compare
    anything else") wins over a broad field contract. The rule consumes the
    accepted contract, not a raw-message domain phrase list.
    """
    if not isinstance(accepted_request, dict):
        return False
    candidates = []
    for key in ("constraints", "requested_fields"):
        values = accepted_request.get(key)
        if isinstance(values, list):
            candidates.extend(str(v) for v in values if str(v or "").strip())
    _NARROWING = re.compile(
        r"(?:\b(?:do\s+not|don't)\b[^\n]{0,50}"
        r"\b(?:compare|check|assess|verify|look\s+at)\b)"
        r"|(?:\b(?:only|just)\b[^\n]{0,30}"
        r"\b(?:compare|check|assess|verify|look\s+at)\b)"
        r"|\bnothing\s+else\b|\bexcept\b"
        # Explicit ignore/relevance language: the rest of the document is
        # OUT of scope, even though "everything else"/"the rest" are
        # broad markers when they are the requested scope.
        r"|\b(?:ignore|leave|keep)\b[^\n]{0,40}"
        r"\b(?:everything|anything|the\s+rest)\b"
        r"|\b(?:everything|anything)\s+else\s+(?:is\s+)?"
        r"(?:fine|okay|unchanged|can\s+stay|stays?)\b"
        r"|\bthe\s+rest\b[^\n]{0,40}"
        r"\b(?:can\s+stay|stays?|unchanged|as\s+is|fine)\b"
        r"|\b(?:don't|do\s+not)\s+(?:compare|check|assess|verify)\b"
        r"[^\n]{0,30}\b(?:anything|everything|the\s+rest)\b",
        re.IGNORECASE)
    # A broad field contract names plural field/attribute nouns after a
    # universal/other marker. A concrete date phrase ("any date
    # difference") does NOT match, even though it carries "any".
    _BROAD_FIELD = re.compile(
        r"\b(?:all|every|other|remaining|additional|any)\b"
        r"(?:\s+\w+){0,3}\s+"
        r"(?:fields?|attributes?|columns?|properties?|metrics?|"
        r"values?|data)\b"
        # A universal marker directly on the difference noun ("all
        # differences", "any differences", "every difference"). A
        # CONCRETE field between the marker and the noun ("any date
        # difference") is narrow and deliberately does not match.
        r"|\b(?:all|every|any|other|remaining|additional)\s+"
        r"(?:differences?|discrepanc(?:y|ies))\b"
        r"|\b(?:all|any|other|remaining|additional|differing)\s+"
        r"(?:fields?|attributes?|columns?|properties?|metrics?|values?)\b"
        r"|\b(?:everything|anything)\s+else\b"
        r"|\b(?:all|any)\s+of\s+(?:it|them|these|those)\b"
        r"|\bevery\s+part\b"
        r"|\bthe\s+rest\b"
        r"|\b(?:check|compare|assess|verify|against|consistent|matches?|"
        r"differs?)\b[^\n]{0,60}\beverything\b"
        r"|\beverything\b[^\n]{0,60}\b(?:against|consistent|matches?|"
        r"differs?)\b"
        r"|\b(?:don't|do\s+not)\s+miss\s+(?:any\s+)?"
        r"(?:differences?|discrepanc(?:y|ies))\b"
        r"|\b(?:comparable|quotation)\s+fields?\b",
        re.IGNORECASE)
    # The USER's own broad instruction is part of the request contract even
    # when the interpretation's requested_fields list only names the primary
    # field. "Flag anything that differs" is a whole-document obligation,
    # not a date-only match question. Explicit narrowing still wins.
    _BROAD_MESSAGE = re.compile(
        # "flag anything that differs" / "check everything that differs"
        r"\b(?:flag|report|identify|list|show|assess|check)\b"
        r"[^\n]{0,40}\b(?:anything|everything)\b"
        r"[^\n]{0,30}\b(?:differs?|differences?|discrepanc(?:y|ies))\b"
        # "flag any differences" / "flag all other differences". A
        # concrete field between the quantifier and the noun ("flag any
        # date difference") is NARROW and deliberately does not match.
        r"|\b(?:flag|report|identify|list|show|assess|check)\b"
        r"[^\n]{0,40}\b(?:all|any|other)\b"
        r"(?:\s+(?:other|remaining|additional|differing|further|new|"
        r"more|unexpected|extra|notable|material))?\s+"
        r"(?:differs?|differences?|discrepanc(?:y|ies))\b",
        re.IGNORECASE)
    relevant = [text for text in candidates
                if comparison_request_shaped(text)
                or re.search(r"\b(?:fields?|attributes?|columns?|"
                             r"properties?|metrics?|comparable)\b",
                             text, re.IGNORECASE)]
    message_text = str(message or "").strip()
    if not relevant and message_text:
        relevant = [message_text]
    if not relevant:
        return False
    if any(_NARROWING.search(text) for text in relevant):
        return False
    if message_text and _NARROWING.search(message_text):
        return False
    if message_text and _BROAD_MESSAGE.search(message_text):
        return True
    return any(_BROAD_FIELD.search(text) for text in relevant)

def comparison_missing_limitation(
    *,
    canvas: Dict[str, Any],
    requirement: Dict[str, Any],
    source_label: str = "",
) -> Optional[str]:
    """A truthful limitation for a comparison that was not recorded.

    Uses only the attached canvas and the accepted requirement: it states
    the draft value(s) it can read, names the source it retrieved, and
    leaves the comparison explicitly open. It never invents a source value
    or a difference.
    """
    if not isinstance(canvas, dict) or not isinstance(requirement, dict):
        return None
    fields = [str(f).strip() for f in (requirement.get("fields") or [])
              if str(f).strip()]
    if not fields:
        return None
    body = _canvas_body_text(canvas.get("content"))
    if not body:
        return None
    entity = str(canvas.get("title") or canvas.get("name") or "draft")
    canvas_id = str(canvas.get("canvas_id") or canvas.get("id")
                    or "canvas-artifact")
    observations = observations_from_key_value_text(
        body, entity_id=entity,
        requested_fields=list(_FIELD_ALIASES.keys()),
        source={"source_id": canvas_id, "source_type": "artifact",
                "version": canvas_id})
    by_field = {
        str(observation.get("field") or ""): observation
        for observation in observations
        if str(observation.get("field") or "")}
    labels = [field.replace("_", " ") for field in fields]
    label_text = ", ".join(labels)
    source = str(source_label or "").strip()
    if not source:
        source = _display_text(
            ((requirement.get("identity") or {}).get("file_name"))
            or ((requirement.get("file") or {}).get("file_name"))
            or "") or "the retrieved source"
    text = (
        f"I retrieved {source}, but the comparison itself was not "
        f"recorded this turn, so I cannot confirm whether the requested "
        f"{label_text} matches or differs.")
    draft_bits = []
    for field in fields:
        observation = by_field.get(field) or by_field.get(
            _canonical_field_name(field))
        value = _display_text((observation or {}).get("raw_value"))
        if value:
            draft_bits.append(f"{field.replace('_', ' ')} is {value}")
    if draft_bits:
        text += " The draft's " + "; ".join(draft_bits) + "."
    text += (
        " Broader comparison obligation: OPEN — the source value was not "
        "verified this turn.")
    return text


def verified_comparison_reply(
    *,
    message: str,
    reply: str,
    canvas: Dict[str, Any],
    source_observations: Sequence[Dict[str, Any]],
    requirement: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Deterministic verified comparison for a typed-field turn.

    Returns ``None`` when the turn has no typed-field requirement or no
    values to compare. When the model reply does not carry every verified
    source value, the reply is REPLACED with the deterministic comparison;
    otherwise the comparison is appended so the user always sees the
    verified values."""
    fields = [str(f) for f in ((requirement or {}).get("fields") or [])
              if str(f).strip()]
    fields = [f for f in fields
              if _canonical_field_name(f) in _VERIFIED_COMPARISON_FIELDS]
    if not fields or not isinstance(canvas, dict):
        return None
    if not source_observations:
        # A draft-only question is not a comparison: do not inject a
        # source limitation or replace the answer.
        return None
    # WRONG-SOURCE / AMBIGUOUS-SOURCE PROTECTION: when the requirement
    # names the source, only that source's observations may supply
    # values; several distinct source identities cannot produce a
    # deterministic replacement. An AMBIGUOUS or UNRESOLVED named
    # reference composes NOTHING — retrieval may have returned one of
    # several candidates, but choosing it here would silently select a
    # source the request did not disambiguate.
    _identity = (requirement or {}).get("identity") or {}
    if str(_identity.get("state") or "") in ("ambiguous", "unresolved"):
        return None
    _required_name = _display_text(
        _identity.get("file_name")
        or ((requirement or {}).get("file") or {}).get("file_name")
        or "")
    if _required_name:
        source_observations = [
            observation for observation in source_observations
            if _display_text(observation.get("file_name")
                             or observation.get("title")).casefold()
            == _required_name.casefold()]
        if not source_observations:
            return None
    _source_names = {
        _display_text(observation.get("file_name")
                      or observation.get("title") or "").casefold()
        for observation in source_observations
        if _display_text(observation.get("file_name")
                         or observation.get("title") or "")
    }
    if len(_source_names) > 1:
        return None
    _compare_shaped = comparison_request_shaped(message)
    if not _compare_shaped:
        return None
    broader_requested = bool(
        (requirement or {}).get("broader_comparison"))
    body = _canvas_body_text(canvas.get("content"))
    entity = str(canvas.get("title") or canvas.get("name") or "draft")
    canvas_id = str(canvas.get("canvas_id") or canvas.get("id")
                    or "canvas-artifact")
    parse_fields = list(_FIELD_ALIASES.keys())
    explicit_fields = [f for f in fields if f]
    draft_observations = observations_from_key_value_text(
        body, entity_id=entity, requested_fields=parse_fields,
        source={"source_id": canvas_id, "source_type": "artifact",
                "version": canvas_id})
    # Source values: recorded associations are authoritative for the
    # explicit fields; the bounded excerpt supplies the additional fields
    # a broader "flag anything that differs" comparison needs.
    source_associations = observations_from_field_associations(
        source_observations, entity_id=entity,
        requested_fields=explicit_fields)
    source_excerpt_observations: List[Dict[str, Any]] = []
    for observation in source_observations:
        excerpt = str(observation.get("excerpt") or "")
        if not excerpt:
            continue
        source_excerpt_observations.extend(observations_from_key_value_text(
            excerpt, entity_id=entity, requested_fields=parse_fields,
            source={
                "source_id": _display_text(
                    observation.get("file_name")
                    or observation.get("title") or "source"),
                "source_type": observation.get("source") or "ingested",
                "version": observation.get("content_hash")
                or observation.get("file_name") or "source",
            }))
    source_by_field: Dict[str, Dict[str, Any]] = {}
    for observation in source_excerpt_observations:
        source_by_field[str(observation.get("field") or "")] = observation
    for observation in source_associations:
        source_by_field[str(observation.get("field") or "")] = observation
    source_typed = [o for o in source_by_field.values() if o]
    if not draft_observations and not source_typed:
        return None
    draft_fields = {str(o.get("field") or "") for o in draft_observations}
    source_fields = {str(o.get("field") or "") for o in source_typed}
    # REQUEST COVERAGE (owner correction 2026-10-19): a broader "flag any
    # other differences" request must assess every typed field the
    # ARTIFACT exposes, not only the fields both sides happened to
    # associate. A field present only on the draft remains a named gap
    # (the request stays partial), never silently outside the comparison.
    broader_fields = sorted(draft_fields & _VERIFIED_COMPARISON_FIELDS)
    requested_fields = list(dict.fromkeys(
        explicit_fields + (broader_fields if broader_requested else [])))
    if not requested_fields:
        return None
    entities: List[str] = []
    for observation in [*draft_observations, *source_typed]:
        name = str(observation.get("entity_id") or "").strip()
        if name and name not in entities:
            entities.append(name)
    if not entities:
        entities = [entity]
    decision_ids = sorted({
        str(o.get("source", {}).get("source_id") or "")
        for o in source_typed
        if o.get("source", {}).get("source_id")})
    comparison = build_source_comparison(
        [*draft_observations, *source_typed],
        requested_entities=entities,
        requested_fields=requested_fields,
        artifact_source_ids=[canvas_id],
        decision_source_ids=decision_ids,
    )
    coverage = comparison.get("coverage") or {}
    field_coverage_complete = bool(coverage.get("complete"))
    request_complete = bool(field_coverage_complete)
    coverage["broader_requested"] = broader_requested
    coverage["field_coverage_complete"] = field_coverage_complete
    coverage["request_complete"] = request_complete
    coverage["open_obligations"] = [
        f"{outcome.get('entity_id')} / {outcome.get('field')}"
        for outcome in (coverage.get("outcomes") or [])
        if isinstance(outcome, dict)
        and str(outcome.get("status") or "") not in {
            "comparable_match", "comparable_changed"}
    ]
    source_label = next(
        (str(o.get("file_name") or o.get("title") or "")
         for o in source_observations or []
         if str(o.get("file_name") or o.get("title") or "").strip()), "")
    deterministic = render_verified_comparison_reply(
        comparison, artifact_source_id=canvas_id,
        source_label=source_label or None)
    if not deterministic:
        return None
    if not request_complete:
        deterministic += (
            "\nBroader comparison obligation: OPEN — the unassessed "
            "fields above remain to be verified.")
    verified_values = [
        _display_text(o.get("raw_value")) for o in source_typed
        if _display_text(o.get("raw_value"))]
    return {
        "comparison": comparison,
        "reply": deterministic,
        "replaced": True,
        "contradiction": False,
        "verified_values": verified_values,
        "field_coverage_complete": field_coverage_complete,
        "request_complete": request_complete,
        "broader_requested": broader_requested,
    }
