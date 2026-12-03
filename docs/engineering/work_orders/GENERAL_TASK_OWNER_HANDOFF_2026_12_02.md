# General task owner handoff — prepared source-trace work order

Status: prepared, not a reproduced runtime failure or accepted implementation. Initial trace a081f7affd34; work order carried on main2d16f56c166b after accepted guided original-task PR1124. Preserved draft1035 at7361a156cb2b. Do not start another overlapping task engine or import the old draft wholesale.

## Intended outcome
An ordinary user can identify the person who can supply a required fact or decision. The original task waits durably, the intended authorized person can find and answer the exact question, and that relevant answer resumes only the affected work once. Preserve completed obligations and deadlines. This is domain-independent. An arbitrary party label, missing fact, or answer never grants effect authority or proves final business completion.

## Existing mechanisms to inspect at the integrated source
- core/task_lifecycle.py: _normalize_question, _normalize_gap_waiting, open_unresolved_questions, next_unfinished_work; owner business decisions and structured party/correlation waiting material already exist.
- core/information_wait.py: request_information_wait and existing HITL answer/resume/ownership recovery for admitted AgentJob runs. Do not confuse AgentJob identities with GoalRun task identities.
- core/notification_service.py: existing in-app Notification rows and workspace supervisor selection; optional SMTP is opt-in and outside this controlled work order.
- api/assignment_routes.py: existing source/answer settlement and ordinary task current-authority controls.
- Accepted guided original-task PR1124 and pending employee/initial-information PR1128/1129: preserve their receipts/CAS/cancellation. Resolve actual current heads and final integration evidence before implementing; do not rebase evidence claims onto untested source.

## First decisive controlled probe
After dependency integration, inspect the actual ordinary UI/API owner/recipient input and inbox consumer, then capture a synthetic two-user same-workspace task question end-to-end. Record actual request/response/SQL row and the intended user's queue. If no supported input exists, record that product boundary instead of inventing a successful route. Do not assert a bug solely from this static search.

## Required twins if a repair is reproduced
- Intended active recipient: question/notification/task identity agree; no duplicate question or notification on replay.
- Foreign workspace or inactive/reassigned recipient: refused before effect; no peer task/notification changed.
- An unrelated answer cannot settle or wake this question. Relevant authorized answer settles exact current material once and preserves other missing facts.
- Recipient/scope/question changes between read and commit: peer wins; no stale notification or effect.
- Process stop and restart: same task/question remains; no model polling, no replayed completed work.
- Cancellation or deadline before answer: no revival or dispatch; preserve the answer receipt and truthful terminal result as existing contracts require.
- Notification uncertainty: do not claim successful delivery or repeat an external send; use existing durable mechanisms, not a second outbox/engine without separate design review.

## Qualification limits
Synthetic public API/in-app routing only. No live provider/model/mail/send, vendor communication, account/credential action, settlement, deployment or new schema permission. Any external transport claim needs its own authority and source-bound evidence. Heavy probes run hosted, not on the laptop. Preserve all143 claims/18 goals and app_complete:false.

## Coordination and original scope

This work order serves the existing durable-employee, information-wait and human-review goals. It adds no new original claim or completion score. Read [the canonical goals index](../APP_GOALS_INDEX.json), [current goal map](../CURRENT_GOAL_MAP_2026_11_17.md), and [completion handoff](../APP_COMPLETION_HANDOFF_2026_12_02.md) first. Historical pending statements are dated observations; reconcile actual remote state. Keep the older stock draft preserved until its unique intent has been accounted for.

## Established practice research — December3 preparation

[Temporal message passing](https://docs.temporal.io/encyclopedia/workflow-message-passing) distinguishes read-only queries, asynchronous signals and tracked updates. A sender needing an acceptance/result receipt must not interpret asynchronous transport submission as completed work. Its [handler guidance](https://docs.temporal.io/handling-messages) calls out interleaving, idempotency and message-handler interaction with workflow state.

[Microsoft durable external events](https://learn.microsoft.com/en-us/azure/durable-task/common/durable-task-external-events) describes waiting without keeping a worker active, correlation to a specific instance/event, duplicate delivery, and durable timeouts. These are reference patterns, not dependencies or evidence that Atom implements their guarantees.

**Repo decision:** reuse existing task/question identities, idle ledger, information-wait settlement, notifications and guarded transitions. Do not add Temporal/Azure, another workflow engine, an outbound transport or a second inbox/outbox merely to resemble those references. Map the established concepts to actual fields/routes after1128/1129 integrate. If a necessary delivery/receipt primitive is absent, freeze that measured gap and design-review the smallest addition before claiming it exists.

### Keep delivery routing separate from effect authority

An intended recipient is a real, explicitly resolved person/contact, not a model-written party label. Bind actual identity and current scope for delivery; unresolved or ambiguous recipients remain missing information. The first synthetic probe must record what the ordinary UI/API actually supports, including a missing input/inbox boundary.

Do not silently turn recipient selection into exclusive permission to answer: current authorized workspace collaboration may intentionally allow another current member to supply evidence. Preserve that policy unless an explicit supported requirement justifies a separately reviewed restriction. Routing to a person never grants that person execution, approval or spend authority. An answer is input evidence, not teaching or permission for the downstream effect.

### Generic event contract to map, not a new API schema

- Correlate accepted input to the original task/job, exact unresolved question/wait, current subject material and scope. Use an existing stable receipt/event identity for replay; do not deduplicate merely by answer text or a mutable party label.
- Verify actor or transport identity through existing trusted mechanisms. Sender/recipient IDs supplied inside an untrusted payload cannot authorize themselves. No external transport is exercised by this work order.
- Concurrent relevant answers compete through the existing guarded settlement; a winner remains preserved. An unrelated fact, stale source, changed question or cancelled/deadline-expired task cannot wake work.
- A delivery acknowledgment, input acceptance, task resumption and verified final business result are separate observations. Preserve uncertainty and original operation identity; do not repeat an uncertain external send.
- Preserve completed obligations and other unanswered facts; resume only unfinished eligible work. Waiting for days must not consume the active-work budget or require model polling.
- Check early arrival at two points. If the question is durable but its notification has not yet appeared, test whether a relevant authorized answer settles that exact question once. If the question has not been created, require either a typed refusal or a proven retained-input mechanism. Record inbox delivery, answer acceptance, resumption and the business result separately.

### Additional decisive twins after dependency acceptance

Capture recipient A finding the exact question and authorized colleague B supplying it under the actual collaboration policy; record the real actor and the original question/task identity. Include ambiguous recipient, inactive/reassigned recipient before claim, unrelated event, concurrent answers, early arrival, deadline/cancel before settlement, and restart after accepted input but before unfinished work resumes. Preserve all old negative records and the protected actual48hour clock. Synthetic process/transport doubles do not qualify a live vendor/provider, long-duration competence or final quote/business quality.

This research changes the prepared work order only. No runtime implementation, schema, API, live send/provider action, new original claim or acceptance is added.


## Integrated-source neighborhood trace — December3

Read-only trace at actual1129 source364e234b2a11 (focused/frontend/browser/affected execution passed; final required gates/acceptance still pending). These are source observations, not a reproduced delivery failure or permission to bypass the dependency gate.

- `core/goals/goal_run_service.py::set_wait` already schedules a waiting event after its durable wait update. `core/goals/goal_run_notifications.py::notify_run_event` resolves the recipient to the run's `created_by`, uses the existing `NotificationService.send_notification`, and points to `/goal-runs/{id}`. Its asynchronous best-effort scheduling is not an atomic question-delivery receipt. Creator notification is not the same claim as notifying another intended information supplier. Trace whether each assignment question path actually enters set_wait before inferring delivery.
- `core/task_lifecycle.py::_normalize_question` retains structured inputs/resolver/question identity. `_normalize_gap_waiting` retains party/correlation/deadline and waiting_for_person/waiting_for_external states, but a party string alone is not an authenticated User binding. Do not convert arbitrary resolver/party strings into permission or an assumed delivered notification.
- `components/assignments/AssignmentPanel.tsx` labels its existing recipient field “Prepare a send approval for this recipient”; it serializes `outbound.to`. Its correlated wait uses a display party “external responder”. Neither is an observed ordinary UI control for selecting an in-app question recipient. Preserve the outbound approval contract rather than reusing that field with incompatible meaning.
- `api/notifications_routes.py::list_notifications` consumes existing Notification rows for the current user's id. `api/assignment_routes.py::_scoped_run` scopes by workspace/tenant; response settlement records the actual current responder. Thus the probe must distinguish finding a routed question in one's inbox from an authorized collaborator supplying evidence on a shared task. Do not narrow collaboration merely to satisfy recipient routing.
- `NotificationService.send_workflow_notification` already provides a stricter existing in-app boundary with stable operation identity, proven scope/material and readback, without external email fan-out. Inspect its caller transaction/authority fences before deciding whether it can be reused; do not add a parallel notification engine or assume the generic best-effort method supplies those guarantees.

### Probe fixture and evidence corrections

Reuse the actual assignment and notifications routers with two active same-workspace synthetic users plus a foreign/inactive negative. The established assignment route fixture already has lead/member/foreign users, but only mounts the assignment router. Mount the notifications router too and bind its real DB dependency to the same scratch factory. A fixture's `get_db_session` override alone does not redirect notification persistence: `NotificationService` imports `core.database.SessionLocal`. Explicitly bind that name to the same scratch factory before testing delivery, so a missing row cannot be misdiagnosed from writing to a different test DB. Keep synthetic users' email preference disabled and instrument external send at the existing boundary. This is a qualification fixture constraint, not a proposed production change.

Record the actual public payload accepted by the existing schema, the normalized current question, the actual Notification rows and both users' public queues. If recipient-specific input is absent, record that unsupported boundary; do not fabricate a route or manually insert a success notification. Existing creator fan-out must be captured rather than globally mocked away. Repeated observations and acknowledged source intake are not proof of final business completion. The next runtime probe remains gated on dependency acceptance; no new browser/model/world campaign was executed for this source trace.

### Successor verification before recipient routing

[Hosted run 47094731377](https://github.com/rush86999/atom/actions/runs/47094731377) verified commit `f64240840d28c674bf0c32a0f6baf20232e3c744` on PR #1129. The browser job passed its single controlled Next.js and API journey. The public API job passed 34 tests and retained both process-restart controls. The browser capture shows one launch receipt, one task, resumption of that task after a source answer, and recovery after reload. It records zero outbound calls and leaves the business result unverified. The restart controls retain the same task and question without adding work at startup. The affected regression and the required merge checks remain pending at this observation.

On that source, `EmployeeObjectiveStart` and `AssignmentStart` declare no dedicated question-recipient field. The employee clarification path records a question and enters the existing executor. The separate goal-run wait path can notify the supervisor. In the runtime probe, observe both authenticated inboxes and the exact stored question before supplying an answer. Record whether any supported public input actually binds a recipient. Scope the result to the UI and API paths exercised, then use the same task and question identifiers to verify answer settlement and continuation.

The browser and API artifacts are `15714036411` and `15713534182`. Their controlled evidence covers source arrival and recovery. Recipient delivery, external transport, and the final business result require their own evidence.

### Reproduced recipient gap

The [hosted inbox baseline](https://github.com/rush86999/atom/actions/runs/47104249096) ran diagnostic commit `ce8a93fd5` on unchanged runtime `f64240840`. Artifact `15720060862` contains one passing observation test. The ordinary employee launch persisted one question with an empty resolver when the requested same-workspace member appeared in task context. The creator, member, and other-workspace user each had an empty public inbox. There were zero notification rows and zero outbound calls. A passing observation confirms the gap on this launch path.

The task lifecycle already commits question transitions through its scoped compare-and-swap. The in-app workflow notification service validates the recipient at insertion, deduplicates by operation ID, and reads back its committed row. Its public service method commits independently. Build the recipient feature around durable recipient binding on the exact question and either a shared commit seam or a recoverable handoff with explicit pending and delivered states. Test the gap between commits if the latter is used. An inbox entry must point at the exact current question, and reading it confers no additional answer or dispatch authority.
