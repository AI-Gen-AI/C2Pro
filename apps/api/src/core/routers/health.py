"""
C2Pro - Health Check Router

Provides endpoints for monitoring application health, essential for container
orchestrators like Kubernetes and uptime monitoring services.

Note: Health endpoints use get_raw_session (no tenant context) since they
are typically called by load balancers without authentication.
"""

import asyncio
from typing import Any

import structlog
from fastapi import APIRouter, HTTPException, status
from redis.exceptions import RedisError
from sqlalchemy import text

from src.core.cache import get_cache_service
from src.core.database import get_raw_session
from src.core.resilience import CircuitBreakerRegistry
from src.core.tasks.celery_app import celery_app
from src.core.tasks.queues import QUEUE_INGESTION, QUEUE_LEGACY

logger = structlog.get_logger()

# Critical services that affect readiness
CRITICAL_CIRCUIT_BREAKER_SERVICES = ["anthropic_llm", "openai_embeddings", "r2_storage"]

# ===========================================
# ROUTER SETUP
# ===========================================

router = APIRouter(
    prefix="/health",
    tags=["Health", "Public"],
)

# Timeout for dependency checks in seconds
HEALTH_CHECK_TIMEOUT = 2
# Ingestion is what the pilot cannot work without. The legacy ``document_parsing``
# name is still accepted so a worker on the previous image (or an operator-pinned
# CELERY_QUEUES) reports healthy while it drains.
DOCUMENT_PARSING_QUEUE = QUEUE_INGESTION
_ACCEPTED_DOCUMENT_QUEUES = (QUEUE_INGESTION, QUEUE_LEGACY)

# ===========================================
# LIVENESS PROBE
# ===========================================

@router.get(
    "/live",
    summary="Liveness Probe",
    description="Checks if the application process is running. This should not have external dependencies."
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
    description="Checks if the application is ready to accept traffic by verifying connections to dependencies."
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
            await asyncio.wait_for(
                db.execute(text("SELECT 1")),
                timeout=HEALTH_CHECK_TIMEOUT
            )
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
            is_redis_ok = await asyncio.wait_for(
                cache.ping(),
                timeout=HEALTH_CHECK_TIMEOUT
            )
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
    is_healthy = (
        db_status == "up"
        and redis_status in ["up", "in_memory_fallback", "not_configured"]
    )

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
    description="Detailed status of all circuit breakers for external services."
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
    description="Simple uptime check. Returns {status: ok} for basic monitoring."
)
async def generic_health_check() -> dict[str, str]:
    return {"status": "ok"}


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
        workers_consuming_queue = sorted(
            worker_name
            for worker_name, queues in queue_result.items()
            if any(queue.get("name") in _ACCEPTED_DOCUMENT_QUEUES for queue in queues)
        )
        consumed_names = {
            queue.get("name")
            for worker_name in workers_consuming_queue
            for queue in queue_result.get(worker_name, [])
        }
        reported_queue = next(
            (name for name in _ACCEPTED_DOCUMENT_QUEUES if name in consumed_names),
            DOCUMENT_PARSING_QUEUE,
        )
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

    result = {
        "status": "healthy" if workers_consuming_queue else "unhealthy",
        "queue": reported_queue,
        "workers_online": workers_online,
        "workers_consuming_queue": workers_consuming_queue,
    }

    if not workers_consuming_queue:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=result,
        )

    return result
