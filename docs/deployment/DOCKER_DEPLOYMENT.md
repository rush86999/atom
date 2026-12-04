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

## Start the Personal configuration

Run from the repository root with Docker and the Compose plugin installed.
If you do not have an `.env` file yet, copy [the example](../../.env.example).
Set independent private values for `SECRET_KEY`, `JWT_SECRET_KEY`, and
`BYOK_ENCRYPTION_KEY`. For model-backed features, configure the model you
intend to use. Local inference needs a reachable Ollama service and the
corresponding local-only and endpoint settings. See [local setup](../getting_started/quick-start.md).

```bash
docker compose -f docker-compose-personal.yml up -d --build
docker compose -f docker-compose-personal.yml ps
curl --fail --silent --show-error http://127.0.0.1:8001/alive
```

The frontend waits for backend health. If startup stalls, inspect the
backend logs with `docker compose -f docker-compose-personal.yml logs atom-backend`.
To stop the stack while preserving its named volumes, use
`docker compose -f docker-compose-personal.yml down`.

## Plan a Standard deployment

The Standard configuration adds PostgreSQL, the piece engine, and a browser
service. Configure your own database credentials and review the
[PostgreSQL operating guidance](../operations/postgresql-production.md) before
using persistent business data. The example files publish host ports and use
loopback browser API URLs. Review port exposure and browser configuration
before allowing remote access.

The [architecture reference](../reference/ARCHITECTURE_DIAGRAMS.md) links
the tested restart and restore boundaries. A production rollout needs its
own backup, recovery, security, and load verification.

---

**Need Help?** Check the main [documentation index](../README.md) for more resources.

**Found an Issue?** Help us improve by contributing to the documentation.
