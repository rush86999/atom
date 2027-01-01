"""Office canvas ↔ file binding identity (Sep 10, 2026 — canvas 7f078cea).

Root-cause chain pinned here, one test per gap:

1. The chat-draft materializer (``_office_draft``) seeded the Canvas row with
   a CWD-RELATIVE ``office_file`` ("data/office/chat-….xlsx") while every
   office API validates to an ABSOLUTE path. Raw ``==`` comparisons then
   missed the binding: ``ensure_canvas_for_file`` created a DUPLICATE canvas
   row for the same file, and ``notify_file_canvases`` skipped the original —
   so agent edits to the file never reached the canvas the user had open.
2. That same canvas carried the registry canvas_type "sheets" (legacy alias
   for the generic GRID app) with office-file content; the co-editor then
   planned a grid edit, reproduced the content and falsely replied that the
   canvas "already reflects" the requested change (see
   ``test_canvas_app_editor_fixes.py`` for the classification half).
"""
import os

import openpyxl
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from core.database import Base


@pytest.fixture()
def office_root(tmp_path, monkeypatch):
    office_dir = tmp_path / "office"
    office_dir.mkdir()
    monkeypatch.setenv("ATOM_OFFICE_DIR", str(office_dir))
    return office_dir


@pytest.fixture()
def test_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def xlsx_file(office_root):
    p = office_root / "quote.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["Machine", "CAD", "Freight"])
    ws.append(["Trumatic-L3030S", 20000, 5000])
    wb.save(p)
    return p


# ── 1. path identity helper ──────────────────────────────────────────────

def test_office_path_key_matches_relative_and_absolute(tmp_path, monkeypatch):
    from core.office_sync_service import _office_path_key

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ATOM_OFFICE_DIR", str(tmp_path / "data" / "office"))
    (tmp_path / "data" / "office").mkdir(parents=True)
    rel = "data/office/quote.xlsx"
    absolute = str(tmp_path / "data" / "office" / "quote.xlsx")
    assert _office_path_key(rel) == _office_path_key(absolute)
    assert _office_path_key(None) == ""
    assert _office_path_key("") == ""


# ── 2. seeding writes an absolute binding ────────────────────────────────

def test_office_draft_binds_absolute_path(office_root):
    """The chat-draft materializer must return the SAME absolute path the
    office APIs validate against — a relative binding orphaned the canvas."""
    from integrations.chat_routes import _office_draft

    materialized = _office_draft(
        "| Machine | CAD |\n|---|---|\n| L3030S | 20000 |", "table", "Quote"
    )
    assert materialized is not None
    _canvas_type, content, _title = materialized
    assert os.path.isabs(content["office_file"]), (
        f"office_file must be absolute, got {content['office_file']!r}"
    )
    assert os.path.isabs(content["file_path"])
    assert os.path.exists(content["office_file"])


# ── 3. legacy relative rows still match the file ─────────────────────────

def test_notify_file_canvases_matches_legacy_relative_binding(
    test_db, office_root, xlsx_file, monkeypatch
):
    """A row seeded before the absolute-path fix must still receive agent
    edits to its file instead of being silently skipped."""
    from core.models import Canvas
    from core.office_sync_service import OfficeSyncService

    monkeypatch.chdir(office_root.parent)
    rel = os.path.relpath(str(xlsx_file), os.getcwd())
    cid = "canvas_legacy_relative"
    test_db.add(Canvas(
        id=cid, tenant_id="default", created_by="u1", name="quote.xlsx",
        canvas_type="sheets",
        content={"office_file": rel, "format": "xlsx"},
    ))
    test_db.commit()

    svc = OfficeSyncService(test_db)
    notified = []
    with __import__("unittest.mock", fromlist=["patch"]).patch.object(
        svc, "broadcast_file_update",
        side_effect=lambda canvas_id, file_path, user_id: notified.append(canvas_id),
    ):
        ids = svc.notify_file_canvases(str(xlsx_file), "u1")

    assert ids == [cid], f"legacy relative binding was skipped: {ids}"
    assert notified == [cid]


def test_ensure_canvas_for_file_reuses_and_repairs_legacy_row(
    test_db, office_root, xlsx_file, monkeypatch
):
    """A relative-bound row is the SAME file, not a new one — reuse it AND
    rewrite the binding to the absolute path (no duplicate canvas)."""
    from core.models import Canvas
    from core.office_sync_service import OfficeSyncService

    monkeypatch.chdir(office_root.parent)
    rel = os.path.relpath(str(xlsx_file), os.getcwd())
    cid = "canvas_legacy_relative_2"
    test_db.add(Canvas(
        id=cid, tenant_id="default", created_by="u1", name="quote.xlsx",
        canvas_type="sheets",
        content={"office_file": rel, "format": "xlsx"},
    ))
    test_db.commit()

    result = OfficeSyncService(test_db).ensure_canvas_for_file(
        None, str(xlsx_file), "u1"
    )
    assert result["id"] == cid and result["created"] is False

    rows = test_db.query(Canvas).filter(Canvas.status == "active").all()
    same_file = [
        r for r in rows
        if isinstance(r.content, dict) and r.content.get("office_file")
    ]
    assert len(same_file) == 1, "duplicate canvas created for the same file"
    assert os.path.isabs(same_file[0].content["office_file"])


# ── 4. a delete tombstone survives the file → canvas fan-out ─────────────
#
# The delete path is append-only: a deleted canvas keeps status "active" and
# is recognized only by its NEWEST CanvasAudit row. The office fan-out filtered
# on ``Canvas.status`` alone, so an agent file edit appended an "update" row on
# top of a tombstone and the card came back — live 2026-09-10: the duplicate
# canvas_c7b3491aebf8 was deleted at 13:46:10 and resurrected at 14:04:10
# (both canvases bound to the file were updated 9ms apart).

def _tombstone(db, canvas_id):
    from datetime import datetime, timezone

    from core.models import CanvasAudit

    db.add(CanvasAudit(
        canvas_id=canvas_id, tenant_id="default", action_type="delete",
        user_id="u1", canvas_type="sheets",
        details_json={"deleted": True, "previous_action": "update"},
        created_at=datetime.now(timezone.utc),
    ))
    db.commit()


def _bound_canvas(db, canvas_id, path):
    from core.models import Canvas

    db.add(Canvas(
        id=canvas_id, tenant_id="default", created_by="u1", name="quote.xlsx",
        canvas_type="sheets",
        content={"office_file": str(path), "format": "xlsx"},
    ))
    db.commit()


def test_notify_file_canvases_skips_deleted_canvas(test_db, office_root, xlsx_file):
    """An agent edit to the file must NOT revive a canvas the user deleted."""
    from unittest.mock import patch

    from core.office_sync_service import OfficeSyncService

    cid = "canvas_tombstoned"
    _bound_canvas(test_db, cid, xlsx_file)
    _tombstone(test_db, cid)

    svc = OfficeSyncService(test_db)
    with patch.object(svc, "broadcast_file_update") as broadcast:
        ids = svc.notify_file_canvases(str(xlsx_file), "u1")

    assert ids == [], f"deleted canvas was notified and revived: {ids}"
    broadcast.assert_not_called()


def test_notify_file_canvases_still_reaches_the_live_canvas(
    test_db, office_root, xlsx_file
):
    """The duplicate case: deleting one of two canvases bound to the same file
    must leave the other one receiving edits."""
    from unittest.mock import patch

    from core.office_sync_service import OfficeSyncService

    _bound_canvas(test_db, "canvas_duplicate", xlsx_file)
    _bound_canvas(test_db, "canvas_original", xlsx_file)
    _tombstone(test_db, "canvas_duplicate")

    svc = OfficeSyncService(test_db)
    notified = []
    with patch.object(
        svc, "broadcast_file_update",
        side_effect=lambda canvas_id, file_path, user_id: notified.append(canvas_id),
    ):
        ids = svc.notify_file_canvases(str(xlsx_file), "u1")

    assert ids == ["canvas_original"], f"expected only the live canvas, got {ids}"
    assert notified == ["canvas_original"]


def test_ensure_canvas_for_file_ignores_tombstoned_binding(
    test_db, office_root, xlsx_file
):
    """Re-presenting a file whose canvas was deleted starts a FRESH canvas —
    reopening the tombstoned one would silently un-delete it."""
    from core.models import Canvas
    from core.office_sync_service import OfficeSyncService

    cid = "canvas_deleted_binding"
    _bound_canvas(test_db, cid, xlsx_file)
    _tombstone(test_db, cid)

    result = OfficeSyncService(test_db).ensure_canvas_for_file(
        None, str(xlsx_file), "u1"
    )
    assert result["id"] != cid, "re-presenting reused a deleted canvas"
    assert result["created"] is True
    assert test_db.query(Canvas).filter(Canvas.id == cid).count() == 1


def test_broadcast_file_update_refuses_deleted_canvas(
    test_db, office_root, xlsx_file
):
    """The last line of defence: the audit-row writer itself must refuse, so no
    caller (present with an explicit id, sync-update, agent fan-out) can revive a
    deleted canvas."""
    from core.models import CanvasAudit
    from core.office_sync_service import OfficeSyncService

    cid = "canvas_deleted_broadcast"
    _bound_canvas(test_db, cid, xlsx_file)
    _tombstone(test_db, cid)

    OfficeSyncService(test_db).broadcast_file_update(cid, str(xlsx_file), "u1")

    actions = [
        r.action_type
        for r in test_db.query(CanvasAudit)
        .filter(CanvasAudit.canvas_id == cid)
        .order_by(CanvasAudit.created_at, CanvasAudit.id)
        .all()
    ]
    assert actions == ["delete"], (
        f"an update row was written over the tombstone — canvas revived: {actions}"
    )


# ── 5. direct Office upload appends a content-bearing audit version ──────

def test_direct_office_upload_appends_content_audit_for_blank_canvas(
    test_db, office_root, xlsx_file
):
    """Uploading an Office file directly onto a blank Markdown canvas must
    leave the canvas readable as the bound Office artifact, not the old blank
    Markdown snapshot (the audit trail is the durable read surface)."""
    import asyncio
    from types import SimpleNamespace

    from api.office_routes import upload_office_file
    from core.models import Canvas, CanvasAudit
    from tools.canvas_crud_tool import visible_canvas_material

    cid = "canvas_blank_for_upload"
    blank_content = {"content": ""}
    test_db.add(Canvas(
        id=cid, tenant_id="default", created_by="u1", name="Untitled canvas",
        canvas_type="markdown", content=blank_content, status="active",
    ))
    test_db.add(CanvasAudit(
        canvas_id=cid, tenant_id="default", canvas_type="markdown",
        action_type="create", user_id="u1",
        details_json={
            "source": "blank_canvas",
            "title": "Untitled canvas",
            "content": blank_content,
        },
    ))
    test_db.commit()

    payload = xlsx_file.read_bytes()

    class _Upload:
        filename = "quote.xlsx"

        async def read(self):
            return payload

    user = SimpleNamespace(id="u1", workspace_id="default", tenant_id="default")
    result = asyncio.run(upload_office_file(
        file=_Upload(), canvas_id=cid, title="Quote",
        db=test_db, current_user=user,
    ))

    assert result["success"] is True
    assert result["canvas"]["canvas_type"] == "sheets"
    assert result["canvas"]["content"]["source_identity"]["uploaded_by"] == "u1"

    material = visible_canvas_material(test_db, cid)
    assert material["success"] is True
    assert material["canvas_type"] == "sheets"
    assert material["action_type"] == "data_loaded"
    content = material["content"]
    assert content["office_file"] == result["file_path"]
    assert content["format"] == "xlsx"
    assert content["sheets"]
    assert content["source_identity"]["uploaded_by"] == "u1"
    assert content["source_identity"]["sha256"] == result["sha256"]


# ── 6. Chat Open-in-canvas Word conversion (prose opt-in) ───────────────

CHAT_WORD_DRAFT = (
    "# Repair checklist\n\n"
    "When a machine stops ...\n\n"
    "- **Model** and serial\n\n"
    "---\n"
    "**Private note:** Keep this."
)
CHAT_WORD_SYNTHETIC_TITLE = "Draft — # Repair checklist\n\nWhen a machine st"


def test_office_draft_word_roundtrip_suppresses_synthetic_title_preview(office_root):
    """The chat draft's leading heading is the one Word title: the synthetic
    ``Draft — <preview>`` UI title must not be duplicated/truncated into the
    DOCX, and markdown bold/separators must not land as literal characters."""
    import docx

    from integrations.chat_routes import _office_draft

    materialized = _office_draft(
        CHAT_WORD_DRAFT, "doc", CHAT_WORD_SYNTHETIC_TITLE
    )
    assert materialized is not None
    _canvas_type, content, canvas_title = materialized
    assert canvas_title == "Repair checklist"
    path = content["office_file"]
    assert os.path.exists(path)

    document = docx.Document(path)
    paragraphs = document.paragraphs
    headings = [
        p.text for p in paragraphs
        if p.style.name.startswith("Heading") or p.style.name == "Title"
    ]
    assert headings == ["Repair checklist"]
    assert document.core_properties.title == "Repair checklist"

    texts = [p.text for p in paragraphs]
    assert "When a machine stops ..." in texts
    assert not any("Draft —" in text for text in texts)
    assert not any("**" in text for text in texts)
    assert not any(text.strip() == "---" for text in texts)

    model = next(p for p in paragraphs if p.text == "Model and serial")
    assert model.style.name == "List Bullet"
    assert any(run.bold and run.text == "Model" for run in model.runs)

    private = next(p for p in paragraphs if p.text == "Private note: Keep this.")
    assert [(run.text, bool(run.bold)) for run in private.runs] == [
        ("Private note:", True),
        (" Keep this.", False),
    ]
    # The markdown horizontal rule became visual spacing between the sections.
    model_index = paragraphs.index(model)
    private_index = paragraphs.index(private)
    assert any(
        not p.text.strip() for p in paragraphs[model_index + 1:private_index]
    )


def test_office_draft_word_roundtrip_preserves_explicit_distinct_title(office_root):
    import docx

    from integrations.chat_routes import _office_draft

    materialized = _office_draft(
        "# Repair checklist\n\nWhen a machine stops ...",
        "doc",
        "Field safety manual",
    )
    assert materialized is not None
    _canvas_type, content, canvas_title = materialized
    assert canvas_title == "Field safety manual"
    document = docx.Document(content["office_file"])
    texts = [p.text for p in document.paragraphs if p.text.strip()]
    assert texts[:2] == ["Field safety manual", "Repair checklist"]
    assert document.paragraphs[0].style.name == "Title"
    assert document.core_properties.title == "Field safety manual"


def test_chat_word_prose_is_opt_in_for_direct_word_callers(office_root):
    """Unrelated Word renderer callers keep the old literal rendering unless
    they explicitly opt in with the keyword."""
    import docx

    from core.office_service import OfficeService

    target = office_root / "legacy.docx"
    result = OfficeService().word.create_from_markdown(
        str(target), CHAT_WORD_DRAFT, title="Legacy report"
    )
    assert result["success"] is True
    texts = [p.text for p in docx.Document(str(target)).paragraphs]
    assert "**Model** and serial" in texts
    assert "--- **Private note:** Keep this." in texts


def test_office_draft_word_prose_preserves_urls_tables_and_code(office_root):
    import docx

    from integrations.chat_routes import _office_draft

    markdown = (
        "# Repair checklist\n\n"
        "Reference: https://example.com/manual_a?x=1&y=2\n\n"
        "| Part | Ref |\n|---|---|\n| Motor | A_1 |\n\n"
        "```python\n"
        "# comment stays code\n"
        "- **not** a bullet\n"
        "```\n\n"
        "Source: https://example.com/ref_one\n"
    )
    materialized = _office_draft(
        markdown, "doc", "Draft — # Repair checklist\n\nReference: https://example"
    )
    assert materialized is not None
    _canvas_type, content, _title = materialized
    document = docx.Document(content["office_file"])

    headings = [
        p.text for p in document.paragraphs
        if p.style.name.startswith("Heading") or p.style.name == "Title"
    ]
    assert headings[0] == "Repair checklist"
    assert not any("Draft —" in h for h in headings)
    all_text = "\n".join(p.text for p in document.paragraphs)
    assert "https://example.com/manual_a?x=1&y=2" in all_text
    assert "https://example.com/ref_one" in all_text

    assert [
        [cell.text for cell in row.cells] for row in document.tables[0].rows
    ] == [["Part", "Ref"], ["Motor", "A_1"]]

    code_texts = [p.text for p in document.paragraphs if "stays code" in p.text or "a bullet" in p.text]
    assert "# comment stays code" in code_texts
    assert "- **not** a bullet" in code_texts
    for paragraph in document.paragraphs:
        if paragraph.text in code_texts:
            assert not paragraph.style.name.startswith("Heading")
            assert paragraph.style.name != "List Bullet"
            assert all(not run.bold for run in paragraph.runs)


def test_chat_word_prose_preserves_inline_code_asterisks_and_bold(office_root):
    import docx

    from core.office_service import OfficeService

    target = office_root / "inline-code.docx"
    markdown = (
        "# Inline code\n\n"
        "Use **`**kwargs`** and **`**options`** with **real bold**.\n\n"
        "Pass `**kwargs` and `**options` literally.\n"
    )
    result = OfficeService().word.create_from_markdown(
        str(target), markdown, chat_prose=True
    )
    assert result["success"] is True
    document = docx.Document(str(target))

    bold_runs = next(
        p for p in document.paragraphs if p.text.startswith("Use ")
    )
    assert [(run.text, bool(run.bold)) for run in bold_runs.runs] == [
        ("Use ", False),
        ("**kwargs", True),
        (" and ", False),
        ("**options", True),
        (" with ", False),
        ("real bold", True),
        (".", False),
    ]

    literal = next(
        p for p in document.paragraphs if p.text.startswith("Pass ")
    )
    assert [(run.text, bool(run.bold)) for run in literal.runs] == [
        ("Pass **kwargs and **options literally.", False),
    ]


def test_chat_word_prose_fence_requires_matching_char_length_and_no_trailing(
    office_root,
):
    import docx

    from core.office_service import OfficeService

    target = office_root / "fences.docx"
    markdown = (
        "# Fences\n\n"
        "````python\n"
        "```\n"
        "~~~\n"
        "````not-a-close\n"
        "still code\n"
        "````\n\n"
        "After **bold** text.\n"
    )
    result = OfficeService().word.create_from_markdown(
        str(target), markdown, chat_prose=True
    )
    assert result["success"] is True
    document = docx.Document(str(target))

    assert [p.text for p in document.paragraphs if p.text in (
        "```", "~~~", "````not-a-close", "still code"
    )] == ["```", "~~~", "````not-a-close", "still code"]
    after = next(
        p for p in document.paragraphs if p.text.startswith("After ")
    )
    assert [(run.text, bool(run.bold)) for run in after.runs] == [
        ("After ", False),
        ("bold", True),
        (" text.", False),
    ]


def test_chat_word_prose_caps_heading_title_but_keeps_full_heading(office_root):
    import docx

    from core.office_service import OfficeService

    long_heading = "Repair " + ("checklist " * 40) + "end"
    assert len(long_heading) > 255
    target = office_root / "long-heading.docx"
    markdown = f"# {long_heading}\n\nBody text.\n"
    result = OfficeService().word.create_from_markdown(
        str(target), markdown, chat_prose=True
    )
    assert result["success"] is True
    document = docx.Document(str(target))

    headings = [
        p.text for p in document.paragraphs
        if p.style.name.startswith("Heading") or p.style.name == "Title"
    ]
    assert headings == [long_heading]
    assert document.core_properties.title == long_heading[:255]
    assert len(document.core_properties.title) <= 255
