"""Document tests for verified quote tax basis and freight statements."""

from decimal import ROUND_HALF_UP, Decimal

import pytest

from core.assignment_executor import (
    _compose_evidence_content,
    _compose_paired_reply_quote_content,
    _document_quote_receipt_summaries,
    _verified_quote_tax_basis_line,
)
from core.assignment_quote import calculate_line_items
from core.quote_payment_terms import evaluate_payment_terms


TAX_BASIS = "Tax calculated at 13% on 980.00 CAD."
FREIGHT_EXCLUSION = "Freight excluded from tax calculation."


def _line_items(category="parts"):
    return [{
        "item_id": "Widget",
        "description": "Widget",
        "quantity": "14",
        "unit": "each",
        "pack_size": "1",
        "unit_price": "70.00",
        "price_basis": "list",
        "currency": "CAD",
        "category": category,
    }]


def _quote_result(**overrides):
    kwargs = {
        "line_items": _line_items(),
        "currency": "CAD",
        "freight": "20.00",
        "tax": {"basis": "rate", "rate": "0.13"},
        "rounding": "half_up",
        "rounding_authority": "currency_minor_unit",
        "scale": 2,
        "discount_rules": [],
    }
    kwargs.update(overrides)
    return calculate_line_items(**kwargs)


def _ordinary_document(result):
    return _compose_evidence_content(
        "document",
        {"compose_from_results": True},
        {"previous_results": {"calculate": result}},
    )


def _paired_context(result):
    assignment = {
        "steps": [
            {
                "step_id": "calculate",
                "adapter": "quote.calculate",
                "status": "applied",
                "inputs": {},
                "result": result,
            },
            {
                "step_id": "deliverable-1",
                "adapter": "artifact.document",
                "status": "pending",
                "depends_on": ["calculate"],
                "inputs": {
                    "path": "quote.docx",
                    "content": "",
                    "compose_from_results": True,
                },
            },
            {
                "step_id": "deliverable-2",
                "adapter": "email.draft",
                "status": "pending",
                "depends_on": ["calculate", "deliverable-1"],
                "inputs": {
                    "reply_from_total": True,
                    "calculation_step": "calculate",
                    "reply_document_step": "deliverable-1",
                },
            },
        ],
    }
    return {
        "assignment": assignment,
        "step": assignment["steps"][1],
        "previous_results": {"calculate": result},
    }


def _paired_document(result):
    return _compose_paired_reply_quote_content({}, _paired_context(result))


def _attach_payment_option(result, line_items):
    policy = {
        "id": "policy-card",
        "revision": 1,
        "method": "credit_card",
        "currency": "CAD",
        "allowed_categories": ["parts"],
        "max_total": "3000",
        "fee_from": "1000",
        "fee_rate": "0.02",
    }
    receipt = result["calculation_receipt"]
    option = dict(evaluate_payment_terms(
        policy,
        "credit_card",
        line_items,
        receipt["total"],
        receipt["currency"],
        receipt["scale"],
        ROUND_HALF_UP,
    ))
    option["category_evidence"] = [
        {"category": item.get("category"), "item_id": item.get("item_id")}
        for item in line_items
    ]
    option["policy_snapshot"] = policy
    receipt["payment_option"] = option
    return result


def test_ordinary_quote_document_shows_rate_basis_and_freight_exclusion():
    result = _quote_result()

    content = _ordinary_document(result)

    assert "| Subtotal | 980.00 CAD |" in content
    assert "| Freight | 20.00 CAD |" in content
    assert "| Tax amount | 127.40 CAD |" in content
    assert "| Total | 1127.40 CAD |" in content
    assert TAX_BASIS in content
    assert FREIGHT_EXCLUSION in content
    summaries = _document_quote_receipt_summaries(
        {}, {"previous_results": {"calculate": result}})
    assert len(summaries) == 1
    assert f"{TAX_BASIS} {FREIGHT_EXCLUSION}" in summaries[0]


def test_paired_quote_document_shows_same_basis_and_payment_option():
    line_items = _line_items()
    result = _attach_payment_option(
        _quote_result(line_items=line_items), line_items)

    content = _paired_document(result)

    assert "| Subtotal | 980.00 CAD |" in content
    assert "| Freight | 20.00 CAD |" in content
    assert "| Tax amount | 127.40 CAD |" in content
    assert "| Total | 1127.40 CAD |" in content
    assert TAX_BASIS in content
    assert FREIGHT_EXCLUSION in content
    assert (
        "Optional payment method Credit card: fee 22.55 CAD, "
        "total 1149.95 CAD." in content
    )


@pytest.mark.parametrize("document", ["ordinary", "paired"])
def test_zero_freight_omits_exclusion_sentence(document):
    result = _quote_result(freight="0")

    content = (
        _ordinary_document(result)
        if document == "ordinary" else _paired_document(result)
    )

    assert TAX_BASIS in content
    assert FREIGHT_EXCLUSION not in content


def _add_gross_margin(result):
    receipt = result["calculation_receipt"]
    receipt["gross_margin"] = "0.2"
    receipt["selling_subtotal"] = "1000.00"
    receipt["landed_cost"] = "1000.00"


def _add_fees(result):
    result["calculation_receipt"]["fees"] = [{
        "name": "Handling",
        "basis": "pre_tax",
        "taxable": False,
        "charge": "10.00",
    }]


def _add_tax_overrides(result):
    result["calculation_receipt"]["taxes"] = [{
        "item_id": "Widget",
        "basis": "rate",
        "rate": "0.13",
        "amount": "127.40",
        "currency": "CAD",
        "source": "line",
        "inclusive": False,
        "taxable_amount": "980.00",
    }]


def _add_line_override_key(result):
    result["calculation_receipt"]["tax"]["lines"] = []


def _mark_tax_inclusive(result):
    result["calculation_receipt"]["tax"]["inclusive"] = True


def _malformed_rate(result):
    result["calculation_receipt"]["tax"]["rate"] = "13%"


def _unsupported_rounding(result):
    result["calculation_receipt"]["rounding"] = "half_down"


def _wrong_tax_arithmetic(result):
    receipt = result["calculation_receipt"]
    receipt["tax"]["amount"] = "128.40"
    receipt["total"] = "1128.40"
    result["value"] = "1128.40"
    result["values"][0]["value"] = "1128.40"
    result["evidence"][0]["total"] = "1128.40"


@pytest.mark.parametrize(
    "mutate",
    [
        _add_gross_margin,
        _add_fees,
        _add_tax_overrides,
        _add_line_override_key,
        _mark_tax_inclusive,
        _malformed_rate,
        _unsupported_rounding,
        _wrong_tax_arithmetic,
    ],
    ids=[
        "gross_margin",
        "fees",
        "tax_overrides",
        "line_overrides",
        "inclusive",
        "malformed_rate",
        "rounding",
        "tax_arithmetic",
    ],
)
def test_extended_or_unverified_receipts_omit_basis_from_both_documents(
    mutate,
):
    result = _quote_result()
    mutate(result)

    ordinary = _ordinary_document(result)
    paired = _paired_document(result)

    for content in (ordinary, paired):
        assert "| Total |" in content
        assert "Tax calculated at" not in content
        assert FREIGHT_EXCLUSION not in content
    assert _verified_quote_tax_basis_line(result) is None


@pytest.mark.parametrize(
    "tax",
    [
        {"basis": "amount", "amount": "100.00"},
        {"basis": "none"},
        {"basis": "exempt"},
        {"basis": "zero"},
    ],
    ids=["amount", "none", "exempt", "zero"],
)
@pytest.mark.parametrize("document", ["ordinary", "paired"])
def test_non_rate_receipts_omit_rate_basis(tax, document):
    result = _quote_result(tax=tax)

    content = (
        _ordinary_document(result)
        if document == "ordinary" else _paired_document(result)
    )

    assert "| Total |" in content
    assert "Tax calculated at" not in content
    assert FREIGHT_EXCLUSION not in content


def test_generated_gross_margin_ordinary_quote_omits_basis():
    result = _quote_result(gross_margin=Decimal("0.2"))

    content = _ordinary_document(result)

    assert "| Total |" in content
    assert "Tax calculated at" not in content
    assert FREIGHT_EXCLUSION not in content
    assert _verified_quote_tax_basis_line(result) is None
