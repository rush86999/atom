**Review: not yet sufficient.**

The clock patch is broader than its comment claims. Assigning `waits.datetime = ElapsedWaitClock` changes **every** `core.information_wait` timestamp in the successor, not just wait-age projection. Worse, `now(tz=None)` returns an aware UTC datetime, changing prior naive-datetime semantics and potentially breaking comparisons or moving deadlines. New waits created during `/answer` may also be stamped three days ahead. Scope the patch to the single age calculation, or restore it immediately after the aged read.

Missing proof:
- `second.pid != first_pid` does not prove the first child exited or released scratch SQLite. Assert `_stop`/`waitpid` confirms the old PID is dead before starting the successor.
- Socket blocking is asserted only by importing the guard. There is no child-side negative check that an outbound `socket.connect` actually fails, nor that the guard is installed before clients are created.
- “Scratch-only” DB is unproven; assert the configured DB path is under `tmp_path`.
- Recovery `agent_recovered == 0` does not itself prove the pending wait survived. Assert immediately after recovery that the job is still waiting and the wait is still `pending`.
- Oracle/action execution is inferred only from `completion_audit_id`; no direct oracle evidence is checked.

No production changes required; these are test-harness proof gaps.
