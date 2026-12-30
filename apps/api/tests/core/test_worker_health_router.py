"""TS-OPS-HLT-WRK-001

Regression tests for Celery worker health endpoint.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.core.routers import health as health_router_module


class _DummyInspect:
    def __init__(self, ping_result, queues_result) -> None:
        self._ping_result = ping_result
        self._queues_result = queues_result

    def ping(self):
        return self._ping_result

    def active_queues(self):
        return self._queues_result


class _DummyControl:
    def __init__(self, ping_result, queues_result) -> None:
        self._ping_result = ping_result
        self._queues_result = queues_result

    def inspect(self):
        return _DummyInspect(self._ping_result, self._queues_result)


def _stub_celery_app(ping_result, queues_result) -> SimpleNamespace:
    return SimpleNamespace(control=_DummyControl(ping_result, queues_result))


@pytest.mark.asyncio
async def test_worker_health_reports_healthy_worker_consuming_document_queue(client, monkeypatch) -> None:
    monkeypatch.setattr(
        health_router_module,
        "celery_app",
        _stub_celery_app(
            {"worker-main": {"ok": "pong"}, "worker-maint": {"ok": "pong"}},
            {
                "worker-main": [{"name": "document_ingestion"}, {"name": "document_analysis"}],
                "worker-maint": [{"name": "maintenance"}],
            },
        ),
    )

    response = await client.get("/api/v1/health/worker")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "healthy"
    assert payload["queue"] == "document_ingestion"
    assert payload["workers_online"] == ["worker-main", "worker-maint"]
    assert payload["workers_consuming_queue"] == ["worker-main", "worker-maint"]
    assert payload["missing_queues"] == []
    assert payload["reason"] is None


@pytest.mark.asyncio
async def test_worker_health_single_worker_covering_all_queues_is_healthy(client, monkeypatch) -> None:
    all_queues = [{"name": n} for n in ("document_ingestion", "document_analysis", "maintenance")]
    monkeypatch.setattr(
        health_router_module,
        "celery_app",
        _stub_celery_app({"w": {"ok": "pong"}}, {"w": all_queues + [{"name": "document_parsing"}]}),
    )
    assert (await client.get("/api/v1/health/worker")).status_code == 200


@pytest.mark.asyncio
async def test_worker_health_maintenance_missing_is_degraded(client, monkeypatch) -> None:
    monkeypatch.setattr(
        health_router_module,
        "celery_app",
        _stub_celery_app(
            {"w": {"ok": "pong"}},
            {"w": [{"name": "document_ingestion"}, {"name": "document_analysis"}]},
        ),
    )
    response = await client.get("/api/v1/health/worker")
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["status"] == "degraded"
    assert detail["missing_queues"] == ["maintenance"]
    assert "maintenance" in detail["reason"]


@pytest.mark.asyncio
async def test_worker_health_legacy_only_is_degraded_with_explicit_reason(client, monkeypatch) -> None:
    """A worker pinned to the pre-split queue name must not read as unhealthy."""
    monkeypatch.setattr(
        health_router_module,
        "celery_app",
        _stub_celery_app(
            {"worker-a": {"ok": "pong"}},
            {"worker-a": [{"name": "document_parsing"}]},
        ),
    )

    response = await client.get("/api/v1/health/worker")

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["status"] == "degraded"
    assert detail["reason"].startswith("legacy_queue_only")
    assert detail["missing_queues"] == [
        "document_ingestion",
        "document_analysis",
        "maintenance",
    ]


@pytest.mark.asyncio
async def test_worker_health_fails_when_no_worker_consumes_document_queue(client, monkeypatch) -> None:
    monkeypatch.setattr(
        health_router_module,
        "celery_app",
        _stub_celery_app(
            {"worker-a": {"ok": "pong"}},
            {"worker-a": [{"name": "celery"}]},
        ),
    )

    response = await client.get("/api/v1/health/worker")

    assert response.status_code == 503
    payload = response.json()["detail"]
    assert payload["status"] == "unhealthy"
    assert payload["reason"] == "no_worker_consuming_document_queues"
    assert payload["queue"] == "document_ingestion"
    assert payload["workers_online"] == ["worker-a"]
    assert payload["workers_consuming_queue"] == []
