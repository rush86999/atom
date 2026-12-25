"""Compact single-operation adaptation context before the full prompt."""
from __future__ import annotations

import asyncio
import json

import pytest

from core.assignment_plan import (
    new_assignment, new_step, new_teaching_snapshot,
)
from core.employee_adaptation import (
    _compact_single_request_context, propose_adaptation,
)
from core.employee_business_outcomes import (
    normalize_business_requirement,
)


def _assignment():
    def applied(step_id, adapter, data):
        step = new_step(
            step_id=step_id, title=step_id, operation_type="retrieve",
            adapter=adapter,
            inputs={"resource_binding": {
                "resource_id": step_id, "source_version": "v1",
                "representation": "document_text",
                "coverage": {
                    "known": True, "source_row_count": 1,
                    "materialized_row_count": 1,
                    "expected_count": 1, "observed_count": 1,
                    "truncated": False}}},
            effect="read_only")
        step.update(status="applied", operation_id=f"op-{step_id}", result={
            "summary": f"read {step_id}",
            "verification": {
                "status": "verified", "resource_id": step_id,
                "version": "v1"},
            "resource_id": step_id,
            "source_version": "v1",
            "coverage": {
                "known": True, "source_row_count": 1,
                "materialized_row_count": 1,
                "expected_count": 1, "observed_count": 1,
                "truncated": False},
            "data": data,
        })
        return step

    return new_assignment(
        objective="Reconcile INV-4491 for PO-7302 and publish the review",
        employee_id="lead-1", workspace_id="ws-1", tenant_id="tenant-1",
        steps=[
            applied("invoice", "document.read", {
                "invoice_id": "INV-4491", "po_id": "PO-7302",
                "quantity": "3", "unit_price": "42.50",
                "freight": "12.75", "currency": "USD", "version": "inv-h1"}),
            applied("purchase-order", "document.read", {
                "po_id": "PO-7302", "vendor_id": "V-41"}),
            applied("receiving", "document.read", {
                "po_id": "PO-7302", "received_quantity": "3"}),
        ],
        business_requirements=[normalize_business_requirement({
            "requirement_id": "result-invoice-7302",
            "operation": "invoice_reconciliation",
            "label": "invoice reconciliation",
            "subject": "purchase order PO-7302",
            "subject_identity": {"po_id": "PO-7302", "invoice_id": "INV-4491"},
            "fact": "receiving",
            "correlation_id": "await-heldout",
            "receipt_adapter": "invoice.reconcile",
        })],
    )


def _quote_assignment(terms=None):
    step = new_step(
        step_id="price-rows", title="Read price rows",
        operation_type="retrieve", adapter="workbook.read",
        inputs={"resource_binding": {
            "resource_id": "prices", "source_version": "v1",
            "representation": "tabular"}},
        effect="read_only")
    step.update(status="applied", operation_id="op-price-rows", result={
        "rows": [
            {"Item": "QH-21", "Qty": 5, "Price": 14.00, "Currency": "USD"},
            {"Item": "QH-22", "Qty": 3, "Price": 22.00, "Currency": "USD"},
        ],
        "schema": [{"column": "Item"}, {"column": "Qty"},
                   {"column": "Price"}, {"column": "Currency"}],
        "coverage": {"complete": True, "known": True, "truncated": False},
        "source_version": "v1",
        "resource_id": "prices",
        "verification": {
            "status": "verified", "resource_id": "prices", "version": "v1",
            "coverage": {"complete": True, "truncated": False}},
    })
    teaching = new_teaching_snapshot(revision="quote-compact-terms")
    teaching["terms"] = (
        {"currency": "USD", "freight": "9.00", "tax_basis": "none"}
        if terms is None else terms)
    return new_assignment(
        objective="Quote the price list while receiving is owed",
        employee_id="lead-1", workspace_id="ws-1", tenant_id="tenant-1",
        teaching_snapshot=teaching, steps=[step],
        authorized_actions=["retrieve", "calculate"])


def _structured_quote_terms():
    """Reviewed structured terms: the envelope is longer than MoneyTerm."""
    return {
        "currency": {
            "value": "USD",
            "currency": "USD",
            "role": "currency",
            "validity": {"policy": "current"},
            "source_refs": [{
                "source_id": "price-book", "version": "v1"}],
            "provenance": {
                "reviewed": True, "reviewer": "finance"},
        },
        "freight": {
            "value": "9.00",
            "currency": "USD",
            "role": "freight_amount",
            "validity": {"policy": "current"},
            "source_refs": [{
                "source_id": "price-book", "version": "v1"}],
            "provenance": {
                "reviewed": True, "reviewer": "finance"},
        },
        "tax_basis": {
            "value": "none",
            "role": "tax_exemption",
            "validity": {"policy": "current"},
            "source_refs": [{
                "source_id": "tax-policy", "version": "v4"}],
            "provenance": {
                "reviewed": True, "reviewer": "finance"},
        },
    }


def _quote_context(terms):
    return {
        "objective": "Quote the price list while the receiving record is owed",
        "identity": {"workspace_id": "ws-1", "tenant_id": "tenant-1"},
        "teaching": {"terms": terms},
        "rules": {"allowed_work_requests": [
            "quote_calculation", "await_evidence"]},
        "waiting": [{
            "step_id": "await", "fact": "receiving",
            "subject": "purchase order PO-QH-8100",
            "blocks": "invoice reconciliation",
        }],
        "missing_prerequisites": [{
            "operation": "invoice_reconciliation",
            "label": "invoice reconciliation",
            "status": "missing",
            "missing": ["receiving"],
        }],
        "available_business_operations": [{
            "operation": "quote_calculation",
            "label": "quote calculation",
            "status": "ready",
            "missing": [],
            "evidence": [{
                "step_id": "price-rows", "shape": "tabular",
                "verified": True, "title": "Read price-book-fresh.xlsx",
                "columns": ["Currency", "Item", "Price", "Qty"],
            }],
            "roles": {},
            "known_identities": {},
        }],
        "evidence_results": [{
            "step_id": "price-rows", "business_role": "quote_rows",
            "data_keys": [], "data_preview": {},
            "schema": [{"column": "Item"}, {"column": "Qty"},
                       {"column": "Price"}, {"column": "Currency"}],
        }],
        "business_requirements": [],
    }


def _context():
    assignment = _assignment()
    steps = assignment["steps"]
    evidence = [{
        "step_id": step["step_id"],
        "adapter": step["adapter"],
        "status": step["status"],
        "summary": step["result"]["summary"],
        "business_role": {
            "invoice": "invoice", "purchase-order": "purchase_order",
            "receiving": "receiving",
        }[step["step_id"]],
        "data_keys": sorted(step["result"]["data"]),
        "data_preview": dict(step["result"]["data"]),
        "verification": step["result"]["verification"],
    } for step in steps]
    return {
        "objective": assignment["objective"],
        "identity": {"workspace_id": "ws-1", "tenant_id": "tenant-1"},
        "teaching": {"terms": {
            "currency": "USD", "freight": "7.50", "tax_basis": "none"}},
        "rules": {
            "allowed_work_requests": ["invoice_reconciliation"],
            "allowed_proposal_kinds": ["replan", "clarify"],
        },
        "available_business_operations": [{
            "operation": "invoice_reconciliation",
            "label": "invoice reconciliation",
            "status": "ready",
            "missing": [],
            "evidence": [{
                "step_id": step["step_id"], "shape": "structured",
                "columns": [], "verified": True, "title": step["step_id"],
            } for step in steps],
            "roles": {"invoice": ["invoice"],
                      "purchase_order": ["purchase-order"],
                      "receiving": ["receiving"]},
            "known_identities": {
                "invoice.invoice_id": "INV-4491",
                "invoice.po_id": "PO-7302",
                "purchase_order.po_id": "PO-7302",
                "purchase_order.vendor_id": "V-41"},
        }],
        "evidence_results": evidence,
        "business_requirements": [{
            "requirement_id": "result-invoice-7302",
            "operation": "invoice_reconciliation",
            "label": "invoice reconciliation",
            "subject": "purchase order PO-7302",
            "subject_identity": {
                "po_id": "PO-7302", "invoice_id": "INV-4491"},
            "fact": "receiving",
            "status": "unresolved",
            "next_action": (
                "The external fact is recorded; invoice reconciliation "
                "still needs completion."),
        }],
        "observations": [{
            "observation_id": "evidence-receiving", "kind": "evidence_result",
            "step_id": "receiving", "shape": "structured",
        }],
    }


@pytest.mark.parametrize("operation,po,step,expected", [
    ("invoice_reconciliation", "PO-7302", "receiving", True),
    ("invoice_reconciliation", "PO-other", "receiving", False),
    ("invoice_reconciliation", "PO-7302", "invoice", False),
    ("quote_calculation", "PO-7302", "receiving", False),
])
def test_compact_reconciliation_after_matching_source_answer(
        operation, po, step, expected):
    context = _context()
    context["business_requirements"] = []
    context["resolved_obligations"] = [{
        "kind": "missing_evidence",
        "operation": operation,
        "missing": ["receiving"],
        "known_identities": {"purchase_order.po_id": po},
    }]
    compact = _compact_single_request_context(
        context, [{"kind": "evidence_result", "step_id": step}],
        require_unresolved_requirement=True)
    assert (compact is not None) == expected


def test_compact_context_is_single_operation_and_keeps_scope():
    compact = _compact_single_request_context(
        _context(), [{
            "observation_id": "evidence-receiving",
            "kind": "evidence_result", "step_id": "receiving"}])
    assert compact is not None
    assert compact["operation"] == "invoice_reconciliation"
    assert "purchase order PO-7302" in compact["prompt"]
    assert "PO-7302" in compact["prompt"]
    assert "INV-4491" in compact["prompt"]
    assert '"subject_identity":' in compact["prompt"]
    assert "receiving" in compact["prompt"]
    assert "retain" in compact["prompt"] and "clarify" in compact["prompt"]
    # No all-purpose union schema or unrelated business operation is offered.
    assert "await_evidence" not in compact["prompt"]
    assert "quote_calculation" not in compact["prompt"]
    # No fixture expected totals or unrelated quote rows are injected.
    assert "370.00" not in compact["prompt"]
    assert "96.30" not in compact["prompt"]
    assert compact["response_model"].__name__ == (
        "CompactEmployeeWorkProposal")
    # The prompt names the instance shape and explicitly refuses a schema
    # echo; the live local model copied instructor's injected JSON schema
    # until this guard was present.
    assert "Return JSON only with this shape" in compact["prompt"]
    assert "work_request fields:" in compact["prompt"]
    assert "Never output $defs" in compact["prompt"]
    # The narrow model accepts the typed invoice request and rejects another
    # operation's request.
    from pydantic import ValidationError

    compact["response_model"].model_validate({
        "decision": "replan",
        "reason": "reconcile",
        "observation_ids": ["evidence-receiving"],
        "work_request": {"operation": "invoice_reconciliation"},
    })
    try:
        compact["response_model"].model_validate({
            "decision": "replan",
            "work_request": {
                "operation": "quote_calculation",
                "source_step_id": "receiving",
                "columns": {"item_id": "Item", "quantity": "Qty",
                            "unit_price": "Price"},
                "currency": "USD",
                "freight": {"value": "7.50", "authority_ref": "freight"},
            },
        })
    except ValidationError:
        pass
    else:  # pragma: no cover — the narrow schema must reject it
        raise AssertionError("compact schema accepted an unrelated operation")


def test_compact_schema_echo_is_rejected_and_a_valid_instance_is_kept():
    from pydantic import ValidationError

    compact = _compact_single_request_context(
        _context(), [{
            "observation_id": "evidence-receiving",
            "kind": "evidence_result", "step_id": "receiving"}])
    assert compact is not None
    # Exactly the payload the served model returned when it copied
    # instructor's injected schema instead of an instance.
    schema_echo = compact["response_model"].model_json_schema()
    assert {"$defs", "properties", "required", "title", "type"} <= set(
        schema_echo)
    try:
        compact["response_model"].model_validate(schema_echo)
    except ValidationError as exc:
        assert any(
            error["type"] == "extra_forbidden" for error in exc.errors())
        assert any(
            error["loc"] == ("decision",) for error in exc.errors())
    else:  # pragma: no cover — a schema echo must never be accepted
        raise AssertionError("compact schema accepted its own JSON schema")

    accepted = compact["response_model"].model_validate({
        "decision": "replan",
        "reason": "accepted invoice, purchase order and receiving evidence",
        "observation_ids": ["evidence-receiving"],
        "work_request": {
            "operation": "invoice_reconciliation",
            "invoice_step_id": "invoice",
            "purchase_order_step_id": "purchase-order",
            "receiving_step_id": "receiving",
            "currency": "USD",
        },
        "clarification": None,
    })
    assert accepted.work_request.receiving_step_id == "receiving"
    assert accepted.work_request.purchase_order_step_id == "purchase-order"


def test_compact_context_allows_the_independent_quote_while_waiting():
    context = {
        "objective": "Quote the price list while the receiving record is owed",
        "identity": {"workspace_id": "ws-1", "tenant_id": "tenant-1"},
        "teaching": {"terms": {
            "currency": "USD", "freight": "9.00", "tax_basis": "none"}},
        "rules": {"allowed_work_requests": [
            "quote_calculation", "await_evidence"]},
        "waiting": [{
            "step_id": "await", "fact": "receiving",
            "subject": "purchase order PO-QH-8100",
            "blocks": "invoice reconciliation",
        }],
        "missing_prerequisites": [{
            "operation": "invoice_reconciliation",
            "label": "invoice reconciliation",
            "status": "missing",
            "missing": ["receiving"],
            "known_identities": {"purchase_order.po_id": "PO-QH-8100"},
        }],
        "available_business_operations": [{
            "operation": "quote_calculation",
            "label": "quote calculation",
            "status": "ready",
            "missing": [],
            "evidence": [{
                "step_id": "price-rows", "shape": "tabular",
                "verified": True, "title": "Read price-book-fresh.xlsx",
                "columns": ["Currency", "Item", "Price", "Qty"],
            }],
            "roles": {},
            "known_identities": {},
        }],
        "evidence_results": [{
            "step_id": "price-rows", "business_role": "quote_rows",
            "data_keys": [], "data_preview": {},
            "schema": [{"column": "Item"}, {"column": "Qty"},
                       {"column": "Price"}, {"column": "Currency"}],
        }],
        "business_requirements": [],
    }
    from core.employee_adaptation import _compact_wait_choice_context

    before_wait = {**context, "waiting": []}
    observations = [{"observation_id": "evidence-1", "kind": "evidence_result"}]
    unbound = {
        **before_wait,
        "missing_prerequisites": [
            {**before_wait["missing_prerequisites"][0], "known_identities": {}}],
    }
    assert _compact_wait_choice_context(unbound, observations) is None
    wait_choice = _compact_wait_choice_context(before_wait, observations)
    assert wait_choice is not None
    assert "fact" in wait_choice["response_model"].model_fields
    assert _compact_single_request_context(
        {**before_wait, "rules": {"allowed_work_requests": ["quote_calculation"]}},
        observations,
    ) is None
    assert _compact_wait_choice_context(context, observations) is None
    compact = _compact_single_request_context(
        context, [{
            "observation_id": "waiting-1", "kind": "waiting_state",
            "step_id": "await"}],
        require_unresolved_requirement=True)
    assert compact is not None
    assert compact["operation"] == "quote_calculation"
    assert "column NAMES" in compact["prompt"]
    assert "quote_calculation" in compact["prompt"]
    assert "invoice_reconciliation" not in compact["prompt"]


def test_compact_quote_rejects_an_item_value_instead_of_a_column():
    from pydantic import ValidationError

    context = _quote_context({"currency": "USD", "freight": "9", "tax_basis": "none"})
    compact = _compact_single_request_context(
        context, [], require_unresolved_requirement=True)
    model = compact["response_model"]
    payload = {
        "decision": "replan",
        "work_request": {"source_step_id": "price-rows", "item_id": "Item",
                         "quantity": "Qty", "unit_price": "Price"},
    }
    assert model.model_validate(payload).work_request.item_id == "Item"
    payload["work_request"]["item_id"] = "FILTER-2842"
    with pytest.raises(ValidationError, match="work_request.item_id"):
        model.model_validate(payload)


@pytest.mark.parametrize("open_operations,allowed", [
    ([], False),
    (["another_operation"], False),
    (["invoice_reconciliation"], True),
])
def test_quote_after_exact_receiving_question_is_recorded(open_operations, allowed):
    from core.employee_adaptation import AdaptationProposal, _adaptation_errors

    terms = {"currency": "USD", "freight": "9", "tax_basis": "none"}
    context = _quote_context(terms)
    context["waiting"] = []
    context["open_missing_operations"] = open_operations
    proposal = AdaptationProposal.model_validate({
        "decision": "replan",
        "work_request": {
            "operation": "quote_calculation",
            "source_step_id": "price-rows",
            "columns": {"item_id": "Item", "quantity": "Qty", "unit_price": "Price"},
            "currency": "USD",
            "freight": {"value": "9", "authority_ref": "freight"},
            "tax": {"basis": "none", "authority_ref": "tax_basis"},
        },
    })
    errors = _adaptation_errors(proposal, _quote_assignment(terms), context)
    if allowed:
        assert errors == []
    else:
        assert errors and "before unrelated work" in errors[0]


@pytest.mark.parametrize(
    ("empty_first", "first_response"),
    [
        pytest.param(False, None, id="normal"),
        pytest.param(
            True,
            {
                "decision": "replan",
                "reason": "The quote is ready to prepare.",
            },
            id="empty_replan_with_reason",
        ),
        pytest.param(
            True,
            {
                "decision": "replan",
                "reason": "The quote is ready to prepare.",
                "observation_ids": ["waiting-1"],
            },
            id="empty_replan_with_reason_and_observation_id",
        ),
    ],
)
def test_compact_quote_expands_to_the_existing_typed_request(
        monkeypatch, empty_first, first_response):
    context = {
        "objective": "Quote the price list while the receiving record is owed",
        "identity": {"workspace_id": "ws-1", "tenant_id": "tenant-1"},
        "teaching": {"terms": {
            "currency": "USD", "freight": "9.00", "tax_basis": "none"}},
        "rules": {"allowed_work_requests": [
            "quote_calculation", "await_evidence"]},
        "waiting": [{
            "step_id": "await", "fact": "receiving",
            "subject": "purchase order PO-QH-8100",
            "blocks": "invoice reconciliation",
        }],
        "missing_prerequisites": [{
            "operation": "invoice_reconciliation",
            "label": "invoice reconciliation",
            "status": "missing",
            "missing": ["receiving"],
        }],
        "available_business_operations": [{
            "operation": "quote_calculation",
            "label": "quote calculation",
            "status": "ready",
            "missing": [],
            "evidence": [{
                "step_id": "price-rows", "shape": "tabular",
                "verified": True, "title": "Read price-book-fresh.xlsx",
                "columns": ["Currency", "Item", "Price", "Qty"],
            }],
            "roles": {},
            "known_identities": {},
        }],
        "evidence_results": [{
            "step_id": "price-rows", "business_role": "quote_rows",
            "data_keys": [], "data_preview": {},
            "schema": [{"column": "Item"}, {"column": "Qty"},
                       {"column": "Price"}, {"column": "Currency"}],
        }],
        "business_requirements": [],
    }
    calls = []

    async def fake_pinned(_llm, *, response_model, **_kwargs):
        calls.append(1)
        if empty_first and len(calls) == 1:
            return response_model.model_validate(first_response)
        return response_model.model_validate({
            "decision": "replan",
            "work_request": {
                "operation": "quote_calculation",
                "source_step_id": "price-rows",
                "item_id": "Item",
                "quantity": "Qty",
                "unit_price": "Price",
                "currency": "USD",
                "freight_ref": "freight",
                "tax_basis": "none",
                "tax_ref": "tax_basis",
            },
        })

    class FakeLLM:
        pass

    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", fake_pinned)
    result = asyncio.run(propose_adaptation(
        context, [{
            "observation_id": "waiting-1", "kind": "waiting_state",
            "step_id": "await"}],
        assignment=_quote_assignment(), llm_service=FakeLLM()))
    if empty_first:
        assert len(calls) == 2, result
        assert result["repair"]["recovered"] is True, result
    else:
        assert len(calls) == 1, result
    assert result["source"] == "model_compact", result
    request = result["proposal"]["work_request"]
    assert request["operation"] == "quote_calculation"
    assert request["columns"]["item_id"] == "Item"
    assert request["columns"]["quantity"] == "Qty"
    assert request["columns"]["unit_price"] == "Price"
    assert request["freight"]["value"] == "9.00"
    assert request["freight"]["authority_ref"] == "freight"
    assert request["tax"]["basis"] == "none"
    assert request["currency"] == "USD"


@pytest.mark.parametrize("terms", [
    {"currency": "USD", "freight": "9.00", "tax_basis": "none"},
    _structured_quote_terms(),
], ids=["legacy-scalar", "structured-record"])
def test_compact_quote_adaptation_uses_term_values_only(monkeypatch, terms):
    original = json.loads(json.dumps(terms))
    context = _quote_context(terms)
    context["evidence_results"].append({
        "step_id": "other-invoice", "business_role": "invoice",
        "data_preview": {"quantity": "3", "unit_price": "42.80"},
    })
    assignment = _quote_assignment(terms=terms)
    observations = [{
        "observation_id": "waiting-1", "kind": "waiting_state",
        "step_id": "await"}]

    compact = _compact_single_request_context(
        context, observations, require_unresolved_requirement=True)
    assert compact is not None
    assert "other-invoice" not in compact["prompt"]
    assert "42.80" not in compact["prompt"]
    assert compact["operation"] == "quote_calculation"
    assert '"freight": "9.00"' in compact["prompt"]
    if isinstance(terms["freight"], dict):
        # The reviewed record is much longer than the 80-character MoneyTerm
        # bound, but only its scalar value may reach the typed request.
        assert len(str(terms["freight"])) > 80
        assert "source_refs" not in compact["prompt"]
        assert "provenance" not in compact["prompt"]

    async def fake_pinned(_llm, *, response_model, **_kwargs):
        return response_model.model_validate({
            "decision": "replan",
            "work_request": {
                "operation": "quote_calculation",
                "source_step_id": "price-rows",
                "item_id": "Item",
                "quantity": "Qty",
                "unit_price": "Price",
                "currency": "Currency",
                "freight_ref": "freight",
                "tax_basis": "none",
                "tax_ref": "tax_basis",
            },
        })

    class FakeLLM:
        pass

    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", fake_pinned)
    result = asyncio.run(propose_adaptation(
        context, observations, assignment=assignment, llm_service=FakeLLM()))
    assert result["source"] == "model_compact", result
    request = result["proposal"]["work_request"]
    assert request["freight"]["value"] == "9.00"
    assert request["freight"]["authority_ref"] == "freight"
    assert request["tax"]["basis"] == "none"
    assert request["tax"]["value"] == ""
    assert request["tax"]["authority_ref"] == "tax_basis"
    assert request["currency"] == "USD"
    assert request["columns"]["currency"] == "Currency"
    # Authoritative references and provenance remain on the durable snapshot.
    assert assignment["teaching_snapshot"]["terms"] == original


def test_compact_null_reasons_validate_normalize_and_convert(monkeypatch):
    from pydantic import ValidationError

    terms = _structured_quote_terms()
    terms["freight"] = {**terms["freight"], "value": "31.00"}
    original = json.loads(json.dumps(terms))
    context = _quote_context(terms)
    assignment = _quote_assignment(terms=terms)
    assignment["teaching_snapshot"]["fingerprint"] = "review-freight-31"
    observations = [{
        "observation_id": "waiting-1", "kind": "waiting_state",
        "step_id": "await"}]

    compact = _compact_single_request_context(
        context, observations, require_unresolved_requirement=True)
    assert compact is not None
    response_model = compact["response_model"]
    assert response_model.__name__ == "CompactEmployeeWorkProposal"
    work_model = response_model.model_fields[
        "work_request"].annotation.__args__[0]
    assert work_model.__name__ == "CompactQuoteCalculationRequest"

    # The exact dynamic schema advertises null only for the two explanation
    # fields; decision values, operations, authority refs and amounts remain
    # strictly typed.
    schema = response_model.model_json_schema()
    assert {"type": "null"} in schema["properties"]["reason"]["anyOf"]
    work_schema = schema["$defs"][work_model.__name__]
    assert {"type": "null"} in work_schema["properties"]["reason"]["anyOf"]

    payload = {
        "decision": "replan",
        "reason": None,
        "observation_ids": ["waiting-1"],
        "work_request": {
            "operation": "quote_calculation",
            "source_step_id": "price-rows",
            "item_id": "Item",
            "quantity": "Qty",
            "unit_price": "Price",
            "currency": "USD",
            "freight_ref": "freight",
            "tax_basis": "none",
            "tax_ref": "tax_basis",
            "reason": None,
        },
    }
    accepted = response_model.model_validate(payload)
    assert accepted.reason == ""
    assert accepted.work_request.reason == ""

    invalid = json.loads(json.dumps(payload))
    invalid["decision"] = None
    with pytest.raises(ValidationError):
        response_model.model_validate(invalid)
    for field in ("operation", "freight_ref", "quantity", "unit_price"):
        invalid = json.loads(json.dumps(payload))
        invalid["work_request"][field] = None
        with pytest.raises(ValidationError):
            response_model.model_validate(invalid)

    async def fake_pinned(_llm, *, response_model, **_kwargs):
        assert response_model.model_json_schema() == schema
        return response_model.model_validate(payload)

    class FakeLLM:
        pass

    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", fake_pinned)
    result = asyncio.run(propose_adaptation(
        context, observations, assignment=assignment, llm_service=FakeLLM()))
    assert result["source"] == "model_compact", result
    assert result["proposal"]["reason"] == ""
    request = result["proposal"]["work_request"]
    assert request["operation"] == "quote_calculation"
    assert request["reason"] == ""
    assert request["freight"]["value"] == "31.00"
    assert request["freight"]["authority_ref"] == "freight"
    assert request["tax"]["basis"] == "none"
    assert assignment["teaching_snapshot"]["terms"] == original


def test_noncompact_quote_lines_prompt_is_catalog_only_with_selling_price():
    from core.employee_adaptation import (
        WorkAdaptationProposal, _adaptation_prompt)

    context = _quote_context(_structured_quote_terms())
    context["quote_lines"] = [{"item_id": "QH-21"}]
    prompt = _adaptation_prompt(context, [{
        "observation_id": "waiting-1", "kind": "waiting_state",
        "step_id": "await"}], response_model=WorkAdaptationProposal)
    assert "mode='catalog'" in prompt
    assert "price_lookup" in prompt
    assert "item_column" in prompt and "price_column" in prompt
    assert "selling price" in prompt
    assert "buy-side" in prompt
    assert "cost" not in prompt.lower()
    assert "price/cost" not in prompt
    assert "For workbook quote_calculation" not in prompt
    assert "workbook" not in prompt.lower()
    assert "quantity is a numeric units/qty column" not in prompt
    assert "columns.category" not in prompt
    assert "Never supply a discount rate" in prompt
    assert "discount_evidence_steps" in prompt
    assert "For reviewed_quantity_calculation" in prompt
    assert "For invoice_reconciliation" in prompt


@pytest.mark.parametrize("quote_lines", [None, []])
def test_noncompact_quote_prompt_without_lines_is_workbook_only(quote_lines):
    from core.employee_adaptation import (
        WorkAdaptationProposal, _adaptation_prompt)

    context = _quote_context(_structured_quote_terms())
    if quote_lines is not None:
        context["quote_lines"] = quote_lines
    prompt = _adaptation_prompt(context, [{
        "observation_id": "waiting-1", "kind": "waiting_state",
        "step_id": "await"}], response_model=WorkAdaptationProposal)
    assert "For workbook quote_calculation" in prompt
    assert "quantity is a numeric units/qty column" in prompt
    assert "selling price" in prompt
    assert "buy-side" in prompt
    assert "cost" not in prompt.lower()
    assert "price/cost" not in prompt
    assert "columns.category" in prompt
    assert "mode='catalog'" not in prompt
    assert "price_lookup" not in prompt
    assert "item_column" not in prompt
    assert "Never supply a discount rate" in prompt
    assert "discount_evidence_steps" in prompt
    assert "For reviewed_quantity_calculation" in prompt
    assert "For invoice_reconciliation" in prompt


def test_compact_quote_prompt_maps_tax_basis_to_present_authority_key():
    compact = _compact_single_request_context(
        _quote_context(
            {"currency": "USD", "freight": "9.00", "tax_basis": "none"}),
        [], require_unresolved_requirement=True)
    assert compact is not None
    prompt = compact["prompt"]
    assert "tax_basis is the basis selector" in prompt
    assert "separate from the taught term value" in prompt
    assert "only present authorized keys in teaching_terms" in prompt
    assert "tax_ref='tax_basis'" in prompt
    assert (
        "tax_ref='tax_rate' or the actual present equivalent taught rate key"
        in prompt)
    assert (
        "tax_ref='tax_amount' or the actual present equivalent taught "
        "amount key" in prompt)
    assert "Never set tax_ref='tax_basis' for a numeric rate or amount" in prompt
    assert "missing or its value or role conflicts with tax_basis" in prompt
    assert "choose clarify with work_request=null" in prompt
    assert "freight_ref='freight' and tax_ref='tax_basis'" not in prompt


@pytest.mark.parametrize(
    "quote_lines", [None, [{"item_id": "QH-21"}]],
    ids=["workbook", "catalog"])
def test_full_quote_prompt_maps_tax_basis_to_present_authority_key(
        quote_lines):
    from core.employee_adaptation import (
        WorkAdaptationProposal, _adaptation_prompt)

    context = _quote_context(_structured_quote_terms())
    if quote_lines is not None:
        context["quote_lines"] = quote_lines
    prompt = _adaptation_prompt(
        context,
        [{"observation_id": "waiting-1", "kind": "waiting_state",
          "step_id": "await"}],
        response_model=WorkAdaptationProposal)
    assert "tax.basis is the basis selector" in prompt
    assert "separate from tax.value and from" in prompt
    assert "only present authorized keys in context.teaching.terms" in prompt
    assert (
        "authority_ref='tax_basis' with the explicit taught value 'none'"
        in prompt)
    assert (
        "authority_ref='tax_rate' or the actual present equivalent taught "
        "rate key" in prompt)
    assert (
        "authority_ref='tax_amount' or the actual present equivalent taught "
        "amount key" in prompt)
    assert (
        "Never use 'tax_basis' as tax.authority_ref for a numeric rate or "
        "amount" in prompt)
    assert "missing or its value or role conflicts with tax.basis" in prompt
    assert "choose clarify with work_request=null" in prompt
    assert "for example 'freight', 'tax_basis'" not in prompt


def test_quote_tax_mapping_is_limited_to_quote_prompts():
    from core.employee_adaptation import AdaptationProposal, _adaptation_prompt

    compact = _compact_single_request_context(
        _context(), [{
            "observation_id": "evidence-receiving",
            "kind": "evidence_result", "step_id": "receiving"}])
    assert compact is not None
    assert "basis selector" not in compact["prompt"]
    untyped = _adaptation_prompt(
        _quote_context(_structured_quote_terms()),
        [{"observation_id": "waiting-1", "kind": "waiting_state",
          "step_id": "await"}],
        response_model=AdaptationProposal)
    assert "tax.basis is the basis selector" not in untyped


def test_noncompact_quote_retry_prompt_keeps_catalog_only_rules():
    from core.employee_adaptation import _adaptation_retry_prompt

    context = _quote_context(_structured_quote_terms())
    context["quote_lines"] = [{"item_id": "QH-21"}]
    context["work_request_schemas"] = ["quote_calculation"]
    prompt = _adaptation_retry_prompt(
        context,
        [{"observation_id": "waiting-1", "kind": "waiting_state",
          "step_id": "await"}],
        {"decision": "retain"},
        ["quote rule invalid"],
    )
    assert "Your previous proposal was invalid:" in prompt
    assert "Validation errors:" in prompt
    assert "quote rule invalid" in prompt
    assert "mode='catalog'" in prompt
    assert "price_lookup" in prompt
    assert "selling price" in prompt
    assert "buy-side" in prompt
    assert "cost" not in prompt.lower()
    assert "price/cost" not in prompt
    assert "For workbook quote_calculation" not in prompt
    assert "workbook" not in prompt.lower()
    assert "quantity is a numeric units/qty column" not in prompt
    assert "columns.category" not in prompt
    assert "Never supply a discount rate" in prompt
    assert "discount_evidence_steps" in prompt
    assert "For reviewed_quantity_calculation" in prompt
    assert "For invoice_reconciliation" in prompt


def test_noncompact_quote_lines_prompt_shape_is_explicit_and_isolated():
    from core.employee_adaptation import (
        AdaptationProposal, WorkAdaptationProposal, _adaptation_prompt)

    context = _quote_context(_structured_quote_terms())
    context["quote_lines"] = [{"item_id": "QH-21"}]
    observations = [{
        "observation_id": "waiting-1", "kind": "waiting_state",
        "step_id": "await"}]
    shape = (
        '{"mode": "catalog", "price_lookup": {"item_column": '
        '"<exact column name>", "price_column": "<exact column name>", '
        '"currency_column": "<optional exact column name>"}}')
    assert '"columns"' not in shape and '"quantity"' not in shape

    catalog_prompt = _adaptation_prompt(
        context, observations, response_model=WorkAdaptationProposal)
    assert shape in catalog_prompt
    assert "Never emit a columns field or a quantity field" in catalog_prompt
    assert "choose by values, not by name" in catalog_prompt
    assert "approved selling column" in catalog_prompt
    assert "current approved freight only" in catalog_prompt

    without_lines = {key: value for key, value in context.items()
                     if key != "quote_lines"}
    workbook_prompt = _adaptation_prompt(
        without_lines, observations, response_model=WorkAdaptationProposal)
    assert shape not in workbook_prompt
    assert '"price_lookup": {"item_column":' not in workbook_prompt
    untyped_prompt = _adaptation_prompt(
        context, observations, response_model=AdaptationProposal)
    assert shape not in untyped_prompt


def test_noncompact_prompt_exposes_scalar_term_values_not_records():
    from core.employee_adaptation import _adaptation_prompt

    terms = _structured_quote_terms()
    original = json.loads(json.dumps(terms))
    context = _quote_context(terms)
    prompt = _adaptation_prompt(context, [{
        "observation_id": "waiting-1", "kind": "waiting_state",
        "step_id": "await"}])
    assert '"freight": "9.00"' in prompt
    assert '"currency": "USD"' in prompt
    assert '"tax_basis": "none"' in prompt
    assert "source_refs" not in prompt
    assert "provenance" not in prompt
    assert context["teaching"]["terms"] == original


def test_compact_invoice_schema_keeps_compiler_owned_fields_out():
    compact = _compact_single_request_context(
        _context(), [{
            "observation_id": "evidence-receiving",
            "kind": "evidence_result", "step_id": "receiving"}])
    assert compact is not None
    work_schema = compact["response_model"].model_json_schema()[
        "$defs"][compact["response_model"].model_fields[
            "work_request"].annotation.__args__[0].__name__]
    properties = set(work_schema["properties"])
    # Role IDs and currency remain model-owned; field maps and the evidence
    # array are compiler-owned defaults for this narrow continuation.
    assert {"invoice_step_id", "purchase_order_step_id",
            "receiving_step_id", "currency"} <= properties
    assert "receiving_fields" not in properties
    assert "invoice_fields" not in properties
    assert "evidence" not in properties
    accepted = compact["response_model"].model_validate({
        "decision": "replan",
        "work_request": {
            "operation": "invoice_reconciliation",
            "invoice_step_id": "invoice",
            "purchase_order_step_id": "purchase-order",
            "receiving_step_id": "receiving",
            "currency": "USD",
        },
    })
    from core.employee_work_requests import InvoiceReconciliationRequest

    full = InvoiceReconciliationRequest.model_validate(
        accepted.work_request.model_dump())
    assert full.receiving_step_id == "receiving"
    assert full.receiving_fields == {}


def test_compact_path_is_called_before_the_full_adaptation_prompt(monkeypatch):
    context = _context()
    assignment = _assignment()
    calls = []

    async def fake_pinned(_llm, *, prompt, response_model, **kwargs):
        calls.append({
            "prompt": prompt, "model": response_model.__name__,
            "max_tokens": (kwargs.get("extra_kwargs") or {}).get("max_tokens"),
        })
        return response_model.model_validate({
            "decision": "replan",
            "reason": "the receiving fact is accepted",
            "work_request": {
                "operation": "invoice_reconciliation",
                "invoice_step_id": "invoice",
                "purchase_order_step_id": "purchase-order",
                "receiving_step_id": "receiving",
                "currency": "USD",
            },
        })

    class FakeLLM:
        pass

    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", fake_pinned)
    result = asyncio.run(propose_adaptation(
        context, [{
            "observation_id": "evidence-receiving",
            "kind": "evidence_result", "step_id": "receiving"}],
        assignment=assignment, llm_service=FakeLLM()))
    assert result["source"] == "model_compact", result
    assert result["prompt_mode"] == "compact"
    assert len(calls) == 1
    assert calls[0]["model"] == "CompactEmployeeWorkProposal"
    assert calls[0]["max_tokens"] == 1200
    assert "WorkAdaptationProposal" not in calls[0]["prompt"]
    assert (result["proposal"].get("work_request") or {}).get(
        "operation") == "invoice_reconciliation"
    assert (result["proposal"].get("work_request") or {}).get(
        "invoice_step_id") == "invoice"
    assert (result["proposal"].get("work_request") or {}).get(
        "purchase_order_step_id") == "purchase-order"
    assert (result["proposal"].get("work_request") or {}).get(
        "receiving_step_id") == "receiving"
    # Opaque observation ids are bound from the compact call's own context;
    # the model is not asked to repeat lifecycle plumbing.
    assert result["proposal"]["observation_ids"] == ["evidence-receiving"]


def test_compact_no_result_is_reported_as_a_compact_failure(monkeypatch):
    async def fake_pinned(_llm, **_kwargs):
        return None

    class FakeLLM:
        pass

    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", fake_pinned)
    result = asyncio.run(propose_adaptation(
        _context(), [{
            "observation_id": "evidence-receiving",
            "kind": "evidence_result", "step_id": "receiving"}],
        assignment=_assignment(), llm_service=FakeLLM()))
    assert result["source"] == "deterministic"
    assert result["prompt_mode"] == "compact"
    assert result["failure_stage"] == "compact"
    assert any("no proposal" in error or "no parsed" in error
               for error in result["errors"])


def test_compact_path_allows_truthful_retain(monkeypatch):
    context = _context()

    async def fake_pinned(_llm, *, response_model, **_kwargs):
        return response_model.model_validate({
            "decision": "retain",
            "reason": "the accepted evidence is not sufficient",
            "observation_ids": ["evidence-receiving"],
        })

    class FakeLLM:
        pass

    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", fake_pinned)
    result = asyncio.run(propose_adaptation(
        context, [{
            "observation_id": "evidence-receiving",
            "kind": "evidence_result", "step_id": "receiving"}],
        assignment=_assignment(), llm_service=FakeLLM()))
    assert result["source"] == "model_compact"
    assert result["proposal"]["decision"] == "retain"


def test_compact_call_binds_triggering_observations_when_role_filter_is_empty(
        monkeypatch):
    """A valid typed request must not be lost to empty filtered observations."""
    async def fake_pinned(_llm, *, response_model, **_kwargs):
        return response_model.model_validate({
            "decision": "replan",
            "reason": "the accepted role evidence is sufficient",
            "observation_ids": [],
            "work_request": {
                "operation": "invoice_reconciliation",
                "invoice_step_id": "invoice",
                "purchase_order_step_id": "purchase-order",
                "receiving_step_id": "receiving",
                "currency": "USD",
            },
        })

    class FakeLLM:
        pass

    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", fake_pinned)
    result = asyncio.run(propose_adaptation(
        _context(), [{
            "observation_id": "evidence-unrelated",
            "kind": "evidence_result",
            "step_id": "unrelated-source"}],
        assignment=_assignment(), llm_service=FakeLLM()))
    assert result["source"] == "model_compact", result
    assert result["proposal"]["observation_ids"] == ["evidence-unrelated"]


def test_legacy_compact_fallback_uses_the_narrow_model_and_binds_observations(
        monkeypatch):
    """The post-failure compact fallback must not lose the typed request."""
    context = _context()
    # No unresolved business requirement: compact-first is skipped, the full
    # call fails, and the legacy bounded fallback is the path under test.
    context.pop("business_requirements", None)
    calls = []

    async def fake_pinned(_llm, *, response_model, **kwargs):
        calls.append(response_model.__name__)
        if response_model.__name__ in (
                "WorkAdaptationProposal", "AdaptationProposal"):
            return None
        return response_model.model_validate({
            "decision": "replan",
            "reason": "the accepted role evidence is sufficient",
            "observation_ids": [],
            "work_request": {
                "operation": "invoice_reconciliation",
                "invoice_step_id": "invoice",
                "purchase_order_step_id": "purchase-order",
                "receiving_step_id": "receiving",
                "currency": "USD",
            },
        })

    class FakeLLM:
        pass

    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", fake_pinned)
    result = asyncio.run(propose_adaptation(
        context, [{
            "observation_id": "evidence-unrelated",
            "kind": "evidence_result",
            "step_id": "unrelated-source"}],
        assignment=_assignment(), llm_service=FakeLLM()))
    assert calls == [
        "AdaptationProposal", "CompactEmployeeWorkProposal"]
    assert result["source"] == "model_compact", result
    assert result["prompt_mode"] == "compact"
    assert result["proposal"]["observation_ids"] == ["evidence-unrelated"]
    assert (result["proposal"].get("work_request") or {}).get(
        "receiving_step_id") == "receiving"


def _reviewed_quote_context():
    context = _quote_context(
        {"currency": "USD", "freight": "9.00", "tax_basis": "none"})
    context["quote_lines"] = [{"item_id": "QH-21", "quantity": "5"}]
    context["rules"] = {"allowed_work_requests": ["quote_calculation"]}
    context["waiting"] = []
    context["missing_prerequisites"] = []
    context["business_requirements"] = []
    return context


def _reviewed_freight_term(step_id="price-rows", source="fact", kind=None):
    from core.employee_money_terms import ROLE_FREIGHT_AMOUNT
    from core.reviewed_formula_terms import REVIEWED_FORMULA

    return {
        "source": source,
        "role": ROLE_FREIGHT_AMOUNT,
        "source_refs": [{
            "kind": REVIEWED_FORMULA if kind is None else kind,
            "id": "freight-formula-1",
            "step_id": step_id,
        }],
    }


def test_compact_quote_selects_reviewed_freight_reference():
    from unittest.mock import patch

    context = _reviewed_quote_context()
    term = _reviewed_freight_term()
    with patch(
        "core.employee_money_terms.resolve_accepted_term",
        return_value=term,
    ):
        compact = _compact_single_request_context(
            context, [], require_unresolved_requirement=True)
    assert compact is not None

def _compact_result(assignment, waiting=None):
    from unittest.mock import patch
    context = {**_reviewed_quote_context(), "assignment": assignment,
               "waiting": [] if waiting is None else waiting}
    with patch("core.employee_money_terms.resolve_accepted_term",
               return_value=_reviewed_freight_term()):
        return _compact_single_request_context(
            context, [], require_unresolved_requirement=True,
            assignment=assignment)

def _blocked_assignment(**overrides):
    assignment = {
        "status": "blocked", "steps": [],
        "deliverables": [
            {"required": True, "kind": "document", "status": "pending"}]}
    assignment.update(overrides)
    return assignment

def test_compact_retain_gate_uses_assignment_schema_and_prompt():
    import pytest
    from pydantic import ValidationError
    result = _compact_result(_blocked_assignment())
    model = result["response_model"]
    prompt = result["prompt"]
    model.model_validate({"decision": "replan"})
    model.model_validate({"decision": "clarify"})
    with pytest.raises(ValidationError):
        model.model_validate({"decision": "retain"})
    assert "Retain is unavailable" in prompt
    assert "one specific question" in prompt
    for assignment, waiting in [
        (_blocked_assignment(
            steps=[{"adapter": "quote.calculate"}]), None),
        (_blocked_assignment(), [{"id": "w1", "status": "open"}]),
        (_blocked_assignment(deliverables=[
            {"required": True, "kind": "document", "status": "complete"}]),
         None),
    ]:
        result = _compact_result(assignment, waiting)
        model = result["response_model"]
        prompt = result["prompt"]
        model.model_validate({"decision": "retain"})
        assert "Retain is unavailable" not in prompt


def test_compact_quote_rejects_reviewed_freight_for_wrong_or_unverified_step():
    from unittest.mock import patch

    cases = [
        (_reviewed_freight_term(step_id="missing-step"), True),
        (_reviewed_freight_term(step_id="price-rows"), False),
    ]
    for term, verified in cases:
        context = _reviewed_quote_context()
        context["available_business_operations"][0]["evidence"][0][
            "verified"] = verified
        with patch(
            "core.employee_money_terms.resolve_accepted_term",
            return_value=term,
        ):
            compact = _compact_single_request_context(
                context, [], require_unresolved_requirement=True)
        assert compact is None


def test_compact_quote_rejects_unrelated_freight_source():
    from unittest.mock import patch

    terms = [
        _reviewed_freight_term(source="policy"),
        _reviewed_freight_term(kind="unrelated_ref"),
    ]
    for term in terms:
        context = _reviewed_quote_context()
        with patch(
            "core.employee_money_terms.resolve_accepted_term",
            return_value=term,
        ):
            compact = _compact_single_request_context(
                context, [], require_unresolved_requirement=True)
        assert compact is None


def test_compact_catalog_quote_schema_is_catalog_only_and_has_no_quantity():
    from typing import Literal

    from pydantic import ValidationError

    context = _quote_context(
        {"currency": "USD", "freight": "9.00", "tax_basis": "none"})
    context["quote_lines"] = [{"item_id": "QH-21", "quantity": "5"}]
    compact = _compact_single_request_context(
        context, [], require_unresolved_requirement=True)
    assert compact is not None
    model = compact["response_model"]
    work_model = model.model_fields["work_request"].annotation.__args__[0]
    assert work_model.__name__ == "CompactQuoteCalculationRequest"
    assert "quantity" not in work_model.model_fields
    assert work_model.model_fields["mode"].annotation == Literal["catalog"]
    assert work_model.model_fields["mode"].default == "catalog"
    work_schema = model.model_json_schema()["$defs"][work_model.__name__]
    assert "quantity" not in work_schema["properties"]
    fields_line = compact["prompt"].split(
        "work_request fields:", 1)[1].splitlines()[0]
    assert "quantity" not in fields_line
    assert "mode" in fields_line

    base_request = {
        "source_step_id": "price-rows",
        "item_id": "Item",
        "unit_price": "Price",
        "category": "Qty",
        "currency": "Currency",
    }
    accepted = model.model_validate({
        "decision": "replan",
        "work_request": base_request,
    })
    assert accepted.work_request.mode == "catalog"
    assert accepted.work_request.source_step_id == "price-rows"
    assert accepted.work_request.item_id == "Item"
    assert accepted.work_request.unit_price == "Price"
    assert accepted.work_request.category == "Qty"

    for change in (
            {"mode": "workbook"},
            {"quantity": "Qty"},
            {"item_id": "QH-21"},
            {"unit_price": "14.00"},
            {"category": "QH-21"}):
        invalid_request = {**base_request, **change}
        with pytest.raises(ValidationError):
            model.model_validate({
                "decision": "replan",
                "work_request": invalid_request,
            })


@pytest.mark.parametrize("column_count", [20, 25])
def test_compact_catalog_quote_wide_schema_stays_catalog_only_without_quantity(
        column_count):
    from typing import Literal

    from pydantic import ValidationError

    columns = [f"Price Column {index}" for index in range(column_count)]
    context = _quote_context(
        {"currency": "USD", "freight": "9.00", "tax_basis": "none"})
    context["quote_lines"] = [{"item_id": "QH-21", "quantity": "5"}]
    context["evidence_results"][0]["schema"] = [
        {"column": column} for column in columns]
    compact = _compact_single_request_context(
        context, [], require_unresolved_requirement=True)
    assert compact is not None
    model = compact["response_model"]
    work_model = model.model_fields["work_request"].annotation.__args__[0]
    assert work_model.__name__ == "CompactQuoteCalculationRequest"
    assert "quantity" not in work_model.model_fields
    assert work_model.model_fields["mode"].annotation == Literal["catalog"]
    assert work_model.model_fields["mode"].default == "catalog"
    work_schema = model.model_json_schema()["$defs"][work_model.__name__]
    assert "quantity" not in work_schema["properties"]
    base_request = {
        "source_step_id": "price-rows",
        "item_id": columns[0],
        "unit_price": columns[1],
    }
    accepted = model.model_validate({
        "decision": "replan",
        "work_request": base_request,
    })
    assert accepted.work_request.mode == "catalog"
    for change in ({"mode": "workbook"}, {"quantity": "Qty"}):
        with pytest.raises(ValidationError):
            model.model_validate({
                "decision": "replan",
                "work_request": {**base_request, **change},
            })


@pytest.mark.parametrize(
    "columns,rows,item_id,preview,total,expected",
    [
        (
            ["Item ID", "Alt ID", "Unit Price", "Category"],
            [{"Item ID": "QH-21", "Alt ID": "QH-21", "Unit Price": "1"}],
            "QH-21", {"total_count": 1}, 1, ["Item ID", "Alt ID"],
        ),
        (
            [f"Column {index}" for index in range(20)],
            [{"Column 3": "QH-21", "Column 7": "QH-21"}],
            "QH-21", {"total_count": 1}, 1, ["Column 3", "Column 7"],
        ),
        (
            ["Item ID", "Unit Price", "Category"],
            [{"Item ID": "other", "Unit Price": "1"}],
            "QH-21", {"total_count": 1}, 1,
            ["Item ID", "Unit Price", "Category"],
        ),
        (
            ["Item ID", "Unit Price", "Category"],
            [{"Item ID": "QH-21", "Unit Price": "1"}],
            "QH-21", {"total_count": 2}, 1,
            ["Item ID", "Unit Price", "Category"],
        ),
    ],
)
def test_compact_quote_item_id_matches_catalog_columns(
        columns, rows, item_id, preview, total, expected):
    from typing import Literal

    assert len(rows) == total
    context = _quote_context(
        {"currency": "USD", "freight": "9.00", "tax_basis": "none"})
    context["quote_lines"] = [{"item_id": item_id, "quantity": "1"}]
    evidence = context["evidence_results"][0]
    evidence["schema"] = [{"column": column} for column in columns]
    evidence["rows"] = rows
    evidence["preview"] = preview
    compact = _compact_single_request_context(
        context, [], require_unresolved_requirement=True)
    assert compact is not None
    model = compact["response_model"]
    work_model = model.model_fields["work_request"].annotation.__args__[0]
    assert (work_model.model_fields["item_id"].annotation
            == Literal[tuple(expected)])


@pytest.mark.parametrize("invalid_first", [True, False])
def test_compact_catalog_quote_expansion_uses_catalog_and_has_no_demand(
        monkeypatch, invalid_first):
    context = _quote_context(
        {"currency": "USD", "freight": "9.00", "tax_basis": "none"})
    context["quote_lines"] = [
        {"item_id": "QH-21", "quantity": "5"},
        {"item_id": "QH-22", "quantity": "3"},
    ]
    assignment = _quote_assignment()
    observations = [{
        "observation_id": "waiting-1", "kind": "waiting_state",
        "step_id": "await"}]
    prompts = []

    async def fake_pinned(_llm, *, response_model, prompt, **_kwargs):
        prompts.append(prompt)
        work_request = {
            "source_step_id": "price-rows",
            "item_id": "Item",
            "unit_price": "Price",
            "currency": "Currency",
            "freight_ref": "freight",
            "tax_basis": "none",
            "tax_ref": "tax_basis",
        }
        if invalid_first and len(prompts) == 1:
            work_request["unit_price"] = "Item"
        return response_model.model_validate({
            "decision": "replan",
            "reason": "catalog quote",
            # Mode is omitted on purpose: the schema default must be catalog.
            "work_request": work_request,
        })

    class FakeLLM:
        pass

    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", fake_pinned)
    # This test checks compact expansion; durable compilation is exercised by
    # the full adaptation suite.
    monkeypatch.setattr(
        "core.employee_adaptation._adaptation_errors",
        lambda *_args, **_kwargs: [])
    result = asyncio.run(propose_adaptation(
        context, observations, assignment=assignment, llm_service=FakeLLM()))
    if invalid_first:
        assert len(prompts) == 2
        assert "distinct" in prompts[1]
    assert result["source"] == "model_compact", result
    assert result["technical_fallback"] is False
    request = result["proposal"]["work_request"]
    assert request["operation"] == "quote_calculation"
    assert request["mode"] == "catalog"
    assert request["source_step_id"] == "price-rows"
    assert request["price_lookup"] == {
        "item_column": "Item",
        "price_column": "Price",
        "currency_column": "Currency",
    }
    assert request["currency"] == "USD"
    assert request["freight"] == {
        "value": "9.00", "currency": None, "authority_ref": "freight"}
    assert request["tax"] == {
        "basis": "none", "value": "", "authority_ref": "tax_basis"}
    assert "quantity" not in request
    assert request["columns"] is None
    assert "Qty" not in json.dumps(request)
    assert "Omit quantity entirely" in prompts[0]
    assert '"quote_lines": [{"item_id": "QH-21"' in prompts[0]


def _compact_context_payload(compact):
    import json

    text = compact["prompt"].split("CONTEXT:\n", 1)[1]
    text = text.split("\n\nOBSERVATIONS:\n", 1)[0]
    return json.loads(text)


def test_compact_catalog_quote_requested_item_matches_bounded_preview():
    import json

    context = _quote_context(
        {"currency": "USD", "freight": "9.00", "tax_basis": "none"})
    columns = (["SKU", "Order code", "List", "Price"]
               + [f"Extra {index}" for index in range(20)] + ["Late"])
    rows = []
    for index in range(25):
        row = {column: "" for column in columns}
        row.update({
            "SKU": " X1 ", "Order code": "X1",
            "List": 123 if index == 0 else index + 2,
            "Price": f"90{index}.55", "Late": "Z9",
        })
        row["Extra 0"] = True
        row["Extra 1"] = "RAW-SECRET"
        rows.append(row)
    context["evidence_results"][0]["schema"] = [
        {"column": column} for column in columns]
    context["evidence_results"][0]["rows"] = rows
    context["quote_lines"] = (
        [{"item_id": "X1", "quantity": "1"},
         {"item_id": "Z9", "quantity": "1"},
         {"item_id": "123", "quantity": "1"},
         {"item_id": "True", "quantity": "1"}]
        + [{"item_id": f"MISSING-{index}", "quantity": "1"}
           for index in range(16)]
        + [{"item_id": "X1", "quantity": "1"} for _ in range(5)])
    compact = _compact_single_request_context(
        context, [], require_unresolved_requirement=True)
    assert compact is not None
    payload = _compact_context_payload(compact)
    evidence = payload["evidence"][0]
    assert evidence["data_preview"] == {}
    assert "rows" not in evidence
    assert [entry["column"] for entry in evidence["schema"]] == columns[:20]
    matches = evidence["requested_item_matches"]
    assert len(matches) == 20
    assert [entry["line_index"] for entry in matches] == list(range(20))
    assert all(set(entry) == {
        "line_index", "matched_columns", "matching_row_count"}
        for entry in matches)
    assert matches[0] == {
        "line_index": 0, "matched_columns": ["SKU", "Order code"],
        "matching_row_count": 20,
    }
    assert matches[1] == {
        "line_index": 1, "matched_columns": [], "matching_row_count": 0,
    }
    assert matches[2] == {
        "line_index": 2, "matched_columns": ["List"],
        "matching_row_count": 1,
    }
    assert matches[3] == {
        "line_index": 3, "matched_columns": [], "matching_row_count": 0,
    }
    assert all(entry["matched_columns"] == []
               and entry["matching_row_count"] == 0
               for entry in matches[4:])
    evidence_text = json.dumps(evidence)
    assert "900.55" not in compact["prompt"]
    assert "RAW-SECRET" not in compact["prompt"]
    assert "900.55" not in evidence_text
    assert "RAW-SECRET" not in evidence_text


def test_compact_catalog_quote_match_counts_rows_not_matching_cells():
    context = _quote_context(
        {"currency": "USD", "freight": "9.00", "tax_basis": "none"})
    context["evidence_results"][0]["schema"] = [
        {"column": "SKU"}, {"column": "Order code"}, {"column": "List"}]
    context["evidence_results"][0]["rows"] = [
        {"SKU": "X1", "Order code": "X1", "List": 111},
        {"SKU": "Y1", "Order code": "Y1", "List": 222},
        {"SKU": "Y1", "Order code": "Y9", "List": 333},
    ]
    context["quote_lines"] = [
        {"item_id": "X1", "quantity": "1"},
        {"item_id": "Y1", "quantity": "2"},
    ]
    compact = _compact_single_request_context(
        context, [], require_unresolved_requirement=True)
    assert compact is not None
    payload = _compact_context_payload(compact)
    evidence = payload["evidence"][0]
    assert evidence["requested_item_matches"] == [
        {"line_index": 0, "matched_columns": ["SKU", "Order code"],
         "matching_row_count": 1},
        {"line_index": 1, "matched_columns": ["SKU", "Order code"],
         "matching_row_count": 2},
    ]
    for raw_value in ("111", "222", "333"):
        assert raw_value not in compact["prompt"]


def test_compact_workbook_quote_evidence_has_no_requested_item_matches():
    context = _quote_context(
        {"currency": "USD", "freight": "9.00", "tax_basis": "none"})
    context["evidence_results"][0]["rows"] = [
        {"Item": "X1", "Qty": "2", "Price": "987.65", "Currency": "USD"}]
    compact = _compact_single_request_context(
        context, [], require_unresolved_requirement=True)
    assert compact is not None
    payload = _compact_context_payload(compact)
    evidence = payload["evidence"][0]
    assert "requested_item_matches" not in evidence
    assert "rows" not in evidence
    assert "987.65" not in compact["prompt"]


def _reviewed_freight_formula_assignment(
    *,
    formula_column="Freight by weight",
    freight_value="105.00",
    source_refs=None,
    validity=None,
):
    import copy

    step = new_step(
        step_id="price-rows", title="Read price rows",
        operation_type="retrieve", adapter="workbook.read",
        inputs={
            "resource_binding": {
                "resource_id": "prices", "source_version": "v1",
                "representation": "tabular"},
            "formula_column": formula_column,
            "formula_row": 2,
        },
        effect="read_only")
    step.update(status="applied", operation_id="op-price-rows", result={
        "rows": [{
            "Item": "QH-21", "Qty": 5, "Price": 14.0,
            "Currency": "USD", formula_column: freight_value,
            "__sheet_row": 2,
        }],
        "row_numbers": [2],
        "schema": [
            {"column": "Item"}, {"column": "Qty"},
            {"column": "Price"}, {"column": "Currency"},
            {"column": formula_column},
        ],
        "matched_count": 1,
        "truncated": False,
        "coverage": {"complete": True, "known": True, "truncated": False},
        "source_version": "v1",
        "resource_id": "prices",
        "formula_proof": {
            "cell": "Prices!F2",
            "formula": "=Weight*Rate",
            "computation": freight_value,
            "workbook_revision": "v1",
            "dependencies": [],
            "steps": [],
        },
        "verification": {
            "status": "verified", "resource_id": "prices", "version": "v1",
            "coverage": {"complete": True, "truncated": False},
        },
    })
    refs = source_refs if source_refs is not None else [{
        "kind": "reviewed_workbook_formula_v1",
        "id": "lesson-1",
        "lesson_revision": "1",
        "resource_id": "prices",
        "source_version": "v1",
        "step_id": "price-rows",
        "sha256": "formula-proof-sha",
    }]
    teaching = new_teaching_snapshot(revision="reviewed-freight-compact")
    teaching["terms"] = {"currency": "USD", "tax_basis": "none"}
    return new_assignment(
        objective="Quote the price list using the reviewed freight formula",
        employee_id="lead-1", workspace_id="ws-1", tenant_id="tenant-1",
        teaching_snapshot=teaching, steps=[step],
        authorized_actions=["retrieve", "calculate"],
        provenance={
            "agent_id": "agent-1",
            "formula_scope": {
                "task": "quote", "category": "machinery", "unit": "lb"},
        },
        facts=[{
            "fact_id": "freight",
            "authority_ref": "freight",
            "field_id": "freight_amount",
            "value": freight_value,
            "value_type": "decimal",
            "evidence_state": "established",
            "subject": {
                "workspace_id": "ws-1", "tenant_id": "tenant-1",
                "agent_id": "agent-1"},
            "validity": (
                {"currency": "USD"} if validity is None
                else copy.deepcopy(validity)),
            "source_refs": copy.deepcopy(refs),
        }],
    )


def _reviewed_freight_formula_context(
    *,
    formula_column="Freight by weight",
    verified=True,
    wide_schema=False,
):
    schema = [
        {"column": "Item"}, {"column": "Qty"},
        {"column": "Price"}, {"column": "Currency"},
        {"column": formula_column},
    ]
    if wide_schema:
        schema += [{"column": f"Extra {index}"} for index in range(20)]
    return {
        "objective": "Quote the price list while the receiving record is owed",
        "identity": {"workspace_id": "ws-1", "tenant_id": "tenant-1"},
        "teaching": {
            "terms": {"currency": "USD", "tax_basis": "none"}},
        "rules": {"allowed_work_requests": ["quote_calculation"]},
        "waiting": [{
            "step_id": "await", "fact": "receiving",
            "subject": "purchase order PO-QH-8100",
            "blocks": "invoice reconciliation",
        }],
        "missing_prerequisites": [],
        "available_business_operations": [{
            "operation": "quote_calculation",
            "label": "quote calculation",
            "status": "ready",
            "missing": [],
            "evidence": [{
                "step_id": "price-rows", "shape": "tabular",
                "verified": verified,
                "title": "Read price rows",
                "columns": [item["column"] for item in schema],
            }],
            "roles": {},
            "known_identities": {},
        }],
        "evidence_results": [{
            "step_id": "price-rows", "business_role": "quote_rows",
            "data_keys": [], "data_preview": {}, "schema": schema,
        }],
        "business_requirements": [],
    }


def _propose_reviewed_freight_quote(
    monkeypatch,
    assignment,
    context,
    *,
    freight_ref="Freight by weight",
    source_step_id="price-rows",
    work_request_overrides=None,
):
    async def fake_pinned(_llm, *, response_model, **_kwargs):
        work_request = {
            "operation": "quote_calculation",
            "source_step_id": source_step_id,
            "item_id": "Item",
            "quantity": "Qty",
            "unit_price": "Price",
            "currency": "Currency",
            "freight_ref": freight_ref,
            "tax_basis": "none",
            "tax_ref": "tax_basis",
        }
        work_request.update(work_request_overrides or {})
        return response_model.model_validate({
            "decision": "replan",
            "reason": "apply reviewed freight",
            "work_request": work_request,
        })

    class FakeLLM:
        pass

    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", fake_pinned)
    return asyncio.run(propose_adaptation(
        context, [{
            "observation_id": "obs-price-rows",
            "kind": "evidence_result", "step_id": "price-rows"}],
        assignment=assignment, llm_service=FakeLLM()))


def test_compact_quote_maps_formula_column_label_to_reviewed_freight(
        monkeypatch):
    assignment = _reviewed_freight_formula_assignment()
    result = _propose_reviewed_freight_quote(
        monkeypatch, assignment,
        _reviewed_freight_formula_context())

    assert result["source"] == "model_compact", result
    assert result["technical_fallback"] is False
    assert result.get("missing_quote_freight") is not True
    request = result["proposal"]["work_request"]
    assert request["operation"] == "quote_calculation"
    assert request["mode"] == "workbook"
    assert request["source_step_id"] == "price-rows"
    assert request["freight"]["authority_ref"] == "freight"
    assert request["freight"]["value"] == "105.00"
    assert request["tax"]["basis"] == "none"
    assert request["tax"]["value"] == ""
    assert request["tax"]["authority_ref"] == "tax_basis"
    assert request["columns"]["item_id"] == "Item"
    assert request["columns"]["quantity"] == "Qty"
    assert request["columns"]["unit_price"] == "Price"
    assert request["columns"]["currency"] == "Currency"
    assert request["currency"] == "USD"


def test_compact_quote_existing_typed_authority_id_wins_over_formula_mapping(
        monkeypatch):
    assignment = _reviewed_freight_formula_assignment()
    assignment["facts"].append({
        "fact_id": "broker_freight",
        "authority_ref": "broker_freight",
        "field_id": "freight_amount",
        "value": "12.00",
        "value_type": "decimal",
        "evidence_state": "established",
        "validity": {"currency": "USD"},
        "source_refs": [{
            "kind": "owner_gap_answer", "id": "q-broker-freight",
            "actor_id": "lead-1"}],
    })
    result = _propose_reviewed_freight_quote(
        monkeypatch, assignment, _reviewed_freight_formula_context(),
        freight_ref="broker_freight")

    assert result["source"] == "model_compact", result
    request = result["proposal"]["work_request"]
    assert request["freight"]["authority_ref"] == "broker_freight"
    assert request["freight"]["value"] == "12.00"


def _assert_compact_formula_freight_not_mapped(
        monkeypatch, assignment, context, **kwargs):
    result = _propose_reviewed_freight_quote(
        monkeypatch, assignment, context, **kwargs)
    assert result["source"] == "deterministic", result
    assert result["technical_fallback"] is True, result
    assert result.get("missing_quote_freight") is True, result
    return result


def test_compact_quote_rejects_non_formula_unknown_freight_ref(monkeypatch):
    _assert_compact_formula_freight_not_mapped(
        monkeypatch, _reviewed_freight_formula_assignment(),
        _reviewed_freight_formula_context(), freight_ref="Freight amount")


def test_compact_quote_rejects_formula_label_for_other_source_step(
        monkeypatch):
    _assert_compact_formula_freight_not_mapped(
        monkeypatch, _reviewed_freight_formula_assignment(),
        _reviewed_freight_formula_context(wide_schema=True),
        source_step_id="other-price-rows")


def test_compact_quote_rejects_unverified_formula_source_step(monkeypatch):
    _assert_compact_formula_freight_not_mapped(
        monkeypatch, _reviewed_freight_formula_assignment(),
        _reviewed_freight_formula_context(verified=False))
    assignment = _reviewed_freight_formula_assignment()
    assignment["steps"][0]["result"]["verification"]["status"] = "pending"
    _assert_compact_formula_freight_not_mapped(
        monkeypatch, assignment, _reviewed_freight_formula_context())


def test_compact_quote_rejects_owner_authored_freight_without_formula_proof(
        monkeypatch):
    assignment = _reviewed_freight_formula_assignment(source_refs=[{
        "kind": "owner_gap_answer", "id": "q-freight", "actor_id": "lead-1"}])
    _assert_compact_formula_freight_not_mapped(
        monkeypatch, assignment, _reviewed_freight_formula_context())


def test_compact_quote_rejects_ambiguous_reviewed_freight_receipts(monkeypatch):
    from copy import deepcopy

    base = _reviewed_freight_formula_assignment()
    ref = base["facts"][0]["source_refs"][0]
    for refs in (
        [ref, {**ref, "id": "lesson-2"}],
        [ref, {
            "kind": "owner_gap_answer", "id": "q-freight",
            "actor_id": "lead-1"}],
    ):
        assignment = deepcopy(base)
        assignment["facts"][0]["source_refs"] = deepcopy(refs)
        _assert_compact_formula_freight_not_mapped(
            monkeypatch, assignment, _reviewed_freight_formula_context())
    ambiguous_fact = deepcopy(base)
    ambiguous_fact["facts"].append({
        **deepcopy(ambiguous_fact["facts"][0]),
        "authority_ref": "freight",
        "value": "120.00",
    })
    _assert_compact_formula_freight_not_mapped(
        monkeypatch, ambiguous_fact, _reviewed_freight_formula_context())


def test_compact_quote_rejects_expired_reviewed_freight_fact(monkeypatch):
    assignment = _reviewed_freight_formula_assignment(validity={
        "currency": "USD", "expires_at": "2020-01-01T00:00:00+00:00"})
    _assert_compact_formula_freight_not_mapped(
        monkeypatch, assignment, _reviewed_freight_formula_context())


def test_compact_quote_rejects_historical_freight_formula_proof(monkeypatch):
    assignment = _reviewed_freight_formula_assignment()
    assignment["steps"][0]["depends_on"] = ["old-source"]
    old = new_step(
        step_id="old-source", title="Old source read",
        operation_type="retrieve", adapter="workbook.read",
        effect="read_only", required=False)
    old.update(
        status="superseded", historical_source_replaced_by="new-source")
    new = new_step(
        step_id="new-source", title="Replacement source read",
        operation_type="retrieve", adapter="workbook.read",
        effect="read_only")
    new.update(status="applied", result={"summary": "replacement"})
    assignment["steps"].extend([old, new])
    _assert_compact_formula_freight_not_mapped(
        monkeypatch, assignment, _reviewed_freight_formula_context())
