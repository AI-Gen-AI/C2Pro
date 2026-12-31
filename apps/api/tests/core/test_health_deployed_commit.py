"""El commit desplegado se publica en ``/health``.

Sirve para acreditar desde fuera qué build está respondiendo, sin acceso a la
plataforma: ``/health`` es ruta pública y ya la consulta el healthcheck.
"""

from __future__ import annotations

import pytest

from src.core.routers import health as health_router_module

_COMMIT_VARS = (
    "RAILWAY_GIT_COMMIT_SHA",
    "GIT_COMMIT_SHA",
    "SOURCE_VERSION",
    "COMMIT_SHA",
)


def _clear_commit_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _COMMIT_VARS:
        monkeypatch.delenv(name, raising=False)


def test_deployed_commit_reads_the_railway_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_commit_vars(monkeypatch)
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "8a8d5c5a1b2c3d4e5f60718293a4b5c6d7e8f901")
    assert (
        health_router_module.deployed_commit()
        == "8a8d5c5a1b2c3d4e5f60718293a4b5c6d7e8f901"
    )


def test_deployed_commit_falls_back_to_other_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_commit_vars(monkeypatch)
    monkeypatch.setenv("SOURCE_VERSION", "def456")
    assert health_router_module.deployed_commit() == "def456"


def test_deployed_commit_ignores_blank_values(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_commit_vars(monkeypatch)
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "   ")
    monkeypatch.setenv("GIT_COMMIT_SHA", "abc123")
    assert health_router_module.deployed_commit() == "abc123"


def test_deployed_commit_says_unknown_when_nothing_is_published(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_commit_vars(monkeypatch)
    assert health_router_module.deployed_commit() == health_router_module.DEPLOY_COMMIT_UNKNOWN


def test_deployed_commit_takes_an_explicit_environment() -> None:
    assert health_router_module.deployed_commit({"GIT_COMMIT_SHA": "feedface"}) == "feedface"
    assert health_router_module.deployed_commit({}) == health_router_module.DEPLOY_COMMIT_UNKNOWN


@pytest.mark.asyncio
async def test_generic_health_publishes_the_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_commit_vars(monkeypatch)
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "abc123")

    body = await health_router_module.generic_health_check()

    # El contrato del health declara valores de texto: el commit viaja como cadena y no
    # añade ninguna clave nula.
    assert body == {"status": "ok", "commit": "abc123"}
    assert all(isinstance(value, str) for value in body.values())


@pytest.mark.asyncio
async def test_generic_health_stays_green_without_a_published_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_commit_vars(monkeypatch)

    body = await health_router_module.generic_health_check()

    assert body == {"status": "ok", "commit": "unknown"}
