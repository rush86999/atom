"""Join-key bridge: LanceDB `documents` row id must equal the PG IngestedDocument id.

Hybrid search Step 1 (P4): without this, vector hits (timestamp ids) can never be
resolved to PG rows and are not `documents.cat`-able via the knowledge VFS, which
only resolves PG ids.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.mark.asyncio
async def test_sync_integration_stamps_join_key_into_lancedb():
    """Ingesting via sync_integration must pass the PG id as the LanceDB doc_id."""
    from core.auto_document_ingestion import AutoDocumentIngestionService

    service = AutoDocumentIngestionService()

    calls: list = []

    class FakeMemory:
        def add_document(self, **kwargs):
            calls.append(kwargs)
            return True

    service.memory_handler = FakeMemory()
    service.redactor = None
    settings = service.get_settings("google_drive")
    settings.enabled = True
    settings.file_types = ["pdf"]

    file_info = {
        "id": "ext-1",
        "name": "report.pdf",
        "size": 500,
        "modified_at": None,
        "path": "/reports/report.pdf",
        "url": "https://drive.example/report.pdf",
    }

    with (
        patch.object(service, "_list_files", new=AsyncMock(return_value=[file_info])),
        patch.object(service, "_download_file", new=AsyncMock(return_value=b"pdf-bytes")),
        patch.object(
            service.parser,
            "parse_document",
            new=AsyncMock(return_value="Quarterly revenue grew 20 percent."),
        ),
        patch.object(service, "_persist_freshness_on_ingest", new=MagicMock()),
        patch.object(service, "_maybe_supersede_older_docs", new=MagicMock()),
    ):
        result = await service.sync_integration("google_drive", force=True)

    assert result["files_ingested"] == 1
    assert calls, "add_document was not called"
    kwargs = calls[0]
    pg_doc = service.ingested_docs["ext-1"]

    # The bridge: LanceDB row id IS the PG row id (VFS-citable path).
    assert kwargs["doc_id"] == pg_doc.id, (
        "LanceDB doc_id must equal the PG IngestedDocument id so vector hits "
        "resolve to documents.cat paths"
    )
    assert kwargs["doc_id"].startswith("doc_")
    # Stamps for Step 3 filtering / audit.
    assert kwargs["metadata"].get("pg_document_id") == pg_doc.id
    assert kwargs["metadata"].get("source_type") == "ingested"


@pytest.mark.asyncio
async def test_api_ingest_document_passes_doc_id_to_lancedb():
    """API ingest must pass the scoped content id as doc_id and return it."""
    import backend.api.document_routes as doc_routes

    workspace_id = "ws-api-join"
    tenant_id = "tenant-api-join"
    content = "Some knowledge content about revenue."

    class FakeHandler:
        def get_document_by_id(self, table_name, doc_id):
            return None

    class FakeUser:
        id = "u1"
        workspaces = []

    current_user = FakeUser()
    # Explicit synthetic scope: workspace resolution is FK-first, and the
    # relationship may legitimately be empty.
    current_user.workspace_id = workspace_id
    current_user.tenant_id = tenant_id

    request = doc_routes.DocumentIngestRequest(
        content=content,
        type="text",
        title="revenue.md",
        metadata=None,
    )

    with (
        patch.object(doc_routes, "get_lancedb_handler", return_value=FakeHandler()),
        # Current write seam: the route's _upsert_document helper imports
        # upsert_document from core.vector_upsert at call time.
        patch(
            "core.vector_upsert.upsert_document",
            new=AsyncMock(return_value="written"),
        ) as upsert,
    ):
        resp = await doc_routes.ingest_document(
            request, current_user=current_user)

    expected_id = doc_routes._content_doc_key(
        content, workspace_id=workspace_id, tenant_id=tenant_id)

    upsert.assert_awaited_once()
    kwargs = upsert.call_args.kwargs
    # Upsert contract: user-submitted text has no external record id, so the
    # CONTENT hash bound to the authenticated scope is the document identity.
    assert kwargs["doc_id"] == expected_id, (
        "API ingest must pass its scoped stable doc_id into LanceDB")
    assert kwargs["metadata"].get("doc_id") == expected_id
    assert kwargs["workspace_id"] == workspace_id
    assert resp.id == expected_id

    # Stable within a scope, and genuinely scoped: same text in another
    # workspace or tenant is a different identity.
    assert doc_routes._content_doc_key(
        content, workspace_id=workspace_id, tenant_id=tenant_id) == expected_id
    assert doc_routes._content_doc_key(
        content, workspace_id="ws-other", tenant_id=tenant_id) != expected_id
    assert doc_routes._content_doc_key(
        content, workspace_id=workspace_id,
        tenant_id="tenant-other") != expected_id


@pytest.mark.asyncio
async def test_file_ingest_path_stamps_source_type_and_doc_id():
    """File ingestion must send a stable parent id + join-key stamps.

    The connector/file path has a source-native external id, so its memory
    identity is the deterministic, source-scoped parent id rather than a
    per-content hash. The current chunk producer must receive that parent id
    and metadata that lets hybrid search resolve the row
    (``pg_document_id`` and ``source_type:'file'``).
    """
    import hashlib

    from core.auto_document_ingestion import AutoDocumentIngestionService

    workspace_id = "ws-file-join"
    source = "google_drive"
    external_id = "drive-file-1"
    # Independent expression of the established `ext_<sha1(source:id)>` key.
    expected_id = "ext_" + hashlib.sha1(
        f"{source}:{external_id}".encode("utf-8")
    ).hexdigest()[:24]

    class FakeHandler:
        def get_document_by_id(self, table_name, doc_id):
            return None

    with patch("core.lancedb_handler.get_lancedb_handler"):
        service = AutoDocumentIngestionService(workspace_id=workspace_id)
    service.memory_handler = FakeHandler()
    service.redactor = None
    # The mirror is best-effort DB hygiene; this test is about the vector
    # write contract, so keep it out of the real database.
    service._mirror_pg_row = MagicMock()

    with patch(
        "core.vector_upsert.upsert_document_chunks",
        new=AsyncMock(return_value="written"),
    ) as upsert:
        first = await service.process_file_bytes(
            content=b"Quarterly revenue grew 20 percent.",
            file_name="report.txt",
            source=source,
            user_id="u1",
            external_id=external_id,
        )
        second = await service.process_file_bytes(
            content=b"Revised quarterly revenue grew 25 percent.",
            file_name="report.txt",
            source=source,
            user_id="u1",
            external_id=external_id,
        )

    assert first["status"] == "ingested", first
    assert second["status"] == "ingested", second
    assert upsert.await_count == 2
    for call in upsert.call_args_list:
        kwargs = call.kwargs
        assert kwargs["doc_id"] == expected_id, (
            "file ingestion must use the stable source-scoped parent id")
        assert kwargs["metadata"].get("pg_document_id") == expected_id, (
            "file ingestion must stamp the join key so hybrid search can "
            "resolve the row")
        assert kwargs["metadata"].get("source_type") == "file"
        assert kwargs["workspace_id"] == workspace_id

    # The parent identity is independent of the content revision.
    assert first["doc_id"] == second["doc_id"] == expected_id
