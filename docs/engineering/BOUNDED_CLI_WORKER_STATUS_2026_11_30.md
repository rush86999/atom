# Bounded coding CLI status — November 30

This is a dated operational observation, not a guarantee of future quota or a
claim that a permanent unattended supervisor is installed. The lead remains
responsible for engineering/product decisions, code review, source-bound tests
and exact-head merges. Coding-model output is a proposal, not acceptance.

## Observed working path

The installed OpenCode CLI lists `opencode-go/glm-5.3-flash`. One minimal
transport check completed with `OK`; one bounded transaction-helper proposal
also completed. The latter used 5,261 bytes of verified-public source context.
CLI-reported token fields were input 1,666, output 625 and reasoning 551; these are
reported fields, not an inferred billing total. The diagnostic reported input 530
and output 3. No Atom application model/provider operation was used.

The worker selected the model explicitly:

```text
opencode run --standalone --archived --agent packet \
  --model opencode-go/glm-5.3-flash --format json --file PUBLIC_PACKET.md
```

The `packet` agent is an operator-created restricted agent, not a built-in
permission grant. Its workspace contains only a task and public source that was
fetched without credentials from GitHub and byte-compared with the declared Git
objects. All tools are denied, other providers are denied, and no fallback is
configured by the worker. Never copy private handoffs, credentials, live logs or
session databases into that workspace. Do not infer internal provider routing
or model quality from a CLI model selection alone.

The completed proposal had a malformed Playbook signature and left an embedding
callback on the caller-owned path. Review found that callback can commit/rollback
and dispatch an embedder. The lead corrected the proposal before applying it;
real scratch-SQL controls verify caller commit/rollback ownership and default
behavior using a controlled embedder. No raw model patch is automatically merged.

## Capacity and loop rules

- CI observation uses bounded, read-only scripts with zero model calls. They
  follow a declared head, stop on supersession/terminal result and confer no
  merge authority. A status file alone is not proof its process is still alive.
- Builders continue a separately owned work order while CI runs. Recheck the
  pushed head before a verdict; no head inherits green. Merge only after final
  review and all required checks succeed, under the owner's recorded authority.
- Prefer one coherent, small coding-model task. Earlier larger reviews timed
  out and supplied no verdict. A timeout does not prove exhausted credits or
  authorize replaying the same task indefinitely.
- The observed Console free-model HTTP 429 has a not-before time of
  `2026-12-01T00:00:00.210446Z`. Do not retry before it or change accounts/routes
  to evade it. Model listings, including Go free aliases, do not establish quota.
- A second Go login was reported, but `opencode2` selecting the same executable
  does not prove an isolated account/profile or separate available entitlement.
- ZCode runtime 0.17.1 help/metadata was inspected, but its isolated app-server
  probe hit a Unix-socket permission error. Inference remains unqualified. Keep
  its session/config paths isolated; do not escalate against the default desktop
  database or claim a working ZCode fallback from login success alone.

Private operator records identify the exact process handles, cooldown and proof
files. They must be reconciled with live state before use. The
[current goal map](CURRENT_GOAL_MAP_2026_11_17.md) remains authoritative for open
app work; model availability does not change any acceptance scope or grant live
provider, account, spend, send or deployment authority.

A subsequent external autonomy-wrapper task was rejected by automatic approval
review before execution because the copied runner/publication was unverified.
The lead completed that small change locally. Do not retry such a rejection
through a different launcher or indirect execution; use a safe local path, or
establish the required source/runner proof before requesting review again.


## Second bounded public-source proposal

The presence preparation proposal completed through requested
opencode-go/glm-5.3-flash using one2,848-byte excerpt from public merged main
748b3c09e, verified unauthenticated HTTP200 and byte-identical to Git. Tools and
other providers were denied, no fallback configured. Reported input1110,
output758,reasoning32 are event fields, not a bill estimate or served-model
attestation. Root removed an unnecessary duplicate query, enforced keyword-only
compatibility and added independent notification confirmation plus pending-write
refusal before applying a reviewed patch. Application helper controls remain
separate from model output; the proposal itself confers no acceptance.
