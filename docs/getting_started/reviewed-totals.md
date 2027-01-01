# Prepare a document and a reply for review

Run `make sample` as described in the [quick start](quick-start.md) to
create **Sample Quote Analyst**. Atom uploads the bundled
[sample_quote.csv](../../sample-workspace/sample_quote.csv) as `atom_sample_1e02e1384baa.csv`.
Open the completed assignment and check **Review evidence** for the file,
sheet and source version. In **Assignments**, select that employee and the
same sheet. Choose **Document + total reply**. This creates two separate
downloads. Atom does not select a recipient, attach the document or send a message.

## Reuse a mentor-approved service rate

1. In **Training**, open the authorized email thread and create or revise
   a lesson for the employee who will prepare the quote. Enter the exact
   service qualification and a **Service unit price** with amount,
   currency and billing unit. Add effective dates if the rate has a
   limited window.
2. Check the cited email and the scope. Confirm and promote the exact
   lesson revision before assigning the work.
3. In **Assignments**, choose that employee. Under **Let the employee
   decide the next work**, select **Use reviewed service rate**. Enter one
   service ID with the same qualification, currency and billing unit.
   Enter the customer if the rate is customer-specific. Enter the quantity,
   confirm freight and choose the tax treatment.
4. In **Completed work**, expand **Rate evidence details** to check the
   lesson and email source revisions. Compare the total in the Word
   quote with the unsent reply before sharing either.

For example, an approved inspection rate of 125 USD per hour gives a
375 USD quote for three hours before tax when freight is zero. A repair
quote needs guidance approved for repair. If a rate is expired, ambiguous,
or the source changes, review the lesson before starting a new quote.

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

**Find sources** searches active sheets across the workspace, including
older workbooks. Use the exact sheet or file name to bring it to the top.
For example, search for `料金表` to find a sheet with that name. The picker
returns up to 50 matching sheets. For uploaded documents, search for part
of the filename, including accents. If nothing appears, check the spelling
and whether the source has finished syncing.

### Distinguish workbooks with matching names

If two choices show the same file and sheet, check the provider, import
time when available, and short reference beginning with `#`. If you cannot
tell which copy is approved, confirm it with the owner before starting.
When a refresh drops your selection and leaves a same-named copy, choose
the intended source again. For a checklist, review every remaining choice.

Open **Review evidence** on the result. Compare **Source reference** with
the picker, then check **Source version** against the approved revision.
The short reference helps distinguish files. It can stay the same when a
price changes. Older records without a complete binding can lack a reference.

For a revised customer quote, choose the updated workbook first. Use
**Link a correction** to select the original run and prepare a new document
and reply. Check both totals, currency and terms before sharing either file.
The original downloads remain part of the original run. A linked correction
does not recall a message or cancel outstanding work.

### Check identifiers with leading zeros

Keep item numbers, postal codes and other identifiers as text in the
original workbook. For example, `00123` and `123` can refer to different
items. Check the exact characters in the source and the downloaded document.
A spreadsheet format that displays zeros around a stored number may lose
them during export.

If a previous CSV import dropped zeros, create a corrected workbook with
the identifiers stored as text and import it as a new source. Uploading
identical bytes can reuse the earlier copy. Check the new source reference
and link a correction to the earlier assignment before sharing a result.

## Check one item in a report

1. Enter an objective such as “Summarize equipment expenses for the laser nozzle pack.”
2. Select **Sum source rows** and **Sum Price**.
3. Change **All rows** to **Item** and enter `Laser nozzle pack` exactly.
4. Start the assignment. Check that the result shows one matching row and
   **340.00 USD**. Download the document and compare it with the reply draft.

Keep the two files together when you compare corrections. For example,
`equipment-expenses-0a1b2c3d.docx` pairs with
`equipment-expenses-0a1b2c3d-reply.txt`. A new assignment gets its own
filename. If you see `email-draft.txt`, check the assignment and total
before matching it to a document. Always review both files before sending.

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

### Check which sheets count

For a combined total, include each sheet once. If Atom flags a repeated
sheet, remove the extra reference and resubmit. Two references can point
to the same sheet even when one uses a dataset name and the other uses
a connected file ID. Separate sheets from one workbook can contribute
to the same total. Check for overlapping rows across sheets yourself.

For a monetary sum across sheets, Atom adds the source amounts before
rounding each currency total to two decimal places. For example, two USD
amounts of 10.004 on different sheets add up to 20.008, displayed as
**20.01 USD**. Keep the original precision when checking the calculation.
A reply draft requires a single currency.

When calling the API, omit `calculation.source_index` to include every
selected sheet. To calculate from just one sheet, use its position starting
at zero. For example, `1` selects the second source. Invalid positions
stop the calculation.

### Find missing values in a sum

If several selected rows need correction, open **Missing information**
and expand **Review … source cells**. Match the file, sheet and version
to your workbook. Each entry gives the cell or row, the field to check
and the record label. For example, `B3 — value (Reading) · MX-02`
points to the reading in cell B3 for meter MX-02.

The list shows up to 40 entries. If the count is higher, check the rest
of the selected rows in the source too. Correct the source, refresh the
connected copy and rerun the calculation. Atom withholds the total until
the required values are available.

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

Choose the approved selling price even when a purchasing column shows the
same amount. The quote price picker excludes common purchasing fields such
as **Purchase Unit Price**, **Last Purchase Cost**, **Vendor Unit Cost**,
**Supplier Unit Price**, **Cost per Unit** and **Average Cost**. You can
still use them for other calculations. A custom heading alone cannot
establish what the amount means.

For example, if a unit costs you USD 6.25 and the contract price is USD 10,
two units should show USD 20 before tax and freight. Check the column in
**Price source** and inspect both files before sharing. If you only have
the purchase cost, ask for the selling price. Never carry a price from an
unrelated request into the new quote.

If a saved mapping points to a cost or total, check the approved selling
price with the record owner. Start a new quote with the correct column and
keep the earlier assignment for review.

If freight or tax still needs confirmation, leave that amount blank. Atom
reads the price source and asks for each missing amount before making the
quote and reply available. Answer with an amount and the quote currency,
such as `20.00 USD`. Use `0 USD` when the charge does not apply to that
USD quote. The same assignment records the answers and continues after
both terms are available.

Compare the unit price with the source even when the total looks right.
For example, 1,000 units at 0.004 USD each should show **0.004 USD** per
unit and **4.00 USD** for the line before discounts. Unit prices keep the
extra digits needed to reproduce the calculation. If an older document
shows a rounded rate, prepare a fresh quote from the approved source.

When a line has a discount, the paired quote shows a **Discount** column.
For example, 1,000 units at 3.00 USD with a 5% discount give a line total
of **2,850.00 USD**. Check the rate against the agreement. The reply draft
still gives only the final total. If a line disagrees with the recorded
calculation, check the source and prepare a new quote before using either file.

Match the product code exactly when checking a discount. For example, a
rule for `AB` leaves `ab` at its regular price unless another rule applies.
When Atom asks about two similar codes, check the product on each question
before answering. A decision for one code should apply only to that code.

Check the selling unit on the discount agreement as well as the price sheet.
A discount for `MW` does not apply to `mW`. If the same product appears
twice with different units, confirm which unit applies before continuing.
When entering a conditional discount, provide each condition in full.
A blank condition needs correction. Omitting all conditions makes a rate
general, so use that option only for a discount that applies to every line.

For a dated discount, check the date the agreement says to use for pricing.
If Atom asks when the discount applies, enter the full date as YYYY-MM-DD.
An invalid date leaves the question open. Correct it on the same assignment.
A discount valid from 2028-02-01 through 2028-02-29 includes both dates.
If either date is invalid or the end comes before the start, correct the
rule against the agreement and recalculate. Check the resulting rate and
total in the new quote before using the reply.

When the employee reads a written agreement, keep the rate, scope and dates
together in one sentence. For example, “Category B lines carry a 5% discount
valid from 2026-04-01 through 2026-04-30.” Under **Completed work**, expand
**Discount dates** below the total to compare the pricing date and the
windows Atom considered with the original agreement. Check the discount
on each quote line to see which rates applied. If the document says “valid for 30 days”, confirm the start and
end dates before relying on a total. Atom can miss conditions written in a
separate paragraph or expressed in an unfamiliar way.

Before using a reply, compare the final amount and currency with the quote.
When a detailed calculation receipt is available, Atom checks its figures
against the reply total. For the sample, 680.00 in goods plus 20.00 freight
and 88.40 tax gives 788.40 USD. If the saved calculation and reply figures
disagree, reopen the assignment and check the price source, freight and tax.
Keep the original for review and prepare a corrected quote from the verified
inputs. Editing only the downloaded reply leaves the discrepancy unresolved.

When the calculation explicitly excludes tax, the paired quote and reply
state “No tax has been added to this total.” Check that this matches the
terms you agreed to. A zero amount alone does not trigger that statement.
If the terms need correction, update the underlying calculation and review
both new files together.

The lookup needs a unique exact match for each item. If more than one row
matches, confirm which entry applies before preparing another quote. If the
currency differs, verify the source and terms. If the workbook changed,
select the current version and check the mapping again. Keep the earlier
assignment as a review record.

### Let the employee prepare a catalog quote

Try this on a fictional price sheet before using business data. A hosted
model may receive worksheet names and sample values. Check that your
workspace permits this and that the provider is approved for the task.

1. In **Assignments**, select one worksheet. Use a test item called
   `WIDGET-1` with a selling price of USD 50 per unit.
2. Enable **Let the employee decide the next supported work**, then
   **Catalog quote**. Choose **Document + total reply**.
3. Enter `WIDGET-1`, quantity `2`, unit `each`, the selling price basis
   and `USD`. Confirm the price list currency only if you have checked it.
4. Enter `5.00` for freight and select **Quote before tax**. Start the
   assignment. Check that the document and unsent reply show **USD 105.00**
   for two units at USD 50 each plus USD 5 freight.

For a real quote, leave freight blank when it needs review. Enter zero only
when you have confirmed there is no freight charge. A before-tax quote
does not establish that a customer is tax exempt. Check the source row,
quantity, currency and freight calculation before using the draft.

### Check units and selling terms

When the sheet lists a selling unit, pack size or price basis, compare those fields with the requested quote. A price for a case of 12 cannot be used as the price for one item. Atom does not divide a case price or convert units for you.

- **Unit**, **UOM**, **Unit of Measure**, **Selling Unit** and **Price Unit** must match the quoted unit, including capitalization. Use the same spelling on both sides.
- **Pack Size** and **Units per Pack** must be one for this single-unit lookup.
- **Price Basis** must match the requested basis, such as `contract` or `list`. Capitalization is ignored for the basis.

Check order limits on the selected price row. For example, a quote for two items needs a different price row if **Minimum Order Quantity** (MOQ) is ten or **Order Multiple** is three. A minimum or maximum of two allows exactly two. If **Price Per Quantity** is 100, ask the supplier for a verified per-unit price. Atom holds both the quote and reply for clarification and leaves the requested quantity unchanged.

When an employee prepares a quote from a workbook, include the order-limit columns in the rows it reads. Atom checks the selected rows before calculating the total. If a limit blocks the quote, verify the terms with the supplier and start a new quote using the corrected source.

Use explicit headings such as **Minimum Quantity**, **Maximum Quantity**, **Order Multiple** and **Price Per Quantity**. Give each a positive numeric value and resolve conflicting copies before retrying. A generic **Quantity** or **Stock Level** column does not establish an order limit. Verify stock separately before promising availability.

Check repeated headings before quoting. For example, a CSV may show two **Unit** columns as `Unit` and `Unit.1`, and an Excel import may show `Unit` and `Unit_2`. If one says “each” and the other says “case”, both downloads wait for clarification. Confirm the correct selling unit with the source owner, correct the workbook and select the updated version. Atom also checks repeated pack size, price basis, price status and price validity fields.

The same check applies to the columns you choose for item ID, unit price and currency, even when you choose the second copy. If one price says 10.00 and the other says 99.00 for the same item, confirm the price with the source owner. Correct the sheet and select the updated source for a new quote. Check both downloads before using the reply. The original stays on hold with the reason for the discrepancy.

If a recognized field is blank, absent from a selected row or contradictory, the quote and draft wait for clarification. Check the approved source and correct the selection before starting a new quote. If the sheet has none of these columns, confirm the terms yourself before sharing the quote.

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
| First day | Price Valid From, Price Effective From, Price Effective Date |
| Last day | Price Valid Until, Price Valid To, Price Effective To, Price Expiry Date, Price Expiration Date |

Use `YYYY-MM-DD` or an Excel date without a time of day. If a recognized
column exists, fill it in for every selected row. An unreadable or conflicting
date needs review. For an open-ended price list, omit the end column.

When the AI employee maps workbook rows into quote lines, it checks the
same price dates and statuses. An **Active** supplier row with an expired
rate still needs review. Confirm the current rate with the source owner
and use the corrected workbook for the new calculation.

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

### Correct a missing price

If one item has no verified price, the whole quote waits. The document
and reply stay pending. Check the exact item code and the approved price
sheet before proceeding.

A typed answer or incoming reply cannot change the price, quantity or
source of a quote tied to a verified sheet. The original question remains
open. Keep its run ID for comparison. After choosing the source, check
**Link a correction** for that exact ID. If it is missing, the new quote
will have a separate history. Mentioning an ID in the objective does
not create a link.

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

Check the price heading against the currency you intend to quote. For
example, **Unit Price (CAD)** conflicts with a USD quote even if a separate
**Currency** cell says USD. Atom holds the document and draft until you
select a consistent source and start a corrected quote. A currency label
also leaves **Unit Cost (USD)** and **USD Line Total** ineligible as selling
prices. You can still use those columns for other calculations.

This check recognizes standalone AUD, CAD, CHF, CNY, EUR, GBP, INR, JPY,
NZD and USD codes. Check custom abbreviations and symbols yourself.
A dollar sign alone does not identify the currency.

Use the row currency when the sheet provides one. If the header or selling
terms are ambiguous, check with the source owner before confirming.
**Price source** records the confirmed currency alongside the row and
revision. For formulas, Atom reads the saved result. Recalculate and save
the workbook first if the inputs may have changed. To correct a quote,
start a new assignment against the intended revision and retain the old
one for comparison.

For an exported XLSX workbook that contains formulas but no saved selling-price results, Atom pauses and asks which verified price applies. Recalculate and save a copy in the spreadsheet app, reimport the copy as a new version, then verify the source and price.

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

### Show a label beside each matching row

For a document that counts rows or sums a numeric column, choose a row
label in the same section as **All rows**. For the training example,
choose **Course** instead of **Automatic**. Check that the findings show
Writing on row 2 and Music on row 4. A label helps you find a record.
Two rows with the same label still count twice.

Choose a column whose values you can share with the report’s readers.
For example, use a case number if names should stay private. **Automatic**
keeps the existing choice of identifier or source row number. Review the
download before sharing it. A blank label falls back to the source row.
When a report retains only a sample, use the source revision to check
the remaining matches.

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
