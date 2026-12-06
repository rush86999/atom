# Run Atom Personal Edition

Personal Edition runs Atom's web app and API on one machine with SQLite and
local document storage. Use Compose for the web interface and persistent
volumes. Use the source-built wheel for a local API and CLI installation.
Both options can start without a hosted model credential. Model-backed tasks
need a configured model, and cloud providers and connectors can send data
to the services you configure.

## Start with Docker Compose

Install Docker with Compose and Git. From a fresh checkout, copy the
environment template. If `.env` already exists, edit it in place.

```bash
git clone https://github.com/rush86999/atom.git
cd atom
test -e .env || cp .env.example .env
```

Run `openssl rand -base64 32` once for each of `SECRET_KEY`,
`JWT_SECRET_KEY`, `BYOK_ENCRYPTION_KEY`, and `NEXTAUTH_SECRET`. Put the
generated values in `.env`, replacing the template placeholders. Set
`NEXTAUTH_URL=http://localhost:3001` for Personal Compose. Keep this file
private and preserve its existing keys when restarting or restoring.
The frontend uses the backend service name for same-origin requests inside
Compose. The browser uses the published host address.
For a fresh Compose setup, leave `SCHEDULER_JOB_STORE_URL` unset so scheduled
jobs use the named volume. An older template set `sqlite:///jobs.sqlite`,
which writes outside the scheduler volume. If an existing installation
uses that path, preserve the current scheduler database before replacing
the container or changing the setting.

```bash
docker compose -f docker-compose-personal.yml config --quiet
docker compose -f docker-compose-personal.yml up -d --build
docker compose -f docker-compose-personal.yml ps
curl -fsS http://localhost:8001/alive
```

Open [Atom in your browser](http://localhost:3001). The backend API uses port
8001. The shipped port mappings publish both ports on the host. For use
only from the same machine, bind each published port to loopback in the
[Compose file](../../docker-compose-personal.yml), using
`"127.0.0.1:3001:3000"` for the frontend and `"127.0.0.1:8001:8000"` for
the backend. Use the [production readiness guide](production-readiness.md)
before exposing a deployment to other machines.

## Install the local API and CLI from source

Use Python 3.11 to match the clean Linux wheel verification. Run these
commands from the repository root with a dedicated environment.

```bash
python3.11 -m venv .venv-personal
. .venv-personal/bin/activate
wheel_dir=$(mktemp -d)
python -m pip wheel --no-deps -w "$wheel_dir" ./backend
python -m pip install "$wheel_dir"/atom_os-*.whl
atom-os --version
```

For a startup check, switch to a dedicated working
directory outside the checkout, configure local storage there, and run
`atom-os start --host 127.0.0.1 --port 8000`. Request
`http://127.0.0.1:8000/alive` from another terminal and stop the server
with Ctrl+C when done. See the [wheel startup evidence](../deployment/DOCKER_DEPLOYMENT.md#personal-edition-wheel-startup).

## Configure a model when you need one

Use the [provider guide](../guides/LLM_PROVIDERS.md) to configure a supported
provider. The [Ollama setup](../getting_started/run-with-ollama.md) covers a
local model. In Personal Compose, `ATOM_LOCAL_ONLY=true` selects local-only
routing. Set `OLLAMA_BASE_URL` to an endpoint reachable from the backend
container and make sure the requested model is available. Feature
availability also depends on the configured product profile and permissions.
See the [feature reference](../reference/FEATURE_MATRIX.md) for verified
scope.

## Check health and protect stored data

```bash
curl -fsS http://localhost:8001/health/ready
docker compose -f docker-compose-personal.yml logs --tail=100 atom-backend
```

The readiness endpoint checks database connectivity and disk space.
Embedding initialization logs indicate startup of the configured provider
and storage connection. To verify retrieval quality, use an isolated scratch
database and vector store. The [memory evaluation harness](../../backend/core/memory_eval.py)
can create schema and write evaluation rows, so never point it at working
stores.

The Compose configuration mounts two named volumes. The project name may
prefix their actual Docker names.

| Compose volume | Mount | Data |
| --- | --- | --- |
| `atom-personal-data` | `/app/backend/data` | SQLite database, vector storage, and local artifacts |
| `scheduler_data` | `/app/backend/scheduler-data` | Default SQLite scheduler job store |

Before an upgrade, stop the application and capture both volumes plus the
configuration and encryption keys, with the keys stored securely. If you
configured an external scheduler store, protect it separately. Test the
restore in a separate installation before relying on the backup. Archiving
a host `./data` directory misses the default named volumes. If you inspect
SQLite directly, use a copy made while the application was stopped and keep
the associated SQLite files together.

```bash
docker compose -f docker-compose-personal.yml stop
docker compose -f docker-compose-personal.yml start
```

The [Personal Compose recovery evidence](../acceptance/evidence/compose_fresh_volume_restore_20261206/README.md) records a cold restore
to new named volumes, verification of the mounted paths, and sign-in as the
original account after startup.

The stop and start commands preserve both volumes. Avoid the volume-removal
option during routine troubleshooting. For a failed start, check the
backend logs, the three required environment values, and host port
availability before making changes.

## Continue with Atom

- [Try the sample job](../getting_started/quick-start.md)
- [Teach an agent and review its evidence](../agents/TRAINING_AND_GRADUATION.md)
- [Compare Compose deployments](../deployment/DOCKER_DEPLOYMENT.md)
- [Look up environment variables](../reference/ENVIRONMENT_VARIABLES.md)
