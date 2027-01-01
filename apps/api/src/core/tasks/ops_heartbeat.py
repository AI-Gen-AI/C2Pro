"""Celery beat heartbeat, so a stopped scheduler stops being invisible.

``/health/worker`` answers for the workers, and the pilot watchdog can see an
API that does not answer. Nothing answered for beat: if the scheduler service
stopped, no periodic task ran and the system looked quiet instead of broken
(deadline re-evaluation, snapshot retention, the HITL reconcilers).

Beat now stamps a key in the shared cache every minute and
``GET /health/scheduler`` reads its age. A no-op when the cache is not
configured: the probe then reports ``not_configured`` instead of inventing a
failure.
"""

from __future__ import annotations

import socket
from datetime import UTC, datetime
from typing import Any

from src.core.cache import get_cache_service
from src.core.tasks.async_runtime import run_async_db_task
from src.core.tasks.celery_app import celery_app

HEARTBEAT_CACHE_KEY = "ops:scheduler:heartbeat"
# Longer than the probe's tolerance, so a briefly unreachable Redis does not
# erase the last known beat.
HEARTBEAT_TTL_SECONDS = 3600


def build_heartbeat(*, moment: datetime | None = None, host: str | None = None) -> dict[str, str]:
    """Payload of one beat. Pure, so the shape is tested without Celery."""

    stamp = moment or datetime.now(UTC)
    return {"at": stamp.isoformat(), "host": host or socket.gethostname()}


async def write_heartbeat(payload: dict[str, str] | None = None) -> bool:
    """Store the heartbeat. Returns False when the cache is not configured."""

    cache = get_cache_service()
    if cache is None:
        return False
    await cache.set_json(HEARTBEAT_CACHE_KEY, payload or build_heartbeat(), HEARTBEAT_TTL_SECONDS)
    return True


@celery_app.task(name="ops.heartbeat")
def scheduler_heartbeat() -> dict[str, Any]:
    """Beat entry: stamp the heartbeat. Never raises for a missing cache."""

    written = run_async_db_task(write_heartbeat())
    return {"status": "ok" if written else "skipped", "key": HEARTBEAT_CACHE_KEY}
