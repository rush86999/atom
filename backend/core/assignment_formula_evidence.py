"""Formula evidence from an already authorized workbook revision."""
from __future__ import annotations

import asyncio
import hashlib
import math
import re
import sys
from collections.abc import Mapping as MappingABC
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
_MAX_WORKBOOK_FORMULA_REVIEW_CANDIDATES = 8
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


def _unquote_sheet_name(value: Any) -> str:
    text = str(value or "").strip()
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        text = text[1:-1].replace("''", "'")
    return text.strip()


def _sheet_key(value: Any) -> str:
    return " ".join(
        str(value or "").strip().strip("'").lower().split())


def _split_qualified_cell(value: Any) -> Tuple[str, str]:
    text = str(value or "").strip()
    sheet = ""
    cell = text
    if "!" in text:
        sheet_text, cell_text = text.rsplit("!", 1)
        sheet = _unquote_sheet_name(sheet_text)
        cell = cell_text
    return sheet, str(cell or "").strip().replace("$", "").upper()


def _column_index(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value or "").strip()
    if not text:
        return None
    if text.isdigit():
        number = int(text)
        return number if number > 0 else None
    if re.fullmatch(r"[A-Za-z]{1,3}", text):
        index = 0
        for character in text.upper():
            index = index * 26 + (ord(character) - 64)
        return index
    return None


def _review_header(entry: Any) -> Optional[str]:
    if not isinstance(entry, str):
        return None
    text = entry.strip()
    if not text or text.startswith("_"):
        return None
    if " ".join(text.casefold().split()) in {
        "unknown", "internal", "none", "null", "n/a", "na",
    }:
        return None
    return text


def _review_headers(sheet_columns: Any) -> Dict[int, str]:
    if not isinstance(sheet_columns, (list, tuple)):
        return {}
    headers: Dict[int, str] = {}
    for offset, entry in enumerate(sheet_columns):
        header = _review_header(entry)
        if header is not None:
            headers[offset + 1] = header
    counts: Dict[str, int] = {}
    for header in headers.values():
        key = " ".join(header.casefold().split())
        counts[key] = counts.get(key, 0) + 1
    return {
        index: header for index, header in headers.items()
        if counts[" ".join(header.casefold().split())] == 1
    }


def workbook_formula_review_candidates(
    price_proof: Any, sheet_columns: Any,
) -> List[Dict[str, str]]:
    """Return bounded same-row formula candidates from a verified price proof.

    Only the trusted positional header, exact sheet/cell coordinates and the
    proven relationship are exposed. Values, formulas, inferred roles,
    amounts and approval never enter this evidence.
    """
    if not isinstance(price_proof, MappingABC):
        return []
    proof = price_proof
    price_sheet, price_cell = _split_qualified_cell(proof.get("cell"))
    price_match = _CELL_COORDINATE_RE.match(price_cell)
    if not price_sheet or not price_match:
        return []
    price_row = int(price_match.group(2))
    price_sheet_key = _sheet_key(price_sheet)

    candidates: Dict[str, Dict[str, bool]] = {}

    def note(raw_sheet: Any, raw_cell: Any, *,
             used_by: bool = False, uses: bool = False) -> None:
        cell_sheet, cell = _split_qualified_cell(raw_cell)
        if cell_sheet:
            if _sheet_key(cell_sheet) != price_sheet_key:
                return
        elif raw_sheet is not None and str(raw_sheet).strip():
            if _sheet_key(raw_sheet) != price_sheet_key:
                return
        else:
            return
        match = _CELL_COORDINATE_RE.match(cell)
        if not match or int(match.group(2)) != price_row:
            return
        if cell == price_cell:
            return
        entry = candidates.setdefault(
            cell, {"used_by": False, "uses": False})
        if used_by:
            entry["used_by"] = True
        if uses:
            entry["uses"] = True

    dependencies = proof.get("dependencies")
    if isinstance(dependencies, (list, tuple)):
        for item in dependencies:
            if not isinstance(item, MappingABC):
                continue
            if item.get("role") != "intermediate":
                continue
            note(item.get("sheet"), item.get("cell"), used_by=True)

    dependents = proof.get("same_row_formula_dependents")
    if isinstance(dependents, (list, tuple)):
        for item in dependents:
            if not isinstance(item, MappingABC):
                continue
            status = str(item.get("status") or "").strip().lower()
            note(
                item.get("sheet"), item.get("cell"),
                uses=status == "dependent",
            )

    ordered = sorted(
        candidates.items(),
        key=lambda pair: (
            0 if pair[1]["used_by"] else 1,
            _cell_sort_key(pair[0]),
        ),
    )
    headers = _review_headers(sheet_columns)
    review: List[Dict[str, str]] = []
    for cell, relations in ordered:
        if len(review) >= _MAX_WORKBOOK_FORMULA_REVIEW_CANDIDATES:
            break
        match = _CELL_COORDINATE_RE.match(cell)
        if not match:
            continue
        column_index = 0
        for character in match.group(1).upper():
            column_index = column_index * 26 + (ord(character) - 64)
        header = headers.get(column_index)
        if header is None:
            continue
        relationship = (
            "used_by_price" if relations["used_by"]
            else "uses_price" if relations["uses"]
            else "unresolved"
        )
        review.append({
            "header": header,
            "sheet": price_sheet,
            "cell": cell,
            "relationship": relationship,
        })
    return review


def row_formula_review_candidates(
    formulas: Any, sheet: Any, row: Any, sheet_columns: Any,
) -> List[Dict[str, str]]:
    """Return bounded same-row formula positions from an authorized sheet read.

    ``formulas`` maps cell coordinates to expressions in the pinned sidecar;
    ``sheet`` and ``row`` have already been verified by the caller. Only
    positions with a unique valid positional header are published, in physical
    order, with an unresolved relationship. Values and expressions never enter
    this evidence.
    """
    if not isinstance(formulas, MappingABC):
        return []
    try:
        target_row = int(row)
    except (TypeError, ValueError, OverflowError):
        return []
    cells: Dict[str, int] = {}
    for key in formulas:
        cell = str(key or "").replace("$", "").upper()
        match = _CELL_COORDINATE_RE.match(cell)
        if not match or int(match.group(2)) != target_row:
            continue
        column_index = _column_index(match.group(1))
        if column_index is not None:
            cells[cell] = column_index
    headers = _review_headers(sheet_columns)
    sheet_name = _unquote_sheet_name(sheet)
    review: List[Dict[str, str]] = []
    for cell in sorted(cells, key=_cell_sort_key):
        if len(review) >= _MAX_WORKBOOK_FORMULA_REVIEW_CANDIDATES:
            break
        header = headers.get(cells[cell])
        if header is None:
            continue
        review.append({
            "header": header,
            "sheet": sheet_name,
            "cell": cell,
            "relationship": "unresolved",
        })
    return review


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
