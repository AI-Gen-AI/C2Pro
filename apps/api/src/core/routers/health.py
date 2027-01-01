"""
C2Pro - Health Check Router

Provides endpoints for monitoring application health, essential for container
orchestrators like Kubernetes and uptime monitoring services.

Note: Health endpoints use get_raw_session (no tenant context) since they
are typically called by load balancers without authentication.
"""

import asyncio
import os
import secrets
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Header, HTTPException, status
from redis.exceptions import RedisError
from sqlalchemy import text

from src.config import settings
from src.core.cache import get_cache_service
from src.core.database import get_raw_session
from src.core.observability.request_telemetry import get_http_telemetry
from src.core.resilience import CircuitBreakerRegistry
from src.core.tasks.celery_app import celery_app
from src.core.tasks.ops_heartbeat import HEARTBEAT_CACHE_KEY
from src.core.tasks.queues import (
    QUEUE_ANALYSIS,
    QUEUE_INGESTION,
    QUEUE_LEGACY,
    QUEUE_MAINTENANCE,
)

logger = structlog.get_logger()

# Critical services that affect readiness
CRITICAL_CIRCUIT_BREAKER_SERVICES = ["anthropic_llm", "openai_embeddings", "r2_storage"]

# Platform variables that carry the commit a deployment was built from, most specific
# first. Railway sets RAILWAY_GIT_COMMIT_SHA; the rest keep the answer useful on other
# hosts and in local runs.
_DEPLOY_COMMIT_ENV_VARS = (
    "RAILWAY_GIT_COMMIT_SHA",
    "GIT_COMMIT_SHA",
    "SOURCE_VERSION",
    "COMMIT_SHA",
)

DEPLOY_COMMIT_UNKNOWN = "unknown"


def deployed_commit(environ: Mapping[str, str] | None = None) -> str:
    """Commit this process was built from, or ``unknown`` when the host doesn't publish it.

    It is published by ``/health`` so the deployed build can be accredited from outside,
    without access to the hosting platform. Always a string, so the published health
    contract does not change.

    Read it as a claim by the platform, not as proof of the artifact: it says which commit
    the host says it started, and it is only as trustworthy as the host. Proving that the
    running code is that commit needs something outside this process, such as comparing a
    served contract with the one in the repository.
    """

    source = os.environ if environ is None else environ
    for name in _DEPLOY_COMMIT_ENV_VARS:
        value = (source.get(name) or "").strip()
        if value:
            return value
    return DEPLOY_COMMIT_UNKNOWN


# ===========================================
# ROUTER SETUP
# ===========================================

router = APIRouter(
    prefix="/health",
    tags=["Health", "Public"],
)

# Timeout for dependency checks in seconds
HEALTH_CHECK_TIMEOUT = 2
# Healthy means the active consumers, across all workers, cover every queue the
# app publishes to. The legacy ``document_parsing`` queue is not one of them:
# a worker consuming only that (previous image / pinned CELERY_QUEUES) would
# never run new ingestion, analysis or reconcilers, so it reads as degraded.
DOCUMENT_PARSING_QUEUE = QUEUE_INGESTION
_REQUIRED_QUEUES = (QUEUE_INGESTION, QUEUE_ANALYSIS, QUEUE_MAINTENANCE)

# ===========================================
# LIVENESS PROBE
# ===========================================


@router.get(
    "/live",
    summary="Liveness Probe",
    description="Checks if the application process is running. This should not have external dependencies.",
)
async def liveness_check() -> dict[str, str]:
    """
    Checks if the application process is running (liveness).

    This endpoint is used by container orchestrators (like Kubernetes) to
    determine if the container needs to be restarted. It should be lightweight
    and not depend on external services like databases.
    """
    return {"status": "ok"}


# ===========================================
# READINESS PROBE
# ===========================================


@router.get(
    "/ready",
    summary="Readiness Probe",
    tags=["Public"],
    description="Checks if the application is ready to accept traffic by verifying connections to dependencies.",
)
async def readiness_check() -> dict[str, Any]:
    """
    Checks if the application is ready to handle requests.

    This endpoint verifies connectivity to essential services like the database
    and cache (Redis). A 503 Service Unavailable error will be returned if any
    dependency is not reachable, signaling to the load balancer to stop
    sending traffic to this instance.

    Also reports circuit breaker status for critical services.
    """
    db_status = "down"
    redis_status = "down"

    # Check Database (using raw session - no tenant context needed for health)
    try:
        async with get_raw_session() as db:
            await asyncio.wait_for(db.execute(text("SELECT 1")), timeout=HEALTH_CHECK_TIMEOUT)
            db_status = "up"
    except TimeoutError:
        logger.error("health_check_db_timeout")
    except Exception as e:
        logger.error("health_check_db_failed", error=str(e))

    # Check Redis Cache
    cache = get_cache_service()
    if cache and cache.enabled:
        try:
            # The service's ping method has its own internal timeout
            is_redis_ok = await asyncio.wait_for(cache.ping(), timeout=HEALTH_CHECK_TIMEOUT)
            if is_redis_ok:
                redis_status = "up"
        except TimeoutError:
            logger.error("health_check_redis_timeout")
        except RedisError as e:
            logger.error("health_check_redis_failed", error=str(e))
    elif cache:
        # Cache is enabled but not using Redis (e.g., in-memory fallback)
        redis_status = "in_memory_fallback"
    else:
        # Cache is not configured for this environment
        redis_status = "not_configured"

    # Check circuit breakers
    circuit_breakers = _get_circuit_breaker_summary()
    critical_circuits_ok = not any(
        cb.get("state") == "open"
        for name, cb in circuit_breakers.items()
        if name in CRITICAL_CIRCUIT_BREAKER_SERVICES
    )

    # Evaluate results
    is_healthy = db_status == "up" and redis_status in [
        "up",
        "in_memory_fallback",
        "not_configured",
    ]

    # Determine overall status
    if is_healthy and critical_circuits_ok:
        overall_status = "healthy"
    elif is_healthy and not critical_circuits_ok:
        overall_status = "degraded"  # Core services up but external circuits tripped
    else:
        overall_status = "unhealthy"

    result = {
        "status": overall_status,
        "database": db_status,
        "redis": redis_status,
        "circuit_breakers": circuit_breakers,
    }

    if overall_status == "unhealthy":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=result,
        )

    return result


def _get_circuit_breaker_summary() -> dict[str, dict[str, Any]]:
    """Get summary of all circuit breakers for health check."""
    all_status = CircuitBreakerRegistry.get_all_health_status()

    # Return simplified view for readiness
    return {
        name: {
            "state": status["state"],
            "failure_count": status["failure_count"],
            "failure_threshold": status["failure_threshold"],
        }
        for name, status in all_status.items()
    }


# ===========================================
# CIRCUIT BREAKER STATUS
# ===========================================


@router.get(
    "/circuit-breakers",
    summary="Circuit Breaker Status",
    description="Detailed status of all circuit breakers for external services.",
)
async def circuit_breaker_status() -> dict[str, Any]:
    """
    Get detailed status of all circuit breakers.

    Returns full statistics for each registered circuit breaker including:
    - Current state (closed/open/half_open)
    - Failure counts and thresholds
    - Recovery timeout information
    - Request statistics (total, successful, failed, rejected)
    """
    all_status = CircuitBreakerRegistry.get_all_health_status()
    open_circuits = CircuitBreakerRegistry.get_open_circuits()

    return {
        "total_breakers": len(all_status),
        "open_circuits": open_circuits,
        "breakers": all_status,
    }


# ===========================================
# GENERIC HEALTH ALIAS
# ===========================================


@router.get(
    "",
    summary="Generic Health Check",
    description="Simple uptime check. Returns {status: ok} for basic monitoring.",
)
async def generic_health_check() -> dict[str, str]:
    # El commit viaja aquí porque /health es ruta pública: permite acreditar qué build
    # responde desde fuera, sin acceso a la plataforma.
    return {"status": "ok", "commit": deployed_commit()}


@router.get(
    "/worker",
    summary="Celery Worker Health",
    description="Checks that a Celery worker is online and consuming the document_parsing queue.",
)
async def worker_health_check() -> dict[str, Any]:
    """Checks Celery worker availability for document parsing jobs."""
    try:
        inspect = celery_app.control.inspect()
        ping_result = inspect.ping() or {}
        queue_result = inspect.active_queues() or {}

        workers_online = sorted(ping_result.keys())
        consumed_names = {queue.get("name") for queues in queue_result.values() for queue in queues}
        workers_consuming_queue = sorted(
            worker_name
            for worker_name, queues in queue_result.items()
            if any(q.get("name") in (*_REQUIRED_QUEUES, QUEUE_LEGACY) for q in queues)
        )
        missing_queues = [name for name in _REQUIRED_QUEUES if name not in consumed_names]
    except Exception as exc:
        logger.error("health_check_worker_failed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "unhealthy",
                "queue": DOCUMENT_PARSING_QUEUE,
                "workers_online": [],
                "workers_consuming_queue": [],
                "error": str(exc),
            },
        ) from exc

    if not workers_consuming_queue:
        state, reason = "unhealthy", "no_worker_consuming_document_queues"
    elif missing_queues:
        legacy_only = not (consumed_names & set(_REQUIRED_QUEUES))
        state = "degraded"
        reason = (
            "legacy_queue_only: workers consume only document_parsing"
            if legacy_only
            else "missing_queues: " + ",".join(missing_queues)
        )
    else:
        state, reason = "healthy", None

    result: dict[str, Any] = {
        "status": state,
        "queue": DOCUMENT_PARSING_QUEUE,
        "workers_online": workers_online,
        "workers_consuming_queue": workers_consuming_queue,
        "missing_queues": missing_queues,
        "reason": reason,
    }

    if state != "healthy":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=result,
        )

    return result


# ===========================================
# OPERATIONAL TELEMETRY (pilot alerts)
# ===========================================
#
# These two endpoints exist for the pilot watchdog (ops/watchdog) and for a
# human on call. They are kept out of the published OpenAPI contract on
# purpose: they are operator surfaces, not part of what the web app consumes.

OPS_TOKEN_HEADER = "X-Ops-Token"
# Beat stamps the heartbeat every minute; five minutes of silence means the
# scheduler service stopped, which no other probe can see.
SCHEDULER_HEARTBEAT_MAX_AGE_SECONDS = 300


def _ops_token_matches(provided: str | None, expected: str) -> bool:
    """Constant-time comparison of the presented ops token."""

    candidate = (provided or "").strip()
    if not candidate:
        return False
    return secrets.compare_digest(candidate, expected)


@router.get(
    "/telemetry",
    include_in_schema=False,
    summary="Rolling HTTP telemetry for operational alerts",
)
async def http_telemetry(
    x_ops_token: Annotated[str | None, Header(alias=OPS_TOKEN_HEADER)] = None,
) -> dict[str, Any]:
    """What this process served in the last window: volume, 5xx and latency.

    Aggregates only: no request body, no query string, no user or tenant. It is
    the source the watchdog reads to alert on an error rate or a slow API, which
    the liveness and readiness probes cannot see (they answer for one request,
    not for the traffic).

    Unset ``OPS_TELEMETRY_TOKEN`` hides the endpoint (404) so an unconfigured
    deployment never exposes its traffic shape.
    """

    expected = (settings.ops_telemetry_token or "").strip()
    if not expected:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="not_found")
    if not _ops_token_matches(x_ops_token, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid_ops_token",
        )
    snapshot = get_http_telemetry().snapshot()
    return {"status": "ok", "commit": deployed_commit(), **snapshot.as_dict()}


@router.get(
    "/scheduler",
    include_in_schema=False,
    summary="Celery beat (scheduler) heartbeat",
)
async def scheduler_health_check() -> dict[str, Any]:
    """Report whether the scheduler is still ticking.

    ``/health/worker`` answers for the workers; nothing answered for beat, so a
    scheduler service that stopped looked exactly like a quiet system: no task
    ran and nobody noticed. Beat stamps ``ops:scheduler:heartbeat`` every minute
    and this probe reads its age.
    """

    cache = get_cache_service()
    if cache is None:
        return {
            "status": "not_configured",
            "reason": "cache_not_configured",
            "heartbeat_age_seconds": None,
            "max_age_seconds": SCHEDULER_HEARTBEAT_MAX_AGE_SECONDS,
            "last_heartbeat_at": None,
        }

    try:
        heartbeat = await cache.get_json(HEARTBEAT_CACHE_KEY)
    except Exception as exc:
        # The probe must answer with a state, not raise a raw cache error.
        logger.error("health_check_scheduler_failed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "unhealthy",
                "reason": "cache_error",
                "error": str(exc)[:200],
                "max_age_seconds": SCHEDULER_HEARTBEAT_MAX_AGE_SECONDS,
            },
        ) from exc

    last_at, age_seconds = _heartbeat_age(heartbeat)
    if last_at is None:
        state, reason = "missing", "no_scheduler_heartbeat"
    elif age_seconds is None:
        # A stamp we cannot read is not evidence of a live scheduler.
        state, reason = "unverifiable", "scheduler_heartbeat_unreadable"
    elif age_seconds > SCHEDULER_HEARTBEAT_MAX_AGE_SECONDS:
        state, reason = "stale", "scheduler_heartbeat_stale"
    else:
        state, reason = "healthy", None

    result: dict[str, Any] = {
        "status": state,
        "reason": reason,
        "heartbeat_age_seconds": age_seconds,
        "max_age_seconds": SCHEDULER_HEARTBEAT_MAX_AGE_SECONDS,
        "last_heartbeat_at": last_at,
    }
    if state != "healthy":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=result,
        )
    return result


def _heartbeat_age(heartbeat: Any) -> tuple[str | None, float | None]:
    """Read ``{"at": iso-timestamp}`` and return it with its age in seconds."""

    if not isinstance(heartbeat, Mapping):
        return None, None
    raw = heartbeat.get("at")
    if not isinstance(raw, str) or not raw:
        return None, None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return raw, None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    age = (datetime.now(UTC) - moment).total_seconds()
    return moment.isoformat(), round(max(age, 0.0), 1)
