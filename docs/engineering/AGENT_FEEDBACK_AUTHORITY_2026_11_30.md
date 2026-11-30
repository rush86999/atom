# Public agent-feedback authority and durable outcome

Status: failure-first investigation; no runtime repair submitted.
Base: main `aad7499f0`. Goal 14 and the employee-training feedback boundary.

## Observed public failures

A real FastAPI agent router and real SQLite service submission, with only
external adjudication replaced by a controlled no-op, produces:

- Own active member / own non-default workspace agent: HTTP 404 instead of 200.
- Same member / foreign-tenant agent in the default workspace: HTTP 200 and
  a durable feedback row instead of 404 and zero rows.

Both supplied contract twins fail on Python 3.11 (16.00 seconds). Original
negative log is retained privately as `atom-feedback-authority-negative-20261130.log`.
The explicit scratch database is isolated; no live model, account, feedback or
provider operation occurred. These tests establish the routing defect, not
adjudication, maturity, or all feedback surfaces.

## Required final contract

Reuse current User/Agent authority resolution, exact material claims and the
existing decision receipt. Bind current active actor, effective scope and the
exact current agent at the transaction that records feedback and adjudication.
An operation replay must never count the same feedback twice, change confidence
again, create another receipt, or invoke downstream learning again. Preserve
normal polarity, approval trust, qualification and domain policies. Stale actor
or target must preserve peer state with effect none. Rollback, committed but
unverified, and genuinely unknown confirmation must stay distinguishable.

Trace the direct agent route, agent-governance route, reasoning feedback and
existing audit correction writer before changing the shared service. The legacy
writer currently commits submission, confidence, and learning separately; simply
adding a scoped constructor or wrapping it in a nominal transaction is not a
complete repair. Do not create a parallel learning engine, table or new policy.

Qualification must include ordinary public success/refusal, current-actor and
agent changes, same/changed operation material, rollback/readback/lost confirmation,
caller-transaction ownership, real adjudication without external transport,
confidence and learning counters, affected historical callers, Python 3.11/3.14,
existing CI admission and truthful source-bound evidence. All app goals remain open.
