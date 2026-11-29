# Durable task-admission approval continuation

Status: locally qualified at product checkpoint `83036f6ce814`; exact-head hosted checks and final review pending. The branch includes the merged source prerequisite `4904f170c119`. Advance Goal10 and never-autonomous exceptions without broadening graduation authority or weakening existing receipt guards.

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

## Lifecycle repair checkpoint

The unchanged four lifecycle negatives now pass alongside19 warm continuation controls (23 passed on Python3.11). A task permission uses the existing keyset startup/maintenance drain by exact action kind; it never invents an information answer. Rejection and elapsed deadlines settle the same waiting job/execution with exact binding guards. Both mounted decision aliases pass; nine surface/current-authority/write-failure controls pass. The existing information/workflow/goal/job consumers pass118 neighboring controls.

The real pre-work task gate previously returned before the canonical execution recorder, leaving no AgentExecution row. The existing SQL recorder is now callable without memory, episode or graduation work and records the original admitted execution as waiting. Later completion updates that row. Nullable tenant is retained as supplied rather than invented as a default. No schema or runner was added.

Two actual-OS-process cases pass: an approval committed before a crash-before-claim resumes the original job/execution once through bounded startup, while a crash-after-claim becomes uncertain after verified owner death and is never resent. A second restart is inert. Actual GenericAgent/structured-response consumers and public routes run; authentication/model transport and elapsed interactive wait are controlled. This is not full-app boot, live provider, PostgreSQL/multi-worker or day-scale qualification. Cross-version, additional race/fault controls, CI registration and exact-head hosted acceptance remain open.

## Expanded local qualification

The current Python3.11 gate passes119 controls:52 task-permission/public-surface/transaction/process controls and67 CI-preservation controls (625 generated status-shell cases deselected locally, retained for hosted CI). This includes three actual-process cases, with two competing startup consumers executing once; single-tenant NULL/default approval/rejection/expiry/recovery; original audit deletion/material races; rejection cleanup against a coherently changed fingerprint; and peer-owner changes during recovery.

A lost job finalization no longer leaves a verified-dead owned task permanently running: recovery records an uncertain job, retains the terminal execution/output, and never redispatches. The terminal execution alone does not certify the missing final outcome. The real claim/terminal helper losing its confirmation still needs response-identity qualification. A monitored Python3.14 broader gate is running; exact-head hosted acceptance remains open. CI registration is additive and preserves every previous command/environment and required lane.

## Public memory, execution and legacy-compatibility repair

Later public probes exposed duplicate facade memory recall before policy, changed canonical-execution material still dispatching, and private unexpected-error logging/incomplete uncertainty. These negatives are frozen at55480e4ad and28e155370, separately from the prior241-control cross-version gates. The repair delegates memory and learning to GenericAgent after admission, fences canonical execution material in the existing job claim, and uses safe typed uncertainty plus atomic job/execution disposition. Completed replay retains original identities.

Valid old pre-work waits omitted the execution row. They now restore only the original reserved id under independently verified original admission and exact job/review scope. Restoration carries explicit provenance and the original job start time; unique-key races and losing job claims roll it back. A missing row after an owned claim is not permission to repeat work. A real separate-process decision/crash/startup case passes for that old shape.

Controlled Python3.11 checks:31 new/public/legacy controls;44 shared neighbors;18 selected wrapper/migration controls; the legacy actual-process and CI-preservation pair2 passes. A wider run passed84 controls and retained5 failures, all reproduced at frozen28e155370 with identical identities. Two existing legacy tests used the obsolete SessionLocal fixture rather than the actual context seam; correcting that seam retains their original assertions and makes both execute. Full cross-version, final source-bound evidence and hosted qualification remain required. No app/Goal10 completion claim is made.

## Decision caller follow-through (2026-11-29)

The source/ownership predecessor PR1082 merged as `4904f170c119`; its tree matches the independently qualified PR head. Post-merge Docker passed; post-merge CI is still being observed separately.

Runtime `35ed2838f` passed 261 controls on each Python 3.11 and 3.14 with 5,532 monitored source files unchanged. This is a bounded checkpoint, not completion of this work order. Tracing the remaining real callers found seven further failure-first cases, frozen in `0821aafb3`: shared-service/governance/messaging decisions did not trigger the original job, optional notification failure interrupted durable settlement, and approval-caller cancellation aborted the running continuation. Their original private negative capture is retained; no raw logs are published.

The draft successor makes notification delivery best effort, wakes real durable task admissions from the shared decision service only after its transaction closes, and shields the winning registered continuation from caller cancellation. The seven exact controls pass on 3.11; expanded cross-version and existing approval/workflow regressions are in progress. Explicit cancellation, fast messaging acknowledgement, replay through the shared service and current-authority/deadline twins still require qualification before acceptance. No new table, runner, migration or live model/provider operation is introduced.

### Decision-caller qualification readback

The expanded checkpoint at `41846ed6d` passed 313 controls on each interpreter (3.11:349.27s;3.14:364.78s), with all 5,533 monitored Python sources unchanged. These gates include actual task/information OS-process recovery and existing intervention/workflow callers;625 generated CI-shell combinations remain delegated to hosted checks.

Three further retained negatives at `c86c2e86b` cover service replay, messaging fast acknowledgement and explicit stop settlement. Their draft successor passes22 task/stop controls on3.11: same-reviewer replay retains the original decision, messaging acknowledges only after winning admission is registered without waiting for transport completion, and confirmed local registry cancellation joins the existing stop transaction via the existing finalizer's optional caller Session. No second commit/writer occurs under the stop lock. One exact process-owner snapshot is prepared before the claim and reused, rather than comparing two independently stamped wall-clock values. Raw negative/draft/positive logs stay private.

Still required before acceptance: cancellation-after-effect/receipt-failure recovery, live-versus-missing local task ownership, current-authority/deadline/replay negatives, expanded cross-version gates and exact-head hosted qualification. OpenCode Go GLM's bounded public-only review timed out without a verdict; no review success, quota exhaustion, retry or fallback is claimed.

### Local ownership after lost cancellation receipt

The retained cancellation/receipt-loss twin at `955ad169a` is1failed/1passed on3.11: confirmed cancellation can lose its receipt transaction, and process liveness alone then leaves a missing local task running forever. The draft successor records the server-generated registry task ID with the same durable claim. The guarded synchronous claimant registers its candidate before commit; readiness/transport follow only a winning commit, and a losing/unknown child unregisters on return. Existing maintenance may classify a missing/ended task as interrupted only under verified SELF process ownership and this exact typed task-admission identity. Other process/host/legacy claims retain OS-liveness behavior; mismatched live registry entries are preserved.

Forty-nine task/stop/information-recovery controls pass on3.11, including confirmed cancellation, lost receipt recovery, caller loss, prompt messaging acknowledgement, same-decision replay and live/foreign registry twins. The uncertain recovery never re-dispatches. These controls do not certify physical termination of external effects. Broader cross-version and hosted qualification remains required.

### Expanded caller audit and finalizer peer readback

At `c26c0fba9`, the larger unchanged-source gate finished432passed on3.14 and431passed/1failed on3.11,625deselected on both, with5,534 monitored Python files unchanged. The one failure is the compile-only `test_claim_fence_traces_semantic_postgresql_jsonb_cas`, independently reproduced at exact baseline `28e155370`. The supported3.11 environment uses SQLAlchemy2.0.23;3.14 uses2.0.45. The older dialect still supplies JSONB-typed binds but does not render the cast text the assertion required. The successor checks actual JSONB dialect bind types in both and preserves the exact cast assertion when `render_bind_cast` requests it, per [SQLAlchemy's documented cast contract](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#sqlalchemy.dialects.postgresql.JSON.render_bind_cast). No production predicate/type, dependency, test skip or PostgreSQL runtime claim changes.

A further real committed-peer negative is frozen at `6c0af9187`: the SQL finalizer CAS loses correctly, but ORM evaluate synchronization can make its cached object appear cancelled, falsely certifying settlement. The successor disables synchronization for this conditional update and uses fresh scalar-column readback, including original agent/execution/physical tenant checks. The cancellation consumer requires a known terminal disposition. Material, execution, agent and tenant peer twins preserve their winners; an unchanged-identity interrupted job is reconciled uncertain without re-dispatch. These four twins plus the JSONB compile guard pass on both interpreters (5passed/6deselected each); expanded successor qualification is still pending.

Post-merge source prerequisite4904f170c119 now has successful CI46233226713 and Docker46233226635. This closes that controlled source delivery's main-CI follow-through, not live connector or whole-app qualification.

### Real GenericAgent diagnostics, rather than a facade-only double

The source292 expanded gate finished435passed/1failed on both interpreters,625deselected, with all5,534 monitored Python files unchanged. The one new regression was the established stale-live-dispatcher status projection. Its successor restores truthful live-peer status while refusing another execution's terminal success; the cancellation consumer still refuses active status as unverified settlement. The existing live winner control and a new foreign-terminal companion both pass in the targeted gate.

Real privacy negatives are retained at `ce4708fb6`: pending/approved task text reaches incidental logs, and an actual `_react_step` exception reaches logs and stored output. The older GenericAgent.execute-double control passed and therefore did not cover this path. The optional governance SQL-error/traceback negative is retained at `aa27344d2`; its business result remains successful but private parameters leak through diagnostics.

The draft successor removes two incidental task-content log echoes, keeps full saved instructions and model-loop input unchanged, reports fixed ordinary failure copy without raw provider text, and changes42 caught-exception log/trace positions in GenericAgent to class-only diagnostics without exception tracebacks. It reuses the existing safe-class pattern; no logger engine, regex classifier, routing/policy change or input flattening is added. This is a cross-caller observability change. Actual pending, approved success, real model failure, optional SQL-governance failure, caller-loss, messaging, replay and peer-stop controls pass17/17 on both interpreters. Successful business output remains verified despite optional governance recording failure, and the OperationalError class remains observable without its raw parameters.

Two constructor-only legacy direct-agent controls remain2failed/94deselected, matching exact28e155370 baseline and the same blocked-versus-failed assertion. They are refused before reaching model code; no guard was weakened to manufacture coverage. Real public approved-loop controls provide the relevant privacy proof. These legacy failures remain disclosed, not deleted, skipped or xfailed. Broader successor cross-version and hosted qualification still remains before acceptance. No arbitrary third-party tool-error payload, live provider, full-app privacy, day-scale or whole-goal claim is made.

### Final local qualification at83036f6ce814

The expanded source-monitored gates pass **441 controls on Python3.11 and3.14**, with625 generated CI-shell combinations deselected locally and retained for hosted qualification. All5,534 monitored Python files remained unchanged and their content matched Git. The [sanitized evidence packet](../../acceptance/evidence/agent_task_approval_continuation_20261129/README.md) lists35 source objects and six artifact objects plus its containing manifest; raw logs, worlds and original negatives remain private. Ordinary live-peer projection, foreign-terminal refusal, actual Generic privacy paths and existing intervention/workflow/information consumers are included in the green gates.

No full app or Goal10 acceptance follows from this slice. Live model/provider/identity operation, PostgreSQL runtime/soak, multi-worker qualification, arbitrary mid-tool restarts, third-party tool error payloads and day-scale operation remain open. The prepared prompt web-acknowledgement successor still needs a real UI baseline. Exact-head hosted CI and final review must precede merging; documentation-only evidence changes do not require replaying the unchanged runtime gates.

## Withheld alias same-decision reconciliation — November29

The web successor's actual mounted request-loss probe found that the alias route's ordinary terminal-action400 guard rejected a same-decision durable AgentJob replay before the shared typed consumer. Original work completed once, but reconciliation was unavailable. Two retained parent probes cover approved/rejected replays and preserve the original reviewed timestamp/reviewer, job and execution. The guard exception is limited to the same decision on a durable task-job binding; current-authority/material checks and the shared receipt reconciliation remain authoritative. Ordinary terminal-action400 and opposite decisions are not broadened. The prior PR1085 head must not be merged based on green old-head checks. Targeted cross-version and exact new-head hosted verification remain required.

Alias repair source `7094d92e15fa` now has120 compatibility passes on each interpreter plus6 final same-decision/current-authority/opposite-decision controls on each. The [safe replay packet](../../acceptance/evidence/agent_task_approval_alias_replay_20261129/README.md) preserves its negative source and original receipt assertions. Old0a hosted CI was cancelled only after GitHub confirmed it was superseded by the repair head; no old green is inherited. Final exact evidence-head hosted checks/review remain required.
