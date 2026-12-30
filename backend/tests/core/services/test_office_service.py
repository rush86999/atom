"""
Unit Tests for Office Automation Service

Validates Excel, Word, and PowerPoint reading/writing/rendering.
"""

import os
import tempfile
import pytest
from pathlib import Path
from core.office_service import OfficeService


@pytest.fixture
def temp_dir(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        # Office operations are confined to ATOM_OFFICE_DIR (path-traversal
        # containment) — allow the test's temp directory.
        monkeypatch.setenv("ATOM_OFFICE_DIR", tmp)
        yield tmp


def test_excel_write_and_read(temp_dir):
    service = OfficeService()
    file_path = os.path.join(temp_dir, "test.xlsx")

    # Excel write
    write_res = service.excel.write_cell(
        file_path=file_path,
        cell_path="/Sheet1/A1",
        value=42
    )
    assert write_res["success"] is True
    assert write_res["coordinate"] == "A1"
    assert write_res["sheet_name"] == "Sheet1"

    # Excel read
    read_res = service.excel.read_range(
        file_path=file_path,
        cell_path="/Sheet1/A1"
    )
    assert read_res["success"] is True
    assert read_res["value"] == 42
    assert read_res["cell_type"] == "text"


def test_word_write_and_read(temp_dir):
    service = OfficeService()
    file_path = os.path.join(temp_dir, "test.docx")

    # Word modify (append)
    modify_res = service.word.modify_document(
        file_path=file_path,
        action="append",
        content="Hello world"
    )
    assert modify_res["success"] is True

    # Word read
    read_res = service.word.read_document(file_path)
    assert read_res["success"] is True
    assert len(read_res["paragraphs"]) == 1
    assert read_res["paragraphs"][0]["text"] == "Hello world"


def test_renderer_html(temp_dir):
    service = OfficeService()
    file_path = os.path.join(temp_dir, "test.docx")

    # Preseed with paragraph
    service.word.modify_document(
        file_path=file_path,
        action="append",
        content="Test HTML render content"
    )

    # Render HTML (uses mammoth)
    render_res = service.renderer.render_to_html(file_path)
    assert render_res["success"] is True, f"Error was: {render_res.get('error')}"
    assert "office-word-preview" in render_res["html"]


def test_word_literal_evidence_checks_rendered_text_before_column_filtering(temp_dir):
    service = OfficeService()
    withheld = "Bluebird-Quartz-7341"
    markdown = (
        "| Vendor | Contact | Internal notes |\n"
        "| --- | --- | --- |\n"
        f"| Acme Ltd | ada@example.test | {withheld} |\n"
    )
    spec = {
        "table_columns": ["Vendor", "Contact"],
        "prohibited_terms": [withheld],
    }

    # Ordinary Markdown teaching may filter the withheld column out.
    ordinary_path = os.path.join(temp_dir, "ordinary.docx")
    ordinary = service.word.create_from_markdown(
        ordinary_path, markdown, format_spec=spec)
    assert ordinary["success"] is True
    assert not any(
        item["code"] == "prohibited_internal_information"
        for item in ordinary["teaching_findings"]
    )
    read = service.word.read_document(ordinary_path)
    assert read["success"] is True
    rendered = "\n".join(
        [paragraph["text"] for paragraph in read["paragraphs"]]
        + [
            cell
            for table in read["tables"]
            for row in table["rows"]
            for cell in row
        ]
    )
    assert withheld not in rendered

    # Literal evidence renders the original table, so the term must be caught.
    literal_path = os.path.join(temp_dir, "literal.docx")
    literal = service.word.create_from_markdown(
        literal_path, markdown, format_spec=spec, literal_evidence=True)
    assert literal["success"] is False
    assert literal["error"] == "Prohibited internal information in document"
    assert any(
        item["code"] == "prohibited_internal_information"
        and item["detail"] == withheld
        for item in literal["teaching_findings"]
    )
    assert not os.path.exists(literal_path)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"title": "Review Bluebird-Quartz-7341"},
        {"sources": ["Memo Bluebird-Quartz-7341"]},
    ],
)
def test_word_literal_evidence_checks_title_and_sources(temp_dir, kwargs):
    service = OfficeService()
    withheld = "Bluebird-Quartz-7341"
    file_path = os.path.join(temp_dir, "literal.docx")
    result = service.word.create_from_markdown(
        file_path,
        "Clean passage.",
        format_spec={"prohibited_terms": [withheld]},
        literal_evidence=True,
        **kwargs,
    )
    assert result["success"] is False
    assert result["error"] == "Prohibited internal information in document"
    assert any(
        item["code"] == "prohibited_internal_information"
        and item["detail"] == withheld
        for item in result["teaching_findings"]
    )
    assert not os.path.exists(file_path)


def test_word_literal_evidence_renders_title_sources_and_crlf_body(temp_dir):
    service = OfficeService()
    file_path = os.path.join(temp_dir, "literal.docx")
    result = service.word.create_from_markdown(
        file_path,
        "Line one.\r\nLine two.",
        title="Evidence caption",
        sources=["https://example.test/source"],
        format_spec={"prohibited_terms": ["Bluebird-Quartz-7341"]},
        literal_evidence=True,
    )
    assert result["success"] is True
    read = service.word.read_document(file_path)
    assert read["success"] is True
    assert [paragraph["text"] for paragraph in read["paragraphs"]] == [
        "Evidence caption",
        "Line one.\nLine two.",
        "Sources",
        "https://example.test/source",
    ]
