import asyncio
import hashlib
import json
import re
import sys
import types
from datetime import datetime
from types import SimpleNamespace
import pytest
from core import chat_tool_planner as planner
from integrations import chat_orchestrator as chat
URL = "https://agency.example.gov/public-report"
CONTENT = ("Approved public page readable text: measured value is 14.2 "
           "units. " + ("More actual readable body text. " * 30)).strip()
SOURCE = "approved_public_page"
SEARCH_QUERY = "private customer search phrase 55123"
SEARCH_URL = "https://news.example.org/report?item=42"
SEARCH_CONTENT = ("Search result evidence: the measured value is 14.2 "
                  "units. " + ("More actual search result text. " * 30)).strip()
SEARCH_SOURCE = "web_search"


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


def _install_search_mocks(monkeypatch, response):
    calls = []

    class _FakeMCP:
        async def web_search(self, query, tenant_id):
            calls.append(("search", query, tenant_id))
            return response

        async def web_fetch(self, url, tenant_id):
            calls.append(("fetch", url, tenant_id))
            return {}

    fake_mcp = types.ModuleType("integrations.mcp_service")
    fake_mcp.mcp_service = _FakeMCP()
    monkeypatch.setitem(sys.modules, "integrations.mcp_service", fake_mcp)

    fake_intel = types.ModuleType("core.intelligent_search")

    def _identity_query(query, **kwargs):
        return query

    fake_intel.build_search_query = _identity_query
    fake_intel._MODEL_CODE_RE = re.compile(r"(?!x)x")
    fake_intel._research_intent = lambda query: False
    monkeypatch.setitem(sys.modules, "core.intelligent_search", fake_intel)

    class _FakeGraph:
        async def get_context_for_ai(self, query):
            return ""

    fake_graph = types.ModuleType("core.graphrag_engine")
    fake_graph.graphrag_engine = _FakeGraph()
    monkeypatch.setitem(sys.modules, "core.graphrag_engine", fake_graph)
    return calls


def _execute_search(monkeypatch, response, meta=None):
    _install_search_mocks(monkeypatch, response)
    plan = SimpleNamespace(
        use_tool=True,
        service="web_search",
        intent="search",
        query=SEARCH_QUERY,
        _result_meta=dict(meta or {}),
    )
    block = asyncio.run(planner.execute_tool_plan(
        plan, "user-1", tenant_id="tenant-1", context={}))
    return plan, block


def _search_refs(rows):
    return [
        ref
        for row in rows
        for ref in (row.get("evidence_refs") or [])
        if isinstance(ref, dict) and ref.get("kind") == "web_search"
    ]


def test_mocked_web_search_executor_stamps_scoped_receipt_through_outcome(
        monkeypatch):
    durable_search_url = "https://news.example.org/report"
    plan, block = _execute_search(monkeypatch, {"results": [{
        "title": "Report",
        "url": SEARCH_URL,
        "content": SEARCH_CONTENT,
    }]})
    assert "LIVE TOOL RESULTS (web_search" in block
    assert SEARCH_URL in block

    receipt = plan._result_meta["structured_result"]
    assert receipt["type"] == "web_search"
    assert receipt["url"] == SEARCH_URL
    assert receipt["source"] == SEARCH_SOURCE
    assert datetime.fromisoformat(receipt["read_at"]).utcoffset().total_seconds() == 0
    assert receipt["content_hash"] == hashlib.sha256(
        SEARCH_CONTENT.encode("utf-8")).hexdigest()
    assert receipt["excerpt"] == SEARCH_CONTENT[:500]
    assert len(receipt["excerpt"]) <= 500
    serialized = json.dumps(receipt)
    assert SEARCH_QUERY not in serialized
    assert SEARCH_CONTENT not in serialized
    assert "query" not in receipt
    assert "body" not in receipt

    settled = chat._search_execution_receipt(plan, block)
    assert settled["dispatched"] is True
    assert settled["retrieved"] is True
    assert settled["receipt"]["structured_keys"] == ["structured_result"]
    assert settled["receipt"]["web_search"] == receipt
    assert "web_page" not in settled["receipt"]

    rows = chat._planner_receipt_rows(plan, block)
    search_rows = [r for r in rows if r["tool"] == "web_search"]
    assert len(search_rows) == 1
    row = search_rows[0]
    assert row["verified"] is True
    assert row["outcome"] == "executed evidence_items=1"
    durable_search_url = "https://news.example.org/report"
    assert {
        "kind": "web_search",
        "resource_id": durable_search_url,
        "content_hash": receipt["content_hash"],
        "source": SEARCH_SOURCE,
    } in row["evidence_refs"]
    # Keep the full retrieved URL on the live receipt for exact citation,
    # while durable references/receipt records do not leak query strings.
    assert receipt["url"] == SEARCH_URL
    scope = [r for r in row["evidence_refs"] if r["kind"] == "search_scope"][0]
    # Provider snippets never populate a complete scoped search.
    assert "coverage" not in scope
    assert "match_count" not in scope
    durable = json.dumps(row)
    assert SEARCH_QUERY not in durable
    assert SEARCH_CONTENT not in durable
    assert receipt["excerpt"] not in durable
    assert "item=42" not in durable
    assert _web_refs(rows) == []
    assert all(ref.get("kind") != "canvas_mutation"
               for ref in row["evidence_refs"])

    findings = chat._findings_from_receipt(settled["receipt"])
    assert len(findings) == 1
    finding = findings[0]
    assert finding["type"] == "web_search_excerpt"
    assert finding["kind"] == "web_search"
    assert finding["field"] == "excerpt"
    assert finding["value"] == receipt["excerpt"]
    assert finding["item"] == durable_search_url
    assert finding["source"] == durable_search_url
    assert finding["content_hash"] == receipt["content_hash"]
    assert finding["ingested_at"] == receipt["read_at"]
    assert finding["field"] not in ("price", "workbook", "document")
    assert "source_file_name" not in finding and "sheet" not in finding
    assert "item=42" not in json.dumps(finding)
    assert chat._findings_from_web_search_receipt(receipt) == findings
    assert chat._findings_from_web_page_receipt(receipt) == []

    assert chat._receipts_carry_verified_complete_search(rows) is False
    rows_only = chat._fallback_turn_outcome(
        {"_planner_tool_receipts_exec-search": rows},
        "exec-search", {}, {})
    assert rows_only["state"] != "completed"
    assert rows_only["delivered"] is False
    assert rows_only["work_turn"] is True

    # Genuine final answer delivery: the validated final answer explicitly
    # cites the exact retrieved URL inside a resolved research task. The
    # existing grounded-intent path records that per-execution evidence,
    # which the outcome resolver consumes (never rows/coverage alone).
    orchestrator = chat.ChatOrchestrator.__new__(chat.ChatOrchestrator)
    session = {"_planner_tool_receipts_exec-search": rows}
    task = SimpleNamespace(done=lambda: True, result=lambda: plan)
    decision = {"origin": "resolved", "requested_actions": [
        {"kind": "research", "authorization": "granted"}]}
    shared = {"executed_tool_block": block}
    answer = {
        "content": (
            "The measured value is 14.2 units. Source: "
            f"{SEARCH_URL}")
    }
    grounded = orchestrator._grounded_search_fallback_intent(
        {"command_type": SimpleNamespace(value="unknown"),
         "primary_intent": "agent", "confidence": 0.5},
        task, decision, shared, answer,
        session=session, execution_id="exec-search")
    assert grounded["primary_intent"] == chat.ChatIntent.SEARCH_REQUEST
    assert grounded["command_type"] == "search"
    assert grounded["source"] == "grounded_web_search_receipt"
    assert grounded["source"] in {
        "grounded_web_search_receipt", "grounded_web_page_receipt"}
    carrier = session["_grounded_search_delivery_exec-search"]
    assert carrier["url"] == durable_search_url
    assert "item=42" not in json.dumps(carrier)
    outcome = chat._fallback_turn_outcome(
        session, "exec-search", {}, {})
    assert outcome["state"] == "completed"
    assert outcome["delivered"] is True
    assert outcome["work_turn"] is True


@pytest.mark.parametrize("response", [
    {"error": "provider unavailable"},
    {"error": "provider unavailable", "results": [{
        "url": SEARCH_URL, "content": SEARCH_CONTENT}]},
    {"ok": False, "results": [{
        "url": SEARCH_URL, "content": SEARCH_CONTENT}]},
    {"results": []},
    {"answer": "summary only without any result URL"},
    {"results": [{"url": "", "content": SEARCH_CONTENT}]},
    {"results": [{"url": SEARCH_URL, "content": "   "}]},
    {"results": [{"url": "not-a-url", "content": SEARCH_CONTENT}]},
    {"results": [{"url": "https://user:pass@news.example.org/report",
                  "content": SEARCH_CONTENT}]},
    {"results": [{"url": "https://user@news.example.org/report",
                  "content": SEARCH_CONTENT}]},
    {"results": [{"url": "https://news.example.org/report?token=secret",
                  "content": SEARCH_CONTENT}]},
    {"results": [{"url": "https://news.example.org/report?api_key=secret",
                  "content": SEARCH_CONTENT}]},
    {"results": [{"url": "https://news.example.org/report?session=abc",
                  "content": SEARCH_CONTENT}]},
    {"results": [{"url": SEARCH_URL, "content": SEARCH_CONTENT,
                  "error": "result failed"}]},
])
def test_mocked_web_search_rejects_errors_empty_and_unbacked_results(
        monkeypatch, response):
    stale = planner._web_search_receipt(SEARCH_URL, SEARCH_CONTENT)
    plan, block = _execute_search(
        monkeypatch, response, meta={"structured_result": stale, "kept": 1})
    assert plan._result_meta.get("kept") == 1
    assert "structured_result" not in plan._result_meta
    settled = chat._search_execution_receipt(plan, block)
    assert settled["retrieved"] is False
    assert "web_search" not in settled["receipt"]
    rows = chat._planner_receipt_rows(plan, block)
    assert _search_refs(rows) == []
    assert all(r.get("verified") is not True for r in rows)
    assert chat._findings_from_receipt(settled["receipt"]) == []


def test_web_search_receipt_validation_is_typed_scoped_and_clean():
    good = planner._web_search_receipt(SEARCH_URL, SEARCH_CONTENT)
    assert good["type"] == "web_search"
    assert chat._web_search_receipt_valid(good) is True

    plan = SimpleNamespace(
        service="web_search", query=SEARCH_QUERY,
        _result_meta={"structured_result": good})
    assert chat._valid_web_search_receipt(plan, plan._result_meta) == good
    # Distinct from approved web_fetch: neither service accepts the other's type.
    wrong_service = SimpleNamespace(
        service="web_fetch", query=SEARCH_URL,
        _result_meta={"structured_result": good})
    assert chat._valid_web_search_receipt(wrong_service, good) == {}
    page = _receipt()
    plan_page_on_search = SimpleNamespace(
        service="web_search", query=SEARCH_QUERY,
        _result_meta={"structured_result": page})
    settled = chat._search_execution_receipt(
        plan_page_on_search, "LIVE TOOL RESULTS (web_search)")
    assert settled["retrieved"] is False
    assert "web_search" not in settled["receipt"]
    assert _search_refs(chat._planner_receipt_rows(
        plan_page_on_search, "LIVE TOOL RESULTS (web_search)")) == []

    def _copy():
        return json.loads(json.dumps(good))

    bad_cases = []
    for mutation in [
        lambda r: r.update(type="web_page"),
        lambda r: r.update(source="approved_public_page"),
        lambda r: r.update(source="unapproved_origin"),
        lambda r: r.update(url=""),
        lambda r: r.update(url="not-a-url"),
        lambda r: r.update(excerpt=""),
        lambda r: r.update(excerpt="x" * 501),
        lambda r: r.pop("excerpt"),
        lambda r: r.update(content_hash="A" * 64),
        lambda r: r.update(content_hash="not-a-sha256"),
        lambda r: r.update(read_at="2026-12-30T12:00:00"),
        lambda r: r.update(read_at="2026-12-30T12:00:00+01:00"),
        lambda r: r.pop("read_at"),
        lambda r: r.update(query="private query leak"),
        lambda r: r.update(body="full private body"),
        lambda r: r.update(headers={"authorization": "secret"}),
        lambda r: r.update(error="provider failed"),
        lambda r: r.update(url="https://user:pass@news.example.org/report"),
        lambda r: r.update(url="https://user@news.example.org/report"),
        lambda r: r.update(
            url="https://news.example.org/report?token=secret"),
        lambda r: r.update(
            url="https://news.example.org/report?api_key=secret"),
        lambda r: r.update(
            url="https://news.example.org/report?password=secret"),
        lambda r: r.update(results=[
            {"url": SEARCH_URL, "content_hash": "0" * 64, "excerpt": "x"}]),
        lambda r: r.update(results=[
            {"url": "https://user:pass@news.example.org/report",
             "content_hash": "0" * 64, "excerpt": "x"}]),
        lambda r: r.update(results=[
            {"url": "https://news.example.org/report?token=secret",
             "content_hash": "0" * 64, "excerpt": "x"}]),
        lambda r: r.update(results=[
            {"url": SEARCH_URL, "content_hash": "0" * 64, "excerpt": "x",
             "error": "failed"}]),
    ]:
        bad = _copy()
        mutation(bad)
        bad_cases.append(bad)
    for bad in bad_cases:
        assert chat._web_search_receipt_valid(bad) is False
        plan_bad = SimpleNamespace(
            service="web_search", query=SEARCH_QUERY,
            _result_meta={"structured_result": bad})
        block = "LIVE TOOL RESULTS (web_search): real-looking text"
        settled_bad = chat._search_execution_receipt(plan_bad, block)
        assert settled_bad["retrieved"] is False
        assert "web_search" not in settled_bad["receipt"]
        assert _search_refs(chat._planner_receipt_rows(plan_bad, block)) == []
        assert chat._findings_from_receipt(settled_bad["receipt"]) == []
        assert chat._findings_from_web_search_receipt(bad) == []


def test_planner_web_search_receipt_rejects_unsafe_urls_and_error_payloads():
    result = {"url": SEARCH_URL, "content": SEARCH_CONTENT}
    assert planner._web_search_receipt(SEARCH_URL, SEARCH_CONTENT)
    for bad_url in (
        "https://user:pass@news.example.org/report",
        "https://user@news.example.org/report",
        "https://news.example.org/report?token=secret",
        "https://news.example.org/report?api_key=secret",
        "https://news.example.org/report?password=secret",
        "https://news.example.org/report?session=abc",
        "https://news.example.org/report?private=1",
        "https://news.example.org/report#access_token=secret",
    ):
        assert planner._web_search_receipt(bad_url, SEARCH_CONTENT) == {}
        assert planner._web_search_receipt(
            {"results": [{"url": bad_url, "content": SEARCH_CONTENT}]}
        ) == {}
    assert planner._web_search_receipt(
        {"error": "provider unavailable", "results": [result]}) == {}
    assert planner._web_search_receipt(
        {"ok": False, "results": [result]}) == {}
    assert planner._web_search_receipt(
        {"results": [{**result, "error": "result failed"}]}) == {}
    assert planner._web_search_receipt(
        {"results": [result]})["url"] == SEARCH_URL


def _grounding_fixture(monkeypatch=None, *, response=None):
    if monkeypatch is not None:
        plan, block = _execute_search(monkeypatch, response or {"results": [{
            "title": "Report", "url": SEARCH_URL, "content": SEARCH_CONTENT}]})
    else:
        receipt = planner._web_search_receipt(SEARCH_URL, SEARCH_CONTENT)
        plan = _plan(service="web_search", query=SEARCH_QUERY,
                     meta={"structured_result": receipt})
        plan.intent = "search"
        block = f"LIVE TOOL RESULTS (web_search): - Report | {SEARCH_URL}"
    return plan, block


def _grounded_call(plan, block, *, content, decision=None,
                   session=None, execution_id="exec-search"):
    orchestrator = chat.ChatOrchestrator.__new__(chat.ChatOrchestrator)
    intent = {"command_type": SimpleNamespace(value="unknown"),
              "primary_intent": "agent", "confidence": 0.5}
    task = SimpleNamespace(done=lambda: True, result=lambda: plan)
    if decision is None:
        decision = {"origin": "resolved", "requested_actions": [
            {"kind": "research", "authorization": "granted"}]}
    answer = {} if content is None else {"content": content}
    return orchestrator._grounded_search_fallback_intent(
        intent, task, decision,
        {"executed_tool_block": block}, answer,
        session=session, execution_id=execution_id)


@pytest.mark.parametrize("content", [
    "The measured value is 14.2 units. See "
    f"{SEARCH_URL}0",
    "The measured value is 14.2 units. See "
    f"{SEARCH_URL}-lookalike",
    "The measured value is 14.2 units. See "
    "https://news.example.org/report?item=99",
    "The measured value is 14.2 units. See "
    "https://news.example.org/report-other",
    "The measured value is 14.2 units. See "
    "https://news.example.org/report/extra",
    "The measured value is 14.2 units but cites no URL",
    None,
    "",
])
def test_grounding_rejects_mismatched_prefix_lookalike_or_missing_answer(
        content):
    plan, block = _grounding_fixture()
    session = {}
    result = _grounded_call(
        plan, block, content=content, session=session)
    assert result.get("source") != "grounded_web_search_receipt"
    assert result.get("primary_intent") != chat.ChatIntent.SEARCH_REQUEST
    assert "_grounded_search_delivery_exec-search" not in session


@pytest.mark.parametrize("decision", [
    {"origin": "unresolved", "requested_actions": [{"kind": "research"}]},
    {"origin": "resolved", "scope_change": "unresolved",
     "requested_actions": [{"kind": "research"}]},
    {"origin": "resolved", "unresolved": True,
     "requested_actions": [{"kind": "research"}]},
    {"origin": "resolved",
     "references": {"continuation_evidence": {"state": "unresolved"}},
     "requested_actions": [{"kind": "research"}]},
    {"origin": "resolved",
     "references": {"continuation_evidence": {"state": "ambiguous"}},
     "requested_actions": [{"kind": "research"}]},
    {"origin": "resolved", "requested_actions": []},
    {"origin": "resolved",
     "requested_actions": [{"kind": "research"}, {"kind": "write"}]},
    {"origin": "resolved",
     "requested_actions": [{"kind": "research"}, {"kind": "action"}]},
    {"origin": "resolved",
     "requested_actions": [{"kind": "research",
                            "authorization": "denied"}]},
])
def test_grounding_rejects_unresolved_or_mixed_task_scope(decision):
    plan, block = _grounding_fixture()
    session = {}
    result = _grounded_call(
        plan, block, content=f"Answer with exact source {SEARCH_URL}",
        decision=decision, session=session)
    assert result.get("source") != "grounded_web_search_receipt"
    assert result.get("primary_intent") != chat.ChatIntent.SEARCH_REQUEST
    assert "_grounded_search_delivery_exec-search" not in session


def test_multi_result_grounding_records_cited_second_entry_url_and_hash(
        monkeypatch):
    second_url = "https://news.example.org/second-report?item=43"
    second_content = (
        "Second search result evidence: measured value is 15.7 units. "
        + ("More second result text. " * 30)).strip()
    second_hash = hashlib.sha256(
        second_content.encode("utf-8")).hexdigest()
    plan, block = _execute_search(monkeypatch, {"results": [
        {"title": "First", "url": SEARCH_URL, "content": SEARCH_CONTENT},
        {"title": "Second", "url": second_url, "content": second_content},
    ]})
    receipt = plan._result_meta["structured_result"]
    assert receipt["content_hash"] == hashlib.sha256(
        SEARCH_CONTENT.encode("utf-8")).hexdigest()
    assert receipt["results"][1]["content_hash"] == second_hash
    assert receipt["results"][1]["content_hash"] != receipt["content_hash"]

    session = {}
    grounded = _grounded_call(
        plan, block,
        content=f"The measured value is 15.7 units. Source: {second_url}",
        session=session, execution_id="exec-search")
    assert grounded["source"] == "grounded_web_search_receipt"
    assert grounded["primary_intent"] == chat.ChatIntent.SEARCH_REQUEST
    carrier = session["_grounded_search_delivery_exec-search"]
    assert carrier["url"] == "https://news.example.org/second-report"
    assert carrier["content_hash"] == second_hash
    serialized = json.dumps(carrier)
    assert "item=43" not in serialized
    assert "item=42" not in serialized
    assert SEARCH_QUERY not in serialized


def test_web_search_alone_is_not_a_confirmed_write_or_completion():
    plan, block = _grounding_fixture()
    rows = chat._planner_receipt_rows(plan, block)
    assert all(ref.get("kind") != "canvas_mutation"
               for row in rows for ref in row.get("evidence_refs") or [])
    assert chat._receipts_carry_verified_complete_search(rows) is False
    # Mixed write/search task: grounding refuses promotion and the rows
    # alone cannot certify completion of the write.
    decision = {"origin": "resolved", "requested_actions": [
        {"kind": "research", "authorization": "granted"},
        {"kind": "write", "authorization": "granted"}]}
    session = {"_planner_tool_receipts_exec-search": rows}
    result = _grounded_call(
        plan, block, content=f"Answer with exact source {SEARCH_URL}",
        decision=decision, session=session)
    assert result.get("source") != "grounded_web_search_receipt"
    outcome = chat._fallback_turn_outcome(session, "exec-search", {}, {})
    assert outcome["state"] != "completed"
    assert outcome["delivered"] is False


def _grounded_call_with_intent(plan, block, *, intent, content,
                               session, execution_id="exec-search"):
    orchestrator = chat.ChatOrchestrator.__new__(chat.ChatOrchestrator)
    task = SimpleNamespace(done=lambda: True, result=lambda: plan)
    decision = {"origin": "resolved", "requested_actions": [
        {"kind": "research", "authorization": "granted"}]}
    answer = {} if content is None else {"content": content}
    return orchestrator._grounded_search_fallback_intent(
        intent, task, decision, {"executed_tool_block": block}, answer,
        session=session, execution_id=execution_id)


@pytest.mark.parametrize("intent_mode", ["recognized", "suggested"])
def test_recognized_and_suggested_search_intent_require_cited_answer_delivery(
        monkeypatch, intent_mode):
    # Lifecycle disabled: only planner rows + the execution-bound carrier
    # exist. The cited-answer check must still run for intent shapes that
    # are NOT recovered from an unknown NLU.
    monkeypatch.setattr(chat, "_task_lifecycle_for", lambda *a, **k: None)
    plan, block = _grounding_fixture()
    rows = chat._planner_receipt_rows(plan, block)
    if intent_mode == "recognized":
        intent = {
            "command_type": SimpleNamespace(value="search"),
            "primary_intent": chat.ChatIntent.SEARCH_REQUEST,
            "confidence": 0.9,
        }
    else:
        plan.suggested_intent = "search_request"
        plan.routing_confidence = 0.9
        orchestrator = chat.ChatOrchestrator.__new__(chat.ChatOrchestrator)
        intent = orchestrator._intent_from_tool_plan(plan)
        assert intent is not None
        assert intent["primary_intent"] == chat.ChatIntent.SEARCH_REQUEST
        assert intent["command_type"] == "search"

    cited_session = {
        "_planner_tool_receipts_exec-search": rows,
    }
    cited = _grounded_call_with_intent(
        plan, block, intent=intent,
        content=f"Measured value is 14.2 units. Source: {SEARCH_URL}",
        session=cited_session)
    assert cited["primary_intent"] == chat.ChatIntent.SEARCH_REQUEST
    assert cited_session.get("_grounded_search_delivery_exec-search")
    outcome = chat._fallback_turn_outcome(
        cited_session, "exec-search", {}, {})
    assert outcome["state"] == "completed"
    assert outcome["delivered"] is True

    uncited_session = {
        "_planner_tool_receipts_exec-search": rows,
    }
    uncited = _grounded_call_with_intent(
        plan, block, intent=intent,
        content="Measured value is 14.2 units but cites no URL.",
        session=uncited_session)
    assert uncited["primary_intent"] == chat.ChatIntent.SEARCH_REQUEST
    assert "_grounded_search_delivery_exec-search" not in uncited_session
    outcome = chat._fallback_turn_outcome(
        uncited_session, "exec-search", {}, {})
    assert outcome["state"] != "completed"
    assert outcome["delivered"] is False


class _SyntheticLifecycle:
    def __init__(self, record):
        self._record = record

    def get_task(self, run_id):
        if str(run_id) == "run-search":
            return self._record
        return None

    def find_active_task(self, session_id):
        return self._record


def _synthetic_operation(findings):
    return {
        "operation_id": "op-search",
        "execution_id": "exec-search",
        "status": "completed",
        "execution": {
            "invoked": True,
            "outcome": "search_succeeded",
            "findings": findings,
            "items": {},
        },
    }


def _synthetic_record(operations):
    return {
        "task_revision": {"unresolved": []},
        "operations": operations,
        "deliveries": [],
    }


def test_lifecycle_search_excerpt_findings_require_cited_answer_delivery(
        monkeypatch):
    plan, block = _grounding_fixture()
    rows = chat._planner_receipt_rows(plan, block)
    receipt = chat._search_execution_receipt(plan, block)
    search_findings = chat._findings_from_receipt(receipt["receipt"])
    assert search_findings
    assert all(f.get("type") == "web_search_excerpt"
               for f in search_findings)
    search_op = _synthetic_operation(search_findings)
    assert chat._operation_has_values(search_op) is False

    record = _synthetic_record([search_op])
    monkeypatch.setattr(
        chat, "_task_lifecycle_for",
        lambda *a, **k: _SyntheticLifecycle(record))

    session = {
        "_task_run_id": "run-search",
        "_planner_tool_receipts_exec-search": rows,
    }
    outcome = chat._fallback_turn_outcome(
        session, "exec-search", {}, {}, workspace_id="default")
    assert outcome["state"] != "completed"
    assert outcome["delivered"] is False
    assert outcome["work_turn"] is True

    # The same lifecycle operation completes only after the grounded
    # cited-answer carrier is recorded for THIS execution.
    _grounded_call(
        plan, block,
        content=f"Measured value is 14.2 units. Source: {SEARCH_URL}",
        session=session, execution_id="exec-search")
    assert session.get("_grounded_search_delivery_exec-search")
    outcome = chat._fallback_turn_outcome(
        session, "exec-search", {}, {}, workspace_id="default")
    assert outcome["state"] == "completed"
    assert outcome["delivered"] is True


def _suggested_agent_request_fixture():
    plan, block = _grounding_fixture()
    plan.suggested_intent = "agent_request"
    plan.routing_confidence = 0.9
    orchestrator = chat.ChatOrchestrator.__new__(chat.ChatOrchestrator)
    intent = orchestrator._intent_from_tool_plan(plan)
    assert intent["primary_intent"] == chat.ChatIntent.AGENT_REQUEST
    assert intent["command_type"] == "search"
    decision = {"origin": "resolved", "requested_actions": [
        {"kind": "research", "authorization": "granted"}]}
    task = SimpleNamespace(done=lambda: True, result=lambda: plan)
    rows = chat._planner_receipt_rows(plan, block)
    session = {"_planner_tool_receipts_exec-search": rows}
    return (orchestrator, plan, block, intent, decision, task, session)


@pytest.mark.parametrize("feature_response", [
    {"success": True, "handled": True, "terminal": True,
     "message": "Agent completed the research without citing a source."},
    {"success": False, "handled": True, "terminal": True,
     "outcome": "partial",
     "failure_reason": "agent_execution_interrupted",
     "message": f"Agent interrupted after reading {SEARCH_URL}."},
])
def test_replaced_answer_invalidates_prior_cited_delivery(
        monkeypatch, feature_response):
    monkeypatch.setattr(chat, "_task_lifecycle_for", lambda *a, **k: None)
    (orchestrator, plan, block, intent, decision, task,
     session) = _suggested_agent_request_fixture()
    fast_answer = {
        "content": f"Measured value is 14.2 units. Source: {SEARCH_URL}",
    }
    shared = {"executed_tool_block": block}
    recorded = orchestrator._grounded_search_fallback_intent(
        intent, task, decision, shared, fast_answer,
        session=session, execution_id="exec-search")
    assert recorded["primary_intent"] == chat.ChatIntent.AGENT_REQUEST
    assert session.get("_grounded_search_delivery_exec-search")

    main_message, chosen, *_ = orchestrator._initial_turn_carrier(
        fast_answer, {chat.FeatureType.AGENT: feature_response})
    assert chosen["content"] == main_message
    assert main_message != fast_answer["content"]
    orchestrator._revalidate_grounded_search_delivery(
        task, decision, shared, chosen,
        session=session, execution_id="exec-search",
        final_text=main_message)
    assert "_grounded_search_delivery_exec-search" not in session
    outcome = chat._fallback_turn_outcome(session, "exec-search", {}, {})
    assert outcome["state"] != "completed"
    assert outcome["delivered"] is False


def test_replaced_agent_reply_with_exact_citation_revalidates_delivery(
        monkeypatch):
    monkeypatch.setattr(chat, "_task_lifecycle_for", lambda *a, **k: None)
    (orchestrator, plan, block, intent, decision, task,
     session) = _suggested_agent_request_fixture()
    fast_answer = {
        "content": f"Measured value is 14.2 units. Source: {SEARCH_URL}",
    }
    shared = {"executed_tool_block": block}
    orchestrator._grounded_search_fallback_intent(
        intent, task, decision, shared, fast_answer,
        session=session, execution_id="exec-search")
    assert session.get("_grounded_search_delivery_exec-search")
    replacement = {
        "success": True, "handled": True, "terminal": True,
        "message": f"Agent confirmed 14.2 units. Source: {SEARCH_URL}",
    }
    main_message, chosen, *_ = orchestrator._initial_turn_carrier(
        fast_answer, {chat.FeatureType.AGENT: replacement})
    assert main_message == replacement["message"]
    orchestrator._revalidate_grounded_search_delivery(
        task, decision, shared, chosen,
        session=session, execution_id="exec-search",
        final_text=main_message)
    assert session.get("_grounded_search_delivery_exec-search")
    outcome = chat._fallback_turn_outcome(session, "exec-search", {}, {})
    assert outcome["state"] == "completed"
    assert outcome["delivered"] is True


def test_lifecycle_ordinary_operation_evidence_still_validates_delivery(
        monkeypatch):
    ordinary_finding = {
        "item": "WG-350DSAV",
        "field": "price",
        "value": "$12,345.00",
        "raw": "12345",
        "parsed": {"value": 12345},
        "source": "price-list.xlsx!Sheet1!row2",
    }
    ordinary_op = _synthetic_operation([ordinary_finding])
    assert chat._operation_has_values(ordinary_op) is True
    record = _synthetic_record([ordinary_op])
    monkeypatch.setattr(
        chat, "_task_lifecycle_for",
        lambda *a, **k: _SyntheticLifecycle(record))
    session = {"_task_run_id": "run-search"}
    outcome = chat._fallback_turn_outcome(
        session, "exec-search", {}, {}, workspace_id="default")
    assert outcome["state"] == "completed"
    assert outcome["delivered"] is True

    # A web-search excerpt operation in the same turn does not erase
    # another operation's ordinary verified evidence.
    plan, block = _grounding_fixture()
    search_findings = chat._findings_from_receipt(
        chat._search_execution_receipt(plan, block)["receipt"])
    search_op = _synthetic_operation(search_findings)
    record = _synthetic_record([search_op, ordinary_op])
    monkeypatch.setattr(
        chat, "_task_lifecycle_for",
        lambda *a, **k: _SyntheticLifecycle(record))
    outcome = chat._fallback_turn_outcome(
        {"_task_run_id": "run-search"}, "exec-search", {}, {},
        workspace_id="default")
    assert outcome["state"] == "completed"
    assert outcome["delivered"] is True
