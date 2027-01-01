"""Runtime row-to-quote-line mapping controls."""
from __future__ import annotations

import pytest

from core.assignment_executor import NeedsContext
from core.quote_rows import (
    estimate_lines_from_calculated_rows,
    lines_from_rows,
)


def _rows():
    return [
        {"sku": "A", "quantity": "2", "unit": "each", "pack": "1",
         "unit_price": "100.00", "currency": "usd", "category": "A",
         "discount_percent": "0", "__row": 2},
        {"sku": "B", "quantity": "3", "unit": "each", "pack": "1",
         "unit_price": "50.00", "currency": "usd", "category": "B",
         "discount_percent": "5", "__row": 3},
    ]


def test_percent_rows_map_to_quote_line_contract():
    lines = lines_from_rows(
        rows=_rows(),
        columns={"item_id": "sku", "pack_size": "pack",
                 "discount": "discount_percent"},
        defaults={"price_basis": "contract"},
        discount_mode="percent",
        discount_authority="price-list:v1",
        source_ref={"resource_id": "file-1", "version": "v1"},
    )
    assert [line["item_id"] for line in lines] == ["A", "B"]
    assert lines[0]["currency"] == "USD"
    assert "discount_rate" not in lines[0]
    assert lines[1]["discount_rate"] == "0.05"
    assert lines[1]["discount_authority"] == "price-list:v1"
    assert lines[1]["source_ref"]["resource_id"] == "file-1"


def test_amount_discount_maps_to_a_rate():
    rows = [{"item_id": "B", "quantity": "2", "unit_price": "100.00",
             "currency": "USD", "discount_percent": "10",
             "__row": 2}]
    lines = lines_from_rows(
        rows=rows, columns={"discount": "discount_percent"},
        discount_mode="amount", discount_authority="approval:1")
    assert lines[0]["discount_rate"] == "0.05"


def test_missing_identity_or_currency_is_a_targeted_gap():
    with pytest.raises(NeedsContext) as exc:
        lines_from_rows(rows=[{"quantity": "1", "unit_price": "1",
                               "currency": "USD"}])
    assert exc.value.gap["concept"] == "quote_row"

    with pytest.raises(NeedsContext) as exc:
        lines_from_rows(rows=[{"item_id": "A", "quantity": "1",
                               "unit_price": "1"}])
    assert "currency" in exc.value.gap["question"]


def test_empty_rows_do_not_become_an_empty_quote():
    with pytest.raises(NeedsContext):
        lines_from_rows(rows=[])


def test_estimate_lines_flatten_calculated_rows():
    rows = [{
        "item_id": "B", "description": "B line", "quantity": "3",
        "unit": "each", "unit_price": "50.00", "discount_rate": "0.05",
        "source_ref": {"resource_id": "file-1"},
        "evidence": [{"row": 3}],
    }]
    lines = estimate_lines_from_calculated_rows(
        rows, account_map={"B": "acct-1"})
    assert lines == [{
        "item_id": "B", "name": "B line", "quantity": "3",
        "rate": "50.00", "unit": "each", "account_id": "acct-1",
        "discount_percent": "5.00",
    }]


def test_source_identity_is_copied_into_line_evidence():
    lines = lines_from_rows(
        rows=[{"item_id": "A", "quantity": "1", "unit_price": "10.00",
               "currency": "USD", "__row": 2}],
        source_identity={"resource_id": "file-1", "version": "v2",
                         "sha256": "abc123"})
    assert lines[0]["source_ref"]["version"] == "v2"
    assert lines[0]["source_ref"]["sha256"] == "abc123"
    assert lines[0]["source_ref"]["row"] == 2
    assert lines[0]["evidence"][0]["version"] == "v2"


def test_conflicting_supplied_source_reference_is_refused():
    with pytest.raises(NeedsContext) as exc:
        lines_from_rows(
            rows=[{"item_id": "A", "quantity": "1",
                   "unit_price": "10.00", "currency": "USD"}],
            source_ref={"resource_id": "file-1", "version": "v1"},
            source_identity={"resource_id": "file-1", "version": "v2",
                             "sha256": "abc"})
    assert exc.value.gap["concept"] == "source_identity_conflict"


def test_integer_zero_discount_is_not_missing():
    lines = lines_from_rows(
        rows=[{"item_id": "A", "quantity": 2, "unit_price": "10.00",
               "currency": "USD", "discount": 0, "__row": 2}])
    assert lines[0]["item_id"] == "A"
    assert "discount_rate" not in lines[0]


def test_hours_quantity_infers_hour_and_preserves_cad_prices_and_evidence():
    lines = lines_from_rows(
        rows=[
            {"item_id": "SVC-1", "Hours": "2",
             "Hourly rate CAD": "160", "currency": "CAD", "__row": 4},
            {"item_id": "SVC-2", "Hours": "1",
             "Hourly rate CAD": "50", "currency": "CAD", "__row": 5},
        ],
        columns={"quantity": "Hours", "unit_price": "Hourly rate CAD"},
        source_ref={"resource_id": "service-rates", "version": "v1"},
    )
    assert [line["unit"] for line in lines] == ["hour", "hour"]
    assert [line["quantity"] for line in lines] == ["2", "1"]
    assert [line["unit_price"] for line in lines] == ["160", "50"]
    assert [line["currency"] for line in lines] == ["CAD", "CAD"]
    assert lines[0]["source_ref"]["resource_id"] == "service-rates"
    assert lines[0]["source_ref"]["version"] == "v1"
    assert lines[0]["source_ref"]["row"] == 4
    assert lines[1]["source_ref"]["row"] == 5
    assert lines[0]["evidence"] == [lines[0]["source_ref"]]
    assert lines[1]["evidence"] == [lines[1]["source_ref"]]


def test_minutes_header_infers_minute_unit_case_and_whitespace_tolerantly():
    lines = lines_from_rows(
        rows=[{"item_id": "SVC", "  mInUtEs  ": "30",
               "Hourly rate CAD": "50", "currency": "CAD", "__row": 3}],
        columns={"quantity": "  mInUtEs  ",
                 "unit_price": "Hourly rate CAD"},
    )
    assert lines[0]["unit"] == "minute"
    assert lines[0]["quantity"] == "30"
    assert lines[0]["unit_price"] == "50"
    assert lines[0]["currency"] == "CAD"


def test_explicit_unit_overrides_inferred_time_unit():
    lines = lines_from_rows(
        rows=[{"item_id": "SVC", "Hours": "2",
               "Billing unit": "  day ", "Hourly rate CAD": "160",
               "currency": "CAD", "__row": 2}],
        columns={"quantity": "Hours", "unit": "Billing unit",
                 "unit_price": "Hourly rate CAD"},
    )
    assert lines[0]["unit"] == "day"
    assert lines[0]["unit_price"] == "160"


@pytest.mark.parametrize(
    "header", ["Billable Hours", "Hours worked", "Hours_total", "Total Hours"])
def test_ambiguous_quantity_header_does_not_infer_time_unit(header):
    lines = lines_from_rows(
        rows=[{"item_id": "SVC", header: "2",
               "Hourly rate CAD": "160", "currency": "CAD", "__row": 2}],
        columns={"quantity": header, "unit_price": "Hourly rate CAD"},
    )
    assert lines[0]["unit"] == "each"


def test_ordinary_quantity_retains_each_default():
    lines = lines_from_rows(
        rows=[{"item_id": "SKU", "Quantity": "2",
               "unit_price": "50", "currency": "CAD", "__row": 2}],
        columns={"quantity": "Quantity"},
    )
    assert lines[0]["unit"] == "each"
