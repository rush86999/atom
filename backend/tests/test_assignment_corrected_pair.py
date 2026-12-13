from io import BytesIO
import hashlib
from pathlib import Path
import docx
import pandas as pd

from core.assignment_plan import canonical_sha256
from tests.test_assignment_routes import _scotch_catalog, _teaching_agent, route_env

def _doc_text(content):
    document = docx.Document(BytesIO(content))
    paragraphs = "\n".join(p.text for p in document.paragraphs)
    tables = "\n".join(c.text for t in document.tables for r in t.rows for c in r.cells)
    return "\n".join((paragraphs, tables))

def _filename(response):
    return response.headers["content-disposition"].split('filename="')[1].split('"')[0]

def test_corrected_guided_quote_pair_keeps_original(route_env, tmp_path, monkeypatch):
    client = route_env["client"]
    entry = _scotch_catalog(route_env, tmp_path, monkeypatch)
    agent_id = _teaching_agent(route_env, "Quote employee", "Arial", "quote-reviewer")
    calculation = {
        "line_items": [{"item_id": "SC-1", "quantity": "2", "unit": "each",
                        "pack_size": "1", "price_basis": "contract", "currency": "USD"}],
        "price_lookup": {"item_column": "Item Number", "price_column": "Unit Price",
                         "currency_column": "Currency"},
        "currency": "USD", "freight": "5.00", "tax": {"basis": "amount", "amount": "1.00"},
        "rounding": "half_up", "scale": 2,
    }
    workbook = {"kind": "workbook", "dataset_name": "scotch_parts_price_list",
                "sheet": "US$ SCOTCH PARTS"}

    def launch(corrects=None):
        body = {
            "objective": "Prepare the Acme quote", "agent_id": agent_id,
            "idempotency_key": "paired-correction" if corrects else "paired-original",
            "sources": [workbook], "calculation": calculation,
            "deliverables": [
                {"kind": "document", "description": "Prepare the Acme quote"},
                {"kind": "email_draft", "step_id": "email-draft",
                 "description": "Reply for review", "subject": "Acme quote",
                 "reply_from_total": True},
            ],
            "task_context": {"audience": "quote-reviewer"},
        }
        if corrects:
            body["corrects_run_id"] = corrects
        response = client.post("/api/assignments", json=body)
        assert response.status_code in (200, 201), response.text
        return response.json()["run_id"]

    def downloads(run_id):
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

    def check_draft(run_id):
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

    original_id = launch()
    check_draft(original_id)
    original_files = downloads(original_id)
    original_doc, original_reply = original_files["document"][1], original_files["email_draft"][1]
    original_text = _doc_text(original_doc.content)
    assert "26.00" in original_text
    assert "26.00" in original_reply.text and "USD" in original_reply.text
    assert _filename(original_reply) == Path(_filename(original_doc)).stem + "-reply.txt"
    frame = pd.read_parquet(entry.parquet_path)
    first = frame["Item Number"] == "SC-1"
    frame.loc[first, "Unit Price"] = 40.0
    frame.loc[first, "Total"] = 80.0
    frame.to_parquet(entry.parquet_path, index=False)
    entry.content_hash = "c" * 40
    route_env["db"].commit()

    corrected_id = launch(original_id)
    assert corrected_id != original_id
    corrected_response = client.get(f"/api/assignments/{corrected_id}")
    assert corrected_response.status_code == 200, corrected_response.text
    assert corrected_response.json()["corrects_run_id"] == original_id
    check_draft(corrected_id)
    corrected_files = downloads(corrected_id)
    corrected_doc, corrected_reply = corrected_files["document"][1], corrected_files["email_draft"][1]
    corrected_text = _doc_text(corrected_doc.content)
    assert "86.00" in corrected_text
    assert "86.00" in corrected_reply.text and "USD" in corrected_reply.text
    assert "26.00" not in corrected_text
    assert "26.00" not in corrected_reply.text
    assert _filename(corrected_reply) == Path(_filename(corrected_doc)).stem + "-reply.txt"
    assert _filename(original_doc) != _filename(corrected_doc)
    assert _filename(original_reply) != _filename(corrected_reply)
    original_shas = {kind: item["sha256"] for kind, (item, _) in original_files.items()}
    corrected_shas = {kind: item["sha256"] for kind, (item, _) in corrected_files.items()}
    assert set(original_shas) == set(corrected_shas)
    for kind, digest in original_shas.items():
        assert digest != corrected_shas[kind]
        if kind == "document":
            assert digest == hashlib.sha256(original_files[kind][1].content).hexdigest()
            assert corrected_shas[kind] == hashlib.sha256(
                corrected_files[kind][1].content).hexdigest()
    original_after = downloads(original_id)
    for kind, (item, saved) in original_files.items():
        later_item, later_saved = original_after[kind]
        assert later_saved.content == saved.content
        assert later_item["sha256"] == item["sha256"]

def test_same_name_supplier_correction_pins_source_version(
        route_env, tmp_path, monkeypatch):
    from tests.test_assignment_routes import DatasetEntry, _add_distractor
    client, db = route_env["client"], route_env["db"]
    entry = _scotch_catalog(route_env, tmp_path, monkeypatch)
    agent_id = _teaching_agent(route_env, "Quote employee", "Arial", "quote-reviewer")
    _add_distractor(route_env, tmp_path)
    peer = db.query(DatasetEntry).filter_by(id="distractor-entry").one()
    for name in ("dataset_name", "entity_name", "file_name", "columns_json",
                 "column_count", "row_count"):
        setattr(peer, name, getattr(entry, name))
    frame = pd.read_parquet(entry.parquet_path)
    decoy = frame.copy()
    decoy.loc[decoy["Item Number"] == "SC-1", "Unit Price"] = 987.0
    decoy.to_parquet(peer.parquet_path, index=False)
    peer.content_hash = hashlib.sha256(Path(peer.parquet_path).read_bytes()).hexdigest()
    db.commit()
    assert (peer.dataset_name, peer.entity_name) == (entry.dataset_name, entry.entity_name)
    assert peer.external_id != entry.external_id
    source = {"kind": "workbook", "dataset_name": entry.dataset_name,
              "sheet": entry.entity_name, "external_id": entry.external_id,
              "source": entry.source, "source_version": entry.content_hash}
    payload = {
        "objective": "Quote two SC-1 items at the contract price",
        "agent_id": agent_id,
        "idempotency_key": "same-name-original",
        "sources": [source],
        "calculation": {
            "line_items": [{"item_id": "SC-1", "quantity": 2, "unit": "each",
                            "pack_size": 1, "price_basis": "contract",
                            "currency": "USD"}],
            "price_lookup": {"item_column": "Item Number",
                             "price_column": "Unit Price",
                             "currency_column": "Currency"},
            "currency": "USD", "freight": "0", "tax": {"basis": "none"}},
        "deliverables": [
            {"kind": "document", "description": "Quote"},
            {"kind": "email_draft", "description": "Reply for review",
             "subject": "Your quote", "reply_from_total": True}],
        "task_context": {"audience": "quote-reviewer"},
    }

    def files(run_id):
        items = client.get(f"/api/assignments/{run_id}").json()["assignment"]["deliverables"]
        saved = {item["kind"]: client.get(
            f"/api/assignments/{run_id}/deliverables/{item['deliverable_id']}/download")
                 for item in items}
        assert all(response.status_code == 200 for response in saved.values())
        return saved

    response = client.post("/api/assignments", json=payload)
    assert response.status_code in (200, 201), response.text
    run_id = response.json()["run_id"]
    original = client.get(f"/api/assignments/{run_id}").json()
    binding = original["assignment"]["sources"][0]["binding"]
    assert (binding["external_id"], binding["source_version"]) == (
        entry.external_id, entry.content_hash)
    original_files = files(run_id)
    assert "20.00" in _doc_text(original_files["document"].content)
    assert "20.00 USD" in original_files["email_draft"].text
    frame.loc[frame["Item Number"] == "SC-1", "Unit Price"] = 13.75
    entry.status = "superseded"
    revised = DatasetEntry(**{
        c.key: getattr(entry, c.key) for c in entry.__table__.columns
        if c.key not in ("id", "parquet_path")})
    revised.id = "revised-pricing"
    revised.status = "active"
    revised_path = Path(entry.parquet_path).parent / "revised.parquet"
    revised.parquet_path = str(revised_path)
    db.add(revised)
    frame.to_parquet(revised_path, index=False)
    revised.content_hash = hashlib.sha256(revised_path.read_bytes()).hexdigest()
    db.commit()
    stale = dict(payload, corrects_run_id=run_id, idempotency_key="same-name-stale")
    response = client.post("/api/assignments", json=stale)
    assert response.status_code == 409, (response.status_code, response.text[:180])
    corrected_payload = dict(
        stale, idempotency_key="same-name-revised",
        sources=[{**source, "source_version": revised.content_hash}])
    response = client.post("/api/assignments", json=corrected_payload)
    assert response.status_code in (200, 201), response.text
    corrected_id = response.json()["run_id"]
    assert corrected_id != run_id
    repeated = client.post("/api/assignments", json=corrected_payload)
    assert repeated.json()["run_id"] == corrected_id
    corrected = client.get(f"/api/assignments/{corrected_id}").json()
    assert corrected["corrects_run_id"] == run_id
    binding = corrected["assignment"]["sources"][0]["binding"]
    assert (binding["external_id"], binding["source_version"]) == (
        revised.external_id, revised.content_hash)
    corrected_files = files(corrected_id)
    revised_text = _doc_text(corrected_files["document"].content)
    assert "27.50" in revised_text and "20.00" not in revised_text
    draft_text = corrected_files["email_draft"].text
    assert "27.50 USD" in draft_text and "20.00" not in draft_text
    again = files(run_id)
    assert all(again[k].content == r.content for k, r in original_files.items())
    assert route_env["calls"]["send"] == 0
