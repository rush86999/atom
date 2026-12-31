"""Document tests for verified quote tax basis and freight statements."""

from decimal import ROUND_HALF_UP, Decimal

import pytest

from core.assignment_executor import (
    NeedsContext,
    _compose_evidence_content,
    _compose_paired_reply_quote_content,
    _document_quote_receipt_summaries,
    _verified_quote_tax_basis_line,
)
from core.assignment_quote import calculate_line_items
from core.quote_payment_terms import evaluate_payment_terms


TAX_BASIS = "Tax calculated at 13% on 980.00 CAD."
FREIGHT_EXCLUSION = "Freight excluded from tax calculation."
FREIGHT_TAX_BASIS = (
    "Tax calculated at 13% on 980.00 CAD "
    "plus 2.60 CAD tax on 20.00 CAD freight."
)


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


def _structured_result(freight_taxable=True, freight="20.00"):
    result = _quote_result(freight=freight)
    receipt = result["calculation_receipt"]
    tax = receipt["tax"]
    freight_amount = Decimal(freight)
    freight_tax_amount = (
        (freight_amount * Decimal("0.13")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
        if freight_taxable else Decimal("0.00")
    )
    tax_amount = (Decimal("127.40") + freight_tax_amount).quantize(
        Decimal("0.01"))
    total = (Decimal("980.00") + freight_amount + tax_amount).quantize(
        Decimal("0.01"))
    freight_tax = f"{freight_tax_amount:.2f}"
    tax_amount_text = f"{tax_amount:.2f}"
    total_text = f"{total:.2f}"
    line = {
        "item_id": "Widget",
        "basis": "rate",
        "amount": "127.40",
        "currency": "CAD",
        "source": "document",
        "rate": "0.13",
        "inclusive": False,
        "taxable_amount": "980.00",
    }
    tax.clear()
    tax.update({
        "basis": "rate",
        "rate": "0.13",
        "amount": tax_amount_text,
        "line_tax": "127.40",
        "fee_tax": "0.00",
        "freight_taxable": freight_taxable,
        "freight_tax": freight_tax,
        "lines": [dict(line)],
    })
    receipt["taxes"] = [dict(line)]
    if freight_taxable and freight_tax_amount != 0:
        receipt["taxes"].append({
            "item_id": "freight",
            "basis": "rate",
            "rate": "0.13",
            "amount": freight_tax,
            "currency": "CAD",
            "source": "freight",
            "taxable_amount": f"{freight_amount:.2f}",
        })
    receipt["total"] = total_text
    result["value"] = total_text
    result["values"][0]["value"] = total_text
    result["evidence"][0]["total"] = total_text
    result["expression"] = (
        f"Subtotal 980.00 + freight {freight_amount:.2f} "
        f"+ tax {tax_amount_text}")
    result["summary"] = f"quote total {total_text} CAD (1 lines)"
    return result


def _split_cent_line_items():
    return [{
        "item_id": "Widget",
        "description": "Widget",
        "quantity": "1",
        "unit": "each",
        "pack_size": "1",
        "unit_price": "0.04",
        "price_basis": "list",
        "currency": "CAD",
        "category": "parts",
    } for _ in range(2)]


def _split_cent_result(freight_taxable=True, amounts=("0.01", "0.00")):
    result = _quote_result(
        line_items=_split_cent_line_items(), freight="20.00")
    receipt = result["calculation_receipt"]
    rows = result["rows"]
    tax = receipt["tax"]
    freight_amount = Decimal("20.00")
    freight_tax_amount = (
        (freight_amount * Decimal("0.13")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
        if freight_taxable else Decimal("0.00")
    )
    line_tax_amount = Decimal("0.01")
    tax_amount = (line_tax_amount + freight_tax_amount).quantize(
        Decimal("0.01"))
    total = (Decimal("0.08") + freight_amount + tax_amount).quantize(
        Decimal("0.01"))
    freight_tax = f"{freight_tax_amount:.2f}"
    tax_amount_text = f"{tax_amount:.2f}"
    total_text = f"{total:.2f}"
    lines = []
    for index, amount in enumerate(amounts):
        rows[index]["tax"] = amount
        lines.append({
            "item_id": rows[index]["item_id"],
            "basis": "rate",
            "amount": amount,
            "currency": "CAD",
            "source": "document",
            "rate": "0.13",
            "inclusive": False,
            "taxable_amount": rows[index]["net"],
        })
    receipt["subtotal"] = "0.08"
    receipt["freight"] = "20.00"
    tax.clear()
    tax.update({
        "basis": "rate",
        "rate": "0.13",
        "amount": tax_amount_text,
        "line_tax": "0.01",
        "fee_tax": "0.00",
        "freight_taxable": freight_taxable,
        "freight_tax": freight_tax,
        "lines": [dict(line) for line in lines],
    })
    receipt["taxes"] = [dict(line) for line in lines]
    if freight_taxable and freight_tax_amount != 0:
        receipt["taxes"].append({
            "item_id": "freight",
            "basis": "rate",
            "rate": "0.13",
            "amount": freight_tax,
            "currency": "CAD",
            "source": "freight",
            "taxable_amount": "20.00",
        })
    receipt["total"] = total_text
    result["value"] = total_text
    result["values"][0]["value"] = total_text
    result["evidence"][0]["total"] = total_text
    result["expression"] = (
        f"Subtotal 0.08 + freight 20.00 + tax {tax_amount_text}")
    result["summary"] = f"quote total {total_text} CAD (2 lines)"
    return result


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


@pytest.mark.parametrize("document", ["ordinary", "paired"])
@pytest.mark.parametrize("freight_taxable", [True, False])
def test_explicit_document_freight_tax_flag_controls_basis(
    freight_taxable, document,
):
    result = _structured_result(freight_taxable)

    content = (
        _ordinary_document(result)
        if document == "ordinary" else _paired_document(result)
    )

    expected = (
        FREIGHT_TAX_BASIS if freight_taxable
        else f"{TAX_BASIS} {FREIGHT_EXCLUSION}"
    )
    total = "1130.00" if freight_taxable else "1127.40"
    assert _verified_quote_tax_basis_line(result) == expected
    assert "| Subtotal | 980.00 CAD |" in content
    assert "| Freight | 20.00 CAD |" in content
    assert f"| Total | {total} CAD |" in content
    assert expected in content
    if freight_taxable:
        assert FREIGHT_EXCLUSION not in content
    else:
        assert FREIGHT_TAX_BASIS not in content
    if document == "ordinary":
        summaries = _document_quote_receipt_summaries(
            {}, {"previous_results": {"calculate": result}})
        assert len(summaries) == 1
        assert expected in summaries[0]


@pytest.mark.parametrize("document", ["ordinary", "paired"])
@pytest.mark.parametrize("freight_taxable", [True, False])
def test_repeated_item_id_split_cent_allocation_is_valid(
    document, freight_taxable,
):
    result = _split_cent_result(freight_taxable)
    expected = "Tax calculated at 13% on 0.08 CAD"
    expected += (
        " plus 2.60 CAD tax on 20.00 CAD freight."
        if freight_taxable else f". {FREIGHT_EXCLUSION}"
    )

    content = (
        _ordinary_document(result)
        if document == "ordinary" else _paired_document(result)
    )

    assert _verified_quote_tax_basis_line(result) == expected
    assert expected in content


@pytest.mark.parametrize("document", ["ordinary", "paired"])
@pytest.mark.parametrize("freight_taxable", [True, False])
@pytest.mark.parametrize(
    "amounts",
    [("0.00", "0.01"), ("0.01", "0.01"), ("0.00", "0.00")],
    ids=["reordered", "over_split", "under_split"],
)
def test_altered_split_cent_allocation_omits_basis(
    document, freight_taxable, amounts,
):
    result = _split_cent_result(freight_taxable, amounts)

    content = (
        _ordinary_document(result)
        if document == "ordinary" else _paired_document(result)
    )

    assert "| Total |" in content
    assert "Tax calculated at" not in content
    assert FREIGHT_EXCLUSION not in content
    assert _verified_quote_tax_basis_line(result) is None


def _wrong_freight_flag(result):
    tax = result["calculation_receipt"]["tax"]
    tax["freight_taxable"] = not tax["freight_taxable"]


def _wrong_freight_tax_amount(result):
    result["calculation_receipt"]["tax"]["freight_tax"] = "2.70"


def _nonzero_fee_tax(result):
    result["calculation_receipt"]["tax"]["fee_tax"] = "1.00"


def _wrong_line_tax_sum(result):
    result["calculation_receipt"]["tax"]["line_tax"] = "126.40"


def _wrong_tax_total(result):
    result["calculation_receipt"]["tax"]["amount"] = "129.00"


def _wrong_line_basis(result):
    result["calculation_receipt"]["tax"]["lines"][0]["basis"] = "amount"


def _wrong_line_source(result):
    result["calculation_receipt"]["tax"]["lines"][0]["source"] = "line"


def _wrong_line_currency(result):
    result["calculation_receipt"]["tax"]["lines"][0]["currency"] = "USD"


def _wrong_line_inclusive(result):
    result["calculation_receipt"]["tax"]["lines"][0]["inclusive"] = True


def _wrong_line_rate(result):
    result["calculation_receipt"]["tax"]["lines"][0]["rate"] = "0.12"


def _wrong_line_taxable(result):
    result["calculation_receipt"]["tax"]["lines"][0]["taxable_amount"] = (
        "970.00")


def _wrong_row_tax(result):
    result["rows"][0]["tax"] = "126.40"


def _wrong_freight_record_source(result):
    result["calculation_receipt"]["taxes"][1]["source"] = "document"


def _wrong_freight_record_currency(result):
    result["calculation_receipt"]["taxes"][1]["currency"] = "USD"


def _wrong_freight_record_amount(result):
    result["calculation_receipt"]["taxes"][1]["amount"] = "2.70"


def _wrong_freight_record_taxable(result):
    result["calculation_receipt"]["taxes"][1]["taxable_amount"] = "10.00"


def _missing_freight_record(result):
    result["calculation_receipt"]["taxes"].pop()


def _wrong_record_line_source(result):
    result["calculation_receipt"]["taxes"][0]["source"] = "line"


@pytest.mark.parametrize(
    "mutate",
    [
        _wrong_freight_flag,
        _wrong_freight_tax_amount,
        _nonzero_fee_tax,
        _wrong_line_tax_sum,
        _wrong_line_basis,
        _wrong_line_source,
        _wrong_line_currency,
        _wrong_line_inclusive,
        _wrong_line_rate,
        _wrong_line_taxable,
        _wrong_row_tax,
        _wrong_freight_record_source,
        _wrong_freight_record_currency,
        _wrong_freight_record_amount,
        _wrong_freight_record_taxable,
        _missing_freight_record,
        _wrong_record_line_source,
    ],
    ids=[
        "freight_flag",
        "freight_tax",
        "fee_tax",
        "line_tax_sum",
        "line_basis",
        "line_source",
        "line_currency",
        "line_inclusive",
        "line_rate",
        "line_taxable",
        "row_tax",
        "freight_record_source",
        "freight_record_currency",
        "freight_record_amount",
        "freight_record_taxable",
        "missing_freight_record",
        "record_line_source",
    ],
)
def test_tampered_explicit_freight_receipts_omit_basis(mutate):
    result = _structured_result(True)
    mutate(result)

    for content in (_ordinary_document(result), _paired_document(result)):
        assert "| Total |" in content
        assert "Tax calculated at" not in content
        assert FREIGHT_EXCLUSION not in content
    assert _verified_quote_tax_basis_line(result) is None


def test_tax_total_tamper_refuses_paired_document_and_omits_ordinary_basis():
    result = _structured_result(True)
    _wrong_tax_total(result)

    assert _verified_quote_tax_basis_line(result) is None
    ordinary = _ordinary_document(result)
    assert "| Total |" not in ordinary
    assert "| Widget |" in ordinary
    assert "Tax calculated at" not in ordinary
    assert FREIGHT_EXCLUSION not in ordinary
    with pytest.raises(NeedsContext):
        _paired_document(result)


def test_tiny_taxable_freight_with_zero_rounded_tax_omits_freight_detail():
    result = _structured_result(True, freight="0.01")

    expected = (
        "Tax calculated at 13% on 980.00 CAD "
        "plus 0.00 CAD tax on 0.01 CAD freight."
    )
    assert _verified_quote_tax_basis_line(result) == expected
    assert expected in _ordinary_document(result)
    assert expected in _paired_document(result)


def test_legacy_null_taxes_on_ordinary_receipt_omit_basis():
    result = _quote_result()
    result["calculation_receipt"]["taxes"] = None

    content = _ordinary_document(result)

    assert "| Total |" in content
    assert "Tax calculated at" not in content
    assert FREIGHT_EXCLUSION not in content
    assert _verified_quote_tax_basis_line(result) is None


def _false_claims_freight_tax(result):
    result["calculation_receipt"]["tax"]["freight_tax"] = "2.60"


def _false_with_freight_record(result):
    result["calculation_receipt"]["taxes"].append({
        "item_id": "freight",
        "basis": "rate",
        "rate": "0.13",
        "amount": "0.00",
        "currency": "CAD",
        "source": "freight",
        "taxable_amount": "0.00",
    })


@pytest.mark.parametrize(
    "mutate",
    [_wrong_freight_flag, _false_claims_freight_tax, _false_with_freight_record],
    ids=["freight_flag", "freight_tax", "freight_record"],
)
def test_tampered_excluded_freight_receipts_omit_basis(mutate):
    result = _structured_result(False)
    mutate(result)

    for content in (_ordinary_document(result), _paired_document(result)):
        assert "| Total |" in content
        assert "Tax calculated at" not in content
        assert FREIGHT_EXCLUSION not in content
    assert _verified_quote_tax_basis_line(result) is None
