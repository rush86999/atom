# Current-schema PostgreSQL logical restore qualification

## Executed positive — delivery review still pending

Source97f8740a8/run46978657166 passed on hosted PostgreSQL15.20/Python3.11:383table counts/content hashes and the declared canonical schema/heads/sequences match,12status inputs agree, the changed CHECK stays distinct, and two fresh restored canonical API login/readback processes pass. Source public state remains unchanged; owned container cleanup is verified. Full raw artifacts remain retained. [Current proof and limits](../POSTGRES_CURRENT_SCHEMA_RESTORE_2026_12_02.md). The following candidate/preparation sections are historical; fresh final delivery gates/review remain pending, not self-accepted.


## Current candidate — PostgreSQL CHECK reconstruction, not yet qualified

The ab704fc06 diagnostic isolated the sole mismatch to the Canvas grading status CHECK. All383 table data digests,5,102column objects,1,700indexes, all migration heads/sequences and the other1,079constraint objects match. Reconstructed expressions from the public five-status model declaration match the actual full definition digests: the source casts a constant varchar array to text[], while the restored form casts each constant to text. Original negative snapshots remain retained.

The candidate asks PostgreSQL itself to reparse each CHECK against an empty temporary LIKE table with verified identical column types/typemods/collations, until its deparse reaches a fixed point (maximum4rounds, cycles/malformed results refuse). Temporary DDL is rolled back in its private session; no public source rows/schema are changed. Every constraint identity/attribute remains in the strict comparison. No regex removes casts or ignores a mismatched constraint. All non-CHECK definitions remain exact, and raw deparse fingerprints remain separate diagnostics.

The canonical snapshot format is versioned postgresql15_check_reparse_v1; earlier raw schema fingerprints are not relabeled as canonical equality. Hosted controls must evaluate all five valid statuses, invalid/case/whitespace neighbors and SQLNULL on source and restored CHECKs. A changed-status CHECK must produce a different canonical definition. Database encoding/locale/provider must match. Canonical API restart readbacks still must pass. Seven offline guard/admission/privacy/bounding controls pass; actual PostgreSQL/parser/behavior qualification remains pending.

Research: PostgreSQL describes [constraint definitions as reconstructed SQL](https://www.postgresql.org/docs/15/functions-info.html), [varchar/text as binary-coercible types](https://www.postgresql.org/docs/15/sql-createcast.html), [ANY comparison/null semantics](https://www.postgresql.org/docs/15/functions-comparisons.html), and [typed LIKE tables with excluded defaults/constraints](https://www.postgresql.org/docs/15/sql-createtable.html). This is a verifier correction using the existing database engine, not a product schema repair or a waived CHECK.

## Original preparation cut (historical)

Prepared from main `26737dbd9f4b`; **not executed or accepted at this cut**.
The original accepted November16 proof remains at `c1ab1af1da06` and is not
reopened/regraded. Current model material, model registration and five migration
files differ from that cut, so its372-table observation is not current-schema
qualification.

Use the existing `backend/scripts/initialize_postgres.py`, canonical
`main_api_app:app` and auth/Canvas/autonomy routes. The new files are a hosted
acceptance harness and optional diagnostic workflow, not an application service,
new database engine, migration implementation or replacement restore mechanism.

The hosted-only preflight refuses local execution. A fresh owned PostgreSQL15 container
has512MiB/one CPU, bounded tmpfs storage and an explicit loopback mapping; the exact container,
database/user/schema/cluster/version are checked. No arbitrary URL or operator
container is accepted. The database credential is generated at runtime and passed
through private environment entries without a literal in Git, argument value or
proof file. Cleanup rechecks exact run/source/name/image identity, removes only
that owned container, and independently verifies absence. `TESTING=1` is deliberately absent because it forces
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
   or target overwrite. Compare complete recorded snapshots exactly under the declared PostgreSQL CHECK-reparse format, retain raw rendering diagnostics, and require the status/changed-CHECK controls.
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

## Clean-history successor

Prepared PR1131/source `23431a8e6` was scanner-withheld for a literal disposable
fixture password in two source locations (one Generic Password incident). That
branch/finding remains preserved. This successor is a new commit on the same
main base; no history rewrite, waiver or real credential rotation is performed.
The workflow no longer embeds a password: the hosted harness creates its own
resource-bounded temporary container and a runtime-generated private credential.
No successful database qualification is inferred from that scanner repair.

Additional primary references: [Docker run environment inheritance](https://docs.docker.com/reference/cli/docker/container/run/#env)
and the [official PostgreSQL image](https://raw.githubusercontent.com/docker-library/docs/master/postgres/README.md).


## Measured current-schema negative

Run46963705632 at0075dd049 failed exact SQL snapshot comparison:383source/383restored public tables have identical row counts/content hashes; migration heads and sequence state match. The combined schema-catalog fingerprint differs. The owned container was removed and verified absent. Original snapshots/result remain retained, so this is not a restore qualification or a data-loss claim.

The next diagnostic adds deterministic per-object columns/indexes/constraints fingerprints and typed catalog attributes. Raw defaults and index/constraint definitions remain private; the original strict combined fingerprint comparison stays enforced. Five offline admission/guard/privacy controls pass. Read the actual object differences before changing a comparison or choosing a product repair. No local PostgreSQL/API/app world was run.
