# PostgreSQL standby promotion and restart evidence

Two GitHub Actions runs exercised asynchronous physical replication on PostgreSQL 16.16. Each used two database processes inside one disposable container with loopback networking.

- [Original run](https://github.com/rush86999/atom/actions/runs/47619321098) verifies replay to a captured WAL position, promotion after the primary stops, retention of committed data, absence of rolled-back data, and a successful write after promotion. [Original receipt](original.json)
- [Restart run](https://github.com/rush86999/atom/actions/runs/47621286428) additionally verifies the exact expected rows after an abrupt stop and restart of the promoted database. [Restart receipt](restart.json)

Both receipts are unchanged copies of the hosted artifacts. Each names its executed source. The diagnostic exercises the database layer. Application reconnection, automatic cutover, failback and production infrastructure remain unverified.
