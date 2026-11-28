# Never-dispatched reconnection baseline

On runtime f7706c6e8 (qualification head faeb71e50), the real public replace route returns 503 effect_unknown after a prepared operation loses its dispatch CAS, remains physically CLAIMED and performs no native subscription create. After reconnecting credentials for the same native account/folder, the same explicit owner request still returns 503 instead of restoring delivery.

The new test asserts the physical original operation status and original-only native POST count before attempting recovery. It currently fails at the expected 200 assertion. No runtime change is included in this checkpoint. The original scratch log is retained privately. Initial sandbox execution was blocked by the installed pytest plugin's loopback socket; the executed scratch-only run completed with one assertion failure.

The repair must retire only independently verified CLAIMED or FAILED_BEFORE_EFFECT material, atomically preserve the original no-effect receipt and preparation audit, and allocate a distinct linked attempt. DISPATCHING or UNCERTAIN_EFFECT must never allocate a replacement create. Preserve attempt-zero operation identity, original enrollment ciphertext, stable source/event identity, exact scope/native binding, complete preparation lineage, and competing-writer CAS. Repeated unchanged refusals must not create an unbounded retry loop.

Reuse the existing renewal supersession and generic transition_effect transaction mechanisms. No new queue, table or runner is justified.

References: [Microsoft lifecycle recovery](https://learn.microsoft.com/graph/change-notifications-lifecycle-events) permits later recovery when access conditions change and requires missed-data synchronization. [AWS retry practice](https://d1.awsstatic.com/builderslibrary/pdfs/making-retries-safe-with-idempotent-apis-malcolm-featonby.pdf) binds unique request identity to original request material. Neither document establishes native Graph create idempotency: unknown native creates still require reconciliation.

## Attributed safety twin

The strengthened two-case baseline completes with **1 failed, 1 passed** on Python 3.11. The failed restoration case additionally intercepts the actual adapter.create boundary and attributes each call to the delivery operation in the frozen callback URL: the original CLAIMED attempt has zero create calls before reconnect. The passing timeout twin verifies the physical UNCERTAIN_EFFECT row remains unchanged and no additional native POST occurs after reconnect. Original one-case baseline remains retrievable at 04e8deac6.

A single bounded DeepSeek Go tools-denied review used GitHub-byte-verified public source. Its authority-race hypothesis is contradicted by binding.claim, which already re-resolves authority and CAS-binds physical credentials inside the operation transaction; no runtime patch was applied from that hypothesis. Its per-operation dispatch attribution suggestion was incorporated into the tests. No inference fallback or automatic retry was used.
