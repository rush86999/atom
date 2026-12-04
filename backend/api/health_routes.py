"""
Health Check Routes for Kubernetes/ECS orchestration

Provides liveness and readiness probes for production orchestration:
- /health/live: Liveness probe (app process is alive)
- /health/ready: Readiness probe (dependencies are accessible)
- /health/metrics: Prometheus metrics endpoint

References:
- 15-RESEARCH.md: Health check patterns
- Kubernetes probes: https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/
- ECS health checks: https://docs.aws.amazon.com/AmazonECS/latest/developerguide/healthcheck_examples.html
"""

import asyncio
import logging
import psutil
import time
from datetime import datetime, timezone
from threading import Lock
from typing import Dict, Any

from fastapi import APIRouter, Depends, HTTPException, status
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import QueuePool

from core.database import get_db

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Health"])

# Constants for health checks
MIN_DISK_GB = 1.0  # Minimum 1GB free space required
DB_TIMEOUT_SECONDS = 5.0  # Database probe response deadline
_database_probe_lock = Lock()


@router.get(
    "/health/live",
    summary="Liveness Probe",
    description=(
        "Kubernetes/ECS liveness probe - checks if the application process is alive. "
        "Orchestration platforms use this to detect if the container needs restart. "
        "This endpoint should return 200 if the process is running."
    ),
    tags=["Health"],
    responses={
        200: {
            "description": "Application is alive",
            "content": {
                "application/json": {
                    "example": {
                        "status": "alive",
                        "timestamp": "2026-02-16T10:00:00Z"
                    }
                }
            }
        }
    },
    openapi_extra={
        "x-auth-required": False,
        "x-kubernetes-probe": "liveness"
    }
)
async def liveness_probe() -> Dict[str, Any]:
    """
    Liveness probe - checks if the application process is alive.

    Kubernetes/ECS uses this to detect if the container needs restart.
    This endpoint should return 200 if the process is running.

    Returns:
        {"status": "alive", "timestamp": "..."}

    Raises:
        HTTPException 500: Only if critical failure (should never happen)
    """
    return {
        "status": "alive",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get(
    "/health/ready",
    summary="Readiness Probe",
    description=(
        "Kubernetes/ECS readiness probe - checks if the application can handle traffic. "
        "Orchestration platforms use this to determine if the pod should receive requests. "
        "This endpoint checks critical dependencies: database connectivity and disk space."
    ),
    tags=["Health"],
    responses={
        200: {
            "description": "Application is ready to accept traffic",
            "content": {
                "application/json": {
                    "example": {
                        "status": "ready",
                        "timestamp": "2026-02-16T10:00:00Z",
                        "checks": {
                            "database": {
                                "healthy": True,
                                "message": "Database accessible",
                                "latency_ms": 5.23
                            },
                            "disk": {
                                "healthy": True,
                                "message": "25.5GB free",
                                "free_gb": 25.5
                            }
                        }
                    }
                }
            }
        },
        503: {
            "description": "Application not ready - dependency check failed",
            "content": {
                "application/json": {
                    "example": {
                        "status": "not_ready",
                        "timestamp": "2026-02-16T10:00:00Z",
                        "checks": {
                            "database": {
                                "healthy": False,
                                "message": "Database timeout after 5.0s",
                                "latency_ms": 5000.0
                            }
                        }
                    }
                }
            }
        }
    },
    openapi_extra={
        "x-auth-required": False,
        "x-kubernetes-probe": "readiness",
        "x-dependency-checks": ["database", "disk"]
    }
)
async def readiness_probe() -> Dict[str, Any]:
    """
    Readiness probe - checks if the application can handle traffic.

    Kubernetes/ECS uses this to determine if the pod should receive traffic.
    This endpoint checks critical dependencies (database, disk space).

    Returns:
        {"status": "ready", "checks": {...}}

    Raises:
        HTTPException 503: If any dependency check fails
    """
    checks = {}
    all_healthy = True

    # Check database connectivity
    db_status = await _check_database()
    checks["database"] = db_status
    if not db_status["healthy"]:
        all_healthy = False

    # Check disk space
    disk_status = await _check_disk_space()
    checks["disk"] = disk_status
    if not disk_status["healthy"]:
        all_healthy = False

    if all_healthy:
        return {
            "status": "ready",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "checks": checks,
        }
    else:
        # Return 503 if any dependency is unhealthy
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "not_ready",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "checks": checks,
            }
        )


async def _check_database() -> Dict[str, Any]:
    """
    Check database connectivity with timeout.

    Executes a simple "SELECT 1" query to verify database is accessible.

    Returns:
        {"healthy": bool, "message": str, "latency_ms": float}
    """
    start_time = datetime.now()
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(_run_database_probe), timeout=DB_TIMEOUT_SECONDS,
        )
        latency_ms = (datetime.now() - start_time).total_seconds() * 1000
        if result is None:
            message = "Previous database probe is still running"
        elif result:
            message = "Database accessible"
        else:
            message = "Database probe returned no row"
        return {
            "healthy": result is True,
            "message": message,
            "latency_ms": round(latency_ms, 2),
        }

    except asyncio.TimeoutError:
        logger.error(f"Database health check timed out after {DB_TIMEOUT_SECONDS}s")
        return {
            "healthy": False,
            "message": f"Database timeout after {DB_TIMEOUT_SECONDS}s",
            "latency_ms": DB_TIMEOUT_SECONDS * 1000,
        }
    except SQLAlchemyError as e:
        logger.error(f"Database health check failed: {e}")
        return {
            "healthy": False,
            "message": "Database error",
            "latency_ms": 0,
        }
    except Exception as e:
        logger.error(f"Unexpected database health check error: {e}")
        return {
            "healthy": False,
            "message": "Unexpected database error",
            "latency_ms": 0,
        }


def _run_database_probe() -> bool | None:
    # A response timeout does not cancel a blocking driver call. Keep the
    # session owned by its worker and admit at most one probe per process.
    if not _database_probe_lock.acquire(blocking=False):
        return None
    try:
        from core.database import SessionLocal

        db_session = SessionLocal()
        try:
            return _execute_db_query_session(db_session)
        finally:
            db_session.close()
    finally:
        _database_probe_lock.release()


def _execute_db_query_session(db_session) -> bool:
    """Execute SELECT 1 query to verify database connectivity (BUG-115 fix)."""
    try:
        result = db_session.execute(text("SELECT 1"))
        return result.fetchone() is not None
    except Exception as e:
        logger.error(f"Database query failed: {e}")
        raise


@router.get(
    "/health/db",
    summary="Database Connectivity Check",
    description=(
        "Database connectivity health check for deployment verification. "
        "Checks database is accessible and responsive with query timing. "
        "Includes connection pool status for monitoring. "
        "Used by smoke tests to verify database after deployment."
    ),
    tags=["Health"],
    responses={
        200: {
            "description": "Database is healthy",
            "content": {
                "application/json": {
                    "example": {
                        "status": "healthy",
                        "timestamp": "2026-02-20T10:00:00Z",
                        "database": {
                            "connected": True,
                            "query_time_ms": 5.23,
                            "pool_status": {
                                "size": 5,
                                "checked_in": 5,
                                "checked_out": 0,
                                "overflow": 0,
                                "max_overflow": 10
                            }
                        }
                    }
                }
            }
        },
        503: {
            "description": "Database is unreachable or slow",
            "content": {
                "application/json": {
                    "example": {
                        "status": "unhealthy",
                        "timestamp": "2026-02-20T10:00:00Z",
                        "database": {
                            "connected": False,
                            "error": "Database timeout after 5.0s"
                        }
                    }
                }
            }
        }
    },
    openapi_extra={
        "x-auth-required": False,
        "x-kubernetes-probe": "custom",
        "x-smoke-test": True
    }
)
def check_database_connectivity(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """
    Database connectivity health check.

    Checks database is accessible and responsive with query timing.
    Includes connection pool status for monitoring.

    Returns:
        {"status": "healthy", "database": {"connected": bool, "query_time_ms": float, "pool_status": {...}}}

    Raises:
        HTTPException 503: If database is unreachable or slow
    """
    start_time = time.time()

    try:
        if db.execute(text("SELECT 1")).fetchone() is None:
            raise SQLAlchemyError("Database probe returned no row")

        query_time = (time.time() - start_time) * 1000

        # Only queue pools expose these counters. Other pool types may still
        # serve a healthy database session.
        pool = db.get_bind().pool
        queue = pool if isinstance(pool, QueuePool) else None
        pool_status = {
            "size": queue.size() if queue is not None else None,
            "checked_in": queue.checkedin() if queue is not None else None,
            "checked_out": queue.checkedout() if queue is not None else None,
            "overflow": queue.overflow() if queue is not None else None,
            "max_overflow": getattr(queue, "_max_overflow", None),
        }

        health_status = {
            "status": "healthy",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "database": {
                "connected": True,
                "query_time_ms": round(query_time, 2),
                "pool_status": pool_status
            }
        }

        # Warn if query time >100ms
        if query_time > 100:
            health_status["database"]["warning"] = f"Slow query ({query_time:.2f}ms)"
            logger.warning(f"Database health check slow: {query_time:.2f}ms")

        return health_status

    except Exception as e:
        logger.error(f"Database health check failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "unhealthy",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "database": {
                    "connected": False,
                    "error": "Database connection failed"
                }
            }
        )


async def _check_disk_space() -> Dict[str, Any]:
    """
    Check available disk space.

    Verifies that the server has at least MIN_DISK_GB free space.

    Returns:
        {"healthy": bool, "message": str, "free_gb": float}
    """
    try:
        disk = psutil.disk_usage('/')
        free_gb = disk.free / (1024 ** 3)  # Convert bytes to GB

        if free_gb >= MIN_DISK_GB:
            return {
                "healthy": True,
                "message": f"{free_gb:.2f}GB free",
                "free_gb": round(free_gb, 2),
            }
        else:
            logger.warning(f"Low disk space: {free_gb:.2f}GB free (minimum: {MIN_DISK_GB}GB)")
            return {
                "healthy": False,
                "message": f"Low disk space: {free_gb:.2f}GB free (minimum: {MIN_DISK_GB}GB)",
                "free_gb": round(free_gb, 2),
            }
    except Exception as e:
        logger.error(f"Disk space check failed: {e}")
        return {
            "healthy": False,
            "message": "Disk check error",
            "free_gb": 0,
        }


@router.get(
    "/health/stage-router",
    summary="Stage Router Phase & Guidance",
    description=(
        "Operator guidance for the stage router (Switchyard port): what phase "
        "it is in (off / collecting / ready / enforced) and exactly which flag "
        "to flip next. Read-only; returns row counts only, no sensitive data. "
        "See docs/architecture/SWITCHYARD_GAP_ANALYSIS.md for the rollout plan."
    ),
    tags=["Health", "Monitoring"],
    responses={
        200: {
            "description": "Stage router phase, audit-row counts, and next-action guidance",
        }
    },
    openapi_extra={"x-auth-required": False},
)
async def stage_router_status_route() -> Dict[str, Any]:
    """
    Stage router phase + operator guidance.

    Answers "when do I turn on the next flag?" — shadow collection first,
    calibration second, force-enforce only after per-workload certification.
    """
    try:
        from core.llm.stage_router import stage_router_status

        return stage_router_status()
    except Exception as e:
        logger.error(f"Stage router status failed: {e}")
        return {
            "phase": "error",
            "next_action": "Status unavailable",
            "error": "internal",
        }


@router.get(
    "/health/fleet-router",
    summary="Fleet Router Phase & Guidance",
    description=(
        "Operator guidance for fleet routing (shadow rollout): what phase it "
        "is in (off / blocked / collecting / ready / enforced) and exactly "
        "which action to take next. Read-only; returns row counts only, no "
        "sensitive data. See docs/architecture/FLEET_ORCHESTRATION.md."
    ),
    tags=["Health", "Monitoring"],
    responses={
        200: {
            "description": "Fleet router phase, audit-row counts, and next-action guidance",
        }
    },
    openapi_extra={"x-auth-required": False},
)
async def fleet_router_status_route() -> Dict[str, Any]:
    """Fleet router phase + operator guidance.

    Answers "when do I flip force-enforce?" — shadow collection first,
    calibration second, pilot (force-enforce) only after the automation's
    consent-gated recommendation. Revocation is always automatic.
    """
    try:
        from core.fleet_orchestration.fleet_routing_stats import fleet_calibration_status

        return fleet_calibration_status()
    except Exception as e:
        logger.error(f"Fleet router status failed: {e}")
        return {
            "phase": "error",
            "next_action": "Status unavailable",
            "error": "internal",
        }


@router.get(
    "/health/decision-router",
    summary="Decision Plane Phase & Guidance",
    description=(
        "Operator guidance for the local decision plane (Ollaya sidecar): what "
        "phase it is in (off / collecting / ready / enforced) and exactly "
        "which flag to flip next. Read-only; returns row counts only, no "
        "sensitive data. See docs/architecture/OLLAYA_DECISION_PLAN.md."
    ),
    tags=["Health", "Monitoring"],
    responses={
        200: {
            "description": "Decision plane phase, audit-row counts, and next-action guidance",
        }
    },
    openapi_extra={"x-auth-required": False},
)
async def decision_router_status_route() -> Dict[str, Any]:
    """Decision plane phase + operator guidance.

    Answers "when do I certify a surface?" — shadow collection first,
    calibration second, consent-gated certify only after the automation's
    verdict. Revocation is always automatic.
    """
    session = None
    try:
        from core.database import SessionLocal
        from core.decision_automation import decision_status

        session = SessionLocal()
        return decision_status(session)
    except Exception as e:
        logger.error(f"Decision router status failed: {e}")
        return {
            "phase": "error",
            "next_action": "Status unavailable",
            "error": "internal",
        }
    finally:
        try:
            if session is not None:
                session.close()
        except Exception:
            pass


@router.get(
    "/health/metrics",
    summary="Prometheus Metrics",
    description=(
        "Prometheus metrics endpoint for monitoring and alerting. "
        "Returns metrics in Prometheus text format for scraping by Prometheus server "
        "or compatible monitoring systems. Includes application performance, "
        "request counts, error rates, and custom business metrics."
    ),
    tags=["Health", "Monitoring"],
    responses={
        200: {
            "description": "Prometheus metrics in text format",
            "content": {
                "text/plain": {
                    "example": "# HELP http_requests_total Total HTTP requests\n# TYPE http_requests_total counter\nhttp_requests_total{method=\"post\",endpoint=\"/api/atom-agent/chat\"} 1234\n"
                }
            }
        }
    },
    openapi_extra={
        "x-auth-required": False,
        "x-prometheus-scrape": True,
        "x-content-type": "text/plain; version=0.0.4; charset=utf-8"
    }
)
async def prometheus_metrics():
    """
    Prometheus metrics endpoint.

    Returns metrics in Prometheus text format for scraping.
    Use with Prometheus server or compatible monitoring systems.

    Returns:
        Response with content-type: text/plain; version=0.0.4; charset=utf-8
    """
    from fastapi.responses import Response
    metrics = generate_latest()
    return Response(content=metrics, media_type=CONTENT_TYPE_LATEST)


@router.get(
    "/health/sync",
    summary="Sync Subsystem Health",
    description=(
        "Health check for Atom SaaS sync subsystem. "
        "Checks sync status, WebSocket connection, and recent errors. "
        "Used by monitoring systems and orchestration platforms to verify sync health."
    ),
    tags=["Health", "Sync"],
    responses={
        200: {
            "description": "Sync subsystem is healthy or degraded",
            "content": {
                "application/json": {
                    "example": {
                        "status": "healthy",
                        "last_sync": "2026-02-19T10:00:00Z",
                        "sync_age_minutes": 5,
                        "websocket_connected": True,
                        "scheduler_running": True,
                        "recent_errors": 0,
                        "checks": {
                            "last_sync": {"healthy": True},
                            "websocket": {"healthy": True},
                            "scheduler": {"healthy": True},
                            "errors": {"healthy": True}
                        },
                        "details": {
                            "failed_checks": [],
                            "degraded_checks": [],
                            "total_checks": 4
                        }
                    }
                }
            }
        },
        503: {
            "description": "Sync subsystem is unhealthy",
            "content": {
                "application/json": {
                    "example": {
                        "status": "unhealthy",
                        "last_sync": "2026-02-19T08:00:00Z",
                        "sync_age_minutes": 125,
                        "websocket_connected": False,
                        "scheduler_running": True,
                        "recent_errors": 5,
                        "checks": {
                            "last_sync": {"healthy": False},
                            "websocket": {"healthy": False}
                        },
                        "details": {
                            "failed_checks": ["last_sync", "websocket"],
                            "degraded_checks": [],
                            "total_checks": 4
                        }
                    }
                }
            }
        }
    },
    openapi_extra={
        "x-auth-required": False,
        "x-kubernetes-probe": "custom",
        "x-subsystem": "sync"
    }
)
async def sync_health_probe():
    """
    Sync subsystem health check.

    Checks the health of the Atom SaaS sync subsystem including:
    - Last sync age (should be within 30 minutes)
    - WebSocket connection status
    - Scheduler status
    - Recent error count

    Returns:
        - 200: Sync subsystem is healthy or degraded
        - 503: Sync subsystem is unhealthy

    Health status:
    - healthy: All checks passed
    - degraded: Some checks failed but not critical (e.g., sync is stale but not critical)
    - unhealthy: Critical checks failed (e.g., WebSocket disconnected, scheduler stopped)
    """
    from core.sync_health_monitor import get_sync_health_monitor

    monitor = get_sync_health_monitor()
    db = get_db()
    db_session = next(db)

    try:
        health_status = monitor.check_health(db_session)
        http_status = monitor.get_http_status(health_status)

        if http_status != 200:
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=http_status,
                content=health_status
            )

        return health_status

    finally:
        db_session.close()


@router.get(
    "/metrics/sync",
    summary="Sync Metrics",
    description=(
        "Prometheus metrics for Atom SaaS sync operations. "
        "Returns sync-specific metrics including duration, success rate, cache size, "
        "WebSocket status, rating sync, and conflict resolution metrics. "
        "Scraped by Prometheus server for monitoring and alerting."
    ),
    tags=["Health", "Monitoring", "Sync"],
    responses={
        200: {
            "description": "Prometheus metrics in text format",
            "content": {
                "text/plain": {
                    "example": "# HELP sync_duration_seconds Duration of sync operations\n# TYPE sync_duration_seconds histogram\nsync_duration_seconds_bucket{operation=\"skills\",status=\"success\",le=\"1.0\"} 45\nsync_duration_seconds_sum{operation=\"skills\",status=\"success\"} 123.45\n"
                }
            }
        }
    },
    openapi_extra={
        "x-auth-required": False,
        "x-prometheus-scrape": True,
        "x-content-type": "text/plain; version=0.0.4; charset=utf-8",
        "x-subsystem": "sync"
    }
)
async def sync_prometheus_metrics():
    """
    Sync-specific Prometheus metrics endpoint.

    Returns metrics for:
    - Sync operations (duration, success, errors)
    - Cache size (skills, categories)
    - WebSocket status (connection, reconnections, messages)
    - Rating sync (duration, pending, failed uploads)
    - Conflict resolution (detected, resolved, unresolved)

    Returns:
        Response with content-type: text/plain; version=0.0.4; charset=utf-8
    """
    from prometheus_client import generate_latest, CONTENT_TYPE_LATEST, REGISTRY
    from fastapi.responses import Response

    # Import sync metrics to register them
    import monitoring.sync_metrics

    # Generate metrics for all registered collectors
    metrics = generate_latest(REGISTRY)

    return Response(content=metrics, media_type=CONTENT_TYPE_LATEST)
