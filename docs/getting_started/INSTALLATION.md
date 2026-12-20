# Atom installation reference

For the current local setup, use the [local quick start](quick-start.md). To
reproduce the historical measured setup at `successor-first-use-2026-11-01`,
follow the [first-use target instructions](../demo/VERIFIED_WORKFLOWS.md#first-use-target--15-minutes)
and read the [measured setup record](../demo/FIRST_USE_TEST_2026-11-01.md). That
result does not qualify every later revision, operating system or deployment
option below.

This page describes repository setup paths for Atom's single-tenant app.
Multiple users, workspaces and agents do not imply a qualified hosted SaaS
service. Docker configuration and passing build checks do not by themselves
establish production readiness, complete deployment or high availability.

## Native development setup

Use a fresh owned checkout and an installed supported interpreter. The current
quick-start guard accepts Python 3.11–3.13. To check selection without installing
packages or changing configuration:

```bash
command -v python3.11
PYTHON=python3.11 bash scripts/quickstart.sh --check-python
```

Read the reported interpreter. An unavailable named executable can fall back to
an existing environment or system interpreter. During actual setup, an existing
`backend/venv` takes precedence; the check does not replace that environment.

For setup and then launch, from the repository root:

```bash
PYTHON=python3.11 make setup
make dev
```

Wait for **Atom is running!**. In a second terminal in the same checkout,
run [`make sample`](quick-start.md#4-load-the-sample). No model or connector
is required for the sample.

Setup installs backend/frontend dependencies and prepares private configuration
when missing. Keep existing configuration, databases and signing/encryption
keys; do not copy an example over an existing file or rotate keys on restart.
The development launcher starts the full `main_api_app:app` backend and frontend,
sets their matching origins and defaults to backend 8001/frontend 3001. Use the
origins printed by the actual launch if ports are changed.

For separate processes, inspect [the launcher](../../scripts/dev.sh) and
[Makefile](../../Makefile), and retain the same private configuration, allowed
origins, frontend API URL and web-auth origin. Starting Uvicorn alone does not
start the UI. `minimal_app` is a separate smoke subset. Do not substitute a new
CWD-relative database merely to make startup succeed.

For model setup and locality boundaries, see [Ollama setup](run-with-ollama.md)
and [provider setup](../guides/LLM_PROVIDERS.md). Discovery, an installed model or
an HTTP success is not evidence that a particular model served a correct task.

## Personal Docker Compose

The [personal Compose configuration](../../docker-compose-personal.yml) declares
the full backend and frontend with SQLite, persistent volumes, and host ports
8001 and 3001. It does not run an Ollama daemon for you. A configured local model
must be reachable from the backend container.

In a **fresh** checkout only, prepare the private root configuration:

```bash
cp .env.example .env
```

Generate the required signing and encryption keys once using the configuration's
instructions. Set `NEXTAUTH_URL=http://localhost:3001` in the root `.env`, then
generate the web session key from the repository root:

```bash
python3 scripts/setup_web_auth.py --env-file .env
```

Configure the authorized provider or local model. Retain the environment file
and volumes across restarts. Then, from the repository root:

```bash
docker compose -f docker-compose-personal.yml up -d --build
```

Once the services are healthy, open [Atom sign-in](http://localhost:3001/login)
and sign in with the account configured for this installation. Refresh the page
and confirm the session stays signed in before connecting a provider or loading
work data.

## Other Compose and host configurations

The separate [root Compose file](../../docker-compose.yml) declares PostgreSQL,
backend, frontend, piece-engine and browser-node services. It is a different
configuration from the personal SQLite stack; it does not declare a Redis
service. If a selected feature requires an external service, configure and
verify that service separately rather than assuming the stack provides it.
Do not infer distributed scheduler safety or production qualification from the
presence of PostgreSQL.

Platform prerequisites, GPU support and container-to-host networking vary.
Use the platform's and provider's official instructions. This page does not
certify every macOS, Linux, Windows, cloud or dedicated-host deployment. Keep
local test and acceptance worlds isolated from the live development database,
and honor storage guards instead of creating replacement data directories.

## Scheduler storage and upgrades

Personal, full, and production local Compose configurations now use a separate local `scheduler_data` volume mounted at `/app/backend/scheduler-data`, with the scheduler database at `/app/backend/scheduler-data/jobs.sqlite`. The same-host SQLite guard defaults on via `SCHEDULER_SQLITE_OWNERSHIP_LOCK=true`. This guard is local-only: it protects against multiple scheduler owners on one host, but it does not make SQLite safe across hosts, shared filesystems, or distributed deployments. See the [APScheduler 3.x FAQ on sharing a job store](https://apscheduler.readthedocs.io/en/3.x/faq.html#how-do-i-share-a-single-job-store-among-one-or-more-worker-processes).

Standard and production Compose also mount `app_data` at `/app/backend/data` for local application files and retrieval data (BYOK vault, LanceDB memory, caches, datasets, workspace files, and office uploads). Personal Edition uses `atom-personal-data` for the same container path. Existing installations without that mount must stop writes and copy `/app/backend/data` out before container recreation; the full procedure, ownership requirements, and verification steps are in the [production deployment guide](../operations/deployment.md#persistent-application-data).

Existing default installations must stop all scheduler writers and retain the old backend container before recreating containers or running `down`. Back up `/app/backend/jobs.sqlite` using a SQLite WAL-aware backup so committed WAL content is included; do not rely on a plain copy of the main database file alone. Verify the backup, restore only into an empty target as the runtime user, and validate job IDs and next run times before resuming scheduling. Retain a rollback snapshot until the upgrade is confirmed. Do not delete the old or new volume; avoid any Compose option that removes volumes, including the volume-deleting form of `down`.

Existing durable stores with an explicit scheduler URL should retain that URL. To use a non-SQLite store, disable the SQLite ownership flag and ensure exactly one scheduler owner.
