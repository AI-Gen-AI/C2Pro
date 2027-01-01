"""Refuerzo de autorización en las escrituras de stakeholders.

Editar stakeholders es editar el proyecto: un lector recibe 403 y el editor
sigue escribiendo. Se prueba la función en aislamiento y el endpoint completo
con la sesión simulada, sin base de datos.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import jwt
import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException, Request
from httpx import ASGITransport, AsyncClient

from src.config import settings
from src.core.auth.dependencies import get_current_user
from src.core.auth.models import Tenant, User, UserRole
from src.core.database import get_session
from src.core.security import get_current_tenant_id, get_current_user_id_with_bearer
from src.stakeholders.adapters.http import approvals_router as approvals_routes
from src.stakeholders.adapters.http import router as stakeholders_routes
from src.stakeholders.adapters.http.router import require_stakeholder_editor
from src.stakeholders.application.create_stakeholder_use_case import CreateStakeholderUseCase
from src.stakeholders.application.delete_stakeholder_use_case import DeleteStakeholderUseCase
from src.stakeholders.application.dtos import StakeholderCreateRequest
from src.stakeholders.domain.models import InterestLevel, PowerLevel, Stakeholder


def _user(role: UserRole, *, active: bool = True) -> User:
    return User(id=uuid4(), tenant_id=uuid4(), is_active=active, role=role)


def _check(user: User, tenant_id: UUID | None = None) -> None:
    require_stakeholder_editor(tenant_id if tenant_id is not None else user.tenant_id, user)


def _stakeholder(project_id: UUID, tenant_id: UUID) -> Stakeholder:
    now = datetime.now(UTC)
    return Stakeholder(
        id=uuid4(),
        project_id=project_id,
        tenant_id=tenant_id,
        power_level=PowerLevel.LOW,
        interest_level=InterestLevel.LOW,
        approval_status="approved",
        created_at=now,
        updated_at=now,
        name="Ana Pérez",
    )


# ---------------------------------------------------------------------------
# La comprobación, en aislamiento
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", [UserRole.VIEWER, UserRole.API])
def test_un_lector_no_puede_escribir_stakeholders(role):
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


def test_las_tres_escrituras_declaran_la_comprobacion():
    # La comprobación tiene que estar cableada en cada ruta de escritura.
    writes = [
        route
        for route in stakeholders_routes.router.routes
        if getattr(route, "path", "").endswith("/projects/{project_id}")
        and "POST" in getattr(route, "methods", set())
        or getattr(route, "path", "") == "/stakeholders/{stakeholder_id}"
        and {"PATCH", "DELETE"} & getattr(route, "methods", set())
    ]
    assert len(writes) == 3, [route.path for route in writes]
    for route in writes:
        assert any(
            dependency.dependency is require_stakeholder_editor
            for dependency in route.dependencies
        ), route.path


# ---------------------------------------------------------------------------
# Los endpoints completos, sin base de datos
# ---------------------------------------------------------------------------


@dataclass
class StakeholdersAPI:
    app: FastAPI
    client: AsyncClient
    create: AsyncMock
    update: AsyncMock
    delete: AsyncMock
    list_stakeholders: AsyncMock
    user: User
    tenant_id: UUID
    project_id: UUID
    stakeholder_id: UUID

    async def write_create(self):
        return await self.client.post(
            f"/api/v1/stakeholders/projects/{self.project_id}", json={"name": "Ana Pérez"}
        )

    async def write_update(self):
        return await self.client.patch(
            f"/api/v1/stakeholders/{self.stakeholder_id}", json={"role": "Jefa de obra"}
        )

    async def write_delete(self):
        return await self.client.delete(f"/api/v1/stakeholders/{self.stakeholder_id}")

    async def read(self):
        return await self.client.get(f"/api/v1/stakeholders/projects/{self.project_id}")


@pytest_asyncio.fixture
async def stakeholders_api():
    tenant_id, project_id = uuid4(), uuid4()
    stakeholder = _stakeholder(project_id, tenant_id)
    user = User(id=uuid4(), tenant_id=tenant_id, is_active=True, role=UserRole.USER)

    create = AsyncMock()
    create.execute.return_value = stakeholder
    update = AsyncMock()
    update.execute.return_value = stakeholder
    delete = AsyncMock()
    delete.execute.return_value = None
    list_stakeholders = AsyncMock()
    list_stakeholders.execute.return_value = ([stakeholder], 1)

    app = FastAPI()
    app.include_router(stakeholders_routes.router, prefix="/api/v1")
    app.dependency_overrides.update(
        {
            get_session: lambda: object(),
            get_current_tenant_id: lambda: tenant_id,
            get_current_user_id_with_bearer: lambda: user.id,
            get_current_user: lambda: user,
            stakeholders_routes.get_create_use_case: lambda: create,
            stakeholders_routes.get_update_use_case: lambda: update,
            stakeholders_routes.get_delete_use_case: lambda: delete,
            stakeholders_routes.get_list_use_case: lambda: list_stakeholders,
        }
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield StakeholdersAPI(
            app=app,
            client=client,
            create=create,
            update=update,
            delete=delete,
            list_stakeholders=list_stakeholders,
            user=user,
            tenant_id=tenant_id,
            project_id=project_id,
            stakeholder_id=stakeholder.id,
        )


@pytest.mark.parametrize("role", [UserRole.VIEWER, UserRole.API])
async def test_por_http_un_lector_no_escribe_y_recibe_403(stakeholders_api, role):
    stakeholders_api.user.role = role
    created = await stakeholders_api.write_create()
    updated = await stakeholders_api.write_update()
    deleted = await stakeholders_api.write_delete()
    assert (created.status_code, updated.status_code, deleted.status_code) == (403, 403, 403)
    stakeholders_api.create.execute.assert_not_awaited()
    stakeholders_api.update.execute.assert_not_awaited()
    stakeholders_api.delete.execute.assert_not_awaited()


async def test_por_http_un_usuario_inactivo_recibe_403(stakeholders_api):
    stakeholders_api.user.is_active = False
    assert (await stakeholders_api.write_create()).status_code == 403
    assert (await stakeholders_api.write_delete()).status_code == 403
    stakeholders_api.create.execute.assert_not_awaited()
    stakeholders_api.delete.execute.assert_not_awaited()


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.USER])
async def test_por_http_un_editor_escribe(stakeholders_api, role):
    stakeholders_api.user.role = role
    created = await stakeholders_api.write_create()
    updated = await stakeholders_api.write_update()
    deleted = await stakeholders_api.write_delete()
    assert (created.status_code, updated.status_code, deleted.status_code) == (201, 200, 204)
    arguments = stakeholders_api.create.execute.await_args.kwargs
    assert arguments["tenant_id"] == stakeholders_api.tenant_id
    assert arguments["user_id"] == stakeholders_api.user.id
    stakeholders_api.delete.execute.assert_awaited_once()


async def test_por_http_sin_credenciales_no_se_escribe(stakeholders_api):
    # Sin token, la autenticación corta antes de la autorización: 401/403, nunca 2xx.
    stakeholders_api.app.dependency_overrides.pop(get_current_user)
    assert (await stakeholders_api.write_create()).status_code in (401, 403)
    assert (await stakeholders_api.write_delete()).status_code in (401, 403)
    stakeholders_api.create.execute.assert_not_awaited()
    stakeholders_api.delete.execute.assert_not_awaited()


async def test_por_http_un_usuario_de_otro_tenant_no_escribe(stakeholders_api):
    stakeholders_api.app.dependency_overrides[get_current_tenant_id] = lambda: uuid4()
    assert (await stakeholders_api.write_create()).status_code == 403
    assert (await stakeholders_api.write_update()).status_code == 403
    stakeholders_api.create.execute.assert_not_awaited()
    stakeholders_api.update.execute.assert_not_awaited()


async def test_por_http_un_lector_sigue_leyendo(stakeholders_api):
    stakeholders_api.user.role = UserRole.VIEWER
    response = await stakeholders_api.read()
    assert response.status_code == 200
    stakeholders_api.list_stakeholders.execute.assert_awaited_once()


# ---------------------------------------------------------------------------
# La revisión de un stakeholder también es escritura
# ---------------------------------------------------------------------------


async def test_por_http_un_lector_no_aprueba_ni_corrige_stakeholders():
    tenant_id = uuid4()
    user = User(id=uuid4(), tenant_id=tenant_id, is_active=True, role=UserRole.VIEWER)
    review = AsyncMock()

    app = FastAPI()
    app.include_router(approvals_routes.router, prefix="/api/v1")
    app.dependency_overrides.update(
        {
            get_session: lambda: object(),
            get_current_tenant_id: lambda: tenant_id,
            get_current_user_id_with_bearer: lambda: user.id,
            get_current_user: lambda: user,
            approvals_routes.get_review_use_case: lambda: review,
        }
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.patch(
            f"/api/v1/approvals/stakeholders/{uuid4()}",
            json={"status": "APPROVED", "correction_data": {"name": "Otro nombre"}},
        )

    assert response.status_code == 403
    review.execute.assert_not_awaited()


# ---------------------------------------------------------------------------
# Recurso ajeno o inexistente: 404, nunca 500 ni un 204 que no borra
# ---------------------------------------------------------------------------


async def test_por_http_editar_algo_inexistente_da_404(stakeholders_api):
    stakeholders_api.update.execute.side_effect = ValueError("stakeholder_not_found")
    assert (await stakeholders_api.write_update()).status_code == 404


async def test_por_http_borrar_algo_inexistente_da_404(stakeholders_api):
    stakeholders_api.delete.execute.side_effect = ValueError("stakeholder_not_found")
    assert (await stakeholders_api.write_delete()).status_code == 404


async def test_por_http_crear_en_un_proyecto_ajeno_da_404(stakeholders_api):
    stakeholders_api.create.execute.side_effect = ValueError("project_not_found")
    assert (await stakeholders_api.write_create()).status_code == 404


class _StakeholderRepository:
    """Repositorio mínimo: lo justo para probar los casos de uso sin base de datos."""

    def __init__(self, *, existing=None, add_error: Exception | None = None) -> None:
        self.existing = existing
        self.add_error = add_error
        self.deleted = False
        self.committed = False
        self.added = None

    async def get_by_id(self, stakeholder_id, tenant_id):
        return self.existing

    async def delete(self, stakeholder_id, tenant_id):
        self.deleted = True

    async def commit(self):
        self.committed = True

    async def add(self, stakeholder, tenant_id):
        if self.add_error is not None:
            raise self.add_error
        self.added = stakeholder

    async def refresh(self, stakeholder):
        return None


async def test_borrar_inexistente_avisa_y_no_borra_nada():
    repository = _StakeholderRepository(existing=None)
    use_case = DeleteStakeholderUseCase(repository=repository)

    with pytest.raises(ValueError, match="stakeholder_not_found"):
        await use_case.execute(stakeholder_id=uuid4(), tenant_id=uuid4())

    assert repository.deleted is False
    assert repository.committed is False


async def test_crear_en_proyecto_ajeno_es_proyecto_inexistente():
    repository = _StakeholderRepository(add_error=PermissionError("outside tenant"))
    use_case = CreateStakeholderUseCase(
        repository=repository, document_repository=object()
    )

    with pytest.raises(ValueError, match="project_not_found"):
        await use_case.execute(
            project_id=uuid4(),
            user_id=uuid4(),
            payload=StakeholderCreateRequest(name="Ana Pérez"),
            tenant_id=uuid4(),
        )

    assert repository.added is None


async def test_borrar_lo_que_existe_borra_y_confirma():
    repository = _StakeholderRepository(existing=_stakeholder(uuid4(), uuid4()))
    use_case = DeleteStakeholderUseCase(repository=repository)

    await use_case.execute(stakeholder_id=repository.existing.id, tenant_id=uuid4())

    assert repository.deleted is True
    assert repository.committed is True


async def test_por_http_una_clausula_inexistente_es_un_400_no_un_500(stakeholders_api):
    stakeholders_api.create.execute.side_effect = ValueError("source_clause_id_not_found")
    assert (await stakeholders_api.write_create()).status_code == 400
    stakeholders_api.update.execute.side_effect = ValueError("source_clause_id_not_found")
    assert (await stakeholders_api.write_update()).status_code == 400


# ---------------------------------------------------------------------------
# Composición real: token de verdad, autenticación de verdad
# ---------------------------------------------------------------------------


class _Result:
    def __init__(self, value) -> None:
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _Session:
    """Sesión simulada: sólo responde las dos consultas de get_current_user."""

    def __init__(self, results) -> None:
        self._results = list(results)

    async def execute(self, *_args, **_kwargs):
        return _Result(self._results.pop(0))


def _mint_token(user: User) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user.id),
        "tenant_id": str(user.tenant_id),
        "email": "prueba@c2pro.test",
        "role": user.role.value,
        "type": "access",
        "iat": now,
        "exp": now + timedelta(minutes=30),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def _tenant_from_token(request: Request) -> UUID:
    return UUID(_claims(request.headers.get("authorization"))["tenant_id"])


def _user_from_token(request: Request) -> UUID:
    return UUID(_claims(request.headers.get("authorization"))["sub"])


def _claims(authorization: str | None) -> dict:
    """Las claims salen del token, como en el middleware real."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Not authenticated")
    return jwt.decode(
        authorization[7:], settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
    )


@dataclass
class RealAuthAPI:
    client: AsyncClient
    create: AsyncMock
    update: AsyncMock
    delete: AsyncMock
    list_stakeholders: AsyncMock
    tenant_id: UUID
    project_id: UUID
    stakeholder_id: UUID
    current: dict[str, User | None]

    def sign_in(self, user: User | None) -> None:
        """Fija la cuenta que la sesión simulada devuelve para este token."""
        self.current["user"] = user

    def headers(self, user: User | None) -> dict[str, str]:
        return {"Authorization": f"Bearer {_mint_token(user)}"} if user else {}

    async def write_create(self, user: User | None):
        return await self.client.post(
            f"/api/v1/stakeholders/projects/{self.project_id}",
            json={"name": "Ana Pérez"},
            headers=self.headers(user),
        )

    async def write_update(self, user: User | None):
        return await self.client.patch(
            f"/api/v1/stakeholders/{self.stakeholder_id}",
            json={"role": "Jefa de obra"},
            headers=self.headers(user),
        )

    async def write_delete(self, user: User | None):
        return await self.client.delete(
            f"/api/v1/stakeholders/{self.stakeholder_id}", headers=self.headers(user)
        )

    async def read(self, user: User | None):
        return await self.client.get(
            f"/api/v1/stakeholders/projects/{self.project_id}", headers=self.headers(user)
        )


@pytest_asyncio.fixture
async def real_auth_api(monkeypatch):
    tenant_id, project_id = uuid4(), uuid4()
    stakeholder = _stakeholder(project_id, tenant_id)
    tenant = Tenant(
        id=tenant_id, name="Tenant de prueba", slug="tenant-prueba", is_active=True
    )
    current: dict[str, User | None] = {"user": None}

    create = AsyncMock()
    create.execute.return_value = stakeholder
    update = AsyncMock()
    update.execute.return_value = stakeholder
    delete = AsyncMock()
    delete.execute.return_value = None
    list_stakeholders = AsyncMock()
    list_stakeholders.execute.return_value = ([stakeholder], 1)

    # Doble sólo de infraestructura (Redis), nunca del control examinado.
    async def _not_revoked(_token: str) -> bool:
        return False

    monkeypatch.setattr("src.core.auth.dependencies.is_token_revoked_async", _not_revoked)

    def _session():
        # Las dos consultas reales de get_current_user: tenant y usuario.
        return _Session([tenant, current["user"]])

    app = FastAPI()
    app.include_router(stakeholders_routes.router, prefix="/api/v1")
    app.dependency_overrides.update(
        {
            # Contexto de la petición: sale del mismo token, como el middleware real.
            get_current_tenant_id: _tenant_from_token,
            get_current_user_id_with_bearer: _user_from_token,
            get_session: _session,
            stakeholders_routes.get_create_use_case: lambda: create,
            stakeholders_routes.get_update_use_case: lambda: update,
            stakeholders_routes.get_delete_use_case: lambda: delete,
            stakeholders_routes.get_list_use_case: lambda: list_stakeholders,
        }
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield RealAuthAPI(
            client=client,
            create=create,
            update=update,
            delete=delete,
            list_stakeholders=list_stakeholders,
            tenant_id=tenant_id,
            project_id=project_id,
            stakeholder_id=stakeholder.id,
            current=current,
        )


def _account(tenant_id: UUID, role: UserRole, *, active: bool = True) -> User:
    return User(id=uuid4(), tenant_id=tenant_id, is_active=active, role=role)


@pytest.mark.parametrize("role", [UserRole.VIEWER, UserRole.API])
async def test_composicion_real_un_lector_recibe_403(real_auth_api, role):
    user = _account(real_auth_api.tenant_id, role)
    real_auth_api.sign_in(user)

    assert (await real_auth_api.write_create(user)).status_code == 403
    assert (await real_auth_api.write_update(user)).status_code == 403
    assert (await real_auth_api.write_delete(user)).status_code == 403
    real_auth_api.create.execute.assert_not_awaited()
    real_auth_api.update.execute.assert_not_awaited()
    real_auth_api.delete.execute.assert_not_awaited()


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.USER])
async def test_composicion_real_un_editor_escribe(real_auth_api, role):
    user = _account(real_auth_api.tenant_id, role)
    real_auth_api.sign_in(user)

    assert (await real_auth_api.write_create(user)).status_code == 201
    assert (await real_auth_api.write_update(user)).status_code == 200
    assert (await real_auth_api.write_delete(user)).status_code == 204
    arguments = real_auth_api.create.execute.await_args.kwargs
    assert arguments["tenant_id"] == real_auth_api.tenant_id
    assert arguments["user_id"] == user.id


async def test_composicion_real_una_cuenta_inactiva_no_escribe(real_auth_api):
    user = _account(real_auth_api.tenant_id, UserRole.USER, active=False)
    real_auth_api.sign_in(user)

    # La autenticación real corta antes: cuenta inactiva, 401.
    assert (await real_auth_api.write_create(user)).status_code == 401
    real_auth_api.create.execute.assert_not_awaited()


async def test_composicion_real_sin_credenciales_no_escribe(real_auth_api):
    response = await real_auth_api.write_create(None)
    assert response.status_code in (401, 403)
    real_auth_api.create.execute.assert_not_awaited()


async def test_composicion_real_un_lector_sigue_leyendo(real_auth_api):
    user = _account(real_auth_api.tenant_id, UserRole.VIEWER)
    real_auth_api.sign_in(user)

    response = await real_auth_api.read(user)
    assert response.status_code == 200
    real_auth_api.list_stakeholders.execute.assert_awaited_once()
