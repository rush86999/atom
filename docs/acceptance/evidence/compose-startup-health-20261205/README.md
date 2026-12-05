# Standard Compose API startup boundary

Compose PR #1217 at `8f17c1f03` makes the frontend wait for the backend Dockerfile health check. The backend image probes `GET /health` on port 8000. Docker Compose configuration resolved `service_healthy` for both Standard and Personal variants. Personal retains its existing `/alive` probe.

The actual FastAPI application at main `c5c59390d` was exercised with a fresh SQLite database using TestClient. The candidate does not modify the health route or core probes. Redis and the vector store were controlled to return degraded throughout. With the normal database session, `/health` returned 200 and database operational. Forcing the database session factory to raise returned 503 and database degraded while `/alive` still returned 200. Removing that controlled interruption restored `/health` to 200.

This verifies the Standard startup gate's database distinction. Hosted container startup and production PostgreSQL readiness remain separate.
