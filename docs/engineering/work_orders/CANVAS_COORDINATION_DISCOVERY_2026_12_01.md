# Original canvas task discovery across fresh authenticated contexts

## Goal and measured trigger

Long-running work must remain findable beyond one tab. The [retained negative](../../acceptance/evidence/canvas_coordination_fresh_tab_negative_589a2fe76/README.md) at589a2fe76 proves one real canonical waiting group still exists and is readable, while a fresh authenticated canvas shows only a new-task form. Existing operation GET/continue routes require a known operation id; the current browser locator lives in sessionStorage. The ordinary audit list only admits agent_action/llm_call events, not canvas coordination admission receipts. No existing coordinator-list route was found.

## Existing mechanisms and design

Reuse TaskOperationRecord, sealed AuditLog receipts, CanvasContextService current owner/coeditor scope, current User resolution, core.sql_json.json_field_equals and authoritative original operation GET. No new table, runner, parallel credential engine or read-side mutation. Discovery is owner-only even for supervisors, bounded and paged; list status never authorizes dispatch. A union of scoped original-owner audit candidates and owner-plan record candidates detects a missing counterpart. A valid sealed owner/canvas/raw-scope receipt is mandatory before returning an operation id. Incomplete/invalid ownership proof yields only a generic reconciliation indicator, no private id/task/roster. Healthy originals stay accessible beside uncertainty; ambiguity must not silently become empty success or permit a replacement copy.

The browser must use a fresh authoritative GET on an explicit selection, validate identity/report, then retain only actor/canvas/operation/roster after its current identity/epoch check. Multiple originals remain a user choice. Existing cached unknown-operation recovery has priority; stale account/canvas responses cannot write a recovered intent. Pending discovery or unresolved original work blocks accidental new-task submission. Additive expected-user checking on the selected GET prevents a changed session being cached under an old UI identity. Existing execution/admission authority is unchanged.

## Research and constraints

[Temporal Visibility](https://docs.temporal.io/visibility) separates listing/filtering from authoritative per-execution status and cautions against using visibility to coordinate work. [Durable Functions external events](https://learn.microsoft.com/en-us/azure/azure-functions/durable/durable-functions-external-events) ties resumptions to durable instances and deduplicated event identity. Atom will reuse its own SQL/receipt controller, not install either engine. The Flash design critique usefully preserves healthy navigation beside an opaque integrity gap; its pseudocode uses incorrect field/function shapes and is not copied as implementation.

## Verification required

Current actor and exact tenant/workspace/canvas scope, same-scope foreign owner refusal, personal/null scope, missing receipt/record and changed material, stale current authority, bounded page order, no writes/model calls, and dirty caller edit preservation. UI must discover/open the original waiting task in a fresh context with no POST/new job; cached-original, uncertain response, account switch and existing216 shared frontend controls remain preserved. Keep both pre-boundary setup failures and the actual recovery negative intact. No full-goal closure, real-time multi-day soak, live-provider quality, PostgreSQL/multiworker or deployment claim. Full143claims/18goals remain active.

## Delivered controlled checkpoint

Source `b7c6b33ccdfc`: backend 42 passed on Python 3.11 /39 on 3.14; frontend 240 passed and typecheck exit0. Fresh authenticated browser without an intent discovers and explicitly opens the original question, reloads while waiting, answers it, and reloads the completed two-agent result. One group/two jobs/two executions; first worker resumes, second runs once; zero browser coordinate POST. Packet: `docs/acceptance/evidence/canvas_coordination_discovery_b7c6b33cc/`. Previous socket setup refusal and partial reload timeout remain retained and disclosed. This completes only the controlled sequential recovery boundary, not the full app goal.
