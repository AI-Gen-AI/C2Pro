"""Punto 3 (a): la lectura del consentimiento comprueba el acceso al proyecto.

La derivación del estado ya está probada; esto cubre la regla de acceso que pide G5: un proyecto
que no está en el tenant del llamante responde 404, igual que el resto de rutas de proyecto, y el
mensaje no distingue "no existe" de "es de otro tenant".
"""

from __future__ import annotations

import importlib.util
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

_ROUTER = (
    Path(__file__).resolve().parents[4]
    / "src"
    / "projects"
    / "adapters"
    / "http"
    / "project_ai_authorization_router.py"
)
_spec = importlib.util.spec_from_file_location("project_ai_authorization_router", _ROUTER)
assert _spec is not None and _spec.loader is not None
router_module = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = router_module
_spec.loader.exec_module(router_module)


class _Result:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def first(self) -> tuple | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[tuple]:
        return list(self._rows)


class _Session:
    def __init__(
        self,
        *,
        project_exists: bool = True,
        owner_tenant=None,
        is_admin: bool = False,
        admins: int = 0,
        last: tuple | None = None,
        available: list[tuple] | None = None,
    ) -> None:
        self.project_exists = project_exists
        # When set, the project exists in the database but under this other tenant. The session
        # answers the tenant-scoped query with None, exactly as RLS does, and remembers that the
        # row is there: a test can then prove the endpoint still does not disclose it.
        self.owner_tenant = owner_tenant
        self.saw_foreign_project = False
        self.queries: list[tuple[str, dict]] = []
        self.is_admin = is_admin
        self.admins = admins
        self.last = last
        self.available = available or []

    async def scalar(self, statement, params=None):
        sql = str(statement)
        self.queries.append((sql, dict(params or {})))
        if "FROM public.projects" in sql:
            asked_tenant = str((params or {}).get("tenant"))
            if self.owner_tenant is not None:
                if asked_tenant == str(self.owner_tenant):
                    return 1
                # The row exists, but in another tenant: RLS would hide it, so we hide it too.
                self.saw_foreign_project = True
                return None
            return 1 if self.project_exists else None
        if "project_ai_admin_assignments" in sql and "count(*)" in sql:
            return self.admins
        if "project_ai_admin_assignments" in sql:
            return 1 if self.is_admin else None
        return None

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.queries.append((sql, dict(params or {})))
        if "project_ai_authorization_events" in sql:
            return _Result([self.last] if self.last is not None else [])
        return _Result(list(self.available))


def _session_factory(session: _Session):
    @asynccontextmanager
    async def _factory(_tenant):
        yield session

    return _factory


async def _call(session: _Session, *, project_id=None):
    router_module.get_session_with_tenant = _session_factory(session)
    user = SimpleNamespace(tenant_id=uuid4(), id=uuid4())
    return await router_module.read_project_ai_authorization(
        project_id or uuid4(), user
    )


@pytest.mark.asyncio
async def test_a_project_outside_the_callers_tenant_is_a_404() -> None:
    with pytest.raises(HTTPException) as raised:
        await _call(_Session(project_exists=False))

    assert raised.value.status_code == 404
    assert raised.value.detail == "project_ai_authorization_unavailable"


@pytest.mark.asyncio
async def test_a_project_that_exists_in_another_tenant_answers_the_same_404() -> None:
    """Dos estados distintos: no existe en ningún sitio, frente a existe pero en otro tenant.

    La sesión falsa sabe que la fila existe en otro tenant (`saw_foreign_project`) y la oculta,
    como haría RLS. Si el endpoint distinguiera los dos casos, esta prueba fallaría: compara el
    código y el detalle de las dos respuestas, que tienen que ser idénticos.
    """
    with pytest.raises(HTTPException) as missing:
        await _call(_Session(project_exists=False))

    foreign_session = _Session(project_exists=False, owner_tenant=uuid4())
    with pytest.raises(HTTPException) as foreign:
        await _call(foreign_session)

    assert foreign_session.saw_foreign_project is True
    assert (missing.value.status_code, missing.value.detail) == (
        foreign.value.status_code,
        foreign.value.detail,
    )
    # Y ninguna consulta salió sin el filtro de tenant del llamante.
    project_queries = [params for sql, params in foreign_session.queries if "FROM public.projects" in sql]
    assert project_queries and all("tenant" in params for params in project_queries)


@pytest.mark.asyncio
async def test_a_project_in_the_callers_tenant_returns_its_state() -> None:
    view = await _call(_Session(project_exists=True, is_admin=False, admins=0))

    assert view.effective == "never"
    assert view.caller_is_project_ai_admin is False
    assert view.assigned_admins == 0
    assert view.available_authorizations == []


@pytest.mark.asyncio
async def test_only_a_project_ai_admin_sees_the_evidence_locators() -> None:
    """Decision del orquestador (27/12, 19:21): el localizador de la evidencia y la referencia de la
    autorizacion solo los ve un administrador de IA del proyecto. El resto ve el estado, la decision
    y su fecha, pero ni referencia ni lista de autorizaciones."""
    from datetime import UTC, datetime

    reference = uuid4()
    last = ("grant", datetime(2026, 12, 27, 17, 0, tzinfo=UTC), reference)
    available = [
        (reference, "DPA-2026-014#3.2", datetime(2026, 12, 27, tzinfo=UTC), datetime(2027, 3, 31, tzinfo=UTC)),
    ]

    admin_view = await _call(
        _Session(project_exists=True, is_admin=True, admins=1, last=last, available=available)
    )
    member_view = await _call(
        _Session(project_exists=True, is_admin=False, admins=1, last=last, available=available)
    )

    assert admin_view.effective == "granted"
    assert admin_view.last_decision_authorization_ref == reference
    assert [item["evidence_locator"] for item in admin_view.available_authorizations] == [
        "DPA-2026-014#3.2"
    ]

    assert member_view.effective == "granted"
    assert member_view.last_decision_at == admin_view.last_decision_at
    assert member_view.last_decision_authorization_ref is None
    assert member_view.available_authorizations == []
    assert member_view.caller_is_project_ai_admin is False
