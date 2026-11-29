# Durable task-admission approval continuation

Status: reproduced on main `e9f5b90ec`; implementation/qualification open. Advance Goal10 and never-autonomous exceptions without broadening graduation authority or weakening existing receipt guards.

## Observed boundary

The real GenericAgent entry and mounted run route create one durable pending task review under a configured never-autonomous rule, before any model call. After its interactive waiter ends, HTTP202 names the original job/execution. The later public approval returns200 and persists `approved`, but continuation reports `handled:false` / `advanced workflow action has no step_id`. The original AgentJob remains `waiting`.

`test_agent_job_task_approval_continuation.py` reaches that actual assertion. Its first uncommitted draft incorrectly expected200 rather than202 and assumed execution identity was an AgentJob column; that private draft is not a product failure. The corrected baseline uses the existing persisted payload. Raw logs remain private.

## Product contract

- Resume the exact original durable job/execution with its saved full task and parameters. No second run, replacement job, fabricated information answer or new execution is a continuation.
- Approval is permission, not completion. Distinguish decision, admitted/running continuation and verified outcome. All later tool/action approvals, budgets, maturity and sandbox controls remain enforced.
- Survive caller/process loss, including a crash after the decision commits but before wake. The recorded decision is a durable trigger; startup/bounded maintenance must reconcile without another approval or busy polling.
- Rejection, cancellation, expiry, stale material and changed authority cannot revive work. Preserve peer edits and original receipts.
- This family is pre-work task-level never-autonomous admission. Arbitrary mid-tool approvals cannot be treated as safe task restarts; their checkpoints/effects retain separate requirements.

## Engineering contract

1. Trace both approval surfaces, governance/direct callers, Generic/Meta task admission, information waits and recovery. Route by exact action kind before workflow fallback; arbitrary execution ids are not authority.
2. Reuse AgentJob/AgentExecution, HITL validation, waiting-job CAS, trusted admitted context and dispatch/finalization. No new table, queue, runner or write engine.
3. Validate and transactionally claim the exact reviewed action/job material and current actor/reviewer/agent authority. Policy/profile/task changes require fresh review. Status alone is not an authorized receipt.
4. Execute saved full task material, not truncated review text. Rebuild the original trusted namespace from admission evidence; request parameters cannot inject scope/reviewer/continuation fields.
5. Deduplicate by original action/job/execution and current wait receipt. Persist an owned continuation before model/effect work; a losing consumer executes nothing. Never hold a database transaction across awaits; unknown effects are not retry permission.
6. Reuse existing recovery/maintenance for decision-before-wake and claim interruption. Preserve the original deadline and cancellation. Keep errors/receipts/logs free of raw SQL, credentials, provider text and private task/source contents.

## Required qualification

- Frozen negative and unchanged public positive to one controlled completion on the same job/execution, one model/effect dispatch.
- Both mounted decision surfaces and real reviewer/receipt writer; information-wait, workflow and goal-run continuations unchanged.
- Duplicate/racing continuation; changed policy/task/receipt; foreign scope; inactive/demoted reviewer/actor; disabled/replaced agent; rejection/cancellation/expiry: zero unintended work and preserved peer winner.
- Fresh-process recovery after decision-before-wake and owned-claim interruption, using bounded existing maintenance. No fabricated task, authority or deadline.
- Ordinary approval/status UI when the surface changes; focused/affected gates; exact-source safe evidence; additive CI registration; fresh exact-head review/checks before merge. No complete Goal10/app claim from this slice.

## Established practice and repo decision

[Temporal message handling](https://docs.temporal.io/handling-messages) highlights state-dependent handlers, concurrency and deduplication. [Microsoft durable external events](https://learn.microsoft.com/en-us/azure/durable-task/common/durable-task-external-events) documents durable waits, asynchronous delivery and duplicate-event handling. A recorded decision should therefore identify durable work, rather than certify its completion.

Atom already has persisted job/review and conditional-claim mechanisms. Reuse them instead of adding either framework. The acknowledgement, continuation claim and eventual outcome remain distinct and tied to original identity/current authority.

Controlled development only: TESTING=1, owned scratch DB, doubled model/provider transport. No live account/credential/spend/send/download/deployment authority. Retain original negatives privately; publish safe source-bound summaries.

## Remaining lifecycle baseline

At runtime64be031e6, four controlled public-route probes fail: boot drain omits approved task permissions, rejection leaves the original job/execution waiting, elapsed task approval is written instead of expired before decision, and a verified-dead task continuation claim is omitted from reconciliation. All four negatives are retained privately; no model/provider transport is live. The warm continuation's19-control gate passes separately. This checkpoint freezes remaining work, not family acceptance.
