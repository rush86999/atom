"""Private, durable schedule change history in the existing AuditLog table.

Only the exact scope and job that own a schedule can record or read its short
history. No scheduler input, recipient, or credential material is stored here.
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)

_HISTORY_LIMIT = 20
_EVENT_TYPES = {
    "created": "workflow_schedule_created",
    "paused": "workflow_schedule_paused",
    "resumed": "workflow_schedule_resumed",
}
_EVENT_ACTIONS = {event_type: action for action, event_type in _EVENT_TYPES.items()}
_DESCRIPTIONS = {
    "created": "Weekly workflow schedule created",
    "paused": "Workflow schedule paused",
    "resumed": "Workflow schedule resumed",
}
_BATCH_SIZE = 50

# A schedule review pointer is a separate AuditLog event. It is deliberately
# not part of _EVENT_TYPES/_EVENT_ACTIONS so the existing history read/write
# paths remain independent of review links.
_REVIEW_LINK_EVENT_TYPE = "workflow_schedule_review_linked"
_REVIEW_LINK_ACTION = "schedule_review_linked"
_REVIEW_LINK_DESCRIPTION = "Weekly workflow schedule linked to confirmed review"
_REVIEW_TRIGGER_FIELDS = ("day_of_week", "hour", "minute", "timezone")


class ScheduleHistoryUnavailable(RuntimeError):
    """Schedule change history cannot be durably written or read."""


class ScheduleReviewUnavailable(RuntimeError):
    """A schedule review pointer cannot be durably written or read."""


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _audit_model():
    from core.models import AuditLog

    return AuditLog


def get_db_session():
    """Resolve the isolated audit session factory at call time."""
    from core.database import get_db_session as factory

    return factory()


def _db_factory(db_factory: Optional[Callable]):
    return db_factory if db_factory is not None else get_db_session


def record_schedule_change(
    *,
    tenant_id: str,
    workspace_id: str,
    actor_id: str,
    workflow_id: str,
    job_id: str,
    action: str,
    db_factory: Optional[Callable] = None,
) -> None:
    """Append one successful schedule change in an isolated audit session."""
    if (action not in _EVENT_TYPES
            or not all(_text(value) for value in (
                tenant_id, workspace_id, actor_id, workflow_id, job_id))):
        raise ScheduleHistoryUnavailable("invalid schedule history change")
    try:
        AuditLog = _audit_model()
        now = datetime.now(timezone.utc)
        values: Dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "event_type": _EVENT_TYPES[action],
            "security_level": "INFO",
            "threat_level": "NONE",
            "user_id": actor_id,
            "tenant_id": tenant_id,
            "workspace_id": workspace_id,
            "resource": job_id,
            "action": action,
            "description": _DESCRIPTIONS[action],
            "success": True,
            "timestamp": now,
            "metadata_json": _json({
                "action": action,
                "at": now.isoformat(),
                "job_id": job_id,
                "workflow_id": workflow_id,
            }),
        }
        with _db_factory(db_factory)() as db:
            try:
                db.add(AuditLog(**values))
                db.commit()
            except Exception:
                try:
                    db.rollback()
                except Exception:
                    pass
                raise
    except ScheduleHistoryUnavailable:
        raise
    except Exception as exc:
        logger.warning("Schedule history write unavailable")
        raise ScheduleHistoryUnavailable("schedule history unavailable") from exc


def _utc_timestamp(value: Any, fallback: Any) -> str:
    candidate = value if value is not None else fallback
    if isinstance(candidate, str):
        try:
            candidate = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ScheduleHistoryUnavailable("schedule history timestamp unreadable") from exc
    if not isinstance(candidate, datetime):
        raise ScheduleHistoryUnavailable("schedule history timestamp missing")
    if candidate.tzinfo is None:
        candidate = candidate.replace(tzinfo=timezone.utc)
    else:
        candidate = candidate.astimezone(timezone.utc)
    return candidate.isoformat()


def list_schedule_history(
    *,
    tenant_id: str,
    workspace_id: str,
    actor_id: str,
    workflow_id: str,
    job_id: str,
    limit: int = _HISTORY_LIMIT,
    db_factory: Optional[Callable] = None,
) -> Dict[str, Any]:
    """Read the newest exact-scope changes for one job, newest first."""
    if (not all(_text(value) for value in (
            tenant_id, workspace_id, actor_id, workflow_id, job_id))
            or type(limit) is not int or limit <= 0):
        raise ScheduleHistoryUnavailable("invalid schedule history scope")
    try:
        AuditLog = _audit_model()
        with _db_factory(db_factory)() as db:
            query = db.query(AuditLog).filter(
                AuditLog.user_id == actor_id,
                AuditLog.tenant_id == tenant_id,
                AuditLog.workspace_id == workspace_id,
                AuditLog.resource == job_id,
                AuditLog.event_type.in_(tuple(_EVENT_ACTIONS)),
                AuditLog.success.is_(True),
            ).order_by(AuditLog.timestamp.desc(), AuditLog.id.desc())
            events = []
            truncated = False
            offset = 0
            while not truncated:
                rows = query.limit(_BATCH_SIZE).offset(offset).all()
                if not rows:
                    break
                offset += len(rows)
                for row in rows:
                    metadata = json.loads(row.metadata_json or "")
                    if not isinstance(metadata, dict):
                        raise ScheduleHistoryUnavailable(
                            "schedule history metadata unreadable")
                    action = _EVENT_ACTIONS.get(row.event_type)
                    if action is None:
                        continue
                    if (metadata.get("workflow_id") != workflow_id
                            or metadata.get("job_id") != job_id
                            or metadata.get("action") != action):
                        continue
                    at = _utc_timestamp(
                        row.timestamp,
                        metadata.get("at"),
                    )
                    if len(events) >= limit:
                        truncated = True
                        break
                    events.append({
                        "action": action,
                        "actor_id": str(row.user_id or ""),
                        "at": at,
                    })
                if len(rows) < _BATCH_SIZE:
                    break
        return {"events": events, "truncated": truncated}
    except ScheduleHistoryUnavailable:
        raise
    except Exception as exc:
        logger.warning("Schedule history read unavailable")
        raise ScheduleHistoryUnavailable("schedule history unavailable") from exc


def _review_trigger(trigger_config: Any) -> Dict[str, Any]:
    from ai.workflow_scheduler import normalize_weekly_trigger_config

    try:
        return normalize_weekly_trigger_config(trigger_config)
    except Exception as exc:
        raise ScheduleReviewUnavailable(
            "invalid schedule review trigger") from exc


def _review_metadata(value: Any) -> Dict[str, Any]:
    try:
        metadata = json.loads(value or "") if isinstance(value, str) else value
    except (TypeError, ValueError) as exc:
        raise ScheduleReviewUnavailable(
            "schedule review metadata unreadable") from exc
    if not isinstance(metadata, dict):
        raise ScheduleReviewUnavailable(
            "schedule review metadata unreadable")
    return metadata


def record_schedule_review_link(
    *,
    tenant_id: str,
    workspace_id: str,
    actor_id: str,
    workflow_id: str,
    job_id: str,
    message_id: str,
    trigger_config: Dict[str, Any],
    db_factory: Optional[Callable] = None,
) -> None:
    """Persist a read-only review-message -> weekly job pointer.

    The pointer is a separate AuditLog event in the same isolated audit
    session used by schedule history. The review message id is the event
    resource so each message has its own newest-pointer stream. Recording an
    identical pointer against the newest pointer for the message is an
    idempotent no-op; no schedule input or job state is touched here.
    """
    if (not all(_text(value) for value in (
            tenant_id, workspace_id, actor_id, workflow_id, job_id,
            message_id))):
        raise ScheduleReviewUnavailable("invalid schedule review link")
    trigger = _review_trigger(trigger_config)
    try:
        AuditLog = _audit_model()
        with _db_factory(db_factory)() as db:
            newest = db.query(AuditLog).filter(
                AuditLog.user_id == actor_id,
                AuditLog.tenant_id == tenant_id,
                AuditLog.workspace_id == workspace_id,
                AuditLog.resource == message_id,
                AuditLog.event_type == _REVIEW_LINK_EVENT_TYPE,
                AuditLog.success.is_(True),
            ).order_by(
                AuditLog.timestamp.desc(), AuditLog.id.desc(),
            ).limit(1).first()
            if newest is not None:
                metadata = _review_metadata(newest.metadata_json)
                if (metadata.get("message_id") == message_id
                        and metadata.get("workflow_id") == workflow_id
                        and metadata.get("job_id") == job_id
                        and metadata.get("action") == _REVIEW_LINK_ACTION
                        and all(
                            metadata.get(field) == trigger[field]
                            for field in _REVIEW_TRIGGER_FIELDS)):
                    return
            now = datetime.now(timezone.utc)
            metadata: Dict[str, Any] = {
                "action": _REVIEW_LINK_ACTION,
                "at": now.isoformat(),
                "job_id": job_id,
                "workflow_id": workflow_id,
                "message_id": message_id,
            }
            metadata.update(trigger)
            values: Dict[str, Any] = {
                "id": str(uuid.uuid4()),
                "event_type": _REVIEW_LINK_EVENT_TYPE,
                "security_level": "INFO",
                "threat_level": "NONE",
                "user_id": actor_id,
                "tenant_id": tenant_id,
                "workspace_id": workspace_id,
                "resource": message_id,
                "action": _REVIEW_LINK_ACTION,
                "description": _REVIEW_LINK_DESCRIPTION,
                "success": True,
                "timestamp": now,
                "metadata_json": _json(metadata),
            }
            try:
                db.add(AuditLog(**values))
                db.commit()
            except Exception:
                try:
                    db.rollback()
                except Exception:
                    pass
                raise
    except ScheduleReviewUnavailable:
        raise
    except Exception as exc:
        logger.warning("Schedule review link write unavailable")
        raise ScheduleReviewUnavailable(
            "schedule review link unavailable") from exc


def get_schedule_review_link(
    *,
    tenant_id: str,
    workspace_id: str,
    actor_id: str,
    message_id: str,
    db_factory: Optional[Callable] = None,
) -> Optional[Dict[str, Any]]:
    """Read the newest exact-scope pointer for one review message."""
    if (not all(_text(value) for value in (
            tenant_id, workspace_id, actor_id, message_id))):
        raise ScheduleReviewUnavailable("invalid schedule review scope")
    try:
        AuditLog = _audit_model()
        with _db_factory(db_factory)() as db:
            row = db.query(AuditLog).filter(
                AuditLog.user_id == actor_id,
                AuditLog.tenant_id == tenant_id,
                AuditLog.workspace_id == workspace_id,
                AuditLog.resource == message_id,
                AuditLog.event_type == _REVIEW_LINK_EVENT_TYPE,
                AuditLog.success.is_(True),
            ).order_by(
                AuditLog.timestamp.desc(), AuditLog.id.desc(),
            ).limit(1).first()
            if row is None:
                return None
            metadata = _review_metadata(row.metadata_json)
            if (metadata.get("message_id") != message_id
                    or metadata.get("action") != _REVIEW_LINK_ACTION):
                raise ScheduleReviewUnavailable(
                    "schedule review pointer unreadable")
            workflow_id = metadata.get("workflow_id")
            job_id = metadata.get("job_id")
            if not _text(workflow_id) or not _text(job_id):
                raise ScheduleReviewUnavailable(
                    "schedule review pointer unreadable")
            trigger = _review_trigger({
                field: metadata.get(field)
                for field in _REVIEW_TRIGGER_FIELDS
            })
            return {
                "workflow_id": workflow_id,
                "job_id": job_id,
                "message_id": message_id,
                "trigger_config": trigger,
                "day_of_week": trigger["day_of_week"],
                "hour": trigger["hour"],
                "minute": trigger["minute"],
                "timezone": trigger["timezone"],
            }
    except ScheduleReviewUnavailable:
        raise
    except Exception as exc:
        logger.warning("Schedule review link read unavailable")
        raise ScheduleReviewUnavailable(
            "schedule review link unavailable") from exc
