"""Resolve a quote line from a reviewed, email-bound service price lesson."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from core.artifact_teaching import evaluate_lesson_context
from core.conversation_learning import normalize_email_source_binding
from core.student_learning_service import MAX_LOG_ENTRIES, get_agent_lessons
from core.employee_work_requests import QuoteLine

_EMAIL_THREAD_SCOPE = "email_canvas_workspace"
_WINDOW_KEYS = ("effective_from", "effective_to")


def _utc_instant(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _window_allows(lesson_context: Mapping[str, Any], now: str) -> bool:
    start_raw = lesson_context.get("effective_from")
    end_raw = lesson_context.get("effective_to")
    if start_raw in (None, "") and end_raw in (None, ""):
        return True
    if start_raw in (None, ""):
        start = None
    else:
        start = _utc_instant(start_raw)
        if start is None:
            return False
    if end_raw in (None, ""):
        end = None
    else:
        end = _utc_instant(end_raw)
        if end is None:
            return False
    current = _utc_instant(now)
    if current is None:
        return False
    if start is not None and end is not None and start >= end:
        return False
    if start is not None and current < start:
        return False
    return end is None or current < end


def _conversation_learning(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    details = entry.get("details")
    learning = details.get("conversation_learning") if isinstance(details, Mapping) else None
    return learning if isinstance(learning, Mapping) else {}


def _positive_finite_rate(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not value or value != value.strip():
        return None
    try:
        rate = Decimal(value)
    except (InvalidOperation, ValueError):
        return None
    if not rate.is_finite() or rate <= 0:
        return None
    return value


def resolve_reviewed_service_price(
    db: Any,
    *,
    agent_id: str,
    workspace_id: str,
    tenant_id: str,
    task_context: Mapping[str, Any],
    quote_line: Mapping[str, Any],
    now: str,
) -> Optional[dict[str, Any]]:
    """Return the reviewed email service price for this task, if any."""
    if not isinstance(task_context, Mapping) or not isinstance(quote_line, Mapping):
        return None
    try:
        line = QuoteLine.model_validate(quote_line)
    except (TypeError, ValueError):
        return None
    if line.price_basis != "rate":
        return None
    if task_context.get("qualification") != line.item_id:
        return None

    match: Optional[dict[str, Any]] = None
    lessons = get_agent_lessons(
        db,
        agent_id,
        limit=MAX_LOG_ENTRIES,
        include_workspace=False,
        include_context_bound=True,
    )
    for entry in lessons or []:
        if not isinstance(entry, Mapping):
            continue
        learning = _conversation_learning(entry)
        if learning.get("source_kind") != "email":
            continue
        if learning.get("source_scope") != _EMAIL_THREAD_SCOPE:
            continue
        if learning.get("agent_id") != agent_id:
            continue
        if learning.get("workspace_id") != workspace_id:
            continue
        if learning.get("tenant_id") != tenant_id:
            continue
        owner_id = learning.get("source_owner_id")
        thread_id = learning.get("thread_id")
        if not isinstance(owner_id, str) or not owner_id:
            continue
        if not isinstance(thread_id, str) or not thread_id:
            continue
        reviewed_by = learning.get("reviewed_by")
        promoted_at = learning.get("promoted_at")
        digest = learning.get("digest")
        revision = learning.get("revision")
        if not isinstance(reviewed_by, str) or not reviewed_by:
            continue
        if not isinstance(promoted_at, str) or not promoted_at:
            continue
        if not isinstance(digest, str) or not digest:
            continue
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            continue

        lesson_context = learning.get("context")
        if not isinstance(lesson_context, Mapping) or not lesson_context:
            continue
        if lesson_context.get("qualification") != line.item_id:
            continue
        if not _window_allows(lesson_context, now):
            continue

        terms = learning.get("commercial_terms")
        if not isinstance(terms, Mapping):
            continue
        service_price = terms.get("service_unit_price")
        if not isinstance(service_price, Mapping):
            continue
        if service_price.get("unit") != line.unit:
            continue
        if service_price.get("currency") != line.currency:
            continue
        rate = _positive_finite_rate(service_price.get("value"))
        if rate is None:
            continue

        try:
            binding = normalize_email_source_binding(
                learning.get("email_source_binding"))
        except ValueError:
            continue
        if not binding:
            continue

        scope = {
            key: value for key, value in lesson_context.items()
            if key not in _WINDOW_KEYS
        }
        evaluation = evaluate_lesson_context(
            scope,
            task_context,
            workspace_id=workspace_id,
            now=None,
        )
        if not isinstance(evaluation, Mapping) or evaluation.get("status") != "applicable":
            continue
        if match is not None:
            return None
        match = {
            "line_item": {**line.manual_line(), "unit_price": rate},
            "receipt": {
                "lesson_id": entry.get("id"),
                "candidate_id": learning.get("candidate_id"),
                "digest": digest,
                "revision": revision,
                "reviewed_by": reviewed_by,
                "promoted_at": promoted_at,
                "email_source_binding": dict(binding),
                "commercial_terms": dict(terms),
            },
        }
    return match
