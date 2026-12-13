"""Row-scope projection tests for applied dataset aggregates."""
import pytest

from core.assignment_plan import assignment_projection
from core.assignment_executor import (
    _compose_evidence_content,
    _document_columns,
)

_MISSING = object()


def _document_text(rows):
    return _compose_evidence_content(
        "document",
        {"title": "Training counts"},
        {
            "objective": "Training counts",
            "previous_results": {
                "step-training-counts": {
                    "rows": rows,
                    "selected_count": len(rows),
                    "source": {
                        "file_name": "training.xlsx",
                        "sheet": "Attendance",
                    },
                },
            },
        },
    )


def _presentation_text(rows):
    return _compose_evidence_content(
        "presentation",
        {"title": "Training counts"},
        {
            "objective": "Training counts",
            "previous_results": {
                "step-training-counts": {
                    "rows": rows,
                    "selected_count": len(rows),
                    "source": {
                        "file_name": "training.xlsx",
                        "sheet": "Attendance",
                    },
                },
            },
        },
    )


def _aggregate_step(
    *,
    status="applied",
    adapter="dataset.aggregate",
    filters=_MISSING,
    selected_count=3,
    result=None,
):
    step_result = dict(result or {})
    if selected_count is not _MISSING:
        step_result["selected_count"] = selected_count
    inputs = {}
    if filters is not _MISSING:
        inputs["filters"] = filters
    return {
        "step_id": "step-aggregate",
        "status": status,
        "adapter": adapter,
        "inputs": inputs,
        "result": step_result,
    }


def _projected_step(step):
    projection = assignment_projection({"steps": [step]})
    return projection["steps"][0]


def test_zero_selected_count_is_projected_without_private_material():
    secret = "private-EMEA"
    step = _aggregate_step(
        filters=[
            {"column": "region", "operator": "eq", "value": secret},
        ],
        selected_count=0,
        result={
            "summary": "no rows",
            "value": 987654,
            "records": [{"region": secret}],
        },
    )

    row_scope = _projected_step(step)["row_scope"]

    assert row_scope == {"column": "region", "selected_count": 0}
    assert set(row_scope) == {"column", "selected_count"}
    assert secret not in repr(row_scope)
    assert "records" not in row_scope
    assert "value" not in row_scope
    assert "filter" not in row_scope


@pytest.mark.parametrize(
    "filters",
    [
        [],
        [
            {"column": "region", "operator": "eq", "value": "EMEA"},
            {"column": "status", "operator": "eq", "value": "won"},
        ],
        [{"column": "region", "operator": "gt", "value": 1}],
        [{"column": "region", "operator": "EQ", "value": "EMEA"}],
        [{"column": "region", "operator": "", "value": "EMEA"}],
        [{"column": "region", "value": "EMEA"}],
        [{"column": "region", "operator": "eq"}],
        [{"column": "__sheet_row", "operator": "eq", "value": 1}],
        [{"column": "", "operator": "eq", "value": 1}],
        [{"column": 12, "operator": "eq", "value": 1}],
        "region=EMEA",
        {"column": "region", "operator": "eq", "value": "EMEA"},
    ],
)
def test_malformed_or_multiple_filters_do_not_produce_row_scope(filters):
    assert "row_scope" not in _projected_step(
        _aggregate_step(filters=filters))


@pytest.mark.parametrize(
    "selected_count",
    [_MISSING, None, -1, True, False, 1.5, "3"],
)
def test_invalid_selected_count_does_not_produce_row_scope(selected_count):
    assert "row_scope" not in _projected_step(
        _aggregate_step(
            filters=[{"column": "region", "operator": "eq", "value": "EMEA"}],
            selected_count=selected_count,
        ))


@pytest.mark.parametrize(
    "step",
    [
        _aggregate_step(
            status="running",
            filters=[{"column": "region", "operator": "eq", "value": "EMEA"}],
        ),
        _aggregate_step(
            adapter="dataset.other",
            filters=[{"column": "region", "operator": "eq", "value": "EMEA"}],
        ),
    ],
)
def test_row_scope_is_limited_to_applied_aggregate_steps(step):
    assert "row_scope" not in _projected_step(step)


@pytest.mark.parametrize(
    "filters",
    [
        [{"column": "region", "op": "eq", "value": "EMEA"}],
        [{"column": "region", "comparison": "eq", "value": "EMEA"}],
        [{"column": "region", "predicate": "eq", "value": "EMEA"}],
        [{"column": "region", "eq": "EMEA"}],
    ],
)
def test_operator_aliases_are_ignored(filters):
    assert "row_scope" not in _projected_step(
        _aggregate_step(filters=filters))


def test_result_side_filters_do_not_fallback():
    secret = "private-value"
    step = _aggregate_step(
        filters=_MISSING,
        selected_count=2,
        result={
            "filters": [
                {"column": "segment", "operator": "eq", "value": secret},
            ],
            "filter": {"column": "segment", "operator": "eq", "value": secret},
            "records": [{"segment": secret}, {"segment": secret}],
        },
    )

    assert "row_scope" not in _projected_step(step)


def test_result_side_filters_do_not_override_inputs():
    step = _aggregate_step(
        filters=[{"column": "region", "operator": "eq", "value": "EMEA"}],
        selected_count=2,
        result={
            "filters": [
                {"column": "segment", "operator": "eq", "value": "private"},
            ],
        },
    )

    row_scope = _projected_step(step)["row_scope"]

    assert row_scope == {"column": "region", "selected_count": 2}
    assert "segment" not in repr(row_scope)


def test_document_columns_scan_all_retained_rows_and_omit_blanks():
    rows = [
        {
            "__sheet_row": 2,
            "description": "Widget",
            "currency": "",
            "value_cell": "   ",
            "discount": None,
        },
        {
            "__sheet_row": 3,
            "description": "Gadget",
            "currency": "USD",
        },
    ]

    assert _document_columns(rows) == ["description", "currency"]


def test_document_columns_keep_numeric_zero_and_false():
    rows = [
        {
            "__sheet_row": 2,
            "quantity": 0,
            "active": False,
            "currency": "",
            "value_cell": "  ",
        },
    ]

    assert _document_columns(rows) == ["quantity", "active"]


def test_document_table_renders_zero_and_false():
    text = _document_text([
        {"__sheet_row": 2, "quantity": 0, "active": False},
    ])

    assert "| Row | Qty | active |" in text
    assert "| 2 | 0 | False |" in text


def test_document_table_keeps_currency_populated_in_a_later_row():
    text = _document_text([
        {"__sheet_row": 2, "description": "Widget", "currency": ""},
        {"__sheet_row": 3, "description": "Gadget", "currency": "USD"},
    ])

    assert "| Row | Description | Currency |" in text
    assert "| 3 | Gadget | USD |" in text


def test_document_table_uses_aggregate_source_row_without_duplicate_row():
    text = _document_text([
        {"row": 7, "value_cell": "Widget", "currency": ""},
    ])

    assert "| row | value_cell |" in text
    assert "| 7 | Widget |" in text
    assert "| Row | value_cell | row |" not in text


def test_document_table_preserves_ordinary_custom_row_fields():
    text = _document_text([
        {"row": "north", "quantity": 0, "currency": "USD"},
    ])

    assert "| Qty | Currency | row |" in text
    assert "| 0 | USD | north |" in text


def test_numbered_row_is_visible_on_slides():
    text = _presentation_text([
        {"row": 7, "value_cell": "Widget"},
    ])

    assert "row: 7" in text


@pytest.mark.parametrize("kind", ["document", "presentation"])
@pytest.mark.parametrize("n", [0, 1, 3])
def test_audit_renders_row_scope_count_without_filter_value(kind, n):
    step = _aggregate_step(
        filters=[{"column": "Status", "operator": "eq", "value": "PRIVATE"}],
        selected_count=n,
        result={"operation": "count", "measure": "rows", "unit": "rows",
                "value": str(n), "subtotals": {}},
    )
    context = {
        "assignment": {"steps": [step]},
        "previous_results": {step["step_id"]: step["result"]},
    }

    text = _compose_evidence_content(kind, {}, context)

    noun = "row" if n == 1 else "rows"
    assert "- Calculation step: step-aggregate" in text
    assert f"- Exact match on Status · {n} matching {noun}." in text
    assert "PRIVATE" not in text


@pytest.mark.parametrize("kind", ["document", "presentation"])
def test_audit_omits_unrelated_steps_and_ignores_malformed_filters(kind):
    counted = _aggregate_step(
        filters=[{"column": "Status", "operator": "eq", "value": "PRIVATE"}],
        selected_count=1,
        result={"operation": "count", "measure": "rows", "unit": "rows",
                "value": "1", "subtotals": {}},
    )
    unrelated = _aggregate_step(
        filters=[{"column": "Region", "operator": "eq", "value": "EMEA"}],
        selected_count=2,
        result={"operation": "count", "measure": "rows", "unit": "rows",
                "value": "2", "subtotals": {}},
    )
    unrelated["step_id"] = "step-unrelated"
    malformed = _aggregate_step(
        filters=[{"column": "Status", "operator": "contains",
                  "value": "PRIVATE"}],
        selected_count=1,
        result={"operation": "count", "measure": "rows", "unit": "rows",
                "value": "1", "subtotals": {}},
    )
    malformed["step_id"] = "step-malformed"
    context = {
        "assignment": {"steps": [counted, unrelated, malformed]},
        "previous_results": {
            counted["step_id"]: counted["result"],
            malformed["step_id"]: malformed["result"],
        },
    }

    text = _compose_evidence_content(kind, {}, context)

    assert text.count("- Exact match on") == 1
    assert "- Exact match on Status · 1 matching row." in text
    assert "Region" not in text
    assert "PRIVATE" not in text


def _step(operation="sum", bindings=None, evidence=None, status="applied",
          selected_count=None, result=None, **inputs):
    bindings, evidence = bindings or [], evidence or []
    if selected_count is None:
        selected_count = sum(e["selected_count"] for e in evidence)
    step = _aggregate_step(
        status=status, selected_count=selected_count,
        result={"operation": operation, "evidence": evidence, **(result or {})},
    )
    step["inputs"].update(operation=operation, resource_bindings=bindings, **inputs)
    return step


def _binding(rid="r1", sheet="Usage", version="v1"):
    return {"resource_id": rid, "sheet": sheet, "source_version": version}


def _evidence(rid="r1", sheet="Usage", version="v1", operation="sum", count=2):
    return {"kind": "connected_aggregate", "resource_id": rid, "sheet": sheet,
            "source_version": version, "operation": operation, "selected_count": count}


def test_single_aggregate_proof():
    step = _step(bindings=[_binding()], evidence=[_evidence()],
                 result={"source_version": "v1"})
    assert _projected_step(step)["aggregate_proof"] == {
        "operation": "sum",
        "sources": [{"sheet": "Usage", "version": "v1", "selected_count": 2}],
    }


def test_two_sheets_keep_zero_and_one():
    step = _step(
        bindings=[_binding("r1", "Usage", "v1"), _binding("r2", "Billing", "v2")],
        evidence=[_evidence("r1", "Usage", "v1", count=0),
                  _evidence("r2", "Billing", "v2", count=1)],
        result={"source_version": ""},
    )
    assert _projected_step(step)["aggregate_proof"]["sources"] == [
        {"sheet": "Usage", "version": "v1", "selected_count": 0},
        {"sheet": "Billing", "version": "v2", "selected_count": 1},
    ]


def test_version_mismatch_is_hidden():
    assert "aggregate_proof" not in _projected_step(
        _step(bindings=[_binding()], evidence=[_evidence()],
              result={"source_version": "v2"}))
    assert "aggregate_proof" not in _projected_step(
        _step(bindings=[_binding(version="v2")], evidence=[_evidence()],
              result={"source_version": "v1"}))


def test_inconsistent_count_is_hidden():
    step = _step(bindings=[_binding()], evidence=[_evidence(count=3)],
                 selected_count=2)
    assert "aggregate_proof" not in _projected_step(step)


def test_duplicate_identity_is_hidden():
    step = _step(bindings=[_binding(), _binding()],
                 evidence=[_evidence(count=2), _evidence(count=2)],
                 selected_count=4)
    assert "aggregate_proof" not in _projected_step(step)


def test_waiting_is_hidden():
    step = _step(bindings=[_binding()], evidence=[_evidence()], status="waiting")
    assert "aggregate_proof" not in _projected_step(step)


def test_extra_keys_are_hidden():
    step = _step(
        bindings=[_binding()], evidence=[_evidence()],
        result={"source_version": "v1", "unit": "kWh",
                "raw_rows": [[1]], "path": "/x"},
        measurement_unit="kWh", unit_column="Unit",
        filters={"region": "EU"},
    )
    assert _projected_step(step)["aggregate_proof"] == {
        "operation": "sum",
        "sources": [{"sheet": "Usage", "version": "v1", "selected_count": 2}],
        "unit_column": "Unit",
    }


def test_unit_column_requires_agreement():
    step = _step(bindings=[_binding()], evidence=[_evidence()],
                 result={"source_version": "v1", "unit": "kg"},
                 measurement_unit="kWh", unit_column="Unit")
    assert "unit_column" not in _projected_step(step)["aggregate_proof"]
