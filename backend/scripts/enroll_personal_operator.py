"""Maintenance-only enrollment CLI for the personal workspace operator.

Maintenance must have all application writers stopped.
"""

import argparse
import json
import os
from pathlib import Path

import pyarrow
import pyarrow.compute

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


def _canonical_current_vector(table, owner, document):
    doc_id = document.id
    try:
        rows = (
            table.to_lance()
            .to_table(
                filter=pyarrow.compute.field("id") == doc_id,
                limit=2,
            )
            .to_pylist()
        )
    except Exception:
        return False
    if not isinstance(rows, list) or len(rows) != 1:
        return False
    row = rows[0]
    if not isinstance(row, dict):
        return False
    if "id" in row and row["id"] != doc_id:
        return False
    if row.get("user_id") != owner.id:
        return False
    if row.get("workspace_id") != PERSONAL_WORKSPACE_ID:
        return False
    raw_metadata = row.get("metadata")
    if isinstance(raw_metadata, (str, bytes, bytearray)):
        try:
            metadata = json.loads(raw_metadata)
        except Exception:
            return False
    elif isinstance(raw_metadata, dict):
        metadata = raw_metadata
    else:
        return False
    if not isinstance(metadata, dict):
        return False
    if metadata.get("pg_document_id") != doc_id:
        return False
    sql_hash = getattr(document, "source_content_hash", None)
    if sql_hash is None or metadata.get("source_content_hash") != sql_hash:
        return False
    for key in ("tenant", "tenant_id"):
        if key in metadata and metadata[key] not in (None, PERSONAL_TENANT_ID):
            return False
    if "text" in row:
        text = row["text"]
    elif "content" in row:
        text = row["content"]
    else:
        return False
    try:
        if extraction_content_hash(text) != sql_hash:
            return False
    except Exception:
        return False
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description="Enroll the personal workspace operator.")
    parser.add_argument("--apply", action="store_true")
    apply = bool(parser.parse_args(argv).apply)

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
        for document_id in other_pending_ids:
            if not _canonical_current_vector(
                destination, owner, pending_by_id[document_id]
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
