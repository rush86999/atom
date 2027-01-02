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
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.formula.translate import Translator, TranslatorError

from core.formula_output_contract import (
    FormulaOutputContract,
    OutputContractError,
    ROLE_REPLENISHMENT_QUANTITY,
)
from core.mentor_formula_guidance import evaluate_guidance

REVIEWED_FORMULA = "reviewed_workbook_formula_v1"
_CATEGORY_DUPLICATE_KEY = re.compile(r"category_(?:[2-9]|[1-9][0-9]*)\Z")
_A1_CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]*)\Z")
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


def _run_field(run: Any, field: str) -> Any:
    if isinstance(run, Mapping):
        return run.get(field)
    return getattr(run, field, None)


def _cell_reference(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip().rsplit("!", 1)[-1].replace("$", "").upper()


def _sheet_reference(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    sheet = value.strip()
    if len(sheet) >= 2 and sheet[0] == sheet[-1] == "'":
        sheet = sheet[1:-1].replace("''", "'")
    return sheet


def _verified_step_evidence(step: Any) -> dict[str, Any] | None:
    """Return receipt evidence only when verification pins the bound source."""
    if not isinstance(step, Mapping):
        return None
    inputs = step.get("inputs")
    binding = (inputs.get("resource_binding")
               if isinstance(inputs, Mapping) else None)
    result = step.get("result")
    if not isinstance(binding, Mapping) or not isinstance(result, Mapping):
        return None
    proof = result.get("formula_proof")
    verification = result.get("verification")
    rows = result.get("rows")
    if (not isinstance(proof, Mapping)
            or not isinstance(verification, Mapping)
            or verification.get("status") != "verified"
            or not isinstance(rows, (list, tuple))
            or len(rows) != 1 or not isinstance(rows[0], Mapping)):
        return None
    resource_id = binding.get("resource_id")
    version = binding.get("source_version")
    if (not resource_id or not version
            or proof.get("workbook_revision") != version
            or verification.get("resource_id") != resource_id
            or verification.get("version") != version):
        return None
    reviewed_row = rows[0].get("__sheet_row")
    if reviewed_row is None:
        row_numbers = result.get("row_numbers")
        if (isinstance(row_numbers, (list, tuple))
                and len(row_numbers) == 1):
            reviewed_row = row_numbers[0]
    if (type(reviewed_row) is not int or reviewed_row < 1
            or not re.fullmatch(r"[A-Z]{1,3}" + str(reviewed_row),
                                _cell_reference(proof.get("cell")))):
        return None
    return {
        "step": step,
        "proof": proof,
        "binding": binding,
        "rows": rows,
        "resource_id": resource_id,
        "version": version,
    }


def _source_step(
    source_assignment: Mapping[str, Any], step_id: Any,
) -> Mapping[str, Any] | None:
    steps = source_assignment.get("steps")
    if not isinstance(steps, (list, tuple)):
        return None
    for step in steps:
        if isinstance(step, Mapping) and step.get("step_id") == step_id:
            return step
    return None


_MAX_SOURCE_NAME_CHARS = 128


def _source_name_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > _MAX_SOURCE_NAME_CHARS:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return None
    return text


def _verified_source_name(
    source_assignment: Mapping[str, Any],
    assignment: Mapping[str, Any],
    evidence: Mapping[str, Any],
) -> str | None:
    """Read original_file_name from the matching original source binding."""
    sources = source_assignment.get("sources")
    if not isinstance(sources, (list, tuple)):
        return None
    names: set[str] = set()
    for source in sources:
        if not isinstance(source, Mapping):
            continue
        binding = source.get("binding")
        if not isinstance(binding, Mapping):
            continue
        if (binding.get("resource_id") != evidence["resource_id"]
                or binding.get("source_version") != evidence["version"]):
            continue
        if any(
            key in holder and holder.get(key) != assignment.get(key)
            for holder in (source, binding)
            for key in ("tenant_id", "workspace_id")
        ):
            continue
        text = _source_name_text(binding.get("original_file_name"))
        if text is not None:
            names.add(text)
    return next(iter(names)) if len(names) == 1 else None


def _source_evidence_result(
    run: Any, assignment: Mapping[str, Any], approval: Mapping[str, Any],
) -> tuple[bool, str | None]:
    """Validate the original approval run, step, and matching proof evidence."""
    if run is None:
        return False, None
    workspace_id = assignment.get("workspace_id")
    tenant_id = assignment.get("tenant_id")
    if not workspace_id or not tenant_id:
        return False, None
    if (_run_field(run, "workspace_id") != workspace_id
            or _run_field(run, "tenant_id") != tenant_id):
        return False, None
    source_run_id = approval.get("source_run_id")
    source_step_id = approval.get("source_step_id")
    resource_id = approval.get("resource_id")
    version = approval.get("source_version")
    guidance = approval.get("guidance")
    if (not isinstance(source_run_id, str) or not source_run_id.strip()
            or not source_step_id or not resource_id or not version
            or not isinstance(guidance, Mapping)):
        return False, None
    if _run_field(run, "id") != source_run_id:
        return False, None
    parameters = _run_field(run, "parameters")
    lifecycle = (parameters.get("task_lifecycle")
                 if isinstance(parameters, Mapping) else None)
    source_assignment = (lifecycle.get("assignment")
                         if isinstance(lifecycle, Mapping) else None)
    if not isinstance(source_assignment, Mapping):
        return False, None
    current_provenance = assignment.get("provenance") or {}
    source_provenance = source_assignment.get("provenance") or {}
    if not isinstance(current_provenance, Mapping) or not isinstance(
            source_provenance, Mapping):
        return False, None
    agent_id = current_provenance.get("agent_id")
    if (not agent_id or approval.get("agent_id") != agent_id
            or source_provenance.get("agent_id") != agent_id):
        return False, None
    evidence = _verified_step_evidence(
        _source_step(source_assignment, source_step_id))
    if evidence is None:
        return False, None
    binding = evidence["binding"]
    if (binding.get("resource_id") != resource_id
            or binding.get("source_version") != version):
        return False, None
    proof = evidence["proof"]
    formula = proof.get("formula")
    proof_cell = proof.get("cell")
    sheet = guidance.get("sheet")
    cell = guidance.get("cell")
    if (not isinstance(formula, str) or not formula.strip()
            or not isinstance(proof_cell, str) or "!" not in proof_cell
            or not isinstance(sheet, str) or not sheet.strip()
            or not isinstance(cell, str) or not cell.strip()
            or guidance.get("revision") != version
            or guidance.get("resource_id") != resource_id
            or guidance.get("formula") != formula):
        return False, None
    proof_sheet, proof_ref = proof_cell.rsplit("!", 1)
    if (_sheet_reference(proof_sheet) != _sheet_reference(sheet)
            or _cell_reference(proof_ref) != _cell_reference(cell)):
        return False, None
    if formula_category_conflict(
            evidence["rows"], guidance.get("category")) is not None:
        return False, None
    return True, _verified_source_name(
        source_assignment, assignment, evidence)


def _source_evidence(
    run: Any, assignment: Mapping[str, Any], approval: Mapping[str, Any],
) -> bool:
    """Validate the original approval run, step, and matching proof evidence."""
    return _source_evidence_result(run, assignment, approval)[0]


def _valid_source_evidence(
    run: Any, assignment: Mapping[str, Any], approval: Mapping[str, Any],
) -> bool:
    """Validate the original approval run, step, and matching proof evidence."""
    return _source_evidence(run, assignment, approval)


def _lesson_approval_candidate(
    lesson: Any, *, role: str, scope_identity: Mapping[str, Any],
) -> Mapping[str, Any] | None:
    approval = _current_approval(
        lesson, role=role, scope_identity=scope_identity)
    source_run_id = approval.get("source_run_id") if approval else None
    if not isinstance(source_run_id, str) or not source_run_id.strip():
        return None
    return approval


def _source_checked_lessons(
    db: Any, assignment: dict, lessons: Any, *, role: str,
    with_source_names: bool = False,
) -> list[dict[str, Any]]:
    """Keep only reviewed lessons whose original source evidence still agrees."""
    scope, scope_identity = _scope_identity(assignment)
    if not scope:
        return []
    try:
        ordered = list(lessons or [])
    except TypeError:
        return []
    candidates = []
    run_ids: list[str] = []
    for lesson in ordered:
        approval = _lesson_approval_candidate(
            lesson, role=role, scope_identity=scope_identity)
        if approval is None:
            continue
        candidates.append((lesson, approval))
        source_run_id = approval["source_run_id"]
        if source_run_id not in run_ids:
            run_ids.append(source_run_id)
    runs: dict[Any, Any] = {}
    if run_ids:
        from core.models import GoalRun
        found = db.query(GoalRun).filter(
            GoalRun.id.in_(run_ids),
            GoalRun.workspace_id == assignment.get("workspace_id"),
            GoalRun.tenant_id == assignment.get("tenant_id"),
        ).all()
        for run in found:
            run_id = _run_field(run, "id")
            if run_id is not None:
                runs[run_id] = run
    verified: list[dict[str, Any]] = []
    for lesson, approval in candidates:
        valid, source_name = _source_evidence_result(
            runs.get(approval.get("source_run_id")), assignment, approval)
        if not valid:
            continue
        if with_source_names and source_name is not None:
            decorated = dict(lesson)
            decorated["_recall_source_name"] = source_name
            verified.append(decorated)
        else:
            verified.append(lesson)
    return verified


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
        evidence = _verified_step_evidence(
            step_by_id(assignment, visible["step_id"]))
        if evidence is None:
            continue
        proof = evidence["proof"]
        rows = evidence["rows"]
        resource_id = evidence["resource_id"]
        version = evidence["version"]
        if formula_category_conflict(rows, scope.get("category")):
            continue
        receipt_key = (
            evidence["step"].get("step_id"),
            canonical_sha256(proof),
            resource_id,
            version,
        )
        for lesson in lessons:
            approval = _current_approval(
                lesson, role=ROLE_FREIGHT_AMOUNT,
                scope_identity=scope_identity,
                output_currency=output_currency)
            if approval is None:
                continue
            guidance = approval.get("guidance") or {}
            value = evaluate_guidance(guidance, proof, resource_id, **scope)
            if value is None:
                continue
            try:
                value = str(validate_role_value(ROLE_FREIGHT_AMOUNT, value))
            except TermContractError:
                continue
            source_ref = _source_ref(
                lesson, evidence["step"], proof, resource_id, version,
                approval=approval)
            if approval.get("freight_status") == "estimate":
                source_ref["freight_status"] = "estimate"
            candidates.append((
                {
                    "fact_id": "freight",
                    "authority_ref": "freight",
                    "field_id": ROLE_FREIGHT_AMOUNT,
                    "value": value,
                    "value_type": "decimal",
                    "evidence_state": "established",
                    "subject": dict(scope_identity),
                    "validity": {"currency": output_currency},
                    "source_refs": [source_ref],
                },
                approval,
                guidance,
                receipt_key,
            ))
    if not candidates:
        return None
    fact, approval, guidance, receipt_key = candidates[0]
    for _, other_approval, other_guidance, other_receipt_key in candidates[1:]:
        if other_receipt_key != receipt_key:
            return None
        if not _freight_guidance_equivalent(
                approval, guidance, other_approval, other_guidance):
            return None
    return fact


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
        lessons = _source_checked_lessons(
            db, assignment, lessons, role=ROLE_FREIGHT_AMOUNT)
    return reviewed_freight_fact(assignment, lessons)


def _column_index(cell: Any) -> int | None:
    match = _A1_CELL.fullmatch(_cell_reference(cell))
    if match is None:
        return None
    index = 0
    for letter in match.group(1):
        index = index * 26 + ord(letter) - 64
    return index - 1


def _source_field(source: Any, field: str) -> Any:
    if isinstance(source, Mapping):
        return source.get(field)
    return getattr(source, field, None)


def _selected_source(source: Any) -> dict[str, str] | None:
    """Return the trusted selected-source fields used for header lookup."""
    resource_id = _source_field(source, "resource_id")
    source_version = _source_field(source, "source_version")
    sheet = _source_field(source, "sheet")
    if (not isinstance(resource_id, str) or not resource_id.strip()
            or not isinstance(source_version, str)
            or not source_version.strip()
            or not isinstance(sheet, str) or not _sheet_reference(sheet)):
        return None
    return {
        "resource_id": resource_id,
        "source_version": source_version,
        "sheet": _sheet_reference(sheet),
    }


def _freight_column_matches(
    guidance: Mapping[str, Any], scope: Mapping[str, str],
    source: Mapping[str, str],
) -> bool:
    for field in ("task", "category", "unit"):
        expected = _normalized_category(scope.get(field))
        if not expected or _normalized_category(guidance.get(field)) != expected:
            return False
    return (
        guidance.get("resource_id") == source["resource_id"]
        and guidance.get("revision") == source["source_version"]
        and _sheet_reference(guidance.get("sheet")) == source["sheet"]
    )


def _normalized_freight_formula(formula: Any) -> str | None:
    """Validate formula text without rewriting its whitespace or case."""
    if not isinstance(formula, str) or not formula.startswith("="):
        return None
    return formula if len(formula.strip()) >= 2 else None


def _translated_freight_formula(
    formula: str, origin: str, target: str,
) -> str | None:
    try:
        translated = Translator(
            formula, origin=origin).translate_formula(target)
    except (KeyError, TypeError, ValueError, IndexError,
            TokenizerError, TranslatorError):
        return None
    return _normalized_freight_formula(translated)


def _semantic_decimal(value: Any) -> Decimal | None:
    if not isinstance(value, str):
        return None
    try:
        number = Decimal(value.strip())
    except (ArithmeticError, ValueError):
        return None
    return number if number.is_finite() else None


def _normalized_freight_column(value: Any) -> str | None:
    if (not isinstance(value, str)
            or re.fullmatch(r"[A-Z]{1,3}", value) is None):
        return None
    return value


def _normalized_freight_references(
    value: Any,
) -> tuple[tuple[str, str], ...] | None:
    if not isinstance(value, Mapping):
        return None
    references: dict[str, str] = {}
    for cell, raw in value.items():
        if (not isinstance(cell, str) or _A1_CELL.fullmatch(cell) is None
                or _semantic_decimal(raw) is None):
            return None
        references[cell] = raw
    return tuple(sorted(references.items()))


_PRICE_TREATMENT_CHOICES = ("included", "separate")
_PRICE_OPTION_MARKERS = (
    "price_treatment", "price_cell", "price_proof", "price_proof_identity",
)


def _approval_price_option(
    approval: Any,
) -> tuple[bool, dict[str, Any] | None]:
    """Return (present, normalized explicit price treatment option).

    Absence is legacy guidance and stays authoritative for freight only. A
    present but malformed or source-mismatched option is never widened into a
    usable treatment: callers fail closed to the existing business decision.
    """
    if not isinstance(approval, Mapping):
        return False, None
    if not any(key in approval for key in _PRICE_OPTION_MARKERS):
        return False, None
    treatment = approval.get("price_treatment")
    price_cell = approval.get("price_cell")
    proof = approval.get("price_proof")
    if proof is None and "price_proof_identity" in approval:
        proof = approval.get("price_proof_identity")
    if (treatment not in _PRICE_TREATMENT_CHOICES
            or not isinstance(price_cell, str)
            or _A1_CELL.fullmatch(price_cell) is None
            or not isinstance(proof, Mapping)):
        return True, None
    cell_column = _A1_CELL.fullmatch(price_cell).group(1)
    guidance = approval.get("guidance")
    guidance = guidance if isinstance(guidance, Mapping) else {}
    sheet = proof.get("sheet", guidance.get("sheet"))
    column = proof.get("column", cell_column)
    explicit_version = proof.get("workbook_revision")
    if explicit_version is None:
        explicit_version = proof.get("source_version")
    version = (
        explicit_version if explicit_version is not None
        else approval.get("source_version"))
    explicit_resource = proof.get("resource_id")
    resource_id = (
        explicit_resource if explicit_resource is not None
        else approval.get("resource_id"))
    fingerprint = proof.get("formula_fingerprint")
    anchor_row = proof.get("anchor_row", 1)

    def valid_resource(value: Any) -> bool:
        return (
            (isinstance(value, str) and bool(value.strip()))
            or type(value) is int
        )

    if (not isinstance(sheet, str) or not sheet.strip()
            or not isinstance(column, str)
            or re.fullmatch(r"[A-Z]{1,3}", column) is None
            or column != cell_column
            or not isinstance(version, str) or not version.strip()
            or not valid_resource(resource_id)
            or not isinstance(fingerprint, str) or not fingerprint.strip()
            or len(fingerprint) > 128
            or type(anchor_row) is not int or anchor_row != 1
            or (explicit_version is not None
                and explicit_version != approval.get("source_version"))
            or (explicit_resource is not None
                and explicit_resource != approval.get("resource_id"))):
        return True, None
    guidance_sheet = guidance.get("sheet")
    guidance_cell = guidance.get("cell")
    if (not isinstance(guidance_sheet, str) or not guidance_sheet.strip()
            or not isinstance(guidance_cell, str) or not guidance_cell.strip()
            or _sheet_reference(sheet) != _sheet_reference(guidance_sheet)
            or _cell_reference(guidance_cell) == price_cell
            or (isinstance(guidance.get("revision"), str)
                and guidance["revision"].strip()
                and version != guidance["revision"])):
        return True, None
    return True, {
        "price_treatment": treatment,
        "price_cell": price_cell,
        "price_proof": {
            "resource_id": resource_id,
            "workbook_revision": version,
            "sheet": _sheet_reference(sheet),
            "column": column,
            "formula_fingerprint": fingerprint,
            "anchor_row": 1,
        },
    }


def _freight_guidance_semantics(
    approval: Any, guidance: Any,
) -> dict[str, Any] | None:
    if (not isinstance(approval, Mapping)
            or not isinstance(guidance, Mapping)
            or approval.get("output_role") != ROLE_FREIGHT_AMOUNT):
        return None
    resource_id = guidance.get("resource_id")
    revision = guidance.get("revision")
    sheet = guidance.get("sheet")
    task = guidance.get("task")
    category = guidance.get("category")
    unit = guidance.get("unit")
    maximum = guidance.get("maximum")
    bound = _semantic_decimal(maximum)
    measurement_column = _normalized_freight_column(
        guidance.get("measurement_column"))
    fixed_references = _normalized_freight_references(
        guidance.get("fixed_reference_values"))
    cell = guidance.get("cell")
    cell_match = _A1_CELL.fullmatch(cell) if isinstance(cell, str) else None
    formula = _normalized_freight_formula(guidance.get("formula"))
    currency = approval.get("output_currency")
    estimate_status = approval.get("freight_status")
    price_option_present, price_option = _approval_price_option(approval)
    if (not isinstance(resource_id, str) or not resource_id.strip()
            or not isinstance(revision, str) or not revision.strip()
            or not isinstance(sheet, str) or not sheet.strip()
            or not isinstance(task, str) or not task.strip()
            or not isinstance(category, str) or not category.strip()
            or not isinstance(unit, str) or not unit.strip()
            or bound is None or bound <= 0
            or measurement_column is None or fixed_references is None
            or cell_match is None or formula is None
            or not isinstance(currency, str) or not currency.strip()
            or not isinstance(estimate_status, str)
            or not estimate_status.strip()
            or (price_option_present and price_option is None)):
        return None
    return {
        "role": ROLE_FREIGHT_AMOUNT,
        "currency": currency,
        "estimate_status": estimate_status,
        "source": (resource_id, revision, sheet),
        "scope": (task, category, unit),
        "maximum": maximum,
        "measurement_column": measurement_column,
        "fixed_references": fixed_references,
        "column": cell_match.group(1),
        "cell": cell,
        "formula": formula,
        "price_treatment": (
            price_option["price_treatment"] if price_option else None),
        "price_proof": (
            tuple(sorted(price_option["price_proof"].items()))
            if price_option else None),
    }


def _freight_guidance_equivalent(
    first_approval: Any, first_guidance: Any,
    second_approval: Any, second_guidance: Any,
) -> bool:
    """Compare exact canonical freight fields except row coordinates/formula."""
    first = _freight_guidance_semantics(first_approval, first_guidance)
    second = _freight_guidance_semantics(second_approval, second_guidance)
    if first is None or second is None:
        return False
    for field in (
        "role", "currency", "estimate_status", "source", "scope",
        "maximum", "measurement_column", "fixed_references", "column",
        "price_treatment", "price_proof",
    ):
        if first[field] != second[field]:
            return False
    if first["cell"] == second["cell"]:
        return False
    return (
        _translated_freight_formula(
            second["formula"], second["cell"], first["cell"]) == first["formula"]
        and _translated_freight_formula(
            first["formula"], first["cell"], second["cell"]) == second["formula"]
    )


def _valid_header(header: Any) -> str | None:
    if (not isinstance(header, str) or not header
            or header != header.strip() or header.startswith("_")
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in header)):
        return None
    if not _normalized_header(header):
        return None
    return header


def _positional_header(sheet_columns: Any, cell: Any) -> str | None:
    if not isinstance(sheet_columns, (list, tuple)) or not sheet_columns:
        return None
    index = _column_index(cell)
    if index is None or index >= len(sheet_columns):
        return None
    header = _valid_header(sheet_columns[index])
    if header is None:
        return None
    normalized = _normalized_header(header)
    matches = sum(
        1 for candidate in sheet_columns
        if _valid_header(candidate) is not None
        and _normalized_header(candidate) == normalized
    )
    return header if matches == 1 else None


def _approved_freight_column(
    assignment: Mapping[str, Any], source: Mapping[str, str],
    sheet_columns: Any, lessons: Any,
) -> str | None:
    scope, scope_identity = _scope_identity(assignment)
    if (not scope or scope.get("task") != "quote"
            or not scope.get("category") or not scope.get("unit")
            or not all(scope_identity.values())):
        return None
    try:
        ordered = list(lessons or [])
    except TypeError:
        return None
    candidates = []
    for lesson in ordered:
        approval = _current_approval(
            lesson, role=ROLE_FREIGHT_AMOUNT,
            scope_identity=scope_identity,
            resource_id=source["resource_id"],
            source_version=source["source_version"],
        )
        if approval is None:
            continue
        guidance = approval.get("guidance")
        if not isinstance(guidance, Mapping):
            continue
        if not _freight_column_matches(guidance, scope, source):
            continue
        header = _positional_header(sheet_columns, guidance.get("cell"))
        if header is None:
            continue
        candidates.append((header, approval, guidance))
    if not candidates:
        return None
    header, approval, guidance = candidates[0]
    for other_header, other_approval, other_guidance in candidates[1:]:
        if other_header != header:
            return None
        if not _freight_guidance_equivalent(
                approval, guidance, other_approval, other_guidance):
            return None
    return header


def _journal_freight_lessons(db: Any, assignment: dict) -> list[dict] | None:
    from core.models import AgentRegistry
    from core.student_learning_service import get_agent_lessons

    scope, scope_identity = _scope_identity(assignment)
    agent_id = scope_identity.get("agent_id")
    if not scope or scope.get("task") != "quote" or not agent_id:
        return None
    agent = db.query(AgentRegistry.id).filter(
        AgentRegistry.id == agent_id,
        AgentRegistry.workspace_id == assignment.get("workspace_id"),
        AgentRegistry.tenant_id == assignment.get("tenant_id"),
    ).first()
    if agent is None:
        return None
    lessons = get_agent_lessons(
        db, agent_id, include_workspace=False, include_context_bound=True)
    return _source_checked_lessons(
        db, assignment, lessons, role=ROLE_FREIGHT_AMOUNT)


def approved_freight_column(
    assignment: dict, source: Any, sheet_columns: Any, *, db: Any,
) -> str | None:
    """Return an approved physical freight header without reading amounts.

    The assignment is the pre-launch identity and scope envelope, and
    ``source`` is the trusted resolved source selected for the launch.
    Original approval receipts are verified from the scoped journal before
    the approved guidance column is mapped onto the selected sheet headers.
    """
    if not isinstance(assignment, Mapping) or db is None:
        return None
    scope, scope_identity = _scope_identity(assignment)
    selected_source = _selected_source(source)
    if (selected_source is None
            or not isinstance(sheet_columns, (list, tuple))
            or not sheet_columns or not scope or scope.get("task") != "quote"
            or not scope.get("category") or not scope.get("unit")
            or not all(scope_identity.values())):
        return None
    lessons = _journal_freight_lessons(db, assignment)
    if not lessons:
        return None
    return _approved_freight_column(
        assignment, selected_source, sheet_columns, lessons)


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
        evidence = _verified_step_evidence(
            step_by_id(assignment, visible["step_id"]))
        if evidence is not None:
            receipts.append(evidence)
    return receipts


def _current_approval(
    lesson: dict, *, role: str, scope_identity: dict[str, str],
    **approval_fields: Any,
) -> dict[str, Any] | None:
    """Return the approval only when it is the current unedited journal entry."""
    if not isinstance(lesson, Mapping):
        return None
    approval = lesson.get("provenance")
    if not isinstance(approval, Mapping):
        return None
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
    approval: Any = None,
) -> dict[str, Any]:
    source_ref: dict[str, Any] = {
        "kind": REVIEWED_FORMULA,
        "id": str(lesson["id"]),
        "lesson_revision": str(lesson["revision"]),
        "resource_id": resource_id,
        "source_version": version,
        "step_id": step["step_id"],
        "sha256": canonical_sha256(proof),
    }
    if approval is not None:
        present, option = _approval_price_option(approval)
        if present and option is not None:
            price_proof = option["price_proof"]
            source_ref["price_treatment"] = option["price_treatment"]
            source_ref["price_cell"] = option["price_cell"]
            source_ref["price_sheet"] = price_proof["sheet"]
            source_ref["price_column"] = price_proof["column"]
            source_ref["price_workbook_revision"] = price_proof[
                "workbook_revision"]
            source_ref["price_resource_id"] = price_proof["resource_id"]
            source_ref["price_formula_fingerprint"] = price_proof[
                "formula_fingerprint"]
            source_ref["price_anchor_row"] = price_proof["anchor_row"]
    return source_ref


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
        lessons = _source_checked_lessons(
            db, assignment, lessons, role=ROLE_REPLENISHMENT_QUANTITY)
    return reviewed_quantity_fact(
        assignment, lessons,
        source_step_id=source_step_id,
        output_unit=output_unit,
        rechecked_binding=rechecked_binding,
    )
