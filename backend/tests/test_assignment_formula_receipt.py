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
