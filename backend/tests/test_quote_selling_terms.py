"""Verify quoted selling terms against a real catalog read and both deliverables."""
import hashlib
import io
from pathlib import Path

import pandas as pd
import pytest

from tests import test_assignment_routes as routes

route_env = routes.route_env


@pytest.mark.parametrize("unit,pack,basis,allowed,header,first,second,ext", [
    ("each", 1, "Contract", True, None, None, None, None),
    ("case", 1, "contract", False, None, None, None, None),
    ("each", 12, "contract", False, None, None, None, None),
    ("each", 1, "list", False, None, None, None, None),
    ("each", 1, "contract", False, "Unit", "each", "case", "csv"),
    ("each", 1, "contract", False, "Unit", "each", "case", "xlsx"),
    ("each", 1, "contract", False, "Price Status", "active", "expired", "csv"),
    ("each", 1, "contract", False, "Price Status", "active", "expired", "xlsx"),
    ("each", 1, "contract", False, "Price Valid Until", "2099-01-01",
     "2000-01-01", "csv"),
    ("each", 1, "contract", False, "Price Valid Until", "2099-01-01",
     "2000-01-01", "xlsx"),
    ("each", 1, "contract", False, "Pack Size", 1, 12, "csv"),
    ("each", 1, "contract", False, "Pack Size", 1, 12, "xlsx"),
    ("each", 1, "contract", False, "Price Basis", "contract", "list", "csv"),
    ("each", 1, "contract", False, "Price Basis", "contract", "list", "xlsx"),
    ("each", 1, "contract", True, "Unit", "each", "each", "csv"),
    ("each", 1, "contract", True, "Unit", "each", "each", "xlsx"),
    ("each", 1, "contract", True, "Unit_2", "case", None, "csv"),
    ("each", 1, "contract", True, "Unit_2", "case", None, "xlsx"),
])
def test_quote_draft_requires_consistent_selling_terms(
        route_env, tmp_path, monkeypatch, unit, pack, basis, allowed,
        header, first, second, ext):
    entry = routes._scotch_catalog(route_env, tmp_path, monkeypatch)
    path = Path(entry.parquet_path)
    frame = pd.read_parquet(path)
    if ext:
        frame = frame.drop(columns=["__sheet_row"])
        frame.insert(len(frame.columns), header, first, allow_duplicates=True)
        if second is not None:
            frame.insert(
                len(frame.columns), header, second, allow_duplicates=True)
        buffer = io.BytesIO()
        if ext == "xlsx":
            frame.to_excel(buffer, index=False)
        else:
            frame.to_csv(buffer, index=False)
        from core.sheet_dataset_service import _extract_sheet_frames
        frame = _extract_sheet_frames(
            buffer.getvalue(), ext, "file." + ext)[0][1]
    else:
        frame["Unit"] = [unit, "case", "each"]
        frame["Pack Size"] = [pack, 24, 1]
        frame["Price Basis"] = [basis, "list", "list"]
    frame.to_parquet(path, index=False)
    entry.columns_json = {**entry.columns_json, "columns": [
        {"name": key, "samples": frame[key].tolist()} for key in frame.columns]}
    entry.column_count = len(frame.columns)
    entry.content_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    route_env["db"].commit()
    client = route_env["client"]
    response = client.post("/api/assignments", json={
        "objective": "Quote two SC-1 items at the contract price and draft a reply",
        "agent_id": routes._teaching_agent(route_env, "Quote analyst", "Arial", "reviewer"),
        "idempotency_key": "test-selling-terms",
        "sources": [{"kind": "workbook", "dataset_name": entry.dataset_name,
                     "sheet": entry.entity_name}],
        "calculation": {
            "line_items": [{"item_id": "SC-1", "quantity": 2, "unit": "each",
                            "price_basis": "contract", "pack_size": 1, "currency": "USD"}],
            "price_lookup": {"item_column": "Item Number", "price_column": "Unit Price",
                             "currency_column": "Currency"},
            "currency": "USD", "freight": "0", "tax": {"basis": "none"}},
        "deliverables": [{"kind": "document", "description": "Quote"},
                         {"kind": "email_draft", "description": "Reply for review",
                          "subject": "Your quote", "reply_from_total": True}],
        "task_context": {"audience": "reviewer"}})
    assert response.status_code in (200, 201), response.text
    run_id = response.json()["run_id"]
    detail = client.get(f"/api/assignments/{run_id}").json()
    plan = detail["assignment"]
    assert route_env["calls"]["send"] == 0
    assert len(plan["deliverables"]) == 2
    files = {d["kind"]: client.get(
        f"/api/assignments/{run_id}/deliverables/{d['deliverable_id']}/download")
        for d in plan["deliverables"]}
    assert set(files) == {"email_draft", "document"}
    if allowed:
        assert all(f.status_code == 200 for f in files.values())
        assert "20.00 USD" in files["email_draft"].text
        assert plan["status"] == "completed", detail.get("open_gaps")
        assert all(d["status"] == "applied" for d in plan["deliverables"])
    else:
        assert [f.status_code for f in files.values()] == [404, 404]
        assert plan["status"] == "waiting", plan["status"]
        assert any(q["concept"] == "verified_price_lookup" for q in detail["open_gaps"])
        assert all(d["status"] == "pending" for d in plan["deliverables"])


def _unit_mismatch_question(
        route_env, tmp_path, monkeypatch, unit, idempotency_key):
    entry = routes._scotch_catalog(route_env, tmp_path, monkeypatch)
    path = Path(entry.parquet_path)
    frame = pd.read_parquet(path)
    frame["Unit"] = [unit, "case", "each"]
    frame["Pack Size"] = [1, 24, 1]
    frame["Price Basis"] = ["contract", "list", "list"]
    frame.to_parquet(path, index=False)
    entry.columns_json = {**entry.columns_json, "columns": [
        {"name": key, "samples": frame[key].tolist()} for key in frame.columns]}
    entry.column_count = len(frame.columns)
    entry.content_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    route_env["db"].commit()
    response = route_env["client"].post("/api/assignments", json={
        "objective": "Quote two SC-1 items at the contract price and draft a reply",
        "agent_id": routes._teaching_agent(route_env, "Quote analyst", "Arial", "reviewer"),
        "idempotency_key": idempotency_key,
        "sources": [{"kind": "workbook", "dataset_name": entry.dataset_name,
                     "sheet": entry.entity_name}],
        "calculation": {
            "line_items": [{"item_id": "SC-1", "quantity": 2, "unit": "each",
                            "price_basis": "contract", "pack_size": 1, "currency": "USD"}],
            "price_lookup": {"item_column": "Item Number", "price_column": "Unit Price",
                             "currency_column": "Currency"},
            "currency": "USD", "freight": "0", "tax": {"basis": "none"}},
        "deliverables": [{"kind": "document", "description": "Quote"},
                         {"kind": "email_draft", "description": "Reply for review",
                          "subject": "Your quote", "reply_from_total": True}],
        "task_context": {"audience": "reviewer"}})
    assert response.status_code in (200, 201), response.text
    detail = route_env["client"].get(
        f"/api/assignments/{response.json()['run_id']}").json()
    return next(
        gap["question"] for gap in detail["open_gaps"]
        if gap["concept"] == "verified_price_lookup")


def test_quote_unit_mismatch_question_compares_sheet_and_requested(
        route_env, tmp_path, monkeypatch):
    question = _unit_mismatch_question(
        route_env, tmp_path, monkeypatch, "case", "test-unit-question-safe")
    assert "sheet unit is 'case'" in question
    assert "requested unit is 'each'" in question
    assert "quote using the sheet unit" in question


@pytest.mark.parametrize("unit", ["case's", "a" * 17])
def test_quote_unit_mismatch_question_omits_unsafe_or_long_values(
        route_env, tmp_path, monkeypatch, unit):
    question = _unit_mismatch_question(
        route_env, tmp_path, monkeypatch, unit,
        f"test-unit-question-unsafe-{len(unit)}")
    assert unit not in question
    assert "sheet unit is" not in question
