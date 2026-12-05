# Standard Compose API startup boundary

Compose PR #1217 at `8f17c1f03` makes the frontend wait for the backend Dockerfile health check. The backend image probes `GET /health` on port 8000. Docker Compose configuration resolved `service_healthy` for both Standard and Personal variants. Personal retains its existing `/alive` probe.

The actual FastAPI application at main `c5c59390d` was exercised with a fresh SQLite database using TestClient. The candidate does not modify the health route or core probes. Redis and the vector store were controlled to return degraded throughout. With the normal database session, `/health` returned 200 and database operational. Forcing the database session factory to raise returned 503 and database degraded while `/alive` still returned 200. Removing that controlled interruption restored `/health` to 200.

This verifies the Standard startup gate's database distinction. Hosted container startup and production PostgreSQL readiness remain separate.

## Hosted container and Compose configuration checks

The exact candidate `8f17c1f03` passed the [Docker job](https://github.com/rush86999/atom/actions/runs/47511549376/job/145647732504). Its separate steps passed for both Compose origin configurations, building the dual-app image, and comparing the backend product profile with the response forwarded through the frontend. The exact workflow's configuration step also passed locally for Standard and Personal with Docker Compose v5.1.4. The candidate integrates cleanly with main `4f0f2e6dd`.

The two Compose checks exercise rendered configuration. The hosted boot and forwarding checks exercise the dual-app image. Full Standard and Personal Compose startup, persistent database behavior under container restart, and the remaining required PR checks still need separate verification. The local Docker server did not answer its version probe, so a local container campaign was not run.
