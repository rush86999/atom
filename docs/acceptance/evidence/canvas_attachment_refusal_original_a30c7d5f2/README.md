# Preserve original Canvas receipt after denied repeat

At baseline a30c7d5f2, both real-SQL/public-handler probes failed: a committed attachment followed by actor deactivation or suspension returned the original operation identity with effect=none. The new response adapter retains authority denial while checking only the authenticated actor's exact AuditLog receipt identity. An owned receipt or unavailable lookup returns unknown/do_not_repeat. Confirmed absence retains the initial no-effect refusal. Success responses and target writes are unchanged.

Python 3.11: 48 passing attachment/detachment/coordination controls before the final three privacy controls; those three pass separately. Python 3.14: all 51 pass together in 71.30s. Five added cases cover both authority changes, absent receipt, another actor's receipt and readback failure. No second effect or receipt; restored authority can recover the original read-only. External transport blocked and actual correction model disabled during the final 3.14 run. The 3.11 logs retain their previously recorded controlled harness scope.

Published pass logs are derived terminal summaries; complete logs and scratch SQL worlds remain private and retained. `negative.log` and `negative-probe.py` retain the original failure evidence. Source blobs bind the working successor of baseline; the containing commit supplies its final identity. This packet does not certify PostgreSQL, concurrent workers, model quality, whole-family acceptance or app completion. Served success/reload evidence remains separately bound to 7fca2f95b; no duplicate browser campaign was run for this refusal-only repair.

Published negative log substitutes the private scratch path and strips trailing whitespace; original bytes remain retained privately.
