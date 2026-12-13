"""Use an employee's approved workbook guidance as a quote term."""
import re
from typing import Any

from core.assignment_plan import assignment_projection, canonical_sha256, step_by_id
from core.employee_money_terms import (
    ROLE_CURRENCY,
    ROLE_FREIGHT_AMOUNT,
    TermContractError,
    resolve_accepted_term,
    validate_role_value,
)
from core.mentor_formula_guidance import evaluate_guidance

REVIEWED_FORMULA = "reviewed_workbook_formula_v1"


def formula_scope(value: Any) -> dict[str, str]:
    """Require explicit classification rather than guessing from a product name."""
    if not isinstance(value, dict):
        return {}
    fields = ("task", "category", "unit")
    if not all(isinstance(value.get(field), str) and 0 < len(value[field].strip()) <= 120
               for field in fields):
        return {}
    return {field: value[field].strip() for field in fields}


def reviewed_freight_fact(assignment: dict, lessons: list[dict]) -> dict | None:
    """Match precisely one current approval and exact applied workbook result."""
    provenance = assignment.get("provenance") or {}
    scope = formula_scope(provenance.get("formula_scope"))
    if scope.get("task") != "quote":
        return None
    try:
        currency = resolve_accepted_term("currency", assignment=assignment)
    except TermContractError:
        return None
    if currency.get("role") != ROLE_CURRENCY:
        return None
    output_currency = currency.get("value")
    scope_identity = {
        "workspace_id": assignment.get("workspace_id"),
        "tenant_id": assignment.get("tenant_id"),
        "agent_id": provenance.get("agent_id"),
    }
    candidates = []
    for visible in assignment_projection(assignment)["steps"]:
        if not visible.get("formula_proof") or visible.get("historical_result"):
            continue
        step = step_by_id(assignment, visible["step_id"])
        binding = (step.get("inputs") or {}).get("resource_binding") or {}
        result = step.get("result") or {}
        proof = result["formula_proof"]
        verification = result.get("verification") or {}
        rows = result.get("rows") or []
        if len(rows) != 1:
            continue
        reviewed_row = rows[0].get("__sheet_row")
        if reviewed_row is None:
            row_numbers = result.get("row_numbers") or []
            reviewed_row = row_numbers[0] if len(row_numbers) == 1 else None
        if type(reviewed_row) is not int:
            continue
        if not re.fullmatch(r"[A-Z]{1,3}" + str(reviewed_row), proof["cell"].rsplit("!", 1)[-1]):
            continue
        resource_id = binding.get("resource_id")
        version = binding.get("source_version")
        if (not resource_id or not version or version != proof.get("workbook_revision")
                or verification.get("status") != "verified"
                or verification.get("resource_id") != resource_id
                or verification.get("version") != version):
            continue
        for lesson in lessons:
            approval = lesson.get("provenance") or {}
            if (lesson.get("source") != "teacher" or lesson.get("edited_at")
                    or lesson.get("teacher_agent_id") != "human_supervisor"
                    or approval.get("kind") != REVIEWED_FORMULA
                    or approval.get("output_role") != ROLE_FREIGHT_AMOUNT
                    or approval.get("output_currency") != output_currency
                    or not lesson.get("id") or not lesson.get("revision")
                    or any(not value or approval.get(key) != value
                           for key, value in scope_identity.items())):
                continue
            guidance = approval.get("guidance") or {}
            value = evaluate_guidance(guidance, proof, resource_id, **scope)
            if value is None:
                continue
            try:
                value = str(validate_role_value(ROLE_FREIGHT_AMOUNT, value))
            except TermContractError:
                continue
            candidates.append({
                "fact_id": "freight",
                "authority_ref": "freight",
                "field_id": ROLE_FREIGHT_AMOUNT,
                "value": value,
                "value_type": "decimal",
                "evidence_state": "established",
                "subject": dict(scope_identity),
                "validity": {"currency": output_currency},
                "source_refs": [{
                    "kind": REVIEWED_FORMULA,
                    "id": str(lesson["id"]),
                    "lesson_revision": str(lesson["revision"]),
                    "resource_id": resource_id,
                    "source_version": version,
                    "step_id": step["step_id"],
                    "sha256": canonical_sha256(proof),
                }],
            })
    return candidates[0] if len(candidates) == 1 else None


def current_reviewed_freight(assignment: dict) -> dict | None:
    """Read the current employee journal before applying a reviewed amount."""
    from core.database import get_db_session
    from core.models import AgentRegistry
    from core.student_learning_service import get_agent_lessons

    provenance = assignment.get("provenance") or {}
    agent_id = provenance.get("agent_id")
    if not agent_id or formula_scope(provenance.get("formula_scope")).get("task") != "quote":
        return None
    with get_db_session() as db:
        agent = db.query(AgentRegistry.id).filter(
            AgentRegistry.id == agent_id,
            AgentRegistry.workspace_id == assignment.get("workspace_id"),
            AgentRegistry.tenant_id == assignment.get("tenant_id"),
        ).first()
        if agent is None:
            return None
        lessons = get_agent_lessons(
            db, agent_id, include_workspace=False, include_context_bound=True)
    return reviewed_freight_fact(assignment, lessons)
