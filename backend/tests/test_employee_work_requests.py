"""Typed business work requests compile to supported assignment steps."""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from pydantic import ValidationError

import core.assignment_invoice  # noqa: F401,E402
import core.assignment_quote  # noqa: F401,E402
import core.quote_rows  # noqa: F401,E402
from core.assignment_executor import NeedsContext, _workbook_read
from core.assignment_quote import _quote_calculate
from core.assignment_plan import (
    new_assignment, new_step, new_teaching_snapshot, step_by_id,
)
from core.employee_adaptation import (
    AdaptationProposal,
    _adaptation_errors,
    adopt_adaptation,
)
from core.employee_proposal import build_employee_context, context_from_record
from core.employee_work_compiler import (
    WorkRequestCompileError,
    compile_work_request_patch,
)
from core.employee_work_requests import (
    GrossMarginTerm,
    InvoiceReconciliationRequest,
    MoneyTerm,
    QuoteCalculationRequest,
    QuoteColumns,
    TaxTerm,
)
from tests.source_authority_fixtures import (
    bind_applied_read,
    install_source_authority,
)
from tests.test_assignment_executor import _run, env  # noqa: F401


@pytest.fixture()
def source_authority(tmp_path, monkeypatch):
    """A real controlled source plus the active reader the runtime checks."""
    return install_source_authority(
        monkeypatch, tmp_path,
        user_id="employee-1", workspace_id="ws_assign",
        tenant_id="tenant_assign")


def _quote_evidence():
    read = new_step(
        step_id="read", title="Read held-out price rows",
        operation_type="retrieve", adapter="workbook.read",
        inputs={}, effect="read_only")
    read["status"] = "applied"
    read["operation_id"] = "op-read"
    read["result"] = {
        "rows": [
            {"Item": "A", "Qty": 2, "Price": 100, "Currency": "USD"},
            {"Item": "B", "Qty": 3, "Price": 50, "Currency": "USD"},
        ],
        "schema": [{"column": "Item"}, {"column": "Qty"},
                   {"column": "Price"}, {"column": "Currency"}],
        "coverage": {"complete": True, "known": True, "truncated": False},
        "source_version": "heldout-v1",
    }
    return read


def _verified_quote_evidence():
    read = _quote_evidence()
    read["result"].update({
        "resource_id": "heldout-prices",
        "verification": {
            "status": "verified", "resource_id": "heldout-prices",
            "version": "heldout-v1",
            "coverage": {"complete": True, "known": True,
                         "truncated": False}},
    })
    return read


def _terms_teaching():
    snapshot = new_teaching_snapshot(revision="heldout-terms-1")
    snapshot["terms"] = {
        "currency": "USD", "freight": "20.00", "tax_basis": "none",
        "rounding_authority": "held-out agreement",
    }
    return snapshot


def _quote_request():
    return QuoteCalculationRequest(
        operation="quote_calculation",
        source_step_id="read",
        columns={"item_id": "Item", "quantity": "Qty",
                 "unit_price": "Price", "currency": "Currency"},
        currency="USD",
        freight=MoneyTerm(value="20.00", authority_ref="freight"),
        tax=TaxTerm(basis="none", authority_ref="tax_basis"),
        reason="compute the exact quote from accepted rows and terms")


def _quote_payload(mode):
    payload = _quote_request().model_dump(mode="json", exclude_none=True)
    if mode == "catalog":
        payload["mode"] = "catalog"
        payload.pop("columns", None)
        payload["price_lookup"] = {"item_column": "Item", "price_column": "Price"}
    return payload


@pytest.mark.parametrize("mode", ["workbook", "catalog"])
def test_quote_request_requires_tax(mode):
    payload = _quote_payload(mode)
    validated = QuoteCalculationRequest.model_validate(payload)
    assert validated.tax.basis == "none"

    schema = QuoteCalculationRequest.model_json_schema()
    assert "tax" in schema["required"]

    omitted = dict(payload)
    omitted.pop("tax")
    with pytest.raises(ValidationError) as exc_info:
        QuoteCalculationRequest.model_validate(omitted)
    assert exc_info.value.errors()[0]["loc"] == ("tax",)

    without_authority = dict(payload)
    without_authority["tax"] = {"basis": "none"}
    with pytest.raises(ValidationError) as exc_info:
        QuoteCalculationRequest.model_validate(without_authority)
    assert exc_info.value.errors()[0]["loc"][0] == "tax"


def test_missing_tax_authority_is_structural_not_an_unknown_key():
    from core.employee_job_runner import quote_lacks_tax_authority
    from core.employee_money_terms import has_declared_tax_authority

    missing = {
        "teaching_snapshot": {"terms": {"currency": "USD", "freight": "20.00"}},
        "facts": [],
    }
    assert not has_declared_tax_authority(missing)
    context = {
        "objective": "Quote the requested quantities",
        "ready_operations": ["quote_calculation"],
        "missing_prerequisites": [],
    }
    assert quote_lacks_tax_authority(missing, context)

    # Existing valid terms, facts or invalid metadata stay on the normal path.
    for assignment in (
        {"teaching_snapshot": {"terms": {"tax_basis": "none"}}},
        {"teaching_snapshot": {"terms": {"tax_rate": "0.10"}}},
        {"teaching_snapshot": {"terms": {"tax_amount": "5.00"}}},
        {"teaching_snapshot": {"terms": {}},
         "facts": [{"fact_id": "tax_basis", "field_id": "tax_basis",
                    "evidence_state": "established", "value": "none"}]},
        {"teaching_snapshot": {"terms": {
            "tax_basis": {"value": "none", "role": "unknown_role"}}}},
    ):
        assert has_declared_tax_authority(assignment)
        assert not quote_lacks_tax_authority(assignment, context)

    assert not has_declared_tax_authority({
        "teaching_snapshot": {"terms": {"currency": "USD", "tax": "none"}}})
    assert not quote_lacks_tax_authority(missing, {
        **context, "ready_operations": ["invoice_reconciliation"]})
    assert not quote_lacks_tax_authority(missing, {
        **context, "missing_prerequisites": [{"operation": "quote_calculation"}]})


@pytest.mark.parametrize("margin, mixed_register, field, value", [
    (None, False, None, None), ("0.20", False, None, None),
    (None, True, None, None),
    (None, True, "MOQ", 3),
    (None, True, "Maximum Quantity", 1),
    (None, True, "Order Multiple", 3),
    (None, True, "Price Per Quantity", 100),
    (None, True, "MOQ", 2),
])
def test_quote_request_compiles_and_executes_from_full_evidence(
        env, source_authority, tmp_path, monkeypatch, margin, mixed_register,
        field, value):
    monkeypatch.setenv("ATOM_OFFICE_DIR", str(tmp_path))
    read = _verified_quote_evidence()
    objective = "Quote the held-out request"
    if mixed_register:
        objective = "Quote item ITEM-7 from supplier SUP-7 at the active price."
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Prices"
        sheet.append(["Item", "Supplier", "Status", "Qty", "Price", "Currency"])
        sheet.append(["ITEM-70", "SUP-7", "active", 2, 100, "CAD"])
        sheet.append(["ITEM-7", "SUP-7", "superseded", 2, 170, "USD"])
        sheet.append([None] * 6)
        sheet.append(["ITEM-7", "SUP-7", "active", 2, 100, "USD"])
        if field is not None:
            column = sheet.max_column + 1
            sheet.cell(row=1, column=column, value=field)
            sheet.cell(row=5, column=column, value=value)
        price_path = tmp_path / "prices.xlsx"
        workbook.save(price_path)
        read["result"] = _run(_workbook_read({
            "path": str(price_path), "sheet": "Prices",
            "resource_binding": {"resource_id": "heldout-prices"},
        }, {}))
        assert read["result"]["row_numbers"] == [2, 3, 5]
        read = source_authority.bind_path(
            read, price_path, resource_id="heldout-prices")
    else:
        read = bind_applied_read(read, source_authority, "heldout-prices.json")
    teaching = _terms_teaching()
    request = _quote_request()
    if margin is not None:
        teaching["terms"]["gross_margin"] = margin
        request.gross_margin = GrossMarginTerm(
            value=margin, authority_ref="gross_margin")
    quote_document = tmp_path / "customer-quote.docx"
    provenance = ({
        "requested_output": "document",
        "requested_output_path": str(quote_document),
        "requested_output_deliverable_id": "customer-quote",
    } if margin is not None else {})
    plan = new_assignment(
        objective=objective,
        employee_id="employee-1", workspace_id="ws_assign",
        tenant_id="tenant_assign", steps=[read],
        teaching_snapshot=teaching,
        authorized_actions=["retrieve", "calculate", "present"],
        provenance=provenance,
        completion_criteria=[{"kind": "required_work_complete"}])
    record = env["executor"].create_assignment(
        "conv-work-quote", plan["objective"], assignment=plan)
    run_id = record["run_id"]
    context = context_from_record(env["lifecycle"].get_task(run_id))
    assert context["stage"] == "follow_up"
    assert context["rules"]["evidence_only"] is False
    assert context["work_request_schemas"]
    initial = env["lifecycle"].get_assignment(run_id)
    patch = compile_work_request_patch(
        request, initial, context=context)
    assert patch["add_steps"][0]["inputs"]["rows"] == "${read.rows}"
    assert patch["add_steps"][1]["inputs"]["line_items"] == (
        f"${{{patch['add_steps'][0]['step_id']}.line_items}}")

    proposal = AdaptationProposal(
        decision="replan", reason="compute the exact quote",
        observation_ids=["evidence-read-1"],
        work_request=request)
    adopted = adopt_adaptation(env["lifecycle"], run_id, proposal)
    assert adopted["status"] == "applied"
    status = _run(env["executor"].execute(run_id))
    assignment = env["lifecycle"].get_assignment(run_id)
    calc = step_by_id(assignment, patch["add_steps"][1]["step_id"])
    if field is not None and (field != "MOQ" or value != 2):
        mapper = step_by_id(assignment, patch["add_steps"][0]["step_id"])
        assert mapper["status"] == "waiting"
        assert calc["status"] != "applied"
        assert assignment["status"] == "waiting"
        assert not quote_document.exists()
        return
    assert calc["status"] == "applied"
    expected = "462.50" if margin is not None else "370.00"
    if mixed_register:
        expected = "220.00"
        mapper = step_by_id(assignment, patch["add_steps"][0]["step_id"])
        line, = mapper["result"]["line_items"]
        assert line["source_ref"] == {
            "resource_id": "heldout-prices",
            "version": read["result"]["verification"]["version"],
            "sha256": read["result"]["sha256"],
            "sheet": "Prices",
            "row": 5,
        }
    assert Decimal(str(calc["result"]["value"])) == Decimal(expected)
    if margin is not None:
        assert calc["result"]["calculation_receipt"]["landed_cost"] == "370.00"
        assert calc["result"]["calculation_receipt"]["gross_margin"] == margin
        assert calc["result"]["rows"] == []
    assert status["assignment"]["status"] == "completed", [
        (step["step_id"], step["status"], (step.get("result") or {}).get("summary"))
        for step in assignment["steps"]
    ]
    if margin is not None:
        with ZipFile(quote_document) as document:
            text = document.read("word/document.xml").decode()
        assert "462.50" in text
        assert "370.00" not in text
        assert "gross_margin" not in text

        calc_inputs = dict(calc["inputs"], line_items=[{
            "item_id": "A", "quantity": "2", "unit": "each", "pack_size": "1",
            "unit_price": "100", "price_basis": "quoted", "currency": "USD",
        }])
        current = {"assignment": assignment, "teaching": teaching}
        changed = deepcopy(current)
        changed["teaching"]["terms"]["gross_margin"] = "0.25"
        missing = deepcopy(current)
        del missing["teaching"]["terms"]["gross_margin"]
        no_receipt = dict(calc_inputs, term_receipt=None)
        no_input = {key: value for key, value in calc_inputs.items() if key != "gross_margin"}
        for inputs, runtime_context, reason in (
            (calc_inputs, changed, "gross margin"),
            (calc_inputs, missing, "gross margin"),
            (no_receipt, current, "gross margin"),
            (no_input, current, "gross margin"),
        ):
            with pytest.raises(NeedsContext) as excinfo:
                _run(_quote_calculate(inputs, runtime_context))
            assert reason in excinfo.value.gap["reason"]

        for authority, value, reason in (
            ("freight", "0.20", "semantic role"),
            ("gross_margin", "0.30", "does not match"),
        ):
            request.gross_margin = GrossMarginTerm(value=value, authority_ref=authority)
            with pytest.raises(WorkRequestCompileError, match=reason):
                compile_work_request_patch(request, initial, context=context)
        invalid = deepcopy(initial)
        invalid["teaching_snapshot"]["terms"]["gross_margin"] = "1"
        request.gross_margin = GrossMarginTerm(value="1", authority_ref="gross_margin")
        with pytest.raises(WorkRequestCompileError, match="dimensionless fraction"):
            compile_work_request_patch(request, invalid)


def test_requested_artifact_waits_for_the_open_business_fact():
    read = _verified_quote_evidence()
    wait = new_step(
        step_id="await", title="Wait for receiving", operation_type="retrieve",
        adapter="assignment.wait", inputs={"correlation_id": "await-1"},
        effect="read_only")
    wait["status"] = "waiting"
    assignment = new_assignment(
        objective="Quote the held-out request and reconcile the invoice",
        steps=[read, wait], teaching_snapshot=_terms_teaching(),
        authorized_actions=["retrieve", "calculate"],
        provenance={
            "requested_output": "document",
            "requested_output_path": "/tmp/requested-output.docx",
            "requested_output_deliverable_id": "del-requested-output",
        })
    patch = compile_work_request_patch(
        _quote_request(), assignment, context={})
    assert not any(
        step.get("adapter") == "artifact.document"
        for step in patch["add_steps"])

    next(
        step for step in assignment["steps"]
        if step.get("step_id") == "await")["status"] = "applied"
    later = compile_work_request_patch(
        _quote_request(), assignment, context={})
    artifact = next(
        step for step in later["add_steps"]
        if step.get("adapter") == "artifact.document")
    calculation = next(
        step for step in later["add_steps"]
        if step.get("adapter") == "quote.calculate")
    assert artifact["depends_on"] == [calculation["step_id"]]


def test_registered_document_requires_both_business_results(monkeypatch):
    from core.canvas_capability_service import employee_workload_intent
    from core.employee_benchmark_evidence import registered_employee_assignment_workload

    monkeypatch.delenv("ATOM_EMPLOYEE_BENCHMARK_FILE", raising=False)
    task_id = "employee-heldout-two-domain-2026-11-02"
    workload = registered_employee_assignment_workload(task_id)
    objective = workload["scope"]["task_policy"]
    plan = new_assignment(
        objective=objective,
        steps=[_verified_quote_evidence(), *_verified_invoice_evidence()],
        teaching_snapshot=_terms_teaching(),
        authorized_actions=["retrieve", "calculate", "present"],
        provenance={
            "registered_employee_work": employee_workload_intent(task_id, objective),
            "requested_output": "document",
            "requested_output_path": "/tmp/requested-output.docx",
            "requested_output_deliverable_id": "del-requested-output",
        },
    )
    quote = compile_work_request_patch(_quote_request(), plan)
    assert not any(step["adapter"] == "artifact.document" for step in quote["add_steps"])
    calculation = next(
        step for step in quote["add_steps"] if step["adapter"] == "quote.calculate")
    plan["steps"].append({**calculation, "status": "applied"})

    reconciliation = compile_work_request_patch(_invoice_request(), plan)
    artifact = next(
        step for step in reconciliation["add_steps"] if step["adapter"] == "artifact.document")
    invoice = next(
        step for step in reconciliation["add_steps"] if step["adapter"] == "invoice.reconcile")
    assert set(artifact["inputs"]["result_step_ids"]) == {
        calculation["step_id"], invoice["step_id"],
    }


def test_quote_mapping_rejects_unknown_column_and_bad_terms():
    read = _verified_quote_evidence()
    assignment = new_assignment(
        objective="Quote", steps=[read],
        authorized_actions=["retrieve", "calculate"])
    bad = _quote_request().model_copy(update={
        "columns": {"item_id": "Item", "quantity": "MissingQty",
                    "unit_price": "Price"}})
    with pytest.raises(WorkRequestCompileError, match="MissingQty"):
        compile_work_request_patch(bad, assignment, context={})

    missing_freight_authority = _quote_request().model_copy(update={
        "freight": MoneyTerm(value="20.00", authority_ref="   ")})
    with pytest.raises(WorkRequestCompileError, match="authority"):
        compile_work_request_patch(
            missing_freight_authority, assignment, context={})

    missing_source = _quote_request().model_copy(update={
        "source_step_id": "absent"})
    with pytest.raises(WorkRequestCompileError, match="absent"):
        compile_work_request_patch(missing_source, assignment, context={})


def _invoice_evidence():
    po = new_step(
        step_id="po", title="Read PO", operation_type="retrieve",
        adapter="document.read", inputs={}, effect="read_only")
    po.update(status="applied", operation_id="op-po", result={
        "data": {"po_id": "PO-1", "vendor_id": "V-9"},
        "source_version": "po-v1",
        "coverage": {"complete": True, "known": True, "truncated": False}})
    invoice = new_step(
        step_id="invoice", title="Read invoice", operation_type="retrieve",
        adapter="document.read", inputs={}, effect="read_only")
    invoice.update(status="applied", operation_id="op-invoice", result={
        "data": {"invoice_id": "INV-1", "po_id": "PO-1", "quantity": "2",
                 "unit_price": "120.00", "freight": "30.00",
                 "currency": "USD"},
        "source_version": "inv-v1",
        "coverage": {"complete": True, "known": True, "truncated": False}})
    receiving = new_step(
        step_id="receiving", title="Read receiving",
        operation_type="retrieve", adapter="workbook.read",
        inputs={}, effect="read_only")
    receiving.update(status="applied", operation_id="op-receiving", result={
        "data": {"po_id": "PO-1", "received_quantity": "2"},
        "source_version": "rec-v1",
        "coverage": {"complete": True, "known": True, "truncated": False}})
    return po, invoice, receiving


def _verified_invoice_evidence(sources=None):
    po, invoice, receiving = _invoice_evidence()
    for step, resource_id, version in (
            (po, "po-1", "po-v1"),
            (invoice, "invoice-1", "inv-v1"),
            (receiving, "receiving-1", "rec-v1")):
        step["result"].update({
            "resource_id": resource_id,
            "source_version": version,
            "coverage": {"complete": True, "known": True,
                         "truncated": False},
            "verification": {
                "status": "verified", "resource_id": resource_id,
                "version": version, "coverage": {"complete": True}},
        })
    for step in (po, invoice, receiving):
        source = (sources or {}).get(step["step_id"])
        if source is not None:
            bind_applied_read(step, *source)
    return po, invoice, receiving


def _invoice_request():
    return InvoiceReconciliationRequest(
        operation="invoice_reconciliation",
        invoice_step_id="invoice",
        purchase_order_step_id="po",
        receiving_step_id="receiving",
        reason="reconcile the corrected invoice against receiving")


@pytest.mark.parametrize(
    "invoice_tax,expected_value",
    [
        ({}, "270.00"),
        ({"tax_total": "35.10", "total": "305.10"}, "305.10"),
    ],
)
def test_invoice_request_compiles_and_reconciles_full_evidence(
        env, source_authority, invoice_tax, expected_value):
    po, invoice, receiving = _verified_invoice_evidence(sources={
        "po": (source_authority, "po.json"),
        "invoice": (source_authority, "invoice.json"),
        "receiving": (source_authority, "receiving.json"),
    })
    invoice["result"]["data"].update(invoice_tax)
    plan = new_assignment(
        objective="Prepare the supported bill",
        employee_id="employee-1", workspace_id="ws_assign",
        tenant_id="tenant_assign", steps=[po, invoice, receiving],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[{"kind": "required_work_complete"}])
    record = env["executor"].create_assignment(
        "conv-work-invoice", plan["objective"], assignment=plan)
    run_id = record["run_id"]
    context = context_from_record(env["lifecycle"].get_task(run_id))
    proposal = AdaptationProposal(
        decision="replan", reason="reconcile accepted invoice evidence",
        observation_ids=["invoice-read-1"],
        work_request=_invoice_request())
    adopted = adopt_adaptation(env["lifecycle"], run_id, proposal)
    assert adopted["status"] == "applied"
    status = _run(env["executor"].execute(run_id))
    assignment = env["lifecycle"].get_assignment(run_id)
    reconcile = next(
        step for step in assignment["steps"]
        if step["adapter"] == "invoice.reconcile")
    assert reconcile["status"] == "applied"
    assert Decimal(str(reconcile["result"]["value"])) == Decimal(expected_value)
    assert status["assignment"]["status"] == "completed"


def test_work_request_rejects_model_authored_steps_and_bad_references():
    read = _verified_quote_evidence()
    assignment = new_assignment(
        objective="Quote", steps=[read],
        authorized_actions=["retrieve", "calculate"])
    proposal = AdaptationProposal(
        decision="replan", reason="bad mixed proposal",
        observation_ids=["o1"], work_request=_quote_request(),
        new_steps=[{
            "step_id": "forged", "title": "Forged", "operation_type":
            "calculate", "adapter": "quote.calculate", "inputs": {}}])
    context = build_employee_context(
        objective="Quote", sources=[], stage="follow_up",
        existing_step_ids=["read"])
    errors = _adaptation_errors(proposal, assignment, context)
    assert any("cannot be combined" in error for error in errors)

    forged = _quote_request().model_copy(update={"source_step_id": "forged"})
    with pytest.raises(WorkRequestCompileError, match="forged"):
        compile_work_request_patch(forged, assignment, context=context)


def test_context_previews_are_labeled_and_discovery_is_not_followup():
    discovery = build_employee_context(
        objective="Quote", sources=[{"resource_id": "prices",
                                     "row_count": 50}],
        stage="discovery")
    assert discovery["rules"]["evidence_only"] is True
    assert discovery["work_request_schemas"] == []
    assert discovery["sources"][0]["preview"]["sampled"] is True
    assert discovery["sources"][0]["preview"]["total_count"] == 50
    assert discovery["sources"][0]["preview"]["shown_count"] == 0
    assert discovery["sources"][0]["preview"]["omitted_count"] == 50

    follow = build_employee_context(
        objective="Quote", stage="follow_up",
        evidence_results=[{
            "step_id": "read", "rows": [
                {"Item": str(index)} for index in range(25)],
            "total_count": 25, "schema": [{"name": "Item"}]}])
    assert follow["rules"]["evidence_only"] is False
    assert follow["rules"]["can_propose_supported_work"] is True
    assert follow["work_request_schemas"]
    preview = follow["evidence_results"][0]["preview"]
    assert preview["sampled"] is True
    assert preview["total_count"] == 25
    assert preview["shown_count"] == 20
    assert preview["omitted_count"] == 5


def _term_assignment(read, *, terms=None, facts=None):
    teaching = new_teaching_snapshot(revision="term-test")
    if terms is not None:
        teaching["terms"] = terms
    return new_assignment(
        objective="Quote with bound terms", workspace_id="ws_assign",
        tenant_id="tenant_assign", teaching_snapshot=teaching,
        steps=[read], facts=facts or [],
        authorized_actions=["retrieve", "calculate"])


def test_money_terms_must_resolve_and_match_the_proposed_value():
    read = _verified_quote_evidence()
    assignment = _term_assignment(read, terms={
        "currency": "USD", "freight": "20.00", "tax_basis": "none"})
    missing = _quote_request().model_copy(update={
        "freight": MoneyTerm(value="20.00", authority_ref="missing-term")})
    with pytest.raises(WorkRequestCompileError, match="authority|resolve"):
        compile_work_request_patch(missing, assignment, context={})

    wrong_value = _quote_request().model_copy(update={
        "freight": MoneyTerm(value="21.00", authority_ref="freight")})
    with pytest.raises(WorkRequestCompileError, match="does not match"):
        compile_work_request_patch(wrong_value, assignment, context={})

    wrong_currency = _quote_request().model_copy(update={"currency": "EUR"})
    with pytest.raises(WorkRequestCompileError, match="currency"):
        compile_work_request_patch(wrong_currency, assignment, context={})

    missing_tax = _quote_request().model_copy(update={
        "tax": TaxTerm(basis="none", authority_ref="missing-tax")})
    with pytest.raises(WorkRequestCompileError, match="tax|authority|resolve"):
        compile_work_request_patch(missing_tax, assignment, context={})

    amount_tax = _quote_request().model_copy(update={
        "freight": MoneyTerm(value="0.00", authority_ref="freight"),
        "tax": TaxTerm(basis="amount", value="5.00",
                       authority_ref="tax_amount")})
    amount_assignment = _term_assignment(read, terms={
        "currency": "USD", "freight": "0.00", "tax_amount": "5.00"})
    assert compile_work_request_patch(
        amount_tax, amount_assignment, context={})["add_steps"]


def test_expired_fact_term_is_not_authority():
    read = _verified_quote_evidence()
    assignment = _term_assignment(read, terms={"currency": "USD"}, facts=[{
        "fact_id": "freight", "authority_ref": "freight",
        "value": "20.00", "evidence_state": "established",
        "source_refs": [{"resource_id": "agreement-1", "version": "v1"}],
        "validity": {"expires_at": "2020-01-01T00:00:00+00:00"},
    }])
    with pytest.raises(WorkRequestCompileError, match="expired"):
        compile_work_request_patch(_quote_request(), assignment, context={})


def _quote_assignment(teaching, read=None):
    return new_assignment(
        objective="Quote from accepted evidence",
        employee_id="employee-1", workspace_id="ws_assign",
        tenant_id="tenant_assign", steps=[read or _verified_quote_evidence()],
        teaching_snapshot=teaching,
        authorized_actions=["retrieve", "calculate"])


def test_quote_money_terms_must_resolve_and_match_accepted_values():
    teaching = _terms_teaching()
    assignment = _quote_assignment(teaching)

    unknown = _quote_request().model_copy(update={
        "freight": MoneyTerm(value="20.00",
                             authority_ref="held-out agreement")})
    with pytest.raises(WorkRequestCompileError, match="authority|accepted"):
        compile_work_request_patch(unknown, assignment, context={})

    wrong_amount = _quote_request().model_copy(update={
        "freight": MoneyTerm(value="99.00", authority_ref="freight")})
    with pytest.raises(WorkRequestCompileError, match="does not match"):
        compile_work_request_patch(wrong_amount, assignment, context={})

    wrong_currency = _quote_request().model_copy(update={"currency": "CAD"})
    with pytest.raises(WorkRequestCompileError, match="currency"):
        compile_work_request_patch(wrong_currency, assignment, context={})

    no_tax_support = _terms_teaching()
    no_tax_support["terms"] = {
        "currency": "USD", "freight": "20.00",
        "tax_basis": "rate", "tax_rate": "0.10",
    }
    assignment = _quote_assignment(no_tax_support)
    with pytest.raises(WorkRequestCompileError, match="tax"):
        compile_work_request_patch(_quote_request(), assignment, context={})

    zero_teaching = _terms_teaching()
    zero_teaching["terms"] = {
        "currency": "USD", "freight": "0.00", "tax_basis": "none",
    }
    zero = _quote_request().model_copy(update={
        "freight": MoneyTerm(value="0.00", authority_ref="freight")})
    patch = compile_work_request_patch(
        zero, _quote_assignment(zero_teaching), context={})
    assert patch["add_steps"][1]["inputs"]["freight"] == "0.00"


def test_work_request_rejects_unverified_or_skipped_evidence():
    unverified = _quote_evidence()
    assignment = _quote_assignment(_terms_teaching(), read=unverified)
    with pytest.raises(WorkRequestCompileError, match="verified"):
        compile_work_request_patch(_quote_request(), assignment, context={})

    skipped = _verified_quote_evidence()
    skipped["status"] = "skipped"
    assignment = _quote_assignment(_terms_teaching(), read=skipped)
    with pytest.raises(WorkRequestCompileError, match="applied"):
        compile_work_request_patch(_quote_request(), assignment, context={})

    po, invoice, receiving = _invoice_evidence()
    invoice_assignment = new_assignment(
        objective="Reconcile", steps=[po, invoice, receiving],
        workspace_id="ws_assign", tenant_id="tenant_assign",
        authorized_actions=["retrieve", "calculate"])
    with pytest.raises(WorkRequestCompileError, match="verified"):
        compile_work_request_patch(
            _invoice_request(), invoice_assignment, context={})


def test_invoice_request_can_compile_one_approved_bill_action(
        env, source_authority):
    from core.action_registry import action_registry
    from core.oracle import OracleResult, register_postcondition

    calls = []

    async def create_bill(arguments, context):
        calls.append(dict(arguments))
        return {
            "status": "applied", "action_result": "applied",
            "provider_state": "accepted", "provider_ref": "bill-1",
            "remote_id": "bill-1",
            "verification": {"status": "verified"},
            "data": {"bill_id": "bill-1", "total": arguments.get("total")},
        }

    async def verify_bill(ctx):
        return OracleResult(
            "books.create_bill",
            ctx.get("action_result") == "applied"
            and bool(ctx.get("remote_id")),
            "controlled provider returned a readback receipt",
        )

    action_registry.register(
        "books.create_bill", create_bill,
        effects=[{"effect": "create", "object": "bill"}])
    register_postcondition("books.create_bill")(verify_bill)
    po, invoice, receiving = _verified_invoice_evidence(sources={
        "po": (source_authority, "po.json"),
        "invoice": (source_authority, "invoice.json"),
        "receiving": (source_authority, "receiving.json"),
    })
    teaching = new_teaching_snapshot(revision="invoice-terms-1")
    plan = new_assignment(
        objective="Prepare the supported bill",
        employee_id="employee-1", workspace_id="ws_assign",
        tenant_id="tenant_assign", steps=[po, invoice, receiving],
        teaching_snapshot=teaching,
        authorized_actions=["retrieve", "calculate", "outbound"],
        completion_criteria=[{"kind": "required_work_complete"}])
    record = env["executor"].create_assignment(
        "conv-invoice-bill", plan["objective"], assignment=plan)
    run_id = record["run_id"]
    assignment = env["lifecycle"].get_assignment(run_id)
    context = {
        "task_version": int(record["task_version"]),
        "plan_revision": int(assignment["plan_revision"]),
        "action_views": [{"action": "books.create_bill",
                          "effect": "external"}],
        "authorized_actions": ["outbound"],
    }
    request = _invoice_request().model_copy(update={
        "bill_action": "books.create_bill"})
    patch = compile_work_request_patch(
        request, assignment, context=context)
    assert patch["add_steps"][-1]["adapter"] == "action.registry"
    assert patch["add_steps"][-1]["effect"] == "external"
    assert patch["add_steps"][-1]["approval_required"] is True

    adopted = adopt_adaptation(
        env["lifecycle"], run_id,
        AdaptationProposal(
            decision="replan", reason="prepare one supported bill",
            observation_ids=["invoice-bill-1"], work_request=request))
    assert adopted["status"] == "applied"
    waiting = _run(env["executor"].execute(run_id))
    assert waiting["assignment"]["status"] == "waiting", waiting
    env["executor"].approve_step(
        run_id, patch["add_steps"][-1]["step_id"], approved_by="owner")
    completed = _run(env["executor"].execute(run_id))
    assert completed["assignment"]["status"] == "completed", completed
    assert len(calls) == 1
    assert calls[0]["total"] == "270.00"
    assert calls[0]["vendor_id"] == "V-9"


@pytest.mark.parametrize("fact,proposed_party,valid_order", [
    ("receiving quantity", "warehouse", True),
    ("receiving quantity for PO-1", "supplier", True),
    ("receiving quantity for PO-10", "supplier", False),
])
def test_receiving_reply_supplies_reconciliation_evidence(
        env, source_authority, fact, proposed_party, valid_order):
    from core.employee_patch import PlanPatchError
    from core.employee_work_requests import AwaitEvidenceRequest

    po, invoice, _ = _verified_invoice_evidence(sources={
        "po": (source_authority, "po.json"),
        "invoice": (source_authority, "invoice.json"),
    })
    plan = new_assignment(
        objective=("Reconcile invoice INV-1 against purchase order PO-1 "
                   "only after warehouse confirmation of the receiving quantity."),
        employee_id="employee-1", workspace_id="ws_assign",
        tenant_id="tenant_assign", steps=[po, invoice],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[{"kind": "required_work_complete"}],
    )
    executor = env["executor"]
    lifecycle = env["lifecycle"]
    run_id = executor.create_assignment(
        "conv-receiving", plan["objective"], assignment=plan)["run_id"]
    wait = AwaitEvidenceRequest(
        operation="await_evidence", fact=fact,
        subject="purchase order PO-1", expected_from=proposed_party,
        expected_answer_type="text", blocks="invoice reconciliation",
        blocks_operation="invoice_reconciliation",
    )
    proposal = AdaptationProposal(
        decision="replan", reason="wait for warehouse receiving quantity",
        observation_ids=["receiving-required"], work_request=wait)
    if not valid_order:
        with pytest.raises(PlanPatchError, match="verified purchase order"):
            adopt_adaptation(lifecycle, run_id, proposal)
        assert not any(step["adapter"] == "assignment.wait"
                       for step in lifecycle.get_assignment(run_id)["steps"])
        return
    assert adopt_adaptation(lifecycle, run_id, proposal)["status"] == "applied"
    _run(executor.execute(run_id))
    saved = lifecycle.get_assignment(run_id)
    wait_step, = [step for step in saved["steps"]
                  if step["adapter"] == "assignment.wait"]
    assert wait_step["waiting"]["party"] == "warehouse"
    assert wait_step["waiting"]["fact"] == "receiving quantity"
    correlation = wait_step["waiting"]["correlation_id"]
    from core.employee_job_runner import receiving_wait_covers_prerequisites
    from core.employee_proposal import operation_capabilities

    missing = [capability for capability in operation_capabilities(saved)
               if capability["status"] == "missing"]
    assert receiving_wait_covers_prerequisites(saved, missing)
    from core.employee_proposal import context_from_record

    narrowed = context_from_record(lifecycle.get_task(run_id))
    assert not narrowed["ready_operations"]
    assert receiving_wait_covers_prerequisites(
        saved, narrowed["missing_prerequisites"])

    assert not receiving_wait_covers_prerequisites(saved, [
        {**missing[0], "missing": ["receiving", "invoice"]},
    ])
    assert not receiving_wait_covers_prerequisites(saved, [
        {**missing[0], "known_identities": {"purchase_order.po_id": "PO-10"}},
    ])


    rejection = executor.record_external_response(
        run_id, correlation, response="no quantity yet", source="warehouse",
        reply_id="non-numeric")
    assert rejection["status"] == "conflict"
    assert rejection["conflict"]["reason"] == "invalid_answer_type"

    reply = {"response": "Received two units", "source": "warehouse",
             "value": "2", "reply_id": "accepted-warehouse-receiving"}
    assert executor.record_external_response(
        run_id, correlation, **reply)["status"] == "resumed"
    _run(executor.execute(run_id))
    accepted = lifecycle.get_assignment(run_id)
    data = step_by_id(accepted, wait_step["step_id"])["result"]["data"]
    assert data["po_id"] == "PO-1"
    assert data["received_quantity"] == "2"
    saved_reply = step_by_id(accepted, wait_step["step_id"])["external_response"]
    assert data["version"] == saved_reply["material_sha256"]
    assert executor.record_external_response(
        run_id, correlation, **reply)["replayed"] is True

    from core.employee_job_runner import evidence_observations

    observations = evidence_observations({"assignment": accepted})
    observed, = [entry for entry in observations
                 if entry["step_id"] == wait_step["step_id"]]
    assert observed["source_refs"] == [{
        "resource_id": f"external-reply:{correlation}", "version": data["version"],
    }]
    altered = deepcopy(accepted)
    step_by_id(altered, wait_step["step_id"])["result"]["data"]["received_quantity"] = "3"
    assert all(entry["step_id"] != wait_step["step_id"]
               for entry in evidence_observations({"assignment": altered}))

    capability, = [item for item in operation_capabilities(accepted)
                   if item["operation"] == "invoice_reconciliation"]
    assert capability["status"] == "ready"
    assert capability["roles"]["receiving"] == [wait_step["step_id"]]
    unbound = deepcopy(accepted)
    step_by_id(unbound, wait_step["step_id"])["external_response"].pop("receiving_record")
    capability, = [item for item in operation_capabilities(unbound)
                   if item["operation"] == "invoice_reconciliation"]
    assert "receiving" in capability["missing"]

    request = _invoice_request()
    proposal = AdaptationProposal(
        decision="replan", reason="reconcile using the recorded receiving reply",
        observation_ids=["receiving-accepted"], work_request=request)
    adopted = adopt_adaptation(lifecycle, run_id, proposal)
    assert adopted["status"] == "applied", adopted
    _run(executor.execute(run_id))
    final = lifecycle.get_assignment(run_id)
    reconcile, = [step for step in final["steps"]
                  if step["adapter"] == "invoice.reconcile"]
    assert final["status"] == "completed"
    assert reconcile["result"]["value"] == "270.00"


@pytest.mark.parametrize("subject", ["purchase order PO-10", "purchase order po-1", "INV-1"])
def test_receiving_reply_does_not_bind_a_different_po(subject):
    from core.employee_business_outcomes import receiving_wait_purchase_order

    assert receiving_wait_purchase_order([{
        "operation": "invoice_reconciliation",
        "correlation_id": "await-exact",
        "fact": "receiving quantity",
        "subject_identity": {"po_id": "PO-1", "invoice_id": "INV-1"},
    }], correlation_id="await-exact", fact="receiving quantity",
       subject=subject) == ""

def test_invoice_role_bindings_resolve_from_evidence_shape():
    """The model names the operation; the compiler resolves mechanical roles.

    Accepting a model's arbitrary step ordering would bind invoice data as a
    purchase order. The compiler resolves each role from the accepted
    structured fields and records the corrected binding.
    """
    po, invoice, receiving = _verified_invoice_evidence()
    assignment = new_assignment(
        objective="Reconcile the invoice",
        employee_id="employee-1", workspace_id="ws_assign",
        tenant_id="tenant_assign", steps=[po, invoice, receiving],
        authorized_actions=["retrieve", "calculate"])
    request = _invoice_request().model_copy(update={
        "invoice_step_id": "po",
        "purchase_order_step_id": "receiving",
        "receiving_step_id": "invoice",
    })
    patch = compile_work_request_patch(request, assignment, context={})
    reconcile = patch["add_steps"][0]
    assert reconcile["inputs"]["invoice"] == "${invoice.data}"
    assert reconcile["inputs"]["purchase_order"] == "${po.data}"
    assert reconcile["inputs"]["receiving"] == "${receiving.data}"
    assert reconcile["depends_on"] == ["invoice", "po", "receiving"]
    assert {
        "kind": "resolved_invoice_evidence",
        "invoice_step_id": "invoice",
        "purchase_order_step_id": "po",
        "receiving_step_id": "receiving",
    } in patch["observations"]


def test_invoice_wrong_purchase_order_identity_is_refused():
    po, invoice, receiving = _verified_invoice_evidence()
    invoice["result"]["data"]["po_id"] = "PO-OTHER"
    assignment = new_assignment(
        objective="Reconcile the invoice",
        employee_id="employee-1", workspace_id="ws_assign",
        tenant_id="tenant_assign", steps=[po, invoice, receiving],
        authorized_actions=["retrieve", "calculate"])
    with pytest.raises(WorkRequestCompileError, match="not the accepted"):
        compile_work_request_patch(
            _invoice_request(), assignment, context={})


def test_quote_mapping_resolves_type_swapped_unfamiliar_headers():
    read = _verified_quote_evidence()
    read["result"]["rows"] = [
        {"Product": "A", "Units": 2, "ApprovedCost": "100.00",
         "Currency": "USD"},
        {"Product": "B", "Units": 3, "ApprovedCost": "55.00",
         "Currency": "USD"},
    ]
    read["result"]["schema"] = [
        {"column": column} for column in (
            "Product", "Units", "ApprovedCost", "Currency")]
    assignment = new_assignment(
        objective="Quote from unfamiliar headers",
        employee_id="employee-1", workspace_id="ws_assign",
        tenant_id="tenant_assign", steps=[read],
        teaching_snapshot=_terms_teaching(),
        authorized_actions=["retrieve", "calculate"])
    swapped = _quote_request().model_copy(update={
        "columns": QuoteColumns(
            item_id="ApprovedCost", quantity="Currency",
            unit_price="Product"),
    })
    patch = compile_work_request_patch(swapped, assignment, context={})
    mapping = patch["add_steps"][0]["inputs"]["columns"]
    assert mapping["item_id"] == "Product"
    assert mapping["quantity"] == "Units"
    assert mapping["unit_price"] == "ApprovedCost"
    assert any(
        item.get("kind") == "resolved_quote_columns"
        for item in patch["observations"])


def _currency_read(currencies):
    read = _verified_quote_evidence()
    for row, currency in zip(read["result"]["rows"], currencies):
        row["Currency"] = currency
    return read


def test_quote_currency_preserves_observed_values_and_refuses_conflicts():
    # Same-currency positive: the mapped column is preserved.
    usd = compile_work_request_patch(
        _quote_request(),
        _quote_assignment(_terms_teaching(), read=_currency_read(
            ["USD", "USD"])), context={})
    assert usd["add_steps"][0]["inputs"]["columns"]["currency"] == "Currency"

    # CAD source under a USD request must refuse, never relabel.
    with pytest.raises(WorkRequestCompileError, match="conflicts"):
        compile_work_request_patch(
            _quote_request(),
            _quote_assignment(_terms_teaching(), read=_currency_read(
                ["CAD", "CAD"])), context={})

    # Mixed currencies are also a conflict, not a majority vote.
    with pytest.raises(WorkRequestCompileError, match="conflicts"):
        compile_work_request_patch(
            _quote_request(),
            _quote_assignment(_terms_teaching(), read=_currency_read(
                ["USD", "CAD"])), context={})

    # Malformed observed currency refuses instead of inheriting USD.
    with pytest.raises(WorkRequestCompileError, match="malformed"):
        compile_work_request_patch(
            _quote_request(),
            _quote_assignment(_terms_teaching(), read=_currency_read(
                ["US", "USD"])), context={})

    # A valid CAD twin is supported when the job itself is CAD.
    cad_teaching = _terms_teaching()
    cad_teaching["terms"]["currency"] = "CAD"
    cad_request = _quote_request().model_copy(update={"currency": "CAD"})
    cad = compile_work_request_patch(
        cad_request,
        _quote_assignment(cad_teaching, read=_currency_read(
            ["CAD", "CAD"])), context={})
    assert cad["add_steps"][0]["inputs"]["columns"]["currency"] == "Currency"
    assert cad["add_steps"][1]["inputs"]["currency"] == "CAD"


def test_quote_omitted_currency_still_requires_authorized_currency():
    payload = _quote_request().model_dump(exclude={"currency"})
    request = QuoteCalculationRequest.model_validate(payload)
    assert request.currency is None
    teaching = _terms_teaching()
    patch = compile_work_request_patch(request, _quote_assignment(teaching))
    assert patch["add_steps"][1]["inputs"]["currency"] == "USD"

    wrong = QuoteCalculationRequest.model_validate({**payload, "currency": "CAD"})
    with pytest.raises(WorkRequestCompileError, match="accepted teaching currency"):
        compile_work_request_patch(wrong, _quote_assignment(teaching))

    del teaching["terms"]["currency"]
    with pytest.raises(WorkRequestCompileError, match="currency"):
        compile_work_request_patch(request, _quote_assignment(teaching))


def test_quote_missing_currency_column_inherits_only_explicit_job_default():
    read = _verified_quote_evidence()
    read["result"]["rows"] = [
        {"Item": "A", "Qty": 2, "Price": 100},
        {"Item": "B", "Qty": 3, "Price": 50},
    ]
    read["result"]["schema"] = [
        {"column": column} for column in ("Item", "Qty", "Price")]
    request = _quote_request().model_copy(update={
        "columns": QuoteColumns(
            item_id="Item", quantity="Qty", unit_price="Price")})
    patch = compile_work_request_patch(
        request, _quote_assignment(_terms_teaching(), read=read), context={})
    assert "currency" not in patch["add_steps"][0]["inputs"]["columns"]
    assert patch["add_steps"][0]["inputs"]["defaults"]["currency"] == "USD"


def test_executor_refuses_currency_changed_after_compilation(
        env, source_authority):
    import asyncio

    from core.employee_adaptation import AdaptationProposal, adopt_adaptation

    read = bind_applied_read(
        _verified_quote_evidence(), source_authority,
        "heldout-prices-usd.json")
    assignment = _quote_assignment(_terms_teaching(), read=read)
    record = env["executor"].create_assignment(
        "conv-currency-change", assignment["objective"],
        assignment=assignment)
    run_id = record["run_id"]
    adopted = adopt_adaptation(
        env["lifecycle"], run_id,
        AdaptationProposal(
            decision="replan", reason="quote from accepted USD evidence",
            observation_ids=["currency-change-1"],
            work_request=_quote_request()))
    assert adopted["status"] == "applied", adopted

    def change_currency(record, current):
        for step in current.get("steps") or []:
            if step.get("step_id") == "read":
                for row in (step.get("result") or {}).get("rows") or []:
                    row["Currency"] = "CAD"
        return current, None

    env["lifecycle"].mutate_assignment(
        run_id, change_currency, rationale="source currency changed")
    result = asyncio.run(env["executor"].execute(run_id))
    final = env["lifecycle"].get_assignment(run_id)
    calculate = next(
        step for step in final["steps"]
        if step.get("adapter") == "quote.calculate")
    assert result["assignment"]["status"] != "completed"
    assert calculate["status"] != "applied"
    assert not (calculate.get("result") or {}).get("value")


def test_mapped_unit_cannot_be_defaulted_over_empty_source_value():
    read = _verified_quote_evidence()
    read["result"]["rows"][0]["Unit"] = ""
    read["result"]["schema"].append({"column": "Unit"})
    request = _quote_request().model_copy(update={
        "columns": QuoteColumns(
            item_id="Item", quantity="Qty", unit_price="Price",
            currency="Currency", unit="Unit")})
    with pytest.raises(WorkRequestCompileError, match="no default substitution"):
        compile_work_request_patch(
            request, _quote_assignment(_terms_teaching(), read=read),
            context={})


def test_valid_cad_twin_executes_without_relabelling(env, source_authority):
    import asyncio

    from core.employee_adaptation import AdaptationProposal, adopt_adaptation

    read = _verified_quote_evidence()
    for row in read["result"]["rows"]:
        row["Currency"] = "CAD"
    bind_applied_read(read, source_authority, "heldout-prices-cad.json")
    teaching = _terms_teaching()
    teaching["terms"]["currency"] = "CAD"
    assignment = _quote_assignment(teaching, read=read)
    record = env["executor"].create_assignment(
        "conv-currency-cad", assignment["objective"],
        assignment=assignment)
    run_id = record["run_id"]
    request = _quote_request().model_copy(update={"currency": "CAD"})
    adopted = adopt_adaptation(
        env["lifecycle"], run_id,
        AdaptationProposal(
            decision="replan", reason="quote from accepted CAD evidence",
            observation_ids=["currency-cad-1"], work_request=request))
    assert adopted["status"] == "applied", adopted
    result = asyncio.run(env["executor"].execute(run_id))
    assert result["assignment"]["status"] == "completed", result
    final = env["lifecycle"].get_assignment(run_id)
    calculate = next(
        step for step in final["steps"]
        if step.get("adapter") == "quote.calculate")
    assert calculate["result"]["value"] == "370.00"
    assert (calculate["result"].get("currency")
            or calculate["result"].get("unit")) == "CAD"


@pytest.mark.parametrize("active_count", [0, 1, 2])
@pytest.mark.parametrize("item_field, quantity_field, price_field", [
    ("Item", "Qty", "Price"), ("ITEM-7", "3", "$10.99"),
])
def test_current_exact_quote_uses_verified_item_supplier_and_status(active_count, item_field, quantity_field, price_field):
    request = _quote_request()
    request = request.model_copy(update={
        "source_step_id": "stale",
        "columns": request.columns.model_copy(update={
            "item_id": item_field, "quantity": quantity_field, "unit_price": price_field,
        }),
    })

    def register(step_id, item, status):
        step = _verified_quote_evidence()
        step["step_id"] = step_id
        step["result"]["rows"] = [{
            "Item": item, "Qty": 1, "Price": 50, "Currency": "USD",
            "Supplier": "SUP-7", "Status": status,
        }]
        return step

    assignment = _quote_assignment(_terms_teaching(), read=register(
        "stale", "ITEM-7", "superseded"))
    assignment["objective"] = (
        "Quote exact item ITEM-7 from supplier SUP-7. Use the active approved entry."
    )
    assignment["steps"].append(register("similar", "ITEM-70", "active"))
    assignment["steps"].extend(
        register(f"current-{i}", "ITEM-7", "active") for i in range(active_count)
    )
    if active_count != 1:
        with pytest.raises(WorkRequestCompileError, match="exactly one verified source"):
            compile_work_request_patch(request, assignment)
    else:
        patch = compile_work_request_patch(request, assignment)
        mapper = next(step for step in patch["add_steps"]
                      if step["adapter"] == "quote.lines_from_rows")
        assert mapper["depends_on"] == ["current-0"]
        assert mapper["inputs"]["columns"] == {
            "item_id": "Item", "quantity": "Qty", "unit_price": "Price",
            "currency": "Currency",
        }


@pytest.mark.parametrize("extra", [
    None, {"Status": "active"}, {"Status": ""}, {"Price Status": "superseded"},
    {"Vendor": "SUP-8"}, {"Supplier.1": "SUP-8"}, {"Supplier_2": "SUP-8"},
    {"Status.1": "expired"}, {"Status_2": "expired"},
])
def test_current_quote_mixed_register_retains_only_the_exact_active_row(extra):
    import asyncio

    read = _verified_quote_evidence()
    active = {
        "Item": "ITEM-7", "Supplier": "SUP-7", "Status": "active",
        "Qty": 1, "Price": 50, "Currency": "USD", "__row": 4,
    }
    read["result"]["rows"] = [
        {**active, "Item": "ITEM-70", "Currency": "CAD", "__row": 2},
        {**active, "Status": "superseded", "Price": 99, "__row": 3},
        active,
        {**active, "Supplier": "SUP-8", "Price": 101, "__row": 5},
    ]
    if extra is not None:
        read["result"]["rows"].append({**active, **extra, "__row": 6})
    assignment = _quote_assignment(_terms_teaching(), read=read)
    assignment["objective"] = (
        "Quote item ITEM-7 from supplier SUP-7 at the active approved price."
    )
    request = _quote_request()
    if extra is not None:
        reason = ("exactly one verified source" if extra == {"Status": "active"}
                  else "missing or conflicting status or supplier")
        with pytest.raises(WorkRequestCompileError, match=reason):
            compile_work_request_patch(request, assignment)
        return

    patch = compile_work_request_patch(request, assignment)
    mapper = next(step for step in patch["add_steps"]
                  if step["adapter"] == "quote.lines_from_rows")
    inputs = {**mapper["inputs"], "rows": read["result"]["rows"]}
    mapped = asyncio.run(core.quote_rows._lines_from_rows(inputs, {}))
    assert mapped["selected_count"] == 1
    line, = mapped["line_items"]
    assert line["unit_price"] == "50"
    assert line["source_ref"]["row"] == 4
    for rows in (
        inputs["rows"] + [active],
        inputs["rows"] + [{**active, "Status": ""}],
        inputs["rows"] + [{**active, "Price Status": "superseded"}],
        inputs["rows"][:2],
    ):
        with pytest.raises(NeedsContext):
            asyncio.run(core.quote_rows._lines_from_rows(
                {**inputs, "rows": rows}, {}))


def _line_evidence(source_authority, split):
    po, invoice, receiving = _verified_invoice_evidence(sources={
        "po": (source_authority, "po.json"),
        "invoice": (source_authority, "invoice.json"),
        "receiving": (source_authority, "receiving.json"),
    })

    po_data = po["result"]["data"]
    po_data.clear()
    po_data.update({
        "po_id": "PO-1",
        "vendor_id": "V-9",
        "line_items": [
            {"item_id": "A", "unit": "kg",
             "quantity": "2", "unit_price": "10.00"},
            {"item_id": "B", "unit": "cases",
             "quantity": "3", "unit_price": "5.00"},
        ],
    })

    invoice_data = invoice["result"]["data"]
    invoice_data.clear()
    invoice_data.update({
        "invoice_id": "INV-1",
        "po_id": "PO-1",
        "currency": "USD",
        "freight": "5",
        "tax_total": "3",
        "total": "43",
        "line_items": [
            {"item_id": "A", "unit": "kg",
             "quantity": "2", "unit_price": "10.00"},
            {"item_id": "B", "unit": "cases",
             "quantity": "3", "unit_price": "5.00"},
        ],
    })

    receiving_data = receiving["result"]["data"]
    receiving_data.clear()
    receiving_data.update({
        "po_id": "PO-1",
        "status": "received",
        "line_items": [
            {"item_id": "B", "unit": "cases", "received_quantity": "3"},
            {"item_id": "A", "unit": "kg", "received_quantity": "2"},
        ],
    })

    extras = []
    if split:
        receiving_data["receive_id"] = "R1"
        receiving_data["line_items"][1]["received_quantity"] = "0.75"
        extra = _verified_invoice_evidence()[2]
        extra.update(step_id="receipt2", operation_id="op-receipt2")
        extra["result"].update(resource_id="R2", source_version="rec-v2")
        extra["result"]["verification"].update(resource_id="R2", version="rec-v2")
        extra["result"]["data"] = {
            "po_id": "PO-1", "receive_id": "R2", "status": "received",
            "line_items": [{"item_id": "A", "unit": "kg",
                            "received_quantity": "1.25"}],
        }
        bind_applied_read(extra, source_authority, "arrival2.json")
        extras.append(extra)

    return po, invoice, receiving, extras


@pytest.mark.parametrize("split", [False, True])
def test_invoice_line_items_full_assignment_without_bill(env, source_authority, split):
    po, invoice, receiving, extras = _line_evidence(source_authority, split)
    plan = new_assignment(
        objective="Prepare the supported bill",
        employee_id="employee-1", workspace_id="ws_assign",
        tenant_id="tenant_assign", steps=[po, invoice, receiving, *extras],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[{"kind": "required_work_complete"}])
    with pytest.raises(WorkRequestCompileError, match="line_items"):
        compile_work_request_patch(
            _invoice_request().model_copy(update={"bill_action": "books.create_bill"}),
            plan, context={})
    record = env["executor"].create_assignment(
        "conv-work-invoice-lines", plan["objective"], assignment=plan)
    run_id = record["run_id"]
    proposal = AdaptationProposal(
        decision="replan", reason="reconcile accepted invoice evidence",
        observation_ids=["invoice-read-1"],
        work_request=_invoice_request().model_copy(update={
            "additional_receipt_steps": ["receipt2"] if split else []}))
    adopted = adopt_adaptation(env["lifecycle"], run_id, proposal)
    assert adopted["status"] == "applied"
    status = _run(env["executor"].execute(run_id))
    assignment = env["lifecycle"].get_assignment(run_id)
    reconcile = next(
        step for step in assignment["steps"]
        if step["adapter"] == "invoice.reconcile")
    assert reconcile["status"] == "applied"
    assert Decimal(str(reconcile["result"]["value"])) == Decimal("43.00")
    if split:
        sources = reconcile["result"]["data"]["receipt_contributions"]
        assert [source["receive_id"] for source in sources] == ["R1", "R2"]
    line_items = reconcile["result"]["data"]["line_items"]
    assert [line["item_id"] for line in line_items] == ["A", "B"]
    assert "bill" not in reconcile["result"]["data"]
    assert not any(
        step.get("effect") == "external"
        for step in assignment["steps"])
    assert status["assignment"]["status"] == "completed"


def _additional_receiving_evidence(source_authority):
    po, invoice, receiving, extras = _line_evidence(source_authority, True)
    return po, invoice, receiving, extras[0]


def test_compile_work_request_patch_with_additional_receiving(
        source_authority):
    po, invoice, receiving, extra = _additional_receiving_evidence(
        source_authority)
    plan = new_assignment(
        objective="Prepare the supported bill",
        employee_id="employee-1", workspace_id="ws_assign",
        tenant_id="tenant_assign", steps=[po, invoice, receiving, extra],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[{"kind": "required_work_complete"}])
    request = _invoice_request().model_copy(
        update={"additional_receipt_steps": ["receipt2"]})

    patch = compile_work_request_patch(request, plan, context={})
    reconcile = next(
        step for step in patch["add_steps"]
        if step["adapter"] == "invoice.reconcile")

    depends_on = reconcile["depends_on"]
    requires = reconcile["requires"]
    inputs = reconcile["inputs"]
    additional = inputs["additional_receiving"]

    assert "receipt2" in str(depends_on)
    assert "receipt2" in str(requires)
    assert isinstance(additional, list)
    assert len(additional) == 1
    assert "receipt2" in str(additional[0])


@pytest.mark.parametrize("case", [
    "unverified_extra",
    "reused_id",
    "wrong_po",
    "bill_action", "wrong_invoice",
])
def test_compile_work_request_patch_rejects_invalid_additional_receiving(
        source_authority, case):
    po, invoice, receiving, extra = _additional_receiving_evidence(
        source_authority)
    request = _invoice_request().model_copy(
        update={"additional_receipt_steps": ["receipt2"]})

    if case == "unverified_extra":
        extra["result"]["coverage"] = {
            "complete": False, "known": True, "truncated": False}
        extra["result"]["verification"] = {
            "status": "unverified",
            "resource_id": "receiving-2",
            "version": "rec-v2",
            "coverage": {"complete": False},
        }
    elif case == "reused_id":
        request = request.model_copy(update={
            "additional_receipt_steps": [receiving["step_id"]]})
    elif case == "wrong_po":
        extra["result"]["data"]["po_id"] = "PO-2"
    elif case == "wrong_invoice":
        request = request.model_copy(update={"invoice_step_id": "bad-id"})
    elif case == "bill_action":
        request = request.model_copy(
            update={"bill_action": "books.create_bill"})
    else:
        raise AssertionError(f"unhandled case {case}")

    plan = new_assignment(
        objective="Prepare the supported bill",
        employee_id="employee-1", workspace_id="ws_assign",
        tenant_id="tenant_assign", steps=[po, invoice, receiving, extra],
        authorized_actions=["retrieve", "calculate"],
        completion_criteria=[{"kind": "required_work_complete"}])
    with pytest.raises(WorkRequestCompileError):
        compile_work_request_patch(request, plan, context={})


def _verified_catalog_price_evidence(*, rows=None):
    """Fictional price sheet read with complete verified price proof."""
    price_rows = rows if rows is not None else [{
        "Item": "FICT-ALPHA", "Price": "12.50", "Currency": "USD",
        "Unit": "each", "Price Basis": "contract", "Pack Size": "1",
        "Qty": "999", "Shipment Weight": "4242", "__sheet_row": 2,
    }, {
        "Item": "FICT-BETA", "Price": "4.00", "Currency": "USD",
        "Unit": "case", "Price Basis": "contract", "Pack Size": "1",
        "Qty": "888", "Shipment Weight": "1717", "__sheet_row": 3,
    }]
    read = new_step(
        step_id="prices", title="Read fictional price sheet",
        operation_type="retrieve", adapter="dataset.read",
        inputs={"resource_binding": {
            "resource_id": "fictional-price-sheet",
            "sheet": "FictionalSheet",
        }},
        effect="read_only")
    read["status"] = "applied"
    read["operation_id"] = "op-prices"
    read["result"] = {
        "rows": price_rows,
        "schema": [{"column": column} for column in (
            "Item", "Price", "Currency", "Unit", "Price Basis",
            "Pack Size", "Qty", "Shipment Weight")],
        "coverage": {"complete": True, "known": True, "truncated": False},
        "truncated": False,
        "matched_count": len(price_rows),
        "resource_id": "fictional-price-sheet",
        "source_version": "fictional-v1",
        "verification": {
            "status": "verified",
            "resource_id": "fictional-price-sheet",
            "version": "fictional-v1",
            "sheet": "FictionalSheet",
            "coverage": {"complete": True, "known": True,
                         "truncated": False},
        },
    }
    return read


def _catalog_request(**updates):
    payload = {
        "operation": "quote_calculation",
        "mode": "catalog",
        "source_step_id": "prices",
        "price_lookup": {
            "item_column": "Item", "price_column": "Price",
            "currency_column": "Currency",
        },
        "currency": "USD",
        "freight": MoneyTerm(value="20.00", authority_ref="freight"),
        "tax": TaxTerm(basis="none", authority_ref="tax_basis"),
        "reason": "quote exact requester quantities from verified prices",
    }
    payload.update(updates)
    return QuoteCalculationRequest.model_validate(payload)


def _requester_provenance(
        lines, requester_id="employee-1", confirmed_price_currency=None):
    record = {
        "requester_id": requester_id,
        "lines": lines,
    }
    provenance = {
        "requester_id": requester_id,
        "requested_quote_lines": record,
    }
    if confirmed_price_currency is not None:
        record["confirmed_price_currency"] = confirmed_price_currency
        provenance["confirmed_price_currency"] = confirmed_price_currency
    return provenance


def _catalog_assignment(
        read=None, lines=None, requester_id="employee-1",
        confirmed_price_currency=None):
    lines = lines if lines is not None else [{
        "item_id": "FICT-ALPHA", "quantity": "7.5", "unit": "each",
        "price_basis": "contract", "pack_size": 1, "currency": "USD",
    }, {
        "item_id": "FICT-BETA", "quantity": "2", "unit": "case",
        "price_basis": "contract", "pack_size": 1, "currency": "USD",
    }]
    return new_assignment(
        objective="Quote the requested quantities",
        employee_id="employee-1", workspace_id="ws_assign",
        tenant_id="tenant_assign", steps=[read or _verified_catalog_price_evidence()],
        teaching_snapshot=_terms_teaching(),
        authorized_actions=["retrieve", "calculate"],
        provenance=_requester_provenance(
            lines, requester_id, confirmed_price_currency))


def _catalog_read_without_currency(price_header="Price USD"):
    read = _verified_catalog_price_evidence()
    rows = []
    for source in read["result"]["rows"]:
        row = dict(source)
        row[price_header] = row.pop("Price")
        row.pop("Currency", None)
        rows.append(row)
    read["result"]["rows"] = rows
    read["result"]["schema"] = [{"column": column} for column in (
        "Item", price_header, "Unit", "Price Basis", "Pack Size", "Qty",
        "Shipment Weight",
    )]
    return read


def test_requested_quote_lines_reject_invalid_duplicate_and_injected_fields():
    from api.assignment_routes import (
        EmployeeObjectiveStart, _accepted_requested_quote_lines,
    )

    valid = {
        "item_id": "FICT-ALPHA", "quantity": "2.5", "unit": "each",
        "price_basis": "contract", "pack_size": 1, "currency": "USD",
    }
    body = EmployeeObjectiveStart(
        objective="Prepare a quote for the requested quantities",
        quote_lines=[valid])
    accepted = _accepted_requested_quote_lines(
        body, SimpleNamespace(id="authenticated-requester"))
    assert accepted == {
        "requester_id": "authenticated-requester",
        "lines": [valid],
    }

    for invalid in (
        {**valid, "quantity": "0"},
        {**valid, "quantity": "-1"},
        {**valid, "quantity": "NaN"},
        {**valid, "quantity": "Infinity"},
        {**valid, "pack_size": 2},
        {**valid, "unit": ""},
        {**valid, "price_basis": ""},
        {**valid, "currency": "US"},
        {**valid, "unit_price": "99.00"},
        {**valid, "source_ref": {"row": 2}},
        {**valid, "evidence": [{"row": 2}]},
    ):
        with pytest.raises(ValidationError):
            EmployeeObjectiveStart(
                objective="Reject invalid quote line", quote_lines=[invalid])
    with pytest.raises(ValidationError):
        EmployeeObjectiveStart(
            objective="Reject duplicate quote line",
            quote_lines=[valid, {**valid, "quantity": "3"}])


def test_catalog_quote_uses_exact_requester_quantity_not_sheet_values():
    read = _verified_catalog_price_evidence()
    assignment = _catalog_assignment(read=read)
    request = _catalog_request()

    patch = compile_work_request_patch(request, assignment, context={})
    assert not any(
        step["adapter"] == "quote.lines_from_rows"
        for step in patch["add_steps"])
    calc_patch, = [
        step for step in patch["add_steps"]
        if step["adapter"] == "quote.calculate"]
    assert calc_patch["inputs"]["line_items"] == [{
        "item_id": "FICT-ALPHA", "quantity": "7.5", "unit": "each",
        "price_basis": "contract", "pack_size": 1, "currency": "USD",
    }, {
        "item_id": "FICT-BETA", "quantity": "2", "unit": "case",
        "price_basis": "contract", "pack_size": 1, "currency": "USD",
    }]
    assert calc_patch["inputs"]["price_lookup"]["item_column"] == "Item"
    assert calc_patch["inputs"]["price_lookup"]["price_column"] == "Price"
    assert calc_patch["inputs"]["price_lookup"]["currency_column"] == "Currency"
    assert calc_patch["inputs"]["price_lookup"]["resource_id"] == (
        "fictional-price-sheet")
    assert calc_patch["inputs"]["price_lookup"]["source_version"] == (
        "fictional-v1")
    assert calc_patch["requires"] == [{
        "kind": "receipt", "step_id": "prices", "require": "verified"}]

    result = _run(_quote_calculate(
        calc_patch["inputs"],
        {"assignment": assignment}))
    assert Decimal(str(result["value"])) == Decimal("121.75")
    lines = result["rows"]
    assert [(line["item_id"], line["quantity"]) for line in lines] == [
        ("FICT-ALPHA", "7.5"), ("FICT-BETA", "2")]
    assert lines[0]["unit_price"] == "12.50"
    assert lines[0]["source_ref"] == {
        "resource_id": "fictional-price-sheet",
        "version": "fictional-v1",
        "sheet": "FictionalSheet",
        "sheet_row": 2,
        "row": 2,
        "price_column": "Price",
    }


def test_confirmed_price_currency_is_requester_provenance_and_generation_context():
    from api.assignment_routes import (
        EmployeeObjectiveStart, _accepted_requested_quote_lines,
    )
    from core.employee_proposal import context_from_record

    valid = {
        "item_id": "FICT-ALPHA", "quantity": "2.5", "unit": "each",
        "price_basis": "contract", "pack_size": 1, "currency": "USD",
    }
    body = EmployeeObjectiveStart(
        objective="Quote confirmed currency",
        quote_lines=[valid],
        confirmed_price_currency="USD",
    )
    assert body.model_dump()["confirmed_price_currency"] == "USD"
    accepted = _accepted_requested_quote_lines(
        body, SimpleNamespace(id="authenticated-requester"))
    assert accepted == {
        "requester_id": "authenticated-requester",
        "lines": [valid],
        "confirmed_price_currency": "USD",
    }
    for invalid, lines in (
        ("usd", [valid]),
        ("US", [valid]),
        ("USD ", [valid]),
        ("", [valid]),
        ("USD", []),
        ("CAD", [valid]),
    ):
        with pytest.raises(ValidationError):
            EmployeeObjectiveStart(
                objective="Reject invalid confirmation",
                quote_lines=lines,
                confirmed_price_currency=invalid,
            )
    context = context_from_record({
        "assignment": _catalog_assignment(
            lines=accepted["lines"], confirmed_price_currency="USD"),
    })
    assert context["confirmed_price_currency"] == "USD"
    assert context["quote_lines"] == accepted["lines"]


def test_catalog_quote_without_currency_column_uses_confirmed_currency():
    read = _catalog_read_without_currency("Price USD")
    assignment = _catalog_assignment(
        read=read, confirmed_price_currency="USD")
    request = _catalog_request(price_lookup={
        "item_column": "Item", "price_column": "Price USD",
    })
    patch = compile_work_request_patch(request, assignment, context={})
    calc_patch, = [
        step for step in patch["add_steps"]
        if step["adapter"] == "quote.calculate"]
    lookup = calc_patch["inputs"]["price_lookup"]
    assert lookup["item_column"] == "Item"
    assert lookup["price_column"] == "Price USD"
    assert lookup["confirmed_price_currency"] == "USD"
    assert "currency_column" not in lookup
    assert lookup["resource_id"] == "fictional-price-sheet"
    assert lookup["source_version"] == "fictional-v1"
    result = _run(_quote_calculate(
        calc_patch["inputs"],
        {"assignment": assignment}))
    assert Decimal(str(result["value"])) == Decimal("121.75")
    assert result["rows"][0]["source_ref"]["confirmed_price_currency"] == "USD"
    assert result["rows"][0]["source_ref"]["price_column"] == "Price USD"


def test_catalog_quote_refuses_absent_mismatched_and_competing_currency():
    no_currency = _catalog_read_without_currency("Price USD")
    without_currency_mapping = _catalog_request(price_lookup={
        "item_column": "Item", "price_column": "Price USD",
    })
    with pytest.raises(WorkRequestCompileError, match="confirmed_price_currency"):
        compile_work_request_patch(
            without_currency_mapping,
            _catalog_assignment(read=no_currency), context={})

    with pytest.raises(WorkRequestCompileError, match="confirmed price currency"):
        compile_work_request_patch(
            without_currency_mapping,
            _catalog_assignment(
                read=no_currency, confirmed_price_currency="CAD"),
            context={})

    wrong_price_currency = _catalog_read_without_currency("Price CAD")
    with pytest.raises(WorkRequestCompileError, match="lists CAD"):
        compile_work_request_patch(
            _catalog_request(price_lookup={
                "item_column": "Item", "price_column": "Price CAD",
            }),
            _catalog_assignment(
                read=wrong_price_currency,
                confirmed_price_currency="USD"),
            context={})

    currency_read = _verified_catalog_price_evidence()
    with pytest.raises(WorkRequestCompileError, match="cannot be combined"):
        compile_work_request_patch(
            _catalog_request(),
            _catalog_assignment(
                read=currency_read, confirmed_price_currency="USD"),
            context={})

    with pytest.raises(WorkRequestCompileError, match="obvious Currency"):
        compile_work_request_patch(
            _catalog_request(price_lookup={
                "item_column": "Item", "price_column": "Price",
            }),
            _catalog_assignment(
                read=currency_read, confirmed_price_currency="USD"),
            context={})

    conflicting_provenance = _catalog_assignment(
        read=no_currency, confirmed_price_currency="USD")
    conflicting_provenance["provenance"]["confirmed_price_currency"] = "CAD"
    with pytest.raises(WorkRequestCompileError, match="conflicts across provenance"):
        compile_work_request_patch(
            without_currency_mapping, conflicting_provenance, context={})


def test_catalog_quote_refuses_missing_duplicate_and_unproven_prices():
    request = _catalog_request()

    missing = _catalog_assignment(lines=[{
        "item_id": "FICT-MISSING", "quantity": "2", "unit": "each",
        "price_basis": "contract", "pack_size": 1, "currency": "USD",
    }])
    with pytest.raises(WorkRequestCompileError, match="missing|complete"):
        compile_work_request_patch(request, missing, context={})

    duplicate_source = _verified_catalog_price_evidence(rows=[{
        "Item": "FICT-ALPHA", "Price": "12.50", "Currency": "USD",
        "__sheet_row": 2,
    }, {
        "Item": "FICT-ALPHA", "Price": "13.50", "Currency": "USD",
        "__sheet_row": 3,
    }])
    with pytest.raises(WorkRequestCompileError, match="duplicate"):
        compile_work_request_patch(
            request, _catalog_assignment(read=duplicate_source, lines=[{
                "item_id": "FICT-ALPHA", "quantity": "2", "unit": "each",
                "price_basis": "contract", "pack_size": 1,
                "currency": "USD"}]), context={})

    duplicate_request = _catalog_assignment(lines=[{
        "item_id": "FICT-ALPHA", "quantity": "2", "unit": "each",
        "price_basis": "contract", "pack_size": 1, "currency": "USD",
    }, {
        "item_id": "FICT-ALPHA", "quantity": "3", "unit": "each",
        "price_basis": "contract", "pack_size": 1, "currency": "USD",
    }])
    with pytest.raises(WorkRequestCompileError, match="duplicate"):
        compile_work_request_patch(request, duplicate_request, context={})

    unproven = _verified_catalog_price_evidence()
    unproven["result"]["verification"]["status"] = "unverified"
    with pytest.raises(WorkRequestCompileError, match="verified|proof"):
        compile_work_request_patch(
            request, _catalog_assignment(read=unproven), context={})

    with pytest.raises(ValidationError):
        _catalog_request(price_lookup={
            "item_column": "Item", "quantity": "Qty",
            "unit_price": "Price", "currency_column": "Currency"})
    with pytest.raises(ValidationError):
        _catalog_request(source_step_id="prices", price_lookup=None)
    with pytest.raises(ValidationError):
        _catalog_request(columns={
            "item_id": "Item", "unit_price": "Price",
            "currency": "Currency"})
    with pytest.raises(ValidationError):
        _catalog_request(item_column="Item", price_column="Price",
                         currency_column="Currency")
    with pytest.raises(ValidationError):
        _catalog_request(price_lookup={
            "item_column": "Item", "price_column": "Price",
            "confirmed_price_currency": "USD"})
    with pytest.raises(ValidationError):
        _catalog_request(confirmed_price_currency="USD")
    assert _catalog_request(price_lookup={
        "item_column": "Item", "price_column": "Price",
    }).price_lookup.currency_column is None


def test_document_reply_quote_patch_compiles_local_draft_without_send(tmp_path):
    from core.employee_patch import PlanPatchProposal

    quote_document = tmp_path / "customer-quote.docx"
    assignment = _catalog_assignment()
    assignment["provenance"].update({
        "requested_output": "document_reply",
        "requested_output_path": str(quote_document),
        "requested_output_deliverable_id": "customer-quote",
        "requested_reply_step_id": "requested-reply-draft",
        "requested_reply_deliverable_id": "del-requested-reply",
    })

    patch = compile_work_request_patch(
        _catalog_request(), assignment, context={})
    calculations = [
        step for step in patch["add_steps"]
        if step.get("adapter") == "quote.calculate"]
    documents = [
        step for step in patch["add_steps"]
        if step.get("adapter") == "artifact.document"]
    drafts = [
        step for step in patch["add_steps"]
        if step.get("adapter") == "email.draft"]

    assert len(calculations) == 1
    assert len(documents) == 1
    assert len(drafts) == 1
    calculation, document, draft = calculations[0], documents[0], drafts[0]

    assert draft["effect"] == "local"
    assert {calculation["step_id"], document["step_id"]} <= set(
        draft["depends_on"])
    receipts = {
        (requirement["kind"], requirement["step_id"], requirement["require"])
        for requirement in draft["requires"]
    }
    for producer in (calculation, document):
        assert ("receipt", producer["step_id"], "verified") in receipts
    inputs = draft.get("inputs") or {}
    for field in ("to", "cc", "attachments", "body"):
        assert not inputs.get(field)
        assert field not in draft
    assert not any(
        step.get("adapter") == "email.send" for step in patch["add_steps"])
    assert not any(
        step.get("effect") == "external" for step in patch["add_steps"])
    assert draft.get("send_authority") is None

    PlanPatchProposal.model_validate(patch)


@pytest.mark.parametrize("alias", [
    "requested_quote_lines", "requester_quote_lines", "quote_lines",
])
@pytest.mark.parametrize("requested_output", [None, "document_reply"])
def test_non_catalog_quote_cannot_take_quantity_from_source_with_requester_lines(
        tmp_path, alias, requested_output):
    read = _verified_quote_evidence()
    # The sheet's numeric Qty=300 is irrelevant: the authenticated requester
    # supplied exact item X with quantity 1.
    read["result"]["rows"] = [{
        "Item": "X", "Qty": 300, "Price": "10.00", "Currency": "USD",
    }]
    read["result"]["schema"] = [
        {"column": column} for column in ("Item", "Qty", "Price", "Currency")]
    line = {
        "item_id": "X", "quantity": "1", "unit": "each",
        "price_basis": "contract", "pack_size": 1, "currency": "USD",
    }
    if alias == "quote_lines":
        record = [line]
    elif alias == "requester_quote_lines":
        record = {"requester_id": "employee-1", "quote_lines": [line]}
    else:
        record = {"requester_id": "employee-1", "lines": [line]}
    provenance = {"requester_id": "employee-1", alias: record}
    quote_document = tmp_path / "customer-quote.docx"
    if requested_output == "document_reply":
        provenance.update({
            "requested_output": "document_reply",
            "requested_output_path": str(quote_document),
            "requested_output_deliverable_id": "customer-quote",
            "requested_reply_step_id": "requested-reply-draft",
            "requested_reply_deliverable_id": "del-requested-reply",
        })
    assignment = _quote_assignment(_terms_teaching(), read=read)
    assignment["provenance"] = provenance
    request = _quote_request().model_copy(update={
        "columns": QuoteColumns(
            item_id="Item", quantity="Qty", unit_price="Price",
            currency="Currency"),
    })

    with pytest.raises(
            WorkRequestCompileError,
            match=r"catalog mode.*price_lookup.*never take quantity from source"):
        compile_work_request_patch(request, assignment, context={})
    assert not quote_document.exists()


def test_row_quote_without_requester_demand_still_compiles():
    patch = compile_work_request_patch(
        _quote_request(), _quote_assignment(_terms_teaching()), context={})
    assert any(
        step["adapter"] == "quote.lines_from_rows"
        for step in patch["add_steps"])
    assert any(
        step["adapter"] == "quote.calculate"
        for step in patch["add_steps"])
