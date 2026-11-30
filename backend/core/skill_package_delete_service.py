"""Verified deletion of a Skill Builder package directory.

``POST /api/admin/skills/`` writes a tenant package directory. Before WA-069
there was no way to delete it: ``DELETE /api/skills/{skill_id}`` only deletes
``SkillExecution`` rows whose ``skill_source`` is ``community``, so an
editor-created package was unreachable and stayed consumable by
``agent_evolution_loop`` / ``evolution_engine`` forever.

This service adds the lifecycle's missing half with the repo's durable
operation pattern (one ``AuditLog`` receipt keyed by ``operation_id``, exact
request/target digests, replay) plus filesystem-specific coherence:

* **Quarantine before purge.** The package is renamed with one atomic
  ``os.replace`` to ``{tenant}/.skill-trash/{name}`` — outside ``skills/`` —
  before any recursive delete. A crash mid-``rmtree`` therefore cannot leave a
  half-deleted package that consumers still load, and the finished rename is
  observable by a retry.
* **Two-phase receipt.** The ``AuditLog`` row is committed as ``pending``
  *before* the filesystem effect and finalized after it. A retry with the same
  ``operation_id`` resumes an interrupted operation instead of reporting a
  false ``404`` (effect applied, receipt lost) or repeating a completed one.
* **No atomicity claim across stores.** A ``pending`` receipt with a completed
  effect is finalized on replay; a known partial (source retired, trash purge
  refused) is reported as ``committed_unverified`` with
  ``replay=do_not_repeat``. Nothing here pretends the directory and the row
  share a transaction.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import uuid
from typing import Any, Dict, Optional

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.auth import SECRET_KEY
from core.models import (
    AuditEventType,
    AuditLog,
    SecurityLevel,
    User,
    UserRole,
)
from core.personal_scope import resolve_tenant_id, resolve_workspace_id
from core.security.rbac import role_level
from core.skill_builder_service import (
    SkillBuilderService,
    PUBLICATION_MARKER_NAME,
    SkillPathError,
    normalize_skill_name,
)

logger = logging.getLogger(__name__)

SKILL_PACKAGE_DELETE_SCHEMA = "atom-skill-package-delete-1"
_OPERATION_PREFIX = "skill-package"
_SAFE_OPERATION_RE = re.compile(r"^[A-Za-z0-9:_-]{1,180}$")
_ACTION = "skill_package_deleted"
_RESOURCE_PREFIX = "skill-package:"
_MIN_ROLE = UserRole.WORKSPACE_ADMIN
_RESUMABLE_OUTCOMES = ("pending", "not_applied")


# ---------------------------------------------------------------------------
# Safe envelopes (mirrors core.document_delete_service)
# ---------------------------------------------------------------------------

def _fingerprint(*parts: Any) -> str:
    message = "|".join(
        str(part if part is not None else "") for part in parts)
    return hmac.new(
        str(SECRET_KEY).encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _operation_id(supplied: Optional[str], *, action: str = "delete") -> str:
    supplied = str(supplied or "").strip()
    prefix = f"{_OPERATION_PREFIX}:{action}:"
    candidate = supplied or f"{prefix}{uuid.uuid4().hex}"
    if not candidate.startswith(prefix):
        candidate = f"{prefix}{candidate}"
    if not _SAFE_OPERATION_RE.fullmatch(candidate):
        raise ValueError("operation_id is malformed")
    return candidate


def _refused(
    message: str, *, http_status: int = 422,
    error_code: str = "VALIDATION_ERROR", field: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "status": "refused",
        "error": message,
        "error_code": error_code,
        "field": field,
        "http_status": int(http_status),
        "verification": {"status": "not_attempted", "effect": "none"},
    }


def _not_applied(message: str) -> Dict[str, Any]:
    return {
        "status": "not_applied",
        "error": message,
        "error_code": "SKILL_PACKAGE_DELETE_NOT_APPLIED",
        "http_status": 409,
        "verification": {
            "status": "refused",
            "effect": "none",
            "replay": "safe_after_refresh",
        },
    }


def _conflict(
    message: str, *, code: str = "OPERATION_CONFLICT",
) -> Dict[str, Any]:
    return {
        "status": "conflict",
        "error": message,
        "error_code": code,
        "http_status": 409,
        "verification": {"status": "refuted", "effect": "none"},
    }


def _committed_unverified(
    operation_id: str, audit_state: Dict[str, Any], *, target_id: str,
    effect: str, data: Optional[Dict[str, Any]] = None,
    message: Optional[str] = None,
    verification_status: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "status": "committed_unverified",
        "data": data,
        "message": message or (
            "The skill package deletion committed but its complete effect "
            "could not be verified. Reconcile the original operation; do not "
            "repeat it."),
        "operation_id": operation_id,
        "audit_id": audit_state.get("audit_id"),
        "target_id": target_id,
        "verification": {
            "status": (
                verification_status
                or audit_state.get("status", "unavailable")),
            "audit_status": audit_state.get("status", "unavailable"),
            "effect": effect,
            "replay": "do_not_repeat",
            "audit_id": audit_state.get("audit_id"),
        },
    }


def _effect_unknown(
    operation_id: str, target_id: str,
    data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "status": "effect_unknown",
        "data": data,
        "message": (
            "The skill package deletion may have committed, but confirmation "
            "was lost. Reconcile the original operation; do not repeat it "
            "blindly."),
        "operation_id": operation_id,
        "audit_id": None,
        "target_id": target_id,
        "verification": {
            "status": "unavailable",
            "effect": "unknown",
            "replay": "do_not_repeat",
            "error": "COMMIT_OUTCOME_UNKNOWN",
        },
    }


def _no_change(
    operation_id: str, *, target_id: str, data: Dict[str, Any],
    message: str,
) -> Dict[str, Any]:
    return {
        "status": "no_change",
        "data": data,
        "message": message,
        "operation_id": operation_id,
        "audit_id": None,
        "target_id": target_id,
        "verification": {"status": "no_change", "effect": "none"},
    }


def _with_receipt(
    data: Dict[str, Any], *, operation_id: str, audit_id: Optional[str],
    verification_status: str = "verified",
    effect: str = "committed",
    replay: Optional[str] = None,
) -> Dict[str, Any]:
    result = dict(data)
    verification = {
        "status": verification_status,
        "effect": effect,
        "audit_id": audit_id,
    }
    if replay:
        verification["replay"] = replay
    result["verification"] = verification
    result["operation_id"] = operation_id
    result["audit_id"] = audit_id
    return result


# ---------------------------------------------------------------------------
# Sessions / identity
# ---------------------------------------------------------------------------

def _fresh_session(db: Session) -> Session:
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=db.get_bind())()


def _actor_refusal(actor: Dict[str, Any]) -> Dict[str, Any]:
    return _refused(
        str(actor.get("message")
            or "workspace_admin authority is required"),
        http_status=int(actor.get("http_status") or 403),
        error_code=str(actor.get("error_code") or "AUTHORITY_REQUIRED"),
    )


def _resolve_actor(db: Session, actor: Any, *, action: str = "delete") -> Dict[str, Any]:
    """Resolve the authoritative User row before any effect.

    The request-entry ``User`` is a snapshot. A concurrent deactivation,
    demotion or tenant reassignment must not let a package be deleted under
    stale authority, and the tenant the deletion is scoped to must come from
    the stored row — never from the request body or path.
    """
    actor_id = str(getattr(actor, "id", "") or "")
    if not actor_id:
        return {
            "ok": False, "http_status": 401,
            "error_code": "UNAUTHENTICATED",
            "message": "Authentication required",
        }
    try:
        with _fresh_session(db) as fresh:
            row = fresh.query(User).filter(User.id == actor_id).first()
            if row is None:
                return {
                    "ok": False, "http_status": 401,
                    "error_code": "UNAUTHENTICATED",
                    "message": "Authentication required",
                }
            if not bool(row.is_active) or str(row.status or "") != "active":
                return {
                    "ok": False, "http_status": 403,
                    "error_code": "ACCOUNT_INACTIVE",
                    "message": (
                        "This account is not active; refresh and sign in "
                        "again"),
                }
            if role_level(row.role) < role_level(_MIN_ROLE):
                return {
                    "ok": False, "http_status": 403,
                    "error_code": "AUTHORITY_REQUIRED",
                    "message": (
                        f"workspace_admin+ authority is required to {action} a "
                        "skill package"),
                }
            return {
                "ok": True,
                "id": actor_id,
                "email": str(row.email or ""),
                "role": str(row.role or ""),
                "status": str(row.status or ""),
                "is_active": bool(row.is_active),
                "tenant_id": str(resolve_tenant_id(row)),
                "workspace_id": str(resolve_workspace_id(row)),
                "raw_tenant_id": row.tenant_id,
                "raw_workspace_id": row.workspace_id,
            }
    except Exception as exc:  # noqa: BLE001 — unreadable authority fails closed
        logger.warning(
            "skill-package authority read failed: actor=%s error_class=%s",
            actor_id, type(exc).__name__)
        return {
            "ok": False, "http_status": 503,
            "error_code": "AUTHORITY_UNAVAILABLE",
            "message": "Authorization could not be confirmed; retry",
        }


def _exact(column, value: Any):
    if value is None:
        return column.is_(None)
    return column == value


def _claim_actor(db: Session, actor: Dict[str, Any], *, bind_workspace: bool = False) -> bool:
    """Bind the frozen principal in the intent transaction."""
    result = db.execute(
        update(User)
        .where(
            User.id == actor["id"],
            User.is_active.is_(True),
            User.status == actor["status"],
            User.role == actor["role"],
            _exact(User.tenant_id, actor["raw_tenant_id"]),
            _exact(User.workspace_id, actor["raw_workspace_id"]) if bind_workspace else True,
        )
        .values(updated_at=User.updated_at)
    )
    return result.rowcount == 1


def _expected(
    *, operation_id: str, actor: Dict[str, Any], package: str,
) -> Dict[str, Any]:
    tenant_id = actor["tenant_id"]
    workspace_id = actor["workspace_id"]
    return {
        "operation_id": operation_id,
        "schema": SKILL_PACKAGE_DELETE_SCHEMA,
        "action": _ACTION,
        "event_type": AuditEventType.DELETE.value,
        "actor_id": actor["id"],
        "actor_email": actor["email"],
        "actor_role": actor["role"],
        "tenant_id": tenant_id,
        "workspace_id": workspace_id,
        "package": package,
        "target_digest": _fingerprint(
            "skill-package-target", tenant_id, package),
        "request_digest": _fingerprint(
            "skill-package-delete-request", tenant_id, package),
        "resource": f"{_RESOURCE_PREFIX}{tenant_id}:{package}",
    }


# ---------------------------------------------------------------------------
# Receipt
# ---------------------------------------------------------------------------

def _data(
    *, package: str, outcome: str, pre_files: int,
    package_effect: str, trash_effect: str,
) -> Dict[str, Any]:
    return {
        "skill_id": package,
        "name": package,
        "deleted": package_effect in ("retired", "absent"),
        "outcome": outcome,
        "effects": {
            "package": package_effect,
            "quarantine": trash_effect,
            "pre_files": int(pre_files),
        },
    }


def _audit_metadata(
    expected: Dict[str, Any], *, outcome: str, pre_files: int,
    package_effect: str, trash_effect: str,
) -> Dict[str, Any]:
    return {
        "schema": expected["schema"],
        "operation_id": expected["operation_id"],
        "action": expected["action"],
        "event_type": expected["event_type"],
        "actor_id": expected["actor_id"],
        "actor_email": expected["actor_email"],
        "actor_role": expected["actor_role"],
        "tenant_id": expected["tenant_id"],
        "workspace_id": expected["workspace_id"],
        "package": expected["package"],
        "target_digest": expected["target_digest"],
        "request_digest": expected["request_digest"],
        "outcome": outcome,
        "pre_files": int(pre_files),
        "package_effect": package_effect,
        "quarantine_effect": trash_effect,
    }


def _apply_receipt(
    row: AuditLog, expected: Dict[str, Any], *, outcome: str,
    pre_files: int, package_effect: str, trash_effect: str,
) -> None:
    row.event_type = expected["event_type"]
    row.security_level = SecurityLevel.HIGH.value
    row.threat_level = "none"
    row.user_id = expected["actor_id"] or None
    row.user_email = expected["actor_email"] or None
    row.tenant_id = expected["tenant_id"] or None
    row.workspace_id = expected["workspace_id"] or None
    row.resource = expected["resource"]
    row.action = expected["action"]
    row.description = f"Skill package deletion ({outcome})"
    row.metadata_json = json.dumps(
        _audit_metadata(
            expected, outcome=outcome, pre_files=pre_files,
            package_effect=package_effect, trash_effect=trash_effect),
        sort_keys=True)
    row.success = outcome == "verified"
    row.error_message = None if row.success else f"outcome={outcome}"


def _verify_audit(
    db: Session, expected: Dict[str, Any], outcome: str,
) -> Dict[str, Any]:
    audit_id = expected["operation_id"]
    try:
        with _fresh_session(db) as fresh:
            row = fresh.query(AuditLog).filter(
                AuditLog.id == audit_id).first()
            if row is None:
                return {"status": "unavailable", "audit_id": audit_id}
            if str(row.event_type or "") != expected["event_type"]:
                return {"status": "refuted", "audit_id": audit_id}
            if str(row.action or "") != expected["action"]:
                return {"status": "refuted", "audit_id": audit_id}
            if str(row.user_id or "") != expected["actor_id"]:
                return {"status": "refuted", "audit_id": audit_id}
            if str(row.tenant_id or "") != expected["tenant_id"]:
                return {"status": "refuted", "audit_id": audit_id}
            if str(row.workspace_id or "") != expected["workspace_id"]:
                return {"status": "refuted", "audit_id": audit_id}
            if str(row.resource or "") != expected["resource"]:
                return {"status": "refuted", "audit_id": audit_id}
            if bool(row.success) != (outcome == "verified"):
                return {"status": "refuted", "audit_id": audit_id}
            if str(row.security_level or "") != SecurityLevel.HIGH.value:
                return {"status": "refuted", "audit_id": audit_id}
            try:
                metadata = json.loads(row.metadata_json or "{}")
            except (TypeError, ValueError):
                return {"status": "unavailable", "audit_id": audit_id}
            if not isinstance(metadata, dict):
                return {"status": "unavailable", "audit_id": audit_id}
            for key in (
                "schema", "operation_id", "action", "event_type",
                "actor_id", "tenant_id", "workspace_id", "package",
                "target_digest", "request_digest",
            ):
                if key not in metadata:
                    return {"status": "unavailable", "audit_id": audit_id}
                if not isinstance(metadata[key], str):
                    return {"status": "refuted", "audit_id": audit_id}
                if metadata[key] != expected[key]:
                    return {"status": "refuted", "audit_id": audit_id}
            if metadata.get("outcome") != outcome:
                return {"status": "refuted", "audit_id": audit_id}
            if not isinstance(metadata.get("pre_files"), int):
                return {"status": "refuted", "audit_id": audit_id}
            return {"status": "verified", "audit_id": audit_id}
    except Exception as exc:  # noqa: BLE001 — unreadable is not verified
        logger.warning(
            "skill-package receipt read-back failed: operation_id=%s "
            "error_class=%s", audit_id, type(exc).__name__)
        return {"status": "unavailable", "audit_id": audit_id}


def _prior_receipt(db: Session, expected: Dict[str, Any]) -> bool:
    """A verified earlier receipt for the same tenant package, if any."""
    try:
        with _fresh_session(db) as fresh:
            row = fresh.query(AuditLog).filter(
                AuditLog.action == _ACTION,
                AuditLog.resource == expected["resource"],
            ).first()
            if row is None:
                return False
            try:
                metadata = json.loads(row.metadata_json or "{}")
            except (TypeError, ValueError):
                return False
            return (
                isinstance(metadata, dict)
                and metadata.get("outcome") == "verified"
                and bool(row.success)
            )
    except Exception as exc:  # noqa: BLE001 — absence of proof means 404
        logger.warning(
            "skill-package prior receipt lookup failed: error_class=%s",
            type(exc).__name__)
        return False


# ---------------------------------------------------------------------------
# Filesystem effect
# ---------------------------------------------------------------------------

def _retire(source: Any, trash: Any) -> str:
    """Atomically move the package out of the consumable tree."""
    try:
        trash.parent.mkdir(parents=True, exist_ok=True)
        if not trash.resolve().is_relative_to(trash.parent.resolve()):
            return "unsafe"
        os.replace(source, trash)
        return "retired"
    except FileNotFoundError:
        return "absent"
    except OSError as exc:
        logger.warning(
            "skill-package quarantine rename failed: error_class=%s",
            type(exc).__name__)
        return "failed"


def _purge(trash: Any) -> str:
    try:
        if trash.is_symlink():
            return "unsafe"
        if not trash.exists():
            return "absent"
        shutil.rmtree(trash)
        return "deleted"
    except FileNotFoundError:
        return "absent"
    except OSError as exc:
        logger.warning(
            "skill-package quarantine purge failed: error_class=%s",
            type(exc).__name__)
        return "delete_failed"


def _inspect(builder: SkillBuilderService, expected: Dict[str, Any]) -> Dict[str, Any]:
    return builder.skill_package_state(
        expected["tenant_id"], expected["package"])


# ---------------------------------------------------------------------------
# Replay / finalize
# ---------------------------------------------------------------------------

def _replay(
    db: Session, expected: Dict[str, Any], builder: SkillBuilderService,
) -> Optional[Dict[str, Any]]:
    """Reconcile an existing receipt for this ``operation_id``.

    Returns a terminal envelope, a resumable marker (``_resume``) or ``None``
    when the operation id is unused.
    """
    operation_id = expected["operation_id"]
    try:
        with _fresh_session(db) as fresh:
            row = fresh.query(AuditLog).filter(
                AuditLog.id == operation_id).first()
            if row is None:
                return None
            try:
                metadata = json.loads(row.metadata_json or "{}")
            except (TypeError, ValueError):
                metadata = None
            if not isinstance(metadata, dict):
                return _committed_unverified(
                    operation_id,
                    {"status": "unavailable", "audit_id": None},
                    target_id=expected["target_digest"], effect="unknown")
            for key in (
                "schema", "action", "event_type", "tenant_id",
                "workspace_id", "package", "target_digest",
                "request_digest", "actor_id",
            ):
                if metadata.get(key) != expected[key]:
                    return _conflict(
                        "operation_id is bound to a different skill-package "
                        "deletion request")
            outcome = str(metadata.get("outcome") or "")
            package_effect = str(metadata.get("package_effect") or "")
            trash_effect = str(metadata.get("quarantine_effect") or "")
            pre_files = int(metadata.get("pre_files") or 0)
    except Exception as exc:  # noqa: BLE001 — unreadable is not verified
        logger.warning(
            "skill-package replay read failed: operation_id=%s "
            "error_class=%s", operation_id, type(exc).__name__)
        return _committed_unverified(
            operation_id, {"status": "unavailable", "audit_id": None},
            target_id=expected["target_digest"], effect="unknown")

    try:
        state = _inspect(builder, expected)
    except SkillPathError:
        return _committed_unverified(
            operation_id, {"status": "unavailable", "audit_id": None},
            target_id=expected["target_digest"], effect="unknown")

    if outcome in _RESUMABLE_OUTCOMES:
        return {
            "_resume": True,
            "_row": row,
            "_pre_files": pre_files,
            "_package_effect": package_effect,
            "_trash_effect": trash_effect,
            "_state": state,
        }

    audit_state = _verify_audit(db, expected, outcome)
    source_absent = state["package_state"] == "absent"
    trash_absent = state["trash_state"] == "absent"
    if outcome == "verified" and audit_state["status"] == "verified":
        if source_absent and trash_absent:
            return {
                "status": "already_applied",
                "data": _with_receipt(
                    _data(
                        package=expected["package"], outcome="verified",
                        pre_files=pre_files,
                        package_effect=package_effect or "retired",
                        trash_effect=trash_effect or "deleted"),
                    operation_id=operation_id,
                    audit_id=operation_id,
                    verification_status="already_applied",
                    replay="do_not_repeat"),
                "message": (
                    "This skill package deletion was already applied; the "
                    "original receipt was returned without another deletion."),
                "operation_id": operation_id,
                "audit_id": operation_id,
                "target_id": expected["target_digest"],
            }
        portal = "package" if not source_absent else "quarantine"
        return _committed_unverified(
            operation_id, audit_state,
            target_id=expected["target_digest"],
            effect="partial" if source_absent else "unknown",
            data=_data(
                package=expected["package"], outcome="committed_unverified",
                pre_files=pre_files, package_effect=package_effect,
                trash_effect=trash_effect),
            message=(
                f"The receipt is verified but the {portal} still exists "
                "on disk; reconcile without repeating the deletion."))

    # Anything else already carried a do_not_repeat instruction.
    effect = (
        "committed" if source_absent and trash_absent
        else "partial" if source_absent else "unknown")
    return _committed_unverified(
        operation_id, audit_state,
        target_id=expected["target_digest"], effect=effect,
        data=_data(
            package=expected["package"], outcome=outcome or "unknown",
            pre_files=pre_files, package_effect=package_effect,
            trash_effect=trash_effect),
        verification_status=(
            "committed_unverified" if effect == "partial"
            else audit_state.get("status", "unavailable")))


def _finalize(
    db: Session, expected: Dict[str, Any], row: AuditLog, *,
    outcome: str, pre_files: int, package_effect: str, trash_effect: str,
) -> Dict[str, Any]:
    operation_id = expected["operation_id"]
    try:
        # ``row`` may be *detached*: a resumed operation loads the pending
        # receipt through a short-lived session, while this session still
        # holds the instance committed by the interrupted attempt. Re-attach
        # by primary key so the receipt is updated in place instead of
        # raising "another instance with key ... is already present".
        target = db.get(AuditLog, row.id) if row.id else None
        if target is None:
            target = row
        _apply_receipt(
            target, expected, outcome=outcome, pre_files=pre_files,
            package_effect=package_effect, trash_effect=trash_effect)
        db.add(target)
        db.commit()
    except Exception as exc:  # noqa: BLE001 — commit outcome unknown
        db.rollback()
        logger.error(
            "skill-package receipt finalize failed: operation_id=%s "
            "error_class=%s", operation_id, type(exc).__name__)
        return _effect_unknown(
            operation_id, expected["target_digest"],
            data=_data(
                package=expected["package"], outcome="effect_unknown",
                pre_files=pre_files, package_effect=package_effect,
                trash_effect=trash_effect))

    audit_state = _verify_audit(db, expected, outcome)
    data = _data(
        package=expected["package"], outcome=outcome,
        pre_files=pre_files, package_effect=package_effect,
        trash_effect=trash_effect)
    if outcome == "verified" and audit_state["status"] == "verified":
        return {
            "status": "verified",
            "data": _with_receipt(
                data, operation_id=operation_id, audit_id=operation_id),
            "message": (
                f"Skill package '{expected['package']}' deletion verified: "
                "the published directory and its quarantine are gone."),
            "operation_id": operation_id,
            "audit_id": operation_id,
            "target_id": expected["target_digest"],
        }
    if outcome == "not_applied":
        return {
            "status": "not_applied",
            "data": data,
            "error": (
                "The skill package could not be moved out of the skills "
                "directory; no deletion was applied"),
            "error_code": "SKILL_PACKAGE_DELETE_NOT_APPLIED",
            "http_status": 409,
            "operation_id": operation_id,
            "audit_id": operation_id,
            "target_id": expected["target_digest"],
            "verification": {
                "status": "refused",
                "effect": "none",
                "replay": "safe_same_operation",
                "audit_status": audit_state["status"],
                "audit_id": operation_id,
            },
        }
    return _committed_unverified(
        operation_id, audit_state,
        target_id=expected["target_digest"],
        effect="partial" if package_effect in ("retired", "absent")
        else "unknown",
        data=data,
        verification_status="committed_unverified",
        message=(
            "The skill package is no longer consumable, but its quarantine "
            "could not be removed. Reconcile without repeating the deletion; "
            "a later delete of the same package name finishes the cleanup."))


# ---------------------------------------------------------------------------
# Public operation
# ---------------------------------------------------------------------------

def delete_skill_package_verified(
    db: Session, *, actor: Any, name: str,
    operation_id: Optional[str] = None,
    builder: Optional[SkillBuilderService] = None,
) -> Dict[str, Any]:
    """Delete one tenant package from the skills root with a receipt.

    Outcomes: ``verified``, ``already_applied`` (same-operation replay),
    ``no_change`` (absent, covered by an earlier verified receipt),
    ``committed_unverified`` (known partial), ``effect_unknown``
    (confirmation lost), ``not_applied`` (rename refused), ``conflict``
    (operation id reused for different material) and ``refused``
    (unknown/foreign/unsafe/malformed).
    """
    raw_name = str(name or "").strip()
    if not raw_name:
        return _refused("skill name must be non-empty", field="skill_id")
    package = normalize_skill_name(raw_name)
    if not package:
        return _refused(
            "skill name has no addressable characters", field="skill_id")

    snapshot = _resolve_actor(db, actor)
    if not snapshot.get("ok"):
        return _actor_refusal(snapshot)
    try:
        operation_id = _operation_id(operation_id)
    except ValueError as exc:
        return _refused(str(exc), field="operation_id")

    builder = builder or SkillBuilderService()
    expected = _expected(
        operation_id=operation_id, actor=snapshot, package=package)

    replay = _replay(db, expected, builder)
    if replay is not None and not replay.get("_resume"):
        return replay
    intent_row: Optional[AuditLog] = replay.get("_row") if replay else None
    pre_files = int(replay.get("_pre_files") or 0) if replay else 0

    try:
        state = _inspect(builder, expected)
    except SkillPathError as exc:
        return _refused(
            f"Refusing unsafe skill package path: {exc}",
            http_status=400, error_code="UNSAFE_SKILL_PATH")
    if state["package_state"] == "unsafe" or state["trash_state"] == "unsafe":
        return _refused(
            "Refusing to delete a skill path that is a symlink or a "
            "non-directory file",
            http_status=409, error_code="UNSAFE_SKILL_PATH")
    if state["package_state"] == "present" and state["trash_state"] == "absent":
        pre_files = state["file_count"]

    # Nothing published and nothing quarantined.
    if state["package_state"] == "absent" and state["trash_state"] == "absent":
        if intent_row is not None:
            # Interrupted between the filesystem effect and the finalize.
            return _finalize(
                db, expected, intent_row, outcome="verified",
                pre_files=pre_files,
                package_effect="retired", trash_effect="deleted")
        if _prior_receipt(db, expected):
            return _no_change(
                operation_id, target_id=expected["target_digest"],
                data=_data(
                    package=package, outcome="no_change",
                    pre_files=0, package_effect="absent",
                    trash_effect="absent"),
                message=(
                    f"Skill package '{package}' is already absent; an earlier "
                    "deletion receipt was found and no new receipt was "
                    "created."))
        return _refused(
            f"Skill package not found: {package}",
            http_status=404, error_code="NOT_FOUND")

    # From here the operation intends an effect. Commit the intent first so an
    # interrupt is recoverable by the same operation id.
    if intent_row is None:
        row = AuditLog(
            id=operation_id,
            event_type=expected["event_type"],
            security_level=SecurityLevel.HIGH.value,
            threat_level="none",
            user_id=expected["actor_id"] or None,
            user_email=expected["actor_email"] or None,
            tenant_id=expected["tenant_id"] or None,
            workspace_id=expected["workspace_id"] or None,
            resource=expected["resource"],
            action=expected["action"],
            description="Skill package deletion (pending)",
            metadata_json=json.dumps(
                _audit_metadata(
                    expected, outcome="pending", pre_files=pre_files,
                    package_effect="pending", trash_effect="pending"),
                sort_keys=True),
            success=False,
            error_message="outcome=pending",
        )
        try:
            if not _claim_actor(db, snapshot):
                db.rollback()
                return _conflict(
                    "deleting authority changed; refresh and retry",
                    code="AUTHORITY_CHANGED")
            db.add(row)
            db.commit()
        except IntegrityError:
            db.rollback()
            replay = _replay(db, expected, builder)
            if replay is not None and not replay.get("_resume"):
                return replay
            return _conflict(
                "operation_id was claimed concurrently; refresh and retry")
        except Exception as exc:  # noqa: BLE001 — no effect has happened yet
            db.rollback()
            logger.error(
                "skill-package intent commit failed: operation_id=%s "
                "error_class=%s", operation_id, type(exc).__name__)
            return _not_applied(
                "The skill package deletion could not be recorded; nothing "
                "was deleted")
        intent_row = row

    trash_effect = "absent"
    if state["trash_state"] == "present":
        # A stale quarantine is already logically deleted; clearing it before
        # the rename keeps the package name reusable.
        trash_effect = _purge(state["trash"])
        if trash_effect not in ("deleted", "absent"):
            return _finalize(
                db, expected, intent_row, outcome="not_applied",
                pre_files=pre_files, package_effect="present",
                trash_effect=trash_effect)

    package_effect = "absent"
    if state["package_state"] == "present":
        package_effect = _retire(state["package"], state["trash"])
        if package_effect not in ("retired", "absent"):
            return _finalize(
                db, expected, intent_row, outcome="not_applied",
                pre_files=pre_files, package_effect="present",
                trash_effect=trash_effect)
        if package_effect == "retired":
            trash_effect = _purge(state["trash"])

    try:
        after = _inspect(builder, expected)
        source_absent = after["package_state"] == "absent"
        trash_absent = after["trash_state"] == "absent"
    except SkillPathError:
        source_absent = False
        trash_absent = False

    if source_absent and trash_absent:
        outcome = "verified"
    elif source_absent:
        outcome = "committed_unverified"
    else:
        outcome = "not_applied"

    return _finalize(
        db, expected, intent_row, outcome=outcome, pre_files=pre_files,
        package_effect=package_effect, trash_effect=trash_effect)


# Creation shares the existing package authority, ledger and builder lifecycle.
# SQL and filesystem remain separate stores; no cross-store atomicity is claimed.
_CREATE_SCHEMA = "atom-skill-package-create-1"
_PUBLICATION_MARKER = PUBLICATION_MARKER_NAME


def _creation_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _creation_seal(value):
    return _fingerprint("skill-package-create-proof", _creation_json(
        {key: item for key, item in value.items() if key != "seal"}))


def _creation_files(path):
    """Exact flat package bytes; links, directories and extra files refute it."""
    from pathlib import Path
    import stat
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        raise ValueError("Package is not a plain directory")
    files = {}
    for child in path.iterdir():
        if child.name == _PUBLICATION_MARKER:
            continue
        if not stat.S_ISREG(child.lstat().st_mode):
            raise ValueError("Package contains a non-regular file")
        files[child.name] = hashlib.sha256(child.read_bytes()).hexdigest()
    return _fingerprint("skill-package-create-files", _creation_json(files))


def _creation_owned(builder, expected):
    """A copied same-name package is not the original publication generation."""
    path = builder.package_dir(expected["tenant_id"], expected["package"])
    try:
        marker = path / _PUBLICATION_MARKER
        if path.is_symlink() or marker.is_symlink():
            return None
        proof = json.loads(marker.read_text(encoding="utf-8"))
        if not isinstance(proof, dict) or not hmac.compare_digest(
                str(proof.get("seal") or ""), _creation_seal(proof)):
            return None
        observed = path.stat()
        if (proof.get("operation_id") != expected["operation_id"]
                or proof.get("request_digest") != expected["request_digest"]
                or proof.get("target_digest") != expected["target_digest"]
                or proof.get("device") != observed.st_dev
                or proof.get("inode") != observed.st_ino
                or proof.get("content_digest") != _creation_files(path)):
            return None
        return proof
    except (OSError, ValueError, TypeError):
        return None


def _creation_result(expected, status, *, effect, error=None, http_status=503, data=None):
    audit_id = expected["operation_id"] if effect != "none" else None
    return {
        "status": status, "operation_id": expected["operation_id"],
        "audit_id": audit_id, "target_id": expected["target_digest"],
        "http_status": http_status, "error_code": error,
        "message": "Skill package creation " + status.replace("_", " "),
        "data": data,
        "verification": {"status": status, "effect": effect,
                         "replay": "do_not_repeat", "audit_id": audit_id},
    }


def _creation_record(expected, outcome, proof=None):
    record = {"expected": expected, "outcome": outcome, "publication": proof}
    record["seal"] = _creation_seal(record)
    return _creation_json(record)


def _creation_read_receipt(db, expected):
    """Read exact signed intent and original actor/scope, without caller writes."""
    with _fresh_session(db) as fresh:
        row = fresh.get(AuditLog, expected["operation_id"])
        if row is None:
            return None
        try:
            record = json.loads(row.metadata_json or "")
            valid = (isinstance(record, dict)
                     and hmac.compare_digest(str(record.get("seal") or ""), _creation_seal(record))
                     and row.action == "skill_package_created"
                     and row.event_type == AuditEventType.CREATE.value
                     and row.user_id == expected["actor"]["id"]
                     and row.user_email == expected["actor"]["email"]
                     and row.threat_level == "none"
                     and row.tenant_id == expected["tenant_id"]
                     and row.workspace_id == expected["workspace_id"]
                     and row.resource == expected["resource"]
                     and row.security_level == SecurityLevel.HIGH.value
                     and bool(row.success) == (record.get("outcome") == "verified"))
            return {"valid": valid, "record": record, "raw": row.metadata_json}
        except (TypeError, ValueError):
            return {"valid": False}


def _creation_conditions(expected, raw):
    return (
        AuditLog.id == expected["operation_id"], AuditLog.metadata_json == raw,
        AuditLog.action == "skill_package_created", AuditLog.event_type == AuditEventType.CREATE.value,
        AuditLog.user_id == expected["actor"]["id"], AuditLog.user_email == expected["actor"]["email"], AuditLog.tenant_id == expected["tenant_id"],
        AuditLog.workspace_id == expected["workspace_id"], AuditLog.resource == expected["resource"],
        AuditLog.security_level == SecurityLevel.HIGH.value, AuditLog.threat_level == "none",
        AuditLog.success.is_(False),
    )


def _creation_authority_matches(current, original):
    return current.get("ok") is True and all(current.get(key) == original.get(key) for key in (
        "id", "role", "status", "is_active", "tenant_id", "workspace_id", "raw_tenant_id", "raw_workspace_id"))


def _creation_success(expected, builder, status):
    data = {"success": True, "name": expected["package"],
            "requested_name": expected.get("requested_name", expected["package"]),
            "actor_id": expected["actor"]["id"],
            "path": str(builder.package_dir(expected["tenant_id"], expected["package"])),
            "scripts": expected.get("script_names", []),
            "message": "Original skill package creation verified"}
    result = _creation_result(expected, status, effect="committed", http_status=200, data=data)
    data.update(operation_id=expected["operation_id"], audit_id=expected["operation_id"], verification=result["verification"])
    return result


def _creation_confirm(db, expected, builder, proof):
    from types import SimpleNamespace
    try:
        receipt = _creation_read_receipt(db, expected)
        current = _creation_owned(builder, expected)
        authority = _resolve_actor(db, SimpleNamespace(id=expected["actor"]["id"]), action="create")
        return bool(receipt and receipt["valid"] and current == proof
                    and receipt["record"].get("outcome") == "verified"
                    and receipt["record"].get("expected") == expected
                    and receipt["record"].get("publication") == proof
                    and _creation_authority_matches(authority, expected["actor"]))
    except Exception as exc:
        logger.warning("skill package creation readback failed: error_class=%s", type(exc).__name__)
        return False


def _creation_discard_unpublished(db, expected, raw):
    """Remove only this intent after a proven failure before rename was entered."""
    from sqlalchemy import delete
    try:
        with _fresh_session(db) as owned:
            count = owned.execute(delete(AuditLog).where(*_creation_conditions(expected, raw)),
                execution_options={"synchronize_session": False}).rowcount
            if count != 1:
                return False
            owned.commit()
        with _fresh_session(db) as fresh:
            return fresh.get(AuditLog, expected["operation_id"]) is None
    except Exception as exc:
        logger.warning("skill package unpublished intent reconciliation failed: error_class=%s", type(exc).__name__)
        return False


def _creation_finish(db, expected, old_record, proof, builder):
    """Finalize only this exact intent; preserve a peer's receipt and package."""
    try:
        with _fresh_session(db) as owned:
            if not _claim_actor(owned, expected["actor"], bind_workspace=True):
                return _creation_result(expected, "committed_unverified", effect="committed", error="AUTHORITY_CHANGED")
            count = owned.execute(update(AuditLog).where(
                *_creation_conditions(expected, old_record),
            ).values(metadata_json=_creation_record(expected, "verified", proof),
                     success=True, error_message=None,
                     description="Skill package creation (verified)"),
                execution_options={"synchronize_session": False}).rowcount
            if count != 1:
                return _creation_result(expected, "committed_unverified", effect="committed", error="RECEIPT_CHANGED")
            owned.commit()
    except Exception as exc:
        logger.warning("skill package creation finalize failed: error_class=%s", type(exc).__name__)
        return _creation_result(expected, "effect_unknown", effect="unknown", error="COMMIT_OUTCOME_UNKNOWN")
    if not _creation_confirm(db, expected, builder, proof):
        return _creation_result(expected, "committed_unverified", effect="committed", error="READBACK_UNVERIFIED")
    return None


async def create_skill_package_verified(db, *, actor, metadata, scripts,
                                       operation_id=None, scan=None, builder=None, expected_actor_id=None):
    """Publish once under current authority; replay only reconciles original work.

    A pending intent never starts another publication. An owned already-published
    generation can be finalized after lost confirmation without rewriting files.
    """
    try:
        operation_id = _operation_id(operation_id, action="create")
    except ValueError:
        return _refused("Invalid operation identity")
    def refused(result):
        return {**result, "operation_id": operation_id, "audit_id": None}
    builder = builder or SkillBuilderService()
    from core.orm_transaction_ownership import caller_has_emitted_writes
    if caller_has_emitted_writes(db):
        return refused(_refused("Finish the caller-owned transaction before creating a package",
                        http_status=409, error_code="CALLER_TRANSACTION_OWNED"))
    with db.no_autoflush:
        authority = _resolve_actor(db, actor, action="create")
    if not authority.get("ok"):
        return refused(_actor_refusal(authority))
    if expected_actor_id is not None and str(expected_actor_id) != authority["id"]:
        return refused(_refused("The signed-in account changed; refresh before creating a package",
                        http_status=403, error_code="ACTOR_CHANGED"))
    try:
        operation_id = _operation_id(operation_id, action="create")
        package = normalize_skill_name(metadata.name)
        if not package or any(not builder._is_safe_script_name(name) or name.casefold() == _PUBLICATION_MARKER.casefold() for name in scripts):
            return refused(_refused("Invalid skill or script name", field="skill_creation"))
        target = builder.package_dir(authority["tenant_id"], package)
        material = {"metadata": metadata.model_dump(), "scripts": scripts}
        expected = {
            "schema": _CREATE_SCHEMA, "operation_id": operation_id,
            "storage_root": str(builder.workspace_root),
            "requested_name": metadata.name, "script_names": sorted(scripts),
            "actor": authority, "package": package,
            "tenant_id": authority["tenant_id"], "workspace_id": authority["workspace_id"],
            "resource": f"skill-package:{authority['tenant_id']}:{package}",
            "target_digest": _fingerprint("skill-package-create-target", str(builder.workspace_root), authority["tenant_id"], package),
            "request_digest": _fingerprint("skill-package-create-request", _creation_json(material)),
        }
    except (TypeError, ValueError, SkillPathError):
        return refused(_refused("Invalid skill creation request", field="skill_creation"))

    def success(status):
        return _creation_success(expected, builder, status)

    publication_seen = False
    try:
        receipt = _creation_read_receipt(db, expected)
        if receipt is not None:
            if not receipt["valid"]:
                return _creation_result(expected, "committed_unverified", effect="unknown", error="RECEIPT_UNVERIFIED")
            original = receipt["record"].get("expected") or {}
            if original != expected:
                return _creation_result(expected, "conflict", effect="none", error="OPERATION_CONFLICT", http_status=409)
            proof = _creation_owned(builder, expected)
            if not proof:
                return _creation_result(expected, "committed_unverified", effect="unknown", error="ORIGINAL_PACKAGE_UNVERIFIED")
            if receipt["record"].get("outcome") != "verified":
                failed = _creation_finish(db, expected, receipt["raw"], proof, builder)
                if failed:
                    return failed
            elif receipt["record"].get("publication") != proof:
                return _creation_result(expected, "committed_unverified", effect="committed", error="PACKAGE_CHANGED")
            if not _creation_confirm(db, expected, builder, proof):
                return _creation_result(expected, "committed_unverified", effect="committed", error="READBACK_UNVERIFIED")
            return success("already_applied")
        if target.exists() or target.is_symlink():
            return _creation_result(expected, "conflict", effect="none", error="TARGET_EXISTS", http_status=409)
        if scan is not None:
            try:
                await scan()
            except Exception as exc:
                from fastapi import HTTPException
                if not isinstance(exc, HTTPException):
                    raise
                # This refusal happened before the intent or any file effect.
                # Preserve existing finding/error fields and correlate its absence.
                detail = dict(exc.detail) if isinstance(exc.detail, dict) else {"error": {"message": "Security review refused this package"}}
                detail.update(operation_id=operation_id, audit_id=None,
                    verification={"status": "refused", "effect": "none", "audit_id": None})
                raise HTTPException(status_code=exc.status_code, detail=detail, headers=exc.headers) from None

        pending = _creation_record(expected, "pending")
        with _fresh_session(db) as owned:
            if not _claim_actor(owned, authority, bind_workspace=True):
                return _creation_result(expected, "conflict", effect="none", error="AUTHORITY_CHANGED", http_status=409)
            if target.exists() or target.is_symlink():
                return _creation_result(expected, "conflict", effect="none", error="TARGET_EXISTS", http_status=409)
            owned.add(AuditLog(id=operation_id, user_id=authority["id"], user_email=authority["email"],
                tenant_id=authority["tenant_id"], workspace_id=authority["workspace_id"],
                resource=expected["resource"], action="skill_package_created",
                event_type=AuditEventType.CREATE.value, security_level=SecurityLevel.HIGH.value,
                threat_level="none", success=False, description="Skill package creation (pending)",
                error_message="outcome=pending", metadata_json=pending))
            try:
                owned.commit()
            except IntegrityError:
                owned.rollback()
                original = _creation_read_receipt(db, expected)
                return _creation_result(expected, "conflict" if original else "not_applied", effect="none",
                    error="OPERATION_CONFLICT" if original else "TRANSACTION_ROLLED_BACK", http_status=409)
            except Exception:
                return _creation_result(expected, "effect_unknown", effect="unknown", error="COMMIT_OUTCOME_UNKNOWN")

        with _fresh_session(db) as publisher:
            refusal = [None]
            def guard(staging, destination):
                if destination != target or staging.parent != target.parent or str(builder.workspace_root) != expected["storage_root"]:
                    refusal[0] = "STORAGE_CHANGED"
                    raise ValueError("Package storage changed")
                if not _claim_actor(publisher, authority, bind_workspace=True):
                    refusal[0] = "AUTHORITY_CHANGED"
                    raise ValueError("Authority changed before publication")
                count = publisher.execute(update(AuditLog).where(*_creation_conditions(expected, pending)).values(metadata_json=pending),
                    execution_options={"synchronize_session": False}).rowcount
                if count != 1:
                    refusal[0] = "RECEIPT_CHANGED"
                    raise ValueError("Publication intent changed")
                # Compare actual bytes, not universal-newline text. Distinct
                # physical entries also reject case/Unicode filename aliases
                # without rejecting a valid filesystem-normalized filename.
                content_digest = _creation_files(staging)
                inputs = [staging / "SKILL.md", *(staging / name for name in scripts)]
                identities = {(p.stat().st_dev, p.stat().st_ino) for p in inputs}
                if (len(list(staging.iterdir())) != len(inputs) or len(identities) != len(inputs)
                        or any((staging / name).read_bytes() != content.encode("utf-8")
                               for name, content in scripts.items())):
                    raise ValueError("Staged scripts differ from the request")
                observed = staging.stat()
                proof = {"operation_id": operation_id, "request_digest": expected["request_digest"],
                         "target_digest": expected["target_digest"], "device": observed.st_dev,
                         "inode": observed.st_ino, "content_digest": content_digest}
                proof["seal"] = _creation_seal(proof)
                (staging / _PUBLICATION_MARKER).write_text(_creation_json(proof), encoding="utf-8")
            result = builder.create_skill_package(tenant_id=authority["tenant_id"], metadata=metadata, scripts=scripts, publication_guard=guard)
            proof = _creation_owned(builder, expected)
            if not proof:
                publisher.rollback()
                if result.get("publication_attempted") is False and _creation_discard_unpublished(db, expected, pending):
                    return _creation_result(expected, "not_applied", effect="none", error=refusal[0] or "PUBLICATION_REFUSED", http_status=409)
                return _creation_result(expected, "effect_unknown", effect="unknown", error="PUBLICATION_UNVERIFIED")
            publication_seen = True
            # Release the original publication lock only after its receipt is
            # settled. SQL commit loss preserves files and the original intent.
            finalized = publisher.execute(update(AuditLog).where(*_creation_conditions(expected, pending)).values(
                metadata_json=_creation_record(expected, "verified", proof), success=True,
                error_message=None, description="Skill package creation (verified)"),
                execution_options={"synchronize_session": False}).rowcount
            if finalized != 1:
                return _creation_result(expected, "committed_unverified", effect="committed", error="RECEIPT_CHANGED")
            try:
                publisher.commit()
            except IntegrityError:
                publisher.rollback()
                return _creation_result(expected, "committed_unverified", effect="committed", error="TRANSACTION_ROLLED_BACK")
            except Exception:
                return _creation_result(expected, "effect_unknown", effect="unknown", error="COMMIT_OUTCOME_UNKNOWN")
        if not _creation_confirm(db, expected, builder, proof):
            return _creation_result(expected, "committed_unverified", effect="committed", error="READBACK_UNVERIFIED")
        return success("verified")
    except IntegrityError:
        if publication_seen:
            return _creation_result(expected, "committed_unverified", effect="committed", error="TRANSACTION_ROLLED_BACK")
        return _creation_result(expected, "not_applied", effect="none", error="TRANSACTION_ROLLED_BACK", http_status=409)
    except Exception as exc:
        from fastapi import HTTPException
        if isinstance(exc, HTTPException):
            raise
        logger.warning("skill package creation failed: error_class=%s", type(exc).__name__)
        return _creation_result(expected, "committed_unverified" if publication_seen else "effect_unknown",
                                effect="committed" if publication_seen else "unknown", error="CREATION_UNVERIFIED")


def recover_skill_package_creation(db, *, actor, operation_id, reconcile=False, builder=None, expected_actor_id=None):
    """Read the original operation; optional reconciliation only settles its receipt.

    This path cannot invoke scanning, staging or publication. Missing evidence is
    unknown, never permission to create again. Authority/scope precede disk access.
    """
    from core.orm_transaction_ownership import caller_has_emitted_writes
    builder = builder or SkillBuilderService()
    if reconcile and caller_has_emitted_writes(db):
        return _refused("Finish the caller-owned transaction before reconciliation",
                        http_status=409, error_code="CALLER_TRANSACTION_OWNED")
    with db.no_autoflush:
        authority = _resolve_actor(db, actor, action="create")
    if not authority.get("ok"):
        return _actor_refusal(authority)
    if expected_actor_id is not None and str(expected_actor_id) != authority["id"]:
        return _refused("The signed-in account changed; refresh before recovery",
                        http_status=403, error_code="ACTOR_CHANGED")
    try:
        operation_id = _operation_id(operation_id, action="create")
    except ValueError:
        return _refused("Invalid operation identity")
    unknown = {"operation_id": operation_id, "target_digest": None}
    try:
        with _fresh_session(db) as fresh:
            row = fresh.query(AuditLog).filter(
                AuditLog.id == operation_id, AuditLog.user_id == authority["id"],
                AuditLog.tenant_id == authority["tenant_id"], AuditLog.workspace_id == authority["workspace_id"],
            ).first()
            if row is None:
                return _creation_result(unknown, "effect_unknown", effect="unknown", error="OPERATION_NOT_FOUND", http_status=404)
            record = json.loads(row.metadata_json or "")
        if not isinstance(record, dict) or not hmac.compare_digest(str(record.get("seal") or ""), _creation_seal(record)):
            return _creation_result(unknown, "committed_unverified", effect="unknown", error="RECEIPT_UNVERIFIED")
        expected = record.get("expected")
        if (not isinstance(expected, dict) or expected.get("schema") != _CREATE_SCHEMA
                or expected.get("operation_id") != operation_id
                or (expected.get("actor") or {}).get("id") != authority["id"]
                or expected.get("tenant_id") != authority["tenant_id"]
                or expected.get("workspace_id") != authority["workspace_id"]
                or not expected.get("package")
                or normalize_skill_name(expected["package"]) != expected["package"]):
            return _creation_result(unknown, "committed_unverified", effect="unknown", error="RECEIPT_UNVERIFIED")
        if not _creation_authority_matches(authority, expected["actor"]):
            return _creation_result(expected, "committed_unverified", effect="unknown", error="AUTHORITY_CHANGED")
        if str(builder.workspace_root) != expected.get("storage_root"):
            return _creation_result(expected, "committed_unverified", effect="unknown", error="STORAGE_CHANGED")
        receipt = _creation_read_receipt(db, expected)
        proof = _creation_owned(builder, expected)
        if not receipt or not receipt["valid"] or not proof:
            return _creation_result(expected, "committed_unverified", effect="unknown", error="ORIGINAL_PACKAGE_UNVERIFIED")
        if receipt["record"].get("outcome") != "verified":
            if not reconcile:
                result = _creation_result(expected, "committed_unverified", effect="committed", error="RECEIPT_PENDING")
                result["can_reconcile"] = True
                return result
            failed = _creation_finish(db, expected, receipt["raw"], proof, builder)
            if failed:
                return failed
        if not _creation_confirm(db, expected, builder, proof):
            return _creation_result(expected, "committed_unverified", effect="committed", error="READBACK_UNVERIFIED")
        return _creation_success(expected, builder, "already_applied")
    except Exception as exc:
        logger.warning("skill package original-operation recovery failed: error_class=%s", type(exc).__name__)
        return _creation_result(unknown, "effect_unknown", effect="unknown", error="RECOVERY_UNAVAILABLE")
