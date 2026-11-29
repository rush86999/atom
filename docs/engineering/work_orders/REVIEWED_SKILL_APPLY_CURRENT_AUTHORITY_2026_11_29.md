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
