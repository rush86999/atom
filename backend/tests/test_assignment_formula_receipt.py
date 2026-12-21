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


@pytest.mark.parametrize("freight_status", [None, "estimate"])
@pytest.mark.parametrize("paired", [False, True])
def test_second_quote_reuses_approved_formula_and_excludes_parts(
        route_env, tmp_path, monkeypatch, freight_status, paired):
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
