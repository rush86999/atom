# Current-schema PostgreSQL logical restore — December 2, 2026

**Controlled hosted proof submitted in PR #1134; final delivery gates/review pending.**
Executed source `97f8740a8dde`, run46978657166/job143813216219; PostgreSQL15.20 and Python3.11. This extends the dated [POSTGRES_LOGICAL_RESTORE_2026_11_16.md](POSTGRES_LOGICAL_RESTORE_2026_11_16.md) scope to the current fresh model schema. The original372-table proof remains unchanged; neither record certifies every operator or application goal.

The existing fresh initializer populated the current metadata and seven recorded migration heads in an owned test database. Normal registration created a synthetic member through the canonical API, which created/read a Canvas and an opt-in owner rule. The API stopped before dump. A new empty database received the custom-format archive using the same PostgreSQL image tools and `--exit-on-error --single-transaction --no-owner --no-acl`.

Verified boundaries:

- All383 public tables have identical row counts and content digests within the run. Canonical column/index/constraint catalogs, sequence state and all seven migration heads match. Source public state stayed unchanged during dump and after target readbacks.
- Raw CHECK reconstruction text differs for one status constraint. PostgreSQL's own bounded parser reconstruction on empty typed temporary clones reaches identical definitions. Raw fingerprints remain diagnostics; the comparison format is `postgresql15_check_reparse_v1`. Every constraint remains compared, and changed-CHECK canonical definitions stay distinct.
- Source and target CHECKs return matching results for five valid statuses, six invalid/case/whitespace neighbors and SQLNULL. NULL yields SQLunknown at the CHECK expression; the recorded NOTNULL column constraint remains separately matched.
- Two fresh restored canonical API processes each reject unauthenticated `/api/auth/me` with401, accept normal login and return the same principal/scope, Canvas and owner rule. Together with the source API, three distinct guarded PIDs are recorded. Authentication bookkeeping occurs after the snapshot comparison.
- Database encoding/locale/provider match. The512MiB/one-CPU owned PostgreSQL container used private tmpfs/loopback and was removed with absence verified.

[Evidence and original negatives](../acceptance/evidence/postgres_current_restore_97f8740a8/README.md) retain the actual sources and normalization. Full original JSON/logs are private and retained; public text shortens40/64hex fingerprints to labeled12prefixes. Both canonical snapshot files are byte-identical by design. Raw dump/credentials were not uploaded; this synthetic archive is not a retained user backup.

The API used its existing startup test gate with normal auth/database dependencies. This is single-database logical recovery and controlled public API read/restart proof. Production boot, browser operation, roles/ACLs/extensions, files/vectors, PITR, container/persistent-volume restart and multi-worker/soak remain unqualified. No provider/model action was requested; transport calls were not instrumented, and the Python networking guard is not kernel-wide egress proof. No deployment or live operator database was used.

The hosted harness refuses local execution. Operator procedures remain in the existing operator/backup guidance; this test is not permission to migrate or overwrite a live database. All143 original claims/18goals, historical111/123 and `app_complete:false` remain unchanged.
