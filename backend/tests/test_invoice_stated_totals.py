"""Invoice reconciliation behavior for stated totals and tax.

These tests exercise authoritative stated invoice totals: an unambiguous
declared total and tax must be honored, while ambiguous or contradictory
evidence must be sent back as a context request rather than guessed.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import pytest

from core.assignment_invoice import _invoice_reconcile
from core.assignment_executor import NeedsContext


def _invoice(**overrides: Any) -> Dict[str, Any]:
    invoice: Dict[str, Any] = {
        "invoice_id": "INV-100",
        "po_id": "PO-100",
        "quantity": "2",
        "unit_price": "50",
        "freight": "0",
        "currency": "CAD",
        "tax_amount": "13",
        "total": "113",
    }
    invoice.update(overrides)
    return invoice


def _invoice_without(*keys: str, **overrides: Any) -> Dict[str, Any]:
    invoice = _invoice(**overrides)
    for key in keys:
        invoice.pop(key, None)
    return invoice


def _inputs(
    invoice: Optional[Dict[str, Any]] = None,
    invoice_fields: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "invoice": _invoice() if invoice is None else invoice,
        "purchase_order": {"po_id": "PO-100", "vendor_id": "VENDOR-1"},
        "receiving": {"po_id": "PO-100", "received_quantity": "2"},
    }
    if invoice_fields is not None:
        data["invoice_fields"] = invoice_fields
    return data


async def _reconcile(inputs: Dict[str, Any]) -> Dict[str, Any]:
    return await _invoice_reconcile(inputs, {})


def _assert_total(result: Dict[str, Any], expected: str) -> None:
    assert result["status"] == "applied"
    assert result["value"] == expected
    assert result["data"]["bill"]["total"] == expected
    assert result["currency"] == "CAD"


@pytest.mark.asyncio
async def test_tax_amount_and_declared_total_are_authoritative() -> None:
    result = await _reconcile(_inputs())

    _assert_total(result, "113.00")
    assert "tax" in result["result_label"].lower()
    assert "13" in result["result_label"]


@pytest.mark.asyncio
async def test_tax_total_and_invoice_total_aliases_are_authoritative() -> None:
    invoice = _invoice_without(
        "tax_amount",
        "total",
        tax_total="13",
        invoice_total="113",
    )

    result = await _reconcile(_inputs(invoice))

    _assert_total(result, "113.00")
    assert "tax" in result["result_label"].lower()
    assert "13" in result["result_label"]


@pytest.mark.asyncio
async def test_explicit_inclusive_tax_does_not_add_tax_twice() -> None:
    invoice = _invoice(
        tax_amount="10",
        total="100",
        is_inclusive_tax=True,
    )

    result = await _reconcile(_inputs(invoice))

    _assert_total(result, "100.00")


@pytest.mark.asyncio
async def test_custom_invoice_field_mappings_for_tax_and_total() -> None:
    invoice = _invoice_without(
        "tax_amount",
        "total",
        tax="13",
        gross="113",
    )
    invoice_fields = {"tax_amount": "tax", "total": "gross"}

    result = await _reconcile(_inputs(invoice, invoice_fields))

    _assert_total(result, "113.00")


@pytest.mark.asyncio
async def test_ambiguous_bare_tax_with_total_requires_context() -> None:
    invoice = _invoice_without("tax_amount", tax="13")

    with pytest.raises(NeedsContext):
        await _reconcile(_inputs(invoice))


@pytest.mark.asyncio
async def test_mismatched_declared_total_requires_context() -> None:
    invoice = _invoice(total="120")

    with pytest.raises(NeedsContext):
        await _reconcile(_inputs(invoice))


@pytest.mark.asyncio
async def test_tax_without_declared_total_requires_context() -> None:
    invoice = _invoice_without("total")

    with pytest.raises(NeedsContext):
        await _reconcile(_inputs(invoice))


@pytest.mark.asyncio
async def test_nonzero_discount_requires_context() -> None:
    invoice = _invoice(discount="5")

    with pytest.raises(NeedsContext):
        await _reconcile(_inputs(invoice))


@pytest.mark.asyncio
async def test_invalid_stated_amounts_require_context() -> None:
    invalid_invoices = [
        _invoice(tax_amount="not-a-number"),
        _invoice(total="-1"),
        _invoice(total="113.001"),
        _invoice(tax_amount="13.001"),
        _invoice(tax="15"),
        _invoice(is_inclusive_tax="false"),
        _invoice_without("tax_amount", total="100", is_inclusive_tax=True),
        _invoice(tax_amount="101", total="100", is_inclusive_tax=True),
    ]

    for invoice in invalid_invoices:
        with pytest.raises(NeedsContext):
            await _reconcile(_inputs(invoice))


@pytest.mark.asyncio
async def test_conflicting_alias_values_require_context() -> None:
    conflicting_invoices = [
        _invoice(tax_total="14"),
        _invoice(invoice_total="114"),
    ]

    for invoice in conflicting_invoices:
        with pytest.raises(NeedsContext):
            await _reconcile(_inputs(invoice))


@pytest.mark.asyncio
async def test_nonzero_tax_rate_alone_requires_context() -> None:
    invoice = _invoice_without("tax_amount", "total", tax_rate="0.13")

    with pytest.raises(NeedsContext):
        await _reconcile(_inputs(invoice))


@pytest.mark.asyncio
async def test_legacy_invoice_without_stated_tax_or_total_is_unchanged() -> None:
    invoice = _invoice_without("tax_amount", "total")

    result = await _reconcile(_inputs(invoice))

    _assert_total(result, "100.00")


@pytest.mark.asyncio
@pytest.mark.parametrize("record", ["invoice", "purchase_order", "receiving"])
@pytest.mark.parametrize(
    ("field", "agree", "conflict"),
    [
        ("organization_id", "ORG-1", "ORG-2"),
        ("vendor_id", "VENDOR-1", "VENDOR-2"),
        ("item_id", "ITEM-1", "ITEM-2"),
        ("sku", "SKU-1", "SKU-2"),
        ("unit", "kg", "lb"),
        ("currency", "CAD", "USD"),
    ],
)
async def test_conflicting_observations_across_records_require_context(
    field: str, agree: str, conflict: str, record: str
) -> None:
    data = _inputs(_invoice(**{field: agree}))
    data["purchase_order"][field] = agree
    data["receiving"][field] = agree
    data[record][field] = conflict

    with pytest.raises(NeedsContext):
        await _reconcile(data)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("invoice_price", "po_price"),
    [("50", "50.01"), ("50.0", "51")],
)
async def test_conflicting_purchase_order_unit_price_requires_context(
    invoice_price: str, po_price: str
) -> None:
    data = _inputs(_invoice(unit_price=invoice_price))
    data["purchase_order"]["unit_price"] = po_price

    with pytest.raises(NeedsContext):
        await _reconcile(data)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("canonical", "alias", "agree", "conflict"),
    [
        ("organization_id", "org_ref", "ORG-1", "ORG-2"),
        ("vendor_id", "supplier_ref", "VENDOR-1", "VENDOR-2"),
        ("item_id", "item_ref", "ITEM-1", "ITEM-2"),
        ("sku", "sku_ref", "SKU-1", "SKU-2"),
        ("unit", "uom_ref", "kg", "lb"),
        ("currency", "ccy_ref", "CAD", "USD"),
        ("unit_price", "price_ref", "50", "51"),
    ],
)
async def test_field_mapping_does_not_hide_canonical_conflicts(
    canonical: str, alias: str, agree: str, conflict: str
) -> None:
    invoice = _invoice(**{alias: agree})
    if canonical in ("currency", "unit_price"):
        invoice = _invoice_without(canonical, **{alias: agree})
    data = _inputs(invoice, {canonical: alias})
    data["purchase_order"][canonical] = conflict

    with pytest.raises(NeedsContext):
        await _reconcile(data)


@pytest.mark.asyncio
@pytest.mark.parametrize("record", ["invoice", "purchase_order", "receiving"])
async def test_populated_line_items_require_context(record: str) -> None:
    data = _inputs()
    data[record]["line_items"] = [
        {"sku": "SKU-1", "quantity": "1", "unit_price": "50"}
    ]

    with pytest.raises(NeedsContext):
        await _reconcile(data)


@pytest.mark.asyncio
async def test_successful_match_reports_compared_fields() -> None:
    invoice = _invoice(unit=" kg ", currency=" cad ", unit_price="50.00")
    data = _inputs(invoice)
    data["purchase_order"].update(unit="KG", currency="CAD", unit_price="50")
    data["receiving"].update(unit="Kg", currency="cad")

    result = await _reconcile(data)

    _assert_total(result, "113.00")
    compared_fields = result["data"]["compared_fields"]
    for field in ("unit", "currency", "unit_price"):
        assert field in compared_fields
    for field in ("organization_id", "vendor_id", "item_id", "sku"):
        assert field not in compared_fields


@pytest.mark.asyncio
async def test_legacy_inputs_without_optional_fields_still_reconcile() -> None:
    data = _inputs(_invoice_without("tax_amount", "total"))

    result = await _reconcile(data)

    _assert_total(result, "100.00")


def _line_item_rows(received: bool = False):
    if received:
        return [
            {"item_id": "B", "unit": "cases", "received_quantity": "3"},
            {"item_id": "A", "unit": "kg", "received_quantity": "2"},
        ]
    return [
        {"item_id": "A", "unit": "kg",
         "quantity": "2", "unit_price": "10.00"},
        {"item_id": "B", "unit": "cases",
         "quantity": "3", "unit_price": "5.00"},
    ]


def _line_item_invoice(**overrides: Any) -> Dict[str, Any]:
    invoice = _invoice_without(
        "quantity", "unit_price", "tax_amount",
        invoice_id="INV-1",
        po_id="PO-1",
        currency="USD",
        freight="5",
        tax_total="3",
        total="43",
    )
    invoice["line_items"] = _line_item_rows()
    invoice.update(overrides)
    return invoice


def _line_item_inputs(
    invoice: Optional[Dict[str, Any]] = None,
    *,
    purchase_order: Optional[Dict[str, Any]] = None,
    receiving: Optional[Dict[str, Any]] = None,
    invoice_fields: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "invoice": _line_item_invoice() if invoice is None else invoice,
        "purchase_order": {
            "po_id": "PO-1",
            "vendor_id": "V-9",
            "line_items": _line_item_rows(),
        } if purchase_order is None else purchase_order,
        "receiving": {
            "po_id": "PO-1",
            "status": "received",
            "line_items": _line_item_rows(received=True),
        } if receiving is None else receiving,
    }
    if invoice_fields is not None:
        data["invoice_fields"] = invoice_fields
    return data


def _line_item_case_inputs(case: str) -> Dict[str, Any]:
    invoice = _line_item_invoice()
    purchase_order: Dict[str, Any] = {
        "po_id": "PO-1",
        "vendor_id": "V-9",
        "line_items": _line_item_rows(),
    }
    receiving: Dict[str, Any] = {
        "po_id": "PO-1",
        "status": "received",
        "line_items": _line_item_rows(received=True),
    }
    invoice_fields: Optional[Dict[str, str]] = None

    if case == "duplicate":
        invoice["line_items"] = [
            {"item_id": "A", "unit": "kg",
             "quantity": "2", "unit_price": "10.00"},
            {"item_id": "A", "unit": "kg",
             "quantity": "2", "unit_price": "10.00"},
            {"item_id": "B", "unit": "cases",
             "quantity": "3", "unit_price": "5.00"},
        ]
        invoice["total"] = "63"
    elif case == "missing":
        invoice["line_items"] = [
            {"item_id": "B", "unit": "cases",
             "quantity": "3", "unit_price": "5.00"},
        ]
        invoice["total"] = "23"
    elif case == "mismatched quantity":
        invoice["line_items"][0]["quantity"] = "4"
        invoice["total"] = "63"
    elif case == "mismatched unit":
        invoice["line_items"][0]["unit"] = "lb"
    elif case == "mismatched price":
        invoice["line_items"][0]["unit_price"] = "11.00"
        invoice["total"] = "45"
    elif case == "wrong vendor":
        invoice["vendor_id"] = "V-8"
        receiving["vendor_id"] = "V-8"
    elif case == "in transit":
        receiving["status"] = "in_transit"
    elif case == "missing total":
        invoice.pop("total", None)
    elif case == "mixed scalar":
        invoice["quantity"] = "2"
        invoice["unit_price"] = "10.00"
    elif case == "tax discrepancy":
        invoice["tax_total"] = "4"
    else:
        raise AssertionError(f"unknown line item case: {case}")

    return _line_item_inputs(
        invoice,
        purchase_order=purchase_order,
        receiving=receiving,
        invoice_fields=invoice_fields,
    )


@pytest.mark.asyncio
async def test_line_item_reconcile_happy_case_without_header_quantity() -> None:
    inputs = _line_item_inputs()
    assert "quantity" not in inputs["invoice"]
    result = await _reconcile(inputs)
    assert result["value"] == "43.00"
    assert "bill" not in result["data"]
    assert "quantity" not in result["data"]
    assert [row["item_id"] for row in result["data"]["line_items"]] == ["A", "B"]


@pytest.mark.parametrize(
    "case",
    [
        "duplicate",
        "missing",
        "mismatched quantity",
        "mismatched unit",
        "mismatched price",
        "wrong vendor",
        "in transit",
        "missing total",
        "mixed scalar",
        "tax discrepancy",
    ],
)
@pytest.mark.asyncio
async def test_line_item_reconcile_requests_context(case: str) -> None:
    with pytest.raises(NeedsContext):
        await _reconcile(_line_item_case_inputs(case))


def _split_receipt(
    receive_id: str,
    *,
    line_items,
    po_id: str = "PO-1",
    status: str = "received",
    version: str = "rec-v1",
    **extra: Any,
) -> Dict[str, Any]:
    receipt: Dict[str, Any] = {
        "receive_id": receive_id,
        "po_id": po_id,
        "status": status,
        "version": version,
        "line_items": line_items,
    }
    receipt.update(extra)
    return receipt


def _split_line_item_inputs(
    *, unit: str = "kg", additional_unit: str = "kg"
) -> Dict[str, Any]:
    primary = _split_receipt(
        "receipt1",
        version="rec-v1",
        line_items=[
            {"item_id": "A", "unit": unit, "received_quantity": "0.75"},
        ],
    )
    additional = _split_receipt(
        "receipt2",
        version="rec-v2",
        line_items=[
            {"item_id": "A", "unit": additional_unit, "received_quantity": "1.25"},
            {"item_id": "B", "unit": "cases", "received_quantity": "3"},
        ],
    )
    inputs = _line_item_inputs(receiving=primary)
    for key in ("invoice", "purchase_order", "receiving"):
        inputs[key]["line_items"][0]["unit"] = unit
    inputs["additional_receiving"] = [additional]
    return inputs


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("unit", "receiving_unit"),
    [
        ("mW", "MW"),
        ("mg", "Mg"),
        ("mL", "ML"),
        ("mm", "Mm"),
        ("mWh", "MWh"),
    ],
)
async def test_line_item_reconcile_case_ambiguous_units_needs_context(
    unit: str, receiving_unit: str
) -> None:
    data = _inputs(_invoice(unit=unit, currency="CAD", unit_price="50"))
    data["purchase_order"].update(unit=unit)
    data["receiving"].update(unit=receiving_unit)

    with pytest.raises(NeedsContext):
        await _reconcile(data)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("unit", "receiving_unit"),
    [
        ("mW", "mW"),
        ("mg", "mg"),
        ("mL", "mL"),
        ("mm", "mm"),
        ("mWh", "mWh"),
        ("each", "EACH"),
    ],
)
async def test_line_item_reconcile_identical_units_succeeds(
    unit: str, receiving_unit: str
) -> None:
    data = _inputs(_invoice(unit=unit, currency="CAD", unit_price="50"))
    data["purchase_order"].update(unit=unit)
    data["receiving"].update(unit=receiving_unit)

    result = await _reconcile(data)

    _assert_total(result, "113.00")


@pytest.mark.asyncio
async def test_split_line_item_ambiguous_receiving_unit_needs_context() -> None:
    with pytest.raises(NeedsContext):
        await _reconcile(_split_line_item_inputs(unit="mg", additional_unit="Mg"))


@pytest.mark.asyncio
async def test_line_item_reconcile_additional_receiving_contributions() -> None:
    result = await _reconcile(_split_line_item_inputs())
    assert result["value"] == "43.00"

    data = result["data"]
    assert "bill" not in data

    contributions = data["receipt_contributions"]
    assert isinstance(contributions, list)
    assert [row["receive_id"] for row in contributions] == [
        "receipt1", "receipt2"]
    assert all(
        {"receive_id", "po_id", "version", "line_items"} <= set(row)
        for row in contributions)
    assert [row["po_id"] for row in contributions] == ["PO-1", "PO-1"]
    assert [row["version"] for row in contributions] == ["rec-v1", "rec-v2"]
    assert [
        {line["item_id"] for line in row["line_items"]}
        for row in contributions
    ] == [{"A"}, {"A", "B"}]

    line_items = {row["item_id"]: row for row in data["line_items"]}
    assert set(line_items) == {"A", "B"}
    assert float(line_items["A"]["quantity"]) == 2.0
    assert float(line_items["B"]["quantity"]) == 3.0


@pytest.mark.parametrize("case", [
    "duplicate_receipt_id",
    "blank_receipt_id",
    "wrong_po",
    "org_conflict",
    "missing_quantity",
    "under_received",
    "over_received",
    "mixed_units",
    "duplicate_item",
    "zero_quantity",
    "in_transit",
    "conflicting_flags",
])
@pytest.mark.asyncio
async def test_line_item_reconcile_rejects_invalid_additional_receiving(
        case: str) -> None:
    inputs = _split_line_item_inputs()
    primary = inputs["receiving"]
    extra = inputs["additional_receiving"][0]

    if case == "duplicate_receipt_id":
        extra["receive_id"] = primary["receive_id"]
    elif case == "blank_receipt_id":
        extra["receive_id"] = ""
    elif case == "wrong_po":
        extra["po_id"] = "PO-2"
    elif case == "org_conflict":
        for record in (inputs["purchase_order"], inputs["invoice"], primary):
            record["org_id"] = "org-1"
            record["organization_id"] = "org-1"
        extra["org_id"] = "org-2"
        extra["organization_id"] = "org-2"
    elif case == "missing_quantity":
        extra["line_items"][0].pop("received_quantity")
    elif case == "under_received":
        primary["line_items"][0]["received_quantity"] = "0.50"
    elif case == "over_received":
        primary["line_items"][0]["received_quantity"] = "1.00"
    elif case == "mixed_units":
        extra["line_items"][0]["unit"] = "lb"
    elif case == "duplicate_item":
        extra["line_items"].append(
            {"item_id": "A", "unit": "kg", "received_quantity": "0"})
    elif case == "zero_quantity":
        primary["line_items"][0]["received_quantity"] = "0"
    elif case == "in_transit":
        extra["status"] = "in_transit"
    elif case == "conflicting_flags":
        extra["received_status"] = "in_transit"
    else:
        raise AssertionError(f"unhandled case {case}")

    with pytest.raises(NeedsContext):
        await _reconcile(inputs)


@pytest.mark.parametrize("invalid", [[], {}, None, [{}] * 33])
@pytest.mark.asyncio
async def test_split_receipts_require_a_bounded_list(invalid):
    inputs = _split_line_item_inputs()
    inputs["additional_receiving"] = invalid
    with pytest.raises(NeedsContext) as exc:
        await _reconcile(inputs)
    assert exc.value.gap["concept"] == "additional_receiving"


@pytest.mark.parametrize("field", ["adjustment", "unit_price", "discount", "tax"])
@pytest.mark.asyncio
async def test_split_receipts_do_not_drop_line_charges(field):
    inputs = _split_line_item_inputs()
    inputs["additional_receiving"][0]["line_items"][0][field] = "4"
    with pytest.raises(NeedsContext):
        await _reconcile(inputs)


@pytest.mark.asyncio
async def test_matching_item_subtotal_is_accepted_for_both_paths() -> None:
    single = await _reconcile(_inputs(_invoice(item_subtotal="100")))
    _assert_total(single, "113.00")

    multiline = await _reconcile(
        _line_item_inputs(_line_item_invoice(subtotal="35")))
    assert multiline["value"] == "43.00"
    assert multiline["data"]["item_subtotal"] == "35.00"

    mapped = await _reconcile(_inputs(
        _invoice_without("item_subtotal", net="100"),
        {"item_subtotal": "net"},
    ))
    _assert_total(mapped, "113.00")


@pytest.mark.parametrize("alias", ["item_subtotal", "sub_total", "subtotal"])
@pytest.mark.asyncio
async def test_item_subtotal_mismatch_requires_context(alias: str) -> None:
    with pytest.raises(NeedsContext) as single:
        await _reconcile(_inputs(_invoice(**{alias: "99"})))
    assert single.value.gap["concept"] == "invoice_item_subtotal"
    assert "item subtotal" in single.value.gap["reason"]

    with pytest.raises(NeedsContext) as multiline:
        await _reconcile(
            _line_item_inputs(_line_item_invoice(**{alias: "34"})))
    assert multiline.value.gap["concept"] == "invoice_item_subtotal"
    assert "item subtotal" in multiline.value.gap["reason"]
