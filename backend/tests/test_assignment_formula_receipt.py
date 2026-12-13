from tests.test_assignment_routes import _run, route_env, new_assignment
from core.assignment_resources import resolve_assignment_source

def test_workbook_formula_evidence_survives_execution(route_env, tmp_path, monkeypatch):
    from openpyxl import Workbook

    from core.assignment_planner import _source_step
    from core.models import AgentRegistry
    from core.student_learning_service import get_agent_lessons

    async def ignore_learning(*args, **kwargs):
        pass

    monkeypatch.setattr("core.goals.goal_run_learning.record_run_outcome", ignore_learning)
    db = route_env["db"]
    lead = route_env["users"]["lead"]
    agent = AgentRegistry(
        id="quote-trainee", name="Quote trainee", status="STUDENT",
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
    detail = route_env["client"].get(f"/api/assignments/{run_id}")
    assert detail.status_code == 200, detail.text
    proof = detail.json()["assignment"]["steps"][0]["formula_proof"]
    assert proof["formula"] == "=$F$4*B2"
    assert proof["cell"] == "Shipping Rates!C2"
