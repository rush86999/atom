# LLM provider setup and routing reference

Atom can use configured local or hosted model routes. A provider account, an API
credential, a discovered model and permission to serve this request are separate
requirements. Configuring a key does not qualify every model or guarantee task
quality, cost, context length or uninterrupted service.

This reference was checked against repository declarations and official provider
documentation on December 2, 2026. Model lists, prices, subscription allowances
and endpoint support change; use the current official pages below rather than a
fixed model ranking or a universal savings percentage.

## Choose an account and endpoint

| Route family | Configuration name declared in Atom | Official setup reference |
|---|---|---|
| Local Ollama | `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | [Ollama local FAQ](https://docs.ollama.com/faq) |
| OpenCode gateway | `OPENCODE_API_KEY` | [OpenCode Go access, limits and endpoints](https://opencode.ai/docs/console/go/) |
| OpenAI | `OPENAI_API_KEY` | [OpenAI API quickstart](https://developers.openai.com/api/docs/quickstart) |
| Anthropic | `ANTHROPIC_API_KEY` | [Claude API introduction](https://platform.claude.com/docs/en/intro) |
| DeepSeek | `DEEPSEEK_API_KEY` | [DeepSeek API setup](https://api-docs.deepseek.com/) |
| Google Gemini | `GOOGLE_API_KEY` | [Gemini API setup](https://aistudio.google.com/docs/get-started) |
| OpenRouter | `OPENROUTER_API_KEY` | [OpenRouter quickstart](https://openrouter.ai/docs/quickstart) |
| Zhipu GLM | `GLM_API_KEY` | Check the account/endpoint distinction below |
| MiniMax | `MINIMAX_API_KEY` | [MiniMax API prerequisites](https://platform.minimax.io/docs/guides/quickstart-preparation) |

These are configuration declarations, not live-provider qualifications or an
exhaustive provider catalogue. Tool calling, vision, reasoning and usable
context depend on the actual model/endpoint and Atom's current routing metadata.
A provider-wide checkmark is not sufficient evidence for those capabilities.

### Local Ollama

Install Ollama using its official instructions and choose a locally supported
model that fits the machine's disk and memory. Downloading several large models
is not a prerequisite for configuring Atom. The [local setup guide](../getting_started/run-with-ollama.md)
is a separate operator reference; this document does not repeat an installation
or certify a particular model's quality.

Example configuration, after the chosen model is installed:

```dotenv
OLLAMA_BASE_URL=http://localhost:11434/v1
OLLAMA_MODEL=your-installed-local-model
ATOM_LOCAL_ONLY=true
```

`ATOM_LOCAL_ONLY` requests Atom's local-only routing admission. Confirm that the
selected endpoint and model actually run locally: a local daemon's cloud
features have their own settings. A loopback URL alone is not proof that no
other process sends data to a cloud service. Local inference still consumes
hardware, memory, disk and electricity; it is not a universal zero-cost or
unlimited-performance promise.

### OpenCode Go and other subscriptions

[OpenCode Go](https://opencode.ai/docs/console/go/#where-can-i-use-it)
is designed for coding agents. For office tasks, choose a provider approved
for your workflow and data. Atom's `opencode-go` and `opencode` routes
share an environment variable but use different default endpoints. The
second route uses Zen and may incur separate charges. Review
[workspace billing](https://opencode.ai/docs/console/billing/) and
[Atom's provider settings](OPENCODE_GO_PROVIDER.md) before testing.
Consult the [current Go documentation](https://opencode.ai/docs/console/go/)
for the account you are using. A model appearing in a catalogue does not imply
that every subscription or API key can serve it. No fixed savings percentage,
unlimited usage or permanently available free model is promised here.

Atom's `OPENCODE_RPM`, `OPENCODE_TPM` and `OPENCODE_MAX_CONTEXT` are local routing
configuration inputs. They do not raise the provider's allowance or establish
that every served model has the same context window. Use the supported gateway
configuration and current admitted catalogue; do not change eligibility to hide
an authorization or unsupported-model failure.

### GLM account and endpoint distinction

The inspected `glm` route in Atom targets
`https://open.bigmodel.cn/api/paas/v4`. Z.AI's
[API quickstart](https://docs.z.ai/guides/overview/quick-start) distinguishes
standard API access from a dedicated Coding Plan endpoint. A ZCode desktop/CLI
login is not automatically the credential consumed by Atom's `GLM_API_KEY`
route. Verify the exact account entitlement, credential type and supported
endpoint before expecting that route to work; this reference does not certify
ZCode subscription reuse or configure a new endpoint on the user's behalf.

## Configure Atom

Use the provider settings exposed by your supported product profile, or the
installation's private configuration mechanism. Set only the selected
provider's credential variables; never put real keys in repository examples,
logs or acceptance evidence. Existing local credential storage and operator
policy remain authoritative; an environment edit need not replace a saved key.

For example, an operator selecting the OpenAI API route can set the following
in their private installation configuration, replacing the placeholder locally:

```dotenv
OPENAI_API_KEY=replace-with-your-private-api-key
```

Select one supported credential source; the other route families use the names
in the table above. Do not install every provider or paste placeholder values
as if they were working credentials.

Restart the owned backend through the documented operator procedure after a
configuration change. A running process may retain the previous configuration.
The repository's [restart script](../../scripts/restart_backend.sh) snapshots the
existing development database; do not restart another operator's world from a
copied example.

Use a model currently admitted for the required features and request size.
Do not copy an old model id or choose a larger provider context as a workaround
for missing routing evidence. An application request can also be refused by a
current permission, profile, provider-policy, strict-pin or budget boundary.

## Inspect configuration before inference

The current declarations in [BYOK routes](../../backend/api/byok_routes.py)
include these authenticated reads:

| Read | What it establishes |
|---|---|
| `GET /api/ai/providers` | Configured provider status for the current scope |
| `GET /api/ai/providers/{provider_id}` | One declared provider's current status |
| `GET /api/v1/byok/health` | Key-management router health; not a live credential/model test |

A listed provider or key-present indicator is not a successful generation, a
cost measurement or a task-quality result. This source review does not certify
all routes as mounted in every release profile. The former guide's generic
unauthenticated debug/routing commands are not a substitute for the supported
current surface and are omitted here.

If the operator authorizes inference, use a small known-input task in the
supported UI, inspect the actual served provider/model and compare the output
with the expected result. That is a separate live check with its own usage;
this documentation edit performs none.

## Routing, interruption and cost

The shared [BYOK handler](../../backend/core/llm/byok_handler.py) resolves eligible
routes under current provider policy, catalogue/capability evidence, local-only
admission, pins, context and request controls. Configured providers do not all
participate automatically. Ranking is an implementation policy, not a guarantee
that the cheapest or highest-quality model always wins.

For employee tasks, Atom evaluates the proposed work separately from the
model connection. A valid question about missing information stays pending.
If the model instead proposes a lookup without a required identifier, Atom
can record that rejected proposal against the model that produced it. A
successful follow-up has its own record. It does not erase the earlier error.

The [capability selector](../../backend/core/llm/capability_profiles.py)
uses recent results for the same workspace, tenant, model route and task
profile version. On SQLite and PostgreSQL, when the workspace and tenant
are supplied, Atom takes the latest 500 matching records within the
profile’s time window, then groups them by model route. The 500 records
are shared across routes. Activity in other workspaces or on different
task profiles or versions does not use up that allowance.

For example, three rejected proposals in three evaluated
attempts exceed the default failure threshold. This can exclude the route
for that task even when its initial quality estimate is high. Earlier
unresolved records remain unchanged.

A fallback may be unavailable or refused. In particular, after visible streaming
content has been yielded, the request's shared retry state prevents another
generation attempt from duplicating the visible answer. A partial interrupted
answer is not a completed result; do not advertise seamless retry after content
has already reached the user.

Use the supported budget controls and inspect actual account usage. A configured
routing preference or a local rate/context estimate is not a provider billing
cap. This guide does not promise a hard daily/monthly limit from unverified
environment-variable examples, or a fixed cost/latency improvement. Any live
cost or quality claim needs its own measured, authorized qualification.

### Require one model for employee planning

By default, an employee can try another eligible model when a preferred
model cannot plan the next step. If your deployment requires one specific
model for employee proposals and plan changes, set both variables in the
backend environment and restart the backend. For example, to restrict
those calls to one installed Ollama model, use

```dotenv
ATOM_EMPLOYEE_PROVIDER_MODEL=ollama:qwen2.5-coder:14b
ATOM_EMPLOYEE_REQUIRE_MODEL=1
```

Replace the example with the provider and full model ID you have configured.
The first colon separates the provider from the model ID. The model must
still meet the task's capability requirements. A missing or conflicting
selection stops that planning call. A failed call cannot retry on a different
model. Review the assignment's routing details before resuming work.

Test with a fictional task and check the recorded provider and model for
both the initial proposal and a follow-up step. This setting covers employee
planning only. Chat responses, embeddings and other model features have
separate routing rules. To restore normal selection, remove both settings
and restart the backend.

## Troubleshooting

| Symptom | Check before changing configuration |
|---|---|
| No eligible route | Credential source, supported endpoint, current discovery, profile and provider policy |
| Authorization or quota refusal | The exact account/key's current entitlement and limits; do not keep retrying a paid call blindly |
| **Selected model is not eligible** during the starter check | The selected model was refused before inference. Choose a different eligible chat model or continue with the [model-free sample](../getting_started/quick-start.md#create-a-document-from-the-browser). |
| Context/capability refusal | The selected model's admitted evidence and actual input size, rather than a provider-wide maximum |
| Unexpected served route | Actual response provenance or the request's retained evidence; a configured preference is not proof of service |
| Interrupted stream | Retain the partial/interruption state; a second automatic generation must not duplicate visible content |
| Changed key appears unused | Saved-key precedence and whether the owned backend has reloaded configuration |

## Developer references and qualification limits

- [Provider declarations](../../backend/api/byok_routes.py)
- [Shared runtime handler](../../backend/core/llm/byok_handler.py)
- [Local rate/context declarations](../../backend/core/llm/provider_rate_limits.py)
- [OpenCode catalogue source and pricing provenance](../../backend/core/llm/opencode_catalog.py)
- [Routing strategies](../reference/ROUTING_STRATEGIES.md) and
  [routing headers](../reference/ROUTING_HEADERS.md) are separate references;
  they do not waive the current route's authentication, pins or policy.

The official links were researched; no model was downloaded, credential tested,
provider invoked, budget spent or external message sent to qualify this edit.
The app's live model quality, broad provider compatibility and complete
reference-accuracy goals remain separately open.
