"""Read-only chat lookup of ordinary human-taught global lessons.

Only explicit questions such as "what did I teach Service Desk about labour on
repair estimates?" or "what have I taught you about X?" are handled.  The
lookup is deterministic, reads active ordinary teacher lessons through
``get_agent_lessons(include_workspace=False)`` and quotes one match as
attributed historical data.  It never calls a model, writes, or acts.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

try:  # Same resolver the reviewed-formula recall path uses.
    from core.personal_scope import resolve_execution_scope
except Exception:  # pragma: no cover - resolved lazily when unavailable
    resolve_execution_scope = None  # type: ignore

# Resolved lazily (or patched by tests) so this module stays importable alone.
get_agent_lessons = None  # type: ignore

_MAX_MESSAGE_CHARS = 800
_MAX_LESSONS = 200
_MAX_EMPLOYEES = 25
_MAX_LESSON_CHARS = 2000
_MAX_NAME_CHARS = 120
_MAX_TARGET_CHARS = 80
_MAX_ID_CHARS = 128
_MAX_REVISION_CHARS = 32
_MAX_RECEIPT_CHARS = 2600

STATUS_RECALLED = "recalled"
STATUS_UNAVAILABLE = "unavailable"
STATUS_AMBIGUOUS = "ambiguous"
STATUS_CLARIFICATION = "clarification"

_MISSING = object()

_LOOKUP_RE = re.compile(
    r"^(?:please\s+)?what\s+(?:did\s+i\s+teach|have\s+i\s+taught)\b(?P<rest>.*)$",
    re.IGNORECASE,
)
_RULE_LOOKUP_RE = re.compile(
    r"^(?:please\s+)?(?:"
    r"what\s+is\s+the\s+rule\s+i\s+taught"
    r"|remind\s+me\s+what\s+i\s+taught"
    r")\b(?P<rest>.*)$",
    re.IGNORECASE,
)
_HOW_SHOW_RE = re.compile(
    r"^(?:please\s+)?how\s+should\s+we\s+show\s+(?P<subject>.+?)\s+"
    r"according\s+to\s+the\s+rule\s+i\s+taught\s+(?P<target>.+)$",
    re.IGNORECASE,
)
_BASED_SHOW_RE = re.compile(
    r"^(?:please\s+)?based\s+on\s+what\s+i\s+taught\s+(?P<target>.+?)\s+"
    r"how\s+should\s+we\s+show\s+(?P<subject>.+)$",
    re.IGNORECASE,
)
_ABOUT_RE = re.compile(r"\s+about(?:\s+|$)", re.IGNORECASE)
_COMPOUND_QUESTION_RE = re.compile(
    r"\b(?:and|then|also)\s+(?:(?:also|then)\s+)?"
    r"(?:what|which|how|when|where|who|why)\b",
    re.IGNORECASE,
)
# A lookup must not swallow a second, action-shaped request.  Only verbs after
# a conjunction/semicolon count; an action word inside the subject is fine.
_COMPOUND_ACTION_RE = re.compile(
    r"(?:\band|\bthen|\balso|,|;)\s+(?:please\s+)?(?:(?:also|then|just)\s+)?"
    r"(?:send|email|create|make|build|draft|quote|calculate|compute|apply|use|"
    r"add|set|change|update|edit|delete|remove|write|save|record|log|post|"
    r"submit|schedule|book|order|approve|reject|confirm|reply|forward|"
    r"generate|prepare|execute|run|perform|open|close|read|show|give|tell|"
    r"list|remind|call|notify|message|assign|delegate|cancel|refund|pay|"
    r"invoice|withdraw|teach|remember)\b",
    re.IGNORECASE,
)
_LABEL_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z ._&()'’/+–-]*$")
# Collective audience nouns are not workspace employees; leave such
# unrelated questions alone instead of treating them as lesson lookups.
_UNRELATED_TARGETS = frozenset({"class"})

_STOPWORDS = frozenset({
    "a", "about", "all", "also", "an", "and", "any", "anything", "are", "as",
    "at", "be", "been", "being", "but", "by", "can", "could", "did", "do",
    "does", "doing", "everything", "for", "from", "general", "give", "had",
    "has", "have", "having", "he", "her", "here", "him", "his", "how", "i",
    "if", "in", "into", "is", "it", "its", "just", "know", "lesson",
    "lessons", "list", "me", "my", "no", "not", "of", "on", "or", "our",
    "please", "policy", "policies", "recall", "recorded", "remember", "rule",
    "rules", "said", "save", "saved", "say", "she", "show", "so", "some",
    "something", "stored", "stuff", "taught", "teach", "teaching", "tell",
    "than", "that", "the", "their", "them", "then", "there", "these", "they",
    "thing", "things", "this", "those", "to", "training", "us", "was", "we",
    "were", "what", "when", "where", "which", "who", "whom", "whose", "why",
    "will", "with", "would", "yes", "you", "your",
})

# Metadata that makes a lesson structured, conditional, scoped, artifact-bound
# or otherwise more than an ordinary prose teacher lesson.
_STRUCTURED_KEYS = (
    "provenance", "details", "conditions", "conditional", "context",
    "format_spec", "applies_to", "decision_options", "unsupported_format_keys",
    "format_errors", "method", "artifact", "artifacts", "policy", "policies",
    "constraints", "goal", "objectives",
)
_FALSE_MARKERS = (
    "withdrawn", "deleted", "revoked", "inactive", "unverified", "invalidated",
    "withdrawn_at", "deleted_at",
)
_FALSE_FLAGS = (
    "active", "is_active", "verified", "is_verified", "teacher_verified",
    "human_verified", "current", "valid",
)
_ALLOWED_STATUSES = frozenset({"active", "verified", "current", "ok"})


class _ScanTruncated(Exception):
    """A bounded scan did not cover every candidate."""


def _tokens(text: Any) -> list[str]:
    if not isinstance(text, str):
        return []
    return re.findall(r"[^\W_]+", text.casefold(), re.UNICODE)


def _normalized_label(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(re.sub(r"[^0-9a-z]+", " ", value.casefold()).split())


def _subject_terms(subject: str) -> list[str]:
    terms: list[str] = []
    for token in _tokens(subject):
        if len(token) < 2 or token in _STOPWORDS:
            continue
        if token not in terms:
            terms.append(token)
    return terms


def _clean_target(raw: str) -> str:
    text = raw.strip().strip(",;:-–—").strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'“”‘’":
        text = text[1:-1].strip()
    if text.casefold().startswith("the "):
        text = text[4:].strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'“”‘’":
        text = text[1:-1].strip()
    return " ".join(text.split())


def _parse_lookup(message: Any) -> dict[str, Any] | None:
    if not isinstance(message, str):
        return None
    raw = message.strip()
    if not raw or len(raw) > _MAX_MESSAGE_CHARS or raw.startswith("/"):
        return None
    text = " ".join(raw.split())
    if text.endswith("?") or text.endswith("."):
        text = text[:-1].strip()
    elif "?" in text:
        return None
    if not text or any(mark in text for mark in ("?", "!", ";")):
        return None
    if re.search(r"\.\s+\S", text):
        return None
    match = _LOOKUP_RE.match(text) or _RULE_LOOKUP_RE.match(text)
    if _COMPOUND_QUESTION_RE.search(text) or _COMPOUND_ACTION_RE.search(text):
        return None
    if match:
        rest = match.group("rest").strip()
        if not rest or re.match(r"^about\b", rest, re.IGNORECASE):
            return None
        about = _ABOUT_RE.search(rest)
        if about:
            target_raw = rest[:about.start()]
            subject_raw = rest[about.end():].strip()
        else:
            target_raw = rest
            subject_raw = ""
    else:
        match = _HOW_SHOW_RE.match(text) or _BASED_SHOW_RE.match(text)
        if not match:
            return None
        target_raw = match.group("target")
        subject_raw = match.group("subject").strip()
    target = _clean_target(target_raw)
    if (
        not target or len(target) > _MAX_TARGET_CHARS
        or not _LABEL_RE.fullmatch(target)
        or _normalized_label(target) in _UNRELATED_TARGETS
    ):
        return None
    while len(subject_raw) >= 2 and subject_raw[0] == subject_raw[-1] and (
        subject_raw[0] in "\"'“”‘’"
    ):
        subject_raw = subject_raw[1:-1].strip()
    terms = _subject_terms(subject_raw)
    if not terms:
        return None  # explicit subject guard: never recall "everything"
    return {
        "target": target,
        "is_you": target.casefold() == "you",
        "subject": subject_raw,
        "terms": terms,
    }


def is_lesson_lookup(message: Any) -> bool:
    """True only for an explicit, read-only lesson question with a subject."""
    return _parse_lookup(message) is not None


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


def _revision_text(value: Any) -> str | None:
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
    if not text or len(text) > _MAX_REVISION_CHARS:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return None
    return text


def _agent_model():
    from core.models import AgentRegistry

    return AgentRegistry


def _extract_agent(
    row: Any, tenant_id: Any = None, workspace_id: Any = None,
) -> dict[str, Any] | None:
    if row is None:
        return None
    aid: Any = _MISSING
    name: Any = _MISSING
    tenant: Any = _MISSING
    workspace: Any = _MISSING
    if isinstance(row, Mapping):
        aid = row.get("id", _MISSING)
        name = row.get("name", _MISSING)
        tenant = row.get("tenant_id", _MISSING)
        workspace = row.get("workspace_id", _MISSING)
    elif isinstance(row, (tuple, list)):
        if not row:
            return None
        aid = row[0]
        if len(row) > 1:
            name = row[1]
        if len(row) > 2:
            tenant = row[2]
        if len(row) > 3:
            workspace = row[3]
    else:
        aid = getattr(row, "id", _MISSING)
        name = getattr(row, "name", _MISSING)
        tenant = getattr(row, "tenant_id", _MISSING)
        workspace = getattr(row, "workspace_id", _MISSING)
        if aid is _MISSING and hasattr(row, "_mapping"):
            mapping = row._mapping
            try:
                aid = mapping.get("id", _MISSING)
                name = mapping.get("name", _MISSING)
                tenant = mapping.get("tenant_id", _MISSING)
                workspace = mapping.get("workspace_id", _MISSING)
            except Exception:  # noqa: BLE001
                return None
    if aid is _MISSING or aid is None:
        return None
    agent_id = _safe_identifier(aid)
    if agent_id is None:
        return None
    if (
        tenant_id is not None and tenant is not _MISSING
        and tenant != tenant_id
    ):
        return None
    if (
        workspace_id is not None and workspace is not _MISSING
        and workspace != workspace_id
    ):
        return None
    agent_name: str | None = None
    if name is not _MISSING and name is not None:
        text = name.strip() if isinstance(name, str) else str(name).strip()
        if text and len(text) <= _MAX_NAME_CHARS and not any(
            ord(ch) < 32 or ord(ch) == 127 for ch in text
        ):
            agent_name = text
    return {"id": agent_id, "name": agent_name}


def _fetch_bound_agent(
    db: Any, agent_id: str, tenant_id: Any, workspace_id: Any,
) -> dict[str, Any] | None:
    AgentRegistry = _agent_model()
    row = (
        db.query(AgentRegistry)
        .filter(
            AgentRegistry.id == agent_id,
            AgentRegistry.tenant_id == tenant_id,
            AgentRegistry.workspace_id == workspace_id,
        )
        .first()
    )
    return _extract_agent(row, tenant_id, workspace_id)


def _fetch_scoped_agents(
    db: Any, tenant_id: Any, workspace_id: Any,
) -> list[dict[str, Any]]:
    AgentRegistry = _agent_model()
    rows = (
        db.query(AgentRegistry)
        .filter(
            AgentRegistry.tenant_id == tenant_id,
            AgentRegistry.workspace_id == workspace_id,
        )
        .order_by(AgentRegistry.id.asc())
        .limit(_MAX_EMPLOYEES + 1)
        .all()
    )
    try:
        row_count = len(rows or [])
    except TypeError:
        raise _ScanTruncated("employees")
    if row_count > _MAX_EMPLOYEES:
        raise _ScanTruncated("employees")
    agents: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows or []:
        agent = _extract_agent(row, tenant_id, workspace_id)
        if agent is not None and agent["id"] not in seen:
            seen.add(agent["id"])
            agents.append(agent)
    return agents


def _load_agent_lessons(db: Any, agent_id: str) -> Any:
    loader = get_agent_lessons
    if loader is None:
        from core.student_learning_service import get_agent_lessons as loader
    return loader(
        db, agent_id, include_workspace=False, limit=_MAX_LESSONS + 1,
    )


def _resolve_scope(user: Any) -> Mapping[str, Any]:
    resolver = resolve_execution_scope
    if resolver is None:
        try:
            from core.personal_scope import resolve_execution_scope as resolver
        except Exception:  # noqa: BLE001
            return {}
    try:
        scope = resolver(user) or {}
    except Exception:  # noqa: BLE001 - unresolved scope fails closed
        return {}
    return scope if isinstance(scope, Mapping) else {}


def _display_name(agent: Mapping[str, Any]) -> str:
    name = agent.get("name")
    return name if isinstance(name, str) and name else str(agent["id"])


def _word_forms(word: str) -> set[str]:
    forms = {word}
    if len(word) > 3 and word.endswith("ies"):
        forms.add(word[:-3] + "y")
    if len(word) > 2 and word.endswith("es"):
        forms.add(word[:-1])
        forms.add(word[:-2])
    if len(word) > 2 and word.endswith("s") and not word.endswith("ss"):
        forms.add(word[:-1])
    if len(word) > 3 and word.endswith("ed"):
        forms.add(word[:-2])
        forms.add(word[:-1])
    if len(word) > 4 and word.endswith("ing"):
        base = word[:-3]
        forms.add(base)
        forms.add(base + "e")
    if len(word) > 2 and word.endswith("y"):
        forms.add(word[:-1] + "ies")
    if word.endswith(("s", "x", "z", "ch", "sh")):
        forms.add(word + "es")
    else:
        forms.add(word + "s")
    if word.endswith("e"):
        forms.add(word + "d")
        forms.add(word[:-1] + "ing")
    else:
        forms.add(word + "ed")
        forms.add(word + "ing")
    return forms


def _candidate_lesson(
    entry: Any,
    agent: Mapping[str, Any],
    tenant_id: Any,
    workspace_id: Any,
) -> dict[str, Any] | None:
    if not isinstance(entry, Mapping):
        return None
    if entry.get("_source_agent_id"):
        return None  # a peer lesson, never this employee's own teaching
    if entry.get("source") != "teacher":
        return None
    if entry.get("teacher_agent_id") != "human_supervisor":
        return None
    scope = entry.get("scope")
    if scope is not None and str(scope).strip().casefold() not in ("", "global"):
        return None
    if entry.get("goal_id"):
        return None
    for key in _STRUCTURED_KEYS:
        if entry.get(key):
            return None
    for key in _FALSE_MARKERS:
        if entry.get(key):
            return None
    for key in _FALSE_FLAGS:
        if entry.get(key) is False:
            return None
    status = entry.get("status")
    if status not in (None, ""):
        if str(status).strip().casefold() not in _ALLOWED_STATUSES:
            return None
    for key, expected in (
        ("workspace_id", workspace_id), ("tenant_id", tenant_id),
    ):
        if key in entry and entry.get(key) not in (None, ""):
            if str(entry.get(key)) != str(expected):
                return None
    for key in ("agent_id", "employee_id"):
        if entry.get(key) not in (None, ""):
            if str(entry.get(key)) != str(agent["id"]):
                return None

    raw_id = entry.get("id")
    if raw_id in (None, ""):
        lesson_id = None
    else:
        lesson_id = _safe_identifier(raw_id)
        if lesson_id is None:
            return None
    raw_revision = entry.get("revision")
    if raw_revision in (None, ""):
        revision = "1"
    else:
        revision = _revision_text(raw_revision)
        if revision is None:
            return None

    raw_text = entry.get("lesson")
    if not isinstance(raw_text, str):
        return None
    text = raw_text.strip()
    if (
        not text or len(text) > _MAX_LESSON_CHARS
        or any(
            (ord(ch) < 32 and ch not in "\n\t") or ord(ch) == 127
            for ch in text
        )
    ):
        return None
    topic = entry.get("topic")
    haystack = set(_tokens(text))
    if isinstance(topic, str):
        haystack.update(_tokens(topic))
    return {
        "agent_id": agent["id"],
        "agent_name": _display_name(agent),
        "lesson_id": lesson_id,
        "revision": revision,
        "text": text,
        "tokens": frozenset(haystack),
    }


def _matches_subject(
    candidate: Mapping[str, Any], required_forms: list[set[str]],
) -> bool:
    tokens = candidate["tokens"]
    return all(forms & tokens for forms in required_forms)


def _bounded_metadata(value: Any, limit: int = _MAX_ID_CHARS) -> str | None:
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
    if status not in {
        STATUS_RECALLED, STATUS_UNAVAILABLE, STATUS_AMBIGUOUS,
        STATUS_CLARIFICATION,
    }:
        status = STATUS_UNAVAILABLE
    text = str(message or "")
    if status != STATUS_RECALLED and len(text) > _MAX_RECEIPT_CHARS:
        text = text[: _MAX_RECEIPT_CHARS - 3].rstrip() + "..."
    return {
        "message": text,
        "metadata": {
            "status": status,
            "agent_id": _bounded_metadata(agent_id),
            "lesson_id": _bounded_metadata(lesson_id),
            "revision": _bounded_metadata(revision, _MAX_REVISION_CHARS),
        },
    }


def _literal_lesson_text(text: str) -> str:
    """Wrap lesson text in Markdown code so it renders literally.

    Code spans/blocks prevent the lesson's own punctuation (including link,
    image or HTML syntax) from rendering as markup while keeping the exact
    text.  Whitespace-bearing lessons use a fenced block so newlines and tabs
    survive instead of being flattened into a single inline code span.
    """
    runs = re.findall(r"`+", text)
    longest = max((len(run) for run in runs), default=0)
    if "\n" in text or "\t" in text:
        fence = "`" * max(3, longest + 1)
        return f"{fence}\n{text}\n{fence}"
    fence = "`" * (longest + 1)
    if text.startswith("`") or text.endswith("`"):
        return f"{fence} {text} {fence}"
    return f"{fence}{text}{fence}"


def _render_recall(candidate: Mapping[str, Any]) -> dict[str, Any]:
    return _result(
        f'{_literal_lesson_text(candidate["text"])}\n'
        f'{candidate["agent_name"]} · Revision {candidate["revision"]} · '
        "Saved lesson only. No action taken.",
        status=STATUS_RECALLED,
        agent_id=candidate["agent_id"],
        lesson_id=candidate["lesson_id"],
        revision=candidate["revision"],
    )


def _unavailable(
    agent_id: Any = None, message: str | None = None,
) -> dict[str, Any]:
    return _result(
        message or (
            "I can't verify a recorded human-taught lesson for that request. "
            "No changes were made."
        ),
        status=STATUS_UNAVAILABLE,
        agent_id=agent_id,
    )


def _ambiguous(agent_id: Any = None, *, employees: bool = False) -> dict[str, Any]:
    if employees:
        message = (
            "More than one employee has that name in this workspace, so I "
            "can't choose safely. Please ask from the employee's own chat. "
            "No changes were made."
        )
    else:
        message = (
            "More than one recorded human-taught lesson matches (duplicate or "
            "conflicting), so I can't choose safely. Please name the employee "
            "or narrow the subject. No changes were made."
        )
    return _result(message, status=STATUS_AMBIGUOUS, agent_id=agent_id)


def _clarify_truncated(
    agent_id: Any = None, *, scan: str = "lessons",
) -> dict[str, Any]:
    if scan == "employees":
        message = (
            "More employees exist than I can check safely, so I can't confirm "
            "a unique match. Please name the employee. No changes were made."
        )
    else:
        message = (
            "More recorded lessons exist than I can check safely, so I can't "
            "confirm a unique match. Please name the employee or narrow the "
            "subject. No changes were made."
        )
    return _result(message, status=STATUS_CLARIFICATION, agent_id=agent_id)


def _clarify_binding(
    bound: Mapping[str, Any], named: Mapping[str, Any],
) -> dict[str, Any]:
    return _result(
        f'This chat is bound to {_display_name(bound)}, but the question '
        f'names {_display_name(named)}, so I can\'t choose safely. Please ask '
        "about one employee. No changes were made.",
        status=STATUS_CLARIFICATION,
        agent_id=bound["id"],
    )


def lookup_lesson(
    db: Any,
    *,
    user: Any,
    agent_id: Any = None,
    message: Any,
) -> dict[str, Any] | None:
    """Quote one matching ordinary human-taught global lesson from chat.

    Returns ``None`` for unrelated or non-explicit requests.  Otherwise returns
    ``{"message": str, "metadata": {"status": str, "agent_id": str | None,
    "lesson_id": str | None, "revision": str | None}}``.  Never writes or acts.
    """
    parsed = _parse_lookup(message)
    if parsed is None:
        return None

    bound_id: str | None = None
    if agent_id is not None and str(agent_id).strip() != "":
        bound_id = _safe_identifier(agent_id)
        if bound_id is None:
            return _unavailable(
                None,
                "The bound employee could not be verified, so I can't check "
                "a recorded lesson. No changes were made.",
            )

    scope = _resolve_scope(user)
    tenant_id = scope.get("tenant_id")
    workspace_id = scope.get("workspace_id")
    if (
        db is None or not tenant_id or not workspace_id
        or not isinstance(tenant_id, (str, int, float))
        or not isinstance(workspace_id, (str, int, float))
    ):
        return _unavailable(
            None,
            "Lesson lookup is unavailable without a verified tenant and "
            "workspace scope for this request. No changes were made.",
        )

    bound_agent: dict[str, Any] | None = None
    if bound_id is not None:
        try:
            bound_agent = _fetch_bound_agent(
                db, bound_id, tenant_id, workspace_id)
        except Exception:  # noqa: BLE001 - failed verification fails closed
            return _unavailable(
                None,
                "I couldn't verify the bound employee in this workspace, so I "
                "can't check a recorded lesson. No changes were made.",
            )
        if bound_agent is None:
            return _unavailable(
                None,
                "The bound employee isn't available in this workspace, so I "
                "can't verify a recorded lesson. No changes were made.",
            )

    targets: list[dict[str, Any]]
    explicit_target = True
    named_target = not parsed["is_you"]

    if named_target:
        try:
            agents = _fetch_scoped_agents(db, tenant_id, workspace_id)
        except _ScanTruncated:
            return _clarify_truncated(
                bound_agent["id"] if bound_agent else None, scan="employees")
        except Exception:  # noqa: BLE001
            return _unavailable(
                None,
                "I couldn't read the workspace's employees safely, so I can't "
                "check a recorded lesson. No changes were made.",
            )
        wanted = _normalized_label(parsed["target"])
        named_matches = [
            agent for agent in agents
            if agent["name"] and _normalized_label(agent["name"]) == wanted
        ]
        if not named_matches:
            return _unavailable(
                bound_agent["id"] if bound_agent else None,
                f'No employee named "{parsed["target"]}" exists in this '
                "workspace, so I can't verify a recorded lesson. "
                "No changes were made.",
            )
        if len(named_matches) > 1:
            return _ambiguous(
                bound_agent["id"] if bound_agent else None, employees=True)
        named_agent = named_matches[0]
        if bound_agent is not None and bound_agent["id"] != named_agent["id"]:
            return _clarify_binding(bound_agent, named_agent)
        if bound_agent is not None:
            targets = [bound_agent]
        else:
            targets = [named_agent]
    elif bound_agent is not None:
        # Bound "you" is scoped to that employee only; peers are never added.
        targets = [bound_agent]
    else:
        try:
            agents = _fetch_scoped_agents(db, tenant_id, workspace_id)
        except _ScanTruncated:
            return _clarify_truncated(None, scan="employees")
        except Exception:  # noqa: BLE001
            return _unavailable(
                None,
                "I couldn't read the workspace's employees safely, so I can't "
                "check a recorded lesson. No changes were made.",
            )
        if not agents:
            return _unavailable(
                None,
                "No employees are available in this workspace, so I can't "
                "verify a recorded lesson. No changes were made.",
            )
        targets = agents
        explicit_target = False

    required_forms = [_word_forms(term) for term in parsed["terms"]]
    matches: list[dict[str, Any]] = []
    for target in targets:
        try:
            lessons = _load_agent_lessons(db, target["id"])
        except Exception:  # noqa: BLE001 - unreadable journal is unavailable
            return _unavailable(
                target["id"] if explicit_target else None,
                "I couldn't read the recorded lessons safely, so I can't "
                "verify a match. No changes were made.",
            )
        if lessons is None:
            ordered: list[Any] = []
        else:
            try:
                ordered = list(lessons)
            except TypeError:
                return _unavailable(
                    target["id"] if explicit_target else None,
                    "I couldn't read the recorded lessons safely, so I can't "
                    "verify a match. No changes were made.",
                )
        if len(ordered) > _MAX_LESSONS:
            return _clarify_truncated(
                target["id"] if explicit_target else None, scan="lessons")
        for entry in ordered:
            candidate = _candidate_lesson(entry, target, tenant_id, workspace_id)
            if candidate is None:
                continue
            if _matches_subject(candidate, required_forms):
                matches.append(candidate)

    target_id = targets[0]["id"] if explicit_target else None
    if not matches:
        if explicit_target:
            message = (
                f"No matching recorded human-taught lesson is available for "
                f"{_display_name(targets[0])} in this workspace. "
                "No changes were made."
            )
        else:
            message = (
                "No matching recorded human-taught lesson is available in "
                "this workspace. No changes were made."
            )
        return _unavailable(target_id, message)
    if len(matches) > 1:
        return _ambiguous(target_id)
    return _render_recall(matches[0])


__all__ = [
    "is_lesson_lookup",
    "lookup_lesson",
    "STATUS_AMBIGUOUS",
    "STATUS_CLARIFICATION",
    "STATUS_RECALLED",
    "STATUS_UNAVAILABLE",
]
