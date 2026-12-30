"""End-to-end repair-service quotes through the real assignment routes.

The synthetic rate card lives in the assignment catalog as a real Parquet
sheet.  The model proposal/adaptation seams are deterministic, but the reads,
catalog price lookup, calculation, tax, documents and reply draft are the
product's real implementations.
"""
from __future__ import annotations

import copy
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


_INTERNAL_SOURCE_IDENTIFIERS = (
    SERVICE_FILE, SERVICE_DATASET, SERVICE_SHEET, SERVICE_ENTRY_ID,
)


def _assert_customer_copy_excludes_internal_source_ids(text):
    """Customer Word/reply content excludes internal source identifiers.

    These identifiers belong in the internal audit evidence, not in the
    customer-facing quote document, draft or download.
    """
    for marker in _INTERNAL_SOURCE_IDENTIFIERS:
        assert marker not in text, (marker, text)


def _assert_private_source_evidence(assignment):
    """Internal audit evidence contains source identifiers by design.

    The assignment's internal steps and calculation receipt retain the private
    workbook/source identity for audit. Customer-copy exclusion is asserted
    separately against the actual Word text and draft/download text by
    ``_assert_customer_copy_excludes_internal_source_ids``.
    """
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
        marker in internal for marker in _INTERNAL_SOURCE_IDENTIFIERS
    ), assignment["steps"]


def _assert_internal_workbook_audit_evidence(text, assignment):
    """The internal workbook audit Word artifact keeps private lineage.

    This is the internal audit artifact, not the customer copy: it
    intentionally records the workbook filename and source identifiers.
    """
    for marker in _INTERNAL_SOURCE_IDENTIFIERS:
        assert marker in text, (marker, text)
    _assert_private_source_evidence(assignment)


def _is_customer_facing_quote_document(assignment):
    """Whether the Word output is the customer-facing paired quote copy."""
    provenance = assignment.get("provenance") or {}
    if provenance.get("requested_output") == "document_reply":
        return True
    return any(
        step.get("adapter") == "email.draft"
        and (step.get("inputs") or {}).get("reply_from_total") is True
        for step in assignment.get("steps") or []
    )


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
    if _is_customer_facing_quote_document(assignment):
        _assert_customer_copy_excludes_internal_source_ids(text)
        _assert_private_source_evidence(assignment)
    else:
        _assert_internal_workbook_audit_evidence(text, assignment)
    return document


def _assert_quote_item_correction_revision(before, response_body, final):
    """Correction advances one revision; normal quote continuation may add one.

    The mutation receipt names the exact correction revision immediately
    after the pre-correction revision. A later normal quote continuation may
    adopt one more plan revision only when the response records that applied
    continuation round.
    """
    receipt = response_body.get("quote_item_correction") or {}
    assert receipt.get("status") == "corrected", receipt
    assert receipt.get("affected_steps"), receipt
    correction_revision = receipt.get("plan_revision")
    assert isinstance(correction_revision, int) and not isinstance(
        correction_revision, bool), receipt
    assert correction_revision == int(before["plan_revision"]) + 1, (
        correction_revision, before["plan_revision"], receipt)
    final_revision = int(final["plan_revision"])
    if final_revision == correction_revision:
        return receipt
    assert final_revision == correction_revision + 1, (
        final_revision, correction_revision, receipt)
    rounds = response_body.get("adaptive_rounds") or []
    assert any(
        round_record.get("decision") == "replan"
        and round_record.get("adoption_status") == "applied"
        and round_record.get("work_request_operation") == "quote_calculation"
        and round_record.get("execution_status") == "completed"
        for round_record in rounds
    ), (final_revision, correction_revision, rounds)
    return receipt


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
    _assert_customer_copy_excludes_internal_source_ids(
        f"{draft['subject']}\n{draft['body']}")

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
    _assert_customer_copy_excludes_internal_source_ids(download.text)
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


def _step_summary_for_test(assignment):
    return [
        {
            "step_id": step.get("step_id"),
            "adapter": step.get("adapter"),
            "status": step.get("status"),
            "failure": step.get("failure"),
        }
        for step in assignment.get("steps") or []
    ]


@pytest.mark.parametrize("case", ["missing", "ambiguous"])
def test_quote_item_gap_correction_refreshes_exact_read_in_place(
        route_env, tmp_path, monkeypatch, case):
    """A requester correction refreshes only the affected read and line IDs."""
    base = _service_rate_rows()
    replacement = {
        "Item Number": "LAB-02", "Description": "Replacement repair labour",
        "Unit": "hour", "Unit Price": 150.0, "Currency": "CAD",
        "__sheet_row": 6,
    }
    if case == "missing":
        rows = [dict(row) for row in base
                if row["Item Number"] != "LAB-01"]
        rows.append({**replacement, "__sheet_row": 5})
    else:
        duplicate = next(
            row for row in base if row["Item Number"] == "LAB-01")
        rows = [
            *[dict(row) for row in base],
            {**duplicate, "Description": "Duplicate repair labour",
             "__sheet_row": 5},
            replacement,
        ]
    _write_service_rate_card(route_env, tmp_path, monkeypatch, rows)
    _install_deterministic_quote_agent(monkeypatch)

    response = _request_service_quote(
        route_env, REPEAT_LINES, requested_output="document",
        objective=(
            "Prepare the repair-service quote that needs a corrected item ID"))
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    lifecycle = route_env["lifecycle"]
    before = copy.deepcopy(lifecycle.get_assignment(run_id))
    assert before["status"] != "completed", _step_summary_for_test(before)
    questions = open_unresolved_questions(lifecycle.get_task(run_id))
    assert len(questions) == 1, (questions, before)
    question = questions[0]
    question_inputs = question.get("inputs") or {}
    assert question.get("concept") == "quote_item"
    if case == "missing":
        assert question_inputs.get("missing_items") == ["LAB-01"]
        assert question_inputs.get("duplicate_items") == []
    else:
        assert question_inputs.get("missing_items") == []
        assert question_inputs.get("duplicate_items") == ["LAB-01"]
        assert question_inputs.get("duplicate_match_counts") == {"LAB-01": 2}
    before_terms = copy.deepcopy(before["teaching_snapshot"]["terms"])
    evidence = "Requester reviewed the current rate card and selected LAB-02."
    resolved = route_env["client"].post(
        f"/api/assignments/{run_id}/gaps/{question['question_id']}/resolve",
        json={"item_ids": {"LAB-01": "LAB-02"}, "evidence": evidence})
    assert resolved.status_code == 200, resolved.text
    resolved_body = resolved.json()
    frozen_assignment = resolved_body.get("assignment") or {}
    assert frozen_assignment.get("status") == "completed", resolved_body
    assert resolved_body.get("open_gaps") == [], resolved_body

    corrected_lines = copy.deepcopy(REPEAT_LINES)
    corrected_lines[0]["item_id"] = "LAB-02"
    corrected_rates = {**SERVICE_RATES, "LAB-02": "150.00"}
    expected = _independent_quote(corrected_lines, corrected_rates)
    assert expected == ("617.50", "80.28", "697.78")
    final = lifecycle.get_assignment(run_id)
    assert final["status"] == "completed", (
        final["status"], _step_summary_for_test(final),
        resolved.json())
    assert final["assignment_id"] == before["assignment_id"]
    _assert_quote_item_correction_revision(before, resolved_body, final)
    assert resolved_body["run_id"] == run_id
    quotes = [
        step for step in final["steps"]
        if step.get("adapter") == "quote.calculate"
    ]
    assert len(quotes) == 1, quotes
    assert quotes[0]["status"] == "applied", quotes[0]
    assert quotes[0]["result"]["value"] == expected[2], quotes[0]
    receipt = quotes[0]["result"]["calculation_receipt"]
    assert receipt["currency"] == "CAD", receipt
    assert receipt["subtotal"] == expected[0], receipt
    assert receipt["total"] == expected[2], receipt
    assert open_unresolved_questions(lifecycle.get_task(run_id)) == []
    detail = route_env["client"].get(f"/api/assignments/{run_id}")
    assert detail.status_code == 200 and detail.json()["open_gaps"] == []
    _assert_word_document(
        final, expected[2], lines=corrected_lines, rates=corrected_rates)

    provenance = final["provenance"]
    final_prov_lines = provenance["requested_quote_lines"]["lines"]
    assert [line["item_id"] for line in final_prov_lines] == [
        "LAB-02", "VISIT-01", "PART-01"]
    assert [line["item_id"] for line in provenance["quote_lines"]] == [
        "LAB-02", "VISIT-01", "PART-01"]
    for original, corrected in zip(REPEAT_LINES, final_prov_lines):
        for key in ("quantity", "unit", "price_basis", "pack_size",
                    "currency"):
            assert corrected[key] == original[key], (key, corrected)
    assert final["teaching_snapshot"]["terms"] == before_terms
    assert (final["teaching_snapshot"]["terms_digest"]
            == before["teaching_snapshot"]["terms_digest"])

    corrections = provenance["quote_item_corrections"]
    assert len(corrections) == 1, corrections
    correction = corrections[0]
    assert correction["question_id"] == question["question_id"]
    assert correction["previous_requested_items"] == [
        "LAB-01", "VISIT-01", "PART-01"]
    assert correction["requested_items"] == [
        "LAB-02", "VISIT-01", "PART-01"]
    assert correction["item_corrections"] == {"LAB-01": "LAB-02"}
    assert correction["evidence"] == evidence
    assert correction["corrected_by"] == provenance["requester_id"]
    assert correction["previous_read_result_digest"]
    before_binding = before["sources"][0]["binding"]
    final_binding = final["sources"][0]["binding"]
    for key in ("resource_id", "dataset_name", "external_id", "sheet"):
        assert final_binding[key] == before_binding[key]
    assert final_binding["source_version"] == correction["source_version"]
    decisions = lifecycle.runs.get_decisions(run_id)
    assert any(
        entry.get("kind") == "assignment"
        and question["question_id"] in str(entry.get("rationale") or "")
        and "LAB-01 -> LAB-02" in str(entry.get("rationale") or "")
        for entry in decisions
    ), decisions
    audit_text = json.dumps(final, sort_keys=True, default=str)
    assert correction["previous_read_result_digest"] in audit_text
    assert "LAB-01" in audit_text

    reads = [
        step for step in final["steps"]
        if step.get("adapter") == "dataset.read"
        and not step.get("historical_result")
    ]
    assert len(reads) == 1, reads
    refreshed = reads[0]
    assert refreshed["status"] == "applied", refreshed
    assert refreshed["inputs"]["filters"] == [{
        "column": "Item Number",
        "operator": "in",
        "value": ["LAB-02", "VISIT-01", "PART-01"],
    }]
    assert sorted(
        row["Item Number"] for row in refreshed["result"]["rows"]
    ) == ["LAB-02", "PART-01", "VISIT-01"]
    before_read = next(
        step for step in before["steps"]
        if step.get("step_id") == question_inputs.get("source_step_id"))
    assert any(
        prior.get("plan_revision") == before["plan_revision"]
        and prior.get("status") == "applied"
        and prior.get("result") == before_read["result"]
        for prior in refreshed.get("prior_results") or []
    ), refreshed.get("prior_results")


@pytest.mark.parametrize("corrected_item_id", ["LAB-02", "LAB-01"])
def test_quote_item_gap_rejects_unverified_replacement_then_retry_unique(
        route_env, tmp_path, monkeypatch, corrected_item_id):
    """Ambiguous replacement is refused before mutation; a unique retry wins."""
    rows = [
        row for row in _service_rate_rows()
        if row["Item Number"] != "LAB-01"
    ]
    visit = next(row for row in rows if row["Item Number"] == "VISIT-01")
    rows.append({**visit, "__sheet_row": 7})
    rows.extend([
        {
            "Item Number": "LAB-02", "Description": "Replacement rate A",
            "Unit": "hour", "Unit Price": 150.0, "Currency": "CAD",
            "__sheet_row": 5,
        },
        {
            "Item Number": "LAB-02", "Description": "Replacement rate B",
            "Unit": "hour", "Unit Price": 175.0, "Currency": "CAD",
            "__sheet_row": 6,
        },
    ])
    _write_service_rate_card(route_env, tmp_path, monkeypatch, rows)
    _install_deterministic_quote_agent(monkeypatch)
    response = _request_service_quote(
        route_env, REPEAT_LINES, requested_output="document",
        objective=(
            "Prepare the repair-service quote with an unverified replacement"))
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    lifecycle = route_env["lifecycle"]
    questions = open_unresolved_questions(lifecycle.get_task(run_id))
    assert len(questions) == 1, questions
    question = questions[0]
    assert question.get("concept") == "quote_item"
    assert (question.get("inputs") or {}).get("missing_items") == ["LAB-01"]
    assert question["inputs"]["duplicate_items"] == ["VISIT-01"]
    before = copy.deepcopy(lifecycle.get_assignment(run_id))
    evidence = "Requester selected LAB-02 from the authorized rate card."
    correction_payload = {
        "item_ids": {"LAB-01": "LAB-02", "VISIT-01": "VISIT-01"}, "evidence": evidence,
    }
    url = f"/api/assignments/{run_id}/gaps/{question['question_id']}/resolve"

    refused = route_env["client"].post(url, json=correction_payload)
    assert refused.status_code == 409, refused.text
    refused_detail = refused.json()["detail"]
    assert refused_detail.get("error") == "quote_item_correction_refused"
    assert set(refused_detail.get("duplicate_items") or []) == {"LAB-02", "VISIT-01"}
    assert refused_detail.get("duplicate_match_counts") == {"LAB-02": 2, "VISIT-01": 2}
    unchanged = lifecycle.get_assignment(run_id)
    assert unchanged["status"] != "completed"
    assert unchanged["plan_revision"] == before["plan_revision"]
    assert not any(
        step.get("adapter") == "quote.calculate"
        and step.get("status") == "applied"
        for step in unchanged["steps"])
    assert unchanged["provenance"]["requested_quote_lines"]["lines"][0][
        "item_id"] == "LAB-01"
    assert not unchanged["provenance"].get("quote_item_corrections")
    still_open = open_unresolved_questions(lifecycle.get_task(run_id))
    assert len(still_open) == 1, still_open
    assert still_open[0]["question_id"] == question["question_id"]
    assert still_open[0]["status"] == "open"
    assert unchanged["sources"] == before["sources"]
    assert unchanged["teaching_snapshot"] == before["teaching_snapshot"]

    corrected_rows = [
        row for row in _service_rate_rows()
        if row["Item Number"] != "LAB-01"
    ]
    corrected_rows.append({
        "Item Number": corrected_item_id, "Description": "Verified repair labour",
        "Unit": "hour", "Unit Price": 150.0, "Currency": "CAD",
        "__sheet_row": 5,
    })
    _write_service_rate_card(route_env, tmp_path, monkeypatch, corrected_rows)
    mapping = {"LAB-01": corrected_item_id, "VISIT-01": "VISIT-01"}
    retried = route_env["client"].post(
        url, json={"item_ids": mapping, "evidence": "Requester corrected the rate card."})
    assert retried.status_code == 200, retried.text
    retried_body = retried.json()
    assert (retried_body.get("assignment") or {}).get("status") == "completed", (
        retried_body)
    assert retried_body.get("open_gaps") == [], retried_body
    assert retried_body.get("run_id") == run_id
    corrected_lines = copy.deepcopy(REPEAT_LINES)
    corrected_lines[0]["item_id"] = corrected_item_id
    corrected_rates = {**SERVICE_RATES, corrected_item_id: "150.00"}
    expected = _independent_quote(corrected_lines, corrected_rates)
    assert expected == ("617.50", "80.28", "697.78")
    final = lifecycle.get_assignment(run_id)
    assert final["status"] == "completed", (
        final["status"], _step_summary_for_test(final), retried.json())
    assert final["assignment_id"] == before["assignment_id"]
    _assert_quote_item_correction_revision(before, retried_body, final)
    quotes = [
        step for step in final["steps"]
        if step.get("adapter") == "quote.calculate"
    ]
    assert len(quotes) == 1 and quotes[0]["status"] == "applied", quotes
    assert quotes[0]["result"]["value"] == expected[2], quotes[0]
    assert open_unresolved_questions(lifecycle.get_task(run_id)) == []
    correction = final["provenance"]["quote_item_corrections"][0]
    assert correction["previous_source_version"] != correction["source_version"]
    assert correction["item_corrections"] == mapping
    before_binding = before["sources"][0]["binding"]
    final_binding = final["sources"][0]["binding"]
    for key in ("resource_id", "dataset_name", "external_id", "sheet"):
        assert final_binding[key] == before_binding[key]
    assert final_binding["source_version"] == correction["source_version"]
    decisions = lifecycle.runs.get_decisions(run_id)
    assert any(
        entry.get("kind") == "assignment"
        and question["question_id"] in str(entry.get("rationale") or "")
        and f"LAB-01 -> {corrected_item_id}" in str(entry.get("rationale") or "")
        for entry in decisions
    ), decisions
    refreshed = next(
        step for step in final["steps"]
        if step.get("adapter") == "dataset.read"
        and not step.get("historical_result"))
    before_read = next(
        step for step in before["steps"]
        if step.get("step_id") == refreshed["step_id"])
    assert any(
        prior.get("plan_revision") == before["plan_revision"]
        and prior.get("status") == "applied"
        and prior.get("result") == before_read["result"]
        for prior in refreshed.get("prior_results") or []
    ), refreshed.get("prior_results")
    _assert_word_document(
        final, expected[2], lines=corrected_lines, rates=corrected_rates)


def test_quote_item_gap_long_mapping_retry_is_idempotent(
        route_env, tmp_path, monkeypatch):
    """A long structured mapping replays by durable identity, not a 400-char prefix."""
    lines = [
        {**REPEAT_LINES[0], "item_id": f"OLD-LAB-{number}"}
        for number in range(1, 6)
    ]
    mapping = {
        line["item_id"]: f"NEW-LAB-{number}-" + ("X" * 85)
        for number, line in enumerate(lines, 1)
    }
    rows = [
        {
            "Item Number": replacement,
            "Description": "Replacement labour ID",
            "Unit": "hour", "Unit Price": 150.0, "Currency": "CAD",
            "__sheet_row": number + 1,
        }
        for number, replacement in enumerate(mapping.values(), 1)
    ]
    lines.append(dict(REPEAT_LINES[1]))
    rows.append({
        **next(row for row in _service_rate_rows() if row["Item Number"] == "VISIT-01"),
        "__sheet_row": 7,
    })
    _write_service_rate_card(route_env, tmp_path, monkeypatch, rows)
    _install_deterministic_quote_agent(monkeypatch)
    response = _request_service_quote(
        route_env, lines, requested_output="document",
        objective=(
            "Prepare the repair-service quote with several corrected item IDs"))
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    lifecycle = route_env["lifecycle"]
    questions = open_unresolved_questions(lifecycle.get_task(run_id))
    assert len(questions) == 1, questions
    question = questions[0]
    assert (question.get("inputs") or {}).get("missing_items") == list(mapping)
    payload = {
        "item_ids": mapping,
        "evidence": "Requester confirmed all five replacement IDs against the rate card.",
    }
    assert len(
        "Corrected quote item IDs "
        + json.dumps(payload["item_ids"], sort_keys=True)) > 400
    url = f"/api/assignments/{run_id}/gaps/{question['question_id']}/resolve"
    first = route_env["client"].post(url, json=payload)
    assert first.status_code == 200, first.text
    final = lifecycle.get_assignment(run_id)
    assert final["status"] == "completed", (
        final["status"], _step_summary_for_test(final), first.text)
    corrections = final["provenance"]["quote_item_corrections"]
    assert len(corrections) == 1, corrections
    assert corrections[0]["item_corrections"] == mapping
    assert corrections[0]["resolution_identity"], corrections[0]
    task = lifecycle.get_task(run_id)
    resolved_question = next(
        item for item in (task.get("task_revision") or {}).get(
            "unresolved") or []
        if item.get("question_id") == question["question_id"])
    assert resolved_question["status"] == "resolved"
    assert len(str(resolved_question.get("resolution") or "")) <= 400
    assert len(str(resolved_question.get("resolution_value") or "")) <= 400

    retried = route_env["client"].post(url, json=payload)
    assert retried.status_code == 200, retried.text
    retried_body = retried.json()
    assert retried_body.get("status") == "already_resolved", retried_body
    assert (retried_body.get("assignment") or {}).get("status") == "completed"
    assert retried_body.get("open_gaps") == []
    after = lifecycle.get_assignment(run_id)
    assert after["plan_revision"] == final["plan_revision"]
    assert len(after["provenance"]["quote_item_corrections"]) == 1

    changed_resolution = route_env["client"].post(
        url, json={**payload, "resolution": "A different answer for the mapping."})
    assert changed_resolution.status_code == 409, changed_resolution.text
    assert changed_resolution.json()["detail"] == (
        "The gap was already resolved with a different answer")
    assert len(lifecycle.get_assignment(run_id)["provenance"][
        "quote_item_corrections"]) == 1
