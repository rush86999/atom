# Second local model on the same synthetic procurement case

Both runs used the procurement fixture and runtime source `6ff5cb36ccfe113402533dc0fbe885c4604d2198` in separate scratch databases. The second run used the installed `ollama/llama3:8b` model, loopback networking and no cloud credentials. The original fixture and expected results match byte for byte. This is a repeat of a controlled synthetic case, separate from the original registered held-out workbook.

The durable decision log recorded four accepted response identities for `ollama/llama3:8b`. It calculated the expected quote of USD 102.70 and stopped in waiting state. The receiving wait referenced PO-58429 but named the supplier `sup-4415` as the responding party. The stated task calls for warehouse confirmation. No reply was injected into that wait, the USD 176.40 reconciliation did not complete, and this model did not pass the full case. The prior `ollama/llama3.1:8b` run named the warehouse and completed the two-result workflow.

The trial identifies a recipient-grounding failure to carry into the current-source work. It does not establish provider cost, general model quality, or graduation qualification. Both original scratch worlds are retained. No outbound send or payment occurred.
