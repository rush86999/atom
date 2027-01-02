"""Explicit cell read through the pending-task delivery lane and the reader's
cell-only path.

Two boundaries found at the real Chat API on 2027-01-02 (block 3), both with
a workbook attached and no file named in the message:

- T6b "Read row 202 cells H202 and R202." — the unnamed-cell-read hook bound
  the workbook and the row reader returned the requested cells with their
  cached values and formula text, but the pending-task "confirmed read" lane
  rendered the structured row record instead and never read the reader's
  text. The user saw an item narrative and no cell value.
- T6c "Read cells H202 and R202." (no row expression) — the reader selected
  the WHOLE sheet, hit the row cap and returned ``processing_limit`` before
  the requested cells were ever rendered.

Contract:
- In the pending-task direct lane a VALIDATED selection that carries
  ``requested_cells`` is delivered verbatim: the requested values, the
  formula text and the workbook revision reach the user.
- Ordinary selections (no requested cells) keep today's artifact-native
  delivery unchanged, and an invalid selection is never delivered verbatim.
- A cell read with no row expression is scoped to the requested cells' own
  rows; it never selects the whole sheet or raises the processing limit.
- Source ambiguity and address-like SKU handling are unchanged.
"""
from __future__ import annotations

import json
import os
import sys
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TESTING", "1")

import core.table_selection as ts
import integrations.chat_orchestrator as chat
from core import answer_presentation as ap
from core.sheet_dataset_service import SHEET_ROW_COL
from core.table_selection import (
    MAX_SELECT_ROWS,
    build_selection_review_artifact,
    select_named_dataset,
    selection_receipt,
)

FN = "dake-included-freight-recalculated.xlsx"
HASH = "8b28116647669a035b1aea601ab13380159dea32"
CELL_READ = "Read row 202 cells H202 and R202."
CELL_ONLY = "Read cells H202 and R202."

# Positional headers exactly like the materialized copy: A=SKU, H=CAD selling
# price, M=Shipment weight (lb), R=Freight by weight; the rest unnamed.
_HEADERS = ["SKU"] + [f"c{i}" for i in range(2, 31)]
_HEADERS[7] = "CAD selling price"      # H
_HEADERS[12] = "Shipment weight (lb)"  # M
_HEADERS[17] = "Freight by weight"     # R


def _write_entry(root, file_name: str, hash_: str, rows: int = 2) -> dict:
    """A materialized sheet entry with its formula sidecar (synthetic).

    The small copy holds exactly sheet rows 16 and 202; ``rows`` > 2 adds
    unnamed filler rows 2..(rows+1) so the sheet exceeds the selection cap
    (the real Dake sheet has 201 data rows against a cap of 200). Row 16
    carries the rate in AD; row 202 the item.
    """
    root.mkdir(parents=True, exist_ok=True)
    sheet_rows = [16, 202] if rows <= 2 else sorted(
        set(range(2, rows + 2)) | {16, 202})
    frame = pd.DataFrame([[None] * 30 for _ in sheet_rows], columns=_HEADERS)
    frame.insert(0, SHEET_ROW_COL, sheet_rows)
    frame.loc[frame[SHEET_ROW_COL] == 16, _HEADERS[29]] = 0.6
    frame.loc[frame[SHEET_ROW_COL] == 202, "SKU"] = "DAKE-TEST-A"
    frame.loc[frame[SHEET_ROW_COL] == 202, "CAD selling price"] = 2786
    frame.loc[frame[SHEET_ROW_COL] == 202, "Shipment weight (lb)"] = 350
    frame.loc[frame[SHEET_ROW_COL] == 202, "Freight by weight"] = 210
    parquet = root / f"{hash_}__dake.parquet"
    frame.to_parquet(parquet)
    sidecar = {"sheet": "Dake", "formulas": {
        "R202": "=SUM($AD$16*M202)", "H202": "=ROUNDUP(Y202,0)"}}
    parquet.with_name(parquet.name + ".formulas.json").write_text(
        json.dumps(sidecar))
    return {
        "file_name": file_name, "entity_name": "Dake",
        "parquet_path": str(parquet), "content_hash": hash_,
        "resource_id": f"sha1:{hash_}", "ingested_at": "2027-01-02T00:00:00",
        "source": "upload", "status": "active",
    }


@pytest.fixture
def dake_entry(tmp_path):
    return _write_entry(tmp_path, FN, HASH)


@pytest.fixture
def wide_entry(tmp_path):
    """A sheet with MORE data rows than the selection cap (the real shape)."""
    return _write_entry(tmp_path / "wide", FN, HASH,
                        rows=MAX_SELECT_ROWS + 60)


# ---------------------------------------------------------------------------
# T6c — the reader: a cell-only read never selects the whole sheet
# ---------------------------------------------------------------------------


def _selected_row_numbers(result):
    return [row["row"] for row in result.get("rows") or []]


class TestCellOnlyReadSkipsTheWholeSheet:
    def test_cell_only_read_on_a_sheet_over_the_cap_is_complete(self, wide_entry):
        # RED before the fix: status "error", reason "processing_limit"
        res = select_named_dataset([wide_entry], CELL_ONLY, file_name=FN)
        assert res.get("status") == "complete", (res.get("status"), res.get("reason"))
        block = res.get("block") or ""
        assert "- H202 = 2786 (formula: =ROUNDUP(Y202,0))" in block, block
        assert "- R202 = 210 (formula: =SUM($AD$16*M202))" in block, block
        assert HASH in block, block
        assert "processing_limit" not in block, block

    def test_cell_only_read_scans_only_the_cells_rows(self, monkeypatch, dake_entry):
        # RED before the fix: the execution frame is the whole sheet (2 rows)
        seen = {}
        real = ts.select_rows

        def spy(df, columns, predicate, **kw):
            seen["frame_rows"] = len(df)
            return real(df, columns, predicate, **kw)

        monkeypatch.setattr(ts, "select_rows", spy)
        res = select_named_dataset([dake_entry], CELL_ONLY, file_name=FN)
        assert res.get("status") == "complete", res
        assert seen["frame_rows"] == 1, seen
        assert _selected_row_numbers(res) == [202], res.get("rows")
        assert res.get("requested_cells") == ["H202", "R202"]

    def test_off_row_cells_select_their_own_rows(self, dake_entry):
        res = select_named_dataset([dake_entry], "Read cells AD16 and R202.",
                                   file_name=FN)
        assert res.get("status") == "complete", res
        assert _selected_row_numbers(res) == [16, 202], res.get("rows")
        block = res.get("block") or ""
        assert "- AD16 = 0.6" in block and "- R202 = 210" in block, block

    def test_an_explicit_row_expression_still_governs(self, wide_entry):
        res = select_named_dataset([wide_entry], CELL_READ, file_name=FN)
        assert res.get("status") == "complete", res
        assert _selected_row_numbers(res) == [202], res.get("rows")
        assert "SUM($AD$16" in (res.get("block") or "")

    def test_a_cell_outside_the_bound_copy_is_reported_not_capped(self, wide_entry):
        res = select_named_dataset([wide_entry], "Read cell B9999.",
                                   file_name=FN)
        assert res.get("status") == "complete", (res.get("status"), res.get("reason"))
        assert "- B9999 = (not in bound copy)" in (res.get("block") or ""), res.get("block")
        assert "processing_limit" not in (res.get("block") or "")

    def test_the_cells_rows_still_form_a_valid_receipt(self, dake_entry):
        res = select_named_dataset([dake_entry], CELL_ONLY, file_name=FN)
        record = {"status": res.get("status"), "columns": res.get("columns"),
                  "predicate": res.get("predicate"), "rows": res.get("rows"),
                  "selected_count": res.get("selected_count")}
        assert selection_receipt(record, res.get("source") or {},
                                 delivered=True)["ok"], res

    def test_an_ambiguous_source_still_asks(self, dake_entry, tmp_path):
        other = _write_entry(tmp_path / "other", "other-price-list.xlsx", "h-other-2")
        res = select_named_dataset([dake_entry, other], CELL_ONLY)
        assert res.get("status") == "clarification_required", res
        assert "2786" not in (res.get("block") or "")

    @pytest.mark.parametrize("message", [
        "Quote H202 from the attached price list.", "SKU AD16 please",
    ])
    def test_address_like_skus_are_not_cell_reads(self, message):
        assert ts.explicit_cell_read_tokens(message) == []


# ---------------------------------------------------------------------------
# T6b — the pending-task direct lane delivers a validated cell read verbatim
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _active_catalog_grant(monkeypatch):
    monkeypatch.setattr(
        "core.integrations.token_store.connected_source_grant_state",
        lambda source, user_id: "active")


@pytest.fixture
def durable_metadata_db(monkeypatch):
    from core import database as database_module
    from core.models_registration import Base

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def get_db_session():
        db = session_factory()
        try:
            yield db
            db.commit()
        finally:
            db.close()

    monkeypatch.setattr(database_module, "get_db_session", get_db_session)
    yield
    engine.dispose()


def _orch():
    orch = chat.ChatOrchestrator()
    orch.ai_engines = {}
    llm = MagicMock()
    llm.generate_completion = AsyncMock(
        side_effect=AssertionError("narration model must not run"))
    llm.stream_completion = AsyncMock(
        side_effect=AssertionError("must not stream"))
    orch.llm_service = llm
    return orch


def _selection(entry, query):
    """The reader's result plus the planner-shaped record it produces."""
    res = select_named_dataset([entry], query, file_name=FN)
    assert res.get("status") == "complete", res
    record = {
        "operation": "table_select", "status": res["status"],
        "columns": res["columns"], "predicate": res["predicate"],
        "rows": res["rows"], "selected_count": res["selected_count"],
        "not_selected_count": res["not_selected_count"],
        "source": res["source"], "sql": res.get("sql"),
    }
    if res.get("requested_cells"):
        record["requested_cells"] = list(res["requested_cells"])
    return res, record


def _direct_result(res, record, *, selection_valid=True):
    """What `_direct_confirmed_file_read` hands the pending-task lane."""
    structured = None
    review = build_selection_review_artifact(record, execution_id="exec-1")
    if review.get("ok"):
        structured = review["structured_result"]
    return {
        "ok": True, "block": res["block"], "rendered_answer": res["answer"],
        "structured_result": structured,
        "identity": {"file_name": FN, "content_hash": HASH,
                     "identity_verified": True, "coverage_complete": True},
        "identity_verified": True, "coverage_complete": True,
        "retrieval_complete": selection_valid,
        "table_selection": True, "selection_record": record,
        "selection_valid": selection_valid,
        "read_executed": True, "formula_reference": False,
        "datasets_aggregate": False,
    }


async def _turn(orch, session, message, direct, *, attachments=False):
    import core.sheet_dataset_service as sds

    context = ({"attachments": [{"id": "doc_1", "file_name": FN, "title": FN}]}
               if attachments else {})
    with (
        patch.object(orch, "_get_or_create_session", return_value=session),
        patch.object(orch, "_start_chat_execution", return_value="exec-cell"),
        patch.object(orch, "_update_session"),
        patch.object(orch, "_emit_agent_status", new=AsyncMock()),
        patch.object(orch, "_finish_chat_execution"),
        patch.object(orch, "_direct_confirmed_file_read",
                     new=AsyncMock(return_value=direct)),
        patch("core.chat_tool_planner.plan_tool_use", new=AsyncMock(
            side_effect=AssertionError("planner must not run"))),
        patch.object(orch.llm_service, "generate_completion", new=AsyncMock(
            side_effect=AssertionError("narration model must not run"))),
        patch.object(sds, "sheet_datasets_enabled", lambda: True),
        patch.object(sds, "find_entries_sync", lambda *a, **k: []),
    ):
        return await orch.process_chat_message(
            "u1", message, session_id=session["id"], context=context)


@pytest.mark.asyncio
async def test_validated_cell_read_is_delivered_verbatim(dake_entry, durable_metadata_db):
    """The hosted T6b shape: workbook attached, no file named, hook binds it."""
    orch = _orch()
    session = {"id": "s-cell", "history": []}
    res, record = _selection(dake_entry, CELL_READ)
    response = await _turn(orch, session, CELL_READ,
                           _direct_result(res, record), attachments=True)
    assert response["model"] == "deterministic", response
    assert response["data"]["deterministic_delivery"] is True
    message = response["message"]
    assert "Requested cells in `Dake`" in message, message
    assert "- H202 = 2786 (formula: =ROUNDUP(Y202,0))" in message, message
    assert "- R202 = 210 (formula: =SUM($AD$16*M202))" in message, message
    assert HASH in message, message
    assert "but no column matching" not in message, message


@pytest.mark.asyncio
async def test_cell_only_read_is_delivered_the_same_way(dake_entry, durable_metadata_db):
    """The hosted T6c shape once the reader resolves the cells (no row expression)."""
    orch = _orch()
    session = {"id": "s-cell-only", "history": []}
    res, record = _selection(dake_entry, CELL_ONLY)
    assert record.get("requested_cells") == ["H202", "R202"], record
    response = await _turn(orch, session, CELL_ONLY,
                           _direct_result(res, record), attachments=True)
    message = response["message"]
    assert "- H202 = 2786" in message and "- R202 = 210" in message, message
    assert "processing_limit" not in message, message


@pytest.mark.asyncio
async def test_ordinary_selection_keeps_the_structured_delivery(dake_entry, durable_metadata_db):
    """No requested cells: the lane's artifact-native render is unchanged."""
    from core.pending_file_task import FILE_TASK_SESSION_KEY, build_pending_task

    orch = _orch()
    session = {"id": "s-ordinary", "history": [],
               FILE_TASK_SESSION_KEY: build_pending_task(
                   f"open {FN} and show me the sheet", FN)}
    res, record = _selection(dake_entry, "Read row 202.")
    assert "requested_cells" not in record, record
    direct = _direct_result(res, record)
    assert isinstance(direct["structured_result"], dict)
    response = await _turn(orch, session, "That filename is correct", direct)
    expected = ap.present_from_record(direct["structured_result"])["answer"]
    assert response["message"] == expected, response["message"]
    assert "Requested cells" not in response["message"]


@pytest.mark.asyncio
async def test_an_invalid_selection_is_never_delivered_verbatim(dake_entry, durable_metadata_db):
    orch = _orch()
    session = {"id": "s-invalid", "history": []}
    res, record = _selection(dake_entry, CELL_READ)
    response = await _turn(orch, session, CELL_READ,
                           _direct_result(res, record, selection_valid=False),
                           attachments=True)
    assert "Requested cells" not in response["message"], response["message"]


@pytest.mark.asyncio
async def test_a_failed_direct_read_keeps_its_existing_response(dake_entry, durable_metadata_db):
    """A read that did not complete (e.g. a timeout) must answer as before:
    no verbatim cell text, no crash while composing the response."""
    orch = _orch()
    session = {"id": "s-failed", "history": []}
    failed = {"ok": False, "block": "", "reason": "direct confirmed read timed out",
              "meta": {}, "identity": {}, "identity_verified": False,
              "coverage_complete": False, "retrieval_complete": False}
    response = await _turn(orch, session, CELL_READ, failed, attachments=True)
    assert isinstance(response, dict) and "message" in response, response
    assert "Requested cells" not in response["message"], response["message"]
    assert response["data"].get("table_selection") is None, response["data"]
