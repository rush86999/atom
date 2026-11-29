# Prompt task-decision acknowledgement in the web app

Status: prepared successor; source-diagnosed only, no new browser result claimed. Continue after the durable task-admission family's current source/evidence ownership is reconciled. This advances the web-first long-running-task goal, not completion of Goal10 or the app.

## Why this remains necessary

`GlobalChatWidget.handleHITLDecision` awaits its decision POST before clearing the approval banner and showing confirmation. The typed task consumer's default preserves completion-awaiting compatibility for existing callers, while messaging explicitly requests a registered-admission acknowledgement. Caller-loss shielding protects work, but it does not by itself prove that the browser promptly distinguishes permission recorded, work running and final outcome. A task that may wait days must not depend on keeping that decision request open.

This is a source observation, not a retained user-boundary failure. First capture the exact served frontend/backend revision with controlled blocked transport and inspect the real decision request, visible state and same original job. Do not invent a browser baseline or rerun unrelated accepted journeys.

## Product outcome

- A valid task approval promptly confirms the recorded decision and, only after a verified winning claim, shows that the original work is continuing. It never labels scheduled/running work complete.
- Show the original job's progress and eventual outcome. Reload or a disconnected approval request must not create another job, execution or decision.
- If confirmation is unknown, show an honest reconciliation state and inspect the original operation. Do not invite blind repeated approval/execution.
- Rejection, expiry, stale/changed authority or unavailable proof dispatch no work. Keep domain exceptions and all later action/tool approvals, budgets and maturity controls.
- Disable duplicate decision intent while submitting for usability; server authority, receipt identity and CAS remain authoritative.

## Engineering patterns and boundaries

Trace GlobalChatWidget, the approval queue, api-client response normalization, both mounted decision routes, the shared intervention service, typed HITL bridge and existing job-status/event consumers before editing. Reuse the existing registered-readiness path and original identifiers rather than adding a queue, runner or alternate decision engine. Preserve ordinary non-task intervention semantics and atomic goal checkpoint decisions.

A request-independent continuation is distinct from a successful completion. Avoid holding the decision route open for the model/effect lifecycle when the consumer can truthfully acknowledge durable admission. Do not pass caller-supplied scope, reviewer, execution or continuation flags into trusted context. Preserve optional-notification isolation and unknown/no-repeat outcomes.

All worlds must be owned scratch worlds with TESTING=1 and explicit scratch databases. Before any acceptance-world launcher, verify its configured storage guard and mounted volume; never recreate an empty local worlds tree. No real provider, credential, spend, vendor send, deployment or user database operation is authorized by this work order.

## Decisive user-boundary twins

1. Hold controlled transport after admission. The actual decision response and UI confirmation arrive before transport release; the job is honestly running and no final-success message is shown.
2. Release transport: one original job/execution reaches one durable result. Reload retains it; same-decision replay does not execute again.
3. Disconnect the decision caller after decision/claim. The registered work finishes independently, and a fresh UI read finds the original outcome.
4. Reject/expire/stale authority and changed task material: no transport dispatch. Repeated click cannot create a second receipt or callback.
5. Lose confirmation or a downstream notice: the UI distinguishes committed decision from unverified outcome and reconciles the original operation without replaying effects.
6. Keep existing workflow/goal checkpoint and ordinary approval profile/role twins unchanged. Reuse already source-compatible evidence; do not replay closed authentication, account-return or unrelated canvas lanes.

Commit and push a coherent checkpoint, retain inspected private negatives, publish only safe source-bound evidence, and hand exact-head hosted checks to the read-only CI observer while independent authorized work continues. Root remains responsible for engineering/product review and final acceptance. Native workers may assist only when their configured tool/data isolation is qualified; a CLI timeout is not a review verdict.

## November29 retained negative and first repair

Test checkpoint `73e6d8167556` is pushed on `codex/agent-task-approval-web-ack-20261129`, based on PR1085 evidence `0a867f2f3b7e`. Both mounted public decision implementations timed out awaiting a response while controlled transport was held, despite the original decision being approved and the original job running. A separate actual Next widget / mounted API replay captured no response before release, zero completed model calls, running job, and the approval banner still visible. The seeded session and model transport were synthetic; no live login or model competence is claimed. Original scratch logs, screenshot and database are retained privately. The first sandbox attempt stopped at pytest's loopback socket permission before tests; the authorized localhost run reproduced both actual negatives.

The current successor sends only web task consumers through the existing registered-admission acknowledgement; direct completion-awaiting callers and unrelated workflow/checkpoint consumers retain their semantics. The widget disables repeated decision intent, distinguishes continuing work from completion and uses a reconciliation message after lost confirmation. This is not yet final qualification. Original-job progress/reload, caller-loss, negative twins and wider caller compatibility remain required before this work order closes.

The pushed first repair `7697d5b539d8` passed both mounted negative twins on3.11,44 bridge/checkpoint controls on3.14, TypeScript and the actual Next widget replay with monitored source files unchanged. The actual replay received the decision response and cleared the banner while the original job remained running with zero model completions; release produced one original job/execution result. Visual inspection found a further nested-envelope gap: the legacy route's continuing metadata was not reaching the toast. The successor normalizes both real envelopes locally and disables automatic decision-POST retry;4 focused component controls pass. Broader3.11 callers returned90passed/2failed because two late-fault assertions expected a final outcome in the now-early web ACK. Those exact assertions are retained on the existing completion-awaiting shared service; no runtime guard or fault assertion is relaxed. A fresh expanded gate and exact continuing-copy browser replay remain required. Existing broad widget fixture failures occurred before these focused tests and are not classified as baseline without an exact-source reproduction.
