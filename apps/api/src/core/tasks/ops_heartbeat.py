"""Celery beat heartbeat, so a stopped scheduler stops being invisible.

``/health/worker`` answers for the workers, and the pilot watchdog can see an
API that does not answer. Nothing answered for beat: if the scheduler service
stopped, no periodic task ran and the system looked quiet instead of broken
(deadline re-evaluation, snapshot retention, the HITL reconcilers).

Beat stamps a key in the shared cache every minute and ``GET /health/scheduler``
reads its age.

Two things this module deliberately does not do, both learned the hard way:

* It does not use the shared cache singleton. ``run_async_db_task`` runs every
  task in its own ``asyncio.run`` and closes the loop afterwards, so a client
  created in one beat is bound to a dead loop by the next one. Each call builds
  its own client and closes it inside the same loop.
* It does not accept an in-memory fallback. ``CacheService`` keeps a local copy
  when Redis fails, so a write can succeed without anything reaching the shared
  cache; a stamp only this worker can see is not a heartbeat, and reporting one
  would hide exactly the outage the probe exists to catch. The write is read
  back, and anything short of Redis confirming the same bytes returns ``False``.
"""

from __future__ import annotations

import json
import socket
from datetime import UTC, datetime
from typing import Any

import redis.asyncio as redis
import structlog

from src.config import settings
from src.core.tasks.async_runtime import run_async_db_task
from src.core.tasks.celery_app import celery_app

logger = structlog.get_logger()

HEARTBEAT_CACHE_KEY = "ops:scheduler:heartbeat"
# Longer than the probe's tolerance, so a briefly unreachable Redis does not
# erase the last known beat.
HEARTBEAT_TTL_SECONDS = 3600


def build_heartbeat(*, moment: datetime | None = None, host: str | None = None) -> dict[str, str]:
    """Payload of one beat. Pure, so the shape is tested without Celery."""

    stamp = moment or datetime.now(UTC)
    return {"at": stamp.isoformat(), "host": host or socket.gethostname()}


def _redis_client(redis_url: str) -> redis.Redis[Any]:
    """A client owned by this task's event loop. Never the shared singleton."""

    return redis.from_url(
        redis_url,
        decode_responses=False,
        socket_connect_timeout=5,
        socket_timeout=5,
    )


def _serialise(payload: dict[str, str]) -> bytes:
    """Same encoding as ``CacheService.set_json``, so the probe can read it."""

    return json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


async def write_heartbeat(payload: dict[str, str] | None = None) -> bool:
    """Store the heartbeat in the shared cache. True only when Redis confirms it."""

    redis_url = getattr(settings, "redis_url", None)
    if not redis_url:
        logger.warning("scheduler_heartbeat_cache_unconfigured")
        return False

    value = _serialise(payload or build_heartbeat())
    try:
        client = _redis_client(redis_url)
    except Exception as exc:  # noqa: BLE001 - the probe must stay honest, never crash beat
        logger.warning("scheduler_heartbeat_cache_unavailable", error=str(exc))
        return False
    try:
        await client.set(HEARTBEAT_CACHE_KEY, value, ex=HEARTBEAT_TTL_SECONDS)
        stored = await client.get(HEARTBEAT_CACHE_KEY)
        return stored == value
    except Exception as exc:  # noqa: BLE001 - the probe must stay honest, never crash beat
        logger.warning("scheduler_heartbeat_cache_unavailable", error=str(exc))
        return False
    finally:
        # Two attempts, so a failing close still releases the pool.
        try:
            await client.close()
        except Exception:  # noqa: BLE001 - a failed close must not fail the beat
            logger.warning("scheduler_heartbeat_cache_close_failed")
        try:
            await client.connection_pool.disconnect()
        except Exception:  # noqa: BLE001 - same for the pool
            logger.warning("scheduler_heartbeat_cache_pool_disconnect_failed")


@celery_app.task(name="ops.heartbeat")
def scheduler_heartbeat() -> dict[str, Any]:
    """Beat entry: stamp the heartbeat. Never raises for a missing cache."""

    written = run_async_db_task(write_heartbeat())
    return {"status": "ok" if written else "skipped", "key": HEARTBEAT_CACHE_KEY}
