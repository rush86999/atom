# Teach and correct a decision rule in Canvas

Try this with a sample training roster. Anyone scoring at least 80 is
ready for the next module. A person reviews the other records. Atom can
evaluate this explicit rule without a model.

Save the following as `scores.csv`.

```csv
Learner,Score,Status
A,85,Open
B,95,Open
C,60,Open
```

1. Create a blank Canvas and attach an agent. Open **Data operations**.
   If needed, choose **Enable table operations**.
2. Choose **Bind CSV/XLSX** and select the file. Set **Row ID / subject**
   to **Learner**, **Measure / amount** to **Score** and **Status** to **Status**.
3. Enter `READY, REVIEW` for **Decision labels**. Select **Add rule**.
   For **READY**, choose **Score**, **is at least**, and `80`. Give the rule
   a reason such as “Meets training threshold.” Leave the policy summary
   to Atom and choose **Save decision rules**.
4. Enter `all rows` and select **Assess**. In the **Evidence** column,
   expand **Why?** beside A. Check that row 2 shows A’s score of 85 and
   that **Decision basis** explains why A is ready. B should also be
   ready. C needs review because no rule matches.
5. Only after checking the draft, select **Approve this assessment** and
   **Use decisions**. Approval applies to this assessment. It does not
   enroll anyone in a course.

Opening evidence does not approve or change a record. Check **Still needed**
for unresolved questions. If the evidence is missing or conflicts with the
source, verify the record and assess again before approving. When reporting
a discrepancy, include the subject, row and evidence ID.

## Correct the threshold

Change 80 to 90 and save. Reopen the Canvas and verify the rule and its
summary before assessing again. A should now need review, B should still
be ready and C should still need review. Check and approve the new result
before using it. If you wrote your own summary, check it manually whenever
you change a rule. If an older summary shows the wrong threshold, clear
the summary and save to generate it again. Atom treats text matching the
generated summary as automatic when it reloads the rules.

Rules run in order. A match can decide only if missing information in an
earlier rule could not change the outcome. Check a record just
below the threshold, one exactly at it and one with a missing score
before applying a policy to real work.

**After upgrading** existing rule-based assessments may need a fresh
review. The policy revision now includes the ordered rules, even when a
custom summary stays the same.

## Check decimal boundaries

Use guided decision rules for exact thresholds. A model can interpret a
range too broadly even when it labels the row for review. Check **Still
needed** to see whether the employee identified the gap.

On a fresh copy of the roster, use the labels `COACH, READY, REVIEW`.
Set **COACH** when **Score** **is at most** `79` and **READY** when
**Score** **is at least** `80`. Save the rules and assess these examples.

| Score | Decision | Reason |
| --- | --- | --- |
| 79 | COACH | The upper limit includes 79. |
| 79.99 | REVIEW | Neither rule covers this score. |
| 80 | READY | The lower limit includes 80. |
| Blank | REVIEW | The score is missing. |

Ask the policy owner whether all scores below 80 should trigger coaching.
If they confirm, change the first condition to **is less than** `80`.
Assess again. Only 79.99 should change, from REVIEW to COACH. Leave the
blank score unresolved until you can verify it.

## Correct a missing score

Try this on a fresh copy of the sample. Leave B’s score empty in the CSV
before binding it. Select **Score** under **Editable fields** when saving
the rule. Assess all rows. B should need review. A blank score means the
value is unknown. A score of zero is a value.

1. Check the score against an authoritative record. For this example, B
   scored 95. Verify that B is on spreadsheet row 3, counting the header.
2. Enter `3` in **Row**, `Score` in **Column** and `95` in **Value**.
   Choose **Apply edit** and check that the saved value is 95.
3. Reopen the Canvas and **Assess** all rows again. Check that B is now
   ready and the other decisions are unchanged. Review the fresh assessment
   before approving it.

The edit changes the Canvas snapshot. The original file stays unchanged.
If the field is read-only, ask the data owner to correct the source and
bind the corrected file. If the data is correct but no rule covers it,
keep the record in review unless a policy owner confirms a rule change.

## Check a partial total

For workbook sums and quantity × price calculations, use a period for
decimals and commas only for groups of three digits. For example,
`1,234.50` and `1234.50` mean the same amount. If a cell contains
`12,50`, check the original source before correcting it. Atom flags
the cell and excludes that row from the subtotal. Recalculate after
the correction and check that the total is complete. A row count
can still include a record with a missing or ambiguous amount.

## Review stock with ordered rules

Use [stock.csv](../../sample-workspace/stock.csv) to classify seven fictional
items. The exercise ends with a reviewed list. It creates no orders and
changes no inventory system.

1. Open a new blank Canvas and attach an agent. You can reuse the agent
   from [the sample workspace](quick-start.md). In **Data operations**,
   enable table operations if prompted and use **Bind CSV/XLSX** to load
   the file.
2. Set **Row ID / subject** to **SKU**, **Measure / amount** to **Units**
   and **Status** to **Status**. Under **Editable fields**, select **Units**
   and **Status**. Enter `HOLD, LOW, OK, REVIEW` for **Decision labels**.
3. Use **Add rule** three times in the order below. Leave the policy
   summary automatic. Choose **Save decision rules**, reopen the Canvas
   and check the order before assessing.

| Decision | Field | Condition | Value | Reason |
| --- | --- | --- | --- | --- |
| HOLD | Status | is | Hold | A hold overrides stock level |
| LOW | Units | is at most | 5 | At or below the reorder threshold |
| OK | Units | is greater than | 5 | Above the reorder threshold |

Enter `all rows` and choose **Assess**. Expect a partial result with no
approval button. D has no unit count. E has zero units, but its blank
status leaves open the possibility of a hold. Check that Canvas asks
you to confirm **Units** for D and **Status** for E.

For this exercise, a stock check confirms that D has seven units and E
is on hold. In a real workflow, verify both facts with the source owner.

| Row (header is 1) | Column | Value |
| --- | --- | --- |
| 5 | Units | 7 |
| 6 | Status | Hold |

Use **Apply edit** for each change. Reopen the Canvas and assess all rows
again. Compare the draft with the expected groups before selecting
**Approve this assessment** and **Use decisions**.

| Decision | Items | What to verify |
| --- | --- | --- |
| HOLD | A, E, G | The hold applies at both zero and twenty units. |
| LOW | B, F | Five is included. Zero is a real count. |
| OK | C, D | Six and seven are above the threshold. |

Only D and E should change after the edits. The original CSV still has
two blanks. The corrections belong to the Canvas snapshot.

## Verify which workbook supplied the data

For a connected table, open the exported XLSX file and select
**Provenance**. Compare `upstream_provider`, `upstream_external_id`
and `upstream_sheet_name` with the file and tab you intended to use.
The `upstream_content_hash` identifies the connected data used at
import. The `source_version` identifies the local Canvas snapshot.

Save a copy before correcting a value. Export again after the edit.
The snapshot version should change and the upstream hash should stay
the same. A Canvas edit leaves the connected workbook untouched.
If the source itself changed, refresh the binding and review the new
rows before relying on the result.

## Check what an approval covers

Before approving, compare the record IDs, decisions and evidence with
the source. A completed assessment can still contain records marked
**REVIEW**. Approval accepts the listed decisions, including any referrals
for review. It does not supply missing facts. If a decision depends on
information you can verify, correct the snapshot and assess again first.

For example, a library may have separate copies numbered `0007` and
`7`. Keep the IDs as text. Check that each copy has its own evidence row.
If one copy has no recorded condition, leave it in review until someone
checks it. An overdue count of zero cannot tell you whether it needs repair.

If Atom cannot confirm the approval, reopen the Canvas and check **Data
operations** before trying again. **Use decisions** reads the current
authorized assessment. Check its execution reference against the assessment
you reviewed. If the source, rules or assessment changed, review the new
result before using it.

## Keep a workbook before and after a correction

Export the table as XLSX before editing, then export it again after the
correction. Each export has its own file and download link. Compare the
two **Data** sheets. On each **Provenance** sheet, compare the Canvas
revision, source version and manifest revision. The manifest identifies the
fields and rules in effect when the workbook was created. The export audit entry includes the file’s SHA-256 digest, the
Canvas revision and the source and manifest versions.

Check the measure column before using Excel’s SUM. Canvas keeps ordinary
amounts numeric and stores values that would lose precision as text.
For example, a reading of `0.123456789012345678` stays exact, but Excel
skips text cells in a range sum. Compare totals with the original data
before relying on them.

If another reviewer changes the data or rules after you open the Canvas,
**Export XLSX** can stop before creating a file. Reload the Canvas, check
the updated values and rules, then choose **Export XLSX** again. Reloading
alone never starts a download.

For API clients, send the revision from the capability response as
`expected_revision`, the manifest’s `manifest_revision` and the dataset
source’s `source_version` in the export request. A conflict returns HTTP 409.
Older clients that send no body export the current saved state, which may
have changed since the reviewer opened it.

Canvas recognizes the ten most recent export links per table. Save any
copies you need for longer-term review in your records system. Expiring a
link does not delete the file from server storage. Operators should include
the Office directory in storage monitoring and retention planning.

## Trace a correction after reopening the Canvas

Open **Version history** and select **Activity**. Expand the changed cells
under **Table edit** to see who changed which value. If the edit includes
a **Saved assessment**, check its source revision. Several edits can carry
the same earlier assessment until someone assesses the records again.

In the stock example, both edits can show D and E as **REVIEW**. Expand
**Approved assessment** on the approval entry to check that D became
**OK** and E became **HOLD**. Compare the execution IDs and digests, and
keep the approver and audit ID with your review notes.

Opening these details leaves the Canvas unchanged. A history entry shows
what was recorded at the time. Use **Data operations** and **Use decisions**
to check what is authorized now. If an entry lacks assessment details,
check the original evidence before relying on it.

## Check a sum against a row count

On a table Canvas, try two open rows with **Visit Count** values of 12 and
23, plus a closed row with 90. In the calculation box, enter each request
separately and choose **Calculate**.

| Request | Expected result |
| --- | --- |
| `sum Visit Count for Open rows` | 35 visits |
| `count Open rows` | 2 rows |

Both calculations should select the same two rows. Check their source
references before using the result. A column name such as **Discount** or
**Account Balance** can also be summed. Use the full column name and ask
for one calculation at a time.

## Keep currencies separate when calculating a sum

Bind a CSV with these four columns to a table Canvas.

```csv
Ref,Amount,Currency,Status
A,10.004,USD,Open
B,10.004,USD,Open
C,9.50,CAD,Open
D,999.00,CAD,Closed
```

Under **Data operations**, set **Row ID / subject** to **Ref**,
**Measure / amount** to **Amount**, **Status** to **Status** and
**Currency** to **Currency**. Choose **Save column mappings**. You can
save these fields without creating a decision rule.

Enter `sum Amount for Open rows` and choose **Calculate**. Check for
**USD 20.01** and **CAD 9.50**. The two USD amounts add up to 20.008
before rounding. Row D is closed and contributes nothing. Atom does
not convert currencies. If the source changes, check the mappings again
before using a total.
