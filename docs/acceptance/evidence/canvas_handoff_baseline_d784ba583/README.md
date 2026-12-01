# Canvas handoff authority baseline

Executed source d784ba583, Python3.11: **3 failed, 2 passed in 6.35s**. The AgentHandoffProtocol class and all four handoff mutation handlers are AST-identical to pinned main748b3c09e; fixture helpers come from the separately frozen Canvas candidate. This is a new unqualified family, not a finding against the attachment/presence claim.

Real public handlers/service/scratch SQL reproduce: a workspace-admin initiates to an out-of-workspace agent; the same actor completes a foreign-tenant/Canvas handoff; and a completion still commits after a fresh peer demotes the actor between permission grant and handler execution. All three return200. Frozen SQL retains the unauthorized pending or completed row and the peer's viewer role. Two owned, active valid twins pass. Only notifications are doubled; external transport is blocked and actual correction-model dispatch is disabled. No model execution, live identity or provider action.

Original SQL worlds, SHA-256 byte fingerprints, full logs and AST proof remain private under /private/tmp/canvas-handoff-boundary-negative-20261201/. Published logs substitute the private scratch path and trim trailing whitespace. Frozen readback excludes private database byte fingerprints; source/artifact Git prefixes bind this published packet. No historical log is regenerated and no original world is deleted.

No repair, acceptance, receipt qualification, PostgreSQL/multi-worker or whole-app completion is claimed. Follow the separate handoff work order. Parent PR1093 remains frozen; its guarded presence writes do not certify handoff initiation, acceptance, rejection or completion.
