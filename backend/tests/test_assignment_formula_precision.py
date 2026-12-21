import math
import re
import sys
import unittest
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from unittest import mock
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook

from core import assignment_formula_evidence as evidence_module
from core.assignment_formula_evidence import (
    FormulaEvidenceError,
    workbook_formula_evidence,
)


class CachedValueComparisonTests(unittest.TestCase):
    def assert_agrees(self, cached, computed, expected):
        self.assertEqual(
            evidence_module._cached_value_agrees(cached, computed), expected,
            f"cached={cached!r} computed={computed!r}",
        )

    def test_adjacent_float_strings_are_accepted_on_both_sides(self):
        computed = Decimal("127.5")
        for neighbor in (
            math.nextafter(127.5, math.inf),
            math.nextafter(127.5, -math.inf),
        ):
            with self.subTest(neighbor=neighbor):
                self.assert_agrees(str(neighbor), computed, (True, True))

    def test_negative_adjacent_float_string_is_accepted(self):
        computed = Decimal("-127.5")
        neighbor = math.nextafter(-127.5, math.inf)
        self.assert_agrees(str(neighbor), computed, (True, True))

    def test_two_float_steps_away_is_rejected(self):
        computed = Decimal("127.5")
        for toward in (math.inf, -math.inf):
            neighbor = math.nextafter(math.nextafter(127.5, toward), toward)
            with self.subTest(neighbor=neighbor):
                self.assert_agrees(str(neighbor), computed, (False, False))

    def test_one_cent_at_large_values_is_rejected_even_when_floats_collide(self):
        computed = Decimal("1000000000000000.00")
        cached = "1000000000000000.01"
        self.assertEqual(float(computed), float(Decimal(cached)))
        self.assert_agrees(cached, computed, (False, False))

    def test_nonfinite_values_are_rejected(self):
        for computed in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
            self.assert_agrees(str(computed), computed, (False, False))
        for cached in ("NaN", "sNaN", "Infinity", "-Infinity", float("nan"), float("inf")):
            self.assert_agrees(cached, Decimal("127.5"), (False, False))

    def test_zero_requires_exact_equality_and_not_approximation(self):
        self.assert_agrees("0.000", Decimal("0"), (True, False))
        self.assert_agrees("-0", Decimal("0"), (True, False))
        self.assert_agrees("1e-13", Decimal("0"), (False, False))
        self.assert_agrees("0", Decimal("1e-13"), (False, False))

    def test_subnormal_floats_are_rejected(self):
        subnormal = math.nextafter(sys.float_info.min, 0.0)
        self.assert_agrees(str(subnormal), Decimal(str(sys.float_info.min)), (False, False))
        self.assert_agrees(str(subnormal), Decimal(str(subnormal)), (True, False))
        other = math.nextafter(subnormal, 0.0)
        self.assert_agrees(str(other), Decimal(str(subnormal)), (False, False))

    def test_opposite_signs_are_rejected_despite_small_difference(self):
        self.assert_agrees("0.0000000000001", Decimal("-0.0000000000001"), (False, False))
        self.assert_agrees("-0.0000000000001", Decimal("0.0000000000001"), (False, False))

    def test_bad_inputs_and_overflow_are_contained(self):
        for bad in (None, "", "not-a-number", " ", object(), [], {}):
            self.assert_agrees(bad, Decimal("127.5"), (False, False))
        huge = Decimal("1e1000000")
        self.assert_agrees("1e1000000", huge, (True, False))
        self.assert_agrees("1e1000001", huge, (False, False))

    def _public_evidence(self, cached, computed):
        cell = "A1"
        grid = {
            "sheet1": {
                "formulas": {cell: "=1/2"},
                "values": {cell: cached},
                "formula_cells": {cell},
            },
        }
        result = SimpleNamespace(
            value=computed,
            status="computed",
            cached_value=cached,
            dependencies=[],
            steps=[{"step": "constant"}],
        )
        with (
            mock.patch.object(evidence_module, "workbook_grid_from_bytes", return_value=grid),
            mock.patch.object(evidence_module, "CellBook", return_value=object()),
            mock.patch.object(evidence_module, "evaluate_reference", return_value=result),
        ):
            return evidence_module.workbook_formula_evidence(
                b"workbook", "Sheet1", 1, 1, "revision-1",
            )

    def test_public_helper_audits_exact_and_approximate_matches(self):
        exact = self._public_evidence("127.5", Decimal("127.5"))
        self.assertIs(exact["approximate_cached_match"], False)
        self.assertEqual(exact["computation"], "127.5")
        self.assertEqual(exact["cached_value"], "127.5")

        approximate = self._public_evidence("127.49999999999999", Decimal("127.5"))
        self.assertIs(approximate["approximate_cached_match"], True)
        self.assertEqual(approximate["computation"], "127.5")
        self.assertEqual(approximate["cached_value"], "127.49999999999999")
        self.assertEqual(approximate["steps"], [{"step": "constant"}])

    def test_public_helper_rejects_mismatch_and_malformed_cache(self):
        for cached in ("127.49999999999997", "not-a-number"):
            with self.subTest(cached=cached):
                with self.assertRaises(FormulaEvidenceError):
                    self._public_evidence(cached, Decimal("127.5"))


def _xlsx_with_cached(cached: str) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sheet1"
    sheet["A1"] = 0.1
    sheet["A2"] = 0.2
    sheet["B1"] = "=A1+A2"
    raw = BytesIO()
    workbook.save(raw)
    replacement = f'<c r="B1"><f>A1+A2</f><v>{cached}</v></c>'.encode()
    patched = BytesIO()
    with ZipFile(BytesIO(raw.getvalue())) as source, ZipFile(
        patched, "w", ZIP_DEFLATED
    ) as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                data, count = re.subn(
                    rb'<c r="B1".*?</c>', replacement, data, count=1, flags=re.DOTALL
                )
                assert count == 1
            target.writestr(info, data)
    return patched.getvalue()


def test_workbook_accepts_cached_float_representation_and_keeps_both_values():
    cached = "0.30000000000000004"
    proof = workbook_formula_evidence(
        _xlsx_with_cached(cached), "Sheet1", 1, 2, "revision-1"
    )
    assert proof["cell"] == "Sheet1!B1"
    assert proof["formula"] == "=A1+A2"
    assert proof["computation"] == "0.3"
    assert proof["cached_value"] == cached
    assert proof["workbook_revision"] == "revision-1"


def test_workbook_rejects_stale_cached_value():
    with pytest.raises(FormulaEvidenceError, match="disagrees"):
        workbook_formula_evidence(
            _xlsx_with_cached("0.31"), "Sheet1", 1, 2, "revision-1"
        )


def _xlsx_bytes(sheets):
    workbook = Workbook()
    first = True
    for title, cells in sheets:
        if first:
            sheet = workbook.active
            sheet.title = title
            first = False
        else:
            sheet = workbook.create_sheet(title)
        for coordinate, value in cells.items():
            sheet[coordinate] = value
    out = BytesIO()
    workbook.save(out)
    return out.getvalue()


def _xlsx_with_cached_formulas(sheets, cached_by_sheet):
    content = _xlsx_bytes(sheets)
    out = BytesIO()
    with ZipFile(BytesIO(content)) as source, ZipFile(
        out, "w", ZIP_DEFLATED
    ) as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename.startswith("xl/worksheets/sheet") and info.filename.endswith(".xml"):
                index = int(info.filename[len("xl/worksheets/sheet"):-len(".xml")]) - 1
                title = sheets[index][0]
                for coordinate, cached in cached_by_sheet.get(title, {}).items():
                    pattern = re.compile(
                        rb'<c r="' + re.escape(coordinate.encode()) + rb'"[^>]*>.*?</c>',
                        re.DOTALL,
                    )

                    def cache_value(match, cached=cached):
                        cell_xml = re.sub(
                            rb"<v>.*?</v>", b"", match.group(0), flags=re.DOTALL
                        )
                        return (
                            cell_xml[:-4]
                            + b"<v>"
                            + str(cached).encode()
                            + b"</v></c>"
                        )

                    data, count = pattern.subn(cache_value, data, count=1)
                    assert count == 1, (title, coordinate)
            target.writestr(info, data)
    return out.getvalue()


def test_cross_sheet_quoted_hyphenated_absolute_scalar_is_lazy_and_scoped():
    content = _xlsx_bytes([
        ("Summary", {"B2": "='Exchange-Index'!$H$4"}),
        ("Exchange-Index", {"H4": 12.5}),
        ("Unrelated-Tab", {"A1": 500}),
    ])
    with mock.patch.object(
        evidence_module,
        "workbook_grid_from_bytes",
        wraps=evidence_module.workbook_grid_from_bytes,
    ) as loader:
        proof = workbook_formula_evidence(content, "Summary", 2, 2, "revision-1")
    assert proof["cell"] == "Summary!B2"
    assert proof["formula"] == "='Exchange-Index'!$H$4"
    assert proof["computation"] == "12.5"
    referenced = [
        dep for dep in proof["dependencies"]
        if dep["sheet"] == "Exchange-Index" and dep["cell"] == "H4"
    ]
    assert len(referenced) == 1
    assert referenced[0]["role"] == "reference"
    assert referenced[0]["value"] == "12.5"
    assert [call.kwargs["sheet_name"] for call in loader.call_args_list] == [
        "Summary",
        "Exchange-Index",
    ]
    assert all(call.args == (content,) for call in loader.call_args_list)


def test_repeated_cross_sheet_dependencies_share_one_cached_sheet_read():
    content = _xlsx_bytes([
        (
            "Summary",
            {"B2": "='Cost-Data'!$A$1+'Cost-Data'!$A$2+'Cost-Data'!$A$1"},
        ),
        ("Cost-Data", {"A1": 2, "A2": 3}),
    ])
    with mock.patch.object(
        evidence_module,
        "workbook_grid_from_bytes",
        wraps=evidence_module.workbook_grid_from_bytes,
    ) as loader:
        proof = workbook_formula_evidence(content, "Summary", 2, 2, "revision-1")
    assert proof["computation"] == "7"
    assert [call.kwargs["sheet_name"] for call in loader.call_args_list] == [
        "Summary",
        "Cost-Data",
    ]
    dependencies = [
        dep for dep in proof["dependencies"]
        if dep["sheet"] == "Cost-Data"
    ]
    assert [(dep["cell"], dep["value"]) for dep in dependencies] == [
        ("A1", "2"),
        ("A2", "3"),
    ]


def test_same_cell_coordinate_on_different_sheets_stays_sheet_qualified():
    content = _xlsx_bytes([
        (
            "Summary",
            {
                "B2": "='Input-Data'!$B$2",
                "C2": "='Input-Data'!$D$2",
                "D2": 100,
            },
        ),
        ("Input-Data", {"B2": 2, "D2": 3}),
    ])
    same_coordinate = workbook_formula_evidence(
        content, "Summary", 2, 2, "revision-1"
    )
    assert same_coordinate["computation"] == "2"
    assert any(
        dep["sheet"] == "Input-Data" and dep["cell"] == "B2"
        and dep["value"] == "2"
        for dep in same_coordinate["dependencies"]
    )
    shadowed_primary = workbook_formula_evidence(
        content, "Summary", 2, 3, "revision-1"
    )
    assert shadowed_primary["computation"] == "3"
    assert any(
        dep["sheet"] == "Input-Data" and dep["cell"] == "D2"
        and dep["value"] == "3"
        for dep in shadowed_primary["dependencies"]
    )


def test_missing_cross_sheet_sheet_or_cell_has_no_stored_fallback():
    missing_sheet = _xlsx_with_cached_formulas(
        [("Summary", {"B2": "='Missing-Tab'!$A$1"})],
        {"Summary": {"B2": "99"}},
    )
    with mock.patch.object(
        evidence_module,
        "workbook_grid_from_bytes",
        wraps=evidence_module.workbook_grid_from_bytes,
    ) as loader:
        with pytest.raises(FormulaEvidenceError, match="could not be recomputed"):
            workbook_formula_evidence(missing_sheet, "Summary", 2, 2, "revision-1")
    assert [call.kwargs["sheet_name"] for call in loader.call_args_list] == [
        "Summary",
        "Missing-Tab",
    ]

    missing_cell = _xlsx_with_cached_formulas(
        [
            ("Summary", {"B2": "='Input-Data'!$Z$99"}),
            ("Input-Data", {"A1": 1}),
        ],
        {"Summary": {"B2": "99"}},
    )
    with mock.patch.object(
        evidence_module,
        "workbook_grid_from_bytes",
        wraps=evidence_module.workbook_grid_from_bytes,
    ) as loader:
        with pytest.raises(FormulaEvidenceError, match="could not be recomputed"):
            workbook_formula_evidence(missing_cell, "Summary", 2, 2, "revision-1")
    assert [call.kwargs["sheet_name"] for call in loader.call_args_list] == [
        "Summary",
        "Input-Data",
    ]


def test_cross_sheet_cycle_is_rejected_without_stored_fallback():
    content = _xlsx_with_cached_formulas(
        [
            ("Summary", {"A1": "='Loop-Data'!$A$1"}),
            ("Loop-Data", {"A1": "='Summary'!$A$1"}),
        ],
        {"Summary": {"A1": "99"}, "Loop-Data": {"A1": "99"}},
    )
    with mock.patch.object(
        evidence_module,
        "workbook_grid_from_bytes",
        wraps=evidence_module.workbook_grid_from_bytes,
    ) as loader:
        with pytest.raises(FormulaEvidenceError, match="could not be recomputed"):
            workbook_formula_evidence(content, "Summary", 1, 1, "revision-1")
    assert [call.kwargs["sheet_name"] for call in loader.call_args_list] == [
        "Summary",
        "Loop-Data",
    ]


def test_external_workbook_reference_is_rejected_without_loading_other_sheets():
    content = _xlsx_with_cached_formulas(
        [
            ("Summary", {"B2": "='[Other.xlsx]Exchange-Index'!$A$1"}),
            ("Exchange-Index", {"A1": 5}),
        ],
        {"Summary": {"B2": "5"}},
    )
    with mock.patch.object(
        evidence_module,
        "workbook_grid_from_bytes",
        wraps=evidence_module.workbook_grid_from_bytes,
    ) as loader:
        with pytest.raises(FormulaEvidenceError, match="could not be recomputed"):
            workbook_formula_evidence(content, "Summary", 2, 2, "revision-1")
    assert [call.kwargs["sheet_name"] for call in loader.call_args_list] == [
        "Summary",
    ]
