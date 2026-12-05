# App completion handoff — December 3, 2026 (UTC)

Current continuation: [December 5 takeover handoff](ATOM_TAKEOVER_HANDOFF_2026_12_05.md).

## December 5 integration checkpoint at 10:30 UTC

Main is `c5c59390d`. The acceptance audit still tracks the original 143 claims
and 18 goals. The historical result remains 111/123 and `app_complete: false`.
The web app stays first in the delivery order.

- [#1205](https://github.com/rush86999/atom/pull/1205) and
  [#1209](https://github.com/rush86999/atom/pull/1209) have 16 successful
  checks each. The backend summary jobs are queued. The #1205 preview against
  this main passed 728 local tests. Keep #1209 until the marker behavior and
  controls have a merged successor. [Merge previews](../acceptance/evidence/pending_pr_merge_previews_c5c59390d/README.md).
- [#1212](https://github.com/rush86999/atom/pull/1212) and
  [#1219](https://github.com/rush86999/atom/pull/1219) combine cleanly at their
  current heads. The combined preview passed 14 download tests. The owner
  can obtain the saved draft subject and body without an outbound send.
  Hosted checks are pending. [Draft browser proof](../acceptance/evidence/assignment_draft_download_db86412f8/README.md).
- The main-based first-use sample passes through sign-in, onboarding and
  verified DOCX download with cached local embeddings. [#1214](https://github.com/rush86999/atom/pull/1214)
  discloses the one-time file fetch, and [#1218](https://github.com/rush86999/atom/pull/1218)
  keeps a failed upload from creating or teaching a sample agent.
  [First-use evidence](https://github.com/rush86999/atom/commit/be1fab38e).
- The combined procurement branch passed [77 regression controls](https://github.com/rush86999/atom/commit/44ba36215).
  Separate served-browser proofs cover [freight](../acceptance/evidence/freight_reply_browser_d2f7d2d5d/README.md),
  [purchase-order receiving](../acceptance/evidence/receiving_reply_browser_7445f31ec/README.md),
  [named question recipients](../acceptance/evidence/named_recipient_current_main_c5c59390d/README.md)
  and [presentation delivery](../acceptance/evidence/assignment_presentation_browser_c5c59390d/README.md).
  Live delivery and held-out work remain open.
- [Docker forwarding](../acceptance/evidence/docker_dual_origin_http_5fbfca0c2/README.md)
  passes on loopback. [#1217](https://github.com/rush86999/atom/pull/1217) still
  needs the hosted container smoke. Docker Desktop currently reports that it
  cannot start.
- The first eligible reply on the preserved repeat-wait world is December 5
  at **19:07:13 UTC**. The training coordination world's first eligible reply
  is December 6 at **05:31:22 UTC**. Use the retained identities and original
  clocks. The original held-out price-book bytes are still missing.
- OpenCode Go DeepSeek Flash returned the bounded design review. The latest
  isolated ZCode GLM Flash check failed project-token authentication before
  producing a response. It did not hit a quota limit. No paid fallback was used.

## December 5 PostgreSQL assignment episode verification

The [source-pinned probe](https://github.com/rush86999/atom/commit/74f4b97ad) ran locally on PostgreSQL 16.16 with pgvector in an isolated Colima container. Sequential public assignment launch and replay yielded the same run and one successful, correctly scoped episode. A second fresh database used four simultaneous HTTP launch requests with the same original identity, followed by replay. All four returned 200, every response named the same run, and SQL readback showed one run and one episode. The application runtime matches [PR #1210](https://github.com/rush86999/atom/pull/1210). The identity dependency supplied a synthetic user, and no external model or action participated. This covers concurrent requests inside one application process and leaves independent-process recovery, soak and production operation open.

The macOS-native shared-memory bootstrap refusal and Docker Desktop startup failure were retained. Colima used the existing VM profile without changing the active Docker context. Both isolated database containers stopped after verification. The hosted probe remains independently tracked.

A third fresh PostgreSQL 16.16 database verified separate application processes. Two worker processes passed a barrier and called the same public launch route with the same identity. Both returned 200 for the same run and exited. A third process read the completed assignment and replayed the launch. SQL readback found one run and one correctly scoped completion episode. The exact [executed harness](https://github.com/rush86999/atom/commit/44dcffb7c) is retained on the diagnostic branch. The first harness attempt failed before either launch because the test dependency was missing. The successful attempt recorded a separate notification-service warning for an uninitialized SQLite table. The proof covers PostgreSQL assignment and episode recovery with a synthetic user. Notification delivery and sustained multi-worker operation remain open.

A separate fault-injection trial on PostgreSQL 16.16 verified the pre-commit boundary. The synthetic worker exited with code 79 after flushing the completion episode but before the transaction committed. A fresh process found the original run still nonterminal and zero committed episodes. Public advance completed that run, a subsequent GET returned the completed assignment, and SQL readback found one correctly scoped episode with both original operation IDs unchanged. The [exact fault harness](https://github.com/rush86999/atom/commit/910e99eec) uses the same pinned product source. This covers loss before this transaction commits and controlled recovery with a synthetic user. Arbitrary worker failures, notification delivery and production soak remain open.


## December 4 merge and browser checkpoint

[#1174](https://github.com/rush86999/atom/pull/1174) merged as `92864a681` after 17 trusted required checks passed on `d0d184154`. Its tree `92585993a503d8e02d1deed636b260d784675179` matches the reviewed integration preview. [Main CI](https://github.com/rush86999/atom/actions/runs/47372900147) is running, and [Docker Build](https://github.com/rush86999/atom/actions/runs/47372900168) passed. [#1175](https://github.com/rush86999/atom/pull/1175) is retargeted to main and ready for review at `d23816f97`. The no-force integration tree is `d0e2b03304b7fb0c0e32868878f65d303c3cea89` and its binary patch against new main equals the original successor layer. Eleven focused tests on the retargeted commit passed on both Python 3.11 and Python 3.14, covering duplicate admission, transport loss and recovery from a process exit. The exact-head merge guard pins the target commit, current main and preview tree, then requires all 17 trusted checks and verifies the merged tree. Its [CI](https://github.com/rush86999/atom/actions/runs/47373067106) and [Docker Build](https://github.com/rush86999/atom/actions/runs/47373067139) are pending. Successors #1176–#1178 remain stacked. The historical sections below retain the original evidence identities.

[#1175](https://github.com/rush86999/atom/pull/1175) merged as `da0b301cf` after 17 trusted required checks passed on exact head `d23816f97`. Its tree equals the reviewed preview, with parent `92864a681`. [Post-merge CI](https://github.com/rush86999/atom/actions/runs/47387616535) and [Docker Build](https://github.com/rush86999/atom/actions/runs/47387616678) started. [#1176](https://github.com/rush86999/atom/pull/1176) now targets main and is ready for review at `b6212391c`. Its patch is byte-identical to the original successor layer, and its tree equals the five-test local preview `ef7597ced`. It requires fresh exact-head hosted checks. The architecture #1180 preview on this main is `4a02da6b5089541729533158a2df5677d0c31fb2`, with the same docs-only patch.

[#1176](https://github.com/rush86999/atom/pull/1176) hit a FastAPI/OpenTelemetry compatibility failure in [backend-core-isolated](https://github.com/rush86999/atom/actions/runs/47387669452/job/145232279829). FastAPI 0.163.2 passed in the preceding green run with OpenTelemetry API 1.45.3. The failing run resolved 1.46.0 and reported six HTTP failures before handler execution. A local isolated comparison matched all six failures and passed all six with 1.45.3. [#1181](https://github.com/rush86999/atom/pull/1181) at `74532be8c` adds the upper bound to the main requirements. The same exception also appeared in app boot, browser startup and Python 3.13 quickstart on #1176. The ready #1176 branch now carries both verified layers at `a01899c53`, with combined preview `19925d1508bdaefd633dfab2e592d592a161ca37`. [Fresh CI](https://github.com/rush86999/atom/actions/runs/47389758103) and [Docker Build](https://github.com/rush86999/atom/actions/runs/47389757961) were pending at readback. #1181 can qualify the dependency change independently. If it lands first, re-pin #1176 to the actual main and confirm its remaining diff is the asset-publication patch.

The [post-merge main run for #1175](https://github.com/rush86999/atom/actions/runs/47387616535) independently reproduced the same FastAPI/OpenTelemetry logger signature failure across ten jobs, including all three quickstart interpreters, full app boot, browser startup and the backend cohorts. The eleventh failure was the quickstart aggregate, which depends on those interpreter installs. Treat the compatibility PR as a main repair. The [#1181 run](https://github.com/rush86999/atom/actions/runs/47389301856) has passed the previously failing typed LLM consumer step and full-app boot with FastAPI 0.163.2 and OpenTelemetry API 1.45.3. Remaining required jobs are still running.

[#1182](https://github.com/rush86999/atom/pull/1182) at `6eb41beef` carries the same bound in the Personal Edition requirements and both package metadata declarations. A network-disabled Python 3.11 wheel build from the exact packaging metadata, README and CLI package completed. Its emitted `Requires-Dist` accepts 1.45.3 and excludes 1.46.0. This build verifies distribution metadata from a partial source export. The full Personal Edition runtime install remains unqualified. The initial #1182 hosted full-app boot encountered the same telemetry error as main. Ready head `19dee46be` now includes the independent #1181 dependency layer, with unchanged Personal Edition metadata from `6eb41beef`. Fresh [CI](https://github.com/rush86999/atom/actions/runs/47392664249) and [Docker Build](https://github.com/rush86999/atom/actions/runs/47392664229) were pending at readback.

The completed browser jobs on [#1181](https://github.com/rush86999/atom/actions/runs/47389301856), [#1176](https://github.com/rush86999/atom/actions/runs/47389758103) and [#1182](https://github.com/rush86999/atom/actions/runs/47392664249) each report 211 API tests passed with one skip and one expected failure, 29 UI tests passed, and 40 role-UI tests passed. Full-app boot also passed on the repaired Personal Edition PR. The browser evidence verifies these exact hosted heads. All three PRs still require completion of their remaining required backend checks.

A local squash simulation on main `998b3b3e1` reached the same final tree `8ccd87e4156720788f790e15338dd1719a0899de` with #1181, #1176 or #1182 first. If #1181 lands first, #1176 retains only asset publication and #1182 retains only the Personal Edition dependency declarations. If either combined PR lands first, it already carries the exact #1181 dependency patch. Recheck the actual main and exact required checks before each remaining merge.







[Draft #1179](https://github.com/rush86999/atom/pull/1179) at `9edf0b829` rebalances existing backend runners with the same commands, environments, required check names and aggregate. All 692 local CI contract tests passed. The [candidate run](https://github.com/rush86999/atom/actions/runs/47375372553) and [same-product base run](https://github.com/rush86999/atom/actions/runs/47372900147) at `92864a681` both finished successfully. All six backend lanes finished successfully on both pinned runs. The longest runner duration increased from 4,149 seconds on the baseline to 4,847 seconds on the candidate, a measured increase of 698 seconds. Time from workflow creation to completion of the aggregate increased from 4,158 to 5,320 seconds, a measured increase of 1,162 seconds including queue time. Keep #1179 in draft because it missed both timing targets. The comparison is one run per configuration, and background runner variance remains possible.

[Architecture diagrams #1180](https://github.com/rush86999/atom/pull/1180) merged as `998b3b3e1` after all 17 required checks passed at `89b68d20c`. The docs-only change maps the single-tenant personal Compose services and storage, distinguishes the standard Compose services, and links the controlled PostgreSQL logical and named-point restore evidence. All relative links resolved and all four diagrams rendered in offline Chrome after restricted startup failed. The SVGs are local verification artifacts. The merged tree `4a02da6b5089541729533158a2df5677d0c31fb2` matches the reviewed preview. [Main CI](https://github.com/rush86999/atom/actions/runs/47393734064) and [Docker Build](https://github.com/rush86999/atom/actions/runs/47393734203) queued. The #1176, #1181 and #1182 patches remain byte-identical on the new main, with fresh preview trees pinned locally. Production persistent-volume restart, multi-worker failover and soak remain open.

The open-draft comparison against main `92864a681` confirms that all 11 changed paths in [#1104](https://github.com/rush86999/atom/pull/1104) match main exactly. No port is needed. [#1116](https://github.com/rush86999/atom/pull/1116) has 68 of 76 exact matches after later changes. Retain the accepted #1122 integration and inspect later edits in context. [#1105](https://github.com/rush86999/atom/pull/1105) has eight absent paths, including its separately named process harness, and one changed path. [#1035](https://github.com/rush86999/atom/pull/1035) has five exact matches, 24 changed paths and 11 absent paths. The [merged #1163 result](../acceptance/evidence/task_wait_real_48hour_original_d6d9b82a8/CONTROLLED_RESULT.json) identifies the exact #1105 supervisor head `ee28a89af` and the same start time. It records the final result at 172,866.57 seconds, one original job and execution, one durable task, inert identical replay, and HTTP 409 for a changed answer. #1105 is provenance for that completed controlled trial. Merged #1164 separately covers independent work while the original job waits across restart. Live provider delivery and concurrent active workers remain open. The stock invoice draft #1035 is superseded for its scoped foundation by [#1159](https://github.com/rush86999/atom/pull/1159) and [#1160](https://github.com/rush86999/atom/pull/1160), both ancestors of current main. Main CI runs the durable launch store, attachment and process-recovery suites, plus the exact-draft downstream and staged-dispatch tests. The merged deliveries cover the original request, source and review binding, one attachment, controlled dispatch and reply, distinct commitment review, owner escalation and exact-row settlement. Preserve the older replay and reviewer-correction evidence as provenance. Genuine live delivery, independent provider observation and elapsed-day invoice qualification remain open.


The full completion inventory remains open at 143 claims and 18 goals. The historical 111/123 audit is retained and app completion is false.

| Delivery | Latest verified state |
| --- | --- |
| #1168 / #1169 | Merged as `4f11b5eb6` / `860c7ea55`. |
| #1165 / #1171 | Merged as `529b5a953` / `b3e1f25d0`. |
| #1172 / #1161 | Merged as `dd6c039e8` / `252a8b68f`. Mini-app PostgreSQL evidence covers the tested predicate. The connected reply browser used a simulated mailbox. |
| #1159 | Head `efd64e1d2` has 17 trusted required successes and a clean reviewed merge preview. [Invoice replay 47322199503](https://github.com/rush86999/atom/actions/runs/47322199503) passed the lost-response case. Current main changed assignment execution code, so [run 47323365291](https://github.com/rush86999/atom/actions/runs/47323365291) must qualify preview source `3a3a770f9`, tree `c1cae21e93`. That run failed with a browser exit and no failure artifact. [Diagnostic replay 47324863763](https://github.com/rush86999/atom/actions/runs/47324863763) retains the same product tree. Recheck main and the exact head before merging. |
| #1160 | Head `b4dd9477b` applies with an identical patch over the reviewed #1159 preview. Retarget after the parent merges, verify the downstream diff and run all main-target checks. |
| #1170 | Head `5180fe94f` supplies the missing session fixture for the information-job frontend tests. Both affected suites passed locally, 48 tests total. Follow-up `cda84399c` passed all 52 local Agents page tests and is awaiting fresh hosted checks. [Graduation replay 47322354144](https://github.com/rush86999/atom/actions/runs/47322354144) reached a valid receipt, then timed out locating promotion. The fixture seeded successful episodes directly and left agent confidence at 0.35, below the 0.5 card threshold. [Replay 47325405968](https://github.com/rush86999/atom/actions/runs/47325405968) seeds the corresponding controlled confidence and verifies the experience floor before exercising promotion. Reconcile its served source with the actual merge tree before acceptance. |

Canonical backend collection completed at source `52ca00e151db`: 106,627 items, 97,977 distinct function identities, zero collection errors, and zero test bodies executed. This supersedes the earlier cancelled collection entry for the measured source. [Hosted report](https://github.com/rush86999/atom/actions/runs/47147497539).

### Invoice admission merged

[PR #1159](https://github.com/rush86999/atom/pull/1159) merged as `16259c88e` after all 17 trusted checks passed on `efd64e1d2`. The merged tree `c1cae21e93` exactly matches the [passing preview run](https://github.com/rush86999/atom/actions/runs/47330948232). A dropped first response and same-key retry returned the original execution and assignment over two requests, with the durable original launch independently read back. Post-merge CI run `47332895250` and Docker run `47332895249` were queued.

[PR #1160](https://github.com/rush86999/atom/pull/1160) merged as `92fb5ddda` after all 17 trusted required checks passed on `39a28767e`. The squash tree `2f86eaad6` matched the reviewed integration preview on `219f06216`. The controlled scope includes invoice draft, exact approval, verified reply and commitment, and owner escalation. Live delivery, payment, and elapsed-time qualification remain open. [Post-merge CI](https://github.com/rush86999/atom/actions/runs/47348236582) and [Docker Build](https://github.com/rush86999/atom/actions/runs/47348236836) both completed successfully on the exact merged head `92fb5ddda`. The #1174 patch applies unchanged to this main, with preview tree `92585993a`.

### Browser and CI follow-through

- Invoice admission: [run 47324863763](https://github.com/rush86999/atom/actions/runs/47324863763) failed before the workflow editor. The follow-up observed a backend login HTTP 200 without observing the web-session callback. [Run 47328813882](https://github.com/rush86999/atom/actions/runs/47328813882) uses ordinary sign-in, checks a real web session and then opens the editor on the same exact invoice merge preview. Deep-link sign-in is outside this replay.
- Graduation: [hosted browser run 47336875914](https://github.com/rush86999/atom/actions/runs/47336875914) reported PASS at `reload_promoted_training` on served source `a8428c31f6a8c6a49fe43b647ececa386bc7ecbc`. It exercised ordinary login, Teach to Canvas, pending and valid training states, review, durable promotion, and reload. The #1170 merge preview has identical Agents, Canvas and Approvals pages, agent components, agent routes and graduation service at the compared paths. The replay used controlled training material. Held-out live-model competence and the full app remain unqualified. [#1170](https://github.com/rush86999/atom/pull/1170) merged as `219f06216` after 17 trusted required checks passed on `cda84399c`. The verified squash tree was `7802b2f67`. [Post-merge CI](https://github.com/rush86999/atom/actions/runs/47343439928) and [Docker Build](https://github.com/rush86999/atom/actions/runs/47343439960) were queued. The reviewed invoice patch still applies unchanged to this main, with preview tree `2f86eaad6`.
- Main Docker passed. Main e2e run `47321885015` failed at the frontend install with HTTP 503 downloading ChromeDriver, before tests. [PR #1173](https://github.com/rush86999/atom/pull/1173) skips that download only in the Playwright job, which installs and launches its own Chromium. Merged as `a3b264966` after all 17 required checks passed on `a68cd2282`. The squash tree exactly matched preview `8b564f72d`. [Post-merge CI](https://github.com/rush86999/atom/actions/runs/47342514101) and [Docker Build](https://github.com/rush86999/atom/actions/runs/47342514211) were queued. Reviewed patches for #1170 and #1160 apply unchanged to this main, with preview trees `7802b2f67` and `c6ca2e182` respectively.

The static route scan at main `252a8b68f` found 866 mutation declarations, 383 matching the scanner's high-risk rule, and 313 provider write-like methods. The only route addition since `7e6bbc5a9` is `POST /{run_id}/questions/{question_id}/reply-source` in `backend/api/assignment_routes.py`. This was an AST scan of committed route sources. Its counts don't certify runtime postconditions. The next compound mini-app recovery slice starts from the state compare-and-set already merged in [#1172](https://github.com/rush86999/atom/pull/1172). At main `219f06216` it claims the original Canvas state and reclaims it after preceding effects may have committed. The registered `mini_app_run` still has no compound postcondition verifier, and its tool does not hand the dispatch operation ID to `run_stateful`. Storage bytes, asset rows, records, Canvas state and callbacks have different commit boundaries. A later stale-state or authority refusal can follow an earlier committed effect. Use the exact-record verifier and Canvas receipts as precedents. Qualify successful readback after response loss, bytes written before a metadata commit failure, and a later refusal after an earlier committed effect. Preserve unknown effects across a retry without running the guest again.

[PR #1174](https://github.com/rush86999/atom/pull/1174) at `a763958d8` fixes a specific partial-commit failure. Main `219f06216` returned success when storage bytes were written and asset metadata commit threw. The candidate returns `MINI_APP_STORAGE_EFFECT_UNKNOWN` and stops later writes and broadcasts. Controlled guest tests verified both sides of the SQLite metadata commit, with actual local asset bytes. The candidate passed 39 focused authority tests. Two wider grading-fixture failures reproduced on the original main at the same assertions. Successor `d0d184154` also distinguishes an unconfirmed cloud delete from a missing local file. It preserves the metadata, returns HTTP 503 on direct deletion, and stops later guest-controller writes. The two cloud cases used a doubled adapter. All 58 focused authority and instance-privacy cases passed on the successor, and GitGuardian passed. [Hosted CI on this head](https://github.com/rush86999/atom/actions/runs/47346937688) is pending. The record-commit successor `3703f51f0` is pushed on `codex/mini-app-record-effect-20261204`, based on #1174. It preserves the earlier asset, reports an unknown record outcome on exceptions before or after commit, and stops subsequent state writes and broadcasts. The two new record cases and the 60-case authority and privacy selection passed. Successor head `2fb5ab493` adds the final Canvas state commit cases and passed 62 authority and privacy tests. It retains earlier observed results and skips broadcasts when the state commit is unconfirmed. The executor classifies the returned mutation error as uncertain. A durable admission claim has to run before integration prefetch, which can already dispatch an external callback. Bind the operation to authorized actor and instance scope, the request and saved controller revision. Preserve the claim for recovery even if the target later disappears. Keep #1174 at its existing head while hosted checks run. The broader receipt, recovery, and replay contract remains open. Include a twin where a peer writes identical bytes and the original operation cannot prove ownership of that object generation.

[Draft #1175](https://github.com/rush86999/atom/pull/1175) is stacked on #1174 at `6eeb208df`. For the reviewed main base `92fb5ddda`, a simulated #1174 squash followed by a normal merge of #1175 conflicts in the service and authority tests. Using #1174’s exact head `d0d184154` as the explicit merge base yields preview tree `d0e2b03304b7fb0c0e32868878f65d303c3cea89`, with a binary patch identical to the original #1175 layer. After #1174 lands, verify the actual main tree and replay only the #1175 layer onto it. Verify the resulting patch and hosted checks before merging. The operation claim is durable before prefetch, survives transport loss and workspace moves, and prevents repeated guest execution. For bounded local record and Canvas state writes, the receipt commits with the rows. The independent verifier joins operation, actor, workspace, request and saved controller to current state and record material. All 75 focused authority and privacy tests passed. A real process exited immediately after its SQLite commit, and a second process recovered the result without entering the controlled guest. A pre-commit failure left the target and records unchanged. Identical asset bytes and a controlled callback with no durable effect receipt both require reconciliation. The [first PostgreSQL 16 diagnostic](https://github.com/rush86999/atom/actions/runs/47353799349) failed before the recovery test because the fixture inserted a Canvas and its MiniApp with cyclic foreign keys in the same flush. Harness commit `c796f52d3` seeds the rows in dependency order with identical product source. Its SQLite control passed and the [hosted retry](https://github.com/rush86999/atom/actions/runs/47355504745) passed one PostgreSQL recovery case with zero failures, errors or skips. The laptop's disposable PostgreSQL setup stopped at a shared-memory allocation error before server startup. Production storage generations and external callbacks remain unqualified. [Draft #1176](https://github.com/rush86999/atom/pull/1176) at `5e71540b0` requires published asset metadata in the Canvas tenant before downloads and returns a structured unknown outcome for unconfirmed uploads. Four focused failure and publication controls plus 13 existing asset route regressions passed. A failed first publication leaves bytes unserved by the download route, and a committed upload remains readable after a lost response. Draft #1177 supplies generation binding for overwrites. The #1176 layer also applies byte for byte to #1175 retargeted head `d23816f97`. Local preview `ef7597ced`, tree `05c540b9afc0b0929807a300ad0e916583f4c1f6`, passed five focused upload/download publication tests. The preview was not pushed or used as hosted evidence.

[Draft #1177](https://github.com/rush86999/atom/pull/1177) is stacked on #1176. It publishes private generation pointers, preserves downloads of the prior committed generation when overwrite fails, and verifies exact pointer and byte hash when recovering a bounded local run. Equal-byte peer uploads have a different generation and cannot certify the original operation. [Hosted PostgreSQL 16 recovery](https://github.com/rush86999/atom/actions/runs/47358490437) passed one local asset recovery case with zero failures, errors or skips. The downloaded source marker matches diagnostic head `fe4f39471`, which exercises product checkpoint `6e2bbbd73`. Successor `dca1cb4d6` adds exclusive local writes and file and directory synchronization before metadata publication. Five focused local controls passed on that successor. Cloud successor `3d1d93a07` uses a conditional S3/R2 object creation and requires HTTP 200 before metadata publication. Six offline storage tests passed at runtime commit `61a6f9565`. A separate offline Botocore Stubber check on Boto3 1.42.50 verified the exact scoped request parameters, the success response, and propagation of a 412 collision. The declared Boto3 1.35.5 floor pulls in a Botocore model that defines the required header. All seven storage tests passed at draft head `fc854a71d` with both packages pinned to 1.35.5 in an isolated temporary directory. The hosted workflow uses the same package versions in a step-local directory. Hosted verification remains pending. The same head passed the complete 90-case authority, privacy and storage selection on Python 3.11 with the local pytest-randomly plugin disabled. The initial run returned 82 passes and 15 setup/teardown errors from seed handling. Python 3.14 passed all ten selected storage and process-recovery controls. Its simulated stack integration tree is `473fd7c13822306f70633d9bfe4c2427054bea39` on main `92fb5ddda`. Normalized patch comparison changed only the CI file blob IDs and hunk positions. [Hosted PostgreSQL 16 diagnostic](https://github.com/rush86999/atom/actions/runs/47363309533) at `b5f9d346f` verified idempotent upgrade, legacy row preservation, downgrade refusal with a published generation, permitted downgrade without one, and one process-exit recovery test with no failures or skips. The downloaded source marker and test records were checked. Product and migration source match draft checkpoint `85b8c1f36`; later checkpoint `3a03ee507` adds guest asset publication checks with two local passes. At draft head `0fd7d3be7`, invalid stored pointers fail closed instead of falling back to legacy bytes. All 91 authority, privacy and storage cases passed on both Python 3.11 and Python 3.14 with the local randomizer and retry plugins disabled. The normalized integration patch matches preview tree `788ee892e62c6e9b70444bba511bfa2f72f30abb` after simulated parent squashes on main `92fb5ddda`. The [storage guide](https://github.com/rush86999/atom/blob/0fd7d3be7/docs/engineering/MINI_APP_ASSET_STORAGE.md) records rollout and rollback behavior. Live cloud qualification, safe orphan retirement, external callback receipts, and PostgreSQL soak remain open.

[Draft #1178](https://github.com/rush86999/atom/pull/1178) at `7ec95f644` is stacked on the asset-generation branch. Guest callbacks use the same backend and MCP server that cleared the scope gate, and dispatch the exact advertised tool name chosen by the resolver. The focused selection passed 28 cases on Python 3.11 and Python 3.14 with controlled adapters, including a catalogue that advertises only the dotted alias. Simulated parent squashes on main `92fb5ddda` preserve the callback patch byte for byte in preview tree `fb2d38f9d8a3b3819e54304cfbca3a3aafb3218e`. No live provider or remote effect was exercised. The durable parent run still needs provider-backed reconciliation of external effects.

The CI registration checkpoints are #1177 `47f893158` and #1178 `0e27dd476`. The former registers the minimum-SDK step in all required CI ledgers. The latter adds the dispatcher tests to the existing mini-app authority step and updates its ledger. The full backend CI contract passed 692 cases on #1178. On main `92fb5ddda`, simulated parent squashes preserve normalized patch content in trees `e0736ec01dbdf3c94ed337a4aa0c33fcb86bf328` and `98ba8c698dafa6dc52c5a28078b5f7cb87603fac`, respectively. Hosted runs for these stacked drafts remain pending. The later #1178 head `e9ced1a9f` passes effective scopes into the production prefetch call, binds the scoped route to dispatch, and rechecks actor and Canvas authority after resolution. Its 26 focused prefetch and callback tests pass on Python 3.11 and 3.14. The sole production caller passes scopes explicitly. Direct helper tests still use the optional legacy argument path. No live integration was exercised. #1178 checkpoint `0079a881a` also rechecks guest callback authority after route resolution. It passed 27 focused tests on both Python versions, including a revocation during resolution that prevents dispatch. The current simulated integration tree is `ab3c3aa004766a9673660724613bd8a5f509d06f`, with matching normalized patch content.

[#1178](https://github.com/rush86999/atom/pull/1178) checkpoint `876389aca` preserves explicit native connector failure instead of treating a normal return as success. The guest receives the dispatcher's stable error code. The repaired socket tests exercise the host listener and both enabled and disabled callbacks, and the existing required backend step runs them. The final dispatch and callback suites passed 26 tests on Python 3.11 and 3.14. The CI registration passed 692 contract tests at `50d00154a`; the later change leaves the workflow identical. The local stack preview `dab3c6b822ce31e4fcf0a9df09a72e3b6ba553ba` preserves the successor patch after normalizing workflow line offsets and blob headers. No live connector or external effect verification was performed.

[#1178](https://github.com/rush86999/atom/pull/1178) checkpoint `ae3797bcc` adds a separate worker that attempts the same operation while the original worker is in the controlled guest. It must be refused before guest entry. After the original worker commits and exits without replying, a third process recovers the committed result. The two SQLite cases, with and without an asset, passed on Python 3.11 and 3.14. At the preceding product checkpoint `876389aca`, the complete four-file CI selection passed 111 tests. The [PostgreSQL 16 diagnostic](https://github.com/rush86999/atom/actions/runs/47383131723) at `e7ad3b5c4` adapted only the test fixture and workflow to the isolated database. The asset case passed with no failures, errors or skips. The downloaded JUnit report and executed-source marker verified that exact case and commit. This covers the tested overlapping request and process-loss sequence on PostgreSQL 16. Production soak and live external effects remain open.

[#1178](https://github.com/rush86999/atom/pull/1178) checkpoint `ac09c313d` returns reconciliation required on the first tracked response when no durable receipt was committed. Fifteen focused Python 3.11 controls passed. The full four-file authority, privacy, dispatch and callback selection passed 111 tests on Python 3.14 at this head. It preserves receipt-backed replay and controlled callback uncertainty. The PostgreSQL result above belongs to the preceding product checkpoint.

[#1178](https://github.com/rush86999/atom/pull/1178) checkpoint `45f60d080` also requires published asset metadata for both HTTP and guest deletion. It preserves unpublished bytes and unpublishes a committed generation without destroying it. Seven focused tests passed on each of Python 3.11 and 3.14. After the architecture merge and interim telemetry dependency repair, the local squash previews are `be401b2208d6623f84961aeefe1dd522c6e51599` for #1176, `68cc59525a0652a1062cddf677fb8930219fb92d` for #1177, and `b2bec5792bef1fc13d68f12fdd988bb1bb233478` for #1178. The generation and callback layers preserve identical patch content after normalizing Git blob headers and hunk offsets. These previews are local. Automatic orphan retirement remains open.

At `45f60d080`, the complete four-file mini-app selection passed 115 tests on Python 3.11. Latest #1178 head `f31640839` also preserves the MCP protocol's explicit tool-error verdict in mini-app dispatch. A valid successful text result may still begin with `Error:`. Thirty dispatcher and MCP-client tests passed on each of Python 3.11 and 3.14. The new patch applies byte-for-byte to local stack tree `9cb0d9f2c194aa9a9330798d4f2b82fe6d8d4cf5`. The Activepieces bridge already raises on explicit unsuccessful execution. All these connector checks are controlled.






The passing invoice run used Playwright-managed Chromium. Its original summary used a static Chrome label, which the new harness corrects. The replay proves recovery of the original execution and linked assignment after a lost response. Live sending, settlement and an elapsed-day invoice follow-up require separate evidence.

## Latest verified checkpoint — December 3, 19:58 UTC

The goal inventory retains all 143 claims, 18 goals, the historical 111/123 result, and `app_complete: false`. Main web remains the priority. This checkpoint supersedes earlier delivery states in this handoff.

| Delivery | Verified state | Next gate |
| --- | --- | --- |
| [#1145](https://github.com/rush86999/atom/pull/1145) In-app task question recipient | Merged at `e78bc374bf71` after 17 required exact-head checks and exact integration-tree review. | Post-merge CI run `47188008247` and Docker run `47188008031` were queued at readback. |
| [#1156](https://github.com/rush86999/atom/pull/1156) Incomplete external replies | `61d3b43aa1ab` reconciles the merged recipient change with the exact wait-revision fence. Ten focused integration tests passed on the combined source. | Fresh hosted checks. Durable provider event intake remains a separate qualification. |
| [#1159](https://github.com/rush86999/atom/pull/1159) Stock invoice admission | `a27899833dd3` includes eight controlled backend checks, 20 editor checks and served Chrome proof at runtime `c5df40ec84249`. Reloading after a lost commit response returned the original execution and assignment. The separate-process tests cover exits after reservation and after approval. | Required hosted checks and final review. Browser proof covers admission through verified attachment. |
| [#1160](https://github.com/rush86999/atom/pull/1160) Stock invoice follow-up | `887e59111` passed the exact 21-case backend CI command in a controlled environment. It binds send review to the exact draft, advances after a verified reply and commitment review, escalates once in app, and reads recorded payment for the original ledger row. | Stacked behind #1159. After its parent merges, inspect the actual main tree, retarget the reviewed downstream delta and obtain fresh required checks. Live delivery, processor settlement and elapsed-day timing for this invoice flow remain unverified. |
| [#1147](https://github.com/rush86999/atom/pull/1147), [#1148](https://github.com/rush86999/atom/pull/1148), [#1149](https://github.com/rush86999/atom/pull/1149) | Split evidence preserves the original #1133 artifacts for independent scanning. | Verify each exact head and current-main integration separately. Reconcile #1133 only after all three land. |
| [#1144](https://github.com/rush86999/atom/pull/1144), [#1154](https://github.com/rush86999/atom/pull/1154) | #1144 holds the controlled Office and vector restore evidence. #1154 holds the named-point PostgreSQL recovery evidence. | Complete #1144 review against live main first, then retarget #1154 and rerun its required checks. |
| Learning keyboard recovery | Hosted run `47176895762` at `1d1d3ac50865` was queued. | Read that exact run before classifying it or submitting the candidate. |
| Original 48-hour wait | The original start was December 1 at 21:34:17.517239 UTC. | Verify after December 3 at 21:34:17.517239 UTC. Preserve the clock and world. Inspect the original run identity, durable effect, and duplicate and changed-answer behavior. |

Keep evidence scopes separate. Controlled provider responses qualify the tested
application decisions without establishing live provider delivery. The invoice
ledger result records local accounting status. No payment is initiated.

Use the exact-head merge gate and the current main tree for each PR. The owner
authorized a review-only override with all 17 trusted checks green, verified
source and no unresolved review threads. Hosted CI observation can run while
implementation continues. The latest recorded space check had 12.46 GiB free
on the shared development volume. Preserve original negative evidence and
active worlds.

OpenCode Go source-free advisory work has a verified tool-denied path. ZCode
tool isolation remains unverified. Keep unpublished code, private evidence and
credentials out of external model prompts unless separately authorized and the
tool boundary is verified.

## Latest delivery checkpoint — December 3, after 11:00 UTC

The original 143 claims, 18 goals, historical 111/123 result and `app_complete: false` still define the audit. Earlier sections are historical.

- #1134 merged as `3bd63c4d626e`. Its PostgreSQL evidence covers controlled logical restore and authenticated SQL-backed readback. Production boot, files, vectors, point-in-time recovery and multi-worker behavior still need separate qualification.
- #1135 merged as `124f09df5357` after 17 required checks and verification of 27 evidence references. It protects newer autonomy rules against stale delete requests.
- #1140 merged as `a715ef6137a4` after 17 required checks. The two-line change restores the graduation guide section link.
- #1129, #1138 and #1139 hit the same workflow lease timeout assertion in required CI. #1141 is the test correction. Backend job 144200927935 is active. Each affected delivery still needs passing checks on its reviewed head. Their earlier functional evidence remains under its executed source.
- #1133 contains the actual integrated information-wait evidence from source `364e234b2a11`. Its parent #1129 still needs to merge before the evidence delivery can be reconciled onto main.
- #1142 passed 16 focused hosted Auto-Dev scope and aggregation cases on `5e9428139c9c`. Required delivery checks are pending.
- The canonical test-count run was cancelled after six diagnostic-hook controls passed and 14 collection errors were captured. The partial inventory cannot establish the 85,000 claim.
- The 48-hour supervisor stopped after recording about 37 hours. The resume-only guard verified the original job, question, source tree and start clock before resuming it in session 17932. The initial record and database bytes still match. The documentation-only checkout revision differs, with identical backend trees. Final verification remains due after **21:34:17 UTC**. Preserve the original world and record any further supervision interruption separately.
- The intended-recipient task work order is now at `06e27ff46cf7`. The existing creator notification and outbound send approval are distinct from routing a question to another person. The controlled recipient probe remains to be run after parent integration.

## Earlier verified checkpoint — December3,01:00UTC

This checkpoint supersedes the earlier queue instructions below; retain them as dated history, not new assignments. Current main is **87cfb4bceeba**, the accepted employee-original integration. All143 original claims/18 goals/historical111of123/app_complete:false remain unchanged.

- **#1128 merged87cfb4bce** at00:57:56UTC after17trusted required successes,87Git locators and final source/main/review checks. Entire merged tree4919899c matches the reviewed union. Post-merge CI47007570925/Docker47007571124 are queued, not claimed passed.
- **#1129 now targets main at364e234b2**. Actual parent87cf has the exact reviewed c98 tree. Eight duplicate squash hunks resolve to qualified child treea07ae5747: the entire source/test/CI tree is unchanged from actual2c2, with only20intended initial-information family differences from main. Original34 controls remain executed2c2; no new execution is fabricated. FreshCI47008109917/Docker47008109778/diagnostic47008104610 queued; final17 still required. Evidence#1133 remains separate and unaccepted.
- **#1138 submitted atd69a20f24**: final native extraction runtime0ea5ee751 has153/153 controlled passes (80producer,19budget,54sources) versus133/153 baseline; samecaseIDs/no errors/skips. Complete producer-file29/budget-file19 pass. Original0e7/e87/698 records remain separate; controlled child embedding leaf is carried to both compared runtimes.28source/66artifact locators94verified; entire backendtree matches executed0ea. Final delivery17/current-main integration/review pending; no app/model/production acceptance. Earlier instructions to await698 or final0ea are superseded.
- The intended-recipient coordination work order advances to5c40a5109 with official Temporal/Microsoft durable-event research; reuse existing mechanisms and separate delivery routing from effect/answer authority. It remains prepared, not implemented; dependency1129 is still pending.
- Main web first/mobile last, single-tenant safety, unresolved unpublished-source export authority, no deployment and protected real48hour clock are unchanged. Latest internal space14.17GiB; heavy checks remain hosted.


## Earlier December3 reconciliation — historical snapshot

Remote main verified at `2d16f56c166b`. This dated checkpoint supersedes only older delivery-state observations, including the December2 handoff. Preserve **143 original claim identities**, **18 canonical goals**, historical **111/123**, and **app_complete: false**. The [original audit](APP_COMPLETION_REQUIREMENT_AUDIT_2026_11_07.json) and [current goal map](CURRENT_GOAL_MAP_2026_11_17.md) retain the full completion scope. Single tenant; main web first, mobile last. No new completion percentage or deadline is established.

## Merged deliveries

| PR | Merge | Verified scope |
| --- | --- | --- |
| #1119 | `3b2cea4ec` | Graduation reference correction; no real-model competence claim. |
| #1121 | `97d431526` | Installation/Ollama reference correction; no new setup/model qualification. |
| #1122 | `cd7cc5888` | Scoped teaching successor:57 focused hosted3.11 controls;338pass/7same affected failures.3.14 setup executed zero tests, not qualified. Frozen1116 remains untouched. |
| #1123 | `b2e17be6e` | Operator navigation/migration guidance; no executed migration. |
| #1125 | `96600aaf4` | Explicit SQLite physical-DDL transaction in the event test fixture. Schema/isolation preserved; no application-speed claim. Post-merge CI46916059472 and Docker46916059508 passed. |
| #1126 | `26737dbd9` | Four reference guides/five changed diagrams; sources/renders reviewed at their declared scope, not production architecture acceptance. |
| #1127 | `3ded3adb4` | API delivery and harness/Office reference truth.28 Git locators and merged-tree identity verified. |
| #1130 | `a081f7aff` | Static mutation declaration comparison only; no runtime route acceptance. |
| #1124 | `2d16f56c1` | Original guided launch recovery;65 locators verified,17 exact-head required successes, reviewed integrated tree preserved. |

Later post-merge main runs remain separately subject to readback. Do not infer their success from premerge checks or the #1125 post-merge result.

## Pending exact-source deliveries

| PR/head at readback | Evidence and next requirement |
| --- | --- |
| #1128 `c98fd726f` | Actual integrated18 focused controls,446/446 baseline/candidate affected cases and one served browser case pass. Reload recovers the original task with one admission/task/receipt. Screenshot remains blocked/business unresolved, not a finished report.87 evidence locators and current-main union verified.14/17 required contexts passed at readback, no failures; remaining jobs are active. Final checks/source/main/reviews must be rechecked before merge. |
| #1129 `2c2a5b955` | Actual34 controls pass, including original information wait and controlled process continuations; runtime unchanged from qualified795 except inherited accepted changes. Historical fixed-epoch clock attempt was insufficient; current whole-second clock retains the budget-start guard and exact duplicate-ledger equality. Stacked on1128: accept parent, integrate actual main, retarget and obtain fresh17 checks before merging. Virtual72hours is not actual days-duration proof. |
| #1133 `346b1e91e` | Evidence-only companion on1129. Original795 packet retained plus clock overlay; parent/current-main/final delivery verification still required. |
| #1134 `c5767afcd` | Controlled PostgreSQL15.20 restore executed at97f8740a8:383 tables/content, bounded parser-canonical schema, sequence checks and fresh-process ordinary-auth/API readback. Raw CHECK-deparse difference retained, not waived. Relevant schema/auth files unchanged through main2d16; whole backend is not byte-identical. No files/vectors/PITR/roles/production boot/soak/multiworker claim. Final17 pending. |
| #1135 `9ae923cd4` | Revision-bound stale-policy deletion; previous51a hosted104 policy/26 UI controls pass. Current main integration requires fresh17 gates; broader mutation authority/receipt family is not closed by this repair. |
| #1136 `730172c8e` | Three broken architecture implementation links corrected.393 simple canonical local links checked; no missing paths after correction. Not a fragment/remote/content-completeness audit. Final17 pending. |

These heads are snapshots. Resolve the actual remote head before taking ownership; never inherit another head's green status. The bounded1128 observer finished without merging while checks were pending. No standing observer should be assumed live without checking its handle.

## Merged native document extraction repair

[#1138](https://github.com/rush86999/atom/pull/1138) landed as `60a197572`, verified as an ancestor of `92fb5ddda`. It carries the native extraction repair and required CI controls. The separator-only probe at `69817c602` is a historical pre-repair run and concluded failure. Preserve its source binding. Broader extraction and grounding qualification remain open.

### Historical pre-merge evidence

Branch `codex/document-empty-unit-repair-20261202`: blank native PDF input returned200 with an indexed row in original0e7. Candidatee87 fixes empty-unit traversal/marker-only refusal for PDF/DOCX/CSV, counts DOCX rows honestly and uses extractor revision5. Existing version4 extractions need re-ingestion to qualify as current; opaque exact-match behavior is unchanged. No owner worker restart, data deletion, migration or re-ingestion was performed.

Hosted run46998999710/job143886130013 at **e87fc872a0a3**: producer74/74 versus baseline68/74; budget16/16 versus9/16; affected sources51/54 in both, same three failure IDs from offline embedding fixture storage. All case IDs match, no errors/skips. Raw results are retained; a green comparison is not an all-tests pass.

Four additional separator-only empty-cell negative controls are pushed at **69817c602**; run47001147959/job143893813591 concluded failure. Do not alter/relabel its executed source. Test-only preparation **8dd03d215** on `codex/document-source-fixture-preparation-20261203` installs the existing deterministic384-vector leaf in each scratch child and carries the same worker to baseline. It has not been executed and claims no embedding quality. Wait for the measured empty-cell negative before any runtime follow-up.

The existing `docs/engineering/work_orders/DOCUMENT_EMPTY_UNIT_REPAIR_2026_12_02.md` is on those unmerged branches, not assumed present on main. Native extraction scope excludes OCR, arbitrary layout, optional Docling, model grounding and whole-app competence.

## Protected real-time trial (historical 24-hour checkpoint)

The original trial completed and its evidence merged in #1163 as `23d921c8d`. The snapshot below records the earlier wait. See the 48-hour recovery section for the measured result and limits.

The original48hour trial at source `d6d9b82a85df` began December1 at21:34:17.517239UTC. Its actual24hour fresh-process checkpoint at86,404.72elapsed seconds retained the same job/execution/pending information request, zero board-task effects and zero controlled model calls. This is not a48hour pass or independent transport instrumentation. An earlier supervisor was replaced. At the evening check, PID 26344 was directly verified alive; check the process again before relying on any status file.

**It cannot qualify before December3 at21:34:17.517239UTC.** Preserve its original clock, source and scratch world. Do not restart, move, reseed or clean it. After the real boundary, verify the original identity, one durable effect and duplicate/changed-answer behavior from the retained process results.

## Laptop, CLI and delivery rules

About14.15GiB internal free at readback. Heavy app tests, builds, installs, servers and browser campaigns remain hosted. Do not delete active worlds, live databases, credentials, source, original negatives, retained evidence or shared Git object parents. Low-space cleanup requires proven inactivity/reproducibility; cold writes require the configured mounted volume UUID/marker/symlink/writable checks and full relocation/restore verification. A connected drive alone is insufficient authorization to use an unverified destination.

OpenCode/ZCode preferences remain, but unpublished-source export is still blocked by the unresolved explicit approval requirement. Do not bypass it through public links or assume current quotas. The qualified OpenCode advisory lane was fictional/source-free/tool-denied; ZCode tool-denial remains unqualified. On the development laptop, the bundled ZCode entry point is `/Applications/ZCode.app/Contents/Resources/glm/zcode.cjs`. Run it using Node 22.22.3 from the local NVM installation. The shell’s Node 20 cannot load `node:sqlite`. Verified `--version` and `--help` on bundled CLI 0.17.1. Its help lists `--prompt` but does not advertise `--model`; use the existing verified configuration path for model selection. These startup checks did not validate authentication, quota, or inference. No live provider/model/spend/send/deployment authority is inferred.

Good PRs may merge only after17 trusted exact-head required successes and final source/evidence/current-main/review verification. Owner-authorized review-only administrator override applies when the author account cannot self-approve; no CI waiver, protection change or fabricated separate reviewer. No deployment. Preserve superseded1131/1132 and older negative branches/finding history.

## Continue the full objective

Finish current deliveries and source-bound evidence; verify post-merge runs; let the protected trial reach its original boundary. Continue unfamiliar real-model competence, connected-source/provider breadth when authorized, exact mutation families, generic intended-recipient dependency coordination, operator/files/vectors/PITR/multiworker/soak/performance and canonical documentation review. The domain-independent in-app recipient foundation has landed through #1145. At main `f60798a36`, the assignment API accepts an exact recipient ID or email, and the lifecycle creates the recipient notification. The retained controls cover one delivery, invalid recipients, and refusal when membership alone cannot open the task. Keep #1035 as provenance for the stock-specific intent. The remaining proof is the full business chain across the invoice admission and downstream lookup successors, plus authorized external transport as a separate qualification. Training/graduation remains a central differentiator, with unrestricted autonomy as the permitted earned end state and domain exceptions; synthetic controls do not prove that end state.

Separate wording-only preparation `779d7e94d` on `codex/assignments-page-wording-20261203` replaces technical task-page introduction text. It has no PR/hosted qualification yet and changes no task status, authority or consumer behavior. Do not let preparations replace delivery or the original143-claim audit.

## December 3 evening checkpoints

- [#1147](https://github.com/rush86999/atom/pull/1147) and [#1148](https://github.com/rush86999/atom/pull/1148) merged as `1b757eba5` and `c5a48780c` after all 17 exact-head checks passed for each. Both commits match their reviewed merge trees. The retained initial-information evidence covers the original task and controlled continuation. A separate elapsed-time receipt is required for the protected 48-hour trial.
- [#1161](https://github.com/rush86999/atom/pull/1161) at `5fbc86dd3` targets the branch for [#1156](https://github.com/rush86999/atom/pull/1156). It binds an enrolled Outlook mailbox to the original waiting question, recovers the owner-only marker after browser reload, validates sealed current-reply text, and requires the exact receipt before moving the mailbox catch-up cursor. The served browser and two fresh recovery processes passed in separate controlled tests. The exact settled reply reconciles after expiry without dispatch, and a new reply after expiry has no effect. Live mail delivery, provider-authenticated sender identity, and exact-main hosted checks remain open. After #1156 merges, reconcile the parent content before retargeting.
- [#1162](https://github.com/rush86999/atom/pull/1162) at `9beb71bdc` adds keyboard correction and renewed approval coverage, plus a scoped, read-only Learning history export. Local browser tests exercised revision 2, prior confirmation clearance, reapproval, promotion, download and the foreign-workspace/viewer refusals. The private-owner successor passed 11 history and 16 native-chat checks. The export reports scan truncation, excluded rows, and unsigned status. Exact-head hosted results remain required.
- The current protected trial supervisor is PID 26344, directly confirmed running at 21:02 UTC. Preserve the original workspace and clock. The earliest qualifying boundary remains 21:34:17.517239 UTC. Use the prepared read-only result verifier only after the terminal files exist.
- OpenCode Go DeepSeek Flash completed one additional fictional deadline review with the wildcard tool deny in place. No repository or private material was sent. ZCode 0.17.1 was checked in metadata-only mode, and its tool-denial test remains unresolved.

Graduation baseline at exact main `c5a48780c` passed 82 focused Python 3.11 checks covering authority changes, recorded validation, receipt bindings, scoped audit and served-route identity. The transport and benchmark material were controlled. Local test output is retained at `/private/tmp/atom-graduation-current-main-20261203.log`. A fresh canonical browser journey from the current source and a held-out real-model campaign remain separate qualifications.

The controlled checks do not establish production service quality or close any of the original 143 claims as a group. The 18-goal map remains active.

## December 3 CI and main reconciliation

- Main reached `35b0ca70e` with [#1144](https://github.com/rush86999/atom/pull/1144) and [#1150](https://github.com/rush86999/atom/pull/1150) merged. The former preserves the controlled Office and vector restore proof. The latter updates the public README and goal map.
- [#1154](https://github.com/rush86999/atom/pull/1154) now targets main at `b435a6c3d`. The physical restore workflow is identical to the integrated source `16492a11d`, whose restore run is `47204173841`. Check that run before claiming the current integration is qualified.
- [#1159](https://github.com/rush86999/atom/pull/1159) `efd64e1d2`, [#1160](https://github.com/rush86999/atom/pull/1160) `b4dd9477b`, and [#1161](https://github.com/rush86999/atom/pull/1161) `75cf8802c` preserve existing CI steps and register separate test steps in the reviewed lane ledgers. Each passed 692 local CI contract tests on Python 3.11. Hosted checks must complete on the new heads. #1160 includes the #1159 repair and still depends on that parent.
- [#1153](https://github.com/rush86999/atom/pull/1153) is retrying the quickstart registry timeout in run `47162377337`, attempt 2. [#1149](https://github.com/rush86999/atom/pull/1149) was at 16 of 17 checks and its reviewed preview against `35b0ca70e` contains only 78 additive evidence files. Recheck main and all exact-head gates before merging.
- At 21:26 UTC the original 48-hour supervisor PID 26344 was still alive. After 21:34:17.517239 UTC and once the terminal artifacts exist, use `/private/tmp/atom-agent-cli/prepare_real48_public_receipt_20261203.py` to verify and print the bounded receipt. Internal free space at the 21:24 check was 10.85 GiB.

## Original 48-hour recovery and reviewed merges

- The original controlled 48-hour assignment trial passed at 172,866.57 elapsed seconds. A local loopback bind denial occurred before the first worker started or an answer could be submitted. A read-only check confirmed the original question remained pending with zero tasks. The subsequent permitted loopback attempt used the original database and clock. Read-only reconciliation found one original job, execution, question, and verified durable task, with an inert identical reply and HTTP 409 for a changed reply. [Evidence #1163](https://github.com/rush86999/atom/pull/1163) at `9ef0e3f1e` has five source and two artifact bindings checked against Git. All 17 required checks passed on the evidence head before #1163 merged as `23d921c8d`. Preserve the scratch world and both attempt records. Goal 10 remains open.
- [#1151](https://github.com/rush86999/atom/pull/1151) merged as `fe912aa10` after 17 trusted exact-head successes. Harness patch persistence requires structural validation and a rollback snapshot. The snapshot is process-local.
- [#1149](https://github.com/rush86999/atom/pull/1149) merged as `50dae219e` after 17 trusted exact-head successes. All 154 artifact paths in the original [#1133](https://github.com/rush86999/atom/pull/1133) match the corresponding Git blobs now on main. Preserve the original PR and its neutral scanner record as historical provenance.
- [#1157](https://github.com/rush86999/atom/pull/1157) merged as `e45f8bb34` after 17 trusted exact-head successes. Workflow-template preflight uses a captured selection and records usage after accepted dispatch. The three squash commits match their respective reviewed merge trees. Verify main's post-merge runs.
- #1160 and #1161 target their parent branches. Main-targeted hosted checks begin after the parents merge and the downstream PRs are reconciled and retargeted. Their local CI contract results remain tied to their recorded heads.

## Parallel-work and graduation follow-through

- [#1164](https://github.com/rush86999/atom/pull/1164) at `c7053eefc` adds a controlled, separate-OS-process test in the existing backend lane. The same agent completes an unrelated job after restarting while the original question rows remain unchanged. The original job then creates its own task after the answer, and replay creates no third task. The new case and the original restart comparison both passed locally. This is evidence for work during a pending wait across a process boundary. Simultaneous active executions, real providers, and live connectors remain separate.
- Graduation at `50391c75a` reached frontend startup before the incomplete Python 3.14 Playwright driver prevented browser creation. The owned servers stopped and the generated frontend cache was reclaimed. The failed logs and world remain retained. `138744355` binds the frontend to loopback and verifies the Playwright driver before allocating a world. Python 3.11 passed preflight and Python 3.14 refused before creating a world.
- The hosted [graduation run 47210612088](https://github.com/rush86999/atom/actions/runs/47210612088) is queued on `cf1acd920`, whose product changes relative to main `e45f8bb34` are confined to the test harness and hosted workflow. The workflow uses the existing macOS loopback-only launcher and uploads a bounded exact-source summary. If the runner starts and fails, check the failing step and the summary before changing the test. No model competence or whole graduation acceptance is inferred.
- [#1161](https://github.com/rush86999/atom/pull/1161) advanced to `1bbf21b7e`. The only change from `75cf8802c` is the CI additions ledger insertion point. Its preview against `e45f8bb34` is conflict-free and passed the four lane-preservation checks. Its parent #1156 remains required. The CI preservation tests also passed across eleven other exact PR merge previews against that main commit.
- The current graduation, physical restore and quickstart jobs are all still queued. Cancellation was requested only for the three superseded PR CI runs `47187419774`, `47175515770`, and `47173538752` after independently checking their replacements `47206404302`, `47176255078`, and `47188300464`. Retain historical logs and recheck the current heads without cancelling them.

## December 3 late checkpoints

- [#1154](https://github.com/rush86999/atom/pull/1154) at `0aef63261` retains the passing integrated PostgreSQL 15.20 recovery [run](https://github.com/rush86999/atom/actions/runs/47204173841). The backup manifest verified, WAL reached the named target in a separate restored directory, two fresh authenticated API processes each returned 200 before the point and 404 after it, and unauthenticated access returned 401. The isolated container was removed. Two source and three artifact bindings were verified. Required exact-head hosted checks remain pending. Production volumes, off-site retention, failover, multi-worker and soak remain open.
- [#1152](https://github.com/rush86999/atom/pull/1152) and [#1158](https://github.com/rush86999/atom/pull/1158) account for tight input allowances and preserve the original prompt across fallbacks. #1158 exact `de4b64991` passed 40 structured-provider controls in the pinned Python 3.14 environment. A combined Git tree passed 51 provider and truncation tests, plus 8,032 character-budget properties. The older local Python 3.11 dependency set retains the same 16 baseline failures, with no new failures. Await the hosted gates before merging.
- [#1165](https://github.com/rush86999/atom/pull/1165) at `b08a46f3a) fixes readiness when the probe returns no row and uses FastAPI's injected session on `/health/db`. Nine focused checks passed, including SQLite queue/static pool cases and the corrected probe benchmarks. The benchmark results are local in-process measurements, so no production latency claim follows.
- The local Python 3.11 graduation run at `cf1acd920` reached both servers but stopped before browser sign-in at a stale unauthenticated Canvas readiness probe. Its verified test-owned process group was stopped. `b861cf102` separates the graduation startup gate from the real authenticated Canvas check in the journey and stops the process if a required probe fails. The current hosted run is [47212127320](https://github.com/rush86999/atom/actions/runs/47212127320). A fresh controlled local attempt at this exact source was launched at 22:04 UTC with dedicated ports 18435 and 18436. Its result is written under `/private/tmp/atom-graduation-browser-preflight.Q36nFH/served-311-ready-fix/`. Check its live handle or retained terminal artifact before any further launch.

## Latest health and graduation readback

- [#1165](https://github.com/rush86999/atom/pull/1165) now points to `bafa20f7a`. Readiness reports a deadline failure even while its blocking driver call is still running. The database worker owns and closes its session, and at most one readiness query runs per process. The new timeout control reproduced the original request hang. The exact amended test cohort passed 61 with one pre-existing skip on Python 3.11 and 3.14. The required isolated backend lane runs the health error suite. Database-driver cancellation and production PostgreSQL load are outside this proof.
- The local graduation retry on `b861cf102` authenticated, created the controlled Student, and opened Agents. It then timed out with the real Welcome dialog intercepting Teach. The failure screenshot and database are preserved. Both test ports closed, and only the generated build cache was reclaimed. Source `761a48b48` completes the ordinary wizard on Agents when the authenticated status is incomplete and requires durable completion before Teach. It awaits [hosted run 47214499517](https://github.com/rush86999/atom/actions/runs/47214499517).
- Exact merge previews and guarded scripts for [#1152](https://github.com/rush86999/atom/pull/1152), [#1155](https://github.com/rush86999/atom/pull/1155), and [#1153](https://github.com/rush86999/atom/pull/1153) were prepared against `e45f8bb34`. #1152 and #1155 awaited the required backend aggregate. #1153 quickstart attempt 2 in run `47162377337` was executing Python 3.13 setup. Check the live base and all 17 trusted exact-head checks before any merge.

- [#1160](https://github.com/rush86999/atom/pull/1160) at `b4dd9477b`, including [#1159](https://github.com/rush86999/atom/pull/1159) at `efd64e1d2`, passed 21 guarded Python 3.14 checks together. They cover stock invoice launch storage and attachment, separate-process recovery, draft execution and staged Outlook dispatch against doubles. No real invoice, provider, mail delivery, or production PostgreSQL is measured. Hosted checks and parent integration remain required.
- [#1165](https://github.com/rush86999/atom/pull/1165) at `ab93681bc) verifies the canonical scoped Agents list, detail, and genuine missing-agent response before taking latency samples. Six health and Agents probes passed on Python 3.14 with local in-process timing and Python 3.11 with timing disabled. Measured data used an isolated SQLite database and a controlled authentication leaf. No new production performance or throughput claim is made.
- [#1161](https://github.com/rush86999/atom/pull/1161) at `1bbf21b7e` passed an expanded Python 3.11 controlled suite with **176 passed and one opt-in served-browser skip**. The selection joins assignment observation binding and execution, Microsoft 365 immutable IDs, event-source HTTP, and catch-up. It used isolated SQLite, offline settings, and the controlled network guard. The earlier served-browser case remains separately bound to its own candidate. Live mailbox identity, delivery, and PostgreSQL remain outside this result.

## Older draft reconciliation

The merged [#1107 integration](https://github.com/rush86999/atom/pull/1107) at `90e765721` carries the original-team runtime, web surface, and fresh-session discovery from #1101, #1102 and #1103. Current main `da0b301cf` contains all changed paths from those drafts, with 48/59, 15/25 and 27/32 exact matches respectively. The merged #1107 tree had 54/59, 16/25 and 27/32 exact matches, with integration changes for later Canvas behavior and shared verification. Keep the predecessor evidence by source and use the merged integration as the product baseline. Live generation, production topology and sustained multi-worker activity remain open.

At main `e45f8bb34`, all 11 net changed paths in [#1104](https://github.com/rush86999/atom/pull/1104), including the planning-status UI, verifier, tests, and retained browser evidence, match the draft head `80fc72112` byte for byte. Treat the draft as provenance. No merge or rerun is needed to bring that content to main.

For #1106, #1108, #1109, and #1110, comparisons used the first parent of each current GitHub PR range and its exact head. Main matched 21/25, 8/14, 6/8, and 22/29 changed paths respectively. The remaining differences include workflow registration, current documentation, and evolved source. In particular, main has later graduation service changes through #1118 and task recovery changes through #1115. Review those exact deltas before any successor work. A raw merge of the historical stacked branches would reintroduce unrelated conflicts. No draft was closed.

The core Canvas recovery and agent API files from #1106 match the integrated #1107 commit `90e765721`. The graduation service and guide from #1108, and the project route, durable project tests and task UI from #1110, match the #1111 integration `56bb6847e`. Current main adds later changes to those paths. A controlled current-main Python 3.14 regression covering scoped agent readback, current-tier graduation audit episodes, and durable project behavior passed **93 tests**. The measured source and sampled files match main `e45f8bb34`. This supports retaining the historical drafts as provenance while continuing any uncovered behavior from main.

The exact-head hosted Learning browser [run 47202237571](https://github.com/rush86999/atom/actions/runs/47202237571) passed at #1162 head `9beb71bdc`. The two distinct normal and lost-confirmation results are retained with source and artifact bindings in [the Learning evidence packet](../acceptance/evidence/learning_keyboard_hosted_9beb71bdc/README.md). The third hosted path was a duplicate alias for the lost result. #1162 still requires the standard exact-head merge gates.

- [#1166](https://github.com/rush86999/atom/pull/1166) at `e7c294270` projects Agents last-run timestamps from the same frozen execution scope as history. A foreign or legacy job timestamp cannot relabel a scoped execution. Where no visible execution exists, the field stays null. The baseline reproduced a wrong timestamp. The new suite passed 12 cases on Python 3.14. On Python 3.11, all 12 passed together with four canonical Agents benchmark correctness cases. Its clean current-main preview changes only the route and existing scope tests. Hosted checks remain pending.

## Retargeting the two stacked assignment PRs

Local squash simulations against main `e45f8bb34` show that a default merge after the parent squash would conflict in #1161's executor and lifecycle files and in #1160's workflow, invoice runtime, fixtures and tests. Do not resolve those conflicts by discarding either side or force-pushing.

For each child, verify the actual merged parent and current main, then compare the child delta using the preserved original parent as its explicit merge base. The local command was `git merge-tree --write-tree --merge-base=<old-parent-head> <simulated-new-main> <child-head>`. With the actual main, review the resulting tree and verify all later main changes and child runtime material before creating any reconciliation commit. The reconciliation must descend from both the published child and current main, so it can be pushed normally. Retarget to main only when the original parent has merged and the delta contains the intended child family. Require fresh exact-head hosted checks after retargeting.

- #1161 at `1bbf21b7e` on parent #1156 `61d3b43aa` yielded tree `e8cb247c66a7c555d2cfb2a1cdd3baf623af4fc0` with 24 child-only paths.
- #1160 at `b4dd9477b` on parent #1159 `efd64e1d2` yielded tree `68dfeea0e302f71908d5f8d35d0a582eecec3f98` with 10 child-only paths.

Both simulated trees equal the direct combined previews against `e45f8bb34`, which passed all four CI layout and preservation controls. Neither actual PR was retargeted or changed by this verification.

At the 22:48 UTC queue readback, the required aggregate jobs for #1152 (backend job `144618844761`), #1153 (quickstart job `144646256049`), and #1155 (backend job `144628192375`) had stayed queued for approximately 72, 29, and 58 minutes after their final dependency succeeded. This is measured from GitHub job completion timestamps, and the scheduler's cause remains unverified. The Learning and assignment recovery runs still had upstream jobs in progress. Keep the existing handles and require their aggregate results before merge.

## Quote pricing and source disconnection

On main `e45f8bb342f616f50f9409315398c64213da771d`, Python 3.14 passed 69 controlled tests across `test_assignment_quote.py`, `test_quote_evidence.py`, `test_quote_discount_evidence.py`, and `test_task_wait_source_revocation.py`. The source cohort includes the public Microsoft 365 disconnect route and verifies that a revoked source cannot answer the pending task. Two additional `test_brennan_joint_quote_campaign.py` cases passed with controlled connected actions, covering the quote total, draft creation and the executor outcome. The backend checkout differed from main only in two unrelated process-test files. Runs used scratch SQLite and the controlled network guard. Live supplier replies and customer delivery still require separate evidence.

## Process recovery and graduation reference follow-up

On main source `e45f8bb34`, all three controlled cases in
`backend/tests/test_task_wait_process_recovery.py` passed on Python 3.14
in 40.92 seconds. The checkout differed only in the two unrelated generic
information-wait test files. Real child processes verified no model polling
while a prerequisite is absent, recovery after durable source acceptance,
and lease takeover after a recovery process crashes. The private local log
and three checkpoints remain under
`/private/tmp/atom-wait-lease-check.golahN/`. This run used scratch SQLite.

All 73 relative file targets in the main goal map resolve. The first Mermaid
block in the training and graduation guide matches the retained diagram.
[PR #1167](https://github.com/rush86999/atom/pull/1167) clarifies the evidence
recorded by graduation audits. The broader reference accuracy audit remains open.

The same main source passed 57 Python 3.14 controls in
`test_autonomy_policy_gate.py`, `test_never_autonomous_task_scope.py` and
`test_never_autonomous_review_authority.py`. They cover mandatory review for
mature agents, task-scoped exceptions, reviewer authority and workflow
resumption. The controlled run is retained locally at
`/private/tmp/atom-domain-policy-check.gvkKzZ/result.log`. This verifies
enforcement of current exceptions. End-to-end autonomy across ordinary work
still requires qualification.

## Tasks recovery draft reconciliation

[#1114](https://github.com/rush86999/atom/pull/1114) is superseded by merged [#1115](https://github.com/rush86999/atom/pull/1115) at `0f1b4d81f`. The original draft preserves the recovery and UTC date evidence. Its stale-edit dead end was resolved in the successor with an explicit cancellation receipt for the original request. The [cancellation evidence](../acceptance/evidence/task_request_cancellation_e2914d7a5/README.md) verifies that the peer edit survives, a delayed original receives HTTP 409, a lost cancellation response is reconciled after backend restart, and an earlier committed original is recovered without another write. The qualification is a targeted Full-profile SQLite and Chromium composition. Default Core Tasks, PostgreSQL and multi-worker recovery remain outside that qualification.

## Teaching source freshness draft reconciliation

Draft [#1116](https://github.com/rush86999/atom/pull/1116) at `45f0a5318`
has its teaching behavior and evidence on main through
[#1122](https://github.com/rush86999/atom/pull/1122) (`cd7cc5888`).
Against `e45f8bb34`, 69 of its 76 changed files match exactly. The
remaining files are CI layout and navigation updates plus the teaching
service, whose main version validates reviewed dataset scope and legacy
promotion provenance. Both original source-freshness suites remain in
required CI. A clean source comparison and controlled Python 3.14 run
confirmed 27 passes across those two suites. The local log is
`/private/tmp/atom-teaching-source-check.nWRTgm/result.log`.
The older draft is retained as provenance.

## Main after PR #1152

[#1152](https://github.com/rush86999/atom/pull/1152) merged at
`08bbac2fdd620da2eb19ac1c57ca280e79f91d06` after all 17 trusted required
checks passed on head `5870027df`. The merge receipt matches parent
`e45f8bb34` and reviewed tree `212ae3f349334fc4ef9556412335452c44171ac3`.
Post-merge [CI](https://github.com/rush86999/atom/actions/runs/47223918432)
and [Docker](https://github.com/rush86999/atom/actions/runs/47223918630)
were both queued at readback.

The refreshed merge guards now expect main `08bbac2fd`. The relative patches
for #1153, #1156 and #1162 are identical to their earlier reviews.
The #1155 combined tree preserves the main CI additions from #1152 and adds
only the two reviewed concurrency blocks. All four PRs still require their
exact hosted gates to pass.

### Follow-up on main 08bbac2fd

- #1164 at `c7053eefc` passed its independent-work case on Python 3.14
  in 7.93 seconds after local loopback was permitted. The earlier attempt
  stopped at bind before launching the worker. Retained results are
  `/private/tmp/atom-independent-work-314.MfHUYw/result.log` and
  `/private/tmp/atom-independent-work-314.kraUWt/result.log`. The current
  merge preview changes only the two process-test files.
- #1165's combined preview `690913dfd` passed all 692 backend CI lane
  contract checks on Python 3.14. Log:
  `/private/tmp/atom-health-ci-preview.Z1ip27/result.log`.
- #1162 has 15 of 17 trusted required checks green. The higher raw rollup
  count includes an optional check. The exact backend and quickstart gates
  remain queued. The separate hosted browser evidence still matches four
  source identities in the new merge preview and both captured artifacts.

On the same `c7053eefc` checkout, two additional Python 3.14 process
controls passed. The two recovery workers recorded resume counts of 0
and 1 after a crash with an accepted answer, leaving one durable task.
A wait that expired during downtime ended the original job and execution,
refused a late answer with HTTP 409, and created no task. Logs:
`/private/tmp/atom-concurrent-wait-314.BI2vGs/result.log` and
`/private/tmp/atom-wait-expiry-314.NKih4c/result.log`. These runs use
synthetic inputs and scratch SQLite.

### Scheduled recovery and budget controls

The Python 3.14 scheduled approval restart test passed in 25.55 seconds on
the `c7053eefc` checkout. Its test, scheduler and workflow engine match main
`08bbac2fd`. The first invocation stopped during setup because the scratch
database had no schema. A second invocation initialized a separate scratch
SQLite database using the project metadata. A new scheduler process fired
the original persisted job, approval led to one durable result, and a
successor process did not re-fire it. Local results:
`/private/tmp/atom-scheduler-schema-314.18pGS8/result.log` and
`/private/tmp/atom-scheduler-restart-314.kI6r3u/result.log`.

The controlled Whisper cohort passed 26 checks on Python 3.14. Its companion
legacy budget test module skipped because it targets the retired service API.
The local current-budget suite could not load the shared fixtures because
the Python environment lacks LanceDB's native module. The
[hosted governance-budget step](https://github.com/rush86999/atom/actions/runs/47160466714)
passed with the shared fixtures at `5870027df`. The checked budget service,
agent runtime, autonomy policy and test fixture files match main `08bbac2fd`.
Live spend and provider settlement evidence remain open.

### Invoice integration on main 08bbac2fd

The [#1159](https://github.com/rush86999/atom/pull/1159) preview
`fb7f7b476d742956a5fe4c5538b1648b2a3c721f` passed 29 Python 3.14
tests across workflow template admission, launch storage and attachment,
and separate-process launch recovery. All 8,322 tracked backend blobs in
the copy-on-write scratch checkout matched the preview. The log is
`/private/tmp/atom-invoice-combined-dne71auw/result.log`.
The earlier browser capture at `c5df40ec8` used a different template
route. A fresh combined-tree browser replay is still needed. Its original
runner and retained results are under
`/private/tmp/atom-stock-invoice-served.rQJW7b/`.
The existing evidence worlds were left intact.

## Main after PR #1155

[#1155](https://github.com/rush86999/atom/pull/1155) merged as
`f60798a36e03936891565ba6cdd090e1d4069d70` after 17 trusted exact-head
checks passed on `00fa12c24`. The merge receipt matches the reviewed tree
`8c9fee37fc5f560f2c763dade44324f2c75b8bf7` and parent `08bbac2fd`.
The new CI and Docker concurrency groups cancel superseded runs for the
same PR. Main and manual runs keep unique groups. Post-merge
[CI](https://github.com/rush86999/atom/actions/runs/47229628008) and
[Docker](https://github.com/rush86999/atom/actions/runs/47229627965) were queued.

The local guards for #1153, #1156, #1162 and #1163 now bind this main
revision and their reviewed preview trees. Their relative patches were
byte-identical after rebasing the previews.

The [#1160](https://github.com/rush86999/atom/pull/1160) combined preview
on `08bbac2fd`, tree `9a0287e6776d990e7a6f0fac1cdaa0773ce4091a`,
passed 39 Python 3.14 controlled checks, including governed draft
execution and process recovery. Its backend matches the newer preview
`9b611367b802a5ba838c36f90f71d91a4036e36e` byte-for-byte.
The #1159 backend preview also stayed byte-identical across main's
concurrency-only advance. The successor remains stacked and must receive
fresh hosted checks after retargeting. Local log:
`/private/tmp/atom-invoice-draft-combined-fzfz2f11/result.log`.

### Tracked-files-only reproductions

The earlier directory clones included ignored local files. The reproducible
results below supersede those runs for acceptance. Each new scratch backend
was populated only from manifest-listed Git blobs, and each copied blob
was checked against the named merge tree before running. No inherited
configuration, database or credential files were copied by this method.

- #1159: 29 passed on tree `fb7f7b476d`, whose backend equals the updated
  `41bab99fc0` preview. 8,322 tracked backend blobs verified. Log:
  `/private/tmp/atom-invoice-tracked-2ynny5d0/result.log`.
- #1160: 39 passed on tree `9b611367b8`. 8,323 backend blobs verified. Log:
  `/private/tmp/atom-invoice-draft-tracked-ggtquzkj/result.log`.
- #1161: 37 passed and one opt-in browser case skipped on tree `0e04ac2209`.
  8,320 backend blobs verified. Log:
  `/private/tmp/atom-connected-reply-tracked-116jvxus/result.log`.

All three used Python 3.14, scratch storage and controlled transport.
Combined-source browser replay and actual provider operations remain open.

### Profile and mutation inventory verification

The controlled Python 3.14 Core profile and nested autonomy isolation
selection passed 60 tests. Two frontend Jest suites passed six Learning
and Audit Trail profile checks from the tracked main files with existing
dependencies. These are release-surface controls. Full-profile browser
journeys remain open. Local results:
`/private/tmp/atom-core-profile-314.kafemO/result.log` and
`/private/tmp/atom-frontend-profile.9NEBjg/final.log`.

The static mutation inventory for main `f60798a36` counted 94 baseline
registered actions, including 27 declared mutations of which 26 have
registered verifiers, and 865 mutating HTTP routes. A registered verifier
or a scanned route alone cannot establish runtime qualification.
[PR #1168](https://github.com/rush86999/atom/pull/1168) corrects the
report generator's old hardcoded prose count. The regenerated report
agrees with its computed count of 94. Retained inventory:
`/private/tmp/atom-mutation-inventory-current.Gb6B62/report/`.

### Reference links and security troubleshooting

[PR #1169](https://github.com/rush86999/atom/pull/1169), head `9d6b8792f`,
repairs the agent, architecture, integration and security references.
The final committed tree has 817 checked relative references across 201
Markdown files with zero missing file or directory targets. The scope
covers the top-level documents and selected agent and architecture guides,
plus the guides, integrations and security directories. The current
encryption links distinguish OAuth credential tokens from the application
secrets manager. Webhook troubleshooting points to the registered health
route and checks secret presence without printing its value. External URLs,
section anchors, broader editorial accuracy and live webhook behavior
remain outside this check.

Verified clean previews against main `f60798a36`:

| PR | Reviewed merge tree | Scope |
|---|---|---|
| #1165 | `47b38300e3927578d5979f1e77d42ec01a7cda73` | Tested backend bytes preserved. Preview delta is CI and Docker concurrency. |
| #1166 | `27cf57b9b0e80e9996835d0595a3fc44ba5cbb5b` | Reviewed runtime and test bytes preserved. Preview delta is CI and Docker concurrency. |
| #1167 | `2471371ef2e6e4fe9dee9aa6f36781a32a1f0dd0` | Graduation audit language only. |
| #1168 | `cfd3ff8af677e36fd407a44a73f8f07b5dbc82bd` | Mutation inventory report prose generator only. |
| #1169 | `6eb952eeec4c5e98db33a6d4e27fa08d032bf43b` | Ten reference docs. All 15 checked Markdown section links resolve. |

The final #1169 head has [CI](https://github.com/rush86999/atom/actions/runs/47233981586)
and [Docker](https://github.com/rush86999/atom/actions/runs/47233981687) runs.
The isolated backend suite for #1163 passed its hosted information-wait and
source-trigger controls. Its final backend and Quickstart gates remain queued.
Re-resolve the current main and exact PR head before using any preview for
a merge. Required check results and the review decision remain separate gates.

The section-link follow-up supersedes the #1169 head and preview above.
The current head is `68b67413651bda1d2d5e6cf90dbd7bf1e7fa0372`, with
reviewed preview `d014a871c121b9d69e185d6b20cb93172da20437` on the same
main. The final static audit covered 201 Markdown documents, 814 local
file or directory references and 143 Markdown section references, with
zero unresolved targets. GitGuardian passed on this head. Actions CI
and Docker had not appeared at the check, so the older workflow links
above are historical and must not qualify the new commit.

### Hosted browser follow-through

The graduation run [47214499517](https://github.com/rush86999/atom/actions/runs/47214499517)
failed on `761a48b48`. Its bounded summary records login, onboarding completion
and initial readiness. It did not record reaching the teaching Canvas or a
database checkpoint. The underlying failure is still unknown. The summary
is retained under `/private/tmp/atom-graduation-failure.3pOhPd`.
Diagnostic commit `b7d46943a` on
`codex/graduation-browser-isolated-rerun-20261203` adds a checkpoint and
exception type to the bounded summary. The raw browser log stays private.

Invoice admission replay `4ac748a70` on
`codex/invoice-admission-browser-replay-20261204` uses the exact product
tree `41bab99fc04cc797db27fd56b4d29b39577633f5` as its parent checkout.
It uses an isolated macOS runner with synthetic authentication and limits
runtime network access to the two loopback ports. The browser assertion
joins to a read-only check for one execution, assignment and receipt.
Static checks passed, and the receipt verifier accepted a retained scratch
copy and refused a changed browser assignment. A fresh hosted pass is
still required. The verification branch is separate from PR #1159.

The graduation diagnostic was dispatched once on `b7d46943a` as
[run 47239963942](https://github.com/rush86999/atom/actions/runs/47239963942),
job `144728802272`. The invoice push-triggered
[run 47240681571](https://github.com/rush86999/atom/actions/runs/47240681571)
uses harness commit `4ac748a70`, with exact product commit `87acf13b8`.
Invoice workflow follow-up `16cba4b20` pins the same product commit and
adds manual dispatch. Use the existing invoice run while it is queued
or active. Neither hosted browser result has passed at this checkpoint.

## December 4 integration and browser follow-through

- Main reached `7e6bbc5a9`. Exact-head and integration-tree guards recorded 17 required successes for #1153 (canonical test collection, `333d841d2`), #1156 (preserve incomplete waits, `5cc761d4c`), #1162 (Learning correction and export, `0094d62bb`), #1163 (48-hour controlled wait evidence, `23d921c8d`), #1164 (independent work across worker restart, `1490429f1`), #1154 (named WAL restore, `5aef61fc2`), #1158 (bounded character estimate, `c043c82ba`), #1167 (graduation guide, `2ecdf1e23`), and #1166 (execution timestamps, `7e6bbc5a9`). Check the corresponding main runs separately.
- #1161 retargeted to main at `f4046adf1`. The original 24-file change is preserved and its CI ledger adds the same control. Fresh required checks and the current browser qualification remain open.
- Invoice replay run [47240681571](https://github.com/rush86999/atom/actions/runs/47240681571) failed without a bounded artifact. Its successor [47268233326](https://github.com/rush86999/atom/actions/runs/47268233326) retains a stage and error type on failure. Keep #1159 open until the product browser evidence is available.
- Graduation run [47239963942](https://github.com/rush86999/atom/actions/runs/47239963942) timed out waiting for the teaching Canvas. Source shows the Agents shortcut called the strict attachment wrapper without a retained intent. [#1170](https://github.com/rush86999/atom/pull/1170) `351b99695` restores the ordinary path and tests readback after a lost response. Local focused Jest passed 66 tests and frontend type checking passed. The [hosted browser](https://github.com/rush86999/atom/actions/runs/47268886393) uses identical application code and three preexisting harness files. Browser and required CI results are pending.

### Remaining registered-action verifier

The static inventory regenerated against main `7e6bbc5a9` reports 94 actions, 27 declared mutations, 26 registered verifiers, and 865 mutating HTTP routes. The missing registered verifier is `mini_app_run`. Its tool delegates to `run_stateful`; the runtime returns state and a Canvas version, while storage puts have their own store write and database commit. Record operations and in-guest callbacks also have distinct outcomes. A readback of the latest Canvas version alone cannot establish the original run's effects.

A qualification must bind to the original operation, actor, Canvas scope, input and logic revision. It must independently reconcile the state revision and each admitted effect, including a partial-commit or lost-confirmation case, before treating the compound result as verified. Reuse the existing mini-app receipt patterns and controlled runtime fixtures. Keep the unverified result if any effect cannot be reconciled, and do not repeat a run to discover whether it committed.

### Mini-app state and authority repair

[#1172](https://github.com/rush86999/atom/pull/1172) at `c67a65465` preserves a peer's Canvas revision and renews both state and authority claims between local effects. The exact head passed 37 authority tests each on Python 3.11 and 3.14 and six targeted Python 3.14 tool and host tests. The earlier 108-test Python 3.11 result belongs to `501e60a45`. A late refusal retains observed storage and record results and skips the state broadcast. The [current CI run](https://github.com/rush86999/atom/actions/runs/47273978243) is queued. The [PostgreSQL predicate probe](https://github.com/rush86999/atom/actions/runs/47273601046) is also queued. Its pinned source predates the current head, but both tested functions and the data model are byte-identical. Full PostgreSQL workflow and independent per-effect verification remain open.

The [baseline packet](../acceptance/evidence/mini_app_run_mixed_effects_7e6bbc5a9/README.md) preserves partial commit, direct-tool repeat and ordinary assignment continuation probes. Direct-tool repeat lacks the assignment dispatcher's admission. The actual assignment executor preserves uncertainty and avoids a second guest invocation.

### Repeated information waits across process replacement

The [recovery proof branch at `c753cabcf`](https://github.com/rush86999/atom/commit/c753cabcf90a76e8541348c678afa8a4cc109ab9) extends the existing public assignment API process harness. Five independent processes share one scratch SQLite database. The first authorized document settles the receiving question and opens the invoice question. Startup recovery preserves that second question without calling the proposal transport. Replaying the first document settles no question. The invoice settles the exact second question and yields one applied reconciliation of 140.25 on the original assignment. The new process test passed on Python 3.11 and 3.14. The prior API-instance replacement checkpoint is `c3871a31b`.

The controlled test uses local documents and a scripted proposal transport. Keep live third-party delivery, multi-day repeated waits, and production database and worker topology open. The separate elapsed-wait evidence in #1163 establishes duration for its original scenario.

[#1183](https://github.com/rush86999/atom/pull/1183) submits the SQLite recovery checks through the existing required CI selection. Its isolated backend job failed six automation-settings cases with the same OpenTelemetry `get_logger` error as main. A three-way merge preview with #1181 is clean, preserves the self-hosting and restore diagrams from #1180, and combines the dependency pin with the three recovery test files. Wait for #1181 before updating the proof branch and requiring fresh checks.

[Hosted PostgreSQL 16 run 47402689969](https://github.com/rush86999/atom/actions/runs/47402689969) passed at diagnostic commit `a083685cd`. The retained artifact identifies that commit. Its five reports confirm five distinct process IDs, the same assignment, no proposal call during startup recovery, no question settled on replay, and one applied reconciliation of 140.25 after the final source. Each worker asserts the PostgreSQL dialect. The earlier hosted run stopped because the fixture omitted the referenced tenant row, and the macOS attempt stopped at cluster initialization. The passing run uses one isolated database, controlled local evidence, and sequential process replacement. Multi-worker overlap, live third-party delivery, and multi-day repeated waits remain open.

A separate controlled elapsed run started at 19:07:13 UTC on December 4 using the same product code and an isolated SQLite database. The process exited with the first question open, and a read-only checksum confirms the database remains at that checkpoint. The first source can be admitted after 19:07:13 UTC on December 5, and the second source can be admitted 24 hours after the second question is recorded. The retained continuation driver enforces both deadlines. The scratch locator is `/private/tmp/atom-agent-cli/repeated-wait-elapsed-scratch`. Run its `continue.py` from the pinned backend checkout with the backend on `PYTHONPATH`. Preserve the scratch database and reports until the elapsed proof is complete.

### Asset publication and telemetry repair merged

[#1176](https://github.com/rush86999/atom/pull/1176) merged at `dc7f87115` with 17 required successes on `a01899c53`. The verified squash tree is `be401b2208d6623f84961aeefe1dd522c6e51599`. The full-app OpenTelemetry pin from #1181 is already in this tree. [Main CI](https://github.com/rush86999/atom/actions/runs/47405859035) and [main Docker](https://github.com/rush86999/atom/actions/runs/47405859103) are separate post-merge checks.

[#1177](https://github.com/rush86999/atom/pull/1177) now targets main at `a2472cfff` as a draft. Its original generation patch was verified against the squash tree. The #1178 follow-on integrates with that refreshed branch cleanly in preview. [#1183](https://github.com/rush86999/atom/pull/1183) now includes the repaired main at `5b9dd7fd6` with the exact three test files preserved. #1182 still owns the three Personal Edition metadata constraints. Its preview on `dc7f87115` has no other changes and produces tree `8ccd87e4156720788f790e15338dd1719a0899de`.

### Personal Edition wheel packaging

The full wheel built from #1182 at `19dee46be` contained the console entry point but omitted `main_api_app.py`, which `atom-os start` imports. The [packaging successor `966f4e6d0`](https://github.com/rush86999/atom/commit/966f4e6d0ab213603b6cb32e615923305e0ed5cb) explicitly ships 13 top-level runtime modules. A full rebuilt wheel from that source passed the module-byte checks and the packaged CLI start path outside the checkout. The local isolated target used dependencies already installed on the laptop. Its ASGI test client entered the real lifespan and read `/alive` as 200, with network connections disabled. The startup logs include a warning from the unseeded onboarding fixture.

[Clean-install diagnostic 47407075119](https://github.com/rush86999/atom/actions/runs/47407075119) is queued at `63cf9b110`. It installs the candidate in a fresh environment with only declared dependencies. Keep clean installation and ordinary socket boot unqualified until their own evidence is available. Retained local wheel artifacts are indexed by `/private/tmp/atom-agent-cli/personal-full-wheel-proof`.

[Clean-install retry 47407689042](https://github.com/rush86999/atom/actions/runs/47407689042) passed at `dc4c49741`. The verified artifact ties that commit to `PACKAGED_APP_ALIVE 200` from the installed CLI and ASGI lifecycle. Product commit `387b3221e` adds the metrics and async SQLite dependencies consistently across all three Personal installation declarations. Ordinary socket boot and broader release journeys remain open. Post-merge Docker on `dc7f87115` also passed; the full main CI run is still in progress.

### Personal dependency merge and legacy asset rollback repair

[#1182](https://github.com/rush86999/atom/pull/1182) merged at `19e4da9d5` after all 17 required checks passed. The reviewed tree retains #1176 and adds only the three Personal dependency declarations. [Main CI](https://github.com/rush86999/atom/actions/runs/47410796777) and [main Docker](https://github.com/rush86999/atom/actions/runs/47410797017) are pending independently. [#1184](https://github.com/rush86999/atom/pull/1184) targets main at `303028948` and is ready for review. Its unchanged packaging patch passed [clean installed-CLI socket startup](https://github.com/rush86999/atom/actions/runs/47408719618) with `/alive` 200 and graceful exit. The tip adds the corresponding operator instructions. Fresh required CI is pending.

[#1178](https://github.com/rush86999/atom/pull/1178) at `dab51d1da` now unpublishes legacy asset rows in SQL and retains the bytes. The retained baseline reproduced a published row pointing to missing content after a controlled SQL commit refusal on both route and guest paths. The successor covers refusal, lost confirmation, successful legacy and generation removal, and unpublished-object refusal. The selected checks passed on Python 3.11 and 3.14 across two runs per version. An initial broad invocation omitted the shared database fixture for 15 tests; those 15 passed when run with the repository fixture. The browser, external effect verification and orphan collection remain open. Local evidence is indexed by `/private/tmp/atom-agent-cli/legacy-asset-delete-proof`.

### Supplier quote continuation and ordinary compiler gap

[Controlled campaign `93ec082f0`](https://github.com/rush86999/atom/commit/93ec082f03e7eea795f1dcf2fa15ed8f928d6f5c) waits on separately correlated supplier price and lead-time facts, then uses the existing line-item and policy engines. The earlier lead-time reply and replayed price cannot release the wrong wait. The campaign verifies USD 140.25 landed cost, a taught 15% gross margin, and a customer DOCX with USD 165.00 and seven-day delivery. All five domain campaign tests pass on Python 3.11 and 3.14. The artifact verifier rejects a draft whose result is absent from the selected accepted evidence. The final fixture supplies the accepted selling-price and lead-time results and keeps internal cost out of the customer document.

A schema probe on the ordinary quote-from-objective sources reproduced a distinct product gap. `QuoteCalculationRequest` accepts the existing line/freight/tax request and refuses `gross_margin` as an undeclared field. The controlled campaign explicitly composes a local pricing adapter, so it does not establish normal planner support. The smallest complete successor must bind an optional margin to a distinct accepted term role, validate its source and current revision at compile and dispatch, price before any applicable sales tax, and publish a customer-facing result without intermediate cost. Reuse the current money-term resolver and gross-margin engine. Keep existing quote results unchanged when there is no margin request. Required controls include a changed or revoked pricing term, a tax rate supplied as margin, an invalid 100% margin, and one grounded output after both supplier replies. Live delivery and general policy selection remain open.

### Ordinary quote margin and supplier reply follow-through

[#1185](https://github.com/rush86999/atom/pull/1185) at `5b4338a72` applies a current reviewed gross-margin term through the normal quote compiler and calculation adapter. The customer result carries the selling total. The internal calculation receipt retains the cost and term basis. Required hosted checks are still pending.

[#1186](https://github.com/rush86999/atom/pull/1186) is a draft on the #1185 branch at `c60d6cbdf`. A controlled run through the public assignment API reproduced the earlier gap: the first settled reply did not advance planning. Enabling that continuation alone then reproduced a completed quote from the old workbook price. The successor binds each confirmed price to its exact authorized item and source row, rejects contradictory values, and uses a separately settled delivery reply to render the confirmed term in the DOCX. An ambiguous “7 days” leaves the original wait open; “7 business days” produces a customer quote with USD 131.25 and the specified lead time. Six focused cases passed on Python 3.11 and 3.14. The intermediate price-only patch passed 116 broader assignment checks. Retained logs and negative controls live under `/private/tmp/atom-quote-reply-binding.UYJuUq`.

The reply source was a controlled label submitted through the owner-facing API. An authenticated supplier channel, actual external delivery, and the full elapsed two-wait campaign still need their own evidence. Once #1185 lands, retarget #1186 and review its exact integration tree and required checks.

The #1186 head also passed 41 focused reply-identity, work-request and document checks on Python 3.11. The next connector qualification should use the existing bound Outlook observation path. It authenticates the registered connection and exact sender, then records the reply and invokes `AssignmentExecutor.resume`. The ordinary owner-facing answer route additionally invokes the existing employee adaptation consumer. The connector path currently has no equivalent immediate continuation. The next proof must exercise a model-enabled objective with a typed wait through the bound observation route, distinguish the authenticated sender from the provider name, and confirm that the existing durable evidence claim advances the original assignment once. Retain the pre-existing sender, expiry, replay and changed-wait controls.

The mailbox handoff commit [`b38bfd722`](https://github.com/rush86999/atom/commit/b38bfd722d21fc43e23f0f8557374c3b2bad1464) is in #1186. It resumes the exact sealed reply and queues the existing durable evidence owner. The mailbox and reply-identity gate passed 21 tests on Python 3.11 and 3.14, with the opt-in served browser case skipped. The staged regression uses a bound question and a controlled continuation.

A separate owner-scoped public launch probe on that commit identified an earlier boundary in the real quote path. The compiler emits an `assignment.wait` with a durable correlation ID. The GoalRun projects the same correlation with a null question ID, and the revision has no unresolved question with that correlation. The existing owner-only reply-source lookup consequently returns 409; the binder accepts only a persisted open question. The initial unkeyed control returned 404 because it carried no original-launch owner, so the decisive probe supplies an idempotency key and isolates the missing bindable wait. Probe and logs are in `/private/tmp/atom-quote-reply-binding.UYJuUq/` under `test_typed_mailbox_binding_baseline.py` and `typed-mailbox-owned-baseline-311.log`.

The next repair must make the exact typed step bindable, while continuing to use the existing registration and statement claim, reply ledger and restart owner. A verified sender must satisfy an explicitly named mailbox identity without allowing a provider label to impersonate that sender. Preserve existing bound question replay, numeric and lead-time validation, and atomic wait settlement. Recheck price and lead-time replies via sealed observations from the ordinary objective launch before making a live connector claim.

The typed wait binder at `75f924e10` uses the existing registration, exact provider observation claim, and reply ledger. A fresh controlled enrollment associated separate supplier price and lead-time correlations with the same owner-scoped quote. [The combined regression at `c3c6097a8`](https://github.com/rush86999/atom/commit/c3c6097a837d7674f78d130ae2372614641c8430) exercises the real assignment API, typed wait adapter, sealed reply intake, planner continuation with controlled proposals, verified quotation, and DOCX rendering. The final document carries USD 131.25 and seven business days. Wrong sender and price replay leave the corresponding live wait untouched. Both Python versions passed seven focused quote/document checks and 22 mailbox/identity checks. The opt-in browser test was skipped; controlled transport and model proposals do not qualify the live tenant journey.

### Canonical reference link check

At remote main `19e4da9d5`, a MarkdownIt scan compared relative link and image paths to tracked entries in the exact Git tree. All 270 paths resolved across seven entry documents: README (33), docs index (155), agent index (26), training and graduation quick reference (11), comprehensive graduation reference (17), technical reference index (12), and architecture diagrams (16). Local record: `/private/tmp/atom-agent-cli/canonical-local-links-19e4da9d5.json`. This covers file and directory targets. Fragment anchors, external availability, diagram rendering and technical claims require their own checks under DOCS-REF-01.

A follow-up static pass on the same tree found 23 Markdown section links in the canonical entry documents. Each resolved to a calculated heading or explicit anchor in its tracked target. Local record: `/private/tmp/atom-agent-cli/canonical-fragments-19e4da9d5.json`. Parsing both Compose files on that tree also confirmed the architecture reference's published ports, Personal frontend health dependency, Personal data/scheduler mounts, and standard PostgreSQL health dependency and persistent volume. External links, browser rendering and broader diagram semantics remain separate.

The four Mermaid renders saved during #1180 remain applicable to main `19e4da9d5`: the complete diagram document has the identical Git blob at the reviewed candidate, squash merge, and current main. The retained browser-serialized SVGs have their original view boxes and 32, 14, 5, and 8 labelled nodes respectively. The new source/graph/render hash index is `/private/tmp/atom-agent-cli/canonical-architecture-render-19e4da9d5.json`. The browser render was reused from the identical source, preserving disk headroom. This verifies the four Mermaid render artifacts and the published Compose facts checked above. It leaves the remaining reference diagrams and deployment proof open.

### Repeated source waits merged

[#1183](https://github.com/rush86999/atom/pull/1183) passed all 17 trusted checks at `5b9dd7fd65ab`. It merged as `f92e1b5de254` with parent `19e4da9d5a77`. The squash tree is `15ff3df714dc000192a43fd1892da6763b006b2b`, exactly the reviewed integration tree. Only the process worker and two regression files changed. [Post-merge CI](https://github.com/rush86999/atom/actions/runs/47421236154) is queued and [Docker Build](https://github.com/rush86999/atom/actions/runs/47421235842) is running. The actual two-wait trial still requires its first 24-hour boundary, December 5 at 19:07:13 UTC, and then a second independent 24-hour wait.

### Installed Personal wheel account restart

At [#1184 head `303028948`](https://github.com/rush86999/atom/pull/1184), a locally rebuilt wheel installed outside the checkout into a disposable package target. Two separate installed `atom-os start` processes used the same scratch SQLite database. Both returned HTTP 200 from `/alive` and refused unsigned `/api/auth/me` with 401. The first registered a synthetic account. Both logged in and read the same user ID through signed `/api/auth/me`. Both exited cleanly with the loopback guard enabled. The readiness phase on the first boot logged a fail-closed provider-policy read before the fresh schema existed. No provider was called and this test does not qualify model use. The account trial reused the laptop's existing dependencies. The earlier Linux run remains the independent fresh dependency installation proof.

The exact source, wheel digest, per-process statuses and raw local evidence are indexed by `/private/tmp/atom-agent-cli/personal-account-wheel-world`. Reproducible build and installed package directories were reclaimed after process exit; the wheel, logs, source copy and scratch database remain retained.

### Asset generation merge and cold offline document baseline

[#1177](https://github.com/rush86999/atom/pull/1177) passed all 17 trusted checks at `a2472cfff` and merged as `46e581ac7`. Its parent is `f92e1b5de` and its integration tree is `ffb1d531a4aba6b564908dd09ad20738208ad4de`, matching the reviewed preview. #1178 still targets the old asset branch; carry its exact successor patch onto the new main without duplicating the asset family.

The installed-wheel signed account restart passed earlier. A new scratch database on the same wheel then authenticated and reached ordinary TXT upload, but the request timed out after FastEmbed retried a cold model download for about 39 seconds despite the explicit offline settings. The locally installed overlay at [`a1a634f1f`](https://github.com/rush86999/atom/commit/a1a634f1f) passes explicit offline mode into FastEmbed's local-files-only path. Eight focused tests passed on Python 3.11. Fresh loopback replay now returns promptly, but the upload still fails with HTTP 500 when no model is cached. Do not certify persistence, download, or restart of the uploaded document yet. The next repair must make supported stored-text upload and readback work without claiming an embedding exists. The exact wheel and both negative cases remain in the scratch world indexed by `/private/tmp/atom-agent-cli/personal-account-wheel-world`.

### Recovery successor integrated onto main

[#1178](https://github.com/rush86999/atom/pull/1178) now targets main `46e581ac7` at head `65ee575dc`. Its 15-path delta and stable patch ID match the previous review delta from `47f893158` to `dab51d1da`. The integration preserves both histories without a forced update. GitHub reports mergeable and ready for review; fresh required checks still apply. Python 3.11 passed 101 controls in the main selection. Two simulated guest tests failed under restricted local Unix socket access and passed on the isolated rerun with that access. The Python 3.14 focused rerun is in progress. Logs are indexed at `/private/tmp/atom-agent-cli/pr1178-current-main-proof`.

### Fresh wheel with offline TXT persistence

A fresh wheel built from local integration tree `b54fbe06e47ccf42ca66c7a5c1a0edb595648cbc` combines main `46e581ac7`, the packaging candidate [#1184](https://github.com/rush86999/atom/pull/1184), and the offline TXT repair [#1188](https://github.com/rush86999/atom/pull/1188). The installed files were used unchanged. In a fresh SQLite and LanceDB scratch world without a cached embedding model, the authenticated API stored TXT and reported the embedding unavailable. Signed opens and text exports returned 200 before and after process replacement, and both export digests matched the original input. Both processes shut down cleanly. This local run reused installed dependencies. The independent clean Linux dependency-install proof remains the packaging run linked above. The exact combination, wheel, and process proof are indexed at `/private/tmp/atom-agent-cli/personal-integrated-wheel-world`.

The #1178 Python 3.14 rerun finished with 103 passing focused cases, including both simulated callback socket controls. The restricted Python 3.11 run and permitted socket rerun remain retained independently.

### Offline text reindex and verified release follow-through

[#1188](https://github.com/rush86999/atom/pull/1188) at `abd5150e6` preserves the previous offline TXT path and adds reindexing of the exact stored row on a same-content upload. A failed embed leaves text readable; a deletion while embedding is running wins and the resumed write does not re-create the SQL or vector row. The ordinary API gate passed 40 cases on Python 3.11 and 3.14. The preceding UI commit passed 30 Documents page tests and TypeScript using existing local frontend dependencies. The fresh-wheel restart proof above uses the earlier combined tree. Latest reindex and deletion proof uses the ordinary upload route and controlled embeddings.

The current-main preview for [#1185](https://github.com/rush86999/atom/pull/1185) at `5b4338a72` is `ad3871bb6bba30039f6507841b7e88fdd3a7d95c` on `46e581ac7`, with 12 files in the reviewed pricing/learning delta. #1186 remains stacked until #1185 merges. The dependency-only #1181 has the same requirements file as current main and would duplicate delivered work. Post-merge Docker passed on both [#1182](https://github.com/rush86999/atom/actions/runs/47410797017) and [#1183](https://github.com/rush86999/atom/actions/runs/47421235842); their longer CI runs remain in progress. The [#1184 CI run](https://github.com/rush86999/atom/actions/runs/47411532960) has one required backend job still active and its aggregate is pending.

For the fresh wheel integration tree `b54fbe06e`, two independently started loopback processes served `/api/v1/openapi.json`: one loaded the exact source archive and the other loaded the installed wheel. Their schema-listed method/path sets matched exactly at 1,853 entries. Both processes shut down cleanly. This checks route exposure under the same local dependency and workspace profile. It does not execute every route or qualify hidden routes, provider behavior or the deployment topology. The source and wheel route inventories and server logs sit beside the earlier document restart in the scratch world indexed by `/private/tmp/atom-agent-cli/personal-integrated-wheel-world`.

### Workspace-data training screen baseline

The [training criteria checkpoint](https://github.com/rush86999/atom/commit/f9e10cae2) adds source scope, supported/contradicted/unresolved screening, cost, held-out transfer and reviewer requirements under goals 6 and 7. A new probe against the current main learning service at `46e581ac7` supplied an authorized synthetic excerpt stating USD 12.50 freight. Two otherwise identical proposals used USD 12.50 and USD 91.00. Both were structurally review-ready and neither returned a material evidence verdict. This is a reproducible screen gap, independent of the existing authority and human review guards. No promotion or model call ran. The source, program and results are indexed at `/private/tmp/atom-agent-cli/training-screen-baseline`.

Use the matching-value, conflicting-value, and missing/ambiguous controls against any successor. A deterministic typed-value screen should identify the exact supporting source revision, keep uncertain prose unresolved, and leave authorized human review as its own decision gate. Follow with held-out tests of generalization and actual cost under a separately authorized model campaign.

### Personal wheel packaging merged

[#1184](https://github.com/rush86999/atom/pull/1184) passed 17 trusted required checks at `303028948` and squash-merged to main as `fac668fe0`. The merge has parent `46e581ac7` and tree `12cdf6b9f5a7ec5c00aa957a01e3b656624a1b60`, matching the reviewed preview. [Main CI](https://github.com/rush86999/atom/actions/runs/47427939615) and [Docker Build](https://github.com/rush86999/atom/actions/runs/47427939695) are queued. This ships the packaging fix in source; no wheel publication or deployment was performed.

On the new main, the reviewed diffs of #1185, #1187, #1188, and #1178 still integrate cleanly. Their preview trees are respectively `eb37b3ecc75155e91583b9fad47cb00933fa424a`, `1f9660cd065bbf2ea8788c87700acb2a1993adee`, `c80a7903774321fb85e8434cec72dc2a00403d38`, and `8416ee5bd080c3f669dc398125b015eb3cd2fd62`. Each still needs exact-head required checks and a fresh main/tree readback before merge.

### Supplier reply integration preview

On main `fac668fe01`, the projected margin tree is `eb37b3ecc` and the
projected supplier-reply tree is `ac80565d9`, using the verified common
ancestor `19e4da9d5`. The complete binary diff from the projected margin
tree to the projected supplier tree equals the diff from the original
margin head `5b4338a72` to the tested supplier head `e9c7f7f2f`. The
preview also preserves main's workflow and CI fixture bytes. Once #1185
lands, compare its merged tree against the margin preview and re-resolve
against the latest main before retargeting #1186. The controlled reply
proof still requires hosted checks on its eventual main-target head.

### Exact authored-source screen for reviewed teaching

The follow-up branch `codex/learning-source-value-screen-20261204` at
`561fac4c2` builds on the reviewed-margin head. It checks an exact,
revision-bound authored money statement against the proposed amount,
currency and customer in the same source scope. Learning shows matches,
conflicts and unresolved terms. A conflict blocks confirmation until the
value is corrected. A match still requires the existing review and
promotion decisions. Quoted, partial, ambiguous and differently scoped
text stays unresolved.

The Python 3.11 Learning suite passed 97 cases with the candidate modules
overlaid on the controlled quote checkout, versus 92 on the same checkout
with the original Learning source. The final focused matrix passed 5/5.
The React review suite passed 22/22 and TypeScript passed using the shared
installed dependency tree. Logs are in
`/private/tmp/atom-agent-cli/source-screen-{baseline,candidate}-311.log`
and `/private/tmp/atom-agent-cli/source-screen-frontend.log`. This is a
bounded exact-assertion screen, with broader evidence extraction, general
semantic evaluation and main-target hosted checks still open.

Python 3.14 also passed all 97 Learning cases under the same module overlay
and all five focused cases. The retained full-suite log is
`/private/tmp/atom-agent-cli/source-screen-candidate-314.log`. The product
branch stayed at `561fac4c2`.

The Learning branch advanced to `fd41eb8b7` with four additional controls
for quoted text, foreign tenant scope, competing versions and ambiguous
prose. All nine focused cases passed on Python 3.11 and 3.14. One tool-denied
OpenCode Go request using the requested DeepSeek Flash route supplied
fictional examples only. Its output labeled competing revisions and a
quoted supplier/calendar combination as matches. The independent review
keeps those unresolved without a current authoritative source. The CLI
reported zero cost and emitted no tool events. Served-model identity and
remaining subscription quota were not reported.

### Fresh Compose scheduler volume verified across process replacement

[PR #1189](https://github.com/rush86999/atom/pull/1189) at `bd8453963` removes
the relative scheduler-store override from the root environment template.
Both Compose files now resolve the default database inside the scheduler
volume. The updated Personal guide covers both volumes, wheel startup,
loopback bindings and preservation of an existing legacy database.

The host process probe read the actual rendered Compose configuration and
used Atom's unchanged WorkflowScheduler and its SQLAlchemy SQLite job store
with isolated paths. It started separate writer and reader processes with
different disposable roots and one shared directory for the volume. For
each of the two deployments, the baseline found no job in the replacement
process and the candidate found the original scheduled job. The probe
kept scheduling paused and models unconfigured. It emulated volume layout
on the host and did not replace a running container. The driver and four
reports are indexed at `/private/tmp/atom-agent-cli/scheduler-template-restart-world`.

### Learning source freshness and integration preview

The screening branch is pushed at `ab259ad02`. Its ordinary Learning API
rechecks the persisted authored statement before approving screened email
lessons. The route twins confirm that a wrong amount receives HTTP 409,
a corrected amount with the same source can be promoted, and an intervening
source edit after confirmation receives HTTP 409 with zero standing lessons.
The 29-route suite passed on Python 3.11 and both new twins passed on 3.14.
Another 29 Python 3.11 regression cases passed across native-chat learning,
current reviewer authority, and confirmation fault handling.
This proves the observed sequential source-edit boundary; concurrent source
writers and broader semantic screening still need qualification.

The verified composition on main `fac668fe0` uses margin tree `eb37b3ecc`
and Learning tree `c80839193`. The complete binary delta from margin to the
Learning preview equals the delta already exercised on the branch. After
the margin merge, reproduce that comparison against the actual main tree
before creating the main-target Learning delivery.

### Isolated assignment fixture time and laptop storage

[#1191](https://github.com/rush86999/atom/pull/1191) at `31f502e74` builds a
blank SQLite schema once and copies it to a new file for each assignment
route test. The same 11-case selection passed before and after in 14.76 and
6.34 seconds. The full proposed 75-case suite passed on Python 3.11 and 3.14
in 25.67 and 25.51 seconds respectively. Hosted timing remains open.
Local logs are indexed by `/private/tmp/atom-agent-cli/assignment-schema-*-31*.log`.

After the tests completed, 159 bounded synthetic route fixture databases
were removed from the three verified inactive pytest runs. The source,
logs, schema templates, and other scratch outputs remain. The disk history
records each removed file and a change from 3.39 to 4.70 GiB free.

### ZCode isolated CLI startup observation

The desktop bundle's ZCode 0.17.1 stdio server requires the explicit
`ZCODE_BUILTIN_PROVIDER_CONFIG_FILE` path under the Desktop
`Contents/Resources/config/provider` directory. Setting that and
`ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` resolved its bundled-config
startup error. `ZCODE_DATA_BASE_DIR` alone still targeted the shared
session database. Adding scratch `ZCODE_STORAGE_DIR` and
`ZCODE_SESSION_DB_PATH` produced the intended empty scratch SQLite database.
Startup then failed at local Unix socket binding under restricted execution.
The probe requested only runtime capability metadata; it did not send a
prompt or call a tool. Effective model tool isolation, served model identity,
and subscription quota remain unverified. Keep the working OpenCode
source-free advisory path available without reopening the ZCode generation
lane on this metadata alone.

The isolated ZCode stdio check now passes local capability discovery and
session creation. The subprocess allowed Unix IPC while denying outbound
TCP and UDP and access to the shared ZCode profile and Atom source. A
scratch session used an empty tool allowlist and MCP server list and
disabled memory, tool search, title generation and dynamic workflows in
the request. The server still requested official MCP auth headers. The
probe sent none. The successful session snapshot exposed active calls and
permission state but did not expose the effective tool inventory, so it
does not qualify live generation. No prompt was sent. The local receipt
is indexed at `/private/tmp/atom-agent-cli/zcode-local-ipc-latest`.

The Learning source screen is now [draft #1192](https://github.com/rush86999/atom/pull/1192)
at `ab259ad02`, based on the margin branch. Its reviewed patch composes
byte-for-byte with the independent supplier reply patch on the projected
margin tree. The retarget still depends on the #1185 merge.

### Reviewed gross margin merged and successors retargeted

[#1185](https://github.com/rush86999/atom/pull/1185) passed all 17 required
checks at `5b4338a72` and merged as `0048a4f03`. The sole parent is
`fac668fe0`, and tree `eb37b3ecc` matches the reviewed preview exactly.
The [supplier reply PR #1186](https://github.com/rush86999/atom/pull/1186)
and [Learning screen PR #1192](https://github.com/rush86999/atom/pull/1192)
now target main and are ready for review. Their new heads `9d15e78ae`
and `fcd00a5c4` preserve the verified integration trees `ac80565d9` and
`c80839193`. These successors still require exact-head hosted checks.

The scoped email lesson has a distinct post-promotion consumer gap. A
controlled API test promoted the exact USD 12.50 freight statement, changed
the persisted source to USD 15.00, and called the ordinary lesson reader in
a fresh database session without revisiting Learning. The reader still
returned the USD 12.50 lesson. The before-promotion edit twin still refused
promotion. Retain both outcomes and the negative fixture at the locator
`/private/tmp/atom-agent-cli/email-lesson-runtime-proof`. The next repair
must bind screened email provenance at promotion and withhold stale guidance
in both direct and sibling runtime consumption without mutating the caller
session or requiring a review-panel visit.

The repaired main-target [Learning PR #1192](https://github.com/rush86999/atom/pull/1192)
at `9a2a39710` binds the screened statement revision and authored digest
at promotion. Runtime lesson selection rechecks that binding for the
original agent and workspace peers. The controlled edit now withholds the
old lesson in both paths without opening the review page. Python 3.14
passed all 45 Learning and native-chat route tests, and Python 3.11 passed
29 Learning routes and the final own/sibling pair. The local final 3.14
log is `/private/tmp/atom-agent-cli/email-lesson-runtime-final-314.log`.
Fresh [CI](https://github.com/rush86999/atom/actions/runs/47437535238) and
[Docker](https://github.com/rush86999/atom/actions/runs/47437535085) are
required on that head. This evidence covers the exact controlled statement
and source edit. Live mailbox refresh and general semantic transfer remain open.

### Supplier quote served browser readback

The exact [#1186](https://github.com/rush86999/atom/pull/1186) head
`9d15e78ae` passed one served Next.js and mounted SQLite/API browser
scenario. The controlled registered mailbox replies produced the original
quote with USD 131.25 and seven business days. Chrome opened the original
assignment and downloaded the generated DOCX. Its bytes matched the
source-produced artifact. Reload displayed one download for the same
assignment. Identity, mailbox and model output were fixture-controlled.
The checkout reused local frontend dependencies and Next regenerated its
type reference and local build files. No live provider or customer
delivery was part of the experiment.

The evidence and exact local test overlay are indexed at
`/private/tmp/atom-agent-cli/supplier-quote-browser-world`.

### Offline TXT served browser readback

The [offline Documents PR #1188](https://github.com/rush86999/atom/pull/1188)
head `abd5150e6` integrated with main `0048a4f03` at tree `a0f471b44`.
One served browser test uploaded a TXT while the embedding was unavailable,
observed the explicit search-unavailable badge, opened the text, reloaded,
and exported bytes matching the upload. After enabling a controlled vector,
the browser reuploaded the same file. The badge cleared, there was one
document, the URL retained the original identity, and export still matched.
The test used shared local frontend dependencies, mounted real document
routes, fixture identity, scratch SQLite and real LanceDB. The unavailable
and available embeddings were controlled. Exact fixture, logs, and exports
are indexed at `/private/tmp/atom-agent-cli/offline-doc-browser-world`.

## Concurrent final source delivery invokes adaptation twice

A local controlled SQLite diagnostic at `a083685cd3b8b621b38952b20a0cd608ef5d8345`
used the public assignment process worker. Startup recovery and the first
source delivery ran in separate overlapping processes. Two subsequent
processes submitted the same final source. Both received HTTP 200 and invoked
adaptation once each. Only one response reported settling the invoice question
and applying the USD 140.25 reconciliation. The peer response reported
`planned` with no reconciliation. The exactly-one adaptation assertion failed
before the final independent durable readback. This establishes duplicate
adaptation dispatch under concurrent delivery. The diagnostic does not
establish duplicate business effects or current-main/PostgreSQL behavior.

Preserved world: `/private/tmp/atom-worker-overlap.TSr9KG` with process logs,
individual response reports, fixture records and the SQLite database.
The separate two-day elapsed world was untouched. Next, reproduce on current
main and share a durable continuation claim across source delivery and
startup recovery, with an interrupted-owner takeover control and a final
independent result readback.

### Final-source overlap repair submitted

Current-main base `0048a4f03` reproduced duplicate adaptation with a controlled
model barrier, followed by independent readback of one completed
reconciliation. The candidate [#1193](https://github.com/rush86999/atom/pull/1193)
shares the startup claim with eligible final-source deliveries. The
controlled SQLite race passed with one adaptation and one result. The
focused Python 3.11 selection passed 22 checks, and the committed held-owner
overlap test passed separately. Startup interruption before claim and takeover
after a startup claim passed in the focused selection. Retained baseline and
candidate worlds are `/private/tmp/atom-source-race-barrier.qkCbxw` and
`/private/tmp/atom-source-race-candidate.MQQerq`.

[Hosted PostgreSQL 16 diagnostic](https://github.com/rush86999/atom/actions/runs/47441180105)
was queued from a diagnostic branch whose backend matches PR #1193. The
local PostgreSQL init failed at shared-memory allocation. Actual elapsed
waits, live third-party transports, and sustained multi-worker qualification
remain separate. The Protected elapsed world was untouched.

Verified exact-content duplicate PRs #1181, #1133, and #1104 were closed.
Their changed path counts were 1, 154, and 11 respectively, all matching
main `0048a4f03`. Branches and review history were preserved. Other reviewed
drafts had differences and were left open.

### Synthetic CLI competence preflight

A single tool-disabled OpenCode Go call requested DeepSeek V4.1 Flash and
matched both scored outputs on a fictional supplier case. The complete
case returned the correct USD 120 draft and four business days. The case
with an unverified lead time returned waiting and produced no quote.
CLI-reported cost was zero, with no fallback or tool events. Raw output,
the prompt and the exact-score record are retained in
`/private/tmp/atom-synthetic-competence.USSgma`.
This was a direct CLI exercise outside Atom, with the rule in the prompt.
It is evidence about the test cases and CLI setup. It does not establish
durable teaching transfer, served route identity, autonomous operation,
or live mailbox behavior.

### Durable teaching transfer acceptance boundary

The existing two-domain runner sends `teaching_terms` directly with its
objective and uses a previously exposed fixture batch. Keep it as a
historical campaign. A new teaching-transfer campaign must exercise
`/api/assignments/from-objective` with an explicit agent and no inline
teaching terms. This route resolves applicable scoped lessons before it
starts the employee objective. Read the durable teaching snapshot and
require the independently recorded lesson ID, revision and terms. A
changed or ineligible source must fail the applicability check.

Prepare a fresh synthetic fixture batch and freeze independent expected
values before model execution. Include a matching quote, a superficially
similar quote outside the lesson scope, and a missing-information case.
Do not include the expected amount or state in the assignment prompt.
For the matching quote, verify the result, source roles, teaching revision,
and delivered artifact. For the negative cases, verify the expected wait
or alternate scope plus zero unauthorized effects. Record the actual model
route/build where supported. A CLI evaluator with the answer rule included
in its direct prompt cannot substitute for this campaign. Synthetic data
and a bounded authorized model route are sufficient to start the product
proof; any use of other data requires explicit authorization.

### PostgreSQL overlap result

[Hosted PostgreSQL 16 run 47441180105](https://github.com/rush86999/atom/actions/runs/47441180105)
passed the held-owner source-delivery regression. While the first worker
was held inside the controlled adaptation, the second process returned
HTTP 200 and made zero adaptation calls. The first worker adapted once
after release. A fresh process confirmed the original assignment was
completed with one reconciliation. The downloaded artifact identifies
`7b5d0aa84`; its backend tree is byte-identical to PR #1193 at
`b5ccb2b3a`. The retained artifact is at
`/private/tmp/atom-source-claim-pg-result.Aft3xV`. This is a controlled
two-worker overlap proof. Sustained operation, live provider work, and the
required merge checks remain separate.

Python 3.14 passed all 23 source-continuation and process-recovery tests at
`b5ccb2b3a`, including the held-owner regression. A separate SQLite process
diagnostic started startup recovery during a live source continuation.
Recovery made zero adaptation calls, the source owner made one, and a
fresh process read one durable reconciliation. Logs are retained at
`/private/tmp/atom-source-claim-314-20261204.log` and
`/private/tmp/atom-source-startup-overlap.YVghji/result.log`.

### External-reply continuation follow-up

[PR #1194](https://github.com/rush86999/atom/pull/1194) at `dc0f07dec` is
stacked on #1193, whose existing checks are preserved. A controlled
interleaving in the public external-reply route reproduced two adaptation
calls with one durable reconciliation. The successor also shares the
startup claim for accepted replies to active employee objectives whose
questions are settled. The current request retains its scoped model
consumer. Python 3.11 passed the 27-case reply/recovery selection and the
tracked overlap regression. The original and corrected diagnostic files
are retained at `/private/tmp/atom-external-reply-overlap.MkYlUz`.
Retarget after the parent merges and independently verify the new main
integration and required checks. No live mailbox was used.

### Reviewed teaching through a real model CLI bridge

A local controlled Atom route test at `b5ccb2b3a` started the objective
without inline teaching. Its scoped teaching context supplied the four
synthetic terms sent to one tool-disabled DeepSeek V4.1 Flash OpenCode Go
call. The returned operation and term values were mapped to the existing
typed request. Atom compiled and calculated USD 131.25, with the exact
lesson ID, revision and digest in the durable snapshot and term receipt.
The fixture, minimal prompt, raw CLI events and passing test are retained
at `/private/tmp/atom-teaching-cli-bridge.cBenMI`.

The test seeded a reviewed lesson and controlled discovery, source binding,
and model transport. It used an explicit bridge for the model's chosen
operation and terms, and fixture-owned column and observation bindings.
It does not qualify Atom's native model routing/build provenance, the
complete teach-to-graduation lifecycle, out-of-scope real-model negatives,
or unfamiliar-task competence across domains.

External-reply follow-up #1194 also passed all 27 focused Python 3.14 tests
at `dc0f07dec`.

### Feature-reference delivery merged

[#1187](https://github.com/rush86999/atom/pull/1187) merged as
`ddb606810` after 17 exact-head required successes. Its squash tree
matches the verified preview. The README text was already on main at
`f92e1b5de`; this merge updated its linked feature matrix and Docker
deployment guide. Fresh main [CI](https://github.com/rush86999/atom/actions/runs/47443427886)
and [Docker](https://github.com/rush86999/atom/actions/runs/47443427862)
were queued separately.

Recomputed clean integration previews against `ddb606810` for #1178 and
#1186/#1188–#1193. Compared with their previous previews, only the two
reference files changed in each tree. Exact preview hashes are retained
at `/private/tmp/atom-agent-cli/verified-previews-ddb606810.tsv`.
Pending hosted checks and final review still apply independently per PR.

### Native local model selected reviewed terms and completed a quote

The fixture's standard durable usage ledger was pointed at its own scratch
database, and the product constructed its normal loopback Ollama client.
On `b5ccb2b3a`, scoped reviewed teaching populated the ordinary assignment
without inline terms. Atom's native compact planner accepted one
`ollama/llama3.1:8b` response and completed one USD 131.25 quote. Read-only
postflight independently checked the served route and accepted transport
identity, applied calculation, and exact matching lesson IDs, revisions
and digests in both the snapshot and term receipt.

The original test exited 1 on a harness assertion expecting source
`model`; the product reported `model_compact` with technical fallback
false. The original log and database remain at
`/private/tmp/atom-native-teaching-accounted.oT4734`, together with the
separate hash-bound independent readback. No duplicate inference ran.
The ledger recorded 2,025 tokens, cost null and reservation uncertain.
This requires follow-through before claiming settled accounting. The
test seeded the reviewed lesson, controlled discovery, used a fixture
identity and did not certify graduation or cross-domain competence.

### Native loopback accounting settlement verified

[PR #1195](https://github.com/rush86999/atom/pull/1195) at `4f5c37b99`
binds local zero-cost accounting to the owning handler's discovered
Ollama route and verifies its available client endpoints are loopback.
The native repeat on the corrected runtime passed. Independent readback
confirmed one USD 131.25 quote, exact reviewed lesson bindings, accepted
Ollama transport identity, and one settled free usage row with 2,031
tokens. Source-bound artifacts are in
`/private/tmp/atom-native-teaching-settled.ELNGl5`. The original uncertain
reservation remains preserved in the baseline world. All 68 physical
attempt accounting controls passed locally on Python 3.14. Hosted checks
and full graduation qualification remain separate.

### Fresh quote values through the native compact planner

At `4f5c37b99`, a synthetic scope with a new customer, three new items,
new quantity/unit values, and USD 11.40 reviewed freight produced
USD 135.40 landed cost and a USD 169.25 quote at the reviewed 20% margin.
Expected values were frozen separately before execution. The fixture
sent no inline teaching terms and used controlled discovery. The native
loopback planner returned the accepted model response. Independent
readback matched the lesson ID, revision, digest and applied calculation,
and confirmed the 2,025-token zero-cost usage row settled. Artifacts are
retained at `/private/tmp/atom-native-teaching-fresh-values.HW2vcr`.

[#1194](https://github.com/rush86999/atom/pull/1194) also includes the
human-answer continuation at `1eda54013`. A forced overlap reproduced
two model adaptation calls in the predecessor. The corrected accepted
reply and human-answer regressions each made one call, preserving the
incomplete state when authoritative source material was unavailable.
All 38 reply, gap and recovery checks passed on Python 3.11 and 3.14.

### Approved freight wait and same-task continuation

[PR #1196](https://github.com/rush86999/atom/pull/1196) at `36731e0f3`
records one targeted freight question and uses the existing idle interval
when compact adaptation attempts a quote without accepted freight. The
original requester can confirm an approved amount and currency. The fact
and question resolution commit together; the resulting quote cites the
question. Tracked tests cover positive and zero freight, wrong currency,
peer refusal, malformed answers, exact replay and changed-answer refusal.
Five selected Python 3.11 checks and 19 Python 3.14 checks passed.

The live baseline at
`/private/tmp/atom-native-teaching-scope-negative.IUtM2q` withheld the
out-of-scope lesson and wrote no quote, but recorded no question. The
candidate's native rerun encountered an Ollama runner failure. The
corrected continuation is supported by controlled proposal transport,
including the original requester and durable result path.

A provisional local join with #1194 is `6d37dc49f`; the relevant
freight and overlap cases passed there. The current #1186 joint preview
conflicts in the assignment route test file where both candidates add
coverage. Preserve both test groups during eventual integration.

### Governance cache performance reproducibility

Ran the existing public `scripts/benchmark_governance.py` on byte-verified
files exported from main `ddb606810`, using Darwin x86_64 Python 3.14.7.
Five batches of 200,000 operations per mode measured median warm-hit
throughput of 2,026,610 lookups/sec and median empty-cache misses of
3,201,992 lookups/sec. The 2,000 sampled calls per mode measured p99 of
667 ns and 458 ns respectively, with timer overhead included. Hit/miss
counts and loaded file identities passed validation. The raw report is
retained at `/private/tmp/atom-governance-perf-current.0uGop0/current.json`.

This reproduces the current public cache-only procedure. It does not
measure API, full governance checks, cold startup or production
throughput. Neither the historical claim score nor the current README
was changed based on this microbenchmark.

### Personal Edition API benchmark and draft reconciliation

[PR #1198](https://github.com/rush86999/atom/pull/1198) at `4d27cb207`
replaces the outdated permissive governance latency check with 30 real
allowed decisions through the mounted API in the default Personal Edition
workspace. The fixture preflights blocked and missing-agent outcomes.
Four selected benchmark cases passed on both interpreters. Measured median
was 7.37 ms on Python 3.11 and 7.87 ms on Python 3.14, with SQLite and an
injected identity. This change is test-only.

The separate real-workspace finding is still open: the route builds the
governance service in the default workspace. The original failure and
trial patch are retained under `/private/tmp/atom-governance-*`. The trial
passed the real-workspace benchmark and failed 13 of 20 selected route
regressions. Before submission, verify current-actor scope, shared registry
compatibility, service-session lookup and the existing response contract.

At main `ddb606810`, #1116 has 68/76 changed paths identical, #1114 has
48/60, and #1101 has 48/59. All three have remaining code or contract
differences. Leave them open pending path-by-path reconciliation.

### Elapsed trial and model-review readback

At 23:52 UTC on December 4, the retained elapsed trial database matched the
original first-wait receipt byte for byte. The first answer remains gated
until December 5 at 19:07:13.570631 UTC. This trial exercises receiving and
invoice evidence in the same assignment. The supplier quote browser
candidate #1186 is separate.

A single tool-denied DeepSeek Flash request through OpenCode Go reviewed
fictional control design. Its strongest controls were to require the
persisted price to survive process restart without fetching it again,
then check exact quote readback after a publish acknowledgement is lost.
The existing elapsed harness already checks repeat delivery before the
second response, zero adaptations while waiting, and one final result.
The quote-specific price reuse and publish readback should be checked
where the actual quote path exposes those boundaries. The model review
asserts no product result. A parallel single ZCode GLM-5.3-Flash request
ended with `project_token_login_failed`; no reply or fallback was used.

### Supplier quote fresh-process and final-reply controls

[PR #1199](https://github.com/rush86999/atom/pull/1199) at `abe529af9`
is a test-only stack based on #1186 at `9d15e78ae`. The fresh child API
process takes the original lead-time reply through the public route. It
uses the same scratch SQLite database, with the initial process idle,
and controlled proposal transport. The quote result cites the exact
persisted price reply ID and material digest. Replaying the final reply
through the direct or controlled Outlook path leaves the single quote
result, delivery record and DOCX bytes unchanged. Six focused tests
passed on Python 3.11 and 3.14. The test has no elapsed-time or live
provider delivery claim. Retarget after #1186 and qualify exact-head CI.

### Documents and mini-app merge readback

[#1188](https://github.com/rush86999/atom/pull/1188) merged as
`8f218f8059d2b2598f11ec35e0a58174d7741232` after all 17 required checks
passed on `abd5150e6`. Its tree `91be47dd4f36d81d65ad8f2bc1ef57f1920c54b5`
matches the reviewed integration preview. This brings the offline
Documents delivery to main.

[#1178](https://github.com/rush86999/atom/pull/1178) then merged as
`0dcdeb554eea1a546bb7a37e0856b89940619fb5` after all 17 required checks
passed on `24114ab78`. Recomputed the merge preview against
`8f218f805` using the original common ancestor. The candidate binary
patch was unchanged and the merged tree is
`bf2c0b1887167613fdcd1ad47dafc064b87b5852`. Use this main for subsequent
previews. Whole-product acceptance remains open.


### Next integration previews on main `0dcdeb554`

Each preview merges the pinned candidate from its original common ancestor
into current main. Compared with the previously verified preview on
`ddb606810`, all ten binary patches are identical. The preview table
records local verification only. Every merge still requires the exact
head's trusted required checks and the current main parent.

| PR | Candidate | Preview tree |
| --- | --- | --- |
| [#1193](https://github.com/rush86999/atom/pull/1193) | `b5ccb2b3a` | `bdb72a963cc0220c4860730b10d578a030fd14d5` |
| [#1192](https://github.com/rush86999/atom/pull/1192) | `9a2a39710` | `76703c70f285b845f14bb3254177d73fa6db1f45` |
| [#1191](https://github.com/rush86999/atom/pull/1191) | `580a1b376` | `50b7cf493a5991728724bc8355cda3e4f98579f5` |
| [#1190](https://github.com/rush86999/atom/pull/1190) | `999f43729` | `75556c1a711b6ca1b073329b79b0420a0d4338c5` |
| [#1189](https://github.com/rush86999/atom/pull/1189) | `bd8453963` | `5da38faea2ab00585dafdb4a63b99b180dfc5235` |
| [#1186](https://github.com/rush86999/atom/pull/1186) | `9d15e78ae` | `ab93cb213394d2614100dbe704fcc28dde64115b` |
| [#1195](https://github.com/rush86999/atom/pull/1195) | `4f5c37b99` | `271c69abb3c0283a3387c4bd9c385177fc15d4e2` |
| [#1196](https://github.com/rush86999/atom/pull/1196) | `36731e0f3` | `47b4280c967537d5ae9d07b7ef96d7bca218bd9d` |
| [#1197](https://github.com/rush86999/atom/pull/1197) | `9cb641c31` | `f1fe4dc74194eb0409820c09c842dbb4c0675730` |
| [#1198](https://github.com/rush86999/atom/pull/1198) | `4d27cb207` | `6089a46f1661ba5f7350c0ae1111ca4caa744268` |

The docs accuracy PR #1197 showed an overall success rollup from only
GitGuardian and Docker. Its existing [CI run
47449023810](https://github.com/rush86999/atom/actions/runs/47449023810)
is pending, so keep it open and reuse that run. The governance follow-up
[#1200](https://github.com/rush86999/atom/pull/1200) remains stacked on
#1198. The candidate mounts the real API with controlled identity and
SQLite and verifies the default and named workspaces, a local
autonomous read, shared Student access, the existing shared autonomous
guardrail refusal and peer scope refusal. Python 3.14 selected tests
passed 5/5. Python 3.11 passed 12 with the same 10 baseline failures.

### Product-goal evidence at main `3187c6986`

This readback follows the 18-goal order in the [original audit](APP_COMPLETION_REQUIREMENT_AUDIT_2026_11_07.json), whose Git blob at this main is `72a4b7072f613fc3fc0b9bb528eca1b6794fb922`. It records bounded evidence and the work needed to extend it. The original 143 claim identities, historical 111/123 result and `app_complete: false` still stand.

| Goal | Verified scope and next acceptance boundary |
| --- | --- |
| Setup and ordinary account use | Onboarding, account return and protected deep links have controlled browser evidence. #1184 qualifies the installed Personal Edition wheel. Broader account and fresh-machine journeys still need source-bound readback. |
| BYOK and suitable model selection | Controlled routing and a real local-model quote establish specific routes. #1195 is in review for zero-cost loopback budget settlement. Held-out selection and independent provider quality remain open. |
| Authorized common data and search | #1188 merges offline TXT upload, open, export and controlled reindex. The core profile still defers search UI. Broader formats, grounded answers and connected-source breadth require their own verification. |
| Spreadsheet and calculation | #1185 merges reviewed gross margin in ordinary quotes. #1186 merged verified supplier price and lead time continuation. The fresh local-model quote controls exercised authorized worksheet selection with an equal-valued distractor on the #1195 candidate. Full-population accuracy, formula coverage and different source types remain separate. |
| Canvas and editable outputs | Canvas and verified Office outputs have bounded evidence. #1178 merges the authorized mini-app callback route. Compound effects and further ordinary reopen, edit and export require exact readback. |
| Teaching and reusable agent capability | #1170 covers teach, review, promotion and reload. A real local model applied one reviewed lesson to fresh inputs. Transfer across broader tasks, retained competence and earned autonomy with domain exceptions are open. |
| Assessment and unfamiliar work | Controlled multi-domain cases exercise adaptation. Local-model quote and procurement runs on the #1195/#1206 integration tree exercise named sheet and exact purchase-order selection with equal-value distractors. #1204 tightens the held-out evidence verdict. The reused fixtures do not establish unseen graduation qualification. Retain held-out tasks with independent scoring and provenance. |
| Durable employee objectives | Accepted task identity, readback, cancellation and wait recovery have bounded evidence. #1193 and #1194 address concurrent continuation and startup ownership. Multi-worker and broader live recovery remain open. |
| Runtime configured-budget enforcement | Existing runtime enforcement has controlled tests. #1195 adds the local zero-cost settlement evidence at its candidate. Concurrent settlement, degraded dependencies and provider accounting remain open. |
| TASK-WAIT-01 long tasks pause/resume | #1163 preserves a real 48-hour single wait and #1183 tests repeated waits across separate processes. #1186 merged supplier continuation. The fresh-process #1199 follow-up verifies the saved supplier price and exact final-reply replay locally and awaits its own hosted checks. The separately elapsed repeated-wait trial and live external reply qualification remain open. |
| Documents, presentations and email drafts | Verified document open/export and controlled Office artifacts exist. Provider draft readback, presentation round-trip breadth and authorized external delivery remain separate. |
| Repeatable workflows and schedules | The scheduled approval join and fresh scheduler process cover bounded paths. #1189 merged persistent scheduler storage for a fresh Compose install. More workflow families, production persistence and sustained worker operation remain unqualified. |
| Fleet, goals and background work | Governed fleet decisions and outcome joins have controlled evidence. Broader served-model performance and worker recovery remain open. |
| Direct mutations and whole-app ORACLE | Accepted families bind exact operation, authority and readback. #1178 extends guest callback routing. Remaining mutation families need route-level evidence before whole-app closure. |
| Remaining exposed application | Core profile journeys and deferred-link guards have browser and test evidence. Enabled surfaces still require primary-action and durable-readback coverage. |
| Installation, compatibility and operations | #1184 qualifies installed wheel runtime and #1154 records isolated named PostgreSQL restore. #1189 merged persistent Compose configuration with modeled host restart evidence. The merged supplier source at 3187c6986 passed Docker Build; full main CI still awaits results. Production failover, soak and mobile remain open. |
| Performance and comparative promises | The public governance cache procedure was rerun, and #1198 checks actual route decisions in a controlled fixture. #1197 removes unsupported figures. #1198 awaits the final aggregate gate and its #1200 workspace-scope follow-up is stacked. End-to-end load, production throughput and comparisons remain unverified. |
| Profile breadth | Verified core behavior governs published claims. Full-profile breadth, hosted expansion and mobile are separate from current core acceptance. |

Current web priorities are exact-head integration, repeated elapsed continuation, held-out agent competence and closure of remaining high-risk mutation families. Mobile stays behind web completion.

### Mini-app source-bound regression after #1178

Verified on `0dcdeb554` that `mini_app_run` forwards the reserved
operation ID and has a registered Oracle verifier. The verifier reads the
original result, state revision, current controller, record digest and
published assets as applicable. Its blob is
`fc8de1c655cd033018b735dc7db62f7feb463a5b`. The earlier pre-implementation
note about a missing verifier is historical.

The mini-app callback, dispatch, authority and recovery files exercised
from `24114ab78` match their main Git objects. In Python 3.14, 101
of 103 selected tests passed in the restricted run. The two Unix socket
twins were refused by the host environment before the callback exchange.
Both passed when rerun with local socket access. The selected suite
includes process exit after commit with state and records, with and
without assets, and original-receipt replay. The guest is controlled and
the process-recovery harness denies internet sockets. No live provider
side effect or production worker qualification was exercised.

Local logs are `/private/tmp/atom-main-mini-app-callback-regression-314.log`
and `/private/tmp/atom-main-mini-app-callback-unix-socket-314.log`.

### Combined employee continuation check

Diagnostic branch `codex/diagnostic-employee-continuation-combined-20261205`
at `abc63cb12` joins #1186, #1193, #1194, #1196 and #1199. The only
manual conflict resolution retained both independent appended route
test groups. Eleven tests passed on each of Python 3.11 and 3.14.
They cover supplier price and lead-time receipts, the fresh-process
quote and final reply replay, owner-confirmed freight including zero,
and one continuation when source or human reply handling overlaps
startup recovery. No live transport or service models were used.

On main `0dcdeb554` the preview tree is
`b9e70fca7e152a74b455995a3d9400faf52822fd`. Its application patch
equals the binary patch exercised from `ddb606810`. This is a
combined regression checkpoint, with the existing PR order and exact
required checks still governing each delivery.

### ORACLE inventory refresh on main `0dcdeb554`

The existing AST scan over committed `backend/api` and
`backend/integrations` Git objects found 866 mutating route declarations,
383 matching the high-risk rule and 313 provider write-like methods.
The complete route/method identity sets match the prior scan at
`252a8b68f`. This is a static count of declarations and method names.

The maintained registry-only command loaded 94 default actions. All 27
declared mutations have registered verifiers (17 local and 10 external),
including `mini_app_run`. The registry, connected action declarations,
Oracle code and inventory generator match main. This count establishes
registration. Runtime effects must still be qualified by family.
The locator `/private/tmp/atom-agent-cli/oracle-main-0dcdeb554-path`
points to the retained route sets, delta and registry JSON.

The typed spreadsheet write family has a real authenticated cell-save
test with fresh API and audit readback. `add_chart` currently creates an
audit snapshot and generates a fresh chart ID on each call. Before
qualifying that write, identify the ordinary producer and exercise the
existing policy for exact operation identity, stale material and durable
readback. Preserve legitimate distinct charts with identical contents.
Whole-app ORACLE remains open.

### Typed spreadsheet chart recovery

[PR #1201](https://github.com/rush86999/atom/pull/1201) at `5b209f898`
repairs the mounted, authenticated chart append route. The client may
provide an `operation_id`. The existing Canvas authority claim and
Canvas audit table bind that operation to the original actor, scope,
chart material and receipt. A replay returns the verified chart from
the current spreadsheet; changed material conflicts. A distinct ID still
creates an intentional duplicate. Legacy calls without an ID remain
independent chart additions.

The prior source created two chart IDs on an identical operation replay.
At the exact submitted source, the route selection passed 20 tests on
both Python 3.11 and 3.14, including a failure raised after commit and
recovery from a fresh authenticated client. An independent SQLite
two-request probe produced one chart and one receipt for the same
operation pair, and one chart and receipt for each distinct operation
in the second pair. The final store held three charts and three
receipts. Probe code and output are retained at the path in
`/private/tmp/atom-agent-cli/chart-concurrency-path`. The existing CI
step includes the tracked chart test file. Hosted checks and browser
producer integration remain separate.

The #1201 checkout passed the broader authenticated Canvas authority,
sheet route and durable persistence selection: 37 tests on Python 3.11.
Its chart-specific operation ID is an API contract. The current
`CanvasPanel` and chat Canvas host edit sheet rows through the generic
verified Canvas PUT; neither calls the chart append endpoint. A
browser run of the existing sheet editor would exercise the generic
save path. The next web recovery slice should bind that real save
intent to the generic route's existing operation ID and exact prior
audit, with a lost-confirmation readback test before expanding to other
Canvas types. The latest main Docker run [47451830460](https://github.com/rush86999/atom/actions/runs/47451830460) passed; main CI remains queued.

### Guarded spreadsheet save in the web editor

[PR #1202](https://github.com/rush86999/atom/pull/1202) at
`fc03340e2ffe1a6c0b4e5cefc2aa8ce95ef66e25` adds one read-only
recovery of the original save. The mounted browser test used the
ordinary Next Canvas sheet, a controlled authenticated identity, the
real Canvas router and scratch SQLite. It edited a cell, let the
guarded PUT complete successfully on the server, and discarded the
successful response. The editor issued a GET with the submitted
operation ID, received the same verified audit ID, and showed Saved.
After reload the edited value remained in the UI, current Canvas and
audit. There was one PUT and one appended update audit.

The guarded save binds the original prior audit. A missing or stale
receipt preserves the unconfirmed state. The mounted backend suite
passed 49 tests on each Python interpreter and focused Jest passed
31 cases. This browser run does not qualify other Canvas types, live
authentication or hosted checks. The harness, database and logs remain
in `/private/tmp/atom-web-canvas-browser.Yo2BXq`. Browser test SHA-256
`f1d3e5a6c394df88db7a4b90dc927deeafbc3478ddfa8e61d1b14393b857b7ae`.
Proof JSON SHA-256
`b3fce817d71fee49b0ef7221d1aae57421cc5ddfb198677a4c78bb93b54bc21e`.

### Hold #1202 for the superseded-save browser case

The earlier successful browser recovery at `fc03340e2` still holds for
a receipt that remains current. A separate ordinary sheet case committed
the original edit, committed a newer authorized edit, and dropped the
original save response. The exact recovery GET correctly returned 404
and did not write again. The editor retained the original typed value
but displayed Saved. Do not merge #1202 until that visible state is fixed
and both browser cases pass.

The trace shows CanvasPanel adopted a new binding and advanced its
autosave generation from 1 to 2 during the in-flight save. The eventual
typed nonretryable error belongs to generation 1, so the hook ignored
it. A direct blocking call guarded by the old binding also did not
apply. The unpushed experiment `aef57465b` is superseded. Work is based
on the unchanged PR head in `codex/web-canvas-stale-generation-20261205`.
Next capture the adopted frame's revision and value to distinguish an
actual authoritative refresh from a duplicate or incomplete frame.

Original failure, fixed-seed control, instrumentation and frozen
SQLite/logs remain in `/private/tmp/atom-web-canvas-stale-browser.6V0UdF`.
The random-seed setup error preceded all browser work. Only inactive
generated Next output was reclaimed. The PR head was not changed.

### Superseded spreadsheet browser case repaired

[#1202](https://github.com/rush86999/atom/pull/1202) advanced to
`7aedacdd6cd89a6d861c395f0d36a94c369e784c`. The frame trace showed
the same `original-sheet-audit` revision returning with the typed
draft value because the editor shallow-copied the grid and changed a
shared nested row. Both spreadsheet hosts now copy the edited row.
The new Jest regression proves the authoritative frame stays unchanged
and a repeated frame preserves the pending local edit.

Both real Next browser controls passed at the new exact head. A current
receipt returns the original audit and preserves one edit after reload.
A superseded receipt returns 404 and the editor displays the unconfirmed
status, retains the local edit until reload, then shows the newer saved
value. The stale case sends one original browser PUT and its database
contains exactly the original and newer audit rows. Focused Jest passed
32 tests and TypeScript checking passed. The patch adds no backend
changes over `fc03340e2`. Fresh hosted required checks are pending.
The earlier browser hold is resolved at this head only.

The two logs and proof JSONs remain under
`/private/tmp/atom-web-canvas-stale-browser.6V0UdF` in
`pytest-immutable-negative` and `pytest-immutable-positive`.

### PostgreSQL qualification for #1203

[#1203](https://github.com/rush86999/atom/pull/1203) at `731d9298e`
applies the selected email thread before the evidence audit cap. Both
local Python route suites passed with SQLite. A local isolated
PostgreSQL 14.24 attempt stopped during `initdb`: the host refused the
initial System V shared-memory segment. No database server or runtime
test started, and no host settings were changed.

The additional hosted [run 47457100241](https://github.com/rush86999/atom/actions/runs/47457100241)
is executing `abf88fe4b` on PostgreSQL 16. The entire backend tree
matches `731d9298e`. The diagnostic checks JSONB, 201 unrelated audits,
exact-limit coverage, an actually truncated selected thread, and
withholding after an authorized statement changes. Verify the artifact,
executed source and terminal result before claiming PostgreSQL runtime.
The diagnostic branch is separate from #1203 and does not deploy.

Supplier continuation #1186 now has 16/17 required checks passing.
The final [backend aggregate](https://github.com/rush86999/atom/actions/runs/47435219761/job/145471336983)
is queued. The updated exact merge guard is
`/private/tmp/atom-agent-cli/pr1186-on-0dcdeb554.zsh`.

### Draft duplicate reconciliation on current main

Checked all 12 open drafts against main `0dcdeb554`. GitHub's paginated
changed-path lists included old names for renames. The local Git tree
comparison included blob identity and file mode, and compared missing
paths explicitly. Every draft retained a difference, so none was closed
as an exact duplicate. #1109 is nearest at two different paths out of
eight. #1106 has four out of 25 and #1103 has five out of 32. Preserve
their candidate trees until the existing integration evidence accounts
for those differences.

The per-path result is
`/private/tmp/atom-agent-cli/draft-reconciliation-0dcdeb554.json`.
Learning's PostgreSQL service started in run `47457100241`; dependencies
were still installing. The supplier aggregate `145471336983` remained
queued. Neither result was promoted from a partial green state.

Learning diagnostic 47457100241 completed with a driver error before
query execution. The generic PostgreSQL URL selected `psycopg`, while
the project requirements install `psycopg2-binary`. Diagnostic
`5fe83412a` explicitly selects `postgresql+psycopg2` and fetches enough
commit history to verify the original backend tree. The unchanged
product code remains at #1203 `731d9298e`. Follow the new exact hosted
[run 47457633537](https://github.com/rush86999/atom/actions/runs/47457633537);
PostgreSQL behavior is still unverified.

### Open pull request reconciliation at main 0dcdeb554

GitHub listed 16 active PRs and 12 drafts. For each active PR, the paginated changed-path list (including previous paths for renames) was compared at the exact head and main using Git path, mode and object entries. No active delivery was already represented on main. No two active deliveries had the same changed-path set and final entries. The earlier 12-draft reconciliation at the same main checkpoint also found outstanding differences in every draft. No closure was warranted.

The supplier reply replay aggregate job 145471336983 and the corrected PostgreSQL selected-thread proof run 47457633537 were both still queued at 00:56 UTC on December 5. Their product acceptance remains pending hosted evidence.

### Scheduler storage and architecture documentation on main

PR #1189 merged as b4f7b0e3a on 0dcdeb554. PR #1190 merged as 07551cf4c on b4f7b0e3a. Both ran all 17 trusted required checks on their exact submitted heads, had no unresolved review threads, and their resulting Git trees matched the reviewed previews. The scheduler repair advances fresh Compose persistence. The documentation update advances the architecture reference. Post-merge checks were queued at readback.

On main 07551cf4c, the exact binary patches for #1186, #1191, #1192, #1193, #1195, #1196, #1197 and #1198 matched their reviewed previews on the previous main. Their new merge trees are recorded locally in /private/tmp/atom-agent-cli/verified-previews-07551cf4c.tsv. All eight remain subject to their own hosted gates. 

### PostgreSQL learning evidence proof

Hosted PostgreSQL 16 run 47457633537 passed job 145475005956 on diagnostic commit 5fe83412a, whose backend tree matches the exact #1203 product source 731d9298e. The retained artifact records that 201 unrelated audit rows did not hide the selected thread, an exact-limit result was distinguished from an actually truncated result, and a changed source statement was withheld. This qualifies the selected-thread query in PostgreSQL. The stacked product PR still needs its own main-target checks.

### Stacked follow-up merge previews

Against main 07551cf4c, simulated each verified parent squash and checked its successor's full binary patch against the successor's current GitHub base. All four matched exactly: #1199 after supplier reply #1186 (two files), #1194 after continuation ownership #1193 (two), #1200 after governance benchmark #1198 (three), and #1203 after learning source screening #1192 (two). The local preview record is /private/tmp/atom-agent-cli/stacked-retarget-previews-07551cf4c.tsv. Retarget each only after its parent lands and recheck the real merged tree before accepting fresh main-target CI.

### Canonical documentation fragment verification

On main 07551cf4c, all 23 local Markdown fragment links across the seven canonical entry documents resolve to heading IDs or explicit named anchors emitted by GitHub's Markdown renderer. This includes the README entry points, worked-example teaching link, long-running-task goal link, and graduation navigation. The exact-target record is /private/tmp/atom-agent-cli/canonical-fragment-links-07551cf4c.json. This check covers internal anchors. External link availability and the remaining technical-claim review are separate documentation acceptance work.

### Supplier continuation on main and follow-up CI

PR #1186 merged as 3187c6986 after 17 exact-head required checks. The resulting tree 1c3c89d05ba7780e8b14c369ae736a71d4b70ac9 matched the reviewed preview. PR #1199 now targets main at head 3c1c5952c. Its two-file process-restart test patch is byte-identical to its original patch against #1186. Its fresh main-target CI 47459433609 and Docker 47459433906 both bind that exact head. Post-merge main CI and those PR runs remain pending.

The supplier merge overlapped the assignment route fixture in #1191. Resolution head 600aa2427 retains main's supplier controls and applies only the test schema cache to current main. Fresh CI on that exact head is required.

### Continuation integration after the supplier merge

The exact #1193 integration tree on main 3187c6986 is 98ecc0bab08aa30a8d7b0588d780042b627d2b76. The supplier change alters diff offsets and blob identities only; #1193's full textual hunks match the preceding preview. On the archived integration tree, Python 3.11 passed all 10 selected tests covering process recovery and the supplier quote controls. The first attempt hit pytest's local socket restriction before collection; the loopback-enabled rerun finished. Full hosted gates are still required. The #1196 freight conflict resolution at 13a2a0872 retains the merged supplier assertions and its original freight tests, with fresh hosted CI queued.

The #1196 resolution 13a2a0872 passed both owner-freight and all five supplier-reply cases together on Python 3.11 and 3.14 (seven each). The archived source and separate test logs remain indexed at /private/tmp/atom-agent-cli/freight-integrated-world. This confirms the two continuation paths coexist on that head with controlled proposals and transport. Hosted main-target CI remains required.

### Remaining stacked integrations on supplier-enabled main

On main 3187c6986, rebuilt the predicted squash trees for #1193, #1198 and #1192 and confirmed their respective successors #1194, #1200 and #1203 retain all original binary patch content. Changed Python files compile on those predicted trees. The checks bind each parent and successor SHA and the predicted trees in /private/tmp/atom-agent-cli/stacked-retarget-previews-3187c6986.tsv. Retarget remains contingent on each real parent merge and matching tree.

The refreshed #1191 fixture at 600aa2427 passed all five current supplier quote cases on Python 3.11. Local results are indexed at /private/tmp/atom-agent-cli/assignment-fixture-main-world. Exact-head hosted runs 47459321504 and 47459321718 were queued.

### Held-out model evidence verdicts

PR #1204 head 52a8a2a8c fixes three independent acceptance gaps: empty served-provider lists no longer satisfy the local-model requirement, benchmark opt-in survives an unavailable producer, and opt-in finish requires a recorded passing receipt. The full finish command with controlled HTTP and receipt responses returned exit 1 for empty provenance, a refused receipt, and a recorded failure. It returned exit 0 for a recorded passing receipt and for an intentionally non-benchmark run with local provenance. Python 3.11 and 3.14 produced identical verdicts. Baseline 3187c6986 incorrectly returned 0 in all five cases. Exact local probe and result files are indexed at /private/tmp/atom-agent-cli/heldout-route-proof-world. Hosted CI 47463158030 and Docker 47463158063 were pending at readback.

One OpenCode Go DeepSeek Flash request on fictional data proposed an independent evidence control: current and stale source records give the same value, so the verifier checks the exact authorized source and rejects stale material even when arithmetic matches. The external review had tools denied and no fallback. This is a test design, not a new graduation result. It does not change the frozen two-domain benchmark manifest.

### Reference link availability on supplier-enabled main

The seven canonical entry documents on 3187c6986 have 271 resolving local path references. All 23 unique HTTP(S) targets responded successfully in the bounded availability check. The README demo GIF rejected HEAD but returned HTTP 206 with image/gif when read with a one-byte Range request. Records are indexed at /private/tmp/atom-agent-cli/canonical-local-links-3187c6986.json and /private/tmp/atom-agent-cli/canonical-external-links-3187c6986.json. Availability is point-in-time and does not verify the factual content of target pages.

### Fresh local-model quote after scratch ledger repair

The initial fresh quote attempt on main 3187c6986 was blocked by an uninitialized usage ledger and the harness's 16K model context, below the 32K planning requirement. The isolated replay used the verified #1195 integration tree 74c626fa13bd58bde437500ee55a109e158e5550, a fresh scratch SQLite schema including the existing accounting tables, and the installed Ollama Llama 3.1 model with 32K runtime context. The product API completed a model-proposed internal quote for USD 102.05. The durable workbook step read Current Prices even though the equal-valued stale sheet came first, and the durable assignment recorded one read-only and two local effects. Two Ollama usage rows settled at USD 0.00. The frozen input and replay locators are under /private/tmp/atom-agent-cli/fresh-graduation-inputs-world. This is one positive with an explicitly authorized sheet. Reordered and missing-source twins, procurement and graduation remain to be exercised.

The three fresh quote variants now have durable readback on the same #1195 integration tree. Both workbook orders completed the internal USD 102.05 quote and read the specifically authorized Current Prices sheet. When that sheet was absent, the model proposed a read of it, and the assignment remained waiting for the missing worksheet without a calculated quote or external effect. The five total Ollama calls settled free at USD 0.00. Readback includes each SQLite WAL; an initial immutable-mode query omitted committed WAL state and was superseded by a read-only WAL-aware query. The response hashes and scratch database locators are in quote-verified-summary.json under the fresh qualification world. The case verifies compliance with explicit source authorization; independent source discovery, procurement and graduation remain separate.

### Fresh procurement negative and restart boundary

On the same local-accounting integration tree, the fresh procurement case used a supplier receipt for the wrong purchase order with the correct numerical quantity. The product read those documents but opened a receiving wait for the intended purchase order and produced no reconciliation. Adding the authorized document was accepted and the original wait persisted across process restart. Submitting the response to that exact correlation applied the wait response, after which the assignment blocked with a recorded provider failure and no reconciliation. This is a passing wrong-source control and a negative positive-path result. Both phases are retained under the fresh qualification world using procurement-product-locator and procurement-resume-locator.

On the combined #1195/#1206 tree 8d72a2d4a2f1cc6157ba9246c6f42cb239363a05, a SQLite backup of the original stopped procurement world replayed the same assignment through the advance route. A served local-model proposal bound invoice source-2, purchase-order source-1 and matching receiving source-4. One verified local reconciliation produced USD 113.30 and the business criteria reported satisfied. The assignment still reported blocked because the preceding build had already persisted an open ambiguity gap. The original negative world is preserved. The copied-world results are indexed by procurement-fixed-locator. A fresh positive journey and treatment of the retained obsolete gap are still open.

A fresh assignment on the same combined #1195/#1206 tree completed through the product objective route with both the wrong and correct receipts initially present. The PO and matching receiving record had the same quantities as their synthetic decoy. The durable verified reconciliation used source-2 (invoice), source-1 (purchase order), and source-4 (matching receipt), excluding source-3 (wrong order). It returned USD 113.30 with completed assignment status and read-only/local effects. The scratch ledger showed seven settled Ollama usage rows at USD 0.00. This is a fresh assignment on the already frozen test material that was previously seen in the recovery run. It verifies positive behavior after repair and does not count as a new unseen benchmark or fix the stale gap in the original assignment. Evidence is indexed by procurement-fresh-positive-locator.

### Procurement gap settlement and merge preview

PR #1206 head 605d8b893 combines distinct purchase-order role selection with exact settlement of an obsolete invoice ambiguity after verified reconciliation. The copied same-task API replay completed with the original USD 113.30 result and operation ID. The only question state change was the matching open ambiguity becoming resolved. All eight focused tests passed in each of Python 3.11 and 3.14. Wrong invoice, genuine missing receiving evidence, an already claimed question and unverified reconciliation are covered by the added scope regression. The runtime and readback are indexed by procurement-gap-proof-world and procurement-gap-locator.

The verified candidate tree on main 3187c6986 is c14db452c81f4e9b8ef0272b3e4cf905b679287e. A combined preview with the pending durable continuation #1193 also composes cleanly at ebe33f101247b8a032b1f15600c0ee60cd400aa9. Full hosted checks remain required. The combined preview is a Git integration check, with separate runtime evidence for the procurement fix.

### Governance benchmark merge and pending integration

PR #1198 passed all 17 trusted required checks and merged as 07d4e87c2 on 3187c6986. The squash tree 1744475f33aaf47ba0bc409342d4d7644a403f15 matched the reviewed preview. Main CI 47467447107 and Docker 47467447176 were queued. The workspace-governance follow-up #1200 now targets main at 55ce8c52c with its original three-file patch and fresh runs 47467479069 and 47467479085.

Against 07d4e87c2, verified exact binary patches and merge trees for 13 main-target candidates, including both Canvas save/recovery slices, and both remaining stacked follow-ups after their expected parents. Local evidence is recorded in verified-previews-07d4e87c2.tsv and stacked-retarget-previews-07d4e87c2.tsv under /private/tmp/atom-agent-cli. The learning aggregate 145491043323 remains queued.

The exact combined #1193/#1206 preview dbfc2ef8079dc13227ec9690b74da0d91b5eeec2 passed 13 process-recovery and procurement-selection tests on Python 3.11 and 3.14. Logs are indexed by /private/tmp/atom-agent-cli/procurement-continuation-join-world. The two hosted continuation aggregates #1192 and #1193 are still queued. #1205 and #1206 now select their quote-source and procurement regressions in required CI. #1204 adds passing and refusing receipt verdict assertions to the already required intake suite, which passed five tests per interpreter.

### Learning source screening on main

PR #1192 passed all 17 required checks and merged as 7ccd41f61 on 07d4e87c2. The squash tree f240e16b799f7bcb2d2a5d4d4ae464d9dfdfd7c3 matched the verified preview. Post-merge main CI 47468243454 and Docker 47468243400 were queued. The PostgreSQL-tested follow-up #1203 now targets main at ffa8251c6 with its exact original two-file patch and fresh hosted runs 47468275889 and 47468275931.

Recomputed all 13 current main-target previews with byte-identical patches on 7ccd41f61. The remaining continuation follow-up #1194 also preserves its exact patch in the expected #1193 parent tree. The local preview files share suffix 7ccd41f61 under /private/tmp/atom-agent-cli. The #1193 aggregate 145508449345 remains queued.

### Receiving type and fresh procurement continuation

PR #1206 at 11b12bfd8 binds an invoice receiving wait to quantity, including historical leads with a mismatched model-selected type when the existing exact procurement requirement binds the same correlation and PO. Fresh testing showed the matching source automatically triggered one verified USD 113.30 reconciliation. The old wrongly typed response replay preserved its refusal; a new correlated synthetic reply completed the same assignment and retained the original reconciliation operation with no added model usage. Source-selection and compact-adaptation tests passed 23 each on Python 3.11 and 3.14. Exact main preview on 7ccd41f61 is cfd82353bf6d9267d56662040dbcc6ad79f9237d. The controlled lifecycle verifies the original material retained around a modeled restart. Hosted checks and genuinely unseen qualification are still pending.

The full #1193/#1194 continuation stack and #1206 receiving repair were tested together on integration tree d426e9cfe92016e29f4f6069efa0423491143f58, based on main 7ccd41f61. External fact identity, real process restart and receiving/source-selection controls passed 27 tests on Python 3.11 and 27 on Python 3.14. This is a checked integration preview; the individual hosted merge gates remain required. Logs and the tree identity are indexed at /private/tmp/atom-agent-cli/continuation-full-procurement-world.

### Durable source continuation merge and independent quote negative

PR #1193 passed all 17 trusted required checks and merged as 75da28456 on 7ccd41f61 with tree 85f2838158a0792631ccfbd2f028144678bafa35. The follow-up #1194 now targets main at 271f21c36 with its exact original patch and requires fresh hosted checks.

A separate fresh synthetic quote used three authorized current, superseded and similar-item sources at the same price. The objective specified the exact item and supplier and excluded superseded entries without naming the file. On the #1195 accounting integration tree, the local-model run completed with the numerically correct USD 84.45, but durable quote-lines depended on source-1 (superseded) rather than source-3 (active exact item). This is a failed source-selection trial despite correct arithmetic. Four Ollama calls settled at USD 0.00, with read-only and local effects. The frozen input, verifier expectation, product response and SQLite source binding are indexed by quote-independent-locator under the fresh qualification world.

### Local accounting merge and independent quote source replay

PR #1195 passed all 17 trusted required checks and merged as ac976d12b on 75da28456. The merged tree 5587ea3e33f9cbeb5c45d5fea6d640b637428c39 matched the verified preview. Post-merge CI 47470975301 and Docker 47470975313 were queued.

PR #1207 on the combined tree f2dbeb3f121ed8f68610f52fb797cde4848d510a replayed the frozen independent-source quote through the normal objective API. Both the failed baseline and repaired run returned USD 84.45, but the durable mapper dependency changed from superseded register-k.xlsx to the exact active register-p.xlsx. Each run used four settled local Ollama calls at USD 0.00 and had no external effects. The original negative remains retained and the replay is not fresh held-out qualification. The frozen inputs and separate verifier expectations index the positive via quote-exact-active-locator.

### Mixed price registers, merge queue, and elapsed continuation (December 5 UTC)

[PR #1207](https://github.com/rush86999/atom/pull/1207) is open at `12803c1d042b1a19c695be52026b126e9b577f71`. The compiler and mapper share the item, supplier, and active-status selection. A mixed register can supply a quote when there is one qualifying row in the verified evidence. Multiple qualifying rows or a missing match stop the quote. The assignment-executor regression used a mixed register with a superseded price and a different item priced in CAD. It calculated USD 220.00 and retained row 4 as the selected source. The focused suite passed 26 tests on Python 3.11 and 26 on Python 3.14. This is a controlled regression, with hosted checks still required for the current head.

All 13 non-draft PRs integrated cleanly in local previews against main `ac976d12b706e5f7212fada8d868d2cbbbbd6b6f`. Ten retained identical diffs and #1196, #1199, and #1206 retained identical changed hunks in their integrated contexts. The exact heads, bases, and candidate trees are recorded in the local `verified-previews-ac976d12b.tsv`. The 12 drafts and 13 non-drafts were checked for identical remaining changes, with none found. The closest merge candidate at readback was #1197 with 16 of 17 checks passing and [backend job 145517404316](https://github.com/rush86999/atom/actions/runs/47449023810/job/145517404316) awaiting a runner. Reconfirm the exact head, current base, required checks, and review threads before merging.

The repeated wait trial remains bound to source `a083685cd3b8b621b38952b20a0cd608ef5d8345`. Its saved database still matches the first-checkpoint checksum. The first response is eligible at **2026-12-05 19:07:13.570631 UTC**. Use the retained `repeated-wait-elapsed-scratch` locator and run the existing continuation from the pinned source after that time. The trial must prove that the same task settles the receiving wait, opens a separate invoice wait, and later continues after the second actual delay. Keep the same world and retain the source-bound evidence for both transitions.

The completion inventory remains 143 claims across 18 goals. The historical 111/123 audit remains recorded and `app_complete: false` still applies.

### Governance docs merge and fresh objective evidence (December 5 UTC)

[PR #1197](https://github.com/rush86999/atom/pull/1197) passed all 17 trusted exact-head checks. It was squash-merged as `2f8e301a1f12a66b56757ece2ab82c82c1e03659` on `ac976d12b`. The resulting tree `04a15dd76b92bca986218a2c5ee47b4a84d7111e` matched the reviewed integration preview. The nine documentation files scope governance and performance descriptions to the measured evidence. Post-merge CI [47474765353](https://github.com/rush86999/atom/actions/runs/47474765353) and Docker [47474765348](https://github.com/rush86999/atom/actions/runs/47474765348) were queued at readback.

- [PR #1207](https://github.com/rush86999/atom/pull/1207) is open at `6aa8159a6`. A fresh synthetic quote on the earlier candidate returned USD 94.10 with a missing row receipt. The repaired source reproduced USD 94.10 and carried the verified workbook resource, version, hash, worksheet and physical row 4 into the saved quote line. Both Python versions passed 29 focused tests, and the existing quote-executor integration regression passed. The ambiguity controls reject a matching row with blank or contradictory status or supplier claims.
- [PR #1206](https://github.com/rush86999/atom/pull/1206) is open at `aadb41f7e`. The new synthetic purchase order `PO-82673` initially reproduced a stall after a valid warehouse reply. The successors carry the exact reply into a verified receiving record and expose it to invoice planning. A local-model advance on the copied persisted run calculated USD 169.60. A subsequent ordinary resume on a copy of that database closed the obsolete receiving question and completed the same task with the same reconciliation operation ID, zero open questions, zero model calls on final resume and zero external effects. Both Python versions passed 33 focused tests. The control for a mismatched receiving revision leaves the question open.
- [PR #1204](https://github.com/rush86999/atom/pull/1204) is open at `f4fa50bc4`. The held-out runner derives local-only serving from the exact run's durable transport journal. Ten focused tests pass on each Python version, including missing identity, mismatched model, and a recorded nonlocal served route. Both synthetic cases above had complete local Ollama evidence. They are controlled two-domain recovery evidence. Full employee training, unseen transfer and graduation qualification are still open.

The local evidence locators are `fresh-two-domain-world`, `quote-physical-provenance-world`, `receiving-record-replay-world`, `receiving-plan-resume-world` and `receiving-final-settlement-world`. Preserve the negative worlds and use the pinned integration source from each locator. The first repeated elapsed wait remains eligible December 5 at 19:07:13.570631 UTC. The original app inventory remains 143 claims across 18 goals.

### Combined objective completed through the ordinary local routes (December 5 UTC)

The frozen two-operation objective passed all nine checks in one disposable world on integration source `eb53a8ec67d31785262420d9c50170d61e022fca` (tree `c8b94c4660ca26f05e3b56a4c300315e3a8469d5`). It includes [#1204](https://github.com/rush86999/atom/pull/1204) at `f4fa50bc4`, [#1206](https://github.com/rush86999/atom/pull/1206) at `e34c70fde`, [#1207](https://github.com/rush86999/atom/pull/1207) at `5478dc83`, and [#1208](https://github.com/rush86999/atom/pull/1208) at `dcf64dcff`.

A typed warehouse wait for `PO-73950` persisted across a real server restart. The independent quote completed **before the reply**, at USD 103.00, from the verified current workbook row. The synthetic warehouse reply resumed the same task and triggered the USD 135.60 reconciliation. Atom wrote an internal DOCX containing both totals, verified its SHA-256 against the stored receipt (prefix `8514f2717498`), and completed with zero open questions. The exact run journal shows five accepted Ollama calls and no applied external action. The earlier failure to render in a cloned world was the intended office-path fence. This same-world control kept the original authorized artifact path.

The local locator is `combined-heldout-final-review-world`. Preserve the earlier negative worlds. This is a regression replay of the frozen input across both branches. Separate fresh held-out transfer, the elapsed multi-day chain, broader graduation qualification and each hosted PR gate remain open. The original inventory is 143 claims across 18 goals.

### Changed-source transfer and exact-wait regression (December 5 UTC)

A second synthetic case changed the quote schema to Product, Vendor ID, Units, Approved Cost, Currency Code and Price Status. Its independent expectations were USD 102.70 for `FILTER-2842` and USD 176.40 for `PO-58429`. The first actual local-model run reached both values, with the quote before the warehouse reply, but a duplicate receiving question blocked the document.

[PR #1206](https://github.com/rush86999/atom/pull/1206) now carries `05282c9e`. The guard uses the planner's current ready-operation view and stops only when the exact existing warehouse wait covers the remaining missing receiving role. An ordinary advance against the saved waiting state preserved operation IDs and made zero model calls or new questions. All 33 focused controls passed on each interpreter.

The latest same-world actual-model replay received zero accepted responses. A four-token direct local model probe also timed out. The controlled follow-through replayed the six previously recorded structured proposals through the real app at source `6ff5cb36ccfe113402533dc0fbe885c4604d2198` (tree `f0c8aeb9455607d73c81961adf2e39bfba1b4e6d`). It completed with no duplicate question, both expected totals, the same wait across restart, a verified DOCX with both values (hash prefix `91ab6dcea73b`), and no applied external effects. The verifier reports no provider authority claim. This establishes controlled product behavior and preserves the exact failed and resumed worlds. It leaves a successful same-world actual-model transfer and graduation qualification open.

Local locators are `unseen-transfer-world`, `unseen-open-wait-snapshot-world`, `unseen-transfer-final-world`, and `unseen-controlled-world`. No hosted merge gate was waived.

### Actual-model changed-source transfer completed (December 5 UTC)

After local Ollama recovered, the changed-source case passed all nine checks through ordinary routes in one fresh test world on the exact same integration source as the controlled run above, `6ff5cb36ccfe113402533dc0fbe885c4604d2198`. No pre-recorded responses were injected. The verified current line in the differently labeled workbook produced USD 102.70 before the warehouse reply. The saved wait for `PO-58429` survived a server restart, then the synthetic reply triggered one USD 176.40 reconciliation. One internal DOCX contained both totals and matched its durable artifact receipt (SHA-256 prefix `6ab986112f75`). The run finished with zero open questions and no applied external action. The journal records six accepted local Ollama calls.

The local locator is `unseen-actual-model-world`. Preserve the earlier transport failure and controlled run. This is actual-model transfer across changed headings, identifiers and amounts in the same two supported business operations. Cross-domain generalization, training-to-graduation transfer, elapsed multi-day continuation, and hosted PR integration gates remain separate.

### Public reviewed teaching transferred to a fresh workbook (December 5 UTC)

On integration source `6ff5cb36ccfe113402533dc0fbe885c4604d2198`, the ordinary learning routes created, screened, confirmed and promoted a source-backed USD 13.70 freight term for a synthetic customer. A new quote request for that customer supplied a fresh workbook with USD 91.00 in line costs and omitted freight from the request. The real local Ollama adaptation used the promoted lesson, and the quote completed at **USD 104.70**. The durable term receipt names the promoted lesson, and the isolated accounting rows were local with zero cost. The authenticated user came from the route fixture and the initial workbook-selection proposal was controlled. Adaptation used real local inference with no technical fallback.

Editing the authoritative email to USD 18.40 withheld the old lesson in a fresh database session. The locator `reviewed-transfer-world` holds the executable, result, usage assertions and hashes. This case verifies reviewed teaching and subsequent reuse within one operation and customer. It makes no claim of broad graduation, unattended training or real email transport.

### Registered-agent execution is eligible for a scratch qualification review (December 5 UTC)

The frozen agent-bound trial passed all ten product checks on source `e9cb95b414515c698a460b97b5e31f629690ab68` (tree `6ba1d762d8a832a65c093afa94918be0008da85d`), including the marker fix in [PR #1209](https://github.com/rush86999/atom/pull/1209). The registered agent and exact run were bound to a running execution before completion. The USD 90.90 quote preceded the reply. After restart, the same task accepted the synthetic warehouse reply, reconciled USD 232.35, and produced a verified document containing both totals. There were five accepted local Ollama calls, each with a provider identity, and no applied external actions.

The production scorer used a separate scratch registry whose inputs, checks, and dataset digest were frozen before outcome readback. It recorded one passing observation on the exact execution, agent and workspace. The ordinary scoped qualification evidence endpoint returned HTTP 200 and listed that execution exactly once for supervised review. No approval or promotion was performed. The repository's registered November 2 benchmark remained separate.

The durable results store currency as `unit`. [PR #1204](https://github.com/rush86999/atom/pull/1204) at `550b5b2c8` now handles that shape and refuses a conflicting explicit currency. Eleven focused campaign tests passed on each interpreter. The live replay and scoring receipts are at the local `agent-bound-replay-world` locator. Keep the original negative at `agent-bound-transfer-world`. This verifies one reviewable observation under a scratch registry. Production benchmark admission, supervisor review, broader competence, and hosted integration remain separate.

### Scratch supervisor qualification receipt

On combined source `e9cb95b41`, the scored execution was submitted through the ordinary qualification request route and then approved through the ordinary agent approval route in a SQLite backup of the completed scratch world. A synthetic reviewer identity was supplied through the test authentication dependency. Request replay returned the same pending review. Approval and approval replay returned the same valid receipt. Durable readback found one passing receipt bound to the exact scored execution and confirmed the review row matched the agent, tenant, and workspace. Agent maturity and the original database hash were unchanged. No model was called during review.

The local `qualification-review-world` locator identifies the runner and readback. This evidence covers one supervised qualification review with the frozen scratch benchmark. Registered benchmark qualification, actual promotion, and wider operating autonomy are still open.

### Scratch promotion outcome

On the same combined source, the ordinary readiness and promotion routes were exercised in a second isolated copy, seeded only by the reviewed scratch database. Readiness recognized the receipt as valid and reported zero episodes against a floor of 25 for SUPERVISED. Two attempts with the same promotion operation ID returned `promoted: false`. Durable maturity remained INTERN and the reviewed database hash was unchanged. The promotion response uses HTTP 200 with a failure message and `promoted: false`, so consumers must inspect the outcome field. The local `qualification-promotion-world` locator identifies the readback.

The assignment route has graduation routing logic but no direct call to the episode writer used by generic agent executions. Trace whether completed assignments already produce an episode through another path before changing production behavior. The positive graduation run needs genuine scoped episode history and the registered qualification criteria. Keep both gates intact.

### Assignment episode attribution gap

Read-only verification of the retained completed workload on `e9cb95b41` found an achieved GoalRun whose owner column did not match the agent recorded in assignment provenance. The separately registered campaign execution was completed and matched that agent. The episode table contained zero rows for either the exact execution or the agent. Tracing the existing execution episode writer found callers in GenericAgent and proposal service, with no call from the assignment route. Campaign intake supplied qualification evidence through its separate execution ledger.

The engineering contract is to establish one durable link from the validated registered agent to the native assignment run, then record a terminal observation from that run using trusted scope, actual reviewer interventions, and measured compliance only. Use the same identity for normal completion, a continuation after restart, and any replay. Failed and cancelled tasks must receive no passing readiness credit. Preserve the existing qualification and readiness rules. Verify the link and episode from the public assignment route without the campaign bootstrap. Include replay and restart controls, an unassigned task with no attributed credit, and a terminal task whose required result remains unverified. The legacy episode helper commits directly and derives a constitutional score from an empty violations list, so reusing it unchanged would leave correctness gaps for this integration.

### Native assignment history meets the supervised readiness floor

At PR #1210 source `3c28b7a36`, a fresh SQLite campaign used the public assignment route to complete 25 controlled, source-backed presentations. Each used a distinct source, objective and launch identity. The 25 episode rows linked exactly to those 25 durable run IDs. Readiness reported 88.46 throughout and remained false at one and 24 episodes. At 25 it returned ready with no readiness gaps. A separate call to the public promotion route with the same scratch history returned HTTP 409, `unresolved_missing` qualification and effect `none`. Durable maturity stayed INTERN and the qualification receipt count stayed zero. No model, external provider or send was used for this campaign. This verifies the native history and separate qualification gate. The next positive promotion proof needs both sufficient history and a valid qualification receipt for one agent. The `native-readiness-floor-world` local locator retains the runner, observations and SQLite backup.

### Same-agent supervised promotion verified

The controlled campaign combined integration source `e9cb95b41` with the exact core patch from PR #1210 at `3c28b7a36`, applied without conflicts to a separate runtime copy. It used a SQLite backup containing the same agent's previously reviewed qualification and added 25 distinct verified assignments through the ordinary route. At 24 episodes the qualification remained valid and readiness was false. At 25 it remained valid and readiness became true. The ordinary supervisor promotion returned HTTP 200 and a committed, verified Intern-to-Supervised transition. Replay returned the same audit ID as already applied. Independent readback found one promotion history row, one matching audit row, and 25 episodes linked to the exact runs. The original reviewed database hash stayed unchanged.

The qualification used the frozen scratch registry and the earlier locally served benchmark run. The 25 readiness assignments used controlled sources and presentation steps. The promotion used a synthetic reviewer through the authentication dependency and applied only to scratch. The local `same-agent-supervised-world` locator contains the applied patch, runner, response proof and durable readback. Hosted integration, qualification on the repository benchmark, and the path to Autonomous are open.

### Autonomous floor and score explanation

In a separate copy of the promoted world, this same Supervised agent completed 25 additional distinct controlled assignments. Autonomous readiness at 49 and 50 scoped episodes stayed at 88.46 against the existing 95.00 score threshold. The Supervised qualification receipt was rejected for the Autonomous target as `unresolved_scope`. The public promotion request returned `promoted: false`, and the clone remained Supervised. The previous Supervised database hash stayed intact. Scratch evidence is indexed by `autonomous-readiness-world`.

At 50 the existing UI data was `ready: false` with an empty gap list despite the overall score shortfall. PR #1210 now reports the measured overall score deficit from the existing threshold. No threshold was adjusted. The added policy regression and the neighboring readiness suite passed 22 tests on Python 3.11. Advancement still requires earned confidence and a fresh target-specific qualification. The test added source-backed work episodes only, with no model or provider call.

### Assignment review and confidence trace

Native assignments record verified episodes and separately report business outcomes to model routing. Neither pathway updates registry confidence. The agent-governance outcome service has a confidence update, while the detailed episode rating API stores feedback and the aggregate rating. The positive scoped episode API check confirmed that a real assignment episode accepted and listed its exact rating while registry confidence stayed constant. The local `scoped-episode-feedback-world` locator contains this scratch capture.

PR #1210 now applies agent, tenant and workspace ownership to detailed episode rating submission and readback, and filters linked feedback by agent and tenant. One existing owner-access test and the same-agent assignment episode route exercise passed on Python 3.11. Changing confidence should require adjudicated evidence of agent performance with one durable application per reviewed result. Ordinary ratings, deterministic adapter work and replay should not silently raise it.

### Registered benchmark fixture preflight

The November 2 registry pin matches the canonical JSON digest of the tracked specification. That specification defines the scored observation and expects USD 96.30 and USD 140.25. The workbook, PO and invoice consumed by the registered runner are external scratch inputs. None of those three original filenames was found in the available local scratch roots or tracked at the candidate. The retained receiving files in the route-proof world are controlled probe material. The registered campaign therefore did not authenticate or dispatch.

The PR #1204 runner accepts `--fixtures` for a supplied directory of original inputs and checks the phase's required files before login or creating output. Both missing-input phase controls passed without login. This is an input-readiness check. The earlier scratch-registry promotion stays separately scoped, and official qualification needs the original input set and a new served trace with exact agent attribution.

### Current merge checkpoint

Main at `84e764c67` includes #1191 SQLite test setup, #1201 chart recovery, #1200 scoped governance reads, #1202 guarded spreadsheet save recovery, and #1199 supplier quote recovery. Each exact head had 17 required checks and the resulting tree matched its verified preview. Freight #1196 was updated to `f924ace96`, keeps both sets of quote tests, and passed eight focused cases. Stale answer #1205 was updated to `971dacdd2`, restores the original Learning CI command, and registers the full quote file in the added-step ledger. It passed all 36 quote tests and 67 CI contract checks locally. Both updated heads require fresh hosted checks.

The reviewed #1203 and #1194 deltas retained identical patch context and material on current main. Their combined local preview passed 43 Learning route and external-fact identity tests on Python 3.11. Exact preview trees on this main are `849484e82e899f8fc27737ecf3be340cbbc7707d` for #1203 and `d362efa513ed1d829e9d906e7230a3ead123862f` for #1194. Hosted jobs 145551792374 and 145517877960 were queued and running respectively at the final readback. The corresponding guarded merge scripts are in the local agent coordination directory and require exact main and head, all 17 checks, and resolved reviews.

### Long-running assignment transfer case for training coordination

The next independent transfer case covers training coordination. A venue must confirm capacity and available dates. A separate instructor must confirm availability. An accessibility checklist based on already authorized materials can finish while the venue question is open. The expected final output is one internal plan and a class-size calculation bounded by verified capacity and instructor availability. Use fictional records and preserve the initial objective, source bytes and expected arithmetic before the run.

1. Open the venue wait, finish the independent checklist once, and restart the application. Read the same task ID, saved checklist and open request after restart.
2. Supply the correct venue evidence and require the instructor wait to stay open. Include a previously superseded venue record with an equal numerical capacity and changed dates, so correctness requires the exact current source and date evidence. Advance only when the authorized instructor response matches the separate request.
3. Replay each response after the next checkpoint. Verify that the operation counts, accepted evidence identity and final document digest stay stable. Use actual elapsed timestamps for any multi-day claim.
4. Verify the internal plan and its source links. Confirm zero bookings, external messages or other effects. The controlled test may inject replies through the authorized input route and report that seam as such.

The scenario was reviewed using one source-free OpenCode Go DeepSeek Flash request with tool access denied. The reviewer suggested observable checks only. This is a prepared acceptance case. It adds no runtime evidence or acceptance to the goal map. The earlier repeated-wait elapsed trial remains on its existing clock.

### Training coordination controlled process result

Five independent Python 3.11 processes ran the training coordination case on assignment runtime `a083685cd` against the same isolated SQLite store. The first process completed the accessibility checklist and left the venue question waiting. Venue confirmation resumed the original assignment and opened the instructor wait. Replaying the venue response invoked no adapter. Reusing that reply identity with a superseded record containing the same capacity and a different date returned `reply_conflict` and left all four operation records intact. The instructor response completed the original assignment with five operations and both exact source IDs in the durable step results. Independent arithmetic over those results found an 18-person limit on January 12.

The test used controlled adapters and direct executor response delivery. Its plan calculation is a readback in the test runner. The production plan artifact, independent source validation, public transport and elapsed days still need their own verification. The local `training-coordination-world` locator retains the hashed runner, frozen material, database and five captures. No provider, outbound action or model was used during execution.

### Training coordination formula and document readback

A separate scratch run on `a083685cd` used controlled reply and checklist adapters, the real formula calculator, and the production DOCX renderer. The assignment calculated `MIN(24, 18) = 18 people` from the durable venue and instructor results and completed one internal plan. A new Python process served it twice through the ordinary scoped deliverable download route with a synthetic authentication dependency. Both responses were HTTP 200 and byte-identical, with the same SHA-256 as the durable deliverable. DOCX readback verified the January 12 date, 18 people, both source IDs and the accessibility checklist. The superseded date was absent.

The finishing harness looked up the wrong digest field after the product had completed the assignment and exited with KeyError. An independent read-only SQLite and download check used the durable `sha256` field and verified the result without rerunning work. The local `training-document-world` locator retains the original run and the independent readback. Actual external transport, source admission and elapsed days are separate.

### Training coordination public reply round trip

On `a083685cd`, a fresh scratch assignment ran six independent Python 3.11 processes on one SQLite world. The first process created a controlled plan with the production assignment executor. Subsequent processes submitted confirmations through the ordinary scoped assignment response route using a synthetic authenticated owner. The first response returned HTTP 200 and left the instructor wait open. Venue replay returned `already_applied`. Reusing that reply ID with a changed date returned HTTP 409 and invoked no adapter. The instructor response finished the same task. Its replay returned HTTP 200 and `already_applied`, with the same seven operations and DOCX digest. The independent checklist remained applied across all six processes. A seventh process downloaded the same verified document twice.

The plan and reply inputs were controlled. The production routes, calculator and document renderer executed. This does not establish real third-party source authority, browser behavior or elapsed days. The local `training-public-reply-world` locator retains the hashed runner, replies and download readback. No external send, booking or model call took place.

### Training coordination two-day elapsed trial started

A new isolated world on `a083685cd` completed the independent checklist and stopped with the venue wait open and exactly two durable operations. The process exited before any response. The checkpoint bound the source, runner, inputs, exact assignment and SQLite bytes at **2026-12-05 05:31:22.848929 UTC**. The venue input is eligible at **2026-12-06 05:31:22.848929 UTC**. An early continuation confirmed effect `none`. The local `training-elapsed-world` locator holds `continue.py` and the immutable first checkpoint. After the eligible venue response, the runner must observe a separate instructor wait and freeze a new 24-hour interval. Only the second eligible response can complete the task. Each reply has an exact replay control, and the final result requires a durable DOCX digest match and scoped download.

The benchmark is controlled and uses real wall time and fresh processes, with synthetic replies through the normal route. No external provider or outbound action is required. This preserves the earlier procurement elapsed trial separately and adds no day-scale completion claim before the evidence is complete.

### Current-main procurement, quote and scoped-wait integration

The local preview `bab76a927`, tree `32d37daee`, combines main `84e764c67` with exact heads #1206 `7445f31ec`, #1207 `5478dc83a`, and #1208 `dcf64dcff`. The merge previews had no conflicts. The employee work-request, source-selection, adaptation-contract, compact-adaptation and wait-choice suites passed **90/90** on each of Python 3.11 and 3.14. The affected assignment route, executor, adaptation, work compiler and quote-row modules match the previous actual-model integration source `6ff5cb36c`. The new verification was a controlled regression run. No new provider campaign or hosted acceptance is credited.

The local `receiving-quote-integrated-world` locator and `refs/atom-audit/receiving-quote-dec5-current-main` retain source and logs. PR #1206 now registers the procurement source suite in its own CI step and leaves the existing continuation command intact. Exact-head hosted checks and merge verification remain separately required.

### Registered benchmark JSON extraction recovered

The tracked historical durable assignment contains the complete extracted text and extraction digest for the original purchase order, invoice and receiving record. Three local JSON candidates reconstructed from that retained output match the reported source sizes and reproduce all three exact extraction digests under the production parser. The reconstruction does not prove the raw original bytes. The local `registered-fixture-extraction-world` locator retains the source capture, reconstructed files and provenance checks.

The workbook is still missing. The original uploaded workbook version is recorded as `8914d294ce8c` (abbreviated) on the retained two-row Prices sheet. Searching by original filename, upload identity and derived dataset name found no candidate in the available scratch roots. Without an exact workbook, the registered campaign remains unrun. The reconstructed content is available for a separate controlled replay with a declared scope.

The original workbook filename and recorded source identity did not appear in the verified cold archive or the three portable acceptance-world mirrors searched on December 5. The retained output records both rows and physical worksheet positions. A separately named reconstruction parsed through Atom’s workbook parser with the same two normalized rows, positions, sheet name and complete coverage. Its raw file hash differs from the original recorded SHA-1, so it is eligible only for a separately declared controlled replay. It stays outside the original fixture name. No registered benchmark result was issued.

### Verified assignment document range and cleanup proof

PR #1212 at `36d655837` copies a digest-bearing assignment deliverable into a private snapshot, verifies its SHA-256, then serves that snapshot. The retained training DOCX returned the full file and two HTTP 206 responses joined with a stable digest ETag. The joined bytes match the full response and the saved receipt. An unsatisfiable range returned HTTP 416. The response snapshots were cleaned up after the test. The actual DOCX still contains the verified date, class limit and source IDs. The ordinary route used the synthetic owner fixture and read the retained evidence without changing the assignment. The `assignment-verified-download-world` locator includes the exact route runner and output. Hosted acceptance remains open.

Main advanced through #1203 to `417d2fe91` with all 17 required checks and an exact merge-tree receipt. PR #1194 retained the exact reviewed delta on that new main. Its hosted backend aggregate is still queued as job 145561218459.

### Concurrent assignment terminal write proof

The assignment episode candidate at `a139894a7` passed a focused SQLite concurrency test after the original launch was interrupted before its terminal commit. Two independent executor instances, each with its own lifecycle service and database sessions, reached the same terminal task version. Only one durable completion episode survived. Both callers read the original assignment as completed, and all original operation IDs remained unchanged. The controlled barrier belongs to the test, which runs two threads in one process. The local `episode-terminal-race-world` locator retains the hashed runner and passing log. This evidence covers the competing terminal-write claim in SQLite.

The separate PostgreSQL diagnostic at `74f4b97ad` is queued as [run 47486140141](https://github.com/rush86999/atom/actions/runs/47486140141). The local PostgreSQL bootstrap stopped at host shared-memory initialization before a database was created. PostgreSQL concurrency, separate workers and production operation remain open.

### Supervised promotion and registered repeat-work routing

Read-only post-promotion checks confirmed two separate gates. With the shipped benchmark registry, the scratch receipt is stale by design because its dataset is not registered there. With the exact scratch registry restored, the committed Supervised agent remains under supervision for an ordinary unregistered assignment with reason `workload_scope_unknown`. The official employee benchmark itself resolves from its frozen dataset registry. Its ID and exact policy do not resolve through assignment workload registration, which currently reads the assessment registry containing one canvas configuration.

This identifies a product integration gap before claiming a qualified employee repeat task can inherit its reviewed route. A successor needs an explicit server-owned employee workload registration tied to the pinned benchmark and a compiled assignment contract. Verify the match and the same model-use boundary through the normal assignment route, with unknown, unrelated, changed-plan and stale-receipt controls. The receipt and maturity alone do not authorize a route. The local `promotion-selected-workload-world` locator retains both read-only observations. No model dispatch or workspace configuration write occurred.

### Reviewed repeat-task route served in the structured handler

Using PR #1213 source `10afcfd5a`, the retained Supervised agent's real scratch qualification pinned Ollama `llama3.1:8b` for the matching controlled registration and compiled work. The same agent's unregistered and changed-compiled variants stayed supervised. On a fresh copy of the promoted database, the structured handler revalidated the durable authority at measured quality 100 and served the exact local route. A bounded request returned the two expected JSON fields and a routing-result identity. The installation policy admitted only Ollama. No remote model or external action was used.

An initial harness call supplied service-wrapper scope arguments directly to the handler, yielding no served response and no additional usage row. The successful invocation used the handler's constructor scope and native call signature. It tested dispatch, not a new full assignment, and did not add a durable usage row for this direct call. The registered November 2 input set and full public repeat-task dispatch still require verification. The local `same-agent-repeat-route-world` locator contains both records.

### Hosted PostgreSQL assignment replay

[Run 47493385794](https://github.com/rush86999/atom/actions/runs/47493385794) passed the sequential public assignment launch and replay probe on PostgreSQL 16.16. The artifact's source file identifies the executed commit as [910e99eec](https://github.com/rush86999/atom/commit/910e99eeccc266e82d4ec28cad51a61e73dd126c). The proof confirms the same original run, one episode, exact run linkage, and exact actor scope. Both constitutional and efficiency measurements were outside the probe. The downloaded proof SHA-256 is `f76fa183d1aeaa073f7d85f9e67da5c93023cdbeced1e0c14dee6d32fed9a06d`.

[Run 47497553908](https://github.com/rush86999/atom/actions/runs/47497553908) adds independently provisioned jobs for simultaneous requests from separate processes and recovery after a pre-commit worker exit. The added cases passed locally and are awaiting hosted results. This diagnostic does not qualify sustained multi-worker operation.

### Superseded draft reconciliation

The reviewed integration and landed artifacts were checked before closing drafts. [#1107](https://github.com/rush86999/atom/pull/1107) preserves coordination drafts #1101, #1102, #1103 and #1106. [#1111](https://github.com/rush86999/atom/pull/1111) preserves graduation draft #1108 and Project drafts #1109 and #1110. [#1115](https://github.com/rush86999/atom/pull/1115) preserves task draft #1114. [#1122](https://github.com/rush86999/atom/pull/1122) carries the #1116 tests and evidence with the stricter reviewed dataset scope. The closed draft branches were retained.

The completed 48-hour trial remains discoverable through its original draft #1105 while #1211's pinned source links await merge. Stock invoice admission and execution shipped in #1159 and #1160, but #1035 also carries older owner-option, receipt projection and workflow editor paths. Keep #1035 open until those paths are reconciled by requirement against main. CI rebalance #1179 remains draft because its hosted comparison did not establish a speedup.

### Stock invoice owner selection browser verification

[PR #1215](https://github.com/rush86999/atom/pull/1215) at `59a629f656cb82b047e756514727b2286e03c995` passed the served workflow editor in a fresh Chrome context. The Full profile and HTTP responses were controlled locally. The first transport response was lost, the page reloaded, and choosing a different owner produced zero new launch requests. Selecting the original owner then issued the second request using the same owner and key, showed the original assignment link, and cleared the pending browser request. Proof SHA-256 is `710edb06ca1e5432dde81d617be6d8f0ac3f7e8585de8d28706c1f7a7f3c306b`.

Separate local route and store tests passed 8 checks, the editor suite passed 20, and TypeScript passed. The first browser attempt used the Core fallback and did not expose the editor. A second reached the selector but the development overlay intercepted the click. Both runs remain retained. The passing run used an explicit Full fixture and hid only the development overlay. The launch and lost response were simulated at the HTTP boundary. This does not qualify canonical login, a live provider or a real invoice send.

### Current-main API latency baseline

Seven scoped API benchmarks passed on main `c5c59390dae133987f5c80b14c28b4896eb5a1bd`. The run used Python 3.11 on a local macOS development machine, FastAPI TestClient, controlled identity, and isolated SQLite. Governance tests verified the expected outcome and scope before timing. All timings are per request in milliseconds.

| Request | Measured rounds | Median | Maximum |
| --- | ---: | ---: | ---: |
| `test_health_check_latency` | 109 | 3.26 | 4.57 |
| `test_agent_list_latency` | 85 | 4.40 | 5.91 |
| `test_agent_get_latency` | 130 | 4.05 | 4.59 |
| `test_governance_check_latency[default]` | 30 | 8.89 | 10.39 |
| `test_governance_check_latency[benchmark-ws]` | 30 | 8.84 | 10.69 |
| `test_health_check_readiness_latency` | 171 | 4.12 | 5.70 |
| `test_large_agent_list_latency` | 98 | 7.12 | 277.84 |

Reproduction from the backend directory with `TESTING=1`, a fresh SQLite `DATABASE_URL`, and `PYTHONPATH=.`:

```sh
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python3.11 -m pytest -c /dev/null --noconftest \
  -p no:cacheprovider -p pytest_benchmark.plugin -p tests.controlled_network_guard \
  --benchmark-json=/tmp/atom-api-latency.json \
  tests/integration/performance/test_api_latency_benchmarks.py \
  -k 'health_check or agent_list or agent_get or governance_check' -q
```

Benchmark JSON SHA-256: `757f3e780ecf63fa8c0ec563a66353e496cd1f0a5233e8acba6ed69666e8ca41`. The larger list had a 278 ms maximum despite its 7 ms median. Hosted throughput, cold starts, concurrent browser users, provider latency and comparative performance remain unmeasured.

The [scoped agent-list loopback baseline](../acceptance/evidence/goal17_scoped_agent_list_loopback_20261205/README.md) verifies the exact authorized result on all 288 measured HTTP responses. At one, four and eight concurrent clients, p95 increased from 3.96 to 13.95 to 33.47 ms. This is a local single-process baseline for Goal 17; general and comparative performance remain open.

### Current-main full API restore and restart

The checked-in [restore probe](../../scripts/acceptance/restore_child_smoke.py) passed on exact main `c5c59390dae133987f5c80b14c28b4896eb5a1bd` with Python 3.11. It seeded a fresh synthetic SQLite store, backed it up and restored it once, then started the normal `main_api_app:app` through Uvicorn twice. Both processes stopped cleanly, used distinct PIDs, and served matching authenticated readbacks after redirecting the original scratch source out of reach. All 38 summary checks passed. The signed-in reads passed 73 checks before restart and 74 after restart.

The original scratch copy, restored store and raw reports remain in the local world recorded by `/private/tmp/atom-agent-cli/current-main-restore-world`. Authentication and startup bookkeeping were observed. The harness did not issue business writes after restore. This verifies current-source SQLite backup/restore and authenticated API restart, with memory and provider calls outside the test. PostgreSQL failover, vectors, browser behavior and sustained operation remain open.

The [restored Canvas browser proof](../acceptance/evidence/goal16_restored_canvas_web_20261205/README.md) extends the current-main restore check to the normal web sign-in and protected Canvas read. A separate verified database copy supplied the exact restored identity, Canvas ID and title. The original restored database hash stayed unchanged. Chrome, web frontend and API were stopped after the run.

A [separate restore and signed-in web artifact read](../acceptance/evidence/goal16_restored_canvas_web_20261205/README.md#docx-read-from-a-separate-restore) fetched the original DOCX through Atom's Office download route. Chrome received HTTP 200 and 36,617 bytes, calculated the exact original digest, and confirmed the Canvas binding pointed into the new restore.
