# Review a supplier bill against receiving records

Start with one supplier invoice, the purchase order and the receiving record. Ask the employee to compare the three, show the arithmetic and leave any differences for review. Keep posting and payment outside this first run.

## Worked example

A supplier billed two units at CAD 50 each, with no freight. The warehouse received two units against the same order. The invoice separately states CAD 13 in tax and a total of CAD 113. These are synthetic amounts copied from the example invoice. No tax rate is inferred.

| Evidence | Expected review |
| --- | --- |
| Two units received and CAD 13 added to CAD 100 | Show CAD 113, including the stated tax |
| CAD 100 already includes CAD 10 of tax | Show CAD 100 and identify the included tax |
| Only one unit received | Request corrected evidence before completing reconciliation |
| The invoice says “tax 13” with no indication of amount or rate | Ask what the field represents |
| The invoice states CAD 114 but the components add to CAD 113 | Hold for review and identify the unexplained difference |

## Review a Zoho supplier bill in one action

In Assignments, select **Let the employee decide the next supported work**, then **Add a connected read**. Choose **Books · Review supplier bill** and **Answer only (no document)**. Selecting a read lets the employee use that operation for this assignment. Opening the list does not fetch any business records.

For a review using only Zoho records, leave all files unchecked. Choosing a connected read clears the automatic first-file selection, including the onboarding sample. Files you explicitly checked stay selected. Adding a spreadsheet creates a separate step and can make **Recheck records** unavailable.

For a dedicated read-only test setup, use the [bill read permission](https://www.zoho.com/books/api/v3/bills/) `ZohoBooks.bills.READ`, [order read permission](https://www.zoho.com/inventory/api/v1/purchaseorders/) `ZohoInventory.purchaseorders.READ` and [receipt read permission](https://www.zoho.com/inventory/api/v1/purchasereceives/) `ZohoInventory.purchasereceives.READ`. Access to WorkDrive alone does not cover these records. Atom’s default Zoho connection requests broader access. An administrator can set `ZOHO_OAUTH_SCOPES` to the three comma-separated permissions in an isolated setup before starting Atom and connecting Zoho. Reconnecting a shared setup can replace the permissions other Zoho integrations use.

If Atom says the connected read could not be planned, it has not read the records. Check **Settings → AI** and try a model suitable for selecting business records. A successful connection test alone does not establish that capability. You can use an approved API model if the local model is unsuitable. Return to the draft and start again once Atom confirms the first submission was cancelled. If the original submission still needs confirmation, check it before retrying.

**Check model fit before using real records.** Try the [two synthetic planning cases](../getting_started/run-with-ollama.md#check-a-model-before-connecting-business-records) first. A useful employee should act on the identifiers you supply and ask for just the missing one. Compare another approved model if it guesses or keeps asking for information you already gave it.

In a December 2026 check, Atom used the same fictional supplier request with and without receipt ID `11`.

| Model tested | All IDs supplied | Receipt ID missing |
| --- | --- | --- |
| Llama 3.1 8B | Selected the correct records | Proposed an incomplete read |
| Qwen2.5 Coder 14B | Asked for IDs already supplied | Asked for the receipt ID |
| DeepSeek V4.1 Flash | Selected the correct records | Asked for the receipt ID |

These are two planning examples. They do not establish a general model ranking. In separate Assignments API checks with only DeepSeek Flash allowed, Atom also verified the CAD 43 example below using simulated records. Giving the missing ID resumed the original assignment. Repeating the submission or answer caused no duplicate reads. These checks used no live accounting records. For hosted models, confirm [provider terms and data permissions](LLM_PROVIDERS.md#opencode-go-and-other-subscriptions) before sharing business information.

Include the exact record IDs in your objective. For example, try this wording with your own IDs.

> Review supplier bill 501 for organization 123 against purchase order 601 and receipt 11. Report the total and sources. No posting.

Start the assignment. If Atom asks for a missing receipt ID before any lookup, choose **Review question** and answer in the same assignment. You can type the ID without attaching a spreadsheet. For example, enter “Use receipt 11” with the correct internal ID. Atom can then use that answer to look up the records you authorized. The answer identifies a record. Only the retrieved records support the comparison.

If Atom says no configured model meets the requirements for selecting records, open **Settings → AI** and enable a suitable model approved for this data. Try the fictional request above with and without the receipt ID before using real records. A model can recover after a follow-up question and still fail the initial planning check. Keep the original quality threshold in place.

With one connected read and no files selected, Atom can also ask this question when the model skipped one required field. Check the field against the original request, even if you already supplied it. Atom discards the incomplete lookup and checks a fresh plan after you answer. A missing field does not excuse invented or extra arguments. If the plan fails those checks, Atom stops before reading records.

For a successful comparison, expand **Verify sources** beside the amount to check the bill, order and receipt IDs. For a new comparison, check **Item subtotal**, **Freight** and **Tax added** or **Tax included**. For example, CAD 35 in items and CAD 5 freight with CAD 3 added tax gives CAD 43. If CAD 3 is already included, the same subtotal and freight give CAD 40. The breakdown uses the stated amounts and does not determine whether a tax rate applies. Older results may show only source IDs and versions. If a version is unavailable, check the current record in Zoho before relying on the result. For an answer-only assignment with one authorized review and calculation, **Completed** means Atom verified the comparison against the returned records. It does not mean anyone approved, posted or paid the bill. A requested document or other required work needs separate verification.

If [Zoho Books](https://www.zoho.com/books/api/v3/bills/) supplies a bill-level tax breakdown, check it against the stated tax total. For example, CAD 1.75 and CAD 1.25 explain the CAD 3 already shown. Count that CAD 3 once. A one-cent difference requires review even when the final invoice total looks right.

Atom can compare a simple list of distinct tax names and amounts. It leaves duplicate names, extra fields in the breakdown and nonzero line-level taxes for a reviewer. Open the source bill for the original labels. The comparison does not decide which taxes are recoverable.

### Correct a mismatch

**When a bill line has no item link**, open the original bill and check the line number Atom identifies. Ask the reviewer whether it represents a separate charge such as freight or merchandise that needs an inventory link.

For example, a USD 125 bill exceeds a USD 100 order by USD 25. An unlinked line for USD 25 explains the arithmetic. The reviewer still needs to confirm what the charge covers and whether it was authorized.

- For a separate charge, keep it out of received quantities. If the bill already includes freight in its subtotal, avoid adding it again. Leave a legitimate variance for manual review.
- For merchandise, ask the record owner to check the item link. After a source correction, add a **Correction note** and choose **Recheck records**.

A supervisor can add a **Review note** and choose **Record review** on an eligible failed read. Include what you checked and your decision for that bill. Atom records the reviewer, time, and note on the original attempt. The assignment stays unreconciled and recording a review makes no request to Zoho. Use **Recheck records** after correcting the source.

Expand **Read history** to see the original failed attempt. When both totals use the same currency and Atom can verify the amounts, the entry shows the bill total, order total, difference and unlinked line amount. **Unreconciled** describes that attempt, even after a later recheck succeeds. If figures are missing, compare the original records directly.

For an unlinked line with source arithmetic, expand **Verify records** in that attempt to compare the bill, purchase order and receipt IDs with the original records. Check the recorded versions before relying on the amounts. **Version unavailable** means the attempt has no version for that record. Older attempts may have no saved references. Opening this list reads the saved attempt and does not fetch current Zoho data.

Check the billing status on each [Zoho Inventory receipt](https://www.zoho.com/inventory/api/v1/purchasereceives/). A receipt can be fully received and only partly billed. For a whole-order comparison, Atom leaves partial billing for review even when the quantities add up.

- **Billed** — Check that the receipt links to the bill you selected.
- **Unbilled** — A receipt without bill links can support a comparison before posting. If a receipt line already points to a bill, ask the record owner to reconcile the status and links.
- **Partially billed** — Identify the quantities covered by each bill before proceeding. Keep the original records for review.

Check the unit on each delivery before combining quantities. In [SI notation](https://www.nist.gov/pml/special-publication-811/nist-guide-si-chapter-4-two-classes-si-units-and-si-prefixes), `mg` means milligrams and `Mg` means megagrams. Atom holds this mismatch for review even when the numbers agree. Confirm the units with the record owner before correcting a source. Atom does not convert these quantities.

Two deliveries can contain the same product. Check the **line identifiers** before adding the quantities. For example, if two receiving records each show five units but repeat the same line identifier, ask the warehouse to confirm that both deliveries occurred. A total of ten on the bill is insufficient evidence on its own.

Atom checks repeated line identifiers within a [bill](https://www.zoho.com/books/api/v3/bills/), within a [purchase order](https://www.zoho.com/inventory/api/v1/purchaseorders/) and across the selected [receiving records](https://www.zoho.com/inventory/api/v1/purchasereceives/). Each type of record is checked separately. When a source omits line identifiers, verify delivery references manually. This comparison covers only the records you select. It cannot rule out another bill elsewhere in Books.

When the source supplies a line link, follow it all the way back to the product. A bill line must point to the corresponding purchase order line. A receiving record that names a bill line must point to the same product and account for the quantity received. For example, deliveries of four and six units can both refer to the same ten-unit bill line. If the second delivery links five units to that bill line, investigate the missing unit before accepting the comparison.

Check the item subtotal before freight. For example, ten units at CAD 3.50 add up to CAD 35. If the bill or purchase order in Zoho lists a different subtotal, Atom asks for review even if the final bill total matches. Check the quantities, rates and whether prices include tax. If the supplier uses a different subtotal convention, ask the record owner to explain it before proceeding. Keep the original figures with the explanation.

When the [purchase order](https://www.zoho.com/inventory/api/v1/purchaseorders/) lists bills or deliveries, check those links too. This review covers one bill for the whole order. The linked bill must match the selected bill, and the delivery list must include exactly the receipts you selected, in any order. An empty list, duplicate, voided record or conflicting link needs review. If Zoho omits a list, Atom cannot confirm that link from the order. For orders billed in parts, reconcile the individual bills separately.

For a full match, check the received quantity on each [Zoho purchase order](https://www.zoho.com/inventory/api/v1/purchaseorders/) line when provided. If the order lists 2 kg and linked receipts add up to 2 kg but the order reports only 1 kg received, check the discrepancy with the receiving team. A partial delivery may be legitimate. Keep the comparison open for review until the source records agree.

When a [Zoho receipt](https://www.zoho.com/inventory/api/v1/purchasereceives/) states a total quantity, compare it with the lines on that receipt. For example, if two deliveries contain 0.75 kg and 1.25 kg, the second receipt should show 1.25 kg. The combined 2 kg belongs to the order. Atom requests review when the stated receipt quantity is invalid, differs from its lines or combines different units. If the total is absent, Atom checks the individual lines.

For a whole-order Zoho comparison, check the tax amount, whether tax is included, freight and total on both records. Atom holds a difference in any of these fields when the order supplies it. A missing order amount remains unconfirmed. A stated zero counts as a figure to compare.

For example, a CAD 43 bill and a CAD 43 order can still disagree. If the order lists CAD 5 tax and CAD 3 freight while the bill lists CAD 3 tax and CAD 5 freight, ask the record owner to explain the difference. Keep the original documents and the explanation. If the difference is legitimate, leave the case for manual review. Only correct a source that is actually wrong.

For manually supplied invoice evidence, Atom checks an explicit `item_subtotal`, `sub_total` or `subtotal` against the line items. If no subtotal is supplied, the displayed item subtotal is calculated from the lines.

If a single connected read fails, check the reason under **Check source records**. Compare the original bill, order and receiving records. For example, if the components add to CAD 43 and the bill says CAD 44, investigate the unexplained dollar before accepting a correction.

Check the bill links on each [Inventory receipt](https://www.zoho.com/inventory/api/v1/purchasereceives/). A receipt for the same order can belong to a different bill. If the receipt lists several bills, review the allocation manually. If it is marked billed but lacks a bill link, ask the record owner to confirm the allocation. A receipt with no billing information can support the quantity comparison but cannot establish which bill used it.

A matching bill ID and amount can still hide a conflict. If the receipt lists a supplier, currency or purchase order on the linked bill, compare those details with the original records. For example, a receipt referring to USD 43 needs review if the Books bill says CAD 43. Confirm the correct record with the supplier before rechecking.

When a [receipt lists a linked bill total](https://www.zoho.com/inventory/api/v1/purchasereceives/), compare it with the **full original total** in Books. A payment changes the outstanding balance. For example, a CAD 43 bill with CAD 2 left to pay should still show a linked total of CAD 43. If two deliveries refer to the same bill, check each reference against CAD 43. Do not add the references together.

Check the supplier’s **bill number** as well as the internal **bill ID**. When both records include a bill number, Atom asks for review if the numbers differ, even when the IDs and totals match. For example, keep `A-001` distinct from `A-1`. If a number is missing, compare the original supplier invoice with the linked record before relying on the result.

A missing total field leaves the other checks in place. A blank, invalid or conflicting total needs review. Compare the bill ID and amount in both apps before rechecking.

If the receipt or its linked bill was voided, find the replacement record before continuing. Keep the old record ID with the reason for the change.

Once the record owner has corrected the evidence at the source, you can add a **Correction note** before choosing **Recheck records**. Briefly describe what changed, for example “The second delivery was missing from the order. The receiving team linked it.” Leave out sensitive details. The note is optional and limited to 300 characters. People who can view the assignment can see the note, reviewer ID and time under the failed attempt in **Read history**. The original receipt stays unchanged.

Choose **Recheck records**. Atom reads the same IDs again on the same assignment. If an ID itself was wrong, start a new review with the correct IDs. The recheck does not edit the source or post a bill.

If a recheck still fails, compare the latest failure with the earlier one. Each note stays with the attempt it explains. When no rechecks remain, fix the source records and start a new review. Keep the earlier assignment ID with the new review for reference.

Expand **Read history** to distinguish the earlier failed attempt from the new one. Each has its own operation ID. For new reviews, the failed attempt also identifies a mismatch in the bill’s tax breakdown, the bill total, either subtotal, or the order’s tax amount, tax inclusion, freight or total when Atom detected one of those discrepancies. Use the failed entry to see whether to check a line identifier, the link from the bill to the order, the link from a receipt to the bill, or a voided record. Earlier attempts and other failure types may show only the status and ID. Keep the original source documents and correction notes for the exact figures. A successful read confirms access to the record. Check the calculation and sources separately before approving any business action.

### Calling the action directly

Use the registered read action `connected.books.review_supplier_bill` with one [Books bill](https://www.zoho.com/books/api/v3/bills/), one [Inventory purchase order](https://www.zoho.com/inventory/api/v1/purchaseorders/) and the [receipts](https://www.zoho.com/inventory/api/v1/purchasereceives/) that cover that bill. Use the internal record IDs. The example below uses synthetic IDs.

```json
{
  "organization_id": "99",
  "bill_id": "11",
  "purchaseorder_id": "22",
  "receive_ids": ["33", "44"]
}
```

Review the amount, currency and item quantities alongside the source IDs and available versions. If the order shows 2 kg and the receipts show 0.75 kg and 1.25 kg, the quantities agree. If the second receipt shows only 1 kg, investigate the outstanding 0.25 kg. Check for a missing delivery before changing a record.

A review request means Atom could not establish a match. Check the cited discrepancy, correct the selected IDs or source records and run a new review. A match applies only to the supplied records. It does not establish that the supplier was paid, determine tax eligibility or authorize a payment.

## Preparing evidence from accounting and inventory systems

For a Zoho pilot, compare the [Books bill](https://www.zoho.com/books/api/v3/bills/) with the [Inventory purchase receive](https://www.zoho.com/inventory/api/v1/purchasereceives/) and the original order. Check the organization, vendor, order, item, unit and currency before comparing quantities. Stock on hand can reflect unrelated transactions. Use the receipt for this order.

Start with the purchase order number on the bill and locate its internal ID. Use `connected.inventory.get_purchase_order` with `organization_id` and `purchaseorder_id`. The [Zoho Inventory order lookup](https://www.zoho.com/inventory/api/v1/purchaseorders/) requires `ZohoInventory.purchaseorders.READ`. Confirm the vendor and the ordered quantities and rates. Keep the order's cumulative `quantity_received` separate from individual receipts. Adding them together can double-count a delivery.

For each delivery, use `connected.inventory.get_purchase_receive` with the organization ID and receipt ID. The [Zoho purchase receive API](https://www.zoho.com/inventory/api/v1/purchasereceives/) requires `ZohoInventory.purchasereceives.READ`. Check the returned purchase order, receipt status and line items. A receipt may still be in transit. A successful lookup confirms that Atom read a record, not that goods arrived. Use `connected.books.get_bill` separately with the organization ID and bill ID.

The comparison checks supplied organization, vendor, order, item ID, SKU, unit and currency for conflicts. It also compares the order and invoice unit prices when both are supplied. The reconciliation result lists the fields it could compare in `data.compared_fields`. An omitted field has no cross-record confirmation. Check it before approving any bill.

## Review several items on one order

Supply the invoice, order and each receipt as separate records with the same purchase order ID. Each needs a list of line items. Match the exact item IDs across records. The lines can arrive in any order.

| Item | Invoice and order | Received | Amount |
| --- | --- | --- | --- |
| A | 2 kg at CAD 10 per kg | 2 kg | CAD 20 |
| B | 3 cases at CAD 5 per case | 3 cases | CAD 15 |

The two amounts add to CAD 35. With CAD 5 freight and CAD 3 separately stated tax, the expected invoice total is CAD 43. The review keeps kilograms and cases separate and shows each line in invoice order.

Use one line per item ID on each document. An item repeated within one receipt, an incomplete delivery or goods still in transit require review. Multi-line reconciliation produces a comparison only. It cannot create a bill.

### When an order arrives in several deliveries

Select the verified invoice, order and primary receipt by their exact step IDs. In the work request, list only the other confirmed receipt steps in `additional_receipt_steps` (up to 32). Each receipt needs its own unique `receive_id`. Include the source version when available. Keep unrelated receipts and alternative versions of the same record out of the selection.

For example, if two receipts show 0.75 kg and 1.25 kg of the same item, check that the matched quantity is 2 kg. Open `receipt_contributions` in the calculation result to see which quantity came from each receipt. Compare each ID and version with the source before relying on the total. If a receipt is missing or wrong, correct the selection or the source, refresh the evidence and rerun the comparison. Retain the earlier result for review.

### Preparing the records

For individual lookups or manual review, use the original records to verify the mapping. Match the organization's ID and the order's `purchaseorder_id` to the receipt before using that ID as `po_id`. For each item, use the order's `quantity` and `rate` as ordered quantity and unit price. Use the individual receipt's `quantity` as `received_quantity` only after confirming delivery. Check that the item, unit and price agree across sources. Preserve the original records and flag discrepancies or adjustments for review.

The input format uses `line_items` with `item_id` and `unit` on every line. Invoice and order lines require `quantity` and `unit_price`. Receipt lines require `received_quantity` and the receipt must be marked received. Include freight, currency and the stated total on the invoice. Keep line-level discounts, adjustments or tax allocations for separate review.

The combined action has been tested with simulated provider responses. Live verification with both Zoho services is outstanding.

## Preparing questions for the accountant

Keep the source documents, the proposed account, the amount charged as tax, any corrections and the reason for each decision. Distinguish the supplier's figures from a proposed accounting or tax treatment. Identify missing information about business use, jurisdiction, registration and reporting period. Ask the reviewer to confirm the treatment against current guidance before applying it.

A matching total does not establish deductibility, eligibility for a tax credit, payment status or permission to post. Review any proposed bill separately.

### Prepare a note for review

After a successful supplier comparison, expand **Verify sources** and then **Accountant review note**. Select the text and copy it into your review file. The note uses the figures and references already displayed in the assignment. Opening it makes no new request. Older results without a breakdown need a new comparison.

For example, suppose the invoice shows CAD 100 for two units plus CAD 13 labelled “tax”. The reviewer can trace the CAD 113 total to the source records. Leave the tax type and any proposed credit open until the supplier's documentation and business use are clear. For a Canadian purchase, check the [CRA's input tax credit guidance and supporting document requirements](https://www.canada.ca/en/revenue-agency/services/tax/businesses/topics/gst-hst-businesses/calculate-prepare-report/input-tax-credit.html) for the relevant period. Use the applicable authority for other jurisdictions.

Complete the open questions in your review file. If a source changes, keep the original note, record who corrected what and why, and compare the new result with the original. Copying a note does not record a decision in Atom or update Zoho.
