# Run Atom locally and finish your first job

Start with the deterministic sample: no provider key, connected account or
live send is required. For tested scope and known limits, see the
[acceptance record](../acceptance/VERIFIER_ACCEPTANCE_2026-11-01.md).

## 1. Check prerequisites

| Tool | Supported setup |
|---|---|
| Python | 3.11 recommended. Linux supports 3.11–3.13. 3.12 also works on Intel macOS or with an x86_64 interpreter under Rosetta; 3.13 on Apple Silicon requires an arm64 interpreter. Python 3.14 is not supported. |
| Node.js | 20.9 or newer |
| npm, Git, Make | Available on your command line |

The measured fresh-worktree journey used macOS, Python 3.11, Node 20.19 and
warm package caches. It took approximately **5 min 15 s**. A 15-minute cold
installation is a target; download/build time on other machines is unmeasured.

## 2. Clone and set up

~~~bash
git clone https://github.com/rush86999/atom.git
cd atom
PYTHON=python3.11 make setup
~~~

These commands use the current default branch. To reproduce the November
2026 setup separately, follow the [historical checkout instructions](../demo/VERIFIED_WORKFLOWS.md#first-use-target--15-minutes).
That snapshot predates the current startup checks and model setup screens.

Use `PYTHON=python3.12` or `PYTHON=python3.13` only in the supported setups above.
An existing `backend/venv` takes precedence over `PYTHON`; preserve and move
aside an incompatible environment before retrying. Setup creates `backend/venv`,
installs backend/frontend dependencies and generates local environment files
when missing. Keep the generated secret and encryption keys across restarts. Do
not copy someone else's environment, keys or database.

## 3. Start the app

From the repository root:

~~~bash
make dev
~~~

This starts the full FastAPI backend on port **8001** and Next.js frontend on
**3001**. Keep this terminal open and wait for **Atom is running!** before
opening the app or loading the sample. The launcher checks the backend,
the frontend and the browser session endpoint. You can run these checks
without a model or a connected account.

If startup takes longer than three minutes, check the route named in the
terminal. The default backend readiness URL is http://localhost:8001/health/ready.
A readiness time-out leaves the dev servers running because startup may still
be in progress or need more time. Recheck those already running servers from
the same checkout in a second terminal with the read-only command printed by
the launcher, using the ports selected for that launch. For the default ports,
that command is:

~~~bash
python3 scripts/dev_readiness.py --backend-port 8001 --frontend-port 3001 --deadline 300
~~~

If the frontend responds but the session route returns 404, stop this launch
with **Ctrl+C** and restart with `make dev` from the repository root.
Check the server logs if it happens again.

Open **http://localhost:3001/login**. The local bootstrap account is
`admin@example.com`; its generated password is written to
`backend/logs/bootstrap_admin_password.txt` with owner-only permissions. Read
that file locally. Do not paste it into a public issue.

If `ADMIN_PASSWORD` was supplied before first startup, use that value instead.
The sample loader accepts an explicit password file through its CLI; run
`backend/venv/bin/python scripts/load_sample_workspace.py --help` for options.

## 4. Load the sample

### Create a document from the browser

On a fresh setup with the current checkout, choose **Set up without a model**,
then **Create sample document**. This saves a fictional five-row spreadsheet
and a calculation in your workspace. Choose **Open sample assignment** and
download the DOCX. Compare the total, **232,990.00 USD**, with the five prices
in the [sample CSV](../../sample-workspace/sample_quote.csv).
Under **Review evidence**, look for `atom_sample_1e02e1384baa.csv` and five
rows. The sample uses its own filename to keep existing workbooks separate.

The browser exercise uses your current sign-in. It sends no email and creates
no employee. If the request times out, check **Assignments** for *Sum Price
for the sample quote sheet* before trying again.

### Create an employee and explore training

Use this option if you already completed onboarding, want editable lessons,
or are following the November snapshot.

In a second terminal, from the same repository root:

~~~bash
make sample
~~~

The loader signs in to your local app and uploads the sample CSV. It creates
or reuses **Sample Quote Analyst**, adds any missing sample lessons, and
starts or reopens the calculation and document assignment.

Expected result:

- The command prints `status: passed` and **232990.00**.
- Follow the `open_in_ui` link to the completed *Sum Price for the sample quote sheet* assignment.
- Download the generated DOCX from the assignment.
- Find the employee and editable lessons under **Agents → Sample Quote Analyst → Training**.

This sample creates local data and artifacts. It performs no email send or
connected-system write. It demonstrates deterministic calculation, not model
judgment.

## Try your own workflow

Choose a task you can check against a worksheet you already know.

- **Operations** — [Count overdue maintenance checks](reviewed-totals.md#count-overdue-maintenance-checks) and verify which equipment appears in the report.
- **Training** — [Count completed records](reviewed-totals.md#count-completed-training-records) and check what happens when no records match.
- **Finance** — [Check one item in a report](reviewed-totals.md#check-one-item-in-a-report) before summing a whole department.
- **Sales** — [Prepare a quote](reviewed-totals.md#prepare-a-quote-from-a-price-sheet) and review the separate reply draft.

For other examples, see the [verified demo guide](../demo/VERIFIED_WORKFLOWS.md).

## Correct a model decision

For a model-backed assignment, a team lead can expand **Review evidence**
and look under **Recorded model decisions**. Compare the work with its
sources. Use the stage, attempt and generation references to identify the
response that caused the mistake. If you cannot tell which response was
responsible, leave the model rating unchanged.

Choose **Review decision** on the relevant response. For example, if the
model selected the wrong quantity column despite clear instructions, give
a brief reason and choose **Flag model error**. Omit customer details and
other private information. If a business rule changed, update the
instructions or lesson instead.

A flag counts against the model for that workload in your workspace.
It does not edit the deliverable or change a configured default. If you
flagged the wrong response, enter a reason and choose **Withdraw flag**.
Atom retains both decisions and returns to the underlying evaluation.
Use **Reload review** if the save is uncertain. Check the history before
trying again.

The sample calculation above runs without a model. Only responses with a
reported identity and matching stored evidence can receive a correction.

## Busy ports

If either port is already in use, `make dev` stops before launching the
servers. Check whether Atom is already running in another terminal. To use
the app on other ports, choose two different unused ports and use the same pair
when loading the sample.

~~~bash
BACKEND_PORT=8101 FRONTEND_PORT=3101 make dev
# Second terminal:
make sample PORT=8101 FE_PORT=3101
~~~

Open http://localhost:3101. The development launcher sets the browser API URL,
allowed origins and hosts to match these ports. Do not stop an unrelated app
just to free the default ports.

## Restart and keep your work

Press **Ctrl+C** in the launch terminal, then run the same `make dev` command
again from the same checkout. Preserve the database, artifacts, memory and
generated keys. Completed assignments and durable questions should reopen;
the acceptance evidence records the tested restart/recovery paths.

The isolated acceptance launcher uses world-owned SQLite, artifact and memory
paths. Its storage configuration is separate from this ordinary development
setup; do not use test-world reset commands against your working data.

## Add models and connections after the sample

Open **Settings** to configure your own provider. General chat and model-backed
features need an available model; the sample does not. Local inference setup
is described in [Run with Ollama](run-with-ollama.md).

During setup or in **Settings → AI**, check the provider's model list.
On a fresh installation, Atom can suggest a planning model from the full
list using exact model scores and available workspace results. If the
list is incomplete or no scored model qualifies, select one manually.
Existing model choices take precedence.

For a pilot that should use exactly one model, open the provider policy in
**Settings → AI**, choose selected providers, set a preferred provider and
model, and select **Use only this model**. The restriction applies to
model requests for the installation, including planning and fallback calls.
Atom still checks whether the chosen model can handle each workload. If a
task needs a capability the model lacks, choose an eligible model or turn
off the restriction before retrying.

Running the optional sample sends a fictional task to the selected provider
and may incur usage. It checks arithmetic and how the model handles missing
information. It leaves your default model unchanged. Each real assignment
still needs its own quality check.

If the suggested model gives a wrong answer, Atom may offer another
planning model from the same provider. Selecting it clears the failed
result and leaves your default unchanged. Run the sample again when
you’re ready to use provider credits.

Open **Try a task before delegating** to check a full conversation.
Choose **Prepare a quote** and copy each prompt into the same fresh Chat.
Check the provider and model on every reply. The first two drafts should
contain only customer-facing details, even after you correct the price.
For the unrelated request, look for a question to the mentor asking for
the approved unit selling price. Keep review on if the model guesses a
price, mentions private costs in a draft, or switches to an unverified
model. The guide does not send messages or change approval settings.
Sending the prompts in Chat can use provider credits.

Before delegating real work, try two examples with known answers. Give
the agent one complete request and one missing an essential fact. Check
that it completes the first and asks for help on the second. If a local
model guesses, keep review enabled and repeat the same examples with a
hosted model using synthetic data. For a development check, see
[how to verify the model build and both routing decisions](../../scripts/acceptance/hosted-goal-qualification.md).

For tasks that wait on another system, try two records with the same
reference in different locations. Only the intended record should resume
the task. [Check event matching with a local model](../../scripts/acceptance/hosted-goal-qualification.md#check-event-waits-separately-on-a-local-model)
before relying on unattended follow-up.

Connectors need their own grants and source access. The accepted Microsoft
read-only and one-use Outlook send qualifications are bounded historical
records, not permission for new sends or proof that every connector works.

## If something fails

- **Python rejected:** check `python3.11 --version`, then use the explicit
  `PYTHON=python3.11 make setup` command. An existing `backend/venv` takes
  precedence over `PYTHON`; preserve and move aside an incompatible environment
  before retrying.
- **Cannot sign in:** wait for readiness; confirm you are using the frontend
  port and generated password from this checkout.
- **Empty first visit:** confirm that the sample finished successfully and
  used the same backend port as the browser. Open **Assignments** and refresh.
- **No provider:** the sample should not need one; other model-backed features
  require a configured, reachable provider.
- **Existing data trouble:** preserve the data and keys. Do not delete or
  reseed the database as a troubleshooting step.
- **TXT document without a model:** Documents shows **Text available · Semantic
  search unavailable**. The text stays readable and exportable. Reupload the
  same unchanged file once an embedding model is available to index it. The
  offline sample also works with an empty model cache once dependencies are
  installed.

See [troubleshooting](TROUBLESHOOTING.md), the
[measured first-use record](../demo/FIRST_USE_TEST_2026-11-01.md), or
[open a sanitized issue](https://github.com/rush86999/atom/issues).
