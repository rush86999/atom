"""
Workflow Notifier - Phase 31
Sends Slack/Email notifications on workflow completion/failure.
Includes user-configurable notification settings.
"""

import os
import logging
from typing import Dict, Any, Optional, List
from dataclasses import dataclass, field, asdict
from enum import Enum
import json

logger = logging.getLogger(__name__)

class NotificationType(Enum):
    SLACK = "slack"
    EMAIL = "email"

import logging

logger = logging.getLogger(__name__)

@dataclass
class NotificationSettings:
    """User-configurable notification settings for a workflow"""
    enabled: bool = True
    notify_on_success: bool = True
    notify_on_failure: bool = True
    # HITL: a paused workflow is always blocked on a human, so pause alerts
    # default on independently of success/failure toggles.
    notify_on_pause: bool = True
    
    # Slack settings
    slack_enabled: bool = True
    slack_channel: str = ""  # Blank means use default from env
    slack_mention_users: List[str] = field(default_factory=list)  # e.g., ["U12345", "U67890"]
    
    # Email settings
    email_enabled: bool = False
    email_recipients: List[str] = field(default_factory=list)  # e.g., ["user@example.com"]
    
    # Message customization
    custom_success_message: Optional[str] = None
    custom_failure_message: Optional[str] = None
    
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "NotificationSettings":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})

# Fallback only for workflows without rows
_notification_settings_store: Dict[str, NotificationSettings] = {}

def _read_workflow_settings(workflow) -> NotificationSettings:
    config = workflow.configuration
    if config is None:
        config = {}
    elif not isinstance(config, dict):
        raise TypeError("configuration")
    if "workflow_notification_settings" not in config:
        return NotificationSettings()
    data = config["workflow_notification_settings"]
    if not isinstance(data, dict):
        raise TypeError("settings")
    if "enabled" not in data:
        raise TypeError("settings")
    settings = NotificationSettings.from_dict(data)
    for name in ("enabled", "notify_on_success", "notify_on_failure", "notify_on_pause",
                 "slack_enabled", "email_enabled"):
        if not isinstance(getattr(settings, name), bool):
            raise TypeError("settings")
    if not isinstance(settings.slack_channel, str):
        raise TypeError("settings")
    for name in ("slack_mention_users", "email_recipients"):
        values = getattr(settings, name)
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise TypeError("settings")
    for name in ("custom_success_message", "custom_failure_message"):
        value = getattr(settings, name)
        if value is not None and not isinstance(value, str):
            raise TypeError("settings")
    return settings

def _write_workflow_settings(workflow, settings: NotificationSettings):
    config = workflow.configuration
    if config is None:
        config = {}
    elif not isinstance(config, dict):
        raise TypeError("configuration")
    config = dict(config)
    config["workflow_notification_settings"] = settings.to_dict()
    workflow.configuration = config

def catalog_notification_settings(
    user,
    workflow_id: str,
    *,
    settings: Optional[NotificationSettings] = None,
) -> NotificationSettings:
    """Read or save user-scoped catalog notification settings."""
    import json
    from types import SimpleNamespace

    key = json.dumps([
        str(user.tenant_id or "default"),
        str(user.workspace_id or "default"),
        str(workflow_id),
    ])
    prefs = user.notification_preferences
    if prefs is None:
        prefs = {}
    elif not isinstance(prefs, dict):
        raise TypeError("notification_preferences")
    alerts = prefs.get("workflow_alerts")

    if settings is not None:
        payload = settings.to_dict()
        validated = _read_workflow_settings(
            SimpleNamespace(
                configuration={"workflow_notification_settings": payload}
            )
        )
        if alerts is None:
            alerts = {}
        elif not isinstance(alerts, dict):
            raise TypeError("workflow_alerts")
        new_prefs = dict(prefs)
        new_alerts = dict(alerts)
        new_alerts[key] = payload
        new_prefs["workflow_alerts"] = new_alerts
        user.notification_preferences = new_prefs
        return validated

    if alerts is None:
        return NotificationSettings()
    if not isinstance(alerts, dict):
        raise TypeError("workflow_alerts")
    if key not in alerts:
        return NotificationSettings()
    return _read_workflow_settings(
        SimpleNamespace(
            configuration={"workflow_notification_settings": alerts[key]}
        )
    )


def get_notification_settings(
    workflow_id: str,
    *,
    workflow=None,
    execution_id: Optional[str] = None,
) -> NotificationSettings:
    """Get notification settings for a workflow, or default if not set"""
    try:
        if workflow is not None:
            return _read_workflow_settings(workflow)
        from core.database import get_db_session
        from core.models import Workflow
        with get_db_session() as db:
            workflow = db.query(Workflow).filter(Workflow.id == workflow_id).first()
            if workflow is not None:
                return _read_workflow_settings(workflow)
            if execution_id is not None:
                from core.models import WorkflowExecution

                execution = (
                    db.query(WorkflowExecution)
                    .filter(
                        WorkflowExecution.execution_id == execution_id,
                        WorkflowExecution.workflow_id == workflow_id,
                    )
                    .first()
                )
                if execution is not None:
                    import json
                    from core.models import User
                    from core.execution_state_manager import frozen_execution_identity

                    identity = frozen_execution_identity(
                        json.loads(execution.input_data)
                    )
                    tenant_id = identity.get("tenant_id")
                    workspace_id = identity.get("workspace_id")
                    user_id = identity.get("user_id")

                    if (
                        tenant_id is None
                        or not str(tenant_id).strip()
                        or workspace_id is None
                        or not str(workspace_id).strip()
                        or user_id is None
                        or not str(user_id).strip()
                    ):
                        return NotificationSettings(enabled=False)

                    tenant_key = str(tenant_id or "default")
                    workspace_key = str(workspace_id or "default")
                    user_key = str(user_id)
                    row_tenant = getattr(execution, "tenant_id", None)
                    row_user = getattr(execution, "user_id", None)
                    row_owner = getattr(execution, "owner_id", None)
                    if str(row_tenant or "default") != tenant_key:
                        return NotificationSettings(enabled=False)
                    if str(row_user) != user_key:
                        return NotificationSettings(enabled=False)
                    if str(row_owner) != user_key:
                        return NotificationSettings(enabled=False)

                    user = db.query(User).filter(User.id == user_id).first()
                    if user is None:
                        return NotificationSettings(enabled=False)
                    if str(user.tenant_id or "default") != tenant_key:
                        return NotificationSettings(enabled=False)
                    if str(user.workspace_id or "default") != workspace_key:
                        return NotificationSettings(enabled=False)
                    return catalog_notification_settings(user, workflow_id)
    except Exception as exc:
        logger.error(
            "Failed to get notification settings for workflow %s: %s",
            workflow_id,
            type(exc).__name__,
        )
        return NotificationSettings(enabled=False)
    return _notification_settings_store.get(workflow_id, NotificationSettings())

def set_notification_settings(workflow_id: str, settings: NotificationSettings, *, workflow=None):
    """Save notification settings for a workflow"""
    if workflow is not None:
        _write_workflow_settings(workflow, settings)
        return
    from sqlalchemy import text
    from core.database import get_db_session
    from core.models import Workflow
    with get_db_session() as db:
        dialect = db.get_bind().dialect.name
        query = db.query(Workflow).filter(Workflow.id == workflow_id)
        if dialect == "sqlite":
            db.execute(text("BEGIN IMMEDIATE"))
        elif dialect == "postgresql":
            query = query.with_for_update()
        workflow = query.first()
        if workflow is not None:
            _write_workflow_settings(workflow, settings)
            db.commit()
            return
    _notification_settings_store[workflow_id] = settings

class WorkflowNotifier:
    """
    Handles sending notifications when workflows complete or fail.
    Integrates with existing Slack and Email services.
    """
    
    def __init__(self):
        self.default_slack_channel = os.getenv("WORKFLOW_SLACK_CHANNEL", "#workflow-alerts")
        self.slack_token = os.getenv("WORKFLOW_SLACK_TOKEN") or os.getenv("SLACK_BOT_TOKEN")
        self.slack_service = None

        # Initialize Slack service if available
        try:
            from core.integration_registry import IntegrationRegistry
            from core.database import get_db_session

            # Using system tenant for background alerts
            with get_db_session() as db:
                registry = IntegrationRegistry(db)
                # Attempt to get Slack service if configured for the system
                self.slack_service = registry.get_integration("slack")

            logger.info("WorkflowNotifier: Slack service discovery initialized")
        except Exception as e:
            logger.warning(f"WorkflowNotifier: Slack initialization deferred: {e}")

    async def notify_completion(
        self,
        workflow_id: str,
        workflow_name: str,
        execution_id: str,
        results: Dict[str, Any],
        settings: Optional[NotificationSettings] = None
    ) -> Dict[str, str]:
        """Send notification when a workflow completes successfully"""
        settings = settings or get_notification_settings(workflow_id, execution_id=execution_id)
        notification_results: Dict[str, str] = {}

        if not settings.enabled or not settings.notify_on_success:
            logger.info(f"Notifications disabled for workflow {workflow_id}")
            return notification_results

        # Build message
        message = settings.custom_success_message or (
            f"✅ *Workflow Completed*\n"
            f"• Name: `{workflow_name}`\n"
            f"• Execution ID: `{execution_id}`\n"
            f"• Steps Completed: {len(results)}"
        )

        # Add mentions
        if settings.slack_mention_users:
            mentions = " ".join([f"<@{uid}>" for uid in settings.slack_mention_users])
            message = f"{mentions}\n{message}"

        # Send Slack notification
        if settings.slack_enabled:
            notification_results["slack"] = await self._send_slack(
                settings.slack_channel or self.default_slack_channel, message
            )

        # Send Email notification
        if settings.email_enabled:
            if settings.email_recipients:
                notification_results["email"] = await self._send_email(
                    recipients=settings.email_recipients,
                    subject=f"✅ Workflow Complete: {workflow_name}",
                    body=message.replace("*", "").replace("`", "")  # Strip markdown
                )
            else:
                notification_results["email"] = "not_configured"

        return notification_results

    async def notify_failure(
        self,
        workflow_id: str,
        workflow_name: str,
        execution_id: str,
        error: str,
        settings: Optional[NotificationSettings] = None
    ):
        """Send notification when a workflow fails"""
        settings = settings or get_notification_settings(workflow_id, execution_id=execution_id)
        
        if not settings.enabled or not settings.notify_on_failure:
            logger.info(f"Failure notifications disabled for workflow {workflow_id}")
            return
        
        # Build message
        message = settings.custom_failure_message or (
            f"❌ *Workflow Failed*\n"
            f"• Name: `{workflow_name}`\n"
            f"• Execution ID: `{execution_id}`\n"
            f"• Error: {error}"
        )
        
        # Add mentions (always mention on failure)
        if settings.slack_mention_users:
            mentions = " ".join([f"<@{uid}>" for uid in settings.slack_mention_users])
            message = f"{mentions}\n{message}"
        
        # Send Slack notification
        if settings.slack_enabled:
            await self._send_slack(settings.slack_channel or self.default_slack_channel, message)
        
        # Send Email notification
        if settings.email_enabled and settings.email_recipients:
            custom_failure_message = getattr(settings, "custom_failure_message", None)
            email_body = custom_failure_message or (
                f"Workflow {workflow_name} failed.\n\n"
                f"Execution ID: {execution_id}\n\n"
                "Open the run in Atom to review the failure details."
            )
            await self._send_email(
                recipients=settings.email_recipients,
                subject=f"❌ Workflow Failed: {workflow_name}",
                body=email_body
            )
    
    async def notify_paused(
        self,
        workflow_id: str,
        workflow_name: str,
        execution_id: str,
        reason: str,
        step_id: str = "",
        missing_var: Optional[str] = None,
        hitl_action_id: Optional[str] = None,
        settings: Optional[NotificationSettings] = None
    ):
        """Send notification when a workflow pauses awaiting human input (HITL).

        Fired for missing-input pauses and for trust-policy/governance denials
        where an agent is not autonomous enough to proceed unreviewed.
        """
        settings = settings or get_notification_settings(workflow_id, execution_id=execution_id)

        if not settings.enabled or not settings.notify_on_pause:
            logger.info(f"Pause notifications disabled for workflow {workflow_id}")
            return

        lines = [
            f"⏸️ *Workflow Paused — Action Needed*",
            f"• Name: `{workflow_name}`",
            f"• Execution ID: `{execution_id}`",
        ]
        if step_id:
            lines.append(f"• Step: `{step_id}`")
        if missing_var:
            lines.append(f"• Missing Input: `{missing_var}`")
        if hitl_action_id:
            lines.append(f"• Approval Request: `{hitl_action_id}`")
        lines.append(f"• Reason: {reason}")
        message = "\n".join(lines)

        # Add mentions (pause always needs a human, like failure)
        if settings.slack_mention_users:
            mentions = " ".join([f"<@{uid}>" for uid in settings.slack_mention_users])
            message = f"{mentions}\n{message}"

        # Send Slack notification
        if settings.slack_enabled:
            await self._send_slack(settings.slack_channel or self.default_slack_channel, message)

        # Send Email notification
        if settings.email_enabled and settings.email_recipients:
            await self._send_email(
                recipients=settings.email_recipients,
                subject=f"⏸️ Workflow Paused: {workflow_name}",
                body=(
                    f"Workflow {workflow_name} is paused and needs input.\n\n"
                    f"Execution ID: {execution_id}\n\n"
                    "Open the run in Atom to review details or provide input."
                )
            )

    async def _send_slack(self, channel: str, message: str) -> str:
        """Send Slack message using system configuration"""
        if not self.slack_token:
            logger.warning("Slack token not configured, skipping notification")
            return "not_configured"

        try:
            # Simple direct POST to Slack API if unified service not ready
            import httpx
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    "https://slack.com/api/chat.postMessage",
                    headers={"Authorization": f"Bearer {self.slack_token}"},
                    json={"channel": channel, "text": message}
                )
            if 400 <= response.status_code < 500:
                logger.error(f"Slack notification rejected for {channel}")
                return "rejected"
            if response.status_code != 200:
                logger.error(
                    f"Slack notification unconfirmed for {channel}: "
                    f"HTTP {response.status_code}"
                )
                return "unconfirmed"
            try:
                payload = response.json()
            except Exception:
                logger.error(f"Slack notification unconfirmed for {channel}: malformed response")
                return "unconfirmed"
            if not isinstance(payload, dict):
                logger.error(f"Slack notification unconfirmed for {channel}: malformed response")
                return "unconfirmed"
            ok = payload.get("ok")
            if ok is True:
                logger.info(f"Slack notification accepted for {channel}")
                return "accepted"
            if ok is False:
                logger.error(f"Slack notification rejected for {channel}")
                return "rejected"
            logger.error(f"Slack notification unconfirmed for {channel}: malformed response")
            return "unconfirmed"
        except Exception as e:
            logger.error(
                f"Slack notification unconfirmed for {channel}: {type(e).__name__}"
            )
            return "unconfirmed"

    async def _send_email(self, recipients: List[str], subject: str, body: str) -> str:
        """Send opt-in email alerts through configured SMTP delivery."""
        import asyncio
        import os

        from core.email_utils import (
            send_smtp_email,
            smtp_delivery_configured,
            validate_email,
        )

        if (os.getenv("WORKFLOW_EMAIL_ENABLED") or "").lower() != "true":
            return "unavailable"

        try:
            smtp_configured = smtp_delivery_configured()
        except Exception:
            smtp_configured = False
        if not smtp_configured:
            return "not_configured"

        allowlist = {}
        raw_allowlist = os.getenv("WORKFLOW_EMAIL_RECIPIENTS") or ""
        for entry in raw_allowlist.split(","):
            candidate = entry.strip()
            if candidate:
                allowlist.setdefault(candidate.lower(), candidate)
        if not recipients or not allowlist:
            return "not_configured"

        if "\n" in subject or "\r" in subject:
            return "rejected"

        resolved = []
        seen = set()
        for raw_recipient in recipients:
            recipient = raw_recipient.strip() if isinstance(raw_recipient, str) else ""
            if not recipient:
                return "rejected"
            key = recipient.lower()
            destination = allowlist.get(key)
            if destination is None:
                return "rejected"
            if key in seen:
                continue
            try:
                validation = validate_email(destination)
            except Exception:
                return "rejected"
            if validation is not True:
                return "rejected"
            seen.add(key)
            resolved.append(destination)

        accepted = 0
        for destination in resolved:
            try:
                outcome = await asyncio.to_thread(
                    send_smtp_email,
                    destination,
                    subject,
                    body,
                    require_delivery=True,
                )
            except Exception:
                continue
            if outcome is True:
                accepted += 1

        if accepted == 0:
            return "unconfirmed"
        if accepted == len(resolved):
            return "accepted"
        return "partial"
# Global notifier instance
notifier = WorkflowNotifier()
