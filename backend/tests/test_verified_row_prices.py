"""Verified row-price lookup for review quote replies.

The lookup is opt-in: the caller supplies only the quote shape, while the
price and its durable source location come from one applied, verified,
untruncated dataset.read result.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from core.assignment_executor import NeedsContext, _filter_records
from core.assignment_planner import AssignmentPlanError, plan_assignment
from core.assignment_quote import _quote_calculate


def _utc_day(offset_days=0):
    day = datetime.now(timezone.utc).date() + timedelta(days=offset_days)
    return day.isoformat()


def _source(**overrides):
    source = {
        "kind": "dataset",
        "representation": "parquet_frame",
        "resource_id": "res-prices",
        "dataset_name": "prices",
        "source_version": "v7",
        "columns": ["Item", "Price", "Currency"],
        "numeric_columns": ["Price"],
    }
    source.update(overrides)
    return source


def _calculation(**overrides):
    calculation = {
        "line_items": [
            {
                "item_id": "A-1",
                "quantity": 2,
                "unit": "ea",
                "price_basis": "list",
                "pack_size": 1,
                "currency": "USD",
            },
            {
                "item_id": "B-2",
                "quantity": 1,
                "unit": "ea",
                "price_basis": "contract",
                "pack_size": 1,
                "currency": "USD",
            },
        ],
        "price_lookup": {
            "item_column": "Item",
            "price_column": "Price",
            "currency_column": "Currency",
        },
        "currency": "USD",
        "freight": "0",
        "tax": {"basis": "none"},
    }
    calculation.update(overrides)
    return calculation


def _deliverables(tmp_path):
    return [
        {
            "kind": "document",
            "description": "Reviewed quote",
            "path": str(tmp_path / "reviewed-quote.docx"),
        },
        {
            "kind": "email_draft",
            "description": "Reply draft",
            "subject": "Reviewed quote",
            "reply_from_total": True,
        },
    ]


def _plan_kwargs(tmp_path, **overrides):
    kwargs = {
        "objective": "Prepare the reviewed quote reply",
        "workspace_id": "ws-1",
        "tenant_id": "tenant-1",
        "sources": [_source()],
        "authorized_actions": ["retrieve", "calculate", "present", "edit"],
        "calculation": _calculation(),
        "deliverables": _deliverables(tmp_path),
    }
    kwargs.update(overrides)
    return kwargs


def _rows():
    return [
        {"__sheet_row": 7, "Item": "A-1", "Price": "12.50", "Currency": "USD"},
        {"__sheet_row": 9, "Item": "B-2", "Price": 4, "Currency": "USD"},
    ]


def _read_result(rows=None, **overrides):
    rows = _rows() if rows is None else rows
    result = {
        "verification": {
            "status": "verified",
            "resource_id": "res-prices",
            "version": "v7",
        },
        "coverage": {
            "complete": True,
            "rows_returned": len(rows),
            "rows_total": len(rows),
        },
        "resource_id": "res-prices",
        "source_version": "v7",
        "matched_count": len(rows),
        "rows": rows,
        "truncated": False,
    }
    result.update(overrides)
    return result


def _context(result, *, step_status="applied"):
    assignment = {
        "assignment_id": "assignment-1",
        "steps": [{
            "step_id": "source-1",
            "adapter": "dataset.read",
            "status": step_status,
        }],
    }
    return {
        "assignment": assignment,
        "previous_results": {"source-1": result},
    }


def _inputs():
    return {
        "line_items": [
            {
                "item_id": "A-1",
                "quantity": "2",
                "unit": "ea",
                "price_basis": "list",
                "pack_size": 1,
                "currency": "USD",
            },
            {
                "item_id": "B-2",
                "quantity": "1",
                "unit": "ea",
                "price_basis": "contract",
                "pack_size": 1,
                "currency": "USD",
            },
        ],
        "price_lookup": {
            "item_column": "Item",
            "price_column": "Price",
            "currency_column": "Currency",
            "resource_id": "res-prices",
            "source_version": "v7",
        },
        "source_binding": {
            "resource_id": "res-prices",
            "source_version": "v7",
        },
        "currency": "USD",
        "freight": "0",
        "tax": {"basis": "none"},
    }


def _calculate(inputs=None, context=None):
    return asyncio.run(_quote_calculate(
        inputs or _inputs(),
        context or _context(_read_result()),
    ))


def _run_error(inputs=None, context=None):
    with pytest.raises(NeedsContext):
        _calculate(inputs, context)


@pytest.mark.parametrize("numeric_columns", [["Price"], []])
def test_plan_projects_exact_items_and_binds_the_server_read(
        tmp_path, numeric_columns):
    plan = plan_assignment(**_plan_kwargs(
        tmp_path, sources=[_source(numeric_columns=numeric_columns)]))
    steps = {step["step_id"]: step for step in plan["steps"]}
    source = steps["source-1"]
    assert source["adapter"] == "dataset.read"
    assert source["inputs"]["columns"] == ["Item", "Price", "Currency"]
    assert source["inputs"]["filters"] == [{
        "column": "Item",
        "operator": "in",
        "value": ["A-1", "B-2"],
    }]
    filtered = _filter_records(_rows(), source["inputs"]["filters"])
    assert [row["Item"] for row in filtered] == ["A-1", "B-2"]
    assert source["inputs"]["max_rows"] == 500
    assert source["inputs"]["resource_binding"]["resource_id"] == "res-prices"

    calculate = steps["calculate"]
    assert calculate["adapter"] == "quote.calculate"
    assert calculate["inputs"]["price_lookup"]["item_column"] == "Item"
    assert calculate["inputs"]["price_lookup"]["price_column"] == "Price"
    assert calculate["inputs"]["price_lookup"]["currency_column"] == "Currency"
    assert calculate["inputs"]["price_lookup"]["resource_id"] == "res-prices"
    assert calculate["inputs"]["price_lookup"]["source_version"] == "v7"
    assert calculate["inputs"]["source_binding"]["resource_id"] == "res-prices"
    assert all("unit_price" not in line
               for line in calculate["inputs"]["line_items"])


@pytest.mark.parametrize("overrides,match", [
    ({"sources": [_source(), _source()]}, "exactly one"),
    ({"sources": [_source(source_version="", version="")]}, "source version"),
    ({"sources": [_source(representation="xlsx")]}, "parquet_frame"),
    ({"calculation": _calculation(price_lookup={
        "item_column": "Item",
        "price_column": "Item",
        "currency_column": "Currency",
    })}, "distinct"),
    ({"calculation": _calculation(price_lookup={
        "item_column": "__sheet_row",
        "price_column": "Price",
        "currency_column": "Currency",
    }), "sources": [_source(
        columns=["__sheet_row", "Item", "Price", "Currency"],
        numeric_columns=["Price", "__sheet_row"],
    )]}, "hidden column"),
    ({"sources": [_source(columns=["Item", "Price"])]}, "source.columns"),
    ({"calculation": _calculation(line_items=[{
        "item_id": "A-1",
        "quantity": 1,
        "unit": "ea",
        "price_basis": "list",
        "pack_size": 1,
        "currency": "USD",
        "unit_price": "99.00",
    }])}, "must not supply unit_price"),
    ({"calculation": _calculation(line_items=[{
        "item_id": "A-1",
        "quantity": 1,
        "unit": "ea",
        "price_basis": "list",
        "pack_size": 1,
        "currency": "USD",
        "unit_price": "99.00",
        "discount": "0.10",
    }])}, "must not supply unit_price"),
    ({"calculation": _calculation(line_items=[{
        "item_id": "A-1",
        "quantity": 1,
        "unit": "ea",
        "price_basis": "list",
        "pack_size": True,
        "currency": "USD",
    }])}, "pack_size 1"),
    ({"calculation": _calculation(line_items=[{
        "item_id": "A-1",
        "quantity": 1,
        "unit": "ea",
        "price_basis": "list",
        "pack_size": 1,
        "currency": "USD",
        "discount": "0.10",
    }])}, "unknown properties"),
    ({"calculation": _calculation(line_items=[{
        "item_id": f"SKU-{index}",
        "quantity": 1,
        "unit": "ea",
        "price_basis": "list",
        "pack_size": 1,
        "currency": "USD",
    } for index in range(501)])}, "500 line items"),
    ({"calculation": _calculation(line_items=[{
        "item_id": "A-1",
        "quantity": 1,
        "unit": "ea",
        "price_basis": "list",
        "pack_size": 1,
        "currency": "USD",
    }, {
        "item_id": "A-1",
        "quantity": 2,
        "unit": "ea",
        "price_basis": "list",
        "pack_size": 1,
        "currency": "USD",
    }])}, "duplicate item_id"),
    ({"deliverables": [{
        "kind": "document",
        "description": "Reviewed quote",
        "path": "reviewed-quote.docx",
    }]}, "reply_from_total"),
])
def test_plan_rejects_unverified_lookup_shapes(tmp_path, overrides, match):
    with pytest.raises(AssignmentPlanError, match=match):
        plan_assignment(**_plan_kwargs(tmp_path, **overrides))


def test_quote_uses_verified_rows_and_binds_durable_evidence():
    result = _calculate()
    first, second = result["rows"]
    assert first["item_id"] == "A-1"
    assert first["unit_price"] == "12.50"
    assert first["source_ref"] == {
        "resource_id": "res-prices",
        "version": "v7",
        "sheet_row": 7,
        "row": 7,
        "price_column": "Price",
    }
    assert first["evidence"] == [first["source_ref"]]
    assert second["item_id"] == "B-2"
    assert second["unit_price"] == "4.00"
    assert second["source_ref"]["sheet_row"] == 9
    assert second["source_ref"]["row"] == 9
    assert result["calculation_receipt"]["line_evidence"] == [{
        "item_id": "A-1",
        "source_ref": first["source_ref"],
        "evidence": first["evidence"],
    }, {
        "item_id": "B-2",
        "source_ref": second["source_ref"],
        "evidence": second["evidence"],
    }]
    assert result["value"] == "29.00"
    assert result["currency"] == "USD"
    assert result["matched_count"] == 2


def test_quote_binds_sheet_name_from_source_binding():
    inputs = _inputs()
    inputs["source_binding"]["sheet"] = "Prices 2026"
    result = _calculate(inputs)
    first = result["rows"][0]
    assert first["source_ref"]["sheet"] == "Prices 2026"
    assert first["source_ref"]["sheet_row"] == 7
    assert first["source_ref"]["row"] == 7
    assert first["evidence"][0]["sheet"] == "Prices 2026"


def test_manual_unit_price_mode_is_preserved():
    inputs = _inputs()
    inputs.pop("price_lookup")
    inputs.pop("source_binding")
    inputs["line_items"] = [{
        "item_id": "A-1",
        "quantity": "2",
        "unit": "ea",
        "price_basis": "list",
        "pack_size": 1,
        "currency": "USD",
        "unit_price": "10.00",
    }]
    result = _calculate(inputs, _context(_read_result()))
    assert result["value"] == "20.00"
    assert result["rows"][0]["unit_price"] == "10.00"


@pytest.mark.parametrize("result", [
    _read_result(rows=[_rows()[0]]),
    _read_result(rows=[_rows()[0], _rows()[0], _rows()[1]]),
    _read_result(rows=[
        {**_rows()[0], "Currency": "CAD"},
        _rows()[1],
    ]),
    _read_result(rows=[
        {**_rows()[0], "Price": "not-a-number"},
        _rows()[1],
    ]),
    _read_result(rows=[
        {"Item": "A-1", "Price": "12.50", "Currency": "USD"},
        _rows()[1],
    ]),
    _read_result(rows=[
        {**_rows()[0], "__sheet_row": "7"},
        _rows()[1],
    ]),
    _read_result(truncated=True),
    _read_result(coverage={"complete": False}),
    _read_result(coverage=None),
    _read_result(coverage={"rows_returned": 2, "rows_total": 2}),
    _read_result(matched_count=None),
    _read_result(verification={
        "status": "verified",
        "resource_id": "res-prices",
        "version": "v6",
    }),
    _read_result(verification={
        "status": "unverified",
        "resource_id": "res-prices",
        "version": "v7",
    }),
])
def test_quote_rejects_unverified_or_conflicting_rows(result):
    _run_error(context=_context(result))


def test_quote_requires_the_assignment_step_to_be_applied():
    _run_error(context=_context(_read_result(), step_status="pending"))


def test_quote_rejects_ambiguous_verified_dataset_reads():
    context = _context(_read_result())
    context["assignment"]["steps"].append({
        "step_id": "source-2",
        "adapter": "dataset.read",
        "status": "applied",
    })
    context["previous_results"]["source-2"] = _read_result()
    _run_error(context=context)


@pytest.mark.parametrize("override", [
    {"unit_price": "99.00"},
    {"source_ref": {"resource_id": "user"}},
    {"evidence": [{"resource_id": "user"}]},
])
def test_quote_rejects_user_pricing_overrides(override):
    inputs = _inputs()
    inputs["line_items"][0].update(override)
    _run_error(inputs=inputs)


def _confirmation_source(**overrides):
    return _source(columns=["Item", "Price"], numeric_columns=["Price"],
                   **overrides)


def _confirmation_calculation(**overrides):
    return _calculation(price_lookup={
        "item_column": "Item",
        "price_column": "Price",
        "confirmed_price_currency": "USD",
    }, **overrides)


def _confirmation_inputs():
    inputs = _inputs()
    inputs["price_lookup"] = {
        "item_column": "Item",
        "price_column": "Price",
        "confirmed_price_currency": "USD",
        "resource_id": "res-prices",
        "source_version": "v7",
    }
    return inputs


def _confirmation_rows():
    return [
        {"__sheet_row": 7, "Item": "A-1", "Price": "12.50"},
        {"__sheet_row": 9, "Item": "B-2", "Price": 4},
    ]


def test_plan_projects_only_item_and_price_for_confirmed_currency(tmp_path):
    plan = plan_assignment(**_plan_kwargs(
        tmp_path,
        sources=[_confirmation_source()],
        calculation=_confirmation_calculation(),
    ))
    steps = {step["step_id"]: step for step in plan["steps"]}

    source = steps["source-1"]
    assert source["adapter"] == "dataset.read"
    assert source["inputs"]["columns"] == ["Item", "Price"]
    assert "Currency" not in source["inputs"]["columns"]
    assert source["inputs"]["filters"] == [{
        "column": "Item",
        "operator": "in",
        "value": ["A-1", "B-2"],
    }]

    lookup = steps["calculate"]["inputs"]["price_lookup"]
    assert lookup["item_column"] == "Item"
    assert lookup["price_column"] == "Price"
    assert lookup["confirmed_price_currency"] == "USD"
    assert "currency_column" not in lookup
    assert all("unit_price" not in line
               for line in steps["calculate"]["inputs"]["line_items"])


@pytest.mark.parametrize("overrides,match", [
    ({"sources": [_source(columns=["Item", "Price", "Currency"])],
      "calculation": _confirmation_calculation()},
     "Currency or Currency Code"),
    ({"sources": [_source(columns=["Item", "Price", "Currency Code"])],
      "calculation": _confirmation_calculation()},
     "Currency or Currency Code"),
    ({"sources": [_confirmation_source()],
      "calculation": _calculation(price_lookup={
          "item_column": "Item",
          "price_column": "Price",
          "currency_column": "Currency",
          "confirmed_price_currency": "USD",
      })}, "must contain exactly"),
    ({"sources": [_confirmation_source()],
      "calculation": _calculation(price_lookup={
          "item_column": "Item",
          "price_column": "Price",
          "confirmed_price_currency": "usd",
      })}, "uppercase ASCII"),
    ({"sources": [_confirmation_source()],
      "calculation": _calculation(price_lookup={
          "item_column": "Item",
          "price_column": "Price",
          "confirmed_price_currency": "EUR",
      })}, "match the document currency"),
])
def test_plan_rejects_mixed_or_invalid_confirmed_currency(tmp_path,
                                                          overrides, match):
    with pytest.raises(AssignmentPlanError, match=match):
        plan_assignment(**_plan_kwargs(tmp_path, **overrides))


def test_quote_uses_confirmed_currency_without_a_currency_column():
    result = _calculate(
        _confirmation_inputs(),
        _context(_read_result(rows=_confirmation_rows())),
    )
    first, second = result["rows"]
    first_ref = {
        "resource_id": "res-prices",
        "version": "v7",
        "sheet_row": 7,
        "row": 7,
        "price_column": "Price",
        "confirmed_price_currency": "USD",
    }
    assert first["source_ref"] == first_ref
    assert first["evidence"] == [first_ref]
    assert "currency_column" not in first["source_ref"]
    assert second["source_ref"]["sheet_row"] == 9
    assert second["source_ref"]["confirmed_price_currency"] == "USD"
    assert result["value"] == "29.00"
    assert result["currency"] == "USD"
    assert result["calculation_receipt"]["currency"] == "USD"


def test_quote_rejects_cad_currency_conflicting_with_confirmed_usd():
    rows = _confirmation_rows()
    price_column = "Unit Price (CAD)"
    for row in rows:
        row[price_column] = row.pop("Price")
    inputs = _confirmation_inputs()
    inputs["price_lookup"]["price_column"] = price_column
    with pytest.raises(NeedsContext) as error:
        _calculate(
            inputs,
            _context(_read_result(rows=rows)),
        )
    gap = error.value.gap
    assert "CAD" in str(gap)
    assert "USD" in str(gap)


def test_quote_rejects_mixed_currency_column_and_confirmation():
    inputs = _confirmation_inputs()
    inputs["price_lookup"]["currency_column"] = "Currency"
    _run_error(
        inputs=inputs,
        context=_context(_read_result(rows=_confirmation_rows())),
    )


def _planned_steps(tmp_path, source=None):
    plan = plan_assignment(**_plan_kwargs(
        tmp_path, sources=[source or _source()]))
    return {step["step_id"]: step for step in plan["steps"]}


def _project(rows, source, columns=None):
    columns = columns or source["inputs"]["columns"]
    selected = _filter_records(rows, source["inputs"]["filters"])
    return [
        {
            **(
                {"__sheet_row": row["__sheet_row"]}
                if "__sheet_row" in row else {}
            ),
            **{column: row[column] for column in columns if column in row},
        }
        for row in selected
    ]


def test_plan_projects_declared_status_headers_in_order_without_duplicates(
        tmp_path):
    source = _source(columns=[
        "Status", "Item", "Price_Status", "Price", "Currency",
        "price_state", "Status",
    ])
    steps = _planned_steps(tmp_path, source)
    assert steps["source-1"]["inputs"]["columns"] == [
        "Item", "Price", "Currency",
        "Status", "Price_Status", "price_state",
    ]
    assert steps["calculate"]["inputs"]["price_lookup"]["status_columns"] == [
        "Status", "Price_Status", "price_state",
    ]


def test_planned_status_projection_blocks_an_expired_price_row(tmp_path):
    steps = _planned_steps(
        tmp_path,
        _source(columns=["Item", "Price", "Currency", "Price Status"]),
    )
    rows = _rows()
    rows[0]["Price Status"] = "Active"
    rows[1]["Price Status"] = "Expired"
    projected = _project(rows, steps["source-1"])
    with pytest.raises(NeedsContext) as caught:
        _calculate(
            steps["calculate"]["inputs"],
            _context(_read_result(rows=projected)),
        )
    reason = caught.value.gap["reason"]
    assert "expired" in reason.lower()
    assert "B-2" in reason


def test_planned_status_projection_allows_active_rows(tmp_path):
    steps = _planned_steps(
        tmp_path,
        _source(columns=["Item", "Price", "Currency", "Price Status"]),
    )
    rows = _rows()
    for row in rows:
        row["Price Status"] = "Active"
    projected = _project(rows, steps["source-1"])
    result = _calculate(
        steps["calculate"]["inputs"],
        _context(_read_result(rows=projected)),
    )
    assert result["value"] == "29.00"


def test_declared_status_field_missing_from_projected_read_holds(tmp_path):
    steps = _planned_steps(
        tmp_path,
        _source(columns=["Item", "Price", "Currency", "Price Status"]),
    )
    # The old projection dropped status; the declared field must still hold.
    projected = _project(
        _rows(), steps["source-1"], ["Item", "Price", "Currency"])
    with pytest.raises(NeedsContext) as caught:
        _calculate(
            steps["calculate"]["inputs"],
            _context(_read_result(rows=projected)),
        )
    reason = caught.value.gap["reason"]
    assert "missing" in reason.lower()
    assert "price status" in reason.lower()


def test_planned_projection_ignores_an_unselected_expired_row(tmp_path):
    steps = _planned_steps(
        tmp_path,
        _source(columns=["Item", "Price", "Currency", "Price Status"]),
    )
    rows = _rows()
    rows[0]["Price Status"] = "Active"
    rows[1]["Price Status"] = "Active"
    rows.append({
        "__sheet_row": 11,
        "Item": "C-3",
        "Price": "99.00",
        "Currency": "USD",
        "Price Status": "Expired",
    })
    projected = _project(rows, steps["source-1"])
    assert [row["Item"] for row in projected] == ["A-1", "B-2"]
    result = _calculate(
        steps["calculate"]["inputs"],
        _context(_read_result(rows=projected)),
    )
    assert result["value"] == "29.00"


@pytest.mark.parametrize("status", ["Active", "CURRENT", "approved"])
def test_direct_price_status_allows_active_vocabulary(status):
    rows = _rows()
    for row in rows:
        row["Price Status"] = status
    result = _calculate(_inputs(), _context(_read_result(rows=rows)))
    assert result["value"] == "29.00"


@pytest.mark.parametrize("status", [
    "Expired", "inactive", "retired", "superseded", "pending", "", None,
])
def test_direct_price_status_holds_when_not_active(status):
    rows = _rows()
    rows[0]["Price Status"] = status
    rows[1]["Price Status"] = "Active"
    _run_error(inputs=_inputs(), context=_context(_read_result(rows=rows)))


def test_conflicting_direct_price_statuses_hold():
    rows = _rows()
    rows[0]["Price Status"] = "Active"
    rows[0]["Price State"] = "Expired"
    rows[1]["Price Status"] = "Active"
    _run_error(inputs=_inputs(), context=_context(_read_result(rows=rows)))


@pytest.mark.parametrize("status", [
    "inactive", "expired", "retired", "superseded",
])
def test_generic_status_blocks_known_negative_states(status):
    rows = _rows()
    rows[0]["Status"] = status
    rows[1]["Status"] = "Active"
    _run_error(inputs=_inputs(), context=_context(_read_result(rows=rows)))


@pytest.mark.parametrize("status", ["pending", "draft", "", None, "active"])
def test_generic_status_does_not_block_other_states(status):
    rows = _rows()
    for row in rows:
        row["Status"] = status
    result = _calculate(_inputs(), _context(_read_result(rows=rows)))
    assert result["value"] == "29.00"


@pytest.mark.parametrize("header", [
    "PriceStatus", "Price_Status", "Price-Status",
    "PriceState", "Price_State", "Price-State",
])
def test_price_status_header_separator_variants_are_recognized(header):
    rows = _rows()
    rows[0][header] = "Expired"
    rows[1][header] = "Active"
    _run_error(inputs=_inputs(), context=_context(_read_result(rows=rows)))


def test_plan_projects_price_status_and_explicit_price_date_headers(tmp_path):
    source = _source(columns=[
        "Item", "Price", "Currency", "PriceStatus", "price_state",
        "Price-Valid-Until", "PriceValidFrom", "Ship Date",
    ])
    steps = _planned_steps(tmp_path, source)
    assert steps["source-1"]["inputs"]["columns"] == [
        "Item", "Price", "Currency", "PriceStatus", "price_state",
        "Price-Valid-Until", "PriceValidFrom",
    ]
    assert steps["calculate"]["inputs"]["price_lookup"]["status_columns"] == [
        "PriceStatus", "price_state",
    ]
    assert steps["calculate"]["inputs"]["price_lookup"]["date_columns"] == [
        "Price-Valid-Until", "PriceValidFrom",
    ]


def test_planned_active_row_with_expired_date_holds_with_utc_evidence(tmp_path):
    steps = _planned_steps(
        tmp_path,
        _source(columns=[
            "Item", "Price", "Currency", "PriceStatus", "Price Valid Until",
        ]),
    )
    rows = _rows()
    rows[0].update({"PriceStatus": "Active", "Price Valid Until": "2001-01-01"})
    rows[1].update({"PriceStatus": "Active", "Price Valid Until": _utc_day(1)})
    projected = _project(rows, steps["source-1"])
    with pytest.raises(NeedsContext) as caught:
        _calculate(
            steps["calculate"]["inputs"],
            _context(_read_result(rows=projected)),
        )
    gap = caught.value.gap
    assert gap["concept"] == "verified_price_lookup"
    assert "A-1" in gap["reason"]
    assert "Price Valid Until" in gap["reason"]
    assert "2001-01-01" in gap["reason"]
    assert _utc_day() in gap["reason"]


def test_planned_price_dates_are_inclusive_of_the_utc_day(tmp_path):
    steps = _planned_steps(
        tmp_path,
        _source(columns=[
            "Item", "Price", "Currency",
            "Price Effective From", "Price Valid Until",
        ]),
    )
    rows = _rows()
    for row in rows:
        row["Price Effective From"] = _utc_day()
        row["Price Valid Until"] = _utc_day()
    projected = _project(rows, steps["source-1"])
    result = _calculate(
        steps["calculate"]["inputs"],
        _context(_read_result(rows=projected)),
    )
    assert result["value"] == "29.00"
    for row in result["rows"]:
        assert row["source_ref"]["evaluated_date"] == _utc_day()
        assert row["source_ref"]["valid_from"] == _utc_day()
        assert row["source_ref"]["valid_to"] == _utc_day()


def test_planned_excel_midnight_iso_dates_are_accepted(tmp_path):
    steps = _planned_steps(
        tmp_path,
        _source(columns=[
            "Item", "Price", "Currency", "Price Expiration Date",
        ]),
    )
    rows = _rows()
    rows[0]["Price Expiration Date"] = f"{_utc_day(1)}T00:00:00.000Z"
    rows[1]["Price Expiration Date"] = f"{_utc_day(1)}T00:00:00"
    projected = _project(rows, steps["source-1"])
    result = _calculate(
        steps["calculate"]["inputs"],
        _context(_read_result(rows=projected)),
    )
    assert result["value"] == "29.00"
    assert result["rows"][0]["source_ref"]["valid_to"] == _utc_day(1)


def test_planned_non_midnight_iso_datetime_is_malformed(tmp_path):
    steps = _planned_steps(
        tmp_path,
        _source(columns=[
            "Item", "Price", "Currency", "Price Expiration Date",
        ]),
    )
    rows = _rows()
    rows[0]["Price Expiration Date"] = f"{_utc_day(1)}T12:00:00"
    rows[1]["Price Expiration Date"] = _utc_day(1)
    projected = _project(rows, steps["source-1"])
    with pytest.raises(NeedsContext) as caught:
        _calculate(
            steps["calculate"]["inputs"],
            _context(_read_result(rows=projected)),
        )
    assert "malformed" in caught.value.gap["reason"].lower()


def test_planned_future_price_date_holds(tmp_path):
    steps = _planned_steps(
        tmp_path,
        _source(columns=[
            "Item", "Price", "Currency", "Price Effective From",
        ]),
    )
    rows = _rows()
    rows[0]["Price Effective From"] = _utc_day(1)
    rows[1]["Price Effective From"] = _utc_day(-1)
    projected = _project(rows, steps["source-1"])
    with pytest.raises(NeedsContext) as caught:
        _calculate(
            steps["calculate"]["inputs"],
            _context(_read_result(rows=projected)),
        )
    assert "future" in caught.value.gap["reason"]
    assert _utc_day(1) in caught.value.gap["reason"]


@pytest.mark.parametrize("value,match", [
    ("2001/01/01", "malformed"),
    ("", "blank"),
])
def test_planned_malformed_or_blank_price_date_holds(tmp_path, value, match):
    steps = _planned_steps(
        tmp_path,
        _source(columns=[
            "Item", "Price", "Currency", "Price Expiry Date",
        ]),
    )
    rows = _rows()
    rows[0]["Price Expiry Date"] = value
    rows[1]["Price Expiry Date"] = _utc_day()
    projected = _project(rows, steps["source-1"])
    with pytest.raises(NeedsContext) as caught:
        _calculate(
            steps["calculate"]["inputs"],
            _context(_read_result(rows=projected)),
        )
    assert match in caught.value.gap["reason"].lower()


def test_planned_declared_price_date_missing_from_read_holds(tmp_path):
    steps = _planned_steps(
        tmp_path,
        _source(columns=[
            "Item", "Price", "Currency", "Price Valid From",
        ]),
    )
    projected = _project(
        _rows(), steps["source-1"], ["Item", "Price", "Currency"])
    with pytest.raises(NeedsContext) as caught:
        _calculate(
            steps["calculate"]["inputs"],
            _context(_read_result(rows=projected)),
        )
    assert "missing" in caught.value.gap["reason"].lower()
    assert "Price Valid From" in caught.value.gap["reason"]


def test_planned_projection_ignores_an_unselected_expired_dated_row(tmp_path):
    steps = _planned_steps(
        tmp_path,
        _source(columns=[
            "Item", "Price", "Currency", "Price Valid Until",
        ]),
    )
    rows = _rows()
    for row in rows:
        row["Price Valid Until"] = _utc_day(1)
    rows.append({
        "__sheet_row": 11,
        "Item": "C-3",
        "Price": "99.00",
        "Currency": "USD",
        "Price Valid Until": "2001-01-01",
    })
    projected = _project(rows, steps["source-1"])
    assert [row["Item"] for row in projected] == ["A-1", "B-2"]
    result = _calculate(
        steps["calculate"]["inputs"],
        _context(_read_result(rows=projected)),
    )
    assert result["value"] == "29.00"


def test_conflicting_same_bound_price_dates_hold(tmp_path):
    steps = _planned_steps(
        tmp_path,
        _source(columns=[
            "Item", "Price", "Currency",
            "Price Valid From", "Price Effective From",
        ]),
    )
    rows = _rows()
    rows[0].update({
        "Price Valid From": "2001-01-01",
        "Price Effective From": "2002-01-01",
    })
    rows[1].update({
        "Price Valid From": "2001-01-01",
        "Price Effective From": "2001-01-01",
    })
    projected = _project(rows, steps["source-1"])
    with pytest.raises(NeedsContext) as caught:
        _calculate(
            steps["calculate"]["inputs"],
            _context(_read_result(rows=projected)),
        )
    reason = caught.value.gap["reason"]
    assert "conflicting" in reason.lower()
    assert "2001-01-01" in reason and "2002-01-01" in reason


def test_unrelated_dates_and_undated_rows_are_unchanged():
    rows = _rows()
    rows[0]["Ship Date"] = "2001-01-01"
    rows[0]["Price Valid Until"] = "2099-01-01"
    result = _calculate(_inputs(), _context(_read_result(rows=rows)))
    assert result["rows"][0]["source_ref"].get("valid_to") == "2099-01-01"
    assert "valid_to" not in result["rows"][1]["source_ref"]
    assert "evaluated_date" not in result["rows"][1]["source_ref"]
    assert result["value"] == "29.00"


@pytest.mark.parametrize("header,wrong", [
    ("Unit", "case"), ("UOM", "EA"), ("Unit of measure", ""),
    ("Selling_Unit", None), ("Price-Unit", "box"), ("Pack Size", 12),
    ("UnitsPerPack", True), ("Price basis", "cost"), ("price_basis", "list"),
])
def test_selected_selling_terms_must_match_before_pricing(tmp_path, header, wrong):
    steps = _planned_steps(tmp_path, _source(columns=["Item", "Price", "Currency", header]))
    rows = _rows()
    for row in rows:
        row[header] = "ea" if "unit" in header.lower() or header == "UOM" else "list"
    if header in ("Pack Size", "UnitsPerPack"):
        rows[0][header] = 1
    rows[1][header] = wrong
    with pytest.raises(NeedsContext) as caught:
        _calculate(steps["calculate"]["inputs"], _context(
            _read_result(rows=_project(rows, steps["source-1"]))))
    assert caught.value.gap["concept"] == "verified_price_lookup"
    assert caught.value.gap["affected_subjects"] == ["B-2"]


def test_selling_terms_keep_all_aliases_and_hold_on_missing_projected_field(tmp_path):
    terms = ["Unit", "Price Basis", "Pack Size", "UOM"]
    steps = _planned_steps(tmp_path, _source(columns=["Item", "Price", "Currency", *terms]))
    assert steps["source-1"]["inputs"]["columns"] == ["Item", "Price", "Currency", *terms]
    rows = _rows()
    for row, basis in zip(rows, ["LIST", "contract"]):
        row.update({"Unit": "ea", "Price Basis": basis, "Pack Size": "1.00", "UOM": "ea"})
    inputs = steps["calculate"]["inputs"]
    assert _calculate(inputs, _context(_read_result(rows=rows)))["value"] == "29.00"
    rows[1]["UOM"] = "case"
    with pytest.raises(NeedsContext):
        _calculate(inputs, _context(_read_result(rows=rows)))
    del rows[1]["UOM"]
    with pytest.raises(NeedsContext):
        _calculate(inputs, _context(_read_result(rows=rows)))


def test_selling_terms_apply_to_confirmed_currency_too():
    rows = _confirmation_rows()
    rows[0]["Pack Size"] = 10
    with pytest.raises(NeedsContext):
        _calculate(_confirmation_inputs(), _context(_read_result(rows=rows)))
