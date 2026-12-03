# Native extraction empty-unit repair — candidate, not accepted

## Measured boundary

Frozen source0e7db0034412, run46990598338/job143856217482: **14 passed / 2 failed**. One is a product failure: a genuinely blank PDF uploaded with200 and chunk_count1 rather than the typed422 no-effect refusal. The indexed text was not separately read in that original negative. Source trace shows an empty page returned false from `budget.add`, stopped the loop and generated a nonempty budget notice. The second failure is a probe expectation error: the real two-page PDF already retains text/export correctly but uses the established **versioned**, not opaque, extraction identity. The corrected positive still requires authoritative/matched provenance. Original ZIP/log/JUnit remain retained; no historical bytes are rewritten.

## Candidate behavior

The existing PDF/DOCX/CSV native parsers distinguish an empty unit from budget exhaustion and refuse to manufacture marker-only source text. PDF counts visited pages; DOCX counts paragraphs/table rows so a partial table does not look complete. CSV remains streaming: when stopped by the budget, its notice gives a visited count and explicitly leaves the remaining count unknown instead of scanning an unbounded/malformed tail. The shared add contract and existing paragraph/table ordering remain. A real TXT/PDF quoting the exact budget sentence remains valid source; there is no content-string censorship rule.

The existing global extractor revision advances4→5. **All versioned v4 extractions, including unaffected formats, require re-ingestion before qualifying as current through the strict revision matcher.** This is the established invalidation mechanism, not a new per-format version engine. Manual opaque revisions retain exact-match behavior. No old prefix is stripped or accepted as current. Ten current-version test-seed modules use a lazy version-aware fixture helper; foreign scope, stale digest, malformed/opaque and identity-conflict controls remain. The historical ev4 parameter label in one test stays for case-identity continuity, but its current fixture follows the runtime revision.

The parse cache remains process-local and unchanged; a new application worker is required to load the repair and starts with an empty cache. No owner application restart, data rewrite, deletion, migration, live re-ingestion or provider operation has been performed. An old-code rollback will not certify new-version extractions automatically. Operator rollout/re-ingestion and mixed-worker qualification are separate from these controlled tests.

## Verification plan

The full existing extraction-refusal file now has23 cases, including real PDF/DOCX/CSV blank-prefix/no-text and genuine quoted-marker twins. The complete budget/versioning file has16 cases, including zero-budget no-marker, honest cutoff/partial-table notices and previous-version refusal. Its existing real-LanceDB update control retains real persistence but uses the same controlled embedding leaf as document-export tests; it no longer needs a model download or a fastembed-wheel skip. No embedding quality is claimed.

A hosted-only comparison runs complete producer, budget and affected source/continuation cohorts on frozen main2d16f56c166b and the candidate. The same carried test code runs on both; freshness fixtures resolve the runtime's own current prefix (baseline4/candidate5), so inputs are intentionally not byte-identical revision strings. Runtime implementation is never copied into baseline. Compare exact case IDs, new failure/error IDs and skip IDs, retaining original raw JUnit/logs. Require all23 producer and16 budget candidate cases to pass, irrespective of selected-baseline failures elsewhere. Reuse the existing worker-local network guard; no new network/policy engine. Four pure CI metadata preservation/negative functions passed locally after materializing omitted sparse metadata; no app imports/tests/databases ran locally. Hosted results remain pending.

The full budget file is added as a distinct permanently gated isolated CI step with all three additive/order ledgers registered. Prior commands, environments, order, timeouts, required lanes and the all-success aggregate are preserved. All17 final exact-head trusted checks, source/evidence/current-main integration and review are required before merge.

## Limits

Native fallback only; optional Docling is disabled in controlled source cases. No OCR, arbitrary layout/table/order fidelity, provider extraction, model grounding, browser, production rollout, PostgreSQL/multiworker/soak or whole-app completion. Existing malformed-CSV fallback behavior outside these controlled inputs is not qualified by this packet. Preserve all143 original claims/18 goals/historical111of123 and app_complete:false.

## First hosted candidate result and next negative

Executed source e87fc872a0a3, run46998999710/job143886130013: producer74/74 and budget16/16 pass. Frozen main passed68/74 and9/16 respectively. Both source cohorts pass51/54 with the same three failure IDs; retained traces identify unavailable offline FastEmbed weights during source fixture storage. No errors/skips, identical case IDs. Raw artifacts remain retained; the green comparison is not a whole-app pass.

Source review then identified an unmeasured shape: joining multiple empty or whitespace-only CSV/DOCX cells introduces separator text even without cell content. Four additional public upload/refusal twins are carried into both runtimes, with complete producer-file expected count27. This commit changes tests/comparison expectation only; runtime remains e87. Their failure or success must be measured before any additional runtime repair. Genuine punctuation/nonempty content must remain accepted.

## Prepared source-fixture portability follow-up

The three identical source-cohort failures occur before the claimed restart/source continuation boundary because fresh child interpreters do not inherit the parent embedding monkeypatch and offline weights are absent. A prepared test-only follow-up explicitly enables the existing deterministic384-vector embedding leaf in each scratch child; the same worker is carried to both compared runtimes. Real parser/LanceDB/SQL/identity/answer/restart consumers remain. Authentication and structured model response stay controlled as already disclosed. No embedding quality, model availability or new product result is inferred. This preparation has not been executed; retain the e87 three-failure record unchanged.

Two prepared positive twins also upload/read/export genuine single-cell pipe content in CSV/DOCX. They guard against a future shortcut that strips separator-looking source text rather than checking actual cells before formatting. The prepared full producer-file count is29; the in-flight698 negative remains at27 and is not relabeled. No prepared result is claimed.

Three prepared real-container low-budget controls also cover whitespace-only first CSV records/PDF pages/DOCX paragraphs. Empty-string controls alone do not prove whitespace leaves room for later source. The prepared complete budget-file count is19; prior16-case results remain labeled16, and no unexecuted19-case pass is claimed. The shared budget add contract remains unchanged.

The prepared worker also installs and self-checks the existing Python non-loopback transport guard in every mode, rather than only the coordination mode. Parent pytest socket patches cannot cross exec. The sole parent harness consumer was traced; real loopback APIs remain allowed. This is test-only Python transport fencing, not kernel/native telemetry instrumentation or a production network-policy change. No new result is inferred until the hosted worker executes.

## Measured separator-only negative and repair candidate

Source69817c602, run47001147959/job143893813591: candidate producer74/78, exactly four new empty/whitespace-cell cases fail; each returned200 with chunk_count1 instead of typed422. Budget16/16 stays passed and sources51/54 retains the same three offline fixture failures. Baseline producer68/78/budget9/16/sources51/54. Original artifact15671211511 and full failures retained; no historical bytes changed.

The successor checks original CSV/DOCX cell strings before inserting separators and skips whitespace-only native pages/paragraphs without spending the text budget. It preserves original nonblank strings, including literal pipe content, and still counts every visited unit for honest notices. Shared budget.add is unchanged. This joins the prepared29-case producer/19-case budget controls and explicit scratch child embedding/transport seams. Extractor revision5 remains the unreleased candidate revision over main4; no version5 rollout is claimed. Hosted successor results remain pending.

## Final controlled source result

Executed0ea5ee751, run47003817913/job143903380447, artifact15671069160: producer80/80, budget19/19 and sources54/54 pass. Complete producer-file29 and budget-file19 controls pass. Frozen main2d16 under the same carried controls passes70/80,9/19 and54/54 respectively. Candidate153/153 versus baseline133/153; all case IDs match, no errors/skips,20 measured extraction failures repaired. The carried deterministic child embedding seam fixes fixture portability on both compared runtimes; previous51/54 originals remain retained rather than relabeled.

Raw JUnit counts and case identities were independently inspected. Public derivatives, originals mapping,28 source and66 artifact locators are recorded in `docs/acceptance/evidence/document_native_empty_units_0ea5ee751/`. Runtime remains byte-identical to executed0ea under the evidence commits. Final delivery/current-main/17required checks/review remain pending. No broad app/model/production acceptance is implied.

## Current-main integration follow-through

Mainb23440f10211 contains accepted employee1128 and reference1136. Integration conflicts are four additive CI metadata files only: preserve every main command/environment/setup/order and add the same native-budget step once. Four existing pure CI preservation/negative functions pass. Document-family source blobs are unchanged except those four metadata files; full backend changes with accepted parent code. Original0ea153-pass evidence remains actual0ea, with fresh integrated diagnostic/final17 pending.

## Integrated-source qualification

Actual9010a52d70ed aftermainb234 join, run47009716171/job143924100669:153candidate passes (80producer,19budget,54sources) versus133baseline; samecaseIDs,no errors/skips,completefiles29/19. Fresh raw JUnit independently checked. Original0ea and all negatives stay separate. Evidence-only delivery edits preserve executed901 backend/.github trees; fresh17andfinalreview still required.
