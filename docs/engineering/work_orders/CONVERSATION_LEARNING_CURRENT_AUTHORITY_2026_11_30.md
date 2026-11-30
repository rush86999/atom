# Conversation learning — current authority at the durable decision

## Confirmed baseline

Base main e4124610f. The real public conversation-learning confirm route returns200 and appends a confirmation after a separate file-backed SQLite session disables, demotes to viewer, or moves the authenticated reviewer after source revalidation but before the existing candidate-write guard. The unchanged reviewer twin passes. Python3.11:3failed/1passed18.75s, original log retained privately at /private/tmp/atom-learning-authority-shape311-20261130.log. Authentication is controlled; existing candidate/source fixtures use only scratch data. This is serial committed-peer evidence, not PostgreSQL concurrency.

The first probe preparation had an incorrect working-directory path, so no tests ran. The initial collected fixture then omitted the schema-required reviewer field and returned422 before entering the hook; it is not a product negative. The corrected request supplies that ignored client field; the route still derives the actual reviewer from authentication.

## Required contract

Trace all candidate writers and consumers: proposal, revise, resolve, confirm, reject, source invalidation, promotion and typed method application, plus direct internal service callers. Reuse the existing guarded candidate mutation and append-only ConversationEvent/employee lesson mechanisms. No second learning engine, table, migration or per-integration rule.

Freeze the authoritative current principal and employee scope, then re-resolve/claim them inside the same serialized candidate write transaction. Status, is_active, minimum existing role, raw nullable tenant/workspace and exact target scope must not drift after entry authorization. Preserve single-tenant local behavior and compatibility scope semantics. A refusal must preserve the committed peer change and append no decision/promotion/lesson. No client reviewer identity may grant permission. Preserve existing source/revision/status/digest/lesson bindings and fresh authorized reads.

Do not commit or roll back unrelated caller-owned changes as a side effect of authority checking. Inspect the existing pre-guard commit and caller ownership before changing it. Audit uncertainty and replay behavior at the actual consumer boundary; do not infer rollback from a lost response. Keep safe diagnostics and the existing ordinary response contracts unless an additive typed outcome is required.

## Qualification and boundaries

Retain failure-first controls, add current status/role/active/scope/deletion and target changes before claim, unchanged valid twins, current authority on replay, and no partial promotion/retirement/event. Check the ordinary UI caller and direct services; run relevant affected controls on Python3.11/3.14. Add CI without dropping established gates and publish source-bound evidence. No live account/provider/model, generated-code execution, send/spend/deployment or live DB. No model competence, unrestricted autonomy, day-scale learning, PostgreSQL/multi-worker or whole-goal acceptance from these controlled probes.

## Caller-ownership negative

The same existing candidate guard commits unrelated caller-owned edits, both pending and already flushed, before the caller chooses to commit. Two direct confirmation twins fail Python3.11 in17.09s; the four original route controls were deselected, not rerun. Original log: /private/tmp/atom-learning-caller-baseline311-20261130.log. An independent fresh session sees the caller's changed first_name immediately after confirmation. The accepted AlphaEvolverEngine already tracks flushed caller sessions through public SQLAlchemy session events and refuses ownership of such work; inspect and reuse/generalize that mechanism rather than introducing an unrelated transaction tracker. No product repair has been made yet.

## Caller ownership checkpoint — not complete

The existing evolution after_flush/commit/rollback tracker is extracted to core.orm_transaction_ownership and imported by both consumers; evolution keeps the same signal. A candidate mutation refuses caller_transaction_pending before entering rollback ownership if the session has pending/new/deleted or already-flushed ORM writes. The existing write fence releases only clean read state. The two caller negatives plus retained evolution caller/parallel controls pass20 tests Python3.11 in31.37s. This changes direct learning-service behavior for dirty caller transactions deliberately; callers retain their edits and may commit afterward. Current reviewer authority is not repaired by this checkpoint. Cross-version and broader conversation-learning qualification remain required.

## Current-authority implementation checkpoint — not final acceptance

Public routes now freeze an explicit server-read actor DTO and pass it into existing service writes. Inside the serialized candidate transaction, a no-op User claim binds id/role/status/is_active/raw tenant/workspace; a current employee scope claim shares the same transaction. A changed principal/employee returns AUTHORITY_CHANGED with refused/effect=none. Entry reads also reject inactive status and refresh the durable User. No client reviewer field grants permission.

Proposal and conditional source/resource invalidations use the same authority path. Invalidation now retires the old promoted lesson and appends its event in one guarded transaction, preserving revision/status checks and append-only history. Explicit trusted direct service calls retain their existing internal semantics; public routes always pass the actor DTO. The six new authority/caller controls plus existing public conversation-learning routes pass32 tests Python3.11 in39.11s. Expanded status/target/deletion/replay, service/source-invalidation, caller and cross-version qualification are still required; this checkpoint is not ready for acceptance.

## Broader retained findings and SQL caller negative

Initial full conversation/native-chat/evolution gates finish156passed/1failed on each interpreter (210.86s/222.81s); all10 monitored files are unchanged. The sole failure is the dialect mock retaining the old commit-before-lock expectation. It is updated to forbid commit and require clean rollback while retaining BEGIN IMMEDIATE and PostgreSQL FOR UPDATE assertions.

The40-case public writer matrix initially finishes35passed/5failed113.49s. All five failures are deletion-fixture setup errors: ORM User deletion attempts to null the required owned Canvas.created_by before the request. Physical User-row absence is now modeled through explicit SQL DELETE, with no production schema or authority bypass; the actual route must still deny the absent principal. These are fixture failures, not accepted negatives or skipped controls.

A further real caller negative fails1 test Python3.11 in17.01s: a pending Session.execute(update(User)) is not in Session.dirty or the flush tracker, so the candidate guard rolls it back. Original log: /private/tmp/atom-learning-sqlcaller-negative311-20261130.log. Do not claim generic caller ownership safe until this path and raw-connection variants are qualified.

Design references: SQLAlchemy documents SessionEvents.do_orm_execute for Session.execute and ORM bulk DML (https://docs.sqlalchemy.org/en/20/orm/session_events.html#execute-events). PostgreSQL16 documents pg_current_xact_id_if_assigned without assigning an XID to otherwise read-only work (https://www.postgresql.org/docs/16/functions-info.html); a transaction first acquires its real XID on a database write. Any dialect-specific ownership check must remain side-effect-free and fail closed when ownership cannot be established. No live PostgreSQL qualification is inferred from those documents.

## Extended ownership repair checkpoint

The one shared tracker now marks public Session DML execute events and clears only at root transaction end (a savepoint rollback cannot erase outer work). It also checks physical SQLite transaction state, covering textual and direct-Connection writes without parsing SQL. PostgreSQL13+ uses the documented non-assigning pg_current_xact_id_if_assigned query; unsupported/unknown inspection refuses ownership. That PostgreSQL branch is not live-qualified. Evolution reuses this emitted-write check while preserving its separate pending-ORM policy.

The original SQL-caller negative is closed in a28-pass Python3.11 targeted run (22.23s), including ORM/text/direct-Connection variants and retained evolution controls. The corrected40-case public writer matrix plus six real transaction/savepoint/close/unknown-state controls pass46 tests Python3.11 (51.18s). Ownership/current-authority/evolution selection passes33 tests Python3.14 (43.75s). No original failure log was regenerated. A fresh full cross-version gate, source invalidation/resolve breadth, CI registration, actual ordinary consumer and final uncertainty/evidence review remain required before submission.

## Full authority checkpoint and retained confirmation-loss negative

At0564b474d, fresh full gates pass206 controls on each interpreter (276.76s Python3.11;285.65s Python3.14), all12 monitored sources unchanged. A separate nine-case public dependency/source-invalidation selection passes9 controls Python3.11 in40.59s, including synthetic native-chat JWT transport. No PostgreSQL concurrency or live identity/provider claim.

The next real public fault twin commits confirmation, loses commit acknowledgement, and optionally fails rollback cleanup too. Both return generic500 despite one durable confirmed candidate/event. That is not an honest typed uncertainty outcome. The original negative log is retained privately at /private/tmp/atom-learning-commit-negative311-20261130.log. Freeze this negative before repairing the shared commit path; preserve the original candidate/revision, safe unknown/do_not_repeat metadata, and all caller-owned state. Proposal and conditional invalidations must share the same uncertainty rules. Ordinary UI recovery and automatic mutation retry behavior remain to be qualified.

## Typed confirmation uncertainty checkpoint

Shared guarded mutations now freeze the original candidate/thread/source/revision identity before changing it. Once commit is attempted, failed acknowledgement returns LearningWriteUnknown rather than claiming rollback; secondary cleanup failure cannot replace it. Public writers map that safe result to503 with verification.effect=unknown and do_not_repeat. Public proposal creation shares that commit-path outcome. The targeted fault/authority/source-invalidation/ownership gate passes26 controls Python3.11 in17.84s, including both real committed-confirmation loss cases with no synthetic private detail in response/log capture.

This is not final acceptance. Direct trusted save_candidate calls still need the same caller-ownership protection (authority=None is an internal authorization convention, not permission to commit unrelated work). Proposal loss, replay/readback, mutation retry and ordinary UI recovery, broader privacy, fresh cross-version gates and source-bound evidence remain required. No whole-app state is changed.

## Direct-save negative

Atc0a33085a, direct trusted save_candidate commits unrelated caller work for all four tested styles: pending ORM, flushed ORM, Session.execute DML and direct-Connection SQL. Python3.11:4failed18.69s. Original log: /private/tmp/atom-learning-save-negative311-20261130.log. Trusted internal authorization must not imply transaction ownership; public and direct creation should share the existing caller guard and typed commit outcome.

## Direct-save repair and ordinary transport negative

Public and trusted direct saves now share the existing clean-caller guard and typed commit outcome; authority=None remains an internal authorization convention only. The direct-save/fault/current-authority/public-route selection passes41 controls Python3.11 in48.33s. Broader new-source qualification remains required.

The real response-retry interceptor, wired to all seven production learning POST helpers with a controlled transport, retries an unknown503 write:7 failed Node22/Jest in1.592s, each observing2 attempts instead of1. Original log: /private/tmp/atom-learning-no-retry-negative-real-attempt-20261130.log. The first test preparation had no valid path; the first collected fixture lost its interceptor due global mock clearing; a later apparent7pass run did not exercise retries because Jest reset the retry stub. None is accepted behavior evidence. The final fixture captures the actual interceptor at module initialization and restores the controlled retry implementation per test. Opt out through the existing per-request retry:false mechanism; preserve global read/retry behavior and source/revision request contracts.

## Mutation transport checkpoint

All seven mutation helpers now pass the existing retry:false request option. The evidence-collection POST is read-only and retains its previous transport behavior; no global interceptor or unrelated caller changed. The correction wire fixture now also asserts the third retry option while preserving its exact source/revision/status/reason body. The valid interceptor negative7 failures is closed: no-retry helpers, correction wire and retained global interceptor tests pass57 controls in3 suites (Node22/Jest1.937s). The first edit-preparation assertion correctly stopped when it counted the extra read-only POST; it made no source change. No browser or actual ordinary uncertainty-recovery claim from this unit/transport checkpoint.

## Ordinary review recovery negative

Atbc733d3cb, the mounted React panel has three retained failures: unknown confirmation exposes its technical code and leaves other decisions available, there is no read-only original-candidate recovery action, and two same-turn clicks dispatch twice. Node22/Jest:3failed2.829s using a consistent review-ready/resolved-reference fixture. Original log: /private/tmp/atom-learning-ui-negative-valid-review-20261130.log. The earlier prototype retained the same three observations but carried an unrelated ambiguous-reference fixture; the corrected fixture preserves the failure without that contradiction. Repair within the existing panel and exact-candidate read API: block blind/opposite writes, synchronously guard duplicates, scope late responses, and read durable state without resending the write. Reload must fetch current state rather than manufacture success. Unknown proposal creation with no returned identity cannot be certified by selecting an arbitrary row.

## Ordinary review recovery implementation checkpoint

The existing panel now has a synchronous mutation lock and scopes late replies to the active conversation/source/candidate/viewer. Context changes remount its local state; no business data or permission is persisted. Unknown outcomes retain only the original read locator and block another write. Check original change performs an authorized exact-candidate read, validates candidate/thread/source/revision, and displays current saved state without resending the POST or inventing confirmation. Failed/mismatched readback stays blocked. Local form validation before dispatch remains an ordinary refusal.

A response-less proposal with no returned candidate identity can refresh the conversation but cannot certify an arbitrary row; its block remains. This is an explicitly open proposal-identity recovery gap, not successful reconciliation. Full-page reload fetches durable current state and never auto-submits a mutation.

Expanded mounted UI, correction and real-interceptor selection passes88 controls in6suites (Node22/Jest3.647s); TypeScript --noEmit --incremental false completes successfully. The earlier85-pass run had one TypeScript annotation error for the null original candidate id; it was corrected without runtime change. Actual browser, UI source/authority edge breadth, final backend cross-version gates, additive CI registration and source-bound submission remain required. No broad privacy, live identity/model, PostgreSQL or whole-goal acceptance is inferred.

## Actual browser preparation

An explicit opt-in browser fixture serves the unchanged Learning page and real mounted learning routes against owned scratch SQL, with a synthetic session and request-scoped DB sessions. It prepares normal and lost-confirmation twins, exact-candidate GET recovery, reload of confirmed/promoted state, one standing lesson and a declared typed2×7.50=15USD method result. Backend external socket connections are denied and counted. This fixture is prepared, not yet executed or accepted; no browser result is claimed from compilation.

## Actual Learning-page consumer and CI admission

At54633c590, the opt-in actual Next Learning page and real public-route browser twins pass2 controls in35.08s. All7208 monitored files remain unchanged. Normal and lost-confirmation episodes retain the same candidate, one confirmation event, explicit promotion to one standing lesson, reload persistence, and declared typed2×7.50=15USD application. The successful screenshot was inspected. Auth/session and source material are synthetic; no model competence or live identity claim. External backend socket attempts remain zero.

New source controls are registered additively in backend-core-extra and the frontend job, preserving the existing commands and all four CI ledgers. A further public proposal commit-loss twin, including failed rollback cleanup, returns the exact durable candidate locator with safe503/effect unknown and one created event: confirmation plus proposal fault file4passed Python3.11 in4.67s. This does not close response-less proposal recovery when no locator reaches the browser. Final cross-version source-frozen gates and evidence publication remain required.

## Final local qualification

Source24af340e3 passes223 complete-file backend controls on each interpreter:334.34s Python3.11 and338.45s Python3.14. All15 monitored source files remain unchanged. Additive CI layout passes692 controls; frontend88 controls and TypeScript remain applicable because frontend bytes are unchanged. Actual browser2-case evidence remains applicable because only CI/test/documentation changed after54633c590. Bundle conversation_learning_authority_20261130 records28 exact Git source objects and five artifact hashes. Hosted checks and independent final review remain pending; proposal-without-locator successor and all broader goal boundaries remain open.

## Main integration after reviewed-apply delivery

Merged mainaad7499f0 normally. Only three additive CI JSON lists conflicted; their base prefixes and existing commands are preserved, with both accepted-main applicant and learning steps ordered as the auto-merged workflow. Registration67 controls pass22.06s (625 unchanged shell combinations retain their earlier full-run proof). All15 previously frozen learning sources are byte-identical, so the223-per-version/UI/browser results are retained at their recorded scope; no new browser or backend run is fabricated. Exact new-head hosted checks and final review remain pending.

## Consolidated PR1089 delivery

The fully qualified proposal/current-state successor is consolidated into PR1089 rather than opened as a second dependent PR. Normal parent-main integration preserves all18 final backend source files and the three Learning frontend runtime files exactly; all CI steps from both sides are retained with each side's order intact. Registration67 controls pass21.69s. Both source-bound evidence packets and original negatives remain retained. The239 full plus8 supplemental backend controls per interpreter and96 frontend controls remain at their recorded scopes. Original confirm/promote/method browser twins will be rechecked on the combined runtime; new exact-head hosted checks and final review remain pending. No separate parent merge or duplicate acceptance is claimed.

## Combined runtime review-browser result

At8b0d739be both original normal/lost-confirmation browser twins pass34.42s, all7217 monitored files unchanged. Exact readback, one confirmation event, explicit promotion, reload and declared15USD calculation remain intact. The successful final screenshot was inspected. This joins the prior exact-proposal creation/reload browser twins and239 full plus8 supplemental backend controls per interpreter; no whole-app or live model claim. Combined PR1089 exact-head hosted checks remain pending.
