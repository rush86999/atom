import pytest
import docx
from docx.oxml.ns import qn
from docx.shared import Pt

from core.office_service import OfficeService


@pytest.fixture()
def office_root(tmp_path, monkeypatch):
    root = tmp_path / "office"
    root.mkdir()
    monkeypatch.setenv("ATOM_OFFICE_DIR", str(root))
    return root


HEADERS = ["Ref", "Description", "Qty", "Unit", "Rate", "Disc", "Tax", "Total"]


def _write(office_root, name, row, format_spec=None):
    lines = [
        "| " + " | ".join(HEADERS) + " |",
        "|" + "|".join(["---"] * len(HEADERS)) + "|",
        "| " + " | ".join(row) + " |",
    ]
    path = office_root / name
    result = OfficeService().word.create_from_markdown(
        str(path), "\n".join(lines), format_spec=format_spec
    )
    assert result["success"] is True
    return docx.Document(str(path))


def _widths(doc):
    grid = doc.tables[0]._tbl.find(qn("w:tblGrid"))
    return [int(c.get(qn("w:w"))) * 635 for c in grid.findall(qn("w:gridCol"))]


def _runs(doc):
    cells = [c for t in doc.tables for r in t.rows for c in r.cells]
    return [run for c in cells for p in c.paragraphs for run in p.runs]


def test_eight_column_table_fits_and_preserves_text(office_root):
    row = [
        "Q-1",
        "Design & install custom display fixtures",
        "2",
        "lot",
        "1250.00",
        "5%",
        "8.25%",
        "2436.25",
    ]
    doc = _write(office_root, "wide.docx", row)
    table = doc.tables[0]
    assert len(table.columns) == 8
    assert [[cell.text for cell in r.cells] for r in table.rows] == [HEADERS, row]
    grid = [
        int(c.get(qn("w:w")))
        for c in table._tbl.find(qn("w:tblGrid")).findall(qn("w:gridCol"))
    ]
    cells = [
        int(cell._tc.find(qn("w:tcPr")).find(qn("w:tcW")).get(qn("w:w")))
        for cell in table.rows[0].cells
    ]
    assert grid == cells and grid[1] > grid[2]
    section = doc.sections[-1]
    available = section.page_width - section.left_margin - section.right_margin
    assert sum(grid) * 635 <= available
    assert sum(grid) * 635 > available - 635 * 8
    layout = table._tbl.tblPr.find(qn("w:tblLayout"))
    assert layout is not None and layout.get(qn("w:type")) == "fixed"
    tr_pr = table.rows[0]._tr.find(qn("w:trPr"))
    assert tr_pr is not None and tr_pr.find(qn("w:tblHeader")) is not None
    tc_pr = table.rows[0].cells[0]._tc.find(qn("w:tcPr"))
    assert tc_pr.find(qn("w:shd")).get(qn("w:fill")) == "D9EAF7"
    assert all(run.bold for c in table.rows[0].cells for run in c.paragraphs[0].runs)


def test_column_widths_follow_content_and_cap_long_cells(office_root):
    base = ["Q-1", "Short", "2", "lot", "1", "0", "0", "1"]
    longer, huge = base[:], base[:]
    longer[1] = "A much longer description that should widen this column"
    huge[1] = "X" * 200
    short_doc = _write(office_root, "short.docx", base)
    long_doc = _write(office_root, "long.docx", longer)
    huge_doc = _write(office_root, "huge.docx", huge)
    short_w, long_w, huge_w = map(_widths, (short_doc, long_doc, huge_doc))
    assert long_w[1] > short_w[1] and long_w[1] == max(long_w)
    assert huge_w[1] == long_w[1] and sum(long_w) == sum(short_w)


def test_wide_table_defaults_to_9pt_and_honors_user_font(office_root):
    row = ["Q-1", "Install fixtures", "2", "lot", "10.00", "0%", "5%", "21.00"]
    default_runs = _runs(_write(office_root, "default.docx", row))
    assert default_runs and all(run.font.size == Pt(9) for run in default_runs)
    custom = _write(
        office_root, "custom.docx", row, {"font_name": "Courier New", "font_size": 10.5}
    )
    custom_runs = _runs(custom)
    assert custom.styles["Normal"].font.name == "Courier New"
    assert custom_runs and all(run.font.size == Pt(10.5) for run in custom_runs)
