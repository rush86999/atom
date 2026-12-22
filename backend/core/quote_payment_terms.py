"""Reusable quote-only payment eligibility and fee evaluation.

The evaluator is policy-driven: the caller supplies the complete taught payment
policy at evaluation time. No currency conversion, method inference, category
inference from labels, or company-specific rules live in this module.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from decimal import (
    Decimal,
    InvalidOperation,
    ROUND_05UP,
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
    localcontext,
)
from typing import Any, Dict, List

_ROUNDING_MODES = frozenset({
    ROUND_05UP,
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
})
_POLICY_FIELDS = (
    "id",
    "revision",
    "method",
    "currency",
    "allowed_categories",
    "max_total",
    "fee_rate",
)
_THRESHOLD_FIELDS = ("fee_above", "fee_from")
_LINE_NUMERIC_FIELDS = (
    "amount",
    "line_total",
    "extended_price",
    "unit_price",
    "quantity",
    "pack_size",
)
_MAX_SCALE = 28


def _to_decimal(value: Any, name: str) -> Decimal:
    """Convert one finite numeric input to Decimal without binary drift."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{name} must be a finite decimal number")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{name} must be a finite decimal number")
        number = Decimal(str(value))
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{name} must be a finite decimal number")
        try:
            number = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{name} must be a finite decimal number") from None
    else:
        raise ValueError(f"{name} must be a finite decimal number")
    if not number.is_finite():
        raise ValueError(f"{name} must be a finite decimal number")
    if number == 0:
        return Decimal(0)
    return number


def _currency(value: Any, name: str) -> str:
    """Validate one unambiguous three-letter transaction currency code."""
    if not isinstance(value, str):
        raise ValueError(
            f"{name} must be an unambiguous three-letter currency code")
    code = value.strip().upper()
    if len(code) != 3 or not code.isascii() or not code.isalpha():
        raise ValueError(
            f"{name} must be an unambiguous three-letter currency code")
    return code


def _method(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _read_policy(policy: Any) -> Dict[str, Any]:
    if not isinstance(policy, Mapping):
        raise ValueError("policy must be a mapping")
    missing = [field for field in _POLICY_FIELDS if field not in policy]
    if missing:
        raise ValueError(
            "policy is missing required field(s): " + ", ".join(missing))
    threshold_fields = [
        field for field in _THRESHOLD_FIELDS if field in policy]
    if not threshold_fields:
        raise ValueError("missing threshold: specify fee_above or fee_from")
    if len(threshold_fields) != 1:
        raise ValueError(
            "policy must specify exactly one of fee_above (exclusive) or "
            "fee_from (inclusive)")

    policy_id = policy["id"]
    if not isinstance(policy_id, str) or not policy_id.strip():
        raise ValueError("policy.id must be a non-empty string")
    policy_id = policy_id.strip()

    revision = policy["revision"]
    if isinstance(revision, str):
        if not revision.strip():
            raise ValueError(
                "policy.revision must be a non-empty string or integer")
        revision = revision.strip()
    elif isinstance(revision, bool) or not isinstance(revision, int):
        raise ValueError(
            "policy.revision must be a non-empty string or integer")

    policy_method = _method(policy["method"], "policy.method")
    policy_currency = _currency(policy["currency"], "policy.currency")

    categories = policy["allowed_categories"]
    if not isinstance(categories, (list, tuple)) or not categories:
        raise ValueError(
            "policy.allowed_categories must be a non-empty list of strings")
    allowed_categories: List[str] = []
    for index, category in enumerate(categories):
        if not isinstance(category, str) or not category.strip():
            raise ValueError(
                f"policy.allowed_categories[{index}] must be a "
                "non-empty string")
        allowed_categories.append(category)

    max_total = _to_decimal(policy["max_total"], "policy.max_total")
    threshold_field = threshold_fields[0]
    fee_threshold = _to_decimal(
        policy[threshold_field], f"policy.{threshold_field}")
    fee_rate = _to_decimal(policy["fee_rate"], "policy.fee_rate")
    if max_total < 0:
        raise ValueError("policy.max_total must not be negative")
    if fee_threshold < 0:
        raise ValueError(
            f"policy.{threshold_field} must not be negative")
    if fee_threshold > max_total:
        raise ValueError(
            f"policy.{threshold_field} must not exceed policy.max_total")
    if fee_rate < 0 or fee_rate > 1:
        raise ValueError(
            "policy.fee_rate must be a fraction between 0 and 1")

    return {
        "id": policy_id,
        "revision": revision,
        "method": policy_method,
        "currency": policy_currency,
        "allowed_categories": allowed_categories,
        "max_total": max_total,
        "threshold_field": threshold_field,
        "fee_threshold": fee_threshold,
        "fee_rate": fee_rate,
    }


def _quantize(value: Decimal, quantum: Decimal, rounding: str) -> Decimal:
    quantum_exponent = abs(quantum.as_tuple().exponent)
    with localcontext() as context:
        digits = len(value.as_tuple().digits)
        exponent = abs(value.as_tuple().exponent)
        context.prec = max(28, digits + exponent + quantum_exponent + 10)
        try:
            return value.quantize(quantum, rounding=rounding)
        except InvalidOperation:
            raise ValueError(
                "amount is out of range for the requested scale") from None


def _money(value: Decimal, scale: int) -> str:
    quantum = Decimal((0, (1,), -scale))
    return format(value.quantize(quantum), "f")


def evaluate_payment_terms(
    policy: Any,
    method: Any,
    lines: Any,
    total: Any,
    currency: Any,
    scale: Any,
    rounding: Any,
) -> Dict[str, Any]:
    """Evaluate quote-only payment eligibility against an explicit policy.

    ``total`` is the full quote total in the transaction currency, including
    tax and freight and excluding any payment fee. It is rounded to ``scale``
    with the supplied Decimal ``rounding`` constant before the inclusive
    ``max_total`` check and the threshold check: ``fee_above`` applies
    strictly above its threshold and ``fee_from`` applies at or above its
    threshold. Exactly one of those two policy fields must be present. When
    eligible, the fee is computed once on the whole rounded total; it is
    never applied per line and never compounded.

    A disallowed category or a total above ``max_total`` returns
    ``eligible=False`` with a zero fee. A line without an explicit exact
    category returns ``eligible=False`` with a clarification reason; labels
    are never used to infer a category. Invalid or missing policy data,
    currency or method mismatch or ambiguity, negative or non-finite inputs,
    and bad thresholds raise ``ValueError``. The receipt includes the
    threshold key matching the one supplied by the policy.
    """
    terms = _read_policy(policy)

    if (isinstance(scale, bool) or not isinstance(scale, int)
            or scale < 0 or scale > _MAX_SCALE):
        raise ValueError(
            f"scale must be an integer between 0 and {_MAX_SCALE}")
    if not isinstance(rounding, str) or rounding not in _ROUNDING_MODES:
        raise ValueError("rounding must be a Decimal rounding constant")

    quote_method = _method(method, "method")
    if quote_method != terms["method"]:
        raise ValueError(
            f"method mismatch: quote method {quote_method!r} does not match "
            f"policy method {terms['method']!r}")

    quote_currency = _currency(currency, "currency")
    if quote_currency != terms["currency"]:
        raise ValueError(
            f"currency mismatch: quote currency {quote_currency} does not "
            f"match policy currency {terms['currency']}; currency conversion "
            "is not supported")

    total_amount = _to_decimal(total, "total")
    if total_amount < 0:
        raise ValueError("total must not be negative")

    if not isinstance(lines, (list, tuple)) or not lines:
        raise ValueError("lines must be a non-empty list of line items")
    for index, line in enumerate(lines, start=1):
        if not isinstance(line, Mapping):
            raise ValueError(f"line {index} must be a mapping")
        if "currency" in line:
            raw_line_currency = line["currency"]
            if raw_line_currency is None or (
                    isinstance(raw_line_currency, str)
                    and not raw_line_currency.strip()):
                raise ValueError(f"line {index} currency is ambiguous")
            line_currency = _currency(
                raw_line_currency, f"line {index} currency")
            if line_currency != quote_currency:
                raise ValueError(
                    f"line {index} currency {line_currency} does not match "
                    f"quote currency {quote_currency}; currency conversion "
                    "is not supported")
        for field in _LINE_NUMERIC_FIELDS:
            if field in line:
                value = _to_decimal(line[field], f"line {index} {field}")
                if value < 0:
                    raise ValueError(
                        f"line {index} {field} must not be negative")

    quantum = Decimal((0, (1,), -scale))
    basis_total = abs(_quantize(total_amount, quantum, rounding))
    zero_fee = _quantize(Decimal(0), quantum, rounding)

    def result(eligible: bool, reason: str,
               fee_amount: Decimal) -> Dict[str, Any]:
        final_total = _quantize(basis_total + fee_amount, quantum, rounding)
        return {
            "eligible": bool(eligible),
            "reason": reason,
            "basis_total": _money(basis_total, scale),
            "fee_amount": _money(fee_amount, scale),
            "final_total": _money(abs(final_total), scale),
            "currency": quote_currency,
            "method": quote_method,
            "policy_id": terms["id"],
            "revision": terms["revision"],
            "fee_rate": format(terms["fee_rate"], "f"),
            "max_total": format(terms["max_total"], "f"),
            terms["threshold_field"]: format(
                terms["fee_threshold"], "f"),
        }

    # Every line must carry an explicit exact category. An absent or unusable
    # category needs clarification and is never inferred from a label.
    for index, line in enumerate(lines, start=1):
        category = line.get("category")
        if not isinstance(category, str) or not category.strip():
            return result(
                False,
                f"clarification_required: line {index} has no explicit "
                "category; category cannot be inferred from its label",
                zero_fee,
            )

    # Exact, case-sensitive membership on every line; mixed orders are
    # eligible only when every line's category is allowed.
    for index, line in enumerate(lines, start=1):
        category = line["category"]
        if category not in terms["allowed_categories"]:
            return result(
                False,
                f"disallowed_category: line {index} category {category!r} "
                "is not allowed by the policy; clarification is required if "
                "the category is unknown",
                zero_fee,
            )

    if basis_total > terms["max_total"]:
        return result(
            False,
            f"over_max_total: basis total {format(basis_total, 'f')} exceeds "
            f"max_total {format(terms['max_total'], 'f')}",
            zero_fee,
        )

    if terms["threshold_field"] == "fee_above":
        if basis_total <= terms["fee_threshold"]:
            return result(True, "not_above_fee_threshold", zero_fee)
    elif basis_total < terms["fee_threshold"]:
        return result(True, "not_from_fee_threshold", zero_fee)

    if terms["fee_rate"] == 0:
        return result(True, "zero_fee_rate", zero_fee)

    fee_amount = _quantize(
        basis_total * terms["fee_rate"], quantum, rounding)
    if fee_amount == 0:
        return result(True, "fee_rounds_to_zero", zero_fee)
    return result(True, "fee_applied", fee_amount)
