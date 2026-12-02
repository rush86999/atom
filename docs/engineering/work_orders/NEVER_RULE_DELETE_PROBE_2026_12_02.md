# Never-autonomous rule deletion: source-bound probe

Base main:26737dbd9. Qualification only; no product change or reproduced failure yet.

Source trace: core.autonomy_policy.update_never_rule already claims id/owner/revision in SQL. delete_never_rule loads id/owner, then ORM-deletes without binding its loaded revision. The mounted DELETE route calls that same function. Source history and NEVER_AUTONOMOUS_TASK_BASKETS_2026_11_16.md retain accepted #977/#1000 matching, scope and UPDATE race proofs. Those acceptances stay closed; this probe asks a distinct DELETE race question, not whether the entire feature is broken.

Hosted-only two-case test: unchanged own-rule deletion succeeds; an independent connection enables/revises the rule immediately before the original DELETE statement, and the stale deletion must refuse and preserve the newer policy. Reuse ActionAutonomyRule and existing policy functions. No new engine/schema, policy broadening, live agent/model, operator DB or local app process. TESTING scratch SQLite only; not PostgreSQL/multiworker proof. No default review-mode/classifier/clearance changes.

Read actual result before any repair. If reproduced, preserve the negative and trace every service/HTTP/UI delete caller before adding a revision claim; preserve existing update/owner/matching semantics and privacy. Post-commit uncertainty, current actor and original-operation receipt semantics require separate explicit coverage before claiming broad ORACLE qualification. A two-case fix cannot establish whole autonomy or app completion. All143 original claims/18 goals/app_complete:false preserved.

## Measured negative and candidate

Hosted source39e570d78, run46964956563/job143763173829:1passed/1failed. The unchanged owner delete passed; independent peer enable/revision committed before DELETE, then the old delete removed the peer policy. Original JUnit and raw job log are retained unchanged. This is a reproduced DELETE race, not a claim that accepted matching or UPDATE fencing failed.

Candidate reuses the existing revision model: conditional id/owner/loaded-revision DELETE, optional expected_revision for stale-entry refusal, current revision409 and cross-owner/missing404. Legacy omitted-precondition callers still claim their loaded revision. The panel sends the displayed revision, retains conflict state until explicit reload, and labels missing deletion confirmation honestly. Permanent independent-peer enable/replacement/deletion/owner-change and mounted stale/foreign/positive controls join the already selected rule-write-fence file; two UI controls extend its existing full-file selection. Existing primary CI workflow and policy semantics are unchanged.

Pending hosted qualification only: original2cases plus all6 existing policy files in separate scratch databases, full AutonomyPanel suite and TypeScript. No local app imports/tests/world/build/install. This does not add actor-claim/atomic receipt/replay semantics or certify the full ORACLE mutation family, live autonomy, model judgment, PostgreSQL or multi-worker execution. Preserve those explicit remaining obligations.


## Scoped positive and delivery qualification

Executed product source0b9d56f5c, run46970052693: the original2-case probe passes; the six complete existing policy files pass100cases (18entry identity,17profile isolation,30review authority,12write fences,13rules,10task scope), with zero failures/errors/skips. Full AutonomyPanel26tests and TypeScript pass. Raw originals remain retained; these are Python3.11/scratchSQLite/controlled-auth API and component proofs, not browser or PostgreSQL acceptance.

The delivery adds four permanent omitted-precondition peer-race variants to the already-gated complete write-fence file, so future CI cannot accidentally bypass the revision fence for legacy callers. Those four additional cases await final-head CI; the source0b report does not claim them passed. App runtime and UI bytes are unchanged from executed0b. The diagnostic generator also masks its disposable signing key before writing the job environment. Earlier raw logs remain private, and public derivatives explicitly redact the generated fixture value.

Final17delivery gates/current-main/review remain required. Original143claims/18goals/app_complete:false unchanged.
