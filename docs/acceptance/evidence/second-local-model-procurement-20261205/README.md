# Second local model on the same synthetic procurement case

Both runs used the procurement fixture and runtime source `6ff5cb36ccfe113402533dc0fbe885c4604d2198` in separate scratch databases. The second run used the installed `ollama/llama3:8b` model, loopback networking and no cloud credentials. The original fixture and expected results match byte for byte. This is a repeat of a controlled synthetic case, separate from the original registered held-out workbook.

The durable decision log recorded four accepted response identities for `ollama/llama3:8b`. It calculated the expected quote of USD 102.70 and stopped in waiting state. The receiving wait referenced PO-58429 but named the supplier `sup-4415` as the responding party. The stated task calls for warehouse confirmation. No reply was injected into that wait, the USD 176.40 reconciliation did not complete, and this model did not pass the full case. The prior `ollama/llama3.1:8b` run named the warehouse and completed the two-result workflow.

The trial identifies a recipient-grounding failure to carry into the current-source work. It does not establish provider cost, general model quality, or graduation qualification. Both original scratch worlds are retained. No outbound send or payment occurred.

## Live retest on the recipient repair

Source `dd5c1854` used the same input and expectation files, a fresh scratch database, and the same `ollama/llama3:8b` pin. The decision log recorded three accepted transport identities. The model emitted a different invalid proposal this time: it asked supplier SUP-4415 about item FILTER-2842 and claimed that inquiry blocked quote calculation. Atom rejected the proposal because the quote was already ready and was not the operation that needed the missing fact. The run finished in durable `blocked` state with no receiving wait and neither completed result.

The exact recipient repair remains covered by the controlled regression for the original `receiving quantity for PO-58429` proposal shape. The live retest did not reach that boundary. It exposed a separate need to keep ready independent work moving when a model proposes an unjustified wait. No reply, message, or payment was sent.

## Restart from the saved receiving clarification

Source `730ccd13` produced a durable receiving question, but the initial invocation returned before completing quote work. A new process opened a SQLite backup of that exact assignment and read the original synthetic files through a write-denied fixture root. The first launcher attempt was refused before boot because its scratch root was undeclared. The corrected launcher named only the new marked scratch root.

One public `/advance` request retained the assignment and the original receiving question. The planner correctly selected `CompactEmployeeWorkProposal` for the independent quote. The first served response supplied item value `FILTER-2842` where the schema expected column name `Product`. The repair response chose retain while also returning a work request. The app did not adopt either proposal and no quote was applied. This proves the restart reaches the narrower route and identifies its remaining column-selection problem. The receiving question and original world were preserved.

## Independent quote applied with the original question open

Source `5a1f59d7d` constrained the compact schema to verified column names. On a fresh copy of the same blocked record, the model selected the correct columns, but the server still required a new wait for receiving before the quote. That proposal was refused and no quote applied.

At [`ce8fa5bfd`](https://github.com/rush86999/atom/commit/ce8fa5bfd), the server recognizes the existing open question when it matches the current missing operation, roles, and source identities. The focused gate passed 42 tests, including controls for an absent or unrelated question.

A fresh process loaded a new SQLite backup of the exact original blocked record. One public advance with installed `ollama/llama3:8b` produced one parsed quote request using Product, Units, and Approved Cost. The durable [readback](quote-restart-readback.json) records an applied USD 102.70 quote, the same assignment and receiving question, and a blocked state for the outstanding work. The receiving reply and final reconciliation were outside this restart. The original record and synthetic input files were preserved.

## Warehouse source wakes the saved assignment

On `ce8fa5bfd`, the public source route applied the synthetic receiving record for PO-58429 but settled zero questions. The durable question stored `invoice_reconciliation` as its operation and used “invoice reconciliation” as its display label. The route looked up the display label.

On [`11a45c0b0`](https://github.com/rush86999/atom/commit/11a45c0b0), the same attachment on a fresh copy returned HTTP 200, resolved exactly that question, retained the quote and started model continuation without an advance call. The installed model's full adaptation attempt produced no usable response within the request budget. The invoice reconciliation was not applied, the assignment remained blocked, and replay was not exercised. The focused gate passed 44 tests, including legacy canonical and display-label question controls. This was an immediate local attachment test with synthetic data and no outbound contact.

## Both calculations survive the source-triggered continuation

On [`a5c3cf696`](https://github.com/rush86999/atom/commit/a5c3cf696), compact reconciliation used the matching resolved question, exact PO and invoice identities, and fresh accepted receiving evidence. The focused gate passed 48 tests. The local model returned the typed reconciliation request in 18.4 seconds and the server applied one USD 176.40 reconciliation alongside the original USD 102.70 quote. No separate advance request was issued.

The assignment remained blocked at document rendering. The SQLite clone retained the absolute document output path from the original world, which is outside the cloned office directory. The app refused the write, and the harness stopped before its replay check. This trial proves the two calculated results and source-triggered transition. It leaves final document rendering and replay unqualified. See the [durable readback](warehouse-compact-readback.json).

## Final document and replay in the isolated restart

A fresh database copy at runtime `a5c3cf696` preserved the blocked assignment, receiving question, source evidence and applied quote. Before boot, the harness relocated the requested output path in both saved provenance views into the clone's own office directory. This was the only fixture change. The original database and its output directory were preserved.

Attaching the authorized synthetic receiving record resolved the original question, dispatched one local model request, applied the USD 176.40 reconciliation and completed the same assignment. The standard deliverable download returned a 37,628-byte DOCX containing both USD 102.70 and USD 176.40. Replaying the same source returned already present, triggered zero continuation rounds and preserved every step and the exact downloaded bytes. See the [readback](warehouse-document-replay-readback.json). This is an immediate local-source trial. It does not measure elapsed multi-day waits or real third-party delivery.

## Compatibility with the registered benchmark branch

Integration preview [`deea31296`](https://github.com/rush86999/atom/commit/deea31296) joins #1213 at `70c0d4dbf` and #1220 at `a5c3cf696`. The resolution shares one missing-prerequisite check between prompt selection and validation, using the exact open question to allow independent work. The local Python 3.11 combined gate passed 178 tests. A new isolated copy repeated the one-call warehouse arrival, both totals, completed document download, and inert replay. The accepted quote and original question came from the previous retained record, and the same output-path relocation was made before boot. The [readback](benchmark-procurement-integration-readback.json) concerns the synthetic procurement case, not the original held-out workbook or hosted CI.

## Wrong purchase order followed by the correct record

A fresh isolated copy at `deea31296` first attached a readable, authorized synthetic receiving record for a different purchase order. The route reported the mismatch against the original question, left the question unchanged, and compiled no reconciliation. The correct record then arrived on the same assignment, with the unrelated record still present. Atom resolved the original question and made one model call across both attachments. It completed the same quote and reconciliation and served one Word document. Replaying the correct record preserved its bytes and all steps. This test reused the isolated output-path relocation documented above. [Wrong-order and correct-order readback](warehouse-wrong-order-readback.json)

## Replay after a second backend process starts

After the wrong-order/correct-order trial completed at `deea31296`, its backend stopped. A fresh backend process opened the same database and office directory. The ordinary document download matched the digest captured before shutdown. Reattaching the same warehouse record returned already present. The document bytes, original assignment, all steps, and resolved questions matched the prior state. Model dispatch count was zero in the fresh process. [Restart readback](warehouse-restart-replay-readback.json)

## Abrupt exit while the original evidence question is pending

On `deea31296`, an isolated backend served the saved quote and original open receiving question. The harness killed that owned process before any warehouse attachment. The replacement process served the original assignment, and the entire durable record matched both before and after restart. A synthetic warehouse record then resolved the exact question, caused one model dispatch and completed one reconciliation and document. Replay preserved the steps and document bytes. This uses the same isolated output-path relocation as the previous local tests. [Abrupt-exit readback](warehouse-pending-abrupt-readback.json)

## Freight answer and recovery composition

The [combined preview at 56ca6d650](https://github.com/rush86999/atom/commit/56ca6d650) includes the registered and procurement code plus freight clarification PR #1196. The single test-file conflict was resolved by keeping both regression cases. The combined Python 3.11 selection passed 185 tests, including customer quote calculation after explicit owner freight of USD 11.40 or explicit zero, both with replay. Five fresh-process recovery tests also passed, covering repeated waits, accepted evidence recovery, competing deliveries and a successor crash after claiming continuation. The tests use controlled inputs and transports. The separate actual elapsed-time trial and live third-party delivery are still required.

## Live missing-freight trial did not reach a usable model decision

A fresh attempt on `56ca6d650` used the retained synthetic quote inputs with the freight teaching value omitted. The default local model service could not access its configured model volume. It returned no served result, and the assignment was blocked with no quote or freight question. The alternate loopback service advertised the already-installed Llama 3.1 model but the request exceeded the 330-second client deadline. Durable readback on that isolated trial retained one applied workbook read, a blocked assignment, and no open freight question. The original records remain retained. These runs did not reach the owner answer or replay boundary, so the controlled freight proof remains the evidence for those behaviors.

## Freight question recovered while the model is unavailable

The [combined candidate at bc0c81739](https://github.com/rush86999/atom/commit/bc0c81739) uses scoped quote evidence and the accepted financial term roles to recognize a missing freight prerequisite after a technical model failure. It asks through the existing owner-answer contract when the quote is the single ready operation and no other prerequisite or source is outstanding. Existing freight authority and unknown term metadata keep their normal validation path.

On a fresh copy of the previous blocked run, the public advance route used a deliberately unavailable loopback model endpoint. It saved one freight question, opened the idle interval and retained the original assignment with zero quote steps. The original copy was preserved. Fifty focused tests passed on the integration tree, including unavailable-model cases that accept explicit positive and zero freight once the controlled model returns. This run qualifies question creation during model failure. The live model’s ability to complete the quote after the answer was outside this run. [Durable readback](freight-unavailable-model-readback.json)
