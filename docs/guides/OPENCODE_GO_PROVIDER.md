# OpenCode Go in Atom

Use this guide when you want to connect a coding model to Atom. For a
customer quote, invoice review or another office task, first choose a
[provider approved for the work and data](LLM_PROVIDERS.md). OpenCode
[describes Go as a coding-agent plan](https://opencode.ai/docs/console/go/#where-can-i-use-it).
A successful coding session does not establish coverage or quality for a
business workflow.

## Quick start

1. Open **Settings → AI** and check which route you intend to use.
   Confirm the workspace, model availability and
   [billing settings](https://opencode.ai/docs/console/billing/) in OpenCode.
2. Configure the selected provider. For an environment-based setup, set
   `OPENCODE_API_KEY` in the backend environment and restart the backend.
   Both entries below can read this variable. Leave `OPENCODE_BASE_URL`
   unset unless you intend to override both routes.
3. Use **Test Connection** to check availability. Check the model shown
   before running a synthetic sample. Sending the sample can use credits.
4. Before connecting business systems, try a
   [correction and a missing fact](../getting_started/run-with-ollama.md#check-a-correction-and-a-missing-fact)
   with fictional records on a suitable model. Check which provider and
   model answered each turn. Keep the task under review if either changes
   or if the answer fails any check.

## Which route am I using?

| Atom provider ID | Default base URL in Atom | What to verify |
| --- | --- | --- |
| `opencode-go` | `https://opencode.ai/inference/go/openai/v1` | Go entitlement, workspace limits and supported traffic |
| `opencode` | `https://opencode.ai/zen/v1` | Separate Zen usage charges and model availability |

A model name alone cannot identify the route. Even when a model is
available on both routes, a Go subscription does not establish that a Zen
request draws on your Go allowance. A custom base URL changes where
requests go. Check the actual destination before enabling it.

Atom can fall back to another eligible provider. If your organization
requires a specific route or a hard spending limit, enforce it at the
provider or gateway and verify it before connecting real data. A tier
preference alone cannot guarantee which provider answers.

## Configuration reference

Atom uses these local limits when comparing provider candidates. They
cannot increase the allowance on your OpenCode account.

| Variable | Default | Purpose |
| --- | --- | --- |
| `OPENCODE_RPM` | 60 | Requests per minute |
| `OPENCODE_TPM` | 2000000 | Weighted tokens per minute |
| `OPENCODE_MAX_CONTEXT` | 200000 | Upper bound for the model context considered by Atom |
| `OPENCODE_MONTHLY_TPM` | Unset | Optional calendar-month threshold using persisted usage |
| `OPENCODE_MODEL_LIMITS` | Unset | Model-specific weights and rate limits |

### Per-model limits

For example, to limit one model to 20 requests per minute and 500,000
tokens per minute, set this value in the backend environment.

```dotenv
OPENCODE_MODEL_LIMITS='{"deepseek-v4.1-flash":{"rpm":20,"tpm":500000}}'
```

The [model limits implementation](../../backend/core/llm/opencode_model_limits.py)
also accepts a `weight` override. The default weights use catalogue prices
to estimate relative demand on a shared budget. They are local estimates.
Check the provider's [current usage limits](https://opencode.ai/docs/console/go/#usage-limits)
for the account's actual allowance and reset times.

### Monthly subscription allowance

A positive `OPENCODE_MONTHLY_TPM` sets a monthly token threshold for
routing. The [rate tracker](../../backend/core/llm/provider_rate_limits.py)
uses recorded monthly usage, which can differ from your provider's billing
cycle or omit usage from other apps. If the usage store is unavailable,
the router can continue serving requests. Keep provider-side limits in
place.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| A key is saved but no model is available | Confirm the workspace, provider ID and model entitlement. Run the connection check again. |
| The usage limit is reached | Check the provider's reset window and billing settings. Wait or choose another approved model. Raising a local rate setting cannot clear a provider limit. |
| The response names a different provider | Check fallback policy and the actual route. Leave the original model unverified. |
| A request exceeds the context limit | Reduce the input and check the selected model's context capacity. |
| The sample passes but a real task fails | Reproduce it with fictional data and compare the result with the source. Keep human review enabled. |

For first-run guidance, see [Choosing and checking a model](../getting_started/FIRST_STEPS.md#2-pick-an-llm-provider).
