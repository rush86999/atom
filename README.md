# Atom — Self-hosted AI workflow automation with human review

**Delegate spreadsheet work, document drafting, and request routing to AI agents
you can teach and supervise.**

Atom is an open-source workspace for operations teams and developers building
repeatable business workflows. Give an agent your spreadsheet or connected
records and teach it how your team does the work. Review the source data,
calculations, and draft before approving an action. Save approved corrections
as guidance the agent can reuse on similar assignments.

[Run the sample without an API key](#try-atom-locally) ·
[Explore verified workflows](#see-what-an-employee-can-do) ·
[Share your use case](#bring-a-workflow)

- **Sales operations** — Check how a quote was calculated, then download the
  Word document for review.
- **Operations and finance** — Review spreadsheet calculations, teach inventory
  rules in Canvas, and route requests by topic to the right workflow.
- **Internal tools teams** — Build Canvas mini-apps for repeatable data entry
  and calculations, and add human review where your process calls for it.

## Try Atom locally

**Turn five fictional prices into a Word document you can check.** Start
without a generative AI model, API key or connected account. Atom saves the
sample spreadsheet and assignment in your workspace. Nothing is emailed.

You’ll need Git, Make, Python **3.11–3.13** (3.11 recommended), Node.js **20.9+**,
and npm. On Intel macOS use Python 3.11 or 3.12: torch Intel wheels end at 2.4.1
and do not cover CPython 3.13. On Apple Silicon, Python 3.13 requires a native
arm64 interpreter, not x86_64 under Rosetta. Setup downloads dependencies. After
setup, the sample quote can complete offline with an empty embedding cache. For
that setup, start Atom with `HF_HUB_OFFLINE=1 make dev`. Document vector search
needs local embedding files, which Atom may download when network access is
available.

~~~bash
git clone https://github.com/rush86999/atom.git
cd atom
PYTHON=python3.11 make setup
make dev
~~~

1. Open [Atom](http://localhost:3001) and sign in as `admin@example.com`
   with the generated password in `backend/logs/bootstrap_admin_password.txt`.
2. During setup, choose **Set up without a model** → **Create sample document**
   → **Open sample assignment**.
3. Check **232,990.00 USD** against the [five prices in the CSV](sample-workspace/sample_quote.csv).
   Expand **Review evidence** to see which sheet Atom used, then download
   the Word document.

![Completed sample showing the CSV calculation, USD 232,990.00 total and Word download](docs/demo/evidence/browser-sample-result.png)

[See the expanded evidence](docs/demo/evidence/browser-sample-evidence.png)
to compare the source version, row count and document checksum.

**Want to teach an employee?** Run `make sample` in a second terminal from
the same checkout. This also creates **Sample Quote Analyst** and editable
lessons under **Agents → Sample Quote Analyst → Training**. You can use this
route if you already finished setup.

For install options, alternate ports, and a reproducible checkout, see the [quick start](docs/getting_started/quick-start.md),
[workflow walkthrough](docs/demo/VERIFIED_WORKFLOWS.md#first-use-target--15-minutes),
and [first-use test record](docs/demo/FIRST_USE_TEST_2026-11-01.md).

## See what an employee can do

| Workflow | What you can inspect |
|---|---|
| **Prepare a sales quote** | Map unfamiliar spreadsheet columns, apply taught pricing rules, and review the source-grounded total and formatted document. |
| **Review grants using the same tools** | Use a different business domain to inspect the same teaching, clarification, calculation, and document mechanisms. |
| **Edit and reopen a workbook** | See a tested 24-sheet workbook retain identifiers and supported formulas through recalculation, export, and restart. |
| **Resume when missing information arrives** | Follow a controlled 48-hour trial in which an authorized answer resumed the original assignment after a restart and led to one recorded action. |
| **Coordinate a training session** | Follow a checklist that waited separately for venue and instructor replies, resumed across five processes, and produced a verified Word document. |

[Workflow walkthroughs and evidence](docs/demo/VERIFIED_WORKFLOWS.md) ·
[48-hour assignment replay](docs/acceptance/evidence/task_wait_real_48hour_original_d6d9b82a8/README.md) ·
[Training coordination replay](docs/acceptance/evidence/training_repeated_elapsed_20261207/README.md)

## Route requests by topic

Try a training request, a service ticket, or a question about an invoice.
In the [Full profile](docs/deployment/DOCKER_DEPLOYMENT.md#enable-workflow-automation),
open **Automations → Topic Routing Starter**. Set your own categories and
try a message that should go to review. A configured model classifies the
text. The starter notifies you inside Atom, so you can inspect the run
receipt before connecting an external action.

[Build a routing rule](docs/workflow_automation/README.md#route-a-message-by-topic) ·
[Connect Outlook events](docs/workflow_automation/README.md#start-a-workflow-from-outlook-events)

## Train an agent, then put its training to work

- **Teach your process.** Save business rules, field mappings, accepted
  corrections, and document instructions as reusable lessons. New work can
  take up the latest approved teaching. In-progress work can keep its accepted
  instructions across a wait and restart on supported paths.
- **Review and correct the result.** Inspect the sources, calculations, and
  deliverable. Accept a correction as training for later work in the same
  context. These lessons supply business context to the agent at run time.
- **Decide when an agent needs approval.** Use permissions, policies, and human
  checkpoints on supported actions. Review what the agent used, what completed,
  and what still needs a decision.
- **Teach a rule with your own data.** [Try the seven-row inventory example](docs/getting_started/canvas-rules.md#review-stock-with-ordered-rules).
  See why a hold takes priority over low stock, correct two missing values
  and review the result in Canvas. This example runs without a model key.
- **Build a small tool for repeat work.** [Canvas mini-apps](docs/architecture/MINI_APPS.md)
  combine an interface, logic, and state for tasks such as data entry or
  calculations. Running them requires a [supported host setup](docs/deployment/FIRECRACKER_HOST_SETUP.md)
  and validation of the generated logic.

[Teach-and-correct walkthrough](docs/demo/VERIFIED_WORKFLOWS.md#teach-and-correct) ·
[Agent training and graduation](docs/agents/graduation.md) ·
[Permissions and oversight](docs/agents/governance.md)

## Connect business data and choose a model

For your first AI draft, choose a supported provider in **Settings → AI**.
Use a local model when the work needs to stay on your hardware. If it
misses instructions or invents details and your data policy allows it,
[compare an API model on the same task](docs/getting_started/run-with-ollama.md#when-to-use-an-api-model).
Check the draft against its sources before enabling connected actions.

[Run with Ollama](docs/getting_started/run-with-ollama.md) ·
[Office automation](docs/guides/ATOM_OFFICE_AUTOMATION_GUIDE.md) ·
[Configure integrations](docs/guides/OAUTH_QUICK_SETUP_GUIDE.md)

An Atom deployment serves one tenant with user, role, and workspace boundaries.
If you connect a cloud model or other service, the data you explicitly send to
it follows that service’s terms and access permissions.

## What you can rely on

The walkthroughs identify the tested commit, setup, and result for each
demonstration. The sample quote and verified local workflows are the best
starting points. Connector behavior, discretionary model judgment, sustained
multi-worker operation, and production recovery have their own acceptance
requirements. Evaluate your intended workflow and deployment against those
requirements before relying on them in production.

| Reference | Use it to |
|---|---|
| [Reproducible first-use snapshot](https://github.com/rush86999/atom/tree/successor-first-use-2026-11-01) | Reproduce the repaired acceptance snapshot. Check out `successor-first-use-2026-11-01` before `make setup`. |
| [Acceptance evidence and repairs](docs/acceptance/VERIFIER_ACCEPTANCE_2026-11-01.md) | See what the frozen local and controlled-provider campaign covered. |
| [Current product goals and evidence](docs/engineering/CURRENT_GOAL_MAP_2026_11_17.md) | Check separately verified capabilities, limitations, and open work. |
| [Deployment guide](docs/deployment/README.md) | Choose the deployment setup and prerequisites for your use. |

## Bring a workflow

If you’re evaluating self-hosted AI for your team, **star Atom on GitHub** to
save it and find it again when you’re ready to try a workflow.

What recurring job does your team want to hand off?
[Share a workflow in GitHub Discussions](https://github.com/rush86999/atom/discussions/new?category=ideas).
Use a sanitized example of what starts the work, the result you need, and where
a person should review it.

If you hit a reproducible problem, [open an issue](https://github.com/rush86999/atom/issues)
with your operating system, Atom version, and the smallest example you can share.

## Documentation and contributing

[Documentation](docs/README.md) ·
[Troubleshooting](docs/getting_started/TROUBLESHOOTING.md) ·
[Architecture](docs/architecture/README.md) ·
[Contributing](CONTRIBUTING.md) ·
[AGPL v3 license](LICENSE.md)
