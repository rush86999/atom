# Atom Platform - Production Deployment Guide

This guide covers deploying the Atom platform to production using Docker Compose.

## Prerequisites

- Docker 24+ and Docker Compose V2
- A server with 4GB+ RAM
- Domain name with SSL certificate (recommended)

## Quick Start

> **Run production Compose commands from the repository root.** The production
> Compose file is `infra/docker-compose.prod.yml`; there is no
> `docker-compose.prod.yml` at the repository root. Pass
> `--project-directory .` so Compose resolves the `backend/`,
> `frontend-nextjs/`, and `backend/piece-engine/` build contexts against the
> repository. Without it, Compose resolves those paths under `infra/`, where
> the application trees do not exist.

1. **Clone the repository**:
   ```bash
   git clone git@github.com:rush86999/atom.git
   cd atom
   ```

2. **Configure environment**:
   ```bash
   cp .env.example .env
   # Edit .env and fill in required values:
   # - POSTGRES_PASSWORD (use a strong password)
   # - SECRET_KEY (openssl rand -hex 32; backend authentication/session signing)
   #   JWT_SECRET_KEY remains a documented compatibility fallback when SECRET_KEY is unset.
   # - BYOK_ENCRYPTION_KEY (openssl rand -hex 32)
   # - NEXTAUTH_SECRET (openssl rand -hex 32; runtime web auth secret)
   # - NEXT_PUBLIC_API_URL=http://localhost:8001 for the same-host Compose example
   # - NEXT_PUBLIC_ALLOW_LOOPBACK=1 for a same-host browser; leave it 0 for a remote browser
   # - AI provider keys (optional — LLM features disabled without; add via Settings > AI or .env)
   ```

   The example Compose setup exposes the backend on public port `8001` and
   uses `NEXT_PUBLIC_API_URL=http://localhost:8001` for browser requests.
   Loopback is never accepted by default in production:
   `NEXT_PUBLIC_ALLOW_LOOPBACK` resolves to `0`, so the production build refuses
   a loopback origin unless the operator opts in. Set
   `NEXT_PUBLIC_ALLOW_LOOPBACK=1` only for a same-host deployment
   where the browser runs on the deployment host, for example with
   `NEXT_PUBLIC_API_URL=http://localhost:8001`. For a remote browser, leave it at
   `0` and set `NEXT_PUBLIC_API_URL` to the operator's public backend origin
   (for example an HTTPS origin). Both values are passed as frontend build args
   so the production build compiles the browser origin without embedding
   secrets. Inside the frontend container, server rewrites and web auth use the
   separate `BACKEND_URL=http://atom-backend:8000` service DNS over the Compose
   network. The backend accepts that exact authority through `ALLOWED_HOSTS`
   and routes it as the single local instance through
   `ATOM_INTERNAL_BACKEND_AUTHORITY`, so same-origin web sign-in does not run a
   custom-domain tenant lookup. Production Compose always includes
   `atom-backend:8000` in `ALLOWED_HOSTS`; if you set that variable for public
   hosts, keep the internal authority in the comma-separated list.

3. **Prepare the database before starting the application**:

   Run production Compose commands from the repository root with the existing
   `--project-directory . -f infra/docker-compose.prod.yml` spelling. Start only
   PostgreSQL first. The backend and frontend must not start until the schema
   setup below succeeds.

   ```bash
   # Start only PostgreSQL. The backend and frontend are not started yet.
   docker compose --project-directory . -f infra/docker-compose.prod.yml up -d postgres
   ```

   **Fresh production installation:** Do not run `alembic upgrade heads` against
   an empty database. Raw Alembic still cannot bootstrap an empty database: on
   an empty PostgreSQL 16 schema it fails at revision `b78e9c2f1a3d`, which
   alters `agent_registry` before the migration history creates it. The
   application's startup bootstrap does not record Alembic history. Confirm
   `SHOW server_encoding;` returns `UTF8`, then run the transactional
   initializer in a one-off `atom-backend` container. Use the same
   `DATABASE_URL` as the application; do not override it for these commands.

   ```bash
   # Bootstrap the empty UTF-8 target transactionally.
   docker compose --project-directory . -f infra/docker-compose.prod.yml run --rm atom-backend python -m scripts.initialize_postgres

   # Verify all migration heads with ordinary Alembic.
   docker compose --project-directory . -f infra/docker-compose.prod.yml run --rm -e PYTHONPATH= atom-backend alembic heads
   docker compose --project-directory . -f infra/docker-compose.prod.yml run --rm -e PYTHONPATH= atom-backend alembic current
   ```

   `alembic current` must report every revision returned by `alembic heads`.
   If the initializer fails, do not start the application and do not fall back
   to raw `alembic upgrade heads` on the empty database. After PostgreSQL and
   the application are running, complete the signed starter-template read and
   restart check in [Health Checks](#health-checks).

   **Existing Alembic-managed database:** the commands below apply to an
   existing schema whose `server_encoding` is `UTF8`. Take a backup and rehearse
   the upgrade against a staging copy before applying it to production. Run the
   read-only compatibility check first, then the ordinary Alembic upgrade:

   ```bash
   # Read-only: verify the target's exact Alembic history and upgrade path.
   docker compose --project-directory . -f infra/docker-compose.prod.yml run --rm atom-backend python -m scripts.initialize_postgres --check-upgrade

   # Review the heads, then apply them in a one-off backend container.
   docker compose --project-directory . -f infra/docker-compose.prod.yml run --rm -e PYTHONPATH= atom-backend alembic heads
   docker compose --project-directory . -f infra/docker-compose.prod.yml run --rm -e PYTHONPATH= atom-backend alembic upgrade heads

   # Confirm the applied revisions match the migration heads.
   docker compose --project-directory . -f infra/docker-compose.prod.yml run --rm -e PYTHONPATH= atom-backend alembic current
   ```

   The `--check-upgrade` check is read-only. An existing target with exact legacy
   Alembic history needs no fresh bootstrap marker; proceed with `alembic upgrade
   heads`. If the target history is unknown, stop. Do not bootstrap, stamp, or
   upgrade an unknown target; follow the current release guidance and resolve
   the history before retrying.

   The initializer has been verified in PostgreSQL 15 (PG15) and PostgreSQL 16
   (PG16) core database rehearsals. These rehearsals cover core database
   bootstrap only; they are not a claim that a full Docker Compose deployment
   has been verified. See the [deployment runbook's migration
   step](../deployment/DEPLOYMENT_RUNBOOK.md#step-2-run-database-migrations)
   for the full fresh-install and existing-target procedures.

4. **Start the application after the schema setup succeeds**:
   ```bash
   docker compose --project-directory . -f infra/docker-compose.prod.yml up -d
   ```

   For the same-host example, `.env` must contain
   `NEXT_PUBLIC_ALLOW_LOOPBACK=1` before this step; the production build
   intentionally refuses the default loopback browser origin otherwise. For a
   remote browser, leave it at `0` and set the public frontend and backend
   origins as described above.

5. **Access the application**:
   - Frontend: http://localhost:3000
   - Backend API: http://localhost:8001/api/v1/docs

## Bundled PostgreSQL TLS

The production Compose file keeps the production database policy intact: the
backend still appends `sslmode=require`, so an unencrypted PostgreSQL
connection is refused. The bundled `postgres` service now serves TLS with a
self-signed server certificate.

- A one-shot `postgres-tls` service creates `server.crt` and `server.key` in the
  `postgres_tls` volume on first start. There is no CA: the certificate is
  self-signed and exists only to encrypt the connection.
- The certificate is valid for the Compose service name `postgres` and for
  `localhost` (the container healthcheck). `sslmode=require` encrypts without
  verifying the chain, which is the existing production policy.
- The server key stays in `postgres_tls` and is mounted only into the `postgres`
  container. It is never mounted into the backend.
- `postgres-tls` is idempotent: it leaves existing material untouched on later
  starts, so restarts and application upgrades do not rotate the certificate.
- The one-shot service uses `postgres:15` because that image ships the
  `openssl` CLI. The database itself stays on the shipped `postgres:15-alpine`
  image.

The healthcheck connects over loopback with `PGSSLMODE=require`, so a container
is not reported healthy unless TLS is actually usable. The Compose persistence
check additionally asserts that the negotiated session is encrypted
(`pg_stat_ssl.ssl`) and that `SHOW ssl` is `on`.

### Upgrade behavior

The `postgres_tls` volume is separate from `postgres_data`. Existing
PostgreSQL data, users, and passwords are unchanged. If the TLS volume is
missing, the next start generates a certificate; removing `postgres_tls` does
not delete database data. Backups should include `postgres_data`;
`postgres_tls` can be regenerated, but keeping it avoids a certificate change.

External or managed PostgreSQL deployments that do not use
`infra/docker-compose.prod.yml` are unaffected. The backend's encryption
requirement still applies to them, but their certificate trust is configured by
that deployment, not by this bundled service.

## Persistent application data

Production Compose mounts two named volumes into the backend:

| Volume | Container path | Contents |
| --- | --- | --- |
| `app_data` | `/app/backend/data` | BYOK vault and encryption key, LanceDB/agent memory, pricing caches, embedding registry, sheet datasets, BPE workspaces, workspace skills, workflow definitions, office uploads/assignments, local backups |
| `scheduler_data` | `/app/backend/scheduler-data` | APScheduler SQLite job store |

PostgreSQL data is kept separately in `postgres_data`. Include all three in the
deployment backup plan.

`app_data` is host-local: it survives container replacement but not host loss.
Include it in off-site backups. Multiple backend replicas need shared storage or
an object-store retrieval backend, and the SQLite scheduler store remains
single-owner.

The backend image creates `/app/backend/data` and
`/app/backend/scheduler-data` owned by `atomuser` (UID/GID `1000`) and runs as
that user. Docker initializes a new named volume from the image directory, so a
fresh `app_data` volume is writable by the backend. Do not pre-create it as
root. If you replace the named volume with a bind mount, the host directory
must be writable by UID/GID `1000`.

Production Compose sets `ATOM_DATA_DIR=/app/backend/data`. Because production
uses PostgreSQL rather than a SQLite file, this pins fallback files that have no
database path to anchor against (for example the capability-routing journal)
onto the same volume. If you override `ATOM_DATA_DIR`, also set
`LANCEDB_URI`/`LANCEDB_URI_BASE` and `ATOM_OFFICE_DIR` to the corresponding
paths so retrieval and office files remain on the intended volume.

`app_data` contains secret material (`byok_encryption_key` and encrypted
provider keys) as well as user files. Protect backups like credentials: keep
them off shared storage, restrict their permissions, and delete temporary copies
after verification.

### Upgrade an existing deployment that has no `app_data`

An existing production backend stores these files in the container writable
layer. Recreating the container without first copying them loses application
configuration, stored provider keys, and retrieval data. Do **not** run
`docker compose up`, `docker compose down`, or `docker compose down --volumes`
before completing the copy below. `down` removes the old container and its
writable layer; `down --volumes` also destroys the named volumes.

Run the blocks below with Bash from the repository root. Use the same
Compose project for capture and restore. The commands assume
the documented repo-root Compose project. If the existing deployment used a
different project name or working directory, add the same `-p` and
`--project-directory` values so `ps` finds the existing `atom-backend`
container. A scaled service or a leftover one-off container makes that lookup
ambiguous, so the block refuses to guess rather than copying from the wrong
container.

```bash
set -euo pipefail

compose=(docker compose --project-directory . -f infra/docker-compose.prod.yml)

# 1. Stop application writes but keep the old backend container.
"${compose[@]}" stop -t 60 atom-backend

# 2. Resolve exactly one stopped container. A missing or ambiguous match
#    fails the block before anything is copied.
old_backend_ids=$("${compose[@]}" ps -a -q atom-backend)
if [ -z "$old_backend_ids" ]; then
  echo "no atom-backend container for this Compose project" >&2
  false
elif [ "$(printf '%s\n' "$old_backend_ids" | wc -l)" -ne 1 ]; then
  echo "refusing: expected one atom-backend container, found:" >&2
  printf '%s\n' "$old_backend_ids" >&2
  false
else
  old_backend=$old_backend_ids

  # 3. Read back the stopped container's mounts. A Source for
  #    /app/backend/data means the data is already persistent.
  docker inspect "$old_backend" --format \
    '{{range .Mounts}}{{.Type}} {{.Name}} {{.Source}} -> {{.Destination}}{{"\n"}}{{end}}'
  existing_source=$(docker inspect "$old_backend" --format \
    '{{range .Mounts}}{{if eq .Destination "/app/backend/data"}}{{.Source}}{{end}}{{end}}')

  if [ -n "$existing_source" ]; then
    echo "app_data is already persistent at: $existing_source" >&2
    echo "keep that source with the Compose override below; nothing is copied" >&2
  else
    # 4. Copy into a fresh private directory. mktemp -d creates the directory
    #    atomically with mode 0700, so a rerun never merges with an old copy.
    backup_dir=$(mktemp -d "${TMPDIR:-/tmp}/atom-prod-app-data-backup.XXXXXX")
    chmod 700 "$backup_dir"
    docker cp "$old_backend:/app/backend/data/." "$backup_dir/"

    # 5. Verify the copy before changing storage.
    test -d "$backup_dir"
    find "$backup_dir" -type f | wc -l
    du -sh "$backup_dir"
    echo "backup_dir=$backup_dir"
  fi
fi
```

Save this block as a script (for example `capture-app-data.sh`) and run it with
`bash capture-app-data.sh`, so the guards exit non-zero on a missing or
ambiguous container. Continue only after it succeeds and prints a
`backup_dir=` line. A child Bash process cannot set variables in the parent
shell, so copy the printed path into the restore assignment below.
If it printed `app_data is already persistent at:`, stop here and follow
[Keep an existing mount instead of migrating](#keep-an-existing-mount-instead-of-migrating)
instead of the copy and restore steps.

`mktemp -d` creates a new path per run, so a rerun cannot merge with an earlier
copy; an earlier attempt stays untouched at its own path. The backup directory
holds secret material and is mode `0700`: keep its path in `$backup_dir` and do
not delete it until the restored data is verified below. If `${TMPDIR:-/tmp}`
is a small tmpfs, set `TMPDIR` to a private directory on the data disk before
running the block.

Compare the file count and size against a pre-upgrade inventory of the old
container, and confirm expected files such as `byok_encryption_key`,
`atom_memory/`, or `sheet_datasets/` are present when the deployment used them.
Do not print the contents of key files.

With the updated Compose file, create the volume and restore the copy as the
backend runtime user. This starts a one-off container, not a service, and
uses the verified backup directory from the capture block.

```bash
backup_dir='/absolute/path/printed/by/the/capture/script'
test -d "$backup_dir" || exit 1

docker compose --project-directory . -f infra/docker-compose.prod.yml \
  run --rm --no-deps --user root -T \
  -v "$backup_dir:/restore:ro" \
  atom-backend sh -ec '
    test -z "$(ls -A /app/backend/data)" || {
      echo "refusing: app_data is not empty" >&2; exit 1; };
    cp -a /restore/. /app/backend/data/
    chown -R 1000:1000 /app/backend/data
  '
```

If the volume is not empty, stop and inspect it instead of overwriting. On an
SELinux host, use `-v "$backup_dir:/restore:ro,z"` if the container cannot read
the backup. Verify the restored tree as the runtime user before serving traffic:

```bash
docker compose --project-directory . -f infra/docker-compose.prod.yml \
  run --rm --no-deps -T atom-backend sh -ec '
    id
    test -w /app/backend/data
    find /app/backend/data -type f | wc -l
  '
```

The `id` output must show the backend account (UID `1000`), and the file count
must match the backup. Then start the deployment and repeat the health checks
above. Confirm a persisted setting or retrieval result survives a backend
restart. Retain the backup directory and the database backup until that
verification passes.

#### Keep an existing mount instead of migrating

If the mount readback in step 3 printed a `Source` for `/app/backend/data`, that
data is already on persistent storage. Do not copy it and do not add the
`app_data` volume at the same container path. Keep the existing source with a
Compose override file, for example `infra/docker-compose.app-data.override.yml`:

```yaml
services:
  atom-backend:
    volumes:
      - /srv/atom/app-data:/app/backend/data
```

For a bind mount, replace `/srv/atom/app-data` with the inspected `Source`.
For a named volume, use the inspected `Name` as the external volume name.
Docker's inspected `Source` for a named volume is its internal mountpoint.

```yaml
services:
  atom-backend:
    volumes:
      - existing_app_data:/app/backend/data
volumes:
  existing_app_data:
    external: true
    name: replace-with-inspected-volume-name
```

Run every Compose command with both files and list the override last:

```bash
docker compose --project-directory . \
  -f infra/docker-compose.prod.yml \
  -f infra/docker-compose.app-data.override.yml up -d
```

A later `-f` file replaces a service volume that has the same container target,
so `/app/backend/data` keeps its prior source and Compose does not also mount
`app_data` there. `scheduler_data` stays in the base file; do not repeat it in
the override unless you mean to relocate it. Confirm the merged configuration
before starting:

```bash
docker compose --project-directory . \
  -f infra/docker-compose.prod.yml \
  -f infra/docker-compose.app-data.override.yml config
```

It must show exactly one `/app/backend/data` mount for `atom-backend`, pointing
at the existing source. The override contains only a path, so keep it with the
deployment and use the same two `-f` files for later restarts and upgrades.

Logs and `backend/analytics_data` metrics are written outside
`/app/backend/data` and are not covered by `app_data`. Treat logs as
non-durable diagnostics, and treat analytics metrics as regenerable. If the
deployment relies on the generated bootstrap administrator password, set
`ADMIN_PASSWORD` explicitly instead of relying on
`backend/logs/bootstrap_admin_password.txt`.

### Preserve existing workflow definitions

The backend image sets `ATOM_WORKFLOW_CATALOG_DIR=/app/backend/data`.
Personal, Standard and Production Compose mount that directory on the
application data volume. The catalog, its lock and temporary files for
atomic updates share the directory. Keep the directory writable and
mount the directory as a unit. Mounting a single file can prevent atomic
replacement.

**Before upgrading an existing backend**, stop writers and keep the old
container. An image replacement cannot recover files from a removed
container.

1. Check for `/app/backend/workflows.json` in the stopped old container.
   If present, copy it to protected backup storage and record its checksum.
   Keep a backup of the application data volume as well.
2. With the replacement still stopped, place the verified catalog at
   `/app/backend/data/workflows.json` on its application data volume. Ensure
   the backend user can read the file and write to its parent. If a different
   catalog already exists, preserve both and reconcile them before proceeding.
   Never replace an existing catalog with an empty file.
3. Preserve **version history** separately from the JSON catalog. Older
   backends may keep `/app/backend/workflow_versions.db` in the container
   even when the catalog is already on a volume. Check both that path and
   the mounted catalog directory before removing the old container.
   Preserve the database and any SQLite sidecar files together while writers
   are stopped. If both locations contain history, keep both copies and
   reconcile them before proceeding.
4. When migrating legacy history, use SQLite's backup API on a consistent
   working copy to create a new database beside the mounted catalog
   (normally `/app/backend/data/workflow_versions.db`). Keep the original
   checkpoint intact. Check database integrity, compare revision counts
   and latest versions by workflow and branch, and confirm the backend
   user can write to the database and its directory. A fresh container
   cannot detect history stranded in the previous container.
5. Start the replacement with scheduled execution and delivery disabled.
   Reopen an older revision and the latest one for a known workflow.
   [Check the restored workflow and receipt](production-readiness.md#restore-a-scheduled-workflow)
   before resuming work or retiring the previous container.

**Rolling back to a legacy image.** Check where that image reads history.
If it uses the working directory, restoring the mounted catalog alone will
leave history invisible. With writers stopped, restore the matching history
from the chosen checkpoint to the legacy location before startup. Preserve
newer revisions separately and verify compatibility on an isolated copy
before carrying them back. Check both the workflow definition and its
history before allowing edits.

For a source checkout, leaving the variable unset preserves the original
`backend/workflows.json` location. To move it, copy the file before starting
Atom and set the variable to the same existing absolute directory on every
process. An empty configured directory starts with no workflows. Atom will
not import an older copy from the source tree. Include the configured
directory in backups even if the database is stored elsewhere.

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `POSTGRES_PASSWORD` | ✅ | Database password |
| `SECRET_KEY` | ✅ | Backend authentication/session signing secret. Generate with `openssl rand -hex 32`; the production Compose file passes it to the backend at container start |
| `JWT_SECRET_KEY` | — | Documented compatibility fallback for `SECRET_KEY`. When `SECRET_KEY` is unset, the production Compose file passes `JWT_SECRET_KEY` as the backend's `SECRET_KEY`; prefer setting `SECRET_KEY` directly |
| `BYOK_ENCRYPTION_KEY` | ✅ | AI key encryption |
| `NEXTAUTH_SECRET` | ✅ | Web auth runtime secret; passed to the frontend at container start, never baked into the image |
| `NEXT_PUBLIC_API_URL` | — | Browser-facing backend origin compiled into the frontend. Defaults to `http://localhost:8001` for the Compose example |
| `NEXT_PUBLIC_ALLOW_LOOPBACK` | — | Defaults to `0`; set to `1` only for a same-host browser (for example with `NEXT_PUBLIC_API_URL=http://localhost:8001`). Leave `0` for a remote public origin |
| `NEXTAUTH_URL` | — | Public frontend origin for web auth callbacks. Defaults to `http://localhost:3000`; set to the operator's public frontend origin for remote deployments |
| `ALLOWED_HOSTS` | — | Additional public backend hosts. Production Compose always includes the internal `atom-backend:8000` authority and appends this comma-separated list |
| `OPENAI_API_KEY` | — | OpenAI API access (optional — LLM features disabled without) |
| `ANTHROPIC_API_KEY` | — | Anthropic Claude access (optional) |
| `TAVILY_API_KEY` | Optional | Web search capability |

The backend signing secret is `SECRET_KEY`. At container start, the production
Compose file resolves it from `SECRET_KEY` when provided, otherwise from the
documented `JWT_SECRET_KEY` compatibility name; `SECRET_KEY` wins when both are
set. Keep the same secret across restarts and backend replicas.

`BACKEND_URL` is fixed to `http://atom-backend:8000` by the production Compose
file for container-to-container server requests; it is not the browser-facing
URL. Remote deployments should configure the public frontend and backend
origins through a reverse proxy and set the operator's public origins, for
example:

```bash
NEXT_PUBLIC_API_URL=https://api.example.invalid
NEXT_PUBLIC_ALLOW_LOOPBACK=0
NEXTAUTH_URL=https://app.example.invalid
```

Keep the existing `NEXTAUTH_SECRET` in the deployment environment when
changing these origins.

Rebuild the frontend after changing a `NEXT_PUBLIC_*` value because those values
are compiled into the browser bundle.

## Health Checks

- Backend reachability: `curl -fsS http://localhost:8001/alive`

  A successful `/alive` response only means the API is reachable. It does not
  prove that startup seed data was written.

- Seed data: sign in as the bootstrap user, then request `GET /api/user/templates`
  with the session token:

  ```bash
  curl -fsS -H "Authorization: Bearer $TOKEN" http://localhost:8001/api/user/templates
  ```

  Confirm the bundled starter templates are present, repeat the read after an
  orderly restart, and compare the template IDs. A failed seed write can still
  leave `/alive` returning success; see the [deployment
  runbook](../deployment/DEPLOYMENT_RUNBOOK.md#step-2-run-database-migrations)
  for the full fresh-install rehearsal.

- Frontend: `curl -fsS http://localhost:3000/api/health`

  `/api/health` is public and reports this frontend HTTP service directly; it
  does not require a session or call the backend.

- The production Compose persistence check starts the frontend as well as the
  backend and completes a browser sign-in after container recreation. It uses
  disposable PostgreSQL and application-data volumes, supplies the documented
  same-host loopback opt-in for its own trial, and does not change the shipped
  public-origin defaults.

## Scaling

For high availability, consider:
- Using an external managed PostgreSQL (RDS, Cloud SQL)
- Deploying multiple backend replicas behind a load balancer
- Adding Redis for session and cache (not included in `infra/docker-compose.prod.yml`)

## Monitoring

`infra/docker-compose.prod.yml` does not include Prometheus or Grafana. Deploy
them separately if you need dashboards; see the [deployment
runbook](../deployment/DEPLOYMENT_RUNBOOK.md) for monitoring and verification
steps.
# Frontend to Backend Migration - Deployment Guide

## Overview

This guide provides step-by-step instructions for deploying the frontend-to-backend database migration across environments (staging and production).

**Migration Date**: February 2, 2026
**Feature Flag**: `NEXT_PUBLIC_USE_BACKEND_API`
**Rollout Strategy**: Gradual (10% → 50% → 100%)

---

## Table of Contents

- [Prerequisites](#prerequisites)
- [Pre-Deployment Checklist](#pre-deployment-checklist)
- [Staging Deployment](#staging-deployment)
- [Production Deployment](#production-deployment)
- [Gradual Rollout Process](#gradual-rollout-process)
- [Production API and seed verification](#step-1-deploy-backend-to-production)
- [Emergency Rollback](#emergency-rollback)

---

## Prerequisites

### Backend Requirements

- Python 3.11+
- FastAPI 0.104.0+
- SQLAlchemy 2.0+
- PostgreSQL 14+ (or SQLite for development)
- Alembic for database migrations

### Frontend Requirements

- Node.js 18+
- Next.js 15.5.0+
- Environment variables configured

### Access Requirements

- Backend server access (port 8000)
- Frontend server access (port 3000)
- Database access for migrations
- Monitoring tools access (Sentry, logs, metrics)

---

## Pre-Deployment Checklist

### 1. Backend Verification

```bash
# Run all backend tests
cd backend
pytest tests/test_user_management_api.py -v

# Verify database models
python -c "from core.models import User, EmailVerificationToken, Tenant; print('Models OK')"

# Check API endpoints
curl -fsS http://localhost:8001/api/v1/openapi.json | jq -e '.paths | keys | any(startswith("/api/users"))'
```

**Expected Results**:
- ✅ All 40+ tests pass
- ✅ All models import successfully
- ✅ All endpoints visible in Swagger UI

### 2. Frontend Verification

```bash
# Check TypeScript compilation
cd frontend-nextjs
npm run build

# Verify feature flag
grep NEXT_PUBLIC_USE_BACKEND_API .env.local

# Test API client
npm run test -- lib/__tests__/api-client.test.ts
```

**Expected Results**:
- ✅ No TypeScript errors
- ✅ Feature flag set to `false` (initial state)
- ✅ API client tests pass

### 3. Database Migration Verification

```bash
cd backend

# Check current migration version
alembic current

# Verify all migrations applied
alembic history | grep "Add user management models"

# Check tables exist
python -c "
from core.database import engine
from sqlalchemy import inspect
inspector = inspect(engine)
tables = inspector.get_table_names()
print('Tables:', tables)
assert 'email_verification_tokens' in tables
assert 'tenants' in tables
assert 'admin_users' in tables
assert 'meeting_attendance_status' in tables
assert 'financial_accounts' in tables
assert 'net_worth_snapshots' in tables
print('✅ All tables exist')
"
```

**Expected Results**:
- ✅ Migration "Add user management models" applied
- ✅ All 6 new tables exist

---

## Staging Deployment

### Step 1: Deploy Backend to Staging

```bash
# 1. Create staging branch
git checkout -b release/backend-migration-staging

# 2. For an existing PostgreSQL staging database, verify its history and migrate it.
cd backend
python -m scripts.initialize_postgres --check-upgrade
alembic upgrade heads

# 3. Deploy backend to staging
./deploy-backend.sh staging

# 4. Verify backend is running
curl https://staging-api.atom.com/api/users/me
# Expected: 401 Unauthorized (requires auth token)
```

**Verification**:
- [ ] Backend responds on staging URL
- [ ] All 6 route groups loaded in logs
- [ ] Database migrations successful
- [ ] No errors in backend logs

### Step 2: Deploy Frontend to Staging

```bash
# 1. Build frontend with feature flag DISABLED (initial state)
cd frontend-nextjs
echo "NEXT_PUBLIC_USE_BACKEND_API=false" >> .env.staging
npm run build

# 2. Deploy to staging
./deploy-frontend.sh staging

# 3. Verify frontend is running
curl https://staging.atom.com
# Expected: 200 OK
```

### Step 3: Test with Feature Flag Enabled

```bash
# Update staging environment to enable backend API
ssh staging-server
cd /var/www/frontend-nextjs
echo "NEXT_PUBLIC_USE_BACKEND_API=true" >> .env.local
pm2 restart frontend
```

### Step 4: Staging Testing Suite

Run comprehensive tests:
- User registration
- Email verification
- User login
- Password reset
- Session management

---

## Production Deployment

### Step 1: Deploy Backend to Production

```bash
# Deploy backend (zero-downtime deployment)
./deploy-backend.sh production

# Verify the API is reachable
curl -fsS https://api.atom.com/alive
# Expected: HTTP 200. Reachability only; this does not confirm seed data.

# Verify signed seed data after signing in as the bootstrap user
curl -fsS -H "Authorization: Bearer $TOKEN" https://api.atom.com/api/user/templates
# Expected: the bundled starter templates are listed.
```

### Step 2: Deploy Frontend to Production (Feature Flag Disabled)

```bash
# IMPORTANT: Start with feature flag DISABLED
cd frontend-nextjs
echo "NEXT_PUBLIC_USE_BACKEND_API=false" > .env.production
npm run build

# Deploy frontend
./deploy-frontend.sh production
```

---

## Gradual Rollout Process

### Week 1: 10% Rollout

**Objective**: Validate stability with small user segment

**Monitoring Dashboard**:
- API response time (p50, p95, p99)
- Error rate by endpoint
- Database connection pool usage
- Frontend error rate (Sentry)

**Alerting Thresholds**:
- API p95 latency > 1s → WARNING
- API p95 latency > 2s → CRITICAL
- Error rate > 0.5% → WARNING
- Error rate > 1% → CRITICAL

**Success Criteria**:
- ✅ 24 hours stable
- ✅ Error rate < 0.1%
- ✅ API p95 < 500ms
- ✅ No user complaints

### Week 2: 50% Rollout

**Success Criteria**:
- ✅ 24 hours stable
- ✅ Error rate < 0.1%
- ✅ API p95 < 500ms

### Week 3: 100% Rollout

**Success Criteria**:
- ✅ 7 days stable
- ✅ Error rate < 0.05%
- ✅ All metrics improved vs baseline

---

## Emergency Rollback

### Immediate Rollback (< 5 minutes)

```bash
# Disable backend API feature flag
ssh production-frontend-server
cd /var/www/frontend-nextjs
sed -i 's/NEXT_PUBLIC_USE_BACKEND_API=true/NEXT_PUBLIC_USE_BACKEND_API=false/' .env.local
pm2 restart frontend
```

### Verification After Rollback

```bash
# Verify direct DB queries resume
tail -f /var/log/postgresql/postgresql.log

# Verify frontend works
curl -X POST https://atom.com/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email":"test@example.com","password":"password"}'
```

---

## Rollback Decision Matrix

| Severity | Symptoms | Action | Timeline |
|----------|----------|--------|----------|
| **CRITICAL** | 5xx errors > 5%, API down | Immediate rollback to 0% | < 5 min |
| **HIGH** | 5xx errors > 1%, API p95 > 2s | Rollback to previous level | < 15 min |
| **MEDIUM** | Error rate > 0.5% | Pause rollout, investigate | < 1 hour |
| **LOW** | Error rate > 0.1% | Monitor, continue | Continue |

---

**Last Updated**: February 2, 2026
**Version**: 1.0.0
