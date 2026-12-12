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
