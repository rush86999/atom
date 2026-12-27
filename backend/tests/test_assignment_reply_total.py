"""Reply-from-total deliverable controls.

These exercise the planner gate and the executor composition boundary. The
mode is opt-in on one email_draft deliverable and requires a verified
line-item total, single-currency sum or explicit row count.
"""
from __future__ import annotations

import re

import pytest

from core.assignment_executor import (
    NeedsContext,
    _compose_email_draft,
    _compose_paired_reply_quote_content,
    _compose_reply_total_body,
    _paired_quote_estimated_freight,
    _paired_reply_quote_step,
    _validated_reply_total,
    _verified_quote_receipt_summary_lines,
)
from core.assignment_planner import AssignmentPlanError, plan_assignment
from core.assignment_quote import calculate_line_items


def _source(tmp_path):
    return {
        "kind": "document",
        "path": str(tmp_path / "reviewed-quote.docx"),
        "document_id": "doc-reviewed-quote",
        "resource_id": "doc-reviewed-quote",
        "source_version": "v1",
    }


def _line_items():
    return {
        "line_items": [{
            "item_id": "A-1",
            "description": "Reviewed line",
            "quantity": 2,
            "unit": "ea",
            "pack_size": 1,
            "unit_price": "55.00",
            "price_basis": "list",
            "currency": "USD",
        }],
        "currency": "USD",
        "freight": "0",
        "tax": {"basis": "none"},
    }


def _plan_kwargs(tmp_path):
    return {
        "objective": "Prepare the reviewed quote reply",
        "workspace_id": "ws-1",
        "tenant_id": "tenant-1",
        "sources": [_source(tmp_path)],
        "authorized_actions": ["retrieve", "calculate", "present", "edit"],
        "calculation": _line_items(),
        "deliverables": [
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
        ],
    }


def _quote_result(total="110.00", currency="USD", subtotal=None):
    return {
        "operation": "line_items",
        "measure": "quote_total",
        "unit": currency,
        "value": total,
        "subtotals": {
            currency: {
                "value": total if subtotal is None else subtotal,
                "rows": 1,
            },
        },
        "values": [{"currency": currency, "value": total}],
        "evidence": [{
            "kind": "calculation_receipt",
            "currency": currency,
            "total": total,
        }],
    }


def _sum_result(total="75.00", currency="USD"):
    return {
        "operation": "sum",
        "measure": "Total",
        "value": total,
        "unit": currency,
        "values": [{"currency": currency, "value": total, "rows": 3}],
        "subtotals": {currency: {"value": total, "rows": 3}},
    }


def _context(adapter, result, status="applied"):
    return {
        "assignment": {
            "steps": [{
                "step_id": "calculate",
                "adapter": adapter,
                "status": status,
            }],
        },
        "previous_results": {"calculate": result},
    }


def _reply_inputs():
    return {
        "reply_from_total": True,
        "calculation_step": "calculate",
        "to": [],
        "cc": [],
        "attachments": [],
        "body": "",
    }


def test_reply_plan_binds_draft_to_calculation_and_document(tmp_path):
    plan = plan_assignment(**_plan_kwargs(tmp_path))
    steps = {step["step_id"]: step for step in plan["steps"]}
    document = steps["deliverable-1"]
    draft = steps["deliverable-2"]
    assert document["adapter"] == "artifact.document"
    assert draft["adapter"] == "email.draft"
    assert draft["inputs"]["reply_from_total"] is True
    assert draft["inputs"]["calculation_step"] == "calculate"
    assert draft["inputs"]["body"] == ""
    assert "deliverable-1" in draft["depends_on"]
    assert "calculate" in draft["depends_on"]
    assert not any(step.get("adapter") == "email.send_outlook"
                   for step in plan["steps"])


def test_reply_plan_rejects_mixed_outbound(tmp_path):
    kwargs = _plan_kwargs(tmp_path)
    kwargs["outbound"] = {
        "to": ["customer@example.invalid"],
        "subject": "Reviewed quote",
        "body": "Send the reply",
    }
    with pytest.raises(AssignmentPlanError, match="outbound send"):
        plan_assignment(**kwargs)


def test_reply_plan_rejects_mixed_actions(tmp_path):
    kwargs = _plan_kwargs(tmp_path)
    kwargs["actions"] = [{"action": "crm.update", "arguments": {}}]
    with pytest.raises(AssignmentPlanError, match="registered actions"):
        plan_assignment(**kwargs)


@pytest.mark.parametrize("field,value,message", [
    ("to", ["customer@example.invalid"], "recipient"),
    ("cc", ["reviewer@example.invalid"], "recipient"),
    ("attachments", ["quote.pdf"], "attachments"),
    ("attachment_ids", ["quote.pdf"], "attachments"),
    ("body", "Please see the quote.", "body"),
])
def test_reply_plan_rejects_mixed_payload(tmp_path, field, value, message):
    kwargs = _plan_kwargs(tmp_path)
    kwargs["deliverables"][1][field] = value
    with pytest.raises(AssignmentPlanError, match=message):
        plan_assignment(**kwargs)


def test_reply_plan_rejects_custom_document_content(tmp_path):
    kwargs = _plan_kwargs(tmp_path)
    kwargs["deliverables"][0]["content"] = "Custom quote narrative"
    with pytest.raises(AssignmentPlanError, match="custom document content"):
        plan_assignment(**kwargs)


def test_reply_plan_rejects_non_quote_calculation(tmp_path):
    kwargs = _plan_kwargs(tmp_path)
    kwargs["calculation"] = {
        "expression": "2 * 55",
        "output_unit": "USD",
    }
    with pytest.raises(AssignmentPlanError, match="quote calculation"):
        plan_assignment(**kwargs)


def test_reply_plan_rejects_missing_paired_document(tmp_path):
    kwargs = _plan_kwargs(tmp_path)
    kwargs["deliverables"] = [kwargs["deliverables"][1]]
    with pytest.raises(AssignmentPlanError, match="paired document"):
        plan_assignment(**kwargs)


def test_default_email_draft_path_is_unchanged(tmp_path):
    kwargs = _plan_kwargs(tmp_path)
    kwargs["deliverables"] = [
        {
            "kind": "document",
            "description": "Reviewed quote",
            "path": str(tmp_path / "reviewed-quote.docx"),
            "content": "Approved quote content",
        },
        {
            "kind": "email_draft",
            "description": "Reply draft",
            "subject": "Reviewed quote",
            "body": "Please see the attached summary.",
        },
    ]
    plan = plan_assignment(**kwargs)
    draft = next(step for step in plan["steps"]
                 if step["adapter"] == "email.draft")
    assert draft["inputs"]["body"] == "Please see the attached summary."
    assert "reply_from_total" not in draft["inputs"]
    assert "calculation_step" not in draft["inputs"]
    assert "deliverable-1" not in draft["depends_on"]


def test_reply_body_uses_only_confirmed_quote_total():
    result = _quote_result()
    body = _compose_reply_total_body(
        _reply_inputs(), _context("quote.calculate", result))
    assert "110.00 USD" in body
    assert "The total for your quote is 110.00 USD." in body
    assert "confirmed" not in body.lower()
    assert "reviewed" not in body.lower()
    assert body.startswith("Hello,")
    assert "Please let me know if you have any questions." in body
    assert body.rstrip().endswith("Best regards,")
    for forbidden in (
            "reviewed-quote.docx", "quote_total", "A-1", "shipping",
            "agreement", "Prepare the reviewed quote reply"):
        assert forbidden not in body


def test_reply_body_accepts_quote_whose_subtotal_excludes_tax():
    total, currency = _validated_reply_total(
        _reply_inputs(),
        _context(
            "quote.calculate",
            _quote_result(total="788.40", subtotal="688.40"),
        ),
    )
    assert (total, currency) == ("788.40", "USD")


def test_reply_body_accepts_one_unambiguous_sum_currency():
    total, currency = _validated_reply_total(
        _reply_inputs(), _context("dataset.aggregate", _sum_result()))
    assert (total, currency) == ("75.00", "USD")


def test_reply_body_for_expense_sum_has_no_quote_wording_or_internal_details():
    body = _compose_reply_total_body(
        _reply_inputs(), _context("dataset.aggregate", _sum_result()))
    assert "The requested total is 75.00 USD." in body
    assert "quote" not in body.lower()
    for forbidden in (
            "dataset.aggregate", "calculation", "calculate", "sum",
            "measure", "source", "step"):
        assert forbidden not in body.lower()


@pytest.mark.parametrize("result", [
    # Missing currency.
    {
        "operation": "line_items",
        "measure": "quote_total",
        "unit": "",
        "value": "110.00",
        "values": [{"currency": "", "value": "110.00"}],
        "evidence": [{
            "kind": "calculation_receipt",
            "currency": "",
            "total": "110.00",
        }],
    },
    # Mixed currencies.
    {
        "operation": "line_items",
        "measure": "quote_total",
        "unit": "USD",
        "value": "110.00",
        "values": [
            {"currency": "USD", "value": "60.00"},
            {"currency": "CAD", "value": "50.00"},
        ],
        "evidence": [{
            "kind": "calculation_receipt",
            "currency": "USD",
            "total": "110.00",
        }],
    },
    # The receipt and result disagree.
    {
        "operation": "line_items",
        "measure": "quote_total",
        "unit": "USD",
        "value": "110.00",
        "values": [{"currency": "USD", "value": "110.00"}],
        "evidence": [{
            "kind": "calculation_receipt",
            "currency": "USD",
            "total": "100.00",
        }],
    },
    # The calculation receipt evidence is missing.
    {
        "operation": "line_items",
        "measure": "quote_total",
        "unit": "USD",
        "value": "110.00",
        "values": [{"currency": "USD", "value": "110.00"}],
    },
])
def test_reply_rejects_missing_or_ambiguous_quote_values(result):
    with pytest.raises(NeedsContext):
        _validated_reply_total(
            _reply_inputs(), _context("quote.calculate", result))


@pytest.mark.parametrize("result", [
    # Mixed aggregate currencies.
    {
        "operation": "sum",
        "value": None,
        "unit": "",
        "values": [
            {"currency": "USD", "value": "40.00"},
            {"currency": "CAD", "value": "35.00"},
        ],
        "subtotals": {
            "USD": {"value": "40.00"},
            "CAD": {"value": "35.00"},
        },
    },
    # Unstated currency.
    {
        "operation": "sum",
        "value": "75.00",
        "unit": "",
        "values": [{"currency": "(unstated)", "value": "75.00"}],
        "subtotals": {"(unstated)": {"value": "75.00"}},
    },
    # A count is not a quote total.
    {
        "operation": "count",
        "value": "3",
        "unit": "rows",
        "values": [{"currency": "USD", "value": "3"}],
        "subtotals": {"USD": {"value": "3"}},
    },
])
def test_reply_rejects_mixed_or_non_sum_aggregate(result):
    with pytest.raises(NeedsContext):
        _validated_reply_total(
            _reply_inputs(), _context("dataset.aggregate", result))


@pytest.mark.parametrize("adapter,result", [
    ("quote.calculate", _quote_result()),
    ("dataset.aggregate", _sum_result()),
])
def test_reply_uses_step_status_not_result_status(adapter, result):
    with pytest.raises(NeedsContext):
        _validated_reply_total(
            _reply_inputs(), _context(adapter, result, status="pending"))


def test_reply_rejects_non_quote_calculation_step():
    with pytest.raises(NeedsContext) as exc:
        _validated_reply_total(
            _reply_inputs(), _context("formula.calculate", {
                "value": "110.00",
                "unit": "USD",
            }))
    assert "non-quote" in exc.value.gap["reason"]


def test_reply_draft_rejects_recipient_and_attachments_at_execution():
    inputs = _reply_inputs()
    inputs["to"] = ["customer@example.invalid"]
    with pytest.raises(NeedsContext) as exc:
        _compose_email_draft(
            inputs, _context("quote.calculate", _quote_result()))
    assert "recipient" in exc.value.gap["reason"]


def test_reply_draft_rejects_attachments_at_execution():
    inputs = _reply_inputs()
    inputs["attachments"] = ["quote.pdf"]
    with pytest.raises(NeedsContext) as exc:
        _compose_email_draft(
            inputs, _context("quote.calculate", _quote_result()))
    assert "attachments" in exc.value.gap["reason"]


def _paired_quote_context(receipt=True):
    calculation_result = {
        "operation": "line_items",
        "measure": "quote_total",
        "value": "788.40",
        "unit": "USD",
        "currency": "USD",
        "rows": [{
            "item_id": "A-1",
            "description": "Reviewed widget",
            "quantity": "2",
            "unit": "ea",
            "pack_size": "1",
            "unit_price": "340.00",
            "price_basis": "list",
            "currency": "USD",
            "gross": "680.00",
            "discount_rate": "0",
            "discount_amount": "0.00",
            "net": "680.00",
        }],
        "subtotals": {"USD": {"value": "680.00", "rows": 1}},
        "values": [{"currency": "USD", "value": "788.40"}],
        "evidence": [{
            "kind": "calculation_receipt",
            "currency": "USD",
            "total": "788.40",
        }],
    }
    if receipt:
        calculation_result["calculation_receipt"] = {
            "currency": "USD",
            "scale": 2,
            "subtotal": "680.00",
            "freight": "8.40",
            "tax": {"basis": "amount", "amount": "100.00"},
            "total": "788.40",
        }
    assignment = {
        "steps": [
            {
                "step_id": "calculate",
                "adapter": "quote.calculate",
                "status": "applied",
                "inputs": {
                    "currency": "USD",
                    "freight": "8.40",
                    "tax": {"basis": "amount", "amount": "100.00"},
                },
                "result": calculation_result,
            },
            {
                "step_id": "deliverable-1",
                "adapter": "artifact.document",
                "status": "pending",
                "depends_on": ["calculate"],
                "inputs": {
                    "path": "quote.docx",
                    "content": "",
                    "compose_from_results": True,
                },
            },
            {
                "step_id": "deliverable-2",
                "adapter": "email.draft",
                "status": "pending",
                "depends_on": ["calculate", "deliverable-1"],
                "inputs": {
                    "reply_from_total": True,
                    "calculation_step": "calculate",
                    "reply_document_step": "deliverable-1",
                },
            },
        ],
    }
    return {
        "assignment": assignment,
        "step": assignment["steps"][1],
        "previous_results": {
            "calculate": calculation_result,
            "source-1": {
                "rows": [{
                    "description": "Unrelated catalog item",
                    "price_basis": "catalog",
                    "unit_price": "999.00",
                }],
            },
        },
    }


def _dake_cad_paired_context():
    context = _paired_quote_context()
    result = context["previous_results"]["calculate"]
    result["unit"] = "CAD"
    result["currency"] = "CAD"
    result["value"] = "2786.00"
    result["rows"] = [{
        "item_id": "DAKE-TEST-A",
        "description": "Reviewed item",
        "quantity": "4",
        "unit": "ea",
        "pack_size": "1",
        "unit_price": "650.00",
        "price_basis": "list",
        "currency": "CAD",
        "gross": "2600.00",
        "discount_rate": "0",
        "discount_amount": "0.00",
        "net": "2600.00",
    }]
    result["subtotals"] = {"CAD": {"value": "2600.00", "rows": 1}}
    result["values"] = [{"currency": "CAD", "value": "2786.00"}]
    result["evidence"] = [{
        "kind": "calculation_receipt",
        "currency": "CAD",
        "total": "2786.00",
    }]
    result["calculation_receipt"] = {
        "currency": "CAD",
        "scale": 2,
        "subtotal": "2600.00",
        "freight": "86.00",
        "tax": {"basis": "amount", "amount": "100.00"},
        "total": "2786.00",
    }
    context["assignment"]["steps"][0]["inputs"] = {
        "currency": "CAD",
        "freight": "86.00",
        "tax": {"basis": "amount", "amount": "100.00"},
    }
    context["assignment"]["steps"][0]["result"] = result
    return context


@pytest.mark.parametrize(
    "unit_price, scale, expected_unit_price, total",
    [
        ("0.004", 2, "0.004", "4.00"),
        ("1.2345", 2, "1.2345", "1234.50"),
        ("3", 2, "3.00", "3000.00"),
        ("0.125", 0, "0.125", "125"),
    ],
)
def test_paired_reply_quote_uses_actual_calculated_line_items(
    unit_price, scale, expected_unit_price, total
):
    result = calculate_line_items(
        line_items=[
            {
                "item_id": "Service",
                "description": "Service",
                "quantity": "1000",
                "unit": "each",
                "pack_size": "1",
                "unit_price": unit_price,
                "price_basis": "contract",
                "currency": "USD",
            }
        ],
        currency="USD",
        freight="0",
        tax={"basis": "none"},
        rounding="half_up",
        scale=scale,
        rounding_authority=f"agreement:round-half-up-{scale}dp",
        discount_rules=[],
    )

    row = result["rows"][0]
    assert row["unit_price"] == expected_unit_price
    assert result["expression"] == f"1000*{expected_unit_price} + freight"
    assert result["calculation_receipt"]["total"] == total

    context = _paired_quote_context()
    context["assignment"]["steps"][0]["result"] = result
    context["previous_results"]["calculate"] = result
    content = _compose_paired_reply_quote_content({}, context)
    assert (
        f"| Service | 1000 each | {expected_unit_price} USD | {total} USD |" in content
    )


def test_source_bound_price_renders_row_and_row_6_evidence():
    from core.quote_rows import resolve_price_lookup_lines

    context = _paired_quote_context()
    lines = resolve_price_lookup_lines(
        line_items=[
            dict(
                item_id="Service",
                quantity="1000",
                unit="each",
                pack_size=1,
                currency="USD",
                price_basis="contract",
            )
        ],
        rows=[dict(Item="Service", Price="0.004", Currency="USD", __sheet_row=6)],
        lookup=dict(
            item_column="Item", price_column="Price", currency_column="Currency"
        ),
        resource_id="example",
        version="rev3",
        sheet="Rates",
    )
    result = calculate_line_items(
        line_items=lines, currency="USD", freight="0", tax={"basis": "none"}
    )
    assert (
        result["calculation_receipt"]["line_evidence"][0]["source_ref"]["sheet_row"]
        == 6
    )
    context["assignment"]["steps"][0]["result"] = result
    context["previous_results"]["calculate"] = result
    content = _compose_paired_reply_quote_content({}, context)
    rows = [
        line
        for line in content.splitlines()
        if "0.004 USD" in line and "4.00 USD" in line
    ]
    assert len(rows) == 1 and rows[0].strip().startswith("|")


def test_paired_reply_quote_shows_mixed_line_discounts_without_private_marker():
    result = calculate_line_items(
        line_items=[
            {
                "item_id": "Service-A",
                "description": "Service A",
                "quantity": "1000",
                "unit": "each",
                "pack_size": "1",
                "unit_price": "1.2345",
                "price_basis": "contract",
                "currency": "USD",
                "discount_rate": "0.05",
                "discount_authority": "private",
            },
            {
                "item_id": "Service-B",
                "description": "Service B",
                "quantity": "1000",
                "unit": "each",
                "pack_size": "1",
                "unit_price": "1.2345",
                "price_basis": "contract",
                "currency": "USD",
            },
        ],
        currency="USD",
        freight="0",
        tax={"basis": "none"},
        rounding="half_up",
        scale=2,
        rounding_authority="agreement:round-half-up-2dp",
        discount_rules=[],
    )

    context = _paired_quote_context()
    context["assignment"]["steps"][0]["result"] = result
    context["previous_results"]["calculate"] = result
    content = _compose_paired_reply_quote_content({}, context)

    assert "Discount" in content
    assert "5%" in content
    assert "0%" in content
    assert "1172.78" in content
    assert "1234.50" in content
    assert "private" not in content


def test_paired_reply_quote_full_price_fixture_has_no_discount_column():
    content = _compose_paired_reply_quote_content({}, _paired_quote_context())
    assert "Discount" not in content


@pytest.mark.parametrize(
    "field, inconsistent_value",
    [
        ("gross", "999.00"),
        ("discount_amount", "1.00"),
        ("discount_rate", "0.05"),
        ("unit_price", "341.00"),
        ("quantity", "3"),
    ],
)
def test_paired_reply_quote_rejects_inconsistent_line_fields(
    field, inconsistent_value
):
    context = _paired_quote_context()
    context["previous_results"]["calculate"]["rows"][0][field] = inconsistent_value
    with pytest.raises(NeedsContext):
        _compose_paired_reply_quote_content({}, context)

def test_paired_reply_quote_document_uses_only_calculated_lines():
    context = _paired_quote_context()
    content = _compose_paired_reply_quote_content({}, context)
    assert "# Quote" in content
    assert "Reviewed widget" not in content
    assert "A-1" in content
    assert "| 2 ea |" in content
    assert "340.00 USD" in content
    assert "680.00 USD" in content
    assert "Subtotal | 680.00 USD" in content
    assert "Freight | 8.40 USD" in content
    assert "Tax amount | 100.00 USD" in content
    assert "Total | 788.40 USD" in content
    assert "Unrelated catalog item" not in content
    assert "999.00" not in content
    assert "Price basis" not in content
    assert "price_basis" not in content
    assert "Objective" not in content


def test_paired_reply_quote_document_refuses_without_receipt():
    context = _paired_quote_context(receipt=False)
    with pytest.raises(NeedsContext):
        _compose_paired_reply_quote_content({}, context)


def test_paired_reply_quote_document_refuses_net_subtotal_mismatch():
    context = _paired_quote_context()
    context["previous_results"]["calculate"]["rows"][0]["net"] = "681.00"
    with pytest.raises(NeedsContext):
        _compose_paired_reply_quote_content({}, context)


def test_paired_reply_quote_document_refuses_total_mismatch():
    context = _paired_quote_context()
    context["previous_results"]["calculate"]["calculation_receipt"][
        "total"] = "789.40"
    with pytest.raises(NeedsContext):
        _compose_paired_reply_quote_content({}, context)


def test_paired_reply_quote_document_refuses_mixed_row_currency():
    context = _paired_quote_context()
    context["previous_results"]["calculate"]["rows"][0]["currency"] = "CAD"
    with pytest.raises(NeedsContext):
        _compose_paired_reply_quote_content({}, context)


def test_paired_reply_quote_document_prefers_structured_receipt():
    context = _paired_quote_context(receipt=True)
    context["assignment"]["steps"][0]["inputs"]["freight"] = "999.00"
    context["assignment"]["steps"][0]["inputs"]["tax"] = {
        "basis": "amount", "amount": "999.00"}
    content = _compose_paired_reply_quote_content({}, context)
    assert "Freight | 8.40 USD" in content
    assert "Tax amount | 100.00 USD" in content
    assert "Total | 788.40 USD" in content


def test_paired_reply_quote_document_leaves_other_documents_alone():
    context = _paired_quote_context(receipt=True)
    context["assignment"]["steps"][2]["inputs"]["reply_from_total"] = False
    assert _paired_reply_quote_step(context) is None
    assert _compose_paired_reply_quote_content({}, context) is None


@pytest.mark.parametrize("result", [
    # Subtotal amount disagrees with the aggregate total.
    {**_sum_result(), "subtotals": {"USD": {"value": "74.00", "rows": 3}}},
    # Subtotal for the reported currency is missing.
    {**_sum_result(), "subtotals": {}},
    # Malformed subtotal value.
    {**_sum_result(), "subtotals": {"USD": {"value": "not-a-number", "rows": 3}}},
    # Malformed value entry.
    {**_sum_result(), "values": [{"currency": "USD", "value": "not-a-number", "rows": 3}]},
    # Subtotal rows disagree with the value entry rows.
    {**_sum_result(), "subtotals": {"USD": {"value": "75.00", "rows": 2}}},
    # Subtotal rows disagree with selected_count.
    {**_sum_result(), "selected_count": 4},
    # Nonfinite totals.
    _sum_result(total="NaN"),
    _sum_result(total="Infinity"),
    _sum_result(total="-Infinity"),
    # Malformed total.
    _sum_result(total="not-a-number"),
    # Currency is not three letters.
    _sum_result(currency="US"),
    _sum_result(currency="USDD"),
    _sum_result(currency="US1"),
])
def test_reply_body_rejects_invalid_aggregate_subtotals(result):
    with pytest.raises(NeedsContext):
        _compose_reply_total_body(
            _reply_inputs(), _context("dataset.aggregate", result))


@pytest.mark.parametrize("result", [
    _quote_result(total="NaN"),
    _quote_result(total="Infinity"),
    _quote_result(total="-Infinity"),
])
def test_reply_body_rejects_nonfinite_quote_totals(result):
    with pytest.raises(NeedsContext):
        _compose_reply_total_body(
            _reply_inputs(), _context("quote.calculate", result))


def test_reply_body_keeps_quote_total_with_distinct_tax_subtotal():
    result = _quote_result(total="107.25", subtotal="100.00")
    assert _validated_reply_total(
        _reply_inputs(), _context("quote.calculate", result)
    ) == ("107.25", "USD")
    assert "107.25" in _compose_reply_total_body(
        _reply_inputs(), _context("quote.calculate", result))


@pytest.mark.parametrize("total", ["0.00", "-12.50"])
def test_reply_body_accepts_zero_and_negative_aggregate_totals(total):
    result = _sum_result(total=total)
    assert _validated_reply_total(
        _reply_inputs(), _context("dataset.aggregate", result)
    ) == (total, "USD")
    assert f"The requested total is {total} USD." in _compose_reply_total_body(
        _reply_inputs(), _context("dataset.aggregate", result))


def test_total_body_preserves_numeric_zero_with_truncated_rows():
    result = _sum_result(total=0)
    result.update(selected_count=3, rows=[{"row": 2}])

    body = _compose_reply_total_body(
        _reply_inputs(), _context("dataset.aggregate", result)
    )

    assert "The requested total is 0 USD." in body


@pytest.mark.parametrize("value", ["1,2", "1e4", "sNaN", "1_000", True])
def test_total_body_rejects_malformed_total(value):
    result = _sum_result(total=value)

    with pytest.raises(NeedsContext):
        _compose_reply_total_body(
            _reply_inputs(), _context("dataset.aggregate", result)
        )


def test_reply_body_accepts_consistent_calculation_receipt():
    body = _compose_reply_total_body(_reply_inputs(), _paired_quote_context())
    assert "The total for your quote is 788.40 USD." in body


def test_paired_reply_body_identifies_reviewed_item_without_internal_evidence():
    body = _compose_reply_total_body(_reply_inputs(), _paired_quote_context())
    assert "The total for your quote is 788.40 USD." in body
    assert "This quote covers item A-1." in body
    for forbidden in (
            "Reviewed widget", "price_basis", "list", "gross",
            "discount_rate", "Unrelated catalog item", "999.00",
            "source_ref", "cost", "margin"):
        assert forbidden not in body


def test_paired_reply_body_lists_multiple_items_without_singular_wording():
    context = _paired_quote_context()
    result = context["previous_results"]["calculate"]
    result["rows"].append({
        **result["rows"][0],
        "item_id": "B-2",
        "description": "Second widget",
        "unit_price": "110.00",
        "gross": "220.00",
        "net": "220.00",
    })
    result["value"] = "1008.40"
    result["subtotals"] = {"USD": {"value": "900.00", "rows": 2}}
    result["values"] = [{"currency": "USD", "value": "1008.40"}]
    result["evidence"] = [{
        "kind": "calculation_receipt",
        "currency": "USD",
        "total": "1008.40",
    }]
    result["calculation_receipt"].update(subtotal="900.00", total="1008.40")
    context["assignment"]["steps"][0]["result"] = result

    body = _compose_reply_total_body(_reply_inputs(), context)
    assert "The total for your quote is 1008.40 USD." in body
    assert "This quote covers items A-1 and B-2." in body
    assert "This quote covers item A-1." not in body


def test_paired_reply_body_uses_structured_item_ids_before_markdown_formatting():
    context = _paired_quote_context()
    context["previous_results"]["calculate"]["rows"][0]["item_id"] = "A|1"
    content = _compose_paired_reply_quote_content({}, context)
    assert "| A/1 |" in content
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert "This quote covers item A|1." in body


def test_paired_reply_item_sentence_scopes_to_explicit_document_id():
    context = _paired_quote_context()
    context["assignment"]["steps"].append({
        "step_id": "deliverable-other",
        "adapter": "artifact.document",
        "status": "pending",
        "depends_on": ["calculate"],
        "inputs": {
            "path": "other.docx",
            "content": "",
            "compose_from_results": True,
        },
    })
    inputs = _reply_inputs()
    inputs["reply_document_step"] = "deliverable-other"
    body = _compose_reply_total_body(inputs, context)
    assert "The total for your quote is 788.40 USD." in body
    assert "This quote covers" not in body


def test_paired_reply_body_identifies_dake_test_a_cad_total():
    body = _compose_reply_total_body(_reply_inputs(), _dake_cad_paired_context())
    assert "The total for your quote is 2786.00 CAD." in body
    assert "This quote covers item DAKE-TEST-A." in body
    for forbidden in ("USD", "Reviewed item", "price_basis", "cost", "margin"):
        assert forbidden not in body


def test_paired_reply_draft_preserves_subject_and_recipient_free_boundaries():
    inputs = _reply_inputs()
    inputs["subject"] = "Reviewed quote for DAKE-TEST-A"
    draft = _compose_email_draft(inputs, _dake_cad_paired_context())
    assert draft["subject"] == "Reviewed quote for DAKE-TEST-A"
    assert "This quote covers item DAKE-TEST-A." in draft["body"]
    assert "The total for your quote is 2786.00 CAD." in draft["body"]
    assert draft["to"] == [] and draft["cc"] == []
    assert draft["attachments"] == []
    assert draft["draft_only"] is True
    assert draft["send_performed"] is False


def test_paired_reply_body_omits_items_when_validated_projection_refuses():
    context = _paired_quote_context()
    context["previous_results"]["calculate"]["rows"][0]["gross"] = "681.00"
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert "The total for your quote is 788.40 USD." in body
    assert "A-1" not in body
    assert "This quote covers" not in body


def test_legacy_bare_and_sum_replies_keep_total_only_body():
    legacy = _compose_reply_total_body(
        _reply_inputs(), _context("quote.calculate", _quote_result()))
    assert legacy == (
        "Hello,\n\n"
        "The total for your quote is 110.00 USD.\n\n"
        "Please let me know if you have any questions.\n\n"
        "Best regards,"
    )
    summed = _compose_reply_total_body(
        _reply_inputs(), _context("dataset.aggregate", _sum_result()))
    assert "The requested total is 75.00 USD." in summed
    assert "This quote covers" not in summed


def test_paired_quote_document_labels_estimate_with_matching_guidance():
    context = _paired_quote_context()
    result = context["previous_results"]["calculate"]
    result["freight_guidance_receipt"] = {
        "freight_status": "estimate",
        "amount": "8.40",
        "currency": "USD",
    }
    content = _compose_paired_reply_quote_content({}, context)
    assert "| Estimated freight | 8.40 USD |" in content
    assert "| Estimated total | 788.40 USD |" in content
    assert "| Freight | 8.40 USD |" not in content
    assert "| Total | 788.40 USD |" not in content


def test_reply_body_labels_estimate_with_matching_guidance():
    baseline_context = _paired_quote_context()
    baseline_body = _compose_reply_total_body(_reply_inputs(), baseline_context)
    context = _paired_quote_context()
    result = context["previous_results"]["calculate"]
    result["freight_guidance_receipt"] = {
        "freight_status": "estimate",
        "amount": "8.40",
        "currency": "USD",
    }
    body = _compose_reply_total_body(_reply_inputs(), context)
    estimated_line = (
        "The estimated total for your quote is 788.40 USD, "
        "including estimated freight of 8.40 USD."
    )
    assert estimated_line in body
    assert body == baseline_body.replace(
        "The total for your quote is 788.40 USD.", estimated_line)


def test_estimated_freight_accepts_separate_decision():
    result = {
        "calculation_receipt": {"freight": "40.00", "currency": "USD"},
        "freight_guidance_receipt": {
            "decision": "separate",
            "freight_status": "estimate",
            "amount": "40.00",
            "currency": "USD",
        },
    }
    assert _paired_quote_estimated_freight(result) == ("40.00", "USD")
    result["freight_guidance_receipt"]["decision"] = "included"
    assert _paired_quote_estimated_freight(result) is None


def test_separate_estimate_guidance_labels_document_and_email():
    context = _paired_quote_context()
    result = context["previous_results"]["calculate"]
    result["freight_guidance_receipt"] = {
        "decision": "separate",
        "freight_status": "estimate",
        "amount": "8.40",
        "currency": "USD",
    }
    content = _compose_paired_reply_quote_content({}, context)
    body = _compose_reply_total_body(_reply_inputs(), context)
    draft = _compose_email_draft(_reply_inputs(), context)
    estimated_line = (
        "The estimated total for your quote is 788.40 USD, "
        "including estimated freight of 8.40 USD."
    )
    assert "| Estimated freight | 8.40 USD |" in content
    assert "| Estimated total | 788.40 USD |" in content
    assert "| Freight | 8.40 USD |" not in content
    assert "| Total | 788.40 USD |" not in content
    assert estimated_line in body
    assert estimated_line in draft["body"]
    assert draft["draft_only"] is True
    assert draft["send_performed"] is False


@pytest.mark.parametrize(
    "guidance",
    [
        None,
        {"freight_status": "firm", "amount": "8.40", "currency": "USD"},
        {"freight_status": "estimate", "amount": "9.99", "currency": "USD"},
        {"freight_status": "estimate", "amount": "8.40", "currency": "EUR"},
        {"freight_status": "estimate", "amount": "NaN", "currency": "USD"},
        {"freight_status": "estimate", "amount": "8.40 USD", "currency": "USD"},
    ],
)
def test_estimate_labels_require_matching_guidance_provenance(guidance):
    baseline_context = _paired_quote_context()
    baseline_content = _compose_paired_reply_quote_content({}, baseline_context)
    baseline_body = _compose_reply_total_body(_reply_inputs(), baseline_context)

    context = _paired_quote_context()
    result = context["previous_results"]["calculate"]
    if guidance is None:
        result.pop("freight_guidance_receipt", None)
    else:
        result["freight_guidance_receipt"] = guidance

    content = _compose_paired_reply_quote_content({}, context)
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert content == baseline_content
    assert body == baseline_body
    assert "Estimated freight" not in content
    assert "Estimated total" not in content
    assert "The estimated total for your quote" not in body


_INCLUDED_FREIGHT_SENTENCE = (
    "Freight is included in the quoted price. "
    "No additional freight has been added."
)


def _included_freight_guidance(**overrides):
    guidance = {
        "decision": "included",
        "actor": "requester-1",
        "question_id": "freight-overlap-1",
        "amount_added": "0.00",
        "original_amount": "55.00",
        "amount": "55.00",
        "currency": "USD",
        "manual": True,
        "lesson_id": "",
        "lesson_revision": "",
    }
    guidance.update(overrides)
    return guidance


def _included_freight_context(guidance=None, *, include_guidance=True):
    context = _paired_quote_context()
    result = context["previous_results"]["calculate"]
    receipt = result["calculation_receipt"]
    receipt["freight"] = "0.00"
    receipt["tax"] = {"basis": "amount", "amount": "108.40"}
    if include_guidance:
        result["freight_guidance_receipt"] = (
            _included_freight_guidance() if guidance is None else guidance)
    return context


def test_included_freight_shared_summary_uses_additional_freight_label():
    result = _included_freight_context()["previous_results"]["calculate"]
    summary = _verified_quote_receipt_summary_lines(result)
    assert "| Additional freight | 0.00 USD |" in summary
    assert "| Freight | 0.00 USD |" not in summary
    assert "| Estimated freight |" not in "\n".join(summary)
    assert "| Total | 788.40 USD |" in summary
    assert _INCLUDED_FREIGHT_SENTENCE in summary
    assert not any("55.00" in line for line in summary)


def test_included_freight_paired_document_and_email_use_verified_decision():
    context = _included_freight_context()
    content = _compose_paired_reply_quote_content({}, context)
    body = _compose_reply_total_body(_reply_inputs(), context)
    draft = _compose_email_draft(_reply_inputs(), context)
    assert "| Additional freight | 0.00 USD |" in content
    assert "| Freight | 0.00 USD |" not in content
    assert "| Estimated freight |" not in content
    assert "| Total | 788.40 USD |" in content
    assert _INCLUDED_FREIGHT_SENTENCE in content
    assert _INCLUDED_FREIGHT_SENTENCE in body
    assert _INCLUDED_FREIGHT_SENTENCE in draft["body"]
    assert "The total for your quote is 788.40 USD." in body
    assert "estimated total" not in body.lower()
    assert draft["draft_only"] is True
    assert draft["send_performed"] is False
    for rendered in (content, body, draft["body"]):
        assert "55.00" not in rendered
        assert "original_amount" not in rendered
        assert "question_id" not in rendered


def test_included_freight_reviewed_estimate_decision_document_and_email():
    guidance = {
        "freight_status": "estimate",
        "decision": "included",
        "lesson_id": "freight-lesson",
        "lesson_revision": "r1",
        "amount": "40.00",
        "original_amount": "40.00",
        "amount_added": "0.00",
        "currency": "USD",
        "actor": "alice",
        "question_id": "q-overlap",
    }
    context = _included_freight_context(guidance)
    content = _compose_paired_reply_quote_content({}, context)
    body = _compose_reply_total_body(_reply_inputs(), context)
    draft = _compose_email_draft(_reply_inputs(), context)
    assert "| Additional freight | 0.00 USD |" in content
    assert "| Freight | 0.00 USD |" not in content
    assert "| Estimated freight |" not in content
    assert "| Total | 788.40 USD |" in content
    assert _INCLUDED_FREIGHT_SENTENCE in content
    assert _INCLUDED_FREIGHT_SENTENCE in body
    assert _INCLUDED_FREIGHT_SENTENCE in draft["body"]
    assert "The total for your quote is 788.40 USD." in body
    assert "estimated total" not in body.lower()
    assert draft["draft_only"] is True
    assert draft["send_performed"] is False
    for rendered in (content, body, draft["body"]):
        assert re.search(r"\b40\.00\b", rendered) is None
        assert "original_amount" not in rendered
        assert "question_id" not in rendered


@pytest.mark.parametrize("provenance,omit_manual", [
    ({"manual": True, "lesson_id": "", "lesson_revision": ""}, False),
    ({"lesson_id": "lesson-1", "lesson_revision": "1"}, True),
])
def test_included_freight_accepts_manual_and_reviewed_provenance(
    provenance, omit_manual
):
    guidance = _included_freight_guidance(**provenance)
    if omit_manual:
        guidance.pop("manual", None)
    context = _included_freight_context(guidance)
    content = _compose_paired_reply_quote_content({}, context)
    assert "| Additional freight | 0.00 USD |" in content
    assert _INCLUDED_FREIGHT_SENTENCE in content


def test_plain_zero_freight_without_included_decision_keeps_default_wording():
    context = _included_freight_context(include_guidance=False)
    content = _compose_paired_reply_quote_content({}, context)
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert "| Freight | 0.00 USD |" in content
    assert "| Additional freight |" not in content
    assert _INCLUDED_FREIGHT_SENTENCE not in content
    assert _INCLUDED_FREIGHT_SENTENCE not in body


@pytest.mark.parametrize("overrides", [
    {"decision": "separate"},
    {"decision": "excluded"},
    {"decision": "included ", "actor": ""},
    {"actor": ""},
    {"question_id": ""},
    {"amount_added": "1.00"},
    {"amount_added": "NaN"},
    {"original_amount": "54.99"},
    {"amount": "56.00"},
    {"original_amount": "0.00", "amount": "0.00"},
    {"original_amount": "-55.00", "amount": "-55.00"},
    {"amount": "55.00 USD"},
    {"currency": "EUR"},
    {"freight_status": "separate"},
    {"manual": "yes"},
    {"manual": True, "lesson_id": "lesson-1", "lesson_revision": "1"},
])
def test_included_freight_ignores_nonmatching_guidance(overrides):
    baseline = _included_freight_context(include_guidance=False)
    baseline_content = _compose_paired_reply_quote_content({}, baseline)
    baseline_body = _compose_reply_total_body(_reply_inputs(), baseline)
    context = _included_freight_context(
        _included_freight_guidance(**overrides))
    content = _compose_paired_reply_quote_content({}, context)
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert content == baseline_content
    assert body == baseline_body
    assert "| Freight | 0.00 USD |" in content
    assert "| Additional freight |" not in content
    assert _INCLUDED_FREIGHT_SENTENCE not in content
    assert _INCLUDED_FREIGHT_SENTENCE not in body


@pytest.mark.parametrize("field", [
    "decision", "actor", "question_id", "amount_added",
    "original_amount", "amount", "currency", "manual",
])
def test_included_freight_guidance_requires_each_verified_field(field):
    guidance = _included_freight_guidance()
    guidance.pop(field)
    context = _included_freight_context(guidance)
    content = _compose_paired_reply_quote_content({}, context)
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert "| Freight | 0.00 USD |" in content
    assert "| Additional freight |" not in content
    assert _INCLUDED_FREIGHT_SENTENCE not in content
    assert _INCLUDED_FREIGHT_SENTENCE not in body


def test_included_freight_guidance_does_not_override_nonzero_freight():
    context = _included_freight_context()
    context["previous_results"]["calculate"]["calculation_receipt"]["freight"] = "8.40"
    context["previous_results"]["calculate"]["calculation_receipt"]["tax"] = {
        "basis": "amount", "amount": "100.00"}
    content = _compose_paired_reply_quote_content({}, context)
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert "| Freight | 8.40 USD |" in content
    assert "| Additional freight |" not in content
    assert _INCLUDED_FREIGHT_SENTENCE not in content
    assert _INCLUDED_FREIGHT_SENTENCE not in body


def test_reply_body_accepts_gross_margin_selling_subtotal():
    context = _paired_quote_context()
    receipt = context["previous_results"]["calculate"]["calculation_receipt"]
    receipt["gross_margin"] = "0.2"
    receipt["selling_subtotal"] = "688.40"
    receipt["subtotal"] = "540.00"
    receipt["freight"] = "10.72"
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert "788.40 USD" in body


def test_reply_body_requires_gross_margin_selling_subtotal():
    context = _paired_quote_context()
    context["previous_results"]["calculate"]["calculation_receipt"][
        "gross_margin"] = "0.2"
    with pytest.raises(NeedsContext):
        _compose_reply_total_body(_reply_inputs(), context)


def test_reply_body_rejects_malformed_gross_margin_selling_subtotal():
    context = _paired_quote_context()
    receipt = context["previous_results"]["calculate"]["calculation_receipt"]
    receipt["gross_margin"] = "0.2"
    receipt["selling_subtotal"] = "not-a-number"
    with pytest.raises(NeedsContext):
        _compose_reply_total_body(_reply_inputs(), context)


def test_reply_body_rejects_stale_durable_step_result():
    context = _paired_quote_context()
    stale = dict(context["previous_results"]["calculate"])
    stale["value"] = "700.00"
    context["assignment"]["steps"][0]["result"] = stale
    with pytest.raises(NeedsContext):
        _compose_reply_total_body(_reply_inputs(), context)


@pytest.mark.parametrize("basis,amount,freight", [
    ("rate", "100.00", "8.40"),
    ("none", "0", "108.40"),
    ("zero", "0", "108.40"),
    ("exempt", "0", "108.40"),
])
def test_reply_body_accepts_non_amount_tax_basis(basis, amount, freight):
    context = _paired_quote_context()
    receipt = context["previous_results"]["calculate"]["calculation_receipt"]
    receipt["tax"] = {"basis": basis, "amount": amount}
    receipt["freight"] = freight
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert "The total for your quote is 788.40 USD." in body


@pytest.mark.parametrize("field,value", [
    ("total", "789.40"),
    ("currency", "CAD"),
    ("subtotal", "681.00"),
    ("freight", "9.40"),
    ("freight", "not-a-number"),
    ("tax", {"basis": "amount", "amount": "99.00"}),
    ("tax", {"basis": "amount", "amount": "not-a-number"}),
    ("tax", {}),
])
def test_reply_body_rejects_contradictory_calculation_receipt(field, value):
    context = _paired_quote_context()
    receipt = context["previous_results"]["calculate"]["calculation_receipt"]
    receipt[field] = value
    with pytest.raises(NeedsContext):
        _compose_reply_total_body(_reply_inputs(), context)


@pytest.mark.parametrize("field,value", [
    ("calculation_receipt", "not-a-receipt"),
    ("calculation_receipt", None),
    ("currency", "CAD"),
])
def test_reply_body_rejects_malformed_quote_detail(field, value):
    context = _paired_quote_context()
    context["previous_results"]["calculate"][field] = value
    with pytest.raises(NeedsContext):
        _compose_reply_total_body(_reply_inputs(), context)


def _count_result():
    return {
        "operation": "count",
        "unit": "rows",
        "measure": "rows",
        "value": "3",
        "selected_count": 3,
        "rows": [{"row": 99}],
        "values": [
            {"currency": "USD", "rows": 1, "value": "1.00"},
            {"currency": "CAD", "rows": 2, "value": "2.00"},
        ],
        "subtotals": {
            "USD": {"rows": 1, "value": "1.00"},
            "CAD": {"rows": 2, "value": "2.00"},
        },
    }


def _render_count(result):
    ctx = _context("dataset.aggregate", result)
    ctx["assignment"]["steps"][0]["inputs"] = {"operation": "count"}
    return _compose_reply_total_body(_reply_inputs(), ctx)


def test_count_reply_is_total_only():
    reply = _render_count(_count_result())
    assert "The selected records contain 3 rows." in reply
    assert not any(token in reply for token in ("USD", "CAD", "99"))


@pytest.mark.parametrize("corrupt", [
    lambda result: result.__setitem__("selected_count", 4),
    lambda result: result.__setitem__("value", "4"),
    lambda result: result["values"][0].__setitem__("rows", 2),
    lambda result: result["subtotals"]["CAD"].__setitem__("rows", 1),
    lambda result: result.__setitem__("population_count", 4),
    lambda result: result.__setitem__("operation", "sum"),
])
def test_count_rejects_inconsistent_context(corrupt):
    result = _count_result()
    corrupt(result)
    with pytest.raises(NeedsContext):
        _render_count(result)


def test_quote_outputs_add_no_tax_sentence_for_explicit_none_basis():
    context = _paired_quote_context()
    receipt = context["previous_results"]["calculate"]["calculation_receipt"]
    receipt["tax"] = {"basis": " None ", "amount": "0"}
    receipt["freight"] = "108.40"
    content = _compose_paired_reply_quote_content({}, context)
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert "No tax has been added to this total." in content
    assert "Total | 788.40 USD" in content
    assert "No tax has been added to this total." in body
    assert "The total for your quote is 788.40 USD." in body
    assert "exempt" not in content.lower()
    assert "exempt" not in body.lower()


@pytest.mark.parametrize("tax,freight", [
    ({"basis": "amount", "amount": "100.00"}, "8.40"),
    ({"basis": "rate", "amount": "100.00"}, "8.40"),
    ({"basis": "zero", "amount": "0"}, "108.40"),
    ({"basis": "exempt", "amount": "0"}, "108.40"),
])
def test_quote_outputs_add_no_sentence_for_other_tax_bases(tax, freight):
    context = _paired_quote_context()
    receipt = context["previous_results"]["calculate"]["calculation_receipt"]
    receipt["tax"] = tax
    receipt["freight"] = freight
    content = _compose_paired_reply_quote_content({}, context)
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert "No tax has been added to this total." not in content
    assert "No tax has been added to this total." not in body
    assert "Total | 788.40 USD" in content
    assert "The total for your quote is 788.40 USD." in body


def test_missing_tax_basis_adds_no_note():
    context = _paired_quote_context()
    receipt = context["previous_results"]["calculate"]["calculation_receipt"]
    receipt["tax"] = {"amount": "0"}
    receipt["freight"] = "108.40"
    content = _compose_paired_reply_quote_content({}, context)
    assert "No tax has been added to this total." not in content
    assert "Total | 788.40 USD" in content
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert "No tax has been added to this total." not in body
    assert "The total for your quote is 788.40 USD." in body


def test_missing_receipt_adds_no_reply_note_and_still_refuses_document():
    context = _paired_quote_context(receipt=False)
    with pytest.raises(NeedsContext):
        _compose_paired_reply_quote_content({}, context)
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert "No tax has been added to this total." not in body
    assert "The total for your quote is 788.40 USD." in body


def test_nonquote_reply_does_not_add_no_tax_sentence():
    context = _context("dataset.aggregate", _sum_result())
    body = _compose_reply_total_body(_reply_inputs(), context)
    assert "No tax has been added to this total." not in body
    assert "The requested total is 75.00 USD." in body


def test_none_basis_with_nonzero_tax_still_refuses_both_outputs():
    context = _paired_quote_context()
    receipt = context["previous_results"]["calculate"]["calculation_receipt"]
    receipt["tax"] = {"basis": "none", "amount": "100.00"}
    with pytest.raises(NeedsContext):
        _compose_paired_reply_quote_content({}, context)
    with pytest.raises(NeedsContext):
        _compose_reply_total_body(_reply_inputs(), context)


@pytest.mark.parametrize("change", ["pending", "missing_result", "bad_arithmetic"])
def test_invalid_quote_calculation_still_refuses_both_outputs(change):
    context = _paired_quote_context()
    if change == "pending":
        context["assignment"]["steps"][0]["status"] = "pending"
    elif change == "missing_result":
        del context["previous_results"]["calculate"]
    else:
        receipt = context["previous_results"]["calculate"]["calculation_receipt"]
        receipt["tax"] = {"basis": "none", "amount": "0"}
    with pytest.raises(NeedsContext):
        _compose_paired_reply_quote_content({}, context)
    with pytest.raises(NeedsContext):
        _compose_reply_total_body(_reply_inputs(), context)
