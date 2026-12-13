"""
Document Routes - API endpoints for document ingestion and search
"""

from core.local_paths import resolve_local_path
import asyncio
from datetime import datetime, timezone
import hashlib
import logging
import os
from pathlib import Path
import re
import unicodedata
from urllib.parse import quote
from typing import Any, Dict, List, Optional
import uuid
import json
from fastapi import Depends, File, HTTPException, Request, Response, UploadFile, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core.api_governance import ActionComplexity, require_governance
from core.base_routes import BaseAPIRouter
from core.database import get_db
from core.document_delete_service import delete_document_verified
from core.models import User
from core.security_dependencies import get_current_user
from core.lancedb_handler import DocumentListingUnavailable, get_lancedb_handler
from core.auto_document_ingestion import DocumentParser
from core.legacy_document_scope import (
    LEGACY_SHARED_WORKSPACE_ID as _LEGACY_SHARED_WORKSPACE_ID,
    document_row_scope_matches as _document_row_scope_matches,
    legacy_scope_applies as _legacy_scope_applies,
    legacy_shared_handler as _legacy_shared_handler,
    legacy_vector_owned as _legacy_vector_owned,
)

logger = logging.getLogger(__name__)

router = BaseAPIRouter(prefix="/api/documents", tags=["Documents"])


def _resolve_ws_id(current_user: Optional[User]) -> Optional[str]:
    """FK-first workspace resolution (J3 isolation contract).

    The workspaces RELATIONSHIP is empty for product-registered users whose
    user_workspaces row predates the register-flow fix; the users.workspace_id
    FK is the authoritative binding. Relationship-only resolution landed
    Documents-UI uploads in the SHARED default_shared store while
    /api/documents/search read the user's own store — the document was
    uploaded yet invisible (Phase E, 2026-10-17).

    Only the server-owned bootstrap account (``admin@example.com``, created by
    ``admin_bootstrap`` with NULL workspace/tenant) may fall back to the
    documented Personal ``default`` workspace. Any other account without a
    binding, and any failed binding lookup, fails closed here — returning
    ``None`` would hand the legacy *shared* ``default_shared`` store to an
    authenticated principal. ``None`` is reserved for an absent user,
    preserving the existing ``_resolve_ws_id(None) is None`` contract.
    """
    from core.personal_scope import (
        DocumentScopeResolutionError,
        DocumentScopeUnavailable,
        resolve_document_workspace_id,
    )

    try:
        return resolve_document_workspace_id(current_user)
    except DocumentScopeUnavailable as scope_err:
        logger.warning(
            "Document workspace refused: no eligible scope; error_class=%s",
            type(scope_err).__name__)
        raise router.error_response(
            error_code="DOCUMENT_SCOPE_UNAVAILABLE",
            message=(
                "This account has no document workspace binding, so document "
                "access was refused."),
            status_code=403,
        ) from scope_err
    except DocumentScopeResolutionError as scope_err:
        logger.warning(
            "Document workspace refused: resolution failed; error_class=%s",
            type(scope_err).__name__)
        raise router.error_response(
            error_code="DOCUMENT_SCOPE_RESOLUTION_FAILED",
            message=(
                "The document workspace binding could not be resolved, so "
                "document access was refused."),
            status_code=503,
        ) from scope_err

# Global handler removed to support dynamic workspace isolation
# lancedb_handler = get_lancedb_handler("default") -> moved to endpoints

# Pydantic Models
class DocumentIngestRequest(BaseModel):
    content: Optional[str] = Field(None, description="Document content as text")
    type: str = Field("text", description="Document type: text, pdf, url")
    metadata: Optional[Dict[str, Any]] = Field(None, description="Additional metadata")
    title: Optional[str] = Field(None, description="Document title")

class DocumentResponse(BaseModel):
    id: str
    title: Optional[str]
    type: str
    metadata: Dict[str, Any]
    ingested_at: str
    chunk_count: int

class SearchResult(BaseModel):
    id: str
    title: Optional[str]
    content_preview: str
    score: float
    metadata: Dict[str, Any]

class SearchResponse(BaseModel):
    query: str
    results: List[SearchResult]
    total_count: int
    timestamp: str


async def _stored_chunk_count(lancedb_handler, doc_id: str, fallback_text: str) -> int:
    """Chunk count from the STORED text (post-redaction), not the raw input.

    The handler stores one row per document; the count reflects ~500-char
    retrieval chunks of what actually landed in LanceDB."""
    text = fallback_text
    try:
        stored = await asyncio.to_thread(
            lancedb_handler.get_document_by_id, "documents", doc_id
        )
        if stored and stored.get("text"):
            text = stored["text"]
    except Exception:
        pass
    return max(1, -(-len(text) // 500))


# Caller-supplied ingest metadata must never override the server-owned scope,
# the content identity or the PG binding of an extraction row.
_CLIENT_IDENTITY_METADATA_KEYS = frozenset({
    "doc_id", "pg_document_id", "source_content_hash",
    "workspace_id", "tenant_id",
})


def _content_doc_key(text: str, workspace_id: Optional[str] = None,
                     tenant_id: Optional[str] = None) -> str:
    """Deterministic CONTENT identity bound to the trusted document scope.

    The identity is ``sha256(canonical(workspace, tenant, content))``. JSON
    object serialization is unambiguous (no lossy separators/case folding),
    and preserves the raw distinction between ``None`` and the literal
    ``"default"`` namespace. Scope comes only from the authenticated server
    object, never from request metadata.

    Same content in the same scope → same id → idempotent re-upload; the same
    content in a different workspace/tenant → a different id, so one
    workspace's upload can never alias or overwrite another's SQL row.
    """
    canonical = json.dumps(
        {
            "content": text,
            "tenant_id": tenant_id,
            "workspace_id": workspace_id,
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return "doc_" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def _legacy_content_doc_key(text: str) -> str:
    """The pre-scope, content-only id used by historical uploads.

    Kept only to detect an existing legacy row. It is never the identity for
    a new write unless an authoritative SQL owner proves the current scope.
    """
    return "doc_" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def _resolve_upload_doc_id(db, text: str, workspace_id: Optional[str],
                           tenant_id: Optional[str]) -> str:
    """Choose the scoped id, reusing a legacy id only when its owner matches.

    An old content-only id has no scope in its digest. It is reusable only
    when the authoritative SQL row proves the current workspace/tenant and an
    owned vector/history can therefore be addressed without fabricating
    scope. A foreign legacy row is left untouched and a fresh scoped id is
    used; an existing scoped row owned by somebody else is a fail-closed
    conflict rather than an invitation to overwrite its metadata.
    """
    from core.models import IngestedDocument

    scoped_id = _content_doc_key(
        text, workspace_id=workspace_id, tenant_id=tenant_id)
    scoped_row = (
        db.query(IngestedDocument)
        .filter(IngestedDocument.id == scoped_id)
        .first()
    )
    if scoped_row is not None:
        if _document_row_scope_matches(scoped_row, workspace_id, tenant_id):
            # The current scoped identity already exists and is ours: stay on
            # it even if an older content-only row also exists.
            return scoped_id
        raise router.error_response(
            error_code="DOCUMENT_IDENTITY_CONFLICT",
            message=(
                "This document identity is already owned by a different "
                "workspace or tenant, so it was not adopted or overwritten."),
            status_code=409,
        )

    legacy_id = _legacy_content_doc_key(text)
    if legacy_id != scoped_id:
        legacy_row = (
            db.query(IngestedDocument)
            .filter(IngestedDocument.id == legacy_id)
            .first()
        )
        if _document_row_scope_matches(legacy_row, workspace_id, tenant_id):
            return legacy_id
    return scoped_id


# ---------------------------------------------------------------------------
# Legacy shared-store compatibility (pre-bootstrap-scope uploads)
# ---------------------------------------------------------------------------
#
# Before the Personal-workspace resolver was wired into these routes, an
# authenticated account with NULL workspace scope handed ``None`` to
# ``get_lancedb_handler`` and its upload was written to the legacy *shared*
# ``default_shared`` store. The SQL mirror was already stamped ``"default"``.
# After the scope repair the resolved store is ``"default"``, so those rows
# must remain reachable through a narrowly guarded compatibility path:
#
#   * only the KNOWN legacy namespace is consulted (never an arbitrary store);
#   * only an exact record id is addressed (no shared-store scan for search);
#   * the durable SQL row must prove the resolved workspace + raw tenant and
#     be explicitly ``fresh``;
#   * the vector row must be stamped to this exact user and legacy namespace,
#     carry the same pg/join key and the same source revision.
#
# A digest or id is identity, never permission: a foreign or unprovable row is
# left untouched and fails closed. This does not relocate or widen any store.
#
# The reusable proof (namespace, principal, SQL scope/raw tenant, freshness,
# join key and revision) lives in ``core.legacy_document_scope`` so the direct
# routes and the hybrid ``documents.search`` lane share ONE definition.


def _legacy_owned_document(db: Session, current_user: User,
                           workspace_id: Optional[str],
                           tenant_id: Optional[str],
                           doc_id: str):
    """Resolve one already-written shared-store record for its exact owner.

    Returns ``(handler, document)`` or ``None``. Every failure path is a
    refusal, not a fallback to another store.
    """
    if current_user is None or not _legacy_scope_applies(workspace_id):
        return None
    try:
        from core.models import IngestedDocument

        row = (
            db.query(IngestedDocument)
            .filter(IngestedDocument.id == str(doc_id))
            .first()
        )
    except Exception as legacy_err:  # noqa: BLE001 — unreadable is not proof
        logger.warning(
            "Legacy document ownership lookup unavailable; refusing; "
            "error_class=%s",
            type(legacy_err).__name__)
        return None
    if not _document_row_scope_matches(row, workspace_id, tenant_id):
        return None
    if str(getattr(row, "freshness_status", "") or "").lower() != "fresh":
        return None

    handler = _legacy_shared_handler(workspace_id)
    if handler is None:
        return None
    document = handler.get_document_by_id("documents", str(doc_id))
    if not document:
        return None
    if not _legacy_vector_owned(
            document, current_user, row, doc_id, workspace_id, tenant_id):
        return None
    return handler, document


_LEGACY_HEAD_BATCH = 50
_LEGACY_SQL_BATCH = 100
_NATIVE_PAGE_CHUNK = 100


def _legacy_listing_applies(current_user: User,
                            workspace_id: Optional[str]) -> bool:
    """Cheap probe: is there a legacy lane to merge into this listing?"""
    if current_user is None or not _legacy_scope_applies(workspace_id):
        return False
    return _legacy_shared_handler(workspace_id) is not None


def _iter_legacy_owned_documents(db: Session, current_user: User,
                                 workspace_id: Optional[str],
                                 tenant_id: Optional[str],
                                 native_handler):
    """Walk this owner's verified legacy heads in bounded batches.

    The legacy namespace is consulted only for the known pre-repair store, and
    the store-side scan is filtered to this exact ``user_id`` + namespace
    BEFORE materialization. Heads arrive in ``created_at DESC, id DESC`` order
    and are re-proved against the durable SQL owner, raw tenant, source
    revision and freshness in batches of SQL ids. A head whose id already
    exists in the resolved canonical store is skipped: the canonical copy
    wins regardless of which page it falls on.

    Yields small list-shaped dicts without document bodies. An unreadable
    store/DB (including an unreadable duplicate lookup) raises
    :class:`DocumentListingUnavailable` (503) instead of silently pretending
    the account never had legacy rows; a missing store/table is an honest
    empty result.
    """
    if not _legacy_listing_applies(current_user, workspace_id):
        return
    handler = _legacy_shared_handler(workspace_id)
    if handler is None:
        return
    lister = getattr(handler, "list_document_heads_for_owner", None)
    if lister is None:
        return

    from core.models import IngestedDocument

    seen: set[str] = set()
    offset = 0
    while True:
        try:
            page = lister(
                "documents",
                user_id=str(current_user.id),
                workspace_id=_LEGACY_SHARED_WORKSPACE_ID,
                limit=_LEGACY_HEAD_BATCH,
                offset=offset,
                include_text=False,
            )
        except Exception as legacy_err:  # noqa: BLE001 — unreadable ≠ absence
            raise DocumentListingUnavailable(
                "legacy document store could not be read") from legacy_err
        heads = list(page.get("documents") or [])
        if not heads:
            return
        for start in range(0, len(heads), _LEGACY_SQL_BATCH):
            chunk = heads[start:start + _LEGACY_SQL_BATCH]
            ids = [str(head.get("id") or "") for head in chunk]
            try:
                rows = (
                    db.query(IngestedDocument)
                    .filter(IngestedDocument.id.in_(ids))
                    .all()
                )
            except Exception as legacy_err:  # noqa: BLE001
                raise DocumentListingUnavailable(
                    "legacy document ownership could not be verified"
                ) from legacy_err
            by_id = {str(item.id): item for item in rows}
            proven: List[Dict[str, Any]] = []
            for head in chunk:
                doc_id = str(head.get("id") or "")
                if not doc_id or doc_id in seen:
                    continue
                row = by_id.get(doc_id)
                if row is None:
                    continue
                if not _document_row_scope_matches(
                        row, workspace_id, tenant_id):
                    continue
                freshness = str(
                    getattr(row, "freshness_status", "") or "").strip().lower()
                if freshness != "fresh":
                    continue
                if not _legacy_vector_owned(
                        head, current_user, row, doc_id, workspace_id,
                        tenant_id):
                    continue
                proven.append({
                    "id": doc_id,
                    "title": (head.get("metadata") or {}).get("title")
                    or (head.get("metadata") or {}).get("file_name")
                    or "Untitled",
                    "text_preview": "",
                    "metadata": head.get("metadata") or {},
                    "created_at": head.get("created_at", ""),
                })
            if not proven:
                continue
            canonical = set()
            if native_handler is not None:
                existing = getattr(
                    native_handler, "existing_document_ids", None)
                if callable(existing):
                    canonical = existing(
                        "documents", [item["id"] for item in proven])
            for item in proven:
                if item["id"] in canonical:
                    continue
                seen.add(item["id"])
                yield item

        offset += len(heads)
        total = int(page.get("total") or 0)
        if len(heads) < _LEGACY_HEAD_BATCH or (total and offset >= total):
            return


def _merge_legacy_documents(
    native_handler, legacy_heads, *, limit: int, offset: int,
) -> Dict[str, Any]:
    """Merge the canonical page stream with verified legacy extras.

    Both streams are already ``created_at DESC, id DESC``. The merge walks the
    canonical store in bounded native pages (never ``offset + limit`` rows at
    once) and the legacy stream in bounded batches, stopping as soon as the
    requested global window is complete. Legacy ids already present in the
    canonical store were removed by :func:`_iter_legacy_owned_documents`, so
    ``total`` is the exact distinct authorized count: native count plus the
    deduped legacy extras.
    """
    window: List[Dict[str, Any]] = []
    merged_index = 0
    native_cursor = 0
    native_buffer: List[Dict[str, Any]] = []
    native_total = 0
    native_exhausted = native_handler is None
    legacy_consumed = 0
    pending = next(legacy_heads, None)
    # Provenance for the rows actually served: only the legacy ids in ``window``
    # (not every id that was scanned for ordering/counting).
    legacy_page_ids: set = set()

    def _key(item: Dict[str, Any]):
        return (
            str(item.get("created_at") or ""),
            str(item.get("id") or ""),
        )

    # ``offset`` is applied by ``merged_index`` below, so the loop stops once
    # the requested page itself is full — never at ``offset + limit`` rows.
    while len(window) < limit:
        if not native_exhausted and not native_buffer:
            native_page = native_handler.list_documents_page(
                "documents", limit=_NATIVE_PAGE_CHUNK, offset=native_cursor)
            native_buffer = list(native_page.get("documents") or [])
            native_total = int(native_page.get("total") or 0)
            native_cursor += len(native_buffer)
            if not native_buffer or native_cursor >= native_total:
                native_exhausted = True
        if pending is None and native_exhausted and not native_buffer:
            break
        # Exhaustion means no *further* native pages, not an empty buffer: a
        # buffered head is still the next canonical row and must win on key.
        take_legacy = pending is not None and (
            not native_buffer
            or _key(pending) > _key(native_buffer[0])
        )
        if take_legacy:
            item = pending
            legacy_consumed += 1
            pending = next(legacy_heads, None)
        else:
            item = native_buffer.pop(0)
        if merged_index >= offset:
            window.append(item)
            if take_legacy:
                legacy_page_ids.add(str(item.get("id") or ""))
        merged_index += 1

    if pending is not None:
        legacy_consumed += 1
    for _ in legacy_heads:
        legacy_consumed += 1

    total = native_total + legacy_consumed
    has_more = bool(window) and (offset + len(window)) < total
    return {
        "documents": window,
        "total": total,
        "count": len(window),
        "has_more": has_more,
        "next_offset": (offset + len(window)) if has_more else None,
        "previous_offset": max(0, offset - limit) if offset > 0 else None,
        "stale_page": not window and offset < total,
        "ordering": "created_at_desc,id_desc",
        "legacy_count": legacy_consumed,
        # Internal only (popped by the route); the HTTP response shape is
        # unchanged.
        "legacy_page_ids": legacy_page_ids,
    }


def _fill_legacy_previews(handler, page: Dict[str, Any],
                          legacy_ids: set[str]) -> None:
    """Read bodies only for the few legacy rows actually being served."""
    if handler is None or not legacy_ids:
        return
    for item in page["documents"]:
        if item.get("id") not in legacy_ids:
            continue
        try:
            document = handler.get_document_by_id(
                "documents", str(item.get("id")))
        except Exception as legacy_err:  # noqa: BLE001 — unreadable ≠ absence
            raise DocumentListingUnavailable(
                "legacy document body could not be read") from legacy_err
        if document:
            item["text_preview"] = (document.get("text") or "")[:200]



async def _upsert_document(
    lancedb_handler,
    *,
    text: str,
    doc_key: str,
    source: str,
    metadata: Dict[str, Any],
    user_id: str,
    workspace_id: Optional[str] = None,
    extra_columns: Optional[Dict[str, Any]] = None,
    allow_unembedded: bool = False,
) -> str:
    """Content-aware upsert on a stable doc key.

    Returns "skipped_unchanged" when the stored copy has the same content
    hash; otherwise replaces (delete prior versions, then write) and
    returns "written"."""
    from core.vector_upsert import upsert_document

    result = await upsert_document(
        lancedb_handler,
        table_name="documents",
        text=text,
        doc_id=doc_key,
        source=source,
        metadata=metadata,
        user_id=user_id,
        workspace_id=workspace_id,
        extra_columns=extra_columns,
        allow_unembedded=allow_unembedded,
    )
    if result == "write_failed":
        raise RuntimeError("LanceDB add_document returned False")
    if result == "written":
        # A warmed knowledge-VFS projection (short TTL) must not hide the
        # just-written document from the next grep/cat in the same turn.
        try:
            from integrations.vfs.knowledge_vfs import (
                invalidate_knowledge_vfs_rows_cache,
            )

            invalidate_knowledge_vfs_rows_cache()
        except Exception:  # noqa: BLE001 — upload must not fail on cache
            pass
    return result


# Stored-document export (NEXT03). This is an export of the text already
# stored in the document index, not a download of original binary bytes.
MAX_DOCUMENT_EXPORT_BYTES = 2 * 1024 * 1024
DOCUMENT_EXPORT_FORMATS = ("text", "markdown", "json")
_FORBIDDEN_EXPORT_PARAMS = (
    "path", "url", "file_path", "locator", "download", "kind",
    "content_kind", "original",
)
_CONTENT_DISPOSITION_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_header_value(value: Any, max_length: int = 240) -> str:
    """Strip header-breaking/control characters from a server-owned value."""
    text = str(value or "").replace("\r", "").replace("\n", "")
    text = "".join(ch for ch in text if 0x20 <= ord(ch) < 0x7F)
    return text[:max_length]


def _safe_display_name(value: Any, doc_id: str) -> str:
    """A display-only name with no path, CR/LF or control material."""
    text = str(value or "").replace("\r", "").replace("\n", "")
    text = text.replace("\\", "/").rsplit("/", 1)[-1]
    text = "".join(ch for ch in text if ord(ch) >= 0x20).strip()
    return (text or f"document-{doc_id[:12]}")[:200]


def _safe_export_disposition(stored_name: str, extension: str,
                             doc_id: str) -> str:
    """RFC 6266/5987 attachment header with an ASCII fallback.

    The stored title/filename is used for display only; document identity is
    always the canonical doc id. CR/LF and path separators never reach the
    header. Unicode names use filename* exactly as Starlette's FileResponse
    does, with a sanitized ASCII filename fallback.
    """
    raw = str(stored_name or "").replace("\r", "").replace("\n", "")
    raw = raw.replace("\\", "/").rsplit("/", 1)[-1]
    raw = "".join(ch for ch in raw if ord(ch) >= 0x20).strip()
    stem = raw
    for suffix in (".txt", ".md", ".json"):
        if stem.lower().endswith(suffix):
            stem = stem[:-len(suffix)]
            break
    stem = stem.strip(" ._-") or f"document-{doc_id[:12]}"
    stem = stem[:100]
    full = f"{stem}.{extension}"
    ascii_stem = unicodedata.normalize("NFKD", stem).encode(
        "ascii", "ignore").decode("ascii")
    ascii_stem = _CONTENT_DISPOSITION_SAFE.sub("_", ascii_stem).strip("._-")
    ascii_stem = ascii_stem or f"document-{doc_id[:12]}"
    ascii_full = f"{ascii_stem}.{extension}"
    encoded = quote(full, safe="")
    if encoded != full:
        return (
            f'attachment; filename="{ascii_full}"; '
            f"filename*=utf-8''{encoded}"
        )
    return f'attachment; filename="{ascii_full}"'


def _export_not_found(doc_id: str) -> HTTPException:
    # Unknown, foreign, and removed all look the same to avoid an existence
    # oracle across workspaces.
    return router.not_found_error("Document", doc_id)


def _export_identity_failure(code: str, message: str) -> HTTPException:
    return router.error_response(
        error_code=code, message=message, status_code=409)


def _document_export_provenance(
    db: Session, workspace_id: Optional[str], tenant_id: Optional[str],
    doc_id: str, document: Dict[str, Any],
) -> Dict[str, Any]:
    """Validate the indexed/SQL identity before any export body is produced.

    Current automated/versioned evidence must match the authoritative SQL
    revision through the existing strict matcher. Indexed/SQL document,
    workspace and tenant identity must agree wherever both sides are present.
    A missing/contradictory revision or scope on a known binding refuses, and
    only an explicit ``fresh`` SQL row is authoritative. Only producer-marked
    manual/legacy vector rows with no SQL/index binding may be exported as an
    explicitly snapshot-only, unknown-source-version document.
    """
    from core.doc_freshness_service import (
        ExtractionIdentityError,
        current_extraction_revision,
        extraction_identity,
    )
    from core.models import IngestedDocument

    metadata = document.get("metadata") if isinstance(
        document.get("metadata"), dict) else {}
    indexed_doc_id = str(metadata.get("pg_document_id") or "").strip()
    if indexed_doc_id and indexed_doc_id != str(doc_id):
        raise _export_identity_failure(
            "DOCUMENT_IDENTITY_MISMATCH",
            "The indexed extraction belongs to a different document.",
        )
    indexed_row_id = str(document.get("id") or "").strip()
    if indexed_row_id and indexed_row_id != str(doc_id):
        raise _export_identity_failure(
            "DOCUMENT_IDENTITY_MISMATCH",
            "The indexed extraction row identity does not match the requested "
            "document.",
        )

    # Scope is part of identity wherever it is present. An indexed metadata
    # workspace/tenant that disagrees with the request scope or its SQL row is
    # a contradictory extraction, never an authoritative export source. The
    # existing Personal-Edition null/default policy is preserved by comparing
    # only values that are actually present on both sides.
    indexed_workspace = str(metadata.get("workspace_id") or "").strip()
    if indexed_workspace and workspace_id and (
            indexed_workspace != str(workspace_id)):
        raise _export_not_found(str(doc_id))

    indexed_version = str(
        metadata.get("source_content_hash") or "").strip()
    indexed_tenant = str(metadata.get("tenant_id") or "").strip()
    row = db.query(IngestedDocument).filter(
        IngestedDocument.id == str(doc_id)).first()
    if row is not None and workspace_id and str(
            row.workspace_id or "") != str(workspace_id):
        raise _export_not_found(str(doc_id))
    if row is not None and indexed_workspace and str(
            row.workspace_id or "") and (
            indexed_workspace != str(row.workspace_id)):
        raise _export_identity_failure(
            "DOCUMENT_SCOPE_MISMATCH",
            "The indexed extraction workspace does not match its authoritative "
            "document record.",
        )
    if row is not None and tenant_id and str(
            row.tenant_id or "") and str(row.tenant_id) != str(tenant_id):
        raise _export_identity_failure(
            "DOCUMENT_SCOPE_MISMATCH",
            "The authoritative document record belongs to a different tenant.",
        )
    if indexed_tenant and tenant_id and indexed_tenant != str(tenant_id):
        # A legacy SQL NULL does not erase explicit indexed/request scope.
        # Check each known authority independently rather than selecting the
        # SQL row as the only comparison and skipping its absent value.
        raise _export_identity_failure(
            "DOCUMENT_SCOPE_MISMATCH",
            "The indexed extraction tenant does not match the authenticated "
            "scope.",
        )
    if indexed_tenant:
        # When a SQL row exists, its tenant is another independent comparison.
        # A NULL/legacy tenant supplies no additional evidence; the indexed
        # tenant must still have matched authenticated Personal-Edition scope.
        reference_tenant = (
            str(row.tenant_id or "") if row is not None
            else str(tenant_id or ""))
        if reference_tenant and indexed_tenant != reference_tenant:
            raise _export_identity_failure(
                "DOCUMENT_SCOPE_MISMATCH",
                "The indexed extraction tenant does not match the authoritative "
                "scope.",
            )

    row_version = str(
        getattr(row, "source_content_hash", "") or "").strip() if row else ""
    freshness = str(
        getattr(row, "freshness_status", "") or "").strip().lower() if row else ""
    if freshness == "removed":
        raise _export_not_found(str(doc_id))
    # Only an explicit ``fresh`` SQL row can carry authoritative provenance.
    # Empty/NULL/unknown/revoked and every other non-fresh status fail closed
    # here; checking only NON_FRESH_STATUSES let unknown values through.
    if row is not None and freshness != "fresh":
        raise router.error_response(
            error_code="DOCUMENT_NOT_CURRENT",
            message=(
                "The authoritative document is not current; refresh or "
                "re-ingest it before exporting."),
            details={"freshness_status": freshness or None},
            status_code=409,
        )

    stored_source = str(document.get("source") or "")
    manual_source = (
        stored_source.startswith("upload:")
        or stored_source.startswith("api:")
    )
    pg_manual = bool(row is not None and (
        str(getattr(row, "integration_id", "") or "").lower()
        == "manual_upload"
        or str(getattr(row, "external_id", "") or "").startswith("upload_")
    ))
    known_binding = bool(indexed_doc_id or indexed_version or row is not None)

    if indexed_version and row_version:
        try:
            source_version = current_extraction_revision(
                indexed_version, row_version)
        except ExtractionIdentityError:
            raise _export_identity_failure(
                "DOCUMENT_REVISION_INVALID",
                "The stored document revision is missing, stale, or does not "
                "match its authoritative record. Re-index or re-upload it "
                "before exporting.",
            ) from None
        kind = extraction_identity(source_version)["kind"]
        return {
            "provenance_status": "authoritative",
            "source_version": source_version,
            "source_version_kind": kind,
            "source_version_status": "matched",
            "freshness_status": freshness or None,
            "source_label": (
                str(getattr(row, "integration_id", "") or "")
                if row is not None else "unknown"),
        }

    if indexed_version or row_version:
        # A known binding with only one side is not legacy: it is an
        # incomplete/contradictory identity and must fail closed.
        raise _export_identity_failure(
            "DOCUMENT_IDENTITY_UNVERIFIABLE",
            "This document has a known index or SQL binding but no matching "
            "source revision on both sides. Re-index or re-upload it before "
            "exporting.",
        )

    if known_binding and not (manual_source and pg_manual):
        raise _export_identity_failure(
            "DOCUMENT_IDENTITY_UNVERIFIABLE",
            "This document's source revision cannot be verified. Re-index or "
            "re-upload it before exporting.",
        )
    if not known_binding and not manual_source:
        raise _export_identity_failure(
            "DOCUMENT_IDENTITY_UNVERIFIABLE",
            "This document's source revision cannot be verified. Re-index or "
            "re-upload it before exporting.",
        )
    if indexed_doc_id:
        # A join-key-bearing row is a known indexed binding, never a manual
        # legacy snapshot.
        raise _export_identity_failure(
            "DOCUMENT_IDENTITY_UNVERIFIABLE",
            "This document's source revision cannot be verified. Re-index or "
            "re-upload it before exporting.",
        )

    return {
        "provenance_status": "snapshot_only",
        "source_version": None,
        "source_version_kind": "missing",
        "source_version_status": "unknown",
        "freshness_status": None,
        "source_label": (
            str(getattr(row, "integration_id", "") or "manual_upload")
            if row is not None else "manual_upload"),
    }


@router.post("/ingest", response_model=DocumentResponse)
async def ingest_document(
    request: DocumentIngestRequest,
    current_user: User = Depends(get_current_user)
):
    """Ingest a document for RAG/search"""
    try:

        # Dynamic workspace resolution
        ws_id = _resolve_ws_id(current_user)
        # Raw authenticated tenant; never trust body metadata for scope.
        tenant_id = getattr(current_user, "tenant_id", None)
             
        lancedb_handler = get_lancedb_handler(ws_id)

        if not lancedb_handler:
             raise router.internal_error("Search database not available")

        # Scoped content identity: no external record id exists for API-pasted
        # text, so the content fingerprint bound to the server-owned scope IS
        # the document identity (same content in the same scope → same row;
        # different scope or content → different row).
        content = request.content or ""
        doc_type = request.type
        title = request.title or "Untitled document"

        # Same no-fabricated-content contract as the upload producer: absent
        # or whitespace-only pasted text is not source evidence, so refuse
        # before the vector write instead of storing "(Empty document)" as
        # though it were the user's document. Legitimate short text is kept
        # verbatim (no trimming, no placeholder heuristics).
        if not content.strip():
            raise router.error_response(
                error_code="DOCUMENT_CONTENT_EMPTY",
                message=(
                    "No document content was supplied, so nothing was added "
                    "to the document store."),
                details={"file_type": doc_type},
                status_code=422,
            )
        doc_id = _content_doc_key(
            content, workspace_id=ws_id, tenant_id=tenant_id)

        # A text ingest has no authoritative SQL row, so it must stay
        # snapshot-only. Drop caller-supplied identity/scope/PG-binding keys
        # before stamping server-owned metadata; body metadata is data, never
        # namespace or authority.
        metadata = {
            key: value
            for key, value in (request.metadata or {}).items()
            if key not in _CLIENT_IDENTITY_METADATA_KEYS
        }
        metadata.update({
            "title": title,
            "file_type": doc_type,
            "ingested_at": datetime.now().isoformat(),
            "source": "api_ingest",
            "doc_id": doc_id # Store explicit doc_id in metadata for retrieval
        })

        # to_thread: add_document embeds synchronously; called directly on the
        # loop thread, embed_text's same-thread guard makes every write fail.
        upsert_status = await _upsert_document(
            lancedb_handler,
            text=content,
            doc_key=doc_id,
            source=f"api:{doc_id}",
            metadata=metadata,
            user_id=str(current_user.id) if current_user else "default_user",
            workspace_id=ws_id,
            extra_columns={"freshness_status": "fresh"},
        )
        if upsert_status == "skipped_revoked":
            raise router.error_response(
                error_code="DOCUMENT_REVOKED",
                message=(
                    "This document was deleted. Upload changed content or use "
                    "a new document instead of replaying the removed version."),
                status_code=409,
            )

        return DocumentResponse(
            id=doc_id,
            title=title,
            type=doc_type,
            metadata=metadata,
            ingested_at=metadata["ingested_at"],
            chunk_count=await _stored_chunk_count(lancedb_handler, doc_id, content)
        )
    except Exception as e:
        # Preserve the typed bounded refusal above; the broad catch previously
        # turned any HTTPException into a generic 500.
        from fastapi import HTTPException as _FastAPIHTTPException
        if isinstance(e, _FastAPIHTTPException):
            raise
        logger.error(f"Document ingestion failed: {e}")
        raise router.internal_error(message="Internal error")

async def _retry_unembedded_text_upload(handler, doc_id, content_hash, workspace_id, tenant_id):
    """Index an existing authorized copy without rewriting its file or SQL row."""
    from core.database import get_db_session

    prior = await asyncio.to_thread(handler.get_document_by_id, "documents", doc_id)
    metadata = (prior or {}).get("metadata") or {}
    if (metadata.get("source_content_hash") != content_hash
            or metadata.get("embedding_status") != "unavailable"):
        return None

    def verify(document):
        if not document:
            raise _export_not_found(doc_id)
        with get_db_session() as db:
            provenance = _document_export_provenance(
                db, workspace_id, tenant_id, doc_id, document)
        if (provenance["provenance_status"] != "authoritative"
                or (document.get("metadata") or {}).get("source_content_hash") != content_hash):
            raise _export_identity_failure(
                "DOCUMENT_NOT_CURRENT", "The stored text changed before indexing.")

    verify(prior)
    try:
        await asyncio.to_thread(
            handler.index_stored_text_document, doc_id, workspace_id, content_hash)
    except Exception as exc:
        logger.warning("Document indexing remains unavailable (%s)", type(exc).__name__)
    stored = await asyncio.to_thread(handler.get_document_by_id, "documents", doc_id)
    verify(stored)
    metadata = stored["metadata"]
    return DocumentResponse(
        id=doc_id,
        title=metadata.get("title") or "Document",
        type="text/plain",
        metadata=metadata,
        ingested_at=metadata.get("ingested_at") or stored.get("created_at"),
        chunk_count=max(1, -(-len(stored["text"]) // 500)),
    )


_SAMPLE_UPLOAD_FILENAME = "atom_sample_1e02e1384baa.csv"
_SAMPLE_UPLOAD_SHA1 = "1e02e1384baa9af5c53d37b0ab7d993ff1f87182"


def _sample_upload_external_id(filename, content_bytes, doc_id):
    """Stable identity for the bundled sample CSV within one workspace.

    Sample-workspace setup re-uploads this exact file. Pinning its
    external_id to the workspace-scoped document id lets a repeat setup
    replace that one sample dataset instead of superseding an unrelated user
    upload that merely shares its name. Keeping the document id in the key
    also prevents two workspaces from sharing one global external_id.
    """
    if filename != _SAMPLE_UPLOAD_FILENAME:
        return None
    if hashlib.sha1(content_bytes).hexdigest() != _SAMPLE_UPLOAD_SHA1:
        return None
    return f"atom-sample:{doc_id}"


@router.post("/upload", response_model=DocumentResponse)
async def upload_document(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user)
):
    """Upload and ingest a file directly"""
    try:
        # Dynamic workspace resolution (FK-first, J3 isolation contract)
        ws_id = _resolve_ws_id(current_user)
        # Raw authenticated tenant; never trust file/body metadata for scope.
        tenant_id = getattr(current_user, "tenant_id", None)
             
        lancedb_handler = get_lancedb_handler(ws_id)

        if not lancedb_handler:
             raise router.internal_error("Search database not available")

        filename = file.filename
        file_ext = filename.split(".")[-1].lower() if "." in filename else "txt"

        # Upload guardrails: check size BEFORE reading into memory (M5 fix).
        MAX_UPLOAD_SIZE = 50 * 1024 * 1024  # 50 MB
        ALLOWED_EXTENSIONS = {
            "txt", "pdf", "docx", "doc", "xlsx", "xls", "pptx", "ppt",
            "eml", "csv", "json", "md", "html", "htm", "rtf", "odt", "png", "jpg",
            "jpeg", "gif", "bmp", "tiff", "mp3", "wav", "mp4", "avi", "mov",
        }
        # Check declared size first (SpooledTemporaryFile reports it).
        if file.size is not None and file.size > MAX_UPLOAD_SIZE:
            raise router.error_response(
                error_code="FILE_TOO_LARGE",
                message=f"File exceeds the {MAX_UPLOAD_SIZE // (1024*1024)} MB upload limit",
                status_code=413,
            )
        if file_ext not in ALLOWED_EXTENSIONS:
            raise router.error_response(
                error_code="UNSUPPORTED_FILE_TYPE",
                message=f"File type '{file_ext}' is not supported",
                status_code=415,
            )

        # These formats need docling (OLE2 .doc/.ppt, RTF/ODT parsers). With
        # docling absent the old path accepted them and stored an empty
        # placeholder as if ingestion succeeded. Refuse instead, and name the
        # reason. `.pptx` is NOT here — python-pptx handles it natively.
        if file_ext in {"doc", "ppt", "rtf", "odt"}:
            try:
                from core.docling_processor import is_docling_available
                docling_ok = is_docling_available()
            except Exception:
                docling_ok = False
            if not docling_ok:
                raise router.error_response(
                    error_code="UNSUPPORTED_FILE_TYPE",
                    message=(
                        f"File type '{file_ext}' requires the optional docling "
                        "parser, which is not installed. Convert it to "
                        f"{'docx' if file_ext == 'doc' else 'pptx' if file_ext == 'ppt' else 'txt' if file_ext == 'rtf' else 'docx'} "
                        "or install docling."
                    ),
                    status_code=415,
                )

        content_bytes = await file.read()
        if len(content_bytes) > MAX_UPLOAD_SIZE:
            raise router.error_response(
                error_code="FILE_TOO_LARGE",
                message=f"File exceeds the {MAX_UPLOAD_SIZE // (1024*1024)} MB upload limit",
                status_code=413,
            )

        # 1. Parse content using the robust parser BEFORE any side effect.
        #
        # A parser that yielded no content (malformed bytes, a valid-but-empty
        # container, whitespace-only text, or an unavailable optional parser)
        # has produced no source evidence. Inventing a non-empty placeholder
        # here made that absence look like a freshly uploaded, authoritative
        # document — the 2026-11-08 root extraction-honesty probe: malformed
        # and empty DOCX uploads returned HTTP 200 and their placeholder text
        # exported with provenance=authoritative. Refuse at the producer with
        # a typed bounded error instead, before materializing bytes, writing
        # the vector index, mirroring the SQL row or scheduling sheet
        # datasets. Valid non-empty extraction is preserved; whitespace-only
        # extraction is not evidence. Do not heuristically reject legitimate
        # text that merely resembles a placeholder — classify absence here,
        # where the parser result is known.
        content = await DocumentParser.parse_document(content_bytes, file_ext, filename)
        if not content or not content.strip():
            raise router.error_response(
                error_code="DOCUMENT_EXTRACTION_EMPTY",
                message=(
                    "No source text could be extracted from this file, so it "
                    "was not added to the document store. The file may be "
                    "empty, malformed, or require an optional parser that is "
                    "not available."),
                details={"file_type": file_ext},
                status_code=422,
            )

        # 2. Scoped content identity: same file re-uploaded in the same
        # workspace/tenant → same row (skip/replace); identical bytes in a
        # different scope → a different row. A filename is metadata, never an
        # identity key.
        doc_id = _content_doc_key(
            content, workspace_id=ws_id, tenant_id=tenant_id)
        # Legacy content-only ids carry no scope in the digest. Reuse one only
        # when its authoritative SQL row proves this exact scope; otherwise
        # fail closed on adoption and use the scoped id. If the SQL store is
        # unavailable, no legacy id can be proven, so the scoped id is used.
        try:
            from core.database import get_db_session

            with get_db_session() as _identity_db:
                doc_id = _resolve_upload_doc_id(
                    _identity_db, content, ws_id, tenant_id)
        except HTTPException:
            raise
        except Exception as identity_err:  # noqa: BLE001 — vector-only uploads
            logger.warning(
                "Document identity scope lookup unavailable; using scoped id "
                "without legacy adoption; error_class=%s",
                type(identity_err).__name__)

        if file_ext == "txt":
            from core.doc_freshness_service import extraction_content_hash

            indexed = await _retry_unembedded_text_upload(
                lancedb_handler, doc_id, extraction_content_hash(content), ws_id, tenant_id)
            if indexed is not None:
                return indexed

        # 3. Materialize the SQL-queryable sheet datasets — fire-and-forget,
        # exactly like the storage-read path (2026-10-01 three-domain live
        # finding: an UPLOADED workbook ingested as a document but never
        # entered the sheet-datasets catalog, so the named-file reader
        # answered 'not present in the catalogued file index' for a file the
        # user had JUST uploaded — the 2026-09-07 'two reads, zero datasets'
        # class, on the upload surface). Scheduled only after extraction
        # succeeded, so a refused upload dispatches no background work.
        if file_ext in ("xlsx", "xls", "xlsm", "csv"):
            try:
                from core.sheet_dataset_service import (
                    ensure_sheet_dataset_background,
                    sheet_datasets_enabled,
                )

                if sheet_datasets_enabled():
                    ensure_sheet_dataset_background(
                        content_bytes,
                        file_name=filename,
                        source="upload",
                        user_id=str(current_user.id) if current_user else None,
                        workspace_id=ws_id or "default",
                        external_id=_sample_upload_external_id(
                            filename, content_bytes, doc_id),
                        # Exact lineage: the derived catalog row records the
                        # document whose upload produced it, so a verified
                        # delete can revoke it (never by filename).
                        source_document_id=doc_id,
                    )
            except Exception as ds_err:  # noqa: BLE001 — never block upload
                logger.warning(
                    f"sheet datasets: upload scheduling failed for {filename}: {ds_err}")

        # 4. Store document.
        upload_root = resolve_local_path(
            os.getenv("ATOM_OFFICE_DIR") or "data/office")
        upload_root = upload_root / "uploads"
        upload_root.mkdir(parents=True, exist_ok=True)
        materialized_path = upload_root / f"{doc_id}.{file_ext or 'bin'}"
        materialized_path.write_bytes(content_bytes)
        from core.doc_freshness_service import extraction_content_hash
        from core.embedding_service import local_embedding_files_only

        # Offline/local-only embedding is only safe for formats whose
        # extraction is real source text: TXT, CSV and XLSX. XLS/XLSM are
        # untested or unsupported and stay embedding-required. Other formats
        # and every online mode still require a real embedding.
        allow_unembedded = (
            file_ext in ("txt", "csv", "xlsx")
            and local_embedding_files_only())
        metadata = {
            "source": "upload",
            "size": len(content_bytes),
            "title": filename,
            "filename": filename,
            "file_type": file_ext,
            "ingested_at": datetime.now().isoformat(),
            "doc_id": doc_id,
            # Join-key bridge: lets hybrid search + VFS resolve this vector row.
            "pg_document_id": doc_id,
            "source_type": "upload",
            "integration_id": "manual_upload",
            # The authoritative and indexed revisions must be the same kind:
            # extraction revisions are versioned (ev<version>:<digest>), so a
            # manual upload stores the extraction revision, not a bare hash.
            "source_content_hash": extraction_content_hash(content),
            "author": current_user.email if current_user else "unknown"
        }

        upsert_status = await _upsert_document(
            lancedb_handler,
            text=content,
            doc_key=doc_id,
            source=f"upload:{filename}",
            metadata=metadata,
            user_id=str(current_user.id) if current_user else "default_user",
            workspace_id=ws_id,
            # The search path filters documents to freshness_status=='fresh'
            # (core/lancedb_handler.py search): without the stamp the row is
            # permanently invisible even in the right workspace store.
            extra_columns={"freshness_status": "fresh"},
            allow_unembedded=allow_unembedded,
        )
        if upsert_status == "skipped_revoked":
            raise router.error_response(
                error_code="DOCUMENT_REVOKED",
                message=(
                    "This document was deleted. Upload changed content or use "
                    "a new document instead of replaying the removed version."),
                status_code=409,
            )

        # 5. Aligned PG row: gives the upload full journey parity with synced
        # documents — lexical leg (FTS), VFS cat, citability. id MUST equal the
        # LanceDB doc_id (join-key bridge).
        try:
            from core.database import get_db_session
            from core.models import IngestedDocument

            with get_db_session() as db:
                # Upsert on the stable doc key: a re-upload of the same file
                # refreshes the mirror row instead of hitting the PK.
                from core.doc_freshness_service import extraction_content_hash

                _row = (
                    db.query(IngestedDocument)
                    .filter(IngestedDocument.id == doc_id)
                    .first()
                )
                if _row is not None and not _document_row_scope_matches(
                        _row, ws_id, tenant_id):
                    # A digest is identity, never permission. Never rewrite a
                    # peer/foreign row merely because its id matched (race or
                    # a manually crafted row); skip the mirror, leave it intact.
                    raise RuntimeError(
                        "refusing to overwrite a document row owned by a "
                        "different workspace or tenant")
                if _row is None:
                    _row = IngestedDocument(
                        id=doc_id,
                        workspace_id=ws_id or "default",
                        tenant_id=tenant_id,
                        external_id=f"upload_{doc_id}",
                        integration_id="manual_upload",
                    )
                    db.add(_row)
                _row.file_name = filename
                _row.file_path = str(materialized_path)
                _row.file_type = file_ext
                _row.file_size_bytes = len(content_bytes)
                _row.content_preview = content[:500]
                _row.ingested_at = datetime.now(timezone.utc)
                _row.source_content_hash = extraction_content_hash(content)
                _row.last_verified_at = datetime.now(timezone.utc)
                _row.freshness_status = "fresh"
                db.commit()
        except Exception as pg_err:
            # The Lance/vector write was already attempted before this mirror.
            # A commit exception may mean no commit, or a commit whose
            # confirmation was lost. Do not claim "none"/"rolled_back" and do
            # not invite an automatic retry: classify the effect as unverified.
            logger.error(
                "Document upload SQL mirror failed; stage=sql_mirror; "
                "exception_class=%s",
                type(pg_err).__name__)
            raise router.error_response(
                error_code="DOCUMENT_MIRROR_UNVERIFIED",
                message=(
                    "The upload could not be confirmed. Check this document "
                    "before uploading it again; do not retry automatically."),
                details={
                    "document_id": doc_id,
                    "stage": "sql_mirror",
                    "verification": {
                        "status": "unverified", "effect": "unknown",
                        "replay": "do_not_repeat",
                    },
                    "next_action": "check_document_status",
                },
                status_code=503,
            ) from None
        
        # Offline TXT/CSV/XLSX may be admitted unembedded, so all must
        # report the stored status truthfully. TXT keeps this readback in every
        # mode; other formats are unchanged unless offline allowance applies.
        if allow_unembedded or file_ext == "txt":
            stored = await asyncio.to_thread(
                lancedb_handler.get_document_by_id, "documents", doc_id)
            stored_metadata = (stored or {}).get("metadata") or {}
            if stored_metadata.get("embedding_status") == "unavailable":
                metadata["embedding_status"] = "unavailable"

        return DocumentResponse(
            id=doc_id,
            title=filename,
            type=file.content_type or "application/octet-stream",
            metadata=metadata,
            ingested_at=metadata["ingested_at"],
            chunk_count=await _stored_chunk_count(lancedb_handler, doc_id, content)
        )
    except Exception as e:
        # BUG-124: Previously the broad `except Exception` caught the 413/415
        # HTTPExceptions raised by validation checks above and re-raised them
        # as a generic 500. Now re-raises HTTPException so the user sees the
        # specific error (file too large, unsupported type).
        from fastapi import HTTPException as _FastAPIHTTPException
        if isinstance(e, _FastAPIHTTPException):
            raise
        logger.error(f"File upload failed: {e}")
        raise router.internal_error(message="Internal error")

@router.get("/search", response_model=SearchResponse)
async def search_documents(
    q: str, 
    limit: int = Query(10, ge=1, le=200, description="Max results (capped at 200)"),
    current_user: User = Depends(get_current_user)
):
    """Search ingested documents"""
    try:
        # Dynamic workspace resolution — ISOLATION (journey J3): the
        # users.workspace_id FK first. The workspaces RELATIONSHIP was empty
        # for product-registered users (user_workspaces never populated), so
        # ws_id stayed None and the search hit the SHARED "default_shared"
        # store: any registered user could read any other's documents.
        ws_id = _resolve_ws_id(current_user)

        lancedb_handler = get_lancedb_handler(ws_id)

        if not lancedb_handler:
             raise router.internal_error("Search database not available")
        
        # Use LanceDB vector search. to_thread: search() embeds the query
        # synchronously; on the loop thread the same-thread embed guard makes
        # every search return [] (writes were fixed the same way).
        results_data = await asyncio.to_thread(
            lancedb_handler.search,
            table_name="documents",
            query=q,
            limit=limit,
        )
        
        results = []
        for r in results_data:
             # Handle metadata parsing if string
             meta = r.get("metadata", {})
             if isinstance(meta, str):
                  try:
                       meta = json.loads(meta)
                  except Exception:                        meta = {}
             
             results.append(SearchResult(
                  id=str(r.get("id", uuid.uuid4())), # Fallback ID if not in result
                  title=meta.get("title") or meta.get("file_name") or "Untitled",
                  content_preview=r.get("text", "")[:200] + "...",
                  score=r.get("score", r.get("_score", 0.0)),
                  metadata=meta
             ))
        
        return SearchResponse(
            query=q,
            results=results,
            total_count=len(results),
            timestamp=datetime.now().isoformat()
        )
    except Exception as e:
        if isinstance(e, HTTPException):
            raise
        logger.error(f"Document search failed: {e}")
        raise router.internal_error(message="Internal error")

@router.get("/{doc_id}")
async def get_document(
    doc_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Get a specific document by ID"""
    try:
        # Dynamic workspace resolution
        ws_id = _resolve_ws_id(current_user)

        lancedb_handler = get_lancedb_handler(ws_id)
        if not lancedb_handler:
             raise router.internal_error("Search database not available")

        doc = lancedb_handler.get_document_by_id("documents", doc_id)
        if not doc:
            # Pre-repair uploads for this authenticated owner live in the
            # known legacy shared namespace; only an exact, durably-owned,
            # fresh record is served (never a shared-store fallback).
            legacy = _legacy_owned_document(
                db, current_user, ws_id,
                getattr(current_user, "tenant_id", None), doc_id)
            if legacy is not None:
                doc = legacy[1]

        if not doc:
            raise router.not_found_error("Document", doc_id)

        return router.success_response(data={
            "id": doc["id"],
            "title": doc.get("metadata", {}).get("title", "Untitled"),
            "content": doc.get("text", ""), # Full content
            "type": doc.get("metadata", {}).get("file_type", "unknown"),
            "metadata": doc.get("metadata", {}),
            "ingested_at": doc.get("created_at")
        })
    except Exception as e:
        from fastapi import HTTPException as _FastAPIHTTPException
        if isinstance(e, _FastAPIHTTPException):
            raise
        logger.error(f"Failed to get document {doc_id}: {e}")
        raise router.internal_error(message="Internal error")

@router.get("/{doc_id}/export")
async def export_document(
    doc_id: str,
    request: Request,
    format: str = Query("text", description="text, markdown or json"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Export the currently stored extracted text of one authorized document.

    This is not an original-binary download. Identity/freshness are validated
    against the durable SQL row and the indexed revision with the existing
    strict revision matcher; the export body is the full stored text, not the
    model reader's 20k context window.
    """
    for param in _FORBIDDEN_EXPORT_PARAMS:
        if param in request.query_params:
            raise router.error_response(
                error_code="CLIENT_PATH_NOT_ALLOWED",
                message=(
                    "Export accepts only a document id and a supported format; "
                    "client paths, URLs and original-binary modes are not "
                    "accepted."),
                details={"parameter": param},
                status_code=422,
            )
    export_format = str(format or "text").strip().lower()
    if export_format not in DOCUMENT_EXPORT_FORMATS:
        raise router.error_response(
            error_code="UNSUPPORTED_EXPORT_FORMAT",
            message=(
                "Unsupported export format. Supported formats are text, "
                "markdown and json."),
            details={"allowed_formats": list(DOCUMENT_EXPORT_FORMATS)},
            status_code=422,
        )

    workspace_id = _resolve_ws_id(current_user)
    try:
        handler = get_lancedb_handler(workspace_id)
        if not handler:
            raise router.error_response(
                error_code="DOCUMENT_STORE_UNAVAILABLE",
                message="The document store is unavailable; retry.",
                status_code=503,
            )
        document = handler.get_document_by_id("documents", str(doc_id))
        if not document:
            # Exact-ID compatibility for a pre-repair upload that this
            # authenticated owner still durably owns. The same provenance
            # checks below run against the legacy handler's row.
            legacy = _legacy_owned_document(
                db, current_user, workspace_id,
                getattr(current_user, "tenant_id", None), str(doc_id))
            if legacy is not None:
                handler, document = legacy
        if not document:
            raise _export_not_found(str(doc_id))
        from core.personal_scope import resolve_tenant_id

        provenance = _document_export_provenance(
            db, workspace_id, resolve_tenant_id(current_user),
            str(doc_id), document)
        text = str(document.get("text") or "")
        if not text.strip():
            raise router.error_response(
                error_code="DOCUMENT_EMPTY",
                message="The selected document has no stored text to export.",
                status_code=422,
            )
        text_bytes = text.encode("utf-8")
        if len(text_bytes) > MAX_DOCUMENT_EXPORT_BYTES:
            raise router.error_response(
                error_code="EXPORT_TOO_LARGE",
                message=(
                    "The stored document text exceeds the bounded export "
                    "size; select a smaller document."),
                details={"max_bytes": MAX_DOCUMENT_EXPORT_BYTES},
                status_code=413,
            )

        metadata = document.get("metadata") if isinstance(
            document.get("metadata"), dict) else {}
        stored_name = _safe_display_name(
            metadata.get("file_name")
            or metadata.get("filename")
            or metadata.get("title")
            or str(doc_id),
            str(doc_id),
        )
        stored_text_sha = hashlib.sha256(text_bytes).hexdigest()
        truncation = metadata.get("truncated")
        if truncation is None:
            truncation = metadata.get("extraction_truncated")
        truncated = bool(truncation) if truncation is not None else None

        if export_format == "text":
            body = text_bytes
            media_type = "text/plain; charset=utf-8"
            extension = "txt"
        elif export_format == "markdown":
            body = text_bytes
            media_type = "text/markdown; charset=utf-8"
            extension = "md"
        else:
            payload = {
                "schema_version": 1,
                "document_id": str(doc_id),
                "title": _safe_display_name(
                    metadata.get("title") or stored_name, str(doc_id)),
                "file_name": stored_name,
                "file_type": _safe_header_value(
                    metadata.get("file_type") or "unknown", 40) or "unknown",
                "source": _safe_header_value(
                    provenance["source_label"] or "unknown", 80) or "unknown",
                "source_version": provenance["source_version"],
                "source_version_kind": provenance["source_version_kind"],
                "source_version_status": provenance["source_version_status"],
                "freshness_status": provenance["freshness_status"],
                "provenance_status": provenance["provenance_status"],
                "content_kind": "extracted_text",
                "format": "json",
                "reader": "lancedb.documents.get_document_by_id",
                "stored_text_bytes": len(text_bytes),
                "stored_text_truncated": truncated,
                "stored_text_sha256": stored_text_sha,
                "content": text,
            }
            body = json.dumps(
                payload, ensure_ascii=False, sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            if len(body) > MAX_DOCUMENT_EXPORT_BYTES:
                raise router.error_response(
                    error_code="EXPORT_TOO_LARGE",
                    message=(
                        "The stored document text exceeds the bounded export "
                        "size; select a smaller document."),
                    details={"max_bytes": MAX_DOCUMENT_EXPORT_BYTES},
                    status_code=413,
                )
            media_type = "application/json; charset=utf-8"
            extension = "json"

        headers = {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": _safe_export_disposition(
                str(stored_name), extension, str(doc_id)),
            "X-Document-Id": _safe_header_value(doc_id),
            "X-Document-Content-Kind": "extracted_text",
            "X-Document-Provenance": provenance["provenance_status"],
            "X-Document-Source-Version-Kind": provenance["source_version_kind"],
            "X-Document-Source-Version-Status": provenance["source_version_status"],
            "X-Document-Stored-Text-Sha256": stored_text_sha,
        }
        if provenance["source_version"]:
            headers["X-Document-Source-Version"] = _safe_header_value(
                provenance["source_version"])
        if provenance["freshness_status"]:
            headers["X-Document-Freshness"] = _safe_header_value(
                provenance["freshness_status"])
        if export_format == "markdown":
            headers["X-Document-Export-Transform"] = "none"
        headers["X-Document-Export-Sha256"] = hashlib.sha256(body).hexdigest()
        return Response(content=body, media_type=media_type, headers=headers)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - no content/params in logs
        logger.error(
            "Document export failed for %s (%s)",
            doc_id, type(exc).__name__)
        raise router.error_response(
            error_code="DOCUMENT_EXPORT_FAILED",
            message="The document export failed. Retry after refreshing.",
            status_code=500,
        ) from None


@router.delete("/{doc_id}")
@require_governance(
    action_complexity=ActionComplexity.HIGH,
    action_name="delete_document",
    feature="document"
)
async def delete_document(
    doc_id: str,
    request: Request,
    operation_id: Optional[str] = Query(
        None,
        description=(
            "Optional stable identity of the logical deletion. A replay of "
            "the same id returns the original receipt without a second "
            "deletion."),
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    agent_id: Optional[str] = None
):
    """
    Delete a document and its chunk family, then verify the effect.

    LanceDB and SQL are separate stores: this route does not claim one atomic
    transaction. The returned ``verification`` is ``verified`` only after a
    fresh readback shows both the exact base row and the ``<doc_id>::``
    chunk family gone. A removed base row with surviving chunks is reported
    as a 503 ``committed_unverified`` outcome with the original operation id
    and ``replay: do_not_repeat``; it is never a clean success.
    """
    if agent_id:
         pass # unused for now

    # Dynamic workspace resolution
    ws_id = _resolve_ws_id(current_user)

    lancedb_handler = get_lancedb_handler(ws_id)

    if not lancedb_handler:
            raise router.internal_error("Search database not available")

    # Exact-ID compatibility: a pre-repair upload still owned by this
    # authenticated account is deleted from the known legacy store with the
    # SAME original id. Only the resolved-store row wins when both exist.
    try:
        present = getattr(
            lancedb_handler, "count_document_rows_by_id",
            lambda *a, **k: None)("documents", doc_id)
    except Exception:  # noqa: BLE001 — fall back to the point read
        present = None
    if present in (None, 0):
        legacy = _legacy_owned_document(
            db, current_user, ws_id,
            getattr(current_user, "tenant_id", None), doc_id)
        if legacy is not None:
            lancedb_handler = legacy[0]

    # Chunk-family semantics (2026-09-13 review, third site of the
    # d94a5e6df fix — auto_document_ingestion already pairs both deletes):
    #   1. An id that exists ONLY as chunks (`<doc_id>::c0..cN`, parent row
    #      already gone) is a deletable FAMILY, not a 404.
    #   2. Deleting a base row must also delete its chunk family or every
    #      chunk is orphaned in LanceDB (still retrievable, still stamped
    #      with a departed parent — 2,676 such orphans measured live
    #      2026-09-11).
    result = await delete_document_verified(
        db=db,
        actor=current_user,
        workspace_id=ws_id,
        doc_id=doc_id,
        handler=lancedb_handler,
        operation_id=operation_id,
    )

    status_value = str(result.get("status") or "")
    if status_value == "refused":
        if int(result.get("http_status") or 0) == 404:
            raise router.not_found_error("Document", doc_id)
        raise HTTPException(
            status_code=int(result.get("http_status") or 422),
            detail={
                "error": {
                    "code": result.get("error_code") or "VALIDATION_ERROR",
                    "message": result.get("error") or "Request refused",
                },
                "field": result.get("field"),
                "verification": result.get("verification"),
            },
        )
    if status_value == "conflict":
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": result.get("error_code") or "OPERATION_CONFLICT",
                    "message": result.get("error") or "Conflict",
                },
                "verification": result.get("verification"),
            },
        )
    if status_value in ("committed_unverified", "effect_unknown"):
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "code": (
                        "DOCUMENT_EFFECT_UNKNOWN"
                        if status_value == "effect_unknown"
                        else "DOCUMENT_DELETE_UNVERIFIED"),
                    "message": result.get("message")
                    or "The document deletion outcome is uncertain.",
                },
                "verification": result.get("verification"),
                "operation_id": result.get("operation_id"),
                "audit_id": result.get("audit_id"),
                "target_id": result.get("target_id"),
                "data": result.get("data"),
            },
        )
    if status_value == "not_applied":
        raise HTTPException(
            status_code=int(result.get("http_status") or 409),
            detail={
                "error": {
                    "code": result.get("error_code")
                    or "DOCUMENT_DELETE_NOT_APPLIED",
                    "message": result.get("error")
                    or "The document deletion did not apply.",
                },
                "verification": result.get("verification"),
                "operation_id": result.get("operation_id"),
            },
        )

    verification = (
        result.get("verification")
        or (result.get("data") or {}).get("verification"))
    return router.success_response(
        data=result.get("data"),
        message=result.get("message"),
        metadata={
            "operation_id": result.get("operation_id"),
            "audit_id": result.get("audit_id"),
            "target_id": result.get("target_id"),
            "verification": verification,
        },
    )

@router.get("")
async def list_documents(
    limit: int = Query(100, ge=1, le=100, description="Max results (capped at 100)"),
    offset: int = Query(0, ge=0, description="Skip offset (must be >= 0)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """List recent documents.

    Pagination contract:
      * ``total`` is the full authorized workspace count (native Lance count
        plus this owner's verified pre-repair legacy rows), not the page
        length.
      * ``count`` is the number of items in this page.
      * ``has_more``/``next_offset``/``previous_offset`` describe the page
        continuation. ``next_offset`` is only present when the page returned
        at least one row, so a caller cannot loop on a zero-length page.
      * Ordering is ``created_at`` desc then opaque ``id`` desc, applied
        globally before offset/limit. There is no snapshot guarantee across
        concurrent writes: ``total`` and the page are separate reads.

    A missing/empty table is a valid empty library (200). If the native
    ordered count/scan is unavailable, the endpoint returns 503 instead of a
    false empty success.
    """
    try:
        # Dynamic workspace resolution
        ws_id = _resolve_ws_id(current_user)
        lancedb_handler = get_lancedb_handler(ws_id)

        if _legacy_listing_applies(current_user, ws_id):
            legacy_heads = _iter_legacy_owned_documents(
                db, current_user, ws_id,
                getattr(current_user, "tenant_id", None),
                lancedb_handler)

            page = _merge_legacy_documents(
                lancedb_handler, legacy_heads, limit=limit, offset=offset)
            page_legacy_ids = page.pop("legacy_page_ids", set())
            _fill_legacy_previews(
                _legacy_shared_handler(ws_id), page, page_legacy_ids)
        elif not lancedb_handler:
            return router.success_response(
                data=[],
                metadata={
                    "total": 0, "count": 0, "limit": limit,
                    "offset": offset, "has_more": False,
                    "ordering": "created_at_desc,id_desc",
                },
            )
        else:
            page = lancedb_handler.list_documents_page(
                "documents", limit=limit, offset=offset)

        metadata = {
            "total": page["total"],
            "count": page["count"],
            "limit": limit,
            "offset": offset,
            "has_more": page["has_more"],
            "ordering": page["ordering"],
        }
        if page["has_more"] and page["next_offset"] is not None:
            metadata["next_offset"] = page["next_offset"]
        if offset > 0 and page["previous_offset"] is not None:
            metadata["previous_offset"] = page["previous_offset"]
        if page.get("stale_page"):
            metadata["stale_page"] = True

        return router.success_response(data=page["documents"], metadata=metadata)
    except DocumentListingUnavailable as e:
        logger.error(f"Document listing unavailable: {e}")
        raise router.error_response(
            "DOCUMENT_LISTING_UNAVAILABLE",
            "Document listing is temporarily unavailable. Retry shortly.",
            status_code=503,
        )
    except Exception as e:
        if isinstance(e, HTTPException):
            raise
        logger.error(f"Failed to list documents: {e}")
        raise router.internal_error(message="Internal error")
