"""
Notification Settings API Routes
Allows users to configure workflow notification preferences.
"""

import logging
from typing import Any, Dict, List, Optional
from fastapi import Depends
from pydantic import BaseModel

from core.auth import get_current_user, User
from core.base_routes import BaseAPIRouter

logger = logging.getLogger(__name__)

router = BaseAPIRouter(prefix="/api/notifications", tags=["Notification Settings"])

class NotificationSettingsRequest(BaseModel):
    enabled: bool = True
    notify_on_pause: bool = True
    notify_on_success: bool = True
    notify_on_failure: bool = True
    slack_enabled: bool = True
    slack_channel: str = ""
    slack_mention_users: List[str] = []
    email_enabled: bool = False
    email_recipients: List[str] = []
    custom_success_message: Optional[str] = None
    custom_failure_message: Optional[str] = None

def _workflow_settings(workflow_id: str, current_user: User, settings=None):
    """Load an authorized workflow and read or write its notification settings."""
    import sqlalchemy

    from core.database import SessionLocal as _SL
    from core.models import Workflow as _WF

    _db = _SL()
    try:
        bind = getattr(_db, "bind", None)
        dialect = getattr(getattr(bind, "dialect", None), "name", None)
        if not isinstance(dialect, str):
            get_bind = getattr(_db, "get_bind", None)
            if callable(get_bind):
                bound = get_bind()
                bound_dialect = getattr(
                    getattr(bound, "dialect", None), "name", None
                )
                if isinstance(bound_dialect, str):
                    dialect = bound_dialect
        is_write = settings is not None
        if is_write and dialect == "sqlite":
            _db.execute(sqlalchemy.text("BEGIN IMMEDIATE"))
        query = _db.query(_WF).filter(_WF.id == workflow_id)
        if is_write and dialect == "postgresql":
            query = query.with_for_update()
        _wf = query.first()
        if _wf is None:
            from core.workflow_endpoints import _find_visible_workflow, _caller_scope

            caller_user_id = getattr(current_user, "id", None)
            if not caller_user_id or not _find_visible_workflow(
                workflow_id, current_user
            ):
                raise router.not_found_error("Workflow", workflow_id)
            from core.models import User as _User

            user_query = _db.query(_User).filter(_User.id == caller_user_id)
            if is_write and dialect == "postgresql":
                user_query = user_query.with_for_update()
            _user = user_query.first()
            if _user is None or _caller_scope(_user) != _caller_scope(current_user):
                raise router.not_found_error("Workflow", workflow_id)
            from core.workflow_notifier import catalog_notification_settings

            result = catalog_notification_settings(
                _user, workflow_id, settings=settings
            )
            if is_write:
                _db.commit()
            return result
        user_tenant = getattr(current_user, "tenant_id", None)
        user_id = getattr(current_user, "id", None)
        owner_mismatch = (
            _wf is not None
            and _wf.user_id is not None
            and _wf.user_id != ""
            and _wf.user_id != user_id
        )
        if not _wf or _wf.tenant_id != user_tenant or owner_mismatch:
            raise router.not_found_error("Workflow", workflow_id)
        if not is_write:
            from core.workflow_notifier import get_notification_settings
            return get_notification_settings(workflow_id, workflow=_wf)
        from core.workflow_notifier import set_notification_settings
        set_notification_settings(workflow_id, settings, workflow=_wf)
        _db.commit()
        return settings
    finally:
        _db.close()

@router.get("/{workflow_id}")
async def get_notification_settings(workflow_id: str, current_user: User = Depends(get_current_user)):
    """Get notification settings for a workflow"""
    settings = _workflow_settings(workflow_id, current_user)
    return router.success_response(
        data=settings.to_dict(),
        message="Notification settings retrieved successfully"
    )

@router.put("/{workflow_id}")
async def update_notification_settings(workflow_id: str, request: NotificationSettingsRequest, current_user: User = Depends(get_current_user)):
    """Update notification settings for a workflow"""
    from core.workflow_notifier import NotificationSettings

    settings = NotificationSettings(
        enabled=request.enabled,
        notify_on_pause=request.notify_on_pause,
        notify_on_success=request.notify_on_success,
        notify_on_failure=request.notify_on_failure,
        slack_enabled=request.slack_enabled,
        slack_channel=request.slack_channel,
        slack_mention_users=request.slack_mention_users,
        email_enabled=request.email_enabled,
        email_recipients=request.email_recipients,
        custom_success_message=request.custom_success_message,
        custom_failure_message=request.custom_failure_message
    )

    settings = _workflow_settings(workflow_id, current_user, settings)

    return router.success_response(
        data={"settings": settings.to_dict()},
        message=f"Notification settings updated for workflow {workflow_id}"
    )

@router.post("/{workflow_id}/test")
async def test_notification(workflow_id: str, current_user: User = Depends(get_current_user)):
    """Send a test notification for a workflow"""
    from core.workflow_notifier import notifier

    settings = _workflow_settings(workflow_id, current_user)

    if not settings.enabled:
        return router.success_response(
            data={"status": "skipped"},
            message="Notifications disabled for this workflow"
        )

    try:
        result = await notifier.notify_completion(
            workflow_id=workflow_id,
            workflow_name="Test Workflow",
            execution_id="test-" + workflow_id,
            results={"test_step": {"status": "success"}},
            settings=settings
        )

        known_channels = {"slack", "email"}
        safe_statuses = {"accepted", "rejected", "unconfirmed", "not_configured", "unavailable", "partial"}

        if result is None or not isinstance(result, dict):
            return router.success_response(
                data={"status": "failed", "channels": {}},
                message="Test notification not accepted - check notification configuration"
            )

        if not result:
            return router.success_response(
                data={"status": "skipped", "channels": {}},
                message="No active notification channels - check notification configuration"
            )

        channels = {
            channel: status
            for channel, status in result.items()
            if channel in known_channels and isinstance(status, str) and status in safe_statuses
        }
        accepted = sum(1 for status in channels.values() if status == "accepted")
        has_partial = any(status == "partial" for status in channels.values())
        has_unconfirmed = any(status == "unconfirmed" for status in channels.values())
        all_returned_accepted = all(
            channel in known_channels and status == "accepted"
            for channel, status in result.items()
        )

        if channels and all_returned_accepted:
            status = "success"
            message = "Test notification accepted by all enabled channels"
        elif has_partial or accepted > 0:
            status = "partial"
            if has_partial:
                message = "Some recipients were accepted. Check recipients before repeating to avoid duplicates."
            elif has_unconfirmed:
                message = "Some channels are unconfirmed. Check the destination and configuration before retrying."
            else:
                message = "Test notification accepted by some channels - check notification configuration"
        else:
            status = "failed"
            if has_unconfirmed:
                message = "Acceptance is unconfirmed. Check the destination and configuration before retrying."
            else:
                message = "Test notification not accepted - check notification configuration"

        return router.success_response(
            data={"status": status, "channels": channels},
            message=message
        )

    except Exception:
        logger.error("Test notification failed")
        raise router.internal_error("Test notification failed")
