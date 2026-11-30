# Canvas context writes: current authority and truthful manual learning

Status: failure-first investigation on accepted main `cabff3664`. No runtime
change or acceptance is claimed. The separate submitted package family remains
frozen in PR1092 while model-free workers observe its exact-head CI.

Goal alignment: teaching, durable company context and Canvas ownership. These
public routes initialize context, merge state and record manual corrections that
can become later agent lessons. Single-tenant/personal-scope compatibility stays
intact; no SaaS requirement or broader role grant is introduced.

Initial read trace: `api/canvas_routes.py` calls the existing per-session
`ServiceFactory.get_canvas_context_service`. Its `get_context` filters context
by user and effective account label, but `update_state` and
`record_user_correction` commit after that read. Context creation does not load
the durable Canvas. Reproduce fresh peer authority changes and a foreign-Canvas
initialization before choosing a repair. The probe controls identity only; it
uses the real public handlers, service, scratch SQL and current User rows.
No agent is attached to the probe context, so it cannot dispatch model learning.

Before editing: trace every service caller and frontend consumer, compare the
existing Canvas ownership/write services and accepted feedback transaction
helpers, preserve internal caller-owned work, and distinguish a human-provided
manual lesson from proof of an audited agent execution. Reuse those mechanisms;
do not add a second permission engine, training runner, table or migration.

Required contract if the negative reproduces: current active principal and exact
durable target/scope bound at the effect boundary; one truthful original receipt;
original-only replay/recovery without duplicate lesson or context; stale peer and
caller work preserved; confirmed rollback distinguished from committed readback
failure or genuinely lost confirmation. Keep state/learning effects atomic to the
extent the existing SQL boundary supports, disclose any separate best-effort
side effects, and verify the real consuming surface before acceptance. Do not
certify only an entry guard, a mocked success or a fabricated execution source.

Boundaries: no live database, provider/model, script execution, spend, send,
deployment or new48h wait. Original failures, source hashes and scratch worlds
must remain retained. Broader callers and served UI remain unqualified until
measured; this work order does not close an entire app goal.


## Measured initial baseline

At accepted main cabff3664,10 public controls produce7 failures and3 valid
twins (11.03s). Six failures are state/correction after a fresh peer changes
active status, suspension status or raw account scope between context read and
commit. The seventh creates an owned context attached to the peer's Canvas.
Fresh SQL confirms the peer authority changes survive. This is an unrepaired
negative, not a new acceptance or a permission to discard the route contracts.
Raw log: docs/acceptance/evidence/canvas_context_write_baseline_20261130/.
No runtime file has been edited. Additional training/incident-evaluation side
effects and internal draft-correction callers must be traced before repair.
