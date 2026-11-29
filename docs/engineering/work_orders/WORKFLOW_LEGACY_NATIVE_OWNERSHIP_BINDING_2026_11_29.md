# Legacy native ownership: remaining upgrade work order

Status: delegated controlled ownership and cutover bridge implemented, with actual-editor and downstream coverage; final exact-head hosted qualification/review remain open. Continue the whole-app goal map and original [cutover contract](WORKFLOW_EVENT_CONTRACT_UPGRADE_2026_11_28.md). Existing bound-source controls do not qualify unbound legacy ownership. PR1082 remains draft.

## User outcome

An owner with an existing unbound legacy source can obtain a verified ownership/binding result before consenting to destructive cutover. Missing native evidence explains why upgrade is unavailable. Existing enrollment/readback keeps working; no silent re-enrollment or retrospective history replay. Core remains deferred; Full still requires current workflow-management authority.

## Facts and constraints

- Original legacy enrollment must remain byte-for-byte unchanged, including its absence of a provider binding. A new binding is separate durable evidence, not a flag added to an old receipt.
- The existing adapter resolves the current mailbox and Inbox. That establishes current resource identity, not the creator of an old subscription.
- [Graph subscription properties](https://learn.microsoft.com/en-us/graph/api/resources/subscription?view=graph-rest-1.0) mark `applicationId` and `creatorId` optional. For delegated permission, creator identifies the signed-in user; application permission identifies a service principal. Absence must remain unavailable; these modes cannot be interchanged.
- [Graph GET subscription](https://learn.microsoft.com/en-us/graph/api/subscription-get?view=graph-rest-1.0) documents Outlook delegated subscriptions for the signed-in mailbox. Successful GET or Mail.Read alone must not be used as an undocumented ownership guarantee.
- Repo OAuth uses `core/oauth_handler.py::MICROSOFT_OAUTH_CONFIG` and `MICROSOFT_CLIENT_ID`. The legacy `Microsoft365Service._authenticate` path uses a different variable and a mock default. No mock/default or client-supplied application identifier can certify ownership. Do not read or expose a real environment value while designing the controlled tests.

The existing scoped credential refresher already freezes OAuth material under a keyed commitment and atomically stores the encrypted grant with its operation receipt. Reuse that mechanism. The earlier success receipt bound the resulting credentials without retaining the issuing application descriptor. Prerequisite8f158fd21 now seals server-owned application context inside the encrypted grant and provides a read-only exact-ledger accessor;32 provenance/refresh and91 source-consumer controls pass. A digest alone is still not an application id, and this current-grant accessor is not native ownership authorization. The generic callback also writes OAuthToken/IntegrationToken separately from source UserConnection rows. A provider-name alias or same-user token row is not permission to adopt credentials from another connection.

## Required engineering proof

1. Trace the actual credential acquisition/storage/refresh and adapter consumers. Identify a trusted server-side OAuth application identity associated with the current grant. Do not trust decoded-but-unverified access-token claims or assume a legacy service default matches the issuing application. If that association is unavailable, keep the path unavailable and define the separate proof-acquisition work explicitly.
2. Freeze current actor/raw connection/credential commitment, original enrollment operation, exact old native target and legacy material before provider reads. Read current native principal/Inbox and exact old subscription using the same scoped grant.
3. For the initially supported delegated case, independently compare returned creator to the verified principal and returned application to the trusted application identity. Compare complete original native resource, callback, change types and lease. Wrong types/values refute; missing optional evidence is unavailable. Application-only/shared-mailbox cases require their own proof and must not borrow the delegated rule.
4. In the binding transaction, claim the current grant and issuance operation/audit as well as the source. A read-only descriptor fetched earlier is insufficient. Seal issuer/identity/target metadata and its original receipt references in the existing authenticated private-proof mechanism, without copying access or refresh tokens into another store; preserve historical proof through later credential versions. Store new binding/ownership evidence under a separate operation and audit on the existing ledgers, with exact source CAS and current authority/grant claims. Preserve original enrollment and native target. Reuse existing source write/receipt mechanisms; no table, queue, registry, credential engine or runner.
5. Carry that proof into deletion, creation, canonical activation, replay, callback, catch-up, status, maintenance, renewal and subsequent transport replacement. Existing upgrade validation assumes plan binding equals original binding: extend through a separately verified bridge rather than weakening that comparison for every source.
6. Current native ownership must be verified before DELETE. An ownership check must never dispatch DELETE/POST. The later existing explicit history-gap consent still freezes the original business cutoff and remains required for mutation.
7. Public status stays provider-I/O-free. If a distinct owner-requested verification action is needed, define its strict input and durable result before exposing eligibility. Never offer a destructive upgrade merely because a connection is scoped or a mailbox lookup succeeded. Error/result material must exclude tokens, receiver capabilities, raw exceptions and SQL parameters.

## Failure-first acceptance

Freeze the real mounted-route negative and valid twin before runtime edits. Use the current scratch fixtures and controlled Graph wire only:

- Complete delegated ownership, matching application/resource/callback, original receipt unchanged; read-only verification makes zero native mutations.
- Missing/blank/wrong-type creator/application; foreign principal/application/folder; application-only creator; mock/default configuration; missing trusted grant-to-app association; all refuse without allocation of destructive claims or native effects.
- Authority/grant/configuration/target changes during native reads; source peer winner; audit/commit/readback faults; exact replay and changed-material conflict.
- Missing/corrupt ownership proof cannot authorize deletion or be reconstructed from current defaults. Unknown native delete/create never receives another mutation because binding evidence was restored.
- Fresh-process receipt proof, existing bound-source regressions, ordinary enrollment/readback compatibility, status/profile twins and actual editor verification once the implemented surface changes.

Do not infer live OAuth/provider qualification from these doubles. Original negative logs remain private and retained; publish source-bound safe summaries. Do not merge or mark the family complete while the ownership bridge or its decisive negative cases remain unqualified.

## Delivery checkpoints (partial; no full-family acceptance)

- `0890bc8bd`: explicit managed-owner proof action, sealed historical issuer witness, exact source/authority/issuance claims, no native mutation. Ownership gate: 21 passed, including confirmed rollback, lost confirmation, fresh-readback failure and historical credential rotation.
- `be9739d81`: frozen next-boundary failure after valid proof: consented unbound preparation still returned `SOURCE_UPGRADE_NOT_AVAILABLE`. CI registration preserves the existing reserved source step; 67 registration/layout controls pass.
- The successor derives the new plan binding from the sealed proof while retaining the original unbound enrollment. Preparation alone is not a successful cutover. Current-native creator/application, later deletion/creation/activation consumers, missing/corrupt bridge negatives, process restart and Full/Core UI qualification remain required before release.

Private baseline and gate logs stay retained in scratch; these counts are bounded local results, not hosted or live-provider qualification.

### Controller continuation in qualification

The existing deletion, creation and creation-only replan consumers now derive their expected binding from the proved successor plan. Unbound legacy deletion checks fresh native creator/application and reclaims current issuance evidence inside the existing operation transition transaction. The full controlled positive executes one legacy deletion and one canonical creation, independently verifies activation and replays without another mutation. The original enrollment row remains byte-for-byte unchanged.

The broader failure matrix additionally removes the issuer audit after the final native read, before the dispatch claim. The existing arbiter rolls back the transition and returns a conservative pending outcome; zero native deletion and a still-claimed operation are the decisive assertions. This is a refusal, not verified absence or successful cutover. A first test draft incorrectly expected an exception from that existing arbiter and is retained privately.

At this controller-only checkpoint, public status/Full-profile verification UI, broader downstream consumers and final hosted qualification were still open. No live OAuth/provider qualification follows from the controlled positive.

### Owner-facing checkpoint

Runtime `eb596555c` adds provider-I/O-free local eligibility, current proof identity and a separate Full+automations verification action. Existing status/display controls: 30 passed; two new current-proof controls passed; picker:39 passed; TypeScript clean. The new unbound-proof real-editor case at `0381d50d5` passed once in30.63s with all monitored sources unchanged; the historical bound browser case was not repeated. Evidence: [editor checkpoint](../../acceptance/evidence/workflow_legacy_ownership_editor_20261129/README.md).

This is controlled user-boundary evidence, not live provider or complete-family acceptance. At that editor checkpoint, broader downstream/corruption/restart cases, Python3.14 and exact-head hosted qualification were still outstanding; the later downstream checkpoint records subsequent coverage.

## November29 downstream qualification

The delegated unbound ownership path now has separate sealed proof, explicit owner verification, independent from-now consent, canonical activation and historical proof through renewal, transport replacement, fresh process and catch-up. Restored scoped grants preserve the original cutoff/delete receipt; unknown creation is never reposted and confirms through its signed callback; a changed issuing application is refused. Missing historical ownership/issuer evidence cannot certify canonical state or start catch-up. Strict requests reject caller-provided ownership material.

The Python3.14 broader gate passed164 controls with84 monitored files unchanged at20a0709fe. Additional named downstream/recovery/catch-up gates passed on3.11 and3.14. Final fixed availability/refusal copy passes43 picker controls and TypeScript. Exact scopes and content checkpoints: [downstream packet](../../acceptance/evidence/workflow_legacy_ownership_downstream_20261129/README.md).

No additional backend product edit was needed for the downstream cases. The actual editor evidence stays bound to its original successful source; it was not rerun for fixed error-copy changes. This work order remains open for final exact-head hosted qualification/review. Missing optional native evidence still refuses; application-only/shared-mailbox and live provider operation are not inferred from the delegated controlled case.
