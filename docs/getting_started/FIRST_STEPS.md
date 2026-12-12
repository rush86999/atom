# First Steps After Install

## Start with the sample employee

With `make dev` running, use a second terminal in the repository root:
`make sample`. Open http://localhost:3001 and sign in with `admin@example.com`
and the generated password in `backend/logs/bootstrap_admin_password.txt`.
Assignments should show a completed **232990.00** calculation and DOCX.
Find editable lessons under Agents → Sample Quote Analyst → Training.
For matching port overrides and prerequisites, follow [Quick Start](quick-start.md).
The [demo guide](../demo/VERIFIED_WORKFLOWS.md) is the current next step;
the broader feature instructions below depend on configuration and tested scope.

> **You've launched the server — now what?** This walks through the first
> 5 things to do after step 6 of the
> [Quick Start](./quick-start.md).

---

## 1. Confirm you're authenticated

```bash
PWD_VAL=$(cat backend/logs/bootstrap_admin_password.txt)

TOKEN=$(curl -s -X POST http://localhost:8001/api/auth/login \
  -H "Content-Type: application/json" \
  -d "{\"username\":\"admin@example.com\",\"password\":\"$PWD_VAL\"}" \
  | python3 -c "import json,sys; print(json.load(sys.stdin)['access_token'])")

curl http://localhost:8001/api/users/me -H "Authorization: Bearer $TOKEN"
# → {"email":"admin@example.com","role":"workspace_admin", ...}
```

Save `$TOKEN` somewhere — you'll reuse it. JWTs expire after 1 hour by
default (configurable via `ACCESS_TOKEN_EXPIRE_MINUTES`).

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

The sample checks two things in one response. Can the model calculate a
total from a quantity and a price? Can it leave a second total unknown
when a rate is missing? A pass verifies only that response.

Before using the model for work, try a pair of examples from your field.
For scheduling, give it a meeting time with a time zone, then omit the
zone. For inventory, give it a stock count and a reorder threshold, then
omit the threshold. Check that it uses the supplied facts and asks for
what is missing. Keep external actions off. If the model guesses, repeat
the same examples with another approved local or
[API model](run-with-ollama.md#when-to-use-an-api-model).

See the [LLM Providers Guide](../guides/LLM_PROVIDERS.md) for configuration options.

**Minimal config** (backend/.env):
```bash
DATABASE_URL=sqlite:///./atom_dev.db
SECRET_KEY=<openssl rand -base64 48>
# ONE of these:
OPENAI_API_KEY=sk-...                    # Cloud
# ATOM_LOCAL_ONLY=true + OLLAMA_BASE_URL=http://localhost:11434/v1  # Local
```

After editing, restart the server (`Ctrl+C` then re-run the launch command).

## 3. Create your first agent

```bash
curl -X POST http://localhost:8001/api/agents \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "research-assistant",
    "display_name": "Research Assistant",
    "description": "Helps with research and summarization"
  }'
```

New agents start at **STUDENT** tier (read-only). They graduate to
INTERN → SUPERVISED → AUTONOMOUS as they accumulate clean executions.

## 4. Try a workflow

```bash
curl -X POST http://localhost:8001/api/agent/route \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"request": "Summarize the benefits of multi-agent governance in 3 bullets"}'
```

The router classifies your request (CHAT / WORKFLOW / TASK) and dispatches
to the right agent. For TASK intents, the Fleet Admiral recruits a
specialist.

## 5. Open the frontend UI

If `make dev` is already running, use its printed frontend URL. Otherwise,
run `make dev` from the repository root and wait for **Atom is running!**.
The default sign-in page is http://localhost:3001/login. Use the local
bootstrap account described in [Quick Start](quick-start.md#3-start-the-app).

The UI gives you:
- **Dashboard** — agents, runs, governance state
- **Canvas** — rich presentations (charts, markdown, forms) from agent output
- **Workflows** — visual workflow builder
- **Integrations** — connect Slack, Gmail, Notion, etc.

---

## What to read next

### Core Concepts
- [Documentation Index](../INDEX.md) — Complete navigation by topic
- [Architecture Overview](../architecture/README.md) — How the pieces fit
- [Agent Systems](../agents/overview.md) — Governance, maturity, intent types
- [Execution Sandbox](../architecture/SANDBOX_LAYER.md) — How blast radius is bounded
- [Makefile Reference](../../Makefile) — `make backend`, `make test`, `make setup`

### Features
- [LLM Providers Guide](../guides/LLM_PROVIDERS.md) — All providers, costs, routing
- [Canvas & Office Automation](../guides/ATOM_OFFICE_AUTOMATION_GUIDE.md) — Presentations, spreadsheets, co-editing
- [Mini-Apps](../architecture/MINI_APPS.md) — Agent-authored stateful apps

### Operations
- [TROUBLESHOOTING.md](./TROUBLESHOOTING.md) — When something breaks
- [Production Readiness](../operations/production-readiness.md) — Pre-flight checklist
- [Monitoring](../operations/monitoring.md) — Prometheus, health checks, alerts

### Reference
- [Environment Variables](../reference/ENVIRONMENT_VARIABLES.md) — Complete reference
- [API Overview](../api/OVERVIEW.md) — All endpoints
- `CLAUDE.md` (repo root) — Engineering reference (comprehensive)

---

**Last Updated**: August 2026
