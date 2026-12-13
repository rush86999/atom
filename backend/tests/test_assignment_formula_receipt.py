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


def test_second_quote_reuses_approved_formula_and_excludes_parts(
        route_env, tmp_path, monkeypatch):
    import hashlib
    from io import BytesIO
    from unittest.mock import AsyncMock

    from openpyxl import Workbook

    from core.models import IntegrationToken
    from core.task_lifecycle import open_unresolved_questions
    from tests.test_assignment_routes import (
        _commercial_terms_agent, _journal_commercial_terms, _scotch_catalog,
    )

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
        return response_model.model_validate({
            "decision": "replan",
            "work_request": {
                "operation": "quote_calculation",
                "source_step_id": "source-1",
                "item_id": "Item Number",
                "quantity": "Quantity",
                "unit_price": "Unit Price",
                "currency": "USD",
                "freight_ref": "freight",
                "tax_basis": "none",
            },
        })

    monkeypatch.setenv("ATOM_EMPLOYEE_PROVIDER_MODEL", "ollama:fixture")
    monkeypatch.setattr("api.assignment_routes.propose_employee_work", discovery)
    monkeypatch.setattr("api.assignment_routes._employee_llm", lambda *_: object())
    monkeypatch.setattr("core.llm.pinned_planning.pinned_structured_call", compact)
    client = route_env["client"]
    lifecycle = route_env["lifecycle"]

    def start(row, category):
        response = client.post("/api/assignments/from-objective", json={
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
        })
        assert response.status_code == 200, response.text
        result = response.json()
        record = lifecycle.get_task(result["run_id"])
        return {**record, "test_rounds": result["adaptive_rounds"]}

    original = start(2, "machinery")
    question, = open_unresolved_questions(original)
    assert question["concept"] == "quote_freight"
    assert "workbook formula" in question["question"]
    source = original["assignment"]["steps"][0]
    approval_url = f"/api/assignments/{original['run_id']}/formula-guidance"
    approval_request = {
        "source_step_id": source["step_id"],
        "task": "quote", "category": "machinery",
        "measurement_cell": "G2", "unit": "lb", "maximum": "500",
        "output_currency": "USD", "output_role": "freight_amount",
        "expected_task_version": original["task_version"],
    }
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
    displayed = client.get(f"/api/assignments/{next_quote['run_id']}")
    assert displayed.status_code == 200, displayed.text
    reviewed, = [
        item["reviewed_freight"] for item in displayed.json()["assignment"]["steps"]
        if item.get("reviewed_freight")
    ]
    assert reviewed == {
        "amount": "99.00", "currency": "USD",
        "lesson_id": lesson_id, "lesson_revision": "1",
        "source_step_id": "source-1", "resource_id": str(entry.id),
        "workbook_revision": entry.content_hash,
    }

    parts = start(4, "parts")
    parts_question, = open_unresolved_questions(parts)
    assert parts_question["concept"] == "quote_freight"
    assert not any(item["fact_id"] == "freight" for item in parts["assignment"]["facts"])

    from core.student_learning_service import update_teaching_point

    correction = update_teaching_point(
        db, agent_id, lesson_id, text="Withdraw this rate pending a new workbook review.")
    assert correction["status"] == "ok"
    after_correction = start(3, "machinery")
    correction_question, = open_unresolved_questions(after_correction)
    assert correction_question["concept"] == "quote_freight"
    assert not any(item["fact_id"] == "freight"
                   for item in after_correction["assignment"]["facts"])
    renewed = client.post(approval_url, json=approval_request)
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["lesson_id"] != lesson_id
    final_quote = start(3, "machinery")
    assert not open_unresolved_questions(final_quote)
    final_fact, = [item for item in final_quote["assignment"]["facts"]
                   if item["fact_id"] == "freight"]
    assert final_fact["source_refs"][0]["id"] == renewed.json()["lesson_id"]
    assert route_env["calls"]["send"] == 0
