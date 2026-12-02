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
