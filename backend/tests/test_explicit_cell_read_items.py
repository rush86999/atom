"""Explicit workbook cell reads: intent, dispatch and evidence.

A user asks Chat to read specific cells of a named workbook ("Read row 202 and
cells H202, M202, R202 and AD16, including the formula in R202"). Today the A1
addresses are mined as product codes on two paths (extract_targets and the
planner's probe fallback) and reported absent; the turn is never routed to the
row reader that already returns the row.

Contract:
- Explicit cell-read wording makes A1 tokens coordinates on EVERY mining path
  (primary extraction and the probe fallback); the turn carries no items.
- An explicit identifier prefix still names a product: "the value of SKU AD16"
  keeps AD16 as an item. A code mentioned outside the cell-read relation
  ("Quote H202 and show the cell it is in") keeps H202.
- A pinned/unique named workbook routes the read through the existing row
  reader, which must render the requested cells with their values from the
  bound materialized copy, formula text where the sidecar has one, named
  off-row cells from the same copy, and no ABSENT table.
- An ambiguous source (two workbooks) asks for clarification instead.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pandas as pd
import pytest

from core.chat_tool_planner import ToolPlan, _datasets_named_file_block, _resolve_active_items
from core.sheet_dataset_service import SHEET_ROW_COL, candidate_probe_tokens
from core.table_selection import select_named_dataset
from core.workbook_read_artifact import extract_targets

FN = "dake-included-freight-recalculated.xlsx"
DIAG = ("Read original Excel row 202 and cells H202, M202, R202, and AD16, "
        "including the formula in R202.")

# Positional headers exactly like the materialized copy: A=SKU, H=CAD selling
# price, M=Shipment weight (lb), R=Freight by weight; the rest unnamed.
_HEADERS = ["SKU"] + [f"c{i}" for i in range(2, 31)]
_HEADERS[7] = "CAD selling price"      # H
_HEADERS[12] = "Shipment weight (lb)"  # M
_HEADERS[17] = "Freight by weight"     # R


def _write_entry(root: Path, file_name: str, hash_: str) -> dict:
    """A materialized sheet entry with its formula sidecar (synthetic)."""
    root.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame([[None] * 30 for _ in range(2)], columns=_HEADERS)
    frame.insert(0, SHEET_ROW_COL, [16, 202])
    # row 16 carries the rate in AD; row 202 carries the item in A..R
    frame.loc[0, _HEADERS[29]] = 0.6
    frame.loc[1, "SKU"] = "DAKE-TEST-A"
    frame.loc[1, "CAD selling price"] = 2786
    frame.loc[1, "Shipment weight (lb)"] = 350
    frame.loc[1, "Freight by weight"] = 210
    parquet = root / f"{hash_}__dake.parquet"
    frame.to_parquet(parquet)
    sidecar = {"sheet": "Dake", "formulas": {
        "R202": "=SUM($AD$16*M202)", "H202": "=ROUNDUP(Y202,0)"}}
    parquet.with_name(parquet.name + ".formulas.json").write_text(json.dumps(sidecar))
    return {
        "file_name": file_name, "entity_name": "Dake", "parquet_path": str(parquet),
        "content_hash": hash_, "resource_id": hash_, "ingested_at": "2027-01-02T00:00:00",
        "source": "upload", "status": "active",
    }


@pytest.fixture
def dake_entry(tmp_path):
    return _write_entry(tmp_path, FN, "h-dake-1")


@pytest.fixture
def other_entry(tmp_path):
    return _write_entry(tmp_path / "other", "other-price-list.xlsx", "h-other-2")


class TestExplicitSkuWordingStillResolves:
    @pytest.mark.parametrize("message, code", [
        ("What is the value of SKU AD16?", "AD16"),
        ("What is the value of item H202?", "H202"),
        ("Show the value of part M202 please.", "M202"),
        ("Quote H202 and show the cell it is in.", "H202"),
        ("SKU AD16 please", "AD16"),
        ("Quote H202 from the attached price list.", "H202"),
    ])
    def test_code_is_kept(self, message, code):
        assert code in extract_targets(message), extract_targets(message)


class TestExplicitCellReadBypassesEveryMiningPath:
    @pytest.mark.parametrize("message", [
        DIAG,
        "Show cell B4 of the totals sheet.",
        "What is in cells A1, B2 and C3?",
        "Read the value of R202 and the formula in it.",
        "Show me cells A1:B3 on the Dake sheet.",
    ])
    def test_primary_extraction_is_itemless(self, message):
        assert extract_targets(message) == [], extract_targets(message)

    def test_probe_fallback_does_not_reintroduce_addresses(self):
        assert _resolve_active_items(DIAG, {"message": DIAG}, candidate_probe_tokens) == []

    def test_real_sku_still_rides_the_probe_path(self):
        msg = "Quote one DAKE-TEST-A from the attached price list."
        assert "DAKE-TEST-A" in _resolve_active_items(msg, {"message": msg}, candidate_probe_tokens)


class TestRequestedCellEvidenceOnTheRowReader:
    def test_requested_cells_render_values_and_formula(self, dake_entry):
        res = select_named_dataset([dake_entry], DIAG, file_name=FN)
        assert res.get("status") == "complete", res
        block = res.get("block") or ""
        for label in ("H202", "M202", "R202", "AD16"):
            assert label in block, block
        for value in ("2786", "350", "210", "0.6"):
            assert value in block, block
        assert "SUM($AD$16" in block, block          # R202's source formula
        assert "ABSENT" not in block, block
        assert (res.get("source") or {}).get("content_hash") == dake_entry["content_hash"]

    def test_off_row_cell_reads_its_own_row(self, dake_entry):
        res = select_named_dataset([dake_entry], "Read cells AD16 and R202.", file_name=FN)
        block = res.get("block") or ""
        assert res.get("status") == "complete", res
        assert "AD16" in block and "0.6" in block, block
        assert "R202" in block and "210" in block, block

    def test_ambiguous_source_prompts_clarification(self, dake_entry, other_entry):
        res = select_named_dataset([dake_entry, other_entry], DIAG)
        assert res.get("status") == "clarification_required", res
        assert "2786" not in (res.get("block") or ""), res.get("block")


class TestPinnedCellReadRoutesThroughTheReader:
    def test_block_carries_values_formula_and_no_absent(self, monkeypatch, dake_entry):
        import core.sheet_dataset_service as sds

        monkeypatch.setattr(sds, "sheet_datasets_enabled", lambda: True)
        monkeypatch.setattr(sds, "find_entries_sync", lambda *a, **k: [dake_entry])
        monkeypatch.setattr(sds, "entries_for_file_sync", lambda *a, **k: [dake_entry])
        plan = ToolPlan(use_tool=True, service="datasets", intent="search", query=DIAG)
        ctx = {"workspace_id": "w1", "message": DIAG, "named_file_mention": FN}
        block = asyncio.run(_datasets_named_file_block("u1", DIAG, ctx, plan=plan, llm_service=None)) or ""
        for probe in ("2786", "350", "210", "SUM($AD$16", "0.6"):
            assert probe in block, block
        assert "ABSENT" not in block, block
        meta = getattr(plan, "_result_meta", None)
        assert isinstance(meta, dict) and meta.get("table_selection"), (
            "the read must land as a table_selection record so delivery is deterministic", meta)

    def test_ambiguous_pinned_source_asks_instead_of_reading(self, monkeypatch, dake_entry, other_entry):
        import core.sheet_dataset_service as sds

        monkeypatch.setattr(sds, "sheet_datasets_enabled", lambda: True)
        monkeypatch.setattr(sds, "find_entries_sync", lambda *a, **k: [dake_entry, other_entry])
        plan = ToolPlan(use_tool=True, service="datasets", intent="search", query=DIAG)
        ctx = {"workspace_id": "w1", "message": "Read cells H202 and R202."}   # no file named
        block = asyncio.run(_datasets_named_file_block(
            "u1", ctx["message"], ctx, plan=plan, llm_service=None)) or ""
        assert "2786" not in block, block
        assert "ambiguous" in block.lower() or "clarif" in block.lower() or "which" in block.lower(), block


# ---------------------------------------------------------------------------
# Corrective (run 2): two failures found by lead verification
# ---------------------------------------------------------------------------
class TestPronounBackReference:
    def test_formula_in_it_governs_the_preceding_cell(self):
        # was: ['R202'] — the cue governed the pronoun, so the address rode as an item
        assert extract_targets("Read R202 and tell me the formula in it.") == []

    def test_value_of_that_governs_the_preceding_cell(self):
        assert extract_targets("Open M202 and give me the value of that.") == []

    def test_bare_cell_cue_does_not_reach_back(self):
        # required to keep the code: the cue is "cell", not "formula in"/"value of"
        assert "H202" in extract_targets("Quote H202 and show the cell it is in.")


class TestCellReadSourceCandidates:
    def test_single_spreadsheet_attachment_binds(self):
        from integrations.chat_orchestrator import _cell_read_source_candidates

        bound, candidates = _cell_read_source_candidates(
            [{"id": "d1", "file_name": "prices.xlsx", "title": "prices"}], [])
        assert bound == "prices.xlsx" and candidates == []

    def test_two_attachments_are_ambiguous(self):
        from integrations.chat_orchestrator import _cell_read_source_candidates

        bound, candidates = _cell_read_source_candidates(
            [{"file_name": "a.xlsx"}, {"file_name": "b.xlsx"}], [])
        assert bound is None and sorted(candidates) == ["a.xlsx", "b.xlsx"]

    def test_single_catalogued_workbook_binds(self):
        from integrations.chat_orchestrator import _cell_read_source_candidates

        bound, candidates = _cell_read_source_candidates(
            [], [{"file_name": "dake.xlsx"}, {"file_name": "dake.xlsx"}])
        assert bound == "dake.xlsx" and candidates == []

    def test_two_catalogued_workbooks_are_ambiguous(self):
        from integrations.chat_orchestrator import _cell_read_source_candidates

        bound, candidates = _cell_read_source_candidates(
            [], [{"file_name": "dake.xlsx"}, {"file_name": "other.xlsx"}])
        assert bound is None and sorted(candidates) == ["dake.xlsx", "other.xlsx"]

    def test_non_spreadsheet_attachment_is_ignored(self):
        from integrations.chat_orchestrator import _cell_read_source_candidates

        bound, candidates = _cell_read_source_candidates(
            [{"file_name": "notes.pdf"}], [])
        assert bound is None and candidates == []
