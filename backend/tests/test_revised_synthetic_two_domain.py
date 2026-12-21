import hashlib
from decimal import Decimal
from pathlib import Path

import pytest

from core.assignment_invoice import _invoice_reconcile
from core.assignment_quote import calculate_line_items
from core.workbook_read_artifact import inspect_workbook_bytes


ROOT = Path(__file__).resolve().parents[2]
PRICE_BOOK = (
    ROOT
    / "docs"
    / "acceptance"
    / "evidence"
    / "employee_g5_integrated_change_62fa207647"
    / "price-book-v2.xlsx"
)
PRICE_BOOK_SHA256 = (
    "71c051d67a9524135109230f265b8761da4e0fb75a9770ac44f8e21cd68d884f"
)


def _field(result, name):
    assert isinstance(result, dict)
    return result[name]


def _assert_applied_money(result, expected):
    assert isinstance(result, dict)
    assert _field(result, "status") == "applied"
    assert _field(result, "currency") == "USD"
    value = _field(result, "value")
    assert isinstance(value, str)
    assert Decimal(value) == Decimal(expected)


def test_dec21_revised_synthetic_two_domain_v1_workbook_quote():
    raw = PRICE_BOOK.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == PRICE_BOOK_SHA256

    inspection = inspect_workbook_bytes(
        raw,
        PRICE_BOOK.name,
        targets=["A", "B", "Z999"],
        attributes=["Price", "Qty", "Currency"],
        resource_id="synthetic-dec21",
        provider="upload",
    )
    outcomes = inspection["coverage"]["outcomes"]
    assert [(item["target"], item["status"]) for item in outcomes] == [
        ("A", "found"),
        ("B", "found"),
        ("Z999", "absent"),
    ]

    rows = []
    expected_rows = [
        {"Item": "A", "Qty": "2", "Price": "120", "Currency": "USD"},
        {"Item": "B", "Qty": "3", "Price": "55", "Currency": "USD"},
    ]
    for outcome, expected_cell, expected_row in zip(
        outcomes[:2], ("A2", "A3"), expected_rows
    ):
        (evidence,) = outcome["evidence"]
        assert isinstance(evidence, dict)
        assert evidence["sheet"] == "Prices"
        assert evidence["cell"] == expected_cell
        row = {
            entry["field"]: entry["value"]
            for entry in evidence["row_context"]
        }
        assert row == expected_row
        rows.append(row)
    assert rows == expected_rows

    lines = [
        {
            "price_basis": "selling",
            "pack_size": "1",
            "currency": "USD",
            "unit": "each",
            "item_id": row["Item"],
            "quantity": row["Qty"],
            "unit_price": row["Price"],
        }
        for row in rows
    ]
    quote = calculate_line_items(
        line_items=lines,
        currency="USD",
        freight="7.50",
        tax={"basis": "none"},
    )
    _assert_applied_money(quote, "412.50")


@pytest.mark.asyncio
async def test_dec21_revised_synthetic_two_domain_v1_inline_invoice():
    data = {
        "invoice": {
            "invoice_id": "INV-4491",
            "po_id": "PO-7302",
            "quantity": "3",
            "unit_price": "42.50",
            "freight": "12.75",
            "currency": "USD",
            "version": "inv-h1",
        },
        "purchase_order": {
            "po_id": "PO-7302",
            "vendor_id": "V-41",
            "version": "po-h1",
        },
        "receiving": {
            "po_id": "PO-7302",
            "received_quantity": "3",
            "version": "rec-h1",
        },
    }

    reconciled = await _invoice_reconcile(data, {})
    _assert_applied_money(reconciled, "140.25")
