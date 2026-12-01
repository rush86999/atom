# Actual 48-hour wait — started, not accepted

Source d6d9b82a8 starts one original GenericAgent job through the existing real HTTP route, durably pauses for one missing fact, then hard-kills its application worker. One job/execution/HITL question exists, no effect. The loopback-only worker transport uses the accepted controlled generation seam; no live provider or production DB.

The lightweight supervisor waits against real UTC elapsed time. Its24hour checkpoint and48hour original answer/replay phase remain pending. Earliest completion is2026-12-03T21:34:17Z. No timestamps are edited and no elapsed-days display projection counts as completion. Bootstrap controls prove early resume is refused and a second supervisor cannot acquire the lock; original identity/counts remain unchanged. These are guards, not a48hour pass.

Source/world remain protected while the supervisor is active. Keep SQLite/WAL/SHM, raw phase logs and INITIAL.json together. On a stopped supervisor, preserve and reconcile the original; do not create replacement work or reset the clock. Existing backend source is pinned, with added test-only helpers. Final qualification needs actual elapsed time plus original-job/execution, one verified effect and replay/correlation controls. Ordinary browser, live third-party delivery, unrelated useful work, PostgreSQL/multiworker and whole Goal10 remain unqualified.
