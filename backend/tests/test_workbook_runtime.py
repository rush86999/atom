"""
Tests for the workbook runtime — formula evaluation, structural ops, rendering.

Verifies the runtime can evaluate formulas, insert rows with reference
maintenance, and render to HTML. Tests run against whichever engine is
available (LibreOffice > formulas > openpyxl fallback).
"""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook


@pytest.fixture
def sample_workbook(tmp_path):
    """Create a workbook with formulas for testing."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws["A1"] = 10
    ws["A2"] = 20
    ws["A3"] = 30
    ws["A4"] = "=SUM(A1:A3)"
    ws["A5"] = "=AVERAGE(A1:A3)"
    ws["B1"] = "=A1*2"
    ws["B2"] = "=IF(A1>5, \"big\", \"small\")"

    file_path = tmp_path / "test.xlsx"
    wb.save(file_path)
    return file_path


def _extracted_lifespan_prewarm_branch_source() -> str:
    """Extract the real opt-in warm-up branch from the API lifespan source."""
    import ast

    source_path = Path(__file__).resolve().parents[1] / "main_api_app.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(source_path))
    branches = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        test_source = ast.get_source_segment(source, node.test) or ""
        if "ATOM_PREWARM_WORKBOOK_FORMULAS" not in test_source:
            continue
        segment = ast.get_source_segment(source, node)
        awaits_prewarm = any(
            isinstance(child, ast.Await)
            and isinstance(child.value, ast.Call)
            and isinstance(child.value.func, ast.Name)
            and child.value.func.id == "prewarm_workbook_formulas"
            for child in ast.walk(node)
        )
        if segment and awaits_prewarm:
            branches.append(segment)
    assert len(branches) == 1, (
        "expected exactly one lifespan workbook-formula prewarm branch"
    )
    return branches[0]


async def _execute_extracted_lifespan_prewarm_branch(logger, *, is_test_mode):
    """Compile and execute the extracted branch as an async function body."""
    import textwrap

    branch = textwrap.indent(_extracted_lifespan_prewarm_branch_source(), "    ")
    script = "async def _lifespan_prewarm_branch():\n" + branch
    code = compile(script, "<extracted-lifespan-prewarm-branch>", "exec")
    namespace = {
        "os": os,
        "logger": logger,
        "is_test_mode": is_test_mode,
    }
    exec(code, namespace)
    await namespace["_lifespan_prewarm_branch"]()


class TestWorkbookRuntime:

    def test_runtime_exists(self):
        from core.workbook_runtime import WorkbookRuntime
        assert WorkbookRuntime is not None

    def test_singleton(self):
        from core.workbook_runtime import get_workbook_runtime
        r1 = get_workbook_runtime()
        r2 = get_workbook_runtime()
        assert r1 is r2

    def test_engine_reported(self):
        from core.workbook_runtime import get_workbook_runtime
        runtime = get_workbook_runtime()
        engine = runtime.engine
        assert engine in ("libreoffice", "formulas", "openpyxl")

    def test_can_evaluate_flag(self):
        from core.workbook_runtime import get_workbook_runtime
        runtime = get_workbook_runtime()
        # can_evaluate should be True for libreoffice/formulas, False for bare openpyxl
        if runtime.engine == "openpyxl":
            assert runtime.can_evaluate is False
        else:
            assert runtime.can_evaluate is True

    @pytest.mark.asyncio
    async def test_recalculate_does_not_crash(self, sample_workbook):
        """Recalculate should run without error regardless of engine."""
        from core.workbook_runtime import get_workbook_runtime
        runtime = get_workbook_runtime()
        result = await runtime.recalculate(sample_workbook)
        assert result.exists()

    @pytest.mark.asyncio
    async def test_get_evaluated_range(self, sample_workbook):
        """get_evaluated_range returns cell values."""
        from core.workbook_runtime import get_workbook_runtime
        runtime = get_workbook_runtime()
        result = await runtime.get_evaluated_range(sample_workbook, "Sheet1", "A1", "A3")
        assert result["success"] is True
        assert len(result["values"]) >= 1

    @pytest.mark.asyncio
    async def test_get_evaluated_range_reports_python_fallback(self, sample_workbook):
        """Native failure with Python fallback reports the actual producer."""
        from unittest.mock import AsyncMock, patch
        from core.workbook_runtime import WorkbookRuntime
        runtime = WorkbookRuntime.__new__(WorkbookRuntime)
        runtime._soffice = "/usr/bin/soffice"
        runtime._has_formulas = True

        async def fake_formulas(path, *, engine_out=None):
            if engine_out is not None:
                engine_out["engine"] = "formulas"
            return path

        with patch.object(runtime, "_recalc_with_soffice",
                          new=AsyncMock(return_value=None)), \
             patch.object(runtime, "_recalc_with_formulas", new=fake_formulas):
            result = await runtime.get_evaluated_range(sample_workbook, "Sheet1", "A4")
        assert result["success"] is True
        assert result["engine"] == "formulas"

    @pytest.mark.asyncio
    async def test_prewarm_skips_native_and_no_engine(self):
        """Warm-up does nothing unless the active engine is Python formulas."""
        from unittest.mock import AsyncMock, patch
        from core.workbook_runtime import WorkbookRuntime, prewarm_workbook_formulas

        cases = (
            ("/usr/bin/soffice", True),   # native LibreOffice wins
            (None, False),                # no evaluation engine at all
        )
        for soffice, has_formulas in cases:
            runtime = WorkbookRuntime.__new__(WorkbookRuntime)
            runtime._soffice = soffice
            runtime._has_formulas = has_formulas
            with patch.object(runtime, "get_evaluated_range", new=AsyncMock()) as read, \
                 patch("core.workbook_runtime.tempfile.TemporaryDirectory") as tmpdir:
                assert await prewarm_workbook_formulas(runtime) is False
            read.assert_not_awaited()
            tmpdir.assert_not_called()

    @pytest.mark.parametrize(
        ("env_value", "is_test_mode", "prewarm_error", "expected_log"),
        [
            pytest.param(None, False, None, None, id="unset"),
            pytest.param("false", False, None, None, id="false"),
            pytest.param("true", False, None, "succeeded", id="true"),
            pytest.param("true", True, None, None, id="test-mode"),
            pytest.param(
                "true",
                False,
                RuntimeError("synthetic async warm-up failure"),
                "skipped or failed",
                id="async-failure",
            ),
        ],
    )
    def test_lifespan_prewarm_flag_executes_extracted_statement(
        self, monkeypatch, env_value, is_test_mode, prewarm_error, expected_log
    ):
        """The actual lifespan branch gates warm-up and swallows async failures."""
        from unittest.mock import AsyncMock, MagicMock, patch

        if env_value is None:
            monkeypatch.delenv("ATOM_PREWARM_WORKBOOK_FORMULAS", raising=False)
        else:
            monkeypatch.setenv("ATOM_PREWARM_WORKBOOK_FORMULAS", env_value)

        prewarm = AsyncMock(return_value=True, side_effect=prewarm_error)
        logger = MagicMock()

        with patch("core.workbook_runtime.prewarm_workbook_formulas", new=prewarm):
            asyncio.run(
                _execute_extracted_lifespan_prewarm_branch(
                    logger, is_test_mode=is_test_mode
                )
            )

        if expected_log is None:
            prewarm.assert_not_awaited()
            logger.info.assert_not_called()
        else:
            prewarm.assert_awaited_once_with()
            logger.info.assert_called_once_with(
                "Workbook formulas warm-up %s (non-fatal)",
                expected_log,
            )

    @pytest.mark.asyncio
    async def test_prewarm_formulas_success_cleans_scratch(self):
        """A formulas response with SUM 300 warms successfully and removes scratch."""
        from unittest.mock import patch
        from core.workbook_runtime import WorkbookRuntime, prewarm_workbook_formulas

        runtime = WorkbookRuntime.__new__(WorkbookRuntime)
        runtime._soffice = None
        runtime._has_formulas = True
        seen = {}

        async def fake_get_evaluated_range(path, sheet_name, start_cell="A1", end_cell=None):
            seen["path"] = Path(path)
            seen["args"] = (sheet_name, start_cell, end_cell)
            raw = load_workbook(path, data_only=False)
            try:
                assert raw["Prewarm"]["A1"].value == 100
                assert raw["Prewarm"]["A2"].value == 200
                assert raw["Prewarm"]["A3"].value == "=SUM(A1:A2)"
            finally:
                raw.close()
            return {
                "success": True,
                "sheet": sheet_name,
                "range": start_cell,
                "values": [[{"cell": start_cell, "value": 300}]],
                "engine": "formulas",
            }

        with patch.object(runtime, "get_evaluated_range", new=fake_get_evaluated_range):
            assert await prewarm_workbook_formulas(runtime) is True

        assert seen["args"] == ("Prewarm", "A3", None)
        scratch = seen["path"]
        assert scratch.parent.name.startswith("atom-workbook-prewarm-")
        assert not scratch.exists()
        assert not scratch.parent.exists()

    @pytest.mark.asyncio
    async def test_prewarm_formulas_failure_cleans_scratch(self):
        """Failed, mismatched, or wrong-valued responses clean scratch and fail."""
        from unittest.mock import patch
        from core.workbook_runtime import WorkbookRuntime, prewarm_workbook_formulas

        runtime = WorkbookRuntime.__new__(WorkbookRuntime)
        runtime._soffice = None
        runtime._has_formulas = True
        seen = {}

        async def raising(path, *args, **kwargs):
            seen["path"] = Path(path)
            raise RuntimeError("synthetic evaluation failure")

        def respond_with(payload):
            async def fake(path, *args, **kwargs):
                seen["path"] = Path(path)
                return payload
            return fake

        cases = (
            raising,
            respond_with({"success": False, "error": "Formula evaluation unavailable"}),
            respond_with({"success": True,
                          "values": [[{"cell": "A3", "value": 300}]]}),
            respond_with({"success": True, "engine": "openpyxl",
                          "values": [[{"cell": "A3", "value": 300}]]}),
            respond_with({"success": True, "engine": "none",
                          "values": [[{"cell": "A3", "value": 300}]]}),
            respond_with({"success": True, "engine": "formulas",
                          "values": [[{"cell": "A3", "value": 299}]]}),
            respond_with({"success": True, "engine": "formulas", "values": []}),
        )
        for stub in cases:
            with patch.object(runtime, "get_evaluated_range", new=stub):
                assert await prewarm_workbook_formulas(runtime) is False
            assert seen["path"].parent.name.startswith("atom-workbook-prewarm-")
            assert not seen["path"].exists()
            assert not seen["path"].parent.exists()

    @pytest.mark.asyncio
    async def test_formula_read_refuses_cached_value_without_engine(self, sample_workbook):
        """A cached formula result is not presented as freshly evaluated."""
        from unittest.mock import AsyncMock, patch
        from core.workbook_runtime import WorkbookRuntime
        assert WorkbookRuntime._write_cached_values(
            sample_workbook, {("Sheet1", "A4"): 60})

        runtime = WorkbookRuntime.__new__(WorkbookRuntime)
        runtime._soffice = None
        runtime._has_formulas = False
        result = await runtime.get_evaluated_range(
            sample_workbook, "Sheet1", "A3", "A4")
        assert result["success"] is False
        assert result["error"]
        assert "values" not in result

        runtime._soffice = "/usr/bin/soffice"
        with patch.object(runtime, "_recalc_with_soffice",
                          new=AsyncMock(return_value=None)):
            result = await runtime.get_evaluated_range(
                sample_workbook, "Sheet1", "A4")
        assert result["success"] is False
        assert result["error"]
        assert "values" not in result

    @pytest.mark.asyncio
    async def test_literal_reads_preserved_without_engine(self, sample_workbook, tmp_path):
        """Literal cells and ranges still read with no evaluation engine."""
        from unittest.mock import AsyncMock, patch
        from core.workbook_runtime import WorkbookRuntime
        runtime = WorkbookRuntime.__new__(WorkbookRuntime)
        runtime._soffice = None
        runtime._has_formulas = False
        result = await runtime.get_evaluated_range(
            sample_workbook, "Sheet1", "A1", "A3")
        assert result["success"] is True
        assert result["engine"] == "openpyxl"
        assert [[c["value"] for c in row] for row in result["values"]] == [[10], [20], [30]]

        wb = Workbook()
        ws = wb.active
        ws.title = "Sheet1"
        ws["A1"] = 10
        ws["A2"] = 20
        ws["B1"] = 30
        literal_path = tmp_path / "literal_ranges.xlsx"
        wb.save(literal_path)
        wb.close()

        result = await runtime.get_evaluated_range(
            literal_path, "Sheet1", "A:A")
        assert result["success"] is True
        assert result["engine"] == "openpyxl"
        assert [[c["value"] for c in row] for row in result["values"]] == [[10], [20]]

        result = await runtime.get_evaluated_range(
            literal_path, "Sheet1", "1:1")
        assert result["success"] is True
        assert result["engine"] == "openpyxl"
        assert [[c["value"] for c in row] for row in result["values"]] == [[10, 30]]

        runtime._soffice = "/usr/bin/soffice"
        with patch.object(runtime, "_recalc_with_soffice",
                          new=AsyncMock(return_value=None)):
            result = await runtime.get_evaluated_range(
                sample_workbook, "Sheet1", "A1", "A3")
        assert result["success"] is True
        assert result["engine"] == "none"
        assert [[c["value"] for c in row] for row in result["values"]] == [[10], [20], [30]]

    @pytest.mark.asyncio
    async def test_literal_typed_as_string_reads_without_engine(self, tmp_path):
        """A literal beginning with '=' is not a formula when typed as a string."""
        from core.workbook_runtime import WorkbookRuntime
        wb = Workbook()
        ws = wb.active
        ws.title = "Sheet1"
        ws["A1"] = "=literal text"
        ws["A1"].data_type = "s"
        path = tmp_path / "literal.xlsx"
        wb.save(path)
        wb.close()

        runtime = WorkbookRuntime.__new__(WorkbookRuntime)
        runtime._soffice = None
        runtime._has_formulas = False
        result = await runtime.get_evaluated_range(path, "Sheet1", "A1")
        assert result["success"] is True
        assert result["engine"] == "openpyxl"
        assert result["values"] == [[{"cell": "A1", "value": "=literal text"}]]

    @pytest.mark.asyncio
    async def test_array_formula_refused_without_engine(self, tmp_path):
        """ArrayFormula descriptors own their whole result range, not just the anchor."""
        from openpyxl.worksheet.formula import ArrayFormula
        from core.workbook_runtime import WorkbookRuntime
        wb = Workbook()
        ws = wb.active
        ws.title = "Sheet1"
        ws["A1"] = ArrayFormula(ref="A1:B1", text="=COLUMN(A1:B1)")
        ws["B1"] = 42  # stale cached spill result
        ws["C1"] = 100
        path = tmp_path / "array_formula.xlsx"
        wb.save(path)
        wb.close()

        runtime = WorkbookRuntime.__new__(WorkbookRuntime)
        runtime._soffice = None
        runtime._has_formulas = False

        # Anchor, spill-only cell, and any range intersecting the spill are refused.
        for start, end in (
            ("A1", None),
            ("B1", None),
            ("A1", "B1"),
            ("B1", "C1"),
        ):
            result = await runtime.get_evaluated_range(
                path, "Sheet1", start, end)
            assert result["success"] is False
            assert result["error"]
            assert "values" not in result

        # An unrelated literal remains readable.
        result = await runtime.get_evaluated_range(path, "Sheet1", "C1")
        assert result["success"] is True
        assert result["engine"] == "openpyxl"
        assert result["values"] == [[{"cell": "C1", "value": 100}]]

    @pytest.mark.asyncio
    async def test_data_table_formula_refused_without_engine(self, tmp_path):
        """DataTableFormula descriptors own their result range too."""
        from openpyxl.worksheet.formula import DataTableFormula
        from core.workbook_runtime import WorkbookRuntime
        wb = Workbook()
        ws = wb.active
        ws.title = "Sheet1"
        ws["A1"] = DataTableFormula(ref="A1:B1")
        ws["B1"] = 42  # stale cached data-table result
        ws["C1"] = 100
        path = tmp_path / "data_table_formula.xlsx"
        wb.save(path)
        wb.close()

        runtime = WorkbookRuntime.__new__(WorkbookRuntime)
        runtime._soffice = None
        runtime._has_formulas = False

        for start, end in (
            ("A1", None),
            ("B1", None),
            ("A1", "B1"),
            ("B1", "C1"),
        ):
            result = await runtime.get_evaluated_range(
                path, "Sheet1", start, end)
            assert result["success"] is False
            assert result["error"]
            assert "values" not in result

        result = await runtime.get_evaluated_range(path, "Sheet1", "C1")
        assert result["success"] is True
        assert result["engine"] == "openpyxl"
        assert result["values"] == [[{"cell": "C1", "value": 100}]]

    @pytest.mark.asyncio
    async def test_insert_rows(self, sample_workbook):
        """insert_rows adds rows without crashing."""
        from core.workbook_runtime import get_workbook_runtime
        runtime = get_workbook_runtime()
        result = await runtime.insert_rows(sample_workbook, "Sheet1", 2, 1)
        assert result["success"] is True
        assert result["rows_inserted"] == 1

    @pytest.mark.asyncio
    async def test_insert_cols(self, sample_workbook):
        """insert_cols adds columns without crashing."""
        from core.workbook_runtime import get_workbook_runtime
        runtime = get_workbook_runtime()
        result = await runtime.insert_cols(sample_workbook, "Sheet1", 2, 1)
        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_render_to_html(self, sample_workbook):
        """render_to_html returns an HTML string."""
        from core.workbook_runtime import get_workbook_runtime
        runtime = get_workbook_runtime()
        html = await runtime.render_to_html(sample_workbook)
        assert isinstance(html, str)
        assert len(html) > 0
        # Should contain some form of table or content
        assert any(tag in html.lower() for tag in ["<table", "<div", "<p", "<body"])


class TestExcelManagerIntegration:

    def test_excel_manager_has_runtime_methods(self):
        """ExcelManager exposes the new runtime methods."""
        from core.office_service import ExcelManager
        assert hasattr(ExcelManager, "insert_rows")
        assert hasattr(ExcelManager, "insert_columns")
        assert hasattr(ExcelManager, "get_evaluated_range")
        assert hasattr(ExcelManager, "recalculate")

    def test_write_cell_returns_formula_field(self, tmp_path, monkeypatch):
        """write_cell now includes a 'formula' field in the response."""
        from core.office_service import ExcelManager
        monkeypatch.setenv("ATOM_OFFICE_DIR", str(tmp_path / "office"))
        (tmp_path / "office").mkdir(exist_ok=True)
        file_path = str(tmp_path / "office" / "test.xlsx")
        result = ExcelManager().write_cell(file_path, "/Sheet1/A1", "=SUM(1,2,3)", is_formula=True)
        assert result["success"] is True
        assert "formula" in result
        assert result["formula"] == "=SUM(1,2,3)"

    def test_renderer_uses_runtime(self):
        """DocumentRenderer.render_to_html uses the workbook runtime (not xlsx2html)."""
        from core.office_service import DocumentRenderer
        import inspect
        source = inspect.getsource(DocumentRenderer.render_to_html)
        assert "workbook_runtime" in source or "WorkbookRuntime" in source, \
            "Renderer should use the workbook runtime, not xlsx2html"
        assert "xlsx2html" not in source, \
            "Renderer should NOT use xlsx2html (replaced with runtime)"

    @pytest.mark.asyncio
    async def test_add_pivot_table(self, tmp_path):
        """test programmatic creation of pivot table"""
        from core.workbook_runtime import get_workbook_runtime
        from openpyxl import Workbook
        
        # Create a sample sheet with columns: Product, Region, Sales
        wb = Workbook()
        ws = wb.active
        ws.title = "DataSheet"
        ws.append(["Product", "Region", "Sales"])
        ws.append(["Apple", "North", 100])
        ws.append(["Apple", "South", 150])
        ws.append(["Banana", "North", 200])
        ws.append(["Banana", "South", 250])
        
        file_path = tmp_path / "sales.xlsx"
        wb.save(file_path)
        
        runtime = get_workbook_runtime()
        result = await runtime.add_pivot_table(
            file_path=file_path,
            sheet_name="DataSheet",
            pivot_sheet_name="PivotSheet",
            data_range="A1:C5",
            rows=["Product"],
            columns=["Region"],
            values=[{"field": "Sales", "function": "sum"}]
        )
        assert result["success"] is True
        assert result["pivot_sheet"] == "PivotSheet"

    @pytest.mark.asyncio
    async def test_run_macro_fails_safely_when_no_macro_present(self, tmp_path):
        """test that run_macro fails gracefully when macro name standard subroutine not found"""
        from core.workbook_runtime import get_workbook_runtime
        from openpyxl import Workbook
        wb = Workbook()
        file_path = tmp_path / "macro_test.xlsx"
        wb.save(file_path)
        
        runtime = get_workbook_runtime()
        # Should return success=False gracefully or not crash
        res = await runtime.run_macro(file_path, "NonExistentMacro")
        assert res["success"] is False
