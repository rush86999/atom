"""Unit tests for the sheet dataset catalog (core/sheet_dataset_service.py).

Covers the freshness contract end to end: byte-hash idempotency, version
supersession + GC, kill switch, secrets fail-closed pass, Parquet roundtrip
queryable via DuckDB, and the NL→SQL answer path with its freshness gate.

Run: cd backend && python -m pytest tests/unit/test_sheet_dataset_service.py -q
(TESTING=1 is forced by tests/conftest.py — scratch SQLite, never the live DB.)
"""
import asyncio
import datetime as _dt
import io
import json
from pathlib import Path

import pandas as pd
import pytest

from core.database import Base, engine
from core.sheet_dataset_service import (
    SHEET_ROW_COL,
    _PARSER_REVISION,
    _PARSER_REVISION_KEY,
    _RETIRED_PATHS_KEY,
    _copy_is_fresh,
    answer_from_datasets,
    gc_workspace_datasets_sync,
    load_formulas_for_parquet,
    materialize_sheet_bytes_sync,
    render_dataset_answer,
    revoke_datasets_for_document,
)


@pytest.fixture(autouse=True)
def _isolated_store(tmp_path, monkeypatch):
    """Parquet writes go to a per-test temp root; catalog rows are cleaned."""
    import core.models  # noqa: F401 — register DatasetEntry on Base metadata
    from core.database import SessionLocal
    from core.models import DatasetEntry

    Base.metadata.create_all(bind=engine)
    monkeypatch.setenv("ATOM_DATA_DIR", str(tmp_path))
    yield
    with SessionLocal() as db:
        db.query(DatasetEntry).delete()
        db.commit()


def _price_df(price=14145.0):
    return pd.DataFrame({
        "Item Number": ["WG-350DSAV", "LINMAC-2"],
        "Description": ["Vertical machining center", "Linear motor kit"],
        "Price": [price, 9800.0],
    })


def _xlsx_bytes(sheets: dict) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for name, df in sheets.items():
            df.to_excel(writer, sheet_name=name, index=False)
    return buf.getvalue()


def _materialize(content=None, **kw):
    return materialize_sheet_bytes_sync(
        content if content is not None else _xlsx_bytes({"Machine Pricing": _price_df()}),
        file_name=kw.pop("file_name", "Consolidated Price List 2019.xlsx"),
        source=kw.pop("source", "zoho_workdrive"),
        user_id="u1",
        workspace_id="ws-test",
        external_id=kw.pop("external_id", "file-123"),
        **kw,
    )


def _entries():
    from core.database import SessionLocal
    from core.models import DatasetEntry

    with SessionLocal() as db:
        return db.query(DatasetEntry).all()


def _sparse_xlsx_bytes():
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Quotes"
    sheet["A2"] = "Acme Quotation"  # one-cell banner, not the header
    sheet["A11"] = "Item Code"
    sheet["B11"] = "Vendor"
    sheet["R11"] = "Quote"
    sheet["A12"] = "Q-001"
    sheet["B12"] = "Beta LLC"
    sheet["R12"] = 4321.5
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _legacy_sparse_row():
    """Materialize the sparse workbook, then point its active catalog row at a
    readable pre-fix artifact with legacy (revision-less) columns_json."""
    from core.database import SessionLocal
    from core.models import DatasetEntry

    content = _sparse_xlsx_bytes()
    result = _materialize(
        content=content, file_name="sparse-quotes.xlsx", external_id="sparse-repair"
    )
    assert result["status"] == "materialized"
    dataset = result["datasets"][0]
    generated_path = Path(dataset["parquet_path"])
    version_dir = generated_path.parent
    old_path = version_dir / "legacy-sparse.parquet"
    # Legacy columns were stabilized to strings before the Parquet write; keep
    # the fixture in that same shape so Arrow accepts the mixed-value column.
    legacy_frame = pd.DataFrame({
        "Acme Quotation": ["Vendor", "Beta LLC"],
        "c2": ["Quote", "4321.5"],
    })
    legacy_frame.to_parquet(old_path, index=False)
    old_sidecar = Path(str(old_path) + ".formulas.json")
    old_sidecar.write_text(
        json.dumps({"sheet": "Quotes", "formulas": {"A2": "=LEGACY"}})
    )
    legacy_metadata = {
        "columns": [
            {"name": "Acme Quotation", "samples": ["Vendor"]},
            {"name": "c2", "samples": ["Quote"]},
        ],
        "coverage": {
            "known": True,
            "source_row_count": len(legacy_frame),
            "materialized_row_count": len(legacy_frame),
            "truncated": False,
            "row_cap": 500000,
        },
    }
    with SessionLocal() as db:
        row = db.query(DatasetEntry).filter(DatasetEntry.id == dataset["id"]).one()
        row.parquet_path = str(old_path)
        row.columns_json = json.dumps(legacy_metadata)
        row.row_count = len(legacy_frame)
        row.column_count = len(legacy_frame.columns)
        row.source_modified_at = _dt.datetime(2026, 9, 1, tzinfo=_dt.timezone.utc)
        db.commit()
        original = {
            "id": row.id,
            "dataset_name": row.dataset_name,
            "entity_name": row.entity_name,
            "content_hash": row.content_hash,
            "workspace_id": row.workspace_id,
            "created_by": row.created_by,
            "source": row.source,
            "external_id": row.external_id,
            "file_name": row.file_name,
            "source_document_id": row.source_document_id,
            "columns_json": row.columns_json,
        }
    # The pointer now names only the legacy artifact; drop the generated copy
    # so the fixture starts with exactly one live generation for this row.
    for unused in (generated_path, Path(str(generated_path) + ".formulas.json")):
        if unused != old_path:
            try:
                unused.unlink()
            except FileNotFoundError:
                pass
    return {
        "content": content,
        "original": original,
        "old_path": old_path,
        "old_sidecar": old_sidecar,
        "old_frame": pd.read_parquet(old_path),
        "old_bytes": old_path.read_bytes(),
        "old_sidecar_text": old_sidecar.read_text(),
    }


def _materialize_sparse_repair(content):
    return _materialize(
        content=content, file_name="sparse-quotes.xlsx", external_id="sparse-repair"
    )


def _set_raw_columns_json(row_id, raw_text):
    """Write columns_json via raw SQL so the stored SQL text is exact."""
    from sqlalchemy import text as sql_text

    from core.database import SessionLocal
    from core.models import DatasetEntry

    with SessionLocal() as db:
        db.execute(
            sql_text(
                f"UPDATE {DatasetEntry.__tablename__} "
                "SET columns_json = :raw WHERE id = :id"
            ),
            {"raw": raw_text, "id": row_id},
        )
        db.commit()


def _raw_columns_json_text(row_id):
    from sqlalchemy import text as sql_text

    from core.database import SessionLocal
    from core.models import DatasetEntry

    with SessionLocal() as db:
        return db.execute(
            sql_text(
                f"SELECT CAST(columns_json AS TEXT) "
                f"FROM {DatasetEntry.__tablename__} WHERE id = :id"
            ),
            {"id": row_id},
        ).scalar_one()


class _FakeLLM:
    def __init__(self, dataset_name, sql):
        self._plan = {"dataset_name": dataset_name, "sql": sql, "note": ""}
        self.calls = 0

    async def generate_structured_response(self, prompt, response_model, **kwargs):
        self.calls += 1
        return response_model(**self._plan)


# ── materialization ──────────────────────────────────────────────────────────


def test_materialize_roundtrip_and_sheet_row():
    result = _materialize()
    assert result["status"] == "materialized"
    (ds,) = result["datasets"]
    assert ds["dataset_name"] == "zoho_workdrive_consolidated_price_list_2019__machine_pricing"
    assert ds["row_count"] == 2

    df = pd.read_parquet(ds["parquet_path"])
    assert list(df.columns) == ["Item Number", "Description", "Price", SHEET_ROW_COL]
    # R# convention: pandas row 0 == spreadsheet row 2 (row 1 is the header).
    assert df[SHEET_ROW_COL].tolist() == [2, 3]
    assert df["Price"].iloc[0] == 14145.0


def test_hash_idempotency_no_reparse_no_duplicates():
    first = _materialize()
    second = _materialize()
    assert first["status"] == "materialized"
    assert second["status"] == "current"
    assert len(_entries()) == 1


def test_new_hash_supersedes_and_gc_keeps_two_versions():
    v1 = _materialize()
    assert v1["status"] == "materialized"

    v2 = _materialize(content=_xlsx_bytes({"Machine Pricing": _price_df(price=15000.0)}))
    assert v2["status"] == "materialized"
    rows = _entries()
    assert sum(1 for r in rows if r.status == "active") == 1
    assert sum(1 for r in rows if r.status == "superseded") == 1

    v3 = _materialize(content=_xlsx_bytes({"Machine Pricing": _price_df(price=16000.0)}))
    assert v3["status"] == "materialized"
    rows = _entries()
    # Steady state: the active version + the last 2 superseded ones on disk.
    assert len(rows) == 3
    assert sum(1 for r in rows if r.status == "active") == 1
    active = [r for r in rows if r.status == "active"][0]
    assert active.status == "active" and all(r.superseded_by for r in rows if r.status != "active")


def test_multi_sheet_supersede_links_same_sheet_successor():
    content = _xlsx_bytes({"A": _price_df(), "B": _price_df()})
    first = _materialize(content=content)
    assert first["status"] == "materialized"
    changed = _xlsx_bytes({"A": _price_df(price=15000.0), "B": _price_df(price=16000.0)})
    second = _materialize(content=changed)
    assert second["status"] == "materialized"

    rows = _entries()
    active = {r.entity_name: r for r in rows if r.status == "active"}
    superseded = [r for r in rows if r.status == "superseded"]
    assert set(active) == {"A", "B"}
    assert len(superseded) == 2
    for old in superseded:
        assert old.superseded_by == active[old.entity_name].id


def test_per_sheet_idempotency_after_partial_failure():
    content = _xlsx_bytes({"A": _price_df(), "B": _price_df()})
    first = _materialize(content=content)
    assert first["status"] == "materialized"
    # Same bytes again: nothing new (both sheets already registered).
    again = _materialize(content=content)
    assert again["status"] == "current"
    assert len(_entries()) == 2


def test_csv_materialization():
    content = "Item Number,Price\nWG-350DSAV,14145.0\n".encode()
    result = _materialize(content=content, file_name="stock.csv", external_id="csv-1")
    assert result["status"] == "materialized"
    (ds,) = result["datasets"]
    df = pd.read_parquet(ds["parquet_path"])
    assert df[SHEET_ROW_COL].tolist() == [2]


def test_non_sheet_and_unparsable_files_skip_cleanly():
    assert _materialize(content=b"hello world", file_name="notes.txt", external_id="t1")[
        "status"
    ] == "skipped"
    garbage = _materialize(content=b"PK\x03\x04 definitely not a workbook",
                           file_name="broken.xlsx", external_id="t2")
    assert garbage["status"] == "skipped"


def test_kill_switch_disables_materialization(monkeypatch):
    monkeypatch.setenv("ATOM_SHEET_DATASETS", "0")
    assert _materialize()["status"] == "disabled"


def test_secrets_never_reach_parquet_verbatim():
    """A flagged API key must come out redacted or keep the sheet out entirely
    (fail closed) — never land unredacted in the queryable store."""
    leaked = pd.DataFrame({
        "Config": ["datasource url", "AKIAIOSFODNN7EXAMPLE"],
        "Value": ["prod", "primary"],
    })
    result = _materialize(content=_xlsx_bytes({"Settings": leaked}), external_id="secret-1")
    if result["status"] == "materialized":
        for ds in result["datasets"]:
            text = pd.read_parquet(ds["parquet_path"]).to_csv()
            assert "AKIAIOSFODNN7EXAMPLE" not in text
    else:
        assert result["status"] == "skipped"


def test_raw_xml_grid_fallback_when_pandas_rejects(monkeypatch):
    """REGRESSION for the flagship file (live 2026-09-07): the Consolidated
    Price List is a Zoho Sheet export whose sharedStrings trip openpyxl
    ('could not read strings from None') — pandas can't see it, so the
    dataset was skipped and the fast path never armed. The raw-XML grid
    fallback must materialize it anyway."""
    import pandas as _pd

    def _raise(*a, **k):
        raise ValueError("Unable to read workbook: could not read strings from None.")

    monkeypatch.setattr(_pd, "read_excel", _raise)
    result = _materialize()
    assert result["status"] == "materialized"
    (ds,) = result["datasets"]
    assert ds["row_count"] == 2
    df = pd.read_parquet(ds["parquet_path"])
    assert df["Item Number"].iloc[0] == "WG-350DSAV"
    assert df["Price"].iloc[0] == 14145.0  # numeric strings promoted
    assert df[SHEET_ROW_COL].tolist() == [2, 3]


def test_raw_grid_frames_direct_formula_and_sparse_cells():
    """Direct unit of the grid extractor: clean cached values (no formula
    annotation), column alignment from cell refs, real row numbers."""
    from core.sheet_dataset_service import _xlsx_raw_grid_frames

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame({
            "Item": ["WG-350DSAV", "LINMAC-2"],
            "Price": [14145.0, 9800.0],
        }).to_excel(writer, sheet_name="Grid", index=False)
    frames = _xlsx_raw_grid_frames(buf.getvalue())
    assert len(frames) == 1
    (name, df), = frames
    assert name == "Grid"
    assert list(df.columns) == ["Item", "Price", SHEET_ROW_COL]
    assert df["Price"].tolist() == [14145.0, 9800.0]
    assert df[SHEET_ROW_COL].tolist() == [2, 3]
    assert "[=" not in str(df.values)  # cached values only, formulas stripped


def test_raw_grid_sectioned_sheet_repeated_header():
    """Sectioned business sheets repeat the same header row before each
    product block — the repeated wide row is the header, and repeat rows are
    excluded from data (live: the LINMAC price list is built this way)."""
    from openpyxl import Workbook
    from core.sheet_dataset_service import _xlsx_raw_grid_frames

    wbk = Workbook()
    ws = wbk.active
    ws.title = "S"
    ws["A1"] = "Acme Price List"          # banner
    ws["A2"] = "Item"
    ws["B2"] = "Price"
    ws["A3"] = "A-1"
    ws["B3"] = 10
    ws["A5"] = "Item"
    ws["B5"] = "Price"
    ws["A6"] = "B-2"
    ws["B6"] = 20
    buf = io.BytesIO()
    wbk.save(buf)

    frames = _xlsx_raw_grid_frames(buf.getvalue())
    (name, df), = frames
    assert name == "S"
    assert list(df.columns) == ["Item", "Price", SHEET_ROW_COL]
    assert df["Item"].tolist() == ["A-1", "B-2"]     # both sections, header rows excluded
    assert df[SHEET_ROW_COL].tolist() == [3, 6]


def test_raw_grid_header_skips_title_banner():
    """Exported business sheets often carry a merged banner above the real
    header ('Linmac Machinery Ltd / Price List'). Densest-row-in-top-band
    wins — the banner must not become the column set."""
    from openpyxl import Workbook
    from core.sheet_dataset_service import _xlsx_raw_grid_frames

    wbk = Workbook()
    ws = wbk.active
    ws.title = "S"
    ws["A1"] = "Linmac Machinery Price List 2019"  # banner: single cell
    ws["A2"] = "Item Number"
    ws["B2"] = "List Price"
    ws["A3"] = "WG-350DSAV"
    ws["B3"] = 14145
    buf = io.BytesIO()
    wbk.save(buf)

    frames = _xlsx_raw_grid_frames(buf.getvalue())
    (name, df), = frames
    assert name == "S"
    assert list(df.columns) == ["Item Number", "List Price", SHEET_ROW_COL]
    assert df["Item Number"].iloc[0] == "WG-350DSAV"
    assert df[SHEET_ROW_COL].tolist() == [3]  # real worksheet row numbers


def test_multi_row_headers_materialize_combined_schema():
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        pd.DataFrame([
            ["Inventory", "Commercial", None],
            ["Item", "Quantity", "Weight kg"],
            ["A-1", 12, 4.5],
        ]).to_excel(writer, sheet_name="Stock", index=False, header=False)
    result = _materialize(
        content=buffer.getvalue(), file_name="stock.xlsx", external_id="multi-header"
    )
    assert result["status"] == "materialized"
    dataset = result["datasets"][0]
    frame = pd.read_parquet(dataset["parquet_path"])
    assert list(frame.columns) == [
        "Inventory Item", "Commercial Quantity", "Weight kg", SHEET_ROW_COL
    ]
    assert frame[SHEET_ROW_COL].tolist() == [3]
    assert frame["Commercial Quantity"].tolist() == [12]


def test_sparse_xlsx_ignores_empty_rows_and_title_banner_for_headers():
    """Empty first row and a one-cell title banner are not headers: missing
    XLSX cells must not stringify to 'nan' and win the header heuristic."""
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Quotes"
    # Row 1 intentionally empty; row 2 is a one-cell title banner.
    sheet["A2"] = "Acme Quotation"
    sheet["A11"] = "Item Code"
    sheet["B11"] = "Vendor"
    sheet["R11"] = "Quote"       # 0-based column index 17
    sheet["A12"] = "Q-001"
    sheet["B12"] = "Beta LLC"
    sheet["R12"] = 4321.5
    buffer = io.BytesIO()
    workbook.save(buffer)

    result = _materialize(
        content=buffer.getvalue(),
        file_name="sparse-quotes.xlsx",
        external_id="sparse-header",
    )
    assert result["status"] == "materialized"
    (dataset,) = result["datasets"]
    frame = pd.read_parquet(dataset["parquet_path"])
    assert list(frame.columns)[17] == "Quote"
    assert frame["Quote"].iloc[0] == 4321.5
    assert frame[SHEET_ROW_COL].tolist() == [12]


def test_legacy_xlsx_same_hash_repair_keeps_identity_and_old_artifact():
    """An old same-hash XLSX row is re-derived on a normal materialize call:
    catalog identity/lineage/scope stay stable and old readable artifacts stay
    untouched while the DB pointer moves to staged replacements."""
    legacy = _legacy_sparse_row()
    original = legacy["original"]
    old_path = legacy["old_path"]
    old_sidecar = legacy["old_sidecar"]

    repaired = _materialize_sparse_repair(legacy["content"])
    assert repaired["status"] == "materialized"
    assert repaired.get("repaired") == 1
    assert len(_entries()) == 1
    (dataset,) = repaired["datasets"]
    assert dataset["id"] == original["id"]
    assert dataset["dataset_name"] == original["dataset_name"]
    assert dataset["entity_name"] == original["entity_name"]
    assert dataset["content_hash"] == original["content_hash"]
    assert dataset["workspace_id"] == original["workspace_id"]
    assert dataset["created_by"] == original["created_by"]
    assert dataset["source_document_id"] == original["source_document_id"]
    assert dataset["source"] == original["source"]
    assert dataset["external_id"] == original["external_id"]
    assert dataset["file_name"] == original["file_name"]
    assert dataset["parquet_path"] != str(old_path)

    revised = pd.read_parquet(dataset["parquet_path"])
    assert list(revised.columns)[17] == "Quote"
    assert revised["Quote"].iloc[0] == 4321.5
    assert revised[SHEET_ROW_COL].tolist() == [12]
    metadata = json.loads(_entries()[0].columns_json)
    assert metadata[_PARSER_REVISION_KEY] == _PARSER_REVISION
    # The replaced generation is tracked atomically with the pointer swap.
    assert metadata[_RETIRED_PATHS_KEY] == [str(old_path)]

    # Old artifact and sidecar remain readable exactly as before the switch.
    assert old_path.exists()
    assert old_path.read_bytes() == legacy["old_bytes"]
    pd.testing.assert_frame_equal(pd.read_parquet(old_path), legacy["old_frame"])
    assert old_sidecar.read_text() == legacy["old_sidecar_text"]
    assert load_formulas_for_parquet(str(old_path)) == {"A2": "=LEGACY"}


def test_legacy_xlsx_repair_repeated_call_is_current_without_reparse(monkeypatch):
    legacy = _legacy_sparse_row()
    repaired = _materialize_sparse_repair(legacy["content"])
    assert repaired["status"] == "materialized"
    assert repaired.get("repaired") == 1
    repaired_path = repaired["datasets"][0]["parquet_path"]

    def _unexpected_parse(*args, **kwargs):
        raise AssertionError("current repaired rows must skip reparse")

    monkeypatch.setattr(
        "core.sheet_dataset_service._extract_sheet_frames", _unexpected_parse
    )
    repeated = _materialize_sparse_repair(legacy["content"])
    assert repeated["status"] == "current"
    assert repeated.get("repaired") == 0
    assert repeated["datasets"][0]["id"] == legacy["original"]["id"]
    assert repeated["datasets"][0]["parquet_path"] == repaired_path
    assert len(_entries()) == 1
    assert legacy["old_path"].read_bytes() == legacy["old_bytes"]
    assert legacy["old_sidecar"].read_text() == legacy["old_sidecar_text"]


def test_legacy_xlsx_repair_failed_staging_preserves_previous_read(monkeypatch):
    legacy = _legacy_sparse_row()
    old_path = legacy["old_path"]
    version_dir = old_path.parent
    before = sorted(p.name for p in version_dir.iterdir())

    def _fail_write(df, target):
        raise OSError("disk full while staging")

    monkeypatch.setattr(
        "core.sheet_dataset_service._write_parquet_atomic", _fail_write
    )
    failed = _materialize_sparse_repair(legacy["content"])
    assert failed["status"] == "skipped"
    assert failed["reason"].startswith("repair_staging_failed")
    assert "repaired" not in failed

    rows = _entries()
    assert len(rows) == 1
    row = rows[0]
    assert row.id == legacy["original"]["id"]
    assert row.status == "active"
    assert row.parquet_path == str(old_path)
    assert row.columns_json == legacy["original"]["columns_json"]
    assert row.content_hash == legacy["original"]["content_hash"]
    assert row.dataset_name == legacy["original"]["dataset_name"]
    assert row.source_document_id == legacy["original"]["source_document_id"]
    assert sorted(p.name for p in version_dir.iterdir()) == before
    assert old_path.read_bytes() == legacy["old_bytes"]
    assert legacy["old_sidecar"].read_text() == legacy["old_sidecar_text"]
    pd.testing.assert_frame_equal(pd.read_parquet(old_path), legacy["old_frame"])


def test_legacy_xlsx_repair_guard_blocks_concurrent_revocation(monkeypatch):
    from core.database import SessionLocal
    from core.models import DatasetEntry
    from core.sheet_dataset_service import _write_parquet_atomic

    legacy = _legacy_sparse_row()

    def _revoke_during_staging(df, target):
        _write_parquet_atomic(df, target)
        with SessionLocal() as db:
            row = db.query(DatasetEntry).filter(
                DatasetEntry.id == legacy["original"]["id"]
            ).one()
            row.status = "removed"
            db.commit()

    monkeypatch.setattr(
        "core.sheet_dataset_service._write_parquet_atomic", _revoke_during_staging
    )
    result = _materialize_sparse_repair(legacy["content"])
    assert result["status"] == "skipped"
    assert result["reason"] == "repair_conflict"
    assert "repaired" not in result

    row = _entries()[0]
    assert row.status == "removed"
    assert row.parquet_path == str(legacy["old_path"])
    assert row.columns_json == legacy["original"]["columns_json"]
    assert legacy["old_path"].read_bytes() == legacy["old_bytes"]
    pd.testing.assert_frame_equal(
        pd.read_parquet(legacy["old_path"]), legacy["old_frame"]
    )


def test_legacy_xlsx_repair_guard_blocks_concurrent_lineage_link(monkeypatch):
    from core.database import SessionLocal
    from core.models import DatasetEntry
    from core.sheet_dataset_service import _write_parquet_atomic

    legacy = _legacy_sparse_row()
    legacy_columns = legacy["original"]["columns_json"]
    with SessionLocal() as db:
        row = db.query(DatasetEntry).filter(
            DatasetEntry.id == legacy["original"]["id"]
        ).one()
        row.source_document_id = None
        db.commit()

    def _link_during_staging(df, target):
        _write_parquet_atomic(df, target)
        with SessionLocal() as db:
            row = db.query(DatasetEntry).filter(
                DatasetEntry.id == legacy["original"]["id"]
            ).one()
            row.source_document_id = "doc-concurrent"
            db.commit()

    monkeypatch.setattr(
        "core.sheet_dataset_service._write_parquet_atomic", _link_during_staging
    )
    result = _materialize_sparse_repair(legacy["content"])
    assert result["status"] == "skipped"
    assert result["reason"] == "repair_conflict"
    assert "repaired" not in result

    row = _entries()[0]
    assert row.source_document_id == "doc-concurrent"
    assert row.parquet_path == str(legacy["old_path"])
    assert row.columns_json == legacy_columns
    assert legacy["old_path"].read_bytes() == legacy["old_bytes"]
    assert legacy["old_sidecar"].read_text() == legacy["old_sidecar_text"]


def test_legacy_xlsx_repair_guard_blocks_concurrent_metadata_change(monkeypatch):
    from core.database import SessionLocal
    from core.models import DatasetEntry
    from core.sheet_dataset_service import _write_parquet_atomic

    legacy = _legacy_sparse_row()
    concurrent_columns = json.dumps({
        "columns": [{"name": "Concurrent", "samples": []}],
        "coverage": {"known": True},
        "concurrent_marker": True,
    })

    def _edit_metadata_during_staging(df, target):
        _write_parquet_atomic(df, target)
        with SessionLocal() as db:
            row = db.query(DatasetEntry).filter(
                DatasetEntry.id == legacy["original"]["id"]
            ).one()
            row.columns_json = concurrent_columns
            db.commit()

    monkeypatch.setattr(
        "core.sheet_dataset_service._write_parquet_atomic",
        _edit_metadata_during_staging,
    )
    result = _materialize_sparse_repair(legacy["content"])
    assert result["status"] == "skipped"
    assert result["reason"] == "repair_conflict"
    assert "repaired" not in result

    row = _entries()[0]
    assert row.source_document_id == legacy["original"]["source_document_id"]
    assert row.parquet_path == str(legacy["old_path"])
    assert row.columns_json == concurrent_columns
    assert legacy["old_path"].read_bytes() == legacy["old_bytes"]
    assert legacy["old_sidecar"].read_text() == legacy["old_sidecar_text"]


def test_repair_columns_json_guard_compiles_text_equality_on_postgresql():
    """PostgreSQL json has no equality operator: the refresh CAS guard must
    compare CAST(columns_json AS TEXT), preserving SQL NULL vs JSON null."""
    from sqlalchemy.dialects import postgresql

    from core.models import DatasetEntry
    from core.sheet_dataset_service import _columns_json_text_cas_predicate

    column_ref = f"{DatasetEntry.__tablename__}.columns_json"
    dialect = postgresql.dialect()

    text_guard = str(
        _columns_json_text_cas_predicate('{"columns": []}').compile(
            dialect=dialect,
            compile_kwargs={"literal_binds": True},
        )
    )
    assert f"CAST({column_ref} AS TEXT) =" in text_guard
    assert f"{column_ref} =" not in text_guard.replace(
        f"CAST({column_ref} AS TEXT)", ""
    )

    null_guard = str(
        _columns_json_text_cas_predicate(None).compile(
            dialect=dialect,
            compile_kwargs={"literal_binds": True},
        )
    )
    assert f"CAST({column_ref} AS TEXT) IS NULL" in null_guard

    json_null_guard = str(
        _columns_json_text_cas_predicate("null").compile(
            dialect=dialect,
            compile_kwargs={"literal_binds": True},
        )
    )
    assert f"CAST({column_ref} AS TEXT) = 'null'" in json_null_guard
    assert "IS NULL" not in json_null_guard


def test_legacy_xlsx_repair_uses_exact_stored_columns_json_text():
    legacy = _legacy_sparse_row()
    original = legacy["original"]
    raw_text = (
        "{\n"
        '  "coverage": {"known": true, "materialized_row_count": 2, '
        '"row_cap": 500000, "source_row_count": 2, "truncated": false},\n'
        '  "columns": [{"samples": ["Vendor"], "name": "Acme Quotation"}, '
        '{"samples": ["Quote"], "name": "c2"}]\n'
        "}"
    )
    assert raw_text != json.dumps(json.loads(raw_text))
    _set_raw_columns_json(original["id"], raw_text)
    assert _raw_columns_json_text(original["id"]) == raw_text

    repaired = _materialize_sparse_repair(legacy["content"])
    assert repaired["status"] == "materialized"
    assert repaired.get("repaired") == 1
    metadata = json.loads(_entries()[0].columns_json)
    assert metadata[_PARSER_REVISION_KEY] == _PARSER_REVISION
    assert metadata[_RETIRED_PATHS_KEY] == [str(legacy["old_path"])]


@pytest.mark.parametrize("original_raw", [None, "null"])
def test_legacy_xlsx_repair_accepts_sql_null_and_serialized_json_null(original_raw):
    legacy = _legacy_sparse_row()
    original = legacy["original"]
    _set_raw_columns_json(original["id"], original_raw)
    assert _raw_columns_json_text(original["id"]) == original_raw

    repaired = _materialize_sparse_repair(legacy["content"])
    assert repaired["status"] == "materialized"
    assert repaired.get("repaired") == 1
    metadata = json.loads(_entries()[0].columns_json)
    assert metadata[_PARSER_REVISION_KEY] == _PARSER_REVISION
    assert metadata[_RETIRED_PATHS_KEY] == [str(legacy["old_path"])]


@pytest.mark.parametrize(
    "original_raw,concurrent_raw",
    [(None, "null"), ("null", None)],
)
def test_legacy_xlsx_repair_guard_distinguishes_sql_null_from_json_null(
    monkeypatch, original_raw, concurrent_raw,
):
    from core.sheet_dataset_service import _write_parquet_atomic

    legacy = _legacy_sparse_row()
    original = legacy["original"]
    _set_raw_columns_json(original["id"], original_raw)
    assert _raw_columns_json_text(original["id"]) == original_raw

    def _swap_null_representation(df, target):
        _write_parquet_atomic(df, target)
        _set_raw_columns_json(original["id"], concurrent_raw)

    monkeypatch.setattr(
        "core.sheet_dataset_service._write_parquet_atomic",
        _swap_null_representation,
    )
    result = _materialize_sparse_repair(legacy["content"])
    assert result["status"] == "skipped"
    assert result["reason"] == "repair_conflict"
    assert "repaired" not in result

    row = _entries()[0]
    assert row.parquet_path == str(legacy["old_path"])
    assert _raw_columns_json_text(original["id"]) == concurrent_raw
    assert legacy["old_path"].read_bytes() == legacy["old_bytes"]
    assert legacy["old_sidecar"].read_text() == legacy["old_sidecar_text"]


def test_legacy_xlsx_repair_guard_blocks_reformatted_metadata(monkeypatch):
    from core.sheet_dataset_service import _write_parquet_atomic

    legacy = _legacy_sparse_row()
    original = legacy["original"]
    original_raw = (
        '{"columns": [{"name": "Acme Quotation", "samples": ["Vendor"]}, '
        '{"name": "c2", "samples": ["Quote"]}], '
        '"coverage": {"known": true, "source_row_count": 2, '
        '"materialized_row_count": 2, "truncated": false, "row_cap": 500000}}'
    )
    reformatted_raw = (
        '{ "coverage": { "known": true, "source_row_count": 2, '
        '"materialized_row_count": 2, "truncated": false, "row_cap": 500000 }, '
        '"columns": [ { "name": "Acme Quotation", "samples": ["Vendor"] }, '
        '{ "name": "c2", "samples": ["Quote"] } ] }'
    )
    assert json.loads(original_raw) == json.loads(reformatted_raw)
    _set_raw_columns_json(original["id"], original_raw)

    def _reformat_metadata_during_staging(df, target):
        _write_parquet_atomic(df, target)
        _set_raw_columns_json(original["id"], reformatted_raw)

    monkeypatch.setattr(
        "core.sheet_dataset_service._write_parquet_atomic",
        _reformat_metadata_during_staging,
    )
    result = _materialize_sparse_repair(legacy["content"])
    assert result["status"] == "skipped"
    assert result["reason"] == "repair_conflict"

    row = _entries()[0]
    assert row.parquet_path == str(legacy["old_path"])
    assert _raw_columns_json_text(original["id"]) == reformatted_raw


def test_legacy_xlsx_repair_supports_nullable_lineage_and_metadata():
    from core.database import SessionLocal
    from core.models import DatasetEntry

    legacy = _legacy_sparse_row()
    with SessionLocal() as db:
        row = db.query(DatasetEntry).filter(
            DatasetEntry.id == legacy["original"]["id"]
        ).one()
        row.source_document_id = None
        row.columns_json = None
        db.commit()

    repaired = _materialize_sparse_repair(legacy["content"])
    assert repaired["status"] == "materialized"
    assert repaired.get("repaired") == 1
    row = _entries()[0]
    assert row.source_document_id == legacy["original"]["source_document_id"]
    metadata = json.loads(row.columns_json)
    assert metadata[_PARSER_REVISION_KEY] == _PARSER_REVISION
    assert metadata[_RETIRED_PATHS_KEY] == [str(legacy["old_path"])]


def test_legacy_xlsx_repair_ignores_other_workspace_rows(tmp_path):
    from core.database import SessionLocal
    from core.models import DatasetEntry

    legacy = _legacy_sparse_row()
    original = legacy["original"]
    foreign_path = tmp_path / "ws-foreign" / "shared" / "legacy-foreign.parquet"
    foreign_path.parent.mkdir(parents=True, exist_ok=True)
    legacy["old_frame"].to_parquet(foreign_path, index=False)
    foreign_sidecar = Path(str(foreign_path) + ".formulas.json")
    foreign_sidecar.write_text(
        json.dumps({"sheet": "Quotes", "formulas": {"A2": "=FOREIGN"}})
    )
    foreign_columns = original["columns_json"]
    foreign_dataset_name = f"{original['dataset_name']}_foreign"
    with SessionLocal() as db:
        foreign = DatasetEntry(
            workspace_id="ws-foreign",
            created_by="u-foreign",
            source_kind="file",
            source=original["source"],
            external_id=original["external_id"],
            file_name=original["file_name"],
            source_document_id=original["source_document_id"],
            content_hash=original["content_hash"],
            entity_name="Foreign worksheet",
            dataset_name=foreign_dataset_name,
            parquet_path=str(foreign_path),
            row_count=len(legacy["old_frame"]),
            column_count=len(legacy["old_frame"].columns),
            columns_json=foreign_columns,
            status="active",
        )
        db.add(foreign)
        db.commit()
        db.refresh(foreign)
        foreign_id = foreign.id
        foreign_ingested_at = foreign.ingested_at
    foreign_bytes = foreign_path.read_bytes()
    foreign_sidecar_text = foreign_sidecar.read_text()
    foreign_dir_before = sorted(p.name for p in foreign_path.parent.iterdir())

    repaired = _materialize_sparse_repair(legacy["content"])
    assert repaired["status"] == "materialized"
    assert repaired.get("repaired") == 1
    assert [ds["id"] for ds in repaired["datasets"]] == [original["id"]]
    assert all(ds["workspace_id"] == "ws-test" for ds in repaired["datasets"])

    caller = next(r for r in _entries() if r.id == original["id"])
    assert caller.workspace_id == "ws-test"
    assert caller.parquet_path != str(legacy["old_path"])
    assert json.loads(caller.columns_json)[_PARSER_REVISION_KEY] == _PARSER_REVISION

    with SessionLocal() as db:
        foreign_row = db.query(DatasetEntry).filter(
            DatasetEntry.id == foreign_id
        ).one()
        assert foreign_row.workspace_id == "ws-foreign"
        assert foreign_row.parquet_path == str(foreign_path)
        assert foreign_row.columns_json == foreign_columns
        assert foreign_row.source_document_id == original["source_document_id"]
        assert foreign_row.dataset_name == foreign_dataset_name
        assert foreign_row.status == "active"
        assert foreign_row.ingested_at == foreign_ingested_at
    assert foreign_path.read_bytes() == foreign_bytes
    assert foreign_sidecar.read_text() == foreign_sidecar_text
    assert sorted(p.name for p in foreign_path.parent.iterdir()) == foreign_dir_before


def test_legacy_xlsx_repair_partial_staging_failure_cleans_staged_files(monkeypatch):
    legacy = _legacy_sparse_row()
    old_path = legacy["old_path"]
    version_dir = old_path.parent
    before = sorted(p.name for p in version_dir.iterdir())

    def _fail_sidecar(target, sheet_name, formulas, *, strict=False):
        raise OSError("sidecar staging failed")

    monkeypatch.setattr(
        "core.sheet_dataset_service._write_formula_sidecar", _fail_sidecar
    )
    failed = _materialize_sparse_repair(legacy["content"])
    assert failed["status"] == "skipped"
    assert failed["reason"].startswith("repair_staging_failed")

    rows = _entries()
    assert len(rows) == 1
    row = rows[0]
    assert row.id == legacy["original"]["id"]
    assert row.status == "active"
    assert row.parquet_path == str(old_path)
    assert row.columns_json == legacy["original"]["columns_json"]
    # The Parquet written before the sidecar failed was cleaned up too.
    assert sorted(p.name for p in version_dir.iterdir()) == before
    assert old_path.read_bytes() == legacy["old_bytes"]
    assert legacy["old_sidecar"].read_text() == legacy["old_sidecar_text"]


def test_legacy_xlsx_repair_then_revocation_removes_both_generations():
    from core.database import SessionLocal

    legacy = _legacy_sparse_row()
    old_path = legacy["old_path"]
    old_sidecar = legacy["old_sidecar"]
    assert legacy["original"]["source_document_id"]
    repaired = _materialize_sparse_repair(legacy["content"])
    assert repaired["status"] == "materialized"
    assert repaired.get("repaired") == 1
    new_path = Path(repaired["datasets"][0]["parquet_path"])
    new_sidecar = Path(str(new_path) + ".formulas.json")
    assert new_path != old_path
    assert new_path.exists() and new_sidecar.exists()
    assert old_path.exists() and old_sidecar.exists()
    metadata = json.loads(_entries()[0].columns_json)
    assert metadata[_RETIRED_PATHS_KEY] == [str(old_path)]

    with SessionLocal() as db:
        result = revoke_datasets_for_document(
            db,
            doc_id=legacy["original"]["source_document_id"],
            workspace_id=legacy["original"]["workspace_id"],
        )
    assert result["state"] == "revoked"
    assert result["revoked"] == 1
    assert result["files_deleted"] == 4
    rows = _entries()
    assert len(rows) == 1
    assert rows[0].id == legacy["original"]["id"]
    assert rows[0].status == "removed"
    assert not old_path.exists()
    assert not old_sidecar.exists()
    assert not new_path.exists()
    assert not new_sidecar.exists()


def test_legacy_xlsx_repair_then_quota_eviction_removes_both_generations(monkeypatch):
    legacy = _legacy_sparse_row()
    old_path = legacy["old_path"]
    old_sidecar = legacy["old_sidecar"]
    repaired = _materialize_sparse_repair(legacy["content"])
    assert repaired["status"] == "materialized"
    assert repaired.get("repaired") == 1
    new_path = Path(repaired["datasets"][0]["parquet_path"])
    new_sidecar = Path(str(new_path) + ".formulas.json")

    monkeypatch.setattr("core.sheet_dataset_service._GC_GRACE_S", 0)
    outcome = gc_workspace_datasets_sync("ws-test", max_store_bytes=0)
    assert outcome["status"] == "ok"
    assert outcome["evicted"] == 1
    assert _entries() == []
    assert not old_path.exists()
    assert not old_sidecar.exists()
    assert not new_path.exists()
    assert not new_sidecar.exists()


def test_legacy_xlsx_repair_supersession_gc_removes_retired_generation():
    from core.database import SessionLocal
    from core.models import DatasetEntry

    legacy = _legacy_sparse_row()
    old_path = legacy["old_path"]
    old_sidecar = legacy["old_sidecar"]
    repaired = _materialize_sparse_repair(legacy["content"])
    assert repaired["status"] == "materialized"
    repaired_path = Path(repaired["datasets"][0]["parquet_path"])
    repaired_sidecar = Path(str(repaired_path) + ".formulas.json")

    # Make the repaired row the oldest so the keep-2 supersession GC evicts it.
    with SessionLocal() as db:
        row = db.query(DatasetEntry).filter(
            DatasetEntry.id == legacy["original"]["id"]
        ).one()
        row.ingested_at = _dt.datetime(2026, 1, 1, tzinfo=_dt.timezone.utc)
        db.commit()

    for offset, price in enumerate((15000.0, 16000.0, 17000.0), start=1):
        changed = _materialize(
            content=_xlsx_bytes({"Quotes": _price_df(price=price)}),
            file_name="sparse-quotes.xlsx",
            external_id="sparse-repair",
        )
        assert changed["status"] == "materialized"
        with SessionLocal() as db:
            row = db.query(DatasetEntry).filter(
                DatasetEntry.id == changed["datasets"][0]["id"]
            ).one()
            row.ingested_at = _dt.datetime(
                2026, 1 + offset, 1, tzinfo=_dt.timezone.utc
            )
            db.commit()

    rows = _entries()
    assert str(legacy["original"]["id"]) not in {str(r.id) for r in rows}
    assert len(rows) == 3
    assert not old_path.exists()
    assert not old_sidecar.exists()
    assert not repaired_path.exists()
    assert not repaired_sidecar.exists()
    for row in rows:
        assert Path(row.parquet_path).exists()
        assert Path(str(row.parquet_path) + ".formulas.json").exists()


def test_repair_revocation_protects_another_datasets_shared_copy():
    from core.database import SessionLocal
    from core.models import DatasetEntry

    legacy = _legacy_sparse_row()
    old_path = legacy["old_path"]
    old_sidecar = legacy["old_sidecar"]
    repaired = _materialize_sparse_repair(legacy["content"])
    assert repaired["status"] == "materialized"
    repaired_path = Path(repaired["datasets"][0]["parquet_path"])
    repaired_sidecar = Path(str(repaired_path) + ".formulas.json")

    other = _materialize(
        content=_xlsx_bytes({"Other": _price_df()}),
        file_name="other-quotes.xlsx",
        external_id="other-shared",
    )
    assert other["status"] == "materialized"
    other_dataset = other["datasets"][0]
    other_original = Path(other_dataset["parquet_path"])
    other_original_sidecar = Path(str(other_original) + ".formulas.json")
    # Another dataset now shares the legacy artifact replaced by the repair.
    with SessionLocal() as db:
        row = db.query(DatasetEntry).filter(
            DatasetEntry.id == other_dataset["id"]
        ).one()
        row.parquet_path = str(old_path)
        db.commit()
    for unused in (other_original, other_original_sidecar):
        unused.unlink()

    with SessionLocal() as db:
        first = revoke_datasets_for_document(
            db,
            doc_id=legacy["original"]["source_document_id"],
            workspace_id=legacy["original"]["workspace_id"],
        )
    assert first["state"] == "revoked"
    assert not repaired_path.exists()
    assert not repaired_sidecar.exists()
    # The shared legacy copy belongs to the other dataset and must survive.
    assert old_path.exists()
    assert old_sidecar.exists()
    pd.testing.assert_frame_equal(pd.read_parquet(old_path), legacy["old_frame"])

    # Revoking that owner later still cleans its copy (the first row's
    # removed tombstone must not pin it forever).
    with SessionLocal() as db:
        second = revoke_datasets_for_document(
            db,
            doc_id=other_dataset["source_document_id"],
            workspace_id=other_dataset["workspace_id"],
        )
    assert second["state"] == "revoked"
    assert not old_path.exists()
    assert not old_sidecar.exists()


def test_header_normalization_blank_and_duplicate_names():
    """Direct unit of the header heuristic (pandas renames duplicates on
    read_excel, so exercising the normalizer itself is the honest test)."""
    from core.sheet_dataset_service import _normalize_columns

    cols = _normalize_columns([" ", "Unnamed: 3", None, "Price", "Price", 3.0])
    assert cols[0] == "c1"  # blank → positional
    assert cols[1] == "c2"  # pandas 'Unnamed: N' → positional
    assert cols[2] == "c3"  # missing header cell → positional
    assert cols.count("Price") == 1 and "Price_2" in cols  # dup → suffix
    assert cols[5] == "3.0"  # numeric header cell stringified, kept as-is
    assert "__sheet_row" not in cols  # meta column name is reserved


# ── freshness gate ───────────────────────────────────────────────────────────


def test_freshness_hint_mismatch_is_not_fresh():
    _materialize(source_modified_at=_dt.datetime(2026, 9, 1, tzinfo=_dt.timezone.utc))
    entries = [
        {
            "ingested_at": e.ingested_at.isoformat() if e.ingested_at else None,
            "source_modified_at": (
                e.source_modified_at.isoformat() if e.source_modified_at else None
            ),
        }
        for e in _entries()
    ]
    assert _copy_is_fresh(entries, "2026-09-01T00:00:00+00:00")
    assert not _copy_is_fresh(entries, "2026-09-06T00:00:00+00:00")  # source moved on
    # No proof at all (unparsable/absent on BOTH sides) → not fresh.
    assert not _copy_is_fresh([{"ingested_at": None, "source_modified_at": None}], None)


# ── NL→SQL answer path ───────────────────────────────────────────────────────


def _answer(query, llm, hint=None):
    return asyncio.run(
        answer_from_datasets(
            "zoho_workdrive", "file-123", query, llm_service=llm,
            source_modified_hint=hint,
        )
    )


def test_answer_from_datasets_happy_path():
    _materialize(source_modified_at=_dt.datetime(2026, 9, 1, tzinfo=_dt.timezone.utc))
    llm = _FakeLLM(
        "zoho_workdrive_consolidated_price_list_2019__machine_pricing",
        'SELECT "Item Number", Price, __sheet_row FROM df WHERE "Item Number" = \'WG-350DSAV\'',
    )
    result = _answer("price of WG-350DSAV", llm, hint="2026-09-01T00:00:00+00:00")
    assert result is not None and result["row_count"] == 1
    assert result["rows"][0]["Item Number"] == "WG-350DSAV"
    assert result["rows"][0][SHEET_ROW_COL] == 2
    rendered = render_dataset_answer(result)
    assert "R2" in rendered and "14145" in rendered


def test_answer_stale_copy_returns_none():
    _materialize(source_modified_at=_dt.datetime(2026, 9, 1, tzinfo=_dt.timezone.utc))
    llm = _FakeLLM(
        "zoho_workdrive_consolidated_price_list_2019__machine_pricing",
        "SELECT * FROM df",
    )
    # Source's mtime moved past the copy → must refuse and let the live path run.
    assert _answer("any", llm, hint="2026-09-06T00:00:00+00:00") is None


def test_answer_rejects_non_select_sql():
    _materialize()
    llm = _FakeLLM(
        "zoho_workdrive_consolidated_price_list_2019__machine_pricing",
        "DELETE FROM df",
    )
    assert _answer("any", llm) is None


def test_answer_no_llm_or_no_datasets_returns_none():
    _materialize()
    assert _answer("any", None) is None
    llm = _FakeLLM("does_not_exist", "SELECT * FROM df")
    assert _answer("any", llm) is None


def test_answer_bad_column_falls_back_to_none():
    _materialize()
    llm = _FakeLLM(
        "zoho_workdrive_consolidated_price_list_2019__machine_pricing",
        'SELECT "No Such Column" FROM df',
    )
    assert _answer("any", llm) is None


def test_twenty_four_sheet_workbook_preserves_every_sheet_and_types():
    """Representative 24-sheet workbook: no 5-sheet cap, leading zeros stay
    text, blanks stay blanks, and every sheet gets its own catalog entry."""
    sheets = {}
    for index in range(24):
        sheets[f"Region {index + 1:02d}"] = pd.DataFrame({
            "Code": [f"{index:04d}", f"{index:04d}-B"],
            "Amount": [100.0 + index, None if index % 3 == 0 else 50.0],
            "Note": ["first", "second"],
        })
    result = _materialize(
        content=_xlsx_bytes(sheets),
        file_name="twenty_four_regions.xlsx",
        external_id="large-24",
    )
    assert result["status"] == "materialized"
    assert len(result["datasets"]) == 24
    entries = {entry.entity_name: entry for entry in _entries()}
    assert set(entries) == set(sheets)
    first = pd.read_parquet(entries["Region 01"].parquet_path)
    assert first["Code"].iloc[0] == "0000"
    assert first["Amount"].iloc[1] is None or pd.isna(first["Amount"].iloc[1])
    assert len(first) == 2
    last = pd.read_parquet(entries["Region 24"].parquet_path)
    assert last["Code"].iloc[0] == "0023"


def test_csv_zero_padded_codes_mixed_with_ints_and_blanks():
    content = (
        "Item Number,Price\n"
        "00123,14145.0\n"
        "123,14145.5\n"
        ",14146.0\n"
        "456,14146.5\n"
    ).encode()
    result = _materialize(
        content=content,
        file_name="zero-padded-codes.csv",
        external_id="csv-zero-padded-codes",
    )
    assert result["status"] == "materialized"
    (ds,) = result["datasets"]
    df = pd.read_parquet(ds["parquet_path"])
    codes = df.iloc[:, 0]
    assert codes.tolist()[:2] == ["00123", "123"]
    assert pd.isna(codes.iloc[2])
    assert codes.iloc[3] == "456"
    assert df.iloc[:, 1].tolist() == [14145.0, 14145.5, 14146.0, 14146.5]
    assert df[SHEET_ROW_COL].tolist() == [2, 3, 4, 5]


def test_csv_zero_padded_codes_keep_other_columns_inferred():
    content = (
        "Code,Price,Quantity,Discount,Active,Negative,Note\n"
        "00123,14145.00,7,1e-3,True,-5,\n"
        "456,3.14,8,2.5E+2,False,-10,hello\n"
    ).encode()
    result = _materialize(
        content=content,
        file_name="zero-padded-mixed.csv",
        external_id="csv-zero-padded-mixed",
    )
    assert result["status"] == "materialized"
    (ds,) = result["datasets"]
    df = pd.read_parquet(ds["parquet_path"])
    assert df.iloc[:, 0].tolist() == ["00123", "456"]
    assert df.iloc[:, 1].tolist() == [14145.0, 3.14]
    assert df.iloc[:, 2].tolist() == [7, 8]
    assert df.iloc[:, 3].tolist() == [0.001, 250.0]
    assert df.iloc[:, 4].tolist() == [True, False]
    assert df.iloc[:, 5].tolist() == [-5, -10]
    assert pd.isna(df.iloc[:, 6].iloc[0])
    assert df.iloc[:, 6].iloc[1] == "hello"
    assert df[SHEET_ROW_COL].tolist() == [2, 3]


def test_csv_non_padded_numeric_columns_keep_pandas_inference():
    content = (
        "Decimal,Scientific,Negative,Missing\n"
        "0.50,1e-3,-5,\n"
        "12.75,2.5E+2,-10,3\n"
    ).encode()
    result = _materialize(
        content=content,
        file_name="non-padded-numeric.csv",
        external_id="csv-non-padded-numeric",
    )
    assert result["status"] == "materialized"
    (ds,) = result["datasets"]
    df = pd.read_parquet(ds["parquet_path"])
    assert df.iloc[:, 0].tolist() == [0.5, 12.75]
    assert df.iloc[:, 1].tolist() == [0.001, 250.0]
    assert df.iloc[:, 2].tolist() == [-5, -10]
    assert pd.isna(df.iloc[:, 3].iloc[0])
    assert df.iloc[:, 3].iloc[1] == 3
    assert df[SHEET_ROW_COL].tolist() == [2, 3]


def test_csv_zero_padded_codes_with_duplicate_headers():
    content = (
        "Code,Code,Price\n"
        "00123,123,1.5\n"
        "456,789,2.5\n"
    ).encode()
    result = _materialize(
        content=content,
        file_name="zero-padded-duplicate-headers.csv",
        external_id="csv-zero-padded-duplicate-headers",
    )
    assert result["status"] == "materialized"
    (ds,) = result["datasets"]
    df = pd.read_parquet(ds["parquet_path"])
    assert df.iloc[:, 0].tolist() == ["00123", "456"]
    assert df.iloc[:, 1].tolist() == [123, 789]
    assert df.iloc[:, 2].tolist() == [1.5, 2.5]
    assert df[SHEET_ROW_COL].tolist() == [2, 3]
