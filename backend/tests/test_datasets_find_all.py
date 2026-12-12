"""datasets.find_all — Excel-style Find All over the ingested catalog.

Every cell containing a value, with file/sheet/CELL ADDRESS/value/formula
and EXACT counts; a complete zero-match scan is scoped-absence evidence
(the absence guard reads the FIND ALL RESULTS marker); an incomplete scan
must never read as one.
"""
import time
from pathlib import Path

import pytest

import core.sheet_dataset_service as sds


def _entry(tmp_path, name, sheet, columns, rows):
    """One catalogued sheet backed by a real parquet file."""
    import pandas as pd

    path = tmp_path / f"{name}__{sheet}.parquet"
    pd.DataFrame(rows, columns=columns).to_parquet(path)
    return {
        "dataset_name": f"{name}::{sheet}",
        "entity_name": sheet,
        "file_name": name,
        "source": "test",
        "source_kind": "file",
        "external_id": f"ext-{name}-{sheet}",
        "parquet_path": str(path),
        "columns": columns,
        "row_count": len(rows),
    }


@pytest.fixture
def catalog(monkeypatch, tmp_path):
    """Two files: the workbook (with formulas sidecar) + an unrelated one."""
    # Column ORDER is the workbook's: data columns first, __sheet_row LAST
    # (that is how the extractor writes frames), and cell letters derive
    # from data-column POSITION (see _column_letters) — 2nd column = B.
    wb = _entry(
        tmp_path, "PRICE VIPUL (6).xlsx", "Sheet1",
        ["LIST", "Factory Price", "Net", sds.SHEET_ROW_COL],
        [
            {"LIST": "header", "Factory Price": 0.0, "Net": 0,
             sds.SHEET_ROW_COL: 1},
            {"LIST": "7519", "Factory Price": 5350.0, "Net": 5625,
             sds.SHEET_ROW_COL: 235},
            {"LIST": "RFQ", "Factory Price": 5350.5, "Net": 1,
             sds.SHEET_ROW_COL: 236},
        ])
    sidecar = sds._formula_sidecar_path(
        tmp_path / __import__("pathlib").Path(wb["parquet_path"]).name)
    sidecar.write_text('{"sheet": "Sheet1", "formulas": '
                       '{"B235": "=A235*1", "C235": "=ROUNDUP(M235,0)"}}')
    other = _entry(
        tmp_path, "parts list.xlsx", "Sheet1",
        ["CODE", "Price", sds.SHEET_ROW_COL],
        [
            {"CODE": "WG-350DSAV", "Price": 5350, sds.SHEET_ROW_COL: 4},
            {"CODE": "other", "Price": 12, sds.SHEET_ROW_COL: 5},
        ])
    entries = [wb, other]
    monkeypatch.setattr(sds, "find_entries_sync",
                        lambda *a, **k: entries)
    monkeypatch.setattr(sds, "_catalog_has_more_entries",
                        lambda *a, **k: False)
    return entries


def _scan(catalog, value, **kw):
    return sds.find_all_occurrences_sync(value, **kw)


class TestFindAllCells:
    def test_every_cell_with_address_value_formula(self, catalog):
        out = _scan(catalog, "5350")
        # F235=5350, F236=5350.5 (contains), parts PRICE4=5350 → 3 cells
        assert out["total_matches"] == 3
        cells = {(m["file"], m["cell"]) for m in out["matches"]}
        assert ("PRICE VIPUL (6).xlsx", "B235") in cells  # 2nd data col = B
        assert ("PRICE VIPUL (6).xlsx", "B236") in cells
        assert ("parts list.xlsx", "B4") in cells  # 2nd data col = B
        m = [m for m in out["matches"] if m["cell"] == "B235"][0]
        assert m["value"] == "5350"
        assert m["formula"] == "=A235*1"

    def test_comma_variant_matches_plain_number(self, catalog):
        assert _scan(catalog, "5,350")["total_matches"] == 3

    def test_exact_counts_when_display_capped(self, catalog):
        out = _scan(catalog, "5350", max_matches=1)
        assert out["total_matches"] == 3
        assert len(out["matches"]) == 1
        assert out["truncated"] is True

    def test_file_filter_scopes_the_scan(self, catalog):
        out = _scan(catalog, "5350", file_name="PRICE VIPUL")
        assert out["total_matches"] == 2
        assert all("PRICE VIPUL" in m["file"] for m in out["matches"])

    def test_zero_matches_complete_scan(self, catalog):
        out = _scan(catalog, "ZZZ-NOT-THERE")
        assert out["total_matches"] == 0
        assert out["incomplete"] is False
        assert out["files_scanned"] == 2

    def test_deadline_marks_incomplete_not_empty(self, catalog):
        out = _scan(catalog, "5350", deadline=time.monotonic() - 1)
        assert out["incomplete"] is True
        # "time ran out" must not be mistakable for a definitive empty scan
        assert out["files_scanned"] == 0


class TestRender:
    def test_render_lists_cells_and_counts(self, catalog):
        text = sds.render_find_all_result(_scan(catalog, "5350"))
        assert text.startswith("FIND ALL RESULTS")
        assert "3 cell match(es)" in text
        assert "B235 = 5350" in text
        assert "(formula =A235*1)" in text
        assert "complete scan: 2 file(s)" in text

    def test_render_zero_match_is_scoped_absence(self, catalog):
        text = sds.render_find_all_result(_scan(catalog, "ZZZ-NOT-THERE"))
        assert "0 cell matches" in text
        assert "no cell" in text

    def test_render_incomplete_says_so(self, catalog):
        text = sds.render_find_all_result(
            _scan(catalog, "5350", deadline=time.monotonic() - 1))
        assert "INCOMPLETE scan" in text


class TestAbsenceGuardIntegration:
    def test_complete_zero_match_scan_covers_absence_claim(self, catalog):
        from core.absence_guard import uncovered_absence_claims

        block = sds.render_find_all_result(_scan(catalog, "ZZZ-NOT-THERE"))
        assert uncovered_absence_claims(
            "No spreadsheet cell contains ZZZ-NOT-THERE.", block) == []

    def test_incomplete_scan_never_covers_absence(self, catalog):
        from core.absence_guard import uncovered_absence_claims

        block = sds.render_find_all_result(
            _scan(catalog, "ZZZ-NOT-THERE", deadline=time.monotonic() - 1))
        assert uncovered_absence_claims(
            "No spreadsheet cell contains ZZZ-NOT-THERE.", block)


class TestPlannerSurface:
    def test_find_all_is_an_allowed_datasets_intent_and_described(self):
        from core.chat_tool_planner import _SERVICE_DESCRIPTIONS

        desc = _SERVICE_DESCRIPTIONS["datasets"]
        assert "`find_all` intent" in desc
        assert "Find All" in desc
        assert "cell address" in desc

    def test_scope_regex_splits_value_from_filename(self):
        from core.chat_tool_planner import _FIND_ALL_SCOPE_RE

        m = _FIND_ALL_SCOPE_RE.match("5350 in PRICE VIPUL (6).xlsx")
        assert m.group(1) == "5350"
        assert m.group(2) == "PRICE VIPUL (6).xlsx"
        assert _FIND_ALL_SCOPE_RE.match("just a value") is None


@pytest.fixture
def scan_catalog(monkeypatch):
    """Install a catalog list and isolate the 500-row cap probe."""
    def install(entries):
        monkeypatch.setattr(sds, "find_entries_sync",
                            lambda *a, **k: list(entries))
        monkeypatch.setattr(sds, "_catalog_has_more_entries",
                            lambda *a, **k: False)
        return entries
    return install


def _unlink_parquet(entry):
    Path(entry["parquet_path"]).unlink()
    return entry


class TestReadCoverage:
    def test_complete_zero_over_real_parquet_stays_complete(
            self, tmp_path, scan_catalog):
        scan_catalog([
            _entry(tmp_path, "clean.xlsx", "Sheet1",
                   ["CODE", sds.SHEET_ROW_COL],
                   [{"CODE": "present", sds.SHEET_ROW_COL: 2}]),
        ])
        out = sds.find_all_occurrences_sync("absent-value")
        assert out["total_matches"] == 0
        assert out["incomplete"] is False
        assert out["files_scanned"] == 1
        assert out["sheets_scanned"] == 1
        assert out["files_unreadable"] == 0
        text = sds.render_find_all_result(out)
        assert "complete scan: 1 file(s), 1 sheet(s)" in text
        assert "no cell" in text

    def test_missing_parquet_is_incomplete_not_complete_zero(
            self, tmp_path, scan_catalog):
        scan_catalog([_unlink_parquet(_entry(
            tmp_path, "gone.xlsx", "Sheet1",
            ["CODE", sds.SHEET_ROW_COL],
            [{"CODE": "absent-value", sds.SHEET_ROW_COL: 2}]))])
        out = sds.find_all_occurrences_sync("absent-value")
        assert out["total_matches"] == 0
        assert out["incomplete"] is True
        assert out["files_unreadable"] == 1
        assert out["files_scanned"] == 0
        text = sds.render_find_all_result(out)
        assert "INCOMPLETE scan" in text
        assert "complete scan" not in text
        assert "not evidence of absence" in text
        assert "no cell" not in text

    def test_file_cap_marks_incomplete_without_losing_hits(
            self, tmp_path, scan_catalog):
        hit = _entry(tmp_path, "first.xlsx", "Sheet1",
                     ["CODE", sds.SHEET_ROW_COL],
                     [{"CODE": "needle", sds.SHEET_ROW_COL: 2}])
        more = _entry(tmp_path, "second.xlsx", "Sheet1",
                      ["CODE", sds.SHEET_ROW_COL],
                      [{"CODE": "needle", sds.SHEET_ROW_COL: 3}])
        scan_catalog([hit, more])
        out = sds.find_all_occurrences_sync("needle", max_files=1)
        assert out["total_matches"] == 1
        assert [(m["file"], m["cell"]) for m in out["matches"]] == [
            ("first.xlsx", "A2")]
        assert out["files_scanned"] == 1
        assert out["incomplete"] is True
        assert "file cap 1 reached" in sds.render_find_all_result(out)

    def test_partial_good_hits_survive_unreadable_file(
            self, tmp_path, scan_catalog):
        good = _entry(tmp_path, "good.xlsx", "Sheet1",
                      ["CODE", sds.SHEET_ROW_COL],
                      [{"CODE": "needle", sds.SHEET_ROW_COL: 2}])
        bad = _unlink_parquet(_entry(
            tmp_path, "bad.xlsx", "Sheet1",
            ["CODE", sds.SHEET_ROW_COL],
            [{"CODE": "needle", sds.SHEET_ROW_COL: 3}]))
        scan_catalog([good, bad])
        out = sds.find_all_occurrences_sync("needle")
        assert out["total_matches"] == 1
        assert out["matches"][0]["file"] == "good.xlsx"
        assert out["files_scanned"] == 1
        assert out["files_unreadable"] == 1
        assert out["incomplete"] is True

    def test_truncated_source_coverage_marks_incomplete_zero(
            self, tmp_path, scan_catalog):
        entry = _entry(tmp_path, "capped.xlsx", "Sheet1",
                       ["CODE", sds.SHEET_ROW_COL],
                       [{"CODE": "first-page-only", sds.SHEET_ROW_COL: 2}])
        entry["coverage"] = {"known": True, "truncated": True, "row_cap": 1}
        scan_catalog([entry])
        out = sds.find_all_occurrences_sync("absent-value")
        assert out["total_matches"] == 0
        assert out["incomplete"] is True
        assert out["files_scanned"] == 1
        text = sds.render_find_all_result(out)
        assert "source coverage truncated" in text
        assert "not evidence of absence" in text
        assert "no cell" not in text

    def test_catalog_over_500_entries_marks_incomplete(
            self, tmp_path, scan_catalog, monkeypatch):
        scan_catalog([
            _entry(tmp_path, "only.xlsx", "Sheet1",
                   ["CODE", sds.SHEET_ROW_COL],
                   [{"CODE": "absent-value", sds.SHEET_ROW_COL: 2}]),
        ])
        monkeypatch.setattr(sds, "_catalog_has_more_entries",
                            lambda *a, **k: True)
        out = sds.find_all_occurrences_sync("absent-value")
        assert out["incomplete"] is True
        assert out["files_scanned"] == 1
        assert "500-entry scan window" in sds.render_find_all_result(out)

    def test_no_files_is_incomplete_zero(self, scan_catalog):
        scan_catalog([])
        out = sds.find_all_occurrences_sync("absent-value")
        assert out["total_matches"] == 0
        assert out["files_scanned"] == 0
        assert out["incomplete"] is True
        text = sds.render_find_all_result(out)
        assert "no catalog files available to scan" in text
        assert "no cell" not in text

    def test_entry_without_usable_columns_is_unreadable(
            self, tmp_path, scan_catalog):
        entry = _entry(tmp_path, "blank.xlsx", "Sheet1",
                       ["CODE", sds.SHEET_ROW_COL],
                       [{"CODE": "x", sds.SHEET_ROW_COL: 2}])
        # Metadata is not authoritative: the actual parquet is row-only.
        import pandas as pd

        pd.DataFrame([{sds.SHEET_ROW_COL: 2}]).to_parquet(
            entry["parquet_path"])
        scan_catalog([entry])
        out = sds.find_all_occurrences_sync("x")
        assert out["total_matches"] == 0
        assert out["files_unreadable"] == 1
        assert out["incomplete"] is True
        assert "no usable columns" in sds.render_find_all_result(out)


def test_find_all_uses_actual_columns_past_catalog_preview(tmp_path):
    import duckdb

    data_columns = [f"c{i}" for i in range(1, 44)]
    columns = [sds.SHEET_ROW_COL] + data_columns
    values = [7] + ["clean"] * len(data_columns)
    values[-1] = "only_in_column_43"
    entry = _entry(tmp_path, "wide.xlsx", "Sheet1", columns, [values])
    entry["columns"] = data_columns[:40]  # catalog preview truncates here

    for con in (duckdb.connect(), None):
        try:
            n, rows = sds._find_all_rows(
                con, entry, ["only_in_column_43"], row_limit=10)
        finally:
            if con is not None:
                con.close()
        assert n == 1
        assert rows is not None and len(rows) == 1
        assert rows.iloc[0][data_columns[-1]] == "only_in_column_43"
        matches = []
        sds._append_cells(matches, entry, rows, ["only_in_column_43"], 10)
        assert [m["cell"] for m in matches] == ["AQ7"]


def test_find_all_treats_percent_underscore_and_cells_literally(tmp_path):
    import duckdb

    columns = [sds.SHEET_ROW_COL, "a", "b", "c"]
    rows = [
        [1, "50%_off", "foo", "bar"],
        [2, "50XXoff", "clean", "clean"],
        [3, "under_score", "100%", "clean"],
        [4, "underXscore", "clean", "clean"],
    ]
    entry = _entry(tmp_path, "literal.xlsx", "Sheet1", columns, rows)

    for con in (duckdb.connect(), None):
        try:
            n, result = sds._find_all_rows(
                con, entry, ["50%_off"], row_limit=10)
            assert n == 1
            assert result is not None and result.iloc[0]["a"] == "50%_off"

            n, result = sds._find_all_rows(
                con, entry, ["under_score"], row_limit=10)
            assert n == 1
            assert result is not None and result.iloc[0]["a"] == "under_score"

            assert sds._find_all_rows(
                con, entry, ["%"], row_limit=10)[0] == 2
            assert sds._find_all_rows(
                con, entry, ["o|b"], row_limit=10) == (0, None)
        finally:
            if con is not None:
                con.close()


def test_find_all_zero_match_and_no_data_columns_contract(tmp_path):
    import duckdb

    entry = _entry(tmp_path, "contract.xlsx", "Sheet1",
                   [sds.SHEET_ROW_COL, "value"], [[5, "present"]])
    row_only = _entry(tmp_path, "row_only.xlsx", "Sheet1",
                      [sds.SHEET_ROW_COL], [[5]])

    for con in (duckdb.connect(), None):
        try:
            assert sds._find_all_rows(
                con, entry, ["absent"], row_limit=10) == (0, None)
            assert sds._find_all_rows(
                con, row_only, ["present"]) is None
        finally:
            if con is not None:
                con.close()
