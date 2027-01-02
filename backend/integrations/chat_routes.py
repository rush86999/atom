"""
Chat Routes - API endpoints for the ATOM chat interface
"""
import asyncio
import logging
import re
import os
import json
from datetime import datetime, timezone

# Add parent directory to path to import from backend
import sys
from typing import Any, Dict, Optional, List
from fastapi import Response, APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

sys.path.append(os.path.join(os.path.dirname(__file__), ".."))

from integrations.chat_orchestrator import (
    ChatOrchestrator,
    SCHEDULE_REVIEW_ASSISTANT_TEXT,
    SCHEDULE_REVIEW_INTENT,
)
from core.auth import get_current_user
from core.chat_fork_write_service import (
    fork_chat_session as _fork_chat_session_decision,
)
from core import log_redaction
from core.llm.routing_overrides import parse_routing_overrides
from core.models import User, UserRole
from core.security.rbac import require_role
from core.database import get_db
from sqlalchemy.orm import Session as _Session
from core.personal_scope import PERSONAL_TENANT_ID as CHAT_ROUTING_TENANT_KEY
from core.chat_message_authority import (
    LEGACY_PLACEHOLDER_USER_IDS,
    is_legacy_placeholder_owner as _is_legacy_placeholder_owner,
    resolve_chat_read_scope as _resolve_chat_read_scope,
)

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Create router
router = APIRouter(prefix="/api/chat", tags=["chat"])

# Initialize chat orchestrator
chat_orchestrator = ChatOrchestrator()


def _context_canvas_id(context: Any) -> Optional[str]:
    """The canvas a chat turn belongs to, from EITHER shape the clients send.

    The canvas panel posts ``context={"canvas": {"id": ..., "canvas_type": ...,
    "name": ...}}`` (the id NESTED under "canvas"), while this module read
    ``context["canvas_id"]``. The key was therefore always absent for real panel
    turns, so canvas agent resolution, the provenance hydration, the teaching
    target and the session binding all silently no-opped — the logs showed
    ``[CHATCTX] request.agent_id=None`` with the canvas plainly present in the
    context (live 2026-09-16). Consequences: the canvas's own hire was never
    attached (so every lesson taught to it was invisible in the panel the
    operator was actually typing into), provenance questions could not be
    answered, and the per-user thread binding never persisted.

    Accepts both spellings so older callers keep working. Fault-isolated.
    """
    if not isinstance(context, dict):
        return None
    direct = context.get("canvas_id")
    if direct:
        return str(direct)
    canvas = context.get("canvas")
    if isinstance(canvas, dict):
        nested = canvas.get("id") or canvas.get("canvas_id")
        if nested:
            return str(nested)
    if isinstance(canvas, str) and canvas:
        return canvas
    return None


def _context_canvas_type(context: Any) -> Optional[str]:
    """The canvas KIND from either shape (see _context_canvas_id)."""
    if not isinstance(context, dict):
        return None
    direct = context.get("canvas_type")
    if direct:
        return str(direct)
    canvas = context.get("canvas")
    if isinstance(canvas, dict) and canvas.get("canvas_type"):
        return str(canvas["canvas_type"])
    return None


def _resolve_canvas_agent_id(canvas_id: str, tenant_id: Optional[str]) -> Optional[str]:
    """Which hire works this canvas? Resolution mirrors the training panel's
    provenance order (api/agent_maturity_routes.get_canvas_training_context):
    the per-canvas context binding first, then canvas audit provenance. Only
    returns agents that still exist in the registry. Fault-isolated.
    """
    if not canvas_id:
        return None
    try:
        from core.database import get_db_session
        from core.models import AgentRegistry, CanvasAudit, CanvasContext
        from sqlalchemy import desc

        with get_db_session() as db:
            ctx = (
                db.query(CanvasContext)
                .filter(CanvasContext.canvas_id == canvas_id)
                .first()
            )
            candidates: list = []
            if ctx is not None and ctx.agent_id:
                candidates.append(ctx.agent_id)
            # Several audit rows can share a created_at timestamp (same
            # commit) — collect a handful of distinct agent ids, don't bet
            # the resolution on tie-broken ordering.
            for (audit_agent,) in (
                db.query(CanvasAudit.agent_id)
                .filter(
                    CanvasAudit.canvas_id == canvas_id,
                    CanvasAudit.agent_id.isnot(None),
                )
                .order_by(desc(CanvasAudit.created_at))
                .limit(5)
                .all()
            ):
                if audit_agent and audit_agent not in candidates:
                    candidates.append(audit_agent)
            for agent_id in candidates:
                agent = (
                    db.query(AgentRegistry)
                    .filter(AgentRegistry.id == agent_id)
                    .first()
                )
                if agent is not None:
                    return str(agent.id)
        return None
    except Exception as e:
        logger.debug(f"canvas agent resolution skipped: {e}")
        return None


def _canvas_provenance_context(
    canvas_id: Optional[str],
    current_session_id: Optional[str],
    max_messages: int = 8,
) -> Optional[Dict[str, Any]]:
    """Hydrate the ORIGIN conversation of a canvas: the chat thread this
    canvas was created from, resolved through the create-audit row's
    ``session_id`` (written by chat_draft_to_canvas).

    The canvas panel starts its own session, so a turn on /canvas/{id} had
    ``conversation_history: []`` even minutes after "generate the draft" —
    the co-editor honestly answered "I don't know who wrote this draft" to
    the provenance question that follows it (observed live 2026-09-02,
    canvas da27bb76…: the origin thread aca15165… sat one query away). The
    returned messages ride to the orchestrator as ``context[
    'canvas_provenance']`` and enter the prompts as clearly-labeled,
    non-evidentiary background. Skipped when the canvas was created in the
    SAME session that is chatting now (the live transcript already has it).
    Fault-isolated: any failure returns None and the turn proceeds without
    provenance.
    """
    if not canvas_id:
        return None
    try:
        from sqlalchemy import asc, desc

        from core.database import get_db_session
        from core.models import CanvasAudit, ChatMessage

        with get_db_session() as db:
            create_row = (
                db.query(CanvasAudit.session_id)
                .filter(
                    CanvasAudit.canvas_id == str(canvas_id),
                    CanvasAudit.action_type == "create",
                )
                .order_by(asc(CanvasAudit.created_at))
                .first()
            )
            origin_session = (create_row or (None,))[0] if create_row else None
            if not origin_session or origin_session == current_session_id:
                return None
            rows = (
                db.query(ChatMessage)
                .filter(ChatMessage.conversation_id == origin_session)
                .order_by(desc(ChatMessage.created_at))
                .limit(max_messages)
                .all()
            )
            messages = [
                {"role": row.role, "content": str(row.content or "")}
                for row in reversed(rows)
                if (row.role or "") in ("user", "assistant")
                and str(row.content or "").strip()
            ]
            if not messages:
                return None
            return {"session_id": origin_session, "messages": messages}
    except Exception as e:
        logger.debug(f"canvas provenance hydration skipped: {e}")
        return None


def _bind_canvas_chat_session(
    canvas_id: Optional[str],
    canvas_type: str,
    user_id: str,
    tenant_id: Optional[str],
    agent_id: Optional[str],
    session_id: Optional[str],
    operation_id: Optional[str] = None,
) -> bool:
    """Record which chat conversation is serving a canvas's co-editor panel.

    Stored in the canvas's per-user context row (CanvasContext.current_state
    under ``chat_session_id``) so the /canvas/{id} panel can reattach to the
    same thread on ANY device — a localStorage pointer only ever worked in the
    browser that wrote it. Latest turn wins, mirroring the panel's own
    behavior. Fault-isolated: a binding failure never breaks the chat turn.
    """
    if not canvas_id or not session_id or session_id in ("new", "unknown"):
        return False
    try:
        from core.database import get_db_session
        from core.service_factory import ServiceFactory

        with get_db_session() as db:
            service = ServiceFactory.get_canvas_context_service(
                db, tenant_id=tenant_id
            )
            from services.canvas_context_service import canvas_context_turn_operation
            original = canvas_context_turn_operation("bind", user_id, canvas_id, operation_id)
            return bool(service.bind_context(
                canvas_id=str(canvas_id), canvas_type=canvas_type or "generic",
                user_id=user_id, agent_id=agent_id, session_id=str(session_id), operation_id=original))

    except Exception as e:
        # Warning, not debug: a binding that silently never persists looks
        # exactly like "panel history doesn't survive refresh" (e.g. a
        # production install whose migrations lack canvas_contexts).
        logger.warning(f"canvas chat-session binding skipped: {e}")
        return False


def _goal_inference_enabled() -> bool:
    """Whether chat teaching may INFER a goal scope (kill switch).

    Inference only ever narrows a lesson to a goal the agent is actively
    working, and the confirmation card shows that scope with a one-click
    widen — but a deployment that would rather every chat lesson be global
    can turn it off."""
    try:
        from core.runtime_settings import get_bool_setting

        return bool(get_bool_setting("ATOM_CHAT_TEACH_GOAL_INFERENCE", True))
    except Exception:  # noqa: BLE001
        return str(os.getenv("ATOM_CHAT_TEACH_GOAL_INFERENCE", "true")).strip().lower() in (
            "1", "true", "yes", "on",
        )


async def _teach_command_response(
    *,
    request: "ChatMessageRequest",
    db: _Session,
    current_user: User,
    active_user_id: str,
    session_id: Optional[str],
    context_with_agent: Dict[str, Any],
    canvas_id: Optional[str],
    workspace_id: str,
    agent_id: Optional[str],
    lesson: str,
) -> "ChatMessageResponse":
    """Deterministic reply for an explicit ``/teach <rule>`` chat command.

    Teaching is a training instruction, not a task, so it must NOT be handed
    to the reply model — which could reword the rule, hedge, or claim a save
    that never happened. The lesson is written through the shared delivery
    composite (``core/chat_teaching`` → ``deliver_teacher_lesson``) and the
    reply is built from the real outcome. The turn is recorded through the
    orchestrator's own session helpers so it survives restart/rehydration
    exactly like any other chat turn.

    SCOPE. A lesson is usually ABOUT whatever the agent is working on, so the
    goal is resolved in two steps, cheapest and most reliable first:
    1. EXPLICIT — the chat carried ``goal_run_id`` (opened from a run page).
       Deterministic; no model call.
    2. INFERRED — plain chat with an agent that has live goals: one small
       structured call picks the goal the rule clearly belongs to, or none.
       Suggestion-grade, and the card always shows the scope so the user can
       widen it in one click.
    """
    import uuid as _uuid

    from core.chat_teaching import teach_from_chat

    goal_id: Optional[str] = None
    goal_label: Optional[str] = None
    goal_inferred = False

    # 1) Explicit: the chat was opened from a goal run.
    try:
        from core.chat_teaching import goal_context_for_run

        _run_ctx = goal_context_for_run(db, (context_with_agent or {}).get("goal_run_id"))
        if _run_ctx:
            goal_id = _run_ctx["goal_id"]
            goal_label = _run_ctx.get("title") or None
    except Exception as run_ctx_err:  # noqa: BLE001
        logger.debug(f"teach goal context skipped: {run_ctx_err}")

    # 2) Inferred: only for an agent with live goals, and only when enabled.
    if goal_id is None and agent_id and _goal_inference_enabled():
        try:
            from core.chat_teaching import active_goals_for_agent, infer_lesson_goal

            _candidates = active_goals_for_agent(db, agent_id)
            if _candidates:
                _match = await infer_lesson_goal(
                    getattr(chat_orchestrator, "llm_service", None),
                    lesson=lesson,
                    candidates=_candidates,
                )
                if _match:
                    goal_id = _match["goal_id"]
                    goal_label = _match.get("title") or None
                    goal_inferred = True
        except Exception as infer_err:  # noqa: BLE001 — inference is optional
            logger.debug(f"teach goal inference skipped: {infer_err}")

    notice: Dict[str, Any]
    try:
        notice = teach_from_chat(
            db,
            agent_id=agent_id,
            lesson=lesson,
            canvas_id=canvas_id,
            workspace_id=workspace_id,
            goal_id=goal_id,
            goal_title=goal_label,
            goal_inferred=goal_inferred,
        )
    except Exception as e:  # noqa: BLE001 — never 500 a chat turn on a teach
        logger.error(f"Teach-from-chat failed: {e}")
        notice = {
            "status": "error",
            "lesson": lesson,
            "message": "I couldn't save that lesson — nothing was changed.",
        }

    resolved_session_id = session_id or str(_uuid.uuid4())
    try:
        session = chat_orchestrator._get_or_create_session(
            active_user_id, resolved_session_id, context_with_agent
        )
        chat_orchestrator._update_session(
            session,
            request.message,
            {
                "success": True,
                "message": notice.get("message", ""),
                "data": {"teaching": notice},
            },
            {"primary_intent": "teaching", "confidence": 1.0},
        )
    except Exception as record_err:  # noqa: BLE001
        logger.debug(f"teach-command session record skipped: {record_err}")

    try:
        _bind_canvas_chat_session(
            canvas_id=canvas_id,
            canvas_type=(request.context or {}).get("canvas_type") or "generic",
            user_id=active_user_id,
            tenant_id=getattr(current_user, "tenant_id", None),
            agent_id=agent_id,
            session_id=resolved_session_id,
            operation_id=request.request_id,
        )
    except Exception as bind_err:  # noqa: BLE001
        logger.debug(f"teach-command canvas bind skipped: {bind_err}")

    # ``success`` stays True even for a failed save: the request was processed
    # and the outcome is carried in metadata.teaching. A False here makes the
    # client throw its generic error bubble and swallow the real message.
    return ChatMessageResponse(
        success=True,
        message=notice.get("message", ""),
        session_id=resolved_session_id,
        intent="teaching",
        confidence=1.0,
        suggested_actions=[],
        requires_confirmation=False,
        next_steps=[],
        timestamp=datetime.utcnow().isoformat(),
        metadata={"teaching": notice},
    )


async def _teaching_suggestion_response(
    *,
    request: "ChatMessageRequest",
    current_user: User,
    active_user_id: str,
    session_id: Optional[str],
    context_with_agent: Dict[str, Any],
    canvas_id: Optional[str],
    agent_id: Optional[str],
    notice: Dict[str, Any],
) -> "ChatMessageResponse":
    """Deterministic reply carrying a confirm-first teaching suggestion.

    The detected cue is NEVER saved here: the notice goes straight to the
    existing TeachingNotice review (``metadata.teaching``) using the same
    session recording and canvas binding as /teach and training recall.
    """
    import uuid as _uuid

    resolved_session_id = session_id or str(_uuid.uuid4())
    try:
        session = chat_orchestrator._get_or_create_session(
            active_user_id, resolved_session_id, context_with_agent
        )
        chat_orchestrator._update_session(
            session,
            request.message,
            {
                "success": True,
                "message": notice.get("message", ""),
                "data": {"teaching": notice},
            },
            {"primary_intent": "teaching", "confidence": 1.0},
        )
    except Exception as record_err:  # noqa: BLE001
        logger.debug(f"teaching-suggestion session record skipped: {record_err}")

    try:
        _bind_canvas_chat_session(
            canvas_id=canvas_id,
            canvas_type=(request.context or {}).get("canvas_type") or "generic",
            user_id=active_user_id,
            tenant_id=getattr(current_user, "tenant_id", None),
            agent_id=agent_id,
            session_id=resolved_session_id,
            operation_id=request.request_id,
        )
    except Exception as bind_err:  # noqa: BLE001
        logger.debug(f"teaching-suggestion canvas bind skipped: {bind_err}")

    return ChatMessageResponse(
        success=True,
        message=notice.get("message", ""),
        session_id=resolved_session_id,
        intent="teaching",
        confidence=1.0,
        suggested_actions=[],
        requires_confirmation=False,
        next_steps=[],
        timestamp=datetime.utcnow().isoformat(),
        metadata={"teaching": notice},
    )


def _normalize_request_attachments(request: "ChatMessageRequest") -> None:
    """Fold top-level attachments into the canonical context.attachments shape."""
    attachments = getattr(request, "attachments", None)
    if attachments is None:
        return
    context = request.context if isinstance(request.context, dict) else {}
    existing = context.get("attachments")
    if existing is not None:
        if existing != attachments:
            raise HTTPException(
                status_code=400,
                detail=(
                    "conflicting attachments: request.attachments and "
                    "context.attachments were both provided with different values"
                ),
            )
        return
    request.context = {**context, "attachments": attachments}


def _strip_untrusted_schedule_review_marker(response: Any) -> Any:
    """Remove review metadata unless produced by the trusted internal path.

    Schedule-review responses are returned directly by that branch, so the
    ordinary model-reply path must never relay the marker or durable message
    identity copied from request context or invented by a model.
    """
    if not isinstance(response, dict):
        return response
    review_keys = (
        "schedule_review_request",
        "schedule_review_message_id",
    )
    for key in ("data", "metadata"):
        container = response.get(key)
        if isinstance(container, dict) and any(
            field in container for field in review_keys
        ):
            cleaned = dict(container)
            for field in review_keys:
                cleaned.pop(field, None)
            response[key] = cleaned
    return response


_SCHEDULE_REVIEW_MEDIA_DETAIL = (
    "Schedule review is a text-only review turn; media and "
    "attachments are not supported."
)
_SCHEDULE_REVIEW_DURABLE_DETAIL = (
    "Schedule review could not be confirmed as recorded durably; "
    "the save outcome is uncertain, so check chat history before "
    "retrying."
)
_SCHEDULE_REVIEW_FAILED_CODE = "schedule_review_failed"
_SCHEDULE_REVIEW_SAFE_DETAILS = frozenset({
    _SCHEDULE_REVIEW_MEDIA_DETAIL,
    _SCHEDULE_REVIEW_DURABLE_DETAIL,
    "Access denied",
    "Chat history is temporarily unavailable; retry.",
})


def _schedule_review_default_error_detail(status_code: int) -> str:
    if status_code == 400:
        return "Schedule review request was rejected."
    if status_code == 403:
        return "Access denied"
    if status_code == 404:
        return "Schedule review session was not found."
    if status_code == 503:
        return (
            "Schedule review is temporarily unavailable; retry with a new "
            "request ID."
        )
    return "Schedule review failed."


def _schedule_review_failure_status_and_detail(
    error: HTTPException,
) -> tuple[int, str]:
    """Return a validated status and a safe, persistable detail string.

    Never persist ``str(error)`` or an arbitrary exception detail: only the
    fixed review messages this module itself raises are eligible for exact
    preservation; anything else is replaced by a status-appropriate generic.
    """
    try:
        status_code = int(getattr(error, "status_code", 0) or 0)
    except (TypeError, ValueError):
        status_code = 503
    if not 400 <= status_code <= 599:
        status_code = 503
    raw_detail = getattr(error, "detail", None)
    if (
        isinstance(raw_detail, str)
        and raw_detail in _SCHEDULE_REVIEW_SAFE_DETAILS
    ):
        return status_code, raw_detail
    return status_code, _schedule_review_default_error_detail(status_code)


def _complete_schedule_review_failure(
    db: _Session,
    treq: Any,
    error: HTTPException,
    *,
    session_id: Optional[str],
) -> None:
    """Pin a terminal non-success for a failed keyed review-only turn.

    The reservation must not remain in-progress forever. ``transport.complete``
    marks the key COMPLETED with a failure projection so the same key replays
    this status/detail without re-execution; a new key is required to recover.
    """
    if not treq:
        return
    try:
        record, _tenant = treq
        status_code, safe_detail = _schedule_review_failure_status_and_detail(
            error
        )
        from core import chat_transport as _transport

        _transport.complete(
            db,
            record,
            finalized={
                "success": False,
                "message": safe_detail,
                "session_id": session_id or "",
                "intent": SCHEDULE_REVIEW_INTENT,
                "confidence": 0.0,
                "suggested_actions": [],
                "requires_confirmation": False,
                "next_steps": [],
                "timestamp": datetime.utcnow().isoformat(),
                "error_code": _SCHEDULE_REVIEW_FAILED_CODE,
                "failure_reason": str(status_code),
                "outcome": "failed",
            },
        )
    except Exception as complete_error:  # noqa: BLE001 — never mask original
        logger.warning(
            "schedule review failure pin skipped (%s)",
            type(complete_error).__name__,
        )


async def _schedule_review_response(
    *,
    request: "ChatMessageRequest",
    db: _Session,
    current_user: User,
    active_user_id: str,
    session_id: Optional[str],
) -> "ChatMessageResponse":
    """Non-executing, review-only chat turn.

    Uses the same durable ownership gate as chat reads, refuses media, and
    records the prompt plus fixed neutral assistant text through the
    orchestrator's explicit trusted review writer. Never dispatches teach,
    training recall, workflows, or a model call.
    """
    import uuid as _uuid

    context = request.context if isinstance(request.context, dict) else {}
    resolved_session_id = session_id or str(_uuid.uuid4())

    if session_id:
        read_decision = _authorize_chat_read(session_id, current_user, db=db)
        known_session = chat_orchestrator.conversation_sessions.get(session_id)
        if known_session is not None:
            if read_decision.get("source") == "no_durable_session":
                if not _ensure_session_access(known_session, current_user):
                    raise HTTPException(status_code=403, detail="Access denied")
            else:
                _sync_session_owner_from_read(
                    known_session, current_user, read_decision
                )

    if _request_has_media_or_attachments(request):
        raise HTTPException(
            status_code=400,
            detail=_SCHEDULE_REVIEW_MEDIA_DETAIL,
        )

    session_context = {
        **context,
        "agent_id": getattr(request, "agent_id", None) or context.get("agent_id"),
    }
    try:
        session = chat_orchestrator._get_or_create_session(
            active_user_id, resolved_session_id, session_context
        )
        if isinstance(session, dict):
            resolved_session_id = str(
                session.get("id")
                or session.get("session_id")
                or resolved_session_id
            )
        durable_id = chat_orchestrator.record_schedule_review_turn(
            session, request.message
        )
    except HTTPException:
        raise
    except Exception as record_err:  # noqa: BLE001 — honest unavailability
        logger.warning(
            "Schedule review durable record failed for session %s: %s",
            resolved_session_id, type(record_err).__name__,
        )
        raise HTTPException(
            status_code=503,
            detail=_SCHEDULE_REVIEW_DURABLE_DETAIL,
        ) from record_err

    if not durable_id:
        raise HTTPException(
            status_code=503,
            detail=_SCHEDULE_REVIEW_DURABLE_DETAIL,
        )

    return ChatMessageResponse(
        success=True,
        message=SCHEDULE_REVIEW_ASSISTANT_TEXT,
        session_id=resolved_session_id,
        intent=SCHEDULE_REVIEW_INTENT,
        confidence=1.0,
        suggested_actions=[],
        requires_confirmation=False,
        next_steps=[],
        timestamp=datetime.utcnow().isoformat(),
        metadata={
            "schedule_review_request": request.message,
            "schedule_review_message_id": str(durable_id),
        },
    )


def _request_has_media_or_attachments(request: "ChatMessageRequest") -> bool:
    """Whether a turn carries non-text input the recall lookup must not handle."""
    if request.images or getattr(request, "attachments", None):
        return True
    context = request.context if isinstance(request.context, dict) else {}
    return any(
        context.get(key)
        for key in (
            "images", "attachments", "attachment", "files",
            "documents", "attached_files", "uploads",
        )
    )


_EXPLICIT_FORMULA_ONLY_RE = re.compile(
    r"\b(?:formula|formulae|formulas)\b", re.IGNORECASE,
)


def _recall_notice_status(notice: Any) -> Optional[str]:
    if not isinstance(notice, dict):
        return None
    metadata = notice.get("metadata")
    if not isinstance(metadata, dict):
        return None
    status = metadata.get("status")
    return status if isinstance(status, str) else None


async def _training_recall_response(
    *,
    request: "ChatMessageRequest",
    db: _Session,
    current_user: User,
    active_user_id: str,
    session_id: Optional[str],
    context_with_agent: Dict[str, Any],
    canvas_id: Optional[str],
    agent_id: Optional[str],
    recall: Dict[str, Any],
) -> "ChatMessageResponse":
    """Deterministic reply for an approved-training recall match.

    The lookup is synchronous and read-only. The answer is delivered as-is
    (no model fallback, no image processing, no training credit), and the
    turn is recorded and canvas-bound through the same helpers as /teach.
    Session writes respect the durable/ownership gates: a foreign session
    is never adopted or overwritten.
    """
    import uuid as _uuid

    resolved_session_id = session_id or str(_uuid.uuid4())

    if session_id:
        read_decision = _authorize_chat_read(session_id, current_user, db=db)
        known_session = chat_orchestrator.conversation_sessions.get(session_id)
        if known_session is not None:
            if read_decision.get("source") == "no_durable_session":
                if not _ensure_session_access(known_session, current_user):
                    raise HTTPException(status_code=403, detail="Access denied")
            else:
                _sync_session_owner_from_read(known_session, current_user, read_decision)

    try:
        session = chat_orchestrator._get_or_create_session(
            active_user_id, resolved_session_id, context_with_agent
        )
        if isinstance(session, dict):
            resolved_session_id = str(
                session.get("id")
                or session.get("session_id")
                or resolved_session_id
            )
        chat_orchestrator._update_session(
            session,
            request.message,
            {
                "success": True,
                "message": recall.get("message", ""),
                "data": {"training_recall": recall},
            },
            {"primary_intent": "training_recall", "confidence": 1.0},
        )
    except Exception as record_err:  # noqa: BLE001
        logger.debug(f"training-recall session record skipped: {record_err}")

    try:
        _bind_canvas_chat_session(
            canvas_id=canvas_id,
            canvas_type=(request.context or {}).get("canvas_type") or "generic",
            user_id=active_user_id,
            tenant_id=getattr(current_user, "tenant_id", None),
            agent_id=agent_id,
            session_id=resolved_session_id,
            operation_id=request.request_id,
        )
    except Exception as bind_err:  # noqa: BLE001
        logger.debug(f"training-recall canvas bind skipped: {bind_err}")

    return ChatMessageResponse(
        success=True,
        message=recall.get("message", ""),
        session_id=resolved_session_id,
        intent="training_recall",
        confidence=1.0,
        suggested_actions=[],
        requires_confirmation=False,
        next_steps=[],
        timestamp=datetime.utcnow().isoformat(),
        metadata={"training_recall": recall},
    )


def _persist_session_rebind(session_id: str, user_id: str) -> bool:
    """Durably re-point a reclaimed legacy session at its new owner.

    Delegates to the session manager so BOTH persistence stores are updated:
    the DB row (if present) and the startup JSON file (the store the
    orchestrator reloads at boot). A rebind that only touches memory would
    revert to placeholder ownership after a restart and expose the session to
    re-claiming (Greptile PR #582 finding). Returns True if the rebind was
    durably recorded in at least one store.
    """
    try:
        manager = chat_orchestrator.session_manager
        if manager is not None:
            return bool(manager.rebind_session_owner(session_id, user_id))
    except Exception as e:
        logger.warning(f"Could not persist session rebind: {e}")
    return False


def _ensure_session_access(session: Dict[str, Any], current_user: User) -> bool:
    """Return whether ``current_user`` may access ``session``.

    Legacy placeholder-owned sessions are reclaimed (rebound in the shared
    in-memory store and durably persisted) for the caller; a session owned by
    a different *real* user is refused. Reclamation fails closed: if the
    rebind cannot be recorded durably, access is refused and the in-memory
    rebind is rolled back, so the session can never revert to a claimable
    placeholder after a restart.
    """
    if current_user is None:
        # Greptile P1 (PR #591): an unresolvable user must never pass the
        # ownership check — previously the None case skipped this guard.
        return False
    owner = session.get("user_id")
    if owner is not None and str(owner) != str(current_user.id):
        if _is_legacy_placeholder_owner(owner):
            session["user_id"] = str(current_user.id)
            session_id = session.get("id") or session.get("session_id")
            if session_id and not _persist_session_rebind(str(session_id), str(current_user.id)):
                # Roll back the in-memory rebind and refuse access: without a
                # durable transfer the session reverts to placeholder ownership
                # after a restart and could be claimed by a different caller.
                session["user_id"] = owner
                logger.warning(
                    f"Refused to reclaim legacy chat session {session_id} "
                    f"(was owner={owner!r}) for user {current_user.id}: "
                    f"rebind could not be persisted durably"
                )
                return False
            logger.info(
                f"Reclaimed legacy chat session {session_id} (was owner={owner!r}) "
                f"for user {current_user.id}"
            )
            return True
        return False
    return True

# ---------------------------------------------------------------------------
# Public read-envelope authority
# ---------------------------------------------------------------------------
def _claim_legacy_read_session(
    db: _Session, decision: Dict[str, Any], current_user: User
) -> None:
    """Durably reclaim a placeholder-owned conversation for this reader.

    The CAS mirrors the write path: the row must still carry the exact
    placeholder owner observed, so two callers racing on the same legacy
    session cannot both claim it. The durable row — never the in-memory or
    JSON-file label — is the authority this read was granted against.
    """
    from sqlalchemy import update

    from core.models import ChatSession

    session_id = str(decision.get("session_id") or "").strip()
    raw_owner = decision.get("durable_raw_owner")
    condition = ChatSession.id == session_id
    if raw_owner is None:
        condition = condition & ChatSession.user_id.is_(None)
    else:
        condition = condition & (ChatSession.user_id == str(raw_owner))
    try:
        frozen = db.execute(
            update(ChatSession)
            .where(condition)
            .values(
                user_id=str(current_user.id),
                updated_at=ChatSession.updated_at,
            )
        )
        if frozen.rowcount != 1:
            db.rollback()
            logger.warning(
                "Chat read reclaim lost the race for session %s", session_id)
            raise HTTPException(status_code=403, detail="Access denied")
        db.commit()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — unreadable is not permission
        db.rollback()
        logger.warning(
            "Chat read reclaim failed for session %s (%s)",
            session_id, type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="The conversation's owner could not be verified",
        ) from exc
    # Sync the legacy JSON file the orchestrator reloads at boot. The DB row
    # is already durable; a file-sync failure cannot re-open the session
    # because every read re-checks the DB owner.
    if not _persist_session_rebind(session_id, str(current_user.id)):
        logger.warning(
            "Chat read reclaim persisted in DB but not in the legacy file "
            "store for session %s", session_id)


def _authorize_chat_read(
    session_id: str,
    current_user: User,
    db: Optional[_Session] = None,
) -> Dict[str, Any]:
    """Authorize a public chat read against the durable owner/scope.

    The in-memory cache and the legacy JSON file are never authority: every
    call re-reads the durable ``ChatSession`` owner. A decision of
    ``no_durable_session`` preserves the pre-existing in-memory/lazy-init
    contract for empty caller-owned sessions; everything else is an explicit
    owner/scope grant or refusal.
    """
    try:
        if db is None:
            from core.database import get_db_session

            with get_db_session() as read_db:
                decision = _resolve_chat_read_scope(
                    read_db, session_id, current_user)
                if decision.get("ok") and decision.get("needs_reclaim"):
                    _claim_legacy_read_session(
                        read_db, decision, current_user)
        else:
            decision = _resolve_chat_read_scope(db, session_id, current_user)
            if decision.get("ok") and decision.get("needs_reclaim"):
                _claim_legacy_read_session(db, decision, current_user)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — unreadable authority fails closed
        logger.warning(
            "Chat read authority unavailable for session %s (%s)",
            session_id, type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Chat history is temporarily unavailable; retry.",
        ) from exc

    if not decision.get("ok"):
        raise HTTPException(
            status_code=int(decision.get("http_status") or 403),
            detail=str(decision.get("message") or "Access denied"),
        )
    return decision


def _sync_session_owner_from_read(
    session: Optional[Dict[str, Any]],
    current_user: User,
    decision: Dict[str, Any],
) -> None:
    """Make the in-memory projection agree with the durable owner.

    Only called after the DB authorized the read. This is the deliberate
    direction of the cache rule: the DB owner wins, so a stale label cannot
    deny the real owner and cannot keep a session after the DB owner changed.
    """
    if session is None:
        return
    if decision.get("source") == "no_durable_session":
        return
    owner = str(current_user.id)
    if str(session.get("user_id")) != owner:
        logger.info(
            "Chat read cache owner corrected for session %s (was %r)",
            session.get("id") or session.get("session_id"),
            session.get("user_id"))
        session["user_id"] = owner


# Pydantic Models
class ChatMessageRequest(BaseModel):
    message: str = Field(..., description="Chat message from user")
    user_id: str = Field(..., description="User ID for context")
    session_id: Optional[str] = Field(None, description="Conversation session ID")
    images: Optional[List[str]] = Field(
        None,
        description="User-submitted images (data URLs, max 2 × 6MB) — routed to vision-capable models",
    )
    attachments: Optional[List[Any]] = Field(
        None, description="User-submitted attachments — routed to the model"
    )
    context: Optional[Dict[str, Any]] = Field(None, description="Additional context data")
    agent_id: Optional[str] = Field(None, description="Explicit agent selection — session-linked agent chats record graduation episodes")
    request_id: Optional[str] = Field(
        None,
        description="Client-allocated idempotency key for this turn (Stripe-style): "
        "the client mints one ID per submitted turn and reuses it ONLY for "
        "network retries of that same turn. Same ID + same payload replays "
        "the stored finalized response without re-execution; same ID + "
        "different payload is a 409 conflict. Requests without an ID keep "
        "the legacy no-dedup behavior.",
    )


class ChatMessageResponse(BaseModel):
    success: bool = Field(..., description="Whether the request was successful")
    message: str = Field(..., description="Response message")
    session_id: str = Field(..., description="Conversation session ID")
    intent: str = Field(..., description="Detected intent")
    confidence: float = Field(..., description="Confidence score (0.0-1.0)")
    suggested_actions: list = Field(..., description="Suggested next actions")
    requires_confirmation: bool = Field(..., description="Whether confirmation is needed")
    next_steps: list = Field(..., description="Suggested next steps")
    timestamp: str = Field(..., description="Response timestamp")
    metadata: Optional[Dict[str, Any]] = Field(None, description="Additional metadata and structured actions")
    memory_context: Optional[str] = Field(None, description="Auto-retrieved memory context injected before this answer (memory transparency)")
    model: Optional[str] = Field(None, description="Which model produced the response")
    provider: Optional[str] = Field(None, description="Which provider served the response")
    agent_id: Optional[str] = Field(
        None,
        description="Effective registered employee persona that authored a "
        "DIRECT reply — not the request's selected agent and not a fleet run",
    )
    agent_execution_id: Optional[str] = Field(
        None,
        description="Separate AgentExecution id when a fleet result supplied "
        "the delivered answer (distinct from the chat turn's execution_id)",
    )
    reasoning: Optional[str] = Field(None, description="The model's chain-of-thought for this reply — rendered by the Reasoning Process drawer and captured with feedback for training")
    execution_id: Optional[str] = Field(None, description="The chat-trace run id for this turn — lets the client finalize THIS turn's streamed bubble when turns overlap (e.g. two tabs on one session)")
    error_code: Optional[str] = Field(None, description="Structured error code (e.g. no_llm_provider, budget_exceeded)")
    failure_reason: Optional[str] = Field(None, description="Machine-readable cause for structured errors (e.g. provider_credits_exhausted). The orchestrator and the M1 finalizer both carry it — undeclared here it was silently DROPPED at route serialization (case-5 finding, 2026-10-06), so clients could never render the distinct retry/top-up UI the backend promised.")
    recovery_url: Optional[str] = Field(None, description="Recovery URL for structured errors")
    outcome: Optional[str] = Field(None, description="Record-resolved turn outcome: failed / partial / continuation_queued / completed / unconfirmed. Present when the fallback honesty gate aligned the envelope with the recorded state — the machine status agrees with the reply text.")


class ChatHistoryRequest(BaseModel):
    session_id: str = Field(..., description="Conversation session ID")
    user_id: str = Field(..., description="User ID")


class ChatHistoryResponse(BaseModel):
    session_id: str
    messages: list
    timestamp: str


class ChatMemoryRequest(BaseModel):
    session_id: str = Field(..., description="Conversation session ID")
    user_id: str = Field(..., description="User ID")


class ChatMemoryResponse(BaseModel):
    session_id: str
    memory_context: dict
    timestamp: str

class RenameSessionRequest(BaseModel):
    title: str = Field(..., description="New title for the session")
    user_id: str = Field(..., description="ID of the user performing the rename")


@router.get("/harness-evolution")
async def get_harness_evolution_status(
    current_user: User = Depends(get_current_user)
) -> Dict[str, Any]:
    """Retrieve weakness mining patterns and active harness patches for the agent registry."""
    from sqlalchemy.orm import Session
    from core.database import get_db
    from core.harness_evolution_service import HarnessEvolutionService
    from core.models import AgentRegistry

    db_gen = get_db()
    db: Session = next(db_gen)
    try:
        tenant_id = current_user.tenant_id or "default"
        service = HarnessEvolutionService(db)

        try:
            patterns = await service.mine_weaknesses(tenant_id=tenant_id, lookback_hours=48)
        except Exception as e:
            logger.warning(f"Failed to mine weaknesses in API: {e}")
            patterns = []

        active_patches = []
        try:
            agents = db.query(AgentRegistry).filter(AgentRegistry.tenant_id == tenant_id).all()
            for a in agents:
                if a.configuration and "harness_patches" in a.configuration:
                    for patch in a.configuration["harness_patches"]:
                        active_patches.append({
                            "agent_id": a.id,
                            "agent_name": a.name,
                            "patch_id": patch.get("patch_id"),
                            "target_component": patch.get("target_component"),
                            "mutation_payload": patch.get("mutation_payload"),
                            "model_scope": patch.get("model_scope"),
                        })
        except Exception as e:
            logger.warning(f"Failed to retrieve active patches in API: {e}")

        return {
            "success": True,
            "mined_weaknesses": patterns,
            "active_patches": active_patches,
        }
    finally:
        db.close()


@router.post("/harness-evolution/mine")
async def remine_harness_weaknesses(
    lookback_hours: int = 48,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Run a real weakness-mining pass over recent execution traces.

    Read-only analysis (mine → report counts); patch proposal, sandbox
    validation and deployment stay in their own governed flow. Mirrors the
    GET's graceful failure: a mining error returns success with an empty
    pattern list rather than a 500.
    """
    from core.harness_evolution_service import HarnessEvolutionService

    db_gen = get_db()
    db: _Session = next(db_gen)
    try:
        tenant_id = current_user.tenant_id or "default"
        lookback = min(max(int(lookback_hours), 1), 24 * 30)
        try:
            service = HarnessEvolutionService(db)
            patterns = await service.mine_weaknesses(
                tenant_id=tenant_id, lookback_hours=lookback
            )
        except Exception as e:
            logger.warning(f"Failed to re-mine weaknesses in API: {e}")
            patterns = []
        return {
            "success": True,
            "mined_weaknesses": patterns,
            "pattern_count": len(patterns),
            "total_failures": sum(
                int(p.get("failure_count") or 0) for p in patterns
            ),
            "lookback_hours": lookback,
        }
    finally:
        db.close()


@router.get("/memory/{session_id}")
async def get_chat_memory(
    session_id: str,
    user_id: Optional[str] = "demo-user",
    current_user: User = Depends(get_current_user),
) -> ChatMemoryResponse:
    """
    Get memory/context for a specific chat session (authenticated).

    **Security**: requires authentication and verifies the caller owns the
    session (or reclaims a legacy placeholder-owner session durably). The
    durable ChatSession owner is checked first; an in-memory label alone is
    never authority.
    """
    try:
        logger.info(f"Retrieving memory for session {session_id} and user {current_user.id}")

        read_decision = _authorize_chat_read(session_id, current_user)

        if session_id not in chat_orchestrator.conversation_sessions:
            raise HTTPException(status_code=404, detail=f"Session {session_id} not found")

        session = chat_orchestrator.conversation_sessions[session_id]
        if read_decision.get("source") == "no_durable_session":
            if not _ensure_session_access(session, current_user):
                logger.warning(
                    f"Chat memory access denied: session {session_id} user mismatch "
                    f"(expected: {current_user.id}, got: {session.get('user_id')})"
                )
                raise HTTPException(status_code=403, detail="Access denied")
        else:
            _sync_session_owner_from_read(session, current_user, read_decision)

        return ChatMemoryResponse(
            session_id=session_id,
            memory_context=session.get("context", {}),
            timestamp=session.get("last_updated", ""),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to retrieve chat memory: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve chat memory")


def _sql_history_timestamp(value: Any) -> Optional[str]:
    """Serialize a durable SQL timestamp with an explicit UTC offset.

    SQLite strips tzinfo even though ChatMessage.created_at is written with
    datetime.now(timezone.utc), so a naive readback is still UTC and must not
    be reinterpreted as browser-local time. Aware values keep their instant.
    """
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.isoformat()


@router.get("/history/{session_id}")
async def get_chat_history(
    session_id: str,
    user_id: Optional[str] = "demo-user",
    current_user: User = Depends(get_current_user),
) -> ChatHistoryResponse:
    """
    Get chat history for a specific session (authenticated).

    **Security**: requires authentication and verifies the caller owns the
    session; an ownerless legacy session is reclaimed durably for the caller.
    """
    try:
        logger.info(f"Retrieving history for session {session_id} and user {current_user.id}")

        # The durable ChatSession owner is authority. Resolve it BEFORE any
        # lazy-init so an unknown id cannot be claimed into existence, and so
        # a warm in-memory label can neither grant nor deny a foreign session.
        read_decision = _authorize_chat_read(session_id, current_user)

        if session_id not in chat_orchestrator.conversation_sessions:
            logger.info(
                f"Session {session_id} not found, lazy-initializing for user {current_user.id}"
            )
            session = chat_orchestrator._get_or_create_session(str(current_user.id), session_id)
        else:
            session = chat_orchestrator.conversation_sessions[session_id]

        if read_decision.get("source") == "no_durable_session":
            if not _ensure_session_access(session, current_user):
                logger.warning(
                    f"Chat history access denied: session {session_id} user mismatch "
                    f"(expected: {current_user.id}, got: {session.get('user_id')})"
                )
                raise HTTPException(status_code=403, detail="Access denied")
        else:
            # DB owner/scope already authorized above; reconcile the cache.
            _sync_session_owner_from_read(session, current_user, read_decision)

        # The durable store is authoritative: read SQL rows first (they carry
        # real message ids the fork-from-here journey needs), in the same
        # order hydration uses. In-memory history is a legacy fallback.
        history: list = []
        try:
            from core.database import get_db_session
            from core.models import ChatMessage as ChatMessageModel
            with get_db_session() as db:
                rows = (
                    db.query(ChatMessageModel)
                    .filter(ChatMessageModel.conversation_id == session_id)
                    .order_by(
                        ChatMessageModel.created_at.asc(),
                        ChatMessageModel.role.desc(),
                    )
                    .all()
                )
                history = []
                for row in rows:
                    _meta: Dict[str, Any] = {}
                    if row.metadata_json:
                        try:
                            _meta = json.loads(row.metadata_json)
                        except Exception:
                            _meta = {}
                    _entry: Dict[str, Any] = {
                        "id": row.id,
                        "role": row.role,
                        "message": row.content if row.role == "user" else None,
                        "response": {"message": row.content} if row.role == "assistant" else None,
                        "timestamp": _sql_history_timestamp(row.created_at),
                    }
                    # MACHINE STATUS ON HISTORY RELOAD: the persisted
                    # success/error_code/outcome ride the history entry,
                    # so a reload shows the same turn state the API
                    # returned for it (2026-10-09 agreement check: the
                    # API and the row agreed while history served only
                    # the text).
                    if row.role == "assistant":
                        for _k in ("success", "error_code", "outcome",
                                   "failure_reason"):
                            if _meta.get(_k) is not None:
                                _entry["response"][_k] = _meta[_k]
                        # ANSWER PROVENANCE ON RELOAD: the exact authored
                        # persona, model/provider and any separate fleet
                        # execution that produced the delivered answer ride
                        # the response projection. Absent legacy metadata
                        # adds nothing, preserving the ordinary shape.
                        for _k in ("agent_id", "agent_execution_id",
                                   "model", "provider"):
                            if _meta.get(_k) is not None:
                                _entry["response"][_k] = _meta[_k]
                        for _k in ("agent_id", "agent_execution_id",
                                   "model", "provider"):
                            if _meta.get(_k) is not None:
                                _entry[_k] = _meta[_k]
                    _assistant_response_meta: Dict[str, Any] = {}
                    if row.role == "assistant" and _meta.get("document_sources"):
                        _assistant_response_meta["document_sources"] = (
                            _meta["document_sources"]
                        )
                    if (row.role == "assistant"
                            and isinstance(
                                _meta.get("schedule_review_request"), str)):
                        _assistant_response_meta["schedule_review_request"] = (
                            _meta["schedule_review_request"]
                        )
                        if row.id:
                            _assistant_response_meta[
                                "schedule_review_message_id"
                            ] = str(row.id)
                    if _assistant_response_meta:
                        _entry["response"]["metadata"] = _assistant_response_meta
                    # Surface the persisted chain-of-thought so reloading a
                    # session re-renders the "Reasoning Process" drawer (the
                    # trace route only covers agent-tool steps, not CoT).
                    if row.role == "assistant" and _meta.get("reasoning"):
                        _entry["reasoning"] = _meta["reasoning"]
                    # WORKBOOK RESULT CARD: the compact UI payload persisted
                    # beside the structured result rides history reloads so
                    # the card renders identically after refresh/restart.
                    if row.role == "assistant" and _meta.get("workbook_result"):
                        _entry["workbook_result"] = _meta["workbook_result"]
                    elif (row.role == "assistant"
                          and isinstance(
                              (_meta.get("pending_file_result") or {})
                              .get("structured_result"), dict)):
                        # CARD SURVIVES RELOAD (2026-09-30): older rows
                        # persisted the structured record without the
                        # derived card payload — rebuild it from the
                        # record so a refresh renders the card instead of
                        # dumping the raw markdown. The builder returns
                        # None for anything without a file identity, so
                        # non-workbook rows stay untouched.
                        try:
                            from core.answer_presentation import (
                                workbook_result_card,
                            )

                            _card = workbook_result_card(
                                (_meta.get("pending_file_result") or {})
                                .get("structured_result"))
                            if _card:
                                _entry["workbook_result"] = _card
                        except Exception:  # noqa: BLE001 — display-only
                            pass
                    if _meta.get("execution_id"):
                        _entry["execution_id"] = _meta["execution_id"]
                    history.append(_entry)
                if history:
                    logger.info(
                        f"Loaded {len(history)} messages from DB for session {session_id}"
                    )
        except Exception as db_err:
            if read_decision.get("durable_session"):
                # The durable rows are authoritative for a known session; an
                # empty in-memory fallback would falsely report "no history"
                # during an outage.
                logger.error(
                    "Durable chat history unavailable for session %s (%s)",
                    session_id, type(db_err).__name__)
                raise HTTPException(
                    status_code=503,
                    detail="Chat history is temporarily unavailable; retry.",
                ) from db_err
            logger.warning(f"Could not load history from DB: {db_err}")
        if not history:
            history = session.get("history", [])

        return ChatHistoryResponse(
            session_id=session_id,
            messages=history,
            timestamp=session.get("last_updated", ""),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to retrieve chat history: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve chat history")


@router.get("/trace/{session_id}")
async def get_session_agent_trace(
    session_id: str,
    limit: int = 10,
    db: _Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Get the agent execution trace (runs + reasoning steps) for a chat session.

    Powers the Agent Workspace panel's history restore: chat-triggered
    meta-agent runs persist AgentReasoningStep rows and are joined back to
    the session via AgentExecution.metadata_json["session_id"]. Ownership is
    enforced the same way as /history/{session_id}; unknown sessions simply
    have no runs and return an empty list.
    """
    from core.models import AgentExecution, AgentReasoningStep
    from core.sql_json import json_field_equals

    try:
        read_decision = _authorize_chat_read(session_id, current_user, db=db)
        known = chat_orchestrator.conversation_sessions.get(session_id)
        if read_decision.get("source") == "no_durable_session":
            if known is not None:
                if not _ensure_session_access(known, current_user):
                    raise HTTPException(status_code=403, detail="Access denied")
            else:
                # No durable session owner and no caller-owned in-memory
                # projection: this is an unknown id, not a grant to query
                # arbitrary executions that happen to name it.
                return {"runs": [], "session_id": session_id}
        else:
            _sync_session_owner_from_read(known, current_user, read_decision)

        limit = max(1, min(limit, 50))
        executions = (
            db.query(AgentExecution)
            .filter(
                # Corruption-tolerant: one malformed metadata_json row (SQLite
                # does not validate the column) used to make json_extract raise
                # `malformed JSON` for this WHOLE statement — 500ing the
                # endpoint for EVERY session and killing the canvas Agent
                # Workspace history restore. See core/sql_json.
                json_field_equals(
                    db, AgentExecution.metadata_json, '$.session_id', session_id
                )
            )
            .order_by(AgentExecution.started_at.desc())
            .limit(limit)
            .all()
        )
        if not executions:
            return {"runs": [], "session_id": session_id}

        execution_ids = [e.id for e in executions]
        steps = (
            db.query(AgentReasoningStep)
            .filter(AgentReasoningStep.execution_id.in_(execution_ids))
            .order_by(AgentReasoningStep.step_number.asc())
            .all()
        )
        steps_by_execution: Dict[str, list] = {}
        for s in steps:
            action_value = s.action
            action_input = ""
            if isinstance(action_value, dict):
                action_input = str(action_value.get("params") or "")
                action_value = str(action_value.get("tool") or action_value)
            steps_by_execution.setdefault(s.execution_id, []).append({
                "step_number": s.step_number,
                "step_type": s.step_type,
                "thought": s.thought,
                "action": action_value if isinstance(action_value, str) else (str(action_value) if action_value else ""),
                "action_input": action_input,
                "observation": s.observation,
                "confidence": s.confidence,
                "verified": s.verified,
                "verification_evidence": s.verification_evidence,
                "duration_ms": s.duration_ms,
                "resolved_model": s.resolved_model,
                "feedback_score": s.feedback_score,
                "feedback_text": s.feedback_text,
                "timestamp": s.timestamp.isoformat() if s.timestamp else None,
            })

        runs = [
            {
                "execution_id": e.id,
                "agent_id": e.agent_id,
                "status": e.status,
                "triggered_by": e.triggered_by,
                "input_summary": e.input_summary,
                "started_at": e.started_at.isoformat() if e.started_at else None,
                "completed_at": e.completed_at.isoformat() if e.completed_at else None,
                "duration_seconds": e.duration_seconds,
                "steps": steps_by_execution.get(e.id, []),
            }
            for e in executions
        ]
        return {"runs": runs, "session_id": session_id}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to retrieve agent trace for session {session_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve agent trace")


@router.get("/task/{session_id}")
async def get_session_task_record(
    session_id: str,
    canvas_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """The durable job-work record for a chat session (2026-10-04
    coordination-audit request — the Milestone-A gate reads "the task
    ledger never engages", and until now no supported surface exposed
    task records: the history API drops response data blocks and the
    settle arms log failures only).

    Read-only. Resolves the conversation's ACTIVE task; when the
    conversation has none, an explicit ``?canvas_id=`` resolves the
    canvas-bound task (the same scoping continuation uses — never 'the
    user's latest conversation'). Returns the ``task_snapshot``
    projection: open questions, next work, operations with execution
    facts, authorization scope. Unknown sessions and task-less
    conversations return ``{"task": None}`` — absence of a record is
    itself the observable fact an acceptance gate needs.
    """
    try:
        read_decision = _authorize_chat_read(session_id, current_user)
        known = chat_orchestrator.conversation_sessions.get(session_id)
        if read_decision.get("source") == "no_durable_session":
            if known is not None:
                if not _ensure_session_access(known, current_user):
                    raise HTTPException(status_code=403, detail="Access denied")
            else:
                # Unknown id: absence of a record is the observable fact, and
                # an arbitrary task keyed by this string is not a grant.
                return {"success": True, "session_id": session_id,
                        "task": None}
        else:
            _sync_session_owner_from_read(known, current_user, read_decision)

        from integrations.chat_orchestrator import _task_lifecycle_for
        from core.task_lifecycle import task_snapshot

        lifecycle = _task_lifecycle_for(
            getattr(current_user, "tenant_id", None),
            workspace_id or getattr(current_user, "workspace_id", None),
        )
        if lifecycle is None:
            return {"success": True, "task": None,
                    "note": "task lifecycle disabled "
                            "(ATOM_TASK_LIFECYCLE_ENABLED)"}
        record = None
        try:
            record = lifecycle.find_active_task(session_id)
        except Exception:
            record = None
        if record is None and canvas_id:
            try:
                record = lifecycle.find_active_task_for_canvas(canvas_id)
            except Exception:
                record = None
        return {"success": True, "session_id": session_id,
                "task": task_snapshot(record) if record else None}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to retrieve task record for {session_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve task record")


_SESSION_DISPLAY_TITLE_MAX_CHARS = 60
_SESSION_TITLE_WHITESPACE = (
    " \t\n\r\f\v\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005"
    "\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)


def _nonblank_session_title(value: Any) -> Optional[str]:
    """Return an existing title unchanged when it carries visible text."""
    if value is None:
        return None
    text = value if isinstance(value, str) else str(value)
    if not text.strip():
        return None
    return text


def _session_display_title_from_question(content: Any) -> Optional[str]:
    """Derive a compact display title from a user question only."""
    if content is None:
        return None
    normalized = " ".join(str(content).split())
    if not normalized:
        return None
    return normalized[:_SESSION_DISPLAY_TITLE_MAX_CHARS].rstrip()


def _enrich_session_list_for_read(
    sessions: Dict[str, Any], current_user: User
) -> Dict[str, Any]:
    """Enrich copies of returned durable sessions from scoped SQL aggregates.

    Only sessions already present in the authorized list are considered. The
    owner is matched exactly against ``ChatSession.user_id``; the tenant scope
    is ``ChatMessage.tenant_id`` (``ChatSession`` has no tenant column). Session
    cache entries are never mutated; the returned mapping contains shallow
    copies for enriched durable sessions with their actual scoped message count
    and a separate display title (durable custom title first, otherwise the
    first nonblank user question). A null/blank durable title is reported as
    null and never falls back to a stale cached title. Non-durable legacy
    records are returned unchanged, preserving their legacy title. No
    transcript is read back into the list.
    """
    if not sessions or current_user is None:
        return sessions
    from sqlalchemy import func
    from core.database import get_db_session
    from core.models import ChatMessage, ChatSession

    key_by_session_id = {
        str(session_id): session_id for session_id in sessions
    }
    session_ids = list(key_by_session_id)
    if not session_ids:
        return sessions
    owner_id = str(current_user.id)
    tenant_id = getattr(current_user, "tenant_id", None) or "default"

    with get_db_session() as read_db:
        stats = (
            read_db.query(
                ChatSession.id.label("session_id"),
                ChatSession.title.label("stored_title"),
                func.count(ChatMessage.id).label("actual_message_count"),
            )
            .outerjoin(
                ChatMessage,
                (ChatMessage.conversation_id == ChatSession.id)
                & (ChatMessage.tenant_id == tenant_id),
            )
            .filter(
                ChatSession.id.in_(session_ids),
                ChatSession.user_id == owner_id,
            )
            .group_by(ChatSession.id, ChatSession.title)
            .all()
        )

        copies: Dict[str, Dict[str, Any]] = {}
        missing_title_ids: list = []
        for row in stats:
            session_id = str(row.session_id)
            key = key_by_session_id.get(session_id)
            if key is None:
                continue
            original = sessions.get(key)
            if not isinstance(original, dict):
                continue
            copy = dict(original)
            copy["message_count"] = int(row.actual_message_count or 0)
            durable_title = _nonblank_session_title(row.stored_title)
            # The durable row is authoritative for a durable session: a stale
            # cached title must never replace a null/blank SQL title, and the
            # cache entry itself is never mutated.
            copy["title"] = durable_title
            if durable_title is not None:
                copy["display_title"] = durable_title
            else:
                copy["display_title"] = None
                missing_title_ids.append(session_id)
            copies[key] = copy

        if missing_title_ids:
            ranked_questions = (
                read_db.query(
                    ChatMessage.conversation_id.label("conversation_id"),
                    ChatMessage.content.label("content"),
                    func.row_number()
                    .over(
                        partition_by=ChatMessage.conversation_id,
                        order_by=(
                            ChatMessage.created_at.asc(),
                            ChatMessage.id.asc(),
                        ),
                    )
                    .label("row_num"),
                )
                .select_from(ChatMessage)
                .join(
                    ChatSession,
                    ChatMessage.conversation_id == ChatSession.id,
                )
                .filter(
                    ChatSession.id.in_(missing_title_ids),
                    ChatSession.user_id == owner_id,
                    ChatMessage.tenant_id == tenant_id,
                    ChatMessage.role == "user",
                    ChatMessage.content.isnot(None),
                    func.trim(
                        ChatMessage.content, _SESSION_TITLE_WHITESPACE
                    ) != "",
                )
                .subquery()
            )
            question_rows = (
                read_db.query(
                    ranked_questions.c.conversation_id,
                    ranked_questions.c.content,
                )
                .filter(ranked_questions.c.row_num == 1)
                .all()
            )
            derived_titles: Dict[str, str] = {}
            for row in question_rows:
                session_id = str(row.conversation_id)
                title = _session_display_title_from_question(row.content)
                if title:
                    derived_titles[session_id] = title
            for key, copy in copies.items():
                session_id = str(key)
                if session_id in derived_titles:
                    copy["display_title"] = derived_titles[session_id]

    if not copies:
        return sessions
    enriched = dict(sessions)
    enriched.update(copies)
    return enriched


def _filter_session_list_for_read(
    sessions: Dict[str, Any], current_user: User
) -> Dict[str, Any]:
    """Drop list entries whose DURABLE owner/scope refuses this reader.

    The sidebar is a public read surface too. Its hybrid manager merges a
    legacy JSON-file session when that id is absent from the caller's DB rows
    — including an id whose DB row belongs to someone else. A file label must
    not override that durable owner. Sessions that need a scope-matched
    legacy reclaim are kept without claiming (the list is metadata only); a
    hard refusal or an unreadable authority drops/denies instead.
    """
    if not sessions:
        return sessions
    from core.database import get_db_session

    with get_db_session() as read_db:
        for session_id in list(sessions):
            decision = _resolve_chat_read_scope(
                read_db, session_id, current_user)
            if decision.get("ok"):
                continue
            if str(decision.get("error_code") or "").endswith(
                    "AUTHORITY_UNAVAILABLE"):
                raise HTTPException(
                    status_code=503,
                    detail="Chat sessions are temporarily unavailable; retry.",
                )
            sessions.pop(session_id, None)
    return sessions


@router.get("/sessions")
async def get_user_sessions(
    user_id: Optional[str] = "demo-user",
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Get all chat sessions for the authenticated user.
    """
    try:
        logger.info(f"Retrieving sessions for user {user_id}")

        user_sessions = chat_orchestrator.get_user_sessions(str(current_user.id))
        user_sessions = _filter_session_list_for_read(
            user_sessions or {}, current_user)
        user_sessions = _enrich_session_list_for_read(
            user_sessions or {}, current_user)
        return {
            "user_id": str(current_user.id),
            "sessions": user_sessions or {},
            "total_sessions": len(user_sessions) if user_sessions else 0,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to retrieve user sessions: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve user sessions")


class ForkSessionRequest(BaseModel):
    """Fork a chat session ("fork from here" when up_to_message_id is set)."""
    up_to_message_id: Optional[str] = Field(
        None,
        description="Copy the conversation up to and including this message id",
    )


def _raise_chat_fork_decision(result: Dict[str, Any]) -> None:
    """Map the verified fork envelope to a safe HTTP error."""
    status_value = str(result.get("status") or "")
    if status_value in ("refused", "conflict", "not_applied"):
        status_code = int(
            result.get("http_status")
            or (409 if status_value != "refused" else 403))
        raise HTTPException(
            status_code=status_code,
            detail={
                "error": {
                    "code": result.get("error_code") or "CONFLICT",
                    "message": result.get("error") or "Request refused",
                },
                "verification": result.get("verification"),
                "operation_id": result.get("operation_id"),
                "audit_id": result.get("audit_id"),
            },
        )
    if status_value in ("committed_unverified", "effect_unknown"):
        code = (
            "CHAT_FORK_EFFECT_UNKNOWN"
            if status_value == "effect_unknown"
            else "CHAT_FORK_COMMITTED_UNVERIFIED")
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "code": code,
                    "message": result.get("message")
                    or "The chat fork outcome is uncertain.",
                },
                "verification": result.get("verification"),
                "operation_id": result.get("operation_id"),
                "audit_id": result.get("audit_id"),
                "target_id": result.get("target_id"),
            },
        )


@router.post("/sessions/{session_id}/fork")
async def fork_chat_session(
    session_id: str,
    payload: Optional[ForkSessionRequest] = None,
    operation_id: Optional[str] = None,
    db: _Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Fork a chat session: create a new session owned by the same user and copy
    the SQL-persisted conversation into it, so the user can branch without
    polluting the original. Optionally pass up_to_message_id to fork from a
    specific point in the conversation ("fork from here"). External
    channel/thread bindings are NOT inherited — a fork is a fresh local
    conversation.
    """
    up_to_message_id = payload.up_to_message_id if payload else None

    # The durable session owner is authority; the in-memory/lazy-init gate is
    # only for a genuinely empty (no durable row/messages) session id.
    read_decision = _authorize_chat_read(session_id, current_user, db=db)
    if session_id not in chat_orchestrator.conversation_sessions:
        session = chat_orchestrator._get_or_create_session(str(current_user.id), session_id)
    else:
        session = chat_orchestrator.conversation_sessions[session_id]
    if read_decision.get("source") == "no_durable_session":
        if not _ensure_session_access(session, current_user):
            raise HTTPException(status_code=403, detail="Access denied")
    else:
        _sync_session_owner_from_read(session, current_user, read_decision)

    try:
        result = _fork_chat_session_decision(
            db,
            actor=current_user,
            session_id=session_id,
            up_to_message_id=up_to_message_id,
            source_title_hint=session.get("title"),
            operation_id=operation_id,
        )
        if result.get("status") == "no_effect":
            return result.get("data") or {
                "success": False, "error": "Session not found"}
        _raise_chat_fork_decision(result)
        data = result.get("data") or {}
        fork_id = data.get("session_id")

        # Register the fork in the in-memory store so the sidebar lists it
        # immediately and history loads without a lazy-init round trip.
        if fork_id:
            chat_orchestrator._get_or_create_session(
                str(current_user.id), fork_id)
        return data

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to fork chat session {session_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to fork chat session")


@router.get("/health")
async def chat_health_check():
    """
    Health check for the chat system
    """
    try:
        is_initialized = chat_orchestrator is not None
        has_feature_handlers = len(chat_orchestrator.feature_handlers) > 0

        status = "healthy" if is_initialized and has_feature_handlers else "degraded"

        return {
            "status": status,
            "service": "atom_chat_system",
            "version": "1.0.0",
            "components": {
                "orchestrator": "initialized" if is_initialized else "not_initialized",
                "feature_handlers": "available" if has_feature_handlers else "unavailable",
                "platform_connectors": f"available ({len(chat_orchestrator.platform_connectors)})",
                "ai_engines": f"available ({len(chat_orchestrator.ai_engines)})",
            },
            "metrics": {
                "total_sessions": len(chat_orchestrator.conversation_sessions),
                "active_features": len(chat_orchestrator.feature_handlers),
                "connected_platforms": len(chat_orchestrator.platform_connectors),
            },
        }

    except Exception as e:
        logger.error(f"Chat health check failed: {e}")
        return {
            "status": "unhealthy",
            "service": "atom_chat_system",
            "error": str(e),
        }


@router.get("/")
async def chat_root():
    """
    Chat integration root endpoint
    """
    return {
        "service": "chat_integration",
        "status": "active",
        "version": "1.0.0",
        "description": "ATOM Chat Interface - Conversational Automation System",
        "endpoints": {
            "chat": {
                "/chat/message": "Send a chat message",
                "/chat/memory/{session_id}": "Get chat memory/context",
                "/chat/history/{session_id}": "Get chat history",
                "/chat/sessions": "Get user sessions",
            },
            "system": {
                "/chat/health": "Health check",
                "/chat/": "This endpoint",
            },
        },
    }


def _feedback_server_attribution(
    db: _Session, message_id: Optional[str], session_id: Optional[str]
) -> Dict[str, Any]:
    """Recover response attribution from the durable chat message."""
    try:
        from core.models import ChatMessage

        row = None
        if message_id:
            row = db.query(ChatMessage).filter(ChatMessage.id == message_id).first()
        if row is None and session_id:
            row = (
                db.query(ChatMessage)
                .filter(
                    ChatMessage.conversation_id == session_id,
                    ChatMessage.role == "assistant",
                )
                .order_by(ChatMessage.created_at.desc())
                .first()
            )
        if row is None or getattr(row, "role", None) != "assistant":
            return {}
        try:
            metadata = json.loads(getattr(row, "metadata_json", None) or "{}")
        except Exception:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        return {
            "model": metadata.get("model") or metadata.get("model_id"),
            "provider": metadata.get("provider"),
            "execution_id": metadata.get("execution_id"),
            "reasoning": metadata.get("reasoning"),
        }
    except Exception as error:
        logger.debug(f"feedback attribution lookup skipped: {error}")
        return {}


def _assert_feedback_scope(
    db: _Session,
    request: "ChatFeedbackRequest",
    current_user: User,
) -> None:
    """Reject feedback for a conversation the caller cannot read.

    Feedback capture reads the rated assistant row's content (ExchangeExample
    training data), so it rides the SAME durable read-envelope authority as
    /history, /trace and /sessions — never an in-memory label alone.
    """
    if current_user is None:
        raise HTTPException(status_code=403, detail="Access denied")
    try:
        from core.models import ChatMessage

        session_ids = set()
        if request.session_id:
            session_ids.add(str(request.session_id))
        if request.message_id:
            message = db.query(ChatMessage).filter(
                ChatMessage.id == request.message_id
            ).first()
            if getattr(message, "role", None) == "assistant":
                if request.session_id and str(
                    message.conversation_id
                ) != str(request.session_id):
                    raise HTTPException(status_code=403, detail="Access denied")
                session_ids.add(str(message.conversation_id))
        for session_id in session_ids:
            decision = _authorize_chat_read(
                session_id, current_user, db=db)
            if decision.get("source") == "no_durable_session":
                session = chat_orchestrator.conversation_sessions.get(session_id)
                if session is not None and not _ensure_session_access(
                    session, current_user
                ):
                    raise HTTPException(status_code=403, detail="Access denied")
    except HTTPException:
        raise
    except Exception as error:
        # A feedback target we cannot verify must not be captured into the
        # learning corpus. Unavailable is honest; silently skipping the scope
        # check would read another owner's exchange.
        logger.warning(
            "feedback scope lookup unavailable (%s)",
            type(error).__name__)
        raise HTTPException(
            status_code=503,
            detail="Feedback is temporarily unavailable; retry.",
        ) from error


class ChatFeedbackRequest(BaseModel):
    """User feedback on a chat response (the previously-dead feedback loop)."""
    message_id: str = Field(..., description="The message the feedback is about")
    feedback: str = Field(..., description='"thumbs_up" or "thumbs_down"')
    comment: Optional[str] = Field(None, description="Optional free-text feedback")
    memory_context: Optional[str] = Field(None, description="Auto-retrieved memory context injected before this answer (memory transparency)")
    model: Optional[str] = Field(None, description="Which model produced the response")
    provider: Optional[str] = Field(None, description="Which provider served the response")
    session_id: Optional[str] = Field(None, description="Conversation session ID")
    reasoning: Optional[str] = Field(None, description="The agent's chain-of-thought for the rated reply, when the client has it — captured on the ExchangeExample for feedback training (falls back to the persisted message metadata)")


@router.patch("/sessions/{session_id}")
async def rename_session(
    session_id: str,
    request: RenameSessionRequest,
    current_user: User = Depends(get_current_user),
    db: _Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Rename a chat session (authenticated with dev fallback)
    """
    try:
        active_user_id = str(current_user.id) if current_user else (request.user_id or "demo-user")
        request.user_id = active_user_id

        read_decision = _authorize_chat_read(session_id, current_user, db=db)

        # Check permissions first
        session = chat_orchestrator.conversation_sessions.get(session_id)
        if not session:
            managed_session = chat_orchestrator.session_manager.get_session(session_id)
            if managed_session:
                session = managed_session

        if not session:
            if not read_decision.get("durable_session"):
                raise HTTPException(status_code=404, detail="Session not found")
            session = {"id": session_id, "user_id": active_user_id}

        if read_decision.get("source") == "no_durable_session":
            if current_user and not _ensure_session_access(session, current_user):
                 logger.warning(f"Rename denied: Owner {session.get('user_id')} != Requestor {current_user.id}")
                 raise HTTPException(status_code=403, detail="Access denied")
        else:
            _sync_session_owner_from_read(session, current_user, read_decision)

        # The rename logic lives on the session manager (DB + file sync) — the
        # orchestrator has no rename_session method. Update the in-memory
        # session cache AND the durable store.
        session["title"] = request.title
        success = True
        if chat_orchestrator.session_manager is not None:
            success = bool(
                chat_orchestrator.session_manager.rename_session(session_id, request.title)
            )

        if not success:
             raise HTTPException(status_code=404, detail="Session not found or upgrade failed")
             
        return {
            "success": True, 
            "message": "Session renamed successfully",
            "session_id": session_id,
            "title": request.title
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to rename session: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to rename session")

@router.get("/sessions/{session_id}")
async def get_session_details(
    session_id: str,
    user_id: Optional[str] = "demo-user",
    current_user: User = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get details for a specific session (authenticated).
    """
    try:
        read_decision = _authorize_chat_read(session_id, current_user)

        session = chat_orchestrator.conversation_sessions.get(session_id)

        if not session:
             managed_session = chat_orchestrator.session_manager.get_session(session_id)
             if managed_session:
                 session = managed_session

        if not session and read_decision.get("durable_session"):
             # The durable row authorized above is enough to describe the
             # session even if the manager projection is unavailable.
             session = {
                 "id": session_id,
                 "title": read_decision.get("durable_title"),
                 "created_at": read_decision.get("durable_created_at"),
                 "user_id": str(current_user.id),
             }

        if not session:
             raise HTTPException(status_code=404, detail="Session not found")

        if read_decision.get("source") == "no_durable_session":
            if not _ensure_session_access(session, current_user):
                 logger.warning(
                     f"Session details denied: Owner {session.get('user_id')} != Requestor {current_user.id}"
                 )
                 raise HTTPException(status_code=403, detail="Access denied")
        else:
            _sync_session_owner_from_read(session, current_user, read_decision)

        # The durable title is authoritative for a durable session, even when
        # null/blank; a cached title is only the real title of a legacy
        # session that has no durable row.
        if read_decision.get("durable_session"):
            raw_title = read_decision.get("durable_title")
        else:
            raw_title = session.get("title")
        actual_title = _nonblank_session_title(raw_title)

        return {
            "success": True,
            "session_id": session.get("id") or session.get("session_id") or session_id,
            "title": actual_title or "New Chat",
            "title_is_default": actual_title is None,
            "created_at": session.get("created_at") or datetime.now().isoformat(),
            "user_id": session.get("user_id") or str(current_user.id)
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get session details: {e}")
        raise HTTPException(status_code=500, detail="Failed to get session details")


@router.delete("/sessions/{session_id}")
async def delete_chat_session(
    session_id: str,
    db: _Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Delete a chat session and its persisted messages (authenticated).

    The sidebar lists sessions from /api/chat/sessions and has no way to
    remove one today; this is the durable counterpart of that UI. It deletes
    the ChatMessage rows (they are NOT FK-cascaded from chat_sessions) and the
    ChatSession row, then drops the in-memory copy so the next list call
    cannot resurrect the session, and finally cleans the legacy JSON file
    fallback via the session manager.
    """
    from core.models import ChatMessage as ChatMessageModel
    from core.models import ChatSession as ChatSessionModel

    try:
        read_decision = _authorize_chat_read(session_id, current_user, db=db)
    except HTTPException:
        raise

    session = chat_orchestrator.conversation_sessions.get(session_id)
    if not session and chat_orchestrator.session_manager is not None:
        session = chat_orchestrator.session_manager.get_session(session_id)

    if not session:
        if not read_decision.get("durable_session"):
            raise HTTPException(status_code=404, detail="Session not found")
        # The durable row authorized above is the session even when the
        # in-memory/manager projection is missing.
        session = {"id": session_id, "user_id": str(current_user.id)}

    if read_decision.get("source") == "no_durable_session":
        if not _ensure_session_access(session, current_user):
            logger.warning(
                f"Delete denied: Owner {session.get('user_id')} != Requestor {current_user.id}"
            )
            raise HTTPException(status_code=403, detail="Access denied")
    else:
        _sync_session_owner_from_read(session, current_user, read_decision)

    try:
        deleted_messages = (
            db.query(ChatMessageModel)
            .filter(ChatMessageModel.conversation_id == session_id)
            .delete(synchronize_session=False)
        )
        row = (
            db.query(ChatSessionModel)
            .filter(ChatSessionModel.id == session_id)
            .first()
        )
        if row is not None:
            db.delete(row)
        db.commit()

        # Drop the in-memory copy so the next list can't resurrect it.
        chat_orchestrator.conversation_sessions.pop(session_id, None)

        # Clean the legacy JSON file fallback too (idempotent on the row,
        # which is already gone).
        if chat_orchestrator.session_manager is not None:
            chat_orchestrator.session_manager.delete_session(session_id)

        return {
            "success": True,
            "message": "Session deleted",
            "session_id": session_id,
            "messages_deleted": deleted_messages,
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to delete session {session_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to delete session")


def _chat_operation_succeeded(response: Dict[str, Any]) -> bool:
    data = response.get("data")
    if isinstance(data, dict):
        canvas_edit = data.get("canvas_edit")
        if isinstance(canvas_edit, dict) and "updated" in canvas_edit:
            return bool(canvas_edit.get("updated"))
    return bool(response.get("success", True))


def _m1_finalization_enabled() -> bool:
    return os.getenv("CHAT_FINALIZATION_M1") == "1"


def _m2_persistence_enabled() -> bool:
    return os.getenv("CHAT_FINALIZATION_M2") == "1"


def _persist_finalized_outcome(
    db: _Session,
    response: Dict[str, Any],
    session_id: Optional[str],
) -> Dict[str, Any]:
    """Write the delivered outcome back onto this execution's durable row.

    The orchestrator persists the pre-finalization reply; without this step
    history reloads, hydration, and recovery polling would keep serving the
    concealed text after HTTP delivered the finalized outcome. The row is
    matched by exact execution id within this session — never another
    turn's row, never a new row.

    The outcome is explicit on the response's ``data.persistence`` record:
    ``persisted`` only after commit, ``failed`` with a reason otherwise —
    a persistence failure is never silently treated as a persisted
    delivery. When the finalized text differs, the overwritten
    pre-finalization content is captured (hash + head) so the
    transformation is provable.
    """
    if not isinstance(response, dict) or not _m2_persistence_enabled():
        return response
    execution_id = response.get("execution_id")
    if not execution_id or not session_id:
        return response
    data = response.get("data")
    if not isinstance(data, dict):
        data = {}
        response["data"] = data

    def _outcome(status: str, **extra) -> Dict[str, Any]:
        outcome = {"status": status, **extra}
        data["persistence"] = outcome
        return response

    try:
        from core.models import ChatMessage as ChatMessageModel

        rows = (
            db.query(ChatMessageModel)
            .filter(
                ChatMessageModel.conversation_id == session_id,
                ChatMessageModel.role == "assistant",
            )
            .order_by(ChatMessageModel.created_at.desc(), ChatMessageModel.id.desc())
            .limit(50)
            .all()
        )
        target = None
        for row in rows:
            try:
                meta = json.loads(row.metadata_json or "{}")
            except Exception:
                continue
            if isinstance(meta, dict) and str(meta.get("execution_id") or "") == str(execution_id):
                target = row
                break
        if target is None:
            logger.warning(
                "M2 outcome persistence skipped: no assistant row for "
                "execution %s in session %s", execution_id, session_id)
            return _outcome("failed", reason="no matching assistant row")
        try:
            meta = json.loads(target.metadata_json or "{}")
        except Exception:
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        meta["execution_id"] = str(execution_id)
        if "success" in response:
            meta["success"] = bool(response.get("success"))
            if response.get("success") is False:
                meta["quality"] = "error"
        if response.get("error_code") is not None:
            meta["error_code"] = str(response.get("error_code"))
        # The record-resolved outcome rides the persisted metadata too
        # (owner work order 2026-10-09): without this the row keeps the
        # PRE-finalization value (None) while the delivered envelope
        # carries the outcome — the live defect where a truthful failure
        # persisted success/outcome disagreement.
        if response.get("outcome") is not None:
            meta["outcome"] = str(response.get("outcome"))
        # The DELIVERED identity is the one the envelope reports: preserve the
        # direct persona, actual model/provider, and any separate fleet
        # execution on the same assistant row history reads.
        for _identity_key, _limit in (
                ("agent_id", 120),
                ("agent_execution_id", 120),
                ("model", 120),
                ("provider", 120)):
            if response.get(_identity_key) is not None:
                meta[_identity_key] = str(
                    response.get(_identity_key))[:_limit]
        _record_lifecycle_delivery(
            response, str(target.id), str(execution_id), target)
        final_text = str(response.get("message") or "")
        if final_text and final_text != (target.content or ""):
            # Pre-finalization capture: the overwritten text's hash proves
            # whether finalization changed the answer (acceptance compares
            # captured pre vs delivered post; absence of change is explicit).
            try:
                import hashlib as _hashlib

                meta["pre_finalization"] = {
                    "sha256": _hashlib.sha256(
                        (target.content or "").encode()).hexdigest(),
                    "head": (target.content or "")[:160],
                }
            except Exception:
                pass
            target.content = final_text
        target.metadata_json = json.dumps(meta)
        db.commit()
        return _outcome("persisted")
    except Exception as persist_error:
        try:
            db.rollback()
        except Exception:
            pass
        logger.warning(f"M2 outcome persistence skipped: {persist_error}")
        return _outcome("failed", reason=f"{type(persist_error).__name__}")


def _lifecycle_scope_for_run(
    run_id: str,
    response: Dict[str, Any],
    row: Any = None,
) -> tuple:
    """Tenant/workspace for a delivery ledger bound to THIS run.

    The response payload is not guaranteed to carry workspace_id (the
    live-world diagnosis: it did not, so the lifecycle was built with the
    "default" workspace and GoalRunService.get_run correctly hid the run
    in the user's workspace -> TaskLifecycleError). Resolve from the
    response, then the supplied row (execution or chat-message scope),
    then the run row itself; never guess "default" when the run names a
    scope. ChatMessage carries tenant_id but no workspace_id, so the
    GoalRun fallback is load-bearing for the chat route.
    """
    data = response.get("data") if isinstance(response, dict) else None
    data = data if isinstance(data, dict) else {}
    tenant = data.get("tenant_id") or getattr(row, "tenant_id", None)
    workspace = data.get("workspace_id") or getattr(row, "workspace_id", None)
    if run_id and (not tenant or not workspace):
        try:
            from core.database import get_db_session
            from core.models import GoalRun

            with get_db_session() as db:
                run = db.query(GoalRun).filter(
                    GoalRun.id == str(run_id)).first()
                if run is not None:
                    tenant = tenant or getattr(run, "tenant_id", None)
                    workspace = workspace or getattr(run, "workspace_id", None)
        except Exception:  # noqa: BLE001 — caller reports the delivery failure
            pass
    return tenant, workspace


def _record_lifecycle_delivery(
    response: Dict[str, Any],
    message_id: str,
    execution_id: str,
    row: Any,
) -> None:
    """Append this send to the task's delivery ledger (flag-gated).

    The lifecycle's final boundary: the exact message row id, the exact
    bytes about to be committed, and the operations/evidence the turn
    was built from. Recorded BEFORE the commit so a commit failure
    cannot leave the ledger claiming a delivery that never persisted;
    a duplicate replay is deduplicated by the lifecycle itself.

    Never raises: the durable row write below is the load-bearing
    delivery record, and the ledger is the task's own audit trail.
    """
    if os.getenv("ATOM_TASK_LIFECYCLE_ENABLED") != "1":
        return
    data = response.get("data")
    if not isinstance(data, dict):
        return
    run_id = data.get("task_run_id")
    if not run_id:
        return
    try:
        import hashlib as _hashlib

        from integrations.chat_orchestrator import _task_lifecycle_for

        content = str(response.get("message") or "")
        _tenant, _workspace = _lifecycle_scope_for_run(
            str(run_id), response, row)
        lifecycle = _task_lifecycle_for(
            _tenant or "default", _workspace or "default")
        if lifecycle is None:
            return
        try:
            operations = [
                str(op.get("operation_id"))
                for op in (lifecycle.get_task(str(run_id)) or {}).get(
                    "operations") or []
                if op.get("execution_id") in (None, execution_id)
                or str(op.get("execution_id")) == str(execution_id)]
        except Exception:
            operations = []
        # Recovery turns execute under a NEW execution id while serving a
        # SELECTED original operation: the execution filter above then
        # matches nothing, so union the response-carried selected
        # source-operation reference (response.data.task_operation).
        try:
            _selected = (data.get("task_operation") or {}).get(
                "operation_id")
            if _selected and str(_selected) not in operations:
                operations.append(str(_selected))
        except Exception:
            pass
        try:
            meta = json.loads(getattr(row, "metadata_json", None) or "{}")
        except Exception:
            meta = {}
        evidence_refs = [
            str(ev.get("evidence_id"))
            for ev in ((meta or {}).get("evidence") or [])
            if isinstance(ev, dict) and ev.get("evidence_id")]
        delivery = lifecycle.record_delivery(
            str(run_id), execution_id=execution_id,
            operation_ids=operations, message_id=message_id,
            content_sha256=_hashlib.sha256(content.encode()).hexdigest(),
            finalization_version=str(
                (response.get("data") or {}).get("finalization_version")
                or ""),
            evidence_refs=evidence_refs)
        data["delivery"] = {
            "status": "recorded",
            "delivery_id": delivery.get("delivery_id"),
            "message_id": message_id,
        }
    except Exception as exc:  # noqa: BLE001 — audit trail is best-effort
        logger.warning(f"task delivery ledger skipped: {exc}")
        if isinstance(data, dict):
            data["delivery"] = {
                "status": "failed", "reason": type(exc).__name__}


def _finalize_chat_response(
    db: _Session,
    response: Dict[str, Any],
) -> Dict[str, Any]:
    """Apply the M1 finalizer to the final generic chat response.

    Binds THIS turn only: the execution record is loaded by the exact
    execution id carried on the response, never by latest-in-session. A
    missing identity stays unverified. Lookup or finalization failures
    produce a structured unverified outcome preserving known identity —
    never the original response. Scope is the generic final assembly;
    the structured early-error returns above bypass M1 by design.
    """
    if not isinstance(response, dict) or not _m1_finalization_enabled():
        return response
    execution_id = response.get("execution_id")
    try:
        from core.finalization import execution_record_from_row, finalize_payload
        from core.models import AgentExecution

        row = None
        if execution_id:
            row = (
                db.query(AgentExecution)
                .filter(AgentExecution.id == execution_id)
                .first()
            )
        record = execution_record_from_row(
            {
                "id": row.id,
                "status": row.status,
                "result_summary": row.result_summary,
                "metadata_json": getattr(row, "metadata_json", None),
            }
            if row is not None
            else None,
            execution_id,
        )
        finalized = finalize_payload(record, response)
    except Exception as lookup_error:
        logger.warning(f"M1 finalization failed closed: {lookup_error}")
        try:
            from core.finalization import UNKNOWN_OUTCOME_MESSAGE, finalize_payload

            fallback = dict(response)
            fallback["message"] = ""
            return finalize_payload(
                {
                    "execution_id": execution_id,
                    "status": "unknown",
                    "result_summary": None,
                    "failure_stage": None,
                },
                fallback,
            )
        except Exception as finalize_error:
            logger.warning(f"M1 unverified fallback failed: {finalize_error}")
            from core.finalization import UNKNOWN_OUTCOME_MESSAGE

            return {
                "success": False,
                "message": UNKNOWN_OUTCOME_MESSAGE,
                "execution_id": execution_id,
            }
    # RECORDED-OUTCOME ALIGNMENT (owner work order 2026-10-09): the
    # execution STATUS is coarse — a turn that produced a reply is
    # recorded success even when the work behind it failed. The
    # orchestrator's record-resolved outcome is the finer truth, and it
    # governs machine status HERE, at the one boundary every lane
    # (model-authored, template, coordinated, calc) passes through. The
    # text is owned upstream; this aligns status/error/outcome only, and
    # never rewrites a specific drafted failure envelope.
    try:
        from core.finalization import apply_recorded_outcome

        finalized = apply_recorded_outcome(
            finalized, response.get("_recorded_outcome"))
    except Exception as outcome_error:  # noqa: BLE001 — additive
        logger.warning(
            f"recorded-outcome alignment failed open: {outcome_error}")
    _store_delivery_record(db, row, execution_id, finalized)
    return finalized


def _store_delivery_record(
    db: _Session,
    row: Any,
    execution_id: Optional[str],
    finalized: Dict[str, Any],
) -> None:
    """Persist this turn's delivery dimension onto its execution row.

    Merges one operation record under the versioned storage key, keyed by
    the turn's execution id; sibling operations and all other metadata
    keys pass through untouched. Best-effort and isolated: storage
    failures never alter the already-decided delivery.
    """
    if row is None or not execution_id or not isinstance(finalized, dict):
        return
    try:
        from core import execution_outcome as outcome

        raw_meta = getattr(row, "metadata_json", None)
        if raw_meta is None:
            raw_meta = {}
        if not isinstance(raw_meta, dict):
            return
        records = outcome.load_operation_records(raw_meta)
        record = records.get(str(execution_id)) or outcome.new_operation_record(
            operation_id=str(execution_id),
            execution_id=str(execution_id),
            operation_class="chat_turn",
            producer="chat_routes",
        )
        mapped = {
            "failed": "failed",
            "completed": "succeeded",
            "running": "running",
            "timeout": "timeout",
        }.get(str(getattr(row, "status", "") or "").lower())
        if mapped is None:
            if finalized.get("success") is True:
                mapped = "succeeded"
            elif finalized.get("success") is False:
                mapped = "failed"
        if mapped is not None:
            try:
                outcome.transition(
                    record, "execution_status", mapped, producer="chat_routes")
            except outcome.IllegalTransition:
                pass
        try:
            outcome.transition(
                record, "delivery_status", "delivered", producer="chat_routes")
        except outcome.IllegalTransition:
            pass
        row.metadata_json = outcome.store_operation_record(raw_meta, record)
        db.commit()
    except Exception as store_error:
        try:
            db.rollback()
        except Exception:
            pass
        logger.warning(f"M4 delivery record skipped: {store_error}")


# API Routes
def _turn_message_id(session_id: Optional[str],
                      execution_id: Optional[str]) -> Optional[str]:
    """The exact assistant-message ID allocated by the initial writer for
    this execution, from the live in-memory projection. None when the
    projection is unavailable (a different process, a legacy turn)."""
    if not session_id or not execution_id:
        return None
    try:
        live = chat_orchestrator.conversation_sessions.get(session_id)
        for entry in reversed((live or {}).get("history", []) or []):
            resp = (entry or {}).get("response") or {}
            if isinstance(resp, dict) and str(
                    resp.get("execution_id") or "") == str(execution_id):
                return entry.get("assistant_message_id")
    except Exception:
        pass
    return None


def _mark_replay_pin(response_obj: Any, marker: Dict[str, Any]) -> None:
    """Attach the replay-pin status to the response the client receives.

    Mutating the result of ``model_dump()`` would be useless: it returns a
    FRESH dict, so the marker would land on a copy and never reach the
    caller. Set the field on the response object itself.
    """
    try:
        metadata = getattr(response_obj, "metadata", None)
        if not isinstance(metadata, dict):
            metadata = {}
            try:
                response_obj.metadata = metadata
            except Exception:
                return
        metadata["replay_pin"] = dict(marker)
    except Exception:
        pass


def _complete_transport_request(db: _Session, treq: Any,
                                response_obj: Any, *,
                                assistant_message_id: Optional[str] = None
                                ) -> bool:
    """Persist keyed-transport completion with the finalized response.

    Returns whether the pin became durable. The ANSWER is always delivered
    — the turn already executed and withholding it would punish the user
    for a bookkeeping failure — but a failed pin must not be presented as
    durable replay protection. On failure the response is marked so the
    client knows a retry cannot be served from the pin, and the record is
    annotated for an operator.

    ``assistant_message_id`` is an explicit optional override for callers
    that already hold the trusted durable row id (the review writer); all
    other callers keep resolving the row id from the live execution.

    A failed pin never causes the turn to run again: the reservation stays
    unfinished, and an unfinished reservation answers in-progress rather
    than executing a second time.
    """
    if not treq:
        return True
    record = None
    try:
        record, _tenant = treq
        if hasattr(response_obj, "model_dump"):
            dumped = response_obj.model_dump()
        else:
            dumped = dict(response_obj or {})
        from core import chat_transport as _transport

        pinned_message_id = (
            assistant_message_id
            if assistant_message_id is not None
            else _turn_message_id(
                dumped.get("session_id"), dumped.get("execution_id"))
        )
        _transport.complete(
            db, record,
            execution_id=dumped.get("execution_id"),
            assistant_message_id=pinned_message_id,
            finalized=dumped)
        _mark_replay_pin(response_obj, {"status": "pinned",
                                        "durable": True})
        return True
    except Exception as exc:  # noqa: BLE001 — never raised into delivery
        logger.warning(f"transport completion FAILED (replay pin is not "
                       f"durable): {exc}")
        try:
            if record is not None:
                record.error = f"pin persistence failed: {exc}"[:500]
                db.commit()
        except Exception:
            try:
                db.rollback()
            except Exception:
                pass
        _mark_replay_pin(response_obj, {
            "status": "unavailable", "durable": False,
            "detail": "this turn executed, but its retry pin could not be "
                      "persisted; retrying this request id will not replay "
                      "this answer and will not re-run the turn",
        })
        return False


@router.post("/message")
async def send_chat_message(
    request: ChatMessageRequest,
    http_request: Request,
    http_response: Response,
    current_user: User = Depends(get_current_user),
    db: _Session = Depends(get_db),
) -> ChatMessageResponse:
    """
    Send a chat message to the ATOM chat orchestrator (authenticated with optional dev fallback)
    """
    # Attribute THIS response to the instance that served it. A separate
    # GET /api/health made beforehand can describe a different process — the
    # first acceptance run was confounded exactly that way (cases 1-3 answered
    # by one pid, cases 4-5 by a dead socket, one identity reported for all).
    # The headers are set on the injected Response, so every return path below
    # carries them.
    try:
        from core.runtime_identity import get_runtime_identity

        _identity = get_runtime_identity()
        for _name, _value in _identity.headers().items():
            http_response.headers[_name] = _value
    except Exception as _ident_err:  # noqa: BLE001 — attribution is best-effort
        logger.debug(f"serving-instance headers skipped: {_ident_err}")

    try:
        # Resolve active user ID
        active_user_id = str(current_user.id) if current_user else (request.user_id or "demo-user")
        request.user_id = active_user_id

        # Identity plus a value-free description. This line used to log
        # `{request.message}` in full, so every routine turn wrote the user's
        # own words into the log; the candidate_fix1 preview_backend.log
        # carries a message body verbatim. Length + fingerprint answer the
        # diagnostic questions ("did a turn arrive?", "same body twice?")
        # without storing the body.
        log_redaction.capture(
            {"message": request.message, "context": getattr(request, "context", None)},
            f"chat_message user={active_user_id}")
        logger.info(
            "Processing chat message from user %s: %s",
            active_user_id, log_redaction.describe(request.message))

        # Handle "new" session ID from frontend - treat as fresh session
        session_id = request.session_id
        if session_id == "new":
            session_id = None

        # Normalize top-level attachments before hashing/serializing the
        # idempotency payload and before dispatching context to the model.
        _normalize_request_attachments(request)

        # Keyed transport idempotency (Stripe-style): reserve BEFORE any
        # execution. Same ID + same payload replays the stored finalized
        # response; same ID + different payload conflicts; same ID while
        # running returns in-progress without a second execution. Requests
        # without an ID keep the legacy no-dedup behavior.
        _treq = None
        _req_id = getattr(request, "request_id", None) or None
        if _req_id:
            from core import chat_transport as _transport

            _tenant = getattr(current_user, "tenant_id", None) or "default"
            _digest = _transport.payload_hash(
                message=request.message, session_id=session_id,
                user_id=active_user_id, context=request.context,
                agent_id=getattr(request, "agent_id", None),
                images=request.images)
            _action, _record = _transport.check(
                db, tenant_id=_tenant, user_id=active_user_id,
                session_id=session_id, request_id=str(_req_id),
                digest=_digest,
                payload_text=json.dumps({
                    "message": request.message, "session_id": session_id,
                    "user_id": active_user_id, "context": request.context,
                    "agent_id": getattr(request, "agent_id", None)}, default=str))
            if _action == "replay":
                _stored = _transport.stored_response(_record)
                if _stored is None:
                    logger.error(
                        "transport replay payload unparseable "
                        f"(request {_req_id})")
                    raise HTTPException(
                        status_code=500,
                        detail={"error": "idempotent_replay_unavailable",
                                "request_id": str(_req_id)})
                _replay_ctx = (
                    request.context if isinstance(request.context, dict) else {}
                )
                if (
                    _replay_ctx.get("schedule_review") is True
                    and _stored.get("success") is False
                    and _stored.get("intent") == SCHEDULE_REVIEW_INTENT
                    and _stored.get("error_code") == _SCHEDULE_REVIEW_FAILED_CODE
                ):
                    # A terminal review-only failure replays as the same
                    # error status/detail -- never as success and never by
                    # executing the review again. The key is spent; recovery
                    # requires a fresh request ID.
                    try:
                        _failure_status = int(_stored.get("failure_reason"))
                    except (TypeError, ValueError):
                        _failure_status = 503
                    if not 400 <= _failure_status <= 599:
                        _failure_status = 503
                    _failure_detail = _stored.get("message")
                    if not isinstance(_failure_detail, str) or not _failure_detail:
                        _failure_detail = _schedule_review_default_error_detail(
                            _failure_status
                        )
                    raise HTTPException(
                        status_code=_failure_status,
                        detail=_failure_detail,
                    )
                if (
                    _replay_ctx.get("schedule_review") is True
                    and _stored.get("success") is True
                    and _stored.get("intent") == SCHEDULE_REVIEW_INTENT
                    and not _request_has_media_or_attachments(request)
                ):
                    _replay_metadata = {
                        "schedule_review_request": request.message,
                    }
                    _pinned_message_id = getattr(
                        _record, "assistant_message_id", None
                    )
                    if _pinned_message_id:
                        _replay_metadata["schedule_review_message_id"] = str(
                            _pinned_message_id
                        )
                    _stored = {
                        **_stored,
                        "metadata": _replay_metadata,
                    }
                try:
                    from core.invocation_events import (
                        record as _record_event,
                    )

                    _record_event(
                        "transport_hit", request_id=str(_req_id),
                        execution_id=(_stored or {}).get("execution_id"),
                        session_id=session_id, outcome="replayed")
                except Exception:
                    pass
                return ChatMessageResponse(**_stored)
            if _action == "in_progress":
                http_response.status_code = 202
                return ChatMessageResponse(
                    success=False,
                    message=f"Request {str(_req_id)} is already in progress; "
                            "retry with the same request ID for its result.",
                    session_id=session_id or request.session_id or "unknown",
                    intent="unknown",
                    confidence=0.5,
                    suggested_actions=[],
                    requires_confirmation=False,
                    next_steps=[],
                    timestamp=datetime.utcnow().isoformat(),
                    error_code="request_in_progress",
                )
            if _action == "crashed":
                # The boot sweep found this turn's execution failed after a
                # restart, so "already in progress" would be a lie with no end.
                # Answer with what is actually known: that attempt did not
                # complete, this id is spent, and a new id is how to try again.
                # NOT a replay (the turn never finished) and NOT a re-execution
                # (a side effect may have landed before the crash).
                raise HTTPException(
                    status_code=409,
                    detail={"error": "request_crashed",
                            "request_id": str(_req_id),
                            "detail": "the process restarted while this turn was "
                                      "in flight; it did not complete. Send a "
                                      "NEW request ID to try again -- this ID "
                                      "will not replay and will not re-run."})
            if _action == "conflict":
                raise HTTPException(
                    status_code=409,
                    detail={"error": "request_id_conflict",
                            "request_id": str(_req_id),
                            "detail": "this request ID was already used with "
                                      "a different payload; mint a new ID "
                                      "for a new turn."})
            _treq = (_record, _tenant)

        # Explicit review-only turn: strict boolean opt-in from request
        # context, handled before teach/recall/model dispatch with no workflow
        # execution and no LLM call.
        _schedule_review_ctx = (
            request.context if isinstance(request.context, dict) else None
        )
        if (_schedule_review_ctx is not None
                and _schedule_review_ctx.get("schedule_review") is True):
            try:
                _review_response = await _schedule_review_response(
                    request=request,
                    db=db,
                    current_user=current_user,
                    active_user_id=active_user_id,
                    session_id=session_id,
                )
            except HTTPException as _review_error:
                _complete_schedule_review_failure(
                    db,
                    _treq,
                    _review_error,
                    session_id=session_id,
                )
                raise
            _complete_transport_request(
                db,
                _treq,
                _review_response,
                assistant_message_id=_review_response.metadata.get(
                    "schedule_review_message_id"
                ),
            )
            return _review_response

        # Parse optional x-atom-* routing override headers.
        try:
            routing_overrides = parse_routing_overrides(http_request.headers)
        except Exception:
            logger.debug("Failed to parse routing override headers", exc_info=True)
            routing_overrides = {}

        # Process the message through the chat orchestrator
        # agent_id into context → role-aware memory recall scopes to the
        # hire's domain (Sales-tagged records surface first for the SDR).
        # Bind the chat turn's session/agent for the duration of processing —
        # tool-time audit rows (canvas edits, guidance canvases) attribute to
        # this session so training episodes capture the agent's canvas work.
        from core.chat_session_context import set_chat_context, reset_chat_context

        # `request.context` carries `canvas_content` -- the whole canvas body --
        # so its repr was the single largest content leak in the chat path, and
        # the reason a canvas body appears verbatim in preview_backend.log.
        # The shape keeps every diagnostic signal (which keys are present,
        # whether a canvas is bound, how long its body is) and drops the values.
        log_redaction.capture(
            {"agent_id": getattr(request, "agent_id", None),
             "context": getattr(request, "context", None)},
            f"chat_context user={active_user_id}")
        logger.info(
            "[CHATCTX] request.agent_id=%r context=%s",
            getattr(request, "agent_id", None),
            log_redaction.describe(getattr(request, "context", None), "shape"))

        # Canvas co-editor identity: a canvas SHOULD be worked by an agent
        # (the AI-employee model), not the anonymous platform assistant. When
        # the client didn't name one, resolve the canvas's own hire the same
        # way the training panel does — the per-canvas context binding first,
        # then canvas provenance (audit rows carry the creating/editing
        # agent). Everything downstream (persona, role-scoped memory, tier
        # behavior, audit attribution, learning loop) keys off agent_id.
        _canvas_id_for_agent = _context_canvas_id(request.context)
        if not getattr(request, "agent_id", None) and _canvas_id_for_agent:
            _resolved = _resolve_canvas_agent_id(
                str(_canvas_id_for_agent),
                tenant_id=getattr(current_user, "tenant_id", None),
            )
            if _resolved:
                request.agent_id = _resolved
                logger.info(
                    f"[CHATCTX] canvas {_canvas_id_for_agent} resolved agent "
                    f"{_resolved} — co-editor turn runs as the canvas's hire"
                )

        context_with_agent = {
            **(request.context or {}),
            "agent_id": getattr(request, "agent_id", None)
            or ((request.context or {}).get("agent_id")),
        }
        # FLEET/GOVERNANCE AUTHORITY (review hold, 2026-11-11): the fleet scope
        # comes from the AUTHENTICATED principal, never from
        # ``request.context`` (a caller-supplied workspace_id there used to
        # steer meta-agent routing). The turn publishes that scope through
        # ``core.request_scope`` from ``active_user_id`` (the signed-in User
        # row) and the fleet handler consumes it there; no authority value is
        # carried in the context dict, so there is nothing here to spoof.
        # WORKSPACE ON THE TURN CONTEXT (2026-10-01, cross-conversation
        # workbook memory): chat turns never carried a workspace_id, so
        # workspace-scoped seams (dialogue_state.workbook_bindings — a
        # user-confirmed row inherited by NEW conversations on the same
        # file) stayed closed in production. Resolved from the acting
        # user, exactly like turn-time memory recall does; an explicit
        # request-context value still wins.
        if not context_with_agent.get("workspace_id"):
            try:
                from integrations.chat_orchestrator import (
                    resolve_user_workspace,
                )

                context_with_agent["workspace_id"] = (
                    resolve_user_workspace(active_user_id))
            except Exception:  # noqa: BLE001 — context enrichment only
                pass
        # The keyed id travels INTO the turn so the execution row can record it.
        # `ChatRequestRecord.execution_id` is only written at finalization, so a
        # turn that crashes in flight leaves a key with no link to anything --
        # and "which key belongs to this crash" becomes unanswerable. Recorded on
        # the execution at claim time, it is an exact join (see
        # core.execution_recovery._release_crashed_chat_requests).
        if _req_id:
            context_with_agent["request_id"] = str(_req_id)
        # Canvas turns: hydrate the ORIGIN conversation (the thread the
        # canvas was created from) so provenance questions ("why was the
        # draft written this way?") are answerable from the panel — the
        # panel's own session history starts empty by design.
        if _canvas_id_for_agent and not context_with_agent.get("canvas_provenance"):
            _prov = _canvas_provenance_context(
                str(_canvas_id_for_agent), session_id
            )
            if _prov:
                context_with_agent["canvas_provenance"] = _prov
                logger.info(
                    f"[CHATCTX] canvas {_canvas_id_for_agent} origin session "
                    f"{_prov['session_id']} hydrated ({len(_prov['messages'])} messages)"
                )
        _ctx_tokens = set_chat_context(session_id, getattr(request, "agent_id", None))
        try:
            # ── Teach-from-chat: the chat IS a training surface ──────────
            # Both the canvas co-editor panel and regular chat post here; the
            # canvas's own hire is already resolved above, so a canvas turn
            # teaches its attached agent with no extra plumbing. Detection is
            # conservative (core/chat_teaching): an explicit /teach saves, a
            # detected cue only SUGGESTS (confirmed inline) — lessons are
            # permanent prompt instructions, so a human gate is mandatory.
            _effective_agent_id = getattr(request, "agent_id", None) or (
                request.context or {}
            ).get("agent_id")
            _teaching_canvas_id = _context_canvas_id(request.context)
            _teaching_workspace_id = (
                getattr(current_user, "workspace_id", None) or "default"
            )
            _teaching_reader_scope: Optional[Dict[str, Any]] = None
            try:
                from core.agent_access import agent_reader_scope

                _teaching_reader_scope = agent_reader_scope(current_user)
            except Exception as scope_err:  # noqa: BLE001 — legacy fallback
                logger.debug(f"teaching reader scope skipped: {scope_err}")

            _teach_lesson: Optional[str] = None
            try:
                from core.chat_teaching import parse_teach_command

                _teach_lesson = parse_teach_command(request.message)
            except Exception as parse_err:  # noqa: BLE001
                logger.debug(f"teach-command parse skipped: {parse_err}")

            if _teach_lesson is not None:
                return await _teach_command_response(
                    request=request,
                    db=db,
                    current_user=current_user,
                    active_user_id=active_user_id,
                    session_id=session_id,
                    context_with_agent=context_with_agent,
                    canvas_id=_teaching_canvas_id,
                    workspace_id=_teaching_workspace_id,
                    agent_id=_effective_agent_id,
                    lesson=_teach_lesson,
                )

            # Standalone standing directive: a text-only message whose WHOLE
            # content is one unambiguous teaching rule must open the existing
            # confirm-first review — not the document/lesson lookup or reply
            # model. With no attached agent (unbound normal chat) this is a
            # deterministic review carrying authorized eligible employees to
            # choose from; nothing is saved until the human presses Save
            # lesson. Mixed requests, questions, media and canvas turns keep
            # their normal path below.
            _standalone_lesson: Optional[str] = None
            _teaching_suggestion: Optional[Dict[str, Any]] = None
            try:
                from core.chat_teaching import (
                    detect_standalone_teaching_cue,
                    suggest_lesson,
                )

                _standalone_lesson = detect_standalone_teaching_cue(
                    request.message
                )
                if _standalone_lesson and not _request_has_media_or_attachments(
                    request
                ):
                    _teaching_suggestion = suggest_lesson(
                        db,
                        agent_id=_effective_agent_id,
                        lesson=_standalone_lesson,
                        canvas_id=_teaching_canvas_id,
                        workspace_id=_teaching_workspace_id,
                        reader_scope=_teaching_reader_scope,
                    )
                    if (
                        _teaching_suggestion
                        and not _effective_agent_id
                        and not _teaching_canvas_id
                    ):
                        _suggestion_response = await _teaching_suggestion_response(
                            request=request,
                            current_user=current_user,
                            active_user_id=active_user_id,
                            session_id=session_id,
                            context_with_agent=context_with_agent,
                            canvas_id=_teaching_canvas_id,
                            agent_id=_effective_agent_id,
                            notice=_teaching_suggestion,
                        )
                        _complete_transport_request(
                            db, _treq, _suggestion_response
                        )
                        return _suggestion_response
            except Exception as standalone_err:  # noqa: BLE001
                logger.debug(
                    f"standalone teaching detection skipped: {standalone_err}"
                )

            # Approved-training recall: deterministic, read-only lookup. It is
            # unrelated unless the supplied lookup returns a result; on a match
            # it answers before suggestions/model. Image and attachment turns
            # always go to the model instead.
            _recall_notice: Optional[Dict[str, Any]] = None
            if (
                not _request_has_media_or_attachments(request)
                and not _standalone_lesson
            ):
                try:
                    import core.chat_training_recall as _recall_service
                except Exception as import_err:  # noqa: BLE001 — absent lookup is a no-op
                    logger.debug(f"training-recall import skipped: {import_err}")
                    _recall_service = None
                _recall_training = getattr(_recall_service, "recall_training", None)
                if callable(_recall_training):
                    try:
                        _recall_notice = _recall_training(
                            db,
                            user=current_user,
                            agent_id=_effective_agent_id,
                            message=request.message,
                        )
                    except Exception as recall_err:  # noqa: BLE001 — never 500 chat
                        logger.error(
                            "Approved training recall failed: %s",
                            type(recall_err).__name__,
                        )
                        _recognized = False
                        _is_recall_request = getattr(
                            _recall_service, "is_training_recall_request", None
                        )
                        if callable(_is_recall_request):
                            try:
                                _recognized = bool(
                                    _is_recall_request(request.message)
                                )
                            except Exception as classify_err:  # noqa: BLE001
                                logger.debug(
                                    "training-recall recognition skipped: %s",
                                    classify_err,
                                )
                        if _recognized:
                            _recall_notice = {
                                "message": (
                                    "Approved training recall is unavailable right "
                                    "now; no training answer was retrieved."
                                ),
                                "metadata": {
                                    "status": "unavailable",
                                    "lesson_id": None,
                                    "agent_id": _effective_agent_id,
                                    "revision": None,
                                },
                            }

                _formula_outcome = _recall_notice is not None
                _formula_missed = (
                    _recall_notice is None
                    or _recall_notice_status(_recall_notice)
                    in ("unavailable", "clarification")
                )
                _explicit_formula_only = bool(
                    _EXPLICIT_FORMULA_ONLY_RE.search(
                        str(getattr(request, "message", "") or "")
                    )
                )
                if _formula_missed and not (
                    _formula_outcome and _explicit_formula_only
                ):
                    # Ordinary lessons: a separate read-only lookup that runs
                    # after formula recall missed this text-only turn.  An
                    # actual ordinary match (or conflict) wins over the miss;
                    # otherwise the original formula outcome is kept.  A
                    # recognized lookup failure is answered honestly here,
                    # never handed to the reply model or lesson suggestions.
                    try:
                        import core.chat_lesson_lookup as _lesson_service
                    except Exception as lesson_import_err:  # noqa: BLE001
                        logger.debug(
                            "ordinary-lesson import skipped: %s",
                            lesson_import_err,
                        )
                        _lesson_service = None
                    _lookup_lesson = getattr(
                        _lesson_service, "lookup_lesson", None
                    )
                    _ordinary_notice: Optional[Dict[str, Any]] = None
                    if callable(_lookup_lesson):
                        try:
                            _ordinary_notice = _lookup_lesson(
                                db,
                                user=current_user,
                                agent_id=_effective_agent_id,
                                message=request.message,
                            )
                        except Exception as lesson_err:  # noqa: BLE001
                            logger.error(
                                "Ordinary lesson lookup failed: %s",
                                type(lesson_err).__name__,
                            )
                            _ordinary_notice = None
                        if not isinstance(_ordinary_notice, dict):
                            _ordinary_notice = None
                        if _ordinary_notice is None:
                            _ordinary_recognized = False
                            _is_lesson_lookup = getattr(
                                _lesson_service, "is_lesson_lookup", None
                            )
                            if callable(_is_lesson_lookup):
                                try:
                                    _ordinary_recognized = bool(
                                        _is_lesson_lookup(request.message)
                                    )
                                except Exception as classify_err:  # noqa: BLE001
                                    logger.debug(
                                        "ordinary-lesson recognition skipped: %s",
                                        classify_err,
                                    )
                            if _ordinary_recognized:
                                _ordinary_notice = {
                                    "message": (
                                        "Ordinary lesson lookup is unavailable "
                                        "right now; no lesson answer was "
                                        "retrieved."
                                    ),
                                    "metadata": {
                                        "status": "unavailable",
                                        "lesson_id": None,
                                        "agent_id": _effective_agent_id,
                                        "revision": None,
                                    },
                                }
                    if (
                        _ordinary_notice is not None
                        and _recall_notice_status(_ordinary_notice)
                        != "unavailable"
                    ) or not _formula_outcome:
                        _recall_notice = _ordinary_notice

            if _recall_notice is not None:
                _recall_response = await _training_recall_response(
                    request=request,
                    db=db,
                    current_user=current_user,
                    active_user_id=active_user_id,
                    session_id=session_id,
                    context_with_agent=context_with_agent,
                    canvas_id=_teaching_canvas_id,
                    agent_id=_effective_agent_id,
                    recall=_recall_notice,
                )
                _complete_transport_request(db, _treq, _recall_response)
                return _recall_response

            # Detected cue → confirm-first suggestion attached to the reply.
            if _teaching_suggestion is None:
                try:
                    from core.chat_teaching import (
                        detect_mid_message_cue,
                        detect_teaching_cue,
                        suggest_lesson,
                    )

                    # Opening directive first; otherwise a directive that arrived
                    # MID-message ("…show the derivation. use the above formula as a
                    # backup for pricing a used machine"). The second channel exists
                    # because that is how instructions actually arrive while working,
                    # and without it the rule was neither stored nor even offered
                    # (live 2026-09-16). Still confirm-first — detection never writes.
                    if _standalone_lesson:
                        _cue_lesson = _standalone_lesson
                    else:
                        _cue_lesson = detect_teaching_cue(
                            request.message
                        ) or detect_mid_message_cue(request.message)
                    if _cue_lesson:
                        _teaching_suggestion = suggest_lesson(
                            db,
                            agent_id=_effective_agent_id,
                            lesson=_cue_lesson,
                            canvas_id=_teaching_canvas_id,
                            workspace_id=_teaching_workspace_id,
                            reader_scope=_teaching_reader_scope,
                        )
                except Exception as cue_err:  # noqa: BLE001
                    logger.debug(f"teaching-cue detection skipped: {cue_err}")

            # Chat vision: user-submitted images ride to the LLM as
            # image_payload (vision-capable model routing inside the handler).
            _images = None
            for _img in (request.images or [])[:2]:
                if (
                    isinstance(_img, str)
                    and _img.startswith("data:image/")
                    and len(_img) <= 8_000_000  # ~6MB binary per image
                ):
                    _images = (_images or []) + [_img]

            response = await chat_orchestrator.process_chat_message(
                user_id=active_user_id,
                message=request.message,
                session_id=session_id,
                context=context_with_agent,
                routing_overrides=routing_overrides or None,
                images=_images,
            )
            response = _strip_untrusted_schedule_review_marker(response)

            # Riding the reply, not replacing it: a detected cue attaches the
            # confirm-first lesson card to whichever leg answered (LLM reply,
            # canvas edit, or action) — every path funnels `data` into the
            # response's `metadata`, which the chat clients render.
            if _teaching_suggestion:
                _existing_data = response.get("data")
                response["data"] = {
                    **(_existing_data if isinstance(_existing_data, dict) else {}),
                    "teaching": _teaching_suggestion,
                }
        finally:
            reset_chat_context(_ctx_tokens)

        # Canvas co-editor binding (DB-backed): when the turn ran against an
        # open canvas, remember which conversation served it, in the canvas's
        # per-user context store. The /canvas/{id} panel reads this binding on
        # load (GET /api/canvas/{id}/context) to reattach to the same thread
        # across refreshes AND devices — localStorage only ever worked
        # per-browser. Latest turn wins, which is the panel's own behavior.
        _bind_canvas_chat_session(
            canvas_id=_context_canvas_id(request.context),
            canvas_type=_context_canvas_type(request.context) or "generic",
            user_id=active_user_id,
            tenant_id=getattr(current_user, "tenant_id", None),
            agent_id=getattr(request, "agent_id", None),
            session_id=response.get("session_id"),
            operation_id=request.request_id,
        )

        # Detect the "no LLM provider configured" sentinel and surface it as a
        # structured error so the frontend shows the recovery banner (linking
        # to /settings/ai) instead of a junk assistant message. The orchestrator
        # returns these sentinels as the message string when no provider key is
        # configured.
        response_msg = response.get("message", "") or ""
        _NO_PROVIDER_MARKERS = (
            "llm client not initialized",
            "no api keys configured",
            "no eligible llm providers",
        )
        if any(m in response_msg.lower() for m in _NO_PROVIDER_MARKERS):
            return ChatMessageResponse(
                success=False,
                message="You need an AI provider to use chat. Add an API key in Settings to get started.",
                session_id=response.get("session_id") or request.session_id or "unknown",
                intent="unknown",
                confidence=0.5,
                suggested_actions=[],
                requires_confirmation=False,
                next_steps=[],
                timestamp=datetime.utcnow().isoformat(),
                error_code="no_llm_provider",
                recovery_url="/settings/ai",
            )

        # Budget-exceeded short-circuit: surface the structured signal so the
        # frontend can render a distinct budget-halted UI (mirrors the
        # no_llm_provider convention above). The orchestrator sets error_code
        # when the agent's budget gate halted the run.
        if response.get("error_code") == "budget_exceeded":
            return ChatMessageResponse(
                success=False,
                message=response.get("message", "Budget limit reached — execution halted."),
                session_id=response.get("session_id") or request.session_id or "unknown",
                intent="unknown",
                confidence=0.5,
                suggested_actions=[],
                requires_confirmation=False,
                next_steps=[],
                timestamp=datetime.utcnow().isoformat(),
                error_code="budget_exceeded",
                recovery_url=response.get("recovery_url", "/settings/billing"),
            )

        # R81-parity: session-linked agent chats accumulate episodic memory.
        # The atom-agent chat endpoint triggers episode creation, but this —
        # the live chat surface — never did, so agents trained through
        # /api/chat/message never registered graduation episodes.
        #
        # R88-parity: this surface also never recorded OUTCOMES, so turns on
        # the live chat path produced no confidence drips — the agent only
        # matured when chat ran through the streaming endpoint. Record the
        # outcome (success and failure) for every session-linked agent turn.
        if getattr(request, "agent_id", None):
            turn_success = _chat_operation_succeeded(response)
            try:
                from core.database import get_db_session
                from core.agent_governance_service import AgentGovernanceService

                with get_db_session() as outcome_db:
                    await AgentGovernanceService(outcome_db).record_outcome(
                        request.agent_id,
                        success=turn_success,
                        task_summary=request.message[:200],
                    )
            except Exception as outcome_error:  # never block the chat response
                logger.warning(f"Failed to record chat outcome: {outcome_error}")

            if turn_success:
                try:
                    from core.episode_integration import trigger_episode_creation

                    trigger_episode_creation(
                        session_id=response.get("session_id") or session_id or request.session_id,
                        agent_id=request.agent_id,
                        title=request.message[:50],
                        user_id=active_user_id,
                    )
                except Exception as episode_error:  # never block the chat response
                    logger.warning(f"Failed to trigger episode creation: {episode_error}")

        # R90 turn-budget honesty: the orchestrator bounded the reply leg by the
        # turn's LLM budget (default 95s, below this route's 120s client
        # timeout) and produced a structured error rather than a reply. Pass
        # the code through so the UI offers a retry instead of rendering the
        # error as a normal assistant message.
        if response.get("error_code") == "turn_budget_exceeded":
            return ChatMessageResponse(
                success=False,
                message=response.get("message", "This turn ran past its time budget."),
                session_id=response.get("session_id") or request.session_id or "unknown",
                intent=response.get("intent", "unknown"),
                confidence=response.get("confidence", 0.5),
                suggested_actions=[],
                requires_confirmation=False,
                next_steps=[],
                timestamp=response.get("timestamp") or datetime.utcnow().isoformat(),
                error_code="turn_budget_exceeded",
                recovery_url=response.get("recovery_url"),
            )

        # A BLANK user-facing reply is never acceptable (2026-09-27 fix).
        # The blank detection + truthful rewrite run BEFORE the durable
        # outcome persist: the rewrite names the failure (model returned
        # no content) and marks the turn failed, and THAT text is what
        # the durable row must carry — rewriting only the transport
        # envelope left history reloads serving the blank pre-finalization
        # row after a restart (2026-10-08 empty-stream persistence check).
        # Armed fault injection (never production traffic): with
        # ATOM_TEST_FORCE_EMPTY_REPLY=1 a "[force-empty]" marker blanks
        # the orchestrator's reply so the production branch runs through
        # real HTTP — same convention as ATOM_TEST_FORCE_TURN_FAILURE.
        if (os.getenv("ATOM_TEST_FORCE_EMPTY_REPLY") == "1"
                and "[force-empty]" in str(request.message or "")):
            response["message"] = ""
            logger.info(
                "[empty-reply] test seam armed — orchestrator reply "
                "blanked for this turn (session=%s)", session_id)
        if not str(response.get("message") or "").strip():
            logger.warning(
                "chat turn produced no reply text (session=%s exec=%s); "
                "reporting an unavailable reply rather than an empty one",
                response.get("session_id") or session_id,
                response.get("execution_id"))
            response = {
                **response,
                "success": False,
                "message": (
                    "I couldn't generate a response just now — the "
                    "model returned no content. Please try again in a "
                    "moment; your message was received and the next "
                    "request will dispatch normally."),
                "confidence": 0.0,
                "error_code": "empty_reply",
            }

        # TABLE-SELECTION COMPLETION CONTRACT (2026-10-27). A selection
        # ask is satisfied only by a bound selection receipt with columns,
        # predicate and row references. A model-written table, or an item
        # lookup receipt, is not. Rejected content is not shown to the user.
        try:
            from core.table_selection import selection_response_ok

            if not selection_response_ok(
                    str(request.message or ""), response.get("data")):
                logger.warning(
                    "[table-select] selection contract not satisfied; "
                    "withholding the drafted table (exec=%s)",
                    response.get("execution_id"))
                response = {
                    **response,
                    "success": False,
                    "outcome": "failed",
                    "error_code": "turn_objective_not_met",
                    "message": (
                        "No rows were selected for this table request. "
                        "Nothing was read, and no table was accepted."),
                    "confidence": 0.0,
                }
                _data = response.get("data")
                if isinstance(_data, dict):
                    _data.pop("table_selection", None)
        except Exception as _sel_guard_err:  # noqa: BLE001
            logger.warning(
                "[table-select] completion guard skipped: %r",
                _sel_guard_err)

        response = _finalize_chat_response(db, response)
        response = _persist_finalized_outcome(
            db,
            response,
            response.get("session_id") or session_id or request.session_id,
        )

        metadata = dict(response.get("data") or {})
        metadata.pop("document_sources", None)
        sources = (response.get("metadata") or {}).get("document_sources")
        if response.get("success", True) and sources:
            metadata["document_sources"] = sources

        _final = ChatMessageResponse(
            success=response.get("success", True),
            message=response.get("message", "Message processed successfully"),
            session_id=response.get("session_id", request.session_id or "unknown"),
            intent=response.get("intent", "unknown"),
            confidence=response.get("confidence", 0.5),
            suggested_actions=response.get("suggested_actions", []),
            requires_confirmation=response.get("requires_confirmation", False),
            next_steps=response.get("next_steps", []),
            timestamp=response.get("timestamp", ""),
            metadata=metadata,
            memory_context=response.get("memory_context"),
            model=response.get("model"),
            provider=response.get("provider"),
            agent_id=response.get("agent_id"),
            agent_execution_id=response.get("agent_execution_id"),
            reasoning=response.get("reasoning"),
            execution_id=response.get("execution_id"),
            error_code=response.get("error_code"),
            # The established failure metadata rides the envelope the
            # orchestrator + M1 finalizer preserved — omitting it here
            # serialized null failure_reason/recovery_url through the
            # actual HTTP response on EVERY credit failure (case-5 T3
            # envelope), leaving the client unable to render the
            # distinct retry/top-up UI the fields exist for.
            failure_reason=response.get("failure_reason"),
            recovery_url=response.get("recovery_url"),
            outcome=response.get("outcome"),
        )
        _complete_transport_request(db, _treq, _final)
        return _final

    except HTTPException:
        # A deliberate status (409 keyed-request conflict, 429, 503) must
        # survive. Converting it to 500 told the client the turn failed
        # when the real answer was "this request id carries a different
        # payload" — and it hid the conflict path from the acceptance run.
        raise
    except Exception as e:
        logger.error(f"Chat message processing failed: {str(e)}")
        raise HTTPException(status_code=500, detail="Chat processing failed")


@router.post("/cancel/{session_id}")
async def cancel_chat(
    session_id: str,
    current_user: User = Depends(get_current_user)
) -> Dict[str, Any]:
    """Cancel an in-flight chat message for a session.

    Marks the session as cancelled so the orchestrator returns early between
    processing steps. Best-effort: if the LLM call is already in-flight, the
    cancel takes effect after it returns. The frontend's AbortController drops
    the connection immediately; this endpoint prevents the backend from
    continuing unnecessary work (e.g. tool execution, follow-up steps).
    """
    chat_orchestrator.request_cancellation(session_id)
    # EXPLICIT cancellation also stops any pending background continuation
    # for the session (the user pressed stop — the whole job stops). A
    # write that already landed is reported as landed, not cancelled.
    try:
        from core.async_turn_continuation import cancel_continuation

        cancel_continuation(session_id)
    except Exception:  # noqa: BLE001 — best-effort
        pass
    return {"cancelled": True, "session_id": session_id}


def _learning_router_enabled() -> bool:
    """Whether the learning router is enabled (flag-gated)."""
    from core.llm.learning_router_registry import learning_router_enabled
    return bool(learning_router_enabled())


def _ema_router_enabled() -> bool:
    """Whether the EMA (online telemetry) scoring path is enabled.

    Mirrors the centralized parse in the registry (accepts 1/true/yes/on) so the
    dashboard agrees with the scoring branch — previously this endpoint used a
    "true"-only check that disagreed with what the router actually honored.
    """
    from core.llm.learning_router_registry import ema_router_enabled
    return bool(ema_router_enabled())


def _get_learning_router():
    """Return the process-wide learning router singleton (or None).

    Uses the singleton registry so predictors accumulate across requests
    instead of being trained into throwaway instances.
    """
    from core.llm.learning_router_registry import get_learning_router_instance
    return get_learning_router_instance()


@router.post("/feedback")
async def submit_chat_feedback(
    request: ChatFeedbackRequest,
    current_user: User = Depends(get_current_user),
    db: _Session = Depends(get_db),
) -> Dict[str, Any]:
    """Submit feedback on a chat response.

    This is the live feedback endpoint (replacing the dead /api/atom-agent/feedback
    path). When the learning router is enabled, feedback is recorded as a
    RoutingFeedback with the user's thumbs-up/down mapped to a satisfaction
    signal, and persists to DB for predictor training. When disabled, it
    returns 200 without recording (so the UI never errors).
    """
    feedback_val = request.feedback.lower().strip()
    if feedback_val not in ("thumbs_up", "thumbs_down"):
        raise HTTPException(status_code=422, detail="feedback must be 'thumbs_up' or 'thumbs_down'")

    _assert_feedback_scope(db, request, current_user)
    _attribution = _feedback_server_attribution(
        db, request.message_id, request.session_id
    )

    # Phase 56 (positive/negative example learning): persist the full
    # (query, response) pair BEFORE the learning-router branch. The router
    # branch below only feeds model routing — and when it is disabled this
    # endpoint used to silently drop the thumbs entirely. Capture is
    # flag-gated (ATOM_EXCHANGE_MEMORY), dedupes, and fans the pair into the
    # teaching circuit (human_correction lessons / mastery exposure).
    capture_summary: Dict[str, Any] = {"captured": False, "reason": "not_attempted"}
    try:
        from core.exchange_example_service import capture_exchange

        capture_summary = await capture_exchange(
            message_id=request.message_id,
            feedback=feedback_val,
            comment=request.comment,
            session_id=request.session_id,
            model=_attribution.get("model"),
            provider=_attribution.get("provider"),
            user_id=str(current_user.id) if current_user else None,
            reasoning=_attribution.get("reasoning"),
        )
    except Exception as e:
        logger.warning(f"exchange example capture failed (non-fatal): {e}")

    if capture_summary.get("execution_id") and capture_summary.get(
        "feedback_classification"
    ):
        try:
            from core.task_outcome_contract import attach_feedback_to_execution

            attach_feedback_to_execution(
                capture_summary.get("execution_id"),
                capture_summary["feedback_classification"],
                user_id=str(current_user.id) if current_user else None,
            )
        except Exception as error:
            logger.debug(f"task outcome feedback join skipped: {error}")

    learning_router = _get_learning_router()
    if learning_router is None:
        # Disabled — acknowledge but don't record routing feedback. (Capture
        # above still runs; its outcome is logged, not added to this response
        # — the response shape is pinned by API consumers and route tests.)
        logger.info(f"chat feedback routing disabled; exchange capture: {capture_summary}")
        return {"success": True, "recorded": False, "reason": "learning_router_disabled"}

    try:
        from core.learning_llm_router import LearningBasedRouter
        from core.llm.response_quality import ResponseQuality

        # Map explicit user feedback to a quality assessment. Thumbs-down with
        # a comment is a stronger negative signal than a bare thumbs-down.
        if feedback_val == "thumbs_up":
            quality = ResponseQuality(
                success=True, quality_satisfied=True,
                quality_score=0.95, issues=[],
            )
        else:
            score = 0.15 if request.comment else 0.3
            quality = ResponseQuality(
                success=True, quality_satisfied=False,
                quality_score=score, issues=["user_thumbs_down"],
            )

        model_id = _attribution.get("model") or "unknown"

        # Recover the REAL task_type and routing_result_id for this message by
        # correlating with the most recent outcome feedback the BYOK hook
        # recorded for this (tenant, model). Previously this was hardcoded to
        # task_type="question_answering" and keyed by the chat message_id (which
        # never matched the outcome hook's uuid), so explicit feedback landed in
        # the wrong task bucket and never recovered prompt features (Bug 5).
        resolved_task, resolved_id = learning_router.resolve_feedback_context(
            CHAT_ROUTING_TENANT_KEY, model_id
        )
        task_type = resolved_task or "question_answering"
        # Prefer the routing_result_id the outcome hook used (so feedback recovers
        # the real prompt features); fall back to the chat message_id, then a
        # fresh id. Note the id only matters for feature recovery — record_feedback
        # degrades gracefully to task defaults when it's not found.
        import uuid as _uuid
        decision_id = (
            _attribution.get("execution_id")
            or resolved_id
            or request.message_id
            or str(_uuid.uuid4())
        )

        fb = LearningBasedRouter.build_feedback(
            routing_result_id=decision_id,
            tenant_id=CHAT_ROUTING_TENANT_KEY,
            model_id=model_id,
            task_type=task_type,
            quality=quality,
        )
        status = await learning_router.record_feedback(fb)
        if status in ("inserted", "annotated"):
            return {"success": True, "recorded": True}
        return {"success": True, "recorded": False,
                "reason": "routing_write_unconfirmed"}
    except Exception as e:
        logger.warning(f"Failed to record chat feedback (non-fatal): {e}")
        return {"success": True, "recorded": False, "reason": str(e)}


@router.get("/routing-stats")
async def get_routing_stats(
    current_user: User = Depends(require_role(UserRole.WORKSPACE_ADMIN)),
) -> Dict[str, Any]:
    """Routing-learning statistics for the dashboard.

    Workspace-admin band: these are installation-wide model telemetry
    (per-model success rates, EMA scores, feedback volume across every
    user's chat turns), so it rides the operator band like the rest of
    the LLM spend surfaces (runtime settings, learning-verification).

    Returns per-model success rates, total feedback samples, and whether the
    learning router is enabled. When disabled, returns the stats that exist
    (possibly empty) with enabled=false so the dashboard can show an honest
    'Learning Router is off' banner.
    """
    enabled = _learning_router_enabled()
    ema_enabled = _ema_router_enabled()
    
    if not enabled and not ema_enabled:
        return {"enabled": False, "ema_enabled": False, "stats": {"feedback_samples": 0, "model_success_rates": {}, "ema_scores": {}}}

    learning_router = _get_learning_router()
    if learning_router is None:
        return {"enabled": enabled, "ema_enabled": ema_enabled, "stats": {"feedback_samples": 0, "model_success_rates": {}, "ema_scores": {}}}

    try:
        stats = await learning_router.get_routing_statistics(CHAT_ROUTING_TENANT_KEY)
        return {"enabled": enabled, "ema_enabled": ema_enabled, "stats": stats}
    except Exception as e:
        logger.warning(f"Failed to get routing stats: {e}")
        return {"enabled": enabled, "ema_enabled": ema_enabled, "stats": {"error": str(e)}}


def _resolve_artifact_teaching_or_error(
    db: Any, agent_id: Optional[str], output_type: str,
    task_context: Optional[Dict[str, Any]], workspace_id: Optional[str],
) -> Dict[str, Any]:
    if not agent_id:
        return {
            "spec": {}, "sources": [], "revision": "",
            "status": "not_applicable",
            "explanation": "No agent teaching was applicable.",
            "applicability": [], "clarifications": [], "conflicts": [],
        }
    from core.artifact_teaching import resolve_artifact_teaching

    resolution = resolve_artifact_teaching(
        db, str(agent_id), output_type,
        task_context=task_context or {},
        workspace_id=str(workspace_id or "default"),
    )
    if resolution.get("status") in {"needs_context", "conflict"}:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "teaching_context_unresolved",
                "message": resolution.get("explanation"),
                "teaching": resolution,
            },
        )
    return resolution


def _office_draft(
    content: str, kind: str, title: str,
    format_spec: Optional[Dict[str, Any]] = None,
) -> Optional[tuple]:
    """Materialize an office draft (excel table / slide outline / document)
    as a real file under ATOM_OFFICE_DIR and return the typed canvas
    payload ``(canvas_type, content, title)``; None when the kind has no
    office form or creation fails (caller falls back to markdown doc).
    """
    import os
    import uuid as _uuid

    from core.chat_draft_classifier import extract_slide_outline, markdown_table_rows
    from core.office_service import (
        OfficeService,
        _is_synthetic_draft_title,
        _markdown_blocks,
        _validate_office_path,
    )

    ext = {"table": ".xlsx", "slides": ".pptx", "doc": ".docx"}.get(kind)
    if not ext:
        return None

    slug = re.sub(r"[^A-Za-z0-9]+", "-", (title or "draft").strip())[:40].strip("-") or "draft"
    office_dir = os.getenv("ATOM_OFFICE_DIR", os.path.join("data", "office"))
    # ABSOLUTE, office-dir-validated path: the binding is persisted on the
    # Canvas row and later compared against _validate_office_path() output
    # (ensure_canvas_for_file / notify_file_canvases). A CWD-relative binding
    # orphaned the canvas — the same file got a DUPLICATE canvas row and
    # agent edits to the file never reached the canvas the user had open
    # (live incident 2026-09-10, canvas 7f078cea…).
    try:
        file_path = _validate_office_path(
            os.path.join(office_dir, f"chat-{slug}-{_uuid.uuid4().hex[:8]}{ext}")
        )
    except ValueError:
        logger.warning("Office draft creation refused: path outside ATOM_OFFICE_DIR")
        return None

    office = OfficeService()
    try:
        from core.office_service import _extract_sources

        sources = _extract_sources(content)
        if kind == "table":
            rows = markdown_table_rows(content) or []
            if not rows:
                return None
            res = office.excel.create_spreadsheet(
                file_path, rows, format_spec=format_spec)
        elif kind == "slides":
            # A forced PPTX with no `Slide N:` outline must NOT return a
            # binding to a file that was never written (the old loop left
            # res={"success": True} and shipped a nonexistent artifact).
            outline = extract_slide_outline(content)
            if not outline:
                logger.warning("Office draft creation refused: no slide outline")
                return None
            res = office.pptx.create_from_markdown(
                file_path, content, title=title, sources=sources,
                format_spec=format_spec)
        else:  # doc
            res = office.word.create_from_markdown(
                file_path, content, title=title, sources=sources,
                format_spec=format_spec, chat_prose=True)
        if not res.get("success"):
            findings = res.get("teaching_findings") or []
            if any(
                item.get("code") == "prohibited_internal_information"
                for item in findings
            ):
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "prohibited_internal_information",
                        "message": res.get("error"),
                        "findings": findings,
                    },
                )
            logger.warning(f"Office draft creation failed ({kind}): {res.get('error')}")
            return None
    except Exception as e:
        logger.warning(f"Office draft creation failed ({kind}): {e}")
        return None

    if kind == "doc" and _is_synthetic_draft_title(title, content):
        leading_heading = next(
            (payload[1] for block_kind, payload in _markdown_blocks(content, prose=True)
             if block_kind == "heading" and payload[1]),
            "",
        )
        if leading_heading:
            title = leading_heading[:200]

    from core.office_sync_service import OFFICE_COMPONENT_MAP

    _, canvas_type = OFFICE_COMPONENT_MAP[ext]
    # Minimal binding payload — OfficeFileCanvas self-hydrates the
    # structured snapshot (sheets/text/slides) from the office read API.
    return canvas_type, {"office_file": file_path, "file_path": file_path, "format": ext.lstrip(".")}, title


@router.post("/to-canvas")
async def chat_draft_to_canvas(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: _Session = Depends(get_db),
):
    """Expand a chat draft into a co-editable canvas (training surface).

    Supervisor trains the hire by editing the draft ON the canvas; the
    original agent draft stays in the audit trail so the edit-diff is the
    learning signal.
    """
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Body must be JSON")

    content = body.get("content") or ""
    title = (body.get("title") or "Chat draft").strip()[:200]
    session_id = body.get("session_id")
    agent_id = body.get("agent_id")

    if not content.strip():
        raise HTTPException(status_code=400, detail="content is required")

    import uuid as _uuid
    from core.chat_draft_classifier import coerce_email_canvas, select_draft_message, strip_agent_signoff
    from core.models import Canvas, CanvasAudit

    # "Open latest draft" must open the DRAFT, not whatever the agent last
    # said: when the chat's recent assistant messages are supplied
    # newest-first, prefer the most recent one carrying a detectable
    # artifact (email / code / table / titled document).
    selected = select_draft_message(body.get("candidates") or [])
    if selected and selected["content"] != content:
        content = selected["content"]
        # Fallback title from the message head, minus code-fence markers.
        head = re.sub(r"^```[\w+-]*\s*\n?", "", selected["content"].lstrip())
        title = f"Draft — {head[:60]}"

    canvas_id = str(_uuid.uuid4())
    # Email drafts become typed email canvases ({to, subject, body}) so
    # /canvas/{id} renders the composer — To/Subject fields + Send button —
    # instead of a document with the Subject line buried in the body.
    # The owner can override the classifier from the UI: canvas_type forces
    # the app ("auto" keeps the heuristic). Ordered best-match in the UI:
    # document and email lead, specialized apps follow. Email keeps its
    # structured {to, subject, body} mapping; every other app takes the
    # draft as text content (no data lost — worst case it renders as text).
    CHAT_DRAFT_CANVAS_TYPES = {
        "document", "email", "markdown", "code", "sheet", "status_panel",
        "form", "line_chart", "bar_chart", "pie_chart", "terminal",
        "orchestration", "office_word", "office_excel", "office_pptx",
    }
    requested_type = (body.get("canvas_type") or "auto").strip().lower()
    task_context = dict(body.get("task_context") or {})
    office_fallback_warning: Optional[str] = None
    if requested_type and requested_type != "auto" and requested_type not in CHAT_DRAFT_CANVAS_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported canvas_type: {requested_type}",
        )
    if requested_type == "email":
        from core.chat_draft_classifier import extract_email_draft

        canvas_type = "email"
        # coerce → normalize_email_content → markdown-table styling: the
        # draft must open styled on the first try (the composer and the
        # recipient's mail client render raw `|---|` tables as literal
        # pipes — the "fix the table styling" ask this used to need a
        # whole extra agent turn for).
        canvas_content = coerce_email_canvas(
            "email",
            extract_email_draft(content) or {
                "to": "",
                "subject": title,
                "body": content,
            },
        )[1]
        email_teaching = _resolve_artifact_teaching_or_error(
            db, agent_id, "email", task_context,
            getattr(current_user, "workspace_id", None),
        )
        from core.artifact_teaching import apply_email_teaching

        canvas_content, email_findings = apply_email_teaching(
            canvas_content,
            {**(email_teaching.get("spec") or {}),
             "_revision": email_teaching.get("revision") or ""},
        )
        if any(
            item.get("code") == "prohibited_internal_information"
            for item in email_findings
        ):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "prohibited_internal_information",
                    "message": "The draft contains internal-only information.",
                    "findings": email_findings,
                },
            )
        canvas_content["teaching"] = {
            "revision": email_teaching.get("revision"),
            "sources": email_teaching.get("sources") or [],
            "explanation": email_teaching.get("explanation"),
            "applicability": email_teaching.get("applicability") or [],
            "spec": email_teaching.get("spec") or {},
            "status": email_teaching.get("status"),
        }
    elif requested_type in ("office_word", "office_excel", "office_pptx"):
        # Office apps need a REAL generated file. Run the same materializer
        # the auto path uses, with the kind the user picked (word→doc,
        # excel→table, pptx→slides). A draft without the matching shape
        # falls back to a document canvas + a warning instead of a broken
        # office component.
        office_kind = {"office_word": "doc", "office_excel": "table",
                       "office_pptx": "slides"}[requested_type]
        output_type = {"doc": "document", "table": "spreadsheet",
                       "slides": "presentation"}[office_kind]
        teaching = _resolve_artifact_teaching_or_error(
            db, agent_id, output_type, task_context,
            getattr(current_user, "workspace_id", None),
        )
        office = await asyncio.to_thread(
            _office_draft, content, office_kind, title,
            dict(teaching.get("spec") or {}),
        )
        if office:
            canvas_type, canvas_content, title = office
            canvas_content["teaching"] = {
                "revision": teaching.get("revision"),
                "sources": teaching.get("sources") or [],
                "explanation": teaching.get("explanation"),
                "applicability": teaching.get("applicability") or [],
                "spec": teaching.get("spec") or {},
                "status": teaching.get("status"),
            }
        else:
            canvas_type = "document"
            canvas_content = {"content": content}
            office_fallback_warning = (
                f"The draft has no {'table' if office_kind == 'table' else 'slide-outline' if office_kind == 'slides' else 'document'} "
                f"shape for a {requested_type} canvas — opened as a document instead."
            )
    elif requested_type != "auto":
        canvas_type = requested_type
        canvas_content = {"content": content}
    else:
        canvas_type, canvas_content = coerce_email_canvas("document", content)

    # Office drafts become REAL office canvases: excel tables → .xlsx,
    # slide outlines → .pptx, documents → .docx (office_* components bind
    # the file and self-hydrate their structured snapshot). Code drafts
    # open the code editor. Any file-creation failure falls back to the
    # markdown document path — the draft must still open. (Skipped when the
    # owner forced a type — their choice outranks the classifier.)
    if selected and requested_type == "auto" and canvas_type == "document":
        selected_kind = selected["kind"]
        selected_output = {"doc": "document", "table": "spreadsheet",
                           "slides": "presentation"}.get(selected_kind)
        selected_spec = {}
        selected_teaching = {}
        if selected_output:
            selected_teaching = _resolve_artifact_teaching_or_error(
                db, agent_id, selected_output, task_context,
                getattr(current_user, "workspace_id", None),
            )
            selected_spec = dict(selected_teaching.get("spec") or {})
        office = await asyncio.to_thread(
            _office_draft, content, selected_kind, title, selected_spec)
        if office:
            canvas_type, canvas_content, title = office
            if selected_teaching:
                canvas_content["teaching"] = {
                    "revision": selected_teaching.get("revision"),
                    "sources": selected_teaching.get("sources") or [],
                    "explanation": selected_teaching.get("explanation"),
                    "applicability": selected_teaching.get("applicability") or [],
                    "spec": selected_teaching.get("spec") or {},
                    "status": selected_teaching.get("status"),
                }
        elif selected["kind"] == "code":
            canvas_type = "code"
            canvas_content = {"content": content}

    # A selected draft titles by its real artifact: the email's subject, a
    # document's leading heading — not raw markdown fragments.
    if selected:
        if canvas_type == "email":
            title = canvas_content.get("subject") or title
        elif selected["kind"] == "doc" and content.lstrip().startswith(("# ", "## ")):
            title = content.lstrip().splitlines()[0].lstrip("#").strip()[:200] or title
    # Agent-typed sign-offs: replaced by the user's real default when one
    # exists (their Outlook integration's, or a stored override); kept as a
    # starting point when the user has NO default — stripping would leave a
    # bare draft.
    if canvas_type == "email" and isinstance(canvas_content, dict):
        # Signature swap-in is enrichment — a preference-store hiccup must
        # never 500 the draft-open (observed: missing preferences table).
        try:
            from core.canvas_email_service import EmailCanvasService

            default_sig = await EmailCanvasService(db).get_signature(str(current_user.id))
            canvas_content["body"] = strip_agent_signoff(
                canvas_content.get("body") or "",
                # The styled variant counts: a user whose signature exists
                # ONLY as signature_html (the normal mined case) used to
                # read as "no default" here — the agent's plain sign-off
                # stayed in the draft AND the composer appended the styled
                # one, two signatures on the first try.
                default_sig.get("signature_html") or default_sig.get("signature"),
            )
        except Exception as sig_err:
            logger.debug(f"default signature resolution skipped: {sig_err}")
    # SAME-CONVERSATION DEDUP (2026-10-02, the duplicate quote canvases):
    # re-running "make this a canvas" — or a rebuild landing here after a
    # retry — inserted a SIBLING with the identical title, and the panel
    # then held two same-named quote drafts the editor could not tell
    # apart (edits landed on whichever was open; the other went stale).
    # When THIS conversation already created an active canvas of the same
    # type and normalized title, UPDATE that artifact instead of forking
    # it. Conversation-scoped (the create audit's session_id) so distinct
    # conversations keep their own same-titled drafts.
    _existing_canvas = None
    try:
        _norm_title = " ".join(str(title or "").split()).casefold()
        if _norm_title and session_id:
            for _c in (
                db.query(Canvas)
                .filter(
                    Canvas.created_by == current_user.id,
                    Canvas.canvas_type == canvas_type,
                    Canvas.status == "active",
                )
                .order_by(Canvas.updated_at.desc())
                .limit(50)
                .all()
            ):
                if " ".join(
                        str(_c.name or "").split()).casefold() != _norm_title:
                    continue
                _create_row = (
                    db.query(CanvasAudit)
                    .filter(
                        CanvasAudit.canvas_id == _c.id,
                        CanvasAudit.action_type == "create",
                    )
                    .order_by(CanvasAudit.created_at.desc())
                    .first()
                )
                if _create_row is not None and str(
                        _create_row.session_id or "") == str(session_id):
                    _existing_canvas = _c
                    break
    except Exception as _dedup_err:
        logger.debug(f"chat canvas dedup lookup skipped: {_dedup_err}")
        _existing_canvas = None

    if _existing_canvas is not None:
        _existing_canvas.content = canvas_content
        _existing_canvas.name = title
        _existing_canvas.last_edited_by = current_user.id
        _existing_canvas.last_edited_at = datetime.now(timezone.utc)
        db.add(_existing_canvas)
        db.add(CanvasAudit(
            canvas_id=_existing_canvas.id,
            tenant_id=_existing_canvas.tenant_id,
            session_id=session_id,
            agent_id=agent_id,
            canvas_type=canvas_type,
            action_type="update",
            user_id=current_user.id,
            details_json={
                "source": "chat_to_canvas",
                "title": title,
                "content": canvas_content,
                "dedup": "adopted_same_conversation_canvas",
            },
        ))
        db.commit()
        result = {"success": True, "canvas_id": _existing_canvas.id,
                  "url": f"/canvas/{_existing_canvas.id}"}
        if selected and selected.get("message_id") is not None:
            result["selected_message_id"] = selected["message_id"]
        if office_fallback_warning:
            result["warning"] = office_fallback_warning
        return result

    canvas = Canvas(
        id=canvas_id,
        tenant_id=current_user.tenant_id or "default",
        workspace_id=current_user.workspaces[0].id if getattr(current_user, "workspaces", None) else "default",
        created_by=current_user.id,
        name=title,
        canvas_type=canvas_type,
        content=canvas_content,
        status="active",
    )
    db.add(canvas)
    db.commit()

    audit = CanvasAudit(
        canvas_id=canvas_id,
        tenant_id=canvas.tenant_id,
        session_id=session_id,
        agent_id=agent_id,
        canvas_type=canvas_type,
        action_type="create",
        user_id=current_user.id,
        # Convention: canvas readers (tools/canvas_crud_tool.read_canvas) treat
        # the audit trail as the source of truth and extract details.content —
        # writing the body ONLY to the Canvas row made /canvas/{id} render an
        # empty page (details had just source/title).
        details_json={
            "source": "chat_to_canvas",
            "title": title,
            "content": canvas_content,
        },
    )
    db.add(audit)
    db.commit()

    result = {"success": True, "canvas_id": canvas_id, "url": f"/canvas/{canvas_id}"}
    # Which history message actually became the canvas — the UI toasts when
    # selection fell back to an earlier reply instead of the latest one.
    if selected and selected.get("message_id") is not None:
        result["selected_message_id"] = selected["message_id"]
    if office_fallback_warning:
        result["warning"] = office_fallback_warning
    return result
