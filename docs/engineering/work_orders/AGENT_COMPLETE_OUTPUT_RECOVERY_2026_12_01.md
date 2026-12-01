# Complete admitted-agent output recovery

Status: measured defect and controlled repair; independent main-based qualification
and hosted review pending. This is a prerequisite for actual coordination recovery,
not completion of the Canvas coordination family or any whole app goal.

## Measured failure

At9ae2c199a, real public run -> real GenericAgent with controlled _react_step ->
fresh public job readback gives1failed/1valid onPython3.11in4.93s. The successful
long response has2744characters but execution.output_summary and GET return500.
GenericAgent producer bytes and the durable-reader AST match main4a4c9c22d.
Original API/SQL/log/JUnit world is retained privately at
/private/tmp/agent-full-output-negative-20261201; never regenerate or delete it.
No live model/provider was used. The short valid control survives intact.

## Required behavior

- Store the same complete public answer as the response in the existing
  AgentExecution metadata/status transaction. Keep output_summary as display text.
  No new table, migration, worker, permission or provider path.
- Read only known-version complete public fields for the exact canonical
  execution/agent/scope and a successful current terminal execution. Do not
  expose arbitrary metadata, resume material, private scores or raw provider data.
- Preserve leading/trailing content and outputs above20000characters; no silent
  new cap. Readback is read-only and never generates another answer.
- Explicitly mark historical summary-only rows incomplete; missing text cannot
  be recovered by guessing or rerunning the model. Corrupt/foreign/failed/waiting/
  cancelled records cannot fall back to stale success text. Retain original
  identity and do_not_repeat when complete output needs reconciliation.
- Clear a previous public success when the producer records a non-success/wait.
- Retain failure-first/short/long/>20k, malformed/foreign identity, stale terminal,
  historical-summary and non-success producer twins. Qualify on both interpreters,
  existing readback/wait consumers and exact-source hosted CI. Preserve all
  baseline failures and current scope/approval/budget/ownership guards.

## Controlled prototype

The exact2probes pass4.71s after repair. Thirteen expanded real public/GenericAgent/
SQL cases pass30.57s3.11; only _react_step reasoning is controlled, no live model.
These are intermediate product bytes on the coordination branch; the isolated
main-based successor must be checked independently before submission/acceptance.
Coordination binding work remains frozen on its own branch, not included here.

## Open qualification

Fresh main-based baseline/repair,3.14, existing readback/wait selection, additive
CI registration, source/artifact integrity, final hosted gates and review. No
browser/restart/soak, PostgreSQL/multi-worker or model-quality claim is made.
All143 original claims/18 goals and mobile-last priorities remain intact.

## Independent main-based readback

Main4a4c9c22d itself reproduces1failed1valid5.33s3.11; original9ae prototype remains separatelyretained. Cherry-picked independent63e82b9c5 touches only GenericAgent public result producer, agent job result reader, new tests and this work order; no Canvas binding/coordination code. Initial13casespass28.56s3.11with unchanged source. [Packet](../../acceptance/evidence/agent_complete_output_main_baseline_4a4c9c22d/README.md). Subsequent explicit no-network fixture, strict integer schema and additive14-case CI step are separate final source and require final dual-version gates. Existing immutable CI baseline is unchanged.

## Final local schema fixture follow-through

The first expanded 14-case run retained 13 passes and one fixture failure: Python
`True == 1` caused ORM JSON dirty checking to leave integer schema 1 unchanged.
The corruption fixture now writes the intended physical JSON with a Core UPDATE;
no runtime guard was relaxed. The corrected 14 cases pass on Python 3.11 and
3.14, with external transport blocked and unchanged captured source hashes.
Original failed SQL, log and JUnit remain retained. Hosted qualification and
existing job-readback/wait regression remain open; this does not close coordination.

## Scope review follow-through

Six negative twins fail on352467bde. Exact nullable readback and a guarded existing
execution scope claim repair both gaps; expanded output/outcome/readback/wait37
passes on3.11. Original SQL/logs retained. Equal-null internal personal twins remain
valid. See [scope review](../../acceptance/evidence/agent_output_scope_review_352467bde/README.md).
Final3.14 and exact-head hosted qualification remain required.

Final scope follow-through:37/37 pass on Python3.14 at55369b53a as well, all captured
source hashes unchanged. Both versions cover the six reproduced negatives and
equal-null helper twins plus existing wait/outcome/readback controls. Hosted final
checks and any broader affected regressions remain separate requirements.
