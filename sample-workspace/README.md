# Sample workspace — first governed employee job

This is the documented first-use fixture. It is deliberately small, local and
deterministic: five fictional equipment rows, one numeric measure (`Price`), and
a document deliverable. No connector, cloud key or outbound send is involved.

## Try the calculation in the browser

During onboarding choose **Set up without a model**, then **Create sample
document**. Open the sample assignment and compare the downloaded document
with [the five source rows](sample_quote.csv). Their prices add up to
**232,990.00 USD**. This saves the file and assignment in your workspace.
Look for `atom_sample_1e02e1384baa.csv` in **Review evidence**. Both setup
paths use this name so the sample leaves your own `sample_quote.csv` active.
The command below also sets up an employee with editable lessons.

## Run it

With the app started (`make dev`):

```bash
make sample
```

The loader uses only the public product API:

1. sign in as the local admin;
2. upload the bundled CSV as `atom_sample_1e02e1384baa.csv` and verify its revision;
3. create or reuse **Sample Quote Analyst** in the authenticated scope;
4. add any missing sample lessons — the quote method and the document format;
5. start or reopen the same assignment: sum `Price`, cite the source, render a DOCX;
6. resolve the single compatible `Price` mapping if the planner asks.

The loader verifies the downloaded DOCX against the saved digest before
printing the completed run ID, result (`232990.00`) and download URL. Open **Assignments** at http://localhost:3001 to inspect the run, or
**Agents → Sample Quote Analyst → Training** to edit the lessons and run new
work.

## Retry a failed first upload

If the upload reports a server error, check the backend log for the cause.
The first document upload may need internet access to prepare the local FastEmbed
files. After the files are available or you correct the reported error, run
`make sample` again. An upload failure stops that attempt before sample agent
creation, training, or assignment launch.

Rerunning with the same source revision and sample agent reopens the
assignment created by the current loader. A changed source revision starts a
new assignment. Runs created by earlier versions without a launch receipt
keep their original histories.

## What is intentionally limited

- `Price` is already a column in the sample; this first job does not exercise
  unfamiliar-schema transfer. The two-domain campaign does that through the
  normal UI.
- The deliverable is a local document. The sample has no outbound step, so there
  is no approval or controlled effect.
- The sample is a deterministic policy demonstration, not evidence of
  discretionary model judgment.
