# Owned workflow notification persistence yields the event loop

Runtime `17871f427`, based on main `b28ea5c7e`. Concurrent workflow steps exposed a synchronous SQLite wait inside the async notification API: the wait blocked the event loop needed by another async transaction's commit, and a real notification step failed with a database-lock error.

When the service owns persistence, it now creates and closes a fresh session inside `asyncio.to_thread`. Each concurrent call uses its own service/session; the outer service remains sessionless. An explicit caller-owned session stays on its original thread. Existing recipient/scope validation, stable operation identity, primary-key arbitration, readback, response shapes and in-app-only delivery are unchanged. This adds no retry or alternate write engine.

The pattern follows [Python3.11's documented offloading of blocking I/O](https://docs.python.org/3.11/library/asyncio-task.html#asyncio.to_thread). Cancelling an awaiting coroutine does not physically stop an already-running database operation; this checkpoint makes no physical-stop guarantee.

## Evidence

- Corrected deterministic before: **1 failed, 1 passed**, 5 warnings, 16.59 seconds. The owned persistence blocks a cooperating coroutine; the explicit-session twin keeps the original thread. The baseline notification module is byte-identical at main and the source-family baseline.
- Isolated main notification/engine/CI-preservation selection: **85 passed**, 625 real-shell variants deselected, 2 warnings, 8.71 seconds. Hosted CI owns those shell variants.
- Real source-family notification/upgrade batch: **21 passed**, 12 warnings, 32.07 seconds. It includes the original frozen public upgrade contract completing retained and new work into two scoped notifications. This supports the shared fix; it does not qualify the unfinished source family or a live provider.
- New controls are registered exactly once in the isolated backend CI lane, preserving the immutable pre-parallel baseline. The first registration attempt failed two preservation controls because layout/order metadata was incomplete; the final gate above includes the corrected metadata. No control was removed or waived.

An initial new test used the wrong constructor keyword (`db` rather than the existing `db_session`); it was corrected before the deterministic before result. Negative logs and scratch evidence remain private. This packet contains safe summaries and source hashes only.

No live application database, provider/model campaign, credential operation, send/email, deployment, schema change or PostgreSQL/multi-worker qualification was used. The separate CLI public-patch review is advisory and does not substitute for these executed controls.
