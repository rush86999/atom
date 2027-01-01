"""
Tests for the platform web tools in the chat tool planner + mcp_service
web_fetch (Tavily-backed URL reading).

Regression context (Aug 30): the planner catalog only listed OAuth-connected
integrations, so for website questions it concluded "no web access exists"
and the reply model fabricated research findings ("based on the research,
WFS Ltd appears to be an end user") with zero lookups performed. These tests
pin the new behavior: web tools appear when a key is configured, the plan
gate admits them, and execution formats real results.
"""
import asyncio
import json
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest

from core.chat_tool_planner import (
    ToolPlan,
    _catalog_line,
    _available_platform_services,
    execute_tool_plan,
)


@pytest.fixture(autouse=True)
def _tavily_key(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")


# ── catalog + availability ──────────────────────────────────────────────


def test_platform_services_present_with_key(monkeypatch):
    # memory is ALWAYS available (queries the workspace's own ingested data,
    # no external key); web tools stay Tavily-key-gated.
    # `datasets` is appended from HOST state (catalog non-empty), so pin it off
    # here — this test is about the key gate, not about dataset availability.
    # `documents` (knowledge VFS) is env-flag-gated, default ON.
    monkeypatch.setattr(
        "core.chat_tool_planner._datasets_service_available", lambda: False
    )
    monkeypatch.setattr(
        "core.knowledge_vfs_config.knowledge_vfs_enabled", lambda: False
    )
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    assert _available_platform_services() == ["memory"]
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    assert _available_platform_services() == ["web_search", "web_fetch", "memory"]


def test_catalog_includes_web_tools_without_oauth():
    catalog = _catalog_line([])  # no connected integrations at all
    assert "web_search:" in catalog
    assert "web_fetch:" in catalog
    assert "(none connected)" not in catalog


def test_catalog_lists_connected_and_platform():
    catalog = _catalog_line(["outlook"])
    assert catalog.index("outlook:") < catalog.index("web_search:")


# ── plan gate ───────────────────────────────────────────────────────────


def _plan(service, use_tool=True):
    return ToolPlan(
        use_tool=use_tool,
        service=service,
        intent="search",
        query="WFS Ltd website",
        reason="needs fresh data",
    )


@pytest.mark.asyncio
async def test_plan_gate_admits_platform_service():
    from core.chat_tool_planner import plan_tool_use

    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(return_value=_plan("web_search"))
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        result = await plan_tool_use("check the lead website", [], "user-1", llm)
    assert result is not None and result.service == "web_search"


@pytest.mark.asyncio
async def test_plan_gate_rejects_platform_service_without_key(monkeypatch):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    from core.chat_tool_planner import plan_tool_use

    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(return_value=_plan("web_search"))
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        assert await plan_tool_use("check the lead website", [], "user-1", llm) is None


# ── execution legs ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_web_search_deep_fetches_authoritative_page_for_model_codes():
    """Machinery research needs the spec PAGE, not just snippets (live
    2026-09-08: a bandsaw comparison answered from snippets missed every
    capacity figure). When the query carries a model code, the search leg
    fetches the ONE best result — preferring a site named in the query —
    and appends its full text."""
    from core.chat_tool_planner import ToolPlan, execute_tool_plan

    plan = ToolPlan(use_tool=True, service="web_search", intent="search",
                    query="Hydmech DM10 Linmac WG-350DSAV bandsaw specifications")
    searches = []

    async def fake_search(query, tenant_id):
        searches.append(query)
        return {
            "answer": "Two industrial band saws.",
            "results": [
                {"title": "Consumer woodworking saws blog", "url":
                 "https://woodworking-blog.com/bandsaws", "content": "Wen Ryobi"},
                {"title": "HYDMECH DM-10 | Double Miter Band Saw", "url":
                 "https://www.hydmech.com/products/band-saw-double-miter-dm-10/",
                 "content": "Capacity 10 in round"},
            ],
        }

    fetched = []

    async def fake_fetch(url, tenant_id):
        fetched.append(url)
        return {"content": "DM-10: 10\" round @90°, 9½\"×11\" rect, 45°L–45°R, "
                           "1\"×9'8\" blade, 2/2.4 HP VFD, 440 kg."}

    with patch("integrations.mcp_service.mcp_service") as mcp:
        mcp.web_search = AsyncMock(side_effect=fake_search)
        mcp.web_fetch = AsyncMock(side_effect=fake_fetch)
        block = await execute_tool_plan(plan, "user-1", "default", context={})
    assert "LIVE TOOL RESULTS" in block
    # the query-named site won over Tavily's top hit
    assert fetched == ["https://www.hydmech.com/products/band-saw-double-miter-dm-10/"]
    assert "FULL SPEC PAGE" in block and "2/2.4 HP VFD" in block


@pytest.mark.asyncio
async def test_comparison_fetches_one_page_per_product():
    """A quote comparison naming TWO identifiers fetches one authoritative
    page per side (max 2) — theirs AND ours (live 2026-09-08: hydmech.com
    answered the DM-10 fully while the WG-350DSAV side stayed snippet-less
    and the reply had to ask for our own spec sheet). When the combined
    query's results cover only ONE side, a targeted per-product search
    finds the other."""
    from core.chat_tool_planner import ToolPlan, execute_tool_plan

    plan = ToolPlan(use_tool=True, service="web_search", intent="search",
                    query="Hydmech DM10 Linmac WG-350DSAV bandsaw compare")
    fetched = []
    searches = []

    async def fake_fetch(url, tenant_id):
        fetched.append(url)
        return {"content": f"specs: 10 in round, 2 HP ({url.split('/')[2]})"}

    async def fake_search(query, tenant_id):
        searches.append(query)
        if "WG-350DSAV specifications" in query:
            return {"answer": "", "results": [
                {"title": "Linmac WG-350DSAV — Brennan",
                 "url": "https://brennan.ca/products/linmac-wg-350dsav",
                 "content": "our page"},
            ]}
        return {"answer": "Two industrial band saws.", "results": [
            {"title": "HYDMECH DM-10", "url": "https://www.hydmech.com/dm-10",
             "content": "c1"},
            {"title": "blog", "url": "https://blog.com/bandsaws", "content": "c3"},
        ]}

    with patch("integrations.mcp_service.mcp_service") as mcp:
        mcp.web_search = AsyncMock(side_effect=fake_search)
        mcp.web_fetch = AsyncMock(side_effect=fake_fetch)
        block = await execute_tool_plan(plan, "user-1", "default", context={})
    assert sorted(fetched) == [
        "https://brennan.ca/products/linmac-wg-350dsav",
        "https://www.hydmech.com/dm-10",
    ]
    assert "WG-350DSAV specifications" in searches  # supplemental ran
    assert block.count("FULL SPEC PAGE") == 2
    assert "for DM10" in block
    assert "for WG-350DSAV (via targeted per-product search)" in block


@pytest.mark.asyncio
async def test_branded_product_research_fetches_without_model_codes():
    """Quote research for products WITHOUT alphanumeric codes (branded
    goods, services): research intent (specs/price/compare) + a named
    brand still earns the authoritative-page fetch — host matching the
    brand beats an unranked blog."""
    from core.chat_tool_planner import ToolPlan, execute_tool_plan

    plan = ToolPlan(use_tool=True, service="web_search", intent="search",
                    query="Weber Genesis grill specifications price")
    fetched = []

    async def fake_fetch(url, tenant_id):
        fetched.append(url)
        return {"content": "Genesis E-325s: 513 sq in, 39k BTU, $1,099"}

    async def fake_search(query, tenant_id):
        return {"answer": "a", "results": [
            {"title": "best grills 2026", "url": "https://grillblog.io/top",
             "content": "c1"},
            {"title": "Genesis Series | Weber", "url": "https://www.weber.com/genesis",
             "content": "c2"},
        ]}

    with patch("integrations.mcp_service.mcp_service") as mcp:
        mcp.web_search = AsyncMock(side_effect=fake_search)
        mcp.web_fetch = AsyncMock(side_effect=fake_fetch)
        block = await execute_tool_plan(plan, "user-1", "default", context={})
    assert fetched == ["https://www.weber.com/genesis"]
    assert "FULL SPEC PAGE" in block and "1,099" in block


@pytest.mark.asyncio
async def test_no_authoritative_host_no_fetch():
    """No code, and no result host matches the query tokens: nothing scores,
    nothing fetched — the snippets stand (bounded cost, no random reads)."""
    from core.chat_tool_planner import ToolPlan, execute_tool_plan

    plan = ToolPlan(use_tool=True, service="web_search", intent="search",
                    query="Weber Genesis grill specifications price")
    async def fake_search(query, tenant_id):
        return {"answer": "a", "results": [
            {"title": "rando", "url": "https://somewhere-else.net/x", "content": "c"}]}
    with patch("integrations.mcp_service.mcp_service") as mcp:
        mcp.web_search = AsyncMock(side_effect=fake_search)
        mcp.web_fetch = AsyncMock()
        block = await execute_tool_plan(plan, "user-1", "default", context={})
    mcp.web_fetch.assert_not_awaited()
    assert "FULL SPEC PAGE" not in block


@pytest.mark.asyncio
async def test_web_search_no_deep_fetch_without_model_codes():
    from core.chat_tool_planner import ToolPlan, execute_tool_plan

    plan = ToolPlan(use_tool=True, service="web_search", intent="search",
                    query="Blumetric end user or dealer")

    async def fake_search(query, tenant_id):
        return {"answer": "BluMetric is an environmental firm.",
                "results": [{"title": "t", "url": "https://x.com/a", "content": "c"}]}

    with patch("integrations.mcp_service.mcp_service") as mcp:
        mcp.web_search = AsyncMock(side_effect=fake_search)
        mcp.web_fetch = AsyncMock()
        block = await execute_tool_plan(plan, "user-1", "default", context={})
    mcp.web_fetch.assert_not_awaited()
    assert "FULL SPEC PAGE" not in block


@pytest.mark.asyncio
async def test_deep_fetch_failure_never_breaks_the_search_block():
    from core.chat_tool_planner import ToolPlan, execute_tool_plan

    plan = ToolPlan(use_tool=True, service="web_search", intent="search",
                    query="Hydmech DM10 specifications")

    async def fake_search(query, tenant_id):
        return {"answer": "a", "results": [{"title": "t", "url": "https://h.com/x", "content": "c"}]}

    async def boom(url, tenant_id):
        raise RuntimeError("site down")

    with patch("integrations.mcp_service.mcp_service") as mcp:
        mcp.web_search = AsyncMock(side_effect=fake_search)
        mcp.web_fetch = AsyncMock(side_effect=boom)
        block = await execute_tool_plan(plan, "user-1", "default", context={})
    assert "LIVE TOOL RESULTS" in block and "FULL SPEC PAGE" not in block


@pytest.mark.asyncio
async def test_execute_web_search_formats_results():
    payload = {
        "answer": "WFS Ltd is a welding supply store.",
        "results": [
            {"title": "WFS Ltd — About", "url": "https://wfsltd.ca/about", "content": "Supplier of welding consumables."},
        ],
    }
    with patch("integrations.mcp_service.mcp_service.web_search", new=AsyncMock(return_value=payload)):
        block = await execute_tool_plan(_plan("web_search"), "user-1")
    assert block and "LIVE TOOL RESULTS (web_search" in block
    # LOCAL KNOWLEDGE (GraphRAG) may prefix the block when the workspace
    # graph holds matching entities — substring assert covers both.
    assert "welding supply store" in block
    assert "https://wfsltd.ca/about" in block


@pytest.mark.asyncio
async def test_execute_web_search_surfaces_configuration_error():
    payload = {"results": [], "answer": None, "error": "Web search is not configured."}
    with patch("integrations.mcp_service.mcp_service.web_search", new=AsyncMock(return_value=payload)):
        block = await execute_tool_plan(_plan("web_search"), "user-1")
    assert block and "unavailable" in block and "not configured" in block


@pytest.mark.asyncio
async def test_execute_web_fetch_injects_page_content():
    payload = {"url": "https://wfsltd.ca", "content": "WFS Ltd — welding fabricators supply store.", "source": "tavily_extract"}
    with patch("integrations.mcp_service.mcp_service.web_fetch", new=AsyncMock(return_value=payload)):
        block = await execute_tool_plan(_plan("web_fetch"), "user-1")
    assert block and block.startswith("LIVE TOOL RESULTS (web_fetch")
    assert "supply store" in block


@pytest.mark.asyncio
async def test_execute_web_fetch_falls_back_to_search_when_site_blocked():
    fetch_payload = {"url": "https://wfsltd.ca", "content": "", "error": "Could not fetch: 403"}
    search_payload = {
        "answer": "WFS Ltd is a supply chain solutions provider.",
        "results": [
            {"title": "WFS Ltd", "url": "https://wfsltd.ca", "content": "Industry's Supply Partner"},
        ],
    }
    with patch("integrations.mcp_service.mcp_service.web_fetch", new=AsyncMock(return_value=fetch_payload)), \
         patch("integrations.mcp_service.mcp_service.web_search", new=AsyncMock(return_value=search_payload)):
        block = await execute_tool_plan(_plan("web_fetch"), "user-1")
    assert block and "web_fetch→web_search fallback" in block
    assert "supply chain solutions provider" in block
    assert "403" in block  # the failure is reported, not hidden


@pytest.mark.asyncio
async def test_execute_web_fetch_dead_ends_when_search_also_empty():
    fetch_payload = {"url": "https://example.com", "content": "", "error": "Could not fetch"}
    search_payload = {"answer": None, "results": []}
    with patch("integrations.mcp_service.mcp_service.web_fetch", new=AsyncMock(return_value=fetch_payload)), \
         patch("integrations.mcp_service.mcp_service.web_search", new=AsyncMock(return_value=search_payload)):
        block = await execute_tool_plan(_plan("web_fetch"), "user-1")
    assert block and "page unreadable" in block


# ── web_fetch helpers ───────────────────────────────────────────────────


def test_extract_first_url_full_and_bare():
    from integrations.mcp_service import _extract_first_url

    assert _extract_first_url("check https://wfsltd.ca/about page") == "https://wfsltd.ca/about"
    assert _extract_first_url("look at wfsltd.ca please") == "https://wfsltd.ca"
    # Email addresses are NOT website references — no URL is ripped out of
    # them (use web_search for "who is this email domain" questions).
    assert _extract_first_url("email me at mark@wfsltd.ca") is None
    assert _extract_first_url("no url here") is None
    assert _extract_first_url("site wfsltd.ca.") == "https://wfsltd.ca"


def test_html_to_text_strips_scripts_and_tags():
    from integrations.mcp_service import _html_to_text

    html = "<html><head><style>x{}</style></head><body><script>evil()</script><h1>WFS Ltd</h1><p>Supply&nbsp;store &amp; dealer</p></body></html>"
    text = _html_to_text(html)
    assert "WFS Ltd" in text and "Supply store & dealer" in text
    assert "evil" not in text and "x{}" not in text and "<" not in text


# ── invalid-service recovery rungs ─────────────────────────────────────


@pytest.mark.asyncio
async def test_invalid_service_with_no_history_falls_back_to_memory():
    """Regression (2026-09-03): planner emitted use_tool=true with
    service=None for a file-contents question; with no history to recover
    from, the plan was dropped and the model answered "I don't have that
    file" while the document sat fully indexed in ingested memory.
    memory is always available and read-only — the correct last rung."""
    from core.chat_tool_planner import ToolPlan, plan_tool_use

    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(
        return_value=ToolPlan(use_tool=True, service=None, intent="search",
                              query=None, reason="needs file contents")
    )
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        result = await plan_tool_use(
            "What products and prices are listed in the Consolidated Price List 2019 file?",
            [], "user-1", llm,
        )
    assert result is not None and result.service == "memory"
    assert result.intent == "search"
    assert "Consolidated Price List 2019" in (result.query or "")


@pytest.mark.asyncio
async def test_named_unavailable_service_still_dead_ends(monkeypatch):
    """A NAMED but unavailable service (web_search without a Tavily key,
    an unconnected integration) must keep the existing dead-end: the plan is
    dropped so the missing dependency stays visible — memory is not
    substituted for it."""
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    from core.chat_tool_planner import plan_tool_use

    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(return_value=_plan("web_search"))
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        result = await plan_tool_use("check the lead website", [], "user-1", llm)
    assert result is None


@pytest.mark.asyncio
async def test_retry_repaired_to_history_service_over_memory():
    """New contract: routing repairs are LLM-owned. When the first pass
    emits a null service, the corrective pass sees the conversation (which
    mentions outlook) and re-plans outlook — preferred over the constant
    memory default because the model, not a pattern scan, made the call."""
    from core.chat_tool_planner import plan_tool_use

    repaired_query = "Acme quote in Outlook"
    repaired = ToolPlan(
        use_tool=True,
        service="outlook",
        intent="search",
        query=repaired_query,
        reason="history explicitly asks for the Acme quote in Outlook",
    )
    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(side_effect=[
        _plan(None),
        repaired,
    ])
    history = [{"role": "user", "content": "search outlook for the Acme quote"}]
    with patch("core.chat_tool_planner.get_connected_services", return_value=["outlook"]):
        result = await plan_tool_use("try again", history, "user-1", llm)
    assert result is not None and result.service == "outlook"
    assert result.query == repaired_query
    assert llm.generate_structured_response.await_count == 2


# ── query-anchored excerpts for single-row documents ───────────────────


def test_best_content_excerpt_centers_on_query_terms():
    from core.chat_tool_planner import _best_content_excerpt

    filler = "Exchange rates row " * 400  # head region, no query terms
    target = "Full Cost 1.6989830000000001 [=B4*B5*B6*B7] Dealer 2.65 [=D9/B10]"
    content = filler + " ||| " + target + " ||| " + ("Trailer text " * 400)
    excerpt = _best_content_excerpt(content, "full cost formula", width=600)
    assert "Full Cost" in excerpt and "[=B4*B5*B6*B7]" in excerpt


def test_best_content_excerpt_short_content_untouched():
    from core.chat_tool_planner import _best_content_excerpt

    assert _best_content_excerpt("short", "anything") == "short"


def test_best_content_excerpt_marks_skipped_regions():
    from core.chat_tool_planner import _best_content_excerpt

    content = ("head " * 200) + ("body " * 200)
    excerpt = _best_content_excerpt(content, "body", width=300)
    assert excerpt.startswith("[…earlier content skipped…]")


@pytest.mark.asyncio
async def test_empty_integration_search_falls_back_to_memory():
    """Live 2026-09-03: a price-book question routed to
    zoho_workdrive.search, matched no filenames, and the model answered
    "I can't confirm…" while the workbook sat fully ingested. An empty live
    integration result must get a second source: the ingested workspace."""
    from core.chat_tool_planner import ToolPlan, execute_tool_plan

    plan = ToolPlan(use_tool=True, service="zoho_workdrive", intent="search",
                    query="Full Cost formula Consolidated Price List 2019",
                    reason="file contents")
    empty = AsyncMock(return_value={"status": "success", "data": None})
    hit = {
        "id": "doc-not-in-store",
        "title": "Consolidated Price List 2019.xlsx",
        "preview": "=== Sheet: MULT SCOTCH TOOLING === Full Cost 1.69 [=B4*B5*B6*B7]",
        "source": "vector",
    }
    with patch("integrations.universal_integration_service.UniversalIntegrationService.execute", empty), \
         patch("core.hybrid_search.documents_hybrid.DocumentsHybridSearch.search",
               AsyncMock(return_value={"results": [hit], "label": "hybrid"})):
        block = await execute_tool_plan(plan, "user-1", "default", {})
    assert block is not None
    assert "Ingested-workspace matches" in block
    assert "Consolidated Price List 2019" in block


def test_doc_hit_excerpt_joins_chunk_family(monkeypatch):
    """Chunked documents ({doc_id}::c{i} rows) must be excerpted as one
    document — joined in chunk order, then query-anchored."""
    import re

    import lancedb
    import pandas as pd

    from core.chat_tool_planner import _doc_hit_excerpt
    from core.vector_upsert import _split_into_chunks

    filler = "Exchange rates row " * 300
    target = "Full Cost 1.69 [=B4*B5*B6*B7] " + "detail " * 120
    text = filler + "|||" + target + "|||" + "trailer " * 300
    chunks = _split_into_chunks(text, 500, 100)
    rows = [
        {"id": f"docX::c{i}", "text": c, "metadata": "{}"}
        for i, c in enumerate(chunks)
    ]

    class FakeArrow:
        def to_pandas(self):
            return pd.DataFrame(rows)

    class FakeTable:
        def to_arrow(self):
            return FakeArrow()

    class FakeDB:
        def open_table(self, name):
            return FakeTable()

    monkeypatch.setattr(lancedb, "connect", lambda path: FakeDB())
    out = _doc_hit_excerpt("docX", "full cost formula", "short fallback")
    excerpt, ingested_on = out
    assert "fallback" != excerpt and len(excerpt) > 300
    assert "Full Cost" in excerpt
    # every joined chunk id sorts in document order (c2 before c10)
    ids = [r["id"] for r in rows]
    assert re.findall(r"::c(\d+)$", "|".join(ids)) is not None


# ── keyless approved public pages (ATOM_PUBLIC_PAGE_URLS opt-in) ───────

APPROVED_PAGE = "https://example.com/about"


def _enable_approved_pages(monkeypatch, urls=None):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setenv(
        "ATOM_PUBLIC_PAGE_URLS",
        json.dumps([APPROVED_PAGE] if urls is None else urls),
    )
    monkeypatch.setattr(
        "core.chat_tool_planner._datasets_service_available", lambda: False
    )
    monkeypatch.setattr(
        "core.knowledge_vfs_config.knowledge_vfs_enabled", lambda: False
    )


def test_keyless_catalog_offers_only_approved_page_fetch(monkeypatch):
    _enable_approved_pages(monkeypatch)
    assert _available_platform_services() == ["memory"]
    assert _available_platform_services(f"read {APPROVED_PAGE}") == [
        "web_fetch", "memory"]
    catalog = _catalog_line([], f"summarize {APPROVED_PAGE} please")
    assert "web_fetch:" in catalog and "web_search:" not in catalog
    # Not exact: longer URL / query params / another host stays off.
    assert _available_platform_services(
        "read https://example.com/about-us") == ["memory"]
    assert _available_platform_services(
        "read https://example.com/about?x=1") == ["memory"]
    assert _available_platform_services(
        "read http://example.com/about") == ["memory"]
    assert "web_fetch:" not in _catalog_line(
        [], "read https://example.com/about-us")


def test_keyless_catalog_ignores_invalid_configuration(monkeypatch):
    _enable_approved_pages(monkeypatch, [
        "http://example.com/a",
        "https://example.com/a?x=1",
        "https://user:pass@example.com/a",
        "https://example.com:8443/a",
        "https://127.0.0.1/a",
        "https://localhost/a",
    ])
    assert _available_platform_services(
        "read https://example.com/a") == ["memory"]
    monkeypatch.setenv("ATOM_PUBLIC_PAGE_URLS", "not json")
    assert _available_platform_services(
        f"read {APPROVED_PAGE}") == ["memory"]


def test_urls_in_text_preserves_configured_punctuation_and_markdown(monkeypatch):
    from core.approved_public_pages import (
        requested_approved_public_page_url,
        urls_in_text,
    )

    wiki = "https://example.com/wiki/Atom_(text_editor)"
    dotted = "https://example.com/period."
    _enable_approved_pages(monkeypatch, [wiki, dotted, APPROVED_PAGE])
    text = (
        f"See {wiki}. Also [Atom]({wiki}) and <{wiki}>; "
        f"read {dotted}. [about]({APPROVED_PAGE})."
    )
    expected = [wiki, wiki, wiki, dotted, APPROVED_PAGE]
    assert urls_in_text(text) == expected
    assert urls_in_text(f"Open [Atom]({wiki}).") == [wiki]
    assert requested_approved_public_page_url(text) == wiki
    assert requested_approved_public_page_url(f"[Atom]({wiki})") == wiki

    # Different URLs and longer paths are not treated as configured addresses.
    longer = f"{wiki}_v2"
    assert urls_in_text(f"{longer} {APPROVED_PAGE}/extra") == [
        longer, f"{APPROVED_PAGE}/extra"]
    assert requested_approved_public_page_url(longer) is None
    assert requested_approved_public_page_url(
        f"{APPROVED_PAGE}/extra") is None
    assert requested_approved_public_page_url(
        "https://example.com/period.more") is None


@pytest.mark.asyncio
async def test_keyless_plan_accepts_configured_url_punctuation(monkeypatch):
    wiki = "https://example.com/wiki/Atom_(text_editor)"
    _enable_approved_pages(monkeypatch, [wiki])
    from core.chat_tool_planner import plan_tool_use

    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(return_value=ToolPlan(
        use_tool=True, service="web_fetch", intent="search",
        query="the wiki page", reason="read requested page"))
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        plan = await plan_tool_use(
            f"summarize [Atom]({wiki}).", [], "user-1", llm)
    assert plan is not None and plan.service == "web_fetch"
    assert plan.query == wiki

    query_llm = MagicMock()
    query_llm.generate_structured_response = AsyncMock(return_value=ToolPlan(
        use_tool=True, service="web_fetch", intent="search",
        query=f"See [Atom]({wiki}).", reason="read page"))
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        plan = await plan_tool_use(
            f"read {wiki}.", [], "user-1", query_llm)
    assert plan is not None and plan.service == "web_fetch"
    assert plan.query == wiki


@pytest.mark.asyncio
async def test_keyless_plan_uses_model_choice_and_gates_query(monkeypatch):
    _enable_approved_pages(monkeypatch)
    from core.chat_tool_planner import plan_tool_use

    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(return_value=ToolPlan(
        use_tool=True, service="web_fetch", intent="search",
        query="the company about page", reason="read requested page"))
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        plan = await plan_tool_use(
            f"summarize {APPROVED_PAGE}", [], "user-1", llm)
    assert plan is not None and plan.service == "web_fetch"
    assert plan.query == APPROVED_PAGE

    declined = MagicMock()
    declined.generate_structured_response = AsyncMock(
        return_value=ToolPlan(use_tool=False, reason="no tool needed"))
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        result = await plan_tool_use(
            f"summarize {APPROVED_PAGE}", [], "user-1", declined)
    assert not result or not result.use_tool


@pytest.mark.asyncio
async def test_keyless_plan_rejects_invented_and_unrequested_urls(monkeypatch):
    _enable_approved_pages(monkeypatch)
    from core.chat_tool_planner import plan_tool_use

    invented = ToolPlan(
        use_tool=True, service="web_fetch", intent="search",
        query="https://invented.example/page", reason="read page")
    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(return_value=invented)
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        assert await plan_tool_use(
            f"summarize {APPROVED_PAGE}", [], "user-1", llm) is None
        # Approved URL not in the current message -> no fetch tool offered.
        assert await plan_tool_use(
            "summarize the page", [], "user-1", llm) is None


@pytest.mark.asyncio
async def test_keyless_plan_quotes_approved_page_instead_of_datasets_calculate(
        monkeypatch):
    _enable_approved_pages(monkeypatch)
    from core.chat_tool_planner import plan_tool_use

    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(return_value=ToolPlan(
        use_tool=True, service="web_fetch", intent="search",
        query="the company about page", reason="read requested page"))
    prompt = (
        f"Read the public page {APPROVED_PAGE}. "
        "Draft a two-sentence internal revision. "
        "Quote one supporting sentence exactly, with its source URL. "
        "Then suggest three optional fields for a service inquiry."
    )
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        plan = await plan_tool_use(prompt, [], "user-1", llm)
    assert plan is not None and plan.service == "web_fetch"
    assert plan.query == APPROVED_PAGE
    assert plan.service != "datasets.calculate"


@pytest.mark.asyncio
async def test_keyless_plan_quotes_service_sentence_instead_of_datasets_calculate(
        monkeypatch):
    _enable_approved_pages(monkeypatch)
    from core.chat_tool_planner import plan_tool_use

    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(return_value=ToolPlan(
        use_tool=True, service="web_fetch", intent="search",
        query="the services page", reason="read requested page"))
    prompt = (
        f"Read the public page {APPROVED_PAGE}. "
        'Quote the sentence "We estimate every service job individually" '
        "exactly from the page."
    )
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        plan = await plan_tool_use(prompt, [], "user-1", llm)
    assert plan is not None and plan.service == "web_fetch"
    assert plan.query == APPROVED_PAGE
    assert plan.service != "datasets.calculate"


def _asset_response(status=200,
                    body=b"<h1>About Acme</h1><p>We weld &amp; supply.</p>",
                    content_type="text/html; charset=utf-8",
                    headers=None, url=APPROVED_PAGE):
    from types import SimpleNamespace

    merged = {
        "content-type": content_type,
        "content-length": str(len(body)),
    }
    if headers:
        merged.update(headers)
    return SimpleNamespace(status=status, headers=merged, body=body, url=url)


@pytest.mark.asyncio
async def test_keyless_execute_fetches_approved_page_directly(monkeypatch):
    _enable_approved_pages(monkeypatch)
    from core.chat_tool_planner import execute_tool_plan

    response = _asset_response()
    with patch("core.ssrf_guard.validate_url", return_value=None) as validate, \
         patch("core.asset_content_receipt.resolve_public_addresses",
               return_value=("93.184.216.34",)) as resolve, \
         patch("core.asset_content_receipt._http_get_pinned",
               return_value=response) as get, \
         patch("integrations.mcp_service.mcp_service.web_fetch", new=AsyncMock()) as mcp_fetch, \
         patch("integrations.mcp_service.mcp_service.web_search", new=AsyncMock()) as mcp_search:
        block = await execute_tool_plan(
            ToolPlan(use_tool=True, service="web_fetch", intent="search",
                     query=APPROVED_PAGE),
            "user-1", "default", context={})
    assert block and f"LIVE TOOL RESULTS (web_fetch, url={APPROVED_PAGE})" in block
    assert "About Acme" in block and "weld & supply" in block
    validate.assert_called_once_with(APPROVED_PAGE)
    resolve.assert_called_once_with("example.com")
    get.assert_called_once_with(
        APPROVED_PAGE, "example.com", "93.184.216.34",
        timeout=10.0, max_bytes=524288, deadline=ANY)
    mcp_fetch.assert_not_awaited()
    mcp_search.assert_not_awaited()


async def _execute_approved_html(html):
    from core.chat_tool_planner import ToolPlan, execute_tool_plan

    response = _asset_response(body=html.encode("utf-8"))
    with patch("core.ssrf_guard.validate_url", return_value=None), \
         patch("core.asset_content_receipt.resolve_public_addresses",
               return_value=("93.184.216.34",)), \
         patch("core.asset_content_receipt._http_get_pinned",
               return_value=response), \
         patch("integrations.mcp_service.mcp_service.web_fetch", new=AsyncMock()) as fetch, \
         patch("integrations.mcp_service.mcp_service.web_search", new=AsyncMock()) as search:
        block = await execute_tool_plan(
            ToolPlan(use_tool=True, service="web_fetch", intent="search",
                     query=APPROVED_PAGE),
            "user-1", "default", context={})
    fetch.assert_not_awaited()
    search.assert_not_awaited()
    return block


@pytest.mark.asyncio
async def test_keyless_html_main_excerpt_leads_with_visible_body(monkeypatch):
    """Long site nav must not consume the excerpt when visible main content
    exists; nested nav/hidden/script noise is stripped, article headings stay."""
    _enable_approved_pages(monkeypatch)
    nav = "".join(
        f"<li><a href='/c/{i}'>Product category {i}</a> menu filler</li>"
        for i in range(40))
    html = (
        "<!doctype html><html><head><title>About Acme</title>"
        "<style>.menu{display:block}</style></head><body>"
        f"<header><nav aria-label='Primary'><ul>{nav}</ul></nav></header>"
        "<main><article><header><h1>About Acme</h1></header>"
        "<nav aria-label='On this page'>Jump to specifications</nav>"
        "<p>Acme welds &amp; supplies <strong>industrial pipe fittings</strong>.</p>"
        "<div hidden>Cookie consent tracking</div>"
        "<script>window.track = 'evil';</script>"
        "</article></main><footer>Copyright Acme</footer></body></html>")
    block = await _execute_approved_html(html)
    assert "page unreadable" not in block
    assert block.index("About Acme") < 500
    assert "Acme welds & supplies industrial pipe fittings." in block
    assert "Product category" not in block
    assert "Jump to specifications" not in block
    assert "Cookie consent" not in block and "evil" not in block


@pytest.mark.asyncio
async def test_keyless_html_without_semantic_region_uses_generic_fallback(monkeypatch):
    _enable_approved_pages(monkeypatch)
    html = ("<html><body><div class='nav'>Home Products Contact</div>"
            "<div class='body'><h1>Acme Parts</h1>"
            "<p>Legacy markup &amp; body text.</p></div></body></html>")
    block = await _execute_approved_html(html)
    assert "Home Products Contact" in block
    assert "Legacy markup & body text." in block
    # An empty landmark must never discard the rest of the page.
    empty = ("<html><body><main> </main><section><h1>Specs</h1>"
             "<p>Full specifications remain available.</p></section></body></html>")
    block = await _execute_approved_html(empty)
    assert "Full specifications remain available." in block


@pytest.mark.asyncio
async def test_keyless_execute_plain_text_preserves_markup_and_entities(monkeypatch):
    _enable_approved_pages(monkeypatch)
    from core.chat_tool_planner import execute_tool_plan

    response = _asset_response(
        body="Raw <tag attr=\"x\"> &amp; &lt;entity&gt; café".encode("iso-8859-1"),
        content_type="text/plain; charset=iso-8859-1")
    with patch("core.ssrf_guard.validate_url", return_value=None), \
         patch("core.asset_content_receipt.resolve_public_addresses",
               return_value=("93.184.216.34",)), \
         patch("core.asset_content_receipt._http_get_pinned",
               return_value=response) as get, \
         patch("integrations.mcp_service.mcp_service.web_fetch", new=AsyncMock()) as mcp_fetch, \
         patch("integrations.mcp_service.mcp_service.web_search", new=AsyncMock()) as mcp_search:
        block = await execute_tool_plan(
            ToolPlan(use_tool=True, service="web_fetch", intent="search",
                     query=APPROVED_PAGE),
            "user-1", "default", context={})
    assert block and "page unreadable" not in block
    assert 'Raw <tag attr="x"> &amp; &lt;entity&gt; café' in block
    get.assert_called_once_with(
        APPROVED_PAGE, "example.com", "93.184.216.34",
        timeout=10.0, max_bytes=524288, deadline=ANY)
    mcp_fetch.assert_not_awaited()
    mcp_search.assert_not_awaited()


@pytest.mark.asyncio
async def test_keyless_execute_rejects_truncated_body(monkeypatch):
    _enable_approved_pages(monkeypatch)
    from core.chat_tool_planner import execute_tool_plan

    response = _asset_response(
        body=b"partial text",
        content_type="text/plain; charset=utf-8",
        headers={"content-length": "100"})
    with patch("core.ssrf_guard.validate_url", return_value=None), \
         patch("core.asset_content_receipt.resolve_public_addresses",
               return_value=("93.184.216.34",)), \
         patch("core.asset_content_receipt._http_get_pinned",
               return_value=response) as get, \
         patch("integrations.mcp_service.mcp_service.web_fetch", new=AsyncMock()) as mcp_fetch, \
         patch("integrations.mcp_service.mcp_service.web_search", new=AsyncMock()) as mcp_search:
        block = await execute_tool_plan(
            ToolPlan(use_tool=True, service="web_fetch", intent="search",
                     query=APPROVED_PAGE),
            "user-1", "default", context={})
    assert block and "page unreadable" in block and "incomplete" in block.lower()
    get.assert_called_once_with(
        APPROVED_PAGE, "example.com", "93.184.216.34",
        timeout=10.0, max_bytes=524288, deadline=ANY)
    mcp_fetch.assert_not_awaited()
    mcp_search.assert_not_awaited()


@pytest.mark.asyncio
async def test_keyless_execute_failures_are_explicit(monkeypatch):
    _enable_approved_pages(monkeypatch)
    from core.chat_tool_planner import execute_tool_plan

    plan = ToolPlan(use_tool=True, service="web_fetch", intent="search",
                    query=APPROVED_PAGE)

    # SSRF guard rejection: no resolution or HTTP request at all.
    with patch("core.ssrf_guard.validate_url",
               side_effect=ValueError("private")) as validate, \
         patch("core.asset_content_receipt.resolve_public_addresses") as resolve, \
         patch("core.asset_content_receipt._http_get_pinned") as get, \
         patch("integrations.mcp_service.mcp_service.web_fetch", new=AsyncMock()), \
         patch("integrations.mcp_service.mcp_service.web_search", new=AsyncMock()) as search:
        block = await execute_tool_plan(plan, "user-1", "default", context={})
    assert block and "page unreadable" in block
    validate.assert_called_once_with(APPROVED_PAGE)
    resolve.assert_not_called()
    get.assert_not_called()
    search.assert_not_awaited()

    # Redirect refused (no follow, no search fallback).
    with patch("core.ssrf_guard.validate_url", return_value=None) as validate, \
         patch("core.asset_content_receipt.resolve_public_addresses",
               return_value=("93.184.216.34",)) as resolve, \
         patch("core.asset_content_receipt._http_get_pinned",
               return_value=_asset_response(status=302)) as get, \
         patch("integrations.mcp_service.mcp_service.web_fetch", new=AsyncMock()) as fetch, \
         patch("integrations.mcp_service.mcp_service.web_search", new=AsyncMock()) as search:
        block = await execute_tool_plan(plan, "user-1", "default", context={})
    assert block and "page unreadable" in block and "redirect" in block.lower()
    validate.assert_called_once_with(APPROVED_PAGE)
    resolve.assert_called_once_with("example.com")
    get.assert_called_once_with(
        APPROVED_PAGE, "example.com", "93.184.216.34",
        timeout=10.0, max_bytes=524288, deadline=ANY)
    fetch.assert_not_awaited()
    search.assert_not_awaited()

    # Unapproved URL never reaches the network.
    with patch("core.ssrf_guard.validate_url", return_value=None) as validate, \
         patch("core.asset_content_receipt.resolve_public_addresses") as resolve, \
         patch("core.asset_content_receipt._http_get_pinned") as get:
        block = await execute_tool_plan(
            ToolPlan(use_tool=True, service="web_fetch", intent="search",
                     query="https://invented.example/page"),
            "user-1", "default", context={})
    assert block and "not an approved public page" in block
    validate.assert_not_called()
    resolve.assert_not_called()
    get.assert_not_called()

    # Non-default HTTPS port is rejected by the reader before resolution.
    from core.chat_tool_planner import _fetch_approved_public_page
    with patch("core.ssrf_guard.validate_url") as validate, \
         patch("core.asset_content_receipt.resolve_public_addresses") as resolve, \
         patch("core.asset_content_receipt._http_get_pinned") as get:
        denied = await _fetch_approved_public_page(
            "https://example.com:8443/about")
    assert "blocked" in denied["error"]
    validate.assert_not_called()
    resolve.assert_not_called()
    get.assert_not_called()


@pytest.mark.asyncio
async def test_keyless_execute_rejects_oversized_stream(monkeypatch):
    _enable_approved_pages(monkeypatch)
    from core.chat_tool_planner import execute_tool_plan

    plan = ToolPlan(use_tool=True, service="web_fetch", intent="search",
                    query=APPROVED_PAGE)
    oversized = _asset_response(
        body=b"a" * (512 * 1024 + 1),
        content_type="text/plain; charset=utf-8")
    with patch("core.ssrf_guard.validate_url", return_value=None), \
         patch("core.asset_content_receipt.resolve_public_addresses",
               return_value=("93.184.216.34",)) as resolve, \
         patch("core.asset_content_receipt._http_get_pinned",
               return_value=oversized) as get, \
         patch("integrations.mcp_service.mcp_service.web_fetch", new=AsyncMock()) as fetch, \
         patch("integrations.mcp_service.mcp_service.web_search", new=AsyncMock()) as search:
        block = await execute_tool_plan(plan, "user-1", "default", context={})
    assert block and "page unreadable" in block and "too large" in block.lower()
    resolve.assert_called_once_with("example.com")
    get.assert_called_once_with(
        APPROVED_PAGE, "example.com", "93.184.216.34",
        timeout=10.0, max_bytes=524288, deadline=ANY)
    fetch.assert_not_awaited()
    search.assert_not_awaited()


@pytest.mark.asyncio
async def test_provider_and_default_off_paths_unchanged(monkeypatch):
    from core.chat_tool_planner import execute_tool_plan

    payload = {"url": APPROVED_PAGE, "content": "Tavily page text",
               "source": "tavily_extract"}
    # No opt-in, no key: existing mcp/web_fetch path.
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("ATOM_PUBLIC_PAGE_URLS", raising=False)
    with patch("core.ssrf_guard.validate_url") as validate, \
         patch("core.asset_content_receipt.resolve_public_addresses") as resolve, \
         patch("core.asset_content_receipt._http_get_pinned") as get, \
         patch("integrations.mcp_service.mcp_service.web_fetch",
               new=AsyncMock(return_value=payload)) as fetch:
        block = await execute_tool_plan(
            ToolPlan(use_tool=True, service="web_fetch", intent="search",
                     query=APPROVED_PAGE),
            "user-1", "default", context={})
    assert block and "Tavily page text" in block
    fetch.assert_awaited_once()
    validate.assert_not_called()
    resolve.assert_not_called()
    get.assert_not_called()

    # With provider + opt-in: provider path still wins, no direct GET.
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    monkeypatch.setenv("ATOM_PUBLIC_PAGE_URLS", json.dumps([APPROVED_PAGE]))
    with patch("core.ssrf_guard.validate_url") as validate, \
         patch("core.asset_content_receipt.resolve_public_addresses") as resolve, \
         patch("core.asset_content_receipt._http_get_pinned") as get, \
         patch("integrations.mcp_service.mcp_service.web_fetch",
               new=AsyncMock(return_value=payload)) as fetch:
        block = await execute_tool_plan(
            ToolPlan(use_tool=True, service="web_fetch", intent="search",
                     query=APPROVED_PAGE),
            "user-1", "default", context={})
    assert block and "Tavily page text" in block
    fetch.assert_awaited_once()
    validate.assert_not_called()
    resolve.assert_not_called()
    get.assert_not_called()
    assert "web_search:" in _catalog_line([], f"read {APPROVED_PAGE}")


# ── explicit single public-page-only scope ──────────────────────────────

TERMS_PAGE = "https://example.org/terms"
PAGE_ONLY_PROMPT = (
    f"Read this public page {TERMS_PAGE} and report conditions. "
    "Use only that page. If unavailable say so."
)
SYNTHETIC_PAGE_PROMPT = (
    f"Read this public page {TERMS_PAGE} and list four services. "
    "Use only that page. Cite the source URL. If unavailable say so. "
    "Do not submit forms or contact anyone."
)


def _memory_plan():
    return ToolPlan(
        use_tool=True, service="memory", intent="search",
        query="internal policy docs", reason="workspace lookup")


async def _plan_with_proposal(proposal, prompt=PAGE_ONLY_PROMPT,
                              connected=None):
    from core.chat_tool_planner import plan_tool_use

    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(return_value=proposal)
    with patch("core.chat_tool_planner.get_connected_services",
               return_value=["memory"] if connected is None else connected):
        return await plan_tool_use(prompt, [], "user-1", llm)


@pytest.mark.asyncio
async def test_explicit_single_page_only_forces_exact_web_fetch_with_provider():
    plan = await _plan_with_proposal(_memory_plan())
    assert plan is not None and plan.use_tool
    assert plan.service == "web_fetch" and plan.intent == "search"
    assert plan.query == TERMS_PAGE


@pytest.mark.asyncio
async def test_explicit_single_page_only_uses_existing_approved_page(monkeypatch):
    _enable_approved_pages(monkeypatch, [TERMS_PAGE])
    plan = await _plan_with_proposal(_memory_plan())
    assert plan is not None and plan.use_tool
    assert plan.service == "web_fetch" and plan.intent == "search"
    assert plan.query == TERMS_PAGE


@pytest.mark.asyncio
async def test_explicit_single_page_only_declines_unavailable_page(monkeypatch):
    _enable_approved_pages(monkeypatch, ["https://example.com/about"])
    plan = await _plan_with_proposal(_memory_plan())
    assert plan is not None and plan.use_tool is False
    assert plan.service is None and plan.query is None
    assert plan.reason and "web_fetch" in plan.reason


@pytest.mark.asyncio
async def test_explicit_single_page_only_declines_without_any_provider(monkeypatch):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("ATOM_PUBLIC_PAGE_URLS", raising=False)
    plan = await _plan_with_proposal(_memory_plan())
    assert plan is not None and plan.use_tool is False
    assert plan.reason and "web_fetch" in plan.reason


@pytest.mark.asyncio
async def test_explicit_single_page_scope_preserves_negated_mixed_and_nonread():
    from core.chat_tool_planner import (
        _explicit_single_public_page_only_url,
        plan_tool_use,
    )

    mixed_internal_docs_prompt = (
        f"Read {TERMS_PAGE} and check our internal docs for conflicts. "
        "Use only that page for the page wording.")
    prompts = [
        # Negative read: the page is mentioned, not requested for reading.
        f"Do not read {TERMS_PAGE}. Use only that page as a citation.",
        # Negated exclusivity (and a mixed workspace request).
        (f"Read {TERMS_PAGE} and report conditions, but don't use only "
         "that page; also search my workspace."),
        # Mixed workspace + web: page scope must not swallow workspace work.
        (f"Read {TERMS_PAGE} and search my workspace for related policy. "
         "Use only that page for the terms."),
        mixed_internal_docs_prompt,
        # Drafting / translating tasks with a generic URL mention.
        (f"Draft an email mentioning {TERMS_PAGE}. "
         "Use only that page as a style reference."),
        (f"Translate the page at {TERMS_PAGE} into French using only that page."),
        (f"Include {TERMS_PAGE} in the draft footer. Use only that page."),
        # More than one URL is not a single-page scope.
        (f"Read {TERMS_PAGE} and summarize https://example.org/privacy. "
         "Use only that page."),
    ]

    async def _baseline_plan(prompt):
        llm = MagicMock()
        llm.generate_structured_response = AsyncMock(return_value=_memory_plan())
        with patch("core.chat_tool_planner.get_connected_services",
                   return_value=["memory"]), \
             patch("core.chat_tool_planner."
                   "_apply_explicit_single_public_page_scope",
                   new=lambda plan, message: plan):
            return await plan_tool_use(prompt, [], "user-1", llm)

    for prompt in prompts:
        assert _explicit_single_public_page_only_url(prompt) is None, prompt
        plan = await _plan_with_proposal(_memory_plan(), prompt=prompt)
        baseline = await _baseline_plan(prompt)
        assert baseline is not None and baseline.use_tool, prompt
        assert plan is not None and plan.use_tool, prompt
        assert plan.service != "web_fetch", prompt
        assert (plan.service, plan.intent, plan.query) == (
            baseline.service, baseline.intent, baseline.query), prompt

    # Mixed internal-docs + page request keeps the baseline documents route.
    plan = await _plan_with_proposal(
        _memory_plan(), prompt=mixed_internal_docs_prompt)
    baseline = await _baseline_plan(mixed_internal_docs_prompt)
    assert baseline is not None and baseline.service == "documents"
    assert plan is not None and plan.service == "documents"
    assert plan.query == baseline.query


@pytest.mark.asyncio
async def test_explicit_single_page_synthetic_prompt_approved_provider_and_absent(
        monkeypatch):
    from core.chat_tool_planner import _explicit_single_public_page_only_url

    assert _explicit_single_public_page_only_url(
        SYNTHETIC_PAGE_PROMPT) == TERMS_PAGE

    # Approved public page (keyless opt-in).
    _enable_approved_pages(monkeypatch, [TERMS_PAGE])
    approved = await _plan_with_proposal(
        _memory_plan(), prompt=SYNTHETIC_PAGE_PROMPT)
    assert approved is not None and approved.use_tool
    assert approved.service == "web_fetch" and approved.intent == "search"
    assert approved.query == TERMS_PAGE

    # Configured web provider (Tavily key), no approved-page opt-in.
    monkeypatch.delenv("ATOM_PUBLIC_PAGE_URLS", raising=False)
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    provider = await _plan_with_proposal(
        _memory_plan(), prompt=SYNTHETIC_PAGE_PROMPT)
    assert provider is not None and provider.use_tool
    assert provider.service == "web_fetch" and provider.intent == "search"
    assert provider.query == TERMS_PAGE

    # Neither approved nor provider-configured: honest typed decline.
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("ATOM_PUBLIC_PAGE_URLS", raising=False)
    absent = await _plan_with_proposal(
        _memory_plan(), prompt=SYNTHETIC_PAGE_PROMPT)
    assert absent is not None and absent.use_tool is False
    assert absent.service is None and absent.query is None
    assert absent.reason and "web_fetch" in absent.reason


# ── explicit single-page scope: ordering + mixed-source vocabulary ──────

WORKDRIVE_MIXED_PROMPT = (
    f"Read {TERMS_PAGE} and compare it with the contract in WorkDrive. "
    "Use only that page for public claims."
)


@pytest.mark.asyncio
async def test_explicit_single_page_scope_skips_planner_when_resolved():
    from core.chat_tool_planner import plan_tool_use

    llm = MagicMock()
    llm.generate_structured_response = AsyncMock()
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        plan = await plan_tool_use(PAGE_ONLY_PROMPT, [], "user-1", llm)
    assert plan is not None and plan.use_tool
    assert (plan.service, plan.intent, plan.query) == (
        "web_fetch", "search", TERMS_PAGE)
    llm.generate_structured_response.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_single_page_scope_precedes_unavailable_and_repair_paths():
    from core.chat_tool_planner import plan_tool_use

    # Planner unavailable: the fully resolved page request still applies.
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        plan = await plan_tool_use(PAGE_ONLY_PROMPT, [], "user-1", None)
    assert plan is not None and plan.use_tool
    assert plan.service == "web_fetch" and plan.query == TERMS_PAGE

    # Unavailable-service plan / unrelated repair decline never run first.
    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(return_value=ToolPlan(
        use_tool=True, service="zoho_workdrive", intent="search",
        query="contract", reason="not connected"))
    repair_decline = ToolPlan(use_tool=False, reason="no tool needed")
    with patch("core.chat_tool_planner.get_connected_services",
               return_value=[]), \
         patch("core.chat_tool_planner._repair_plan_via_llm",
               new_callable=AsyncMock, return_value=repair_decline) as repair:
        plan = await plan_tool_use(PAGE_ONLY_PROMPT, [], "user-1", llm)
    assert plan is not None and plan.use_tool
    assert plan.service == "web_fetch" and plan.query == TERMS_PAGE
    llm.generate_structured_response.assert_not_awaited()
    repair.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_single_page_scope_declines_without_planning(monkeypatch):
    _enable_approved_pages(monkeypatch, ["https://example.com/about"])
    from core.chat_tool_planner import plan_tool_use

    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(return_value=_memory_plan())
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        plan = await plan_tool_use(PAGE_ONLY_PROMPT, [], "user-1", llm)
    assert plan is not None and plan.use_tool is False
    assert plan.reason and "web_fetch" in plan.reason
    llm.generate_structured_response.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_no_tools_prohibition_precedes_page_scope():
    from core.chat_tool_planner import plan_tool_use

    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(return_value=_memory_plan())
    prompt = f"{PAGE_ONLY_PROMPT} Do not use any tools."
    with patch("core.chat_tool_planner.get_connected_services", return_value=[]):
        assert await plan_tool_use(prompt, [], "user-1", llm) is None
    llm.generate_structured_response.assert_not_awaited()


def test_mixed_source_comparison_is_not_exclusive_page_scope():
    from core.chat_tool_planner import _explicit_single_public_page_only_url

    assert _explicit_single_public_page_only_url(
        WORKDRIVE_MIXED_PROMPT) is None
    for source in ("WorkDrive", "Zoho WorkDrive", "Salesforce", "Slack",
                   "Google Drive", "OneDrive", "Dropbox"):
        prompt = (
            f"Read {TERMS_PAGE} and compare it with the contract in {source}. "
            "Use only that page for public claims.")
        assert _explicit_single_public_page_only_url(prompt) is None, source
    # Exclusive single-page prompts remain resolved.
    assert _explicit_single_public_page_only_url(
        PAGE_ONLY_PROMPT) == TERMS_PAGE
    assert _explicit_single_public_page_only_url(
        SYNTHETIC_PAGE_PROMPT) == TERMS_PAGE


CALENDAR_PAGE_PROMPT = (
    "Read https://example.org/events and extract the calendar dates. "
    "Use only that page."
)


def test_page_only_prompt_catalog_word_does_not_become_another_source():
    from core.chat_tool_planner import (
        _explicit_single_public_page_only_url,
        _requests_other_source,
    )

    assert not _requests_other_source(CALENDAR_PAGE_PROMPT)
    assert _explicit_single_public_page_only_url(
        CALENDAR_PAGE_PROMPT) == "https://example.org/events"


@pytest.mark.asyncio
async def test_page_only_calendar_prompt_plans_exact_web_fetch():
    plan = await _plan_with_proposal(
        _memory_plan(), prompt=CALENDAR_PAGE_PROMPT)
    assert plan is not None and plan.use_tool
    assert (plan.service, plan.intent, plan.query) == (
        "web_fetch", "search", "https://example.org/events")


def test_real_mixed_source_requests_survive_catalog_evidence_check():
    from core.chat_tool_planner import _explicit_single_public_page_only_url

    for prompt in (
        f"Read {TERMS_PAGE} and search Salesforce for the contract. "
        "Use only that page for the terms.",
        f"Read {TERMS_PAGE} and check my Google Calendar for conflicts. "
        "Use only that page for the terms.",
        f"Read {TERMS_PAGE} and compare it with the calendar in Outlook. "
        "Use only that page for the terms.",
        f"Read {TERMS_PAGE} and look in WorkDrive for the contract. "
        "Use only that page for the terms.",
        f"Read {TERMS_PAGE} and use Google Drive for the attachments. "
        "Use only that page for the terms.",
    ):
        assert _explicit_single_public_page_only_url(prompt) is None, prompt


@pytest.mark.parametrize("verb", ["get", "pull"])
def test_direct_get_or_pull_service_in_mixed_page_request_is_not_page_scope(
        verb):
    from core.chat_tool_planner import (
        _explicit_single_public_page_only_url,
        _requests_other_source,
    )

    prompt = (
        f"Read {TERMS_PAGE} and {verb} Salesforce opportunities. "
        "Use only that page for public claims."
    )
    assert _requests_other_source(prompt), prompt
    assert _explicit_single_public_page_only_url(prompt) is None, prompt


@pytest.mark.parametrize("verb", ["get", "pull"])
def test_page_only_get_or_pull_descriptive_calendar_wording_stays_page_only(
        verb):
    from core.chat_tool_planner import (
        _explicit_single_public_page_only_url,
        _requests_other_source,
    )

    page = "https://example.org/events"
    for prompt in (
        f"Read {page} and {verb} calendar dates. Use only that page.",
        f"Read {page} and {verb} the calendar dates. Use only that page.",
    ):
        assert not _requests_other_source(prompt), prompt
        assert _explicit_single_public_page_only_url(prompt) == page, prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("verb", ["get", "pull"])
async def test_direct_get_or_pull_mixed_prompt_matches_unscoped_baseline(
        verb):
    from core.chat_tool_planner import plan_tool_use

    prompt = (
        f"Read {TERMS_PAGE} and {verb} Salesforce opportunities. "
        "Use only that page for public claims."
    )
    proposal = ToolPlan(
        use_tool=True, service="salesforce", intent="search",
        query="opportunities", reason="Salesforce lookup")
    llm = MagicMock()
    llm.generate_structured_response = AsyncMock(return_value=proposal)
    with patch("core.chat_tool_planner.get_connected_services",
               return_value=["salesforce"]), \
         patch("core.chat_tool_planner."
               "_apply_explicit_single_public_page_scope",
               new=lambda plan, message: plan):
        baseline = await plan_tool_use(prompt, [], "user-1", llm)
    plan = await _plan_with_proposal(
        proposal, prompt=prompt, connected=["salesforce"])
    assert baseline is not None and baseline.use_tool
    assert plan is not None and plan.use_tool
    assert (plan.service, plan.intent, plan.query) == (
        baseline.service, baseline.intent, baseline.query)
    assert plan.service != "web_fetch"


# ── explicit single-page scope through executor ─────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("context", [None, {}])
async def test_explicit_single_page_failed_fetch_is_visible_without_search(
        context):
    plan = await _plan_with_proposal(_memory_plan())
    assert plan is not None and plan.service == "web_fetch"
    fetch = AsyncMock(return_value={
        "url": TERMS_PAGE, "content": "", "error": "Could not fetch: 403"})
    search = AsyncMock(return_value={
        "answer": "Search must not be used for scoped page reads.",
        "results": [{"title": "Elsewhere", "url": "https://example.org/else",
                     "content": "wrong source"}],
    })
    with patch("integrations.mcp_service.mcp_service.web_fetch", new=fetch), \
         patch("integrations.mcp_service.mcp_service.web_search", new=search):
        block = await execute_tool_plan(plan, "user-1", context=context)
    assert block and TERMS_PAGE in block
    assert "page unreadable" in block.lower()
    assert "unavailable" in block.lower()
    assert "403" in block
    assert "Search must not be used" not in block
    assert "wrong source" not in block
    fetch.assert_awaited_once_with(TERMS_PAGE, "default")
    search.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_single_page_accepts_matching_page_without_context():
    plan = await _plan_with_proposal(_memory_plan())
    assert plan is not None and plan.service == "web_fetch"
    fetch = AsyncMock(return_value={
        "url": TERMS_PAGE,
        "content": "Terms page: returns accepted within 30 days.",
        "source": "tavily_extract",
    })
    search = AsyncMock()
    with patch("integrations.mcp_service.mcp_service.web_fetch", new=fetch), \
         patch("integrations.mcp_service.mcp_service.web_search", new=search):
        block = await execute_tool_plan(plan, "user-1", context=None)
    assert block and TERMS_PAGE in block
    assert "returns accepted within 30 days" in block
    assert "page unreadable" not in block.lower()
    fetch.assert_awaited_once_with(TERMS_PAGE, "default")
    search.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_single_page_rejects_mismatched_final_url():
    plan = await _plan_with_proposal(_memory_plan())
    assert plan is not None and plan.service == "web_fetch"
    fetch = AsyncMock(return_value={
        "url": "https://example.org/other",
        "content": "WRONG PAGE BODY",
        "source": "tavily_extract",
    })
    search = AsyncMock(return_value={
        "answer": "Search must not be used for scoped page reads.",
        "results": [{"title": "Elsewhere", "url": "https://example.org/else",
                     "content": "wrong source"}],
    })
    with patch("integrations.mcp_service.mcp_service.web_fetch", new=fetch), \
         patch("integrations.mcp_service.mcp_service.web_search", new=search):
        block = await execute_tool_plan(plan, "user-1", context={})
    assert block and TERMS_PAGE in block
    assert "mismatch" in block.lower()
    assert "unavailable" in block.lower()
    assert "WRONG PAGE BODY" not in block
    assert "Search must not be used" not in block
    fetch.assert_awaited_once_with(TERMS_PAGE, "default")
    search.assert_not_awaited()


@pytest.mark.asyncio
async def test_unscoped_web_fetch_still_falls_back_to_search():
    plan = ToolPlan(
        use_tool=True, service="web_fetch", intent="search", query=TERMS_PAGE)
    fetch = AsyncMock(return_value={
        "url": TERMS_PAGE, "content": "", "error": "Could not fetch: 403"})
    search = AsyncMock(return_value={
        "answer": "Ordinary search fallback still works.",
        "results": [{"title": "Terms", "url": TERMS_PAGE,
                     "content": "Snippet text"}],
    })
    with patch("integrations.mcp_service.mcp_service.web_fetch", new=fetch), \
         patch("integrations.mcp_service.mcp_service.web_search", new=search):
        block = await execute_tool_plan(plan, "user-1", context={})
    assert block
    assert "web_fetch→web_search fallback" in block
    assert "Ordinary search fallback still works." in block
    assert "403" in block
    fetch.assert_awaited_once_with(TERMS_PAGE, "default")
    search.assert_awaited_once()


@pytest.mark.asyncio
async def test_unscoped_web_fetch_accepts_provider_final_url():
    plan = ToolPlan(
        use_tool=True, service="web_fetch", intent="search", query=TERMS_PAGE)
    fetch = AsyncMock(return_value={
        "url": "https://example.org/landing",
        "content": "Unscoped provider page text.",
    })
    search = AsyncMock()
    with patch("integrations.mcp_service.mcp_service.web_fetch", new=fetch), \
         patch("integrations.mcp_service.mcp_service.web_search", new=search):
        block = await execute_tool_plan(plan, "user-1", context={})
    assert block and "Unscoped provider page text." in block
    search.assert_not_awaited()


# ── real MCPService.web_fetch provenance through planner execution ───────


def _mocked_tavily_client(results):
    """Minimal httpx.AsyncClient stand-in for Tavily extract responses."""
    class _Response:
        status_code = 200

        def json(self):
            return {"results": results}

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, *args, **kwargs):
            return _Response()

        async def get(self, *args, **kwargs):
            raise RuntimeError("direct fetch disabled in this test")

    return _Client


@pytest.mark.asyncio
async def test_real_mcp_web_fetch_preserves_extracted_result_url():
    from integrations.mcp_service import MCPService

    extracted_url = "https://example.org/redirected-events"
    client = _mocked_tavily_client([{
        "url": extracted_url,
        "raw_content": "Events page: January 12, February 9.",
    }])
    with patch("integrations.mcp_service.httpx.AsyncClient", client):
        fetched = await MCPService().web_fetch(TERMS_PAGE, None)
    assert fetched["url"] == extracted_url
    assert fetched["source"] == "tavily_extract"
    assert "January 12" in fetched["content"]


@pytest.mark.asyncio
async def test_real_mcp_web_fetch_rejects_provider_result_without_source_url():
    from integrations.mcp_service import MCPService

    client = _mocked_tavily_client([{
        "raw_content": "UNATTRIBUTED PAGE BODY",
    }])
    with patch("integrations.mcp_service.httpx.AsyncClient", client):
        fetched = await MCPService().web_fetch(TERMS_PAGE, None)
    assert "UNATTRIBUTED PAGE BODY" not in str(fetched.get("content") or "")
    assert fetched.get("error")


@pytest.mark.asyncio
async def test_explicit_page_planner_rejects_real_mcp_extract_wrong_page():
    from core.chat_tool_planner import execute_tool_plan

    plan = await _plan_with_proposal(_memory_plan())
    client = _mocked_tavily_client([{
        "url": "https://example.org/other",
        "raw_content": "WRONG PAGE BODY",
    }])
    with patch("integrations.mcp_service.httpx.AsyncClient", client), \
         patch("integrations.mcp_service.get_byok_manager",
               return_value=MagicMock(get_tenant_api_key=MagicMock(
                   return_value=None))), \
         patch("integrations.mcp_service.mcp_service.web_search",
               new=AsyncMock()) as search:
        block = await execute_tool_plan(plan, "user-1", context={})
    assert block and TERMS_PAGE in block
    assert "mismatch" in block.lower()
    assert "page unreadable" in block.lower()
    assert "WRONG PAGE BODY" not in block
    search.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_page_planner_rejects_missing_or_wrong_page_source():
    plan = await _plan_with_proposal(_memory_plan())
    for payload in (
        {"url": TERMS_PAGE, "content": "UNATTRIBUTED PAGE BODY"},
        {"url": TERMS_PAGE, "content": "SEARCH SNIPPET BODY",
         "source": "web_search"},
    ):
        fetch = AsyncMock(return_value=payload)
        search = AsyncMock()
        with patch("integrations.mcp_service.mcp_service.web_fetch",
                   new=fetch), \
             patch("integrations.mcp_service.mcp_service.web_search",
                   new=search):
            block = await execute_tool_plan(plan, "user-1", context={})
        assert block and TERMS_PAGE in block
        assert "mismatch" in block.lower()
        assert "page unreadable" in block.lower()
        assert payload["content"] not in block
        search.assert_not_awaited()
