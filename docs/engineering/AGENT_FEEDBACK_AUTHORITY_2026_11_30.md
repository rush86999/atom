# Public agent-feedback authority and durable outcome

Status: backend repair in progress; no acceptance or merge requested.
Base: main `aad7499f0`. Goal 14 and the employee-training feedback boundary.

## Observed public failures

A real FastAPI agent router and real SQLite service submission, with only
external adjudication replaced by a controlled no-op, produces:

- Own active member / own non-default workspace agent: HTTP 404 instead of 200.
- Same member / foreign-tenant agent in the default workspace: HTTP 200 and
  a durable feedback row instead of 404 and zero rows.

The initial two contract twins fail on Python 3.11 (16.00 seconds). Three
further public controls retain a stale authenticated principal while the durable
User is deactivated, reassigned to another account, or moved to another workspace.
All three still accept and persist feedback. The expanded five-control negative
run reports 5 failed in 15.77 seconds. Both negative logs are retained. Original
negative log is retained privately as `atom-feedback-authority-negative-20261130.log`.
The explicit scratch database is isolated; no live model, account, feedback or
provider operation occurred. These tests establish the routing defect, not
adjudication, maturity, or all feedback surfaces.

## Required final contract

Reuse current User/Agent authority resolution, exact material claims and the
existing decision receipt. Bind current active actor, effective scope and the
exact current agent at the transaction that records feedback and adjudication.
An operation replay must never count the same feedback twice, change confidence
again, create another receipt, or invoke downstream learning again. Preserve
normal polarity, approval trust, qualification and domain policies. Stale actor
or target must preserve peer state with effect none. Rollback, committed but
unverified, and genuinely unknown confirmation must stay distinguishable.

Trace the direct agent route, agent-governance route, reasoning feedback and
existing audit correction writer before changing the shared service. The legacy
writer currently commits submission, confidence, and learning separately; simply
adding a scoped constructor or wrapping it in a nominal transaction is not a
complete repair. Do not create a parallel learning engine, table or new policy.

Qualification must include ordinary public success/refusal, current-actor and
agent changes, same/changed operation material, rollback/readback/lost confirmation,
caller-transaction ownership, real adjudication without external transport,
confidence and learning counters, affected historical callers, Python 3.11/3.14,
existing CI admission and truthful source-bound evidence. All app goals remain open.

## Shared neighborhood and transaction design constraints

Actual shared callers are `api/agent_routes.py`, `api/agent_governance_routes.py`,
and `api/reasoning_routes.py`. The latter has a separately proven correction
subject/receipt path; preserve that path and its ownership rules. Ordinary
reasoning thumbs feedback and the agent-governance route also instantiate the
default service and must be assessed, not silently left as parallel bypasses.

`AgentGovernanceService.submit_feedback` commits before adjudication.
`_adjudicate_feedback` can commit confidence and learning independently;
`ContinuousLearningService.update_from_feedback` catches errors and rolls back.
Confidence may request a gated promotion through the existing canonical
qualification writer. BPE trust-bridge and cache/broadcast effects are separate
non-SQL effects. A blanket savepoint around these calls is not proof of one
atomic, replay-safe outcome, and a callback must not be rerun on unknown commit.

Established transaction practice: keep session lifecycle and the transaction
boundary explicit at the caller, and use a single framed begin/commit/rollback
for the local durable unit. See SQLAlchemy's
[transaction management](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html#managing-transactions)
and [session lifecycle guidance](https://docs.sqlalchemy.org/en/20/orm/session_basics.html#when-do-i-construct-a-session-when-do-i-commit-it-and-when-do-i-close-it).
The repo constraint is stronger than just SQL atomicity: current actor/agent
claims, original operation replay and independent readback must reuse the
existing decision writer. External learning notifications and canonical upward
qualification must remain explicit about their separate confirmation; never
fabricate atomicity across those effects or alter graduation criteria to simplify
this family. Implementation and final qualification remain pending.

## Probe correction during implementation

The expanded negative retained above reported five failures. Inspection of
`core/agent_access.py` established that its workspace-move probe targeted an
existing shared/default registry row: that row remains visible in the new
workspace within the same account. Its rejection expectation was incorrect,
not a product authority defect. The original commit/log remain retained. The
current test is an explicit positive shared-registry compatibility twin; the
other four failure-first expectations remain valid. A true change *after* the
new transaction's authority snapshot still must lose the guarded claim with no
effect. No shared-registry access policy was narrowed to make the probe pass.

## Backend checkpoint (not final family acceptance)

The first real-adjudication/public-surface matrix passes 40 controls on Python
3.11 in 19.60 seconds. Current User/Agent claims, feedback, confidence and local
learning now commit with the existing AuditLog decision receipt. Exact operation
replay does not adjudicate, increment counters, or invoke callbacks twice.
Rollback, audit readback failure, lost commit confirmation, failed cleanup,
nullable JSON, peer actor/agent changes and pending/flushed/SQL caller work have
bounded controls. These are local SQLite tests, not PostgreSQL/multi-worker or
whole-app qualification. The earlier 35 and 28 results remain historical runs.

The canonical shared `core/orm_transaction_ownership.py` is reused byte-for-byte
from PR #1089 source `f56853db2`, at the same path; it is not a new private tracker.
That PR is still pending final hosted checks at this checkpoint. Existing
confidence and continuous-learning methods gain an explicit caller-owned mode;
the default commit behavior for their other direct callers remains. Post-commit
BPE/cache/broadcast and the existing qualification writer are explicitly best
effort, are not SQL delivery receipts, and are not repeated on unknown/replay.
The service's former workspace/default value no longer supplies feedback
permission; the current persisted actor plus the shared registry read rule do.

Remaining: adjacent ordinary reasoning trace-write authority, original-intent
read recovery, UI duplicate/automatic retry/uncertainty handling, broader caller
regression comparison, Python 3.14, final CI admission and evidence, and exact-head
independent review. No public acceptance claim or PR submission yet.

## Adjacent trace negative retained

On backend checkpoint `23e17d229`, ordinary reasoning feedback can name an
own-scope agent but a foreign execution and still return HTTP 200. The targeted
public test fails (1 failed, 7 deselected, 16.15 seconds); the original log
`atom-feedback-foreign-trace-negative-20261130.log` is retained. The old
correction path checks execution ownership, but ordinary feedback did not.
The repair must authorize that same explicit execution before submission and
move step stamping into the claimed local feedback transaction. A pre-read
scope check alone does not qualify the later separate step commit.

The public GLM advisory findings were independently reproduced before repair:
2 failed in 16.39 seconds at `7e35e4b2b` (controlled local adjudication;
all audit sessions redirected to the owned SQLite fixture). A correction with
`comment=None` and `correction_reason` records two feedback rows on repeat;
changing a trace's polarity without a new comment leaves the previous comment
attached. Original log `atom-feedback-dedup-polarity-negative-20261130.log` is
retained. No external model or live audit store was used by these tests.

## Atomic reasoning trace checkpoint

The shared execution-owner helper now covers ordinary and correction feedback.
The writer snapshots and claims the current execution, its owner audit witness
when needed, and the exact reasoning-step material, and stores the trace stamp
and feedback execution link in the same local SQL transaction as feedback,
score, counters and receipt. Independent readback binds the stored stamp.
No raw trace/business material is copied into the receipt. The original
correction-request audit remains a distinct truthful request (not a repair).
Legacy audit-only execution subjects cannot fabricate a durable execution or
trace stamp. An ambiguous or missing requested durable step refuses.

The initial combined suite reports 43 passed in 20.33 seconds on Python 3.11,
including all three retained trace/dedup/polarity negatives. This is not final
qualification: peer execution/proof/step changes and combined trace commit
faults, UI recovery, broader callers, Python 3.14 and CI remain required.

## Commented polarity negative

At `b3a2739b0`, real trusted adjudication of a thumbs-up or thumbs-down that also
has a comment increments total feedback but neither polarity counter: `(1,0,0)`
in both cases. The corrected public negative reports 2 failed, 2 deselected in
15.97 seconds (`atom-feedback-comment-counter-real-negative-20261130.log`).
The existing approval classifier reads the structured context for score polarity,
while the dedicated feedback_type column used only the raw comment token.
The initial attempted negative captured the controlled fixture method too late
and produced no learning row; it is retained separately as a fixture failure,
not used as evidence of this semantic defect. All tests use owned SQLite and
controlled BPE/broadcast callbacks; no external model runs.

## Combined trace and training-counter qualification checkpoint

The expanded local suite passes 62 controls on Python 3.11 in 23.53 seconds.
It includes peer execution/scope/status, owner audit witness, and step-material
changes; physical SQL NULL/JSON null actions; missing/ambiguous durable steps;
atomic trace/feedback/score/counter rollback; lost commit confirmation; and
post-commit peer stamp preservation. Commented thumbs now use the same existing
approval classifier for both confidence and the durable feedback_type column,
so their polarity counters agree. ORM plus physical JSON snapshots now come
from one SQL SELECT, preventing a mixed observation across a peer edit.
Uncommitted local learning logs say Prepared rather than claiming an applied
update. Default direct confidence callers retain their original immediate
promotion behavior; additional freshness checks apply only to deferred feedback
follow-through. Full caller comparison and other declared remaining work are
still pending; no whole feedback/app or PostgreSQL qualification is claimed.

## Canvas feedback mirror negative

On `5248b22d3`, the neighboring set/clear mirror helpers still borrow the first
CanvasContext when the current owner's lookup returns none. Two public tests
fail in 16.43 seconds: ordinary own-agent feedback changes another user's
foreign-account context, and the clear endpoint changes that same foreign map.
The failure captures the persisted peer state and feedback row count, not just
an HTTP status. The original `atom-feedback-canvas-mirror-negative-20261130.log`
is retained. Both paths must share the authoritative context owner/scope claim;
no generic feedback success may conceal an unauthorized mirror write.

## Canvas ownership checkpoint

The first shared owner/account context snapshot and physical-state CAS closes
both retained foreign-context writes. The focused Python 3.11 suite reports
64 passed in 24.46 seconds. New feedback includes its mirror in the original
feedback transaction/result digest; the unsafe route fallback is removed.
The clear endpoint reuses the existing receipt/commit/readback frame with an
explicit CanvasContext resource. Legacy agent receipt metadata stays unchanged.
This is an intermediate checkpoint: owner success, no-change receipt stability,
context peer/commit faults, coherent duplicate-intent handling, and UI uncertainty
still need qualification before submission. No final acceptance is requested.

## Atomic mirror, dedup and historical callers — retained checkpoint

The successor keeps content dedup inside the scoped decision transaction,
restores a cleared own-Canvas mirror without readjudicating old feedback,
and binds standalone clear decisions to their exact context resource.
Receipt effect flags are included in the result material; changing flags or
borrowing an agent receipt for a context cannot certify a result. Actual
demotion status and contextual thumbs polarity/counters are covered.

Focused contracts: **83 passed on Python 3.11 (30.02s) and 3.14 (31.68s)**.
The ten-file historical caller selection now reports **606 passed, 80 failed**
on Python 3.11 (144.07s), exactly matching the base's 80 failure identities;
zero new failure identities. The intermediate 580/106 result and subsequent
fixture-repair logs remain retained. All ten runtime source hashes stayed
unchanged during the final gates. No baseline failure was waived or hidden.

Caller fixtures now provide actual active scoped actors, committed setup,
learning/Canvas tables and explicit response metadata. The learning-loop
and idempotency controls exercise real durable decisions rather than an
ordered query Mock or a route mock bypassing atomic dedup. Correction requests
retain subject validation precedence and original refusal codes.

This remains an intermediate backend checkpoint: original-intent read-only
recovery, frontend uncertainty handling, final CI registration, public-boundary
qualification and complete source-bound evidence are still required. No
feedback-family PR, acceptance, merge or deployment is claimed.

## Receipt integrity prerequisite and missing recovery boundary

New feedback and context-clear receipts now authenticate complete metadata
and audit-row material with the existing keyed fingerprint mechanism. Explicit
UTC timestamps normalize across SQLite readback. Existing agent decision
receipt formats remain unchanged. Five adversarial controls alter stored
intent, effect material, description, timestamp or remove the seal; even
expectations rebuilt from the altered receipt cannot verify it.

Full focused: **88 passed on Python 3.11 and 3.14**. Existing update/promote,
replacement and stop contract selection: **67 passed on Python 3.11**.

The next missing public boundary is recorded failure-first: after one verified
feedback operation, GET `/api/agents/own-agent/feedback/operations/one` returns
404 because no recovery endpoint exists. One supplied contract fails as
expected (17.21s); the original log remains retained. Implementing the endpoint
and frontend reconciliation is still required; the family is not ready for
acceptance. A recovery check must never submit, train, cancel or stamp again.

## Original feedback operation recovery — intermediate successor

GET `/api/agents/{agent_id}/feedback/operations/{operation_id}` now inspects
the original sealed decision without DML or resubmission. Current active
authority and exact original intent/result are required; authority is read
again before returning success to detect changes during readback. Missing
receipts remain effect unknown, while an owned committed receipt with changed
or deleted results remains committed unverified. Foreign operation/target
access is refused. Caller pending edits stay pending and can be committed
by the caller afterward. Lost confirmation recovers without another learning
update or callback.

Recovery matrix: **17 passed on Python 3.11 (18.20s) and 3.14 (18.69s)**.
The original missing-route negative and the additional authority-during-readback
negative remain retained. SQL observation verifies zero writes for successful
recovery. This does not complete Canvas-clear recovery or frontend handling;
combined regression/CI and public-boundary evidence remain pending.

## Canvas-clear recovery and combined backend qualification

GET `/api/canvas/{canvas_id}/chat-feedback/operations/{operation_id}`
reconciles the original clear receipt. Shared internal decision checks serve
both writer and reader; the reader has an explicit terminal path before any
claim or mutation. Missing owned receipts remain unknown; foreign access is
404; altered/deleted contexts or receipts remain committed unverified.
A no-change clear can recover with effect none, but a later selected thumb
cannot be cleared by inspection. Current authority is re-read before success.
Caller pending edits remain caller-owned. No raw message body is required
for recovery.

The missing-route negative was retained first. Expanded Canvas tests include
zero-DML success, lost confirmation, changed authority during readback and
preservation of later choices. Combined eight-file backend gate: **121 passed
on Python 3.11 (33.94s) and 3.14 (35.28s)**. This supersedes the earlier
separate 88/17 gates for this source. Frontend pending-intent/retry handling,
browser qualification, final regression/CI admission and evidence remain open.

## Frontend request helpers — integration pending

`lib/agent-feedback-api.ts` uses the existing shared API client with
`retry:false`, explicit operation IDs and GET-only original-operation recovery
for direct agent feedback and Canvas clear. Bare 200s, different operation or
audit IDs, unverified outcomes and contradictory clear/effect flags are
uncertain rather than success. Only an explicit client-error response with
verification.effect none confirms refusal; transport errors never authorize
a new write. No raw server error is surfaced by this helper.

Frontend request contracts: **16 passed** on Node 22 (1.476s), without installs.
These helpers are not yet wired into Agent Studio or Canvas; no user-visible
retry/uncertainty repair or browser qualification is claimed at this checkpoint.

## Agent Studio intent handling — bounded component checkpoint

Agent Studio now uses the shared feedback request helpers. A synchronous
lock prevents double dispatch; sessionStorage stores only viewer/target/kind/
operation identity before sending. Unknown confirmation survives remount and
blocks another correction while offering GET-only original-operation recovery.
The hook fences changed viewer/target scopes, stale handlers and unmounts;
failed storage refuses dispatch. The dialog reports recorded/pending review
rather than promising future agent learning. Accessible test-task and per-step
feedback button names were added.

Three frontend suites: **26 passed** on Node 22 (2.385s). Actual mounted
Agent Studio tests drive configure, controlled task output, correction submit
and remounted unknown recovery without a second POST. Hook tests also cover
account/target scope switches, unmount, storage refusal and confirmed no-effect
refusal. Full frontend TypeScript no-emit check passes after an explicit
fallback-state annotation. Error subclass prototype is set explicitly for
the existing TypeScript target so confirmed refusals retain their type.

Limits: the component identity hook currently uses the existing legacy
current-user lookup; modern-cookie identity and live account-transition
qualification still require the general identity integration, not an assumed
pass from injected test identities. Canvas UI wiring and browser/end-to-end
qualification remain open. The tests control transport and do not certify
live execution/model behavior or whole-app completion.

## Canvas clear UI — controlled checkpoint

Canvas no longer clears a selected thumb optimistically or silently swallows
a clear failure. The shared minimal intent is persisted before dispatch;
verified clear updates the choice, while uncertainty keeps it selected and
blocks feedback controls. Original-clear recovery uses GET, then reads the
current durable choice map instead of blindly clearing a later selection.
Viewer/canvas scope is checked again before applying that map. If the
choice-map refresh fails, the UI honestly asks for a reload.

The ordinary Canvas page tests now include a real-shaped clear receipt and
an uncertain clear followed by GET-only recovery, asserting one clear POST
and disabled controls while pending. Existing training/router feedback is
not dispatched by clear/recovery. A no-agent model-routing feedback response
is no longer described as agent training.

Four frontend suites: **90 passed** (Node 22, 6.254s); full frontend
TypeScript no-emit check passes. Controlled transport and injected identities
are used; modern-cookie/live account-transition qualification, ordinary
new-thumb intent/recovery, browser evidence and final CI remain open.

## New Canvas thumbs — verified ordinary-feedback path

Ordinary Canvas training feedback now uses an explicit operation and verified
receipt before changing the selected thumb. Its shared pending intent is
bound to viewer, agent and canvas; double gestures and clear-vs-submit
overlap are synchronously blocked. Unknown confirmation offers original GET
recovery and reads the latest durable choice map without repeating training
or router feedback. The independent best-effort router feedback POST has
automatic retries disabled and is never invoked by recovery.

`submitVerifiedStepFeedback` shares payload construction with the existing
trace helper. Correction requests keep their separate request-only audit
response contract; they cannot enter the ordinary verified helper. A denied
recovery read never releases an uncertain original intent: a read refusal
is not proof that the write had no effect.

Five frontend suites: **98 passed** (Node 22, 6.421s); full TypeScript
no-emit check passes. Mounted Canvas tests cover ordinary feedback, note,
unknown clear/new-thumb recovery and one-write behavior. Legacy correction
response compatibility and same-agent/different-canvas fencing are covered.
Modern-cookie and real account-transition qualification remain open, along
with browser verification, final CI admission and evidence. Existing trace
feedback controls outside this Canvas message path retain their previous
helper contract; no broad qualification of every feedback UI is claimed.

## Credential/intent coherence and existing web bridge

Three public mismatch probes established that an old UI viewer intent could
be submitted under a different authenticated actor: direct feedback, reasoning
feedback and Canvas clear all accepted it. Their original three-failure log
is retained. An optional expected_actor_id now compares only against the
fresh authoritative User id before any effect; it grants no authority. The
existing actor claim still binds active status, role and scope in the write
transaction. Matching-viewer positives and legacy/default callers remain.

Feedback uses five thin same-origin Next API handlers, delegating credential
forwarding to the existing forwardBackendApi. The existing SDK cookie bridge
and exact bearer precedence remain the only transport mechanism. Explicit
invalid authorization never falls back to a cookie, dot-segment paths are
refused, and transport loss never retries a mutation. The shared API client
uses an empty per-request baseURL for these protected calls.

The general opt-in cookie-aware current-user helper is reused byte-for-byte
from Learning's submitted source; default no-token behavior is preserved.
Feedback falls back to the canonical reauthorized SDK session identity when
needed, sends that viewer binding on writes and never uses a browser-local
UUID as feedback authority. This is reuse, not a second authentication engine.

Full backend contracts: **127 passed on Python 3.11 (35.68s) and 3.14
(36.77s)**. Seven frontend suites: **115 passed** (7.173s); TypeScript passes.
The gateway tests control SDK decoding and backend transport; component tests
include SDK-only identity and unavailable identity. These do not replace the
remaining real browser auth/return/recovery campaign or establish mixed-account
browser acceptance. Final affected regression, CI registration/evidence and
independent delivery review remain open. No live credential/provider action.

## CI admission and final affected comparison

The eight backend contract files are registered as a complete isolated
backend step, with additive step dictionaries, lane membership and order
references synchronized. The seven frontend suites are registered as a
complete frontend step. No existing command, environment, dependency,
required aggregate or failure policy was relaxed.

The first admission run found two preservation failures (the extra-lane
order reference was missing) while all 625 real shell matrix cases passed.
After correcting that reference, **67 preservation controls passed**, with
the 625 matrix cases explicitly deselected in this second run and reused
from the retained first run. Aggregate job and validator source are unchanged.
This is not a claimed fresh all-692 passing run.

Final ten-file Python 3.11 affected selection: **606 passed, 80 failed**
(143.86s), with exactly the same 80 baseline failure identities and no new
failures. Both original and final logs remain retained.

Caller tracing found no production importer of AgentStudio at this checkpoint;
its mounted component controls are not a public-page browser result. The
served `/agents` page and shared ReasoningChain still have legacy feedback
handlers that require assessment before a broader UI claim. Actual browser
qualification will target the served Canvas route. Existing AgentStudio caller
tests are also being checked rather than assuming the new focused suite
proves their compatibility. Delivery and whole-app goals remain open.

## Existing Studio caller compatibility

The older complete Studio suite initially failed all 43 cases because it
mounted the newly session-aware component without an SDK provider. The
fixture now supplies a complete controlled backend/SDK viewer and clears
pending intent storage per case. Its submission test returns a real-shaped
receipt; its uncertain-delivery assertion checks retained intent and disabled
resubmission instead of the old definite-failure toast. No case was dropped.

The original failing log is retained. The repaired complete suite passes
43/43, and the full eight-suite frontend gate now passes **158 tests**
(8.629s). The older suite is included in the same required frontend CI step.
Public-page browser and remaining served feedback callers are still open.

## Accepted-main integration

Main e2451a0be (including accepted reviewed-skill decisions and navigation)
is integrated by a normal merge. Four registration conflicts were additive;
both parents' complete step dictionaries and relative orders are retained.
All 21 feedback-owned product files remain byte-identical, so their recorded
127-control backend qualification is reused at that scope. No unrelated
accepted product lane was reimplemented.

Integrated registration: **67 passed, 625 deselected** (21.95s); aggregate
and validator logic remain unchanged. Integrated frontend: **158 passed**
(9.999s) in eight complete suites. TypeScript no-emit check passes. Hosted
checks, browser qualification and remaining served feedback caller assessment
still require their own evidence; this integration does not certify them.

## SDK-only real Canvas negative — browser campaign started

The first actual Canvas campaign uses a real SDK-encoded cookie with no
localStorage bearer. Document/history and identity transport are controlled;
feedback SQL/routes and the existing Next gateway are real. The sandbox first
refused local socket binding before any browser action; that setup log is
retained separately. The authorized loopback run then rendered Canvas but
redirected to login during bootstrap: context, history and logic requests
returned 401. It never reached a feedback gesture. Frozen scratch readback:
zero AgentFeedback rows and zero AuditLog rows. Servers were stopped.

This is a product-path negative, not browser acceptance. Prior Learning's
NextAuth-labelled fixture also injected a legacy localStorage bearer, so it
does not establish this SDK-only case. The remaining matrix has not run.

Trace shows the shared API client injects legacy localStorage credentials
but not the canonical SDK session used for page admission. Before changing
this cross-cutting path, inspect all caller/explicit-authorization behavior
and retain real-session qualification. The existing canonical session already
reauthorizes against backend /api/auth/me; do not create a second token engine.
The installed-v4 [official client documentation](https://next-auth.js.org/getting-started/client#getsession)
provides getSession for reading the active session outside React. Its session
callback is the existing repo mechanism for projected backend credentials.

A bounded public-source Go GLM Flash advisory completed with zero tool events
and no fallback. Its unmount/scope-change success-cleanup finding requires a
regression: an unseen successful response currently clears reconciliation
identity before discarding the result. Two other suggestions are not accepted:
same-tick overwrite overlooks synchronous storage before await, and a recovery
404 cannot certify an earlier write absent. No advisory is self-acceptance.

## Unseen-success intent cleanup repair

The public advisory's unmount case was reproduced: one strengthened hook
control failed while the other eight passed. A successful response arriving
after unmount or scope change now leaves its original opaque intent stored
for GET reconciliation when the view returns. It is not presented as success
or replaced by a newly generated operation. The same-tick two-consumer
overwrite suggestion was not reproduced: both consumers share synchronous
storage and only one transport call occurs.

Three focused frontend suites pass **32 tests** (2.481s). The original
failing regression remains retained. This client repair does not close the
separately captured SDK-only bootstrap credential gap or browser acceptance.

## Shared API client SDK credential repair — browser recheck pending

The shared request interceptor now delegates credential selection to the
existing auth-headers module. Explicit Authorization or Axios basic-auth
configuration remains exact; it is never replaced by localStorage or SDK
credentials. Without explicit credentials, a legacy bearer remains first.
Otherwise browser requests may obtain the existing canonical SDK session
through getSession and use its already server-reauthorized backendToken.
No SDK token is decoded, persisted or cached by this path. SSR gains no
implicit identity.

Automatic credentials are limited to configured backend and same-origin
`/api/` requests. Third-party absolute/protocol-relative URLs, overridden
external bases, non-HTTP targets and URL user-info receive no automatic
credential. This also removes the prior legacy-token injection into such
URLs. These cross-cutting changes affect all shared Axios callers and its
fetch adapter; no route authority, retry budget or permission floor changes.
The repo search found no shared-client literal external HTTP calls or
production defaults.baseURL mutations; dynamic external targets remain
explicitly protected by the origin controls.

Twelve complete frontend suites pass **214 tests** (9.852s); TypeScript
passes. Real Axios adapter tests cover SDK-only, explicit bearer/basic auth,
third-party confidentiality and fetch retry-policy preservation. SDK helper,
existing auth-header and API error-path suites are included in CI. The
previous SDK-only actual Canvas negative still requires a new browser pass
against this source; no browser acceptance is inferred from these controls.

## SDK browser fixture correction after runtime repair

On the shared-client repair, the real Canvas flow reached one feedback row,
one training receipt and one clear receipt, then failed its final assertion
that localStorage remained empty. That assertion conflicts with the existing
_app AuthBridge, which intentionally mirrors a validated SDK backendToken
into legacy storage/cookie. The failed run is retained as a fixture mismatch,
not an accepted browser pass.

The corrected assertion proves the initial browser input is only the SDK
cookie, with no pre-seeded legacy bearer. Metadata separately discloses the
app's subsequent legacy mirror. It does not claim SDK-exclusive transport
through every request or after reload. No product code or authority was
relaxed to correct this fixture. A fresh exact-source pass is still needed.

## Verified-choice / optional-router timing repair

The corrected SDK-input browser exposed a separate product race: a verified
training thumb became visibly selected while an independent best-effort
router POST still held the gesture lock. An immediate clear looked enabled
but was ignored. Frozen SQL readback is one feedback row, one training
receipt and zero clear receipts. The browser failure is retained.

A deterministic mounted-page test holds router confirmation indefinitely
and reproduces the ignored clear. The repair completes the verified training
UI path immediately; router observation runs independently with retry false
and cannot alter later selection/notice state. Non-agent router-only gestures
show disabled controls while pending rather than silently ignoring clicks.

Four focused frontend suites pass **98 tests** (6.63s); TypeScript passes.
The failure-first single-case run and original browser world remain retained.
A real browser recheck is still required; no accepted SDK browser result is
claimed yet. Learning PR1089 separately merged as d2607c9ac after all17
exact-head checks, both workflows and eight source/artifact integrity checks
were independently reverified. Its controlled scope remains unchanged;
post-merge CI is tracked read-only, not inherited.

## Real Canvas browser matrix at cd73f110a

Six auth/delivery cases now pass across **two retained executions** at
unchanged product source: SDK-bootstrap normal (1 pass, 16.57s), followed by
the other five previously unexecuted cases (5 passes, 79.23s). The passing
first case was excluded from the second run. Modes are SDK-cookie-only initial
input, legacy bearer and legacy cookie; each has normal and response-loss
delivery. Existing SDK-to-legacy mirroring is explicitly disclosed.

Each case reaches one real feedback row, one training receipt and one clear
receipt, with no second training write after lost confirmation and reload/GET
recovery. Controlled document/history and synthetic identity transport are
disclosed; real feedback SQL, current-user claims and gateway transport run.
This is not live model quality or real-provider acceptance. The SDK normal
rendered capture was visually inspected. All run source fingerprints remained
unchanged; servers stopped and original failures/captures/databases remain.

Further SQL readback found a training-subject fidelity gap not covered by
those delivery counts: a reply without reasoning text stores an empty
original_output, while its visible text is only in the step context's
input_summary. Before final delivery, bind the actual visible reply as the
training subject and retain reasoning as context. This gap, the legacy
served feedback callers and remaining evidence/review/hosted gates keep
the family and whole-app goal open.

### Visible reply as training subject

The mounted regression failed against the prior reply body (one failure),
then all 99 focused UI controls passed after binding the complete visible
reply to the existing thought/subject field. Optional reasoning remains
separate context; the 200-character input-summary limit does not truncate
the training subject. The real-browser fixture now checks the SQL
original_output, not just feedback and receipt counts. Browser requalification
of this changed request body is still pending.

The changed request body was then qualified at 3de4dec8b in one
controlled six-case browser matrix: 6 passed in 95.64 seconds, unchanged
source fingerprints. Each normal/lost-response case across SDK-initial,
legacy bearer and legacy cookie login verifies the actual stored subject
`Synthetic answer`, one training receipt, and one clear receipt. TypeScript
also passes. This proves delivery and stored subject fidelity in the controlled
Canvas fixture; it does not prove model quality or repair the remaining
legacy reasoning-feedback controls. Original browser worlds remain retained.

### Served reasoning controls, intermediate repair

A mounted failure-first test proves that parent-owned refused writes selected
a green thumb before confirmation. The display now waits for its writer and
locks concurrent gestures. The actual Canvas live/history step callbacks no
longer swallow errors: the shared component uses original agent/run/step
material, canonical current viewer, durable minimal intent and GET-only
recovery through the existing helpers. Missing source identity is explicit,
never a manual run or default-agent training write. Global chat forwards the
server turn identity when present; anonymous generator/history traces remain
readable and explain why feedback is unavailable. No new model call is used.

The first affected gate exposed one legacy Canvas fixture still observing
the removed helper, plus an incorrectly unencoded GET expectation in the
new test. Both original failed logs are retained; the fixture now observes
the real verified helper, and the GET assertion matches encoded operation
identity. The corrected three-suite gate passes 100 tests; TypeScript passes.
Global chat identity forwarding is a subsequent change awaiting its own
affected gate. The separate agents-index audit viewer still parses opaque
step ids and remains unqualified. No whole-app feedback acceptance.

The seven-suite served-neighborhood gate then reported 164 passing controls
and nine failures, all in GlobalChatWidget. A separate execution with the
prior committed ReasoningChain and ChatMessage source at ec0238b75 reproduced
exactly those nine failure names (21 passed / nine failed). Candidate bytes
were restored and checked afterward. The failures concern existing model
label and approval queue fixtures; none is hidden or called green. The
other six suites pass, including both ChatMessage variants and approval
acknowledgment controls. Final TypeScript passes after turn-identity
forwarding. Both reasoning suites are added to the existing frontend CI
step without changing its other commands.

### Original audited execution reader and agent-page join

Failure-first public reads proved two defects: a durable retained own
execution returned 404 while an unowned process-global tracker chain
returned 200. The existing chain route now resolves the active current
User, reuses existing audit execution ownership and agent visibility,
and prefers durable reasoning steps. Explicit foreign step scope is
refused. The process tracker only supplements an already-authorized
execution whose identity and agent match; it never supplies authority.
Reads run without autoflush and write no receipt, feedback or training.

The agent page now delegates to AgentReasoningAudit: the existing scoped
audit execution list supplies real opaque execution ids; the original
source reader supplies original text and step numbers. It uses the shared
verified feedback component, with current-viewer intent/recovery. Late
old-agent responses and mismatched source ids cannot render or train.
No-run/read-error states are explicit. This replaces the obsolete page
handler that split a step id and sent empty thought material. Existing
page fixtures now test delegation; six actual component tests cover exact
positive/negative subjects, late source, empty list, mismatch and lost reply.

The registered frontend gate passes 297 tests in 16 suites (12.002s).
The full eight-file backend feedback gate passes 132 tests on Python 3.11.
Python 3.14, legacy route fixture requalification and actual served audit
browser verification remain pending. The initial legacy read subset
failed five mock-only fixtures without authoritative rows; fixtures now
use real scratch current-user/execution/agent rows. A fixture-edit attempt
put imports before a future declaration and failed collection; that log
is retained, corrected import order requires a fresh final run. No prior
failed artifact is erased or represented as a passing run.

Final retained reader checks: Python 3.14 full feedback gate also passes
132 tests (33.98s; 3.11 33.78s). The five legacy chain-reader cases pass
with real scratch authority and typed tracker/durable subjects (21.28s).
An intermediate single missing-chain assertion expected the global app's
error envelope although the isolated router exposes detail.error; it was
corrected to check NOT_FOUND, with the failed run retained. No authority
function was bypassed to satisfy those fixtures. The final frontend gate
and TypeScript remain green at the declared source; real browser coverage
of this newly joined agent-audit surface is still outstanding.

### SDK-initial Agents-page admission, intermediate repair

The first real agent-audit browser attempt stopped before page launch on a
fixture constant import; its original log is retained. With the import
corrected, the browser captured the real SDK-only user being redirected
to login before the agent list (75.46s; unchanged source). The page's own
localStorage-only guard and explicit Bearer-null requests bypassed the
existing credential-aware transport. This is a runtime admission defect,
not an audit-reader acceptance.

All six page request sites now reuse apiClient.fetch, preserving Response
handling and retry:false. No new auth store or credential parser is added.
The page no longer infers missing identity from localStorage absence;
canonical SDK or legacy credentials are resolved by the existing shared
transport. A real 401 still expires the session; a 403 reports refusal
without logging out a valid principal. Current-user role reads opt into
the existing cookie-aware read path. These changes affect the page's
list/progress/run/stop/delete/edit callers and require regression checks.
The first four-suite gate passes 67 controls and TypeScript; an additional
403 preservation control and the actual browser retry remain pending.
The extended scratch browser uses real audit-list/chain SQL routes with
a retained execution and step; identity and agent-list admission transport
are controlled. It makes no live model/provider call.

The next browser run reached the actual agent list, audited source and
recorded feedback after the admission repair. It still failed two fixture
checks: the SQL assertion used execution_id instead of the existing mapped
agent_execution_id, and the lost-response assertion checked before the
intercepted fetch finished (the recovery control is visible but disabled
while busy). Correct the mapped-column assertion and wait for the recovery
control to become enabled. This run is retained as failed, not qualified;
no production change is inferred from these fixture errors. Raw scratch
logs include synthetic session material and must not be uploaded verbatim.

### Served agent-audit qualification and accepted-main integration

At c3dad932b the actual Agents page audit passes both controlled SDK-initial
browser episodes: normal and lost response, 2 passed in 30.80 seconds, source
fingerprints unchanged. The latter reloads and uses GET recovery. Each
stores one feedback/receipt against own-execution/step 4 and the exact
retained thought. The normal rendered capture was visually inspected.
Identity and the agent-list transport are controlled; the audit list,
original-source reader, feedback SQL and shared gateway are real. No model
execution is used, and SDK credentials may subsequently be mirrored by the
existing app bridge; this is not SDK-exclusive steady-state qualification.

The final frontend selection passes 298 tests in 16 suites (12.945s), plus
TypeScript. Full legacy reasoning-route neighborhood: candidate 107 passed
/26 failed; the pre-reader source ddd8dd6ea reproduces exactly the same
26 failure identities and 107 passes. Candidate source bytes were restored
and verified. Those failures are not waived, hidden or called passing.

Accepted main d2607c9ac was merged normally as f21fec338. The before/after
Git-object comparison confirms all 26 qualified feedback runtime files
are unchanged. Additive CI ledgers merged automatically; their registration
gate is running. The optional tool-denied public GLM advisory (public source
HTTP200 and exact-Git provenance independently checked after initial
automatic review rejection) timed out at 90 seconds with no output/tools
or paid fallback. It supplies no independent review verdict.

The accepted-main CI registration gate is now complete: 67 passed, 625
deselected in 22.04 seconds. The unchanged aggregate shell cases retain
their previous qualification. Review packet assembled under
`docs/acceptance/evidence/agent_feedback_authority_20261130/`: eight
controlled browser cases, source-object prefixes, retained baseline
comparisons and sanitized captures. This remains a submission pending
independent final review and exact-head hosted CI.

### PR #1091 final-review finding: fabricated original step subject

Do not accept the initial draft head 03b45f3e6. A root failure-first public
probe found that an ordinary linked feedback request could supply invented
original text while the writer CAS-bound a different real step. The negative
failed and the valid twin passed before this repair. Authority and CAS alone
did not prove the relationship between the quote and the retained source.

Ordinary linked training now requires the exact typed retained subject
(thought, then action, then observation) before any claim/effect. Current
source scope is proven before quote comparison. The same relationship is
checked during readback/recovery, so a valid old receipt with a fabricated
quote cannot certify it or overwrite its recorded data. The source-kind
selector is server-derived; a field in caller step_content cannot bypass it.
Separately authorized audit correction requests keep their request-only
quote contract, not an applied/verified repair claim.

The UI uses one subject selector for display and submission, preserving
action objects and skipping absent/empty thought strings. The agent audit
no longer replaces a durable action with a synthesized description. Added
negative/valid twins cover fabricated quote, matching thought, action,
observation, foreign-source refusal ordering, correction-request
compatibility and conservative recovery of the previous writer semantics.
The first focused run exposed only new fixture issues (missing recovery
router, recorded versus requested label, exact uppercase typed error code);
those failed runs remain retained. Four UI suites pass 108 controls. Full
gates and the expanded actual-browser thought/action matrix are pending.
Historical evidence under agent_feedback_authority_20261130 remains frozen
at its original declared source; a successor packet must record this repair.

The final source-binding backend gate passes 139 controls on Python 3.11
(37.85s) and 3.14 (38.73s). The exact registered frontend CI step passes
302 tests in 16 suites (12.83s), plus TypeScript. An earlier hand-written
command used a .tsx suffix for the .ts API-bridge suite and only ran 293
tests in 15 suites; that partial run is retained, not presented as the
full gate. The full command was extracted directly from CI for the final
execution. The expanded real-browser thought/action normal/lost matrix
is the remaining source-binding boundary check before a successor packet.

The four original-subject browser episodes pass at 6c8cb8f83: thought and
action-object subjects, each normal and lost-response/reload/GET recovery,
4 passed in 61.52s with unchanged source fingerprints. Historical browser
worlds and captures remain retained.

The broader regression comparison must use accepted main, not only the
previous draft. On the identical 13-file selection, the earlier draft and
source-binding candidate both had 720 passed/110 failed; accepted main has
735 passed/95 failed. Its baseline worktree differs from main in only three
document-navigation files; all product/test/workflow source is identical.
Thus the prior-draft comparison masked 15 introduced fixture failures.
They are not reclassified as unrelated baseline failures.

The affected legacy route fixtures now supply actual current User and
scoped AgentRegistry rows, and concrete decision_verification dictionaries
instead of MagicMock's dynamic children. Chat write-through controls use
the real writer/receipt, an owned original execution and matching original
step subject. The unknown-source control now explicitly requires 404 and
no training instead of false best-effort success; it is renamed to state
that contract. No production authority guard is bypassed or loosened. A
missing json import in the first fixture run is retained; the corrected
class selection passes 28 controls. The whole chat-trace file is admitted
to the existing backend CI step; full gate/registration/regression checks
for these test-only corrections are pending.

The corrected full consumer gate now passes 150 controls on Python 3.11
(44.59s) and 3.14 (46.85s); CI registration passes 67 controls with 625
unchanged aggregate cases deselected (24.83s). The corrected 13-file
affected selection is 735 passed/95 failed (176.07s), exactly the accepted
main baseline's 735/95 (158.76s), with identical failure identities and
zero introduced failures. This replaces, rather than relabels, the earlier
720/110 regression result. The real chat controls no longer mock away
the writer they assert has changed durable trace rows. All changes after
the 6c8cb8f83 browser matrix are test/CI/documentation-only; qualified
product bytes are unchanged, so no duplicate browser campaign is run.

Final adjacency review found a distinct producer issue: the shared
reasoningTextToStep normalizer gives a REST summary display sequence 1;
the new verified adapter had treated it as retained step number 1 when
the turn carried an execution id. A mounted negative reproduced the
false locator. Summaries now carry an explicit presentation marker and
submit run-level feedback without an invented durable step locator. The
UI labels this distinction; actual recorded steps keep their original
locators. Global Chat, ChatInterface and Canvas share this normalizer,
so one correction covers all three producers. The backend twin proves
that such a run-level feedback receipt leaves the real step's score
untouched. It does not claim the supplied aggregate text is a verified
individual stored step. New exact frontend and consumer gates are pending.

The summary-locator successor passes 151 backend consumers on 3.11
(38.70s) and 3.14 (39.35s), the exact frontend CI step 303 tests in 16
suites (12.47s), and TypeScript. The seven-file chat hook/widget consumer
selection is 131 passed/9 failed; the accepted-main-equivalent worktree
reproduces exactly those nine failure identities (131/9), with no new
failures. The same three navigation-doc differences, and no product/test
differences, apply to that main baseline source proof.

The four served audit browser episodes remain bound to 6c8cb8f83 and actual
recorded thought/action steps. The later summary-only producer change is
qualified by the mounted actual normalizer/feedback component and the real
public API no-step-stamp twin; it is not represented as a new ordinary
summary browser campaign. Original durable-step browser inputs do not
carry a summary marker and retain the same locator/subject path. No
duplicate browser campaign or unqualified model-quality claim is added.


### Browser JSON number interoperability follow-through

Failure-first public API probe: three valid number representations were refused
(3.0/3, negative zero/zero, exponent/fixed notation), while boolean, string and
precision-loss negatives remained refused. Retained negative log:
`/private/tmp/atom-feedback-json-number-negative-20261130.log` (3 failed, 3 passed).
Original-subject comparison now recursively compares JSON number values with
finite Decimal values without float coercion or precision normalization; boolean
and string types remain distinct. Physical-state CAS, receipt digests and seals
remain unchanged. Existing authenticated action browser twins now carry quantity
3.0, rendered through actual browser JSON.stringify rather than Python formatting.

References: [RFC 8259 numbers](https://www.rfc-editor.org/rfc/rfc8259#section-6)
and [ECMAScript JSON serialization](https://tc39.es/ecma262/multipage/structured-data.html#sec-serializejsonproperty).
This is quote interoperability, not permission or source-material relaxation.
Focused trace file: 23 passed on Python 3.11; Python 3.14 and complete gates pending.


Final numeric successor gates: 157 passed on Python 3.11 (23.03s) and 3.14
(25.01s). Actual audit browser thought/action × normal/lost: 4 passed in64.30s
at c1887dd97f22, source unchanged; action quantity3.0 visibly serialized to3
and recorded once. Normal action capture visually inspected. Broad backend:
735 passed /95 failed in146.98s, exact accepted-main failure identities after
normalizing only the launch-directory backend/ prefix. Zero introduced failures.

Hosted prior-head CI exposed an additional information-question fixture gap:
its auth-module mock removed the new resolver, then its global-fetch double
missed the shared axios fetch adapter. The fixture now retains actual auth exports
and delegates its page transport through the actual credential resolver, preserving
the Bearer and job-identity assertions. Exact six-suite hosted selection now
100 passed (6.103s). Retained intermediate missing-export/transport negatives,
local wrong-cwd edit attempt and watchman sandbox initialization failure remain
private logs, not passing evidence. No production behavior changed in this fixture repair.
Accepted main CI46444223837 completed success; PR1091 needs its own final-head checks.


### Final hosted frontend consumer follow-through

At pushed59920a9af, information-question100 controls passed hosted, but the next
selection exposed three legacy tests using the async credential interceptor as
synchronous code. Tests now await the real interceptor and use actual `/api/`
targets; all original authorization/request-id assertions remain. Exact selection:
152 passed in4.502s. Failure remains retained in job142022533481/run46468179180.

Broader CI selections then exposed three additional fixture contracts: the Agents
review mock lacked the now-used fetch adapter; native Canvas fixtures allowed SDK
session/log requests to escape to a dev backend; and workflow-generator visual
progress expected fabricated manual/default-agent training. The review mock now
supplies its existing controlled fetch transport. Shared MSW supplies signed-out
session defaults and accepts SDK diagnostic posts, with explicit authenticated
suites retaining their own overrides. The generator control now requires readable
progress, disabled training and zero POST for its unlinked visual rows. Existing
linked-source positive controls remain in the full feedback selection. No runtime,
permission, provider or product-profile change; no deleted/skipped test.

The first broad diagnostic runner incorrectly joined one multiline Node command
into Jest arguments; that invocation failed CLI parsing and is not a product or
passing test result. The corrected separate Tasks/Skills four-command selection
passed. The final linewise CI Jest runner is source-monitored; qualification is
recorded only after it terminates unchanged. Old evidence packets stay frozen.

Final linewise CI Jest run:26commands,0failed,frontend source unchanged throughout. TypeScript --noEmit --incremental false exited0. Separate Tasks/Skills multiline four commands passed. These are CI command executions, not unique test counts or full app acceptance. No runtime change after c188 browser qualification.
