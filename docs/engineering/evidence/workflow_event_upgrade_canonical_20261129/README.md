# Canonical legacy cutover: controlled public path

Current runtime `ddd7dc550`; PR1082 remains **draft**. The original frozen positive test is unchanged from its failure-first checkpoint. The public owner-confirmed from-now request now pauses admission/fixes a server cutoff, proves the old native target, deletes once, creates a canonical successor once, verifies native readback and atomically joins a new receipt/audit/source transition to the unchanged legacy enrollment.

The old event is ignored under the same cutoff used by callback and catch-up. The real worker completes the retained legacy task and the new task into **two scoped notifications**. Replay does not repeat either native mutation. Ordinary enrollment now reuses that verified successor instead of rehashing the original operation. Existing managed credentials already validate the native mailbox/folder; another-account replay refuses.

The existing bounded maintenance lane resumes persisted consent without another owner POST. An uncertain native create is SQL-only while waiting for authenticated callback identity, then exact GET reconciliation; it cannot issue another POST. No new runner, table, queue or write engine was introduced.

## Executed evidence

- Original full positive + creation/deletion/preparation: **18 passed**, 12 warnings, 43.03 seconds at `e1ea479f1`.
- Shared notification repair, maintenance, SQL-only waiting, actual catch-up cutoff and full two-effect positive: **22 passed**, 12 warnings, 32.03 seconds at `93d5044bb`.
- Ordinary enrollment replay initially returned503 `committed_unverified`: **1 failed**, 7 deselected, 6 warnings, 17.14 seconds. The retained replay/enrollment/replacement/creation/public/cancellation selection: **62 passed**, 76 warnings, 105.77 seconds at `ddd7dc550`.
- Separate OS-process proof at `93d5044bb`: canonical bridge, original enrollment, separate delete/create receipts, two COMPLETED executions and two owner-scoped notifications verified on an owned copy of the stopped operation-matched scratch world. Its retained original backup remains unchanged. This is local proof, not a full app boot or live OAuth/provider restart.

A first shared-cutoff implementation held a synchronous write claim across async admission and was corrected: historical skips claim locally, new work retains the existing guarded async transaction. A broader two-effect batch exposed the shared notification loop-blocking defect, repaired separately in PR1084. Negative logs remain private. One attempted replay selection exited4 on a nonexistent test filename; the actual existing replacement selection above supersedes it. A newly added wrong-account twin first expected a different safe refusal; it now checks the existing `credentials_unavailable` guard. No runtime guard or original frozen positive was weakened.

All providers/authentication are controlled and all DBs are owned scratch SQLite. No live account/provider mutation, model campaign inside the app, send/email, deployment or migration was used. Public CLI patch review is advisory only.

## Still required

The Full-profile editor confirmation/reload, final expanded frozen/hosted gate, complete audit/commit/peer/current-authority adversarial matrix, further restart/resumption boundaries, proof-bound expired-plan/returning-grant recovery and unbound legacy ownership cases remain open. The previous full source gate belongs to its declared runtime and is not inherited. Read the [complete work order](../../work_orders/WORKFLOW_EVENT_CONTRACT_UPGRADE_2026_11_28.md); this controlled positive does not close the family or whole-app goals.
