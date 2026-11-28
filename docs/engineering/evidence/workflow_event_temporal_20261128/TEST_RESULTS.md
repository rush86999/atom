# Explicit event time and server activation admission

Executed source: `b27038c24ac7535dc282b46be9152ff4bf27c862`. Frozen Python 3.11 regression:

```text
= 713 passed, 625 deselected, 158 warnings, 18 subtests passed in 577.74s (0:09:37) =
```

All 53 selected source/test/CI hashes stayed unchanged and match Git objects. The CI ledger controls excluding real_gate_shell are included. Original failure-first commit 419404c6f reproduced one failed old-event callback control. Its entire original file remains a byte-identical prefix of the expanded test. Baseline and exact commands are retained.

New native callback work requires explicit timezone-aware provider occurrence at or after the matching server-owned activation cutoff. Both canonical and original native-plan paths carry it; absent/refuted cutoff cannot open a history window. No product clock fallback is used. The ordinary HTTP fixture freezes an explicit controlled provider time on first fetch; old-time negatives override it. Other existing legacy integration callers retain the optional-time contract.

The shared sealed-observation admission wrapper carries payload and occurrence together, repeating existing current source/grant/observation/audit authority claims in the actual reservation transaction. Current saved workflow material is read again there and compared exactly; the existing worker separately checks the full snapshot before effect. This does not qualify atomicity across the workflow file and database.

Receipt-first reconciliation precedes current rule disable/re-enable and cutoff checks. Timed receipts freeze normalized UTC in context and event inputs, refuse changed occurrence and incomplete stored proof, and never replace an execution. Absent legacy temporal metadata preserves original shape, payload digest and replay. Controls include before/exact/after cutoff, missing/refuted cutoff, late new rules, disable/re-enable, policy change before reservation, corrupt/missing/null stored time, legacy native-plan old-event refusal and domain-independent policy twins. Existing source/grant/storage/original-receipt controls remain selected.

Fresh OS-process replay is now a permanent CI-selected control: parent actual callback persists the encrypted observation and original execution; child reads the same scratch DB through the actual mounted callback with provider content requests and writes refused. One duplicate, zero new admissions, one original execution. Controlled transport and explicit scratch factories do not qualify full-main authentication or live provider behavior.

The first full gate on2f2b3e04d reported6failed/707passed plus18subtests: a test-only owner-policy decoder indexed the new optional field as mandatory. That fixture now uses the real strict legacy-compatible decoder; ownership/governance zero-action assertions are unchanged. Corrected owner/policy focused gate40passed. Original failed run and exact source hashes are retained.

Focused intermediate results: policy36, public matrix34, fresh process1, latest native/canonical callback22 passed. The final frozen gate alone describes the complete current candidate; counts overlap and must not be added. One bounded tools-denied native OpenCode Go DeepSeek proposal used byte-verified already-public source. Root reviewed additive helpers, widened safe error handling, and independently implemented/tested integration. No private inputs, fallback or quota-free claim.

Open: durable encrypted catch-up cursor and independently verified complete coverage before advancement, bootstrap/reset/410 and empty-page handling, explicit source succession, visible recovery, days-offline, full-main/fresh-rule browser, second-domain/forwarding, PostgreSQL/multi-worker/soak/live and whole-app goals. PR1082 remains draft. No new schema/ledger/runner, merge, deployment or live application provider/model campaign. Local Python3.14 native extension remains unavailable; no result claimed.

See [work order](../../work_orders/WORKFLOW_EVENT_RENEWAL_2026_11_28.md).
