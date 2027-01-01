"""The scheduler heartbeat: what beat stamps and what the probe reports.

``/health/worker`` covers the workers; this covers beat, which is the only way
to notice that the scheduler service stopped without a task ever running.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from src.core.routers import health as health_router_module
from src.core.tasks import ops_heartbeat


class _FakeCache:
    def __init__(self, stored: Any = None) -> None:
        self.stored = stored
        self.written: list[tuple[str, Any, int | None]] = []

    async def get_json(self, key: str) -> Any:
        return self.stored

    async def set_json(self, key: str, value: Any, ttl_seconds: int | None) -> None:
        self.written.append((key, value, ttl_seconds))
        self.stored = value


def test_build_heartbeat_carries_timestamp_and_host() -> None:
    moment = datetime(2027, 1, 1, 9, 0, tzinfo=UTC)

    payload = ops_heartbeat.build_heartbeat(moment=moment, host="scheduler-1")

    assert payload == {"at": moment.isoformat(), "host": "scheduler-1"}


@pytest.mark.asyncio
async def test_write_heartbeat_stores_the_payload_with_a_ttl(monkeypatch) -> None:
    cache = _FakeCache()
    monkeypatch.setattr(ops_heartbeat, "get_cache_service", lambda: cache)
    payload = {"at": "2027-01-01T09:00:00+00:00", "host": "scheduler-1"}

    assert await ops_heartbeat.write_heartbeat(payload) is True
    assert cache.written == [
        (ops_heartbeat.HEARTBEAT_CACHE_KEY, payload, ops_heartbeat.HEARTBEAT_TTL_SECONDS)
    ]


@pytest.mark.asyncio
async def test_write_heartbeat_initialises_the_cache_this_process_never_set_up(monkeypatch) -> None:
    """Beat and the workers never run the API lifespan, so they must initialise it.

    This is the pilot symptom: ``get_cache_service()`` answered ``None`` in the
    worker, every beat returned ``skipped`` and ``/health/scheduler`` reported a
    scheduler that had stopped. The cache is not simulated here: what is pinned
    is that the task asks for the initialisation itself instead of giving up.
    """

    cache = _FakeCache()
    initialised: list[int] = []

    async def _init() -> Any:
        initialised.append(1)
        return cache

    monkeypatch.setattr(ops_heartbeat, "get_cache_service", lambda: None)
    monkeypatch.setattr(ops_heartbeat, "init_cache", _init)

    assert await ops_heartbeat.write_heartbeat({"at": "x", "host": "h"}) is True
    assert initialised == [1]
    assert cache.written == [
        (ops_heartbeat.HEARTBEAT_CACHE_KEY, {"at": "x", "host": "h"}, ops_heartbeat.HEARTBEAT_TTL_SECONDS)
    ]


@pytest.mark.asyncio
async def test_write_heartbeat_does_not_reinitialise_an_existing_cache(monkeypatch) -> None:
    cache = _FakeCache()

    async def _init() -> Any:
        raise AssertionError("the cache was already initialised")

    monkeypatch.setattr(ops_heartbeat, "get_cache_service", lambda: cache)
    monkeypatch.setattr(ops_heartbeat, "init_cache", _init)

    assert await ops_heartbeat.write_heartbeat({"at": "x", "host": "h"}) is True


@pytest.mark.asyncio
async def test_write_heartbeat_is_a_no_op_when_the_cache_cannot_be_initialised(monkeypatch) -> None:
    async def _init() -> Any:
        raise ConnectionError("redis unreachable")

    monkeypatch.setattr(ops_heartbeat, "get_cache_service", lambda: None)
    monkeypatch.setattr(ops_heartbeat, "init_cache", _init)

    assert await ops_heartbeat.write_heartbeat() is False


@pytest.mark.asyncio
async def test_scheduler_probe_reports_healthy_for_a_fresh_beat(client, monkeypatch) -> None:
    fresh = {"at": datetime.now(UTC).isoformat(), "host": "scheduler-1"}
    monkeypatch.setattr(health_router_module, "get_cache_service", lambda: _FakeCache(fresh))

    response = await client.get("/api/v1/health/scheduler")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "healthy"
    assert payload["reason"] is None
    assert payload["heartbeat_age_seconds"] is not None


@pytest.mark.asyncio
async def test_scheduler_probe_flags_a_stale_beat(client, monkeypatch) -> None:
    old = {"at": (datetime.now(UTC) - timedelta(minutes=30)).isoformat()}
    monkeypatch.setattr(health_router_module, "get_cache_service", lambda: _FakeCache(old))

    response = await client.get("/api/v1/health/scheduler")

    assert response.status_code == 503
    assert response.json()["detail"]["status"] == "stale"
    assert response.json()["detail"]["reason"] == "scheduler_heartbeat_stale"


@pytest.mark.asyncio
async def test_scheduler_probe_flags_an_unreadable_beat(client, monkeypatch) -> None:
    broken = {"at": "no-es-una-fecha"}
    monkeypatch.setattr(health_router_module, "get_cache_service", lambda: _FakeCache(broken))

    response = await client.get("/api/v1/health/scheduler")

    assert response.status_code == 503
    assert response.json()["detail"]["status"] == "unverifiable"
    assert response.json()["detail"]["reason"] == "scheduler_heartbeat_unreadable"


@pytest.mark.asyncio
async def test_scheduler_probe_flags_a_missing_beat(client, monkeypatch) -> None:
    monkeypatch.setattr(health_router_module, "get_cache_service", lambda: _FakeCache(None))

    response = await client.get("/api/v1/health/scheduler")

    assert response.status_code == 503
    assert response.json()["detail"]["reason"] == "no_scheduler_heartbeat"


@pytest.mark.asyncio
async def test_scheduler_probe_reports_not_configured_without_cache(client, monkeypatch) -> None:
    monkeypatch.setattr(health_router_module, "get_cache_service", lambda: None)

    response = await client.get("/api/v1/health/scheduler")

    assert response.status_code == 200
    assert response.json()["status"] == "not_configured"
