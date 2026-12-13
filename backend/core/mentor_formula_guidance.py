"""Build and apply scoped mentor guidance from verified formula receipts."""
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Mapping

from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.formula.translate import Translator, TranslatorError
from openpyxl.utils.cell import coordinate_from_string


def _decimal(value: Any) -> Decimal:
    if not isinstance(value, str) or len(value) > 80:
        raise ValueError("Formula guidance requires an exact decimal.")
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise ValueError("Formula guidance requires an exact decimal.") from None
    if not number.is_finite():
        raise ValueError("Formula guidance requires finite measurements.")
    return number


def _cell(address: str) -> tuple[str, int]:
    if not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}", address):
        raise ValueError("Formula guidance requires a workbook cell address.")
    return coordinate_from_string(address)


def _inputs(
    proof: Mapping[str, Any], sheet: str, address: str, measurement_cell: str,
) -> tuple[Decimal, dict[str, Decimal]]:
    measured = []
    references = {}
    for dependency in proof.get("dependencies") or []:
        cell = dependency.get("cell") or ""
        role = dependency.get("role")
        if dependency.get("sheet") != sheet:
            raise ValueError("Formula guidance requires inputs on the reviewed sheet.")
        if cell == address and role == "intermediate":
            continue
        _cell(cell)
        value = _decimal(dependency.get("value"))
        if cell == measurement_cell and role == "input":
            measured.append(value)
        elif role == "reference" and cell not in references:
            references[cell] = value
        else:
            raise ValueError("The formula uses inputs outside the reviewed measurement and references.")
    if len(measured) != 1:
        raise ValueError("Select the exact measurement input used by the formula.")
    return measured[0], references


def build_guidance(
    proof: Mapping[str, Any], resource_id: str, task: str, category: str,
    unit: str, maximum: str, measurement_cell: str,
) -> dict[str, Any]:
    """Bind the reviewed formula to its source, scope, inputs and exclusive bound."""
    if not all(isinstance(value, str) and value.strip() for value in (
        resource_id, task, category, unit, proof.get("workbook_revision"),
    )):
        raise ValueError("Source revision, task, category and unit are required.")
    sheet, _, address = (proof.get("cell") or "").rpartition("!")
    formula = proof.get("formula") or ""
    if not sheet or not formula.startswith("="):
        raise ValueError("The selected cell has no reviewable formula.")
    _, row = _cell(address)
    measurement_column, measurement_row = _cell(measurement_cell)
    if measurement_row != row:
        raise ValueError("The selected measurement must be on the formula row.")
    bound = _decimal(maximum)
    measured, references = _inputs(proof, sheet, address, measurement_cell)
    if not Decimal(0) < measured < bound:
        raise ValueError("The reviewed measurement must be positive and below the approved limit.")
    _decimal(proof.get("computation"))
    return {
        "resource_id": resource_id, "revision": proof["workbook_revision"],
        "task": task, "category": category, "unit": unit, "sheet": sheet,
        "maximum": str(bound), "measurement_column": measurement_column,
        "cell": address, "formula": formula,
        "fixed_reference_values": {cell: str(value) for cell, value in references.items()},
    }


def evaluate_guidance(
    guidance: Mapping[str, Any], proof: Mapping[str, Any], resource_id: str,
    task: str, category: str, unit: str,
) -> str | None:
    """Return the verified computation only for a new eligible formula receipt."""
    sheet, _, address = (proof.get("cell") or "").rpartition("!")
    expected = {
        "resource_id": resource_id, "revision": proof.get("workbook_revision"),
        "task": task, "category": category, "unit": unit, "sheet": sheet,
    }
    if any(not value or guidance.get(key) != value for key, value in expected.items()):
        return None
    try:
        column, row = _cell(address)
        reviewed_column, _ = _cell(guidance["cell"])
        if column != reviewed_column:
            return None
        expected_formula = Translator(
            guidance["formula"], origin=guidance["cell"]).translate_formula(address)
        if expected_formula != proof.get("formula"):
            return None
        measured, references = _inputs(
            proof, sheet, address, f"{guidance['measurement_column']}{row}")
        approved = {
            cell: _decimal(value)
            for cell, value in guidance["fixed_reference_values"].items()
        }
        if references != approved or not Decimal(0) < measured < _decimal(guidance["maximum"]):
            return None
        return str(_decimal(proof.get("computation")))
    except (KeyError, TypeError, ValueError, TokenizerError, TranslatorError):
        return None
