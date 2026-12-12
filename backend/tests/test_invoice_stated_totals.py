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
