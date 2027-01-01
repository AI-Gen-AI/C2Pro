"""The scheduler heartbeat: what beat stamps and what the probe reports.

``/health/worker`` covers the workers; this covers beat, which is the only way
to notice that the scheduler service stopped without a task ever running.
"""

from __future__ import annotations

import asyncio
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


class _FakePool:
    def __init__(self) -> None:
        self.disconnected = False

    async def disconnect(self) -> None:
        self.disconnected = True


class _FakeRedis:
    """Stands in for the loop-bound client the task builds for itself."""

    def __init__(self, *, fail_set: bool = False, drop_write: bool = False) -> None:
        self.store: dict[str, bytes] = {}
        self.fail_set = fail_set
        self.drop_write = drop_write
        self.closed = False
        self.connection_pool = _FakePool()

    async def set(self, key: str, value: bytes, ex: int | None = None) -> None:
        if self.fail_set:
            raise ConnectionError("redis unreachable")
        if not self.drop_write:
            self.store[key] = value

    async def get(self, key: str) -> bytes | None:
        return self.store.get(key)

    async def close(self) -> None:
        self.closed = True


def _install_client(monkeypatch, client: _FakeRedis) -> list[_FakeRedis]:
    built: list[_FakeRedis] = []

    def factory(url: str) -> _FakeRedis:
        built.append(client)
        return client

    monkeypatch.setattr(ops_heartbeat, "_redis_client", factory)
    return built


@pytest.mark.asyncio
async def test_write_heartbeat_stores_and_confirms_the_payload(monkeypatch) -> None:
    client = _FakeRedis()
    _install_client(monkeypatch, client)
    payload = {"at": "2027-01-01T09:00:00+00:00", "host": "scheduler-1"}

    assert await ops_heartbeat.write_heartbeat(payload) is True
    assert client.store[ops_heartbeat.HEARTBEAT_CACHE_KEY] == ops_heartbeat._serialise(payload)
    assert client.closed is True
    assert client.connection_pool.disconnected is True


def test_two_consecutive_beats_use_and_close_a_client_each(monkeypatch) -> None:
    """The real boundary: every task runs in its own asyncio.run loop."""

    clients = [_FakeRedis(), _FakeRedis()]
    built: list[_FakeRedis] = []

    def factory(url: str) -> _FakeRedis:
        client = clients[len(built)]
        built.append(client)
        return client

    monkeypatch.setattr(ops_heartbeat, "_redis_client", factory)

    assert asyncio.run(ops_heartbeat.write_heartbeat()) is True
    assert asyncio.run(ops_heartbeat.write_heartbeat()) is True
    assert built == clients
    assert all(client.closed for client in clients)


@pytest.mark.asyncio
async def test_write_heartbeat_reports_false_when_redis_rejects_the_write(monkeypatch) -> None:
    client = _FakeRedis(fail_set=True)
    _install_client(monkeypatch, client)

    assert await ops_heartbeat.write_heartbeat() is False
    assert client.closed is True


@pytest.mark.asyncio
async def test_write_heartbeat_reports_false_when_the_write_never_reaches_redis(monkeypatch) -> None:
    """No in-memory fallback: a stamp nobody else can read is not a heartbeat."""

    client = _FakeRedis(drop_write=True)
    _install_client(monkeypatch, client)

    assert await ops_heartbeat.write_heartbeat() is False


class _FailingPool:
    async def disconnect(self) -> None:
        raise ConnectionError("pool disconnect failed")


class _BadClose(_FakeRedis):
    async def close(self) -> None:
        raise ConnectionError("close failed")


@pytest.mark.asyncio
async def test_write_heartbeat_survives_a_failing_cleanup(monkeypatch) -> None:
    """A close or a disconnect that throws must not turn a real beat into a failure."""

    client = _BadClose()
    client.connection_pool = _FailingPool()
    _install_client(monkeypatch, client)

    assert await ops_heartbeat.write_heartbeat() is True


@pytest.mark.asyncio
async def test_write_heartbeat_reports_false_when_the_client_cannot_be_built(monkeypatch) -> None:
    def factory(url: str) -> _FakeRedis:
        raise ConnectionError("no client")

    monkeypatch.setattr(ops_heartbeat, "_redis_client", factory)

    assert await ops_heartbeat.write_heartbeat() is False


def test_redis_client_targets_the_configured_url(monkeypatch) -> None:
    seen: dict[str, Any] = {}

    def fake_from_url(url: str, **kwargs: Any) -> Any:
        seen["url"] = url
        seen["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(ops_heartbeat.redis, "from_url", fake_from_url)

    assert ops_heartbeat._redis_client("redis://cache:6379/0") is not None
    assert seen["url"] == "redis://cache:6379/0"
    assert seen["kwargs"]["socket_connect_timeout"] == 5
    assert seen["kwargs"]["decode_responses"] is False


@pytest.mark.asyncio
async def test_write_heartbeat_reports_false_without_a_redis_url(monkeypatch) -> None:
    class _NoRedis:
        redis_url = None

    monkeypatch.setattr(ops_heartbeat, "settings", _NoRedis())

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
