from io import BytesIO

import docx
import pytest

from core.assignment_plan import canonical_sha256
from tests.test_assignment_routes import _scotch_catalog, _teaching_agent, route_env


def _doc_text(content):
    document = docx.Document(BytesIO(content))
    paragraphs = "\n".join(p.text for p in document.paragraphs)
    tables = "\n".join(c.text for t in document.tables for r in t.rows for c in r.cells)
    return "\n".join((paragraphs, tables))


def downloads(client, run_id):
    response = client.get(f"/api/assignments/{run_id}")
    assert response.status_code == 200, response.text
    status = response.json()
    items = status.get("deliverables") or status.get("assignment", {}).get("deliverables", [])
    files = {}
    for item in items:
        url = f"/api/assignments/{run_id}/deliverables/{item['deliverable_id']}/download"
        saved = client.get(url)
        assert saved.status_code == 200, saved.text
        files[item["kind"]] = (item, saved)
    return files


def check_draft(route_env, client, run_id):
    steps = route_env["lifecycle"].get_assignment(run_id)["steps"]
    assert not any(
        str(step.get("adapter", "")).startswith("email.send")
        for step in steps
    )
    step = next(step for step in steps if step.get("adapter") == "email.draft")
    draft = step["result"]["draft"]
    assert draft["draft_only"] is True and draft["send_performed"] is False
    assert not draft.get("to") and not draft.get("cc") and not draft.get("recipient")
    response = client.get(f"/api/assignments/{run_id}")
    assert response.status_code == 200, response.text
    status = response.json()
    items = status.get("deliverables") or status.get("assignment", {}).get("deliverables", [])
    saved = next(item for item in items if item["kind"] == "email_draft")
    assert saved["sha256"] == canonical_sha256(draft)
    return draft


@pytest.mark.parametrize("value,count", [("SC-1", 1), ("absent", 0)])
def test_count_direct(route_env, tmp_path, monkeypatch, value, count):
    client = route_env["client"]
    _scotch_catalog(route_env, tmp_path, monkeypatch)
    agent_id = _teaching_agent(route_env, "Count employee", "Arial", "count-reviewer")
    calculation = {
        "aggregate": {
            "operation": "count",
            "filters": [{"column": "Item Number", "operator": "eq", "value": value}],
        }
    }
    workbook = {"kind": "workbook", "dataset_name": "scotch_parts_price_list",
                "sheet": "US$ SCOTCH PARTS"}
    body = {
        "objective": "Count the selected records", "agent_id": agent_id,
        "idempotency_key": f"count-{value}",
        "sources": [workbook], "calculation": calculation,
        "deliverables": [
            {"kind": "document", "description": "Prepare the count document"},
            {"kind": "email_draft", "step_id": "email-draft",
             "description": "Reply for review", "subject": "Record count",
             "reply_from_total": True},
        ],
        "task_context": {"audience": "count-reviewer"},
    }
    response = client.post("/api/assignments", json=body)
    assert response.status_code in (200, 201), response.text
    run_id = response.json()["run_id"]

    check_draft(route_env, client, run_id)
    files = downloads(client, run_id)
    sentence = f"The selected records contain {count} {'row' if count == 1 else 'rows'}."
    assert sentence in files["email_draft"][1].text
    assert "USD" not in files["email_draft"][1].text
    assert f"count of rows: {count}" in _doc_text(files["document"][1].content)


def test_implicit_count_without_calculation_requires_explicit_row_count(
        route_env, tmp_path, monkeypatch):
    client = route_env["client"]
    _scotch_catalog(route_env, tmp_path, monkeypatch)
    agent_id = _teaching_agent(route_env, "Count items", "Arial", "quote-reviewer")
    body = {
        "objective": "How many different items are there?",
        "agent_id": agent_id,
        "idempotency_key": "implicit-count-reply-from-total",
        "sources": [{"kind": "workbook", "dataset_name": "scotch_parts_price_list",
                     "sheet": "US$ SCOTCH PARTS"}],
        "deliverables": [
            {"kind": "document", "description": "How many different items are there?"},
            {"kind": "email_draft", "step_id": "email-draft",
             "description": "Reply for review", "subject": "Item count",
             "reply_from_total": True},
        ],
    }
    response = client.post("/api/assignments", json=body)
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "explicit_row_count_required"
    assert "Count source rows" in detail["message"]
