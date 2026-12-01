# Public Canvas hire attachment: one SQL decision

Intermediate sourced3955aab3. Four public negative probes plus one valid twin
showed inactive/foreign-workspace attachment, separate commits and duplicate audit
on replay. The route now composes the existing prepared context/presence helpers,
current actor/Agent/Canvas claims, exact presence CAS, Canvas audit and sealed
AuditLog receipt in one SQL transaction. Verified initial join may notify;
unknown, committed-unverified and replay/recovery paths never rejoin/reannounce.
The notification remains best effort, not an exactly-once outbox guarantee.

The ordinary response fields remain, with operation/verification metadata. New
read-only GET recovers the original operation. Current actor/scope/source peers,
caller-owned work, changed request/role, ambiguous legacy rows, shared Agent
aliases, rollback, lost confirmation, audit/target readback loss, receipt tampering
and later departure are tested. Creation completes from its admitted miss source,
not a second read that silently adopts a newer generation.

82 combined controls (22attachment plus retained chat/presence/source/correction/
context) pass on3.11 (106.59s) and3.14 (92.45s), source frozen and matched to Git.
Original4failure/1valid log, initial5-pass and expanded13-pass logs are unchanged.
Completed positive SQL copies may be reclaimed only after this packet is retained
and verified; original negative worlds and all source/evidence remain.

Not a complete family: nullable raw Canvas target-workspace receipt metadata has
its own follow-up probe; ordinary list/detach, UI original intent/recovery,
background learning, other context receipts, affected baseline and real consuming
UI remain open. No new engine/table, live model/provider, actual WebSocket send,
deployment, PostgreSQL/multiworker or whole-app qualification is claimed.
