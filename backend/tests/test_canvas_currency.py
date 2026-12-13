import pytest

from tests.test_canvas_capability_service import db, canvas, user, _manifest
from core.canvas_capability_service import (
    bind_dataset,
    set_manifest,
    calculate_operation,
    CapabilityError,
)


def test_precision(db, canvas, user):
    cfg = _manifest()
    cfg["data_binding"]["currency_field"] = "Currency"
    set_manifest(db, canvas, user, cfg)
    bind_dataset(
        db,
        canvas,
        user,
        ["Ref", "Amount", "Currency", "Status"],
        [["A", 10.004, "USD", "Open"], ["B", 10.004, "USD", "Open"]],
        source={"file_name": "energy.csv"},
    )
    res = calculate_operation(db, canvas, user, "sum Amount for Open rows")
    assert res["total_values"] == {"USD": "20.01"}
    assert [r["value"] for r in res["rows"]] == ["10.004", "10.004"]


def test_mixed_currency_buckets_with_open_filter(db, canvas, user):
    cfg = _manifest()
    cfg["data_binding"]["currency_field"] = "Currency"
    set_manifest(db, canvas, user, cfg)
    bind_dataset(
        db,
        canvas,
        user,
        ["Ref", "Amount", "Currency", "Status"],
        [
            ["CAD-1", 5.005, "CAD", "Open"],
            ["USD-1", 10.004, "USD", "Open"],
            ["CAD-2", 7.777, "CAD", "Open"],
            ["USD-2", 1.111, "USD", "Closed"],
        ],
        source={"file_name": "energy.csv"},
    )
    res = calculate_operation(db, canvas, user, "sum Amount for Open rows")
    assert res["total_values"] == {"CAD": "12.78", "USD": "10.00"}
    assert res["selected_count"] == 3
    assert res["source_row_count"] == 4
    assert res["not_selected_count"] == 1


def test_rows_keep_ids_and_sheet_rows(db, canvas, user):
    cfg = _manifest()
    cfg["data_binding"]["currency_field"] = "Currency"
    set_manifest(db, canvas, user, cfg)
    bind_dataset(
        db,
        canvas,
        user,
        ["Ref", "Amount", "Currency", "Status"],
        [
            ["R-1", 10.004, "USD", "Open"],
            ["R-2", 20.006, "USD", "Open"],
            ["R-3", 9.999, "CAD", "Closed"],
        ],
        source={"file_name": "energy.csv"},
    )
    res = calculate_operation(db, canvas, user, "sum Amount for Open rows")
    assert len(res["rows"]) == 2
    assert {r["identity"] for r in res["rows"]} == {"R-1", "R-2"}
    assert {int(r["row"]) for r in res["rows"]} == {2, 3}


def test_missing_mapped_currency_rejected_for_sum(db, canvas, user):
    cfg = _manifest()
    cfg["data_binding"]["currency_field"] = "Currency"
    set_manifest(db, canvas, user, cfg)
    bind_dataset(
        db,
        canvas,
        user,
        ["Ref", "Amount", "Status"],
        [["A", 10.0, "Open"], ["B", 20.0, "Open"]],
        source={"file_name": "energy.csv"},
    )
    with pytest.raises(CapabilityError) as exc:
        calculate_operation(db, canvas, user, "sum Amount for Open rows")
    assert exc.value.code == "missing_currency_field"
    assert "Currency" in str(exc.value)


def test_copy_retains_currency_mapping(db, canvas, user):
    from core.canvas_capability_service import sanitize_capability_copy

    cfg = _manifest()
    cfg["data_binding"]["currency_field"] = "Currency"
    set_manifest(db, canvas, user, cfg)
    bind_dataset(
        db,
        canvas,
        user,
        ["Ref", "Amount", "Currency", "Status"],
        [["A", 10.004, "USD", "Open"], ["B", 20.006, "USD", "Open"]],
        source={"file_name": "energy.csv"},
    )
    copied = sanitize_capability_copy(canvas.content, "canvas_copy_9")
    assert copied["capability_manifest"]["data_binding"]["currency_field"] == "Currency"
