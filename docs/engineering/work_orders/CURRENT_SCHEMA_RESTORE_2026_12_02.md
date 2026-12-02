# Current-schema PostgreSQL logical restore qualification

Prepared from main `26737dbd9f4b`; **not executed or accepted at this cut**.
The original accepted November16 proof remains at `c1ab1af1da06` and is not
reopened/regraded. Current model material, model registration and five migration
files differ from that cut, so its372-table observation is not current-schema
qualification.

Use the existing `backend/scripts/initialize_postgres.py`, canonical
`main_api_app:app` and auth/Canvas/autonomy routes. The new files are a hosted
acceptance harness and optional diagnostic workflow, not an application service,
new database engine, migration implementation or replacement restore mechanism.

The hosted-only preflight refuses local execution. A fresh PostgreSQL15 service
has512MiB/one CPU and an explicit loopback mapping; the exact service container,
database/user/schema/cluster/version are checked. No arbitrary URL or operator
container is accepted. `TESTING=1` is deliberately absent because it forces
SQLite; all database URLs target the explicit fresh service. The API uses the
existing startup test gate without auth or database dependency overrides. The
initializer retains its ordinary optional-model registration behavior.

Required sequence:

1. Prove the source schema empty; invoke the existing fresh initializer.
2. Start the canonical API. Register one synthetic member through normal auth,
   create/read an owned blank Canvas and an opt-in never-autonomous domain rule.
3. Stop the owned API process. Seed one synthetic removed-source lineage
   tombstone (no file advertised as readable). Snapshot every actual public
   table's exact count/content digest, column/index/constraint catalog, sequence
   state and exact migration heads. Do not guess the current table/head count.
4. Use service-image `pg_dump` custom format, confirm the stopped source unchanged,
   create a new database from `template0`, and prove it empty. Restore with
   `--exit-on-error --single-transaction --no-owner --no-acl`, without clean/drop
   or target overwrite. Compare the complete recorded SQL snapshots exactly.
5. In two distinct fresh canonical API processes, normal login must resolve the
   same member/scope, the same Canvas and exact owner exception list; unauthed
   `/api/auth/me` must refuse401. Stop each process. New login/session/audit
   bookkeeping after the snapshot comparison is disclosed, not a source rewrite.

Only filtered JSON proof is uploaded. Raw logs, the synthetic dump and generated
credentials remain private on the disposable runner and are not a retained user
backup. Diagnostic files retain traceback locations/exception types without
messages, tokens, hashes of passwords, SQL rows or parameters. Table-content
fingerprints are keyed to the source cut and must be clearly labeled/shortened
if later published in Git evidence. The Python loopback socket guard is defense
in depth; it is **not** a kernel-wide egress guarantee. No provider/model action
is invoked by this qualification.

Passes would establish this single-database logical recovery and controlled
canonical public read/restart scope only. Roles/ACLs, extensions, external
files/vectors, PITR, container/persistent-volume restart, production boot,
ordinary browser use, multi-worker/soak and whole-goal/app completion remain open.
No deployment is requested.

The optional push filter avoids rerunning this expensive diagnostic for evidence
or prose-only commits; it does not change the repository's17required final-head
checks or their selection/timeouts. Resolve actual source/jobs/results before
any verdict, and retain real negative results without treating setup failures
as application defects.

Primary references: [PostgreSQL15 pg_dump](https://www.postgresql.org/docs/15/app-pgdump.html),
[PostgreSQL15 pg_restore](https://www.postgresql.org/docs/15/app-pgrestore.html),
and [GitHub PostgreSQL service containers](https://docs.github.com/en/actions/tutorials/use-containerized-services/create-postgresql-service-containers).
