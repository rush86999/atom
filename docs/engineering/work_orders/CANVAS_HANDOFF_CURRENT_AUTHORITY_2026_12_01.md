# Canvas handoffs: current authority and truthful transitions

Status: controlled repair frozen for draft submission; hosted qualification/final review still open. Independent successor on frozen
Canvas parentd784ba583 (PR1093), not a rewrite of that submitted family. Original
143 claims/18 goals remain intact; align to fleet/background work and whole-app
ORACLE mutations. Single-tenant/personal use stays first-class, with existing
workspace/account parity boundaries preserved.

## Measured gap

Five real public-route/scratch-SQL probes atd784ba583 yield3failed/2validpassed
in6.35s onPython3.11. Source AST proves AgentHandoffProtocol and four mutation
handlers are unchanged from main748b3c09e. An out-of-workspace destination agent
is accepted; a foreign Canvas/tenant handoff is completed; and current actor
demotion after permission grant does not prevent completion. All return200 and
fresh retained SQL confirms unauthorized rows/results and preserved viewer role.
See the [baseline packet](../../acceptance/evidence/canvas_handoff_baseline_d784ba583/README.md).
Original private SQL/logs are protected; do not regenerate or delete them.

## Required repair and evidence

- Trace all REST, WebSocket and direct protocol callers, lifecycle consumers and
  existing tests before editing. Reuse current Canvas ownership/active-source,
  scoped Agent reader, current User/role claims and sealed decision frame.
  Entry tenant labels, a dependency grant or an arbitrary agent ID are not authority.
- Bind current principal/role plus exact durable Canvas and both Agent source
  identities in the same transaction as the effect. Bind the exact prior handoff
  material, including nullable context/schemas/results and lifecycle state.
  Preserve peer winners and pending/already-flushed unrelated caller work.
- Use one original receipt for create/accept/reject/complete. Reconcile original
  replay without a second row, overwritten result, fresh operation or notification.
  Competing/stale/terminal transitions refuse; original-only recovery does not
  execute an agent. Distinguish confirmed rollback from committed readback failure
  and genuinely unknown confirmation. Preserve original identity on later denial.
- Keep existing supported schema validation; validate a declared completion
  schema before certifying that output. Do not broaden agent execution or claim
  model correctness from a stored handoff result.
- Notify only after a verified commit, once for the original winning transition;
  notification failure is separate from target/audit commit. Scope handoff reads
  under the same current principal and Canvas policy. REST/WebSocket parallel
  paths cannot bypass it or derive default authority from a raw tenant string.
- Retain valid owned and Personal-Edition twins, foreign/role/peer-material
  negatives, exact-null material, original replay/recovery, rollback/readback/
  unknown, caller transaction and terminal first-writer controls. Compare affected
  tests to pinned parent/main and qualify the real consuming boundary before
  acceptance. Count baseline failures honestly; do not weaken guards or skip tests.

No new table, migration, permission engine, runner, new provider/model operation,
spend/send/download, deployment or physical worker-stop claim. Parent1093 and
docs-only1094 retain their own exact-head CI observers. Implement in this isolated
successor worktree; do not touch either submitted branch. Missing receipt/UI or
provider/multi-worker evidence remains explicitly open until actually measured.


## Intermediate shared decision checkpoint

One shared writer now handles protocol/REST/WebSocket handoff writes using the
existing sealed decision frame. Current User/role, canonical Canvas and both
scoped agents are claimed before exact-prior lifecycle CAS. Original replay and
read-only recovery retain identity; primary target/audit commit is atomic.
Confirmed rollback, committed readback failure and lost confirmation differ.
Existing schema validation is reused for declared completion output, with only
error class logged. Listing applies current principal/Canvas/both-agent scope.

Both agents are claimed in one existing Canvas guard pass via an additive
internal additional_agent_ids keyword. Existing single-agent callers keep their
default behavior. The actor-owned original-refusal lookup was extracted from the
Canvas response adapter into the existing decision service so protocol errors
preserve the same original truth; no foreign metadata or target is inspected.
Direct committing transitions now require user_id; initiate uses its existing
trusted initiated_by. REST and WebSocket pass authenticated identity. Entry tenant
labels are compatibility values, not authority. This caller change requires
legacy positive fixtures to supply real authority rather than bypass the guard.

Initial5 scope probes pass; expanded26 pass. Root captured/fixed a further
intermediate replay response race; final30 controls pass45.03s onPython3.11.
Personal null/default User twins use the existing non-null default Canvas source.
Packet: [initial controlled repair](../../acceptance/evidence/canvas_handoff_decisions_initial_20261201/README.md).
Python3.14, parent regression, affected legacy comparison, final CI/review and
served client boundary remain pending. This is not a completed submission.


## Parent regression and declared-schema availability

At98ef79752 the combined30new+53parent boundary gate passes83controls102.96s
onPython3.14 with12source hashes unchanged. Packet
[combined83](../../acceptance/evidence/canvas_handoff_parent83_98ef79752/README.md)
qualifies that source only. A subsequent controlled missing-engine probe fails:
the legacy validator checks keys but certifies total:"not-a-number" against a
number schema when jsonschema is unavailable. Fresh SQL confirms completed plus
one receipt. The [negative](../../acceptance/evidence/canvas_handoff_schema_negative_98ef79752/README.md)
and original private world remain retained.

The existing validator now refuses with typed503 when a declared schema cannot
be validated; no parallel engine or install was added. Unsupported non-object
schema values are not coerced to absence. Replay/recovery revalidate declared
completion schema on the verified physical result. Seven targeted schema/direct
controls pass24.29s onPython3.11; full34 and legacy/current-parent qualification
remain pending. Direct typed errors preserve ValueError compatibility, but
committing protocol calls still require authenticated identity. This is not
semantic/model verification and does not close a whole goal.

Final current34-case matrix passes48.39s onPython3.14 at52cd0be8b,9source hashes unchanged. [Packet](../../acceptance/evidence/canvas_handoff_final34_52cd0be8b/README.md) distinguishes the split3.11 runs from the full3.14 gate and prior83 source. Legacy caller comparison, CI/client qualification and final review remain open; no handoff PR or acceptance yet.

Legacy handoff-filtered3file selection main748passes33; originalcandidate7a73has18pass15fail, retained. Two real-shaped fixture/argument/lifecycle alignments plus strict unavailable-schema expectation produce33pass39.52s with identical test identities and unchanged runtime. [Packet](../../acceptance/evidence/canvas_handoff_legacy33_20261201/README.md) distinguishes selected subset from full137file/Python3.14/broader legacy API/CI/client coverage stillopen. No authority bypass or skipped/deleted test.

Root review found original accept/reject GET recovery incorrectly required a fresh receiving-agent argument. At ce73f0c94, two public probes fail after a valid one-receipt/one-notification transition. Validation now requires that argument only for mutations; receipt-only recovery passes both exact probes. Existing accept/reject/complete replay controls now exercise GET recovery as well. Original negative SQL/logs are retained privately; final matrix, broader legacy comparison and hosted CI still required.

Expanded complete4file legacy selection (the earlier3 plus w78b API routes), Python3.11: pinned main748300pass20fail; originalba800candidate278pass42fail; current fixture-aligned candidate300pass20fail, exactsame20IDs. All existing test names/order retained; presence unit positives now use the real scoped fixture, w78b seeds owned Canvas/current workspace/scoped Agents, protocol mocks assert trusted user/original kwargs and missing reader returns typed503. Partial preparation run was explicitly aborted and retained, not a result. Runtime guards unchanged. New34-case handoff file is appended to existing Canvas CI step/additive catalogue; original ledger and other step inputs preserved. Python3.14/full current matrix/hosted gates remain open.

At reconciled6727f1b7e: full current34Python3.11 passes48.44s; complete4file legacy selection300pass/same20fail on both interpreters; CI preservation692passes. [Full consumer comparison](../../acceptance/evidence/canvas_handoff_full_legacy_6727f1b7e/README.md) and [current34matrix](../../acceptance/evidence/canvas_handoff_current34_6727f1b7e/README.md) preserve exact scope. Final3.14 current34matrix/hosted gates and independent review still required. Source tracing finds REST and authenticated websocket_routes.py handler consumers; no frontend handoff-route consumer found. Handler tests do not claim mounted WebSocket transport qualification.

Final current34matrix passes both: Python3.11 at6727f1b7e48.44s; Python3.14 atab4bd24cd49.12s, all12recorded source bytes identical to6727. Full4file legacy300/20sameIDs both; CI preservation692pass. No mounted frontend handoff consumer exists in source tracing; REST real API and authenticated WebSocket handler controlled tests are distinguished from full WebSocket transport/execution. Next: draft main-target PR dependent on parent1093, exact finished-head hostedCI, source/artifact integrity, final review. No whole-app acceptance.
