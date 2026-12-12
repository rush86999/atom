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

Rules run in order. The first complete match wins. Check a record just
below the threshold, one exactly at it and one with a missing score
before applying a policy to real work.

**After upgrading** existing rule-based assessments may need a fresh
review. The policy revision now includes the ordered rules, even when a
custom summary stays the same.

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
