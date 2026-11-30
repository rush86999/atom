# Conversation-learning proposal identity recovery

Prepared successor; no runtime implementation or acceptance yet. Parent authority/caller/uncertainty checkpoint24af340e3 remains under final qualification.

## Observed gap

CandidateCreate exposes no request identifier; build_candidate assigns a random candidate id before save. If the response never arrives, the ordinary panel has no original locator. It lists saved candidates but correctly keeps writes blocked. Selecting rows[0] cannot establish which operation committed. This blocks reliable work across an interruption.

## Required result

Generate one opaque intent identifier before proposal dispatch and retain its exact authorized scope and frozen request material. Server-side first-writer binding must be atomic with the existing created event, current actor and employee claim. Same intent and same exact material must identify the original proposal without appending a second event; same intent with changed material must refuse. An existing/revised/rejected/promoted candidate must never be reset by proposal replay. Missing/changed authority, foreign caller/conversation/source and target drift must reveal no foreign candidate. No client-supplied identifier grants authority.

Provide a current-authority read-only original-intent lookup. After commit plus lost HTTP response, the ordinary UI must recover exactly that candidate without resending creation or choosing a neighboring row. A pending/nonexistent result is not proof of no effect; keep uncertainty honest. Reload must retain only the minimal scoped opaque locator needed for recovery and clear/fence it on account/context change. Store no business material or permission in browser persistence. No automatic write retry or fresh intent while the first remains uncertain.

Reuse ConversationEvent and the existing serialized guard, canonical payload/digest conventions and owner-scoped lookup mechanism after tracing their consumers. The optional build_candidate candidate_id alone is insufficient: it does not bind intent, material or uniqueness. Do not add a parallel learning/receipt engine, table or migration by assumption. If the existing storage cannot enforce atomic uniqueness, document the limit and qualify an appropriate existing mechanism before claiming at-most-once. Preserve legacy callers explicitly.

## Evidence to require

Retain a real lost-response negative. Add same-intent replay, changed body, changed actor/scope/source, concurrent serial peer winner, current candidate advanced, commit acknowledgement/cleanup failures, restart/reload, a newer unrelated candidate and read-only recovery twins. Actual browser: abort the committed creation response, reload, resolve original intent by GET, one created event, no second POST. Preserve parent tests and register complete additional files in CI. Controlled SQLite results do not qualify PostgreSQL or multiple workers.

## Established practice

AWS documents caller-provided request identity, atomic recording with effects and rejection when an identifier is reused for different parameters: [Making retries safe with idempotent APIs](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/). Atom will prefer explicit read-only recovery for an uncertain user write; the reference does not authorize automatic retries or waive current authority checks.

No provider/model, generated-code execution, live account/source, send/spend/deployment or whole-app completion claim.
