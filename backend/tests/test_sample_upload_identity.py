from pathlib import Path

from api.document_routes import _sample_upload_external_id
from core.database import SessionLocal
from core.models import DatasetEntry
from core.sheet_dataset_service import materialize_sheet_bytes_sync
from tests.unit.test_sheet_dataset_service import _isolated_store  # noqa: F401


SAMPLE_FILENAME = "atom_sample_1e02e1384baa.csv"
SAMPLE_DOC_ID = "sample-workspace-document"
SAMPLE_EXTERNAL_ID = f"atom-sample:{SAMPLE_DOC_ID}"
SAMPLE_FIXTURE = (
    Path(__file__).resolve().parents[2] / "sample-workspace" / "sample_quote.csv"
)


def test_sample_upload_identity_matches_bundled_fixture():
    content_bytes = SAMPLE_FIXTURE.read_bytes()

    assert (
        _sample_upload_external_id(
            SAMPLE_FILENAME, content_bytes, SAMPLE_DOC_ID)
        == SAMPLE_EXTERNAL_ID
    )


def test_sample_upload_identity_rejects_different_name():
    content_bytes = SAMPLE_FIXTURE.read_bytes()

    assert (
        _sample_upload_external_id(
            "renamed_sample_quote.csv", content_bytes, SAMPLE_DOC_ID)
        is None
    )
    assert (
        _sample_upload_external_id(
            "atom_sample_1e02e1384baa.CSV", content_bytes, SAMPLE_DOC_ID)
        is None
    )


def test_sample_upload_identity_rejects_altered_bytes():
    content_bytes = SAMPLE_FIXTURE.read_bytes()

    assert (
        _sample_upload_external_id(
            SAMPLE_FILENAME, content_bytes + b"\n", SAMPLE_DOC_ID)
        is None
    )


def test_sample_upload_identity_is_stable_and_workspace_specific():
    content_bytes = SAMPLE_FIXTURE.read_bytes()
    doc_a = "workspace-a-document"
    doc_b = "workspace-b-document"

    first = _sample_upload_external_id(
        SAMPLE_FILENAME, content_bytes, doc_a)
    again = _sample_upload_external_id(
        SAMPLE_FILENAME, content_bytes, doc_a)
    second = _sample_upload_external_id(
        SAMPLE_FILENAME, content_bytes, doc_b)

    assert first == again == f"atom-sample:{doc_a}"
    assert second == f"atom-sample:{doc_b}"
    assert first != second


def test_sample_materializes_once_per_workspace(
    _isolated_store, tmp_path, monkeypatch
):
    data_dir = tmp_path / "atom-data"
    data_dir.mkdir()
    monkeypatch.setenv("ATOM_DATA_DIR", str(data_dir))
    content_bytes = SAMPLE_FIXTURE.read_bytes()
    workspaces = {
        "sample-workspace-a": "sample-document-a",
        "sample-workspace-b": "sample-document-b",
    }
    expected = set()

    for workspace_id, doc_id in workspaces.items():
        external_id = _sample_upload_external_id(
            SAMPLE_FILENAME, content_bytes, doc_id)
        assert external_id is not None
        expected.add((workspace_id, external_id, "active"))
        for _ in range(2):
            materialize_sheet_bytes_sync(
                content_bytes,
                file_name=SAMPLE_FILENAME,
                source="upload",
                user_id="sample-user",
                workspace_id=workspace_id,
                external_id=external_id,
                source_document_id=doc_id,
            )

    with SessionLocal() as db:
        stored = [
            (row.workspace_id, row.external_id, row.status)
            for row in db.query(DatasetEntry).all()
        ]

    assert len(stored) == 2
    assert set(stored) == expected


def test_ordinary_upload_same_filename_remains_active_after_sample(
    _isolated_store, tmp_path, monkeypatch
):
    data_dir = tmp_path / "atom-data"
    data_dir.mkdir()
    monkeypatch.setenv("ATOM_DATA_DIR", str(data_dir))
    workspace_id = "sample-workspace"
    ordinary_bytes = b"name,value\nordinary,1\n"
    content_bytes = SAMPLE_FIXTURE.read_bytes()

    materialize_sheet_bytes_sync(
        ordinary_bytes,
        file_name=SAMPLE_FILENAME,
        source="upload",
        user_id="sample-user",
        workspace_id=workspace_id,
    )

    with SessionLocal() as db:
        ordinary = (
            db.query(DatasetEntry)
            .filter(DatasetEntry.workspace_id == workspace_id)
            .one()
        )
        ordinary_external_id = ordinary.external_id
        assert ordinary.status == "active"

    external_id = _sample_upload_external_id(
        SAMPLE_FILENAME, content_bytes, SAMPLE_DOC_ID)
    assert external_id == SAMPLE_EXTERNAL_ID
    materialize_sheet_bytes_sync(
        content_bytes,
        file_name=SAMPLE_FILENAME,
        source="upload",
        user_id="sample-user",
        workspace_id=workspace_id,
        external_id=external_id,
        source_document_id=SAMPLE_DOC_ID,
    )

    with SessionLocal() as db:
        stored = [
            (row.workspace_id, row.external_id, row.status)
            for row in db.query(DatasetEntry).all()
        ]

    assert len(stored) == 2
    assert set(stored) == {
        (workspace_id, ordinary_external_id, "active"),
        (workspace_id, external_id, "active"),
    }
