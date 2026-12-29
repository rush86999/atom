"""Cross-domain service acceptance through the real assignment routes.

Two fictional service businesses are exercised end to end:

* Harbor Lantern Consulting Studio quotes a fixed-fee project plus a second
  hourly advisory line in EUR.
* Bright Ferry Cleaning Co. quotes per-visit cleaning plus an area-priced
  office line in USD.

The tests import the real signed ``route_env`` fixture, use real scoped
catalogs backed by Parquet frames, the real quote calculator, the real
Word/document compiler and the real unsent email-draft adapter. Only the
non-deterministic planning boundaries are substituted, exactly as the
neighbouring route acceptance tests do. No calculation is mocked and nothing
is ever sent.
"""
from __future__ import annotations

import copy
import hashlib
import os
import uuid
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from tests.test_assignment_routes import route_env  # noqa: F401


# ---------------------------------------------------------------------------
# Fictional service businesses and their independently stated rate cards.
# ---------------------------------------------------------------------------

CONSULTING_FIXED_FEE = "540.00"    # per project
CONSULTING_HOURLY_RATE = "90.00"   # per hour
CONSULTING_FREIGHT = "25.00"
CONSULTING_CURRENCY = "EUR"

CLEANING_VISIT_RATE = "120.00"     # per visit
CLEANING_AREA_RATE = "0.75"        # per square metre
CLEANING_TAX_RATE = "0.13"         # explicit business-specific tax rate
CLEANING_CURRENCY = "USD"

CONSULTING_BUSINESS = {
    "key": "consulting",
    "name": "Harbor Lantern Consulting Studio",
    "agent_name": "Harbor Lantern consulting desk",
    "context": {"business": "harbor-lantern-consulting"},
    "dataset_name": "harbor_lantern_rate_card",
    "sheet": "Consulting Services",
    "file_name": "harbor-lantern-rate-card.xlsx",
    "entry_id": "harbor-lantern-rate-entry",
    "external_id": "harbor-lantern-rate-drive",
    "content_hash": "1" * 40,
    "currency": CONSULTING_CURRENCY,
    "terms": {
        "currency": {"value": CONSULTING_CURRENCY},
        "freight": {
            "value": CONSULTING_FREIGHT, "currency": CONSULTING_CURRENCY},
        "tax_basis": {"value": "none"},
    },
    "rows": [
        {
            "Item Number": "C-01",
            "Description": "Strategy workshop (fixed fee per project)",
            "Quantity": 1,
            "Unit Price": float(CONSULTING_FIXED_FEE),
            "Currency": CONSULTING_CURRENCY,
        },
        {
            "Item Number": "C-02",
            "Description": "Senior advisory (hourly)",
            "Quantity": 1,
            "Unit Price": float(CONSULTING_HOURLY_RATE),
            "Currency": CONSULTING_CURRENCY,
        },
    ],
}

CLEANING_BUSINESS = {
    "key": "cleaning",
    "name": "Bright Ferry Cleaning Co.",
    "agent_name": "Bright Ferry cleaning desk",
    "context": {"business": "bright-ferry-cleaning"},
    "dataset_name": "bright_ferry_rate_card",
    "sheet": "Cleaning Services",
    "file_name": "bright-ferry-rate-card.xlsx",
    "entry_id": "bright-ferry-rate-entry",
    "external_id": "bright-ferry-rate-drive",
    "content_hash": "2" * 40,
    "currency": CLEANING_CURRENCY,
    "terms": {
        "currency": {"value": CLEANING_CURRENCY},
        "freight": {"value": "0.00", "currency": CLEANING_CURRENCY},
        "tax_rate": {"value": CLEANING_TAX_RATE},
    },
    "rows": [
        {
            "Item Number": "H-01",
            "Description": "Standard home clean (per visit)",
            "Quantity": 1,
            "Unit Price": float(CLEANING_VISIT_RATE),
            "Currency": CLEANING_CURRENCY,
        },
        {
            "Item Number": "O-01",
            "Description": "Office common area (per square metre)",
            "Quantity": 1,
            "Unit Price": float(CLEANING_AREA_RATE),
            "Currency": CLEANING_CURRENCY,
        },
    ],
}


# ---------------------------------------------------------------------------
# Real fixture builders: scoped catalogs, employees and reviewed terms.
# ---------------------------------------------------------------------------

def _column_samples(frame):
    return [
        {
            "name": column,
            "samples": [
                value.item() if hasattr(value, "item") else value
                for value in frame[column].head(2).tolist()
            ],
        }
        for column in frame.columns
    ]


def _service_catalog(route_env, tmp_path, monkeypatch, spec):
    """A real scoped catalog entry backed by a real Parquet frame."""
    import pandas as pd

    from core.models import DatasetEntry, IntegrationToken

    monkeypatch.setenv("ATOM_DATA_DIR", str(tmp_path))
    root = tmp_path / "sheet_datasets"
    root.mkdir(parents=True, exist_ok=True)
    parquet = root / f"{spec['dataset_name']}.parquet"
    frame = pd.DataFrame(spec["rows"])
    frame["__sheet_row"] = list(range(2, len(frame) + 2))
    frame.to_parquet(parquet, index=False)
    columns = _column_samples(frame)
    coverage = {
        "known": True,
        "source_row_count": len(frame),
        "materialized_row_count": len(frame),
        "truncated": False,
    }
    entry = DatasetEntry(
        id=spec["entry_id"],
        workspace_id="ws-1", tenant_id="tenant-1", created_by="lead-1",
        source_kind="file", source="onedrive",
        external_id=spec["external_id"],
        file_name=spec["file_name"], content_hash=spec["content_hash"],
        entity_name=spec["sheet"], dataset_name=spec["dataset_name"],
        parquet_path=str(parquet), row_count=len(frame),
        column_count=len(frame.columns),
        columns_json={"columns": columns, "coverage": coverage},
        ingested_at=datetime.now() + timedelta(minutes=5),
        status="active",
    )
    route_env["db"].add(entry)
    existing = route_env["db"].query(IntegrationToken).filter(
        IntegrationToken.user_id == "lead-1",
        IntegrationToken.provider == "onedrive",
    ).first()
    if existing is None:
        route_env["db"].add(IntegrationToken(
            id="token-service-rates", tenant_id="tenant-1", user_id="lead-1",
            workspace_id="ws-1", provider="onedrive",
            access_token="controlled-acceptance-not-a-secret",
            status="active",
        ))
    route_env["db"].commit()
    return entry


def _service_agent(route_env, name):
    from core.models import AgentRegistry

    agent = AgentRegistry(
        id=f"agent-{uuid.uuid4().hex[:8]}", name=name,
        category="operations", module_path="core.generic_agent",
        class_name="GenericAgent", status="intern",
        confidence_score=0.5, configuration={}, capabilities=[],
        workspace_id="ws-1", tenant_id="tenant-1",
    )
    route_env["db"].add(agent)
    route_env["db"].commit()
    return agent.id


def _review_terms(route_env, agent_id, terms_to_review, *, context):
    """Journal owner-reviewed commercial terms for one business context."""
    from core.conversation_learning import normalize_commercial_terms
    from core.student_learning_service import journal_standing_lesson_entry

    lesson = journal_standing_lesson_entry(
        route_env["db"], agent_id,
        f"Use the reviewed commercial terms {uuid.uuid4().hex[:8]}",
        source="teacher", topic="commercial terms",
        context=dict(context),
        details={"conversation_learning": {
            "candidate_id": f"lc-service-{uuid.uuid4().hex[:8]}",
            "reviewed_by": "owner-1",
            "workspace_id": "ws-1",
            "tenant_id": "tenant-1",
            "agent_id": agent_id,
            "revision": 1,
            "digest": f"digest-{uuid.uuid4().hex}",
            "commercial_terms": normalize_commercial_terms(terms_to_review),
        }},
        workspace_id="ws-1",
    )
    assert lesson is not None
    return lesson


def _two_service_businesses(route_env, tmp_path, monkeypatch):
    world = {}
    for spec in (CONSULTING_BUSINESS, CLEANING_BUSINESS):
        entry = _service_catalog(route_env, tmp_path, monkeypatch, spec)
        agent_id = _service_agent(route_env, spec["agent_name"])
        lesson = _review_terms(
            route_env, agent_id, spec["terms"], context=spec["context"])
        world[spec["key"]] = {
            **spec, "entry": entry, "agent_id": agent_id, "lesson": lesson}
    return world


# ---------------------------------------------------------------------------
# Real objective-route drivers.
# ---------------------------------------------------------------------------

def _read_authorized_rate_card():
    async def proposal(context, **_kwargs):
        return {
            "proposal": {
                "proposal_kind": "evidence_read",
                "reason": "Read the authorized service rate card.",
                "evidence_reads": [{
                    "step_id": "evidence-1",
                    "title": "Read the service rate card",
                    "source_id": context["sources"][0]["source_id"],
                }],
            },
            "source": "model",
            "technical_fallback": False,
            "errors": [],
        }

    return proposal


def _catalog_adaptation(expected_terms):
    """Build the typed quote request from the matched reviewed terms.

    The model boundary only chooses the typed request and maps the reviewed
    values it must not change. Every amount, tax rate, freight and currency
    comes from the route-resolved reviewed terms, and the real catalog
    calculator performs all arithmetic.
    """
    from core.employee_adaptation import WorkAdaptationProposal
    from core.employee_work_requests import (
        MoneyTerm, QuoteCalculationRequest, TaxTerm,
    )

    seen = []

    async def adaptation(context, observations, *, assignment=None, **kwargs):
        assert context.get("work_request_schemas")
        terms = context["teaching"]["terms"]
        for key, lesson_id in expected_terms.items():
            entry = terms.get(key)
            assert entry is not None, (key, terms)
            assert entry["lesson_id"] == lesson_id, (key, entry)

        tabular = next(
            (item for item in observations if item.get("shape") == "tabular"),
            observations[0],
        )
        currency = terms["currency"]["value"]
        freight = terms["freight"]["value"]
        tax_basis = (terms.get("tax_basis") or {}).get("value")
        tax_rate = (terms.get("tax_rate") or {}).get("value")
        if tax_rate is not None:
            tax = TaxTerm(
                basis="rate", value=tax_rate, authority_ref="tax_rate")
        else:
            tax = TaxTerm(basis=tax_basis, authority_ref="tax_basis")
        request = QuoteCalculationRequest(
            operation="quote_calculation",
            mode="catalog",
            source_step_id=str(tabular.get("step_id") or "source-1"),
            price_lookup={
                "item_column": "Item Number",
                "price_column": "Unit Price",
                "currency_column": "Currency",
            },
            currency=currency,
            freight=MoneyTerm(value=freight, authority_ref="freight"),
            tax=tax,
            reason=(
                "Calculate the service quote from the authorized rate card "
                "and the reviewed commercial terms."),
        )
        seen.append({"terms": copy.deepcopy(terms)})
        return {
            "proposal": WorkAdaptationProposal(
                decision="replan",
                reason=(
                    "The authorized rate rows and reviewed commercial terms "
                    "support the service quote."),
                observation_ids=[
                    item["observation_id"] for item in observations],
                work_request=request).model_dump(),
            "source": "model",
            "technical_fallback": False,
            "errors": [],
            "attempt_id": f"service-domain-{uuid.uuid4().hex[:8]}",
        }

    return adaptation, seen


def _service_line(item_id, quantity, unit, currency):
    return {
        "item_id": item_id,
        "quantity": str(quantity),
        "unit": unit,
        "price_basis": "contract",
        "pack_size": 1,
        "currency": currency,
    }


def _run_objective_quote(
        route_env, monkeypatch, *, business, lines, expected_terms):
    adaptation, seen = _catalog_adaptation(expected_terms)
    monkeypatch.setattr(
        "api.assignment_routes.propose_employee_work",
        _read_authorized_rate_card())
    monkeypatch.setattr(
        "api.assignment_routes.propose_adaptation", adaptation)
    monkeypatch.setattr(
        "api.assignment_routes._employee_llm",
        lambda *_args, **_kwargs: object())
    payload = {
        "objective": (
            f"Prepare the {business['name']} quote from its authorized rate "
            "card and reviewed commercial terms"),
        "agent_id": business["agent_id"],
        "sources": [{
            "kind": "workbook",
            "dataset_name": business["entry"].dataset_name,
            "sheet": business["entry"].entity_name,
        }],
        "task_context": dict(business["context"]),
        "authorized_actions": ["retrieve", "calculate"],
        "quote_lines": lines,
        "quote_item_column": "Item Number",
        "requested_output": "document",
        "use_model": True,
    }
    response = route_env["client"].post(
        "/api/assignments/from-objective", json=payload)
    return response, seen


# ---------------------------------------------------------------------------
# Shared real-output assertions.
# ---------------------------------------------------------------------------

def _docx_text(path):
    import docx

    document = docx.Document(str(path))
    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text for cell in row.cells))
    return "\n".join(parts)


def _assert_no_send(route_env, internal):
    assert route_env["calls"]["send"] == 0
    assert not any(
        step.get("adapter") in {"email.send", "test.route.send"}
        for step in internal["steps"]), internal["steps"]
    outbox = Path(os.environ["ATOM_ASSIGNMENT_OUTBOX"])
    assert not outbox.exists() or not outbox.read_text().strip()


def _step_summary(internal):
    return [
        {
            "step_id": step.get("step_id"),
            "adapter": step.get("adapter"),
            "status": step.get("status"),
            "failure": step.get("failure"),
            "gap_ids": step.get("gap_ids"),
        }
        for step in internal.get("steps") or []
    ]


def _assert_service_quote(
        route_env, response, seen, business, *, items, expected_subtotal,
        expected_total, tax_basis, forbidden_lesson_id=None):
    assert response.status_code == 200, response.text
    body = response.json()
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    assert internal["status"] == "completed", (
        internal["status"], _step_summary(internal),
        body.get("adaptive_rounds"), body.get("proposal_errors"))
    assert seen, "the adapted typed quote request was never proposed"

    calc = next(
        step for step in internal["steps"]
        if step.get("adapter") == "quote.calculate")
    assert calc["status"] == "applied", calc
    result = calc["result"]
    assert result["value"] == expected_total, result
    receipt = result["calculation_receipt"]
    assert receipt["currency"] == business["currency"], receipt
    assert receipt["subtotal"] == expected_subtotal, receipt
    assert receipt["total"] == expected_total, receipt
    assert receipt["tax"]["basis"] == tax_basis, receipt["tax"]
    assert sorted(row["item_id"] for row in result["rows"]) == sorted(items), (
        result["rows"])
    assert any(
        item.get("resource_id") == business["entry"].id
        for item in receipt["source_evidence"]), receipt["source_evidence"]

    snapshot = internal["teaching_snapshot"]
    lesson = business["lesson"]
    effective_ids = {
        item.get("id")
        for item in snapshot.get("effective_lesson_ids") or []
    }
    assert lesson["id"] in effective_ids, snapshot.get("effective_lesson_ids")
    snapshot_terms = snapshot.get("terms") or {}
    if "tax_rate" in business["terms"]:
        assert "tax_basis" not in snapshot_terms, snapshot_terms
    else:
        assert "tax_rate" not in snapshot_terms, snapshot_terms
    for key, expected in business["terms"].items():
        entry = snapshot_terms.get(key)
        assert entry is not None, (key, snapshot_terms)
        assert entry["lesson_id"] == lesson["id"], (key, entry)
        assert entry["value"] == expected["value"], (key, entry)
        assert entry["lesson_revision"] == (lesson.get("revision") or 1), (
            key, entry)
        assert entry["lesson_digest"], (key, entry)

    term_receipt = calc["inputs"]["term_receipt"]
    for key in ("currency", "freight"):
        entry = term_receipt[key]
        assert entry["lesson_id"] == lesson["id"], (key, entry)
    assert term_receipt["freight"]["provenance"]["kind"] == (
        "reviewed_commercial_terms")
    assert term_receipt["freight"]["provenance"]["reviewed_by"] == "owner-1"
    assert term_receipt["freight"]["lesson_digest"]
    tax_entry = term_receipt["tax"]
    assert tax_entry["lesson_id"] == lesson["id"], tax_entry
    tax_key = "tax_rate" if "tax_rate" in business["terms"] else "tax_basis"
    assert tax_entry["value"] == business["terms"][tax_key]["value"], tax_entry

    if forbidden_lesson_id is not None:
        assert forbidden_lesson_id not in effective_ids
        assert all(
            entry.get("lesson_id") != forbidden_lesson_id
            for entry in (snapshot.get("terms") or {}).values())
        assert all(
            not isinstance(entry, dict)
            or entry.get("lesson_id") != forbidden_lesson_id
            for entry in term_receipt.values())

    deliverable = next(
        item for item in internal["deliverables"]
        if item.get("kind") == "document")
    assert deliverable["status"] == "applied", deliverable
    text = _docx_text(deliverable["artifact_path"])
    assert f"{expected_total} {business['currency']}" in text, text
    assert business["entry"].file_name in text, text
    _assert_no_send(route_env, internal)
    return internal


def _expected_terms(business):
    return {key: business["lesson"]["id"] for key in business["terms"]}


def _tax_with_rate(subtotal, rate):
    return (subtotal * Decimal(rate)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# Acceptance tests: consulting studio.
# ---------------------------------------------------------------------------

def test_consulting_studio_first_and_repeat_quotes_without_repeated_review(
        route_env, tmp_path, monkeypatch):
    """Fixed-fee project + hourly line in EUR; repeat changes only hours.

    Independent arithmetic (first run):
      C-01 fixed fee, 1 project x 540.00 = 540.00
      C-02 advisory,  2 hours   x  90.00 = 180.00
      subtotal                           = 720.00
      freight                            =  25.00
      explicit tax basis none            =   0.00
      total                              = 745.00 EUR
    Repeat uses 4 hours:
      subtotal = 540.00 + 360.00 = 900.00; + 25.00 = 925.00 EUR.
    """
    from core.student_learning_service import get_agent_lessons
    from core.task_lifecycle import open_unresolved_questions

    world = _two_service_businesses(route_env, tmp_path, monkeypatch)
    consulting = world["consulting"]
    expected_terms = _expected_terms(consulting)

    fixed_fee = Decimal(CONSULTING_FIXED_FEE)
    hourly = Decimal(CONSULTING_HOURLY_RATE)
    freight = Decimal(CONSULTING_FREIGHT)

    first_hours = 2
    first_subtotal = fixed_fee + hourly * first_hours
    first_total = first_subtotal + freight
    first_response, first_seen = _run_objective_quote(
        route_env, monkeypatch, business=consulting,
        lines=[
            _service_line("C-01", "1", "project", CONSULTING_CURRENCY),
            _service_line(
                "C-02", str(first_hours), "hour", CONSULTING_CURRENCY),
        ],
        expected_terms=expected_terms)
    _assert_service_quote(
        route_env, first_response, first_seen, consulting,
        items=["C-01", "C-02"],
        expected_subtotal=str(first_subtotal),
        expected_total=str(first_total),
        tax_basis="none")
    first_run_id = first_response.json()["run_id"]

    route_env["db"].expire_all()
    lessons_before = get_agent_lessons(
        route_env["db"], consulting["agent_id"],
        include_workspace=False, include_context_bound=True, limit=50)
    assert any(
        item.get("id") == consulting["lesson"]["id"]
        for item in lessons_before), lessons_before

    # Repeat for the same studio with a different quantity for the hourly
    # line. The permitted commercial terms are identical, so the reviewed
    # lesson is reused and no second review is journaled.
    repeat_hours = 4
    repeat_subtotal = fixed_fee + hourly * repeat_hours
    repeat_total = repeat_subtotal + freight
    assert repeat_total != first_total
    repeat_response, repeat_seen = _run_objective_quote(
        route_env, monkeypatch, business=consulting,
        lines=[
            _service_line("C-01", "1", "project", CONSULTING_CURRENCY),
            _service_line(
                "C-02", str(repeat_hours), "hour", CONSULTING_CURRENCY),
        ],
        expected_terms=expected_terms)
    _assert_service_quote(
        route_env, repeat_response, repeat_seen, consulting,
        items=["C-01", "C-02"],
        expected_subtotal=str(repeat_subtotal),
        expected_total=str(repeat_total),
        tax_basis="none")
    repeat_run_id = repeat_response.json()["run_id"]
    assert repeat_run_id != first_run_id

    route_env["db"].expire_all()
    lessons_after = get_agent_lessons(
        route_env["db"], consulting["agent_id"],
        include_workspace=False, include_context_bound=True, limit=50)
    assert {item.get("id") for item in lessons_after} == {
        item.get("id") for item in lessons_before}
    assert len(lessons_after) == len(lessons_before)
    assert open_unresolved_questions(
        route_env["lifecycle"].get_task(repeat_run_id)) == []


# ---------------------------------------------------------------------------
# Acceptance tests: cleaning business.
# ---------------------------------------------------------------------------

def test_cleaning_business_prices_per_visit_and_area_with_own_tax_and_terms(
        route_env, tmp_path, monkeypatch):
    """Per-visit + area-based cleaning in USD with explicit rate tax.

    Independent arithmetic:
      H-01 per visit, 3 visits x 120.00       = 360.00
      O-01 area,      200 sqm  x   0.75       = 150.00
      subtotal                                = 510.00
      freight                                 =   0.00
      tax 13% on 510.00                       =  66.30
      total                                   = 576.30 USD
    """
    world = _two_service_businesses(route_env, tmp_path, monkeypatch)
    consulting = world["consulting"]
    cleaning = world["cleaning"]
    expected_terms = _expected_terms(cleaning)

    visit_rate = Decimal(CLEANING_VISIT_RATE)
    area_rate = Decimal(CLEANING_AREA_RATE)
    visits = 3
    area = Decimal("200")
    subtotal = visit_rate * visits + area_rate * area
    tax = _tax_with_rate(subtotal, CLEANING_TAX_RATE)
    total = subtotal + tax
    assert str(subtotal) == "510.00"
    assert str(tax) == "66.30"
    assert str(total) == "576.30"

    response, seen = _run_objective_quote(
        route_env, monkeypatch, business=cleaning,
        lines=[
            _service_line("H-01", str(visits), "visit", CLEANING_CURRENCY),
            _service_line("O-01", str(area), "sqm", CLEANING_CURRENCY),
        ],
        expected_terms=expected_terms)
    _assert_service_quote(
        route_env, response, seen, cleaning,
        items=["H-01", "O-01"],
        expected_subtotal=str(subtotal),
        expected_total=str(total),
        tax_basis="rate",
        forbidden_lesson_id=consulting["lesson"]["id"])


# ---------------------------------------------------------------------------
# Acceptance tests: cross-business isolation on missing price / changed rate.
# ---------------------------------------------------------------------------

def test_missing_price_or_changed_rate_never_reuses_another_business_terms(
        route_env, tmp_path, monkeypatch):
    """Isolation regression across the two fictional service businesses.

    First, a cleaning request names a line that has no priced entry in the
    cleaning rate card. It must not complete and must not borrow the
    consulting studio's reviewed terms.

    Second, the cleaning rate card's per-visit price changes from 120.00 to
    150.00. The new quote must use the changed rate (678.00 USD) with the
    cleaning business's own terms, not the old 576.30 total and not the
    consulting studio's currency, tax or freight terms.
    """
    import pandas as pd

    from core.models import DatasetEntry

    world = _two_service_businesses(route_env, tmp_path, monkeypatch)
    consulting = world["consulting"]
    cleaning = world["cleaning"]
    cleaning_terms = _expected_terms(cleaning)
    consulting_lesson_id = consulting["lesson"]["id"]

    # --- missing price -----------------------------------------------------
    response, _seen = _run_objective_quote(
        route_env, monkeypatch, business=cleaning,
        lines=[
            _service_line("H-01", "3", "visit", CLEANING_CURRENCY),
            _service_line("H-NO-RATE", "1", "visit", CLEANING_CURRENCY),
        ],
        expected_terms=cleaning_terms)
    assert response.status_code == 200, response.text
    missing = route_env["lifecycle"].get_assignment(response.json()["run_id"])
    assert missing["status"] != "completed", (
        missing["status"], _step_summary(missing),
        [step.get("result") for step in missing["steps"]
         if step.get("adapter") == "quote.calculate"])
    missing_calculations = [
        step for step in missing["steps"]
        if step.get("adapter") == "quote.calculate"]
    for step in missing_calculations:
        assert step["status"] != "applied", step
        assert not step.get("result") or step["result"].get("value") is None, (
            step)
    assert all(
        item.get("status") != "applied"
        for item in missing.get("deliverables") or []), missing.get("deliverables")

    missing_snapshot = missing.get("teaching_snapshot") or {}
    missing_effective = {
        item.get("id")
        for item in missing_snapshot.get("effective_lesson_ids") or []
    }
    assert consulting_lesson_id not in missing_effective
    assert all(
        entry.get("lesson_id") != consulting_lesson_id
        for entry in (missing_snapshot.get("terms") or {}).values())
    _assert_no_send(route_env, missing)

    # --- changed per-visit rate in the cleaning rate card ------------------
    cleaning_entry = route_env["db"].query(DatasetEntry).filter(
        DatasetEntry.id == cleaning["entry"].id).first()
    assert cleaning_entry is not None
    parquet = Path(cleaning_entry.parquet_path)
    frame = pd.read_parquet(parquet)
    frame.loc[frame["Item Number"] == "H-01", "Unit Price"] = 150.0
    frame.to_parquet(parquet, index=False)
    cleaning_entry.content_hash = hashlib.sha1(
        parquet.read_bytes()).hexdigest()
    cleaning_entry.columns_json = {
        **(cleaning_entry.columns_json or {}),
        "columns": _column_samples(frame),
    }
    route_env["db"].commit()
    cleaning["entry"] = cleaning_entry

    changed_visit_rate = Decimal("150.00")
    visits = 3
    area = Decimal("200")
    subtotal = (
        changed_visit_rate * visits + Decimal(CLEANING_AREA_RATE) * area)
    tax = _tax_with_rate(subtotal, CLEANING_TAX_RATE)
    total = subtotal + tax
    assert str(subtotal) == "600.00"
    assert str(tax) == "78.00"
    assert str(total) == "678.00"

    changed_response, changed_seen = _run_objective_quote(
        route_env, monkeypatch, business=cleaning,
        lines=[
            _service_line("H-01", str(visits), "visit", CLEANING_CURRENCY),
            _service_line("O-01", str(area), "sqm", CLEANING_CURRENCY),
        ],
        expected_terms=cleaning_terms)
    changed_internal = _assert_service_quote(
        route_env, changed_response, changed_seen, cleaning,
        items=["H-01", "O-01"],
        expected_subtotal=str(subtotal),
        expected_total=str(total),
        tax_basis="rate",
        forbidden_lesson_id=consulting_lesson_id)
    calc = next(
        step for step in changed_internal["steps"]
        if step.get("adapter") == "quote.calculate")
    assert calc["result"]["value"] == "678.00"
    # Neither the old cleaning total nor any consulting total is reused.
    assert calc["result"]["value"] not in {"576.30", "745.00", "925.00"}


# ---------------------------------------------------------------------------
# Acceptance tests: Word document plus unsent email draft.
# ---------------------------------------------------------------------------

def test_consulting_quote_writes_word_document_and_unsent_email_draft(
        route_env, tmp_path):
    """The same service quote renders a Word document and an email draft.

    Independent arithmetic:
      C-01 fixed fee, 1 project x 540.00 = 540.00
      C-02 advisory,  3 hours   x  90.00 = 270.00
      subtotal                           = 810.00
      freight                            =  25.00
      explicit tax basis none            =   0.00
      total                              = 835.00 EUR

    The draft must stay a local draft: no send adapter runs, no outbox row is
    written, and the assignment completes without an email-send step.
    """
    import docx

    rate_card = tmp_path / "harbor-lantern-rate-card.docx"
    document = docx.Document()
    document.add_paragraph("Harbor Lantern Consulting Studio")
    document.add_paragraph("Strategy workshop: 540.00 EUR per project")
    document.add_paragraph("Senior advisory: 90.00 EUR per hour")
    document.save(rate_card)

    fixed_fee = Decimal(CONSULTING_FIXED_FEE)
    hourly = Decimal(CONSULTING_HOURLY_RATE)
    freight = Decimal(CONSULTING_FREIGHT)
    subtotal = fixed_fee + hourly * 3
    total = subtotal + freight
    assert str(subtotal) == "810.00"
    assert str(total) == "835.00"

    response = route_env["client"].post("/api/assignments", json={
        "objective": (
            "Prepare the Harbor Lantern consulting proposal and a buyer "
            "email draft from the authorized rate card"),
        "sources": [{"kind": "document", "path": str(rate_card)}],
        "calculation": {
            "line_items": [
                {
                    "item_id": "C-01", "quantity": "1", "unit": "project",
                    "pack_size": "1", "unit_price": CONSULTING_FIXED_FEE,
                    "price_basis": "rate", "currency": CONSULTING_CURRENCY,
                },
                {
                    "item_id": "C-02", "quantity": "3", "unit": "hour",
                    "pack_size": "1", "unit_price": CONSULTING_HOURLY_RATE,
                    "price_basis": "rate", "currency": CONSULTING_CURRENCY,
                },
            ],
            "currency": CONSULTING_CURRENCY,
            "freight": CONSULTING_FREIGHT,
            "tax": {"basis": "none"},
            "rounding": "half_up",
            "scale": 2,
            "rounding_authority": "Harbor Lantern rate card 2026",
            "discount_rules": [],
        },
        "deliverables": [
            {"kind": "document", "description": "Consulting proposal"},
            {
                "kind": "email_draft", "step_id": "email-draft",
                "description": "Buyer email",
                "to": ["buyer@example.invalid"],
                "subject": "Harbor Lantern consulting proposal",
            },
        ],
    })
    assert response.status_code == 200, response.text
    body = response.json()
    internal = route_env["lifecycle"].get_assignment(body["run_id"])
    assert internal["status"] == "completed", (
        internal["status"], _step_summary(internal), body.get("open_gaps"))

    calc = next(
        step for step in internal["steps"]
        if step.get("adapter") == "quote.calculate")
    assert calc["status"] == "applied", calc
    assert calc["result"]["value"] == str(total)
    receipt = calc["result"]["calculation_receipt"]
    assert receipt["currency"] == CONSULTING_CURRENCY
    assert receipt["subtotal"] == str(subtotal)
    assert receipt["total"] == str(total)
    assert receipt["tax"]["basis"] == "none"
    assert receipt["rounding_authority"] == "Harbor Lantern rate card 2026"
    assert {row["item_id"] for row in calc["result"]["rows"]} == {
        "C-01", "C-02"}

    proposal = next(
        item for item in internal["deliverables"]
        if item.get("kind") == "document")
    assert proposal["status"] == "applied", proposal
    proposal_text = _docx_text(proposal["artifact_path"])
    assert str(total) in proposal_text, proposal_text
    assert rate_card.name in proposal_text, proposal_text

    draft_step = next(
        step for step in internal["steps"]
        if step.get("adapter") == "email.draft")
    assert draft_step["status"] == "applied", draft_step
    draft = draft_step["result"].get("draft") or draft_step["result"]
    assert "Harbor Lantern" in draft["subject"], draft
    assert str(total) in draft["body"], draft
    email_deliverable = next(
        item for item in internal["deliverables"]
        if item.get("kind") == "email_draft")
    assert email_deliverable["status"] == "applied", email_deliverable

    _assert_no_send(route_env, internal)
