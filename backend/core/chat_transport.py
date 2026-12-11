"""Keyed transport idempotency for chat turns (work order Step 3).

Stripe-style contract: the client mints one request_id per submitted turn
and reuses it ONLY for network retries of that same turn.

- reserve: first sight inserts an in_progress record transactionally. The
  UNIQUE constraint arbitrates concurrent duplicates to one executor.
- replay: same identity + same payload after completion returns the stored
  finalized response without execution, retrieval, rendering, or duplicate
  history rows.
- conflict: same identity + different payload is rejected (409).
- in_progress: same identity while running returns an explicit
  in-progress result; a second execution never launches.
- crash: a dead turn retains in-progress state rather than risk repeating
  a possibly completed side effect; the client mints a fresh ID next.

Requests without an ID keep the legacy no-dedup behavior.
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

IN_PROGRESS = "in_progress"
COMPLETED = "completed"
#: Terminal, and NOT a success. Set by the boot crash-recovery sweep on the keyed
#: record of an execution it just marked failed. The turn did not complete, and
#: the sweep cannot know whether a side effect landed before the crash, so this
#: state must never be served as a replay and must never re-execute -- it exists
#: so that "already in progress" stops being the answer forever. See
#: `core.execution_recovery._release_crashed_chat_requests`.
CRASHED = "crashed"


def payload_hash(*, message: str, session_id: Optional[str],
                 user_id: str, context: Optional[Dict[str, Any]],
                 agent_id: Optional[str] = None,
                 images: Optional[list] = None) -> str:
    """Hash of the accepted request payload (entire request incl. context)."""
    canonical = json.dumps({
        "message": message or "",
        "session_id": session_id,
        "user_id": user_id or "",
        "context": context or {},
        "agent_id": agent_id,
        "images": images or [],
    }, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def check(db, *, tenant_id: str, user_id: str, session_id: Optional[str],
          request_id: str, digest: str, payload_text: str
          ) -> Tuple[str, Any]:
    """Reserve or resolve a keyed request. Returns (action, record) with
    action in {"execute", "replay", "conflict", "in_progress", "crashed"}."""
    from sqlalchemy.exc import IntegrityError

    from core.models import ChatRequestRecord

    existing = (
        db.query(ChatRequestRecord)
        .filter(
            ChatRequestRecord.tenant_id == tenant_id,
            ChatRequestRecord.user_id == user_id,
            ChatRequestRecord.session_id == (session_id or ""),
            ChatRequestRecord.request_id == request_id,
        )
        .first()
    )
    if existing is not None:
        if existing.state == COMPLETED:
            if (existing.payload_sha256 or "") == digest:
                return "replay", existing
            return "conflict", existing
        if existing.state == CRASHED:
            # Checked before in_progress, and deliberately NOT collapsed into
            # conflict: the payload may be byte-identical, and "this key is
            # spent because that attempt crashed" is a different fact from "this
            # key was used for a different payload". Either way the key is dead,
            # and the caller must mint a new request id.
            return "crashed", existing
        return "in_progress", existing
    record = ChatRequestRecord(
        tenant_id=tenant_id, user_id=user_id,
        session_id=session_id or "", request_id=request_id,
        payload_sha256=digest, request_payload=payload_text[:20000],
        state=IN_PROGRESS,
    )
    db.add(record)
    try:
        db.commit()
    except IntegrityError:
        # Lost the race: a concurrent reserve won. Re-read and resolve.
        try:
            db.rollback()
        except Exception:
            pass
        winner = (
            db.query(ChatRequestRecord)
            .filter(
                ChatRequestRecord.tenant_id == tenant_id,
                ChatRequestRecord.user_id == user_id,
                ChatRequestRecord.session_id == (session_id or ""),
                ChatRequestRecord.request_id == request_id,
            )
            .first()
        )
        if winner is None:
            return "execute", record
        if winner.state == COMPLETED:
            if (winner.payload_sha256 or "") == digest:
                return "replay", winner
            return "conflict", winner
        if winner.state == CRASHED:
            return "crashed", winner
        return "in_progress", winner
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            pass
        logger.warning(f"transport reserve skipped: {exc}")
        return "execute", record
    return "execute", record


def replay_projection(finalized: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The retry contract, bounded on purpose.

    A retry must return the SAME answer, and the answer is the message
    plus the identity it was delivered under. The full response also
    carries ``metadata`` — for a workbook turn that is the entire
    structured result, coverage report and evidence, hundreds of
    kilobytes — which is already durably persisted on the assistant
    message row this record points at. Duplicating it per retry record
    served no purpose and, once a byte-slicing limit was applied to
    protect the column, it truncated the stored JSON mid-string so the
    replay could not be parsed at all: a correct turn answered 500 on
    retry.

    So the pin stores what a retry needs and points at the row that
    holds the rest. Never slice serialized JSON.
    """
    if not isinstance(finalized, dict):
        return {}
    keep = ("success", "message", "session_id", "intent", "confidence",
            "suggested_actions", "requires_confirmation", "next_steps",
            "timestamp", "execution_id", "error_code", "failure_reason",
            "outcome", "model", "provider", "reasoning", "recovery_url",
            "agent_id", "agent_execution_id")
    return {k: finalized[k] for k in keep if k in finalized}


def complete(db, record: Any, *, execution_id: Optional[str] = None,
             assistant_message_id: Optional[str] = None,
             finalized: Optional[Dict[str, Any]] = None) -> None:
    """Persist completion together with the finalized response.

    APPEND-ONLY with respect to the pinned response: a record that is
    already COMPLETED keeps the response it was pinned with. The pin is
    the client's retry contract — same request id must return the same
    bytes — so a later re-finalization of the same message row (which the
    task's delivery ledger records as a NEW delivery event) must never
    overwrite what this request id already promised. History lives in the
    ledger; the pin stays stable.

    Best-effort after delivery; failures are logged, never raised into the
    response.
    """
    try:
        if getattr(record, "state", None) == COMPLETED:
            logger.info(
                "transport completion already pinned for request %s; "
                "leaving the original response in place",
                getattr(record, "request_id", None))
            return
        record.state = COMPLETED
        if execution_id:
            record.execution_id = str(execution_id)
        if assistant_message_id:
            record.assistant_message_id = str(assistant_message_id)
        if finalized is not None:
            # Bounded by CONSTRUCTION (an explicit projection), never by
            # slicing: a byte-sliced JSON document is unparseable, and an
            # unparseable pin turns a correct turn into a 500 on retry.
            record.finalized_response = json.dumps(
                replay_projection(finalized))
        db.commit()
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            pass
        logger.warning(f"transport completion skipped: {exc}")


def stored_response(record: Any) -> Optional[Dict[str, Any]]:
    """The stored finalized payload, or None when absent/unparseable."""
    try:
        payload = json.loads(getattr(record, "finalized_response", None) or "{}")
    except Exception:
        return None
    return payload if isinstance(payload, dict) and payload else None
