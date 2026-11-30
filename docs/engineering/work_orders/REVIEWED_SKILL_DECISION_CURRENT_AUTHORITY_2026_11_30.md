# Reviewed-skill decisions: current reviewer and exact material

Owned successor branch `codex/reviewed-skill-review-authority-20261130` begins
at PR1087 evidence dc0e81a55. PR1087 remains a separate submitted application
repair; do not rewrite it with this decision family.

## Runtime negative

The actual public skill approve and reject routes return200 and persist the
review decision after a separate peer connection disables the reviewer between
entry authorization/target lookup and the status write. File-backed SQLite;
real router, candidate and peer User write; auth transport controlled. No skill
application, scanner/model transport or generated code execution occurs.
Python3.11 negative:2failed/2passed,19.59s. Both valid twins pass. Original log
retained privately at /private/tmp/atom-review-authority-baseline311-20261130.log.
The product source is dc0e81a55; no decision repair has been implemented.

## Required engineering contract

Trace ordinary callers, approve/reject, apply, validation/sandbox writers and
parallel tool-mutation review. Extend the existing reviewed-improvement service
and existing audit ledger; do not create a second learning/review engine.
Re-resolve current User and claim frozen id/status/active/role/raw tenant and
workspace in the decision transaction. Preserve tenant-admin versus workspace
reviewer policy. Bind target employee current scope and exact candidate material,
review revision and prior allowed status so stale writers cannot certify another
snapshot or overwrite a peer review/application. Preserve review digest format
consumed by prompt and executable application. Denials write no review/audit and
preserve the peer authority/material.

Use durable original operation identity and same-transaction safe audit evidence
for replay, changed-operation material conflict, confirmed rollback, committed
readback failure and genuinely lost confirmation. Replay must recheck current
authority. No raw generated code, factor/credential material, SQL or exception
text in public diagnostics/audit. Do not treat a reported DB commit as receipt
verification or a lost response as rollback. Preserve original negative evidence.

## Product and verification contract

Approval remains exact human review, not application or autonomous execution.
Rejection creates no skill/package. Qualify real public approve/reject valid and
negative twins; active/status/role/tenant/workspace/deletion races before claim;
material and target changes; competing decisions/apply; unchanged state on
refusal; original receipt replay; uncertainty and safe diagnostics. Run both
supported qualification interpreters and affected ordinary skill/agent/graduation
controls, register CI additively and publish source-bound evidence. Do not call
learning transfer, graduation, PostgreSQL concurrency or the app complete from
this controlled decision family. No live provider/model or external action.

## First implementation checkpoint (not complete)

The existing reviewed-improvement module now supplies a shared review snapshot
claim, reusing the current applying-user authority claim. Both decision routes
freeze the principal id and candidate snapshot before target authorization.
The transaction claims current User fields, current employee scope and exact
candidate scalar/physical nullable JSON material before updating status. The
physical JSON snapshot prevents ORM rollback/refresh from silently approving
new content and distinguishes SQL NULL, JSON null and empty objects in claims.
The existing revision predicate and reviewed digest remain intact.

Initial narrow gate46passed Python3.11; expanded authority/deletion gate56passed
on EACH interpreter. Current material-race gates are separate and must finish
before publishing their results. No prior negative has been regenerated.
This is NOT the complete work order: durable operation/audit receipt, replay,
rollback/commit/readback uncertainty, diagnostic breadth, wider qualification
and additive CI registration remain open. No decision PR is authorized for
acceptance from this checkpoint alone.

A single OpenCode Go DeepSeek Flash advisory completed on the anonymously
published earlier apply work order with tools denied and no fallback. Root
assessment retained privately: its concurrency checklist is useful, but stale
snapshot comments are not evidence against subsequent runtime tests. Console
Free remains429-limited until2026-12-01T00:00:00.210446Z; no early retry/rotation.

The material-race gates subsequently finished68passed on EACH Python3.11 and
3.14 (63.80s/65.02s). Both are terminal0; runtime/test files are now unlocked.
They cover both public decisions, six authority changes and six peer material
changes, plus existing route/apply/executable regression controls. This does
not close the receipt/replay/uncertainty requirements listed above.

## Receipt/replay negative

At833876371, four public controls fail normally (Python3.11,19.38s):
approve/reject expose no operation/audit identity; repeating one supplied
operation does not reconcile the original decision/revision. Raw log retained
privately at /private/tmp/atom-review-receipt-negative311-20261130.log.
These are independent of the68-pass authority/material qualification.

## First receipt implementation and withheld faults

Shared review_skill_candidate_decision now uses the existing AuditLog row and
existing keyed review fingerprint primitive. Operation identity, actor/scope,
request digest and exact result digest commit with the decision, followed by a
fresh-session audit/target verification. Initial38 controls pass Python3.11.
The subsequent public fault matrix finishes12passed/4failed: missing audit
can recreate the review, and a later target change is misclassified as a new
request conflict. These four failures are retained before correction in
/private/tmp/atom-review-ledger-fault311-20261130.log. Do not accept this draft.

## Corrected backend receipt checkpoint

The later matrix closes the four48fa2cd2d gaps: the current candidate retains
only its operation locator (AuditLog remains the sole receipt), so a missing
audit refuses reconciliation without recreating it. Request identity binds
caller/decision/candidate/tenant; later durable material changes are separately
reported committed_unverified. IntegrityError is effect=none only after a fresh
read finds no receipt AND the unchanged prior target; missing readback is not
rollback proof. Lost commit confirmation, lost IntegrityError confirmation,
failed readback, changed authority, missing/wrong audit, changed target and
opposite decision have real public twins. Preflight DB failures return safe
typed errors without synthetic private SQL/parameter markers in response/logs.

Both Python3.11 and3.14 gates finish94passed (94.87s/95.21s), including existing
prompt/executable application and route regressions. No local gate is live.
This checkpoint is not ready for final acceptance; broader requirements below
remain open, including rollback-failure diagnostics and independent concurrency.

## Additional ordinary-consumer requirements from caller trace

AutoDevReviewPanel.act currently posts no operation identity, has no synchronous
duplicate guard and reports Action failed/try again. Ordinary UI must retain
one operation locator per reviewed decision, disable blind automatic retries,
render uncertainty honestly and reconcile server state/reload without a second
review revision. Trace current-principal cache helpers before adding storage.
The list truncates proposed code; the actual human-review snapshot/version must
be bound at the producer/consumer boundary rather than silently certifying a
newer candidate. Do not force-enable deferred product capabilities.

New receipt-backed review bindings must also be consumed safely by apply:
when review_decision_operation exists, independently verify its original sealed
audit/scope/material witness and claim it in the application transaction. A
missing or altered new receipt must not become permission through the existing
review_binding digest alone. Preserve explicitly modeled legacy/direct trusted
review controls without inventing a parallel receipt engine. Qualify public
review-to-apply/browser twins, stale-view and response-loss behavior before
claiming the decision family complete. ParentPR1087 must be normally integrated
for its actual-world reviewer fixture and merged-main base before final gates.

## Apply-witness negative

At24384be52, both apply surfaces still install a reviewed skill with a missing,
wrong-scope or malformed original review audit. Public file-backed probe
finishes6failed/2passed Python3.11,23.31s. Valid prompt/executable twins pass.
Original log retained privately at /private/tmp/atom-apply-review-negative311-20261130.log.
This directly confirms the downstream witness requirement; no review family
acceptance may omit it.

## Application receipt witness checkpoint

The one strict audit metadata verifier is now shared by decision readback and
application. New reviews bind their operation inside the review and document,
and the sealed existing AuditLog receipt includes the reviewed material digest.
Apply verifies exact original actor/revision/digest/scope/seal/result, claims
that audit row conditionally and binds the complete candidate snapshot in the
same transaction. Promotion replay reconstructs the signed prior review state
without trusting an erased receipt. Explicit legacy/direct trusted reviews stay
modeled; removing new locators cannot fall into legacy while its audit exists.
No second review engine, receipt table, migration or credential store is added.

First prototype refused valid receipts because SQLite CURRENT_TIMESTAMP lacks
fractional seconds while ORM binding adds them. Read-only scratch measurement
found physical timestamp predicate1match versus ORM-formatted0matches. Audit
claim now freezes its physical timestamp representation without weakening the
remaining row predicates. Original prototype13failed/55passed log retained
privately; corrected narrower68pass gates and expanded104pass gates follow.

Expanded gates finish104passed EACH Python3.11/3.14 (126.57s/130.18s), including
missing/wrong/malformed/erased receipt, injected losing audit CAS, promoted
replay, authority/material, commit/rollback/readback and existing prompt and
executable lifecycle controls. Injected CAS0 is not PostgreSQL concurrency.
All local gates are terminal; public/source-monitored final evidence remains
separate from these intermediate logs. UI/current-view operation recovery,
rollback-failure diagnostics, parent integration and CI registration remain open.

The bounded public-only Go GLM Flash CLI proposal completed0 with zero tool
events, but root rejected its wrong body-vs-query operation placement, blanket
409-as-success and reload-unsafe last-ref design. No generated patch was applied.
Reuse only the synchronous duplicate guard and retry:false ideas after ordinary
API/component/browser tests. Root remains final verifier and product owner.

## Rollback diagnostic negative

At1e49de5bc, both decisions lose the safe typed commit-uncertainty response
when rollback itself fails. Two public failure controls finish2failed17.66s
on Python3.11, log retained privately at
/private/tmp/atom-review-rollback-error311-20261130.log. Actual commit/audit
precede the synthetic confirmation and rollback failures. No provider is used.

## Ordinary component recovery negative

The existing AutoDevReviewPanel mounted under React Testing Library confirms
three failure-first controls: no operation/view-version query, duplicate taps
issue duplicate POSTs, and503 unknown confirmation offers try-again rather
than blocking another decision. Node22.22.3/Jest with watchman=false finishes
3failed3.694s, /private/tmp/atom-review-ui-negative-node22-20261130.log retained.
Transport and socket are doubled; this is component evidence, not a live
browser/backend campaign. Shared installed dependencies are read through an
owned worktree symlink; no install or owner-source edit occurred. Earlier
Watchman sandbox and guessed Homebrew Node path launches did not run tests
and are excluded from these results.

## Rollback cleanup correction

Review API cleanup now cannot replace the original typed refusal/uncertainty
with a second rollback exception. Both public lost-confirmation/rollback-failure
twins reconcile to the original single receipt after availability returns.
The broader recovery/witness/authority/route selection finishes80passed EACH
Python3.11 and3.14 (121.08s/126.95s), with raw logs privately retained at
/private/tmp/atom-review-rollback-fixed{311,314}-20261130.log. No local test is
live. UI recovery/view binding, parent integration, CI registration, actual
browser/source-frozen final qualification and final evidence remain open.

## Review view-contract negative

At9df32af84, a public file-backed producer/consumer probe finishes6failed/1passed
Python3.11,22.50s. Missing-workspace team leads/workspace admins see the tenant
proposal because the list skips its workspace filter; the intended tenant-admin
control passes. Skills expose only the first2000 code characters, no complete
view/version/context, and explicitly supplied stale-view parameters are ignored.
The requested version/context producer is a missing contract, not a claim that
old clients already sent one. Raw log is privately retained at
/private/tmp/atom-review-view-negative311-20261130.log. No mutation/model effect
is used by read controls; stale-version controls retain their actual writes.

## Versioned reviewer view server checkpoint

Skill queues now expose complete proposal code, code_complete, an opaque keyed
full-state/scope review_version and server-authenticated review_context. A
workspace reviewer without a workspace sees no skills; ADMIN+ keeps the existing
within-tenant policy. Tool-mutation policy is unchanged. Both decision routes
accept optional expected_review_version and bind it into the original operation
intent. A stale supplied view refuses before effect; replay with the same old
view reconciles the original receipt even after status/view changes. A changed
client version under the same operation conflicts. The receipt returns the
original reviewed_version. Signed older unversioned receipts are normalized
only after their original signature verifies; unversioned trusted API callers
retain explicit current-snapshot semantics. The ordinary UI must use versioned
requests; a version does not prove human attention or confer authority.

The view/receipt/witness/authority/route gates finish85passed EACH3.11/3.14
(136.01s/137.74s). Four additional real queue→decision→old-view replay/peer-edit
controls pass3.11 (25.58s). This is server contract qualification, not completion
of the still-failing component/browser recovery work. No local gate is live.

## Ordinary component operation/reload checkpoint

AutoDevReviewPanel now uses its server review_context and complete view/version,
one persisted opaque intention before dispatch, synchronous duplicate guard and
retry:false. operation_id/expected_review_version are query parameters. Only a
receipt matching candidate/operation/view/audit/type/status is called confirmed.
Unknown outcomes retain the original reference, block new/opposite decisions
and Apply, and offer an explicit Check original decision. Reload does not
auto-POST; explicit reconciliation reuses the original view/operation. The
reference cache namespaces server principal/tenant/raw workspace, strips any
business fields, rejects traversal references and cannot clear a newer intent
from a stale confirmation. It is not a receipt or permission store. A storage
failure refuses dispatch. Incomplete proposals explain their disabled review.
Existing pure client nonce generation is reused; tool-mutation behavior stays
on its existing path. No code/model execution or new engine is introduced.

Component/page/cache gates finish31passed across4suites (Node22.22.3,3.073s)
and tsc --noEmit --incremental false exits0. Original3 UI failures remain at
8236352f3. The first expanded run22passed/3failed exposed old test fixtures with
no server context/version or verified receipt; those now return real-shaped
receipts and assert the query/retry contract. The unverifiedHTTP200 negative
remains and passes as refusal. Private logs:
/private/tmp/atom-review-ui-privacy-20261130.log and empty passing tsc log.

This is controlled component/API contract evidence, not a live browser result.
ParentPR1087 integration, actual browser public view→review→apply/unknown/reload
twins, broader source-monitored qualification, additiveCI and final evidence
remain required before submitting/accepting the whole decision family.

## Integrated local submission — PR1088

Current-main integration49bc36b65 passed236 affected controls on each Python3.11/3.14 (192.26s/197.24s), all28 monitored files unchanged. The shared existing CI contract separately passed692 controls, including the625 shell combinations deselected in that affected gate. Frontend31 controls and TypeScript pass at UI2ca6e10c5. Actual served Agents/Fixes normal and lost-confirmation twins pass at49bc36b65 in40.07s: complete code, original viewed version/operation, one review audit, no automatic reload POST, explicit original reconciliation and separate prompt-only application. Current/ pending action bounds pass after the measured pending-label overflow repair.

Draft PR1088 includes applicant PR1087 and targets main so branch-filtered hosted checks run. Applicant PR1087 must merge first; final remote-head CI and subsequent main reconciliation remain pending. Evidence is in docs/acceptance/evidence/reviewed_skill_decision_20261130/. Earlier product negatives and failed browser-fixture worlds remain retained and separately classified. No live identity/provider/model, generated-code execution, PostgreSQL concurrency, day-scale learning transfer, graduation or whole-app acceptance is claimed.

## Hosted producer-fixture follow-up

Atad9626d68, hosted backend-core had1051passed/1skipped/1failed. The real Memento lifecycle test supplied only current_user.id to the direct list route; the new fail-closed missing-workspace filter correctly returnedzero. Its fixture now creates an active scoped team_lead User and uses it, with an additional missing-workspace zero-row twin.17 focused producer/read-boundary controls pass on each interpreter (28.35s/29.01s). No product scope or runtime changes, no tests waived. The new pushed head requires fresh hosted checks.

## Main integration after parent apply merge

Parent PR1087 merged as aad7499f0. Normal main merge preserves the versioned-decision and sealed-review claims; its nested snapshot claim invokes the accepted applying-user guard. All backend/core, backend/api and frontend bytes exactly match qualified reviewer head51f0d6354. Additive CI registration67 controls pass21.99s (625 unchanged shell combinations retain prior proof). Existing local236-per-version, hosted fixture17-per-version, UI31/TypeScript and actual browser2 results remain at their recorded scopes; no new run is fabricated. Exact new-head hosted checks remain pending.
