"""Use an employee's approved workbook guidance as a quote term."""
import re
from decimal import Decimal
from typing import Any, Mapping

from core.assignment_plan import assignment_projection, canonical_sha256, step_by_id
from core.employee_money_terms import (
    ROLE_CURRENCY,
    ROLE_FREIGHT_AMOUNT,
    TermContractError,
    resolve_accepted_term,
    validate_role_value,
)
from core.formula_output_contract import (
    FormulaOutputContract,
    OutputContractError,
    ROLE_REPLENISHMENT_QUANTITY,
)
from core.mentor_formula_guidance import evaluate_guidance

REVIEWED_FORMULA = "reviewed_workbook_formula_v1"
_CATEGORY_DUPLICATE_KEY = re.compile(r"category_(?:[2-9]|[1-9][0-9]*)\Z")
_CATEGORY_PREVIEW_CHARS = 48
_MAX_CATEGORY_PREVIEWS = 3


def formula_scope(value: Any) -> dict[str, str]:
    """Require explicit classification rather than guessing from a product name."""
    if not isinstance(value, dict):
        return {}
    fields = ("task", "category", "unit")
    if not all(isinstance(value.get(field), str) and 0 < len(value[field].strip()) <= 120
               for field in fields):
        return {}
    return {field: value[field].strip() for field in fields}


def _normalized_category(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split()).casefold()


def _normalized_header(key: Any) -> str:
    if not isinstance(key, str):
        return ""
    return " ".join(key.split()).casefold()


def _category_preview(value: Any) -> str:
    text = repr(value)
    if len(text) <= _CATEGORY_PREVIEW_CHARS:
        return text
    return text[: _CATEGORY_PREVIEW_CHARS - 3] + "..."


def _category_previews(values: list[Any]) -> str:
    shown: list[str] = []
    truncated = False
    for value in values:
        preview = _category_preview(value)
        if preview in shown:
            continue
        if len(shown) >= _MAX_CATEGORY_PREVIEWS:
            truncated = True
            break
        shown.append(preview)
    return ", ".join(shown) + (", ..." if truncated else "")


def formula_category_conflict(rows: Any, proposed_category: Any) -> str | None:
    """Return why a verified workbook row's Category evidence conflicts.

    A row without an explicit Category column (or rows with no Category
    column at all) keeps the existing behavior and returns ``None``.  When
    Category is present on a row, its value and any numbered duplicate
    columns from the sheet normalizer (Category_2, Category_3, ...) on that
    same row are evidence.  Similar-looking headers without an explicit
    Category on that row (Product Category, Category_1, standalone
    Category_2) are unrelated.  Evidence must be one unambiguous nonblank
    text value matching ``proposed_category`` after case-folding and
    whitespace normalization.  Inconsistent duplicate columns or ambiguous
    rows are refused instead of picking one.
    """
    if isinstance(rows, Mapping):
        candidates = [rows]
    elif isinstance(rows, (list, tuple)):
        candidates = [row for row in rows if isinstance(row, Mapping)]
    else:
        return None
    evidence = []
    for row in candidates:
        base = []
        duplicates = []
        for key, value in row.items():
            header = _normalized_header(key)
            if header == "category":
                base.append((key, value))
            elif _CATEGORY_DUPLICATE_KEY.fullmatch(header):
                duplicates.append((key, value))
        if base:
            evidence.extend(base)
            evidence.extend(duplicates)
    if not evidence:
        return None
    for key, value in evidence:
        if not isinstance(value, str) or not _normalized_category(value):
            return (
                "The verified workbook row's Category column "
                f"({_category_preview(key)}) is blank or not text; ask the "
                "mentor to confirm the row category before applying the "
                f"proposed category {_category_preview(proposed_category)}."
            )
    normalized = [_normalized_category(value) for _, value in evidence]
    distinct = list(dict.fromkeys(normalized))
    if len(distinct) > 1:
        shown = _category_previews([value for _, value in evidence])
        return (
            "The verified workbook rows contain inconsistent duplicate "
            f"Category evidence ({shown}); ask the mentor to confirm which "
            "category applies before applying the proposed category "
            f"{_category_preview(proposed_category)}."
        )
    expected = _normalized_category(proposed_category)
    if not expected or distinct[0] != expected:
        workbook_value = evidence[0][1]
        return (
            "The verified workbook row's Category column says "
            f"{_category_preview(workbook_value)}, but the proposed category "
            f"is {_category_preview(proposed_category)}. Correct the proposed "
            "category or ask the mentor to confirm the workbook row before "
            "approving or reusing this formula."
        )
    return None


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
        if formula_category_conflict(rows, scope.get("category")):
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
            lesson_provenance = lesson.get("provenance")
            freight_status = (
                lesson_provenance.get("freight_status")
                if isinstance(lesson_provenance, dict) else None
            )
            source_ref = {
                "kind": REVIEWED_FORMULA,
                "id": str(lesson["id"]),
                "lesson_revision": str(lesson["revision"]),
                "resource_id": resource_id,
                "source_version": version,
                "step_id": step["step_id"],
                "sha256": canonical_sha256(proof),
            }
            if freight_status == "estimate":
                source_ref["freight_status"] = "estimate"
            candidates.append({
                "fact_id": "freight",
                "authority_ref": "freight",
                "field_id": ROLE_FREIGHT_AMOUNT,
                "value": value,
                "value_type": "decimal",
                "evidence_state": "established",
                "subject": dict(scope_identity),
                "validity": {"currency": output_currency},
                "source_refs": [source_ref],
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


def _scope_identity(assignment: dict) -> tuple[dict[str, str], dict[str, str]]:
    """Return the reviewed formula scope and the exact journal subject."""
    provenance = assignment.get("provenance") or {}
    return formula_scope(provenance.get("formula_scope")), {
        "workspace_id": assignment.get("workspace_id"),
        "tenant_id": assignment.get("tenant_id"),
        "agent_id": provenance.get("agent_id"),
    }


def _verified_receipts(assignment: dict) -> list[dict[str, Any]]:
    """Return current receipts whose proof is pinned to the bound source."""
    receipts = []
    for visible in assignment_projection(assignment)["steps"]:
        if not visible.get("formula_proof") or visible.get("historical_result"):
            continue
        step = step_by_id(assignment, visible["step_id"])
        if not step:
            continue
        binding = (step.get("inputs") or {}).get("resource_binding") or {}
        result = step.get("result") or {}
        proof = result.get("formula_proof") or {}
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
        cell = proof.get("cell") or ""
        if not re.fullmatch(
            r"[A-Z]{1,3}" + str(reviewed_row), cell.rsplit("!", 1)[-1]
        ):
            continue
        resource_id = binding.get("resource_id")
        version = binding.get("source_version")
        if (not resource_id or not version or version != proof.get("workbook_revision")
                or verification.get("status") != "verified"
                or verification.get("resource_id") != resource_id
                or verification.get("version") != version):
            continue
        receipts.append({
            "step": step,
            "proof": proof,
            "resource_id": resource_id,
            "version": version,
        })
    return receipts


def _current_approval(
    lesson: dict, *, role: str, scope_identity: dict[str, str],
    **approval_fields: Any,
) -> dict[str, Any] | None:
    """Return the approval only when it is the current unedited journal entry."""
    approval = lesson.get("provenance") or {}
    if (lesson.get("source") != "teacher" or lesson.get("edited_at")
            or lesson.get("teacher_agent_id") != "human_supervisor"
            or approval.get("kind") != REVIEWED_FORMULA
            or approval.get("output_role") != role
            or not lesson.get("id") or not lesson.get("revision")
            or any(not value or approval.get(key) != value
                   for key, value in scope_identity.items())):
        return None
    if any(approval.get(key) != value for key, value in approval_fields.items()):
        return None
    return approval


def _source_ref(
    lesson: dict, step: dict, proof: dict, resource_id: str, version: str,
) -> dict[str, str]:
    return {
        "kind": REVIEWED_FORMULA,
        "id": str(lesson["id"]),
        "lesson_revision": str(lesson["revision"]),
        "resource_id": resource_id,
        "source_version": version,
        "step_id": step["step_id"],
        "sha256": canonical_sha256(proof),
    }


def reviewed_quantity_fact(
    assignment: dict, lessons: list[dict], *,
    source_step_id: str | None = None,
    output_unit: str | None = None,
    rechecked_binding: dict | None = None,
) -> dict | None:
    """Match exactly one current typed quantity approval and receipt.

    ``None`` means no usable approval *or* an ambiguous match.  In both cases
    the caller must request review rather than choose a current entry.
    """
    scope, scope_identity = _scope_identity(assignment)
    if not scope:
        return None
    candidates = []
    for receipt in _verified_receipts(assignment):
        if (source_step_id is not None
                and receipt["step"].get("step_id") != source_step_id):
            continue
        proof = receipt["proof"]
        step = receipt["step"]
        resource_id = receipt["resource_id"]
        version = receipt["version"]
        if rechecked_binding is not None and (
            rechecked_binding.get("resource_id") != resource_id
            or rechecked_binding.get("source_version") != version
        ):
            continue
        if formula_category_conflict(
                (step.get("result") or {}).get("rows") or [],
                scope.get("category")):
            continue
        for lesson in lessons:
            approval = _current_approval(
                lesson, role=ROLE_REPLENISHMENT_QUANTITY,
                scope_identity=scope_identity,
                resource_id=resource_id,
                source_version=version,
            )
            if approval is None:
                continue
            guidance = approval.get("guidance") or {}
            value = evaluate_guidance(guidance, proof, resource_id, **scope)
            if value is None:
                continue
            try:
                contract = FormulaOutputContract.replenishment_quantity(
                    approval, guidance)
                output = contract.read(approval, guidance, value)
            except OutputContractError:
                continue
            if Decimal(output.amount) < 0:
                # A negative replenishment is not usable; let the caller
                # request review while keeping zero and fractional outputs.
                continue
            if output_unit is not None and output.unit != output_unit:
                continue
            candidates.append({
                "fact_id": ROLE_REPLENISHMENT_QUANTITY,
                "authority_ref": ROLE_REPLENISHMENT_QUANTITY,
                "field_id": ROLE_REPLENISHMENT_QUANTITY,
                "value": output.amount,
                "value_type": "decimal",
                "evidence_state": "established",
                "subject": dict(scope_identity),
                "validity": {"unit": output.unit},
                "source_refs": [
                    _source_ref(lesson, step, proof, resource_id, version)],
            })
    return candidates[0] if len(candidates) == 1 else None


def current_reviewed_quantity(
    assignment: dict, *, source_step_id: str | None = None,
    output_unit: str | None = None,
    rechecked_binding: dict | None = None,
) -> dict | None:
    """Read the current employee journal before applying a reviewed quantity."""
    from core.database import get_db_session
    from core.models import AgentRegistry
    from core.student_learning_service import get_agent_lessons

    provenance = assignment.get("provenance") or {}
    agent_id = provenance.get("agent_id")
    if not agent_id or not formula_scope(provenance.get("formula_scope")):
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
    return reviewed_quantity_fact(
        assignment, lessons,
        source_step_id=source_step_id,
        output_unit=output_unit,
        rechecked_binding=rechecked_binding,
    )
