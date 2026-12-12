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

For a department expense report, select rows in one currency. Compare the
reported sum with the subtotal for that currency. If they disagree, Atom
holds the reply for clarification. A quote can have a different pre-tax
subtotal because its final amount includes tax.

## Check the source of a sum or count

Expand **Calculation sources** beside the result. Compare each sheet's
revision and matching row count with the source you intended to use.
For a measurement, check the unit column too. A revision identifies the
saved input used for that run. The workbook may have changed since then.

After a correction, open the original and corrected assignments and
compare their revisions and downloads. If source details are missing,
check the workbook directly before using the result. Atom omits the
section when it cannot match the saved evidence to the selected sources.

## Report a measurement

Use **Document + total reply** and **Sum measurements** when the sheet
records a unit next to each reading. For example, a facilities team can
total energy use for active meters.

1. Choose **Sum Reading** and select **Unit** as the unit column.
2. Enter `kWh` as the expected unit. Choose **Status** and enter `Active`
   to include only active meters.
3. Check the selected rows and compare both downloads. Two readings of
   0.004 kWh should give **0.008 kWh** in the report and in the draft.

Atom checks the exact unit on every matching row. A blank unit or a
different label such as `MWh` holds the calculation for review. Atom
doesn't convert units. Use a sheet without a currency column for this
mode. Only add values that make sense to total, such as energy consumed
during separate intervals.

## Report how many records match

For a training register, select **Document + total reply** and **Count
source rows**. Choose **Status** in place of **All rows** and enter the
exact value `Completed`. Check the selected rows in the report before
using the draft. It states the number of matching rows without including
names or a currency.

Three completed courses for one employee count as three rows. If you need
the number of people, use a source with one record per person. A count
of zero means no rows matched the selected filter. Check the spelling and
capitalization before relying on that result.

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

To supply a price yourself, turn off source pricing and enter the unit price.
A manually entered price has no verified workbook row. Review both downloads
before using either outside Atom.

### Correct a missing price

If one item has no verified price, the whole quote waits. The document
and reply stay pending. Check the exact item code and the approved price
sheet before proceeding.

If the price is in a different workbook, select the corrected sheet in
the open question and choose it for a new quote. This takes you to the
assignment form. Check the item and price columns, currency, quantities,
freight and tax before you start. The new quote uses one source version
for all items.

The earlier run stays in history with its original source. If you no longer
need it, open that waiting run, verify its ID and choose **Cancel**.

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

## Count completed training records

Start with a worksheet like this one. Each row represents one training record.

| Course | Status |
| --- | --- |
| Writing | Complete |
| Painting | Pending |
| Music | Complete |

Upload the worksheet, open **Assignments**, and select the worksheet and
an agent. Enter “Count completed training records” as the objective. Choose
**Document**, then **Count rows**. Set the match column to **Status** and
enter `Complete` exactly.

Start the assignment. Check that the result shows **2 matching rows**.
Open the document and compare rows **2** and **4** with the source revision.
The count measures records. If a person has completed two courses, both
records count. To count people, first use a source with one row per person.

### Verify a zero count

Repeat the training example with **Status** set to `Overdue`. The worksheet
has three records and none match. Expect **0 matching rows** and a completed
report. Check the **Audit** section for the match column, count and source
revision. A missing source or a request for clarification is not evidence
of zero matches.

The match note omits the filter value. Your objective and the source rows
can still contain sensitive details. Review the entire document before
sharing it. If you chose the wrong status, keep the original assignment
and start a corrected one against the intended revision.

### Find the original after a correction

If two assignments share a title, the history list shows the local creation
time when available and a run ID. Open **Review evidence** to compare the
full ID with the one you recorded. Download the report from each run to
check the counts and source revisions. A new assignment keeps a separate
record. It does not withdraw the earlier report.

To record a correction, open **Link a correction** under the objective
in a guided assignment. Select a completed run you created. Check the
run ID against **Review evidence** on the original, then enter the new
settings and source selection. No settings or actions are copied from
the original. Leave **None** selected for unrelated work.

After the new run starts, use **Open original assignment** to compare
the two reports. The reference is visible to the requester on the new
assignment. It does not change the original or cancel any past action.
