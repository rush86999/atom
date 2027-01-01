"""Outlook full-body hydration + read intent in the chat tool planner.

Regression context (live 2026-09-09, canvas 7f078cea): "get
ryershov@nettinc.com to find original reseller's contents". Graph $search
omits the message body entirely (bodyPreview = first 255 chars, Microsoft's
documented property subset) and the tool listing clipped that to 200 chars,
so Roman Yershov's machine listing — quoted BELOW the signature of the Sep 8
"Fw: Used Equipment sell" forward — was structurally invisible. The agent
answered from previews and had no tool to open the message in full.

Fix pinned here: the search leg hydrates FULL bodies for the top-ranked
hits (head+tail capped, so bottom-quoted content survives), and a `read`
intent returns full bodies for more hits — or fetches one message directly
when handed a bare Graph id."""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TESTING", "1")

import asyncio
from unittest.mock import patch

import core.chat_tool_planner as planner
from core.chat_tool_planner import (
    ToolPlan,
    execute_tool_plan,
    _graph_body_text,
    _ingested_line_from_row,
)


def _hit(eid, subject, preview, received, sender="chandrakant@brennan.ca"):
    return {
        "id": eid,
        "subject": subject,
        "body_preview": preview,
        "from_field": {"emailAddress": {"address": sender}},
        "received_date_time": received,
    }


FAKE_HITS = [
    _hit("A" * 80, "Fw: Used Equipment sell", "short preview, cut at the sig…",
         "2026-09-08T10:00:00", "rish@brennan.ca"),
    _hit("B" * 80, "RE: Used Equipment sell", "preview two",
         "2026-07-17T13:53:00", "chandrakant@brennan.ca"),
    _hit("C" * 80, "Zoho Forms lead notification", "preview three",
         "2026-07-17T13:41:00", "notifications@zohoforms.ca"),
]

# The original listing content sits BELOW the signature of the forward —
# deeper than any preview could reach.
FORWARD_TAIL = (
    "<div>Sent from my iPhone</div>"
    "<div>Original listing: Yanmar laser model YL-500, year 2019, "
    "asking price CAD 42,000, excellent condition, one owner.</div>"
)


def _fake_graph_message(eid, body_html):
    return {
        "id": eid,
        "subject": "Fw: Used Equipment sell",
        "body": {"contentType": "html", "content": body_html},
        "from_field": {"emailAddress": {"address": "rish@brennan.ca"}},
        "received_date_time": "2026-09-08T10:00:00",
    }


def _patch_outlook(hits=FAKE_HITS, bodies=None, store_lines=()):
    """Patch the outlook singleton's Graph calls and the ingested-store
    supplement, so execute_tool_plan's outlook leg runs without network."""
    from integrations import outlook_service as osvc_mod

    bodies = bodies or {}

    async def fake_search(user_id, query, max_results=50, token=None, quote=True):
        return [dict(h) for h in hits]

    async def fake_get(user_id, email_id, token=None):
        if email_id in bodies:
            return _fake_graph_message(email_id, bodies[email_id])
        return None

    return (
        patch.object(osvc_mod.outlook_service, "search_emails", side_effect=fake_search),
        patch.object(osvc_mod.outlook_service, "get_email_by_id", side_effect=fake_get),
        patch.object(planner, "_ingested_mailbox_lines", side_effect=lambda *a, **k: list(store_lines)),
        patch.object(planner, "_memory_search_block", side_effect=lambda *a, **k: None),
        patch.object(planner, "_latest_styled_ingested", side_effect=lambda *a, **k: None),
    )


class TestGraphBodyText:
    def test_html_converted_to_text(self):
        text = _graph_body_text(
            {"body": {"contentType": "html", "content": "<p>Hi Roman</p><p>quote below</p>"}},
            cap=3500,
        )
        assert "Hi Roman" in text and "quote below" in text
        assert "<p>" not in text

    def test_plain_text_passes_through(self):
        text = _graph_body_text(
            {"body": {"contentType": "text", "content": "plain body"}}, cap=3500
        )
        assert text == "plain body"

    def test_cap_keeps_tail_not_just_head(self):
        # Top-posted forwards put the quoted original BELOW the newest text:
        # a head-only clip would cut exactly the content we hydrate for.
        body = "newest text " + "filler " * 600 + FORWARD_TAIL
        text = _graph_body_text(
            {"body": {"contentType": "html", "content": body}}, cap=800
        )
        assert len(text) < 900
        assert "asking price CAD 42,000" in text, "tail (quoted original) must survive"
        assert "elided" in text


class TestSearchHydration:
    def test_search_block_carries_full_bodies_for_top_hits(self):
        patches = _patch_outlook(bodies={"A" * 80: FORWARD_TAIL, "B" * 80: "reply body two"})
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            block = asyncio.run(execute_tool_plan(
                ToolPlan(use_tool=True, service="outlook", intent="search",
                         query="ryershov@nettinc.com", reason="t"),
                "u1", "default", context={}))
        assert "outlook.search_emails" in block
        assert "FULL BODY:" in block
        assert "asking price CAD 42,000" in block
        assert "reply body two" in block
        # The un-hydrated third hit keeps its preview line + the read hint.
        assert "preview three" in block
        assert "intent=read" in block

    def test_hydration_failure_degrades_to_preview(self):
        patches = _patch_outlook(bodies={})  # get_email_by_id returns None
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            block = asyncio.run(execute_tool_plan(
                ToolPlan(use_tool=True, service="outlook", intent="search",
                         query="ryershov@nettinc.com", reason="t"),
                "u1", "default", context={}))
        assert "FULL BODY:" not in block
        assert "cut at the sig…" in block  # previews still listed


class TestIngestedLineBodies:
    """The ingested store is the DETERMINISTIC source (Graph's relevance
    ranking returned unrelated mail for ryershov@nettinc.com on the live
    re-check) — its listing lines must carry full bodies too, not just the
    260-char excerpt that cut mid-signature."""

    ROW = {
        "sender": "chandrakant@brennan.ca",
        "subject": "Fw: Used Equipment sell",
        "timestamp": "2026-09-08 19:56:31",
        "content": "Best, Chandrakant Sharma",
        "metadata": '{"html_body": "<div>Best,</div>'
                    '<div>Original listing: Yanmar laser YL-500, year 2019, '
                    'asking CAD 42,000.</div>"}',
    }

    def test_body_line_carries_quoted_original(self):
        line = _ingested_line_from_row(self.ROW, with_body=True)
        assert "FULL BODY:" in line
        assert "asking CAD 42,000" in line
        assert "<div>" not in line  # html converted to text
        assert "received: 2026-09-08 19:56:31" in line

    def test_excerpt_line_without_body_unchanged_shape(self):
        line = _ingested_line_from_row(self.ROW, with_body=False)
        assert "FULL BODY" not in line
        assert "Best, Chandrakant Sharma" in line

    def test_body_falls_back_to_content_column(self):
        row = dict(self.ROW)
        row["metadata"] = "not json"
        line = _ingested_line_from_row(row, with_body=True)
        assert "Best, Chandrakant Sharma" in line

    def test_body_cap_keeps_tail(self):
        row = dict(self.ROW)
        row["metadata"] = '{"html_body": "' + "filler " * 700 + "asking CAD 42,000" + '"}'
        line = _ingested_line_from_row(row, with_body=True)
        assert "asking CAD 42,000" in line
        assert "elided" in line


class TestReadIntent:
    def test_read_block_carries_more_full_bodies(self):
        bodies = {h["id"]: f"full body of {h['subject']}" for h in FAKE_HITS}
        patches = _patch_outlook(bodies=bodies)
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            block = asyncio.run(execute_tool_plan(
                ToolPlan(use_tool=True, service="outlook", intent="read",
                         query="ryershov@nettinc.com", reason="t"),
                "u1", "default", context={}))
        assert "outlook.read_emails" in block
        assert "full body of Zoho Forms lead notification" in block
        assert "preview:" not in block.split("use these to answer", 1)[-1]

    def test_read_with_bare_graph_id_fetches_directly(self):
        patches = _patch_outlook(bodies={"Z" * 80: FORWARD_TAIL})
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            block = asyncio.run(execute_tool_plan(
                ToolPlan(use_tool=True, service="outlook", intent="read",
                         query="Z" * 80, reason="t"),
                "u1", "default", context={}))
        assert "asking price CAD 42,000" in block
        assert "outlook.read_emails" in block

    def test_read_with_unknown_id_reports_honestly(self):
        patches = _patch_outlook(bodies={})
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            block = asyncio.run(execute_tool_plan(
                ToolPlan(use_tool=True, service="outlook", intent="read",
                         query="Q" * 80, reason="t"),
                "u1", "default", context={}))
        assert "not retrievable" in block


def test_explicit_subject_search_filters_before_body_hydration():
    from urllib.parse import parse_qs, urlsplit
    from unittest.mock import AsyncMock, Mock

    from integrations.outlook_service import outlook_service

    subject = "Fixture review: O'Brien 27"
    expected = _hit("matching", subject, "Expected synthetic evidence", "2027-01-01T01:00:00")
    unrelated = _hit("unrelated", "Different review", "Unrelated synthetic evidence", "2027-01-01T02:00:00")
    graph_response = {
        "value": [{"id": row["id"], "subject": row["subject"], "bodyPreview": row["body_preview"]}
                  for row in (unrelated, expected)],
    }
    graph = AsyncMock(return_value=graph_response)
    fetch_body = AsyncMock(return_value={
        "body": {"contentType": "text", "content": "Expected synthetic evidence"},
    })
    ordinary_search = AsyncMock(return_value=[unrelated])
    styled = Mock(return_value={'subject': 'Unrelated cached subject', 'html': '<p>Unrelated cached body</p>'})
    ingested = AsyncMock(return_value=["Unrelated cached synthetic evidence"])
    plan = ToolPlan(use_tool=True, service="outlook", intent="search", query=subject)
    with (
        patch.object(outlook_service, "_make_graph_request", graph),
        patch.object(outlook_service, "search_emails", ordinary_search),
        patch.object(outlook_service, "get_email_by_id", fetch_body),
        patch.object(planner, "_ingested_mailbox_lines", ingested),
        patch.object(planner, "_latest_styled_ingested", styled),
    ):
        result = asyncio.run(execute_tool_plan(
            plan, "synthetic-user", context={"message": f'Use the email with exact subject “{subject}”.'},
        ))

    graph.assert_awaited_once()
    assert graph.await_args.args[0] == "synthetic-user"
    params = parse_qs(urlsplit(graph.await_args.args[1]).query)
    assert params["$filter"] == ["subject eq 'Fixture review: O''Brien 27'"]
    assert "$search" not in params
    ordinary_search.assert_not_awaited()
    ingested.assert_not_awaited()
    styled.assert_not_called()
    assert [call.kwargs["email_id"] for call in fetch_body.await_args_list] == ["matching"]
    assert "Expected synthetic evidence" in result
    assert "Unrelated" not in result
    assert f"exact subject equality, subject={subject!r}, matches=1" in result
    assert "query=" not in result


def test_exact_subject_miss_does_not_open_or_ingest_other_mail():
    from unittest.mock import AsyncMock
    from integrations.outlook_service import outlook_service

    for response, expected_status in (
        ({"value": [{"id": "near", "subject": "Re: Fixture 27"}]}, "no exact subject match"),
        (None, "exact subject lookup unavailable"),
    ):
        fetch_body = AsyncMock()
        broad = AsyncMock()
        with (
            patch.object(outlook_service, "_make_graph_request", AsyncMock(return_value=response)),
            patch.object(outlook_service, "search_emails", broad),
            patch.object(outlook_service, "get_email_by_id", fetch_body),
            patch.object(planner, "_ingested_mailbox_lines", broad),
            patch.object(planner, "_mailbox_ingest_core", broad),
            patch.object(planner, "_memory_search_block", broad),
        ):
            result = asyncio.run(execute_tool_plan(
                ToolPlan(use_tool=True, service="outlook", intent="search", query="Fixture 27"),
                "synthetic-user", context={"message": 'Read the email with exact subject "Fixture 27".'},
            ))
        assert expected_status in result
        fetch_body.assert_not_awaited()
        broad.assert_not_awaited()


def test_unquoted_exact_subject_equality_request_asks_for_quoted_subject_before_search():
    from unittest.mock import AsyncMock
    from integrations.outlook_service import outlook_service

    graph = AsyncMock()
    search = AsyncMock()
    fetch_body = AsyncMock()
    ingest = AsyncMock()
    with (
        patch.object(outlook_service, "_make_graph_request", graph),
        patch.object(outlook_service, "search_emails", search),
        patch.object(outlook_service, "get_email_by_id", fetch_body),
        patch.object(planner, "_ingested_mailbox_lines", ingest),
        patch.object(planner, "_mailbox_ingest_core", ingest),
        patch.object(planner, "_memory_search_block", ingest),
    ):
        result = asyncio.run(execute_tool_plan(
            ToolPlan(use_tool=True, service="outlook", intent="search", query="Fixture 27"),
            "synthetic-user",
            context={
                "message": (
                    "Search only for exact subject equality with Fixture 27. Report the count."
                ),
            },
        ))

    graph.assert_not_awaited()
    search.assert_not_awaited()
    fetch_body.assert_not_awaited()
    ingest.assert_not_awaited()
    assert "exact subject equality" in result.lower()
    assert "quotes" in result.lower()
    assert "matches=" not in result


def test_exact_subject_request_after_unrelated_negation_fails_closed_before_search():
    from unittest.mock import AsyncMock
    from integrations.outlook_service import outlook_service

    graph = AsyncMock()
    search = AsyncMock()
    fetch_body = AsyncMock()
    ingest = AsyncMock()
    with (
        patch.object(outlook_service, "_make_graph_request", graph),
        patch.object(outlook_service, "search_emails", search),
        patch.object(outlook_service, "get_email_by_id", fetch_body),
        patch.object(planner, "_ingested_mailbox_lines", ingest),
        patch.object(planner, "_mailbox_ingest_core", ingest),
        patch.object(planner, "_memory_search_block", ingest),
    ):
        result = asyncio.run(execute_tool_plan(
            ToolPlan(use_tool=True, service="outlook", intent="search", query="Fixture 27"),
            "synthetic-user",
            context={
                "message": (
                    "Do not broaden the search; use exact subject equality with Fixture 27."
                ),
            },
        ))

    graph.assert_not_awaited()
    search.assert_not_awaited()
    fetch_body.assert_not_awaited()
    ingest.assert_not_awaited()
    assert "exact subject equality" in result.lower()
    assert "quotes" in result.lower()
    assert "matches=" not in result


def test_unquoted_subject_starting_with_unknown_asks_before_search():
    from unittest.mock import AsyncMock
    from integrations.outlook_service import outlook_service

    graph = AsyncMock()
    search = AsyncMock()
    fetch_body = AsyncMock()
    ingest = AsyncMock()
    with (
        patch.object(outlook_service, "_make_graph_request", graph),
        patch.object(outlook_service, "search_emails", search),
        patch.object(outlook_service, "get_email_by_id", fetch_body),
        patch.object(planner, "_ingested_mailbox_lines", ingest),
        patch.object(planner, "_mailbox_ingest_core", ingest),
        patch.object(planner, "_memory_search_block", ingest),
    ):
        result = asyncio.run(execute_tool_plan(
            ToolPlan(use_tool=True, service="outlook", intent="search", query="Fixture 27"),
            "synthetic-user",
            context={
                "message": (
                    "Read the email with exact subject Unknown invoice. Do not search broadly."
                ),
            },
        ))

    graph.assert_not_awaited()
    search.assert_not_awaited()
    fetch_body.assert_not_awaited()
    ingest.assert_not_awaited()
    assert "exact subject equality" in result.lower()
    assert "quotes" in result.lower()
    assert "matches=" not in result


def test_multiple_quoted_exact_subjects_ask_for_one_subject_before_search():
    from unittest.mock import AsyncMock
    from integrations.outlook_service import outlook_service

    graph = AsyncMock()
    search = AsyncMock()
    fetch_body = AsyncMock()
    ingest = AsyncMock()
    with (
        patch.object(outlook_service, "_make_graph_request", graph),
        patch.object(outlook_service, "search_emails", search),
        patch.object(outlook_service, "get_email_by_id", fetch_body),
        patch.object(planner, "_ingested_mailbox_lines", ingest),
        patch.object(planner, "_mailbox_ingest_core", ingest),
        patch.object(planner, "_memory_search_block", ingest),
    ):
        result = asyncio.run(execute_tool_plan(
            ToolPlan(use_tool=True, service="outlook", intent="search", query="Fixture"),
            "synthetic-user",
            context={
                "message": (
                    'Search exact subject "Fixture 26" or exact subject '
                    '“Fixture 27”. Report the count.'
                ),
            },
        ))

    graph.assert_not_awaited()
    search.assert_not_awaited()
    fetch_body.assert_not_awaited()
    ingest.assert_not_awaited()
    assert "multiple" in result.lower()
    assert "quotes" in result.lower()
    assert "matches=" not in result


def test_unknown_exact_subject_allows_requested_keyword_search():
    from unittest.mock import AsyncMock
    from integrations.outlook_service import outlook_service

    for message in (
        "I don’t know the exact subject; search for Fixture 27.",
        "Exact subject unknown; search for Fixture 27.",
        "The exact subject is unknown. Search for Fixture 27.",
        "The exact subject is unknown, so search for Fixture 27.",
        "The exact subject is unknown so search for Fixture 27.",
        "The exact subject is unknown — search for Fixture 27.",
        "The exact subject is unknown: search for Fixture 27.",
    ):
        with (
            patch.object(outlook_service, "search_emails", AsyncMock(return_value=[])) as search,
            patch.object(outlook_service, "search_emails_by_exact_subject", AsyncMock()) as exact,
            patch.object(outlook_service, "get_email_by_id", AsyncMock()) as fetch_body,
            patch.object(planner, "_ingested_mailbox_lines", return_value=[]),
            patch.object(planner, "_mailbox_ingest_core", AsyncMock(return_value=None)),
            patch.object(planner, "_memory_search_block", AsyncMock(return_value="")),
        ):
            result = asyncio.run(execute_tool_plan(
                ToolPlan(use_tool=True, service="outlook", intent="search", query="Fixture 27"),
                "synthetic-user",
                context={"message": message},
            ))

        search.assert_awaited()
        exact.assert_not_awaited()
        fetch_body.assert_not_awaited()
        assert "please provide the exact subject" not in (result or "").lower()
