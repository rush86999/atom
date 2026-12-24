"""Maintenance-only enrollment CLI for the personal workspace operator.

Maintenance must have all application writers stopped.
"""

import argparse
import json
import os
import re
from pathlib import Path

import pyarrow
import pyarrow.compute

import core.vector_upsert as vector_upsert
from core.database import get_db_session
from core.deployment_audience import is_single_user, pilot_email
from core.doc_freshness_service import extraction_content_hash
from core.personal_scope import (
    BOOTSTRAP_ADMIN_EMAIL,
    PERSONAL_TENANT_ID,
    PERSONAL_WORKSPACE_ID,
    is_bootstrap_identity,
)
from core.models import User, Workspace, IngestedDocument, WorkflowExecution
from core.lancedb_handler import _resolve_local_db_path, get_lancedb_handler
from core.legacy_workspace_document_copy import copy_legacy_workspace_document

LEGACY_NAMESPACE = "default_shared"
DOCUMENT_TABLE = "documents"
TABLE_DIR = "documents.lance"
CHUNK_SIZE = 1200
CHUNK_OVERLAP = 180
MAX_SOURCE_FILES = 32
MAX_SOURCE_FILE_BYTES = 16 * 1024 * 1024
MAX_SOURCE_TOTAL_BYTES = 32 * 1024 * 1024
MAX_SOURCE_CHUNKS = 8192
MAX_TOTAL_CHUNKS = 16384
_CHUNK_COLUMNS = ["id", "text", "metadata", "user_id", "workspace_id"]


def _refuse(reason):
    print(f"refused: {reason}")
    return 1


def _table(namespace):
    base = os.getenv("LANCEDB_URI_BASE", "./data/atom_memory")
    directory = Path(_resolve_local_db_path(os.path.join(base, namespace))) / TABLE_DIR
    if not directory.exists():
        return None
    if not directory.is_dir():
        raise RuntimeError(f"{directory} is not a directory")
    try:
        table = get_lancedb_handler(namespace).get_table(DOCUMENT_TABLE)
    except Exception as exc:
        raise RuntimeError(f"failed to open {DOCUMENT_TABLE} in {namespace}") from exc
    if table is None:
        raise RuntimeError(f"{DOCUMENT_TABLE} is unavailable in {namespace}")
    return table


def _parse_metadata(row):
    raw_metadata = row.get("metadata")
    if isinstance(raw_metadata, (str, bytes, bytearray)):
        try:
            metadata = json.loads(raw_metadata)
        except Exception:
            return None
    elif isinstance(raw_metadata, dict):
        metadata = raw_metadata
    else:
        return None
    return metadata if isinstance(metadata, dict) else None


def _row_text(row):
    if "text" in row:
        return row["text"]
    if "content" in row:
        return row["content"]
    return None


def _tenant_metadata_ok(metadata):
    for key in ("tenant", "tenant_id"):
        if key in metadata and metadata[key] not in (None, PERSONAL_TENANT_ID):
            return False
    return True


def _row_owner_scope_ok(row, metadata, owner, doc_id, sql_hash):
    if row.get("user_id") != owner.id:
        return False
    if row.get("workspace_id") != PERSONAL_WORKSPACE_ID:
        return False
    if metadata.get("pg_document_id") != doc_id:
        return False
    if sql_hash is None or metadata.get("source_content_hash") != sql_hash:
        return False
    return _tenant_metadata_ok(metadata)


def _valid_canonical_single_row(row, owner, document):
    if not isinstance(row, dict):
        return False
    doc_id = document.id
    if "id" in row and row["id"] != doc_id:
        return False
    metadata = _parse_metadata(row)
    if metadata is None:
        return False
    sql_hash = getattr(document, "source_content_hash", None)
    if not _row_owner_scope_ok(row, metadata, owner, doc_id, sql_hash):
        return False
    text = _row_text(row)
    if text is None:
        return False
    try:
        if extraction_content_hash(text) != sql_hash:
            return False
    except Exception:
        return False
    return True


def _rows_from_result(result):
    if isinstance(result, list):
        return result
    to_pylist = getattr(result, "to_pylist", None)
    if to_pylist is None:
        return None
    try:
        rows = to_pylist()
    except Exception:
        return None
    return rows if isinstance(rows, list) else None


def _exact_vector_state(table, owner, document):
    doc_id = document.id
    try:
        result = (
            table.to_lance()
            .to_table(
                filter=pyarrow.compute.field("id") == doc_id,
                limit=2,
            )
        )
    except Exception:
        return "invalid"
    rows = _rows_from_result(result)
    if rows is None:
        return "invalid"
    if not rows:
        return "absent"
    if len(rows) != 1:
        return "invalid"
    if not _valid_canonical_single_row(rows[0], owner, document):
        return "invalid"
    return "valid"


def _canonical_current_vector(table, owner, document):
    return _exact_vector_state(table, owner, document) == "valid"


def _source_proofs(paths):
    if len(paths) > MAX_SOURCE_FILES:
        return None, "source text files exceed bound"
    proofs = []
    total_bytes = 0
    total_chunks = 0
    for raw_path in paths:
        try:
            with Path(raw_path).open("rb") as handle:
                data = handle.read(MAX_SOURCE_FILE_BYTES + 1)
        except (OSError, TypeError, ValueError):
            return None, "source text file unreadable"
        if len(data) > MAX_SOURCE_FILE_BYTES:
            return None, "source text file exceeds bound"
        total_bytes += len(data)
        if total_bytes > MAX_SOURCE_TOTAL_BYTES:
            return None, "source text evidence exceeds bound"
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return None, "source text is not valid UTF-8"
        try:
            digest = extraction_content_hash(text)
        except Exception:
            return None, "source text hash failed"
        if not isinstance(digest, str) or not digest:
            return None, "source text hash failed"
        try:
            chunks = vector_upsert._split_into_chunks(
                text, CHUNK_SIZE, CHUNK_OVERLAP
            )
        except Exception:
            return None, "source text chunking failed"
        if not chunks:
            return None, "source text has no chunks"
        if len(chunks) > MAX_SOURCE_CHUNKS:
            return None, "source text chunks exceed bound"
        total_chunks += len(chunks)
        if total_chunks > MAX_TOTAL_CHUNKS:
            return None, "source text chunks exceed bound"
        proofs.append({"path": str(raw_path), "text": text, "hash": digest})
    return proofs, None


def _match_source_proofs(proofs, pending):
    if not proofs:
        return {}, None
    by_hash = {}
    for document in pending:
        digest = getattr(document, "source_content_hash", None)
        if isinstance(digest, str) and digest:
            by_hash.setdefault(digest, []).append(document)
    matched = {}
    for proof in proofs:
        candidates = by_hash.get(proof["hash"], [])
        if not candidates:
            return None, "source text proof unmatched"
        if len(candidates) != 1:
            return None, "source text proof ambiguous"
        document = candidates[0]
        if document.id in matched:
            return None, "duplicate source text proof"
        matched[document.id] = proof
    return matched, None


def _prefix_upper_bound(prefix):
    chars = list(prefix)
    while chars:
        code = ord(chars[-1])
        if code < 0x10FFFF:
            chars[-1] = chr(code + 1)
            return "".join(chars)
        chars.pop()
    return None


def _family_filters(prefix):
    field = pyarrow.compute.field("id")
    filters = []
    starts_with = getattr(pyarrow.compute, "starts_with", None)
    if starts_with is not None:
        try:
            filters.append(starts_with(field, prefix))
        except Exception:
            pass
    match_regex = getattr(pyarrow.compute, "match_substring_regex", None)
    if match_regex is not None:
        try:
            filters.append(match_regex(field, "^" + re.escape(prefix)))
        except Exception:
            pass
    upper = _prefix_upper_bound(prefix)
    if upper is not None:
        try:
            filters.append((field >= prefix) & (field < upper))
        except Exception:
            pass
    try:
        filters.append((field >= prefix) & (field < prefix[:-1] + "d"))
    except Exception:
        pass
    return filters


def _query_family_rows(table, filter_expr, limit):
    lance = table.to_lance()
    try:
        result = lance.to_table(
            filter=filter_expr,
            columns=list(_CHUNK_COLUMNS),
            limit=limit,
        )
    except TypeError:
        result = lance.to_table(filter=filter_expr, limit=limit)
    return _rows_from_result(result)


def _scan_family_rows(table, prefix):
    filters = _family_filters(prefix)
    last_rows = None
    for filter_expr in filters:
        try:
            rows = _query_family_rows(
                table, filter_expr, MAX_SOURCE_CHUNKS + 1
            )
        except Exception:
            continue
        if rows is None:
            continue
        last_rows = rows
        if rows:
            return rows
    return last_rows


def _int_matches(value, expected):
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value == expected
    )


def _valid_chunk_row(row, owner, document, index, total, expected_text):
    if not isinstance(row, dict):
        return False
    doc_id = document.id
    if row.get("id") != f"{doc_id}::c{index}":
        return False
    metadata = _parse_metadata(row)
    if metadata is None:
        return False
    sql_hash = getattr(document, "source_content_hash", None)
    if not _row_owner_scope_ok(row, metadata, owner, doc_id, sql_hash):
        return False
    if metadata.get("parent_doc_id") != doc_id:
        return False
    if not _int_matches(metadata.get("chunk_index"), index):
        return False
    if not _int_matches(metadata.get("chunk_total"), total):
        return False
    text = _row_text(row)
    if not isinstance(text, str) or text != expected_text:
        return False
    return True


def _canonical_chunked_vector(table, owner, document, proof):
    doc_id = document.id
    sql_hash = getattr(document, "source_content_hash", None)
    if sql_hash is None or not isinstance(proof, dict):
        return False
    source_text = proof.get("text")
    if not isinstance(source_text, str) or proof.get("hash") != sql_hash:
        return False
    try:
        if extraction_content_hash(source_text) != sql_hash:
            return False
        expected_chunks = vector_upsert._split_into_chunks(
            source_text, CHUNK_SIZE, CHUNK_OVERLAP
        )
    except Exception:
        return False
    total = len(expected_chunks)
    if total <= 1 or total > MAX_SOURCE_CHUNKS:
        return False
    prefix = f"{doc_id}::c"
    rows = _scan_family_rows(table, prefix)
    if rows is None or len(rows) > MAX_SOURCE_CHUNKS:
        return False
    if len(rows) != total:
        return False
    id_to_index = {f"{prefix}{index}": index for index in range(total)}
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            return False
        row_id = row.get("id")
        if not isinstance(row_id, str):
            return False
        index = id_to_index.get(row_id)
        if index is None or index in seen:
            return False
        seen.add(index)
        if not _valid_chunk_row(
            row, owner, document, index, total, expected_chunks[index]
        ):
            return False
    return len(seen) == total


def main(argv=None):
    parser = argparse.ArgumentParser(description="Enroll the personal workspace operator.")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--source-text",
        action="append",
        default=[],
        metavar="PATH",
        help="Explicit local UTF-8 extraction file for chunked canonical evidence.",
    )
    args = parser.parse_args(argv)
    apply = bool(args.apply)
    source_paths = list(args.source_text or [])

    if not is_single_user():
        return _refuse("single-user pilot mode required")
    bootstrap = (BOOTSTRAP_ADMIN_EMAIL or "").strip()
    pilot = (pilot_email() or "").strip()
    if not bootstrap or pilot.lower() != bootstrap.lower():
        return _refuse("pilot bootstrap identity required")

    with get_db_session() as db:
        query = db.query(User).filter(User.email == bootstrap)
        if apply:
            query = query.with_for_update()
        try:
            owner = query.one_or_none()
        except Exception:
            return _refuse("bootstrap owner lookup failed")
        if owner is None:
            return _refuse("bootstrap owner unavailable")

        workspace = db.query(Workspace).filter(
            Workspace.id == PERSONAL_WORKSPACE_ID
        ).one_or_none()
        if workspace is None or workspace.tenant_id != PERSONAL_TENANT_ID:
            return _refuse("canonical workspace unavailable")

        pending = (
            db.query(IngestedDocument)
            .filter(
                IngestedDocument.workspace_id == PERSONAL_WORKSPACE_ID,
                IngestedDocument.tenant_id.is_(None),
            )
            .order_by(IngestedDocument.id)
            .limit(1001)
            .all()
        )
        if len(pending) > 1000:
            return _refuse("pending evidence exceeds bound")

        memberships = list(owner.workspaces or [])
        one_canonical = (
            len(memberships) == 1 and memberships[0].id == PERSONAL_WORKSPACE_ID
        )
        bound = (
            owner.tenant_id == PERSONAL_TENANT_ID
            and owner.workspace_id == PERSONAL_WORKSPACE_ID
        )

        if not bound and not is_bootstrap_identity(owner):
            return _refuse("bootstrap identity required")
        if len(memberships) > 1 or any(
            item.id != PERSONAL_WORKSPACE_ID for item in memberships
        ):
            return _refuse("unexpected workspace memberships")

        missing_workflow = (
            db.query(WorkflowExecution)
            .filter(
                WorkflowExecution.tenant_id.is_(None)
                | (WorkflowExecution.tenant_id == "")
            )
            .first()
        )
        if missing_workflow is not None:
            return _refuse("workflow tenant evidence incomplete")

        try:
            source = _table(LEGACY_NAMESPACE)
        except RuntimeError:
            return _refuse("legacy evidence missing or unreadable")
        if source is None:
            legacy_ids = []
        else:
            try:
                legacy_ids = (
                    source.to_lance()
                    .to_table(columns=["id"], limit=1001)
                    .column("id")
                    .to_pylist()
                )
            except Exception:
                return _refuse("legacy evidence unreadable")

        pending_ids = [document.id for document in pending]
        if len(legacy_ids) > 1000:
            return _refuse("legacy evidence exceeds bound")
        if len(set(legacy_ids)) != len(legacy_ids) or len(set(pending_ids)) != len(pending_ids):
            return _refuse("duplicate document evidence")
        legacy_id_set = set(legacy_ids)
        if not bound and not legacy_id_set.issubset(set(pending_ids)):
            return _refuse("document evidence mismatch")

        try:
            destination = _table(PERSONAL_WORKSPACE_ID)
        except RuntimeError:
            return _refuse("destination evidence missing or unreadable")
        if pending and destination is None:
            return _refuse("destination evidence missing or unreadable")

        pending_by_id = {document.id: document for document in pending}
        actual_legacy_ids = [
            document_id for document_id in pending_ids
            if document_id in legacy_id_set
        ]
        other_pending_ids = [
            document_id for document_id in pending_ids
            if document_id not in legacy_id_set
        ]
        proofs, proof_error = _source_proofs(source_paths)
        if proof_error:
            return _refuse(proof_error)
        proofs_by_document, proof_error = _match_source_proofs(proofs, pending)
        if proof_error:
            return _refuse(proof_error)
        for document_id in other_pending_ids:
            document = pending_by_id[document_id]
            state = _exact_vector_state(destination, owner, document)
            if state == "valid":
                continue
            if state != "absent":
                return _refuse("canonical document evidence mismatch")
            proof = proofs_by_document.get(document_id)
            if proof is None or not _canonical_chunked_vector(
                destination, owner, document, proof
            ):
                return _refuse("canonical document evidence mismatch")

        if bound and one_canonical and not actual_legacy_ids:
            print("no-op: enrollment already complete")
            return 0

        planned, would_copy, already_dry = [], 0, 0
        for document_id in actual_legacy_ids:
            try:
                result = copy_legacy_workspace_document(
                    db, owner, document_id, source, destination,
                    apply=False,
                )
            except Exception:
                return _refuse("copy planning failed")
            status = result.get("status") if isinstance(result, dict) else None
            if status == "would-copy":
                would_copy += 1
            elif status == "already-copied":
                already_dry += 1
            else:
                return _refuse("copy planning conflict")
            planned.append(document_id)

        if not apply:
            print(
                f"dry-run: pending={len(pending_ids)} "
                f"would_copy={would_copy} already_copied={already_dry}"
            )
            return 0

        copied, already_applied, conflict = 0, 0, False
        for document_id in planned:
            try:
                result = copy_legacy_workspace_document(
                    db, owner, document_id, source, destination,
                    apply=True,
                )
            except Exception:
                conflict = True
                break
            status = result.get("status") if isinstance(result, dict) else None
            if status == "copied":
                copied += 1
            elif status == "already-copied":
                already_applied += 1
            else:
                conflict = True
                break
        if conflict:
            return _refuse("copy conflict")

        for document_id in actual_legacy_ids:
            pending_by_id[document_id].tenant_id = PERSONAL_TENANT_ID
        owner.tenant_id = PERSONAL_TENANT_ID
        owner.workspace_id = PERSONAL_WORKSPACE_ID
        if not any(item.id == PERSONAL_WORKSPACE_ID for item in memberships):
            owner.workspaces.append(workspace)
        db.commit()
        print(
            f"applied: pending={len(pending_ids)} "
            f"copied={copied} already_copied={already_applied}"
        )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
