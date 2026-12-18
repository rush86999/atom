"""Employee reasoning proposals remain read-only and compile deterministically."""
from __future__ import annotations

import asyncio

import pytest

from core.employee_proposal import (
    EmployeeWorkProposal,
    build_employee_context,
    business_routing_notice,
    compile_employee_proposal,
    employee_job_view,
    propose_employee_work,
    validate_employee_proposal,
)
from core.assignment_plan import new_assignment, new_step, new_teaching_snapshot


def _context():
    source = {
        "resource_id": "fixture:price-book.xlsx",
        "kind": "workbook",
        "representation": "xlsx",
        "file_name": "price-book.xlsx",
        "sheet": "Prices",
        "columns": ["SKU", "Price", "Quantity"],
        "numeric_columns": ["Price", "Quantity"],
        "source_version": "sha-v1",
        "coverage": {"known": True, "truncated": False},
    }
    return build_employee_context(
        objective="Prepare a quoted price for the customer",
        employee_id="employee-1", agent_id="agent-1",
        workspace_id="ws-a", tenant_id="t-a",
        teaching=new_teaching_snapshot(
            revision="teach-1",
            effective_lesson_ids=[{"id": "lesson-1", "revision": 2}]),
        sources=[source],
        facts=[{
            "fact_id": "eligible",
            "value": True,
            "evidence_state": "established",
            "subject": {"kind": "customer", "id": "cust-1"},
            "source_refs": [{"resource_id": "agreement-1", "version": "v3"}],
        }],
        action_views=[{
            "action": "inventory.get_item", "effect": "read_only",
            "description": "Read item availability",
        }],
        authorized_actions=["retrieve"],
    )


def test_context_is_bounded_and_excludes_paths():
    context = _context()
    assert context["sources"][0]["source_id"] == "fixture:price-book.xlsx"
    assert "path" not in context["sources"][0]
    assert context["rules"]["can_execute"] is False
    assert context["identity"]["execution_owner"] == "assignment"


def _price_quote_context():
    context = _context()
    context["quote_lines"] = [{
        "item_id": "SKU-1",
        "price_basis": "list",
        "unit": "ea",
        "quantity": "1",
        "pack_size": "1",
        "currency": "USD",
    }]
    context["confirmed_price_currency"] = "USD"
    context["authorized_actions"] = ["retrieve"]
    context["unread_sources"] = [{
        "source_id": "fixture:price-book.xlsx",
        "kind": "workbook",
        "read": False,
    }]
    context["evidence_results"] = []
    context["waiting"] = None
    context["connected_read_answer"] = None
    return context


def _clarification_only_proposal():
    return {
        "proposal_kind": "clarification",
        "evidence_reads": [],
        "clarification": {
            "question": "Please restate the price basis from quote_lines.",
        },
    }


def test_clarification_only_restating_supplied_quote_is_rejected():
    result = validate_employee_proposal(
        _clarification_only_proposal(), _price_quote_context())
    assert result["valid"] is False
    assert any("workbook" in error for error in result["errors"])


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(
            lambda c: c.update(quote_lines=[]), id="empty_quote_lines"),
        pytest.param(
            lambda c: c.update(confirmed_price_currency=None),
            id="no_confirmed_price_currency"),
        pytest.param(
            lambda c: c.update(authorized_actions=["inventory.get_item"]),
            id="retrieve_not_authorized"),
        pytest.param(
            lambda c: c.update(sources=[]), id="no_sources"),
        pytest.param(
            lambda c: c.update(
                sources=list(c["sources"]) + [
                    dict(c["sources"][0], source_id="fixture:other")]),
            id="multiple_sources"),
        pytest.param(
            lambda c: c.update(unread_sources=[]), id="no_unread_sources"),
        pytest.param(
            lambda c: c.update(
                unread_sources=list(c["unread_sources"]) + [
                    dict(c["unread_sources"][0], source_id="fixture:other")]),
            id="multiple_unread_sources"),
        pytest.param(
            lambda c: c["unread_sources"][0].update(
                source_id="fixture:other"),
            id="mismatched_source_id"),
        pytest.param(
            lambda c: (
                c["sources"][0].update(source_id=""),
                c["unread_sources"][0].update(source_id=""),
            ),
            id="empty_source_id"),
        pytest.param(
            lambda c: (
                c["sources"][0].update(kind="table"),
                c["unread_sources"][0].update(kind="table"),
            ),
            id="not_workbook"),
        pytest.param(
            lambda c: c["sources"][0].update(read=True),
            id="source_already_read"),
        pytest.param(
            lambda c: c["unread_sources"][0].update(read=True),
            id="unread_source_marked_read"),
        pytest.param(
            lambda c: c.update(evidence_results=[{"fact": "price"}]),
            id="has_evidence_results"),
        pytest.param(
            lambda c: c.update(waiting={"kind": "approval"}), id="waiting"),
        pytest.param(
            lambda c: c.update(connected_read_answer={"text": "read"}),
            id="connected_read_answer"),
    ],
)
def test_clarification_only_restatement_allowed_outside_fallback_gate(mutate):
    context = _price_quote_context()
    mutate(context)
    result = validate_employee_proposal(
        _clarification_only_proposal(), context)
    assert result["valid"] is True, result["errors"]


def test_combined_evidence_and_clarification_is_preserved():
    result = validate_employee_proposal(
        {
            "proposal_kind": "evidence_and_clarification",
            "evidence_reads": [{
                "step_id": "read-1",
                "source_id": "fixture:price-book.xlsx",
            }],
            "clarification": {
                "question": "Which quote line should be used?",
            },
        },
        _price_quote_context(),
    )
    assert result["valid"] is True, result["errors"]


def test_valid_evidence_and_clarification_proposal():
    context = _context()
    checked = validate_employee_proposal({
        "proposal_kind": "evidence_and_clarification",
        "reason": "The price source is available; eligibility is missing.",
        "evidence_reads": [{
            "step_id": "evidence-1", "title": "Read the price book",
            "source_id": "fixture:price-book.xlsx",
        }],
        "clarification": {
            "question": "Is the customer eligible for the agreement discount?",
            "concept": "discount_eligibility",
            "unblocks": "Applying the correct price.",
        },
    }, context)
    assert checked["valid"] is True, checked["errors"]
    assert checked["proposal"]["evidence_reads"][0]["step_id"] == "evidence-1"


@pytest.mark.parametrize("proposal,needle", [
    ({"proposal_kind": "evidence_read", "reason": "x",
      "evidence_reads": []}, "at least one read"),
    ({"proposal_kind": "clarification", "reason": "x"}, "requires a question"),
    ({"proposal_kind": "evidence_read", "reason": "x",
      "evidence_reads": [{"step_id": "e", "source_id": "missing"}]},
     "unknown source_id"),
    ({"proposal_kind": "evidence_read", "reason": "x",
      "evidence_reads": [{"step_id": "e", "action": "email.send"}]},
     "unknown action"),
    ({"proposal_kind": "evidence_read", "reason": "x",
      "evidence_reads": [{"step_id": "e", "source_id": "fixture:price-book.xlsx",
                          "action": "inventory.get_item"}]},
     "not both"),
])
def test_invalid_proposals_are_refused(proposal, needle):
    checked = validate_employee_proposal(proposal, _context())
    assert checked["valid"] is False
    assert any(needle in error for error in checked["errors"]), checked["errors"]


def test_deterministic_fallback_is_a_read_not_a_business_fact():
    context = _context()
    result = asyncio.run(propose_employee_work(context))
    assert result["source"] == "deterministic"
    assert result["proposal"]["proposal_kind"] == "evidence_read"
    assert result["proposal"]["evidence_reads"][0]["source_id"] == (
        "fixture:price-book.xlsx")


def test_model_proposal_is_captured_with_scoped_json_mode():
    context = _context()

    class FakeLLM:
        def __init__(self):
            self.kwargs = {}

        async def generate_structured_response(self, **kwargs):
            self.kwargs = kwargs
            return EmployeeWorkProposal(
                proposal_kind="clarification",
                reason="Eligibility changes the price",
                clarification={
                    "question": "Is the customer eligible for the agreement?",
                    "concept": "discount_eligibility",
                    "unblocks": "The final price.",
                },
            )

    fake = FakeLLM()
    result = asyncio.run(propose_employee_work(
        context, llm_service=fake, deadline_seconds=10))
    assert result["source"] == "model"
    assert result["proposal"]["proposal_kind"] == "clarification"
    assert fake.kwargs["output_mode"] == "json"
    assert fake.kwargs["cascade"] is False
    assert fake.kwargs["allow_moa"] is False
    assert "CONTEXT:" in fake.kwargs["prompt"]
    assert "customer-facing question" in fake.kwargs["prompt"]
    assert "invented example IDs" in fake.kwargs["prompt"]


def test_model_prompt_distinguishes_source_access_from_business_clarifications():
    context = _context()

    class PromptCapture:
        async def generate_structured_response(self, **kwargs):
            self.prompt = kwargs["prompt"]
            return EmployeeWorkProposal(
                proposal_kind="clarification",
                reason="Eligibility changes the price",
                clarification={
                    "question": "Is the customer eligible for the agreement?",
                    "concept": "discount_eligibility",
                    "unblocks": "The final price.",
                },
            )

    llm = PromptCapture()
    asyncio.run(propose_employee_work(context, llm_service=llm))
    prompt = llm.prompt
    assert (
        "If unread authorized evidence could answer the question or determine "
        'what source is absent, choose proposal_kind "evidence_read" with no '
        "clarification first"
        in prompt
    )
    assert (
        "clarification.question as a request to authorize or provide an "
        "identifiable source"
        in prompt
    )
    assert 'exact token "source_access"' in prompt
    assert (
        "Do not use source_access for status, approval, numeric information, "
        "or any other business fact."
        in prompt
    )
    assert (
        "Reserve all other clarification.concept values for business decisions"
        in prompt
    )
    assert (
        'Preserve proposal_kind "evidence_and_clarification" when unread '
        "authorized evidence must be read and a known, independent business "
        "decision also needs clarification"
        in prompt
    )


def test_invalid_model_output_falls_back_and_preserves_errors():
    context = _context()

    class BadLLM:
        async def generate_structured_response(self, **_kwargs):
            return {"proposal_kind": "evidence_read", "evidence_reads": []}

    result = asyncio.run(propose_employee_work(context, llm_service=BadLLM()))
    assert result["source"] == "deterministic"
    assert result["technical_fallback"] is True
    assert result["errors"]


def test_compiler_builds_planner_kwargs_with_facts_and_requirements():
    context = _context()
    source = {
        "resource_id": "fixture:price-book.xlsx",
        "kind": "workbook", "representation": "xlsx",
        "file_name": "price-book.xlsx", "sheet": "Prices",
        "columns": ["SKU", "Price"], "coverage": {"known": True},
    }
    proposal = {
        "proposal_kind": "evidence_read", "reason": "read first",
        "evidence_reads": [{
            "step_id": "evidence-1", "title": "Read prices",
            "source_id": "fixture:price-book.xlsx",
            "requires": [{"kind": "authority", "allow": ["retrieve"]}],
        }],
    }
    compiled = compile_employee_proposal(
        proposal, context, sources=[source],
        facts=[{"fact_id": "f1", "value": True,
                "evidence_state": "established"}])
    assert compiled["valid"] is True, compiled["errors"]
    kwargs = compiled["plan_kwargs"]
    assert kwargs["sources"][0]["requires"]
    assert kwargs["facts"][0]["fact_id"] == "f1"


def test_employee_job_view_reports_objective_facts_and_blockers():
    step = new_step(
        step_id="e1", title="Read prices", operation_type="retrieve",
        adapter="workbook.read", inputs={"resource_binding": {}},
        requires=[{"kind": "fact", "fact_id": "eligible", "equals": True}])
    step["status"] = "pending"
    step["readiness_blocker"] = {"truth": "unknown", "blockers": [
        {"kind": "qualification", "fact_id": "eligible"}]}
    assignment = new_assignment(
        objective="Quote the customer", employee_id="employee-1",
        workspace_id="ws-a", tenant_id="t-a", steps=[step],
        facts=[{"fact_id": "eligible", "value": None,
                "evidence_state": "missing"}])
    view = employee_job_view(assignment, open_obligations=[{
        "question_id": "q1", "question": "Is the customer eligible?"}])
    assert view["objective"] == "Quote the customer"
    assert view["facts"][0]["evidence_state"] == "missing"
    assert view["steps"][0]["readiness_blocker"]["truth"] == "unknown"
    assert view["open_obligations"][0]["question_id"] == "q1"
    notice = business_routing_notice({
        "error": {"code": "no_suitable_configured_model"}})
    assert notice["state"] == "configuration_required"
    # A finished job keeps the route audit but does not display a stale
    # configuration warning as though work were still pending.
    assignment["status"] = "completed"
    assert employee_job_view(
        assignment, routing={"error": {
            "code": "no_suitable_configured_model"}})[
                "routing_notice"] is None


@pytest.mark.parametrize("code, explanation", [
    ("deadline_cancelled", "did not finish in time or was interrupted"),
    ("provider_failure", "did not return a usable response"),
])
def test_technical_routing_notices_give_plain_recovery_guidance(code, explanation):
    raw_error = "Traceback: BrandX crashed with raw-exception-marker"
    notice = business_routing_notice({"error": {
        "code": code,
        "message": raw_error,
        "provider": "BrandX",
    }})
    assert notice["state"] == "reasoning_unavailable"
    assert notice["code"] == code
    assert explanation in notice["message"]
    assert "job, completed work and questions are preserved" in notice["message"]
    action = notice["next_action"]
    for fragment in (
        "local model",
        "finish loading",
        "Settings > AI Providers > Test Connection",
        "successful connection",
        "suitable model",
        "Resume on this job",
        "disabled",
        "failed step",
    ):
        assert fragment in action, action
    guidance = f"{notice['message']} {action}"
    assert "business answer" not in guidance.lower()
    assert raw_error not in guidance
    assert "BrandX" not in guidance
    assert "raw-exception-marker" not in guidance


def test_technical_routing_notices_share_guidance_with_distinct_messages():
    cancelled = business_routing_notice({"error": {"code": "deadline_cancelled"}})
    failed = business_routing_notice({"error": {"code": "provider_failure"}})
    assert cancelled["message"] != failed["message"]
    assert cancelled["next_action"] == failed["next_action"]


def test_other_routing_codes_keep_the_existing_fallback():
    notice = business_routing_notice({"error": {"code": "other_route_error"}})
    assert notice["state"] == "reasoning_unavailable"
    assert notice["code"] == "other_route_error"
    assert "temporarily unavailable" in notice["message"]
    assert "supply the requested business answer" in notice["next_action"]


@pytest.mark.parametrize("code", ["deadline_cancelled", "provider_failure"])
def test_employee_job_view_exposes_technical_notice_only_for_active_jobs(code):
    step = new_step(
        step_id="e1", title="Read prices", operation_type="retrieve",
        adapter="workbook.read", inputs={"resource_binding": {}})
    assignment = new_assignment(
        objective="Quote the customer", employee_id="employee-1",
        workspace_id="ws-a", tenant_id="t-a", steps=[step])
    routing = {"error": {
        "code": code,
        "message": "Traceback: BrandX raw-exception-marker",
        "provider": "BrandX",
    }}
    active_view = employee_job_view(assignment, routing=routing)
    assert active_view["routing_notice"] == business_routing_notice(routing)
    assert active_view["routing_notice"]["state"] == "reasoning_unavailable"
    assert "Traceback" not in repr(active_view)
    assert "BrandX" not in repr(active_view)
    assert "raw-exception-marker" not in repr(active_view)
    for status in ("completed", "cancelled"):
        assignment["status"] = status
        finished_view = employee_job_view(assignment, routing=routing)
        assert finished_view["routing_notice"] is None
        assert "Traceback" not in repr(finished_view)
        assert "BrandX" not in repr(finished_view)
        assert "raw-exception-marker" not in repr(finished_view)


def test_planner_carries_facts_and_source_requirements():
    from core.assignment_planner import plan_assignment

    source = {
        "kind": "workbook", "representation": "xlsx",
        "resource_id": "fixture:prices.xlsx",
        "dataset_name": "prices", "sheet": "Prices",
        "columns": ["SKU", "Price"], "source_version": "sha-v1",
        "coverage": {"known": True, "truncated": False},
        "requires": [{"kind": "authority", "allow": ["retrieve"]}],
    }
    plan = plan_assignment(
        objective="Prepare a cited price answer",
        sources=[source],
        facts=[{"fact_id": "eligible", "value": True,
                "evidence_state": "established"}],
        teaching_snapshot=new_teaching_snapshot(revision="teach-1"),
        authorized_actions=["retrieve"],
        employee_id="employee-1", workspace_id="ws-a", tenant_id="t-a",
    )
    assert plan["facts"][0]["fact_id"] == "eligible"
    assert plan["steps"][0]["requires"] == [
        {"kind": "authority", "allow": ["retrieve"]}]
    assert plan["completion_criteria"][0]["criterion_id"]


def test_compiler_collapses_duplicate_source_reads():
    context = _context()
    source = {
        "resource_id": "fixture:price-book.xlsx",
        "kind": "workbook", "representation": "xlsx",
        "file_name": "price-book.xlsx", "sheet": "Prices",
        "columns": ["SKU", "Price"], "coverage": {"known": True},
    }
    proposal = {
        "proposal_kind": "evidence_read", "reason": "read twice",
        "evidence_reads": [
            {"step_id": "evidence-1", "title": "Read prices",
             "source_id": "fixture:price-book.xlsx"},
            {"step_id": "evidence-2", "title": "Verify prices",
             "source_id": "fixture:price-book.xlsx"},
        ],
    }
    compiled = compile_employee_proposal(
        proposal, context, sources=[source])
    assert compiled["valid"] is True, compiled["errors"]
    assert len(compiled["plan_kwargs"]["sources"]) == 1


def test_duplicate_applied_reads_do_not_make_invoice_roles_ambiguous():
    from core.employee_proposal import operation_capabilities

    def read_step(step_id, resource_id, version, data):
        step = new_step(
            step_id=step_id, title=f"Read {resource_id}",
            operation_type="retrieve", adapter="document.text",
            inputs={"resource_binding": {
                "resource_id": resource_id,
                "source_version": version}},
            effect="read_only")
        step["status"] = "applied"
        step["result"] = {
            "verification": {"status": "verified"},
            "data": data,
        }
        return step

    assignment = new_assignment(
        objective="Reconcile the invoice",
        employee_id="employee-1", workspace_id="ws-a", tenant_id="t-a",
        steps=[
            read_step("source-1", "doc-po", "v1", {
                "po_id": "PO-7", "vendor_id": "V-9"}),
            read_step("source-2", "doc-rec", "v1", {
                "po_id": "PO-7", "received_quantity": "2"}),
            read_step("source-3", "doc-inv", "v1", {
                "invoice_id": "INV-7", "po_id": "PO-7", "quantity": "2",
                "unit_price": "120.00"}),
            read_step("source-4", "doc-po", "v1", {
                "po_id": "PO-7", "vendor_id": "V-9"}),
            read_step("source-5", "doc-rec", "v1", {
                "po_id": "PO-7", "received_quantity": "2"}),
        ])
    invoice = next(
        item for item in operation_capabilities(assignment)
        if item["operation"] == "invoice_reconciliation")
    assert invoice["status"] == "ready", invoice
    assert invoice["ambiguous_roles"] == []
    assert invoice["roles"] == {
        "invoice": ["source-3"],
        "purchase_order": ["source-1"],
        "receiving": ["source-2"],
    }


def test_deterministic_unread_fallback_is_capped_to_the_proposal_limit():
    from core.employee_job_runner import deterministic_unread_evidence_proposal
    from core.employee_proposal import MAX_EVIDENCE_READS

    unread = [{
        "resource_id": f"doc-{index}",
        "file_name": f"candidate-{index}.json",
        "kind": "document",
    } for index in range(8)]
    proposal = deterministic_unread_evidence_proposal(unread)
    assert proposal is not None
    reads = proposal["evidence_reads"]
    assert len(reads) == MAX_EVIDENCE_READS == 5
    assert [item["source_id"] for item in reads] == [
        f"doc-{index}" for index in range(5)]
