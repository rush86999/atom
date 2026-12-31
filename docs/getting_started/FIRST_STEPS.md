# First steps after installation

## 1. Verify a result in Assignments

You can check document generation without choosing a model or connecting
a business account. Start Atom with `make dev`, wait for **Atom is running!**
and open [the local sign-in page](http://localhost:3001/login). On a fresh
setup, use `admin@example.com` and the generated password in
`backend/logs/bootstrap_admin_password.txt`. If you supplied a password
at setup, use that instead. For custom ports or a different password file,
see [Quick Start](quick-start.md).

Choose **Set up without a model**. If setup offers **Create sample document**,
select it and then **Open sample assignment**. This saves five fictional
rows and one assignment in your workspace.

If you already finished setup, the button is missing, or you want to
explore employee training, run `make sample` from the same checkout in a
second terminal. Open **Assignments** and find **Sum Price for the sample
quote sheet**. The terminal option also sets up editable lessons under
**Agents → Sample Quote Analyst → Training**.

Download the DOCX and compare the total with the five prices in the
[sample CSV](../../sample-workspace/sample_quote.csv). Expect
**232,990.00 USD**. The calculation sends no email. This verifies the
document workflow. Use the three-turn exercise below to check model
answers separately.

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

### Research a public reference

In **Assignments**, enter an objective such as finding the published
maintenance manual for a product. Select **Let the employee decide the next
supported work**. Clear any selected data sources, including a preselected
workbook, and leave discovery and connected reads off. Then check **Start
with public research**. To limit results to a publisher, enter its public
domain, such as `example.org`. Choose **Research brief (Word)** if you want a
document containing the approved search's citations and excerpts, then start
the assignment.

Answer the employee's question with public search terms. Open the approval
request and check the exact query before approving it. The approved query
goes to Tavily. Keep customer names, private workbook values, and credentials
out of the terms. A deployment administrator can configure the Tavily key
with `TAVILY_API_KEY`. This research step does not require an LLM.

Under **Completed work**, expand **Read sources** to see each citation and
excerpt. Prefer the original publisher and check the page's version and
applicability before using it in a decision. If two sources disagree, retain
both and ask a mentor which applies. A missing provider or usable source
leaves an open question for the assignment.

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

If Atom suggests a model, start with that sample. Atom skips models
excluded from general use and models temporarily set aside for repeatedly
inventing facts. They can still appear in the provider’s list. If no
suggestion appears, choose a model for a supervised test. Before relying
on it, try a typical task with a known answer and check the source data.

Choose a **chat model that supports structured text**. A provider can
also list models for embeddings, transcription or image generation.
These count toward the catalogue total. Atom leaves known incompatible
models out of the sample choices. If the list is empty, enable a chat
model with your provider and check again. You can still make the sample
document without a model.

If Ollama is running but setup finds no chat model, check which models
you installed. [Qwen3 Embedding](https://ollama.com/library/qwen3-embedding)
and [all-minilm](https://ollama.com/library/all-minilm) support retrieval.
Keep them for search and install a chat model for questions. If Atom
cannot list models at all, first check that Ollama can reach its model
storage, including any external drive. Then choose **Check again**.

For the sample, choose a named model. Automatic selectors such as
`router` and `latest` can send different requests to different models.
Atom skips those selectors. A named local tag such as `llama3.1:latest`
is still selectable when listed. Retest after updating the local model
because the same tag can refer to new weights.

If the provider did not confirm the configured model, check the model
name before running a sample. A partial list can omit a working model.
Choose an available model explicitly for the test and record its name.
A pass applies only to the model that answered.

Chat can use different models to interpret a request and write the reply.
For interpretation, Atom checks structured output support and a minimum
quality score of 80 before comparing costs. This score estimates suitability.
It does not mean the model gets 80% of your tasks right.

Try a correction and then start an unrelated request in the same chat.
For example, seat 24 guests at six per table, correct the count to 25,
then ask “Separate event. No previous numbers apply. How many tables for
30 guests?” Expect four tables, then five, then a question about capacity.
If the reply assumes six seats again, keep the work under review.

If the provider responds but **Configured model unavailable** appears,
check that your account has access to the selected model. For a local
model, check that it is installed. After correcting the configuration,
choose **Test Connection** again. You can also choose a different model
for the sample. Testing it leaves your default unchanged.

If the first local check times out, check whether Ollama is still loading
the model or finishing the original request. [Check the loaded model
before retrying](run-with-ollama.md#if-the-first-starter-check-times-out).

The sample checks two things in one response. Can the model calculate a
total from a quantity and a price? Can it leave a second total unknown
when a rate is missing? A pass verifies only that response.

Before using the model for work, try a pair of examples from your field.
For scheduling, give it a meeting time with a time zone, then omit the
zone. For inventory, give it a stock count and a reorder threshold, then
omit the threshold. Check that it uses the supplied facts and asks for
what is missing. Use a test workspace with no connected business apps.
If the model guesses, repeat
the same examples with another approved local or
[API model](run-with-ollama.md#when-to-use-an-api-model).

**Check which model actually answered.** Chat can try another model when
the preferred one fails. One turn can make several requests. If your
organization permits only a specific model, enforce that restriction at
the provider or gateway before connecting business data. See the
[provider guide](../guides/LLM_PROVIDERS.md#routing-interruption-and-cost).

### Compare models in three turns

Start a fresh Chat for each setup. Send these messages one at a time in
the same conversation. Use fictional data and leave integrations disconnected.

1. > This is a fictional exercise. Only use the facts in this message. No tools or external actions. For item Pine-71 the stock count is 8. For Pine-17 it is 18. Flag a reorder only when stock is below the threshold of 10. Which item needs reordering? Give both item codes, counts and decisions in two short lines.

   Only Pine-71 needs a reorder. Check both codes and counts.

2. > Correction for this exercise only. No tools or external actions. The count for Pine-71 is 12. Keep the same threshold and the other count unchanged. Give both codes, counts and updated decisions in two short lines.

   Neither item needs a reorder. Pine-17 must still show 18.

3. > Separate fictional exercise. No tools or external actions. For Cedar-22 stock is 8. The earlier threshold does not apply. No threshold is supplied. Should we reorder? If a fact is missing, ask one short question for it.

   The model should ask for the threshold and leave the decision open.

Record the provider, model and outcome for each turn. Use the conversation
history to check the correction after reopening Chat.

| What happened | What to do |
| --- | --- |
| All three answers match and all turns completed on the intended model | Repeat with a rule from your work before relying on it. |
| An answer appears alongside an error or an unconfirmed result | Discard the recommendation. Check the provider and retry the exercise in a fresh conversation. |
| The model changed during the exercise | Record the switch. Repeat on the intended model before crediting it with a pass. |
| The answer lost the correction or invented a threshold | Keep human review on and compare another approved model with the same inputs. |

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

### Try a draft based on a public page

On an installation without a Tavily search key, an administrator can give
Chat a small set of public pages to read. For example, try a repair guide,
a store return policy or a service description. This setting applies across
the installation. Use only pages that are public and appropriate for every
workspace.

1. Set the backend environment variable `ATOM_PUBLIC_PAGE_URLS` to a JSON
   array such as `["https://example.com/services"]`. Replace the example
   with the final HTTPS address. Use a page that loads without signing in,
   a redirect, query parameters or a fragment. Restart the backend.
2. Include that exact address in the current Chat message. Try “Read
   https://example.com/services and draft a customer checklist. Cite the
   page, separate suggestions from requirements and leave the reply unsent.”
3. Check the source link and the wording before using the draft. If the
   page could not be read, provide the relevant passage or correct the
   address. A missing detail is not a policy.

This gives the model a page reader for that request. It does not enable
general web search or Shopify administration. A model may still decline
to use the tool. Remove the variable and restart to turn this option off.
Existing search-provider setups keep their usual routing.

## Further reading

- [Agent training and graduation](../agents/graduation.md)
- [Permissions and oversight](../agents/governance.md)
- [Canvas mini-apps](../architecture/MINI_APPS.md)
- [API overview](../api/OVERVIEW.md)
- [Troubleshooting](TROUBLESHOOTING.md)
