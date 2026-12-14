# Can you trace a quote back to the price sheet?

A customer asks for two laser nozzle packs. Show an operations lead how to
check the price behind a draft reply before it goes to a customer. The
recording uses fictional data. Keep the real customer trial separate.

## Before recording

Use a clean demo workspace. Follow the [quick start](../getting_started/quick-start.md)
and run `make sample` in a second terminal from the same checkout. Confirm
**Sample Quote Analyst** and [sample_quote.csv](../../sample-workspace/sample_quote.csv)
are available. In the source picker, choose `atom_sample_1e02e1384baa.csv`,
the name Atom gives this file on upload. Check the revision against the
sample assignment under **Review evidence**.

The setup sample adds all five prices. The customer wants two
of **one** item, so start a new assignment.

Keep the CSV open beside Atom. Hide notifications, browser profiles and
other workspaces. Rehearse once and inspect both downloads before recording.
If Atom asks a question, show how you answer it or stop to check the inputs.
Never splice a successful result from a different run into the recording.

## Recording plan for a 90-second walkthrough

| Target time | Show on screen | Suggested narration |
| --- | --- | --- |
| 0–10 s | Highlight row 6 of the CSV. | “A customer wants two laser nozzle packs. The sheet lists each at 340 US dollars. Can I check what goes into the reply?” |
| 10–35 s | In **Assignments**, select the analyst and CSV. Choose **Document + total reply** and **Quote line items**. Enter “Prepare a quote for two laser nozzle packs.” | “I choose the selling price sheet and identify the columns the employee should use.” |
| 35–50 s | Enable **Use prices from selected source**. Map **Item**, **Price** and **Currency**. Enter the terms below and choose **Start assignment**. | “I supply the quantity, freight and tax. These amounts come from the sample request.” |
| 50–70 s | Expand **Price source**. Match the sheet, revision, price column and row 6 to the input. | “I can see which price the employee used and check it against the original.” |
| 70–90 s | Open the document and **Download draft** side by side. Highlight the currency and total in both. | “Both files show 788 dollars and 40 cents US. I can review them together. Nothing has been sent.” |

**Sample terms** — enter `Laser nozzle pack` exactly, quantity `2`, unit
`each`, price basis `contract`, currency `USD`, freight `20.00` and tax
amount `88.40`. The tax amount is fictional. The timing above is an editing
plan. Label any skipped processing time.

**Independent check** — 2 × 340.00 = 680.00 in goods. Add 20.00 freight
and 88.40 tax for **788.40 USD**. If either file differs, hold both. Keep
the original assignment and [prepare a correction](../getting_started/reviewed-totals.md#prepare-a-quote-from-a-price-sheet).
Compare both new downloads against the corrected source.

## Private pilot before a public customer story

1. Choose one inquiry with an owner who can verify the result. Record the
   time needed to prepare the same draft manually. Use only approved data
   and a model allowed to process it.
2. Confirm the customer’s selling price sheet, effective date, item, unit,
   quantity, price basis, currency, freight and tax with the owner. Pause
   for missing terms. A supplier cost or a matching product name alone
   cannot establish a selling price.
3. Record how the inquiry and workbook reached Atom. If you copied the
   request or uploaded the sheet, describe that step accurately. A manual
   test leaves automatic mailbox intake and live workbook sync unverified.
4. Have the reviewer independently reproduce the calculation and compare
   both files. Keep the assignment reference, source revision, model if
   used, discrepancies, corrections, reviewer decision and elapsed time in
   the private pilot record. Include review time in both measurements.
5. Stop at the reviewed draft. Track delivery separately if authorized.
   Use fictional data for public footage unless publication is approved.

For another domain, use the [maintenance count](../getting_started/reviewed-totals.md#count-overdue-maintenance-checks)
to demonstrate the same review habit with a different measure.

## Review a workbook formula for reuse

In **Assignments**, choose **Employee decides** and select one WorkDrive
workbook sheet. Open **Quote freight formula** and select the formula
column. Enter the original Excel row, confirmed item category and
measurement unit. Use the same fields on later eligible quote assignments.
The worksheet row refers to the original workbook even if the catalog
preview is filtered or sorted.
The reviewer opens **Formula source** to see the actual cell, formula,
inputs, computed amount and workbook revision. A supervisor can open
**Mentor formula approval** to record the business category, measurement
unit, exclusive maximum and output currency. Approving the formula creates
a reusable lesson for the assigned employee. The current quote's freight
question still records the amount the owner accepts for that individual job.

On a later quote, Atom recomputes the selected cell and applies the lesson
when the source revision, category, unit, formula and fixed inputs match,
and the measurement is below the approved maximum. Review the saved quote's
freight receipt to see which lesson supplied the amount. A different job
category or an uncertain source sends the employee back to the freight
question. To withdraw an approved rule, correct the teaching point in the
employee’s training journal. Retain the original assignment for its receipt
and have the supervisor review the updated rule on the current workbook.
