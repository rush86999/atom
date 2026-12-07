# PostgreSQL standby promotion and restart evidence

Two GitHub Actions runs exercised asynchronous physical replication on PostgreSQL 16.16. Each used two database processes inside one disposable container with loopback networking.

- [Original run](https://github.com/rush86999/atom/actions/runs/47619321098) verifies replay to a captured WAL position, promotion after the primary stops, retention of committed data, absence of rolled-back data, and a successful write after promotion. [Original receipt](original.json)
- [Restart run](https://github.com/rush86999/atom/actions/runs/47621286428) additionally verifies the exact expected rows after an abrupt stop and restart of the promoted database. [Restart receipt](restart.json)

Both receipts are unchanged copies of the hosted artifacts. Each names its executed source. The diagnostic exercises the database layer. Application-level results are recorded below. Automatic cutover, failback and production infrastructure remain unverified.

## Application restart after manual promotion

The [application recovery run](https://github.com/rush86999/atom/actions/runs/47664705736) confirmed that Atom could start against the promoted standby, authenticate the same account and reopen the same Canvas. A new Canvas created on the promoted database survived a fresh API process. The three API process IDs and six assertions are recorded in the [hosted receipt](application-restart.json).

The [first attempt](https://github.com/rush86999/atom/actions/runs/47651330391) timed out during standby setup. The passing retry requested a fast checkpoint and separated backup, standby startup and replay in its reporting. Verification used a disposable runner, a controlled startup configuration, and synthetic records. The running-process scenario below exercises reconnection separately.

## Running API after a controlled endpoint switch

In [hosted run 47667568876](https://github.com/rush86999/atom/actions/runs/47667568876) the original API process stayed running and reconnected at the same loopback address after a test-only relay switched to the promoted standby. The same account could reopen its Canvas. A new Canvas survived readback from a second API process. The [unchanged hosted receipt](application-running-cutover.json) records eight passing assertions, two distinct API process IDs, and disposal of the database container.

The [ordered endpoint comparison](https://github.com/rush86999/atom/actions/runs/47666358514) reached the promoted endpoint directly, while the old published port caused the primary-first connection to close before fallback. The passing relay test uses a manual topology switch and synthetic data. Production orchestration, failback, and recovery objectives remain open.

## Controlled return to the original endpoint

[Hosted run 47730625577](https://github.com/rush86999/atom/actions/runs/47730625577) reseeded a standby from the promoted database and switched back to the original port after replay and writer shutdown. The original API process stayed running through both switches. The same account read both earlier Canvases and created a third. A fresh API process read all three. The [unchanged hosted receipt](application-controlled-failback.json) records all eight cutover and six failback assertions and confirms removal of the disposable database container.

The [first attempt](https://github.com/rush86999/atom/actions/runs/47711435826) ended at the switch-back stage with a diagnostic scope error. The passing retry captured the original port inside the promotion function. This proof uses one disposable container and a test-only loopback relay. Production orchestration, failback and recovery objectives remain open.
