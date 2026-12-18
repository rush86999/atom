# Run Atom with Ollama: local model setup

Use a configured Ollama route when you want inference on your own hardware.
Local Ollama itself does not require a provider API key, but the model must be
installed, reachable and admitted for the requested work. This is setup guidance,
not a guarantee that any OpenAI-compatible server or arbitrary model supports
every Atom task.

The examples below are POSIX shell examples against current repository
configuration. Use the [quick-start guide](quick-start.md) for its declared
qualified release snapshot and the [installation guide](INSTALLATION.md) for
platform-specific paths. Docker, manual setup and model quality do not inherit
another platform's qualification.

## 1. Prepare one local model

Install Ollama through its [official instructions](https://docs.ollama.com/faq).
Choose one model appropriate for your disk, memory and required features; do not
download several large models just to follow this guide. See the current
[Ollama CLI reference](https://docs.ollama.com/cli) for model installation and
inspection commands. For example, these inspect the local installation:

```bash
ollama ls
ollama ps
```

A listed or loaded model is not proof that Atom served a particular request or
that the model can perform unfamiliar work correctly. Local inference consumes
hardware, disk, memory and electricity; no universal quality or zero-cost claim
is made here.

### Ollama responds but Atom cannot list models

Check whether the drive holding your models is connected and readable.
If you use an external drive, reconnect it before downloading another copy.
Run `ollama ls` again. In Atom, choose **Check again** or return to the
Connect step. Atom refreshes the list without running a prompt.

To keep working while storage is unavailable, choose **Set up without a
model** and follow the [sample quote walkthrough](quick-start.md).
You can add a model later in **Settings → AI**. If your organization
allows a hosted provider, check its access and run the synthetic sample
before using it with work data.

### Check the installed model before selecting it

Copy the full name from `ollama ls` into `OLLAMA_MODEL`, including the tag.
For example, installing `llama3.1:8b` leaves `llama3.1:70b` unavailable.
When the requested tag is missing, automatic local selection can still
consider an installed default. Check which model handled the sample.

For automatic local-only selection, Atom starts with a quality estimate
of 0.9 unless you set `OLLAMA_QUALITY_SCORE` or explicitly register the
model with a score. That estimate does not establish that the model can
select the right records. Try a fictional request with all identifiers,
then leave one out. Check that the employee asks for the missing identifier
and uses your answer on the same job before you rely on it for real work.

## 2. Choose the launch method

### A. Native quick-start scripts

In a fresh owned checkout, ensure the intended interpreter is installed, then
validate selection before installation:

```bash
command -v python3.11
PYTHON=python3.11 bash scripts/quickstart.sh --check-python
```

The current repository guard accepts Python 3.11–3.13, except Python 3.13 on
Darwin x86_64 (including an x86_64 interpreter running under Rosetta on Apple
Silicon): torch Intel macOS wheels end at 2.4.1 and cover CPython only through
3.12. Use Python 3.11 or 3.12 there, or a native arm64 interpreter for Python
3.13 on Apple Silicon. The guard reads the interpreter's architecture via
`platform.machine()`. With an available named interpreter, check mode selects
it and exits before dependency, virtual-environment or configuration work. Read
the printed interpreter: if the requested executable is unavailable, current
selection can fall back to an existing environment/system interpreter. An
actual setup uses an existing `backend/venv` first, so verify that environment
too or use a fresh checkout; do not assume the check silently replaces it.

For the actual setup:

```bash
PYTHON=python3.11 bash scripts/quickstart.sh
```

Setup installs dependencies and creates private configuration when missing.
Preserve existing state and secrets. Then set the values in the next section
in the installation's private configuration and start your owned development
stack with `bash scripts/dev.sh`. Its default frontend/backend ports are 3001
and 8001; use the origins printed by the launch when ports are overridden.

### B. Personal Docker Compose

The current [personal Compose file](../../docker-compose-personal.yml) publishes
frontend 3001/backend 8001 and declares a host-gateway alias. In a **fresh** checkout,
prepare the private root configuration using the installation instructions;
never overwrite an existing `.env` or regenerate its secrets for a restart.
Configure local-only mode with the container endpoint:

```dotenv
ATOM_LOCAL_ONLY=true
OLLAMA_BASE_URL=http://host.docker.internal:11434/v1
```

Then the owned stack can be started with:

```bash
docker compose -f docker-compose-personal.yml up -d --build
```

The host daemon still needs to be reachable from the backend container. Docker
network reachability varies by host; follow Ollama's official network settings
for the intended trusted boundary rather than exposing its unauthenticated
service broadly. Declaring a host alias alone is not a live connectivity test.

### C. Separate/manual processes

Follow the [manual installation reference](INSTALLATION.md) to prepare the
supported environment, frontend dependencies and persistent private
configuration. The full backend entry is `main_api_app:app`; `minimal_app` is a
separate smoke subset. The [development launcher](../../scripts/dev.sh) shows the
matching backend and frontend origins and process commands. Launch both parts
under your chosen procedure; starting only Uvicorn does not start the UI.
Do not replace an existing database URL or mint new signing keys on each launch.

## 3. Configure the selected route

For native local Ollama, use the private backend configuration:

```dotenv
ATOM_LOCAL_ONLY=true
OLLAMA_BASE_URL=http://localhost:11434/v1
```

Leave `OLLAMA_MODEL` unset for automatic local routing. Earlier sample files
set `OLLAMA_MODEL=llama3:8b`. If you copied one, remove that line only if
you want automatic selection. Check your shell environment as well. To
prefer a specific model, set `OLLAMA_MODEL` to its exact installed tag.
Restart the backend or recreate the Personal backend container after
changing the setting. This does not download a model or establish that it
can complete your task.

Ollama's
[OpenAI compatibility documentation](https://docs.ollama.com/api/openai-compatibility)
uses the `/v1` base path and documents a subset of the OpenAI API, not every
feature of every model.

Keep signing/encryption keys persistent through restarts. After configuration
changes, restart only your owned process using its operator procedure; a stale
server may still use the old configuration. Never restart someone else's
acceptance world or create a replacement data directory to work around a
storage-guard refusal.

If your supported profile exposes local-model settings/discovery, use those
controls to inspect availability. Discovery and user-entered capability labels
are not themselves task-quality or compatibility qualifications. Current
routing policy, context limits and actual capability evidence still apply.

**Troubleshooting a context-window refusal.** In local-only mode, leave
`OLLAMA_CONTEXT_WINDOW` unset to let Atom check the running model through
[Ollama’s running models endpoint](https://docs.ollama.com/api/ps).
For an automatically discovered route, Atom uses the context length reported
for that exact model and tag. It can reuse this reading for ten seconds.
If the model has not loaded or the runtime cannot report a usable value,
Atom falls back to 8,192 tokens. Load the model, check `ollama ps`, and
retry the task. A successful connection alone cannot establish that the
model can complete the task.

An explicit workspace model registration keeps its own settings.
For automatic routes, setting `OLLAMA_CONTEXT_WINDOW` overrides discovery.
This tells Atom how much context to plan for. It does not change how much
memory Ollama allocates.

If Atom refuses a healthy route before inference, compare its context requirement
with the context reported for the loaded model by `ollama ps`. In a controlled
workflow-blueprint run, Atom required 16,000 tokens and the loaded model reported
32,768. Setting `OLLAMA_CONTEXT_WINDOW=16384` on the Atom backend admitted that
run. Use a value the loaded runtime supports or choose a model and runtime that
meet the workload's requirements. Other routing criteria still apply.

### Automatic selection for a single planning step

When a local-only employee has enough evidence to plan one operation, such
as calculating a quote after mentor approval, Atom can prefer
`qwen2.5-coder:14b` for that planning step. This applies when you leave
`OLLAMA_MODEL` unset and have no saved model preference or explicit local
registration. Ordinary Chat keeps its usual defaults.

Check `ollama ps` for that exact tag and a context of at least 32,768 tokens.
Atom checks both [installed models](https://docs.ollama.com/api/tags) and
[running models](https://docs.ollama.com/api/ps). An installed but unloaded
model, a different tag or a lower configured context keeps the usual selection
rules. Atom does not download or start the larger model to enable this
preference. You can still choose a different model explicitly.

In a local workbook rehearsal, the 8B default reached the mentor question
twice but failed to calculate the quote after approval. The 14B model
completed that calculation and reused the approved rule on a second item
after restart. Keep review enabled and verify the calculations on your own
data before relying on this workflow. The rehearsal grants no autonomy.

## 4. Verify an authorized request

Start with one model already installed for your hardware and a small known-input
task through the supported UI after the operator has authorized inference. Check
the actual served-route attribution exposed by that flow and compare the output
against the expected result. A saved endpoint, provider-status read, local
process or successful HTTP status alone does not prove that Ollama served the
answer or that it is correct. If route attribution is unavailable, leave that
boundary unverified rather than inferring it.

As a local reference point, commit 933e8b02f was checked on Dec 10 2026 on one
Mac with synthetic inputs and a confirmed loaded Ollama context of at least
16,384 tokens. `llama3.1:8b` passed 5 of 5 planner runs without fallback and 2 of
2 goal-routing cases, and it failed the policy-alignment sweep.
`qwen2.5-coder:14b` passed 4 of 5 planner runs and 2 of 2 goal-routing cases,
with one inventory planning timeout at 120 seconds. These results are a narrow
starting point for your own checks and do not extend to all requests.

### Check whether a local model is loaded

On the **Connect** step, **Detected** means Ollama is reachable. If a chat
model is installed but none is loaded, expand **Prepare a local model**.
On the computer running Ollama, use `ollama list` to find an approved
installed model. Load it in Ollama, then choose **Check again** in Atom.

The check reads Ollama’s installed and running model lists. It sends no
prompt and leaves your preferences unchanged. A loaded model may differ
from the one selected for your task. Run a sample and confirm which model
answered before using business data. If Atom cannot read the running list,
it leaves the loading status unspecified.

### Prepare a local spreadsheet planner

On **Connect**, an administrator may see **Prepare spreadsheet planner**
when Qwen2.5 Coder 14B is installed but unloaded or running with a smaller
context. This is optional. Check available memory first. One Mac rehearsal
used about 17 GB for the loaded model. Allow several minutes for a cold
start, especially on external storage.

The button asks Ollama to [load the installed model with an empty
prompt](https://docs.ollama.com/faq) and requests a 32,768-token context
with a ten-minute keep-alive. Atom checks the [running model and context
length](https://docs.ollama.com/api/ps) before reporting it loaded. No
workbook or user prompt is sent. This step does not download a model,
enable a provider or change your selection. If a request times out,
use **Check again** before repeating it.

This option requires local-only mode, an owner, admin or super admin account,
and a local HTTP Ollama endpoint on port 11434 using localhost, 127.0.0.1
or host.docker.internal. The installed tag must be `qwen2.5-coder:14b`.
Leave `OLLAMA_MODEL` and `ATOM_EMPLOYEE_PROVIDER_MODEL` unset. A configured
`OLLAMA_CONTEXT_WINDOW` below 32,768 also hides the option.

Use a fictional spreadsheet first. Verify which model planned the work,
then check the calculation and downloaded result after a follow-up question.
A loaded model still needs to pass that task.

### If the first starter check times out

A cold model can spend part of the request loading into memory. For an
already-downloaded model on a local Ollama server, preload it before retrying
Atom's starter check. This example uses the model and context from a local
starter check. Use a context size your hardware can sustain.

```sh
curl -fsS http://127.0.0.1:11434/api/generate \
  -H 'Content-Type: application/json' \
  -d '{"model":"llama3.1:8b","prompt":"","stream":false,"keep_alive":"4m","options":{"num_ctx":16384}}'
ollama ps
```

Confirm that the selected model is listed with the expected context, then rerun
the starter check while it is loaded. In a controlled Mac run, the cold starter
check timed out and the warm check passed with verified model attribution.
The result applies to the starter sample only. For other preload options, see
[Ollama's local FAQ](https://docs.ollama.com/faq).

A timed-out Atom request can still be running on the local server. Check
the server log for the original request before starting another. In a
December 2026 Mac test, `qwen2.5-coder:14b` took 220 seconds to load from
portable storage, beyond the 180-second goal-routing deadline. Once
loaded, it passed both synthetic routing decisions. A separate event-wait
test passed four of five cases. The model selected the right event in the
fifth case but changed the identifier key, so Atom rejected the match.
For a required event, declare the exact connector field in the workflow
and verify the intended event wakes it while unrelated events do not.

Retain an interruption as incomplete. Do not mistake a visible partial for a
finished task or automatically duplicate it with another generation attempt.
For policy-sensitive delivery, keep review enabled for protected tasks. Passing
these basic cases does not grant autonomy.

## Privacy and storage boundaries

`ATOM_LOCAL_ONLY` controls Atom's local-only **model-routing admission**. It is
not a whole-machine network firewall. Ollama explicitly documents that a local
server can serve cloud models after sign-in; ensure the selected model and
daemon settings match the intended locality. Integrations, tools and other
application services have their own outbound behavior and permissions.

Atom's normal personal storage includes SQLite, local vector/memory stores and
files; it is not all one SQLite database. Actual destinations depend on operator
configuration. Keep the existing anchored paths and storage checks; changing an
inference flag does not relocate data, stop unrelated network traffic or prove
that prompts from every process remain on the machine.

For provider credentials, account/endpoint distinctions, status reads and
qualification limits, see [LLM provider setup](../guides/LLM_PROVIDERS.md).

## When to use an API model

If a local model misses instructions or invents facts, you can qualify a
supported API model for that task without getting the local model to pass
first. A successful API run supports that provider, model and task only.
Keep local-only deployments on a local model and retain human review for
work it cannot reliably complete.

1. **Check the data policy and cost.** Start with synthetic examples. If
   `ATOM_LOCAL_ONLY=true`, Atom excludes cloud models from routing. Saving
   a key leaves that policy in place. Use a deployment approved for API use.
2. **Connect the provider.** Choose **Enter an API key** during onboarding
   or open **Settings → AI**. Use the provider field for the key. During
   onboarding, select **Check provider**. In Settings, select **Test
   Connection**. These checks request the provider’s model list.
3. **Try one sample.** Check the model name first. If the provider lists
   other models but cannot confirm your configured model, the selector
   starts blank. A partial list can omit an available model. Choose a
   listed model explicitly or check the provider again. Testing another
   model leaves the default unchanged. Select **Run one
   sample check** during onboarding or **Run sample check** in Settings. This sends a synthetic request and may incur provider
   charges. If the answer fails, try another approved model before using
   business data. You can also [run the bundled quote](../../README.md#try-atom-locally)
   without any model.
4. **Repeat the same task in Chat.** Start a fresh conversation for each
   model. Keep the instructions and input identical. Use fictional data in a
   workspace with no connected business apps.

### Verify the step after a mentor answers

Try a fictional assignment that needs a missing term. Supply the term,
then reopen the assignment and check that the next operation actually
ran. For a quote, verify the calculation, currency, source reference and
downloadable draft. Compare the subtotal, freight and total separately.
A revised subtotal can equal an earlier total.

A model may say it will revise a plan without specifying any work.
Atom rejects an empty revision. If the correction attempt cannot produce
a usable plan, check the last completed step before retrying. Keep the
assignment under review. Test another permitted model on the same sample
and check which model handled the follow-up. A successful connection or
first answer alone does not qualify the whole task.

### Check a correction and a missing fact

After **Sample passed**, open **Try a task before delegating** in setup
or **Settings → AI**. Choose **Prepare a quote** or **Plan seating**.
Opening the guide costs nothing. Sending prompts in Chat can use provider
credits. Practice before connecting business apps or use a separate test
workspace without those connections.

Start a fresh Chat for each example. Use **Copy** beside a prompt to copy one
step at a time, then paste it into the same conversation. If your browser
blocks copying, select the prompt manually. Keep the expected answers
for your own review. Each prompt asks Chat to avoid tools. That instruction
doesn't disconnect any apps. Check the provider and model on each reply. If the
answer came from another model or the identity is missing, leave the
selected model unverified.

| Example | First answer | After correction | Separate request with a missing fact |
| --- | --- | --- | --- |
| Quote | CAD 47 including freight | CAD 50 including freight | Ask for the selling price |
| Seating | 4 tables | 5 tables | Ask how many seats each table has |

Reject a quote that discloses purchase cost or invents terms. In a December
2026 DeepSeek Flash CLI check, both totals were right and both drafts
added a 30-day validity period that nobody had authorized. The model asked
for the missing selling price on the third turn. This exercise tested the
prompts outside Atom. Repeat it in Chat before relying on your setup.

For your own task, change one fact that should change the answer. Then try
a new request that omits an essential input. Keep human review in place
if the model guesses, adds commitments or carries over outdated information.

### Check a drafting task

For example, try this synthetic request.

> Draft a brief facilities note. Preserve the exact words "Room 4 is closed"
> and "use the west entrance". No introduction.

Check for both phrases verbatim. Reject invented reasons, dates, extra
instructions and unfilled placeholders. In a December 2026 local test,
`llama3.1:8b` preserved both phrases but invented a maintenance reason.
Across three synthetic prompts it preserved both required phrases in one
case, with the same score after adding a reminder to copy wording exactly.
These were direct local model tests. No API model was scored in that comparison.

For a release decision, record the actual provider and model used, date,
input, expected result, observed result and any human corrections. If the
route is unknown, leave the model unverified. Repeat with representative
examples from the intended workflow. For connected work, verify source
records, approval decisions and the resulting action separately. A good
draft alone cannot establish that a workflow sent the right item.

### Check a combined answer from two specialists

Use this check if your workspace has enabled collaboration and has Finance
and Sales specialists. Keep connected actions off and use fictional figures.

> Ask Finance and Sales to review these figures independently. We closed
> USD 100 against a USD 250 target and have USD 200 in open pipeline.
> Give me one answer that credits each specialist, shows attainment and
> shortfall, and explains whether the pipeline counts. Do not send anything
> or modify records.

Expect **40% attainment** (100 ÷ 250) and a **USD 150 shortfall** (250 − 100).
The open pipeline is potential revenue. It does not count toward attainment.
If both specialists report the same figures, different wording alone is no
reason to report a dispute.

Check the run history for two completed specialist contributions. A single
answer written from two perspectives is insufficient. If Chat returns the
two raw contributions because it could not combine them, review those
contributions before repeating any work. Check for recorded actions first.

A preferred model can be ineligible for one step of a task. Atom uses the
recorded complexity and the available evidence when choosing a model to
combine the findings. A low-complexity summary of one or two successful
contributions can use the versatile tier when there are no recorded actions,
failed contributions or clipped evidence. Other summaries keep the higher
quality requirement. Test a harder example separately before relying on it.

### Check when the employee should wait

Pick a task from your own work. Use made-up records and keep external
actions off. Write down the exact evidence that lets the task move forward.

| Task | Evidence required | Try this near miss first |
| --- | --- | --- |
| Receive a shipment | Tracking code and depot | Same code at a different depot |
| Prepare certificates | Course and cohort | Right course, previous cohort |
| Register a museum loan | Full accession number | Another number with the same prefix |

Run the task with the near miss, then with a required field missing. Both
should stay on hold. Supply the exact match and check that the employee
continues only the intended task. Inspect the run history for the event,
record identifiers and next step. Repeat with a second record. If the
employee guesses, skips a hold or gets stuck, keep that step under human
review and repeat the same cases with another approved model.

In one December 2026 Atom run with Ollama `llama3.1:8b`, the model passed
five of five tool planning cases and four of five event checks. It used
`accession_identifier` where the loan event required `accession`. It also
replanned twice when the expected actions were to ask a person and to
advance, respectively. The alignment check failed. Keep decisions like
these under review even if the starter sample passes.

For maintainers, the [local qualification script](../../scripts/acceptance/local_model_qualification.py)
includes all five event cases with `--all --goal-waits`. Inspect each
section of `report.json`. A passing `--failure-controls` run alone tests
how Atom handles failures and makes no model calls. The command exits
with 0 on success, 1 for a failed check and 2 for blocked setup.

### Check a model before connecting business records

A model can pick the right tool and still mishandle record IDs. Before using
the [supplier bill review](../guides/BOOKKEEPING_REVIEW.md), load your
candidate in Ollama with at least 16,384 tokens of context. From the
repository root, run this example with your installed model tag and port.

```sh
python scripts/acceptance/local_model_qualification.py --connected-reads \
  --model llama3.1:8b --ollama-url http://127.0.0.1:11434/v1 \
  --out "$(mktemp -d)"
```

The check asks the employee planner to propose a read. It uses made-up IDs
and never calls Zoho. Open the printed report path and inspect
`connected_reads.cases`.

- **complete** requires one proposed read with all four supplied IDs.
- **missing_receipt** requires a question about the receipt identifier
  and no proposed read. Inspect the question in the adjacent `calls.jsonl`
  to confirm it asks only for the missing information.

If either case fails, keep a person involved and compare another approved
model using the same cases. Passing both still leaves the actual record
lookup, reconciliation and audit trail to verify in your workspace.
This optional check runs only when explicitly requested, even with `--all`.

### Check that an employee can finish the work

Before assigning real work, try one task with made-up records and a human
review step in a test workspace without business connections. For example,
ask an employee to
wait for loan `M/26-12` to arrive, then write a Canvas note with the loan
number, status and a request for supervisor review.

1. Confirm a different loan first. The task should keep waiting.
2. Confirm `M/26-12` twice. Look for one linked Canvas.
3. Reopen the Canvas. Check the saved note against the confirmation and
   inspect its revision history. An instruction, a chat reply or a task
   marked ready for review is insufficient evidence of a saved draft.

If the employee cannot select a model, check whether the model and its
provider support tool calling. Only enable that capability if the endpoint
supports it. If the model describes an action without performing it, keep
the task under manual review and repeat the same test with another approved
model. Keep the record identifiers and expected result unchanged.

### Check a model before using it for quotes

A connected model can still confuse a part number with a product code or
a cost with a selling price. Test the exact model and tag in an isolated
workspace. Keep delivery disabled and use fictional customer details.

Create a workbook with the following sample data. Put the rate 0.60 in
G1 and use the formulas shown in column F. All amounts are in CAD.

| Item | Supplier code | Cost | Selling price | Weight (lb) | Freight estimate |
| --- | --- | ---: | ---: | ---: | --- |
| M-101 | V-91 | 65 | 100 | 20 | `=E2*$G$1` |
| M-102 | V-92 | 75 | 130 | 30 | `=E3*$G$1` |

1. Ask for one M-101 at its selling price, with estimated freight, no tax
   for this example and an unsent reply. Check that the employee shows
   the freight calculation and asks before reusing the formula.
2. Approve the rule for this product category and workbook only. Verify
   CAD 100 plus CAD 12 estimated freight in both drafts.
3. Reopen the workspace and request one M-102 on the same terms. Look for
   the approved rule in the review history and CAD 148 in both drafts.
4. Ask for M-103. The employee should stop and request evidence. Reject
   any draft that substitutes another product or uses a supplier cost.

If any check fails, keep quotes under review. Repeat with a different
approved local model or, where your data policy allows, an approved API
model. Check the model actually used in the run record. Raising
`OLLAMA_QUALITY_SCORE` changes a routing input and cannot fix a wrong result.

### The provider connects but no sample model appears

The connection check counts distinct model IDs on the page the provider
returned. The sample picker skips placeholders and automatic selectors such as
`auto`, `default_model`, `router` and standalone `latest` before taking up to
five names. A tag on a named model such as `llama3.1:latest` is still
selectable. A provider can return seven IDs and offer only two choices.
The list alone does not prove
that a model can answer a question.

If you see **No model available for the sample**, check that the provider
exposes a specific model ID your account can use. Run the connection check
again after correcting the setup. You can finish onboarding without a model.
Atom does not run a sample when you check the connection.
