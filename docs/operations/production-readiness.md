# ATOM Platform — Production Readiness

> **Status: production readiness is not verified.** This page is an operator
> gate and qualification checklist, not a claim that Atom is ready for
> production. The current [goal map](../engineering/CURRENT_GOAL_MAP_2026_11_17.md)
> preserves 143 claim identities, 18 canonical goals, the historical 111/123
> functional result (90.2%) and `app_complete: false`. The evidence summarized
> below is isolated, source-bound and profile-bound. It must not be added up
> into a readiness score or inherited by a different deployment.

Production readiness requires evidence from **your** deployment topology:
your storage, network, TLS termination, worker count, backup destination and
recovery objectives. A passing isolated run is a useful starting point, not a
substitute for that qualification.

## Verified isolated evidence vs. pending production qualification

| Area | Verified, isolated evidence | Still pending for production |
|---|---|---|
| Web Compose startup and persistence | Standard, Personal and Production Compose passed browser sign-in with the retained account after container recreation. The production case also retained application files after a rehearsed migration. See the [hosted Compose verification](https://github.com/rush86999/atom/actions/runs/48097617921). | Verify the same journey on the target host and storage. Sustained multi-worker operation remains open. |
| Cold restore to new Compose volumes | Standard and Personal passed an offline backup and restore into new volumes on disposable runners, including API/browser sign-in and restored application and scheduler markers. See [fresh-volume Compose recovery](../acceptance/evidence/compose_fresh_volume_restore_20261206/README.md). | Running scheduler jobs, live production storage, off-site recovery, failover and retention policies require separate verification. |
| PostgreSQL fresh installation | A disposable PostgreSQL 15.19 run created 371 registered tables and recorded all seven Alembic heads. See [PostgreSQL deployment status](postgresql-production.md#fresh-installation) and [fresh bootstrap evidence](../engineering/POSTGRES_FRESH_BOOTSTRAP_2026_11_16.md). | Existing-install upgrades, async services, cluster roles, extensions, full rollback and production-size data remain unqualified. |
| Application restart | A controlled full-app case passed normal public auth, signup/login and same-Canvas persistence across distinct API processes. See [full-app restart evidence](../engineering/POSTGRES_FULLAPP_RESTART_2026_11_16.md). | Sustained multi-worker operation, production topology and every data family remain open. |
| Logical restore | A stopped-writer dump/restore matched 372 public tables by exact row counts and row-content fingerprints, preserved seven heads, then passed login and same-Canvas readback after another API restart. See [logical restore evidence](../engineering/POSTGRES_LOGICAL_RESTORE_2026_11_16.md). | Production volumes, roles/ACLs/extensions, production-size data and deployment-specific RPO/RTO require qualification. |
| Named-point recovery | A physical backup, `pg_verifybackup`, WAL replay to a named point and a separate restored data directory produced 200/404/401 readbacks from fresh API processes. See [named-point recovery](../acceptance/evidence/postgres_named_point_restore_df762f125/README.md). | Time-based targets, continuous archive monitoring, backup retention, production recovery objectives and complete application-data recovery remain open. |
| Standby promotion and failback | Controlled PostgreSQL 16.16 promotion, manual relay switch, API reconnection and failback retained all three synthetic Canvases across processes. See [standby promotion evidence](../acceptance/evidence/postgres_standby_promotion_20261206/README.md). | Automatic orchestration, production routing, sustained multi-worker operation and deployment-specific RTO/RPO remain unverified. |
| Web production build and HTTPS | A production Node build and verified-HTTPS restart exercised Secure/`__Host` cookie policy, logout generation isolation and public API readback. See [production HTTPS evidence](../acceptance/evidence/web_production_https_8e1e9e823/README.md) and [production build evidence](../acceptance/evidence/web_production_build_cec303be5/README.md). | This was not a browser journey, live OAuth/SSO, a send or a deployment. Ordinary production browser journeys and type-enforcement policy remain separate work. |

Integration breadth is also not readiness. Dozens of integrations are
registered behind `UniversalIntegrationService`, but a registered integration
is not a verified live connection. Qualify the providers you enable, including
OAuth callbacks, scopes, rate limits and data-handling expectations.

## Current deployment paths

The shipped web Compose files are the supported self-hosted paths. Run Compose
commands from the repository root.

| Profile | Compose file | Web on this host | API on this host | Persistent data |
|---|---|---|---|---|
| Personal | `docker-compose-personal.yml` | `http://localhost:3001` | `http://localhost:8001` | SQLite/LanceDB in `atom-personal-data`; scheduler in `scheduler_data` |
| Standard | `docker-compose.yml` | `http://localhost:3000` | `http://localhost:8001` | PostgreSQL in `postgres_data`; app files in `app_data`; scheduler in `scheduler_data` |
| Production Compose | `infra/docker-compose.prod.yml` | `http://localhost:3000` | `http://localhost:8001` | PostgreSQL in `postgres_data`; app files in `app_data`; scheduler in `scheduler_data` |

The Standard file runs the backend with `ENVIRONMENT=development`; it is a
self-hosted profile, not the hardened production path. Use the Production
Compose file and the full procedure in the [deployment guide](deployment.md)
for a production-oriented deployment. See also [Docker Compose
deployment](../deployment/DOCKER_DEPLOYMENT.md) and [Personal
Edition](personal-edition.md).

## Configure the deployment

1. **Install prerequisites.** Docker 24+ with Compose V2, Git, and a host with
   at least 4 GB of RAM. A domain and TLS certificate are recommended for
   remote access and are required before exposing authenticated sessions
   beyond a trusted network.

2. **Create the environment file.** From the repository root:

   ```bash
   cp .env.example .env
   ```

   Edit `.env` and replace every placeholder. At minimum:

   | Variable | Purpose |
   |---|---|
   | `POSTGRES_PASSWORD` | Strong database password for Standard/Production Compose. Do not keep the example default. |
   | `SECRET_KEY` | Backend session and signing secret. Generate with `openssl rand -hex 32`. |
   | `JWT_SECRET_KEY` | Required by the Personal and Standard Compose files alongside `SECRET_KEY`. Set it to the same generated value. Production Compose prefers `SECRET_KEY` and accepts `JWT_SECRET_KEY` as a legacy fallback. |
   | `BYOK_ENCRYPTION_KEY` | Encryption key for stored AI-provider keys. Generate separately. |
   | `NEXTAUTH_SECRET` | Runtime web-auth secret. Generate separately; never bake it into an image. |
   | `NEXTAUTH_URL` | Public frontend origin used for web-auth callbacks. Use the actual scheme and host, not `localhost`, for a remote deployment. |
   | `NEXT_PUBLIC_API_URL` | Public browser-facing API origin compiled into the frontend. Defaults to `http://localhost:8001` for the example. |
   | `NEXT_PUBLIC_ALLOW_LOOPBACK` | Defaults to `0`. Set to `1` only when the browser runs on the same host as the deployment. Leave `0` for a remote public origin. |
   | `FASTEMBED_CACHE_PATH` | Defaults to `/app/backend/data/fastembed-cache` so downloaded local embedding weights are preserved across backend container replacement. A custom cache path requires a persistent writable mount at that path. |

   AI-provider keys are optional. Without a configured provider or local model,
   model-backed features are unavailable; the rest of the app can still run.
   Keep the same secrets across restarts, replicas and database restores. Do
   not commit `.env` or copy another installation's secrets.

   `NEXT_PUBLIC_*` values are compiled into the browser bundle. Rebuild the
   frontend after changing them.

3. **Check the Compose file before starting.**

   ```bash
   # Personal
   docker compose -f docker-compose-personal.yml config --quiet

   # Standard
   docker compose -f docker-compose.yml config --quiet
   ```

## Start Personal Edition

Personal Edition is the single-machine SQLite/LanceDB path.

```bash
docker compose -f docker-compose-personal.yml up -d --build
docker compose -f docker-compose-personal.yml ps
curl -fsS http://localhost:8001/alive
```

Open <http://localhost:3001>. The shipped file publishes the backend and
frontend ports on all host interfaces. For local-only use, change the port
mappings to `127.0.0.1:3001:3000` and `127.0.0.1:8001:8000` in the Compose
file. See [Personal Edition](personal-edition.md) for volumes, health checks
and backup notes.

## Start Standard (self-hosted)

```bash
docker compose -f docker-compose.yml up -d --build
docker compose -f docker-compose.yml ps
curl -fsS http://localhost:8001/alive
```

Open <http://localhost:3000>. Review [plan a Standard
deployment](../deployment/DOCKER_DEPLOYMENT.md#plan-a-standard-deployment)
before putting persistent business data in this profile. It is not the
production-hardened Compose path.

## Start Production Compose

Production Compose is `infra/docker-compose.prod.yml`, not a repository-root
`docker-compose.prod.yml`. Always pass `--project-directory .` so Compose
resolves the `backend/`, `frontend-nextjs/` and `backend/piece-engine/` build
contexts against the repository instead of `infra/`.

The database must be initialized **before** the application starts.

```bash
# 1. Start only PostgreSQL.
docker compose --project-directory . -f infra/docker-compose.prod.yml up -d postgres

# 2. Confirm the database encoding is UTF8.
docker compose --project-directory . -f infra/docker-compose.prod.yml \
  exec postgres psql -U "${POSTGRES_USER:-atom_user}" -d "${POSTGRES_DB:-atom_db}" \
  -c "SHOW server_encoding;"
```

**Fresh, empty database.** Do not run raw `alembic upgrade heads` against an
empty database. The historical chain fails before it creates tables that a
later revision alters. Bootstrap transactionally with the application's own
initializer, using the same `DATABASE_URL` as the application:

```bash
docker compose --project-directory . -f infra/docker-compose.prod.yml \
  run --rm atom-backend python -m scripts.initialize_postgres

# Verify that every head is applied.
docker compose --project-directory . -f infra/docker-compose.prod.yml \
  run --rm -e PYTHONPATH= atom-backend alembic heads
docker compose --project-directory . -f infra/docker-compose.prod.yml \
  run --rm -e PYTHONPATH= atom-backend alembic current
```

`alembic current` must report every revision returned by `alembic heads`. If
the initializer fails, do not start the application and do not fall back to
`alembic upgrade heads` on the empty database.

**Existing Alembic-managed database.** Back up first and rehearse on a staging
copy. Run the read-only compatibility check, then the ordinary upgrade:

```bash
docker compose --project-directory . -f infra/docker-compose.prod.yml \
  run --rm atom-backend python -m scripts.initialize_postgres --check-upgrade

docker compose --project-directory . -f infra/docker-compose.prod.yml \
  run --rm -e PYTHONPATH= atom-backend alembic heads
docker compose --project-directory . -f infra/docker-compose.prod.yml \
  run --rm -e PYTHONPATH= atom-backend alembic upgrade heads
docker compose --project-directory . -f infra/docker-compose.prod.yml \
  run --rm -e PYTHONPATH= atom-backend alembic current
```

If the target history is unknown, stop. Do not bootstrap, stamp or upgrade an
unknown target. Do not substitute `create_all` or an ad-hoc stamp. The
historical migration graph currently has seven heads; the old instruction
`alembic upgrade head` is ambiguous and is not a valid general deployment
procedure. Read [PostgreSQL deployment status and
operations](postgresql-production.md#existing-installations) before changing
an existing database.

The initializer has been verified in PostgreSQL 15 and 16 **core database**
rehearsals. Those rehearsals do not establish that a full Docker Compose
deployment is verified.

After PostgreSQL and the initializer succeed, start the application:

```bash
docker compose --project-directory . -f infra/docker-compose.prod.yml up -d
docker compose --project-directory . -f infra/docker-compose.prod.yml ps
```

## Health and smoke checks

```bash
# Backend reachability only.
curl -fsS http://localhost:8001/alive

# Liveness, readiness and metrics.
curl -fsS http://localhost:8001/health/live
curl -fsS http://localhost:8001/health/ready
curl -fsS http://localhost:8001/health/metrics

# Frontend HTTP service.
curl -fsS http://localhost:3000/api/health
```

`/alive` returning success proves only that the API is reachable. It does not
prove that startup seed data was written. After signing in as the bootstrap
user, request the bundled starter templates with the session token, then
repeat the read after an orderly restart and compare the template IDs:

```bash
curl -fsS -H "Authorization: Bearer $TOKEN" \
  http://localhost:8001/api/user/templates
```

The full fresh-install and existing-target procedures, including this seed
read, are in the [deployment guide](deployment.md#health-checks) and the
[deployment runbook](../deployment/DEPLOYMENT_RUNBOOK.md#step-2-run-database-migrations).

## Data, backup and recovery gates

The Compose files use named volumes. Protect them before upgrades, container
replacement or host maintenance.

| Profile | Volumes to capture |
|---|---|
| Personal | `atom-personal-data` (SQLite database, vector store, local artifacts) and `scheduler_data` |
| Standard | `postgres_data`, `app_data` and `scheduler_data` |
| Production Compose | `postgres_data`, `app_data` and `scheduler_data` |

The current production file mounts `app_data` at `/app/backend/data`.
For older deployments, [check the existing mount and preserve local
files](deployment.md#persistent-application-data) before replacing the backend.
All three current Compose profiles store the file-backed workflow catalog
in the application data volume. For an upgrade, follow the [catalog migration
steps](deployment.md#preserve-existing-workflow-definitions) before removing
the old container.

Stop application writes before archiving. Keep the configuration and
encryption keys in a separate secure store; a database backup alone cannot
restore access to sealed records. Rehearse the restore in a separate
installation before relying on it.

- Cold restore to new volumes for both profiles is recorded in [fresh-volume
  Compose recovery](../acceptance/evidence/compose_fresh_volume_restore_20261206/README.md).
- PostgreSQL backup, restore and recovery boundaries are recorded in
  [PostgreSQL deployment status and operations](postgresql-production.md).
- Keep the same configured `SECRET_KEY` on the original and replacement
  processes when restoring the same installation. A different key can open the
  restored database but cannot verify and resume signed sessions or sealed
  assignment records. See [retain the signing key during
  recovery](postgresql-production.md#retain-the-signing-key-during-recovery).

Off-site copies, retention policy, encryption at rest, restore time and
acceptable data loss must be defined and measured for the actual deployment.
The isolated records do not qualify those objectives.

### Enroll an existing single-user Personal operator

An older bootstrap account may open documents and connect integrations before it
has a stored workspace membership. Enroll it before using workflows that deliver
in-app notifications. This command is for an existing deployment configured with
`ATOM_DEPLOYMENT_AUDIENCE=single_user` and `ATOM_PILOT_USER_EMAIL` set to its
bootstrap account. Use the same Compose files, environment and data mounts as the
running deployment.

1. Stop application writers, including any separate worker processes. Keep the
   database available. Capture a consistent, restorable checkpoint of the
   database and application data before running the command.
2. From the backend runtime with those settings and mounts, run the dry-run.

   ```bash
   python -m scripts.enroll_personal_operator
   ```

3. If the report shows the expected document counts, apply the enrollment.

   ```bash
   python -m scripts.enroll_personal_operator --apply
   ```

4. Restart the app and sign in as the same operator. Reopen a known document and
   a prior workflow receipt. Run one in-app notification workflow and verify the
   notification in Atom.

The dry-run reports counts and leaves records unchanged. The command retains the
old indexed documents, preserves their IDs and embeddings, and commits the SQL
changes and membership together. An interrupted run can be retried with the same
configuration. If the command refuses a source or destination, keep the
checkpoint and resolve the reported conflict before retrying. If historical
documents need copying, the canonical document table must already be available
with a compatible schema. Incomplete historical workflow scope requires a
separate migration.

#### Supply canonical source text (optional)

`--source-text PATH` is an optional, repeatable flag for canonical documents
already indexed as chunks. For each document, provide the exact UTF-8 extraction
text from the authorized source revision, using the same parser and
preprocessing as ingestion. Prepare that extraction before running the command
and pass its local text file as `PATH`.

```bash
python -m scripts.enroll_personal_operator \
  --source-text /private/proofs/contract.txt \
  --source-text /private/proofs/policy.txt
```

Pass the same file(s) to `--apply` and to any idempotence check. Keep proof
files private, stop on any mismatch, and use the existing encrypted checkpoint
and maintenance controls.

### Restore a scheduled workflow

A job tells Atom **when** to run. The workflow definition tells it **what**
to run. The execution and approval records show **what happened**. Verify
all three before allowing a restored scheduler to act.

1. Before replacing the backend, stop writers and record a known workflow
   ID, execution ID, approval state, effect count and expected schedules.
   Record the backend revision and the checksum of the active catalog.
   The Compose image uses `/app/backend/data/workflows.json`. Older images
   used `/app/backend/workflows.json`, outside the named volumes. Source
   installations default to `backend/workflows.json`. Preserve a separate
   copy when the catalog lives outside the backup or when the backup tool
   copies only selected files.
2. Restore the database, application files, scheduler store and matching
   catalog from the same checkpoint to an isolated installation. Keep
   outbound delivery disabled and scheduled execution paused. Verify the
   catalog checksum and ownership before starting the backend. For an
   existing target with newer edits, reconcile the two versions separately
   before replacing anything.
3. Sign in as an authorized reviewer and reopen the recorded execution.
   Compare its workflow ID, status, approval and effects with the original.
   If a known execution returns 404, check the restored definition and
   workspace first. A missing definition can prevent Atom from establishing
   who may read the record. Preserve the access checks.
4. Inspect the restored scheduler store while dispatch is paused. Compare
   job IDs and next run times, including any schedules that were removed.
   Confirm the effect count is unchanged after another restart. Review
   overdue jobs before resuming delivery.

In a controlled SQLite replay, the database retained one completed run,
one approval and one local result. With the source checkout’s catalog the signed-in
execution lookup returned 404. Restoring the matching file returned 200
without another execution. This check covers a file-backed workflow.
Verify database-backed definitions and external delivery separately.

## Exposure and security gate

These are deployment checks, not claims that the code already enforces them.
Complete them before exposing the app outside a trusted host or network.

- [ ] Set `NEXT_PUBLIC_API_URL` and `NEXTAUTH_URL` to the real public origins;
      leave `NEXT_PUBLIC_ALLOW_LOOPBACK=0` for a remote browser.
- [ ] Terminate TLS at a reviewed reverse proxy or load balancer; redirect
      HTTP to HTTPS and verify the certificate chain from a remote client.
- [ ] Publish only the ports the deployment needs. Review the shipped mappings
      for the frontend (`3000`), backend (`8001`), piece engine (`3003`) and
      browser service (`3001`). Do not expose PostgreSQL; the Production
      Compose file does not publish it.
- [ ] Keep `.env` and all secrets out of Git, logs, screenshots and evidence
      packets. Store them in the deployment's secret store.
- [ ] Keep `SECRET_KEY`, `BYOK_ENCRYPTION_KEY` and `NEXTAUTH_SECRET` stable
      across restarts and replicas. Plan rotation and recovery.
- [ ] Configure OAuth redirect/callback URLs for the real domain and verify
      each provider you enable.
- [ ] Configure `CORS_ORIGINS`/`ALLOWED_ORIGINS` for the real frontend origin.
      Do not broaden them merely to make a test pass.
- [ ] Add rate limiting at the proxy or application layer and verify the
      limits against the deployment's expected traffic.
- [ ] Confirm database connections use the deployment's intended TLS mode and
      least-privilege account.
- [ ] Review authentication, session and cookie behavior with a real browser
      at the public origin. The isolated HTTPS record is not a full browser,
      OAuth or SSO qualification.

## Monitoring and logging

The application exposes `/health/live`, `/health/ready` and `/health/metrics`.
`/health/ready` checks database connectivity and disk space. Embedding
initialization logs show the configured provider and storage connection.

`infra/docker-compose.prod.yml` does not include Prometheus, Grafana or Redis.
Deploy monitoring separately and configure alerting for the services you
actually run. At minimum, collect container logs, backend readiness failures,
database availability, disk usage and scheduler-job failures.

- [Operations guide](OPERATIONS_GUIDE.md)
- [Monitoring](monitoring.md)
- [Health monitoring](health-monitoring.md)
- [Performance monitoring](perf-monitoring.md)
- [Integration health](integration-health.md)
- [Troubleshooting](TROUBLESHOOTING.md)

## CI/CD and release gate

Hosted CI and Docker checks validate code and image construction for the
reviewed revision. They are not a production deployment qualification. Bind
any evidence you rely on to the exact Git revision you deploy, and re-run the
checks that matter on the merged revision.

Before promotion, verify that the deployed image, Compose file, environment
and migration state are the ones you qualified. Record the source revision,
schema heads, configuration profile and evidence links in the release record.

## Go-live checklist

Do not mark the deployment production-ready until every applicable item has
evidence from the target environment.

- [ ] A full Production Compose deployment from an empty database succeeds,
      including the transactional initializer and `alembic heads`/`current`.
- [ ] An existing installation is upgraded and rolled back on a copy that
      matches the production starting revision.
- [ ] The app restarts cleanly and retains sign-in, Canvases, documents,
      templates and scheduler state.
- [ ] Sustained multi-worker/soak operation passes, including scheduler jobs
      and concurrent requests.
- [ ] Backup and restore are exercised on the production storage, with an
      off-site copy and documented retention.
- [ ] Recovery time and acceptable data loss are measured against the
      deployment's objectives; named-point and failback procedures are
      rehearsed for this topology.
- [ ] TLS, DNS, reverse proxy, OAuth callbacks and public browser sign-in are
      verified from a remote client.
- [ ] The integrations and model providers you enable are qualified for the
      intended workflows; live connector and model quality are not assumed
      from registration or scripted fixtures.
- [ ] Monitoring, alerting and on-call ownership are active.
- [ ] A security review covers secrets, exposed ports, database access,
      backups and authentication.
- [ ] The release record names the source revision, evidence and accountable
      approver.

## References

- [Production deployment guide](deployment.md)
- [PostgreSQL deployment status and operations](postgresql-production.md)
- [Docker Compose deployment](../deployment/DOCKER_DEPLOYMENT.md)
- [Deployment runbook](../deployment/DEPLOYMENT_RUNBOOK.md)
- [Personal Edition](personal-edition.md)
- [Current goal map](../engineering/CURRENT_GOAL_MAP_2026_11_17.md)
- [Current readiness evidence index](../engineering/CURRENT_READINESS_EVIDENCE_INDEX_2026_11_14.md)
- [Compose fresh-volume recovery](../acceptance/evidence/compose_fresh_volume_restore_20261206/README.md)
- [PostgreSQL named-point recovery](../acceptance/evidence/postgres_named_point_restore_df762f125/README.md)
- [PostgreSQL standby promotion](../acceptance/evidence/postgres_standby_promotion_20261206/README.md)
- [Production HTTPS evidence](../acceptance/evidence/web_production_https_8e1e9e823/README.md)

---

**Last reviewed:** December 8, 2026
**Document version:** 2.0
