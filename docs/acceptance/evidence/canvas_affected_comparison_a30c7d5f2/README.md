# Canvas affected comparison

Pinned main and candidate each produce 367 passing / 55 failing controls on Python 3.11 and 3.14 in the same 21-file selection. Failure identities match exactly. This does not classify all 55 failures as unrelated or qualify whole-app behavior. External transport is blocked; actual correction-model dispatch is disabled, explicit test doubles remain.

The original pre-fixture candidate produced 357 passing / 65 failing controls on 3.11. All ten new failures were repaired with scoped durable positive fixtures and single-transaction adapter assertions, without weakening runtime authority or skipping tests. Original logs, JUnit, source snapshots and SQL worlds remain retained privately under `/private/tmp/canvas-affected-comparison-20261130/`; raw logs are not published because they may contain SQL parameters. `comparison.json` publishes exact failure identities and counts, not private raw payloads.

These results certify candidate a30c7d5f2 only. The later attachment-refusal metadata repair requires its own checks. No model quality, PostgreSQL, multi-worker or whole-app completion claim.
