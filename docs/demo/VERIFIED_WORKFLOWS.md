# Atom in practice — verified local workflows

[Rehearse a quote and draft reply](REVIEWED_QUOTE.md) with fictional prices and an independent check of both downloads.

For the current app, follow the [quick start](../getting_started/quick-start.md).

**November 2026 snapshot for reproduction** — `successor-first-use-2026-11-01`.
See the [successor notes](../acceptance/SUCCESSOR_RELEASE_2026-11-01.md) for the
post-acceptance correctness fixes.

**Historical baseline:** accepted tag `accepted-local-2026-11-01-90pct`
(runtime `bec60978b`, evidence/docs `88bf413e8431`).

This guide separates three things that are easy to blur together:

| Kind | What it means |
|---|---|
| **Reproduce now** | Commands a new user can run from this checkout today |
| **Historical accepted evidence** | Recorded runs on the accepted source; not rerun by following this guide |
| **Controlled vs authorized live** | The demo uses controlled local effects; the separate accepted Outlook send and Microsoft read-only qualification are not repeated |

## First-use target — 15 minutes

**15 minutes is the cold-install target.** A fresh-worktree run on this host
measured **~5 min 15 s for the whole journey** with warm package caches. The
verified **17 seconds** measures only `make sample` with the backend already
running; it does not include dependency installation, the frontend build or
login. See
[`FIRST_USE_TEST_2026-11-01.md`](FIRST_USE_TEST_2026-11-01.md).

To repeat the November setup, use a separate checkout. Later features
described in this guide may require the current default branch.

```bash
git clone https://github.com/rush86999/atom.git && cd atom
git checkout successor-first-use-2026-11-01
PYTHON=python3.11 make setup                 # install dependencies, generate backend/.env
make dev                   # backend :8001 + frontend :3001
# Second terminal, in the same repository:
make sample
```

Python **3.11–3.13** is required. If the default `python3` is newer:

```bash
PYTHON=python3.11 make setup
```

If ports `8001`/`3001` are already in use, the same override must be used for
both processes so the browser talks to the backend `make dev` actually started:

```bash
BACKEND_PORT=8101 FRONTEND_PORT=3101 make dev
# second terminal:
make sample PORT=8101 FE_PORT=3101
```

Expected from the verified sample job:

- The loader prints `status: passed`.
- Result is `232990.00` from `sample-workspace/sample_quote.csv`.
- A DOCX artifact is available under **Assignments**.
- The sample employee and editable lessons are under **Agents → Sample Quote
  Analyst → Training**.
- No cloud key, connector or live send is used.

The sample is deterministic policy execution, not a model-quality demo.

## Historical accepted evidence

These are recorded runs on the accepted source. They are evidence for the
accepted milestone, not steps this demo repeats.

### Teach and correct

1. **Agents → Describe a job** and create an employee.
2. Open its **Training** panel and teach a document format and a business
   method.
3. Start quote work at standard scope.
4. Show a conflict/qualification refusal when teaching is ambiguous or a
   required qualification is missing.
5. Start licensed work, confirm the unfamiliar mapping, and download the DOCX.
6. While the run waits, teach a more specific revised format.
7. Show that the active run keeps its accepted snapshot (Arial 11) while new
   revised-scope work uses the correction (Calibri 14).

Evidence:

- `docs/acceptance/evidence/complex_teaching_20261101/`
- `docs/acceptance/readme_feature_readiness_2026-11-01/evidence/campaigns/teaching-two-domain/campaign.json`

Sales: `550.00` active / `610.00` revised.
Grants: `14687.50` active / `18650.00` revised.

### Unfamiliar workbook

1. Upload a workbook whose columns do not use the taught vocabulary.
2. Let the app surface the mapping candidates.
3. Confirm the compatible column in the UI.
4. Show the cited calculation and editable document.

Evidence:
`docs/acceptance/readme_feature_readiness_2026-11-01/evidence/campaigns/teaching-two-domain/grants/`
— a 25-row grant sheet mapped `Award Amount → Approved Amount` / `Awarded
Value`, with source citations and a DOCX.

### Leave, restart, resume, no duplicate effect

1. Start a durable assignment with a correlated missing fact.
2. Close the browser and stop the backend.
3. Restart against the same world.
4. Open the same assignment, deliver the reply, approve the exact controlled
   payload, and download the artifact.
5. Retry/duplicate the resume and deliver a late reply; show the controlled
   outbox remains at exactly one line.

Evidence:
`docs/acceptance/readme_feature_readiness_2026-11-01/evidence/campaigns/long-run/`
— wait started `13:40:04Z`, resumed after the genuine two-hour mark
`15:43:27Z`, completed `15:50:05Z`, result `550.00`, one controlled effect.

The historical run proves elapsed waiting and recovery. The repaired-source
budget controls separately prove that working time is not erased by retries:
`evidence/campaigns/budget-repair/`.

## Controlled effects vs separately authorized live qualifications

- This demo uses the **controlled outbox** and local controlled providers. It
  performs no live send and no connected-system write.
- Separately, **one specifically authorized Outlook send** and **Microsoft
  read-only ingestion** were previously accepted under their recorded
  authorizations. Those qualifications are closed and are not repeated here.
- **Broader live sending, autonomous live sending, connector breadth and
  recipient delivery beyond that qualification remain unqualified.**

## What is verified

- **111/123 frozen functional claims = 90.2%** within the documented local and
  controlled-provider scope.
- Complex teaching, correction, unfamiliar-data mapping, artifacts, durable
  waiting, restart/resume and bounded controlled actions.
- Checkout-verifiable evidence: 97 manifest entries, all tracked and hash
  matched from Git at the accepted evidence commit.

## Check a revised spreadsheet after work is complete

This separate [assignment API regression](../../backend/tests/test_employee_evidence_reassessment_g5.py)
uses synthetic data and scripted model choices. It exercises real spreadsheet
reads, calculations and DOCX generation outside the historical campaign.

1. Start with a completed quote for **105.00**. Explicitly add a new version
   of the same authorized sheet to that assignment. Check the revised
   document for **165.00** and the assignment history for the original total.
2. Submit the same version again. The operation IDs should stay the same.
3. In the test, the owner raises the step limit from 9 to 16 before adding a
   third version. The current document should show **185.00** and omit both
   earlier totals. The budget change records who approved it and why.
4. In the failure case, the assignment marks the affected document outdated.
   Its download returns HTTP 409. Wait for a successful recalculation and
   verify the new document before using it.

The replacement check requires matching resource, sheet, workspace, tenant
and read adapter, plus a different version. A matching filename alone cannot
retire an earlier read. This check does not send a reply or test a live provider.

## What not to claim

- Universal reliability or every README surface.
- Qualified discretionary-model judgment. Deterministic taught methods and
  controlled providers are not model-quality evidence.
- Multi-worker execution or long soak behaviour.
- The unqualified live-send and connector breadth listed above.
- Hosted deployment has not been qualified by this local campaign. The
  repository is already public on GitHub.

## Branch policy

The accepted tag is an immutable baseline. First-use polish, documentation and
demo material live on `successor/first-use-polish-2026-11-01`. New features must
not be added to the accepted candidate or its evidence bundle. Do not move
historical tags.

## Reuse a mentor-approved inventory formula

1. In **Assignments**, select an employee and the WorkDrive workbook sheet.
   In **Workbook formula (optional)**, select the formula column and enter
   its original Excel row, item category, and measurement unit. Select
   **Inventory quantity for replenishment**. In manual mode, enter the
   expected output unit and start the assignment to capture the proof.
2. Give your mentor the assignment with the formula proof. Under **Mentor
   formula approval**, the mentor checks the formula and its inputs, chooses
   **Replenishment quantity**, and sets the task label to
   `inventory_replenishment`. The mentor approves the matching category,
   measurement cell and unit, upper limit, and exact output unit.
3. Start a new assignment for an eligible item. Select **Let the employee
   decide the next supported work** and one WorkDrive workbook sheet. Enter
   the new item's formula cell and scope and select **Inventory quantity for
   replenishment**. The form shows **Answer only (no document)**. Atom uses the
   output unit from the approved lesson.
4. Check the calculation under the assignment results. The review shows
   the quantity, unit, lesson revision, workbook revision, and proof.
   A workbook or scope change that invalidates the approval needs review.
   This flow reads data and calculates a result. It does not make a purchase
   or write to the inventory system.

The [assignment regression](../../backend/tests/test_assignment_formula_receipt.py)
uses a fictional workbook. It checks that a second eligible item returns
**45 each** with proof and that a different category produces no calculation.

## Review an uploaded workbook formula for a quote

1. In **Assignments**, upload an authorized XLSX and select its worksheet.
   Choose an employee, enable **Let the employee decide the next supported
   work**, and select **Catalog quote**. Choose **Document + total reply**
   inside the quote setup for a Word quote and an unsent draft.
2. Enter the item and quote terms. In **Workbook formula (optional)**, enter
   the item category and measurement unit. Select the formula column for the
   first review. For an eligible repeat quote, leave the formula column and
   row blank so Atom can try matching approved guidance.
3. Review the original Excel cell, formula, inputs, calculated value, and
   workbook revision before approving the scoped rule. Review the freight
   treatment for the individual quote if Atom asks. Check the final total
   and both downloads before using them.

Atom checks the selected workbook revision against the original upload.
A missing, changed, or removed source needs review before the formula can
be used. The controlled acceptance run verified approval and reuse with
fictional data. The reply stays in the app as a draft.
