import json
import os
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.append(os.getcwd())

from core.workflow_notifier import (
    NotificationSettings,
    WorkflowNotifier,
    catalog_notification_settings,
    get_notification_settings,
    set_notification_settings,
)
from core.models import User, Workflow, WorkflowExecution
from tests.test_oracle_mini_app_host_mutations import host, TENANT, USER, WORKSPACE


def test_workflow_settings_persist(host):
    with host.Session() as db:
        workflow = Workflow(
            id="wf-alert",
            name="Alert",
            user_id=USER,
            tenant_id=TENANT,
            configuration={"other": 1},
        )
        db.add(workflow)
        set_notification_settings(
            "wf-alert",
            NotificationSettings(enabled=False, notify_on_pause=False),
            workflow=workflow,
        )
        db.commit()
    with host.Session() as db:
        workflow = db.query(Workflow).filter(Workflow.id == "wf-alert").first()
        assert workflow.configuration["other"] == 1
        settings = get_notification_settings("wf-alert")
        assert settings.enabled is False
        assert settings.notify_on_pause is False


def test_catalog_notification_settings_persist_and_isolate(host):
    with host.Session() as db:
        user = db.query(User).filter(User.id == USER).first()
        assert user is not None
        user.notification_preferences = {
            "sibling": {"keep": True},
            "workflow_alerts": {"existing": {"enabled": False}},
        }
        db.commit()

    with host.Session() as db:
        user = db.query(User).filter(User.id == USER).first()
        assert user is not None
        saved = catalog_notification_settings(
            user,
            "wf-catalog",
            settings=NotificationSettings(enabled=False, notify_on_pause=False),
        )
        assert saved.enabled is False
        assert saved.notify_on_pause is False
        db.commit()

    with host.Session() as db:
        user = db.query(User).filter(User.id == USER).first()
        assert user is not None
        key = json.dumps([
            str(user.tenant_id or "default"),
            str(user.workspace_id or "default"),
            "wf-catalog",
        ])
        assert user.notification_preferences["sibling"] == {"keep": True}
        assert user.notification_preferences["workflow_alerts"]["existing"] == {
            "enabled": False
        }
        stored = user.notification_preferences["workflow_alerts"][key]
        assert stored["enabled"] is False
        assert stored["notify_on_pause"] is False
        loaded = catalog_notification_settings(user, "wf-catalog")
        assert loaded.enabled is False
        assert loaded.notify_on_pause is False
        defaulted = catalog_notification_settings(user, "wf-other")
        assert defaulted.to_dict() == NotificationSettings().to_dict()


def test_catalog_notification_settings_execution_mismatch(host):
    workflow_id = "wf-catalog-exec"
    execution_id = "exec-catalog"
    with host.Session() as db:
        user = db.query(User).filter(User.id == USER).first()
        assert user is not None
        saved = catalog_notification_settings(
            user,
            workflow_id,
            settings=NotificationSettings(enabled=True, notify_on_pause=False),
        )
        assert saved.enabled is True
        assert saved.notify_on_pause is False
        db.add(
            WorkflowExecution(
                execution_id=execution_id,
                workflow_id=workflow_id,
                tenant_id=TENANT,
                user_id=USER,
                owner_id=USER,
                input_data=json.dumps({
                    "_atom_execution_scope": {
                        "tenant_id": TENANT,
                        "user_id": USER,
                        "workspace_id": WORKSPACE,
                    }
                }),
            )
        )
        db.commit()

    settings = get_notification_settings(workflow_id, execution_id=execution_id)
    assert settings.enabled is True
    assert settings.notify_on_pause is False

    with host.Session() as db:
        execution = (
            db.query(WorkflowExecution)
            .filter(WorkflowExecution.execution_id == execution_id)
            .first()
        )
        assert execution is not None
        execution.input_data = json.dumps({
            "_atom_execution_scope": {
                "tenant_id": TENANT,
                "user_id": USER,
                "workspace_id": f"{WORKSPACE}-mismatch",
            }
        })
        db.commit()

    settings = get_notification_settings(workflow_id, execution_id=execution_id)
    assert settings.enabled is False


def test_workflow_settings_malformed_enabled_disables(host):
    with host.Session() as db:
        workflow = Workflow(
            id="wf-malformed",
            name="Malformed Alert",
            user_id=USER,
            tenant_id=TENANT,
            configuration={"workflow_notification_settings": {"enabled": "false"}},
        )
        db.add(workflow)
        db.commit()
    settings = get_notification_settings("wf-malformed")
    assert settings.enabled is False


def test_workflow_settings_none_configuration_implicit_set(host):
    with host.Session() as db:
        workflow = Workflow(
            id="wf-none",
            name="None Alert",
            user_id=USER,
            tenant_id=TENANT,
            configuration=None,
        )
        db.add(workflow)
        db.commit()
    with host.Session() as db:
        workflow = db.query(Workflow).filter(Workflow.id == "wf-none").first()
        assert workflow.configuration is None
    set_notification_settings(
        "wf-none",
        NotificationSettings(enabled=False, notify_on_pause=False),
    )
    with host.Session() as db:
        workflow = db.query(Workflow).filter(Workflow.id == "wf-none").first()
        assert workflow.configuration["workflow_notification_settings"] == NotificationSettings(
            enabled=False, notify_on_pause=False
        ).to_dict()
        settings = get_notification_settings("wf-none")
        assert settings.enabled is False
        assert settings.notify_on_pause is False


class TestPhase31Notifications(unittest.IsolatedAsyncioTestCase):

    def test_notification_settings(self):
        print("\n--- Phase 31: Notification Settings Test ---")
        
        # Test default settings
        settings = NotificationSettings()
        self.assertTrue(settings.enabled)
        self.assertTrue(settings.notify_on_success)
        self.assertTrue(settings.notify_on_failure)
        self.assertTrue(settings.slack_enabled)
        print("✅ Default settings work correctly")
        
        # Test custom settings
        custom = NotificationSettings(
            enabled=True,
            slack_channel="#my-alerts",
            slack_mention_users=["U12345"],
            email_enabled=True,
            email_recipients=["test@example.com"]
        )
        
        self.assertEqual(custom.slack_channel, "#my-alerts")
        self.assertIn("U12345", custom.slack_mention_users)
        print("✅ Custom settings work correctly")
        
        # Test store/retrieve
        set_notification_settings("test-workflow", custom)
        retrieved = get_notification_settings("test-workflow")
        self.assertEqual(retrieved.slack_channel, "#my-alerts")
        print("✅ Settings store/retrieve works")

    @patch.object(WorkflowNotifier, "_send_slack", new_callable=AsyncMock)
    async def test_notify_completion(self, mock_send_slack):
        print("\n--- Phase 31: Notify Completion Test ---")
        
        notifier = WorkflowNotifier()
        settings = NotificationSettings(
            enabled=True,
            slack_enabled=True,
            slack_channel="#test-channel"
        )
        
        await notifier.notify_completion(
            workflow_id="wf-123",
            workflow_name="Test Workflow",
            execution_id="exec-456",
            results={"step1": {"status": "success"}},
            settings=settings
        )
        
        # Verify Slack was called
        mock_send_slack.assert_called_once()
        channel, message = mock_send_slack.call_args[0]
        
        self.assertEqual(channel, "#test-channel")
        self.assertIn("Test Workflow", message)
        self.assertIn("Completed", message)
        print(f"✅ Slack notification sent to {channel}")

    @patch.object(WorkflowNotifier, "_send_slack", new_callable=AsyncMock)
    async def test_notify_failure(self, mock_send_slack):
        print("\n--- Phase 31: Notify Failure Test ---")
        
        notifier = WorkflowNotifier()
        settings = NotificationSettings(
            enabled=True,
            slack_enabled=True,
            slack_channel="#errors"
        )
        
        await notifier.notify_failure(
            workflow_id="wf-123",
            workflow_name="Failing Workflow",
            execution_id="exec-789",
            error="Connection timed out",
            settings=settings
        )
        
        mock_send_slack.assert_called_once()
        channel, message = mock_send_slack.call_args[0]
        
        self.assertEqual(channel, "#errors")
        self.assertIn("Failed", message)
        self.assertIn("Connection timed out", message)
        print(f"✅ Failure notification sent to {channel}")

if __name__ == "__main__":
    unittest.main()
