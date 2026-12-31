"""La autenticación propia del backend sólo existe en desarrollo y pruebas.

Cubre las tres puertas: los dos endpoints públicos (registro y login), la extracción de
contexto del middleware de aislamiento y la dependencia de identidad. Fuera de desarrollo y
pruebas las tres están cerradas, y sin entorno declarado también: se falla cerrado.
"""

from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import jwt
import pytest
from fastapi import Request, status
from fastapi.testclient import TestClient

from src.config import settings
from src.core.auth.dependencies import _try_local_jwt
from src.core.auth.models import UserRole
from src.core.auth.service import create_access_token
from src.core.database import get_session
from src.core.middleware import tenant_isolation
from src.core.middleware.tenant_isolation import TenantIsolationMiddleware
from src.main import app

API_PREFIX = "/api/v1"
CLOSED_ENVIRONMENTS = ("production", "staging")
LOCAL_ENVIRONMENTS = ("development", "test")


@pytest.fixture
def client():
    """Cliente que no abre base de datos: lo que se mide es si la ruta se sirve o no."""
    app.dependency_overrides[get_session] = lambda: None
    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.clear()


def _request_with(token: str) -> Mock:
    request = Mock(spec=Request)
    request.headers = {"Authorization": f"Bearer {token}"}
    return request


def _local_token() -> str:
    return create_access_token(
        user_id=uuid4(),
        tenant_id=uuid4(),
        email="persona@example.com",
        role=UserRole.ADMIN,
    )


# ===========================================
# ENDPOINTS PÚBLICOS
# ===========================================


@pytest.mark.parametrize("environment", CLOSED_ENVIRONMENTS)
def test_register_is_not_served_outside_local_environments(
    monkeypatch, client, environment: str
) -> None:
    monkeypatch.setattr(settings, "environment", environment)

    response = client.post(f"{API_PREFIX}/auth/register", json={})

    assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.parametrize("environment", CLOSED_ENVIRONMENTS)
def test_login_is_not_served_outside_local_environments(
    monkeypatch, client, environment: str
) -> None:
    monkeypatch.setattr(settings, "environment", environment)

    response = client.post(f"{API_PREFIX}/auth/login", json={})

    assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.parametrize("environment", LOCAL_ENVIRONMENTS)
def test_register_and_login_are_served_in_local_environments(
    monkeypatch, client, environment: str
) -> None:
    monkeypatch.setattr(settings, "environment", environment)

    register = client.post(f"{API_PREFIX}/auth/register", json={})
    login = client.post(f"{API_PREFIX}/auth/login", json={})

    # La ruta existe y valida el cuerpo: el 422 es la prueba de que se sirve.
    assert register.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    assert login.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY


def test_undeclared_environment_counts_as_closed(monkeypatch, client) -> None:
    """Sin entorno declarado no se sirve nada: el valor por defecto no abre la puerta."""
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(type(settings), "model_fields_set", property(lambda self: set()))

    response = client.post(f"{API_PREFIX}/auth/login", json={})

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert settings.local_auth_enabled is False


# ===========================================
# MIDDLEWARE DE AISLAMIENTO
# ===========================================


@pytest.mark.parametrize("environment", CLOSED_ENVIRONMENTS)
def test_middleware_does_not_accept_the_local_jwt_outside_local_environments(
    monkeypatch, environment: str
) -> None:
    monkeypatch.setattr(settings, "environment", environment)
    middleware = TenantIsolationMiddleware(app=Mock())

    tenant_id, error = middleware._extract_tenant_id(_request_with(_local_token()))

    assert tenant_id is None
    assert error is not None


@pytest.mark.parametrize("environment", LOCAL_ENVIRONMENTS)
def test_middleware_accepts_the_local_jwt_in_local_environments(
    monkeypatch, environment: str
) -> None:
    monkeypatch.setattr(settings, "environment", environment)
    middleware = TenantIsolationMiddleware(app=Mock())
    tenant = uuid4()
    token = create_access_token(
        user_id=uuid4(), tenant_id=tenant, email="persona@example.com", role=UserRole.ADMIN
    )

    extracted, error = middleware._extract_tenant_id(_request_with(token))

    assert extracted == tenant
    assert error is None


@pytest.mark.asyncio
async def test_context_extraction_does_not_take_the_local_jwt_outside_local_environments(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(tenant_isolation, "is_token_revoked_async", AsyncMock(return_value=False))
    monkeypatch.setattr(
        tenant_isolation,
        "verify_clerk_token",
        AsyncMock(side_effect=ValueError("not an external token")),
    )
    middleware = TenantIsolationMiddleware(app=Mock())

    tenant_id, user_id, require_validation, error, reason = await middleware._extract_auth_context(
        _request_with(_local_token())
    )

    assert tenant_id is None
    assert user_id is None
    assert require_validation is False
    assert error is not None
    assert reason is not None


@pytest.mark.asyncio
async def test_context_extraction_takes_the_local_jwt_in_local_environments(monkeypatch) -> None:
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(tenant_isolation, "is_token_revoked_async", AsyncMock(return_value=False))
    middleware = TenantIsolationMiddleware(app=Mock())
    tenant = uuid4()
    user = uuid4()
    token = create_access_token(
        user_id=user, tenant_id=tenant, email="persona@example.com", role=UserRole.ADMIN
    )

    (
        extracted_tenant,
        extracted_user,
        require_validation,
        error,
        reason,
    ) = await middleware._extract_auth_context(_request_with(token))

    assert (extracted_tenant, extracted_user) == (tenant, user)
    assert require_validation is True
    assert (error, reason) == (None, None)


# ===========================================
# DEPENDENCIA DE IDENTIDAD
# ===========================================


@pytest.mark.asyncio
@pytest.mark.parametrize("environment", CLOSED_ENVIRONMENTS)
async def test_identity_dependency_ignores_the_local_jwt_outside_local_environments(
    monkeypatch, environment: str
) -> None:
    monkeypatch.setattr(settings, "environment", environment)
    token = jwt.encode(
        {"sub": str(uuid4()), "tenant_id": str(uuid4()), "type": "access"},
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )

    assert await _try_local_jwt(token) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("environment", LOCAL_ENVIRONMENTS)
async def test_identity_dependency_reads_the_local_jwt_in_local_environments(
    monkeypatch, environment: str
) -> None:
    monkeypatch.setattr(settings, "environment", environment)
    monkeypatch.setattr(
        "src.core.auth.dependencies.is_token_revoked_async", AsyncMock(return_value=False)
    )
    token = create_access_token(
        user_id=uuid4(), tenant_id=uuid4(), email="persona@example.com", role=UserRole.ADMIN
    )

    claims = await _try_local_jwt(token)

    assert claims is not None
    assert claims["type"] == "access"
