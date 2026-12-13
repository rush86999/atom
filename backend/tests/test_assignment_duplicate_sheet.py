"""Duplicate-sheet detection for multi-source assignment calculations."""

from tests.test_assignment_routes import (
    _scotch_catalog, _teaching_agent, route_env)

DATASET_NAME = "scotch_parts_price_list"
SHEET_NAME = "US$ SCOTCH PARTS"
EXTERNAL_ID = "scotch-drive-1"


def _request(agent_id, sources, key):
    return {
        "objective": "Report the order total",
        "agent_id": agent_id,
        "calculation": {
            "aggregate": {"operation": "sum", "value_column": "Total"},
        },
        "deliverables": [{"kind": "document", "description": "Order total"}],
        "sources": sources,
        "idempotency_key": key,
    }


def test_duplicate_sheet_sources_are_rejected_and_single_source_completes(
    route_env, tmp_path, monkeypatch
):
    _scotch_catalog(route_env, tmp_path, monkeypatch)
    agent_id = _teaching_agent(route_env, "Totals", "Arial", "totals")
    client = route_env["client"]
    source = {"kind": "workbook", "dataset_name": DATASET_NAME, "sheet": SHEET_NAME}
    external = {"kind": "workbook", "source": "onedrive",
                "external_id": EXTERNAL_ID, "sheet": SHEET_NAME}
    for i, sources in enumerate(([source] * 2, [source, external])):
        r = client.post("/api/assignments",
                        json=_request(agent_id, sources, f"duplicate-{i}"))
        assert r.status_code == 422, r.text
        detail = r.json()["detail"].lower()
        assert "remove" in detail and ("sheet" in detail or "source" in detail), detail
        assert route_env["calls"]["send"] == 0
    corrected = client.post("/api/assignments",
                            json=_request(agent_id, [source], "single-source-1"))
    assert corrected.status_code in (200, 201), corrected.text
    assignment = client.get(
        "/api/assignments/" + corrected.json()["run_id"]).json()["assignment"]
    assert assignment["status"] == "completed"
    assert assignment["steps"][0]["result_value"] == "85.00"
    assert route_env["calls"]["send"] == 0
