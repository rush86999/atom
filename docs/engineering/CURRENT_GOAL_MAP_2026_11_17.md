# Current goal map — 2026-11-17

**Navigation and remaining-acceptance overlay only.** This is not a new score,
not a completion declaration, and not a replacement for the original audit. It
preserves **143 original claim identities**, **18 canonical goals**, the
historical **111/123 functional result (90.2%)**, and `app_complete: false`.
No readiness percentage is invented, no claim is re-scored, and no bounded test
is promoted to whole-goal acceptance. The
[December 15 checkpoint](#december-15-model-selection-and-workflow-verification)
records what landed for the business pilot and what needs live verification.

When this map was created, the current-tense banner in
[the November 14 readiness index](CURRENT_READINESS_EVIDENCE_INDEX_2026_11_14.md)
still named the #972 release cut and described #932/#919 as drafts after both
had merged; the banner now carries the current cut. The historical sections and
negative records in that index remain intact; this map is the current navigation
layer over them.

## December 15 model selection and workflow verification

**Model selection and learning (Goals 2, 4 and 7).** At `9b97ababf`, 80
checks passed offline without provider credentials. These covered
[cost comparisons with controlled prices](../../backend/tests/test_bpc_cost_priority.py),
[how task outcomes affect model ratings](../../backend/tests/test_capability_evidence_classification.py)
and [workbook calculations](../../backend/tests/test_dataset_aggregation.py).
The checks establish routing behavior. A real model still needs to demonstrate
that it can complete the intended task.

- A model must meet the [workbook quality requirement](https://github.com/rush86999/atom/pull/1576)
  before cost can decide the choice. If a named workbook needs model selection
  and no model qualifies, [the response explains how to recover](https://github.com/rush86999/atom/pull/1579).
  A total Atom can compute directly can still proceed.
- A stalled assignment previously earned model credit for four successful
  responses. [The employee routing change](https://github.com/rush86999/atom/pull/1583)
  leaves new responses unrated until there is evidence of a business outcome.
  Earlier records retain their original interpretation.

**Scheduled review (Goals 10 and 12).** At `b2f3fc10e`, the
[browser scheduler journey](../../backend/tests/e2e_ui/tests/workflows/test_workflow_scheduler_browser_journey.py)
passed in 180.62 seconds with the workflow capability enabled. A scheduled
job survived a backend restart and fired without a manual run. Before
approval there were zero local effects. After approval and refresh there was
one execution and one local dispatch record. Removing the schedule left both
system jobs intact. The account and workflow were fixtures. The effect was a
SQLite record. Live Outlook intake and delivery still require separate checks.

**Quote pilot (Goals 4, 6 and 11).** [Catalog quantities](https://github.com/rush86999/atom/pull/1557)
and [paired quote and reply drafts](https://github.com/rush86999/atom/pull/1563)
are on main. A local rehearsal with a real price workbook read all 46 sheets.
The local model timed out during startup, and a later attempt stopped under
memory pressure before the quote could be verified. The live workbook and
model must still pass together, including mentor approval, reuse on a
different eligible item, exclusion of other categories and an unsent reply.
The [December 14 checkpoint](#december-14-business-pilot-verification)
records the earlier controlled evidence and other open pilot checks.

## December 14 business pilot verification

The pilot changes are on `b01d90a7c`. The merged tree passed 490 focused
backend tests, 136 Assignments panel tests, and full TypeScript checking.
The focused suite used controlled provider responses and synthetic records.

- **Quotes and workbook learning (Goals 4, 6, 10, 11).** [Row-specific prices](https://github.com/rush86999/atom/pull/1530)
  and [guided quote continuation](https://github.com/rush86999/atom/pull/1531)
  preserve the selected source and resume review when missing terms arrive.
  [Workbook mentor evidence](https://github.com/rush86999/atom/pull/1532)
  shows the selected formula and records the lesson and source revision applied.
- **Inventory formula reuse (Goals 4 and 6).** In a served browser walkthrough,
  a mentor approved a formula for one synthetic inventory row. A new assignment
  reused it on a different eligible row and showed the saved lesson in its audit
  receipt. [Inventory mentorship](https://github.com/rush86999/atom/pull/1533)
  also routes negative replenishment results to review.
- **Supplier bill review (Goals 3, 4 and 11).** [Supplier review](https://github.com/rush86999/atom/pull/1516)
  uses controlled Zoho Books and Inventory responses to show the bill, purchase
  order, and received quantities in one review. A read-only live pilot retrieved
  the bill, purchase order and receipt, then showed the exact difference and
  held the unlinked charge for mentor review. Zoho revoked the temporary grant
  after the run. [Assignment history](https://github.com/rush86999/atom/pull/1539)
  preserves the figures after retry, which was verified with synthetic records.
  A live run through Assignments also retained the original variance after the
  grant was revoked and the history was reopened offline. [Supervisor review](https://github.com/rush86999/atom/pull/1542)
  records a decision on that attempt. A live supervisor decision and its
  persisted readback remain open.
- **Generated application persistence (Goals 5 and 16).** A [hosted Linux diagnostic](https://github.com/rush86999/atom/actions/runs/49173941814)
  used two distinct guests and retained generated inventory records across an
  API restart. The [host guide](../deployment/FIRECRACKER_HOST_SETUP.md) gives
  the tested configuration. Production recovery and load require their own
  acceptance runs.

The Brennan pilot has a verified workbook read and a controlled quote replay.
Customer-specific terms and delivery still require review. Live Outlook intake,
the original registered workbook benchmark, representative model qualification,
and recovery on the intended deployment remain open. The original goal and
claim records remain the acceptance criteria.

## December 13 controlled verification checkpoint

**Merged through `d03f770d0`.** [Business fact recall](https://github.com/rush86999/atom/pull/1514)
keeps reviewed corrections consistent across agent prompts.
[Canvas exports](https://github.com/rush86999/atom/pull/1510) retain evidence
through corrections. [Workflow categories](https://github.com/rush86999/atom/pull/1504)
preserve multiword labels. The [goal review flow](https://github.com/rush86999/atom/pull/1493)
keeps proposed changes pending until approval.

**Local verification with pending changes.** A signed-in browser on a
390-pixel viewport created a sample document without selecting a model
using [onboarding](https://github.com/rush86999/atom/pull/1518) and
[workbook selection](https://github.com/rush86999/atom/pull/1526).
The USD 232,990.00 sample matched the terminal result. The document
downloaded identically after reload. A separate same-named spreadsheet
remained editable. A component check using the recorded sample binding
matched the picker reference to the review panel at 390 and 1280 pixels.

In a separate isolated API exercise, two fictional suppliers used the
same workbook and sheet names. Both CSV and Excel cases rejected the
outdated revision. A linked correction changed the document and reply
from USD 20.00 to USD 27.50, left the originals intact and produced no
duplicate run on replay. Nothing was sent. See the
[review guide](../getting_started/reviewed-totals.md#distinguish-workbooks-with-matching-names).

**Open at this checkpoint.** The customer pilot needed approved pricing and terms.
The live Books and Inventory read was pending at this checkpoint and is
recorded in the December 14 update above. The shared WorkDrive replay does not cover the
separate registered benchmark. Live Outlook intake, model qualification,
production recovery and the other acceptance gaps below remain open.

## December 12 controlled verification checkpoint

This checkpoint distinguishes what shipped through `93be5171e` from local
tests of pending changes. It leaves all 143 claim records and their original
acceptance criteria intact.

### On main

- **First use and model choice (Goals 1, 2, 7).** [Setup](https://github.com/rush86999/atom/pull/1451)
  offers a deterministic sample. [Settings](https://github.com/rush86999/atom/pull/1467)
  lets the user test an answer without changing routing. The
  [model guide](https://github.com/rush86999/atom/pull/1481) explains how
  to check an example from the intended job. A correct sample alone
  cannot establish readiness for unfamiliar work.
- **Connected data and spreadsheets (Goals 3, 4).** On December 11 a live
  read-only WorkDrive replay on a local build containing the
  [caller fix](https://github.com/rush86999/atom/pull/1437) catalogued 46
  sheets. All 52 applicable Chat checks passed, covering eight sourced
  outcomes and reuse of the saved answer. The file matched the expected
  shared copy. The separately registered benchmark file remains missing.
  This supersedes the December 10 consent status. The private source and
  replay files stay outside the repository.
  [Partial spreadsheet searches](https://github.com/rush86999/atom/pull/1484)
  cannot establish that a record is absent.
- **Teaching and review (Goals 5, 6, 8, 14).** Reviewers can
  [reopen approved Canvas decisions](https://github.com/rush86999/atom/pull/1466)
  and [inspect reasons](https://github.com/rush86999/atom/pull/1478).
  A [goal-only correction](https://github.com/rush86999/atom/pull/1479)
  stays scoped to that goal. The decision log identifies the reviewer.
  [Canvas history](https://github.com/rush86999/atom/pull/1483) connects earlier
  decisions to corrections and approvals.
- **Documents and workflows (Goals 11, 12).** Teams can prepare
  [a quote and a separate draft](https://github.com/rush86999/atom/pull/1456)
  and [hold both for an inactive or expired price](https://github.com/rush86999/atom/pull/1470).
  [The workflow editor](https://github.com/rush86999/atom/pull/1477)
  supports goals and checks required inputs before execution.
  An isolated replay of [topic routing](../workflow_automation/README.md)
  used synthetic classifier outputs for course enrollment, library access
  and no match. Each event produced one internal notification, one matching
  branch in the receipt and no second execution on duplicate delivery.
  This checks routing after classification. Live intake and model accuracy
  still need separate evidence.
- **Costs and operations (Goals 9, 16).** [Two PostgreSQL settlement cases](https://github.com/rush86999/atom/pull/1440)
  used controlled provider usage. Production spend reconciliation, recovery
  targets and failover under load still need evidence.

### Local candidate evidence

- **Startup.** Three cold Webpack runs with fresh browser contexts and a
  shared scratch workspace reached the dashboard on the first sign-in
  after the [development readiness check](https://github.com/rush86999/atom/pull/1473).
  The check waited for backend readiness, frontend health and the session
  route. The earlier health-only harness intermittently failed at sign-in.
  For local use, wait for `make dev` to announce readiness.

- **Review and correction.** Using fictional records in Chromium, the
  [assignment review changes](https://github.com/rush86999/atom/pull/1496)
  showed matching article and course labels beside source rows 2 and 4.
  The editorial case also needed the [header fix](https://github.com/rush86999/atom/pull/1495).
  A CAD request against USD prices held both downloads. A linked USD
  correction produced a 788.40 USD quote and a matching reply draft.
  After process restarts and a fresh sign-in, both files matched their
  earlier downloads byte for byte. Both links worked. The original remained
  waiting and could still resume if answered. No customer message was sent.
- **Scheduling.** With [cron entry](https://github.com/rush86999/atom/pull/1482)
  and [schedule list recovery](https://github.com/rush86999/atom/pull/1497),
  a future leap-day job persisted across reload and disappeared after removal.
  The same next run appeared as 09:30 in Toronto and 06:30 in Vancouver.
  During simulated outages, the browser warned that schedules might still
  run and hid stale removal controls. The future job never fired.
- **Model judgment.** In a local Ollama Llama 3.1 8B run, tool planning
  passed 5/5 cases, event matching passed 4/5, and goal routing passed
  0/2. Keep these decisions under review. See the
  [qualification command](https://github.com/rush86999/atom/pull/1491).
- **Inventory decisions.** In the [three-turn example](https://github.com/rush86999/atom/pull/1494)
  on the local candidate, Llama 3.1 8B through Chat produced no usable
  decisions. The initial request and missing-threshold question hit
  provider contention. On correction the model said 12 was below 10.
  Chat marked all three turns as errors, including after a process restart
  and fresh sign-in. A failure label alone does not prove arithmetic checking.
  DeepSeek Flash answered all three correctly in one combined CLI prompt.
  It still needs a separate multi-turn test through Atom before use.
  Repeat the check with a known decision, a correction that changes it,
  and a missing prerequisite from your own domain. Keep actions under
  human review during testing.

### Still open

The live customer trial needs an approved price sheet and terms. Other
open checks include live Outlook intake and delivery, independently
scored Fleet work, hosted model qualification, long-running work with
real dependencies, whole-app coverage, comparative performance, physical
mobile testing and production signing. The earlier goal-specific limits
below remain in force, including those for Goals 10, 13 and 15–18.

## December 10 controlled verification checkpoint

This checkpoint covers the merged product through `c6c6f82` and identifies
drafts and diagnostic runs separately. The original 18 goals and their
acceptance limits still apply.

- **First use and profiles (Goals 1, 2, 15, 18).** The signed Core owner and
  member browser checks covered 14 available and 22 deferred routes. The
  owner could read the approval queue, and the member saw the role denial.
  Core with only Automations enabled exposed the builder and schedule while
  Search, Marketplace, and Integrations remained deferred. The Full owner
  smoke opened those deferred surfaces. The unconfigured connector page
  made two WhatsApp health calls that returned 503. A signed replay of
  the draft fix passed without those requests or HTTP 5xx.
  [First-run model check](https://github.com/rush86999/atom/pull/1399) ·
  [Connected-provider health draft](https://github.com/rush86999/atom/pull/1417)
- **Workbook and audit (Goals 4, 14).** The grouped workbook identifier
  repair and manual Canvas attribution fix are merged. Local checks
  covered WorkDrive confirmation with a simulated connector, workbook
  readback, and manual edits and restores retaining their own attribution.
  The live WorkDrive download awaits browser consent, and the original
  held-out benchmark workbook is still missing.
  [Workbook repair](https://github.com/rush86999/atom/pull/1404) ·
  [Canvas attribution](https://github.com/rush86999/atom/pull/1405)
- **Mini-apps, teaching and model evidence (Goals 5–7).** A hosted Linux
  diagnostic ran a generated inventory controller in Firecracker guests
  before and after a real API restart and retained both state transitions.
  The per-agent evidence-floor regression is merged. The frozen taught-rule
  assessment passed both policy versions in a local run. The CPU-only
  Ollama run did not meet the planning and goal-routing bars. Its loaded
  context was below the harness declaration, so it does not isolate
  reasoning quality. Live qualification for unfamiliar model-dependent
  work remains open.
  [Firecracker diagnostic](https://github.com/rush86999/atom/actions/runs/48569640573) ·
  [Per-agent evidence test](https://github.com/rush86999/atom/pull/1406)
- **Workflows and Fleet (Goals 8–13).** The merged Chat retry fix retained
  the recorded failure fields on a signed retry without creating another
  message. The event-resume draft preserved the original event receipt,
  enforced the owner policy, and forwarded once after approval with a
  simulated provider. Live Outlook intake and independently scored live
  Fleet work remain open.
  [Chat retry contract](https://github.com/rush86999/atom/pull/1392) ·
  [Event-resume draft](https://github.com/rush86999/atom/pull/1415)
- **Recovery and mobile (Goals 16–18).** Hosted Compose passed Personal,
  Standard, and the production example. The intended production topology,
  failover under load, and operational recovery targets remain unverified.
  Expo SDK 55 is merged. A signed iOS simulator replay and Android Hermes
  export passed on the reviewed source. Android device launch and
  production signing remain open.
  [Compose persistence run](https://github.com/rush86999/atom/actions/runs/48548431816) ·
  [Mobile SDK 55](https://github.com/rush86999/atom/pull/1391)
- **GitHub onboarding.** The README leads with a verifiable model-free
  quote, the About link points to Quick Start, and all 34 internal links
  across the landing guides resolved. The observed GitHub traffic window
  ended before the revised README shipped. Its effect on adoption is
  unmeasured.
  [README change](https://github.com/rush86999/atom/pull/1381)

## December 9 controlled verification checkpoint

- **Ordinary sign-in (Goal 1).** On runtime main `a5189f5df`, the initial cold development sign-in form redirected to a NextAuth error. Two later fresh cold runs authenticated on the first attempt and landed on `/dashboard`. The retained sanitized result is [verification.json](../acceptance/evidence/typed_canvas_core_20261209/verification.json).
- **Typed Canvas and resulting assignment (Goals 5, 8, 15).** In a successful full web session in Canvas, 17 typed Canvas checks passed: an industrial quote derived USD 350.00, a service proposal derived CAD 630.00, an exception queue resumed to USD 170.00 after its clarification, and a replacement source completed at USD 2000.00. A typed receipt started an ordinary assignment that completed. Reload preserved the configured fields, and replacing the source invalidated its earlier clarification. Chromium recorded zero page errors. Separately, 43 focused Canvas, mini-app, and training tests passed offline.
- **Offline workflow and email checks (Goals 11, 12).** 67 offline tests and 16 subtests passed, covering Outlook forwarding, approved draft dispatch, sending an immutable draft, draft persistence, and event trigger dispatch. Connector tests used a simulated provider.
- **Benchmark and remaining limits.** The Canvas benchmark [#1333](https://github.com/rush86999/atom/pull/1333) merged at `a5189f5df` and measured a P50 of 6.27 ms and a P95 of 7.26 ms over 20 local scratch writes. Live Outlook intake, registered held-out inputs, scored model qualification, and production topology targets remain open. An approved web profile and later mobile remain open.

## December 8 browser verification

- **Full-profile board and task workspaces.** A synthetic account used the served web UI to create a board and task, link a Canvas, and reload the same Canvas link. After both servers stopped, a fresh backend and browser used a SQLite backup of that world to reopen the original Canvas through the board. Both browser runs used frontend and backend runtime files identical to main at `14350c8da`. Further Full-profile journeys and the release-profile decision remain open.
- **Audit correction and evidence.** A synthetic workspace supervisor opened a recorded run in Audit Trail and reported a problem on one event. After reload, the original event and its correction request remained linked. The browser download contained three scoped rows and recorded `applied: false` and `verified: false`. The export identifies itself as unsigned and does not certify completeness. The retained synthetic JSON has SHA-256 `32d6209a409827deb5f1659da51811766a4385eedbaa892c61a4997ccfca1579`.
- **Production Compose.** Application-file persistence and migration are on main through [#1310](https://github.com/rush86999/atom/pull/1310). The separate [browser follow-up #1315](https://github.com/rush86999/atom/pull/1315) passed all three variants in its [hosted Compose run](https://github.com/rush86999/atom/actions/runs/48114448533), including production browser sign-in with the retained account. The run used disposable storage. Qualification on the intended production infrastructure remains open.
- **Task approval continuation.** The served Chromium test passed normal confirmation, a lost confirmation response, and a failed post-commit notification on main at `ccbb15ded`. The browser recovered the same running job after reload and showed its completed result after one controlled model response. Each case retained one job and one execution. The same main commit passed 125 backend controls covering rule matching, reviewer authority, stale rule edits, and original-task continuation. This rechecks the web continuation fix merged in [#1086](https://github.com/rush86999/atom/pull/1086) with a synthetic session and scratch database. Live provider and production multi-worker qualification remain open.
- **Learning review and revision history.** On main at `ccbb15ded`, both served Chromium cases retained reviewed and promoted state after reload. The lost-confirmation case recovered the original record. The normal case used the keyboard to correct a revision, renew review, and export the read-only history. These tests used synthetic records, with zero provider calls or outbound connection attempts. Unfamiliar-work and live-model qualification remain open.
- **Full-profile Search.** A signed-in Chromium session reached the normal Next proxy and Search routes. Both requests returned HTTP 200, and the seeded document was returned with the exact source, title, and content. The frontend and backend core/API files matched main at `95215f5df`. This run used scratch LanceDB, deterministic local embeddings, and a synthetic account. Semantic ranking quality with live embeddings remains open.
- **Outlook workflow triggers.** [#1316](https://github.com/rush86999/atom/pull/1316) merged at `95215f5df` after 17 required checks passed. One Outlook connection can enroll email and Calendar triggers independently. The served Calendar editor saved and reopened the trigger, accepted a controlled provider callback, and recorded one completed workflow and one notification after replay. Live Microsoft Graph delivery remains open.
- **BPE admin workspace.** In a served Chromium run on application files matching main at `95215f5df`, the old Settings link opened the Full-profile BPE workspace. The status cards matched the overview response, and Refresh returned a subsequent HTTP 200 read. The test used a scratch account, database, and BPE directory and made no mutation requests. Seven focused API checks passed separately.
- **Sustained assignment replay over HTTP.** [Hosted run 48132578712](https://github.com/rush86999/atom/actions/runs/48132578712) passed on diagnostic source `62672d6a` over shared PostgreSQL 16.16. Across 3,600.04 seconds, two independent app processes submitted 360 pairs of identical signed requests over loopback. A fresh third process read and replayed all 360 assignments. The database retained 360 completed assignments and 360 scoped episodes. The proof SHA-256 is `ec2ca4cce70eb45bbac03e733157e527b1f304c900e18f9bb1a69cfde890c9af`. Production ingress, live providers, and the intended deployment topology remain open. [Retained proof](../acceptance/evidence/postgres_assignment_sustained_20261206/loopback-hour/proof.json).
- **Graduation model evidence.** On backend files matching main at `95215f5df`, 128 checks passed across model provenance, campaign evidence binding, and runtime route selection. The cases cover the actually served model after fallback, persistence of route evidence, and the requirement that replacements meet the recorded capability floor. The run used controlled responses. Original held-out material and scored live-model qualification remain open.

## December 6 presentation verification

- **Presentation from a workbook.** A signed-in browser selected one synthetic workbook and used a configured local model to create a presentation. The renderer, merged through [#1234](https://github.com/rush86999/atom/pull/1234) at `09a32ce33`, produced labeled quantity, unit price and net values, and a calculation audit. Reopening the same assignment retained the exact PPTX. The browser verification passed 23 checks. The scratch server did not report a Git revision. The measured renderer file matches the merged renderer byte for byte. [Sanitized result](https://github.com/rush86999/atom/blob/fb6c2485ca/docs/acceptance/evidence/assignment-presentation-browser-dec6/verification.json). The registered held-out benchmark and general live-model quality remain open.

## December 5 delivery and verification checkpoint

- **Compose installation.** Both hosted Personal and Standard profiles verified ordinary browser sign-in to the same account and retained app data after container recreation. All 17 required checks passed at the reviewed head, and the squash landed as `8f78ede11`. These checks cover the two tested Compose profiles. Production deployments and sustained multi-worker operation remain separate qualifications. [Compose browser persistence #1230](https://github.com/rush86999/atom/pull/1230) · [Hosted profile checks](https://github.com/rush86999/atom/actions/runs/47580418634).

- **Spreadsheet recovery.** Chart creation by original operation ID and guarded save recovery are on main. An interrupted save can recover its original outcome without resending the edit. Both changes passed all 17 required checks at their reviewed heads. Hosted browser coverage and local regression coverage remain scoped to the recorded journeys. [Chart recovery #1201](https://github.com/rush86999/atom/pull/1201) · [Guarded saves #1202](https://github.com/rush86999/atom/pull/1202).
- **Governance.** Main now scopes public governance enforcement and budget reads to the signed-in workspace. The exact submitted head passed all required hosted checks, and the merged tree matched the reviewed preview. [Governance reads #1200](https://github.com/rush86999/atom/pull/1200).
- **Long-running work.** Supplier quote recovery and final reply replay are on main. Freight clarification continuation merged as `98fc83238`. A controlled training-coordination run used separate processes for two replies, kept the checklist available during the first wait, and recovered one internal DOCX without duplicate operations. A two-day elapsed version has opened its first 24-hour wait. The second wait starts after the first eligible reply. Real external delivery and the elapsed result are open. [Supplier recovery #1199](https://github.com/rush86999/atom/pull/1199) · [Freight #1196](https://github.com/rush86999/atom/pull/1196) · [Training reply proof](https://github.com/rush86999/atom/commit/722d4b713) · [Elapsed checkpoint](https://github.com/rush86999/atom/commit/d9e69f42b). The [December 6 procurement run](../acceptance/evidence/procurement_repeated_elapsed_20261206/README.md) verified two sequential 24-hour waits with process restarts and one reconciliation. Live vendor delivery remains open.
- **Training and graduation.** A controlled Intern-to-Supervised promotion joined 25 native assignment episodes with a reviewed qualification for the same agent. The promotion and replay shared one audit receipt. At 50 episodes the same agent remained Supervised because its score was below the Autonomous threshold and its receipt covered the earlier tier. Native assignment history merged as `483472111`. Registered-benchmark qualification and Autonomous graduation remain open. [Assignment episodes #1210](https://github.com/rush86999/atom/pull/1210) · [Supervised promotion proof](https://github.com/rush86999/atom/commit/e263240bc) · [Autonomous readiness evidence](https://github.com/rush86999/atom/commit/5406698b2).
- **PostgreSQL assignment recovery.** On the runtime merged through #1210, a controlled PostgreSQL 16.16 database retained one original assignment and one correctly scoped episode across overlapping requests from separate processes and readback from a fresh process. A separate worker exited after flushing the episode and before commit. Recovery found no committed episode, then completed the original assignment while preserving its operation IDs. This is an isolated synthetic-user proof. Hosted PostgreSQL 16.16 also passed replay, simultaneous requests, and precommit-exit recovery on the same backend runtime. Notification delivery and sustained multi-worker operation remain open. [Hosted PostgreSQL receipts](https://github.com/rush86999/atom/commit/ee7e4ed40) · [Assignment episodes #1210](https://github.com/rush86999/atom/pull/1210).
- **Registered employee repeat work.** In an isolated qualification database, the reviewed receipt selected and served the permitted local model for a structured request. The ordinary assignment API separately demonstrated an independent quote during a receiving wait and accepted a numeric reply as a purchase-order-bound record. Source settlement also recovered the original question through the public attachment route. A scripted-model API regression completed reconciliation and the document using the typed reply. In the live local rehearsal, model admission and deadlines prevented terminal execution. The route-marker fix is on main at `19b88c7d` after all 17 required checks passed. The repeat-work successor merged through #1213 and adds plan-revision-aware re-selection and retains the concurrent-edit refusal. The reconciled preview passed 79 targeted tests. [Marker fix #1209](https://github.com/rush86999/atom/pull/1209) · [Repeat-work preview](https://github.com/rush86999/atom/commit/2dc0b3739). The registered benchmark with original materials, qualified public dispatch, terminal restarted readback, and Autonomous graduation all remain open. [Public assignment and verification notes #1213](https://github.com/rush86999/atom/pull/1213).
- **Learning.** The selected email thread now determines the evidence window on main at `417d2fe91`. The merged head passed all 17 required checks. Its combined local preview with external reply continuation passed 43 tests. The external reply continuation merged as `a7b4ab057` after all 17 required checks passed at `271f21c36`. The merged tree matched the verified preview. Post-merge CI remains separate. [Learning #1203](https://github.com/rush86999/atom/pull/1203) · [Reply continuation #1194](https://github.com/rush86999/atom/pull/1194) · [Verification checkpoint](https://github.com/rush86999/atom/commit/14dc5d7a5).
- **Assignment artifacts.** Main verifies each download snapshot against its saved digest before serving a full or partial response. The retained training DOCX resumed in two verified byte ranges that reconstructed the original file. The reviewed PR passed all 17 required checks and merged as `a98ed64f2`. [Download #1212](https://github.com/rush86999/atom/pull/1212) · [Range verification](https://github.com/rush86999/atom/commit/d7ffc5ef1).
- **Procurement on main.** Main binds quotes to exact verified item and supplier records, allows independent work during another step's evidence wait, and binds receiving replies to the authorized source, original correlation, and exact purchase order. The reviewed receiving head passed all 17 required checks and merged as `4f0f2e6dd`. Freight clarification also merged as `98fc83238`. [Receiving #1206](https://github.com/rush86999/atom/pull/1206) · [Quote #1207](https://github.com/rush86999/atom/pull/1207) · [Scoped wait #1208](https://github.com/rush86999/atom/pull/1208) · [Freight #1196](https://github.com/rush86999/atom/pull/1196).
- **Source arrival and document completion.** The recovery merged through #1220 as `3b679b863`. In the controlled local-model run it preserved the original receiving question while the installed local model completed the USD 102.70 quote. After a fresh process opened the saved assignment, the synthetic warehouse record resolved that question and automatically triggered one USD 176.40 reconciliation. The same assignment completed and delivered one Word document containing both totals. Reattaching the record initiated zero model rounds and preserved the exact document. The test relocated the output path inside its database clone. The #1213 integration preview repeated the complete journey and passed 178 local tests. All required checks passed on the reviewed head. The elapsed procurement proof remains in progress after its first real wait. The registered held-out workbook and real third-party delivery remain open. [Procurement recovery #1220](https://github.com/rush86999/atom/pull/1220) · [Combined verification](https://github.com/rush86999/atom/blob/731209760/docs/acceptance/evidence/second-local-model-procurement-20261205/benchmark-procurement-integration-readback.json).

## December 3 verified deliveries

- **Operations.** The 383-table PostgreSQL logical restore below is in main through [#1134](https://github.com/rush86999/atom/pull/1134) at `3bd63c4d6`. The controlled [Office and workspace vector recovery proofs](https://github.com/rush86999/atom/pull/1144) merged at `1adb383fb6`. The tracked report covers separate Office file and workspace vector-store recovery runs. The controlled [PostgreSQL named-point recovery proof](../acceptance/evidence/postgres_named_point_restore_df762f125/README.md) merged through [#1154](https://github.com/rush86999/atom/pull/1154) at `5aef61fc29`. It verified a physical backup, WAL replay to a named point, and authenticated API readback after recovery. Production-volume and off-site recovery, retention, failover, and sustained multi-worker operation remain open.
- **Documents.** [#1138](https://github.com/rush86999/atom/pull/1138) merged at `60a197572`. The hosted PDF, DOCX, and CSV evidence cases passed 153/153. This covers native source units and their evidence boundaries.
- **Governance.** [#1139](https://github.com/rush86999/atom/pull/1139) merged at `cb3b77b85`. Its controlled three-process campaign recorded 5,400 admitted decisions. The measurement covers the instrumented decision path.
- **Long-running assignments.** The original-task information-wait repair merged as `e1d4709e0` after controlled API and served-browser qualification. The named in-app recipient and integrated evidence merged through #1145, #1147, and #1148. A [controlled real-time trial](../acceptance/evidence/task_wait_real_48hour_original_d6d9b82a8/README.md) verified that the original job resumed after 48 hours and 1 minute, produced one durable task, and safely refused a changed replay. External delivery, multi-worker behavior, and live-model qualification remain open. [Runtime #1129](https://github.com/rush86999/atom/pull/1129), [recipient #1145](https://github.com/rush86999/atom/pull/1145), [clock evidence #1147](https://github.com/rush86999/atom/pull/1147), [integrated evidence #1148](https://github.com/rush86999/atom/pull/1148), [initial-information evidence #1149](https://github.com/rush86999/atom/pull/1149).

## December2 current-schema SQL recovery — submitted controlled proof

[PR1134](https://github.com/rush86999/atom/pull/1134) now carries source `97f8740a8dde` and [the current-schema record](POSTGRES_CURRENT_SCHEMA_RESTORE_2026_12_02.md):383table counts/content digests, canonical recorded catalogs, sequences and seven heads match after logical restore. Two fresh restored canonical API processes pass normal-auth identity/scope/Canvas/owner-rule readbacks; source public state stays unchanged and the owned container is removed. PostgreSQL's own bounded CHECK reparse resolves a recorded cast-display difference; raw fingerprints and original negatives remain retained. Status behavior and a changed-CHECK distinction are checked.

Final17delivery gates/current-main/review are pending. The controlled startup gate is not production boot, browser, roles/ACLs/extensions, files/vectors, PITR, container durability or multi-worker/soak qualification. Original143claims/18goals/historical111of123/app_complete:false remain unchanged; this does not close goal16 or whole-app completion.

## December2 task recovery merged; current-source teaching prepared

[PR1115](https://github.com/rush86999/atom/pull/1115) merged as `0f1b4d81f` after all17required checks succeeded at exact `f73ef5f845f1`; the complete merged tree matches that tested head. Four retained packets resolve113source references (including overlap)/70artifact references with zero mismatch;3existing postflight joins passed. Fresh main Docker46824149073 passed; CI46824148973 remains separately observed. Frozen #1113/#1114 predecessors remain preserved. No deployment occurred.

The independent teaching successor freezes product `d7b4bac31` and [evidence `9fb529c5e`](../acceptance/evidence/teaching_source_freshness_d7b4bac31/README.md). It applies the existing current-source checks per own/sibling journal and verifies native conversation source revisions during working-context retrieval without opening the review panel. Current source-owner/scope/session/message material is read without refreshing cached ORM objects or flushing/committing caller edits in the added adapter. Raw history, applicability/ranking, workspace policy and separate execution authority remain.

The declared pre-join source covers345cases each interpreter:338pass/7exact selected original-reader baseline failures. Python3.14review is explicitly173completed passes plus14unfinished cases after its30minute guard; the native29case cohort ran once. No combined JUnit was fabricated. Focused30controls pass each version; actual fresh-process source change and verified-copy corrected review preserve original journal/database state. The packet has21source/63artifact Git references and passing independent evidence joins. Public JSON normalization is explicit; raw logs/scripts and all original negative/guard worlds remain retained.

Normal main join `111bea316` leaves teaching code/tests, the CI step dictionary, relevant model-class definitions and the entire packet unchanged. Post-join focused verification and fresh exact-head hosted qualification remain required before acceptance. Read the [dataset](work_orders/SHARED_LESSON_REFERENCE_FRESHNESS_2026_12_02.md) and [native-source](work_orders/NATIVE_TEACHING_SOURCE_FRESHNESS_2026_12_02.md) work orders and [current handoff](APP_COMPLETION_HANDOFF_2026_12_02.md). These are controlled durable-context/source-validity proofs, not live-model judgment, full employee task execution, browser acceptance or closure of goals6/7.

The independent real-hour reset trial remains unpassed until its actual07:19UTC boundary and postflight. The real48hour information-wait trial cannot pass before December3 21:34UTC. Neither clock is projected or restarted. Original143claim identities/18goals and app_complete:false remain unchanged; older dated pending rows below remain historical, not instructions to repeat closed Project/task work.

## December2 safe exit from retained task requests (locally qualified successor)

Source `e2914d7a54ba` repairs a newly measured dead end after stale task refusal: explicit Discard pending task request binds exact original material in the existing AuditLog slot. It commits a request-cancellation decision, prevents a late original task write, preserves a peer winner and reconciles an original that already completed without undoing it. Uncertain/malformed confirmation retains recovery state. No new ledger, table, permission or profile enablement.

Affected task/chat/Project184tests each on Python3.11/3.14, frontend165, proxy19 and TypeScript0 pass, including both actual independent-connection SQLite first-writer twins. Canonical-auth Chromium also passes stale-edit/discard/fresh-action, cancellation response loss/reload/new-backend-PID/read-only recovery, late original refusal and preservation of an already-completed original. Final3tasks/6task receipts,1user/workspace/tenant and0projects. All owned processes stopped with source unchanged. The first browser harness omitted the existing required date; native validation blocked all task requests. Its failed world is preserved and the corrected fresh world passes on identical product source. [Evidence and independent joins](../acceptance/evidence/task_request_cancellation_e2914d7a5/README.md); [bounded work order](work_orders/TASK_REQUEST_CANCELLATION_2026_12_02.md).

[PR1115](https://github.com/rush86999/atom/pull/1115) carries the cancellation successor; PR1114 remains draft/held. The normal join of documentation-only main53f3cbb2f preserves all executed product and evidence bytes; fresh exact-head hosted checks and final review remain required. Earlier qualified recovery/date packets remain preserved; no duplicate full browser campaign is claimed. This remains targeted Full-test-profile SQLite composition, not Core enablement, full main boot/deployment, PostgreSQL/multi-worker/soak, physical worker cancellation, all chat receipts, a complete goal or whole-app acceptance. Original143claims/18goals/app_complete:false are unchanged.

## December2 original task operations and UTC recovery (submitted successor)

Task source `ac31749c034c` on `codex/task-original-operation-recovery-20261202` closes two measured API gaps locally: a supplied original identity creating duplicate tasks, and stale visible material overwriting a later edit. It reuses the existing UserTask store, shared chat preparation and decision receipt/verification engine. Current authority, exact nullable target material and original request are bound; read-only reconciliation cannot create a missing original. The browser retains one scoped create/update/delete operation before transport, separates original inspection from explicit retry and keeps the raw visible-prior quote. Caller-owned transaction refusal remains preserved.

Final local qualification is167backend/CI controls on each Python version,152frontend tests,17proxy controls and TypeScript0. Actual canonical-auth Chromium in Toronto passed create/lost-confirmation/reload/real-backend-restart recovery, missing-original/no-write/explicit identical retry, update loss/reload recovery and delete loss/reload recovery. Final SQL is1task/4task receipts,1user/workspace/tenant,0projects; all owned processes stopped with source unchanged. A real preceding HTTP200/already_applied response exposed an omitted UTC offset; the repaired task date contract and same visible/picker calendar day are qualified, and the actual original failed receipt also verifies at the new source from a byte-verified read-only copy without touching the original database. [Source-bound packet and independent joins](../acceptance/evidence/task_original_operation_ac31749c0/README.md); [contract and scope](work_orders/TASK_ORIGINAL_OPERATION_RECOVERY_2026_12_02.md).

Earlier product/selector/timing/form-initialization/accounting failures remain retained and classified. The successful test waits for actual input/submit attachment and stable email before one scratch credential submission; no auth policy was changed and no full auth-lifecycle qualification is claimed. This is the existing Full test profile and a targeted SQLite composition with lifespan off; Core is not enabled, no schema/permission/provider is added, and PostgreSQL/multi-worker/soak,all chat receipts,other task branches and whole-family/app ORACLE remain open. Fresh hosted qualification is required before merge. The normal join of main56bb6847e resolved four duplicate squash-history hunks and proved the entire qualified successor/evidence tree unchanged.

Parent [PR1111](https://github.com/rush86999/atom/pull/1111) is merged as56bb6847e after17successful checks, with its entire tree equal to tested65071ae67; fresh post-merge CI46798176785/Docker46798177196 are observed separately. Evidence-only [PR1112](https://github.com/rush86999/atom/pull/1112) merged as53f3cbb2f after17successful checks at9a705c55a; its entire merged tree equals the tested head. Fresh main CI46810541956/Docker46810541944 are tracked independently. [PR1113](https://github.com/rush86999/atom/pull/1113)'s caller-transaction content is included in this task successor; its frozen submitted branch remains unchanged. No whole original goal is closed, and143claims/18goals/app_complete:false are unchanged.

## December2 graduation/Project integration merged; task successor remains separate

[PR1111](https://github.com/rush86999/atom/pull/1111) merged as `56bb6847e` after all17 required checks succeeded at exact `65071ae675cf`, with no requested review changes. The entire merged tree equals that tested head. The owner's review-only administrator authorization was used; no CI or repository setting was bypassed or changed, and no deployment occurred. Fresh main CI46798176785 and Docker46798177196 are observed separately and remain pending. The preceding main90e765721 CI46785232395 and Docker46785232365 both completed successfully.

Evidence-only [PR1112](https://github.com/rush86999/atom/pull/1112) retains the actual Project sign-in/reload/fresh-process recovery packet described below. Its normal main join resolved only a duplicate squash-history goal-map hunk and proved the entire evidence tree unchanged before the merge commit. Runtime, screenshots and23source/13artifact references remain identical; no duplicate Project browser run was made. All17main-target checks passed at9a705c55a, and it merged as53f3cbb2f with identical whole-tree bytes. Fresh main CI46810541956/Docker46810541944 remain independently pending.

The shared task caller-transaction repair [PR1113](https://github.com/rush86999/atom/pull/1113) remains a separate submitted slice. A following task-operation branch at `ac31749c0` has167passing backend/CI controls on each Python version,152frontend tests,17proxy controls and TypeScript0. Earlier actual browser runs at `aef8ec86a` exposed an omitted due-date UTC offset despite HTTP200/already_applied after restart; those failures remain retained. The later bounded correction/browser qualification passed at ac31749c0; cancellation successor e2914d7a5 is now submitted in PR1115 with its own184-per-version,165frontend,19proxy and actual browser/restart packet above. That successor still requires fresh hosted checks/final review and is not merged. This does not change the original143claims/18goals/app_complete:false or qualify whole-task/whole-app, PostgreSQL/multi-worker/soak or live-model behavior.

## December2 original project-save served recovery (bounded pass)

At candidate `65071ae675cf` ([#1111](https://github.com/rush86999/atom/pull/1111)), actual Chromium sign-in used canonical scratch password/JWT/current-User checks without an auth dependency override. An actual verified create committed before its browser confirmation was dropped. Reload plus a fresh backend process recovered the same original by read-only inspection, preserving1project/1receipt with no second save. A separate pre-delivery loss then proved missing-original inspection writes nothing; explicit same-identity/material retry created exactly one second project/receipt. Final reload showed both; independent SQLite joins verified actor/scope/operation/resource/target and2projects/2Project receipts,1user/1workspace/1tenant. [Tracked proof, screenshots and limits](../acceptance/evidence/project_save_served_65071ae67/README.md).

This selected the existing Full test profile in a targeted auth/Projects/profile/onboarding composition with lifespan off; default Core and permissions were unchanged. It is not full main boot, deployment, PostgreSQL/multi-worker/soak or whole-Goal14 acceptance. Three preceding setup failures remain retained and classified as preparation/composition failures, not repaired Product regressions. All owned processes stopped and runtime source was unchanged. Evidence is separate so #1111's running exact-head CI is not reset. Original143claims/18goals/app_complete:false remain unchanged.

## December2 coordination integration merged; independent successors pending

[Integration #1107](https://github.com/rush86999/atom/pull/1107) merged as `90e765721` after all17 required exact-head checks succeeded. Main's entire tree matches tested `9bd1aefb4` byte-for-byte. The normal merge was review-blocked; the owner's explicit review-only administrator authorization was used without changing repository settings, waiving CI, fabricating a separate review or deploying. Fresh main CI46785232395 and Docker46785232365 remain pending independently.

Frozen predecessors #1101/#1102/#1103/#1104/#1106 are unchanged and remain open. Their heads are ancestors of tested9bd and their content is included in main through1107; they were not individually merged. Automatic approval review rejected closing1101 under predecessor preservation; no workaround or further closures were attempted.

A normal-merge combined graduation/Project successor at source `916241331` passes133 distinct controls on each Python version (77Project,53graduation/validator,3CI-preservation). Its frontend and frontend job dictionary exactly match the qualified Project successor, so its139 tests/15proxy/TypeScript evidence is reused at the stated scope. [Combined source-bound evidence](../acceptance/evidence/graduation_projects_integrated_916241331/README.md). Fresh hosted checks remain pending on frozen #1111. The served-browser/restart successor is recorded in the December2 bounded-pass section above and evidence-only [#1112](https://github.com/rush86999/atom/pull/1112); it does not inherit or replace those hosted checks. No whole original goal is closed or rescored.

## December2 original project-save recovery (submitted)

[Draft #1110](https://github.com/rush86999/atom/pull/1110), successor to [#1109](https://github.com/rush86999/atom/pull/1109), binds project writes to current actor/workspace and exact editable material, then retains one original browser save through response loss. Read-only inspection cannot create a missing original; explicit retry keeps the same operation/request. A visible-prior quote preserves a later peer edit, including after an unacknowledged no-change. No profile or permission is widened.

Executed source `e0350f183` passes80 backend/CI controls on both Python3.11 and3.14,139 frontend tests,15 proxy controls and TypeScript; [tracked source-bound logs and limits](../acceptance/evidence/project_original_save_consumer_e0350f183/README.md). Authentication resolution, SQLite/race seams, React/MSW remount and proxy transport are controlled. At this earlier submission cut, served browser/restart/ordinary-token evidence was pending; the later unchanged-runtime #1111 browser pass is recorded above at its targeted Full/SQLite scope. PostgreSQL/multi-worker and complete project-family acceptance remain open. At that submission cut integration #1107 remained frozen; the later merge/readback is recorded above. All143original claims/18goals and app_complete:false remain unchanged.

The separate [graduation reference/helper repair #1108](https://github.com/rush86999/atom/pull/1108) is also a pending bounded successor, not a real-model competence or promotion acceptance.

## December1 original-team startup recovery (submitted successor)

**Latest submitted runtime: `61543409a`.** Independent follow-up reproduced four proxy demotion/deactivation failures in the preceding recovery implementation. The successor reuses canonical accepted-answer reviewer/source/deadline validation in internal probe-only mode, returning before any child claim or dispatch. Valid owner/proxy, refusal, no-claim and adjacent recovery controls pass **57/57 on both Python versions**, and the actual first/last abrupt-exit process twins pass again at this source with original completed SQL rows unchanged. The [successor packet](../acceptance/evidence/coordination_startup_reviewer_61543409a/README.md) preserves the new failure and exact-source evidence. The earlier 41-test checkpoint below is historical and is not inherited as qualification of the successor. Draft1106 still requires hosted integration and final review.

Draft [PR1106](https://github.com/rush86999/atom/pull/1106), stacked on runtime1101, addresses the caller-replay-independent gap left open at the preceding checkpoint. Runtime `2eed85edeba7` extends the existing accepted-wait startup drain to settled coordination children, validates current original authority and exact child material, and invokes the canonical original-team controller. It never replays the completed child's answer; finalized original teams are skips. Frozen-source recovery/CI controls pass **41/41 on Python3.11 and3.14**.

Actual first- and last-child abrupt-exit producer/successor twins pass under controlled generation/budget/episodic transports. Each producer exits with `os._exit(79)` after the public answer commits. A fresh interpreter operates on a readonly snapshot copy of the crashed database. First-child recovery runs only the remaining specialist once with the exact prior output, preserving both original completed SQL rows unchanged; last-child recovery forbids all child execution. Both reach **5 jobs/5 executions/one final receipt**, and repeat startup resumes zero work. The [tracked packet](../acceptance/evidence/coordination_settled_startup_2eed85ede/README.md) at evidence `26be3c81b` preserves the baseline, scripts, limits and 5-source/11-artifact Git references. Original negative/crashed worlds remain retained unchanged.

This is submitted evidence, not independent acceptance or a merged capability. Full application lifespan, SIGKILL, multi-worker/PostgreSQL, live model quality and large-history performance remain unqualified. The existing deadline is an absolute **individual-job** deadline; the coordination public API currently declares no team deadline. This successor makes no new team-deadline or post-settlement deadline-policy claim. The separate actual48hour trial remains active at its own frozen source and cannot pass before December3 21:34:17UTC. All143original claims/18goals and `app_complete:false` remain unchanged.

## December1 original phase and proxy-report repair (submitted)

Independent public probes on the runtime-parent bytes found three gaps: same-agent planning/work collisions on answer resume, a lost parent join not reconciled by exact answer replay, and a proxy answer returning an owner-only team report after its direct group GET was denied. Source42ea4c258 binds the frozen execution, reconciles only the original group after a benign settled-job replay, and reuses one owner-only projection for information and permission callbacks. Current74controls pass on each Python version; [packet](../acceptance/evidence/coordination_phase_resume_42ea4c258/README.md) preserves all prior negatives and explicitly scoped earlier gates. PR1101 stays draft pending fresh exact-head hosted qualification. Startup recovery without a caller replay remains open. The actual48hour direct-job trial and UI successors are separate pinned deliveries. All143claims/18goals and app_complete:false remain unchanged.

## December1 coordination integration and fresh-session recovery

Canonical runtime [PR1101](https://github.com/rush86999/atom/pull/1101) and web [PR1102](https://github.com/rush86999/atom/pull/1102) replace closed unmerged #1099/#1100 with compact evidence references and actual passing security scans. Historical evidence remains retained. Runtime hosted CI at0b37a6947 failed one constructor-bypass budget fixture (141passed/1failed); the exact local negative and real-shaped fixture repair at668d18640 pass142controls on both Python versions. Production runtime is unchanged. Fresh final-head hosted qualification remains required.

Draft [PR1103](https://github.com/rush86999/atom/pull/1103), stacked on1102 at evidence62ec5fbb6, repairs a measured fresh-session discovery gap. At sourceb7c6b33cc a fresh authenticated browser with no cached locator explicitly opens the original question, reloads while waiting, answers it, and reloads both completed controlled outputs. One group/two worker jobs/executions and zero browser coordination POST; earlier missing-discovery and reload-timeout evidence are preserved. Backend42/39cross-version controls,240frontend controls and typecheck pass. See [packet](https://github.com/rush86999/atom/blob/62ec5fbb6d4b1725dba8266057243c82c129be8f/docs/acceptance/evidence/canvas_coordination_discovery_b7c6b33cc/README.md) after the stacked delivery integrates.

These are controlled sequential boundaries, not live-provider quality, all-strategy UI, actual multi-day soak, PostgreSQL/multi-worker or whole-goal acceptance. Original143claim identities/18goals and app_complete:false remain unchanged. Parent order and fresh exact-head checks govern integration; no failed check is bypassed.

## December 1 compact coordination delivery — retained predecessor queue

This predecessor queue is retained; the newer runtime/startup checkpoints above supersede its source/check snapshot.

The current runtime submission is [PR #1101](https://github.com/rush86999/atom/pull/1101), source `0b37a6947`, with all43 executable/test/CI files byte-identical to frozen `bd8d6019a`. Its actual GitGuardian scan passes; fresh hosted qualification is in progress. [Runtime reference](COORDINATION_RUNTIME_EVIDENCE_REFERENCE_2026_12_01.md). Original PR #1099 was closed unmerged because its1,556 evidence files/387commits exceeded the scanner size limit; its branch, source and evidence remain pinned without deletion or history rewrite. Its401-pass coordination job retains its own tree/source scope and is not inherited as a green check on the compact commit.

The stacked web successor is [PR #1102](https://github.com/rush86999/atom/pull/1102), executable source `fe6c9a025`, with all14 source changes identical to frozen `892b2c4ec`. [Web reference](COORDINATION_WEB_EVIDENCE_REFERENCE_2026_12_01.md) records216 shared UI/auth checks, TypeScript, original JSON API controls, bounded browser observations and the real-process information-wait join (3.11new+ordinary2passed/3.14new1passed). A fresh-refusal served browser passes1/1: exact no-effect refusal, typed task retained, no duplicate, zero new jobs/executions/groups/model calls, unchanged audits/member role/peer state. Original PR #1100 is closed superseded; its evidence/negative logs remain retained.

After parent acceptance/merge, the web successor must integrate current main and pass fresh exact-head hosted checks. Paused-browser reload, real multi-day soak, full-app startup, live model quality and PostgreSQL/multiworker qualification remain open. Three-day process-test display is a controlled age projection only. No deployment or whole-goal completion is declared;143 original claims/18 goals and `app_complete:false` remain unchanged. Older dated sections below preserve their historical source scope and do not override this current delivery queue.

## December1 Canvas handoff successor (draft)

The [separate handoff family](work_orders/CANVAS_HANDOFF_CURRENT_AUTHORITY_2026_12_01.md)
repairs measured cross-scope/current-role mutation gaps using the existing Canvas
policy and sealed SQL decision frame. It includes pending/accepted/terminal
transitions, exact nullable material, original-only recovery, scoped reads and
best-effort notifications. Root review additionally reproduced and repaired
accept/reject receipt recovery. Current34controls pass on both interpreters;
complete4file legacy comparisons each match main300/20 and CI preservation692pass.
Final hosted qualification/review remain open; this is not accepted specialist execution, learning,
graduation or a closed app goal. Original143 claims/18 goals and mobile-last scope
remain unchanged.

## November30 Canvas authority and original recovery (draft)

Draft [PR1093](https://github.com/rush86999/atom/pull/1093) binds Canvas context,
manual correction learning, hire attachment/detachment, scoped reads and recall
to current authority and original receipts. The [work order](work_orders/CANVAS_CONTEXT_WRITE_CURRENT_AUTHORITY_2026_11_30.md)
keeps source-bound controlled gates, original negative worlds and actual served
full-profile normal/lost-response/reload observations separate. The final affected
21-file selection at15702100e matches pinned main on both Python versions:
367 passing and the same55 failing identities. The focused53 contracts also pass
on both interpreters. Final-head hosted CI and review remain pending; no green
is inherited.

This is a draft delivery, not closure of Canvas teaching, live learning transfer,
graduation, PostgreSQL/multi-worker or an entire goal. All143 original claims,
18 goals and `app_complete:false` remain unchanged. Historical pending rows below
retain their dated scope.

## November30 feedback merge and package-creation follow-through

[PR1091](https://github.com/rush86999/atom/pull/1091) merged as `cabff3664`
after all17 checks passed at exact `75cb761e5`. The merged tree is identical
to that verified head. Its three packets resolve to their declared Git objects;
production code is unchanged from the recorded browser qualification. Post-merge
CI is observed separately. This is bounded current-authority feedback and original
intent recovery, not live learning transfer or whole-goal acceptance.

The [Skill Builder creation work order](work_orders/SKILL_PACKAGE_CREATE_CURRENT_AUTHORITY_2026_11_30.md)
is an independent successor on that main. It binds current authority and the
original publication, retains a minimal browser intent across uncertainty and
reconciles only the original receipt. Local controls cover50 backend cases on
both Python versions,105 frontend neighborhood cases and served core-deferred /
full normal / full lost-confirmation twins. Final evidence and hosted review are
required before acceptance. It executes no scripts or models and does not enable
the deferred core Governance surface. See the [API contract](../architecture/API_REFERENCE.md).

Earlier dated pending observations below remain history; this checkpoint does not
change143 claim identities,18 canonical goals,111/123 historical functional result
or `app_complete:false`.

## November30 reviewed decisions and web continuation checkpoint

PR1086 merged as e4124610f after17 exact-head checks passed at96534f7aa; its post-merge CI remains separately observed. ParentPR1085 post-merge CI46375553986 and Docker46375554041 both completed successfully. Earlier dated pending observations below are retained as history.

Draft [PR1088](https://github.com/rush86999/atom/pull/1088), including applicantPR1087 and targeting main for hosted checks, binds reviewed-skill decisions to current authority, complete displayed source and an original receipt. Integrated source49bc36b65 passed236 controls on each Python version,31 frontend controls plus TypeScript, and the actual served normal/lost-confirmation browser pair. The [bounded packet](../acceptance/evidence/reviewed_skill_decision_20261130/README.md) records scope and retained negatives. Parent PR1087 is merged as aad7499f0; normal main reconciliation preserves all qualified runtime bytes. Exact new-head hosted checks and final review remain pending. This is not live learning transfer, graduation, day-scale/multi-worker or whole-goal acceptance;143 claim identities,18 goals and app_complete:false remain unchanged.

## November30 task-continuation parent merged

[PR1085](https://github.com/rush86999/atom/pull/1085) merged as bd36cd35f
after all17 checks passed at exact0acd50b95. Main's merged tree is identical
to that verified parent head. Post-merge CI46375553986 and Docker46375554041
are observed in progress; no completed result is assumed. The dependent web
recovery PR1086 is reconciled on that main with its entire tested runtime tree
preserved. Its new exact-head checks remain required. These bounded repairs
do not certify live/day-scale/multi-worker tasks or whole-goal completion.

## November30 reviewed-skill application checkpoint (submitted scope)

The [current-applicant work order](work_orders/REVIEWED_SKILL_APPLY_CURRENT_AUTHORITY_2026_11_29.md)
closes two retained controlled negatives locally: a disabled applying user
could still install a reviewed skill, and lost commit confirmation deleted an
already-committed package. Product `b18ff3617` binds current applying authority
inside promotion and preserves the original package under typed uncertainty.
The [evidence packet](../acceptance/evidence/reviewed_skill_apply_authority_20261130/README.md)
records148passes on each Python version and15 unchanged Git-matched sources.
Hosted review remains pending. This does not qualify live learning transfer,
PostgreSQL concurrency, arbitrary filesystem faults, agent graduation or an
entire goal;143 original claim identities,18 goals and app_complete:false remain.

## November29 workflow-source checkpoint (merged)

[PR1082](https://github.com/rush86999/atom/pull/1082) merged as `4904f170c119` after all17 PR-head checks passed and independent review. The merged tree is byte-identical to the verified head `a95453f72fcf`. Controlled source delivery now covers separate delegated legacy ownership verification, explicit from-now cutover, preserved original/pending work, canonical proof through renewal/transport/catch-up and no-repeat recovery after scoped grant refresh. The real editor exercised proof-only verification, separate consent, upgrade and reload with synthetic session/Graph transport. The [downstream evidence](../acceptance/evidence/workflow_legacy_ownership_downstream_20261129/README.md) records cross-version gates and the [editor packet](../acceptance/evidence/workflow_legacy_ownership_editor_20261129/README.md) preserves the actual served source.

PR-head hosted checks and final source review are complete. Post-merge [CI46233226713](https://github.com/rush86999/atom/actions/runs/46233226713) and Docker46233226635 completed successfully for exact merged head `4904f170c119`; the final CI result was independently read from GitHub after the observer reported completion. Live connector qualification remains open. Core release scope is unchanged. This adds bounded evidence only: all143 original claim identities,18 canonical goals and app_complete:false remain preserved, without re-scoring the app.

## November29 durable task-decision continuation (in progress)

The [task-admission work order](work_orders/AGENT_JOB_TASK_APPROVAL_CONTINUATION_2026_11_29.md) addresses permission decisions that persisted but left their original agent job waiting. The shared-decision checkpoint `41846ed6d` passed313 controls on Python3.11 and3.14 with monitored sources unchanged. Subsequent retained negatives cover shared-service replay, messaging acknowledgement, caller loss, cancellation and receipt-loss recovery. Their current draft uses existing jobs, task registry and conditional finalization; no second runner/table is introduced. Twenty-two task/stop controls and a later49-control local ownership/recovery gate pass on3.11; broader cross-version qualification of the latest changes is pending. This is bounded progress, not acceptance of Goal10 or whole-app readiness. Day-scale operation, broader action approvals and live connected work remain unqualified.

The later `292fab69194d` checkpoint fixes stale ORM certification after a losing finalizer CAS and fences durable agent/execution/physical tenant readback. Four committed-peer twins plus the supported-version JSONB compile guard pass on both interpreters; its expanded source-monitored gates are running. The [prepared prompt-acknowledgement web journey](work_orders/AGENT_TASK_APPROVAL_ASYNC_WEB_JOURNEY_2026_11_29.md) is source-diagnosed only and still needs a real user-boundary baseline. Messaging readiness and caller-loss backend tests do not certify browser responsiveness.

A later real-agent diagnostic audit found private input/error log echoes beyond the earlier facade test double. The source-bound negative controls and cross-caller class-only diagnostic repair are recorded in the [work order](work_orders/AGENT_JOB_TASK_APPROVAL_CONTINUATION_2026_11_29.md). Its17 targeted controls pass on each interpreter while preserving full model instructions and approved business output; wider qualification remains pending. This does not certify arbitrary integration/tool errors or full-app privacy.

The task-consumer local qualification is now **441 passed on each Python version at `83036f6ce814`**, with5,534 unchanged monitored source files matched to Git. [Safe evidence](../acceptance/evidence/agent_task_approval_continuation_20261129/README.md) and the work order retain the negative checkpoints and named historical failures. Hosted exact-head checks and final review remain pending; live/day-scale/multi-worker and the prepared UI acknowledgement journey remain open. No original claim or whole-goal completion state is changed.

## November29 prompt web task decision acknowledgement (in progress)

The [web follow-up](work_orders/AGENT_TASK_APPROVAL_ASYNC_WEB_JOURNEY_2026_11_29.md) now has an actual retained widget negative and a pushed repair at `d61fda5f1554`. The response acknowledges a registered original task before controlled transport finishes, clears the approval banner and explicitly avoids claiming completion. The [bounded packet](../acceptance/evidence/agent_task_approval_web_ack_20261129/README.md) records92 affected backend passes,4 focused component passes and a source-monitored actual widget replay. Original-job progress/reload, caller-loss and broader fault UI remain open; this does not close the work order or a whole goal. PR1085's predecessor continuation delivery remains in exact-head hosted review.

## November29 original-task web recovery (local qualification)

The [current recovery packet](../acceptance/evidence/agent_task_approval_web_recovery_20261129/README.md) covers normal/lost decision confirmation, running/completed reloads on the original task, late-notice failure, mounted HTTP caller loss and current-authority replay refusal. Corrected CI registration plus mounted follow-up controls pass92 per interpreter; the frontend CI selection passes99. The packet retains445passes plus2CI registration failures from the earlier broad gates and their targeted fixes rather than calling that run green. The parent alias replay repair is pushed in PR1085; exact final-head hosted checks and final review remain pending. Live/day-scale/multi-worker and all broader goal requirements remain open.

## November 21 evidence checkpoint

This checkpoint is based on main `9d544273b2ee0125aca7e6db12b9ed07db508eab`.
The observations describe the tested paths and environments. The historical
claim counts, score and completion status are unchanged.

| Area | Observed behavior | Remaining acceptance |
|---|---|---|
| Reviewed employee work | A signed employee-led quote used USD 20.00 in approved freight and produced a USD 370.00 document. A reviewed correction to USD 31.00 produced a new USD 381.00 document. The earlier artifact kept its download digest. Both quotes used a synthetic workbook and a pinned local model. [Reviewed terms #1064](https://github.com/rush86999/atom/pull/1064) merged. | Live connector work, learning transfer and broader model and task coverage remain open. In a separate held-out run, local Llama 3.1 8B applied neither of two persisted lessons. Qwen 2.5 Coder 14B timed out before a response. |
| Durable Canvas grading | Signed Chromium recovered a saved report after a dropped start response. The database retained one submission and one worker claim. A separate backend restart recorded an interrupted grading run and kept an earlier completed report readable. [Durable grading #1065](https://github.com/rush86999/atom/pull/1065) merged. | A signed Canvas-panel Chat replay with pinned local Qwen 14B saved two drafts. Only the bound Canvas retrieved its saved lesson. On Linux, both exact drafts passed the saved case, and the installed taught draft returned the lesson's audit counts on two unseen datasets. A fresh process read the last result. Single-host and broader model and task coverage remain open. [Unattended input #1076](https://github.com/rush86999/atom/pull/1076) is in CI. |
| PostgreSQL installation | [Installer #1055](https://github.com/rush86999/atom/pull/1055) merged. On the current backend, a fresh isolated PostgreSQL 15.20 database recorded seven migration heads. Signed reads after restart found the same Canvas, uploaded document and three starter templates. In a separate run, two Mac app workers shared the Linux PostgreSQL fixture. Restart preserved data and required fresh sign-in. | Session continuity, full Linux Compose deployment and complete historical migration parity remain open. |
| Production frontend | [Compose startup #1069](https://github.com/rush86999/atom/pull/1069) merged. A production Node 22 build served health, login and a compiled asset from the Next.js standalone package. Signed Chromium loaded the protected Agents page and read it again after refresh. | The verification used the standalone frontend with a separate backend. The complete Docker Compose stack remains open. |
| Agent task waits and approvals | A signed browser resumed the same information wait across a backend restart and produced one verified task in a controlled replay. [Pending approval notice #1070](https://github.com/rush86999/atom/pull/1070) merged for running jobs. A saved never-autonomous rule produced one durable pending review before any model or memory call. [Durable approval notice #1072](https://github.com/rush86999/atom/pull/1072) merged and identifies the review on already-waiting jobs. | The information-wait replay used a scripted model response. A separate restart replay found that a recorded reviewer decision can leave its original task waiting. The production continuation repair remains open. |
| Core and Full profiles | A signed Core account opened Agents. The sidebar omitted Tasks, Boards, Automations and Team Chat. Opening Boards directly explained the release scope and offered a keyboard link back to Agents. The profile checks passed 43 backend and 15 frontend tests. | Full-profile user journeys remain subject to individual acceptance. This evidence does not change the default profile. |
| Full-profile Boards | [Keyboard column moves #1071](https://github.com/rush86999/atom/pull/1071) merged. In a signed browser, Enter moved a card to Done, kept focus in the drawer and preserved the card placement on reload. The saved task changed version once. | This is the task column and focus path. Broader Full-profile workflows retain their separate acceptance requirements. |
| Marketplace and scheduling | Signed Chromium imported a private workflow copy, reopened it after refresh and ran a deterministic delay in the editor. A separate production API replay scheduled an imported private copy, restarted the service and recorded one completed result. | External connector workflows and broader live-model execution remain separate acceptance work. |
| WorkDrive and stock invoice | Synthetic WorkDrive tests cover scoped reads. The isolated stock invoice preview sent one approved message through simulated Outlook and consumed its verified reply and preserved two signed review revisions and the corrected verdict across restart. The separate [Stripe payout proof #1075](https://github.com/rush86999/atom/pull/1075) merged after 17 hosted checks and reports bank settlement as unverified. | The requested live workbook replay, independent posted bank settlement, and the full stock invoice journey remain open. [Stock invoice #1035](https://github.com/rush86999/atom/pull/1035) remains in draft. |

## November 20 evidence checkpoint

The app code at `1966ad62281a770e3625401d511e3046d40d3439` matches the tested
`54891026625580427fe805eff52f50f3698999aa` backend and frontend. The
following are bounded observations from disposable test environments.

| Area | Observed behavior | Remaining acceptance |
|---|---|---|
| Voice and budget | Signed Chromium recorded a synthetic microphone, released the audio track on Stop, and sent audio only on Transcribe. Cached local Whisper returned the expected phrase. A second request returned HTTP 429 with visible budget feedback. The model received one inference and the scratch database recorded one billed attempt at USD 0.003120. | Cloud providers and broader audio-quality coverage remain open. |
| Canvas editing and grading | Saved-logic history, restore, concurrent-edit refusal, and display of the graded source and test digests were exercised through signed Canvas flows. [Canvas revision PR #1049](https://github.com/rush86999/atom/pull/1049) and [saved-revision grading PR #1052](https://github.com/rush86999/atom/pull/1052) landed. | Browser and server restart recovery for an in-progress grading run remains open. |
| PostgreSQL production-mode rehearsal | A disposable UTF-8 PostgreSQL 16 database passed signed TXT upload, PostgreSQL lexical search, Canvas readback, and three starter-template checks across two app boots. The draft initializer recorded all seven release heads in the rehearsal. The search test disabled vector search and scoped the query to ingested documents. | The [initializer remains a draft](https://github.com/rush86999/atom/pull/1055), with historical schema parity and deployment integration open. The [runbook documents UTF-8 and seed verification](https://github.com/rush86999/atom/pull/1054). |
| WorkDrive and employee workflow | The retained downloaded-workbook checks exercised a strict synthetic transport. The stock invoice draft has signed approval, correction, handoff, and payout-membership evidence from isolated fixtures. | The exact live WorkDrive workbook replay and independent settlement evidence for [the stock invoice draft](https://github.com/rush86999/atom/pull/1035) remain open. |

## November 19 verification follow-up

Main at `eb0ff2ef55d8d793e3f5c68999a5a5ff8ecd81cd` passed [CI](https://github.com/rush86999/atom/actions/runs/44619619460) and [Docker Build](https://github.com/rush86999/atom/actions/runs/44619619494). The checks below add bounded evidence to the existing goal map. The historical score and `app_complete: false` remain applicable.

| Area | Verification on main |
|---|---|
| Local transcription and budget | The cached Whisper model transcribed a 2.694-second synthetic recording through Atom's local transcription service. One attempt settled for USD 0.002694. The budget blocked a second attempt before inference, another workspace could not use the configured provider, and duplicate settlement returned the original usage record. The model ran offline over loopback. A separate fixture run passed 91 transcription checks. |
| Document lifecycle and WorkDrive | Sixty-five fixture tests covered deletion, lifecycle, workspace-scoped search and file permissions. Sixty-four WorkDrive fixture tests covered strict workbook reads, background delivery, approval reuse and cached workbook values. A fresh live workbook replay remains open. |
| Audit and reviewed learning | Forty-one audit API tests covered ownership, redaction and correction behavior. Sixty-two reviewed-learning tests covered lesson scope and verified application. The retained 34-case browser replay covered keyboard controls and restart persistence on its tested revision. |
| Marketplace and templates | Seventy-nine fixture tests covered workflow marketplace behavior, template readiness, execution resolution and agent publication rules. |

[Stock invoice draft #1035](https://github.com/rush86999/atom/pull/1035) at `8470bb48828d7a3d0f947486fd5f6a1859b59d7e` passed all 17 hosted checks. Its isolated PostgreSQL replay approved a saved review via Atom's API, then two fresh processes resumed it and returned the same single durable run. The Stripe checks verified lineage from invoice allocation to a balance transaction using synthetic provider responses. Public launch wiring, browser retry handling, the scoped reviewer view and bank settlement remain open.

## November 19 evidence checkpoint

Observed main is `0016ee66873789e9182793e874c84f43ce43a02a`. This checkpoint preserves the 143 claim identities, 18 goals, historical score, and open whole-app status.

| Main change | Observed scope |
|---|---|
| [Voice and local transcription #1016](https://github.com/rush86999/atom/pull/1016) | A synthetic browser recording was submitted through the ordinary Voice path and transcribed by a locally configured Whisper model. The budget replay recorded the actual transcription spend and returned a hard-stop response. |
| [Workflow main-agent execution #1017](https://github.com/rush86999/atom/pull/1017) | A date scheduler ran a scoped synthetic text step through a local Ollama model and persisted a receipt. Seventy focused tests passed. |
| [Workflow receipt ownership #1018](https://github.com/rush86999/atom/pull/1018) | The saved run returned its text and model to the owner in a fresh application process. A same-tenant peer and a foreign user were refused. The editor can retry a failed receipt read. Thirty-three backend and thirteen editor tests passed. |
| [Generic workflow AI and editor refresh #1019](https://github.com/rush86999/atom/pull/1019) | A synthetic scheduled generic summary used a local model. The editor refreshed the receipt when the run finished. The combined suite passed 263 tests, followed by 31 focused tests and 14 editor tests. |

The supervisor's retained browser audit download matched all eight rows of the selected workspace timeline. The original network assertion captured background refresh traffic and remains unresolved. Core and explicit full returned their expected profile configuration through the mounted product route. Full-profile journey coverage remains open.

[Workflow cancellation #1021](https://github.com/rush86999/atom/pull/1021) merged after the required hosted checks passed. Cancellation passed controlled SQLite and PostgreSQL probes, including separate-process finalization and a restored audit receipt. [Team Chat #1020](https://github.com/rush86999/atom/pull/1020) merged after all 17 hosted checks passed. Team Chat passed a synthetic two-member browser journey and a membership revocation replay. The projected combined tree passed all five changed backend test files, with 81 tests and two subtests. The evidence is scoped to the exercised paths.

Two further candidates are undergoing hosted checks. [Storage diagnostic #1022](https://github.com/rush86999/atom/pull/1022) correctly reported healthy local memory alongside portable-drive acceptance worlds in a read-only probe. A four-layout check covered local, linked, missing, and dangling stores. [Setup and provider defaults #1023](https://github.com/rush86999/atom/pull/1023) passed six OpenCode Go and Zen configuration tests, validation of both sample Compose files, and a local link check covering 331 paths and ten section anchors. Container startup and live provider connectivity remain open.

Marketplace import and editor persistence were verified separately from execution. The stock invoice template produced conflicting durable outcomes in two authenticated scratch replays. The editor marked simulated operations complete, while the Workflows list failed at the unregistered knowledge lookup. Both attempts used synthetic inputs. [Template execution feedback and admission #1024](https://github.com/rush86999/atom/pull/1024) remains in hosted checks. Its local replay refused the unsupported invoice and empty templates before creating a run, while supported summary and delay examples completed. Real invoice execution remains open.

Goal 13 remains open for live Fleet acceptance. The retained case 9 reached a completed API state and persisted an attributed synthesis from two specialists. The verifier rejected the receipt because its tenant scope did not match, so the case remains failed. The subsequent scope repair requires its own live acceptance evidence.

Goal 17 has a local API baseline on the backend source at `3c40fe0e`. The signed-in synthetic replay used one account and loopback Uvicorn in full profile. Each route and concurrency level measured 64 requests after warmup. The table reports milliseconds.

| Route | Concurrent requests | p50 | p95 |
|---|---:|---:|---:|
| Dashboard feed | 1 | 8.7 | 12.3 |
| Dashboard feed | 4 | 28.0 | 49.5 |
| Documents list (limit 100) | 1 | 11.0 | 13.6 |
| Documents list (limit 100) | 4 | 36.6 | 100.0 |

Production throughput and comparative claims require separate measurements.

## November 18 evidence checkpoint — product readiness (bounded, synthetic)

Observed main: `0b932af6d47afdc33a6fbd0119eaf6f9cd59569d`. This checkpoint adds
dated, synthetic, bounded observations only. It preserves the **143** original
claim identities, **18** canonical goals, the historical **111/123 functional
result (90.2%)**, `app_complete: false`, every retained negative and the frozen
acceptance ledger. It changes no score, promotes no deferred surface, and makes
no whole-goal or whole-app claim. **Whole-app readiness remains open.**

| PR | State | Bounded synthetic observation |
|---|---|---|
| [#1004](https://github.com/rush86999/atom/pull/1004) | merged | Persisted completed workflow audit |
| [#1005](https://github.com/rush86999/atom/pull/1005) | merged | Scoped reviewer receipt in a signed-in browser |
| [#1006](https://github.com/rush86999/atom/pull/1006) | merged | Document picker failure and a successful same-file retry |
| [#1007](https://github.com/rush86999/atom/pull/1007) | merged | Unified Search: **47 tests** and signed-in same-account Markdown upload/search |
| [#1008](https://github.com/rush86999/atom/pull/1008) | merged | Boards error and retry: **46 Jest** regression cases plus browser evidence |
| [#1009](https://github.com/rush86999/atom/pull/1009) | merged | Finance: **24 frontend** and **37 backend** tests; the signed-in browser confirmed a missing metric and recovery after an interrupted read |
| [#1010](https://github.com/rush86999/atom/pull/1010) | merged | Health: **23 Jest** tests; real advice/refresh with signed-in retry, no intervention execution |
| [#1011](https://github.com/rush86999/atom/pull/1011) | merged | Risk scope: **42 tests** and authorized synthetic records |
| [#1013](https://github.com/rush86999/atom/pull/1013) | merged | Health Risk cards rendered cancellation, invoice, and refund for an authorized synthetic workspace; **26 Jest** cases passed |
| [#1015](https://github.com/rush86999/atom/pull/1015) | merged | Subscription Waste: both installed routes returned the expected signed-in synthetic record; **111 backend** tests passed on the tree combined with #1013 |
| [#1014](https://github.com/rush86999/atom/pull/1014) | merged | Marketplace: an admin imported the invoice template and reopened all six steps after a backend restart. A member could preview and received HTTP 403 on import. All **17 hosted checks** passed on the original PR revision |

Other full-profile observations are synthetic only: the Agents list and four
maturity tiers rendered (no agent run); Marketplace showed **28 templates** and
an invoice follow-up preview (no import); BPE and Runtime Settings performed a
harmless save/reset; the Learning admin panel loaded and refreshed (no judge
execution); Voice started and released one synthetic microphone track (the
detector simulates, and real detection remains open). The queued tree passed
**33** Voice and Whisper backend checks. Signed-in recording-to-transcription
with a normally configured local provider remains open. Team Chat remains a
maintenance placeholder. WorkDrive issue
[#620](https://github.com/rush86999/atom/issues/620) is closed.

On merged Cards, a signed-in synthetic Learning replay used Tab and Enter to
open and save a correction, then confirm and promote the revised lesson. All
305 pre-restart checks and all ten Learning post-restart checks passed,
including revision history, reason, and actor. The broader supervisor export
browser assertion failed when the audit overview refreshed during the download
window. A controlled component test triggered the overview refresh separately
and observed no additional calls from the download action.

On the queued Marketplace tree, seven isolated task-wait tests passed for
independent work, process restart, crash recovery, source revocation, and job
isolation. Seven scheduler tests passed for process restart, recovery, and
scheduled pipeline jobs. Live-model and multi-worker verification remain open.

Goal 17 has an exact merged-main **local sequential** benchmark only: **5
warm-up plus 50 measured** requests per path, p95 **Dashboard 10.0 ms** and
**Documents list 11.2 ms**. No production, concurrent-user, comparative or
whole-goal performance claim follows.

These are bounded synthetic observations. They do not establish live models,
connectors, PostgreSQL or multi-worker behavior, operator deployment, or
whole-app readiness.

## Release facts at this cut — merged #996

[PR #996](https://github.com/rush86999/atom/pull/996) merged into main at
`dac04463c4e3c5621bd083a7f2b6fe2a012b27a5`, with sole parent `160621dfa898ff1d17e749606d41ec3721629b3a`. The merged tree
`35c9e6d19f0f14163f838eea5d1079b5491e584f` matches the exact PR head `463cd4b14073a4d6da523410add30f034f8233d6`, where all 17 checks passed.
The release contains the readiness refresh and the test-only Microsoft
disconnect regression. That regression exercises the mounted API with
fixture authentication. Live OAuth and a browser disconnect remain open.

[Main CI 44247328140](https://github.com/rush86999/atom/actions/runs/44247328140)
and [Docker 44247328218](https://github.com/rush86999/atom/actions/runs/44247328218)
were in progress at this observation. Both #995 post-merge runs have passed.

The [Goal 3 retrieval record](CURRENT_READINESS_EVIDENCE_INDEX_2026_11_14.md#goal-3)
adds source-bound lexical, restart, deletion, semantic and citation evidence
from merged #995. The same record documents the verified first-launch admin
semantic retrieval repair merged in #998. The replay covered a retained
synthetic workspace and both historical and new uploads.

## Release facts at this cut — merged #995

| Fact | Actual source |
|---|---|
| Observed main | `160621dfa898ff1d17e749606d41ec3721629b3a` — Use verified indexed text for legacy assignment uploads (PR [#995](https://github.com/rush86999/atom/pull/995)); tree `999135d242a36e7221764a580503b2f7553f3dc6`, sole parent `d701872287b16f1e74b512aa7b81fb40b92fe69a` (#994) |
| #995 exact PR head | `5d9ced7e865d32ef889a263e1d4103f5e5d4ef91` — all **17** exact-head checks successful, including GitGuardian; the merge tree equals the exact PR-head tree |
| #995 qualified scope | The exact legacy `POST /api/document-ingestion/upload` lane is checked by the unchanged synthetic campaign at **18/18**: DOCX with the correct **USD 370.00** total, workbook source and matching SHA-256, restart/reconciliation without a second send, cancellation and resend protection. **162** focused/adjacent tests passed on the byte-identical patch. Only the producer's persisted index-only locator (`upload:<name>`) is classified, and only after the existing workspace/tenant, principal, row-freshness and indexed-revision checks; materialized uploads keep local-file/hash checks; connector and org-bundle locators are not classified. **Synthetic campaign and offline test evidence only; no cloud, model or browser effect is assumed** |
| #995 retained negative | The earlier **5 PASS / 7 FAIL / 6 NOT EVALUATED** legacy campaign remains a failure record on its earlier baseline. The 18/18 result applies to the producer's own index-only locator and does not adjudicate connector or org-bundle locators, ordinary UI, or every TASK-WAIT branch |
| #995 post-merge main | [CI 44239946831](https://github.com/rush86999/atom/actions/runs/44239946831) and [Docker 44239946783](https://github.com/rush86999/atom/actions/runs/44239946783) were **pending** at the observed cut; no completed, failed or performance result is claimed |
| Predecessor #994 post-merge main | [CI 44233465790](https://github.com/rush86999/atom/actions/runs/44233465790) and [Docker 44233465698](https://github.com/rush86999/atom/actions/runs/44233465698) have since passed, after their **pending** record at the #994 cut |

The #995 qualification is **scoped legacy-ingestion source-representation
evidence**. It is not ordinary UI/browser acceptance, a live-model result, a
connector/org-bundle adjudication, or a whole-Goal 10/whole-app completion
claim.

## Release facts at the #994 cut (2026-11-18, retained)

| Fact | Actual source |
|---|---|
| Observed main | `d701872287b16f1e74b512aa7b81fb40b92fe69a` — Make audit evidence and Learning corrections traceable (PR [#994](https://github.com/rush86999/atom/pull/994)); tree `fa66625df9423938e190d17c3425ed59d4e4ffb6`, sole parent `a33e8d8ab9352fa59324ebc067772fea4efe24d2` (#993) |
| #994 exact PR head | `b57be40f5183c294c91f81e659e1518a7daaf8dd` — all **17** exact-head checks successful; merge tree equals the PR-head tree. Receipts: `/private/tmp/atom-pr994-final-merge-receipt.json` and `/private/tmp/atom-pr994-qualified-merge-result-20261117.json` |
| #994 qualified scope | **520 browser assertions** and **34 acceptance cases** across the audit and Learning phases, including evidence download, truthful correction receipt, refusal, revision history, reapproval, restart readback and role boundaries; **49** selected audit/agent-access/header tests and **692** CI-contract checks. An offline recheck in a distinct local output tree held one intercepted request **1,501 ms** (1,338 ms to the pending UI snapshot plus 163 ms to release) and matched all **42** original evidence files by hash. **Synthetic browser and persistence evidence only** |
| #994 retained verifier failure | The original verifier failure is retained as the obsolete `delayed switch report has no recorded latency` assertion. The immutable run summary still says `failed`; the 1,501 ms hold is a captured request-stage hold, not end-user latency, and the historical artifact was not rewritten |
| #994 post-merge main | [CI 44233465790](https://github.com/rush86999/atom/actions/runs/44233465790) and [Docker 44233465698](https://github.com/rush86999/atom/actions/runs/44233465698) were **pending** at this cut; no completed, failed or performance result is claimed |
| #993 ordinary workbook upload | PR [#993](https://github.com/rush86999/atom/pull/993) → `a33e8d8ab9352fa59324ebc067772fea4efe24d2`, tree `a69fc37d3ecea25746b317b55944adf711f63d06`, exact head `3ae4a03c4a9d8d671b4bb6d68ff6d965b3025352` with all **17** checks successful. The isolated ordinary-upload campaign improved **14/18 → 18/18** on the fix: DOCX with the correct **USD 370.00** total, workbook source and matching SHA-256, restart/reconciliation without a second send, cancellation and resend protection; **692** CI-contract checks |
| #993 post-merge main | [CI 44217198387](https://github.com/rush86999/atom/actions/runs/44217198387) passed on **attempt 2** after the Python 3.11 package download broke attempt 1; [Docker 44217198440](https://github.com/rush86999/atom/actions/runs/44217198440) passed |
| #993 / TASK-WAIT boundary | The **normal `/api/documents/upload` route only**. The legacy text-only ingestion route and its replay are **not adjudicated**; the prior **5 PASS / 7 FAIL / 6 NOT EVALUATED** legacy campaign remains a negative. No claim is made that the legacy route is repaired or assignable, or that every TASK-WAIT branch is supported |

The #994 qualification is **scoped audit/Learning correction and persistence evidence**. It is not a compliance certification, a broader audit-integrity proof, a live-model result or a whole-goal/whole-app completion claim.

## Release facts at the #990 cut (retained)

| Fact | Actual source |
|---|---|
| Observed main | `a7eccddb45872182a6e2af096b0ad4ee0516b7e6` — preserve reviewed approval parameters through dispatch and decision history (PR [#990](https://github.com/rush86999/atom/pull/990)); application bytes include #990 on top of #987, #988 and #991 |
| Merged tree | `d2424e36f83f90e06ab60148aca290690e3a8a70` — equal to the exact #990 PR-head tree |
| Sole parent | `31e2aebf7cec3fe265e131a1ad27374bbe082654` (PR [#987](https://github.com/rush86999/atom/pull/987)) |
| #990 exact PR head | `a84de131cf37fc9dd5d10bc00a0265f29843171c` — all **17** check runs completed successfully, including `backend-core-extra-isolated`, `backend-tests` and GitGuardian. The squash merge keeps the PR-head tree `d2424e36`; merge/tree identity, unchanged protections and empty review threads are recorded in `/private/tmp/atom-pr990-final-merge-receipt.json` and `/private/tmp/atom-pr990-qualified-merge-result-v3-20261117.json` |
| #990 qualified scope | **3 independent integrated targeted tests** and **692 CI-contract checks** at the integrated head. The local compatibility repair `007f43b555656b36f1a92b9003d1d8c71ec24c02` also passed 26 guided, 139 common decision, 167 adjacent approval, 73 checkpoint and 94 regression controls; the wider 264-node sweep passed 257 with 7 failures reproduced identically on unchanged `85fbd6357`. **Scoped correction/compat tests only: there is no broad replay at the integrated or merged tree** |
| #990 post-merge main | [CI 44201417963](https://github.com/rush86999/atom/actions/runs/44201417963) and [Docker 44201418036](https://github.com/rush86999/atom/actions/runs/44201418036) were **pending as of the merge**; no completed, failed or performance result is claimed here |
| Preceding main (#987) | `31e2aebf7cec3fe265e131a1ad27374bbe082654` — durable chat ownership and scoped history access; merged tree `991cd1cf96aeead642d6455c4352c92e673b8441`, sole parent `4071ef9ba11f68e645c4514ce7621fa9db9403c8` (#991) |
| #987 exact PR head (retained) | `8b0e5367af0bbf840c173b849e01c9e5888afddb` — all **17** check runs completed successfully (including `backend-tests` and GitGuardian). The squash merge keeps the PR-head tree `991cd1cf`; merge/tree identity and unchanged protections are recorded in `/private/tmp/atom-pr987-final-merge-receipt.json` |
| #987 qualified scope (retained) | **1,483 independent tests** on the pre-merge source `070d1b46b` (tree `ee098d8b1`, the same tracked tree as `395cbb`); after integration with main the non-CI feature patch is independently identical and **692** CI-contract checks pass. There is **no broad replay at the integrated head** |
| #987 post-merge main (retained) | [CI 44192476933](https://github.com/rush86999/atom/actions/runs/44192476933) and [Docker 44192476883](https://github.com/rush86999/atom/actions/runs/44192476883) were **started** at exact `31e2aebf`; no completed, failed or performance result is claimed here |
| #991 acceptance-world storage preflight (retained) | PR [#991](https://github.com/rush86999/atom/pull/991) → `4071ef9ba` |
| #991 exact PR head (retained) | `734725186b2d5d41b0fc19b1e451cbfeae6a44fe` — all **17** check runs completed successfully (including `backend-tests` and GitGuardian); merge/tree identity and unchanged protections are recorded in `/private/tmp/atom-pr991-final-merge-receipt.json` |
| #991 qualified scope (retained) | Root re-ran the launcher file as **29 independent storage-preflight tests**; current-main integration preserves all non-CI feature changes and the worker **692** CI-contract checks; no browser run was made. Storage preflight only, not browser acceptance |
| #988 graduation evidence binding (retained) | PR [#988](https://github.com/rush86999/atom/pull/988) → `59fa6b64b` |
| #988 exact PR head (retained) | `4459e680d22fb688191436a81d1a6336e064eaa2` — all **17** check runs completed successfully; merge `59fa6b64b`, tree `b4fd6ed0b`, parent `ba66f5e22`, recorded in `/private/tmp/atom-pr988-final-merge-receipt.json` |
| #988 qualified scope (retained) | Root **706 current-head CI checks** at `4459e680d`; the earlier **1,034-check** synthetic product gate transfers because all **18,927** non-CI tracked entries are exact. Those two counts overlap and are **not** additive. Synthetic campaign evidence only; real served-model quality remains **unknown** |
| Structured wire contracts | PR [#980](https://github.com/rush86999/atom/pull/980) → `ecce2df80e1949083405eeb1e56a417dc5bbefee` |
| PostgreSQL existing-table lineage | PR [#981](https://github.com/rush86999/atom/pull/981) → `0ef449aeae4235b31ba0e1d7d83bdc1f585b07fe` |
| CI per-test durations | PR [#982](https://github.com/rush86999/atom/pull/982) → `708b7ae2dd1971b34a523a34dc887e9db736a21a` (reporting only) |
| Canvas historical wording | PR [#983](https://github.com/rush86999/atom/pull/983) → `fbabef87fe85a00f9d9fea9f97fd3c43c9c99752` (documentation only) |
| Explicit collaboration authority | PR [#984](https://github.com/rush86999/atom/pull/984) → `7f7952c65cd8014fcf60da6bce51720f85658ea9` |
| M3 canonical final reply | PR [#985](https://github.com/rush86999/atom/pull/985) → `7e51e097675943a72ebc31067187e17cdac505a2` |
| Task-profile isolation | PR [#986](https://github.com/rush86999/atom/pull/986) → `8afac828c8d96d9b7773522fdcfc938ec2458fdc` |
| CI lineage-preserving lanes | PR [#989](https://github.com/rush86999/atom/pull/989) → `ba66f5e22`; 79 post-setup core/extra step dictionaries unchanged and registered once across four lanes (19 / 20 / 14 / 26) |

### Retained prior-cut facts (unchanged records)

| Fact | Actual source |
|---|---|
| #989 exact PR head | `0e1b9065e55d00e717db6a62e82fbdf25697683a` — all **17** check runs completed successfully; branch protections and rules verified unchanged. Root receipt: `/private/tmp/atom-pr989-root-actual-merge-verification-20261117.json` |
| #989 post-merge main | [Docker Build 44157075848](https://github.com/rush86999/atom/actions/runs/44157075848) recorded successful; [CI 44157075691](https://github.com/rush86999/atom/actions/runs/44157075691) later observed completed successfully at exact `ba66f5e22` (46m 14s first attempt). Delivery only — not application latency |
| Preceding documentation cut | `1453f2cf42e822943e52390ef2c7b0d544609c20` (PR [#979](https://github.com/rush86999/atom/pull/979)); tree `7734fb38a8574963db90bc149f8367d2719b81ea`, parent `02c9b1674`. All 15 exact-head checks successful; post-merge main checks were pending at that cut and are not re-queried here |
| Learning merge | PR [#975](https://github.com/rush86999/atom/pull/975) → `7a22e6d0748057d80b4bf198fca9916e1ee55765` |
| Activity merge | PR [#976](https://github.com/rush86999/atom/pull/976) → `8b48dd84ad845e79c27bfcfa45cae669586d2b88` |
| Document authority merge | PR [#978](https://github.com/rush86999/atom/pull/978) → `02c9b16744e4fc9cfe7c81dce2ebf82cac7bf909`; exact PR head `8c142c101` had all **15** checks successful; actual Git tree and parent independently verified |
| #978 post-merge main | [CI 44011603158](https://github.com/rush86999/atom/actions/runs/44011603158) and [Docker 44011603162](https://github.com/rush86999/atom/actions/runs/44011603162) — both completed successfully at exact merge `02c9b1674`; independently re-queried on November 17 |
| Task-family merge | PR [#977](https://github.com/rush86999/atom/pull/977) → `0e9b0dfc9c7ee41b047714c1e1a5fc8a1f2bb464` |
| #977 exact PR head | `488e956c688383d2a220b05442fb47b51c8cc4f4` — all **15** check runs completed successfully (independently queried) |
| #977 post-merge main | [CI 43985428885](https://github.com/rush86999/atom/actions/runs/43985428885) and [Docker 43985428863](https://github.com/rush86999/atom/actions/runs/43985428863) — both completed successfully on exact merge `0e9b0dfc9`; root independently re-queried both runs on 2026-11-17 |
| #976 post-merge main | [CI 43950917401](https://github.com/rush86999/atom/actions/runs/43950917401) and [Docker 43950917434](https://github.com/rush86999/atom/actions/runs/43950917434) — both successful |
| #975 post-merge main | [CI 43934281143](https://github.com/rush86999/atom/actions/runs/43934281143) and [Docker 43934281125](https://github.com/rush86999/atom/actions/runs/43934281125) — both successful |

The merge/CI facts above are delivery status only. They do not qualify real-model
quality, PostgreSQL migration/runtime, deployment, application performance, or
any whole goal.

## Open queue at the 2026-11-17 #990 cut — dated and unqualified

These are **open candidates or bounded records**, not acceptance credit. The
detail is recorded only because it was current at the stated cut; it may be
stale and no CI state is asserted by this worker beyond the receipts named.

- **PR #990 older published variant — preserved hosted failure (not the merged
  head).** `85fbd6357f7e30efe3718c22fc2782fce94edaa4` (tree `83c72091`, parent
  `4071ef9ba`) remains the **dated record** of hosted run `44184658257`, which
  failed `backend-core-extra-isolated` job `134397829262` in
  `test_guided_hitl_approval_creates_one_reviewed_agent`: the first guided
  create returned 200, while the duplicate approval returned 409
  `DECISION_CONFLICT` where the established alias endpoint contract expects
  plain 400. That failure stays preserved as dated evidence; the **81** root
  repair tests at that pinned head remain real but do not cover that path.
- **PR #990 merged repair — scope and side-effect limits.** The local
  compatibility repair `007f43b555656b36f1a92b9003d1d8c71ec24c02` (tree
  `74333d47`, two files) restores the alias route's plain 400 only for a
  decision repeated on an already-terminal row, after every existing auth,
  scope, role, never-autonomous and preflight gate. The shared writer keeps its
  strict 409 `DECISION_CONFLICT`, so genuine claim races are unchanged; the
  legacy agent route keeps its independent idempotent-200 semantics. The repeat
  performs **no side effect**: no parameter/history rewrite, no status change,
  no scheduler call and no resume. Merged as part of #990 at
  `a7eccddb`/tree `d2424e36`; the qualification is scoped correction/compat
  evidence only, with no broad replay, PostgreSQL, browser, restart or
  whole-goal claim. The post-merge main CI/Docker runs were pending as of the
  merge.
- Audit member-route candidate `76a3bbc15e029dc293e0ba4e28c7adf39505c4ea`
  (tree `13ed22d5a5a6dc7227c836e5468ee9d8d70102f`) is integrated at
  `72f9a8bab6efc1238a99bbfaebef075b1d43c5d6` (tree
  `45edc4087b29be1a2e6a6c54b6bbc9df9247f10f`) atop the actual main
  `31e2aebf`. The frontend tree is identical
  (`3c54891feb4840335ee47f2eb6dd2911d42d90d8`), so the integration adds no
  frontend byte. The candidate remains **unmerged**, so it carries no
  shipped-behavior or acceptance credit. It narrowly moves `/audit-trail` from
  deferred `governance` to enabled `activity` in the backend route table and
  the frontend core fallback; `/admin`, forensics, risk, system-status and the
  harness-evolution dashboard stay governance-only, and the historical
  acceptance-ledger bytes are unchanged. Root independently ran **83**
  profile, audit owner-scope/correction and supervisor-gate checks; the worker
  reports 15 Jest tests and a clean TypeScript check.
- **Audit core2 browser run at `72f9a8ba` — member login, core mount and two
  reads, then a dialog abort.** The fresh isolated run `audit-core2`
  (`/private/tmp/atom-audit-browser-core-72f9a8-20261117`) passed real member
  login (`signin.navigation` 200, exact return `/learning`, 200 session, cookie
  and user present, intended synthetic member email) and the audit **core
  mount** itself: exactly **one** `/api/audit/summary` read and **one**
  `/api/audit/executions` read, both 200. It then failed the very next check,
  `audit.mount.visible_dialogs` (actual **1**, expected **0**), and aborted
  before any correction, learning/export, provider mutation or restart phase.
  The failed report's request log and empty UI snapshots do not identify the
  dialog; a read-only diagnosis traced the only default-mounted candidate to
  the first-run `OnboardingWizard` and its asynchronous status gate rather than
  an Audit Explorer defect. This is **not** browser or restart acceptance, and
  the core mount/read success does not qualify corrections, learning,
  export or restart.
- **Audit first-run dialog diagnostic — the open thread at this cut.** A new
  isolated runtime (`/private/tmp/atom-audit-browser-dialogid-20261117`, run
  label `audit-core2-dialogid`, default first-run seed) was created with a
  fresh build and the reviewed identity/timing instrument only. The first-run
  diagnostic is the active next step; no dismissal, seeding change, product
  fix or acceptance is recorded here.
- Audit/Learning browser **replay2** (pinned source `60a8b7050`, build
  `j7CZbuv5eLLT0wE6OnYyZ`) remains the earlier dated record: real browser
  same-origin sign-in **passed** with the intended seeded member and
  secure/httpOnly cookies; the credentials callback returned 200 with no CSRF
  refusal or error and the shell stayed alive. The run then failed its first
  **route** assertion because the core product profile classified
  `/audit-trail` as deferred `governance` while the sidebar advertised it as
  `activity`. Zero audit reads, corrections or provider calls occurred. That
  defect is what the unmerged candidate above targets; replay2 itself remains
  a failure and is not browser or restart acceptance.
- **TASK-WAIT-01 current-main revocation contract — 1 passed.** The focused
  contract file `backend/tests/test_task_wait_source_revocation.py` was run
  against the pinned code at this cut (checkout `49402b9e4`, whose non-doc
  bytes equal `31e2aebf`; the new main `a7eccddb` changed no wait source):
  exit **0**, JUnit `tests` **1**, `failures` **0**, `errors` **0**,
  `skipped` **0**, suite time **3.240 s** (pytest total 17.25 s, 1 passed).
  It records the revoked local grant refusing the source answer **403** before
  any read/quote, the exact question staying open, and the valid twin
  completing one verified quote. The revocation is still a **direct
  `IntegrationToken.status` row mutation**, not an ordinary route, and no
  browser episode was run.
- **TASK-WAIT-01 legacy-ingestion campaign — partial negative, 5 PASS / 7
  FAIL / 6 NOT EVALUATED.** The unchanged normal-app campaign
  `scripts/acceptance/employee_g5_remaining_normal_app.py` was executed at the
  pinned source. Observed passes: normal upload accepted; distinct branch
  operation receipts (`7dc040c9…` ≠ `eb6cc947…`); selective branch
  re-evaluation with one prior result; late response after cancellation
  refused 409 with the assignment `cancelled`; both branch receipts survived
  cancellation. Observed failures: artifact run (checks 2–5), independent
  branch/wait completion and the retained waiting operation (checks 6 and 9),
  and controlled-outbound approval (check 12). Checks 13–18 were never run
  because the harness aborted on a **409** from `POST …/approve/send`; no
  `report.json`/`REPORT.md` exists, so those checks are **NOT EVALUATED**, not
  failed. The traced single causal chain is the **source representation**: the
  campaign uploads through the text-only
  `POST /api/document-ingestion/upload`, which writes
  `file_path="upload:<name>"` and never materializes bytes, while the current
  consumption gate requires a real local file; `document.text` applies, then
  `_source_consumption_gap` re-authorizes and parks the source with
  `source_unavailable`. The 409 on `/approve/send` is the route's correct
  guard for a step with no prepared approval request, not a second defect. The
  real product negative is the accept-then-park inconsistency for text-only
  ingestion uploads; whether such uploads are meant to be assignable is a
  product decision this run does not establish.
- **TASK-WAIT-01 next diagnostic — source representation and ordinary route
  replay pending.** The exact discriminator is to replace only the campaign
  upload call with the ordinary UI/assignment route
  `POST /api/documents/upload` (reading its `id` field) and rerun unchanged;
  a minimal replay variant and its limits were prepared, **not executed**.
  The diagnosis of the source representation and the ordinary-route replay are
  therefore **pending** at this cut. Opaque/text-only ingestion uploads are
  **not** shown to work, be assignable or be released, and no release or
  whole-app G5 claim is made.

Earlier root runs remain retained negatives: the broader 16-file replay at
local `69f12d7388f9a141134dc9434d1244a08e965abe` finished with **1,424 passed
and 59 failed** of 1,483, with no errors or skips. Those failures were later
diagnosed as stale legacy test fixtures, not product regressions: every
failing path was already byte-identical to `ba66`, they were repaired
tests-only inside #987, and the final pre-merge replay passed all **1,483**.
The integrated head still has no broad replay, and the failed run is not erased
by the repair.

Later root CI observation on November 17: main #989's
[CI 44157075691](https://github.com/rush86999/atom/actions/runs/44157075691)
completed successfully at exact `ba66f5e22`. Its first attempt took 46m 14s
from workflow start to the last job finishing, compared with 68m 24s for
[main #986 CI 44141818847](https://github.com/rush86999/atom/actions/runs/44141818847)
at exact `8afac828c`. These are two observed successful hosted runs, not a
controlled benchmark: cache, runner contention and queue differences were not
normalized. This is delivery evidence, not application latency or Goal 17
acceptance. The earlier pending-at-cut record above remains historical.

### Audit/learning browser attempt at this cut — not acceptance

- The audit/learning cut `60a8b7050` (tree `6000726b9`, frontend tree
  `f5da7c95a`) is **not merged**. Its Next build passed (`build_id`
  `j7CZbuv5eLLT0wE6OnYyZ`, 74.4 s, exact source `60a8b7050`) and its isolated
  world-store/harness preflight passed (fresh world, canonical worlds root
  absent and untouched).
- The first browser run failed before any HTTP/browser interaction at harness
  start-up (`Cannot read properties of null (reading 'goto')`). The next
  labelled run reached the sign-in page, then failed at the harness
  `web_session.email` read after sign-in. The separate seeded replay failed
  again at harness sign-in start-up. None of these failures is an application
  assertion, and no correction/learning/provider mutation was made.
- Therefore there is **no browser acceptance and no restart acceptance** for
  the audit/learning surface at this cut. Replay 1 evidence stays preserved;
  a further attempt requires a separately labelled, validated harness on the
  unchanged seeded state, without weakening authentication.

## Status vocabulary used below

- **merged implementation** — commit is in first-parent main; merge is not
  acceptance.
- **API proof** / **browser proof** — source-bound execution at the named source
  and scope.
- **model-quality gap** — no real-model served comparison or unfamiliar-work
  qualification.
- **operator/deployment gap** — PostgreSQL breadth, multi-worker/soak, native
  device, KVM, or deployment is not established.
- **deferred scope** — owner-deferred product scope (not a pass and not a
  current failure merely because it is absent).
- **historical repair** — a defect that was real at a named baseline and has a
  named merged repair plus bounded current controls; the old failure stays
  recorded and the repair is not whole-family acceptance.
- **delivery improvement** — a CI layout, timing or reporting change. It is not
  application latency, throughput or a performance claim.
- **requested / approved / executed / verified** — four distinct states. An
  actual correction that was applied and resolved is not the same as a change
  that was only requested, an approval that was granted, a run that started, or
  an independent verification that passed. Only the last, at the named scope,
  earns current evidence.
- **unknown** — no retained source, or another worker is in flight; no credit.

## December2 actual-hour password-reset boundary (local bounded proof)

One real elapsed-hour campaign at `f73ef5f845f1` (entire tree equal merged main `0f1b4d81f`) verified a reset token36.650738seconds before expiry and refused it9.958286seconds after. Actual monotonic elapsed time was3610.010593seconds. The expired attempt changed no credential or unused token; a fresh token then reset only the synthetic account and duplicate redemption was refused. An independent dual-clock/source/readonly-SQL postflight passed. [Timing, scope, controlled seams and packet](PASSWORD_RESET_REAL_HOUR_EXPIRY_2026_12_02.md).

This is canonical-router/scratch-SQL behavior with SMTP readiness/delivery/app URL doubled, not live mail, sign-in/browser, full-main boot or whole-goal1acceptance. The first setup failed before any database/token; the sole actual campaign was never reissued or clock-shifted. Public harness derivatives and JSON normalization are explicit; private originals and credential state remain protected. Evidence-only hosted qualification/final review remain required.

Main task delivery #1115 is merged; teaching/source freshness [draft #1116](https://github.com/rush86999/atom/pull/1116) is separate, with345cases each interpreter338pass/7exact selected-baseline failures and post-main focused30pass each. Its final hosted checks remain pending. The real48hour information-wait trial remains protected and cannot pass before December3 21:34UTC. Original143claim identities/18goals/app_complete:false are unchanged; older dated pending rows below are historical, not instructions to repeat accepted work.

### PostgreSQL manual promotion and application recovery

Goal 16 remains open. The [standby and application recovery evidence](../acceptance/evidence/postgres_standby_promotion_20261206/README.md) records two disposable database-level promotion runs and a separate application restart after manual promotion. In the application run, the original account could reopen its Canvas and a new Canvas survived another API process. Its executed backend tree matches main at `18e82bd26`. The [controlled failback follow-up](../acceptance/evidence/postgres_standby_promotion_20261206/application-controlled-failback.json) verified the same API process through promotion and return to a reseeded original endpoint, with three Canvas records read back from a fresh API process. Production infrastructure, automatic failover and failback, and sustained multi-worker operation remain unverified.

### Cache soak and PostgreSQL pool verification

The [soak launcher repair](https://github.com/rush86999/atom/pull/1302) merged at `f5db98371` after all 17 required checks. The repaired runner completed a 30-minute cache-eviction workload locally. The runner guide describes how to select that case again. [Soak runner guide](../../backend/tests/soak/README.md)

On the backend used by this merge, a disposable PostgreSQL 14 service recorded five waves of 20 overlapping transactions through the ordinary session context manager. It retained all 100 expected updates and returned all checked-out connections after each wave. This used independent rows in one application process. [Hosted pool result](https://github.com/rush86999/atom/actions/runs/48020481593/job/147320043564)

A separate 30-second preflight on disposable PostgreSQL 16.16 used signed assignment requests, two persistent worker processes and a fresh reader. Three paired requests yielded three completed assignments and three scoped episodes. The reader reopened and replayed each assignment without creating duplicates. The hour-long controlled run completed 360 paired signed requests in 3,600 seconds. A separate process reopened and replayed all 360 assignments with no duplicate episodes. Workers used in-process HTTP test clients. A separate 30-second loopback preflight exercised the mounted route over actual HTTP sockets. Production topology and representative application soak remain open. [Signed preflight](https://github.com/rush86999/atom/actions/runs/48021527935/job/147323535256) · [One-hour run](https://github.com/rush86999/atom/actions/runs/48022818935) · [Loopback preflight](https://github.com/rush86999/atom/actions/runs/48024952043)

On main `f5db98371`, a disposable PostgreSQL 15.20 logical restore matched the recorded 383-table snapshot, catalog objects, sequences and all seven migration heads. Two fresh application processes passed normal signed identity, Canvas and scope readbacks. A separate named-point restore verified the base backup manifest and archived WAL, then returned the pre-point Canvas and excluded the post-point Canvas through signed API reads. Continuous production backup and recovery targets remain open. [Logical restore](https://github.com/rush86999/atom/actions/runs/48025441810) · [Named-point restore](https://github.com/rush86999/atom/actions/runs/48029362152)

Two local SQLite scheduler recovery probes at the same source passed. When the lock holder stopped before a persisted job fired, a replacement scheduler ran the job through its approval gate. When the holder was killed after the workflow paused for approval, the decision resumed the original execution, producing one dispatch and one receipt. A fresh scheduler did not fire the job again. These probes used a controlled workflow and approval transport. Production startup and recovery during an external effect remain open.

### Elapsed training coordination

The [elapsed training receipt](../acceptance/evidence/training_repeated_elapsed_20261207/README.md)
records the original assignment resuming after separate venue and instructor
waits across five distinct processes. Duplicate replies added zero operations.
Two fresh-process DOCX downloads matched the saved digest and the formula result
of 18. This controlled evidence extends Goal 10. Live automatic mailbox intake,
the registered held-out benchmark, and wider release qualification remain open.

## All 18 goals plus DOCS-REF-01

| # | Goal | Audit state (unchanged) | Latest source-bound evidence and scope | Class | Concrete still-open user boundary |
|---:|---|---|---|---|---|
| 1 | Setup and ordinary account use | accepted-bounded | [Account browser lifecycle](ACCOUNT_BROWSER_LIFECYCLE_2026_11_16.md) @ `97e43`; [TOTP login/replay](ACCOUNT_TOTP_LOGIN_REPLAY_2026_11_16.md) @ candidate `268efd405`; [SMTP trust](SMTP_CERTIFICATE_VALIDATION_2026_11_16.md) merged #971; [web boundary](../acceptance/WEB_BOUNDARY_VERIFICATION_2026_11_16.md) login/settings; [actual-hour expiry local proof](PASSWORD_RESET_REAL_HOUR_EXPIRY_2026_12_02.md) @ `f73ef5f845f1` (controlled SMTP; evidence review pending) | browser + API proof; merged auth | SSO/live IdP, rate-limit breadth, external mail delivery, other deployment audiences, and a current-main full-lifecycle replay. |
| 2 | BYOK and suitable model selection | accepted-bounded | [Audit ROUTE/GW rows](APP_COMPLETION_REQUIREMENT_AUDIT_2026_11_07.json); [readiness §2](CURRENT_READINESS_EVIDENCE_INDEX_2026_11_14.md#goal-2); #942 `d08892617` preserves query complexity; [structured wire contracts](STRUCTURED_WIRE_CONTRACTS_2026_11_17.md) merged #980 `ecce2df80` with 97 focused and 11 quota-caller offline controls | merged routing; merged endpoint-bound request contracts; **model-quality gap**; `ROUTE-07` external | Two or more real served models with requested/served identity and scored quality/cost, including capable Flash as first-class. [Case 7](FLEET_LIVE_COMPATIBILITY_2026_11_17.md) confirms one served Flash direct response, not a multi-model benchmark; its one-shot allowance is consumed. |
| 3 | Authorized common data and search | accepted-bounded | [Documents browser lifecycle](DOCUMENTS_BROWSER_LIFECYCLE_2026_11_16.md) @ `ed6ae3c98` (33KB synthetic TXT, all three downloads, delete/readback); [web boundary](../acceptance/WEB_BOUNDARY_VERIFICATION_2026_11_16.md) 88-byte TXT; WorkDrive 56/56 was bound to `24794f257` (readiness §11) | browser/API/restart proof, synthetic; **live connector gap**; [multi-format document API proof](DOCUMENT_SOURCE_AUTHORITY_2026_11_17.md) @ `0249f3eaa` (162 checks; DOCX/PDF/CSV) | Fresh-grant current-main WorkDrive replay; live connectors and model-grounded file answers; broader parser/format variants. `INT-09` remains external. [Multi-format browser and full restart](DOCUMENT_FORMAT_BROWSER_RESTART_2026_11_17.md) passed at `8c142c101`; live connector, generative grounding and parser breadth remain open. |
| 4 | Spreadsheet and calculation | accepted-bounded | [24-sheet workbook browser](WORKBOOK_BROWSER_LIFECYCLE_2026_11_16.md) @ `3316b0fe7` (exact 34,610 total, formula/cache checks, export before/after restart); full-population API replay 34,533 @ `6ad2738ed` (readiness §4); #993 merged `a33e8d8ab` (ordinary upload **18/18**, USD 370.00 DOCX, source/SHA-256 provenance, restart/resend controls) | browser + API proof, synthetic; **model/live-source gap** | Live connected source; model-driven extraction of the contributing population; reconciliation of ambiguous requests. #993's 18/18 is the normal `/api/documents/upload` route only; legacy text-only ingestion remains separate and unadjudicated. The historical 1758.00 single-sheet counterexample remains retained. |
| 5 | Canvas and editable outputs | accepted-bounded | [PDF browser](PDF_CANVAS_BROWSER_LIFECYCLE_2026_11_16.md) @ `bb7017af3`; [DOCX/PPTX browser + restart](OFFICE_DOCX_PPTX_BROWSER_RESTART_2026_11_16.md) @ `3316b0fe7`; [inline DOCX pictures](DOCX_INLINE_IMAGE_PRESERVATION_2026_11_16.md) @ `8d98b0689` (merged #974) | browser + merged implementation | Full Canvas D2; other Canvas families; broader embedded media; cross-user ownership; further Firecracker/KVM scenarios beyond the [verified saved-state reopen](#december-8-canvas-saved-state-recovery-and-waiting-task-cancellation). Title/count-only renders are insufficient. |
| 6 | Teaching and reusable agent capability | accepted-bounded | [Learning correction/renewed approval](LEARNING_CORRECTION_REPROMOTION_2026_11_16.md) @ `1d4f409e1`, merged #975; [real-Docker ordinary skill dispatch](CURRENT_SKILL_DOCKER_ACCEPTANCE_2026_11_16.md) @ `3316b0fe7`; [scoped maturity](SCOPED_SKILL_MATURITY_2026_11_15.md); #988 graduation evidence binding merged `59fa6b64b` (synthetic campaign scope); #994 merged `d701872` (Learning source excerpt/revision history, revision clears approval, reviewer reapproval and restart readback); current-authority Learning/receipt successor [#1089](https://github.com/rush86999/atom/pull/1089) merged `d2607c9ac` (controlled scope); feedback/original-step integrity [#1091](https://github.com/rush86999/atom/pull/1091) merged `cabff3664` (bounded controlled scope; [work order](AGENT_FEEDBACK_AUTHORITY_2026_11_30.md)); package creation [#1092](https://github.com/rush86999/atom/pull/1092) merged at `748b3c09e` (current-authority and original-receipt scope) ([evidence](../acceptance/evidence/skill_package_creation_authority_20261130/README.md)) | browser + API/container proof; merged; **model-quality gap** | Independent real-model skill selection/consumption; unfamiliar-skill and unfamiliar-model work; generated-code promotion; a real browser/restart journey for approve→correct→renew that also covers keyboard-only, export and access checks beyond #994's synthetic run; PostgreSQL concurrency. Scripted decisions do not establish model quality. #988 binds synthetic campaign evidence to dispatch but proves no real served-model quality. #994's 520 assertions do not certify audit integrity, live models or the whole goal. |
| 7 | Assessment and unfamiliar work | accepted-bounded | [Audit ASK/ORACLE-06](APP_COMPLETION_REQUIREMENT_AUDIT_2026_11_07.json); [historical product ledger](../acceptance/PRODUCT_GOAL_LEDGER_2026-10-29.md); deterministic 18/18 V1 and 19/19 V3 | deterministic proof; **model-quality failure** | New held-out/served-domain qualification and any general adaptive judgment claim. The deterministic path does not interpret arbitrary prose; `Q-012`/`Q-021` remain preserved failures. |
| 8 | Durable employee objectives | accepted-bounded | [Atomic Activity checkpoint decisions](ACTIVITY_CHECKPOINT_ATOMIC_DECISIONS_2026_11_16.md) @ `1f70c1708`, merged #976 (234 backend + 68 frontend controls; browser approve/reject/restart); [real 48-hour wait](REAL48H_WAIT_ACCEPTANCE_2026_11_16.md) @ `2f2b376a0`; [goal-run WAIT validation](GOAL_RUN_WAIT_VALIDATION_2026_11_16.md) merged #968 | API/browser proof; merged; **model-quality gap** | Current-main ordinary-model objectives; event-order breadth; multi-worker/soak; full TASK-WAIT-01 integration. The Activity fixture goals were already achieved, so model competence is not proven. |
| 9 | Runtime configured-budget enforcement | accepted-bounded | [PR #932](https://github.com/rush86999/atom/pull/932) merged `ab14eb391` (Whisper duration/billing and settlement controls; joint 360-test qualification); historical #722 `5b9610b56` | merged implementation; controlled proof; **live/operator gap** | One priced `TokenUsage` row, matching tenant spend delta, idempotent duplicate settle, and a second dispatch refused before transport when short. Whisper live/remote settlement and PostgreSQL remain unproven. No live spend is authorized. |
| 10 | TASK-WAIT-01 long tasks pause/resume | open | [Real 48.0203-hour wait](REAL48H_WAIT_ACCEPTANCE_2026_11_16.md) @ `2f2b376a0` (same job/execution, one effect, duplicate/late-answer refusal); [WAIT validation](GOAL_RUN_WAIT_VALIDATION_2026_11_16.md) merged #968; multi-source run @ `ad6ecbd5d`; current-main revocation contract **1 passed** (`test_task_wait_source_revocation.py`, exit 0, 1 test/0 failures/0 errors/0 skips, 3.240 s, direct grant-row revocation not an ordinary route); #993 merged `a33e8d8ab` (normal-upload workbook read/restart lane); #995 merged `160621dfa` (exact legacy `/api/document-ingestion/upload` lane **18/18** on the unchanged synthetic campaign: USD 370.00 DOCX with source/SHA-256, restart/no-resend/cancellation controls; 162 focused/adjacent tests); legacy-ingestion campaign **5 PASS / 7 FAIL / 6 NOT EVALUATED** (earlier-baseline source-representation failure; checks 13–18 never run after a correct 409 guard) | process/API proof; **current-main/model/operator gap** | Current-main real-model work; independent progress across parallel work streams; revocation/cancellation during the wait through an ordinary route; connector and org-bundle locators (deliberately not classified); all supported surfaces; multi-worker/soak. The earlier campaign's partial result remains a negative on its own baseline, not a pass. #993 covers the normal `/api/documents/upload` route; #995 covers only the producer's persisted index-only locator after the existing scope and index-freshness checks, with no cloud/model/browser effect assumed. Neither establishes every TASK-WAIT branch. Arrival alone is not completion. Never rearm the terminal elapsed-wait case. |
| 11 | Documents, presentations and email drafts | accepted-bounded | [DOCX/PPTX browser + restart](OFFICE_DOCX_PPTX_BROWSER_RESTART_2026_11_16.md) @ `3316b0fe7`; [inline DOCX](DOCX_INLINE_IMAGE_PRESERVATION_2026_11_16.md) @ `8d98b0689`; #919 merged `9de6ef33` (loopback path only) | browser proof for documents; **provider/email unknown** | Ordinary presentation and email-draft journey; provider draft readback; real recipient inbox delivery; authorized live invoice replay. The one-use live send authority is exhausted. |
| 12 | Repeatable workflows and schedules | accepted-bounded | Public workflow scope `49d45c7f3`; scheduler `78d2e0ca8`; recovery `e2ba4b01c`; ORCH-01 `0fae2d46c`; [readiness §12](CURRENT_READINESS_EVIDENCE_INDEX_2026_11_14.md#goal-12) | merged + controlled proof; **served-model/operator gap** | One real served workflow request through the production route/deadline path; a full scheduled real-workflow result and receipt; PostgreSQL/multi-worker/soak. ORCH-01 still uses a controlled LLM double. |
| 13 | Fleet, goals and background work | accepted-bounded | [Real fleet delegation, incomplete answer](CURRENT_READINESS_EVIDENCE_INDEX_2026_11_14.md#fleet-real-delegation-incomplete-deliverable) @ `a868435fd` (#943, final answer not accepted); one capped synthesis sample (#951); [fleet diagnostics](../acceptance/WEB_BOUNDARY_VERIFICATION_2026_11_16.md#fleet-diagnostics-remain-separate-from-application-acceptance) (capped live test failed; 11 offline fault controls, including 17 attempted / 16 synthetic send starts) | merged implementation; scripted/API proof; **live workflow failed**; broader model quality **unknown** | Current-main live TASK with a real model, one in-scope chain, complete attributed final answer, restart/durable state, no shadow success or out-of-scope specialist. Case 6 remains **FAILED**. [Case 7](FLEET_LIVE_COMPATIBILITY_2026_11_17.md) also failed fleet acceptance: 14 actual upstream requests, 13 structured HTTP 400 and one correct direct Flash reply; verifier error-contract limits prevent a definitive upstream-cause claim. Its allowance is consumed; no automatic rerun. [Case 8](FLEET_LIVE_DELEGATION_2026_11_17.md) recovered the optional-logprob rejection and completed structured calls on merged main `02c9b1674`, but chose direct conversation: zero specialist chains/links. Six starts stayed within the cap; its one-shot allowance is consumed. [Explicit collaboration authority](EXPLICIT_COLLABORATION_AUTHORITY_2026_11_17.md) merged later at #984 `7f7952c65` carries an accepted specialist requirement into the existing fleet lane with 85 offline checks; case 8's source predates it, so it is not a live delegation pass and needs a fresh allowance. The old 43-case scripted pass remains source-bound, not a current live pass. |
| 14 | Direct mutations and whole-app ORACLE | open | Activity checkpoint authority (#976) and [never-autonomous task fences](NEVER_AUTONOMOUS_TASK_BASKETS_2026_11_16.md) (#977) are scoped mutation/authority families; static inventory 836/371/311; merged families #650–#695; Canvas delete/undelete current-actor authority repaired by [#763](https://github.com/rush86999/atom/pull/763) `c97dada13`; #994 merged `d701872` (audit correction request/receipt/refusal and scoped timeline reads) | merged scoped implementation; **whole-app runtime unknown** | Every reachable mutation family enforcing current authority/material, exact operation, durable effect and independent readback; replay/rollback/unknown truth; refreshed current-main inventory; PostgreSQL/multi-worker. #994's audit correction/refusal path is synthetic browser evidence, not a census of mutation families or whole-app ORACLE. The four historical delete/undelete scope failures stay preserved at their baseline; 54 bounded current controls pass, which does not qualify every Canvas route or whole-app ORACLE ([reconciliation](CANVAS_LIFECYCLE_AUTHORITY_RECONCILIATION_2026_11_17.md)). Adjacent bounded authority controls merged later: [entry task-profile isolation](NEVER_AUTONOMOUS_TASK_PROFILE_ISOLATION_2026_11_17.md) #986 `8afac828c` (737 independent checks; SQLite only), [M3 canonical final reply](../architecture/orchestration_migration/acceptance/lane3/M3_CANONICAL_DELIVERY_PROOF.md) #985 `7e51e0976` (22 public-boundary controls; flag default OFF), and [durable collaboration pending authority](EXPLICIT_COLLABORATION_AUTHORITY_2026_11_17.md) #984 `7f7952c65` (85 offline checks). |
| 15 | Remaining exposed application | open/partial | [Web boundary](../acceptance/WEB_BOUNDARY_VERIFICATION_2026_11_16.md) core pages render; [signed-in Settings](../acceptance/WA-075_SIGNED_IN_SETTINGS_ACCEPTANCE_2026-11-13.md) 29/29 @ `a53b56fdc`; Canvas list 22/22 @ `6ad2738ed`; Tasks/Projects #797 `3541e8115`; #994 merged `d701872` (core-workspace Audit Trail, actor/supervisor-scoped reads, correction receipt/refusal, evidence export) | browser proof, partial; **deferred scope**; many surfaces **unknown** | The signed-in Core Search refusal and Documents-to-Chat fallback passed on `d701872`. The November 18 checkpoint above records signed-in Search, Boards, Finance, Health, Risk and Marketplace evidence. Broader task and board operations, Marketplace workflow execution, search grounding, Voice, BPE, settings, skill editing, Team Chat, and blocked-route and role behavior still need qualification. #994 is one synthetic 520-assertion audit/Learning campaign, not every exposed surface or broader audit integrity. Tasks/Boards are owner-deferred by the core release profile and must not be force-enabled. |
| 16 | Installation, compatibility and operations | open | [Persistent PostgreSQL restart](POSTGRES_PERSISTENT_RESTART_2026_11_16.md) @ `3316b0fe7`; [logical restore](POSTGRES_LOGICAL_RESTORE_2026_11_16.md) @ `c1ab1af1`; [full-app restart](POSTGRES_FULLAPP_RESTART_2026_11_16.md); [fresh bootstrap](POSTGRES_FRESH_BOOTSTRAP_2026_11_16.md) @ `5aa8c1c8`; #936/#941/#943; #991 acceptance-world storage preflight merged `4071ef9ba`; #994 `d701872` isolated fresh-store launch + same-world restart (SQLite/loopback; addendum below) | bounded operator/deployment proof; merged; **unknown breadth** | [Document-lineage existing-table revision](POSTGRES_DOCUMENT_LINEAGE_UPGRADE_2026_11_17.md) merged #981 `0ef449aea` with a bounded PostgreSQL 14.24 proof (29 independent tests including one real cluster, clean restart/data/index preservation) for that single revision. Other existing upgrades, full migration graph/app upgrade, async transport, abrupt outage, cluster/PITR, multi-worker/soak, Linux/ARM, native mobile device, menu-bar native live chat, KVM, and full rollback/restore child flow. #977 exercised only SQLite migration, not PostgreSQL. #991's storage guard was offline preflight only **at that dated cut**: no browser, restart, fresh-world launch, drive-pull-while-running or operator deployment was exercised then. The later #994 fresh-launch/same-world restart below covers the isolated SQLite/loopback path only; browser interaction, true deployment, PostgreSQL, cloud/model, portable-drive removal and operator breadth remain open. |
| 17 | Performance and comparative promises | unverified | [Audit PERF/MKT rows](APP_COMPLETION_REQUIREMENT_AUDIT_2026_11_07.json); [performance reconciliation](APP_COMPLETION_WEB_RECONCILIATION_2026_11_09.json); cache-only benchmark `dd2610502` (37 tests), reproduced on `d701872` | Bounded cache measurement. Advertised end-to-end performance and comparisons remain unverified | Reproducible measurement with declared environment, workload, sample size and command; dated source for every comparative/pricing claim. A cache-only test is not app throughput or model quality. No invented numbers. CI delivery work is explicitly **not** app performance: #982 adds `--durations=20` reporting only, and #989 repartitions lanes with an **estimated** 42.6-minute critical lane, +5.7 runner-minutes and no measured speedup or whole-app latency result. |
| 18 | Profile breadth | open/deferred | `CORE-07` profile switch; [web boundary](../acceptance/WEB_BOUNDARY_VERIFICATION_2026_11_16.md) confirms core defers Tasks/Boards; [goal catalogue](APP_GOALS_INDEX.json) explicit requirements | **deferred scope** | Explicit owner decision on full-profile enablement and qualified journeys for the restored surfaces. Do not force-enable deferred profiles or add SaaS gates to close the row. |
| — | **DOCS-REF-01** documentation and diagrams | open (additional closure requirement) | [Frozen reference inventory](reference_inventory_ac2b73778_20261108.json): 1,729 reference files, 11 diagram candidates, 633 image/PDF candidates at `ac2b73778`. This map is navigation only. | inventory only; **accuracy unknown** | Complete classification of every reference/diagram with owner and canonical destination; accurate user/operator paths; architecture diagrams with render + semantic review; API/config reference; reproducible safe commands; final no-contradiction acceptance audit. Inventory counts are not accuracy or rendering passes. |

On main `f5db98371`, a Markdown navigation audit checked 147 top-level pages across the README, indexes, guides, agent docs, references, architecture and deployment. All 843 relative file links and 109 section links resolved. The architecture, reference and deployment guide sources used in the prior diagram review remain byte-identical. External URLs, deeper directories and technical claims outside that review still need separate verification.

**DOCS-REF-01 validation note:** an inventory run at product source
`0e9b0dfc9` during this pass (not committed) counts 1,934 reference files, 13
diagram candidates and 681 image/PDF candidates; the frozen `ac2b73778` counts
above remain the preserved historical baseline. Every relative link added or
changed by this overlay resolves on disk. The historical check at that source
reported broken index links to `../../Makefile` and the absent
`.planning/phases/236-cross-platform-and-stress-testing/` directory.
Those are historical findings, not current index defects: a November 30
MarkdownIt audit at main `aad7499f0` finds all 155 local file links in
`docs/INDEX.md` resolve. Eight external links were not fetched; fragment
anchors, document content, diagrams and the rest of the repository were not
qualified by this navigation check. See the
[source-bound navigation record](REFERENCE_NAVIGATION_AUDIT_2026_11_30.json).
DOCS-REF-01 remains open.

## What the #975–#995 deliveries do and do not establish

| Delivery | Source-bound scope | Does not establish |
|---|---|---|
| **#995 legacy ingestion uses verified indexed text** | `assignment_resources.is_indexed_only_document_locator` classifies only the legacy producer's persisted `upload:<name>` locator, and only after the existing workspace/tenant, principal, row-freshness and `current_extraction_revision(indexed, authoritative, accepted)` checks. The pre-consumption recheck no longer parks that row as `source_unavailable`. A caller-asserted `upload:` path cannot exempt a row whose persisted locator is blank; materialized uploads keep `os.path.isfile` and binary-hash checks; connector and org-bundle locators are not classified; there is no missing-extraction fallback. Merged at `160621dfa`, tree `999135d` (equal to exact head `5d9ced7e8`), sole parent `d701872`; all 17 exact-head checks passed, including GitGuardian. The unchanged synthetic legacy campaign scored **18/18** on `/api/document-ingestion/upload` (USD 370.00 DOCX, workbook source and matching SHA-256, restart/reconciliation without a second send, cancellation and resend protection); **162** focused/adjacent tests passed on the byte-identical patch. | Ordinary UI/browser, a live model or cloud call, PostgreSQL/multi-worker, connector or org-bundle locators, every TASK-WAIT branch, whole Goal 10 or whole-app completion. The earlier **5 PASS / 7 FAIL / 6 NOT EVALUATED** campaign stays a failure record at its own baseline. Post-merge CI `44239946831` and Docker `44239946783` were pending at the cut, so no main green is claimed. |
| **#994 audit evidence and Learning corrections traceable** | Audit Trail is reachable from the core workspace; timeline reads are scoped to the actor or an authorized workspace supervisor. The timeline, correction form and evidence export stay attached to the selected run/event, a refusal states its reason, and an unsigned export declares its read scope and integrity limits. The Learning source excerpt and revision history are shown; a revision clears approval and requires reviewer confirmation and promotion. Merged at `d701872`, tree `fa66625` (equal to exact head `b57be40f5`), sole parent `a33e8d8ab`; all 17 exact-head checks passed. Reported scope: **520 browser assertions** and **34 acceptance cases** across both phases, including evidence download, truthful correction receipt, refusal, revision history, reapproval, restart readback and role boundaries; **49** selected audit/agent-access/header tests and **692** CI-contract checks; the offline recheck measured a **1,501 ms** browser request hold from the recorded timestamps and matched all **42** original evidence files by hash. | Broader audit integrity, a compliance certification, live-model behavior, PostgreSQL/multi-worker, every route or approval family, and whole Goal 6/14/15 or whole-app completion. The original verifier failure — the obsolete `delayed switch report has no recorded latency` assertion — is retained; its immutable run summary still says `failed`. The 1,501 ms figure is a captured request-stage hold (1,338 ms + 163 ms), not end-user UX latency. Post-merge CI `44233465790` and Docker `44233465698` were pending at the cut. |
| **#993 ordinary uploaded-workbook reads** | Binary/container uploads (`.xlsx`/`.xls`/`.xlsm`/`.ppt*`/`.pdf`) now fall through to the authoritative version-matched indexed extraction instead of decoding raw container bytes as text; text-native files keep their real-path reads, and a missing, stale or out-of-scope extraction refuses with `NeedsContext`. Merged at `a33e8d8ab`, tree `a69fc37d3` (exact head `3ae4a03c4`), all 17 exact-head checks passed. The same isolated ordinary-upload campaign improved **14/18 → 18/18**, producing a DOCX with the correct **USD 370.00** total, workbook source and matching SHA-256, then restart/reconciliation without a second send, plus cancellation and resend protection; **692** CI-contract checks. | The legacy text-only ingestion/assignment route, which remains a separate unadjudicated boundary with the prior **5 PASS / 7 FAIL / 6 NOT EVALUATED** negative preserved; live connectors; model-driven extraction; every workbook format; PostgreSQL; whole Goal 4. The 18/18 used the normal `/api/documents/upload` route, so it does not show that opaque ingestion uploads are assignable, released or repaired, or that every TASK-WAIT branch is supported. Post-merge CI `44217198387` passed on attempt 2 after the Python 3.11 package download failed on attempt 1; Docker `44217198440` passed. |
| **#990 reviewed approval parameters through dispatch and decision history** | Merged at `a7eccddb`, tree `d2424e36` (equal to exact head `a84de131`), sole parent `31e2aebf`. An approved action's reviewed parameters are preserved into dispatch and decision history. The alias approve/reject surface answers a decision repeated on an already-terminal row with its established plain 400, after every existing authority gate; the shared intervention writer keeps strict 409 `DECISION_CONFLICT`, and a repeat performs no write, status change, scheduler call or resume. All 17 exact-head checks passed; qualification is **3 independent integrated targeted tests** and **692 CI-contract checks**, plus the local repair's 26/139/167/73/94 controls and a 264-node sweep at 257 pass / 7 identical pre-existing failures. The older `85fbd6357` hosted guided-duplicate failure remains preserved as dated evidence. | A broad replay at the integrated or merged tree; PostgreSQL, browser, restart, live provider/model or whole-app acceptance. The post-merge main CI `44201417963` and Docker `44201418036` were pending as of the merge, so no main green is claimed. Changing the alias surface back to plain 400 for a terminal repeat does not make a duplicate a success/idempotent 200, and it does not alter service/governance callers, the legacy idempotent-200 agent route or genuine claim races. |
| **#987 durable chat ownership and scoped history access** | `core/chat_message_authority.py` resolves the write authority inside the transcript write transaction and CAS-fences the exact actor and durable `ChatSession`; the admitted actor/scope snapshot is captured at turn entry, so a same-user tenant/workspace move mid-turn, a suspension, deletion or unreadable authority refuses the append while still delivering the answer. External bridge senders keep their declared scope and cannot be adopted by a local caller. One read twin (`resolve_chat_read_scope`) authorizes history/trace/task/memory/details/list/fork/rename/delete/feedback on every request, with the durable owner beating a stale label and an authority outage returning 503 instead of an empty cache. The enabled M3 boundary feeds the same canonical text to WS close, HTTP and the durable row and fails closed when validation is unreadable. Merged at `31e2aebf`, tree `991cd1cf`; exact head `8b0e5367a` had all 17 checks successful; **1,483** independent tests on pre-merge tree `ee098d8b`, feature-patch equivalence and **692** CI-contract checks. | Live database, provider/model, browser, restart, PostgreSQL or multi-worker acceptance; whole-app semantic truth or model quality. `CHAT_FINALIZATION_M3` stays default **OFF** and remains a limited-vocabulary pre-delivery boundary; a frozen legacy claim split across already-released chunks can still reach the live bubble mid-stream (the final carriers are covered), and non-canvas or protocol-rejection turns are unchanged. No chat per-session grant or admin-all-tenant bypass was invented. No broad replay exists at the integrated head. |
| **#991 acceptance-world storage preflight** | `validate_local_world.resolve_storage_config` is the one resolver shared by the launcher, browser preflight and canvas harness: it calls the guard's own `load_config` (env relocation + guard precedence) and refuses a missing relocated config instead of falling back to the checkout root. Both private parse-and-mkdir bootstraps are removed, the launcher re-checks `assert_worlds_root_usable` immediately before the first world `mkdir`, and `provision_isolated_world_store.py` creates only an empty store root plus an out-of-tree config, refusing the canonical root, bypass, non-empty stores and overwrite. Real shell launcher/guard/validator controls stop at a labelled pre-server boundary; **103 focused tests** passed (new 19 + browser preflight 39 + canvas 10 + guard 35), the lane ledgers register the step exactly once, the lane/quickstart contract passed **711**, and root independently ran the file as **29 passed**. Merged at `4071ef9ba`; exact head `734725186` had all 17 checks successful. | Any browser, login or restart acceptance; an actual acceptance journey from a fresh world; a root that disappears while a world is already running; drive-removal runtime behavior; PostgreSQL, provider/model or whole Goal 16. At the #991 cut the canonical worlds root stayed absent throughout, so the fresh-world launch path itself was not exercised end to end *then*; the separate Goal 16 dated addendum below records the later isolated launch/restart. |
| **#988 graduation evidence binding** | The campaign producer's digest-sealed `benchmark_evidence` becomes the only binding authority: embedded execution id, agent, tenant, workspace and completion time must match; bare identity/dataset/rubric/scope metadata is audit-only; multiple differing records fail closed as `conflict`; bundle enumeration lists bound campaign executions before episode work; v2 receipts bound from bare metadata revalidate as `unresolved_stale` and need a fresh review. A new end-to-end counter test drives producer → canonical validator → review/receipt → promotion → runtime baseline → resolver → real `LLMService`/`BYOKHandler` over `httpx.MockTransport`, with 21 tamper/digest/accuracy/build/receipt/revision/scope/profile/dataset/rubric/scoring/supersession/stale/echo/cooldown/401/concurrency cases. Offline **84** for the migrated plus new files, **231** in the wider graduation neighborhood and **54** decision-contract checks. Merged at `59fa6b64b`; exact head `4459e680d` had all 17 checks successful. | Real served-model quality, an unfamiliar-work qualification, a live campaign, any provider/model call, PostgreSQL, or evidence that the stricter binding improves answer quality. Synthetic campaign journal, in-repo registry and fake transport only. |
| **#989 CI lineage-preserving lanes** | Four backend core lanes (19 / 20 / 14 / 26 post-setup steps) with all 79 existing step dictionaries byte-identical and registered once; `backend-tests` still needs all six backend lanes and adds no retry/skip/soft gate. Local contract run 706 passed. README records an **estimated** 42.6-minute critical lane and +5.7 runner-minutes, with the unmetered M3 caveat and concurrency/queueing limit. Merged at `ba66f5e22`; exact PR head `0e1b9065e` had all 17 checks successful. | Any measured speedup or app latency; the runtime behavior of the product merges it now schedules; Goal 17. Its main Docker and CI runs later completed successfully, but that is delivery, not application latency. |
| **#986 task-profile isolation** | Product/tests at #986; root independently ran the six whole policy files plus CI preservation and quickstart contracts: **737 passed**; wider five-file set **281 passed / 1 failed**, the failure reproducing on unchanged main; all 251 original assertions preserved. Real-entry isolation covers both `GenericAgent.execute` and `WorkflowEngine._run_execution` plus the dict-scoped meta entry. | PostgreSQL or multi-worker; any live app entry observed hitting the double builder fault; reviewer approval path; browser/UI; model quality. SQLite and synthetic fault injection only. |
| **#985 M3 canonical final reply** | `chat_orchestrator.py` at #985; 22 public-boundary controls (real router/JWT/reply leg/WS frames/fresh durable row, only model outputs, memory, planner and transport doubled), plus 110 passed with the 2 pre-existing strict XFAILs; empty-withheld fail-closed follow-up retained with its failing baselines. | Whole-app semantic truth; vocabulary outside the frozen legacy and M3 matchers; mid-stream release of a claim split across already-released chunks; `CHAT_FINALIZATION_M3` stays default **OFF**; non-canvas turns. |
| **#984 explicit collaboration authority** | Frozen source `d2d6cb204`; 85 focused checks (9 public-HTTP + 28 semantics + 48 pending authority) and 642 CI-preservation controls offline. Carries an accepted `collaboration` requirement through the one shared structured interpreter into the governed fleet lane, preserves master/pilot/shadow gates, and adds durable pending CAS plus one canonical conversation id. | Live model quality, browser journey or current-main acceptance; a fresh manager/orchestrator is not a whole-app restart; PostgreSQL breadth (12 shared-method checks only); fleet cases 6/7/8 remain **FAILED** with allowances consumed. Cross-caller behavior change in `update_session_metadata`. |
| **#983 Canvas historical wording** | Documentation-only correction at `fbabef87f`; 54 bounded controls at actual current-main Canvas bytes (application source `ecce2df80`; executed tree head `c029470c0` differs only by CI `--durations=20` flag lines). Four historical failures relabelled as repaired, not rewritten. | Every Canvas route/family, legacy direct-tool path, whole-app ORACLE, Goal 5 or Goal 14; login/browser, PostgreSQL or multi-worker. |
| **#982 per-test durations** | `--durations=20` added to five existing pytest invocations in three heavy steps; 642 lane/matrix contract checks passed; stripping the flag restores each command byte-for-byte. | Any speedup, selection change, timeout change or performance claim. Reporting only. |
| **#981 PostgreSQL document-lineage upgrade** | Qualified source `51fedc077` against migration source `02c9b1674`; 29 tests including one private PostgreSQL 14.24 cluster; upgrade/downgrade/idempotence/repair/restart and SQLSTATE 23505 uniqueness before and after restart. | Any other migration, the full Alembic graph, app runtime on PostgreSQL, concurrency, other versions/platforms, PITR or production. Hosted CI runs the database-free controls with the real case visibly skipped. |
| **#980 structured wire contracts** | Product `739538368`; 97 focused plus 11 existing quota-caller offline controls with network denied; endpoint-bound family declarations for native deepseek and the exact `opencode-go` v4-pro route, with unknown routes keeping historical payloads and reactive recovery. | Live provider behavior or quality; the cause of fleet case 7's upstream 400s; case 8's missing delegation; latency or cost comparison. |

### Earlier deliveries retained

| Delivery | Source-bound scope | Does not establish |
|---|---|---|
| **#978 document source authority** | Product `0249f3eaa`, root **162 checks** and real authenticated DOCX/PDF/CSV API replay; later browser/restart proof at exact PR head `8c142c101`; merged tree independently verified. | Live WorkDrive; model-driven grounding; original binaries; parser breadth; PostgreSQL runtime; whole Goal 3/4. |
| **#977 optional never-autonomous task families** | Product source `d271e25eb`; independent root **319 backend** checks, **642 CI-contract** checks, **110 UI** checks plus TypeScript/build; ordinary browser empty/default rule CRUD, two-tab stale-save 409, restart readback, exact synthetic task approval, and cold receipt that accepts only the unchanged task and refuses changed material. Merged at `0e9b0dfc9`. | Real-model output quality; a completed worker run; PostgreSQL migration (only SQLite migration exercised); every integration approval surface. |
| **#976 Activity checkpoint decisions** | Product source `1f70c1708`; 234 backend and 68 frontend controls; ordinary browser approve/reject and restart; atomic stale-claim refusal and current reviewer authority across callers. Merged at `8b48dd84a`. | Model competence; goal evaluator work (fixture goals were already achieved); every approval family; PostgreSQL concurrency. |
| **#975 Learning correction** | Product source `1d4f409e1`; 162 backend, 12 frontend, 642 CI-contract checks; correction/repromotion and exact 15 USD deterministic reuse after full-stack restart. Merged at `7a22e6d07`. | Live model quality; external indexed resources; PostgreSQL concurrency; broader Learning. |
| **#974 inline DOCX pictures** | Product source `8d98b0689`; 674 focused checks; real drawing XML/references and decoded pixels preserved through native edits and restart. Merged at `7316a0155`. | Every drawing/media case; all Office families; whole Goal 5. |
| **#973 evidence record** | Documentation-only merge at `5fd0560f3` for browser, PostgreSQL restart and skill-execution records. | No new product behavior; no widened runtime scope. |

## What a reader must not infer

- A merged PR, a green exact-head check, or a passing bounded suite is **not**
  whole-goal or whole-app acceptance.
- #977's 319/642/110 checks and synthetic browser journey are **not** a
  readiness percentage and **not** real-model quality.
- #977's exact-head and post-merge main CI successes are delivery evidence,
  not a substitute for broader user-boundary or real-model acceptance.
- A SQLite migration pass is **not** PostgreSQL migration or concurrency.
- The source-bound Goal 3 API and later browser/restart proofs remain small
  synthetic cases; they do not establish live connectors or model quality.
- The old 43-case scripted fleet pass is **not** a current real-model fleet pass;
  cases 6, 7 and 8 failed fleet acceptance; their one-shot
  allowances are consumed. A correct direct reply is not completed delegation.
- The #984 collaboration path is **not** a live fleet pass: it reproduces the
  missing requirement semantics offline, and its 85 checks do not qualify model
  answer quality, specialist recruitment judgment or a browser journey.
- #985's canonical final-text boundary is **not** whole-app truthfulness: it is a
  limited-vocabulary guard whose flag remains default OFF.
- #986's isolated SQLite entries and synthetic double-builder faults are **not**
  PostgreSQL, multi-worker or a live runtime observation.
- #988's digest-sealed synthetic campaign records, mocked transport and 21
  drift cases are **not** real served-model quality, a live campaign or a
  graduation quality improvement.
- #991's 103 focused offline storage-preflight tests (including the 29-test
  launcher file) are **not** browser, login or restart acceptance. At that
  dated cut the canonical worlds root stayed absent and the fresh-world launch
  path was not exercised end to end; the later Goal 16 pass below does exercise
  an isolated provisioned store plus a same-world restart, bounded to SQLite
  and loopback.
- #987's 1,483-test pre-merge replay, its feature-patch equivalence and its
  17/17 checks are **not** a broad replay at the integrated head, and not a
  live database, provider/model, browser, restart, PostgreSQL or whole-app
  semantic acceptance. Its M3 boundary remains default OFF and
  limited-vocabulary, and it does not prove model answer quality.
- The audit/learning browser attempt at `60a8b7050` produced **no** acceptance:
  build and preflight passed, but the browser runs failed in the harness at
  start-up and at the post-sign-in `web_session.email` read, with no restart
  run at all. Replay2 later passed real sign-in but failed the audit route
  gate with zero audit reads, so it adds no browser or restart acceptance
  either. The later `audit-core2` run at `72f9a8ba` passed member login, the
  audit core mount and exactly one summary plus one executions read (both 200),
  then aborted on one visible dialog before any correction/learning/export,
  provider mutation or restart phase. That is partial browser evidence, not an
  audit, correction or restart acceptance.
- The integrated-but-unmerged audit candidate `76a3bbc15` (merge
  `72f9a8ba`, identical frontend tree) and its 83 passing root checks are
  **not** merged and **not** browser/restart acceptance. Its narrow Activity
  mapping is still a candidate, not shipped behavior; `audit-core2` reached the
  mount and two reads but did not complete a correction or restart, and the
  first-run dialog that aborted it remains under diagnosis.
- #990 is **merged** at `a7eccddb` (tree `d2424e36`, sole parent `31e2aebf`,
  exact head `a84de131`, 17/17 checks). The older published `85fbd6357` head
  and its hosted guided-duplicate failure stay recorded as dated evidence, and
  the 81-test repair replay covers a different path. The merged qualification
  is bounded to 3 independent integrated targeted tests and 692 CI-contract
  checks plus the local repair controls; there is no broad replay at the
  merged tree, and the post-merge main CI `44201417963` and Docker
  `44201418036` were pending as of the merge.
- #994 is **merged** at `d701872` (tree `fa66625`, sole parent `a33e8d8ab`,
  exact head `b57be40f5`, 17/17 checks). Its **520 synthetic browser
  assertions** and **34 acceptance cases**, the 49 selected tests and 692
  CI-contract checks are **not** a compliance certification, a broader
  audit-integrity proof, a live-model result or whole-goal/whole-app
  acceptance. The original verifier failure is retained as an obsolete
  latency assertion; the immutable run summary still says `failed`, and the
  1,501 ms captured request hold is not UX latency.
- #995 is **merged** at `160621dfa` (tree `999135d`, sole parent `d701872`,
  exact head `5d9ced7e8`, 17/17 checks including GitGuardian). Its unchanged
  **18/18** synthetic legacy campaign and **162** focused/adjacent tests are
  **not** ordinary UI/browser, live-model, cloud, PostgreSQL/multi-worker,
  connector/org-bundle or whole-goal acceptance. Only the producer's own
  persisted `upload:` locator is classified, after the existing scope and
  index-freshness checks; a caller-asserted `upload:` path cannot exempt a
  blank row, and materialized uploads keep local-file/hash checks. The earlier
  **5 PASS / 7 FAIL / 6 NOT EVALUATED** record stays a failure at its own
  baseline. Post-merge CI `44239946831` and Docker `44239946783` were pending
  at the cut.
- #993 is **merged** at `a33e8d8ab` (tree `a69fc37d3`, exact head
  `3ae4a03c4`, 17/17 checks). Its **18/18** ordinary-upload campaign is the
  **normal `/api/documents/upload` route only**; it is **not** evidence that
  the legacy text-only ingestion route is repaired, assignable or released.
  The prior **5 PASS / 7 FAIL / 6 NOT EVALUATED** legacy campaign remains a
  negative, its replay remains unadjudicated, and no claim is made that every
  TASK-WAIT branch is supported. The post-merge CI passed only on attempt 2,
  which is delivery, not application performance.
- #981's single-revision PostgreSQL 14.24 run is **not** migration breadth,
  full-graph upgrade, app-on-PostgreSQL or concurrency.
- #982 timing output and #989 lane partitioning are **delivery and observability**,
  not application performance, throughput or Goal 17; #989's lane budget is
  explicitly an estimate and no speedup is claimed.
- The frozen documentation inventory is **not** DOCS-REF-01 closure.
- The only open PR candidate in the dated #990 queue is the
  integrated-but-unmerged `76a3bbc15` audit mapping at `72f9a8ba`; it carries
  no acceptance, even though root reports 83 audit checks and the core2 run
  reached member login, the mount and two 200 reads. #990's `a84de131` head is
  no longer an open candidate: it is merged as `a7eccddb`, but a merge and a
  scoped correction/compat suite are not broad or whole-goal acceptance.
  (**Later dated fact:** the merged #994 audit/Learning implementation
  supersedes that candidate's surface; the candidate record stays unmerged and
  unaccepted as written.)
- The TASK-WAIT-01 revocation contract pass (1 test) and the campaign's 5 PASS
  / 7 FAIL / 6 NOT EVALUATED result are **not** ordinary-UI, ordinary-route
  revocation, independent-progress, current-model or whole-goal acceptance.
  The campaign's failures stay failures; its unrun checks stay unmeasured.
  #995 later resolves the producer's own persisted index-only locator, but the
  separately prepared ordinary `/api/documents/upload` replay remains
  unexecuted, and connector/org-bundle locators, ordinary UI and live models
  remain unadjudicated.

Account deletion is a separately inferred possible improvement, not an original
143-claim requirement or an added completion gate for Goal 1.

## Preserved, not reopened

- Original 143 claim identities, 18 goal rows, historical **111/123 (90.2%)**
  and `app_complete: false` are unchanged.
- Original audit JSON, claim IDs, source pointers, negative captures and
  retained failed attempts are not rewritten in this pass.
- Owner-deferred Tasks/Boards and full-profile breadth remain deferred; web
  delivery remains first and mobile remains last.
- No app, browser, provider, credential, dependency install, deployment or
  private packet was used. No stable campaign was rerun to refresh a date.
- The November 14 readiness index remains the detailed claim/evidence ledger;
  only its current-tense release banner and stale #932/#919 draft labels are
  corrected to point at this map.
- The #983 Canvas correction, #984 collaboration record, #985 M3 addendum and
  #986 profile-isolation record relabel or bound current-tense claims only. The
  original `27a1830a2`/`8e4b494d7`/`ccaa92ba3` packets, the 175/2 affected-suite
  result, strict XFAILs, `Q-012`/`Q-021` and every retained failure stay as
  published.
- #989 did not edit, merge, split or deselect a test step and did not change
  branch protection; its contract suite proves preservation, not runtime speed.
- #987, #988, #990, #991, #993, #994 and #995 are recorded as merged
  deliveries with their own bounded limits; their addition revises no original
  claim, goal state, audit byte or the historical **111/123** result.
  #987's 1,424/59 broader-gate failure is preserved as a real failed run; its
  later tests-only fixture repair and the 1,483-pass replay do not erase it.
  #990's older
  `85fbd6357` hosted guided-duplicate failure and the local repair's 7 identical
  wider-sweep failures stay preserved; merging the repaired head does not erase
  either. #994's original verifier failure stays recorded as the obsolete
  latency assertion, its immutable run summary is not rewritten, and all 42
  original evidence files remain hash-identical. #993's 18/18 is the normal
  ordinary-upload route; the earlier legacy-ingestion campaign's 5 PASS / 7
  FAIL / 6 NOT EVALUATED stays a negative on its own baseline, while #995's
  18/18 applies to the same unchanged campaign after the persisted
  index-only-locator repair. Neither is ordinary UI or whole-goal acceptance.
  The audit/learning browser attempts, replay2's sign-in pass, the
  integrated-but-unmerged `76a3bbc15` mapping and the partial `audit-core2`
  mount contribute no goal state and no score.
- The TASK-WAIT-01 campaign's 7 failed and 6 unmeasured checks stay recorded as
  a partial negative; the revocation contract pass stays bounded to a direct
  grant-row mutation. Neither is promoted, and no failure is dropped.

## Original overlay source and validation basis

- Original local Git at first publication: product source cut `0e9b0dfc9...`,
  tree `9386a486...`, parent `8b48dd84a`; first-parent history and `origin/main`
  agreed. The documentation commit that adds this file is docs-only and changes
  no product tree bytes.
- Public repository read: PRs #975/#976/#977 are merged at the recorded
  commits; the #977 exact head `488e956...` has 15/15 successful check runs;
  main post-merge run states are recorded above without promoting them.
- Recent source docs were traced in place; no stable browser/model/PostgreSQL
  campaign was rerun.
- Reference/path checks are reported in the worker summary that accompanies
  this commit. This file adds no product source, CI, policy or configuration
  change.

## Navigation refresh at #991 (this pass)

- Local checkout: branch `codex/readiness-navigation-refresh-20261117` at
  `ebdf023d5a7b44b929f53f8e3ee2160f557eff22`, tree
  `a40c21c6549a81b03cf22e1cf1f9ed4b3ea14059`, parent `207b4d80e`; worktree
  clean before editing. Verified `origin/main`
  `4071ef9ba11f68e645c4514ce7621fa9db9403c8` (tree `52a7dbd66`, parent
  `59fa6b64b`) was merged naturally as `d8f3686ef` (tree `20ce931d4`), with
  **zero conflicts**: this cut had changed only four documentation files and
  main changed none of them, so every non-doc file is byte-identical to main.
- Root receipts supplied the delivery identities without a new GitHub query:
  `/private/tmp/atom-pr988-final-merge-receipt.json` and
  `/private/tmp/atom-pr991-final-merge-receipt.json` (17/17 successful checks,
  tree equality, unchanged protections), `/private/tmp/atom-pr987-qualified-merge-result-v3-20261117.json`
  (unmerged and waiting exact-head CI at that cut; later merged as `31e2aebf`),
  `/private/tmp/atom-root-approval-atomic-main991-20261117.{xml,log,json}`
  (81 repair tests on the pinned #990 review merge) and
  `/private/tmp/atom-root-chat-main988-root-20261117.log` (1,483-test replay).
- The audit/learning browser evidence comes from
  `/private/tmp/atom-audit-browser-60a8b7-build.log`,
  `...-manifest.log`, `...-preflight.log`,
  `/private/tmp/atom-audit-browser-60a8b7-replay1.log`,
  `/private/tmp/atom-audit-browser-session-diagnosis.md` and
  `/private/tmp/atom-audit-browser-replay-repair.md`; no runtime, credential or
  secret file was read.
- Scope of this pass: documentation and reference checks only — no app, server,
  browser, test run, provider/model call, PostgreSQL cluster, install, data,
  credential, portable-media write or push. No product, CI, test, schema,
  policy or configuration byte changed beyond the verified main merge.
- New bounded evidence above does not change the original audit, the 143 claim
  identities, the 18 goal states or `app_complete: false`.

## Navigation refresh at #987 (this pass)

- Local checkout: branch `codex/readiness-navigation-refresh-20261117` at
  `6b34adf740e3a0983a96fdc64df2911456922c65`, tree
  `5f29386aba995ead5a057985b584aaba29956390`, parent `d8f3686ef`; worktree
  clean before editing. Verified pinned main
  `31e2aebf7cec3fe265e131a1ad27374bbe082654` (tree `991cd1cf`, sole parent
  `4071ef9ba`, a squash merge of PR #987) was merged naturally, with **zero
  conflicts**: this branch had changed only four documentation files since
  `4071ef9ba`, and #987 changed no document this overlay owns.
- The merge is verified by content, not by message: `git diff 31e2aebf HEAD`
  shows only the four documentation files, so every non-doc path is
  byte-identical to pinned main. The upstream squash commit `31e2aebf` itself
  has tree `991cd1cf`, equal to the PR-head tree; this branch's local merge
  commit adds only the four documentation edits on top of that tree.
- Delivery identities came from retained receipts and records, not a new
  GitHub query: `/private/tmp/atom-pr987-final-merge-receipt.json` (17/17
  successful checks, tree equality, unchanged protections),
  `/private/tmp/atom-pr987-qualified-merge-result-v3-20261117.json`,
  `/private/tmp/atom-audit-browser-60a8b7-replay2.log`,
  `/private/tmp/atom-audit-mount-diagnosis.md`,
  `/private/tmp/atom-audit-member-route-summary.md`,
  `/private/tmp/atom-pr990-guided-compat-summary.md` and
  `/private/tmp/atom-pr990-85fbd635-failed-job.log`. The post-merge main run
  IDs are recorded as **started** only.
- Scope of this pass: documentation and reference checks only — no app, server,
  browser, test run, provider/model call, PostgreSQL cluster, install, data,
  credential, portable-media write or push. No product, CI, test, schema,
  policy or configuration byte changed beyond the verified main merge.
- The 143 original claim identities, 18 goal rows, historical **111/123
  (90.2%)** and `app_complete: false` are unchanged; the original audit JSON is
  byte-identical. #987's merge, replay2's sign-in, the integrated-but-unmerged
  `76a3bbc15` mapping and #990's then-unmerged current head revise no claim or
  goal. (#990 has since merged as `a7eccddb`; that later fact does not change
  this dated pass.)

## Approved-head correction (docs-only follow-up)

- This pass started from clean worktree
  `codex/readiness-navigation-refresh-20261117` at
  `c56a17cc4d86653e6208e7612315cf093308ddb4` (tree
  `ac17240e9a6456069749177b39342063097e0eff`). It corrects the local approval
  repair identifier to
  `007f43b555656b36f1a92b9003d1d8c71ec24c02` and records two dated head
  updates: #990's now-published `a84de131` (tree `d2424e36`, integrated atop
  actual main `31e2aebf`, 3 independent integrated targeted tests and 692
  CI-contract checks, still awaiting hosted gates/merge) and audit candidate
  `76a3bbc15` now integrated at `72f9a8ba` with an identical frontend tree.
  (#990 later merged as `a7eccddb`; this paragraph remains the dated record.)
- The older `85fbd6357` hosted guided failure remains recorded as dated
  evidence; nothing about it is erased or promoted.
- Scope of this follow-up: documentation only — no push, app, server, browser,
  test run, provider/model call or GitHub query. The original audit JSON, the
  143 claim identities, the 18 goal rows, the historical **111/123 (90.2%)**
  result and `app_complete: false` are unchanged.

## Navigation refresh at merged #990 (this pass)

- Started from clean worktree at
  `49402b9e4a59a514802081a48f267c6195d7d11f` (tree
  `27fa676e3a34e4d6e3f29e733f4659883d8d3469`) on branch
  `codex/readiness-navigation-refresh-20261117`.
- Verified actual main
  `a7eccddb45872182a6e2af096b0ad4ee0516b7e6` (tree
  `d2424e36f83f90e06ab60148aca290690e3a8a70`, sole parent
  `31e2aebf`, the squash merge of PR #990) was merged naturally as
  `b56b722c5409f36eabaf6c3a350b068758c735ea` (tree
  `117bbd380d4b599edf9ae16bde3d0e1206bc434a`, parents `49402b9e4` and
  `a7eccddb`) with **zero conflicts**. The main commit changed 30 files
  (product, tests, CI fixtures and two main-owned engineering documents); it
  changed neither document this overlay owns, and this branch changed no
  non-doc path at the merge.
- The merge tree equals the exact #990 PR-head tree (`a84de131`, tree
  `d2424e36`). All 17 exact-head checks completed successfully; the only
  post-merge main runs recorded are CI `44201417963` and Docker `44201418036`,
  **pending as of the merge**. Receipts:
  `/private/tmp/atom-pr990-final-merge-receipt.json` and
  `/private/tmp/atom-pr990-qualified-merge-result-v3-20261117.json`.
- The #990 qualification is recorded as scoped correction/compat evidence only:
  **3** independent integrated targeted tests, **692** CI-contract checks, and
  the local repair's 26/139/167/73/94 controls plus a 264-node sweep at 257
  passed / 7 identical pre-existing failures. **No broad replay exists at the
  integrated or merged tree**, and no PostgreSQL, browser, restart,
  provider/model or whole-goal result is claimed.
- The older `85fbd6357` hosted guided-duplicate failure (run `44184658257`,
  job `134397829262`, 409 `DECISION_CONFLICT` where plain 400 is expected) is
  preserved as dated evidence. The merged repair restores plain 400 only on the
  alias surface for a terminal repeat, performs no write/status/scheduler/resume
  side effect, and leaves the shared writer's strict 409 for service/governance
  callers and genuine races.
- TASK-WAIT-01 at this cut: the current-main revocation contract file passed
  **1 test** (exit 0; JUnit `tests=1`, `failures=0`, `errors=0`, `skipped=0`,
  **3.240 s**; pytest total 17.25 s) with the revocation still a direct
  `IntegrationToken.status` row mutation. The unchanged legacy-ingestion
  campaign returned **5 PASS / 7 FAIL / 6 NOT EVALUATED**; checks 13–18 were
  never run after the correct 409 guard on `/approve/send`, and no `report.json`
  was written. The traced cause is the text-only ingestion upload
  representation (`upload:<name>`, no materialized bytes) colliding with the
  consumption gate; the accept-then-park inconsistency is preserved as a real
  product negative. The source-representation diagnosis and the ordinary
  `/api/documents/upload` replay remain **pending**; the prepared replay variant
  was not executed, and no claim is made that opaque ingestion uploads work.
- Audit at candidate `72f9a8ba` (`audit-core2`): real member login passed, the
  audit core mount occurred, and exactly **one** summary plus **one**
  executions read returned 200, but `audit.mount.visible_dialogs` reported
  actual **1** against expected **0** and aborted the run before correction,
  learning/export, provider mutation or restart. A read-only diagnosis attributes
  the dialog to the first-run onboarding wizard's asynchronous status gate; the
  first-run dialog-identity diagnostic (new isolated
  `audit-core2-dialogid` runtime) was **underway** at this cut, with no dismissal
  and no acceptance. Receipts: the sanitized `audit-core2` report under
  `/private/tmp/atom-audit-browser-core-72f9a8-20261117`,
  `/private/tmp/atom-audit-dialog-diagnosis-summary.md`,
  `/private/tmp/atom-audit-onboarding-harness-summary.md` and
  `/private/tmp/atom-task-wait-normal-upload-replay-summary.md`.
- Sources, read only: `/private/tmp/atom-root-task-wait-revocation-main987-20261117.{json,xml,log}`,
  `/private/tmp/atom-task-wait-api-triage-summary.md`,
  `/private/tmp/atom-task-wait-normal-upload-replay-summary.md`,
  `/private/tmp/atom-task-wait-current-main-assessment-summary.md`,
  `/private/tmp/atom-audit-dialog-diagnosis-summary.md`,
  `/private/tmp/atom-audit-core-profile-gate-repair-summary.md` and
  `/private/tmp/atom-audit-onboarding-harness-summary.md`.
- Scope of this pass: documentation only — no push, GitHub query, app/server,
  browser, test run, provider/model call, credential, live data, PostgreSQL
  cluster, install, deployment or large checkout. No product, CI, test, schema,
  policy or configuration byte changed beyond the verified main merge. The
  original audit JSON is byte-identical; the 143 claim identities, the 18 goal
  rows, the historical **111/123 (90.2%)** result and `app_complete: false` are
  unchanged.

## Navigation refresh at merged #994 (this pass)

- Started from a clean worktree on a fresh branch
  `codex/readiness-evidence-through-994` at the exact actual main
  `d701872287b16f1e74b512aa7b81fb40b92fe69a`, tree
  `fa66625df9423938e190d17c3425ed59d4e4ffb6`, sole parent
  `a33e8d8ab9352fa59324ebc067772fea4efe24d2` (#993). `origin/main` was
  verified at that exact commit; branch and base needed no synthetic merge.
- PR #994 is **merged**, not pending: exact PR head
  `b57be40f5183c294c91f81e659e1518a7daaf8dd`, all **17** check runs
  successful, and the squash merge keeps the PR-head tree `fa66625`. The
  post-merge main CI `44233465790` and Docker `44233465698` were **pending**
  at this cut, so neither a green nor a failure is claimed for them.
  Receipts: `/private/tmp/atom-pr994-final-merge-receipt.json` and
  `/private/tmp/atom-pr994-qualified-merge-result-20261117.json`.
- The #994 qualified scope is recorded exactly: **520 browser assertions** and
  **34 acceptance cases** across the audit and Learning phases, covering
  evidence download, truthful correction receipt, refusal, revision history,
  reapproval, restart readback and role boundaries; **49** selected
  audit/agent-access/header tests and **692** CI-contract checks. The local
  offline recheck measured the **1,501 ms** browser request hold from captured
  timestamps (1,338 ms to the pending UI snapshot and 163 ms from snapshot to
  release). All **42** original evidence files matched their hashes. This is **synthetic browser and persistence evidence only**;
  broader audit integrity, live models and whole-app completion remain
  unproven.
- The original verifier failure is retained, not erased: it is the obsolete
  `delayed switch report has no recorded latency` assertion. The immutable
  run summary still says `failed`, and the captured hold is not presented as
  UX latency or a before/after performance result.
- PR #993 is also **merged** at `a33e8d8ab` (tree `a69fc37d3`, exact head
  `3ae4a03c4`, all 17 checks successful). Its isolated ordinary-upload
  campaign scored **18/18** on the normal `/api/documents/upload` route with a
  USD 370.00 DOCX, workbook source and matching SHA-256, restart/reconciliation
  without a second send, cancellation and resend protection. Post-merge CI
  `44217198387` passed on **attempt 2** after the Python 3.11 package download
  broke attempt 1; Docker `44217198440` passed. The legacy text-only ingestion
  route, its replay and the prior **5 PASS / 7 FAIL / 6 NOT EVALUATED** negative
  remain separate and unadjudicated; no legacy repair, assignability or
  all-branch TASK-WAIT support is claimed.
- Sources read for this pass: this work order, the scoped readiness brief,
  the #993/#994 merge receipts and qualified-result JSON, the audit verifier
  adjudication and hold-verifier summaries, the CI-selection summary, the
  workbook PR body and the legacy-ingestion contract summary. No GitHub query,
  browser, build, test run, app/server, provider/model call, PostgreSQL
  cluster, credential, live data, install, deployment or push was made.
- Scope of this pass: **documentation only**. No product, CI, test, schema,
  policy, app or configuration byte changed. The original audit JSON is
  byte-identical; the 143 claim identities, 18 goal rows, historical
  **111/123 (90.2%)** and `app_complete: false` are unchanged.

## Goal 16 isolated fresh launch and same-world restart (dated addendum)

- **What passed:** on a detached, clean, exact main
  `d701872287b16f1e74b512aa7b81fb40b92fe69a` (#994, tree
  `fa66625df9423938e190d17c3425ed59d4e4ffb6`), the shipped provisioner created
  the isolated store. A separate command built the production Next frontend with webpack. The documented
  `launch_integrated_local_candidate.sh` then started the backend on loopback
  `8071` and the frontend on `3130` using the launcher guard and a scratch
  **SQLite** store. Real HTTP sign-in and a synthetic task create went through
  frontend-facing routes; both processes shut down and released their ports;
  the launcher restarted both, and an authenticated task read returned the
  **same task ID and title** after signing in again. The runtime source stayed
  clean at `d701872287b1`, the backend instance/child PID changed, the secret hash and
  marker creation stayed stable, and the canonical store was untouched.
  The build and replay both exited successfully. The local verification
  receipt is `/private/tmp/atom-fresh-store-qa.KShIJm/launch-verification.json`.
- **Retained first attempt:** a separate earlier child world also launched,
  signed in and created a task, then was correctly refused a restart because
  the verifier waited only for closed ports while the isolated backend PID was
  still exiting. Its logs and world are kept, and the verifier now waits for
  process exit before the official restart, which then passed.
- **Limits:** **SQLite and loopback with existing dependencies only.** This is
  not browser-interaction, true-deployment, PostgreSQL, cloud/model or
  portable-drive-removal evidence. Goal 16 remains **open**, and #995 status
  and CI are unchanged and not claimed here.

## Navigation refresh at merged #995 (this pass)

- PR #995 merged into main at `160621dfa898ff1d17e749606d41ec3721629b3a`, tree
  `999135d242a36e7221764a580503b2f7553f3dc6`, sole parent
  `d701872287b16f1e74b512aa7b81fb40b92fe69a` (#994), exact PR head
  `5d9ced7e865d32ef889a263e1d4103f5e5d4ef91` with all **17** exact-head
  checks successful, including GitGuardian. The merge tree equals the exact
  PR-head tree.
- #995 classifies only the legacy ingestion producer's own persisted
  index-only locator (`upload:<name>`) and only after the existing
  workspace/tenant, principal, row-freshness and
  `current_extraction_revision(indexed, authoritative, accepted)` checks.
  A caller-asserted `upload:` path cannot exempt a row whose persisted
  locator is blank; materialized uploads keep `os.path.isfile` and binary-hash
  checks; connector and org-bundle locators remain unclassified; there is no
  missing-extraction fallback.
- Evidence at that source: the unchanged synthetic campaign scored **18/18**
  on the exact legacy `/api/document-ingestion/upload` lane, with the correct
  **USD 370.00** DOCX, workbook source and matching SHA-256, restart and
  reconciliation without a second send, and cancellation/resend protection;
  **162** focused/adjacent tests passed on the byte-identical patch. This is
  **synthetic campaign and offline test evidence only**; no cloud, model or
  browser effect is assumed.
- The earlier **5 PASS / 7 FAIL / 6 NOT EVALUATED** campaign remains the
  failure record on its earlier baseline. #995 adjudicates neither ordinary
  UI/browser behavior, live models, connector/org-bundle locators, nor every
  TASK-WAIT branch.
- Post-merge main CI `44239946831` and Docker `44239946783` were **pending**
  at the observed cut, so no green or failure is claimed. Predecessor #994's
  main CI `44233465790` and Docker `44233465698`, pending at its own cut, have
  since passed.
- This local follow-up also contains a **test-only Disconnect regression** in
  `backend/tests/test_task_wait_source_revocation.py`: it mounts the shipped
  OAuth router and exercises `DELETE /api/v1/auth/oauth/tokens/microsoft`
  while a quote task waits, asserting persisted revocation and the
  `source_permission_revoked` 403 before any read/quote, with no provider call.
  That test change is **not merged** at the observed cut and earns no
  shipped-route or goal credit; the historical merged-main revocation record
  stays a direct `IntegrationToken.status` row mutation.
- Scope of this pass: **documentation only** — no app, server, browser, test
  run, provider/model call, PostgreSQL cluster, credential, live data,
  install, deployment, network query or push. No product, CI, test, schema or
  configuration byte changed by this pass. The original audit JSON is
  byte-identical; the 143 claim identities, 18 goal rows, status/counts,
  historical **111/123 (90.2%)**, earlier negatives and `app_complete: false`
  are unchanged.

### November30 — conversation-learning authority and recovery qualification

Unmerged source24af340e3 strengthens the existing learning candidate/event/lesson path: current actor and employee claims, caller-owned ORM/SQL transaction preservation, safe commit uncertainty, automatic mutation retry opt-out and exact-candidate read-only UI recovery. Additive CI layout qualification passes692 controls; mounted UI/transport selection passes88 in6 suites and TypeScript succeeds. An actual Learning-page normal/lost-confirmation pair passes2 controls with synthetic identity/source material and no provider/model/generated-code execution; explicit promotion and declared typed2×7.50=15USD application survive reload. Final backend source-frozen cross-version gates pass223 controls each on Python3.11/3.14, with all15 monitored sources unchanged.

This earns no shipped-main, live model learning-quality, day-scale, PostgreSQL/multi-worker or graduation credit. Response-less proposal creation with no returned locator remains a documented recovery gap; a separate bounded work order requires exact request identity and authorized read-only recovery. Existing143 claim identities,18 goals, historical counts and app_complete:false remain unchanged. Evidence packet: docs/acceptance/evidence/conversation_learning_authority_20261130/ (local qualification complete; hosted review pending).

### November30 — proposal intent and long-history recovery, unmerged

Runtimeb61d2c54f / qualification4ff7ee4d8 extends the unmerged PR1089 learning path: opaque original proposal intent and exact material are bound in the existing creation event, with current actor/employee checks and read-only original-intent recovery after a lost response/reload. No new table/migration/engine. Exact and list readers no longer project only the oldest500 events. Revised/rejected/promoted state and committed peer winners are preserved.

Full post-list backend selection passes239 controls each on Python3.11/3.14,18 sources unchanged; separate durability4 and peer4 pass each. Fresh OS-process public lookup, deactivated authority and overlapping single-process SQLite requests are controlled evidence. UI96 tests/TypeScript and actual browser2 normal/lost-creation cases pass; the latter records one original POST/event, reload and original GET despite a newer unrelated proposal. Synthetic identity/source only. Evidence: docs/acceptance/evidence/conversation_learning_proposal_recovery_20261130/.

This is unmerged local qualification, not shipped-main, live identity/model learning quality, PostgreSQL/multi-worker/day-scale, unrestricted autonomy or whole-app acceptance. Parent PR1089 and hosted/final review remain pending. The143 original claim identities,18 goals, historical counts and app_complete:false remain unchanged.

### November30 — one consolidated Learning delivery

PR1089 now consolidates the current-authority/caller-ownership repair and original-proposal intent/current-state recovery. Both evidence bundles and all original source/negative checkpoints remain retained; no separate proposal PR is required. Mainaad7499f0 integration preserves the qualified successor runtime bytes and every CI lane. Exact consolidated-head hosted checks and the original review-browser recheck remain pending. This does not change143 claim identities,18 goals, historical completion counts or app_complete:false.

Combined Learning source8b0d739be also passes the original review/promotion/method browser2-case gate (34.42s,7217 unchanged source files), including lost confirmation and reload. PR1089 consolidated hosted checks remain pending; no goal counts or broader acceptance change.

### November30 — supported Learning identity follow-through

The reproduced legacy-auth Learning dead end is repaired by reusing the existing current-user mechanism with an explicit protected-page cookie-read option; default role callers and backend gates are unchanged.107 UI controls/TypeScript and all six controlled auth/delivery browser cases are qualified across retained runs, plus the original review/promotion2-case pair.18 backend source files remain byte-identical to the239+8-per-version qualification. Packet:docs/acceptance/evidence/conversation_learning_auth_identity_20261130/. Replacement PR1089 hosted checks and final review remain pending;143 claim identities,18 goal states and app_complete:false remain unchanged.

### November 30 reviewed-skill merge and Learning integration

Reviewed-skill decision PR1088 merged as129a91fd9 after17 exact-head checks and final source/evidence review; post-merge main CI is tracked separately. Learning PR1089 priorf568 completed17 checks, then required a normal merge of that new main. Its8 product files are unchanged and additive CI registration passes67 controls; fresh integration-head CI/review remains required. These are bounded learning/review deliveries, not graduation or whole-app completion.

## Dataset teaching scope and legacy promotion (December2 addendum)

The [scoped teaching successor](TEACHING_DATASET_SCOPE_AND_LEGACY_2026_12_02.md)
repairs a confirmed4failure/2pass source-movement probe while preserving original
promotion journals. Runtime source is df21e0dfd; the expanded hosted source
03ada33ab passed57focused controls. Its selected345case family comparison has
338passed/7failed on both sides with identical case/failure IDs, not a whole-main
comparison. New scope-runtime behavior is measured on Python3.11; two3.14
attempts ran zero tests after dependency setup failures. No pins were relaxed.
This delivery remains pending fresh17checks and final review. It does not close
unfamiliar-model learning transfer, employee quality, all platform/database
coverage or the whole app. The original143claims/18goals remain intact.

### December 7 Outlook acceptance update

The pilot operator confirmed that the synthetic message reached Gmail and that they replied in the same conversation. Authenticated manual intake completed the original assignment after an explicit budget update and retry, and replay returned `already_applied`. [#1265](https://github.com/rush86999/atom/pull/1265) and [#1275](https://github.com/rush86999/atom/pull/1275) add controlled coverage of the original attempt budget and fresh-process reply recovery.

Live automatic resume remains open. Acceptance requires an enrolled Outlook source and an approved public HTTPS Graph callback. Deliver a marked reply to the original waiting assignment, read back its resulting state, and replay the event to confirm one durable effect. The recipient confirmation covers the email exchange and supplies no automatic callback readback.

### December 7 browser wait and process recovery

The ordinary browser journey passed 31 stages and 200 checks on
`2cb960d92`; the application code is unchanged at `0c6db2d97`. The same
question survived independent backend and frontend restarts. A partial answer
left the missing fact outstanding, and reload preserved the second question.
Blank and stale answers were refused. The final reply produced one verified
durable task, and replay produced no additional effect. The browser and
application services were real, with authored responses through a local model
shim. The fixture agent retained its scoped manual owner exception.

Seventeen additional checks passed with separate application processes and
scratch SQLite. They included one durable result under overlapping source
delivery, restart without polling an unanswered prerequisite, and recovery
after claim expiry. The disposable PostgreSQL overlap diagnostic is
[run 47978350483](https://github.com/rush86999/atom/actions/runs/47978350483).
Live-provider judgment, automatic connector intake, production multi-worker
operation, and soak testing remain open. The evidence and scope are recorded
in the [December 7 handoff](https://github.com/rush86999/atom/commit/fd0d66abe).

### December 8 Canvas saved-state recovery and waiting-task cancellation

**Goal 5, Canvas and editable outputs.** [PR #1297](https://github.com/rush86999/atom/pull/1297) merged at `940ab587`. In [the isolated Linux KVM test](https://github.com/rush86999/atom/actions/runs/47996930611/job/147242469950), one Firecracker guest saved a counter, the API restarted, and a fresh authenticated Chromium session reopened the same Canvas and displayed the exact saved JSON and version. The counter remained 1 until a second distinct guest advanced it to 2. The test verified that no fallback ran. This qualifies the tested reopen and restart path with synthetic state on Linux.

**Long-running work.** [PR #1295](https://github.com/rush86999/atom/pull/1295) merged at `b5e70ac8`. The controlled Chromium journey canceled one unanswered job. The job and execution remained canceled, and later answers caused no task dispatch or model calls. The test used scratch data and scripted model responses. Live Outlook callback delivery and production multi-worker qualification remain open.

### December 8 workflow audit and editable workbook verification

Workflow export receipts passed 27 backend checks and two Chromium cases using
synthetic Outlook and Calendar inputs. Domain-independent text categories
passed controlled checks for both sources. Three DeepSeek CLI smoke probes
covered the classifier prompt and parser using synthetic inputs.
[Workflow receipts #1324](https://github.com/rush86999/atom/pull/1324) ·
[Text categories #1326](https://github.com/rush86999/atom/pull/1326)

Branch decision receipts merged at `b0fb06b63` after all 17 trusted checks
passed. The exact merged tree passed 66 focused backend tests and two Chromium
cases. Post-merge CI was still running at this checkpoint.
[Branch receipts #1327](https://github.com/rush86999/atom/pull/1327) ·
[Main CI](https://github.com/rush86999/atom/actions/runs/48211887035)

The employee source-answer journey passed 30 Chromium checks at `b5a985f50`
with scratch data, local embeddings and deterministic model responses. One
original job, execution and task survived restart and source replay. At
`b0fb06b63`, Chromium edited a synthetic workbook through Canvas and
downloaded the saved file. Reopening the file confirmed the edit and preserved
the formula and neighboring value. Reloading Canvas showed the same edit.
The workbook test used the Office API for setup and a scratch identity. A
separate run passed 40 backend and 24 frontend component checks.

Live Outlook intake still needs an approved callback-only HTTPS endpoint and
an enrolled test mailbox. The registered held-out workbook and companion
records are still missing. Independently scored model qualification,
production topology recovery and thresholds, and final web profile
acceptance remain open.
