"""Copy one proven legacy vector document into the Personal store (opt-in)."""
from __future__ import annotations

import json
from typing import Any, Optional

import pyarrow
import pyarrow.compute

from core.doc_freshness_service import extraction_content_hash
from core.legacy_document_scope import (
    legacy_document_authority, legacy_vector_owned,
    verify_legacy_document_authority)
from core.models import IngestedDocument
from core.personal_scope import PERSONAL_TENANT_ID, PERSONAL_WORKSPACE_ID

_REQUIRED = {"id", "user_id", "workspace_id", "text", "metadata",
             "created_at", "vector", "freshness_status"}

def _status(status: str, reason: Optional[str] = None) -> dict:
    return {"status": status, "reason": reason}

def _read_rows(table: Any, doc_id: str) -> list[dict]:
    return table.to_lance().to_table(
        filter=pyarrow.compute.field("id") == doc_id, limit=2).to_pylist()

def _metadata(raw: Any) -> Optional[dict]:
    if isinstance(raw, dict):
        return dict(raw)
    try:
        parsed = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else None
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None

def _rows_equal(expected: dict, actual: Any) -> bool:
    if not isinstance(actual, dict):
        return False
    def normalize(row: dict) -> dict:
        out = dict(row)
        if "metadata" in out:
            out["metadata"] = _metadata(out["metadata"])
        return out
    return normalize(expected) == normalize(actual)

def _expected_row(source: dict, metadata: dict, schema: dict[str, Any]) -> dict:
    row = {name: source.get(name) for name in schema}
    meta = {**metadata, "tenant_id": PERSONAL_TENANT_ID,
            "workspace_id": PERSONAL_WORKSPACE_ID}
    row["workspace_id"] = PERSONAL_WORKSPACE_ID
    row["metadata"] = json.dumps(meta)
    return row

def copy_legacy_workspace_document(
        db, owner, doc_id, source_table, destination_table, *, apply=False):
    """Copy one proven legacy vector document; writes only with apply=True."""
    if (db is None or owner is None or isinstance(owner, (dict, str))
            or source_table is None or destination_table is None
            or not isinstance(doc_id, str) or not doc_id.strip()):
        return _status("refused", "invalid-input")
    authority = legacy_document_authority(owner)
    if not verify_legacy_document_authority(db, authority):
        return _status("refused", "authority-unproven")
    workspace_id = str(authority.get("workspace_id") or "")
    tenant_id = authority.get("tenant_id")
    if workspace_id != PERSONAL_WORKSPACE_ID or tenant_id is not None:
        return _status("refused", "authority-scope")
    source_schema = {f.name: f.type for f in source_table.schema}
    destination_schema = {f.name: f.type for f in destination_table.schema}
    if (source_table.schema != destination_table.schema
            or not _REQUIRED <= set(source_schema)):
        return _status("conflict", "schema-incompatible")

    sql_rows = (db.query(IngestedDocument)
                .filter(IngestedDocument.id == doc_id).limit(2).all())
    if not sql_rows:
        return _status("refused", "sql-missing")
    if len(sql_rows) != 1:
        return _status("conflict", "sql-ambiguous")
    sql_row = sql_rows[0]
    if (str(getattr(sql_row, "id", "") or "") != doc_id
            or getattr(sql_row, "freshness_status", None) != "fresh"):
        return _status("refused", "sql-scope-or-freshness")
    source_rows = _read_rows(source_table, doc_id)
    if not source_rows:
        return _status("refused", "source-missing")
    if len(source_rows) != 1:
        return _status("conflict", "source-ambiguous")
    source_row = source_rows[0]
    source_metadata = _metadata(source_row.get("metadata"))
    if source_metadata is None:
        return _status("refused", "source-metadata-invalid")
    source_document = dict(source_row)
    source_document["metadata"] = source_metadata
    if not legacy_vector_owned(
            source_document, owner, sql_row, doc_id, workspace_id, tenant_id):
        return _status("refused", "source-not-owned")
    text = source_row.get("text")
    if not isinstance(text, str):
        return _status("refused", "source-text-invalid")
    actual_hash = extraction_content_hash(text)
    actual_hash = str(actual_hash).strip() if actual_hash is not None else ""
    expected_hash = str(getattr(sql_row, "source_content_hash", "") or "").strip()
    if not actual_hash or not expected_hash or actual_hash != expected_hash:
        return _status("refused", "source-hash-mismatch")
    vector = source_row.get("vector")
    if not isinstance(vector, list) or not vector:
        return _status("refused", "source-vector-missing")
    expected = _expected_row(source_row, source_metadata, destination_schema)
    destination_rows = _read_rows(destination_table, doc_id)
    if len(destination_rows) > 1:
        return _status("conflict", "destination-ambiguous")
    if destination_rows:
        if _rows_equal(expected, destination_rows[0]):
            return _status("already-copied")
        return _status("conflict", "destination-differs")
    if not apply:
        return _status("would-copy")

    destination_table.merge_insert("id").when_not_matched_insert_all().execute(
        pyarrow.Table.from_pylist([expected], schema=destination_table.schema))
    written_rows = _read_rows(destination_table, doc_id)
    if len(written_rows) > 1:
        return _status("conflict", "postwrite-ambiguous")
    if len(written_rows) != 1 or not _rows_equal(expected, written_rows[0]):
        return _status("conflict", "postwrite-mismatch")
    return _status("copied")
