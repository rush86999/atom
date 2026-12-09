# Local release-kit restore — December 8, 2026

This note summarizes two retained synthetic receipts from distinct controlled local restore drills. Each receipt covers the narrow scope below; neither is a production qualification, and no backup artifact or private path is stored with this note.

## SQLite and artifact recovery

Receipt scope: isolated local SQLite and artifact restore, revision
`1e964d85ca08`. The single restore attempt passed all 38 harness checks with no
failed checks: 73 readback checks before restart and 74 after restart. The whole
harness took 50.50 s including fixture setup; the first process took 32.101 s and
the restart 11.553 s. The drill excluded memory, dispatched no model, and
performed no business mutations after restore. Authentication and startup
bookkeeping are recorded as disclosed side effects.

## Memory-inclusive exact-document recovery

Receipt scope: exact main `eca55029afe3`, with memory included in the backup. An
ordinary member login returned the exact scope. A TXT upload and exact document
GET preserved the same marker content. The same document ID and content produced
one search hit both before and after the original source became unavailable; a
preserved source copy still existed. The drill used two separate application
processes with distinct instance IDs and distinct databases. Embedding used the
offline BGE cache under a seatbelt loopback-only policy, with no external
network. The repository was unchanged, and the receipt held no credentials or
provider keys.

## Open scope

Production RTO and RPO remain unmeasured. Hosted generation, live connectors,
and deployment topology remain outside this evidence. Persistent volume restart,
multi-worker failover, and soak testing remain open.

Related: [current-schema PostgreSQL logical restore](POSTGRES_CURRENT_SCHEMA_RESTORE_2026_12_02.md)
and the [database recovery evidence](../reference/ARCHITECTURE_DIAGRAMS.md#database-recovery-evidence)
index.
