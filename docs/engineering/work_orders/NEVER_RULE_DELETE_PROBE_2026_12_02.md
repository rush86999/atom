# Never-autonomous rule deletion: source-bound probe

Base main:26737dbd9. Qualification only; no product change or reproduced failure yet.

Source trace: core.autonomy_policy.update_never_rule already claims id/owner/revision in SQL. delete_never_rule loads id/owner, then ORM-deletes without binding its loaded revision. The mounted DELETE route calls that same function. Source history and NEVER_AUTONOMOUS_TASK_BASKETS_2026_11_16.md retain accepted #977/#1000 matching, scope and UPDATE race proofs. Those acceptances stay closed; this probe asks a distinct DELETE race question, not whether the entire feature is broken.

Hosted-only two-case test: unchanged own-rule deletion succeeds; an independent connection enables/revises the rule immediately before the original DELETE statement, and the stale deletion must refuse and preserve the newer policy. Reuse ActionAutonomyRule and existing policy functions. No new engine/schema, policy broadening, live agent/model, operator DB or local app process. TESTING scratch SQLite only; not PostgreSQL/multiworker proof. No default review-mode/classifier/clearance changes.

Read actual result before any repair. If reproduced, preserve the negative and trace every service/HTTP/UI delete caller before adding a revision claim; preserve existing update/owner/matching semantics and privacy. Post-commit uncertainty, current actor and original-operation receipt semantics require separate explicit coverage before claiming broad ORACLE qualification. A two-case fix cannot establish whole autonomy or app completion. All143 original claims/18 goals/app_complete:false preserved.
