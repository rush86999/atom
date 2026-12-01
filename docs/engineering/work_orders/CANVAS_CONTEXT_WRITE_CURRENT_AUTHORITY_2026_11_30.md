# Canvas context writes: current authority and truthful manual learning

Status: draft PR1093 submitted; final-source qualification and review remain open.
Accepted main is pinned `748b3c09e`; PR1092 post-merge CI passed. Historical
intermediate checkpoints below retain their original scope and pending wording.
Current runtime is the successor of `825319792`; successful served UI, controlled
SQL contracts and baseline comparisons are distinct evidence scopes.

Goal alignment: teaching, durable company context and Canvas ownership. These
public routes initialize context, merge state and record manual corrections that
can become later agent lessons. Single-tenant/personal-scope compatibility stays
intact; no SaaS requirement or broader role grant is introduced.

Initial read trace: `api/canvas_routes.py` calls the existing per-session
`ServiceFactory.get_canvas_context_service`. Its `get_context` filters context
by user and effective account label, but `update_state` and
`record_user_correction` commit after that read. Context creation does not load
the durable Canvas. Reproduce fresh peer authority changes and a foreign-Canvas
initialization before choosing a repair. The probe controls identity only; it
uses the real public handlers, service, scratch SQL and current User rows.
No agent is attached to the probe context, so it cannot dispatch model learning.

Before editing: trace every service caller and frontend consumer, compare the
existing Canvas ownership/write services and accepted feedback transaction
helpers, preserve internal caller-owned work, and distinguish a human-provided
manual lesson from proof of an audited agent execution. Reuse those mechanisms;
do not add a second permission engine, training runner, table or migration.

Required contract if the negative reproduces: current active principal and exact
durable target/scope bound at the effect boundary; one truthful original receipt;
original-only replay/recovery without duplicate lesson or context; stale peer and
caller work preserved; confirmed rollback distinguished from committed readback
failure or genuinely lost confirmation. Keep state/learning effects atomic to the
extent the existing SQL boundary supports, disclose any separate best-effort
side effects, and verify the real consuming surface before acceptance. Do not
certify only an entry guard, a mocked success or a fabricated execution source.

Boundaries: no live database, provider/model, script execution, spend, send,
deployment or new48h wait. Original failures, source hashes and scratch worlds
must remain retained. Broader callers and served UI remain unqualified until
measured; this work order does not close an entire app goal.


## Measured initial baseline

At accepted main cabff3664,10 public controls produce7 failures and3 valid
twins (11.03s). Six failures are state/correction after a fresh peer changes
active status, suspension status or raw account scope between context read and
commit. The seventh creates an owned context attached to the peer's Canvas.
Fresh SQL confirms the peer authority changes survive. This is an unrepaired
negative, not a new acceptance or a permission to discard the route contracts.
Raw log: docs/acceptance/evidence/canvas_context_write_baseline_20261130/.
No runtime file has been edited. Additional training/incident-evaluation side
effects and internal draft-correction callers must be traced before repair.

## Intermediate shared guard checkpoint — not a finished submission

The service now reuses the existing Canvas creator/co-editor scope policy,
active-actor claim and durable Canvas fence. Context reads resolve the current
User in a fresh session; scope labels from entry are not authority. State,
correction, history and reset writers bind exact raw context identity and all
four physical JSON documents before mutation. A peer edit causes a no-effect
conflict; pending/flushed caller work is refused without committing, flushing or
rolling it back. New-context initialization applies its initial state in the
same commit and rechecks absence after acquiring the existing authority/Canvas
claims. No table, migration or parallel permission engine was introduced.

The first integration run had9 failures/1 pass because the initial fixture had
Canvas mirrors without the authoritative CanvasAudit source required by the
existing lifecycle policy. That intermediate output is retained; it is not a
baseline or a reason to bypass the policy. The fixture now seeds real creation
audits. Replaying the same ten public controls on accepted-main-equivalent
runtime still yields7 failures/3 passes (14.04s). The candidate passes all16
expanded controls on3.11 (13.54s) and3.14 (16.55s), including exact-peer-state,
unflushed/flushed caller preservation, one-commit initialization and a winning
peer context appearing after the first miss.

Shared-caller behavior changes are intentional and still require qualification:
`get_context` and existing mutators now refuse unverified/deleted/foreign Canvas
sources and inactive users instead of serving orphan context alone as authority.
Chat binding and agent attachment currently stamp `context.agent_id` directly
outside those mutators; migrate their actual writes to the same claim rather than
assuming this checkpoint certifies them. Document save calls manual correction
from a real preceding agent-authored CanvasAudit. Preserve that distinction;
a free-form manual correction must not invent an audited execution source.

Still open before submission/acceptance: one original receipt and replay/readback
recovery, truthful handling of all correction/lesson/incident-evaluation effects,
agent-binding authority, full Canvas source-material binding, read consistency,
legacy compatibility/affected comparisons and the served consuming boundary.
The legacy correction pipeline still has separate commits and background model
distillation; this checkpoint does not claim atomic learning or qualify any model.
No new PR, merge, deployment or live provider operation is authorized by these
local passing controls alone.

## Primary learning transaction counterexample and checkpoint

A real SQL learning-row probe then fails the guarded checkpoint in2.41s: the
first correction commit contains zero AgentFeedback rows; a fresh peer deactivates
the User; the next commit inserts one training row and still returns200. The
recorded commit sequence is `[0,1]`. Model/journal leaves are controlled, but both
context and AgentFeedback writes are real SQL. The control requires the ordinary
learning record to remain, so dropping training cannot pass it.

The context correction and its primary AgentFeedback row now commit together
under the admitted claims. The unused AgentLearningEnhanced constructor was
removed from this local SQL path; no learning method had been called on that
object. All17 controls pass on3.11 (17.09s) and3.14 (18.33s). This qualifies only
the primary SQL unit. Autonomy reset, derived/permanent lessons, incident/reflection
writes and background distillation still have their legacy separate boundaries.
They require current-authority/source-bound follow-through and honest receipt
recovery before this family can be submitted or accepted. The current code must
not be described as all learning effects atomic or as live model qualification.

## Agent-binding scope checkpoint

A further public initialization probe accepts a foreign agent and a missing agent:
2failed/1valid passed (3.86s). Creation does not execute those agents, but the
persisted binding is later consumed by correction learning. The writer now reuses
`resolve_audit_scope` and `scoped_agent_for_scope`, the same current-scope Agent
reader policy used by accepted feedback. A guarded no-op registry update freezes
its exact id/raw account/workspace/status/owner before context writes. Shared/null
Personal-Edition aliases retain the existing policy; no administrator-wide
foreign-scope bypass is added. Peer scope/status changes win the claim.

All22 controls pass on3.11 (23.92s) and3.14 (25.21s), including the primary SQL
learning unit, valid/missing/foreign binding twins and two peer registry winners.
This validates binding scope, not an execution permission or model competence.
The receipt/recovery, derived-learning boundaries, direct binding callers,
full-source material and served-UI requirements above remain open. No PR or
acceptance is claimed for this intermediate branch.


## Caller-owned derived-helper primitive

The working GLM coding CLI returned a bounded proposal from5,261 bytes of
verified-public source. Root review found a malformed signature and an
unconditional embedding callback that itself can commit/rollback and dispatch
a model. The proposal was corrected rather than applied verbatim.

Incident generation, correction reflection and Playbook creation now offer
keyword commit=False preparation while their default committed behavior remains
unchanged. The false path flushes the intended row and leaves commit/rollback
to its caller. Playbook embedding is not invoked on that path. Eleven real
scratch-SQL controls pass on3.11 (9.13s) and3.14 (10.93s): caller commit/rollback
choice, uncommitted unrelated work, existing-row counter rollback, default
persistence and controlled embedding callbacks. Thirty existing Playbook
hybrid/review/draft/eval controls pass on3.11 (7.53s) and3.14 (7.30s). No model
was used by those application tests.

These are reusable transaction primitives, not the finished correction pipeline.
The Canvas service still invokes its derived helpers with legacy default commits
until the full original-operation writer is assembled and qualified. Autonomy
reset and background model distillation also remain separate; do not certify
them from these helper controls. The bounded CLI status document records the
working path and preserves the unqualified ZCode/large-review boundaries.

## Caller-owned autonomy-reset wrapper

The capability service already had a CAS implementation supporting commit=False.
The reset_maturity and reset_autonomy_cycle wrappers now expose that option,
preserve existing positional reason/default calls, and report preparation rather
than durable completion when the caller owns the transaction. No CAS algorithm,
gradation floor, lifetime counter or epoch meaning changed.

The helper/epoch selection passes22 on3.11 (23.66s) and22 on3.14 (24.77s): this
is15 transaction-helper controls plus7 retained correction-epoch controls, not
the separate22 public-context controls. Caller commit/rollback remains explicit;
verified success27 stays27, its new epoch baseline is27, success/total history
and peer configuration remain intact. No verified failure is invented.

Automatic approval review rejected the proposed second external CLI dispatch
because it could not verify the copied runner or publication of the autonomy
source. That request was not executed or rerouted. The small wrapper change was
completed locally instead. The earlier public-only GLM proposal remains separately
recorded and qualified after root correction; no blocked transfer is called done.

The source-frozen three-helper/default gate at7d282827d9bb also passes41 on each
interpreter (18.26s/19.01s), with all8 monitored files unchanged. These primitives
still need integration into the entire correction operation, its source binding,
derived effects, original receipt and real consumer. This remains an intermediate
branch, not a PR/acceptance or whole-app completion.


## Deterministic local-learning assembly — intermediate

A new real public correction probe observed five commits at a71d43a7f: primary
context/feedback, autonomy reset, incident, draft Playbook and permanent lesson.
The first commit had no incident/draft and still-autonomous capability state.
The test controlled only model distillation and the embedding backend; it read
real committed SQL at each boundary. Negative:1failed/22unselected,2.40s.

The context and primary feedback now prepare their deterministic autonomy reset,
incident, draft rule and permanent rule lesson before one shared commit. Helpers
use their existing commit=False paths; no embedding callback is dispatched.
The ORM Agent configuration is explicitly expired after its SQL capability CAS,
so appending the permanent lesson cannot erase the newly reset maturity/epoch.
Preparation/commit errors roll back this local SQL unit; they are not swallowed
as a successful partial learning write. Three injected failures after real
incident/reflection/journal preparation must leave context, feedback, incident,
Playbook, epoch and lessons unchanged.

This is not a complete correction contract: model distillation, its synchronous
legacy fallback, operation identity/receipt/replay/readback, exact source binding,
other direct binding callers and real served consumer qualification remain open.
No all-learning atomicity, model quality, PostgreSQL or multi-worker claim follows.
The standing app goal stays incomplete; this intermediate branch has no PR yet.


## Manual correction original-operation receipt — intermediate

Two new public probes fail the prior route (duplicate teaching and changed
teaching accepted under the same operation). The request now accepts an optional
operation_id; new manual operations use the existing sealed AuditLog frame and
_commit_and_verify/_replay helpers. The guarded context service can prepare its
local correction SQL without committing or scheduling the model callback. One
receipt joins the local unit; identical replay does not append or reset again,
and changed request material conflicts. Read-only original-operation recovery is
available at context/corrections/operations/{operation_id}. Ordinary success
keeps its message and adds data containing the operation/verification metadata.

The result digest privately binds physical context JSON, primary feedback,
incident, draft Playbook and bound registry state, with UTC-normalized SQL dates.
Raw teaching and configuration are never stored in audit metadata. The signed
extra labels the source manual_correction, not an audited execution. Generic
feedback sealing gains only this new action; previous receipt frames are intact.

Initial integration9failed/19passed (44.29s): claiming User before entering the
shared context guard was our own emitted DML, correctly refused as caller work;
it also obstructed peer winners. The role-aware claim now follows the existing
clean-service admission/claims and still precedes commit. Preparation errors and
commit uncertainty have distinct handling. Retained controls plus the first two
replay twins then pass28/28 (23.62s). The expanded receipt gate passes10/10
(8.95s), covering original-only read recovery, changed material, seal corruption,
current actor, peer state, rollback, lost confirmation and postcommit audit loss.

The separate model callback runs only for a newly verified local commit, never
on replay; the response explicitly says distillation separate_unverified. Its
remaining source/authority/durable recovery work is NOT completed by this unit.
The broader work order (other context writers, source material, direct binders,
served consumer and compatibility comparisons) remains open; no PR/acceptance.


## Exact Canvas source fence — intermediate

Six real public races reproduce at the receipt checkpoint: after context read,
a peer changes Canvas content, edits latest audit details or appends a new audit;
state/correction still applies (6failed,10.93s). The guarded context writer now
supplements the shared owner/co-editor policy with exact physical Canvas and
latest CanvasAudit material, then rechecks the newest generation after its no-op
DML. It does not adopt a newer source and call it the authorized prior state.
Correction readback also privately binds the durable source into its digest.

The initial fence integration19failed/23passed (36.82s) exposed representation
errors: custom JSONColumn was not detected by isinstance(JSON); server-default
SQLite timestamps differ textually from rebinding a decoded datetime; the
existing ownership fence itself updates updated_at. JSON TypeDecorator fields
and source timestamps now use exact physical text. updated_at is excluded from
source material, while actual content/editor/creation/audit fields remain bound;
our supplemental no-op explicitly preserves updated_at. One controlled
predicate-diagnostic run (1failed2.50s) identified field names only, not values.
The diagnostic code was removed. The corrected42-case source/receipt/context
gate passes36.89s on3.11 before the added nullable twins.

Physical SQL NULL, JSON null and empty-object source twins are retained to prove
unchanged nullable sources can write and recover. This fence is local controlled
SQL qualification, not the remaining model/consumer/binding/recovery app goal.


## Real chat binder atomicity — intermediate

The real integrations.chat_routes._bind_canvas_chat_session function still
stamped context.agent_id directly, then called a second state commit. Six
scratch-SQL probes reproduce5failures/1valid twin (23.66s): foreign/missing agents
remain stamped even when the later guarded state call fails; foreign/missing
conversation ids are accepted; revocation after context read leaves a partial
agent stamp. The valid owned target is retained as an ordinary twin.

CanvasContextService.bind_context now admits one clean SQL unit and binds the
old and proposed AgentRegistry rows through the existing scoped Agent reader
and exact claims. It reuses resolve_chat_read_scope and additionally requires a
durable owned ChatSession, then freezes its exact owner/channel/thread/title/
message-count/physical metadata before committing both context binding fields.
The chat binder delegates to this service rather than stamping directly. A
missing context is initialized and bound in one commit using the existing
create_context with optional commit=False preparation. Existing default create
behavior is unchanged. Legacy conversation reclamation remains the established
chat reader's job; no missing/foreign/placeholder session is invented as owned.

The first six controls pass6.63s. Expanded11controls pass on3.11 (31.41s) and3.14
(14.15s), source frozen: pending/flushed caller edits survive refusal and caller
commit; fresh/existing context each have one combined commit; a peer session
owner change wins and leaves both binding fields unchanged. No model is called
by the binder. These are real SQL and the real internal chat function, not a
counter stub. An external helper-proposal worker is separately restricted to
verified-public main source for the existing presence service.

This is not a full binding delivery: original operation receipt/readback for
this binder and attachment/presence/audit atomicity are still open, as are old
incomplete chat fixture compatibility and real served consumer verification.
The public attach route still has separate presence/binding/audit commits; do
not certify that path from the chat binder controls. Background distillation,
other context-operation receipts and final affected comparisons also remain.


## Existing presence service transaction preparation — intermediate

A single tool-denied GLM proposal used2,848bytes of public
core/agent_coordination.py at merged main748b3c09e; unauthenticated HTTP200 bytes
matched Git. Requested opencode-go/glm-5.3-flash, one attempt, no fallback. Reported
token fields input1110/output758/reasoning32 are not a billing total or proof of
physical served model. No private/unmerged source or credential was attached.
Root rejected its duplicate existing-presence query, required keyword-only
commit=False compatibility, and strengthened the extracted notification helper.

MultiAgentCanvasService.add_agent_to_canvas now prepares/flushes when commit=False
and emits no WebSocket event. Default behavior still commits and broadcasts.
The reusable broadcast helper independently reads actual durable presence,
Canvas scope and registry name/category instead of trusting a precommit ORM echo.
It refuses pending caller writes before readback, including shared-connection
in-memory SQLite. This is a notification check, not a new authority grant.

Initial3 real SQL controls pass on3.11 (5.63s) and3.14 (6.32s): caller commit or
rollback retains ownership of both presence and unrelated edits, preparation
emits nothing, postcommit notification uses actual stored hire data, and default
return/persistence/notification behavior remains. An added shared-connection
control exercises the uncommitted-echo refusal. Final focused gate recorded in
the successor helper evidence packet. This primitive is not yet integrated into
the public attachment writer; context/presence/audit/receipt assembly stays open.


Final presence helper gate:4passed on3.11 (4.43s) and3.14 (4.90s), monitored
source unchanged. The extra StaticPool case proves that a second Session's view
of an uncommitted presence is not durable confirmation and emits nothing.
An attempted in-memory *startup* URL had stopped conftest with exit4 because the
app pool options require a file-backed scratch engine; no tests ran in that
attempt. The successful runs used the established explicit scratch-file setup.
No unrelated database engine configuration was changed to make the gate pass.


## Public attachment transaction assembly — intermediate

Five public probes at85507a4df reproduce4failures/1valid twin (5.53s): inactive
actors attach, a same-account foreign-workspace hire attaches, presence/context/
audit commit separately, and original replay appends another audit. The existing
attach route now delegates to one domain adapter over the established sealed
decision frame. It prepares bind_context first, then role-aware current User
claim, existing presence helper commit=False, exact presence-row claim, Canvas
audit and one sealed AuditLog receipt in one SQL transaction. Current creator/
co-editor Canvas policy and the shared scoped Agent reader stay authoritative;
no new role/permission engine or execution authority is introduced.

A verified first join may emit its existing notification after commit. Replay,
read-only recovery, confirmed rollback, lost confirmation, and committed-but-
unverified readback do not announce a second join or rejoin a departed hire.
Notification is best effort, not a durable exactly-once delivery/outbox claim.
The ordinary success keys remain; operation/audit/verification metadata is
additive. Recovery GET: /{canvas_id}/agents/operations/{operation_id}.

The old and proposed Agent plus current Canvas/context source are bound. Context
creation on a just-observed miss now completes from that admitted snapshot;
get_or_create and bind do not re-read and silently adopt a newer source between
miss and claim. The public attachment writer likewise removed a duplicate context
read. Its new audit timestamp is explicit; the shared legacy audit factory keeps
its default timestamp behavior for the untouched detach caller. Existing active
presence is preserved; multiple legacy active rows refuse without collapsing peers.
Success lists filter through the existing Agent scope; shared/null Personal rows
remain valid through that same reader policy.

Initial5controls pass5.39s, expanded13pass11.65s. Frozen combined82controls pass
on3.11 (106.59s) and3.14 (92.45s), including22attachment controls plus retained
chat binding, presence helper, source fence, correction receipt and context gates.
Pending/flushed caller work, peer scope/role/source winners, no-repeat recovery,
rollback, audit/target readback loss, seal tampering, departed presence and shared
Agent compatibility are real SQL controls. Model/WS leaves are controlled.

This remains an unaccepted intermediate branch: raw NULL Canvas workspace receipt
metadata gets its own follow-up twin; UI intent/recovery, ordinary agent-list
reads, detach atomicity, other context receipts and background learning remain
open. No full Canvas/app, live model/provider, PostgreSQL/multiworker or deployment
claim follows from these82 controls. Broader caller/fixture baseline comparisons
and real consuming UI are still required before a coherent submission.


## Raw target workspace receipt follow-up

The nullable target twin reproduces1failure/22unselected in2.51s atd3955aab3:
attachment succeeds against an authorized Canvas whose workspace_id is SQLNULL,
but receipt target_workspace_id substitutes the actor's ws-a. The decision now
records the admitted Canvas's exact raw workspace in target metadata and keeps
the actor's raw workspace separately in signed extra. No scope policy changed.
All23attachment controls pass on3.11 (24.99s) and3.14 (25.79s), source frozen.
The earlier82combined gate remains bound to its declared previous source;
this follow-up qualifies the metadata correction and expanded attachment gate,
not an invented82-case rerun or final app acceptance.


## Public attached-hire read consumer

The real GET /{canvas_id}/agents consumer reproduces3failures/1valid twin (4.46s):
an inactive current User still reads, a corrupt legacy foreign-workspace presence
exposes its Agent, and a presence carrying the wrong Canvas tenant is returned.
The reader now reuses current-actor resolution, canonical Canvas owner/co-editor
policy and the same scoped Agent SQL predicate as the writer. It checks current
actor fields again and rejects a changed Canvas source before returning data.
No read writes, commits, reclaims a conversation or manufactures a receipt.

active_canvas_agents gains optional keyword scope/tenant filters. Authenticated
list and attachment receipt responses pass authoritative values, so filtering
happens in SQL rather than post-loading foreign Agent metadata. Omitted keywords
preserve existing internal caller behavior; bare data-load/training consumers
remain explicitly unqualified and must be traced before claiming all reads safe.
Shared/null Personal hires remain visible via the existing reader policy.
31 read/attachment/presence controls pass on3.11 (33.39s) and3.14 (34.40s), source
frozen. This does not close detach, UI original-intent recovery, other context
receipts, background learning, broad baseline comparisons or served UI proof.


## Attachment expected viewer contract

The request and original-operation GET accept an optional expected_actor_id hint.
The server compares it with the authoritative current User; the hint never
selects an account or supplies authority. Verified results expose the actual
actor_id so the consumer can bind its retained intent. A valid supplied original
identity is echoed on confirmed pre-effect refusal; no fresh identity is created
for an error. Conflicts against an existing receipt carry do_not_repeat, so a
client cannot treat no-new-effect as proof its original intent was unused.
27attachment controls pass on3.11 (30.38s) and3.14 (31.63s), source frozen after
normal merge of accepted main748b3c09e as24cfaf40e. The UI transport/consumer is
still being qualified and is not certified by this server-only gate.

### Retained attachment UI and exact requested-role proof

The modal retains actor/canvas/agent/role/original-operation before POST, disables transport retries, refuses receiptless success, and recovers with GET only. Current viewer changes cannot settle an earlier request. Recovery compares the expected requested role against the sealed original request digest; existing presence role is not substituted for requested role. No new receipt/table or permission grant. Local controls: Python 3.11 attachment 28 passed (42.64s); modal/helper 38 passed (1.408s); TypeScript noEmit clean. Logs retained privately under /private/tmp/canvas-role-proof-20261130.log and canvas-role-ui-20261130.log. Python 3.14 successor run, full source-bound packet and served UI proof remain open; this is not family acceptance.

## Scoped hire selection for data-load consumers

Failure-first real connector gates reproduce6 failures/3 valid twins across GDrive, OneDrive and Zoho: inactive current users and foreign-workspace presence rows were accepted. Shared current_canvas_agents now delegates the existing public current-principal reader; connector canvas_load_role accepts the actual user id and translates typed refusals. Public upload selects its agent and role from one verified list, before reading/ingesting file content. Legacy internal no-user helper calls are unchanged and remain unqualified; training resolution and detach are still open. This is admission proof, not authority binding through a later ingestion commit or external dispatch. First integration exposed a missing Zoho HTTPException import (1failed14passed); fixed before the final gate. Retained logs: /private/tmp/canvas-load-hire-negative2-20261130.log and canvas-load-hire-fixed2-20261130.log. No provider/model or upload extraction executed. Full-family acceptance remains open.

## Training panel current-principal and hire resolution

Real training-context negatives reproduce2failures/1valid twin: inactive current principal receives a panel and a foreign-workspace hint selects a hire. The route now reuses authoritative_actor, current_canvas_agents and agent_reader_condition for every candidate source. Session and proposal queries bind tenant, and an unresolved agent cannot expose a linked session. This is a read repair, not proof of a training/graduation write or execution. Existing compatibility fixtures now carry real Canvas creation audit sources; the ordinary member twin owns its Canvas. No role grant or permission bypass was added. The original6failure compatibility log is retained, along with the initial two unsafe admissions. Final18-control gates pass on both interpreters after preserving the existing foreign-tenant404 response order. Logs: /private/tmp/canvas-training-final311-20261130.log and canvas-training-final314-20261130.log. These are controlled read/compatibility gates, not training-write or full-family acceptance.

## Detach atomic decision in progress

Four real public DELETE negatives reproduce: context remains bound, no sealed receipt/replay, inactive actor accepted, and foreign-workspace legacy presence removed. The existing attachment writer is generalized to a distinct sealed detach action, sharing actor/Canvas/context/Agent/presence claims and commit/readback. Detach prepares removal with commit=False, clears only its matching current-user context binding, records one CanvasAudit/receipt atomically and uses original-only GET recovery. A legacy presence without context does not invent one. Leave delivery is separate best effort after verified durability, not an outbox or physical-stop promise. The first36-control gate passes3.11 (45.83s); expanded rollback/lost-confirmation/rejoin/no-context twins are running. Parallel agent_coordination_routes and the frontend detach transport remain unqualified; neither is closed by the local public Canvas gate. Existing AGENT_RUN/VIEW dependencies must remain when migrating parallel routes.

Expanded detach/attach/presence gate:40passed3.11 (50.94s). Confirms rollback preserves active presence/binding, lost confirmation recovers original read-only with no second leave, later reattachment survives original replay, and contextless legacy detach creates no context. Same40-control3.14 gate is running on unchanged runtime; its result is not yet claimed.

## Parallel coordination presence adapters

The existing permission dependency uses RBACService.check_permission over User.role. The adapter retains AGENT_RUN/VIEW dependencies, requires their subject to match the authenticated subject, then re-evaluates that same policy on the shared writer/reader's freshly resolved actor. The existing exact actor claim includes role/status/raw scope, so a permission lost after resolution cannot commit. No stale passed grant is treated as authority and no new permission engine is introduced. Join/remove delegate the same presence/context/audit/receipt writer; read delegates the scoped reader. Existing success-response/list envelopes and status/role fields are retained with additive verification metadata.

Corrected failure-first public gate:6failed1passed21.82s. Four unsafe join/read admissions, missing original receipt and an untyped foreign-Canvas500 are exposed; the existing pre-request viewer-demotion permission refusal is the passing twin. An initial test assumed data.items rather than the actual data list; its output is retained but is not used as product-negative proof. Initial repaired gate7passes. Expanded54-control coordination/attach/detach/presence/read gates are now running on both interpreters, including post-permission revocation, pre-claim revocation and dual-subject mismatch. No full-family acceptance is implied.

Expanded coordination/attach/detach/presence/read gate completed:54passed3.11 (78.35s) and3.14 (80.56s). The permission-loss and dual-subject twins refuse with no presence/context/receipt effects. Normal coordination join/replay/detach preserves the response envelope and has exactly two receipts and two notifications. Remaining handoff/coordination execution paths, no mounted detach UI caller, background learning and full family compatibility/served UI work remain open.

## Separate correction follow-through: measured failure and required design

At product26e420ec5, two real-SQL negatives fail on3.11 (17.71s). Raw correction material with no original operation reaches the controlled model and journals a lesson. A real confirmed public correction, whose follow-through is deferred at the existing callback seam, appends another fallback lesson after a peer deactivates its User. The original User revocation remains committed. Model output is doubled; the lesson/configuration writes are real. Retain /private/tmp/canvas-followthrough-negative-20261130 and its log; this is unrepaired negative evidence, not acceptance.

Trace: the sole production distill_and_journal_correction caller is CanvasContextService._after_correction_commit. Direct record_user_correction(commit=True) and the document-save learning adapter must also enter the original receipt lifecycle; commit=False preparation remains caller-owned. AgentJob is unsuitable: _active_job treats every pending/running AgentJob as an agent execution and would block ordinary run admission. AgentOperationTracker can trigger social-post hooks, so it is not a harmless substitute. Existing TaskOperationRecord and outbound_operation_claim already provide original identity, staging in a caller-owned SQL transaction, claimed/dispatching/succeeded/uncertain states and conditional transition effects. Reuse that mechanism with an explicit manual-correction namespace that cannot count as generic execution or contribution credit; no new table, runner or migration.

Required implementation: stage one source-bound original reservation with the primary correction/audit; derive worker input from that sealed original, not caller-supplied text. Re-admit current User/Canvas/context/scoped Agent and exact source before dispatch, and again before journal SQL. Claim once before a potentially served call; dispatching/uncertain work is read/reconciled, never automatically served again. Keep local journal/status/child proof atomic and preserve peer/caller work. A legitimate child lesson must remain verifiable through the parent receipt lineage rather than silently breaking the parent result digest. No-loop fallback uses the same admitted original and journal boundary. Preserve useful valid distilled/fallback/unteachable twins; do not close negatives by simply disabling teaching. Existing mark_status runs its transition_effect after CAS, so calling the caller-owned context guard from that hook would falsely reject the ledger's own DML. Resolve this ownership ordering explicitly; never clear ownership tracking or add an unverified bypass.

Established-practice research: Temporal requires idempotent activities because retries can repeat external calls (https://docs.temporal.io/activity-definition); Celery late-ack guidance likewise warns of multiple task execution and requires idempotence (https://docs.celeryq.dev/en/stable/userguide/tasks.html). Apply those identity/uncertainty principles using Atom's existing ledger; do not introduce either framework or claim exactly-once physical model execution. Scope the actual LLMService to the freshly admitted workspace/account; the legacy _default_llm_service() constructs an unscoped default service and cannot certify that boundary. No live model/provider/credential authority is granted by this work order.

### Existing operation-ledger admission ordering

The shared mark_status helper now has optional transition_admission for trusted synchronous authority/source claims before ledger DML. It refuses initially mismatched status/payload without invoking admission; a peer that wins afterward makes the CAS roll the losing claims back. False/exception/asynchronous admission refuses the unit; only the winner-only existing transition_effect may write the local journal/receipt. No caller-write tracking is cleared or bypassed. Existing callers without the hook retain their transaction path. The existing staging primitive accepts an optional server-owned operation_type so manual correction reservations can avoid generic-agent execution/contribution-credit classification; omitted type preserves every current caller's namespace.

Real SQLite admission/effect/source-allocation gate:30passed3.11 (47.98s); the same30-control3.14 run is terminal and recorded in its retained log. This qualifies the shared primitive only. No correction runner uses the new hook yet, and the two follow-through negatives remain unrepaired. Do not mark them closed from this gate.

## Original correction follow-through integration checkpoint

The original correction transaction now stages one manual-namespaced TaskOperationRecord and seals its immutable descriptor into the primary receipt. The callback captures immutable IDs and a factory bound to the admitted database engine; it never relies on a closed request Session or global SessionLocal. Direct commit=True correction calls enter this same sealed writer; commit=False is still local preparation. Document-save learning uses its save-audit ID as the logical operation and claims that exact current source, skips stale callbacks and non-content presence rows, and preserves the manual-source distinction.

The existing operation CAS admits fresh User/Canvas/context/scoped hire and original correction material before dispatch and journal. Exact Agent/ledger snapshots are captured BEFORE validation so a peer's newer configuration cannot be adopted by a later no-op claim. A separately sealed dispatch-admission marker and the ledger status commit before a possible model call; resetting mutable status cannot re-serve the original. Actual model scope/attribution comes from the admitted workspace/account/User/hire. Raw material or wrong target hints cannot authorize a call. Local journal/confidence update, terminal ledger result and sealed child audit commit together. Primary replay verifies that exact child lineage/current material after a legitimate lesson changes the Agent; unrelated peer edits still fail verification. No model/provider plaintext is placed in audit metadata.

No-loop fallback uses the same original reservation and commit boundary. Distilled, unavailable-provider fallback and unteachable outcomes remain; all five original lesson tests are retained with real current User/Canvas/hire/receipt fixtures instead of an unbound agent-only world. Manual records use no generic-execution namespace, oracle-success flag or graduation/contribution credit. No AgentJob, social-post tracker, table, migration or new runner was added.

POST /{canvas_id}/context/corrections/operations/{operation_id}/continue is authenticated, verifies current ownership and the original receipt first, continues only a never-dispatched reservation, and verifies the resulting child. It never mints another correction or model attempt. Dispatch uncertainty returns503/do_not_repeat; GET is read-only. A fresh OS process resumes the queued fallback; a second fresh process reconciles the same result with one dispatch marker and one child. This is controlled SQLite/process/API proof, not provider idempotency, multi-worker/PG qualification, actual model quality or a days-long soak.

Final focused correction/receipt/lesson gate:32passed on3.11 (56.85s) and3.14 (see retained final314 log). The two original failure-first cases are closed in this controlled gate; full shared-caller/affected comparisons and served Canvas UI remain open. Broader context receipts and other app goals remain open. No live model/provider/account, credential, spend, deployment or new48h wait was used.

## Real document-save consumer and combined-gate reconciliation

Four controls run the real mounted PUT, update_canvas_verified, existing CRUD and oracle, plus the actual correction callback/SQL. Identity, a preceding draft audit and WS/model leaves are controlled. Verified save teaches once and the same save replay does not teach again; an attached-presence audit with no content is not a fabricated draft; revocation after the save preserves the authorized save but refuses later learning; a superseding save is not adopted as the older callback's source. All4pass3.11 (19.45s). This adds the real save adapter boundary to the earlier service-level source-audit twin; it is not actual model quality or a served browser claim.

The first combined17-file gate reports179pass/3fail (184.24s): all three older derived-failure controls expected a raw RuntimeError from commit=True. Direct committed calls now intentionally enter the sealed writer's typed409 AGENT_TRANSACTION_ROLLED_BACK frame. Keep the original SQL rollback assertions and strengthen them with zero operation/audit records; paired commit=False preparation controls retain the original exception contract. All6paired controls pass (21.20s). No runtime policy was relaxed to satisfy them. The opt-in tests.canvas_no_model_gate plugin disables only the actual correction model leaf; controlled model tests override it explicitly. No oracle, authority, role, source or capability gate is disabled. A final combined185-control gate remains to run on the frozen successor.

## State original-operation counterexample

At6664e2a48, two real public controls fail in11.76s on3.11. A same-operation state replay overwrites a later peer winner, and matching requests leave zero AuditLog receipts. Packet `canvas_context_state_original_negative_20261130` preserves the probe and failures. The combined185 controlled gates pass both interpreters but do not certify this missing contract. Reuse the existing sealed decision frame for create/state/history/reset and internal binding; preserve ordinary API shapes and caller transaction ownership. No family acceptance.

## Context operation receipt intermediate repair

The existing sealed decision frame now handles state merges, context initialization, history append and reset. One original operation binds current actor, exact Context/Canvas source and linked hire authority material. Target changes and AuditLog commit together; same-operation replay checks the original result before touching state. Read-only GET recovery cannot create a target or receipt. Public state/create accept optional operation_id and preserve ordinary messages/context identity with additive verification data. Existing initial-state merging and boolean missing-context service behavior are retained. Direct context creation preparation and chat binding remain separate and unqualified for receipts.

The two supplied state failures now pass; initial authority selection31passed40.01s. Eight dedicated replay/material/rollback/lost-confirmation/readback/recovery controls pass22.28s. After adapting the internal state/history/reset/get-or-create callers, the combined receipt/current-authority/source-material selection passes46controls52.90s on3.11. No provider/model call is used; the final selections explicitly disable the actual correction-model leaf. More initialization/history/reset twins, dual-interpreter reproduction, caller regressions and served UI remain required. This is not family acceptance or a finished submission.

Seven added lifecycle controls pass on3.11 in21.94s: existing initialization merge+changed-original refusal; missing-context initialization original-only; history append once; reset preserves later peer; pending/flushed caller transactions survive history/reset/ensure refusal and can subsequently commit. These supplement the eight state receipt cases; dual-interpreter combined reproduction is next.

Frozen context-operation gate at3f48e0917:53passed62.25s on3.11 and53passed68.21s on3.14; eleven runtime/test hashes unchanged. Packet `canvas_context_operations_3f48e0917` retains source bindings, exact commands, full logs and terminal status. No new provider/browser/PG or whole-family claim.

## Chat binding original identity — in progress

One missing-API control fails at9566d4c85 in3.11s: bind_context does not accept an original operation identity. This is a TypeError-before-effect baseline, not an overwrite measurement. The intermediate repair wraps existing commit=False binding preparation in the sealed context decision frame. Exact durable conversation material and current owner policy join the result proof; replay cannot rebind a later context winner. Current request_id keys are scoped by authenticated user+Canvas and hashed, not session-wide or written in plaintext. Teaching and ordinary chat adapters pass the original request key; history derives its key from the actual execution identity available to the existing editor caller. Legacy no-key calls retain no-dedup behavior. Initial binder control plus11 existing authority twins pass12/12 on3.11 in42.88s; expanded tests remain in progress. No whole-family qualification.

## Cross-Canvas learning recall current authority

At7816452ee a real SQL matrix gives2fail/1pass in4.83s: inactive user and deleted source still return both episodic corrections and aggregate patterns. The original world/log/probe are preserved in `canvas_recall_authority_negative_20261130`. The repair shares one current reader for candidates and patterns: authoritative active User/personal scope, current destination authority, canonical active source, exact personal Context and currently scoped hire. Fresh sessions prevent a retained ORM User/context from shadowing durable revocation. Ranking and pattern extraction are unchanged.

The initial integration3fail/14pass was missing legacy fixture authority; the subsequent5fail/12pass was a fixture NOT NULL users.first_name error. Both intermediate logs are retained. The fixture now creates real active User, canonical Canvas creation audits and scoped registry rows; no runtime authority check was loosened. Final original recall/ranking/pattern selection17passed21.05s on3.11. Four added foreign/cached-authority controls are being finalized; broader and dual-runtime qualification remain open.

Original binding packet `canvas_binding_original_7816452ee` is pushed inb6ee151ec:35pass3.11/3.14,9source/2artifact Git bindings verified. The packet discloses its pre/post-freeze capture timing.

Recall checkpointf0854f07b:3.11 passes17+4 controls in separate runs21.05s/19.61s;3.14 passesall21 in25.66s, seven source hashes unchanged. Packet `canvas_recall_current_f0854f07b` retains these distinctions and original-negative linkage. Full-family affected comparison and served UI remain open.

## Direct creation original receipt

Direct create_context(commit=True) now uses a distinct sealed create decision rather than ensure semantics. Same original operation can recover one context/receipt; a different operation against an existing context refuses409STALE_CONTEXT without merging its initial state. commit=False remains caller-owned preparation with no receipt/commit. Object-return adapters bind the original context ID; a later object read/authority failure after a verified commit reports503COMMITTED_UNVERIFIED, never a pre-effect refusal.

The lifecycle/binding gate passes29controls58.40s on3.11 before the added post-commit object-read normalization. The new real-SQL edge test commits creation/audit, induces only the caller object's read failure, checks503 and recovers the original via public GET; its final teardown is being finalized. Dual-runtime/full-combined qualification remains required.

Direct creation final30passes46.90s on3.14 at709a47a71, seven runtime/test hashes unchanged.3.11prior29 and finalreadback1 are split and distinguished in packet `canvas_direct_create_709a47a71`; final combined cross-feature gates remain required.

Final combined22-file gate:233passed243.10s on3.11 at53ae5682a;233passed233.28s on3.14 at evidence-only successor1e75281e4. All39runtime/test Git blobs identical and unchanged during both runs. Packet `canvas_combined_233_53ae5682a` retains both logs/commands/statuses. Served Canvas attachment normal/lost/reload and affected-main comparison remain open; no whole-family/app acceptance.

## Served attachment reload counterexample

Atb684a6154 the ordinary Next Canvas campaign yields1passed/1failed in116.08s, all2834 tracked source hashes unchanged. Normal attach hasonePOST/receipt/presence/context and survives reload. Lost delivery after actualPOST200 retains recovery in the open modal; reload shows the committed hire but hides all Add-agent entry points, making the pending original unreachable. Screenshots and frozen afterward SQL prove the boundary. Packet `canvas_attachment_reload_negative_b684a6154` preserves normal and failed twins, source and provenance.

Intermediate UI repair discovers pending/corrupt original state independently of empty-agent CTAs, opens recovery once per authenticated viewer/Canvas, and preserves a manual recovery entry after closing. Existing current-view guards and original-only GET remain; no new POST/retraining/role grant.39focused UI tests and TypeScript pass; actual repaired served campaign remains required.

Served repaired source7fca2f95b passes normal1case24.41s and lost1case27.72s in separate fresh full-profile worlds;2834tracked hashes unchanged each. Exact original intent survives reload and clears only after receipt verification; onePOST/receipt/presence/context, no duplicate. Screenshots inspected and frozen after-run SQL checked.39UItests+tscclean; all39backend gate blobs unchanged from233dual-runtime source. Intermediate immediate-clear failure was test timing, resolved by bounded await on unchanged product and retained/disclosed. Packet `canvas_attachment_reload_verified_7fca2f95b` records controlled scope. Full affected-main comparison/review/CI and whole-app acceptance remain open.

## Affected legacy comparison and hosted draft

Draft PR1093 is open at292386ff4 while regression work continues. Main baseline is pinned748b3c09e8b6 in a separate clean backend-only sparse checkout. Both workers use21shared legacy files, clean synthetic test environment, unique scratch DBs and a process-local external transport guard; actual correction-model leaf is disabled, explicit test doubles remain. The original3.11 baseline is367passed/55failed; candidate before fixture alignment357passed/65failed, with exactly the same55plus10new IDs, no resolved baseline IDs and no source changes during either run. Full original logs/JUnit/IDs remain retained. These are isolated-selection counts, not whole-app or live-provider results.

All10new cases were stale positive fixtures/adapter expectations: orphan Canvas/User or missing durable conversations, obsolete two-write binder mocks, and effect mocks bypassing the new receipt writer. Updated only their test fixtures/assertions to seed real active member owners, canonical Canvas audits and owned conversations/hires, or assert the single atomic binder. Real SQL/receipt assertions replace mocked write success. The10targeted cases pass21.06s; no runtime scope/authority/role relaxation, skipped/deleted tests or broad grants. Full fixed-candidate comparison remains required.

Added the controlled Canvas contracts to the existing backend-core hosted lane with an isolated runner-temp DB and explicit no-model plugin, plus15existing helper transaction controls. The preservation test initially caught the unregistered step (3failed/718passed in96.93s). Registered the new step in existing additive ledger and layout, without changing the immutable before-parallel baseline or weakening contracts. All3previously failing preservation/negative controls now pass16.51s. Remaining matrix cases and helper15 passed in the prior run; the hosted gate will rerun its complete preservation contract.


## Fixed comparison and original-receipt refusal follow-up

At a30c7d5f2 the 21-file affected selection is 367 passed / 55 failed on both Python 3.11 and 3.14, exactly matching pinned main 748b3c09e failure identities, with no source changes during either candidate run. The original 357/65 candidate remains retained as negative evidence. These results precede the refusal metadata repair below and do not certify the newer runtime.

Root review reproduced two public-route counterexamples at a30c7d5f2: an attachment committed once, then its actor was deactivated or suspended. Repeating the original returned 403 with that original operation identity but effect=none and no do_not_repeat. A denied repeat cannot establish that its original never committed. The attachment/detachment response adapter now checks only the authenticated actor's exact receipt ID in a fresh session. An owned receipt or unavailable lookup preserves unknown/do_not_repeat; a confirmed absent owned receipt retains the initial no-effect refusal. HTTP authority denial remains intact; no target data, foreign receipt metadata, second cancellation/attachment, new audit or permission grant is introduced. Verified success responses return before this check.

Five added controls cover both authority changes, initial refusal without receipt, another actor's receipt, and unavailable receipt lookup. The 3.11 attachment/detachment/coordination run passed 48 controls before the final three controls were added; those final three passed separately (19.28s). Final combined 3.14 qualification is in progress. Original two-failure SQL worlds/log remain protected at /private/tmp/canvas-attachment-replay-authority-negative-20261130. Successful served UI evidence remains bound to 7fca2f95b; this newer denied-response branch has not been browser-replayed or accepted as whole-family/app completion.

Final refusal qualification: Python3.14 worker42613 terminal0, 51 passed71.30s. All5newcases included. Python3.11 split48+3 passed. Source-bound packet canvas_attachment_refusal_original_a30c7d5f2 retains baseline2negative/publicprobe +derived terminal summaries; rawlogs/worlds private protected. Affected a30both367/55 exactbaseline IDs packet canvas_affected_comparison_a30c7d5f2; newer refusalbranch not fullaffected-qualified yet.

Parallel coordination follow-up: retained probe at825319792 fails1in3.35s after dependency-granted role loss; two omitted db/actor wrapper arguments repaired. Join/leave twins plus neighborhood53pass65.29s3.11. Packet canvas_coordination_refusal_825319792; final3.14/exactheadCI required. Prior825 final3.11affected367/55 exactlybaseline,79.16s,no sourcechanges. APIreference andgoalmap updatedwith draft scope.


## Final review checklist (current draft)

| Requirement | Retained evidence and remaining boundary |
| --- | --- |
| Current principal and durable Canvas/Agent scope at write boundary | Controlled original authority/source/material peer winners and valid twins in the combined233 gate; no broader role grant or tenant requirement. |
| Primary correction and ordinary learning row together | Real SQL commit/rollback controls, with derived follow-through separately labelled. |
| Original receipts and truthful recovery | Combined context/correction/attachment/detachment gates; later authority-denial edge covered by53 attachment/detachment/coordination controls on each interpreter. |
| Caller-owned ORM work preserved | Pending and already-flushed caller controls plus helper transaction tests; helpers' default committed behavior retained. |
| Learning source truth | Manual namespace cannot invent an audited execution or generic graduation credit; original-only child proof and dispatch marker bind follow-through. Live learning transfer remains open. |
| User-visible attachment after normal/lost response and reload | Actual guarded Next full-profile campaigns at7fca2f95b; original lost-reload failure retained. Refusal-only successors preserve success paths; no claim of a new browser campaign. |
| Parallel consumers | Current-scope read/recall/training, load connectors, coordination join/remove/list and chat binder controls. Agent handoff/execution families are not certified by these presence controls. |
| Regression | Final15702100e equals pinned main367/55 on both interpreters; all55 failure identities match, no source drift or new failures. The original357/65 negative is retained. Baseline55 are not relabelled as whole-app success. |
| Hosted final-source gates | DraftPR1093 exacthead15702100e pending. Four older runs cancelled as superseded, never counted as current green. Controlled Canvas gate added to existing backend-core additive CI catalogue. |
| Production qualification | PostgreSQL/soak, concurrent workers, live model quality and whole-app completion remain unqualified. No deployment performed. |

Root review traced every `_canvas_attachment_response` caller: ordinary attach,
detach and both recovery handlers, plus coordination join/remove. All now pass
the authenticated subject and current session. The late parallel negative is
retained rather than hidden by the earlier53-scope count. Final53 on3.11 passes
65.29s and3.14 passes74.92s; the two new parallel controls are included in both.

Final source15702100e affected3.11 worker62820 completes367/55 in79.02s;3.14 worker15012 completes367/55 in74.50s. Both exactlymatch pinnedmain failureIDs with unchangedsource. Packet canvas_final_regression_15702100e publishes counts/IDs/sourceblobprefixes/workertransportguard and derived summaries; private rawlogs/JUnit/worlds retained. Final255-case hosted Canvas selection remains pending, not locally re-executed as an entire new dual-runtime gate.


## Hosted255 fixture compatibility follow-up

Exactheadd784ba583 hosted gate is254passed/1failed: subject-mismatch control
raises StopIteration while inspecting root routes, before its HTTP request. CI
FastAPI0.165 differs from local0.128.8/0.124.0; official [release notes](https://fastapi.tiangolo.com/release-notes/)
describe preserved included routers since0.137. This is retained as a failed
head, not waived or called transient. Product source is unchanged.

The test uses the configured Depends callable from inspect.signature and hides
root route metadata, preserving real HTTP403 plus zero effect/audit/notification
assertions. The failure reproduces locally under opaque metadata; fixed single
case and full12 coordination controls pass on both runtimes. [Packet](../../acceptance/evidence/canvas_ci_route_layout_d784ba583/README.md)
retains source/artifact bindings and exact scope. New-head full255 hosted gate
and final required checks remain pending. No dependency pins or authority rules
changed, no tests skipped/deleted and no browser replay needed for this fixture.
