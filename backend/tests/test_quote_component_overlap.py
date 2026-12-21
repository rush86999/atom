import asyncio
from io import BytesIO

import pytest
from openpyxl import Workbook

from core.assignment_executor import (
    NeedsContext,
    _paired_quote_estimated_freight,
)
from core.assignment_formula_evidence import workbook_formula_evidence
from core import assignment_quote
from core.assignment_quote import (
    QuoteInputError,
    _guard_reviewed_freight_component_overlap,
    _parse_quote_component_overlap_answer,
    _quote_calculate,
    _quote_component_overlap_decision,
    validate_quote_component_overlap_answer,
)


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


def _patch_quote_terms(monkeypatch):
    def fake_validate(
            receipt, currency, freight, tax, validation_context=None, *,
            gross_margin=None, freight_guidance_out=None):
        if freight_guidance_out is not None:
            freight_guidance_out["refs"] = [{"kind": "reviewed_formula"}]
        return receipt

    monkeypatch.setattr(
        assignment_quote, "_validate_term_receipt", fake_validate)
    monkeypatch.setattr(
        assignment_quote, "_reviewed_freight_guidance",
        lambda refs, amount, currency: {
            "amount": amount,
            "currency": currency,
            "lesson_id": "freight-lesson",
            "lesson_revision": "r1",
            "source_step_id": "source",
            "resource_id": "res-1",
            "workbook_revision": "rev-1",
            "freight_status": "estimate",
        })


def _overlap_fixture(monkeypatch):
    _patch_quote_terms(monkeypatch)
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
    assignment = _mapped_assignment(source_result)
    assignment["assignment_id"] = "asg-1"
    step = assignment["steps"][2]
    step["inputs"]["tax"] = {"basis": "rate", "rate": "0.1"}
    context = {
        "run_id": "run-1",
        "assignment_id": "asg-1",
        "assignment": assignment,
        "step": step,
        "provenance": {
            "started_from": "employee_objective",
            "requester_id": "alice",
        },
        "task_revision": {"authorization": "approved"},
    }
    inputs = {
        "line_items": [_line_item()],
        "currency": "USD",
        "freight": "40",
        "tax": {"basis": "rate", "rate": "0.1"},
        "term_receipt": {"marker": "receipt"},
    }
    with pytest.raises(NeedsContext) as caught:
        asyncio.run(_quote_calculate(inputs, context))
    return context, inputs, caught.value.gap


def test_overlap_gap_binds_exact_identity_and_lists_exact_choices(monkeypatch):
    _context, _inputs, gap = _overlap_fixture(monkeypatch)
    payload = gap["inputs"]
    assert payload["answer_contract"] == (
        "guided_quote_component_overlap_choice_v1")
    binding = payload["quote_component_overlap"]
    assert binding["step_id"] == "quote-total"
    assert binding["run_id"] == "run-1"
    assert binding["assignment_id"] == "asg-1"
    assert binding["currency"] == "USD"
    assert binding["source_step_id"] == "source"
    assert binding["resource_id"] == "res-1"
    assert binding["workbook_revision"] == "rev-1"
    assert binding["lesson_id"] == "freight-lesson"
    assert binding["lesson_revision"] == "r1"
    assert binding["amount"] == "40.00"
    assert binding["freight_cell"] == "Sheet1!B2"
    assert binding["price_cell"] == "Sheet1!C2"
    assert binding["formula_proof_hash"]
    assert "'included'" in gap["question"]
    assert "'separate'" in gap["question"]


def test_overlap_choice_and_binding_are_exact(monkeypatch):
    for value in (
            "", "include", "separate please", "included 40 USD", "40 USD",
            "INCLUDED"):
        with pytest.raises(QuoteInputError):
            _parse_quote_component_overlap_answer(value)
    assert _parse_quote_component_overlap_answer(" included ") == "included"
    assert _parse_quote_component_overlap_answer("separate") == "separate"
    _context, _inputs, gap = _overlap_fixture(monkeypatch)
    binding = gap["inputs"]["quote_component_overlap"]
    resolved = {
        "status": "resolved",
        "concept": "quote_component_overlap",
        "step_id": "quote-total",
        "question_id": "q-overlap",
        "resolution": "included [by alice]",
        "resolution_value": "included",
        "resolved_by": "alice",
        "inputs": gap["inputs"],
    }
    context = {
        "resolved_gaps": [resolved],
        "provenance": {"requester_id": "alice"},
        "task_revision": {"authorization": "approved"},
    }
    decision = _quote_component_overlap_decision(binding, context)
    assert decision["decision"] == "included"
    assert decision["actor"] == "alice"
    assert decision["question_id"] == "q-overlap"
    for key in (
            "step_id", "run_id", "assignment_id", "currency",
            "inputs_hash", "source_step_id", "resource_id",
            "workbook_revision", "lesson_id", "lesson_revision", "amount",
            "price_cell", "freight_cell", "price_status",
            "formula_proof_hash"):
        stale = dict(binding)
        stale[key] = "stale"
        assert _quote_component_overlap_decision(
            stale, {"resolved_gaps": [resolved]}) is None
    assert _quote_component_overlap_decision(binding, {
        "resolved_gaps": [resolved],
        "provenance": {"requester_id": "bob"},
    }) is None
    assert _quote_component_overlap_decision(binding, {
        "resolved_gaps": [resolved],
        "task_revision": {"authorization": "cancelled"},
    }) is None
    assert _quote_component_overlap_decision(binding, {
        "resolved_gaps": [dict(resolved, resolution_value="40 USD")],
    }) is None


def test_overlap_included_and_separate_recalculate_once(monkeypatch):
    context, inputs, gap = _overlap_fixture(monkeypatch)
    for choice, freight, total, added in (
            ("included", "0.00", "154.00", "0.00"),
            ("separate", "40.00", "194.00", "40.00")):
        resolved_context = dict(context)
        resolved_context["resolved_gaps"] = [{
            "status": "resolved",
            "concept": "quote_component_overlap",
            "step_id": "quote-total",
            "question_id": "q-overlap",
            "resolution": f"{choice} [by alice]",
            "resolution_value": choice,
            "resolved_by": "alice",
            "inputs": gap["inputs"],
        }]
        result = asyncio.run(_quote_calculate(inputs, resolved_context))
        receipt = result["calculation_receipt"]
        assert receipt["freight"] == freight
        assert receipt["subtotal"] == "140.00"
        assert receipt["tax"]["amount"] == "14.00"
        assert receipt["total"] == total
        assert result["value"] == total
        assert result["term_receipt"] == {"marker": "receipt"}
        guidance = result["freight_guidance_receipt"]
        assert guidance["decision"] == choice
        assert guidance["actor"] == "alice"
        assert guidance["question_id"] == "q-overlap"
        assert guidance["price_cell"] == "Sheet1!C2"
        assert guidance["freight_cell"] == "Sheet1!B2"
        assert guidance["workbook_revision"] == "rev-1"
        assert guidance["amount"] == "40.00"
        assert guidance["original_amount"] == "40.00"
        assert guidance["amount_added"] == added
        if choice == "included":
            assert _paired_quote_estimated_freight(result) is None
        else:
            assert _paired_quote_estimated_freight(result) == (
                "40.00", "USD")
        again = asyncio.run(_quote_calculate(inputs, resolved_context))
        assert again["value"] == total


def _patch_manual_quote_terms(monkeypatch):
    def fake_validate(
            receipt, currency, freight, tax, validation_context=None, *,
            gross_margin=None, freight_guidance_out=None):
        if freight_guidance_out is not None:
            freight_guidance_out["refs"] = []
        return receipt

    monkeypatch.setattr(
        assignment_quote, "_validate_term_receipt", fake_validate)
    monkeypatch.setattr(
        assignment_quote, "_reviewed_freight_guidance",
        lambda refs, amount, currency: None)


def _manual_catalog_fixture(
        monkeypatch, *, cells=None, freight="40",
        schema=None, row=None, include_proof=True):
    _patch_manual_quote_terms(monkeypatch)
    monkeypatch.setattr(
        assignment_quote, "_apply_verified_price_lookup",
        lambda inputs, context: [_line_item()])
    proof = _proof_for_freight(cells or {
        "A2": 100,
        "B2": "=20+20",
        "C2": "=SUM(A2,SUM(B2:B2))",
    })
    schema = schema or ["Item", "Freight", "Price"]
    row = row or {
        "__sheet_row": 2,
        "Item": "SKU1",
        "Freight": 40,
        "Price": 140,
    }
    source_result = _source_result(proof, schema, row)
    source_result.update({
        "truncated": False,
        "coverage": {"complete": True},
        "matched_count": 1,
    })
    if not include_proof:
        source_result.pop("formula_proof", None)
    price_lookup = {
        "item_column": "Item",
        "price_column": "Price",
        "resource_id": "res-1",
        "source_version": "rev-1",
        "confirmed_price_currency": "USD",
    }
    source_binding = {
        "resource_id": "res-1",
        "source_version": "rev-1",
        "sheet": "Sheet1",
    }
    tax = {"basis": "rate", "rate": "0.1"}
    assignment = {
        "assignment_id": "asg-manual",
        "steps": [
            {
                "step_id": "source",
                "adapter": "dataset.read",
                "status": "applied",
                "result": source_result,
            },
            {
                "step_id": "quote-total",
                "adapter": "quote.calculate",
                "status": "pending",
                "inputs": {
                    "line_items": [_line_item()],
                    "currency": "USD",
                    "freight": freight,
                    "tax": tax,
                    "term_receipt": {"marker": "manual-receipt"},
                    "price_lookup": price_lookup,
                    "source_binding": source_binding,
                },
            },
        ],
    }
    step = assignment["steps"][1]
    context = {
        "run_id": "run-1",
        "assignment_id": "asg-manual",
        "assignment": assignment,
        "step": step,
        "provenance": {
            "started_from": "employee_objective",
            "requester_id": "alice",
        },
        "task_revision": {"authorization": "approved"},
    }
    inputs = {
        "line_items": [_line_item()],
        "currency": "USD",
        "freight": freight,
        "tax": tax,
        "term_receipt": {"marker": "manual-receipt"},
        "price_lookup": price_lookup,
        "source_binding": source_binding,
    }
    return context, inputs


def test_manual_catalog_freight_overlap_requires_business_decision(monkeypatch):
    context, inputs = _manual_catalog_fixture(monkeypatch)
    with pytest.raises(NeedsContext) as caught:
        asyncio.run(_quote_calculate(inputs, context))
    gap = caught.value.gap
    assert gap["concept"] == "quote_component_overlap"
    assert gap["kind"] == "business_decision"
    binding = gap["inputs"]["quote_component_overlap"]
    assert binding["price_cell"] == "Sheet1!C2"
    assert binding["freight_cell"] == "Sheet1!B2"
    assert binding["price_status"] == "dependent"
    assert binding["amount"] == "40.00"
    assert binding["currency"] == "USD"
    assert binding["source_step_id"] == "source"
    assert binding["resource_id"] == "res-1"
    assert binding["workbook_revision"] == "rev-1"
    assert binding["lesson_id"] == ""
    assert binding["lesson_revision"] == ""
    assert binding["freight_status"] == ""
    assert "include" in gap["question"].lower()
    assert "separate" in gap["question"].lower()


def test_manual_catalog_overlap_choice_recalculates_and_binds(monkeypatch):
    context, inputs = _manual_catalog_fixture(monkeypatch)
    with pytest.raises(NeedsContext) as caught:
        asyncio.run(_quote_calculate(inputs, context))
    gap = caught.value.gap
    binding = gap["inputs"]["quote_component_overlap"]
    record = {"assignment": context["assignment"], "run_id": "run-1"}
    for choice, freight, total, added in (
            ("included", "0.00", "154.00", "0.00"),
            ("separate", "40.00", "194.00", "40.00")):
        resolved_context = dict(context)
        resolved_context["resolved_gaps"] = [{
            "status": "resolved",
            "concept": "quote_component_overlap",
            "step_id": "quote-total",
            "question_id": "q-manual-overlap",
            "resolution": f"{choice} [by alice]",
            "resolution_value": choice,
            "resolved_by": "alice",
            "inputs": gap["inputs"],
        }]
        result = asyncio.run(_quote_calculate(inputs, resolved_context))
        receipt = result["calculation_receipt"]
        assert receipt["freight"] == freight
        assert receipt["subtotal"] == "140.00"
        assert receipt["total"] == total
        assert result["term_receipt"] == {"marker": "manual-receipt"}
        assert "source_refs" not in result["term_receipt"]
        guidance = result["freight_guidance_receipt"]
        assert guidance["decision"] == choice
        assert guidance["actor"] == "alice"
        assert guidance["lesson_id"] == ""
        assert guidance["lesson_revision"] == ""
        assert guidance["original_amount"] == "40.00"
        assert guidance["amount_added"] == added
        assert guidance["price_cell"] == "Sheet1!C2"
        assert guidance["freight_cell"] == "Sheet1!B2"
        assert validate_quote_component_overlap_answer(
            record, gap, context["step"], choice, "run-1") == choice
        stale_gap = {
            "inputs": dict(gap["inputs"], quote_component_overlap=dict(
                binding, amount="41.00")),
        }
        with pytest.raises(QuoteInputError):
            validate_quote_component_overlap_answer(
                record, stale_gap, context["step"], choice, "run-1")


def test_manual_catalog_overlap_does_not_infer_from_equal_amount(monkeypatch):
    context, inputs = _manual_catalog_fixture(
        monkeypatch,
        cells={"A2": 100, "B2": "=20+20", "C2": "=SUM(A2,B2)"},
        freight="55",
        row={
            "__sheet_row": 2,
            "Item": "SKU1",
            "Freight": 40,
            "Price": 140,
        },
    )
    with pytest.raises(NeedsContext) as caught:
        asyncio.run(_quote_calculate(inputs, context))
    gap = caught.value.gap
    binding = gap["inputs"]["quote_component_overlap"]
    assert binding["amount"] == "55.00"
    assert binding["price_status"] == "dependent"
    resolved_context = dict(context)
    resolved_context["resolved_gaps"] = [{
        "status": "resolved",
        "concept": "quote_component_overlap",
        "step_id": "quote-total",
        "question_id": "q-manual-55",
        "resolution": "separate [by alice]",
        "resolution_value": "separate",
        "resolved_by": "alice",
        "inputs": gap["inputs"],
    }]
    result = asyncio.run(_quote_calculate(inputs, resolved_context))
    assert result["calculation_receipt"]["freight"] == "55.00"
    assert result["calculation_receipt"]["total"] == "209.00"


def test_manual_catalog_arbitrary_dependent_column_is_not_flagged(monkeypatch):
    context, inputs = _manual_catalog_fixture(
        monkeypatch,
        cells={
            "A2": 100,
            "B2": "=20+20",
            "C2": "=B2",
            "D2": 140,
        },
        schema=["Item", "Freight", "Charge", "Price"],
        row={
            "__sheet_row": 2,
            "Item": "SKU1",
            "Freight": 40,
            "Charge": 40,
            "Price": 140,
        },
    )
    result = asyncio.run(_quote_calculate(inputs, context))
    assert result["calculation_receipt"]["freight"] == "40.00"
    assert result["calculation_receipt"]["total"] == "194.00"
    assert "freight_guidance_receipt" not in result


def test_manual_catalog_independent_price_with_proof_still_quotes(monkeypatch):
    context, inputs = _manual_catalog_fixture(
        monkeypatch,
        cells={"A2": 100, "B2": "=20+20", "C2": 140},
    )
    result = asyncio.run(_quote_calculate(inputs, context))
    assert result["calculation_receipt"]["freight"] == "40.00"
    assert result["calculation_receipt"]["total"] == "194.00"
    assert "freight_guidance_receipt" not in result


def test_manual_catalog_zero_freight_with_dependent_price_still_quotes(monkeypatch):
    context, inputs = _manual_catalog_fixture(monkeypatch, freight="0")
    result = asyncio.run(_quote_calculate(inputs, context))
    assert result["calculation_receipt"]["freight"] == "0.00"
    assert result["calculation_receipt"]["total"] == "154.00"
    assert "freight_guidance_receipt" not in result


def test_manual_catalog_without_selected_formula_still_quotes(monkeypatch):
    context, inputs = _manual_catalog_fixture(
        monkeypatch, include_proof=False)
    result = asyncio.run(_quote_calculate(inputs, context))
    assert result["calculation_receipt"]["freight"] == "40.00"
    assert result["calculation_receipt"]["total"] == "194.00"
    assert "freight_guidance_receipt" not in result
