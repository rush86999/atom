import pytest

from tests.test_assignment_routes import _run, route_env, new_assignment
from core.assignment_resources import resolve_assignment_source

def _executed_formula_review(route_env, tmp_path, monkeypatch):
    from openpyxl import Workbook

    from core.assignment_planner import _source_step
    from core.models import AgentRegistry

    async def ignore_learning(*args, **kwargs):
        pass

    monkeypatch.setattr("core.goals.goal_run_learning.record_run_outcome", ignore_learning)
    db = route_env["db"]
    lead = route_env["users"]["lead"]
    agent = AgentRegistry(
        id="quote-trainee", name="Quote trainee", status="student",
        category="operations", module_path="test", class_name="Trainee",
        workspace_id=lead.workspace_id, tenant_id=lead.tenant_id,
        configuration={},
    )
    db.add(agent)
    db.commit()

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Shipping Rates"
    sheet.append(["Item", "Weight", "Freight"])
    sheet.append(["M1", 350, "=$F$4*B2"])
    sheet.append(["M2", 165, "=$F$4*B3"])
    sheet["F4"] = 0.6
    path = tmp_path / "shipping.xlsx"
    workbook.save(path)
    workbook.close()
    source = resolve_assignment_source(
        db, lead, {"kind": "workbook", "path": str(path)}, allow_internal=True)
    source.update(sheet=sheet.title, formula_column="Freight",
                  filters=[{"column": "Item", "value": "M1"}])
    step = _source_step(source, 1)
    objective = "Review the workbook freight formula for the machinery quote"
    plan = new_assignment(
        objective=objective, employee_id=lead.id,
        workspace_id=lead.workspace_id, tenant_id=lead.tenant_id,
        provenance={"agent_id": agent.id, "requester_id": lead.id,
                    "started_from": "employee_objective"},
        steps=[step],
    )
    executor = route_env["executor"]
    created = executor.create_assignment("formula-review", objective, assignment=plan)
    run_id = created["run_id"]
    _run(executor.execute(run_id))
    record = route_env["lifecycle"].get_task(run_id)
    result = record["assignment"]["steps"][0]["result"]
    assert result["formula_proof"]["computation"] == "210.0"
    return run_id, record, agent.id


def test_formula_review_candidates_are_bounded_same_row_same_sheet():
    from core.assignment_formula_evidence import workbook_formula_review_candidates

    columns = ["Item", "Weight", "Price", "Freight", "Fee", "Total"]
    proof = {
        "cell": "Rates!C2",
        "formula": "=D2*2",
        "computation": "500.25",
        "dependencies": [
            {"sheet": "Rates", "cell": "D2", "role": "intermediate",
             "formula": "=B2*1.1", "value": "123.45"},
            {"sheet": "Rates", "cell": "D2", "role": "intermediate",
             "formula": "=B2*1.1", "value": "123.45"},
            {"sheet": "Rates", "cell": "C2", "role": "intermediate",
             "formula": "=D2*2", "value": "500.25"},
            {"sheet": "Other", "cell": "E2", "role": "intermediate",
             "formula": "=1", "value": "7"},
            {"sheet": "Rates", "cell": "A3", "role": "intermediate",
             "formula": "=1", "value": "8"},
            {"sheet": "Rates", "cell": "B2", "role": "input", "value": "350"},
            {"sheet": "Rates", "cell": "E2", "role": "reference", "value": "5"},
            {"sheet": "Rates", "cell": "F2", "role": "unknown", "value": "9"},
        ],
        "same_row_formula_dependents": [
            {"sheet": "Rates", "cell": "C2", "status": "dependent"},
            {"sheet": "Rates", "cell": "D2", "status": "independent"},
            {"sheet": "Rates", "cell": "B2", "status": "dependent"},
            {"sheet": "Rates", "cell": "E2", "status": "dependent"},
            {"sheet": "Rates", "cell": "A2", "status": "independent"},
            {"sheet": "Rates", "cell": "F2", "status": "unresolved"},
            {"sheet": "Other", "cell": "G2", "status": "dependent"},
            {"sheet": "Rates", "cell": "H3", "status": "dependent"},
        ],
    }
    candidates = workbook_formula_review_candidates(proof, columns)
    assert [
        (candidate["header"], candidate["sheet"], candidate["cell"],
         candidate["relationship"])
        for candidate in candidates
    ] == [
        ("Freight", "Rates", "D2", "used_by_price"),
        ("Item", "Rates", "A2", "unresolved"),
        ("Weight", "Rates", "B2", "uses_price"),
        ("Fee", "Rates", "E2", "uses_price"),
        ("Total", "Rates", "F2", "unresolved"),
    ]
    assert all(
        set(candidate) == {"header", "sheet", "cell", "relationship"}
        for candidate in candidates
    )
    serialized = repr(candidates)
    for amount in ("123.45", "500.25", "7", "8", "350", "5", "9"):
        assert amount not in serialized


def test_row_formula_review_candidates_use_only_same_row_formulas():
    from core.assignment_formula_evidence import row_formula_review_candidates

    columns = ["Item", "Weight", None, "Freight", "Total"]
    formulas = {
        "D2": "=B2*$F$4",
        "$A$2": "=SUM(B2:C2)",
        "b2": "=A2+1",
        "C2": "=B2*2",
        "F2": "=E2/2",
        "A3": "=1+1",
        "B2:C2": "=SUM(B2:C2)",
        "Other!A2": "=7",
        "B": "=8",
        "2": "=9",
        None: "=10",
    }
    candidates = row_formula_review_candidates(formulas, "Rates", 2, columns)
    assert candidates == [
        {"header": "Item", "sheet": "Rates", "cell": "A2",
         "relationship": "unresolved"},
        {"header": "Weight", "sheet": "Rates", "cell": "B2",
         "relationship": "unresolved"},
        {"header": "Freight", "sheet": "Rates", "cell": "D2",
         "relationship": "unresolved"},
    ]
    serialized = repr(candidates)
    for expression in formulas.values():
        assert expression not in serialized


def test_formula_review_candidates_select_only_intermediate_dependencies():
    from core.assignment_formula_evidence import workbook_formula_review_candidates

    columns = ["Weight", "Rate", "Price", "Freight", "Fee"]
    proof = {
        "cell": "'Shipping Rates'!C2",
        "dependencies": [
            {"sheet": "Shipping Rates", "cell": "A2", "role": "input",
             "value": "350"},
            {"sheet": "Shipping Rates", "cell": "B2", "role": "reference",
             "value": "0.6"},
            {"sheet": "Shipping Rates", "cell": "D2", "role": "intermediate",
             "formula": "=A2*B2"},
            {"sheet": "Shipping Rates", "cell": "E2", "role": "unknown",
             "value": "45"},
            {"sheet": "Other Rates", "cell": "D2", "role": "intermediate"},
            {"sheet": "Shipping Rates", "cell": "Other Rates!D2",
             "role": "intermediate"},
            {"sheet": "Shipping Rates", "cell": "D3", "role": "intermediate"},
        ],
        "same_row_formula_dependents": [],
    }
    candidates = workbook_formula_review_candidates(proof, columns)
    assert [
        (candidate["header"], candidate["sheet"], candidate["cell"],
         candidate["relationship"])
        for candidate in candidates
    ] == [("Freight", "Shipping Rates", "D2", "used_by_price")]
    assert all(
        set(candidate) == {"header", "sheet", "cell", "relationship"}
        for candidate in candidates
    )
    serialized = repr(candidates)
    for value in ("350", "0.6", "45", "=A2*B2"):
        assert value not in serialized


def test_formula_review_candidates_keep_dependents_outside_intermediate_roles():
    from core.assignment_formula_evidence import workbook_formula_review_candidates

    columns = ["Weight", "Rate", "Price", "Fee"]
    proof = {
        "cell": "'Shipping Rates'!C2",
        "dependencies": [
            {"sheet": "Shipping Rates", "cell": "A2", "role": "input"},
            {"sheet": "Shipping Rates", "cell": "B2", "role": "reference"},
            {"sheet": "Shipping Rates", "cell": "D2", "role": "unknown"},
        ],
        "same_row_formula_dependents": [
            {"sheet": "Shipping Rates", "cell": "A2", "status": "independent"},
            {"sheet": "Shipping Rates", "cell": "B2", "status": "dependent"},
            {"sheet": "Shipping Rates", "cell": "D2", "status": "unresolved"},
            {"sheet": "Other Rates", "cell": "E2", "status": "dependent"},
        ],
    }
    candidates = workbook_formula_review_candidates(proof, columns)
    assert [
        (candidate["header"], candidate["sheet"], candidate["cell"],
         candidate["relationship"])
        for candidate in candidates
    ] == [
        ("Weight", "Shipping Rates", "A2", "unresolved"),
        ("Rate", "Shipping Rates", "B2", "uses_price"),
        ("Fee", "Shipping Rates", "D2", "unresolved"),
    ]


def test_formula_review_candidates_skip_untrusted_headers():
    from core.assignment_formula_evidence import workbook_formula_review_candidates

    columns = ["Item", None, "Price", "_Internal", "Notes", "Notes"]
    proof = {
        "cell": "Rates!C2",
        "dependencies": [],
        "same_row_formula_dependents": [
            {"sheet": "Rates", "cell": cell, "status": "independent"}
            for cell in ("A2", "B2", "D2", "E2", "F2", "G2")
        ],
    }
    candidates = workbook_formula_review_candidates(proof, columns)
    assert [
        (candidate["header"], candidate["cell"], candidate["relationship"])
        for candidate in candidates
    ] == [("Item", "A2", "unresolved")]


def test_formula_review_candidates_order_dedup_and_cap():
    from core.assignment_formula_evidence import workbook_formula_review_candidates

    columns = [f"Column {index}" for index in range(1, 13)]
    proof = {
        "cell": "Rates!C2",
        "dependencies": [
            {"sheet": "Rates", "cell": "H2", "role": "intermediate",
             "formula": "=1"},
            {"sheet": "Rates", "cell": "E2", "role": "intermediate",
             "formula": "=2"},
            {"sheet": "Rates", "cell": "E2", "role": "intermediate",
             "formula": "=2"},
        ],
        "same_row_formula_dependents": [
            {"sheet": "Rates", "cell": "E2", "status": "independent"},
            {"sheet": "Rates", "cell": "H2", "status": "dependent"},
            *[
                {"sheet": "Rates", "cell": cell, "status": "independent"}
                for cell in ("K2", "A2", "B2", "D2", "F2", "G2", "I2", "J2")
            ],
        ],
    }
    candidates = workbook_formula_review_candidates(proof, columns)
    assert [candidate["cell"] for candidate in candidates] == [
        "E2", "H2", "A2", "B2", "D2", "F2", "G2", "I2",
    ]
    assert [candidate["relationship"] for candidate in candidates[:2]] == [
        "used_by_price", "used_by_price",
    ]
    assert len(candidates) == 8


def test_workbook_formula_evidence_survives_execution(route_env, tmp_path, monkeypatch):
    run_id, _record, _agent_id = _executed_formula_review(route_env, tmp_path, monkeypatch)
    detail = route_env["client"].get(f"/api/assignments/{run_id}")
    assert detail.status_code == 200, detail.text
    proof = detail.json()["assignment"]["steps"][0]["formula_proof"]
    assert proof["formula"] == "=$F$4*B2"
    assert proof["cell"] == "Shipping Rates!C2"


def test_reviewed_formula_approval_is_role_bound_and_durable(route_env, tmp_path, monkeypatch):
    from core.student_learning_service import get_agent_lessons

    run_id, record, agent_id = _executed_formula_review(route_env, tmp_path, monkeypatch)
    step = record["assignment"]["steps"][0]
    request = {
        "source_step_id": step["step_id"],
        "task": "quote",
        "category": "machinery",
        "measurement_cell": "B2",
        "unit": "lb",
        "maximum": "500",
        "output_currency": "CAD",
        "output_role": "freight_amount",
        "expected_task_version": record["task_version"],
    }
    url = f"/api/assignments/{run_id}/formula-guidance"
    route_env["current"]["user"] = route_env["users"]["member"]
    denied = route_env["client"].post(url, json=request)
    assert denied.status_code == 403, denied.text
    route_env["current"]["user"] = route_env["users"]["lead"]
    stale = route_env["client"].post(
        url, json={**request, "expected_task_version": record["task_version"] + 1})
    assert stale.status_code == 409, stale.text
    approved = route_env["client"].post(url, json=request)
    assert approved.status_code == 200, approved.text
    duplicate = route_env["client"].post(url, json=request)
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["status"] == "duplicate"
    assert approved.json()["lesson_id"]
    assert duplicate.json()["lesson_id"] == approved.json()["lesson_id"]
    conflict = route_env["client"].post(
        url, json={
            **request, "freight_status": "estimate",
        })
    assert conflict.status_code == 409, conflict.text
    detail = conflict.json()["detail"].lower()
    assert "withdraw" in detail and "guidance" in detail
    assert route_env["calls"]["send"] == 0
    with route_env["factory"]() as fresh:
        lessons = get_agent_lessons(
            fresh, agent_id, include_workspace=False, include_context_bound=True)
    approved_lessons = [
        entry for entry in lessons
        if (entry.get("provenance") or {}).get("kind") == "reviewed_workbook_formula_v1"
    ]
    assert len(approved_lessons) == 1
    receipt = approved_lessons[0]["provenance"]
    assert receipt["output_currency"] == "CAD"
    assert receipt["guidance"]["category"] == "machinery"
    assert receipt["guidance"]["maximum"] == "500"
    assert receipt["guidance"]["revision"] == step["result"]["formula_proof"]["workbook_revision"]


def _personal_formula_review(route_env, tmp_path, monkeypatch):
    from openpyxl import Workbook

    from api.assignment_routes import _executor
    from core.assignment_planner import _source_step
    from core.models import AgentRegistry

    async def ignore_learning(*args, **kwargs):
        pass

    monkeypatch.setattr("core.goals.goal_run_learning.record_run_outcome", ignore_learning)
    db = route_env["db"]
    lead = route_env["users"]["lead"]
    lead.workspace_id = None
    lead.tenant_id = None
    db.commit()

    agent = AgentRegistry(
        id="personal-quote-trainee", name="Personal quote trainee",
        status="student", category="operations", module_path="test",
        class_name="Trainee", workspace_id="default", tenant_id="default",
        configuration={},
    )
    db.add(agent)
    db.commit()

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Personal Shipping Rates"
    sheet.append(["Item", "Weight", "Freight"])
    sheet.append(["M1", 350, "=$F$4*B2"])
    sheet["F4"] = 0.6
    path = tmp_path / "personal_shipping.xlsx"
    workbook.save(path)
    workbook.close()
    source = resolve_assignment_source(
        db, lead, {"kind": "workbook", "path": str(path)}, allow_internal=True)
    source.update(sheet=sheet.title, formula_column="Freight",
                  filters=[{"column": "Item", "value": "M1"}])
    step = _source_step(source, 1)
    objective = "Review the personal workbook freight formula"
    plan = new_assignment(
        objective=objective, employee_id=lead.id,
        workspace_id="default", tenant_id="default",
        provenance={"agent_id": agent.id, "requester_id": lead.id,
                    "started_from": "employee_objective"},
        steps=[step],
    )
    executor = _executor({"workspace_id": "default", "tenant_id": "default"})
    created = executor.create_assignment(
        "personal-formula-review", objective, assignment=plan)
    run_id = created["run_id"]
    _run(executor.execute(run_id))
    record = executor.lifecycle.get_task(run_id)
    result = record["assignment"]["steps"][0]["result"]
    assert result["formula_proof"]["computation"] == "210.0"
    return run_id, record, agent.id


def test_personal_actor_formula_guidance_uses_verified_run_scope(
        route_env, tmp_path, monkeypatch):
    from api import assignment_routes
    from core.student_learning_service import get_agent_lessons

    run_id, record, agent_id = _personal_formula_review(
        route_env, tmp_path, monkeypatch)
    step = record["assignment"]["steps"][0]
    request = {
        "source_step_id": step["step_id"],
        "task": "quote",
        "category": "machinery",
        "measurement_cell": "B2",
        "unit": "lb",
        "maximum": "500",
        "output_currency": "CAD",
        "output_role": "freight_amount",
        "expected_task_version": record["task_version"],
    }
    lead = route_env["users"]["lead"]
    route_env["current"]["user"] = lead
    client = route_env["client"]
    url = f"/api/assignments/{run_id}/formula-guidance"
    approved = client.post(url, json=request)
    assert approved.status_code == 200, approved.text
    lesson_id = approved.json()["lesson_id"]
    assert lesson_id
    duplicate = client.post(url, json=request)
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["status"] == "duplicate"
    assert duplicate.json()["lesson_id"] == lesson_id
    with route_env["factory"]() as fresh:
        lessons = get_agent_lessons(
            fresh, agent_id, include_workspace=False,
            include_context_bound=True)
    reviewed = [
        entry for entry in lessons
        if (entry.get("provenance") or {}).get("kind")
        == "reviewed_workbook_formula_v1"
    ]
    assert len(reviewed) == 1
    provenance = reviewed[0]["provenance"]
    assert provenance["workspace_id"] == "default"
    assert provenance["tenant_id"] == "default"
    assert provenance["agent_id"] == agent_id
    assert provenance["actor_id"] == lead.id
    assert provenance["source_run_id"] == run_id

    real_scoped_run = assignment_routes._scoped_run

    def unbound_legacy_run(run_id_value, user):
        run = dict(real_scoped_run(run_id_value, user))
        run.pop("workspace_id", None)
        run.pop("tenant_id", None)
        return run

    monkeypatch.setattr(
        assignment_routes, "_scoped_run", unbound_legacy_run)
    refused = client.post(url, json=request)
    assert refused.status_code == 404, refused.text
    with route_env["factory"]() as fresh:
        still_one = [
            entry for entry in get_agent_lessons(
                fresh, agent_id, include_workspace=False,
                include_context_bound=True)
            if (entry.get("provenance") or {}).get("kind")
            == "reviewed_workbook_formula_v1"
        ]
    assert len(still_one) == 1


@pytest.mark.parametrize("freight_status", [None, "estimate"])
@pytest.mark.parametrize("paired", [False, True])
def test_second_quote_reuses_approved_formula_and_excludes_parts(
        route_env, tmp_path, monkeypatch, freight_status, paired):
    import hashlib
    from io import BytesIO
    from unittest.mock import AsyncMock

    from openpyxl import Workbook

    from core.student_learning_service import deliver_teacher_lesson
    from core.models import IntegrationToken
    from core.task_lifecycle import open_unresolved_questions
    from tests.test_assignment_routes import (
        _commercial_terms_agent, _journal_commercial_terms, _scotch_catalog,
    )

    email_subject_prefix = "ACME-EMAIL-TEACHING"
    email_greeting = "Hello Acme quote team,"
    email_signature = "-- Scoped Acme email teaching signature"

    async def ignore_learning(*args, **kwargs):
        pass

    monkeypatch.setattr("core.goals.goal_run_learning.record_run_outcome", ignore_learning)
    entry = _scotch_catalog(route_env, tmp_path, monkeypatch)
    db = route_env["db"]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = entry.entity_name
    sheet["H1"] = 0.6
    for row, weight in ((2, 355), (3, 165), (4, 150)):
        sheet[f"G{row}"] = weight
        sheet[f"E{row}"] = f"=$H$1*G{row}"
    with BytesIO() as stream:
        workbook.save(stream)
        content = stream.getvalue()
    workbook.close()
    entry.source = "zoho_workdrive"
    entry.content_hash = hashlib.sha1(content).hexdigest()
    db.query(IntegrationToken).one().provider = "zoho_workdrive"
    db.commit()
    monkeypatch.setattr("core.pricing_calculation._download_workbook_bytes",
                        AsyncMock(return_value=content))
    agent_id = _commercial_terms_agent(route_env)
    email_format = {
        "subject_prefix": email_subject_prefix,
        "greeting": email_greeting,
        "signature": email_signature,
        "prohibited_terms": ["EMAIL-ONLY-SYNTHETIC"],
    }
    email_lesson = deliver_teacher_lesson(
        route_env["db"], agent_id, "Use the Acme quote email standard.",
        topic="email format", applies_to=["email"], format_spec=email_format,
        context={"customer": "Acme"}, workspace_id="ws-1",
    )["entry"]
    document_format = {"prohibited_terms": ["DOCUMENT-ONLY-SYNTHETIC"]}
    deliver_teacher_lesson(
        route_env["db"], agent_id, "Use the Acme quote document standard.",
        topic="document format", applies_to=["document"], format_spec=document_format,
        context={"customer": "Acme"}, workspace_id="ws-1",
    )
    _journal_commercial_terms(route_env, agent_id, {
        "currency": {"value": "USD"},
        "tax_basis": {"value": "none"},
    }, context={"customer": "Acme"})

    async def discovery(context, **kwargs):
        return {"proposal": {
            "proposal_kind": "evidence_read",
            "reason": "Read the selected quote row.",
            "evidence_reads": [{
                "step_id": "source-1",
                "title": "Read quote data",
                "source_id": context["sources"][0]["source_id"],
            }],
        }, "source": "model", "errors": []}

    async def compact(_llm, *, response_model, **kwargs):
        if paired:
            work_request = {
                "source_step_id": "source-1",
                "item_id": "Item Number",
                "unit_price": "Unit Price",
                "currency": "Currency",
                "freight_ref": "freight",
                "tax_basis": "none",
                "tax_ref": "tax_basis",
            }
        else:
            work_request = {
                "operation": "quote_calculation",
                "source_step_id": "source-1",
                "item_id": "Item Number",
                "quantity": "Quantity",
                "unit_price": "Unit Price",
                "currency": "USD",
                "freight_ref": "freight",
                "tax_basis": "none",
            }
        return response_model.model_validate({
            "decision": "replan",
            "work_request": work_request,
        })

    monkeypatch.setenv("ATOM_EMPLOYEE_PROVIDER_MODEL", "ollama:fixture")
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", discovery)
    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *_: object())
    monkeypatch.setattr("core.llm.pinned_planning.pinned_structured_call", compact)
    client = route_env["client"]
    lifecycle = route_env["lifecycle"]
    starts = 0

    def start(row, category):
        nonlocal starts
        payload = {
            "objective": "Quote the selected customer item",
            "agent_id": agent_id,
            "sources": [{
                "kind": "workbook",
                "dataset_name": entry.dataset_name,
                "sheet": entry.entity_name,
                "formula_column": "Total",
                "formula_row": row,
            }],
            "task_context": {
                "customer": "Acme",
                "formula_scope": {"task": "quote", "category": category, "unit": "lb"},
            },
            "authorized_actions": ["retrieve", "calculate"],
            "use_model": True,
        }
        if paired:
            starts += 1
            payload.update({
                "requested_output": "document_reply",
                "idempotency_key": f"paired-start-{starts}",
                "original_scope": client.get(
                    "/api/assignments/launch-scope").json()["scope"],
                "quote_lines": [{
                    "item_id": f"SC-{row - 1}",
                    "quantity": str({2: 2, 3: 3, 4: 1}[row]),
                    "unit": "each",
                    "price_basis": "list",
                    "pack_size": 1,
                    "currency": "USD",
                }],
            })
        response = client.post("/api/assignments/from-objective", json=payload)
        assert response.status_code == 200, response.text
        result = response.json()
        record = lifecycle.get_task(result["run_id"])
        return {**record, "test_rounds": result["adaptive_rounds"]}

    original = start(2, "machinery")
    if paired:
        initial_snapshot = original["assignment"]["teaching_snapshot"]
        assert {"id": email_lesson["id"], "revision": email_lesson["revision"]} in (
            initial_snapshot["effective_lesson_ids"])
        assert initial_snapshot["source_versions"][email_lesson["id"]] == email_lesson["revision"]
        assert initial_snapshot["output_format_by_type"]["email"] == email_format
        assert initial_snapshot["output_format_by_type"]["document"] == document_format
    question, = open_unresolved_questions(original)
    assert question["concept"] == "quote_freight"
    assert "workbook formula" in question["question"]
    assert question["kind"] == "business_decision"
    assert question["decision_owner"] == "owner"
    assert question["inputs"] == {
        "answer_contract": "quote_freight_amount_v1"}
    assert "approved amount and currency" in question["next_action"]
    assert "no authorized freight term" in question["reason"]
    assert original["assignment"]["status"] == "blocked"
    assert not any(item.get("fact_id") == "freight"
                   for item in original["assignment"].get("facts") or [])
    assert not any(step.get("adapter") == "quote.calculate"
                   for step in original["assignment"]["steps"])
    original_detail = client.get(f"/api/assignments/{original['run_id']}")
    assert original_detail.status_code == 200, original_detail.text
    original_body = original_detail.json()
    assert original_body["assignment"]["status"] == "blocked"
    assert not any(
        step.get("reviewed_freight")
        for step in original_body["assignment"]["steps"])
    assert not any(
        step.get("adapter") == "quote.calculate"
        for step in original_body["assignment"]["steps"])
    assert any(
        gap.get("concept") == "quote_freight"
        and gap.get("decision_owner") == "owner"
        for gap in original_body.get("open_gaps") or [])
    source = original["assignment"]["steps"][0]
    approval_url = f"/api/assignments/{original['run_id']}/formula-guidance"
    approval_request = {
        "source_step_id": source["step_id"],
        "task": "quote", "category": "machinery",
        "measurement_cell": "G2", "unit": "lb", "maximum": "500",
        "output_currency": "USD", "output_role": "freight_amount",
        "expected_task_version": original["task_version"],
    }
    if freight_status is not None:
        approval_request["freight_status"] = freight_status
    response = client.post(approval_url, json=approval_request)
    assert response.status_code == 200, response.text
    lesson_id = response.json()["lesson_id"]
    assert lesson_id

    next_quote = start(3, "machinery")
    assert not open_unresolved_questions(next_quote)
    quotes = [step for step in next_quote["assignment"]["steps"]
              if step["adapter"] == "quote.calculate"]
    assert len(quotes) == 1, next_quote["test_rounds"]
    quote = quotes[0]
    assert quote["status"] == "applied"
    assert quote["result"]["value"] == "159.00"
    freight = quote["inputs"]["term_receipt"]["freight"]
    assert freight["source_refs"][0]["id"] == lesson_id
    receipt = quote["result"]["freight_guidance_receipt"]
    assert receipt.get("freight_status") == freight_status
    assert ("freight_status" in receipt) is (freight_status is not None)
    displayed = client.get(f"/api/assignments/{next_quote['run_id']}")
    assert displayed.status_code == 200, displayed.text
    reviewed, = [
        item["reviewed_freight"] for item in displayed.json()["assignment"]["steps"]
        if item.get("reviewed_freight")
    ]
    expected_reviewed = {
        "amount": "99.00", "currency": "USD",
        "lesson_id": lesson_id, "lesson_revision": "1",
        "source_step_id": "source-1", "resource_id": str(entry.id),
        "workbook_revision": entry.content_hash,
    }
    if freight_status is not None:
        expected_reviewed["freight_status"] = freight_status
    assert reviewed == expected_reviewed

    def public_reviewed(run_id):
        response = client.get(f"/api/assignments/{run_id}")
        assert response.status_code == 200, response.text
        found, = [item["reviewed_freight"] for item in
                  response.json()["assignment"]["steps"]
                  if item.get("reviewed_freight")]
        return found

    def deliverable_bytes():
        applied = {item["kind"]: item for item in
                   next_quote["assignment"]["deliverables"]
                   if item.get("status") == "applied"}
        assert {"document", "email_draft"} <= applied.keys()
        contents = {}
        for kind in ("document", "email_draft"):
            item = applied[kind]
            identifier = item["deliverable_id"]
            response = client.get(
                f"/api/assignments/{next_quote['run_id']}/deliverables/"
                f"{identifier}/download")
            assert response.status_code == 200, response.text
            assert response.content
            contents[kind] = response.content
        return contents

    before_deliverables = deliverable_bytes() if paired else None
    if before_deliverables is not None:
        draft_text = before_deliverables["email_draft"].decode("utf-8")
        assert draft_text.startswith(f"Subject: {email_subject_prefix}")
        assert email_greeting in draft_text
        assert email_signature in draft_text
        assert route_env["calls"]["send"] == 0

    parts = start(4, "parts")
    parts_question, = open_unresolved_questions(parts)
    assert parts_question["concept"] == "quote_freight"
    assert not any(item["fact_id"] == "freight" for item in parts["assignment"]["facts"])

    from api.agent_maturity_routes import router as maturity_router

    client.app.include_router(maturity_router)
    lessons = client.get(f"/api/maturity/agents/{agent_id}/lessons")
    assert lessons.status_code == 200, lessons.text
    assert any(item["id"] == lesson_id for item in lessons.json()["lessons"])
    correction = client.patch(
        f"/api/maturity/agents/{agent_id}/teaching-points/{lesson_id}",
        json={"text": "Withdraw this rate pending a new workbook review."},
    )
    assert correction.status_code == 200, correction.text
    assert correction.json()["status"] == "ok"
    after_correction = start(3, "machinery")
    correction_question, = open_unresolved_questions(after_correction)
    assert correction_question["concept"] == "quote_freight"
    assert not any(item["fact_id"] == "freight"
                   for item in after_correction["assignment"]["facts"])
    assert public_reviewed(next_quote["run_id"]) == reviewed
    if paired:
        assert deliverable_bytes() == before_deliverables
        pending = {item["kind"]: item for item in
                   after_correction["assignment"]["deliverables"]}
        assert {"document", "email_draft"} <= pending.keys()
        assert all(pending[kind].get("status") == "pending"
                   for kind in ("document", "email_draft"))
        assert not any(step["adapter"] == "quote.calculate"
                       and step.get("status") == "applied"
                       for step in after_correction["assignment"]["steps"])
    stale = client.post(approval_url, json=approval_request)
    assert stale.status_code == 409, stale.text
    latest = client.get(f"/api/assignments/{original['run_id']}")
    assert latest.status_code == 200, latest.text
    approval_request["expected_task_version"] = latest.json()["task_version"]
    renewed = client.post(approval_url, json=approval_request)
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["lesson_id"] != lesson_id
    final_quote = start(3, "machinery")
    assert not open_unresolved_questions(final_quote)
    final_fact, = [item for item in final_quote["assignment"]["facts"]
                   if item["fact_id"] == "freight"]
    assert final_fact["source_refs"][0]["id"] == renewed.json()["lesson_id"]
    final_step, = [step for step in final_quote["assignment"]["steps"]
                   if step["adapter"] == "quote.calculate"]
    assert final_step["status"] == "applied"
    final_freight = final_step["inputs"]["term_receipt"]["freight"]
    assert final_freight["source_refs"][0]["id"] == renewed.json()["lesson_id"]
    assert public_reviewed(next_quote["run_id"]) == reviewed
    if paired:
        assert deliverable_bytes() == before_deliverables
    assert route_env["calls"]["send"] == 0


def _dake_quote_world(route_env, tmp_path, monkeypatch, *, price_formulas=None):
    """Synthetic Dake machinery catalog, workbook rate, and reviewed agent."""
    import hashlib
    from io import BytesIO
    from unittest.mock import AsyncMock

    import pandas as pd
    from openpyxl import Workbook

    from core.models import IntegrationToken
    from tests.test_assignment_routes import (
        _commercial_terms_agent, _journal_commercial_terms, _scotch_catalog,
    )

    async def ignore_learning(*args, **kwargs):
        pass

    monkeypatch.setattr(
        "core.goals.goal_run_learning.record_run_outcome", ignore_learning)
    entry = _scotch_catalog(route_env, tmp_path, monkeypatch)
    quantities = [2, 1, 1]
    unit_prices = [1250.0, 980.0, 45.0]
    for index, row in enumerate((2, 3, 4)):
        if price_formulas and row in price_formulas:
            unit_prices[index] = price_formulas[row][1]
    frame = pd.DataFrame({
        "Item Number": ["DAKE-75H", "DAKE-50H", "DAKE-PART-9"],
        "Description": [
            "Dake 75H hydraulic press",
            "Dake 50H hydraulic press",
            "Dake replacement die",
        ],
        "Quantity": quantities,
        "Unit Price": unit_prices,
        "Total": [
            quantity * price
            for quantity, price in zip(quantities, unit_prices)
        ],
        "Currency": ["CAD", "CAD", "CAD"],
        "__sheet_row": [2, 3, 4],
    })
    frame.to_parquet(entry.parquet_path, index=False)
    entry.entity_name = "Dake Machinery Rates"
    entry.dataset_name = "dake_machinery_rates"
    entry.file_name = "dake-machinery-rates.xlsx"
    entry.columns_json = {
        "columns": [
            {
                "name": column,
                "samples": [
                    value.item() if hasattr(value, "item") else value
                    for value in frame[column].head(2).tolist()
                ],
            }
            for column in frame.columns
        ],
        "coverage": {
            "known": True, "source_row_count": len(frame),
            "materialized_row_count": len(frame), "truncated": False,
        },
    }
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = entry.entity_name
    sheet["H1"] = 0.60
    for row, weight in ((2, 350), (3, 175), (4, 150)):
        sheet[f"G{row}"] = weight
        sheet[f"E{row}"] = f"=$H$1*G{row}"
        if price_formulas and row in price_formulas:
            sheet[f"D{row}"] = price_formulas[row][0]
    with BytesIO() as stream:
        workbook.save(stream)
        content = stream.getvalue()
    workbook.close()
    entry.source = "zoho_workdrive"
    entry.content_hash = hashlib.sha1(content).hexdigest()
    db = route_env["db"]
    db.query(IntegrationToken).one().provider = "zoho_workdrive"
    db.commit()
    monkeypatch.setattr(
        "core.pricing_calculation._download_workbook_bytes",
        AsyncMock(return_value=content))
    agent_id = _commercial_terms_agent(route_env)
    _journal_commercial_terms(route_env, agent_id, {
        "currency": {"value": "CAD"},
        "tax_basis": {"value": "none"},
    }, context={"customer": "Dake"})

    async def discovery(context, **kwargs):
        return {"proposal": {
            "proposal_kind": "evidence_read",
            "reason": "Read the selected Dake quote row.",
            "evidence_reads": [{
                "step_id": "source-1",
                "title": "Read quote data",
                "source_id": context["sources"][0]["source_id"],
            }],
        }, "source": "model", "errors": []}

    async def compact(_llm, *, response_model, **kwargs):
        return response_model.model_validate({
            "decision": "replan",
            "work_request": {
                "operation": "quote_calculation",
                "source_step_id": "source-1",
                "item_id": "Item Number",
                "quantity": "Quantity",
                "unit_price": "Unit Price",
                "currency": "CAD",
                "freight_ref": "freight",
                "tax_basis": "none",
            },
        })

    monkeypatch.setenv("ATOM_EMPLOYEE_PROVIDER_MODEL", "ollama:fixture")
    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", discovery)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm", lambda *_: object())
    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", compact)
    return {
        "entry": entry,
        "agent_id": agent_id,
        "content_hash": entry.content_hash,
    }


def test_dake_machinery_estimate_requires_guidance_then_reuses_on_repeat(
        route_env, tmp_path, monkeypatch):
    from decimal import Decimal

    from core.student_learning_service import get_agent_lessons
    from core.task_lifecycle import open_unresolved_questions

    setup = _dake_quote_world(route_env, tmp_path, monkeypatch)
    entry = setup["entry"]
    agent_id = setup["agent_id"]
    content_hash = setup["content_hash"]
    client = route_env["client"]
    lifecycle = route_env["lifecycle"]

    def start(row, category):
        payload = {
            "objective": "Quote the selected Dake machinery item",
            "agent_id": agent_id,
            "sources": [{
                "kind": "workbook",
                "dataset_name": entry.dataset_name,
                "sheet": entry.entity_name,
                "formula_column": "Total",
                "formula_row": row,
            }],
            "task_context": {
                "customer": "Dake",
                "formula_scope": {
                    "task": "quote", "category": category, "unit": "lb"},
            },
            "authorized_actions": ["retrieve", "calculate"],
            "use_model": True,
        }
        response = client.post("/api/assignments/from-objective", json=payload)
        assert response.status_code == 200, response.text
        result = response.json()
        record = lifecycle.get_task(result["run_id"])
        return {**record, "test_rounds": result["adaptive_rounds"]}

    def reviewed_formula_lessons():
        with route_env["factory"]() as fresh:
            return [
                item for item in get_agent_lessons(
                    fresh, agent_id, include_workspace=False,
                    include_context_bound=True)
                if (item.get("provenance") or {}).get("kind")
                == "reviewed_workbook_formula_v1"
            ]

    original = start(2, "machinery")
    source = original["assignment"]["steps"][0]
    proof = source["result"]["formula_proof"]
    assert source["status"] == "applied"
    assert proof["cell"] == f"{entry.entity_name}!E2"
    assert proof["formula"] == "=$H$1*G2"
    assert Decimal(proof["computation"]) == Decimal("210")
    assert proof["workbook_revision"] == content_hash
    original_row, = source["result"]["rows"]
    assert original_row["Item Number"] == "DAKE-75H"
    assert original_row["Currency"] == "CAD"
    assert original_row["Unit Price"] == 1250.0
    assert original_row["Quantity"] == 2

    question, = open_unresolved_questions(original)
    assert question["kind"] == "business_decision"
    assert question["concept"] == "quote_freight"
    assert question["decision_owner"] == "owner"
    assert question["inputs"] == {
        "answer_contract": "quote_freight_amount_v1"}
    assert "workbook formula" in question["question"]
    assert "approved amount and currency" in question["next_action"]
    assert "no authorized freight term" in question["reason"]
    assert original["assignment"]["status"] == "blocked"
    assert not any(
        item.get("fact_id") == "freight"
        for item in original["assignment"].get("facts") or [])
    assert not any(
        step.get("adapter") == "quote.calculate"
        for step in original["assignment"]["steps"])
    assert reviewed_formula_lessons() == []
    before = client.get(f"/api/assignments/{original['run_id']}")
    assert before.status_code == 200, before.text
    before_body = before.json()
    assert before_body["assignment"]["status"] == "blocked"
    assert not any(
        step.get("reviewed_freight")
        for step in before_body["assignment"]["steps"])
    assert not any(
        step.get("adapter") == "quote.calculate"
        for step in before_body["assignment"]["steps"])
    assert any(
        gap.get("concept") == "quote_freight"
        and gap.get("decision_owner") == "owner"
        for gap in before_body.get("open_gaps") or [])

    approval_request = {
        "source_step_id": source["step_id"],
        "task": "quote",
        "category": "machinery",
        "measurement_cell": "G2",
        "unit": "lb",
        "maximum": "500",
        "output_currency": "CAD",
        "output_role": "freight_amount",
        "freight_status": "estimate",
        "expected_task_version": original["task_version"],
    }
    response = client.post(
        f"/api/assignments/{original['run_id']}/formula-guidance",
        json=approval_request)
    assert response.status_code == 200, response.text
    approved = response.json()
    assert approved["status"] == "ok"
    lesson_id = approved["lesson_id"]
    assert lesson_id

    expected_ref = {
        "kind": "reviewed_workbook_formula_v1",
        "id": lesson_id,
        "lesson_revision": "1",
        "resource_id": entry.id,
        "source_version": content_hash,
        "step_id": source["step_id"],
        "freight_status": "estimate",
    }
    follow = approved["follow_through"]
    assert follow["status"] == "resolved"
    assert follow["question_id"] == question["question_id"]
    fact = follow["fact"]
    assert Decimal(fact["value"]) == Decimal("210.00")
    assert fact["validity"] == {"currency": "CAD"}
    assert fact["subject"] == {
        "workspace_id": "ws-1",
        "tenant_id": "tenant-1",
        "agent_id": agent_id,
    }
    source_ref, = fact["source_refs"]
    assert {key: source_ref.get(key) for key in expected_ref} == expected_ref
    assert source_ref["sha256"]
    assert follow["source_refs"] == [source_ref]
    receipt = approved["receipt"]
    assert receipt["kind"] == "formula_guidance_followthrough"
    assert receipt["lesson_id"] == lesson_id
    assert receipt["lesson_revision"] == "1"
    assert Decimal(receipt["value"]) == Decimal("210.00")
    assert receipt["currency"] == "CAD"
    assert receipt["source_run_id"] == original["run_id"]
    assert receipt["source_step_id"] == source["step_id"]
    assert receipt["resource_id"] == entry.id
    assert receipt["source_version"] == content_hash
    assert receipt["approved_by"] == "lead-1"
    assert receipt["source_refs"] == [source_ref]

    expected_reviewed = {
        "amount": "210.00",
        "currency": "CAD",
        "lesson_id": lesson_id,
        "lesson_revision": "1",
        "source_step_id": source["step_id"],
        "resource_id": str(entry.id),
        "workbook_revision": content_hash,
        "freight_status": "estimate",
    }
    original_after = lifecycle.get_task(original["run_id"])
    assert not open_unresolved_questions(original_after)
    assert original_after["assignment"]["status"] == "completed"
    assert original_after["assignment"]["provenance"]["formula_scope"] == {
        "task": "quote", "category": "machinery", "unit": "lb"}
    original_fact, = [
        item for item in original_after["assignment"].get("facts") or []
        if item.get("fact_id") == "freight"
    ]
    assert Decimal(original_fact["value"]) == Decimal("210.00")
    assert original_fact["validity"] == {"currency": "CAD"}
    assert original_fact["source_refs"] == [source_ref]
    original_quote, = [
        step for step in original_after["assignment"]["steps"]
        if step.get("adapter") == "quote.calculate"
    ]
    assert original_quote["status"] == "applied"
    assert original_quote["result"]["value"] == "2710.00"
    original_term = original_quote["inputs"]["term_receipt"]["freight"]
    assert Decimal(original_term["value"]) == Decimal("210.00")
    assert original_term["currency"] == "CAD"
    assert original_term["source"] == "fact"
    assert original_term["source_refs"] == [source_ref]
    assert original_quote["result"]["freight_guidance_receipt"] == {
        "amount": "210.00",
        "currency": "CAD",
        "lesson_id": lesson_id,
        "lesson_revision": "1",
        "source_step_id": source["step_id"],
        "resource_id": entry.id,
        "workbook_revision": content_hash,
        "freight_status": "estimate",
    }
    original_display = client.get(f"/api/assignments/{original['run_id']}")
    assert original_display.status_code == 200, original_display.text
    original_view = original_display.json()["assignment"]
    reviewed, = [
        item["reviewed_freight"] for item in original_view["steps"]
        if item.get("reviewed_freight")
    ]
    assert reviewed == expected_reviewed
    approved_reviewed, = [
        item["reviewed_freight"]
        for item in approved["assignment"]["assignment"]["steps"]
        if item.get("reviewed_freight")
    ]
    assert approved_reviewed == expected_reviewed
    original_source_view = next(
        step for step in original_view["steps"]
        if step.get("formula_proof"))
    assert original_source_view["formula_proof"]["cell"] == (
        f"{entry.entity_name}!E2")
    assert original_source_view["formula_proof"]["formula"] == "=$H$1*G2"
    assert original_source_view["formula_proof"]["workbook_revision"] == (
        content_hash)

    lessons = reviewed_formula_lessons()
    assert len(lessons) == 1
    lesson = lessons[0]
    assert lesson["id"] == lesson_id
    assert lesson["source"] == "teacher"
    assert lesson["teacher_agent_id"] == "human_supervisor"
    assert str(lesson["revision"]) == "1"
    assert lesson["context"] == {"task": "quote", "category": "machinery"}
    provenance = lesson["provenance"]
    assert provenance["kind"] == "reviewed_workbook_formula_v1"
    assert provenance["output_currency"] == "CAD"
    assert provenance["output_role"] == "freight_amount"
    assert provenance["freight_status"] == "estimate"
    assert provenance["actor_id"] == "lead-1"
    assert provenance["agent_id"] == agent_id
    assert provenance["workspace_id"] == "ws-1"
    assert provenance["tenant_id"] == "tenant-1"
    assert provenance["source_run_id"] == original["run_id"]
    assert provenance["source_step_id"] == source["step_id"]
    assert provenance["resource_id"] == entry.id
    assert provenance["source_version"] == content_hash
    guidance = provenance["guidance"]
    assert guidance["resource_id"] == entry.id
    assert guidance["revision"] == content_hash
    assert guidance["task"] == "quote"
    assert guidance["category"] == "machinery"
    assert guidance["unit"] == "lb"
    assert guidance["sheet"] == entry.entity_name
    assert guidance["maximum"] == "500"
    assert guidance["measurement_column"] == "G"
    assert guidance["cell"] == "E2"
    assert guidance["formula"] == "=$H$1*G2"
    assert set(guidance["fixed_reference_values"]) == {"H1"}
    assert Decimal(guidance["fixed_reference_values"]["H1"]) == Decimal("0.60")

    from api.agent_maturity_routes import router as maturity_router

    client.app.include_router(maturity_router)
    route_lessons = client.get(f"/api/maturity/agents/{agent_id}/lessons")
    assert route_lessons.status_code == 200, route_lessons.text
    route_lesson = next(
        item for item in route_lessons.json()["lessons"]
        if item["id"] == lesson_id)
    assert route_lesson["context"] == {
        "task": "quote", "category": "machinery"}
    assert route_lesson["source"] == "teacher"
    assert route_lesson["topic"] == "formula_guidance"
    assert str(route_lesson["revision"]) == "1"
    assert route_lesson["workspace_id"] == "ws-1"

    repeat = start(3, "machinery")
    assert not open_unresolved_questions(repeat)
    assert repeat["assignment"]["status"] == "completed"
    assert repeat["assignment"]["provenance"]["formula_scope"] == {
        "task": "quote", "category": "machinery", "unit": "lb"}
    repeat_source = repeat["assignment"]["steps"][0]
    repeat_proof = repeat_source["result"]["formula_proof"]
    assert repeat_proof["cell"] == f"{entry.entity_name}!E3"
    assert repeat_proof["formula"] == "=$H$1*G3"
    assert Decimal(repeat_proof["computation"]) == Decimal("105")
    assert repeat_proof["workbook_revision"] == content_hash
    repeat_row, = repeat_source["result"]["rows"]
    assert repeat_row["Item Number"] == "DAKE-50H"
    assert repeat_row["Currency"] == "CAD"
    assert repeat_row["Unit Price"] == 980.0
    assert repeat_row["Quantity"] == 1
    repeat_quotes = [
        step for step in repeat["assignment"]["steps"]
        if step.get("adapter") == "quote.calculate"
    ]
    assert len(repeat_quotes) == 1, repeat["test_rounds"]
    repeat_quote = repeat_quotes[0]
    assert repeat_quote["status"] == "applied"
    assert repeat_quote["result"]["value"] == "1085.00"
    repeat_fact, = [
        item for item in repeat["assignment"].get("facts") or []
        if item.get("fact_id") == "freight"
    ]
    assert Decimal(repeat_fact["value"]) == Decimal("105.00")
    assert repeat_fact["validity"] == {"currency": "CAD"}
    assert repeat_fact["subject"] == {
        "workspace_id": "ws-1",
        "tenant_id": "tenant-1",
        "agent_id": agent_id,
    }
    repeat_ref, = repeat_fact["source_refs"]
    assert {
        key: repeat_ref.get(key) for key in expected_ref} == expected_ref
    assert repeat_ref["sha256"]
    assert repeat_ref["sha256"] != source_ref["sha256"]
    repeat_freight = repeat_quote["inputs"]["term_receipt"]["freight"]
    assert Decimal(repeat_freight["value"]) == Decimal("105.00")
    assert repeat_freight["currency"] == "CAD"
    assert repeat_freight["source"] == "fact"
    assert repeat_freight["source_refs"] == [repeat_ref]
    repeat_receipt = repeat_quote["result"]["freight_guidance_receipt"]
    assert repeat_receipt == {
        "amount": "105.00",
        "currency": "CAD",
        "lesson_id": lesson_id,
        "lesson_revision": "1",
        "source_step_id": source["step_id"],
        "resource_id": entry.id,
        "workbook_revision": content_hash,
        "freight_status": "estimate",
    }
    repeat_display = client.get(f"/api/assignments/{repeat['run_id']}")
    assert repeat_display.status_code == 200, repeat_display.text
    repeat_view = repeat_display.json()["assignment"]
    repeat_reviewed, = [
        item["reviewed_freight"] for item in repeat_view["steps"]
        if item.get("reviewed_freight")
    ]
    assert repeat_reviewed == {
        **expected_reviewed,
        "amount": "105.00",
    }
    repeat_source_view = next(
        step for step in repeat_view["steps"]
        if step.get("formula_proof"))
    assert repeat_source_view["formula_proof"]["cell"] == (
        f"{entry.entity_name}!E3")
    assert repeat_source_view["formula_proof"]["formula"] == "=$H$1*G3"
    assert repeat_source_view["formula_proof"]["workbook_revision"] == (
        content_hash)

    parts = start(4, "parts")
    parts_question, = open_unresolved_questions(parts)
    assert parts_question["concept"] == "quote_freight"
    assert parts_question["decision_owner"] == "owner"
    assert "workbook formula" in parts_question["question"]
    assert parts["assignment"]["status"] == "blocked"
    assert not any(
        item.get("fact_id") == "freight"
        for item in parts["assignment"].get("facts") or [])
    assert not any(
        step.get("adapter") == "quote.calculate"
        for step in parts["assignment"]["steps"])
    parts_display = client.get(f"/api/assignments/{parts['run_id']}")
    assert parts_display.status_code == 200, parts_display.text
    parts_view = parts_display.json()
    assert not any(
        step.get("reviewed_freight")
        for step in parts_view["assignment"]["steps"])
    assert any(
        gap.get("concept") == "quote_freight"
        and gap.get("decision_owner") == "owner"
        for gap in parts_view.get("open_gaps") or [])
    assert route_env["calls"]["send"] == 0


def _quantity_review_setup(route_env, tmp_path, monkeypatch, *, catalog=False):
    """Create one applied workbook formula row and its supervisor approval."""
    from decimal import Decimal

    from openpyxl import Workbook

    from core.assignment_planner import plan_assignment
    from core.models import AgentRegistry

    async def ignore_learning(*args, **kwargs):
        pass

    monkeypatch.setattr(
        "core.goals.goal_run_learning.record_run_outcome", ignore_learning)
    db = route_env["db"]
    lead = route_env["users"]["lead"]
    agent = AgentRegistry(
        id="quantity-trainee", name="Quantity trainee", status="student",
        category="operations", module_path="test", class_name="Trainee",
        workspace_id=lead.workspace_id, tenant_id=lead.tenant_id,
        configuration={},
    )
    db.add(agent)
    db.commit()

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Inventory"
    sheet.append(["Item", "Weight", "Reorder"])
    sheet.append(["SKU-1", 12, "=$F$4*B2"])
    sheet.append(["SKU-2", 15, "=$F$4*B3"])
    sheet["F4"] = 3
    path = tmp_path / "inventory.xlsx"
    workbook.save(path)
    workbook.close()
    if catalog:
        from hashlib import sha1
        from unittest.mock import AsyncMock

        import pandas as pd

        from core.models import IntegrationToken
        from tests.test_assignment_routes import _scotch_catalog

        entry = _scotch_catalog(route_env, tmp_path, monkeypatch)
        frame = pd.DataFrame({
            "Item": ["SKU-1", "SKU-2"], "Weight": [12, 15],
            "Reorder": [36, 45], "__sheet_row": [2, 3],
        })
        frame.to_parquet(entry.parquet_path, index=False)
        entry.source = "zoho_workdrive"
        entry.entity_name = "Inventory"
        entry.dataset_name = "reviewed_inventory"
        entry.file_name = "inventory.xlsx"
        entry.content_hash = sha1(path.read_bytes()).hexdigest()
        entry.row_count = len(frame)
        entry.column_count = len(frame.columns)
        entry.columns_json = {
            "columns": [{"name": column} for column in frame.columns],
            "coverage": {"known": True, "source_row_count": 2,
                         "materialized_row_count": 2, "truncated": False},
        }
        token = db.query(IntegrationToken).filter_by(
            user_id=lead.id, provider="onedrive").one()
        token.provider = "zoho_workdrive"
        db.commit()
        monkeypatch.setattr(
            "core.pricing_calculation._download_workbook_bytes",
            AsyncMock(return_value=path.read_bytes()))
        source = resolve_assignment_source(db, lead, {
            "dataset_name": entry.dataset_name,
            "formula_column": "Reorder",
            "formula_row": 2,
        })
    else:
        source = resolve_assignment_source(
            db, lead, {"kind": "workbook", "path": str(path)}, allow_internal=True)
        source.update(
            sheet=sheet.title, formula_column="Reorder",
            filters=[{"column": "Item", "value": "SKU-1"}])
    scope = {
        "task": "inventory_replenishment",
        "category": "stock",
        "unit": "kg",
    }
    objective = "Review the workbook reorder formula"
    plan = plan_assignment(
        objective=objective,
        sources=[source],
        authorized_actions=["retrieve", "calculate"],
        employee_id=lead.id,
        workspace_id=lead.workspace_id,
        tenant_id=lead.tenant_id,
        agent_id=agent.id,
        provenance={
            "agent_id": agent.id,
            "requester_id": lead.id,
            "started_from": "employee_objective",
            "formula_scope": scope,
        },
    )
    executor = route_env["executor"]
    created = executor.create_assignment(
        "quantity-review", objective, assignment=plan)
    run_id = created["run_id"]
    _run(executor.execute(run_id))
    record = route_env["lifecycle"].get_task(run_id)
    step = record["assignment"]["steps"][0]
    assert step["status"] == "applied"
    assert Decimal(step["result"]["formula_proof"]["computation"]) == Decimal(
        "36")
    binding = dict(step["inputs"]["resource_binding"])
    request = {
        "source_step_id": step["step_id"],
        "task": scope["task"],
        "category": scope["category"],
        "measurement_cell": "B2",
        "unit": scope["unit"],
        "maximum": "500",
        "output_role": "replenishment_quantity",
        "output_unit": "each",
        "expected_task_version": record["task_version"],
    }
    route_env["current"]["user"] = lead
    approved = route_env["client"].post(
        f"/api/assignments/{run_id}/formula-guidance", json=request)
    assert approved.status_code == 200, approved.text
    return {
        "run_id": run_id,
        "record": record,
        "agent_id": agent.id,
        "source": source,
        "path": path,
        "scope": scope,
        "lesson_id": approved.json()["lesson_id"],
        "approval_request": request,
    }


def _quantity_plan(route_env, setup, *, output_unit="each"):
    from core.assignment_planner import plan_assignment

    lead = route_env["users"]["lead"]
    return plan_assignment(
        objective="Apply the reviewed reorder quantity",
        sources=[dict(setup["source"])],
        calculation={
            "reviewed_quantity": {
                "source_step_id": "source-1",
                "output_role": "replenishment_quantity",
                "output_unit": output_unit,
            },
        },
        authorized_actions=["retrieve", "calculate"],
        employee_id=lead.id,
        workspace_id=lead.workspace_id,
        tenant_id=lead.tenant_id,
        agent_id=setup["agent_id"],
        provenance={
            "agent_id": setup["agent_id"],
            "requester_id": lead.id,
            "started_from": "employee_objective",
            "formula_scope": setup["scope"],
        },
    )


def _run_quantity_plan(route_env, plan, name):
    executor = route_env["executor"]
    created = executor.create_assignment(
        name, plan["objective"], assignment=plan)
    run_id = created["run_id"]
    _run(executor.execute(run_id))
    return run_id, route_env["lifecycle"].get_task(run_id)


def _calculation_step(record):
    return next(
        step for step in record["assignment"]["steps"]
        if step["adapter"] == "formula.calculate")


def test_reviewed_quantity_uses_typed_request_and_bounded_projection(
        route_env, tmp_path, monkeypatch):
    from decimal import Decimal

    setup = _quantity_review_setup(route_env, tmp_path, monkeypatch, catalog=True)
    lead = route_env["users"]["lead"]
    route_env["current"]["user"] = lead
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Apply the reviewed reorder quantity",
        "employee_id": lead.id,
        "agent_id": setup["agent_id"],
        # The launch names the same authorized source reference the approved
        # formula row was read from; the route re-resolves it and remains the
        # binding authority. It never treats a caller resource_binding as one.
        "sources": [{
            "dataset_name": "reviewed_inventory",
            "formula_column": "Reorder",
            "formula_row": 3,
            "filters": [{"column": "Item", "value": "SKU-2"}],
        }],
        "calculation": {
            "reviewed_quantity": {
                "source_step_id": "source-1",
                "output_role": "replenishment_quantity",
                "output_unit": "each",
            },
        },
        "task_context": {"formula_scope": dict(setup["scope"])},
        "authorized_actions": ["retrieve", "calculate"],
        "deliverables": [{
            "kind": "document",
            "description": "Reviewed reorder quantity",
            "content": "The reviewed reorder quantity is applied.",
        }],
    })
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    record = route_env["lifecycle"].get_task(run_id)
    stored_scope = record["assignment"]["provenance"]["formula_scope"]
    assert {key: stored_scope.get(key)
            for key in ("task", "category", "unit")} == setup["scope"]
    calculation = _calculation_step(record)
    assert calculation["status"] == "applied"
    assert Decimal(calculation["result"]["value"]) == Decimal("45")
    assert calculation["result"]["unit"] == "each"
    assert calculation["result"]["reviewed_quantity_receipt"]["lesson_id"] == (
        setup["lesson_id"])
    quantity = calculation["result"]["value"]

    detail = route_env["client"].get(f"/api/assignments/{run_id}")
    assert detail.status_code == 200, detail.text
    projected = next(
        item["reviewed_quantity"]
        for item in detail.json()["assignment"]["steps"]
        if item.get("reviewed_quantity")
    )
    assert projected == {
        "lesson_id": setup["lesson_id"],
        "lesson_revision": "1",
        "source_step_id": "source-1",
        "resource_id": setup["source"]["resource_id"],
        "workbook_revision": setup["source"]["source_version"],
        "quantity": quantity,
        "unit": "each",
        "proof_sha256": calculation["result"][
            "reviewed_quantity_receipt"]["proof_sha256"],
    }
    assert route_env["calls"]["send"] == 0


@pytest.mark.parametrize("scope_matches", [True, False])
def test_reviewed_quantity_work_request_routes_through_objective(
        route_env, tmp_path, monkeypatch, scope_matches):
    from decimal import Decimal

    setup = _quantity_review_setup(
        route_env, tmp_path, monkeypatch, catalog=True)
    route_env["current"]["user"] = route_env["users"]["lead"]

    async def discovery(context, **kwargs):
        return {"proposal": {
            "proposal_kind": "evidence_read",
            "reason": "Read the selected inventory row.",
            "evidence_reads": [{
                "step_id": "source-1",
                "title": "Read inventory data",
                "source_id": context["sources"][0]["source_id"],
            }],
        }, "source": "model", "errors": []}

    async def compact(_llm, *, response_model, **kwargs):
        return response_model.model_validate({
            "decision": "replan",
            "work_request": {
                "operation": "reviewed_quantity_calculation",
                "source_step_id": "source-1",
            },
        })

    monkeypatch.setenv("ATOM_EMPLOYEE_PROVIDER_MODEL", "ollama:fixture")
    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", discovery)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm", lambda *_: object())
    monkeypatch.setattr(
        "core.llm.pinned_planning.pinned_structured_call", compact)
    scope = dict(setup["scope"])
    if not scope_matches:
        scope["category"] = "unreviewed spare parts"
    client = route_env["client"]
    response = client.post("/api/assignments/from-objective", json={
        "objective": "Apply the reviewed reorder quantity",
        "agent_id": setup["agent_id"],
        "sources": [{
            "dataset_name": "reviewed_inventory",
            "formula_column": "Reorder",
            "formula_row": 3,
            "filters": [{"column": "Item", "value": "SKU-2"}],
        }],
        "task_context": {
            "formula_scope": scope,
        },
        "authorized_actions": ["retrieve", "calculate"],
        "use_model": True,
    })
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    record = route_env["lifecycle"].get_task(run_id)
    stored_scope = record["assignment"]["provenance"]["formula_scope"]
    assert {key: stored_scope.get(key)
            for key in ("task", "category", "unit")} == scope
    steps = record["assignment"]["steps"]
    source_step = next(step for step in steps if step["step_id"] == "source-1")
    assert source_step["status"] == "applied"
    assert source_step["result"]["formula_proof"]
    calculations = [
        step for step in steps if step["adapter"] == "formula.calculate"
    ]
    if not scope_matches:
        from core.employee_work_compiler import (
            WorkRequestCompileError,
            compile_work_request_patch,
        )
        assert not calculations
        with pytest.raises(WorkRequestCompileError, match="no unique current"):
            compile_work_request_patch({
                "operation": "reviewed_quantity_calculation",
                "source_step_id": "source-1",
            }, record["assignment"])
        assert route_env["calls"]["send"] == 0
        return
    assert len(calculations) == 1, "Expected one calculation after verified source read"
    calculation = calculations[0]
    assert calculation["status"] == "applied"
    assert Decimal(calculation["result"]["value"]) == Decimal("45")
    assert calculation["result"]["unit"] == "each"
    receipt = calculation["result"]["reviewed_quantity_receipt"]
    assert receipt["lesson_id"] == setup["lesson_id"]
    detail = client.get(f"/api/assignments/{run_id}")
    assert detail.status_code == 200, detail.text
    projected = next(
        item["reviewed_quantity"]
        for item in detail.json()["assignment"]["steps"]
        if item.get("reviewed_quantity")
    )
    assert projected == {
        "lesson_id": setup["lesson_id"],
        "lesson_revision": "1",
        "source_step_id": "source-1",
        "resource_id": setup["source"]["resource_id"],
        "workbook_revision": setup["source"]["source_version"],
        "quantity": calculation["result"]["value"],
        "unit": "each",
        "proof_sha256": receipt["proof_sha256"],
    }
    assert route_env["calls"]["send"] == 0


@pytest.mark.parametrize(
    ("computation", "expected_applied"),
    [("-12", False), ("0", True), ("3.6", True)],
)
def test_reviewed_quantity_rejects_negative_but_keeps_zero_and_fractional(
        route_env, tmp_path, monkeypatch, computation, expected_applied):
    from decimal import Decimal

    from core.task_lifecycle import open_unresolved_questions

    setup = _quantity_review_setup(route_env, tmp_path, monkeypatch)
    monkeypatch.setattr(
        "core.reviewed_formula_terms.evaluate_guidance",
        lambda *args, **kwargs: computation,
    )
    plan = _quantity_plan(route_env, setup)
    run_id, record = _run_quantity_plan(
        route_env, plan, f"quantity-result-{computation}")
    calculation = _calculation_step(record)
    if expected_applied:
        assert calculation["status"] == "applied"
        assert Decimal(calculation["result"]["value"]) == Decimal(computation)
        assert calculation["result"]["unit"] == "each"
        return
    assert calculation["status"] == "waiting"
    question, = open_unresolved_questions(record)
    assert question["concept"] == "reviewed_quantity"
    assert not any(
        step.get("reviewed_quantity")
        for step in route_env["executor"].status(
            run_id)["assignment"]["steps"]
    )


def test_reviewed_quantity_rejects_output_unit_mismatch(
        route_env, tmp_path, monkeypatch):
    from core.task_lifecycle import open_unresolved_questions

    setup = _quantity_review_setup(route_env, tmp_path, monkeypatch)
    plan = _quantity_plan(route_env, setup, output_unit="cases")
    run_id, record = _run_quantity_plan(
        route_env, plan, "quantity-unit-mismatch")
    calculation = _calculation_step(record)
    assert calculation["status"] == "waiting"
    question, = open_unresolved_questions(record)
    assert question["concept"] == "reviewed_quantity"
    assert "exact output unit" in question["reason"]
    assert not any(
        step.get("reviewed_quantity")
        for step in route_env["executor"].status(
            run_id)["assignment"]["steps"]
    )


def test_reviewed_quantity_rejects_changed_source(
        route_env, tmp_path, monkeypatch):
    from openpyxl import load_workbook

    from core.task_lifecycle import open_unresolved_questions

    setup = _quantity_review_setup(route_env, tmp_path, monkeypatch)
    workbook = load_workbook(setup["path"])
    workbook["Inventory"]["F4"] = 4
    workbook.save(setup["path"])
    workbook.close()

    plan = _quantity_plan(route_env, setup)
    _run_id, record = _run_quantity_plan(
        route_env, plan, "quantity-stale-source")
    calculation = _calculation_step(record)
    assert calculation["status"] == "pending"
    assert not calculation.get("result")
    source = next(step for step in record["assignment"]["steps"]
                  if step["step_id"] == "source-1")
    assert source["status"] == "waiting"
    question, = open_unresolved_questions(record)
    assert question["step_id"] == "source-1"
    assert question["concept"] == "source_access"
    assert question["reason"].startswith("stale_source_version:")
    assert route_env["calls"]["send"] == 0


def test_reviewed_quantity_correction_requires_a_renewed_approval(
        route_env, tmp_path, monkeypatch):
    from core.student_learning_service import update_teaching_point
    from core.task_lifecycle import open_unresolved_questions

    setup = _quantity_review_setup(route_env, tmp_path, monkeypatch)
    correction = update_teaching_point(
        route_env["db"], setup["agent_id"], setup["lesson_id"],
        text="Withdraw this reorder quantity pending a new workbook review.")
    assert correction["status"] == "ok"

    plan = _quantity_plan(route_env, setup)
    _run_id, record = _run_quantity_plan(
        route_env, plan, "quantity-corrected-lesson")
    question, = open_unresolved_questions(record)
    assert question["concept"] == "reviewed_quantity"

    renewed = route_env["client"].post(
        f"/api/assignments/{setup['run_id']}/formula-guidance",
        json=setup["approval_request"])
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["lesson_id"] != setup["lesson_id"]

    renewed_plan = _quantity_plan(route_env, setup)
    _run_id, record = _run_quantity_plan(
        route_env, renewed_plan, "quantity-renewed-lesson")
    calculation = _calculation_step(record)
    assert calculation["status"] == "applied"
    assert calculation["result"]["reviewed_quantity_receipt"]["lesson_id"] == (
        renewed.json()["lesson_id"])


_LEGACY_FREIGHT_RECEIPT = {
    "lesson_id": "mentor-lesson-1",
    "lesson_revision": "1",
    "source_step_id": "source-1",
    "resource_id": "workbook-1",
    "workbook_revision": "revision-1",
    "amount": "99.00",
    "currency": "USD",
}


def _freight_guidance_step(receipt):
    return {
        "adapter": "quote.calculate",
        "status": "applied",
        "result": {"freight_guidance_receipt": receipt},
    }


def test_projected_reviewed_freight_keeps_legacy_shape():
    from core.assignment_plan import _projected_reviewed_freight

    assert _projected_reviewed_freight(
        _freight_guidance_step(dict(_LEGACY_FREIGHT_RECEIPT))
    ) == _LEGACY_FREIGHT_RECEIPT


@pytest.mark.parametrize("decision", ["included", "separate"])
def test_projected_reviewed_freight_projects_overlap_guidance(decision):
    from core.assignment_plan import _projected_reviewed_freight

    receipt = {
        **_LEGACY_FREIGHT_RECEIPT,
        "freight_status": "estimate",
        "decision": decision,
        "actor": "reviewer-1",
        "question_id": "q-overlap",
        "price_cell": "Prices!B7",
        "freight_cell": "Shipping!C2",
        "original_amount": "99.00",
        "amount_added": "0.00",
    }
    assert _projected_reviewed_freight(_freight_guidance_step(receipt)) == receipt


def test_projected_reviewed_freight_omits_malformed_optional_guidance():
    from core.assignment_plan import _projected_reviewed_freight

    receipt = {
        **_LEGACY_FREIGHT_RECEIPT,
        "decision": "maybe",
        "actor": "   ",
        "question_id": 7,
        "price_cell": None,
        "freight_cell": "",
        "original_amount": ["99.00"],
        "amount_added": {"value": "0.00"},
    }
    assert _projected_reviewed_freight(
        _freight_guidance_step(receipt)
    ) == _LEGACY_FREIGHT_RECEIPT


_MANUAL_FREIGHT_RECEIPT = {
    "manual": True,
    "amount": "42.50",
    "currency": "CAD",
    "source_step_id": "source-1",
    "resource_id": "workbook-1",
    "workbook_revision": "revision-1",
    "actor": "operator-1",
    "question_id": "q-manual",
    "price_cell": "Prices!B7",
    "freight_cell": "Shipping!C2",
    "original_amount": "99.00",
    "amount_added": "0.00",
    "decision": "separate",
}


@pytest.mark.parametrize("decision", ["included", "separate"])
def test_projected_manual_freight_projects_complete_contract(decision):
    from core.assignment_plan import _projected_manual_freight

    receipt = {**_MANUAL_FREIGHT_RECEIPT, "decision": decision}
    assert _projected_manual_freight(
        _freight_guidance_step(receipt)
    ) == receipt
    assert receipt["amount_added"] == "0.00"


@pytest.mark.parametrize("field", sorted(_MANUAL_FREIGHT_RECEIPT))
def test_projected_manual_freight_skips_incomplete_receipts(field):
    from core.assignment_plan import _projected_manual_freight

    receipt = dict(_MANUAL_FREIGHT_RECEIPT)
    receipt.pop(field)
    assert _projected_manual_freight(_freight_guidance_step(receipt)) is None


@pytest.mark.parametrize("overrides", [
    {"manual": False},
    {"manual": "true"},
    {"manual": 1},
    {"decision": "maybe"},
    {"decision": None},
    {"decision": " separate"},
    {"amount": "   "},
    {"currency": 124},
    {"actor": ""},
    {"question_id": 7},
    {"price_cell": None},
    {"freight_cell": ["Shipping!C2"]},
    {"original_amount": ""},
    {"amount_added": {"value": "0.00"}},
    {"lesson_id": "mentor-lesson-1"},
    {"lesson_ids": ["mentor-lesson-1"]},
    {"lesson_ids": []},
    {"lesson_note": ""},
    {"lesson_revision": "1"},
])
def test_projected_manual_freight_skips_malformed_or_lesson_linked(
        overrides):
    from core.assignment_plan import _projected_manual_freight

    receipt = {**_MANUAL_FREIGHT_RECEIPT, **overrides}
    assert _projected_manual_freight(_freight_guidance_step(receipt)) is None


@pytest.mark.parametrize("empty_lesson_fields", [
    {"lesson_id": ""},
    {"lesson_revision": ""},
    {"lesson_id": "", "lesson_revision": ""},
])
def test_projected_manual_freight_accepts_but_never_exposes_empty_lesson_fields(
        empty_lesson_fields):
    from core.assignment_plan import _projected_manual_freight, assignment_projection

    receipt = {**_MANUAL_FREIGHT_RECEIPT, **empty_lesson_fields}
    step = _freight_guidance_step(receipt)
    projected = _projected_manual_freight(step)
    assert projected == _MANUAL_FREIGHT_RECEIPT
    assert not any(key.startswith("lesson_") for key in projected)
    view, = assignment_projection(
        {"steps": [{"step_id": "quote-1", **step}]})["steps"]
    assert view["manual_freight"] == _MANUAL_FREIGHT_RECEIPT
    assert not any(key.startswith("lesson_") for key in view["manual_freight"])


@pytest.mark.parametrize("step_overrides", [
    {"status": "waiting"},
    {"adapter": "formula.calculate"},
    {"result": None},
])
def test_projected_manual_freight_requires_applied_quote(step_overrides):
    from core.assignment_plan import _projected_manual_freight

    step = {**_freight_guidance_step(dict(_MANUAL_FREIGHT_RECEIPT)),
            **step_overrides}
    assert _projected_manual_freight(step) is None


def test_projection_separates_manual_and_reviewed_freight():
    from core.assignment_plan import assignment_projection

    reviewed_receipt = dict(_LEGACY_FREIGHT_RECEIPT)
    manual_receipt = dict(_MANUAL_FREIGHT_RECEIPT)
    assignment = {"steps": [
        {"step_id": "reviewed-1",
         **_freight_guidance_step(reviewed_receipt)},
        {"step_id": "manual-1",
         **_freight_guidance_step(manual_receipt)},
    ]}
    reviewed_step, manual_step = assignment_projection(assignment)["steps"]
    assert reviewed_step["reviewed_freight"] == reviewed_receipt
    assert "manual_freight" not in reviewed_step
    assert manual_step["manual_freight"] == manual_receipt
    assert "reviewed_freight" not in manual_step


def test_manual_receipt_with_reviewed_fields_is_never_reviewed():
    from core.assignment_plan import (
        _projected_manual_freight,
        _projected_reviewed_freight,
        assignment_projection,
    )

    receipt = {
        **_LEGACY_FREIGHT_RECEIPT,
        **_MANUAL_FREIGHT_RECEIPT,
    }
    step = _freight_guidance_step(receipt)
    assert _projected_reviewed_freight(step) is None
    assert _projected_manual_freight(step) is None
    view, = assignment_projection(
        {"steps": [{"step_id": "quote-1", **step}]})["steps"]
    assert "reviewed_freight" not in view
    assert "manual_freight" not in view


def test_methodless_calculation_still_fails(route_env, tmp_path, monkeypatch):
    from core.assignment_planner import AssignmentPlanError, plan_assignment

    setup = _quantity_review_setup(route_env, tmp_path, monkeypatch)
    lead = route_env["users"]["lead"]
    try:
        plan_assignment(
            objective="Calculate without a method",
            sources=[dict(setup["source"])],
            calculation={"bindings": {"amount": "1"}},
            authorized_actions=["retrieve", "calculate"],
            employee_id=lead.id,
            workspace_id=lead.workspace_id,
            tenant_id=lead.tenant_id,
            agent_id=setup["agent_id"],
            provenance={
                "agent_id": setup["agent_id"],
                "requester_id": lead.id,
                "started_from": "employee_objective",
                "formula_scope": setup["scope"],
            },
        )
    except AssignmentPlanError as exc:
        assert "calculation requires" in str(exc)
    else:
        raise AssertionError("a methodless calculation was planned")


def test_single_quote_item_formula_column_preserves_mentor_scope_and_freight(
        route_env, tmp_path, monkeypatch):
    from decimal import Decimal

    from core.task_lifecycle import open_unresolved_questions

    setup = _dake_quote_world(route_env, tmp_path, monkeypatch)
    entry = setup["entry"]
    agent_id = setup["agent_id"]
    content_hash = setup["content_hash"]
    client = route_env["client"]
    lifecycle = route_env["lifecycle"]
    response = client.post("/api/assignments/from-objective", json={
        "objective": "Quote the selected Dake machinery item",
        "agent_id": agent_id,
        "sources": [{
            "kind": "workbook",
            "dataset_name": entry.dataset_name,
            "sheet": entry.entity_name,
            "formula_column": "Total",
        }],
        "quote_lines": [{
            "item_id": "DAKE-50H",
            "quantity": "1", "unit": "each",
            "price_basis": "list", "pack_size": 1,
            "currency": "CAD",
        }],
        "quote_item_column": "Item Number",
        "task_context": {
            "customer": "Dake",
            "formula_scope": {
                "task": "quote", "category": "machinery", "unit": "lb"},
        },
        "authorized_actions": ["retrieve", "calculate"],
        "use_model": True,
    })
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    original = lifecycle.get_task(run_id)
    source = original["assignment"]["steps"][0]
    assert source["adapter"] == "dataset.read"
    assert source["status"] == "applied", source
    assert source["inputs"]["formula_column"] == "Total"
    assert source["inputs"]["formula_row_from_quote_item"] is True
    assert "formula_row" not in source["inputs"]
    assert source["inputs"]["filters"] == [{
        "column": "Item Number", "operator": "in", "value": ["DAKE-50H"],
    }]
    proof = source["result"]["formula_proof"]
    assert proof["cell"] == f"{entry.entity_name}!E3"
    assert proof["formula"] == "=$H$1*G3"
    assert Decimal(proof["computation"]) == Decimal("105")
    assert proof["workbook_revision"] == content_hash
    row, = source["result"]["rows"]
    assert row["Item Number"] == "DAKE-50H"
    assert row["__sheet_row"] == 3
    provenance = original["assignment"]["provenance"]
    assert provenance["formula_scope"] == {
        "task": "quote", "category": "machinery", "unit": "lb"}
    assert provenance["quote_item_formula"]["item_id"] == "DAKE-50H"
    assert provenance["quote_item_formula"]["formula_column"] == "Total"
    questions = [
        item for item in open_unresolved_questions(original)
        if item.get("concept") == "quote_freight"]
    assert len(questions) == 1, questions
    question = questions[0]
    approval_request = {
        "source_step_id": source["step_id"],
        "task": "quote",
        "category": "machinery",
        "measurement_cell": "G3",
        "unit": "lb",
        "maximum": "500",
        "output_currency": "CAD",
        "output_role": "freight_amount",
        "freight_status": "estimate",
        "expected_task_version": original["task_version"],
    }
    approved = client.post(
        f"/api/assignments/{run_id}/formula-guidance", json=approval_request)
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["follow_through"]["status"] == "resolved", body
    assert body["follow_through"]["question_id"] == question["question_id"]
    fact = body["follow_through"]["fact"]
    assert Decimal(fact["value"]) == Decimal("105.00")
    assert fact["validity"] == {"currency": "CAD"}
    source_ref, = fact["source_refs"]
    assert source_ref["resource_id"] == entry.id
    assert source_ref["source_version"] == content_hash
    assert source_ref["step_id"] == source["step_id"]
    assert source_ref["kind"] == "reviewed_workbook_formula_v1"
    after = lifecycle.get_task(run_id)
    assert [
        item for item in open_unresolved_questions(after)
        if item.get("concept") == "quote_freight"
    ] == []
    quote = next((
        step for step in after["assignment"]["steps"]
        if step.get("adapter") == "quote.calculate"), None)
    if quote is not None and quote.get("status") == "applied":
        assert quote["result"]["value"] == "1085.00"
    assert route_env["calls"]["send"] == 0


@pytest.mark.parametrize("source_change", ["removed", "changed"])
def test_uploaded_workbook_formula_rechecks_original_source(
        route_env, tmp_path, monkeypatch, source_change):
    from decimal import Decimal
    from hashlib import sha1

    from openpyxl import Workbook

    from core.assignment_formula_evidence import (
        FormulaEvidenceError,
        connected_workbook_formula_evidence,
    )
    from core.assignment_resources import resolve_assignment_source
    from core.models import IngestedDocument
    from tests.test_assignment_routes import _scotch_catalog

    entry = _scotch_catalog(route_env, tmp_path, monkeypatch)
    db = route_env["db"]
    lead = route_env["users"]["lead"]
    upload_root = tmp_path / "uploads"
    upload_root.mkdir()
    original = upload_root / "uploaded-formula.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Prices"
    sheet.append(["Item Number", "Quantity", "Unit Price"])
    sheet.append(["SC-1", 2, "=B2*18"])
    workbook.save(original)
    db.add(IngestedDocument(
        id=original.stem, workspace_id=entry.workspace_id,
        tenant_id=entry.tenant_id, file_name=original.name,
        file_path=str(original), file_type="xlsx", integration_id="manual_upload",
        external_id=original.stem, freshness_status="fresh",
    ))
    entry.source = "upload"
    entry.source_document_id = original.stem
    entry.file_name = original.name
    entry.entity_name = sheet.title
    entry.content_hash = sha1(original.read_bytes()).hexdigest()
    db.commit()
    source = resolve_assignment_source(db, lead, {
        "kind": "workbook", "dataset_name": entry.dataset_name,
        "sheet": sheet.title, "source_version": entry.content_hash,
    })
    context = {"workspace_id": entry.workspace_id, "tenant_id": entry.tenant_id}
    proof = _run(connected_workbook_formula_evidence(source, 2, 3, context=context))
    assert proof["cell"] == "Prices!C2"
    assert Decimal(proof["computation"]) == Decimal("36")
    assert proof["workbook_revision"] == entry.content_hash

    if source_change == "removed":
        db.get(IngestedDocument, original.stem).freshness_status = "removed"
        db.commit()
    else:
        sheet["C2"] = "=B2*19"
        workbook.save(original)
    with pytest.raises(FormulaEvidenceError):
        _run(connected_workbook_formula_evidence(source, 2, 3, context=context))


def _same_row_formula_fingerprint(formula, cell):
    import re

    from openpyxl.formula.translate import Translator

    from core.assignment_plan import canonical_sha256

    local = str(cell or "").strip().replace("$", "").upper()
    match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", local)
    if match is None or not isinstance(formula, str):
        return None
    translated = Translator(
        formula, origin=local).translate_formula(f"{match.group(1)}1")
    return canonical_sha256({"anchor_row": 1, "formula": translated})


def _stored_same_row_dependents(entries):
    dependents = []
    fingerprints = {}
    conflicted = set()
    for entry in entries:
        formula = entry.get("formula")
        dependents.append({
            key: value for key, value in entry.items() if key != "formula"
        })
        if not isinstance(formula, str):
            continue
        cell = str(entry.get("cell") or "").strip().replace("$", "").upper()
        if cell in conflicted:
            continue
        fingerprint = _same_row_formula_fingerprint(formula, cell)
        if fingerprint is None:
            continue
        previous = fingerprints.get(cell)
        if previous is not None and previous != fingerprint:
            fingerprints.pop(cell)
            conflicted.add(cell)
            continue
        fingerprints[cell] = fingerprint
    return dependents, fingerprints


def _price_reuse_fixture(
        *, treatment="included", price_cell="D2", price_formula="=E2+1000",
        proof_cell="Rates!E2", status="dependent", version="rev-1",
        extra_entries=()):
    from core.assignment_plan import _eligible_price_proof_identities

    dependents, fingerprints = _stored_same_row_dependents([
        {"sheet": "Rates", "cell": price_cell, "status": status,
         **({"formula": price_formula}
            if price_formula is not None else {})},
        *extra_entries,
    ])
    proof = {
        "cell": proof_cell,
        "formula": "=$H$1*G2",
        "computation": "210",
        "workbook_revision": version,
        "dependencies": [],
        "same_row_formula_dependents": dependents,
        "_same_row_formula_fingerprints": fingerprints,
    }
    identity = _eligible_price_proof_identities(proof).get(price_cell)
    if identity is not None:
        identity = {**identity, "resource_id": "res-1"}
    guidance = {
        "amount": "210.00", "currency": "USD",
        "lesson_id": "lesson-1", "lesson_revision": "1",
        "source_step_id": "source-1", "resource_id": "res-1",
        "workbook_revision": "rev-1",
        "price_treatment": treatment, "price_cell": price_cell,
        "price_proof": identity,
    }
    proof_sheet = proof_cell.rsplit("!", 1)[0]
    binding = {
        "price_cell": f"{proof_sheet}!{price_cell}",
        "freight_cell": proof_cell, "price_status": status,
    }
    return guidance, binding, proof


def test_projected_formula_proof_lists_bounded_eligible_price_cells():
    from core.assignment_plan import _projected_formula_proof

    dependents, fingerprints = _stored_same_row_dependents([
        {"sheet": "Rates", "cell": "D2", "status": "dependent",
         "formula": "=E2+1000"},
        {"sheet": "Rates", "cell": "F2", "status": "dependent",
         "formula": "=E2*2"},
        {"sheet": "Rates", "cell": "E2", "status": "dependent",
         "formula": "=E2"},
        {"sheet": "Rates", "cell": "G2", "status": "unresolved",
         "formula": "=E2*3"},
        {"sheet": "Rates", "cell": "H2", "status": "independent",
         "formula": "=1"},
        {"sheet": "Other", "cell": "D2", "status": "dependent",
         "formula": "=E2+1000"},
        {"sheet": "Rates", "cell": "D3", "status": "dependent",
         "formula": "=E3+1000"},
        {"sheet": "Rates", "cell": "I2", "status": "dependent",
         "manual": True, "formula": "=E2+1"},
        {"sheet": "Rates", "cell": "J2", "status": "dependent"},
        {"sheet": "Rates", "cell": "D2", "status": "dependent",
         "formula": "=E2+1000"},
    ])
    step = {
        "step_id": "source-1", "adapter": "dataset.read", "status": "applied",
        "result": {"formula_proof": {
            "cell": "Rates!E2", "formula": "=$H$1*G2",
            "computation": "210", "workbook_revision": "rev-1",
            "dependencies": [],
            "same_row_formula_dependents": dependents,
            "_same_row_formula_fingerprints": fingerprints,
        }},
    }
    projected = _projected_formula_proof(step)
    assert projected["eligible_price_cells"] == ["D2", "F2"]
    serialized = repr(projected)
    assert "=E2+1000" not in serialized
    assert "=E2*2" not in serialized


def test_eligible_price_formula_fingerprint_is_row_translated():
    from core.assignment_plan import _eligible_price_proof_identities

    def identity(row, formula):
        cell = f"D{row}"
        dependents, fingerprints = _stored_same_row_dependents([{
            "sheet": "Rates", "cell": cell,
            "status": "dependent", "formula": formula,
        }])
        proof = {
            "cell": f"Rates!E{row}", "workbook_revision": "rev-1",
            "same_row_formula_dependents": dependents,
            "_same_row_formula_fingerprints": fingerprints,
        }
        return _eligible_price_proof_identities(proof)[cell]

    first = identity(2, "=E2+1000")
    second = identity(3, "=E3+1000")
    changed = identity(3, "=E3+999")
    assert first["formula_fingerprint"] == second["formula_fingerprint"]
    assert first["formula_fingerprint"] != changed["formula_fingerprint"]
    assert first["anchor_row"] == second["anchor_row"] == 1
    assert first["column"] == second["column"] == "D"


def test_formula_guidance_price_treatment_fields_must_be_paired():
    from pydantic import ValidationError

    from api.assignment_routes import AssignmentFormulaGuidance

    base = {
        "source_step_id": "source-1", "task": "quote",
        "category": "machinery", "measurement_cell": "G2", "unit": "lb",
        "maximum": "500", "output_currency": "CAD",
        "output_role": "freight_amount", "expected_task_version": 1,
    }
    with pytest.raises(ValidationError):
        AssignmentFormulaGuidance(**{**base, "price_treatment": "included"})
    with pytest.raises(ValidationError):
        AssignmentFormulaGuidance(**{**base, "price_cell": "D2"})
    paired = AssignmentFormulaGuidance(
        **{**base, "price_treatment": "included", "price_cell": "D2"})
    assert paired.price_treatment == "included"
    assert paired.price_cell == "D2"
    legacy = AssignmentFormulaGuidance(**base)
    assert legacy.price_treatment is None and legacy.price_cell is None


def test_lesson_price_treatment_reuses_only_matching_single_dependent_evidence():
    from core.assignment_quote import _lesson_reused_price_treatment

    guidance, binding, proof = _price_reuse_fixture()
    reused = _lesson_reused_price_treatment(
        guidance=guidance, binding=binding, proof=proof)
    assert reused is not None
    assert reused["decision"] == "included"
    assert reused["source"] == "lesson"
    assert reused["actor"] == "" and reused["question_id"] == ""
    assert reused["price_proof"]["cell"] == "D2"

    # The same row-translated formula on a second eligible row matches.
    second_guidance, second_binding, second_proof = _price_reuse_fixture(
        price_cell="D3", price_formula="=E3+1000", proof_cell="Rates!E3")
    second_guidance["price_proof"] = dict(reused["price_proof"])
    second_guidance["price_cell"] = "D2"
    reused_second = _lesson_reused_price_treatment(
        guidance=second_guidance, binding=second_binding, proof=second_proof)
    assert reused_second is not None
    assert reused_second["price_proof"]["cell"] == "D3"

    # Changed formula, version, missing option, manual guidance, same cell,
    # unresolved and conflicting duplicate evidence never reuse.
    changed = _price_reuse_fixture(
        price_cell="D3", price_formula="=E3+999", proof_cell="Rates!E3")
    changed[0]["price_proof"] = dict(reused["price_proof"])
    changed[0]["price_cell"] = "D2"
    assert _lesson_reused_price_treatment(
        guidance=changed[0], binding=changed[1], proof=changed[2]) is None

    changed_version = _price_reuse_fixture(version="rev-2")
    assert _lesson_reused_price_treatment(
        guidance={**guidance},
        binding={**binding, "freight_cell": "Rates!E2"},
        proof=changed_version[2]) is None

    missing_option = {key: value for key, value in guidance.items()
                      if key not in ("price_treatment", "price_cell", "price_proof")}
    assert _lesson_reused_price_treatment(
        guidance=missing_option, binding=binding, proof=proof) is None
    assert _lesson_reused_price_treatment(
        guidance={**guidance, "manual": True}, binding=binding, proof=proof
    ) is None

    same_cell = _price_reuse_fixture(
        price_cell="E2", price_formula="=E2+1")
    assert _lesson_reused_price_treatment(
        guidance=guidance, binding={**binding, "price_cell": "Rates!E2"},
        proof=same_cell[2]) is None

    unresolved = _price_reuse_fixture(status="unresolved")
    assert _lesson_reused_price_treatment(
        guidance=guidance, binding=binding, proof=unresolved[2]) is None

    ambiguous = _price_reuse_fixture(extra_entries=(
        {"sheet": "Rates", "cell": "D2", "status": "dependent",
         "formula": "=E2+999"},
    ))
    assert _lesson_reused_price_treatment(
        guidance=guidance, binding=binding, proof=ambiguous[2]) is None


def _overlap_start(client, lifecycle, entry, agent_id, row, category):
    payload = {
        "objective": "Quote the selected Dake machinery item",
        "agent_id": agent_id,
        "sources": [{
            "kind": "workbook",
            "dataset_name": entry.dataset_name,
            "sheet": entry.entity_name,
            "formula_column": "Total",
            "formula_row": row,
        }],
        "task_context": {
            "customer": "Dake",
            "formula_scope": {
                "task": "quote", "category": category, "unit": "lb"},
        },
        "authorized_actions": ["retrieve", "calculate"],
        "use_model": True,
    }
    response = client.post("/api/assignments/from-objective", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    record = lifecycle.get_task(result["run_id"])
    return {**record, "test_rounds": result["adaptive_rounds"]}


@pytest.mark.parametrize(
    ("treatment", "first_total", "second_total", "first_added", "second_added"),
    [
        ("included", "2420.00", "1105.00", "0.00", "0.00"),
        ("separate", "2630.00", "1210.00", "210.00", "105.00"),
    ],
)
def test_reviewed_price_treatment_reuses_on_second_eligible_row(
        route_env, tmp_path, monkeypatch, treatment, first_total,
        second_total, first_added, second_added):
    from decimal import Decimal

    from core.student_learning_service import get_agent_lessons
    from core.task_lifecycle import open_unresolved_questions

    setup = _dake_quote_world(route_env, tmp_path, monkeypatch, price_formulas={
        2: ("=E2+1000", 1210.0),
        3: ("=E3+1000", 1105.0),
        4: ("=E4+1000", 1090.0),
    })
    entry, agent_id = setup["entry"], setup["agent_id"]
    client, lifecycle = route_env["client"], route_env["lifecycle"]
    original = _overlap_start(client, lifecycle, entry, agent_id, 2, "machinery")
    source = original["assignment"]["steps"][0]
    proof = source["result"]["formula_proof"]
    assert proof["cell"] == f"{entry.entity_name}!E2"
    assert proof["formula"] == "=$H$1*G2"
    original_view = client.get(f"/api/assignments/{original['run_id']}")
    assert original_view.status_code == 200, original_view.text
    projected_source = next(
        step for step in original_view.json()["assignment"]["steps"]
        if step.get("formula_proof"))
    assert projected_source["formula_proof"]["eligible_price_cells"] == ["D2"]
    question, = open_unresolved_questions(original)
    assert question["concept"] == "quote_freight"

    approval_request = {
        "source_step_id": source["step_id"],
        "task": "quote", "category": "machinery",
        "measurement_cell": "G2", "unit": "lb", "maximum": "500",
        "output_currency": "CAD", "output_role": "freight_amount",
        "freight_status": "estimate",
        "price_treatment": treatment, "price_cell": "D2",
        "expected_task_version": original["task_version"],
    }
    approved = client.post(
        f"/api/assignments/{original['run_id']}/formula-guidance",
        json=approval_request)
    assert approved.status_code == 200, approved.text
    approved_body = approved.json()
    lesson_id = approved_body["lesson_id"]
    assert approved_body["price_treatment"] == treatment
    assert approved_body["price_cell"] == "D2"
    assert approved_body["follow_through"]["status"] == "resolved"

    after = lifecycle.get_task(original["run_id"])
    assert not open_unresolved_questions(after)
    quote, = [step for step in after["assignment"]["steps"]
              if step.get("adapter") == "quote.calculate"]
    assert quote["status"] == "applied", quote
    assert Decimal(quote["result"]["value"]) == Decimal(first_total)
    receipt = quote["result"]["freight_guidance_receipt"]
    assert receipt["lesson_id"] == lesson_id
    assert receipt["decision"] == treatment
    assert receipt["price_treatment"] == treatment
    assert receipt["price_treatment_source"] == "lesson"
    assert receipt["price_cell"] == f"{entry.entity_name}!D2"
    assert receipt["freight_cell"] == f"{entry.entity_name}!E2"
    assert receipt["original_amount"] == "210.00"
    assert receipt["amount_added"] == first_added
    assert receipt["actor"] == "" and receipt["question_id"] == ""
    assert receipt["price_formula_fingerprint"]
    assert receipt["eligible_price_cells"] == ["D2"]

    with route_env["factory"]() as fresh:
        reviewed = [
            item for item in get_agent_lessons(
                fresh, agent_id, include_workspace=False,
                include_context_bound=True)
            if item.get("id") == lesson_id
        ]
    assert len(reviewed) == 1
    provenance = reviewed[0]["provenance"]
    assert provenance["price_treatment"] == treatment
    assert provenance["price_cell"] == "D2"
    assert provenance["price_proof"]["column"] == "D"
    assert provenance["price_proof"]["anchor_row"] == 1
    assert provenance["price_proof"]["formula_fingerprint"] == (
        receipt["price_formula_fingerprint"])

    second = _overlap_start(client, lifecycle, entry, agent_id, 3, "machinery")
    assert not open_unresolved_questions(second)
    quote_second, = [step for step in second["assignment"]["steps"]
                     if step.get("adapter") == "quote.calculate"]
    assert quote_second["status"] == "applied", second.get("test_rounds")
    assert Decimal(quote_second["result"]["value"]) == Decimal(second_total)
    receipt_second = quote_second["result"]["freight_guidance_receipt"]
    assert receipt_second["lesson_id"] == lesson_id
    assert receipt_second["decision"] == treatment
    assert receipt_second["price_treatment"] == treatment
    assert receipt_second["price_treatment_source"] == "lesson"
    assert receipt_second["price_cell"] == f"{entry.entity_name}!D3"
    assert receipt_second["freight_cell"] == f"{entry.entity_name}!E3"
    assert receipt_second["original_amount"] == "105.00"
    assert receipt_second["amount_added"] == second_added
    assert receipt_second["price_formula_fingerprint"] == (
        receipt["price_formula_fingerprint"])
    assert receipt_second["eligible_price_cells"] == ["D3"]
    assert receipt_second["actor"] == "" and receipt_second["question_id"] == ""
    second_detail = client.get(f"/api/assignments/{second['run_id']}")
    assert second_detail.status_code == 200, second_detail.text
    projected_second = next(
        item["reviewed_freight"]
        for item in second_detail.json()["assignment"]["steps"]
        if item.get("reviewed_freight"))
    assert projected_second["decision"] == treatment
    assert projected_second["price_treatment"] == treatment
    assert route_env["calls"]["send"] == 0

    parts = _overlap_start(client, lifecycle, entry, agent_id, 4, "parts")
    parts_question, = open_unresolved_questions(parts)
    assert parts_question["concept"] == "quote_freight"
    assert not any(step.get("adapter") == "quote.calculate"
                   for step in parts["assignment"]["steps"])


def test_changed_price_formula_falls_back_to_per_run_overlap_answer(
        route_env, tmp_path, monkeypatch):
    from decimal import Decimal

    from core.task_lifecycle import open_unresolved_questions

    setup = _dake_quote_world(route_env, tmp_path, monkeypatch, price_formulas={
        2: ("=E2+1000", 1210.0),
        3: ("=E3+999", 1104.0),
        4: ("=E4+1000", 1090.0),
    })
    entry, agent_id = setup["entry"], setup["agent_id"]
    client, lifecycle = route_env["client"], route_env["lifecycle"]
    original = _overlap_start(client, lifecycle, entry, agent_id, 2, "machinery")
    source = original["assignment"]["steps"][0]
    approved = client.post(
        f"/api/assignments/{original['run_id']}/formula-guidance",
        json={
            "source_step_id": source["step_id"],
            "task": "quote", "category": "machinery",
            "measurement_cell": "G2", "unit": "lb", "maximum": "500",
            "output_currency": "CAD", "output_role": "freight_amount",
            "price_treatment": "included", "price_cell": "D2",
            "expected_task_version": original["task_version"],
        })
    assert approved.status_code == 200, approved.text
    assert approved.json()["follow_through"]["status"] == "resolved"

    second = _overlap_start(client, lifecycle, entry, agent_id, 3, "machinery")
    question, = open_unresolved_questions(second)
    assert question["concept"] == "quote_component_overlap"
    assert not any(step.get("adapter") == "quote.calculate"
                   and step.get("status") == "applied"
                   for step in second["assignment"]["steps"])

    lead = route_env["users"]["lead"]
    route_env["current"]["user"] = lead
    resolved = client.post(
        f"/api/assignments/{second['run_id']}/gaps/"
        f"{question['question_id']}/resolve",
        json={"resolution": "separate", "evidence": "Current row priced "
              "separately."})
    assert resolved.status_code == 200, resolved.text
    after = lifecycle.get_task(second["run_id"])
    assert not open_unresolved_questions(after)
    quote, = [step for step in after["assignment"]["steps"]
              if step.get("adapter") == "quote.calculate"]
    assert quote["status"] == "applied", quote
    # 1104 + 105 freight added exactly once from the current per-run answer.
    assert Decimal(quote["result"]["value"]) == Decimal("1209.00")
    receipt = quote["result"]["freight_guidance_receipt"]
    assert receipt["decision"] == "separate"
    assert receipt["actor"] == lead.id
    assert receipt["question_id"] == question["question_id"]
    assert receipt["price_treatment_source"] != "lesson"
    assert receipt["price_cell"] == f"{entry.entity_name}!D3"
    assert receipt["amount_added"] == "105.00"
    assert route_env["calls"]["send"] == 0


@pytest.mark.parametrize("option", [
    {"price_treatment": "included"},
    {"price_cell": "D2"},
    {"price_treatment": "included", "price_cell": "E2"},
    {"price_treatment": "included", "price_cell": "D3"},
    {"price_treatment": "included", "price_cell": "d2"},
])
def test_formula_guidance_rejects_unpaired_or_ineligible_price_option(
        route_env, tmp_path, monkeypatch, option):
    setup = _dake_quote_world(route_env, tmp_path, monkeypatch, price_formulas={
        2: ("=E2+1000", 1210.0),
        3: ("=E3+999", 1104.0),
        4: ("=E4+1000", 1090.0),
    })
    entry, agent_id = setup["entry"], setup["agent_id"]
    client, lifecycle = route_env["client"], route_env["lifecycle"]
    original = _overlap_start(client, lifecycle, entry, agent_id, 2, "machinery")
    source = original["assignment"]["steps"][0]
    request = {
        "source_step_id": source["step_id"],
        "task": "quote", "category": "machinery",
        "measurement_cell": "G2", "unit": "lb", "maximum": "500",
        "output_currency": "CAD", "output_role": "freight_amount",
        "expected_task_version": original["task_version"],
        **option,
    }
    response = client.post(
        f"/api/assignments/{original['run_id']}/formula-guidance",
        json=request)
    assert response.status_code in (409, 422), response.text
    # Current legacy repeat behavior remains available when no option is set.
    legacy = client.post(
        f"/api/assignments/{original['run_id']}/formula-guidance",
        json={key: value for key, value in request.items()
              if key not in ("price_treatment", "price_cell")})
    assert legacy.status_code == 200, legacy.text
