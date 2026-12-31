import hashlib
from datetime import datetime
from types import SimpleNamespace
import pytest
from core import chat_tool_planner as planner
from integrations import chat_orchestrator as chat
URL = "https://agency.example.gov/public-report"
CONTENT = ("Approved public page readable text: measured value is 14.2 "
           "units. " + ("More actual readable body text. " * 30)).strip()
SOURCE = "approved_public_page"


def _receipt(url=URL, content=CONTENT, source=SOURCE, read_at=None):
    return planner._approved_web_page_receipt(
        url, content, source, read_at=read_at)


def _plan(service="web_fetch", query=URL, meta=None):
    return SimpleNamespace(
        service=service,
        query=query,
        _result_meta=meta if meta is not None else {},
    )


def _web_refs(rows):
    return [
        ref
        for row in rows
        for ref in (row.get("evidence_refs") or [])
        if isinstance(ref, dict) and ref.get("kind") == "web_page"
    ]


def test_successful_read_stamps_typed_receipt_and_feeds_rows_and_findings():
    readable = ("  " + CONTENT + "  ")
    readable = readable.strip()
    receipt = _receipt(content=readable)

    assert receipt["type"] == "web_page"
    assert receipt["url"] == URL
    assert receipt["source"] == SOURCE
    parsed = datetime.fromisoformat(receipt["read_at"])
    assert parsed.tzinfo is not None
    assert parsed.utcoffset().total_seconds() == 0
    assert receipt["content_hash"] == hashlib.sha256(
        readable.encode("utf-8")).hexdigest()
    assert receipt["excerpt"] == readable[:500]
    assert len(receipt["excerpt"]) <= 500
    assert receipt["excerpt"] in readable

    plan = _plan(meta={"unrelated": {"kept": True}, "note": "kept"})
    planner._stamp_approved_web_page_receipt(plan, receipt)
    assert plan._result_meta["unrelated"] == {"kept": True}
    assert plan._result_meta["note"] == "kept"
    assert plan._result_meta["structured_result"] is receipt
    assert "workbook_read" not in plan._result_meta
    assert "storage_read" not in plan._result_meta

    settled = chat._search_execution_receipt(plan, "grounded live result")
    assert settled["dispatched"] is True
    assert settled["retrieved"] is True
    assert settled["receipt"]["structured_keys"] == ["structured_result"]
    assert settled["receipt"]["web_page"] == receipt

    rows = chat._planner_receipt_rows(plan, "grounded live result")
    web_rows = [r for r in rows if r["tool"] == "web_fetch"]
    assert len(web_rows) == 1
    row = web_rows[0]
    assert row["verified"] is True
    assert row["outcome"] == "executed evidence_items=1"
    assert {
        "kind": "web_page",
        "resource_id": URL,
        "content_hash": receipt["content_hash"],
        "source": SOURCE,
    } in row["evidence_refs"]

    findings = chat._findings_from_receipt(settled["receipt"])
    assert len(findings) == 1
    finding = findings[0]
    assert finding["type"] == "web_page_excerpt"
    assert finding["field"] == "excerpt"
    assert finding["value"] == receipt["excerpt"]
    assert finding["value"] in readable
    assert finding["item"] == URL
    assert finding["source"] == URL
    assert finding["content_hash"] == receipt["content_hash"]
    assert finding["ingested_at"] == receipt["read_at"]
    assert finding["field"] not in ("price", "workbook", "document")
    assert "source_file_name" not in finding
    assert "sheet" not in finding
    assert chat._findings_from_datasets_receipt(settled["receipt"]) == []

    direct = chat._findings_from_web_page_receipt(receipt)
    assert direct == findings


def test_failed_read_clears_stale_web_receipt_and_keeps_unrelated_meta():
    stale = _receipt()
    plan = _plan(meta={"structured_result": stale, "unrelated": "kept"})

    assert planner._approved_web_page_receipt(URL, "", SOURCE) == {}
    assert planner._approved_web_page_receipt(URL, "   ", SOURCE) == {}
    assert planner._approved_web_page_receipt(
        URL, "actual body", "not-approved") == {}

    planner._clear_stale_web_page_receipt(plan)
    assert "structured_result" not in plan._result_meta
    assert plan._result_meta["unrelated"] == "kept"

    error_block = "LIVE TOOL RESULTS (web_fetch) — error: HTTP 503"
    settled = chat._search_execution_receipt(plan, error_block)
    assert settled["retrieved"] is False
    assert "web_page" not in settled["receipt"]
    assert "structured_result" not in settled["receipt"]["structured_keys"]
    rows = chat._planner_receipt_rows(plan, error_block)
    assert _web_refs(rows) == []
    assert chat._findings_from_receipt(settled["receipt"]) == []
    assert chat._findings_from_datasets_receipt(settled["receipt"]) == []

    other = {"type": "other_schema", "targets": []}
    plan_other = _plan(meta={"structured_result": other, "kept": 1})
    planner._clear_stale_web_page_receipt(plan_other)
    assert plan_other._result_meta["structured_result"] == other
    assert plan_other._result_meta["kept"] == 1


def test_reused_plan_replaces_stale_receipt_without_touching_other_meta():
    old = _receipt(url="https://agency.example.gov/old")
    plan = _plan(meta={"structured_result": old, "unrelated": [1, 2]})
    new = _receipt(url="https://agency.example.gov/new")
    planner._stamp_approved_web_page_receipt(plan, new)
    assert plan._result_meta["structured_result"] == new
    assert plan._result_meta["unrelated"] == [1, 2]


@pytest.mark.parametrize("service,query", [
    ("web_search", URL),
    ("documents", URL),
    ("web_fetch", "https://agency.example.gov/different-page"),
    ("web_fetch", ""),
])
def test_negative_service_and_exact_query_match_required(service, query):
    receipt = _receipt()
    plan = _plan(service=service, query=query,
                 meta={"structured_result": receipt})
    block = "LIVE TOOL RESULTS containing real page text"
    settled = chat._search_execution_receipt(plan, block)
    assert settled["retrieved"] is False
    assert "web_page" not in settled["receipt"]
    assert "structured_result" not in settled["receipt"]["structured_keys"]
    rows = chat._planner_receipt_rows(plan, block)
    assert _web_refs(rows) == []
    assert chat._findings_from_receipt(settled["receipt"]) == []
    assert chat._findings_from_datasets_receipt(settled["receipt"]) == []


def test_negative_wrong_source_is_rejected():
    receipt = _receipt()
    receipt["source"] = "unapproved_origin"
    plan = _plan(meta={"structured_result": receipt})
    settled = chat._search_execution_receipt(plan, "returned text")
    assert settled["retrieved"] is False
    assert _web_refs(chat._planner_receipt_rows(plan, "returned text")) == []
    assert chat._findings_from_receipt(settled["receipt"]) == []
    assert chat._findings_from_datasets_receipt(settled["receipt"]) == []


def _bad_receipt(mutation):
    receipt = _receipt()
    mutation(receipt)
    return receipt


@pytest.mark.parametrize("mutation", [
    lambda r: r.pop("type"),
    lambda r: r.update(type="document"),
    lambda r: r.update(url=""),
    lambda r: r.pop("source"),
    lambda r: r.update(excerpt=""),
    lambda r: r.update(excerpt="x" * 501),
    lambda r: r.pop("excerpt"),
    lambda r: r.update(content_hash="not-a-sha256"),
    lambda r: r.update(content_hash="A" * 64),
    lambda r: r.update(read_at="2026-12-30T12:00:00"),
    lambda r: r.update(read_at="2026-12-30T12:00:00+01:00"),
    lambda r: r.update(read_at="not-a-time"),
    lambda r: r.pop("read_at"),
])
def test_negative_untyped_or_malformed_receipt_is_not_evidence(mutation):
    bad = _bad_receipt(mutation)
    plan = _plan(meta={"structured_result": bad})
    block = "grounded text from the page"
    settled = chat._search_execution_receipt(plan, block)
    assert settled["retrieved"] is False
    assert "web_page" not in settled["receipt"]
    assert _web_refs(chat._planner_receipt_rows(plan, block)) == []
    assert chat._findings_from_receipt(settled["receipt"]) == []
    assert chat._findings_from_datasets_receipt(settled["receipt"]) == []
    assert chat._findings_from_web_page_receipt(bad) == []


def test_negative_untyped_structured_result_is_not_generic_evidence_for_web_fetch():
    plan = _plan(meta={"structured_result": {
        "url": URL, "source": SOURCE, "excerpt": CONTENT[:50]}})
    settled = chat._search_execution_receipt(plan, "returned text")
    assert settled["retrieved"] is False
    assert _web_refs(chat._planner_receipt_rows(plan, "returned text")) == []
    assert chat._findings_from_receipt(settled["receipt"]) == []
    assert chat._findings_from_datasets_receipt(settled["receipt"]) == []


def test_negative_no_web_evidence_when_no_valid_receipt_even_with_success_prose():
    plan = _plan(meta={})
    settled = chat._search_execution_receipt(
        plan, "LIVE TOOL RESULTS: real looking page body")
    assert settled["dispatched"] is True
    assert settled["retrieved"] is False
    rows = chat._planner_receipt_rows(plan, "returned text")
    assert _web_refs(rows) == []
    assert chat._findings_from_receipt(settled["receipt"]) == []
    assert chat._findings_from_datasets_receipt(settled["receipt"]) == []
