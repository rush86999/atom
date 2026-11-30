# Reviewed skill application: current applying authority

Base: main `4904f170c119`. Ownership: root, isolated branch
`codex/reviewed-skill-apply-authority-20261129`.

## Confirmed negative

Both mounted POST `/api/autodev/skills/{candidate_id}/apply` and
`/apply-executable` accept the entry-authorized user after a separate session
commits `is_active=False` before the shared application consumer. Both return
200 and install the skill. Unchanged-user twins pass. The initial Python3.11
probe observed two passing twins and two failing refusal controls; runner
termination is tracked separately from assertions. Raw logs stay private at
`/private/tmp/atom-reviewed-authority-baseline311-no-plugin-20261129.log`.
The first launch stopped before collection because pytest-rerunfailures tried
to bind a forbidden socket; the replacement disables that unrelated plugin.

Authentication transport and security scanner are controlled. Route, saved
review, database mutations, registry and package creation are real. Existing
fixture uses isolated in-memory SQLite and separate sessions on StaticPool;
this serial committed-peer test does not prove PostgreSQL concurrency.
No generated skill execution, Docker or live model/provider is involved.

## Required repair and qualification

Use the existing shared reviewed-improvement service, not a parallel engine.
Pass the explicit applying principal from both routes, resolve current User
before replay or effects, and bind the frozen authority in the transaction
with candidate/target claims. Preserve ADMIN+ within-tenant cross-workspace
policy and TEAM_LEAD/workspace-admin workspace limits. Preserve direct callers
with an explicit, authoritative reviewer policy rather than a silent bypass.

Cover active/status/role/tenant/workspace mutation and deletion before claim,
same-operation replay with changed authority, valid prompt/executable twins,
exact reviewed material and target changes, zero rows/packages on refusal,
peer authority preservation, and transaction/package uncertainty. Trace every
caller and existing receipt/package cleanup behavior before editing. Verify
both Python versions and affected reviewed improvement/executable lifecycle.
Publish source-bound sanitized evidence and push intermediate checkpoints.
This family does not qualify arbitrary learning transfer or whole-app goals.

## November30 authority checkpoint

Both routes now pass the explicit applying principal into the existing shared
consumer. Direct callers resolve the saved reviewer against current User data.
The shared consumer checks active/status/role/raw tenant/workspace before
terminal replay, then claims those exact fields by conditional no-op User
update in the same transaction as promotion. Zero-match rolls back. The
existing ADMIN+ within-tenant policy is preserved. No new engine/table.

52 controls passed on each Python3.11 and3.14, including both public routes,
six authority mutations, peer demotion between read and claim, revoked replay,
and existing prompt/executable lifecycle. Real DB/registry/package with
controlled auth/scanner; existing executable tests use their documented sandbox
simulation. No live provider or Docker campaign. Prior37passed/1failed run
exposed a fixture identifying a nonexistent administrator; it now creates a
real principal, without bypassing the new check.

Checkpoint only: wider reviewed callers, ADMIN+ policy twins, file-backed
independent-session qualification, package/commit-uncertainty behavior, CI
registration, source-bound public evidence and final review remain open.

## Independent file-backed and recovery follow-through

The authority controls now use an owned file-backed SQLite world with separate
peer connections. Added ADMIN versus workspace-admin/team-lead cross-workspace
policy twins and an explicit applying user different from the original reviewer.
The first broader run was78passed/1failed on each interpreter: hostile-model
fixture setup itself used a reviewer outside the destination workspace. That
fixture now installs the foreign artifact using a real destination reviewer;
the unauthorized original caller and all hostile-dispatch assertions remain.
Corrected broader gates are tracked separately; no green result is assumed.
All four CI registration ledgers are updated; preservation gate67passed with
625deselected (real shell matrix excluded from this local check).

A separate real-commit/lost-confirmation negative now fails on both apply
surfaces (2failed Python3.11,17.87s). The actual commit succeeds, fresh sessions
find promoted candidate plus one Skill and one registry row, but exception
cleanup removes SKILL.md. Raw log remains private at
`/private/tmp/atom-reviewed-commit-negative311-20261130.log`. This family remains
WITHHELD until cleanup distinguishes pre-effect rollback from lost confirmation,
preserves committed/uncertain packages and reports safe typed uncertainty with
original candidate/review identity. Do not delete or regenerate the negative.
No new registry/credential/receipt engine is authorized or needed.
