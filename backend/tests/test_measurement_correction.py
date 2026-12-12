import hashlib

import pandas as pd

from core.models import DatasetEntry
from tests.test_measurement_reply import _replace_catalog, _request
from tests.test_count_reply import check_draft, downloads, _doc_text
from tests.test_assignment_routes import route_env, _teaching_agent


def _assert_aggregate_proof(client, run_id, *, source_version, sheet):
    response = client.get(f"/api/assignments/{run_id}")
    assert response.status_code == 200, response.text
    step_view = response.json()["assignment"]["steps"][0]

    assert step_view["adapter"] == "dataset.aggregate"
    assert step_view["status"] == "applied"
    assert step_view["aggregate_proof"] == {
        "operation": "sum",
        "unit_column": "Unit",
        "sources": [{"sheet": sheet, "version": source_version, "selected_count": 2}],
    }
    assert "inputs" not in step_view
    assert "result" not in step_view
    return step_view["aggregate_proof"]



def test_measurement_reply_correction(route_env, tmp_path, monkeypatch):
    client = route_env["client"]
    _replace_catalog(route_env, tmp_path, monkeypatch, "kWh")
    agent_id = _teaching_agent(
        route_env, "Measurement employee", "Arial", "measurement-reviewer"
    )

    response = client.post("/api/assignments", json=_request(agent_id, "valid"))
    assert response.status_code in (200, 201), response.text
    original_id = response.json()["run_id"]

    check_draft(route_env, client, original_id)
    original_files = downloads(client, original_id)
    assert "0.008 kWh" in _doc_text(original_files["document"][1].content)
    assert "0.008 kWh" in original_files["email_draft"][1].text

    entry = route_env["db"].query(DatasetEntry).filter_by(
        id="scotch-entry").one()
    original_version = entry.content_hash

    path = tmp_path / "sheet_datasets" / "scotch-parts.parquet"
    frame = pd.read_parquet(path)
    frame.loc[frame.index[frame["Status"] == "Active"][0], "Reading"] = 0.009
    frame.to_parquet(path, index=False)
    corrected_version = hashlib.sha256(path.read_bytes()).hexdigest()
    entry.content_hash = corrected_version
    route_env["db"].commit()

    body = _request(agent_id, "corrected")
    body["corrects_run_id"] = original_id
    response = client.post("/api/assignments", json=body)
    assert response.status_code in (200, 201), response.text
    corrected_id = response.json()["run_id"]
    assert corrected_id != original_id

    status = client.get(f"/api/assignments/{corrected_id}")
    assert status.status_code == 200, status.text
    assert status.json()["corrects_run_id"] == original_id

    original_proof = _assert_aggregate_proof(
        client, original_id,
        source_version=original_version,
        sheet="US$ SCOTCH PARTS",
    )
    corrected_proof = _assert_aggregate_proof(
        client, corrected_id,
        source_version=corrected_version,
        sheet="US$ SCOTCH PARTS",
    )
    assert corrected_version == entry.content_hash
    assert original_proof["unit_column"] == "Unit"
    assert corrected_proof["unit_column"] == "Unit"
    assert {
        source["version"] for source in original_proof["sources"]
    }.isdisjoint({
        source["version"] for source in corrected_proof["sources"]
    })

    check_draft(route_env, client, corrected_id)
    corrected_files = downloads(client, corrected_id)
    assert "0.013 kWh" in _doc_text(corrected_files["document"][1].content)
    assert "0.013 kWh" in corrected_files["email_draft"][1].text

    original_after = downloads(client, original_id)
    for kind, (item, saved) in original_files.items():
        later_item, later_saved = original_after[kind]
        assert later_saved.content == saved.content
        assert later_item["sha256"] == item["sha256"]
