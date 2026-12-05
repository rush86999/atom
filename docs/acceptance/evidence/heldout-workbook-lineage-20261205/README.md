# Workbook byte-to-binding verification

Executed with Python 3.11 at PR #1204 source `451f012a3`. A synthetic two-row Excel workbook was materialized through the production sheet catalog into an isolated SQLite and Parquet store. The catalog `content_hash` equaled the independently calculated SHA-1 of the original input bytes. The production assignment resolver retained that exact revision and the `Prices` sheet in `resource_binding`. Requesting the same source with a different revision returned `409 stale_source_version`.

This verifies the local workbook lineage used by the benchmark preflight. The original held-out workbook, ordinary upload UI, and a served model were outside this probe.
