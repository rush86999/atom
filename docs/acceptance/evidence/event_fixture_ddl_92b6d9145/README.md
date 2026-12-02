# Fresh event-fixture DDL transaction

The only test behavior change is an explicit SQLite `BEGIN` before creating the complete fresh schema in `event_db`. Each test still gets its own database; schema, durability settings, table selection and sessions are preserved. Application transaction behavior is unchanged.

The alternating same-runner benchmark created six independent databases (three per mode). All 374-table logical schemas, empty rows and pragmas matched. Median schema setup was 1.411s before and 0.566s with explicit BEGIN. The six retained schema records have identical bytes; one representative is stored here, not six independent evidence copies.

The frozen 54-file cohort has the same 824 case identities and multiplicities. The earlier profile was 823 passed / 1 failed plus 18 passing subtests in 1620.68s. Candidate92b6d9145 passed all824 plus18subtests in632.25s. Those full-suite times come from different runners/main checkpoints and are observational; the alternating benchmark supplies the isolated mechanism comparison.

The earlier `test_timeout_after_patch_is_reconciled_without_resend` failure is retained. A later pass does not independently prove the fault occurred specifically after PATCH or repair its phase-sensitive harness. No timeout, assertion, test selection, skip, xfail or production setting was changed.

Public text copies shorten long hashes, as disclosed in PROVENANCE. No log was regenerated. This proves this Python3.11 controlled fixture cohort; it is not an app latency, PostgreSQL, unsupported-Python, migration or whole-app acceptance claim.

SQLite legacy DDL behavior: https://docs.sqlalchemy.org/en/20/dialects/sqlite.html
