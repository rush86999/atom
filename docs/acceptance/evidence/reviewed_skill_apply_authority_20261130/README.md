# Reviewed skill apply: current authority and lost confirmation

Product source: `b18ff3617`. Both public prompt/executable apply routes pass
the explicit applying principal into the existing shared service. Current
User active/status/role/raw tenant/workspace are checked and conditionally
claimed in the promotion transaction, including before replay. Omitted direct
caller identity resolves the saved reviewer against current User data.
ADMIN+ within-tenant cross-workspace policy is preserved. No new engine/table.

The retained negative at `feed811d4` returned200 and installed a skill after a
peer disabled the applying user. The authority repair is `92511dc57`. The
later `95eccc645` negative committed promoted rows but deleted SKILL.md after
lost commit confirmation. `b18ff3617` preserves original packages after a
commit attempt and returns typed503 effect_unknown/do_not_repeat with original
candidate/review identity. Reconciliation returns the original promoted skill
without installing another row. Pre-commit failures retain rollback cleanup.

## Verification and provenance

`verification.json` records terminal cross-version results and15 monitored
source files unchanged throughout each gate, independently byte-matched to Git.
`source_objects.json` uses12-character Git object references. Raw logs and
original negatives remain private in the owned control world; public summaries
do not contain credentials, synthetic token literals or raw error payloads.

The selected gate covers current-user races/replay, within-tenant policy,
file-backed peer sessions, real registry/package/DB operations, ordinary
consumption/dispatch regressions and CI lane preservation. Real shell aggregate
matrix cases are excluded from this local gate; hosted checks remain required.
Existing executable tests use documented deterministic sandbox/model doubles;
new authority/commit tests never execute generated skill code. Authentication
and import scanner are controlled. No live provider, Docker campaign,
PostgreSQL concurrency, arbitrary filesystem-fault, learning-transfer or
whole-app completion claim follows. Original failed controls are preserved.

One earlier broader run had78passes/1failure on each interpreter because its
foreign artifact setup used a reviewer outside that workspace. The fixture now
uses a real destination reviewer; hostile caller scope/assertions are unchanged.
The initial authority route fixture similarly identified a nonexistent admin;
it now creates a real principal. No test was deleted, skipped or xfailed.
