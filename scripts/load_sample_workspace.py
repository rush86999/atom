#!/usr/bin/env python3
"""Load the documented sample workspace through the public product API.

Run this against a normally started local app:

    make sample

It creates one employee, uploads the bundled ``sample-workspace/sample_quote.csv``
under the collision-isolated name ``atom_sample_1e02e1384baa.csv``, records two
editable lessons, starts one grounded calculation/document job, resolves the
only compatible field mapping when the planner asks, and prints the assignment
URL. No cloud credential, live send or direct database write is used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import sys
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlencode

import requests

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CSV = ROOT / "sample-workspace" / "sample_quote.csv"
BUNDLED_SAMPLE_NAME = "sample_quote.csv"
BUNDLED_SAMPLE_REVISION = "1e02e1384baa9af5c53d37b0ab7d993ff1f87182"
ATOM_SAMPLE_NAME = "atom_sample_1e02e1384baa.csv"
BUNDLED_SAMPLE_ROWS = 5
BUNDLED_SAMPLE_VALUE = Decimal("232990.00")


def upload_name(name: str, revision: str) -> str:
    """Isolate the shipped sample without renaming custom uploads."""
    if name == BUNDLED_SAMPLE_NAME and revision == BUNDLED_SAMPLE_REVISION:
        return ATOM_SAMPLE_NAME
    return name


def _finite_decimal(value):
    if isinstance(value, bool):
        raise ValueError("boolean")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, (int, float, str)):
        text = value.strip() if isinstance(value, str) else str(value)
        if not text:
            raise ValueError("empty")
        number = Decimal(text)
    else:
        raise ValueError("unsupported value")
    if not number.is_finite():
        raise ValueError("not finite")
    return number


def _assignment_steps(assignment):
    """Return only mapping steps, tolerating a badly typed steps collection."""
    if not isinstance(assignment, dict):
        return []
    steps = assignment.get("steps")
    if not isinstance(steps, (list, tuple)):
        return []
    return [step for step in steps if isinstance(step, dict)]


def _json_result_value(value):
    """Return None for malformed or non-finite values so JSON stays strict."""
    try:
        _finite_decimal(value)
    except (InvalidOperation, ValueError, TypeError):
        return None
    return value


def verify_bundled_sample(source: dict, assignment: dict):
    rows = source.get("row_count")
    if isinstance(rows, bool) or rows != BUNDLED_SAMPLE_ROWS:
        return (f"Bundled sample requires five source rows (row_count 5); "
                f"got {rows!r}.")
    steps = [step for step in _assignment_steps(assignment)
             if step.get("step_id") == "source-1"]
    if len(steps) != 1:
        return (f"Bundled sample requires exactly one source-1 step; "
                f"found {len(steps)}.")
    step = steps[0]
    if step.get("result_measure") != "Price":
        return ("Bundled sample source-1 result_measure must be 'Price'; "
                f"got {step.get('result_measure')!r}.")
    if step.get("result_unit") != "USD":
        return ("Bundled sample source-1 result_unit must be 'USD'; "
                f"got {step.get('result_unit')!r}.")
    if "result_value" not in step:
        return "Bundled sample source-1 result_value is missing."
    try:
        value = _finite_decimal(step["result_value"])
    except (InvalidOperation, ValueError, TypeError):
        return ("Bundled sample source-1 result_value must be finite Decimal "
                f"232990.00; got {step['result_value']!r}.")
    if value != BUNDLED_SAMPLE_VALUE:
        return ("Bundled sample source-1 result_value must be 232990.00; "
                f"got {step['result_value']!r}.")
    return None


def _unwrap(body):
    if isinstance(body, dict) and "data" in body and isinstance(body["data"], dict):
        merged = dict(body)
        merged.update(body["data"])
        return merged
    return body


def request(session, method, url, *, timeout=120, **kwargs):
    response = session.request(method, url, timeout=timeout, **kwargs)
    try:
        body = response.json()
    except ValueError:
        body = {"text": response.text[:1000]}
    return response.status_code, _unwrap(body)


def password_from(args) -> str:
    if args.password:
        return args.password
    if os.getenv("ADMIN_PASSWORD"):
        return os.environ["ADMIN_PASSWORD"]
    path = Path(args.password_file)
    if path.is_file():
        return path.read_text().strip()
    raise SystemExit(
        f"REFUSED: no admin password. Pass --password or make sure {path} exists.")


def find_source(session, base, name: str, revision: str) -> dict:
    deadline = time.time() + 60
    last = None
    while time.time() < deadline:
        status, rows = request(
            session, "GET", f"{base}/api/assignments/sources",
            params={"query": name, "limit": 20})
        last = rows
        if status == 200 and isinstance(rows, list):
            match = next((row for row in rows
                          if row.get("file_name") == name
                          and row.get("source_version") == revision), None)
            if match:
                return match
        time.sleep(1)
    raise SystemExit(f"REFUSED: uploaded source {name!r} at the uploaded revision did not appear: {last}")


def find_agent(session, base, name: str, workspace_id: str) -> str:
    status, rows = request(session, "GET", f"{base}/api/agents/")
    if status != 200:
        raise SystemExit(f"REFUSED: agent list returned {status}")
    if isinstance(rows, dict):
        rows = rows.get("data", rows.get("agents"))
    if not isinstance(rows, list):
        raise SystemExit("REFUSED: agent list returned an unexpected shape")
    matches = [
        row for row in rows
        if str(row.get("name") or "") == name
        and ("workspace_id" not in row or row["workspace_id"] == workspace_id)
    ]
    if len(matches) > 1:
        raise SystemExit(f"REFUSED: multiple visible agents named {name!r}")
    if matches:
        return str(matches[0]["id"])
    status, body = request(session, "POST", f"{base}/api/agents/custom", json={
        "name": name,
        "description": "Sample quote analyst — deterministic local example.",
        "category": "Sales",
    })
    if status not in (200, 201):
        raise SystemExit(f"REFUSED: agent creation returned {status}: {body}")
    agent_id = (body.get("agent_id") or (body.get("agent") or {}).get("id")
                or body.get("id"))
    if not agent_id:
        raise SystemExit(f"REFUSED: agent creation returned no id: {body}")
    return str(agent_id)


def teach(session, base, agent_id: str) -> None:
    lessons = [
        {
            "lesson": (
                "Method: for quote work, use the selected authorized sheet, "
                "sum the Price measure, cite the source sheet and row count, "
                "and ask for a missing fact instead of guessing. Context: sales."),
            "topic": "sample quote method",
            "context": {"business_category": "sales"},
        },
        {
            "lesson": (
                "Document format: use Arial 11 with Summary, Findings and "
                "Sources headings and an Item/Value table."),
            "topic": "sample document format",
            "applies_to": ["document"],
            "context": {"business_category": "sales", "qualification": "sample"},
            "conditions": {"qualification": "sample"},
            "format_spec": {
                "font_name": "Arial",
                "font_size": 11,
                "heading_order": ["Summary", "Findings", "Sources"],
                "table_columns": ["Item", "Value"],
            },
        },
    ]
    status, current = request(
        session, "GET", f"{base}/api/maturity/agents/{agent_id}/lessons",
        params={"limit": 100})
    if (status != 200 or not isinstance(current, dict)
            or not isinstance(current.get("lessons"), list)):
        raise SystemExit(f"REFUSED: teaching history returned {status}: {current}")
    existing_topics = {item.get("topic") for item in current["lessons"]
                       if item.get("scope") == "global"}
    for lesson in lessons:
        if lesson["topic"] in existing_topics:
            continue
        status, body = request(
            session, "POST", f"{base}/api/agents/{agent_id}/teach", json=lesson)
        if status not in (200, 201):
            raise SystemExit(f"REFUSED: teaching returned {status}: {body}")


def resolve_mapping_gaps(session, base, run_id: str, detail: dict) -> dict:
    for _ in range(10):
        gaps = detail.get("open_gaps") or []
        if not gaps:
            return detail
        progressed = False
        for gap in gaps:
            mapping = (gap.get("inputs") or {}).get("mapping") or {}
            candidates = mapping.get("candidates") or []
            if not candidates:
                continue
            candidate = next(
                (item for item in candidates
                 if str(item.get("column")) == "Price"),
                candidates[0])
            resolution = {
                "request_id": gap.get("question_id"),
                "assignment_id": (detail.get("assignment") or {}).get(
                    "assignment_id"),
                "column": candidate.get("column"),
                "unit": mapping.get("source_unit") or "USD",
                "source_version": mapping.get("source_version"),
                "teaching_revision": mapping.get("teaching_revision"),
            }
            status, body = request(
                session, "POST",
                f"{base}/api/assignments/{run_id}/gaps/"
                f"{gap['question_id']}/resolve",
                json={"resolution": json.dumps(resolution),
                      "evidence": "sample workspace: the only numeric column"})
            if status not in (200, 201):
                raise SystemExit(
                    f"REFUSED: mapping resolution returned {status}: {body}")
            progressed = True
        if not progressed:
            return detail
        time.sleep(1)
        _, detail = request(
            session, "GET", f"{base}/api/assignments/{run_id}")
    return detail


def verify_sample_document(session, base, run_id: str, assignment: dict):
    artifacts = [
        item for item in assignment.get("deliverables") or []
        if item.get("kind") == "document" and item.get("status") == "applied"
    ]
    if len(artifacts) != 1:
        return None
    artifact, = artifacts
    deliverable_id = artifact.get("deliverable_id")
    digest = artifact.get("sha256")
    if not deliverable_id or not digest:
        return None
    url = f"{base}/api/assignments/{run_id}/deliverables/{deliverable_id}/download"
    try:
        response = session.get(url, timeout=120)
    except requests.RequestException:
        return None
    if (response.status_code != 200 or not response.content
            or hashlib.sha256(response.content).hexdigest() != digest):
        return None
    return {"deliverable_id": deliverable_id, "sha256": digest, "download_url": url}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default=os.getenv(
        "ATOM_SAMPLE_BACKEND", "http://127.0.0.1:8001"))
    ap.add_argument("--frontend", default=os.getenv(
        "ATOM_SAMPLE_FRONTEND", "http://localhost:3001"))
    ap.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    ap.add_argument("--password")
    ap.add_argument("--password-file", default=str(
        ROOT / "backend" / "logs" / "bootstrap_admin_password.txt"))
    args = ap.parse_args()

    base = args.backend.rstrip("/")
    password = password_from(args)
    session = requests.Session()
    status, login = request(session, "POST", f"{base}/api/auth/login", json={
        "username": "admin@example.com", "password": password})
    token = login.get("access_token")
    if status != 200 or not token:
        raise SystemExit(f"REFUSED: login returned {status}: {login}")
    session.headers.update({"Authorization": f"Bearer {token}"})

    _, me = request(session, "GET", f"{base}/api/auth/me")
    workspace_id = str(me.get("workspace_id") or "default")
    mime = mimetypes.guess_type(args.csv.name)[0] or "text/csv"
    uploaded_bytes = args.csv.read_bytes()
    revision = hashlib.sha1(uploaded_bytes).hexdigest()
    bundled = (args.csv.name == BUNDLED_SAMPLE_NAME
               and revision == BUNDLED_SAMPLE_REVISION)
    name = upload_name(args.csv.name, revision)
    # A catalog row can exist after an upload fails later in ingestion.
    # Confirm the content-addressed upload before trusting its workbook entry.
    status, uploaded = request(
        session, "POST", f"{base}/api/documents/upload",
        files={"file": (name, uploaded_bytes, mime)})
    if status not in (200, 201):
        message = f"REFUSED: upload returned {status}: {uploaded}"
        if 500 <= status < 600:
            message += (
                "\nCheck the Atom backend log for the upload error. If the first "
                "upload could not prepare the FastEmbed files, let the backend "
                "retrieve them or use a prepared local cache. After fixing the "
                "cause, rerun make sample. This attempt stopped before creating "
                "the sample agent or assignment."
            )
        raise SystemExit(message)

    source = find_source(session, base, name, revision)
    agent_id = find_agent(
        session, base, "Sample Quote Analyst", workspace_id)
    teach(session, base, agent_id)

    objective = "Sum Price for the sample quote sheet"
    payload = {
        "objective": objective,
        "agent_id": agent_id,
        "sources": [{
            "kind": source.get("kind") or "workbook",
            "dataset_name": source.get("dataset_name"),
            "source": source.get("source"),
            "external_id": source.get("external_id"),
            "source_version": source.get("source_version"),
            "sheet": source.get("sheet"),
        }],
        "deliverables": [{"kind": "document", "description": objective}],
        "calculation": {"aggregate": {"operation": "sum",
                                      "value_column": "Price"}},
        "task_context": {"business_category": "sales",
                         "qualification": "sample"},
    }
    # The server binds this receipt to its authenticated actor and scope, and
    # replay inspects the original run without launching another assignment.
    material = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    payload["idempotency_key"] = (
        f"sample-workspace-v1:{hashlib.sha256(material.encode()).hexdigest()}")
    try:
        status, started = request(
            session, "POST", f"{base}/api/assignments", json=payload,
            timeout=(120, 180))
    except requests.exceptions.ReadTimeout:
        raise SystemExit(
            "The assignment may still be running. Rerun make sample with the "
            "same input to check its status."
        ) from None
    if status not in (200, 201):
        raise SystemExit(
            f"REFUSED: assignment start returned {status}: {started}")
    run_id = started.get("run_id") or (started.get("run") or {}).get("id")
    if not run_id:
        raise SystemExit(f"REFUSED: assignment start returned no run id: {started}")

    detail = started
    deadline = time.time() + 180
    while time.time() < deadline:
        _, detail = request(session, "GET", f"{base}/api/assignments/{run_id}")
        detail = resolve_mapping_gaps(session, base, run_id, detail)
        assignment = detail.get("assignment") or {}
        if assignment.get("status") in ("completed", "failed", "cancelled"):
            break
        time.sleep(2)

    assignment = detail.get("assignment") or {}
    completed = assignment.get("status") == "completed"
    artifact = verify_sample_document(session, base, run_id, assignment) if completed else None
    error = None
    if not completed:
        error = f"Assignment ended with status {assignment.get('status')!r}."
    elif artifact is None:
        error = "The completed assignment has no verified document download."
    elif bundled:
        error = verify_bundled_sample(source, assignment)
    result = {
        "schema": "atom-sample-workspace-1",
        "status": "failed" if error else "passed",
        "backend": base,
        "frontend": args.frontend,
        "agent_id": agent_id,
        "run_id": run_id,
        "objective": objective,
        "assignment_status": assignment.get("status"),
        "source": {
            "dataset_name": source.get("dataset_name"),
            "sheet": source.get("sheet"),
            "rows": source.get("row_count"),
            "columns": source.get("columns"),
            "source_version": source.get("source_version"),
        },
        "result_value": next((_json_result_value(step.get("result_value"))
                              for step in _assignment_steps(assignment)
                              if step.get("step_id") == "source-1"), None),
        "artifacts": [artifact] if artifact else [],
        **({"error": error} if error else {}),
        "open_in_ui": (
            f"{args.frontend.rstrip('/')}/assignments?"
            f"{urlencode({'run': run_id})}"),
        "teaching": "editable in the employee's Training panel",
        "controlled_effects": "none (this sample is read + local document only)",
    }
    print(json.dumps(result, indent=2, default=str, allow_nan=False))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
