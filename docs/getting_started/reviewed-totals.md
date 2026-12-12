# Prepare a document and a reply for review

Run the [sample workspace](quick-start.md) first. In **Assignments**, select
**Sample Quote Analyst** and **sample_quote.csv**. Choose **Document + total
reply**. This creates two separate downloads. Atom does not select a recipient,
attach the document or send a message.

## Find a sheet outside the initial list

In **Assignments**, enter a distinctive file or sheet name under **Start
durable work** and choose **Find sources**. The initial list includes
up to 50 sheets. Search adds matching options to the existing lists and
keeps your current selection. Select the workbook and sheet explicitly
before mapping columns. For a question on an existing run, use the source
list under that question.

For example, search for a maintenance register to count overdue checks,
an expense report to reconcile costs, or a price list to prepare a quote.
If several sheets share a name, include the workbook name and check both
names before starting. **Refresh data** returns to the recent list.

Sheet search ranks up to 50 results from the latest 500 active catalog
entries. Use a distinctive word with at least two English letters or digits.
For uploaded documents, search for part of the filename, including accents.
An empty result alone does not prove that a file is missing.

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

The earlier run stays in history with its original source. Choosing a new
sheet clears the correction selection. To keep a link between the runs,
choose the sheet first, then open **Link a correction** and select the
waiting run by ID. If you no longer need the original after starting its
replacement, open that waiting run, verify its ID and choose **Cancel**.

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

## Count overdue maintenance checks

Create a worksheet named **Maintenance register** with these three checks.

| ID | Status |
| --- | --- |
| Pump-A | Overdue |
| Valve-B | Done |
| Lift-C | Overdue |

Upload the workbook. In **Assignments**, choose an agent and the worksheet.
If the sheet is missing, [find it by name](#find-a-sheet-outside-the-initial-list).
Enter “Count overdue maintenance checks” and use `operations` as the business
context. Choose **Document** and **Count rows**. Change **All rows** to
**Status** and enter `Overdue` exactly. Start the assignment.

Download the report. Look for **2 matching rows** and check **Pump-A** and
**Lift-C** against rows **2** and **4** of the recorded source revision.
**Valve-B** should be absent. This counts rows already marked overdue.
It does not calculate lateness from a due date.

With this layout, **ID** supplies the labels in Findings. With **Equipment**
instead of **ID**, the report uses worksheet row numbers. Compare those
numbers with the recorded version before acting, especially if someone has
since sorted the sheet. Use identifiers suitable for the report’s audience.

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
in a guided assignment. Select a run you created and check its ID against
**Review evidence**. You can link a completed run or one waiting for you
to supply missing evidence. For example, a training report might be waiting
for an attendance sheet. You can prepare a new report from the corrected
sheet and link it to that request.

The link records the relationship only. The waiting run can still resume
if someone supplies the evidence. Check for pending actions before you
start a replacement. No settings or actions are copied from the original.
Leave **None** selected for unrelated work.

After the new run starts, use **Open original assignment** to compare
the two reports. The reference is visible to the requester on the new
assignment. It does not change the original or cancel any past action.

On the original, look under **Recent linked corrections**. Check the state
and run ID, then choose **Open linked correction** to review the new work.
A waiting correction may still need your input. Multiple corrections can
refer to the same original. Follow each link separately to trace later edits.

These links come from your recent assignment list, which draws from up to
100 recent workspace runs. Only explicit links appear. Keep the run IDs
with your review records so you can reopen older reports at
`/assignments?run=<run-id>`. An empty list does not establish that a report
was never corrected.
