# Canvas context exact-source fence

Intermediate source888f9961d. Six public scratch-SQL probes changed Canvas
content, changed latest audit details or appended a new audit between context
read and write. The prior writer still accepted state/correction (6failures).
The existing owner/co-editor policy remains authoritative; an additional exact
physical source CAS and newest-audit recheck refuse stale source material.
Correction receipt readback privately binds the durable source too.

The first integration19failures/23passes exposed custom JSONColumn detection,
server-default versus rebound SQLite timestamp formatting, and updated_at touched
by the existing ownership fence. A field-name-only diagnostic was retained and
removed from runtime. JSON TypeDecorators and source dates now use physical text;
updated_at is excluded while content/editor/creation/audit material remains bound.
Our supplemental no-op explicitly preserves updated_at. SQLNULL,JSONnull and
empty-object valid twins all write and recover. The corrected preliminary gate
passes42cases. Final109source/receipt/context/helper/epoch/feedback controls pass
on3.11 (76.79s) and3.14 (80.02s), with monitored source unchanged and matched to Git.

Logs copied unchanged; original failures retained. This is not a completed PR:
other context-operation receipts, direct binder callers, background distillation
and synchronous fallback, served UI and affected comparisons remain open.
No new permission engine/table/migration, app model/provider, deployment,
PostgreSQL/multiworker/soak or whole-app qualification is claimed.
