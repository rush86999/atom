# Prepare a document and a reply for review

Run the [sample workspace](quick-start.md) first. In **Assignments**, select
**Sample Quote Analyst** and **sample_quote.csv**. Choose **Document + total
reply**. This creates two separate downloads. Atom does not select a recipient,
attach the document or send a message.

## Check one item in a report

1. Enter an objective such as “Summarize equipment expenses for the laser nozzle pack.”
2. Select **Sum source rows** and **Sum Price**.
3. Change **All rows** to **Item** and enter `Laser nozzle pack` exactly.
4. Start the assignment. Check that the result shows one matching row and
   **340.00 USD**. Download the document and compare it with the reply draft.

The objective describes the job. The selected column and exact value control
which rows count. Capitalization matters. A sum includes every matching row,
including duplicates. An unmatched sum waits for clarification. Selecting
**All rows** on this sample gives **232,990.00 USD**.

Use the same approach for a department expense report or a project total.
For a record count, choose a regular document and **Count rows**.

## Prepare a quote from a price sheet

Choose a source that contains approved selling prices for a single unit.
You decide which sheet and price basis apply. Atom cannot establish that a
price is approved for a particular customer from an item match alone.

1. Enter “Prepare a quote for two laser nozzle packs.” Select **Quote line items**.
2. Turn on **Use prices from selected source**. Map item to **Item**, price to
   **Price** and currency to **Currency**.
3. Enter `Laser nozzle pack`, quantity `2`, unit `each`, price basis `contract`
   and currency `USD`. For this example use freight `20.00` and tax amount
   `88.40`. These are sample inputs. Enter the applicable amounts for your work.
4. Start the assignment. Expand **Price source** and compare the sheet,
   price column, row **6** and revision with your source.
5. Check the document for **680.00 USD** in goods plus freight and tax.
   The document and **Download draft** should both show **788.40 USD**.

The lookup needs a unique exact match for each item. If more than one row
matches, confirm which entry applies before preparing another quote. If the
currency differs, verify the source and terms. If the workbook changed,
select the current version and check the mapping again. Keep the earlier
assignment as a review record.

### When a price has a status or validity period

With **Use prices from selected source** enabled, Atom checks each selected
row before preparing either download. A **Price Status** or **Price State**
column must say `Active`, `Current` or `Approved` on that row. A blank,
missing or unrecognized price status pauses the calculation. If both columns
exist, both must pass. Capitalization is ignored, and headers such as
`Price_Status`, `Price-Status` and `PriceState` work too.

A general **Status** column can describe something else, such as fulfillment.
Atom pauses for `Inactive`, `Expired`, `Retired` or `Superseded` there.
A sheet without these columns still works.

An approved rate can still be out of date. Atom checks these columns against
the **UTC calendar date when it calculates the quote**. Both endpoints count.
For example, a rate valid until 30 June is usable on 30 June UTC.

| Date | Recognized headers |
| --- | --- |
| First day | Price Valid From, Price Effective From |
| Last day | Price Valid Until, Price Valid To, Price Effective To, Price Expiry Date, Price Expiration Date |

Use `YYYY-MM-DD` or an Excel date without a time of day. If a recognized
column exists, fill it in for every selected row. An unreadable or conflicting
date needs review. For an open-ended price list, omit the end column.

Open **Price source** on the result to review a dated rate. **Checked on**
shows the UTC day Atom calculated the result. Match each row number to the
source and check its **From** and **Through** dates where supplied. These
dates describe the rate. They do not set a deadline for accepting the quote.
Reopening a saved result shows the original check. It does not refresh prices.

When a saved rate has passed its **Through** date, look for a warning
beside the downloads. For example, if the rate runs through June 30,
the warning starts July 1 UTC. Compare the flagged row with the current
workbook before using either the document or the draft. Atom keeps both
downloads available so you can audit the original calculation.

The warning uses your device’s UTC date and saved row dates. It cannot
detect a price change in the original workbook or a cutoff that was never
recorded. A result without a warning still needs review.

Check customer terms, local cutoffs and any other date fields yourself.
Atom does not infer what a generic **Date** column means. A downloaded
quote can go stale. Recheck the source before sending it.

If a rate has expired, confirm the replacement with the source owner and
select the updated source for a new assignment. Keep the paused assignment
for comparison. An active and an expired row for the same item still require
clarification because the item match must be unique.

### Supply a manual price

To supply a price yourself, turn off source pricing and enter the unit price.
A manually entered price has no verified workbook row. Review both downloads
before using either outside Atom.

### When a price column names the currency

A service catalog might have **Code** and **EUR hourly rate** with no
separate currency field. Select those two columns, choose the option for
no currency column, enter **EUR**, and confirm it applies to every selected
service. For two hours at 28.50 EUR per hour, check for 57.00 EUR before
tax or additional charges. Atom does not convert currencies.

Use the row currency when the sheet provides one. If the header or selling
terms are ambiguous, check with the source owner before confirming.
**Price source** records the confirmed currency alongside the row and
revision. For formulas, Atom reads the saved result. Recalculate and save
the workbook first if the inputs may have changed. To correct a quote,
start a new assignment against the intended revision and retain the old
one for comparison.
