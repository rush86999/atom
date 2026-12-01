# Atomic owned chat and Canvas agent binding

Intermediate source73f67a778. The real internal chat binder reproduced five
failures and one valid twin: direct agent stamps survive foreign/missing agent
refusals or actor revocation; arbitrary foreign/missing conversation ids bind.
The shared context service now binds old+proposed scoped Agents and uses the
existing durable Chat read policy and exact session-row CAS. Both context fields
commit once, including first creation. Caller-owned pending/flushed edits survive
refusal and remain caller-committable. A peer session owner wins without a partial
stamp. No model executes in the binder.

First six controls pass6.63s; expanded11pass on3.11 (31.41s) and3.14 (14.15s),
monitored source frozen and matched to Git. Original negative worlds/logs remain.
Completed positive SQL copies may be reclaimed under the disk policy after this
source-bound packet is retained; they are reproducible, not browser worlds.

Not a full delivery: binder operation receipt/readback, attachment presence/audit
atomicity, old empty-fixture compatibility, background model learning, other
context-operation receipts, served UI and affected baseline comparisons remain.
No new store/permission engine, live provider, deployment or whole-app claim.
