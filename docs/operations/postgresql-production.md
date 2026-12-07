# PostgreSQL deployment status and operations

Last reviewed: December 7, 2026.

**Production readiness is not verified.** The code contains PostgreSQL support;
the independent records qualify fresh empty-database schema adoption,
[normal public auth/canvas across API restart](../engineering/POSTGRES_FULLAPP_RESTART_2026_11_16.md)
and [one synthetic logical restore](../engineering/POSTGRES_LOGICAL_RESTORE_2026_11_16.md)
at source `c1ab1af1da0600f6bc91199b7569d5756ce64492`. These bounded records do
not establish general production support.

## Fresh installation

`installer/install-native.sh` distinguishes EMPTY, MANAGED and UNMANAGED
databases. Its EMPTY branch creates the current ORM schema and records the
current Alembic heads. That pattern is supported by
[Alembic's cookbook](https://alembic.sqlalchemy.org/en/latest/cookbook.html#building-an-up-to-date-database-from-scratch).
It must not be used to adopt an existing database silently.

A disposable PostgreSQL 15.19 run created 371 registered tables and recorded
all seven revision IDs with the repaired driver/version-table configuration.
The later controlled full-app case also passed normal signup/login and
canvas persistence across distinct API processes. A separate stopped-writer
logical dump/restore matched all 372 public tables (including the version
table) by exact row counts and row-content fingerprints, preserved all seven
heads, then passed normal login and same-canvas readback on the restored DB
across another API restart. No user or canvas was re-created after restore.
This is synthetic single-database recovery, not production TLS or complete
disaster-recovery qualification.

The PostgreSQL DBAPI declared in the full backend requirements is psycopg2.
Implicit PostgreSQL URLs are pinned to it; explicit driver choices remain
explicit. The optional asyncpg package and actual async services require
separate qualification. The Personal dependency set is intended for SQLite.

## Recovery to a named point

A disposable PostgreSQL 15.20 run verified the physical backup, replayed
archived WAL to the named point `atom_qualification`, and restored into a
separate data directory. Two fresh API processes saw the record written
before the target and returned 404 for the record written after it.
Unauthenticated requests returned 401 in both processes.
[Integrated recovery result](../acceptance/evidence/postgres_named_point_restore_df762f125/README.md).

This verifies a named recovery point in a controlled cluster. Time-based
targets, continuous archive monitoring, backup retention, production recovery
objectives, and recovery of the complete application data set require
qualification for the actual deployment.

## Controlled standby promotion and failback

The same running Atom API reconnected through a private loopback relay during
a controlled switch to a promoted standby and back to the original endpoint.
Both switches followed replay verification and shutdown of the previous writer.
A fresh API process confirmed that all three Canvas records survived.

```mermaid
flowchart TD
    A["Original primary serves the API"] --> B["Standby reaches replay barrier"]
    B --> C["Stop original writer and promote standby"]
    C --> D["Switch private relay and reconnect original API"]
    D --> E["Reseed the return standby and verify replay"]
    E --> F["Stop promoted writer and promote return standby"]
    F --> G["Switch relay back and verify all three Canvases"]
```

The [standby and application recovery record](../acceptance/evidence/postgres_standby_promotion_20261206/README.md)
links the hosted run and its exact receipt. This exercise used a disposable
PostgreSQL container and a manual relay. Production routing, automatic
orchestration, sustained multi-worker operation, and deployment-specific
recovery time and data-loss targets still require verification.

## Retain the signing key during recovery

Use the same configured `SECRET_KEY` on the original and replacement Atom
processes when restoring the same installation. Keep the key in the
deployment's existing secret store and provision it separately from the
database backup. Atom uses it to verify signed sessions and sealed assignment
records. A process with a different key can open the restored database but
cannot verify and resume the original assignment.

Recheck the original assignment after startup. If Atom reports an
unverified launch, restore the expected signing configuration and recheck
before starting replacement work.

## Existing installations

The historical migration graph currently has seven heads. `alembic heads`
can inspect them without connecting to a database. The old instruction
`alembic upgrade head` is ambiguous and is not a valid general deployment
procedure. Choosing `heads` does not prove the underlying historical chain
succeeds; known legacy DDL and dependency issues remain.

The installer treats an already-managed database separately and stops on
upgrade failure. It does not guarantee an untouched schema after a partial
upgrade. Qualify the exact supported starting revision and target on a
separate copy before deployment. Do not substitute `create_all` or an
ad-hoc stamp for an existing-database upgrade.

New PostgreSQL version tables use `VARCHAR(255)` for current 35/38-character
revision IDs. Existing `VARCHAR(32)` tables are deliberately not altered
automatically. Plan a reviewed explicit schema change for those installations;
read-only `alembic current` must remain read-only.

## Configuration and evidence limits

`backend/core/database.py` requires an explicit database URL in production and
contains PostgreSQL TLS configuration, connection health checks and pooling.
These code paths are configuration mechanisms, not evidence that a particular
production deployment is secure or complete. No live database credentials
belong in logs, committed files or evidence packets.

Before claiming production support, independently verify supported existing
installs/upgrades, async services, persistence across database/container
restart, multi-worker/soak behavior, cluster roles and extensions, and full
rollback. Exercise recovery from production-style backups against the
deployment's own recovery targets. The measured API restart, logical restore,
and named-point recovery remain source-bound. Ordinary browser and broader
workload acceptance are separate.
The SQLite development snapshot helpers are not PostgreSQL backup proof.
The older [PostgreSQL 14 schema baseline](../engineering/evidence/postgresql_schema_20261107/README.md)
remains ORM-creation evidence only.
