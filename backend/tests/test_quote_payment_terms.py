"""Synthetic tests for quote-only payment terms and planner pass-through."""

import json
from decimal import (
    Decimal,
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
)

import pytest

from core.quote_payment_terms import evaluate_payment_terms
from core.assignment_planner import AssignmentPlanError, plan_assignment


RESULT_KEYS = {
    "eligible",
    "reason",
    "basis_total",
    "fee_amount",
    "final_total",
    "currency",
    "method",
    "policy_id",
    "revision",
    "fee_rate",
    "max_total",
    "fee_above",
}


def _policy(**overrides):
    policy = {
        "id": "synthetic-parts-policy",
        "revision": "rev-1",
        "method": "credit_card",
        "currency": "CAD",
        "allowed_categories": ["service", "machinery"],
        "max_total": "3000.00",
        "fee_above": "1000.00",
        "fee_rate": "0.024",
    }
    policy.update(overrides)
    return policy


def _lines(*categories):
    return [
        {
            "item_id": f"synthetic-part-{index}",
            "category": category,
            "currency": "CAD",
        }
        for index, category in enumerate(categories, start=1)
    ]


_DEFAULT = object()


def _evaluate(
    policy=_DEFAULT,
    method="credit_card",
    lines=_DEFAULT,
    total="1500.00",
    currency="CAD",
    scale=2,
    rounding=ROUND_HALF_UP,
):
    return evaluate_payment_terms(
        _policy() if policy is _DEFAULT else policy,
        method,
        _lines("service") if lines is _DEFAULT else lines,
        total,
        currency,
        scale,
        rounding,
    )


def test_eligible_mixed_order_applies_fee_once_on_whole_total():
    result = _evaluate(
        lines=_lines("service", "machinery", "service"),
        total="1500.00",
    )
    assert set(result) == RESULT_KEYS
    assert result["eligible"] is True
    assert result["reason"] == "fee_applied"
    assert result["basis_total"] == "1500.00"
    assert result["fee_amount"] == "36.00"
    assert result["final_total"] == "1536.00"
    assert result["currency"] == "CAD"
    assert result["method"] == "credit_card"
    assert result["policy_id"] == "synthetic-parts-policy"
    assert result["revision"] == "rev-1"
    assert result["fee_rate"] == "0.024"
    assert result["max_total"] == "3000.00"
    assert result["fee_above"] == "1000.00"
    # Fee is not compounded: 1536.00 * 0.024 would add another 36.86.
    assert Decimal(result["final_total"]) == (
        Decimal(result["basis_total"]) + Decimal(result["fee_amount"]))


@pytest.mark.parametrize(
    "total, eligible, fee, final, reason",
    [
        ("999.99", True, "0.00", "999.99", "not_above_fee_threshold"),
        ("1000.00", True, "0.00", "1000.00", "not_above_fee_threshold"),
        ("1000.01", True, "24.00", "1024.01", "fee_applied"),
        ("1000.20", True, "24.00", "1024.20", "fee_applied"),
        ("1000.21", True, "24.01", "1024.22", "fee_applied"),
        ("3000.00", True, "72.00", "3072.00", "fee_applied"),
        ("3000.01", False, "0.00", "3000.01", "over_max_total"),
        ("5000.00", False, "0.00", "5000.00", "over_max_total"),
    ],
)
def test_threshold_is_exclusive_and_max_is_inclusive(
        total, eligible, fee, final, reason):
    result = _evaluate(total=total)
    assert result["eligible"] is eligible
    assert result["reason"].startswith(reason)
    assert result["basis_total"] == total
    assert result["fee_amount"] == fee
    assert result["final_total"] == final
    assert Decimal(result["final_total"]) == (
        Decimal(result["basis_total"]) + Decimal(result["fee_amount"]))


@pytest.mark.parametrize(
    "rounding, basis, fee, final",
    [
        (ROUND_HALF_UP, "1000.20", "24.00", "1024.20"),
        (ROUND_HALF_EVEN, "1000.20", "24.00", "1024.20"),
        (ROUND_HALF_DOWN, "1000.20", "24.00", "1024.20"),
        (ROUND_DOWN, "1000.20", "24.00", "1024.20"),
        (ROUND_FLOOR, "1000.20", "24.00", "1024.20"),
        (ROUND_UP, "1000.20", "24.01", "1024.21"),
        (ROUND_CEILING, "1000.20", "24.01", "1024.21"),
    ],
)
def test_decimal_rounding_constant_controls_fee_rounding(
        rounding, basis, fee, final):
    # 1000.20 * 0.024 = 24.0048 exactly; directed rounding keeps it 24.00.
    result = _evaluate(total="1000.20", rounding=rounding)
    assert result["basis_total"] == basis
    assert result["fee_amount"] == fee
    assert result["final_total"] == final


@pytest.mark.parametrize(
    "rounding, basis, fee, final",
    [
        (ROUND_HALF_UP, "1000.21", "24.01", "1024.22"),
        (ROUND_HALF_EVEN, "1000.20", "24.00", "1024.20"),
        (ROUND_HALF_DOWN, "1000.20", "24.00", "1024.20"),
        (ROUND_UP, "1000.21", "24.01", "1024.22"),
        (ROUND_CEILING, "1000.21", "24.01", "1024.22"),
        (ROUND_DOWN, "1000.20", "24.00", "1024.20"),
        (ROUND_FLOOR, "1000.20", "24.00", "1024.20"),
    ],
)
def test_basis_total_is_rounded_before_threshold_and_fee(
        rounding, basis, fee, final):
    # The unrounded total has a half-cent; the rounded basis decides whether
    # the exclusive threshold is crossed and what the fee is charged on.
    result = _evaluate(total="1000.205", rounding=rounding)
    assert result["eligible"] is True
    assert result["basis_total"] == basis
    assert result["fee_amount"] == fee
    assert result["final_total"] == final


def test_rounding_basis_before_threshold_avoids_fee_at_exact_threshold():
    at_threshold = _evaluate(total="1000.004", rounding=ROUND_HALF_UP)
    assert at_threshold["basis_total"] == "1000.00"
    assert at_threshold["eligible"] is True
    assert at_threshold["reason"] == "not_above_fee_threshold"
    assert at_threshold["fee_amount"] == "0.00"
    assert at_threshold["final_total"] == "1000.00"

    above_threshold = _evaluate(total="1000.004", rounding=ROUND_UP)
    assert above_threshold["basis_total"] == "1000.01"
    assert above_threshold["eligible"] is True
    assert above_threshold["reason"] == "fee_applied"
    assert above_threshold["fee_amount"] == "24.01"
    assert above_threshold["final_total"] == "1024.02"


def test_decimal_inputs_avoid_binary_float_fee_drift():
    # Decimal("1000.21") * Decimal("0.024") = 24.00504 -> 24.01 half-up.
    result = _evaluate(total=Decimal("1000.21"), policy=_policy(
        max_total=Decimal("3000.00"),
        fee_above=Decimal("1000.00"),
        fee_rate=Decimal("0.024"),
    ))
    assert result["basis_total"] == "1000.21"
    assert result["fee_amount"] == "24.01"
    assert result["final_total"] == "1024.22"
    assert result["fee_rate"] == "0.024"
    assert result["max_total"] == "3000.00"
    assert result["fee_above"] == "1000.00"


def test_nonzero_scale_formats_all_money_and_rounds_fee():
    result = _evaluate(total="1000.0005", scale=3, rounding=ROUND_HALF_UP)
    assert result["eligible"] is True
    assert result["basis_total"] == "1000.001"
    assert result["fee_amount"] == "24.000"
    assert result["final_total"] == "1024.001"

    zero_scale = _evaluate(total="1500.6", scale=0, rounding=ROUND_HALF_UP)
    assert zero_scale["basis_total"] == "1501"
    assert zero_scale["fee_amount"] == "36"
    assert zero_scale["final_total"] == "1537"


def test_mixed_order_is_ineligible_when_any_line_category_is_disallowed():
    policy = _policy(allowed_categories=["service"])
    result = _evaluate(
        policy=policy,
        lines=_lines("service", "machinery"),
        total="1500.00",
    )
    assert result["eligible"] is False
    assert result["reason"].startswith("disallowed_category")
    assert "machinery" in result["reason"]
    assert result["basis_total"] == "1500.00"
    assert result["fee_amount"] == "0.00"
    assert result["final_total"] == "1500.00"


def test_single_disallowed_category_is_ineligible_without_fee():
    result = _evaluate(
        policy=_policy(allowed_categories=["service"]),
        lines=_lines("machinery"),
        total="2000.00",
    )
    assert result["eligible"] is False
    assert result["reason"].startswith("disallowed_category")
    assert result["fee_amount"] == "0.00"
    assert result["final_total"] == "2000.00"


@pytest.mark.parametrize("category", ["Service", "SERVICE", "service ", " consulting"])
def test_category_matching_is_exact_not_case_or_label_inferred(category):
    result = _evaluate(
        lines=[{
            "item_id": "synthetic-exact-category",
            "label": "service",
            "category": category,
            "currency": "CAD",
        }],
        total="1500.00",
    )
    assert result["eligible"] is False
    assert result["fee_amount"] == "0.00"
    assert result["final_total"] == "1500.00"
    assert result["reason"].startswith("disallowed_category")


@pytest.mark.parametrize(
    "line",
    [
        {"item_id": "synthetic-no-category", "label": "service", "currency": "CAD"},
        {"item_id": "synthetic-null-category", "label": "machinery", "category": None, "currency": "CAD"},
        {"item_id": "synthetic-empty-category", "label": "service", "category": "", "currency": "CAD"},
        {"item_id": "synthetic-blank-category", "label": "service", "category": "   ", "currency": "CAD"},
        {"item_id": "synthetic-numeric-category", "label": "service", "category": 7, "currency": "CAD"},
    ],
)
def test_unknown_or_missing_category_needs_clarification_not_label_inference(line):
    result = _evaluate(lines=[line, *_lines("machinery")], total="1500.00")
    assert result["eligible"] is False
    assert result["reason"].startswith("clarification_required")
    assert "label" in result["reason"]
    assert result["basis_total"] == "1500.00"
    assert result["fee_amount"] == "0.00"
    assert result["final_total"] == "1500.00"


def test_line_without_currency_uses_quote_currency():
    result = evaluate_payment_terms(
        _policy(),
        "credit_card",
        [{"item_id": "synthetic-no-currency", "category": "service"}],
        "1500.00",
        "CAD",
        2,
        ROUND_HALF_UP,
    )
    assert result["eligible"] is True
    assert result["fee_amount"] == "36.00"


def test_zero_fee_rate_is_eligible_with_zero_fee():
    result = _evaluate(policy=_policy(fee_rate="0"), total="1500.00")
    assert result["eligible"] is True
    assert result["reason"] == "zero_fee_rate"
    assert result["fee_amount"] == "0.00"
    assert result["final_total"] == "1500.00"
    assert result["fee_rate"] == "0"


def test_fee_that_rounds_to_zero_keeps_eligible_and_zero_fee():
    policy = _policy(
        allowed_categories=["parts"],
        max_total="100.00",
        fee_above="0.00",
        fee_rate="0.0001",
    )
    result = _evaluate(
        policy=policy,
        lines=_lines("parts"),
        total="1.00",
    )
    assert result["eligible"] is True
    assert result["reason"] == "fee_rounds_to_zero"
    assert result["basis_total"] == "1.00"
    assert result["fee_amount"] == "0.00"
    assert result["final_total"] == "1.00"


def test_result_is_json_safe_with_decimal_strings_and_native_scalars():
    result = _evaluate(
        policy=_policy(revision=7),
        total="1500.00",
    )
    assert set(result) == RESULT_KEYS
    decoded = json.loads(json.dumps(result))
    assert decoded == result
    for key in ("basis_total", "fee_amount", "final_total", "fee_rate",
                "max_total", "fee_above", "currency", "method",
                "policy_id", "reason"):
        assert isinstance(result[key], str)
    assert isinstance(result["eligible"], bool)
    assert isinstance(result["revision"], int)
    assert result["revision"] == 7


def test_cad_policy_refuses_non_cad_quote_and_line_currencies():
    with pytest.raises(ValueError, match="currency"):
        _evaluate(currency="USD")
    with pytest.raises(ValueError, match="currency"):
        _evaluate(lines=[
            {"item_id": "synthetic-usd-line", "category": "service",
             "currency": "USD"},
        ])
    with pytest.raises(ValueError, match="currency"):
        _evaluate(lines=[
            {"item_id": "synthetic-usd-mixed", "category": "service",
             "currency": "USD"},
            *_lines("machinery"),
        ])


@pytest.mark.parametrize("currency", [None, "", "   ", "CA", "CAD/USD", "CA$", "123", 124])
def test_ambiguous_or_invalid_currency_is_refused(currency):
    with pytest.raises(ValueError, match="currency"):
        _evaluate(currency=currency)
    with pytest.raises(ValueError, match="currency"):
        _evaluate(policy=_policy(currency=currency))


@pytest.mark.parametrize("line_currency", [None, "", "   ", "US", 124])
def test_ambiguous_or_invalid_line_currency_is_refused(line_currency):
    line = {
        "item_id": "synthetic-ambiguous-currency",
        "category": "service",
        "currency": line_currency,
    }
    with pytest.raises(ValueError, match="currency"):
        _evaluate(lines=[line])


@pytest.mark.parametrize("method", ["bank_transfer", "credit-card", "Credit_Card", "", "   ", None, 7])
def test_mismatched_or_ambiguous_method_is_refused(method):
    with pytest.raises(ValueError, match="method"):
        _evaluate(method=method)
    if not isinstance(method, str) or not method.strip():
        with pytest.raises(ValueError, match="method"):
            _evaluate(policy=_policy(method=method))


def test_policy_currency_and_method_mismatch_are_refused():
    with pytest.raises(ValueError, match="currency"):
        _evaluate(policy=_policy(currency="AUD"))
    with pytest.raises(ValueError, match="method"):
        _evaluate(policy=_policy(method="bank_transfer"))


def test_other_domain_policy_is_policy_driven_not_hardcoded():
    policy = _policy(
        id="synthetic-other-domain-policy",
        revision=4,
        method="bank_transfer",
        currency="AUD",
        allowed_categories=["freight"],
        max_total="600.00",
        fee_above="100.00",
        fee_rate="0.015",
    )
    result = evaluate_payment_terms(
        policy,
        "bank_transfer",
        [{
            "item_id": "synthetic-freight-line",
            "category": "freight",
            "currency": "AUD",
        }],
        "250.00",
        "AUD",
        2,
        ROUND_HALF_UP,
    )
    assert result["eligible"] is True
    assert result["reason"] == "fee_applied"
    assert result["basis_total"] == "250.00"
    assert result["fee_amount"] == "3.75"
    assert result["final_total"] == "253.75"
    assert result["currency"] == "AUD"
    assert result["method"] == "bank_transfer"
    assert result["policy_id"] == "synthetic-other-domain-policy"
    assert result["revision"] == 4
    assert result["fee_rate"] == "0.015"
    assert result["max_total"] == "600.00"
    assert result["fee_above"] == "100.00"


@pytest.mark.parametrize(
    "total",
    ["-0.01", "-1500", "NaN", "sNaN", "Infinity", "-Infinity",
     float("nan"), float("inf"), float("-inf"), Decimal("NaN"),
     Decimal("-Infinity"), "not-a-number", "", "  ", None, True, [], {}],
)
def test_negative_nonfinite_or_nonnumeric_total_is_refused(total):
    with pytest.raises(ValueError, match="total"):
        _evaluate(total=total)


@pytest.mark.parametrize(
    "overrides",
    [
        {"max_total": "-0.01"},
        {"max_total": "NaN"},
        {"max_total": "Infinity"},
        {"max_total": "not-a-number"},
        {"max_total": None},
        {"max_total": True},
        {"fee_above": "-0.01"},
        {"fee_above": "NaN"},
        {"fee_above": float("inf")},
        {"fee_above": "not-a-number"},
        {"fee_above": None},
        {"fee_above": "3000.01"},
        {"fee_rate": "-0.001"},
        {"fee_rate": "1.01"},
        {"fee_rate": "NaN"},
        {"fee_rate": "Infinity"},
        {"fee_rate": "not-a-number"},
        {"fee_rate": None},
        {"fee_rate": True},
    ],
)
def test_bad_thresholds_or_rate_are_refused(overrides):
    with pytest.raises(ValueError, match="policy\\."):
        _evaluate(policy=_policy(**overrides))


@pytest.mark.parametrize("field", [
    "id", "revision", "method", "currency", "allowed_categories",
    "max_total", "fee_above", "fee_rate",
])
def test_missing_policy_field_is_refused(field):
    policy = _policy()
    del policy[field]
    with pytest.raises(ValueError, match="missing"):
        _evaluate(policy=policy)


@pytest.mark.parametrize("policy", [
    None,
    [],
    "synthetic-policy",
    _policy(id=""),
    _policy(id="   "),
    _policy(id=5),
    _policy(revision=""),
    _policy(revision=None),
    _policy(revision=True),
    _policy(revision=1.5),
    _policy(allowed_categories=[]),
    _policy(allowed_categories="service"),
    _policy(allowed_categories=["service", ""]),
    _policy(allowed_categories=["service", None]),
    _policy(allowed_categories=["service", 3]),
    _policy(allowed_categories=None),
])
def test_invalid_or_incomplete_policy_data_is_refused(policy):
    with pytest.raises(ValueError):
        _evaluate(policy=policy)


@pytest.mark.parametrize("scale", [-1, 1.0, "2", True, None, 29])
def test_invalid_scale_is_refused(scale):
    with pytest.raises(ValueError, match="scale"):
        _evaluate(scale=scale)


@pytest.mark.parametrize("rounding", [
    None, "", "half_up", "ROUND_BOGUS", 2, True,
])
def test_invalid_rounding_constant_is_refused(rounding):
    with pytest.raises(ValueError, match="rounding"):
        _evaluate(rounding=rounding)


@pytest.mark.parametrize(
    "lines",
    [
        None,
        [],
        "service",
        [{"item_id": "synthetic-not-mapping", "category": "service"}.values()],
        [{"item_id": "synthetic-negative-amount", "category": "service",
          "amount": "-0.01"}],
        [{"item_id": "synthetic-nan-price", "category": "service",
          "unit_price": "NaN"}],
        [{"item_id": "synthetic-inf-quantity", "category": "service",
          "quantity": "Infinity"}],
        [{"item_id": "synthetic-negative-quantity", "category": "service",
          "quantity": "-2"}],
        [{"item_id": "synthetic-negative-total", "category": "service",
          "line_total": "-5.00"}],
        [{"item_id": "synthetic-null-pack", "category": "service",
          "pack_size": None}],
    ],
)
def test_invalid_or_negative_line_inputs_are_refused(lines):
    with pytest.raises(ValueError):
        _evaluate(lines=lines)


# ---------------------------------------------------------------------------
# Planner pass-through tests (run where the core package is available).
# ---------------------------------------------------------------------------

SUPPORTED_FEES = [{
    "name": "processing",
    "rate": "0.025",
    "amount": "0.25",
    "basis": "post_tax",
    "taxable": False,
}]


def _planner_line_items():
    return [{
        "item_id": "synthetic-line-1",
        "quantity": "2",
        "unit": "unit",
        "pack_size": "1",
        "unit_price": "50.00",
        "price_basis": "rate",
        "currency": "CAD",
        "category": "service",
    }]


def _planner_calculation(**extra):
    return {
        "line_items": _planner_line_items(),
        "currency": "CAD",
        "freight": "0",
        "tax": {"basis": "none"},
        "rounding": "half_up",
        "scale": 2,
        **extra,
    }


def _plan(tmp_path, calculation):
    scope = tmp_path / "synthetic-scope.txt"
    scope.write_text("Synthetic scope for planner payment pass-through tests.\n")
    return plan_assignment(
        objective="Prepare a synthetic proposal",
        sources=[{
            "kind": "document",
            "representation": "file",
            "resource_id": "synthetic-scope",
            "internal_fixture": True,
            "path": str(scope),
            "access_scope": {
                "user_id": "user-1",
                "workspace_id": "ws_synthetic",
                "tenant_id": "tenant_synthetic",
            },
        }],
        deliverables=[{
            "kind": "document",
            "path": str(tmp_path / "synthetic-proposal.docx"),
            "title": "Synthetic proposal",
        }],
        calculation=calculation,
        authorized_actions=["retrieve", "calculate", "present"],
        employee_id="user-1",
        workspace_id="ws_synthetic",
        tenant_id="tenant_synthetic",
        provenance={"profile": "synthetic"},
    )


def _calculation_inputs(plan):
    step = next(
        item for item in plan["steps"] if item["step_id"] == "calculate")
    return step["inputs"]


def test_planner_passes_payment_method_without_fees(tmp_path):
    plan = _plan(
        tmp_path,
        _planner_calculation(payment_method="credit_card"),
    )
    inputs = _calculation_inputs(plan)
    assert inputs["payment_method"] == "credit_card"
    assert "fees" not in inputs


def test_planner_passes_payment_method_beside_fees(tmp_path):
    fees = [dict(SUPPORTED_FEES[0])]
    plan = _plan(
        tmp_path,
        _planner_calculation(payment_method="credit_card", fees=fees),
    )
    inputs = _calculation_inputs(plan)
    assert inputs["payment_method"] == "credit_card"
    assert inputs["fees"] == fees


def test_planner_omits_payment_method_when_not_explicit(tmp_path):
    plan = _plan(tmp_path, _planner_calculation())
    inputs = _calculation_inputs(plan)
    assert "payment_method" not in inputs


def test_planner_does_not_take_policy_from_calculation(tmp_path):
    synthetic_policy = {
        "id": "synthetic-calculation-policy",
        "revision": "rev-9",
        "method": "credit_card",
        "currency": "CAD",
        "allowed_categories": ["service"],
        "max_total": "3000.00",
        "fee_above": "1000.00",
        "fee_rate": "0.024",
    }
    plan = _plan(
        tmp_path,
        _planner_calculation(
            payment_method="credit_card",
            policy=synthetic_policy,
            payment_policy=synthetic_policy,
            payment_terms=synthetic_policy,
        ),
    )
    inputs = _calculation_inputs(plan)
    assert inputs["payment_method"] == "credit_card"
    assert "policy" not in inputs
    assert "payment_policy" not in inputs
    assert "payment_terms" not in inputs


@pytest.mark.parametrize(
    "calculation",
    [
        pytest.param(
            {"expression": "1 + 1", "payment_method": "credit_card"},
            id="expression",
        ),
        pytest.param(
            {
                "aggregate": {"operation": "sum", "value_column": "amount"},
                "payment_method": "credit_card",
            },
            id="aggregate",
        ),
        pytest.param(
            {"payment_method": "credit_card"},
            id="no-calculation-body",
        ),
    ],
)
def test_planner_rejects_payment_method_on_non_line_item_calculation(
        tmp_path, calculation):
    with pytest.raises(
            AssignmentPlanError, match="payment_method.*line-item"):
        _plan(tmp_path, calculation)
