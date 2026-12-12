# First steps after installation

## 1. Verify a result in Assignments

Start Atom with `make dev` and wait for **Atom is running!**. In another
terminal, run `make sample` from the same checkout. Open
[the local sign-in page](http://localhost:3001/login). On a fresh setup,
use `admin@example.com` and the generated password in
`backend/logs/bootstrap_admin_password.txt`. If you supplied a password
at setup, use that instead. For custom ports or a different password file,
see [Quick Start](quick-start.md).

Open **Assignments** and find **Sum Price for the sample quote sheet**.
Download the DOCX. Compare the five prices in the
[sample CSV](../../sample-workspace/sample_quote.csv) with the document
total of **232,990.00 USD**. The example uses a fixed calculation and
sends no email. Look under **Agents → Sample Quote Analyst → Training**
to see the editable instructions.

### Try a task closer to your work

| Task | How to verify it |
| --- | --- |
| [Count completed training records](reviewed-totals.md#count-completed-training-records) | Check that rows 2 and 4 match. Repeat with `Overdue` and verify that the report shows zero matches. |
| [Prepare a quote and a reply for review](reviewed-totals.md#prepare-a-quote-from-a-price-sheet) | The order uses two units from row 6. Check 680.00 in goods plus 20.00 freight and 88.40 tax. Both downloads should show **788.40 USD**. |
| [Teach a training rule](canvas-rules.md) | Change the passing score from 80 to 90. Reopen Canvas and verify that A now needs review, B still passes and C still needs review. |
| [Correct missing stock data](canvas-rules.md#review-stock-with-ordered-rules) | Compare the original file with the edited Canvas. Only D and E should change. Check the hold rule before approving. |

### Try the same check in your field

Choose one question you can answer by hand. For example, a facilities
team might count overdue inspections, and an editorial team might count
articles ready for review. Make a small worksheet with fictional records.

| Article | Stage |
| --- | --- |
| Spring guide | Ready |
| Field notes | Editing |
| Interview | Ready |

Follow the [counting instructions](reviewed-totals.md#count-completed-training-records).
Use “Count articles ready for review” as the objective, select **Stage**
as the match column and enter `Ready`. Check that the report counts two
rows. Compare them with the original sheet. Then run a new assignment
for `Editing` and check that only Field notes matches.

When adapting this exercise, decide what one row represents and which
recorded value qualifies. Two reviews of one article count as two rows.
If a decision depends on a rule, such as a minimum score, try the
[Canvas exercise](canvas-rules.md) and inspect **Why?** before accepting
the result.

## 2. Pick an LLM provider

Start with the [sample workspace](quick-start.md) if you want to check
installation, calculations and document generation before choosing a model.
For Chat and other model-backed tasks, choose a route your organization
allows.

- **Local inference** — [Set up Ollama](run-with-ollama.md) when data must
  stay on your hardware. Keep tasks under review if the model misses details.
- **Hosted inference** — [Compare an API model](run-with-ollama.md#when-to-use-an-api-model)
  on the same synthetic task if local results fall short or you prefer
  hosted inference. Check provider pricing and data handling first.

In **Settings → AI**, select **Test Connection** on a configured provider.
This asks for a list of models. If a sample model selector appears, pick
the model you intend to use and choose **Run sample check**. This sends a
synthetic request and may incur charges. The choice is for this check only.

If the provider responds but **Configured model unavailable** appears,
check that your account has access to the selected model. For a local
model, check that it is installed. After correcting the configuration,
choose **Test Connection** again. You can also choose a different model
for the sample. Testing it leaves your default unchanged.

A pass verifies one structured answer. Before using the model for work,
try a representative example where you know the correct result and another
with a missing fact. Check whether the draft preserves the facts and asks
for the missing information. Keep external actions off during comparison.

See the [LLM Providers Guide](../guides/LLM_PROVIDERS.md) for configuration options.

## 3. Run a small pilot

Choose one recurring task. Agree on the source of truth, who can correct
a mistake, and which actions must always wait for approval.

1. **Prepare** two fictional records with similar names or identifiers.
   Give the employee only the sources it needs. Keep sending and external
   writes off.
2. **Verify** the selected record, inputs, calculation or decision, and
   draft. A correct total from the wrong record is a failed test.
3. **Correct** one input. Reopen the result, compare it with the original
   and confirm that only the intended output changed. Check the history
   for what happened before approving anything.
4. **Repeat** with a different record. Confirm that a one-off exception
   does not become a general rule. Keep a person responsible for any step
   that failed or could not be verified.

For a first automation, [route a request by topic](../workflow_automation/README.md#route-a-message-by-topic)
in the Full profile. Start with an internal notification and inspect the
run receipt before connecting an external action.

## Further reading

- [Agent training and graduation](../agents/graduation.md)
- [Permissions and oversight](../agents/governance.md)
- [Canvas mini-apps](../architecture/MINI_APPS.md)
- [API overview](../api/OVERVIEW.md)
- [Troubleshooting](TROUBLESHOOTING.md)
