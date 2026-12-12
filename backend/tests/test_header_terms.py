"""Regressions for shared header-label detection."""

from io import BytesIO

import pandas as pd
from openpyxl import Workbook

from core.header_terms import has_header_label
from core.sheet_dataset_service import _frame_with_inferred_headers
from core.workbook_read_artifact import _infer_header_map
from core.sheet_dataset_service import _xlsx_raw_grid_frames


def _worksheet_rows(rows):
    workbook = Workbook()
    worksheet = workbook.active
    for row in rows:
        worksheet.append(list(row))
    return list(worksheet.iter_rows())


def test_has_header_label_matches_whole_tokens_only():
    assert not has_header_label(["Spring guide", "Ready"])
    assert not has_header_label(["candidate", "separate"])
    assert not has_header_label(["statement", "massive"])

    assert has_header_label(["Unit Price"])
    assert has_header_label(["Item_ID"])
    assert has_header_label(["Weight kg"])


def test_has_header_label_uses_extended_vocabulary_only_when_requested():
    assert not has_header_label(["Campaign State"])
    assert has_header_label(["Campaign State"], extended=True)

    assert not has_header_label(["Supplier"])
    assert has_header_label(["Supplier"], extended=True)


def test_frame_with_inferred_headers_keeps_embedded_term_rows_as_data():
    df = pd.DataFrame(
        [
            ["Article", "Stage"],
            ["Spring guide", "Ready"],
            ["Field notes", "Editing"],
            ["Interview", "Ready"],
            ["candidate", "separate"],
            ["statement", "massive"],
        ]
    )

    frame = _frame_with_inferred_headers(df)

    assert frame.attrs["_atom_header_rows"] == [1]
    assert len(frame) == 5
    assert str(frame.iloc[0, 0]) == "Spring guide"
    assert str(frame.iloc[0, 1]) == "Ready"
    assert str(frame.iloc[-1, 0]) == "statement"


def test_frame_with_inferred_headers_combines_genuine_two_row_header():
    df = pd.DataFrame(
        [
            ["Inventory", "Commercial", None],
            ["Item", "Quantity", "Weight kg"],
            ["A-1", 12, 4.5],
        ]
    )

    frame = _frame_with_inferred_headers(df)

    assert frame.attrs["_atom_header_rows"] == [1, 2]
    assert len(frame) == 1
    row = [str(value) for value in frame.iloc[0].tolist()]
    assert "A-1" in row
    assert "12" in row or "12.0" in row
    assert "4.5" in row

    header_blob = " ".join(str(column) for column in frame.columns).casefold()
    for label in ("inventory", "item", "commercial", "quantity", "weight", "kg"):
        assert label in header_blob


def test_infer_header_map_keeps_embedded_term_rows_as_data():
    rows = _worksheet_rows(
        [
            ("Article", "Stage"),
            ("Spring guide", "Ready"),
            ("Field notes", "Editing"),
            ("Interview", "Ready"),
            ("candidate", "separate"),
            ("statement", "massive"),
        ]
    )

    header_map, header_rows = _infer_header_map(rows)

    assert header_rows == [1]
    assert header_map == {1: "Article", 2: "Stage"}


def test_infer_header_map_combines_genuine_two_row_header():
    rows = _worksheet_rows(
        [
            ("Inventory", "Commercial", None),
            ("Item", "Quantity", "Weight kg"),
            ("A-1", 12, 4.5),
        ]
    )

    header_map, header_rows = _infer_header_map(rows)

    assert header_rows == [1, 2]
    assert header_map == {
        1: "Inventory Item",
        2: "Commercial Quantity",
        3: "Weight kg",
    }


def test_xlsx_raw_grid_frames_headers_rows_and_sheet_row():
    wb = Workbook()
    ws = wb.active
    ws.append(["Article", "Stage"])
    ws.append(["Spring guide", "Ready"])
    ws.append(["Field notes", "Editing"])
    ws.append(["Interview", "Ready"])
    content = BytesIO()
    wb.save(content)

    frames = _xlsx_raw_grid_frames(content.getvalue())

    _, df = frames[0]
    assert list(df.columns[:2]) == ["Article", "Stage"]
    assert df[["Article", "Stage"]].values.tolist() == [
        ["Spring guide", "Ready"],
        ["Field notes", "Editing"],
        ["Interview", "Ready"],
    ]
    assert df["__sheet_row"].tolist() == [2, 3, 4]
