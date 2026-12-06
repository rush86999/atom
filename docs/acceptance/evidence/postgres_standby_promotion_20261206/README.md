# PostgreSQL standby promotion and restart evidence

Two GitHub Actions runs exercised asynchronous physical replication on PostgreSQL 16.16. Each used two database processes inside one disposable container with loopback networking.

- [Original run](https://github.com/rush86999/atom/actions/runs/47619321098) verifies replay to a captured WAL position, promotion after the primary stops, retention of committed data, absence of rolled-back data, and a successful write after promotion. [Original receipt](original.json)
- [Restart run](https://github.com/rush86999/atom/actions/runs/47621286428) additionally verifies the exact expected rows after an abrupt stop and restart of the promoted database. [Restart receipt](restart.json)

Both receipts are unchanged copies of the hosted artifacts. Each names its executed source. The diagnostic exercises the database layer. Application reconnection, automatic cutover, failback and production infrastructure remain unverified.

## Application restart after manual promotion

The [application recovery run](https://github.com/rush86999/atom/actions/runs/47664705736) confirmed that Atom could start against the promoted standby, authenticate the same account and reopen the same Canvas. A new Canvas created on the promoted database survived a fresh API process. The three API process IDs and six assertions are recorded in the [hosted receipt](application-restart.json).

The [first attempt](https://github.com/rush86999/atom/actions/runs/47651330391) timed out during standby setup. The passing retry requested a fast checkpoint and separated backup, standby startup and replay in its reporting. Verification used a disposable runner, a controlled startup configuration, and synthetic records. Transparent reconnection, automatic failover and production infrastructure remain open.
