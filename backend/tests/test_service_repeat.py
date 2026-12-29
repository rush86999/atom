"""End-to-end repair-service quotes through the real assignment routes.

The synthetic rate card lives in the assignment catalog as a real Parquet
sheet.  The model proposal/adaptation seams are deterministic, but the reads,
catalog price lookup, calculation, tax, documents and reply draft are the
product's real implementations.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import docx
import pandas as pd
import pytest

from core.models import DatasetEntry, IntegrationToken
from core.task_lifecycle import open_unresolved_questions
from tests.test_assignment_routes import route_env  # noqa: F401


SERVICE_DATASET = "repair_service_rate_card"
SERVICE_SHEET = "Service Rates"
SERVICE_FILE = "repair-service-rate-card.xlsx"
SERVICE_ENTRY_ID = "repair-service-rate-entry"
TAX_RATE = Decimal("0.13")
CENT = Decimal("0.01")

SERVICE_RATES = {
    "LAB-01": "120.00",
    "VISIT-01": "80.00",
    "PART-01": "45.00",
}

FIRST_LINES = [
    {
        "item_id": "LAB-01", "quantity": "1.25", "unit": "hour",
        "price_basis": "rate", "pack_size": 1, "currency": "CAD",
    },
    {
        "item_id": "VISIT-01", "quantity": "1", "unit": "visit",
        "price_basis": "rate", "pack_size": 1, "currency": "CAD",
    },
    {
        "item_id": "PART-01", "quantity": "2", "unit": "each",
        "price_basis": "rate", "pack_size": 1, "currency": "CAD",
    },
]

REPEAT_LINES = [
    {
        "item_id": "LAB-01", "quantity": "2.75", "unit": "hour",
        "price_basis": "rate", "pack_size": 1, "currency": "CAD",
    },
    {
        "item_id": "VISIT-01", "quantity": "2", "unit": "visit",
        "price_basis": "rate", "pack_size": 1, "currency": "CAD",
    },
    {
        "item_id": "PART-01", "quantity": "1", "unit": "each",
        "price_basis": "rate", "pack_size": 1, "currency": "CAD",
    },
]


def _service_rate_rows():
    return [
        {
            "Item Number": "LAB-01", "Description": "Repair labour",
            "Unit": "hour", "Unit Price": 120.0, "Currency": "CAD",
            "__sheet_row": 2,
        },
        {
            "Item Number": "VISIT-01", "Description": "Site visit",
            "Unit": "visit", "Unit Price": 80.0, "Currency": "CAD",
            "__sheet_row": 3,
        },
        {
            "Item Number": "PART-01", "Description": "Replacement part",
            "Unit": "each", "Unit Price": 45.0, "Currency": "CAD",
            "__sheet_row": 4,
        },
    ]


def _write_service_rate_card(route_env, tmp_path, monkeypatch, rows):
    """Materialize the authorized synthetic service rate card in the catalog."""
    monkeypatch.setenv("ATOM_DATA_DIR", str(tmp_path))
    root = tmp_path / "sheet_datasets"
    root.mkdir(parents=True, exist_ok=True)
    parquet = root / "repair-service-rates.parquet"
    frame = pd.DataFrame(rows)
    frame.to_parquet(parquet, index=False)
    content_hash = hashlib.sha256(json.dumps(
        rows, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:40]
    columns = [
        {
            "name": column,
            "samples": [
                value.item() if hasattr(value, "item") else value
                for value in frame[column].head(2).tolist()
            ],
        }
        for column in frame.columns
    ]
    coverage = {
        "known": True,
        "source_row_count": len(frame),
        "materialized_row_count": len(frame),
        "truncated": False,
    }
    db = route_env["db"]
    entry = db.query(DatasetEntry).filter(
        DatasetEntry.id == SERVICE_ENTRY_ID).first()
    if entry is None:
        entry = DatasetEntry(
            id=SERVICE_ENTRY_ID,
            workspace_id="ws-1", tenant_id="tenant-1", created_by="lead-1",
            source_kind="file", source="onedrive",
            external_id="repair-service-rates-drive-1",
            file_name=SERVICE_FILE, content_hash=content_hash,
            entity_name=SERVICE_SHEET, dataset_name=SERVICE_DATASET,
            parquet_path=str(parquet), row_count=len(frame),
            column_count=len(frame.columns),
            columns_json={"columns": columns, "coverage": coverage},
            ingested_at=datetime.now() + timedelta(minutes=5),
            status="active",
        )
        db.add(entry)
    else:
        entry.content_hash = content_hash
        entry.row_count = len(frame)
        entry.column_count = len(frame.columns)
        entry.columns_json = {"columns": columns, "coverage": coverage}
        entry.parquet_path = str(parquet)
        entry.status = "active"
    token = db.query(IntegrationToken).filter(
        IntegrationToken.user_id == "lead-1",
        IntegrationToken.provider == "onedrive",
    ).first()
    if token is None:
        db.add(IntegrationToken(
            id="token-repair-service-rate", tenant_id="tenant-1",
            user_id="lead-1", workspace_id="ws-1", provider="onedrive",
            access_token="controlled-acceptance-not-a-secret",
            status="active",
        ))
    db.commit()
    return entry


def _install_deterministic_quote_agent(monkeypatch):
    """Stub only model planning; leave reads, lookup and arithmetic real."""
    from core.employee_adaptation import WorkAdaptationProposal
    from core.employee_work_requests import (
        MoneyTerm, QuoteCalculationRequest, TaxTerm,
    )

    async def discovery(context, **_kwargs):
        unread = [
            source for source in context.get("sources") or []
            if not source.get("read")
        ]
        if not unread:
            return {
                "proposal": {
                    "proposal_kind": "evidence_read",
                    "reason": "The authorized service rate card is already read.",
                    "evidence_reads": [],
                },
                "source": "model",
                "technical_fallback": False,
                "errors": [],
            }
        chosen = unread[0]
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the authorized service rate card.",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the repair-service rate card",
                    "source_id": chosen["source_id"],
                }],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    async def adaptation(context, observations, **_kwargs):
        tabular = next(
            (item for item in observations if item.get("shape") == "tabular"),
            observations[0],
        )
        request = QuoteCalculationRequest(
            operation="quote_calculation",
            mode="catalog",
            source_step_id=str(tabular.get("step_id") or "source-1"),
            price_lookup={
                "item_column": "Item Number",
                "price_column": "Unit Price",
                "currency_column": "Currency",
            },
            currency="CAD",
            freight=MoneyTerm(value="0.00", authority_ref="freight"),
            tax=TaxTerm(
                basis="rate", value="0.13",
                authority_ref="tax_rate",
            ),
            reason=(
                "Price the requested repair-service lines from the "
                "authorized service rate card."
            ),
        )
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason="The accepted rate-card rows support the service quote.",
                observation_ids=[
                    item["observation_id"] for item in observations],
                work_request=request,
            ).model_dump(),
            "source": "model",
            "technical_fallback": False,
            "errors": [],
            "attempt_id": "repair-service-quote-1",
        }

    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work", discovery)
    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", adaptation)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())


def _request_service_quote(
    route_env, lines, *, requested_output=None,
    idempotency_key=None, objective=None,
):
    payload = {
        "objective": objective or (
            "Prepare a repair-service quote from the authorized service "
            "rate card"),
        "sources": [{
            "kind": "workbook",
            "dataset_name": SERVICE_DATASET,
            "sheet": SERVICE_SHEET,
        }],
        "quote_lines": [dict(line) for line in lines],
        "quote_item_column": "Item Number",
        "authorized_actions": ["retrieve", "calculate"],
        "teaching_terms": {
            "currency": "CAD",
            "freight": "0.00",
            "tax_basis": "rate",
            "tax_rate": "0.13",
        },
        "use_model": True,
    }
    if requested_output:
        payload["requested_output"] = requested_output
    if idempotency_key is not None:
        payload["idempotency_key"] = idempotency_key
    return route_env["client"].post(
        "/api/assignments/from-objective", json=payload)


def _independent_quote(lines, rates, *, tax_rate=TAX_RATE):
    """Independent service arithmetic; no product calculation helper is used."""
    subtotal = sum(
        (Decimal(str(line["quantity"])) * Decimal(str(rates[line["item_id"]]))
         for line in lines),
        Decimal("0"),
    ).quantize(CENT, rounding=ROUND_HALF_UP)
    tax = (subtotal * tax_rate).quantize(CENT, rounding=ROUND_HALF_UP)
    total = (subtotal + tax).quantize(CENT, rounding=ROUND_HALF_UP)
    return f"{subtotal:.2f}", f"{tax:.2f}", f"{total:.2f}"


def _document_text(path):
    document = docx.Document(str(path))
    text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    for table in document.tables:
        for row in table.rows:
            text += "\n" + " | ".join(cell.text for cell in row.cells)
    return text


def _assert_completed_quote(route_env, response, expected):
    expected_subtotal, _expected_tax, expected_total = expected
    assert response.status_code == 200, response.text
    body = response.json()
    run_id = body["run_id"]
    lifecycle = route_env["lifecycle"]
    assignment = lifecycle.get_assignment(run_id)
    assert assignment["status"] == "completed", assignment
    quotes = [
        step for step in assignment["steps"]
        if step.get("adapter") == "quote.calculate"
    ]
    assert len(quotes) == 1, quotes
    calculation = quotes[0]
    assert calculation["status"] == "applied", calculation
    assert calculation["result"]["value"] == expected_total, calculation
    receipt = calculation["result"]["calculation_receipt"]
    assert receipt["currency"] == "CAD", receipt
    assert receipt["subtotal"] == expected_subtotal, receipt
    assert receipt["total"] == expected_total, receipt

    task = lifecycle.get_task(run_id)
    assert open_unresolved_questions(task) == [], task
    detail = route_env["client"].get(f"/api/assignments/{run_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["open_gaps"] == []
    assert not any(
        step.get("adapter") in ("email.send", "test.route.send")
        or step.get("effect") == "external"
        for step in assignment["steps"]
    )
    return run_id, assignment, calculation


def _expected_line_amounts(lines, rates):
    return [
        (Decimal(str(line["quantity"])) * Decimal(str(rates[line["item_id"]]))
         ).quantize(CENT, rounding=ROUND_HALF_UP)
        for line in lines
    ]


def _assert_private_source_evidence(assignment):
    """The private workbook is evidenced internally, not in the customer copy."""
    evidence = []
    for step in assignment["steps"]:
        adapter = str(step.get("adapter") or "")
        result = step.get("result") or {}
        if adapter == "quote.calculate":
            evidence.append(json.dumps(
                result.get("calculation_receipt") or {},
                sort_keys=True, default=str))
        elif adapter not in ("email.draft", "email.send", "test.route.send"):
            evidence.append(json.dumps(
                step, sort_keys=True, default=str))
    internal = "\n".join(evidence)
    assert any(
        marker in internal
        for marker in (
            SERVICE_FILE, SERVICE_DATASET, SERVICE_SHEET, SERVICE_ENTRY_ID,
        )
    ), assignment["steps"]


def _assert_word_document(
        assignment, expected_total, *, lines, rates, tax_rate=TAX_RATE):
    documents = [
        item for item in assignment["deliverables"]
        if item.get("kind") == "document"
    ]
    assert len(documents) == 1, documents
    document = documents[0]
    assert document["status"] == "applied", document
    path = Path(document["artifact_path"])
    assert path.is_file() and path.suffix == ".docx", document
    text = _document_text(path)
    subtotal, tax, total = _independent_quote(
        lines, rates, tax_rate=tax_rate)
    assert total == expected_total
    for amount in _expected_line_amounts(lines, rates):
        assert f"{amount:.2f}" in text, text
    assert subtotal in text, text
    assert tax in text, text
    assert total in text, text
    _assert_private_source_evidence(assignment)
    return document


def test_repeat_repair_service_quotes_use_rate_card_tax_and_no_questions(
        route_env, tmp_path, monkeypatch):
    """First and repeat repair quotes use current rates, tax and quantities."""
    _write_service_rate_card(
        route_env, tmp_path, monkeypatch, _service_rate_rows())
    _install_deterministic_quote_agent(monkeypatch)

    first_expected = _independent_quote(FIRST_LINES, SERVICE_RATES)
    assert first_expected == ("320.00", "41.60", "361.60")
    first_response = _request_service_quote(
        route_env, FIRST_LINES, requested_output="document",
        objective=(
            "Prepare the first repair-service quote from the authorized "
            "service rate card"),
    )
    first_run_id, first_assignment, _first_calc = _assert_completed_quote(
        route_env, first_response, first_expected)
    first_document = _assert_word_document(
        first_assignment, first_expected[2],
        lines=FIRST_LINES, rates=SERVICE_RATES)

    repeat_expected = _independent_quote(REPEAT_LINES, SERVICE_RATES)
    assert repeat_expected == ("535.00", "69.55", "604.55")
    assert repeat_expected[2] != first_expected[2]
    repeat_response = _request_service_quote(
        route_env, REPEAT_LINES, requested_output="document",
        objective=(
            "Prepare the repeat repair-service quote for the changed "
            "quantities from the authorized service rate card"),
    )
    repeat_run_id, repeat_assignment, _repeat_calc = _assert_completed_quote(
        route_env, repeat_response, repeat_expected)
    assert repeat_run_id != first_run_id
    assert repeat_assignment["provenance"].get("corrects_run_id") is None
    assert first_assignment["provenance"].get("corrects_run_id") is None
    repeat_document = _assert_word_document(
        repeat_assignment, repeat_expected[2],
        lines=REPEAT_LINES, rates=SERVICE_RATES)
    assert repeat_document["artifact_path"] != first_document["artifact_path"]
    assert not any(
        step.get("adapter") == "assignment.wait"
        for assignment in (first_assignment, repeat_assignment)
        for step in assignment["steps"]
    )


def test_service_quote_document_reply_is_review_only_and_unsent(
        route_env, tmp_path, monkeypatch):
    """The requested reply remains an unsent local draft beside the Word file."""
    _write_service_rate_card(
        route_env, tmp_path, monkeypatch, _service_rate_rows())
    _install_deterministic_quote_agent(monkeypatch)

    expected = _independent_quote(FIRST_LINES, SERVICE_RATES)
    assert expected == ("320.00", "41.60", "361.60")
    response = _request_service_quote(
        route_env, FIRST_LINES, requested_output="document_reply",
        idempotency_key="repair-service-review-reply-1",
        objective=(
            "Prepare the review-only repair-service quote and unsent reply "
            "from the authorized service rate card"),
    )
    run_id, assignment, _calculation = _assert_completed_quote(
        route_env, response, expected)
    assert assignment["provenance"]["requested_output"] == "document_reply"
    _assert_word_document(
        assignment, expected[2], lines=FIRST_LINES, rates=SERVICE_RATES)

    drafts = [
        item for item in assignment["deliverables"]
        if item.get("kind") == "email_draft"
    ]
    assert len(drafts) == 1, drafts
    draft_deliverable = drafts[0]
    assert draft_deliverable["status"] == "applied", draft_deliverable
    draft_steps = [
        step for step in assignment["steps"]
        if step.get("adapter") == "email.draft"
    ]
    assert len(draft_steps) == 1, draft_steps
    draft_step = draft_steps[0]
    assert draft_step["status"] == "applied", draft_step
    draft = draft_step["result"]["draft"]
    assert draft["draft_only"] is True, draft
    assert draft["send_performed"] is False, draft
    assert expected[2] in draft["body"], draft

    assert not any(
        step.get("adapter") in ("email.send", "test.route.send")
        or step.get("effect") == "external"
        for step in assignment["steps"]
    )
    assert route_env["calls"]["send"] == 0
    outbox = tmp_path / "controlled-outbox.jsonl"
    assert not outbox.exists() or not outbox.read_text().strip()

    url = (
        f"/api/assignments/{run_id}/deliverables/"
        f"{draft_deliverable['deliverable_id']}/download"
    )
    download = route_env["client"].get(url)
    assert download.status_code == 200, download.text
    assert download.text.startswith("Subject: "), download.text
    assert expected[2] in download.text, download.text
    assert route_env["calls"]["send"] == 0


@pytest.mark.parametrize("case", ["changed", "missing", "ambiguous"])
def test_repeat_service_quote_never_reuses_old_rate(
        route_env, tmp_path, monkeypatch, case):
    """A changed, missing or ambiguous service rate cannot reuse the old price."""
    base_rows = _service_rate_rows()
    _write_service_rate_card(route_env, tmp_path, monkeypatch, base_rows)
    _install_deterministic_quote_agent(monkeypatch)

    old_expected = _independent_quote(
        REPEAT_LINES, SERVICE_RATES)
    assert old_expected == ("535.00", "69.55", "604.55")
    baseline = _request_service_quote(
        route_env, REPEAT_LINES,
        objective=(
            "Prepare the baseline repair-service quote from the authorized "
            "service rate card"),
    )
    baseline_run_id, baseline_assignment, _baseline_calc = (
        _assert_completed_quote(route_env, baseline, old_expected))
    assert baseline_assignment["provenance"].get("corrects_run_id") is None

    rows = _service_rate_rows()
    if case == "changed":
        next(
            row for row in rows if row["Item Number"] == "LAB-01"
        )["Unit Price"] = 150.0
    elif case == "missing":
        rows = [
            row for row in rows if row["Item Number"] != "LAB-01"
        ]
    else:
        rows.append({
            "Item Number": "LAB-01",
            "Description": "Ambiguous second repair labour rate",
            "Unit": "hour", "Unit Price": 150.0, "Currency": "CAD",
            "__sheet_row": 5,
        })
    _write_service_rate_card(route_env, tmp_path, monkeypatch, rows)

    response = _request_service_quote(
        route_env, REPEAT_LINES,
        objective=(
            f"Prepare the repeat repair-service quote after a {case} "
            "rate-card change"),
    )

    if case == "changed":
        changed_rates = {**SERVICE_RATES, "LAB-01": "150.00"}
        changed_expected = _independent_quote(REPEAT_LINES, changed_rates)
        assert changed_expected == ("617.50", "80.28", "697.78")
        assert changed_expected[2] != old_expected[2]
        changed_run_id, changed_assignment, _calculation = (
            _assert_completed_quote(
                route_env, response, changed_expected))
        assert changed_run_id != baseline_run_id
        assert changed_assignment["provenance"].get(
            "corrects_run_id") is None
        return

    assert response.status_code == 200, response.text
    body = response.json()
    run_id = body["run_id"]
    assignment = route_env["lifecycle"].get_assignment(run_id)
    assert run_id != baseline_run_id
    assert assignment["provenance"].get("corrects_run_id") is None
    assert assignment["status"] != "completed", assignment
    quotes = [
        step for step in assignment["steps"]
        if step.get("adapter") == "quote.calculate"
    ]
    assert all(step.get("status") != "applied" for step in quotes), quotes
    assert all(
        (step.get("result") or {}).get("value") != old_expected[2]
        for step in quotes
    )
    assert old_expected[2] not in json.dumps(
        assignment, sort_keys=True, default=str)
    assert all(
        deliverable.get("status") != "applied"
        for deliverable in assignment.get("deliverables") or []
    )
    assert all(
        "adoption_error" not in round_record
        for round_record in body.get("adaptive_rounds") or []
    )
    questions = open_unresolved_questions(
        route_env["lifecycle"].get_task(run_id))
    assert len(questions) == 1, (response.text, assignment)
    question = questions[0]
    question_text = str(question.get("question") or "")
    inputs = question.get("inputs") or {}
    assert question.get("concept") == "quote_item"
    assert "LAB-01" in question_text
    assert "Item Number" in question_text
    assert f"in {SERVICE_SHEET} (Item Number)" in question_text
    assert "Which ID should I use, or should the rate card be corrected?" in (
        question_text)
    assert "resource" not in question_text.lower()
    assert "version" not in question_text.lower()
    assert inputs.get("source_step_id") == "source-1"
    assert inputs.get("item_column") == "Item Number"
    assert inputs.get("sheet") == SERVICE_SHEET
    assert inputs.get("resource_id")
    assert inputs.get("source_version")
    assert inputs.get("requested_items") == [
        "LAB-01", "VISIT-01", "PART-01"]
    assert inputs.get("requested_item_count") == 3
    if case == "missing":
        assert "LAB-01 has no matching row" in question_text
        assert "multiple matching rows" not in question_text
        assert "missing" not in question_text.lower()
        assert inputs.get("missing_items") == ["LAB-01"]
        assert inputs.get("duplicate_items") == []
        assert inputs.get("observed_distinct_matched_count") == 2
    else:
        assert "LAB-01 has multiple matching rows" in question_text
        assert "no matching row" not in question_text
        assert "ambiguous" not in question_text.lower()
        assert "duplicate" not in question_text.lower()
        assert inputs.get("missing_items") == []
        assert inputs.get("duplicate_items") == ["LAB-01"]
        assert inputs.get("duplicate_match_counts") == {"LAB-01": 2}
        assert inputs.get("observed_distinct_matched_count") == 3
    assert question.get("next_action")
