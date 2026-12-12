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

## Preparing evidence from accounting and inventory systems

For a Zoho pilot, compare the [Books bill](https://www.zoho.com/books/api/v3/bills/) with the [Inventory purchase receive](https://www.zoho.com/inventory/api/v1/purchasereceives/) and the original order. Check the organization, vendor, order, item, unit and currency before comparing quantities. Stock on hand can reflect unrelated transactions. Use the receipt for this order.

For a read-only lookup in Atom, use `connected.inventory.get_purchase_receive` with the organization ID and receipt ID. The [Zoho purchase receive API](https://www.zoho.com/inventory/api/v1/purchasereceives/) requires `ZohoInventory.purchasereceives.READ`. Check the returned purchase order, receipt status and line items. A receipt may still be in transit. A successful lookup confirms that Atom read a record, not that goods arrived. Use `connected.books.get_bill` separately with the organization ID and bill ID.

The comparison checks supplied organization, vendor, order, item ID, SKU, unit and currency for conflicts. It also compares the order and invoice unit prices when both are supplied. The reconciliation result lists the fields it could compare in `data.compared_fields`. An omitted field has no cross-record confirmation. Check it before approving any bill.

This example covers one normalized quantity and unit price. Keep separate lines, partial deliveries, credits and discounts visible to the reviewer. Do not collapse an entire multi-line bill into a single unit price. The reconciliation check operates on supplied evidence. Live retrieval from both Zoho applications still needs end-to-end verification.

## Preparing questions for the accountant

Keep the source documents, the proposed account, the amount charged as tax, any corrections and the reason for each decision. Distinguish the supplier's figures from a proposed accounting or tax treatment. Identify missing information about business use, jurisdiction, registration and reporting period. Ask the reviewer to confirm the treatment against current guidance before applying it.

A matching total does not establish deductibility, eligibility for a tax credit, payment status or permission to post. Review any proposed bill separately.
