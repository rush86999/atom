# API reference

This page documents bounded Skill Builder, Canvas and Tasks contracts below. It is not a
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


## Canvas handoff decisions

The [handoff work order](../engineering/work_orders/CANVAS_HANDOFF_CURRENT_AUTHORITY_2026_12_01.md)
records the bounded implementation merged in [PR1093](https://github.com/rush86999/atom/pull/1093)
and its later [coordination integration](https://github.com/rush86999/atom/pull/1107).
Those delivery states do not expand the recorded controlled qualification. These routes record coordination intent and supplied results;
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
flowchart TD
  P[Authenticated principal] --> G[Current User, Canvas and both Agent claims]
  G --> I[Create pending handoff]
  G --> C[Transition: claim exact prior handoff state]
  I --> T[Target and sealed AuditLog commit together]
  C --> T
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

## Canvas context and attached agents

This section describes the bounded contract merged in PR1093 and integrated in
PR1107. It does not certify all Canvas routes or model quality. Current active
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
boundaries. This diagram describes the bounded contract above:

```mermaid
flowchart TD
  R[Authenticated request and original operation] --> A[Current User and Canvas or Agent scope]
  A --> C[Claim exact authority, source and prior material]
  C --> T[SQL target, audit and sealed original receipt]
  T --> V[Fresh result readback]
  V --> S[Verified or already applied]
  T --> U[Unavailable confirmation: retain original]
  T --> F[Reserved correction follow-through]
  F --> D[Original dispatch admission and marker]
  D --> M[Model distillation when eligible and enabled]
  D --> L[Local fallback or skipped distillation]
  M -->|Fallback or skipped| L
  M -->|Distilled lesson| J[Conditional learning journal and sealed child proof]
  L --> J
```

A failed readback is not a safe instruction to repeat the write or model call.
The child proof records an original derived outcome; it does not itself establish
learning quality, agent graduation or unrestricted autonomy.


## Original user-task operations

The original-request cancellation and recovery contract is merged in
[PR1115](https://github.com/rush86999/atom/pull/1115). The existing authenticated
Tasks API uses the current active User and effective
personal/account scope. This does not enable Tasks in the deferred Core profile.
Shared chat task validation and construction remain in user_task_service; clean
legacy chat creation/idempotency stays supported. No new task table is introduced.

| Method and path | Bounded contract |
| --- | --- |
| POST /api/v1/tasks | Create one UserTask and its original receipt atomically. |
| PUT /api/v1/tasks/{id} | Exact-prior editable-material claim, update and receipt. |
| DELETE /api/v1/tasks/{id} | Exact-prior conditional deletion and receipt. |
| POST /api/v1/tasks/operations/{operation_id}/reconcile | Read only the original receipt/target; absence never starts a write. |
| POST /api/v1/tasks/operations/{operation_id}/cancel | Explicitly cancel this exact pending request; reconcile an original that already committed. |

Writes accept an optional operation_id; ordinary callers without one receive a
new identity, while the browser retains one before transport. Existing create
idempotencyKey remains supported and actor-bound. Optional expected_actor_id,
expected_workspace_id and expected_tenant_id refuse a mismatch and grant no access.
Update/delete may carry expected_task: the complete browser-visible quote with
id, title, description, dueDate, priority, status, project, tags, estimatedHours,
actualHours, color and metadata. Freeze the raw server fields before UI date/default
normalization. Timestamps are not content versions. A changed quote returns409
STALE_TARGET without overwriting the later edit. DELETE accepts this JSON body
through the same authenticated backend proxy.

Successful response shapes retain success/task or success/deleted and add
operation_id, audit_id and verification. Identical replay reconciles the same
receipt; changed/deleted original material returns committed_unverified rather
than recreating or overwriting it. No-change has effect none and no new receipt.
Confirmed transaction rollback is a409 with effect none; missing confirmation is
effect_unknown with the original identity/do_not_repeat; post-commit readback
failure is committed_unverified/effect committed. An unresolved task operation
is not displayed as a successful save or deletion.

Reconciliation accepts {kind, task_id, request}, where kind is create/update/delete
and request is the exact original write body. task_id is null for creation and
the original id otherwise. The read-only check writes neither target nor audit.
An explicit retry uses the retained operation and body unchanged; there is no
automatic resend. Caller-owned dirty, flushed, new/deleted or SQL writes are
refused before task queries/claims with409 CALLER_TRANSACTION_PENDING and no
commit or rollback; only their caller may decide when to finish them.

This successor has controlled and actual served original-operation/reload/
backend-restart qualification at ac31749c034c; final main-target hosted checks
remain required. The targeted Full-profile SQLite composition does not establish
full application startup, PostgreSQL/multi-worker, all chat operation receipts,
all tasks, or whole-app ORACLE completion.

Task due-date values use UTC consistently: offset inputs are normalized before
storage, naive stored datetimes use the existing UTC convention, and API/chat
serialization retains an explicit UTC offset. The day picker and displayed task
calendar day both use that UTC date, avoiding a previous-day label in negative
timezones. Existing rows are not migrated or rewritten; an already-lost historical
input offset cannot be reconstructed. This does not change created/updated
timestamp formatting or introduce a general application timezone policy.

### Explicit task-request cancellation

[PR #1115](https://github.com/rush86999/atom/pull/1115) merged at `0f1b4d81f`.
Current main retains the same route and task-write service.
`POST /api/v1/tasks/operations/{operation_id}/cancel`
with the same `{kind, task_id, request}` original-body envelope. Cancellation is
an explicit durable decision in the existing original-operation AuditLog slot;
it does not delete a task, undo an original commit or physically stop a worker.
The actor claim serializes it with the original writer. A cancellation winner
prevents later writes under that exact original; an original winner returns its
verified existing result instead. Current authority, scope, exact material,
caller-owned transactions and uncertainty rules remain enforced.

A verified cancellation returns status/cancelled, original_kind, task_id,
operation_id/audit_id and original_effect=none. Its verification has
**effect=committed, effect_scope=request_cancellation**: the cancellation decision
is committed even though the original task effect is none. Explicit cancellation
and read-only checking return200; a late normal write returns409 with the same
verified cancellation. Unknown, corrupt or changed-material proof never clears
the retained browser request. There is no automatic key expiry. The browser's
Discard pending task request action refreshes current tasks after confirmation;
if the original already completed it confirms that result rather than undoing it.

The bounded authenticated browser cancellation/reload/backend-restart chain and
both SQLite writer-winner twins passed on source `e2914d7a54ba`. This evidence
covers the tested task-request recovery paths in the enabled profile. PostgreSQL
concurrency, sustained operation, and broader authentication and task/chat
journeys require their own evidence.
