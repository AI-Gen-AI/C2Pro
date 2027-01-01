"""The ops telemetry endpoint the pilot watchdog reads.

It is an operator surface behind a shared secret: hidden when no token is
configured, refused with a wrong token, and aggregate-only when it answers.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest

from src.core.observability import request_telemetry
from src.core.routers import health as health_router_module


@pytest.fixture(autouse=True)
def _clean_window() -> Iterator[None]:
    request_telemetry.get_http_telemetry().reset()
    yield
    request_telemetry.get_http_telemetry().reset()


@pytest.mark.asyncio
async def test_telemetry_is_hidden_when_no_token_is_configured(client, monkeypatch) -> None:
    monkeypatch.setattr(health_router_module, "settings", SimpleNamespace(ops_telemetry_token=None))

    response = await client.get("/api/v1/health/telemetry")

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_telemetry_refuses_a_wrong_token(client, monkeypatch) -> None:
    monkeypatch.setattr(
        health_router_module, "settings", SimpleNamespace(ops_telemetry_token="s3cret")
    )

    response = await client.get(
        "/api/v1/health/telemetry", headers={"X-Ops-Token": "not-the-token"}
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_telemetry_returns_the_window_for_the_configured_token(client, monkeypatch) -> None:
    monkeypatch.setattr(
        health_router_module, "settings", SimpleNamespace(ops_telemetry_token="s3cret")
    )
    request_telemetry.record_http_request(
        method="GET", path="/api/v1/projects", status_code=503, duration_ms=1500
    )

    response = await client.get("/api/v1/health/telemetry", headers={"X-Ops-Token": "s3cret"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["requests"] >= 1
    assert payload["errors_5xx"] >= 1
    assert payload["error_routes"][0]["route"] == "GET /api/v1/projects"
    assert "commit" in payload
