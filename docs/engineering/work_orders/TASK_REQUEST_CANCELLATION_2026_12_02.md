# Safe exit from a refused or undelivered original task request

Goals14/15 successor from frozen PR1114/headfc366d1e4. Original143claims/18goals/app_complete:false unchanged. Keep1114draft while this follow-up is qualified; green CI alone does not close the new finding.

## Measured failure

A failure-first real wrapper/MSW interaction reproduces the dead end: stale edit returns409/STALE_TARGET/effect none, the form preserves its draft, but there is no safe discard action. The retained original blocks any fresh task operation. One new control fails at the missing explicit exit;18existing cases were unselected by the targeted test-name filter, not removed or newly skipped. The actual log is retained at /private/tmp/atom-task-request-cancellation-baseline-20261202/negative-ui.log.

## Frozen contract

- Add an explicit Discard pending task request action. It is a request-only cancellation, never a task deletion, rollback of an already-committed task, or physical worker stop.
- Reuse the existing AuditLog original-operation primary key and common decision verifier; introduce no new table, store or operation ledger. Persist a terminal cancellation decision under the original key, binding exact original action/request digest/target/current actor/scope. Recompute its keyed result commitment; do not trust user metadata or a bare missing receipt as proof of no effect.
- Preserve the existing actor-claim lock order. After the claim, recheck the original slot. If the original committed first, reconcile it rather than overwrite its receipt or cancel its target. If cancellation wins, all later original attempts refuse before a target write, including a writer that waited for the actor claim.
- Distinguish the cancellation decision's committed effect from original task effect none using an explicit verification effect scope. A cancellation writes its own existing-slot audit decision, not a target task. No auto expiry is introduced for these keys.
- Original checks remain read-only. A lost cancellation confirmation retains the same intent; checking or retrying the same cancellation can verify only that original terminal decision. Mismatched request/scope, corrupt receipt, revoked authority or unverified outcome cannot clear the browser intent.
- After verified cancellation, explicitly clear the original intent and refresh current tasks before another user action. After a verified already-completed original, display/retain that actual result instead of pretending it was cancelled. Never mark a task creation/update/deletion successful just because a request was discarded.
- Keep dirty/flushed/new/deleted/SQL caller transactions intact; current-role/account/scope checks and all previous recovery/date controls remain. Core stays deferred; no provider, model, migration, permission widening or actual agent-job cancellation.

## Qualification

Actual scratch API controls must cover cancellation first/original first, same cancellation replay, changed material/current actor, late original after cancellation, original already committed, unknown confirmation/readback/rollback, missing/corrupt frame and caller transaction ownership. Include an actual two-session SQLite race; this is not PostgreSQL/multi-worker/soak acceptance. UI must demonstrate refused edit → explicit discard → fresh read → new distinct operation while preserving the peer, plus unknown/corrupt negatives and recovery after reload. Freeze final source, run appropriate existing gates on both Python versions and perform a bounded actual authenticated browser check. Preserve original failures and all previous qualified evidence; hosted checks are mandatory on the final submitted head.

## Established practice and repository choice

[Stripe idempotent requests](https://docs.stripe.com/api/idempotent_requests) binds retries to original parameters and notes that validation/concurrent conflicts may leave no saved result. Therefore absence of a receipt alone is not treated as a completed cancellation. [AWS Powertools idempotency](https://docs.aws.amazon.com/powertools/python/latest/utilities/idempotency/) documents persistent in-progress exclusion and payload validation; use durable state plus exact material, not a process-local UI flag. [PostgreSQL row locking](https://www.postgresql.org/docs/current/explicit-locking.html#LOCKING-ROWS) explains writer exclusion until transaction end; reuse the repository's existing User claim order rather than add a second lock service. These are design references, not PostgreSQL qualification.

Repository constraints differ from provider examples: keep the existing local AuditLog/SQLite mechanism, and introduce no automatic24-hour expiry because original operations and waits may span days. Existing global retention/restore and broad PostgreSQL behavior remain separately unqualified. The cancellation record prevents future execution of this original framed API request; it does not claim to undo historical independent actions or govern unframed legacy chat writes.

## Current controlled checkpoint (not acceptance)

The original missing-discard UI control now passes together with41other wrapper/library checks. All19real proxy controls pass, TypeScript exits0, and both actual independent-connection SQLite winner twins pass. The affected task/chat/Project set passes184tests each on Python3.11 and Python3.14. These are controlled checks; the final-source authenticated browser cancellation/reload chain, evidence packaging, hosted checks and independent final review remain required. No merge readiness follows from this checkpoint.
