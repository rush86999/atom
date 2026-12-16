"""Verify quoted selling terms against a real catalog read and both deliverables."""
import hashlib
import io
from pathlib import Path

import pandas as pd
import pytest

from core import assignment_executor, quote_rows
from tests import test_assignment_routes as routes

route_env = routes.route_env

_MAPPED_PRICE_HEADERS = (
    "Domestic Landed Cost",
    "Canadian Landed Cost",
    "Canadian Vendor Cost",
    "Canadian Unit Cost",
    "Canadian Profit Margin",
    "Canadian List Price",
    "Cost Plus Selling Price",
    "Approved Selling Column",
    "Unit Cost",
    "Purchase Price",
    "Unit Cost (USD)",
    "Purchase Price USD",
    "Purchase Rate",
    "Last Purchase Price",
    "Vendor Price",
    "Selling Price",
    "USD Line Total",
    "Quantity (USD)",
    "Unit Price (CAD)",
    "EUR Unit Price",
    "Price USD/CAD",
    "Unit Price (USD)",
    "Purchase Unit Price",
    "Last Purchase Cost",
    "Cost per Unit",
    "Vendor Unit Cost",
    "Supplier Unit Price",
    "Average Cost",
)
_COST_PRICE_HEADERS = (
    "Unit Cost",
    "Purchase Price",
    "Unit Cost (USD)",
    "Purchase Price USD",
    "Purchase Rate",
    "Last Purchase Price",
    "Vendor Price",
    "USD Line Total",
    "Quantity (USD)",
    "Purchase Unit Price",
    "Last Purchase Cost",
    "Cost per Unit",
    "Vendor Unit Cost",
    "Supplier Unit Price",
    "Average Cost",
    "Domestic Landed Cost",
    "Canadian Landed Cost",
    "Domestic Cost",
    "Canadian Vendor Cost",
    "Canadian Unit Cost",
    "Profit Margin",
    "Canadian Profit Margin",
)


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
    ("each", 1, "contract", False, "Domestic Landed Cost", "10.00",
     None, "csv"),
    ("each", 1, "contract", False, "Canadian Landed Cost", "10.00",
     None, "csv"),
    ("each", 1, "contract", False, "Canadian Vendor Cost", "10.00",
     None, "csv"),
    ("each", 1, "contract", False, "Canadian Unit Cost", "10.00",
     None, "csv"),
    ("each", 1, "contract", False, "Canadian Profit Margin", "10.00",
     None, "csv"),
    ("each", 1, "contract", True, "Canadian List Price", "10.00",
     None, "csv"),
    ("each", 1, "contract", True, "Cost Plus Selling Price", "10.00",
     None, "csv"),
    ("each", 1, "contract", True, "Approved Selling Column", "10.00",
     None, "csv"),
    ("each", 1, "contract", False, "Pack Size", 1, 12, "xlsx"),
    ("each", 1, "contract", False, "Price Basis", "contract", "list", "csv"),
    ("each", 1, "contract", False, "Price Basis", "contract", "list", "xlsx"),
    ("each", 1, "contract", True, "Unit", "each", "each", "csv"),
    ("each", 1, "contract", True, "Unit", "each", "each", "xlsx"),
    ("each", 1, "contract", True, "Unit_2", "case", None, "csv"),
    ("each", 1, "contract", True, "Unit_2", "case", None, "xlsx"),
    ("each", 1, "contract", False, "Unit Price", 99, None, "csv"),
    ("each", 1, "contract", False, "Unit Price", 99, None, "xlsx"),
    ("each", 1, "contract", False, "Currency", "CAD", None, "csv"),
    ("each", 1, "contract", False, "Currency", "CAD", None, "xlsx"),
    ("each", 1, "contract", False, "Item Number", "OTHER", None, "csv"),
    ("each", 1, "contract", False, "Item Number", "OTHER", None, "xlsx"),
    ("each", 1, "contract", True, "Unit Price", 10, None, "csv"),
    ("each", 1, "contract", True, "Unit Price", 10, None, "xlsx"),
    ("each", 1, "contract", True, "Currency", "USD", None, "csv"),
    ("each", 1, "contract", True, "Currency", "USD", None, "xlsx"),
    ("each", 1, "contract", True, "Item Number", "SC-1", None, "csv"),
    ("each", 1, "contract", True, "Item Number", "SC-1", None, "xlsx"),
    ("each", 1, "contract", False, "Item Number", "sc-1", None, "csv"),
    ("each", 1, "contract", True, "Currency", "usd", None, "csv"),
    ("each", 1, "contract", True, "Unit Price", 10, 10, "csv"),
    ("each", 1, "contract", True, "Unit Price", 10, 10, "xlsx"),
    # Explicit quantity eligibility terms constrain the requested quantity 2.
    ("each", 1, "contract", False, "Minimum Order Quantity", 10, None, "csv"),
    ("each", 1, "contract", False, "Minimum Order Quantity", 10, None, "xlsx"),
    ("each", 1, "contract", False, "MOQ", 3, None, "csv"),
    ("each", 1, "contract", False, "MOQ", 3, None, "xlsx"),
    ("each", 1, "contract", True, "Minimum Quantity", 2, None, "csv"),
    ("each", 1, "contract", True, "Minimum Quantity", 2, None, "xlsx"),
    ("each", 1, "contract", False, "Minimum Quantity", 3, None, "csv"),
    ("each", 1, "contract", False, "Minimum Quantity", 3, None, "xlsx"),
    ("each", 1, "contract", True, "Maximum Quantity", 2, None, "csv"),
    ("each", 1, "contract", True, "Maximum Quantity", 2, None, "xlsx"),
    ("each", 1, "contract", False, "Maximum Quantity", 1, None, "csv"),
    ("each", 1, "contract", False, "Maximum Quantity", 1, None, "xlsx"),
    ("each", 1, "contract", True, "Order Multiple", 2, None, "csv"),
    ("each", 1, "contract", True, "Order Multiple", 2, None, "xlsx"),
    ("each", 1, "contract", False, "Order Multiple", 3, None, "csv"),
    ("each", 1, "contract", False, "Order Multiple", 3, None, "xlsx"),
    ("each", 1, "contract", True, "Price Per Quantity", 1, None, "csv"),
    ("each", 1, "contract", True, "Price Per Quantity", 1, None, "xlsx"),
    ("each", 1, "contract", False, "Price Per Quantity", 100, None, "csv"),
    ("each", 1, "contract", False, "Price Per Quantity", 100, None, "xlsx"),
    # Duplicates must agree; ambiguous or non-positive values are refused.
    ("each", 1, "contract", True, "Minimum Quantity", 2, 2, "csv"),
    ("each", 1, "contract", True, "Minimum Quantity", 2, 2, "xlsx"),
    ("each", 1, "contract", False, "Minimum Quantity", 2, 3, "csv"),
    ("each", 1, "contract", False, "Minimum Quantity", 2, 3, "xlsx"),
    ("each", 1, "contract", False, "Minimum Quantity", "unknown", None, "csv"),
    ("each", 1, "contract", False, "Minimum Quantity", "unknown", None, "xlsx"),
    ("each", 1, "contract", False, "Minimum Quantity", True, None, "csv"),
    ("each", 1, "contract", False, "Minimum Quantity", True, None, "xlsx"),
    # Generic quantity or stock fields are not selling-term constraints.
    ("each", 1, "contract", True, "Stock Level", 0, None, "csv"),
    ("each", 1, "contract", True, "Stock Level", 0, None, "xlsx"),
    ("each", 1, "contract", True, "Quantity", 99, None, "csv"),
    ("each", 1, "contract", True, "Quantity", 99, None, "xlsx"),
    # Cost-looking headers are numeric but not verified selling prices.
    ("each", 1, "contract", False, "Unit Cost", 6.25, None, "csv"),
    ("each", 1, "contract", False, "Unit Cost", 6.25, None, "xlsx"),
    ("each", 1, "contract", False, "Purchase Price", 6.25, None, "csv"),
    ("each", 1, "contract", False, "Purchase Price", 6.25, None, "xlsx"),
    ("each", 1, "contract", False, "Unit Cost (USD)", 6.25, None, "csv"),
    ("each", 1, "contract", False, "Unit Cost (USD)", 6.25, None, "xlsx"),
    ("each", 1, "contract", False, "Purchase Price USD", 6.25, None, "csv"),
    ("each", 1, "contract", False, "Purchase Price USD", 6.25, None, "xlsx"),
    ("each", 1, "contract", False, "USD Line Total", 12.5, None, "csv"),
    ("each", 1, "contract", False, "USD Line Total", 12.5, None, "xlsx"),
    ("each", 1, "contract", False, "Quantity (USD)", 99, None, "csv"),
    ("each", 1, "contract", False, "Quantity (USD)", 99, None, "xlsx"),
    # Explicit procurement price and rate aliases are not selling prices.
    ("each", 1, "contract", False, "Purchase Rate", 6.25, None, "csv"),
    ("each", 1, "contract", False, "Purchase Rate", 6.25, None, "xlsx"),
    ("each", 1, "contract", False, "Last Purchase Price", 6.25, None, "csv"),
    ("each", 1, "contract", False, "Last Purchase Price", 6.25, None, "xlsx"),
    ("each", 1, "contract", False, "Vendor Price", 6.25, None, "csv"),
    ("each", 1, "contract", False, "Vendor Price", 6.25, None, "xlsx"),
    # Additional procurement cost aliases are numeric but not selling prices.
    ("each", 1, "contract", False, "Purchase Unit Price", 6.25, None, "csv"),
    ("each", 1, "contract", False, "Purchase Unit Price", 6.25, None, "xlsx"),
    ("each", 1, "contract", False, "Last Purchase Cost", 6.25, None, "csv"),
    ("each", 1, "contract", False, "Last Purchase Cost", 6.25, None, "xlsx"),
    ("each", 1, "contract", False, "Cost per Unit", 6.25, None, "csv"),
    ("each", 1, "contract", False, "Cost per Unit", 6.25, None, "xlsx"),
    ("each", 1, "contract", False, "Vendor Unit Cost", 6.25, None, "csv"),
    ("each", 1, "contract", False, "Vendor Unit Cost", 6.25, None, "xlsx"),
    ("each", 1, "contract", False, "Supplier Unit Price", 6.25, None, "csv"),
    ("each", 1, "contract", False, "Supplier Unit Price", 6.25, None, "xlsx"),
    ("each", 1, "contract", False, "Average Cost", 6.25, None, "csv"),
    ("each", 1, "contract", False, "Average Cost", 6.25, None, "xlsx"),
    # A plain selling price remains eligible.
    ("each", 1, "contract", True, "Selling Price", 10, None, "csv"),
    ("each", 1, "contract", True, "Selling Price", 10, None, "xlsx"),
    # Currency-labelled selling prices are eligible but conflict with USD.
    ("each", 1, "contract", False, "Unit Price (CAD)", 10, None, "csv"),
    ("each", 1, "contract", False, "Unit Price (CAD)", 10, None, "xlsx"),
    ("each", 1, "contract", False, "EUR Unit Price", 10, None, "csv"),
    ("each", 1, "contract", False, "EUR Unit Price", 10, None, "xlsx"),
    ("each", 1, "contract", False, "Price USD/CAD", 10, None, "csv"),
    ("each", 1, "contract", False, "Price USD/CAD", 10, None, "xlsx"),
    ("each", 1, "contract", True, "Unit Price (USD)", 10, None, "csv"),
    ("each", 1, "contract", True, "Unit Price (USD)", 10, None, "xlsx"),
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
    price_column = (
        header if header in _MAPPED_PRICE_HEADERS else "Unit Price")
    client = route_env["client"]
    if header in _MAPPED_PRICE_HEADERS:
        sources_response = client.get("/api/assignments/sources")
        assert sources_response.status_code == 200, sources_response.text
        sources_payload = sources_response.json()
        sources = (
            sources_payload.get("sources", sources_payload)
            if isinstance(sources_payload, dict) else sources_payload)
        if isinstance(sources, dict):
            sources = list(sources.values())
        source = next(
            item for item in sources
            if item.get("dataset_name") == entry.dataset_name)
        assert header in source["numeric_columns"]
        if header in _COST_PRICE_HEADERS:
            assert header not in source["quote_price_columns"]
        else:
            assert header in source["quote_price_columns"]
        assert "Unit Price" in source["quote_price_columns"]
    response = client.post("/api/assignments", json={
        "objective": "Quote two SC-1 items at the contract price and draft a reply",
        "agent_id": routes._teaching_agent(route_env, "Quote analyst", "Arial", "reviewer"),
        "idempotency_key": "test-selling-terms",
        "sources": [{"kind": "workbook", "dataset_name": entry.dataset_name,
                     "sheet": entry.entity_name}],
        "calculation": {
            "line_items": [{"item_id": "SC-1", "quantity": 2, "unit": "each",
                            "price_basis": "contract", "pack_size": 1, "currency": "USD"}],
            "price_lookup": {"item_column": "Item Number", "price_column": price_column,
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
        if header in ("Minimum Order Quantity", "MOQ", "Minimum Quantity"):
            gap = next(q for q in detail["open_gaps"]
                       if q["concept"] == "verified_price_lookup")
            question_id = gap["question_id"]
            rejected = client.post(
                f"/api/assignments/{run_id}/gaps/{question_id}/resolve",
                json={"resolution": "Use 10 units at 1 USD", "evidence": ""})
            assert rejected.status_code == 409, rejected.text
            assert "original price sheet" in rejected.text
            assert "new quote" in rejected.text
            after = client.get(f"/api/assignments/{run_id}").json()
            assert after["assignment"]["status"] == "waiting"
            remaining = [q for q in after["open_gaps"]
                         if q["concept"] == "verified_price_lookup"]
            assert len(remaining) == 1
            assert remaining[0]["question_id"] == question_id
            assert all(d["status"] == "pending"
                       for d in after["assignment"]["deliverables"])
            assert route_env["calls"]["send"] == 0
            for deliverable in after["assignment"]["deliverables"]:
                download = client.get(
                    f"/api/assignments/{run_id}/deliverables/"
                    f"{deliverable['deliverable_id']}/download")
                assert download.status_code == 404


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


_ARBITRARY_MAPPING = {
    "item_column": "SKU Code",
    "price_column": "Net Price",
    "currency_column": "Money",
}


def _run_arbitrary_mapped_duplicate(
        route_env, tmp_path, monkeypatch, header, first, second, ext,
        allowed, use_suffix, idempotency_key):
    entry = routes._scotch_catalog(route_env, tmp_path, monkeypatch)
    path = Path(entry.parquet_path)
    frame = pd.read_parquet(path)
    frame = frame.drop(columns=["__sheet_row"]).rename(columns={
        "Item Number": _ARBITRARY_MAPPING["item_column"],
        "Unit Price": _ARBITRARY_MAPPING["price_column"],
        "Currency": _ARBITRARY_MAPPING["currency_column"],
    })
    item_column = _ARBITRARY_MAPPING["item_column"]
    original_items = frame[item_column].tolist()
    sku_matching = header == item_column and first in original_items
    sku_conflict_suffix = (
        header == item_column and use_suffix and not sku_matching)
    if sku_matching:
        repeated = list(original_items)
    elif sku_conflict_suffix:
        repeated = list(original_items)
        frame.loc[frame[item_column] == "SC-1", item_column] = first
    else:
        repeated = first
    frame.insert(len(frame.columns), header, repeated, allow_duplicates=True)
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

    mapping = dict(_ARBITRARY_MAPPING)
    if use_suffix:
        target = header + (".1" if ext == "csv" else "_2")
        assert target in frame.columns
        for key, value in list(mapping.items()):
            if value == header:
                mapping[key] = target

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
        "idempotency_key": idempotency_key,
        "sources": [{"kind": "workbook", "dataset_name": entry.dataset_name,
                     "sheet": entry.entity_name}],
        "calculation": {
            "line_items": [{"item_id": "SC-1", "quantity": 2, "unit": "each",
                            "price_basis": "contract", "pack_size": 1, "currency": "USD"}],
            "price_lookup": mapping,
            "currency": "USD", "freight": "0", "tax": {"basis": "none"}},
        "deliverables": [{"kind": "document", "description": "Quote"},
                         {"kind": "email_draft", "description": "Reply for review",
                          "subject": "Your quote", "reply_from_total": True}],
        "task_context": {"audience": "reviewer"}})
    assert response.status_code in (200, 201), response.text
    run_id = response.json()["run_id"]
    detail = client.get(f"/api/assignments/{run_id}").json()
    plan = detail["assignment"]
    files = {d["kind"]: client.get(
        f"/api/assignments/{run_id}/deliverables/{d['deliverable_id']}/download")
        for d in plan["deliverables"]}
    if allowed:
        assert all(f.status_code == 200 for f in files.values())
        assert "20.00 USD" in files["email_draft"].text
        assert plan["status"] == "completed", detail.get("open_gaps")
    else:
        assert [f.status_code for f in files.values()] == [404, 404]
        assert plan["status"] == "waiting", plan["status"]
        gap = next(q for q in detail["open_gaps"]
                   if q["concept"] == "verified_price_lookup")
        assert header in gap["reason"] or header in gap["question"]


@pytest.mark.parametrize("header,first,second,ext,allowed,use_suffix", [
    ("Net Price", 99, None, "csv", False, False),
    ("Net Price", 99, None, "xlsx", False, False),
    ("Money", "CAD", None, "csv", False, False),
    ("Money", "CAD", None, "xlsx", False, False),
    ("SKU Code", "OTHER", None, "csv", False, False),
    ("SKU Code", "OTHER", None, "xlsx", False, False),
    ("Net Price", "10.00", None, "csv", True, False),
    ("Money", "USD", None, "xlsx", True, False),
    ("SKU Code", "SC-1", None, "csv", True, False),
    ("SKU Code", "OTHER", None, "csv", False, True),
    ("SKU Code", "OTHER", None, "xlsx", False, True),
    ("Net Price", 99, None, "csv", False, True),
    ("Money", "CAD", None, "csv", False, True),
    ("Net Price", "10.00", None, "csv", True, True),
    ("Money", "USD", None, "csv", True, True),
    ("SKU Code", "SC-1", None, "csv", True, True),
    ("SKU Code", "SC-1", None, "xlsx", True, True),
])
def test_quote_duplicate_mapped_headers_support_arbitrary_labels(
        route_env, tmp_path, monkeypatch, header, first, second, ext,
        allowed, use_suffix):
    _run_arbitrary_mapped_duplicate(
        route_env, tmp_path, monkeypatch, header, first, second, ext,
        allowed, use_suffix,
        "test-arbitrary-mapped-{}-{}-{}-{}".format(
            header.replace(" ", "-"), first, ext, use_suffix))



def _columns_for(column):
    if column.endswith(".1"):
        return [column.rsplit(".", 1)[0], column]
    return [column]


@pytest.mark.parametrize("column", [
    "Cost.1",
    "Unit_Cost",
    "total",
    "quantity",
    "qty",
    "MOQ",
    "price per quantity",
    "internal cost",
    "landed cost",
    "margin",
    "freight",
    "discount",
    "Pack Size USD",
    "CAD MOQ",
    "Order Multiple (CAD)",
    "Unit Cost (USD).1",
    "Purchase Rate",
    "Last Purchase Price",
    "Vendor Price",
    "Purchase Unit Price",
    "Purchase Unit Price (USD)",
    "Purchase Unit Price.1",
    "Purchase Unit Cost",
    "Purchase Unit Rate",
    "Last Purchase Cost",
    "Last Purchase Cost (CAD)",
    "Last Purchase Cost.1",
    "Last Purchase Unit Cost",
    "Cost per Unit",
    "Cost per Unit (USD)",
    "Cost per Unit_2",
    "Vendor Unit Cost",
    "Vendor Unit Cost USD",
    "Vendor Unit Cost.1",
    "Vendor Unit Price",
    "Vendor Unit Rate",
    "Supplier Unit Price",
    "Supplier Unit Price (CAD)",
    "Supplier Unit Price.1",
    "Supplier Unit Cost",
    "Supplier Unit Rate",
    "Average Cost",
    "Average Cost (USD)",
    "Average Cost.1",
    "Average Unit Cost",
    "Vendor Cost per Unit",
    "Average Cost per Unit",
])
def test_is_quote_price_candidate_rejects_non_selling_columns(column):
    assert not quote_rows.is_quote_price_candidate(
        column, _columns_for(column))


@pytest.mark.parametrize("column", [
    "Customer Rate",
    "Average Unit Price",
    "Average Unit Rate",
    "Unit Price",
    "Selling Price",
    "Cost Plus Price",
    "Cost Plus Price (CAD)",
    "Cost Plus Price (USD)",
    "Cost Plus Price.1",
    "Customer Unit Price",
    "Customer Unit Price (USD)",
    "Customer Unit Price.1",
    "Customer USDOT Rate",
])
def test_is_quote_price_candidate_accepts_selling_price_columns(column):
    assert quote_rows.is_quote_price_candidate(column, [column])


@pytest.mark.parametrize("column", [
    "SKU",
    "SKU Code",
    "SKU Number",
    "SKU No",
    "Item SKU",
    "Part Number",
    "Part No",
    "Part #",
    "MPN",
    "Factory Part Number",
    "Order Entry Part No.",
    "Description",
    "Item Description",
    "Catalog Number",
    "Catalog No",
    "Catalogue Number",
    "Sheet Row",
    "__sheet_row",
    "Weight",
    "WT. LBS.",
    "WT KG",
    "Weight (lb)",
    "Weight (lbs)",
    "Weight (kg)",
    "Item Weight (lbs)",
    "Gross Weight (kg)",
    "Freight by Weight",
    "Freight by %",
    "Freight by Percentage",
    "Freight Percentage",
    "Freight %",
    "Freight Flat Rate",
    "Flat Rate Freight",
    "Dealer Margin",
    "Dealer Margin %",
    "Dealer Margin Percentage",
    "Exchange Rate",
    "Current Exchange Rate",
    "USD Exchange Rate",
    "Exchange Rate (USD)",
    "USD/CAD Exchange Rate",
    "Currency Conversion Rate",
])
def test_is_quote_price_candidate_rejects_metadata_and_non_price_columns(column):
    assert not quote_rows.is_quote_price_candidate(
        column, _columns_for(column))


@pytest.mark.parametrize("column", [
    "Catalog",
    "Row",
    "Conversion Rate",
])
def test_is_quote_price_candidate_does_not_exclude_ambiguous_bare_headers(
        column):
    assert quote_rows.is_quote_price_candidate(column, _columns_for(column))


@pytest.mark.parametrize("column,columns", [
    ("SKU.1", ["SKU", "SKU.1"]),
    ("SKU_2", ["SKU", "SKU_2"]),
    ("Weight (kg).1", ["Weight (kg)", "Weight (kg).1"]),
    ("Freight Flat Rate_2", ["Freight Flat Rate", "Freight Flat Rate_2"]),
    ("Exchange Rate (USD).1", ["Exchange Rate (USD)",
                               "Exchange Rate (USD).1"]),
])
def test_is_quote_price_candidate_rejects_duplicate_metadata_and_non_price_columns(
        column, columns):
    assert not quote_rows.is_quote_price_candidate(column, columns)


@pytest.mark.parametrize("column", [
    "Weight (kg) USD",
    "USD Weight (kg)",
    "Freight by Weight (CAD)",
    "Freight Flat Rate USD",
    "Dealer Margin (USD)",
    "Dealer Margin EUR",
    "Exchange Rate (CAD)",
    "CAD Exchange Rate",
    "Current Exchange Rate (USD)",
    "CAD Current Exchange Rate",
])
def test_is_quote_price_candidate_rejects_currency_qualified_non_price_columns(
        column):
    assert not quote_rows.is_quote_price_candidate(column, [column])


@pytest.mark.parametrize("column", [
    "Freight Service Selling Price",
    "Freight Service Selling Price (USD)",
    "Freight Service Selling Price (CAD).1",
    "Freight Selling Price",
    "Margin Adjusted Price",
    "Margin-Adjusted Price (EUR)",
    "Margin Adjusted Price_2",
    "Dealer Margin Adjusted Price",
    "Price by Weight",
    "Price by Weight (USD)",
    "Price by Weight (kg)",
    "Weighted Average Selling Price",
    "Custom Header",
    "Custom Header.1",
    "Custom Price (USD)",
])
def test_is_quote_price_candidate_accepts_custom_and_component_price_headers(
        column):
    assert quote_rows.is_quote_price_candidate(column, _columns_for(column))


def test_lines_from_rows_refuses_exchange_rate_mapped_as_unit_price():
    row = {
        "Item Number": "SC-1",
        "Description": "Widget",
        "Exchange Rate": 1.25,
        "Quantity": 1,
        "Unit": "each",
        "Pack Size": 1,
        "Price Basis": "contract",
        "Currency": "USD",
    }
    columns = {
        "item_id": "Item Number",
        "description": "Description",
        "unit_price": "Exchange Rate",
        "quantity": "Quantity",
        "unit": "Unit",
        "pack_size": "Pack Size",
        "price_basis": "Price Basis",
        "currency": "Currency",
    }
    defaults = {
        "quantity": 1,
        "unit": "each",
        "pack_size": 1,
        "price_basis": "contract",
        "currency": "USD",
    }
    with pytest.raises(assignment_executor.NeedsContext) as exc_info:
        quote_rows.lines_from_rows(
            rows=[row], columns=columns, defaults=defaults)
    assert "Exchange Rate" in exc_info.value.gap["reason"]


def test_lines_from_rows_refuses_cost_mapped_as_unit_price():
    row = {
        "Item Number": "SC-1",
        "Description": "Widget",
        "Unit Cost": 6.25,
        "Quantity": 1,
        "Unit": "each",
        "Pack Size": 1,
        "Price Basis": "contract",
        "Currency": "USD",
    }
    columns = {
        "item_id": "Item Number",
        "description": "Description",
        "unit_price": "Unit Cost",
        "quantity": "Quantity",
        "unit": "Unit",
        "pack_size": "Pack Size",
        "price_basis": "Price Basis",
        "currency": "Currency",
    }
    defaults = {
        "quantity": 1,
        "unit": "each",
        "pack_size": 1,
        "price_basis": "contract",
        "currency": "USD",
    }
    with pytest.raises(assignment_executor.NeedsContext):
        quote_rows.lines_from_rows(
            rows=[row], columns=columns, defaults=defaults)


USD_UNIT_PRICE_HEADERS = [
    "USD unit price",
    "Unit Price (USD)",
    "Unit Price USD/CAD",
    "unit_price_usd",
]


@pytest.mark.parametrize("unit_price_header", USD_UNIT_PRICE_HEADERS)
def test_lines_from_rows_refuses_conflicting_currency(unit_price_header):
    row = {
        "Item Number": "SC-1",
        "Description": "Widget",
        unit_price_header: 10,
        "Quantity": 1,
        "Unit": "each",
        "Pack Size": 1,
        "Price Basis": "contract",
        "Currency": "CAD",
    }
    columns = {
        "item_id": "Item Number",
        "description": "Description",
        "unit_price": unit_price_header,
        "quantity": "Quantity",
        "unit": "Unit",
        "pack_size": "Pack Size",
        "price_basis": "Price Basis",
        "currency": "Currency",
    }
    defaults = {
        "quantity": 1,
        "unit": "each",
        "pack_size": 1,
        "price_basis": "contract",
        "currency": "USD",
    }
    with pytest.raises(assignment_executor.NeedsContext) as exc_info:
        quote_rows.lines_from_rows(
            rows=[row], columns=columns, defaults=defaults)

    reason = exc_info.value.gap["reason"]
    assert "USD" in reason
    assert "CAD" in reason


def test_lines_from_rows_row_currency_overrides_usd_default():
    row = {
        "Item Number": "SC-1",
        "Description": "Widget",
        "Unit Price (CAD)": 10,
        "Quantity": 1,
        "Unit": "each",
        "Pack Size": 1,
        "Price Basis": "contract",
        "Currency": "CAD",
    }
    columns = {
        "item_id": "Item Number",
        "description": "Description",
        "unit_price": "Unit Price (CAD)",
        "quantity": "Quantity",
        "unit": "Unit",
        "pack_size": "Pack Size",
        "price_basis": "Price Basis",
        "currency": "Currency",
    }
    defaults = {
        "quantity": 1,
        "unit": "each",
        "pack_size": 1,
        "price_basis": "contract",
        "currency": "USD",
    }

    lines = quote_rows.lines_from_rows(
        rows=[row], columns=columns, defaults=defaults)

    line = lines[0]
    if isinstance(line, dict):
        assert line["currency"] == "CAD"
    else:
        assert line.currency == "CAD"



def _employee_term_row(**overrides):
    row = {
        "Item Number": "SC-1",
        "Description": "Widget",
        "Unit Price": 10,
        "Quantity": 3,
        "Unit": "each",
        "Pack Size": 1,
        "Price Basis": "contract",
        "Currency": "USD",
    }
    row.update(overrides)
    return row


def _employee_term_args(rows):
    return {
        "rows": rows,
        "columns": {
            "item_id": "Item Number",
            "description": "Description",
            "unit_price": "Unit Price",
            "quantity": "Quantity",
            "unit": "Unit",
            "pack_size": "Pack Size",
            "price_basis": "Price Basis",
            "currency": "Currency",
        },
        "defaults": {
            "unit": "each",
            "pack_size": 1,
            "price_basis": "contract",
            "currency": "USD",
        },
    }


@pytest.mark.parametrize("terms", [
    {"MOQ": "three"},
    {"Maximum Quantity": 0},
    {"Order Multiple": -3},
    {"Price Per Quantity": "not-a-number"},
])
def test_employee_lines_reject_invalid_quantity_terms(terms):
    with pytest.raises(assignment_executor.NeedsContext):
        quote_rows.lines_from_rows(
            **_employee_term_args([_employee_term_row(**terms)])
        )


@pytest.mark.parametrize("column", [
    "MOQ", "Maximum Quantity", "Order Multiple", "Price Per Quantity",
])
def test_employee_lines_reject_blank_quantity_terms(column):
    with pytest.raises(assignment_executor.NeedsContext):
        quote_rows.lines_from_rows(
            **_employee_term_args([_employee_term_row(**{column: ""})])
        )


@pytest.mark.parametrize("column,alias", [
    ("MOQ", "MOQ.1"),
    ("Maximum Quantity", "Maximum Quantity.1"),
    ("Order Multiple", "Order Multiple.1"),
    ("Price Per Quantity", "Price Per Quantity.1"),
])
def test_employee_lines_reject_conflicting_duplicate_quantity_terms(
    column, alias,
):
    row = _employee_term_row(**{column: 3, alias: 4})
    with pytest.raises(assignment_executor.NeedsContext):
        quote_rows.lines_from_rows(**_employee_term_args([row]))


@pytest.fixture
def employee_date_today(monkeypatch):
    today = quote_rows._parse_price_date("2024-06-15")
    monkeypatch.setattr(quote_rows, "_utc_today", lambda: today)
    return today.isoformat()


@pytest.mark.parametrize("value", [
    "not-a-date",
    "2024-02-30",
    "2024-06-15T12:00:00Z",
])
def test_employee_lines_reject_malformed_price_dates(value):
    row = _employee_term_row(**{"Price Effective Date": value})
    with pytest.raises(assignment_executor.NeedsContext):
        quote_rows.lines_from_rows(**_employee_term_args([row]))


def test_employee_lines_reject_blank_price_dates():
    row = _employee_term_row(**{"Price Expiry Date": " "})
    with pytest.raises(assignment_executor.NeedsContext):
        quote_rows.lines_from_rows(**_employee_term_args([row]))


@pytest.mark.parametrize("column,value", [
    ("Price Effective Date", "2024-06-16"),
    ("Price Expiry Date", "2024-06-14"),
])
def test_employee_lines_reject_future_and_expired_price_dates(
    employee_date_today, column, value,
):
    row = _employee_term_row(**{column: value})
    with pytest.raises(assignment_executor.NeedsContext):
        quote_rows.lines_from_rows(**_employee_term_args([row]))


def test_employee_lines_reject_explicit_inactive_price_status():
    row = _employee_term_row(**{"Price Status": "inactive"})
    with pytest.raises(assignment_executor.NeedsContext):
        quote_rows.lines_from_rows(**_employee_term_args([row]))


def test_employee_lines_accept_boundary_price_dates_and_record_evidence(
    employee_date_today,
):
    row = _employee_term_row(**{
        "Price Effective Date": employee_date_today,
        "Price Expiry Date": employee_date_today,
    })
    [line] = quote_rows.lines_from_rows(
        **_employee_term_args([row]),
        source_ref={
            "evaluated_date": "1999-01-01",
            "valid_from": "1999-01-02",
            "valid_to": "1999-01-03",
        },
    )
    expected = {
        "evaluated_date": employee_date_today,
        "valid_from": employee_date_today,
        "valid_to": employee_date_today,
    }
    assert {key: line["source_ref"][key] for key in expected} == expected
    assert {key: line["evidence"][0][key] for key in expected} == expected


def test_employee_lines_without_price_dates_leave_evidence_unchanged():
    [line] = quote_rows.lines_from_rows(
        **_employee_term_args([_employee_term_row()]))
    assert line["source_ref"] == line["evidence"][0]
    for key in ("evaluated_date", "valid_from", "valid_to"):
        assert key not in line["source_ref"]
        assert key not in line["evidence"][0]


@pytest.mark.parametrize("ext", ["csv", "xlsx"])
@pytest.mark.parametrize(
    "sale,total,subtotal",
    [(10.50, "47.00", "42.00"), (11.25, "50.00", "45.00"),
     (None, None, None)],
)
def test_quote_exports_omit_internal_columns_and_require_selling_price(
        route_env, tmp_path, monkeypatch, ext, sale, total, subtotal):
    """Quote exports omit internal columns and require a selling price."""
    entry = routes._scotch_catalog(route_env, tmp_path, monkeypatch)
    path = Path(entry.parquet_path)
    frame = pd.read_parquet(path)
    frame["Currency"] = "CAD"
    frame["Unit Price"] = [sale, 20, 5]
    frame["Internal Notes"] = "PRIVATE-VENDOR-23"
    frame["Quantity"] = [4, 3, 1]
    frame["Total"] = [None if sale is None else 4 * sale, 60, 5]
    frame["Purchase Cost"] = 6.25
    frame = frame.drop(columns=["__sheet_row"])
    buffer = io.BytesIO()
    if ext == "xlsx":
        frame.to_excel(buffer, index=False)
    else:
        frame.to_csv(buffer, index=False)
    from core.sheet_dataset_service import _extract_sheet_frames
    frame = _extract_sheet_frames(buffer.getvalue(), ext, "file." + ext)[0][1]
    frame.to_parquet(path, index=False)
    entry.columns_json = {
        **entry.columns_json,
        "columns": [
            {"name": key, "samples": frame[key].tolist()}
            for key in frame.columns
        ],
    }
    entry.column_count = len(frame.columns)
    entry.content_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    route_env["db"].commit()

    client = route_env["client"]
    response = client.post("/api/assignments", json={
        "objective":
            "Quote four SC-1 items at the contract price and draft a reply",
        "agent_id": routes._teaching_agent(
            route_env, "Quote analyst", "Arial", "reviewer"),
        "idempotency_key": f"test-selling-terms-{ext}-{sale}",
        "sources": [{
            "kind": "workbook",
            "dataset_name": entry.dataset_name,
            "sheet": entry.entity_name,
        }],
        "calculation": {
            "line_items": [{
                "item_id": "SC-1", "quantity": 4, "unit": "each",
                "price_basis": "contract", "pack_size": 1,
                "currency": "CAD",
            }],
            "price_lookup": {
                "item_column": "Item Number", "price_column": "Unit Price",
                "currency_column": "Currency",
            },
            "currency": "CAD", "freight": "5", "tax": {"basis": "none"},
        },
        "deliverables": [
            {"kind": "document", "description": "Quote"},
            {"kind": "email_draft", "description": "Reply for review",
             "subject": "Your quote", "reply_from_total": True},
        ],
        "task_context": {"audience": "reviewer"},
    })
    assert response.status_code in (200, 201), response.text
    run_id = response.json()["run_id"]
    plan = client.get(f"/api/assignments/{run_id}").json()["assignment"]
    assert route_env["calls"]["send"] == 0
    assert len(plan["deliverables"]) == 2
    files = {
        item["kind"]: client.get(
            f"/api/assignments/{run_id}/deliverables/"
            f"{item['deliverable_id']}/download")
        for item in plan["deliverables"]
    }
    assert set(files) == {"email_draft", "document"}

    if total is None:
        assert plan["status"] == "waiting"
        assert all(r.status_code == 404 for r in files.values())
        return

    assert plan["status"] == "completed", plan.get("open_gaps")
    document, draft = files["document"], files["email_draft"]
    assert document.status_code == draft.status_code == 200

    import zipfile
    from docx import Document
    forbidden = ("6.25", "PRIVATE-VENDOR-23", "Purchase Cost",
                 "Internal Notes", "30 days")
    for deliverable in (document, draft):
        if deliverable.content.startswith(b"PK"):
            with zipfile.ZipFile(io.BytesIO(deliverable.content)) as archive:
                for name in archive.namelist():
                    if name.endswith(".xml"):
                        xml = archive.read(name).decode("utf-8", "ignore")
                        for term in forbidden:
                            assert term not in xml, (name, term)
        else:
            for term in forbidden:
                assert term not in deliverable.text, term

    rows = [[cell.text.strip() for cell in row.cells]
            for table in Document(io.BytesIO(document.content)).tables
            for row in table.rows]
    expected_rows = [
        ["SC-1", "4 each", f"{sale:.2f} CAD", f"{subtotal} CAD"],
        ["Subtotal", f"{subtotal} CAD"],
        ["Freight", "5.00 CAD"],
        ["Tax amount", "0.00 CAD"],
        ["Total", f"{total} CAD"],
    ]
    assert all(row in rows for row in expected_rows)

    assert f"The total for your quote is {total} CAD." in draft.text
