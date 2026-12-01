# API reference

This page documents bounded Skill Builder and Canvas contracts below. It is not a
complete API inventory. The current running application's OpenAPI schema, when
API documentation is enabled, describes its registered routes; source remains
in [backend/api](../../backend/api). Other app goals and unqualified boundaries
are tracked in the [current goal map](../engineering/CURRENT_GOAL_MAP_2026_11_17.md).

## Skill Builder packages

These operator routes use the existing workspace-admin-and-above guard. The
current active User row and effective personal/account scope are authoritative;
request fields cannot grant access. The web creation page is available in the
existing **full** profile. The core profile continues to show Governance as
deferred. Creating a package stores instructions and scripts for later authorized
use; it does not execute those scripts or certify their safety or model quality.

| Method and path | Behavior |
| --- | --- |
| `POST /api/admin/skills?operation_id=…` | Publish a new package once under the original operation. |
| `GET /api/admin/skills` | List the current operator's scoped published packages. |
| `GET /api/admin/skills/operations/{operation_id}` | Inspect the original creation without writing or publishing. |
| `POST /api/admin/skills/operations/{operation_id}/reconcile` | Finalize only the original pending receipt when its signed publication can still be proved. |
| `DELETE /api/admin/skills/{skill_id}?operation_id=…` | Use the existing verified package-retirement contract. |

Both slash forms of the collection route reach the same handlers. The browser
uses the slashless creation URL to avoid an automatic POST redirect. Authentication
uses the existing application session/credential transport; no package-specific
credential or permission engine is introduced.

The create body contains `name`, `description`, `instructions`, `capabilities`
and `scripts` (a filename-to-source mapping). Optional `expected_actor_id` refuses
a viewer mismatch; it grants no authority. The original-operation routes accept
the same optional viewer check as a query parameter. Scripts retain their exact
UTF-8 bytes, including line endings. Filenames, normalized package names and
reserved internal publication material are validated before publication.

## Confirmation and recovery

Retain one operation identity before sending a creation. The web page retains
only the actor, original operation and requested name in session storage, not
scripts, instructions or credentials. A successful HTTP status alone is not proof.
Creation success binds the actor, requested name, operation and audit identity in
the response data and metadata, with verification status `verified` or
`already_applied` and effect `committed`.

A correlated pre-effect refusal reports effect `none`. A lost confirmation remains
unknown; an observed publication with unverified readback remains
`committed_unverified`. Neither state authorizes another publication. After a
reload, **Check original creation** inspects that same operation and can settle
its receipt without resending source. A missing receipt is unknown, not evidence
that nothing happened. Changed authority, changed/deleted package material or a
copied replacement generation cannot certify the original creation.

The SQL intent and filesystem publication are separate durability boundaries.
There is no cross-store atomicity claim. The implementation uses the existing
AuditLog, builder and package lifecycle service; it adds no table or migration.
Local evidence covers isolated SQLite/files and controlled identity/static scan.
PostgreSQL, multi-worker/soak, live model quality and arbitrary filesystem support
require their own qualification.

Implementation: [routes](../../backend/api/admin/skill_routes.py),
[lifecycle service](../../backend/core/skill_package_delete_service.py),
[builder](../../backend/core/skill_builder_service.py), and
[work order](../engineering/work_orders/SKILL_PACKAGE_CREATE_CURRENT_AUTHORITY_2026_11_30.md).


## Canvas handoff decisions (merged PR1095)

The [handoff work order](../engineering/work_orders/CANVAS_HANDOFF_CURRENT_AUTHORITY_2026_12_01.md)
records the bounded successor layered on PR1093. PR1095 merged as505dc9e75
with the exact reviewed tree after17 head checks passed. Controlled dual-version
qualification is retained there; post-merge main CI is independent. These routes
record coordination intent and supplied results;
they do not execute specialists or prove their work correct.

| Method and path | Current contract |
| --- | --- |
| `POST /api/agent-coordination/canvas/{canvas_id}/handoffs` | Require current `AGENT_RUN`, owned active Canvas and both scoped Agents; create one pending handoff and sealed receipt. |
| `POST /api/agent-coordination/handoffs/{handoff_id}/accept` | Claim exact pending material and receiving Agent; set accepted once. |
| `POST /api/agent-coordination/handoffs/{handoff_id}/reject` | Claim exact pending material and receiving Agent; set rejected once. |
| `POST /api/agent-coordination/handoffs/{handoff_id}/complete` | Claim exact accepted material; validate the declared output schema before storing the supplied result. |
| `GET /api/agent-coordination/handoffs/operations/{kind}/{operation_id}` | Recover only the original sealed operation under current authority and source checks; no fresh receiving-Agent input or repeated mutation. |
| `GET /api/agent-coordination/canvas/{canvas_id}/handoffs` | Require current `AGENT_VIEW` and Canvas access; return only scoped rows and scoped Agent identities. |

Optional mutation `operation_id` retains the original across retries. REST and
WebSocket creation use the authenticated principal; caller tenant labels grant no
authority. Direct transitions require explicit trusted `user_id`. Personal scope
works without requiring a tenant provisioning step. Exact nullable context,
schemas, result and lifecycle material participate in the target claim. A later
role/source change cannot be certified by an earlier dependency grant.

```mermaid
flowchart LR
  P[Authenticated principal] --> G[Current User, Canvas and both Agent claims]
  G --> C[Exact handoff state CAS]
  C --> T[Target and sealed AuditLog commit together]
  T --> V[Fresh result and authority verification]
  V --> N[Best effort notification, original winner only]
  R[GET original operation] --> V
```

Original replay neither changes a later peer winner nor sends another
notification. Confirmed rollback is no-effect; committed readback failure and lost
confirmation stay distinct, with the retained original and `do_not_repeat`.
An owned original remains uncertain after later authority denial. Missing schema
validation refuses declared-schema writes rather than accepting a keys-only
fallback. Notification delivery, agent execution, model quality, PostgreSQL,
multi-worker and long-running task completion are separate claims.

## Canvas context and attached agents (merged PR1093)

This bounded contract merged asde1a7514e, tree-identical to reviewedc5c501fb9
after17 exact-head checks passed. Separate post-merge CI is independent. It does
not certify all Canvas routes or model quality. Current active
User authority, the existing Canvas creator/co-editor policy and scoped Agent
registry determine access. Request scope labels and `expected_actor_id` grant no
authority. Personal/single-tenant compatibility is preserved.

| Method and path | Bounded behavior |
| --- | --- |
| `POST /api/canvas/{canvas_id}/context` | Ensure an owned context, optional scoped agent and initial state under one original operation. |
| `GET /api/canvas/{canvas_id}/context` | Read the current authorized context. |
| `PUT /api/canvas/{canvas_id}/context/state` | Merge a nonempty `state_update` under exact-prior claims and a receipt. |
| `GET /api/canvas/{canvas_id}/context/operations/{kind}/{operation_id}` | Inspect the original context operation without repeating its mutation. |
| `POST /api/canvas/{canvas_id}/context/correction` | Record the manual correction and its primary SQL learning row atomically. |
| `GET /api/canvas/{canvas_id}/context/corrections/operations/{operation_id}` | Inspect the original correction and separate follow-through status. |
| `POST /api/canvas/{canvas_id}/context/corrections/operations/{operation_id}/continue` | Continue only the admitted original follow-through; a claimed model dispatch is never automatically repeated. |
| `POST /api/canvas/{canvas_id}/agents` | Attach a scoped hire, presence, context binding, Canvas audit and sealed receipt in one SQL transaction. |
| `DELETE /api/canvas/{canvas_id}/agents/{agent_id}` | Detach the exact prior presence and matching context binding with an original receipt. |
| `GET /api/canvas/{canvas_id}/agents/operations/{operation_id}` | Inspect the original attachment. |
| `GET /api/canvas/{canvas_id}/agents/detach-operations/{operation_id}` | Inspect the original detachment. |

Writes accept an optional `operation_id`; recovery requires the retained original
identity. The attachment body also accepts `agent_id`, `role` and optional
`expected_actor_id`. Its recovery accepts the optional actor and requested-role
checks. The coordination join/remove routes delegate to the same decision writer
and additionally retain their existing `AGENT_RUN` permission boundary.

Verified results include original identity and verification metadata; a repeated
matching original is `already_applied`. Confirmed pre-effect refusal or rollback
reports `effect=none`. Lost confirmation is unknown with `do_not_repeat`;
committed but unverifiable readback remains committed-unverified. A later
authority denial is still a denial: if an owned original receipt exists, or its
lookup is unavailable, it cannot prove that the original had no effect. Retain
the original and recover it after authority is restored rather than issuing a
new operation. No foreign receipt metadata is returned.

Primary correction SQL completion is not proof that a model learned. Follow-through
uses the existing operation ledger and separate sealed child proof; its pending,
unverified or completed outcome stays distinct. Manual lessons do not fabricate
an audited agent execution or generic graduation credit. Notifications are best
effort after verified commit. Controlled SQL and full-profile attachment/reload
observations are recorded in the [work order](../engineering/work_orders/CANVAS_CONTEXT_WRITE_CURRENT_AUTHORITY_2026_11_30.md);
live learning transfer, PostgreSQL/multi-worker behavior and whole-app acceptance
remain open.


The primary SQL decision and model-derived follow-through have different proof
boundaries. This diagram describes the candidate contract above:

```mermaid
flowchart LR
  R[Authenticated request and original operation] --> A[Current User and Canvas or Agent scope]
  A --> C[Claim exact authority, source and prior material]
  C --> T[SQL target, audit and sealed original receipt]
  T --> V[Fresh result readback]
  V --> S[Verified or already applied]
  T --> U[Unavailable confirmation: retain original]
  T --> F[Correction follow-through reservation]
  F --> D[Original dispatch admission and marker]
  D --> M[Separate model transport]
  M --> J[Journal and sealed child proof]
```

A failed readback is not a safe instruction to repeat the write or model call.
The child proof records an original derived outcome; it does not itself establish
learning quality, agent graduation or unrestricted autonomy.


## Original coordinated execution (internal candidate)

The [controller](../../backend/core/canvas_coordination_execution.py) composes the
existing canonical AgentJob/GenericAgent dispatcher, TaskOperationRecord and
sealed AuditLog frame. It is **not yet wired** to the public
`POST /api/agent-coordination/canvas/{canvas_id}/coordinate` route. Strategy and
public-route qualification remain open in the
[work order](../engineering/work_orders/CANVAS_COORDINATION_EXECUTION_CURRENT_AUTHORITY_2026_12_01.md).
A plan or recruitment response does not certify completed specialist work.

For a server-bound coordinated child only, the existing
`POST /api/agents/{agent_id}/jobs/{job_id}/answer` resumer now validates its original
actor/root/plan/job/execution and advances the same controller after the same
execution settles. Its ordinary response is preserved; bound jobs add
`data.coordination` with the original coordination verification and outcome. A
missing fact remains a durable wait; no model polling is added. A repeated answer
does not repeat completed work. Changed actor/source blocks descendants while
retaining committed-or-unknown uncertainty. Pure recovery reads never execute.

```mermaid
flowchart LR
  P[Original sealed plan: internal candidate] --> J[Canonical job and execution]
  J --> W[Durable missing-information wait]
  W --> A[Existing authorized answer and same-execution resume]
  A --> V[Revalidate original root and child identity]
  V --> N[Next original canonical child]
  N --> J
  J -->|Terminal roster outcome| F[Original sealed final outcome]
  J -->|Completed child with remaining work| V
  R[Read original result] --> C[Verify stored outcome only]
```

The controlled canonical/ordinary-wait neighborhood passes42 controls on each
interpreter. It covers attributed complete outputs, original outcome sealing,
partial/failure/cancel, answer continuation, authority/source loss and foreign
failed-execution scope, frozen original execution identity, occupied-ID refusal
and competing-dispatch ownership. New coordinated children use an execution UUID
from their original sealed plan and sealed child resource binding; ordinary runs
retain random UUIDs. Unstarted legacy plans without that frozen identity remain
readable but cannot receive new execution IDs or dispatch. Reasoning is doubled.
The65 existing initial-claim/outcome/tier/resource consumers also pass both
interpreters without test changes. Actual action-approval continuation,
never-started crash recovery, restart/affected/hosted and whole-family acceptance
remain unqualified. No live model-quality, physical-stop or whole-app claim.


### Unmerged Canvas coordination checkpoint — December 1

Branch `codex/canvas-coordination-current-authority-20261201`, runtime `026914ca4`, tests `d4c4c9c35`. Public sequential coordination has twelve controlled API/actual-worker tests passing on Python3.11/3.14; this is not full-family or shipped-main qualification.

| Boundary | Controlled behavior |
| --- | --- |
| `POST /api/agent-coordination/canvas/{canvas_id}/coordinate` | Existing query task/strategy and JSON agent list; additive query `operation_id`. Current authenticated principal and real Canvas authority required before any strategy. Sequential runs original canonical specialist jobs and returns actual attributed durable outputs. Same-operation replay reads original state without dispatch. |
| `GET /api/agent-coordination/canvas/{canvas_id}/coordination/operations/{operation_id}` | Current-authority, original Canvas-bound status read. Never admits, finalizes or starts work. |
| `POST /api/agent-coordination/canvas/{canvas_id}/coordination/operations/{operation_id}/continue` | Explicit trusted continuation of original work; cannot change task/roster/actor or repeat completed/started uncertain work. Admission-before-initial-claim recovery remains unfinished. |

Direct `MultiAgentCanvasService.coordinate_agents` callers must now pass explicit `user_id`; tenant-only invocation refuses before plan/model/presence effects. `tenant_id` remains a compatibility hint, not authority. Existing diverse and enabled dynamic execution/contribution integration remain open; do not infer their completion from sequential controls. Public refusals reuse the existing typed decision/error envelope. No schema, extra runner, live model/provider, PostgreSQL/soak or multi-worker claim.


### Unmerged coordination successor — source 7037b3476

The same public route now also executes `coordinated_strategy`: the body list
contains specialty names. All requested specialties must resolve inside the
current Canvas scope before any strategy or presence effect. Existing strategy,
presence, original intent and audit commit atomically. Canonical jobs produce
actual attributed outputs; terminal contributions and strategy state are joined
to the original sealed result. Reports include `strategy_id` and
`recruited_partners`. Join notifications follow verified commit and do not repeat
on replay. A missing fact waits durably and its authorized answer resumes the
same execution and original group.

Fifteen controlled strategy tests pass on both Python versions, including a
simulated three-day wait and contribution/status changes during final readback.
Changed linked state returns the original committed/unverified response and
preserves the peer. These tests double reasoning transport; they do not certify
live model quality, physical day-scale soak, process restart, enabled dynamic
planning or full-family acceptance. The candidate is unmerged. Earlier source
978e25945 passed 162 general controls per version; that result is not a substitute
for successor qualification.
