# Current-authority skill-package creation

Goal14 direct-mutation truth and Goal6 reusable employee skills. Accepted baseline
`d2607c9ac`; this is an open work order, not acceptance or whole-app completion.

## Confirmed public baseline

The public `POST /api/admin/skills/` returned200 and published a package after a
peer transaction deactivated, demoted or reassigned the admitted administrator
during security scanning. All three changes were confirmed by a fresh SQLsession;
the unchanged-authority twin passed. Corrected probe:3failed/1passed in4.72s.
The route, builder, platform-admin guard and delete-service sources are identical
to accepted main. Identity and static scanning are controlled; the actual platform
admin guard, route, scratch SQL and scratch files execute. No script is executed.
Original fixture constructor/random-seed errors are retained but not defect proof.

## Required result

- Capture current active workspace_admin+ authority before scanning; bind exact
  raw user status, role, account and workspace at the publication claim. A losing
  actor claim preserves peer authority and writes no published package/receipt.
- Bind complete requested metadata/scripts and the exact package destination.
  Preserve safe paths, security scanning, anchored stores and existing responses.
- Reuse existing SkillBuilder staging/atomic publication and package lifecycle
  receipt patterns. Do not add a permission engine, table or alternate skill store.
- One original operation and sealed receipt; replay cannot overwrite a later
  package, republish after deletion, reset a peer, or treat same-named content as
  proof of this operation. Retained ownership and content evidence must agree.
- Known pre-publication refusal reports effectnone. Lost commit confirmation is
  uncertain with original identity/do_not_repeat; failed readback cannot certify
  success. Preserve a possibly committed package rather than blind compensation.
- Preserve caller pending/flushed/SQL work. Never commit unrelated caller objects.
- API fault twins cover active/revoked authority, competing publication, changed
  material, replay, rollback, post-publication receipt failure and readback failure.
  Qualify Python3.11/3.14, affected callers, CI admission and exact remote head.

## Neighborhood and design constraints

`SkillBuilderService.create_skill_package` is also called by Memento promotion.
That internal caller must retain its existing interface/semantics. Package consumers
include agent evolution and reviewed improvement. Deletion already uses a durable
pending intent before a separate filesystem effect, explicitly without claiming
cross-store atomicity. Reviewed improvement preserves its deterministic package
when commit confirmation is lost. Reuse these conventions, not a second runner.

Authority must be captured before scanning and claimed again at publication;
a fresh post-scan lookup alone would silently move the operation to another account.
An SQL row lock does not itself lock a filesystem path. Durable original-operation
ownership and exact material are both required for recovery, including peer twins.

References: [Python filesystem replacement](https://docs.python.org/3/library/os.html#os.replace),
[AWS dual-write and idempotent consumer guidance](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html),
[PostgreSQL row-lock semantics](https://www.postgresql.org/docs/current/explicit-locking.html#LOCKING-ROWS).
The outbox guidance motivates a durable intent/idempotent reconciliation; it is not
permission to add a broker or claim atomicity across this local app's SQL/files.

## Boundaries

Single-tenant local app; preserve existing personal-scope compatibility without
adding SaaS requirements. Scratch DB/files only. No provider/model, live credential,
script execution, deployment or new elapsed-wait campaign. PR1091 remains separate
at its exact remote head; do not mutate or replay its closed source-bound work.
