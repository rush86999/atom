# -*- coding: utf-8 -*-
"""Target-set resolution for follow-up asks (2026-09-30).

The architectural defect this module exists for (owner analysis of the
2026-09-30 'check the other machinery' incident): the app mistook
"related to the previous task" for "repeat the previous task."
``_resolve_active_items`` inherits the previous objective's items when
the current message names no explicit codes — correct for "check those
again", wrong for "check the OTHER machinery", which is a CONTRASTIVE
reference: same domain, different target set. The distinction must be
made BEFORE retrieval, and when it cannot be made the turn must ASK,
not silently inherit.

Design (per the owner's directive — a general mechanism, not a regex
for one sentence):

1. DETECT the contrastive grammar generically: "the other <NP>",
   "the rest of <NP>", "the remaining <NP>", "everything/all <NP>
   except|besides|other than <NP>", "not <NP>". The category noun is
   never matched against a fixed list — any noun phrase qualifies.
2. RESOLVE the base set against TYPED candidates, in authority order:
   the conversation's canvas/draft item list (the quote the user is
   looking at), then the stored objective's items. Resolution must be
   unambiguous: when the candidates disagree and neither contains the
   other, the turn clarifies instead of guessing.
3. APPLY the contrast semantics: the base set minus what the
   conversation already served and minus anything the message itself
   excludes. An empty result clarifies (a one-item set has no
   "others").
4. FAIL CLOSED: every unresolved shape returns ``{"kind": "clarify"}``
   with the question to ask — the caller must NOT run a read on
   inherited items.

Pure functions only: no retrieval, no DB, no LLM. The orchestrator
supplies candidate sets extracted from ITS state (canvas body, stored
task, last delivered result); this module decides.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

__all__ = [
    "detect_contrastive_reference",
    "extract_items_from_text",
    "resolve_target_set",
]

# CONTRASTIVE GRAMMAR (generic across category nouns and domains).
# Group names: cat = the category noun phrase; excl = explicitly
# excluded items ("except the 381"). The markers are the closed set;
# the noun phrase is open.
_CONTRASTIVE_RE = re.compile(
    r"\b(?:the\s+)?(?:other|remaining|rest\s+of\s+the|remaining)\s+"
    r"(?P<cat>[a-z][a-z0-9 &/'-]{2,40})"
    r"|\b(?:all|everything|the\s+rest)(?:\s+[a-z][a-z0-9 &/'-]{2,40})?"
    r"\s+(?:except|besides|but|other\s+than|apart\s+from)\s+(?P<excl1>.{2,60})"
    r"|\b(?:not|excluding|without)\s+(?P<excl2>the\s+.{2,60})",
    re.IGNORECASE,
)

# Words that end the category noun phrase.
_CAT_STOP = re.compile(
    r"\s+(?:in|on|from|of|for|with|against|to|and\s+verify|and\s+check|"
    r"and\s+see|then|please|now)\b", re.IGNORECASE)

# Omission verbs under negation ask for the contrast rather than negating
# it ("do not skip the other machines"). Closed set, matched only inside
# the bounded negative-verb frame below.
_OMISSION_VERB = r"(?:skip|ignore|omit|exclude|forget)"

# Narrow negation frames that make a following "other" phrase a negated
# alternative rather than a request for a contrasting set. Punctuation
# ends the frame so a later real contrast is not swallowed. The
# no-X-or-other frame allows at most six intervening words.
_NEGATED_OTHER_RE = re.compile(
    r"(?:"
    r"\b(?:no|not)\s+"
    r"|\bwithout\s+(?:(?:any|the)\s+)?"
    r"|\bno\s+(?:[a-z0-9][a-z0-9&/'-]*\s+){0,5}"
    r"[a-z0-9][a-z0-9&/'-]*\s*,?\s+or\s+(?:(?:any|the)\s+)?"
    r"|\b(?:do|does|did|would|could|should|will|can|must|may|might)\s+not"
    r"(?!(?:\s+[a-z][a-z0-9&/'-]*){0,3}\s+" + _OMISSION_VERB + r"\b)"
    r"(?:\s+[a-z][a-z0-9&/'-]*){0,3}\s+"
    r"|\b(?:don['’]t|doesn['’]t|didn['’]t|won['’]t|wouldn['’]t|"
    r"couldn['’]t|shouldn['’]t|can['’]t|cannot|mustn['’]t)"
    r"(?!(?:\s+[a-z][a-z0-9&/'-]*){0,3}\s+" + _OMISSION_VERB + r"\b)"
    r"(?:\s+[a-z][a-z0-9&/'-]*){0,3}\s+"
    r")\Z",
    re.IGNORECASE,
)

# An excl2 phrase starting with "the other" is the negated "other"
# marker itself, not a named exclusion such as "the M-1".
_NEGATED_EXCL2_OTHER_RE = re.compile(r"^the\s+other\b", re.IGNORECASE)


_NEGATION_SCOPE_CHARS = 160


def _is_negated_other(text: str, other_start: int) -> bool:
    start = max(0, other_start - _NEGATION_SCOPE_CHARS)
    if start > 0 and text[start - 1].isalnum() and text[start].isalnum():
        # Move past the cut word so the slice never starts inside a word.
        next_space = text.find(" ", start, other_start)
        if next_space == -1:
            return False
        start = next_space + 1
    return _NEGATED_OTHER_RE.search(text[start:other_start]) is not None


def detect_contrastive_reference(text: str) -> Optional[Dict[str, str]]:
    """The contrastive marker and category in `text`, or None.

    Returns ``{"marker": ..., "category": ..., "excluded_text": ...}``.
    Purely grammatical — resolution against candidate sets happens in
    :func:`resolve_target_set`.
    """
    t = " ".join(str(text or "").split())
    if not t:
        return None
    pos = 0
    while True:
        m = _CONTRASTIVE_RE.search(t, pos)
        if m is None:
            return None
        excluded_text = (m.group("excl1") or m.group("excl2") or "").strip()
        negated_excl2 = (
            _NEGATED_EXCL2_OTHER_RE.match(excluded_text)
            if m.group("excl2") else None
        )
        if negated_excl2:
            # Skip past the negated "other" marker itself, keeping any
            # later contrast (and any text the greedy excl2 swallowed).
            pos = m.start("excl2") + negated_excl2.end()
            continue
        if excluded_text or not _is_negated_other(t, m.start()):
            break
        # Retry past the negated marker but before its category phrase,
        # so a later contrast inside the same broad category is found.
        pos = m.start("cat") if m.group("cat") else m.end()
    cat = (m.group("cat") or "").strip()
    if not cat and not excluded_text:
        return None
    if cat:
        stop = _CAT_STOP.search(cat)
        if stop:
            cat = cat[:stop.start()].strip()
    marker = "except" if excluded_text else "other"
    return {
        "marker": marker,
        "category": cat,
        "excluded_text": excluded_text,
    }


_ITEM_RUN_BOUNDARY_RE = re.compile(r"[.;!?\n:]")


def _item_run(text: str, start: int) -> str:
    """The comma/and/or enumeration around ``start``.

    A colon introduces a list, semicolon/sentence punctuation ends it.  This
    is what separates an IDENTIFIER LIST from a quantity phrase in the same
    sentence: 'prices: 381, U-22, 622' is a list, 'packs of 10, 12 and 20'
    is a count run whose first numeric is not a list member.
    """
    left = 0
    for match in _ITEM_RUN_BOUNDARY_RE.finditer(text, 0, start):
        left = match.end()
    right_match = _ITEM_RUN_BOUNDARY_RE.search(text, start)
    right = right_match.start() if right_match else len(text)
    return text[left:right].strip()


def _run_separator_before(run: str, token_start: int) -> bool:
    before = run[:token_start]
    return bool(
        not before.strip()
        or re.search(r"[,;]\s*$|\b(?:and|or)\s*$", before, re.IGNORECASE)
    )


def _run_separator_after(run: str, token_end: int) -> bool:
    after = run[token_end:]
    return bool(
        not after.strip()
        or re.match(
            r"\s*[,;]|\s+\b(?:and|or)\b|"
            r"\s+\b(?:in|on|from|for|at|within|inside|per)\b",
            after, re.IGNORECASE)
    )


# Filename grammar mirroring workbook_read_artifact.extract_targets so a
# filename can never leak into the dedicated digit-less scanner.
_FILENAME_RE = re.compile(
    r"\b(?:[A-Z0-9][A-Za-z0-9_()'\-]*"
    r"(?:\s+[A-Z0-9][A-Za-z0-9_()'\-]*){0,6})"
    r"\.(?:xlsx|xls|xlsm|csv|tsv|pdf|docx?|pptx?|txt|md|json)\b"
)

# Ordinary hyphenated English prose that can appear title-cased at the start
# of a sentence; never business vocabulary.
_DIGITLESS_PROSE = frozenset({
    "well-known", "follow-up", "up-to-date", "so-called",
    "state-of-the-art", "e-mail",
})


def extract_items_from_text(text: str) -> List[str]:
    """Model/item codes in a text, via the workbook extractor.

    Used on canvas/draft bodies (typed candidate base sets) and on the
    user's message (items the message itself names, e.g. after
    'except'). Canvas markup is cleaned first: HTML tags stripped,
    common entities decoded, and the backslash-uXXXX escapes JSON embedding
    leaves in stored bodies normalized (live 2026-10-01: a real quote
    canvas yielded 'u20135'/'u20138' junk items from encoded en-dashes).
    Multi-word PROSE fragments (product descriptions, company names,
    header text) are not item codes — only single tokens and short
    alphanumeric codes survive; the tokens that matter ('No. 381',
    'U-22', 'GSL48-16') all do. Deduplicates case-insensitively,
    preserves order.
    """
    from core.workbook_read_artifact import extract_targets

    cleaned = re.sub(r"<[^>]+>", " ", str(text or ""))
    cleaned = (cleaned.replace("&nbsp;", " ").replace("&amp;", "&")
               .replace("&#8211;", "-").replace("&ndash;", "-")
               .replace("&mdash;", "-").replace("&rsquo;", "'"))
    cleaned = re.sub(r"u20[0-9a-fA-F]{2}", "-", cleaned)
    raw_items = extract_targets(cleaned, [], [])


    # IDENTITY-SHAPE RULES (2026-10-01 live finding on the quote
    # canvas): '36' in 'Roper Whitney 36" No. 381' is a SPECIFICATION,
    # not an item — the read then probed a bare '36' and matched every
    # sheet containing 36 anywhere. Domain-neutral signals:
    #   1. IDENTIFIER-PREFIXED tokens are items regardless of shape
    #      (No. 381, SKU 12, Model 7 — cross-domain conventions).
    #   2. ALPHANUMERIC-MIXED tokens are items (U-22, SLE24-16, R-102).
    #   3. Bare numerics are items only when >= 4 digits (real numeric
    #      SKUs) OR when they are members of an explicit identifier list
    #      that also carries an identity-shaped item ('381, U-22, 622').
    #      A count phrase is not a list: 'packs of 10, 12 and 20' has no
    #      identity anchor and stays out.
    # (Unit-marked specs are already gone: '36"' style tokens do not
    # survive markup cleanup as bare item candidates.)
    identifier_prefix = re.compile(
        r"(?:\bno\.?|\bmodel\b|\bsku\b|\bpart(?:\s+no)?|"
        r"\bitem\b|\bcode\b|\bm/n\b|\bp/n\b|\bref\.?)\s*$",
        re.IGNORECASE)

    def _prefixed(token: str) -> bool:
        pos = cleaned.find(token)
        window = cleaned[max(0, pos - 12):pos] if pos >= 0 else ""
        return bool(identifier_prefix.search(window))

    def _identity_anchor(token: str) -> bool:
        m = re.search(r"\d+", token)
        if not m:
            return False
        return bool(
            re.search(r"[A-Za-z]", token)
            or len(m.group(0)) >= 4
            or _prefixed(token)
        )

    anchors = [
        str(item).strip() for item in raw_items
        if str(item).strip() and _identity_anchor(str(item).strip())
    ]

    def _listed_numeric(token: str) -> bool:
        if not anchors:
            return False
        for match in re.finditer(
                rf"(?<![A-Za-z0-9]){re.escape(token)}(?![A-Za-z0-9])",
                cleaned):
            run = _item_run(cleaned, match.start())
            run_start = cleaned.find(run)
            if run_start < 0:
                continue
            token_start = match.start() - run_start
            token_end = token_start + len(token)
            if not (_run_separator_before(run, token_start)
                    and _run_separator_after(run, token_end)):
                continue
            # The list must carry an identity-shaped companion; a run of
            # bare numbers is a count/quantity domain, not an item list.
            if any(
                anchor != token and re.search(
                    rf"(?<![A-Za-z0-9]){re.escape(anchor)}"
                    rf"(?![A-Za-z0-9])", run, re.IGNORECASE)
                for anchor in anchors
            ):
                return True
        return False

    # DIGITLESS IDENTITY CODES (Q2-S1): hyphenated codes whose segments are
    # each capitalized/all-caps ('DAKE-TEST-A', 'Acme-Reagent-Kit',
    # 'ABC-DEF') are identifiers even without a digit. Lowercase hyphenated
    # prose ('follow-up', 'e-mail', 'up-to-date', 'well-known') fails the
    # per-segment capitalization test and stays out. Single-letter-only
    # segments ('A-B') are geometry/axis labels, not codes, while a code
    # such as 'DAKE-TEST-A' keeps its one-letter tail.
    def _digitless_code(token: str) -> bool:
        if not token or not token.isascii() or re.search(r"\d", token):
            return False
        parts = token.split("-")
        if token.lower() in _DIGITLESS_PROSE:
            return False
        return (
            len(parts) >= 2
            and all(part and part[:1].isupper() for part in parts)
            and not all(len(part) == 1 for part in parts)
        )

    # Blank extension-ful filenames before the digit-less scan; preserve
    # string length so match offsets stay comparable with raw_items.
    scanner_text = _FILENAME_RE.sub(
        lambda match: " " * len(match.group(0)), cleaned)

    digitless_matches = [
        (match.start(), match.group(0))
        for match in re.finditer(
            r"(?<![A-Za-z0-9_-])[A-Za-z]+(?:-[A-Za-z]+)+(?![A-Za-z0-9_-])",
            scanner_text)
        if _digitless_code(match.group(0))
    ]

    def _text_position(item: str, fallback: int) -> int:
        pos = cleaned.find(item)
        if pos < 0:
            pos = cleaned.lower().find(item.lower())
        return pos if pos >= 0 else len(cleaned) + fallback

    # Emit digit-bearing and digit-less candidates together in text order.
    ordered = [
        (_text_position(str(item).strip(), index), index, str(item).strip())
        for index, item in enumerate(raw_items)
    ]
    offset = len(ordered)
    ordered.extend(
        (pos, offset + index, item)
        for index, (pos, item) in enumerate(digitless_matches)
    )
    ordered.sort(key=lambda entry: (entry[0], entry[1]))

    out: List[str] = []
    seen = set()
    for _pos, _order, item in ordered:
        token = str(item).strip()
        if len(token) > 18 or (
                " " in token and not re.search(r"\d", token)):
            continue
        m = re.search(r"\d+", token)
        if not m:
            if not _digitless_code(token):
                continue
            key = token.lower()
            if key and key not in seen:
                seen.add(key)
                out.append(token)
            continue
        core = m.group(0)
        prefixed = _prefixed(token)
        mixed_alnum = bool(re.search(r"[A-Za-z]", token))
        if (not mixed_alnum and len(core) < 4 and not prefixed
                and not _listed_numeric(token)):
            continue
        key = token.lower()
        if key and key not in seen:
            seen.add(key)
            out.append(token)
    # NAMED-PROSE SUBJECT FALLBACK (2026-10-08 Cedarberg defect): a
    # message like "find the price for a Cedarberg 60-ton press brake"
    # carries no code-shaped tokens — extract_targets may return a
    # partial fragment ('a Cedarberg') that the identity rules filter
    # out, leaving []. The user's named subject must survive as a
    # search term. Generic lookup language, not business vocabulary.
    if not out:
        import re as _re

        _m = _re.search(
            r'(?:price|cost|date|value|status|review)[ ]+'
            r'(?:for|of)[ ]+(?:a|an|the)?[ ]*'
            r'(.+?)(?:[ ]+(?:in|from|within|inside)[ ]|[?]|$|[.])',
            cleaned, _re.IGNORECASE)
        if not _m:
            _m = _re.search(
                r'(?:find|look[ ]?up|search[ ]+for|check)[ ]+'
                r'(?:the[ ]+)?(?:price[ ]+)?(?:for[ ]+)?(?:a|an|the)?[ ]*'
                r'(.+?)(?:[ ]+(?:in|from|within|inside)[ ]|[?]|$|[.])',
                cleaned, _re.IGNORECASE)
        if _m:
            subject = _m.group(1).strip().rstrip('.,;:')
            if len(subject) >= 3 and subject.lower() not in (
                    "price", "cost", "item", "the", "a", "an", "date",
                    "value", "status", "review", "workbook", "file"):
                out = [subject]
    return out


#: Outcome-referenced subsets: 'the ones not found', 'the missing
#: machinery', 'the incomplete ones', 'the ones without prices' — the
#: user points at a RESULT STATE of the conversation's own reads instead
#: of naming items. Deterministic floor; the statuses map to the read's
#: identity statuses ('none' = absent in the artifact's vocabulary).
_OUTCOME_SUBSET_RE = re.compile(
    r"\b(?:ones?|items?|machinery|machines?|models?|parts?|prices?|"
    r"pricing)\b"
    r"[^.;!?\n]{0,30}\b(?:not\s+found|missing|absent|incomplete|"
    r"not\s+complete|without\s+prices?|unpriced|still\s+open|"
    r"unresolved|outstanding|nothing\s+(?:was\s+|were\s+|is\s+|are\s+)?"
    r"found|not\s+resolved|no\s+result)\b"
    r"|\b(?:not\s+found|missing|absent|incomplete|not\s+complete|"
    r"unpriced|still\s+open|unresolved|outstanding|"
    r"nothing\s+(?:was\s+|were\s+|is\s+|are\s+)?found|not\s+resolved|"
    r"no\s+result)\b"
    r"[^.;!?\n]{0,20}\b(?:ones?|items?|machinery|machines?|models?|"
    r"parts?|prices?|pricing)\b"
    r"|\bwhat\s+machinery\s+was\s+not\s+found\b",
    re.IGNORECASE,
)


def outcome_referenced_items(
    message: str,
    conversation_id: Optional[str] = None,
) -> List[str]:
    """The items a result-state reference points at ('the ones not
    found') — resolved from the conversation's durable read outcomes,
    never from the user re-typing codes. Absent items first (that is
    what 'not found' means), then ambiguous (unconfirmed — 'incomplete'
    covers them); found-only items never ride. [] when the message
    carries no outcome reference or the ledger holds no outcomes
    (fail-closed: the normal lanes own the turn)."""
    if not _OUTCOME_SUBSET_RE.search(message or ""):
        return []
    if not conversation_id:
        return []
    try:
        from core import dialogue_state as _ds

        outcomes = _ds.active_item_outcomes(conversation_id)
    except Exception:  # noqa: BLE001 — ledger optional
        return []
    absent = [i for i, s in outcomes.items() if s == "none"]
    ambiguous = [i for i, s in outcomes.items() if s == "multiple"]
    # preserve the objective's order when available
    try:
        order = [
            i for i in _ds.active_objective_items(conversation_id)]
    except Exception:  # noqa: BLE001
        order = []
    rank = {i: n for n, i in enumerate(order)}
    absent.sort(key=lambda i: rank.get(i, 10_000))
    ambiguous.sort(key=lambda i: rank.get(i, 10_000))
    return absent + ambiguous


def resolve_target_set(
    message: str,
    *,
    canvas_items: Optional[Sequence[str]] = None,
    prior_items: Optional[Sequence[str]] = None,
    last_served_items: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Resolve a contrastive follow-up to the concrete set it refers to.

    Returns one of:

    - ``{"kind": "none"}`` — the message is not contrastive; the caller
      keeps its normal item resolution.
    - ``{"kind": "resolved", "items": [...], "origin": "canvas" |
      "prior_objective", "base_size": n, "excluded": [...]}`` — the set
      to investigate, replacing any inherited items.
    - ``{"kind": "clarify", "question": str, "candidate_sets": {...}}``
      — the target set could not be resolved unambiguously; the caller
      must ask, NOT read.

    "Other/remaining/rest" semantics: base minus the items the
    conversation already served (``last_served_items``) minus items the
    message itself names or excludes.
    """
    contrast = detect_contrastive_reference(message)
    if contrast is None:
        return {"kind": "none"}

    canvas = [str(i).strip() for i in (canvas_items or []) if str(i).strip()]
    prior = [str(i).strip() for i in (prior_items or []) if str(i).strip()]
    served = [str(i).strip() for i in (last_served_items or [])
              if str(i).strip()]

    def _norm(items: Sequence[str]) -> List[str]:
        seen: set = set()
        out: List[str] = []
        for i in items:
            key = re.sub(r"[\s._-]+", "", i.lower())
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(i)
        return out

    def _matches_any(norm: str, excluded: set) -> bool:
        # Subsumption both ways with a length floor: the served item may
        # be spelled shorter ("381") than the base item ("No. 381") or
        # longer; a 2-char floor keeps "38" from excluding "381".
        for ex in excluded:
            if norm == ex or (len(ex) >= 2 and ex in norm) or (
                    len(norm) >= 2 and norm in ex):
                return True
        return False

    canvas_n, prior_n = _norm(canvas), _norm(prior)

    # BASE PRECEDENCE (2026-10-01 live finding): the CANVAS — the live
    # document the user is looking at — is the authoritative base when
    # it carries a real item list; the prior objective is HISTORY (and
    # can be stale: a superseded extraction-era set once outranked the
    # fresh draft purely by being larger, re-importing its junk). The
    # objective is the fallback when no canvas list exists. Disjoint
    # sets do not clarify here: with the draft open, 'the other
    # machinery' means the draft's.
    if len(canvas_n) >= 2:
        base, origin = canvas, "canvas"
    elif len(prior_n) >= 2:
        base, origin = prior, "prior_objective"
    else:
        # No candidate base can give an "other" — asking beats reading
        # the one item the user explicitly moved past.
        return {
            "kind": "clarify",
            "question": (
                "Which items should I check? I don't have a list of "
                "other items to work from in this conversation yet."),
            "candidate_sets": {},
        }

    base_norms = _norm(base)

    def _message_exclusions() -> set:
        """Items of THIS base the message itself names or excludes.

        Two lanes, unioned: the item extractor (identifier-prefixed,
        alnum-mixed, bare >=4 digits) and BASE-AWARE LITERAL MATCHING
        (2026-10-01 flagged gap): 'except 622' names a bare 3-digit code
        the extractor deliberately drops — but we are not mining new
        items here, we are recognizing which KNOWN base items the user
        moved past, so a word-boundary literal hit on a base item counts.
        This cannot reopen the '36' junk class: only tokens that ARE
        base items match.
        """
        out: set = set()
        for item in extract_items_from_text(message):
            out |= set(_norm([item]))
        for item in extract_items_from_text(
                contrast.get("excluded_text") or ""):
            out |= set(_norm([item]))
        span = f"{message} {contrast.get('excluded_text') or ''}"
        for i, n in zip(base, base_norms):
            if not i or not n or n in out:
                continue
            if re.search(
                    rf"(?<![\w-]){re.escape(str(i))}(?![\w-])",
                    span, re.IGNORECASE):
                out.add(n)
        return out

    excluded_norm = set(_norm(served)) | _message_exclusions()

    resolved = [
        i for i, n in zip(base, base_norms)
        if not _matches_any(n, excluded_norm)]

    if not resolved:
        # REFRESH-OPERATIVE RE-CHECK (2026-10-01 live, e2e replay): an
        # EXPLICIT re-retrieval / source-freshness request over a set we
        # just served is a RE-CHECK of that set against the latest
        # source — not a request for new items. Live: 'check the other
        # machinery from price list and verify if any pricing needs to
        # be updated from latest pricing data' arrived right after the
        # full 8-item set was served; 'other' made it contrastive, the
        # whole base was already served, and the clarify branch answered
        # 'which other items should I check?' — a question the user did
        # not ask, while their re-verification never ran. When the
        # message itself asks for the re-check, resolve to the base
        # minus only the items the MESSAGE names/excludes.
        try:
            from core.pending_file_task import (
                is_retrieval_refresh_request,
            )

            if is_retrieval_refresh_request(message):
                _msg_excluded = _message_exclusions()
                recheck = [
                    i for i, n in zip(base, base_norms)
                    if not _matches_any(n, _msg_excluded)]
                if recheck:
                    return {
                        "kind": "resolved",
                        "items": recheck,
                        "origin": f"{origin}_recheck",
                        "base_size": len(base),
                        "excluded": [i for i, n in zip(base, base_norms)
                                     if _matches_any(n, _msg_excluded)],
                    }
        except Exception:  # noqa: BLE001 — clarify remains the floor
            pass
        return {
            "kind": "clarify",
            "question": (
                "That set only contained the item(s) we just covered — "
                "which other items should I check?"),
            "candidate_sets": {origin: list(base)},
        }
    return {
        "kind": "resolved",
        "items": resolved,
        "origin": origin,
        "base_size": len(base),
        "excluded": [i for i, n in zip(base, base_norms)
                     if _matches_any(n, excluded_norm)],
    }
