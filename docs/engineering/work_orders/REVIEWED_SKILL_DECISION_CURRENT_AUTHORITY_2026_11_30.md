# Reviewed-skill decisions: current reviewer and exact material

Owned successor branch `codex/reviewed-skill-review-authority-20261130` begins
at PR1087 evidence dc0e81a55. PR1087 remains a separate submitted application
repair; do not rewrite it with this decision family.

## Runtime negative

The actual public skill approve and reject routes return200 and persist the
review decision after a separate peer connection disables the reviewer between
entry authorization/target lookup and the status write. File-backed SQLite;
real router, candidate and peer User write; auth transport controlled. No skill
application, scanner/model transport or generated code execution occurs.
Python3.11 negative:2failed/2passed,19.59s. Both valid twins pass. Original log
retained privately at /private/tmp/atom-review-authority-baseline311-20261130.log.
The product source is dc0e81a55; no decision repair has been implemented.

## Required engineering contract

Trace ordinary callers, approve/reject, apply, validation/sandbox writers and
parallel tool-mutation review. Extend the existing reviewed-improvement service
and existing audit ledger; do not create a second learning/review engine.
Re-resolve current User and claim frozen id/status/active/role/raw tenant and
workspace in the decision transaction. Preserve tenant-admin versus workspace
reviewer policy. Bind target employee current scope and exact candidate material,
review revision and prior allowed status so stale writers cannot certify another
snapshot or overwrite a peer review/application. Preserve review digest format
consumed by prompt and executable application. Denials write no review/audit and
preserve the peer authority/material.

Use durable original operation identity and same-transaction safe audit evidence
for replay, changed-operation material conflict, confirmed rollback, committed
readback failure and genuinely lost confirmation. Replay must recheck current
authority. No raw generated code, factor/credential material, SQL or exception
text in public diagnostics/audit. Do not treat a reported DB commit as receipt
verification or a lost response as rollback. Preserve original negative evidence.

## Product and verification contract

Approval remains exact human review, not application or autonomous execution.
Rejection creates no skill/package. Qualify real public approve/reject valid and
negative twins; active/status/role/tenant/workspace/deletion races before claim;
material and target changes; competing decisions/apply; unchanged state on
refusal; original receipt replay; uncertainty and safe diagnostics. Run both
supported qualification interpreters and affected ordinary skill/agent/graduation
controls, register CI additively and publish source-bound evidence. Do not call
learning transfer, graduation, PostgreSQL concurrency or the app complete from
this controlled decision family. No live provider/model or external action.
