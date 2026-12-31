"""Universal absence claims, and whether this turn's lookups cover them.

RCA 2026-09-17 answer-quality defects: a mailbox search for PRICE VIPUL
became "No file with that name exists in the system", and "None that we
sent" silently narrowed the user's scope to external recipients. A reply
may only assert absence about the scope it actually searched — this module
detects the universal phrasing and checks the delivered evidence block for
coverage, so the orchestrator can demand a scoped, honest restatement.

Direction semantics are part of the correction: an internal forward IS
sent by its sender, and one matching hit never proves no other match
exists.
"""

import re
from typing import List, Optional

from core.plan_relevance import content_tokens

#: Executed-lookup markers a LIVE evidence block carries. A block without
#: any of these (a failure note, a decline, empty) covers nothing.
_COVERAGE_MARKERS = (
    "LIVE TOOL RESULTS",
    "SEARCH RESULTS",
    "SQL RESULT",
    "FORMULAS FOR THE MATCHED ROW",
    "HISTORICAL CORRESPONDENCE",
    "FRESH DATA",
    "ingested mailbox",
    # datasets.find_all: an EXACT-COUNT scan over every cell — the strongest
    # scoped-absence evidence the catalog can produce (0 matches over a
    # complete scan proves the value is in no cell of what was scanned).
    "FIND ALL RESULTS",
)

#: Data/document verbs through which absence is asserted (2026-09-21 review
#: follow-up): "the workbook CONTAINS no sheet", "no email MENTIONS it",
#: "the attachment DOES NOT CONTAIN any clause". FIND and MATCH are
#: deliberately absent from the do-support form — "I did not find one" and
#: "the search did not match any rows" report the SEARCH's own behaviour,
#: which is the honest, already-scoped form.
_DATA_VERBS = (
    r"(?:contain(?:s|ed)?|includ(?:e|es|ed)|mention(?:s|ed)?|"
    r"holds?|held|shows?|showed|shown|lists?|listed)"
)

#: Universal absence phrasings. Each pattern captures nothing; the
#: SENTENCE carrying the match is the claim (that is what the reply must
#: rescope). Kept to clear universal forms — hedged phrasing ("I could not
#: find", "no results in the CRM search") is honest already and must not
#: trip a regeneration.
#: A claim ABOUT spreadsheet artifacts (rows/cells/sheets/the copy) —
#: covered only by spreadsheet-read evidence, never by mailbox hits.
_FILE_CLAIM_RE = re.compile(
    r"\b(?:rows?|workbooks?|spreadsheets?|excel|sheets?|cells?|"
    r"price\s*lists?|catalog(?:ue)?|saved\s+copy)\b", re.IGNORECASE)
_WORKBOOK_EVIDENCE_RE = re.compile(
    r"MATERIALIZED COPY|PER-ITEM OUTCOMES|Results from the saved copy|"
    r"saved copy of|indexed sheets|catalogued file|Workbook read:|"
    r"LIVE TOOL RESULTS \(datasets", re.IGNORECASE)

_ABSENCE_RES: List[re.Pattern] = [
    # "No file with that name exists in the system", "no matching records"
    re.compile(r"\bno\s+(?:\w+\s+){0,4}?(?:such|matching)\b", re.IGNORECASE),
    # "no spreadsheet cell contains X" / "no cells hold that value" — the
    # find_all phrasing (2026-09-20): absence asserted through a verb, which
    # none of the exist/found forms catch.
    re.compile(
        r"\bno\s+(?:\w+\s+){0,3}?cells?\b[^.!?]{0,60}?"
        r"\b(?:contain|contains|held|hold|holds|has|have|mention|mentions|"
        r"include|includes)\b",
        re.IGNORECASE),
    # "no emails/documents/files/records ... (exist|found|matched|mention...)"
    re.compile(
        r"\bno\s+(?:\w+\s+){0,3}?"
        r"(?:emails?|e-?mails?|files?|documents?|records?|messages?|"
        r"attachments?|workbooks?|spreadsheets?|scorecards?|quotes?)\b"
        r"[^.!?]{0,60}?\b(?:exists?|exist|found|in the system|available|"
        r"match(?:es|ed)?|" + _DATA_VERBS + r")\b",
        re.IGNORECASE),
    # "the workbook contains/holds/shows no X", "holds none of ..." —
    # absence through a data verb BEFORE the 'no' (2026-09-21): "PRICE VIPUL
    # contains no scorecard sheet" matched none of the no-noun forms above,
    # so that exact RCA over-claim shape shipped unguarded.
    re.compile(r"\b" + _DATA_VERBS + r"\s+(?:no|none)\b", re.IGNORECASE),
    # "the attachment does not contain/mention any X" — the do-support shape
    # of the same verb-mediated absence (find/match excluded on purpose).
    re.compile(
        r"\b(?:does|do|did|has|have|had)\s?(?:not|n'?t)\s+"
        + _DATA_VERBS + r"\b",
        re.IGNORECASE),
    # "no OTHER …", "no further …" — an explicit completeness claim about a set.
    # Review R2 (2026-09-17): "No other email carried it." was not recognised at
    # all, so the guard never examined it — an absence claim reaching no detector
    # is indistinguishable from a covered one.
    re.compile(
        r"\bno\s+(?:other|further|additional|more)\b",
        re.IGNORECASE),
    # "None that we sent", "nothing was attached", "neither was received".
    re.compile(
        r"\b(?:none|nothing|neither)\b[^.!?]{0,60}?\b"
        r"(?:was|were|has been|have been)?\s*"
        r"(?:sent|found|received|attached|uploaded|forwarded)\b",
        re.IGNORECASE),
    # "does not exist / doesn't exist"
    re.compile(r"\bdoes\s?not\s+exist\b|\bdoesn'?t\s+exist\b", re.IGNORECASE),
    # "I found no ..." / "no results found"
    re.compile(r"\bfound\s+no\b|\bno\s+results\b", re.IGNORECASE),
]

#: The one narrow exemption from the none/nothing/neither detector: an
#: ENTIRE sentence that reports the current chat draft's action status —
#: starting with "Nothing was" and listing actions — and ends with an
#: explicit current-draft marker. Historical time phrases, generic action
#: lists without that marker, and extra surrounding text keep the sentence
#: guarded.
_DRAFT_ONLY_ACTION_STATUS_RE = re.compile(
    r"^\s*Nothing\s+was\s+"
    r"(?:(?:published|submitted|sent|forwarded|changed|updated|saved)"
    r"(?:\s*(?:,\s*(?:(?:or|and|nor)\s+)?|(?:or|and|nor)\s+)"
    r"(?:published|submitted|sent|forwarded|changed|updated|saved))+)"
    r"\s*(?:[—–]|--?|[:;,])\s*"
    r"(?:this|it)\s+(?:is|remains)\s+"
    r"(?:(?:only|just|merely)\s+)?"
    r"(?:(?:a|an|the)\s+)?"
    r"(?:(?:chat[- ]?only)\s+)?"
    r"draft"
    r"(?:\s+for\s+(?:your\s+)?review)?"
    r"\s*[.!?]?\s*$",
    re.IGNORECASE)

#: Paired Markdown emphasis (bold/italic) that may wrap the action list or
#: the whole draft-status sentence. Normalization is used ONLY for the
#: draft-status exception match below; claim detection and all returned or
#: rewritten text keep the raw sentence.
_MD_EMPHASIS_RE = re.compile(
    r"(?<!\w)(\*\*\*|\*\*|\*|___|__|_)(?=\S)(.+?)(?<=\S)\1(?!\w)")


def _normalize_draft_markdown_emphasis(text: str) -> str:
    """Strip paired Markdown emphasis markers from a draft-status candidate."""
    previous = None
    while previous != text:
        previous = text
        text = _MD_EMPHASIS_RE.sub(r"\2", text)
    return text


_MD_CLOSE = r"[*_`\"')\]]"
_SENTENCE_SPLIT_RE = re.compile(
    r"(?:" +
    r"(?<=[.!?])|" +
    r"(?<=[.!?]" + _MD_CLOSE + r")|" +
    r"(?<=[.!?]" + _MD_CLOSE + _MD_CLOSE + r")|" +
    r"(?<=[.!?]" + _MD_CLOSE + _MD_CLOSE + _MD_CLOSE + r")" +
    r")\s+")
_SENTENCE_SPLIT_CAPTURE_RE = re.compile(
    r"((?:" +
    r"(?<=[.!?])|" +
    r"(?<=[.!?]" + _MD_CLOSE + r")|" +
    r"(?<=[.!?]" + _MD_CLOSE + _MD_CLOSE + r")|" +
    r"(?<=[.!?]" + _MD_CLOSE + _MD_CLOSE + _MD_CLOSE + r")" +
    r")\s+)")
_MARKUP_PREFIX_RE = re.compile(
    r"^(?:\s+|>\s?|#{1,6}\s+|(?:[-*+]|\d+[.)])\s+)+")
_INLINE_WRAP_RE = re.compile(r"^(\*\*|__|`|\*|_)(.+)\1$", re.DOTALL)
_MAX_CLAIMS = 3


#: A markdown TABLE row (or a table border). Table cells are EVIDENCE-
#: SHAPED content — the workbook answer's honest "no match" statuses are
#: REQUIRED rows, not prose assertions — and a table has no sentence
#: boundaries, so sentence-splitting turned an entire table into ONE
#: "sentence" and any single "no match" cell flagged the WHOLE table as
#: one absence claim. The deterministic strip then replaced the table
#: with boilerplate, deleting the answer (live 2026-10-03, the 8-machine
#: replay: the full results table was eaten; only the caveats tail
#: shipped). Claims are extracted from PROSE segments only; tables pass
#: through verbatim.
#: REPRESENTATION-INDEPENDENT TABLE DETECTION (2026-10-03 independence
#: audit): a results table reaches the guard in whichever form its
#: producer emitted — markdown pipes, ASCII grids, or HTML rows (the
#: email-canvas quoting path emits HTML). All share the property that
#: matters: cells are evidence-shaped (an honest "no match"/"out of
#: stock"/"not carried" status is a REQUIRED row) and the form has no
#: sentence boundaries, so sentence-splitting would fuse the whole
#: table into one "claim". Table lines are exempt from claim
#: extraction; prose between tables is still guarded.
_MARKDOWN_TABLE_LINE_RE = re.compile(r"^\s*(?:\||\+[-=])")
_HTML_TABLE_LINE_RE = re.compile(
    r"^\s*<\s*(?:/?t(?:able|head|body|r|h|d)\b|tr\b|td\b|th\b)",
    re.IGNORECASE,
)


def _is_table_line(line: str) -> bool:
    stripped = line.lstrip()
    return bool(
        _MARKDOWN_TABLE_LINE_RE.match(stripped)
        or _HTML_TABLE_LINE_RE.match(stripped))


def _is_mostly_html_table(sentence: str) -> bool:
    """Inline-HTML form: producers emit ``<table><tr><td>…`` as ONE line
    with no newlines, so line classification sees a prose-prefixed blob.
    Two or more cell tags in a "sentence" is a table (prose never does
    that) — exempt it like any table segment."""
    s = sentence.lower()
    return s.count("<td") + s.count("<th") >= 2


def _prose_and_tables(reply: str) -> List[tuple]:
    """Split ``reply`` into (is_table, text) segments, preserving order."""
    segments: List[tuple] = []
    current: List[str] = []
    current_is_table: Optional[bool] = None
    for line in str(reply or "").splitlines(keepends=True):
        is_table_line = _is_table_line(line)
        if current_is_table is None or is_table_line == current_is_table:
            current.append(line)
            current_is_table = is_table_line
        else:
            segments.append((current_is_table, "".join(current)))
            current = [line]
            current_is_table = is_table_line
    if current:
        segments.append((current_is_table, "".join(current)))
    return segments


_ATX_HEADING_RE = re.compile(r"^[ \t]{0,3}#{1,6}(?:[ \t]+|$)")
_LIST_ITEM_RE = re.compile(r"^[ \t]*(?:[-*+]|\d+[.)])(?:[ \t]+|$)")
_BLOCKQUOTE_RE = re.compile(r"^[ \t]{0,3}>")
_BLOCKQUOTE_PREFIX_RE = re.compile(r"^[ \t]*(?:>[ \t]?)*")
_SETEXT_UNDERLINE_RE = re.compile(r"^[ \t]{0,3}(?:=+|-+)[ \t]*$")


def _split_blockquote_prefix(line: str) -> tuple:
    """Return ``(prefix, inner_body)`` for a quoted line, else ``("", body)``.

    Consuming all nested quote markers before classification lets a quoted
    ATX heading or list item be recognized as its own structural block instead
    of being folded into the quoted paragraph that follows it.
    """
    body = line.rstrip("\r\n")
    if not _BLOCKQUOTE_RE.match(body):
        return "", body
    prefix_match = _BLOCKQUOTE_PREFIX_RE.match(body)
    prefix = prefix_match.group(0) if prefix_match else ""
    if ">" not in prefix:
        return "", body
    return prefix, body[len(prefix):]


def _markdown_line_kind(line: str) -> str:
    body = line.rstrip("\r\n")
    if not body.strip():
        return "blank"
    quote_prefix, inner_body = _split_blockquote_prefix(line)
    if quote_prefix:
        inner_kind = _markdown_line_kind(inner_body)
        if inner_kind in ("blank", "heading", "list_item"):
            return inner_kind
        return "blockquote"
    if _ATX_HEADING_RE.match(body):
        return "heading"
    if _LIST_ITEM_RE.match(body):
        return "list_item"
    return "text"


def _markdown_blocks(text: str) -> List[tuple]:
    """Split prose into structural Markdown blocks, preserving every byte.

    ATX or Setext headings and list items begin their own blocks even when
    wrapped in blockquote markers, and a blank line closes the current block.
    Consecutive ordinary quoted lines form one wrapped block (sentences are
    still split independently within it), and indented quoted continuations
    stay with the quoted list item they wrap. Ordinary continuation lines stay
    with the unquoted paragraph or list item they wrap, so soft-wrapped prose
    remains one detection unit rather than becoming separate claims per
    newline.
    """
    blocks: List[tuple] = []
    current_kind: Optional[str] = None
    current_lines: List[str] = []
    current_is_quoted_list = False

    def flush() -> None:
        nonlocal current_kind, current_lines, current_is_quoted_list
        if current_lines:
            blocks.append((current_kind, "".join(current_lines)))
            current_kind = None
            current_lines = []
            current_is_quoted_list = False

    lines = text.splitlines(keepends=True)
    i = 0
    while i < len(lines):
        line = lines[i]
        kind = _markdown_line_kind(line)
        quote_prefix, inner_body = _split_blockquote_prefix(line)
        i += 1
        next_line = lines[i] if i < len(lines) else None
        is_setext_heading = False
        if next_line is not None:
            if kind == "text" and not quote_prefix:
                is_setext_heading = bool(
                    _SETEXT_UNDERLINE_RE.match(next_line.rstrip("\r\n")))
            elif kind == "blockquote" and quote_prefix:
                next_prefix, next_inner = _split_blockquote_prefix(next_line)
                is_setext_heading = bool(
                    next_prefix
                    and _SETEXT_UNDERLINE_RE.match(next_inner))
        if is_setext_heading:
            flush()
            blocks.append(("heading", line + lines[i]))
            i += 1
            continue
        if kind == "blank":
            flush()
            if blocks and blocks[-1][0] == "blank":
                blocks[-1] = ("blank", blocks[-1][1] + line)
            else:
                blocks.append(("blank", line))
            continue
        if kind == "heading":
            flush()
            blocks.append(("heading", line))
            continue
        if kind == "blockquote" and quote_prefix:
            if current_kind == "blockquote":
                current_lines.append(line)
                continue
            if (current_kind == "list_item" and current_is_quoted_list
                    and inner_body[:1] in (" ", "\t")):
                current_lines.append(line)
                continue
            flush()
            current_kind = "blockquote"
            current_lines = [line]
            continue
        if kind in ("list_item", "blockquote"):
            flush()
            current_kind = kind
            current_lines = [line]
            current_is_quoted_list = bool(kind == "list_item" and quote_prefix)
            continue
        if kind == "text":
            if current_kind is None:
                current_kind = "paragraph"
                current_lines = [line]
            elif current_kind in ("paragraph", "list_item", "blockquote"):
                current_lines.append(line)
            else:
                flush()
                current_kind = "paragraph"
                current_lines = [line]
            continue
        # No other line kind should reach here; keep the line as prose.
        if current_kind is None:
            current_kind = "paragraph"
            current_lines = [line]
        else:
            current_lines.append(line)
    flush()
    return blocks


def universal_absence_claims(reply: str) -> List[str]:
    """Sentences in ``reply`` that assert absence universally, capped at
    ``_MAX_CLAIMS``. Empty list = nothing to guard. Markdown TABLE
    segments are exempt (see _TABLE_LINE_RE): their "no match" cells are
    the honest answer, not over-scope prose."""
    if not reply:
        return []
    out: List[str] = []
    for is_table, segment in _prose_and_tables(reply):
        if is_table:
            continue
        for kind, block in _markdown_blocks(segment):
            if kind == "blank":
                continue
            for sentence in _SENTENCE_SPLIT_RE.split(block):
                if len(out) >= _MAX_CLAIMS:
                    return out
                if not sentence or _is_mostly_html_table(sentence):
                    continue
                stripped = sentence.strip()
                if _DRAFT_ONLY_ACTION_STATUS_RE.match(
                        _normalize_draft_markdown_emphasis(stripped)):
                    continue
                for pat in _ABSENCE_RES:
                    if pat.search(sentence):
                        out.append(sentence.strip()[:200])
                        break
    return out


#: The lookup did NOT complete, so it cannot support an absence claim at all.
#: Covering a universal negative requires a search that FINISHED over the whole
#: scope; these say it did not.
_INCOMPLETE_COVERAGE_RE = re.compile(
    r"\b(failed|failure|error|denied|permission|unauthori[sz]ed|forbidden|"
    r"timed? ?out|timeout|aborted|could not (?:complete|run|search|reach)|"
    r"unavailable|not attempted|no lookup was attempted)\b",
    re.IGNORECASE,
)

#: Evidence says the search was PARTIAL or there is more to read — a page
#: boundary, truncation, or a next-page cursor. A first page cannot establish
#: that something exists nowhere.
_PARTIAL_COVERAGE_RE = re.compile(
    r"(next_page_token|next page|has_more|more rows matched|first page only|"
    r"truncated|\.\.\.\s*\d+ more|page \d+ of \d+|partial|incomplete)",
    re.IGNORECASE,
)

#: Evidence contains at least one actual RESULT — a positive hit contradicts an
#: absence claim about the same subject outright.
_POSITIVE_HIT_RE = re.compile(
    r"\b(\d+)\s+(?:result|match|hit|row|message)s?\b", re.IGNORECASE
)

#: The narrow datasets.find_all bridge: a standalone rendered zero-match
#: scan is the exact-count evidence for the value it searched. It is
#: deliberately STRUCTURAL — the claim sentence form, header value,
#: complete counts, and zero-match line must all line up exactly. No generic
#: marker, token overlap, or substring match can take this path.
_FIND_ALL_CLAIM_RE = re.compile(
    r"^\s*no\s+spreadsheet\s+cell\s+contains\s+(?P<value>.+?)\.\s*$",
    re.IGNORECASE)
_FIND_ALL_HEADER_RE = re.compile(
    r"^FIND ALL RESULTS \(datasets\.find_all, value='(?P<value>[^'\n]*)'\):$")
_FIND_ALL_COMPLETE_RE = re.compile(
    r"^\s{2}complete scan: [1-9]\d* file\(s\), [1-9]\d* sheet\(s\)$")
_FIND_ALL_ZERO_RE = re.compile(
    r"^\s{2}0 cell matches — the value appears in no cell of the "
    r"spreadsheet\(s\) scanned above\.$")

#: A block carrying the structured header is exact-count evidence. Such a
#: block may only be covered through the structural proof below — never by
#: the generic marker/token path.
_FIND_ALL_STRUCTURED_RE = re.compile(
    r"FIND ALL RESULTS \(datasets\.find_all,")


def _find_all_structural_block(tool_block: str) -> Optional[str]:
    """Return the exact rendered result, tolerating ONLY the exact
    ``_with_grounding`` suffix that Chat appends.

    This is deliberately not a general splitter: a suffix is removed only
    when the block ends with ``"\\n\\n" + _GROUNDING_RULE`` from
    ``core.chat_tool_planner``. The rule is imported lazily, and an
    unavailable import fails closed.
    """
    stripped = tool_block.rstrip("\n")
    if len(stripped.splitlines()) == 3:
        return stripped
    try:
        from core.chat_tool_planner import _GROUNDING_RULE
    except Exception:
        return None
    suffix = "\n\n" + _GROUNDING_RULE
    if not tool_block.endswith(suffix):
        return None
    candidate = tool_block[:-len(suffix)].rstrip("\n")
    if len(candidate.splitlines()) != 3:
        return None
    return candidate


def _find_all_exact_absence_covered(claim: str, tool_block: str) -> bool:
    """True only for the exact rendered zero-match scan of the claim's value.

    The block must be that one standalone result (three lines, no wrapper,
    no extra block) — or that result plus the exact ``_with_grounding``
    suffix Chat appends — with no file filter, positive hits, error,
    incomplete line, or missing/zero counts. The searched value must equal
    the value in the claim's exact "No spreadsheet cell contains <value>."
    form.
    """
    claim_match = _FIND_ALL_CLAIM_RE.match(claim)
    if not claim_match:
        return False
    structural = _find_all_structural_block(tool_block)
    if structural is None:
        return False
    lines = structural.splitlines()
    header = _FIND_ALL_HEADER_RE.match(lines[0])
    if not header or header.group("value") != claim_match.group("value"):
        return False
    return bool(
        _FIND_ALL_COMPLETE_RE.match(lines[1])
        and _FIND_ALL_ZERO_RE.match(lines[2]))


def _claims_covered(claim: str, tool_block: str) -> bool:
    """True only when the evidence SUPPORTS an absence claim over its scope.

    R2 (review 2026-09-17). The previous version accepted any block carrying a
    coverage marker plus ONE shared content token, so:

      * "The vendor scorecard workbook does not exist" passed against evidence
        reading "first page only; 1 result; next_page_token=abc" — a POSITIVE hit
        and an explicitly partial search;
      * "No file with that name exists in the system." passed against "file search
        failed with permission denied".

    Sharing a word proves neither absence nor exhaustiveness. Coverage is now
    derived from what the evidence says about the LOOKUP: it must have produced
    results without reporting a failure, and must not report itself as partial.
    Anything else — failed, denied, timed out, truncated, more pages, or nothing
    that positively establishes completion — is INCONCLUSIVE, which is the safe
    direction: an inconclusive lookup cannot license a universal negative.
    """
    if not tool_block:
        return False
    # The exact find_all sentence form is bridged ONLY by the strict
    # standalone shape. Any block carrying a datasets.find_all header is
    # gated here: a filter, extra/mixed content, wrong value, positive hit,
    # error, incomplete scan, missing counts, or another claim all stay
    # uncovered rather than falling through to legacy token rules.
    if _FIND_ALL_STRUCTURED_RE.search(tool_block):
        return _find_all_exact_absence_covered(claim, tool_block)
    if not any(m in tool_block for m in _COVERAGE_MARKERS):
        return False
    # FILE-EVIDENCE SCOPE (2026-10-01 live, replay-retry2 22:43): a
    # workbook absence claim ('no matching row in the saved copy')
    # shipped against MAILBOX evidence — token overlap ('copy') plus
    # generic coverage markers covered it, while the turn's reply
    # described a workbook search that never ran. A claim naming
    # spreadsheet artifacts is coverable only by spreadsheet-READ
    # evidence in the block; mailbox/document lines never cover it.
    if _FILE_CLAIM_RE.search(claim) and not _WORKBOOK_EVIDENCE_RE.search(
            tool_block):
        return False
    block = tool_block[:4000]
    # A failed/denied/timed-out lookup cannot support absence.
    if _INCOMPLETE_COVERAGE_RE.search(block):
        return False
    # A partial page or a continuation cursor cannot support absence.
    if _PARTIAL_COVERAGE_RE.search(block):
        return False
    claim_tokens = content_tokens(claim)
    if not claim_tokens:
        return True  # nothing specific asserted; cannot call it uncovered
    # content_tokens keeps _TOKEN_RE's edge characters, so a sentence-final
    # subject arrives as "rfq." while the evidence names "rfq" — an honest,
    # covered answer would be flagged purely on punctuation. Strip token-EDGE
    # punctuation on both sides (internal dots/dashes — "0.87", "wg-350" —
    # are untouched).
    claim_tokens = {t.strip("._+-") for t in claim_tokens}
    claim_tokens.discard("")
    block_tokens = {t.strip("._+-")
                    for t in content_tokens(block)}
    block_tokens.discard("")
    if not (claim_tokens & block_tokens):
        return False  # the evidence never speaks to this subject
    # A positive hit ABOUT THE CLAIM'S SUBJECT contradicts absence. "No other X"
    # against evidence that found exactly one X is not an over-scope negative —
    # it is contradicted by the result, so the guard must catch it (review R2).
    if re.search(r"\bno\s+(?:other|further|additional|more)\b", claim, re.IGNORECASE):
        return False
    hit = _POSITIVE_HIT_RE.search(block)
    if hit and int(hit.group(1)) > 0:
        # A hit is only exculpatory if the evidence does not speak to this claim's
        # subject; when the subject matches, a positive result refutes absence.
        return False
    return True


def uncovered_absence_claims(reply: str, tool_block: str) -> List[str]:
    """Absence claims this turn's evidence does NOT cover — the ones the
    reply may not ship as written."""
    return [c for c in universal_absence_claims(reply)
            if not _claims_covered(c, tool_block)]


#: The deterministic last resort. It must itself be honest AND must not trip
#: the absence detectors (checked against every _ABSENCE_RES pattern), or the
#: guard would re-flag its own fallback and loop.
_SCOPED_LIMITATION = (
    "I did not find one in what this turn actually searched, and I can't "
    "rule out places that were not searched.")


def _split_sentence_decoration(raw: str) -> tuple:
    """Split a raw sentence chunk into (prefix, core, suffix) so a rewrite
    touches only the sentence text and preserves surrounding whitespace,
    newlines, and markdown scaffolding (headings, bullets, emphasis).

    Block boundaries are established before sentence splitting by
    :func:`_markdown_blocks`; this helper only removes the leading markup
    of that one block and never treats an earlier line as a prefix.
    """
    end = len(raw)
    while end > 0 and raw[end - 1].isspace():
        end -= 1
    content = raw[:end]
    suffix = raw[end:]
    prefix = ""
    marker = _MARKUP_PREFIX_RE.match(content)
    if marker and marker.end() < len(content):
        prefix += content[:marker.end()]
        content = content[marker.end():]
    wrapped = _INLINE_WRAP_RE.match(content)
    if wrapped:
        prefix += wrapped.group(1)
        suffix = wrapped.group(1) + suffix
        content = wrapped.group(2)
    return prefix, content, suffix


def strip_uncovered_absence_claims(reply: str, tool_block: str) -> str:
    """Deterministic last resort: replace each uncovered universal absence
    sentence with a scoped limitation.

    The corrective regeneration is best-effort — the provider can 401,
    time out, or RETURN ANOTHER over-claim. The invariant (no unsupported
    universal absence ships) must not depend on the model cooperating, so
    when the regenerated text still carries uncovered claims (or there was
    no regeneration), this rewrites the offending sentences in place and
    leaves everything else untouched. Each sentence is tested individually,
    so the _MAX_CLAIMS cap of :func:`universal_absence_claims` does not
    leak into here.

    Replacement preserves the original separators, newlines, and markdown
    around the replaced sentence; tables pass through verbatim.
    """
    if not reply:
        return reply
    out: List[str] = []
    changed = False
    for is_table, segment in _prose_and_tables(reply):
        if is_table:
            out.append(segment)
            continue
        for kind, block in _markdown_blocks(segment):
            if kind == "blank":
                out.append(block)
                continue
            parts = _SENTENCE_SPLIT_CAPTURE_RE.split(block)
            for i in range(0, len(parts), 2):
                raw = parts[i]
                if not raw or not raw.strip():
                    continue
                if _is_mostly_html_table(raw):
                    continue
                prefix, core, suffix = _split_sentence_decoration(raw)
                if not core.strip():
                    continue
                quote_prefix, _ = _split_blockquote_prefix(raw)
                candidate = quote_prefix + core
                if uncovered_absence_claims(candidate, tool_block):
                    parts[i] = prefix + _SCOPED_LIMITATION + suffix
                    changed = True
            out.append("".join(parts))
    if not changed:
        return reply
    return "".join(out)


def absence_correction_message(claims: List[str],
                               sources_block: str = "") -> str:
    """The corrective system message for uncovered absence claims."""
    cited = " ".join(claims[:2])
    msg = (
        "ABSENCE CLAIM NOT COVERED BY THIS TURN'S LOOKUPS: your reply stated "
        f"\"{cited}\". The evidence retrieved this turn does not verify that "
        "absence, so regenerate the SAME answer with the claim scoped to what "
        "was actually checked — e.g. \"I did not find one in <what this turn "
        "searched>\" — and never as a universal statement about the system. "
        "Two scope rules: an internal forward is still SENT by its sender, so "
        "do not narrow \"we sent\" to external recipients only; and finding "
        "one match never proves no other match exists. Do not claim a file or "
        "record does not exist."
    )
    if sources_block:
        msg += f" {sources_block}"
    return msg
