# Run Atom with Docker Compose

Use the checked-in Compose files for a self-hosted single-tenant setup. The
[local quick start](../getting_started/quick-start.md) is also available for
trying the sample quote from a source checkout.

## Choose a configuration

| | Personal Compose | Standard Compose |
| --- | --- | --- |
| Command file | [docker-compose-personal.yml](../../docker-compose-personal.yml) | [docker-compose.yml](../../docker-compose.yml) |
| Web URL on this host | `http://localhost:3001` | `http://localhost:3000` |
| API URL on this host | `http://localhost:8001` | `http://localhost:8001` |
| Application data | SQLite and LanceDB in `atom-personal-data` | PostgreSQL in `postgres_data` |
| Scheduler job store | `scheduler_data` | `scheduler_data` |

## Choose the backend PyTorch build

On Linux x86-64 and ARM64, the three Compose configurations default to
the [PyTorch CPU build](https://pytorch.org/get-started/locally/). This
keeps GPU libraries out of a typical backend installation. It does not
change how Atom picks a chat model or how a separate Ollama server uses
its hardware.

The build needs access to `https://download.pytorch.org/whl/cpu` for the
PyTorch wheel. Other dependencies use the usual package index. If you
need the previous package selection, set `ATOM_TORCH_BUILD=default` in
your Compose environment and rebuild the backend with your usual Compose
file. For example, for Personal Edition run

```bash
ATOM_TORCH_BUILD=default docker compose -f docker-compose-personal.yml build atom-backend
```

Keep that setting for future rebuilds. GPU use also requires a compatible
host and device access inside the container. Direct builds of
`backend/Dockerfile` retain the previous selection unless you supply
`--build-arg ATOM_TORCH_BUILD=cpu`. Other architectures use the normal
package index.

## Start the Personal configuration

Run from the repository root with Docker and the Compose plugin installed.
If you do not have an `.env` file yet, copy [the example](../../.env.example).
Set independent private values for `SECRET_KEY`, `JWT_SECRET_KEY`,
`BYOK_ENCRYPTION_KEY`, and `NEXTAUTH_SECRET`. Set `NEXTAUTH_URL` to the
web URL for the chosen configuration in the table. The frontend contacts
the backend through Compose service DNS for server-side requests. For
model-backed features, configure the model you intend to use. Local inference needs a reachable Ollama service and the
corresponding local-only and endpoint settings. See [local setup](../getting_started/quick-start.md).

```bash
docker compose -f docker-compose-personal.yml up -d --build
docker compose -f docker-compose-personal.yml ps
curl --fail --silent --show-error http://127.0.0.1:8001/alive
```

Open the web URL from the table. Sign in with a test account, open Settings,
and reload. Settings should remain open under the same account. This checks
the web session after a fresh page request in addition to backend readiness.

The frontend waits for backend health. If startup stalls, inspect the
backend logs with `docker compose -f docker-compose-personal.yml logs atom-backend`.
To stop the stack while preserving its named volumes, use
`docker compose -f docker-compose-personal.yml down`.

## Enable workflow automation

Personal, Standard and Production Compose default to the Core profile.
For the workflow editor, set `ATOM_PRODUCT_PROFILE=full` in the environment
used by Compose. Full enables other product areas too. Review existing
schedules and connected accounts before switching because Core's defaults
for background work, including scheduling and ingestion, no longer apply.

For incoming events from a provider, also set
`ATOM_PUBLIC_WEBHOOK_BASE_URL` to your public HTTPS base. Replace the example
below with the address your deployment routes to Atom. Leave this setting
empty for manual workflows.

```dotenv
ATOM_PRODUCT_PROFILE=full
ATOM_PUBLIC_WEBHOOK_BASE_URL=https://events.example.invalid/atom
```

Use these values when first starting the stack. For an existing installation,
follow the storage and upgrade guidance below before recreating the backend
with your usual Compose file and project name. A container restart alone
does not apply changed environment values.

1. Open `/api/product/profile` on the web app. Check that `profile` is
   `full` and `enabled_capabilities` includes `automations`.
2. Open **Automations**. Try the [manual topic routing example](../workflow_automation/README.md#route-a-message-by-topic)
   with an in-app notification before using an external action.
3. For Outlook, follow the [callback setup](../guides/ASSIGNMENT_MAILBOX_REPLIES.md#configure-the-callback)
   and [event trigger guide](../workflow_automation/README.md#start-a-workflow-from-outlook-events).
   Test with an isolated mailbox. Verify a matching and a nonmatching
   event in **Executions** and download the run receipts.

## Inspect restored schedules before they run

A restored job may already be due. Before the first backend start, isolate
the recovery host from live providers and incoming traffic. Stop other workers
that can use the recovered store. Restore the application database, managed
files, matching workflow catalog and scheduler store from the same checkpoint.
The SQLite release kit needs separate copies of the catalog and scheduler
store. The default Compose job database is `jobs.sqlite` in `scheduler_data`.

Use the [recovery override](../../infra/docker-compose.recovery.yml) **last**
on every Compose command until the review is complete. Setting
`ENABLE_SCHEDULER=false` in the host shell alone does not pass it through
the base templates. This override pauses scheduler startup only. Incoming
events, startup recovery and other workers can still act.

On the isolated host, use the same project name and files used for the
restored volumes. This Personal example assumes the repository root and
the default project name. For Standard use `docker-compose.yml`. For
Production use `infra/docker-compose.prod.yml` with `--project-directory .`.

```bash
recovery() {
  docker compose -f docker-compose-personal.yml -f infra/docker-compose.recovery.yml "$@"
}
recovery config --format json | jq -e '.services["atom-backend"].environment.ENABLE_SCHEDULER == "false"' &&
  recovery up -d --wait atom-backend
recovery exec -T atom-backend printenv ENABLE_SCHEDULER
```

Confirm the running backend prints `false`. Compare job IDs, due times,
workflow definitions, approval records and execution counts with the
checkpoint. Verify overdue jobs remain pending. Decide which to resume
before allowing delivery. To resume, omit the recovery override and
recreate the backend with the original project settings. A restart alone
keeps the old container environment. Verify one controlled run and check
its receipt again after restart for duplicate effects.

## Plan a Standard deployment

The Standard configuration adds PostgreSQL, the piece engine, and a browser
service. Configure your own database credentials and review the
[PostgreSQL operating guidance](../operations/postgresql-production.md) before
using persistent business data. The example files publish host ports and use
loopback browser API URLs. Review port exposure and browser configuration
before allowing remote access.

Standard Compose keeps PostgreSQL in `postgres_data`, local application
files and retrieval data in `app_data`, and scheduler jobs in
`scheduler_data`. Include all three in the deployment's backup plan. The
production Compose file (`infra/docker-compose.prod.yml`) uses the same
`app_data` and `scheduler_data` mounts; see the
[production deployment guide](../operations/deployment.md#persistent-application-data)
for its upgrade procedure.

The backend image stores workflow definitions in
`/app/backend/data/workflows.json`. Before upgrading from an image that wrote
to `/app/backend/workflows.json`, [preserve the previous
catalog](../operations/deployment.md#preserve-existing-workflow-definitions).
Follow the [scheduled workflow restore
check](../operations/production-readiness.md#restore-a-scheduled-workflow)
before enabling scheduled work on the replacement.

Before recreating an existing Standard deployment that lacks `app_data`,
stop application writes and copy `/app/backend/data` out of the old
backend container. Keep that copy and restore it into the new volume with
the backend stopped. Verify the restored files and backend ownership
before serving traffic. Keep the old container until you have a verified
copy.

The [Compose recovery evidence](../acceptance/evidence/compose_fresh_volume_restore_20261206/README.md) covers a clean shutdown,
offline archives and restored-volume comparison for both profiles. Both
restored apps returned the original account through API and browser sign-in
and retained application and scheduler files. The Compose persistence
workflow now starts the production frontend too and completes browser sign-in
after container recreation on disposable volumes. A production rollout still
needs separate verification on its own storage and deployment topology.

---

**Need Help?** Check the main [documentation index](../README.md) for more resources.

**Found an Issue?** Help us improve by contributing to the documentation.

## Personal Edition wheel startup

The source-built wheel supports the `atom-os` console command. Build it from
the repository root with `python -m pip wheel --no-deps -w dist ./backend`,
then install the resulting wheel into a dedicated Python 3.11 environment.
Run `atom-os --version` to verify the executable. For a local startup check,
run `atom-os start --host 127.0.0.1 --port 8000` and request
`http://127.0.0.1:8000/alive`. The command uses the current environment and
working directory for application configuration. Run it outside the source
checkout to verify installation independently.

The [clean Linux wheel qualification](https://github.com/rush86999/atom/actions/runs/47408719618)
installed only declared dependencies in a new environment, checked the
installed command, observed HTTP 200, and verified graceful shutdown. It
used scratch SQLite and loopback networking with no configured live
providers. Docker Compose remains the documented path for an operator
deployment with persistent volumes.
