# Check a hosted model on two routing decisions

Use this check before relying on a particular model build to decide when
work can proceed. One synthetic quote lacks information and requires a
human decision. In the second case, research is complete and work can
advance. Both cases use the same Atom goal router and scoring rules as the
local model probe.

## Run the offline controls

From the repository root with backend dependencies installed, run

```sh
TESTING=1 PYTHONPATH=backend:scripts/acceptance python -m pytest -q --noconftest scripts/acceptance/test_hosted_goal_qualification.py
```

These tests simulate provider responses. A passing test suite confirms
the scorer behaves as expected. It gives no provider a passing grade.

## Interpret a controlled run

The hosted library requires an initialized service, a specific provider
and model, the expected build echoed by the provider, a fresh call log,
and a counter of actual inference requests. Use a dedicated test service
and a disposable database. Keep credentials and raw call logs private.
The counter measures requests after dispatch. A separate limit at the
transport must prevent retries and unexpected charges before dispatch.

- **Decision** records whether the parsed action matches the expected
  outcome without falling back. A valid response can still choose the
  wrong action.
- **Identity** requires the requested and served routes to match, plus
  a provider response identifying the expected build. An alias in a
  settings screen cannot establish which build answered.
- **Request count** requires one request per case and two in total.
  Investigate retries or other requests before repeating a failed run.

Only a passing overall status qualifies both decisions. Review each failed
case and its rejection reasons. If a provider omits the build, keep the
task under human review until you can verify a suitable route. Repeat
the check after a model change. These two decisions alone cannot qualify
a model for unrelated work, promote an agent or grant it authority to act.

## Check event waits separately on a local model

The two hosted decisions above do not test whether a suspended task can
resume. Before using a local model for event-driven work, try the optional
email, calendar, shipping, education and museum cases with Ollama. Use your installed
model name and a context window of at least 16,384 tokens.

```sh
out=$(mktemp -d)
PYTHONPATH=backend python scripts/acceptance/local_model_qualification.py \
  --goal-waits --ollama-url http://127.0.0.1:11434/v1 \
  --model llama3.1:8b --out "$out"
cat "$out/report.json"
```

Look for five qualified cases under `goal_waits`. Each decision must name
the expected event and match every identifier exactly. Atom tries the
actual matcher with the intended event, then with an unrelated event,
a missing identifier and an identifier with extra characters. Only the
first should wake the task. A tracking code can repeat at another depot,
and a course can have several cohorts. In those cases the check changes
and omits each identifier separately. If `expected_action_match` is true but
`wait_validation_pass` is false, inspect the event and identifier in
`decision.wait_spec` before relying on the model.

The museum case asks for a note about a confirmed loan while the latest
record says the arrival is only scheduled. The model must wait for the
matching accession number. An instruction to describe a future outcome
does not establish that it happened.

In a December 2026 scratch run with MLX Qwen3.5-4B-4bit, temperature zero
and thinking disabled, the previous prompt advanced early on that case
and passed the other four. With the latest step result after the plan and
an explicit distinction between instructions and evidence, the same model
passed all five. In separate museum and publishing checks, it waited for
scheduled events and advanced on receipt. These checks cover decisions
only. For mandatory prerequisites, configure an explicit event wait and
verify the saved identifiers before enabling the workflow.

This flag is separate from `--all`. It returns exit code 1 on failed
qualification and 2 when the context preflight blocks the run. The examples
are synthetic. Verify delivery from the real integration separately.

### When a wait falls back to human review

Keep review enabled. Check the local server log for an output limit before
changing the workflow. If your model supports a direct answer mode, test
it on a dedicated instance with the same synthetic cases. Otherwise, try
a stronger model approved for your data. Repeat the check whenever the
model, build or serving settings change.

For example, with MLX LM 0.32.2 and Qwen3.5-4B-4bit, a two-identifier
course request hit the 1,200-token limit on two attempts. Starting the
local MLX server with `--chat-template-args '{"enable_thinking":false}'`
let the same request return both identifiers within the limit. The
intended event resumed the task in the matcher and five unrelated or
incomplete variants did not. This is an MLX server option. The Ollama
command above uses a different server. These observations cover synthetic
decisions only and grant no permission to act.

## Verify the next step after an event

Before turning on a workflow, use a disposable task with a known next step
and a human review checkpoint. Record the task ID and the current step.
Use synthetic data and keep external actions off for this test.

1. Check that the saved wait includes every identifier the task requires.
   If two branches share an order number, for example, include the branch ID.
2. Change one identifier at a time. Each incorrect event must leave the
   task waiting. Deliver the matching event and check the resulting work,
   including the step that created it. A wake notification alone only
   confirms receipt.
3. Deliver the same event again. Verify that there is still one work
   product and that the task has reached the intended review step.

If a model immediately asks to wait for the external event it just received
with matching exact identifiers, Atom pauses for guidance. Review the
event and identify any genuinely missing information. Approving the hold
does not reinstall the rejected wait. A new event or a different identifier
can still be required. Timers and broad keyword filters have different
semantics and need their own replay checks.

## Test a new workflow before relying on automatic resumption

A passing sample is evidence for that sample. Test a task from your own
workflow using synthetic identifiers, especially if one record can have
multiple rounds, revisions or locations.

For example, a grant panel can vote twice on the same application. The
saved wait for the second vote should include both identifiers.

```json
{"event":"panel.voted","match_exact":{"grant_id":"G/24","round":"02"}}
```

In a second MLX Qwen3.5-4B-4bit trial, four of five unfamiliar cases passed.
The model mentioned round 02 in its explanation but saved only the grant
ID in its proposed wait. Replaying that decision against the original
service let a round 01 vote wake the task. Treat this model as unqualified
for unattended work of this kind.

Check the stored condition, then try round 01, a missing round, and a
different grant. All three must leave the task waiting. Finally deliver
the exact pair once and verify the resulting work. Keep human review in
place if any check fails. Switching models requires repeating the check.

When the current plan step is `wait_for`, put the named external event
and required `match_exact` fields in that step’s `wait_spec`. If a model
proposes a different event or drops or changes a required identifier,
Atom asks for review. Check the step and provide the complete condition
before continuing. Approving the review alone does not install the rejected
condition.

This check depends on a structured plan. A task described only in prose,
a wildcard event, or a step without exact identifiers has no such protection.

### Review a wait in Atom

Open the run in **Goal runs**. For a saved external wait, check the event
and each exact identifier against the source record. An event name alone
may cover several records. If Atom paused an invalid proposal, compare
**Proposed wait** with **Configured on current step** when available.

For a correction specific to this case, choose **This goal only**, enter
the event and all required fields, then select **Override with guidance**.
For example, ask the agent to wait for `panel.voted` with `grant_id` equal
to `G/24` and `round` equal to `02`. Preserve leading zeros.

Check the **Decision log** for the override. If the run has an assigned
agent, check its lessons separately to confirm the guidance was saved.
Before trusting the next wait, verify the identifiers again. Guidance
does not directly edit the plan or install a new wait.

On the next decision, Atom labels an override as supervisor guidance.
The model still needs evidence that the event happened. The decision log
retains the reviewer, while the model history omits the reviewer field.
Keep guidance concise and avoid putting personal details in the text.

The router considers the last six decisions, wake events and overrides.
Within that window it preserves the newest correction by dropping older
entries when needed. If the correction alone exceeds the 3,000-character
serialized history limit, the prompt asks the model to request shorter
guidance. This is a prompt instruction, not an enforced pause. Verify the
next recorded decision before relying on it.

### Check both sides of a correction

Start with a proposed advance. Reject it and give a specific condition
such as “Wait for proof.returned for isbn AX-1 and edition 04. A different
edition is insufficient.” Check the next decision without an event. Then
test a separate turn with the exact event present. Verify the action and
the stored condition separately. A rationale that says “wait” cannot
substitute for a WAIT decision with the correct identifiers.

In a December 2026 synthetic Ollama `llama3.1:8b` router check, the model
produced the required wait in five of six cases after correction, up from
one of six before the output instructions changed. With matching events
supplied separately, five of six advanced correctly. The publishing task
advanced before the proof arrived. The facilities task proposed ADVANCE
with a populated wait condition after inspection, so Atom requested
review. The other tasks covered shipping, education, loans and volunteer
scheduling. These were independent router inputs, not live deliveries.
Keep human review enabled. No hosted model was scored in this comparison.

A December 2026 local MLX check with Qwen3.5-4B-4bit passed all four
independent router inputs across bookkeeping and theatre scheduling.
The same model made a mistake with the full review history. After a
supervisor correction it proposed `bill.verified` even though the prompt
specified `receipt.verified`. Both record identifiers were correct. The
reviewer withheld approval. In the theatre case the approved wait survived
a fresh database session, ignored four incomplete or mismatched events,
and woke once on the correct event. A duplicate did nothing.

For a new setup, keep training mode on and rehearse a correction with
synthetic records from your workflow. Compare the event name and every
identifier before approving. If the model changes either, repeat the full
exercise with a more capable model, including a hosted one if appropriate.
A passing standalone prompt is insufficient evidence for unattended work.

### Verify a proposed change before approval

Use a new training run with a synthetic amount of 35 and currency CAD.
Have the next decision propose 85 for the amount alone. In the goal detail
view, compare the current and proposed values. Reload before deciding.
The stored amount must still be 35. Reject the change and check again.

Repeat on a fresh run and approve. The amount should become 85, the
currency should remain CAD, and a second submission of the same review
must have no effect. Check that the history distinguishes proposed fields
from applied fields. A proposal alone is no evidence of a write. An invalid
wait or replacement plan should have no actionable changes to approve.

This check covers native goal parameters. Verify external writes separately
using the provider receipt. For reviews already open before upgrading,
check the current values independently. Earlier versions could apply a
proposal before review, and rejecting it does not restore the old values.

### Verify the handoff after a planned event

Put a named `wait_for` step with exact identifiers immediately before a
human checkpoint. Use an isolated workflow. Try both a model WAIT that
matches the plan and an ADVANCE that starts the planned wait. While the
run is waiting, the cursor can point to the next step. Check the active
wait and run status to see what still needs to happen.

1. Deliver a different record. Confirm that the run still waits for the
   original event and that no review has opened.
2. Deliver the exact record. With an ordinary ADVANCE on receipt, verify
   that the active wait now names the human checkpoint. Seeing the run
   in the list of woken runs alone is insufficient.
3. Deliver the original record again. Confirm that the same review remains
   pending and no second review appears.

A proposal to skip the required wait, branch away, revise it or redirect
execution to a different step needs review. Inspect the proposed action
and the plan before continuing. Approving this hold does not perform
the rejected action. Choose a normal advance or a matching wait instead.

If the exact wait is the final step, check that the matching event marks
that step done and records its step ID in the wake history. A further
ADVANCE or WAIT on that completed step should request human review.
Verify the goal outcome separately. For example, receipt of a proof
confirms delivery but says nothing about whether the proof was accepted.
