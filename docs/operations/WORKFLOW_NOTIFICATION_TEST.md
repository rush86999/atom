# Check a workflow notification

The notification settings test uses the workflow’s completion settings. Running the test can post to Slack or send real email. Confirm the destination and get permission before using it.

Read `data.status` in the test response. An HTTP 200 means the test request was handled. Delivery to a recipient is a separate question.

| Status | What to do |
| --- | --- |
| `success` | All attempted channels accepted the test. Verify the post in the destination if receipt matters. |
| `partial` | Check `data.channels` before doing anything else. Repeating the whole test can duplicate a successful post. |
| `failed` | No channel confirmed acceptance. Follow the channel guidance below. |
| `skipped` | Check whether notifications, completion alerts and a destination are enabled. |

Slack acceptance requires HTTP 200 and a boolean `ok` of true, following the [Slack message response contract](https://docs.slack.dev/reference/methods/chat.postMessage/). For `rejected`, review the integration and channel configuration. For `unconfirmed`, inspect the destination before trying again. A lost response can hide a successful post.

## Enable workflow email deliberately

Workflow email starts off. If you enable it, existing workflows with email alerts selected can start sending to approved addresses. Review those settings before switching it on.

1. Configure the backend’s existing SMTP host, port, user and password. Use a server that supports STARTTLS. These SMTP settings are shared with other system mail.
2. Set `WORKFLOW_EMAIL_RECIPIENTS` to a comma-separated list of approved email addresses. This list applies across the deployment. Use only destinations authorized to receive alerts from every workspace on that deployment.
3. Set `WORKFLOW_EMAIL_ENABLED=true` and restart the backend and workflow workers with the same configuration.
4. On the intended workflow, set `email_enabled` to true and supply `email_recipients`. Choose the desired event switches. For an email-only test, disable Slack and enable completion notifications on a disposable workflow.

Atom checks the whole batch before sending. An invalid or unlisted address rejects the batch. Each distinct approved address receives a separate message using the spelling in the deployment list. The default failure and pause emails point reviewers back to Atom. Custom messages are sent as written, so leave private data out.

An `unavailable` email channel means deployment opt-in is off. For `not_configured`, check the SMTP settings, approved list and workflow recipients. For Slack, check its system configuration. A `partial` email result means some recipients were accepted. Check individual inboxes before repeating. The test confirms server acceptance only. It does not verify an employee’s mailbox connection, a scheduled run or a reviewer’s approval.

## Verify saved preferences after restart

For workflows saved in the database, Atom stores alert preferences alongside the workflow configuration. The test and background notifier read those saved preferences. For workflows saved only in the catalogue, Atom stores preferences separately for each user and workspace. A scheduled run uses the identity recorded when the run was created. Configure alerts with the account that schedules the work. A colleague sharing the same workflow can choose different recipients.

To verify a shared catalogue workflow, save different preferences with two accounts. Restart Atom and read the settings with each account. For a delivery check, use a one-time schedule with a local test inbox. Confirm the inbox receives one message for the scheduling account and none for the other account. Restart again and check for duplicates.

The full app mounts the settings API at `/api/notification-settings/api/notifications/{workflow_id}`. Use the workflow owner’s account. Read the current settings with GET before replacing them with PUT. Include the complete set of intended preferences, since omitted fields take their defaults. Pause alerts have their own `notify_on_pause` option.

To check persistence without sending a message, use a disposable workflow. Set `enabled` and `notify_on_pause` to false, then restart the app and sign in again. Verify both fields with GET. Leave the test action alone if either value has changed. For a confirmed disabled workflow, POST to the same path with `/test` appended should return `data.status` of `skipped`. Verify the workflow’s other configuration survived as well.
