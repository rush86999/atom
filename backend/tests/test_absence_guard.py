"""Universal absence claims must be covered by the turn's evidence.

RCA 2026-09-17 answer-quality defects: a mailbox search for PRICE VIPUL
became "No file with that name exists in the system", and "None that we
sent" silently narrowed the scope to external recipients. Pins the
detector, the coverage check against the delivered evidence block, and
the corrective message's scope/direction rules.
"""
from core.absence_guard import (
    absence_correction_message,
    universal_absence_claims,
    uncovered_absence_claims,
)


def test_rca_file_absence_claim_detected():
    claims = universal_absence_claims(
        "I searched, but no file with that name exists in the system. "
        "Would you like me to look elsewhere?")
    assert len(claims) == 1
    assert "no file with that name exists" in claims[0]


def test_rca_sent_scope_claim_detected():
    claims = universal_absence_claims(
        "None that we sent — the attachment only appears on incoming mail.")
    assert claims
    assert "None that we sent" in claims[0]


def test_does_not_exist_detected():
    assert universal_absence_claims("That workbook does not exist.")


def test_hedged_or_scoped_phrasing_not_flagged():
    """Honest phrasing must never trip a regeneration."""
    assert not universal_absence_claims(
        "I did not find one in the CRM search above.")
    assert not universal_absence_claims(
        "I could not locate the scorecard in the folders I checked.")
    assert not universal_absence_claims(
        "Here is what I found in the mailbox search results.")


MAILBOX_BLOCK = (
    "LIVE TOOL RESULTS (ingested mailbox):\n"
    "outlook.search query='PRICE VIPUL price list attachment' -> 2 result(s)\n"
    "FULL MESSAGE BODIES are included above."
)


def test_rca_reply_uncovered_against_mailbox_block():
    """The shipped reply: absence about FILES asserted on a MAILBOX search
    — no executed lookup covers a filesystem claim."""
    reply = ("I searched the mailbox. No file with that name exists in the "
             "system.")
    uncovered = uncovered_absence_claims(reply, MAILBOX_BLOCK)
    assert uncovered
    assert "No file with that name" in uncovered[0]


def test_claim_covered_when_search_names_the_subject():
    reply = "No emails from VIPUL matched the vendor scorecard request."
    block = ("LIVE TOOL RESULTS:\n"
             "outlook.search query='vendor scorecard VIPUL' -> 0 result(s)")
    assert uncovered_absence_claims(reply, block) == []
    # non-vacuity: the sentence IS a claim, and without a block it is
    # uncovered — before 2026-09-21 'matched' matched no detector, so this
    # test passed with ANY block, even a failed search
    assert uncovered_absence_claims(reply, "") == [reply]


def test_empty_or_failed_block_covers_nothing():
    reply = "No matching records exist in the system."
    assert uncovered_absence_claims(reply, "")
    assert uncovered_absence_claims(
        reply, "NO LIVE LOOKUP EXECUTED: the planned lookup was declined.")


def test_no_tool_block_at_all_leaves_uncovered():
    reply = "There is no such workbook."
    assert uncovered_absence_claims(reply, None) == (
        universal_absence_claims(reply))


def test_correction_message_scope_direction_and_sources():
    msg = absence_correction_message(
        ["None that we sent."],
        "SOURCES LOCATED EARLIER IN THIS CONVERSATION: PRICE VIPUL (6).xlsx.")
    assert "internal forward is still SENT" in msg
    assert "scoped to what was actually checked" in msg
    assert "one match never proves no other match" in msg
    assert "PRICE VIPUL (6).xlsx" in msg


def test_claims_capped():
    reply = ". ".join(
        f"Claim number {i}: no matching records exist in the system."
        for i in range(6))
    assert len(universal_absence_claims(reply)) <= 3


# --- R2 coverage rules landed in cd0640d33, pinned afterwards (2026-09-17
# ZCode): the new coverage semantics shipped without pins here. ---

def test_failed_or_denied_lookup_never_covers():
    """A permission-denied 'file search' proves nothing about existence —
    review R2 repro 2, previously accepted via one shared token."""
    assert uncovered_absence_claims(
        "No file with that name exists in the system.",
        "LIVE TOOL RESULTS: file search failed with permission denied.")


def test_partial_page_or_cursor_never_covers():
    """A first page with a continuation cursor cannot establish that
    something exists nowhere — review R2 repro 1."""
    assert uncovered_absence_claims(
        "The vendor scorecard workbook does not exist.",
        "LIVE TOOL RESULTS: outlook.search query=vendor scorecard; "
        "first page only; 1 result; next_page_token=abc")


def test_positive_hit_never_covers_absence():
    """Evidence reporting a match on the claim's subject refutes the
    absence claim outright."""
    assert uncovered_absence_claims(
        "No emails from joel were found.",
        "LIVE TOOL RESULTS: outlook.search joel emails -> 3 messages "
        "matched")


def test_no_other_claim_is_recognised_as_absence():
    """'No other email carried it' was invisible to the detector before
    cd0640d33 — an unseen claim is indistinguishable from a covered one."""
    claims = universal_absence_claims("No other email carried that price list.")
    assert len(claims) == 1


# --- 2026-09-21 ZCode: verb-mediated absence shapes shipped unguarded —
# "PRICE VIPUL contains no scorecard sheet" and "No emails from VIPUL
# matched ..." matched NO detector, so those over-claims sailed through
# and the two "covered" tests above passed vacuously. ---

def test_absence_asserted_through_a_data_verb_is_detected():
    assert universal_absence_claims("PRICE VIPUL contains no scorecard sheet.")
    assert universal_absence_claims("The workbook holds none of the quoted figures.")
    assert universal_absence_claims("No emails from VIPUL matched the request.")
    assert universal_absence_claims("The attachment does not contain any price list.")
    assert universal_absence_claims("The index doesn't mention that clause.")


def test_search_behaviour_verbs_stay_exempt():
    """These report what the SEARCH did — the honest, scoped form. They
    must never trip a regeneration (find/match are deliberately absent
    from the do-support detector)."""
    assert not universal_absence_claims("I did not find one in the CRM search above.")
    assert not universal_absence_claims("The search did not match any rows.")
    assert not universal_absence_claims("I have no idea what happened to it.")


def test_verb_mediated_absence_follows_the_same_coverage_rule():
    claim = "PRICE VIPUL contains no scorecard sheet."
    memory_index = ("LIVE TOOL RESULTS (memory.search):\n"
                    "- [document: ingested] PRICE VIPUL (6).xlsx | WORKBOOK INDEX")
    covered = ("LIVE TOOL RESULTS (datasets.find_all):\n"
               "Workbook read: PRICE VIPUL (6).xlsx\n"
               "FIND ALL RESULTS: query='scorecard' -> 0 matches across all "
               "sheets (scan complete)")
    assert uncovered_absence_claims(claim, covered) == []
    # a memory.search workbook INDEX line is only a catalogue entry — it
    # cannot certify what the workbook's sheets contain.
    assert uncovered_absence_claims(claim, memory_index) == [claim]
    assert uncovered_absence_claims(claim, "") == [claim]
    assert uncovered_absence_claims(
        claim, "LIVE TOOL RESULTS: file search failed with permission denied.")


def test_completed_empty_search_over_the_subject_covers():
    """The honest shape must keep passing: a finished search that names the
    subject and reports nothing, no failure, no cursor."""
    assert uncovered_absence_claims(
        "The mailbox scan found no messages about that RFQ.",
        "LIVE TOOL RESULTS: outlook.search 'RFQ foot shear' -> 0 results "
        "(scan complete)") == []


def test_sentence_final_subject_still_covered():
    """content_tokens glues the sentence-final period to the token
    ('RFQ.' != 'rfq') — an honest, covered answer must not be flagged
    purely on punctuation (strip fix, 2026-09-17)."""
    claim = "The ingested documents hold no such sheet for RFQ."
    memory_index = ("LIVE TOOL RESULTS (memory.search): RFQ 7519 workbook "
                    "index — 0 matching sheets (search complete)")
    covered = ("LIVE TOOL RESULTS (datasets.find_all):\n"
               "Workbook read: RFQ 7519 workbook\n"
               "FIND ALL RESULTS: query='RFQ' -> 0 matches across all sheets "
               "(scan complete)")
    assert uncovered_absence_claims(claim, covered) == []
    # the memory.search index line names the subject but was not a workbook
    # read — it cannot certify workbook absence.
    assert uncovered_absence_claims(claim, memory_index) == [claim]


# --- datasets.find_all: a standalone EXACT-COUNT zero scan is scoped-absence
# evidence for that exact searched value. These pin the narrow bridge only —
# no generic marker, token overlap, substring, mismatched value, positive hit,
# incomplete/error/missing-count scan, file filter, extra block, or other
# claim may take it. ---

FIND_ALL_VALUE = "ZZZ-NOT-THERE"
FIND_ALL_CLAIM = f"No spreadsheet cell contains {FIND_ALL_VALUE}."
FIND_ALL_ZERO_BLOCK = (
    f"FIND ALL RESULTS (datasets.find_all, value='{FIND_ALL_VALUE}'):\n"
    "  complete scan: 2 file(s), 2 sheet(s)\n"
    "  0 cell matches — the value appears in no cell of the "
    "spreadsheet(s) scanned above."
)


def test_find_all_exact_zero_scan_covers_exact_sentence():
    assert uncovered_absence_claims(FIND_ALL_CLAIM, FIND_ALL_ZERO_BLOCK) == []
    # non-vacuity: the sentence is genuinely an absence claim, and without
    # the scan it stays uncovered.
    assert uncovered_absence_claims(FIND_ALL_CLAIM, "") == [FIND_ALL_CLAIM]


def test_find_all_exact_zero_scan_requires_the_exact_value():
    mismatched = FIND_ALL_ZERO_BLOCK.replace(FIND_ALL_VALUE, "ZZZ-OTHER")
    substring = FIND_ALL_ZERO_BLOCK.replace(FIND_ALL_VALUE, "ZZZ")
    short_claim = "No spreadsheet cell contains ZZZ."
    assert uncovered_absence_claims(FIND_ALL_CLAIM, mismatched) == [
        FIND_ALL_CLAIM]
    assert uncovered_absence_claims(short_claim, FIND_ALL_ZERO_BLOCK) == [
        short_claim]
    assert uncovered_absence_claims(FIND_ALL_CLAIM, substring) == [
        FIND_ALL_CLAIM]


def test_find_all_exact_zero_scan_rejects_nonzero_incomplete_error_and_counts():
    incomplete = FIND_ALL_ZERO_BLOCK.replace(
        "complete scan: 2 file(s), 2 sheet(s)",
        "INCOMPLETE scan (time budget hit): 2 file(s), 2 sheet(s) of the "
        "catalog — absence cannot be concluded from this")
    positive = FIND_ALL_ZERO_BLOCK.replace(
        "0 cell matches — the value appears in no cell of the "
        "spreadsheet(s) scanned above.",
        "1 cell match(es). Per file: 'x.xlsx': 1")
    error = (f"FIND ALL RESULTS (datasets.find_all, value='{FIND_ALL_VALUE}'):\n"
             "  lookup failed")
    missing_counts = FIND_ALL_ZERO_BLOCK.replace(
        "2 file(s), 2 sheet(s)", "0 file(s), 0 sheet(s)")
    for block in (incomplete, positive, error, missing_counts):
        assert uncovered_absence_claims(FIND_ALL_CLAIM, block) == [
            FIND_ALL_CLAIM]


def test_find_all_exact_zero_scan_rejects_filters_extra_blocks_and_other_claims():
    filtered = FIND_ALL_ZERO_BLOCK.replace(
        f"value='{FIND_ALL_VALUE}'):",
        f"value='{FIND_ALL_VALUE}', within files matching 'folder'):")
    extra = ("LIVE TOOL RESULTS: outlook.search -> 0 results\n"
             + FIND_ALL_ZERO_BLOCK)
    mixed = (FIND_ALL_ZERO_BLOCK
             + "\nLIVE TOOL RESULTS: memory.search -> 0 matching sheets")
    mixed_legacy = (FIND_ALL_ZERO_BLOCK + "\n"
                    "Workbook read: ZZZ-NOT-THERE workbook\n"
                    "LIVE TOOL RESULTS (datasets.find_all): scan complete")
    other_claim = f"No spreadsheet row contains {FIND_ALL_VALUE}."
    for block in (filtered, extra, mixed, mixed_legacy):
        assert uncovered_absence_claims(FIND_ALL_CLAIM, block) == [
            FIND_ALL_CLAIM]
    # the same standalone scan never licenses a different absence claim,
    # even when token overlap names the same value.
    for claim in (other_claim,
                  f"No emails from {FIND_ALL_VALUE} matched the request."):
        assert uncovered_absence_claims(claim, FIND_ALL_ZERO_BLOCK) == [claim]


def test_find_all_exact_zero_scan_is_not_mailbox_or_index_evidence():
    mailbox = ("LIVE TOOL RESULTS (ingested mailbox):\n"
               "outlook.search -> 0 result(s)")
    index = ("LIVE TOOL RESULTS (memory.search):\n"
             "- [document: ingested] workbook | WORKBOOK INDEX")
    assert uncovered_absence_claims(FIND_ALL_CLAIM, mailbox) == [
        FIND_ALL_CLAIM]
    assert uncovered_absence_claims(FIND_ALL_CLAIM, index) == [FIND_ALL_CLAIM]


# --- Actual Chat passes `_with_grounding(render_find_all_result(...))` to
# uncovered_absence_claims. The structural proof must accept ONLY that exact
# grounding suffix — never an arbitrary one — and a structured find_all
# block that fails the proof must not fall through to token overlap. ---

def test_find_all_exact_zero_scan_covers_with_grounding_suffix():
    from core.chat_tool_planner import _with_grounding

    assert uncovered_absence_claims(
        FIND_ALL_CLAIM, _with_grounding(FIND_ALL_ZERO_BLOCK)) == []
    wrong_value = _with_grounding(
        FIND_ALL_ZERO_BLOCK.replace(FIND_ALL_VALUE, "ZZZ-OTHER"))
    assert uncovered_absence_claims(FIND_ALL_CLAIM, wrong_value) == [
        FIND_ALL_CLAIM]


def test_find_all_grounded_scan_refuses_extra_or_arbitrary_suffix():
    from core.chat_tool_planner import _GROUNDING_RULE, _with_grounding

    extra_before = _with_grounding(
        "LIVE TOOL RESULTS: outlook.search -> 0 results\n"
        "Workbook read: PRICE VIPUL (6).xlsx\n"
        + FIND_ALL_ZERO_BLOCK)
    extra_after = _with_grounding(
        FIND_ALL_ZERO_BLOCK
        + "\nLIVE TOOL RESULTS: memory.search -> 0 matching sheets")
    arbitrary = FIND_ALL_ZERO_BLOCK + "\n\nan unrelated suffix"
    displaced = (FIND_ALL_ZERO_BLOCK + "\n\n" + _GROUNDING_RULE
                 + "\nLIVE TOOL RESULTS: memory.search -> 0 matching sheets")
    for block in (extra_before, extra_after, arbitrary, displaced):
        assert uncovered_absence_claims(FIND_ALL_CLAIM, block) == [
            FIND_ALL_CLAIM]


def test_structured_find_all_failure_never_falls_through_to_token_overlap():
    """A mismatched structured scan mixed with unrelated workbook evidence
    must not cover the exact-value claim via marker + token overlap."""
    wrong_value = FIND_ALL_ZERO_BLOCK.replace(FIND_ALL_VALUE, "ZZZ-OTHER")
    mixed = ("Workbook read: PRICE VIPUL (6).xlsx\n" + wrong_value)
    assert uncovered_absence_claims(FIND_ALL_CLAIM, mixed) == [FIND_ALL_CLAIM]
    # The legacy FIND ALL shape (no structured datasets.find_all header) and
    # non-find_all claim forms keep the existing coverage rules.
    legacy_claim = "PRICE VIPUL contains no scorecard sheet."
    legacy_block = ("LIVE TOOL RESULTS (datasets.find_all):\n"
                    "Workbook read: PRICE VIPUL (6).xlsx\n"
                    "FIND ALL RESULTS: query='scorecard' -> 0 matches across "
                    "all sheets (scan complete)")
    assert uncovered_absence_claims(legacy_claim, legacy_block) == []


# --- Deterministic last resort (strip), added 2026-09-17 (ZCode): the
# invariant must hold even when the corrective regeneration fails or
# over-claims again. ---

def test_strip_replaces_only_uncovered_sentences():
    from core.absence_guard import strip_uncovered_absence_claims

    reply = ("No file with that name exists in the system. "
             "Your draft was saved unchanged. "
             "None that we sent carried that price list.")
    block = "LIVE TOOL RESULTS: outlook.search failed with permission denied."
    out = strip_uncovered_absence_claims(reply, block)
    assert "does not exist" not in out
    assert "None that we sent" not in out
    assert "draft was saved unchanged" in out


def test_strip_passes_covered_reply_through_untouched():
    from core.absence_guard import strip_uncovered_absence_claims

    reply = "PRICE VIPUL contains no scorecard sheet."
    memory_index = ("LIVE TOOL RESULTS (memory.search):\n"
                    "- [document: ingested] PRICE VIPUL (6).xlsx | WORKBOOK INDEX")
    block = ("LIVE TOOL RESULTS (datasets.find_all):\n"
             "Workbook read: PRICE VIPUL (6).xlsx\n"
             "FIND ALL RESULTS: query='scorecard' -> 0 matches across all "
             "sheets (scan complete)")
    assert strip_uncovered_absence_claims(reply, block) == reply
    # a memory.search workbook INDEX entry cannot certify workbook absence —
    # the same sentence is rewritten rather than passed through.
    assert strip_uncovered_absence_claims(reply, memory_index) != reply
    # non-vacuity: without coverage the same sentence IS rewritten — before
    # 2026-09-21 'contains no' matched no detector, so any reply passed
    # through untouched whatever the evidence said
    assert strip_uncovered_absence_claims(reply, "") != reply


def test_strip_limitation_is_itself_not_an_uncovered_claim():
    """The fallback sentence must not re-trip the guard (no loops, no
    second regeneration)."""
    from core.absence_guard import (
        _SCOPED_LIMITATION,
        strip_uncovered_absence_claims,
        uncovered_absence_claims,
    )

    out = strip_uncovered_absence_claims(
        "No file with that name exists in the system.",
        "LIVE TOOL RESULTS: file search failed with permission denied.")
    assert out == _SCOPED_LIMITATION
    assert uncovered_absence_claims(out, "") == []


def test_chat_only_draft_action_list_is_not_an_absence_claim():
    reply = ("Nothing was published, submitted, sent, or changed — this is a "
             "chat-only draft for your review.")
    assert universal_absence_claims(reply) == []
    assert uncovered_absence_claims(reply, "") == []


def test_markdown_emphasized_draft_status_is_not_an_absence_claim():
    for reply in (
        "**Nothing was published, submitted, sent, or changed** — this is "
        "a chat-only draft for your review.",
        "**Nothing was published, submitted, sent, or changed — this is a "
        "chat-only draft for your review.**",
        "__Nothing was published, submitted, sent, or changed — this is "
        "a chat-only draft for your review.__",
    ):
        assert universal_absence_claims(reply) == []
        assert uncovered_absence_claims(reply, "") == []


def test_bold_real_lookup_claim_stays_guarded():
    for reply in (
        "**No file with that name exists in the system.**",
        "**Nothing was found — this is just a draft.**",
    ):
        assert universal_absence_claims(reply) == [reply]
        assert uncovered_absence_claims(reply, "") == [reply]


def test_draft_exemption_requires_side_effect_verbs_and_two_actions():
    for reply in (
        "Nothing was found — this is just a draft.",
        "Nothing was received, found, or sent — this is just a draft.",
    ):
        assert universal_absence_claims(reply) == [reply]
        assert uncovered_absence_claims(reply, "") == [reply]


def test_comma_parenthetical_nothing_claim_stays_guarded():
    reply = "Nothing, including invoices, was sent."
    assert universal_absence_claims(reply) == [reply]
    assert uncovered_absence_claims(reply, "") == [reply]


def test_historical_and_generic_action_lists_stay_guarded():
    for reply in (
        "Nothing was published, submitted, sent, or changed in 2024.",
        "Nothing was sent, received, or forwarded last week.",
        "Nothing was published, submitted, sent, or changed.",
        "Nothing was sent.",
    ):
        assert universal_absence_claims(reply) == [reply]
        assert uncovered_absence_claims(reply, "") == [reply]


def test_draft_exemption_requires_entire_current_status_sentence():
    for reply in (
        "Status: Nothing was published, submitted, sent, or changed — this is "
        "a chat-only draft for your review.",
        "Nothing was published, submitted, sent, or changed — this is a "
        "chat-only draft for your review, and the invoice is attached.",
        "Nothing was published, submitted, sent, or changed — the draft is "
        "ready.",
        "Nothing was published, submitted, sent, or changed last week — this "
        "is a chat-only draft for your review.",
    ):
        assert universal_absence_claims(reply) == [reply]
        assert uncovered_absence_claims(reply, "") == [reply]


def test_draft_exemption_does_not_cover_surrounding_claims():
    reply = ("Nothing was published, submitted, sent, or changed — this is a "
             "chat-only draft for your review. "
             "No file with that name exists in the system.")
    assert universal_absence_claims(reply) == [
        "No file with that name exists in the system."]


def test_strip_preserves_whitespace_newlines_and_markdown_around_replacement():
    from core.absence_guard import (
        _SCOPED_LIMITATION,
        strip_uncovered_absence_claims,
    )

    reply = (
        "## Results\n"
        "No file with that name exists in the system.\n\n"
        "- **Nothing was sent.**\n\n"
        "Review the draft.\n"
    )
    out = strip_uncovered_absence_claims(reply, "")
    assert out == (
        "## Results\n"
        f"{_SCOPED_LIMITATION}\n\n"
        f"- **{_SCOPED_LIMITATION}**\n\n"
        "Review the draft.\n"
    )


def test_strip_rewrites_each_unpunctuated_list_item_claim():
    """Two unpunctuated claims on separate bullets must both be evaluated;
    the earlier bullet must not be shelved as prefix for the last line."""
    from core.absence_guard import (
        _SCOPED_LIMITATION,
        strip_uncovered_absence_claims,
    )

    reply = "- No matching records\n- No matching files"
    assert universal_absence_claims(reply) == [
        "- No matching records",
        "- No matching files",
    ]
    out = strip_uncovered_absence_claims(reply, "")
    assert out == (
        f"- {_SCOPED_LIMITATION}\n"
        f"- {_SCOPED_LIMITATION}"
    )
    assert out.splitlines() == [
        f"- {_SCOPED_LIMITATION}",
        f"- {_SCOPED_LIMITATION}",
    ]
    assert uncovered_absence_claims(out, "") == []


def test_wrapped_blockquote_claim_combines_lines_without_bypassing_guard():
    from core.absence_guard import (
        _SCOPED_LIMITATION,
        strip_uncovered_absence_claims,
    )

    reply = "> No emails from Example Supplier\n> were found."
    assert universal_absence_claims(reply) == [reply]
    assert uncovered_absence_claims(reply, "") == [reply]
    out = strip_uncovered_absence_claims(reply, "")
    assert out == f"> {_SCOPED_LIMITATION}"
    assert uncovered_absence_claims(out, "") == []

    two = ("> No emails from Example Supplier were found.\n"
           "> No matching records exist.")
    assert len(universal_absence_claims(two)) == 2
    assert strip_uncovered_absence_claims(two, "") == (
        f"> {_SCOPED_LIMITATION}\n> {_SCOPED_LIMITATION}")


def test_strip_keeps_setext_heading_as_a_separate_block():
    from core.absence_guard import (
        _SCOPED_LIMITATION,
        strip_uncovered_absence_claims,
    )

    reply = "Results\n=======\nNo matching records"
    assert universal_absence_claims(reply) == ["No matching records"]
    out = strip_uncovered_absence_claims(reply, "")
    assert out == f"Results\n=======\n{_SCOPED_LIMITATION}"
    assert uncovered_absence_claims(out, "") == []

    dashed = "Results\n-------\nNo matching records"
    assert strip_uncovered_absence_claims(dashed, "") == (
        f"Results\n-------\n{_SCOPED_LIMITATION}")


def test_quoted_headings_and_list_items_stay_separate_from_claims():
    from core.absence_guard import (
        _SCOPED_LIMITATION,
        _markdown_blocks,
        strip_uncovered_absence_claims,
    )

    reply = "> ## Results\n> No matching records"
    assert _markdown_blocks(reply) == [
        ("heading", "> ## Results\n"),
        ("blockquote", "> No matching records"),
    ]
    assert universal_absence_claims(reply) == ["> No matching records"]
    assert strip_uncovered_absence_claims(reply, "") == (
        f"> ## Results\n> {_SCOPED_LIMITATION}")

    listed = "> - Results\n> No matching files"
    assert strip_uncovered_absence_claims(listed, "") == (
        f"> - Results\n> {_SCOPED_LIMITATION}")

    bullets = "> - No matching records\n> - No matching files"
    assert universal_absence_claims(bullets) == [
        "> - No matching records",
        "> - No matching files",
    ]
    assert strip_uncovered_absence_claims(bullets, "") == (
        f"> - {_SCOPED_LIMITATION}\n> - {_SCOPED_LIMITATION}")

    wrapped = ("> No emails from Example Supplier\n"
               "> were found.")
    assert universal_absence_claims(wrapped) == [wrapped]
    assert strip_uncovered_absence_claims(wrapped, "") == (
        f"> {_SCOPED_LIMITATION}")

    wrapped_list = ("> - No emails from Example Supplier\n"
                    ">   were found.")
    assert universal_absence_claims(wrapped_list) == [wrapped_list]
    assert strip_uncovered_absence_claims(wrapped_list, "") == (
        f"> - {_SCOPED_LIMITATION}")
