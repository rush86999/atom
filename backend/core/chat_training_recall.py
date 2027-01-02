"""Read-only chat recall of mentor-approved reviewed formula guidance.

Recognises narrow read-only questions about approved training rules/formulas
and renders a receipt only after the original approval evidence is rechecked.
It never answers general questions, runs a model, applies guidance, or writes.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
from typing import Any, Mapping

from core.formula_output_contract import (
    FormulaOutputContract,
    OutputContractError,
    REVIEWED_FORMULA,
    ROLE_FREIGHT_AMOUNT,
    ROLE_REPLENISHMENT_QUANTITY,
)
from core.personal_scope import resolve_execution_scope
from core.turn_decision import (
    _DELEGATION_REQUEST_RE,
    _SCHEDULING_REQUEST_RE,
    _compound_action_present,
)

# Bounds keep both the scan and the rendered receipt small.
_MAX_MESSAGE_CHARS = 800
_MAX_LESSONS = 200
_MAX_EMPLOYEES = 25
_MAX_SHEET_CHARS = 64
_MAX_FORMULA_CHARS = 160
_MAX_SCOPE_CHARS = 80
_MAX_VALUE_CHARS = 64
_MAX_FIXED_REFERENCES = 6
_MAX_RECEIPT_CHARS = 1200
_MAX_ID_CHARS = 128
_MAX_REVISION_CHARS = 32
_MAX_WORKBOOK_REVISION_CHARS = 128
_MAX_SOURCE_CHARS = 128

_ROLES = (ROLE_FREIGHT_AMOUNT, ROLE_REPLENISHMENT_QUANTITY)

# Bounded status values returned in metadata.
STATUS_RECALLED = "recalled"
STATUS_UNAVAILABLE = "unavailable"
STATUS_AMBIGUOUS = "ambiguous"
STATUS_CLARIFICATION = "clarification"


class _ScanTruncated(Exception):
    """A bounded journal scan could not cover every candidate."""

_CELL_RE = re.compile(r"[A-Z]{1,3}[1-9][0-9]{0,6}")
_COLUMN_RE = re.compile(r"[A-Z]{1,3}")
_DECIMAL_RE = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")
_SAFE_STATUS_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,39}")
_ROLE_PATTERN_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")

_QUESTION_START_RE = re.compile(
    r"^(?:(?:please|kindly)(?:\s*,\s*|\s+))?"
    r"(?:what|which|does|do|did|is|are|was|were|has|have|had|"
    r"can|could|would|will|tell|show|list|remind|give)\b",
    re.IGNORECASE,
)
_MENTOR_RE = re.compile(r"\b(?:mentor|supervisor|teacher|trainer)s?\b", re.IGNORECASE)
_APPROVAL_RE = re.compile(
    r"\b(?:approved|approval|approve|approves|taught|teach|teaches)\b",
    re.IGNORECASE,
)
_TRAINING_RE = re.compile(
    r"\b(?:training|lesson|lessons|taught|teachings)\b", re.IGNORECASE
)
_TEACH_COMMAND_RE = re.compile(r"^\s*/\s*teach\b", re.IGNORECASE)
_SLASH_COMMAND_RE = re.compile(r"^\s*/")

# Writes or action-taking verbs are never handled by this read-only recall.
_ACTION_ANYWHERE_RE = re.compile(
    r"\b(?:teach|remember|save|saves|saving|store|stores|storing|"
    r"update|updates|updating|edit|edits|edited|editing|"
    r"change|changes|changed|changing|modify|modifies|modified|modifying|"
    r"delete|deletes|deleted|deleting|remove|removes|removed|removing|"
    r"withdraw|withdraws|withdrawn|withdrawing|correct|corrects|corrected|"
    r"override|overrides|overridden|write|writes|writing|"
    r"record|records|recorded|recording|log|logs|logged|logging|"
    r"journal|journals|journalled|journaling|send|sends|sending|"
    r"email|emails|emailed|emailing|post|posts|posted|posting|"
    r"submit|submits|submitted|submitting|execute|executes|executed|"
    r"executing|perform|performs|performed|performing|"
    r"generate|generates|generated|generating|prepare|prepares|prepared|"
    r"preparing)\b",
    re.IGNORECASE,
)
_AFTER_YOU_RE = re.compile(
    r"\b(?:can|could|would|will)\s+you\s+(?:please\s+)?"
    r"(?:create|make|build|draft|quote|calculate|compute|apply|use|add|set|"
    r"change|run|book|order|approve|reject|confirm|reply|send|email|"
    r"generate|prepare|write|update|save|edit|delete|remove|teach|remember|"
    r"withdraw)\b",
    re.IGNORECASE,
)
_CLAUSE_ACTION_RE = re.compile(
    r"(?:^|[.!?;]\s*|\b(?:and|then|also|please)\s+)"
    r"(?:create|make|build|draft|quote|calculate|compute|apply|use|add|set|"
    r"change|run|book|order|approve|reject|confirm|reply|send|email|"
    r"generate|prepare|write|update|save|edit|delete|remove|teach|remember|"
    r"withdraw)\b",
    re.IGNORECASE,
)
_TO_ACTION_RE = re.compile(
    r"\bto\s+(?:create|make|build|draft|quote|calculate|compute|apply|add|set|"
    r"change|run|book|order|approve|reject|confirm|reply|send|email|"
    r"generate|prepare|write|update|save|edit|delete|remove|teach|remember|"
    r"withdraw)\b",
    re.IGNORECASE,
)
_GIVE_ACTION_RE = re.compile(
    r"\b(?:give|show|tell|list|remind)\s+(?:me|us)\s+(?:a|an)\s+"
    r"(?:quote|draft|email|reply|calculation|invoice|order)\b",
    re.IGNORECASE,
)
_COMPOUND_QUESTION_RE = re.compile(
    r"\band\s+(?:what|which|how|when|where|who|why)\b", re.IGNORECASE
)
_CONTEXT_RE = re.compile(
    r"\b(?:training|train(?:ed|ing)?|lessons?|taught|teachings?|"
    r"rules?|formulas?|formulae|guidance)\b",
    re.IGNORECASE,
)
_NEGATED_APPROVAL_RE = re.compile(
    r"(?:"
    r"\b(?:not|never|no\s+longer)\b(?:\s+\w+){0,3}\s+"
    r"(?:approv(?:e|es|ed|ing|al)|taught|teach(?:es)?)\b"
    r"|\b(?:doesn'?t|didn'?t|hasn'?t|haven'?t|hadn'?t|isn'?t|wasn'?t|"
    r"aren'?t|weren'?t|won'?t|wouldn'?t|couldn'?t|can'?t|cannot)\b"
    r"(?:\s+\w+){0,2}\s+(?:approv(?:e|es|ed|ing|al)|taught|teach(?:es)?)\b"
    r"|\b(?:refus(?:e|ed|es|ing)|declin(?:e|ed|es|ing)|"
    r"reject(?:s|ed|ing)?|den(?:y|ied|ies|ying))\b(?:\s+\w+){0,2}\s+"
    r"(?:to\s+)?(?:approv(?:e|es|ed|ing|al)|teach(?:es)?|taught)\b"
    r"|\bunapproved\b"
    r"|\bno\s+(?:approval|approved)\b"
    r"|\bwithout\s+(?:my\s+|your\s+|mentor\s+|explicit\s+)?"
    r"(?:approval|approving|approve)\b"
    r")",
    re.IGNORECASE,
)

# Optional read-only qualifiers.  These are positive shapes for a request to
# answer cautiously or make no changes, never a list of exact full messages.
_READ_ONLY_MODE_RE = re.compile(
    r"(?:"
    r"\bread[\s-]*only\b"
    r"|\b(?:make\s+)?no\s+(?:changes?|edits?|writes?|modifications?|updates?)"
    r"(?:\s+(?:were\s+)?made|\s+to\s+(?:the\s+|my\s+|your\s+|our\s+)?"
    r"(?:workbook|sheet|file|draft|quote|data|cells?|anything))?\b"
    r"|\b(?:do\s+not|don'?t|never)\s+(?:(?:make|allow|permit)\s+)?"
    r"(?:any\s+)?(?:change[sd]?|edit(?:s|ed)?|modif(?:y|ies|ied)|"
    r"update[sd]?|write[s]?|touch(?:es|ed)?|alter(?:s|ed)?|"
    r"appl(?:y|ies|ied))\b"
    r"(?:\s+(?:anything|any\s+\w+|the\s+\w+|it|this|that|them))?"
    r"|\bwithout\s+(?:changing|editing|modifying|updating|writing|"
    r"touching|altering|applying)\b"
    r"(?:\s+(?:anything|any\s+\w+|the\s+\w+|it|this|that|them))?"
    r"|\bwithout\s+(?:(?:any|a|an)\s+)?(?:changes?|edits?|writes?|"
    r"modifications?|updates?)\b"
    r"|\b(?:keep|leave)\s+[\w\s'’-]{0,30}?\b"
    r"(?:read[\s-]*only|unchanged|as\s+is|alone|untouched)\b"
    r"|\bnothing\s+(?:changed|modified|updated|written)\b"
    r")",
    re.IGNORECASE,
)
_READ_ONLY_FILLER_RE = re.compile(
    r"\b(?:and|or|please|just|strictly|absolutely|also|then|only)\b",
    re.IGNORECASE,
)
_VERIFICATION_QUALIFIER_RE = re.compile(
    r"(?:"
    r"^(?:only\s+)?(?:give|show|tell|list|report|state|provide|share|"
    r"include|return|answer|confirm)\b.*?\b(?:only\s+if|if|when)\b.*?"
    r"\b(?:verif(?:y|ies|ied|iable)|confirm(?:s|ed)?|check(?:s|ed)?|"
    r"support(?:s|ed)?|prove[n]?)\b.*?"
    r"\b(?:approved\s+)?(?:training|rule|formula)\b"
    r"|^only\s+(?:give|show|tell|list|report|state|provide|share|"
    r"include|return|answer|confirm)\b.*?"
    r"\b(?:verif(?:y|ies|ied|iable)|confirm(?:s|ed)?|check(?:s|ed)?|"
    r"support(?:s|ed)?)\b.*?\b(?:approved\s+)?(?:training|rule|formula)\b"
    r"|^only\s+if\b.*?\b(?:verif(?:y|ies|ied|iable)|confirm(?:s|ed)?|"
    r"check(?:s|ed)?|support(?:s|ed)?)\b.*?"
    r"\b(?:approved\s+)?(?:training|rule|formula)\b"
    r")$",
    re.IGNORECASE,
)
_UNAVAILABLE_QUALIFIER_RE = re.compile(
    r"(?:"
    r"^(?:if|when)\b.*?\b(?:unavailable|not\s+available|not\s+found|"
    r"no\s+match|no\s+matching\s+\w+|cannot\s+(?:verify|confirm|check)|"
    r"can'?t\s+(?:verify|confirm|check)|not\s+(?:verifiable|verified|"
    r"confirmed)|unable\s+to\s+(?:verify|confirm|check))\b.*?"
    r"\b(?:say\s+so|say\s+that|tell\s+me|report\s+that|let\s+me\s+know|"
    r"state\s+so|say\s+it)\b"
    r"|^(?:if|when)\s+not\b.*?\b(?:say\s+so|say\s+that|tell\s+me|"
    r"report\s+that|let\s+me\s+know)\b"
    r"|^(?:say\s+so|say\s+that|tell\s+me|report\s+that|let\s+me\s+know)\b"
    r".*?\b(?:if|when)\b.*?\b(?:unavailable|not\s+available|"
    r"cannot\s+(?:verify|confirm)|can'?t\s+(?:verify|confirm)|"
    r"not\s+(?:verifiable|verified))\b"
    r")$",
    re.IGNORECASE,
)


def _normalized_words(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", value.casefold()).split())


def _contains_phrase(normalized_text: str, phrase: str) -> bool:
    return bool(phrase) and f" {phrase} " in f" {normalized_text} "


def _remove_phrase(normalized_text: str, phrase: str) -> str:
    if not phrase:
        return normalized_text
    expression = rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])"
    return " ".join(re.sub(expression, " ", normalized_text).split())


def _mask_normalized_phrases(text: str, phrases: set[str]) -> str:
    if not text or not phrases:
        return text
    masked = text
    for phrase in sorted(phrases, key=len, reverse=True):
        tokens = phrase.split()
        if not tokens:
            continue
        expression = (
            r"(?<![a-z0-9])"
            + r"[^a-z0-9]+".join(re.escape(token) for token in tokens)
            + r"(?![a-z0-9])"
        )
        masked = re.sub(
            expression,
            lambda match: " " * len(match.group(0)),
            masked,
            flags=re.IGNORECASE,
        )
    return masked


def _literal_filename_pattern(filename: str) -> str:
    return rf"(?<![\w.-]){re.escape(filename)}(?![\w-]|\.\w)"


def _literal_filename_spans(
    message: str, filename: str,
) -> list[tuple[int, int]]:
    if not message or not filename:
        return []
    return [
        match.span()
        for match in re.finditer(
            _literal_filename_pattern(filename), message, re.IGNORECASE)
    ]


def _matched_literal_filenames(
    message: str, filenames: set[str],
) -> set[str]:
    occurrences: list[tuple[int, int, str]] = []
    for filename in filenames:
        for start, end in _literal_filename_spans(message, filename):
            occurrences.append((start, end, filename))
    matched: set[str] = set()
    for start, end, filename in occurrences:
        contained = any(
            other_start <= start and end <= other_end
            and (other_start < start or end < other_end)
            for other_start, other_end, _ in occurrences
        )
        if not contained:
            matched.add(filename)
    return matched


def _remove_literal_filename(message: str, filename: str) -> str:
    if not message or not filename:
        return message
    return re.sub(
        _literal_filename_pattern(filename), " ", message, flags=re.IGNORECASE)


def _maximal_phrase_matches(normalized_text: str, phrases: set[str]) -> set[str]:
    matched = {phrase for phrase in phrases if _contains_phrase(normalized_text, phrase)}
    if len(matched) <= 1:
        return matched
    return {
        phrase for phrase in matched
        if not any(
            phrase != other and _contains_phrase(other, phrase)
            for other in matched
        )
    }


def _qualifier_action_present(text: str) -> bool:
    return bool(
        _compound_action_present(text)
        or _SCHEDULING_REQUEST_RE.search(text)
        or _DELEGATION_REQUEST_RE.search(text)
        or _CLAUSE_ACTION_RE.search(text)
        or _TO_ACTION_RE.search(text)
        or _GIVE_ACTION_RE.search(text)
    )


def _is_pure_read_only(segment: str) -> bool:
    text = segment.strip().strip(".,;:!?").strip()
    if not text or not _READ_ONLY_MODE_RE.search(text):
        return False
    residual = _READ_ONLY_MODE_RE.sub(" ", text)
    residual = _READ_ONLY_FILLER_RE.sub(" ", residual)
    residual = re.sub(r"[,;:.!?]+", " ", residual)
    return not residual.strip()


def _qualifier_words(segment: str) -> str:
    text = re.sub(r"[.,;:!?]+", " ", segment)
    return " ".join(text.split())


def _is_optional_qualifier(segment: str) -> bool:
    text = segment.strip()
    if not text:
        return False
    if _is_pure_read_only(text):
        return True
    if _qualifier_action_present(text):
        return False
    normalized = _qualifier_words(text)
    return bool(
        _VERIFICATION_QUALIFIER_RE.fullmatch(normalized)
        or _UNAVAILABLE_QUALIFIER_RE.fullmatch(normalized)
    )


def _strip_qualifier_suffix(segment: str) -> str:
    text = segment.strip()
    while text:
        changed = False
        for match in re.finditer(r"[,;]\s*", text):
            suffix = text[match.end():].strip()
            prefix = text[:match.start()].strip()
            if prefix and suffix and _is_optional_qualifier(suffix):
                text = re.sub(r"\s+(?:and|or)\s*$", "", prefix, flags=re.IGNORECASE)
                changed = True
                break
        if changed:
            continue
        for match in re.finditer(
            r"\b(?:read[\s-]*only|"
            r"no\s+(?:changes?|edits?|writes?|modifications?|updates?)|"
            r"if|give|show|tell|list|report|state|provide|share|include|"
            r"return|answer|only)\b",
            text,
            re.IGNORECASE,
        ):
            if match.start() == 0:
                continue
            suffix = text[match.start():].strip()
            prefix = text[:match.start()].strip()
            if prefix and suffix and _is_optional_qualifier(suffix):
                text = re.sub(r"\s+(?:and|or)\s*$", "", prefix, flags=re.IGNORECASE)
                changed = True
                break
        if not changed:
            break
    return text.strip()


def _core_question_text(message: str) -> str:
    segments = [
        part.strip()
        for part in re.split(r"(?<=[.?!])\s+", message.strip())
        if part.strip()
    ]
    kept: list[str] = []
    for segment in segments:
        if _is_optional_qualifier(segment):
            continue
        cleaned = _strip_qualifier_suffix(segment)
        if cleaned:
            kept.append(cleaned)
    return " ".join(kept)


def _request_action_present(text: str) -> bool:
    return bool(
        _compound_action_present(text)
        or _SCHEDULING_REQUEST_RE.search(text)
        or _DELEGATION_REQUEST_RE.search(text)
        or _ACTION_ANYWHERE_RE.search(text)
        or _AFTER_YOU_RE.search(text)
        or _CLAUSE_ACTION_RE.search(text)
        or _TO_ACTION_RE.search(text)
        or _GIVE_ACTION_RE.search(text)
        or _COMPOUND_QUESTION_RE.search(text)
    )


def is_training_recall_request(message: Any) -> bool:
    """Return True only for an explicit, read-only approved-training question."""
    if not isinstance(message, str):
        return False
    if _TEACH_COMMAND_RE.search(message) or _SLASH_COMMAND_RE.search(message):
        return False
    text = " ".join(message.split())
    if not text or len(text) > _MAX_MESSAGE_CHARS:
        return False

    core = _core_question_text(text)
    if not core or "!" in core:
        return False
    body = re.sub(r"[.?!]+\s*$", "", core).strip()
    if not body or re.search(r"[!?]", body) or re.search(r"\.\s+\S", body):
        return False
    if not _QUESTION_START_RE.match(body):
        return False
    if _request_action_present(body):
        return False
    if _NEGATED_APPROVAL_RE.search(body):
        return False
    if not _CONTEXT_RE.search(body):
        return False
    anchor = (
        (_MENTOR_RE.search(body) and _APPROVAL_RE.search(body))
        or (_APPROVAL_RE.search(body) and _TRAINING_RE.search(body))
    )
    return bool(anchor)


def _safe_text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > limit:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return None
    return text


def _safe_identifier(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > _MAX_ID_CHARS:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return None
    return text


def _revision_text(
    value: Any, *, limit: int = _MAX_REVISION_CHARS,
) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        if value <= 0:
            return None
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    if not text or len(text) > limit:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return None
    return text


def _decimal_text(value: Any, *, positive: bool = False) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > _MAX_VALUE_CHARS:
        return None
    if not _DECIMAL_RE.fullmatch(text):
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    if positive and number <= 0:
        return None
    return text


def _fixed_references(value: Any) -> tuple[tuple[str, str], ...] | None:
    if not isinstance(value, Mapping):
        return None
    if len(value) > _MAX_FIXED_REFERENCES:
        return None
    references: list[tuple[str, str]] = []
    for cell, raw in value.items():
        if not isinstance(cell, str) or not _CELL_RE.fullmatch(cell):
            return None
        number = _decimal_text(raw)
        if number is None:
            return None
        references.append((cell, number))
    references.sort(key=lambda item: item[0])
    return tuple(references)


def _candidate_from_lesson(
    lesson: Mapping[str, Any], *, role: str, agent_id: str,
) -> dict[str, Any] | None:
    """Validate the typed, renderable fields of one source-checked lesson."""
    if role not in _ROLES or not _ROLE_PATTERN_RE.fullmatch(role):
        return None
    approval = lesson.get("provenance")
    if not isinstance(approval, Mapping):
        return None
    if (
        approval.get("kind") != REVIEWED_FORMULA
        or approval.get("output_role") != role
        or approval.get("agent_id") != agent_id
        or approval.get("workspace_id") != lesson.get("_recall_workspace_id")
        or approval.get("tenant_id") != lesson.get("_recall_tenant_id")
    ):
        return None
    guidance = approval.get("guidance")
    if not isinstance(guidance, Mapping):
        return None
    from core.reviewed_formula_terms import formula_scope

    scope = formula_scope(guidance)
    if not scope:
        return None
    task = _safe_text(scope["task"], _MAX_SCOPE_CHARS)
    category = _safe_text(scope["category"], _MAX_SCOPE_CHARS)
    unit = _safe_text(scope["unit"], _MAX_SCOPE_CHARS)
    sheet = _safe_text(guidance.get("sheet"), _MAX_SHEET_CHARS)
    cell = guidance.get("cell")
    if (
        task is None or category is None or unit is None or sheet is None
        or not isinstance(cell, str) or not _CELL_RE.fullmatch(cell)
    ):
        return None
    formula = guidance.get("formula")
    if (
        not isinstance(formula, str) or not formula.startswith("=")
        or len(formula) > _MAX_FORMULA_CHARS
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in formula)
    ):
        return None
    maximum = _decimal_text(guidance.get("maximum"), positive=True)
    measurement_column = guidance.get("measurement_column")
    references = _fixed_references(guidance.get("fixed_reference_values"))
    if (
        maximum is None or references is None
        or not isinstance(measurement_column, str)
        or not _COLUMN_RE.fullmatch(measurement_column)
    ):
        return None

    freight_status: str | None = None
    try:
        if role == ROLE_FREIGHT_AMOUNT:
            contract = FormulaOutputContract.legacy_freight(approval)
            currency = contract.currency
            output_unit = None
            if approval.get("freight_status") is not None:
                freight_status = approval.get("freight_status")
                if (
                    not isinstance(freight_status, str)
                    or not _SAFE_STATUS_RE.fullmatch(freight_status.strip())
                ):
                    return None
                freight_status = freight_status.strip()
        else:
            contract = FormulaOutputContract.replenishment_quantity(
                approval, guidance)
            currency = None
            output_unit = _safe_text(contract.unit, _MAX_VALUE_CHARS)
            if output_unit is None:
                return None
    except (OutputContractError, TypeError, ValueError):
        return None

    lesson_id = _safe_identifier(lesson.get("id"))
    revision = _revision_text(lesson.get("revision"))
    workbook_revision = _revision_text(
        guidance.get("revision"), limit=_MAX_WORKBOOK_REVISION_CHARS)
    if lesson_id is None or revision is None or workbook_revision is None:
        return None
    source_name = _safe_text(
        lesson.get("_recall_source_name"), _MAX_SOURCE_CHARS)

    return {
        "agent_id": agent_id,
        "lesson_id": lesson_id,
        "revision": revision,
        "workbook_revision": workbook_revision,
        "source_name": source_name,
        "role": role,
        "freight_status": freight_status,
        "task": task,
        "category": category,
        "unit": unit,
        "sheet": sheet,
        "sheet_norm": _normalized_words(sheet),
        "category_norm": _normalized_words(category),
        "cell": cell,
        "formula": formula,
        "fixed_references": references,
        "maximum": maximum,
        "measurement_column": measurement_column,
        "currency": currency,
        "output_unit": output_unit,
    }


def _agent_candidates(
    db: Any, agent_id: str, tenant_id: Any, workspace_id: Any,
) -> list[dict[str, Any]]:
    """Collect source-checked reviewed-formula candidates for one agent."""
    from core import reviewed_formula_terms
    from core.student_learning_service import get_agent_lessons

    try:
        lessons = get_agent_lessons(
            db, agent_id, include_workspace=False, include_context_bound=True,
            limit=_MAX_LESSONS + 1,
        )
    except Exception:  # noqa: BLE001 — unreadable journal is unavailable
        return []
    try:
        ordered = list(lessons or [])
    except TypeError:
        return []
    if len(ordered) > _MAX_LESSONS:
        raise _ScanTruncated("lessons")

    groups: dict[tuple[str, str, str, str], list[Mapping[str, Any]]] = {}
    for lesson in ordered:
        if not isinstance(lesson, Mapping):
            continue
        approval = lesson.get("provenance")
        if not isinstance(approval, Mapping):
            continue
        role = approval.get("output_role")
        if role not in _ROLES or approval.get("kind") != REVIEWED_FORMULA:
            continue
        guidance = approval.get("guidance")
        scope = reviewed_formula_terms.formula_scope(guidance)
        if not scope:
            continue
        key = (role, scope["task"], scope["category"], scope["unit"])
        groups.setdefault(key, []).append(lesson)

    candidates: list[dict[str, Any]] = []
    for (role, task, category, unit), group_lessons in groups.items():
        assignment = {
            "workspace_id": workspace_id,
            "tenant_id": tenant_id,
            "provenance": {
                "agent_id": agent_id,
                "formula_scope": {
                    "task": task, "category": category, "unit": unit,
                },
            },
        }
        try:
            verified = reviewed_formula_terms._source_checked_lessons(
                db, assignment, group_lessons, role=role,
                with_source_names=True)
        except Exception:  # noqa: BLE001 — failed verification fails closed
            continue
        for lesson in verified:
            if not isinstance(lesson, Mapping):
                continue
            decorated = dict(lesson)
            decorated["_recall_workspace_id"] = workspace_id
            decorated["_recall_tenant_id"] = tenant_id
            candidate = _candidate_from_lesson(
                decorated, role=role, agent_id=agent_id)
            if candidate is not None:
                candidates.append(candidate)
    return candidates


def _inflections(word: str) -> set[str]:
    variants = {word}
    if not word:
        return variants
    if word.endswith("ies") and len(word) > 3:
        variants.add(word[:-3] + "y")
    if word.endswith("y") and len(word) > 1:
        variants.add(word[:-1] + "ies")
    if word.endswith(("s", "x", "z", "ch", "sh")):
        variants.add(word + "es")
        if word.endswith("s") and len(word) > 1:
            variants.add(word[:-1])
    else:
        variants.add(word + "s")
    return variants


def _task_tokens_match(task: str, normalized_text: str) -> bool:
    tokens = _normalized_words(str(task).replace("_", " ").replace("-", " "))
    if not tokens:
        return False
    present = set(normalized_text.split())
    task_words = tokens.split()
    if not task_words:
        return False
    return all(
        bool(_inflections(word) & present)
        for word in task_words
        if len(word) >= 2
    )


def _role_hints(normalized_text: str) -> set[str]:
    tokens = set(normalized_text.split())
    hints: set[str] = set()
    if "freight" in tokens:
        hints.add(ROLE_FREIGHT_AMOUNT)
    if any(
        token.startswith("replenish")
        or token in {"reorder", "reorders", "quantity", "quantities"}
        for token in tokens
    ):
        hints.add(ROLE_REPLENISHMENT_QUANTITY)
    return hints


def _has_formula_clue(normalized_text: str) -> bool:
    tokens = set(normalized_text.split())
    return bool(
        _role_hints(normalized_text)
        or tokens & {"formula", "formulae", "formulas"}
    )


_COMMON_UNITS = {
    "kg", "kgs", "lb", "lbs", "oz", "gram", "grams", "ton", "tons",
    "tonne", "tonnes", "meter", "meters", "metre", "metres", "feet",
    "inch", "inches", "hour", "hours", "day", "days",
}
_UNIT_ALIASES = {
    "kgs": "kg", "kilogram": "kg", "kilograms": "kg", "kilo": "kg",
    "kilos": "kg", "lbs": "lb", "pound": "lb", "pounds": "lb",
    "ounce": "oz", "ounces": "oz", "gram": "gram", "grams": "gram",
    "gramme": "gram", "grammes": "gram", "ton": "ton", "tons": "ton",
    "tonne": "tonne", "tonnes": "tonne", "meter": "meter",
    "meters": "meter", "metre": "meter", "metres": "meter",
    "foot": "feet", "feet": "feet", "inch": "inch", "inches": "inch",
    "hour": "hour", "hours": "hour", "day": "day", "days": "day",
    "kilometer": "kilometer", "kilometers": "kilometer",
    "kilometre": "kilometer", "kilometres": "kilometer",
    "centimeter": "centimeter", "centimeters": "centimeter",
    "centimetre": "centimeter", "centimetres": "centimeter",
    "millimeter": "millimeter", "millimeters": "millimeter",
    "millimetre": "millimeter", "millimetres": "millimeter",
    "liter": "liter", "liters": "liter", "litre": "liter",
    "litres": "liter", "gallon": "gallon", "gallons": "gallon",
    "quart": "quart", "quarts": "quart", "pint": "pint", "pints": "pint",
}
_KNOWN_UNITS = frozenset(
    _COMMON_UNITS | set(_UNIT_ALIASES) | set(_UNIT_ALIASES.values())
)
_TASK_FILLER_WORDS = frozenset({
    "a", "about", "absolutely", "all", "allow", "alone", "also", "alter",
    "altering", "alters", "amount", "amounts", "an", "and", "answer",
    "any", "anything", "applies", "applicable", "apply", "applying",
    "approval", "approve", "approved", "approves", "are", "as", "at",
    "available", "be", "been", "being", "by", "can", "cannot", "can't",
    "aren", "cell", "cells", "change", "changed", "changes", "changing",
    "check", "checked", "checks", "confirm", "confirmed", "confirms",
    "contain", "contains", "could", "couldn", "current", "defined", "did",
    "didn", "do", "does", "doesn", "doing", "don", "don't", "dont", "edit",
    "edited", "editing", "edits", "estimate",
    "estimates", "exact", "exist", "exists", "find", "for", "formula",
    "formulae", "formulas", "freight", "from", "gave", "get", "give",
    "given", "gives", "guidance", "had", "hadn", "has", "hasn", "have",
    "haven", "having", "he", "her", "here", "him", "his", "hold", "holds",
    "how", "i", "if", "in", "include", "into", "is", "isn", "it", "its",
    "just", "keep", "know", "known", "leave", "lesson", "lessons", "let",
    "list", "made", "make", "match", "matching", "maybe", "me", "mentor",
    "mentors", "modification",
    "modifications", "modified", "modify", "modifying", "my", "need",
    "never", "no", "none", "not", "nothing", "of", "ok", "okay", "on",
    "one", "only", "or", "our", "out", "over", "per", "permit", "please",
    "possible", "provide", "provided", "provides", "quantity",
    "quantities", "rate", "rates", "read", "recall", "reference",
    "references", "relevant", "remind", "reorder", "reorders", "replenish",
    "replenished", "replenishes", "replenishing", "replenishment", "report",
    "return", "revision", "rule", "rules", "say", "scope", "share", "she",
    "should", "shouldn", "show", "so", "some", "source", "state", "stored",
    "strict", "strictly", "such", "supervisor", "supervisors", "support",
    "supported", "supports", "t", "taught", "teach", "teacher", "teachers",
    "teaches", "teaching", "teachings", "tell", "than", "that", "the",
    "their", "them", "then", "there", "these", "they", "this", "those", "to",
    "touch", "touching", "trainer", "trainers", "training", "trainings",
    "unchanged", "under", "unable", "unavailable", "untouched", "update",
    "updated", "updates", "updating", "us", "use", "used", "uses", "using",
    "value", "values", "verify", "verifiable", "verified", "verifies", "was",
    "wasn", "we", "were", "weren", "what", "when", "where", "which", "who",
    "whom", "whose", "why", "will", "with", "without", "won", "would",
    "wouldn", "write", "writes", "writing", "written", "wrote", "you",
    "your",
})

# Ordinary names for where a rule lives, and courtesy padding around a
# question, are neutral context rather than a different task.
_SOURCE_REFERENCE_WORDS = frozenset({
    "worksheet", "worksheets", "sheet", "sheets", "tab", "tabs",
    "spreadsheet", "spreadsheets", "workbook", "workbooks",
    "page", "pages", "file", "files", "table", "tables",
    "row", "rows", "column", "columns", "cell", "cells",
    "called", "named", "titled", "labeled", "labelled",
})
_COURTESY_WORDS = frozenset({
    "able", "appreciate", "appreciated", "ask", "asking", "assist",
    "assisting", "briefly", "clarify", "clarifying", "curious",
    "describe", "describing", "enough", "explain", "explaining",
    "favor", "favour", "finding", "grateful", "happen", "help",
    "helps", "helping", "kind", "kindly", "locating", "mind",
    "possibly", "quick", "quickly", "sharing", "showing", "telling",
    "thank", "thanks", "willing", "wonder", "wondering",
})
_CONTRACTION_FRAGMENT_WORDS = frozenset({"s", "d"})
_NEUTRAL_CONTEXT_WORDS = (
    _SOURCE_REFERENCE_WORDS
    | _COURTESY_WORDS
    | _CONTRACTION_FRAGMENT_WORDS
)


def _unit_canonical_tokens(unit: Any) -> set[str]:
    tokens = set(_normalized_words(unit).split())
    return {_UNIT_ALIASES.get(token, token) for token in tokens}


# Explicit strict upper bounds that agree with a rule's "strictly below"
# maximum.  Inclusive, lower or range limits are intentionally not parsed here
# and remain unmatched, so they fail closed.
_STRICT_UPPER_BOUND_RE = re.compile(
    r"(?<![a-z0-9])(?:strictly[\s-]+)?"
    r"(?:under|below|beneath|less[\s-]+than|fewer[\s-]+than|"
    r"lower[\s-]+than|smaller[\s-]+than)\s+"
    r"(?<![a-z0-9.+-])(\d+(?:\.\d+)?)"
    r"[\s-]*([a-z][a-z0-9]*)",
    re.IGNORECASE,
)
_INVALID_BOUND = object()

# Negated or excluded comparators such as "not under 500 lb" or "no less than
# 500 lb" express inclusive/lower limits, not an affirmative strict cutoff.
# Check the whole bound clause before the phrase is stripped so leftover
# negation or exclusion words cannot disappear as filler.  Read-only
# instructions in the surrounding clause are removed before that check.
_BOUND_NEGATION_WORDS = frozenset({
    "not", "never", "no", "none", "nothing", "neither", "nor", "without",
    "cannot", "cant", "dont", "doesnt", "didnt", "isnt", "arent", "wasnt",
    "werent", "wont", "wouldnt", "shouldnt", "couldnt", "hasnt", "havent",
    "hadnt", "mustnt", "neednt", "except", "excepting", "exception",
    "exceptions", "excluding", "exclude", "excluded", "barring", "besides",
})
_BOUND_NEGATION_AUXILIARIES = frozenset({
    "don", "doesn", "didn", "isn", "aren", "wasn", "weren", "won",
    "wouldn", "shouldn", "couldn", "hasn", "haven", "hadn", "mustn",
    "needn", "shan", "ain", "can",
})
_BOUND_EXCLUSION_PAIRS = frozenset({
    ("other", "than"), ("rather", "than"), ("instead", "of"),
    ("apart", "from"), ("aside", "from"), ("exclusive", "of"),
    ("free", "from"), ("but", "not"),
})
_BOUND_CLAUSE_BREAK_RE = re.compile(r"[.!?;,:]")
_BOUND_COMPOUND_SEPARATOR_RE = re.compile(
    r"(?:\s*/\s*[a-z]|[-–—]\s*[a-z])", re.IGNORECASE)
_BOUND_FOLLOWING_TOKEN_RE = re.compile(r"\s*([a-z][a-z0-9]*)\b", re.IGNORECASE)
_KNOWN_CANONICAL_UNITS = frozenset(
    _UNIT_ALIASES.get(token, token) for token in _KNOWN_UNITS)


def _bound_context_negated_or_excluded(
    text: str, *, leading: bool,
) -> bool:
    tokens = _normalized_words(text).split()
    for index, token in enumerate(tokens):
        if token in _BOUND_NEGATION_WORDS:
            return True
        if (
            token == "t" and index > 0
            and tokens[index - 1] in _BOUND_NEGATION_AUXILIARIES
        ):
            return True
        if (
            index + 1 < len(tokens)
            and (token, tokens[index + 1]) in _BOUND_EXCLUSION_PAIRS
        ):
            return True
    return False


def _bound_unit_is_compound(qualifier_text: str, end: int) -> bool:
    tail = qualifier_text[end:]
    if _BOUND_COMPOUND_SEPARATOR_RE.match(tail):
        return True
    following_match = _BOUND_FOLLOWING_TOKEN_RE.match(tail)
    if following_match is None:
        return False
    following = following_match.group(1).casefold()
    if following == "per":
        after_per = _normalized_words(
            tail[following_match.end():]).split()
        if not after_per:
            return False
        return after_per[0] not in _TASK_FILLER_WORDS
    canonical = _UNIT_ALIASES.get(following, following)
    return (
        following in _KNOWN_UNITS or canonical in _KNOWN_CANONICAL_UNITS
    )


def _bound_phrase_is_negated_or_excluded(
    qualifier_text: str, match: re.Match[str],
) -> bool:
    prefix = qualifier_text[:match.start()]
    prefix_break = None
    for found in _BOUND_CLAUSE_BREAK_RE.finditer(prefix):
        prefix_break = found
    if prefix_break is not None:
        prefix = prefix[prefix_break.end():]
    suffix = qualifier_text[match.end():]
    suffix_break = _BOUND_CLAUSE_BREAK_RE.search(suffix)
    if suffix_break is not None:
        suffix = suffix[:suffix_break.start()]
    prefix = _READ_ONLY_MODE_RE.sub(" ", prefix)
    suffix = _READ_ONLY_MODE_RE.sub(" ", suffix)
    return (
        _bound_context_negated_or_excluded(prefix, leading=False)
        or _bound_context_negated_or_excluded(suffix, leading=True)
    )


def _requested_bound(
    qualifier_text: str, base_text: str,
) -> tuple[str, object]:
    matches: list[tuple[re.Match[str], str]] = []
    for match in _STRICT_UPPER_BOUND_RE.finditer(qualifier_text):
        phrase = _normalized_words(match.group(0))
        if phrase and _contains_phrase(base_text, phrase):
            matches.append((match, phrase))
    if not matches:
        return base_text, None
    if len(matches) != 1:
        return base_text, _INVALID_BOUND
    match, phrase = matches[0]
    if _bound_phrase_is_negated_or_excluded(qualifier_text, match):
        return base_text, _INVALID_BOUND
    try:
        number = Decimal(match.group(1))
    except InvalidOperation:
        return base_text, _INVALID_BOUND
    if not number.is_finite() or number <= 0:
        return base_text, _INVALID_BOUND
    unit = _normalized_words(match.group(2))
    if not unit or " " in unit:
        return base_text, _INVALID_BOUND
    if _bound_unit_is_compound(qualifier_text, match.end()):
        return base_text, _INVALID_BOUND
    canonical_unit = _UNIT_ALIASES.get(unit, unit)
    return _remove_phrase(base_text, phrase), (number, canonical_unit)


def _bound_matches(candidate: Mapping[str, Any], bound: Any) -> bool:
    if not isinstance(bound, tuple) or len(bound) != 2:
        return False
    number, canonical_unit = bound
    try:
        maximum = Decimal(candidate["maximum"])
    except (InvalidOperation, TypeError, ValueError):
        return False
    if not maximum.is_finite() or maximum != number:
        return False
    return _unit_canonical_tokens(candidate["unit"]) == {canonical_unit}


def _unit_mismatch(candidate: Mapping[str, Any], normalized_text: str) -> bool:
    tokens = normalized_text.split()
    unit_tokens = set(_normalized_words(candidate["unit"]).split())
    unit_canonical = {
        _UNIT_ALIASES.get(token, token) for token in unit_tokens
    }
    for index, token in enumerate(tokens):
        canonical = _UNIT_ALIASES.get(token, token)
        if token in _KNOWN_UNITS and canonical not in unit_canonical:
            return True
        if token != "per" or index + 1 >= len(tokens):
            continue
        following = tokens[index + 1]
        if following in _TASK_FILLER_WORDS:
            continue
        following_canonical = _UNIT_ALIASES.get(following, following)
        if (
            following not in unit_tokens
            and following_canonical not in unit_canonical
        ):
            return True
    return False


def _different_task_mismatch(
    candidate: Mapping[str, Any],
    base_text: str,
    matched_categories: set[str],
) -> bool:
    residual = base_text
    for phrase in matched_categories:
        residual = _remove_phrase(residual, phrase)
    task_words = set(
        _normalized_words(
            str(candidate["task"]).replace("_", " ").replace("-", " ")
        ).split()
    )
    task_variants: set[str] = set()
    for word in task_words:
        task_variants |= _inflections(word)
    unit_tokens = set(_normalized_words(candidate["unit"]).split())
    tokens = residual.split()
    for index, token in enumerate(tokens):
        if (
            token in _TASK_FILLER_WORDS
            or token in _NEUTRAL_CONTEXT_WORDS
            or token in task_variants
        ):
            continue
        if token in unit_tokens or token in _KNOWN_UNITS:
            continue
        if _role_hints(token):
            continue
        if index > 0 and tokens[index - 1] == "per":
            continue
        return True
    return False


def _candidate_matches(
    candidate: Mapping[str, Any],
    *,
    matched_sheets: set[str],
    matched_categories: set[str],
    base_text: str,
    known_tasks: set[str],
    role_hints: set[str],
    requested_bound: Any = None,
) -> bool:
    if candidate["sheet_norm"] not in matched_sheets:
        return False
    if candidate["category_norm"] not in matched_categories:
        return False
    if role_hints and candidate["role"] not in role_hints:
        return False
    if requested_bound is not None and not _bound_matches(
            candidate, requested_bound):
        return False
    if (
        "estimate" in set(base_text.split())
        and candidate["role"] == ROLE_FREIGHT_AMOUNT
        and candidate["freight_status"] != "estimate"
    ):
        return False
    if not _task_tokens_match(candidate["task"], base_text):
        if any(_task_tokens_match(task, base_text) for task in known_tasks):
            return False
    if _different_task_mismatch(candidate, base_text, matched_categories):
        return False
    if _unit_mismatch(candidate, base_text):
        return False
    return True


def _plain_role(candidate: Mapping[str, Any]) -> str:
    if candidate["role"] == ROLE_FREIGHT_AMOUNT:
        status = candidate.get("freight_status")
        if status == "estimate":
            return "Freight estimate"
        if status:
            return f"Freight amount ({status})"
        return "Freight amount"
    return "Replenishment quantity"


def _render_receipt(candidate: Mapping[str, Any]) -> str:
    references = ", ".join(
        f"{cell} = {value}" for cell, value in candidate["fixed_references"]
    ) or "none"
    unit_detail = (
        f"currency {candidate['currency']}"
        if candidate["currency"] is not None
        else f"output unit {candidate['output_unit']}"
    )
    source_name = _safe_text(
        candidate.get("source_name"), _MAX_SOURCE_CHARS)
    source_label = f"Source workbook {source_name}. " if source_name else ""
    return (
        "Approved training rule; not a live workbook check. "
        f"{_plain_role(candidate)}. "
        f"{source_label}"
        f"Scope: {candidate['task']} ({candidate['category']}) on "
        f"{candidate['sheet']}, unit {candidate['unit']}, {unit_detail}; "
        f"applies only when column {candidate['measurement_column']} is "
        f"strictly below {candidate['maximum']} {candidate['unit']}. "
        f"Source cell {candidate['cell']}; formula {candidate['formula']}; "
        f"references {references}. "
        f"Lesson Revision {candidate['revision']}; workbook revision "
        f"{candidate['workbook_revision']}."
    )


def _bounded_metadata_value(value: Any, limit: int = _MAX_ID_CHARS) -> str | None:
    if value is None:
        return None
    text = _safe_identifier(value)
    if text is None or len(text) > limit:
        return None
    return text


def _result(
    message: str,
    *,
    status: str,
    agent_id: Any = None,
    lesson_id: Any = None,
    revision: Any = None,
) -> dict[str, Any]:
    status_text = _safe_text(status, 32) or STATUS_UNAVAILABLE
    if status_text not in {
        STATUS_RECALLED, STATUS_UNAVAILABLE, STATUS_AMBIGUOUS,
        STATUS_CLARIFICATION,
    }:
        status_text = STATUS_UNAVAILABLE
    text = " ".join(str(message or "").split())
    if len(text) > _MAX_RECEIPT_CHARS:
        text = text[: _MAX_RECEIPT_CHARS - 3].rstrip() + "..."
    return {
        "message": text,
        "metadata": {
            "status": status_text,
            "agent_id": _bounded_metadata_value(agent_id, _MAX_ID_CHARS),
            "lesson_id": _bounded_metadata_value(lesson_id, _MAX_ID_CHARS),
            "revision": _bounded_metadata_value(revision, _MAX_REVISION_CHARS),
        },
    }


def _unavailable(agent_id: Any = None) -> dict[str, Any]:
    return _result(
        "Approved training is unavailable for that request: I can't verify "
        "a matching rule, so I can't give the rate, scope or source cell. "
        "No changes were made.",
        status=STATUS_UNAVAILABLE,
        agent_id=agent_id,
    )


def _clarify_subject(agent_id: Any = None) -> dict[str, Any]:
    return _result(
        "Approved training is unavailable without a subject: please name the "
        "worksheet and category so I can match the rule. No changes were made.",
        status=STATUS_CLARIFICATION,
        agent_id=agent_id,
    )


def _clarify_truncated(
    agent_id: Any = None, *, scan: str = "lessons",
) -> dict[str, Any]:
    if scan == "employees":
        text = (
            "More employees exist than I can check safely, so I can't confirm "
            "a unique match. Please name the employee (agent). "
            "No changes were made."
        )
    else:
        text = (
            "More training lessons exist than I can check safely, so I can't "
            "confirm a unique match. Please name the employee (agent) or "
            "narrow the worksheet and category. No changes were made."
        )
    return _result(text, status=STATUS_CLARIFICATION, agent_id=agent_id)


def _ambiguous(agent_id: Any = None) -> dict[str, Any]:
    return _result(
        "More than one approved training rule or employee matches, so I "
        "can't choose safely. Please specify the agent, the exact source "
        "workbook filename, or a narrower sheet and category. "
        "No changes were made.",
        status=STATUS_AMBIGUOUS,
        agent_id=agent_id,
    )


def recall_training(
    db: Any,
    *,
    user: Any,
    agent_id: Any = None,
    message: Any,
) -> dict[str, Any] | None:
    """Recall one verified mentor-approved reviewed formula rule from chat.

    Returns ``None`` for unrelated requests.  Otherwise returns
    ``{"message": str, "metadata": {"status": str, "agent_id": str | None,
    "lesson_id": str | None, "revision": str | None}}``.  Never writes.
    """
    if not is_training_recall_request(message):
        return None
    normalized_text = _normalized_words(message)
    generic_request = not _has_formula_clue(normalized_text)

    try:
        scope = resolve_execution_scope(user) or {}
    except Exception:  # noqa: BLE001 — unresolved scope fails closed
        scope = {}
    tenant_id = scope.get("tenant_id")
    workspace_id = scope.get("workspace_id")
    if (
        db is None or not tenant_id or not workspace_id
        or not isinstance(tenant_id, (str, int, float))
        or not isinstance(workspace_id, (str, int, float))
    ):
        return None if generic_request else _unavailable()

    from core.models import AgentRegistry

    explicit_agent: str | None = None
    if agent_id is not None and str(agent_id).strip() != "":
        explicit_agent = _safe_identifier(agent_id)
        if explicit_agent is None:
            return None if generic_request else _unavailable()

    if explicit_agent is not None:
        try:
            found = db.query(AgentRegistry.id).filter(
                AgentRegistry.id == explicit_agent,
                AgentRegistry.tenant_id == tenant_id,
                AgentRegistry.workspace_id == workspace_id,
            ).first()
        except Exception:  # noqa: BLE001 — lookup failure fails closed
            return None if generic_request else _unavailable()
        if found is None:
            return None if generic_request else _unavailable()
        agent_ids = [explicit_agent]
    else:
        try:
            rows = db.query(AgentRegistry.id).filter(
                AgentRegistry.tenant_id == tenant_id,
                AgentRegistry.workspace_id == workspace_id,
            ).order_by(AgentRegistry.id.asc()).limit(
                _MAX_EMPLOYEES + 1).all()
        except Exception:  # noqa: BLE001 — lookup failure fails closed
            return None if generic_request else _unavailable()
        if rows and len(rows) > _MAX_EMPLOYEES:
            return None if generic_request else _clarify_truncated(
                None, scan="employees")
        agent_ids = []
        for row in rows or []:
            raw = row[0] if not isinstance(row, str) else row
            identifier = _safe_identifier(raw)
            if identifier is not None and identifier not in agent_ids:
                agent_ids.append(identifier)
        if not agent_ids:
            return None if generic_request else _unavailable()

    candidates: list[dict[str, Any]] = []
    for identifier in agent_ids:
        try:
            candidates.extend(
                _agent_candidates(db, identifier, tenant_id, workspace_id)
            )
        except _ScanTruncated:
            return None if generic_request else _clarify_truncated(
                explicit_agent, scan="lessons")
    if not candidates:
        return None if generic_request else _unavailable(explicit_agent)

    known_sources = {
        c["source_name"] for c in candidates if c["source_name"]
    }
    matched_sources = _matched_literal_filenames(message, known_sources)
    if len(matched_sources) > 1:
        return _ambiguous(explicit_agent)
    source_candidates = candidates
    if matched_sources:
        source_candidates = [
            candidate for candidate in candidates
            if candidate["source_name"] in matched_sources
        ]
    qualifier_text = message
    for name in sorted(matched_sources, key=len, reverse=True):
        qualifier_text = _remove_literal_filename(qualifier_text, name)
    qualifier_normalized = _normalized_words(qualifier_text)
    known_sheets = {
        c["sheet_norm"] for c in source_candidates if c["sheet_norm"]
    }
    known_categories = {
        c["category_norm"] for c in source_candidates if c["category_norm"]
    }
    known_tasks = {
        _normalized_words(str(c["task"]).replace("_", " ").replace("-", " "))
        for c in source_candidates
    }
    matched_sheets = _maximal_phrase_matches(
        qualifier_normalized, known_sheets)
    if not matched_sheets:
        return None if generic_request else _clarify_subject(explicit_agent)
    base_text = qualifier_normalized
    for phrase in sorted(matched_sheets, key=len, reverse=True):
        base_text = _remove_phrase(base_text, phrase)
    matched_categories = _maximal_phrase_matches(
        base_text, known_categories)
    if not matched_categories:
        return None if generic_request else _clarify_subject(explicit_agent)
    bound_text = _mask_normalized_phrases(qualifier_text, matched_sheets)
    base_text, requested_bound = _requested_bound(bound_text, base_text)
    if requested_bound is _INVALID_BOUND:
        return None if generic_request else _unavailable(explicit_agent)
    role_hints = _role_hints(base_text)
    matched = [
        candidate for candidate in source_candidates
        if _candidate_matches(
            candidate,
            matched_sheets=matched_sheets,
            matched_categories=matched_categories,
            base_text=base_text,
            known_tasks=known_tasks,
            role_hints=role_hints,
            requested_bound=requested_bound,
        )
    ]
    if not matched:
        return None if generic_request else _unavailable(explicit_agent)
    if len(matched) > 1:
        return _ambiguous(explicit_agent if explicit_agent is not None else None)
    chosen = matched[0]
    return _result(
        _render_receipt(chosen),
        status=STATUS_RECALLED,
        agent_id=chosen["agent_id"],
        lesson_id=chosen["lesson_id"],
        revision=chosen["revision"],
    )


__all__ = [
    "recall_training",
    "is_training_recall_request",
    "STATUS_AMBIGUOUS",
    "STATUS_CLARIFICATION",
    "STATUS_RECALLED",
    "STATUS_UNAVAILABLE",
]
