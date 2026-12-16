# Check a workflow notification

The notification settings test uses the workflow’s completion settings. Running the test can post a real Slack message. Confirm the destination and get permission before using it.

Read `data.status` in the test response. An HTTP 200 means the test request was handled. Delivery to a recipient is a separate question.

| Status | What to do |
| --- | --- |
| `success` | All attempted channels accepted the test. Verify the post in the destination if receipt matters. |
| `partial` | Check `data.channels` before doing anything else. Repeating the whole test can duplicate a successful post. |
| `failed` | No channel confirmed acceptance. Follow the channel guidance below. |
| `skipped` | Check whether notifications, completion alerts and a destination are enabled. |

Slack acceptance requires HTTP 200 and a boolean `ok` of true, following the [Slack message response contract](https://docs.slack.dev/reference/methods/chat.postMessage/). For `rejected`, review the integration and channel configuration. For `unconfirmed`, inspect the destination before trying again. A lost response can hide a successful post.

For `not_configured`, check the workflow’s destination and the system Slack configuration. Email in this workflow notifier currently reports `unavailable` even if recipients are present. Use a verified channel for time-sensitive reviews. This test does not verify an employee’s mailbox connection, a scheduled run or a reviewer’s approval.
