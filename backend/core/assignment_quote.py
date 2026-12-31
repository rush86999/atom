"""Deterministic line-item (quote) calculation over evidence-backed inputs.

Business meaning (customer, SKU, price basis, discount policy) stays in the
caller's descriptors and teaching. This module only:

* validates typed money/quantity/unit/currency inputs with Decimal;
* resolves scoped discount rules without guessing applicability;
* computes each line and the document total with an explicit rounding
  authority; and
* returns a replayable receipt naming every input, rule and evidence source.

It is registered as the ``quote.calculate`` assignment adapter. No provider
call happens here, and no missing currency/unit/tax/rounding is defaulted.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from typing import Any, Dict, List, Optional, Sequence, Tuple

from openpyxl.utils import get_column_letter

from core.assignment_executor import (
    NeedsContext,
    register_assignment_adapter,
)
from core.assignment_plan import canonical_sha256
from core.employee_business_outcomes import confirmed_lead_time, quote_wait_steps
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
    same_role_value,
    source_identity,
    validate_role_value,
)

#: Currencies are data. They are validated for structural identity, never
#: converted implicitly.
_KNOWN_CURRENCIES = {"CAD", "USD", "EUR", "GBP", "AUD", "INR", "NZD", "JPY"}

_ROUNDING_MODES = {"half_up": ROUND_HALF_UP}


class QuoteInputError(ValueError):
    """A typed input failed validation; arithmetic must not proceed."""


def _decimal(raw: Any, field: str) -> Decimal:
    if raw is None or str(raw).strip() == "":
        raise QuoteInputError(f"{field} is required")
    if isinstance(raw, float) and raw != raw:  # NaN without importing math
        raise QuoteInputError(f"{field} must be a finite decimal")
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError) as exc:
        raise QuoteInputError(f"{field} is not numeric: {raw!r}") from exc
    if not value.is_finite():
        raise QuoteInputError(f"{field} must be a finite decimal")
    return value


def _money_text(value: Decimal, scale: int, *, preserve_rate: bool = False) -> str:
    quant = Decimal(1).scaleb(-scale)
    rounded = value.quantize(quant, rounding=ROUND_HALF_UP)
    if preserve_rate and value != rounded:
        return str(value)
    return str(rounded)


#: Rule keys that describe identity, provenance or applicability rather than
#: the commercial result. Everything else participates in the material
#: pricing signature, so an unrecognised cap/basis field cannot make two
#: genuinely different rules look equivalent.
_RULE_METADATA_KEYS = frozenset({
    "lesson_id", "revision", "name", "id", "rule_id", "description",
    "when", "effective_from", "effective_to", "source", "source_version",
    "source_ref", "taught_at", "created_at", "updated_at", "authority",
    "label", "notes", "priority",
})

_LINE_CONTEXT_KEYS = (
    "customer", "customer_id", "category", "currency", "price_basis",
    "region", "segment", "tier",
)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _is_missing(value: Any) -> bool:
    return value is None or _text(value) == ""


def _normalize_material(value: Any) -> Any:
    """Canonical, JSON-safe-ish form for comparing pricing behaviour.

    Decimal-equivalent numeric spellings compare equal (``5`` == ``5.00``).
    Unrecognised rule fields are retained: assuming an unknown field has no
    commercial meaning is exactly how a differing cap or basis gets silently
    applied.
    """
    if isinstance(value, dict):
        return tuple(sorted(
            (str(key), _normalize_material(item))
            for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_normalize_material(item) for item in value)
    if isinstance(value, bool):
        return ("bool", "true" if value else "false")
    text = _text(value)
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        return ("text", text.casefold())
    if not number.is_finite():
        return ("text", text.casefold())
    if number == 0:
        number = Decimal("0")
    return ("number", format(number.normalize(), "f"))


_SUPPORTED_RULE_KEYS = frozenset(_RULE_METADATA_KEYS) | frozenset({
    "rate", "type", "basis", "discount_type",
})
_SUPPORTED_RATE_TYPES = frozenset({"rate", "percent", "percentage"})


def validate_discount_rules(rules: Sequence[Dict[str, Any]]) -> None:
    """Reject pricing semantics this calculator does not implement.

    The arithmetic applies a simple fractional rate.  Caps, fixed amounts,
    tiers, formulas and unknown material fields are refused explicitly before
    any selection or calculation; applying only the rate would misprice the
    line.  This is the explicit safe boundary, not a silent fallback.
    """
    for index, raw in enumerate(rules or []):
        if not isinstance(raw, dict):
            raise QuoteInputError(
                f"discount rule {index + 1} must be an object")
        rule_name = str(raw.get("name") or raw.get("lesson_id")
                        or f"rule {index + 1}")
        unknown = sorted(set(raw) - _SUPPORTED_RULE_KEYS)
        if unknown:
            raise QuoteInputError(
                f"discount rule {rule_name!r} uses unsupported material "
                f"field(s): {', '.join(unknown)}. Only a simple rate is "
                "implemented.")
        if "when" in raw:
            when = raw["when"]
            if not isinstance(when, dict):
                raise QuoteInputError(
                    f"discount rule {rule_name!r} condition 'when' must be "
                    "an object mapping condition names to scalar values.")
            for raw_key, expected in when.items():
                if not isinstance(raw_key, str) or not raw_key.strip():
                    raise QuoteInputError(
                        f"discount rule {rule_name!r} condition keys must be "
                        "nonblank strings.")
                if isinstance(expected, (dict, list, tuple, set, frozenset)):
                    raise QuoteInputError(
                        f"discount rule {rule_name!r} condition "
                        f"{raw_key!r} must be a scalar value, not a collection.")
                if _is_missing(expected):
                    raise QuoteInputError(
                        f"discount rule {rule_name!r} condition "
                        f"{raw_key!r} must have a nonblank scalar value.")
        for field in ("type", "basis", "discount_type"):
            value = _text(raw.get(field)).lower()
            if value and value not in _SUPPORTED_RATE_TYPES:
                raise QuoteInputError(
                    f"discount rule {rule_name!r} uses unsupported {field} "
                    f"{value!r}; only a rate discount is implemented.")
        rate_text = _text(raw.get("rate"))
        if not rate_text:
            raise QuoteInputError(
                f"discount rule {rule_name!r} has no rate")
        try:
            rate = Decimal(rate_text)
        except (InvalidOperation, ValueError) as exc:
            raise QuoteInputError(
                f"discount rule {rule_name!r} rate is not numeric") from exc
        if not rate.is_finite() or rate < 0 or rate > 1:
            raise QuoteInputError(
                f"discount rule {rule_name!r} rate must be a fraction "
                "between 0 and 1")
        effective_bounds = {}
        for field in ("effective_from", "effective_to"):
            value = _text(raw.get(field))
            if not value:
                continue
            try:
                parsed = date.fromisoformat(value)
            except (TypeError, ValueError) as exc:
                raise QuoteInputError(
                    f"discount rule {rule_name!r} {field} must be a valid "
                    f"calendar date in strict YYYY-MM-DD format, got "
                    f"{value!r}") from exc
            if parsed.isoformat() != value:
                raise QuoteInputError(
                    f"discount rule {rule_name!r} {field} must use strict "
                    f"YYYY-MM-DD format, got {value!r}")
            effective_bounds[field] = parsed
        if (
            "effective_from" in effective_bounds
            and "effective_to" in effective_bounds
            and effective_bounds["effective_from"] > effective_bounds["effective_to"]
        ):
            raise QuoteInputError(
                f"discount rule {rule_name!r} effective_from "
                f"{effective_bounds['effective_from'].isoformat()} is after "
                f"effective_to {effective_bounds['effective_to'].isoformat()}")


def _pricing_signature(rule: Dict[str, Any]) -> Tuple[Any, ...]:
    """The material commercial result of one rule.

    Rate is compared numerically; every other non-metadata field is included
    verbatim (normalised), so caps, basis or future pricing fields cannot be
    ignored by the equivalence check.
    """
    payload = rule if isinstance(rule, dict) else {}
    signature: Dict[str, Any] = {}
    for key, value in payload.items():
        key_text = str(key)
        if key_text.startswith("_") or key_text in _RULE_METADATA_KEYS:
            continue
        signature[key_text] = _normalize_material(value)
    rate = payload.get("rate")
    signature["rate"] = _normalize_material(
        "0" if _is_missing(rate) else rate)
    return tuple(sorted(signature.items()))


_NO_RULE_SIGNATURE = _pricing_signature({})


def _rule_specificity(rule: Dict[str, Any]) -> int:
    when = rule.get("when") if isinstance(rule.get("when"), dict) else {}
    return len([key for key, value in when.items()
                if str(key).strip() and not _is_missing(value)])


def _parse_iso_date(field: str, value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise QuoteInputError(
            f"{field} must be a valid calendar date in strict "
            f"YYYY-MM-DD format, got {value!r}") from exc
    if parsed.isoformat() != value:
        raise QuoteInputError(
            f"{field} must use strict YYYY-MM-DD format, got {value!r}")
    return parsed


def _effective_state(rule: Dict[str, Any], as_of: str) -> str:
    """Applicability of a dated rule: true, false or unknown.

    A missing date is unknown when the rule is dated -- it is never treated
    as "not effective" or "effective", because either assumption could pick
    the wrong governing discount.
    """
    effective_from = _text(rule.get("effective_from"))
    effective_to = _text(rule.get("effective_to"))
    if not effective_from and not effective_to:
        return "true"
    as_of_text = _text(as_of)
    if not as_of_text:
        return "unknown"
    as_of_date = _parse_iso_date("as_of", as_of_text)
    if effective_from and as_of_date < _parse_iso_date(
            "effective_from", effective_from):
        return "false"
    if effective_to and as_of_date > _parse_iso_date(
            "effective_to", effective_to):
        return "false"
    return "true"


def _rule_state(
    rule: Dict[str, Any], line: Dict[str, Any], as_of: str,
) -> Tuple[str, List[str]]:
    """Classify one rule as true, false or unknown.

    A definitively false condition makes the whole conjunction false even
    when another condition is missing. Missing conditions are retained as
    unknown; they are never collapsed into false.
    """
    when = rule.get("when") if isinstance(rule.get("when"), dict) else {}
    missing: List[str] = []
    for raw_key, expected in when.items():
        key = str(raw_key)
        actual = line.get(key)
        if _is_missing(actual):
            if key not in missing:
                missing.append(key)
            continue
        if key in ("unit", "item_id", "sku"):
            if _text(actual) != _text(expected):
                return "false", []
        elif _text(actual).casefold() != _text(expected).casefold():
            return "false", []
    effective = _effective_state(rule, as_of)
    if effective == "false":
        return "false", []
    if missing:
        return "unknown", missing
    if effective == "unknown":
        return "unknown", ["effective_date"]
    return "true", []


def _line_identity(line: Dict[str, Any]) -> Dict[str, str]:
    return {
        "item_id": _text(line.get("item_id") or line.get("sku")),
        "sku": _text(line.get("sku")),
        "unit": _text(line.get("unit")),
        "pack_size": _text(line.get("pack_size")),
    }


def _line_accepted_context(line: Dict[str, Any]) -> Dict[str, str]:
    return {
        key: _text(line.get(key))
        for key in _LINE_CONTEXT_KEYS
        if not _is_missing(line.get(key))
    }


def _source_version_entry(
    scope: str, raw: Dict[str, Any],
) -> Optional[Dict[str, str]]:
    if not isinstance(raw, dict):
        return None
    resource_id = _text(
        raw.get("resource_id") or raw.get("dataset_name")
        or raw.get("external_id") or raw.get("path"))
    source_version = _text(
        raw.get("source_version") or raw.get("version")
        or raw.get("content_hash") or raw.get("sha256"))
    if not resource_id and not source_version:
        return None
    return {
        "scope": scope,
        "resource_id": resource_id,
        "source_version": source_version,
    }


def _line_source_versions(line: Dict[str, Any]) -> List[Dict[str, str]]:
    entries: List[Dict[str, str]] = []
    source_ref = _source_version_entry("line", line.get("source_ref") or {})
    if source_ref:
        entries.append(source_ref)
    for raw in line.get("evidence") or []:
        entry = _source_version_entry("line_evidence", raw)
        if entry:
            entries.append(entry)
    return sorted(entries, key=lambda item: (
        item.get("scope", ""), item.get("resource_id", ""),
        item.get("source_version", "")))


def _candidate_summary(rule: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "lesson_id": rule.get("lesson_id"),
        "rule_id": rule.get("rule_id"),
        "revision": rule.get("revision"),
        "name": rule.get("name"),
        "when": dict(rule.get("when") or {}),
        "rate": str(rule.get("rate")),
        "authority": rule.get("authority"),
        "source": rule.get("source"),
        "source_version": rule.get("source_version"),
        "source_ref": dict(rule.get("source_ref") or {}),
        "effective_from": rule.get("effective_from"),
        "effective_to": rule.get("effective_to"),
        "specificity": _rule_specificity(rule),
    }


def _collect_missing_fields(
    entries: Sequence[Dict[str, Any]],
) -> List[str]:
    fields: List[str] = []
    for entry in entries:
        for key in entry.get("missing") or []:
            if key not in fields:
                fields.append(key)
    return fields


def _display_field(key: str) -> str:
    return "effective date" if key == "effective_date" else key.replace("_", " ")


def _discount_gap(
    line: Dict[str, Any],
    *,
    concept: str,
    mode: str,
    reason: str,
    question: str,
    missing_fields: Sequence[str],
    candidates: Sequence[Dict[str, Any]],
    kind: str = "business_decision",
) -> Dict[str, Any]:
    identity = _line_identity(line)
    item = identity["item_id"] or "line"
    fields = [str(field) for field in missing_fields if str(field).strip()]
    binding_key = (
        f"{_discount_binding_prefix(mode, item, fields)}:"
        f"{item.encode('utf-8').hex()}")
    binding = {
        "binding_key": binding_key,
        "mode": mode,
        "line_item_id": item,
        "line_identity": identity,
        "missing_fields": fields,
        "candidate_rules": [_candidate_summary(rule) for rule in candidates],
        "accepted_context": _line_accepted_context(line),
        "source_versions": _line_source_versions(line),
    }
    gap = {
        "concept": concept,
        "reason": reason,
        "question": question,
        "item": item,
        "affected_subjects": [item],
        "checked_evidence": [
            str(rule.get("lesson_id") or rule.get("name") or "")
            for rule in candidates
        ],
        "missing_fields": fields,
        "candidate_rules": binding["candidate_rules"],
        "binding_key": binding_key,
        "inputs": {
            "binding_key": binding_key,
            "quote_discount": binding,
        },
        "kind": kind,
        "waiting": {
            "state": "waiting_for_person",
            "party": "pricing owner",
            "resume_on": "answer",
            "detail": reason,
        },
    }
    if kind == "missing_evidence":
        gap.update({
            "next_retrieval": (
                "confirm the line qualifier through the authorized source"),
            "next_action": (
                "read the authorized customer/product evidence and retry"),
        })
    return gap


def resolve_discount_rule(
    line: Dict[str, Any],
    rules: Sequence[Dict[str, Any]],
    *,
    as_of: str = "",
) -> Optional[Dict[str, Any]]:
    """Resolve the one governing discount rule for a line.

    Every rule is classified true, false or unknown. More specific
    established rules override broader ones, equal-specificity established
    rules must agree on material pricing, and any unknown rule that could
    supersede or conflict with the winner is retained as a live possibility.
    A decision is returned only when every remaining possibility prices the
    line identically; otherwise the caller receives a durable clarification.
    """
    validate_discount_rules(rules)
    evaluated: List[Dict[str, Any]] = []
    for raw in rules or []:
        if not isinstance(raw, dict):
            continue
        state, missing = _rule_state(raw, line, as_of)
        evaluated.append({
            "rule": raw,
            "specificity": _rule_specificity(raw),
            "state": state,
            "missing": missing,
            "pricing": _pricing_signature(raw),
        })
    established = [
        item for item in evaluated if item["state"] == "true"]
    unknown = [
        item for item in evaluated if item["state"] == "unknown"]

    if established:
        top = max(item["specificity"] for item in established)
        winners = [
            item for item in established if item["specificity"] == top]
        signatures = {item["pricing"] for item in winners}
        if len(signatures) > 1:
            winner_rules = [item["rule"] for item in winners]
            raise NeedsContext(_discount_gap(
                line,
                concept="discount_rule_conflict",
                mode="conflict",
                reason="equally specific discounts conflict",
                question=(
                    "Which discount governs this line? The applicable "
                    "instructions disagree."),
                missing_fields=[],
                candidates=winner_rules,
            ))
        winner = winners[0]
        # A lower-specificity unknown rule can never beat this winner. Only
        # rules at least as specific, with a different commercial result,
        # remain live possibilities.
        relevant = [
            item for item in unknown
            if item["specificity"] >= top
            and item["pricing"] != winner["pricing"]
        ]
        if not relevant:
            return dict(winner["rule"])
        fields = _collect_missing_fields(relevant)
        candidates = [winner["rule"]] + [item["rule"] for item in relevant]
        display = ", ".join(_display_field(field) for field in fields)
        raise NeedsContext(_discount_gap(
            line,
            concept="discount_scope",
            mode="scope",
            reason=(
                "a scoped discount rule could change the governing price "
                "and its qualifier is not established"),
            question=(
                f"Which {display} applies to this line? A taught discount "
                "could change the governing price depending on it."),
            missing_fields=fields,
            candidates=candidates,
            kind="missing_evidence",
        ))

    if unknown:
        signatures = {item["pricing"] for item in unknown}
        if signatures <= {_NO_RULE_SIGNATURE}:
            # Every live rule prices the line at no discount, so no question
            # can change the commercial result.
            return None
        fields = _collect_missing_fields(unknown)
        display = ", ".join(_display_field(field) for field in fields)
        candidates = [item["rule"] for item in unknown]
        raise NeedsContext(_discount_gap(
            line,
            concept="discount_scope",
            mode="scope",
            reason=(
                "no discount rule is established yet; a scoped rule could "
                "change the governing price"),
            question=(
                f"Which {display} applies to this line? A taught discount "
                "could change the governing price depending on it."),
            missing_fields=fields,
            candidates=candidates,
            kind="missing_evidence",
        ))
    return None


_SERVICE_KIND_FIELDS = (
    "kind", "item_kind", "line_kind", "item_type", "line_type", "type",
    "product_type", "category",
)
_SERVICE_KIND_VALUES = frozenset({"service", "services", "labor", "labour"})
_TIME_VISIT_UNITS = frozenset({
    "hour", "hours", "hr", "hrs", "minute", "minutes", "min", "mins",
    "day", "days", "week", "weeks", "month", "months", "year", "years",
    "visit", "visits", "session", "sessions",
})
_FEE_ALLOWED_KEYS = frozenset({
    "name", "id", "description", "label", "rate", "amount", "basis",
    "taxable", "included", "currency", "source", "source_ref",
})


def _unit_token(value: Any) -> str:
    return _text(value).casefold()


def _explicit_service_line(line: Dict[str, Any]) -> bool:
    for key in ("service", "is_service"):
        if line.get(key) is True:
            return True
    for key in _SERVICE_KIND_FIELDS:
        value = line.get(key)
        if _is_missing(value):
            continue
        token = _text(value).casefold()
        if token in _SERVICE_KIND_VALUES or token.endswith("_service"):
            return True
    for key in ("service_kind", "service_type"):
        if not _is_missing(line.get(key)):
            return True
    return False


def _is_service_line(
    line: Dict[str, Any], unit: str, price_basis: str,
) -> bool:
    if _explicit_service_line(line):
        return True
    return (
        price_basis == "rate"
        and _unit_token(unit) in _TIME_VISIT_UNITS
    )


def _descriptor_currency(
    raw: Dict[str, Any], label: str, currency: str,
) -> None:
    value = raw.get("currency")
    if _is_missing(value):
        return
    actual = _text(value).upper()
    if actual != currency:
        raise QuoteInputError(
            f"{label} currency {actual} does not match document currency "
            f"{currency}")


def _parse_tax_descriptor(
    raw: Any, label: str, currency: str,
) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        if label == "tax":
            raise QuoteInputError(
                "tax must be an explicit descriptor, e.g. {'basis':'none'}")
        raise QuoteInputError(f"{label} must be an explicit tax descriptor")
    _descriptor_currency(raw, label, currency)
    basis = _text(raw.get("basis")).lower()
    if basis not in ("none", "zero", "exempt", "amount", "rate"):
        raise QuoteInputError(
            f"{label} must name its basis: none, amount or rate")
    has_rate = not _is_missing(raw.get("rate"))
    has_amount = not _is_missing(raw.get("amount"))
    raw_inclusive = raw.get("inclusive", False)
    if raw_inclusive is None:
        raw_inclusive = False
    if not isinstance(raw_inclusive, bool):
        raise QuoteInputError(f"{label}.inclusive must be true or false")
    inclusive = raw_inclusive
    freight_taxable: Optional[bool] = None
    if "freight_taxable" in raw:
        if label != "tax":
            raise QuoteInputError(
                f"{label}.freight_taxable is only supported on the "
                "document tax descriptor")
        raw_freight_taxable = raw.get("freight_taxable")
        if not isinstance(raw_freight_taxable, bool):
            raise QuoteInputError(
                "tax.freight_taxable must be true or false")
        freight_taxable = raw_freight_taxable
    if freight_taxable is True and basis != "rate":
        raise QuoteInputError(
            "tax.freight_taxable requires an explicit exclusive rate tax")
    if basis == "rate":
        if has_amount:
            raise QuoteInputError(
                f"{label} cannot combine a rate with an amount")
        if not has_rate:
            raise QuoteInputError(f"{label} rate basis requires rate")
        rate = _decimal(raw.get("rate"), f"{label}.rate")
        if rate < 0 or rate > 1:
            raise QuoteInputError(
                f"{label}.rate must be a fraction between 0 and 1")
        if freight_taxable is True and inclusive:
            raise QuoteInputError(
                "tax.freight_taxable cannot be combined with inclusive tax")
        return {
            "basis": "rate", "rate": rate, "amount": None,
            "inclusive": inclusive, "freight_taxable": freight_taxable,
        }
    if basis == "amount":
        if has_rate:
            raise QuoteInputError(
                f"{label} cannot combine a rate with an amount")
        if inclusive:
            raise QuoteInputError(
                f"{label}.inclusive is only supported for rate tax")
        if not has_amount:
            raise QuoteInputError(f"{label} amount basis requires amount")
        amount = _decimal(raw.get("amount"), f"{label}.amount")
        if amount < 0:
            raise QuoteInputError(f"{label}.amount must not be negative")
        return {
            "basis": "amount", "rate": None, "amount": amount,
            "inclusive": False, "freight_taxable": freight_taxable,
        }
    if has_rate or has_amount:
        raise QuoteInputError(
            f"{label} {basis} basis cannot carry a rate or amount")
    if inclusive:
        raise QuoteInputError(
            f"{label}.inclusive is only supported for rate tax")
    return {
        "basis": basis, "rate": None, "amount": None, "inclusive": False,
        "freight_taxable": freight_taxable,
    }


def _parse_fee_descriptors(
    fees: Any, currency: str,
) -> List[Dict[str, Any]]:
    if fees is None:
        return []
    if not isinstance(fees, (list, tuple)):
        raise QuoteInputError("fees must be a list of fee descriptors")
    parsed: List[Dict[str, Any]] = []
    seen_names = set()
    seen_ids = set()
    for index, raw in enumerate(fees):
        label = f"fee {index + 1}"
        if not isinstance(raw, dict):
            raise QuoteInputError(f"{label} must be an object")
        unknown = sorted(set(raw) - _FEE_ALLOWED_KEYS)
        if unknown:
            raise QuoteInputError(
                f"{label} uses unsupported field(s): {', '.join(unknown)}")
        name = _text(raw.get("name"))
        if not name:
            raise QuoteInputError(f"{label} requires a name")
        name_key = name.casefold()
        if name_key in seen_names:
            raise QuoteInputError(f"duplicate fee charge {name!r}")
        seen_names.add(name_key)
        fee_id = _text(raw.get("id"))
        if fee_id:
            id_key = fee_id.casefold()
            if id_key in seen_ids:
                raise QuoteInputError(f"duplicate fee id {fee_id!r}")
            seen_ids.add(id_key)
        _descriptor_currency(raw, label, currency)
        included = raw.get("included", False)
        if included is None:
            included = False
        if not isinstance(included, bool):
            raise QuoteInputError(
                f"{label} included must be true or false")
        has_rate = not _is_missing(raw.get("rate"))
        has_amount = not _is_missing(raw.get("amount"))
        basis_raw = raw.get("basis")
        if _is_missing(basis_raw):
            if has_rate and not included:
                raise QuoteInputError(
                    f"{label} requires an explicit basis: "
                    "pre_tax or post_tax")
            basis = "pre_tax"
        else:
            basis = _text(basis_raw).lower()
        if basis not in ("pre_tax", "post_tax"):
            raise QuoteInputError(
                f"{label} basis must be pre_tax or post_tax")
        taxable_value = raw.get("taxable")
        if ("taxable" in raw and taxable_value is not None
                and not isinstance(taxable_value, bool)):
            raise QuoteInputError(
                f"{label} taxable must be true or false")
        if included:
            if taxable_value is True:
                raise QuoteInputError(
                    f"{label} included fee cannot be taxable")
            taxable = False
        else:
            if "taxable" not in raw or taxable_value is None:
                raise QuoteInputError(
                    f"{label} requires explicit taxable true or false")
            taxable = taxable_value
            if basis == "post_tax" and taxable:
                raise QuoteInputError(
                    f"{label} post_tax fee cannot be taxable")
        if not has_rate and not has_amount and not included:
            raise QuoteInputError(
                f"{label} needs an explicit rate or amount")
        rate: Optional[Decimal] = None
        if has_rate:
            rate = _decimal(raw.get("rate"), f"{label}.rate")
            if rate < 0 or rate > 1:
                raise QuoteInputError(
                    f"{label}.rate must be a fraction between 0 and 1")
        flat: Optional[Decimal] = None
        if has_amount:
            flat = _decimal(raw.get("amount"), f"{label}.amount")
            if flat < 0:
                raise QuoteInputError(
                    f"{label}.amount must not be negative")
        source_ref = raw.get("source_ref")
        parsed.append({
            "name": name,
            "id": fee_id,
            "description": _text(raw.get("description")),
            "basis": basis,
            "included": included,
            "taxable": taxable,
            "rate": rate,
            "flat": flat,
            "source_ref": (
                dict(source_ref) if isinstance(source_ref, dict) else {}),
        })
    return parsed


def _line_tax_override_present(line: Any) -> bool:
    if not isinstance(line, dict) or "tax" not in line:
        return False
    value = line.get("tax")
    if value is None:
        return False
    if isinstance(value, str) and not value.strip():
        return False
    return True


def _has_tax_fee_extension(
    line_items: Sequence[Any], tax: Any, fees: Any,
) -> bool:
    if fees is not None:
        if isinstance(fees, (list, tuple)):
            if len(fees) > 0:
                return True
        else:
            return True
    for raw in line_items or []:
        if isinstance(raw, dict) and "freight_taxable" in raw:
            return True
        if _line_tax_override_present(raw):
            return True
    if isinstance(tax, dict):
        if "freight_taxable" in tax:
            return True
        inclusive = tax.get("inclusive")
        if inclusive not in (None, False, "", 0):
            return True
    return False


def _tax_fee_extension_gap(reason: str) -> Dict[str, Any]:
    return {
        "concept": "quote_tax_fee_extension",
        "reason": reason,
        "question": (
            "Tax and fee extensions cannot be applied to this quote without "
            "recompiling its accepted terms. Recompile the quote terms and "
            "retry?"),
        "kind": "missing_evidence",
        "next_retrieval": (
            "recompile the quote work request with explicit tax and fee "
            "terms"),
        "next_action": "recompile the quote terms and retry",
    }


def _allocate_fixed_tax(
    rows: Sequence[Dict[str, Any]],
    line_tax_values: List[Optional[Decimal]],
    total: Decimal,
    scale: int,
) -> None:
    from decimal import ROUND_FLOOR
    count = len(rows)
    if count == 0:
        return
    nets = [Decimal(row["net"]) for row in rows]
    scale_factor = Decimal(10) ** scale
    total_minor = int(
        (total * scale_factor).to_integral_value(rounding=ROUND_FLOOR))
    net_places = max(
        (-net.as_tuple().exponent for net in nets
         if net.as_tuple().exponent < 0),
        default=0,
    )
    net_factor = 10 ** net_places
    net_units = [
        int((net * net_factor).to_integral_value(rounding=ROUND_FLOOR))
        for net in nets
    ]
    total_net_units = sum(net_units)
    if count == 1 or total_net_units <= 0:
        allocations = [0] * (count - 1) + [total_minor]
    else:
        remainders: List[int] = []
        allocations = []
        for units in net_units:
            allocation, remainder = divmod(
                total_minor * units, total_net_units)
            allocations.append(allocation)
            remainders.append(remainder)
        residual = total_minor - sum(allocations)
        order = sorted(
            range(count),
            key=lambda index: (-remainders[index], index),
        )
        for offset in range(residual):
            allocations[order[offset % count]] += 1
    for index, row in enumerate(rows):
        amount = Decimal(allocations[index]) / scale_factor
        amount_text = _money_text(amount, scale)
        line_tax_values[index] = Decimal(amount_text)
        row["tax"] = amount_text


def _fee_detail(
    fee: Dict[str, Any],
    record: Optional[Dict[str, Any]],
    currency: str,
    scale: int,
) -> Dict[str, Any]:
    base = record["base"] if record else Decimal("0")
    charge = record["charge"] if record else Decimal("0")
    tax = record["tax"] if record else Decimal("0")
    return {
        "name": fee["name"],
        "description": fee["description"] or fee["name"],
        "basis": fee["basis"],
        "currency": currency,
        "included": fee["included"],
        "taxable": fee["taxable"],
        "rate": (
            str(fee["rate"]) if fee.get("rate") is not None else None),
        "flat_amount": (
            _money_text(fee["flat"], scale)
            if fee.get("flat") is not None else None),
        "base": _money_text(base, scale),
        "amount": _money_text(charge, scale),
        "charge": _money_text(charge, scale),
        "tax": _money_text(tax, scale),
        "total": _money_text(charge + tax, scale),
    }


def _fee_row(
    record: Dict[str, Any], currency: str, scale: int,
) -> Dict[str, Any]:
    fee = record["fee"]
    charge = record["charge"]
    charge_text = _money_text(charge, scale)
    return {
        "item_id": f"fee:{fee['name']}",
        "description": fee["description"] or fee["name"],
        "quantity": "1",
        "unit": "fee",
        "pack_size": "",
        "unit_price": charge_text,
        "price_basis": "fee",
        "currency": currency,
        "gross": charge_text,
        "discount_rate": "0",
        "discount_amount": _money_text(Decimal("0"), scale),
        "net": charge_text,
        "discount_rule": {"authority": "fee", "name": fee["name"]},
        "source_ref": dict(fee.get("source_ref") or {}),
        "evidence": [],
        "tax": _money_text(record["tax"], scale),
        "kind": "fee",
        "fee_name": fee["name"],
    }


def calculate_line_items(
    *,
    line_items: Sequence[Dict[str, Any]],
    currency: str,
    freight: Any,
    tax: Any,
    discount_rules: Optional[Sequence[Dict[str, Any]]] = None,
    as_of: str = "",
    rounding: str = "half_up",
    scale: int = 2,
    rounding_authority: str = "currency_minor_unit",
    source_evidence: Optional[Sequence[Dict[str, Any]]] = None,
    gross_margin: Optional[Decimal] = None,
    fees: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Compute a line-item document total with an exact receipt."""
    if not isinstance(line_items, (list, tuple)) or not line_items:
        raise QuoteInputError("at least one line item is required")
    validate_discount_rules(discount_rules or [])
    currency = str(currency or "").strip().upper()
    if not currency:
        raise QuoteInputError(
            "currency is required; it is never inferred from country or source")
    mode = str(rounding or "").strip().lower()
    if mode not in _ROUNDING_MODES:
        raise QuoteInputError(f"unsupported rounding authority '{rounding}'")
    try:
        scale = int(scale)
    except (TypeError, ValueError) as exc:
        raise QuoteInputError("rounding scale must be an integer") from exc
    if scale < 0 or scale > 6:
        raise QuoteInputError("rounding scale must be between 0 and 6")
    if gross_margin is not None and _has_tax_fee_extension(
            line_items, tax, fees):
        raise NeedsContext(_tax_fee_extension_gap(
            "tax and fee extensions are not supported with a gross margin"))
    global_tax = _parse_tax_descriptor(tax, "tax", currency)
    parsed_fees = _parse_fee_descriptors(fees, currency)
    has_line_override = any(
        _line_tax_override_present(raw) for raw in line_items)
    if has_line_override and global_tax["basis"] == "amount":
        raise QuoteInputError(
            "a fixed document tax amount cannot be combined with per-line "
            "tax overrides")
    for fee in parsed_fees:
        if (not fee["included"] and fee["taxable"]
                and global_tax["basis"] == "amount"):
            raise QuoteInputError(
                f"fee {fee['name']!r} is taxable but tax is a fixed amount")

    seen_identity: Dict[str, Dict[str, Any]] = {}
    computed: List[Dict[str, Any]] = []
    line_tax_values: List[Optional[Decimal]] = []
    line_tax_metas: List[Dict[str, Any]] = []
    any_override = False
    any_inclusive = False
    with localcontext() as ctx:
        ctx.prec = 28
        for index, raw in enumerate(line_items):
            line = dict(raw or {})
            if "freight_taxable" in line:
                raise QuoteInputError(
                    f"line {index + 1} cannot set freight_taxable; it is "
                    "a document-level tax setting")
            item_id = str(
                line.get("item_id") or line.get("sku") or "").strip()
            if not item_id:
                raise QuoteInputError(
                    f"line {index + 1} requires an item_id/sku")
            identity_key = item_id
            identity = {
                "unit": _text(line.get("unit")),
                "pack_size": str(line.get("pack_size") or "").strip(),
            }
            previous = seen_identity.get(identity_key)
            if previous is not None and previous != identity:
                raise NeedsContext({
                    "concept": "packaging_identity",
                    "reason": (
                        "the same item id appears with different packaging "
                        "or units"),
                    "question": (
                        f"Which packaging/unit applies to {item_id}?"),
                    "affected_subjects": [item_id],
                    "checked_evidence": [
                        f"unit={previous['unit'] or 'unstated'}",
                        f"pack_size={previous['pack_size'] or 'unstated'}",
                        f"unit={identity['unit'] or 'unstated'}",
                        f"pack_size={identity['pack_size'] or 'unstated'}",
                    ],
                    "kind": "business_decision",
                })
            seen_identity[identity_key] = identity

            unit = str(line.get("unit") or "").strip()
            if not unit:
                raise NeedsContext({
                    "concept": "unit_of_measure",
                    "reason": "the line has no selling unit",
                    "question": f"Which unit applies to {item_id}?",
                    "affected_subjects": [item_id],
                    "next_retrieval": "read the authorized product record",
                    "kind": "missing_evidence",
                })
            price_basis = str(line.get("price_basis") or "").strip().lower()
            if price_basis not in (
                    "list", "contract", "selling", "quoted", "rate"):
                raise NeedsContext({
                    "concept": "price_basis",
                    "reason": "the line does not name a selling price basis",
                    "question": (
                        f"Is the price for {item_id} a list, contract or "
                        "selling price?"),
                    "affected_subjects": [item_id],
                    "next_retrieval": "read the authorized price agreement",
                    "kind": "missing_evidence",
                })
            rate_unit = line.get("rate_unit")
            if not _is_missing(rate_unit) and (
                    _unit_token(rate_unit) != _unit_token(unit)):
                raise QuoteInputError(
                    f"{item_id}.rate_unit {_text(rate_unit)!r} conflicts with "
                    f"unit {unit!r}")
            service_line = _is_service_line(line, unit, price_basis)
            pack_size = line.get("pack_size")
            if pack_size in (None, "") and not service_line:
                raise NeedsContext({
                    "concept": "pack_size",
                    "reason": "the line has no pack size",
                    "question": f"Which pack size applies to {item_id}?",
                    "affected_subjects": [item_id],
                    "next_retrieval": "read the authorized product record",
                    "kind": "missing_evidence",
                })
            line_currency = str(
                line.get("currency") or currency).strip().upper()
            if line_currency != currency:
                raise QuoteInputError(
                    f"line {item_id} currency {line_currency} does not match "
                    f"document currency {currency}")

            quantity = _decimal(line.get("quantity"), f"{item_id}.quantity")
            unit_price = _decimal(
                line.get("unit_price"), f"{item_id}.unit_price")
            if quantity <= 0:
                raise QuoteInputError(
                    f"{item_id}.quantity must be greater than zero")
            if unit_price < 0:
                raise QuoteInputError(
                    f"{item_id}.unit_price must not be negative")

            explicit_rate: Optional[Decimal] = None
            if line.get("discount_rate") not in (None, ""):
                authority = str(line.get("discount_authority") or "").strip()
                if not authority:
                    raise NeedsContext({
                        "concept": "discount_authority",
                        "reason": (
                            "an explicit discount was supplied without naming "
                            "its authority"),
                        "question": (
                            f"What authorizes the discount on {item_id}?"),
                        "affected_subjects": [item_id],
                        "kind": "business_decision",
                    })
                explicit_rate = _decimal(
                    line.get("discount_rate"), f"{item_id}.discount_rate")

            rule = None
            if explicit_rate is None and discount_rules:
                rule = resolve_discount_rule(
                    line, discount_rules, as_of=as_of)
            if explicit_rate is not None:
                rate = explicit_rate
                rule_ref = {
                    "authority": str(line.get("discount_authority") or ""),
                    "source": "line",
                }
            elif rule is not None:
                rate = _decimal(
                    rule.get("rate"), f"{item_id}.discount_rate")
                rule_ref = {
                    "authority": "taught",
                    "lesson_id": rule.get("lesson_id"),
                    "name": rule.get("name"),
                    "revision": rule.get("revision"),
                    "when": dict(rule.get("when") or {}),
                    **(
                        {"effective_from": rule["effective_from"]}
                        if rule.get("effective_from") is not None else {}
                    ),
                    **(
                        {"effective_to": rule["effective_to"]}
                        if rule.get("effective_to") is not None else {}
                    ),
                }
            else:
                rate = Decimal("0")
                rule_ref = {"authority": "none"}

            if rate < 0 or rate > 1:
                raise QuoteInputError(
                    f"{item_id}.discount_rate must be a fraction between 0 and 1")
            gross = quantity * unit_price
            discount = gross * rate
            net_before_tax = gross - discount
            line_override = _line_tax_override_present(line)
            if line_override:
                line_tax = _parse_tax_descriptor(
                    line.get("tax"), f"{item_id}.tax", currency)
                any_override = True
            else:
                line_tax = global_tax
            rounded_net = Decimal(_money_text(net_before_tax, scale))
            line_tax_amount: Optional[Decimal]
            if line_tax["basis"] == "rate":
                tax_rate = line_tax["rate"]
                if line_tax["inclusive"]:
                    inclusive_amount = rounded_net
                    line_tax_amount = Decimal(_money_text(
                        inclusive_amount * tax_rate
                        / (Decimal("1") + tax_rate), scale))
                    net = inclusive_amount - line_tax_amount
                    tax_base = net
                    any_inclusive = True
                else:
                    net = rounded_net
                    line_tax_amount = Decimal(_money_text(
                        net * tax_rate, scale))
                    tax_base = net
            elif line_tax["basis"] == "amount":
                net = rounded_net
                if line_override:
                    line_tax_amount = Decimal(_money_text(
                        line_tax["amount"], scale))
                else:
                    line_tax_amount = None
                tax_base = net
            else:
                net = rounded_net
                line_tax_amount = Decimal("0")
                tax_base = Decimal("0")
            line_tax_values.append(line_tax_amount)
            line_tax_metas.append({
                "descriptor": line_tax,
                "override": line_override,
                "taxable_base": tax_base,
            })
            computed.append({
                "item_id": item_id,
                "description": str(line.get("description") or ""),
                "quantity": str(quantity),
                "unit": unit,
                "pack_size": (
                    "" if pack_size in (None, "") else str(pack_size)),
                "unit_price": _money_text(
                    unit_price, scale, preserve_rate=True),
                "price_basis": price_basis,
                "currency": currency,
                "gross": _money_text(gross, scale),
                "discount_rate": str(rate),
                "discount_amount": _money_text(discount, scale),
                "net": _money_text(net, scale),
                "discount_rule": rule_ref,
                "source_ref": dict(line.get("source_ref") or {}),
                "evidence": list(line.get("evidence") or []),
                "tax": _money_text(
                    line_tax_amount
                    if line_tax_amount is not None else Decimal("0"),
                    scale),
            })
        freight_value = _decimal(freight, "freight")
        if freight_value < 0:
            raise QuoteInputError("freight must not be negative")
        goods_subtotal = sum(
            (Decimal(row["net"]) for row in computed), Decimal("0"))
        global_rate = (
            global_tax["rate"] if global_tax["basis"] == "rate" else None)
        rounded_freight = Decimal(_money_text(freight_value, scale))
        freight_taxable = global_tax.get("freight_taxable")
        freight_tax_total = Decimal("0")
        if freight_taxable is True and global_rate is not None:
            freight_tax_total = Decimal(_money_text(
                rounded_freight * global_rate, scale))
        pre_fee_records: List[Dict[str, Any]] = []
        post_fee_records: List[Dict[str, Any]] = []
        pre_tax_charge_total = Decimal("0")
        post_tax_charge_total = Decimal("0")
        fee_tax_total = Decimal("0")
        for fee in parsed_fees:
            if fee["included"] or fee["basis"] != "pre_tax":
                continue
            base = goods_subtotal
            raw_charge = Decimal("0")
            if fee["rate"] is not None:
                raw_charge += base * fee["rate"]
            if fee["flat"] is not None:
                raw_charge += fee["flat"]
            charge = Decimal(_money_text(raw_charge, scale))
            fee_tax = Decimal("0")
            if fee["taxable"] and global_rate is not None:
                fee_tax = Decimal(_money_text(
                    charge * global_rate, scale))
            pre_fee_records.append({
                "fee": fee,
                "base": base,
                "charge": charge,
                "tax": fee_tax,
            })
            pre_tax_charge_total += charge
            fee_tax_total += fee_tax

        per_line_tax_mode = any_override or any_inclusive
        extension_active = (
            bool(parsed_fees) or any_override or any_inclusive
            or global_tax["inclusive"] or freight_taxable is not None)
        if gross_margin is not None:
            subtotal_total = goods_subtotal
            landed_cost = subtotal_total + freight_value
            selling_subtotal = landed_cost
            from core.pricing_calculation import (
                Money, PolicyStep, PricingInputs, SourceRef, TaughtPolicy, run_policy,
            )

            pricing = run_policy(
                TaughtPolicy(
                    policy_id="quote-gross-margin", name="Accepted gross margin",
                    steps=[PolicyStep("apply_margin", {"percent": gross_margin * 100})],
                    provenance="validated quote term",
                ),
                PricingInputs(
                    base=Money(landed_cost, currency),
                    source=SourceRef(kind="assignment_result", reference="quote_landed_cost"),
                ),
            )
            if pricing.status != "succeeded" or pricing.proposed is None:
                raise QuoteInputError(
                    "accepted quote gross margin could not be applied")
            selling_subtotal = Decimal(_money_text(pricing.proposed.amount, scale))
            if global_tax["basis"] == "amount":
                tax_total = Decimal(_money_text(global_tax["amount"], scale))
                line_tax_total = tax_total
                _allocate_fixed_tax(
                    computed, line_tax_values, tax_total, scale)
            elif global_tax["basis"] == "rate":
                tax_amount_unrounded = selling_subtotal * global_rate
                tax_total = Decimal(_money_text(tax_amount_unrounded, scale))
                line_tax_total = tax_total
            else:
                tax_total = Decimal("0")
                line_tax_total = Decimal("0")
        else:
            if global_tax["basis"] == "amount":
                tax_total = Decimal(_money_text(global_tax["amount"], scale))
                line_tax_total = tax_total
                _allocate_fixed_tax(
                    computed, line_tax_values, tax_total, scale)
            elif per_line_tax_mode:
                line_tax_total = sum(
                    (value for value in line_tax_values
                     if value is not None), Decimal("0"))
                tax_total = line_tax_total + fee_tax_total + freight_tax_total
            elif global_tax["basis"] == "rate":
                line_tax_total = Decimal(_money_text(
                    goods_subtotal * global_rate, scale))
                rounded_line_tax_total = sum(
                    (value for value in line_tax_values
                     if value is not None), Decimal("0"))
                if rounded_line_tax_total != line_tax_total:
                    _allocate_fixed_tax(
                        computed, line_tax_values, line_tax_total, scale)
                tax_total = line_tax_total + fee_tax_total + freight_tax_total
            else:
                line_tax_total = Decimal("0")
                tax_total = fee_tax_total + freight_tax_total
            post_base = (
                goods_subtotal + pre_tax_charge_total
                + freight_value + tax_total)
            for fee in parsed_fees:
                if fee["included"] or fee["basis"] != "post_tax":
                    continue
                raw_charge = Decimal("0")
                if fee["rate"] is not None:
                    raw_charge += post_base * fee["rate"]
                if fee["flat"] is not None:
                    raw_charge += fee["flat"]
                charge = Decimal(_money_text(raw_charge, scale))
                post_fee_records.append({
                    "fee": fee,
                    "base": post_base,
                    "charge": charge,
                    "tax": Decimal("0"),
                })
                post_tax_charge_total += charge
            subtotal_total = (
                goods_subtotal + pre_tax_charge_total + post_tax_charge_total)
            landed_cost = subtotal_total + freight_value
            selling_subtotal = landed_cost

        for row, value in zip(computed, line_tax_values):
            if value is not None:
                row["tax"] = _money_text(value, scale)

        if global_tax["basis"] in ("none", "zero", "exempt"):
            tax_ref = {"basis": global_tax["basis"], "amount": "0"}
        elif global_tax["basis"] == "amount":
            tax_ref = {
                "basis": "amount",
                "amount": _money_text(global_tax["amount"], scale),
            }
        else:
            tax_ref = {
                "basis": "rate",
                "rate": str(global_rate),
                "amount": _money_text(tax_total, scale),
            }

        line_tax_details: List[Dict[str, Any]] = []
        for row, meta in zip(computed, line_tax_metas):
            desc = meta["descriptor"]
            detail: Dict[str, Any] = {
                "item_id": row["item_id"],
                "basis": desc["basis"],
                "amount": row["tax"],
                "currency": currency,
                "source": "line" if meta["override"] else "document",
            }
            if desc["basis"] == "rate":
                detail["rate"] = str(desc["rate"])
                detail["inclusive"] = bool(desc["inclusive"])
                detail["taxable_amount"] = _money_text(
                    meta["taxable_base"], scale)
            elif desc["basis"] == "amount":
                detail["taxable_amount"] = _money_text(
                    meta["taxable_base"], scale)
            line_tax_details.append(detail)

        pre_by_name = {
            record["fee"]["name"]: record for record in pre_fee_records}
        post_by_name = {
            record["fee"]["name"]: record for record in post_fee_records}
        fee_rows: List[Dict[str, Any]] = []
        fee_details: List[Dict[str, Any]] = []
        for fee in parsed_fees:
            if fee["included"]:
                fee_details.append(_fee_detail(
                    fee, None, currency, scale))
                continue
            record = pre_by_name.get(fee["name"]) or post_by_name.get(
                fee["name"])
            if record is None:
                continue
            fee_rows.append(_fee_row(record, currency, scale))
            fee_details.append(_fee_detail(fee, record, currency, scale))

        rendered_rows = list(computed) + fee_rows
        taxes_detail = [dict(detail) for detail in line_tax_details]
        if extension_active:
            tax_ref = dict(tax_ref)
            if global_tax["inclusive"] or any_inclusive:
                tax_ref["inclusive"] = True
            if (global_tax["basis"] in ("none", "zero", "exempt")
                    and tax_total != 0):
                tax_ref["amount"] = _money_text(tax_total, scale)
            if global_tax["basis"] == "rate":
                tax_ref["amount"] = _money_text(tax_total, scale)
            tax_ref["line_tax"] = _money_text(line_tax_total, scale)
            tax_ref["fee_tax"] = _money_text(fee_tax_total, scale)
            if freight_taxable is not None:
                tax_ref["freight_taxable"] = freight_taxable
                tax_ref["freight_tax"] = _money_text(
                    freight_tax_total, scale)
            tax_ref["lines"] = [
                dict(detail) for detail in line_tax_details]
            for record in pre_fee_records:
                fee_tax = record["tax"]
                if fee_tax == 0:
                    continue
                taxes_detail.append({
                    "item_id": f"fee:{record['fee']['name']}",
                    "basis": global_tax["basis"],
                    "rate": (
                        str(global_rate) if global_rate is not None else None),
                    "amount": _money_text(fee_tax, scale),
                    "currency": currency,
                    "source": "fee",
                    "taxable_amount": _money_text(
                        record["charge"], scale),
                })
            if freight_taxable is True and freight_tax_total != 0:
                taxes_detail.append({
                    "item_id": "freight",
                    "basis": global_tax["basis"],
                    "rate": (
                        str(global_rate) if global_rate is not None else None),
                    "amount": _money_text(freight_tax_total, scale),
                    "currency": currency,
                    "source": "freight",
                    "taxable_amount": _money_text(rounded_freight, scale),
                })

        total = selling_subtotal + tax_total
        receipt = {
            "currency": currency,
            "rounding": mode,
            "rounding_authority": rounding_authority,
            "scale": scale,
            "subtotal": _money_text(subtotal_total, scale),
            "freight": _money_text(freight_value, scale),
            "tax": tax_ref,
            "total": _money_text(total, scale),
            "line_evidence": [
                {
                    "item_id": row["item_id"],
                    "source_ref": row["source_ref"],
                    "evidence": row["evidence"],
                }
                for row in computed
            ],
            "source_evidence": list(source_evidence or []),
            "discount_rules": [
                {
                    "rule_id": rule.get("rule_id"),
                    "lesson_id": rule.get("lesson_id"),
                    "revision": rule.get("revision"),
                    "name": rule.get("name"),
                    "when": dict(rule.get("when") or {}),
                    "rate": str(rule.get("rate")),
                    "authority": rule.get("authority"),
                    "source": rule.get("source"),
                    "source_version": rule.get("source_version"),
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
                for rule in (discount_rules or [])
                if isinstance(rule, dict)
            ],
            **(
                {
                    "discount_as_of": (
                        as_of.isoformat()
                        if hasattr(as_of, "isoformat") else as_of
                    ),
                }
                if as_of and any(
                    isinstance(candidate, dict)
                    and (
                        candidate.get("effective_from") is not None
                        or candidate.get("effective_to") is not None
                    )
                    for candidate in (discount_rules or [])
                )
                else {}
            ),
        }
        if fee_details:
            receipt["fees"] = fee_details
        if extension_active:
            receipt["taxes"] = taxes_detail
        if gross_margin is not None:
            receipt.update({
                "selling_subtotal": _money_text(selling_subtotal, scale),
                "gross_margin": str(gross_margin),
                "landed_cost": _money_text(landed_cost, scale),
            })
        return {
            "status": "applied",
            "summary": (
                f"quote total {receipt['total']} {currency} "
                f"({len(rendered_rows)} lines)"),
            "value": receipt["total"],
            "unit": currency,
            "currency": currency,
            "expression": ("customer quote total" if gross_margin is not None
                           else (f"Subtotal {receipt['subtotal']} + freight {receipt['freight']} + tax {receipt['tax']['amount']}"
                                 if (tax_total != 0 or parsed_fees or any_inclusive or any(Decimal(row["discount_amount"]) != 0 for row in computed))
                                 else " + ".join(
                                     [f"{row['quantity']}*{row['unit_price']}" for row in computed]
                                     + ["freight"]))),
            "rows": rendered_rows if gross_margin is None else [],
            "subtotals": {currency: {
                "value": receipt.get("selling_subtotal", receipt["subtotal"]),
                "rows": len(rendered_rows)}},
            "values": [{"currency": currency, "value": receipt["total"]}],
            "operation": "line_items",
            "measure": "quote_total",
            "group_by": "currency",
            "selected_count": len(rendered_rows),
            "matched_count": len(rendered_rows),
            "truncated": False,
            "substantive": True,
            "calculation_receipt": receipt,
            "evidence": [{
                "kind": "calculation_receipt",
                "currency": currency,
                "total": receipt["total"],
                "rounding": mode,
                "rounding_authority": rounding_authority,
            }],
            "evidence_refs": [
                {
                    "kind": "source",
                    "resource_id": (ref or {}).get("resource_id"),
                    "source_version": (ref or {}).get("source_version"),
                }
                for ref in (source_evidence or [])
                if isinstance(ref, dict)
            ],
        }


def _current_source_versions(
    inputs: Dict[str, Any],
    context: Dict[str, Any],
    line: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, str]]:
    entries: List[Dict[str, str]] = []
    if isinstance(line, dict):
        entries.extend(_line_source_versions(line))
    for raw in inputs.get("source_evidence") or []:
        entry = _source_version_entry("source_evidence", raw)
        if entry:
            entries.append(entry)
    for raw in context.get("sources") or []:
        if not isinstance(raw, dict):
            continue
        binding = raw.get("binding") if isinstance(
            raw.get("binding"), dict) else {}
        entry = _source_version_entry("assignment_source", binding or raw)
        if entry:
            entries.append(entry)
    deduped = {
        (item.get("scope", ""), item.get("resource_id", ""),
         item.get("source_version", "")): item
        for item in entries
    }
    return [deduped[key] for key in sorted(deduped)]


def _rule_revisions(rules: Sequence[Dict[str, Any]]) -> List[str]:
    """Stable teaching fingerprint carried by every discount obligation."""
    fingerprints: List[str] = []
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        fingerprints.append(json.dumps({
            "lesson_id": rule.get("lesson_id"),
            "revision": rule.get("revision"),
            "name": rule.get("name"),
            "when": dict(rule.get("when") or {}),
            "effective_from": rule.get("effective_from"),
            "effective_to": rule.get("effective_to"),
            "pricing": _pricing_signature(rule),
        }, sort_keys=True, default=str))
    return sorted(fingerprints)


def _find_line(
    inputs: Dict[str, Any], line_item_id: str,
) -> Tuple[Optional[Dict[str, Any]], int]:
    wanted = _text(line_item_id)
    if not wanted:
        return None, -1
    for index, raw in enumerate(inputs.get("line_items") or []):
        if not isinstance(raw, dict):
            continue
        identity = _line_identity(raw)
        if identity["item_id"] == wanted:
            return raw, index
    return None, -1


def _discount_binding_prefix(
    mode: str,
    line_item_id: str,
    missing_fields: Sequence[str],
) -> str:
    fields = sorted(
        str(field) for field in missing_fields if str(field).strip())
    return (
        f"discount:{mode}:{line_item_id.casefold()}:"
        f"{','.join(fields) or '-'}")


def _resolved_discount_bindings(
    context: Dict[str, Any],
) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Latest resolved answer per durable binding key.

    A newer answer supersedes an older one for the same assignment/line/
    missing-field binding. Older answers stay in the audit history but never
    silently reapply after reassessment.
    """
    step_gap_ids = set(
        (context.get("step") or {}).get("gap_ids") or [])
    latest: Dict[str, Tuple[str, int, Dict[str, Any], Dict[str, Any]]] = {}
    for index, item in enumerate(context.get("resolved_gaps") or []):
        if not isinstance(item, dict) or item.get("status") != "resolved":
            continue
        if step_gap_ids and item.get("question_id") not in step_gap_ids:
            continue
        if not _text(
                item.get("resolution_value") or item.get("resolution")):
            continue
        raw_inputs = item.get("inputs")
        binding = (
            raw_inputs.get("quote_discount")
            if isinstance(raw_inputs, dict) else None)
        if not isinstance(binding, dict):
            continue
        binding_key = _text(
            binding.get("binding_key")
            or (raw_inputs or {}).get("binding_key"))
        if not binding_key:
            continue
        legacy_key = _discount_binding_prefix(
            _text(binding.get("mode")),
            _text(binding.get("line_item_id")),
            binding.get("missing_fields") or [],
        )
        if binding_key == legacy_key:
            line_item_id = _text(binding.get("line_item_id"))
            binding_key = f"{legacy_key}:{line_item_id.encode('utf-8').hex()}"
        resolved_at = _text(item.get("resolved_at"))
        previous = latest.get(binding_key)
        if previous is not None and previous[0] > resolved_at:
            continue
        if previous is not None and previous[0] == resolved_at:
            if previous[1] > index:
                continue
        latest[binding_key] = (resolved_at, index, binding, item)
    return [
        (entry[2], entry[3])
        for entry in sorted(
            latest.values(), key=lambda value: (value[0], value[1]))
    ]


def _binding_stale_reason(
    binding: Dict[str, Any],
    inputs: Dict[str, Any],
    context: Dict[str, Any],
    line: Dict[str, Any],
) -> str:
    bound_teaching = _text(binding.get("teaching_revision"))
    current_teaching = _text(
        (context.get("teaching") or {}).get("revision"))
    if bound_teaching and bound_teaching != current_teaching:
        return "the teaching revision changed after the clarification"
    bound_rules = binding.get("rule_revisions")
    if isinstance(bound_rules, list) and bound_rules:
        current_rules = _rule_revisions(inputs.get("discount_rules") or [])
        if current_rules != bound_rules:
            return "the discount teaching changed after the clarification"
    bound_sources = binding.get("source_versions")
    if isinstance(bound_sources, list):
        current_sources = _current_source_versions(inputs, context, line)
        if current_sources != bound_sources:
            return "the authorized source version changed after the clarification"
    return ""


def _answer_values(
    binding: Dict[str, Any], value: str,
) -> Dict[str, Any]:
    text = _text(value)
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            return {str(key): item for key, item in parsed.items()}
    values: Dict[str, Any] = {}
    for part in text.replace(";", ",").split(","):
        if "=" not in part:
            continue
        key, item = part.split("=", 1)
        if _text(key) and _text(item):
            values[_text(key)] = _text(item)
    if values:
        return values
    fields = [
        str(field) for field in binding.get("missing_fields") or []
        if str(field).strip()
    ]
    if len(fields) == 1:
        return {fields[0]: text}
    return {field: text for field in fields}


def validate_effective_date_answer(
        binding: Dict[str, Any], value: str) -> str:
    """Return the validated effective date from a scope answer."""
    values = _answer_values(binding, value)
    effective_date = _text(values.get("effective_date", value))
    _parse_iso_date("effective date", effective_date)
    return effective_date


def _conflict_rate(
    binding: Dict[str, Any], value: str,
) -> Optional[str]:
    answer = _text(value)
    if not answer:
        return None
    for rule in binding.get("candidate_rules") or []:
        if not isinstance(rule, dict):
            continue
        names = {
            _text(rule.get("lesson_id")).casefold(),
            _text(rule.get("name")).casefold(),
        }
        if answer.casefold() in names and names:
            rate = _text(rule.get("rate"))
            if rate:
                return rate
    candidate = answer.rstrip("%").strip()
    try:
        number = Decimal(candidate)
    except (InvalidOperation, ValueError):
        return None
    if answer.endswith("%"):
        number = number / Decimal("100")
    if number < 0 or number > 1:
        return None
    return str(number.normalize())


def _reassessment_gap(
    line: Dict[str, Any],
    binding: Dict[str, Any],
    reason: str,
    rules: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    fields = [
        str(field) for field in binding.get("missing_fields") or []
        if str(field).strip()
    ]
    display = ", ".join(_display_field(field) for field in fields)
    if not display:
        display = "discount"
    return _discount_gap(
        line,
        concept="discount_reassessment_required",
        mode=_text(binding.get("mode")) or "scope",
        reason=reason,
        question=(
            f"{reason[0].upper() + reason[1:]}. Which {display} applies to "
            "this line now?"),
        missing_fields=fields,
        candidates=rules,
        kind="business_decision",
    )


def _merge_resolved_discount_inputs(
    inputs: Dict[str, Any], context: Dict[str, Any],
) -> Dict[str, Any]:
    """Apply durable answers to the exact line they were raised for.

    A wrong-line answer is ignored. A stale answer (teaching revision, rule
    set or source version changed) becomes a fresh reassessment obligation
    instead of silently transferring the old value.
    """
    merged = copy.deepcopy(inputs)
    bindings = _resolved_discount_bindings(context)
    if not bindings:
        return merged
    rules = list(merged.get("discount_rules") or [])
    for binding, resolved in bindings:
        bound_assignment = _text(binding.get("assignment_id"))
        current_assignment = _text(context.get("assignment_id"))
        if bound_assignment and current_assignment and (
                bound_assignment != current_assignment):
            continue
        bound_run = _text(binding.get("run_id"))
        current_run = _text(context.get("run_id"))
        if bound_run and current_run and bound_run != current_run:
            continue
        line, index = _find_line(merged, _text(binding.get("line_item_id")))
        if line is None:
            # The answer names a line that is not in this calculation: never
            # apply it to a different item.
            continue
        if binding.get("line_identity") != _line_identity(line):
            continue
        accepted = binding.get("accepted_context")
        if isinstance(accepted, dict) and accepted != _line_accepted_context(
                line):
            raise NeedsContext(_reassessment_gap(
                line, binding,
                "the accepted customer or line context changed after the "
                "clarification", rules))
        reason = _binding_stale_reason(binding, merged, context, line)
        if reason:
            raise NeedsContext(_reassessment_gap(
                line, binding, reason, rules))
        value = _text(
            resolved.get("resolution_value") or resolved.get("resolution"))
        mode = _text(binding.get("mode")) or "scope"
        if mode == "conflict":
            rate = _conflict_rate(binding, value)
            if rate is None:
                raise NeedsContext(_discount_gap(
                    line,
                    concept="discount_rule_conflict",
                    mode="conflict",
                    reason=(
                        "the clarification did not select one of the "
                        "candidate discounts"),
                    question=(
                        "Which discount governs this line? Name one of the "
                        "taught rules or give the authorized rate."),
                    missing_fields=[],
                    candidates=rules,
                ))
            line["discount_rate"] = rate
            line["discount_authority"] = (
                f"resolved clarification {resolved.get('question_id') or ''}"
            ).strip()
            continue
        values = _answer_values(binding, value)
        for field in binding.get("missing_fields") or []:
            field = str(field)
            if field == "effective_date":
                merged["as_of"] = _text(values.get(field, value))
                continue
            if field in values:
                line[field] = values[field]
    return merged


def _bind_quote_gap(
    gap: Dict[str, Any],
    inputs: Dict[str, Any],
    context: Dict[str, Any],
) -> None:
    """Attach the assignment/line/teaching/source identity to the question."""
    raw_inputs = gap.get("inputs")
    if not isinstance(raw_inputs, dict):
        raw_inputs = {}
        gap["inputs"] = raw_inputs
    binding = raw_inputs.get("quote_discount")
    if not isinstance(binding, dict):
        return
    binding = dict(binding)
    line, _ = _find_line(inputs, _text(binding.get("line_item_id")))
    binding["assignment_id"] = _text(context.get("assignment_id"))
    binding["run_id"] = _text(context.get("run_id"))
    binding["teaching_revision"] = _text(
        (context.get("teaching") or {}).get("revision"))
    binding["rule_revisions"] = _rule_revisions(
        inputs.get("discount_rules") or [])
    binding["source_versions"] = _current_source_versions(
        inputs, context, line)
    if isinstance(line, dict):
        binding["accepted_context"] = _line_accepted_context(line)
        binding["line_identity"] = _line_identity(line)
    raw_inputs["quote_discount"] = binding
    raw_inputs["binding_key"] = binding.get("binding_key") or ""


def _resolve_current_term(
    term: Dict[str, Any], *, context: Dict[str, Any], label: str,
    expected_value: Any, expected_currency: str,
    roles: Sequence[str],
) -> Dict[str, Any]:
    """Re-resolve a compiled term from current accepted job state.

    The copied receipt is integrity evidence only. The authoritative teaching
    snapshot/fact is looked up again and its role, scope, revision, source
    identity, validity, value and currency are checked at this boundary.
    """
    source = str(term.get("source") or "").strip().lower()
    term_id = str(term.get("term_id") or "").strip()
    assignment = context.get("assignment") if isinstance(
        context.get("assignment"), dict) else {}
    facts = context.get("facts") or assignment.get("facts") or []
    teaching = context.get("teaching") or assignment.get(
        "teaching_snapshot") or {}
    try:
        resolved = resolve_accepted_term(
            term_id, teaching=teaching, facts=facts,
            assignment=assignment)
    except TermContractError as exc:
        raise QuoteInputError(
            f"{label} term is no longer authoritative: {exc}") from exc
    if str(resolved.get("source") or "") != source:
        raise QuoteInputError(
            f"{label} term source changed from {source!r} to "
            f"{resolved.get('source')!r}")
    role = canonical_role(resolved.get("role")) or str(
        resolved.get("role") or "")
    allowed = {
        canonical_role(item) or str(item).strip().lower()
        for item in roles
    }
    receipt_role = canonical_role(term.get("role")) or str(
        term.get("role") or "").strip().lower()
    if role not in allowed or (receipt_role and receipt_role not in allowed):
        raise QuoteInputError(
            f"{label} term role {role or receipt_role!r} is not compatible "
            "with this field")
    from core.reviewed_formula_terms import REVIEWED_FORMULA, current_reviewed_freight

    refs = resolved.get("source_refs") or []
    if any(ref.get("kind") == REVIEWED_FORMULA for ref in refs):
        current = current_reviewed_freight(assignment)
        if (not current or current.get("source_refs") != refs
                or current.get("value") != resolved.get("value")):
            raise QuoteInputError("The reviewed workbook freight guidance changed. Review the current formula.")
    receipt_refs = source_identity(term.get("source_refs") or [])
    resolved_refs = source_identity(resolved.get("source_refs") or [])
    if receipt_refs and resolved_refs and receipt_refs != resolved_refs:
        raise QuoteInputError(
            f"{label} term source identity changed from its accepted state")
    receipt_revision = str(term.get("teaching_revision") or "")
    resolved_revision = str(resolved.get("teaching_revision") or "")
    if receipt_revision and resolved_revision and (
            receipt_revision != resolved_revision):
        raise QuoteInputError(
            f"{label} term teaching revision changed from its accepted state")
    receipt_fingerprint = str(term.get("teaching_fingerprint") or "")
    resolved_fingerprint = str(resolved.get("teaching_fingerprint") or "")
    if receipt_fingerprint and resolved_fingerprint and (
            receipt_fingerprint != resolved_fingerprint):
        raise QuoteInputError(
            f"{label} term teaching fingerprint changed from its accepted "
            "state")
    canonical = role
    if not same_role_value(
            canonical, resolved.get("value"), term.get("value")):
        raise QuoteInputError(
            f"{label} term value changed from its accepted state")
    if not same_role_value(canonical, resolved.get("value"), expected_value):
        raise QuoteInputError(
            f"{label} term value does not match the calculation input")
    current_currency = str(resolved.get("currency") or "")
    if expected_currency and current_currency and str(
            current_currency).strip().upper() != str(
            expected_currency).strip().upper():
        raise QuoteInputError(
            f"{label} term currency changed or does not match")
    return {
        "term_id": term_id, "role": role,
        "value": resolved.get("value"),
        "currency": current_currency, "source": source,
        "refs": copy.deepcopy(refs),
    }


def _reviewed_freight_guidance(
    refs: List[Dict[str, Any]], amount: str, currency: str,
) -> Optional[Dict[str, Any]]:
    """Project the single source ref that already passed quote revalidation."""
    from core.reviewed_formula_terms import REVIEWED_FORMULA

    if len(refs) != 1 or refs[0].get("kind") != REVIEWED_FORMULA:
        return None
    ref = refs[0]
    try:
        source_step_id = _text(ref["step_id"])
        resource_id = _text(ref["resource_id"])
        source_version = _text(ref["source_version"])
        lesson_id = _text(ref["id"])
        lesson_revision = _text(ref["lesson_revision"])
    except KeyError:
        return None
    if not all((source_step_id, resource_id, source_version,
                lesson_id, lesson_revision)):
        return None
    guidance = {
        "amount": amount,
        "currency": currency,
        "lesson_id": lesson_id,
        "lesson_revision": lesson_revision,
        "source_step_id": source_step_id,
        "resource_id": resource_id,
        "workbook_revision": source_version,
    }
    if ref.get("freight_status") == "estimate":
        guidance["freight_status"] = "estimate"
    treatment = ref.get("price_treatment")
    price_cell = ref.get("price_cell")
    price_proof = ref.get("price_proof")
    if not isinstance(price_proof, dict) and ref.get("price_sheet") is not None:
        price_proof = {
            "resource_id": ref.get("price_resource_id"),
            "workbook_revision": ref.get("price_workbook_revision"),
            "sheet": ref.get("price_sheet"),
            "column": ref.get("price_column"),
            "formula_fingerprint": ref.get("price_formula_fingerprint"),
            "anchor_row": ref.get("price_anchor_row"),
        }
    if (treatment in ("included", "separate")
            and isinstance(price_cell, str) and price_cell.strip()
            and isinstance(price_proof, dict)):
        bounded_proof = {}
        resource_value = price_proof.get("resource_id")
        if ((isinstance(resource_value, str) and resource_value.strip())
                or type(resource_value) is int):
            bounded_proof["resource_id"] = (
                resource_value.strip()
                if isinstance(resource_value, str) else resource_value)
        for field in (
                "workbook_revision", "sheet", "column",
                "formula_fingerprint"):
            value = price_proof.get(field)
            if isinstance(value, str) and value.strip():
                bounded_proof[field] = value.strip()
        anchor_row = price_proof.get("anchor_row")
        if type(anchor_row) is int:
            bounded_proof["anchor_row"] = anchor_row
        if all(field in bounded_proof for field in (
                "resource_id", "workbook_revision", "sheet", "column",
                "formula_fingerprint", "anchor_row")):
            guidance["price_treatment"] = treatment
            guidance["price_cell"] = price_cell.strip()
            guidance["price_proof"] = bounded_proof
    return guidance


_DEPENDENT_STATUSES = ("dependent", "independent", "unresolved")
_DEPENDENT_STATUS_PRIORITY = {
    "independent": 1, "unresolved": 2, "dependent": 3,
}


def _quote_sheet_key(sheet: Any) -> str:
    return " ".join(str(sheet or "").strip().strip("'").lower().split())


def _parse_quote_cell(
    raw: Any, fallback_sheet: str = "",
) -> Optional[Tuple[str, str, int]]:
    text = str(raw or "").strip()
    if not text:
        return None
    sheet = str(fallback_sheet or "").strip()
    if "!" in text:
        sheet_part, text = text.rsplit("!", 1)
        sheet = sheet_part.strip()
        if len(sheet) >= 2 and sheet[0] == "'" and sheet[-1] == "'":
            sheet = sheet[1:-1].replace("''", "'")
    text = text.strip().replace("$", "")
    match = re.fullmatch(r"([A-Za-z]{1,3})(\d+)", text)
    if match is None:
        return None
    row = int(match.group(2))
    local = f"{match.group(1).upper()}{row}"
    return (sheet or str(fallback_sheet or "").strip(), local, row)


def _same_cell(
    left_sheet: Any, left_cell: str, right_sheet: Any, right_cell: str,
) -> bool:
    return (
        _quote_sheet_key(left_sheet) == _quote_sheet_key(right_sheet)
        and str(left_cell or "").replace("$", "").upper()
        == str(right_cell or "").replace("$", "").upper()
    )


def _proof_formula_cell(
    proof: Any, fallback_sheet: str = "",
) -> Optional[Tuple[str, str, int]]:
    if not isinstance(proof, dict):
        return None
    raw_cell = proof.get("cell")
    if not isinstance(raw_cell, str) or not raw_cell.strip():
        return None
    return _parse_quote_cell(raw_cell, _text(fallback_sheet))


def _normalize_dependent_entry(
    entry: Any, default_sheet: str,
) -> Optional[Dict[str, Any]]:
    if not isinstance(entry, dict):
        return None
    raw_status = entry.get("status")
    status = (
        raw_status if raw_status in _DEPENDENT_STATUSES else "unresolved")
    parsed = _parse_quote_cell(
        entry.get("cell"), _text(entry.get("sheet") or default_sheet))
    if parsed is None:
        return None
    sheet, local, _row = parsed
    return {
        "sheet": sheet,
        "sheet_key": _quote_sheet_key(sheet),
        "cell": local,
        "status": status,
    }


def _schema_column_positions(
    result: Dict[str, Any], column_name: str,
) -> List[int]:
    names: List[Optional[str]] = []
    schema = result.get("schema")
    if isinstance(schema, (list, tuple)):
        for item in schema:
            name: Optional[str] = None
            if isinstance(item, str):
                name = item
            elif isinstance(item, dict):
                raw_name = (
                    item.get("column") if item.get("column") is not None
                    else item.get("name") if item.get("name") is not None
                    else item.get("field")
                )
                if raw_name is not None:
                    name = str(raw_name)
            if name == "__sheet_row":
                continue
            names.append(name)
    if not names:
        rows = result.get("rows")
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            names.extend(
                str(key) for key in rows[0]
                if str(key) != "__sheet_row")
    wanted = _text(column_name)
    exact = [
        index for index, name in enumerate(names)
        if name is not None and str(name) == wanted
    ]
    if exact:
        return exact
    folded = wanted.casefold()
    return [
        index for index, name in enumerate(names)
        if name is not None and str(name).strip().casefold() == folded
    ]


def _sheet_row_number(row: Dict[str, Any]) -> Optional[int]:
    for key in ("__sheet_row", "sheet_row", "source_row", "row_number"):
        if key not in row:
            continue
        value = row.get(key)
        if isinstance(value, bool):
            continue
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            continue
    return None


def _line_row_hints(line: Dict[str, Any]) -> List[int]:
    values: List[Any] = []
    for key in (
            "__sheet_row", "sheet_row", "source_row", "row_number", "row",
            "excel_row"):
        if key in line:
            values.append(line.get(key))
    for container_key in ("source_ref", "source_row_ref"):
        container = line.get(container_key)
        if isinstance(container, dict):
            for key in (
                    "__sheet_row", "sheet_row", "source_row", "row_number",
                    "row", "excel_row", "cell", "coordinate"):
                if key in container:
                    values.append(container.get(key))
    evidence = line.get("evidence")
    entries = evidence if isinstance(evidence, list) else [evidence]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for key in (
                "__sheet_row", "sheet_row", "source_row", "row_number",
                "row", "excel_row", "cell", "coordinate"):
            if key in entry:
                values.append(entry.get(key))
    hints: List[int] = []
    for value in values:
        if isinstance(value, bool) or value in (None, ""):
            continue
        text = str(value).strip()
        if text.isdigit():
            hints.append(int(text))
            continue
        parsed = _parse_quote_cell(text, "")
        if parsed is not None:
            hints.append(parsed[2])
    return hints


def _rows_for_quote_line(
    result: Dict[str, Any], line: Dict[str, Any], item_column: str,
) -> List[Dict[str, Any]]:
    raw_rows = result.get("rows")
    rows = [
        row for row in (raw_rows if isinstance(raw_rows, list) else [])
        if isinstance(row, dict)
    ]
    hints = _line_row_hints(line)
    for hint in hints:
        matched = [
            row for row in rows if _sheet_row_number(row) == hint
        ]
        if matched:
            return matched
    item_id = _text(line.get("item_id") or line.get("sku"))
    if item_column and item_id:
        matched = [
            row for row in rows
            if _text(row.get(item_column)) == item_id
        ]
        if matched:
            return matched
        folded = item_id.casefold()
        matched = [
            row for row in rows
            if _text(row.get(item_column)).casefold() == folded
        ]
        if matched:
            return matched
    if len(rows) == 1 and not item_column:
        return rows
    return []


def _template_refers_to_step(
    value: Any, field: str, step_id: str,
) -> bool:
    if not isinstance(value, str) or not step_id:
        return False
    pattern = (
        r"^\$\{\s*" + re.escape(str(step_id))
        + r"\s*\.\s*" + re.escape(field) + r"\s*\}$"
    )
    return re.fullmatch(pattern, value.strip()) is not None


def _assignment_step(
    assignment: Dict[str, Any], step_id: str,
) -> Optional[Dict[str, Any]]:
    if not step_id:
        return None
    for step in assignment.get("steps") or []:
        if isinstance(step, dict) and _text(step.get("step_id")) == step_id:
            return step
    return None


def _step_result_payload(
    step: Optional[Dict[str, Any]], context: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    if not isinstance(step, dict):
        return None
    result = step.get("result")
    if isinstance(result, dict):
        return result
    step_id = _text(step.get("step_id"))
    previous = context.get("previous_results")
    if isinstance(previous, dict) and isinstance(previous.get(step_id), dict):
        return previous.get(step_id)
    return None


def _first_source_text(*values: Any) -> str:
    for value in values:
        if not _is_missing(value):
            return _text(value)
    return ""


def _source_identity_from_result(result: Dict[str, Any]) -> Tuple[str, str]:
    verification = (
        result.get("verification")
        if isinstance(result.get("verification"), dict) else {})
    source = result.get("source") if isinstance(result.get("source"), dict) else {}
    resource = _first_source_text(
        verification.get("resource_id"),
        result.get("resource_id"),
        source.get("resource_id"),
    )
    version = _first_source_text(
        verification.get("version"),
        result.get("source_version"),
        result.get("version"),
        source.get("source_version"),
        source.get("version"),
    )
    return resource, version


def _source_result_matches_guidance(
    result: Dict[str, Any], guidance: Dict[str, Any], proof: Any,
) -> bool:
    resource, version = _source_identity_from_result(result)
    guidance_resource = _text(guidance.get("resource_id"))
    guidance_version = _text(guidance.get("workbook_revision"))
    if guidance_resource and resource and resource != guidance_resource:
        return False
    if guidance_version and version and version != guidance_version:
        return False
    if isinstance(proof, dict):
        proof_version = _text(proof.get("workbook_revision"))
        if guidance_version and proof_version and (
                proof_version != guidance_version):
            return False
    return True


def _calc_step_matches_current_inputs(
    step: Dict[str, Any], merged_inputs: Dict[str, Any],
) -> bool:
    step_inputs = step.get("inputs")
    if not isinstance(step_inputs, dict):
        return False
    for key in ("currency", "freight", "tax", "term_receipt", "gross_margin"):
        if key in step_inputs and key in merged_inputs:
            if step_inputs.get(key) != merged_inputs.get(key):
                return False
    return True


def _mapping_price_columns(
    assignment: Dict[str, Any],
    context: Dict[str, Any],
    guidance: Dict[str, Any],
    source_step_id: str,
    merged_inputs: Dict[str, Any],
) -> Optional[Tuple[str, str]]:
    steps = [
        step for step in assignment.get("steps") or []
        if isinstance(step, dict)
    ]
    context_step = context.get("step")
    current_step_id = (
        _text(context_step.get("step_id"))
        if isinstance(context_step, dict) else "")
    guidance_resource = _text(guidance.get("resource_id"))
    guidance_version = _text(guidance.get("workbook_revision"))
    matches: List[Tuple[str, str]] = []
    for mapping_step in steps:
        if _text(mapping_step.get("adapter")) != "quote.lines_from_rows":
            continue
        mapping_inputs = mapping_step.get("inputs")
        if not isinstance(mapping_inputs, dict):
            continue
        if not _template_refers_to_step(
                mapping_inputs.get("rows"), "rows", source_step_id):
            continue
        identity = mapping_inputs.get("source_identity")
        if isinstance(identity, dict):
            identity_resource = _text(identity.get("resource_id"))
            identity_version = _text(
                identity.get("version") or identity.get("source_version"))
            if guidance_resource and identity_resource and (
                    identity_resource != guidance_resource):
                continue
            if guidance_version and identity_version and (
                    identity_version != guidance_version):
                continue
        columns = mapping_inputs.get("columns")
        if not isinstance(columns, dict):
            continue
        price_column = _text(columns.get("unit_price"))
        if not price_column:
            continue
        item_column = _text(columns.get("item_id"))
        mapping_id = _text(mapping_step.get("step_id"))
        calculate_steps = [
            step for step in steps
            if _text(step.get("adapter")) == "quote.calculate"
            and isinstance(step.get("inputs"), dict)
            and _template_refers_to_step(
                (step.get("inputs") or {}).get("line_items"),
                "line_items", mapping_id)
        ]
        if current_step_id:
            current_steps = [
                step for step in calculate_steps
                if _text(step.get("step_id")) == current_step_id
            ]
            if current_steps:
                calculate_steps = current_steps
            else:
                matching_inputs = [
                    step for step in calculate_steps
                    if _calc_step_matches_current_inputs(
                        step, merged_inputs)
                ]
                if matching_inputs:
                    calculate_steps = matching_inputs
        else:
            matching_inputs = [
                step for step in calculate_steps
                if _calc_step_matches_current_inputs(step, merged_inputs)
            ]
            if matching_inputs:
                calculate_steps = matching_inputs
        if not calculate_steps:
            continue
        matches.append((price_column, item_column))
    if not matches:
        return None
    first = matches[0]
    if all(match == first for match in matches):
        return first
    return None


def _catalog_price_columns(
    assignment: Dict[str, Any],
    context: Dict[str, Any],
    guidance: Dict[str, Any],
    source_result: Dict[str, Any],
    inputs: Dict[str, Any],
    merged_inputs: Dict[str, Any],
) -> Optional[Tuple[str, str]]:
    raw_lookup = merged_inputs.get("price_lookup")
    if not isinstance(raw_lookup, dict):
        raw_lookup = inputs.get("price_lookup")
    if not isinstance(raw_lookup, dict):
        return None
    price_column = _text(raw_lookup.get("price_column"))
    item_column = _text(raw_lookup.get("item_column"))
    if not price_column:
        return None
    source_binding = merged_inputs.get("source_binding")
    if not isinstance(source_binding, dict):
        source_binding = inputs.get("source_binding")
    if not isinstance(source_binding, dict):
        source_binding = {}
    lookup_resource = _first_source_text(
        raw_lookup.get("resource_id"),
        source_binding.get("resource_id"),
    )
    lookup_version = _first_source_text(
        raw_lookup.get("source_version"),
        raw_lookup.get("version"),
        source_binding.get("source_version"),
        source_binding.get("version"),
    )
    result_resource, result_version = _source_identity_from_result(
        source_result)
    expected_resources = {
        value for value in (
            _text(guidance.get("resource_id")), result_resource) if value
    }
    expected_versions = {
        value for value in (
            _text(guidance.get("workbook_revision")), result_version) if value
    }
    if expected_resources and (
            not lookup_resource or lookup_resource not in expected_resources):
        return None
    if expected_versions and (
            not lookup_version or lookup_version not in expected_versions):
        return None
    return (price_column, item_column)


def _lookup_source_identity(
    inputs: Dict[str, Any], merged_inputs: Dict[str, Any],
) -> Optional[Tuple[str, str]]:
    """Return the resource/version identity of a selected price lookup."""
    lookups = [
        raw for raw in (
            merged_inputs.get("price_lookup"), inputs.get("price_lookup"))
        if isinstance(raw, dict)
    ]
    if not lookups:
        return None
    bindings = [
        raw for raw in (
            merged_inputs.get("source_binding"),
            inputs.get("source_binding"))
        if isinstance(raw, dict)
    ]
    resource = _first_source_text(
        *[raw.get("resource_id") for raw in lookups],
        *[raw.get("resource_id") for raw in bindings],
    )
    version = _first_source_text(
        *[raw.get("source_version") for raw in lookups],
        *[raw.get("version") for raw in lookups],
        *[raw.get("source_version") for raw in bindings],
        *[raw.get("version") for raw in bindings],
    )
    if not resource or not version:
        return None
    return resource, version


def _matching_selected_formula_source(
    assignment: Dict[str, Any],
    context: Dict[str, Any],
    inputs: Dict[str, Any],
    merged_inputs: Dict[str, Any],
) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Find the unique lookup source carrying an explicit selected formula.

    The proof is accepted only from a dataset result whose source identity
    matches the verified price lookup and that actually carries formula proof
    for an explicitly selected cell. No schema column is guessed and no row
    value is compared with the freight amount.
    """
    identity = _lookup_source_identity(inputs, merged_inputs)
    if identity is None:
        return None
    lookup_resource, lookup_version = identity
    candidates: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for step in assignment.get("steps") or []:
        if not isinstance(step, dict):
            continue
        if _text(step.get("adapter")) != "dataset.read":
            continue
        status = _text(step.get("status"))
        if status and status != "applied":
            continue
        result = _step_result_payload(step, context)
        if not isinstance(result, dict):
            continue
        resource, version = _source_identity_from_result(result)
        if resource != lookup_resource or version != lookup_version:
            continue
        proof = result.get("formula_proof")
        if not isinstance(proof, dict) or not proof:
            continue
        fallback_sheet = _first_source_text(
            (result.get("verification") or {}).get("sheet")
            if isinstance(result.get("verification"), dict) else "",
            result.get("sheet"),
            (result.get("source") or {}).get("sheet")
            if isinstance(result.get("source"), dict) else "",
        )
        if _proof_formula_cell(proof, fallback_sheet) is None:
            continue
        candidates.append((step, result))
    if len(candidates) != 1:
        return None
    return candidates[0]


def _selected_freight_formula_guidance(
    *,
    assignment: Dict[str, Any],
    context: Dict[str, Any],
    inputs: Dict[str, Any],
    merged_inputs: Dict[str, Any],
    amount: str,
    currency: str,
) -> Optional[Dict[str, Any]]:
    """Evidence for a manually entered freight charge with no reviewed refs.

    This does not manufacture reviewed-formula authority, lesson identity or
    source_refs entry. It only lets the existing component-overlap guard
    inspect the explicit formula proof already present in the matching lookup
    source.
    """
    match = _matching_selected_formula_source(
        assignment, context, inputs, merged_inputs)
    if match is None:
        return None
    step, result = match
    source_step_id = _text(step.get("step_id"))
    resource, version = _source_identity_from_result(result)
    if not source_step_id or not resource or not version:
        return None
    return {
        "amount": amount,
        "currency": currency,
        "lesson_id": "",
        "lesson_revision": "",
        "freight_status": "",
        "source_step_id": source_step_id,
        "resource_id": resource,
        "workbook_revision": version,
        "manual": True,
    }


GUIDED_QUOTE_COMPONENT_OVERLAP_ANSWER = (
    "guided_quote_component_overlap_choice_v1")
_QUOTE_COMPONENT_OVERLAP_CHOICES = ("included", "separate")


def _quote_component_overlap_binding(
    *,
    step: Any,
    guidance: Dict[str, Any],
    run_id: Any,
    assignment_id: Any,
    price_cell: str,
    freight_cell: str,
    price_status: str,
    item_id: str,
    proof: Any,
) -> Dict[str, Any]:
    step = step if isinstance(step, dict) else {}
    guidance = guidance if isinstance(guidance, dict) else {}
    binding = {
        "decision": "quote_component_overlap",
        "step_id": _text(step.get("step_id")),
        "run_id": _text(run_id),
        "assignment_id": _text(assignment_id),
        "currency": _text(guidance.get("currency")).upper(),
        "inputs_hash": canonical_sha256(step.get("inputs") or {}),
        "source_step_id": _text(guidance.get("source_step_id")),
        "resource_id": _text(guidance.get("resource_id")),
        "workbook_revision": _text(guidance.get("workbook_revision")),
        "lesson_id": _text(guidance.get("lesson_id")),
        "lesson_revision": _text(guidance.get("lesson_revision")),
        "amount": _text(guidance.get("amount")),
        "freight_status": _text(guidance.get("freight_status")),
        "price_cell": _text(price_cell),
        "freight_cell": _text(freight_cell),
        "price_status": _text(price_status),
        "item_id": _text(item_id),
        "formula_proof_hash": (
            canonical_sha256(proof) if isinstance(proof, dict) else ""),
    }
    if guidance.get("manual") is True:
        binding["manual"] = True
    return binding


def _parse_quote_component_overlap_answer(
        resolution: Any, *, manual: bool = False) -> str:
    answer = _text(resolution)
    if answer not in _QUOTE_COMPONENT_OVERLAP_CHOICES:
        if manual:
            raise QuoteInputError(
                "Reply with exactly 'included' or 'separate' for the "
                "selected worksheet component and manually entered charge "
                "overlap.")
        raise QuoteInputError(
            "Reply with exactly 'included' or 'separate' for the reviewed "
            "freight overlap.")
    return answer


def _quote_component_overlap_decision(
    binding: Dict[str, Any], context: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    if not isinstance(binding, dict) or not binding:
        return None
    context = context if isinstance(context, dict) else {}
    task_revision = context.get("task_revision")
    if isinstance(task_revision, dict) and str(
            task_revision.get("authorization") or "").lower() == "cancelled":
        return None
    provenance = context.get("provenance")
    provenance = provenance if isinstance(provenance, dict) else {}
    requester = _text(provenance.get("requester_id"))
    for resolved in context.get("resolved_gaps") or []:
        if not isinstance(resolved, dict) or resolved.get("status") != "resolved":
            continue
        metadata = resolved.get("inputs")
        if not isinstance(metadata, dict):
            continue
        if metadata.get("answer_contract") != (
                GUIDED_QUOTE_COMPONENT_OVERLAP_ANSWER):
            continue
        if metadata.get("quote_component_overlap") != binding:
            continue
        if _text(resolved.get("step_id")) != _text(binding.get("step_id")):
            continue
        try:
            decision = _parse_quote_component_overlap_answer(
                resolved.get("resolution_value"),
                manual=binding.get("manual") is True)
        except QuoteInputError:
            continue
        actor = ""
        for key in ("resolved_by", "actor", "actor_id"):
            actor = _text(resolved.get(key))
            if actor:
                break
        if not actor:
            match = re.search(
                r"\[by ([^\]]+)\]", _text(resolved.get("resolution")))
            actor = match.group(1).strip() if match else ""
        if requester and actor and requester != actor:
            continue
        return {
            "decision": decision,
            "actor": actor,
            "question_id": _text(resolved.get("question_id")),
            "binding": copy.deepcopy(binding),
        }
    return None


def _quote_component_overlap_guidance_receipt(
    guidance: Dict[str, Any], decision: Dict[str, Any], amount_added: str,
) -> Dict[str, Any]:
    receipt = dict(guidance)
    binding = decision.get("binding") or {}
    if decision.get("source") != "lesson":
        # The per-run answer decides. Keep any reviewed lesson option as
        # read-only provenance instead of presenting it as the applied choice.
        lesson_treatment = receipt.pop("price_treatment", None)
        lesson_proof = receipt.pop("price_proof", None)
        if lesson_treatment in ("included", "separate"):
            receipt["lesson_price_treatment"] = lesson_treatment
            receipt["price_treatment_source"] = "answer"
        if isinstance(lesson_proof, dict):
            receipt["lesson_price_proof"] = copy.deepcopy(lesson_proof)
    receipt.update({
        "decision": decision.get("decision"),
        "actor": decision.get("actor") or "",
        "question_id": decision.get("question_id") or "",
        "price_cell": binding.get("price_cell") or "",
        "freight_cell": binding.get("freight_cell") or "",
        "original_amount": guidance.get("amount"),
        "amount_added": amount_added,
    })
    if decision.get("source") == "lesson":
        current_evidence = copy.deepcopy(decision.get("price_proof") or {})
        receipt.update({
            "price_treatment": decision.get("price_treatment"),
            "price_treatment_source": "lesson",
            "decision_source": "lesson",
            "lesson_price_cell": decision.get("lesson_price_cell") or "",
            "price_formula_fingerprint": (
                current_evidence.get("formula_fingerprint") or ""),
            "price_proof": current_evidence,
            "current_evidence": copy.deepcopy(current_evidence),
            "eligible_price_cells": list(
                decision.get("eligible_price_cells") or []),
        })
    return receipt


def _lesson_reused_price_treatment(
    *,
    guidance: Dict[str, Any],
    proof: Any,
    binding: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Return the stored explicit treatment only for one exact price match.

    The reviewer's option is reused only when the current verified raw proof
    exposes exactly one eligible price cell matching the lesson's row-
    translated identity on the same sheet/column and exact workbook version.
    Manual guidance, legacy guidance without an option and ambiguous evidence
    never enter this path; the caller then raises the existing business gap.
    """
    from core.assignment_plan import _eligible_price_proof_identities

    if not isinstance(guidance, dict) or not isinstance(binding, dict):
        return None
    if guidance.get("manual") is True:
        return None
    treatment = guidance.get("price_treatment")
    lesson_price_cell = guidance.get("price_cell")
    lesson_proof = guidance.get("price_proof")
    if (treatment not in ("included", "separate")
            or not isinstance(lesson_price_cell, str)
            or not isinstance(lesson_proof, dict)):
        return None
    lesson_match = re.fullmatch(
        r"([A-Z]{1,3})([1-9][0-9]*)", lesson_price_cell)
    parsed_price = _parse_quote_cell(binding.get("price_cell"), "")
    if lesson_match is None or parsed_price is None:
        return None
    price_sheet, price_local, _price_row = parsed_price
    price_match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]*)", price_local)
    if price_match is None or lesson_match.group(1) != price_match.group(1):
        return None
    identities = _eligible_price_proof_identities(proof)
    current = identities.get(price_local)
    if not isinstance(current, dict):
        return None
    sheet_key = _quote_sheet_key(current.get("sheet"))
    if (not sheet_key or sheet_key != _quote_sheet_key(price_sheet)
            or sheet_key != _quote_sheet_key(lesson_proof.get("sheet"))):
        return None
    version = _text(guidance.get("workbook_revision"))
    resource_id = guidance.get("resource_id")
    valid_resource = (
        (isinstance(resource_id, str) and bool(resource_id.strip()))
        or type(resource_id) is int
    )
    proof_version = _text(
        lesson_proof.get("workbook_revision")
        or lesson_proof.get("source_version"))
    if (not version or not valid_resource
            or proof_version != version
            or _text(current.get("workbook_revision")) != version
            or lesson_proof.get("resource_id") != resource_id
            or _text(lesson_proof.get("column")) != price_match.group(1)
            or _text(current.get("column")) != price_match.group(1)
            or _text(lesson_proof.get("formula_fingerprint"))
            != _text(current.get("formula_fingerprint"))
            or lesson_proof.get("anchor_row") != current.get("anchor_row")):
        return None
    matching = [
        cell for cell, identity in identities.items()
        if _text(identity.get("column")) == _text(lesson_proof.get("column"))
        and _text(identity.get("formula_fingerprint"))
        == _text(lesson_proof.get("formula_fingerprint"))
        and identity.get("anchor_row") == lesson_proof.get("anchor_row")
        and _text(identity.get("workbook_revision")) == version
        and _quote_sheet_key(identity.get("sheet")) == sheet_key
    ]
    if matching != [price_local]:
        return None
    eligible_cells = sorted(
        identities,
        key=lambda value: (
            len(re.match(r"([A-Z]+)", value).group(1)), value))
    current_evidence = {
        "resource_id": resource_id,
        "workbook_revision": version,
        "source_version": version,
        "sheet": current.get("sheet"),
        "column": current.get("column"),
        "cell": price_local,
        "formula_fingerprint": current.get("formula_fingerprint"),
        "anchor_row": current.get("anchor_row"),
        "status": "dependent",
        "eligible_price_cells": eligible_cells,
    }
    return {
        "decision": treatment,
        "actor": "",
        "question_id": "",
        "binding": copy.deepcopy(binding),
        "source": "lesson",
        "price_treatment": treatment,
        "lesson_id": _text(guidance.get("lesson_id")),
        "lesson_revision": _text(guidance.get("lesson_revision")),
        "lesson_price_cell": lesson_price_cell,
        "price_proof": current_evidence,
        "eligible_price_cells": eligible_cells,
        "price_formula_fingerprint": current.get("formula_fingerprint"),
    }


def _quote_component_overlap_gap(
    *,
    item_id: str,
    price_cell: str,
    freight_cell: str,
    price_status: str,
    guidance: Dict[str, Any],
    dependent_entries: Sequence[Dict[str, Any]],
    context: Dict[str, Any],
    proof: Any,
) -> Dict[str, Any]:
    manual = guidance.get("manual") is True
    if manual:
        choice_text = (
            " Reply with exactly 'included' if the selected price already "
            "includes the selected worksheet component, or 'separate' if the "
            "manually entered charge is a separate amount to add.")
        charge_note = (
            f" The manually entered charge is separate from the formula in "
            f"{freight_cell} and can be a different amount.")
        if price_status == "same_cell":
            reason = (
                "the selected unit price is the same workbook cell as the "
                "selected worksheet component formula; adding the manually "
                "entered charge again would count it twice")
            question = (
                f"Does the selected unit price in {price_cell} already include "
                f"the selected worksheet component in {freight_cell}, or is "
                f"the manually entered charge a separate charge to add?"
                f"{charge_note}{choice_text}")
        elif price_status == "dependent":
            reason = (
                "the selected unit price formula depends on the selected "
                "worksheet component formula on the same worksheet row")
            question = (
                f"Does the selected unit price in {price_cell} already include "
                f"the selected worksheet component in {freight_cell}, or "
                f"should the manually entered charge be added separately?"
                f"{charge_note}{choice_text}")
        else:
            reason = (
                "the selected unit price cell could not be resolved against "
                "the selected worksheet component formula on the same "
                "worksheet row")
            question = (
                f"Does the selected unit price in {price_cell} already include "
                f"the selected worksheet component in {freight_cell}, or is "
                f"the manually entered charge separate? The dependency of "
                f"{price_cell} on {freight_cell} could not be resolved from "
                f"the workbook formula evidence.{charge_note}{choice_text}")
    else:
        choice_text = (
            " Reply with exactly 'included' if the selected price already "
            "includes the reviewed freight, or 'separate' if the freight is a "
            "separate charge.")
        if price_status == "same_cell":
            reason = (
                "the selected unit price is the same workbook cell as the "
                "reviewed freight formula; adding the freight again would "
                "count it twice")
            question = (
                f"Does the selected unit price in {price_cell} already include "
                f"the reviewed freight in {freight_cell}, or is the freight in "
                f"{freight_cell} a separate charge to add?{choice_text}")
        elif price_status == "dependent":
            reason = (
                "the selected unit price formula depends on the reviewed "
                "freight formula on the same worksheet row")
            question = (
                f"Does the selected unit price in {price_cell} already include "
                f"the reviewed freight in {freight_cell}, or should the freight "
                f"in {freight_cell} be added separately?{choice_text}")
        else:
            reason = (
                "the selected unit price cell could not be resolved against "
                "the reviewed freight formula on the same worksheet row")
            question = (
                f"Does the selected unit price in {price_cell} already include "
                f"the reviewed freight in {freight_cell}, or is the freight "
                f"separate? The dependency of {price_cell} on {freight_cell} "
                f"could not be resolved from the workbook formula evidence."
                f"{choice_text}")
    dependent_evidence = [
        {
            "sheet": entry.get("sheet"),
            "cell": entry.get("cell"),
            "status": entry.get("status"),
        }
        for entry in dependent_entries
    ]
    evidence = {
        "price_cell": price_cell,
        "freight_cell": freight_cell,
        "price_cell_status": price_status,
        "same_row_formula_dependents": dependent_evidence,
        "source_step_id": guidance.get("source_step_id"),
        "resource_id": guidance.get("resource_id"),
        "workbook_revision": guidance.get("workbook_revision"),
        "lesson_id": guidance.get("lesson_id"),
        "lesson_revision": guidance.get("lesson_revision"),
    }
    context = context if isinstance(context, dict) else {}
    binding = _quote_component_overlap_binding(
        step=context.get("step"),
        guidance=guidance,
        run_id=context.get("run_id"),
        assignment_id=context.get("assignment_id"),
        price_cell=price_cell,
        freight_cell=freight_cell,
        price_status=price_status,
        item_id=item_id,
        proof=proof,
    )
    return {
        "concept": "quote_component_overlap",
        "reason": reason,
        "question": question,
        "item": item_id,
        "affected_subjects": [item_id] if item_id else [price_cell],
        "checked_evidence": [freight_cell, price_cell],
        "evidence": evidence,
        "formula_evidence": evidence,
        "kind": "business_decision",
        "resolver": "quote owner",
        "waiting": {
            "state": "waiting_for_person",
            "party": "pricing owner",
            "resume_on": "answer",
            "detail": reason,
        },
        "inputs": {
            "quote_component_overlap": binding,
            "binding_key": canonical_sha256(binding),
            "answer_contract": GUIDED_QUOTE_COMPONENT_OVERLAP_ANSWER,
        },
    }


def _guard_reviewed_freight_component_overlap(
    *,
    guidance: dict,
    assignment: Dict[str, Any],
    context: Dict[str, Any],
    inputs: Dict[str, Any],
    merged_inputs: Dict[str, Any],
    line_items: Sequence[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    try:
        if Decimal(str(guidance.get("amount"))) == 0:
            return None
    except (InvalidOperation, ValueError, TypeError):
        pass
    source_step_id = _text(guidance.get("source_step_id"))
    if not source_step_id:
        return None
    source_step = _assignment_step(assignment, source_step_id)
    source_result = _step_result_payload(source_step, context)
    if not isinstance(source_result, dict):
        return None
    proof = source_result.get("formula_proof")
    raw_lookup_present = (
        isinstance(merged_inputs.get("price_lookup"), dict)
        or isinstance(inputs.get("price_lookup"), dict))
    if raw_lookup_present:
        columns = _catalog_price_columns(
            assignment, context, guidance, source_result,
            inputs, merged_inputs)
    else:
        columns = _mapping_price_columns(
            assignment, context, guidance, source_step_id,
            merged_inputs)
    if columns is None:
        return None
    if not _source_result_matches_guidance(source_result, guidance, proof):
        return None
    price_column, item_column = columns
    fallback_sheet = _first_source_text(
        (source_result.get("verification") or {}).get("sheet")
        if isinstance(source_result.get("verification"), dict) else "",
        source_result.get("sheet"),
        (source_result.get("source") or {}).get("sheet")
        if isinstance(source_result.get("source"), dict) else "",
    )
    proof_cell = _proof_formula_cell(proof, fallback_sheet)
    raw_entries = (
        proof.get("same_row_formula_dependents")
        if isinstance(proof, dict) else None)
    if not isinstance(raw_entries, list):
        raw_entries = []
    if proof_cell is None:
        freight_sheet = fallback_sheet
        freight_local = "?"
        freight_row = None
    else:
        freight_sheet, freight_local, freight_row = proof_cell
    freight_ref = (
        f"{freight_sheet}!{freight_local}" if freight_sheet
        else freight_local)
    normalized_entries: List[Dict[str, Any]] = []
    entries_by_cell: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for raw_entry in raw_entries:
        normalized = _normalize_dependent_entry(raw_entry, freight_sheet)
        if normalized is None:
            continue
        normalized_entries.append(normalized)
        key = (normalized["sheet_key"], normalized["cell"])
        previous = entries_by_cell.get(key)
        if previous is None or (
                _DEPENDENT_STATUS_PRIORITY[normalized["status"]]
                > _DEPENDENT_STATUS_PRIORITY[previous["status"]]):
            entries_by_cell[key] = normalized

    def boundary(
        *, allow_lesson: bool = False, **kwargs: Any,
    ) -> Optional[Dict[str, Any]]:
        gap = _quote_component_overlap_gap(
            guidance=guidance,
            dependent_entries=normalized_entries,
            context=context,
            proof=proof,
            **kwargs,
        )
        binding = (
            (gap.get("inputs") or {}).get("quote_component_overlap") or {})
        decision = _quote_component_overlap_decision(binding, context)
        if decision is not None:
            # An explicit per-run answer always prevails over lesson guidance.
            return decision
        if allow_lesson and kwargs.get("price_status") == "dependent":
            reused = _lesson_reused_price_treatment(
                guidance=guidance, proof=proof, binding=binding)
            if reused is not None:
                return reused
        raise NeedsContext(gap)

    # When the proof cell itself is missing, still fail closed for any
    # locatable price cell from the matched compiled source.
    schema_positions = _schema_column_positions(
        source_result, price_column)
    if not schema_positions:
        positions_unresolved = True
    else:
        positions_unresolved = False
    freight_sheet_key = _quote_sheet_key(freight_sheet)
    overlap_requests: List[Dict[str, Any]] = []
    for line in line_items:
        if not isinstance(line, dict):
            continue
        item_id = _text(line.get("item_id") or line.get("sku"))
        rows = _rows_for_quote_line(source_result, line, item_column)
        if not rows:
            if proof_cell is None:
                continue
            # The compiled row cannot be matched back to the source step:
            # fail closed rather than assume the price is independent.
            letter = (
                get_column_letter(schema_positions[0] + 1)
                if schema_positions else "?")
            price_ref = (
                f"{freight_sheet}!{letter}?" if freight_sheet
                else f"{letter}?")
            overlap_requests.append({
                "item_id": item_id,
                "price_cell": price_ref,
                "freight_cell": freight_ref,
                "price_status": "unresolved",
            })
            continue
        for row in rows:
            if positions_unresolved:
                letter = "?"
                price_ref = (
                    f"{freight_sheet}!{letter}?" if freight_sheet
                    else f"{letter}?")
                overlap_requests.append({
                    "item_id": item_id,
                    "price_cell": price_ref,
                    "freight_cell": freight_ref,
                    "price_status": "unresolved",
                })
                continue
            row_number = _sheet_row_number(row)
            for position in schema_positions:
                letter = get_column_letter(position + 1)
                if row_number is None:
                    price_ref = (
                        f"{freight_sheet}!{letter}?" if freight_sheet
                        else f"{letter}?")
                    overlap_requests.append({
                        "item_id": item_id,
                        "price_cell": price_ref,
                        "freight_cell": freight_ref,
                        "price_status": "unresolved",
                    })
                    continue
                price_local = f"{letter}{row_number}"
                price_ref = (
                    f"{freight_sheet}!{price_local}" if freight_sheet
                    else price_local)
                if proof_cell is None or freight_row is None:
                    overlap_requests.append({
                        "item_id": item_id,
                        "price_cell": price_ref,
                        "freight_cell": freight_ref,
                        "price_status": "unresolved",
                    })
                    continue
                if _same_cell(
                        freight_sheet, price_local,
                        freight_sheet, freight_local):
                    status = "same_cell"
                elif row_number != freight_row:
                    # Same-row evidence only covers the reviewed formula's
                    # row; other rows are outside this overlap guard.
                    continue
                else:
                    entry = entries_by_cell.get(
                        (freight_sheet_key, price_local))
                    status = (
                        entry["status"] if entry is not None
                        else "independent")
                if status in ("same_cell", "dependent", "unresolved"):
                    overlap_requests.append({
                        "item_id": item_id,
                        "price_cell": price_ref,
                        "freight_cell": freight_ref,
                        "price_status": status,
                    })
    if not overlap_requests:
        return None
    overlap_decision = None
    # A stored lesson treatment is reusable only for one selected price
    # cell. Multiple/ambiguous overlap positions require the per-run decision.
    allow_lesson = len(overlap_requests) == 1
    for request in overlap_requests:
        overlap_decision = boundary(
            allow_lesson=allow_lesson, **request)
    return overlap_decision


def _validate_term_receipt(
    receipt: Any, currency: str, freight: Any, tax: Any,
    context: Optional[Dict[str, Any]] = None, *,
    gross_margin: Optional[Decimal] = None,
    freight_guidance_out: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Revalidate compiled money-term provenance at consumption.

    The receipt is an integrity check, not authorization. The bound term is
    re-resolved from the current accepted job teaching/facts and its expiry/
    scope/role/value are checked again at the consumption boundary.
    """
    if not isinstance(receipt, dict) or not receipt:
        raise QuoteInputError(
            "quote term provenance is missing; recompile the work request")
    context = context or {}
    currency_term = receipt.get("currency")
    if not isinstance(currency_term, dict):
        raise QuoteInputError("quote term receipt has no currency provenance")
    if str(currency_term.get("value") or "").strip().upper() != str(
            currency or "").strip().upper():
        raise QuoteInputError(
            "quote currency differs from its accepted term provenance")
    _resolve_current_term(
        currency_term, context=context, label="quote currency",
        expected_value=currency, expected_currency="",
        roles=(ROLE_CURRENCY,))
    freight_term = receipt.get("freight")
    if not isinstance(freight_term, dict):
        raise QuoteInputError("quote term receipt has no freight provenance")
    try:
        if Decimal(str(freight_term.get("value"))) != Decimal(str(freight)):
            raise QuoteInputError(
                "quote freight differs from its accepted term provenance")
    except (InvalidOperation, ValueError) as exc:
        raise QuoteInputError(
            "quote freight provenance is not a finite decimal") from exc
    freight_scope = _resolve_current_term(
        freight_term, context=context, label="quote freight",
        expected_value=freight, expected_currency=currency,
        roles=(ROLE_FREIGHT_AMOUNT,))
    if freight_guidance_out is not None:
        freight_guidance_out["refs"] = freight_scope["refs"]
    tax_term = receipt.get("tax")
    if not isinstance(tax_term, dict):
        raise QuoteInputError("quote term receipt has no tax provenance")
    basis = str((tax or {}).get("basis") or "").strip().lower()
    taught = str(tax_term.get("value") or "").strip()
    if basis in ("none", "zero", "exempt"):
        if taught.lower() not in ("0", "0.00", "none", "zero", "exempt",
                                  "false"):
            raise QuoteInputError(
                "quote tax exemption differs from its accepted term")
        _resolve_current_term(
            tax_term, context=context, label="quote tax exemption",
            expected_value=taught, expected_currency=currency,
            roles=(ROLE_TAX_EXEMPTION,))
    else:
        expected = (tax or {}).get("rate") if basis == "rate" else (
            tax or {}).get("amount")
        try:
            if Decimal(taught) != Decimal(str(expected)):
                raise QuoteInputError(
                    "quote tax differs from its accepted term provenance")
        except (InvalidOperation, ValueError) as exc:
            raise QuoteInputError(
                "quote tax provenance is not a finite decimal") from exc
        _resolve_current_term(
            tax_term, context=context, label="quote tax",
            expected_value=expected, expected_currency=currency,
            roles=((ROLE_TAX_RATE,) if basis == "rate"
                   else (ROLE_TAX_AMOUNT,)))
    margin_term = receipt.get("gross_margin")
    if gross_margin is not None:
        if not isinstance(margin_term, dict):
            raise QuoteInputError("quote term receipt has no gross margin provenance")
        _resolve_current_term(
            margin_term, context=context, label="quote gross margin",
            expected_value=gross_margin, expected_currency=currency,
            roles=(ROLE_GROSS_MARGIN,))
    elif margin_term is not None:
        raise QuoteInputError("quote gross margin input differs from its accepted term")
    return receipt


def _price_lookup_gap(reason: str, question: str) -> NeedsContext:
    return NeedsContext({
        "concept": "verified_price_lookup",
        "reason": reason,
        "question": question,
        "kind": "missing_evidence",
        "next_retrieval": "re-read the authorized versioned price dataset",
        "next_action": "read the verified price rows and retry",
    })


def _exact_currency_code(value: Any) -> bool:
    """An explicitly confirmed three-letter uppercase ASCII currency code."""
    return (
        isinstance(value, str)
        and len(value) == 3
        and all("A" <= character <= "Z" for character in value)
    )


def _price_lookup_coverage_complete(coverage: Any) -> bool:
    """Only an explicit complete coverage proof establishes full coverage.

    An absent or merely descriptive coverage field is not proof; the read must
    state ``complete`` as the boolean true, so a missing field never widens the
    verified scope silently.
    """
    return isinstance(coverage, dict) and coverage.get("complete") is True


def _verified_price_lookup_result(
    price_lookup: Dict[str, Any], context: Dict[str, Any],
) -> Dict[str, Any]:
    """Find the one applied, verified dataset.read result for this lookup."""
    assignment = context.get("assignment") or {}
    previous = context.get("previous_results") or {}
    resource_id = _text(price_lookup.get("resource_id"))
    version = _text(
        price_lookup.get("source_version") or price_lookup.get("version"))
    if not resource_id or not version:
        raise _price_lookup_gap(
            "the verified price lookup has no resource binding or version",
            "Can the authorized price dataset be resolved again?")
    candidates: List[Dict[str, Any]] = []
    for step in assignment.get("steps") or []:
        if not isinstance(step, dict):
            continue
        if _text(step.get("adapter")) != "dataset.read":
            continue
        if _text(step.get("status")) != "applied":
            continue
        step_id = _text(step.get("step_id"))
        result = previous.get(step_id)
        if result is None and isinstance(step.get("result"), dict):
            result = step.get("result")
        if not isinstance(result, dict):
            continue
        verification = result.get("verification")
        if (not isinstance(verification, dict)
                or _text(verification.get("status")) != "verified"):
            continue
        if _text(verification.get("resource_id")) != resource_id:
            continue
        if _text(verification.get("version")) != version:
            continue
        result_resource_id = _text(result.get("resource_id"))
        if result_resource_id and result_resource_id != resource_id:
            continue
        result_version = _text(
            result.get("source_version") or result.get("version"))
        if result_version and result_version != version:
            continue
        candidates.append(result)
    if len(candidates) != 1:
        raise _price_lookup_gap(
            "the verified price read is missing, stale or ambiguous",
            "Can the authorized price dataset be read again?")
    result = candidates[0]
    if result.get("truncated") is not False:
        raise _price_lookup_gap(
            "the verified price read is truncated",
            "Can the complete authorized price dataset be read again?")
    if not _price_lookup_coverage_complete(result.get("coverage")):
        raise _price_lookup_gap(
            "the verified price read does not cover every requested row",
            "Can the complete authorized price dataset be read again?")
    rows = result.get("rows")
    if not isinstance(rows, list) or not rows:
        raise _price_lookup_gap(
            "the verified price read returned no rows",
            "Can the authorized price dataset be read again?")
    matched_count = result.get("matched_count")
    if type(matched_count) is not int or matched_count != len(rows):
        raise _price_lookup_gap(
            "the verified price read row count is incomplete",
            "Can the complete authorized price dataset be read again?")
    return result


def _apply_verified_price_lookup(
    inputs: Dict[str, Any], context: Dict[str, Any],
) -> List[Dict[str, Any]]:
    raw_lookup = inputs.get("price_lookup")
    if raw_lookup is None:
        return list(inputs.get("line_items") or [])
    if not isinstance(raw_lookup, dict):
        raise _price_lookup_gap(
            "the verified price lookup mapping is not an object",
            "Which columns identify the item, price and currency?")
    source_binding = inputs.get("source_binding")
    if not isinstance(source_binding, dict):
        source_binding = {}
    lookup = {
        key: _text(raw_lookup.get(key))
        for key in ("item_column", "price_column", "currency_column")
    }
    if "confirmed_price_currency" in raw_lookup:
        confirmed_value = raw_lookup.get("confirmed_price_currency")
        confirmed_currency = _text(confirmed_value)
        if "currency_column" in raw_lookup:
            raise _price_lookup_gap(
                "the verified price lookup cannot combine a currency column "
                "with a confirmed price currency",
                "Which one currency authority applies to the price rows?")
        if not _exact_currency_code(confirmed_value):
            raise _price_lookup_gap(
                "the confirmed price currency must be exactly three uppercase "
                "ASCII letters",
                "Which explicit price currency applies to these rows?")
        lookup["confirmed_price_currency"] = confirmed_currency
        lookup.pop("currency_column", None)
    status_columns = raw_lookup.get("status_columns")
    if status_columns is not None:
        if (not isinstance(status_columns, (list, tuple))
                or any(not isinstance(column, str)
                       for column in status_columns)):
            raise _price_lookup_gap(
                "the verified price lookup status columns are invalid",
                "Which status columns apply to these price rows?")
        lookup["status_columns"] = list(status_columns)
    date_columns = raw_lookup.get("date_columns")
    if date_columns is not None:
        if (not isinstance(date_columns, (list, tuple))
                or any(not isinstance(column, str)
                       for column in date_columns)):
            raise _price_lookup_gap(
                "the verified price lookup date columns are invalid",
                "Which explicit price-date columns apply to these rows?")
        lookup["date_columns"] = list(date_columns)
    term_columns = raw_lookup.get("term_columns")
    if term_columns is not None:
        if (not isinstance(term_columns, (list, tuple))
                or any(not isinstance(column, str)
                       for column in term_columns)):
            raise _price_lookup_gap(
                "the verified price lookup term columns for unit, pack size and price basis are invalid",
                "Which explicit term columns for unit, pack size and price basis apply to these rows?")
        lookup["term_columns"] = list(term_columns)
    mapped_columns = raw_lookup.get("mapped_columns")
    if mapped_columns is not None:
        if not isinstance(mapped_columns, dict):
            raise _price_lookup_gap(
                "the verified price lookup repeated column groups are invalid",
                "Which repeated item, price and currency columns apply?")
        cleaned_mapped: Dict[str, List[str]] = {}
        for kind in ("item", "price", "currency"):
            headers = mapped_columns.get(kind)
            if headers is None:
                continue
            if (not isinstance(headers, (list, tuple))
                    or any(not isinstance(column, str) or not column
                           for column in headers)):
                raise _price_lookup_gap(
                    "the verified price lookup repeated column groups are "
                    "invalid",
                    "Which repeated item, price and currency columns apply?")
            if headers:
                cleaned_mapped[kind] = list(headers)
        if cleaned_mapped:
            lookup["mapped_columns"] = cleaned_mapped
    resource_id = _text(
        raw_lookup.get("resource_id") or source_binding.get("resource_id"))
    version = _text(
        raw_lookup.get("source_version") or raw_lookup.get("version")
        or source_binding.get("source_version")
        or source_binding.get("version"))
    result = _verified_price_lookup_result({
        **lookup,
        "resource_id": resource_id,
        "source_version": version,
    }, context)
    from core.quote_rows import resolve_price_lookup_lines

    return resolve_price_lookup_lines(
        line_items=list(inputs.get("line_items") or []),
        rows=list(result.get("rows") or []),
        lookup=lookup,
        resource_id=resource_id,
        version=version,
        sheet=_text(source_binding.get("sheet")),
    )


def _verify_quote_supplier_replies(
    assignment: Dict[str, Any], line_items: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Bind confirmed supplier terms to exact authorized quote items."""
    evidence = []
    lead_times = {}
    for step in quote_wait_steps(assignment):
        inputs = step.get("inputs") or {}
        correlation = inputs.get("correlation_id")
        reply = step.get("external_response") or {}
        result = step.get("result") or {}
        verification = result.get("verification") or {}
        if (step.get("status") != "applied" or not correlation
                or correlation != reply.get("correlation_id")
                or not reply.get("reply_id")
                or not reply.get("material_sha256")
                or verification.get("status") != "verified"
                or correlation != verification.get("version")):
            raise QuoteInputError("supplier term has no settled quote reply")
        item_id = str(inputs.get("subject") or "").strip()
        if not item_id:
            raise QuoteInputError("supplier reply needs an exact quote item")
        rows = [
            row for row in line_items
            if str(row.get("item_id") or row.get("sku") or "").strip() == item_id
        ]
        if len(rows) != 1:
            raise QuoteInputError(
                "supplier reply must match one exact authorized quote item")
        term_type = inputs.get("expected_answer_type")
        if term_type == "lead_time":
            lead_time = confirmed_lead_time(result.get("value"))
            if lead_time is None:
                raise QuoteInputError(
                    "supplier lead time needs explicit business or calendar days")
            if lead_times.setdefault(item_id, lead_time) != lead_time:
                raise QuoteInputError(
                    f"conflicting confirmed lead times for {item_id}")
            term = {"lead_time": lead_time}
        else:
            confirmed = _decimal(result.get("value"), "confirmed supplier price")
            recorded = _decimal(rows[0].get("unit_price"), "authorized quote unit price")
            if confirmed != recorded:
                raise QuoteInputError(
                    f"confirmed supplier price for {item_id} differs from the "
                    "authorized quote row; read the updated supplier offer")
            term = {"unit_price": str(recorded)}
        evidence.append({
            "step_id": step.get("step_id"),
            "correlation_id": correlation,
            "reply_id": reply.get("reply_id"),
            "material_sha256": reply.get("material_sha256"),
            "item_id": item_id,
            **term,
        })
    return evidence


GUIDED_QUOTE_TERM_ANSWER = "guided_quote_term_amount_v1"
_GUIDED_QUOTE_TERM_RE = re.compile(
    r"([0-9]{1,12}(?:\.[0-9]{1,6})?)\s+([A-Za-z]{3})")


def _guided_quote_term_binding(term, step, currency, run_id, assignment_id):
    return {
        "term": term, "step_id": step["step_id"],
        "run_id": run_id,
        "assignment_id": assignment_id,
        "currency": str(currency or ""),
        "inputs_hash": canonical_sha256(step.get("inputs") or {}),
    }


def _parse_guided_quote_term_answer(resolution, currency):
    match = _GUIDED_QUOTE_TERM_RE.fullmatch(str(resolution or "").strip())
    if match is None or match[2].upper() != currency:
        raise QuoteInputError(
            f"Enter a non-negative amount in {currency}, such as 12.50 {currency}.")
    return match[1]


def _guided_quote_term_answer(binding, context):
    for gap in context.get("resolved_gaps") or []:
        metadata = gap.get("inputs") or {}
        if (gap.get("status") == "resolved"
                and metadata.get("answer_contract") == GUIDED_QUOTE_TERM_ANSWER
                and metadata.get("quote_term") == binding
                and gap.get("step_id") == binding["step_id"]):
            return _parse_guided_quote_term_answer(
                gap["resolution_value"], binding["currency"])
    return None


def _apply_guided_quote_terms(merged_inputs, inputs, context):
    if (merged_inputs.get("term_receipt") is not None
            or merged_inputs.get("term_binding_required")
            or merged_inputs.get("gross_margin") is not None):
        return merged_inputs
    step = context.get("step") or {}
    run_id = context.get("run_id")
    assignment_id = context.get("assignment_id")
    currency = str(inputs.get("currency") or "").strip().upper()
    if not (step.get("step_id") and run_id and assignment_id
            and re.fullmatch(r"[A-Z]{3}", currency)):
        return merged_inputs
    for term in ("freight", "tax"):
        if term in merged_inputs and merged_inputs[term] is not None:
            continue
        binding = _guided_quote_term_binding(
            term, step, currency, run_id, assignment_id)
        answer = _guided_quote_term_answer(binding, context)
        if answer is None:
            raise NeedsContext({
                "concept": "quote_input",
                "reason": f"the quote is missing its {term} amount",
                "question": f"What is the {term} amount? Enter an amount in {currency}, such as 12.50 {currency}.",
                "kind": "missing_evidence",
                "next_retrieval": "confirm the missing quote term",
                "next_action": "read authorized evidence and retry",
                "resolver": "quote owner",
                "inputs": {
                    "quote_term": binding,
                    "binding_key": canonical_sha256(binding),
                    "answer_contract": GUIDED_QUOTE_TERM_ANSWER,
                },
            })
        merged_inputs[term] = (
            answer if term == "freight" else {"basis": "amount", "amount": answer}
        )
    return merged_inputs


def validate_guided_quote_term_answer(record, question, step, resolution,
                                      run_id=""):
    inputs = question.get("inputs") or {}
    binding = inputs.get("quote_term") or {}
    term = binding.get("term")
    if (term not in ("freight", "tax") or not step
            or step.get("adapter") != "quote.calculate"):
        raise QuoteInputError("The guided quote term binding is invalid.")
    assignment = record.get("assignment") or {}
    currency = str((step.get("inputs") or {}).get("currency") or "").strip().upper()
    expected = _guided_quote_term_binding(
        term, step, currency, run_id, assignment.get("assignment_id"))
    if binding != expected:
        raise QuoteInputError(
            "the guided quote term no longer matches the persisted quote step")
    return _parse_guided_quote_term_answer(
        resolution, expected["currency"])


def validate_quote_component_overlap_answer(record, question, step, resolution,
                                            run_id=""):
    inputs = question.get("inputs") if isinstance(question, dict) else {}
    inputs = inputs if isinstance(inputs, dict) else {}
    binding = inputs.get("quote_component_overlap")
    if (inputs.get("answer_contract") != GUIDED_QUOTE_COMPONENT_OVERLAP_ANSWER
            or not isinstance(binding, dict) or not binding
            or not isinstance(step, dict)
            or _text(step.get("adapter")) != "quote.calculate"):
        raise QuoteInputError(
            "The guided quote component overlap binding is invalid.")
    answer = _parse_quote_component_overlap_answer(
        resolution, manual=binding.get("manual") is True)
    assignment = record.get("assignment") if isinstance(record, dict) else {}
    assignment = assignment if isinstance(assignment, dict) else {}
    step_inputs = step.get("inputs")
    step_inputs = step_inputs if isinstance(step_inputs, dict) else {}
    currency = _text(step_inputs.get("currency")).upper()
    record_run = _text(record.get("run_id")) if isinstance(record, dict) else ""
    if not (
            binding.get("step_id")
            and _text(step.get("step_id")) == binding.get("step_id")
            and binding.get("run_id")
            and _text(run_id) == binding.get("run_id")
            and (not record_run or record_run == binding.get("run_id"))
            and binding.get("assignment_id")
            and _text(assignment.get("assignment_id"))
            == binding.get("assignment_id")
            and len(currency) == 3
            and binding.get("currency") == currency
            and binding.get("inputs_hash")
            == canonical_sha256(step.get("inputs") or {})):
        raise QuoteInputError(
            "the guided quote component overlap no longer matches the "
            "persisted quote step")
    receipt = step_inputs.get("term_receipt")
    if not isinstance(receipt, dict):
        raise QuoteInputError(
            "the reviewed freight authority is missing from the quote step")
    freight = step_inputs.get("freight")
    if freight in (None, "") and isinstance(receipt.get("freight"), dict):
        freight = receipt["freight"].get("value")
    tax = step_inputs.get("tax")
    if not isinstance(tax, dict) and isinstance(receipt.get("tax"), dict):
        taught_tax = _text(receipt["tax"].get("value"))
        tax_role = (
            canonical_role(receipt["tax"].get("role"))
            or _text(receipt["tax"].get("role")).lower())
        if taught_tax.lower() in (
                "0", "0.00", "none", "zero", "exempt", "false"):
            tax = {"basis": "none"}
        elif tax_role == (
                canonical_role(ROLE_TAX_RATE) or ROLE_TAX_RATE):
            tax = {"basis": "rate", "rate": taught_tax}
        elif tax_role == (
                canonical_role(ROLE_TAX_AMOUNT) or ROLE_TAX_AMOUNT):
            tax = {"basis": "amount", "amount": taught_tax}
    gross_margin = None
    if "gross_margin" in step_inputs:
        gross_margin = validate_role_value(
            ROLE_GROSS_MARGIN, step_inputs["gross_margin"])
    elif isinstance(receipt.get("gross_margin"), dict):
        gross_margin = validate_role_value(
            ROLE_GROSS_MARGIN, receipt["gross_margin"].get("value"))
    term_context = {
        "assignment": assignment,
        "facts": assignment.get("facts") or [],
        "teaching": assignment.get("teaching_snapshot") or {},
    }
    freight_guidance: Dict[str, Any] = {}
    _validate_term_receipt(
        receipt, currency, freight, tax,
        term_context, gross_margin=gross_margin,
        freight_guidance_out=freight_guidance)
    try:
        scale = int(step_inputs.get("scale") or 2)
        amount_text = _money_text(_decimal(freight, "freight"), scale)
    except (InvalidOperation, ValueError, TypeError, QuoteInputError) as exc:
        raise QuoteInputError(
            "the reviewed freight amount is not a finite decimal") from exc
    guidance = _reviewed_freight_guidance(
        freight_guidance.get("refs") or [], amount_text, currency)
    validation_inputs = dict(step_inputs)
    record_inputs = record.get("inputs") if isinstance(record, dict) else None
    for container in (record_inputs, assignment):
        if not isinstance(container, dict):
            continue
        for key in ("price_lookup", "source_binding"):
            if key not in validation_inputs and key in container:
                validation_inputs[key] = container[key]
    if not guidance:
        guidance = _selected_freight_formula_guidance(
            assignment=assignment,
            context={},
            inputs=validation_inputs,
            merged_inputs=validation_inputs,
            amount=amount_text,
            currency=currency,
        )
    if not guidance and _lookup_source_identity(
            validation_inputs, validation_inputs) is None:
        binding_lookup = {
            "price_lookup": {
                "resource_id": binding.get("resource_id"),
                "source_version": binding.get("workbook_revision"),
            },
        }
        guidance = _selected_freight_formula_guidance(
            assignment=assignment,
            context={},
            inputs=binding_lookup,
            merged_inputs=binding_lookup,
            amount=amount_text,
            currency=currency,
        )
    if not guidance:
        raise QuoteInputError(
            "the reviewed freight guidance is no longer current")
    if guidance.get("manual") is True:
        if binding.get("manual") is not True:
            raise QuoteInputError(
                "the selected worksheet component binding no longer matches "
                "the manually entered charge")
    elif binding.get("manual") is True:
        raise QuoteInputError(
            "the reviewed freight guidance is no longer current")
    for key in (
            "source_step_id", "resource_id", "workbook_revision",
            "lesson_id", "lesson_revision", "currency", "amount",
            "freight_status"):
        expected = _text(guidance.get(key))
        if key == "currency":
            expected = expected.upper()
        if key == "amount":
            try:
                if Decimal(_text(binding.get(key))) != Decimal(expected):
                    raise QuoteInputError(
                        "the guided quote component overlap amount changed")
            except (InvalidOperation, ValueError) as exc:
                raise QuoteInputError(
                    "the guided quote component overlap amount is invalid"
                ) from exc
            continue
        if _text(binding.get(key)) != expected:
            raise QuoteInputError(
                "the guided quote component overlap no longer matches the "
                "current freight source, lesson, revision or amount")
    source_step = _assignment_step(
        assignment, _text(guidance.get("source_step_id")))
    source_result = _step_result_payload(source_step, {})
    if not isinstance(source_result, dict):
        raise QuoteInputError(
            "the reviewed freight source result is unavailable")
    resource, version = _source_identity_from_result(source_result)
    if (not resource or not version
            or resource != _text(guidance.get("resource_id"))
            or version != _text(guidance.get("workbook_revision"))):
        raise QuoteInputError(
            "the reviewed freight source identity changed")
    proof = source_result.get("formula_proof")
    if not isinstance(proof, dict):
        raise QuoteInputError(
            "the reviewed freight formula proof is unavailable")
    if _text(proof.get("workbook_revision")) and (
            _text(proof.get("workbook_revision"))
            != _text(guidance.get("workbook_revision"))):
        raise QuoteInputError(
            "the reviewed freight workbook revision changed")
    if binding.get("formula_proof_hash") != canonical_sha256(proof):
        raise QuoteInputError(
            "the reviewed freight formula evidence changed")
    fallback_sheet = _first_source_text(
        (source_result.get("verification") or {}).get("sheet")
        if isinstance(source_result.get("verification"), dict) else "",
        source_result.get("sheet"),
        (source_result.get("source") or {}).get("sheet")
        if isinstance(source_result.get("source"), dict) else "",
    )
    proof_cell = _proof_formula_cell(proof, fallback_sheet)
    if proof_cell is None:
        freight_sheet = fallback_sheet
        freight_ref = (
            f"{freight_sheet}!?" if freight_sheet else "?")
        if (binding.get("price_status") != "unresolved"
                or binding.get("freight_cell") != freight_ref):
            raise QuoteInputError(
                "the reviewed freight formula cell changed")
        return answer
    freight_sheet, freight_local, freight_row = proof_cell
    freight_ref = (
        f"{freight_sheet}!{freight_local}" if freight_sheet
        else freight_local)
    if binding.get("freight_cell") != freight_ref:
        raise QuoteInputError(
            "the reviewed freight formula cell changed")
    price_cell = _text(binding.get("price_cell"))
    price_status = binding.get("price_status")
    parsed_price = _parse_quote_cell(price_cell, freight_sheet)
    if price_status == "same_cell":
        if parsed_price is None or not _same_cell(
                freight_sheet, parsed_price[1],
                freight_sheet, freight_local):
            raise QuoteInputError(
                "the selected price cell no longer matches the reviewed "
                "freight cell")
    elif price_status == "dependent":
        if parsed_price is None or parsed_price[2] != freight_row:
            raise QuoteInputError(
                "the selected price cell is no longer on the reviewed "
                "freight row")
        entries = [
            _normalize_dependent_entry(entry, freight_sheet)
            for entry in proof.get("same_row_formula_dependents") or []
        ]
        if not any(
                entry is not None
                and entry["cell"] == parsed_price[1]
                and entry["status"] == "dependent"
                for entry in entries):
            raise QuoteInputError(
                "the selected price formula no longer depends on the "
                "reviewed freight formula")
    elif price_status == "unresolved":
        if parsed_price is not None:
            if _same_cell(
                    freight_sheet, parsed_price[1],
                    freight_sheet, freight_local):
                raise QuoteInputError(
                    "the selected price cell status changed")
            entries = [
                _normalize_dependent_entry(entry, freight_sheet)
                for entry in proof.get("same_row_formula_dependents") or []
            ]
            if any(
                    entry is not None
                    and entry["cell"] == parsed_price[1]
                    and entry["status"] != "unresolved"
                    for entry in entries):
                raise QuoteInputError(
                    "the selected price cell status changed")
    else:
        raise QuoteInputError(
            "the guided quote component overlap price status is invalid")
    return answer


@register_assignment_adapter(
    "quote.calculate",
    description="Calculate evidence-backed line items with exact decimals",
    metadata={"effect": "local", "required_actions": ["calculate"],
              "required_inputs": ["line_items", "currency", "freight", "tax"],
              "allow_standing_authorization": False},
)
async def _quote_calculate(
    inputs: Dict[str, Any], context: Dict[str, Any],
) -> Dict[str, Any]:
    try:
        merged_inputs = _merge_resolved_discount_inputs(inputs, context)
        gross_margin = None
        if "gross_margin" in merged_inputs:
            gross_margin = validate_role_value(
                ROLE_GROSS_MARGIN, merged_inputs["gross_margin"])
        assignment = context.get("assignment") or {}
        teaching = context.get("teaching") or assignment.get("teaching_snapshot") or {}
        taught_margin = applicable_gross_margin_key(teaching)
        if taught_margin:
            term_receipt = merged_inputs.get("term_receipt") or {}
            bound_margin = term_receipt.get("gross_margin") if isinstance(term_receipt, dict) else None
            if (gross_margin is None or not isinstance(bound_margin, dict)
                    or bound_margin.get("source") != "teaching"
                    or bound_margin.get("basis") != taught_margin):
                raise QuoteInputError("quote omitted or replaced its applicable gross margin")
        line_items = _apply_verified_price_lookup(merged_inputs, context)
        merged_inputs = _apply_guided_quote_terms(
            merged_inputs, inputs, context)
        fees = merged_inputs.get("fees")
        receipt = merged_inputs.get("term_receipt")
        if receipt is not None and _has_tax_fee_extension(
                line_items, merged_inputs.get("tax"), fees):
            raise NeedsContext(_tax_fee_extension_gap(
                "tax and fee extensions are not supported with compiled "
                "quote term provenance; recompile the quote terms"))
        supplier_replies = _verify_quote_supplier_replies(assignment, line_items)
        result = calculate_line_items(
            line_items=line_items,
            currency=str(merged_inputs.get("currency") or ""),
            freight=merged_inputs.get("freight"),
            tax=merged_inputs.get("tax"),
            discount_rules=merged_inputs.get("discount_rules") or [],
            as_of=str(merged_inputs.get("as_of") or ""),
            rounding=str(merged_inputs.get("rounding") or "half_up"),
            scale=int(merged_inputs.get("scale") or 2),
            rounding_authority=str(
                merged_inputs.get("rounding_authority")
                or "currency_minor_unit"),
            source_evidence=merged_inputs.get("source_evidence") or [],
            gross_margin=gross_margin,
            fees=fees,
        )
        if receipt is None and (
                merged_inputs.get("term_binding_required") or gross_margin is not None):
            raise QuoteInputError(
                "compiled quote term provenance is missing; recompile the "
                "work request")
        if receipt is not None:
            original_freight = merged_inputs.get("freight")
            freight_guidance: Dict[str, Any] = {}
            result["term_receipt"] = _validate_term_receipt(
                receipt, str(merged_inputs.get("currency") or ""),
                original_freight, merged_inputs.get("tax"),
                context, gross_margin=gross_margin,
                freight_guidance_out=freight_guidance)
            calculation = result["calculation_receipt"]
            guidance = _reviewed_freight_guidance(
                freight_guidance.get("refs") or [], calculation["freight"], calculation["currency"])
            manual_guidance = False
            if not guidance:
                guidance = _selected_freight_formula_guidance(
                    assignment=assignment,
                    context=context,
                    inputs=inputs,
                    merged_inputs=merged_inputs,
                    amount=calculation["freight"],
                    currency=calculation["currency"],
                )
                manual_guidance = guidance is not None
            if guidance:
                overlap = _guard_reviewed_freight_component_overlap(
                    guidance=guidance,
                    assignment=assignment,
                    context=context,
                    inputs=inputs,
                    merged_inputs=merged_inputs,
                    line_items=line_items,
                )
                if overlap is not None and (
                        overlap.get("decision") == "included"):
                    result = calculate_line_items(
                        line_items=line_items,
                        currency=str(merged_inputs.get("currency") or ""),
                        freight="0",
                        tax=merged_inputs.get("tax"),
                        discount_rules=merged_inputs.get("discount_rules") or [],
                        as_of=str(merged_inputs.get("as_of") or ""),
                        rounding=str(merged_inputs.get("rounding") or "half_up"),
                        scale=int(merged_inputs.get("scale") or 2),
                        rounding_authority=str(
                            merged_inputs.get("rounding_authority")
                            or "currency_minor_unit"),
                        source_evidence=merged_inputs.get("source_evidence") or [],
                        gross_margin=gross_margin,
                        fees=fees,
                    )
                    result["term_receipt"] = _validate_term_receipt(
                        receipt, str(merged_inputs.get("currency") or ""),
                        original_freight, merged_inputs.get("tax"),
                        context, gross_margin=gross_margin)
                    calculation = result["calculation_receipt"]
                if overlap is not None:
                    guidance = _quote_component_overlap_guidance_receipt(
                        guidance, overlap, calculation["freight"])
                if not manual_guidance or overlap is not None:
                    result["freight_guidance_receipt"] = guidance
        if supplier_replies:
            result["calculation_receipt"]["confirmed_supplier_prices"] = [
                term for term in supplier_replies if "unit_price" in term]
            result["calculation_receipt"]["confirmed_supplier_lead_times"] = [
                term for term in supplier_replies if "lead_time" in term]
        import copy

        explicit_payment = "payment_method" in merged_inputs
        if explicit_payment:
            if merged_inputs.get("fees"):
                raise QuoteInputError(
                    "payment_method cannot be combined with explicit fees")
            method = merged_inputs.get("payment_method")
            try:
                policy = (
                    assignment["teaching_snapshot"]["output_requirements"]
                    ["payment_policies"].get(method))
            except (KeyError, TypeError, AttributeError):
                policy = None
            apply_payment = True
        else:
            method = None
            policy = None
            apply_payment = False
            if not merged_inputs.get("fees"):
                try:
                    payment_policies = (
                        assignment["teaching_snapshot"]["output_requirements"]
                        ["payment_policies"])
                except (KeyError, TypeError, AttributeError):
                    payment_policies = None
                if isinstance(payment_policies, dict):
                    policies = [
                        (candidate_method, candidate_policy)
                        for candidate_method, candidate_policy
                        in payment_policies.items()
                        if isinstance(candidate_policy, dict)
                    ]
                    if len(policies) == 1:
                        receipt = result.get("calculation_receipt")
                        receipt_currency = (
                            receipt.get("currency")
                            if isinstance(receipt, dict) else None)
                        candidate_method, candidate_policy = policies[0]
                        if (receipt_currency is not None
                                and candidate_policy.get("currency")
                                == receipt_currency):
                            method, policy = candidate_method, candidate_policy
                            apply_payment = True

        if apply_payment:
            receipt = result["calculation_receipt"]
            try:
                receipt_total = receipt["total"]
                receipt_currency = receipt["currency"]
                receipt_scale = receipt["scale"]
                rounding_mode = _ROUNDING_MODES[receipt["rounding"]]
            except (KeyError, TypeError) as exc:
                raise QuoteInputError(
                    "calculation receipt lacks payment rounding terms") from exc

            from core.quote_payment_terms import evaluate_payment_terms
            try:
                option = evaluate_payment_terms(
                    policy,
                    method,
                    line_items,
                    receipt_total,
                    receipt_currency,
                    receipt_scale,
                    rounding_mode,
                )
            except ValueError as exc:
                raise QuoteInputError(str(exc)) from exc
            if not isinstance(option, dict):
                raise QuoteInputError(
                    "payment terms evaluation returned an invalid option")
            payment_option = dict(option)
            payment_option["category_evidence"] = [
                {"category": item.get("category"),
                 "item_id": item.get("item_id")}
                for item in line_items
            ]
            payment_option["policy_snapshot"] = copy.deepcopy(policy)
            receipt["payment_option"] = payment_option
        return result
    except NeedsContext as exc:
        _bind_quote_gap(exc.gap, inputs, context)
        raise
    except (QuoteInputError, TermContractError) as exc:
        gap = {
            "concept": "quote_input",
            "reason": str(exc),
            "question": str(exc),
            "kind": "missing_evidence",
            "next_retrieval": (
                "confirm the missing or invalid quote field with the "
                "customer or the governing agreement"),
            "next_action": (
                "read the authorized customer/agreement evidence and retry"),
            "resolver": "quote owner",
        }
        _bind_quote_gap(gap, inputs, context)
        raise NeedsContext(gap) from exc
