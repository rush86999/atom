# Project write authority and prior-material repair

Runtime `c0238f330` passed **44 controls on Python3.11 and3.14 each**, with no failures, errors, skips or source changes. These include21 current-authority/material controls and23 existing project/task regressions in the already CI-covered modules.

The three original failures are retained: after-resolution deactivation still created/edited a durable project with HTTP200, and a stale edit replaced the peer's committed name. The unchanged-caller control passed. The exact original probe then passed4/4 on the repair.

The repair reuses the authoritative active-user claim, conditionally claims current workspace tenant, and compares id/workspace/name/description/physical nullable metadata before applying only requested editable values. SQL NULL, JSON null and empty-object compatibility, changed metadata refusal and preservation of an unrelated financial writer are covered. No schema or new permissions engine is introduced.

This mounts the real router against scratch SQLite with controlled authenticated-user resolution and deterministic peer hooks. It does not qualify normal token authentication, PostgreSQL/multi-worker operation, full project ORACLE, exact-operation receipts/replay or all commit-loss cases. Those requirements and the whole app remain open.

The original probe is tracked unchanged as `baseline_probe.py`. To reproduce its baseline, copy the existing `backend/tests/test_web_projects_durable_boundary.py` fixture at baseline394f8caa790b into scratch beside it as `retained_existing_tests.py`, use TESTING=1 and an explicit scratch DATABASE_URL, disable unrelated conftests/plugins, then run the four probes. Do not point the harness at a live database. Original logs, JUnit and scratch records are retained at paths in the JSON files; they have not been overwritten or represented as tracked artifacts.

The manifest records Git blob prefixes at the runtime checkpoint and for these four artifacts, excluding itself. Integration #1107 is preserved unchanged.
