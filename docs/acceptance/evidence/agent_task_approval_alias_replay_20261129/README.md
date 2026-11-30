# Durable task alias replay repair

Source `7094d92e15fa` succeeds the original task-continuation packet without rewriting it. The web recovery successor found a real gap:the original work completed after a lost response, but the alias returned400 for same-decision reconciliation before reaching the shared task consumer. Two failure-first probes are retained at `25f60730b`.

Only the same decision on a server-bound durable AgentJob review may now reach the existing current-authority/material/receipt reconciliation. Ordinary terminal actions retain400; opposite decisions and revoked/moved authority refuse. No receipt, reviewer timestamp, execution or callback is recreated.

Both interpreters passed120 compatibility controls and the final6 approved/rejected replay and changed-authority/decision controls. The original441-per-version source-qualified task gate remains evidence at its declared earlier source; these are scoped follow-up results, not a new full-gate claim. Real mounted caller-loss and prompt web acknowledgement belong to the separate web successor.

Exact new-head hosted checks and final review remain required. No live auth/model/provider, spend, deployment or whole-app completion claim. Raw scratch worlds/logs remain private; only source-bound safe summaries and short Git object references are published.

## November30 hosted CI fixture follow-up

Exact26a091 hosted CI failed four new alias controls and one outcome fixture.
Alias mounting removed flattened route objects, which did not select the alias
under hosted FastAPI composite routing. The fixture now creates a fresh app
with alias first and retains existing route dependencies. The outcome fixture
now creates AgentExecution as well as AgentJob because the production finalizer
reads the durable execution. No runtime, permission, or assertion is weakened.
Corrected Python3.11 surfaces plus outcome selection:22passed34.01s.
Original failed hosted logs retained privately; final cross-version and hosted
qualification of this correction remain pending.
