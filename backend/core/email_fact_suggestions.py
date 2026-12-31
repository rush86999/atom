"""Strict schemas and bounds for selected-email-thread suggestions."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.conversation_learning import ConversationEvidence

MAX_SNIPPET_CHARS = 500
MAX_SOURCES = 6
MAX_SUGGESTIONS = 3
MIN_CITATIONS = 1
MAX_CITATIONS = 2


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class EmailSuggestionRequest(_Strict):
    agent_id: str = Field(min_length=1, max_length=200)
    thread_id: str = Field(min_length=1, max_length=200)
    source_revision: str = Field(min_length=1, max_length=200)


class EmailCitationInput(_Strict):
    ref: int = Field(ge=1, le=MAX_SOURCES)
    excerpt: str = Field(min_length=1, max_length=MAX_SNIPPET_CHARS)


class EmailSuggestionInput(_Strict):
    classification: Literal["observed_fact", "standing_rule", "one_off"]
    statement: str = Field(min_length=1, max_length=1000)
    scope: str = Field(min_length=1, max_length=500)
    conflict_note: Optional[str] = Field(
        default=None, min_length=1, max_length=1000,
    )
    citations: list[EmailCitationInput] = Field(
        min_length=MIN_CITATIONS, max_length=MAX_CITATIONS,
    )


class EmailSuggestionOutput(_Strict):
    suggestions: list[EmailSuggestionInput] = Field(
        max_length=MAX_SUGGESTIONS,
    )


def email_suggestion_unavailable(source_revision: str = "") -> dict[str, Any]:
    return {
        "available": False,
        "source_revision": source_revision,
        "suggestions": [],
    }


def bounded_email_sources(evidence: ConversationEvidence) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for message in evidence.messages:
        if len(out) >= MAX_SOURCES:
            break
        if message.source_access_status != "available":
            continue
        text = message.authored_text
        if not isinstance(text, str) or not text.strip():
            continue
        message_id = message.message_id
        revision = message.revision
        if (
            message_id is None
            or not str(message_id).strip()
            or revision is None
            or isinstance(revision, bool)
            or not str(revision).strip()
        ):
            continue
        out.append({
            "message_id": message_id,
            "revision": revision,
            "sent_at": message.sent_at,
            "excerpt": text.strip()[:MAX_SNIPPET_CHARS],
        })
    return out


def format_email_suggestions(
    result: Any,
    sources: list[dict[str, Any]],
    source_revision: str,
) -> Optional[dict[str, Any]]:
    if isinstance(result, EmailSuggestionOutput):
        result = result.model_dump()
    if type(result) is not dict:
        return None
    try:
        parsed = EmailSuggestionOutput.model_validate(result)
    except ValidationError:
        return None
    suggestions = []
    for item in parsed.suggestions:
        if (
            not item.statement.strip()
            or not item.scope.strip()
            or (
                item.conflict_note is not None
                and not item.conflict_note.strip()
            )
        ):
            return None
        citations = []
        for cite in item.citations:
            if (
                type(cite.ref) is not int
                or not 1 <= cite.ref <= len(sources)
                or not cite.excerpt.strip()
            ):
                return None
            source = sources[cite.ref - 1]
            if cite.excerpt not in source["excerpt"]:
                return None
            citations.append({
                "message_id": source["message_id"],
                "revision": source["revision"],
                "sent_at": source["sent_at"],
                "excerpt": cite.excerpt,
            })
        suggestion = {
            "classification": item.classification,
            "statement": item.statement,
            "scope": item.scope,
            "citations": citations,
        }
        if item.conflict_note is not None:
            suggestion["conflict_note"] = item.conflict_note
        suggestions.append(suggestion)
    return {
        "available": True,
        "source_revision": source_revision,
        "suggestions": suggestions,
    }
