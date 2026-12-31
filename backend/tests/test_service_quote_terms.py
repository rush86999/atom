import asyncio
from decimal import Decimal

import pytest

from core.assignment_executor import NeedsContext
from core.assignment_quote import (
    QuoteInputError,
    _quote_calculate,
    calculate_line_items,
)

RATE = {"basis": "rate", "rate": "0.13"}
EXEMPT = {"basis": "exempt"}


def row(
    code="LAB",
    qty="2.5",
    unit="hour",
    price="120",
    **extra,
):
    line = {
        "item_id": code,
        "quantity": qty,
        "unit": unit,
        "unit_price": price,
        "pack_size": "1",
        "price_basis": "rate",
        "currency": "CAD",
    }
    line.update(extra)
    return line


def quote(lines, tax, *, fees=None, freight="0", extra=None):
    inputs = {
        "line_items": lines,
        "currency": "CAD",
        "freight": freight,
        "tax": tax,
    }
    if fees is not None:
        inputs["fees"] = fees
    if extra:
        inputs.update(extra)
    return asyncio.run(_quote_calculate(inputs, {}))


def assert_receipt_arithmetic(result):
    receipt = result["calculation_receipt"]
    assert sum(Decimal(item["net"]) for item in result["rows"]) == Decimal(
        receipt["subtotal"])
    assert Decimal(receipt["subtotal"]) + Decimal(
        receipt["freight"]) + Decimal(receipt["tax"]["amount"]) == Decimal(
            receipt["total"])
    assert result["value"] == receipt["total"]


@pytest.mark.parametrize(
    "lines,tax,fees,expected",
    [
        ([row()], RATE, None, "339.00"),
        ([row("CALL", "1", "visit", "40")], EXEMPT, None, "40.00"),
        (
            [row(), row("PART", "2", "each", "50"),
             row("CALL", "1", "visit", "40")],
            RATE,
            None,
            "497.20",
        ),
        (
            [row(tax=EXEMPT), row("PART", "2", "each", "50")],
            RATE,
            None,
            "413.00",
        ),
        ([row()], dict(RATE, inclusive=True), None, "300.00"),
        (
            [row()],
            RATE,
            [{
                "name": "card",
                "rate": "0.03",
                "amount": "0.30",
                "basis": "post_tax",
                "taxable": False,
            }],
            "349.47",
        ),
        (
            [row()],
            RATE,
            [{"name": "service", "amount": "50", "taxable": True}],
            "395.50",
        ),
        (
            [row()],
            RATE,
            [{"name": "service", "amount": "50", "included": True}],
            "339.00",
        ),
    ],
)
def test_service_pricing_tax_and_fee_totals(lines, tax, fees, expected):
    result = quote(lines, tax, fees=fees)
    assert result["value"] == expected
    assert_receipt_arithmetic(result)
    for item in result["rows"]:
        assert "net" in item and "tax" in item


def test_fee_rows_are_rendered_and_detailed():
    result = quote(
        [row()],
        RATE,
        fees=[
            {
                "name": "card",
                "rate": "0.03",
                "amount": "0.30",
                "basis": "post_tax",
                "taxable": False,
            },
            {"name": "service", "amount": "50", "taxable": True},
        ],
        freight="10",
    )
    assert result["value"] == "417.97"
    assert_receipt_arithmetic(result)
    rows = result["rows"]
    fee_rows = [item for item in rows if item.get("kind") == "fee"]
    assert [item["fee_name"] for item in fee_rows] == ["card", "service"]
    normal_fields = {
        "item_id", "description", "quantity", "unit", "pack_size",
        "unit_price", "price_basis", "currency", "gross", "discount_rate",
        "discount_amount", "net", "discount_rule", "source_ref", "evidence",
    }
    for item in fee_rows:
        assert normal_fields <= set(item)
        assert item["item_id"].startswith("fee:")
        assert item["price_basis"] == "fee"
    details = result["calculation_receipt"]["fees"]
    by_name = {item["name"]: item for item in details}
    assert by_name["card"]["basis"] == "post_tax"
    assert by_name["card"]["base"] == "405.50"
    assert by_name["card"]["amount"] == "12.47"
    assert by_name["card"]["flat_amount"] == "0.30"
    assert by_name["service"]["taxable"] is True
    assert by_name["service"]["tax"] == "6.50"
    assert result["calculation_receipt"]["tax"]["fee_tax"] == "6.50"
    assert result["calculation_receipt"]["taxes"]


def test_included_fee_is_disclosed_without_charge():
    result = quote(
        [row()],
        RATE,
        fees=[{"name": "service", "amount": "50", "included": True}],
    )
    assert result["value"] == "339.00"
    assert_receipt_arithmetic(result)
    assert len(result["rows"]) == 1
    fee = result["calculation_receipt"]["fees"][0]
    assert fee["name"] == "service"
    assert fee["included"] is True
    assert fee["charge"] == "0.00"
    assert fee["amount"] == "0.00"


def test_per_line_tax_overrides_and_inclusive_extraction():
    exempt_line = row(tax=EXEMPT)
    inclusive_line = row(
        "INCL",
        "1",
        "hour",
        "100",
        tax={"basis": "rate", "rate": "0.13", "inclusive": True},
    )
    part = row("PART", "2", "each", "50")
    result = quote([exempt_line, inclusive_line, part], RATE)
    assert result["value"] == "513.00"
    assert_receipt_arithmetic(result)
    rows = {item["item_id"]: item for item in result["rows"]}
    assert rows["LAB"]["tax"] == "0.00"
    assert rows["INCL"]["net"] == "88.50"
    assert rows["INCL"]["tax"] == "11.50"
    assert rows["PART"]["net"] == "100.00"
    assert rows["PART"]["tax"] == "13.00"
    receipt = result["calculation_receipt"]
    lines = {item["item_id"]: item for item in receipt["tax"]["lines"]}
    assert lines["LAB"]["basis"] == "exempt"
    assert lines["INCL"]["inclusive"] is True
    assert lines["INCL"]["amount"] == "11.50"
    assert receipt["tax"]["inclusive"] is True


def test_service_pack_size_and_rate_unit_rules():
    hourly = row(pack_size=None)
    visit = row("CALL", "1", "visit", "40", pack_size=None)
    explicit = row(
        "SVC", "1", "each", "100", pack_size=None, kind="service")
    assert quote([hourly], RATE)["value"] == "339.00"
    assert quote([visit], EXEMPT)["value"] == "40.00"
    assert quote([explicit], RATE)["value"] == "113.00"
    assert quote([row(rate_unit="hour")], RATE)["value"] == "339.00"

    with pytest.raises(NeedsContext):
        quote([row(unit="each", pack_size=None)], RATE)
    with pytest.raises((NeedsContext, QuoteInputError)):
        quote([row(rate_unit="day")], RATE)


@pytest.mark.parametrize(
    "fees",
    [
        [{"name": "card", "taxable": False}],
        [{"name": "card", "amount": "5"}],
        [{"name": "card", "amount": "5", "taxable": True,
          "basis": "post_tax"}],
        [{"name": "card", "amount": "-5", "taxable": False}],
        [{"name": "card", "amount": "NaN", "taxable": False}],
        [{"name": "card", "amount": "5", "taxable": False,
          "currency": "USD"}],
        [{"name": "card", "amount": "5", "taxable": False},
         {"name": "CARD", "amount": "2", "taxable": False}],
        [{"name": "card", "amount": "5", "taxable": False,
          "unsupported": True}],
        [{"name": "card", "rate": "1.5", "taxable": False}],
        [{"name": "card", "amount": "5", "included": True,
          "taxable": True}],
    ],
)
def test_invalid_fees_are_rejected(fees):
    with pytest.raises((QuoteInputError, NeedsContext)):
        quote([row()], RATE, fees=fees)


def test_fixed_tax_allocation_over_identical_lines_stays_non_negative():
    result = quote(
        [row(str(index), "1", "hour", "1") for index in range(4)],
        {"basis": "amount", "amount": "0.02"},
    )
    taxes = [Decimal(item["tax"]) for item in result["rows"]]
    assert min(taxes) >= 0
    assert sum(taxes) == Decimal("0.02")
    assert sum(taxes) == Decimal(
        result["calculation_receipt"]["tax"]["amount"])
    assert_receipt_arithmetic(result)


def test_rate_tax_allocation_matches_receipt_total():
    result = quote(
        [row(str(index), "1", "hour", "0.04") for index in range(2)],
        RATE,
    )
    taxes = [Decimal(item["tax"]) for item in result["rows"]]
    assert min(taxes) >= 0
    assert sum(taxes) == Decimal("0.01")
    assert sum(taxes) == Decimal(
        result["calculation_receipt"]["tax"]["amount"])
    assert result["calculation_receipt"]["tax"]["amount"] == "0.01"
    assert result["value"] == "0.09"
    assert_receipt_arithmetic(result)


def test_percentage_fee_without_basis_requires_context():
    with pytest.raises(NeedsContext):
        quote(
            [row()],
            RATE,
            fees=[{"name": "extra", "rate": "0.02", "taxable": False}],
            freight="20",
        )


def test_contradictory_tax_is_rejected():
    with pytest.raises((QuoteInputError, NeedsContext)):
        quote([row()], dict(RATE, amount="25"))
    with pytest.raises(QuoteInputError):
        calculate_line_items(
            line_items=[row()],
            currency="CAD",
            freight="0",
            tax={"basis": "amount", "amount": "25", "rate": "0.13"},
        )


def test_extensions_refused_with_margin_or_term_receipt():
    fee = [{"name": "service", "amount": "5", "taxable": False}]
    with pytest.raises(NeedsContext):
        calculate_line_items(
            line_items=[row()],
            currency="CAD",
            freight="0",
            tax=RATE,
            fees=fee,
            gross_margin=Decimal("0.05"),
        )
    with pytest.raises(NeedsContext):
        calculate_line_items(
            line_items=[row(tax=EXEMPT)],
            currency="CAD",
            freight="0",
            tax=RATE,
            gross_margin=Decimal("0.05"),
        )
    with pytest.raises(NeedsContext):
        quote(
            [row()],
            dict(RATE, inclusive=True),
            extra={"term_receipt": {"stub": True}},
        )
    with pytest.raises(NeedsContext):
        quote(
            [row()],
            RATE,
            fees=fee,
            extra={"term_receipt": {"stub": True}},
        )


def test_existing_freight_discount_and_evidence_paths_are_preserved():
    line = row(
        discount_rate="0.10",
        discount_authority="manager",
        source_ref={"resource_id": "price-list", "source_version": "v1"},
        evidence=[{"resource_id": "quote-sheet", "source_version": "v2"}],
    )
    result = quote(
        [line],
        RATE,
        freight="10",
        extra={
            "source_evidence": [
                {"resource_id": "terms", "source_version": "v3"}],
        },
    )
    assert result["value"] == "315.10"
    assert_receipt_arithmetic(result)
    receipt = result["calculation_receipt"]
    assert receipt["subtotal"] == "270.00"
    assert receipt["freight"] == "10.00"
    assert receipt["tax"] == {
        "basis": "rate",
        "rate": "0.13",
        "amount": "35.10",
    }
    assert "fees" not in receipt
    item = result["rows"][0]
    assert item["source_ref"]["resource_id"] == "price-list"
    assert item["evidence"][0]["resource_id"] == "quote-sheet"
    assert receipt["line_evidence"][0]["item_id"] == "LAB"
    assert receipt["source_evidence"][0]["resource_id"] == "terms"


def service_and_part_lines():
    return [row(), row("PART", "1", "each", "175")]


def test_document_freight_taxable_adds_freight_tax_separately():
    result = quote(
        service_and_part_lines(),
        dict(RATE, freight_taxable=True),
        freight="25",
    )
    assert result["value"] == "565.00"
    assert_receipt_arithmetic(result)
    receipt = result["calculation_receipt"]
    assert receipt["subtotal"] == "475.00"
    assert receipt["freight"] == "25.00"
    tax = receipt["tax"]
    assert tax["basis"] == "rate"
    assert tax["rate"] == "0.13"
    assert tax["amount"] == "65.00"
    assert tax["line_tax"] == "61.75"
    assert tax["fee_tax"] == "0.00"
    assert tax["freight_tax"] == "3.25"
    assert tax["freight_taxable"] is True
    line_taxes = {item["item_id"]: item for item in tax["lines"]}
    assert line_taxes["LAB"]["amount"] == "39.00"
    assert line_taxes["PART"]["amount"] == "22.75"
    freight_taxes = [
        item for item in receipt["taxes"] if item["item_id"] == "freight"]
    assert freight_taxes == [{
        "item_id": "freight",
        "basis": "rate",
        "rate": "0.13",
        "amount": "3.25",
        "currency": "CAD",
        "source": "freight",
        "taxable_amount": "25.00",
    }]


def test_freight_taxable_omitted_and_false_exclude_freight():
    omitted = quote(service_and_part_lines(), RATE, freight="25")
    assert omitted["value"] == "561.75"
    assert_receipt_arithmetic(omitted)
    omitted_receipt = omitted["calculation_receipt"]
    assert omitted_receipt["tax"] == {
        "basis": "rate",
        "rate": "0.13",
        "amount": "61.75",
    }
    assert "taxes" not in omitted_receipt

    excluded = quote(
        service_and_part_lines(),
        dict(RATE, freight_taxable=False),
        freight="25",
    )
    assert excluded["value"] == "561.75"
    assert_receipt_arithmetic(excluded)
    excluded_receipt = excluded["calculation_receipt"]
    tax = excluded_receipt["tax"]
    assert tax["amount"] == "61.75"
    assert tax["line_tax"] == "61.75"
    assert tax["fee_tax"] == "0.00"
    assert tax["freight_tax"] == "0.00"
    assert tax["freight_taxable"] is False
    assert all(
        item["item_id"] != "freight"
        for item in excluded_receipt["taxes"])


def test_freight_taxable_zero_freight_creates_no_freight_charge():
    result = quote(
        [row()],
        dict(RATE, freight_taxable=True),
        freight="0",
    )
    assert result["value"] == "339.00"
    assert_receipt_arithmetic(result)
    receipt = result["calculation_receipt"]
    tax = receipt["tax"]
    assert tax["amount"] == "39.00"
    assert tax["line_tax"] == "39.00"
    assert tax["freight_tax"] == "0.00"
    assert tax["freight_taxable"] is True
    assert all(item["item_id"] != "freight" for item in receipt["taxes"])


@pytest.mark.parametrize(
    "freight,rounded_freight,freight_tax,total",
    [
        ("0.03", "0.03", "0.00", "113.03"),
        ("0.038", "0.04", "0.01", "113.05"),
        ("0.04", "0.04", "0.01", "113.05"),
        ("0.05", "0.05", "0.01", "113.06"),
    ],
)
def test_freight_tax_rounds_rounded_freight_once(
        freight, rounded_freight, freight_tax, total):
    result = quote(
        [row("LAB", "1", "hour", "100")],
        dict(RATE, freight_taxable=True),
        freight=freight,
    )
    assert result["value"] == total
    assert_receipt_arithmetic(result)
    receipt = result["calculation_receipt"]
    assert receipt["tax"]["freight_tax"] == freight_tax
    assert Decimal(receipt["tax"]["line_tax"]) + Decimal(
        receipt["tax"]["fee_tax"]) + Decimal(
            receipt["tax"]["freight_tax"]) == Decimal(
                receipt["tax"]["amount"])
    freight_taxes = [
        item for item in receipt["taxes"] if item["item_id"] == "freight"]
    if freight_tax == "0.00":
        assert freight_taxes == []
    else:
        assert len(freight_taxes) == 1
        assert freight_taxes[0]["taxable_amount"] == rounded_freight
        assert freight_taxes[0]["amount"] == freight_tax


def test_freight_tax_is_charged_before_post_tax_fees():
    result = quote(
        service_and_part_lines(),
        dict(RATE, freight_taxable=True),
        freight="25",
        fees=[
            {"name": "service", "amount": "50", "taxable": True},
            {
                "name": "card",
                "rate": "0.03",
                "amount": "0.30",
                "basis": "post_tax",
                "taxable": False,
            },
        ],
    )
    assert result["value"] == "640.45"
    assert_receipt_arithmetic(result)
    receipt = result["calculation_receipt"]
    tax = receipt["tax"]
    assert tax["amount"] == "71.50"
    assert tax["line_tax"] == "61.75"
    assert tax["fee_tax"] == "6.50"
    assert tax["freight_tax"] == "3.25"
    fees = {item["name"]: item for item in receipt["fees"]}
    assert fees["service"]["base"] == "475.00"
    assert fees["service"]["tax"] == "6.50"
    assert fees["card"]["base"] == "621.50"
    assert fees["card"]["amount"] == "18.95"
    taxes = {(item["item_id"], item["source"]): item
             for item in receipt["taxes"]}
    assert taxes[("fee:service", "fee")]["amount"] == "6.50"
    assert taxes[("freight", "freight")]["amount"] == "3.25"


@pytest.mark.parametrize(
    "tax",
    [
        dict(RATE, freight_taxable=None),
        dict(RATE, freight_taxable="true"),
        dict(RATE, freight_taxable="false"),
        dict(RATE, freight_taxable=1),
        dict(RATE, freight_taxable=0),
        dict(RATE, freight_taxable=[]),
        dict(RATE, inclusive=True, freight_taxable=True),
        dict(RATE, freight_taxable=True, basis="amount", amount="25"),
        {"basis": "exempt", "freight_taxable": True},
        {"basis": "zero", "freight_taxable": True},
        {"basis": "none", "freight_taxable": True},
    ],
)
def test_invalid_freight_taxable_tax_is_rejected(tax):
    with pytest.raises(QuoteInputError):
        calculate_line_items(
            line_items=[row()],
            currency="CAD",
            freight="25",
            tax=tax,
        )


@pytest.mark.parametrize(
    "line",
    [
        row(tax=dict(RATE, freight_taxable=True)),
        row(tax=dict(RATE, freight_taxable=False)),
        row(freight_taxable=True),
        row(freight_taxable=False),
    ],
)
def test_line_level_freight_taxable_is_rejected(line):
    with pytest.raises(QuoteInputError):
        calculate_line_items(
            line_items=[line],
            currency="CAD",
            freight="25",
            tax=RATE,
        )
    with pytest.raises((QuoteInputError, NeedsContext)):
        quote([line], RATE, freight="25")


@pytest.mark.parametrize("freight_taxable", [True, False])
def test_freight_taxable_remains_fail_closed_for_margin_and_terms(
        freight_taxable):
    tax = dict(RATE, freight_taxable=freight_taxable)
    with pytest.raises(NeedsContext):
        calculate_line_items(
            line_items=[row()],
            currency="CAD",
            freight="25",
            tax=tax,
            gross_margin=Decimal("0.05"),
        )
    with pytest.raises(NeedsContext):
        quote(
            [row()],
            tax,
            freight="25",
            extra={"term_receipt": {"stub": True}},
        )
