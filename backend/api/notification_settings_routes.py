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
    notify_on_success: bool = True
    notify_on_failure: bool = True
    slack_enabled: bool = True
    slack_channel: str = ""
    slack_mention_users: List[str] = []
    email_enabled: bool = False
    email_recipients: List[str] = []
    custom_success_message: Optional[str] = None
    custom_failure_message: Optional[str] = None

@router.get("/{workflow_id}")
async def get_notification_settings(workflow_id: str, current_user: User = Depends(get_current_user)):
    """Get notification settings for a workflow"""
    # H7 fix: verify ownership — was fetching current_user but never using it.
    from core.database import SessionLocal as _SL
    from core.models import Workflow as _WF
    _db = _SL()
    try:
        _wf = _db.query(_WF).filter(_WF.id == workflow_id).first()
        if not _wf or (_wf.created_by and _wf.created_by != current_user.id):
            raise router.not_found_error("Workflow", workflow_id)
    finally:
        _db.close()

    from core.workflow_notifier import get_notification_settings

    settings = get_notification_settings(workflow_id)
    return router.success_response(
        data=settings.to_dict(),
        message="Notification settings retrieved successfully"
    )

@router.put("/{workflow_id}")
async def update_notification_settings(workflow_id: str, request: NotificationSettingsRequest, current_user: User = Depends(get_current_user)):
    """Update notification settings for a workflow"""
    # H7 fix: verify ownership.
    from core.database import SessionLocal as _SL
    from core.models import Workflow as _WF
    _db = _SL()
    try:
        _wf = _db.query(_WF).filter(_WF.id == workflow_id).first()
        if not _wf or (_wf.created_by and _wf.created_by != current_user.id):
            raise router.not_found_error("Workflow", workflow_id)
    finally:
        _db.close()

    from core.workflow_notifier import NotificationSettings, set_notification_settings

    settings = NotificationSettings(
        enabled=request.enabled,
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

    set_notification_settings(workflow_id, settings)

    return router.success_response(
        data={"settings": settings.to_dict()},
        message=f"Notification settings updated for workflow {workflow_id}"
    )

@router.post("/{workflow_id}/test")
async def test_notification(workflow_id: str, current_user: User = Depends(get_current_user)):
    """Send a test notification for a workflow"""
    from core.workflow_notifier import get_notification_settings, notifier

    settings = get_notification_settings(workflow_id)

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
        safe_statuses = {"accepted", "rejected", "unconfirmed", "not_configured", "unavailable"}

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
        all_returned_accepted = all(
            channel in known_channels and status == "accepted"
            for channel, status in result.items()
        )

        if channels and all_returned_accepted:
            status = "success"
            message = "Test notification accepted by all enabled channels"
        elif accepted > 0:
            status = "partial"
            if any(value == "unconfirmed" for value in channels.values()):
                message = "Test notification accepted by some channels; others unconfirmed - check notification configuration"
            else:
                message = "Test notification accepted by some channels - check notification configuration"
        else:
            status = "failed"
            if any(value == "unconfirmed" for value in channels.values()):
                message = "Test notification unconfirmed - check notification configuration"
            else:
                message = "Test notification not accepted - check notification configuration"

        return router.success_response(
            data={"status": status, "channels": channels},
            message=message
        )

    except Exception:
        logger.error("Test notification failed")
        raise router.internal_error("Test notification failed")
