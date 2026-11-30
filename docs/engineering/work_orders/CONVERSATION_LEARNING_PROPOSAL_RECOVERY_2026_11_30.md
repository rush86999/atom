# Conversation-learning proposal identity recovery

Implemented successor; local qualification complete, hosted and independent final review pending. Parent authority/caller/uncertainty checkpoint24af340e3 passed223 controls on each interpreter and is submitted as PR1089 atd19d6bdb6; hosted review remains pending.

## Observed gap

CandidateCreate exposes no request identifier; build_candidate assigns a random candidate id before save. If the response never arrives, the ordinary panel has no original locator. It lists saved candidates but correctly keeps writes blocked. Selecting rows[0] cannot establish which operation committed. This blocks reliable work across an interruption.

## Required result

Generate one opaque intent identifier before proposal dispatch and retain its exact authorized scope and frozen request material. Server-side first-writer binding must be atomic with the existing created event, current actor and employee claim. Same intent and same exact material must identify the original proposal without appending a second event; same intent with changed material must refuse. An existing/revised/rejected/promoted candidate must never be reset by proposal replay. Missing/changed authority, foreign caller/conversation/source and target drift must reveal no foreign candidate. No client-supplied identifier grants authority.

Provide a current-authority read-only original-intent lookup. After commit plus lost HTTP response, the ordinary UI must recover exactly that candidate without resending creation or choosing a neighboring row. A pending/nonexistent result is not proof of no effect; keep uncertainty honest. Reload must retain only the minimal scoped opaque locator needed for recovery and clear/fence it on account/context change. Store no business material or permission in browser persistence. No automatic write retry or fresh intent while the first remains uncertain.

Reuse ConversationEvent and the existing serialized guard, canonical payload/digest conventions and owner-scoped lookup mechanism after tracing their consumers. The optional build_candidate candidate_id alone is insufficient: it does not bind intent, material or uniqueness. Do not add a parallel learning/receipt engine, table or migration by assumption. If the existing storage cannot enforce atomic uniqueness, document the limit and qualify an appropriate existing mechanism before claiming at-most-once. Preserve legacy callers explicitly.

## Evidence to require

Retain a real lost-response negative. Add same-intent replay, changed body, changed actor/scope/source, concurrent serial peer winner, current candidate advanced, commit acknowledgement/cleanup failures, restart/reload, a newer unrelated candidate and read-only recovery twins. Actual browser: abort the committed creation response, reload, resolve original intent by GET, one created event, no second POST. Preserve parent tests and register complete additional files in CI. Controlled SQLite results do not qualify PostgreSQL or multiple workers.

## Established practice

AWS documents caller-provided request identity, atomic recording with effects and rejection when an identifier is reused for different parameters: [Making retries safe with idempotent APIs](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/). Atom will prefer explicit read-only recovery for an uncertain user write; the reference does not authorize automatic retries or waive current authority checks.

No provider/model, generated-code execution, live account/source, send/spend/deployment or whole-app completion claim.

## Retained proposal identity negative

At parentd19d6bdb6, the real public route ignores operation_id and creates a second durable candidate for both an identical proposal and changed material under the same identifier. Python3.11:2failed17.92s; original log retained at /private/tmp/atom-proposal-identity-negative-20261130b.log. This models an unavailable first response while retaining the actual first server commit, not an actual browser abort. The decisive ordinary browser lost-response twin remains required. The first preparation used an incorrect path and collected no tests; it is not a behavior negative.

ConversationEvent already has a primary-key uniqueness constraint. Investigate binding the proposal intent and exact frozen request material in its existing creation event inside the existing actor/agent write guard, with authorized lookup and advanced-state preservation. An optional candidate id alone is insufficient. No runtime change has been made at this checkpoint.

## Intent binding checkpoint and history negative

Existing creation events now carry an owner-scoped deterministic primary key plus exact frozen request digest. Current actor/employee claims precede replay; changed material refuses409, same material returns the current original candidate, and an authorized read-only intent endpoint avoids the newest-unrelated-row mistake. Legacy requests without an intent retain their existing behavior. Initial targeted15 controls pass13.77s; expanded lookup/context/rejected-state selection passes20 controls31.91s Python3.11. This is not final qualification.

The retained long-history probe then fails1 control (7 deselected) in16.78s: after500 intervening events and a durable rejection, the existing ascending/first500 loader returns the older proposed state. Original log: /private/tmp/atom-proposal-history-negative-20261130.log. Fix the shared current-state reader before claiming recovery across interruptions. No original negative is regenerated.

## Current-state and uncertainty qualification checkpoint

The shared load_candidate reader now streams newest-first in batches of100 and returns the first valid exact candidate/source/thread snapshot, rather than scanning only the oldest500 events. This changes every learning consumer deliberately: old terminal/revision decisions must never reappear as current after a long conversation. Proposal/history/public-route/commit-fault selection passes38 controls44.22s Python3.11, including the original history negative.

Seven additional proposal fault/authority controls pass21.17s: real committed creation plus lost acknowledgement and optional failed rollback cleanup recovers by original-intent GET with one created event; deactivation/demotion/workspace changes refuse reads and replay; a unique-key failure rolls back without SQL disclosure; missing current state yields safe original-candidate uncertainty without recreation. Original negatives remain retained. No PostgreSQL/multi-worker, frontend reload/ordinary browser or final cross-version acceptance yet.

## Ordinary proposal recovery negative

Atc2f59fd14 the mounted panel still dispatches creation without an operation_id and forgets an unknown proposal on unmount/remount. Node22/Jest:2failed/6passed3.431s; original log /private/tmp/atom-proposal-ui-negative-20261130.log. Existing six confirmation/reply-fence controls remain passing. Freeze these negatives before adding only a scoped opaque intent locator and explicit read-only original-intent recovery. Backend current-authority remains authoritative; browser state is never permission.

## Ordinary proposal recovery implementation checkpoint

The ordinary Learning page passes the authenticated NextAuth user id to the existing panel and withholds the panel until that identity is available. Creation generates one opaque operation_id before dispatch and stores only its scope/operation/employee locator in sessionStorage; no teaching body or permission is stored. Unknown responses keep writes blocked. Reload restores the locator and explicit Check original change calls the authorized intent GET, validates candidate/thread/source/employee/creator, and never repeats creation. Changed account/context discards the former locator; storage failure refuses before dispatch. Legacy embedded callers without viewer identity keep in-memory recovery only.

Expanded mounted UI/transport/page controls pass96 tests in7 suites3.912s; TypeScript succeeds after one annotation-only correction to the restored null candidate id. Original two UI negatives remain retained. Final backend cross-version gates, actual browser lost-creation/reload, additive CI registration and source-bound evidence remain required.

## Actual browser pass and neighboring list negative

At499d0678d, actual ordinary Learning-page normal/lost-creation browser twins pass2 controls54.54s; all7211 monitored files remain unchanged. Lost response is aborted after a real200 commit, then a newer unrelated proposal is created, the page reloads and explicit original-intent GET restores the exact original with one browser creation POST/one original created event. The three-key locator contains no teaching body and is cleared after verified read. The successful lost-case screenshot was inspected. Synthetic identity/source, no provider/model/generated-code/external connection.

A neighboring public-list negative now fails1 control22.57s: after500 events and a durable rejection, GET threads/{id}/candidates still projects the oldest window as current. Original log /private/tmp/atom-learning-list-negative-20261130.log. Exact-candidate recovery is not sufficient while an ordinary subsequent list reload can display superseded state. Preserve this negative before repairing the shared list projection. The running first full gates remain bound to the earlier reader implementation; do not alter their monitored sources before terminal.

## Public-list projection repair checkpoint

The ordinary list now preserves its existing ascending creation order while streaming all event batches of100 and retaining the latest valid candidate per identity. It validates the payload thread as well as source and compatibility scope. Removing the oldest500 cap closes the public list negative: list/proposal/fault/public-route selection passes42 controls54.17s Python3.11. Complete proposal intent/fault/list files are registered additively in CI; lane contract passes692 controls83.41s.

The previous full gates passed238 controls each (399.53s Python3.11;410.51s Python3.14) with all17 sources unchanged, before this list change. They are retained as historical evidence, not substituted for final qualification. Fresh cross-version gates and actual browser recheck are required on this source. No broader goal acceptance.

## Fresh-process and committed-peer supplements

Four durability controls pass on each interpreter:35.04s Python3.11 and38.86s Python3.14. Identical proposal replay preserves the full current revised/promoted candidate without a new event. A fresh OS Python process, fresh engine and real public intent GET reads the original proposal from the retained scratch SQLite file; after durable actor deactivation, the fresh process refuses403. Each retains one original creation event. Synthetic authenticated id only, no live identity/provider/model call.

Two committed-peer controls pass per interpreter (24.06s/25.39s): separate request Sessions let a peer commit the original intent before the outer guard resumes. Same material returns the exact peer winner; changed material refuses409; one creation event and peer bytes remain. This is a deliberately sequenced committed peer, not simultaneous multi-worker qualification. Both complete test files are added to the existing additive CI step.

The post-list browser recheck passes2 controls38.55s atb61d2c54f with7212 monitored sources unchanged. Final full post-list gates remain running.

## Final full gates and advisory adjudication

Post-list full gates pass239 complete-file controls each (422.43s Python3.11;430.32s Python3.14), all18 monitored sources unchanged. Separate durability4 and peer4 controls pass on each interpreter. The expanded peer file includes actual overlapping SQLite requests with independent Sessions and the real durable guard: identical material returns one original candidate; changed material yields one200/one409 with one event (20.25s/20.83s). This is single-process SQLite request concurrency, not PostgreSQL/multi-worker qualification.

A single tool-denied public-source-only GLM Flash advisory completed. Its duplicate-race claim was not reproduced by the actual guard twins; its ORM-expiration claim misidentifies the returned Pydantic snapshot. Proposed automatic POST retry/absence-as-no-effect conclusions are rejected. No advisory code was applied. The ordinary original-intent GET remains conservative when unverified. Source-bound final evidence and hosted review remain required.

## Consolidated PR1089 delivery

The fully qualified proposal/current-state successor is consolidated into PR1089 rather than opened as a second dependent PR. Normal parent-main integration preserves all18 final backend source files and the three Learning frontend runtime files exactly; all CI steps from both sides are retained with each side's order intact. Registration67 controls pass21.69s. Both source-bound evidence packets and original negatives remain retained. The239 full plus8 supplemental backend controls per interpreter and96 frontend controls remain at their recorded scopes. Original confirm/promote/method browser twins will be rechecked on the combined runtime; new exact-head hosted checks and final review remain pending. No separate parent merge or duplicate acceptance is claimed.

## Combined runtime review-browser result

At8b0d739be both original normal/lost-confirmation browser twins pass34.42s, all7217 monitored files unchanged. Exact readback, one confirmation event, explicit promotion, reload and declared15USD calculation remain intact. The successful final screenshot was inspected. This joins the prior exact-proposal creation/reload browser twins and239 full plus8 supplemental backend controls per interpreter; no whole-app or live model claim. Combined PR1089 exact-head hosted checks remain pending.
