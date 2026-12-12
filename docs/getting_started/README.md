# Get started with Atom

[Install Atom and run the sample](quick-start.md) to see an agent read
five records, calculate **232,990.00 USD** and prepare a Word document.
You can verify the result before connecting an account or choosing a model.

For the native setup, use Python 3.11–3.13, Node.js 20.9 or newer, npm,
Git and Make. Setup downloads dependencies. Already running Atom?
[Pick a first task](FIRST_STEPS.md).

## Choose a task you can check

| Try this | What to check |
| --- | --- |
| [Prepare a quote and draft a reply](reviewed-totals.md#prepare-a-quote-from-a-price-sheet) | Both downloads show **788.40 USD** for the example order. You decide whether to send anything. |
| [Change a training threshold](canvas-rules.md#correct-the-threshold) | Only learner A changes from ready to review when the threshold rises from 80 to 90. |
| [Review seven inventory records](canvas-rules.md#review-stock-with-ordered-rules) | Two missing facts prevent approval. Confirm them and check the revised groups. |

For your own process, start with fictional records and a known answer.
[Check a model on your task](FIRST_STEPS.md#2-pick-an-llm-provider)
before relying on judgment or connecting external actions.

## Setup and support

- [Installation options](INSTALLATION.md) and [Personal Edition with Docker](../operations/personal-edition.md)
- [Troubleshooting](TROUBLESHOOTING.md) and [alternate ports](quick-start.md#busy-ports)
- [Local inference](run-with-ollama.md) and [provider settings](../guides/LLM_PROVIDERS.md)
- [Development setup](../development/DEVELOPMENT_SETUP.md) and [operations](../operations/README.md)

## Reproduce the November 2026 test

The [measured first-use run](../demo/FIRST_USE_TEST_2026-11-01.md) used
warm package caches. To reproduce that period’s setup, use the
[historical checkout instructions](../demo/VERIFIED_WORKFLOWS.md#first-use-target--15-minutes)
in a separate directory. For current features, follow the [quick start](quick-start.md).
