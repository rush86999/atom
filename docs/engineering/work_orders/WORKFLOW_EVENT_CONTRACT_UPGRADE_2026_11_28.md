# Explicit legacy event-contract cutover

Continue the [whole-app goal map](../CURRENT_GOAL_MAP_2026_11_17.md), not a smaller source-only finish line. [PR #1082](https://github.com/rush86999/atom/pull/1082) merged as `4904f170c`. The checkpoints below retain their historical scope. Historical runtime48743547f has a separately verified873-control/18-subtest gate; it does not by itself qualify the later legacy migration.

## Current progress — 2026-11-29

Latest controlled checkpoint: delegated unbound ownership, explicit consent and downstream proof are implemented. The later November29 qualification section records the164-control Python3.14 gate, named cross-version successor controls and43-picker-test explanation repair. Exact-head hosted qualification/review remain open; paragraphs below retain earlier checkpoint-specific limits.

Runtime `ddd7dc550` now passes the unchanged full public cutover positive: original receipt preserved, old event ignored, retained and new work complete into two scoped notifications, and replay adds no native mutation. Existing bounded maintenance and callback recovery are implemented; uncertain create waits SQL-only. Separate-process receipt proof is retained at `93d5044bb`; replay/enrollment/replacement selection62 passes at the current runtime. See the [runtime checkpoint](https://github.com/rush86999/atom/commit/ddd7dc55070a4967f45dd7c9501a6d0010e3d420) and the [separate-process checkpoint](https://github.com/rush86999/atom/commit/93d5044bb319d203e939721b4c55a328f3c7834d) for the source versions.

Restored-grant confirmation successor `36467b3d7` now reconciles an original uncertain creation with a new token only for the same frozen actor/raw scope and independently verified native account/folder/target. Original-credential dispatch remains strict; creation/public/scope gate36 passes plus the changed-still-claimed dispatch negative. This does not implement known-none/expired-plan re-planning.

Editor runtime `dfacbfdee` now passes the actual Full-profile editor consent/upgrade/reload chain while refusing the action in Core. The source-bound browser checkpoint also retains pending work and completes two scoped notifications; 32 picker and four display controls pass, with TypeScript clean. Evidence is retained in [the editor bundle](../../acceptance/evidence/workflow_event_upgrade_editor_20261129/README.md).

Creation-only recovery successor now passes the two frozen negative continuations and a 12-control retirement/authority/audit/callback matrix. It preserves the original cutoff, enrollment and completed delete row; unknown native creation cannot be retired. Unchanged native refusals remain SQL-only until the grant changes or the plan expires. The successor also passes a separate Python-process receipt readback, bounded-maintenance continuation, repeated retirements, lease renewal and later transport replacement. Exact final/hosted qualification remains required.

A later coherent source projection writer could remove/change the copied current contract after transport replacement while the genuine canonical origin remained intact. Its frozen callback negative admits an old event. The correction makes callback/catchup filtering and upgrade display use the already-verified transport origin, preserving the original server cutoff. This does not claim that ordinary transport replacement itself loses the contract; its valid old/new twins passed.

At the earlier bound-only checkpoint, full expanded/hosted coverage, the complete failure matrix and unbound legacy ownership were not qualified. Later controlled coverage is recorded below; final exact-head hosted qualification/review still keep this work order open. Preserve the original product contract below.

## Product contract

Keep ordinary enrollment/readback of existing legacy sources unchanged. Add an explicit **Upgrade event delivery** action under the existing Full-profile surface and current workflow-management authority. Do not enable deferred Core functionality.

The first explicit cutover mode is `history_mode="from_now"`. Explain before confirmation: prior and pending work is retained, older events will not be submitted as new work, delivery can pause, and unavailable history may be missing. The server freezes the cutoff; a client timestamp must not select it. This is a new consented source epoch, not a claim to reconstruct all old history or reinterpret old mutable IDs as immutable ones. Existing canonical catchup must still recover available events after that cutoff, including after downtime. Pending prior work must remain runnable once the upgrade is verified.

The typed owner request binds `registration_id`, strict integer `expected_contract_version=0`, `acknowledge_history_gap=true`, and the explicit history mode. Preserve the original enrollment operation and receipt bytes; reconcile the upgrade through separately frozen operation identities and the existing ledgers. A replay cannot delete or create another native subscription.

## Reproduced boundary

`test_workflow_event_source_upgrade.py` arranges a real registered, native-bound legacy plan and one admitted original event. At the frozen failure-first checkpoint the public upgrade request returned404. Its required continuation checks the original enrollment receipt unchanged, ignores the old event after cutover, admits a genuinely new event, and drains both the retained old task and new task to two scoped notifications. That frozen negative remains historical evidence. The unchanged full positive subsequently passed at the source-bound canonical and editor checkpoints above; this does not close the remaining failure matrix.

The initial uncommitted draft demanded a native ID-translation duplicate response. Before freezing the contract, product semantics were clarified to require explicit from-now activation with retained original work. The original draft/log is privately retained; no supplied or previously accepted regression was weakened. Historical reprocessing/translation must never be silently inferred from a history-gap checkbox.

A prerequisite probe, `test_microsoft365_subscription_target_contract.py`, also reproduces unsafe target interpolation and raw exception logging in the existing renewal/deletion wrappers:16 failed,2 passed on the old runtime. Fix these shared methods before introducing an upgrade deletion consumer; preserve ordinary targets and204 response shapes. Trace existing subscription callers and retain their controls.

## Engineering constraints

1. Reuse `TaskOperationRecord`, `AuditLog`, exact source CAS and `transition_effect`. No parallel write engine, new table, queue or runner. Persist the complete owner/native plan before external mutation.
2. Independently prove original enrollment, current actor/role/status/raw scope, connection credentials and native account/folder. A scoped connection ID alone is not native identity. Already-bound legacy sources have an exact binding. For unbound legacy sources, use independently available native creator/ownership evidence; missing optional evidence is unavailable, never a fabricated default. Do not call that unresolved path a same-account migration.
3. Separate exact old-target deletion from new-subscription creation. Native404 differs from401/403/outage. Verify the original native target before deletion and its absence before creating the successor. Unknown create is callback/GET reconciliation only; never another POST. Report stage-specific known-none, committed-unverified and unknown outcomes truthfully.
4. Serialize the cutover/pause claim with old callback admission. Capture the server-owned cutoff under that claim; do not allow an old delivery admitted after the cutoff to reappear as new work. Preserve old pending execution material and completed receipts.
5. Bridge the old enrollment proof to a separate canonical contract proof. Do not rewrite the original operation's hash/result/time or simply add version flags to an old plan. Current enrollment replay, renewals, callbacks, catchup, reservations, status and later transport replacement must all verify the bridge.
6. Enforce the cutoff at the shared admission boundary used by both callback and catchup. Historical events may advance a bounded recovery cursor but must not reserve business work. Do not apply the new cutoff retroactively to an already-admitted pending task.
7. Support interrupted stage reconciliation on the existing bounded source maintenance lane. Current consent and authority still gate work; no busy provider polling after unchanged refusals and no guessed recovery of unknown native creates. A losing CAS/failed audit rolls back local target/receipt writes and preserves the peer.
8. Receiver capabilities and origin/plan material remain private. No raw tokens, callback capabilities, provider exception text or SQL parameters in responses/logs. Use existing strict source-operation receipt guards; preserve JSON type distinctions.

## Required verification before qualification

- The frozen public positive above, plus no-ack/invalid-mode/type twins and cross-user/workspace/tenant/current-authority negatives.
- Missing/corrupt original, migration, native deletion and creation evidence; wrong native account/resource/callback; old/new receiver separation.
- Delete timeout then exact readback; create timeout then signed callback/readback without another create; peer/audit/commit/readback failure twins.
- Old event remains non-executing over callback and catchup; old pending work completes once; a new post-cutoff event completes once; replay adds no mutation.
- Reconciliation after a fresh process, real editor confirmation/reload, relevant existing consumers, source-bound evidence and exact-head hosted CI. Preserve original negative logs privately; publish safe summaries only.
- Keep unbound/insufficient-native-proof cases explicitly open until a safe owner-reviewed binding path exists. Do not close the full migration family from the bound-source twin alone.

## Primary references

[Microsoft immutable IDs](https://learn.microsoft.com/en-us/graph/outlook-immutable-id) states that existing subscriptions retain the original ID format and must be deleted/recreated to change it; delta links can continue with the requested ID format. [Subscription properties](https://learn.microsoft.com/en-us/graph/api/resources/subscription?view=graph-rest-1.0) describes optional `creatorId`; its absence cannot certify ownership. [translateExchangeIds](https://learn.microsoft.com/en-us/graph/api/user-translateexchangeids?view=graph-rest-1.0) is available if a separately consented historical-ID migration later needs it. It is not a license to replay historical business actions.

No live provider/account deletion, credential action, spend, send, deployment or schema migration is authorized by this controlled development work order.

## November29 downstream qualification

The delegated unbound ownership path now has separate sealed proof, explicit owner verification, independent from-now consent, canonical activation and historical proof through renewal, transport replacement, fresh process and catch-up. Restored scoped grants preserve the original cutoff/delete receipt; unknown creation is never reposted and confirms through its signed callback; a changed issuing application is refused. Missing historical ownership/issuer evidence cannot certify canonical state or start catch-up. Strict requests reject caller-provided ownership material.

The Python3.14 broader gate passed164 controls with84 monitored files unchanged at20a0709fe. Additional named downstream/recovery/catch-up gates passed on3.11 and3.14. Final fixed availability/refusal copy passes43 picker controls and TypeScript. Exact scopes and content checkpoints: [downstream packet](../../acceptance/evidence/workflow_legacy_ownership_downstream_20261129/README.md).

No additional backend product edit was needed for the downstream cases. The actual editor evidence stays bound to its original successful source; it was not rerun for fixed error-copy changes. This work order remains open for final exact-head hosted qualification/review. Missing optional native evidence still refuses; application-only/shared-mailbox and live provider operation are not inferred from the delegated controlled case.
