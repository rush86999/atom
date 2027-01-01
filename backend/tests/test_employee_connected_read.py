"""Connected read selection through the original employee launch contract."""
import copy
import json

import pytest

from core.employee_proposal import _proposal_prompt, validate_employee_proposal
from tests import test_assignment_routes as assignment_fixtures
from tests.test_zoho_supplier_review import _bill, _order, _patch_reads, _receipt

route_env = assignment_fixtures.route_env

ACTION = "connected.books.review_supplier_bill"
ARGS = {"organization_id": "123", "bill_id": "501", "purchaseorder_id": "601",
        "receive_ids": ["11"]}
OBJECTIVE = ("Review supplier bill 501 for organization 123 against purchase order "
             "601 and receipt 11. Report the total and sources. No posting.")


def _request():
    return {"objective": OBJECTIVE, "idempotency_key": "employee-connected-source",
            "authorized_actions": ["retrieve", "calculate", ACTION], "use_model": True}


def _proposal(arguments):
    return {"proposal_kind": "evidence_read", "reason": "Compare the selected records",
            "evidence_reads": [{"step_id": "compare", "title": "Review supplier bill",
                                "action": ACTION, "arguments": arguments}]}


STOCK_ACTION = "connected.inventory.lookup_stock_item"
TITLE = "Warehouse record identifier"


def _stock_view():
    return {
        "action": STOCK_ACTION,
        "effect": "read_only",
        "parameters_schema": {
            "type": "object",
            "properties": {
                "warehouse_id": {"type": "string", "title": TITLE},
                "item_id": {"type": "string"},
            },
            "required": ["warehouse_id", "item_id"],
        },
    }


def _stock_context(**extra):
    return {
        "objective": "Check stock item SKU-9.",
        "action_views": [_stock_view()],
        **extra,
    }


def _stock_proposal(arguments):
    return {
        "proposal_kind": "evidence_read",
        "reason": "Check the selected stock item",
        "evidence_reads": [{
            "step_id": "lookup",
            "title": "Look up stock item",
            "action": STOCK_ACTION,
            "arguments": arguments,
        }],
    }


def test_validator_recovers_one_missing_required_connected_argument():
    context = _stock_context()
    proposal = _stock_proposal({"item_id": "SKU-9"})
    checked = validate_employee_proposal(proposal, context)
    assert not checked["valid"]
    assert checked["missing_field"] == TITLE
    assert len(checked["errors"]) == 1


def test_validator_recovers_missing_field_without_schema_title():
    context = _stock_context()
    del context["action_views"][0]["parameters_schema"]["properties"]["warehouse_id"]["title"]
    proposal = _stock_proposal({"item_id": "SKU-9"})
    checked = validate_employee_proposal(proposal, context)
    assert not checked["valid"]
    assert checked["missing_field"] == "Warehouse ID"
    assert len(checked["errors"]) == 1


def test_validator_rejects_invented_argument_for_missing_field_recovery():
    context = _stock_context()
    proposal = _stock_proposal(
        {"item_id": "SKU-9", "invented_field": "made-up"})
    checked = validate_employee_proposal(proposal, context)
    assert not checked["valid"]
    assert "missing_field" not in checked


def test_missing_field_recovery_requires_single_schema_view():
    context = _stock_context(action_views=[_stock_view(), copy.deepcopy(_stock_view())])
    proposal = _stock_proposal({"item_id": "SKU-9"})
    checked = validate_employee_proposal(proposal, context)
    assert not checked["valid"]
    assert "missing_field" not in checked


def test_missing_field_recovery_skips_when_sources_present():
    context = _stock_context(sources=[{"source_id": "s1"}])
    proposal = _stock_proposal({"item_id": "SKU-9"})
    checked = validate_employee_proposal(proposal, context)
    assert not checked["valid"]
    assert "missing_field" not in checked


_ACTION = {
    "action": "connected.read",
    "effect": "read_only",
    "parameters_schema": {
        "required": ["item_id", "note_ids"],
        "properties": {
            "item_id": {"type": "string", "description": "DESCRIPTION LEAK"},
            "note_ids": {"type": "array", "items": {"type": "string"}},
        },
    },
}


def test_missing_field_recovery_skips_when_connected_read_answer_present():
    context = _stock_context(connected_read_answer={"total": 10})
    proposal = _stock_proposal({"item_id": "SKU-9"})
    checked = validate_employee_proposal(proposal, context)
    assert not checked["valid"]
    assert "missing_field" not in checked


@pytest.mark.parametrize(("answer", "obligations"), [
    (None, [{"question_id": "q-1", "resolution_value": "VALUE"}]),
    ({"question_id": "q-1"}, []),
    ({"question_id": "q-1"}, [
        {"question_id": "q-1", "resolution_value": "FIRST"},
        {"question_id": "q-1", "resolution_value": "SECOND"},
    ]),
    ({"question_id": "q-1"}, [{"question_id": "q-other", "resolution_value": "VALUE"}]),
    ({"question_id": "q-1"}, [{"question_id": "q-1", "resolution_value": "  "}]),
])
def test_reminder_requires_unique_nonblank_answer(answer, obligations):
    context = {"connected_read_answer": answer,
               "resolved_obligations": obligations, "action_views": [_ACTION]}
    prompt = _proposal_prompt(context)
    context_text = "CONTEXT:\n" + json.dumps(context, sort_keys=True, default=str)
    assert prompt.endswith(context_text)
    assert "REMINDER" not in prompt


@pytest.mark.parametrize("views", [
    [],
    None,
    [_ACTION, _ACTION],
    [{"action": "connected.read", "effect": "read_only",
      "parameters_schema": {
        "required": ["item_id", "tags"],
        "properties": {"item_id": {"type": "string"},
                       "tags": {"type": "array", "items": {"type": "integer"}}}}}],
    [{"action": "connected.read", "effect": "retrieve",
      "parameters_schema": {
        "required": ["tags"], "properties": {"tags": {"type": "array"}}}}],
    [{"action": "connected.read", "effect": "read_only",
      "parameters_schema": {
        "required": ["item_id", "missing_id"],
        "properties": {"item_id": {"type": "string"}}}}],
    [{"action": "connected_write", "effect": "read_only",
      "parameters_schema": {
        "required": ["item_id"],
        "properties": {"item_id": {"type": "string"}}}}],
    [{"action": "read.connected", "effect": "read_only",
      "parameters_schema": {
        "required": ["item_id"],
        "properties": {"item_id": {"type": "string"}}}}],
    [{"action": "connected.read", "effect": "write",
      "parameters_schema": {
        "required": ["item_id"],
        "properties": {"item_id": {"type": "string"}}}}],
    [{"connected": True, "parameters_schema": {
        "required": ["item_id"],
        "properties": {"item_id": {"type": "string"}}}}],
])
def test_reminder_requires_one_connected_action_with_valid_schema(views):
    context = {"connected_read_answer": {"question_id": "q-1"},
               "resolved_obligations": [
                   {"question_id": "q-1", "resolution_value": "VALUE"}],
               "action_views": views}
    prompt = _proposal_prompt(context)
    context_text = "CONTEXT:\n" + json.dumps(context, sort_keys=True, default=str)
    assert prompt.endswith(context_text)
    assert "REMINDER" not in prompt


def test_reminder_lists_typed_required_arguments_from_action_schema():
    context = {
        "objective": "Read with the supplied identifier",
        "connected_read_answer": {"question_id": "q-1",
            "resolution_value": "MARKER VALUE LEAK",
            "annotation": "ANNOTATION LEAK"},
        "resolved_obligations": [{"question_id": "q-1",
            "resolution_value": "EXACT MATCHING ANSWER",
            "annotation": "ANNOTATION LEAK"}],
        "action_views": [_ACTION],
    }
    prompt = _proposal_prompt(context)
    context_text = "CONTEXT:\n" + json.dumps(context, sort_keys=True, default=str)
    prefix, reminder = prompt.split("\n\nREMINDER:", 1)
    assert prefix.endswith(context_text)
    suffix = "\n\nREMINDER:" + reminder
    assert " Required arguments for your single action read: " in suffix
    assert '{"item_id": "string", "note_ids": "array of strings"}' in suffix
    assert json.dumps("EXACT MATCHING ANSWER") in suffix
    assert "DESCRIPTION LEAK" not in suffix
    assert "MARKER VALUE LEAK" not in suffix
    assert "ANNOTATION LEAK" not in suffix


def test_missing_field_recovery_rejects_invented_item_value_without_extra_field():
    context = _stock_context()
    context["action_views"][0]["parameters_schema"]["properties"]["item_id"][
        "enum"] = ["SKU-9"]
    proposal = _stock_proposal({"item_id": "SKU-INVENTED"})
    checked = validate_employee_proposal(proposal, context)
    assert not checked["valid"]
    assert "missing_field" not in checked

def _patch_pinned_proposals(monkeypatch, *proposals):
    calls = []

    async def fake_pinned_structured_call(*args, **kwargs):
        calls.append((args, kwargs))
        if len(calls) > len(proposals):
            raise AssertionError("unexpected extra inference")
        return copy.deepcopy(proposals[len(calls) - 1])

    monkeypatch.setattr("api.assignment_routes._employee_llm",
                        lambda *args, **kwargs: object())
    monkeypatch.setattr("core.llm.pinned_planning.pinned_structured_call",
                        fake_pinned_structured_call)
    return calls


def test_catalog_excludes_writes_and_needs_no_provider(route_env, monkeypatch):
    reads = _patch_reads(monkeypatch)
    response = route_env["client"].get("/api/assignments/connected-reads")
    assert response.status_code == 200, response.text
    views = {item["action"]: item for item in response.json()["actions"]}
    assert ACTION in views
    assert set(views[ACTION]["parameters_schema"]["required"]) == set(ARGS)
    assert (views[ACTION]["parameters_schema"]["properties"]
            ["purchaseorder_id"]["title"]) == "Purchase order ID"
    assert (views[ACTION]["parameters_schema"]["properties"]
            ["receive_ids"]["title"]) == "Receipt IDs"
    assert (views["connected.inventory.get_purchase_order"]
            ["parameters_schema"]["properties"]["purchaseorder_id"]["title"]
            == "Purchase order ID")
    assert "connected.books.create_bill" not in views
    assert "connected.outlook.create_draft" not in views
    assert "connected.inventory.get_purchase_order" in views
    assert not reads


@pytest.mark.parametrize("included,total", [(True, "40.00"), (False, "43.00")])
def test_no_file_employee_read_preserves_sources_and_retry(route_env, monkeypatch, included, total):
    bill = _bill(is_inclusive_tax=included, total=total)
    bill["line_items"][0].update(quantity="10.000", rate="3.500")
    reads = _patch_reads(monkeypatch, bill=bill)
    contexts = []

    async def propose(context, **kwargs):
        contexts.append(context)
        return {"proposal": _proposal(ARGS), "source": "controlled_proposal",
                "technical_fallback": False, "errors": []}

    async def no_followup(*args, **kwargs):
        return []

    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *args: object())
    monkeypatch.setattr("api.assignment_routes._advance_employee_work", no_followup)
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", propose)
    client = route_env["client"]
    path = "/api/assignments/from-objective"
    response = client.post(path, json=_request())
    assert response.status_code == 200, response.text
    assert len(contexts) == 1
    views = contexts[0]["action_views"]
    assert [item["action"] for item in views] == [ACTION]
    assert set(views[0]["parameters_schema"]["required"]) == set(ARGS)
    step = response.json()["assignment"]["assignment"]["steps"][0]
    assert step["status"] == "applied", step
    assert response.json()["assignment"]["assignment"]["status"] == "completed"
    assert step["result_value"] == total
    assert step["result_unit"] == "CAD"
    assert step["result_breakdown"] == {
        "item_subtotal": "35.00", "freight": "5.00",
        "tax_amount": "3.00", "tax_treatment": "included" if included else "added"}
    assert "result" not in step
    assert [s["resource_id"] for s in step["result_sources"]] == ["501", "601", "11"]
    again = client.post(path, json=_request())
    assert again.status_code == 200, again.text
    assert again.json()["run_id"] == response.json()["run_id"]
    assert len(contexts) == 1
    assert len(reads) == 3
    assert route_env["calls"]["send"] == 0


def test_connected_read_without_model_is_unavailable_before_reads(route_env, monkeypatch):
    reads = _patch_reads(monkeypatch)

    async def propose(context, **kwargs):
        return {
            "proposal": {
                "proposal_kind": "clarification",
                "reason": "source_access",
                "clarification": {
                    "question": "Which spreadsheet should I read?",
                    "concept": "source access",
                    "unblocks": "Read the selected supplier bill.",
                },
            },
            "source": "deterministic",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *args: None)
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", propose)
    client = route_env["client"]
    path = "/api/assignments/from-objective"
    response = client.post(path, json=_request())
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "connected_read_planning_unavailable"
    assert "Selected connected read could not be planned" in detail["message"]
    assert "No records were read" in detail["message"]
    assert "AI Settings" in detail["message"]
    replay = client.post(path, json=_request())
    assert replay.status_code == 422, replay.text
    assert replay.json()["detail"] == detail
    assert not reads
    assert route_env["calls"]["send"] == 0


@pytest.mark.parametrize(
    ("routing", "expects_specific_guidance"),
    [
        (None, False),
        (
            {
                "error": {
                    "code": "no_suitable_configured_model",
                    "detail": "raw routing detail",
                    "message": "internal routing message",
                },
            },
            True,
        ),
        ({"error": {"code": "unknown_routing_code"}}, False),
    ],
)
def test_connected_read_model_failure_is_unavailable_before_reads(
        route_env, monkeypatch, routing, expects_specific_guidance):
    reads = _patch_reads(monkeypatch)

    async def propose(context, **kwargs):
        result = {
            "proposal": {
                "proposal_kind": "clarification",
                "reason": "source_access",
                "clarification": {
                    "question": "Which spreadsheet should I read?",
                    "concept": "source access",
                    "unblocks": "Read the selected supplier bill.",
                },
            },
            "source": "deterministic",
            "technical_fallback": True,
            "errors": ["provider unavailable"],
        }
        if routing is not None:
            result["routing"] = routing
        return result

    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *args: object())
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", propose)
    client = route_env["client"]
    path = "/api/assignments/from-objective"
    response = client.post(path, json=_request())
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "connected_read_planning_unavailable"
    if expects_specific_guidance:
        assert detail["message"] == (
            "Selected connected read could not be planned. "
            "No records were read. No configured model meets the "
            "requirements for selecting records. In AI Settings, enable "
            "a suitable model approved for this data, then retry.")
    else:
        assert detail["message"] == (
            "Selected connected read could not be planned. "
            "No records were read. Check model availability in AI "
            "Settings and retry.")
        assert "No configured model meets the requirements" not in detail["message"]
    assert "no_suitable_configured_model" not in response.text
    assert "raw routing detail" not in response.text
    assert "internal routing message" not in response.text
    assert "provider unavailable" not in response.text
    replay = client.post(path, json=_request())
    assert replay.status_code == 422, replay.text
    assert replay.json()["detail"] == detail
    assert not reads
    assert route_env["calls"]["send"] == 0


@pytest.mark.parametrize("change", [
    {"bill_id": "50"}, {"receive_ids": ["11", "12"]}, {"bill_id": ""},
    {"receive_ids": []}, {"receive_ids": "11"}, {"extra": "501"},
])
def test_invented_or_malformed_read_arguments_are_rejected(change):
    from api.assignment_routes import _employee_action_views
    from core.employee_proposal import validate_employee_proposal
    context = {"objective": OBJECTIVE, "action_views": _employee_action_views([ACTION])}
    args = copy.deepcopy(ARGS)
    args.update(change)
    assert not validate_employee_proposal(_proposal(args), context)["valid"]


@pytest.mark.parametrize("case", ["unnamed", "extra_field", "write", "mixed"])
def test_no_file_plans_accept_only_named_read_steps(case):
    from core.assignment_plan import new_assignment, new_step
    from core.assignment_planner import AssignmentPlanError, validate_proposed_plan

    def step(name, args, step_id):
        return new_step(step_id=step_id, title="Check records", operation_type="retrieve",
                        adapter="action.registry", effect="read_only",
                        inputs={"action": name, "arguments": args})

    write = "connected.books.create_bill"
    name = write if case == "write" else ACTION
    actions = ["retrieve"] if case == "unnamed" else ["retrieve", name]
    args = dict(ARGS, extra=True) if case == "extra_field" else ARGS
    steps = [step(name, args, "first")]
    if case == "mixed":
        steps.append(step(write, {}, "second"))
    assignment = new_assignment(
        objective=OBJECTIVE, employee_id="e", tenant_id="tenant", workspace_id="ws",
        authorized_actions=actions, steps=steps)
    with pytest.raises(AssignmentPlanError):
        validate_proposed_plan(assignment)


@pytest.mark.parametrize("case", ["wrong_id", "denied", "unapplied", "external",
                                  "inconsistent_total", "extra_source_field"])
def test_read_projection_omits_invalid_source_proof(case):
    from core.assignment_plan import assignment_projection, new_assignment, new_step

    source = {"kind": "bill", "resource_id": "501", "version": "v1"}
    review = {"value": "43.00", "unit": "CAD", "sources": [source]}
    receipt = {"resource_id": "501", "access": "granted", "fields": {
        "total": "43.00", "currency": "CAD", "sources": [copy.deepcopy(source)]}}
    step = new_step(step_id="s1", title="Review", adapter="action.registry",
                    operation_type="retrieve", effect="read_only")
    plan = new_assignment(objective=OBJECTIVE, steps=[step])
    item = plan["steps"][0]
    item.update(status="applied", result={"data": {
        "status": "success", "review_result": review, "read_receipt": receipt}})
    assert assignment_projection(plan)["steps"][0]["result_value"] == "43.00"
    if case == "wrong_id":
        receipt["resource_id"] = "502"
    elif case == "denied":
        receipt["access"] = "denied"
    elif case == "unapplied":
        item["status"] = "failed"
    elif case == "external":
        item["effect"] = "external"
    elif case == "inconsistent_total":
        receipt["fields"]["total"] = "44.00"
    else:
        source["content"] = "private detail"
    shown = assignment_projection(plan)["steps"][0]
    assert not shown.get("result_sources")
    assert not shown.get("result_value")


def test_connected_answer_clarifies_missing_receipt_then_reads_once(route_env, monkeypatch):
    from core.task_lifecycle import open_unresolved_questions

    reads = _patch_reads(monkeypatch)
    calls = _patch_pinned_proposals(
        monkeypatch,
        _proposal({key: value for key, value in ARGS.items() if key != "receive_ids"}),
        _proposal(ARGS),
    )
    client = route_env["client"]
    body = dict(_request(), objective=OBJECTIVE.replace(" and receipt 11", ""))
    start = client.post("/api/assignments/from-objective", json=body)
    assert start.status_code == 200, start.text
    run_id = start.json()["run_id"]
    state = route_env["lifecycle"].get_task(run_id)
    question, = open_unresolved_questions(state)
    assert question["kind"] == "business_decision"
    assert "receipt" in question["question"].lower(), question
    assert state["assignment"]["provenance"]["technical_fallback"] is True
    assert len(calls) == 1
    assert not reads
    assert route_env["calls"]["send"] == 0

    replay = client.post("/api/assignments/from-objective", json=body)
    assert replay.status_code == 200, replay.text
    assert replay.json()["run_id"] == run_id
    assert len(calls) == 1
    assert not reads
    assert route_env["calls"]["send"] == 0

    path = f"/api/assignments/{run_id}/gaps/{question['question_id']}/resolve"
    answer = {"resolution": "Use receipt 11"}
    response = client.post(path, json=answer)
    assert response.status_code == 200, response.text
    result = response.json()
    state = route_env["lifecycle"].get_task(run_id)
    assert len(calls) == 2, (state["assignment"]["status"],
                             state["task_revision"]["unresolved"], result.get("adaptive_rounds"))
    assert reads and len(reads) == 3, str(result.get("adaptive_rounds"))
    step, = result["assignment"]["steps"]
    assert step["result_value"] == "43.00"
    assert step["result_unit"] == "CAD"
    assert step["result_breakdown"] == {
        "item_subtotal": "35.00", "freight": "5.00",
        "tax_amount": "3.00", "tax_treatment": "added"}
    assert [s["resource_id"] for s in step["result_sources"]] == ["501", "601", "11"]
    assert not open_unresolved_questions(state)
    assert route_env["calls"]["send"] == 0

    replay_response = client.post(path, json=answer)
    assert replay_response.status_code == 200, replay_response.text
    assert reads and len(reads) == 3
    assert len(calls) == 2


@pytest.mark.parametrize("arguments", [
    {**{key: value for key, value in ARGS.items() if key != "receive_ids"},
     "bill_id": "999999"},
    {key: value for key, value in ARGS.items()
     if key not in ("bill_id", "receive_ids")},
    {**{key: value for key, value in ARGS.items() if key != "receive_ids"},
     "unexpected": "value"},
], ids=["missing-receipt-invented-bill", "two-missing-fields",
        "missing-receipt-extra-key"])
def test_connected_read_planning_unavailable_rejects_bad_arguments(
        route_env, monkeypatch, arguments):
    reads = _patch_reads(monkeypatch)
    calls = _patch_pinned_proposals(monkeypatch, _proposal(arguments))
    client = route_env["client"]
    body = dict(_request(), objective=OBJECTIVE.replace(" and receipt 11", ""))
    response = client.post("/api/assignments/from-objective", json=body)
    assert response.status_code == 422, response.text
    assert "connected_read_planning_unavailable" in response.text
    assert len(calls) == 1
    assert not reads
    assert route_env["calls"]["send"] == 0


def test_connected_answer_resumes_original_read_once(route_env, monkeypatch):
    from core.task_lifecycle import open_unresolved_questions

    reads = _patch_reads(monkeypatch)
    contexts = []

    async def propose(context, **kwargs):
        contexts.append(context)
        proposal = _proposal(ARGS) if len(contexts) > 1 else {
            "proposal_kind": "clarification",
            "reason": "The review requires the delivery details.",
            "clarification": {"question": "Which receipt ID applies?",
                              "concept": "receipt identifiers",
                              "unblocks": "Compare delivered quantities."}}
        return {"proposal": proposal, "source": "controlled_proposal",
                "technical_fallback": False, "errors": []}

    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *args: object())
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", propose)
    client = route_env["client"]
    body = dict(_request(), objective=OBJECTIVE.replace(" and receipt 11", ""))
    start = client.post("/api/assignments/from-objective", json=body)
    assert start.status_code == 200, start.text
    run_id = start.json()["run_id"]
    state = route_env["lifecycle"].get_task(run_id)
    question, = open_unresolved_questions(state)
    assert not reads
    path = f"/api/assignments/{run_id}/gaps/{question['question_id']}/resolve"
    answer = {"resolution": "Use receipt 11"}
    response = client.post(path, json=answer)
    assert response.status_code == 200, response.text
    result = response.json()
    state = route_env["lifecycle"].get_task(run_id)
    assert len(contexts) == 2, (state["assignment"]["status"],
                                state["task_revision"]["unresolved"], result.get("adaptive_rounds"))
    assert reads and len(reads) == 3, str(result.get("adaptive_rounds"))
    step, = result["assignment"]["steps"]
    assert step["result_value"] == "43.00"
    assert step["result_unit"] == "CAD"
    assert step["result_breakdown"] == {
        "item_subtotal": "35.00", "freight": "5.00",
        "tax_amount": "3.00", "tax_treatment": "added"}
    assert [s["resource_id"] for s in step["result_sources"]] == ["501", "601", "11"]
    assert not open_unresolved_questions(state)
    assert result["assignment"]["status"] == "completed"
    assert state["assignment"]["outcome_summary"]["delivery"]["calculation_verified"] is True
    from core.task_outcome_contract import build_assignment_outcome
    for case in ("plain", "tampered", "wrong_tax", "artifact", "unauthorized", "extra_step"):
        plan = copy.deepcopy(state["assignment"])
        payload = plan["steps"][0]["result"]["data"]
        if case == "plain":
            del payload["review_result"]
        elif case == "tampered":
            payload["review_result"]["value"] = "999.99"
        elif case == "wrong_tax":
            payload["read_receipt"]["fields"]["tax_amount"] = "3.01"
        elif case == "artifact":
            plan["provenance"]["requested_output"] = "pdf"
        elif case == "unauthorized":
            plan["authorized_actions"].remove(ACTION)
        else:
            plan["steps"].append(copy.deepcopy(plan["steps"][0]))
        outcome = build_assignment_outcome(plan, state)
        assert outcome["verdict"] is not True, case
        assert not outcome["outcome"]["delivery"].get("calculation_verified"), case
    again = client.post(path, json=answer)
    assert again.status_code == 200
    assert len(contexts) == 2 and len(reads) == 3
    assert route_env["calls"]["send"] == 0


@pytest.mark.parametrize("resolution, qid, valid", [
    ("Use receipt 11", "q", True), ("Use receipt 111", "q", False),
    ("Use receipt 11", "other", False), ("Unknown", "q", False),
])
def test_answer_grounding_requires_exact_settled_value(resolution, qid, valid):
    from api.assignment_routes import _employee_action_views
    from core.employee_proposal import validate_employee_proposal
    context = {"objective": OBJECTIVE.replace(" and receipt 11", ""),
               "action_views": _employee_action_views([ACTION]),
               "connected_read_answer": {"question_id": "q"},
               "resolved_obligations": [{"question_id": qid, "question": "Is it 11?",
                                         "resolution": "Unclear [by 11]",
                                         "resolution_value": resolution}]}
    assert validate_employee_proposal(_proposal(ARGS), context)["valid"] is valid
    del context["connected_read_answer"]
    assert not validate_employee_proposal(_proposal(ARGS), context)["valid"]


def test_tax_included_in_review_total_and_bounded_fields():
    from core.assignment_plan import _review_breakdown
    fields = dict(item_subtotal="35.00", freight="5.00", tax_amount="3.00",
                  tax_treatment="included", tax_included=True, is_inclusive_tax=True,
                  vendor_id="private")
    assert _review_breakdown(fields, "40.00") == {
        "item_subtotal": "35.00", "freight": "5.00",
        "tax_amount": "3.00", "tax_treatment": "included"}
    assert _review_breakdown(fields, "43.00") is None
    exact = _review_breakdown(dict(fields, item_subtotal="35.000000"), "40.00")
    assert exact and exact["item_subtotal"] == "35.00"
    for invalid in (dict(tax_included=False), dict(tax_amount="41.00"),
                    dict(tax_amount="NaN"), dict(freight="5.001"),
                    dict(item_subtotal="-35.00"), dict(tax_treatment="unknown")):
        assert _review_breakdown({**fields, **invalid}, "40.00") is None


@pytest.mark.parametrize(
    "bill_total, bill_values, order_values, receipt_values, correction, message, review_code", [
    (44, {}, {}, {}, {}, "bill total does not reconcile", "bill_total_mismatch"),
    (43, {}, {"total": 44}, {}, {"total": 43},
     "order total conflicts with bill", "order_total_mismatch"),
    (43, {}, {"line_items": [
        {"item_id": "item-1", "unit": "pcs", "quantity": 10, "rate": 3.5,
         "quantity_received": 9},
    ]}, {}, {"line_items": [
        {"item_id": "item-1", "unit": "pcs", "quantity": 10, "rate": 3.5,
         "quantity_received": 10},
    ]}, "order received quantity does not match order quantity",
     "order_received_quantity_mismatch"),
    (43, {}, {"shipping_charge": 6}, {}, {"shipping_charge": 5},
     "order shipping_charge conflicts with bill", "order_shipping_charge_mismatch"),
    (43, {}, {"tax_total": 4}, {}, {"tax_total": 3},
     "order tax_total conflicts with bill", "order_tax_total_mismatch"),
    (43, {}, {"is_inclusive_tax": True}, {}, {"is_inclusive_tax": False},
     "order is_inclusive_tax conflicts with bill", "order_is_inclusive_tax_mismatch"),
    (43, {}, {}, {"bills": [{"bill_id": "999"}]}, {"bills": [{"bill_id": "501"}]},
     "receipt bill link requires review", "receipt_bill_link_mismatch"),
    (43, {}, {}, {"bills": [{"bill_id": "501", "total": 43, "currency_code": "USD"}]},
     {"bills": [{"bill_id": "501", "total": 43, "currency_code": "CAD"}]},
     "receipt bill link requires review", "receipt_bill_link_mismatch"),
    (43, {}, {}, {"bills": [{"bill_id": "501", "total": 43, "vendor_id": "vendor-2"}]},
     {"bills": [{"bill_id": "501", "total": 43, "vendor_id": "vendor-1"}]},
     "receipt bill link requires review", "receipt_bill_link_mismatch"),
    (43, {}, {}, {"is_void": True}, {"is_void": False},
     "void supplier receipt or linked bill", "receipt_void"),
    (43, {}, {}, {"total_quantity_received": 9}, {"total_quantity_received": 10},
     "receipt quantity total requires review", "receipt_quantity_total_mismatch"),
    (43, {}, {}, {"bills": [{"bill_id": "501", "total": "43.01", "balance": 2}]},
     {"bills": [{"bill_id": "501", "total": "43.00", "balance": 2}]},
     "receipt linked bill total requires review", "receipt_bill_total_mismatch"),
    (43, {"taxes": [{"tax_name": "Tax", "tax_amount": 3.01}]}, {}, {},
     {"taxes": [{"tax_name": "Tax", "tax_amount": 3}]},
     "The tax amounts on the bill do not add up to its stated tax total.",
     "bill_tax_breakdown_mismatch"),
    (43, {}, {},
     {"line_items": [
         {"item_id": "item-1", "unit": "pcs", "quantity": 5, "line_item_id": 77},
         {"item_id": "item-1", "unit": "pcs", "quantity": 5, "line_item_id": 77},
     ]},
     {"line_items": [
         {"item_id": "item-1", "unit": "pcs", "quantity": 10, "line_item_id": 77},
     ]},
     "duplicate receipt line identifier, check original receiving records",
     "receipt_line_identity"),
    (43, {}, {},
     {"line_items": [
         {"item_id": "item-1", "unit": "pcs", "quantity": 10,
          "bill_line_items": [{"bill_item_id": "999", "quantity": 10}]},
     ]},
     {"line_items": [
         {"item_id": "item-1", "unit": "pcs", "quantity": 10},
     ]},
     "receipt bill line link requires review", "receipt_bill_line_link"),
    (43, {"line_items": [
        {key: value for key, value in line.items() if key != "item_id"}
        if index == 0 else line
        for index, line in enumerate(copy.deepcopy(_bill()["line_items"]))
    ]}, {}, {},
     {"line_items": copy.deepcopy(_bill()["line_items"])},
     "Bill line 1 has no usable item link. Ask your mentor whether this is a "
     "separate charge such as freight, or whether the merchandise needs an "
     "item link.",
     "bill_item_unlinked"),
])
def test_corrected_bill_rechecks_original_records(
        route_env, monkeypatch, bill_total, bill_values, order_values, receipt_values,
        correction, message, review_code):
    bill = _bill(total=bill_total)
    bill.update(bill_values)
    order = _order()
    order.update(order_values)
    receipt = _receipt()
    receipt.update(receipt_values)
    reads = _patch_reads(monkeypatch, bill=bill, order=order, receipts={"11": receipt})

    async def propose(context, **kwargs):
        return {"proposal": _proposal(ARGS), "source": "controlled_proposal",
                "technical_fallback": False, "errors": []}

    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *args: object())
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", propose)
    client = route_env["client"]
    start = client.post("/api/assignments/from-objective", json=_request())
    assert start.status_code == 200, start.text
    run_id = start.json()["run_id"]
    plan = start.json()["assignment"]["assignment"]
    step, = plan["steps"]
    assert plan["status"] == "failed"
    assert step["status"] == "failed"
    assert not step.get("result_value")
    assert len(reads) == 3
    path = f"/api/assignments/{run_id}/retry/{step['step_id']}"
    correction_note = "  Corrected records in source system after review.  "
    body = {"reason": "Corrected records in source system",
            "expected_operation_id": step["operation_id"],
            "correction_note": correction_note}
    assert message in step["failure"]["message"]
    stale = client.post(path, json=dict(body, expected_operation_id="wrong"))
    assert stale.status_code == 409
    assert len(reads) == 3
    stale_state = route_env["lifecycle"].get_task(run_id)
    assert all("correction_note" not in op for op in stale_state["operations"])
    if bill_values:
        bill.update(correction)
    elif receipt_values:
        receipt.update(correction)
    elif order_values:
        order.update(correction)
    else:
        bill["total"] = 43
    retry = client.post(path, json=body)
    assert retry.status_code == 200, retry.text
    result = retry.json()["assignment"]
    updated, = result["steps"]
    assert result["status"] == "completed"
    assert updated["result_value"] == "43.00"
    assert updated["attempts"] == step["attempts"] + 1
    assert updated["operation_id"] != step["operation_id"]
    assert client.post(path, json=body).status_code == 409
    state = route_env["lifecycle"].get_task(run_id)
    assert state["assignment"]["status"] == "completed"
    history = {op["operation_id"]: op["status"] for op in state["operations"]}
    assert history[step["operation_id"]] == "failed", history
    assert history[updated["operation_id"]] == "applied", history
    stored = {op["operation_id"]: op for op in state["operations"]}
    assert stored[step["operation_id"]]["receipt"]["review_code"] == review_code
    assert "review_code" not in stored[updated["operation_id"]]["receipt"]
    assert reads[:3] == reads[3:] and len(reads) == 6
    assert route_env["calls"]["send"] == 0
    latest = client.get(f"/api/assignments/{run_id}")
    assert latest.status_code == 200
    shown = [(op["operation_id"], op["status"]) for op in latest.json()["operations"]
             if op["step_id"] == step["step_id"] and op["type"] == "retrieve"]
    assert shown == [(step["operation_id"], "failed"), (updated["operation_id"], "applied")]
    public = [op for op in latest.json()["operations"]
              if op["step_id"] == step["step_id"] and op["type"] == "retrieve"]
    assert public[0]["review_code"] == review_code
    assert "review_code" not in public[1]
    shown_note = public[0]["correction_note"]
    assert shown_note == {
        "text": correction_note.strip(),
        "reviewer_id": "lead-1",
        "at": stored[step["operation_id"]]["correction_note"]["at"],
    }
    assert shown_note["at"]
    assert "correction_note" not in stored[step["operation_id"]]["receipt"]
    assert "correction_note" not in stored[updated["operation_id"]]
    assert "correction_note" not in stored[updated["operation_id"]]["receipt"]
    assert "correction_note" not in public[1]


@pytest.mark.parametrize("legacy_state", ["current", "stale-linked", "stale-detached"])
def test_unlinked_review_arithmetic_survives_retry_in_public_history(
        route_env, monkeypatch, legacy_state):
    from core import assignment_invoice
    from core import zoho_supplier_review

    bill, order = _unlinked_note_sources("valid_plain")
    reads = _patch_reads(monkeypatch, bill=bill, order=order,
                         receipts={"11": _receipt()})
    expected_sources = [
        {"kind": "bill", "resource_id": "501", "version": "bill-v1"},
        {"kind": "purchase_order", "resource_id": "601",
         "version": "order-v1"},
        {"kind": "purchase_receive", "resource_id": "11",
         "version": "receipt-v1-11"},
    ]
    monkeypatch.setattr(zoho_supplier_review, "normalize_supplier_evidence",
                        lambda *args, **kwargs: {})
    reconcile_calls = []

    async def reconcile(*args, **kwargs):
        reconcile_calls.append(1)
        if len(reconcile_calls) == 1:
            raise ValueError("missing or malformed bill line 2 item_id")
        return {"status": "applied", "summary": "Reconciled",
                "data": {"total": "125.00", "currency": "USD"}}

    monkeypatch.setattr(assignment_invoice, "_invoice_reconcile", reconcile)

    async def propose(context, **kwargs):
        return {"proposal": _proposal(ARGS), "source": "controlled_proposal",
                "technical_fallback": False, "errors": []}

    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *args: object())
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", propose)
    client = route_env["client"]
    start = client.post("/api/assignments/from-objective", json=_request())
    assert start.status_code == 200, start.text
    run_id = start.json()["run_id"]

    if legacy_state != "current":
        lifecycle = route_env["lifecycle"]
        stale = copy.deepcopy(lifecycle.get_assignment(run_id))
        stale["status"] = "running"
        if legacy_state == "stale-detached":
            stale["steps"][0]["operation_id"] = None
        lifecycle.put_assignment(run_id, stale, rationale="Legacy failed read fixture")
        detail = client.get(f"/api/assignments/{run_id}")
        assert detail.status_code == 200, detail.text
        projected = detail.json()["assignment"]
        assert projected["status"] == "failed"
        assert projected["steps"][0]["operation_id"] == start.json()["assignment"]["assignment"]["steps"][0]["operation_id"]
        persisted = lifecycle.get_assignment(run_id)
        assert persisted["status"] == "running"
        if legacy_state == "stale-detached":
            assert persisted["steps"][0]["operation_id"] is None

    detail = client.get(f"/api/assignments/{run_id}")
    assert detail.status_code == 200, detail.text
    projected_status = detail.json()["assignment"]["status"]
    assert projected_status == "failed"
    lifecycle = route_env["lifecycle"]
    before_list = copy.deepcopy(lifecycle.get_task(run_id))
    listed = client.get("/api/assignments?include_terminal=true")
    assert listed.status_code == 200, listed.text
    listed_item, = [
        item for item in listed.json() if item["run_id"] == run_id]
    assert listed_item["assignment"]["state"] == projected_status
    after_list = lifecycle.get_task(run_id)
    assert after_list["task_version"] == before_list["task_version"]
    assert after_list["assignment"] == before_list["assignment"]
    assert after_list["operations"] == before_list["operations"]

    step, = start.json()["assignment"]["assignment"]["steps"]
    assert step["status"] == "failed"
    assert step["failure"]["message"].endswith(
        f"{UNLINKED_LINE_TWO_MESSAGE} {VALID_UNLINKED_NOTE}")
    state = route_env["lifecycle"].get_task(run_id)
    stored = {op["operation_id"]: op for op in state["operations"]}
    assert stored[step["operation_id"]]["receipt"]["review_arithmetic"] == (
        VALID_UNLINKED_NOTE)
    assert stored[step["operation_id"]]["receipt"]["review_sources"] == (
        expected_sources)

    retry = client.post(
        f"/api/assignments/{run_id}/retry/{step['step_id']}",
        json={"reason": "Corrected item link after review",
              "expected_operation_id": step["operation_id"],
              "correction_note": "Corrected item link in source system."})
    assert retry.status_code == 200, retry.text
    result = retry.json()["assignment"]
    updated, = result["steps"]
    assert result["status"] == "completed"
    assert updated["operation_id"] != step["operation_id"]

    state = route_env["lifecycle"].get_task(run_id)
    stored = {op["operation_id"]: op for op in state["operations"]}
    failed_op = stored[step["operation_id"]]
    applied_op = stored[updated["operation_id"]]
    assert failed_op["status"] == "failed"
    assert applied_op["status"] == "applied"
    assert failed_op["receipt"]["review_code"] == "bill_item_unlinked"
    assert failed_op["receipt"]["review_arithmetic"] == VALID_UNLINKED_NOTE
    assert failed_op["receipt"]["review_sources"] == expected_sources
    assert "review_arithmetic" not in applied_op["receipt"]
    assert "review_sources" not in applied_op["receipt"]

    latest = client.get(f"/api/assignments/{run_id}")
    assert latest.status_code == 200
    public = [op for op in latest.json()["operations"]
              if op["step_id"] == step["step_id"] and op["type"] == "retrieve"]
    assert [op["operation_id"] for op in public] == [
        step["operation_id"], updated["operation_id"]]
    assert public[0]["review_code"] == "bill_item_unlinked"
    assert public[0]["review_arithmetic"] == VALID_UNLINKED_NOTE
    assert public[0]["review_sources"] == expected_sources
    assert "review_arithmetic" not in public[1]
    assert "review_sources" not in public[1]

    from core import assignment_executor
    malformed_sources = []
    extra_key = [dict(source) for source in expected_sources]
    extra_key[0]["provider"] = "not allowed"
    malformed_sources.append(extra_key)
    bad_type = [dict(source) for source in expected_sources]
    bad_type[2]["resource_id"] = 11
    malformed_sources.append(bad_type)
    malformed_sources.append([dict(source) for source in expected_sources[:2]])
    duplicate_receipt = [dict(source) for source in expected_sources]
    duplicate_receipt.append({
        "kind": "purchase_receive", "resource_id": "11",
        "version": "receipt-v1-11"})
    malformed_sources.append(duplicate_receipt)
    control_char = [dict(source) for source in expected_sources]
    control_char[1]["version"] = "order-v1\n"
    malformed_sources.append(control_char)
    malformed_sources.append("not-a-list")
    assert assignment_executor._valid_review_sources(expected_sources) == (
        expected_sources)
    for candidate in malformed_sources:
        assert assignment_executor._valid_review_sources(candidate) is None
        assert assignment_executor._review_fields(
            VALID_UNLINKED_NOTE, candidate) == {
                "review_arithmetic": VALID_UNLINKED_NOTE}
        assert assignment_executor._review_fields(candidate, expected_sources) == {}
    assert len(reads) == 6
    assert route_env["calls"]["send"] == 0


@pytest.mark.parametrize("legacy_state", ["current", "stale-linked", "stale-detached"])
def test_failed_read_disposition_is_local_idempotent_and_sanitized(
        route_env, monkeypatch, legacy_state):
    from core import assignment_invoice
    from core import zoho_supplier_review

    bill, order = _unlinked_note_sources("valid_plain")
    reads = _patch_reads(monkeypatch, bill=bill, order=order,
                         receipts={"11": _receipt()})
    monkeypatch.setattr(zoho_supplier_review, "normalize_supplier_evidence",
                        lambda *args, **kwargs: {})

    async def reconcile(*args, **kwargs):
        raise ValueError("missing or malformed bill line 2 item_id")

    monkeypatch.setattr(assignment_invoice, "_invoice_reconcile", reconcile)

    async def propose(context, **kwargs):
        return {"proposal": _proposal(ARGS), "source": "controlled_proposal",
                "technical_fallback": False, "errors": []}

    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *args: object())
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", propose)
    client = route_env["client"]
    start = client.post("/api/assignments/from-objective", json=_request())
    assert start.status_code == 200, start.text
    run_id = start.json()["run_id"]

    if legacy_state != "current":
        lifecycle = route_env["lifecycle"]
        stale = copy.deepcopy(lifecycle.get_assignment(run_id))
        stale["status"] = "running"
        if legacy_state == "stale-detached":
            stale["steps"][0]["operation_id"] = None
        lifecycle.put_assignment(run_id, stale, rationale="Legacy failed read fixture")
        detail = client.get(f"/api/assignments/{run_id}")
        assert detail.status_code == 200, detail.text
        projected = detail.json()["assignment"]
        assert projected["status"] == "failed"
        assert projected["steps"][0]["operation_id"] == start.json()["assignment"]["assignment"]["steps"][0]["operation_id"]
        persisted = lifecycle.get_assignment(run_id)
        assert persisted["status"] == "running"
        if legacy_state == "stale-detached":
            assert persisted["steps"][0]["operation_id"] is None
    step, = start.json()["assignment"]["assignment"]["steps"]
    assert step["status"] == "failed"
    state = route_env["lifecycle"].get_task(run_id)
    failed_op = next(op for op in state["operations"]
                     if op["operation_id"] == step["operation_id"])
    original_failure = copy.deepcopy(step["failure"])
    original_receipt = copy.deepcopy(failed_op["receipt"])
    assert original_receipt["review_code"] == "bill_item_unlinked"
    assert original_receipt["review_arithmetic"] == VALID_UNLINKED_NOTE
    read_count = len(reads)
    assert read_count == 3
    path = f"/api/assignments/{run_id}/disposition/{step['step_id']}"
    note = "  Reviewed the original failure; leave the read as recorded.  "
    body = {
        "expected_operation_id": step["operation_id"],
        "disposition": "accept_failure",
        "note": note,
    }

    for invalid in (
        dict(body, note="   "),
        dict(body, note="x" * 301),
        dict(body, disposition="  "),
        dict(body, expected_operation_id="stale-operation"),
        dict(body, expected_operation_id=None),
    ):
        rejected = client.post(path, json=invalid)
        assert rejected.status_code == 409, rejected.text
    assert len(reads) == read_count
    unchanged = route_env["lifecycle"].get_task(run_id)
    assert unchanged["task_version"] == state["task_version"]
    assert all("disposition" not in op for op in unchanged["operations"])

    first = client.post(path, json=body)
    assert first.status_code == 200, first.text
    recorded = first.json()["disposition"]
    assert recorded["decision"] == "accept_failure"
    assert recorded["note"] == note.strip()
    assert recorded["reviewer_id"] == "lead-1"
    assert recorded["operation_id"] == step["operation_id"]
    assert recorded["at"]
    assert first.json()["status"] == "recorded"
    assert first.json()["replayed"] is False
    after_first = route_env["lifecycle"].get_task(run_id)

    again = client.post(path, json=body)
    assert again.status_code == 200, again.text
    assert again.json()["replayed"] is True
    assert again.json()["disposition"] == recorded
    after_repeat = route_env["lifecycle"].get_task(run_id)
    assert after_repeat["task_version"] == after_first["task_version"]

    for conflict in (
        dict(body, note="A different reviewer note."),
        dict(body, disposition="request_source_fix"),
    ):
        rejected = client.post(path, json=conflict)
        assert rejected.status_code == 409, rejected.text
    assert len(reads) == read_count

    state = route_env["lifecycle"].get_task(run_id)
    assert state["assignment"]["status"] == "failed"
    updated_step, = state["assignment"]["steps"]
    assert updated_step["status"] == "failed"
    assert updated_step["operation_id"] == step["operation_id"]
    assert updated_step["attempts"] == step["attempts"]
    assert updated_step["failure"] == original_failure
    stored_op = next(op for op in state["operations"]
                     if op["operation_id"] == step["operation_id"])
    assert stored_op["status"] == "failed"
    assert stored_op["receipt"] == original_receipt
    assert stored_op["disposition"] == recorded

    latest = client.get(f"/api/assignments/{run_id}")
    assert latest.status_code == 200, latest.text
    public = [op for op in latest.json()["operations"]
              if op["step_id"] == step["step_id"] and op["type"] == "retrieve"]
    assert len(public) == 1
    assert public[0]["operation_id"] == step["operation_id"]
    assert public[0]["disposition"] == recorded
    assert public[0]["review_code"] == "bill_item_unlinked"
    assert public[0]["review_arithmetic"] == VALID_UNLINKED_NOTE
    assert route_env["calls"]["send"] == 0

    cancelled = client.post(
        f"/api/assignments/{run_id}/cancel", json={"reason": "stop"})
    assert cancelled.status_code == 200, cancelled.text
    after_cancel = client.post(path, json=body)
    assert after_cancel.status_code == 409, after_cancel.text
    assert "cancelled" in after_cancel.text.lower()
    assert len(reads) == read_count
    assert route_env["calls"]["send"] == 0


def test_failed_read_disposition_rejects_lower_role_actor(
        route_env, monkeypatch):
    from types import SimpleNamespace
    from core import assignment_invoice, audit_access
    from core import zoho_supplier_review
    from core.models import UserRole

    bill, order = _unlinked_note_sources("valid_plain")
    reads = _patch_reads(monkeypatch, bill=bill, order=order,
                         receipts={"11": _receipt()})
    monkeypatch.setattr(zoho_supplier_review, "normalize_supplier_evidence",
                        lambda *args, **kwargs: {})

    async def reconcile(*args, **kwargs):
        raise ValueError("missing or malformed bill line 2 item_id")

    monkeypatch.setattr(assignment_invoice, "_invoice_reconcile", reconcile)

    async def propose(context, **kwargs):
        return {"proposal": _proposal(ARGS), "source": "controlled_proposal",
                "technical_fallback": False, "errors": []}

    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *args: object())
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", propose)
    client = route_env["client"]
    start = client.post("/api/assignments/from-objective", json=_request())
    assert start.status_code == 200, start.text
    run_id = start.json()["run_id"]
    step, = start.json()["assignment"]["assignment"]["steps"]
    state = route_env["lifecycle"].get_task(run_id)
    read_count = len(reads)
    actor_calls = []
    lower_role = getattr(UserRole, "EMPLOYEE", "employee")
    lower_role = getattr(lower_role, "value", lower_role)

    def lower_role_actor(db, current_user):
        actor_calls.append((db, current_user))
        return SimpleNamespace(id="employee-1", role=lower_role,
                               workspace_id="ws-1", tenant_id="tenant-1")

    monkeypatch.setattr(audit_access, "authoritative_actor",
                        lower_role_actor)
    denied = client.post(
        f"/api/assignments/{run_id}/disposition/{step['step_id']}",
        json={
            "expected_operation_id": step["operation_id"],
            "disposition": "accept_failure",
            "note": "A lower role must not record this disposition.",
        })
    assert denied.status_code == 403, denied.text
    assert len(actor_calls) == 1
    db, current_user = actor_calls[0]
    assert db is not None
    assert current_user.id == "lead-1"
    unchanged = route_env["lifecycle"].get_task(run_id)
    assert unchanged["task_version"] == state["task_version"]
    assert all("disposition" not in op for op in unchanged["operations"])
    assert len(reads) == read_count
    assert route_env["calls"]["send"] == 0


def test_failed_rechecks_stop_before_exhaustion(
        route_env, monkeypatch):
    bill = _bill(total=44)
    order = _order()
    receipt = _receipt()
    reads = _patch_reads(
        monkeypatch, bill=bill, order=order, receipts={"11": receipt})

    async def propose(context, **kwargs):
        return {"proposal": _proposal(ARGS), "source": "controlled_proposal",
                "technical_fallback": False, "errors": []}

    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *args: object())
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", propose)
    client = route_env["client"]
    start = client.post("/api/assignments/from-objective", json=_request())
    assert start.status_code == 200, start.text
    run_id = start.json()["run_id"]
    plan = start.json()["assignment"]["assignment"]
    step, = plan["steps"]
    step_id = step["step_id"]
    assert plan["status"] == "failed"
    assert step["status"] == "failed"
    assert step["attempts"] == 0
    assert len(reads) == 3

    def get_step():
        response = client.get(f"/api/assignments/{run_id}")
        assert response.status_code == 200, response.text
        status = response.json().get("assignment") or response.json()
        if "steps" not in status:
            status = status["assignment"]
        return next(item for item in status["steps"]
                    if item["step_id"] == step_id)

    assert get_step()["rechecks_remaining"] == 2

    path = f"/api/assignments/{run_id}/retry/{step_id}"
    first_note = "First recheck still sees the bad total."
    first = client.post(path, json={
        "reason": "Recheck the uncorrected bill",
        "expected_operation_id": step["operation_id"],
        "correction_note": first_note,
    })
    assert first.status_code == 200, first.text
    first_step, = first.json()["assignment"]["steps"]
    assert first_step["status"] == "failed"
    assert first_step["attempts"] == 1
    assert first_step["operation_id"] != step["operation_id"]
    assert get_step()["rechecks_remaining"] == 1

    second_note = "Second recheck still sees the bad total."
    second = client.post(path, json={
        "reason": "Recheck the uncorrected bill again",
        "expected_operation_id": first_step["operation_id"],
        "correction_note": second_note,
    })
    assert second.status_code == 200, second.text
    second_step, = second.json()["assignment"]["steps"]
    assert second_step["status"] == "failed"
    assert second_step["attempts"] == 2
    assert second_step["operation_id"] != first_step["operation_id"]
    assert get_step()["rechecks_remaining"] == 0

    latest_operation_id = second_step["operation_id"]
    third_note = "This note must never be recorded."
    denied = client.post(path, json={
        "reason": "Recheck after the budget is exhausted",
        "correction_note": third_note,
        "expected_operation_id": latest_operation_id,
    })
    assert denied.status_code == 409
    assert "exhausted" in denied.text

    denied_missing_reference = client.post(path, json={})
    assert denied_missing_reference.status_code == 409
    assert "exhausted" in denied_missing_reference.text

    unchanged = get_step()
    assert unchanged["operation_id"] == latest_operation_id
    assert unchanged["attempts"] == 2
    assert unchanged["rechecks_remaining"] == 0

    state = route_env["lifecycle"].get_task(run_id)
    note_texts = [
        op["correction_note"]["text"] for op in state["operations"]
        if op.get("correction_note")]
    assert note_texts == [first_note, second_note]
    assert note_texts[0] != note_texts[1]
    assert third_note not in note_texts

    latest = client.get(f"/api/assignments/{run_id}")
    assert latest.status_code == 200
    public = [op for op in latest.json()["operations"]
              if op["step_id"] == step_id and op["type"] == "retrieve"]
    assert public[-1]["operation_id"] == latest_operation_id
    assert all((op.get("correction_note") or {}).get("text") != third_note
               for op in public)

    assert bill["total"] == 44
    assert len(reads) == 9
    assert reads[:3] == reads[3:6] == reads[6:]
    assert route_env["calls"]["send"] == 0


def _shift_read_clock(route_env, monkeypatch, seconds):
    from datetime import datetime as real_datetime, timedelta
    from core import assignment_executor

    executor = route_env["executor"]
    original_clock = executor.clock
    offset = [float(seconds)]
    monkeypatch.setattr(
        executor, "clock", lambda: original_clock() + offset[0])

    from api import assignment_routes
    real_factory = assignment_routes._executor

    def shifted_factory(run):
        fresh = real_factory(run)
        fresh.clock = executor.clock
        return fresh

    monkeypatch.setattr(
        assignment_routes, "_executor", shifted_factory)

    class ShiftedDateTime(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return real_datetime.now(tz) + timedelta(seconds=offset[0])

    monkeypatch.setattr(
        assignment_executor, "datetime", ShiftedDateTime)
    return offset


def _failed_unlinked_read(route_env, monkeypatch):
    from core import assignment_invoice
    from core import zoho_supplier_review

    bill, order = _unlinked_note_sources("valid_plain")
    reads = _patch_reads(monkeypatch, bill=bill, order=order,
                         receipts={"11": _receipt()})
    monkeypatch.setattr(zoho_supplier_review, "normalize_supplier_evidence",
                        lambda *args, **kwargs: {})

    reconcile_calls = []

    async def reconcile(*args, **kwargs):
        reconcile_calls.append(1)
        if len(reconcile_calls) == 1:
            raise ValueError("missing or malformed bill line 2 item_id")
        return {"status": "applied", "summary": "Reconciled",
                "data": {"total": "125.00", "currency": "USD"}}

    monkeypatch.setattr(assignment_invoice, "_invoice_reconcile", reconcile)

    async def propose(context, **kwargs):
        return {"proposal": _proposal(ARGS), "source": "controlled_proposal",
                "technical_fallback": False, "errors": []}

    monkeypatch.setattr("api.assignment_routes._employee_llm",
                        lambda *args: object())
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", propose)
    client = route_env["client"]
    start = client.post("/api/assignments/from-objective", json=_request())
    assert start.status_code == 200, start.text
    run_id = start.json()["run_id"]
    step, = start.json()["assignment"]["assignment"]["steps"]
    assert step["status"] == "failed"
    state = route_env["lifecycle"].get_task(run_id)
    failed_op = next(op for op in state["operations"]
                     if op["operation_id"] == step["operation_id"])
    assert failed_op["status"] == "failed"
    assert failed_op["receipt"]["review_code"] == "bill_item_unlinked"
    return client, run_id, step, failed_op, reads


def test_delayed_recheck_credits_only_proven_idle_gap(
        route_env, monkeypatch):
    client, run_id, step, failed_op, reads = _failed_unlinked_read(
        route_env, monkeypatch)
    offset = _shift_read_clock(route_env, monkeypatch, 0)
    original_receipt = copy.deepcopy(failed_op["receipt"])
    offset[0] = 62 * 3600.0

    retry = client.post(
        f"/api/assignments/{run_id}/retry/{step['step_id']}",
        json={"reason": "Corrected item link after delayed review",
              "expected_operation_id": step["operation_id"],
              "correction_note": "Delayed correction after 62 hours."})
    assert retry.status_code == 200, retry.text
    assignment = retry.json()["assignment"]
    assert assignment["status"] == "completed"
    updated, = assignment["steps"]
    assert updated["attempts"] == step["attempts"] + 1
    assert updated["operation_id"] != step["operation_id"]
    assert len(reads) == 6

    state = route_env["lifecycle"].get_task(run_id)
    stored = {op["operation_id"]: op for op in state["operations"]}
    retained = stored[step["operation_id"]]
    assert retained["status"] == "failed"
    assert retained["receipt"] == original_receipt
    assert retained["receipt"]["review_code"] == "bill_item_unlinked"
    assert retained["correction_note"]["text"] == (
        "Delayed correction after 62 hours.")
    budget = state["assignment"]["budget"]
    assert budget["paused_seconds"] >= 62 * 3600.0
    assert budget["max_wall_seconds"] == 900
    executor = route_env["executor"]
    assert executor._effective_wall_elapsed(budget) <= 900
    interval = budget["idle_intervals"][
        f"failed-read-idle:{step['operation_id']}"]
    assert interval["started_at"] == original_receipt["at"]
    assert interval["ended_at"]
    assert executor._effective_wall_elapsed(assignment["budget"]) < 900


def test_delayed_recheck_preserves_receipt_in_public_history(
        route_env, monkeypatch):
    client, run_id, step, failed_op, reads = _failed_unlinked_read(
        route_env, monkeypatch)
    offset = _shift_read_clock(route_env, monkeypatch, 0)
    offset[0] = 62 * 3600.0
    retry = client.post(
        f"/api/assignments/{run_id}/retry/{step['step_id']}",
        json={"reason": "Corrected item link after delayed review",
              "expected_operation_id": step["operation_id"]})
    assert retry.status_code == 200, retry.text
    updated, = retry.json()["assignment"]["steps"]
    latest = client.get(f"/api/assignments/{run_id}")
    assert latest.status_code == 200
    public = [op for op in latest.json()["operations"]
              if op["step_id"] == step["step_id"]
              and op["type"] == "retrieve"]
    assert [op["operation_id"] for op in public] == [
        step["operation_id"], updated["operation_id"]]
    assert public[0]["status"] == "failed"
    assert public[0]["review_code"] == "bill_item_unlinked"
    assert public[0]["review_arithmetic"] == VALID_UNLINKED_NOTE
    assert "review_arithmetic" not in public[1]
    stored = route_env["lifecycle"].get_task(run_id)
    failed = next(op for op in stored["operations"]
                  if op["operation_id"] == step["operation_id"])
    assert failed["receipt"] == failed_op["receipt"]
    assert len(reads) == 6
    assert route_env["calls"]["send"] == 0


def test_genuinely_exhausted_delayed_recheck_rejects_without_mutation(
        route_env, monkeypatch):
    client, run_id, step, failed_op, reads = _failed_unlinked_read(
        route_env, monkeypatch)
    disposition = client.post(
        f"/api/assignments/{run_id}/disposition/{step['step_id']}",
        json={"expected_operation_id": step["operation_id"],
              "disposition": "request_source_fix",
              "note": "Keep the failed review while the budget is checked."})
    assert disposition.status_code == 200, disposition.text
    lifecycle = route_env["lifecycle"]
    before = lifecycle.get_task(run_id)
    plan = copy.deepcopy(before["assignment"])
    from datetime import datetime, timedelta
    terminal = datetime.fromisoformat(failed_op["receipt"]["at"])
    plan["budget"]["started_at"] = (
        terminal - timedelta(seconds=1200)).isoformat()
    plan["budget"]["max_wall_seconds"] = 900
    lifecycle.put_assignment(
        run_id, plan, rationale="test genuinely exhausted active wall budget")
    before = lifecycle.get_task(run_id)
    original_step = copy.deepcopy(before["assignment"]["steps"][0])
    original_op = copy.deepcopy(next(
        op for op in before["operations"]
        if op["operation_id"] == step["operation_id"]))
    original_budget = copy.deepcopy(before["assignment"]["budget"])
    offset = _shift_read_clock(route_env, monkeypatch, 0)
    offset[0] = 62 * 3600.0

    denied = client.post(
        f"/api/assignments/{run_id}/retry/{step['step_id']}",
        json={"reason": "Delayed recheck with genuinely exhausted budget",
              "expected_operation_id": step["operation_id"],
              "correction_note": "This correction must never be recorded."})
    assert denied.status_code == 409, denied.text
    assert "exhausted" in denied.text.lower()
    after = lifecycle.get_task(run_id)
    assert after["task_version"] == before["task_version"]
    assert after["assignment"]["status"] == "failed"
    assert after["assignment"]["budget"] == original_budget
    assert after["assignment"]["steps"][0] == original_step
    stored = next(op for op in after["operations"]
                  if op["operation_id"] == step["operation_id"])
    assert stored == original_op
    assert stored["receipt"] == failed_op["receipt"]
    assert stored["disposition"]["decision"] == "request_source_fix"
    assert all("correction_note" not in op or
               op["correction_note"]["text"] !=
               "This correction must never be recorded."
               for op in after["operations"])
    assert len(reads) == 3
    assert route_env["calls"]["send"] == 0


UNLINKED_LINE_TWO_MESSAGE = (
    "Bill line 2 has no usable item link. Ask your mentor whether this is a "
    "separate charge such as freight, or whether the merchandise needs an "
    "item link.")
VALID_UNLINKED_NOTE = (
    "Source totals (USD): bill 125.00, PO 100.00, difference +25.00. "
    "Line 2 amount 25.00. Unreconciled.")


def _unlinked_note_sources(case):
    bill = _bill(total="125.00")
    bill["currency_code"] = "USD"
    bill["line_items"] = [
        {"item_id": "item-1", "item_total": "100.00"},
        {"quantity": 1, "item_total": "25.00"},
    ]
    order = _order()
    order["currency_code"] = "USD"
    order["total"] = "100.00"
    for record in (bill, order):
        record.pop("total_amount", None)
    if case == "valid_alias_numeric":
        bill["line_items"][0].update({
            "quantity": 1, "unit": "pcs", "rate": 100, "item_total": "100.00",
        })
        bill["total"] = 125
        bill["total_amount"] = "125.00"
        order.pop("total", None)
        order["total_amount"] = 100
        bill["line_items"][1]["item_total"] = 25
    elif case == "valid_zero_difference":
        bill["total"] = "100"
        order["total"] = 100.0
    elif case == "valid_negative_difference":
        bill["total"] = "90.00"
    elif case == "currency_mismatch":
        order["currency_code"] = "CAD"
    elif case == "currency_not_uppercase":
        bill["currency_code"] = "usd"
        order["currency_code"] = "usd"
    elif case == "missing_currency":
        order.pop("currency_code", None)
    elif case == "conflicting_total_alias":
        bill["total_amount"] = "124.00"
    elif case == "invalid_total_nonfinite":
        order["total"] = "NaN"
    elif case == "negative_order_total":
        order["total"] = "-100.00"
    elif case == "line_amount_too_precise":
        bill["line_items"][1]["item_total"] = "25.001"
    elif case == "line_amount_missing":
        bill["line_items"][1].pop("item_total")
    elif case == "indexed_line_missing":
        bill["line_items"] = bill["line_items"][:1]
    elif case == "line_amount_huge":
        bill["line_items"][1]["item_total"] = "1000000000000.00"
    else:
        assert case == "valid_plain"
    return bill, order


@pytest.mark.parametrize("case, expected_note", [
    ("valid_plain", VALID_UNLINKED_NOTE),
    ("valid_alias_numeric", VALID_UNLINKED_NOTE),
    ("valid_zero_difference",
     "Source totals (USD): bill 100.00, PO 100.00, difference 0.00. "
     "Line 2 amount 25.00. Unreconciled."),
    ("valid_negative_difference",
     "Source totals (USD): bill 90.00, PO 100.00, difference -10.00. "
     "Line 2 amount 25.00. Unreconciled."),
    ("currency_mismatch", None),
    ("currency_not_uppercase", None),
    ("missing_currency", None),
    ("conflicting_total_alias", None),
    ("invalid_total_nonfinite", None),
    ("negative_order_total", None),
    ("line_amount_too_precise", None),
    ("line_amount_missing", None),
    ("indexed_line_missing", None),
    ("line_amount_huge", None),
])
def test_bill_item_unlinked_note_is_bounded_source_arithmetic(
        route_env, monkeypatch, case, expected_note):
    from core import assignment_invoice
    from core import zoho_supplier_review

    bill, order = _unlinked_note_sources(case)
    reads = _patch_reads(monkeypatch, bill=bill, order=order,
                         receipts={"11": _receipt()})
    if case != "valid_alias_numeric":
        monkeypatch.setattr(zoho_supplier_review, "normalize_supplier_evidence",
                            lambda *args, **kwargs: {})

        async def unlinked(*args, **kwargs):
            raise ValueError("missing or malformed bill line 2 item_id")

        monkeypatch.setattr(assignment_invoice, "_invoice_reconcile", unlinked)

    async def propose(context, **kwargs):
        return {"proposal": _proposal(ARGS), "source": "controlled_proposal",
                "technical_fallback": False, "errors": []}

    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *args: object())
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", propose)
    client = route_env["client"]
    start = client.post("/api/assignments/from-objective", json=_request())
    assert start.status_code == 200, start.text
    run_id = start.json()["run_id"]
    plan = start.json()["assignment"]["assignment"]
    step, = plan["steps"]
    assert plan["status"] == "failed"
    assert step["status"] == "failed"
    assert not step.get("result_value")
    expected = UNLINKED_LINE_TWO_MESSAGE
    if expected_note:
        expected = f"{expected} {expected_note}"
    assert step["failure"]["message"].endswith(expected)
    state = route_env["lifecycle"].get_task(run_id)
    stored = {op["operation_id"]: op for op in state["operations"]}
    receipt = stored[step["operation_id"]]["receipt"]
    assert receipt["review_code"] == "bill_item_unlinked"
    if expected_note:
        assert receipt["review_arithmetic"] == expected_note
    else:
        assert "review_arithmetic" not in receipt
    latest = client.get(f"/api/assignments/{run_id}")
    assert latest.status_code == 200
    public = [op for op in latest.json()["operations"]
              if op["operation_id"] == step["operation_id"]]
    assert len(public) == 1
    assert public[0]["review_code"] == "bill_item_unlinked"
    if expected_note:
        assert public[0]["review_arithmetic"] == expected_note
    else:
        assert "review_arithmetic" not in public[0]
    assert reads and len(reads) == 3
    assert route_env["calls"]["send"] == 0


VALID_ZERO_ARITHMETIC = (
    "Source totals (USD): bill 100.00, PO 100.00, difference 0.00. "
    "Line 2 amount 25.00. Unreconciled.")
VALID_NEGATIVE_ARITHMETIC = (
    "Source totals (USD): bill 75.00, PO 100.00, difference -25.00. "
    "Line 2 amount 25.00. Unreconciled.")


@pytest.mark.parametrize("value", [
    VALID_UNLINKED_NOTE,
    VALID_ZERO_ARITHMETIC,
    VALID_NEGATIVE_ARITHMETIC,
])
def test_review_arithmetic_validator_accepts_exact_consistent_notes(value):
    from core.assignment_executor import _valid_review_arithmetic
    assert _valid_review_arithmetic(value) == value


@pytest.mark.parametrize("value", [
    None, "", 125, {}, [],
    "raw provider error",
    VALID_UNLINKED_NOTE + " extra",
    VALID_UNLINKED_NOTE + "\n",
    VALID_UNLINKED_NOTE.replace("USD", "usd"),
    VALID_UNLINKED_NOTE.replace("USD", "US"),
    VALID_UNLINKED_NOTE.replace("USD", "US1"),
    VALID_UNLINKED_NOTE.replace("bill 125.00", "bill 125.0"),
    VALID_UNLINKED_NOTE.replace("bill 125.00", "bill 125.000"),
    VALID_UNLINKED_NOTE.replace("bill 125.00", "bill -125.00"),
    VALID_UNLINKED_NOTE.replace("bill 125.00", "bill 1234567890123.00"),
    VALID_UNLINKED_NOTE.replace("PO 100.00", "PO +100.00"),
    VALID_UNLINKED_NOTE.replace("difference +25.00", "difference 25.00"),
    VALID_UNLINKED_NOTE.replace("difference +25.00", "difference -25.00"),
    VALID_UNLINKED_NOTE.replace("difference +25.00", "difference +26.00"),
    VALID_UNLINKED_NOTE.replace("difference +25.00", "difference +0.00"),
    VALID_UNLINKED_NOTE.replace("difference +25.00", "difference -0.00"),
    VALID_UNLINKED_NOTE.replace("difference +25.00", "difference 0.00"),
    VALID_UNLINKED_NOTE.replace("Line 2", "Line 0"),
    VALID_UNLINKED_NOTE.replace("Line 2", "Line 02"),
    VALID_UNLINKED_NOTE.replace("Line 2", "Line 1234567890"),
    VALID_UNLINKED_NOTE.replace("Line 2", "Line 2 extra"),
    VALID_UNLINKED_NOTE.replace("amount 25.00", "amount 25.001"),
    VALID_NEGATIVE_ARITHMETIC.replace("difference -25.00",
                                      "difference 25.00"),
    VALID_NEGATIVE_ARITHMETIC.replace("bill 75.00", "bill 125.00"),
    VALID_ZERO_ARITHMETIC.replace("difference 0.00", "difference +0.00"),
    VALID_ZERO_ARITHMETIC.replace("difference 0.00", "difference -0.00"),
])
def test_review_arithmetic_validator_rejects_malformed_negatives(value):
    from core.assignment_executor import _valid_review_arithmetic
    assert _valid_review_arithmetic(value) is None


@pytest.mark.parametrize("value, expected", [
    (VALID_UNLINKED_NOTE, {"review_arithmetic": VALID_UNLINKED_NOTE}),
    (VALID_ZERO_ARITHMETIC, {"review_arithmetic": VALID_ZERO_ARITHMETIC}),
    (VALID_NEGATIVE_ARITHMETIC,
     {"review_arithmetic": VALID_NEGATIVE_ARITHMETIC}),
    ("raw provider error", {}),
    (VALID_UNLINKED_NOTE.replace("difference +25.00", "difference +26.00"),
     {}),
    (VALID_UNLINKED_NOTE.replace("USD", "usd"), {}),
    (None, {}),
])
def test_synthetic_public_history_gates_review_arithmetic(value, expected):
    from core.assignment_executor import _public_review_arithmetic
    step = {"adapter": "action.registry", "effect": "read_only",
            "operation_type": "retrieve", "inputs": {"action": ACTION}}
    operation = {
        "operation_id": "op-1", "status": "failed", "operation_type": "retrieve",
        "receipt": {"operation_id": "op-1", "review_code": "bill_item_unlinked",
                    "review_arithmetic": value},
    }
    assert _public_review_arithmetic(operation, step) == expected
    applied = copy.deepcopy(operation)
    applied["status"] = "applied"
    assert _public_review_arithmetic(applied, step) == {}
    other_code = copy.deepcopy(operation)
    other_code["receipt"]["review_code"] = "bill_total_mismatch"
    assert _public_review_arithmetic(other_code, step) == {}
    other_action = copy.deepcopy(step)
    other_action["inputs"]["action"] = "connected.inventory.get_purchase_order"
    assert _public_review_arithmetic(operation, other_action) == {}
    wrong_receipt = copy.deepcopy(operation)
    wrong_receipt["receipt"]["operation_id"] = "op-2"
    assert _public_review_arithmetic(wrong_receipt, step) == {}


@pytest.mark.parametrize(
    "ambiguity",
    ["detached-duplicate-failed", "linked-competing-nonterminal"],
)
def test_ambiguous_legacy_failed_read_stays_unresolved(
        route_env, monkeypatch, ambiguity):
    lines = [
        dict(item_id=f"item-{i}", quantity=1, unit="pcs", rate=value,
             item_total=value)
        for i, value in enumerate([100, 100, 100, 100, 168.75])
    ]
    bill = _bill(
        currency_code="USD",
        line_items=lines + [
            dict(quantity=1, rate=23.65, item_total="23.65", name="Freight"),
        ],
        total="592.40",
        shipping_charge=0,
        tax_total=0,
    )
    order = _order(currency_code="USD", line_items=lines, total="568.75")
    receipt = _receipt(
        line_items=[
            dict(item_id=line["item_id"], unit="pcs", quantity=1)
            for line in lines
        ],
    )
    reads = _patch_reads(
        monkeypatch, bill=bill, order=order, receipts={"11": receipt})

    async def propose(context, **kwargs):
        return {
            "proposal": _proposal(ARGS),
            "source": "controlled_proposal",
            "technical_fallback": False,
            "errors": [],
        }

    monkeypatch.setattr(
        "api.assignment_routes._employee_llm", lambda *args: object())
    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", propose)
    client = route_env["client"]
    start = client.post("/api/assignments/from-objective", json=_request())
    assert start.status_code == 200, start.text
    run_id = start.json()["run_id"]
    plan = start.json()["assignment"]["assignment"]
    step, = plan["steps"]
    assert plan["status"] == "failed"
    assert step["status"] == "failed"
    assert len(reads) == 3

    lifecycle = route_env["lifecycle"]
    state = lifecycle.get_task(run_id)
    failed_op = next(
        operation for operation in state["operations"]
        if operation["operation_id"] == step["operation_id"])
    original_receipt = copy.deepcopy(failed_op["receipt"])
    assert original_receipt["review_code"] == "bill_item_unlinked"
    assert original_receipt["review_arithmetic"] == (
        "Source totals (USD): bill 592.40, PO 568.75, difference +23.65. "
        "Line 6 amount 23.65. Unreconciled.")

    def introduce_ambiguity(record, assignment):
        competing = copy.deepcopy(next(
            operation for operation in record["operations"]
            if operation["operation_id"] == step["operation_id"]))
        competing["operation_id"] = "competing-synthetic-op"
        if ambiguity == "linked-competing-nonterminal":
            competing["status"] = "running"
        record["operations"].append(competing)
        assignment["status"] = "running"
        if ambiguity == "detached-duplicate-failed":
            assignment["steps"][0]["operation_id"] = None
        return assignment, None

    lifecycle.mutate_assignment(
        run_id, introduce_ambiguity,
        rationale="Synthetic ambiguous legacy attempt")
    retained = copy.deepcopy(lifecycle.get_task(run_id))
    assert retained["assignment"]["status"] == "running"
    same_step = [
        operation for operation in retained["operations"]
        if operation["step_id"] == step["step_id"]
    ]
    assert len(same_step) == 2
    if ambiguity == "detached-duplicate-failed":
        assert retained["assignment"]["steps"][0]["operation_id"] is None
        assert [operation["status"] for operation in same_step] == [
            "failed", "failed"]
    else:
        assert (retained["assignment"]["steps"][0]["operation_id"]
                == step["operation_id"])
        assert sorted(operation["status"] for operation in same_step) == [
            "failed", "running"]

    detail = client.get(f"/api/assignments/{run_id}")
    assert detail.status_code == 200, detail.text
    payload = detail.json()
    assert payload["assignment"]["status"] == "running"
    projected_step, = payload["assignment"]["steps"]
    if ambiguity == "detached-duplicate-failed":
        assert projected_step["operation_id"] is None
    else:
        assert projected_step["operation_id"] == step["operation_id"]
    assert projected_step["status"] == "failed"
    assert all(
        not operation.get("resolution")
        for operation in payload["operations"])
    assert len(reads) == 3

    listed = client.get("/api/assignments?include_terminal=true")
    assert listed.status_code == 200, listed.text
    listed_item, = [
        item for item in listed.json() if item["run_id"] == run_id]
    assert listed_item["assignment"]["state"] == (
        payload["assignment"]["status"])
    assert listed_item["assignment"]["state"] == "running"
    after_list = lifecycle.get_task(run_id)
    assert after_list["task_version"] == retained["task_version"]
    assert after_list["assignment"] == retained["assignment"]
    assert after_list["operations"] == retained["operations"]

    disposition_path = (
        f"/api/assignments/{run_id}/disposition/{step['step_id']}")
    disposition = {
        "expected_operation_id": step["operation_id"],
        "disposition": "charge_outside_po",
        "note": "Synthetic ambiguity check.",
    }
    rejected = client.post(disposition_path, json=disposition)
    assert rejected.status_code == 409, rejected.text

    retry_path = f"/api/assignments/{run_id}/retry/{step['step_id']}"
    recheck = {
        "expected_operation_id": step["operation_id"],
        "correction_note": "Synthetic operation-bound recheck.",
    }
    rejected = client.post(retry_path, json=recheck)
    assert rejected.status_code == 409, rejected.text

    after = lifecycle.get_task(run_id)
    assert after["task_version"] == retained["task_version"]
    assert after["assignment"] == retained["assignment"]
    assert after["operations"] == retained["operations"]
    stored_failed = next(
        operation for operation in after["operations"]
        if operation["operation_id"] == step["operation_id"])
    assert stored_failed["status"] == "failed"
    assert stored_failed["receipt"] == original_receipt
    assert len(reads) == 3
    assert route_env["calls"]["send"] == 0
