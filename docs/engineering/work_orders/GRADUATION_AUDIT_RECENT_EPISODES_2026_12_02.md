# Graduation audit current-tier episode readback

Root owns this bounded successor on main `0f1b4d81f`. The public audit read must expose the existing current-tier evidence without changing readiness, qualification, promotion authority, scope or stored history.

## Observed failure and boundary

The actual frozen method returned total_episodes=1 and intern count=1 but recent_episodes=[] when the ORM agent retained AgentStatus.INTERN. Its display string is AgentStatus.INTERN, while the episode maturity key is intern. A normal freshly loaded string already works: this is a cached-enum consistency defect, not a claim that every audit request fails.

A mounted real public route with SQLite reproduced 3 failed / 5 passed on Python3.11. Principal injection and optional memory/POMDP initialization are doubled; no canonical-auth, browser, model or promotion acceptance is claimed. Earlier checkout setup failures ran zero tests and remain separate from this product baseline.

## Repair and consumers

Reuse the same maturity value for current_maturity and recent_episodes. Preserve the existing current-tier selection, newest-first ordering and ten-entry cap, aggregate history counts, current tenant/workspace policy and legacy Personal aliases. No schema or write is added. The consumer is GET /api/episodes/graduation/audit/{agent_id}; the comprehensive graduation reference is aligned to the scoped read and lowercase persisted values. Other recent-episode services are independent consumers and are unchanged.

## Required verification before delivery

- Eight public-route/SQLite controls: stored string and retained enum; ordering/cap with peer tenant/workspace rows and prior maturity; foreign/missing targets; empty current tier; before/after row and agent snapshots.
- Existing graduation evidence-scope and recorded-validation controls on Python3.11 and3.14.
- Additive CI registration with every original command/environment preserved and all backend lanes required. Original failed registration check remains retained.
- Final source/evidence freeze, Git-object verification, main reconciliation and fresh hosted checks. No passing result is assumed while local workers are running.

This repairs audit visibility only. Original143claims/18goals and app_complete:false remain unchanged. The complete documentation accuracy, real task competence and graduation-to-unrestricted-autonomy goals remain open.

## Completed local gate

The eight new controls plus the existing evidence-scope and recorded-validation cohort passed22/22 on each Python3.11 and3.14 with runtime/test source hashes unchanged. All692 CI-preservation controls passed after correcting the new step’s additive order-reference entry; the original2-failure registration result is retained. These are bounded local results, not hosted checks or a whole-goal acceptance.
