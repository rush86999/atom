"""Verify quoted selling terms against a real catalog read and both deliverables."""
import hashlib
from pathlib import Path

import pandas as pd
import pytest

from tests import test_assignment_routes as routes

route_env = routes.route_env


@pytest.mark.parametrize("unit,pack,basis,allowed", [
    ("each", 1, "Contract", True), ("case", 1, "contract", False),
    ("each", 12, "contract", False), ("each", 1, "list", False),
])
def test_quote_draft_requires_consistent_selling_terms(
        route_env, tmp_path, monkeypatch, unit, pack, basis, allowed):
    entry = routes._scotch_catalog(route_env, tmp_path, monkeypatch)
    path = Path(entry.parquet_path)
    frame = pd.read_parquet(path)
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
