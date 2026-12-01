# Canvas coordination: current authority and real outcomes

Status: measured baseline frozen; implementation and qualification open.
Branch: codex/canvas-coordination-current-authority-20261201, based on frozen
handoff candidate792b285cb (PR1095), itself dependent on PR1093. Existing idle
isolated worktree is reused to avoid another disk-heavy checkout. No previous
submission is edited. Original143 claims/18 goals remain; main web app first,
mobile last, single-tenant/personal use first-class.

## Measured boundary

[Baseline](../../acceptance/evidence/canvas_coordinate_baseline_792b285cb/README.md):
3failed/1validcontrol on both interpreters, five relevant functions AST-identical
current main4a4c9c22d. Foreign Canvas requests return200; coordinated_strategy
commits a strategy row before any Canvas authority check; current actor demotion
is ignored. Valid sequential returns initiated with zero AgentExecution rows.
Original SQL, API captures, raw logs and JUnit are protected. That valid control
is not evidence that useful specialist work happened.

## Full intended result

An authorized user can request coordinated work on their active Canvas, identify
or recruit suitable scoped specialists through existing mechanisms, and receive
actual attributed outputs or a truthful durable pending/failure/wait state.
Current role/source loss, foreign agents, stale plans and cancellation must not
create or dispatch new work. A plan/recruitment response is not a completed task.
Long-running work can preserve its original identity across restart and missing
information; this family must compose with existing TASK-WAIT/approval paths,
not invent a separate waiting engine or assume completion within one HTTP call.

## Engineering requirements

1. Trace all strategy/protocol/REST callers before edits. Reuse CanvasContextService
   current creator/co-editor policy and scoped Agent reader, the sealed decision
   frame, existing AgentJob/AgentExecution admission/worker, TaskOperationRecord,
   DelegationChain and FleetAdmiral/GenericAgent execution as applicable. Inspect
   their transaction/claim/recovery contracts before choosing the integration.
   Do not add a competing runner, table, permission engine or scheduler.
2. Resolve the authoritative current active User and effective personal scope;
   bind the same authenticated subject at the route and service. Claim current
   actor, exact Canvas source and all admitted Agent material before strategy,
   contribution, presence, job, receipt or provider effects. Entry tenant labels
   and the old hardcoded system initiator grant no authority.
3. Preserve supported strategy semantics while making their target vocabulary
   explicit: agent IDs and requested specialties cannot be silently interchanged.
   Scope diverse recruitment before selection; an empty/no-suitable roster is an
   explicit non-success. A disabled dynamic planner may use a supported execution
   path, but a placeholder initiated response cannot certify executed work.
4. Persist one original admitted task/roster/strategy/scope and receipt atomically
   using the established frame. Bind opaque task text and exact roster/basis.
   Preserve peer winners and pending/already-flushed caller work. Confirmed
   rollback has no effect; committed readback and genuinely lost confirmation
   remain distinct. Later denial must retain an owned original's uncertainty.
5. Execute admitted specialists through the existing canonical worker/governance,
   capability, configured-budget and BYOK path, with exact canonical execution
   identity and truthful terminal state. Never bypass approval, policy or maturity
   just to make a doubled worker run. Capture served provenance from actual dispatch.
6. Original replay/recovery cannot duplicate a plan, job, execution, paid attempt,
   notification or specialist effect. Use existing durable original-only admission
   and result joins; fail closed on uncertain in-flight work. Re-check current
   authority/source before dispatch; cancellation before dispatch gives zero calls.
   In-flight cancellation is not a physical-stop guarantee. Peer terminal outcomes
   cannot be overwritten or revived by cached success.
7. Return or expose actual attributed specialist work. Partial success lists missing
   work; all-failed/empty/budget/cancelled/wait outcomes are explicit non-success or
   pending, not a fleet win. Recovery may read durable results without executing.
   Preserve original request/response shapes where meaningful and add typed metadata.
8. Compare all affected existing tests to pinned main and the immediate parent.
   Include route/protocol/strategy/dynamic-router/fleet/job/approval consumers;
   retain failures and fix real regressions, never broaden roles or skip controls.
   Add an additive CI gate using existing catalogues; keep immutable coverage.

## Decisive evidence before completion

- Retained baseline failure-first cases plus valid owned/personal twins.
- Foreign target/Agent, actor/source changes between resolution and claim/dispatch,
  mismatched permission subject, exact roster/task material, stale/peer/terminal,
  rollback, committed-unverified and unknown-original cases.
- Real public API -> canonical durable admission -> actual shared worker path with
  controlled specialist transport -> attributed result/durable execution readback.
  Instrument that common path; no counter callback masquerading as execution.
- Duplicate request and lost response/reload/restart recover the same operation
  without another worker/provider attempt; cancellation cannot revive cached work.
- Partial/all-failed and approval/missing-information wait/resume integration.
- Both supported interpreter gates, affected baseline comparison, source/artifact
  integrity and exact-head hosted checks. No live model/provider/spend/send authority
  is granted by this work order; controlled proof is not model quality acceptance.
- API/reference/diagram and goal-map delivery update. A guard-only intermediate
  checkpoint does not close this family or the full app goal.

## Established practice and repository fit

[Temporal Activity guidance](https://docs.temporal.io/activity-definition) explains
why retryable effects need stable idempotency identities. [LangGraph replay
and fault tolerance](https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/fault-tolerance.mdx)
requires durable keys before effects and warns that retry policies can re-invoke
nodes. These support original admission before dispatch and truthful uncertainty;
they do not make Atom's side effects exactly once. Use Atom's existing durable
records and worker rather than adding either framework or a distributed guarantee.

## Explicit open boundaries

Actual live served-model quality, unbounded multi-day/general domain judgment,
PostgreSQL/multi-worker/soak and whole-app acceptance remain unqualified. No
commercial-provider call, credential action, spend, send, deployment or authority
broadening is included. The user-facing end state remains real useful coordinated
work, with governance and original recovery, not a smaller safety-only substitute.

## Intermediate resource-binding prototype (not coordination completion)

The existing admit_agent_run now accepts an internal-only resource guard. The Canvas adapter reuses current Canvas authority and claims exact physical roster program/scope material in the same transaction as the existing AgentJob and receipt. Job metadata stores keyed commitments; the receipt binds their digest. Existing receipt readback and _trusted_execution_context validate the current resource on dispatch/resume. Ordinary runs supply no guard and retain their existing contract. No second worker or permission policy is added.

Eleven real SQL/admission/trusted-context controls pass26.62s onPython3.11, including foreign Canvas/Agent, role/source/program changes, dirty/already-flushed caller preservation, peer program winner and tampered binding. This is a working-tree prototype, not dual-version/final qualification. Public coordinate route remains unchanged, the retained3-failure baseline is NOT closed, and actual canonical worker outcomes/strategy/wait integration remain required. Next: review last dispatch boundary, validate ordinary run/job callers, then wire original coordination admission and canonical work.

Last-boundary review retained2failed/1valid probes on8502bbad9 product bytes: Canvas change during readback still certified, and revocation after namespace capture reached one controlled GenericAgent transport. A final source re-read and the existing execute_agent_task worker prelude now reject both; the valid transport twin still calls once. Exact3pass5.20s and expanded14pass29.19s3.11. This instruments a controlled GenericAgent transport, not real-model quality or completed coordination. Ordinary run/job callers and3.14 remain to qualify. Original failed worlds/logs/SQL remain protected.

At5011bba28, existing ordinary run-admission/job-outcome full files pass17/17in26.24s3.11. Four selected real GenericAgent/HITL/job consumers additionally pass21.87s (same-job resume, duplicate answer, cancellation and second missing fact; _react_step reasoning controlled). [Packet](../../acceptance/evidence/canvas_run_resource_ordinary_5011bba28/README.md). No source drift. Current binding14cases3.11pass,3.14pending; public coordination remains unwired and original3failure baseline remains open.

Current intermediate binding14controls pass both interpreters:3.11atf17product29.19s;3.14ate95529.70s, every recorded source byte matchesf17. Existing ordinary17and selected realGenericAgentwait4pass3.11 separately. This is NOT completed coordination; the public route remains unwired, original3-failure baseline open. Next integrate original task/roster admission and actual canonical specialist outcomes, with scoped strategies, recovery and wait continuation; keep guard-only status explicit. Exact-source integrity, affected comparisons and hostedCI still required.

## Original task admission intermediate

Dependency integration0a5b38f01 preserves handoff/resource guards and output
recovery553/5ac. New internal canvas_coordination_execution admission stages one
existing TaskOperationRecord with original task/explicit requested vocabulary/
resolved roster/basis/deterministic child operation identities, plus a sealed
receipt in one transaction. No child or model dispatch occurs in this helper.
Twelve prototype SQL controls pass; the personal valid fixture correction is
separately measured. [Prototype evidence](../../acceptance/evidence/canvas_coordination_original_prototype_0a5b38f01/README.md).
Full corrected15,3.14, actual canonical worker outputs and durable wait continuation
are still required. Public coordinate is not wired and its original three
negatives remain open. This intermediate is not a substitute for actual work.

## Actual canonical child work intermediate

Internal execute_original_sequential now composes canonical admit_agent_run and
_dispatch_admitted_run/execute_agent_task, with deterministic original child IDs.
Two real GenericAgent/SQL controls pass on3.11: actual attributed short/long
outputs, complete first output reaching the second reasoning boundary, frozen
Canvas context and opaque task reaching both, and duplicate continuation/readback
with no second execution. [Evidence](../../acceptance/evidence/canvas_coordination_canonical_context_b67442341/README.md).
The retained first2 failures were a prototype Job-status vocabulary mismatch,
repaired using canonical success tokens. No generic status rule was relaxed.
Public route wiring, final parent outcome commitment, wait-completion triggers,
restart/refusal/partial/cancel matrices, recruitment/dynamic semantics, current
dual-version and affected/hosted qualification remain required. The original
three public negatives still apply; no family acceptance or PR is claimed.

## Reconciliation findings before public integration

Full original-admission/canonical-context17 pass on6e445ede2 (3.11). Further
review probes reproduce3failure/1validsealcontrol. Unknown child states and
relocated Job/Execution scope are now refused, with3targeted passing controls;
canonical child admission claims exact original parent and prior output material
inside its existing transaction. [Evidence](../../acceptance/evidence/canvas_coordination_reconciliation_6e445ede2/README.md).
Same-scope changed completed output remains OPEN: final parent result sealing
and first-writer reconciliation are the next required implementation, not an
accepted limitation. Public route is still unwired; automatic wait-completion
trigger, restart, strategy semantics, full current dual-version/affected/hosted
qualification and original3public negatives all remain required.

## Original final outcome repair candidate

The measured same-scope changed completed output negative now passes. Explicit
finalization uses one deterministic sealed completion receipt plus the original
TaskOperationRecord outcome/status in the existing transaction/frame, with exact
parent/child claims. GET never finalizes, verifies full report/private keyed row
commitments and current provenance, and refuses changed/missing original proof.
Twelve canonical completion/reconciliation controls pass on3.11, including
rollback/lost-confirmation recovery without another worker. [Evidence](../../acceptance/evidence/canvas_coordination_final_result_132988faf/README.md).
Current full gate and3.14 remain required. Partial/failure/cancel terminal sealing,
automatic wait triggers, public routes, strategy/restart/affected/hosted and
original three public negatives remain open; no family acceptance is claimed.

Latest bounded follow-through: full28 gate passed3.11 at584 and3.14 at runtime-identical90b9, evidence384277396. Four corrected partial/cancel terminal negatives fail at976; successor runtime now passes16 canonical controls3.11, preserving absence of execution rows and no repeat/descendant behavior. [Terminal evidence](../../acceptance/evidence/canvas_coordination_terminal_976c85ec8/README.md). New terminal3.14/current-scope races, wait triggers, public negative3 and broader delivery gates remain open.

Terminal extension follow-through: all16 canonical controls also pass3.14 at clean714d4abaf, no source drift. [Evidence](../../acceptance/evidence/canvas_coordination_terminal16_714d4abaf/README.md). Neither this nor earlier28 proves public strategy/wait wiring.

Information-wait join: corrected public answer negative proves the first original execution completes but the next specialist never starts. The existing resumer now validates original server-bound child/actor/root before advancing the same controller. Coordination + full ordinary Generic wait file31PASS3.11; expanded3 success/actor/source twins PASS (33 distinct combined). [Evidence](../../acceptance/evidence/canvas_coordination_wait_c5b8c8abb/README.md). New3.14/public/approval/restart/affected/hosted and failed-execution scope edges remain open.

Current wait extension also passes the complete33-control neighborhood on3.14 at clean7d09b0093, no drift. [Source-bound evidence](../../acceptance/evidence/canvas_coordination_wait33_7d09b0093/README.md). Both interpreter qualifications are bounded to controlled canonical/ordinary-wait consumers; remaining public/approval/restart/affected/hosted work remains open.

Failed-execution scope:3 peer-SQL negatives reproduce incorrect foreign agent/workspace/tenant outcome sealing at50d59c70e. Shared owned-child validation now checks execution scope for failure as well as success;36 canonical/ordinary-wait controls PASS3.11. [Evidence](../../acceptance/evidence/canvas_coordination_failed_scope_50d59c70e/README.md). New3.14 and same-agent/same-scope pre-finalization dispatch identity binding remain required, alongside public/approval/restart/affected/hosted gates.

The foreign failed-execution extension passes the full36-control canonical/ordinary-wait neighborhood on BOTH interpreters;3.14 cleanf45d3eeb7,81.26s/no drift. [Evidence](../../acceptance/evidence/canvas_coordination_failed_scope36_f45d3eeb7/README.md). Exact original dispatch identity (same-agent/same-scope pointer substitution), public strategy/route, approval/restart/affected/hosted remain open.

Same-scope pointer substitution reproduced at6b2fb2d81: later worker consumed peer output and parent sealed it. Original plan and sealed child resource binding now preallocate exact execution UUID; existing canonical dispatch/readback enforce it, and initial run-slot claim rejects a second caller even with the same UUID. Full40 canonical/ordinary-wait controls PASS3.11. [Evidence](../../acceptance/evidence/canvas_coordination_execution_identity_20fcef1cb/README.md). Existing-row collision, broader run-slot callers, new3.14/public/restart/hosted qualification remain required.

Planned-ID collision control:2 genuine peer-SQL negatives at86 reproduce overwrites before admission/before initial claim; the first ENOSPC attempt is separately retained. Read/admission/initial-claim checks now refuse existing planned rows without owning dispatch. Full42 canonical/ordinary-wait controls PASS3.11. [Evidence](../../acceptance/evidence/canvas_coordination_execution_collision_86bdb3003/README.md). Broad run-slot consumers and3.14 still required; public strategy/restart/approval/shared-alias execution remains unqualified.

Clean700327b84 follow-through:42 canonical/ordinary-wait controls PASS3.14 (same42 PASS3.11);65 unchanged direct/public run-slot consumer controls PASS3.11. [Evidence](../../acceptance/evidence/canvas_coordination_execution_current42_700327b84/README.md). Broad3.14, shared-alias actual execution, owned-source transitions and full public strategy/approval/restart/affected/hosted qualification remain open.

Broader consumer follow-through:65 unchanged initial-claim/outcome/tier/resource controls also PASS3.14 at cleand74, no drift. Normalmerge2aec integrates accepted main1b533188a (PR1096 exact17green a7 tree); all17 captured runtime/test paths unchanged. Raw proof appended to current42 evidence packet. Public strategy/same principal, approval root trigger, never-started recovery, actual shared aliases/owned-source transitions, restart/affected/hosted remain open.


## December 1 successor checkpoint and next work

Current runtime successor `3efec3a99` separates authenticated frozen scope reads
from current raw agent scope authority, and invokes the fresh verifier before
reasoning. Preflight refusal uses the original finalizer and suppresses only its
external bridge. The retained 1ca negative is 2 failed/1 valid; repaired boundary
is 3 passed on both interpreters. CI/test checkpoint `e38d88c89` completes all 22
matrix controls on each interpreter in bounded batches; root independently
verified 27 source hashes and 73 artifacts at remote head `61a8323fb`.
Shared65-callers qualification and central visibility mutation contracts remain
next; the actual full-order hosted gate remains necessary. No dynamic-planning,
whole-family or whole-app acceptance is claimed. Preserve historical source-bound
20-control results and every negative world below.

Shared-governance dependency successor `4b38f0915` now passes the 20-control
matrix on Python 3.11 and 3.14 in small batches. Evidence `a681542b1` verifies
26 source files and 85 artifacts against Git. This includes original autonomous
work, matching stored-tier corruption refusal and actual served MCP invocation.
The shared visibility/admission/decision-callers gates must still qualify
before submission. Empty/default shared aliases reuse the existing reader rule;
all decision callers of the central visibility helper require regression review.
New effective/raw scope and tier authority are bound in the original keyed job/
receipt result; running remains an execution latch, not a maturity downgrade.
Keep all original negative worlds, including the unroutable synthetic tool
fixture correction. Neither earlier 11/49 controls nor legacy 162 controls are
silently inherited onto this changed candidate. Dynamic planning remains open.
Its controlled actual-service diagnostic now confirms a missing required
`response_model` argument is swallowed into empty descriptors. Preserve this
negative; fix it inside governed canonical planning, not by enabling bare calls.

Source `7037b3476` adds the final linked-strategy readback fence. Its 15 strategy
controls pass on both Python versions; original negative SQL worlds, exact
contribution/status race captures and fixture corrections remain retained.
Source `978e25945` separately completed the model-free 162-control general batch
on each interpreter. Do not relabel those historical results as new-source gates.
No full-family acceptance or app-goal closure is granted.

Successor: fallback product `0e614e3ba` and tests `52e58898c` pass the combined
49-control selection on both interpreters; evidence is pushed at `a24604674`.
Flag-off work and flag-change replay now use the original canonical children,
with truthful sequential fallback metadata. Enabled planner execution is open.

Before enabling planning, repair the reproduced shared admitted-action maturity
boundary: `admitted_action_maturity_negative_a24604674` records an autonomous
runner with effective autonomous tier whose actual governance consumer reads
`running` and refuses plan. Student remains refused. Preserve the running latch,
current demotion/revocation, current actor/scope/receipt and all independent
budget/never-autonomous/tool gates; no request/context string may grant a tier.
Qualify ordinary admitted runs, waits/resumption and all shared consumers before
using any repair to authorize dynamic planning. The probe controls reasoning
transport and budget only; it does not prove an actual tool dispatch.

Next: qualify dynamic requests with the flag off and on through canonical
current-authority/budgeted work; preserve actual topology semantics and truthful
fallback attribution. The current private dynamic implementation still has an
bare enabled planner path. The initiated-only fallback was repaired above.
Then complete action-approval
triggers, never-started recovery and the remaining restart/affected/CI gates.

Run prepared decisive runtime probes before expensive broad regression. Once a
bounded model-free worker starts, freeze its tested source and branch index until
it is terminal. It may publish source-verified evidence and reclaim only proven
inactive passing scratch copies. It must stop on failure, source drift or low
space; it never merges, deploys, calls models or grants acceptance. Preserve all
original negative worlds. Reuse existing engines, roles and single-tenant scope.
