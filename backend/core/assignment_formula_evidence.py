"""Formula evidence from an already authorized workbook revision."""
from __future__ import annotations

import asyncio
import hashlib
import math
import re
import sys
from decimal import Decimal, DecimalException
from typing import Any, Dict, List, Mapping, Optional, Tuple

from openpyxl.utils import get_column_letter

from core.formula_engine import CellBook, evaluate_reference, workbook_grid_from_bytes
from core.xlsx_openpyxl_compat import openpyxl_compatible_bytes


class FormulaEvidenceError(ValueError):
    """The workbook could not supply independent formula evidence."""


_APPROXIMATE_TOLERANCE = Decimal("1e-12")
_MAX_REFERENCED_SHEETS = 32
_MAX_SAME_ROW_DEPENDENT_FORMULAS = 32
_CELL_COORDINATE_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d+)$")


def _cell_sort_key(cell: str) -> Tuple[int, str]:
    match = _CELL_COORDINATE_RE.match(str(cell or ""))
    if not match:
        return (1 << 30, str(cell or ""))
    column = 0
    for character in match.group(1).upper():
        column = column * 26 + (ord(character) - 64)
    return (column, str(cell or "").upper())


def _same_coordinate(left_sheet: Any, left_cell: Any,
                     right_sheet: str, right_cell: str) -> bool:
    return (
        " ".join(str(left_sheet or "").strip().strip("'").lower().split())
        == " ".join(str(right_sheet or "").strip().strip("'").lower().split())
        and str(left_cell or "").strip().replace("$", "").upper()
        == str(right_cell or "").strip().replace("$", "").upper()
    )


def _same_row_formula_dependents(
    book: CellBook,
    sheet_name: str,
    row: int,
    selected_cell: str,
    provider: Any,
) -> List[Dict[str, str]]:
    """Bounded same-row formula evidence using the existing evaluator.

    Only coordinates and the relation status are published; evaluated values,
    formulas, steps and dependency values stay out of this evidence. A formula
    cell whose evaluation is incomplete or substituted is retained as
    ``unresolved`` so callers never infer independence from a partial result.
    """
    selected = str(selected_cell or "").replace("$", "").upper()
    book_name = str(getattr(book, "name", "") or sheet_name)
    formula_cells = set(getattr(book, "formulas", None) or {})
    known_formula_cells = getattr(book, "formula_cells", None)
    if known_formula_cells is not None:
        formula_cells.update(known_formula_cells)
    candidates: List[str] = []
    for key in formula_cells:
        cell = str(key or "").replace("$", "").upper()
        if cell == selected:
            continue
        match = _CELL_COORDINATE_RE.match(cell)
        if not match or int(match.group(2)) != int(row):
            continue
        candidates.append(cell)
    candidates.sort(key=_cell_sort_key)

    entries: List[Dict[str, str]] = []
    for index, cell in enumerate(candidates):
        if index >= _MAX_SAME_ROW_DEPENDENT_FORMULAS:
            status = "unresolved"
        else:
            try:
                evaluation = evaluate_reference(
                    sheet_name, cell, book, provider,
                    row_of_interest=row, cached_value=None,
                )
                depends_on_selected = any(
                    _same_coordinate(
                        dependency.sheet, dependency.cell,
                        book_name, selected)
                    for dependency in evaluation.dependencies
                )
                if depends_on_selected:
                    status = "dependent"
                elif evaluation.status == "computed":
                    status = "independent"
                else:
                    status = "unresolved"
            except Exception:  # noqa: BLE001 — fail closed, never leak values
                status = "unresolved"
        entries.append({
            "sheet": book_name,
            "cell": cell,
            "status": status,
        })
    return entries


def _referenced_sheet_provider(content: bytes):
    """Lazily materialize only directly referenced local worksheets."""
    cache: Dict[str, Optional[CellBook]] = {}

    def provide(sheet_name: str) -> Optional[CellBook]:
        if not isinstance(sheet_name, str) or not sheet_name:
            return None
        if "[" in sheet_name or "]" in sheet_name:
            return None
        if sheet_name in cache:
            return cache[sheet_name]
        if len(cache) >= _MAX_REFERENCED_SHEETS:
            return None
        try:
            grid = workbook_grid_from_bytes(content, sheet_name=sheet_name)
            slot = grid.get(" ".join(sheet_name.lower().split()))
            if slot is None:
                book = None
            else:
                formulas = slot["formulas"]
                formula_cells = slot.get("formula_cells")
                # A formula cell whose body the scoped reader could not
                # expose must stay incomplete: never publish its stored
                # cache as a literal operand.
                values = {
                    key: value for key, value in slot["values"].items()
                    if not formula_cells or key not in formula_cells
                    or key in formulas
                }
                book = CellBook(
                    sheet_name, formulas, values,
                    source="workbook", formula_cells=formula_cells,
                    cell_types=slot.get("cell_types"),
                    complete=bool(slot.get("complete_sheet", False)),
                )
        except Exception:  # noqa: BLE001 — a missing/invalid sheet is unresolved
            book = None
        cache[sheet_name] = book
        return book

    return provide


def _finite_decimal(raw: Any) -> Optional[Decimal]:
    try:
        value = Decimal(raw)
    except (DecimalException, TypeError, ValueError, OverflowError):
        return None
    return value if value.is_finite() else None


def _cached_value_agrees(cached: Any, computed: Decimal) -> Tuple[bool, bool]:
    """Return whether values agree, and whether the bounded fallback was used."""
    cached_decimal = _finite_decimal(cached)
    computed_decimal = _finite_decimal(computed)
    if cached_decimal is None or computed_decimal is None:
        return False, False
    if cached_decimal == computed_decimal:
        return True, False
    if cached_decimal.is_zero() or computed_decimal.is_zero():
        return False, False
    if (cached_decimal > 0) != (computed_decimal > 0):
        return False, False
    try:
        if abs(cached_decimal - computed_decimal) > _APPROXIMATE_TOLERANCE:
            return False, False
    except DecimalException:
        return False, False
    try:
        cached_float = float(cached_decimal)
        computed_float = float(computed_decimal)
    except (DecimalException, TypeError, ValueError, OverflowError):
        return False, False
    if not (math.isfinite(cached_float) and math.isfinite(computed_float)):
        return False, False
    if (cached_float == 0.0 or computed_float == 0.0
            or abs(cached_float) < sys.float_info.min
            or abs(computed_float) < sys.float_info.min):
        return False, False
    if (cached_float == computed_float
            or cached_float == math.nextafter(computed_float, cached_float)):
        return True, True
    return False, False


def workbook_formula_evidence(
    content: bytes, sheet: str, row: int, column: int, revision: str,
) -> Dict[str, Any]:
    """Recompute one cell from prepared workbook bytes and its worksheet inputs."""
    try:
        grid = workbook_grid_from_bytes(content, sheet_name=sheet)
    except Exception:  # noqa: BLE001 — reader errors may contain source values
        raise FormulaEvidenceError("The selected worksheet could not be read.") from None
    slot = grid[" ".join(sheet.lower().split())]
    cell = f"{get_column_letter(column)}{row}"
    formula = slot["formulas"].get(cell)
    if not formula:
        raise FormulaEvidenceError("The selected cell has no readable formula.")
    book = CellBook(
        sheet, slot["formulas"], slot["values"],
        source="workbook", formula_cells=slot["formula_cells"],
        cell_types=slot.get("cell_types"),
        complete=bool(slot.get("complete_sheet", False)),
    )
    cached = slot["values"].get(cell)
    provider = _referenced_sheet_provider(content)
    result = evaluate_reference(
        sheet, cell, book, provider,
        row_of_interest=row, cached_value=cached,
    )
    value = result.value
    if result.status != "computed" or value is None or not value.is_finite():
        raise FormulaEvidenceError("The formula could not be recomputed from its inputs.")
    approximate = False
    if cached not in (None, ""):
        agrees, approximate = _cached_value_agrees(cached, value)
        if not agrees:
            raise FormulaEvidenceError("The formula disagrees with the stored workbook value.")
    dependents = _same_row_formula_dependents(
        book, sheet, row, cell, provider)
    return {
        "cell": f"{sheet}!{cell}",
        "formula": formula,
        "computation": str(value),
        "cached_value": result.cached_value,
        "approximate_cached_match": approximate,
        "dependencies": [dependency.to_dict() for dependency in result.dependencies],
        "same_row_formula_dependents": dependents,
        "steps": result.steps,
        "workbook_revision": revision,
    }


async def connected_workbook_formula_evidence(
    resolved: Mapping[str, Any], row_number: int, column_position: int,
) -> Dict[str, Any]:
    """Re-read the exact authorized WorkDrive bytes before showing the calculation."""
    from core.pricing_calculation import _download_workbook_bytes

    if resolved.get("source") != "zoho_workdrive":
        raise FormulaEvidenceError("This connector cannot supply workbook formulas.")
    sheet = resolved.get("sheet")
    scope = resolved.get("access_scope") or {}
    user_id = scope.get("user_id")
    workspace = resolved.get("workspace_id")
    external_id = resolved.get("external_id")
    if not (sheet and user_id and workspace and external_id) or scope.get("workspace_id") != workspace:
        raise FormulaEvidenceError("The authorized source identity is incomplete.")
    content = await _download_workbook_bytes(user_id, external_id, workspace)
    if not content:
        raise FormulaEvidenceError("The authorized workbook could not be downloaded.")
    revision = hashlib.sha1(content).hexdigest()
    if revision != resolved.get("source_version"):
        raise FormulaEvidenceError("The workbook changed since this assignment selected it.")
    compatible = await asyncio.to_thread(openpyxl_compatible_bytes, content)
    return await asyncio.to_thread(
        workbook_formula_evidence, compatible or content, sheet,
        row_number, column_position, revision,
    )
