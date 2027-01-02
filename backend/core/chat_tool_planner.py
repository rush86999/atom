"""LLM-based tool planner for the chat path.

Replaces the regex intent gates (email-search detector, retry detector,
stopword term extraction) that only ever covered Outlook. Following the
harness patterns used in production agents (native tool-calling /
tool-retrieval; see AGENTS.md §3): a cheap structured-output LLM call reads
the conversation and decides whether answering needs FRESH data from one of
the user's CONNECTED integrations — for all 40+ services, not one.

Design notes (AGENTS.md §3 research, Aug 2026):
- Connected-first discovery (MCP "dynamic visibility"): the planner only
  sees services the user actually has tokens for, so the catalog stays
  small regardless of how many integrations the platform supports.
- Meta-tool shape: the planner returns (service, intent, query) rather than
  one schema per integration operation; `INTENT_ACTIONS` maps the intent to
  each family's real action name in UniversalIntegrationService.
- Read-only: search/list only. Mutations stay behind the maturity and
  governance gates (MCP email tools, HITL proposals) — the planner can
  never trigger a write.

Every leg is fault-isolated: a planner failure or executor error degrades
to "no tool block" and the model answers from transcript/memory, never
raising into the chat path.
"""
# Deferred annotations: functions above reference ToolPlan in their
# signatures before the class is defined; Python 3.14 (server) evaluates
# annotations lazily (PEP 649) but 3.11 tooling evaluates eagerly and the
# import died with NameError.
from __future__ import annotations

import datetime as _dt_module
import asyncio
import json
import logging
import re
import time
from pathlib import Path
import os
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field, PrivateAttr, field_validator

try:  # canvas-target text for the relevance judgments below; the module
      # is fault-isolated at every use site, so absence degrades to "".
    from core.plan_relevance import canvas_topic_text
except Exception:  # noqa: BLE001 — planner must import without it
    def canvas_topic_text(canvas: Optional[Dict[str, Any]]) -> str:
        return ""

logger = logging.getLogger(__name__)

# Connects provider names as stored in integration_tokens to the service
# names UniversalIntegrationService dispatches on.
_PROVIDER_ALIASES = {
    "microsoft": "outlook",
    "office365": "outlook",
    "azure": "outlook",
    "google": "gmail",
    "gdrive": "google_drive",
    # The canonical suite-wide OAuth grant fans out to zoho_* provider rows,
    # but the "zoho" row itself is a service name nobody implements — as a
    # connected entry it invited the planner to plan a dead service. Its
    # searchable face is the CRM.
    "zoho": "zoho_crm",
}

# Intent -> real action name per service family in
# UniversalIntegrationService._dispatch_execution. Kept in ONE place so
# adding an integration is adding a row, not a new regex.
_INTENT_ACTIONS: Dict[str, Dict[str, str]] = {
    "default": {"search": "search", "list": "list"},
    "slack": {"search": "search_messages", "list": "list_channels"},
    "teams": {"search": "search_messages", "list": "list_channels"},
    "discord": {"search": "search_messages", "list": "list_channels"},
    "telegram": {"search": "search_messages", "list": "list_channels"},
    # Inventory has no generic "search" handler in _execute_finance — without
    # this row a planned zoho_inventory.search matched no branch and every
    # "is it in stock" answer was really the ingested-file memory search
    # (live 2026-09-03: WG-350DSAV in stock, agent said "no live stock
    # records").
    "zoho_inventory": {"search": "search_items", "list": "list_items"},
}

# File-storage services expose a `read` intent (download + extract + return a
# query-anchored excerpt). The 3-step file journey — find the file, OPEN it,
# find the row — previously dead-ended after step 1: search returned only
# metadata, no executor action existed for opening, so the model narrated the
# row it could not see (live 2026-09-03 price-book miss). Hybrid search over
# the ingested workspace stays the FAST path for "what's the price?"-style
# questions; `read` is for when the user explicitly wants the file opened.
_STORAGE_SERVICES = (
    "zoho_workdrive", "google_drive", "onedrive", "dropbox", "box",
)
# Mailbox/chat services routed through the universal path (outlook has its
# own dedicated leg). Defined HERE, ahead of the derived sets below: a
# ``_LOCAL_STORE_SERVICES`` built from ``_COMMUNICATION_SERVICES`` before the
# tuple existed raised NameError at import and took the whole planner down.
_COMMUNICATION_SERVICES = (
    "gmail", "slack", "teams", "discord", "google_chat", "telegram",
    "whatsapp", "zoho_mail",
)
# Mailbox/chat services routed through the universal path (outlook has its
# own dedicated leg). Every one of them shares Graph's failure class: the
# live search ranks by opaque provider relevance, misses sender ADDRESSES,
# and fills its slots with unrelated recent traffic — while the ingested
# comms store holds deterministic sender/recipient copies of everything the
# workspace has seen. Their blocks therefore get the same ranked ingested-
# copy supplement (live 2026-09-06: the jschulz thread sat in the store
# while outlook's live search returned other customers' lead forms; the
# identical shape is one token grant away for gmail/slack/telegram).
# (Tuple defined above, before _LOCAL_STORE_SERVICES derives from it.)
# Mailbox providers that support the on-demand `ingest` intent (pull a
# message's body + attachments from the integration INTO memory).
_MAILBOX_SERVICES = ("outlook", "gmail")


# Where QUOTED content can live locally: the correspondence/file stores.
# The provenance floor only ever diverts a live record-app plan into these.
_LOCAL_STORE_SERVICES = frozenset(
    {"memory", "documents", "datasets", "outlook", "gmail"}
    | set(_STORAGE_SERVICES)
    | set(_COMMUNICATION_SERVICES)
)

# Services with no upstream integration to pull FROM: the platform web tools
# and the local memory/dataset stores. Any other service supports `ingest`.
_INGEST_EXCLUDED_SERVICES = frozenset(
    {"web_search", "web_fetch", "memory", "datasets", "documents"}
)
# Distinguishes "kill switch" from "autonomy gate" in ingest-core results so
# each block can keep its original user-facing wording.
_INGEST_DISABLED_REASON = "__ingest_disabled__"


def _haystack_has_address(query: str, context: Optional[Dict[str, Any]]) -> bool:
    """True when an email-address fragment appears in the query or recent
    history — the trigger for the ingested-mailbox supplement on ANY
    service (a CRM lead lookup by address benefits from the thread copies
    just as much as a mailbox search does)."""
    import re as _re

    hay = query + " " + " ".join(
        _entry_text(m) for m in ((context or {}).get("history") or [])[-6:]
    )
    return bool(_re.search(r"[\w.+-]+@[\w.-]+\.\w+", hay))

# Live search services whose queries identifiers must never be lost from.
# Two tolerance grades, both safe for the net (the net only fires when the
# draft query carries NO identifier token, and only APPENDS ≤2 codes from
# the conversation):
#   - zoho_inventory: server APIs match whole NAME tokens (Zoho search_text
#     ANDs its tokens; "Linmac WG-350DSAV" → 0 hits though the item is in
#     stock) — ZohoInventoryService.search_items breaks the enriched query
#     into per-token attempts (live 2026-09-04, three consecutive turns
#     planned only "bandsaw" while the conversation carried WG-350DSAV).
#   - the client-side-filtered families (finance, zoho_crm, linear, asana,
#     github, mailchimp, google_calendar): UniversalIntegrationService
#     filters them with the ranked any-term filter
#     (core.identifier_search.filter_by_terms), so extra terms widen
#     rather than zero out the match set.
# Deliberately EXCLUDED: services whose search is a provider-side API with
# unverified multi-term semantics (monday, jira, trello, freshdesk,
# intercom, gitlab, salesforce, hubspot, notion) — an appended token can
# zero those out server-side; add them only with a tolerance check first.
_ITEM_SEARCH_SERVICES = (
    "zoho_inventory",
    # finance — invoices/payments/items carry catalog codes
    "zoho_books", "quickbooks", "xero", "stripe",
    # crm — deals/leads reference the products
    "zoho_crm",
    # pm / dev / marketing / calendar — client-side ranked filters
    "linear", "asana", "github", "mailchimp", "google_calendar",
)
for _storage_svc in _STORAGE_SERVICES:
    _INTENT_ACTIONS[_storage_svc] = {
        "search": "search",
        "list": "list",
        "read": "read_file",
    }

# Short human descriptions the planner reads (kept compact — this prompt
# rides on every chat turn).
_SERVICE_DESCRIPTIONS = {
    "outlook": "email mailbox — correspondence with customers/dealers/suppliers: search messages by name, subject, company, keyword (top hits return with FULL bodies); `read` intent pulls FULL message bodies incl. quoted/forwarded threads when previews are cut off; `ingest` intent pulls a named message's body AND attachments into memory when they are not there yet (PDF/DOCX text; images OCR'd, textless photos described)",
    "gmail": "email mailbox — search messages; `ingest` intent pulls a message's body + attachments into memory on demand",
    "slack": "team chat — search messages and channels",
    "teams": "team chat — search messages",
    "discord": "community chat — search messages",
    "telegram": "messenger — search messages",
    "zoho_crm": "CRM — search leads, contacts, deals, accounts",
    "zoho_inventory": "YOUR OWN warehouse records — item quantities on hand in the inventory app, searched by exact model code ('WG-350DSAV', one code as the whole query — Zoho matches whole words only). A vendor's/dealer's price or availability inside THEIR email is their offer — find the message (memory/outlook), not here",
    "salesforce": "CRM — search leads, contacts, opportunities",
    "hubspot": "CRM — search contacts, companies, deals",
    "google_drive": "file storage — search documents and files; `read` intent opens a file and returns its contents (row-level)",
    "dropbox": "file storage — search files; `read` intent opens a file and returns its contents (row-level)",
    "onedrive": "file storage — search files; `read` intent opens a file and returns its contents (row-level)",
    "box": "file storage — search files; `read` intent opens a file and returns its contents (row-level)",
    "notion": "workspace docs — search pages",
    "zoho_workdrive": "file storage — search files; `read` intent opens a file and returns its contents (row-level)",
    "jira": "project tracker — search issues",
    "linear": "project tracker — search issues",
    "asana": "project tracker — search tasks",
    "trello": "project tracker — search cards",
    "monday": "project tracker — search items",
    "zendesk": "support desk — search tickets",
    "freshdesk": "support desk — search tickets",
    "intercom": "support chat — search conversations",
    "github": "code hosting — search repos, issues, PRs",
    "gitlab": "code hosting — search repos, issues",
    "shopify": "e-commerce — search orders, products, customers",
    "stripe": "payments — search payments, invoices",
    "quickbooks": "accounting — search invoices, customers",
    # Platform web tools: not OAuth integrations — available to every user
    # when a Tavily key is configured (env or tenant BYOK). Without these
    # the planner told agents "no web access exists" for website questions
    # and the reply model confabulated research findings instead.
    "web_search": "web search — search the public internet for facts about a company, person, product, or topic",
    "web_fetch": "browser — fetch and read a specific website page; put the site address (e.g. https://example.com) in the query",
    # Ingested-workspace memory: hybrid search over EVERYTHING ingestion
    # stored (emails, chats, documents, CRM records) — vector + lexical.
    # The first tool that queries the business's own ingested data directly;
    # available to every agent, no OAuth.
    "memory": "ingested workspace memory — search ALL emails, chats, documents and records the business has received or stored (emails by person/company/address, quotes, threads, file contents)",
    # SQL-queryable dataset catalog: every ingested spreadsheet materialized
    # into per-sheet tables (core/sheet_dataset_service). Answers WHERE a
    # value lives and returns the exact rows — the user should never have to
    # name the file. Also the OPEN lane for a NAMED spreadsheet (live
    # 2026-09-17 acceptance: 'open PRICE VIPUL (6).xlsx and check R235'
    # routed to documents.grep, which found nothing — the workbook's rows
    # live HERE; the planner had no signal that filename asks route to
    # datasets).
    "datasets": "dataset catalog — EVERY ingested spreadsheet (xlsx/xls/csv) as searchable rows. To OPEN a named spreadsheet ('PRICE VIPUL (6).xlsx', any '*.xlsx/csv' ask): search its filename HERE — returns that workbook's sheets, rows and formulas. Also for a specific value/code/model/part number: returns the exact rows plus the file and sheet they live in; `find_all` intent: Excel-style Find All — query is the value ALONE (or 'VALUE in FILE.xlsx' to scope to one workbook); returns EVERY cell containing it (file, sheet, cell address, value, formula) with exact counts, so 'where does X appear / which cells hold X / does X occur anywhere' are one lookup; `ask` intent answers questions about the APP'S OWN records by natural-language SQL over allowlisted tables (canvases, chat sessions, agents, goals/runs, workflow runs, approvals, accounting) — counts, lists, per-status breakdowns; `value_trace` intent: give item codes/model numbers (comma-separated, optionally 'ITEMS excluding FILE.xlsx') and it reports which OTHER cataloged documents (attachments, price lists, letters, worksheets) carry each item — use it to check whether a value was manually calculated in an attachment before calling it unsourced; `calculate` intent: run a calculation deterministically — three structured forms, plus NATURAL business requests: pass the user's own wording as the query when they ask e.g. 'Estimate this service job using our taught rates.' or 'Calculate the selling price for <item code> using the applicable workbook formula.' — the tool selects the taught formula or resolves the item to its authorized workbook cell, binds stated inputs (asking exactly for what is missing), invokes the engine and explains the result. The user should never need calculator syntax. NAMED-INPUT form (the general formula engine, no workbook needed): 'calculate expression EXPR with name=value ...' e.g. 'calculate expression ROUNDUP(hours*rate + materials, 0) with hours=17.5 rate=150 materials=0' — the supported language is arithmetic, ROUNDUP/ROUND/ROUNDDOWN/INT/ABS/MIN/MAX/SUM and named inputs; anything else returns the exact unsupported construct. WORKBOOK form (the workbook defines the calculation; teaching authorizes when it applies): 'calculate price for FILE.xlsx SHEET row N cell XN' — the file/sheet/row/cell come from the dataset search result's own addresses; the tool reconstructs the cell's full formula chain (inputs, parameter cells, rounding) and computes it, or returns an incomplete calculation naming the exact missing dependency. TAUGHT form: the query names the taught policy id, the base amount+currency, and k=v bindings: 'calculate taught-multiply-divide from 7627 CAD freight_amount=800 source=ROW106'. The available taught policy ids appear in the tool result on a miss. Use it whenever a price should be computed from the workbook's formulas or taught rules instead of guessed",
    # Knowledge VFS: the agent's file-system view over everything ingestion
    # stored. The lane that makes the grounding rule's 'full: …' citations
    # executable — open the COMPLETE line-numbered message behind a
    # truncated excerpt, or regex-search every stored email/file.
    "documents": "workspace files & FULL email threads — `cat` intent: query is the VFS path cited on evidence lines ('full: knowledge/conversations/<id>/content.lines') and returns the COMPLETE line-numbered message; `grep` intent: query is an exact string/regex ('5,350', 'F-5216'), optionally ' … in knowledge/conversations', scanning EVERY stored message and file; `read` intent: query is a VFS path, optionally with start_line=/max_lines= (every grep citation hint carries them), for a BOUNDED line window with paging metadata — prefer it when the artifact may be huge; `head`/`tail`/`ls` skim. SPREADSHEET rows are NOT here — they live in datasets (this lane sees a workbook only as a stored file, not as rows). Use when a search excerpt is truncated or a value hides mid-thread; for open questions prefer memory/datasets",
}

# Web tools that ship with the platform (key-gated, no user OAuth needed).
_PLATFORM_SERVICES = ("web_search", "web_fetch")


# Anti-fabrication contract appended to every LIVE TOOL RESULTS block. Live
# 2026-09-03: asked for a machine's price "from the consolidated price list",
# the reply model quoted $14,500.00 and even rendered an "exact row" from the
# workbook — a row that existed nowhere. The evidence excerpts never carried
# the figure, but nothing told the model to say so instead of filling the
# gap from plausibility (and when the user quoted the true value, $14,145.00,
# the model immediately "found the exact row" for that too). Same pattern the
# production harnesses solve with grounded/cited generation: specific values
# may come ONLY from attached evidence; absence must be reported, not paved.
# datasets.find_all query scope: "VALUE in FILE.xlsx" names one workbook.
_FIND_ALL_SCOPE_RE = re.compile(
    r"^(.+?)\s+in\s+([A-Za-z0-9 ()&+._\-]+\.(?:xlsx|xlsm|xlsb|xls|csv|tsv))\s*$",
    re.IGNORECASE)
_GROUNDING_RULE = (
    "GROUNDING RULE: specific facts (names, figures, prices, dates, "
    "quotations) must come from the evidence above. If the exact value the "
    "user asks about is not visible in this evidence, say what was found "
    "and that the source itself must be opened for the exact value — do "
    "not fill the gap from memory and do not present recalled values as "
    "if read from the source. "
    "BEFORE concluding anything is missing: mailbox/document lines are "
    "EXCERPTS and long quoted threads run to tens of thousands of chars. "
    "Every [ingested mailbox] line carries "
    "'full: knowledge/conversations/<id>' — the COMPLETE line-numbered "
    "message. Open it with documents.cat(path + '/content.lines') (skim with "
    "documents.head / documents.tail); to search EVERY stored message use "
    "documents.grep with path_prefix 'knowledge/conversations'. Only after "
    "that may you say a value is not in the mailbox. "
    "An absence claim may only be as wide as the search performed: an "
    "'emails we sent' question includes internal forwards, and one match never "
    "shows there were no others. "
    "If the evidence shows a source the user asked for was NOT found: state "
    "what was searched (which store, which query) and what came back — scoped, "
    "not global. NEVER promise an action in this reply ('I will open it now') "
    "— the lookups above already ran; you cannot run more mid-reply. And do "
    "not ask permission for something the user's current message already "
    "authorized: if they told you to open or check a source and it was not "
    "retrieved, say exactly that and offer the NEXT concrete search (a "
    "different store or query), not a repeat of their instruction as a "
    "question."
)


#: Currency-ish numeric claims. Matches $8,880.00 / $8,880 / 8,880.00 / 5350
#: (also inside markdown tables and "= $4,815.00" arithmetic).
_MONEY_RE = re.compile(r"\$\s?\d[\d,]*(?:\.\d{1,2})?|\b\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?\b")
#: Words that mark a figure the reply itself presents as an intermediate
#: DERIVED value rather than something read from a source.
_ARITHMETIC_RE = re.compile(
    r"\b(?:÷|\u00f7|/)\s?0?\.\d+|\*\s?0?\.\d+|\bmarkup\b|\badd[- ]?back\b|"
    r"\+\s?\$?\d[\d,]*(?:\.\d{1,2})?\s*(?:markup|on top|for)",
    re.IGNORECASE,
)


#: Evidence side also matches BARE integers: the workbook stores
#: ``5350 | 4815.0 | 7519.0`` while the reply renders ``$5,350.00`` — the same
#: value must compare equal, or every grounded figure looks invented.
_BARE_NUM_RE = re.compile(r"\b\d{3,}\b")


def _money_canon(text: str, include_bare: bool = True) -> set:
    """Canonical numeric values from ``text`` (commas stripped, cents
    normalized): '$8,880.00', '8880.00', '8880' and a bare '8880' all collapse
    to one comparable form. ``include_bare`` is for EVIDENCE text; the reply
    side does not treat bare integers as money claims."""
    out = set()

    def _add(val: float) -> None:
        if val.is_integer():
            out.add(str(int(val)))
            out.add("%.2f" % val)
        else:
            out.add(("%.2f" % val).rstrip("0").rstrip("."))
            out.add("%.2f" % val)

    for m in _MONEY_RE.finditer(text or ""):
        raw = m.group(0).replace("$", "").replace(",", "").strip()
        try:
            _add(float(raw))
        except ValueError:
            continue
    if include_bare:
        for m in _BARE_NUM_RE.finditer(text or ""):
            try:
                _add(float(m.group(0)))
            except ValueError:
                continue
    return out


def _unsupported_figures(reply: str, evidence: str) -> List[str]:
    """Figures the reply states that the evidence does NOT contain.

    Live 2026-09-15: asked how the $8,880 list price was derived, the agent
    produced a four-step chain — ``$5,350 → +10% = $5,885 → ÷0.70 = $8,407 →
    +$473 = $8,880`` — and presented it as the derivation. Every intermediate
    is invented: the cited workbook row (`PRICE VIPUL (6).xlsx` row 235, the
    F-5216 line) contains 5,350 / 4,815 / 5,515 / 5,625.30 / 6,465.86 /
    7,518.44 / **7,519** — and 8,880 belongs to a DIFFERENT machine (the
    Tennsmith 52T list price in the draft quote).

    The verify panel SAW this (``grounded=False``) twice and acted on neither:
    it runs in shadow mode, only on high-complexity turns, and its enforce
    branch requires ``high``/``partial`` agreement — an *ambiguous* 1/3 vote
    ships the reply. This check is deterministic, costs one regex pass, and
    needs no judge: any formatted amount in the reply that appears nowhere in
    the evidence is reported. Cross-turn figures (the user's own earlier
    message) are the caller's to whitelist."""
    if not reply:
        return []
    ev = _money_canon(evidence or "")
    flagged = []
    for m in _MONEY_RE.finditer(reply):
        raw = m.group(0).replace("$", "").replace(",", "").strip()
        try:
            val = float(raw)
        except ValueError:
            continue
        # Only currency-SHAPED or explicitly grouped figures: a bare 2026 or a
        # quantity must not trip this.
        if "$" not in m.group(0) and "," not in m.group(0) and val < 1000:
            continue
        forms = {str(int(val)) if val.is_integer() else ("%.2f" % val).rstrip("0").rstrip("."),
                 "%.2f" % val}
        if not (forms & ev):
            flagged.append(m.group(0).strip())
    # Order-preserving de-dup.
    seen = set()
    out = []
    for f in flagged:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


#: The two evidence sides a figure can legitimately come from. A reply
#: sentence that attributes a canvas-only figure to the approved source (or
#: a source-only figure to the draft) is misattributed even when the number
#: exists somewhere in the turn — presence alone is not attribution.
_DRAFT_HINT_RE = re.compile(
    r"\b(?:draft|quotation|quote|canvas|current draft)\b", re.IGNORECASE)
_SOURCE_HINT_RE = re.compile(
    r"\b(?:approved (?:record|source|terms)|source document|"
    r"the document|uploaded document|reference document|the file)\b",
    re.IGNORECASE)
_SENTENCE_BOUNDARY_RE = re.compile(
    r"""(?<=[.!?])\s+(?=[A-Z"'])""")


def _money_forms(raw: str) -> set:
    value = raw.replace("$", "").replace(",", "").strip()
    try:
        number = float(value)
    except ValueError:
        return set()
    if number.is_integer():
        return {str(int(number)), "%.2f" % number}
    return {("%.2f" % number).rstrip("0").rstrip("."), "%.2f" % number}


def _tool_source_names(tool_text: str) -> List[str]:
    return [
        str(m.group(1)).strip()
        for m in re.finditer(
            r"^\s*-\s*\[[^\]]+\]\s*([^:]+):", tool_text or "",
            re.MULTILINE)
        if str(m.group(1)).strip()]


def serialize_canvas_evidence(canvas_ctx: Any, canvas_context: Any,
                             max_chars: int = 24000) -> str:
    """Serialize the open canvas for the figure-grounding guard.

    The route resolves the canvas and passes it as ``canvas_context``; the
    reply method also resolves its own local ``_canvas_ctx`` for some
    turns. A fresh comparison conversation can have the local one empty
    while the passed context carries the draft — read both, preferring
    whichever actually has content. This is the attempt-4 S3 failure:
    the guard read only the empty local value and flagged the draft's
    $48,000.00 as unsourced.
    """
    entries = []
    for source in (canvas_ctx, canvas_context):
        if not isinstance(source, dict):
            continue
        content = source.get("content")
        if content is None:
            content = source.get("canvas_content") or source.get("body")
        if content is None:
            continue
        try:
            from core.chat_canvas_editor import _serialize_content

            serialized = str(_serialize_content(content))[:max_chars]
        except Exception:  # noqa: BLE001 — additive evidence
            continue
        # An empty local content must not shadow the populated resolved
        # context. Only non-empty serializations are evidence.
        if not serialized.strip():
            continue
        identity = (
            source.get("canvas_id") or source.get("id"),
            source.get("revision") or source.get("updated_at")
            or source.get("version"))
        entries.append((serialized, identity))
    if not entries:
        return ""
    if len(entries) >= 2:
        left, right = entries[0][1], entries[1][1]
        # Two different artifacts/revisions must be reconciled by identity;
        # silently choosing one could ground the wrong draft.
        if left[0] and right[0] and left[0] != right[0]:
            return ""
        if left[1] and right[1] and left[1] != right[1]:
            return ""
    return entries[0][0]


def figure_issues(reply: str, *, canvas_text: str = "",
                  tool_text: str = "", message: str = "") -> List[dict]:
    """Attribution-aware figure findings for a tool-backed reply.

    A figure is supported when it appears in the open canvas, the tool
    evidence, or the user's own message. It is ``unsupported`` when none
    of those carry it. It is ``misattributed`` when the reply's sentence
    names a source that does not carry the figure (a canvas-only figure
    attributed to the approved record, or a source-only figure attributed
    to the draft). The caller still owns the decision to regenerate or
    withhold; this function only reports.
    """
    if not reply:
        return []
    canvas = _money_canon(canvas_text or "")
    tool = _money_canon(tool_text or "")
    request = _money_canon(message or "")
    source_names = _tool_source_names(tool_text or "")
    issues: List[dict] = []
    seen = set()
    for match in _MONEY_RE.finditer(reply):
        raw = match.group(0)
        forms = _money_forms(raw)
        if not forms:
            continue
        if "$" not in raw and "," not in raw and not any(
                float(form) >= 1000 for form in forms):
            continue
        in_canvas = bool(forms & canvas)
        in_tool = bool(forms & tool)
        in_request = bool(forms & request)
        span = raw
        if not (in_canvas or in_tool or in_request):
            kind = "unsupported"
        else:
            boundaries = [
                m.start() for m in _SENTENCE_BOUNDARY_RE.finditer(reply)]
            starts = [0] + boundaries
            ends = boundaries + [len(reply)]
            span = next(
                (reply[start:end] for start, end in zip(starts, ends)
                 if start <= match.start() < end),
                raw)
            names_source = bool(_SOURCE_HINT_RE.search(span)) or any(
                name and name in span for name in source_names)
            names_draft = bool(_DRAFT_HINT_RE.search(span))
            # A sentence that names both sides is ambiguous; do not invent
            # a misattribution. A single-side sentence is checkable.
            if names_source and not names_draft and not in_tool:
                kind = "misattributed_to_source"
            elif (names_draft and not names_source
                  and not in_canvas and not in_request):
                kind = "misattributed_to_draft"
            else:
                continue
        key = (kind, raw, span[:120] if isinstance(span, str) else "")
        if key in seen:
            continue
        seen.add(key)
        issues.append({
            "figure": raw,
            "kind": kind,
            "sentence": (
                span[:300] if isinstance(span, str) else raw),
            "in_canvas": in_canvas,
            "in_tool": in_tool,
            "in_request": in_request,
        })
    return issues


def _with_grounding(block: Optional[str]) -> Optional[str]:
    """Attach the grounding contract to a tool-results block."""
    if not block:
        return block
    return f"{block}\n\n{_GROUNDING_RULE}"


# ---------------------------------------------------------------------------
# SOURCE-ASK FLOOR + NARRATION VALIDATION (pristine-J2 false-search
# finding, 2026-10-12). "Search my documents for anything about quarterly
# revenue" compiled to a bare converse op, zero searches ran, and the
# reply narrated Zoho CRM / Google Drive searches that never happened.
# Two deterministic pieces, both reusing the accepted interpretation
# (core.turn_decision — never a second interpreter here):
#
# 1. plan_tool_use's floor: a SEEK-SHAPED request whose interpretation
#    names consultable SOURCES must end in a tool that can serve one of
#    them, whether the proposal declined, failed, or routed to a service
#    that cannot read the named kind. Mirrors the explicit-web-research
#    floor: one bounded corrective LLM pass with the violated contract
#    named, then a deterministic rung.
# 2. unbacked_search_claims: a reply may present as searched only what
#    an attributable receipt covers. The orchestrator applies it against
#    this turn's executed block; a violation is replaced with the
#    receipt's own truthful narration.
# ---------------------------------------------------------------------------

#: Source KINDS each planner service can actually read, expressed with
#: the vocabularies that already exist (core.action_program SOURCE_KINDS
#: via normalize_source_kind; the planner's own service sets). Adding an
#: integration never edits this map: its service serves kinds through
#: the connected-service legs below or it does not serve them.
_DOCUMENTISH = {"document"}
_SHEETISH = {"spreadsheet"}
_COMMISH = {"email", "inbox", "thread", "chat", "message", "text"}

#: FRESHNESS the platform stores cannot satisfy (verifier check 1): a
#: "current inventory / live availability / latest price" ask needs the
#: system of record — an ingested copy is a snapshot, never current
#: state. Tight phrases only: bare "latest" in a documents ask ("my
#: latest documents") is a recency preference, not a freshness contract.
_FRESH_RECORD_ASK_RE = re.compile(
    r"\b(?:current|live|real[- ]time|up[- ]to[- ]date|right\s+now|"
    r"latest|newest)\b"
    r"[^.!?]{0,60}?\b(?:inventory|stocks?|availability|lead\s?times?|"
    r"balances?|on[- ]hand|crm|positions?|supplier\s+positions?|"
    r"prices?)\b"
    r"|\b(?:inventory|stocks?|availability|lead\s?times?|balances?|"
    r"on[- ]hand|crm|positions?|supplier\s+positions?|prices?)\b"
    r"[^.!?]{0,60}?"
    r"\b(?:current|live|real[- ]time|up[- ]to[- ]date|right\s+now|"
    r"latest|newest)\b",
    re.IGNORECASE,
)


def _designated_file_named(message: str) -> bool:
    """A DESIGNATED artifact the request names (a real file mention) —
    generic memory search cannot satisfy a named-file obligation."""
    try:
        from core.agent_file_context import detect_file_mentions

        return bool(detect_file_mentions(message or ""))
    except Exception:  # noqa: BLE001 — best-effort authority check
        return False


def _source_service_candidates(
    kinds: List[str], connected: List[str], message: str = "",
    *, source_evidence_required: bool = True,
) -> List[str]:
    """Registered services whose RESULT CONTRACT can serve the requested
    source kinds, most-specific first. Empty = nothing registered can
    serve the ask AT ITS EVIDENCE REQUIREMENTS — the floor stays out of
    the way and the obligation is left unresolved (the honest state),
    never satisfied by a similar source kind (verifier check 1):
    a named workbook excludes generic memory search, and a freshness
    ask (current/live inventory) excludes every ingested-copy store.

    ``source_evidence_required`` (L3 repair, 2026-10-18): whether the
    accepted requirement demands SOURCE EVIDENCE for uploaded-file kinds
    (document/spreadsheet). When True, the recollection lane is NOT a
    candidate for those kinds: memory.search's actual result contract
    returns assembled context excerpts (its registered conversation
    action returns message records), while the registered document-
    reading actions behind ``documents``/``datasets`` (documents.search /
    documents.grep / dataset rows citing file+sheet+cell) return source
    records that carry the file identity, path, and scope the obligation
    has to be settled against. Memory REMAINS a candidate for
    correspondence kinds (the ingested mailbox IS that store) and for
    asks whose accepted requirement carries no evidence obligation."""
    out: List[str] = []
    platform = _available_platform_services()
    kind_set = {str(k) for k in kinds or []}
    designated_file = _designated_file_named(message)
    fresh_record = bool(_FRESH_RECORD_ASK_RE.search(message or ""))
    if kind_set & _DOCUMENTISH:
        # The knowledge VFS is the dedicated ingested-documents lane;
        # the dataset catalog holds ingested files too — both are valid
        # strategies, documents first. MEMORY IS NOT: a designated-file
        # ask needs the artifact itself, not a recollection about it —
        # and a REQUIRED document-evidence obligation is the same
        # contract (the recollection lane returns no source records).
        if "documents" in platform:
            out.append("documents")
        if "datasets" in platform and _datasets_service_available():
            out.append("datasets")
        if ("memory" in platform and not designated_file
                and not source_evidence_required):
            out.append("memory")
    if kind_set & _SHEETISH:
        if "datasets" in platform and _datasets_service_available():
            out.append("datasets")
        if ("memory" in platform and not designated_file
                and not source_evidence_required):
            out.append("memory")
    if kind_set & _COMMISH:
        for svc in connected or []:
            if svc in _MAILBOX_SERVICES or svc in _COMMUNICATION_SERVICES:
                out.append(svc)
        if "memory" in platform and not designated_file:
            out.append("memory")
    # RECORD-KIND SUITABILITY (owner review of 02ec1c57e): a connection
    # is not a result contract. A record-ish kind is served only by a
    # connected service whose FAMILY matches the kind — CRM cannot read
    # tickets, an inventory obligation needs an inventory system — and
    # the generic `record` kind is served only by the business-record
    # item-search family (_ITEM_SEARCH_SERVICES). A kind with no
    # matching service leaves the obligation unresolved.
    _RECORD_KIND_SERVICE_MATCH = {
        "ticket": r"ticket|desk|jira|servicenow|freshdesk|helpdesk|issue",
        "task": r"task|todo|asana|linear|trello|jira|github|project",
        "calendar": r"calendar|outlook|schedule",
        "note": r"note|notion|memo|evernote",
        "memo": r"note|notion|memo|evernote",
        "letter": r"mail|letter|outlook|gmail|post",
        "comment": r"comment|slack|teams|discord|telegram|whatsapp|chat",
        "post": r"post|social|mailchimp|chat",
    }
    for kind in sorted(kind_set - (_DOCUMENTISH | _SHEETISH | _COMMISH)):
        if kind == "web":
            if "web_search" in platform:
                out.append("web_search")
            continue
        if kind == "record":
            # the generic business-record kind: the item-search family
            # (inventory/books/CRM/PM) holds the record systems.
            for svc in connected or []:
                if svc not in out and svc in _ITEM_SEARCH_SERVICES:
                    out.append(svc)
            continue
        if kind not in _RECORD_KIND_SERVICE_MATCH:
            continue  # unknown kind: no defensible service — unresolved
        pattern = re.compile(_RECORD_KIND_SERVICE_MATCH[kind],
                             re.IGNORECASE)
        for svc in connected or []:
            if svc in out:
                continue
            if pattern.search(svc):
                out.append(svc)
    if fresh_record:
        # CURRENT STATE ONLY: drop every ingested-copy store — memory
        # and the ingested catalogs are snapshots of the past; a
        # freshness obligation qualifies a service only if it reads the
        # system of record. Nothing connected = nothing qualifies.
        out = [s for s in out if s in set(connected or [])]
        # NAMED-SYSTEM freshness: an inventory/stock/position ask
        # qualifies only services whose own name names that system —
        # CRM in the item-search family still cannot read inventory.
        if re.search(r"inventory|stocks?|position", message or "",
                     re.IGNORECASE):
            named = [s for s in out
                     if re.search(r"inventory|stock", s, re.IGNORECASE)]
            out = named
    return list(dict.fromkeys(out))


_SOURCE_ASK_COMMAND_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:can|could|would)\s+you\s+)?"
    r"(?:search|look\s?(?:in|through|up)|check|find|list|get|show|read|"
    r"pull|fetch|scan|grep)\s+(?:my|the|our|your)?\s*"
    # A qualifier between the possessive and the source noun is common in
    # the accepted L3 ask ("search my UPLOADED documents for ..."); it is
    # still command scaffolding, not part of the subject query.
    r"(?:(?:uploaded|stored|saved|ingested|connected)\s+)?"
    r"(?:documents?|docs?|files?|folders?|drives?|workbooks?|"
    r"spreadsheets?|sheets?|pdfs?|knowledge\s?base|e-?mails?|mail|inbox|"
    r"threads?|messages?|chats?|texts?|records?|notes?|tickets?|"
    r"calendars?)\s*"
    r"(?:for|about|containing|that\s+(?:mention|include|reference)|with|"
    r"regarding)\s+(?:anything\s+)?(?:about\s+)?",
    re.IGNORECASE,
)
_SOURCE_ASK_TAIL_RE = re.compile(
    r"\s+and\s+(?:tell|show|list|report|summar\w*|let)\b.*$"
    r"|\s+(?:then\s+)?(?:tell|show|list|report|summar\w*)\b.*$"
    r"|[\s.]*\bso (?:that|we) .*$",
    re.IGNORECASE,
)


def _source_ask_query(message: str) -> str:
    """The subject terms of a source ask, deterministically: the command
    and the source noun are scaffolding — what remains is the query
    ("Search my documents for anything about quarterly revenue and tell
    me what you find." → "quarterly revenue"). Empty string when the
    scaffolding does not strip cleanly; callers fall back to the message
    itself (never guessed terms)."""
    text = str(message or "").strip()
    stripped = _SOURCE_ASK_COMMAND_RE.sub("", text, count=1)
    if stripped == text:
        return ""
    stripped = _SOURCE_ASK_TAIL_RE.sub("", stripped).strip(" \t.,?!;:")
    return stripped


#: Optional structured planning is best-effort. It gets its own bound so
#: required-read enforcement can still run when the planning call does not
#: return in time (the 2026-10-19 composed-attempt failure was a planning
#: TimeoutError followed by NO executor dispatch even though the accepted
#: decision had already compiled a fresh `source_read` for documents).
_OPTIONAL_PLANNING_TIMEOUT_SECONDS = float(
    os.getenv("ATOM_TOOL_PLAN_OPTIONAL_TIMEOUT_SECONDS", "20") or 20)


def _required_read_authority(
    evidence_requirement: Optional[Dict[str, Any]],
    message: str,
) -> Dict[str, Any]:
    """The accepted request's required-read authority, in one place.

    This is the same eligibility contract the source-ask floor consumes:
    accepted source kinds and obligation win over message-derived nouns;
    an obligation the message never spells out still fires; a requirement
    that carries no obligation does not conjure one. ``ambiguous`` is the
    existing continuation-identity policy — multiple plausible sources are
    never silently resolved by a deterministic first pick.
    """
    from core.turn_decision import (
        _looks_seek_shaped as _td_seek,
        _requested_sources as _td_sources,
    )
    from core.action_program import normalize_source_kind as _norm_kind

    req = evidence_requirement if isinstance(
        evidence_requirement, dict) else None
    msg_kinds = sorted({
        _norm_kind(s) for s in _td_sources(message or "")} - {""})
    if req is not None:
        req_kinds = sorted({
            _norm_kind(s)
            for s in (req.get("sources") or [])
            if str(s or "").strip()} - {""})
        required = req.get("required") is True
        ask_kinds = req_kinds or (msg_kinds if required else [])
        fires = bool(ask_kinds and (_td_seek(message or "") or required))
        identity = req.get("identity") if isinstance(
            req.get("identity"), dict) else {}
        ambiguous = str(identity.get("state") or "") == "ambiguous"
        return {
            "requirement": req,
            "kinds": ask_kinds,
            "required": required,
            "fires": fires,
            "ambiguous": ambiguous,
        }
    return {
        "requirement": None,
        "kinds": msg_kinds,
        # No accepted decision: the floor fires only on a seek-shaped
        # source consult by construction — an evidence obligation.
        "required": True,
        "fires": bool(msg_kinds and _td_seek(message or "")),
        "ambiguous": False,
    }


def eligible_read_capabilities(
    evidence_requirement: Optional[Dict[str, Any]],
    connected: Optional[List[str]],
    message: str = "",
) -> List[str]:
    """Registered lanes whose result contract can serve the accepted
    required read, most-specific first. Empty when there is no obligation,
    the source identity is ambiguous, or nothing registered can serve it.
    """
    authority = _required_read_authority(evidence_requirement, message)
    if not authority["fires"] or authority["ambiguous"]:
        return []
    return _source_service_candidates(
        authority["kinds"], connected or [], message or "",
        source_evidence_required=authority["required"])


def _unique_required_read_service(
    candidates: List[str],
    kinds: List[str],
) -> Optional[str]:
    """Select a lane only when the accepted contract identifies one.

    Deliberately not ``candidates[0]``: a document requirement takes the
    dedicated documents lane (datasets is the fallback catalog), a sheet
    requirement takes datasets, and correspondence prefers the single
    connected mailbox lane over recollection. Multiple equally plausible
    lanes (two mailboxes, two record systems, a multi-kind request) return
    None and stay unresolved for the existing clarification policy.
    """
    cands = [str(c) for c in (candidates or []) if str(c or "").strip()]
    if not cands:
        return None
    kind_set = {str(k) for k in (kinds or []) if str(k or "").strip()}
    if kind_set == {"document"}:
        if "documents" in cands:
            return "documents"
        if "datasets" in cands:
            return "datasets"
    if kind_set == {"spreadsheet"} and "datasets" in cands:
        return "datasets"
    if kind_set and kind_set <= _COMMISH:
        mail = [
            c for c in cands
            if c in _MAILBOX_SERVICES or c in _COMMUNICATION_SERVICES
        ]
        if len(mail) == 1:
            return mail[0]
        if len(mail) > 1:
            return None
        if "memory" in cands:
            return "memory"
    if kind_set == {"web"} and "web_search" in cands:
        return "web_search"
    # A single source-reading lane is unique even when recollection is also
    # available; recollection must not outrank a direct read.
    non_memory = [c for c in cands if c != "memory"]
    if len(non_memory) == 1:
        return non_memory[0]
    if len(cands) == 1:
        return cands[0]
    return None


def _required_read_query(
    evidence_requirement: Optional[Dict[str, Any]],
    message: str,
) -> str:
    """A subject-grounded retrieval query for the deterministic rung.

    Prefer the source-ask command's own subject terms; fall back to the
    accepted requirement's subjects/fields (a follow-up need not repeat
    the source noun), then the message itself. A resolved file identity is
    prepended so a named document still scopes the search. Never invents
    terms.
    """
    req = evidence_requirement if isinstance(
        evidence_requirement, dict) else {}
    query = _source_ask_query(message or "")
    if not query.strip():
        subjects = [
            str(s) for s in (req.get("subjects") or []) if str(s).strip()]
        fields = [
            str(f) for f in (req.get("fields") or []) if str(f).strip()]
        # A typed field is useful only when it is actually part of this
        # request or there is a subject to anchor it. The live-world
        # extraction produced fields=["version"] for a request that never
        # mentioned version; appending it made the deterministic read
        # query ("release_smoke_record.txt version") fail relevance. With
        # no subject, fall back to the user's own words instead of an
        # unsupported field.
        msg_l = str(message or "").casefold().replace("_", " ")
        supported = [
            field for field in fields
            if field.casefold().replace("_", " ") in msg_l]
        if subjects:
            query = " ".join(subjects[:4] + supported[:3])
        elif supported:
            query = " ".join(supported[:3])
    if not query.strip():
        query = str(message or "")[:200]
    identity = req.get("identity") if isinstance(
        req.get("identity"), dict) else {}
    if str(identity.get("state") or "") == "resolved":
        name = str(identity.get("file_name") or "").strip()
        if name and name.casefold() not in query.casefold():
            query = f"{name} {query}".strip()
    return query.strip()[:200]


def _executed_tool_names(tool_block: Optional[str]) -> List[str]:
    """The tools this turn's evidence block actually executed, parsed
    from the uniform ``LIVE TOOL RESULTS (<label>`` headers every lane
    stamps. Attribution comes from the block's existence in the reply
    path — an empty/absent block means nothing executed."""
    if not tool_block:
        return []
    out = re.findall(r"LIVE TOOL RESULTS \(([A-Za-z0-9_.→-]+)", tool_block)
    return list(dict.fromkeys(out))


_SEARCH_CLAIM_RE = re.compile(
    r"\b(?:i'?ve|we'?ve|i|we|just)\s+(?:already\s+)?"
    r"(?:searched|checked|scanned|looked(?:\s+(?:into|through|at))?|"
    r"queried|pulled|fetched|reviewed|went\s+through|dug\s+through|"
    r"found|retrieved)\b[^.!?]{0,160}[.!?]?",
    re.IGNORECASE,
)


def unbacked_search_claims(
    reply: str, executed_tools: List[str]
) -> List[str]:
    """Search/lookup CLAIMS in the reply that no attributable execution
    covers. Deterministic, one regex pass, no judge (the same contract
    as ``_unsupported_figures``).

    Two violation shapes:
    - the reply narrates searching while NOTHING executed this turn
      (the pristine-J2 shape: tool_outcomes=[], reply claims Zoho CRM /
      Google Drive searches);
    - the reply names an integration-shaped source its executed tools
      cannot have read ("I searched your Google Drive" while only
      documents.grep ran — the executed store never held that source).
    Coverage rule: a claim is covered when the executed label names the
    claimed source's store (documents/datasets/memory/web cover the
    platform stores; anything else must appear verbatim in an executed
    label). """
    if not reply:
        return []
    executed = {str(t or "").lower() for t in (executed_tools or [])}
    store_cover = set(executed)
    for label in executed:
        # documents.* / datasets.* cover their whole family; a lane and
        # its named-file variant are the same store.
        root = label.split(".", 1)[0]
        store_cover.add(root)
    covered_words = set()
    for label in store_cover:
        covered_words.update(re.findall(r"[a-z_]+", label))
    claims: List[str] = []
    for m in _SEARCH_CLAIM_RE.finditer(reply):
        claim = m.group(0).strip()
        if not executed:
            claims.append(claim)
            continue
        # Integration-shaped named sources the execution never touched.
        named = re.findall(
            r"\b(zoho\s?\w*|google\s+drive|google\s+docs?|gdrive|"
            r"\bdrive\b|sharepoint|onedrive|dropbox|notion|salesforce|"
            r"hubspot|slack|gmail|outlook|calendar|crm\b)\b",
            claim, re.IGNORECASE)
        if named and not any(
                n.lower().replace(" ", "").replace("-", "") in
                {c.replace(" ", "").replace("-", "") for c in covered_words}
                for n in named):
            claims.append(claim)
    seen = set()
    out = []
    for c in claims:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def truthful_search_narration(
    tool_block: Optional[str], message: str = "",
    docs_receipt: Optional[dict] = None,
) -> str:
    """The deterministic honest narration for a search ask whose reply
    claimed work the receipts do not support. Rendered FROM the turn's
    executed evidence only — never from the failed reply. Absence is
    always SCOPED to what the receipt actually searched; a degraded or
    truncated read can never be narrated as a complete absence
    (verifier check 2)."""
    executed = _executed_tool_names(tool_block)
    if not executed:
        # Receipt-derived one-sentence no-search fallback. It states the
        # scoped truth without universal-absence phrasing, so it survives
        # the absence guard with either a blank or a synthetic tool block.
        return (
            "Nothing was searched this turn because no connected system "
            "was queried.")
    docs = docs_receipt if isinstance(docs_receipt, dict) else None
    if docs and (docs.get("degraded") or docs.get("truncated")):
        return (
            "I searched this turn, but the read came back PARTIAL "
            "(degraded or truncated) — what it returned is below, and "
            "nothing absent from it should be treated as absent from "
            "the source. Re-running the read can extend it.\n"
            + "\n".join((tool_block or "").strip().splitlines()[:10])[:1200])
    head = (tool_block or "").strip().splitlines()
    head_line = next(
        (ln for ln in head if ln.startswith("LIVE TOOL RESULTS")),
        "LIVE TOOL RESULTS")
    return (
        "Here is what the search this turn actually executed and "
        "returned — I can only report this, not a narration of it:\n"
        + "\n".join(head[:14])[:1600])


_RESULT_COUNT_RE = re.compile(
    r"\b(\d[\d,]*)\s+(?:records?|results?|matches|rows|files|documents|"
    r"emails?|messages|items|entries)\b", re.IGNORECASE)


def unbacked_result_counts(
    reply: str, settled_match_count: Optional[int]
) -> List[str]:
    """Result-count claims CONTRADICTED by the structured receipt
    (verifier check 2: the authority for what a search returned is the
    execution receipt, never rendered block prose). ``None`` means no
    structured count exists — the function stays out of the way (the
    search-claims detector covers the no-execution shapes); a settled
    zero flags every positive count the reply asserts."""
    if not reply or settled_match_count is None:
        return []
    if int(settled_match_count) > 0:
        return []
    out = []
    for m in _RESULT_COUNT_RE.finditer(reply):
        try:
            claimed = int(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if claimed > 0:
            out.append(m.group(0))
    return list(dict.fromkeys(out))
# Available unconditionally — memory searches the workspace's OWN ingested
# data (no external key, no OAuth). Coupling it to the Tavily key gate made
# it vanish wherever web search wasn't configured.
# `datasets` is also gated only by runtime state (feature enabled + catalog
# non-empty), checked in _available_platform_services below.
_ALWAYS_AVAILABLE_SERVICES = ("memory",)


def _requested_keyless_public_page(message: Optional[str]) -> Optional[str]:
    """Exact admin-approved page URL requested in this message, keyless only."""
    if os.getenv("TAVILY_API_KEY") or not message:
        return None
    from core.approved_public_pages import requested_approved_public_page_url

    return requested_approved_public_page_url(message)


def _datasets_service_available() -> bool:
    """Cheap 60s-cached gate: datasets show up in the planner catalog only
    when the feature is on AND at least one dataset exists."""
    global _datasets_avail_cache  # noqa: PLW0603
    import time

    now = time.monotonic()
    cached = _datasets_avail_cache
    if cached and now - cached[0] < 60:
        return cached[1]
    available = False
    try:
        from core.sheet_dataset_service import (
            catalog_has_entries_sync,
            sheet_datasets_enabled,
        )

        available = bool(sheet_datasets_enabled() and catalog_has_entries_sync())
    except Exception:  # noqa: BLE001 — planner must never fail on this
        available = False
    _datasets_avail_cache = (now, available)
    return available


_datasets_avail_cache: Optional[tuple] = None


def _available_platform_services(message: Optional[str] = None) -> List[str]:
    """Platform web tools usable right now. Tavily key check is env-only
    here (cheap, every chat turn); tenant BYOK keys are resolved at
    execution time inside mcp_service.

    Zero-arg callers keep the original catalog. When a message is supplied
    without a Tavily key, web_fetch is offered ONLY if that message contains
    an exact admin-approved public page URL; web_search stays off."""
    # memory is always available — it searches the workspace's OWN ingested
    # data (no external key). Only key-gated web tools depend on Tavily.
    services = [
        s for s in _PLATFORM_SERVICES
        if s not in _ALWAYS_AVAILABLE_SERVICES and os.getenv("TAVILY_API_KEY")
    ]
    if (message is not None and _requested_keyless_public_page(message)
            and "web_fetch" not in services):
        services.append("web_fetch")
    services.extend(_ALWAYS_AVAILABLE_SERVICES)
    if "datasets" not in services and _datasets_service_available():
        services.append("datasets")
    # Knowledge VFS (documents.cat/grep over complete stored threads): the
    # planner can only offer what the catalog lists — without this entry the
    # grounding rule's 'open it with documents.cat' advice was a dead end
    # (no service, no lane). Cheap env-flag check only.
    if "documents" not in services:
        try:
            from core.knowledge_vfs_config import knowledge_vfs_enabled

            if knowledge_vfs_enabled():
                services.append("documents")
        except Exception:  # noqa: BLE001 — catalog entry is best-effort
            pass
    return services


_PLANNER_SYSTEM = """You are the tool planner for an AI automation platform.
Given the recent conversation and the user's latest message, decide whether
answering needs FRESH data from one of the available tools
(listed below with what they contain), or whether the conversation itself is
enough.

Rules:
- Retry phrases ("try again", "any luck?", "still nothing", "didn't work")
  mean RE-RUN the most recent data request in the conversation — EVEN IF
  that earlier attempt failed or the assistant earlier said it couldn't.
  A failed attempt plus "try again" is precisely a request to attempt it
  again now. Plan use_tool=true with the same service and query terms.
- query must be the minimal search terms (names, companies, subjects,
  keywords) — not the whole user message. For web_fetch the query is the
  website address itself.
- NAMED ENTITIES OVER GENERIC NOUNS: resolve "the lead", "the company",
  "them", "this contact" from the conversation and put the ACTUAL names in
  the query. A query like "determine if lead is end user or dealer" searches
  for the metal lead; the useful query names the subject — e.g. "Blumetric
  Jacob Schulz company". If the transcript names a company or person, the
  query MUST contain that name.
- Return exactly ONE plan. If a search and a URL check would both help,
  plan ONLY web_fetch when the address is known, otherwise web_search.
- READ vs FIND: web_fetch is only for READING a page whose full address is
  already known or stated in the conversation. When the user asks you to
  FIND the page/URL/link ON a site ("find the product page on
  acme-equipment.example for this model"), the target address is the
  UNKNOWN being asked for — plan web_search with the site name AND the
  subject terms (e.g. "acme-equipment.example WG-350DSAV"). Search results
  carry the real URLs; fetching
  the site's homepage cannot enumerate a site, and inventing a URL from a
  pattern (adding "/products/…" to the model number) is fabrication.
- Read-only EXCEPT the `ingest` intent: search/list intents for
  lookups; `read` intent ONLY for the
  file-storage services, when the user wants a specific row, value, price,
  figure or section OUT OF a named document ("open the catalog and find the
  ABC-1234 row" → read; "what files do I have about X" → search — search
  returns only file names/metadata and can never answer what a file SAYS),
  and for the outlook mailbox, when a search's snippets cut off a quoted or
  forwarded thread ("open that email, get the full thread below the
  signature" → outlook read — its search already carries full bodies for
  the top hits; read extends that to the rest and to longer bodies).
  When earlier evidence lists `message_id:` values for messages NOT yet read
  in full, plan outlook read with those ids in the query — that reads exactly
  those messages (complete, with a much larger per-body budget) instead of
  re-running the search and hoping the same hits rank top again.
  For the `documents` service, OPENING a cited thread/message is intent
  `cat` with the cited VFS path as the whole query
  ('knowledge/conversations/<id>/content.lines' — the 'full:' path from an
  evidence line or a grep hit); `grep` is for FINDING messages by exact
  string, not for opening one already cited.
  A message that only says WHERE the file lives ("it's an excel file in
  WorkDrive") after a content request is still a READ — the earlier turns
  own the what-for ("check X for the price"), this message adds the where;
  planning search again just re-lists the file name the user already named.
- NEVER plan sends, deletes, or edits. The ONE exception is the `ingest`
  intent, valid for ANY connected integration: it pulls content that is NOT
  already in memory from the integration INTO the workspace's own memory and
  is idempotent (a repeat ask is a no-op). Use it before ever telling the user
  that content is inaccessible. What it pulls depends on the service: mailbox
  (outlook/gmail) → the message body AND attachments (images OCR'd); file
  storage → the file's contents; record apps (CRM, Books, Inventory, support,
  tickets, project trackers, …) → the matching record's fields rendered to
  searchable text. Query = the identifying terms (sender/subject, file name,
  model code, person/company) or the exact provider id when one is known.
  Never plan `ingest` for web_search/web_fetch/memory/datasets — they have no
  upstream to pull from.
- ALSO classify the turn for routing: suggested_intent is ONE of
  search_request | message_send | task_management | workflow_creation |
  scheduling | data_analysis | automation_trigger | integration_setup |
  status_check | help_request | multi_step_process | business_health | crm
  | agent_request — what the user wants DONE with the answer. Classify by
  the turn's GOAL verb: search/find/read/summarize/check is search_request
  EVEN WHEN the data lives in email ("search my email for X and summarize"
  = search_request — reading mail, not sending it); message_send is ONLY
  when the goal is to SEND/forward/reply/draft to a recipient. Give honest
  routing_confidence 0.0–1.0 (a bare number, e.g. 0.9); below 0.6 the
  consumer falls back to a deeper classifier, so don't pad it.
- CONTINUATION on a delivered file result: when this turn continues (not
  replaces) earlier file work, set retrieval_operation (none = show saved
  evidence again; rerun = search the saved copy again; refresh = check the
  live source; read = initial lookup) and presentation_preference (default
  | compact | table) plus field_preference (a column word like
  "factory price" when the turn selects one). A turn asking to search
  again AND present cleanly carries rerun + compact together. New,
  unrelated, halted, or questioned work leaves all three null.
- VALUE LOOKUPS WITHOUT A NAMED SOURCE ("what's the price of WG-350DSAV?",
  "find invoice 123", "look up policy 7.2"): plan service "datasets",
  intent "search", query = the exact code/value ALONE. The dataset catalog
  searches every ingested spreadsheet and returns the file, sheet and
  exact rows — the user should never have to say where a value lives.
  Stock/quantity questions still go to the inventory app; when the user
  DOES name a document, keep using the file-storage read.
- EVERY-OCCURRENCE / WHERE-IS-IT asks ("where does 5350 appear?", "which
  cells contain WG-350DSAV?", "find all occurrences of 0.87", "does 7519
  occur anywhere in the workbooks?"): plan service "datasets", intent
  "find_all", query = the value ALONE, or "VALUE in FILE.xlsx" when the
  user scoped it to one workbook. This is Excel's Find All across the
  catalog: every matching cell with its address, exact counts, and a
  complete zero-match scan that PROVES the value is in no cell — plan it
  INSTEAD of search whenever the ask is about occurrences/locations
  rather than the row's other columns.
- PROVENANCE BEATS WORDING. When a PROVENANCE block is present it was
  resolved from the workspace's own ingested stores BEFORE this call: if it
  says the ingested mail contains the token, the text is a message the
  workspace already received — plan "memory" (or "outlook" for the live
  mailbox) for it even when the wording sounds like inventory/stock/CRM. A
  token listed as present in the DATASET CATALOG belongs to a spreadsheet.
  Only when the block names neither may you route on wording alone.
- PASTED / QUOTED TEXT ROUTES BY PROVENANCE. When the message quotes a
  line the user read somewhere (a price, an offer, a discount, a term —
  often prefixed with "search for this one:", "find this:", "this one:"),
  the artifact is a STORED RECORD somewhere; find WHERE it lives before
  choosing a service. The PROVENANCE block above (when present) is the
  authority: quoted wording found in the ingested mail → memory; found in
  the dataset catalog → datasets; found in a document → documents. When
  no provenance line exists, quoted correspondence-like text (offers,
  vendor terms, signoffs) defaults to memory — but a quote that names a
  file or sheet ("row 235 of the pricing workbook") routes to that
  artifact's service. Do NOT route quoted text to a live record app
  (inventory/CRM) or the web just because it contains words like "stock":
  a vendor's quoted "in stock" describes THEIR offer, not your warehouse.
  Genuine OWN-record questions — quantities on hand of YOUR items, your
  invoices, your deals — go to the record apps even when they repeat a
  price or the word "stock" that also appeared in correspondence.
- INTERNAL RECORDS vs CORRESPONDENCE — WHOSE data: the record apps
  (inventory, books/invoices, CRM) hold YOUR OWN company's state —
  quantities on hand of YOUR items, YOUR invoices, YOUR deals. Mailboxes
  and memory hold messages OTHERS sent you (customers, dealers,
  suppliers): their quotes, offers, availability claims. A price,
  discount, "in stock" or lead time inside a message is the SENDER's
  claim about THEIR offer — plan the message lookup (memory/outlook).
  Plan a record app only for YOUR OWN state.
- The query MUST carry every identifying code — model, SKU, part, order or
  invoice number — EXACTLY as written anywhere in the conversation or open
  canvas, even when the user's latest message doesn't repeat it ("check the
  catalog file again and find the row" still means the code mentioned three
  turns ago).
- If the conversation or memory already clearly answers it, use_tool=false.
- Questions about a company/person/website the conversation cannot answer
  from its own content need web_search (topic facts) or web_fetch (read a
  specific site). Only conclude "no lookup needed" when the answer is
  genuinely already present.
- If the needed integration is NOT in the available list, use_tool=false and
  say which integration is missing in `reason`.
- ACCEPTED COLLABORATION REQUIREMENT: when a block with that title is
  present, the turn decision has already accepted real specialist work.
  Set collaboration_required=true, copy specialist_roles exactly, and set
  suggested_intent=agent_request. Never re-read perspective, quoted,
  negated, or hypothetical wording as delegation.
- DATE EXTRACTION: when the user's latest message states WHEN something was
  sent, received or happened ("sent 9/11 friday", "the august 26 quote",
  "yesterday's email"), set mentioned_date to that date as YYYY-MM-DD,
  resolved against TODAY (weekdays = the most recent past one). Omit the
  field when no date is stated or resolvable. Never invent one."""

# The planner does NOT pin a model — routing is BPC's job. Planning prompts are
# tiny, so the call is SHAPED cheaply (``disable_reasoning=True``,
# temperature 0) instead of naming a model.
#
# The pin was removed because a ``provider_model`` pin collapses the handler's
# candidate list to one tuple, which deletes every provider fallback: the same
# single point of failure that took the canvas editor down on a transient 429
# (2026-09-10). Its original justification — unpinned routing preferring an
# unreachable local Ollama client — is handled by BPC itself, which excludes
# connection-dead providers (`_filter_by_health` +
# provider circuit breaker). Do not reintroduce a PLANNER_MODEL constant.


# Explicit web-research phrasings. DETECTOR ONLY — it never chooses the
# service or the query (that stays with the LLM, per the repo standard of
# LLM routing over intent regexes); it only decides whether a DECLINED plan
# earns one corrective pass plus a deterministic floor. Live 2026-09-08:
# "web research lead's bandsaw … compare it to our bandsaw" got use_tool=false
# from the planner and the reply claimed the agent had no research ability.
_NEGATED_WEB_RESEARCH_RE = re.compile(
    r"\b(?:no|not|don['’]?t|do\s*not|doesn['’]?t|didn['’]?t|"
    r"shouldn['’]?t|won['’]?t|can['’]?t|cannot|never|without|"
    r"skip(?:ping)?|avoid|stop|except|instead\s+of)\b[^.!?;]{0,30}$",
    re.IGNORECASE,
)
_EXPLICIT_WEB_RESEARCH_RE = re.compile(
    r"\bweb\s+research(?:ing|ed)?\b"
    r"|\bsearch(?:ing)?\s+the\s+(?:web|internet)\b"
    r"|\bgoogle\b\s+(?:it|this|that|them|him|her|the|for)\b"
    r"|\b(?:research|look|find|check|search)\b[^!?;\n]{0,40}?\bonline\b"
    r"|\b(?:research|look)\b[^!?;\n]{0,40}?\bover\s+the\s+web\b"
    r"|\bonline\s+research\b",
    re.IGNORECASE,
)
# Direct imperatives naming the public web (or "research the web for ..."),
# anchored to the start of a sentence so discussion of the technique
# ("explain how to research the public web", "... a public website") does
# not trigger the floor. "public website" never matches `public\s+web\b`.
_DIRECT_WEB_RESEARCH_COMMAND_RE = re.compile(
    r"(?:^|[.!?]\s+|\n)\s*"
    r"(?:(?:please|kindly)\s+)?"
    r"(?:(?:can|could|would)\s+you\s+(?:please\s+)?)?"
    r"((?:research|search)\s+the\s+public\s+web\b"
    r"|research\s+the\s+web\s+for\b)",
    re.IGNORECASE,
)
_WEB_RESEARCH_DISCUSSION_RE = re.compile(
    r"\bhow\s+to\b[^.!?;]{0,30}$"
    r"|\b(?:explain(?:ing)?|describ(?:e|ing)|discuss(?:ing)?|"
    r"learn(?:ing)?|understand(?:ing)?|write|writing|talk(?:ing)?)"
    r"\s+(?:about\s+)?$"
    r"|\bwhat\s+(?:is|are)\s+(?:(?:public|online|the)\s+)?$",
    re.IGNORECASE,
)
_WEB_RESEARCH_CLAUSE_BOUNDARY_RE = re.compile(
    r"[,;.!?\n]|\b(?:and\s+)?then\b", re.IGNORECASE)


def _web_research_discussion_prefix(text: str, start: int) -> str:
    """Only the current clause can mark this mention as discussion.

    Comma-enclosed asides are parentheticals, not clause breaks: in
    "Explain how to, for example, search the web for sources" the "how to"
    still governs the mention after ", for example,". Drop those asides
    before locating the real clause boundary so discussion stays discussion.
    """
    before = text[max(0, start - 40):start]
    before = re.sub(r",\s*[^,;!?\n]{1,40}?,\s*", " ", before)
    cuts = [
        m.end() for m in _WEB_RESEARCH_CLAUSE_BOUNDARY_RE.finditer(before)]
    return before[cuts[-1]:] if cuts else before


def _explicit_web_research_requested(message: str) -> bool:
    """True when the user's message itself instructs web research, and the
    mention is not negated ("don't web research" / "no web research" must
    NOT trigger the floor). Curly apostrophes are normalized so negations
    like "don’t search the web" are preserved."""
    if not message:
        return False
    text = str(message).replace("\u2019", "'").replace(
        "\u2018", "'").replace("\u02bc", "'")
    for pattern, group in (
            (_EXPLICIT_WEB_RESEARCH_RE, 0),
            (_DIRECT_WEB_RESEARCH_COMMAND_RE, 1)):
        for m in pattern.finditer(text):
            start = m.start(group)
            before = text[max(0, start - 40):start]
            if _NEGATED_WEB_RESEARCH_RE.search(before):
                continue
            if _WEB_RESEARCH_DISCUSSION_RE.search(
                    _web_research_discussion_prefix(text, start)):
                continue
            return True
    return False


async def _escalate_declined_web_research(
    llm_service: Any,
    declined: Optional[ToolPlan],
    connected: List[str],
    catalog: str,
    history: List[Dict[str, Any]],
    message: str,
) -> Optional[ToolPlan]:
    """Force the web question back onto web tools. Covers every non-web
    outcome of the first pass on a message that EXPLICITLY asks for web
    research: a declined plan, a failed plan, or a valid plan that routed
    elsewhere (memory/CRM — live 2026-09-08: pass 1 returned a legitimate
    memory.search plan and the reply STILL claimed no web-search tool
    exists). Hybrid per repo standards: the regex detector only flags the
    instruction; one corrective structured pass still owns HOW to search
    the web (web_search vs web_fetch); only when that pass fails to name a
    WEB tool does a deterministic web_search rung fire, with the query
    built by build_search_query from the conversation — not from
    pattern-matched nouns. The user's words name the source, and they said
    the web."""
    allowed = set(connected) | set(_available_platform_services())
    if "web_search" not in allowed:
        # Honestly unavailable in this workspace — keep the decline.
        return declined
    if declined is None:
        # NO decision at all (provider outage / unparseable output). A
        # corrective LLM call into the same degraded provider just
        # multiplies latency — the deterministic rung answers immediately
        # (live 2026-09-08: 429 storms made each planner attempt cost
        # 25s+; the repair pass doubled that before failing too).
        from core.intelligent_search import build_search_query

        query = build_search_query(message, history_turns=history) or message[:120]
        logger.info(
            f"tool planner: explicit-web-research floor (no plan from "
            f"provider) -> web_search {query!r}")
        return ToolPlan(
            use_tool=True, service="web_search", intent="search", query=query,
            reason="explicit web research instruction",
        )
    defect = (
        "the user EXPLICITLY asked for web research in their latest message, "
        "but the plan declined to use any tool "
        f"({(declined.reason if declined else '') or 'no reason given'}). "
        "The corrected plan MUST use web_search (or web_fetch when the "
        "message names a specific page to read)"
    )
    repaired = await _repair_plan_via_llm(
        llm_service, defect, connected, catalog, history, message)
    if (repaired and repaired.use_tool
            and repaired.service in ("web_search", "web_fetch")):
        logger.info(
            f"tool planner: explicit-web-research repair -> "
            f"{repaired.service}.{repaired.intent}")
        return repaired
    from core.intelligent_search import build_search_query

    query = build_search_query(message, history_turns=history) or message[:120]
    logger.info(
        f"tool planner: explicit-web-research floor -> web_search {query!r}")
    return ToolPlan(
        use_tool=True, service="web_search", intent="search", query=query,
        reason="explicit web research instruction",
    )


class ToolPlan(BaseModel):
    use_tool: bool = False
    service: Optional[str] = None
    intent: Optional[str] = "search"
    query: Optional[str] = None
    reason: str = ""
    # Routing consolidation (2026-09-09): the same structured call also
    # classifies the turn for feature routing, so the separate NLU LLM
    # parse (ai/nlp_engine.parse_command — one completion per message) can
    # be skipped when these are present and confident. Optional by
    # contract: consumers fall back to the NLU parse when absent,
    # low-confidence, or unrecognized.
    suggested_intent: Optional[str] = None
    routing_confidence: Optional[float] = None
    # ACCEPTED COLLABORATION REQUIREMENT (2026-11-17). Additive, optional:
    # the turn decision's structured interpretation already established
    # that the user asked named specialist roles/agents to work on the
    # request. The planner carries that requirement; it does not
    # re-interpret the message or invent roles. ``collaboration_required``
    # routes the turn to the existing governed agent/fleet lane.
    collaboration_required: bool = False
    specialist_roles: List[str] = Field(default_factory=list)
    # Date PIGGYBACK (2026-09-15): the planner reads the same message the
    # date parser does — let it resolve messy relative expressions the
    # regex cannot ('end of last month', 'two Tuesdays ago') at zero extra
    # call cost. Optional by contract: absent/unparseable -> the regex
    # parser and then plain recency, exactly as before this field existed.
    mentioned_date: Optional[str] = None
    # REQUEST-RELEVANCE STAMP (R4 2026-09-17): the plan-level verdict of
    # record, computed ONCE here at acceptance — including the provenance-
    # quote exemption the raw lexical check cannot see — so the downstream
    # gates (canvas editor, orchestrator fresh-plan acceptance) CONSUME it
    # instead of re-running relevance_verdict and re-declining a lookup the
    # planner already validated. None on paths that never ran the check;
    # consumers then fall back to the raw verdict.
    relevance_verdict: Optional[str] = None
    relevance_basis: Optional[str] = None
    # CONTINUATION DECISION (work order Step 2): when this turn continues a
    # delivered file result, resolve retrieval operation (none/read/rerun/
    # refresh) and presentation preference (default/compact/table plus an
    # optional field word) here so consumers share one routing verdict
    # instead of re-inferring per site. Optional by contract: absent or
    # low-confidence -> the NLU continuation decision, exactly like
    # suggested_intent/routing_confidence above.
    retrieval_operation: Optional[str] = None
    presentation_preference: Optional[str] = None
    field_preference: Optional[str] = None
    # STRUCTURED RESULT METADATA (2026-09-22): unread-mail handles and
    # per-ID read outcomes the executor reports back. A PrivateAttr, NOT a
    # field — the planning LLM can never set it (it is not in the structured
    # schema), and the orchestrator reads it after execute_tool_plan to
    # persist conversation mail handles. Deliberately structured: handles are
    # NEVER re-parsed out of the rendered block, whose text embeds email
    # bodies (a body containing "message_id:" prose would poison parsing).
    _result_meta: Dict[str, Any] = PrivateAttr(default_factory=dict)

    @field_validator("reason", mode="before")
    @classmethod
    def _normalize_null_reason(cls, v: Any) -> Any:
        # Small models emit ``"reason": null`` when they have nothing to add
        # (live Ollama response: valid plan, ``reason=null``). The field is a
        # str with an existing "" default, so null means "absent" — but a bare
        # str validator rejects it and Instructor retries the identical plan
        # with a larger prompt until the planner's 120s budget is gone. Map
        # ONLY None to the default; leave every other value untouched so the
        # field stays ``str`` and malformed non-string data is still rejected.
        if v is None:
            return ""
        return v

    @field_validator("mentioned_date", mode="before")
    @classmethod
    def _normalize_mentioned_date(cls, v: Any) -> Optional[str]:
        # Lenient ISO coercion: models emit '2026-09-11', '9/11/2026' or
        # bare '9/11' (resolved to the current year, last year if that
        # lands in the future). Prose ('september 11') drops silently —
        # the prompt asks for YYYY-MM-DD.
        if v is None:
            return None
        import datetime as _dt

        s = str(v).strip()
        if not s:
            return None
        s = s.replace("/", "-")
        try:
            return _dt.date.fromisoformat(s[:10]).isoformat()
        except ValueError:
            pass
        parts = s.split("-")
        try:
            if len(parts) == 3:
                if len(parts[0]) == 4:  # YYYY-MM-DD
                    day = _dt.date(int(parts[0]), int(parts[1]), int(parts[2]))
                else:  # MM-DD-YYYY ('9/11/2026')
                    day = _dt.date(
                        int(parts[2]), int(parts[0]), int(parts[1]))
            elif len(parts) == 2:
                today = _dt.date.today()
                day = _dt.date(today.year, int(parts[0]), int(parts[1]))
                if day > today:
                    day = day.replace(year=day.year - 1)
            else:
                return None
        except ValueError:
            return None
        return day.isoformat()

    @field_validator("routing_confidence", mode="before")
    @classmethod
    def _coerce_numeric_string(cls, v: Any) -> Any:
        # Small models emit quoted numbers through tool-call arguments
        # ("routing_confidence": "0.9"). Pydantic's strict float rejects
        # strings, and one rejection sends instructor into a regeneration
        # loop that outlives the planner's whole time budget (live
        # 2026-09-09: 4+ identical generations, plan lost, 25s timeout).
        if isinstance(v, str):
            try:
                return float(v.strip())
            except ValueError:
                return None
        return v


def get_connected_services(user_id: Optional[str]) -> List[str]:
    """Providers the user has ACTIVE tokens for, mapped to service names.
    Cached briefly — this is consulted every chat turn."""
    global _connected_cache  # noqa: PLW0603
    import time

    now = time.monotonic()
    cached = _connected_cache.get(user_id)
    if cached and now - cached[0] < 60:
        return cached[1]
    services: List[str] = []
    try:
        from core.database import get_db_session
        from core.models import IntegrationToken

        with get_db_session() as db:
            rows = (
                db.query(IntegrationToken.provider)
                .filter(
                    IntegrationToken.user_id == user_id,
                    IntegrationToken.status == "active",
                )
                .all()
            )
        seen = set()
        for (provider,) in rows:
            svc = _PROVIDER_ALIASES.get(str(provider).lower(), str(provider).lower())
            if svc not in seen:
                seen.add(svc)
                services.append(svc)
    except Exception as e:
        logger.warning(f"connected-service lookup failed for {user_id}: {e}")
    _connected_cache[user_id] = (now, services)
    return services


_connected_cache: Dict[str, Any] = {}


_NO_TOOLS_QUOTED_SPAN = re.compile(
    r'''"[^"\n]*"|“[^”\n]*”|`[^`\n]*`|(?<![\w'])'[^'\n]{1,120}'(?![\w'])'''
)
_NO_TOOLS_LOOKUP = (
    r"(?:(?:web\s+)?(?:search|browse|query)"
    r"(?:\s+(?:the\s+)?(?:web|internet|online))?"
    r"|look\s+(?:(?:it|them|things?|that|this|anything|something)\s+)?up"
    r"|(?:the\s+)?(?:web|internet)|external\s+actions?)"
)
_NO_TOOLS_DIRECTIVE = re.compile(
    r"""(?ix)\s*(?:
        (?:please\s+)?(?:do\s+not|don['’]?t)\s+(?:
            use\s+(?:any\s+)?tools?(?:\s+or\s+""" + _NO_TOOLS_LOOKUP + r""")*
            |""" + _NO_TOOLS_LOOKUP + r"""\s+or\s+use\s+(?:any\s+)?tools?
        )
        |no\s+tools?(?:\s+or\s+""" + _NO_TOOLS_LOOKUP + r""")?
    )\s*[.!;]?\Z"""
)


def _explicit_no_tools_requested(message: Optional[str]) -> bool:
    """Return whether THIS message explicitly prohibits tool use."""
    if not isinstance(message, str) or not message:
        return False
    parts = re.split(
        r"(?<=[.!?;])\s+|\n+|,\s*", _NO_TOOLS_QUOTED_SPAN.sub(" ", message)
    )
    return any(_NO_TOOLS_DIRECTIVE.fullmatch(part) for part in parts)


_PRIOR_INPUT_QUOTED_SPAN = re.compile(
    r'''"[^"\n]*"|“[^”\n]*”|`[^`\n]*`|‘[^’\n]*’|(?<![\w'])'[^'\n]{1,120}'(?![\w'])'''
)
_NO_INPUTS_DIRECTIVE = re.compile(
    r"""(?ix)\s*(?:please,?\s+)?(?:
        no\s+(?:earlier|previous|prior)\s+(?:figures|numbers|values|amounts|prices)\s+apply
        |(?:earlier|previous|prior)\s+(?:figures|numbers|values|amounts|prices)\s+(?:do\s+not|don['’]?t)\s+apply
        |(?:ignore|disregard)\s+(?:all\s+)?(?:earlier|previous|prior)\s+(?:figures|numbers|values|amounts|prices|context)
        |(?:do\s+not|don['’]?t)\s+(?:reuse|use|apply)\s+(?:any\s+)?(?:earlier|previous|prior)\s+(?:figures|numbers|values|amounts|prices)
    )\s*[.!]?\Z"""
)
_RETAINS_PRIOR_VALUES = re.compile(
    r"""(?ix)\s*(?:(?:also|and|but|then|so|please)\b[\s,]*)*(?:keep|retain|reuse)\b
        [^.!?\n]*\b(?:earlier|previous|prior|same)\b"""
)


def explicit_prior_inputs_excluded(message: Optional[str]) -> bool:
    """Return whether THIS message directly discards prior inputs."""
    if not isinstance(message, str) or not message:
        return False
    cleaned = _PRIOR_INPUT_QUOTED_SPAN.sub(" QUOTED ", message)
    parts = re.split(r"(?<=[.!?])\s+|\n+", cleaned)
    if any(_RETAINS_PRIOR_VALUES.match(part) for part in parts):
        return False
    return any(_NO_INPUTS_DIRECTIVE.fullmatch(part) for part in parts)

def enforce_required_read(
    proposal: Optional["ToolPlan"],
    *,
    evidence_requirement: Optional[Dict[str, Any]],
    connected: Optional[List[str]],
    message: str,
) -> Optional["ToolPlan"]:
    """Make the accepted required read survive an optional-planning failure.

    The proposal is optional; the accepted requirement is not. If the
    proposal already names an eligible lane it is preserved (a valid
    alternative is never overridden). Otherwise, when exactly one lane can
    serve the accepted source kind, return the deterministic plan for that
    lane. When no lane is registered, or several are equally plausible,
    return the proposal unchanged (normally ``None``) and leave the
    obligation visibly unresolved — never fabricate a result, never pick
    the first candidate arbitrarily.

    This function performs no I/O beyond the caller-supplied connected
    services and no execution: the normal dispatcher still stamps the
    receipt, bind it to this response's execution/workspace, and settle
    the outcome. A ``documents.search`` receipt therefore exists only when
    the documents executor actually ran.
    """
    if _explicit_no_tools_requested(message):
        logger.info(
            "tool planner: explicit no-tools request — leaving any accepted "
            "evidence obligation unresolved"
        )
        return None
    authority = _required_read_authority(evidence_requirement, message)
    if not authority["fires"]:
        return proposal
    if authority["ambiguous"]:
        logger.info(
            "tool planner: required read left unresolved — the accepted "
            "source identity is ambiguous (existing disambiguation policy)")
        return proposal
    candidates = _source_service_candidates(
        authority["kinds"], connected or [], message or "",
        source_evidence_required=authority["required"])
    if not candidates:
        logger.info(
            "tool planner: required read left unresolved — no registered "
            "capability can serve kinds %s", authority["kinds"])
        return proposal
    service = _unique_required_read_service(candidates, authority["kinds"])
    if not service:
        if (isinstance(proposal, ToolPlan) and proposal.use_tool
                and (proposal.service or "") in candidates):
            return proposal
        logger.info(
            "tool planner: required read left unresolved — multiple "
            "plausible capabilities %s for kinds %s", candidates,
            authority["kinds"])
        return proposal
    _req = authority.get("requirement") or {}
    _identity = _req.get("identity") if isinstance(
        _req.get("identity"), dict) else {}
    _resolved_file = (
        str(_identity.get("state") or "") == "resolved"
        and bool(_identity.get("file_id") or _identity.get("file_name")))
    if isinstance(proposal, ToolPlan) and proposal.use_tool:
        if (proposal.service or "") == service:
            return proposal
        if not _resolved_file:
            # An eligible alternative is a valid strategy unless the
            # accepted requirement names a specific document: datasets is
            # not interchangeable with the named document's knowledge VFS.
            return proposal
        logger.info(
            "tool planner: resolved document identity overrides %s.%s "
            "with the documents lane", proposal.service, proposal.intent)
    plan = ToolPlan(
        use_tool=True,
        service=service,
        intent="search",
        query=_required_read_query(evidence_requirement, message),
        reason=(
            "required-read enforcement: the accepted request requires "
            f"source evidence ({', '.join(authority['kinds'])}) and "
            f"{service} is the unique eligible capability"),
    )
    meta = getattr(plan, "_result_meta", None)
    if not isinstance(meta, dict):
        meta = {}
        plan._result_meta = meta
    if proposal is None:
        proposal_desc = "none"
    elif getattr(proposal, "use_tool", False):
        proposal_desc = f"{proposal.service}.{proposal.intent}"
    else:
        proposal_desc = "declined"
    meta["planning"] = {
        "source": "required_read_floor",
        "recovered": True,
        "required_read_enforced": True,
        "proposal": proposal_desc,
    }
    logger.info(
        "tool planner: required-read enforcement -> %s.search query=%r "
        "(optional proposal: %s)", service, plan.query, proposal_desc)
    return plan


#: How much of the open canvas rides along on the planner prompt. The planner
#: only needs to recognise WHAT KIND of artefact is open and who/what it is
#: about — not read it. Hard-capped so a 30 KB canvas body cannot bloat the
#: cheap planning call or push the catalog out of a small model's window.
_PLANNER_CANVAS_CHARS = int(os.getenv("ATOM_PLANNER_CANVAS_CHARS", "700") or 700)


_GRID_CANVAS_TYPES = {"excel", "spreadsheet", "xlsx", "csv", "grid", "table"}


def _grid_canvas_outline(kind: str, body: str) -> str:
    """OUTLINE for a grid-shaped canvas body: dimensions, column headers,
    first rows as samples. '' when the body is not grid-shaped (the email
    path keeps its body head). Grid cells arrive as HTML <table>/<tr>/<td>
    (email-canvas styling) or pipe/TSV rows — both shapes render here.

    Live shape: a quote canvas can carry a 200-row comparison table; the
    old code fed the planner 700 chars of the FIRST row's cells — the
    planner saw one product and nothing about the grid's extent. The
    outline names every column and the row count so 'which row has X'
    questions plan a lookup, not a guess."""
    body = body or ""
    if not body:
        return ""
    k = (kind or "").strip().lower()
    rows: List[List[str]] = []
    if k in _GRID_CANVAS_TYPES or "<table" in body.lower():
        if "<tr" in body.lower():
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.I | re.S)[:400]:
                cells = [
                    re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip()
                    for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.I | re.S)
                ]
                if any(cells):
                    rows.append(cells)
        else:
            for line in body.splitlines()[:400]:
                cells = [c.strip() for c in re.split(r"\t|\s*\|\s*", line) if c.strip()]
                if cells:
                    rows.append(cells)
    if len(rows) < 2:
        return ""
    ncols = max(len(r) for r in rows)
    header = rows[0][:ncols]
    samples = rows[1:4]
    out = [
        f"grid: {len(rows) - 1} data rows x {ncols} columns",
        "columns: " + " | ".join(h[:24] for h in header[:12]),
    ]
    for i, r in enumerate(samples, start=1):
        out.append(f"row {i} sample: " + " | ".join(c[:24] for c in r[:12]))
    out.append(
        "(full grid NOT shown — ask datasets/documents for rows by code or "
        "value; the canvas holds every row)")
    return "\n  ".join(out)


def _planner_canvas_block(canvas: Optional[Dict[str, Any]]) -> str:
    """A SHORT description of the open canvas for the planner prompt.

    Live 2026-09-14 (canvas ``a1a13834…``): the user pasted a line out of a
    vendor email and the planner routed it to ``zoho_inventory`` — because the
    quote contains the word "stock" — while the email it came from was OPEN in
    the panel beside the chat. The reply model has always received a canvas
    block; the PLANNER never did, so it chose a tool without knowing that the
    thing being discussed was a mail thread. This closes that gap.

    Deliberately tiny and structural: type, title, subject, participants and a
    truncated body head — enough to answer "is this an email/mail question?",
    never enough to answer the question from the prompt instead of the tools.
    Empty string when there is no canvas."""
    if not isinstance(canvas, dict):
        return ""
    kind = str(canvas.get("canvas_type") or canvas.get("type") or "").strip()
    title = str(canvas.get("title") or canvas.get("name") or "").strip()
    content = canvas.get("content")
    bits: List[str] = []
    if kind:
        bits.append(f"type: {kind}")
    if title:
        bits.append(f"title: {title[:160]}")
    if isinstance(content, dict):
        for key in ("to", "from", "sender", "cc", "subject"):
            val = str(content.get(key) or "").strip()
            if val:
                bits.append(f"{key}: {val[:160]}")
        body = str(content.get("body") or content.get("content") or "")
        outline = _grid_canvas_outline(kind, body) if body else ""
        if outline:
            # GRID canvases (xlsx/csv/hundreds of rows): an OUTLINE, never
            # the grid — schema + dimensions + sample rows (2025 TableQA
            # consensus: structured decomposition + layout-aware
            # serialization, not whole-table dumps). Rows stay addressable
            # through the datasets/documents lanes.
            bits.append(outline)
        else:
            body = re.sub(
                r"\s+", " ", re.sub(r"<[^>]{0,200}>", " ", body)).strip()
            if body:
                bits.append(f"body head: {body[:_PLANNER_CANVAS_CHARS]}")
    elif isinstance(content, str) and content.strip():
        flat = re.sub(r"\s+", " ", content).strip()
        bits.append(f"content head: {flat[:_PLANNER_CANVAS_CHARS]}")
    if not bits:
        return ""
    return (
        "Open canvas (what the user is looking at RIGHT NOW — \"this one\", "
        "\"the draft\", \"the email\", \"this quote\" refer to THIS):\n  "
        + "\n  ".join(bits)
    )


def _catalog_line(connected: List[str], message: Optional[str] = None) -> str:
    lines = []
    try:
        from integrations.universal_integration_service import SEARCHABLE_SERVICES
    except Exception:
        SEARCHABLE_SERVICES = frozenset()
    if message is not None and _requested_keyless_public_page(message):
        platform_services = _available_platform_services(message)
    else:
        platform_services = _available_platform_services()
    for svc in list(connected) + platform_services:
        desc = _SERVICE_DESCRIPTIONS.get(svc)
        if desc is None:
            if svc in SEARCHABLE_SERVICES or svc in _INTENT_ACTIONS:
                desc = "integration data — live search supported"
            else:
                # Honest catalog: a service without a live search would
                # otherwise get planned and then dead-end into the memory
                # fallback while the model CLAIMED a live search ran.
                desc = ("integration data — no live search; use memory for "
                        "its ingested records")
        if svc == "web_fetch" and not os.getenv("TAVILY_API_KEY"):
            desc = "read the exact approved public page URL in the current message"
        lines.append(f"- {svc}: {desc}")
    return "\n".join(lines) if lines else "- (none connected)"


def _history_transcript(history: List[Dict[str, Any]], current: str) -> str:
    """USER turns only, with the CURRENT request marked as the one to plan.

    What tool action the user wants is a function of their requests;
    assistant replies add nothing here and actively hurt: in a session with
    several failed attempts the transcript is a wall of refusals, which both
    bloats the prompt past the timeout budget and biases the planner into
    agreeing that 'there is nothing to retry'.

    The CURRENT marker is RCA 2026-09-17 finding 2's prompt-side half: a
    bare list of requests carries no signal about which one to plan for, and
    on the scorecard turn the planner answered an older ask verbatim
    (`outlook.search 'PRICE VIPUL price list attachment'` for a request
    about a vendor scorecard). Earlier asks stay visible — retries and
    anaphora ("try again", "that email") resolve against them — but they are
    labelled context, and the last message is labelled as the target."""
    lines: List[str] = []
    prior: List[str] = []
    for h in (history or [])[-10:]:
        u = str((h or {}).get("message") or "").strip()
        if u:
            prior.append(u[:200])
    if prior:
        lines.append(
            "Earlier requests (CONTEXT only — plan for the CURRENT request "
            "below, unless the current message explicitly asks to retry one "
            'of these):')
        lines.extend(f"User: {u}" for u in prior)
    lines.append("CURRENT REQUEST (plan for THIS message):")
    lines.append(f"User: {current[:400]}")
    return "\n".join(lines)


def _plan_relevance_verdict(
    query: str, message: str,
    history: Optional[List[Dict[str, Any]]] = None,
    extra_topic: Optional[str] = None,
) -> str:
    """``relevant`` | ``irrelevant`` | ``unknown`` — thin wrapper over
    core.plan_relevance (the same verdict the consumption-side gates run),
    fault-isolated so the planner degrades to ungated if that module is
    momentarily absent (concurrent-session landing order).

    2026-09-22: ``history`` is threaded from plan_tool_use so CONVERSATIONAL
    messages ("yes go ahead", "rebuild the draft with requested quotes…")
    are judged on their RESOLVED topic/lineage, not their bare wording —
    the bare judgement fired the corrective repair arm on exactly those
    turns (RCA: 59.5s planner, two sequential structured calls).

    2026-09-23: ``extra_topic`` (the open canvas's subject text) rides
    along for the canvas-target rule — an edit turn's evidence query names
    the CANVAS's subject, which shares zero words with an instruction like
    "update with actual prices in the email" (live canvas 0e4defa5: the
    correct mailbox query was replanned and then declined by both
    consumption gates on the bare-word judgement)."""
    try:
        from core.plan_relevance import relevance_verdict
        return relevance_verdict(query, message, history=history,
                                 extra_topic=extra_topic)
    except Exception:  # noqa: BLE001 — gate must never break planning
        return "unknown"


def _plan_relevance_basis(
    query: str, message: str,
    history: Optional[List[Dict[str, Any]]] = None,
    extra_topic: Optional[str] = None,
) -> "tuple[str, str]":
    """Same fault-isolation contract as :func:`_plan_relevance_verdict`,
    returning the rule basis alongside the verdict so the acceptance stamp
    records WHY (basis ``provenance-quote`` is assigned by the caller for
    the exemption, not by this module). History-aware for the same reason
    as the verdict wrapper — the stamp is the verdict of record the
    downstream editor gate honors. ``extra_topic``-aware since 2026-09-23
    (canvas-target rule) for the same reason."""
    try:
        from core.plan_relevance import relevance_basis
        return relevance_basis(query, message, history=history,
                               extra_topic=extra_topic)
    except Exception:  # noqa: BLE001 — gate must never break planning
        return "unknown", "module-unavailable"


async def _structured_with_fallback(
    llm_service: Any, *, prompt: str, response_model: Any,
    system_instruction: str,
) -> Any:
    """Planner structured call routed by BPC (no model pin).

    Delegates to :mod:`core.llm.pinned_planning` with NO pin, so BPC ranks the
    candidates and the call keeps the provider fallback that a pin would remove.
    The prompt is still SHAPED as a small non-reasoning plan via
    ``pinned_structured_call``'s ``disable_reasoning=True`` default.

    Historically this pinned ``("openrouter", PLANNER_MODEL)`` with one unpinned
    retry. That retry existed only to undo the pin; with no pin there is nothing
    to undo, so exactly one call is issued.
    """
    from core.llm.pinned_planning import pinned_structured_call

    # SUPPORTED MODE FOR THIS WORKLOAD (2026-11-02): the frozen no-tool
    # case returned None in 114.87s through the default TOOLS transport,
    # while the same schema/prompt in explicit JSON mode produced a valid
    # ToolPlan(use_tool=false) in 33.18s. Ollama tool-choice handling is
    # the unstable leg; JSON mode is the scoped supported option.
    return await pinned_structured_call(
        llm_service,
        prompt=prompt,
        response_model=response_model,
        system_instruction=system_instruction,
        call_kwargs=None,  # no pin — BPC ranks the candidates
        extra_kwargs={
            "output_mode": "json",
            "cascade": False,
            "allow_moa": False,
            "max_tokens": 3000,
        },
        log_label="tool planner",
        task_type="planning",
    )


_REPAIR_SYSTEM = """You repair an invalid tool plan for an AI automation
platform. The previous plan JSON was rejected: {defect}.

Available tools:
{catalog}

Recent conversation:
{transcript}

Return a CORRECTED plan:
- service MUST be one of the exact names in the available list (or null with
  use_tool=false when no tool can help).
- intent: search or list for lookups; `read` only for file-storage services
  when the user wants a specific row/value/section out of a named document,
  or for outlook when the full body of an email (quoted/forwarded thread)
  is needed beyond its search snippets.
- query: minimal retrieval terms that name the subject AND carry every
  identifying code (model, SKU, part, order, invoice number) exactly as
  written anywhere in the conversation — the user's current message often
  says "check the file again" while the code lives in earlier turns."""


async def _repair_plan_via_llm(
    llm_service: Any,
    defect: str,
    connected: List[str],
    catalog: str,
    history: List[Dict[str, Any]],
    message: str,
    canvas: Optional[Dict[str, Any]] = None,
) -> Optional[ToolPlan]:
    """Second structured LLM pass that FIXES routing instead of guessing it
    from surface patterns. Regex repair (service-name matching, file nouns,
    recently-used fallback) kept misrouting fluid conversations — the words
    that justify a route ("the file", "try again") don't reliably name the
    service, and only the model sees the context that does (live 2026-09-03:
    "check consolidated price list file" regex-routed to the mailbox). One
    corrective call, then deterministic handoff; returns None on failure.

    ``canvas`` is the open canvas, for the same reason plan_tool_use takes
    it (2026-09-14 mis-route: "this one"/"the file" resolves against what is
    on screen). The null-service repair call site has passed it since that
    fix — before this param existed the call raised TypeError and the whole
    repair rung silently degraded to the memory fallback."""
    if llm_service is None:
        return None
    canvas_block = _planner_canvas_block(canvas)
    prompt = (
        f"{_REPAIR_SYSTEM.format(defect=defect, catalog=catalog, transcript=_history_transcript(history, message))}\n\n"
        + (f"{canvas_block}\n\n" if canvas_block else "")
        + "Return the corrected plan."
    )
    try:
        return await _structured_with_fallback(
            llm_service,
            prompt=prompt,
            response_model=ToolPlan,
            system_instruction="You return only the requested JSON object.",
        )
    except Exception as e:  # noqa: BLE001 — repair is best-effort
        logger.warning(f"tool planner: repair re-plan failed: {e}")
        return None


def _gate_approved_public_page_plan(
    plan: Optional[ToolPlan], message: str,
) -> Optional[ToolPlan]:
    """Final keyless opt-in gate: only the exact requested approved URL."""
    if plan is None or not plan.use_tool or os.getenv("TAVILY_API_KEY"):
        return plan
    from core.approved_public_pages import (
        approved_public_page_urls,
        requested_approved_public_page_url,
        urls_in_text,
    )

    configured = approved_public_page_urls()
    if not configured:
        return plan
    if plan.service == "web_search":
        return None
    if plan.service != "web_fetch":
        return plan
    requested = requested_approved_public_page_url(message, configured)
    if not requested:
        return None
    if any(url != requested for url in urls_in_text(plan.query or "")):
        return None
    plan.query = requested
    return plan


# ── Explicit single public-page scope ───────────────────────────────────
# A message that explicitly asks to READ one URL and restricts the source to
# that page ("use only that page") must not fall through to a workspace plan.
# This gate only constrains the FINAL plan. Availability is still owned by the
# existing approved-public-page and configured-web-provider mechanisms; when
# web_fetch is not already allowed, the scope is declined honestly rather than
# widened to internal sources or by enabling a provider/approval.
_PAGE_SCOPE_DET = (
    r"(?:that|this|the|linked|provided|above|given|same|public|attached)"
)
_PAGE_SCOPE_NOUN = (
    r"(?:pages?|urls?|links?|sites?|websites?|web\s*pages?|webpages?|sources?)"
)
_PAGE_SCOPE_EXCLUSIVE_RES = (
    re.compile(
        rf"\bonly\s+(?:on\s+|from\s+)?{_PAGE_SCOPE_DET}\s+"
        rf"(?:[\w-]+\s+){{0,2}}{_PAGE_SCOPE_NOUN}\b",
        re.IGNORECASE),
    re.compile(
        rf"\bonly\s+(?:use|using|read|reading|open|fetch|consult|"
        rf"rely\s+on|based\s+on)\s+(?:on\s+|from\s+)?{_PAGE_SCOPE_DET}\s+"
        rf"(?:[\w-]+\s+){{0,2}}{_PAGE_SCOPE_NOUN}\b",
        re.IGNORECASE),
    re.compile(
        rf"\b{_PAGE_SCOPE_DET}\s+(?:[\w-]+\s+){{0,2}}{_PAGE_SCOPE_NOUN}\s+"
        r"(?:only|alone|exclusively)\b",
        re.IGNORECASE),
    re.compile(
        rf"\b(?:based\s+)?(?:solely|exclusively)\s+(?:on|from|upon|using)\s+"
        rf"{_PAGE_SCOPE_DET}\s+(?:[\w-]+\s+){{0,2}}{_PAGE_SCOPE_NOUN}\b",
        re.IGNORECASE),
    re.compile(
        rf"\b(?:limit|restrict|confine)\s+(?:yourself\s+|the\s+"
        rf"(?:answer|response)\s+|answers?\s+|responses?\s+)?to\s+"
        rf"(?:only\s+)?{_PAGE_SCOPE_DET}\s+(?:[\w-]+\s+){{0,2}}"
        rf"{_PAGE_SCOPE_NOUN}\b",
        re.IGNORECASE),
    re.compile(
        r"\bonly\s+(?:on\s+|from\s+|at\s+)?https?://",
        re.IGNORECASE),
    re.compile(
        r"\b(?:do\s+not|don['’]?t|never|without|no)\s+"
        r"(?:use|using|search|searching|check|checking|read|reading|"
        r"consult|consulting|include|including|draw\s+on|look\s+at)?\s*"
        r"(?:any\s+)?(?:other|additional|external|separate|internal|"
        r"workspace)\s+(?:sources?|pages?|urls?|links?|sites?|websites?|"
        r"documents?|docs?|files?|records?|data|results?)\b",
        re.IGNORECASE),
    re.compile(
        rf"\b{_PAGE_SCOPE_DET}\s+(?:[\w-]+\s+){{0,2}}{_PAGE_SCOPE_NOUN}\s+"
        r"and\s+nothing\s+else\b",
        re.IGNORECASE),
    re.compile(
        rf"\b(?:the\s+)?only\s+source\s+(?:is|being)\s+"
        rf"{_PAGE_SCOPE_DET}\s+(?:[\w-]+\s+){{0,2}}{_PAGE_SCOPE_NOUN}\b",
        re.IGNORECASE),
)
_LOCAL_NEGATION_RE = re.compile(
    r"\b(?:no|not|never|don['’]?t|do\s+not|doesn['’]?t|does\s+not|"
    r"didn['’]?t|did\s+not|without|avoid|skip|stop|refrain\s+from|"
    r"instead\s+of|rather\s+than)\b[^.!?;\n]{0,30}$",
    re.IGNORECASE,
)
_PAGE_READ_ACTION_RE = re.compile(
    r"\b(?:read|open|fetch|retrieve|visit|access|load|browse|review|"
    r"summari[sz]e|inspect|examine|consult|parse|extract|quote|check|"
    r"scan|analy[sz]e|report|look\s+(?:at|through|over)|go\s+through|"
    r"pull\s+(?:up|from))\b",
    re.IGNORECASE,
)
_PAGE_READ_OTHER_TARGET_RE = re.compile(
    r"\b(?:draft|e-?mails?|messages?|letters?|memos?|notes?|documents?|"
    r"docs?|files?|spreadsheets?|workbooks?|sentences?|paragraphs?|"
    r"translations?|polic(?:y|ies)|workspace|memory|inbox|mailbox|"
    r"records?)\b",
    re.IGNORECASE,
)
_DRAFT_TRANSLATE_TASK_RE = re.compile(
    r"\b(?:draft|drafting|compose|composing|translate|translating|"
    r"translation|rewrite|rewriting|rephrase|rephrasing|paraphrase|"
    r"paraphrasing|proofread|write\s+(?:a|an|the|me\s+a))\b",
    re.IGNORECASE,
)
_NEGATED_OTHER_SOURCE_RE = re.compile(
    r"\b(?:do\s+not|don['’]?t|never|without|no)\s+"
    r"(?:(?:use|using|search|searching|check|checking|read|reading|"
    r"consult|consulting|include|including|draw\s+on|look\s+at)\s+)?"
    r"(?:any\s+)?(?:the\s+)?"
    r"(?:(?:other|additional|external|separate|internal|workspace|our|my|"
    r"company)\s+){0,2}"
    r"(?:sources?|pages?|urls?|links?|sites?|websites?|documents?|docs?|"
    r"files?|records?|e-?mails?|notes?|workspace|memory|polic(?:y|ies)|"
    r"spreadsheets?|workbooks?)\b",
    re.IGNORECASE,
)
_OTHER_SOURCE_GENERIC = (
    r"workspace|memory"
    r"|internal\s+(?:docs?|documents?|files?|records?|e-?mails?|"
    r"notes?|knowledge|data|polic(?:y|ies)|sources?)"
    r"|(?:our|my|company)\s+(?:internal\s+)?(?:docs?|documents?|"
    r"files?|records?|e-?mails?|notes?|knowledge|data|polic(?:y|ies)|"
    r"spreadsheets?|workbooks?|inbox|mailbox|workspace)"
    r"|datasets?|spreadsheets?|workbooks?"
)
_OTHER_SOURCE_RE_CACHE: Optional[re.Pattern] = None
_CATALOG_SOURCE_RE_CACHE: Optional[re.Pattern] = None

#: Catalog aliases that are also ordinary page words. A direct `get`/`pull`
#: aimed at one of these alone ("get calendar dates") describes PAGE CONTENT,
#: not a request for the connected integration; explicit service names
#: ("Google Calendar", "Salesforce") still count as a second source.
_GENERIC_DIRECT_SOURCE_ALIASES = frozenset({
    "calendar", "drive", "crm", "mail", "chat", "books", "inventory",
    "search", "fetch", "memory", "documents", "datasets",
})


def _shared_source_terms() -> set:
    """Source names from the planner's shared catalog/service vocabulary."""
    terms = set(_SERVICE_DESCRIPTIONS) | set(_INTENT_ACTIONS)
    for group in (
        _STORAGE_SERVICES, _COMMUNICATION_SERVICES, _MAILBOX_SERVICES,
        _ITEM_SEARCH_SERVICES, _LOCAL_STORE_SERVICES,
        tuple(_PROVIDER_ALIASES), tuple(_PROVIDER_ALIASES.values()),
    ):
        terms.update(group)
    try:
        from integrations.universal_integration_service import (
            SEARCHABLE_SERVICES,
        )
        terms.update(SEARCHABLE_SERVICES)
    except Exception:  # noqa: BLE001 — planner's own sets still cover sources
        pass
    excluded = {"", "default", *_PLATFORM_SERVICES}
    out = set()
    for term in terms:
        text = str(term or "").strip().lower()
        if text and text not in excluded:
            out.add(text)
    return out


def _shared_source_alternation(include_generic_aliases: bool = True) -> str:
    variants = set()
    for term in _shared_source_terms():
        parts = [p for p in re.split(r"[_\-\s]+", term) if p]
        if not parts:
            continue
        spellings = [parts, parts[1:]] if len(parts) > 1 else [parts]
        for chosen in spellings:
            if not chosen:
                continue
            if (not include_generic_aliases and all(
                    part in _GENERIC_DIRECT_SOURCE_ALIASES
                    for part in chosen)):
                continue
            variants.add(" ".join(chosen))
            variants.add("".join(chosen))
        if (include_generic_aliases or not all(
                part in _GENERIC_DIRECT_SOURCE_ALIASES for part in parts)):
            variants.add(term)
    return "|".join(
        r"\s+".join(re.escape(part) for part in variant.split())
        for variant in sorted(variants, key=len, reverse=True)
    )


def _other_source_request_re() -> re.Pattern:
    global _OTHER_SOURCE_RE_CACHE  # noqa: PLW0603
    if _OTHER_SOURCE_RE_CACHE is None:
        pattern = (
            r"\b(?:search|check|look\s+(?:up|in|through|at)|read|open|"
            r"consult|query|use|using|include|compare|combine|"
            r"cross[- ]?check|draw\s+on|summari[sz]e|extract|pull|get)\b"
            r"[^.!?;\n]{0,80}\b(?:"
            + _OTHER_SOURCE_GENERIC + r")\b"
        )
        _OTHER_SOURCE_RE_CACHE = re.compile(pattern, re.IGNORECASE)
    return _OTHER_SOURCE_RE_CACHE


def _catalog_source_mention_re() -> re.Pattern:
    """A catalog SERVICE name counts as a second source only when the wording
    actually frames it as one.

    Bare catalog vocabulary is not evidence of another source: "Read <page>
    and extract the calendar dates. Use only that page." mentions "calendar"
    only because it is a word in the page-content ask, not because Google
    Calendar is requested. Match a catalog name only behind source evidence:
    a location/prepositional frame ("in WorkDrive", "from Salesforce"), a
    possessive/connected frame ("my calendar", "our Salesforce"), or a direct
    request aimed at the service ("search Salesforce", "check Google Drive").
    Real mixed-source requests keep matching; ordinary page words do not.
    """
    global _CATALOG_SOURCE_RE_CACHE  # noqa: PLW0603
    if _CATALOG_SOURCE_RE_CACHE is None:
        catalog = _shared_source_alternation()
        direct_catalog = _shared_source_alternation(
            include_generic_aliases=False)
        evidence = (
            r"(?:in|from|on|inside|within|via|using|with|against|through|"
            r"across|into|to|at)\s+"
            r"(?:(?:the|my|our|your|their|a|an)\s+)?(?:connected\s+)?"
            r"|\b(?:my|our|your|their|connected)\s+"
            r"|\b(?:search|check|consult|query|open|cross[- ]?check|"
            r"look\s+(?:in|inside|through)|pull\s+from)\s+"
            r"(?:(?:the|my|our|your|their|a|an)\s+)?"
        )
        pattern = (
            # A request verb somewhere in the sentence, followed by an
            # evidence frame directly introducing the catalog service.
            r"\b(?:search|check|look\s+(?:up|in|through|at)|read|open|"
            r"consult|query|use|using|include|compare|combine|"
            r"cross[- ]?check|draw\s+on|summari[sz]e|extract|pull|get)\b"
            r"[^.!?;\n]{0,80}?(?:"
            + evidence
            + r")(?:"
            + catalog
            + r")\b"
            # Or a direct source request with no earlier request verb.
            r"|\b(?:search|check|consult|query|open|cross[- ]?check|"
            r"look\s+(?:in|inside|through)|pull\s+from|use|using|include|"
            r"compare|combine|read|summari[sz]e|draw\s+on)\s+"
            r"(?:(?:my|our|your|their|connected)\s+)?(?:"
            + catalog
            + r")\b"
            # Direct get/pull aimed at an explicit service name ("get
            # Salesforce opportunities", "pull WorkDrive files") is a
            # second-source request. Restricted to non-generic service
            # names so descriptive page wording ("get calendar dates")
            # stays page content, not Google Calendar.
            r"|\b(?:get|pull)\s+"
            r"(?:(?:the|my|our|your|their|connected)\s+)?(?:"
            + direct_catalog
            + r")\b"
        )
        _CATALOG_SOURCE_RE_CACHE = re.compile(pattern, re.IGNORECASE)
    return _CATALOG_SOURCE_RE_CACHE


def _negated_near(text: str, start: int) -> bool:
    before = text[:start]
    cut = max((before.rfind(ch) for ch in ".!?;\n,"), default=-1)
    clause = before[cut + 1:][-40:]
    return bool(_LOCAL_NEGATION_RE.search(clause))


def _has_explicit_exclusive_source_instruction(message: str) -> bool:
    for rx in _PAGE_SCOPE_EXCLUSIVE_RES:
        for match in rx.finditer(message):
            if _negated_near(message, match.start()):
                continue
            return True
    return False


def _requests_other_source(message: str) -> bool:
    scrubbed = re.sub(r"https?://\S+", " URL ", message or "",
                      flags=re.IGNORECASE)
    scrubbed = _NEGATED_OTHER_SOURCE_RE.sub(" ", scrubbed)
    for sentence in re.split(r"[.!?;\n]+", scrubbed):
        for request_re in (
                _other_source_request_re(), _catalog_source_mention_re()):
            for match in request_re.finditer(sentence):
                if _negated_near(sentence, match.start()):
                    continue
                return True
    return False


def _message_has_positive_page_read(message: str, url: str) -> bool:
    if _DRAFT_TRANSLATE_TASK_RE.search(message):
        return False
    for found in re.finditer(re.escape(url), message):
        before = message[:found.start()]
        boundary = max((before.rfind(ch) for ch in ".!?;\n"), default=-1)
        prefix = before[boundary + 1:][-220:]
        for match in _PAGE_READ_ACTION_RE.finditer(prefix):
            if _negated_near(prefix, match.start()):
                continue
            between = prefix[match.end():]
            if _PAGE_READ_OTHER_TARGET_RE.search(between):
                continue
            return True
        after = message[found.end():]
        cut = len(after)
        for idx, ch in enumerate(after):
            if ch in ".!?;\n":
                cut = idx
                break
        suffix = after[:cut][:160]
        match = re.match(
            r"^\s*(?:[-—–:,;]\s*)?(?:(?:please|then|and|also)\s+)*"
            r"(?P<verb>read|open|fetch|retrieve|visit|summari[sz]e|review|"
            r"inspect|extract|quote|check|report)\b",
            suffix, re.IGNORECASE)
        if match:
            verb_start = match.start("verb")
            if _LOCAL_NEGATION_RE.search(suffix[max(0, verb_start - 35):
                                                verb_start]):
                continue
            tail = suffix[match.end("verb"):]
            if _PAGE_READ_OTHER_TARGET_RE.search(tail[:80]):
                continue
            return True
    return False


def _explicit_single_public_page_only_url(
    message: Optional[str],
) -> Optional[str]:
    if not isinstance(message, str) or not message:
        return None
    try:
        from core.approved_public_pages import urls_in_text

        found = urls_in_text(message)
    except Exception:  # noqa: BLE001 — scope gate is best-effort
        return None
    unique = list(dict.fromkeys(found))
    if len(unique) != 1:
        return None
    url = unique[0]
    if not _message_has_positive_page_read(message, url):
        return None
    if not _has_explicit_exclusive_source_instruction(message):
        return None
    if _requests_other_source(message):
        return None
    return url


def _web_fetch_allowed_for_message(message: str) -> bool:
    try:
        return "web_fetch" in _available_platform_services(message)
    except Exception:  # noqa: BLE001 — never expand availability
        return False


_EXPLICIT_PAGE_SCOPE_BASIS = "explicit-page-scope"
# Provenance values a page-reading leg may stamp on page evidence. Missing or
# non-page sources (e.g. a search snippet) cannot satisfy an exact-page scope.
_PAGE_EVIDENCE_SOURCES = frozenset({
    "tavily_extract", "direct_fetch", "approved_public_page",
})


def _apply_explicit_single_public_page_scope(
    plan: Optional[ToolPlan], message: str,
) -> Optional[ToolPlan]:
    """Constrain an explicit single-page-only read to exact web_fetch.

    The URL must already be allowed by the existing approved-public-page list
    or a configured web provider. Otherwise return a typed decline with an
    honest reason; never widen to workspace/internal sources.
    """
    url = _explicit_single_public_page_only_url(message)
    if not url:
        return plan
    if _web_fetch_allowed_for_message(message):
        reason = (
            "explicit single-page scope: use only the requested public page "
            f"via web_fetch ({url})")
        if plan is None:
            plan = ToolPlan()
        plan.use_tool = True
        plan.service = "web_fetch"
        plan.intent = "search"
        plan.query = url
        plan.reason = reason
        plan.relevance_verdict = "relevant"
        plan.relevance_basis = _EXPLICIT_PAGE_SCOPE_BASIS
        return plan
    reason = (
        f"explicit single-page scope requested for {url}, but web_fetch is "
        "unavailable for that URL (not available: not an approved public "
        "page and no web provider is configured); declining rather than "
        "using other sources")
    if plan is None:
        plan = ToolPlan()
    plan.use_tool = False
    plan.service = None
    plan.intent = "search"
    plan.query = None
    plan.reason = reason
    plan.relevance_verdict = None
    plan.relevance_basis = None
    return plan


def _explicit_single_page_scope_target(
    plan: Optional[ToolPlan], query: Optional[str],
    context: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """Exact URL for a plan carrying the latest turn's single-page scope.

    The scope gate stores it on existing plan fields so execution keeps the
    constraint without needing context. A current context message is only a
    fallback; prior-turn history is deliberately not consulted.
    """
    if getattr(plan, "service", None) != "web_fetch":
        return None
    reason = str(getattr(plan, "reason", "") or "")
    if (getattr(plan, "relevance_basis", None) == _EXPLICIT_PAGE_SCOPE_BASIS
            or reason.startswith("explicit single-page scope")):
        target = str(query or "").strip()
        if target:
            return target
    message = (
        str((context or {}).get("message") or "").strip()
        if isinstance(context, dict) else "")
    if message:
        url = _explicit_single_public_page_only_url(message)
        if url:
            return url
    return None


async def plan_tool_use(
    message: str,
    history: List[Dict[str, Any]],
    user_id: Optional[str],
    llm_service: Any,
    canvas: Optional[Dict[str, Any]] = None,
    provenance: str = "",
    allow_canvas_target: bool = False,
    evidence_requirement: Optional[Dict[str, Any]] = None,
    collaboration_requirement: Optional[Dict[str, Any]] = None,
    planning_timeout: Optional[float] = None,
) -> Optional[ToolPlan]:
    """Decide (via cheap structured LLM output) whether this turn needs live
    integration data, and which connected service to query. Returns None on
    any failure — the caller then simply runs without a tool block.

    ``canvas`` is the open canvas (bounded — see ``_planner_canvas_block``).
    Routing without it was the 2026-09-14 mis-route: a line pasted out of an
    OPEN email was planned into the inventory app because nothing told the
    planner a mail thread was on screen.

    ``evidence_requirement`` (L3 repair, 2026-10-18): the ACCEPTED request's
    evidence requirement (``_build_evidence_requirement`` /
    ``_stash_evidence_requirement`` — source kinds, obligation flag,
    identity). When carried, the source-ask floor's eligibility consumes
    THIS record; ``None`` keeps the message-derived read for callers
    without an accepted decision (never treated as "no requirement").

    ``planning_timeout`` (2026-10-19) bounds the OPTIONAL structured call
    only. It is deliberately inside this function so a slow/failed planner
    cannot skip the deterministic required-read enforcement below: on
    timeout we record the degraded proposal and keep going. Caller
    cancellation (``CancelledError``) is never caught here; the
    orchestrator's own outer wait still owns the turn's deadline and has a
    final deterministic fallback for the case where this whole task is
    cancelled."""
    if _explicit_no_tools_requested(message):
        # Explicit prohibition wins before discovery or any LLM work.
        return None
    # An explicit single-page-only read is fully resolved here (exact
    # web_fetch, or the existing honest typed decline). Apply it before the
    # planner call and before every planner return path — repair declines,
    # unavailable providers/services and invalid proposals must not bypass it.
    _scoped_page_plan = _apply_explicit_single_public_page_scope(None, message)
    if _scoped_page_plan is not None:
        try:
            _scoped_meta = getattr(_scoped_page_plan, "_result_meta", None)
            if not isinstance(_scoped_meta, dict):
                _scoped_meta = {}
                _scoped_page_plan._result_meta = _scoped_meta
            _scoped_meta.setdefault("planning", {
                "source": "explicit_public_page_scope",
                "recovered": True,
            })
        except Exception:  # noqa: BLE001 — provenance must not break planning
            pass
        return _scoped_page_plan
    if llm_service is None:
        return None
    connected = get_connected_services(user_id)
    keyless_public_page = _requested_keyless_public_page(message)
    catalog = (
        _catalog_line(connected, message)
        if keyless_public_page else _catalog_line(connected)
    )
    canvas_block = _planner_canvas_block(canvas)
    _collaboration = (
        collaboration_requirement
        if isinstance(collaboration_requirement, dict)
        and collaboration_requirement.get("required") is True
        else None)
    collaboration_block = ""
    if _collaboration:
        _roles = [
            str(role).strip()
            for role in (_collaboration.get("roles")
                         or _collaboration.get("specialists") or [])
            if str(role or "").strip()
        ]
        collaboration_block = (
            "ACCEPTED COLLABORATION REQUIREMENT (the turn decision already "
            "accepted this; do not re-classify the wording, do not add or "
            "drop roles): "
            + (
                "roles=" + ", ".join(_roles)
                if _roles else "generic specialist collaboration")
            + ". Set collaboration_required=true, copy specialist_roles "
            "exactly, and set suggested_intent=agent_request with honest "
            "routing_confidence. This is not permission to invent a "
            "specialist or to treat perspective/example/hypothetical "
            "wording as delegation.")
    prompt = (
        f"{_PLANNER_SYSTEM}\n\n"
        f"TODAY IS {_dt_module.date.today().isoformat()}.\n"
        f"Available tools:\n{catalog}\n\n"
        + (f"{collaboration_block}\n\n" if collaboration_block else "")
        + (f"{canvas_block}\n\n" if canvas_block else "")
        + (f"{provenance}\n\n" if provenance else "")
        + f"Recent conversation:\n{_history_transcript(history, message)}\n\n"
        "Return the tool plan."
    )
    # OPTIONAL PLANNING BUDGET (2026-10-19). The old ordering awaited the
    # structured call with the caller's whole planner budget in force, so a
    # TimeoutError propagated before the source-ask floor ran; the executor
    # was skipped entirely even though the interpretation had already
    # compiled a fresh source_read for documents. Bound the OPTIONAL call
    # here, then fall through to the deterministic source-ask /
    # required-read enforcement below. This catches only this call's own
    # timeout and ordinary provider failures — never CancelledError from
    # the enclosing turn.
    _planning_timeout = (
        float(planning_timeout) if planning_timeout is not None
        else float(_OPTIONAL_PLANNING_TIMEOUT_SECONDS))
    _planning_timed_out = False
    plan: Optional[ToolPlan] = None
    _planning_error: Optional[str] = None
    if _planning_timeout <= 0:
        _planning_timed_out = True
        _planning_error = "no planning budget"
    else:
        try:
            plan = await asyncio.wait_for(
                _structured_with_fallback(
                    llm_service,
                    prompt=prompt,
                    response_model=ToolPlan,
                    system_instruction=(
                        "You return only the requested JSON object."),
                ),
                timeout=_planning_timeout,
            )
        except asyncio.TimeoutError:
            _planning_timed_out = True
            _planning_error = f"TimeoutError after {_planning_timeout:.1f}s"
            logger.warning(
                "tool planner: optional structured planning timed out "
                "after %.1fs; required-read enforcement continues",
                _planning_timeout)
        except Exception as _plan_err:  # noqa: BLE001 — optional planning
            _planning_error = repr(_plan_err)
            logger.warning(
                "tool planner: optional structured planning failed (%r); "
                "required-read enforcement continues", _plan_err)
    # PLANNING PROVENANCE (job-work ledger, 2026-10-04): how this plan came
    # to be — first-pass success, or RECOVERED after a planner failure
    # (repair pass, deterministic rung, escalation). The execution seam
    # records this on the operation so a failure the fallback machinery
    # recovered is ATTEMPT HISTORY, never a final not_dispatched verdict.
    plan_meta = {"source": "structured", "recovered": False}
    if _planning_timed_out:
        plan_meta["source"] = "optional_planning_timeout"
        plan_meta["optional_planning_error"] = _planning_error
    elif plan is None:
        plan_meta["source"] = "unavailable"
        if _planning_error:
            plan_meta["optional_planning_error"] = _planning_error
    # ACCEPTED COLLABORATION IS AN OBLIGATION, NOT A PREFERENCE. The turn
    # decision's single structured interpretation already accepted that
    # the user asked named specialist roles/agents to work on the request.
    # The planner must carry that requirement to the existing governed
    # agent/fleet lane; it must not let a declined or data-analysis-shaped
    # plan silently downgrade it to one direct answer. This composes the
    # accepted requirement — it does not re-read the message.
    if _collaboration:
        if plan is None:
            plan = ToolPlan()
        plan.collaboration_required = True
        plan.specialist_roles = [
            str(role).strip()
            for role in (_collaboration.get("roles")
                         or _collaboration.get("specialists") or [])
            if str(role or "").strip()
        ]
        plan.suggested_intent = "agent_request"
        try:
            plan.routing_confidence = max(
                0.95, float(plan.routing_confidence or 0.0))
        except (TypeError, ValueError):
            plan.routing_confidence = 0.95
        _collab_reason = (
            "accepted collaboration requirement: "
            + (", ".join(plan.specialist_roles)
               if plan.specialist_roles else "generic specialist request"))
        plan.reason = (
            f"{plan.reason}; {_collab_reason}"
            if str(plan.reason or "").strip() else _collab_reason)
        plan_meta.update(source="accepted_collaboration", recovered=True)
    # EXPLICIT-RESEARCH FLOOR: a message that explicitly instructs web
    # research must END in a web tool whenever web is configured — whether
    # the first pass declined, failed, or validly routed somewhere else
    # (live 2026-09-08: pass 1 returned a legitimate memory.search plan and
    # the reply still claimed no web-search tool exists). The escalation
    # lets the LLM re-route among web tools and falls to a deterministic
    # web_search rung only when it won't.
    if (_explicit_web_research_requested(message)
            and not keyless_public_page
            and (plan is None or not plan.use_tool
                 or (plan.service or "") not in ("web_search", "web_fetch"))):
        plan = await _escalate_declined_web_research(
            llm_service, plan, connected, catalog, history, message)
        if plan is not None:
            plan_meta.update(source="web_escalation", recovered=True)
    # SOURCE-ASK FLOOR (pristine-J2 false-search finding, 2026-10-12):
    # a SEEK-SHAPED request whose accepted interpretation names
    # consultable SOURCES must end in a tool that can actually serve one
    # of them — whether the proposal declined, failed, or routed to a
    # service that cannot read the named kind ("Search my documents …"
    # planned NOTHING, the turn ran zero lookups, and the reply narrated
    # searches that never happened). The interpretation is the decision
    # layer's own (core.turn_decision) — composed, not re-interpreted.
    # One bounded corrective pass with the violated contract named;
    # then the deterministic rung; multiple valid strategies all count.
    #
    # ACCEPTED-REQUIREMENT AUTHORITY (L3 repair, 2026-10-18): when the
    # caller carries the accepted request's evidence requirement, ITS
    # source kinds and obligation drive this floor — the message is not
    # re-interpreted beside the decision that was already accepted
    # (F-R1: the derived kinds matched, but the proposal's contract did
    # not, and eligibility treated a recollection lane as able to serve
    # a document-evidence obligation). ``None`` keeps the message-derived
    # read for callers without an accepted decision — never "no
    # requirement". A required obligation with no recorded kinds falls
    # back to the message's own source nouns (best available signal), and
    # a requirement that carries no obligation does not conjure one.
    _authority = _required_read_authority(evidence_requirement, message)
    _ask_kinds = _authority["kinds"]
    _source_evidence_required = _authority["required"]
    _floor_fires = bool(
        _authority["fires"] and not _authority["ambiguous"])
    try:
        if _floor_fires:
            _candidates = eligible_read_capabilities(
                evidence_requirement, connected, message)
            _already_served = bool(
                plan is not None and plan.use_tool
                and (plan.service or "") in _candidates)
            if _candidates and not _already_served:
                _planned_desc = (
                    f"plans {plan.service!r}, which cannot serve them"
                    if plan is not None and plan.use_tool
                    else "declined tool use entirely")
                defect = (
                    "the request asks to consult a SOURCE the turn must "
                    f"actually read (kinds: {_ask_kinds}), but the plan "
                    f"{_planned_desc}. Registered services that can serve "
                    f"this ask: {_candidates}. Re-plan as a search on one "
                    "of those services, with the request's subject terms "
                    "as the query.")
                _repaired = None
                # Do not spend a second optional call after the first
                # already exhausted its bounded budget: enforcement below
                # is deterministic and must remain reachable.
                if not _planning_timed_out:
                    _repaired = await _repair_plan_via_llm(
                        llm_service, defect, connected, catalog, history,
                        message, canvas)
                if _repaired and _repaired.use_tool and (
                        _repaired.service or "") in _candidates:
                    logger.info(
                        "tool planner: source-ask repair -> "
                        f"{_repaired.service}.{_repaired.intent}")
                    plan = _repaired
                    plan_meta.update(source="source_ask_repair",
                                     recovered=True)
                else:
                    _unique = _unique_required_read_service(
                        _candidates, _ask_kinds)
                    if _unique:
                        if plan is None:
                            plan = ToolPlan()
                        plan.use_tool = True
                        plan.service = _unique
                        plan.intent = "search"
                        plan.query = _required_read_query(
                            evidence_requirement, message)
                        plan.reason = (
                            "source-ask floor: the request names sources "
                            f"{_ask_kinds} and must end in an executed "
                            "search of one")
                        logger.info(
                            "tool planner: source-ask floor -> "
                            f"{plan.service}.search query={plan.query!r}")
                        plan_meta.update(source="source_ask_floor",
                                         recovered=True)
                    else:
                        # The existing disambiguation policy: several
                        # equally plausible lanes are not resolved by
                        # picking the first. Leave the obligation open.
                        logger.info(
                            "tool planner: source-ask floor left "
                            "unresolved — multiple plausible capabilities "
                            "%s for kinds %s", _candidates, _ask_kinds)
                        if (plan is not None and plan.use_tool
                                and (plan.service or "") not in _candidates):
                            logger.info(
                                "tool planner: declining ineligible "
                                "proposal %r rather than executing it "
                                "against an ambiguous source set",
                                plan.service)
                            plan = None
    except Exception as _floor_err:  # noqa: BLE001 — floor must not gate
        logger.debug(f"source-ask floor skipped: {_floor_err}")
    # DETERMINISTIC REQUIRED-READ ENFORCEMENT (2026-10-19): the accepted
    # requirement is not optional. This runs AFTER the bounded optional
    # planning and the source-ask floor, so it is reachable on proposal
    # timeout, provider failure, decline, and wrong-service proposals. It
    # only plans; the existing dispatcher executes and stamps the receipt.
    _enforced = enforce_required_read(
        plan,
        evidence_requirement=evidence_requirement,
        connected=connected,
        message=message,
    )
    if _enforced is not plan:
        plan = _enforced
        if plan is not None:
            _meta = getattr(plan, "_result_meta", None)
            if isinstance(_meta, dict) and _meta.get("planning"):
                plan_meta.update(
                    source=str(_meta["planning"].get("source")
                               or "required_read_floor"),
                    recovered=True)
    if plan is None:
        plan = _apply_explicit_single_public_page_scope(None, message)
        if plan is None:
            return None
    if plan.use_tool:
        platform_services = (
            _available_platform_services(message)
            if keyless_public_page else _available_platform_services()
        )
        allowed = set(connected) | set(platform_services)
        if not plan.service or plan.service not in allowed:
            # Planner models emit service names in loose forms ("Zoho CRM",
            # "zoho-inventory") — normalize separators/case against the
            # allowed set before treating the plan as invalid. Mechanical
            # aliasing of the LLM's own choice, not a routing decision.
            if plan.service:
                normalized = re.sub(r"[^a-z0-9]", "", plan.service.lower())
                alias = {re.sub(r"[^a-z0-9]", "", s): s for s in allowed}
                candidate = alias.get(normalized)
                if candidate and candidate != plan.service:
                    logger.info(
                        f"tool planner: normalized service "
                        f"{plan.service!r} -> {candidate!r}")
                    plan.service = candidate
        if not plan.service or plan.service not in allowed:
            # Free planner models occasionally emit use_tool=true with a
            # null/unknown service ("try again", vague messages). Routing
            # stays with the LLM: one corrective structured pass that sees
            # the catalog, the conversation and the specific defect, instead
            # of pattern-matching the message's nouns — the words that
            # justify a route ("the file", "try again") don't reliably name
            # the service, and only the model sees the context that does
            # (live 2026-09-03: "check consolidated price list file"
            # pattern-routed to the recently-used mailbox).
            defect = ("no service was named" if not plan.service
                      else f"service {plan.service!r} is not in the available list")
            repaired = await _repair_plan_via_llm(
                llm_service, defect, connected, catalog, history, message, canvas)
            if (repaired and repaired.use_tool
                    and repaired.service in allowed):
                logger.info(
                    f"tool planner: LLM repair -> "
                    f"{repaired.service}.{repaired.intent}")
                plan = repaired
                plan_meta.update(source="service_repair", recovered=True)
            elif repaired is not None and not repaired.use_tool:
                # The repair pass looked at the context and concluded no
                # tool can help. This is a LEGITIMATE TYPED decline
                # (use_tool=false), distinct from a transport/parse None;
                # callers can audit it instead of treating it as failure.
                logger.info("tool planner: LLM repair declined tool use")
                return repaired
        if not plan.service or plan.service not in allowed:
            if plan.service is None and "memory" in allowed:
                # Terminal rung after BOTH passes failed to name a service:
                # memory is always available and searches the workspace's
                # OWN ingested data. A constant default, not a content-based
                # guess — the ingested-store supplement on every other leg
                # makes this the safest place to land.
                logger.info(
                    "tool planner: both passes failed — defaulting to "
                    "always-available memory search")
                plan.service = "memory"
                plan.intent = "search"
                plan_meta.update(source="memory_rung", recovered=True)
                if not (plan.query or "").strip():
                    plan.query = message[:120]
            else:
                logger.info(f"tool planner: service not connected ({plan.service!r}): {plan.reason[:80]}")
                return None
        allowed_intents = {"search", "list"}
        if plan.service == "datasets":
            allowed_intents.add("ask")  # NL→SQL over allowlisted app tables
            allowed_intents.add("find_all")  # Excel-style Find All over cells
            # which OTHER cataloged documents carry given item codes —
            # the attachment-derivation capability the trained agent
            # uses for the not-found escalation policy (the POLICY is a
            # taught lesson; this is only the tool)
            allowed_intents.add("value_trace")
            # taught-pricing calculator: deterministic arithmetic
            # over evidence-backed inputs (round 67)
            allowed_intents.add("calculate")
        if plan.service in _STORAGE_SERVICES or plan.service == "outlook":
            allowed_intents.add("read")
        # `ingest` (pull content that is NOT in memory yet from the
        # integration) is valid for EVERY connected integration — the platform
        # web tools and the local memory/dataset stores have no upstream.
        if plan.service not in _INGEST_EXCLUDED_SERVICES:
            allowed_intents.add("ingest")
        if plan.intent not in allowed_intents:
            plan.intent = "search"
        if not (plan.query or "").strip():
            plan.query = message[:120]
        # PROVENANCE FLOOR (the obedience rung, mirrors the explicit-
        # web-research floor): a QUOTE-LOOKUP message whose quoted wording
        # verifiably lives in the ingested mail must not be planned into a
        # live record app — the artifact is a stored message. One repair
        # pass with the provenance fact; only if the model still insists
        # on the record app does the deterministic memory rung fire.
        # Narrow by construction: no provenance match, or no quote-lookup
        # shape ("is WG-350DSAV in stock?" — a genuine stock question —
        # matches neither condition), and the plan passes untouched.
        if (
            provenance
            and "INGESTED MAIL contains" in provenance
            and _quote_lookup_shape(message)
            and plan.service
            and plan.service not in _LOCAL_STORE_SERVICES
        ):
            defect = (
                "the user's message quotes content that verifiably lives in "
                "the workspace's ingested mail (the PROVENANCE block names "
                "the messages). A quoted line is a stored MESSAGE the "
                f"workspace received — not a {plan.service} record. Re-plan "
                "as a memory (or outlook) search whose query is the quoted "
                "line's distinctive terms."
            )
            repaired = await _repair_plan_via_llm(
                llm_service, defect, connected, catalog, history, message)
            if repaired and repaired.use_tool and (
                    not repaired.service
                    or repaired.service in _LOCAL_STORE_SERVICES):
                logger.info(
                    f"tool planner: provenance repair -> "
                    f"{repaired.service}.{repaired.intent}")
                plan = repaired
                plan_meta.update(source="provenance_repair", recovered=True)
            else:
                terms = (
                    _quoted_content_phrases(message)
                    or _distinctive_figure_phrases(message)
                )
                logger.info(
                    "tool planner: provenance floor -> memory.search "
                    f"(planned {plan.service!r} for a quoted-mail lookup)")
                plan.service, plan.intent = "memory", "search"
                plan.query = (terms[0] if terms else message[:120])
                plan.reason = "provenance floor: quoted wording lives in ingested mail"
                plan_meta.update(source="provenance_floor", recovered=True)

        # REQUEST-RELEVANCE FLOOR (RCA 2026-09-17 finding 2, the replan
        # arm). Runs BEFORE execution, upstream of the consumption-side
        # off-request gates (chat_orchestrator / chat_canvas_editor both
        # decline an off-target plan via core.plan_relevance): a plan whose
        # query shares nothing with the current request is answering an
        # older ask — on the scorecard turn the planner planned
        # `outlook.search 'PRICE VIPUL price list attachment'` for "search
        # for this one: reliability score 0.87 from the vendor scorecard
        # workbook". Decline alone leaves an honestly-failed turn; ONE
        # corrective pass here can re-target the lookup at the current ask
        # instead. The latency objection does not apply: this fires only
        # where the consumption gate would have thrown the execution away,
        # and the repair replaces that wasted lookup. "unknown" (fail-open:
        # empty query, or the verdict module absent) never gates — and
        # neither does a PROVENANCE-VERIFIED QUOTE LOOKUP: when the quoted
        # wording verifiably lives in the ingested mail, the plan's query is
        # legitimately the thread SUBJECT ("FW: RFQ - Foot shear") while the
        # message is the pasted BODY — zero token overlap is expected there,
        # and the provenance floor just routed this plan on verified store
        # evidence, which is strictly stronger than token overlap (the
        # provenance-floor tests pin exactly this shape).
        _prov_quote_lookup = bool(
            provenance
            and "INGESTED MAIL contains" in provenance
            and _quote_lookup_shape(message))
        # The canvas target rides along on every relevance judgment below:
        # an edit turn's evidence query names the CANVAS's subject (the
        # products in the open draft), which shares zero words with the
        # instruction ("update with actual prices in the email") — live
        # 2026-09-23, canvas 0e4defa5: the CORRECT mailbox query was
        # replanned, then declined by both consumption gates.
        _canvas_topic = (
            canvas_topic_text(canvas) if allow_canvas_target else ""
        )
        if not _prov_quote_lookup and _plan_relevance_verdict(
                plan.query or "", message, history,
                extra_topic=_canvas_topic) == "irrelevant":
            defect = (
                "the planned query answers an EARLIER request, not the "
                f"current one: query {plan.query!r} names nothing the "
                "current message names. Re-plan for the CURRENT request "
                f"only — its text: {message[:200]}"
            )
            repaired = await _repair_plan_via_llm(
                llm_service, defect, connected, catalog, history, message,
                canvas=canvas)
            if (repaired and repaired.use_tool
                    and repaired.service in allowed
                    and _plan_relevance_verdict(
                        repaired.query or "", message,
                        history, extra_topic=_canvas_topic) == "relevant"):
                logger.info(
                    "tool planner: relevance repair -> "
                    f"{repaired.service}.{repaired.intent} "
                    f"query={repaired.query!r}")
                plan = repaired
                plan_meta.update(source="relevance_repair", recovered=True)
            elif repaired is not None and not repaired.use_tool:
                # The corrective pass looked at the CURRENT request and
                # concluded no tool can help. Preserve the typed decline
                # (use_tool=false) instead of conflating it with a failed
                # transport.
                logger.info(
                    "tool planner: relevance repair declined tool use")
                return repaired
            # Otherwise (repair failed or still off-target) keep the
            # original plan: the consumption-side off-request gate then
            # declines its execution, so the stale result cannot be
            # presented as this turn's answer.

        # STAMP (R4, 2026-09-17): the verdict of record for the FINAL plan,
        # computed once at acceptance. The provenance-verified quote lookup
        # above is exempt from the replan because its query is legitimately
        # the thread SUBJECT against a pasted BODY — zero lexical overlap by
        # construction — so its stamp is that exemption, NOT the raw
        # "irrelevant" a downstream recompute would produce (the R4 leftover
        # recorded in cd0640d33: "FW: RFQ - Foot shear" vs a pasted
        # "$ 5,350.00" body). Downstream gates honor the stamp; a plan that
        # never reaches this point carries None and consumers fall back to
        # the raw verdict.
        if _prov_quote_lookup:
            plan.relevance_verdict = "relevant"
            plan.relevance_basis = "provenance-quote"
        else:
            plan.relevance_verdict, plan.relevance_basis = (
                _plan_relevance_basis(plan.query or "", message, history,
                                      extra_topic=_canvas_topic))
    # CALCULATION OVERRIDE (round 74): an EXPLICIT calculation ask is
    # planned as datasets.calculate REGARDLESS of the structured parse —
    # history holding a similar reply must never downgrade a computation
    # into a search (live: a repeated workbook ask was planned as
    # datasets.search/value_trace and narrated the old answer). The
    # engine is deterministic; the lane asks or computes.
    try:
        from core.pricing_calculation import (
            message_requires_calculation as _msg_calc,
        )

        if message and _msg_calc(message) and (
                not plan or plan.service != "datasets"
                or plan.intent != "calculate"):
            plan = ToolPlan(
                use_tool=True, service="datasets", intent="calculate",
                query=message[:400],
                reason=("explicit calculation ask — forced over the "
                        "structured parse so the engine runs (history "
                        "must not impersonate a computation)"))
            plan_meta.update(source="calculation_override",
                             recovered=True)
    except Exception:  # noqa: BLE001 — the override is additive
        pass

    # Keyless approved-page mode: gate AFTER every repair/floor so the final
    # query is exactly the requested approved URL; invented URLs are rejected.
    plan = _gate_approved_public_page_plan(plan, message)
    # Explicit single-page-only reads are constrained last, after every repair,
    # floor, calculation override and keyless gate: exact web_fetch when the
    # URL/provider is already allowed, otherwise an honest typed decline.
    plan = _apply_explicit_single_public_page_scope(plan, message)
    if plan is None:
        return None

    # PLANNING PROVENANCE: the meta rides the plan object to the execution
    # seam (never parsed from logs). setdefault: an executor may have
    # already stamped _result_meta for its own purposes.
    try:
        _meta = getattr(plan, "_result_meta", None)
        if not isinstance(_meta, dict):
            _meta = {}
            plan._result_meta = _meta
        _meta.setdefault("planning", plan_meta)
    except Exception:  # noqa: BLE001 — provenance must not break the plan
        pass
    return plan


def _current_message_text(context: Optional[Dict[str, Any]]) -> str:
    """The user's current message. The explicit context ``message`` when the
    caller threaded it — both executor entry points build the context BEFORE
    this turn lands in any history (session history is written after the
    response), so the tail alone cannot see the current ask. Otherwise the
    most recent user entry from the history tail: role-shaped hydrated
    entries, or session-shaped ``{message, response}`` entries via the
    message side only — the response is the assistant's echo (same rule as
    _latest_user_figure_phrases). Empty when nothing is available."""
    ctx = context or {}
    msg = str(ctx.get("message") or "").strip()
    if msg:
        return msg
    for entry in reversed(ctx.get("history") or []):
        if not isinstance(entry, dict):
            continue
        role = str(entry.get("role") or "").lower()
        if role and role != "user":
            continue
        if role == "user":
            return _entry_text(entry)
        if "message" in entry:
            return str(entry.get("message") or "")
    return ""


def _entry_text(entry: Any) -> str:
    """All string content of a history entry, whatever its shape — session
    history, planner history and hydrated turns don't share one schema."""
    if isinstance(entry, dict):
        return " ".join(
            str(v) for v in entry.values() if isinstance(v, (str, int, float))
        )
    return str(entry or "")


class _StorageQuery(BaseModel):
    """LLM-authored retrieval query for a storage-service leg."""
    query: str


_STORAGE_QUERY_SYSTEM = """You compose the retrieval query for one
file-storage lookup (search = find files by name; read = open a file and
extract the region a question is about).

Rules:
- Name the document (its name, type, or the phrase the user used for it)
  AND every identifying code — model, SKU, part, order or invoice number —
  EXACTLY as written anywhere in the conversation or open canvas, even when
  the user's latest message doesn't repeat it ("check the catalog file
  again and find the row" still means the code from earlier turns).
- Keep it to retrieval terms: no instructions, no full sentences.
- If the draft query already does this, return it unchanged."""


async def _rewrite_storage_query(
    llm_service: Any, query: str, intent: str,
    context: Optional[Dict[str, Any]],
) -> str:
    """LLM-authored storage query. The planner's query inherits the current
    message's wording and drops identifiers that live in earlier turns or
    the open canvas — a read excerpt then anchors on boilerplate and the
    row stays invisible (live 2026-09-04: three turns). Routing already
    belongs to the LLM; query AUTHORSHIP does too — pattern scans of the
    context kept mis-deciding what counts as an identifier. Bounded: on any
    failure the draft query passes through unchanged."""
    if llm_service is None:
        return query
    ctx = context or {}
    canvas = _entry_text(ctx.get("canvas") or {})[:1200]
    transcript = _history_transcript(
        ctx.get("history") or [], canvas or query)[:2000]
    prompt = (
        f"{_STORAGE_QUERY_SYSTEM}\n\n"
        f"Intent: {intent}\n"
        f"Draft query from the planner: {query!r}\n\n"
        f"Open canvas (may hold the identifiers):\n{canvas}\n\n"
        f"Recent conversation:\n{transcript}\n\n"
        "Return the query."
    )
    try:
        result = await asyncio.wait_for(
            _structured_with_fallback(
                llm_service,
                prompt=prompt,
                response_model=_StorageQuery,
                system_instruction="You return only the requested JSON object.",
            ),
            timeout=10,
        )
        rewritten = (getattr(result, "query", "") or "").strip()
        return rewritten or query
    except Exception as e:  # noqa: BLE001 — the draft query still works
        logger.warning(f"storage query rewrite skipped: {e}")
        return query


def _context_identifier_net(ctx: Dict[str, Any], query: str, limit: int = 2,
                            skip_pathlike: bool = False) -> List[str]:
    """Identifier tokens (model/SKU-shaped — _product_tokens) that the
    current message, recent history and open canvas carry but the draft
    query dropped. Shared by the storage and item-search query nets: small
    planner models drop codes that live in earlier turns (live 2026-09-04:
    the user named the exact keywords and the planner still sent
    'bandsaw' three turns running). Order-preserving, capped.
    ``skip_pathlike`` for LIVE item searches: URL-path 'identifiers' are
    never catalog codes (see _product_tokens) and can push the query past
    provider value caps; storage searches keep them — a URL IS searchable
    document text."""
    hay = " ".join(
        [_current_message_text(ctx)]
        + [_entry_text(m) for m in (ctx.get("history") or [])[-8:]]
        + [_entry_text(ctx.get("canvas") or {})]
    )
    return [
        t for t in _product_tokens(
            hay, min_len=6, skip_hexlike=True, skip_pathlike=skip_pathlike)
        if t.lower() not in (query or "").lower()
    ][:limit]


#: Bare years are not identifiers on their own.
_YEAR_RE = re.compile(r"(?:19|20)\d{2}")


def _mailbox_code_tokens(text: str, limit: int = 4) -> List[str]:
    """Codes a mailbox search should try, including the shapes the shared
    ``_product_tokens`` deliberately ignores.

    ``_product_tokens`` requires 5+ chars AND a letter, so it misses the codes
    this workspace actually files threads under: '52T' (3 chars) and '81020'
    (digits only, a Tennsmith order number). Live 2026-09-14 a question about
    the foot-shear list price could not reach a thread whose only identifiers
    were exactly those.

    Shape here: any token with at least one digit and at least one LETTER OR
    two digits ('52T', '81020', 'F-5216'), minimum two characters. Rejected:
    bare years, and digits-only tokens that are phone-shaped once separators
    are removed (the NANP screen `_is_phone_shaped` uses, which the figure
    tokenizer already relies on). Identity-shaped tokens are data-driven, so
    this does not need to know any product vocabulary."""
    out: List[str] = []
    seen: set = set()
    for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9_/-]*", text or ""):
        t = tok.strip("-_/")
        low = t.lower()
        if len(t) < 2 or low in seen:
            continue
        digits = sum(ch.isdigit() for ch in t)
        if not digits:
            continue
        if _YEAR_RE.fullmatch(t):
            continue
        stripped = re.sub(r"\D", "", t)
        if not re.search(r"[A-Za-z]", t) and len(stripped) in (10, 11):
            continue  # phone-shaped, not a code
        seen.add(low)
        out.append(t)
        if len(out) >= limit:
            break
    return out


def _code_boundary_hits(
    rows: List[Dict[str, Any]], tokens: List[str], limit: int = 3
) -> List[Dict[str, Any]]:
    """Comms rows containing a CODE token as a whole word.

    Live 2026-09-14: "check the email thread chandrakant forwarded to me about
    how list price was calculated for the foot shear" found nothing — the
    user's phrasing ("list price calculated") and the thread's wording
    ("cost", "$8,880", "52T", "81020") share almost no surface terms, and the
    thread's subject is "Re: Brake, Shear and Lock Former." The identifier
    ladder already solved this for storage/item searches; the mailbox lane had
    no equivalent, so a question asked in conceptual words could not reach a
    thread filed under catalogue codes.

    Index-built and boundary-anchored: alphanumeric runs are compared exactly
    against the token (so '81020' does not match inside '810200'), and a token
    matches a run either as written or with separators removed — the store
    holds both 'WG-350DSAV' and 'WG350DSAV' spellings of the same code.
    Newest-first; rows without an id are skipped (they cannot be cited)."""
    wanted = []
    for t in tokens or []:
        tok = str(t or "").strip().upper()
        # Two characters is enough for a code ('52T'); the CALLER decides what
        # is identifier-shaped (see _mailbox_code_tokens) — a second length
        # floor here silently dropped exactly the short codes this leg exists
        # for.
        if len(_canonical_fig_text(tok)) < 2:
            continue
        wanted.append((tok, tok.replace("-", "").replace(" ", "")))
    if not wanted:
        return []
    hits: List[Dict[str, Any]] = []
    for row in rows:
        blob = f"{row.get('subject') or ''} {row.get('content') or ''}".upper()
        runs = {
            r.replace("-", "").replace(" ", "")
            for r in re.findall(r"[A-Z0-9][A-Z0-9\- ]{2,}", blob)
        }
        runs |= set(re.findall(r"[A-Z0-9]+", blob))
        if any(plain in runs or raw in runs for raw, plain in wanted):
            hits.append(row)
    hits.sort(key=lambda r: str(r.get("timestamp") or ""), reverse=True)
    return hits[:limit]


async def _mailbox_code_lines(
    user_id, query: str, context: Optional[Dict[str, Any]], limit: int = 3
) -> List[str]:
    """Mailbox evidence for the CODES a turn is about, even when the user's
    words and the stored message share no terms.

    Two sources of tokens, both deterministic (no LLM, no embeddings):
    codes named in the query itself, plus codes the conversation/canvas
    carries that the query dropped — the classic "it refers to something
    named three turns ago" case. The scan runs off-loop; [] on anything."""
    try:
        codes = _mailbox_code_tokens(query or "", limit=4)
    except Exception:
        codes = []
    # Codes the CONVERSATION carries (the user rarely repeats them): scanned
    # with the same broader shape, because the shared identifier net requires
    # 5+ chars and misses '52T'/'81020' — the exact codes this workspace files
    # its foot-shear threads under.
    try:
        ctx_texts = [
            str((m or {}).get("message") or "")
            for m in ((context or {}).get("history") or [])[-6:]
            if isinstance(m, dict)
        ]
        ctx_texts.append(_entry_text((context or {}).get("canvas") or {}))
        codes += _mailbox_code_tokens(" ".join(ctx_texts), limit=3)
    except Exception:
        pass
    # De-dup, order-preserving, and drop codes already present in the query
    seen: set = set()
    ordered: List[str] = []
    for c in codes:
        lc = str(c).lower()
        if lc and lc not in seen:
            seen.add(lc)
            ordered.append(str(c))
    if not ordered:
        return []
    try:
        rows = await asyncio.to_thread(
            lambda: _code_boundary_hits(_comms_store_records(), ordered, limit=limit)
        )
    except Exception as e:  # noqa: BLE001
        logger.debug(f"mailbox code scan skipped: {e}")
        return []
    out: List[str] = []
    for i, row in enumerate(rows):
        if not row.get("id"):
            continue
        out.append(
            _ingested_line_from_row(
                row,
                with_body=i < _INGESTED_BODY_LINES,
                body_cap=(
                    _INGESTED_BODY_CAP_FULL if i < _INGESTED_FULL_LINES else None
                ),
            )
        )
    if out:
        logger.info(
            "mailbox code scan: %d line(s) for codes %s", len(out), ordered[:3]
        )
    return out


#: Words too generic to signal relevance when comparing a request to a
#: subject line (query verbs, articles, the meta-language of asking).
_RANK_STOPWORDS = frozenset({
    "email", "emails", "thread", "threads", "check", "find", "search", "show",
    "tell", "give", "need", "want", "about", "from", "that", "this", "with",
    "what", "when", "where", "which", "have", "has", "had", "does", "did",
    "list", "price", "prices", "cost", "quote", "quoted", "calculation",
    "calculated", "calculate", "forwarded", "forward", "sent", "send",
    "please", "could", "would", "should", "there", "their", "your", "yours",
    "mine", "ours", "into", "over", "under", "more", "most", "some", "any",
})


def _stem5(token: str) -> str:
    """Cheap 5-char prefix stem for term matching (2026-09-23): the exact-
    token intersection missed the quote thread for the query that described
    it — "machinery" vs subject "machines", "quotes" vs "quote",
    "requested" vs "request" all failed letter-exact matching and the
    thread ranked below generic newer mail from the same address. A 5-char
    prefix collapses those inflections without opening 4-letter noise
    ("weld" stays exact; "machi" would wrongly join "machine/machinist" —
    accepted: both are on-topic for a machinery quote search)."""
    return token[:5] if len(token) >= 5 else token


def _lexical_row_score(
    row: Dict[str, Any], q_stems: "frozenset[str]"
) -> int:
    """Field-weighted lexical overlap between one comms row and the query
    stems — the within-tier re-ranker (BM25-lite; the research-standard
    second stage for hybrid recall, minus the model dependency).

    Weights: SUBJECT x3 (the row's own headline), participants x2 (who it's
    addressed to/from), content x1 (quotes and signatures mention
    everything). Recency stays a separate, weaker key: a same-scored newer
    row still wins, but a thread whose subject actually MATCHES beats a
    newer thread that merely shares a participant (live 2026-09-22: the
    09-18 "Quote for requested machines" thread ranked below three newer
    "Re: Brennan Machinery" cold-call rows for the query "Chandrakant
    machinery alternatives" because tier-0 ties broke by timestamp)."""
    if not q_stems:
        return 0
    subj_stems = {
        _stem5(t)
        for t in re.findall(r"[a-z0-9]{4,}", str(row.get("subject") or "").lower())
    }
    part_stems = {
        _stem5(t)
        for t in re.findall(
            r"[a-z0-9]{4,}",
            (str(row.get("sender") or "") + " "
             + str(row.get("recipient") or "")).lower())
    }
    content_stems = {
        _stem5(t)
        for t in re.findall(r"[a-z0-9]{4,}", str(row.get("content") or "").lower())
    }
    return (
        3 * len(q_stems & subj_stems)
        + 2 * len(q_stems & part_stems)
        + len(q_stems & content_stems)
    )


def _rank_address_hits(
    rows: List[Dict[str, Any]],
    addr_l: str,
    limit: int = 4,
    query: str = "",
) -> List[Dict[str, Any]]:
    """Rank raw comms rows matching an address.

    Tiers, strongest first: (1) the row is a participant AND its SUBJECT
    shares a term with the user's request, (2) participant, (3) body-only
    mention. Newest first within a tier. Rows arrive in table (insertion)
    order, not relevance: with a thread's key messages ingested late, a
    first-N cap surfaced lead forms and internal chatter while the actual
    reply sat near the end of the table (live 2026-09-06: jschulz@blumetric.ca
    — Jacob's reply and the sent quote never made the cap).

    The subject-overlap tier is the 2026-09-14 fix: a NAMED participant
    resolves to one address, but that address holds hundreds of unrelated
    messages, so "newest N" returned the six latest while the thread the user
    described ("list price … foot shear") sat below the cap. A term the user
    used that the SUBJECT also uses is the cheapest reliable relevance signal
    — and subject-only, so a common word buried in a long quoted body cannot
    promote noise. Exact duplicate rows (re-ingested copies) collapse to one
    so they don't burn cap slots."""
    seen_keys = set()
    scored = []
    q_terms = {
        _stem5(t)
        for t in re.findall(r"[a-z0-9]{4,}", (query or "").lower())
        if t not in _RANK_STOPWORDS
    }
    for row in rows:
        sender = str(row.get("sender") or "")
        recipient = str(row.get("recipient") or "")
        subj = str(row.get("subject") or "")
        content = str(row.get("content") or "")
        ts = str(row.get("timestamp") or "")
        # Body prefix in the key: re-ingested copies can carry a re-stamped
        # timestamp (so (sender, recipient, subject, ts) misses them, live
        # 2026-09-06) but near-identical bodies. Distinct replies in one
        # thread differ in body well within the prefix.
        key = (sender, recipient, subj, content[:120])
        if key in seen_keys:
            continue
        # MATCH IN THE IDENTITY COLUMNS AND THE PLAIN BODY — the only places
        # the address is the message's own text. The stored ``metadata`` holds
        # the full original HTML (median 48 KB, max 35 MB/row) and lowercasing
        # it for every row was pure cost: measured on the live store, every
        # one of the 3,777 rows whose metadata contains the address ALSO
        # contains it in sender/recipient/content, so the clause changed no
        # result. ``content`` keeps quoted-body mentions (a reply that names
        # the person without being addressed to them), which the tagger
        # already scores below true participants.
        participant = addr_l in sender.lower() or addr_l in recipient.lower()
        if not participant and addr_l not in content.lower():
            continue
        seen_keys.add(key)
        subject_hit = bool(
            q_terms & {
                _stem5(t)
                for t in re.findall(r"[a-z0-9]{4,}", subj.lower())
            }
        )
        if participant and subject_hit:
            tier = 0
        elif participant and _mail_attachments_for(str(row.get("id") or "")):
            # A participant's message that CARRIES A FILE outranks their
            # newer attachment-less mail when the request is about the
            # forwarded artefact ("find the email the attachment came with",
            # "how was the price calculated" — the number lives in the
            # attached workbook). Live 2026-09-15: the Fw carrying
            # `PRICE VIPUL (6).xlsx` sat below four newer chandrakant threads.
            # Only consulted for participant rows, and the index is cached, so
            # this costs one dict lookup per row in the common case.
            tier = 0
        elif participant:
            tier = 1
        else:
            tier = 2
        scored.append((tier, -_lexical_row_score(row, q_terms), ts, row))
    # Three-key order: tier (subject/participant evidence), then the
    # lexical score WITHIN the tier (a thread whose subject matches the
    # query beats a newer participant thread that doesn't), then newest
    # (two stable sorts: ts descending first, then (tier, -lex) — the
    # stable sort preserves ts order inside equal (tier, lex)).
    scored.sort(key=lambda t: t[2], reverse=True)
    scored.sort(key=lambda t: (t[0], t[1]))
    return [t[3] for t in scored[:limit]]


# ---------------------------------------------------------------------------
# PROVENANCE MENU — which ingested store already CONTAINS the token the user
# quoted, resolved BEFORE the planner chooses a tool.
#
# Live 2026-09-14 (canvas a1a13834…): the user pasted a line out of a vendor
# email — "search for this one: $ 5,350.00 - 10 % in stock" — and the planner
# sent it to the inventory app, because "in stock" is the only phrase in the
# tool catalog that mentions stock. Nothing in the planner's inputs said the
# text CAME FROM a message the workspace already held: routing was decided
# from wording alone.
#
# The generalizable fix is provenance, not another keyword rule — the ingested
# store itself is proof of where a quoted token lives.
# ---------------------------------------------------------------------------


def _canon_keys(phrases: List[str]) -> List[str]:
    """Canonical digit keys for the matcher's pre-gate.

    The gate MUST be broader than the canonical pass or it silently drops real
    matches (measured: '5,350.00' vs '5.350,00' — canonicalized both are
    '535000', but neither decorated spelling appears in the other's raw text).
    So the gate compares CANONICALIZED text against the SAME canonical key the
    pass searches for: ``_canonical_fig_text('5,350.00') == '535000'`` and
    ``_canon_find`` looks for exactly that inside the canonicalized field.
    Broader-or-equal by construction."""
    out: List[str] = []
    for p in phrases or []:
        canon = _canonical_fig_text(p)
        if len(canon) >= 4 and canon not in out:
            out.append(canon)
    return out


def _probe_variants(phrases: List[str]) -> List[str]:
    """Decorated (raw-text) spellings of each phrase for the matcher's
    containment pre-gate: as written, dot-for-comma, comma-for-space, and
    fully stripped (the ungrouped form is what the canonical fallback matches
    inside a body rendering the digits without separators).

    Raw spellings only — NOT the canonical digit form, which is covered by
    ``_canon_keys`` and is deliberately kept separate so each probe can be
    reasoned about: these keys are what actually appears in a body."""
    out: List[str] = []
    for phrase in phrases or []:
        for cand in (
            phrase,
            phrase.replace(".", ","),
            phrase.replace(",", " "),
            phrase.replace(",", "").replace(" ", ""),
            _canonical_fig_text(phrase),
        ):
            c = cand.strip()
            if len(_canonical_fig_text(c)) >= 4 and c not in out:
                out.append(c)
    return out


def _token_probe_keys(tokens: List[str]) -> List[str]:
    """Keys that identify a token at any realistic rendering, WITHOUT the
    false-positive flood of a short digit run.

    A bare '350' (the longest digit group of '5,350.00') matched 462 of 7,149
    live messages — zip codes, tracking numbers, quantities — which is useless
    as provenance. The canonical digit string ('535000') is exact for the
    amount's digits but misses every grouped rendering, so the keys are the
    canonical form PLUS the token's decorated spellings:

        '5,350.00' -> {'535000', '5,350.00', '5.350,00', '5 350,00'}

    Measured on the live store: 6 messages in 0.03s (subject+content), versus
    462 for the digit-run key. Callers keep the exact matcher as the
    authority — these keys only decide where to look first."""
    keys: List[str] = []
    for token in tokens or []:
        canon = _canonical_fig_text(token)
        if len(canon) < 4:
            continue
        if canon not in keys:
            keys.append(canon)
        for decorated in (
            token,
            token.replace(".", ","),
            token.replace(",", " "),
            token.replace(",", "").replace(" ", ""),
        ):
            d = decorated.strip()
            if len(_canonical_fig_text(d)) >= 4 and d not in keys:
                keys.append(d)
    return keys


def _mail_contains_tokens(tokens: List[str]) -> List[Dict[str, Any]]:
    """Ingested-mail rows that VERIFIABLY contain the tokens.

    Two stages, cheapest first (measured live on 7,149 rows):

    1. CANDIDATES — the canonical digit string plus the token's decorated
       spellings against ``subject``/``content`` (0.03s). A bare digit run is
       deliberately NOT used: '350' matched 462 messages of unrelated noise.
    2. VERIFY — the same exact per-field matcher the evidence line uses
       (``_match_rows_by_figure_tokens``), so a loose substring can never be
       reported as provenance: '535000' is contained in '$53,500.00' but the
       matcher's digit-edge guard rejects it. Only rows in the candidate set
       are verified, so this stays in the low seconds.

    [] when no token is distinctive enough to check — the common case, free."""
    keys = _token_probe_keys(tokens)
    if not keys:
        return []
    try:
        rows = _comms_store_records()
    except Exception:
        return []
    candidates = []
    for row in rows:
        head = f"{row.get('subject') or ''}\n{row.get('content') or ''}"
        if any(k in head for k in keys):
            candidates.append(row)
    if not candidates:
        return []
    return _match_rows_by_figure_tokens(candidates, tokens, limit=50)


def _mail_evidence_summary(rows: List[Dict[str, Any]], limit: int = 2) -> str:
    """Compact who/when/what for the provenance line — identity, not content."""
    ordered = sorted(rows, key=lambda r: str(r.get("timestamp") or ""), reverse=True)
    bits = []
    for row in ordered[:limit]:
        who = str(row.get("sender") or "?")
        subj = str(row.get("subject") or "").strip()[:60]
        when = str(row.get("timestamp") or "")[:10]
        bits.append(f"{who}{(' — ' + subj) if subj else ''} ({when})")
    return "; ".join(bits)


# Quote-lookup shape: the user is asking WHERE a quoted line came from, not
# asking a question of a business app. Combined with verbatim provenance
# (the line lives in stored mail) this is the strongest possible routing
# signal — see _provenance_floor.
_QUOTE_LOOKUP_RE = re.compile(
    r"(?:search|look)\s+(?:for|up)\s+(?:this|that)\s+one\b"
    r"|find\s+(?:this|that|the\s+(?:email|message|quote|line|note))\b"
    r"|the\s+(?:email|message|quote|line|note)\s+that\s+said\b"
    r"|where\s+did\s+(?:this|that|it)\s+come\s+from\b"
    r"|who\s+(?:said|sent|quoted)\s+(?:this|that|it)\b"
    r"|the\s+(?:email|message|quote|line|note)\s+(?:that\s+)?said\b"
    r"|\bthis\s+one\b\s*[:\u2013-]",
    re.IGNORECASE,
)
_QUOTED_SPAN_RE = re.compile("[\"\u201c\u2018]([^\"\u201d\u2019]{8,140})[\"\u201d\u2019]")
_QUOTE_LEAD_RE = re.compile(
    r"^\s*(?:(?:search|look)\s+(?:for|up)\s+(?:this|that)\s+one"
    r"|find\s+(?:this|that|the\s+(?:email|message|quote|line|note))"
    r"|the\s+(?:email|message|quote|line|note)\s+that\s+said"
    r"|where\s+did\s+(?:this|that)\s+come\s+from"
    r"|who\s+(?:said|sent|quoted)\s+(?:this|that))"
    r"(?:\s+that\s+said)?"
    r"\s*[:\u2013-]\s*",
    re.IGNORECASE,
)


def _quote_lookup_shape(message: str) -> bool:
    """True when the message is a find-the-source ask about quoted content."""
    return bool(_QUOTE_LOOKUP_RE.search(message or ""))


def _quoted_content_phrases(message: str, limit: int = 2) -> List[str]:
    """The user's QUOTED wording — quoted spans and referent tails
    ("search for this one: <tail>"). Distinctive multi-word phrases for
    verbatim containment scans; single codes/amounts are the figure
    phrases' job. Empty when the message quotes nothing."""
    text = (message or "").strip()
    if not text:
        return []
    cands: List[str] = []
    for m in _QUOTED_SPAN_RE.finditer(text):
        cands.append(m.group(1))
    tail = _QUOTE_LEAD_RE.sub("", text, count=1)
    if tail and tail != text:
        cands.append(tail.split("\n")[0])
    out: List[str] = []
    for c in cands:
        norm = re.sub(r"\s+", " ", c).strip(" \"'\u201c\u201d,.:;!?")
        # multi-word only: one-word quotes are figures/codes territory
        if len(norm) >= 8 and " " in norm and norm.lower() not in (
                x.lower() for x in out):
            out.append(norm)
        if len(out) >= limit:
            break
    return out


def _mail_contains_phrases(phrases: List[str]) -> List[Dict[str, Any]]:
    """Ingested-mail rows whose subject+content contain a quoted phrase
    VERBATIM (case-insensitive). Same cheap two-column scan as the figure
    probe (0.07s over the live 7k-row store)."""
    needles: List[str] = []
    for phrase in phrases or []:
        norm = re.sub(r"\s+", " ", phrase or "").strip().strip("\"'\u201c\u201d,.:;!?").lower()
        if len(norm) >= 8 and " " in norm and norm not in needles:
            needles.append(norm)
    if not needles:
        return []
    try:
        rows = _comms_store_records()
    except Exception:
        return []
    hits: List[Dict[str, Any]] = []
    for row in rows:
        head = re.sub(
            r"\s+", " ",
            f"{row.get('subject') or ''}\n{row.get('content') or ''}",
        ).lower()
        if any(n in head for n in needles):
            hits.append(row)
    return hits


async def _provenance_menu(
    message: str,
    context: Optional[Dict[str, Any]] = None,
    budget_s: float = 4.0,
) -> str:
    """Which local stores CONTAIN the distinctive tokens of this message.

    Runs before the planner and is rendered into its prompt. Covers the two
    stores that hold answers for pasted values: the ingested mailbox (vendors'
    quotes, offers, terms) and the dataset catalog (spreadsheets). Bounded,
    best-effort, fault-isolated: on timeout or error the menu omits a line, so
    the planner behaves exactly as it did before this existed.

    The wording is deliberately HEDGED — absence here means "not found by this
    cheap check", never "not in the store"."""
    detected: List[str] = []
    try:
        detected.extend(_distinctive_figure_phrases(message))
    except Exception:
        pass
    if not detected:
        # A 'try again' turn usually names the token in a user turn just back.
        try:
            detected.extend(_latest_user_figure_phrases(context or {}))
        except Exception:
            pass
    quoted_phrases: List[str] = []
    try:
        quoted_phrases = _quoted_content_phrases(message)
    except Exception:
        quoted_phrases = []
    if not detected and not quoted_phrases:
        return ""
    lines: List[str] = []
    try:
        mail_rows = await asyncio.to_thread(_mail_contains_tokens, detected)
        if mail_rows:
            lines.append(
                f"- the workspace's INGESTED MAIL contains your quoted text "
                f"({len(mail_rows)} message(s): {_mail_evidence_summary(mail_rows)})"
                f" — this is a MESSAGE that was received"
            )
    except Exception as e:  # noqa: BLE001
        logger.debug(f"provenance mail check skipped: {e}")
    if quoted_phrases:
        # Non-figure quotes ("find the email that said: put 25 percent
        # only") — the figure probe keys on digit runs and misses them.
        try:
            phrase_rows = await asyncio.to_thread(
                _mail_contains_phrases, quoted_phrases)
            if phrase_rows:
                lines.append(
                    f"- the workspace's INGESTED MAIL contains your quoted "
                    f"wording ({len(phrase_rows)} message(s): "
                    f"{_mail_evidence_summary(phrase_rows)})"
                    f" — this is a MESSAGE that was received"
                )
        except Exception as e:  # noqa: BLE001
            logger.debug(f"provenance phrase mail check skipped: {e}")
    try:
        from core.sheet_dataset_service import (
            candidate_probe_tokens,
            search_all_datasets_sync,
            sheet_datasets_enabled,
        )

        probe_tokens = candidate_probe_tokens(detected)
        if sheet_datasets_enabled() and probe_tokens:
            result = await asyncio.wait_for(
                asyncio.to_thread(
                    search_all_datasets_sync,
                    " ".join(probe_tokens), None,
                    (context or {}).get("workspace_id"), 1, 200, [],
                    # the user's own words name the file; never history
                    [_current_message_text(context) or ""],
                ),
                timeout=budget_s,
            )
            hits = (result or {}).get("hits") or []
            matched = (result or {}).get("token")
            if hits and matched:
                files = {
                    str((h or {}).get("file") or (h or {}).get("source") or "?")
                    for h in hits
                }
                lines.append(
                    f"- the DATASET CATALOG (ingested spreadsheets) contains "
                    f"'{matched}' in {len(files)} file(s)"
                )
    except Exception as e:  # noqa: BLE001 — probe is best-effort
        logger.debug(f"provenance dataset check skipped: {e}")
    if not lines:
        return ""
    return (
        "PROVENANCE — resolved from the workspace's OWN ingested stores BEFORE "
        "you plan (tokens checked: " + ", ".join(f"'{t}'" for t in detected[:3]) + "):\n"
        + "\n".join(lines)
        + "\nA token found in the ingested mail is a MESSAGE the workspace "
        "already received: plan a mailbox/memory lookup for it, NOT an "
        "inventory/CRM/web lookup. (This check covers only the stores listed "
        "above; no line means 'not found by this check', never 'not ingested'.)"
    )


def _canonical_with_offsets(s: Any) -> Tuple[str, List[int]]:
    """Separator-insensitive canonical form of ``_canonical_fig_text`` plus
    the raw-string index of every canonical character — so a canonical match
    can be mapped back to a window of the ORIGINAL text (match regions must
    quote the body as stored, not the canonical mush)."""
    chars: List[str] = []
    offs: List[int] = []
    for idx, ch in enumerate(str(s or "").lower()):
        if ch.isalnum():
            chars.append(ch)
            offs.append(idx)
    return "".join(chars), offs


def _sep_canonical_with_offsets(s: Any) -> Tuple[str, List[int]]:
    """Lowercased text with every non-alphanum RUN collapsed to one '·'
    marker, plus the raw index each canonical char came from. Separator
    STRUCTURE survives: '5,350.00', '5.350,00' and '5 350,00' all become
    '5·350·00' (the grouping separators land in the same slots), while a
    longer amount '$53,500.00' becomes '53·500·00' and does NOT contain
    '5·350·00'."""
    chars: List[str] = []
    offs: List[int] = []
    run_start = -1
    for idx, ch in enumerate(str(s or "").lower()):
        if ch.isalnum():
            if run_start >= 0:
                chars.append("·")
                offs.append(run_start)
                run_start = -1
            chars.append(ch)
            offs.append(idx)
        elif run_start < 0:
            run_start = idx
    return "".join(chars), offs


def _canon_find(hay: str, tok: str) -> int:
    """First digit-edge-anchored occurrence of canonical ``tok`` in
    canonical ``hay`` (-1 when absent). Plain containment lets '5,350.00'
    match inside '$53,500.00' — a longer amount for a different machine
    (measured live 2026-09-13: the July Seguin thread's $53,500 10' shear
    quote matched the Aug '$ 5,350.00' query and took a full-body slot).
    Only DIGIT edges are anchored — but note the stripped form also erases
    the gap between two adjacent numbers ('5,350.00 – 10%' → '535000010'),
    which is why callers try the separator-preserving form FIRST."""
    if len(tok) < 4:
        return -1
    m = re.search(rf"(?<![0-9]){re.escape(tok)}(?![0-9])", hay)
    return m.start() if m else -1


def _fig_occurrence(text: str, phrase: str) -> int:
    """Raw index of the first convincing occurrence of a figure ``phrase``
    in ``text``; -1 when absent. Separator-structure match first (locale
    variants align; longer amounts don't contain the token), then the
    digit-stripped fallback with digit-edge guards (catches ungrouped
    renders like '5350.00' without re-admitting the '$53,500.00' prefix
    collision)."""
    if not phrase:
        return -1
    sep, sep_offs = _sep_canonical_with_offsets(text)
    tok_sep, _ = _sep_canonical_with_offsets(phrase)
    if tok_sep:
        i = sep.find(tok_sep)
        if i >= 0 and sep_offs:
            return sep_offs[i]
    dig, dig_offs = _canonical_with_offsets(text)
    j = _canon_find(dig, _canonical_fig_text(phrase))
    if j >= 0 and dig_offs:
        return dig_offs[j]
    return -1


def _first_visible_anchor(text: str, anchors: List[str]) -> Optional[str]:
    """The first anchor with a convincing occurrence in ``text`` — the check
    that decides whether a rendered line already shows the evidence."""
    for a in anchors or []:
        if _fig_occurrence(text, a) >= 0:
            return a
    return None


def _fig_match_window(
    body: str, anchors: List[str], before: int = 120, after: int = 320
) -> Optional[Tuple[str, str]]:
    """(anchor, window) around the FIRST convincing occurrence of any anchor
    in ``body``, quoted from the raw text. None when no anchor matches —
    the caller then shows the line unchanged."""
    for a in anchors or []:
        raw = _fig_occurrence(body, a)
        if raw < 0:
            continue
        window = re.sub(
            r"\s+", " ", str(body[max(0, raw - before):raw + after]).strip()
        )
        return a, window
    return None


#: message_id -> [(file_name, doc_id)] for attachments ingested from mail.
_MAIL_ATTACHMENTS: Dict[str, Any] = {}
_MAIL_ATTACHMENTS_TTL_S = float(
    os.getenv("ATOM_MAIL_ATTACHMENTS_TTL_S", "120") or 120
)


def _comms_attachment_names(row: Dict[str, Any]) -> List[str]:
    """Every attachment name known for a stored message, from BOTH sources.

    The ``attachments`` column and the ingestion ledger disagree in the wild,
    and neither is complete:

    * the ingestion ledger (``ingested_documents``, keyed
      ``<message_id>:<attachment_id>``) records what was actually INGESTED —
      i.e. what an agent can open and read — and it is the only source that
      carries the file for the F-5216 forward;
    * the ``attachments`` column is the integration's own report of the message
      envelope, which ingestion itself sometimes leaves empty (the same forward
      stores ``'[]'`` while its workbook sits ingested behind it).

    Taking the union means a file is never invisible merely because one side
    failed to write it, and a file is never offered if nothing can open it
    (the ledger wins for the ``open:`` path). Integration-independent: both
    sources exist for every comms row, not just mail.
    """
    names = list(_attachment_names(row.get("attachments")))
    for fname, _doc_id in _mail_attachments_for(str(row.get("id") or ""), limit=8):
        if fname not in names:
            names.append(fname)
    return names


def _comms_attachment_text(row: Dict[str, Any]) -> str:
    """Everything a stored message's ATTACHMENTS say, as searchable text.

    Domain- and integration-independent: any comms row from any source
    (outlook/gmail/teams/whatsapp/synced records) that carries attachments —
    in its own column or in the ingestion ledger — contributes its file names
    here, and any caller can treat the result exactly like the subject or body.

    Why this exists: a file name is often the ONLY place an identifier appears.
    Chandrakant's 9/11 4:07 PM forward to the owner (live 2026-09-15) mentions
    "F-5216" nowhere in its text — its subject is "Fw: RFQ - Foot shear" and its
    body says "Please check - row - 235". The model code lives in the attached
    workbook `PRICE VIPUL (6).xlsx`, whose row 235 derives the $7,519 list
    price. Every text-only leg was therefore blind to the one message that
    answers the question, and the user had to ask for the attachment by name.

    Returns the names AND their identifier-ish tokens (a code, model number,
    amount or date inside a file name is what a query actually matches), deduped
    and order-stable. Empty string when the row has no attachments.
    """
    names = _comms_attachment_names(row)
    if not names:
        return ""
    parts: List[str] = []
    for name in names:
        parts.append(name)
        stem = name.rsplit(".", 1)[0] if "." in name else name
        for tok in _attachment_token_splitter(stem):
            if tok and tok not in parts:
                parts.append(tok)
    return " ".join(parts)


def _attachment_token_splitter(stem: str) -> List[str]:
    """Identifier-shaped tokens inside a file name stem.

    Splits on the separators file names actually use (space, underscore, dash,
    dot, brackets) and keeps tokens that carry a digit or a code-like shape —
    "F-5216" -> F-5216, "5216"; "PRICE VIPUL (6)" -> VIPUL, 6. Deliberately
    generic: no domain vocabulary, no per-business rules."""
    out: List[str] = []
    for chunk in re.split(r"[^0-9A-Za-z]+", stem or ""):
        if not chunk:
            continue
        if any(ch.isdigit() for ch in chunk) or len(chunk) > 2:
            out.append(chunk)
    # A hyphenated code is also useful as one token ("F-5216").
    for m in re.finditer(r"\b[A-Za-z]{1,4}-\d{2,}\b", stem or ""):
        if m.group(0) not in out:
            out.append(m.group(0))
    return out


def _mail_attachment_reverse_index() -> Dict[str, List[tuple]]:
    """``file_name -> [(message_id, doc_id)]`` — the OTHER direction of the
    attachment join.

    A user asks about a file and wants the mail that carried it, or asks about a
    thread and wants the file: the same join, read from either end. Built from
    the same TTL-cached ledger query as ``_mail_attachment_index`` so the two
    directions can never disagree (a fix to one is a fix to both). Integration-
    independent: any comms row whose ``external_id`` follows
    ``<message_id>:<attachment_id>`` participates, not just Outlook."""
    rows = []
    for msg_id, pairs in _mail_attachment_index().items():
        for fname, doc_id in pairs:
            rows.append((fname, msg_id, doc_id))
    reverse: Dict[str, List[tuple]] = {}
    for fname, msg_id, doc_id in rows:
        reverse.setdefault(fname, []).append((msg_id, doc_id))
    return reverse


#: Tokens that say what FORMAT a file is, not WHICH file it is. They must never
#: count as shared evidence — without this, "any two spreadsheets" match each
#: other on "xlsx" and the file→message join degenerates into "all of them".
_FORMAT_TOKENS = {
    "pdf", "doc", "docx", "xls", "xlsx", "xlsm", "csv", "tsv", "ppt", "pptx",
    "txt", "rtf", "msg", "eml", "zip", "rar", "png", "jpg", "jpeg", "gif",
    "tif", "tiff", "bmp", "svg", "heic", "webp", "json", "xml", "html", "htm",
    "copy", "final", "draft", "version", "rev", "file", "document", "sheet",
    "scan", "img", "image", "photo", "attachment",
}


def _file_name_tokens(name: str) -> set:
    """Distinctive tokens of a file name, for tolerant file→file matching.

    Ingestion and the dataset catalog often disagree about the exact name of the
    same artifact ("PRICE VIPUL (6).xlsx" vs a catalog entry's own label), so
    equality is too strict. Tokens are alphanumeric runs of 3+ chars, lowercased,
    with FORMAT/version words removed (see ``_FORMAT_TOKENS``) so two unrelated
    files of the same type cannot match on the type alone.
    Generic: no domain or business vocabulary."""
    import re as _re

    return {
        t.lower()
        for t in _re.split(r"[^0-9A-Za-z]+", str(name or ""))
        if len(t) >= 3 and t.lower() not in _FORMAT_TOKENS
    }


def _messages_carrying_file(
    file_name: str, query: str = "", limit: int = 2,
    user_id: Optional[str] = None,
) -> List[str]:
    """Rendered lines for the message(s) that carried ``file_name``.

    Closes the loop a pure text search cannot: the identifier may live in the
    FILE, not in any message text (live 2026-09-15 — "F-5216" appears in neither
    the forward's body nor its workbook, whose row 235 reads ``F-52"x16G``, so no
    token leg could join the code to the thread that carried the workbook).
    Starting from the file the dataset/document lane DID find and walking back to
    its carrying message is the join that survives that mismatch.

    Best-effort: [] when no message carries the file."""
    if not file_name:
        return []
    target = _file_name_tokens(file_name)
    if not target:
        return []
    _reverse = _mail_attachment_reverse_index()
    # Rank by how INFORMATIVE the shared tokens are, not by dict order. Asked
    # "which emails carried the PRICE VIPUL price list", the query's tokens are
    # {price, vipul, list}; every vendor price list shares {price, list}, and
    # iteration order put two of them first, so the real carrier — the only
    # name sharing "vipul", the decisive token — was cut by `limit` and the
    # reply said no such email existed (measured 2026-09-16, acceptance case 2).
    # A token appearing in ONE attachment name discriminates; one appearing in
    # fifty does not, so weight each shared token by 1/df.
    _df: Dict[str, int] = {}
    for _name in _reverse:
        for _tok in _file_name_tokens(_name):
            _df[_tok] = _df.get(_tok, 0) + 1
    matches: List[tuple] = []
    for known_name, carriers in _reverse.items():
        known = _file_name_tokens(known_name)
        if not known:
            continue
        overlap = target & known
        # TWO shared tokens, not one. Measured against the 400 real attachment
        # names in this store: allowing a single shared token -- even a 5-char
        # one like "price" -- matched four UNRELATED price lists for the
        # "PRICE VIPUL (6).xlsx" query, so the join would have annotated the
        # answer with other vendors' files. Two tokens kept every legitimate
        # drift case ("PRICE VIPUL (6).xlsx" vs "PRICE VIPUL.xlsx") and rejected
        # all four. Tolerance must not exceed what the evidence supports.
        if len(overlap) >= 2:
            _score = sum(1.0 / max(1, _df.get(t, 1)) for t in overlap)
            for carrier in carriers:
                matches.append((_score, known_name, carrier[0], carrier[1]))
    if not matches:
        return []
    # Most-informative overlap first; name as a stable tie-break.
    matches.sort(key=lambda m: (-m[0], m[1]))
    by_id = {str(r.get("id") or ""): r for r in _comms_store_records()}
    out: List[str] = []
    seen_ids = set()
    for _score, known_name, msg_id, doc_id in matches:
        if msg_id in seen_ids:
            continue
        row = by_id.get(msg_id)
        if row is None:
            continue
        seen_ids.add(msg_id)
        # DIRECTION, STATED — never left for the reader to infer. Asked "which
        # emails did WE SEND that carried X", the reply described the carrier as
        # "an inbound email from chandrakant to me"; the acceptance criterion
        # derives direction from the addresses and read the same message as
        # sent by this mailbox, so the two disagreed about a fact the evidence
        # never stated (measured 2026-09-16). An INTERNAL message (both ends on
        # one domain) is neither an inbound customer mail nor a send to a
        # counterparty, and saying so removes the ambiguity instead of picking
        # a side.
        # DIRECTION, both dimensions, stated (see _mail_direction). Domain
        # equality is the ORGANIZATIONAL relationship; sent-vs-received comes
        # from the mailbox identity. Collapsing the two is what left an internal
        # forwarded attachment with no answer to "did we send it".
        _direction = _mail_direction(
            str(row.get("sender") or row.get("from") or ""),
            str(row.get("recipient") or row.get("to") or ""),
            user_id,
        )
        out.append(
            _ingested_line_from_row(
                row, with_body=False, anchors=[], body_cap=None
            )
            + f" | CARRIED THE FILE: {known_name}"
            + (f" (open: knowledge/documents/{doc_id}/content.lines)" if doc_id else "")
            + _direction
        )
        if len(out) >= limit:
            break
    return out


def _doc_to_message_index() -> Dict[str, tuple]:
    """``doc_id -> (message_id, file_name)`` for every ingested attachment.

    Built from the SAME cached ledger query as the other two directions, so all
    three views of the attachment relation are one fact."""
    out: Dict[str, tuple] = {}
    for msg_id, pairs in _mail_attachment_index().items():
        for fname, doc_id in pairs:
            if doc_id:
                out[str(doc_id)] = (str(msg_id), str(fname))
    return out


#: user_id -> (monotonic_ts, own addresses) for mail-direction resolution.
_OWN_ADDRESSES_CACHE: Dict[str, Any] = {}
_OWN_ADDRESSES_TTL_S = 60.0


def _own_addresses(user_id: Optional[str]) -> List[str]:
    """The mailbox identity's OWN addresses (lowercased), [] when unknown.

    Direction must be decided from the authenticated identity, not from domain
    equality: an INTERNAL message (both ends on one domain) can be SENT by the
    operator or RECEIVED by them, and treating "same domain" as the answer is
    what left the acceptance fixture's directional question unanswerable —
    the evidence said "internal" and never said whether the mailbox sent it
    (audit directive 6, 2026-09-16).

    Returns the user's own address plus any alias addresses the same local part
    appears under in the store, so a team alias still resolves. Fault-isolated:
    [] means "cannot determine", which is reported as such rather than guessed.
    """
    import time as _time

    if not user_id:
        return []
    now = _time.monotonic()
    hit = _OWN_ADDRESSES_CACHE.get(user_id)
    if hit and now - hit[0] < _OWN_ADDRESSES_TTL_S:
        return hit[1]
    out: List[str] = []
    try:
        from core.database import get_db_session
        from core.models import User

        with get_db_session() as db:
            email = db.query(User.email).filter(User.id == user_id).scalar()
        if email:
            out.append(str(email).strip().lower())
    except Exception as e:  # noqa: BLE001 — identity lookup is best-effort
        logger.debug(f"own-address resolve skipped: {e}")
    _OWN_ADDRESSES_CACHE[user_id] = (now, out)
    return out


def _addresses_in(field: Any) -> List[str]:
    """Every address in a sender/recipient field, lowercased."""
    import re as _re

    return [a.lower() for a in _re.findall(r"[\w.+-]+@[\w.-]+", str(field or ""))]


def _mailbox_addresses(*fields: Any) -> List[str]:
    """Addresses belonging to THIS mailbox, learned from the store's own traffic.

    Per-install identity is DATA, never a hardcoded roster (CLAUDE.md invariant
    #4), so membership is derived from the mailbox itself rather than from the
    signed-in account: on this install the operator's login is a separate
    administrative address and the mailbox is a shared team inbox, so keying on
    the account's domain found nothing and every message read "cannot determine"
    (measured 2026-09-16).

    The mailbox domain is the one carrying the bulk of the store's mail — it is
    both the most common sender and the most common recipient domain by a wide
    margin (brennan.ca: 3,802 sent / 6,528 received here, vs ~250 for the next
    sender domain). Addresses on it are the mailbox's own; machine-generated
    local parts (exchange routing noise) are excluded so they cannot be mistaken
    for a principal.

    Fault-isolated: [] means "cannot determine", which the caller reports as
    such rather than guessing.
    """
    import collections
    import re as _re

    try:
        rows = _comms_store_records()
    except Exception as e:  # noqa: BLE001
        logger.debug(f"mailbox discovery skipped: {e}")
        return []
    volume: "collections.Counter[str]" = collections.Counter()
    own_addrs: set = set()
    for row in rows:
        for field in (row.get("sender") or "", row.get("recipient") or ""):
            for addr in _re.findall(r"[\w.+-]+@[\w.-]+", str(field)):
                addr = addr.lower()
                volume[addr.rsplit("@", 1)[-1]] += 1
                own_addrs.add(addr)
    if not volume:
        return []
    domain, hits = volume.most_common(1)[0]
    if hits < 3:  # too little traffic to call any domain the mailbox
        return []
    out: List[str] = []
    for addr in own_addrs:
        if not addr.endswith("@" + domain):
            continue
        local = addr.split("@", 1)[0]
        # Machine-generated routing/mailer local parts are not principals.
        if _re.search(r"(exchange[0-9a-f]{8,}|no-?reply|do-?not-reply|mailer|bounce)", local):
            continue
        out.append(addr)
    # The signed-in account's own address is an own address too, whatever domain
    # it lives on (an operator mailboxing from a second domain).
    for addr in _own_addresses(None) if False else []:
        if addr not in out:
            out.append(addr)
    return out


def _mail_direction(sender: str, recipient: str, user_id: Optional[str]) -> str:
    """SENT / RECEIVED by this mailbox, or an explicit cannot-determine.

    Two independent dimensions, kept separate:

    * sent vs received — decided by the authenticated mailbox identity against
      the sender/recipient fields;
    * internal vs external — an organizational relationship (domain equality),
      which says NOTHING about who sent it.

    The previous logic collapsed them: a same-domain message was labelled
    "internal — neither an inbound customer message nor a send to a counterparty"
    and the sent/received question was never answered. Stating the relationship
    AND the direction removes the ambiguity instead of choosing a side.
    """
    own = set(_own_addresses(user_id))
    senders = _addresses_in(sender)
    recipients = _addresses_in(recipient)
    same_domain = bool(
        senders and recipients
        and senders[0].rsplit("@", 1)[-1] == recipients[0].rsplit("@", 1)[-1]
    )
    relation = "internal" if same_domain else "external"
    # THE MAILBOX is the subject, not one human. This install reads a shared
    # team inbox in which several members send and receive as principals (the
    # earlier "NOT ADDRESSED TO YOU" verdict was removed for exactly that
    # reason), so "sent by this mailbox" means the SENDER is one of the
    # mailbox's own addresses — not that it equals the signed-in user's address.
    mailbox = set(own) | set(_mailbox_addresses(sender, recipient))
    own_sends = bool(mailbox & set(senders))
    own_receives = bool(mailbox & set(recipients))
    if own_sends and own_receives:
        # BOTH ends are the mailbox's own addresses: this is mail BETWEEN its
        # members, so "did this mailbox send it" has no single answer. Reporting
        # SENT here would mislabel a colleague's message the operator merely
        # received — the failure mode this whole dimension exists to prevent.
        return (
            f" | DIRECTION: internal relationship; both ends are this mailbox's "
            "own addresses (mail between its members), so sent-vs-received "
            "depends on WHICH member you mean — attribute it to the sender, and "
            "do not present it as sent or received by the mailbox as a whole. "
            "For an 'emails we sent' question this still counts: the message a "
            "member SENT is outgoing regardless of who it went to"
        )
    if own_sends:
        who = "SENT by this mailbox (the sender is one of its own addresses)"
    elif own_receives:
        who = "RECEIVED by this mailbox (an own address is a recipient)"
    else:
        return (
            f" | DIRECTION: {relation} relationship; neither end is one of this "
            "mailbox's own addresses, so sent-vs-received cannot be determined "
            "from these fields — do not assert either"
        )
    return f" | DIRECTION: {relation} relationship; {who}"


def _attachment_content_hits(
    phrases: List[str], limit: int = 3, user_id: Optional[str] = None
) -> List[str]:
    """Messages whose ATTACHED FILE CONTENT contains every phrase.

    The last and most general leg of the identifier join. An identifier that
    lives inside a file — a model code in a price-list row, an invoice number in
    a PDF, a serial in a scanned quote — is in neither the message text nor the
    file name, so no comms-text search and no file→name match can reach it. It
    IS in the ingested document text, and the ingestion ledger says which
    message carried that document; walking name-agnostic from content → carrying
    message is what makes "find the thread for <code>" work for ANY artifact type
    in ANY domain (live 2026-09-15: the code queried as "F-5216" appears only as
    ``F-52"x16G`` inside the attached workbook, so every name/text leg missed it).

    Bounded by CONSTRUCTION, not by a row slice: the scan is restricted to the
    documents that are actually attachments (the keys of the ingestion ledger),
    so cost tracks the attachment set rather than store size. An earlier cut
    used ``slice(0, N)`` over the whole table and silently scanned the WRONG
    rows — the store is not ordered by relevance or recency, and the target
    chunk sat past the cut (measured live: 1 match across the full table, 0
    across the first 4000 rows). Never slice a scan you cannot order.

    Best-effort: needs a real token (>= 4 canonical chars), returns [] on any
    failure."""
    wanted = [p for p in (phrases or []) if len(_canonical_fig_text(p)) >= 4]
    if not wanted:
        return []
    try:
        import pyarrow as _pa
        import pyarrow.compute as _pc

        doc_to_msg = _doc_to_message_index()
        if not doc_to_msg:
            return []
        table = _load_documents_table()
        if table is None:
            return []
        ids = _pc.cast(table["id"], "string")
        # Chunk ids are "<parent>::c<n>"; membership is decided on the parent.
        parent_of_chunk = _pc.utf8_slice_codeunits(ids, 0, 40)
        attachment_parents = _pa.array(
            sorted({str(k).split("::", 1)[0][:40] for k in doc_to_msg})
        )
        # NARROW FIRST, then lower-case: the attachment subset is a few hundred
        # documents, the store is ~39k chunks, and utf8_lower on every row cost
        # more than the scan it enabled.
        attachments_only = table.filter(
            _pc.is_in(parent_of_chunk, value_set=attachment_parents)
        )
        # CASE-INSENSITIVE: tokens arrive lowercased from the planner
        # ('f-5216') while document text keeps the source casing ('F-5216'), and
        # match_substring is case-sensitive — the leg silently found nothing
        # until this lowered both sides (measured live: 1 hit, 0 with the mixed
        # casing). File content is not normalized anywhere else in the store, so
        # the comparison must be the tolerant side.
        texts = _pc.utf8_lower(_pc.cast(attachments_only["text"], "string"))
        mask = None
        for phrase in wanted:
            probe = _pc.match_substring(texts, phrase.lower())
            mask = probe if mask is None else _pc.and_(mask, probe)
        found = attachments_only.filter(mask) if mask is not None else attachments_only
        by_id = {str(r.get("id") or ""): r for r in _comms_store_records()}
        out: List[str] = []
        seen = set()
        for i in range(len(found)):
            chunk_id = str(found["id"][i].as_py() or "")
            parent = chunk_id.split("::", 1)[0]
            carrier = doc_to_msg.get(parent)
            if not carrier:
                continue
            msg_id, fname = carrier
            if msg_id in seen:
                continue
            row = by_id.get(msg_id)
            if row is None:
                continue
            seen.add(msg_id)
            out.append(
                _ingested_line_from_row(row, with_body=False, anchors=[], body_cap=None)
                + f" | MATCHED INSIDE ITS ATTACHMENT: {fname}"
                + f" (open: knowledge/documents/{parent}/content.lines)"
            )
            if len(out) >= limit:
                break
        return out
    except Exception as e:  # noqa: BLE001 — a supplement must never break a turn
        logger.debug(f"attachment-content leg skipped: {e}")
        return []


def _mail_attachment_index() -> Dict[str, List[tuple]]:
    """``message_id -> [(file_name, doc_id)]`` for attachments ingested from mail.

    Ingestion writes each attachment as an ``ingested_documents`` row whose
    ``external_id`` is ``<message_id>:<attachment_id>`` — the join the F-5216
    thread needs: its forwarded email carries **PRICE VIPUL (6).xlsx**, the
    workbook whose row 235 derives the $7,519 list price. Exposed as one
    TTL-cached, fault-isolated query so every caller shares it."""
    import time as _time

    now = _time.monotonic()
    hit = _MAIL_ATTACHMENTS.get("cache")
    if hit and now - hit[0] < _MAIL_ATTACHMENTS_TTL_S:
        return hit[1]
    table: Dict[str, List[tuple]] = {}
    try:
        from core.database import get_db_session
        from core.models import IngestedDocument

        with get_db_session() as db:
            rows = (
                db.query(
                    IngestedDocument.external_id,
                    IngestedDocument.file_name,
                    IngestedDocument.id,
                )
                .filter(IngestedDocument.integration_id == "outlook")
                .all()
            )
        for ext, name, doc_id in rows:
            parent = str(ext or "").split(":", 1)[0]
            if not parent or not name:
                continue
            table.setdefault(parent, []).append((str(name), str(doc_id or "")))
    except Exception as e:  # noqa: BLE001
        logger.debug(f"mail attachment index unavailable: {e}")
        table = {}
    _MAIL_ATTACHMENTS["cache"] = (now, table)
    return table


def _mail_attachments_for(message_id: str, limit: int = 4) -> List[tuple]:
    """Attachments ingested from one email, as ``(file_name, doc_id)``.

    One indexed query builds the whole map, TTL-cached; fault-isolated to {}."""
    if not message_id:
        return []
    return (_mail_attachment_index().get(str(message_id)) or [])[:limit]



_ATTACH_FOOTER_RE = re.compile(
    r"---\s*Attachments\s*---\n((?:- .+\n?)+)", re.IGNORECASE)
_ATTACHMENT_ITEM_RE = re.compile(r"^- (.+) \(")  # greedy: names may contain (...)


def _ingested_line_from_row(
    row: Dict[str, Any],
    with_body: bool,
    anchors: Optional[List[str]] = None,
    body_cap: Optional[int] = None,
) -> str:
    """One [ingested mailbox] listing line; with_body appends the FULL
    message text. Bodies come from metadata.html_body (ingestion's store
    choke point for original markup) with the plain content column as
    fallback — the 260-char content excerpt cut mid-signature, exactly
    where quoted/forwarded originals begin (live 2026-09-09 ryershov
    thread). Head+tail capped like the Graph hydration.

    ``anchors`` (figure phrases the row was matched BY) guarantee the
    evidence stays visible: matched amounts live mid-quote in replies and
    below signatures in forwards, so head-biased excerpts and the 60/40
    body elision can render a line that matched '5,350.00' without showing
    it anywhere (live 2026-09-13: the agent correctly reported 'the
    $5,350.00 figure isn't visible in what came back' while every scan HAD
    matched the right emails). When no anchor is visible in the rendered
    line, a MATCH window around the canonical occurrence is appended.

    Every line also carries ``full: knowledge/conversations/<id>`` — the VFS
    path that resolves to this message's COMPLETE body as line-numbered text
    (``documents.cat``). Threads run to 79k chars live; the excerpt here is
    bounded on purpose (context budget), so the remainder must stay
    reachable on demand rather than silently lost."""
    row_id = str(row.get("id") or "")
    cite = f" | full: knowledge/conversations/{row_id}" if row_id else ""
    # WHO IT WAS ADDRESSED TO — always shown. Live 2026-09-14: the agent read
    # "From: chandrakant@brennan.ca | Hey, I did not find the attachment" and
    # told the user "Chandrakant sent YOU this", when the message was actually
    # `To: edwin@schulermachinery.com` with subject "Re: Enquiry about Lathe
    # machine" — a note to a supplier about a missing lathe brochure. The line
    # carried only the sender, so every message in the mailbox looked addressed
    # to the user, and the reply built an entire (false) theory on it ("the
    # calculation file never reached the mailbox").
    recipient = str(row.get("recipient") or "").strip()
    direction = str(row.get("direction") or "").strip().lower()
    # JUST THE FACT. An earlier cut added a "NOT ADDRESSED TO YOU" verdict
    # from a derived owner-address list, which was WRONG here: this is a shared
    # team mailbox (three brennan.ca members send and receive as principals),
    # so messages to a colleague are normal To: lines, not third-party traffic.
    # Showing To: is enough — a knowledgeable reader sees that
    # `To: edwin@schulermachinery.com` was not sent to them.
    addressed = f" | To: {recipient[:140]}" if recipient else ""
    if direction in ("outbound", "internal"):
        addressed += f" | direction: {direction}"
    # ATTACHMENTS, with the path that opens each one. The email is often only
    # the envelope: the number being asked about lives in the attached
    # workbook (F-5216 thread → PRICE VIPUL (6).xlsx, row 235 → $7,519).
    _atts = _mail_attachments_for(row_id)
    if _atts:
        rendered = "; ".join(
            f"{name} (open: knowledge/documents/{doc}/content.lines)"
            if doc else name
            for name, doc in _atts
        )
        addressed += f" | attachments: {rendered}"
    line = (
        f"- [ingested mailbox] From: {row.get('sender')}"
        f"{addressed} | "
        f"{str(row.get('subject') or '')[:90]} | "
        f"received: {str(row.get('timestamp') or '')[:19]}"
        f"{cite}"
    )
    if not with_body:
        snippet = str(row.get("content") or "")[:260]
        if anchors and not _first_visible_anchor(snippet, anchors):
            win = _fig_match_window(str(row.get("content") or ""), anchors)
            if win:
                snippet += f" … MATCH for '{win[0]}': …{win[1]}…"
        return line + f" | {snippet}"
    body = ""
    try:
        import json as _json

        meta = row.get("metadata")
        if isinstance(meta, str):
            try:
                meta = _json.loads(meta)
            except Exception:
                meta = None
        html = (meta or {}).get("html_body") if isinstance(meta, dict) else None
        if html:
            from core.communication_styling import html_to_text

            body = html_to_text(str(html))
    except Exception:
        body = ""
    body = (body or str(row.get("content") or "")).strip()
    full_body = body
    # The attachments footer (ingestion appends '--- Attachments ---' to the
    # plain content column only) is often the evidence that ties a quote to
    # the exact machine — e.g. the '$ 5,350.00' email carrying the Fintek
    # F5216 spec-sheet .doc (live 2026-09-13: the agent could name the price
    # but 'couldn't confirm a spec sheet was attached'). The styled
    # html_body preferred above does not include it — re-attach it.
    content_col = str(row.get("content") or "")
    att_i = content_col.rfind("--- Attachments ---")
    if att_i >= 0:
        attachments = content_col[att_i:].strip()
        if attachments and attachments[:60] not in body:
            body = (body + "\n\n" + attachments).strip()
            full_body = (full_body + "\n\n" + attachments).strip()
    # The STRUCTURED attachments column, independent of the text footer: it is
    # the authoritative list, it exists for every integration, and it is what
    # the search legs match on — so the reader must see the same files the
    # search matched (`--- Attachments ---` above is only whatever ingestion
    # happened to paste into the plain content column, and the styled html_body
    # preferred for the body does not carry it at all). Without this the F-5216
    # forward listed no attachments while the workbook sat ingested behind it
    # (live 2026-09-15).
    _structured = _comms_attachment_names(row)
    if _structured:
        have = {name for name, _ in _atts}
        extra = [name for name in _structured if name not in have]
        if extra:
            body = (body + "\n\nattachments: " + "; ".join(extra)).strip()
            full_body = (full_body + "\n\nattachments: " + "; ".join(extra)).strip()

    if len(body) > (body_cap or _INGESTED_BODY_CAP):
        cap = body_cap or _INGESTED_BODY_CAP
        head = int(cap * 0.6)
        body = (
            body[:head]
            + "\n[…middle of this quoted thread elided…]\n"
            + body[-(cap - head):]
        )
    if anchors and not _first_visible_anchor(body, anchors):
        # Window sources in order: the rendered body, the UN-elided body
        # (the elision is what hid the figure), then the raw content column
        # (when the styled html_body simply lacks the quoted text the plain
        # copy carries).
        win = (
            _fig_match_window(body, anchors)
            or _fig_match_window(full_body, anchors)
            or _fig_match_window(str(row.get("content") or ""), anchors)
        )
        if win:
            body += f"\n[MATCH for '{win[0]}' inside this thread: …{win[1]}…]"
    return line + " | FULL BODY:\n" + (body or "(empty message)")


# (2026-09-13 review, P2-8/P3-14) ONE shared load of the ingested comms
# table per turn. A single outlook search used to full-table-load
# atom_communications 3-5 times (address scan, figure-token scan, styled
# lookup, the ingest fallback's re-read — ~4s per walk at 3.5k rows). The
# cache is deliberately SHORT-TTL (default 5s — comfortably one turn, never
# a cross-turn staleness window) and is invalidated explicitly whenever the
# planner itself writes to the store (the ingest fallback must re-read its
# own pull). Path resolution goes through the ONE resolver
# (core.lancedb_handler._resolve_local_db_path) instead of a second
# hand-rolled Path(__file__)-relative source of truth, so legacy-store
# adoption and LANCEDB_URI overrides behave like every other reader.
# 300s: ingestion INVALIDATES this cache event-driven (invalidate_rows_
# cache at the ingest choke point), so staleness is bounded by the event,
# not the TTL. The old 5s TTL made the cache useless — nearly every call
# reloaded the 7k-row table (340MB metadata column, ~10s cold), which is
# what blew the evidence-leg waits under load (live 2026-09-15).
_COMMS_CACHE_TTL_SECONDS = float(
    os.getenv("ATOM_PLANNER_COMMS_CACHE_TTL_SECONDS", "300") or 300
)
_comms_store_cache: Dict[str, tuple] = {}


def invalidate_comms_store_cache() -> None:
    """Drop the cached comms snapshot (called after this planner WRITES to
    the store so the re-search sees its own pull; also tests)."""
    _comms_store_cache.clear()


def _comms_store_db_path() -> str:
    """Directory of the `default` workspace memory store, resolved the same
    way every other reader resolves it (never a CWD-relative guess)."""
    try:
        from core.lancedb_handler import _resolve_local_db_path

        base = _resolve_local_db_path(
            os.getenv("LANCEDB_URI", "./data/atom_memory")
        )
        return str(Path(base) / "default")
    except Exception:  # noqa: BLE001 — same anchor as before, never raises
        return str(
            Path(__file__).resolve().parent.parent / "data" / "atom_memory" / "default"
        )


def _comms_store_records() -> List[Dict[str, Any]]:
    """All atom_communications rows as dicts — the ONE cached load shared by
    the address scan, the figure-token scan and the styled-body lookup."""
    import time as _time

    path = _comms_store_db_path()
    now = _time.monotonic()
    hit = _comms_store_cache.get(path)
    if hit and now - hit[0] < _COMMS_CACHE_TTL_SECONDS:
        return hit[1]
    import lancedb

    db = lancedb.connect(path)
    table = db.open_table("atom_communications")
    records = table.to_arrow().to_pandas().to_dict("records")
    _comms_store_cache[path] = (now, records)
    # The digit index is derived from `records`; a refresh builds a NEW list, so
    # the stale entry is unreachable by key. Clearing keeps memory bounded.
    _COMMS_DIGITS_CACHE.clear()
    return records


#: path -> ([canonical digit string (or None) per row], row count) for the gate.
_COMMS_DIGITS_CACHE: Dict[str, Any] = {}
#: Rows whose metadata exceeds this are never gated (always scanned): indexing
#: them costs more than the scan, and a gate that cannot see the field must not
#: pretend the row is a non-match.
_DIGIT_INDEX_MAX_META_CHARS = int(
    os.getenv("ATOM_DIGIT_INDEX_MAX_META_CHARS", "200000") or 200000
)


def _comms_row_digit_blobs(path: str, records: List[Dict[str, Any]]) -> List[tuple]:
    """Per-row ``(struct_digits, full_digits_or_None)`` for the metadata gate.

    ``struct_digits``: canonical digits of subject + content + attachments.
    ``full_digits``: the same INCLUDING metadata, or None when the metadata is
    too large to index.

    The matcher's pass 2 exists for a figure that lives ONLY in the styled
    html_body, and it reads that body in full (median 50 KB, max 35 MB — 3 GB
    across the store, measured at 5.5s per query; it added ZERO matches for the
    live cases because pass 1 had already found them). Gating it needs the
    metadata digits, but indexing every byte costs more than the scan it
    replaces, so:

    * metadata within ``_DIGIT_INDEX_MAX_META_CHARS`` is indexed and the gate is
      EXACT for those rows (an html-body-only match still passes);
    * larger metadata is not indexed, and the gate then decides on the
      structured fields alone — a row whose subject/content/attachments carry
      none of the query's digits skips the scan even though its 3 MB HTML might
      have matched. That is the one deliberate trade, and it is what removes
      2.7 GB from the per-query path. Set
      ``ATOM_DIGIT_INDEX_MAX_META_CHARS`` high to index more and trade latency
      back.

    Built once per store refresh and reused by every later query.
    """
    # Keyed by the RECORDS LIST, not by the store path: a caller can pass any
    # row list (tests, previews, a filtered subset), and two different lists for
    # the same path collide — the second would receive blobs built from the
    # first, mis-attributing evidence by position. The cache holds a strong
    # reference to the list it indexed, so the identity cannot be recycled while
    # the entry lives (the same address-reuse hazard as keying on id(row)).
    cache_key = id(records)
    cached = _COMMS_DIGITS_CACHE.get(cache_key)
    if cached is not None and cached[1] is records:
        return cached[0]
    import re as _re

    non_digit = _re.compile(r"\D+")
    out: List[tuple] = []
    for row in records:
        struct = non_digit.sub(
            "",
            "\n".join(
                (
                    str(row.get("subject") or ""),
                    str(row.get("content") or ""),
                    str(row.get("attachments") or ""),
                )
            ),
        )
        meta = str(row.get("metadata") or "")
        full = None
        if meta and len(meta) <= _DIGIT_INDEX_MAX_META_CHARS:
            full = struct + non_digit.sub("", meta)
        out.append((struct, full))
    # Bound the cache: keep only the most recent few row lists.
    _COMMS_DIGITS_CACHE.clear()
    _COMMS_DIGITS_CACHE[cache_key] = (out, records)
    return out


def _digit_blob_key(row: Dict[str, Any]):
    """Stable identity for a comms row (NEVER ``id(row)``).

    The blob map was keyed by ``id(row)`` so the rows themselves would not have
    to be copied. That is unsafe: CPython reuses an object's address once it is
    garbage collected, so a test fixture row could inherit a STORE row's blob and
    be gated out — non-deterministically, depending on allocation order
    (caught by test_match_rows_indian_grouping once the store had been loaded).
    """
    rid = str(row.get("id") or "")
    if rid:
        return rid
    return (
        str(row.get("sender") or ""),
        str(row.get("recipient") or ""),
        str(row.get("subject") or ""),
        str(row.get("content") or "")[:120],
    )


def _blob_for_row(blob_map, row: Dict[str, Any]):
    """The row's digit blob, or None when it cannot be attributed to that row.

    Key collision is a real hazard: rows passed in ad-hoc (test fixtures,
    previews) reuse ids like "msg-1", and looking one up by key would apply a
    STORE row's blob to it — mis-attributing evidence, the same failure class as
    keying on ``id(row)`` (CPython address reuse). The blob is therefore only
    trusted when the row's OWN structured digits are contained in it, which is
    true by construction for every row the blob was built from and false for an
    unrelated row that merely shares a key.
    """
    if not blob_map:
        return None
    candidates = blob_map.get(_digit_blob_key(row))
    if not candidates:
        return None
    own = _figure_canonical_digits(
        "\n".join(
            (
                str(row.get("subject") or ""),
                str(row.get("content") or ""),
                str(row.get("attachments") or ""),
            )
        )
    )
    # A key can legitimately carry SEVERAL blobs (row ids are not unique across
    # ad-hoc row lists), so take the first blob this row actually fits: a row
    # with no digits of its own fits any key, and choosing the wrong sibling
    # could gate it out on another row's evidence.
    for blob in candidates:
        if not blob:
            continue
        struct_digits, full_digits = blob
        stored = full_digits if full_digits is not None else struct_digits
        if stored is None:
            continue
        if own in stored:
            return blob
    return None


def _figure_canonical_digits(phrase: str) -> str:
    """The phrase's own digits — the needle the canonical haystack is searched for."""
    import re as _re

    return _re.sub(r"\D+", "", str(phrase or ""))


def _search_ingested_by_address(user_id, address, limit=4, query=""):
    """Deterministic LanceDB lookup of ingested messages tied to an email
    address (sender/recipient/content containment, participant rows ranked
    first — see _rank_address_hits, which uses ``query`` to prefer a row whose
    SUBJECT shares a term with the request over merely-newer mail). Graph free-text search does not
    reliably match sender ADDRESSES (live 2026-09-02: Jacob Schulz's reply
    never surfaced because 'jschulz' is only the local part of the sender
    address) — the ingested copy is authoritative here and needs no
    embeddings. The top rows carry their FULL bodies (see
    _ingested_line_from_row): on 2026-09-09 Graph's relevance ranking
    returned unrelated mail for ryershov@nettinc.com and every listing line
    clipped the thread's quoted content away. Fault-isolated; [] on
    anything."""
    out = []
    if not address or "@" not in address:
        return out
    try:
        for i, row in enumerate(
            _rank_address_hits(
                _comms_store_records(), address.lower(), limit=limit, query=query
            )
        ):
            out.append(
                _ingested_line_from_row(
                    row,
                    with_body=i < _INGESTED_BODY_LINES,
                    # The single best-ranked row shows the WHOLE thread (up to
                    # the full cap): an elided middle is where a quoted quote
                    # hides the answer the user just asked for.
                    body_cap=(
                        _INGESTED_BODY_CAP_FULL if i < _INGESTED_FULL_LINES else None
                    ),
                )
            )
    except Exception as e:
        logger.debug(f"ingested address search skipped: {e}")
    return out


def _canonical_fig_text(s: Any) -> str:
    """Separator-insensitive comparison form: '5,350.00', '$5,350.00' and
    '5 350.00' all canonicalize to '535000' — email bodies render amounts
    in every one of these shapes."""
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


#: Above this stored-metadata size the html pass runs only when the plain body
#: matched nothing. Median live metadata is 48 KB and the max is 35 MB; the
#: cap keeps mega-threads off the hot path without dropping ordinary html-only
#: matches from the ranking.
_HTML_PASS_MAX_CHARS = int(os.getenv("ATOM_HTML_PASS_MAX_CHARS", "200000") or 200000)


# A figure match within this many chars of the subject+body start counts as
# the message's OWN text — quote lines state the amount up front, quoters
# bury it under signatures and tracking-URL goo (measured live 2026-09-13
# on the Seguin '$ 5,350.00' thread: originals matched at char 14/55,
# quoting replies/forwards at 691-5344).
_FIGURE_OWN_TEXT_WINDOW = 240


def _fig_occurrence_in_fields(fields: List[str], phrase: str) -> int:
    """First position of ``phrase`` across ``fields`` (joined-offset space),
    or -1. RAW SPELLINGS FIRST, canonical forms only as a fallback.

    The canonical helpers walk a whole string character by character and keep
    an offset for every character, so running them over the html bodies of
    every gated row (median 48 KB, max 35 MB) cost 20s live. The decorated
    spelling is present verbatim in the overwhelming majority of real rows, so
    a plain ``find`` resolves those, and the canonical pass runs only for the
    genuinely differently-rendered remainder ('5 350.00', '5.350,00',
    '5350.00'). Extracted so both this matcher and the anchor logic use ONE
    occurrence rule."""
    offset = 0
    # CASE-INSENSITIVE, because a phrase reaches this matcher already lowercased
    # by the planner's tokenizer while stored text keeps its source casing:
    # 'f-5216' could not match an email that says "F-5216" (live 2026-09-16 — the
    # query found the thread only through the subject's words, and the model code
    # itself never matched). Both the raw and the canonical probe are lowered, so
    # the digit-blob gate stays a superset of what can match here.
    for field in fields:
        field_lc = field.lower()
        for probe in (phrase, phrase.replace(",", "").replace(" ", "")):
            if probe:
                i = field_lc.find(probe.lower())
                if i >= 0:
                    return offset + i
        offset += len(field) + 1
    offset = 0
    tok_sep, _ = _sep_canonical_with_offsets(phrase)
    tok_dig = _canonical_fig_text(phrase)
    for field in fields:
        dig, dig_offs = _canonical_with_offsets(field)
        sep, sep_offs = _sep_canonical_with_offsets(field)
        if tok_sep and sep_offs:
            i = sep.find(tok_sep)
            if i >= 0:
                return offset + sep_offs[i]
        if dig_offs:
            j = _canon_find(dig, tok_dig)
            if j >= 0:
                return offset + dig_offs[j]
        offset += len(field) + 1
    return -1


_WEEKDAY_NAMES = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3, "thur": 3,
    "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}
_MONTH_NAMES = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7,
    "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12,
    "december": 12,
}
_STATED_DATE_MD_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})\b")
_STATED_DATE_MONTH_RE = re.compile(
    r"\b(" + "|".join(sorted(_MONTH_NAMES, key=len, reverse=True))
    + r")\.?\s+(\d{1,2})\b", re.IGNORECASE)
_STATED_DATE_WEEKDAY_RE = re.compile(
    r"\b(" + "|".join(_WEEKDAY_NAMES) + r")\b", re.IGNORECASE)


def _stated_date_window(
    text: str, today: Optional["datetime.date"] = None,
) -> Optional[Tuple[str, str]]:
    """The (naive-ISO start, end) day bounds for a date the USER stated, or
    None. Handles '9/11', 'september 11', 'sep 11', weekday names ('friday'
    -> the most recent past one), 'yesterday', 'today'.

    Live 2026-09-15 (canvas a1a13834): "find the email thread for f-5216.
    it was sent to me on 9/11 friday" — the code matched 17 stored rows and
    the newest-3 cap surfaced Aug 26 + Sep 14 threads while the Sep 11 rows
    the user was pointing at lost the recency race. The stated date is a
    ranking handle the lanes ignored entirely.

    Conservative by construction: the bare M/D form counts only when the
    message ALSO carries a weekday or explicit month/day word (so '7/8-inch'
    in a port spec never becomes July 8); an M/D that lands in the future is
    read as last year. Store timestamps are naive ISO ('YYYY-MM-DD HH:MM:SS');
    comparisons are lexicographic on that shape."""
    if not text:
        return None
    import datetime as _dt

    today = today or _dt.date.today()

    def _bounds(y: int, m: int, d: int) -> Optional[Tuple[str, str]]:
        try:
            day = _dt.date(y, m, d)
            if day > today:
                # A Feb 29 rolling back into a non-leap past year is not a
                # real stated date — None, exactly like Feb 30.
                day = day.replace(year=day.year - 1)
        except ValueError:
            return None
        start = day.strftime("%Y-%m-%d 00:00:00")
        end = day + _dt.timedelta(days=1)
        return (start, end.strftime("%Y-%m-%d 00:00:00"))

    t = str(text or "")

    m = _STATED_DATE_MONTH_RE.search(t)
    if m:
        bounds = _bounds(today.year, _MONTH_NAMES[m.group(1).lower()],
                         int(m.group(2)))
        if bounds:
            return bounds

    has_day_word = (
        _STATED_DATE_WEEKDAY_RE.search(t)
        or re.search(r"\b(?:yesterday|today)\b", t, re.IGNORECASE)
    )
    if has_day_word:
        m = _STATED_DATE_MD_RE.search(t)
        if m:
            mm, dd = int(m.group(1)), int(m.group(2))
            if 1 <= mm <= 12 and 1 <= dd <= 31:
                bounds = _bounds(today.year, mm, dd)
                if bounds:
                    return bounds
        mw = _STATED_DATE_WEEKDAY_RE.search(t)
        if mw:
            wd = _WEEKDAY_NAMES[mw.group(1).lower()]
            delta = (today.weekday() - wd) % 7 or 7 if today.weekday() != wd else 0
            if delta == 0 and re.search(
                    r"\b(?:yesterday|today)\b", t, re.IGNORECASE) is None:
                delta = 7
            day = today - _dt.timedelta(days=delta)
            start = day.strftime("%Y-%m-%d 00:00:00")
            end = (day + _dt.timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
            return (start, end)
        if re.search(r"\byesterday\b", t, re.IGNORECASE):
            day = today - _dt.timedelta(days=1)
            return (day.strftime("%Y-%m-%d 00:00:00"),
                    today.strftime("%Y-%m-%d 00:00:00"))
        return (today.strftime("%Y-%m-%d 00:00:00"),
                (today + _dt.timedelta(days=1)).strftime("%Y-%m-%d 00:00:00"))
    return None


def _window_from_iso_date(value: Any) -> Optional[Tuple[str, str]]:
    """Day bounds for an ISO date string (the planner's mentioned_date
    piggyback field), same shape as _stated_date_window's output. None on
    anything unparseable."""
    if not value:
        return None
    import datetime as _dt

    try:
        day = _dt.date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None
    return (
        day.strftime("%Y-%m-%d 00:00:00"),
        (day + _dt.timedelta(days=1)).strftime("%Y-%m-%d 00:00:00"),
    )


def _attachment_names(raw: Any) -> List[str]:
    """File names from a comms row's ``attachments`` column.

    The column is a JSON list of ``{"id", "name", ...}`` objects (empty list or
    a string form depending on the row's vintage). Fault-isolated to [] — a
    malformed cell must never break a search leg."""
    if not raw:
        return []
    data = raw
    if isinstance(raw, str):
        try:
            import json as _json

            data = _json.loads(raw)
        except Exception:  # noqa: BLE001 — unparseable cell = no names
            return []
    if not isinstance(data, list):
        return []
    names: List[str] = []
    for item in data:
        if isinstance(item, dict):
            name = item.get("name") or item.get("fileName") or ""
        else:
            name = str(item or "")
        name = str(name).strip()
        if name:
            names.append(name)
    return names


def _match_rows_by_figure_tokens(
    rows: List[Dict[str, Any]], tokens: List[str], limit: int = 4,
    date_window: Optional[Tuple[str, str]] = None,
) -> List[Dict[str, Any]]:
    """Rank comms rows whose subject/content/html body contains EVERY figure
    token (canonical form). The amount IS the evidence in vendor-cost
    queries, so requiring all tokens keeps the scan precise; duplicate bodies
    collapse (same key semantics as _rank_address_hits).

    Own-text tier FIRST (live 2026-09-13): newest-only ranking let four
    newer replies/forwards that merely QUOTE the figure fill the whole cap
    while the original message — the amount at the top of its body, the
    spec-sheet attachment — fell one slot past it, so the listing rendered
    matches that carried the figure only inside elided quote middles. A
    match whose first canonical occurrence sits within the message's
    opening text (≤_FIGURE_OWN_TEXT_WINDOW chars of subject + body — a
    quote line names its amount up front) forms tier 0. Absolute position,
    not a length ratio: tracking URLs and signatures inflate the haystack
    so badly that deep-quote matches still score ~0.1 of total length
    (measured live on the Seguin thread: originals at pos 14/55, quoters
    at 691-5344). Every tier still sorts newest-first, so recency keeps
    deciding within tiers and unrelated same-amount threads keep their
    order."""
    import json as _json

    phrases = [t for t in tokens if len(_canonical_fig_text(t)) >= 4]
    if not phrases:
        return []
    # Gate spellings: the token as written, its separator-free form, and its
    # longest digit group (a row rendering the amount any other way still
    # contains those digits — '350' for '5,350.00').
    canon_keys = _canon_keys(phrases)
    variants = _probe_variants(phrases)
    seen_keys = set()
    scored = []
    # Metadata pre-gate (see _comms_row_digit_blobs), keyed by the row's STABLE
    # identity — see _digit_blob_key for why id(row) was wrong.
    # The needles are the PHRASES' canonical digits (not the probe variants:
    # those carry decorated spellings whose digits are a subset anyway).
    query_needles = [d for d in (_figure_canonical_digits(ph) for ph in phrases) if d]
    try:
        _blobs = _comms_row_digit_blobs(_comms_store_db_path(), rows)
        _blob_by_id = {}
        for _r, _b in zip(rows, _blobs):
            _blob_by_id.setdefault(_digit_blob_key(_r), []).append(_b)

    except Exception:  # noqa: BLE001 — no gate is safe, just slower
        _blob_by_id = {}

    def _consider(row, subject, content, raw_meta):
        """Score one row against every phrase; None when it does not match.

        Fields are matched SEPARATELY, never concatenated: canonicalization
        erases separators, so a subject ending in a digit and a body starting
        in one fused into a single longer number ('Quote 52' + '5350.00 net'
        → '52535000'), which the digit-edge guard then read as the '$53,500'
        prefix case and rejected — a false negative on a genuine match.
        Positions are made comparable by adding each field's start offset in
        the (vanished) joined text, which keeps the own-text tier honest."""
        if raw_meta:
            meta = raw_meta
            if isinstance(meta, str):
                try:
                    meta = _json.loads(meta)
                except Exception:
                    meta = {}
            html = str((meta or {}).get("html_body") or "") if isinstance(meta, dict) else ""
        else:
            html = ""
        positions = [
            _fig_occurrence_in_fields([subject, content, html], phrase)
            for phrase in phrases
        ]
        return positions if all(p >= 0 for p in positions) else None

    # PASS 1 — the CHEAP columns only (subject + plain body). Measured live:
    # this resolves the overwhelming majority of figure queries in ~2s and,
    # crucially, leaves the metadata column UNTOUCHED. The stored metadata is
    # the full original HTML (median 48 KB, max 35 MB/row); lowercasing and
    # substring-scanning 340 MB per query is what made this leg cost 13-22s.
    for row in rows:
        # DIGIT GATE ON THE CHEAP PASS TOO. `_consider` canonicalizes the subject
        # and body (variants, digit-edge rules) — the actual per-query cost once
        # the 3 GB metadata scan was gated out (~4s over 7.2k rows). Pass 1 reads
        # ONLY subject + content, so the structured half of the index is an EXACT
        # gate here: if the query's canonical digits are absent from a row's own
        # digits, no spelling of the phrase can occur in either field, and the
        # canonicalization can be skipped entirely. Exact, not heuristic — the
        # matcher requires the phrase's digits inside the field's digits.
        if _blob_by_id and query_needles:
            _blob = _blob_for_row(_blob_by_id, row)
            if _blob is not None:
                _struct_digits, _full_digits = _blob
                _struct_hay = _full_digits if _full_digits is not None else _struct_digits
                if not any(n in _struct_hay for n in query_needles):
                    continue
        subject = str(row.get("subject") or "")
        content = str(row.get("content") or "")
        positions = _consider(row, subject, content, None)
        if positions is None:
            continue
        key = (
            str(row.get("sender") or ""),
            str(row.get("recipient") or ""),
            subject,
            content[:120],
        )
        if key in seen_keys:
            continue
        seen_keys.add(key)
        tier = 0 if min(positions) <= _FIGURE_OWN_TEXT_WINDOW else 1
        scored.append((tier, str(row.get("timestamp") or ""), row))
    _plain_matched = len(scored)

    # PASS 2 — the styled html body, for every row pass 1 did not already
    # match. A RAW substring probe runs first (no lowercasing, no JSON parse):
    # it cannot reject a row the pass would match, because the keys include
    # the canonical digit string, every decorated spelling AND the ungrouped
    # form. This keeps the column's 340 MB off the hot path for the typical
    # query while still surfacing amounts that live ONLY in the html body
    # (test_match_rows_html_body_counts).
    for row in rows:
        subject = str(row.get("subject") or "")
        content = str(row.get("content") or "")
        key = (
            str(row.get("sender") or ""),
            str(row.get("recipient") or ""),
            subject,
            content[:120],
        )
        # CHEAPEST CHECK FIRST: a row the pass-1 match already counted never
        # touches its metadata.
        if key in seen_keys:
            continue
        raw_meta = row.get("metadata")
        if not isinstance(raw_meta, str) or not raw_meta:
            continue
        row_blob = _blob_for_row(_blob_by_id, row)
        # ONE probe before the expensive pass, EXACTLY as broad as the matcher
        # below (variants + canonical keys, lowercased — the stored html has
        # uppercase tags). Two narrower probes were tried and both silently
        # dropped real matches: a canonical-only key is NOT a substring of
        # '5,350.00' (the commas sit inside the digits), and a case-sensitive
        # one missed uppercase html. This probe can only skip work, never a
        # match: whatever the pass could find is a substring of one of these
        # forms, and a hit still goes through the full matcher.
        # CHEAPEST GATE FIRST: this row's digits must intersect the query's.
        # The probe below reads and lowercases the whole HTML body — 3 GB across
        # the store, measured at 5.5s per query, and it added ZERO matches for
        # the live case because the plain-body pass had already found them
        # (2026-09-16). The digit index is a provable superset of that probe, so
        # this skip cannot lose a match.
        if row_blob is not None and query_needles:
            _struct_digits, _full_digits = row_blob
            if _full_digits is not None:
                # Indexed metadata: exact gate.
                if not any(n in _full_digits for n in query_needles):
                    continue
            else:
                # Oversized metadata: gate on the structured fields only, so a
                # 3 MB html body is not read for a row whose own text has none
                # of the query's digits (see _comms_row_digit_blobs).
                if not any(n in _struct_digits for n in query_needles):
                    continue
        meta_lc = raw_meta.lower()
        if not (
            any(v in meta_lc for v in variants)
            or any(k in meta_lc for k in canon_keys)
        ):
            continue
        # A HEAVY html body costs a full canonicalization pass. When the plain
        # body ALREADY matched rows, those matches can only be displaced by an
        # html row that outranks them — so heavy bodies are skipped and light
        # ones still compete (keeping html-only matches in the ranking for
        # ordinary messages while keeping 35 MB mega-threads off the hot
        # path). When the plain body matched NOTHING, every html row is read:
        # that is the html-only case this pass exists for.
        if _plain_matched and len(raw_meta) > _HTML_PASS_MAX_CHARS:
            continue
        positions = _consider(row, subject, content, raw_meta)
        if positions is None:
            continue
        seen_keys.add(key)
        tier = 0 if min(positions) <= _FIGURE_OWN_TEXT_WINDOW else 1
        scored.append((tier, str(row.get("timestamp") or ""), row))

    # PASS 3 — the ATTACHMENTS, for rows whose own text never names the code.
    # This is the F-5216 case (live 2026-09-15): Chandrakant's 9/11 4:07 PM
    # forward to the owner carries the derivation evidence — PRICE VIPUL (6).xlsx,
    # the workbook whose row 235 derives the $7,519 list price — but its body
    # says only "Fw: RFQ - Foot shear / Please check - row - 235 / Put 25 percent
    # only". The model code exists ONLY in the attachment's file name, so passes
    # 1-2 (subject/body/html) can never match the message and the thread stays
    # invisible to a code query even though the file IS ingested, IS readable via
    # documents.*, and IS linked to that message by _mail_attachments_for.
    #
    # Tier 2, one BELOW any own-text match: an attachment hit is strong evidence
    # (the file is the reason the user is asking) but it is not text the reader
    # sees in the message, so it must never displace a body match — it fills the
    # remaining slots instead. `attachments` is a cheap JSON column already
    # present on the cached records, so this pass costs no extra query.
    #
    # GENERAL, not mail-specific: the text comes from _comms_attachment_text,
    # which reads the structured column of ANY comms row (every integration), so
    # the same query shape works for gmail, teams, whatsapp and synced records.
    for row in rows:
        att_text = _comms_attachment_text(row)
        if not att_text:
            continue
        subject = str(row.get("subject") or "")
        content = str(row.get("content") or "")
        key = (
            str(row.get("sender") or ""),
            str(row.get("recipient") or ""),
            subject,
            content[:120],
        )
        if key in seen_keys:
            continue
        if not all(
            _fig_occurrence_in_fields([att_text], phrase) >= 0 for phrase in phrases
        ):
            continue
        seen_keys.add(key)
        scored.append((2, str(row.get("timestamp") or ""), row))

    # STATED-DATE TIER (live 2026-09-15): the user's "sent 9/11 friday" is
    # a ranking handle — when the code matches more rows than the cap, the
    # in-window rows must lead regardless of recency (17 F-5216 rows fought
    # over 3 slots and the Sep 11 pair lost to Sep 14 traffic). In-window
    # rows drop one tier; every other ordering (own-text, newest-first)
    # is preserved inside each tier.
    if date_window:
        w_start, w_end = date_window
        scored = [
            ((tier - 1) if (w_start <= ts[:19].replace("T", " ") < w_end)
             else tier, ts, row)
            for (tier, ts, row) in scored
        ]
    scored.sort(key=lambda t: t[1], reverse=True)
    scored.sort(key=lambda t: t[0])
    return [r for _, _, r in scored[:limit]]


def ingested_row_source_observations(
    row: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    message_id = str((row or {}).get("id") or "ingested-message")
    text = str((row or {}).get("content") or "")
    if not text.strip():
        return []
    observations = outlook_source_observations(
        {
            "id": message_id,
            "subject": (row or {}).get("subject"),
            "sender": (row or {}).get("sender"),
            "sender_name": (row or {}).get("sender_name"),
            "display_name": (row or {}).get("display_name"),
            "received_date_time": (row or {}).get("timestamp"),
        },
        {"text": text, "truncated": False},
        context,
    )
    for observation in observations:
        observation.setdefault("source", {})["source_type"] = "message"
        observation["locator"] = {
            **dict(observation.get("locator") or {}),
            "message_id": message_id,
        }
    return observations


def _search_ingested_by_tokens(
    user_id, tokens: List[str], limit: int = 4,
    date_window: Optional[Tuple[str, str]] = None,
    context: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Deterministic LanceDB lookup of ingested messages containing the
    query's figure tokens (amounts, model codes). Graph $search handles
    quoted currency amounts unreliably and relevance-buries them, so the
    ingested store is the authoritative leg for exact-figure queries (live
    2026-09-12: the '$5,350.00 – 10% in stock' vendor-cost email sat in the
    store while every live-API form missed it). Lines carry the tokens as
    anchors so the matched figure is guaranteed visible (see
    _ingested_line_from_row). Fault-isolated; [] on anything."""
    out: List[str] = []
    if not tokens:
        return out
    try:
        rows = _match_rows_by_figure_tokens(
            _comms_store_records(), tokens, limit=limit,
            date_window=date_window
        )
        for i, row in enumerate(rows):
            if isinstance(context, dict):
                existing = context.setdefault("_source_observations", [])
                if isinstance(existing, list):
                    existing.extend(
                        ingested_row_source_observations(row, context)
                    )
            out.append(
                _ingested_line_from_row(
                    row,
                    with_body=i < _INGESTED_BODY_LINES,
                    anchors=tokens,
                    # Figure-matched rows carry the whole thread: the amount
                    # the user named is the evidence, and the surrounding
                    # quote (spec sheet, terms, attachments) lives in the
                    # middle a head+tail clip would drop.
                    body_cap=(
                        _INGESTED_BODY_CAP_FULL if i < _INGESTED_FULL_LINES else None
                    ),
                )
            )
    except Exception as e:
        logger.debug(f"ingested figure-token search skipped: {e}")
        return out
    return out


def _search_ingested_by_tokens_observed(
    user_id,
    tokens: List[str],
    limit: int,
    date_window: Optional[Tuple[str, str]],
    context: Dict[str, Any],
) -> List[str]:
    try:
        return _search_ingested_by_tokens(
            user_id,
            tokens,
            limit,
            date_window,
            context=context,
        )
    except TypeError as error:
        if "context" not in str(error):
            raise
        return _search_ingested_by_tokens(
            user_id, tokens, limit, date_window
        )


async def _ingested_mailbox_lines(
    user_id, query, context=None, cap: int = 6, hybrid_min: int = 4
) -> List[str]:
    """Ranked ingested-mailbox lines for a communication lookup — the second
    source every mailbox-shaped search gets. Figure tokens (amounts, model
    codes) lead, then address fragments (query AND recent history) drive the
    deterministic scan — ONE full-table load per distinct address (the same
    address in query and history used to trigger two); the hybrid/semantic
    search only fills slots below ``hybrid_min`` (embedding init + vector
    search was a real contributor to exec timeouts under load, live
    2026-09-06, and free-text live APIs — Graph included — do not reliably
    match sender addresses or nicknames). Fault-isolated: [] on anything."""
    store_lines: List[str] = []
    import re as _re_addr

    # STATED-DATE TIER (same handle as _mailbox_figure_lines): a date the
    # user stated ("sent 9/11 friday") ranks the figure matches when the
    # code matches many rows; the query rewrite keeps codes but drops the
    # date, so the window comes from the current message.
    _window = (
        _stated_date_window(_current_message_text(context) or "")
        or _window_from_iso_date((context or {}).get("mentioned_date"))
    )

    # FIGURE TOKENS LEAD: an amount or model code in the query is the most
    # specific evidence there is — it must not be crowded out of the cap by
    # address lines (live 2026-09-12: old Seguin thread lines filled the
    # mailbox slots while the '$5,350.00' email went unlisted) nor depend on
    # the hybrid leg running. Same off-loop rule as the address scan.
    # A figure-less retry ('try the search again') inherits the most recent
    # user figure query, so a planner rewrite that drops the amount cannot
    # disarm this leg (live 2026-09-13).
    _fig_tokens = _distinctive_figure_phrases(query, limit=_FIGURE_PHRASE_LIMIT)
    # A figure the user did NOT just name (inherited from an earlier turn)
    # ranks BELOW the named participant: when someone says "the thread
    # chandrakant forwarded about the foot shear", a previous turn's $5,350
    # quote must not fill the slots with a different thread (live 2026-09-14).
    _inherited_figs: List[str] = []
    if _fig_tokens:
        for _line in await asyncio.to_thread(
            _search_ingested_by_tokens_observed, user_id, _fig_tokens,
            max(cap - 2, 2), _window, context or {}
        ):
            if _line not in store_lines:
                store_lines.append(_line)
                if len(store_lines) >= cap:
                    break
    else:
        _inherited_figs = _latest_user_figure_phrases(context)

    _addr_haystack = query + " " + " ".join(
        _entry_text(m) for m in ((context or {}).get("history") or [])[-6:]
    )
    # Named people first: "the thread chandrakant forwarded" resolves to his
    # address even when the text carries none, and a named owner is stronger
    # evidence than an incidental address in older history (the live miss had
    # the mailbox slots filled by a different thread's address).
    _addr_order = list(_resolve_named_addresses(query or "", limit=2))
    for _a in _re_addr.findall(r"[\w.+-]+@[\w.-]+", _addr_haystack):
        if _a.lower() not in [x.lower() for x in _addr_order]:
            _addr_order.append(_a)
    _seen_addrs = set()
    for _addr in _addr_order:
        if _addr.lower() in _seen_addrs:
            continue
        _seen_addrs.add(_addr.lower())
        if len(store_lines) >= cap:
            break  # figure lines filled the cap — skip the table walk
        # SYNC-OFF-LOOP: the scan loads and walks the whole comms table
        # (~4s at 3.5k rows, live 2026-09-06) — on the loop it froze every
        # concurrent request for that long, per address.
        for _line in await asyncio.to_thread(
            _search_ingested_by_address, user_id, _addr, 4, query
        ):
            if _line not in store_lines:
                store_lines.append(_line)
                if len(store_lines) >= cap:
                    break
        if len(store_lines) >= cap:
            break

    if _inherited_figs and len(store_lines) < cap:
        # Spare capacity only: the named participant's thread has had its pick.
        for _line in await asyncio.to_thread(
            _search_ingested_by_tokens_observed, user_id, _inherited_figs,
            max(cap - len(store_lines), 2), _window, context or {}
        ):
            if _line not in store_lines:
                store_lines.append(_line)
                if len(store_lines) >= cap:
                    break

    # IDENTIFIERS THAT LIVE INSIDE A FILE — the production lane's version of the
    # general attachment join. This is the leg that reaches the message CARRYING
    # an artifact when the identifier is in neither the message text nor the
    # file name (live 2026-09-15: "find the email thread for f-5216" resolved to
    # the wrong same-subject neighbours because the only message carrying
    # F-5216.pdf names the code nowhere; the document text and the ledger are the
    # join). Runs LAST and under its own budget: the content scan is the most
    # expensive leg here and the caller wraps this lane in a 15s timeout, so it
    # must never be the reason the lane is cut off — on timeout the lines already
    # gathered are returned rather than lost.
    _att_phrases = _fig_tokens or _inherited_figs
    if _att_phrases and len(store_lines) < cap:
        try:
            _att_lines = await asyncio.wait_for(
                # user_id carries the mailbox identity for DIRECTION (see _mail_direction)
                asyncio.to_thread(_attachment_content_hits, _att_phrases, 2, user_id),
                timeout=_ATTACHMENT_LEG_TIMEOUT_S,
            )
        except Exception as e:  # noqa: BLE001 — timeout/absence is not an error
            logger.debug(f"attachment-content lane leg skipped: {e}")
            _att_lines = []
        for _line in _att_lines:
            if len(store_lines) >= cap:
                break
            # Same message may already be listed from the text leg; keep the
            # text line and skip the duplicate rather than listing it twice.
            if any(_line[:120] == existing[:120] for existing in store_lines):
                continue
            store_lines.append(_line)

    if len(store_lines) < hybrid_min:
        try:
            from core.hybrid_search.documents_hybrid import (
                DocumentsHybridSearch,
            )

            store_result = await _hybrid_search_preserving_constraints(
                DocumentsHybridSearch(), query, limit=6, owner_user_id=user_id
            )
            if store_result.get("status") == "failed" and not store_lines:
                # No sibling leg answered and the semantic leg could not run:
                # say so. Returning an empty list here is indistinguishable
                # from "the mailbox has nothing", and the turn then answers
                # with a bounded-sounding absence built on a source that was
                # never read.
                store_lines.append(
                    "- [ingested mailbox] SEARCH UNAVAILABLE — the ingested "
                    "mailbox could not be searched ("
                    + (", ".join((store_result.get("coverage") or {}).get("unavailable") or [])
                       or "required source unreachable")
                    + "); no claim about these messages is supported."
                )
                return store_lines
            for hit in (store_result or {}).get("results") or []:
                if str(hit.get("source") or "") != "communication":
                    continue
                sender = str(hit.get("sender") or "?")
                title = str(hit.get("title") or "")
                snippet = str(hit.get("preview") or "")[:220]
                ts = str(hit.get("as_of") or "")
                line = (
                    f"- [ingested mailbox] From: {sender} | {title} | {snippet} | {ts}"
                )
                if line not in store_lines:
                    store_lines.append(line)
                if len(store_lines) >= cap:
                    break
        except Exception as store_err:
            logger.debug(f"comms-store supplement skipped: {store_err}")
    return store_lines


_PRODUCT_TOKEN_RE = re.compile(
    r"\b(?=[A-Za-z_/-]*\d)(?=[A-Za-z0-9_/-]*[A-Za-z])"
    r"[A-Za-z0-9][A-Za-z0-9_/-]{4,}\b"
)
_STYLED_BODY_BLOCK_CAP = 6000

# Currency amounts across locales and business types: any major-economy
# symbol, ISO code before or after ("CAD 5,350", "5.350,00 EUR"), both
# decimal conventions (1,234.56 en / 1.234,56 de), space-grouped
# thousands (10 000, fr-CA), and Indian lakh grouping (1,00,000). These
# are the tokens a mailbox search must match EXACTLY — per-term
# shredding turns them into noise ("5" "350" "00") and Graph relevance
# buries them.
_CURRENCY_SYMBOLS = "$€£¥₹₩₽₺"
_CURRENCY_CODE_RE = (
    r"(?:USD|CAD|EUR|GBP|INR|JPY|AUD|NZD|CHF|CNY|HKD|SGD|MXN|BRL|ZAR"
    r"|SEK|NOK|DKK|PLN|AED|SAR|TRY|RUB|KRW|ILS|TWD|THB|IDR|VND|PHP|MYR)"
)
# Separator-class-aware amount matching (2026-09-13 review): the space-
# grouped form is also how phone numbers, dates and plain quantities render
# ("+1 555 123 4567", "10 000 units", "12 345"), so it requires an ADJACENT
# currency signal (symbol or ISO code); comma/dot-grouped amounts stay
# allowed without one but are screened for phone-shaped digit runs and
# version/section contexts below (the phrase feeds a quoted Graph search
# with boost=len(phrase) AND an ALL-tokens-required store scan — one junk
# token crowds out or zeroes the true email).
_AMOUNT_PHRASE_RE = re.compile(
    # 1) Indian lakh/crore grouping first — the bare-symbol branch below
    #    would otherwise eat its leading group as a decimal ("₹1,00" of
    #    "₹1,00,000").
    rf"(?:{_CURRENCY_CODE_RE}\s*)?[{_CURRENCY_SYMBOLS}]?\s*"
    rf"\d{{1,2}}(?:,\d{{2}})+,\d{{3}}(?:\.\d{{1,2}})?\b"
    # 2) Space-grouped thousands WITH a leading currency signal.
    rf"|(?:{_CURRENCY_CODE_RE}\s*|[{_CURRENCY_SYMBOLS}]\s*)"
    rf"\d{{1,3}}(?:\s\d{{3}})+(?:[.,]\d{{1,2}})?(?:\s*{_CURRENCY_CODE_RE})?\b"
    # 3) Space-grouped thousands with a TRAILING ISO code ("10 000 CAD").
    rf"|\d{{1,3}}(?:\s\d{{3}})+(?:[.,]\d{{1,2}})?\s*{_CURRENCY_CODE_RE}\b"
    # 4) Comma-grouped (en-US/CA amounts).
    rf"|(?:{_CURRENCY_CODE_RE}\s*)?[{_CURRENCY_SYMBOLS}]?\s*"
    rf"\d{{1,3}}(?:,\d{{3}})+(?:[.,]\d{{1,2}})?(?:\s*{_CURRENCY_CODE_RE})?\b"
    # 5) Dot-grouped (EU thousands, "5.350,00").
    rf"|(?:{_CURRENCY_CODE_RE}\s*)?[{_CURRENCY_SYMBOLS}]?\s*"
    rf"\d{{1,3}}(?:\.\d{{3}})+(?:,\d{{1,2}})?(?:\s*{_CURRENCY_CODE_RE})?\b"
    # 6) Bare currency symbol.
    rf"|[{_CURRENCY_SYMBOLS}]\s*\d+(?:[.,]\d{{1,2}})?"
)
_AMOUNT_TRIM_RE = re.compile(
    rf"^(?:{_CURRENCY_CODE_RE}\s*)?[{_CURRENCY_SYMBOLS}]?\s*"
    rf"|\s*(?:{_CURRENCY_CODE_RE})?$"
)
# Document-structure words that commonly precede NON-amount digit groups
# ("version 1.234", "section 3.456") — cheap preceding-word screen.
_FIG_CONTEXT_RE = re.compile(
    r"\b(?:version|ver|rev|v|section|sect|sec|paragraph|para|page|fig"
    r"|figure|step|phase|clause|chapter|appendix|serial)\s*[.:#]?\s*$",
    re.IGNORECASE,
)
# Digits/separators of one contiguous number-ish run (no spaces — two
# genuine amounts separated by a space must not merge into one "run").
_DIGIT_RUN_CHARS = ".,+-()"
_ADDR_IN_QUERY_RE = re.compile(r"[\w.+-]+@[\w.-]+")
# ONE figure-phrase limit for every consumer (the _collect/resolve ladder
# used to cap at 2 while the store scan capped at 3 — one deterministic
# rule, parametrized once).
_FIGURE_PHRASE_LIMIT = 3
# Phrase-search rank boost cap: junk 13-char phone-shaped phrases used to
# outrank genuine term hits via boost=len(phrase).
_PHRASE_BOOST_CAP = 12


def _run_digits(text: str, start: int, end: int) -> str:
    """Digits of the contiguous number-ish run AROUND text[start:end]
    (digits joined by .,+-() — never spaces, so two genuine amounts
    separated by a space never merge). '1,555,123' inside '1,555,123,4567'
    yields 11 digits, exposing the phone shape the regex's \\b backtrack
    would otherwise hide."""
    l, r = start, end
    while l > 0 and (text[l - 1].isdigit() or text[l - 1] in _DIGIT_RUN_CHARS):
        l -= 1
    while r < len(text) and (text[r].isdigit() or text[r] in _DIGIT_RUN_CHARS):
        r += 1
    return re.sub(r"\D", "", text[l:r])


def _is_phone_shaped(text: str, start: int, end: int) -> bool:
    """NANP phone shape: 10 digits, or 11 starting with '1'."""
    digits = _run_digits(text, start, end)
    return len(digits) == 10 or (len(digits) == 11 and digits.startswith("1"))


def _distinctive_figure_phrases(
    text: str, limit: int = _FIGURE_PHRASE_LIMIT
) -> List[str]:
    """Exact-form search phrases for the query's distinctive evidence:
    currency amounts and product/model codes, across locales and
    industries. 'CAD 5,350.00', '€ 5.350,00', '₹1,00,000' and '$ 5,350'
    all reduce to the bare amount ('5,350.00', '5.350,00', '1,00,000') —
    bodies render symbols and codes inconsistently, and the store-side
    comparison is separator-insensitive. Small bare numbers are NOT
    distinctive and are skipped. False-positive screens (2026-09-13):
    space-grouped runs need a currency signal; phone-shaped digit runs and
    version/section contexts never become figure tokens."""
    out: List[str] = []
    text = text or ""
    for m in _AMOUNT_PHRASE_RE.finditer(text):
        raw = m.group(0)
        phrase = _AMOUNT_TRIM_RE.sub("", raw).strip()
        has_currency = phrase != raw.strip()
        if not has_currency:
            if _is_phone_shaped(text, m.start(), m.end()):
                continue
            if _FIG_CONTEXT_RE.search(text[max(0, m.start() - 20):m.start()]):
                continue
        if len(phrase) >= 4 and phrase not in out:
            out.append(phrase)
    for m in _PRODUCT_TOKEN_RE.finditer(text):
        tok = m.group(0)
        if tok not in out:
            out.append(tok)
    return out[:limit]


def _latest_user_figure_phrases(
    context: Optional[Dict[str, Any]], limit: int = _FIGURE_PHRASE_LIMIT
) -> List[str]:
    """Figure phrases from the most recent USER turn that carries one — the
    referent for 'try the search again'-style turns whose own text names no
    amount. Assistant replies are skipped deliberately: they echo every
    figure the conversation ever mentioned, so harvesting them would aim
    the deterministic scan at stale amounts (live 2026-09-13: the canvas
    history held $7,519.00 / $3,500.00 / $4,000.00 assistant echoes while
    the user's target was the '$ 5,350.00 – 10%' quote)."""
    for entry in reversed((context or {}).get("history") or []):
        if not isinstance(entry, dict):
            continue
        role = str(entry.get("role") or "").lower()
        if role and role != "user":
            continue
        if not role and "message" in entry:
            # Session shape {message, response}: the response side is the
            # assistant's echo of every figure ever mentioned — user side only.
            text = str(entry.get("message") or "")
        else:
            text = _entry_text(entry)
        phrases = _distinctive_figure_phrases(text, limit=limit)
        if phrases:
            return phrases
    return []


#: name-hint → addresses, built from the comms store's sender/recipient
#: columns. Cheap (7k rows, 0.01s) but rebuilt per query at most once per TTL.
_PEOPLE_INDEX: Dict[str, Any] = {}
_PEOPLE_INDEX_TTL_S = float(os.getenv("ATOM_PEOPLE_INDEX_TTL_S", "60") or 60)


def _people_index() -> Dict[str, List[str]]:
    """``name-hint → [addresses]`` from every sender/recipient in the store.

    The mailbox's own identity map: 'chandrakant' → chandrakant@brennan.ca,
    'joel' → joelseguin@seguinmach.com. Built from the store rather than from
    any hardcoded roster (per-install identity is DATA — CLAUDE.md invariant
    #4), short-TTL cached, and fault-isolated to {}."""
    import time as _time

    now = _time.monotonic()
    hit = _PEOPLE_INDEX.get("cache")
    if hit and now - hit[0] < _PEOPLE_INDEX_TTL_S:
        return hit[1]
    index: Dict[str, List[str]] = {}
    try:
        addr_re = re.compile(r"[\w.+-]+@[\w.-]+")
        for row in _comms_store_records():
            blob = f"{row.get('sender') or ''} {row.get('recipient') or ''}"
            for addr in addr_re.findall(blob):
                local = addr.lower().split("@", 1)[0]
                index.setdefault(local, [])
                if addr.lower() not in index[local]:
                    index[local].append(addr.lower())
    except Exception as e:  # noqa: BLE001
        logger.debug(f"people index unavailable: {e}")
        index = {}
    _PEOPLE_INDEX["cache"] = (now, index)
    return index


#: Local-parts that name a FUNCTION, not a person — never resolved as people.
_GENERIC_MAILBOX_WORDS = frozenset({
    "email", "mail", "emails", "info", "sales", "support", "admin", "contact",
    "team", "hello", "office", "accounts", "account", "billing", "service",
    "webmaster", "help", "shop", "store", "orders", "order", "noreply",
    "notifications", "notification", "marketing", "enquiries", "inquiries",
    "general", "reception", "desk", "news", "updates", "alerts", "system",
    "postmaster", "no-reply", "donotreply", "customerservice", "hr", "jobs",
})


def _extract_named_people(message: str, limit: int = 2) -> List[str]:
    """Person names the USER wrote, as name-hints to resolve against the store.

    'check the email thread chandrakant forwarded to me' names its owner
    directly — often in lowercase, which is why capitalisation is NOT the
    filter. Precision comes from the store instead: a word counts only when it
    is a local-part of an address that actually appears in the mailbox, so
    'the thread forwarded to me' resolves to nobody and this never invents a
    person. Longest match first, so a full first name beats a coincidental
    substring."""
    if not message:
        return []
    index = _people_index()
    if not index:
        return []
    words = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z.'-]{3,}", message or "")}
    # Generic mailbox local-parts are not people: 'email@…', 'sales@…',
    # 'info@…' would otherwise resolve the word "email" in any ordinary
    # sentence into a mailbox scan.
    words -= _GENERIC_MAILBOX_WORDS
    hits = [hint for hint in index if hint in words]
    # Longest first: 'chandrakant' over a shorter accidental match.
    hits.sort(key=len, reverse=True)
    return hits[:limit]


def _resolve_named_addresses(
    message: str, limit: int = 2, per_name: int = 1
) -> List[str]:
    """Addresses for the people the message NAMES — the missing bridge from
    'who the user said' to 'which rows to read'.

    Live 2026-09-14: the user asked for "the email thread chandrakant
    forwarded to me about the foot shear". The mailbox legs key off addresses
    found in the query/history TEXT, and the conversational history carried a
    different thread's address — so the chandrakant thread was never scanned,
    even though every one of his messages is filed under one address. No new
    keyword rules: this resolves a NAME to the store's own address for it."""
    index = _people_index()
    out: List[str] = []
    for hint in _extract_named_people(message, limit=limit):
        for addr in (index.get(hint) or [])[:per_name]:
            if addr not in out:
                out.append(addr)
    return out


def _candidate_addresses(user_id, query, context=None, limit: int = 3) -> List[str]:
    """Email addresses named in the query or the last few history turns —
    the same haystack _ingested_mailbox_lines uses, so the styled-base
    lookup agrees with the listing about WHO the conversation is about."""
    import re as _re_addr

    hay = (query or "") + " " + " ".join(
        _entry_text(m) for m in ((context or {}).get("history") or [])[-6:]
    )
    out: List[str] = []
    for addr in _re_addr.findall(r"[\w.+-]+@[\w.-]+", hay):
        if addr.lower() not in [x.lower() for x in out]:
            out.append(addr.lower())
        if len(out) >= limit:
            break
    # A NAME the user wrote resolves through the store's own identity map even
    # when no address appears anywhere in the text.
    for addr in _resolve_named_addresses(query or "", limit=2):
        if addr not in out:
            out.append(addr)
        if len(out) >= limit:
            break
    return out


def _latest_styled_ingested(user_id, addresses: List[str]) -> Optional[Dict[str, str]]:
    """Newest ingested message among ``addresses`` carrying style-bearing
    raw HTML. Ingestion persists every comm app's original markup under
    metadata.html_body (core.communication_styling, store choke point) —
    this surfaces it so the model can base a NEW draft on the REAL styled
    message instead of retyping from a 220-char text snippet. Lance filter
    on the (now internal) store, off-loop; fault-isolated → None."""
    if not addresses:
        return None
    try:
        import json as _json

        rows = sorted(
            _comms_store_records(),
            key=lambda r: str(r.get("timestamp") or ""),
            reverse=True,
        )
        for row in rows:
            blob = (str(row.get("sender") or "") + " " + str(row.get("recipient") or "")).lower()
            if not any(a in blob for a in addresses):
                continue
            meta = row.get("metadata")
            if isinstance(meta, str):
                try:
                    meta = _json.loads(meta)
                except Exception:
                    continue
            html = (meta or {}).get("html_body") if isinstance(meta, dict) else None
            if html and "<" in str(html):
                return {
                    "sender": str(row.get("sender") or "?"),
                    "subject": str(row.get("subject") or ""),
                    "html": str(html)[:_STYLED_BODY_BLOCK_CAP],
                }
        return None
    except Exception as e:
        logger.debug(f"styled ingested body lookup skipped: {e}")
        return None


def _styled_base_section(styled: Optional[Dict[str, str]]) -> str:
    """Prompt section that hands the model a real styled message as a draft
    BASE. Copying the markup (not retyping from a snippet) is the point —
    the canvas and send path preserve raw HTML end to end."""
    if not styled:
        return ""
    return (
        f"\n\nSTYLED HTML BODY — newest styled message matching this lookup "
        f"(From: {styled.get('sender')} | {str(styled.get('subject') or '')[:90]}). "
        "To base a NEW draft on it: copy this markup as the canvas body and edit "
        "the wording in place; keep the styling tags intact (the canvas and send "
        "path preserve raw HTML):\n"
        + str(styled.get("html") or "")
    )


def _graph_styled_fallback(emails: List[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """Top-ranked live Graph hit whose body is styled HTML — the base when
    the ingested store has no styled copy for this participant."""
    try:
        from core.communication_styling import has_style_markup
    except Exception:
        return None
    for e in emails[:2]:
        body = e.get("body") or {}
        content = str(body.get("content") or "")
        if str(body.get("contentType") or "").lower() == "html" and has_style_markup(content):
            return {
                "sender": (
                    ((e.get("from_field") or {}).get("emailAddress") or {}).get("address")
                    or "?"
                ),
                "subject": str(e.get("subject") or ""),
                "html": content[:_STYLED_BODY_BLOCK_CAP],
            }
    return None


def _outlook_verified_web_link(email: Dict[str, Any]) -> str:
    """A provider-returned Outlook ``webLink``, only when it is a clean
    public URL under the existing URL pattern. Never synthesized and never
    fetched: this is a display source for a matching row, not a permission
    grant."""
    if not isinstance(email, dict):
        return ""
    return _web_search_result_url(email.get("web_link"))


# Outlook body hydration. Graph $search returns a fixed property subset:
# the body field is OMITTED and bodyPreview holds only the first 255 chars
# (Microsoft's documented pattern for the full body is a follow-up
# GET /me/messages/{id}). The tool listing's 200-char clip then shrank that
# window further, so quoted/forwarded thread content was structurally
# invisible (live 2026-09-09: Roman Yershov's machine listing sat below the
# signature of the Sep 8 "Fw: Used Equipment sell" forward — the agent
# answered from previews and told the user the thread "needs to be opened
# in full" with no tool to do it). Same shape the file-storage legs already
# have: search → read.
_OUTLOOK_SEARCH_HYDRATE = 3     # full bodies fetched on every search
_OUTLOOK_READ_HYDRATE = 4      # intent=read: more hits, larger caps
_OUTLOOK_SEARCH_BODY_CAP = 3500
_OUTLOOK_READ_BODY_CAP = 5000
# EXPLICIT id-directed reads (2026-09-22): the user/planner asked for THESE
# messages by id, so a much larger per-body budget applies than for search
# listings — the middle of a long quoted thread (product links, prices) is
# exactly what an id-directed read is FOR. Truncation is still marked.
_OUTLOOK_DIRECT_READ_BODY_CAP = 20000
# Per-ID fetch waves: bounded batches with a real per-wave timeout. An email
# body can take seconds; a slow wave must not eat the whole leg budget, and
# must not lose the outcomes of IDs that DID finish (asyncio.wait on
# individual tasks, never wait_for around a gather).
_OUTLOOK_READ_WAVE = 6
#: A Graph message id is 60+ base64url chars and MAY contain '=' padding.
#: The renderer emits ids verbatim; this parser only matches tokens of that
#: shape and then validates them against conversation handles or the user's
#: own message — an unrelated long token fails validation, never a fetch.
_MAIL_ID_TOKEN_RE = re.compile(r"[A-Za-z0-9_\-=/]{40,}")
_MAIL_ID_STRIP = ".,;:)\"'»"
# Ingested-store listing lines: how many of the top ranked rows carry a
# FULL body, and the per-body cap (head+tail). The store is the
# deterministic source Graph's relevance ranking keeps failing to be.
#
# The small cap is a FLOOR for the deeper rows only: stored threads run to
# 79k chars (3,395 of 7,009 live messages exceed 2,500) and a head+tail clip
# of a quoted thread hides exactly the middle an agent is asked about — the
# live 2026-09-13 Seguin turn answered "the $5,350.00 figure isn't visible in
# what came back" from a clipped body while the full text sat in the store.
# The TOP `_INGESTED_FULL_LINES` ranked rows therefore carry their whole body
# up to `_INGESTED_BODY_CAP_FULL`, so one long thread cannot consume the
# whole evidence budget while the thread that actually matched stays
# readable. Every line also carries its `full: knowledge/conversations/<id>`
# VFS path, so even a capped remainder is one documents.cat away.
#: Hard budget for the attachment-content lane leg. The orchestrator wraps
#: the whole mailbox lane in ~15s, so this leg must yield rather than be the
#: reason a lookup comes back empty (a timeout returns the lines already
#: gathered). Warm, the leg costs ~0.01s; cold, ~2s.
_ATTACHMENT_LEG_TIMEOUT_S = float(
    os.getenv("ATOM_ATTACHMENT_LEG_TIMEOUT_S", "3") or 3
)

_INGESTED_BODY_LINES = 2
_INGESTED_BODY_CAP = 2500
_INGESTED_FULL_LINES = int(os.getenv("ATOM_INGESTED_FULL_BODY_LINES", "1") or 1)
# 32k chars ≈ 8k tokens for the ONE best-ranked row — it renders **98.9% of the
# live store's messages in full** (6,933 of 7,009; the remainder are 67k–79k
# mega-threads) and is only ever spent when a mailbox search actually matched.
# Anything past it still shows the match window (see _fig_match_window) plus
# the VFS citation.
_INGESTED_BODY_CAP_FULL = int(
    os.getenv("ATOM_INGESTED_FULL_BODY_CAP", "32000") or 32000
)
# A bare Graph item id (60+ base64url chars) on a read intent is fetched
# directly; prose queries re-run the ranked search instead.
_GRAPH_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{60,}$")


def _graph_body_text_capped(msg: Dict[str, Any], cap: int) -> "tuple[str, bool]":
    """(plain text, truncated) of a full Graph message, head+tail capped.

    Long bodies keep BOTH ends: quoted originals sit BELOW the newest text in
    top-posted replies, so a head-only clip would re-create the exact
    blindness the hydration exists to fix. The truncated flag is HONEST
    rendering state — a capped body is an EXCERPT, never a complete fetch,
    and callers must mark it as such (the 2026-09-22 guardrail: lineage
    acceptance establishes relevance, never completeness). Never raises."""
    from core.communication_styling import html_to_text

    body = (msg or {}).get("body") or {}
    content = str(body.get("content") or "")
    if str(body.get("contentType") or "").lower() == "html":
        content = html_to_text(content)
    content = content.strip()
    if len(content) > cap:
        head = int(cap * 0.6)
        content = (
            content[:head]
            + "\n[…middle of this quoted thread elided…]\n"
            + content[-(cap - head):]
        )
        return content, True
    return content, False


def _graph_body_text(msg: Dict[str, Any], cap: int) -> str:
    """Plain text only — compatibility wrapper over
    :func:`_graph_body_text_capped` for callers that don't need the
    truncation flag."""
    text, _truncated = _graph_body_text_capped(msg, cap)
    return text


async def _outlook_full_bodies(
    user_id: Optional[str], emails: List[Dict[str, Any]], top_n: int, cap: int
) -> Dict[str, Dict[str, Any]]:
    """id → {"text", "truncated", "outcome"} for the top-ranked search hits,
    fetched with the documented per-message GET. Fetch failures degrade that
    message to a preview line (which carries its message_id, so the read can
    be retried by id); the block's tail reports what remains unread."""
    from integrations.outlook_service import outlook_service

    async def _one(eid: str):
        try:
            msg = await outlook_service.get_email_by_id(user_id=user_id, email_id=eid)
        except Exception as body_err:
            logger.warning(
                f"outlook body hydration failed (id {str(eid)[:24]}…): {body_err}"
            )
            return eid, None
        text, truncated = _graph_body_text_capped(msg, cap)
        return eid, ({"text": text, "truncated": truncated} if text else None)

    pairs = await asyncio.gather(
        *(_one(e["id"]) for e in emails[:top_n] if e.get("id"))
    )
    return {eid: meta for eid, meta in pairs if meta}


def _extract_mail_ids(query: str) -> List[str]:
    """Message-id tokens in a read query, order-preserving, deduped.

    The charset INCLUDES '=' (Graph ids carry base64 padding — live 2026-09-22
    observation) and '/'. Trailing punctuation is stripped so prose around an
    id never corrupts it. Shape alone does NOT authorize a fetch — callers
    validate against conversation handles or the user's own message."""
    ids: List[str] = []
    for m in _MAIL_ID_TOKEN_RE.finditer(query or ""):
        token = m.group(0).rstrip(_MAIL_ID_STRIP)
        if token and token not in ids:
            ids.append(token)
    return ids


def _validate_mail_ids(
    ids: List[str], context: Optional[Dict[str, Any]]
) -> "tuple[List[str], Dict[str, str]]":
    """Split ids into (allowed, rejected{id: reason}).

    Enforced only when the caller identifies the chat lane — ``context``
    carrying the user's message or the conversation's known handles. Bare
    harnesses (context={} / None) keep the legacy accept behaviour, which the
    dedicated validation tests cover separately. Allowed = conversation
    handles (pending ∪ read) ∪ ids verbatim in the CURRENT user message (a
    user-pasted id is explicit authorization, and the provider call stays
    user-scoped regardless)."""
    if not ids:
        return [], {}
    message = str((context or {}).get("message") or "")
    known = (context or {}).get("known_mail_handles") or []
    if not message and not known:
        return list(ids), {}
    allowed_set = {str(h.get("id") or h) for h in known if isinstance(h, dict)} | {
        str(h) for h in known if not isinstance(h, dict)
    }
    allowed: List[str] = []
    rejected: Dict[str, str] = {}
    for eid in ids:
        if eid in allowed_set or eid in message:
            allowed.append(eid)
        else:
            rejected[eid] = (
                "not among this conversation's message handles and not in "
                "your message — not fetched")
    return allowed, rejected


def outlook_source_observations(
    email: Dict[str, Any],
    body: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    text = str((body or {}).get("text") or "")
    if not text.strip():
        return []
    from core.workbook_read_artifact import (
        extract_field_requests,
        extract_targets,
        observations_from_text,
    )

    ctx = context or {}
    message = str(ctx.get("message") or "")
    subject = str((email or {}).get("subject") or "")
    requested_entities = [
        str(item)
        for item in ctx.get("requested_targets") or []
        if str(item).strip()
    ]
    if not requested_entities:
        requested_entities = extract_targets(
            message, [subject, str(ctx.get("query") or "")]
        )
    requested_fields = extract_field_requests([
        message,
        subject,
        str(ctx.get("query") or ""),
    ])
    if not requested_fields and re.search(
        r"[$€£¥₹₩₽₺]\s*\d|\b(?:price|quote|cost)\b",
        text,
        re.IGNORECASE,
    ):
        requested_fields = ["price"]
    source = {
        "source_id": str((email or {}).get("id") or "outlook-message"),
        "source_type": "message",
        "version": str((email or {}).get("id") or "outlook-message"),
        "subject": subject,
        "sender": (email or {}).get("sender"),
        "sender_name": (email or {}).get("sender_name"),
        "display_name": (email or {}).get("display_name"),
        "received_date_time": (email or {}).get("received_date_time"),
    }
    return observations_from_text(
        text,
        requested_entities=requested_entities,
        requested_fields=requested_fields,
        source=source,
        verification="excerpt" if (body or {}).get("truncated") else "verified",
    )


async def _outlook_read_by_ids(
    user_id: Optional[str],
    ids: List[str],
    cap: int,
    *,
    budget_seconds: float = 20.0,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Per-ID direct reads with honest, structured outcomes.

    Validation happens BEFORE any provider call (rejected ids cost nothing).
    Fetches run in bounded WAVES of :data:`_OUTLOOK_READ_WAVE`: each ID is an
    individual task writing its outcome into a shared dict, awaited with
    ``asyncio.wait`` under a REAL per-wave timeout — a slow wave cannot eat
    the leg budget, and the outcomes of IDs that finished before the timeout
    survive cancellation (wait_for around a gather would discard them).

    Outcome vocabulary (structured, never inferred from prose):
      full | excerpt | failed | timed_out (started, didn't finish) |
      not_attempted (never scheduled — budget) | rejected (validation)."""
    from integrations.outlook_service import outlook_service

    outcomes: Dict[str, Dict[str, Any]] = {}
    allowed, rejected = _validate_mail_ids(ids, context)
    for eid, reason in rejected.items():
        outcomes[eid] = {"outcome": "rejected", "text": "", "detail": reason}

    deduped: List[str] = []
    for eid in allowed:
        if eid not in deduped and eid not in outcomes:
            deduped.append(eid)

    async def _one(eid: str) -> "tuple[str, Dict[str, Any]]":
        try:
            msg = await outlook_service.get_email_by_id(
                user_id=user_id, email_id=eid)
        except Exception as fetch_err:  # noqa: BLE001 — per-ID fault isolation
            return eid, {"outcome": "failed", "text": "",
                         "detail": f"fetch error: {str(fetch_err)[:160]}"}
        if not msg:
            return eid, {"outcome": "failed", "text": "",
                         "detail": "message not retrievable (deleted, "
                                   "moved, or no access)"}
        text, truncated = _graph_body_text_capped(msg, cap)
        if not text:
            return eid, {"outcome": "failed", "text": "",
                         "detail": "message retrieved but body empty"}
        return eid, {
            "outcome": "excerpt" if truncated else "full",
            "text": text,
            "detail": "",
            "email": {
                "id": str(msg.get("id") or eid),
                "subject": str(msg.get("subject") or ""),
                "sender": msg.get("sender"),
                "sender_name": msg.get("sender_name"),
                "display_name": msg.get("display_name"),
                "received_date_time": msg.get("received_date_time"),
            },
        }

    loop = asyncio.get_event_loop()
    deadline = loop.time() + max(1.0, float(budget_seconds))
    pending = list(deduped)
    while pending:
        wave, pending = pending[:_OUTLOOK_READ_WAVE], pending[_OUTLOOK_READ_WAVE:]
        remaining = deadline - loop.time()
        if remaining <= 0:
            for eid in wave:
                outcomes[eid] = {
                    "outcome": "not_attempted", "text": "",
                    "detail": "budget exhausted before this fetch started"}
            continue
        tasks = {eid: asyncio.ensure_future(_one(eid)) for eid in wave}
        done, unfinished = await asyncio.wait(
            tasks.values(), timeout=min(remaining, 15.0))
        for t in unfinished:
            t.cancel()
        if unfinished:
            # Reap cancellations so nothing leaks; outcomes already written
            # by finished tasks are unaffected.
            await asyncio.gather(*unfinished, return_exceptions=True)
        for eid, task in tasks.items():
            if task in done and not task.cancelled() and task.exception() is None:
                outcomes[eid] = task.result()[1]
            elif eid not in outcomes:
                # The task was STARTED (scheduled + fetch begun) — a timeout,
                # never a "not attempted".
                outcomes[eid] = {
                    "outcome": "timed_out", "text": "",
                    "detail": "fetch did not finish within the wave budget"}
    return outcomes


_HEX_COLOR_RE = re.compile(r"^[0-9A-Fa-f]{6}$")


def _product_tokens(text: str, min_len: int = 5, skip_hexlike: bool = False,
                    limit: int = 3, skip_pathlike: bool = False) -> List[str]:
    """Identifier candidates for exact-copy lookups: tokens that MIX letters
    with digits — the one shape every industry's catalog codes share (model
    numbers 'WG350DSAV', electronics parts 'LM358', chemical catalog
    'S318500', apparel SKUs 'NK-AQ0818', invoice refs 'INV-2024-118') and
    that prose, years, prices and quantities never do. Pure-digit tokens are
    excluded by the same logic. ``skip_hexlike`` drops 6-hex-digit tokens
    (canvas HTML style attributes like #1F3864 are layout noise; a genuine
    hex-shaped code from user-typed text still passes). ``skip_pathlike``
    drops tokens containing '/' — URL paths match the code shape (letters,
    digits, '/') but are never catalog codes, and appended to a live item
    search they blow provider value caps and AND-queries (live 2026-09-13,
    canvas a1a13834: a brennan.ca product-URL path became a 59-char
    'identifier' and pushed the Zoho search_text past its 100-char cap —
    HTTP 400 code 15 on every attempt, before auth). Order-preserving
    dedupe, capped at ``limit``."""
    out: List[str] = []
    for m in _PRODUCT_TOKEN_RE.finditer(text or ""):
        tok = m.group(0)
        if len(tok) < min_len or tok in out:
            continue
        if skip_hexlike and _HEX_COLOR_RE.match(tok):
            continue
        if skip_pathlike and "/" in tok:
            continue
        out.append(tok)
        if len(out) >= limit:
            break
    return out


def _nearest_column_map(
    lance: Any, doc_id: str, match_ord: int, window: int = 10,
) -> str:
    """Column-heading map for a matched workbook row. The ev4 extraction
    serializes each sheet's headers once ('COLS: A=Model | I=US LIST | …')
    and rows positionally ('R17 | WG350DSAV | … | 14145 | …') — the row
    chunk carries its ROW number but not the column names, so a coordinate
    answer ('row 17, column I — US LIST') needs the sheet's schema line
    rejoined. Workbooks store sheets sequentially, so the nearest
    PRECEDING COLS line in the same family is the matched row's schema
    (capped: a match far past it may belong to the next sheet — beyond the
    window the map is omitted rather than misattributed). '' when absent."""
    try:
        tbl = lance.to_table(
            filter=(f"id LIKE '{doc_id}::c%' AND text LIKE '%COLS:%'"),
            columns=["id", "text"],
        )
        best_ord, best_text = None, ""
        for r in tbl.to_pylist():
            raw = str(r.get("id") or "")
            try:
                o = int(raw.rsplit("::c", 1)[1])
            except (IndexError, ValueError):
                continue
            if o < match_ord and (best_ord is None or o > best_ord):
                best_ord, best_text = o, str(r.get("text") or "")
        if best_ord is None or match_ord - best_ord > window:
            return ""
        pos = best_text.find("COLS:")
        line = best_text[pos:]
        line = line.split("\n", 1)[0].strip()
        return line[:400]
    except Exception:  # noqa: BLE001 — the map is best-effort context
        return ""


def _search_ingested_by_exact_token(user_id, query, skip_ids=None, limit=3):
    """Deterministic ingested-copy lookup for identifier tokens in the
    query (model numbers, SKUs, part/catalog codes — _product_tokens for the
    shape). Vector search and lexical analyzers both mangle these: the row
    carrying the code sits mid-file among numeric columns and never cracks
    the top-8 (live 2026-09-04: 'Consolidated Price List WG350DSAV' returned
    the workbook's head chunks while the row sat in chunk c2213 of 3,797).
    A containment scan finds it exactly — the same repair pattern addresses
    get from _search_ingested_by_address. Diverse by document: at most one
    excerpt per source document, so a code appearing in several files shows
    each file rather than three chunks of one. Fault-isolated; [] on
    anything."""
    out: List[str] = []
    seen_rows: List[str] = []
    seen_docs: set = set()
    try:
        import json as _json
        import lancedb

        tokens = _product_tokens(query or "", min_len=5)
        if not tokens:
            return out
        base = Path(__file__).resolve().parent.parent / "data" / "atom_memory"
        lance = (lancedb.connect(str(base / "default"))
                 .open_table("documents").to_lance())
        for tok in tokens:
            # The same code is written both ways — prose hyphenates
            # ("WG-350DSAV") while the stored cell carries the bare form
            # ("WG350DSAV"); scan both spellings or the identifying row is
            # missed in favor of lookalike records.
            variants = [tok]
            bare = tok.replace("-", "")
            if bare != tok and bare not in variants:
                variants.append(bare)
            for variant in variants:
                safe = variant.replace("'", "''")
                tbl = lance.to_table(
                    filter=f"text LIKE '%{safe}%'",
                    columns=["id", "text", "metadata", "source"],
                )
                for row in tbl.to_pylist():
                    rid = str(row.get("id") or "")
                    if skip_ids and rid in skip_ids:
                        continue
                    if rid in seen_rows:
                        continue
                    doc = rid.split("::")[0]
                    if doc and doc in seen_docs:
                        continue
                    try:
                        md = _json.loads(row.get("metadata") or "{}")
                    except Exception:  # noqa: BLE001 — metadata is best-effort
                        md = {}
                    name = (md.get("file_name") or str(row.get("source") or "")
                            or "ingested file")
                    ingested_on = str(md.get("ingested_at") or "")[:10]
                    fresh = f" — ingested {ingested_on}" if ingested_on else ""
                    text = str(row.get("text") or "")
                    idx = text.upper().find(variant.upper())
                    if idx < 0:
                        idx = text.upper().find(tok.upper())
                    start = max(0, idx - 160)
                    excerpt = text[start:idx + 340].replace("\n", " | ")
                    # Column map for coordinate answers ("which row and
                    # column heading holds X?"): the row chunk carries the
                    # R# number; the sheet's schema line carries the names.
                    col_map = ""
                    if "::c" in rid:
                        try:
                            match_ord = int(rid.rsplit("::c", 1)[1])
                            col_map = _nearest_column_map(
                                lance, doc, match_ord)
                        except (IndexError, ValueError):
                            col_map = ""
                    coord = f" [sheet column map: {col_map}]" if col_map else ""
                    out.append(
                        f"- [document: {name}{fresh}] EXACT MATCH for '{tok}': "
                        f"…{excerpt}…{coord}"
                    )
                    seen_rows.append(rid)
                    if doc:
                        seen_docs.add(doc)
                    if len(out) >= limit:
                        return out
    except Exception as e:  # noqa: BLE001 — fault-isolated by contract
        logger.debug(f"ingested exact-token search skipped: {e}")
    return out


def _best_content_excerpt(content: str, query: str, width: int = 500) -> str:
    """Top non-overlapping windows of `content`, ranked by coverage and
    frequency of the corpus's terms. Single-row documents (file ingests store
    ONE LanceDB row) expose ~200-char previews to the model — always the
    document HEAD, so anything mid-file (pricing tabs, formulas) was
    invisible even though stored. One window is not enough: a query naming
    the file ("Consolidated Price List 2019") scores its head highest while
    the asked-about content sits mid-file — so show the best two regions.
    Terms come from the query PLUS recent conversation (callers pass both):
    the user's phrasing ("how is Full Cost calculated") carries the words
    that actually locate the region."""
    content = content.strip()
    if len(content) <= width:
        return content
    # 4+ chars: drop stopwords ("the", "how") whose frequency drowns real
    # signal in the freq term; keep "2019", "cost", "tool".
    terms: List[str] = []
    for t in re.findall(r"[a-z0-9]{4,}", (query or "").lower()):
        if t not in terms:
            terms.append(t)
    terms = terms[:12]
    lower = content.lower()
    step = max(width // 2, 1)
    scored = []
    for s in range(0, len(content) - width, step):
        window = lower[s : s + width]
        coverage = sum(1 for t in terms if t in window)
        freq = sum(window.count(t) for t in terms)
        scored.append((coverage, freq, s))
    scored.sort(key=lambda x: (-x[0], -x[1], x[2]))
    picked: List[int] = []
    for coverage, freq, s in scored:
        if all(abs(s - p) >= width for p in picked):
            picked.append(s)
        if len(picked) >= 2:
            break
    picked.sort()
    parts = []
    for s in picked:
        excerpt = content[s : s + width]
        prefix = "[…earlier content skipped…] " if s > 0 else ""
        suffix = " […more below…]" if s + width < len(content) else ""
        parts.append(prefix + excerpt + suffix)
    return "\n".join(parts)


def _memory_store_base() -> Path:
    """The communication/agent memory LanceDB root, resolved the same way the
    ingestion pipeline resolves it.

    These two helpers used to hardcode ``backend/data/atom_memory``. That
    bypasses ``LANCEDB_URI_BASE`` and ``LanceDBHandler._resolve_local_db_path``,
    so the document-excerpt leg read a store that no configuration could
    redirect — which is the documented root-vs-backend divergence class, and
    also means the excerpt path could not be isolated for a repeatable
    evaluation run. The default is unchanged; the override is now honoured.
    """
    import os

    configured = os.getenv("LANCEDB_URI_BASE")
    if configured:
        return Path(configured)
    from core.lancedb_handler import _resolve_local_db_path

    return Path(_resolve_local_db_path("./data/atom_memory"))


def _load_documents_df():
    """SYNC (callers must to_thread): full documents table for excerpt
    extraction — a file-ingest table with full text can be large, so this
    load is the expensive part and must run once per search, not per hit.

    Fault-isolated: None when the table/store is unavailable. Missing
    excerpts are not missing search hits — the caller still has the hybrid
    result and its preview fallback, and must not discard the whole block
    just because this optional enrichment could not load."""
    try:
        import lancedb

        table = lancedb.connect(
            str(_memory_store_base() / "default")).open_table("documents")
        return table.to_arrow().to_pandas()
    except Exception as e:  # noqa: BLE001 — absence of the store is not an error
        logger.debug(f"documents table unavailable for excerpts: {e}")
        return None


#: Projected documents table (id/text) + its load timestamp, TTL-cached.
_DOCS_TABLE_CACHE: Dict[str, Any] = {}
_DOCS_TABLE_TTL_S = float(os.getenv("ATOM_DOCS_TABLE_TTL_S", "120") or 120)


def _load_documents_table():
    """The documents table PROJECTED to ``id``/``text``, or None — TTL-cached.

    ``to_arrow()`` has no projection pushdown and this store's metadata column
    runs to tens of megabytes per row, so the naive load is what makes document
    scans expensive. Selecting only the two columns needed keeps the scan bound
    to text size instead of metadata size, and the projection is cached because
    the leg runs per turn: read-only, and a two-minute staleness window can only
    delay a brand-new attachment, never lose one (the name and text legs still
    cover the gap).
    Fault-isolated: None when the table/store is unavailable."""
    import time as _time

    now = _time.monotonic()
    hit = _DOCS_TABLE_CACHE.get("t")
    if hit and now - hit[0] < _DOCS_TABLE_TTL_S:
        return hit[1]
    table = None
    try:
        import lancedb

        tbl = lancedb.connect(
            str(_memory_store_base() / "default")).open_table("documents")
        cols = [c for c in ("id", "text") if c in tbl.schema.names]
        if len(cols) >= 2:
            table = tbl.search().select(cols).limit(200000).to_arrow()
    except Exception as e:  # noqa: BLE001 — absence of the store is not an error
        logger.debug(f"documents table unavailable: {e}")
        table = None
    _DOCS_TABLE_CACHE["t"] = (now, table)
    return table


def _doc_hit_excerpt(doc_id: str, query: str, fallback: str, width: int = 600,
                     df: Any = None) -> tuple:
    """Query-anchored excerpt from the FULL stored text of a file-ingest row
    (documents table), with the ingestion date for freshness stamping.
    Falls back to the short preview for rows that are not LanceDB file
    ingests (PG-bridged records, conversations). Returns (excerpt, ingested_date).
    Pricing/values can change at the source — the date is what lets the
    agent (and the user) see how fresh a quoted figure is. Pass a preloaded
    ``df`` (see _load_documents_df) when extracting several hits: one table
    load per search, not per hit."""
    ingested_date = ""
    try:
        if df is None:
            df = _load_documents_df()
        ids = df["id"].astype(str)
        rows = df[ids == str(doc_id)]
        if rows.empty:
            # chunked layout: {doc_id}::c0, ::c1, … — join in chunk order so
            # the excerpt scorer sees the document's natural flow
            family = df[ids.str.startswith(f"{doc_id}::")]
            if not family.empty:
                order = family["id"].astype(str).str.extract(
                    r"::c(\d+)$", expand=False
                )
                family = family.assign(_ord=order.fillna("0").astype(int)).sort_values(
                    "_ord"
                )
                rows = family.drop(columns=["_ord"])
        if rows.empty:
            return fallback, ""
        records = rows.to_dict("records")
        content = "\n".join(str(r.get("text") or "") for r in records)
        if not content.strip():
            return fallback, ingested_date
        try:
            import json as _json
            md = _json.loads(records[0].get("metadata") or "{}")
            ingested_date = str(md.get("ingested_at") or "")[:10]
        except Exception:  # noqa: BLE001 — date is best-effort
            ingested_date = ""
        return _best_content_excerpt(content, query, width), ingested_date
    except Exception as e:  # noqa: BLE001 — fault-isolated by contract
        logger.debug(f"doc excerpt unavailable for {doc_id}: {e}")
        return fallback, ingested_date


async def _mailbox_figure_lines(
    user_id: Optional[str],
    query: str,
    context: Optional[Dict[str, Any]],
    limit: int = 4,
) -> List[str]:
    """The deterministic ingested-mailbox figure scan, available to EVERY
    memory-shaped lane. Amounts and model codes are the evidence in a
    vendor-cost lookup, and the hybrid/vector legs plus the address scan
    never reliably surface them (the amount sits mid-quote in replies and
    below signatures in forwards). The query's own figure tokens lead; a
    figure-less follow-up inherits the most recent USER turn's, so a planner
    rewrite ('try the search again') cannot disarm the leg. Fault-isolated:
    [] on anything."""
    try:
        figs = _distinctive_figure_phrases(query) or _latest_user_figure_phrases(
            context
        )
        if not figs:
            return []
        # The planner's query rewrite keeps the CODE but drops the user's
        # stated date ('9/11 friday'); the current message is where the
        # regex-recognizable date lives, and the planner's mentioned_date
        # field (stashed into the context by execute_tool_plan) covers the
        # messy relative expressions the parser cannot.
        window = (
            _stated_date_window(_current_message_text(context) or "")
            or _window_from_iso_date((context or {}).get("mentioned_date"))
        )
        return await asyncio.to_thread(
            _search_ingested_by_tokens_observed,
            user_id,
            figs,
            limit,
            window,
            context or {},
        )
    except Exception as e:  # noqa: BLE001 — a lane supplement must never break a turn
        logger.debug(f"mailbox figure leg skipped: {e}")
        return []


async def _memory_search_block(
    user_id: Optional[str], query: str, context: Optional[Dict[str, Any]]
) -> Optional[str]:
    """Memory leg entry point: dataset-catalog evidence (when the query
    carries an identifying code) and the deterministic mailbox figure scan
    PREPENDED to the hybrid memory search — so the exact rows surface no
    matter which leg the planner picks (it nondeterministically chooses
    memory/read/inventory for value questions). None when nothing matched.

    The figure scan is guaranteed HERE, not only inside the hybrid helper:
    the live 2026-09-13 miss was a '$ 5,350.00' query routed to
    memory.search whose block came back full of unrelated document hits
    with the amount nowhere in it, while the email sat in the store. It is
    computed ONCE per call and handed to the hybrid helper (which only
    prepends it ahead of its own 8-line cap) — the scan walks every comms
    row, so a second walk per turn is pure waste."""
    ds_block = await _datasets_evidence(user_id, query, context)
    fig_lines = await _mailbox_figure_lines(user_id, query, context)
    # CODES the turn is about — the leg that reaches a thread filed under
    # catalogue numbers when the user asks in conceptual words (live
    # 2026-09-14: "how list price was calculated for the foot shear" vs a
    # thread whose text says "cost" and whose subject says "Brake, Shear and
    # Lock Former."). Runs only when the figure leg found nothing, so the
    # common turn pays a single cheap scan.
    code_lines: List[str] = []
    if not fig_lines:
        code_lines = await _mailbox_code_lines(user_id, query, context)
    # IDENTIFIERS THAT LIVE INSIDE A FILE. A code can be absent from every
    # message text AND from every file name while sitting in the attached
    # document's content (live 2026-09-15: the queried "F-5216" appears only as
    # ``F-52"x16G`` inside the workbook, so text legs, name legs and the code
    # net all missed the thread that carried it). This walks document content →
    # carrying message, and runs ONLY when the two mailbox legs found nothing:
    # it is the most expensive and the least specific of the three, so it is the
    # last resort rather than a per-turn cost.
    try:
        att_phrases = _distinctive_figure_phrases(query) or _latest_user_figure_phrases(
            context
        )
        if att_phrases:
            # SUPPLEMENT, not last resort: an earlier cut ran this only when the
            # two mailbox legs returned NOTHING, which silenced it in exactly the
            # case it exists for — the figure leg DOES return rows for an
            # F-5216-style query, they are simply the wrong rows (same-subject
            # neighbours whose text quotes the code), so the leg that reaches the
            # message carrying F-5216.pdf never ran (measured live). Appended
            # under the figure lines so it can never displace a text match.
            code_lines = list(code_lines) + await asyncio.to_thread(
                _attachment_content_hits, att_phrases, 3
            )
    except Exception as e:  # noqa: BLE001 — supplement only
        logger.debug(f"attachment-content leg unavailable: {e}")
    mem_block = await _memory_hybrid_block(
        user_id, query, context, figure_lines=fig_lines
    )
    missing = [
        line
        for line in fig_lines + code_lines
        if line not in (mem_block or "") and line not in (ds_block or "")
    ]
    ev_block = "\n".join(missing) or None
    parts = [b for b in (ds_block, ev_block, mem_block) if b]
    return "\n\n".join(parts) or None


async def _datasets_evidence(
    user_id: Optional[str], query: str, context: Optional[Dict[str, Any]]
) -> Optional[str]:
    """Positive-only dataset evidence for a code-bearing query: exact rows
    from the catalog, ungrounded (the caller's block carries the grounding
    rule). None when the query has no identifying code or the catalog has no
    match — memory then answers alone."""
    try:
        from core.sheet_dataset_service import (
            candidate_probe_tokens,
            render_dataset_answer,
            search_all_datasets_sync,
            sheet_datasets_enabled,
        )
    except ImportError:
        return None
    if not sheet_datasets_enabled():
        return None
    history_texts = [
        str(h.get("message") or "")[:500]
        for h in ((context or {}).get("history") or [])
        if isinstance(h, dict) and h.get("message")
    ][-6:]
    probe_query = query
    try:
        extra = _context_identifier_net(context or {}, query)
        if extra:
            probe_query = f"{query} {' '.join(extra)}"
    except Exception:  # noqa: BLE001 — enrichment is best-effort
        pass
    if not candidate_probe_tokens([probe_query] + history_texts):
        return None
    result = await asyncio.to_thread(
        search_all_datasets_sync, probe_query, user_id,
        (context or {}).get("workspace_id"), 2, 200, history_texts,
        [_current_message_text(context) or query],
    )
    hits = (result or {}).get("hits") or []
    if not hits:
        return None  # augmentation is positive-only; memory answers alone
    lines = [
        f"DATASET CATALOG MATCH — every ingested spreadsheet searched for "
        f"'{result['token']}' ({result['files_searched']} files):"
    ]
    for hit in hits:
        lines.append(render_dataset_answer(hit))
    # THE ENVELOPE, not just the contents. A dataset hit names a FILE; the user
    # often needs the MESSAGE that carried it (the thread, its participants, the
    # date they remember). The reverse-join is what bridges the two, and it is
    # what makes the F-5216 thread reachable when the code lives in the workbook
    # rather than in any message text (live 2026-09-15). Additive and bounded:
    # best-effort, at most two lines, never displaces the rows themselves.
    try:
        seen_files: List[str] = []
        for hit in hits:
            fname = str((hit or {}).get("file_name") or (hit or {}).get("file") or "")
            if fname and fname not in seen_files:
                seen_files.append(fname)
        carried: List[str] = []
        for fname in seen_files[:3]:
            carried.extend(_messages_carrying_file(
                fname, query=query, limit=2, user_id=user_id))
        if carried:
            lines.append(
                "MESSAGE(S) THAT CARRIED THESE FILES — the email thread to cite:"
            )
            lines.extend(dict.fromkeys(carried))
    except Exception as e:  # noqa: BLE001 — the join is best-effort
        logger.debug(f"dataset→message join skipped: {e}")
    return "\n".join(lines)


async def _hybrid_search_preserving_constraints(
    service: Any,
    query: str,
    *,
    limit: int,
    owner_user_id: Optional[str] = None,
    max_chars: int = 200,
    max_variants: int = 6,
) -> Dict[str, Any]:
    """Run a hybrid search without letting a character cap drop constraints.

    The two call sites this replaces both read ``query[:200]``. A turn that
    named twenty machines with the last ten past the cut searched the first
    ten, and because a truncated query is a perfectly valid query, the search
    reported a clean zero-match answer for the half it never sent — an absence
    claim about items the system had no way to see. A different number would
    not have fixed it, so this decomposes instead: overlapping windows of the
    original text, merged, with every leg outcome preserved.

    The merged envelope reports the WORST status across the pieces — one
    failing window makes the whole search partial/failed, because coverage of
    the union is only as good as its weakest part.
    """
    from core.hybrid_search.documents_hybrid import (
        STATUS_FAILED,
        STATUS_PARTIAL,
        STATUS_SUCCESS,
    )
    from core.identifier_search import bounded_query_variants, query_coverage

    variants = bounded_query_variants(
        query, max_chars=max_chars, max_variants=max_variants
    )
    if not variants:
        return {
            "success": False, "status": STATUS_FAILED, "query": query,
            "results": [], "hybrid": "no_results", "stats": {},
            "legs": {}, "coverage": {"searched": [], "unavailable": [], "skipped": []},
            "ranking": {"status": "as_fused", "reason": None},
            "absence_claimable": False,
            "error": {"reason": "empty_query", "legs": []},
        }

    merged: List[Dict[str, Any]] = []
    seen: set = set()
    # Reserve a share of the output budget for EACH source class before the
    # merge. Without this, a long query's early windows (which are usually the
    # prose preamble) fill every slot with the same few documents and the tail
    # window's mailbox evidence is dropped by the final cut — the decomposed
    # search then covers the query and still loses the answer. Measured on the
    # long-mailbox case: six windows, every one searched, zero conversation hits
    # survived, reported as `success`.
    per_class_cap = max(1, limit // 4)
    class_counts: Dict[str, int] = {}
    legs: Dict[str, Any] = {}
    unavailable: set = set()
    searched: set = set()
    stats: Dict[str, Any] = {}
    label = "no_results"
    dropped_by_budget: set = set()
    for variant in variants:
        piece = await service.search(
            query=variant, limit=limit, owner_user_id=owner_user_id
        )
        piece = piece or {}
        for name, leg in (piece.get("legs") or {}).items():
            prior = legs.get(name)
            if leg.get("status") == "failed":
                unavailable.add(name)
            elif leg.get("status") == "ok":
                searched.add(name)
            if prior is None or leg.get("status") == "failed":
                legs[name] = leg
        piece_label = str(piece.get("hybrid") or "")
        if piece_label and piece_label != "no_results":
            label = piece_label if label == "no_results" else label
        for key, value in (piece.get("stats") or {}).items():
            if isinstance(value, (int, float)):
                stats[key] = stats.get(key, 0) + value
        for hit in piece.get("results") or []:
            key = (str(hit.get("source") or ""), str(hit.get("id") or ""))
            if key in seen:
                continue
            klass = str(hit.get("source") or "other")
            taken = class_counts.get(klass, 0)
            if taken >= per_class_cap:
                dropped_by_budget.add(klass)
                continue
            seen.add(key)
            class_counts[klass] = taken + 1
            merged.append(hit)

    if dropped_by_budget:
        # The cut bound the answer, so coverage is bounded too. Reporting
        # `success` here would license an absence claim about a source whose
        # evidence was discarded rather than absent.
        status_hint = STATUS_PARTIAL
        searched.add("output_budget")
    else:
        status_hint = STATUS_SUCCESS

    status = STATUS_SUCCESS
    if unavailable:
        status = STATUS_PARTIAL if merged else STATUS_FAILED
    if status == STATUS_SUCCESS and status_hint == STATUS_PARTIAL:
        status = STATUS_PARTIAL
    coverage = query_coverage(query, variants)
    if not coverage["complete"] and status == STATUS_SUCCESS:
        status = STATUS_PARTIAL

    return {
        "success": status != STATUS_FAILED,
        "status": status,
        "query": query,
        "results": merged[:limit],
        "hybrid": label,
        "stats": stats,
        "legs": legs,
        "coverage": {
            "searched": sorted(searched),
            "unavailable": sorted(unavailable),
            "skipped": sorted(
                n for n, leg in legs.items() if leg.get("status") == "skipped"
            ),
            "query_variants": len(variants),
            "query_coverage": coverage,
            "classes_at_output_budget": sorted(dropped_by_budget),
        },
        "ranking": {"status": "as_fused", "reason": None},
        "absence_claimable": status == STATUS_SUCCESS,
    }


async def _memory_hybrid_block(
    user_id: Optional[str],
    query: str,
    context: Optional[Dict[str, Any]],
    figure_lines: Optional[List[str]] = None,
) -> Optional[str]:
    """Hybrid search over the ingested workspace (documents, mailbox copies,
    records) formatted as a LIVE TOOL RESULTS block. The `memory` service leg
    of execute_tool_plan, factored out so other legs can fall back to it when
    their live source comes back empty. None when nothing matched.

    ``figure_lines`` (see _mailbox_figure_lines) are PREPENDED ahead of the
    8-line cap: hybrid hits are relevance-ranked and routinely filled every
    slot with unrelated documents while the amount the query named sat in an
    ingested email (live 2026-09-13).

    A retrieval FAILURE is announced, never dropped: returning None here for
    both "nothing matched" and "the store could not be read" is what let a
    broken source become a confident absence claim."""
    try:
        from core.hybrid_search.documents_hybrid import DocumentsHybridSearch

        result = await _hybrid_search_preserving_constraints(
            DocumentsHybridSearch(), query, limit=8, owner_user_id=user_id
        )
        if not (result or {}).get("results") and result.get("status") == "failed":
            legs = ", ".join(sorted((result.get("coverage") or {}).get("unavailable") or []))
            return (
                "INGESTED WORKSPACE SEARCH UNAVAILABLE — the memory store could "
                f"not be searched ({legs or 'required source unreachable'}). "
                "Nothing below is evidence about this workspace; do not report "
                "these items as absent."
            )
        # Excerpt corpus: the tool query names the SUBJECT; the user's own
        # words name what they want to KNOW about it. Both locate the region.
        excerpt_corpus = query + " " + " ".join(
            _entry_text(m) for m in ((context or {}).get("history") or [])[-3:]
        )
        lines: List[str] = []
        seen_ids = set()
        if result.get("status") == "partial":
            unavailable = ", ".join(
                sorted((result.get("coverage") or {}).get("unavailable") or [])
            )
            lines.append(
                f"- [search coverage] PARTIAL — {unavailable or 'a source'} "
                "was unavailable; these are the sources that answered, and an "
                "item not among them is unresolved, not absent."
            )
        # SYNC-OFF-LOOP: excerpt extraction needs the FULL documents table —
        # load it once, off-loop (it was previously a full table load PER
        # HIT, up to 8 loads per search, all on the event loop).
        _doc_df = await asyncio.to_thread(_load_documents_df)
        for hit in (result or {}).get("results") or []:
            hid = str(hit.get("id") or "")
            if hid in seen_ids:
                continue
            seen_ids.add(hid)
            sender = str(hit.get("sender") or "")
            title = str(hit.get("title") or "")[:100]
            fallback_preview = str(hit.get("preview") or "")[:220].replace("\n", " ")
            # Full-content, query-anchored excerpt: the ~200-char preview
            # only ever showed a document's head, hiding pricing tabs and
            # formulas that live mid-file in single-row ingests.
            body, ingested_on = _doc_hit_excerpt(
                hid, excerpt_corpus, fallback_preview, df=_doc_df
            )
            body = body.replace("\n", " | ")
            source = str(hit.get("source") or hit.get("title") or "record")
            # Per-hit provenance: documents/files vs mailbox records vs
            # knowledge nodes. The model previously read these lines as
            # interchangeable truth and cited "the consolidated price list"
            # for content that was only ever its own prior chat reply echoed
            # back (live 2026-09-03). Naming the record type makes the
            # distinction visible at the evidence itself.
            source_kind = {
                "ingested": "document",
                "documents": "document",
                "knowledge": "knowledge-node",
                "communication": "email/chat record",
                "conversation": "email/chat record",
            }.get(source.lower(), source.lower() or "record")
            fresh = f" — ingested {ingested_on}" if (
                ingested_on and source_kind.startswith("document")
            ) else ""
            lines.append(
                f"- [{source_kind}: {source}{fresh}] {title}"
                + (f" | From: {sender}" if sender else "")
                + f" | {body}"
            )
        import re as _re_addr

        _hay = query + " " + " ".join(
            _entry_text(m) for m in ((context or {}).get("history") or [])[-6:]
        )
        for _addr in _re_addr.findall(r"[\w.+-]+@[\w.-]+", _hay):
            # SYNC-OFF-LOOP: full comms-table scan per address (~4s at 3.5k rows).
            for _line in await asyncio.to_thread(
                _search_ingested_by_address, user_id, _addr, 4, query
            ):
                if _line not in lines:
                    lines.append(_line)
                    if len(lines) >= 8:
                        break
            if len(lines) >= 8:
                break
        # Exact-token leg runs LAST but ranks FIRST: an exact model-number
        # match is the strongest evidence for "find the row" questions, so
        # it must not be cut by the 8-line cap when the hybrid legs already
        # filled the block. Figure phrases get the same treatment — the
        # deterministic amount scan is this lane's ONLY mailbox figure leg
        # (live 2026-09-13: a '$5,350.00' query routed to memory.search saw
        # hybrid previews and address-scan heads, never the figure, while
        # the outlook lane had the scan all along; the planner picks lanes
        # nondeterministically, so every search lane needs the leg). The
        # lines arrive precomputed from _memory_search_block so the store is
        # walked once per turn.
        fig_lines = [
            _l for _l in (figure_lines or []) if _l not in lines
        ]
        exact_lines = [
            _l for _l in await asyncio.to_thread(
                _search_ingested_by_exact_token, user_id, query, skip_ids=seen_ids)
            if _l not in lines and _l not in fig_lines
        ]
        if exact_lines or fig_lines:
            lines = exact_lines + fig_lines + lines
        if not lines:
            return None
        # Same weak-reader guard as the outlook lane: figure lines are
        # verbatim deterministic matches — name them so the amount and
        # attachment lists are quoted from them, not from truncated
        # previews (live 2026-09-13).
        _fig_hdr = (
            _distinctive_figure_phrases(query) or _latest_user_figure_phrases(context)
            if fig_lines else []
        )
        return _with_grounding(
            f"LIVE TOOL RESULTS (memory.search, query='{query}') — hybrid "
            f"search over ingested workspace data; use these to answer:\n"
            + "\n".join(lines[:8])
            + "\nEVIDENCE TYPES: [document]* lines are ingested file contents "
            "(searchable); [email/chat record]* lines are received messages; "
            "[knowledge-node]* lines are extracted entities."
            + (
                f" EXACT-FIGURE MATCHES: the leading [ingested mailbox] lines "
                f"match '{'; '.join(_fig_hdr)}' verbatim (MATCH windows and "
                f"'--- Attachments ---' lists included) — quote the amount "
                f"and attachment names from them."
                if _fig_hdr and fig_lines else ""
            )
            + " Prior assistant "
            "replies are NEVER in this evidence — a fact that appears only in "
            "the conversation is not something you 'found in a file'. "
            "FRESHNESS: [document: … — ingested YYYY-MM-DD] shows when the copy "
            "was taken. For prices, quotes, or stock that drive an answer, cite "
            "the figure WITH its ingested date; if the customer decision hinges "
            "on it being current, say the source file should be re-opened live "
            "to confirm. "
            "LARGE ARTIFACTS — READ A REGION, NEVER GUESS: every evidence line "
            "is an EXCERPT, and the underlying artifact may be huge (email "
            "threads run to tens of thousands of chars; workbooks to hundreds "
            "of rows; attachments become their own documents). You have "
            "documents.read(path, start_line, max_lines) — a BOUNDED read that "
            "returns start_line/end_line/total_lines/next_start/complete, so "
            "you can page through any file and always know whether you have "
            "seen all of it. Workflow: documents.grep for the term (every "
            "citation carries a ready-to-run [read: documents.read(...)] hint "
            "for exactly the region that shows it) → follow that hint → page "
            "with next_start if needed. Use documents.read instead of "
            "documents.cat whenever you do not know the size: cat returns the "
            "WHOLE artifact and can exhaust your context. An 'attachments:' or "
            "'open:' path on an evidence line is a document you can read the "
            "same way. "
            "NEVER present a number, row, cell or arithmetic step that you have "
            "not read from the cited source: if a derivation is asked for, open "
            "the file and quote its actual cells; if the source does not contain "
            "the steps, say so plainly. Inventing intermediate values is the "
            "single worst failure here. Never tell the user a figure or a reply "
            "is 'not ingested' from an excerpt alone — open the cited artifact "
            "first."
        )
    except Exception as e:
        logger.warning(f"memory tool execution failed: {e}")
        return None



def _named_file_targets(
    query: str, context: Optional[Dict[str, Any]],
    candidate_probe_tokens: Any,
) -> List[str]:
    # ENTITY FILTER (2026-09-24 review round 5): extractor output is
    # post-filtered — filename words are the SOURCE, never an item, and
    # pronoun/demonstrative fragments or bare common nouns are not
    # identifiers (live: "check the latest version of <file> for that
    # price" probed 'Consolidated Price List' and 'that' and rendered
    # junk ABSENT rows). Digit-bearing codes, hyphenated ids, and
    # capitalized names survive; caller-supplied requested_targets are
    # trusted and never filtered.
    _identity_bad_tokens = {
        "that", "this", "those", "these", "them", "it", "its", "they",
        "price", "prices", "value", "values", "cost", "costs", "latest",
        "version", "list", "copy", "file", "workbook", "spreadsheet",
        "sheet", "document", "total", "totals", "availability",
    }

    def _canon(text: str) -> str:
        return re.sub(r"[^0-9a-z]+", "", text.lower())

    def _plausible(text: str) -> bool:
        low_tokens = re.findall(r"[a-z]+", text.lower())
        if any(tok in _identity_bad_tokens for tok in low_tokens):
            return False
        if not any(ch.isdigit() for ch in text) and "-" not in text \
                and not any(word[:1].isupper() for word in text.split()):
            return False
        return True

    try:
        from core.table_selection import has_explicit_cell_read

        _cell_read_turn = any(
            has_explicit_cell_read(text)
            for text in (
                str(query or ""),
                _current_message_text(context) or "",
            )
            if text
        )
    except Exception:  # noqa: BLE001 — classifier is additive
        _cell_read_turn = False
    explicit = (context or {}).get("requested_targets")
    if isinstance(explicit, str):
        explicit = [explicit]
    values: List[str] = []
    if isinstance(explicit, (list, tuple, set)):
        values.extend(str(value).strip() for value in explicit if str(value).strip())
    if not values and not _cell_read_turn:
        try:
            from core.workbook_read_artifact import extract_targets

            texts = [str(query or "")]
            current = _current_message_text(context)
            if current:
                texts.append(current)
            for entry in (context or {}).get("history") or []:
                if isinstance(entry, dict) and entry.get("message"):
                    texts.append(str(entry["message"]))
            values.extend(extract_targets(query, texts))
        except Exception:
            values = []
        # PHRASE-FRAGMENT GUARD (2026-09-24): the quoted/list-phrase
        # lanes must not turn whole sentences into targets — require
        # identity-shape (a code with digit+letter, hyphenated token, or
        # 2-4 capitalized words) and drop prose fragments.
        def _identity_shaped(candidate: str) -> bool:
            c = str(candidate or "").strip()
            if not c or len(c) > 60:
                return False
            words = c.split()
            if len(words) > 4:
                return False
            if len(words) == 1:
                return bool(re.search(r"[A-Za-z]", c) and re.search(r"\d", c)) or (
                    "-" in c and len(c) >= 3)
            return all(w[:1].isupper() or "-" in w or w.isdigit()
                       for w in words) and any(w[:1].isupper() for w in words)

        # TURN-BOUNDARY HYGIENE (live 2026-09-26: a re-search turn mined
        # "U-38 give me a cleaner response" — the list phrase of the
        # ORIGINAL ask glued to the follow-up's prose across the joined
        # texts). Quoted and list phrases never span turns: match per
        # text, never on the joined span.
        for _text in texts:
            quoted = re.findall(r"[\"']([^\"']{2,80})[\"']", _text)
            values.extend(q for q in quoted if _identity_shaped(q))
            list_match = re.search(
                r"\b(?:prices?|models?|items?|machines?|parts?)\s+"
                r"(?:for|of|:)\s+(.+)",
                _text,
                re.IGNORECASE,
            )
            if not list_match:
                continue
            ignored = {
                "prices", "price", "models", "model", "items", "item",
                "machines", "machine", "parts", "part", "these", "this",
                "the", "and", "from", "in", "for", "of", "with",
                "no", "number", "model", "part", "item", "machine", "type",
            }
            for part in re.split(r",|\band\b", list_match.group(1), flags=re.IGNORECASE):
                # A leading "File.xlsx: first item" glue: the filename and
                # the first list entry arrive in one chunk — keep the text
                # after the filename boundary as the candidate item.
                glued = re.search(
                    r"\.(?:xlsx|xlsm|xls|csv|tsv|pdf|docx?)\s*:\s*(.+)$",
                    part, re.IGNORECASE)
                if glued:
                    part = glued.group(1)
                _part_text = part.strip()
                _quoted_entry = bool(re.match(
                    r"^([\"'])(?:(?!\1).)+\1[ .:;?!()\[\]]*$", _part_text))
                cleaned = part.strip(" .:;?!()[]'\"")
                if not _quoted_entry:
                    try:
                        from core.workbook_read_artifact import (
                            _strip_leading_quantity,
                        )
                        cleaned = _strip_leading_quantity(cleaned)
                    except Exception:
                        pass
                # Number-abbreviation honorific ("No. 381"): "no" is
                # otherwise an ignored word, but a leading "No. "+digits
                # unambiguously denotes a numbered item — keep the user's
                # literal text. Matching stays honorific-insensitive
                # (see _matches_target), so recall is unchanged.
                honorific = bool(re.match(r"(?i)^no\.\s*\d", cleaned))
                # No length cap: turn boundaries (per-text matching above)
                # confine phrases; explicit filters below drop file names
                # and implausible fragments. Long product names survive.
                if (
                    cleaned
                    and len(cleaned) <= 80
                    and (honorific or not any(token in ignored for token in re.findall(r"[a-z]+", cleaned.lower())))
                    and not re.search(r"\.(?:xlsx|xls|csv|tsv|pdf|docx?)$", cleaned, re.IGNORECASE)
                ):
                    values.append(cleaned)
        # Post-filter extractor/quoted values (NOT the caller's explicit
        # targets): drop identity-implausible fragments and anything that
        # is really the FILE name, not an item. File-name detection uses
        # EXTENSION-STEM ADJACENCY (the target canon must end exactly
        # before the extension inside the mention canon) — raw substring
        # containment against a sloppy prose span ("sle16-8 and u-38 in
        # consolidated price list 2019.xlsx") would swallow legitimate
        # identifiers (live 2026-09-25: SLE16-8/U-38 vanished).
        try:
            from core.agent_file_context import detect_file_task_mentions

            file_canons = [
                re.sub(r"[^0-9a-z]+", "", m.lower())
                for m in detect_file_task_mentions(" ".join(texts)) if m
            ]
        except Exception:
            file_canons = []
        _FILE_EXTS = ("xlsx", "xlsm", "xls", "csv", "tsv", "pdf",
                      "docx", "doc")

        def _is_file_name(text: str) -> bool:
            canon = _canon(text)
            if not canon:
                return False
            for fc in file_canons:
                if canon == fc:
                    return True
                for ext in _FILE_EXTS:
                    if fc.endswith(ext) and len(fc) > len(ext):
                        stem = fc[: len(fc) - len(ext)]
                        if stem.endswith(canon) and len(stem) > len(canon):
                            return True
            return False

        def _filter_target_values(candidates: List[str]) -> List[str]:
            out: List[str] = []
            for value in candidates:
                text = str(value or "").strip()
                if not text:
                    continue
                if _is_file_name(text):
                    continue  # the file name is the source, not an item
                if _plausible(text):
                    out.append(text)
            return out

        values = _filter_target_values(values)
    if not values and not _cell_read_turn:
        try:
            texts = [str(query or "")]
            current = _current_message_text(context)
            if current:
                texts.append(current)
            # The fallback probe yields FILE-name tokens — the same
            # entity filter applies, or the junk returns by the back
            # door (review round 5).
            values = _filter_target_values(
                candidate_probe_tokens(texts, max_tokens=64))
        except Exception:
            values = []
    out: List[str] = []
    seen: set = set()
    for value in values:
        text = str(value or "").strip()
        key = re.sub(r"[^0-9a-z]+", "", text.lower())
        if text and key and key not in seen:
            seen.add(key)
            out.append(text)
    return out[:64]


def _resolve_active_items(query: str, context: Optional[Dict[str, Any]],
                          candidate_probe_tokens: Any) -> List[str]:
    """Follow-ups inherit the active objective; they never union history.

    - An EXPLICITLY REVISED objective (``revised_targets``) wins outright.
    - Otherwise the current turn alone yields items -> the latest explicit
      (replacement) list wins; older mentions stay out.
    - Otherwise the active list carried on the context
      (``requested_targets``: the stored objective's ordered items) is
      inherited without re-mining history.
    - Otherwise (fresh asks) the full history mining runs as before.
    Probe tokens and historical aliases remain search aids downstream;
    this list is the presentation authority.

    WHY A REVISION OUTRANKS THE TURN'S OWN TEXT (2026-09-27, live). The
    ordering above is right for a follow-up that RESTATES the list: the
    newest statement of the objective should beat the stored one. A set edit
    inverts it. "Replace U-22 with U-38" does not restate the ask — the ask
    is unchanged and still says "...: No. 381, U-22, No. 622, ..." — so
    re-deriving from it returns the OUTGOING item and silently undoes the
    user's correction. Measured: the revised set was passed in as
    ``requested_targets`` and came back as the original eight, U-22
    included, so the turn answered the question it was correcting.

    So the revision is not a hint about the objective, it IS the objective:
    the user has already said what it should be, and the stored ask text is
    the superseded statement of it. Callers that revise an objective must
    pass ``revised_targets``; the ordinary ``requested_targets`` precedence
    is untouched for every turn that does not.
    """
    revised = (context or {}).get("revised_targets")
    if isinstance(revised, str):
        revised = [revised]
    revised = [str(v).strip() for v in (revised or []) if str(v).strip()]
    if revised:
        return list(revised)
    # REQUEST-BOUND SCOPE (2026-10-08 Phase-2, the case-4 defect): when
    # the one-per-request interpretation established THIS request's
    # subjects (scope replace/subset), they are consumed VERBATIM. The
    # old objective cannot replace new explicit scope, and substring
    # overlap with prior scope is never authority: a shared prefix is
    # not evidence the old subject is intended. Legacy callers without
    # ``request_scope`` keep the full mining precedence below, unchanged.
    _rs = (context or {}).get("request_scope")
    if isinstance(_rs, dict) and _rs.get("scope_change") in (
            "replace", "subset", "extend"):
        _rs_subjects = [
            str(v).strip() for v in (_rs.get("subjects") or [])
            if str(v).strip()]
        if _rs_subjects:
            return _rs_subjects
    active = (context or {}).get("requested_targets")
    if isinstance(active, str):
        active = [active]
    active = [str(v).strip() for v in (active or []) if str(v).strip()]
    own_ctx = dict(context or {})
    own_ctx["history"] = []
    own_ctx.pop("requested_targets", None)
    own_ctx.pop("revised_targets", None)
    # THE TURN'S OWN TEXT OUTRANKS THE RESOLVED MENTION FOR ITEM MINING
    # (2026-11-11, issue 620 re-verify): the file mention is lowercased for
    # case-insensitive identity matching and may carry the prose before the
    # filename ("lead time of R-15 in Spec Sheet 2025.xlsx"). Mining items
    # from it returned "r-15" and delivered a lowercased item to the user;
    # the explicit current-turn message preserves the code as typed. Only
    # context["message"] is the CURRENT turn — the history tail is prior
    # turns (and must not become this turn's own objective).
    own_query = str((context or {}).get("message") or "").strip() or query

    def _mine_own(text: str) -> List[str]:
        try:
            return _named_file_targets(text, own_ctx, candidate_probe_tokens)
        except Exception:
            return []

    own = _mine_own(own_query)
    if not own and own_query != query:
        own = _mine_own(query)
    # PARTIAL-FRAGMENT GUARD (2026-10-08 Cedarberg defect): the turn's
    # own mining can return a PARTIAL fragment ('a Cedarberg') that is a
    # substring of a fuller named subject in requested_targets ('Cedarberg
    # 60-ton press brake'). The fragment wins by the own-first rule and
    # the reader receives a partial item that matches nothing. When every
    # own-mined item is a SUBSTRING of a requested_target, the fuller
    # requested_targets replace them — the user named the whole subject.
    if own and active:
        import re as _re_covers

        def _covers(full, part):
            # Strip leading articles from both sides before substring:
            # 'a Cedarberg' must match 'Cedarberg 60-ton press brake'
            clean = lambda x: _re_covers.sub(
                r'^(a|an|the)[ ]+', '', x.lower().strip())
            fp, pp = clean(full), clean(part)
            return pp in fp or fp in pp

        all_covered = all(
            any(_covers(a, o) for a in active) for o in own)
        if all_covered and any(len(a) > len(o) for a in active
                                for o in own):
            return list(active)
    if own:
        return own
    if active:
        return list(active)
    return _named_file_targets(query, context, candidate_probe_tokens)


def _named_file_aliases(value: str) -> List[str]:
    text = str(value or "").strip()
    variants: List[str] = []
    seen: set = set()

    def add(candidate: str) -> None:
        candidate = str(candidate or "").strip()
        key = candidate.lower()
        if candidate and key not in seen:
            seen.add(key)
            variants.append(candidate)

    add(text)
    add(re.sub(r"\s+", " ", text).lower())
    add(re.sub(r"[^0-9a-zA-Z]+", "", text).lower())
    parts = re.findall(r"[A-Za-z]+|\d+", text)
    if len(parts) > 1:
        add("".join(parts).lower())
        add(" ".join(parts).lower())
        for part in parts:
            if len(part) >= 2:
                add(part.lower())
    return variants[:8]


def _set_structured_result(plan: Any, record: Dict[str, Any]) -> None:
    """Persist the versioned structured workbook artifact beside the
    rendered text. The plan meta is transient — durability comes from the
    orchestrator copying this record into the session result row and the
    ChatMessage metadata carrier (same path as ``rendered_answer``)."""
    if plan is None or not isinstance(record, dict):
        return
    meta = getattr(plan, "_result_meta", None)
    if not isinstance(meta, dict):
        meta = {}
        plan._result_meta = meta
    storage = meta.get("storage_read")
    if not isinstance(storage, dict):
        storage = {}
        meta["storage_read"] = storage
    storage["structured_result"] = record

def _build_workbook_structured_record(
    *,
    item_tokens: List[str],
    artifact_outcomes: Dict[str, Any],
    per_item: Dict[str, Any],
    field_requests: List[str],
    file_name: Optional[str],
    prov: Dict[str, Any],
    coverage_limits: Dict[str, Any],
    evidence_action: str,
    attempt_id: str,
    order_hint: Optional[str] = None,
    requested_sheets: Optional[List[str]] = None,
    scope_sources: Optional[Dict[str, str]] = None,
    source_service: str = "datasets",
    evidence_kind: str = "materialized_copy",
    live_vs_saved: str = "saved copy",
) -> Dict[str, Any]:
    """Artifact-native record for one scan attempt (one attempt id even
    when the evidence revision is unchanged). Pure build — no retrieval,
    no writes; the caller stamps it via ``_set_structured_result``.
    ``evidence_action``/``attempt_id`` are caller-observed: the attempt is
    allocated before retrieval and the action reflects the executed scan —
    building the record never establishes either."""
    from core.answer_presentation import (
        build_structured_record,
        build_targets_from_scan,
        resolve_requested_items,
    )

    resolved = resolve_requested_items(item_tokens, order_hint=order_hint)
    revision = (
        f"{prov.get('content_hash') or '?'}:"
        f"{prov.get('ingested_at') or '?'}"
    )
    targets = build_targets_from_scan(
        resolved, artifact_outcomes or {}, per_item or {},
        requested_fields=field_requests or None,
        requested_sheets=requested_sheets or None)
    return build_structured_record(
        source_identity={
            "file_name": file_name,
            "service": source_service,
            "source": (prov or {}).get("source"),
            "resource_id": (prov or {}).get("resource_id"),
            "content_hash": (prov or {}).get("content_hash"),
            "content_hash_algorithm": (prov or {}).get(
                "content_hash_algorithm"),
            "ingested_at": (prov or {}).get("ingested_at"),
            "source_modified_at": (prov or {}).get("source_modified_at"),
            "live_vs_saved": live_vs_saved,
            "evidence_kind": evidence_kind,
        },
        evidence_revision=revision,
        attempt_id=attempt_id,
        evidence_action=evidence_action,
        requested_items=resolved,
        # No implicit "price" field. A general workspace must not turn every
        # workbook read into a price lookup; an assessment whose fields the
        # alias extractor does not know keeps the whole matched row instead
        # of inventing a price column.
        requested_fields=list(field_requests or []),
        requested_sheets=list(requested_sheets or []),
        requested_sheets_sources=dict(scope_sources or {}),
        targets=targets,
        coverage=dict(coverage_limits or {}),
    )


def _build_sheet_browse_record(
    *,
    scope_sheets: List[str],
    rows_by_sheet: Dict[str, List[Dict[str, Any]]],
    sheet_total_rows: Dict[str, Optional[int]],
    file_name: Optional[str],
    prov: Dict[str, Any],
    catalog_truncated: bool,
    indexed_sheets: int,
    scanned_sheets: int,
    attempt_id: str,
    browse_rows_per_sheet: int = 12,
) -> Dict[str, Any]:
    """Structured RECORD for a sheet-scope browse ('show me the tennsmith
    sheet searches' — a listing request with no item codes).

    The ask lane renders ``storage_read.structured_result`` with
    ``present_from_record``, whose contract is the structured-RECORD schema
    (``source_identity`` / ``requested_items`` / ``targets``). Stamping the
    raw workbook-read ARTIFACT there instead rendered 'Results from the
    saved copy of the workbook … Coverage: partial' with zero rows — the
    schema mismatch behind the 2026-09-30 footer-only answers (owner
    evidence: message 65b9f7bd, whose stored structured_result carries
    artifact keys and no source_identity). This builder emits the shape the
    presenter actually consumes: one target per requested sheet, its browsed
    rows as candidates, flagged ``presentation: "listing"`` so the renderer
    shows the rows instead of candidate-disambiguation language.

    Pure build — no retrieval, no parquet reads, no writes.
    """
    from core.answer_presentation import (
        IDENTITY_UNVERIFIED,
        build_structured_record,
        typed_value,
    )

    targets: List[Dict[str, Any]] = []
    for sheet in scope_sheets:
        rows = rows_by_sheet.get(sheet) or []
        candidates: List[Dict[str, Any]] = []
        pooled: List[Dict[str, Any]] = []
        for r in rows:
            values = []
            for name, raw in (r.get("cells") or []):
                tv = typed_value(raw)
                values.append({"basis": str(name), **tv})
            candidates.append({
                "ref": f"{sheet}!R{r.get('row', '?')}",
                "values": values,
                # A browse row was not MATCHED against anything — there is
                # no matched identity cell to bind, and inventing one would
                # dress a listing up as evidence. Unverified is the honest
                # status; the row locator carries the position.
                "identity": {"status": IDENTITY_UNVERIFIED,
                             "references": []},
            })
            pooled.extend(values)
        targets.append({
            "item": sheet,
            "aliases": [],
            "identity": {
                "status": ("none" if not candidates
                           else "single" if len(candidates) == 1
                           else "multiple"),
                "candidates": candidates,
            },
            "field": {"status": "single" if pooled else "absent",
                      "values": pooled},
            "presentation": "listing",
            "listing_total_rows": sheet_total_rows.get(sheet),
        })
    coverage = {
        "indexed_sheets": indexed_sheets,
        "scanned_sheets": scanned_sheets,
        "catalog_truncated": bool(catalog_truncated),
        "row_display_cap": browse_rows_per_sheet,
        "read_status": None,
        "absence_claimable": None,
        "unreadable_sheet_count": 0,
        "error_category": None,
        "artifact_available": True,
        "artifact_complete": True,
        "probe_failed": False,
        "unmaterialized_sheets": [],
    }
    revision = (
        f"{(prov or {}).get('content_hash') or '?'}:"
        f"{(prov or {}).get('ingested_at') or '?'}"
    )
    return build_structured_record(
        source_identity={
            "file_name": file_name,
            "service": "datasets",
            "source": (prov or {}).get("source"),
            "resource_id": (prov or {}).get("resource_id"),
            "content_hash": (prov or {}).get("content_hash"),
            "ingested_at": (prov or {}).get("ingested_at"),
            "source_modified_at": (prov or {}).get("source_modified_at"),
            "live_vs_saved": "saved copy",
            "evidence_kind": "materialized_copy",
        },
        evidence_revision=revision,
        attempt_id=attempt_id,
        evidence_action="new_read",
        requested_items=[str(s) for s in scope_sheets],
        requested_fields=[],
        targets=targets,
        coverage=coverage,
        requested_sheets=[str(s) for s in scope_sheets],
    )


def _set_rendered_answer(plan: Any, text: str) -> None:
    if plan is None:
        return
    meta = getattr(plan, "_result_meta", None)
    if not isinstance(meta, dict):
        meta = {}
        plan._result_meta = meta
    storage = meta.get("storage_read")
    if isinstance(storage, dict):
        storage["rendered_answer"] = _user_facing_workbook_answer(text)[:24000]


def _user_facing_workbook_answer(text: str) -> str:
    lines: List[str] = []
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        if line.startswith("LIVE TOOL RESULTS"):
            parts = re.split(r"\s+[—-]\s+", line, maxsplit=1)
            line = (
                "Workbook read: " + parts[1]
                if len(parts) == 2 else "Workbook read completed"
            )
        elif line.startswith("GROUNDING RULE:"):
            # The grounding contract is model guidance appended to the
            # evidence block; it is not part of the user's answer.
            continue
        elif line.startswith("MATERIALIZED COPY —"):
            line = line.replace("MATERIALIZED COPY —", "Source: MATERIALIZED COPY —", 1)
        elif line.startswith("COVERAGE LIMITS —"):
            line = line.replace("COVERAGE LIMITS —", "Coverage —", 1)
        elif line.startswith("PER-ITEM OUTCOMES"):
            line = "Per-item results:"
        elif line.startswith(("WORKBOOK READ ARTIFACT:", "WORKBOOK COVERAGE LIMITS:")):
            continue
        elif line.startswith(("TARGET ", "PRICE ")):
            continue
        elif line.startswith("SQL RESULT from"):
            line = "Workbook rows: " + line.split(";", 1)[-1].strip()
        elif line.startswith("executed:"):
            continue
        line = re.sub(
            r"reproduce VERBATIM; do not recount or re-derive",
            "values are copied from the scan",
            line,
            flags=re.IGNORECASE,
        )
        line = re.sub(
            r"Report them as NOT FOUND IN THE INDEXED CONTENT SEARCHED,?\s*"
            r"with the coverage limits above;?",
            "Misses are reported as NOT FOUND IN THE INDEXED CONTENT SEARCHED.",
            line,
            flags=re.IGNORECASE,
        )
        line = re.sub(
            r"do not claim absence from the workbook and do not substitute other "
            r"files' rows\.?",
            "",
            line,
            flags=re.IGNORECASE,
        )
        line = re.sub(
            r"do not substitute other files' rows\.?",
            "",
            line,
            flags=re.IGNORECASE,
        )
        line = re.sub(r"\s{2,}", " ", line).strip()
        if line:
            lines.append(line)
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def _stamp_named_file_meta(
    plan: Any, key: tuple, names: Dict[tuple, str], tokens: List[str],
    prov: Optional[Dict[str, Any]] = None,
    *, coverage_complete: bool = True,
    coverage_limits: Optional[Dict[str, Any]] = None,
    workbook_read: Optional[Dict[str, Any]] = None,
) -> None:
    """Stamp the same structured outcome the storage read stamps, from the
    lane that actually served the evidence. Without this, a datasets-served
    workbook answer never marks the pending file task served (the strict
    lifecycle contract reads ``storage_read`` meta only) and the task would
    re-resume on a later stray confirmation."""
    try:
        if plan is None:
            return
        _meta = getattr(plan, "_result_meta", None)
        if not isinstance(_meta, dict):
            _meta = {}
            plan._result_meta = _meta
        storage_read = _meta.get("storage_read")
        if not isinstance(storage_read, dict):
            storage_read = {}
        storage_read.update({
            "service": "datasets",
            "file_id": key[1] or None,
            "resource_id": key[1] or None,
            "file_name": names.get(key),
            "source": (prov or {}).get("source"),
            "evidence_kind": "materialized_copy",
            "content_hash": (prov or {}).get("content_hash"),
            "content_hash_algorithm": "sha1",
            "ingested_at": (prov or {}).get("ingested_at"),
            "source_modified_at": (prov or {}).get("source_modified_at"),
            "version_verified": bool(
                (prov or {}).get("resource_id")
                and (
                    (prov or {}).get("content_hash")
                    or (prov or {}).get("ingested_at")
                )
            ),
            "sheets_indexed": (prov or {}).get("sheets_indexed"),
            "sheets_searched": (prov or {}).get("sheets_searched"),
            "identity_verified": True,
            "completed": True,
            "coverage_complete": bool(coverage_complete),
            "coverage_limits": dict(coverage_limits or {}),
            "probed_tokens": list(tokens[:64]),
            "aliases_tried": (prov or {}).get("aliases_tried") or {},
            "workbook_read": workbook_read,
            "note": "named-file scoped datasets read (materialized copy)",
        })
        _meta["storage_read"] = storage_read
    except Exception:  # noqa: BLE001 — meta is best-effort
        pass


#: Retrieval-work nouns that make a follow-up a REFERENCE to this
#: conversation's prior searches rather than a fresh request for sheet
#: contents ("show me the tennsmith sheet searches" = re-run my searches
#: scoped there, not list the sheet). Consulted by the sheet-scope browse
#: gate so a reference-shaped turn prefers the scoped re-run.
#:
#: DEMONSTRATIVE OBJECTS (2026-09-30, corpus-measured): mining this
#: workspace's real follow-up turns (228 following a workbook answer; 73
#: in the population where floor silence matters — no own item codes, no
#: filename, no communication source) showed the noun family covers the
#: common phrasings (search/results/try-again), and the residual genuine
#: references are verb+demonstrative shapes the nouns miss: "please
#: research this", "check it again", "pull those up". Relative-pronoun
#: "that" is deliberately EXCLUDED — "find the row that was mentioned"
#: is a fresh ask, not a reference, and a false positive here would
#: turn a listing into a re-run (the exact inversion of the defect this
#: gate exists to prevent). Precision over recall: the NLU residue
#: catches what the floor will not.
_RETRIEVAL_REFERENCE_RE = re.compile(
    r"\b(?:search(?:es|ing)?|result(?:s)?|lookup(?:s)?|match(?:es|ed)?|"
    r"finding(?:s)?|hit(?:s)?)\b"
    r"|\b(?:research|check|find|look\s?up|show|pull\s?up|try|run|repeat)\b"
    r"[A-Za-z0-9 ,']{0,24}\b(?:this|it|them|those)\b"
    r"|\b(?:pull|pick|bring)\s+(?:this|it|them|those)\s+up\b",
    re.IGNORECASE)


def _record_r4_source_counter(
    *, plan: Any, prov: Optional[Dict[str, Any]],
    recs: Any, read_status: str, scan_action: str,
) -> str:
    """ONE attributable source-counter event pair (R4 diagnostic world).

    Emits exactly one read_invoked + one read_completed line to
    $ATOM_DATA_DIR/r4_source_invocations.jsonl when ATOM_R4_DIAG=1
    with an explicit, existing scratch dir and a non-null plan execution
    identity. Returns "written" or the invalidation reason:
    "skipped-disabled" (not the diagnostic world), "invalid-dir"
    (missing/invalid scratch config - nothing written anywhere, never a
    cwd fallback), "invalid-identity" (missing plan execution identity -
    no null-keyed event, never attributable). Invocation and completion
    stay distinct events; the mapping is documented on the record
    (plan_execution_id keys the authorizing planner execution,
    content_hash keys the served copy's identity).
    """
    if os.getenv("ATOM_R4_DIAG") != "1":
        return "skipped-disabled"
    _dir = os.environ.get("ATOM_DATA_DIR")
    if not (_dir and os.path.isdir(str(_dir))):
        logger.warning(
            "[r4-counter] invalidated - missing/invalid ATOM_DATA_DIR "
            "(%r); no counter event written", _dir)
        return "invalid-dir"
    _pid = getattr(plan, "id", None) or getattr(
        plan, "execution_id", None)
    if not _pid:
        logger.warning(
            "[r4-counter] invalidated - missing plan execution identity; "
            "no counter event written (null-keyed events are never "
            "attributable)")
        return "invalid-identity"
    import json as _r4json
    import time as _r4time
    _base = {
        "plan_execution_id": _pid,
        "content_hash": (prov or {}).get("content_hash"),
    }
    with open(os.path.join(
            str(_dir), "r4_source_invocations.jsonl"), "a") as rf:
        rf.write(_r4json.dumps({**_base, "event": "read_invoked",
                                "read_status": read_status,
                                "rows": len(recs) if recs else 0,
                                "at": _r4time.time()},
                               default=str) + chr(10))
    if scan_action:
        with open(os.path.join(
                str(_dir), "r4_source_invocations.jsonl"), "a") as rf:
            rf.write(_r4json.dumps({**_base, "event": "read_completed",
                                    "scan_action": scan_action,
                                    "rows": len(recs) if recs else 0,
                                    "at": _r4time.time()},
                                   default=str) + chr(10))
    return "written"


_REVIEW_HEADING_RE = re.compile(
    r"^[ \t]*(?P<markdown>#{1,6}[ \t]+)?"
    r"(?P<label>(?:[\w'’-]+[ \t]+){0,4})(?P<review>review)\b"
    r"(?=[ \t]*(?:[.!?;:]|$))",
    re.IGNORECASE | re.MULTILINE,
)
_PLAIN_CONTEXT_PREFIX_RE = re.compile(
    r"^[ \t]*(?:(?:fictional|sample|mock)\b|(?:internal\s+)?editorial\b)",
    re.IGNORECASE,
)
_HEADING_IMPERATIVE_RE = re.compile(
    r"\b(?:please|kindly|do|read|check|perform|conduct|complete|finish|"
    r"draft|write|compose|prepare|produce|create|generate|can|could|would|"
    r"should|will|shall|may|might|must|i|we|you|is|are|was|were|be|been|"
    r"being|has|have|had|a|an|the|and|or)\b",
    re.IGNORECASE,
)
_LATER_DRAFTING_COMMAND_RE = re.compile(
    r"(?:^|[.!?;:]\s+)\s*"
    r"(?:draft|write|compose|prepare|produce|create|generate)\b",
    re.IGNORECASE,
)
_DRAFT_REQUEST_RE = re.compile(
    r"\b(?:draft|write|compose|prepare|produce|create|generate)\b",
    re.IGNORECASE,
)
_NON_REVIEW_ASSESSMENT_RE = re.compile(
    r"\b(?:assess|evaluate|classify|decide|determine|recommend|"
    r"score|rank|triage)\b",
    re.IGNORECASE,
)
_STATUS_REVIEW_RE = re.compile(
    r"\b(?:need|needs|needed|needing|require|requires|required|requiring|"
    r"pending|await|awaits|awaiting|for|under|subject\s+to|"
    r"in\s+need\s+of)\s+"
    r"(?:(?:a|an|the|some|any|further|additional|second|independent|"
    r"careful|detailed|thorough|quick|brief|final|human|manual|"
    r"managerial|legal|peer|prompt|timely)\s+){0,3}review\b"
    r"|\breview\s+(?:is|are|was|were|remains?|looks?|seems?)\s+"
    r"(?:still\s+)?(?:pending|required|needed|outstanding|necessary|"
    r"optional|complete|completed|scheduled|underway)\b",
    re.IGNORECASE,
)
_DELEGATED_REVIEW_RE = re.compile(
    r"\b(?:ask|asks|asked|asking|request|requests|requested|requesting|"
    r"seek|seeks|seeking|call|calls|calling|called|invite|invites|"
    r"invited|inviting)\b"
    r"(?:\s+[\w'’-]+){0,4}\s+for\s+(?:(?:a|an|the|some)\s+)?review\b"
    r"|\b(?:request|requests|requested|requesting|seek|seeks|seeking|"
    r"invite|invites|invited|inviting)\s+(?:(?:a|an|the|some)\s+)?"
    r"review\b"
    r"|\b(?:ask|asks|asked|asking|request|requests|requested|requesting|"
    r"invite|invites|invited|inviting)\b(?:\s+[\w'’-]+){1,4}\s+to\s+"
    r"review\b",
    re.IGNORECASE,
)
_EDITORIAL_REVIEW_NOUN_RE = re.compile(
    r"\b(?:(?:a|an|the|this|that|some|separate|closing|final|short|brief|"
    r"additional)\s+){0,4}"
    r"(?:internal|editorial)\s+review\s+"
    r"(?:note|notes|comment|comments|section|sections|box|boxes)\b",
    re.IGNORECASE,
)


_INLINE_MAX_RAW_LENGTH = 1000
_INLINE_NUM = r"-?\d{1,12}(?:\.\d{1,12})?"
_INLINE_NAME = r"[A-Za-z_]\w{0,39}"
_INLINE_LITERAL = r"""(?:"[A-Za-z0-9_]{1,40}"|'[A-Za-z0-9_]{1,40}')"""
_INLINE_ARG = (
    r"(?:" + _INLINE_NUM + r"|" + _INLINE_NAME
    + r"(?:\." + _INLINE_NAME + r"){0,2}|" + _INLINE_LITERAL + r")"
)
_INLINE_ARGS = (
    r"(?:" + _INLINE_ARG + r"(?:\s*,\s*" + _INLINE_ARG + r"){0,5})?"
)
_INLINE_PARAM = _INLINE_NAME + r"(?:\s*=\s*" + _INLINE_ARG + r")?"
_INLINE_PARAMS = (
    r"(?:" + _INLINE_PARAM + r"(?:\s*,\s*" + _INLINE_PARAM + r"){0,5})?"
)
_INLINE_CALL = _INLINE_NAME + r"\(\s*" + _INLINE_ARGS + r"\s*\)"
_INLINE_UNIT = (
    r"(?:" + _INLINE_CALL + r"|" + _INLINE_NAME + r"|" + _INLINE_NUM + r")"
)
_INLINE_EXPR = (
    _INLINE_UNIT
    + r"(?:\s*(?:<=|>=|==|!=|<|>|[-+*/%])\s*" + _INLINE_UNIT + r")?"
)
_INLINE_PAYLOAD = (
    r"""(?:"[^"\n]{1,300}"|“[^”\n]{1,300}”|'[^'\n]{1,300}')"""
    r"|def\s+" + _INLINE_NAME + r"\s*\(\s*" + _INLINE_PARAMS
    + r"\s*\)\s*:\s*return\s+" + _INLINE_EXPR
    + r"|return\s+" + _INLINE_EXPR
    + r"|" + _INLINE_UNIT + r"\s*(?:<=|>=|==|!=|<|>)\s*" + _INLINE_UNIT
)
_INLINE_COMPARE = (
    r"(?:(?:strictly\s+)?(?:below|above|under|over|less\s+than|"
    r"greater\s+than|equal\s+to|not\s+equal\s+to|at\s+(?:least|most)|"
    r"no\s+(?:more|less)\s+than|at\s+or\s+(?:below|above))\s+"
    + _INLINE_NUM
    + r"|between\s+" + _INLINE_NUM + r"\s+and\s+" + _INLINE_NUM + r")"
)
_INLINE_NUMERIC_REQUIREMENT = (
    r"(?:(?:true|false|value|result)\s+)?"
    r"(?:" + _INLINE_COMPARE
    + r"|" + _INLINE_UNIT + r"\s*(?:<=|>=|==|!=|<|>)\s*" + _INLINE_UNIT
    + r")"
)
_INLINE_MECHANIC = (
    r"(?:subject[- ]verb\s+agreement|grammar|spelling|punctuation|"
    r"capitali[sz]ation|verb\s+tense|pronoun\s+agreement|"
    r"word\s+choice|syntax|parallel\s+structure|"
    r"singular/plural\s+agreement)"
)
_INLINE_MECHANICS = (
    r"(?:to\s+)?(?:use\s+)?(?:correct\s+|proper\s+)?"
    + _INLINE_MECHANIC
    + r"(?:\s*(?:,\s*(?:and\s+)?|and\s+)(?:correct\s+|proper\s+)?"
    + _INLINE_MECHANIC + r"){0,2}"
)
_INLINE_REQUIREMENT = (
    r"(?:(?:the\s+)?requirement(?:\s+is\b|\s*:)\s*"
    r"(?:" + _INLINE_NUMERIC_REQUIREMENT + r"|" + _INLINE_MECHANICS + r")"
    r"\s*\.)\s*"
)
_INLINE_OUTPUT = (
    r"(?:give|return|reply\s+with|respond\s+with|output|provide|show)\s+"
    r"(?:(?:just|only)\s+(?:(?:the|a)\s+)?"
    r"(?:corrected|fixed|revised)\s+"
    r"(?:return\s+statement|statement|line|expression|sentence|phrase|text|code|function)"
    r"|(?:(?:the|a)\s+)?(?:corrected|fixed|revised)\s+"
    r"(?:return\s+statement|statement|line|expression|sentence|phrase|text|code|function)\s+only)"
)
_INLINE_TARGET_DESCRIPTOR = r"(?:quoted|inline|synthetic)"
_INLINE_LANGUAGE = (
    r"(?:javascript|typescript|python|java|kotlin|swift|rust|ruby|php|"
    r"perl|sql|bash|shell|html|css|json|yaml|xml|markdown|go|c\+\+|c#|c)"
)
_INLINE_CORRECTION_RE = re.compile(
    r"review\s+(?:this|that|the)\s+(?:following\s+)?"
    r"(?:(?:" + _INLINE_TARGET_DESCRIPTOR + r")\s+)?"
    r"(?:(?:" + _INLINE_LANGUAGE + r")\s+)?"
    r"(?:snippet|code|text|sentence|phrase|line|expression|statement|function)"
    r"(?:\s+only)?\s*[.,:;-]?\s*"
    r"(?:" + _INLINE_PAYLOAD + r")\s*[.;]?\s*"
    r"(?:" + _INLINE_REQUIREMENT + r")?"
    + _INLINE_OUTPUT
    + r"\s*\.?"
    r"(?:\s*no\s+(?:tools|external\s+actions)"
    r"(?:\s+or\s+(?:tools|external\s+actions))?\s*\.?)?",
    re.IGNORECASE,
)


def _inline_correction_request(text: str) -> bool:
    raw = str(text or "")
    if len(raw) > _INLINE_MAX_RAW_LENGTH:
        return False
    normalized = re.sub(r"\s+", " ", raw).strip()
    return bool(_INLINE_CORRECTION_RE.fullmatch(normalized))


def _draft_only_review_mentions(normalized: str) -> bool:
    """Whether review appears only in draft context, not as an assessment ask.

    A drafting request can state that items need review, tell the drafted text
    to request review, or name an editorial/review note without asking Atom to
    assess anything. Direct assessment verbs, or a remaining request-shaped
    "review", keep the task a review.
    """
    if _NON_REVIEW_ASSESSMENT_RE.search(normalized):
        return False
    if not _DRAFT_REQUEST_RE.search(normalized):
        return False
    residual = _STATUS_REVIEW_RE.sub(" ", normalized)
    residual = _DELEGATED_REVIEW_RE.sub(" ", residual)
    residual = _EDITORIAL_REVIEW_NOUN_RE.sub(" ", residual)
    return not re.search(r"\breview\b", residual)


def _assessment_request(text: str) -> bool:
    """Whether the ask requests an assessment/judgment-shaped response.

    This is intentionally only a generic verb shape. The platform does not
    infer what the task's decisions are — the task-defined review contract
    supplies ``allowed_decisions`` from teaching/policy. A lookup without an
    assessment verb stays a lookup even when the agent has decision options.
    """
    normalized = str(text or "").lower()
    pattern = (
        r"\b(?:assess|evaluate|review|classify|decide|determine|recommend|"
        r"score|rank|triage)\b"
    )
    if not re.search(pattern, normalized):
        return False

    heading = _REVIEW_HEADING_RE.match(normalized)
    if heading and heading.group("label").strip():
        later_text = normalized[heading.end():]
        label = heading.group("label")
        prefix = _PLAIN_CONTEXT_PREFIX_RE.match(label)
        explicit_label = bool(heading.group("markdown") or prefix)
        checked_label = label[prefix.end():] if prefix else label
        if (explicit_label
                and not _HEADING_IMPERATIVE_RE.search(checked_label)
                and _LATER_DRAFTING_COMMAND_RE.search(later_text)):
            start, end = heading.span("review")
            normalized = normalized[:start] + normalized[end:]
            if not re.search(pattern, normalized):
                return False
    if _draft_only_review_mentions(normalized):
        return False
    return True


def review_requested(
    pending_task: Optional[Dict[str, Any]],
    message: str,
) -> bool:
    """Whether the accepted task retains a review obligation.

    Confirmation/recovery text ("go ahead") is not the objective. The stored
    original ask is authoritative; a review must not degrade to a workbook
    display merely because the current turn is a confirmation.
    """
    if not pending_task and _inline_correction_request(message):
        return False
    texts = []
    if isinstance(pending_task, dict):
        texts.extend([
            pending_task.get("review_original_message"),
            pending_task.get("original_message"),
        ])
    texts.append(message)
    return any(_assessment_request(str(text or "")) for text in texts if text)


async def _strict_named_workdrive_block(
    *,
    plan: Any,
    key: tuple,
    names: Dict[tuple, str],
    item_tokens: List[str],
    query: str,
    msg_text: str,
    context: Optional[Dict[str, Any]],
    catalog_truncated: bool,
    scan_attempt_id: str,
) -> str:
    """Opt-in strict WorkDrive read (issue 620 replay).

    The answer is derived ONLY from the existing
    ``UniversalIntegrationService._read_storage_file`` path: it downloads the
    exact resource in this execution, parses those bytes with
    ``inspect_workbook_bytes``, and returns the workbook artifact. A failed
    direct read is an explicit retrieval failure — the materialized copy is
    never used as a fallback under strict verification.
    """
    from core.answer_presentation import present_from_record
    from core.invocation_events import SCAN_END, record as _record_event
    from core.workbook_read_artifact import (
        extract_attributes,
        extract_field_requests,
    )
    from core.workdrive_direct_proof import (
        DOWNLOADED_KIND,
        MATERIALIZED_KIND,
        SCHEMA,
        join_proof_to_record,
        read_workdrive_workbook_direct,
    )

    ctx = dict(context or {})
    execution_id = str(ctx.get("execution_id") or "")
    file_name = names.get(key)
    resource_id = str(key[1] or "")
    meta = getattr(plan, "_result_meta", None)
    if not isinstance(meta, dict):
        meta = {}
        plan._result_meta = meta

    context_texts = [query] + ([msg_text] if msg_text else [])
    for entry in ctx.get("history") or []:
        if isinstance(entry, dict) and entry.get("message"):
            context_texts.append(str(entry["message"]))
    _attr_words = extract_attributes(context_texts, item_tokens)
    _field_requests = extract_field_requests(context_texts)

    direct = await read_workdrive_workbook_direct(
        user_id=ctx.get("user_id"),
        workspace_id=ctx.get("workspace_id"),
        resource_id=resource_id,
        file_name=file_name,
        query=query,
        context={
            **ctx,
            "history": ctx.get("history") or [],
            "requested_targets": ctx.get("requested_targets") or [],
        },
        execution_id=execution_id,
        tenant_id=ctx.get("tenant_id"),
    )
    data = direct.get("data") if isinstance(direct.get("data"), dict) else {}
    proof = direct.get("proof")
    workbook_read = (
        data.get("workbook_read")
        if isinstance(data.get("workbook_read"), dict) else None
    )
    failure = ""
    if direct.get("status") != "success":
        failure = str(direct.get("error") or "strict WorkDrive read failed")
    elif not isinstance(proof, dict) or proof.get("status") != "verified":
        failure = str(
            direct.get("error")
            or "downloaded workbook bytes are not verifiable")
    elif not workbook_read:
        failure = "downloaded workbook artifact unavailable"

    if failure:
        unavailable = {
            "schema": SCHEMA,
            "status": "unavailable",
            "reason": failure[:240],
            "provider": "zoho_workdrive",
            "resource_id": resource_id or None,
            "execution_id": execution_id or None,
            "evidence_kind": "direct_download_unavailable",
            "answer_source": MATERIALIZED_KIND,
            "materialized": True,
        }
        meta["direct_source_proof"] = unavailable
        meta["storage_read"] = {
            "service": "zoho_workdrive",
            "file_id": resource_id or None,
            "resource_id": resource_id or None,
            "file_name": file_name,
            "source": "zoho_workdrive",
            "identity_verified": False,
            "completed": False,
            "coverage_complete": False,
            "evidence_kind": MATERIALIZED_KIND,
            "direct_source_proof": unavailable,
            "execution_id": execution_id or None,
            "note": "strict direct WorkDrive read failed; no fallback used",
        }
        _record_event(
            SCAN_END,
            outcome="read_failed",
            evidence_revision=f"{resource_id}:unavailable",
            detail={"strict_workdrive_proof": False, "reason": failure[:240]},
        )
        return _with_grounding(
            "LIVE TOOL RESULTS (zoho_workdrive.read_storage_file) — the "
            f"strict direct WorkDrive read failed: {failure[:240]}. No "
            "materialized-copy fallback was served; report this as a "
            "RETRIEVAL FAILURE, never as an absence claim."
        )

    artifact_hash = str(
        workbook_read.get("content_hash")
        or workbook_read.get("sha256") or "")
    sheets = workbook_read.get("sheets") or []
    coverage = workbook_read.get("coverage") or {}
    artifact_complete = bool(
        workbook_read.get("all_sheets_searched")
        and not workbook_read.get("truncated")
        and coverage.get("complete")
    )
    prov = {
        "source": "zoho_workdrive",
        "resource_id": resource_id,
        "content_hash": artifact_hash,
        "content_hash_algorithm": "sha256",
        "ingested_at": (
            data.get("ingested_at") or workbook_read.get("ingested_at")
        ),
        "source_modified_at": data.get("source_modified_at"),
        "sheets_indexed": len(sheets),
        "sheets_searched": len(sheets),
    }
    coverage_limits = {
        "catalog_rows_seen": None,
        "catalog_truncated": bool(catalog_truncated),
        "indexed_sheets": len(sheets),
        "scanned_sheets": len(sheets),
        "row_display_cap": 8,
        "artifact_available": True,
        "artifact_complete": artifact_complete,
        "probe_failed": False,
        "unmaterialized_sheets": [],
        "read_status": coverage.get("read_status"),
        "absence_claimable": coverage.get("absence_claimable"),
        "unreadable_sheet_count": coverage.get("unreadable_sheet_count"),
        "error_category": coverage.get("error_category"),
        "strict_direct_download": True,
        "workbook_bytes_sha256": artifact_hash,
        "execution_id": execution_id,
    }
    artifact_outcomes = {
        str(outcome.get("target")): outcome
        for outcome in (coverage.get("outcomes") or [])
        if isinstance(outcome, dict)
    }
    record = _build_workbook_structured_record(
        item_tokens=item_tokens,
        artifact_outcomes=artifact_outcomes,
        per_item={},
        field_requests=_field_requests,
        file_name=file_name,
        prov=prov,
        coverage_limits=coverage_limits,
        evidence_action="new_read",
        attempt_id=scan_attempt_id,
        order_hint=" ".join(v for v in (query, msg_text) if v),
        source_service="zoho_workdrive",
        evidence_kind=DOWNLOADED_KIND,
        # The footer names the provenance the user can check: this answer
        # came from the downloaded copy of THIS workbook. "downloaded
        # bytes" named the transport, not the source, so an attribution
        # review could not join the footer to the workbook.
        live_vs_saved="downloaded copy",
    )
    record = join_proof_to_record(record, proof)
    answer = str(present_from_record(record).get("answer") or "")
    if not answer.strip():
        answer = (
            "Workbook read: downloaded WorkDrive bytes parsed but produced "
            "no per-item answer."
        )

    storage_read = {
        "service": "zoho_workdrive",
        "file_id": resource_id,
        "resource_id": resource_id,
        "file_name": file_name,
        "source": "zoho_workdrive",
        "evidence_kind": DOWNLOADED_KIND,
        "content_hash": artifact_hash,
        "content_hash_algorithm": "sha256",
        "content_sha256": data.get("content_sha256") or artifact_hash,
        "ingested_at": prov["ingested_at"],
        "source_modified_at": prov["source_modified_at"],
        "identity_verified": True,
        "completed": artifact_complete,
        "coverage_complete": artifact_complete,
        "coverage_limits": coverage_limits,
        "workbook_read": workbook_read,
        "read_completed": True,
        "served": True,
        "execution_id": execution_id,
        "direct_source_proof": proof,
        "strict_read_receipt": data.get("strict_read_receipt"),
        "structured_result": record,
        "rendered_answer": answer[:24000],
        "note": "strict direct WorkDrive read (downloaded bytes)",
    }
    meta["direct_source_proof"] = proof
    meta["storage_read"] = storage_read
    _set_structured_result(plan, record)
    _set_rendered_answer(plan, answer)
    _record_event(
        SCAN_END,
        outcome="new_read",
        evidence_revision=f"{artifact_hash}:downloaded",
        detail={
            "strict_workdrive_proof": True,
            "resource_id": resource_id,
            "sha256": artifact_hash,
            "execution_id": execution_id,
            "item_tokens": list(item_tokens or []),
        },
    )
    lines = [
        "LIVE TOOL RESULTS (zoho_workdrive.read_storage_file, file='"
        f"{file_name}') — the answer below was derived from the DOWNLOADED "
        "WorkDrive bytes in this execution:",
        "Source: DOWNLOADED COPY — resource="
        f"{resource_id}, sha256={artifact_hash}, "
        f"bytes={workbook_read.get('byte_length')}, execution={execution_id}",
        "Coverage — sheets searched="
        f"{len(sheets)}; coverage_complete={artifact_complete}",
        "",
        answer,
    ]
    return _with_grounding("\n".join(lines))


async def _datasets_named_file_block(
    user_id: Optional[str], query: str, context: Optional[Dict[str, Any]],
    plan: Any = None, llm_service: Any = None,
) -> Optional[str]:
    """A query that NAMES a catalogued file resolves to THAT file.

    Unique resolution first (exact/normalized name against the dataset
    catalog), an explicit ambiguity block when several catalogued files
    carry the name, and a fall-through to the catalog-wide probe when the
    named file is not catalogued (its rows carry their own file names, so
    the reply can report the named file absent).

    Rationale (live replay 2026-09-24, scratch wb-replay-1790248976): the
    query 'Consolidated Price List 2019.xlsx 381 U-22 …' executed as a
    catalog-wide content probe and returned rows from 'All Prices For All
    Parts INDUSTRIAL Sept 2026.xlsx' — the content token ('prices')
    outranked the named file. A wrong-file row is exactly the evidence
    substitution the workbook answer contract forbids; a named file must
    scope the evidence, not merely bias it.
    """
    try:
        from core.agent_file_context import (
            detect_file_mentions,
            explicit_file_kind,
            is_spreadsheet_task_mention,
            score_file_match,
        )
        from core.dataset_aggregation import (
            aggregate_named_dataset,
            looks_like_aggregate_request,
        )
        from core.sheet_dataset_service import (
            SHEET_ROW_COL,
            _probe_cached,
            _probe_named_file,
            candidate_probe_tokens,
            entries_for_file_sync,
            find_entries_sync,
            render_dataset_answer,
            sheet_datasets_enabled,
        )
    except ImportError:
        return None
    if not sheet_datasets_enabled():
        return None
    msg_text = _current_message_text(context) or ""
    lookup_text = " ".join(value for value in (query, msg_text) if value)
    _explicit_cell_read_turn = False
    try:
        from core.table_selection import has_explicit_cell_read

        _explicit_cell_read_turn = has_explicit_cell_read(lookup_text)
    except Exception:  # noqa: BLE001 — classifier is additive
        _explicit_cell_read_turn = False
    mentions = detect_file_mentions(lookup_text)
    if not mentions:
        # ANAPHORIC RESOLUTION (2026-09-29 row-338 incident): "find this
        # in the workbook" names no extension-ful filename. When the
        # caller already RESOLVED the file in this conversation (the
        # task's resource pin), that identity scopes the read — the same
        # executable-context rule the resume lane runs on. Without it
        # the named-file path returns None and a same-workbook targeted
        # ask falls to mail/integration search that cannot match cells.
        pinned = str((context or {}).get("named_file_mention")
                     or "").strip()
        if pinned:
            mentions = [pinned]
    if not mentions and not _explicit_cell_read_turn:
        return None
    if not mentions:
        # Explicit cell read with no named file: resolve against the bound
        # workspace catalog. The row reader selects a unique sheet or asks
        # for clarification when several candidates could satisfy the read.
        _cell_entries = await asyncio.to_thread(
            find_entries_sync, "", user_id,
            (context or {}).get("workspace_id"), 500)
        from core.table_selection import select_named_dataset
        try:
            sel = await asyncio.to_thread(
                select_named_dataset, _cell_entries or [], lookup_text)
        except Exception as _sel_err:  # noqa: BLE001 — named, never silent
            logger.warning("cell-read selection failed: %r", _sel_err)
            sel = {
                "status": "error",
                "reason": "selection_failed",
                "block": (
                    "LIVE TOOL RESULTS (datasets.select — deterministic): "
                    "the cell-read lane failed; no cells were read."
                ),
            }
        if plan is not None:
            _cell_meta = getattr(plan, "_result_meta", None)
            if not isinstance(_cell_meta, dict):
                _cell_meta = {}
                plan._result_meta = _cell_meta
            _cell_source = sel.get("source") or {
                "file_name": None,
                "sheet": sel.get("sheet"),
                "content_hash": None,
            }
            _cell_record = {
                "operation": "table_select",
                "status": sel.get("status"),
                "columns": sel.get("columns") or [],
                "predicate": sel.get("predicate"),
                "rows": sel.get("rows") or [],
                "selected_count": sel.get("selected_count", 0),
                "not_selected_count": sel.get("not_selected_count"),
                "source": _cell_source,
                "sql": sel.get("sql"),
                **(
                    {"requested_cells": list(sel.get("requested_cells"))}
                    if sel.get("requested_cells") else {}
                ),
            }
            _cell_complete = sel.get("status") == "complete"
            _cell_meta["table_selection"] = _cell_record
            _cell_meta["storage_read"] = {
                "service": "datasets",
                "file_id": None,
                "resource_id": None,
                "file_name": _cell_source.get("file_name"),
                "source": _cell_source.get("source"),
                "content_hash": _cell_source.get("content_hash"),
                "content_hash_algorithm": "sha1",
                "ingested_at": _cell_source.get("ingested_at"),
                "source_modified_at": _cell_source.get("source_modified_at"),
                "identity_verified": bool(
                    _cell_source.get("file_name")
                    and _cell_source.get("content_hash")),
                "completed": bool(_cell_complete),
                "coverage_complete": bool(_cell_complete),
                "coverage_limits": {},
                "rendered_answer": sel.get("answer") or "",
                "table_selection": _cell_record,
                "datasets_search": {
                    "executed": sel.get("status") not in
                    {"error", "clarification_required"},
                    "match_count": sel.get("selected_count", 0),
                    "coverage_complete": bool(_cell_complete),
                    "selection": True,
                },
                "note": (
                    "deterministic table selection"
                    if _cell_complete
                    else "selection did not complete"
                ),
            }
        return _with_grounding(str(sel.get("block") or ""))
    # FILE TYPE / CAPABILITY PRECEDENCE (2026-10-25): the dataset catalog
    # is a workbook reader. An explicit document extension is not a
    # workbook, even when the words look tabular ("price list.txt").
    # Extensionless names are resolved by the catalog layer before this
    # lane is chosen; when this lane is reached without a spreadsheet
    # mention, return None so the document/research lane can read it. A
    # dataset miss must never be rendered as "the document is absent".
    ws = (context or {}).get("workspace_id")
    dataset_mentions = [
        m for m in mentions if is_spreadsheet_task_mention(m)
    ]
    document_mentions = [
        m for m in mentions if explicit_file_kind(m) == "document"
    ]
    if document_mentions:
        if plan is not None:
            _scope_meta = getattr(plan, "_result_meta", None)
            if not isinstance(_scope_meta, dict):
                _scope_meta = {}
                plan._result_meta = _scope_meta
            _scope_meta["named_file_scope"] = {
                "mentions": list(mentions),
                "document_mentions": list(document_mentions),
                "dataset_mentions": list(dataset_mentions),
                "reader": (
                    "mixed" if dataset_mentions else "documents"
                ),
                "note": "dataset catalog is not applicable to this file type",
            }
        return None
    if not dataset_mentions:
        # EXTENSIONLESS IDENTITY BEFORE READER CHOICE: a name without a
        # suffix may be a workbook that the wording hints do not catch.
        # Resolve it against both workspace catalogs; only enter the
        # dataset lane when the dataset catalog actually owns it.
        try:
            from core.named_file_resolution import (
                resolve_named_file_intent,
            )

            _intent = resolve_named_file_intent(
                lookup_text, user_id, ws,
                pinned_mention=mentions[0],
            )
            _dataset_sources = [
                s for s in (_intent.get("sources") or [])
                if s.get("reader") == "datasets"
            ]
            if _intent.get("reader") == "datasets" and _dataset_sources:
                dataset_mentions = [
                    str(s.get("mention") or mentions[0])
                    for s in _dataset_sources
                ]
            else:
                if plan is not None:
                    _scope_meta = getattr(plan, "_result_meta", None)
                    if not isinstance(_scope_meta, dict):
                        _scope_meta = {}
                        plan._result_meta = _scope_meta
                    _scope_meta["named_file_scope"] = {
                        "mentions": list(mentions),
                        "document_mentions": list(document_mentions),
                        "dataset_mentions": list(dataset_mentions),
                        "reader": _intent.get("reader") or "unknown",
                        "note": ("dataset catalog is not applicable to "
                                 "this file type"),
                    }
                return None
        except Exception as _intent_err:  # noqa: BLE001
            logger.debug(
                "extensionless named-file resolution skipped: %r",
                _intent_err)
            return None
    entries = await asyncio.to_thread(
        find_entries_sync, "", user_id, ws, 500)
    catalog_rows_seen = len(entries or [])
    catalog_truncated = catalog_rows_seen >= 500
    by_file: Dict[tuple, List[Dict[str, Any]]] = {}
    names: Dict[tuple, str] = {}
    for entry in entries or []:
        key = (
            str(entry.get("source") or ""),
            str(entry.get("external_id") or ""),
        )
        by_file.setdefault(key, []).append(entry)
        names.setdefault(key, str(entry.get("file_name") or ""))

    def _keys_at(tiers) -> set:
        return {
            key for key, file_name in names.items()
            if any(
                score_file_match(mention, file_name) in tiers
                for mention in mentions
            )
        }

    exact_keys = _keys_at(("exact", "normalized"))
    if not exact_keys:
        contain_keys = _keys_at(("containment",))
        if len(contain_keys) == 1:
            exact_keys = contain_keys
        elif len(contain_keys) > 1:
            exact_keys = contain_keys
    if not exact_keys:
        if plan is None:
            return None
        _meta = getattr(plan, "_result_meta", None)
        if not isinstance(_meta, dict):
            _meta = {}
            plan._result_meta = _meta
        _meta["storage_read"] = {
            "service": "datasets",
            "file_name": mentions[0],
            "identity_verified": False,
            "completed": False,
            "coverage_complete": False,
            "evidence_kind": "materialized_copy",
            "note": "named file was not resolved in the indexed catalog",
        }
        return _with_grounding(
            "LIVE TOOL RESULTS (datasets.named-file) — the named file "
            f"'{mentions[0]}' is not present in the catalogued file index "
            f"({catalog_rows_seen} rows searched"
            + (", catalog limit reached" if catalog_truncated else "")
            + "). Report NOT FOUND IN THE INDEXED CONTENT SEARCHED; do not "
            "search or substitute another workbook."
        )
    if len(exact_keys) > 1:
        dup = ", ".join(
            f"'{names[key]}'" for key in sorted(exact_keys)
        )[:400]
        if plan is not None:
            _meta = getattr(plan, "_result_meta", None)
            if not isinstance(_meta, dict):
                _meta = {}
                plan._result_meta = _meta
            _meta["storage_read"] = {
                "service": "datasets",
                "file_name": mentions[0],
                "identity_verified": False,
                "completed": False,
                "coverage_complete": False,
                "note": "multiple catalogued files match the named file",
                # The candidate names ride the meta so the ASK lane can
                # render an honest clarification question (the block text
                # is narrator-directed; the user-facing question is built
                # from these). 2026-10-08: the empty-item honesty block
                # was overwriting this verdict with "the workbook was
                # read", which never happened.
                "candidates": [
                    names[k] for k in sorted(exact_keys)
                ],
            }
        return _with_grounding(
            "LIVE TOOL RESULTS (datasets.named-file) — the query names "
            f"'{mentions[0]}' but MULTIPLE catalogued files match: {dup}. "
            "Identity is ambiguous: ask the user which one, and do NOT "
            "present any of their rows as the named file."
        )

    key = next(iter(exact_keys))
    file_entries = list(by_file.get(key) or [])
    if key[1]:
        try:
            full_entries = await asyncio.to_thread(
                entries_for_file_sync, key[0], key[1]
            )
            if full_entries:
                file_entries = list(full_entries)
                catalog_truncated = len(full_entries) >= 500
        except Exception as file_entries_error:
            logger.debug(
                "named-file full catalog lookup failed: %r",
                file_entries_error,
            )
    has_materialized_rows = bool(file_entries) and all(
        entry.get("parquet_path") for entry in file_entries
    )
    unmaterialized_sheets = [
        str(entry.get("entity_name") or entry.get("sheet_name") or "<unnamed sheet>")
        for entry in file_entries if not entry.get("parquet_path")
    ]
    if not file_entries:
        return None

    # A materialized copy is not a grant. Check the caller's current source
    # grant before this lane reads rows; revoked and disconnected must not be
    # papered over with cached data.
    try:
        from core.integrations.token_store import connected_source_grant_state

        grant_user_id = user_id or (context or {}).get("user_id")
        blocked_states = {}
        for entry in file_entries:
            source_name = str(entry.get("source") or "")
            state = connected_source_grant_state(source_name, grant_user_id)
            if state in {"revoked", "disconnected"}:
                blocked_states[source_name or "unknown"] = state
        if blocked_states:
            if plan is not None:
                meta = getattr(plan, "_result_meta", None)
                if not isinstance(meta, dict):
                    meta = {}
                    plan._result_meta = meta
                meta["storage_read"] = {
                    "service": "datasets",
                    "file_id": key[1] or None,
                    "resource_id": key[1] or None,
                    "file_name": names.get(key),
                    "identity_verified": False,
                    "completed": False,
                    "served": False,
                    "coverage_complete": False,
                    "source_access": blocked_states,
                    "note": "connected source grant is not active",
                }
            state_text = ", ".join(
                f"{src}={state}" for src, state in sorted(blocked_states.items())
            )
            return _with_grounding(
                "LIVE TOOL RESULTS (datasets.named-file) — the connected "
                f"source grant is not active ({state_text}). No catalogued "
                "rows were served from the cached copy. Reconnect the source "
                "and retry; do not report the cached value as current."
            )
    except Exception as _grant_err:  # noqa: BLE001 — state check is best-effort
        logger.debug("named-file grant check skipped: %r", _grant_err)

    e0 = file_entries[0]
    hashes = {
        str(entry.get("content_hash") or "")
        for entry in file_entries
        if str(entry.get("content_hash") or "")
    }
    if len(hashes) > 1:
        if plan is not None:
            _meta = getattr(plan, "_result_meta", None)
            if not isinstance(_meta, dict):
                _meta = {}
                plan._result_meta = _meta
            _meta["storage_read"] = {
                "service": "datasets",
                "file_id": key[1] or None,
                "resource_id": key[1] or None,
                "file_name": names.get(key),
                "identity_verified": False,
                "completed": False,
                "coverage_complete": False,
                "content_hashes": sorted(hashes),
                "note": "multiple active content versions share the named file",
            }
        return _with_grounding(
            "LIVE TOOL RESULTS (datasets.named-file) — the named file has "
            "MULTIPLE active content versions in the catalog: "
            + ", ".join(sorted(hashes))
            + ". Do not select a version by name; ask which source version "
            "to use."
        )

    # OPERATION DISPATCH (2026-10-25 work order): a row-selection /
    # aggregation request is not an item lookup. Enter the existing
    # materialized-dataset query planner before _resolve_active_items so
    # sheet/predicate phrases never become item codes. The detail query
    # runs first; totals/gaps are computed deterministically in Decimal.
    _turn_operation = str(
        ((context or {}).get("turn_program") or {}).get("operation") or "")
    _aggregate_operation = _turn_operation == "aggregate"
    # An explicit compare turn outranks aggregation (the compare contract
    # carries a per-item outcome); the text-shape fallback must not
    # override that decided operation.
    if _turn_operation != "compare" and (
            _aggregate_operation or looks_like_aggregate_request(lookup_text)):
        try:
            agg = await aggregate_named_dataset(
                file_entries,
                lookup_text,
                llm_service,
                file_name=names.get(key),
            )
        except Exception as _agg_err:  # noqa: BLE001 — named, never silent
            logger.warning("named-file aggregation failed: %r", _agg_err)
            agg = {
                "status": "error",
                "complete": False,
                "gaps": [],
                "subtotals": {},
                "block": (
                    "LIVE TOOL RESULTS (datasets.aggregate — deterministic): "
                    "the aggregation lane failed; no total was computed."
                ),
            }
        if plan is not None:
            _agg_meta = getattr(plan, "_result_meta", None)
            if not isinstance(_agg_meta, dict):
                _agg_meta = {}
                plan._result_meta = _agg_meta
            _chosen_entry = next(
                (
                    entry for entry in file_entries
                    if " ".join(str(entry.get("entity_name") or "").lower().split())
                    == " ".join(str(agg.get("sheet") or "").lower().split())
                ),
                e0,
            )
            _content_hash = str(
                agg.get("version") or _chosen_entry.get("content_hash") or "")
            _agg_meta["datasets_aggregate"] = {
                "status": agg.get("status"),
                "complete": bool(agg.get("complete")),
                "selected_count": agg.get("selected_count", 0),
                "known_count": agg.get("known_count", 0),
                "source_row_count": agg.get("source_row_count"),
                "not_selected_count": agg.get("not_selected_count"),
                "source_status_counts": agg.get(
                    "source_status_counts") or {},
                "selected_status_counts": agg.get(
                    "selected_status_counts") or {},
                "gaps": agg.get("gaps") or [],
                "subtotals": agg.get("subtotals") or {},
                "file_name": names.get(key),
                "sheet": agg.get("sheet"),
                "content_hash": _content_hash or None,
                "source_modified_at": _chosen_entry.get(
                    "source_modified_at"),
                "ingested_at": _chosen_entry.get("ingested_at"),
                "coverage": agg.get("coverage") or {},
            }
            _agg_meta["storage_read"] = {
                "service": "datasets",
                "file_id": key[1] or None,
                "resource_id": key[1] or None,
                "file_name": names.get(key),
                "source": _chosen_entry.get("source"),
                "content_hash": _content_hash or None,
                "content_hash_algorithm": "sha1",
                "source_modified_at": _chosen_entry.get(
                    "source_modified_at"),
                "ingested_at": _chosen_entry.get("ingested_at"),
                # Identity verification is about the FILE, never about
                # whether the arithmetic happened to be complete.
                "identity_verified": bool(
                    names.get(key) and _content_hash),
                "completed": bool(agg.get("complete")),
                "coverage_complete": bool(
                    agg.get("complete")
                    and not (agg.get("coverage") or {}).get("truncated")),
                "coverage_limits": agg.get("coverage") or {},
                "note": (
                    "deterministic row selection/aggregation"
                    if agg.get("complete")
                    else "partial aggregation; named gaps/no complete total"
                ),
                "rendered_answer": agg.get("answer") or "",
                "gaps": agg.get("gaps") or [],
                "subtotals": agg.get("subtotals") or {},
                "datasets_aggregate": True,
                # The ACTUAL record, not just the marker: task settlement
                # needs the named gaps/completeness outside the ask/direct
                # lanes too.
                "aggregate_record": _agg_meta["datasets_aggregate"],
            }
            _agg_meta["datasets_search"] = {
                "executed": agg.get("status") != "error",
                "match_count": agg.get("selected_count", 0),
                "coverage_complete": bool(agg.get("complete")),
                "aggregate": True,
            }
        return _with_grounding(str(agg.get("block") or ""))

    # TABLE SELECTION (2026-10-27 core-release repair): "list these columns
    # for rows matching this condition" is a selection, not an item lookup.
    # The operation is resolved before item extraction and rendered from the
    # validated frame; no quantity/price/currency roles are required.
    _selection_operation = (
        _turn_operation == "table_select" or _explicit_cell_read_turn
    )
    if not _selection_operation:
        try:
            from core.table_selection import (
                is_table_selection_request as _is_table_selection,
            )

            _selection_operation = (
                _is_table_selection(lookup_text)
                # An assessment needs the deterministic subjects/facts
                # before the model may supply decisions. The same selection
                # boundary supplies them; narration never owns the table.
                or _assessment_request(lookup_text)
            )
        except Exception:  # noqa: BLE001 — classifier is additive
            _selection_operation = False
    if _turn_operation != "compare" and _selection_operation:
        from core.table_selection import select_named_dataset

        try:
            sel = await asyncio.to_thread(
                select_named_dataset, file_entries, lookup_text,
                file_name=names.get(key),
            )
        except Exception as _sel_err:  # noqa: BLE001 — named, never silent
            logger.warning("named-file selection failed: %r", _sel_err)
            sel = {
                "status": "error",
                "reason": "selection_failed",
                "block": (
                    "LIVE TOOL RESULTS (datasets.select — deterministic): "
                    "the selection lane failed; no rows were selected."
                ),
            }
        if plan is not None:
            _sel_meta = getattr(plan, "_result_meta", None)
            if not isinstance(_sel_meta, dict):
                _sel_meta = {}
                plan._result_meta = _sel_meta
            _sel_source = sel.get("source") or {
                "file_name": names.get(key),
                "sheet": sel.get("sheet"),
                "content_hash": e0.get("content_hash"),
            }
            _sel_record = {
                "operation": "table_select",
                "status": sel.get("status"),
                "columns": sel.get("columns") or [],
                "predicate": sel.get("predicate"),
                "rows": sel.get("rows") or [],
                "selected_count": sel.get("selected_count", 0),
                "not_selected_count": sel.get("not_selected_count"),
                "source": _sel_source,
                "sql": sel.get("sql"),
                **(
                    {"requested_cells": list(sel.get("requested_cells"))}
                    if sel.get("requested_cells") else {}
                ),
            }
            _sel_complete = sel.get("status") == "complete"
            _sel_meta["table_selection"] = _sel_record
            _sel_meta["storage_read"] = {
                "service": "datasets",
                "file_id": key[1] or None,
                "resource_id": key[1] or None,
                "file_name": _sel_source.get("file_name") or names.get(key),
                "source": _sel_source.get("source"),
                "content_hash": _sel_source.get("content_hash"),
                "content_hash_algorithm": "sha1",
                "ingested_at": _sel_source.get("ingested_at"),
                "source_modified_at": _sel_source.get("source_modified_at"),
                "identity_verified": bool(
                    _sel_source.get("file_name")
                    and _sel_source.get("content_hash")),
                "completed": bool(_sel_complete),
                "coverage_complete": bool(_sel_complete),
                "coverage_limits": {},
                "rendered_answer": sel.get("answer") or "",
                "table_selection": _sel_record,
                "datasets_search": {
                    "executed": sel.get("status") not in
                    {"error", "clarification_required"},
                    "match_count": sel.get("selected_count", 0),
                    "coverage_complete": bool(_sel_complete),
                    "selection": True,
                },
                "note": (
                    "deterministic table selection"
                    if _sel_complete
                    else "selection did not complete"
                ),
            }
        return _with_grounding(str(sel.get("block") or ""))

    sheet_names = sorted({
        str(entry.get("entity_name") or "").strip()
        for entry in file_entries
        if str(entry.get("entity_name") or "").strip()
    })
    # SHEET SCOPE THE READER ASSERTED (2026-09-30). Resolved against the
    # sheets THIS file actually indexes, so a phrase naming no real sheet
    # scopes nothing and the answer is unchanged. It reorders candidates so
    # the named sheet's rows reach the visible window; it never filters, so
    # no candidate can be eliminated by it (see
    # `answer_presentation.resolve_requested_sheets` for why this is a
    # ranking seam and not another `_disambiguation_criteria` door).
    _scope_sheets: List[str] = []
    _scope_sources: Dict[str, str] = {}
    try:
        from core.answer_presentation import resolve_requested_sheets

        _scope_sheets = resolve_requested_sheets(lookup_text, sheet_names)
        _scope_sources = {s: "message" for s in _scope_sheets}
        # STANDING-SCOPE HINTS (2026-09-30): sheet guidance the turn
        # DECISION extracted ("include tennsmith sheet for roper whitney
        # searches") rides the context in the user's own words. Resolved
        # against THIS file's indexed sheets exactly like a message
        # mention — a phrase naming no real sheet is ignored, never a
        # fabricated filter. Provenance is kept so the answer can say the
        # scope came from the user's standing preference, not guesswork.
        _hint_phrases = " ".join(
            str(h or "").strip()
            for h in ((context or {}).get("sheet_scope_hints") or [])
            if str(h or "").strip())
        if _hint_phrases:
            # The decision layer extracts the clause VERBATIM ("tennsmith
            # sheet" — often without the determiner the sheet-reference
            # grammar expects), so each hint is tried as-is AND with a
            # determiner. Resolution still requires a real catalog match;
            # a phrase naming no indexed sheet is ignored.
            _hint_probe = " ".join(
                f"the {str(h or '').strip()} "
                for h in ((context or {}).get("sheet_scope_hints") or [])
                if str(h or "").strip()) + _hint_phrases
            for _hs in resolve_requested_sheets(_hint_probe, sheet_names):
                if _hs not in _scope_sheets:
                    _scope_sheets.append(_hs)
                    _scope_sources[_hs] = "standing"
    except Exception as _scope_err:  # noqa: BLE001 — scope is optional
        logger.debug("workbook sheet scope unresolved: %r", _scope_err)
    ingested_values = sorted(
        str(entry.get("ingested_at") or "") for entry in file_entries
        if entry.get("ingested_at")
    )
    prov = {
        "source": e0.get("source"),
        "resource_id": e0.get("external_id"),
        "content_hash": e0.get("content_hash"),
        "ingested_at": ingested_values[-1] if ingested_values else None,
        "source_modified_at": e0.get("source_modified_at"),
        "sheets_indexed": len(sheet_names),
        "sheets_searched": len(file_entries),
    }
    provenance_line = (
        f"MATERIALIZED COPY — this evidence comes from the materialized "
        f"copy of '{names[key]}' (NOT a fresh read of the live file): "
        f"source={prov['source'] or '?'}, resource="
        f"{str(prov['resource_id'] or '?')[:44]}, ingested="
        f"{prov['ingested_at'] or '?'}, content_hash="
        f"{str(prov['content_hash'] or '?')[:20]} (sha1), "
        f"source_modified={prov['source_modified_at'] or 'unknown'}, "
        f"{prov['sheets_indexed']} sheet(s) indexed."
    )

    item_tokens = _resolve_active_items(query, context, candidate_probe_tokens)
    # REVIEW SUBJECT AUTHORITY: the accepted objective names the records; the
    # filename and field labels are not read targets. Apply the same accepted
    # contract to the READ, not only to the review validator.
    try:
        if _assessment_request(lookup_text):
            from core.review_contract import build_accepted_contract

            _accepted_read_contract = build_accepted_contract(
                lookup_text,
                catalogued_names=[str(names.get(key) or "")],
                source_version=str(prov.get("content_hash") or ""),
            )
            _accepted_read_subjects = list(
                _accepted_read_contract.get("subjects") or [])
            if _accepted_read_subjects:
                item_tokens = _accepted_read_subjects
                logger.info(
                    "[review-read] accepted subjects replace mined targets: "
                    "%r", item_tokens)
    except Exception as _review_read_err:  # noqa: BLE001 — additive
        logger.debug("review-read subject filter skipped: %r",
                     _review_read_err)

    # IDENTITY-SHAPE FILTER ON THE ITEM SET (2026-10-01 live finding, T2
    # of the consistency run): an assertion like 'no. 381 is on Tennsmith
    # sheet under row 338' mined THREE items — 381 (real,
    # identifier-prefixed), 'Tennsmith' (the SHEET NAME), and '338' (the
    # ROW NUMBER) — so the answer carried junk rows for the sheet and
    # the row. Generic rules, same family as the canvas extractor:
    #   (a) a token that IS a sheet name of THIS workbook is a scope,
    #       not an item;
    #   (b) a bare number that follows 'row'/'R' in the message is a
    #       row locator, not an item;
    #   (c) otherwise the ITEM itself must be code-shaped.
    # SHAPE IS JUDGED ON THE ITEM, NOT ON PRESENCE IN THE TURN TEXT
    # (2026-10-01 regression): the first version of this filter kept
    # only items the current message restates — which wiped every item
    # the reader did NOT mine from the ask: the stored objective's
    # inherited set ('check the other machinery…' carries
    # ['381','U-22','622','SLE24-16','1624','GSL48-16'], the ask names
    # none of them → out=[]) and the probe-fallback tokens, leaving the
    # read nothing to search (measured: per-item tables rendered empty).
    # Caller-supplied requested/revised targets are additionally trusted
    # outright — durable objective state, the same rule
    # _named_file_targets documents ("trusted and never filtered").
    _id_trusted = {
        re.sub(r"[^0-9a-z]+", "", str(v).strip().lower())
        for v in [
            *((context or {}).get("requested_targets") or []),
            *((context or {}).get("revised_targets") or []),
        ]
        if str(v).strip()
    }
    try:
        import re as _id_re

        _id_whole = " ".join(v for v in (query, msg_text) if v)
        _id_sheets = {str(x).strip().lower() for x in (sheet_names or [])}
        _id_rownums = {
            m.group(1).lower()
            for m in _id_re.finditer(
                r"\brow\s+(\d{1,6})\b", _id_whole,
                _id_re.IGNORECASE)}
        _id_filtered = []
        try:
            from core.workbook_read_artifact import identity_shaped_item
        except Exception:  # noqa: BLE001 — fallback keeps inline rule
            identity_shaped_item = None
        for _id_t in item_tokens:
            _id_low = str(_id_t).strip().lower()
            if _id_low in _id_sheets or _id_low in _id_rownums:
                continue
            if _id_low in _id_trusted or re.sub(
                    r"[^0-9a-z]+", "", _id_low) in _id_trusted:
                _id_filtered.append(_id_t)
                continue
            # CODE-SHAPE KEEP RULE, judged per item via the one shared
            # predicate (2026-10-01, PEXTO finding): a word with a digit
            # >=3 chars ('381', 'SLE24-16') or a capitalized alpha >=4
            # ('PEXTO'; 'Manual Flanger' via its capitalized word). Bare
            # <=2-digit numerics and lowercase prose drop.
            _shaped = (
                identity_shaped_item(_id_t)
                if identity_shaped_item is not None else any(
                    (len(w) >= 3 and _id_re.search(r"\d", w))
                    or (w[:1].isupper() and w.isalpha() and len(w) >= 4)
                    for w in str(_id_t).split()))
            if _shaped:
                _id_filtered.append(_id_t)
        logger.info(
            "[item-filter] in=%r sheets=%r rownums=%r out=%r",
            list(item_tokens), sorted(_id_sheets)[:6],
            sorted(_id_rownums), _id_filtered)
        if _id_filtered or _id_sheets or _id_rownums:
            item_tokens = _id_filtered
    except Exception as _id_err:  # noqa: BLE001 — filter is advisory
        logger.debug("item identity filter skipped: %r", _id_err)
    # REFERENCE-RECOGNITION GATE (2026-09-30) — ONE decision point for
    # "does this turn refer to the conversation's prior retrieval work,
    # or does it ask for something of its own?". Research-grounded:
    # conversation→standalone condensation before retrieval is the
    # established lineage (InfoCQR, CONQRR, ConvSearch-R1; Apple's joint
    # ellipsis+anaphora work), and the repo's own labeled gate set
    # measured this question kind as the one local readouts pass
    # (JevK5-9B 4/4, Qwen3.5-4B 4/4 — see RESEARCH_ollaya_jev.md). The
    # recognition runs floor-first (deterministic retrieval-noun regex,
    # free and auditable) with the cheap-NLU residue behind the same
    # interface as every other refinement verdict — fail-closed to the
    # floor when disabled, cached, breaker-open or errored.
    #
    # ROUTING TABLE for a turn that names a sheet and carries NO item
    # codes of its own (own-items present → normal scoped read, as
    # before):
    #   reference recognized (floor regex or NLU residue)
    #     → scoped RE-RUN of the active objective's items
    #   no reference → the plain reading: a LISTING of the named sheet
    #     (inherited targets do NOT silently redirect it — routing must
    #     not depend on which carriers happen to be populated).
    _retrieval_reference = bool(_RETRIEVAL_REFERENCE_RE.search(
        " ".join(v for v in (query, msg_text) if v)))
    _context_targets = [
        str(v).strip() for v in
        ((context or {}).get("requested_targets") or [])
        if str(v).strip()]
    # THE TURN PROGRAM IS AUTHORITATIVE (2026-10-01, migration step 1):
    # when the caller decided the interpretation ONCE (turn-program-1 on
    # the context), the reader EXECUTES it — reference and target set
    # come from the program, and this gate skips its own re-derivation
    # (deciding the same question twice, slightly differently per lane,
    # is how the lanes diverged). Absent a program (other callers), the
    # reader's own computation stands unchanged.
    _turn_program = (context or {}).get("turn_program")
    _program_present = (
        isinstance(_turn_program, dict)
        and _turn_program.get("schema") == "turn-program-1")
    _own_item_tokens: List[str] = []
    # VALUE-LOOKUP Subjects (2026-10-01, recorded gap): 'find the price
    # for the PEXTO 888 shearmaker' carries a subject the item rules
    # correctly reject as a code ('888' bare numeric) — but the ask is a
    # VALUE LOOKUP, not a listing. When a value is requested and no item
    # survived, mine the subject from the ask itself so the read runs
    # honestly (candidates or a stated miss) instead of listing a sheet
    # the user never asked to see.
    try:
        from core.workbook_read_artifact import (
            extract_field_requests as _vfr,
            extract_targets as _vext,
        )

        _value_request = bool(_vfr(
            [query] + ([msg_text] if msg_text else [])))
        if _value_request and not item_tokens:
            item_tokens = _vext(query, [msg_text] if msg_text else [], [])
    except Exception:  # noqa: BLE001 — subject mining is advisory
        _value_request = False
    if _program_present:
        _tp_ref = _turn_program.get("reference") or {}
        _tp_set = _turn_program.get("target_set") or {}
        _retrieval_reference = bool(_tp_ref.get("prior_retrieval"))
        if _tp_set.get("kind") == "explicit":
            _own_item_tokens = [
                str(v).strip() for v in (_tp_set.get("items") or [])
                if str(v).strip()]
    elif _scope_sheets:
        try:
            # TURN-ONLY items: what THIS message asks for in its own
            # words — not inherited targets, not history-mined mentions
            # (an earlier turn's "381" must not masquerade as this
            # turn's ask and silently turn a listing into a scan).
            from core.workbook_read_artifact import extract_targets

            _own_item_tokens = extract_targets(
                query, [msg_text] if msg_text else [], [])
        except Exception:  # noqa: BLE001 — own-item probe is advisory
            _own_item_tokens = []
        if (not _retrieval_reference and not _own_item_tokens
                and (item_tokens or _context_targets)):
            # Floor silent, nothing of the turn's own, and an objective
            # EXISTS that the words could be referring to — this is
            # exactly the residue ("pull up what you found on the
            # tennsmith sheet") the noun list cannot anticipate. The
            # verdict decides re-run vs listing; None keeps the floor
            # (no noun → the plain listing reading).
            try:
                from core.llm.cheap_nlu import refers_to_prior_retrieval

                _ref_verdict = await refers_to_prior_retrieval(
                    " ".join(v for v in (query, msg_text) if v))
                _retrieval_reference = _ref_verdict is True
            except Exception as _ref_err:  # noqa: BLE001 — floor follows
                logger.debug(
                    "prior-retrieval residue judgment skipped: %r", _ref_err)
    # Reference recognized but NOTHING to re-run (no stored objective)?
    # The listing is the graceful degradation — a named sheet served
    # beats an empty scan.
    _browse_intent = bool(
        _scope_sheets
        and not _own_item_tokens
        and not item_tokens
        and (not _retrieval_reference or not _context_targets))
    if _browse_intent:
        # SCOPED BROWSE (2026-09-30, 'show me the tennsmith sheet
        # searches' follow-up): the user asked to SEE a sheet with no
        # item codes. inspect_dataset_entries needs item targets and
        # yields zero outcomes for this shape, so list the scoped
        # sheets' rows directly — deterministic, capped, honest. The
        # rows are stamped as a structured RECORD (the schema the ask
        # lane's presenter consumes), not the raw read artifact.
        try:
            import pandas as _pd

            from core.answer_presentation import (
                new_attempt_id as _naid,
                present_from_record as _pfr,
            )
            from core.invocation_events import (
                SCAN_END,
                SCAN_START,
                Timer as _Timer,
                record as _rec,
            )

            _scan_id = _naid()
            _scan_timer = _Timer()
            _rec(SCAN_START, execution_id=(context or {}).get(
                "execution_id"),
                session_id=(context or {}).get("session_id"),
                request_id=(context or {}).get("request_id"),
                attempt_id=_scan_id)
            _rows_by_sheet: Dict[str, List[Dict[str, Any]]] = {}
            _sheet_totals: Dict[str, Optional[int]] = {}
            for _e in file_entries:
                _sheet_name = str(
                    _e.get("entity_name") or "").strip()
                if _sheet_name not in _scope_sheets:
                    continue
                try:
                    _sheet_totals[_sheet_name] = int(_e.get("row_count"))
                except (TypeError, ValueError):
                    _sheet_totals[_sheet_name] = None
                _df = await asyncio.to_thread(
                    _pd.read_parquet, _e.get("parquet_path"))
                _rowcol = ("__sheet_row"
                           if "__sheet_row" in _df.columns else None)
                _shown = 0
                for _, _row in _df.iterrows():
                    if _shown >= 12:
                        break
                    _cells = [
                        (str(_c), _row[_c]) for _c in _df.columns
                        if _c != _rowcol
                        and str(_row[_c]) not in ("", "nan", "None")]
                    if not _cells:
                        continue
                    _rn = (int(_row[_rowcol]) if _rowcol
                           and str(_row[_rowcol]).isdigit()
                           else _shown + 1)
                    _rows_by_sheet.setdefault(_sheet_name, []).append(
                        {"row": _rn, "cells": _cells[:4]})
                    _shown += 1
            if not any(_rows_by_sheet.values()):
                logger.debug(
                    "scoped browse: no readable rows on %s",
                    _scope_sheets)
            else:
                _browse_record = _build_sheet_browse_record(
                    scope_sheets=_scope_sheets,
                    rows_by_sheet=_rows_by_sheet,
                    sheet_total_rows=_sheet_totals,
                    file_name=names[key],
                    prov=prov,
                    catalog_truncated=catalog_truncated,
                    indexed_sheets=len(sheet_names),
                    scanned_sheets=len(file_entries),
                    attempt_id=_scan_id,
                )
                _stamp_named_file_meta(
                    plan, key, names, [], prov,
                    coverage_complete=True,
                    coverage_limits=dict(
                        _browse_record.get("coverage") or {}),
                    workbook_read=None,
                )
                _browse_meta = getattr(plan, "_result_meta", None)
                if isinstance(_browse_meta, dict):
                    _browse_sr = _browse_meta.get("storage_read")
                    if isinstance(_browse_sr, dict):
                        _browse_sr.update({
                            "sheet_scope": _scope_sheets,
                            "browse": True,
                        })
                _set_structured_result(plan, _browse_record)
                _set_rendered_answer(
                    plan, str(_pfr(_browse_record).get("answer") or ""))
                _lines = [
                    "LIVE TOOL RESULTS (datasets.named-file, file='"
                    + names[key] + "') — the request asked to SEE the "
                    "sheet(s) "
                    + ", ".join(_scope_sheets)
                    + "; their rows follow (up to 12 per sheet):"
                ]
                for _sheet, _rows in _rows_by_sheet.items():
                    _lines.append("- sheet " + _sheet + ":")
                    _lines.extend(
                        "  R" + str(_r["row"]) + ": " + ", ".join(
                            f"{_n}={_v}" for _n, _v in _r["cells"])
                        for _r in _rows)
                _rec(SCAN_END, attempt_id=_scan_id,
                     duration_ms=_scan_timer.ms())
                return _with_grounding("\n".join(_lines))
        except Exception as _browse_err:  # noqa: BLE001 — browse is optional
            logger.warning(
                "sheet-scope browse failed: %r", _browse_err)
    # Did this turn REVISE the objective? When it did, `item_tokens` is the
    # revised set and therefore the requested ORDER, and the asking turn's
    # text must not re-sort it (see the `order_hint` argument below).
    revised_targets = [
        str(v).strip() for v in ((context or {}).get("revised_targets") or [])
        if str(v).strip()
    ]
    # Attempt identity is allocated BEFORE retrieval: every invocation
    # outcome below binds to this id, including failures. Scan entry/exit
    # rows make retrieval invocations countable per execution/attempt.
    from core.answer_presentation import new_attempt_id
    from core.invocation_events import (
        SCAN_END,
        SCAN_START,
        Timer,
        record as record_event,
    )

    _scan_attempt_id = new_attempt_id()
    _scan_timer = Timer()
    _scan_ctx = {
        "execution_id": (context or {}).get("execution_id"),
        "session_id": (context or {}).get("session_id")
        or (context or {}).get("conversation_id"),
        "request_id": (context or {}).get("request_id"),
        "attempt_id": _scan_attempt_id,
    }
    record_event(SCAN_START, **_scan_ctx)
    if (
        (context or {}).get("strict_workdrive_proof")
        and str(key[0] or "") == "zoho_workdrive"
        and str(key[1] or "")
    ):
        # STRICT OPT-IN (issue 620): bypass the materialized-copy scan and
        # answer only from the bytes downloaded by _read_storage_file.
        return await _strict_named_workdrive_block(
            plan=plan,
            key=key,
            names=names,
            item_tokens=item_tokens,
            query=query,
            msg_text=msg_text,
            context={**(context or {}), "user_id": user_id},
            catalog_truncated=catalog_truncated,
            scan_attempt_id=_scan_attempt_id,
        )
    aliases_tried: Dict[str, List[str]] = {}
    per_item: Dict[str, Optional[Dict[str, Any]]] = {}
    probe_failed = False
    for token in item_tokens:
        record = None
        tried: List[str] = []
        for variant in _named_file_aliases(token):
            tried.append(variant)
            try:
                record = await asyncio.to_thread(
                    _probe_cached, file_entries, variant, 8
                )
            except Exception as probe_error:
                probe_failed = True
                logger.debug(
                    "named-file probe failed for %s on %s: %r",
                    token, variant, probe_error,
                )
                record = None
            if record:
                break
        aliases_tried[token] = tried
        per_item[token] = record
    recs = [record for record in per_item.values() if record]
    if not recs and not item_tokens:
        record = await asyncio.to_thread(
            _probe_named_file, file_entries, 20
        )
        if record:
            recs.append(record)

    workbook_read: Optional[Dict[str, Any]] = None
    render_artifact: Optional[str] = None
    if has_materialized_rows:
        try:
            from core.workbook_read_artifact import (
                inspect_dataset_entries,
                render_workbook_artifact,
            )

            context_texts = [query]
            if msg_text:
                context_texts.append(msg_text)
            for entry in (context or {}).get("history") or []:
                if isinstance(entry, dict) and entry.get("message"):
                    context_texts.append(str(entry["message"]))
            # BRAND-CONTEXT CHANNEL (2025-09-25 review round 5): identity
            # hints may come from any text, tagged with PROVENANCE — the
            # user's ask (supplied), assistant answers and the canvas body
            # (inferred assertions requiring row-identity schema
            # confirmation). Entity extraction still sees user-only
            # context_texts; the contamination rule holds.
            def _brand_entry_parts(entry: Any) -> tuple:
                if not isinstance(entry, dict):
                    return [(str(entry or ""), "user")]
                parts = []
                if str(entry.get("message") or "").strip():
                    parts.append((str(entry["message"]), "user"))
                response = entry.get("response")
                response_text = ""
                if isinstance(response, dict):
                    response_text = str(
                        response.get("message") or "")
                elif isinstance(response, str):
                    response_text = response
                content = entry.get("content")
                if isinstance(content, str) and content.strip():
                    response_text = content  # panel {role, content} shape
                if response_text.strip():
                    parts.append((response_text, "inferred"))
                return parts or [(" ".join(
                    str(v) for v in entry.values()
                    if isinstance(v, (str, int, float))), "inferred")]

            _brand_texts: List[Any] = [(query, "user")]
            if msg_text:
                _brand_texts.append((msg_text, "user"))
            for entry in (context or {}).get("history") or []:
                _brand_texts.extend(_brand_entry_parts(entry))
            _canvas_ctx = (context or {}).get("canvas")
            if isinstance(_canvas_ctx, dict):
                _canvas_json = json.dumps(_canvas_ctx, default=str)
                _brand_texts.append((_canvas_json, "inferred"))
            _field_requests = []
            try:
                from core.workbook_read_artifact import (
                    extract_attributes,
                    extract_field_requests,
                )

                _attr_words = extract_attributes(
                    [query] + ([msg_text] if msg_text else []),
                    item_tokens,
                )
                _field_requests = extract_field_requests(
                    [query] + ([msg_text] if msg_text else [])
                )
            except Exception:  # noqa: BLE001 — attribute extraction optional
                _attr_words = []
                _field_requests = []
            # SOURCE-REFERENCE REFINEMENT (2026-09-29 row-338 seam four):
            # possessives the deterministic communication-noun floor does
            # not settle ("Meera's Notion page", "Sam's ticket queue")
            # are judged by the cheap-NLU layer — a source reference
            # names WHERE to look and must never become a row constraint.
            # Fail-closed: no verdict ⇒ floor behavior; disabled under
            # TESTING/kill switch ⇒ zero LLM calls.
            _source_ref_names: List[str] = []
            try:
                from core.llm.cheap_nlu import (
                    is_source_reference,
                    switch_enabled as _nlu_switch_on,
                )
                from core.workbook_read_artifact import (
                    possessive_source_candidates,
                )

                if _nlu_switch_on():
                    _cands = possessive_source_candidates(context_texts)
                    for _cand in _cands[:4]:
                        if await is_source_reference(
                                _cand["possessor"], _cand["noun"]):
                            _source_ref_names.append(_cand["possessor"])
            except Exception:  # noqa: BLE001 — refinement is optional
                _source_ref_names = []
            # CROSS-CONVERSATION WORKBOOK BINDINGS (2026-10-01, the
            # cross-session memory gap): a user-confirmed row is a fact
            # about the WORKBOOK revision, not one chat. The session/task
            # carriers are empty on a FRESH conversation's first read, so
            # the merge happens HERE — after the reader resolved the
            # file (content_hash known), before the scan pins candidates.
            # Both scopes required (workspace AND revision), matching the
            # orchestrator-side gate; the reader itself still honors only
            # bindings whose content_hash equals this revision's.
            def _workbook_binding_disambiguation():
                dis = dict((context or {}).get("disambiguation") or {})
                try:
                    from core import dialogue_state as _ds

                    _ws = (context or {}).get("workspace_id")
                    if (not _ws or not prov.get("content_hash")
                            or not item_tokens):
                        return dis
                    extra = _ds.workbook_bindings(
                        _ws, prov.get("content_hash"), list(item_tokens))
                    if not extra:
                        return dis
                    merged = list(dis.get("resolved_bindings") or [])
                    have = {
                        (str(b.get("item") or "").lower(),
                         str(b.get("sheet") or "").lower(), b.get("row"))
                        for b in merged if isinstance(b, dict)}
                    for b in extra:
                        _k = (str(b.get("item") or "").lower(),
                              str(b.get("sheet") or "").lower(),
                              b.get("row"))
                        if _k not in have:
                            merged.append(b)
                    dis["resolved_bindings"] = merged[:64]
                except Exception:  # noqa: BLE001 — memory tier is optional
                    pass
                return dis

            _review_ask = _assessment_request(lookup_text)
            workbook_read = await asyncio.to_thread(
                inspect_dataset_entries,
                file_entries,
                names[key],
                query=query,
                context_texts=context_texts,
                targets=item_tokens,
                attributes=_attr_words,
                requested_fields=_field_requests,
                # A review gets the whole matched row; its named fields are
                # the contract that must all resolve, or coverage stays
                # incomplete (never a verified partial review).
                include_all_fields=_review_ask,
                require_requested_fields=_review_ask,
                provider=prov["source"],
                resource_id=prov["resource_id"],
                source_metadata=e0.get("source_metadata") or {},
                content_hash=prov["content_hash"],
                content_hash_algorithm="sha1",
                ingested_at=prov["ingested_at"],
                disambiguation=_workbook_binding_disambiguation(),
                attribute_texts=_brand_texts,
                source_reference_names=_source_ref_names,
            )
            render_artifact = render_workbook_artifact(workbook_read)
        except Exception as artifact_error:
            logger.debug(
                "named-file dataset artifact unavailable: %r", artifact_error
            )
            workbook_read = None
            render_artifact = None

    artifact_outcomes = {
        str(outcome.get("target")): outcome
        for outcome in ((workbook_read or {}).get("coverage") or {}).get(
            "outcomes", []
        )
    }
    artifact_complete = bool(
        workbook_read
        and workbook_read.get("all_sheets_searched")
        and not workbook_read.get("truncated")
        and ((workbook_read.get("coverage") or {}).get("complete"))
    )
    coverage_complete = bool(
        not catalog_truncated
        and not unmaterialized_sheets
        and (
            artifact_complete
            if has_materialized_rows
            else not probe_failed
        )
    )
    coverage_limits = {
        "catalog_rows_seen": catalog_rows_seen,
        "catalog_truncated": catalog_truncated,
        "indexed_sheets": len(sheet_names),
        "scanned_sheets": len(file_entries),
        "row_display_cap": 8,
        "alias_probes": aliases_tried,
        "artifact_available": bool(workbook_read),
        "artifact_complete": artifact_complete,
        "probe_failed": probe_failed,
        "unmaterialized_sheets": unmaterialized_sheets,
    }
    # READ VERDICT, not evidence count (2026-09-26). The scan reports which
    # sources it could open; without this the record's coverage block could not
    # name WHY a result is missing, and the renderer could not tell a failed
    # read from an absence.
    _read_coverage = (workbook_read or {}).get("coverage") or {}
    if isinstance(_read_coverage, dict):
        coverage_limits["read_status"] = _read_coverage.get("read_status")
        coverage_limits["absence_claimable"] = _read_coverage.get(
            "absence_claimable")
        coverage_limits["unreadable_sheet_count"] = _read_coverage.get(
            "unreadable_sheet_count")
        coverage_limits["error_category"] = _read_coverage.get(
            "error_category")
    prov["sheets_searched"] = len(file_entries)
    prov["aliases_tried"] = aliases_tried
    _stamp_named_file_meta(
        plan,
        key,
        names,
        item_tokens,
        prov,
        coverage_complete=coverage_complete,
        coverage_limits=coverage_limits,
        workbook_read=workbook_read,
    )
    _sheets = (workbook_read or {}).get("sheets") or []
    _scanned_ok = any(
        isinstance(s, dict) and s.get("searched") for s in _sheets)
    _read_status = coverage_limits.get("read_status")
    # Observation tristate (boundary evidence, not object existence): a
    # completed zero-match read is new_read; a source that was searched and
    # could not be read is read_failed; nothing to scan at all is unverified
    # (missing observation, never proof of failure).
    #
    # A FAILED READ OUTRANKS A PROBE HIT. The content probe answers "no hit"
    # for a damaged parquet exactly as it does for an absent token (its DuckDB
    # and pandas legs both swallow the read error), so `bool(recs)` was True on
    # a record with zero rows and the attempt was stamped `new_read` — which
    # rendered as a confident absence for a source nobody had read. The scan's
    # per-source verdict is the observation that can actually tell them apart.
    # R4 SCRATCH SOURCE COUNTER (env-gated; only the diagnostic world
    # sets ATOM_R4_DIAG=1): ONE attributable source-executor event per
    # read ATTEMPT (read_invoked) and ONE per read COMPLETION
    # (read_completed with verdict + row count). Invocation and completion
    # stay distinct: recovery must add zero invocations, while an explicit
    # refresh remains legitimate new work with its own identities +
    # timestamps. Mapping: plan_execution_id keys the event to the
    # planner execution that authorized the read; content_hash keys it to
    # the served copy's identity (the original read's version). ONE
    # canonical explicit scratch dir (no cwd fallback); missing config or
    # missing execution identity invalidates the diagnostic (no
    # null-keyed event, never written elsewhere).
    if _read_status == "failed":
        _scan_action = "read_failed"
    elif bool(recs) or _scanned_ok:
        _scan_action = "new_read"
    elif not file_entries:
        _scan_action = "unverified"
    else:
        _scan_action = "read_failed"
    _record_r4_source_counter(
        plan=plan, prov=prov, recs=recs,
        read_status=_read_status, scan_action=_scan_action)
    _scan_revision = (
        f"{prov.get('content_hash') or '?'}:"
        f"{prov.get('ingested_at') or '?'}"
    )
    try:
        _set_structured_result(
            plan,
            _build_workbook_structured_record(
                item_tokens=item_tokens,
                artifact_outcomes=artifact_outcomes,
                per_item=per_item,
                field_requests=_field_requests,
                file_name=names.get(key),
                prov=prov,
                coverage_limits=coverage_limits,
                evidence_action=_scan_action,
                attempt_id=_scan_attempt_id,
                # A REVISED OBJECTIVE IS ITS OWN ORDERING AUTHORITY
                # (2026-09-27). `order_hint` re-sorts the resolved items by
                # where they first appear in the asking turn's text, and
                # anything the text cannot see sorts LAST. For a set edit
                # that is exactly wrong twice over: the text is the
                # SUPERSEDED ask (it still names the outgoing item), and the
                # incoming item is by definition absent from it. Measured:
                # "Replace U-22 with U-38" rendered U-38 dead last instead of
                # in U-22's slot, so the answer read as an append rather than
                # the swap that was asked for. When the turn revised the
                # objective, `item_tokens` already IS the requested order, so
                # the hint is dropped rather than allowed to override it.
        order_hint=None if revised_targets else " ".join(
            value for value in (query, msg_text) if value),
        requested_sheets=_scope_sheets,
        scope_sources=_scope_sources,
    ),
        )
    except Exception as _sr_err:  # noqa: BLE001 — structured record optional
        logger.debug("workbook structured record skipped: %r", _sr_err)
    record_event(SCAN_END, outcome=_scan_action,
                 evidence_revision=_scan_revision,
                 duration_ms=_scan_timer.ms(),
                 # PER-ITEM TRACE (2026-09-27). A scan_end row with no detail
                 # cannot answer "why did this item miss?", which is exactly the
                 # question a wrong 'no matching row' raises — the trace has to
                 # carry what was asked, what was tried, and what each item
                 # resolved to, or the failure is only reproducible, not
                 # diagnosable. Sizes are bounded; no row content is recorded.
                 detail={
                     "source": str(mentions[0]) if mentions else None,
                     "resolved_key": [str(key[0]), str(key[1])] if file_entries else None,
                     "dataset_entries": len(file_entries or []),
                     "catalog_rows_seen": catalog_rows_seen,
                     "catalog_truncated": catalog_truncated,
                     "item_tokens": list(item_tokens or []),
                     "aliases_tried": {k: list(v or [])[:6]
                                       for k, v in list(aliases_tried.items())[:12]},
                     "per_item": {
                         item: ("matched" if rec else "miss")
                         for item, rec in list(per_item.items())[:20]
                     },
                      "matched_sheets": list(sheet_names or [])[:8],
                      "requested_sheets": list(_scope_sheets or []),
                      "probe_failed": bool(probe_failed),
                 },
                 **_scan_ctx)
    coverage_note = (
        "COVERAGE LIMITS — indexed sheets="
        f"{len(sheet_names)}; scanned entries={len(file_entries)}; "
        f"catalog_truncated={catalog_truncated}; row display cap=8. "
        "'not found' means NOT FOUND IN THE INDEXED CONTENT SEARCHED under "
        "case-insensitive substring and normalized alias probes. It does "
        "NOT prove absence from the live workbook; unindexed sheets, later "
        "versions, or formatting variants may still contain the item."
    )
    if _read_status in ("failed", "partial"):
        # The model reads this block. Without the failure stated here, a
        # damaged source reaches it as a clean empty result and the reply
        # model has no way to tell that apart from a real negative.
        coverage_note += (
            f" READ STATUS: {_read_status.upper()} — "
            f"{coverage_limits.get('unreadable_sheet_count') or 0} indexed "
            "sheet(s) could not be read (error category: "
            f"{coverage_limits.get('error_category') or 'unknown'}). For "
            "those items report a RETRIEVAL FAILURE, never 'not found' and "
            "never an absence claim."
        )
    if not recs and not workbook_read:
        miss_lines = [
            "LIVE TOOL RESULTS (datasets.named-file) — '"
            f"{names[key]}' resolved uniquely; {provenance_line}",
            coverage_note,
            f"None of the requested identifiers ({item_tokens}) matched "
            "the indexed content. Report them as NOT FOUND IN THE INDEXED "
            "CONTENT SEARCHED, with the coverage limits above; do not "
            "claim absence from the workbook and do not substitute other "
            "files' rows.",
        ]
        _set_rendered_answer(plan, "\n".join(miss_lines))
        return _with_grounding("\n".join(miss_lines))

    def _row_summary(record: Dict[str, Any]) -> str:
        out: List[str] = []
        columns = list(record.get("columns") or [])
        letters = record.get("column_letters") or {}
        for row in (record.get("rows") or [])[:2]:
            row_number = (
                row.get(SHEET_ROW_COL) or row.get("__row__") or "?"
            )
            values = [
                f"{column}={row.get(column)}"
                for column in columns[:6]
                if row.get(column) is not None
            ]
            refs = []
            family_hit = False
            for column in columns:
                value = row.get(column)
                if value is None:
                    continue
                if re.search(
                    r"price|cost|amount|rate|value|list|total|dealer",
                    str(column), re.IGNORECASE,
                ):
                    family_hit = True
                    letter = letters.get(column)
                    if letter:
                        refs.append(f"{letter}{row_number}={value}")
            if not family_hit:
                # DOMAIN-GENERAL: no pricing-family column on this row —
                # surface the row's own leading cells rather than nothing
                # (a preference ranks, it never erases).
                for column in columns:
                    if column in ("__sheet_row", "__row__") or len(refs) >= 3:
                        continue
                    value = row.get(column)
                    if value is None:
                        continue
                    letter = letters.get(column)
                    refs.append(
                        f"{letter}{row_number}={value}" if letter
                        else f"{column}={value}")
            sheet = record.get("entity_name") or "?"
            out.append(
                f"{sheet} R{row_number}"
                + (f" [{', '.join(refs)}]" if refs else "")
                + ": "
                + ", ".join(str(value)[:40] for value in values)[:170]
            )
        return " ; ".join(out) or "matched sheet carries no row detail"

    def _artifact_summary(outcome: Dict[str, Any]) -> str:
        evidence = outcome.get("evidence") or []
        if not evidence:
            if str(outcome.get("status") or "") == "unavailable":
                # NOT "no matching cell": the source would not open, so no
                # cell was ever compared. Saying otherwise in the model's own
                # evidence block is the same absence laundering one layer up.
                return (f"the source could not be read "
                        f"(error category: {outcome.get('error_category') or 'unknown'})"
                        " — no result, and NOT an absence claim")
            return "no matching cell in the indexed rows"
        # Alias provenance rides the evidence cell so the user sees WHY a
        # differently-spelled row answered their item (2026-09-25: 'TK
        # Multi Wheel Gang Slitter' matched 'TK Gang Slitter').
        alias_prefix = ""
        if outcome.get("matched_alias"):
            alias_prefix = (
                f"[matched via alias '{outcome['matched_alias']}'] ")
        pieces: List[str] = []
        for item in evidence[:3]:
            sheet = item.get("sheet") or "?"
            cell = item.get("cell") or "?"
            row_number = item.get("row")
            values = item.get("values") or item.get("prices") or []
            price_refs = []
            for value in values[:4]:
                if not value.get("cell"):
                    continue
                basis = (
                    value.get("field")
                    or value.get("price_basis")
                    or value.get("column")
                    or "value"
                )
                unit = value.get("unit")
                unit_label = f"; unit={unit}" if unit else ""
                currency = value.get("currency") or "unspecified"
                price_refs.append(
                    f"{value.get('cell')}={value.get('value')} "
                    f"[basis={basis}{unit_label}; currency={currency}]"
                )
            suffix = f" (values: {', '.join(price_refs)})" if price_refs else ""
            row_suffix = f" R{row_number}" if row_number is not None else ""
            pieces.append(f"{sheet}!{cell}{row_suffix}{suffix}")
        return alias_prefix + " ; ".join(pieces)

    table = [
        "PER-ITEM OUTCOMES (deterministic, rendered from the scan — "
        "reproduce VERBATIM; do not recount or re-derive):",
        "",
        "| item | outcome | evidence |",
        "|---|---|---|",
    ]
    for token in item_tokens:
        outcome = artifact_outcomes.get(token)
        if outcome is not None:
            status = str(outcome.get("status") or "incomplete").upper()
            if "identity constrained" in str(outcome.get("note") or ""):
                status += " (identity constrained from the request)"
            if "entity type matched" in str(outcome.get("note") or ""):
                status += " (entity type matched)"
            if status == "ABSENT" and not coverage_complete:
                status = "INCOMPLETE — NOT FOUND IN INDEXED CONTENT"
            if status == "UNAVAILABLE":
                status = ("UNAVAILABLE — THE SOURCE COULD NOT BE READ; this "
                          "is NOT an absence claim")
            evidence = _artifact_summary(outcome)
        else:
            record = per_item.get(token)
            if record:
                status = "FOUND"
                evidence = _row_summary(record)
            elif coverage_complete:
                status = "NOT FOUND IN INDEXED CONTENT"
                evidence = (
                    f"all {len(sheet_names)} indexed sheets probed "
                    "(substring + alias)"
                )
            else:
                status = "INCOMPLETE — NOT FOUND IN INDEXED CONTENT"
                evidence = "coverage incomplete; see COVERAGE LIMITS"
        table.append(f"| {token} | {status} | {evidence} |")

    lines = [
        "LIVE TOOL RESULTS (datasets.named-file, file='"
        f"{names[key]}') — the query NAMED this file, so the evidence is "
        "SCOPED to its materialized copy:",
        provenance_line,
        coverage_note,
        "",
    ]
    lines.extend(table)
    if render_artifact:
        lines.extend(["", render_artifact])
    else:
        for record in recs:
            lines.extend(["", render_dataset_answer(record)])
    rendered = "\n".join(lines)[:32000]
    _set_rendered_answer(plan, rendered)
    return _with_grounding(rendered)


async def _datasets_search_block(
    user_id: Optional[str], query: str, context: Optional[Dict[str, Any]],
    plan: Optional["ToolPlan"] = None,
) -> Optional[str]:
    """Cross-file content probe over the dataset catalog, formatted as a LIVE
    TOOL RESULTS block. The `datasets` service leg of execute_tool_plan: lets
    the agent locate a value WITHOUT the user naming a file. Identifying
    (digit-bearing) tokens are probed across every ingested spreadsheet;
    a probe miss is returned as real negative evidence so the reply model
    says "not in any ingested sheet" and pivots to live sources instead of
    confabulating. Queries without an identifying token delegate to memory."""
    try:
        from core.sheet_dataset_service import (
            candidate_probe_tokens,
            render_dataset_answer,
            search_all_datasets_sync,
            sheet_datasets_enabled,
        )
    except ImportError:
        return None
    if not sheet_datasets_enabled():
        return None

    # Candidate identifiers come from the query AND the surrounding turns —
    # a 'try again' or pronoun-heavy turn may not carry the code itself.
    history_texts = [
        str(h.get("message") or "")[:500]
        for h in ((context or {}).get("history") or [])
        if isinstance(h, dict) and h.get("message")
    ][-6:]
    # REQUEST-BOUND SUBJECTS ride the context (2026-10-08 owner final
    # repair): explicit resolved subjects lead the probe; history does
    # not supplement them (canvas-derived scope must not replace the
    # request's own subjects). Computed BEFORE the memory delegation —
    # a request that RESOLVED subjects has its identifying scope by
    # definition (live case-4: 'No. 381' failed the ≥4-char heuristic
    # net and the sweep silently became a memory search that stamped no
    # receipt).
    _rs_subjects: List[str] = []
    _rs = (context or {}).get("request_scope")
    if isinstance(_rs, dict) and _rs.get("scope_change") in (
            "replace", "subset", "extend"):
        _rs_subjects = [
            str(v).strip() for v in (_rs.get("subjects") or [])
            if str(v).strip()]
    if not _rs_subjects:
        # SUBJECT-BOUND LOOKUP IN PLAIN RESEARCH (2026-10-08 value-trial
        # follow-up): a plain research turn carries no request_scope, so
        # the sweep's candidates came from free-text token mining over
        # the WHOLE query — and the demonstrated miss: 'What's the price
        # basis and current lead time for the Tennsmith SLE24-16 single
        # wheel slitter?' probed generic tokens, missed the Tennsmith
        # row a direct subject probe finds in 1.5s, and answered
        # 'not found in this turn's search'. The SAME extractor the ask
        # lane uses (extract_items_from_text) supplies the subject-bound
        # candidates here; generic mining still adds tokens beneath
        # them. History NEVER contributes subject candidates.
        try:
            from core.target_set_resolution import (
                extract_items_from_text as _eift,
            )

            _plain_subjects = [
                i.strip() for i in _eift(
                    _current_message_text(context) or query) if i.strip()]
            # CODE-BEARING SUBJECTS FIRST (live A2 trap): the extractor
            # yields both 'SLE24-16' and its superset 'Tennsmith
            # SLE24-16'; the brand token 'tennsmith' then matched NEWER
            # junk files (zz-formula-e2e-check) and the recency-ordered
            # probe stopped before the 2019 workbook. Digit-bearing
            # subjects probe; brand-only supersets do not add tokens.
            _code_subjects = [
                i for i in _plain_subjects
                if any(ch.isdigit() for ch in i)]
            _probe_pool = _code_subjects or _plain_subjects
            # CONTAINMENT DEDUP: 'Tennsmith SLE24-16' strictly contains
            # 'SLE24-16' — the superset only adds brand tokens that match
            # newer junk files. Keep the MINIMAL subjects.
            _rs_subjects = [
                i for i in _probe_pool
                if not any(
                    i != j and i.lower().find(j.lower()) >= 0
                    for j in _probe_pool)][:6]
        except Exception:  # noqa: BLE001 — floor follows
            pass
    if not _rs_subjects and not candidate_probe_tokens(
            [query] + history_texts):
        # No identifying code — sheet-level SQL adds nothing over memory.
        return await _memory_search_block(user_id, query, context)
    result = await asyncio.to_thread(
        search_all_datasets_sync, query, user_id,
        (context or {}).get("workspace_id"), 2, 200, history_texts,
        [_current_message_text(context) or query],
        request_subjects=_rs_subjects or None,
    )
    files_searched = result.get("files_searched", 0) if result else 0
    hits = (result or {}).get("hits") or []
    blocked_sources = (result or {}).get("blocked_sources") or {}
    if blocked_sources and not hits:
        if plan is not None:
            meta = getattr(plan, "_result_meta", None)
            if not isinstance(meta, dict):
                meta = {}
                plan._result_meta = meta
            meta["datasets_search"] = {
                "files_searched": int(files_searched or 0),
                "hits": 0,
                "blocked_sources": blocked_sources,
                "query": str(query)[:200],
            }
        state_text = ", ".join(
            f"{src}={state}" for src, state in sorted(blocked_sources.items())
        )
        return _with_grounding(
            "LIVE TOOL RESULTS (datasets.search) — the connected source "
            f"grant is not active ({state_text}). No catalogued rows were "
            "served from the cached copy. Reconnect the source and retry; "
            "do not report the cached value as current."
        )
    # STRUCTURED RECEIPT (round 36 reviewer correction 4): this branch
    # previously returned ONLY prose — the ledger read 2,641 chars of text
    # with no execution receipt and could not distinguish a real empty
    # search from junk name-matches. The receipt records what the sweep
    # actually did: scope (files searched), hits, matched files, tokens.
    if plan is not None:
        try:
            _meta = getattr(plan, "_result_meta", None)
            if not isinstance(_meta, dict):
                _meta = {}
                plan._result_meta = _meta
            _meta["datasets_search"] = {
                "files_searched": int(files_searched or 0),
                "hits": len(hits),
                # HIT DIGEST (owner correction 2026-10-09): the receipt
                # carried only a COUNT — retrieval success could not
                # persist as findings because the hit objects never rode
                # the receipt. Bounded, association-complete rows only.
                "_hits": [
                    {"file_name": (h or {}).get("file_name"),
                     "entity_name": (h or {}).get("entity_name")
                       or (h or {}).get("sheet"),
                     "content_hash": (h or {}).get("content_hash"),
                     "ingested_at": (h or {}).get("ingested_at"),
                     "rows": (h or {}).get("rows") or []}
                    for h in (hits or [])[:3]
                ],
                "tokens_tried": [
                    str(t)[:60]
                    for t in ((result or {}).get("tokens_tried") or [])][:8],
                # SOURCE IDENTITIES (2026-10-08 owner correction 3): the
                # receipt names file+sheet per hit — a searched TERM is
                # dispatch, not a read of the intended workbook; the
                # identities make the intended-source question
                # answerable from the receipt alone.
                "hit_sources": sorted({
                    f"{str((h or {}).get('file') or '')[:80]}"
                    # single line: a newline inside a single-quoted
                    # f-string's braces parses only on 3.12+ (PEP 701);
                    # the test venv is 3.11.
                    f"!{str((h or {}).get('sheet') or (h or {}).get('entity_name') or '')[:40]}"
                    for h in hits if h})[:12],
                "matched_files": sorted({
                    str((h or {}).get("file") or (h or {}).get("source")
                        or "")[:120] for h in hits if h})[:12],
                "query": str(query)[:200],
                # per-subject probe bound omissions, stated in-receipt
                **({"subject_scope_omitted": sorted(
                        (result or {}).get("subject_scope_omitted")
                        or [])[:12]}
                   if (result or {}).get("subject_scope_omitted") else {}),
                **({"subject_scope_unprobed": sorted(
                        (result or {}).get("subject_scope_unprobed")
                        or [])[:12]}
                   if (result or {}).get("subject_scope_unprobed") else {}),
            }
        except Exception:  # noqa: BLE001 — receipt is additive
            pass
    if hits:
        lines = [
            f"LIVE TOOL RESULTS (datasets.search, query='{query}') — every "
            f"ingested spreadsheet searched for '{result['token']}' "
            f"({files_searched} files). Exact rows, with file and sheet:"
        ]
        for hit in hits:
            lines.append(render_dataset_answer(hit))
        return _with_grounding(
            "\n".join(lines)
            + "\nThese rows come from the query-verified dataset copy; R# = "
            "spreadsheet row numbers. Cite only these values for exact figures."
        )
    tried = ", ".join(f"'{t}'" for t in ((result or {}).get("tokens_tried") or []))
    return _with_grounding(
        f"LIVE TOOL RESULTS (datasets.search, query='{query}'): every ingested "
        f"spreadsheet was searched ({files_searched} files) and the value(s) "
        f"{tried} appear in NONE of them. "
        "Say that plainly — do not estimate or fill the gap — and consider "
        "live sources (inventory/accounting apps) or asking the user where "
        "else it might live."
    )


# ─── Documents (knowledge VFS) lane ────────────────────────────────────────
#
# Search lanes hand the model bounded EXCERPTS; the grounding rule cites
# 'full: knowledge/conversations/<id>' and says to open it with
# documents.cat / search everything with documents.grep. Until this lane
# existed the chat planner had NO 'documents' service — no catalog entry,
# no dispatch — so the follow-up turn the grounding rule promises could
# never actually run (live 2026-09-13: long threads were excerpts the
# agent could not open). The actions live in core.action_registry
# (documents.ls/cat/grep/tree/head/tail/scan) behind
# ATOM_KNOWLEDGE_VFS_ENABLED; this lane only routes plans to them.

_DOCUMENTS_VFS_INTENT_ACTIONS: Dict[str, str] = {
    "search": "grep", "grep": "grep", "find": "grep",
    "cat": "cat", "read": "read", "open": "cat", "view": "cat",
    "ls": "ls", "list": "ls",
    "head": "head", "tail": "tail",
    "tree": "tree", "scan": "scan",
}
# SEARCH-SHAPED intents, as opposed to an explicit VFS operation. The
# supported leading "Using my uploaded documentation only," qualification is
# a source scope the user stated, so these requests consult the ingested-
# documents lane FIRST; explicit grep/cat/read keep their VFS semantics.
_DOCUMENTS_SEARCH_SHAPED_INTENTS = frozenset({"search", "find"})
# documents.read windows stay prompt-safe at the LANE level too: the action
# layer clamps max_lines to 2000, but a planner-echoed hint should never ask
# for (and inject) more than this many lines in one turn.
_DOCUMENTS_VFS_READ_MAX_LINES = 400
# One cat call may inject at most this many chars of the COMPLETE message —
# threads run to 79k chars live; the middle stays reachable via grep
# (line + snippet) rather than dumped into the prompt.
_DOCUMENTS_VFS_CAT_CAP = 14_000
# Same bounded transport as the memory assembler's knowledge leg. The planner
# query is the user's ask, not an unbounded conversation tranche.
_DOCUMENTS_SEARCH_QUERY_CHAR_CAP = 500
# Lazy injection point for the persisted-principal document-scope resolver.
# Production imports core.memory_context_assembler's helper; leaving it
# module-scoped keeps the planner importable without that dependency and lets
# tests exercise the same seam.
_document_scope_for_user = None
_VFS_LEAF_RE = re.compile(
    r"(knowledge/(?:conversations|documents)/[A-Za-z0-9_.+=:-]+"
    r"(?:/(?:content\.lines|meta\.json))?)"
)


async def _planner_document_scope(
    user_id: Optional[str], context: Optional[Dict[str, Any]]
) -> Tuple[Optional[Dict[str, Any]], str]:
    """The persisted-principal document scope for the planner fallback.

    ``user_id`` is the server-resolved principal from the primary execution
    call, never a planner/model field. The scope is resolved through the SAME
    helper the memory assembler's knowledge leg uses, and its fail-closed
    decision is consumed as-is: a missing principal, refused/unproven scope,
    or resolution failure yields ``(None, reason)``. A requested workspace is
    passed only so the resolver can log the mismatch; it is never proof and
    never a fallback.
    """
    if not user_id:
        return None, "no authenticated principal"
    requested_workspace_id = (context or {}).get("workspace_id")
    try:
        resolver = _document_scope_for_user
        if resolver is None:
            from core.memory_context_assembler import (
                _document_scope_for_user as resolver,
            )

        scope = await asyncio.to_thread(
            resolver, user_id, requested_workspace_id)
        if hasattr(scope, "__await__"):
            # Tolerate an async resolver variant (mocks/tests); the production
            # document resolver is synchronous and runs in the thread above.
            scope = await scope
    except Exception as e:  # noqa: BLE001 — no proof means no document read
        logger.debug("documents planner: scope resolution failed: %s", e)
        return None, (
            f"document scope resolution failed ({type(e).__name__})")
    if not isinstance(scope, dict):
        return None, "document scope resolution returned no proof"
    workspace_id = str(scope.get("workspace_id") or "") or None
    if scope.get("fail_closed") or not workspace_id:
        return None, (
            "the authenticated account has no proven document workspace")
    return {
        "workspace_id": workspace_id,
        "legacy_authority": (
            dict(scope.get("legacy_authority"))
            if isinstance(scope.get("legacy_authority"), dict) else None),
    }, ""


def _normalize_vfs_path(raw: str) -> str:
    """Clean VFS path out of a planner query: strips the evidence-line
    'full: ' prefix, quotes/backticks and punctuation, and completes a bare
    message/document id path with its content.lines leaf."""
    m = _VFS_LEAF_RE.search(str(raw or ""))
    if not m:
        return ""
    path = m.group(1)
    if path.count("/") == 2:  # knowledge/<tree>/<id> — add the leaf
        path += "/content.lines"
    return path


def _split_vfs_grep_query(query: str) -> Tuple[str, str]:
    """(pattern, path_prefix) from a grep-shaped query. An optional
    '… in knowledge/conversations' suffix scopes the scan; without one the
    whole knowledge tree is searched (conversations + documents)."""
    text = str(query or "").strip().strip("\"'`")
    m = re.search(
        r"\s+(?:in|under|within)\s+((?:knowledge|documents|conversations)"
        r"(?:/[A-Za-z0-9_.+=:-]+)*)\s*$",
        text, re.IGNORECASE,
    )
    if m:
        prefix = m.group(1).lower()
        if not prefix.startswith("knowledge/"):
            prefix = f"knowledge/{prefix}"
        return text[: m.start()].strip().strip("\"'`"), prefix
    for lead in ("grep ", "search for ", "search ", "find "):
        if text.lower().startswith(lead):
            text = text[len(lead):].strip()
            break
    return text, "knowledge"


def _stamp_documents_receipt(
    plan: Any, *, action: str, query: str, executed: bool,
    match_count: int = 0, paths: Optional[List[str]] = None,
    degraded: bool = False, truncated: bool = False,
    error: str = "", workspace_id: Any = None,
    document_sources: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Stamp the turn's durable documents-execution receipt on the plan
    (pristine-J2 finding: a documents search that ran left NO receipt,
    so nothing downstream could tell it ran — and the reply narrated
    searches that never happened). Presence of this key under
    ``_result_meta`` is itself the execution record; ``executed=False``
    records an honest not-executed with its reason."""
    try:
        meta = getattr(plan, "_result_meta", None)
        if not isinstance(meta, dict):
            meta = {}
            plan._result_meta = meta
        meta["documents_read"] = {
            "action": action,
            "query": str(query or "")[:200],
            "executed": bool(executed),
            "match_count": int(match_count or 0),
            "paths": [str(p) for p in (paths or [])][:10],
            "degraded": bool(degraded),
            "truncated": bool(truncated),
            "error": str(error or "")[:200],
            "workspace_id": workspace_id,
            **({"document_sources": document_sources} if document_sources else {}),
        }
    except Exception:  # noqa: BLE001 — a receipt must never fail the lane
        pass


async def _documents_ingested_hybrid_lookup(
    plan: Any,
    query: str,
    user_id: Optional[str],
    context: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """The ONE authenticated hybrid lookup over ingested documents.

    Shared by the VFS grep zero-match fallback and by the explicitly
    source-restricted search path (the supported leading "Using my uploaded
    documentation only," qualification), so both reuse the same scope proof,
    source filter, bounded retry, coverage classification and durable
    receipt.

    Returns ``{"block", "error", "query"}``: ``block`` is the rendered
    evidence on positive hits, ``error`` is the unavailable/coverage reason,
    and an empty error with no block is a completed zero. Callers own what a
    zero means for their lane.
    """
    _hybrid_error = ""
    _hybrid_query = str(query or "")[:_DOCUMENTS_SEARCH_QUERY_CHAR_CAP]
    _hybrid_scope, _hybrid_unavailable = (
        await _planner_document_scope(user_id, context))
    _hybrid_ws = (_hybrid_scope or {}).get("workspace_id")
    if _hybrid_scope is None:
        _hybrid_error = _hybrid_unavailable
        _stamp_documents_receipt(
            plan, action="search", query=_hybrid_query,
            executed=False, error=_hybrid_error,
            workspace_id=None)
        return {
            "block": None,
            "error": _hybrid_error,
            "query": _hybrid_query,
        }
    try:
        from core.hybrid_search.documents_hybrid import (
            DocumentsHybridSearch,
        )
        from core.memory_context_assembler import (
            _standalone_question_for_retry,
            _successful_complete_zero_result,
            _supported_source_restriction,
        )

        _source_filter, _ = _supported_source_restriction(query)
        # EXACT construction from the assembler's knowledge
        # leg: the resolver's PROVEN workspace and legacy
        # authority, never the raw turn context. Dispatching
        # through documents.search would lose the authority
        # the resolver just proved (its context carries no
        # User row), so a legacy upload stayed invisible.
        _hybrid_kwargs: Dict[str, Any] = {}
        if _hybrid_ws:
            _hybrid_kwargs["workspace_id"] = _hybrid_ws
        _hybrid_legacy = (_hybrid_scope or {}).get(
            "legacy_authority")
        if _hybrid_legacy:
            _hybrid_kwargs["legacy_authority"] = dict(
                _hybrid_legacy)
        _hybrid_flags: Dict[str, Any] = {}
        if _source_filter:
            # Supported leading "uploaded documents only"
            # qualification — the hybrid service also skips
            # the conversations leg whenever source is set.
            _hybrid_flags["source"] = _source_filter
        # ONE retriever instance for both attempts: the probe
        # must not change permissions, workspace/legacy
        # scope, limit, or the caller's owner boundary.
        _hybrid_searcher = DocumentsHybridSearch(
            **_hybrid_kwargs)
        _hybrid_res = await _hybrid_searcher.search(
            query=_hybrid_query, limit=6,
            owner_user_id=user_id, **_hybrid_flags)
        # Bounded probe parity with _knowledge_leg: only a
        # COMPLETED zero may retry, and only with an exact
        # standalone question already in the user's words.
        if _successful_complete_zero_result(_hybrid_res):
            _retry_query = _standalone_question_for_retry(
                str(query or ""))
            if _retry_query:
                try:
                    _retry_res = await _hybrid_searcher.search(
                        query=_retry_query, limit=6,
                        owner_user_id=user_id, **_hybrid_flags)
                except Exception:  # noqa: BLE001 — additive
                    _retry_res = None
                if (_retry_res or {}).get("results"):
                    _hybrid_res = _retry_res
        _hybrid_hits = list(
            (_hybrid_res or {}).get("results") or [])[:10]
        _hybrid_status = str(
            (_hybrid_res or {}).get("status") or "").strip(
        ).lower()
        # INSPECT THE ACTUAL LEGS, not just the label: a leg
        # that failed is incomplete coverage even if an
        # envelope mislabels the overall status.
        _hybrid_legs = (_hybrid_res or {}).get("legs") or {}
        _hybrid_failed_legs = sorted(
            str(name) for name, leg in _hybrid_legs.items()
            if isinstance(leg, dict)
            and str(leg.get("status") or "").lower()
            == "failed")
        # A query too short to run any leg is not a completed
        # search: the service reports the legs as skipped, so
        # its zero proves nothing about the corpus.
        _hybrid_no_search = (
            bool(_hybrid_legs)
            and all(
                isinstance(leg, dict)
                and str(leg.get("status") or "").lower()
                == "skipped"
                and str(leg.get("skip_reason") or "")
                == "query_too_short"
                for leg in _hybrid_legs.values()))
        _hybrid_incomplete = (
            _hybrid_status != "success"
            or bool(_hybrid_failed_legs)
            or _hybrid_no_search)
        # Coverage detail shared by both branches: a positive
        # result set is still PARTIAL when a leg failed, so the
        # receipt and the evidence text must both carry the
        # loss instead of implying a complete search.
        _hybrid_coverage_note = ""
        if _hybrid_incomplete:
            _coverage = (_hybrid_res or {}).get(
                "coverage") or {}
            _unavailable_legs = sorted(
                {str(n) for n in (
                    _coverage.get("unavailable") or [])}
                | set(_hybrid_failed_legs))
            _status_label = _hybrid_status or "unknown"
            if (_hybrid_no_search
                    or (_hybrid_status == "success"
                        and _hybrid_failed_legs)):
                _status_label = "incomplete"
            _hybrid_coverage_note = (
                "document search coverage "
                f"{_status_label}")
            if _unavailable_legs:
                _hybrid_coverage_note += (
                    " (unavailable: "
                    + ", ".join(_unavailable_legs) + ")")
            _hybrid_coverage_note = _hybrid_coverage_note[:140]
        if _hybrid_hits:
            # Usable evidence survives incomplete coverage, but
            # the receipt marks the loss and the block says so,
            # so the answer cannot imply a complete search.
            _lines = []
            document_sources = {}
            for _h in _hybrid_hits:
                _title = str(_h.get("title")
                             or _h.get("id") or "")
                _body = str(_h.get("content")
                            or _h.get("preview") or "").strip()
                _src = str(_h.get("source") or "documents")
                _lines.append(
                    f"- [{_src}] {_title}: {_body[:1200]}")
                doc_id = _h.get("id")
                if (_body and _h.get("source") == "ingested"
                        and _h.get("bridged") is True
                        and isinstance(doc_id, str)
                        and 0 < len(doc_id) <= 200
                        and doc_id == doc_id.strip()
                        and doc_id not in {".", ".."}
                        and len(document_sources) < 10):
                    document_sources.setdefault(doc_id, {
                        "kind": "document_source",
                        "resource_id": doc_id,
                        "file_name": _title[:255],
                        "source": "ingested",
                    })
            _stamp_documents_receipt(
                plan, action="search", query=_hybrid_query,
                executed=True, match_count=len(_hybrid_hits),
                paths=[str(h.get("id") or "")
                       for h in _hybrid_hits],
                degraded=_hybrid_incomplete,
                error="",
                workspace_id=_hybrid_ws,
                document_sources=list(document_sources.values()))
            _partial_note = ""
            if _hybrid_incomplete:
                _partial_note = (
                    "\n\nPARTIAL COVERAGE — "
                    f"{_hybrid_coverage_note}; these results "
                    "are usable, but the search did NOT cover "
                    "every leg, so do not present them as a "
                    "complete search of the workspace.")
            return {
                "block": _with_grounding(
                    "LIVE TOOL RESULTS (documents.search, query="
                    f"'{_hybrid_query}') — hybrid search over the "
                    "workspace's ingested documents "
                    f"({len(_hybrid_hits)} result(s)); these are "
                    "the uploaded/ingested documents, distinct "
                    "from the VFS conversation tree:\n"
                    + "\n".join(_lines)
                    + _partial_note),
                "error": "",
                "query": _hybrid_query,
            }
        if _hybrid_incomplete:
            # A partial/failed coverage is an UNAVAILABLE
            # lookup, never a definitive zero. The envelope
            # names which legs could not be read.
            _hybrid_error = _hybrid_coverage_note
            _stamp_documents_receipt(
                plan, action="search", query=_hybrid_query,
                executed=False, error=_hybrid_error,
                workspace_id=_hybrid_ws)
        else:
            # A completed zero-result search is still an
            # EXECUTED scoped search; the final narration may
            # quote its absence but not widen it.
            _stamp_documents_receipt(
                plan, action="search", query=_hybrid_query,
                executed=True, match_count=0,
                workspace_id=_hybrid_ws)
    except Exception as _hy_err:  # noqa: BLE001 — additive lane
        _hybrid_error = (
            f"{type(_hy_err).__name__}: {str(_hy_err)[:120]}")
        _stamp_documents_receipt(
            plan, action="search", query=_hybrid_query,
            executed=False, error=_hybrid_error,
            workspace_id=_hybrid_ws)
        logger.debug(
            f"documents hybrid-search fallback skipped: {_hy_err}")
    return {
        "block": None,
        "error": _hybrid_error,
        "query": _hybrid_query,
    }


def _scoped_document_query(plan: Any, message: Any) -> Optional[str]:
    """Return the authoritative scoped turn for a documents search/find.

    The planner may replace "Using my uploaded documentation only, ..."
    with an invented VFS path such as
    ``knowledge/conversations/<id>/content.lines``. That qualification is
    the USER's source scope, so search/find plans for the turn must be
    judged and dispatched against the original server-supplied text. The
    Chat gate and the defensive VFS executor share this helper.

    Explicit grep/cat/read intents, non-documents services, ordinary
    unqualified searches, and a bare qualification (no remainder) return
    ``None`` and keep their existing route.
    """
    service = str(getattr(plan, "service", "") or "").strip().lower()
    if service != "documents":
        return None
    intent = str(getattr(plan, "intent", "") or "grep").strip().lower()
    if intent not in _DOCUMENTS_SEARCH_SHAPED_INTENTS:
        return None
    text = str(message or "").strip()
    if not text:
        return None
    try:
        from core.memory_context_assembler import (
            _supported_source_restriction,
        )

        source_filter, _ = _supported_source_restriction(text)
    except Exception:  # noqa: BLE001 — additive lane
        return None
    return text if source_filter == "ingested" else None


async def _documents_vfs_block(
    plan: Any, user_id: Optional[str], context: Optional[Dict[str, Any]]
) -> Optional[str]:
    """Execute a documents.* VFS action and render it as a LIVE TOOL
    RESULTS block. Fault-tolerant: registry failure or a kill-switched VFS
    returns an honest note, never None-with-a-claim."""
    query = (plan.query or "").strip()
    intent = (plan.intent or "grep").lower()
    action = _DOCUMENTS_VFS_INTENT_ACTIONS.get(intent, "grep")
    # EXPLICIT SOURCE RESTRICTION FIRST (2026-11-18): the supported leading
    # "Using my uploaded documentation only," qualification is a source scope
    # the USER stated, so evaluate it on the ORIGINAL server-supplied turn —
    # before the plan query/path is normalized or rerouted. A live search-
    # shaped plan replaced the request with an invented VFS path, losing the
    # qualification even though the returned memory context held the correct
    # upload. Explicit grep/cat/read intents and ordinary unqualified
    # searches keep their VFS semantics.
    _turn_message = str((context or {}).get("message") or "").strip()
    _restriction_text = _turn_message or query
    _restricted_query = _scoped_document_query(plan, _restriction_text)
    _restricted_source = "ingested" if _restricted_query else None
    if _restricted_query:
        _restriction_text = _restricted_query
    # A search-shaped plan whose query IS a VFS path is an open request the
    # planner model phrased poorly (live 2026-09-13: "open that full
    # message" → intent=search with the cited path as the query). Reroute
    # to cat deterministically instead of grepping for the path string.
    # An explicit source restriction owns the route instead: a planner-
    # invented path must not outrank the source scope the user stated.
    if (not _restricted_source and action == "grep"
            and _normalize_vfs_path(query)):
        _path = _normalize_vfs_path(query)
        if len(_path) >= 0.6 * max(len(query), 1):
            action = "cat"
    try:
        from core.action_registry import action_registry
        from core.knowledge_vfs_config import knowledge_vfs_enabled

        if not knowledge_vfs_enabled():
            _stamp_documents_receipt(
                plan, action=action, query=query, executed=False,
                error="knowledge VFS disabled",
                workspace_id=(context or {}).get("workspace_id"))
            return _with_grounding(
                "LIVE TOOL RESULTS (documents."
                f"{action}, query='{query}'): the knowledge VFS is disabled "
                "(ATOM_KNOWLEDGE_VFS_ENABLED=false)."
            )
        args: Dict[str, Any] = {}
        if action == "grep":
            # The restriction was evaluated on the original turn above. When
            # present, drive the authenticated ingested-documents hybrid
            # lookup with that original text (same scoped retry); grepping
            # the VFS first would let a matching CONVERSATION win before the
            # source filter is applied.
            if _restricted_source:
                _lookup = await _documents_ingested_hybrid_lookup(
                    plan, _restriction_text, user_id, context)
                if _lookup.get("block"):
                    return _lookup["block"]
                _restricted_query = str(_lookup.get("query") or query)
                if _lookup.get("error"):
                    return _with_grounding(
                        "LIVE TOOL RESULTS (documents.search, query="
                        f"'{_restricted_query}'): the user restricted this "
                        "search to their uploaded documentation, and that "
                        "ingested-documents search was unavailable "
                        f"({_lookup.get('error')}). This turn has NOT "
                        "established whether an uploaded document contains "
                        "the answer — state only that the restricted search "
                        "could not run; do not cite VFS/conversation content "
                        "and do not claim a global absence.")
                # The restricted lookup COMPLETED with no hits. The VFS
                # conversation tree was deliberately not searched, so this
                # absence is scoped to the uploaded-documents corpus only.
                return _with_grounding(
                    "LIVE TOOL RESULTS (documents.search, query="
                    f"'{_restricted_query}'): the explicitly restricted "
                    "search of the workspace's ingested/uploaded documents "
                    "completed with no matching result. No VFS conversation "
                    "scan was run because the user asked for uploaded "
                    "documentation only; this absence is scoped to that "
                    "uploaded-document search, not the user's whole corpus.")
            pattern, prefix = _split_vfs_grep_query(query)
            if not pattern:
                _stamp_documents_receipt(
                    plan, action=action, query=query, executed=False,
                    error="no pattern in the query",
                    workspace_id=(context or {}).get("workspace_id"))
                return _with_grounding(
                    "LIVE TOOL RESULTS (documents.grep): no pattern in the "
                    "query — plan grep with the exact string to find."
                )
            args = {"pattern": pattern, "path_prefix": prefix}
        elif action in ("cat", "read", "head", "tail"):
            path = _normalize_vfs_path(query)
            if not path:
                _stamp_documents_receipt(
                    plan, action=action, query=query, executed=False,
                    error="not a VFS path",
                    workspace_id=(context or {}).get("workspace_id"))
                return _with_grounding(
                    f"LIVE TOOL RESULTS (documents.{action}, query='{query}'): "
                    "not a VFS path — expect "
                    "'knowledge/conversations/<id>/content.lines' (the 'full:' "
                    "path cited on mailbox evidence lines)."
                )
            args = {"path": path}
            if action in ("head", "tail"):
                args["lines"] = 60
            if action == "read":
                # Grep citations ship ready-to-run hints ("documents.read(
                # path='…', start_line=313, max_lines=20)") and the planner
                # query echoes them. The kwargs ARE the point of the bounded
                # read: dropped, a "read" collapses back to whole-file cat,
                # whose middle-elision cap can hide exactly the region the
                # citation pointed at (live 2026-09-15 review finding).
                for _key in ("start_line", "max_lines"):
                    _m = re.search(rf"{_key}\s*=\s*(\d+)", query, re.IGNORECASE)
                    if _m:
                        args[_key] = int(_m.group(1))
                args["start_line"] = max(int(args.get("start_line", 1)), 1)
                args["max_lines"] = max(
                    min(int(args.get("max_lines", 200)), _DOCUMENTS_VFS_READ_MAX_LINES), 1
                )
        else:  # ls / tree / scan
            args = {"path": _normalize_vfs_path(query) or "knowledge/conversations"}
            if action == "tree":
                args["depth"] = 2
        result = await action_registry.execute_action(
            f"documents.{action}",
            args,
            {
                "user_id": user_id,
                "workspace_id": (context or {}).get("workspace_id"),
            },
        )
        if not (result or {}).get("success"):
            reason = str((result or {}).get("message") or (result or {}).get("error") or "failed")
            _stamp_documents_receipt(
                plan, action=action, query=query, executed=False,
                error=reason, workspace_id=(context or {}).get("workspace_id"))
            return _with_grounding(
                f"LIVE TOOL RESULTS (documents.{action}, query='{query}'): "
                f"returned nothing usable ({reason[:140]})."
            )
        if action == "grep":
            matches = (result.get("matches") or [])[:40]
            all_matches = result.get("matches") or []
            _uniq_paths = list(dict.fromkeys(
                str(m.get("path") or "") for m in all_matches))
            _stamp_documents_receipt(
                plan, action=action, query=result.get("pattern") or query,
                executed=True, match_count=len(all_matches),
                paths=_uniq_paths, truncated=len(all_matches) > len(matches),
                workspace_id=(context or {}).get("workspace_id"))
            head = (
                f"LIVE TOOL RESULTS (documents.grep, pattern="
                f"'{result.get('pattern') or query}', under "
                f"'{args.get('path_prefix')}') — regex scan over the WHOLE "
                f"stored tree ({len(all_matches)} match line(s)"
                f"{' , showing first 40' if len(all_matches) > 40 else ''}); "
                "open a hit's region with its [read: documents.read(...)] "
                "hint (bounded window at the cited line), or the whole "
                "artifact with documents.cat(path + '/content.lines'):\n"
                + "\n".join(
                    f"- {m.get('path')}:L{m.get('line')}: {m.get('snippet')}"
                    for m in matches
                )
            )
            if not matches:
                # INGESTED-DOCUMENTS FALLBACK (Phase E, 2026-10-17): manual
                # uploads live in the workspace's ingested-documents store
                # (LanceDB + IngestedDocument rows), NOT in the knowledge VFS
                # tree this grep scans. A source-ask that greps to zero
                # matches must consult the product's own hybrid document
                # search (the J4-proven lane) before concluding nothing
                # exists — observed: uploaded doc durably present, grep 0
                # matches, answer "couldn't find any matching lines".
                #
                # AUTHORIZED SCOPE (2026-11-18): the persisted-principal proof
                # the memory assembler's knowledge leg already uses. The Chat
                # chain supplies the server-resolved user_id; resolve the
                # document scope through that same helper and use ONLY the
                # proven workspace for the scoped search. A raw action-context
                # workspace is never proof and is never a fail-closed fallback.
                # The lookup itself is shared with the explicit
                # uploaded-only search path above, so both use the identical
                # scope proof, source filter, retry and coverage receipt.
                _lookup = await _documents_ingested_hybrid_lookup(
                    plan, query, user_id, context)
                _hybrid_error = str(_lookup.get("error") or "")
                _hybrid_query = str(_lookup.get("query") or query)
                if _lookup.get("block"):
                    return _lookup["block"]
                # DOCUMENT RESOLUTION (owner J4 directive): the grep
                # pattern is the user's phrasing — a document that uses
                # different words can still contain the answer. List the
                # VFS, score each document's title/path against the
                # query terms, select the best match, and cat it so the
                # model answers from actual content. Listing order is
                # not relevance or identity evidence.
                try:
                    _ls_res = await action_registry.execute_action(
                        "documents.ls",
                        {"path": "knowledge/conversations"},
                        {"user_id": user_id,
                         "workspace_id": (context or {}).get(
                             "workspace_id")})
                    _entries = (_ls_res or {}).get("entries") or []
                    _STOPWORDS = {
                        "the", "and", "for", "was", "that", "this",
                        "with", "from", "have", "has", "had", "are",
                        "were", "been", "their", "which", "what",
                        "who", "when", "where", "how", "why",
                    }
                    _query_terms = {
                        w.lower() for w in re.findall(
                            r"[a-z]{3,}", query or "")
                        if len(w) >= 3 and w.lower() not in _STOPWORDS}
                    _scored: List[tuple] = []
                    for _entry in _entries:
                        _ep = str(_entry.get("path") or "")
                        _en = str(_entry.get("name") or "")
                        _haystack = (_ep + " " + _en).lower()
                        _score = sum(
                            1 for t in _query_terms if t in _haystack)
                        _scored.append((_score, _ep, _en))
                    _scored.sort(key=lambda x: x[0], reverse=True)
                    for _score, _doc_path, _doc_name in _scored:
                        if _score < 2:
                            continue
                        _cat_res = await action_registry.execute_action(
                            "documents.cat",
                            {"path": _doc_path + "/content.lines"},
                            {"user_id": user_id,
                             "workspace_id": (context or {}).get(
                                 "workspace_id")})
                        _content = str(
                            (_cat_res or {}).get("content") or "").strip()
                        if _content:
                            _stamp_documents_receipt(
                                plan, action="cat", query=query,
                                executed=True, match_count=1,
                                paths=[_doc_path],
                                workspace_id=(
                                    context or {}).get("workspace_id"))
                            return _with_grounding(
                                f"LIVE TOOL RESULTS "
                                f"(documents.cat, path='{_doc_path}', "
                                f"matched by '{_doc_name}') — the grep "
                                f"pattern found no direct content "
                                f"matches, but the document was resolved "
                                f"and read in full so the model can "
                                f"answer from its content:\n"
                                + _content[:4000])
                except Exception as _fb_err:  # noqa: BLE001
                    logger.debug(
                        f"documents zero-match resolution fallback "
                        f"skipped: {_fb_err}")
                if _hybrid_error:
                    return _with_grounding(
                        f"LIVE TOOL RESULTS (documents.grep, under "
                        f"'{args.get('path_prefix')}'): no VFS match lines. "
                        "The workspace's ingested-document search was "
                        f"unavailable ({_hybrid_error}), so this turn has NOT "
                        "established that no document exists — state only "
                        "that the VFS scan returned no hit and the document "
                        "search could not run, never a global absence.")
                return _with_grounding(
                    head.rstrip(":") + " — none in the VFS. The workspace's "
                    "ingested-document search also completed with no matching "
                    f"result for '{_hybrid_query}'; this absence is scoped to "
                    "those two searches, not the user's whole corpus.")
            # TOP-HIT HYDRATION (same pattern as the outlook leg's full
            # bodies): the turn is one-shot — the reply model cannot chain a
            # cat after a grep, so a narrow result (≤3 distinct messages)
            # carries the top hit's FULL line-numbered text in this same
            # block. Without it the model correctly said "the rest of the
            # body isn't in front of me yet" while the thread sat one call
            # away (live 2026-09-13).
            hydrate = ""
            try:
                uniq = list(dict.fromkeys(
                    str(m.get("path") or "") for m in all_matches
                ))
                if 1 <= len(uniq) <= 3:
                    top = uniq[0]
                    if top.count("/") == 2:
                        top += "/content.lines"
                    cat_res = await action_registry.execute_action(
                        "documents.cat", {"path": top},
                        {
                            "user_id": user_id,
                            "workspace_id": (context or {}).get("workspace_id"),
                        },
                    )
                    content = str((cat_res or {}).get("content") or "")
                    if content.strip():
                        if len(content) > _DOCUMENTS_VFS_CAT_CAP:
                            head_c = int(_DOCUMENTS_VFS_CAT_CAP * 0.62)
                            content = (
                                content[:head_c]
                                + "\n[…middle elided — documents.grep this "
                                "path for the term, then documents.read the "
                                "hit's start_line to open the middle…]\n"
                                + content[-(_DOCUMENTS_VFS_CAT_CAP - head_c):]
                            )
                        hydrate = (
                            f"\n\nFULL TEXT of the top hit ({top}), "
                            "line-numbered — quote from it:\n" + content
                        )
            except Exception as hydrate_err:  # noqa: BLE001 — hydration is additive
                logger.debug(f"grep top-hit hydration skipped: {hydrate_err}")
            return _with_grounding(head + hydrate)
        # read / cat / ls / tree / scan / head / tail: one executed-with-
        # receipt stamp for the whole family (details per action below —
        # degraded reads and paged windows carry those flags on the
        # receipt so follow-up work can be chosen from the gap).
        _stamp_documents_receipt(
            plan, action=action, query=str(args.get("path") or query),
            executed=True,
            match_count=int(result.get("returned_lines")
                            or result.get("line_count") or 0) or 0,
            paths=[str(args.get("path"))] if args.get("path") else [],
            degraded=bool(result.get("degraded")),
            truncated=bool(result.get("next_start")),
            workspace_id=(context or {}).get("workspace_id"))
        if action == "read":
            content = str(result.get("content") or "")
            if result.get("degraded"):
                return _with_grounding(
                    f"LIVE TOOL RESULTS (documents.read, path="
                    f"'{args.get('path')}'): DEGRADED — the read failed "
                    "partway; this is NOT the end of the artifact. Do not "
                    "conclude a figure or row is absent from it; retry the "
                    "read."
                )
            if not int(result.get("returned_lines") or 0):
                return _with_grounding(
                    f"LIVE TOOL RESULTS (documents.read, path="
                    f"'{args.get('path')}'): empty window (start_line="
                    f"{args.get('start_line')} vs total_lines="
                    f"{result.get('total_lines')}) — page from a lower "
                    "start_line, or documents.grep the path for the term "
                    "and follow its citation hint."
                )
            nxt = result.get("next_start")
            paging = (
                f"lines {result.get('start_line')}–{result.get('end_line')} "
                f"of {result.get('total_lines')}"
            )
            paging += (
                f"; more remain — continue with documents.read(path="
                f"'{args.get('path')}', start_line={nxt}, max_lines="
                f"{args.get('max_lines')})"
                if nxt else
                "; complete — this window ends at the END of the artifact"
            )
            return _with_grounding(
                f"LIVE TOOL RESULTS (documents.read, path="
                f"'{args.get('path')}') — BOUNDED window, {paging}; quote "
                f"line numbers (L#) when citing:\n{content}"
            )
        if action == "cat":
            content = str(result.get("content") or "")
            if not content.strip():
                return _with_grounding(
                    f"LIVE TOOL RESULTS (documents.cat, path="
                    f"'{args.get('path')}'): no stored message at that path "
                    "(check the id — documents.grep the thread first and cat "
                    "the cited path)."
                )
            line_count = result.get("line_count")
            meta = result.get("meta") or {}
            stamp = (
                f" | received: {str(meta.get('timestamp'))[:19]}"
                if meta.get("timestamp") else ""
            )
            if len(content) > _DOCUMENTS_VFS_CAT_CAP:
                head_c = int(_DOCUMENTS_VFS_CAT_CAP * 0.62)
                content = (
                    content[:head_c]
                    + "\n[…middle elided — the COMPLETE message is "
                    f"{line_count or '?'} lines; documents.grep this path "
                    "for the term, then documents.read the hit's start_line "
                    "to open the middle…]\n"
                    + content[-(_DOCUMENTS_VFS_CAT_CAP - head_c):]
                )
            return _with_grounding(
                f"LIVE TOOL RESULTS (documents.cat, path='{args.get('path')}')"
                f"{stamp} — COMPLETE stored message, line-numbered "
                f"({line_count or len(content.splitlines())} lines); quote "
                f"line numbers (L#) when citing:\n{content}"
            )
        # ls / tree / scan / head / tail: render the returned payload.
        payload = result.get("tree") or result.get("lines") or result.get(
            "content") or result.get("entries")
        if isinstance(payload, list) and payload and isinstance(payload[0], dict):
            # ls entries: note nodes FIRST (a truncated listing must say
            # what it is not showing), then compact entry lines.
            notes = [e for e in payload if str(e.get("type")) == "note"]
            rest = [e for e in payload if str(e.get("type")) != "note"]
            shown = [
                "- "
                + (f"{e.get('name')} | from: {(e.get('meta') or {}).get('sender')}"
                   f" | {(e.get('meta') or {}).get('subject') or ''}"
                   f" | {e.get('size')} chars | {str(e.get('modified'))[:19]}"
                   if e.get("meta") else str(e.get("name")))
                for e in rest[:60]
            ]
            count_note = (
                f"\n({len(rest)} entries listed — entries are message ids; "
                "documents.grep finds the right one)"
                if len(rest) > 60 else ""
            )
            payload = "\n".join(
                [str(n.get("name")) for n in notes] + shown
            ) + count_note
        elif isinstance(payload, list):
            payload = "\n".join(str(x) for x in payload[:120])
        return _with_grounding(
            f"LIVE TOOL RESULTS (documents.{action}, path="
            f"'{args.get('path')}'):\n{str(payload)[:8000]}"
        )
    except Exception as e:  # noqa: BLE001 — honest note, never a hang
        logger.warning(f"documents VFS lane failed: {e}")
        return _with_grounding(
            f"LIVE TOOL RESULTS (documents.{action}, query='{query}'): "
            f"execution failed ({str(e)[:140]})."
        )


async def _comm_per_term_retry(
    svc: Any, service: str, action: str, query: str,
    user_id: Optional[str], tenant_id: str, context: Optional[Dict[str, Any]],
) -> Optional[str]:
    """Retry a communication live search ONE TERM AT A TIME when the
    full-query search succeeded but returned nothing. Providers split into
    two failure shapes — AND-semantics searches zero out when any common
    token misses (slack/gmail), OR-ranking floods with junk (Graph; the
    outlook leg handles that with its own per-term fan-out + weighted
    merge). This is the bounded universal equivalent: ≤2 extra calls,
    longest (=rarest) terms first, longest-term matches ranked first in the
    merged block. Only the empty-success case reaches here — a hard
    provider error is not something a retry can fix."""
    try:
        tokens = sorted(
            {t for t in (query or "").split() if len(t) >= 3},
            key=len, reverse=True,
        )[:2]
        if not tokens:
            return None
        try:
            from integrations.universal_integration_service import SEARCHABLE_SERVICES
        except Exception:
            SEARCHABLE_SERVICES = frozenset()
        merged: List[str] = []
        for term in tokens:
            try:
                if action == "search" and service in SEARCHABLE_SERVICES:
                    res = await svc.search(
                        service, term,
                        context={
                            "user_id": user_id, "workspace_id": "default",
                            "tenant_id": tenant_id,
                            "agent_id": (context or {}).get("agent_id"),
                        },
                    )
                else:
                    res = await svc.execute(
                        service, action, {"query": term, "limit": 8},
                        context={
                            "user_id": user_id, "workspace_id": "default",
                            "tenant_id": tenant_id,
                            "agent_id": (context or {}).get("agent_id"),
                        },
                    )
            except Exception as term_err:
                logger.debug(f"per-term retry failed ({service} '{term}'): {term_err}")
                continue
            data = res.get("data") if isinstance(res, dict) else None
            if isinstance(res, dict) and res.get("status") == "success" and data:
                merged.append(
                    f"[matched '{term}'] {str(data)[:700]}"
                )
        if not merged:
            return None
        return _with_grounding(
            f"LIVE TOOL RESULTS ({service}.{action}, query='{query}') — the "
            f"full-query search returned nothing (provider term semantics); "
            f"per-term retries matched:\n" + "\n".join(merged)
        )
    except Exception as retry_err:
        logger.debug(f"per-term retry skipped: {retry_err}")
        return None


_DOMAIN_TOKEN_RE = re.compile(
    r"(?<![\w@.])((?:[a-z0-9-]+\.)+(?:com|ca|org|net|io|co|ai|dev|info|biz|us"
    r"|uk|de|fr|au|in|shop|store|app))(?:/[^\s]*)?",
    re.IGNORECASE,
)


async def _site_search_evidence(
    query: str,
    tenant_id: Optional[str],
    mcp: Any,
    search_err: str = "",
) -> Optional[str]:
    """When public web search yields nothing (unavailable or empty) but the
    query names a domain, read THAT site's own /search?q= results page. The
    site knows its own URLs even when the search provider doesn't — live
    2026-09-08 (canvas c3617a7f…): asked to find a product page on
    brennan.ca with search unavailable, the editor invented a
    /products/<model-number> URL that 404'd into a customer quote. Falls
    back to None on anything unusable; the caller then reports the failure
    honestly and the grounding rules keep the model from guessing."""
    try:
        match = _DOMAIN_TOKEN_RE.search(query or "")
        if not match:
            return None
        domain = match.group(1).lower()
        terms = " ".join(_DOMAIN_TOKEN_RE.sub(" ", query or "").split())
        if not terms:
            return None
        from urllib.parse import quote

        search_url = f"https://{domain}/search?q={quote(terms)}"
        res = await mcp.web_fetch(search_url, tenant_id)
        content = str(res.get("content") or "").strip()
        if not content:
            return None
        note = f" (search provider: {search_err[:120]})" if search_err else ""
        return (
            f"LIVE TOOL RESULTS (web_search, query='{query}'): no results"
            f"{note}. Fetched the SITE'S OWN search results page instead: "
            f"{search_url}\n\nThe matching page URLs are listed under "
            "'Links on this page' below — use one of them VERBATIM, do not "
            f"construct a URL:\n{content[:5000]}"
        )
    except Exception as exc:  # noqa: BLE001 — fallback must never raise
        logger.debug(f"site-search fallback skipped: {exc}")
        return None


def _planner_ingest_enabled() -> bool:
    """Kill switch for the planner's mailbox ``ingest`` leg (env > UI > on)."""
    try:
        from core.runtime_settings import get_bool_setting

        return bool(get_bool_setting("ATOM_PLANNER_INGEST_ENABLED", True))
    except Exception:  # noqa: BLE001 — a settings lookup must never block
        return True


# (2026-09-13 review, P1-1) Internal budget for the automatic search-miss →
# ingest fallback. The fallback's cost is unbounded on its own (resolution
# climbs 4 rungs of Graph forms, each pull can run a vision-LLM describe
# pass per textless image, then the whole evidence collection re-runs) —
# while the lanes around it are hard-budgeted (chat: 45s around
# execute_tool_plan, canvas: 25s around the whole edit lookup). A slow pull
# therefore converted a fast empty search into a caller TIMEOUT that
# discarded the whole evidence block AFTER the memory write had landed.
# The internal budget is strictly smaller than both lane budgets so the
# fallback degrades to the pre-fallback miss path (with an honest note)
# instead of blowing the caller's budget. Env-overridable.
_INGEST_FALLBACK_BUDGET_SECONDS = float(
    os.getenv("ATOM_PLANNER_INGEST_BUDGET_SECONDS", "10") or 10
)


def _ingest_already_attempted(context: Optional[Dict[str, Any]]) -> bool:
    """One governed pull per turn, enforced by STATE, not just by the
    singleflight wrappers around the planner (2026-09-13 review, P3-13):
    a second search-miss in the SAME context (fallback re-runs, sibling
    legs) must not re-pull."""
    return bool((context or {}).get("_ingest_attempted"))


def _mark_ingest_attempted(context: Optional[Dict[str, Any]]) -> None:
    if isinstance(context, dict):
        context["_ingest_attempted"] = True


def _ingest_timeout_note(progress: Optional[Dict[str, Any]]) -> str:
    """Honest evidence-block note when the fallback's internal budget
    expired mid-pull. NEVER silent-write: if the checkpoint dict proves
    content landed, say so and that a re-search will find it; otherwise
    say the outcome is unknown and a re-search will confirm."""
    landed = list((progress or {}).get("landed") or [])
    if landed:
        return (
            "\n\nON-DEMAND PULL (partial): the pull exceeded its internal "
            "time budget mid-run, but the content below WAS pulled into "
            "memory — a re-search (or asking again) will find it:\n"
            + "\n".join(landed)
        )
    return (
        "\n(on-demand pull exceeded its internal time budget and was "
        "abandoned mid-run; if any part of it completed, that content is "
        "now in memory and a re-search will find it — do not claim the "
        "content does not exist)"
    )


def _recent_message_fields(e: Dict[str, Any]) -> tuple:
    """(id, subject, preview, from) for a newest-N message listing row —
    outlook's list_recent_emails and gmail's get_messages shapes folded
    into one, so the rung-4 local matcher below cannot fork per provider."""
    frm = (
        ((e.get("from_field") or {}).get("emailAddress") or {}).get("address")
        or str(e.get("sender") or "")
        or ""
    )
    return (
        str(e.get("id") or ""),
        str(e.get("subject") or ""),
        str(e.get("body_preview") or e.get("snippet") or ""),
        str(frm),
    )


def _match_recent_ids(
    entries, query: str, limit: int
) -> List[str]:
    """Search-free newest-window matching, shared by the outlook AND gmail
    ingest-resolution rung 4: search is the thing that failed, so list the
    newest mail and pick targets locally — ALL figure tokens (canonical
    form) or ≥2 alphabetic terms (the ≥2 guard tightened live 2026-09-12
    after a single common word matched unrelated mail)."""
    fig_canon = [
        _canonical_fig_text(p)
        for p in _distinctive_figure_phrases(query, limit=_FIGURE_PHRASE_LIMIT)
    ]
    fig_canon = [c for c in fig_canon if len(c) >= 4]
    terms = [
        t.lower() for t in re.findall(r"[A-Za-z][A-Za-z-]{3,}", query)
    ][:4]
    ids: List[str] = []
    for mid, subject, preview, frm in entries:
        if not mid:
            continue
        hay = _canonical_fig_text(" ".join([subject, preview, frm]))
        hay_raw = f"{subject} {preview} {frm}".lower()
        term_hits = sum(1 for t in terms if t in hay_raw)
        if (fig_canon and all(c in hay for c in fig_canon)) or (
            not fig_canon and term_hits >= 2
        ):
            if mid not in ids:
                ids.append(mid)
        if len(ids) >= limit:
            break
    return ids


async def _resolve_mailbox_message_ids(
    service: str,
    user_id: Optional[str],
    query: str,
    limit: int = 2,
    *,
    skip_provider_query: bool = False,
) -> List[str]:
    """Message ids for the ingest leg.

    A bare provider id is authoritative and used directly (Graph ids are not
    searchable text). Otherwise resolution climbs the same forms the search
    leg uses — figure phrases as exact phrases, sender-scoped when the query
    names an address, then the per-term fan-out — and, when EVERYTHING
    misses, falls back to a search-free newest-first scan of the mailbox
    matched locally on figure tokens/terms (live 2026-09-12: the ingest
    fallback resolved targets with the same shredded terms that had already
    missed, so "ingest if not found" could never fire for exactly the
    queries that need it). ``skip_provider_query`` is set by the automatic
    search-miss fallback: it has ALREADY run the provider's server-side
    search with this exact query, so re-running it (the old gmail behavior)
    was a dead-end duplicate — both providers go straight to their
    search-free rungs instead. [] only when nothing matches anywhere.
    """
    query = (query or "").strip()
    if not query:
        return []
    if service == "outlook" and _GRAPH_ID_RE.match(query):
        return [query]

    ids: List[str] = []

    def _remember(candidate: Any) -> None:
        if candidate and str(candidate) not in ids:
            ids.append(str(candidate))

    if service == "outlook":
        from integrations.outlook_service import (
            outlook_service,
            sanitize_graph_kql,
        )

        async def _try(coro) -> None:
            try:
                for e in await coro or []:
                    _remember(e.get("id"))
            except Exception as e:  # noqa: BLE001 — each form is best-effort
                logger.debug(f"ingest resolution form failed: {e}")

        # 1) Figure phrases (amounts, codes) as exact phrases.
        for phrase in _distinctive_figure_phrases(query):
            await _try(outlook_service.search_emails(
                user_id=user_id, query=phrase, max_results=5, quote=True))
            if len(ids) >= limit:
                return ids[:limit]
        # 2) Sender-scoped when the query names an address.
        addr_m = _ADDR_IN_QUERY_RE.search(query)
        if addr_m:
            _addr = addr_m.group(0)
            _rest = " ".join(
                t for t in query.replace(_addr, " ").split() if len(t) >= 2
            )[:200]
            await _try(outlook_service.search_emails(
                user_id=user_id, query=_rest, max_results=10, quote=False,
                sender=_addr))
            if len(ids) >= limit:
                return ids[:limit]
        # 3) Per-term fan-out (legacy form).
        for term in ([t for t in query.split() if len(t.strip('"$€£¥₹%,;:()')) >= 2][:3]
                     or [query]):
            kql = sanitize_graph_kql(term)
            if not kql:
                continue
            await _try(outlook_service.search_emails(
                user_id=user_id, query=kql, max_results=5, quote=False))
            if len(ids) >= limit:
                return ids[:limit]
        # 4) Search-free recent-window scan, matched locally: search is the
        # thing that failed, so list newest mail and pick targets by token
        # (shared matcher — gmail rung 4 below uses the same function).
        try:
            recent = await outlook_service.list_recent_emails(
                user_id=user_id, max_results=50)
        except Exception as e:  # noqa: BLE001
            logger.debug(f"recent-window ingest scan failed: {e}")
            recent = []
        for mid in _match_recent_ids(
            (_recent_message_fields(e) for e in recent), query, limit
        ):
            _remember(mid)
        return ids[:limit]

    # Gmail: the server search is AND-semantics but handles figures and
    # addresses natively — ONE query (rung 1, explicit-ingest path; the
    # search-miss fallback skips it — it just ran the same query and
    # missed). Rung 4 mirrors outlook's: newest-N listing + the SHARED
    # local matcher, so a gmail fallback no longer dead-ends at
    # "no candidate" after a duplicate provider search (2026-09-13).
    try:
        from integrations.gmail_service import GmailService

        def _gmail_fetch(q: str, n: int) -> List[Dict[str, Any]]:
            svc = GmailService()
            if not svc.service:
                try:
                    svc._authenticate()
                except Exception:  # noqa: BLE001 — reported as a miss
                    return []
            return svc.get_messages(query=q, max_results=n) or []

        if not skip_provider_query:
            for m in await asyncio.to_thread(_gmail_fetch, query, 5):
                _remember(m.get("id"))
                if len(ids) >= limit:
                    return ids[:limit]
        try:
            recent = await asyncio.to_thread(_gmail_fetch, "", 50)
        except Exception as e:  # noqa: BLE001
            logger.debug(f"gmail recent-window ingest scan failed: {e}")
            recent = []
        for mid in _match_recent_ids(
            (_recent_message_fields(e) for e in recent), query, limit
        ):
            _remember(mid)
            if len(ids) >= limit:
                break
    except Exception as e:  # noqa: BLE001 — the leg reports the miss honestly
        logger.warning(f"mailbox ingest message lookup failed ({service}): {e}")
        return []
    return ids[:limit]


async def _mailbox_ingest_core(
    service: str,
    user_id: Optional[str],
    query: str,
    context: Optional[Dict[str, Any]],
    *,
    progress: Optional[Dict[str, Any]] = None,
    skip_provider_query: bool = False,
) -> Dict[str, Any]:
    """Gate → resolve → ingest for a mailbox, WITHOUT evidence framing.

    Shared by the explicit ``intent=ingest`` plan and the automatic
    search-miss fallback (live 2026-09-11: the agent reported "no such
    email" and asked the user to forward it while the mailbox held it —
    the ingest leg existed but only fired when the planner LLM happened
    to plan that intent). Returns
    ``{"blocked": reason|None, "lines": [...], "ingested_count": n}``;
    ``blocked`` short-circuits (kill switch or autonomy gate) with NO
    write performed.

    ``progress`` (optional caller-owned dict) records every message that
    IS in memory (ingested or already there) the moment it is known — the
    automatic fallback runs under an internal time budget, and when that
    budget expires mid-pull the caller can still report HONESTLY what
    landed instead of silently dropping a write that already happened.
    ``skip_provider_query`` forwards to the resolver for the automatic
    fallback (it already ran the provider search that just missed).
    """
    if not _planner_ingest_enabled():
        return {"blocked": _INGEST_DISABLED_REASON,
                "lines": [], "ingested_count": 0}

    agent_id = (context or {}).get("agent_id")
    try:
        from core.database import get_db_session
        from tools.email_attachment_tool import _gate

        with get_db_session() as db:
            gated = _gate(db, user_id, agent_id)
        if gated:
            return {"blocked": (
                gated.get("reason")
                or "the email_attachment autonomy topic is pinned to review"
            ), "lines": [], "ingested_count": 0}
    except Exception as gate_err:  # noqa: BLE001 — fail-open (reversible write)
        logger.debug(f"mailbox ingest autonomy gate skipped: {gate_err}")

    message_ids = await _resolve_mailbox_message_ids(
        service, user_id, query, skip_provider_query=skip_provider_query
    )
    if not message_ids:
        return {"blocked": None, "lines": [], "ingested_count": 0}

    from integrations.atom_communication_ingestion_pipeline import (
        ingestion_pipeline,
    )

    lines: List[str] = []
    ingested = 0
    for message_id in message_ids:
        try:
            result = await ingestion_pipeline.ingest_email_on_demand(
                service, user_id or "", message_id
            )
        except Exception as e:  # noqa: BLE001 — one bad message must not kill the leg
            logger.warning(f"on-demand ingest failed for {message_id}: {e}")
            result = {"status": "error", "reason": str(e)[:200]}
        status = result.get("status")
        short_id = message_id[:24]
        if status in ("ingested", "already_ingested") and progress is not None:
            # Checkpoint BEFORE the user-facing line is built: a budget
            # timeout between these statements must not lose the fact that
            # this message IS in memory now.
            progress.setdefault("landed", []).append(
                f"- message {short_id}… in memory ({status}) | subject: "
                f"{str(result.get('subject') or '(no subject)')[:100]}"
            )
        if status == "ingested":
            ingested += 1
            lines.append(
                f"- message {short_id}… INGESTED | subject: "
                f"{str(result.get('subject') or '(no subject)')[:100]} | "
                f"attachments indexed: {result.get('attachments') or 0}"
            )
        elif status == "already_ingested":
            lines.append(f"- message {short_id}… already in memory (no-op)")
        else:
            lines.append(
                f"- message {short_id}… could not be ingested: "
                f"{result.get('reason') or status}"
            )
    if ingested:
        # The store changed — the re-search must see this pull, not a
        # cached pre-pull snapshot (P2-8 cache contract).
        invalidate_comms_store_cache()
    return {"blocked": None, "lines": lines, "ingested_count": ingested}


async def _mailbox_ingest_block(
    service: str,
    user_id: Optional[str],
    query: str,
    context: Optional[Dict[str, Any]],
) -> str:
    """Pull a mailbox message's body + attachments INTO memory, then return
    the freshly indexed evidence.

    Why this leg exists: the Graph webhook path fetches messages WITHOUT
    attachment bytes, so binary attachments (product photos, scanned quotes)
    never reach memory, and mail predating the pipeline is absent too. An
    agent asked to use such content could only report it inaccessible. The
    poller is not the fix — the agent needs to be able to say "fetch it now".

    Governance: the per-user ``email_attachment`` autonomy topic gates it
    (same knob as the email_attachment_* agent tools); a pinned
    human-approval setting returns a proposal block instead of writing.
    """
    label = f"mailbox ingest, {service}, query='{query}'"
    core = await _mailbox_ingest_core(service, user_id, query, context)
    if core["blocked"] == _INGEST_DISABLED_REASON:
        return _with_grounding(
            f"LIVE TOOL RESULTS ({label}): on-demand ingest is disabled by "
            "configuration."
        )
    if core["blocked"]:
        return _with_grounding(
            f"LIVE TOOL RESULTS ({label}): needs owner approval — "
            f"{core['blocked']}"
        )
    if not core["lines"]:
        return _with_grounding(
            f"LIVE TOOL RESULTS ({label}): no matching message found in the "
            "mailbox to ingest."
        )

    mem_block = await _memory_search_block(user_id, query, context)
    detail = (
        f"\n\nNow in memory:\n{mem_block}"
        if mem_block
        else "\n\n(no indexed excerpt matched the query yet — search memory "
        "again or widen the query)"
    )
    return _with_grounding(
        f"LIVE TOOL RESULTS ({label}) — content pulled from the connected "
        f"mailbox into memory just now:\n" + "\n".join(core["lines"]) + detail
    )


async def _integration_ingest_core(
    service: str,
    user_id: Optional[str],
    query: str,
    context: Optional[Dict[str, Any]],
    *,
    progress: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Gate → pull for ANY integration, WITHOUT evidence framing — the
    general partner of _mailbox_ingest_core, shared by the explicit
    ``intent=ingest`` plan and the automatic search-miss fallback. Returns
    ``{"blocked": reason|None, "lines": [...], "ingested_count": n,
    "raw": <ingest_integration_content result>|None}``.

    ``progress`` mirrors the mailbox core's contract; the general pull
    resolves in ONE call, so the checkpoint can only say it STARTED — a
    budget timeout mid-call leaves the write outcome genuinely unknown and
    the caller's note words it that way."""
    if not _planner_ingest_enabled():
        return {"blocked": _INGEST_DISABLED_REASON, "lines": [],
                "ingested_count": 0, "raw": None}

    agent_id = (context or {}).get("agent_id")
    try:
        from core.autonomy_policy import OUTCOME_PROPOSE, gate_for_topic
        from core.database import get_db_session

        with get_db_session() as db:
            gate = gate_for_topic(db, user_id, "integration_ingest", agent_id)
        if gate.get("outcome") == OUTCOME_PROPOSE:
            return {"blocked": (
                gate.get("reason")
                or "the integration_ingest autonomy topic is pinned to review"
            ), "lines": [], "ingested_count": 0, "raw": None}
    except Exception as gate_err:  # noqa: BLE001 — fail-open (reversible write)
        logger.debug(f"integration ingest autonomy gate skipped: {gate_err}")

    if progress is not None:
        progress["started"] = True
    try:
        from core.drive_tree_ingestion import ingest_integration_content

        result = await ingest_integration_content(
            service,
            user_id or "",
            query=query,
            workspace_id=(context or {}).get("workspace_id") or "default",
            agent_id=agent_id or "",
        )
    except Exception as e:  # noqa: BLE001 — reported, never raised to the turn
        logger.warning(f"integration ingest failed ({service}): {e}")
        return {"blocked": None, "ingested_count": 0, "raw": None,
                "lines": [f"- nothing ingested ({str(e)[:200]})"]}

    lines: List[str] = []
    ingested = 0
    for item in result.get("items") or []:
        status = str(item.get("status") or "error")
        ident = str(item.get("external_id") or "")[:40]
        if status == "ingested":
            ingested += 1
            extra = (
                item.get("name") or item.get("subject") or item.get("file_name") or ""
            )
            lines.append(
                f"- {ident} INGESTED"
                + (f" | {str(extra)[:100]}" if extra else "")
            )
        elif status == "already_ingested":
            lines.append(f"- {ident} already in memory (no-op)")
        else:
            lines.append(f"- {ident} {status}: {item.get('reason') or ''}".rstrip())
    if not lines:
        lines.append(
            "- nothing ingested ("
            + str(
                result.get("error")
                or result.get("message")
                or "no matching item found"
            )[:200]
            + ")"
        )
    if ingested:
        # Mailbox-strategy pulls write the comms store; record pulls write
        # documents. Dropping the whole cache is cheap and always safe.
        invalidate_comms_store_cache()
    return {"blocked": None, "lines": lines, "ingested_count": ingested,
            "raw": result}


async def _integration_ingest_block(
    service: str,
    user_id: Optional[str],
    query: str,
    context: Optional[Dict[str, Any]],
) -> str:
    """Pull an item's content from ANY connected integration INTO memory.

    The general form of the mailbox leg: drives get the file's bytes (via the
    shared find→open→read leg), record apps (CRM/Books/Inventory/support/PM/…)
    get the matching record(s) rendered to searchable text. Strategy dispatch
    and the idempotency contract live in
    ``core.drive_tree_ingestion.ingest_integration_content``; this function
    owns only the planner's governance and evidence framing.

    Governance: the ``integration_ingest`` autonomy topic (one knob for every
    family), plus the ``ATOM_PLANNER_INGEST_ENABLED`` kill switch.
    """
    label = f"integration ingest, {service}, query='{query}'"
    core = await _integration_ingest_core(service, user_id, query, context)
    if core["blocked"] == _INGEST_DISABLED_REASON:
        return _with_grounding(
            f"LIVE TOOL RESULTS ({label}): on-demand ingest is disabled by "
            "configuration."
        )
    if core["blocked"]:
        return _with_grounding(
            f"LIVE TOOL RESULTS ({label}): needs owner approval — "
            f"{core['blocked']}"
        )
    lines = core["lines"]

    mem_block = await _memory_search_block(user_id, query, context)
    detail = (
        f"\n\nNow in memory:\n{mem_block}"
        if mem_block
        else "\n\n(no indexed excerpt matched the query yet — search memory "
        "again or widen the query)"
    )
    return _with_grounding(
        f"LIVE TOOL RESULTS ({label}) — content pulled from the connected "
        f"integration into memory just now:\n" + "\n".join(lines) + detail
    )


#: Operation-bound calculation dedup (round 76): the COMMON execution
#: boundary for planner + derivation paths. Keyed by stable
#: request/operation identity (user + conversation + canvas + workspace
#: + normalized query + lessons fingerprint), never by message hash
#: alone. Inflight tasks share; completed blocks reuse within a short
#: window so sequential planner+derivation calls in ONE turn execute
#: once. Different conversations (different taught rates) never share;
#: changed lessons change the fingerprint so a new policy version
#: recomputes, never reuses.
_CALC_INFLIGHT: Dict[str, Any] = {}
_CALC_COMPLETED: Dict[str, Dict[str, Any]] = {}
_CALC_COMPLETED_TTL_S = 120.0


def _calc_dedup_key(
        user_id: Optional[str],
        conversation_id: Optional[str],
        canvas_id: Optional[str],
        workspace_id: Optional[str],
        query: Optional[str],
        lessons_fingerprint: str = "",
        execution_id: Optional[str] = None) -> Optional[str]:
    """Stable dedup key, or None when context is unvalidated.

    Validated context requires a non-empty user or conversation —
    anonymous/empty callers never share results.

    REQUEST SCOPING (final owner correction 2026-10-06): with an
    execution identity the key is bound to THIS request — the same
    request's two dispatch arms and its in-request retries share the
    key, while a NEW request (new execution) never reuses the completed
    block of an earlier one. Without an execution identity (legacy
    callers) the key keeps its request-less shape."""
    import hashlib as _hl

    u = " ".join(str(user_id or "").strip().split())
    c = " ".join(str(conversation_id or "").strip().split())
    if not u and not c:
        return None
    v = " ".join(str(canvas_id or "").strip().split())[:200].lower()
    w = " ".join(str(workspace_id or "").strip().split())[:200].lower()
    q = " ".join(str(query or "").strip().split())[:400].lower()
    if not q:
        return None
    raw = "|".join([u.lower(), c.lower(), v, w, q,
                    str(lessons_fingerprint or ""),
                    f"exec={str(execution_id or '').strip().lower()}"])
    return "calc:" + _hl.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _calc_lessons_fingerprint(
        user_id: Optional[str],
        workspace_id: Optional[str]) -> str:
    """Fingerprint of the teaching that authorizes calculations.

    Competing lessons / changed policy versions change the fingerprint
    so dedup never serves a stale policy's result. Best-effort: empty
    on failure (dedup still isolates by conversation)."""
    try:
        from core.pricing_calculation import _workspace_lessons

        lessons = _workspace_lessons(user_id, workspace_id) or []
        import hashlib as _hl

        parts = []
        for les in lessons:
            lid = str((les or {}).get("id") or (les or {}).get("lesson_id")
                      or "")[:24]
            txt = str((les or {}).get("lesson") or "")[:500]
            parts.append(f"{lid}:{_hl.sha256(txt.encode()).hexdigest()[:8]}")
        parts.sort()
        joined = "|".join(parts)[:4000]
        return _hl.sha256(joined.encode()).hexdigest()[:12]
    except Exception:  # noqa: BLE001 — fingerprint is additive
        return ""


def exec_canvas_context(canvas: Any) -> Optional[Dict[str, Any]]:
    """The ``canvas`` mapping tool executors receive in their context.

    Canvas content is SHAPE-VARIANT: the store resolves a STRING for
    document canvases and a MAPPING for structured ones (the shape
    ``chat_orchestrator._resolve_canvas_ctx`` returns). Mapping content
    spreads its keys so executors (the intelligent query rewrite, history
    entry text) see the canvas's fields; string content has no fields to
    spread and contributes none — it already reaches the model through
    the dedicated canvas context block.

    The chat path's previous inline guard tested the WRONG object —
    ``isinstance(canvas_context, dict)``, always true at that site — so a
    string content was ``**``-unpacked: ``TypeError: 'str' object is not
    a mapping`` on every planned lookup of a string-content canvas turn.
    The lookup never dispatched, its retrieve operation settled
    ``search_failed``, and the turn's envelope resolved
    ``turn_failed_no_result`` although the answer (a canvas comparison)
    was delivered correctly (live J6 draft campaign 2026-10-15, T2).
    Returns None for a missing/non-mapping canvas so the caller can omit
    the key entirely.
    """
    if not isinstance(canvas, dict):
        return None
    out: Dict[str, Any] = {"title": canvas.get("title")}
    content = canvas.get("content")
    if isinstance(content, dict):
        out.update(content)
    return out


_APPROVED_PAGE_TIMEOUT_SECONDS = 10.0
_APPROVED_PAGE_MAX_BYTES = 512 * 1024


def _approved_page_error_block(url: Optional[str], error: str) -> str:
    where = f", url={url}" if url else ""
    return _with_grounding(
        f"LIVE TOOL RESULTS (web_fetch{where}): page unreadable — "
        f"{str(error or 'fetch failed')[:200]}"
    )


def _explicit_page_unavailable_block(url: str, error: str) -> str:
    return _with_grounding(
        f"LIVE TOOL RESULTS (web_fetch, url={url}): page unreadable — "
        f"{str(error or 'page unavailable')[:240]}; the requested page is "
        "unavailable and the explicit single-page scope was not widened to "
        "search"
    )


def _extract_public_page_text(html: str, fallback) -> str:
    """Prefer visible main/article text on HTML pages, else generic text."""
    import re

    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
    except Exception:  # noqa: BLE001 — use existing generic extractor
        return fallback(html)

    def _hidden(tag) -> bool:
        if getattr(tag, "attrs", None) is None:
            return False
        if tag.has_attr("hidden"):
            return True
        if str(tag.get("aria-hidden", "")).strip().lower() == "true":
            return True
        style = tag.get("style") or ""
        if isinstance(style, (list, tuple)):
            style = " ".join(style)
        style = re.sub(r"\s+", "", str(style).lower())
        return "display:none" in style or "visibility:hidden" in style

    def _visible(tag) -> bool:
        node = tag
        while getattr(node, "attrs", None) is not None:
            if _hidden(node):
                return False
            node = node.parent
        return True

    def _first(selector: str):
        for candidate in soup.select(selector):
            if _visible(candidate):
                return candidate
        return None

    region = _first("main, [role=main]") or _first("article")
    if region is None:
        return fallback(html)

    for tag in list(region.find_all(True)):
        if getattr(tag, "decomposed", False) or tag.parent is None:
            continue
        name = (tag.name or "").lower()
        role = str(tag.get("role") or "").strip().lower()
        if (name in {"nav", "script", "style", "noscript", "template", "svg",
                     "canvas", "iframe", "object", "embed", "form", "button"}
                or role == "navigation" or _hidden(tag)):
            tag.decompose()

    for br in region.find_all("br"):
        br.replace_with("\n")
    for inline in region.find_all([
            "a", "abbr", "b", "bdi", "bdo", "cite", "code", "data", "dfn",
            "em", "i", "kbd", "mark", "q", "rp", "rt", "ruby", "s", "samp",
            "small", "span", "strong", "sub", "sup", "time", "u", "var", "wbr"]):
        inline.unwrap()
    try:
        region.smooth()
        raw = region.get_text("\n")
        text = "\n".join(
            " ".join(line.split()) for line in raw.splitlines()
            if line.strip())
    except Exception:  # noqa: BLE001 — use existing generic extractor
        return fallback(html)
    return text or fallback(html)


async def _fetch_approved_public_page(url: str) -> Dict[str, Any]:
    """Direct, credential-free, non-redirecting GET of one approved page."""
    deadline = time.monotonic() + _APPROVED_PAGE_TIMEOUT_SECONDS

    async def _run() -> Dict[str, Any]:
        from email.message import Message
        from urllib.parse import urlsplit

        from core.asset_content_receipt import (
            _http_get_pinned,
            resolve_public_addresses,
        )
        from integrations.mcp_service import _html_to_text

        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or "").rstrip(".").lower()
            port = parsed.port
        except ValueError:
            return {"url": url, "content": "",
                    "error": "blocked by URL safety validation (invalid URL)"}
        if (parsed.scheme.lower() != "https" or not host
                or parsed.username is not None or parsed.password is not None
                or port not in (None, 443)):
            return {"url": url, "content": "",
                    "error": "blocked by URL safety validation (HTTPS default port required)"}

        try:
            from core.ssrf_guard import validate_url

            verdict = await asyncio.to_thread(validate_url, url)
            if verdict is False:
                return {"url": url, "content": "",
                        "error": "blocked by URL safety validation"}
        except Exception as exc:  # noqa: BLE001 — explicit failure, never fetch
            return {"url": url, "content": "",
                    "error": f"blocked by URL safety validation ({type(exc).__name__})"}

        try:
            addresses = await asyncio.to_thread(resolve_public_addresses, host)
        except Exception as exc:  # noqa: BLE001 — explicit failure, never fetch
            return {"url": url, "content": "",
                    "error": f"blocked by URL safety validation ({type(exc).__name__})"}
        if not addresses:
            return {"url": url, "content": "",
                    "error": "blocked by URL safety validation (no public addresses)"}

        response = await asyncio.to_thread(
            _http_get_pinned, url, host, addresses[0],
            timeout=10.0, max_bytes=524288, deadline=deadline)
        status = int(getattr(response, "status", 0) or 0)
        if 300 <= status < 400:
            return {"url": url, "content": "",
                    "error": f"HTTP {status} redirect refused"}
        if status != 200:
            return {"url": url, "content": "",
                    "error": f"HTTP {status or 'error'}"}
        headers = getattr(response, "headers", {}) or {}
        content_type = str(headers.get("content-type", "") or "")
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type not in ("text/html", "text/plain"):
            return {"url": url, "content": "",
                    "error": f"unsupported content type: {content_type[:80]}"}
        body = getattr(response, "body", b"") or b""
        if not isinstance(body, (bytes, bytearray)):
            return {"url": url, "content": "",
                    "error": "incomplete response"}
        body = bytes(body)
        if len(body) > _APPROVED_PAGE_MAX_BYTES:
            return {"url": url, "content": "",
                    "error": "response too large (exceeds 512 KiB limit)"}
        content_length = headers.get("content-length")
        if content_length is not None:
            try:
                declared_length = int(str(content_length).strip())
            except (TypeError, ValueError):
                declared_length = -1
            if declared_length < 0 or len(body) < declared_length:
                return {"url": url, "content": "",
                        "error": "incomplete response"}
        if not body:
            return {"url": url, "content": "",
                    "error": "empty or incomplete response"}

        message = Message()
        message["content-type"] = content_type
        encoding = message.get_content_charset() or "utf-8"
        try:
            decoded = body.decode(encoding, errors="replace")
        except LookupError:
            decoded = body.decode("utf-8", errors="replace")
        if media_type == "text/plain":
            text = decoded
        else:
            text = _extract_public_page_text(decoded, _html_to_text)
        if not text:
            return {"url": url, "content": "",
                    "error": "no readable text extracted"}
        return {"url": url, "content": text[:20000],
                "source": "approved_public_page"}

    try:
        return await asyncio.wait_for(_run(), _APPROVED_PAGE_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 — explicit failure, no fallback
        logger.warning("approved public page fetch failed (%s)", type(exc).__name__)
        if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
            error = f"timed out ({type(exc).__name__})"
        else:
            error = type(exc).__name__
        return {"url": url, "content": "", "error": error[:200]}


_APPROVED_WEB_PAGE_SOURCE = "approved_public_page"
_APPROVED_WEB_PAGE_EXCERPT_LIMIT = 500
_WEB_SEARCH_RECEIPT_TYPE = "web_search"
_WEB_SEARCH_SOURCE = "web_search"
_WEB_SEARCH_SOURCES = frozenset({
    "web_search", "web_search_results", "web_search_result",
    "tavily", "tavily_web_search",
})
_WEB_SEARCH_EXCERPT_LIMIT = 500
_WEB_SEARCH_MAX_RESULTS = 5
_WEB_SEARCH_FORBIDDEN_KEYS = frozenset({
    "query", "body", "content", "raw_body", "headers", "cookie", "cookies",
    "authorization", "token", "api_key", "private", "error", "errors",
    "error_message", "fault",
})
_WEB_SEARCH_PRIVATE_QUERY_KEYS = frozenset({
    "token", "access_token", "refresh_token", "id_token", "auth",
    "auth_token", "authorization", "bearer", "jwt", "api_key", "apikey",
    "key", "secret", "client_secret", "password", "passwd", "pwd",
    "session", "session_id", "sessionid", "sid", "sig", "signature",
    "credential", "credentials", "private", "private_key", "user",
    "username", "user_id", "userid", "email", "account", "account_id",
    "accountid", "client_id", "customer", "customer_id", "phone", "code",
    "otp", "pass",
})


def _web_search_private_query_name(name: Any) -> bool:
    key = str(name or "").strip().lower().rstrip("[]")
    if not key:
        return False
    if key in _WEB_SEARCH_PRIVATE_QUERY_KEYS:
        return True
    if any(part in key for part in (
            "token", "secret", "password", "passwd", "passcode",
            "credential", "signature", "private", "session",
            "api_key", "apikey", "api-key", "access_key")):
        return True
    return key in ("x-api-key", "x_api_key")


def _web_search_has_error(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    for key in ("error", "errors", "error_message", "fault"):
        if key in payload and payload.get(key) not in (None, "", [], {}):
            return True
    if payload.get("ok") is False:
        return True
    return str(payload.get("status") or "").strip().lower() in (
        "error", "failed", "failure")


def _web_search_public_url(url: Any, *, strip_query: bool = False) -> str:
    """A clean public result URL; rejects credentials/private parameters."""
    if not isinstance(url, str):
        return ""
    candidate = url.strip()
    if not candidate or any(ch.isspace() or ord(ch) < 32 for ch in candidate):
        return ""
    try:
        from urllib.parse import parse_qsl, urlsplit, urlunsplit

        parsed = urlsplit(candidate)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            return ""
        if (parsed.username is not None or parsed.password is not None
                or "@" in parsed.netloc):
            return ""
        if not parsed.hostname:
            return ""
        params = list(parse_qsl(
            parsed.query, keep_blank_values=True))
        if parsed.fragment and "=" in parsed.fragment:
            params.extend(parse_qsl(
                parsed.fragment, keep_blank_values=True))
        for name, _value in params:
            if _web_search_private_query_name(name):
                return ""
        if strip_query:
            return urlunsplit((
                parsed.scheme, parsed.netloc, parsed.path, "", ""))
    except Exception:  # noqa: BLE001 — malformed URL is not evidence
        return ""
    return candidate


def _web_search_result_url(url: Any) -> str:
    """An actual public result URL, never a bare query or relative token."""
    return _web_search_public_url(url)


def _web_search_receipt(subject: Any = None, content: Any = None,
                        source: Any = _WEB_SEARCH_SOURCE,
                        read_at: Any = None, *, url: Any = None,
                        results: Any = None) -> Dict[str, Any]:
    """Typed receipt for successful web_search RESULTS only.

    Accepts a result list/provider payload, one result dict, or a single
    (url, content) pair. The receipt carries the actual result URL and
    bounded text support (excerpt + hash); it never carries the query,
    the full body, or transport/private fields.
    """
    import hashlib
    from datetime import datetime, timezone

    if source not in _WEB_SEARCH_SOURCES:
        return {}
    if url is not None:
        subject = url
    elif results is not None:
        subject = results
    if isinstance(subject, str):
        pool = [{"url": subject, "content": content}]
    elif isinstance(subject, dict):
        if _web_search_has_error(subject):
            return {}
        if "results" in subject:
            pool = subject.get("results") or []
        else:
            pool = [subject]
    elif isinstance(subject, (list, tuple)):
        pool = list(subject)
    else:
        return {}
    entries: List[Dict[str, str]] = []
    seen = set()
    for item in pool if isinstance(pool, list) else []:
        if not isinstance(item, dict) or _web_search_has_error(item):
            continue
        url = _web_search_result_url(item.get("url"))
        text = str(item.get("content") or "").strip()
        if not url or not text or url in seen:
            continue
        seen.add(url)
        entries.append({
            "url": url,
            "content_hash": hashlib.sha256(
                text.encode("utf-8")).hexdigest(),
            "excerpt": text[:_WEB_SEARCH_EXCERPT_LIMIT],
        })
        if len(entries) >= _WEB_SEARCH_MAX_RESULTS:
            break
    if not entries:
        return {}
    first = entries[0]
    receipt: Dict[str, Any] = {
        "type": _WEB_SEARCH_RECEIPT_TYPE,
        "url": first["url"],
        "source": source,
        "read_at": str(read_at or datetime.now(timezone.utc).isoformat()),
        "content_hash": first["content_hash"],
        "excerpt": first["excerpt"],
    }
    if len(entries) > 1:
        receipt["results"] = entries
    return receipt


def _stamp_web_search_receipt(plan: Any,
                              receipt: Dict[str, Any]) -> None:
    """Store a web_search receipt without disturbing unrelated result meta."""
    if not isinstance(receipt, dict) or not receipt:
        return
    if (receipt.get("type") != _WEB_SEARCH_RECEIPT_TYPE
            or receipt.get("source") not in _WEB_SEARCH_SOURCES):
        return
    meta = getattr(plan, "_result_meta", None)
    if not isinstance(meta, dict):
        meta = {}
        try:
            plan._result_meta = meta
        except Exception:  # noqa: BLE001
            return
    meta["structured_result"] = receipt


def _clear_stale_web_search_receipt(plan: Any) -> None:
    """Remove only a previously stamped web_search receipt; keep other meta."""
    meta = getattr(plan, "_result_meta", None)
    if not isinstance(meta, dict):
        return
    sr = meta.get("structured_result")
    if not isinstance(sr, dict):
        return
    kind = sr.get("type") if sr.get("type") is not None else sr.get("kind")
    if (kind == _WEB_SEARCH_RECEIPT_TYPE
            or sr.get("source") in _WEB_SEARCH_SOURCES):
        meta.pop("structured_result", None)


def _approved_web_page_receipt(url: str, content: str,
                               source: Any = _APPROVED_WEB_PAGE_SOURCE,
                               read_at: Any = None) -> Dict[str, Any]:
    """Typed receipt for one successful approved public page read only."""
    import hashlib
    from datetime import datetime, timezone

    if not isinstance(url, str) or not url:
        return {}
    if source != _APPROVED_WEB_PAGE_SOURCE:
        return {}
    text = str(content or "").strip()
    if not text:
        return {}
    return {
        "type": "web_page",
        "url": url,
        "source": _APPROVED_WEB_PAGE_SOURCE,
        "read_at": str(read_at or datetime.now(timezone.utc).isoformat()),
        "content_hash": hashlib.sha256(
            text.encode("utf-8")).hexdigest(),
        "excerpt": text[:_APPROVED_WEB_PAGE_EXCERPT_LIMIT],
    }


def _stamp_approved_web_page_receipt(plan: Any,
                                     receipt: Dict[str, Any]) -> None:
    """Store the receipt without disturbing unrelated plan result meta."""
    if not isinstance(receipt, dict) or not receipt:
        return
    meta = getattr(plan, "_result_meta", None)
    if not isinstance(meta, dict):
        meta = {}
        try:
            plan._result_meta = meta
        except Exception:  # noqa: BLE001
            return
    meta["structured_result"] = receipt


def _clear_stale_web_page_receipt(plan: Any) -> None:
    """Remove only a previously stamped web_page receipt; keep other meta."""
    meta = getattr(plan, "_result_meta", None)
    if not isinstance(meta, dict):
        return
    sr = meta.get("structured_result")
    if not isinstance(sr, dict):
        return
    kind = sr.get("type") if sr.get("type") is not None else sr.get("kind")
    if (kind == "web_page"
            or sr.get("source") == _APPROVED_WEB_PAGE_SOURCE):
        meta.pop("structured_result", None)

async def execute_tool_plan(
    plan: ToolPlan,
    user_id: Optional[str],
    tenant_id: str = "default",
    context: Optional[Dict[str, Any]] = None,
    llm_service: Any = None,
) -> Optional[str]:
    """Run the planned read-only action and return a text block for prompt
    injection. Returns None when nothing usable came back.

    ``context`` ({"history": [...], "canvas": {...}}) feeds the intelligent
    query builder: generic-noun queries ("research the lead") are rewritten
    to name the actual subject resolved from the conversation or the open
    canvas — for EVERY agent on this path, regardless of how strong the
    planning model's own query was."""
    _owned_meta = getattr(plan, "_result_meta", None) if plan is not None else None
    if isinstance(_owned_meta, dict):
        _owned_meta.pop("outlook_exact_subject", None)
    if not plan or not plan.use_tool or not plan.service:
        return None
    # PROVENANCE CAPTURE (owner directive 2026-10-07): recorded BEFORE
    # any scheduling separates caller from task. Caller location,
    # execution-identity presence, and conversation/job identifiers —
    # never prompts, lessons, or secrets. Context keys alone cannot
    # distinguish arms.
    try:
        import sys as _sys

        _fr = _sys._getframe(1)
        # walk past asyncio scheduling machinery — the arm is the first
        # application frame
        _hop = 0
        while _fr is not None and _hop < 12 and (
                _fr.f_code.co_filename.startswith(
                    "/Users/rushiparikh/.local/share/uv/python")
                or "asyncio" in _fr.f_code.co_filename):
            _fr = _fr.f_back
            _hop += 1
        _prov = {
            "caller": (f"{_fr.f_code.co_filename.rsplit('/', 1)[-1]}:"
                       f"{_fr.f_lineno} {_fr.f_code.co_name}"
                       if _fr else "unknown"),
            "has_exec_id": bool((context or {}).get("execution_id")),
            "conversation": str((context or {}).get("conversation_id")
                                or "")[:40],
        }
        import logging as _plg

        _plg.getLogger(__name__).info(
            "[etp-provenance] service=%s intent=%s caller=%s "
            "exec_id=%s conv=%s", plan.service, plan.intent,
            _prov["caller"], _prov["has_exec_id"], _prov["conversation"])
    except Exception:  # noqa: BLE001 — diagnostic only
        pass
    service = plan.service
    query = (plan.query or "").strip()

    # DOTTED datasets TOOL NAMES -> LOCAL DISPATCH (case-3 trial 1,
    # 2026-10-06): the planner's own vocabulary names tools
    # "datasets.calculate" / "datasets.search" / "datasets.value_trace"
    # (observed live: a repeated workbook ask planned as
    # datasets.search/value_trace — see the calculation-override note).
    # The local branches below dispatch on service == "datasets" with
    # the action in plan.intent, so a dotted name matched NOTHING here
    # and fell through to the generic EXTERNAL-integration branch,
    # which tried `datasets.calculate.search` against Activepieces,
    # failed, and returned a "nothing usable" block — the reply then
    # carried a model-self-computed figure with NO engine run, NO
    # structured record and NO job operation (release case 3, trial 1).
    # Normalizing at THIS boundary sends every planner-shaped datasets
    # plan down the SAME local lanes the derivation path uses — one
    # convergence point, one recording seam per request.
    if service and service.startswith("datasets."):
        _ds_action = service.split(".", 1)[1].strip()
        if _ds_action in ("calculate", "search", "value_trace", "ask"):
            try:
                plan = plan.model_copy(
                    update={"service": "datasets", "intent": _ds_action})
            except AttributeError:  # pydantic v1 fallback
                _pd = plan.dict()
                _pd.update({"service": "datasets", "intent": _ds_action})
                plan = ToolPlan(**_pd)
            service = "datasets"

    # DATE PIGGYBACK: every downstream lane in this execution (memory
    # figure scan, mailbox lines) reads the window from the context —
    # hand them the planner's resolved mentioned_date once, here.
    if (
        isinstance(context, dict)
        and context.get("mentioned_date") is None
        and getattr(plan, "mentioned_date", None)
    ):
        context["mentioned_date"] = plan.mentioned_date

    # On-demand INGEST: the one write this planner performs. Runs BEFORE the
    # web-query rewrite (the query names an item/message, not a search phrase)
    # and before the search/read legs — the user needs the content pulled from
    # the integration into memory, not another metadata listing. Works for
    # EVERY integration family; mailbox keeps its body+attachments leg.
    if (plan.intent or "") == "ingest" and service not in _INGEST_EXCLUDED_SERVICES:
        if service in _MAILBOX_SERVICES:
            return await _mailbox_ingest_block(service, user_id, query, context)
        return await _integration_ingest_block(service, user_id, query, context)

    # Preserve an explicit single-page-only scope through execution. The
    # planner stores it on existing plan fields; context is not required.
    _page_scope_url = _explicit_single_page_scope_target(plan, query, context)
    if _page_scope_url:
        query = _page_scope_url

    # KEYLESS APPROVED PUBLIC PAGE: before any query rewrite, re-check the
    # exact configured URL and read it with a direct, bounded GET only.
    if service == "web_fetch" and not os.getenv("TAVILY_API_KEY"):
        from core.approved_public_pages import approved_public_page_urls

        _approved_pages = approved_public_page_urls()
        if _approved_pages:
            _clear_stale_web_page_receipt(plan)
            _target = query if query in _approved_pages else None
            if not _target:
                return _approved_page_error_block(
                    None, "URL is not an approved public page")
            _res = await _fetch_approved_public_page(_target)
            _content = str(_res.get("content") or "").strip()
            _err = str(_res.get("error") or "").strip()
            if not _content:
                return _approved_page_error_block(
                    _target, _err or "no readable text extracted")
            _receipt = _approved_web_page_receipt(
                _target, _content, _res.get("source"))
            if _receipt:
                _stamp_approved_web_page_receipt(plan, _receipt)
            else:
                _clear_stale_web_page_receipt(plan)
            return _with_grounding(
                f"LIVE TOOL RESULTS (web_fetch, url={_res.get('url') or _target}) — "
                f"the actual content of this approved public page; use it to answer:\n"
                f"{_content[:6000]}"
            )

    if service in ("web_search", "web_fetch") and not _page_scope_url:
        try:
            from core.intelligent_search import build_search_query

            ctx = context or {}
            rewritten = build_search_query(
                query,
                history_turns=ctx.get("history"),
                canvas_content=ctx.get("canvas"),
            )
            if rewritten and rewritten != query:
                logger.info(f"search query rewritten: {query!r} -> {rewritten!r}")
                query = rewritten
            else:
                # Rewrite skipped — make the reason visible at the default
                # log level: an un-rewritten generic query on a canvas turn
                # is how the 2026-09-08 research misses started.
                logger.info(
                    f"tool exec query kept as planned: {query!r} "
                    f"(canvas={'present' if ctx.get('canvas') else 'MISSING'}, "
                    f"history_turns={len(ctx.get('history') or [])})"
                )
        except Exception as query_err:
            logger.debug(f"intelligent query rewrite skipped: {query_err}")

    # Platform web tools (Tavily-backed, key resolved inside mcp_service).
    # Read-only like every planner leg; the full maturity-gated Playwright
    # browser_tool stays the path for interactive automation.
    if service in ("web_search", "web_fetch"):
        try:
            from integrations.mcp_service import mcp_service as _mcp

            # LOCAL KNOWLEDGE FIRST: the GraphRAG ontology already holds
            # entities/relationships extracted from the user's ingested mail
            # and docs (people, companies, what they do). A web search that
            # ignores it re-derives facts the workspace already knows — and
            # when the graph knows the lead, it also disambiguates the query.
            graph_block = ""
            try:
                from core.graphrag_engine import graphrag_engine

                graph_ctx = await asyncio.wait_for(
                    graphrag_engine.get_context_for_ai(query=query), timeout=5,
                )
                if graph_ctx and graph_ctx.strip():
                    graph_block = (
                        "LOCAL KNOWLEDGE (GraphRAG ontology — entities and "
                        "relationships extracted from this workspace's own "
                        "email and documents; authoritative for what the "
                        f"workspace already knows):\n{graph_ctx[:2500]}\n\n"
                    )
            except Exception as graph_err:
                logger.debug(f"GraphRAG context skipped: {graph_err}")

            if service == "web_search":
                _clear_stale_web_search_receipt(plan)
                res = await _mcp.web_search(query, tenant_id)
                if not isinstance(res, dict):
                    res = {}
                if _web_search_has_error(res):
                    err = str(
                        res.get("error") or res.get("error_message")
                        or res.get("fault") or res.get("status")
                        or "provider reported failure"
                    ).strip()
                    answer = ""
                    results = []
                else:
                    err = str(res.get("error") or "").strip()
                    answer = str(res.get("answer") or "").strip()
                    results = res.get("results") or []
                    if not isinstance(results, list):
                        results = []
                if err or not (answer or results):
                    # Search unavailable (no/invalid key) or empty — but the
                    # query names a site. The site's own /search page knows
                    # its URLs even when the search provider doesn't (live
                    # 2026-09-08: with search unavailable the model invented
                    # /products/<model-number> instead). Evidence, not guess.
                    site_block = await _site_search_evidence(
                        query, tenant_id, _mcp, err
                    )
                    if site_block:
                        return _with_grounding(site_block)
                if err:
                    return _with_grounding(
                        f"LIVE TOOL RESULTS (web_search, query='{query}'): unavailable — {err[:200]}"
                    )
                _ws_receipt = _web_search_receipt(results)
                if _ws_receipt:
                    _stamp_web_search_receipt(plan, _ws_receipt)
                else:
                    _clear_stale_web_search_receipt(plan)
                lines = []
                if answer:
                    lines.append(f"Summary: {answer[:800]}")
                for r in results[:5]:
                    lines.append(
                        f"- {str(r.get('title') or '(untitled)')[:120]} | {str(r.get('url') or '')[:160]}\n"
                        f"  {str(r.get('content') or '')[:400]}"
                    )
                # DEEP FETCH for quote/product research: snippets carry a
                # fragment of the spec/pricing table; the manufacturer's or
                # primary listing's page carries the whole thing — the
                # authoritative-source-first rule quoting research uses.
                # Generalized beyond machinery model codes: fires when the
                # query carries a product identifier (WG-350DSAV, DM-10,
                # SKU/part shapes) OR research intent (specs/price/compare)
                # plus a named brand. A comparison naming TWO identifiers
                # fetches one authoritative page per side (max 2) — theirs
                # AND ours (live 2026-09-08: hydmech.com answered the DM-10
                # side fully while the WG-350DSAV side stayed snippet-less;
                # the reply had to ask for our own spec sheet).
                from core.intelligent_search import (
                    _MODEL_CODE_RE, _research_intent,
                )

                try:
                    codes = []
                    seen_codes = set()
                    for m in _MODEL_CODE_RE.finditer(query):
                        key = m.group(0).upper().replace("-", "")
                        if key not in seen_codes:
                            seen_codes.add(key)
                            codes.append(m.group(0))
                    brand_named = bool(re.search(
                        r"\b[A-Z][a-zA-Z]+[ -][A-Z][a-zA-Z0-9-]*\b", query))
                    if codes or (_research_intent(query) and brand_named):
                        # ordered tokens from the query that can identify a
                        # host (brands, site names: "hydmech", "brennan").
                        # ORDER MATTERS: our query builder puts identifiers
                        # first, so an early token matching the host (the
                        # brand) outranks a late category noun ("grill")
                        # that any blog domain contains.
                        query_tokens = [
                            t for t in dict.fromkeys(
                                re.split(r"[^a-z0-9]+", query.lower()))
                            if len(t) > 3
                        ]

                        def _host(url: str) -> str:
                            return re.sub(
                                r"^https?://(?:www\.)?", "", url).split("/")[0]

                        def _pick(target_code: Optional[str],
                                  pool: Optional[List[Any]] = None,
                                  require_code: bool = False,
                                  ) -> Optional[Dict[str, Any]]:
                            """Best unused result for this target: code-in-
                            URL/title, then host tokens weighted by query
                            position. None when no candidate scores.
                            ``require_code``: only results whose URL/title
                            carry the code count (used to decide whether a
                            side of the comparison is covered at all)."""
                            best, best_score = None, 0
                            for r in (pool if pool is not None else results)[:5]:
                                url = str(r.get("url") or "")
                                if not url or url in picked_urls:
                                    continue
                                blob = f"{url} {r.get('title') or ''}".lower()
                                score = 0
                                if target_code and target_code.lower() in blob:
                                    score += 2 + len(query_tokens)
                                elif require_code:
                                    continue
                                host = _host(url)
                                for idx, tok in enumerate(query_tokens):
                                    if tok in host:
                                        score += len(query_tokens) - idx
                                        break
                                if score > best_score:
                                    best, best_score = r, score
                            return best

                        picked_urls: List[str] = []
                        targets: List[Optional[str]] = codes[:2] if codes else [None]
                        for target_code in targets:
                            best = (_pick(target_code, require_code=True)
                                    if target_code else _pick(None))
                            via = ""
                            if target_code and best is None:
                                # UNCOVERED SIDE of the comparison: the
                                # combined query's results never mention
                                # this product (live 2026-09-08: brennan.ca
                                # didn't rank for "Hydmech DM10 Linmac
                                # WG-350DSAV …", so our own machine stayed
                                # snippet-less). A human researcher runs a
                                # SEPARATE search per product — "<code>
                                # specifications" — and reads its top page.
                                supp = await asyncio.wait_for(
                                    _mcp.web_search(
                                        f"{target_code} specifications",
                                        tenant_id),
                                    timeout=20,
                                )
                                spool = (supp or {}).get("results") or []
                                best = (_pick(target_code, pool=spool,
                                              require_code=True)
                                        or _pick(target_code, pool=spool))
                                via = " (via targeted per-product search)"
                            if best is None:
                                continue
                            fetch_url = str(best.get("url") or "")
                            picked_urls.append(fetch_url)
                            fres = await asyncio.wait_for(
                                _mcp.web_fetch(fetch_url, tenant_id),
                                timeout=20,
                            )
                            fcontent = str((fres or {}).get("content") or "").strip()
                            if fcontent:
                                label = (
                                    f" (authoritative page for {target_code}{via})"
                                    if target_code else ""
                                )
                                lines.append(
                                    f"FULL SPEC PAGE{label} ({fetch_url[:160]}) — "
                                    f"primary-source detail, prefer over snippets:\n"
                                    f"{fcontent[:4500]}"
                                )
                except Exception as deep_err:  # noqa: BLE001 — enhancement only
                    logger.debug(f"deep spec fetch skipped: {deep_err}")
                return _with_grounding(
                    f"{graph_block}"
                    f"LIVE TOOL RESULTS (web_search, query='{query}') — "
                    f"use these to answer:\n" + "\n".join(lines)
                )

            # web_fetch: read the page; when unreadable, degrade to search.
            # An explicit single-page scope is preserved through execution:
            # never widen to search, and reject a different final URL.
            try:
                res = await _mcp.web_fetch(query, tenant_id)
            except Exception as fetch_err:
                if not _page_scope_url:
                    raise
                logger.warning(
                    f"explicit-scope web_fetch failed: {fetch_err}")
                return _explicit_page_unavailable_block(
                    _page_scope_url, f"{type(fetch_err).__name__}: {fetch_err}")
            if _page_scope_url and not isinstance(res, dict):
                res = {}
            err = str(res.get("error") or "").strip()
            content = str(res.get("content") or "").strip()
            if _page_scope_url:
                if not content:
                    return _explicit_page_unavailable_block(
                        _page_scope_url, err or "no readable text extracted")
                actual_url = str(res.get("url") or "").strip()
                if actual_url != _page_scope_url:
                    return _explicit_page_unavailable_block(
                        _page_scope_url,
                        "source mismatch: expected "
                        f"{_page_scope_url}, received "
                        f"{actual_url or 'no matching URL'}")
                evidence_source = str(res.get("source") or "").strip()
                if evidence_source not in _PAGE_EVIDENCE_SOURCES:
                    return _explicit_page_unavailable_block(
                        _page_scope_url,
                        "source mismatch: page evidence is missing a "
                        "recognized page-reading source"
                        + (f" (received {evidence_source!r})"
                           if evidence_source else " (missing source)"))
                return _with_grounding(
                    f"LIVE TOOL RESULTS (web_fetch, url={_page_scope_url}) — the actual "
                    f"content of this website; use it to answer:\n{content[:6000]}"
                )
            if not content:
                # Site unreadable (bot-blocked 403, JS-only page, offline) —
                # a web_search about the same company usually still answers
                # the question, so degrade to search instead of dead-ending.
                err_note = err or "no readable text extracted"
                try:
                    search_query = f"{query} company what does this business do"
                    sres = await _mcp.web_search(search_query, tenant_id)
                    sanswer = str(sres.get("answer") or "").strip()
                    sresults = sres.get("results") or []
                    if sanswer or sresults:
                        lines = [f"(direct read of {res.get('url') or query} failed: {err_note[:120]}; fell back to web search)"]
                        if sanswer:
                            lines.append(f"Summary: {sanswer[:800]}")
                        for r in sresults[:5]:
                            lines.append(
                                f"- {str(r.get('title') or '(untitled)')[:120]} | {str(r.get('url') or '')[:160]}\n"
                                f"  {str(r.get('content') or '')[:400]}"
                            )
                        return _with_grounding(
                            f"LIVE TOOL RESULTS (web_fetch→web_search fallback, query='{search_query}') — "
                            f"use these to answer:\n" + "\n".join(lines)
                        )
                except Exception as fallback_err:
                    logger.warning(f"web_fetch→web_search fallback failed: {fallback_err}")
                return _with_grounding(
                    f"LIVE TOOL RESULTS (web_fetch, query='{query}'): page unreadable — {err_note[:200]}"
                )
            return _with_grounding(
                f"LIVE TOOL RESULTS (web_fetch, url={res.get('url')}) — the actual "
                f"content of this website; use it to answer:\n{content[:6000]}"
            )
        except Exception as e:
            logger.warning(f"web tool execution failed ({service}): {e}")
            return None

    # Memory: hybrid search over the INGESTED workspace corpus (documents +
    # communications + records — vector + lexical, conversations leg bridged
    # to the comms store). Ingestion writes the data; this is the agent tool
    # that queries it. Available to every agent, no OAuth. Address fragments
    # (query or conversation context) additionally get a deterministic
    # ingested-copy lookup, since neither Graph nor semantic search can map
    # nicknames/addresses reliably (live 2026-09-02: Jason vs Jacob Schulz).
    if service == "memory":
        block = await _memory_search_block(user_id, query, context)
        if block:
            source_observations = list(
                (context or {}).get("_source_observations") or []
            )
            if source_observations:
                result_meta = getattr(plan, "_result_meta", None)
                if not isinstance(result_meta, dict):
                    result_meta = {}
                    setattr(plan, "_result_meta", result_meta)
                result_meta["source_observations"] = source_observations
            return block
        return _with_grounding(
            f"LIVE TOOL RESULTS (memory.search, query='{query}'): "
            "nothing in the ingested workspace matched."
        )

    # Datasets: cross-file content probe over the SQL-queryable catalog —
    # the planner's answer to value questions the user asks WITHOUT naming
    # a source ("what's the price of X?"). Always returns a block: either
    # exact rows (file + sheet + R# cited) or honest negative evidence.
    if service == "datasets":
        # ASK intent: NL→SQL over the app's OWN database (read-only,
        # allowlisted tables, workspace-scoped, SELECT-only by parse).
        # Covers "how many canvases this week / which runs are waiting /
        # per-status breakdowns" — questions about the workspace itself,
        # distinct from spreadsheet value lookups.
        if (plan.intent or "search") == "ask":
            try:
                from core.app_db_query import answer_from_app_db

                result = await answer_from_app_db(
                    query,
                    (context or {}).get("workspace_id"),
                    tenant_id or "default",
                    llm_service=llm_service,
                    user_id=user_id,
                )
                if result and result.get("rows"):
                    rows_rendered = " | ".join(
                        str(c) for c in result["columns"][:12])
                    lines = [
                        f"APP DB ANSWER (read-only NL→SQL over allowlisted "
                        f"tables; sql: {result['sql'][:200]}):",
                        f"cols: {rows_rendered}",
                    ]
                    for r in result["rows"][:20]:
                        lines.append("  " + " | ".join(str(v) for v in r[:12]))
                    return _with_grounding("\n".join(lines))
                return _with_grounding(
                    f"LIVE TOOL RESULTS (datasets.ask, query='{query}'): the "
                    "app-db query returned no rows or was refused (allowlist/"
                    "read-only enforcement). Say what was asked and that no "
                    "matching records came back — do not guess counts."
                )
            except Exception as ask_err:  # noqa: BLE001 — fall through
                logger.warning(f"datasets.ask failed: {ask_err}")
        if (plan.intent or "search") == "value_trace":
            # Which OTHER cataloged documents carry these item codes?
            # The attachment-derivation CAPABILITY (2026-10-01): pure
            # evidence — the escalation policy around it is taught
            # business knowledge, never this code.
            try:
                import re as _vt_re

                from core.value_provenance import (
                    provenance_lines as _vt_lines,
                    trace_items_across_catalog as _vt_trace,
                )

                _vt_query = " ".join((plan.query or "").split())
                _vt_exclude = None
                _vt_m = _vt_re.search(
                    r"\b(?:excluding|except|besides)\s+([^,;]+?"
                    r"\.(?:xlsx|xls|csv|tsv))\b", _vt_query,
                    _vt_re.IGNORECASE)
                if _vt_m:
                    _vt_exclude = _vt_m.group(1).strip()
                _vt_items = [
                    t.strip(" ,;'") for t in _vt_re.split(
                        r"[,;/]|\band\b", _vt_query)
                    if t.strip(" ,;'")]
                _vt_items = [t for t in _vt_items if t and not t.lower(
                ).startswith(("excluding", "except"))][:8]
                if _vt_items:
                    _vt_res = await asyncio.to_thread(
                        _vt_trace, _vt_items,
                        exclude_file=_vt_exclude,
                        user_id=(context or {}).get("user_id") or user_id,
                        workspace_id=(context or {}).get("workspace_id"))
                    # STRUCTURED RECEIPT (round 39): per-item document
                    # bindings — which cataloged documents carry each traced
                    # item. The ledger reads this to record item coverage
                    # and the exact next read (item -> [documents]).
                    try:
                        _vt_meta = getattr(plan, "_result_meta", None)
                        if not isinstance(_vt_meta, dict):
                            _vt_meta = {}
                            plan._result_meta = _vt_meta
                        _vt_meta["value_trace"] = {
                            str(k)[:80]: [str(d)[:120] for d in (v or [])][:6]
                            for k, v in (_vt_res or {}).items()
                        } if isinstance(_vt_res, dict) else {}
                    except Exception:  # noqa: BLE001 — receipt is additive
                        pass
                    _vt_out = _vt_lines(_vt_res)
                    if _vt_out:
                        return _with_grounding(
                            "LIVE TOOL RESULTS (datasets.value_trace) — "
                            "which other cataloged documents carry the "
                            "requested items:\n" + "\n".join(_vt_out)
                            + "\nPresent these as evidence; a value no "
                              "document carries is body-only (its quoted "
                              "figure is the only source found).")
            except Exception as _vt_err:  # noqa: BLE001 — tool optional
                logger.warning("datasets.value_trace failed: %r", _vt_err)
        if (plan.intent or "search") == "calculate":
            # TAUGHT-PRICING CALCULATOR (round 67): the AGENT'S path to
            # the deterministic engine. COMMON EXECUTION BOUNDARY (round
            # 76): planner + derivation paths converge HERE — dedup lives
            # here, keyed by stable request/operation identity + validated
            # context + lessons fingerprint. One request = one operation.
            # REQUEST/EXECUTION identity (final owner correction
            # 2026-10-06): branch-scoped so BOTH the lane invocations and
            # the dedup/singleflight wrapper below see it — the durable
            # operation key and the completed-block cache deduplicate
            # THIS request's two dispatch arms and its retries, while a
            # NEW request (new execution) never reuses an earlier one.
            _exec_id = (context or {}).get("execution_id")

            async def _run_calc_lane() -> Optional[str]:
                import re as _calc_re
                from decimal import Decimal as _CalcD

                from core.pricing_calculation import (
                    Money as _CalcMoney,
                    PricingInputError as _CalcInputError,
                    PricingInputs as _CalcInputs,
                    SourceRef as _CalcSrc,
                    calculate_from_query as _calc_query,
                )

                _calc_q = (query or "").strip()
                if not _calc_q:
                    return None
                # WORKBOOK lane first (round 69): 'calculate price
                # for FILE.xlsx SHEET row N cell XN' — the workbook
                # defines the calculation, teaching authorizes when
                # that calculation applies, and the reconstruction
                # is dependency-complete or honestly incomplete
                # (never a partial price).
                from core.pricing_calculation import (
                    calculate_expression_from_query as _expr_query,
                    calculate_followup_from_query as _followup_query,
                    calculate_natural_from_query as _nl_query,
                    calculate_workbook_from_query as _wb_query,
                )

                _conv_id = (context or {}).get("conversation_id")
                _cv_id = (context or {}).get("canvas_id")
                _wb_block = await _wb_query(
                    _calc_q, user_id,
                    (context or {}).get("workspace_id"),
                    conversation_id=_conv_id, canvas_id=_cv_id,
                    execution_id=_exec_id)
                if _wb_block:
                    # _wb_query already grounds; _with_grounding is
                    # idempotent for grounded blocks.
                    return _wb_block if "LIVE TOOL RESULTS" in _wb_block \
                        else _with_grounding(_wb_block)
                _expr_block = await _expr_query(
                    _calc_q, user_id,
                    (context or {}).get("workspace_id"),
                    conversation_id=_conv_id, canvas_id=_cv_id,
                    execution_id=_exec_id)
                if _expr_block:
                    return _expr_block if "LIVE TOOL RESULTS" in _expr_block \
                        else _with_grounding(_expr_block)
                # NATURAL LANGUAGE (round 73): the trained
                # employee's ordinary request — the tool resolves
                # the formula and inputs or asks precisely what is
                # missing; the user supplies no calculator syntax.
                _nl_block = await _nl_query(
                    _calc_q, user_id,
                    (context or {}).get("workspace_id"),
                    conversation_id=_conv_id, canvas_id=_cv_id,
                    execution_id=_exec_id)
                if _nl_block:
                    return _nl_block if "LIVE TOOL RESULTS" in _nl_block \
                        else _with_grounding(_nl_block)
                # CONVERSATION-STATE FOLLOW-UP (release case 3): the
                # bare ANSWER to the lane's missing-input question and
                # the bare RECALCULATE imperative resolve from DURABLE
                # job state here — deterministically, not planner-
                # dependent. Explicit asks never reach this (earlier
                # lanes answered them); no prior state → None.
                _followup_block = await _followup_query(
                    _calc_q, user_id,
                    (context or {}).get("workspace_id"),
                    conversation_id=_conv_id, canvas_id=_cv_id,
                    execution_id=_exec_id)
                if _followup_block:
                    return _followup_block
                block = await _calc_query(
                    _calc_q, user_id,
                    (context or {}).get("workspace_id"))
                if block:
                    return block if "LIVE TOOL RESULTS" in block \
                        else _with_grounding(block)
                return None

            try:
                from core.pricing_calculation import (
                    PricingInputError as _CalcInputError,
                )

                _calc_q_key = (query or "").strip()
                _conv_key = (context or {}).get("conversation_id")
                _cv_key = (context or {}).get("canvas_id")
                _ws_key = (context or {}).get("workspace_id")
                _fp = _calc_lessons_fingerprint(user_id, _ws_key)
                _dkey = _calc_dedup_key(
                    user_id, _conv_key, _cv_key, _ws_key,
                    _calc_q_key, _fp, execution_id=_exec_id)
                if _dkey is not None:
                    import time as _time

                    _now = _time.monotonic()
                    _hit = _CALC_COMPLETED.get(_dkey)
                    if isinstance(_hit, dict) and _hit.get("block"):
                        if _now - float(_hit.get("at") or 0) \
                                < _CALC_COMPLETED_TTL_S:
                            logger.info(
                                "[calc-dedup] reusing completed operation "
                                "%s", _dkey)
                            return _hit["block"]
                    _inflight = _CALC_INFLIGHT.get(_dkey)
                    if _inflight is not None:
                        try:
                            _shared = await asyncio.shield(_inflight)
                            if _shared:
                                return _shared
                        except Exception:  # noqa: BLE001 — fall through
                            pass
                    _task = asyncio.ensure_future(_run_calc_lane())
                    _CALC_INFLIGHT[_dkey] = _task
                    try:
                        _out = await asyncio.shield(_task)
                    finally:
                        _CALC_INFLIGHT.pop(_dkey, None)
                    if _out:
                        _CALC_COMPLETED[_dkey] = {
                            "block": _out, "at": _time.monotonic()}
                        while len(_CALC_COMPLETED) > 64:
                            _CALC_COMPLETED.pop(
                                next(iter(_CALC_COMPLETED)))
                        # Completed blocks also carry their result_id(s);
                        # the registry already holds the records.
                        return _out
                    return None
                _out = await _run_calc_lane()
                if _out:
                    return _out
                return None
            except _CalcInputError as _calc_err:
                return _with_grounding(
                    f"LIVE TOOL RESULTS (datasets.calculate) — REJECTED: "
                    f"the typed inputs failed validation ({_calc_err}). "
                    "Do not compute a price by hand; name the missing or "
                    "invalid input instead.")
            except Exception as _calc_err:  # noqa: BLE001 — additive
                logger.warning("datasets.calculate failed: %r", _calc_err)

        if (plan.intent or "search") == "find_all":
            # Excel-style Find All: every cell containing the value, across
            # the whole catalog or one named workbook. Query shape is the
            # value alone, or "VALUE in FILE.xlsx" (parsed here, planner
            # prompt documents it).
            try:
                from core.sheet_dataset_service import (
                    find_all_occurrences_sync,
                    render_find_all_result,
                    sheet_datasets_enabled,
                )
            except ImportError as fa_err:  # noqa: F841
                return _with_grounding(
                    f"LIVE TOOL RESULTS (datasets.find_all, query='{query}'): "
                    "dataset catalog unavailable — cannot scan cells.")
            if not sheet_datasets_enabled():
                return _with_grounding(
                    f"LIVE TOOL RESULTS (datasets.find_all, query='{query}'): "
                    "no dataset catalog configured — cannot scan cells.")
            m = _FIND_ALL_SCOPE_RE.match(query or "")
            value, fname = (m.group(1), m.group(2)) if m else (query, None)
            try:
                scan = await asyncio.wait_for(
                    asyncio.to_thread(
                        find_all_occurrences_sync, value, user_id,
                        (context or {}).get("workspace_id"),
                        file_name=fname, max_matches=50,
                        deadline=time.monotonic() + 20.0),
                    timeout=25.0)
            except asyncio.TimeoutError:
                return _with_grounding(
                    f"LIVE TOOL RESULTS (datasets.find_all, value='{value}'): "
                    "scan timed out — no result; do not conclude the value "
                    "is absent.")
            return _with_grounding(render_find_all_result(scan))
        block = await _datasets_named_file_block(
            user_id, query, context, plan=plan,
            llm_service=llm_service)
        if block is None:
            _named_scope = (
                (getattr(plan, "_result_meta", {}) or {})
                .get("named_file_scope") or {}
            )
            if _named_scope.get("reader") in (
                    "documents", "mixed", "unknown"):
                return _with_grounding(
                    "LIVE TOOL RESULTS (datasets.named-file) — the named "
                    "source is a document/mixed request, so the dataset "
                    "catalog was NOT searched. Do not substitute workbook "
                    "rows for it; use the document capability."
                )
            block = await _datasets_search_block(
                user_id, query, context, plan=plan)
        if block:
            # RECEIPT GUARANTEE (round 40 reviewer correction 2): every
            # datasets return carries a structured receipt. The named-file
            # paths that produce prose without storage_read meta are
            # marked explicitly — the ledger must never mistake an
            # unexplained text block for evidence, and partial/error
            # reads stay visible as such.
            try:
                _meta = getattr(plan, "_result_meta", None)
                if not isinstance(_meta, dict) or not any(
                        k in _meta for k in ("storage_read", "file_read",
                                             "structured_result",
                                             "datasets_search")):
                    if not isinstance(_meta, dict):
                        _meta = {}
                        plan._result_meta = _meta
                    _meta["datasets_prose_only"] = {
                        "query": str(query)[:200],
                        "note": ("block returned without a structured "
                                 "receipt — coverage unknown, not "
                                 "established"),
                    }
            except Exception:  # noqa: BLE001 — receipt is additive
                pass
            return block
        return _with_grounding(
            f"LIVE TOOL RESULTS (datasets.search, query='{query}'): "
            "no dataset catalog available."
        )

    # Documents (knowledge VFS): open the COMPLETE stored message behind a
    # 'full: knowledge/conversations/<id>' citation, or regex-search EVERY
    # stored message/file. The excerpt lanes above find the thread; this
    # lane is how the agent READS past the excerpt (long quoted threads run
    # to 79k chars — live 2026-09-13 the grounding rule promised
    # documents.cat with no planner lane to run it).
    if service == "documents":
        return await _documents_vfs_block(plan, user_id, context)

    # Outlook: dedicated service with per-user token handling. Graph $search
    # OR-ranks multi-word queries, so a rare surname gets buried under common
    # words ("Mark" → "Pavement Markings") — search each term separately and
    # merge, ranking hits that match more terms first, then by recency.
    if service == "outlook":
        try:
            from integrations.outlook_service import (
                outlook_service,
                sanitize_graph_kql,
            )

            read_mode = (plan.intent or "search") == "read"
            tool_label = "outlook.read_emails" if read_mode else "outlook.search_emails"
            body_cap = _OUTLOOK_READ_BODY_CAP if read_mode else _OUTLOOK_SEARCH_BODY_CAP

            # intent=read with Graph message id(s) in the query fetches them
            # DIRECTLY: an id is not searchable text (the per-term search
            # below would 400 or empty the result set on it). Multiple ids
            # are fetched in bounded waves with per-ID outcomes, so a partial
            # failure names exactly which messages need a retry.
            _query_ids = _extract_mail_ids(query) if read_mode else []
            if _query_ids:
                outcomes = await _outlook_read_by_ids(
                    user_id, _query_ids, _OUTLOOK_DIRECT_READ_BODY_CAP,
                    budget_seconds=20.0, context=context,
                )
                lines: List[str] = []
                meta_outcomes: List[Dict[str, Any]] = []
                meta_observations: List[Dict[str, Any]] = []
                observation_context = {**(context or {}), "query": query}
                for eid in _query_ids:
                    res = outcomes.get(eid) or {
                        "outcome": "not_attempted", "text": "",
                        "detail": "not scheduled"}
                    outcome = res["outcome"]
                    meta_outcomes.append({"id": eid, "outcome": outcome})
                    short_id = eid[:24] + "…"
                    if outcome in ("full", "excerpt"):
                        mark = ("FULL BODY" if outcome == "full"
                                else "FULL BODY (EXCERPT — middle elided)")
                        lines.append(
                            f"- READ OK ({mark}) | message_id: {eid}\n{res['text']}")
                        meta_observations.extend(outlook_source_observations(
                            res.get("email") or {"id": eid},
                            {
                                "text": res.get("text") or "",
                                "truncated": outcome == "excerpt",
                            },
                            observation_context,
                        ))
                    elif outcome == "failed":
                        lines.append(
                            f"- READ FAILED | message_id: {short_id}… — "
                            f"{res.get('detail') or 'not retrievable'}")
                    elif outcome == "rejected":
                        lines.append(
                            f"- READ REJECTED | {short_id} — {res.get('detail')}")
                    elif outcome == "timed_out":
                        lines.append(
                            f"- READ TIMED OUT | message_id: {short_id} — the "
                            "fetch started but did not finish; plan outlook "
                            "read again with this id to retry")
                    else:
                        lines.append(
                            f"- READ NOT ATTEMPTED | message_id: {short_id} — "
                            f"{res.get('detail') or 'budget exhausted'}")
                plan._result_meta["read_outcomes"] = meta_outcomes
                if meta_observations:
                    plan._result_meta["source_observations"] = list({
                        item.get("observation_id"): item
                        for item in meta_observations
                        if isinstance(item, dict) and item.get("observation_id")
                    }.values())
                _ok = sum(
                    1 for m in meta_outcomes if m["outcome"] in ("full", "excerpt"))
                return _with_grounding(
                    f"LIVE TOOL RESULTS (outlook.read_emails, query='{query[:60]}') — "
                    f"direct reads: {_ok}/{len(_query_ids)} retrieved; use the "
                    "bodies to answer:\n" + "\n".join(lines)
                )

            original_message = (context or {}).get("message")
            exact_subject = None
            exact_subjects = []
            exact_subject_requested = False
            if isinstance(original_message, str):
                subjects = re.findall(
                    r'\bexact\s+subject(?:\s+line)?\s*[:=]?\s*(?:"([^"\r\n]+)"|“([^”\r\n]+)”)',
                    original_message, re.IGNORECASE,
                )
                exact_subjects = [
                    next(part for part in subject if part).strip()
                    for subject in subjects
                ]
                exact_subjects = [subject for subject in exact_subjects if subject]
                if len(exact_subjects) == 1:
                    exact_subject = exact_subjects[0]
                unknown_subject_declarations = tuple(re.finditer(
                    r"""
                    (?:^|[.!?;\n])\s*(?:the\s+)?\bexact\s+subject
                    (?:\s+line)?\b\s+(?:(?:is|was)\s+)?
                    (?:unknown|unclear|unspecified|not\s+(?:known|specified|provided))\b
                    (?=\s*(?:[;:.!?\n—–]|-\s|\Z|
                        ,?\s*\b(?:and|but|so|yet|or|nor)\b))
                    """,
                    original_message,
                    re.IGNORECASE | re.VERBOSE,
                ))
                exact_subject_requested = any(
                    not re.search(
                        r"\b(?:not|never|no|without|cannot|can['’]?t|"
                        r"don['’]?t|doesn['’]?t|didn['’]?t)\b"
                        r"(?:\s+(?:use|using|match|matching|search|searching|"
                        r"want|need|require|apply|know|determine|identify))?"
                        r"(?:\s+(?:by|for|with|on))?"
                        r"(?:\s+(?:the|a|an|any))?\s*$",
                        original_message[:match.start()],
                        re.IGNORECASE,
                    )
                    and not any(
                        declaration.start() <= match.start() < declaration.end()
                        for declaration in unknown_subject_declarations
                    )
                    for match in re.finditer(
                        r'\bexact\s+subject(?:\s+(?:line|equality|match|matching))?\b',
                        original_message,
                        re.IGNORECASE,
                    )
                )

            if len(exact_subjects) > 1:
                return _with_grounding(
                    "Your request contains multiple quoted exact subjects, so I did not search. "
                    "Please provide exactly one exact subject in quotes so I know which "
                    "subject to match."
                )
            if exact_subject_requested and not exact_subject:
                return _with_grounding(
                    "You requested exact subject equality, but no quoted exact subject was provided. "
                    "To avoid running a broad search, please provide the exact subject in quotes "
                    '(for example: exact subject "Fixture 27").'
                )

            tokens = [
                t.strip('"$€£¥₹₩₽₺%,;:()') for t in query.split()
                if len(t.strip('"$€£¥₹₩₽₺%,;:()')) >= 2
            ][:3] or [query]

            # ITEM-CODE TOKENS (2026-10-03, the taught-employee job): the
            # outcome-resolved codes ride the query TAIL ("... search for:
            # GSL24-16, SLE16-8") — past the first-3 cut — and they are the
            # SELECTIVE terms (a hyphenated model code matches one thread;
            # the prose words match hundreds). Identifier-shaped tokens
            # (letters AND digits, any domain's code convention) join the
            # per-term pool so the search covers what the user is actually
            # asking about.
            for _t in query.split():
                _tc = _t.strip('"$€£¥₹₩₽₺%,;:()')
                if len(_tc) < 4 or _tc in tokens:
                    continue
                if re.search(r"[A-Za-z]", _tc) and re.search(r"\d", _tc):
                    tokens.append(_tc)
                    if len(tokens) >= 6:
                        break

            async def _collect() -> Dict[str, Dict[str, Any]]:
                """Every live-search form, merged into one ranking pool.
                A closure so the search-miss → on-demand-ingest fallback
                below can re-run the whole collection after pulling new
                mail into memory (ingested copies surface through the
                store leg, fresh Graph state through these legs)."""
                merged: Dict[str, Dict[str, Any]] = {}
                for term in tokens:
                    # Sanitize before the first call: an email address term
                    # ("jschulz@blumetric.ca Jason response") 400s in Graph KQL
                    # as-is, and that 400 used to silently empty the search —
                    # the rare, selective term was exactly the one that failed.
                    kql_term = sanitize_graph_kql(term)
                    if not kql_term:
                        continue
                    try:
                        emails = await outlook_service.search_emails(
                            user_id=user_id, query=kql_term, max_results=10, quote=False
                        )
                    except Exception as term_err:
                        logger.warning(f"outlook term search failed ({term}): {term_err}")
                        continue
                    # Longer terms are rarer: a hit matching "Kellam" (6 chars)
                    # is far more meaningful than one matching "Mark" (4) via
                    # "Markings". Score = sum of matched-term lengths.
                    weight = len(term)
                    for e in emails or []:
                        eid = e.get("id")
                        if not eid:
                            continue
                        entry = merged.setdefault(eid, {"email": e, "score": 0, "received": ""})
                        entry["score"] += weight
                        received = str(e.get("received_date_time") or "")
                        if received > entry["received"]:
                            entry["received"] = received

                # FIGURE PHRASES + SENDER SCOPE (live 2026-09-12, Seguin
                # vendor-cost miss): per-term shredding destroys the only
                # distinctive evidence — "$5,350.00" as one quoted phrase
                # matches the vendor's quote email where every single-term
                # form misses or drowns — and a named sender address scopes
                # the mailbox to their thread ('from:' clauses work in Graph
                # KQL even though a bare '@' term 400s). Both legs merge into
                # the same ranking; sender-scoped hits outrank free-text noise.
                async def _merge_hits(hit_list, boost: int) -> None:
                    for e in hit_list or []:
                        eid = e.get("id")
                        if not eid:
                            continue
                        entry = merged.setdefault(eid, {"email": e, "score": 0, "received": ""})
                        entry["score"] += boost
                        received = str(e.get("received_date_time") or "")
                        if received > entry["received"]:
                            entry["received"] = received

                for phrase in _distinctive_figure_phrases(query):
                    try:
                        phrase_emails = await outlook_service.search_emails(
                            user_id=user_id, query=phrase, max_results=15, quote=True
                        )
                    except Exception as phrase_err:
                        logger.warning(f"outlook phrase search failed ({phrase}): {phrase_err}")
                        continue
                    # Boost cap: rank by DISTINCTIVENESS, not raw length — a
                    # junk 13-char capture used to outrank genuine term hits.
                    await _merge_hits(
                        phrase_emails, boost=min(len(phrase), _PHRASE_BOOST_CAP)
                    )
                _addr_in_query = _ADDR_IN_QUERY_RE.search(query)
                if _addr_in_query:
                    _addr = _addr_in_query.group(0)
                    _rest = " ".join(
                        t for t in query.replace(_addr, " ").split() if len(t) >= 2
                    )[:200]
                    try:
                        scoped_emails = await outlook_service.search_emails(
                            user_id=user_id,
                            query=_rest,
                            max_results=25,
                            quote=False,
                            sender=_addr,
                        )
                    except Exception as scoped_err:
                        logger.warning(f"outlook sender-scoped search failed ({_addr}): {scoped_err}")
                        scoped_emails = []
                    await _merge_hits(scoped_emails, boost=40)
                return merged

            def _rank(entry: Dict[str, Any]):
                # Multi-term matches first, then newest — stable and cheap.
                return (-entry["score"], entry["received"], )

            exact_receipt: Optional[Dict[str, Any]] = None
            if exact_subject is None:
                merged = await _collect()
                ranked = sorted(merged.values(), key=_rank)
                emails = [x["email"] for x in ranked[:8]]
            else:
                try:
                    exact_result = (
                        await outlook_service.search_emails_by_exact_subject_result(
                            user_id, exact_subject,
                        )
                    )
                except Exception:  # noqa: BLE001 — receipt stays honest
                    logger.warning(
                        "exact subject lookup failed (%r)", exact_subject
                    )
                    exact_result = None
                if not isinstance(exact_result, dict):
                    exact_result = {
                        "status": "unavailable",
                        "emails": [],
                        "match_count": None,
                        "complete": False,
                        "reason": "provider_failure",
                    }
                raw_exact_emails = exact_result.get("emails")
                emails = (
                    [e for e in raw_exact_emails if isinstance(e, dict)]
                    if isinstance(raw_exact_emails, list) else []
                )
                provider_status = str(
                    exact_result.get("status") or "unavailable")
                raw_match_count = exact_result.get("match_count")
                provider_count_valid = (
                    isinstance(raw_match_count, int)
                    and not isinstance(raw_match_count, bool)
                    and raw_match_count >= 0
                )
                provider_complete = (
                    provider_status == "ok"
                    and exact_result.get("complete") is True
                    and exact_result.get("coverage") == "complete"
                    and provider_count_valid
                    and raw_match_count == len(emails)
                )
                shown_count = min(len(emails), 6)
                omitted_count = len(emails) - shown_count
                exact_complete = provider_complete and omitted_count == 0
                exact_reason = None
                if not exact_complete:
                    exact_reason = str(exact_result.get("reason") or "")
                    if not exact_reason:
                        exact_reason = (
                            "matching_rows_omitted"
                            if provider_complete and omitted_count
                            else "incomplete"
                        )
                exact_receipt = {
                    "type": "outlook_exact_subject",
                    "subject": exact_subject,
                    "status": provider_status,
                    "match_count": (
                        raw_match_count if provider_count_valid
                        else (len(emails) if provider_status == "ok" else None)
                    ),
                    "shown_count": shown_count,
                    "omitted_count": omitted_count,
                    "complete": exact_complete,
                    "coverage": "complete" if exact_complete else "partial",
                    "reason": exact_reason,
                }
                if not emails:
                    if provider_status != "ok":
                        status = "exact subject lookup unavailable"
                    elif exact_complete:
                        status = "no exact subject match"
                    else:
                        status = (
                            "exact subject search incomplete — "
                            f"{exact_reason or 'incomplete provider page'}; "
                            "absence is not established"
                        )
                    block = _with_grounding(
                        f"LIVE TOOL RESULTS ({tool_label}): {status}.")
                    plan._result_meta["outlook_exact_subject"] = exact_receipt
                    return block

            # FULL BODIES for the top hits: Graph $search omits the body
            # entirely (bodyPreview is only the first 255 chars), so quoted
            # and forwarded thread content under that window never reached
            # the model (live 2026-09-09: Roman Yershov's machine listing
            # sat under the signature of the Sep 8 "Fw: Used Equipment
            # sell" forward; the agent answered from previews). read intent
            # hydrates more hits with larger caps.
            full_bodies = await _outlook_full_bodies(
                user_id, emails,
                _OUTLOOK_READ_HYDRATE if read_mode else _OUTLOOK_SEARCH_HYDRATE,
                body_cap,
            )
            logger.info(
                f"outlook leg: hydrated {len(full_bodies)} full bodies "
                f"(intent={plan.intent}, {len(emails)} graph hits)"
            )

            # DETERMINISTIC FIRST: ranked ingested-copy lookup — shared with
            # the universal communication path (gmail/slack/telegram/…).
            store_lines = (
                await _ingested_mailbox_lines(user_id, query, context)
                if exact_subject is None else []
            )

            ingest_note = ""
            if not emails and not store_lines:
                # SEARCH-MISS → ON-DEMAND INGEST (live 2026-09-11: the agent
                # answered "no such email — forward it to me" while the
                # message sat in the mailbox): one governed pull of the
                # query's targets into memory, then a single re-search.
                # Gate-respecting (kill switch / autonomy approval return a
                # note, never a write), bounded to ONE attempt per turn
                # (state flag — see _ingest_already_attempted), and run
                # under an INTERNAL time budget smaller than the lane
                # budgets so a slow pull degrades to this miss path with an
                # honest note instead of a caller timeout that discards the
                # evidence block after the write landed.
                if not _ingest_already_attempted(context):
                    _mark_ingest_attempted(context)
                    _progress: Dict[str, Any] = {}
                    ing_core: Optional[Dict[str, Any]] = None
                    try:
                        ing_core = await asyncio.wait_for(
                            _mailbox_ingest_core(
                                "outlook", user_id, query, context,
                                progress=_progress,
                                skip_provider_query=False,
                            ),
                            timeout=_INGEST_FALLBACK_BUDGET_SECONDS,
                        )
                    except asyncio.TimeoutError:
                        logger.warning(
                            "outlook ingest fallback exceeded its internal "
                            f"budget of {_INGEST_FALLBACK_BUDGET_SECONDS}s — "
                            "degrading to the miss path with a note"
                        )
                    except Exception as ing_err:  # noqa: BLE001 — fallback must not break the leg
                        logger.warning(f"outlook ingest fallback failed: {ing_err}")
                        ing_core = {"blocked": None, "lines": [], "ingested_count": 0}
                    if ing_core is None:
                        # Budget expired mid-pull: pre-fallback miss path +
                        # the honest note about what landed (never a silent
                        # write).
                        ingest_note = _ingest_timeout_note(_progress)
                    elif ing_core["blocked"] == _INGEST_DISABLED_REASON:
                        pass
                    elif ing_core["blocked"]:
                        ingest_note = (
                            f"\n(on-demand mailbox pull available but needs owner "
                            f"approval — {ing_core['blocked']})"
                        )
                    elif ing_core["ingested_count"]:
                        ingest_note = (
                            "\n\nON-DEMAND PULL: the mailbox search missed, so "
                            f"{ing_core['ingested_count']} message(s) were pulled "
                            "from the connected mailbox into memory and the search "
                            "re-ran:\n" + "\n".join(ing_core["lines"])
                        )
                        merged = await _collect()
                        ranked = sorted(merged.values(), key=_rank)
                        emails = [x["email"] for x in ranked[:8]]
                        full_bodies = await _outlook_full_bodies(
                            user_id, emails,
                            _OUTLOOK_READ_HYDRATE if read_mode else _OUTLOOK_SEARCH_HYDRATE,
                            body_cap,
                        )
                        store_lines = await _ingested_mailbox_lines(user_id, query, context)
                    else:
                        ingest_note = (
                            "\n\nON-DEMAND PULL ran but found no candidate "
                            "message to ingest"
                            if not ing_core["lines"] else
                            "\n\nON-DEMAND PULL ran with no candidate "
                            "message to ingest"
                        )

            source_observations: List[Dict[str, Any]] = []
            observation_context = {**(context or {}), "query": query}
            for email in emails:
                body = full_bodies.get(email.get("id")) or {}
                source_observations.extend(outlook_source_observations(
                    email, body, observation_context
                ))
            if source_observations:
                plan._result_meta["source_observations"] = list({
                    item.get("observation_id"): item
                    for item in source_observations
                    if isinstance(item, dict) and item.get("observation_id")
                }.values())

            if not emails and not store_lines:
                # A mailbox miss is not the whole story: the question may be
                # about DOCUMENT content that was misrouted here (live
                # 2026-09-03: "check consolidated price list file … find the
                # row" fell back to outlook, Graph 400'd on the model number,
                # and the verify panel then stripped the row claims as
                # ungrounded). Full ingested-workspace search instead of a
                # dead end — the [document: …] source labels keep the model
                # from presenting those hits as mail.
                mem_block = await _memory_search_block(user_id, query, context)
                if mem_block:
                    return (
                        f"LIVE TOOL RESULTS ({tool_label}, query='{query}'): "
                        f"no matching messages in the mailbox. "
                        f"Ingested-workspace matches:\n{mem_block}{ingest_note}"
                    )
                return _with_grounding(
                    f"LIVE TOOL RESULTS ({tool_label}, query='{query}'): "
                    "no matching messages in the mailbox or ingested memory."
                    f"{ingest_note}"
                )
            # Deterministic thread-member lines LEAD the block: for an
            # address query, Graph's relevance ranking fills its slots with
            # unrelated recent mail (live 2026-09-06: Zoho lead forms for a
            # different customer), and the reply model anchors on the first
            # lines it reads — run 1 echoed that junk and declared the
            # thread nonexistent while the real messages sat further down.
            def _graph_line(e: Dict[str, Any]) -> str:
                frm = (
                    ((e.get("from_field") or {}).get("emailAddress") or {}).get("address")
                    or "?"
                )
                eid = e.get("id")
                head = (
                    f"- From: {frm} | {str(e.get('subject') or '(no subject)')[:120]} | "
                    f"received: {str(e.get('received_date_time'))[:19]}"
                )
                if exact_subject is not None:
                    _web_link = _outlook_verified_web_link(e)
                    if _web_link:
                        head += f" | source: {_web_link}"
                meta = full_bodies.get(eid) or {}
                text = meta.get("text")
                if text:
                    # Truncation is RENDERED, never papered over: an excerpt
                    # says so (the guardrail — lineage/relevance never
                    # upgrades completeness).
                    mark = ":" if not meta.get("truncated") else (
                        " (EXCERPT — middle elided):")
                    return (head + f" | FULL BODY{mark}\n" + text
                            + f"\n(message_id: {eid})")
                # Not read in full: keep the Graph preview (≤255 chars) so
                # the line still says something, and label the EXACT id so a
                # follow-up can read THIS message directly (structured
                # handles travel via plan result metadata; the label here is
                # for the reply model and the user).
                return head + (
                    f" | preview: {str(e.get('body_preview') or '')[:200]}"
                    f" | message_id: {eid}")

            # EXACT-FIGURE pointer: the deterministic store lines match the
            # query's amount verbatim (with MATCH windows and '--- Attachments
            # ---' lists), but they sit ABOVE several thousand chars of Graph
            # full bodies whose elision markers read like truncation — a
            # flash-tier reply model answered "the figure isn't visible in the
            # truncated results" while the figure led the block (live
            # 2026-09-13). Name the lines so no reader misses them.
            _fig_note = ""
            _fig_ph = _distinctive_figure_phrases(query)
            if _fig_ph and store_lines:
                _fig_note = (
                    "EXACT-FIGURE MATCHES (deterministic, verbatim in the stored "
                    f"copies — quote the amount and any '--- Attachments ---' "
                    f"names from these [ingested mailbox] lines, not from "
                    f"truncated live previews): {'; '.join(_fig_ph)}\n"
                )
            listing = _fig_note + "\n".join(store_lines)
            graph_listing = "\n".join(_graph_line(e) for e in emails[:6])
            if graph_listing:
                listing = (listing + "\n" if listing else "") + graph_listing

            # AUTO-READ (2026-10-04, thread-depth directive): preview-only
            # and excerpt-truncated hits used to cost a SECOND turn ("plan
            # outlook again with intent=read and that message_id") — and the
            # follow-up often never happened, leaving quoted-thread pricing
            # unretrieved. The search now chains bounded full-body reads for
            # its own top truncation-affected hits: same machinery as the
            # read path (per-id outcomes, honest elision markers), capped at
            # 2 hits × the read body cap. depth of the thread stops being
            # the agent's problem: the bodies arrive with the search.
            try:
                _auto_ids = [
                    e.get("id") for e in emails[:3]
                    if e.get("id") and (
                        e.get("id") not in full_bodies
                        or (full_bodies.get(e.get("id")) or {}).get(
                            "truncated"))
                ][:2]
                if _auto_ids:
                    _auto = await _outlook_read_by_ids(
                        user_id, _auto_ids, _OUTLOOK_READ_BODY_CAP,
                        budget_seconds=20.0, context=context,
                    )
                    _auto_lines: List[str] = []
                    _auto_outcomes: List[Dict[str, Any]] = []
                    for _aid in _auto_ids:
                        _res = _auto.get(_aid) or {}
                        _outcome = _res.get("outcome")
                        if _outcome in ("full", "excerpt"):
                            full_bodies[_aid] = {
                                "text": _res.get("text") or "",
                                "truncated": _outcome == "excerpt",
                            }
                            _mark = ("FULL BODY" if _outcome == "full"
                                     else "FULL BODY (EXCERPT — middle elided)")
                            _auto_lines.append(
                                f"- AUTO-READ OK ({_mark}) | "
                                f"message_id: {_aid}\n{_res.get('text') or ''}")
                            _auto_outcomes.append(
                                {"id": _aid, "outcome": _outcome})
                        else:
                            _auto_lines.append(
                                f"- AUTO-READ FAILED | {_aid[:24]}… — "
                                f"{_res.get('detail') or _outcome}")
                    if _auto_lines:
                        listing += (
                            "\nAUTO-READ (full thread content pulled for the "
                            "truncated/preview-only hits — quoted and "
                            "forwarded messages included; use these bodies, "
                            "not the previews above):\n"
                            + "\n".join(_auto_lines))
                        if _auto_outcomes:
                            plan._result_meta.setdefault(
                                "read_outcomes", []).extend(_auto_outcomes)
            except Exception as _auto_err:  # noqa: BLE001 — additive depth
                logger.debug(f"search auto-read skipped: {_auto_err}")
            # HONEST COMPLETION STATE (2026-09-22): rendered hits without a
            # full body are NOT read. Structured handles travel via plan
            # result metadata (never parsed back out of this prose — bodies
            # can contain "message_id:" text); the labels here let the reply
            # model offer the reads and the user act on them.
            _unread_mail = [
                {"id": e.get("id"), "subject": str(e.get("subject") or "")[:120],
                 "origin_query": query}
                for e in emails[:6] if e.get("id") and e.get("id") not in full_bodies
            ]
            if _unread_mail:
                listing += (
                    f"\n({len(_unread_mail)} of the retrieved candidates are "
                    "NOT read in full — preview-only above. Do NOT claim you "
                    "reviewed every message. Read any of them in full by "
                    "planning outlook again with intent=read and that "
                    "message's `message_id:` in the query.)"
                )
            _has_excerpt = any(
                (full_bodies.get(e.get("id")) or {}).get("truncated")
                for e in emails[:6])
            if _has_excerpt:
                listing += (
                    "\n(EXCERPT bodies above are truncated. The omitted "
                    "middle IS retrievable: plan outlook ingest with that "
                    "message's message_id to store the COMPLETE thread in "
                    "memory, then documents.read its knowledge/conversations "
                    "path with start_line=/max_lines= for the missing "
                    "section.)"
                )
            if _unread_mail:
                plan._result_meta["unread_mail"] = _unread_mail
            # SEARCHED THREADS (2026-09-23): descriptors for the threads the
            # query surfaced — persisted so LATER turns' planner prompt can
            # name the exact address+subject (a flash planner composing a
            # query from lineage alone searched generic terms and missed the
            # thread the conversation had already found).
            plan._result_meta["searched_threads"] = [
                {"address": (e.get("from_field") or {}).get(
                    "emailAddress", {}).get("address", ""),
                 "subject": str(e.get("subject") or "")[:120],
                 "origin_query": query}
                for e in emails[:6]
                if (e.get("from_field") or {}).get("emailAddress", {}).get(
                    "address", "")
            ]
            # Hydrated hits were READ this turn (full or excerpt): record the
            # outcome so the durable handle store flips them out of pending —
            # otherwise a message read via a later search's hydration stays
            # advertised as unread forever.
            _read_now = [
                {"id": eid, "outcome": "excerpt" if meta.get("truncated")
                 else "full"}
                for e in emails[:6]
                if (eid := e.get("id")) and (meta := full_bodies.get(eid))
            ]
            if _read_now:
                plan._result_meta["read_outcomes"] = _read_now
            listing += ingest_note
            if exact_subject is None:
                receipt = f"query='{query}'"
            elif exact_receipt and exact_receipt.get("complete") is True:
                receipt = (
                    f"exact subject equality, subject={exact_subject!r}, "
                    f"matches={len(emails)}"
                )
            else:
                _exact_reason = (
                    (exact_receipt or {}).get("reason") or "incomplete"
                )
                receipt = (
                    f"exact subject equality, subject={exact_subject!r}, "
                    f"matches={len(emails)}, incomplete ({_exact_reason}) — "
                    "this is not all matches"
                )
            if read_mode:
                block = _with_grounding(
                    f"LIVE TOOL RESULTS (outlook.read_emails, {receipt}) — "
                    f"FULL message bodies (quoted/forwarded thread content "
                    f"included); use these to answer:\n{listing}"
                )
                if exact_receipt is not None:
                    plan._result_meta["outlook_exact_subject"] = exact_receipt
                return block
            # Styled-draft base: the newest ingested message for this
            # participant carries its original markup (metadata.html_body);
            # when the store has none, the top live hit's Graph HTML body
            # stands in. Without this the model only ever sees a 200-char
            # text preview and CANNOT honor "draft a new email that looks
            # like that message".
            styled_section = _styled_base_section(
                _latest_styled_ingested(
                    user_id, _candidate_addresses(user_id, query, context)
                ) if exact_subject is None else None
            ) or _styled_base_section(_graph_styled_fallback(emails))
            block = _with_grounding(
                f"LIVE TOOL RESULTS (outlook.search_emails, {receipt}) — "
                f"use these to answer:\n{listing}"
                f"{styled_section}"
            )
            if exact_receipt is not None:
                plan._result_meta["outlook_exact_subject"] = exact_receipt
            return block
        except Exception as e:
            logger.warning(f"outlook tool execution failed: {e}")
            return None

    # Everything else: the universal integration service (44 integrations,
    # governance + circuit breaker + masking inside). Two live paths:
    #   1. explicit intent->action mappings (_INTENT_ACTIONS) run through
    #      execute() — per-service handlers (zoho_inventory.search_items,
    #      slack search_messages, storage search/read, ...);
    #   2. plain "search" intents for services with a family search
    #      implementation route through the search() router — the same
    #      mechanism MCP/entity search already uses.
    # Everything else dead-ends HONESTLY ("has no live implementation").
    # A success-without-data envelope here is what let the model claim it
    # had searched an integration that was never called (live 2026-09-03:
    # "searched Zoho Inventory, no live stock records" while the machine
    # sat in stock).
    try:
        from integrations.universal_integration_service import (
            UniversalIntegrationService,
            SEARCHABLE_SERVICES,
        )

        # Query AUTHORSHIP is an LLM job too (same principle as routing):
        # the planner's query inherits the current message's wording and
        # drops identifiers that live in earlier turns or the open canvas —
        # a read excerpt then anchors on boilerplate and the row stays
        # invisible (live 2026-09-04: three consecutive turns). The rewrite
        # fires only when the draft carries no identifier token — a COST
        # gate, not a routing decision: when it skips, the planner's query
        # already names the code, so there is nothing for the rewrite to
        # fix and the storage leg stays race-competitive with the canvas
        # co-editor's shorter edit path. On failure the draft passes
        # through and the ingested-copy supplements below still carry the
        # answer.
        if service in _STORAGE_SERVICES:
            if not _product_tokens(query):
                query = await _rewrite_storage_query(
                    llm_service, query, plan.intent or "search", context)
            # Precision net AFTER the rewrite: small planner models still
            # drop the identifier sometimes (live 2026-09-04: the rewrite
            # returned the draft unchanged with the code sitting in
            # history). Appending ≤2 context identifier tokens is not a
            # routing decision — it only adds search terms, so the exact-
            # copy scan can find the row however the models behave.
            extra = _context_identifier_net(context or {}, query)
            if extra:
                logger.info(f"storage query identifier net: {extra!r}")
                query = f"{query} {' '.join(extra)}".strip()
        elif service in _ITEM_SEARCH_SERVICES and not _product_tokens(query):
            # Same net for live item searches: the API matches whole name
            # tokens, so the draft must carry the model code, not a generic
            # noun. ZohoInventoryService.search_items retries the enriched
            # query per token, so appending (not replacing) is safe here.
            # skip_pathlike: a URL path is not a catalog code, and appended
            # it pushed the Zoho search_text past its 100-char cap — the
            # 400-aborted lookup of 2026-09-13 (canvas a1a13834).
            extra = _context_identifier_net(
                context or {}, query, skip_pathlike=True)
            if extra:
                logger.info(f"item-search query identifier net: {extra!r}")
                query = f"{query} {' '.join(extra)}".strip()

        intent_map = _INTENT_ACTIONS.get(service, _INTENT_ACTIONS["default"])
        action = intent_map.get(plan.intent or "search", "search")
        svc = UniversalIntegrationService(workspace_id="default")
        if (
            (plan.intent or "search") == "search"
            and action == "search"
            and service in SEARCHABLE_SERVICES
        ):
            _search_ctx = {
                "user_id": user_id,
                "workspace_id": "default",
                "tenant_id": tenant_id,
                # The acting agent — tool-error signals attach to its
                # running execution so episodes see them.
                "agent_id": (context or {}).get("agent_id"),
            }

            async def _run_call():
                return await svc.search(service, query, context=dict(_search_ctx))
        else:
            _search_ctx = {
                "user_id": user_id,
                "workspace_id": "default",
                "tenant_id": tenant_id,
                "agent_id": (context or {}).get("agent_id"),
                # The read leg's dataset fast path probes the conversation's
                # own identifier codes ('WG-350DSAV' sat in earlier turns)
                # — harness-side, where the reply model's no-tool-calling
                # contract is never violated.
                "history_texts": [
                    str(h.get("message") or "")[:500]
                    for h in ((context or {}).get("history") or [])
                    if isinstance(h, dict) and h.get("message")
                ][-6:],
                "message": (context or {}).get("message") or query,
                "history": (context or {}).get("history") or [],
                "canvas": (context or {}).get("canvas"),
                "requested_targets": (context or {}).get("requested_targets"),
                "llm_service": llm_service,
            }

            async def _run_call():
                return await svc.execute(
                    service, action, {"query": query, "limit": 8},
                    context=dict(_search_ctx),
                )
        result = await _run_call()
        data = result.get("data") if isinstance(result, dict) else None

        # STORAGE-READ IDENTITY + COMPLETION (2026-09-23): a storage read
        # resolves a concrete file — record WHICH file (service, resource
        # id, name) and whether the read COMPLETED (content extracted) or
        # merely found/failed (found-but-download-failed, no-text, search
        # miss). The chat layer needs both to keep a pending file task
        # alive across turns: identity and completion are separate facts.
        try:
            if (
                result.get("status") == "success"
                and isinstance(data, dict)
                and (
                    data.get("file_id")
                    or data.get("resource_id")
                    or data.get("file_name")
                )
            ):
                _meta = getattr(plan, "_result_meta", None)
                if not isinstance(_meta, dict):
                    _meta = {}
                    plan._result_meta = _meta
                _meta["storage_read"] = {
                    "service": service,
                    "file_id": data.get("file_id"),
                    "resource_id": data.get("resource_id") or data.get("file_id"),
                    "file_name": data.get("file_name"),
                    "identity_verified": bool(data.get("identity_verified")),
                    "source_metadata": data.get("source_metadata") or {},
                    "evidence_kind": data.get("evidence_kind"),
                    "content_hash": data.get("content_hash"),
                    "ingested_at": data.get("ingested_at"),
                    "source_modified_at": data.get("source_modified_at"),
                    "rendered_answer": data.get("rendered_answer"),
                    "served": bool(data.get("served", data.get("found"))),
                    "read_completed": bool(data.get("read_completed", False)),
                    "coverage_complete": bool(data.get("coverage_complete", False)),
                    "workbook_read": data.get("workbook_read"),
                    "content_sha256": data.get("content_sha256"),
                    "completed": bool(
                        data.get("read_completed")
                        and data.get("served", data.get("found"))
                    ),
                    "note": data.get("message"),
                    "dataset_sheet": (data.get("dataset") or {}).get(
                        "sheet"),
                }
        except Exception:  # noqa: BLE001 — meta is best-effort
            pass

        # SEARCH-MISS → ON-DEMAND INGEST (generalized from the outlook leg,
        # live 2026-09-11 Seguin incident): an EMPTY live search is exactly
        # when the content may exist upstream but not be in memory yet —
        # pull it (governed: kill switch + autonomy gate, one attempt,
        # idempotent) and re-run the same call once before any dead end.
        ingest_note = ""
        if (
            result.get("status") == "success"
            and not data
            and (plan.intent or "search") == "search"
            and service not in _INGEST_EXCLUDED_SERVICES
        ):
            # Same one-attempt-per-turn state flag and INTERNAL budget as
            # the outlook leg (P1-1/P3-13): a slow pull degrades to this
            # miss path with an honest note, never a caller timeout.
            if not _ingest_already_attempted(context):
                _mark_ingest_attempted(context)
                _progress: Dict[str, Any] = {}
                ing_core: Optional[Dict[str, Any]] = None
                try:
                    if service in _MAILBOX_SERVICES:
                        ing_core = await asyncio.wait_for(
                            _mailbox_ingest_core(
                                service, user_id, query, context,
                                progress=_progress,
                                skip_provider_query=True,
                            ),
                            timeout=_INGEST_FALLBACK_BUDGET_SECONDS,
                        )
                    else:
                        ing_core = await asyncio.wait_for(
                            _integration_ingest_core(
                                service, user_id, query, context,
                                progress=_progress,
                            ),
                            timeout=_INGEST_FALLBACK_BUDGET_SECONDS,
                        )
                except asyncio.TimeoutError:
                    logger.warning(
                        f"{service} ingest fallback exceeded its internal "
                        f"budget of {_INGEST_FALLBACK_BUDGET_SECONDS}s — "
                        "degrading to the miss path with a note"
                    )
                except Exception as ing_err:  # noqa: BLE001 — fallback never breaks the leg
                    logger.warning(f"universal ingest fallback failed ({service}): {ing_err}")
                    ing_core = {"blocked": None, "lines": [], "ingested_count": 0}
                if ing_core is None:
                    ingest_note = _ingest_timeout_note(_progress)
                elif ing_core["blocked"] == _INGEST_DISABLED_REASON:
                    pass
                elif ing_core["blocked"]:
                    ingest_note = (
                        f"\n(on-demand pull available but needs owner approval "
                        f"— {ing_core['blocked']})"
                    )
                elif ing_core["ingested_count"]:
                    ingest_note = (
                        f"\n\nON-DEMAND PULL: the live {service} search found "
                        f"nothing, so {ing_core['ingested_count']} item(s) were "
                        "pulled from the integration into memory and the search "
                        "re-ran:\n" + "\n".join(ing_core["lines"])
                    )
                    result = await _run_call()
                    data = result.get("data") if isinstance(result, dict) else None
                else:
                    ingest_note = (
                        "\n(on-demand pull ran but found nothing upstream to "
                        "ingest for this query)"
                    )

        if result.get("status") != "success" or not data:
            reason = str(result.get("error") or result.get("message") or "no data")
            if reason.startswith("Routed to "):
                # The family handler's fall-through envelope: NOTHING ran
                # for this action. "Routed to ..." reads like a call happened
                # — exactly the ambiguity the model turned into "I searched
                # Zoho Inventory".
                reason = f"{service}.{action} has no live implementation"
            reason = reason[:160]
            # Communication services: the DETERMINISTIC ingested mailbox is
            # the first second source, ahead of the semantic leg — the whole
            # jschulz lesson was that semantic/free-text search misses
            # addresses while the comms store holds exact sender/recipient
            # copies (generalized from the outlook leg, live 2026-09-06).
            if service in _COMMUNICATION_SERVICES:
                mail_lines = await _ingested_mailbox_lines(user_id, query, context)
                if mail_lines:
                    styled_section = _styled_base_section(
                        _latest_styled_ingested(
                            user_id, _candidate_addresses(user_id, query, context)
                        )
                    )
                    return _with_grounding(
                        f"LIVE TOOL RESULTS ({service}.{action}, query='{query}'): "
                        f"the live {service} search returned nothing usable "
                        f"({reason}). INGESTED MAILBOX matches (deterministic "
                        f"sender/recipient lookup over the workspace's own "
                        f"copies):\n" + "\n".join(mail_lines)
                        + styled_section
                        + ingest_note
                    )
                # Store has nothing either: an empty SUCCESS from an
                # AND-semantics provider is usually one common token zeroing
                # the query — retry the rarest terms individually before
                # falling through to semantic memory (outlook's per-term
                # technique, bounded).
                if result.get("status") == "success":
                    per_term = await _comm_per_term_retry(
                        svc, service, action, query, user_id, tenant_id, context,
                    )
                    if per_term:
                        return per_term
            # Empty live search is precisely where the model declares "I
            # don't have that file" about content that IS stored — the
            # ingested workspace indexes copies of these files and every
            # email. Second source instead of a dead end (live 2026-09-03:
            # price-book question routed to zoho_workdrive.search, which
            # crashed on a missing service method, while the workbook sat
            # fully ingested).
            mem_block = await _memory_search_block(user_id, query, context)
            if mem_block:
                return (
                    f"LIVE TOOL RESULTS ({service}.{action}, query='{query}'): "
                    f"the live {service} search returned nothing usable "
                    f"({reason}). Ingested-workspace matches:\n{mem_block}"
                    f"{ingest_note}"
                )
            return _with_grounding(
                f"LIVE TOOL RESULTS ({service}.{action}, query='{query}'): "
                f"returned nothing usable ({reason}).{ingest_note}"
            )
        if action == "read_file" and isinstance(data, dict):
            file_read_meta = {
                "served": bool(data.get("served", data.get("found"))),
                "identity_verified": bool(data.get("identity_verified")),
                "resource_id": data.get("resource_id") or data.get("file_id"),
                "provider": data.get("provider") or service,
                "file_name": data.get("file_name"),
                "source_metadata": data.get("source_metadata") or {},
                "evidence_kind": data.get("evidence_kind"),
                "content_hash": data.get("content_hash"),
                "ingested_at": data.get("ingested_at"),
                "source_modified_at": data.get("source_modified_at"),
                "read_completed": bool(data.get("read_completed", False)),
                "coverage_complete": bool(data.get("coverage_complete", False)),
                "workbook_read": data.get("workbook_read"),

                "content_sha256": data.get("content_sha256"),
            }
            plan._result_meta["file_read"] = file_read_meta
            plan._result_meta["storage_read"] = {
                **file_read_meta,
                "service": service,
                "file_id": data.get("file_id"),
                "resource_id": data.get("resource_id") or data.get("file_id"),
                "completed": bool(
                    data.get("read_completed")
                    and data.get("served", data.get("found"))
                ),
                "rendered_answer": data.get("rendered_answer"),
            }
            # The file was OPENED — render the excerpt as first-class
            # evidence rather than str(dict) noise. found=False /
            # download-failure envelopes fall through to the generic path.
            if data.get("found"):
                ingested_note = (
                    "now ingested into the workspace for full-text search"
                    if data.get("ingested_into_workspace") else
                    "ingest into the workspace was skipped this run"
                )
                block = (
                    f"LIVE TOOL RESULTS ({service}.{action}, query='{query}') — "
                    f"FILE OPENED: {data.get('file_name')} "
                    f"({data.get('chars_extracted', '?')} chars extracted, "
                    f"{ingested_note}).\n"
                    f"EXCERPT around the query:\n{data.get('excerpt', '')}\n"
                    f"{data.get('note', '')}"
                )
                return _with_grounding(block)
        header = (
            f"LIVE TOOL RESULTS ({service}.{action}, query='{query}') — "
            f"use these to answer:\n{str(data)[:2500]}"
        )
        if ingest_note:
            header += ingest_note
        if service in _STORAGE_SERVICES and (
            (plan.intent or "search") == "search" or action == "read_file"
        ):
            # A storage search returns file RECORDS (name/id/size) — metadata
            # can never answer "what does the file say", yet the model treats
            # it as the whole truth and replies "I found the file but can't
            # read its contents" (live 2026-09-04: Consolidated Price List
            # 2019.xlsx confirmed on WorkDrive while its WG350DSAV row sat
            # fully extracted in the ingested copy one routing decision away).
            # Supplement with the ingested-workspace search — the same
            # second-source pattern the outlook branch uses for mailbox
            # copies. A successful read_file returned above, so reaching this
            # with a read intent means the open FAILED (not found / download
            # / extraction) — same dead-end class, same second source. Files
            # with no ingested copy still surface as plain metadata hits.
            _file_read_failure = False
            if action == "read_file":
                try:
                    from core.agent_file_context import detect_file_task_mentions

                    _file_read_failure = bool(detect_file_task_mentions(query))
                except Exception:
                    _file_read_failure = False
            if not _file_read_failure:
                mem_block = await _memory_search_block(user_id, query, context)
                if mem_block:
                    return _with_grounding(
                        f"{header}\n\nThe results above are METADATA only — file "
                        f"records, not contents. INGESTED COPY, full-text search "
                        f"over the workspace's own extracted file contents "
                        f"(authoritative for what the files SAY):\n{mem_block}"
                    )
        if service in _COMMUNICATION_SERVICES or _haystack_has_address(query, context):
            # Same anchoring lesson as the outlook leg: a live mailbox/chat
            # search "succeeds" with whatever the provider's relevance
            # ranking surfaced — often unrelated traffic — and the reply
            # model echoes the first lines it reads. Deterministic ingested
            # matches LEAD the block; the live payload follows as
            # supplemental. Also fires for ANY service when the conversation
            # carries an address: the ingested thread copies are the
            # authoritative record for that participant regardless of which
            # app the planner picked.
            mail_lines = await _ingested_mailbox_lines(user_id, query, context, cap=4)
            if mail_lines:
                styled_section = _styled_base_section(
                    _latest_styled_ingested(
                        user_id, _candidate_addresses(user_id, query, context)
                    )
                )
                return _with_grounding(
                    f"LIVE TOOL RESULTS ({service}.{action}, query='{query}') — "
                    f"INGESTED MAILBOX matches first (deterministic "
                    f"sender/recipient lookup; authoritative for threads):\n"
                    + "\n".join(mail_lines)
                    + f"\n\nLive {service} results (supplemental — provider "
                    f"relevance ranking, known to miss sender addresses):\n"
                    f"{str(data)[:1800]}"
                    + styled_section
                )
        return _with_grounding(header)
    except Exception as e:
        logger.warning(f"tool execution failed for {service}.{plan.intent}: {e}")
        return None
