# Atom system overview

Atom is a self-hosted, single-tenant application. Users have roles and
workspace boundaries within their installation. Database tenant fields still
participate in authorization and historical record compatibility.

Start with the [local quickstart](../getting_started/quick-start.md) and the
[verified workflows](../demo/VERIFIED_WORKFLOWS.md). The
[product goal map](../engineering/CURRENT_GOAL_MAP_2026_11_17.md) records
which behaviors have been verified and which remain open.

## Application architecture

| Component | Source | Role |
| --- | --- | --- |
| Web application | [frontend-nextjs](../../frontend-nextjs/) | Next.js and TypeScript interface for signed-in work, assignments, teaching and approvals. Check the [package manifest](../../frontend-nextjs/package.json) for current dependency versions. |
| API and execution | [backend](../../backend/) | FastAPI routes, scoped authorization, agent and workflow execution, and durable task state. The full API entry point is [main_api_app.py](../../backend/main_api_app.py). |
| Data and recovery | [Database architecture](../reference/DATABASE_ARCHITECTURE.md) | Application SQL state, local document and retrieval stores, and separate scheduler state. |
| Optional interfaces and services | [Deployment diagrams](../reference/ARCHITECTURE_DIAGRAMS.md#self-hosted-single-tenant-deployment) | Deployment-profile services with separately documented setup and verification. Web qualification is tracked before mobile work. |

## Self-hosted deployment

The personal and standard configurations both publish the API on host port
**8001**, mapped to container port **8000**. Their frontend ports and database
configurations differ.

| Configuration | Web port | SQL state | Scheduler state |
| --- | --- | --- | --- |
| [Personal Compose](../../docker-compose-personal.yml) | 3001 | SQLite by default, with the app data volume also holding local retrieval data | Separate `scheduler_data` volume by default |
| [Standard Compose](../../docker-compose.yml) | 3000 | PostgreSQL service with a persistent data volume | Separate `scheduler_data` volume by default |
| [Production Compose](../../infra/docker-compose.prod.yml) | 3000 | PostgreSQL service with a persistent data volume | Separate `scheduler_data` volume |

Standard and production Compose also keep backend application files and
retrieval data in `app_data` at `/app/backend/data`.

Use the [deployment guide](../deployment/DOCKER_DEPLOYMENT.md) for current
commands. Review the [deployment and recovery diagrams](../reference/ARCHITECTURE_DIAGRAMS.md#self-hosted-single-tenant-deployment)
before planning a backup. The scheduler job store and application database
both need to be included.

## Authority, teaching and long-running work

- The [API reference](API_REFERENCE.md) describes the routed surface. Signed-in
  role, workspace, and operation-specific checks determine access.
- [Training and graduation](../agents/TRAINING_AND_GRADUATION.md) describes how
  teaching, verified work, and authorized reviews change agent capability.
  The [full graduation guide](../agents/graduation.md) covers maturity criteria
  and the autonomy goal with explicit domain exceptions.
- The [verified information-wait trial](../acceptance/evidence/task_wait_real_48hour_original_d6d9b82a8/README.md)
  records the original controlled 48-hour continuation. The goal map records
  which broader external information and repeat-work paths still need proof.

The [archived enhancement plan](../../archive/root_files/ATOM_ENHANCEMENT_PLAN.md)
contains historical design proposals, including federation and orchestration.
The [previous overview](https://github.com/rush86999/atom/blob/c5c59390dae133987f5c80b14c28b4896eb5a1bd/docs/architecture/SYSTEM_OVERVIEW.md)
is retained for historical context. Use the current linked sources for
deployment and release claims.
