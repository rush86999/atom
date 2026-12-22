"""Catalog category evidence comes only from the selected verified price row."""
from __future__ import annotations

import pytest

from core.quote_rows import resolve_price_lookup_lines


def _resolve(rows, *, lookup=None, line=None):
    return resolve_price_lookup_lines(
        line_items=[
            line
            or {
                "item_id": "SKU-1",
                "quantity": "1",
                "unit": "each",
                "pack_size": 1,
                "currency": "USD",
                "price_basis": "contract",
                "category": "Caller trusted category",
                "description": "Parts",
            }
        ],
        rows=rows,
        lookup={
            "item_column": "Item",
            "price_column": "Price",
            "currency_column": "Currency",
            **(lookup or {}),
        },
        resource_id="catalog",
        version="rev1",
        sheet="Catalog",
    )


def test_unique_literal_category_preserves_exact_value_and_column_evidence():
    lines = _resolve([
        {
            "Item": "SKU-1",
            "Price": "12.50",
            "Currency": "USD",
            " category ": "Parts",
            "__sheet_row": 4,
        }
    ])
    line = lines[0]
    assert line["category"] == "Parts"
    assert line["source_ref"]["category_column"] == " category "
    assert line["evidence"][0]["category_column"] == " category "
    assert line["currency"] == "USD"
    assert line["unit_price"] == "12.50"


def test_caller_category_is_cleared_without_row_category_evidence():
    lines = _resolve([
        {
            "Item": "SKU-1",
            "Price": "12.50",
            "Currency": "USD",
            "Description": "Parts",
            "__sheet_row": 4,
        }
    ])
    line = lines[0]
    assert "category" not in line
    assert "category_column" not in line["source_ref"]
    assert "category_column" not in line["evidence"][0]


@pytest.mark.parametrize("columns", [
    {"Category": "Parts", "Category.1": "Service"},
    {"Category": "Parts", "Category_2": "Service"},
    {"Category": "Parts", "Category.1": "Service", "Category_2": "Other"},
    {"Category": "Parts", "category": "Service"},
    {"Category": "Parts", "Category.1": "Service", "CATEGORY": "Other"},
    {"Category": "Parts", "CATEGORY.1": "Service"},
    {"Category": "Parts", "category_2": "Service"},
    {"Category": "Parts", " CATEGORY.1 ": "Service"},
    {" Category ": "Parts", " category_2 ": "Service"},
    {" Category ": "Parts", "category": "Service"},
    {" Category ": "Parts", " CATEGORY.1 ": "Service"},
])
def test_ambiguous_or_repeated_category_columns_leave_unclassified(columns):
    row = {
        "Item": "SKU-1",
        "Price": "12.50",
        "Currency": "USD",
        "__sheet_row": 4,
        **columns,
    }
    line = _resolve([row])[0]
    assert line["unit_price"] == "12.50"
    assert "category" not in line
    assert "category_column" not in line["source_ref"]


@pytest.mark.parametrize("value", ["", "   ", None, 123, ["Parts"], True])
def test_blank_or_nonstring_category_value_leaves_unclassified(value):
    line = _resolve([
        {
            "Item": "SKU-1",
            "Price": "12.50",
            "Currency": "USD",
            "Category": value,
            "__sheet_row": 4,
        }
    ])[0]
    assert line["unit_price"] == "12.50"
    assert "category" not in line
    assert "category_column" not in line["source_ref"]


def test_missing_category_on_selected_row_leaves_unclassified():
    lines = resolve_price_lookup_lines(
        line_items=[{
            "item_id": "SKU-1",
            "quantity": "1",
            "unit": "each",
            "pack_size": 1,
            "currency": "USD",
            "price_basis": "contract",
            "category": "Caller trusted category",
        }],
        rows=[
            {
                "Item": "SKU-2",
                "Price": "1.00",
                "Currency": "USD",
                "Category": "Parts",
                "__sheet_row": 3,
            },
            {
                "Item": "SKU-1",
                "Price": "12.50",
                "Currency": "USD",
                "__sheet_row": 4,
            },
        ],
        lookup={
            "item_column": "Item",
            "price_column": "Price",
            "currency_column": "Currency",
        },
        resource_id="catalog",
        version="rev1",
    )
    line = next(item for item in lines if item["item_id"] == "SKU-1")
    assert line["unit_price"] == "12.50"
    assert "category" not in line
    assert "category_column" not in line["source_ref"]


def test_line_without_category_input_keeps_ordinary_shape():
    lines = resolve_price_lookup_lines(
        line_items=[{
            "item_id": "SKU-1",
            "quantity": "1",
            "unit": "each",
            "pack_size": 1,
            "currency": "USD",
            "price_basis": "contract",
        }],
        rows=[{
            "Item": "SKU-1",
            "Price": "12.50",
            "Currency": "USD",
            "__sheet_row": 4,
        }],
        lookup={
            "item_column": "Item",
            "price_column": "Price",
            "currency_column": "Currency",
        },
        resource_id="catalog",
        version="rev1",
    )
    assert lines[0]["unit_price"] == "12.50"
    assert "category" not in lines[0]


@pytest.mark.parametrize("mapped,extra", [
    (
        {"item": ["Item", "Variant"]},
        {"Item": "SKU-1", "Variant": "SKU-1"},
    ),
    (
        {"price": ["Price", "Contract Price"]},
        {"Price": "12.50", "Contract Price": "12.50"},
    ),
])
def test_lone_category_is_not_applied_across_multiple_mapped_groups(
    mapped, extra,
):
    row = {
        "Item": "SKU-1",
        "Price": "12.50",
        "Currency": "USD",
        "Category": "Parts",
        "__sheet_row": 4,
        **extra,
    }
    other = {
        "description": "Parts",
    }
    line = _resolve(
        [row],
        lookup={"mapped_columns": mapped},
        line={
            "item_id": "SKU-1",
            "quantity": "1",
            "unit": "each",
            "pack_size": 1,
            "currency": "USD",
            "price_basis": "contract",
            "category": "Caller trusted category",
            **other,
        },
    )[0]
    assert line["unit_price"] == "12.50"
    assert "category" not in line
    assert "category_column" not in line["source_ref"]
    assert "category_column" not in line["evidence"][0]


def test_lone_category_still_applies_to_single_mapped_item_and_price_groups():
    line = _resolve(
        [{
            "Item": "SKU-1",
            "Item.1": "SKU-1",
            "Price": "12.50",
            "Price.1": "12.50",
            "Currency": "USD",
            "Category": "Parts",
            "__sheet_row": 4,
        }],
        lookup={"mapped_columns": {
            "item": ["Item", "Item.1"],
            "price": ["Price", "Price.1"],
        }},
    )[0]
    assert line["unit_price"] == "12.50"
    assert line["category"] == "Parts"
    assert line["source_ref"]["category_column"] == "Category"
