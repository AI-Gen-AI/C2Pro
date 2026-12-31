"""A3: escribir en la RACI exige ser editor del proyecto; un lector recibe 403.

La comprobación se prueba en dos niveles: la función de autorización en
aislamiento y el endpoint completo con la sesión simulada, para que quede
demostrado que el 403 sale por HTTP, que el editor sigue escribiendo y que las
lecturas legítimas no cambian.
"""

from dataclasses import dataclass
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User, UserRole
from src.core.database import get_session
from src.core.security import get_current_tenant_id, get_current_user_id_with_bearer
from src.stakeholders.adapters.http import raci_router as raci_routes
from src.stakeholders.adapters.http.raci_router import require_raci_editor
from src.stakeholders.application.dtos import (
    RaciAssignmentUpsertResponse,
    RaciMatrixViewResponse,
)


def _user(role: UserRole, *, active: bool = True) -> User:
    return User(id=uuid4(), tenant_id=uuid4(), is_active=active, role=role)


def _check(user: User, tenant_id: UUID | None = None) -> None:
    require_raci_editor(tenant_id if tenant_id is not None else user.tenant_id, user)


# ---------------------------------------------------------------------------
# La comprobación, en aislamiento
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", [UserRole.VIEWER, UserRole.API])
def test_un_lector_no_puede_escribir_en_la_raci(role):
    with pytest.raises(HTTPException) as error:
        _check(_user(role))
    assert error.value.status_code == 403


def test_un_usuario_inactivo_tampoco_aunque_su_rol_sea_editor():
    with pytest.raises(HTTPException) as error:
        _check(_user(UserRole.USER, active=False))
    assert error.value.status_code == 403


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.USER])
def test_un_editor_pasa(role):
    _check(_user(role))


def test_un_usuario_de_otro_tenant_no_escribe():
    user = _user(UserRole.USER)
    with pytest.raises(HTTPException) as error:
        _check(user, uuid4())
    assert error.value.status_code == 403


def test_el_endpoint_de_escritura_declara_la_comprobacion():
    # La comprobación tiene que estar cableada en la ruta, no sólo existir.
    writes = [
        route
        for route in raci_routes.router.routes
        if getattr(route, "path", "") == "/assignments"
    ]
    assert writes, "no se encontró la ruta de asignaciones"
    assert any(
        dependency.dependency is require_raci_editor for dependency in writes[0].dependencies
    )


# ---------------------------------------------------------------------------
# El endpoint completo, sin base de datos
# ---------------------------------------------------------------------------


@dataclass
class RaciAPI:
    app: FastAPI
    client: AsyncClient
    upsert: AsyncMock
    matrix: AsyncMock
    global_matrix: AsyncMock
    user: User
    tenant_id: UUID
    project_id: UUID

    async def write(self):
        return await self.client.put(
            "/api/v1/assignments",
            json={
                "task_id": str(uuid4()),
                "stakeholder_id": str(uuid4()),
                "role": "RESPONSIBLE",
            },
        )


@pytest_asyncio.fixture
async def raci_api():
    tenant_id, project_id = uuid4(), uuid4()
    user = User(id=uuid4(), tenant_id=tenant_id, is_active=True, role=UserRole.USER)
    upsert = AsyncMock()
    upsert.execute.return_value = RaciAssignmentUpsertResponse(
        task_id=uuid4(), stakeholder_id=uuid4(), role="RESPONSIBLE"
    )
    matrix = AsyncMock()
    matrix.execute.return_value = RaciMatrixViewResponse()
    global_matrix = AsyncMock()
    global_matrix.execute.return_value = RaciMatrixViewResponse()

    app = FastAPI()
    app.include_router(raci_routes.router, prefix="/api/v1")
    app.dependency_overrides.update(
        {
            get_session: lambda: object(),
            get_current_tenant_id: lambda: tenant_id,
            get_current_user_id_with_bearer: lambda: user.id,
            get_current_user: lambda: user,
            raci_routes.get_upsert_use_case: lambda: upsert,
            raci_routes.get_matrix_use_case: lambda: matrix,
            raci_routes.get_global_matrix_use_case: lambda: global_matrix,
        }
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield RaciAPI(
            app=app,
            client=client,
            upsert=upsert,
            matrix=matrix,
            global_matrix=global_matrix,
            user=user,
            tenant_id=tenant_id,
            project_id=project_id,
        )


@pytest.mark.parametrize("role", [UserRole.VIEWER, UserRole.API])
async def test_por_http_un_lector_recibe_403_y_no_se_escribe_nada(raci_api, role):
    raci_api.user.role = role
    response = await raci_api.write()
    assert response.status_code == 403
    raci_api.upsert.execute.assert_not_awaited()


async def test_por_http_un_usuario_inactivo_recibe_403(raci_api):
    raci_api.user.is_active = False
    response = await raci_api.write()
    assert response.status_code == 403
    raci_api.upsert.execute.assert_not_awaited()


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.USER])
async def test_por_http_un_editor_escribe(raci_api, role):
    raci_api.user.role = role
    response = await raci_api.write()
    assert response.status_code == 200
    raci_api.upsert.execute.assert_awaited_once()
    arguments = raci_api.upsert.execute.await_args.kwargs
    assert arguments["tenant_id"] == raci_api.tenant_id
    assert arguments["user_id"] == raci_api.user.id


async def test_por_http_sin_credenciales_no_se_escribe(raci_api):
    # Sin token, la autenticación corta antes de la autorización: 401/403, nunca 2xx.
    raci_api.app.dependency_overrides.pop(get_current_user)
    response = await raci_api.write()
    assert response.status_code in (401, 403)
    raci_api.upsert.execute.assert_not_awaited()


async def test_por_http_un_usuario_de_otro_tenant_no_escribe(raci_api):
    raci_api.app.dependency_overrides[get_current_tenant_id] = lambda: uuid4()
    response = await raci_api.write()
    assert response.status_code == 403
    raci_api.upsert.execute.assert_not_awaited()


async def test_por_http_las_lecturas_siguen_abiertas_a_un_lector(raci_api):
    raci_api.user.role = UserRole.VIEWER
    project = await raci_api.client.get(f"/api/v1/projects/{raci_api.project_id}/raci")
    every = await raci_api.client.get("/api/v1/raci")
    assert (project.status_code, every.status_code) == (200, 200)
    raci_api.matrix.execute.assert_awaited_once()
    raci_api.global_matrix.execute.assert_awaited_once()
