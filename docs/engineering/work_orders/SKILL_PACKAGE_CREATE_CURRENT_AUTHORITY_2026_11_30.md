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


## Runtime checkpoint, not acceptance

The existing package service now also owns creation: capture current authority
before scanning, claim exact role/status/raw account/workspace, commit one sealed
intent, and claim again before publication. The builder's optional guard uses
native no-replace rename (Mac RENAME_EXCL / Linux RENAME_NOREPLACE / Windows
rename); unsupported filesystem semantics refuse rather than fall back to an
unsafe check-then-replace. The ordinary Memento builder interface is unchanged.
A hidden signed publication proof binds original operation/material and actual
directory generation. It is not listed as a user script. Reconciliation cannot
republish after deletion or certify a copied same-content directory.

SQL and filesystem remain separate. Confirmed failure before rename removes only
the exact unpublished intent. Once publication is observed, later SQL failure
cannot report effectnone. Lost confirmation preserves the original operation and
package. Fresh final readback includes current actor authority, signed receipt
and exact file generation. Caller dirty state is preserved; already-emitted
caller transactions are refused without commit/rollback of that caller.

Retained first implementation fault matrix:4failed/14passed. Post-commit readback,
late authority, unpublished-intent cleanup and staging failure were repaired.
A separate IntegrityError twin was2failed; confirmed initial rollback now reports
not_applied/effectnone while failure after publication remains committed_unverified.
The expanded create plus original delete gate is38passed on3.11 (27.63s) and3.14
(30.93s). These are scratch API/filesystem controls, not PostgreSQL/multi-worker
qualification. The native helper ran on this Mac; other OS runtime remains open.

CI admission initially omitted the existing extra-lane name ledger (65pass/2fail);
that ledger is now preserved and extended, and registration is67pass/625deselected.
The625 unchanged aggregate combinations are not represented as a new full run.

Older route-unit/Memento selection: accepted-main-equivalent baseline53pass/32fail;
initial candidate39pass/46fail (14introduced fixture failures, not baseline).
The first route-unit module's mock DB/user and invented builder success were
replaced with real current User rows, scratch database and a spy on real staged
files. An intermediate nonexistent email_verified fixture field was removed;
those19setup errors remain retained, not qualification. That module now21pass.
The broader selection used a private leaf model/network guard to prevent download
or inference; this is not model-quality evidence. Full corrected comparison and
source freeze remain pending. No test was deleted, skipped or xfailed.

## Required consumer follow-through

The existing `pages/admin/skills/new.tsx` submits without an operation identity,
accepts HTTP200 without reading a receipt, and enables a new submit after an
uncertain response. Close this same-family user-boundary gap before acceptance:
retain one user/package operation across uncertainty/reload, verify the exact
receipt, do not repeat publication, and inspect/reconcile only the original
operation. Reuse existing credential and package lifecycle mechanisms; preserve
core/full product-profile boundaries. The current runtime checkpoint is not a
finished submission while this consumer and broader checks remain open.

Native reference: [Linux no-replace rename](https://man7.org/linux/man-pages/man2/rename.2.html).
Mac constants/signature were verified in the installed SDK `sys/stdio.h`:
RENAME_EXCL0x4 and renamex_np; no guessed fallback is used.


### Script byte preservation follow-through

A further valid-input twin exposed universal-newline readback falsely refusing
CRLF scripts (plain and Unicode filenames):2failed on the runtime checkpoint.
Script writes now preserve exact UTF-8 bytes and line endings. Validation checks
actual file identities/count and bytes, not normalized text or guessed filename
normalization. This also rejects filesystem filename aliases without rejecting a
single valid Unicode filename. Both exact probes pass (2.82s). Expanded cross-version
qualification is still required for this successor; prior38results keep their source.


### Source-bound runtime and consumer negative

At `c092b290cd30`, the expanded contract plus retained deletion file passes40
on3.11 (41.81s) and40 on3.14 (42.66s). Six monitored backend/test sources were
unchanged. Corrected affected selection53pass/32fail (24.94s), with exactly the
same32 failure identities as accepted-main-equivalent baseline,0introduced and
0resolved. The route-unit module's21 controls use real current users/files;
the remaining coverage-file fixture failures stay named historical failures.

One bounded public-source OpenCode Go GLM5.3Flash advisory was attempted only
after unauthenticated GitHub reads matched the three source files to Git. Tools
were denied and no fallback allowed. It timed out90seconds with only a step-start
event: no findings or independent-verdict credit, no inferred quota exhaustion.

The creation-page negative is now mounted and reproduced: HTTP200 with only
success:true displays created-success and refreshes the catalogue. The selected
new control fails; six existing cases were unselected, not newly skipped. The
first wrong-CWD edit/selector attempt is retained as unqualified harness output.
No browser, provider/model or script execution was used for this component check.
The family remains open until receipt validation, persistent original identity
and original-operation recovery are implemented and qualified at the consumer.


### Original-operation consumer checkpoint (not final acceptance)

The creation page now persists only actor, original operation and requested name
before submission. It validates the correlated verified receipt, blocks repeat
publication after uncertainty, and restores the original intent on reload.
Read-only original-operation inspection and explicit receipt-only reconciliation
reuse the existing package service; neither scans, stages nor republishes scripts.
Current actor/scope is checked before package access. A changed viewer cannot
receive an old viewer's success or retained draft. Known pre-effect security
refusals retain their findings and return the original operation with effect=none.
No script is executed by creation; page copy states later authorized use.

Updated create plus retained deletion controls:48passed on Python3.11 (37.85s)
and48passed on3.14 (36.80s). Mounted page controls:18passed (1.864s), including
receiptless HTTP200 refusal, lost confirmation/remount, original-only settlement,
viewer switch, storage failure and duplicate-click suppression. TypeScript
noEmit/incremental=false completed successfully. The page's earlier false-success
negative remains retained at its declared source; it was not regenerated.

These are service/component results, not a served-browser acceptance. Remaining:
real page/gateway/SQL/files normal and lost-confirmation recovery in an isolated
world; updated affected comparison and CI registration checks; source-frozen
tracked evidence and hosted checks. No live model/provider, script execution,
new schema, profile broadening or cross-store atomicity claim.


### Served profile and catalogue findings

The first browser setup incorrectly expected the creation page in the core
profile. The real guard correctly renders Governance deferred. This is retained
as a harness expectation failure, with a separate explicit core refusal passing.
The full-profile setup must configure both the frontend and backend profile;
setting only the frontend left the backend's cached public profile at core.
That incomplete run was stopped with only its owned child processes terminated.
No release guard or role was changed.

With both profiles configured consistently, normal and lost-confirmation creation
reach their verified success state, but both fail the catalogue assertion: Next
normalizes the final slash away, and the backend slashless URL has POST only, so
GET returns405. The retained direct API negative is1failed/1passed across the two
URL forms. Both now use the same authenticated list handler; the twin is2passed
(3.09s). A fresh served full-profile qualification remains required after this fix.

Updated affected comparison at the original-operation checkpoint:53passed,
32failed in20.80s, exactly the same32 historical failure identities, zero new
failures. The selected CI ownership/registration checks pass42 with650 unchanged
aggregate combinations deselected; this is a different selection from the earlier
67-control gate and is not represented as a full rerun.


### Integrated canonical transport and visual follow-through

Accepted feedback main was normally merged at eae91678b, preserving both CI
ledgers and using the canonical SDK credential resolver. No auth engine was
duplicated. An earlier pre-integration browser attempt exposed the known
SDK-session/local-storage race and remains an incomplete diagnostic.

Integrated controls:50passed on3.11 (52.35s) and50 on3.14 (59.49s);105 frontend
package/auth-neighborhood controls pass (4.576s), and TypeScript is clean.
Fresh main-equivalent/candidate affected comparisons both53pass/32fail, with
exactly matching32 failure identities. Selected CI ownership checks42pass
(6.16s),650 unchanged combinations deselected.

The integrated browser initially passes core refusal and lost recovery. Normal
creation verifies its receipt and refreshes the catalogue but observes two POST
requests due to Next's308 slash normalization. The client now uses the canonical
slashless URL; both full-profile twins pass (29.62s), each one POST, one static
scan, one receipt, with one original-operation GET after lost confirmation and
no new publication or generation change. The earlier core refusal remains valid.

Visual inspection additionally found dark text on this page's fixed black cards
under the light app theme. Page, catalogue and scanner text now retain readable
light foregrounds on those fixed dark surfaces. Final browser qualification
measures rendered text luminance and captures the complete page; this successor
has not yet been represented as visually accepted. No profile/role changes,
model calls, script execution or cross-store atomicity claims are introduced.


### Source-frozen readable browser result

At f656bfe9bc86 the complete three-case browser run passes3 in41.38s, with
monitored source unchanged: core remains deferred with zero creation/audit; full
normal and full lost-confirmation each produce one creation request, one scan and
one signed receipt. Lost confirmation survives a reload, checks the original once
and preserves the package generation. Rendered heading/form/catalogue/scanner
contrast passes the measured threshold. Final frontend neighborhood105passed
(2.63s). These are controlled identity/static-scan worlds using real page, gateway,
SQLite and files; no scripts or models were executed. A capture-only follow-up
scrolls the inner app container to show success/catalogue in the normal screenshot;
it does not change any runtime behavior or reinterpret earlier negatives.

API_REFERENCE.md now documents the existing guard, canonical URL, original-only
recovery and separate SQL/filesystem durability boundaries. Global goals remain
open; this family still needs source-bound evidence and exact-head hosted checks.
