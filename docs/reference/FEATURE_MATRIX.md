# Atom deployment and feature reference

Atom is a self-hosted, single-tenant platform for teaching agents business rules and supervising the work they do. Start with the [release and installation guide](../../README.md) for the supported entry points and the current evidence.

## Deployment options

| | Personal Compose | Standard Compose |
| --- | --- | --- |
| Web interface | Port 3001 by default | Port 3000 by default |
| Backend API | Port 8001 by default | Port 8001 by default |
| Application data | SQLite and local vector storage | PostgreSQL with a persistent volume |
| Scheduler data | Separate scheduler volume | Separate scheduler volume |
| Additional services | Frontend and backend | PostgreSQL, piece engine, and browser service alongside frontend and backend |
| Setup | [Personal Compose file](../../docker-compose-personal.yml) | [Standard Compose file](../../docker-compose.yml) |

See the [Docker Compose reference](../deployment/DOCKER_DEPLOYMENT.md) for setup and [architecture diagrams](ARCHITECTURE_DIAGRAMS.md) for service topology and recovery evidence. Compose service definitions describe configuration. Production failover, sustained multi-worker operation, and broader deployment conditions require their own evidence.

## Capabilities and verification

| Capability | Verified scope and remaining work |
| --- | --- |
| Documents and business calculations | Controlled journeys covered stored document text and source-backed quote calculations, including reviewed terms and document output. Broader connected-source and model-grounding coverage is open. [Release evidence](../../README.md#recent-verified-progress) |
| Teaching and governance | Agents can use reviewed field mappings, rules, and terms. Current graduation uses scoped evidence and authorized review. The product goal is unrestricted autonomy with explicit domain exceptions. [Training and graduation](../agents/TRAINING_AND_GRADUATION.md) · [Graduation criteria](../agents/graduation.md) |
| Workflow and task continuation | A controlled original-task trial verified resumed execution after 48 actual hours. A separate regression verified two successive waits across process replacement. Live third-party inputs and broader business journeys still need qualification. [48-hour trial](../acceptance/evidence/task_wait_real_48hour_original_d6d9b82a8/README.md) · [Repeated-wait regression](https://github.com/rush86999/atom/pull/1183) |
| Connectors and advanced surfaces | Enabled surfaces depend on the configured product profile, credentials, and permissions. Check each connector or workflow against its acceptance record before treating it as qualified. [Web boundary](../acceptance/WEB_BOUNDARY_VERIFICATION_2026_11_16.md) · [Product goal map](../engineering/CURRENT_GOAL_MAP_2026_11_17.md) |
| Backup and recovery | Controlled PostgreSQL restoration verified schema, records, and selected authenticated reads in fresh processes. [Current-schema restore](../engineering/POSTGRES_CURRENT_SCHEMA_RESTORE_2026_12_02.md) |
