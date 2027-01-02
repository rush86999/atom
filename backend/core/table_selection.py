"""General table selection over a bound, materialized dataset.

This is the operation boundary the core workspace needs: "list these columns
for rows matching this condition" is a SELECTION, not an item lookup and not
an aggregate. Nothing here knows a business domain:

* which columns to return comes from the sheet's own headers named in the ask;
* the predicate comes from a header/value comparison or a recorded cell value;
* identifiers, row references and cells are read from the authoritative frame
  after the SQL has selected row identities only.

The SQL is validated with the same read-only rules as the aggregate lane.
The rendered table is built from the validated rows, so a model-written table
can never become the delivered factual result.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

SHEET_ROW_COL = "__sheet_row"
MAX_SELECT_ROWS = 200

_SELECTION_VERB_RE = re.compile(
    r"\b(?:list|show|display|return|select|extract|give\s+me|pull|filter)\b",
    re.IGNORECASE,
)
_ROW_WORD_RE = re.compile(r"\b(?:rows?|records?|entries?|lines?)\b", re.IGNORECASE)
_FILTER_WORD_RE = re.compile(r"\b(?:for|where|with|whose)\b", re.IGNORECASE)
_COLUMN_WORD_RE = re.compile(r"\bcolumns?\b", re.IGNORECASE)
_CALC_WORD_RE = re.compile(
    r"\b(?:total|totals|subtotal|subtotals|sum|sums|count|counts|"
    r"how\s+many|aggregate|aggregates|calculate|calculation|average|mean|"
    r"median|min|max|minimum|maximum)\b",
    re.IGNORECASE,
)
# Row/column nouns that are the bounded object of an explicit negative
# write constraint do not make the turn a selection request. Coordinated
# verbs/objects inside that constraint are bounded and stay within a clause.
_WRITE_VERB = (
    r"(?:modify|modifying|change|changing|edit|editing|update|updating|"
    r"alter|altering|overwrite|overwriting|write|writing|delete|deleting|"
    r"insert|inserting|append|appending|add|adding|create|creating|"
    r"remove|removing|replace|replacing)"
)
_ROW_COL_OBJECT = (
    r"(?:(?:the|any|existing|source)\s+){0,3}"
    r"(?:rows?|records?|entries?|lines?|columns?)\b"
)
_COORD_SEP = r"(?:\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+)"
# A coordinated lead-in may not cross a selection verb, a row/column noun,
# or contrast "but": the lead must never swallow the selection's own object
# or a positive ask.
_NEG_LEAD_WORD = (
    r"(?!(?:but|list|show|display|return|select|extract|give|pull|filter"
    r"|rows?|records?|entries?|lines?|columns?)\b)"
    r"[A-Za-z0-9][\w'’-]*"
)
_NEG_LEAD_WORD_SEP = (
    rf"{_NEG_LEAD_WORD}"
    r"(?:\s*,\s*(?:(?:and|or)\s+)?|\s+(?:(?:and|or)\s+)?)"
)
# The explicit negated "return/give anything or" form is bounded and belongs
# to the lead; ordinary selection verbs remain excluded from _NEG_LEAD_WORD.
_NEG_LEAD_ITEM = (
    r"(?:(?:return|give)\s+anything\s*,?\s*(?:or|and)\s+"
    rf"|{_NEG_LEAD_WORD_SEP})"
)
# A single bounded tail: each coordinated item is either a write verb with
# its object or an object, never a nested repetition of object lists.
_NEG_WRITE_ITEM = (
    rf"(?:{_WRITE_VERB}\s+{_ROW_COL_OBJECT}|{_ROW_COL_OBJECT})"
)
_NEGATED_WRITE_SELECTION_RE = re.compile(
    r"\b(?:do\s+not|never|don['’]t|must\s+not|without)\s+"
    rf"(?:{_NEG_LEAD_ITEM}){{0,16}}"
    rf"{_WRITE_VERB}\s+{_ROW_COL_OBJECT}"
    rf"(?:{_COORD_SEP}{_NEG_WRITE_ITEM}){{0,8}}",
    re.IGNORECASE,
)

_COMPARISON_OPS = [
    (">=", ">="), ("<=", "<="), ("!=", "!="), ("<>", "!="),
    ("=", "="), (">", ">"), ("<", "<"),
]
_COMPARISON_WORDS = [
    (r"\bat\s+least\b|\bgreater\s+than\s+or\s+equal\b|\bno\s+less\s+than\b", ">="),
    (r"\bat\s+most\b|\bless\s+than\s+or\s+equal\b|\bno\s+more\s+than\b", "<="),
    (r"\bgreater\s+than\b|\bmore\s+than\b|\bover\b|\babove\b|\bexceeds?\b", ">"),
    (r"\bless\s+than\b|\bunder\b|\bbelow\b", "<"),
    (r"\bnot\s+equal\s+to\b|\bother\s+than\b", "!="),
    (r"\bequals?\b|\bis\b|\bare\b", "="),
]


def normalize(value: Any) -> str:
    text = str(value or "")
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def _contains_phrase(haystack: str, needle: str) -> bool:
    if not needle:
        return False
    return f" {needle} " in f" {haystack} "


def _column_aliases(column: str) -> List[str]:
    base = normalize(column)
    aliases = [base]
    if base.endswith("s") and len(base) > 3:
        aliases.append(base[:-1])
    return [a for i, a in enumerate(aliases) if a and a not in aliases[:i]]


def _mentioned_columns(columns: Sequence[str], message: str) -> List[str]:
    """Columns in the order the ask names them (not sheet or name length)."""
    normalized = normalize(message)
    found: List[Tuple[int, int, str]] = []
    for column in columns:
        best: Optional[Tuple[int, int]] = None
        for alias in _column_aliases(column):
            index = normalized.find(f" {alias} ")
            if index >= 0:
                candidate = (index, -len(alias))
                if best is None or candidate < best:
                    best = candidate
        if best is not None:
            found.append((best[0], best[1], column))
    found.sort(key=lambda item: (item[0], item[1]))
    out: List[str] = []
    for _, _, column in found:
        if column not in out:
            out.append(column)
    return out


def is_table_selection_request(message: str) -> bool:
    """A list/show of columns or rows, with an optional row condition.

    Deliberately generic: no field names, values or business vocabulary.
    Aggregates ("total", "count") are handled by their own operation first.
    """
    text = " ".join(str(message or "").split())
    if not text or not _SELECTION_VERB_RE.search(text):
        return False
    # A calculation ask owns the turn; selection is the non-calculating
    # list/show of columns or rows.
    if _CALC_WORD_RE.search(text):
        return False
    # "list the prices for U-22" is an item lookup, not a table selection:
    # a row/record word or an explicit "columns" is required.
    # A row/record/column word is what distinguishes "list the approved
    # rows" from an item lookup ("show ticket HD-88") or a price ask.
    selection_text = _NEGATED_WRITE_SELECTION_RE.sub(" ", text)
    return bool(
        _ROW_WORD_RE.search(selection_text)
        or _COLUMN_WORD_RE.search(selection_text)
    )


def _cell_value_candidates(
    df: Any, columns: Sequence[str], message: str,
) -> List[Tuple[str, str]]:
    """Recorded values that appear in the ask, with their header.

    A predicate value is evidence from the bound frame, not a vocabulary:
    "Submitted" is found because the Stage column actually contains it.
    """
    normalized = normalize(message)
    out: List[Tuple[str, str]] = []
    for column in columns:
        if column not in df.columns:
            continue
        try:
            values = df[column].dropna().astype(object).unique().tolist()
        except Exception:  # noqa: BLE001 — best effort
            continue
        for value in values[:200]:
            text = str(value).strip()
            if len(text) < 2 or text.lower() in {"none", "null", "nan"}:
                continue
            if _contains_phrase(normalized, normalize(text)):
                out.append((column, text))
    return out


def _preferred_candidates(
    candidates: List[Tuple[str, str]], message: str,
) -> List[Tuple[str, str]]:
    """Prefer a value that follows for/where/with; keep the rest as fallback."""
    normalized = normalize(message)
    preferred: List[Tuple[str, str]] = []
    for column, value in candidates:
        val = normalize(value)
        match = re.search(
            rf"\b(?:for|where|with|whose)\b(?:\s+\w+){{0,4}}\s+{re.escape(val)}\b",
            normalized,
        )
        if match:
            preferred.append((column, value))
    return preferred or candidates


def _comparison_predicate(
    columns: Sequence[str], message: str,
) -> Optional[Dict[str, Any]]:
    text = str(message or "")
    for column in sorted(columns, key=len, reverse=True):
        quoted = re.escape(column)
        # "Amount >= 10000", "Amount at least 10000", "Amount is 12000"
        for pattern, op in _COMPARISON_OPS:
            m = re.search(
                rf"(?<![A-Za-z0-9]){quoted}\s*{re.escape(pattern)}\s*"
                rf"(['\"]?)([^'\"\s,;]+)\1",
                text, re.IGNORECASE,
            )
            if m:
                value = _coerce_value(m.group(2))
                if op in {">", ">=", "<", "<="} and not isinstance(
                        value, (int, float)):
                    continue
                return {"column": column, "operator": op, "value": value}
        for word_re, op in _COMPARISON_WORDS:
            # "Unit Price is greater than 10000" is an ordering predicate,
            # not an equality against the word "greater". Equality keeps its
            # own is/are wording; ordering words may be preceded by is/are.
            bridge = r"(?:is|are)\s+" if op != "=" else ""
            m = re.search(
                rf"(?<![A-Za-z0-9]){quoted}\s+(?:{bridge})?(?:{word_re})\s+"
                rf"(['\"]?)([^'\"\s,;]+)\1",
                text, re.IGNORECASE,
            )
            if m:
                value = _coerce_value(m.group(2))
                # Ordering words ("under the rule", "above the fold") are
                # prose, not a numeric comparison. Only equality may bind a
                # non-numeric literal.
                if op in {">", ">=", "<", "<="} and not isinstance(
                        value, (int, float)):
                    continue
                return {"column": column, "operator": op, "value": value}
    return None


def _coerce_value(raw: str) -> Any:
    text = str(raw).strip()
    # Sentence punctuation is not part of the literal: "Unit Price is greater
    # than 10000." must coerce to the number 10000, not the string "10000.".
    text = text.rstrip(".,;:!?")
    cleaned = text.replace(",", "").replace("$", "").replace("%", "")
    try:
        if re.fullmatch(r"-?\d+", cleaned):
            return int(cleaned)
        if re.fullmatch(r"-?\d*\.\d+", cleaned):
            return float(cleaned)
    except Exception:  # noqa: BLE001
        pass
    return text


def resolve_selection(
    columns: Sequence[str], message: str, df: Any = None,
) -> Dict[str, Any]:
    """Resolve requested columns and an optional predicate from the ask.

    Returns ``{ok, columns, predicate, reason, candidates}``. Ambiguity is a
    clarification, never a silent choice.
    """
    physical = [c for c in columns if c != SHEET_ROW_COL]
    chosen = _mentioned_columns(physical, message)
    predicate = _comparison_predicate(physical, message)
    if predicate is not None and predicate["column"] not in chosen:
        # A comparison names its column explicitly; keep it out of the
        # output only when the user did not ask for it.
        pass
    if predicate is None and df is not None:
        # Row-reference tokens are not predicate evidence: "row 202" must
        # never infer Price=202/Weight=202. Bare A1-style cell tokens (H202,
        # AX202) and explicit comparisons (Price = 202) are left untouched.
        inference_message = _strip_row_references(message)
        candidates = _cell_value_candidates(df, physical, inference_message)
        preferred = _preferred_candidates(candidates, inference_message)
        # Drop candidates whose value is just a column name in the ask.
        named = {normalize(c) for c in chosen}
        preferred = [
            (c, v) for c, v in preferred
            if normalize(v) not in named and normalize(c) not in
            {normalize(v)}
        ]
        if preferred:
            by_column: Dict[str, List[str]] = {}
            for column, value in preferred:
                by_column.setdefault(column, []).append(value)
            if len(by_column) > 1:
                return {
                    "ok": False,
                    "reason": "ambiguous_predicate",
                    "columns": chosen,
                    "candidates": [
                        {"column": c, "value": v}
                        for c, v in preferred
                    ],
                }
            column, values = next(iter(by_column.items()))
            unique = list(dict.fromkeys(values))
            if len(unique) > 1:
                return {
                    "ok": False,
                    "reason": "ambiguous_value",
                    "columns": chosen,
                    "candidates": [
                        {"column": column, "value": v} for v in unique
                    ],
                }
            predicate = {"column": column, "operator": "=",
                         "value": unique[0]}
    if not chosen:
        # "list the rows where ..." — every physical column is the result.
        chosen = physical
    if not chosen:
        return {"ok": False, "reason": "no_columns", "columns": [],
                "candidates": []}
    return {"ok": True, "columns": chosen, "predicate": predicate,
            "reason": "", "candidates": []}


_ROW_REF_NUMBER_TOKEN = r"(?:(?:number|no\.?)\s+)?(?:#\s*)?\d+"
_ROW_REF_NUMBER = rf"{_ROW_REF_NUMBER_TOKEN}(?!\d)"
_ROW_RANGE_CONNECTOR_PATTERN = (
    r"(?:[-–—/:]|\bto\b|\bthrough\b|\bthru\b|\buntil\b)"
)
_ROW_LIST_CONNECTOR_PATTERN = (
    r"(?:,\s*(?:(?:and|or)\s+|&\s*)?|\band\b|\bor\b|&)"
)
_ROW_CONNECTOR = (
    rf"(?:{_ROW_RANGE_CONNECTOR_PATTERN}|{_ROW_LIST_CONNECTOR_PATTERN})"
)
_ROW_CONTINUATION_PATTERN = (
    rf"\s*{_ROW_CONNECTOR}\s*(?:rows?\s+)?{_ROW_REF_NUMBER}"
)
_ROW_NUMBER_REF_RE = re.compile(
    rf"(?<![A-Za-z0-9])rows?\s+{_ROW_REF_NUMBER}",
    re.IGNORECASE,
)
_ROW_EXPRESSION_RE = re.compile(
    rf"(?<![A-Za-z0-9])rows?\s+{_ROW_REF_NUMBER}"
    rf"(?:{_ROW_CONTINUATION_PATTERN})*",
    re.IGNORECASE,
)
_SINGLE_ROW_REF_RE = re.compile(
    r"row\s+(?:(?:number|no\.?)\s+)?(?:#\s*)?(\d+)\b",
    re.IGNORECASE,
)
_ROW_EXCLUSION_RE = re.compile(
    r"\b(?:except(?:\s+for)?|excluding|exclude(?:d)?|other\s+than|"
    r"but\s+not|not\s+including|apart\s+from|besides)\b"
    r"[^.;\n]{0,80}?\brows?\s+"
    r"(?:(?:number|no\.?)\s+)?(?:#\s*)?\d+\b"
    r"|\brows?\s+(?:(?:number|no\.?)\s+)?(?:#\s*)?\d+\b"
    r"[^.;\n]{0,40}?\b(?:excluded?|left\s+out|not\s+included)\b",
    re.IGNORECASE,
)
_OPEN_ENDED_ROW_TAIL = (
    r"\brows?\s+(?:(?:number|no\.?)\s+)?(?:#\s*)?\d+\b"
    r"\s*(?:(?:to|through|thru|until)\s+(?:the\s+)?"
    r"(?:end|last|bottom|final)(?:\s+row)?\b"
    r"|onwards?\b|and\s+(?:after|following|beyond)\b)"
)
_OPEN_ENDED_ROW_RE = re.compile(
    rf"(?:{_OPEN_ENDED_ROW_TAIL}"
    r"|\b(?:after|before|above|below|past|beyond|up\s+to|until)\s+"
    r"rows?\s+(?:(?:number|no\.?)\s+)?(?:#\s*)?\d+\b"
    r"|\bfrom\s+rows?\s+(?:(?:number|no\.?)\s+)?(?:#\s*)?\d+\b"
    rf"(?!{_ROW_CONTINUATION_PATTERN}))",
    re.IGNORECASE,
)


def _strip_row_references(message: str) -> str:
    """Remove explicit row-reference expressions for value inference.

    Whole row expressions, including range/list endpoints (``rows 20 to 30``,
    ``row 3, 4``), are removed so their numbers cannot become value filters.
    Bare A1-style tokens (H202, AX202), explicit comparisons (Price = 202) and
    separate value conditions stay in the inference text.
    """
    return _ROW_EXPRESSION_RE.sub(" ", str(message or ""))


# EXPLICIT CELL-READ RELATION (2027-01-02): an A1 token is a coordinate only
# when a LOCAL cue governs it ("cells H202, M202", "cell B4", "value of R202",
# "formula in R202"). A whole-text switch is too coarse: "value of SKU AD16"
# still names a product (SKU intervenes), and "Quote H202 and show the cell it
# is in" keeps H202 because no A1 follows the cue.
_A1_CELL_PATTERN = r"[A-Za-z]{1,3}\d{1,7}"
_A1_CELL_FULL_RE = re.compile(rf"^{_A1_CELL_PATTERN}$")
_A1_CELL_TOKEN_RE = re.compile(
    rf"({_A1_CELL_PATTERN})(?![A-Za-z0-9])")
_CELL_READ_CUE_RE = re.compile(
    r"\b(cells?|value\s+of|formula\s+in)\b", re.IGNORECASE)
_CELL_READ_LEAD_RE = re.compile(
    r"\s+(?:the\s+)?(?:cell\s+)?", re.IGNORECASE)
_CELL_READ_PRONOUN_RE = re.compile(
    r"\b(?:it|that|this)\b", re.IGNORECASE)
_CELL_READ_SENTENCE_BOUNDARY_RE = re.compile(
    r"[.!?](?=\s|$)|\n+")
_A1_CELL_BACKREF_RE = re.compile(
    rf"(?<![A-Za-z0-9])({_A1_CELL_PATTERN})(?![A-Za-z0-9])")
_CELL_READ_LIST_CONNECTOR_RE = re.compile(
    r"(?:\s*,\s*(?:(?:and|or)\s+|&\s*)?|\s*&\s*|"
    r"\s+(?:and|or)\s+|\s*:\s*)",
    re.IGNORECASE,
)


def _explicit_cell_read_spans(
    text: Any,
) -> List[Tuple[int, int, str]]:
    """A1 tokens governed by an explicit cell-read cue in this text."""
    source = str(text or "")
    found: List[Tuple[int, int, str]] = []
    for cue in _CELL_READ_CUE_RE.finditer(source):
        cue_word = re.sub(r"\s+", " ", cue.group(1).lower())
        lead = _CELL_READ_LEAD_RE.match(source, cue.end())
        if not lead:
            continue
        pos = lead.end()
        first = _A1_CELL_TOKEN_RE.match(source, pos)
        if first:
            found.append((first.start(1), first.end(1), first.group(1)))
            pos = first.end()
        elif (cue_word in {"value of", "formula in"}
                and _CELL_READ_PRONOUN_RE.match(source, pos)):
            # PRONOUN BACK-REFERENCE: "value of it/that/this" and
            # "formula in it/that/this" govern the nearest preceding A1 token
            # in the SAME sentence. The bare cell(s) cue stays strictly
            # forward-looking ("show the cell it is in" keeps H202).
            sentence_start = 0
            for boundary in _CELL_READ_SENTENCE_BOUNDARY_RE.finditer(
                    source, 0, cue.start()):
                sentence_start = boundary.end()
            preceding = list(_A1_CELL_BACKREF_RE.finditer(
                source, sentence_start, cue.start()))
            if not preceding:
                continue
            prev = preceding[-1]
            found.append((prev.start(1), prev.end(1), prev.group(1)))
            pos = prev.end()
        else:
            continue
        if cue_word not in {"cell", "cells"}:
            continue
        # A cells/cell cue governs a coordinated list or A1:B2 range.
        while True:
            connector = _CELL_READ_LIST_CONNECTOR_RE.match(source, pos)
            if not connector:
                break
            nxt = _A1_CELL_TOKEN_RE.match(source, connector.end())
            if not nxt:
                break
            found.append((nxt.start(1), nxt.end(1), nxt.group(1)))
            pos = nxt.end()
    unique: Dict[Tuple[int, int], str] = {}
    for start, end, token in found:
        unique[(start, end)] = token
    ordered = sorted(unique.items(), key=lambda item: item[0][0])
    return [(start, end, token) for (start, end), token in ordered]


def explicit_cell_read_tokens(text: Any) -> List[str]:
    """The A1 coordinates read as cells by an explicit cue, in ask order."""
    out: List[str] = []
    seen: set[str] = set()
    for _, _, token in _explicit_cell_read_spans(text):
        label = token.upper()
        if label not in seen:
            seen.add(label)
            out.append(label)
    return out


def has_explicit_cell_read(text: Any) -> bool:
    """Whether this text explicitly reads at least one A1 token as a cell."""
    return bool(_explicit_cell_read_spans(text))


def strip_explicit_cell_references(text: Any) -> str:
    """Blank governed A1 addresses and row refs; leave every other code."""
    raw = str(text or "")
    if not _explicit_cell_read_spans(raw):
        return raw
    stripped = _strip_row_references(raw)
    spans = _explicit_cell_read_spans(stripped)
    if not spans:
        return stripped
    parts: List[str] = []
    last = 0
    for start, end, _ in spans:
        parts.append(stripped[last:start])
        parts.append(" ")
        last = end
    parts.append(stripped[last:])
    return "".join(parts)


def _unsupported_row_scope_reason(message: str) -> Optional[str]:
    text = str(message or "")
    if _ROW_EXCLUSION_RE.search(text):
        return "unsupported_row_exclusion"
    if _OPEN_ENDED_ROW_RE.search(text):
        return "unsupported_open_ended_range"
    return None


_ROW_RANGE_CONNECTORS = {"-", "–", "—", ":", "to", "through", "thru", "until"}
_ROW_LIST_CONNECTORS = {",", "and", "or", "&"}
_ROW_OXFORD_LIST_CONNECTOR_RE = re.compile(
    r"^,\s*(?:(?:and|or)\b|&)?$", re.IGNORECASE,
)
_ROW_EXPRESSION_WORD_RE = re.compile(r"rows?\s+", re.IGNORECASE)
_ROW_EXPRESSION_NUMBER_RE = re.compile(
    rf"(?P<number>{_ROW_REF_NUMBER})", re.IGNORECASE,
)
_ROW_EXPRESSION_CONNECTOR_RE = re.compile(
    _ROW_CONNECTOR, re.IGNORECASE,
)
_ROW_EXPRESSION_CONTINUATION_RE = re.compile(
    _ROW_CONTINUATION_PATTERN, re.IGNORECASE,
)
_ROW_NUMERIC_CONTINUATION_RE = re.compile(
    rf"\s*{_ROW_CONNECTOR}\s*(?:rows?\s+)?{_ROW_REF_NUMBER_TOKEN}",
    re.IGNORECASE,
)
_ROW_TRUNCATED_NUMBER_RE = re.compile(r"^(?:[A-Za-z0-9_]|\.\d)")


def _row_connector_kind(connector: str) -> Optional[str]:
    token = str(connector or "").strip().lower()
    if token in _ROW_RANGE_CONNECTORS:
        return "range"
    if token in _ROW_LIST_CONNECTORS:
        return "list"
    if _ROW_OXFORD_LIST_CONNECTOR_RE.fullmatch(token):
        return "list"
    return None


def _parse_row_scope_expression(
    expression: str,
) -> Optional[List[Tuple[int, int]]]:
    """Parse one row reference expression into inclusive row intervals.

    Pure lists are exact row identities; two endpoints joined by a range
    connector are an inclusive range. Mixing range and list connectors, or
    chaining more than one range endpoint, is ambiguous and rejected.
    """
    body = re.sub(
        r"^\s*rows?\s+", "", str(expression or ""), count=1, flags=re.IGNORECASE,
    )
    numbers: List[int] = []
    connectors: List[str] = []
    pos = 0
    expect_number = True
    while True:
        while pos < len(body) and body[pos].isspace():
            pos += 1
        if pos >= len(body):
            break
        if expect_number:
            word = _ROW_EXPRESSION_WORD_RE.match(body, pos)
            if word:
                pos = word.end()
            match = _ROW_EXPRESSION_NUMBER_RE.match(body, pos)
            if not match:
                return None
            digits = re.search(r"\d+", match.group("number")).group(0)
            numbers.append(int(digits))
            pos = match.end()
            expect_number = False
        else:
            match = _ROW_EXPRESSION_CONNECTOR_RE.match(body, pos)
            if not match:
                return None
            kind = _row_connector_kind(match.group(0))
            if kind is None:
                return None
            connectors.append(kind)
            pos = match.end()
            expect_number = True
    if not numbers or expect_number or len(connectors) != len(numbers) - 1:
        return None
    if len(numbers) == 1:
        return [(numbers[0], numbers[0])]
    if len(numbers) == 2 and connectors[0] == "range":
        start, end = numbers
        if start > end:
            return None
        return [(start, end)]
    if all(connector == "list" for connector in connectors):
        return [(number, number) for number in numbers]
    return None


def _explicit_sheet_row_scope(
    message: str,
) -> Tuple[Optional[List[Tuple[int, int]]], Optional[str]]:
    """Return explicit original sheet-row intervals named by the ask, if any.

    Literal row references, inclusive ranges and exact lists bind execution to
    the authoritative ``__sheet_row`` column. Bare A1-looking tokens (AX202,
    H202) are values/cells, not row selectors. Unsupported exclusions and
    open-ended ranges are handled as clarifications before this helper is used.
    """
    text = str(message or "")
    if _unsupported_row_scope_reason(text) is not None:
        return None, None
    matches = list(_ROW_EXPRESSION_RE.finditer(text))
    if not matches:
        return None, None
    scope: List[Tuple[int, int]] = []
    for match in matches:
        parsed = _parse_row_scope_expression(match.group(0))
        if parsed is None:
            return None, "ambiguous_row_scope"
        tail = text[match.end():]
        if (
            _ROW_EXPRESSION_CONTINUATION_RE.match(tail)
            or _ROW_NUMERIC_CONTINUATION_RE.match(tail)
            or _ROW_TRUNCATED_NUMBER_RE.match(tail)
        ):
            return None, "ambiguous_row_scope"
        scope.extend(parsed)
    return scope, None


def _apply_sheet_row_scope(df: Any, scope: Sequence[Tuple[int, int]]) -> Any:
    column = df[SHEET_ROW_COL]
    mask = None
    for start, end in scope:
        part = column == start if start == end else column.between(
            start, end, inclusive="both")
        mask = part if mask is None else (mask | part)
    return df[mask] if mask is not None else df


def _explicit_single_sheet_row(message: str) -> Optional[int]:
    """Return the one explicit original sheet row named by the ask, if any.

    A repeated reference to the same row is still that one row. Ranges and
    multiple distinct rows are handled by ``_explicit_sheet_row_scope``.
    """
    scope, error = _explicit_sheet_row_scope(message)
    if error is not None or not scope:
        return None
    rows = set()
    for start, end in scope:
        if end != start:
            return None
        rows.add(start)
    if len(rows) != 1:
        return None
    return next(iter(rows))


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _sql_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _select_sql(
    columns: Sequence[str], predicate: Optional[Dict[str, Any]],
) -> str:
    projected = ", ".join(_quote_ident(c) for c in columns)
    sql = f'SELECT {_quote_ident(SHEET_ROW_COL)}, {projected} FROM df'
    if predicate:
        sql += (
            f' WHERE {_quote_ident(predicate["column"])} '
            f'{predicate["operator"]} {_sql_literal(predicate["value"])}'
        )
    return sql


def select_rows(
    df: Any, columns: Sequence[str], predicate: Optional[Dict[str, Any]],
    *, max_rows: int = MAX_SELECT_ROWS,
    source_row_count: Optional[int] = None,
) -> Dict[str, Any]:
    """Execute a read-only selection and read values from the bound frame."""
    import duckdb

    total_source_rows = len(df) if source_row_count is None else source_row_count
    unknown = [c for c in columns if c not in df.columns]
    if unknown:
        return {"status": "error", "reason": "unknown_columns",
                "detail": unknown}
    if predicate and predicate["column"] not in df.columns:
        return {"status": "error", "reason": "unknown_predicate_column",
                "detail": predicate["column"]}
    sql = _select_sql(columns, predicate)
    # Reuse the aggregate lane's read-only SQL validation.
    try:
        from core.dataset_aggregation import (
            _validate_dataset_sql, _selection_sql_violation,
        )

        violation = (_validate_dataset_sql(sql)
                     or _selection_sql_violation(sql))
        if violation:
            return {"status": "error", "reason": "sql_rejected",
                    "detail": violation}
    except Exception as exc:  # noqa: BLE001 — validator is shared, not optional
        return {"status": "error", "reason": "sql_validation_unavailable",
                "detail": str(exc)}

    con = duckdb.connect()
    try:
        con.register("df", df)
        con.execute("SET enable_external_access=false")
        out = con.execute(
            f"SELECT * FROM ({sql}) AS _sel_rows LIMIT {max_rows + 1}"
        ).df()
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "reason": "selection_failed",
                "detail": f"{type(exc).__name__}: {exc}"}
    finally:
        con.close()

    if len(out) > max_rows:
        return {"status": "error", "reason": "processing_limit",
                "detail": f"more than {max_rows} rows"}

    authoritative = {}
    for record in df.to_dict(orient="records"):
        try:
            row_id = int(record.get(SHEET_ROW_COL))
        except (TypeError, ValueError):
            continue
        authoritative[row_id] = record

    rows: List[Dict[str, Any]] = []
    for raw in out.to_dict(orient="records"):
        try:
            row_id = int(raw.get(SHEET_ROW_COL))
        except (TypeError, ValueError):
            return {"status": "error", "reason": "row_provenance",
                    "detail": "selected row had no integer sheet row"}
        if row_id not in authoritative:
            return {"status": "error", "reason": "row_not_found",
                    "detail": f"row {row_id} not in bound frame"}
        cells = {}
        for column in columns:
            value = authoritative[row_id].get(column)
            if value is None or (isinstance(value, float) and value != value):
                value = None
            cells[column] = value
        rows.append({"row": row_id, "cells": cells})

    return {
        "status": "complete" if rows else "no_rows",
        "operation": "table_select",
        "columns": list(columns),
        "predicate": predicate,
        "rows": rows,
        "selected_count": len(rows),
        "source_row_count": total_source_rows,
        "not_selected_count": max(total_source_rows - len(rows), 0),
        "sql": sql,
    }


def _display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value == int(value):
        return str(int(value))
    return str(value)


def render_selection(result: Dict[str, Any], source: Dict[str, Any]) -> str:
    """Render the validated rows. This is the delivered factual table."""
    columns = result.get("columns") or []
    rows = result.get("rows") or []
    sheet = source.get("sheet") or ""
    file_name = source.get("file_name") or ""
    header = "| " + " | ".join(columns) + " |"
    divider = "| " + " | ".join(
        "---:" if any(
            isinstance(r["cells"].get(c), (int, float)) for r in rows
        ) else "---" for c in columns
    ) + " |"
    body = [
        "| " + " | ".join(_display(r["cells"].get(c)) for c in columns) + " |"
        for r in rows
    ]
    lines = [
        f"Selection: `{sheet}` in `{file_name}`",
        f"Rows: {result.get('selected_count', 0)} selected"
        + (f"; {result.get('not_selected_count', 0)} outside the filter"
           if result.get("predicate") else ""),
        "",
        header,
        divider,
        *body,
    ]
    if result.get("predicate"):
        p = result["predicate"]
        lines.append("")
        lines.append(
            f"Filter: {p['column']} {p['operator']} {_display(p['value'])}"
        )
    return "\n".join(lines)


def render_selection_block(result: Dict[str, Any], source: Dict[str, Any]) -> str:
    header = (
        "LIVE TOOL RESULTS (datasets.select — deterministic; the model did "
        "not choose these rows):"
    )
    return header + "\n" + render_selection(result, source)


def selection_receipt(
    result: Dict[str, Any], source: Dict[str, Any], *,
    delivered: bool,
) -> Dict[str, Any]:
    """The completion contract for a table selection.

    A valid receipt requires all five: bound source identity, resolved
    columns, the predicate (or an explicit no-predicate selection), row
    references from the authoritative frame, and delivery.
    """
    checks = {
        "source_bound": bool(
            source.get("file_name") and source.get("content_hash")),
        "columns_resolved": bool(result.get("columns")),
        "predicate_resolved": (
            result.get("predicate") is None
            or bool(result.get("predicate", {}).get("column"))
        ),
        "row_references": bool(
            isinstance(result.get("rows"), list)
            and all(isinstance(r.get("row"), int) for r in result["rows"])),
        "delivered": bool(delivered),
    }
    return {
        "operation": "table_select",
        "status": result.get("status"),
        "checks": checks,
        "ok": all(checks.values()) and result.get("status") == "complete",
        "selected_count": result.get("selected_count", 0),
        "columns": result.get("columns") or [],
        "predicate": result.get("predicate"),
        "row_references": [r.get("row") for r in result.get("rows") or []],
    }


def deliver_selection(
    result: Dict[str, Any], source: Dict[str, Any],
    model_text: Optional[str] = None,
) -> Dict[str, Any]:
    """Deliver only the deterministic table.

    Model narration is kept in private diagnostics. It never becomes the
    user-facing factual result, even when it contradicts the validated rows.
    """
    receipt = selection_receipt(result, source, delivered=True)
    message = render_selection(result, source)
    rejected = None
    if model_text and str(model_text).strip():
        rejected = str(model_text)[:8000]
    return {
        "message": message,
        "block": render_selection_block(result, source),
        "receipt": receipt,
        "diagnostics": {"rejected_model_table": rejected},
        "ok": receipt["ok"],
    }


def selection_response_ok(message: str, data: Any) -> bool:
    """True when the response carries a valid selection for a selection ask.

    Non-selection turns are not governed by this contract. A lookup receipt,
    a model-written table, or a selection with no rows/pre-dicate does not
    satisfy it.
    """
    try:
        if not is_table_selection_request(message):
            return True
    except Exception:  # noqa: BLE001 — never block a non-selection turn
        return True
    record = data.get("table_selection") if isinstance(data, dict) else None
    if not isinstance(record, dict):
        return False
    return bool(
        record.get("status") == "complete"
        and record.get("columns")
        and isinstance(record.get("rows"), list)
        and record.get("rows")
        and isinstance(record.get("source"), dict)
        and record["source"].get("file_name")
        and record["source"].get("content_hash")
    )


def _choose_entry(
    entries: Sequence[Dict[str, Any]], query: str,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    import pandas as pd

    scored: List[Tuple[int, Dict[str, Any], Any]] = []
    for entry in entries:
        path = entry.get("parquet_path")
        if not path:
            continue
        try:
            df = pd.read_parquet(path)
        except Exception:  # noqa: BLE001
            continue
        columns = [str(c) for c in df.columns if str(c) != SHEET_ROW_COL]
        mentioned = _mentioned_columns(columns, query)
        score = len(mentioned)
        # A predicate value that exists in this entry adds confidence.
        candidates = _preferred_candidates(
            _cell_value_candidates(df, columns, query), query)
        if candidates:
            score += 1
        scored.append((score, entry, df))
    if not scored:
        return None, "no readable dataset entries"
    scored.sort(key=lambda item: -item[0])
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None, "several sheets could satisfy this selection"
    return scored[0][1], None


def _column_letter_index(letters: str) -> int:
    index = 0
    for char in str(letters or "").upper():
        index = index * 26 + (ord(char) - ord("A") + 1)
    return index - 1


def _load_formula_sidecar(parquet_path: Any) -> Dict[str, str]:
    """Formula TEXT recorded beside the materialized copy, keyed by A1 cell."""
    import json
    from pathlib import Path

    if not parquet_path:
        return {}
    try:
        raw = Path(str(parquet_path) + ".formulas.json").read_text(
            encoding="utf-8")
        data = json.loads(raw)
    except Exception:  # noqa: BLE001 — a missing sidecar means no formula text
        return {}
    formulas = data.get("formulas") if isinstance(data, dict) else None
    if not isinstance(formulas, dict):
        return {}
    out: Dict[str, str] = {}
    for key, value in formulas.items():
        text = str(value or "").strip()
        if text:
            out[str(key or "").strip().upper()] = text
    return out


def _render_requested_cells(
    df: Any, columns: Sequence[str], parquet_path: Any,
    tokens: Sequence[str], source: Dict[str, Any],
) -> str:
    """Render requested A1 cells from the bound copy (values + formula text)."""
    import pandas as pd

    if not tokens:
        return ""
    formulas = _load_formula_sidecar(parquet_path)
    records: Dict[int, Dict[str, Any]] = {}
    if SHEET_ROW_COL in df.columns:
        for record in df.to_dict(orient="records"):
            try:
                records[int(record.get(SHEET_ROW_COL))] = record
            except (TypeError, ValueError):
                continue
    lines = [
        f"Requested cells in `{source.get('sheet') or ''}` of "
        f"`{source.get('file_name') or ''}` "
        f"(content_hash `{source.get('content_hash') or '?'}`):"
    ]
    for token in tokens:
        match = re.fullmatch(r"([A-Za-z]{1,3})(\d{1,7})", str(token or ""))
        if not match:
            continue
        label = str(token).upper()
        column_index = _column_letter_index(match.group(1))
        row_number = int(match.group(2))
        column = (
            columns[column_index]
            if 0 <= column_index < len(columns) else None
        )
        record = records.get(row_number)
        if record is None or column is None:
            value_text = "(not in bound copy)"
        else:
            value = record.get(column)
            try:
                if value is not None and bool(pd.isna(value)):
                    value = None
            except Exception:  # noqa: BLE001 — scalar check is best effort
                pass
            value_text = _display(value) if value is not None else "(blank)"
        formula = formulas.get(label)
        if formula:
            suffix = f" (formula: {formula})"
        else:
            suffix = " (no formula recorded)"
        lines.append(f"- {label} = {value_text}{suffix}")
    return "\n".join(lines)


def select_named_dataset(
    entries: Sequence[Dict[str, Any]], query: str,
    *, file_name: Optional[str] = None, max_rows: int = MAX_SELECT_ROWS,
) -> Dict[str, Any]:
    """Resolve one bound sheet, select its rows, and render the table."""
    entry, error = _choose_entry(entries, query)
    if error or entry is None:
        return {"status": "clarification_required", "reason": error,
                "block": f"SELECTION NEEDS A BOUND SHEET\n{error}"}
    import pandas as pd

    df = pd.read_parquet(entry["parquet_path"])
    source_row_count = len(df)
    columns = [str(c) for c in df.columns if str(c) != SHEET_ROW_COL]
    requested_cells = explicit_cell_read_tokens(query)
    unsupported = _unsupported_row_scope_reason(query)
    if unsupported:
        return {
            "status": "clarification_required",
            "reason": unsupported,
            "clarification": [],
            "block": (
                "SELECTION NEEDS A CLARIFICATION\n"
                f"Reason: {unsupported}"
            ),
        }
    row_scope, row_scope_error = _explicit_sheet_row_scope(query)
    if row_scope_error:
        return {
            "status": "clarification_required",
            "reason": row_scope_error,
            "clarification": [],
            "block": (
                "SELECTION NEEDS A CLARIFICATION\n"
                f"Reason: {row_scope_error}"
            ),
        }
    execution_df = df
    if row_scope and SHEET_ROW_COL in df.columns:
        execution_df = _apply_sheet_row_scope(df, row_scope)
    # Resolve genuine value predicates against the original bound frame
    # (row-reference tokens are stripped only for value inference), then
    # apply the explicit original-row scope to execution.
    resolved = resolve_selection(columns, query, df=df)
    if not resolved.get("ok"):
        candidates = resolved.get("candidates") or []
        lines = ["SELECTION NEEDS A CLARIFICATION",
                 f"Reason: {resolved.get('reason')}"]
        for candidate in candidates:
            lines.append(
                f"- {candidate.get('column')}: {candidate.get('value')}")
        return {
            "status": "clarification_required",
            "reason": resolved.get("reason"),
            "clarification": candidates,
            "block": "\n".join(lines),
        }
    source = {
        "file_name": entry.get("file_name") or file_name,
        "sheet": entry.get("entity_name"),
        "content_hash": entry.get("content_hash"),
        "resource_id": entry.get("content_hash"),
        "source_row_count": source_row_count,
        "ingested_at": entry.get("ingested_at"),
        "source_modified_at": entry.get("source_modified_at"),
        "source": entry.get("source"),
    }
    # The user named cells, not rows: resolve them against the bound copy
    # (cached value, recorded formula text, one revision) and select nothing,
    # so the sheet is never scanned and the row cap cannot trip. An explicit
    # "row N" expression or a predicate keeps the row selection below and
    # appends the cells.
    if requested_cells and not row_scope and resolved["predicate"] is None:
        evidence = _render_requested_cells(
            df, columns, entry.get("parquet_path"), requested_cells, source)
        return {
            "status": "complete",
            "operation": "table_select",
            "columns": list(resolved["columns"]),
            "predicate": None,
            "rows": [],
            "selected_count": 0,
            "source_row_count": source_row_count,
            "not_selected_count": source_row_count,
            "sql": None,
            "source": source,
            "requested_cells": list(requested_cells),
            "answer": evidence,
            "block": (
                "LIVE TOOL RESULTS (datasets.select — deterministic):\n"
                + evidence
            ),
        }
    result = select_rows(
        execution_df, resolved["columns"], resolved["predicate"],
        max_rows=max_rows, source_row_count=source_row_count)
    if result.get("status") in {"error", "no_rows"}:
        block = (
            "LIVE TOOL RESULTS (datasets.select — deterministic):\n"
            + str(result.get("reason") or result.get("status"))
        )
        return {"status": result.get("status"), "reason": result.get("reason"),
                "detail": result.get("detail"), "block": block,
                "source": source, "result": result}
    result["source"] = source
    result["block"] = render_selection_block(result, source)
    result["answer"] = render_selection(result, source)
    if requested_cells:
        evidence = _render_requested_cells(
            df, columns, entry.get("parquet_path"),
            requested_cells, source)
        result["requested_cells"] = list(requested_cells)
        if evidence:
            result["block"] = result["block"] + "\n\n" + evidence
            result["answer"] = result["answer"] + "\n\n" + evidence
    return result


_SUBJECT_HINTS = (
    "id", "identifier", "ref", "reference", "code", "number", "no",
    "key", "name", "subject", "ticket", "case", "application",
)


def _looks_code_like(value: Any) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    if re.search(r"[A-Za-z].*\d|\d.*[A-Za-z]", text):
        return True
    return "-" in text or "_" in text


def resolve_subject_column(
    columns: Sequence[str], rows: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Resolve the accepted subject identifier from the bound rows.

    Never assumes the first column. Header semantics plus value shape score
    the candidates; a tie is a clarification, not a guess.
    """
    scored: List[Tuple[int, str]] = []
    for column in columns:
        values = [
            (row.get("cells") or {}).get(column) for row in rows
        ]
        non_null = [v for v in values if v is not None and str(v).strip()]
        if not non_null:
            continue
        unique = len({str(v) for v in non_null}) == len(non_null)
        code_like = any(_looks_code_like(v) for v in non_null)
        textual = any(any(ch.isalpha() for ch in str(v)) for v in non_null)
        hint = any(
            h in normalize(column).split() for h in _SUBJECT_HINTS
        )
        score = int(hint) * 4 + int(code_like) * 3 + int(unique) * 2 + int(textual)
        scored.append((score, column))
    if not scored:
        return {"ok": False, "reason": "no_subject_candidates", "candidates": []}
    scored.sort(key=lambda item: -item[0])
    top = scored[0][0]
    tied = [column for score, column in scored if score == top]
    if len(tied) > 1:
        return {"ok": False, "reason": "ambiguous_subject_column",
                "candidates": tied}
    return {"ok": True, "column": scored[0][1], "candidates": []}


def build_selection_review_artifact(
    selection: Dict[str, Any], *, execution_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Adapt a validated selection into the existing review artifact.

    Reuses build_structured_record/build_evidence_index. Source identity,
    row references and selection membership come from the receipt; nothing
    is reconstructed from rendered Markdown. Ambiguous subject mapping is a
    clarification.
    """
    if not isinstance(selection, dict) or selection.get("status") != "complete":
        return {"ok": False, "reason": "selection_not_complete"}
    columns = list(selection.get("columns") or [])
    rows = list(selection.get("rows") or [])
    if not columns or not rows:
        return {"ok": False, "reason": "selection_has_no_rows"}
    identity = resolve_subject_column(columns, rows)
    if not identity.get("ok"):
        return {
            "ok": False,
            "reason": identity.get("reason"),
            "subject_candidates": identity.get("candidates") or [],
        }
    subject_column = identity["column"]
    subjects = []
    for row in rows:
        subject = (row.get("cells") or {}).get(subject_column)
        text = str(subject or "").strip()
        if not text:
            return {"ok": False, "reason": "blank_subject",
                    "row": row.get("row")}
        if text in subjects:
            return {"ok": False, "reason": "duplicate_subject",
                    "subject": text}
        subjects.append(text)
    source = dict(selection.get("source") or {})
    file_name = str(source.get("file_name") or "")
    content_hash = str(source.get("content_hash") or "")
    sheet = str(source.get("sheet") or "")
    if not file_name or not content_hash:
        return {"ok": False, "reason": "selection_source_unbound"}
    fact_columns = [c for c in columns if c != subject_column]
    targets = []
    for row in rows:
        cells = row.get("cells") or {}
        subject = str(cells.get(subject_column) or "").strip()
        values = [
            {"field": column, "value": cells.get(column)}
            for column in fact_columns
        ]
        targets.append({
            "item": subject,
            "status": "matched",
            "identity": {
                "status": "matched",
                "candidates": [{
                    "ref": f"{sheet}!R{row.get('row')}",
                    "row": row.get("row"),
                    "values": values,
                }],
            },
        })
    try:
        from core.answer_presentation import build_structured_record
        from core.review_result import build_evidence_index
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "review_artifact_import_failed",
                "detail": str(exc)}
    structured = build_structured_record(
        source_identity={
            "file_name": file_name,
            "service": "datasets",
            "source": source.get("source"),
            "resource_id": source.get("resource_id") or content_hash,
            "content_hash": content_hash,
            "ingested_at": source.get("ingested_at"),
            "source_modified_at": source.get("source_modified_at"),
            "live_vs_saved": "saved copy",
            "evidence_kind": "materialized_copy",
        },
        evidence_revision=(
            f"{content_hash}:{source.get('ingested_at') or '?'}"),
        attempt_id=f"select:{content_hash[:12]}:{execution_id or 'turn'}",
        evidence_action="new_read",
        requested_items=list(subjects),
        requested_fields=list(fact_columns),
        targets=targets,
        coverage={
            "selected_count": len(rows),
            "source_row_count": source.get("source_row_count"),
            "complete": True,
            "predicate": selection.get("predicate"),
            "selection": True,
        },
        requested_sheets=[sheet] if sheet else None,
    )
    structured["source_execution_id"] = str(execution_id or "")
    structured["subject_column"] = subject_column
    evidence_index = build_evidence_index(structured, subjects=subjects)
    if not evidence_index:
        return {"ok": False, "reason": "no_subject_bound_evidence"}
    return {
        "ok": True,
        "reason": "",
        "subject_column": subject_column,
        "subjects": subjects,
        "structured_result": structured,
        "evidence_index": evidence_index,
        "source_identity": dict(structured.get("source_identity") or {}),
        "table_selection": selection,
    }
