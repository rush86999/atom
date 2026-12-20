# Qualify a model for a workflow classifier

Enable **Require a qualified model** on a classifier in Workflow Builder and save it. Atom pauses that classifier for review if current evidence is unavailable. A workflow recheck uses the saved definition and the configured categories for that exact step.

## Prepare a campaign

Add the server-owned profile to the installation benchmark registry (configured through `ATOM_EMPLOYEE_BENCHMARK_FILE` when using a custom registry). Set the profile’s tenant, workspace, workflow ID, saved definition digest, and classifier step ID. Use the classifier’s exact category order in `task_scope.decision_options`. Supply the rubric and contract versions, the minimum accuracy, and the SHA-256 of canonical JSON for the dataset. Canonical JSON uses sorted keys, UTF-8, and separators `(",", ":")`. The dataset must include one to sixteen cases, with every label represented and at least one case whose expected category is null.

Use the execution ID from the paused review and the authorized provider’s concrete model build. Use the exact build reported by the provider. A route alias or a label that only ends in a month and day does not verify which build served the request. The preview validates the frozen review, registry, dataset binding, and provider policy. It prints the selected route and case count. It makes no model calls and writes no campaign record.

```bash
cd backend
python -m core.workflow_qualification_campaign_command \
  --execution-id '<paused-execution-id>' \
  --provider '<provider-id>' --model '<model-id>' \
  --expected-build '<concrete-served-build>' \
  --dataset '<local-json-file>' --campaign-id '<stable-campaign-id>'
```

Append `--execute` when the preview matches the intended run. The command makes at most one attempt per case, uses the same classifier prompt as the workflow, and checks that the saved target, profile, and provider policy still match. It leaves the workflow paused. After evidence is issued, the original reviewer can select **Check again** in Approvals.

The campaign ID enables exact replay without another set of model calls. An interrupted campaign can remain reserved for operator investigation. Successful passing evidence from this command expires after one day. Use synthetic cases or material that the provider is authorized to receive.

## Run a generated classifier

A generated design can use a single qualified text classifier on its own or after one scheduled or connected event trigger. Review and deploy the design before running it. Supply input as a JSON object with a non-empty `message` string. Scheduled runs use the message supplied with the schedule. Generation and deployment do not start a run. Open a deployed event design and select a connection and its matching event. Enter one source text field and select **Enable event**. Only future matching events are admitted. **Disable event** stops new event runs. You can still run the deployed workflow manually.

A generated run pauses for evidence and appears in Approvals like a classifier saved in Workflow Builder. Preview the campaign using that execution ID. If the deployment changes while a reviewer is waiting, use the new deployment and its current qualification evidence.
