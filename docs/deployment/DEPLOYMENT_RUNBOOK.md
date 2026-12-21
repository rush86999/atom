# Atom Deployment Runbook

> **Version:** 1.0
> **Last Updated:** 2026-02-16
> **Purpose:** Step-by-step deployment and rollback procedures for production environments

---

## Overview

This runbook provides comprehensive procedures for deploying Atom to production environments, including pre-deployment checklists, step-by-step deployment instructions, rollback procedures, and post-deployment verification.

**Deployment Architecture:**
- **Backend:** FastAPI with Python 3.11
- **Database:** PostgreSQL 14+ with Alembic migrations
- **Cache:** Redis 7+ for WebSocket and caching
- **Container:** Docker with rolling restarts
- **Monitoring:** Prometheus metrics and structured logging

**Target Environments:**
- Staging: Automatic deployment on merge to main
- Production: Manual approval required

---

## Pre-Deployment Checklist

### 1. Code Quality

- [ ] All tests passing: `pytest tests/ --cov`
- [ ] Code coverage threshold met: `>=25%`
- [ ] No critical security vulnerabilities: `bandit -r backend/`
- [ ] Linting passes: `ruff check backend/`
- [ ] Type checking passes: `mypy backend/`

### 2. Database

- [ ] Migration script created: `alembic revision -m "description"`
- [ ] Migration reviewed for backward compatibility
- [ ] Database recovery rehearsed against an isolated copy of the release checkpoint
- [ ] Database backup created: `pg_dump atom > backup_$(date +%Y%m%d).sql`

### 3. Configuration

- [ ] Environment variables documented in `.env.example`
- [ ] Secrets updated in production secrets manager
- [ ] Docker image version tagged: `atom:$VERSION`
- [ ] Configuration file changes reviewed

### 4. Monitoring

- [ ] Alerts configured for deployment window
- [ ] On-call engineer notified
- [ ] Rollback plan documented and reviewed
- [ ] Metrics dashboard open and monitoring

### 5. Documentation

- [ ] CHANGELOG.md updated with version notes
- [ ] Breaking changes documented
- [ ] Feature flags documented
- [ ] API changes communicated to stakeholders

---

## Deployment Steps

### Docker Compose release

1. Identify the running project before changing files. Record its project name,
   project directory, ordered Compose files, explicit environment files in
   order, active profiles and exact image IDs. Keep the previous files and
   immutable images available for rollback. Protect environment files and keep
   their contents out of logs.
2. Reuse the same project options on every command, including each
   `--env-file` and `-f`. Account for shell overrides. Run
   `docker compose` with those options followed by `config --quiet` to validate
   and `config --services` to list services. The
   [production configuration](../../infra/docker-compose.prod.yml) has separate
   `atom-backend`, `atom-frontend` and `atom-piece-engine` services.
3. Compare the resolved baseline privately against the running containers.
   A valid configuration can still select a different database or lose the
   key needed to read saved workflow progress. Stop on unexplained differences
   in settings, images, mounts or port bindings. Check the candidate against
   that verified baseline and confirm only intended changes.
4. Follow the [production upgrade guide](../operations/deployment.md#persistent-application-data)
   to preserve application files and workflow definitions. Quiesce writers
   and capture a coordinated checkpoint of the database, managed files,
   workflow catalog and scheduler store before migration.
5. For database changes, follow the applicable migration guidance in Step 2
   after the checkpoint and before starting the new services. Apply the reviewed release with the recorded project options. Check service
   health, sign-in and access to existing records before resuming traffic.

### Step 1: Prepare Release

```bash
# Set version
export VERSION=$(date +%Y%m%d-%H%M%S)
echo "Deploying version: $VERSION"

# Create git tag
git tag -a v$VERSION -m "Release $VERSION"
git push origin v$VERSION

# Verify tests pass
pytest tests/ --cov --cov-report=term-missing
```

### Step 2: Run Database Migrations

**Empty PostgreSQL databases.** Raw `alembic upgrade heads` still cannot
bootstrap an empty database. On an empty PostgreSQL 16 schema it fails at
revision `b78e9c2f1a3d`, which alters `agent_registry` before the migration
history creates it. The application can bootstrap tables at startup, but that
bootstrap does not record Alembic history. The transactional initializer
below provides the fresh-install path; verify it for your release before
deploying a new PostgreSQL database.

For a fresh-install rehearsal, verify the target PostgreSQL database uses UTF-8
before provisioning it:

```sql
SHOW server_encoding;
```

The expected result is `UTF8`. On a disposable PostgreSQL 16 database using
`SQL_ASCII`, Atom returned a successful `/alive` response while startup
failed to write seed data containing non-ASCII characters. A UTF-8 rehearsal
of the same release created the three bundled personal starter templates and
preserved them across restart. After boot, sign in as the bootstrap user and
check the expected starter templates through `GET /api/user/templates`. Repeat
the read after an orderly restart and compare the template IDs. Run the check
with a fresh rehearsal database so pre-existing seed rows cannot mask a failed
startup.

**Fresh UTF-8 target.** From `backend`, run the transactional initializer
against the empty database, then verify all migration heads with ordinary
Alembic:

```bash
cd backend

# Create the schema transactionally and record the initial Alembic state.
python -m scripts.initialize_postgres

# Verify every head is satisfied.
alembic heads
alembic current
```

`alembic current` must report every revision returned by `alembic heads`. The
initializer must succeed before the application starts. If it fails, leave the
database empty, correct the cause, and retry; do not fall back to raw
`alembic upgrade heads` on an empty database.

**Existing Alembic-managed target.** Confirm the database uses `UTF8`, take a
backup, and rehearse the upgrade on a staging copy. Then run the read-only
compatibility check from `backend` before applying anything:

```bash
cd backend

# Read-only: verify the target's exact Alembic history and upgrade path.
python -m scripts.initialize_postgres --check-upgrade

# Check current migration version
alembic current

# Review migration plan
alembic history | head -20

# Inspect the migration heads
alembic heads

# Execute migrations
alembic upgrade heads

# Verify migration success
alembic current
```

The `--check-upgrade` check is read-only. An existing target with exact legacy
Alembic history needs no fresh bootstrap marker; after the check passes, run
the ordinary `alembic upgrade heads` shown above. If the target history is
unknown, stop. Do not bootstrap, stamp, or upgrade an unknown target; follow
the current release guidance and resolve the history before retrying.

Compare the applied revisions with `alembic heads`. Atom has parallel
migration branches. Rehearse the upgrade against a staging copy before
applying it to production. An offline SQL preview cannot test database
state or migrations that read data.

The draft initializer has been verified in PostgreSQL 15 (PG15) and PostgreSQL
16 (PG16) core database rehearsals. These rehearsals cover core database
bootstrap only; they are not a claim that a full Docker Compose deployment has
been verified.

**Migration Verification:**
```sql
-- Check schema version
SELECT * FROM alembic_version;

-- Verify tables exist
\dt

-- Check row counts for critical tables
SELECT 'agent_registry' as table_name, COUNT(*) FROM agent_registry
UNION ALL
SELECT 'agent_execution', COUNT(*) FROM agent_execution
UNION ALL
SELECT 'episode', COUNT(*) FROM episode;
```

### Step 3: Build the Kubernetes image

```bash
# Build image with version tag
docker build -t atom:$VERSION -t atom:latest .

# Tag for registry
docker tag atom:$VERSION registry.example.com/atom:$VERSION
docker tag atom:$VERSION registry.example.com/atom:latest

# Push to registry
docker push registry.example.com/atom:$VERSION
docker push registry.example.com/atom:latest

# Verify image exists
docker images | grep atom
```

### Step 4: Update Deployment Configuration

**For Kubernetes:**
```bash
# Update deployment image
kubectl set image deployment/atom atom=registry.example.com/atom:$VERSION

# Verify rollout status
kubectl rollout status deployment/atom

# Check pod status
kubectl get pods -l app=atom
```

### Step 5: Kubernetes rolling restart

```bash
kubectl rollout restart deployment/atom
```

### Step 6: Verify Health Checks

```bash
# Check liveness (service is running)
curl -f http://atom.example.com/health/live || echo "FAILED: Liveness check"

# Check readiness (service can accept traffic)
curl -f http://atom.example.com/health/ready || echo "FAILED: Readiness check"

# Check database connectivity
curl -f http://atom.example.com/health/ready | jq '.checks.database'

# Check Redis connectivity
curl -f http://atom.example.com/health/ready | jq '.checks.redis'

# Check LLM provider connectivity
curl -f http://atom.example.com/health/ready | jq '.checks.llm'
```

**Expected Response:**
```json
{
  "status": "healthy",
  "version": "$VERSION",
  "checks": {
    "database": "healthy",
    "redis": "healthy",
    "llm": "healthy"
  },
  "timestamp": "2026-02-16T19:00:00Z"
}
```

### Step 7: Monitor Metrics

```bash
# Check Prometheus metrics
curl http://atom.example.com/metrics | grep -E "atom_|http_"

# Key metrics to monitor:
# - atom_http_requests_total: Request rate
# - agent_executions_total: Agent execution rate
# - governance_cache_hit_rate: Cache performance
# - atom_error_rate: Error percentage
# - atom_latency_seconds: Response latency

# View in Grafana dashboard
# http://grafana.example.com/d/atom-overview
```

**Baseline Metrics (First 15 Minutes):**
- Error rate: <1% (baseline)
- P95 latency: <1s (baseline)
- Request rate: Stable or increasing
- Database connections: <80% max
- Memory usage: <80% limit

---

## Rollback Procedure

### Trigger Rollback If:

- Error rate >5% for 5 minutes
- P95 latency >2s for 5 minutes
- Health checks failing for 2 minutes
- Database connection errors >10%
- Critical bug discovered in production

### Docker Compose rollback

Pause incoming work and stop writers. Retrieve the previous release manifest,
its exact images and the project settings recorded in the Compose release procedure. Check database
and file compatibility before starting the previous version. If the upgrade
changed stored data or compatibility is uncertain, follow the
[checkpoint recovery procedure](DOCKER_DEPLOYMENT.md#inspect-restored-schedules-before-they-run)
on an isolated target. Review any work since the checkpoint before switching
back. Verify sign-in, saved records and pending schedules before re-enabling
workers and traffic.

### Kubernetes rollback steps

#### Step 1: Identify Bad Version

```bash
# Check current deployment version
kubectl get deployment atom -o jsonpath='{.spec.template.spec.containers[0].image}'

# Check recent deployments
kubectl rollout history deployment/atom

# Check logs for errors
kubectl logs -l app=atom --tail=100 | grep -i error

# Check metrics for degradation
# http://prometheus.example.com/graph?g0.expr=rate(atom_error_rate[5m])
```

#### Step 2: Revert Deployment Configuration

**Kubernetes Rollback:**
```bash
# Rollback to previous revision
kubectl rollout undo deployment/atom

# Rollback to specific revision
kubectl rollout undo deployment/atom --to-revision=3

# Verify rollback status
kubectl rollout status deployment/atom

# Check pods are restarting
kubectl get pods -l app=atom
```

#### Step 3: Rolling Restart with Previous Version

```bash
# Verify old version is running
kubectl get pods -l app=atom -o jsonpath='{.items[*].spec.containers[0].image}'

# Watch pod startup
kubectl get pods -l app=atom -w

# Check logs
kubectl logs -l app=atom --tail=50 -f
```

#### Step 4: Verify Health Checks Return to Healthy

```bash
# Check liveness
curl -f http://atom.example.com/health/live

# Check readiness
curl -f http://atom.example.com/health/ready

# Verify all checks passing
curl -s http://atom.example.com/health/ready | jq '.status == "healthy"'
```

**Expected Rollback Timeline:**
- T+0 min: Rollback initiated
- T+2 min: All pods restarted with old version
- T+5 min: Health checks passing
- T+10 min: Metrics return to baseline

#### Step 5: Database Recovery (If Needed)

Record the affected database revisions with `alembic current` and compare
them with the intended release. Atom has parallel migration heads. Rehearse
the exact recovery path against a restored copy before changing a production
database.

For Compose deployments, use the [recovery procedure](DOCKER_DEPLOYMENT.md#inspect-restored-schedules-before-they-run)
to restore the database and matching application storage from the same
checkpoint. Keep schedules paused while checking the restored records,
artifacts, and pending runs. Document the measured recovery time and data
loss before resuming operation.

#### Step 6: Post-Mortem

```bash
# Document the incident
# Create incident report with:
# - Timeline of events
# - Root cause analysis
# - Impact assessment
# - Actions taken
# - Prevention measures

# Example incident template:
cat > incident_$(date +%Y%m%d).md <<EOF
# Incident Report: Deployment Failure $VERSION

## Timeline
- T+0 min: Deployed version $VERSION
- T+5 min: Error rate spiked to 15%
- T+10 min: Rollback initiated
- T+15 min: Service restored

## Root Cause
[Describe what went wrong]

## Impact
- Duration: 10 minutes
- Users affected: X
- Requests failed: Y

## Actions Taken
1. Identified error rate spike from metrics
2. Rolled back to previous version
3. Verified health checks passing

## Prevention
- [ ] Add pre-deployment smoke tests
- [ ] Improve monitoring alerts
- [ ] Fix bug in next release
EOF
```

---

## Post-Deployment Verification

### Health Checks

```bash
# All health checks passing
curl -s http://atom.example.com/health/ready | jq '.status == "healthy"'
# Expected: true

# Database connectivity
curl -s http://atom.example.com/health/ready | jq '.checks.database == "healthy"'
# Expected: true

# Redis connectivity
curl -s http://atom.example.com/health/ready | jq '.checks.redis == "healthy"'
# Expected: true

# LLM provider connectivity
curl -s http://atom.example.com/health/ready | jq '.checks.llm == "healthy"'
# Expected: true
```

### Error Rate

```bash
# Check error rate (Prometheus query)
curl -s 'http://prometheus.example.com/api/v1/query?query=rate(atom_http_errors_total[5m])' | jq '.data.result[0].value[1]'
# Expected: <0.01 (1%)

# Compare to baseline (last 24 hours)
curl -s 'http://prometheus.example.com/api/v1/query?query=rate(atom_http_errors_total[5m])' | jq '.data.result[0].value[1]'
```

### Latency

```bash
# Check P95 latency
curl -s 'http://prometheus.example.com/api/v1/query?query=histogram_quantile(0.95, atom_latency_seconds)' | jq '.data.result[0].value[1]'
# Expected: <1.0

# Check P99 latency
curl -s 'http://prometheus.example.com/api/v1/query?query=histogram_quantile(0.99, atom_latency_seconds)' | jq '.data.result[0].value[1]'
# Expected: <2.0
```

### Database

```bash
# Check database connection errors
curl -s 'http://prometheus.example.com/api/v1/query?query=rate(atom_db_errors_total[5m])' | jq '.data.result[0].value[1]'
# Expected: 0

# Check connection pool usage
curl -s 'http://prometheus.example.com/api/v1/query?query=atom_db_pool_active_connections' | jq '.data.result[0].value[1]'
# Expected: <80% of max connections
```

### Smoke Tests

```bash
# Test agent execution
curl -X POST http://atom.example.com/api/agents/execute \
  -H "Content-Type: application/json" \
  -d '{"agent_id": "test-agent", "query": "hello"}'

# Test canvas presentation
curl -X POST http://atom.example.com/api/canvas/present \
  -H "Content-Type: application/json" \
  -d '{"canvas_type": "generic", "content": "test"}'

# Test skill execution
curl -X POST http://atom.example.com/api/skills/execute \
  -H "Content-Type: application/json" \
  -d '{"skill_name": "test_skill", "inputs": {}}'
```

---

## Deployment Scenarios

### Scenario 1: Zero-Downtime Deployment

**Use Case:** Routine feature deployment, no breaking changes

**Steps:**
1. Follow standard deployment steps (Steps 1-7)
2. Use rolling restart to maintain availability
3. Monitor metrics for 30 minutes
4. No rollback expected

**Timeline:** 15-30 minutes

### Scenario 2: Breaking Change Deployment

**Use Case:** API changes, database schema modifications

**Steps:**
1. Deploy new version alongside old version (canary)
2. Route 10% traffic to new version
3. Monitor for 30 minutes
4. Gradually increase traffic to 100%
5. Rollback immediately if errors spike

**Timeline:** 2-3 hours

### Scenario 3: Emergency Hotfix

**Use Case:** Critical security patch, production bug fix

**Steps:**
1. Skip non-critical pre-deployment checks
2. Deploy directly to production
3. Monitor intensively for 1 hour
4. Have rollback plan ready

**Timeline:** 10-15 minutes

### Scenario 4: Database Migration

**Use Case:** Schema changes requiring data migration

**Steps:**
1. Create migration script with rollback
2. Test migration on staging database
3. Deploy application code first (backward compatible)
4. Run database migration
5. Monitor for 1 hour
6. Deploy new application code

**Timeline:** 1-2 hours

---

## Troubleshooting

### Deployment Fails

**Symptom:** kubectl rollout status fails

**Diagnosis:**
```bash
kubectl describe deployment atom
kubectl logs -l app=atom --tail=100
```

**Resolution:**
- Check image pull errors
- Verify resource limits
- Check pod crash loops
- See TROUBLESHOOTING.md for common issues

### Health Checks Fail After Deployment

**Symptom:** /health/ready returns 503

**Diagnosis:**
```bash
curl http://atom.example.com/health/ready | jq '.checks'
kubectl logs -l app=atom --tail=100 | grep -i error
```

**Resolution:**
- Check database connectivity
- Verify environment variables
- Restart pods if stuck
- Rollback if issues persist

### High Error Rate After Deployment

**Symptom:** Error rate >5% in metrics

**Diagnosis:**
```bash
# Check error types
kubectl logs -l app=atom --tail=1000 | grep ERROR | sort | uniq -c

# Check application logs
jq '.level == "error"' /var/log/atom/atom.log | tail -100
```

**Resolution:**
- Identify error pattern
- Check for configuration issues
- Rollback if critical bug
- See TROUBLESHOOTING.md

---

## Contacts

**Deployment Team:**
- DevOps Lead: devops@example.com
- Database Admin: dba@example.com
- On-Call Engineer: oncall@example.com (pager: +1-555-0100)

**Escalation:**
- Level 1: On-call engineer (immediate)
- Level 2: Engineering manager (30 minutes)
- Level 3: CTO (1 hour)

**Resources:**
- Monitoring Dashboard: http://grafana.example.com/d/atom-overview
- Run Manager: http://run-manager.example.com
- Incident Response: See INCIDENT_RESPONSE.md

---

## References

- **Operations Guide:** backend/docs/OPERATIONS_GUIDE.md
- **Troubleshooting:** backend/docs/TROUBLESHOOTING.md
- **Monitoring:** backend/docs/MONITORING.md
- **Architecture:** CLAUDE.md
- **Database Migrations:** backend/alembic/README.md
