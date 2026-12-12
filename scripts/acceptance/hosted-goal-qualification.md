# Check a hosted model on two routing decisions

Use this check before relying on a particular model build to decide when
work can proceed. One synthetic quote lacks information and requires a
human decision. In the second case, research is complete and work can
advance. Both cases use the same Atom goal router and scoring rules as the
local model probe.

## Run the offline controls

From the repository root with backend dependencies installed, run

```sh
TESTING=1 PYTHONPATH=backend:scripts/acceptance python -m pytest -q --noconftest scripts/acceptance/test_hosted_goal_qualification.py
```

These tests simulate provider responses. A passing test suite confirms
the scorer behaves as expected. It gives no provider a passing grade.

## Interpret a controlled run

The hosted library requires an initialized service, a specific provider
and model, the expected build echoed by the provider, a fresh call log,
and a counter of actual inference requests. Use a dedicated test service
and a disposable database. Keep credentials and raw call logs private.
The counter measures requests after dispatch. A separate limit at the
transport must prevent retries and unexpected charges before dispatch.

- **Decision** records whether the parsed action matches the expected
  outcome without falling back. A valid response can still choose the
  wrong action.
- **Identity** requires the requested and served routes to match, plus
  a provider response identifying the expected build. An alias in a
  settings screen cannot establish which build answered.
- **Request count** requires one request per case and two in total.
  Investigate retries or other requests before repeating a failed run.

Only a passing overall status qualifies both decisions. Review each failed
case and its rejection reasons. If a provider omits the build, keep the
task under human review until you can verify a suitable route. Repeat
the check after a model change. These two decisions alone cannot qualify
a model for unrelated work, promote an agent or grant it authority to act.

## Check event waits separately on a local model

The two hosted decisions above do not test whether a suspended task can
resume. Before using a local model for event-driven work, try the optional
email, calendar, shipping and education cases with Ollama. Use your installed
model name and a context window of at least 16,384 tokens.

```sh
out=$(mktemp -d)
PYTHONPATH=backend python scripts/acceptance/local_model_qualification.py \
  --goal-waits --ollama-url http://127.0.0.1:11434/v1 \
  --model llama3.1:8b --out "$out"
cat "$out/report.json"
```

Look for four qualified cases under `goal_waits`. Each decision must name
the expected event and match every identifier exactly. Atom tries the
actual matcher with the intended event, then with an unrelated event,
a missing identifier and an identifier with extra characters. Only the
first should wake the task. A tracking code can repeat at another depot,
and a course can have several cohorts. In those cases the check changes
and omits each identifier separately. If `expected_action_match` is true but
`wait_validation_pass` is false, inspect the event and identifier in
`decision.wait_spec` before relying on the model.

This flag is separate from `--all`. It returns exit code 1 on failed
qualification and 2 when the context preflight blocks the run. The examples
are synthetic. Verify delivery from the real integration separately.

### When a wait falls back to human review

Keep review enabled. Check the local server log for an output limit before
changing the workflow. If your model supports a direct answer mode, test
it on a dedicated instance with the same synthetic cases. Otherwise, try
a stronger model approved for your data. Repeat the check whenever the
model, build or serving settings change.

For example, with MLX LM 0.32.2 and Qwen3.5-4B-4bit, a two-identifier
course request hit the 1,200-token limit on two attempts. Starting the
local MLX server with `--chat-template-args '{"enable_thinking":false}'`
let the same request return both identifiers within the limit. The
intended event resumed the task in the matcher and five unrelated or
incomplete variants did not. This is an MLX server option. The Ollama
command above uses a different server. These observations cover synthetic
decisions only and grant no permission to act.
