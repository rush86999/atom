# Learning identity across supported web authentication

Source8e038836c. Middleware explicitly admits both the actual NextAuth session and legacy auth_token cookie. The new Learning page waits only for NextAuth.user.id, so a valid legacy backend identity cannot reach its review panel. The existing lib/user-role.ts current-user mechanism already supplies a fresh canonical user id for UI ownership; reuse it rather than introducing another session or permission store.

Required: preserve NextAuth behavior and support canonical backend bearer identity. Cookie-only protected-page identity must use the existing same-origin auth/me rewrite and credential inclusion, not invent a token or treat a cookie as permission. Keep ordinary existing hook callers/default no-token behavior unchanged; an explicit protected-page cookie-read option may be added to the general mechanism. Only a successful backend identity check yields an id. Role hierarchy and backend authority gates remain unchanged. Unknown identity gets a truthful actionable state.

Freeze page and helper negatives, then qualify ready/loading/unauthorized identities, current viewer binding, modern and legacy actual browser normal/lost-proposal reload, original review/promotion behavior and unchanged backend-source reuse. Every request remains authorized by the actual backend principal; client id is only an opaque-locator scope. No live account/credential/provider, new auth engine, table, migration, broad role grant or whole-goal claim. Published PR1089 stays8e until the coherent follow-up is qualified.

## Retained mounted negatives

At8e038836c the page/helper selection fails3 controls with7 prior controls passing (Node22/Jest3.937s). Valid canonical bearer identity without NextAuth cannot reach Learning; completed unverified identity remains labeled loading; the general current-user helper cannot explicitly validate cookie-only protected-page identity. Original log /private/tmp/atom-learning-authmode-negative-combined-20261130.log. This is mounted-page/helper evidence, not a live identity claim. An opt-in actual browser mode fixture is prepared with controlled current-user identity and required scratch Bearer transport, covering NextAuth, legacy bearer and same-origin cookie proxy; it is not yet executed.

## Actual supported-bearer browser negative

At52db886a0, one selected actual legacy-bearer browser case fails60.29s (five other auth/delivery cases deselected), all7218 monitored files unchanged. The actual Learning page remains at Loading your account while the valid controlled legacy transport is admitted and the employee selector never renders within45s. The failure screenshot/HTML/log are retained in learning-auth-browser-20261130/task-web-legacy-negative-8sjwipat; screenshot inspected before repair. No live identity or provider was used.

## Existing identity mechanism repair

fetchCurrentUser and useUserRole now accept an explicit protected-page cookie-read option, defaulting false. Existing no-token/default callers still make no API request. With the option and no bearer, the existing same-origin /api/auth/me rewrite validates included cookies; bearer callers retain their configured backend URL/header. No token is invented or parsed and no role hierarchy/cache authority is added. Learning opts in, prefers the fresh canonical backend id and retains the reauthorized NextAuth id while SDK token synchronization finishes. Completed unverified identity gets an actionable sign-in/reload state.

The actual legacy-browser negative is preserved. Mounted page/helper/recovery/transport selection passes107 tests in8 suites3.818s (initial repair105 in4.099s); TypeScript succeeds. Rejected-cookie and canonical-backend-priority twins are retained; defaults/no-token and role hierarchy controls pass unchanged. Actual all-mode browser qualification and final evidence remain pending; PR1089 is not updated to this source yet.

## All-mode first run and peer-fixture correction

At8a5d0e9a7, the six-case actual browser run completes3 normal cases passing and3 lost-response cases failing in78.49s, all7218 monitored sources unchanged. NextAuth, legacy bearer and same-origin cookie-only normal proposal/reload paths all pass. Each lost case stops at the fixture's intentional newer-peer POST: strict controlled_actor now requires a synthetic Bearer, but that TestClient helper omitted it and receives401. This is a fixture failure before the intended recovery assertion, not an accepted product negative or qualified lost-mode result. The helper now supplies the same authorized scratch header; the guard remains strict. Production frontend/backend bytes are unchanged; rerun only the three unfinished lost cases, retaining the three completed normal cases and original failed world.

## Lost-mode supplement and precise completion wait

At46d167ff9, the corrected peer-header rerun passes the NextAuth and legacy-bearer lost cases; the cookie lost case fails an immediate storage assertion (2passed/1failed/3deselected40.83s). Its generic first role=status selector returns before original GET completion. The retained failure HTML subsequently contains the successful Current candidate loaded notice, no unconfirmed warning and no unavailable error; screenshot inspected. This does not qualify the unfinished cookie assertion. Replace the generic selector with the actual successful recovery notice and a bounded cleared-locator wait, retaining the assertion and every original record. Production bytes are unchanged. Run only this unfinished cookie case plus the original review/promotion pair on current production source; do not repeat the five already qualified auth cases.

## Final supported-auth qualification

Atf9eed9c56 the remaining cookie lost-response case and both original review/promotion/method cases pass3 controls (five auth cases deselected)46.70s, all7218 monitored files unchanged. Final cookie and15USD screenshots were inspected. The six auth cases are qualified across three recorded executions:normal3 at8a5d0e9a7; lost NextAuth/bearer2 at46d167ff9; lost cookie1 atf9eed9c56. Production bytes are identical between them; no fictitious single6-pass run is claimed. Both earlier fixture failures and the actual legacy negative remain retained.

Final UI107 controls/8suites3.818s and TypeScript pass. Registration67 controls pass22.87s (625 unchanged shell combinations retain prior proof). All18 qualified backend sources are byte-identical, retaining239 full plus8 supplemental per interpreter at their recorded scopes. Evidence:conversation_learning_auth_identity_20261130,34 source-object records and7 artifact records. No new auth engine, role grant, cache authority, live identity/provider or whole-goal acceptance. The coherent replacement PR head still requires all17 fresh hosted checks and final review.

## Reviewed-skill main integration, November 30
PR1088 merged129a91fd9 after all17 checks. PR1089 priorf568 also completed all17 (CI46413401929, Docker46413401933), but the new base caused two additive CI-array conflicts. A normal main merge retains both orderings and every addition; all8 Learning-owned product files remain byte-identical. Registration67 passes/625deselected22.05s; aggregate/verifier byte identity supports reusing the prior625 shell proof only. No repeated browser/backend run is invented. The new exact integration head requires fresh hosted checks and final review before merge.
