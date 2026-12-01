# Canvas coordination information-wait process restart

At source `0a3102652`, a real process serves the public canvas coordination route, pauses the first original child on a missing title, and is killed with SIGKILL. A fresh interpreter boots against the same scratch database and runs the production execution-recovery helper: the same job/execution/information request stays waiting, no downstream work or task effect occurs, and the immutable original plan is unchanged. Answering the exact question resumes the same execution, performs one real local `tasks.create` with `oracle_verified:true`, automatically completes the remaining original worker, and records one final group receipt. Repeated identical answer is inert; a changed late answer is 409 and cannot create another task. Child transport guard has an installed-function assertion and a blocked TEST-NET connection negative; DB path is asserted scratch-only before application imports.

## Gates

- Python 3.11: 2 passed (new coordinated-process join plus retained ordinary-agent process twin).
- Python 3.14: 1 passed (same coordinated-process join).
- Source changes during each final run: none.
- Existing CI command/environment, ownership and aggregate controls: 3 passed. Gate registration at `6cfb6b424` preserves the prior coordination selection and matching additions ledger.

Original failure at `48469456b` is retained: the test used a raw operation string but the canonical controller returns its existing `agent:canvas-coordinate:` namespace. Corrected fixture at `d4a3ee285` passes; runtime was not changed. Bounded OpenCode Flash review led to the final proof-strengthening at `0a3102652`, including a strictly scoped wait-age projection rather than replacing the information-wait module clock.

Three days is **only a controlled age-display projection**; expiry/answer timestamps keep real semantics. This is no real-time multi-day soak, deadline/cancellation campaign, whole-app boot, PostgreSQL or multiworker qualification. Authentication uses the existing seeded-current-User dependency override, not real login. Model transport is scripted, while GenericAgent prompt/schema/registry/action/oracle/controller/receipt paths are real; external transport is blocked in the coordinated child. No live provider, deployment or new runtime engine/schema was used. Original process worlds and private logs are retained. Full 143-claim/18-goal completion remains unproven.
