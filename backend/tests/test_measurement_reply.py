import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest

from tests.test_assignment_routes import _scotch_catalog, _teaching_agent, route_env
from tests.test_count_reply import _doc_text, check_draft, downloads


def _replace_catalog(route_env, tmp_path, monkeypatch, second_unit):
    entry = _scotch_catalog(route_env, tmp_path, monkeypatch)
    path = Path(entry.parquet_path)

    frame = pd.DataFrame(
        [
            {"Status": "Active", "Reading": 0.004, "Unit": "kWh", "__sheet_row": 2},
            {"Status": "Active", "Reading": 0.004, "Unit": second_unit, "__sheet_row": 3},
            {"Status": "Inactive", "Reading": 1.5, "Unit": "MWh", "__sheet_row": 4},
        ]
    )
    frame.to_parquet(path, index=False)

    columns = [
        {"name": column,
         "samples": [value.item() if hasattr(value, "item") else value
                     for value in frame[column].head(2).tolist()]}
        for column in frame.columns
    ]
    coverage = {
        "known": True, "source_row_count": len(frame),
        "materialized_row_count": len(frame), "truncated": False,
    }
    entry.columns_json = {"columns": columns, "coverage": coverage}
    entry.row_count = len(frame)
    entry.column_count = len(frame.columns)
    entry.content_hash = hashlib.sha256(path.read_bytes()).hexdigest()

    route_env["db"].commit()


def _request(agent_id, key):
    return {
        "objective": "Sum active readings in kWh",
        "agent_id": agent_id,
        "idempotency_key": f"measurement-{key}",
        "sources": [
            {
                "kind": "workbook",
                "dataset_name": "scotch_parts_price_list",
                "sheet": "US$ SCOTCH PARTS",
            }
        ],
        "calculation": {
            "aggregate": {
                "operation": "sum",
                "value_column": "Reading",
                "unit_column": "Unit",
                "measurement_unit": "kWh",
                "filters": [
                    {"column": "Status", "operator": "eq", "value": "Active"},
                ],
            }
        },
        "deliverables": [
            {"kind": "document", "description": "Prepare the measurement document"},
            {
                "kind": "email_draft",
                "step_id": "email-draft",
                "description": "Reply for review",
                "subject": "Measurement total",
                "reply_from_total": True,
            },
        ],
        "task_context": {"audience": "measurement-reviewer"},
    }


def test_measurement_reply(route_env, tmp_path, monkeypatch):
    client = route_env["client"]
    _replace_catalog(route_env, tmp_path, monkeypatch, "kWh")
    agent_id = _teaching_agent(
        route_env, "Measurement employee", "Arial", "measurement-reviewer"
    )

    response = client.post("/api/assignments", json=_request(agent_id, "valid"))
    assert response.status_code in (200, 201), response.text
    run_id = response.json()["run_id"]

    draft = check_draft(route_env, client, run_id)
    files = downloads(client, run_id)
    assert "0.008 kWh" in _doc_text(files["document"][1].content)
    assert "0.008 kWh" in files["email_draft"][1].text
    assert "0.008 kWh" in json.dumps(draft, default=str)


@pytest.mark.parametrize(
    ("second_unit", "key"),
    [
        pytest.param("MWh", "mwh", id="mwh"),
        pytest.param("kwh", "lowercase", id="lowercase-kwh"),
        pytest.param(None, "missing", id="missing"),
    ],
)
def test_measurement_reply_rejects_unit_gap(
    route_env, tmp_path, monkeypatch, second_unit, key
):
    client = route_env["client"]
    _replace_catalog(route_env, tmp_path, monkeypatch, second_unit)
    agent_id = _teaching_agent(
        route_env, "Measurement employee", "Arial", "measurement-reviewer"
    )

    response = client.post("/api/assignments", json=_request(agent_id, key))
    assert response.status_code in (200, 201), response.text
    run_id = response.json()["run_id"]

    steps = route_env["lifecycle"].get_assignment(run_id)["steps"]
    source_step = next(
        step for step in steps if step.get("adapter") == "dataset.aggregate"
    )
    assert source_step["status"] == "waiting"

    assert not any(
        step.get("adapter") == "email.draft"
        and isinstance(step.get("result"), dict)
        and step["result"].get("draft")
        for step in steps
    )
    assert not any(
        str(step.get("adapter", "")).startswith("email.send") for step in steps
    )

    status = client.get(f"/api/assignments/{run_id}")
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["open_gaps"]

    questions = [body.get("question")]
    for gap in body["open_gaps"]:
        if isinstance(gap, dict):
            questions.append(gap.get("question"))
        elif isinstance(gap, str):
            questions.append(gap)
    assert any(
        question and "unit" in str(question).lower() for question in questions
    )
