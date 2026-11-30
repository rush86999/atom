# API reference

This page documents the bounded Skill Builder contract below. It is not a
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
