from io import BytesIO

import pytest
from openpyxl import Workbook

from core.assignment_executor import NeedsContext
from core.assignment_formula_evidence import workbook_formula_evidence
from core.assignment_quote import _guard_reviewed_freight_component_overlap


def _xlsx(cells):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sheet1"
    for coordinate, value in cells.items():
        sheet[coordinate] = value
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _proof_for_freight(cells):
    content = _xlsx(cells)
    return workbook_formula_evidence(
        content, "Sheet1", 2, 2, "rev-1")


def _source_result(proof, schema, row):
    return {
        "schema": [{"column": name} for name in schema],
        "rows": [row],
        "verification": {
            "resource_id": "res-1",
            "version": "rev-1",
            "sheet": "Sheet1",
            "status": "verified",
        },
        "formula_proof": proof,
    }


def _guidance():
    return {
        "amount": "40",
        "currency": "USD",
        "lesson_id": "freight-lesson",
        "lesson_revision": "r1",
        "source_step_id": "source",
        "resource_id": "res-1",
        "workbook_revision": "rev-1",
    }


def _line_item():
    return {
        "item_id": "SKU1",
        "quantity": "1",
        "unit": "each",
        "pack_size": "1",
        "price_basis": "list",
        "unit_price": "140",
        "currency": "USD",
    }


def _mapped_assignment(source_result):
    return {
        "steps": [
            {
                "step_id": "source",
                "adapter": "dataset.read",
                "status": "applied",
                "result": source_result,
            },
            {
                "step_id": "quote-lines",
                "adapter": "quote.lines_from_rows",
                "status": "applied",
                "inputs": {
                    "rows": "${source.rows}",
                    "columns": {
                        "item_id": "Item",
                        "unit_price": "Price",
                    },
                    "source_identity": {
                        "resource_id": "res-1",
                        "version": "rev-1",
                    },
                },
            },
            {
                "step_id": "quote-total",
                "adapter": "quote.calculate",
                "status": "pending",
                "inputs": {
                    "line_items": "${quote-lines.line_items}",
                    "currency": "USD",
                    "freight": "40",
                    "term_receipt": {"marker": "receipt"},
                },
            },
        ],
    }


def _guarded_runs(assignment, merged_inputs, line_items):
    context = {
        "assignment": assignment,
        "step": {"step_id": "quote-total"},
    }
    inputs = dict(merged_inputs)
    _guard_reviewed_freight_component_overlap(
        guidance=_guidance(),
        assignment=assignment,
        context=context,
        inputs=inputs,
        merged_inputs=merged_inputs,
        line_items=line_items,
    )


def test_same_row_formula_dependents_include_nested_sum_and_indirect_chain():
    proof = _proof_for_freight({
        "A2": 100,
        "B2": "=20+20",
        "C2": "=SUM(A2,SUM(B2:B2))",
        "D2": "=C2*2",
    })
    dependents = proof["same_row_formula_dependents"]
    by_cell = {entry["cell"]: entry for entry in dependents}
    assert by_cell["C2"]["status"] == "dependent"
    assert by_cell["D2"]["status"] == "dependent"
    for entry in dependents:
        assert set(entry) == {"sheet", "cell", "status"}
        assert "value" not in entry
        assert "formula" not in entry


def test_incomplete_same_row_formula_is_unresolved_not_independent():
    proof = _proof_for_freight({
        "A2": 100,
        "B2": "=20+20",
        "C2": "=Z99+B2",
    })
    by_cell = {
        entry["cell"]: entry
        for entry in proof["same_row_formula_dependents"]
    }
    assert by_cell["C2"]["status"] == "unresolved"


def test_mapped_quote_component_overlap_requires_business_decision():
    proof = _proof_for_freight({
        "A2": 100,
        "B2": "=20+20",
        "C2": "=SUM(A2,SUM(B2:B2))",
    })
    source_result = _source_result(
        proof,
        ["Item", "Freight", "Price"],
        {
            "__sheet_row": 2,
            "Item": "SKU1",
            "Freight": 40,
            "Price": 140,
        },
    )
    with pytest.raises(NeedsContext) as caught:
        _guarded_runs(
            _mapped_assignment(source_result),
            {"currency": "USD", "freight": "40",
             "term_receipt": {"marker": "receipt"}},
            [_line_item()],
        )
    gap = caught.value.gap
    assert gap["kind"] == "business_decision"
    assert gap["concept"] == "quote_component_overlap"
    assert "Sheet1!B2" in gap["question"]
    assert "Sheet1!C2" in gap["question"]
    assert "include" in gap["question"].lower()
    assert "separate" in gap["question"].lower()
    evidence = gap["evidence"]
    assert evidence["freight_cell"] == "Sheet1!B2"
    assert evidence["price_cell"] == "Sheet1!C2"
    assert any(
        entry["cell"] == "C2" and entry["status"] == "dependent"
        for entry in evidence["same_row_formula_dependents"]
    )


def test_catalog_price_lookup_overlap_requires_business_decision():
    proof = _proof_for_freight({
        "A2": 100,
        "B2": "=20+20",
        "C2": "=SUM(A2,SUM(B2:B2))",
    })
    source_result = _source_result(
        proof,
        ["Item", "Freight", "Price"],
        {
            "__sheet_row": 2,
            "Item": "SKU1",
            "Freight": 40,
            "Price": 140,
        },
    )
    assignment = {
        "steps": [{
            "step_id": "source",
            "adapter": "dataset.read",
            "status": "applied",
            "result": source_result,
        }],
    }
    merged_inputs = {
        "line_items": [_line_item()],
        "price_lookup": {
            "item_column": "Item",
            "price_column": "Price",
            "resource_id": "res-1",
            "source_version": "rev-1",
        },
        "source_binding": {
            "resource_id": "res-1",
            "source_version": "rev-1",
            "sheet": "Sheet1",
        },
        "currency": "USD",
        "freight": "40",
    }
    with pytest.raises(NeedsContext) as caught:
        _guarded_runs(assignment, merged_inputs, [_line_item()])
    gap = caught.value.gap
    assert gap["kind"] == "business_decision"
    assert "Sheet1!B2" in gap["question"]
    assert "Sheet1!C2" in gap["question"]
    assert gap["evidence"]["price_cell"] == "Sheet1!C2"


def test_unrelated_charge_in_price_formula_is_not_flagged():
    proof = _proof_for_freight({
        "A2": 100,
        "B2": "=20+20",
        "C2": "=5*2",
        "D2": "=SUM(A2,C2)",
    })
    source_result = _source_result(
        proof,
        ["Item", "Freight", "Charge", "Price"],
        {
            "__sheet_row": 2,
            "Item": "SKU1",
            "Freight": 40,
            "Charge": 10,
            "Price": 110,
        },
    )
    _guarded_runs(
        _mapped_assignment(source_result),
        {"currency": "USD", "freight": "40",
         "term_receipt": {"marker": "receipt"}},
        [_line_item()],
    )


def test_literal_price_and_incomplete_other_price_fail_closed_only_when_relevant():
    literal_proof = _proof_for_freight({
        "A2": 100,
        "B2": "=20+20",
        "C2": 150,
    })
    literal_source = _source_result(
        literal_proof,
        ["Item", "Freight", "Price"],
        {
            "__sheet_row": 2,
            "Item": "SKU1",
            "Freight": 40,
            "Price": 150,
        },
    )
    _guarded_runs(
        _mapped_assignment(literal_source),
        {"currency": "USD", "freight": "40",
         "term_receipt": {"marker": "receipt"}},
        [_line_item()],
    )

    incomplete_proof = _proof_for_freight({
        "A2": 100,
        "B2": "=20+20",
        "C2": "=Z99+B2",
    })
    incomplete_source = _source_result(
        incomplete_proof,
        ["Item", "Freight", "Price"],
        {
            "__sheet_row": 2,
            "Item": "SKU1",
            "Freight": 40,
            "Price": 140,
        },
    )
    with pytest.raises(NeedsContext) as caught:
        _guarded_runs(
            _mapped_assignment(incomplete_source),
            {"currency": "USD", "freight": "40",
             "term_receipt": {"marker": "receipt"}},
            [_line_item()],
        )
    assert caught.value.gap["evidence"]["price_cell_status"] == "unresolved"
    assert "Sheet1!B2" in caught.value.gap["question"]
    assert "Sheet1!C2" in caught.value.gap["question"]


def test_price_cell_same_as_freight_is_flagged():
    proof = _proof_for_freight({
        "A2": 100,
        "B2": "=20+20",
    })
    source_result = _source_result(
        proof,
        ["Item", "Freight"],
        {
            "__sheet_row": 2,
            "Item": "SKU1",
            "Freight": 40,
        },
    )
    assignment = _mapped_assignment(source_result)
    assignment["steps"][1]["inputs"]["columns"]["unit_price"] = "Freight"
    with pytest.raises(NeedsContext) as caught:
        _guarded_runs(
            assignment,
            {"currency": "USD", "freight": "40",
             "term_receipt": {"marker": "receipt"}},
            [_line_item()],
        )
    gap = caught.value.gap
    assert gap["evidence"]["price_cell_status"] == "same_cell"
    assert "Sheet1!B2" in gap["question"]
