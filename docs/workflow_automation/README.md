# Workflow Automation

The workflow editor requires the Full profile. For a self-hosted
installation, see [Enable workflow automation](../deployment/DOCKER_DEPLOYMENT.md#enable-workflow-automation).
For a source checkout, start the backend with `ATOM_PRODUCT_PROFILE=full`.
Only connected event triggers need an incoming event source.

## Route a message by topic

1. In **Workflow Automation**, choose **Topic Routing Starter** to open an
   editable draft.
2. Open **Classify topic**. Replace the sample text and categories with values
   that make sense for your workflow. A configured model is needed for the
   classification step.
3. Save the workflow, then choose **Execute Workflow**. The starter notifies
   you on the matching branch or asks you to review an unmatched topic.
4. Inspect the execution and choose **Download run receipt** to keep a record
   of which branch ran.

### Correct a category list

Enter one to 50 categories separated by commas. Each label can contain up
to 100 characters, including spaces. For example, use `quote review, service
request`. Remove a trailing comma or duplicate label before saving.
`Quote Review` and `quote review` count as the same category.

If Atom rejects an edit, the saved rule stays in place. Correct the indicated
step and save again. After renaming a category, update any connections that
compare its exact text and test both branches. Categories supplied by an
earlier step are checked when their values become available during the run.

### Check both branches before connecting actions

Keep the starter unchanged for the first run. The invoice request should
produce **Topic matched**. Under **Step Results**, check the classifier output for `billing` too.
A match alone cannot tell you whether the model chose the right category.

Return to **Classic View**, expand **Check topic routing before automating**,
and select **Open review example**. Save this separate draft under another
name and run it manually. The lost scarf message mentions the billing office
as a location. Expect **Review unmatched topic**. Neither draft contacts a
customer.

If either check fails, keep the workflow manual. Try more specific categories
or a different model and repeat both checks. Replace the examples with a
clear request and an unrelated message from your own domain before adding
connected actions. For example, a room booking and a report of a lost bag
near the booking desk should take different paths.

### Check ambiguous requests before enabling a workflow

Try these checks with internal notifications first. With categories
`quote review` and `service request`, “Please move the quote review meeting
to Friday” should take the unmatched path. The requested action is scheduling.
Reverse the category order and repeat. The destination should stay the same.

Try two equally important requests in one message, each matching a different
category. Atom asks the model to return `null` for that case. Connect the
unmatched path to a person who can split the work. A model can still choose
the wrong category, so check **Step Results** and keep approval on for
consequential actions.

### Route a missing field to review

Add a connection to an in-app review step with the condition
```text
is_missing(${classify.result.response_model_identity})
```
This connection runs when the field is absent or null. An explicit
`missing` identity status is present and needs its own review condition.
Use the Step Results to check the category and model before continuing.
This branch handles missing data regardless of the connector or topic.

### Run a local workflow-topic benchmark

Start with an installed local model that is loaded with a context window
of at least 16,384 tokens. Run the check from the repository root.

```bash
out=$(mktemp -d)
PYTHONPATH=backend backend/venv/bin/python scripts/acceptance/local_model_qualification.py \
  --workflow-topics --ollama-url http://127.0.0.1:11434/v1 \
  --model qwen2.5-coder:14b --out "$out"
cat "$out/report.json"
```

Use your installed model name. A pass requires all six synthetic cases to
return the expected category or abstention and the requested model identity.
This uses Atom's topic prompt and parser. Check the actual workflow branch
and approval separately before connecting actions.

### Send only one topic to a particular action

The starter sends **both billing and support** to **Topic matched**.
For a billing-only workflow, keep just `billing` in **Categories**. Test
a support request as well as an invoice request before replacing either
notification with a connected action.

To give each topic a different destination, keep both categories and
edit the condition on the existing matching connection. Add a separate
connection for the second topic. For the starter step named `classify`,
use these conditions.

| Destination | Connection condition |
| --- | --- |
| Billing | `${classify.result.result.category} == "billing"` |
| Support | `${classify.result.result.category} == "support"` |
| Manual review | `not ${classify.result.result.matched}` |

Replace the original broad match. Leaving it in place alongside a specific
condition can run both actions. Manual review here catches messages with
no matching category. A configured category without its own connection
can go unhandled.

Use the exact category spelling, including spaces. When you rename a
category, update its connection condition too. Start with notifications
to yourself and check the run receipt for each destination.

### Review a routing warning

The visual editor shows **Check topic routing** when simple connections
from a classification step overlap or leave a category uncovered. If you
see multiple actions, check whether you want them all to run. If a category
is unknown, compare the quoted label with the current category list,
including spaces inside the quotes. For a category with no route, add a
connection to its destination or remove the category if it is obsolete.

If the editor reports **multiple actions for unmatched items**, check
each connection that handles a missing match. An empty condition runs
for every item, including ones routed to manual review. For example, if
you want only the reviewer to receive an unclassified request, restore
the category condition on the other action. Save, reopen and test with
an unrelated request, then confirm only the review action ran.

Warnings are advisory. They do not change the workflow or block saving.
The check covers fixed category lists and direct connections using the
starter match flag or simple category equality. Dynamic categories and
custom expressions need separate testing. Run each case with internal
notifications and inspect the receipt before enabling connected actions.

### Test a message that mentions the right topic but asks for something else

“Please move the quote review meeting to Friday” asks for a schedule
change. In a synthetic test, DeepSeek Flash classified a message like this
as `quote review`. With the more specific labels below, it sent the
meeting request to review and recognized both business requests.

| Try this request | Expected category |
| --- | --- |
| Check the price and terms in my draft quote before I reply. | `check prices and terms in a draft quote` |
| Arrange service for our leaking pump. The quote was approved last month. | `arrange equipment service` |
| Move the quote review meeting to Friday. No changes to the quote are needed. | No match, send to manual review |

These examples used the workflow prompt through the OpenCode Go CLI.
Test your configured model with your own examples before enabling a
connected action. Check the category as well as the branch. A valid
category can still be the wrong choice.

### Editing a step

Each field updates the workflow draft as you type. **Done** and the close button
both keep those edits in the draft. To correct a value, reopen the step and
edit it before selecting **Save** in the workflow toolbar. Reopen the saved
workflow to check the change before running it.

## Create a follow-up goal

1. Open **Visual Builder**. Search for **Atom Goals** and select **Create Goal**.
2. Open the new step. Enter a title such as “Review workshop attendance” and
   a target date in `YYYY-MM-DD` format.
3. Choose **Done**, then **Save** in the workflow toolbar. Reopen the workflow in **My Workflows**
   to check the title and date before running it.

The step creates a goal in your Atom workspace when the workflow runs.
It needs no external connection. Each new run can create another goal.

Atom checks fixed target dates when you save an enabled workflow or start
a manual run. If you enter a date that does not exist, reopen the step,
correct the date and save again. The title stays in the draft.

If a step supplies the date, Atom checks the value when it reaches the
goal step. For example, a second goal can reuse the first goal's deadline
with `${first.result.goal.target_date}` when the first step's ID is
`first`. Test with representative inputs before enabling automatic runs.

## Check required inputs before enabling a workflow

For example, a school might use a calendar event's subject to decide whether
to create an enrollment follow-up or ask a coordinator to review the event.
Creating the follow-up requires a target date, even when its title comes
from the calendar.

| Action | Required inputs |
| --- | --- |
| Classify text | Text and at least one category |
| Create a goal | Title and target date |
| Notify the caller | Title and message |

When saving an enabled workflow or starting a manual run, Atom identifies
the step and any missing inputs for these actions. Supply the missing
fields and try again. The workflow API also accepts disabled drafts while
you gather the details.

An expression such as `${input.event.payload.subject}` counts as a supplied
value. Test with representative events to confirm that it resolves to usable
text. Check both branches and download the run receipt before relying on the
workflow.

## 📚 Quick Navigation

- **[Enhanced Workflow Guide](ENHANCED_WORKFLOW_GUIDE.md)** - Complete workflow guide
- **[Intelligence Engine](INTELLIGENCE_ENGINE.md)** - AI-powered workflow optimization
- **[Monitoring System](MONITORING_SYSTEM.md)** - Workflow monitoring
- **[Optimization Engine](OPTIMIZATION_ENGINE.md)** - Performance optimization
- **[Troubleshooting Engine](TROUBLESHOOTING_ENGINE.md)** - Debugging workflows

## 🔄 Workflow Types

### Structured Workflows (Queen Agent) ✨ Enhanced 2026
- **Blueprint-Based**: Predefined workflow templates
- **Conductor Agent**: 5 execution strategies (SEQUENTIAL, PARALLEL, HYBRID, ADAPTIVE, ROLLBACK_SAFE)
- **Workflow State Machine**: Validated state transitions with rollback support
- **Event Bus**: Event-driven workflow triggering with pub/sub
- **Workflow Templates**: Pre-built enterprise patterns
- **Use Cases**: Daily reports, data pipelines, CRM workflows
- **Guide**: Queen Agent User Guide

### Unstructured Tasks (Fleet Admiral) ✨ Enhanced 2026
- **Dynamic**: Agent recruitment for complex tasks
- **Flexible**: Adapts to task requirements
- **Enhanced Coordination**: Event bus + blackboard communication
- **Rollback Support**: Automatic fleet recovery
- **Use Cases**: Research, multi-step projects, cross-domain tasks
- **Guide**: [Fleet Admiral](../agents/fleet-admiral.md)

### Skill Composition
- **DAG Workflows**: Directed acyclic graph execution
- **Skill Chaining**: Connect multiple skills
- **Error Handling**: Automatic retry and fallback
- **Guide**: Skill Composition Patterns

## 🎯 Key Features

### AI-Powered Optimization
- **Smart Routing**: Intent-based workflow selection
- **Performance Tuning**: Automatic optimization
- **Error Recovery**: Self-healing workflows

### Monitoring & Debugging
- **Real-Time Tracking**: Monitor workflow execution
- **Error Analysis**: Automatic error detection
- **Performance Metrics**: Latency, success rate, resource usage

### Integration Support
- **40+ Platforms**: Slack, Gmail, HubSpot, Salesforce, etc.
- **Custom Skills**: Python and npm package support
- **Webhooks**: Trigger workflows from external events

## 🔧 Quick Start

### Create a Structured Workflow
```python
# Define blueprint
blueprint = {
    "name": "Daily Sales Report",
    "steps": [
        {"action": "fetch_sales_data", "source": "hubspot"},
        {"action": "analyze_data", "model": "gpt-4"},
        {"action": "create_chart", "type": "line"},
        {"action": "send_report", "destination": "slack"}
    ]
}

# Execute workflow
queen_agent.execute_blueprint(blueprint)
```

### Create an Unstructured Task
```python
# Fleet Admiral recruits specialists
task = {
    "description": "Research competitors and build Slack integration",
    "complexity": "high",
    "deadline": "2026-04-15"
}

fleet_admiral.execute_task(task)
```

## Start a workflow from Outlook events

In the workflow editor, add an event trigger and choose your connected Outlook or Microsoft 365 account. Choose **New email** or **New calendar event**, select **Connect event delivery**, then save the workflow. Both triggers can use one account. Each trigger has its own delivery registration and status.

The server needs a public HTTPS callback base in `ATOM_PUBLIC_WEBHOOK_BASE_URL` for provider delivery.

### Forward emails with a matching subject

1. Add and connect a **New email** trigger as described above. Use the Outlook account whose inbox should drive this rule.
2. Add **Outlook → Forward Email**, and connect it to the trigger. For **Message ID**, use `${input.event.payload.message_id}`. Enter the email addresses in **To recipients (List)** as comma-separated values, then select **Done**.
3. On the connection from the trigger to the forward action, select **Add condition**. Enter `${input.event.payload.subject} == 'invoice'` and select **Apply**. This expression matches the exact subject `invoice`.
4. Select **Save** on the workflow. Reopen the workflow to check the connection condition and recipient list. After a matching event arrives, review the workflow run for the forwarding result. **Provider accepted** means Outlook accepted the request. Recipient delivery requires its own confirmation.

Open **Executions** and select **View execution details** on the run you want to review. **Download run receipt** records the steps Atom observed, their statuses, and any recorded provider outcomes. When the subject does not match in this example, the run is marked **partial** and the receipt records the trigger without a forward step.

If you can edit the workflow, choose **Edit current workflow** from the run details. Enter a **Save reason** when saving the correction. Reopen the workflow to review the reason and revisions in **Change history**. The original run receipt stays available for review.

Connection conditions also work with other registered actions. The trigger and its event data, the condition, and the action each stay editable in the workflow.

Calendar change history covers a fixed calendar and time range. Atom shows **Coverage only** when that history cannot establish which missed events were newly created. Review the calendar before rerunning any work that may have been missed.

## Route work by topic

Add **Atom AI → Classify Text** between a trigger and the actions it can lead to. Set **Text** to a workflow variable, such as `${input.event.payload.subject}`, and enter the categories the rule can use. For example, enter `procurement, support`. The action returns a configured category or an unmatched result.

Give each category a specific name that describes the work it should route. In a synthetic test using Llama 3.1 8B through the actual workflow, a broad `compliance` category missed a request for a signed vendor insurance certificate. The narrower `vendor insurance certificates` category matched that request and a request involving a subcontractor’s liability certificate. Keep a review route for unmatched inputs. In the same test, a message about personal health insurance went to review.

On an outgoing connection, check the classifier's category against the label for that route. If the classifier's step ID is `classify`, a procurement condition is `${classify.result.result.category} == 'procurement'`. A separate review route can use `not ${classify.result.result.matched}`. Substitute the actual step ID in either expression.

For a training team, try two categories, `course enrollment` and `certificate corrections`. Start with a separate in-app notification for each route. Use a third notification for review.

| Example input | Expected notification | Connection condition |
| --- | --- | --- |
| Please add me to the June workshop. | Enrollment | `${classify.result.result.category} == 'course enrollment'` |
| My certificate has the wrong name. | Corrections | `${classify.result.result.category} == 'certificate corrections'` |
| Where can I park? | Review | `not ${classify.result.result.matched}` |

Use the **matched** flag for the review route. Avoid `not (${classify.result.result.category} == 'course enrollment')`. That expression can send a known second category to review as well as its own route. When the classifier returns no category, the expression can be unavailable and leave the item without a review notification.

Download each receipt and check which connection matched. When the classifier returns no category, both category comparisons should show `not_matched` and the review connection should show `matched`. If a connection shows `unavailable`, check the step ID and output field before enabling the workflow. A missing field is different from a classifier explicitly returning no category.

Choose the action for each route in the editor. Test matching, ambiguous, and unrelated inputs before enabling unattended execution. Open **Step Results** and expand the classifier to see the provider and model Atom routed to.

When available, `response_model_identity` compares the provider’s reported model with that route. A `verified` result means the identity matched the route under Atom’s model naming rules. It says nothing about classification accuracy. A `missing` result means the provider did not supply usable evidence. Older integrations may omit this field. Both cases can still route messages, so keep actions under review when you require verified identity.

If the reported model conflicts with the route, the step fails with `model_identity_conflict` and returns no category. Check the provider and model settings before trying again. This is a failed step, distinct from a successful classification with no matching category.

## 📖 Related Documentation

- **[Queen Agent](../agents/QUEEN_AGENT.md)** - Structured workflow automation
- **[Fleet Admiral](../agents/fleet-admiral.md)** - Dynamic agent coordination
- **Integrations** - Platform integrations

---

*Last Updated: April 12, 2026*
