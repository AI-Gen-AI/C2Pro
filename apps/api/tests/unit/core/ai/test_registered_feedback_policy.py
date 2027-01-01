"""Exercise the production feedback router with in-memory control doubles."""

from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_feedback import service
from src.ai_feedback.router import router
from src.core.handlers import register_exception_handlers
from src.core.security import get_current_tenant_id, get_current_user_id


@pytest.fixture
def policy(monkeypatch):
    tenant_id = uuid4()
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_current_user_id] = uuid4
    app.dependency_overrides[get_current_tenant_id] = lambda: tenant_id
    ownership = AsyncMock(return_value=True)
    monkeypatch.setattr(service, "AIUsageLogger", Mock(return_value=Mock(tenant_owns_trace=ownership)))
    factory = Mock(return_value=Mock(enabled=True))
    monkeypatch.setattr(service, "LangSmithClient", factory)
    payload = {"trace_id": str(uuid4()), "score": 0.75}
    with TestClient(app) as client:
        yield app, client, tenant_id, payload, ownership, factory


def test_only_approved_feedback_is_forwarded_for_authenticated_owner(policy):
    _, client, tenant_id, payload, ownership, factory = policy
    assert client.post("/api/v1/ai/feedback", json=payload).status_code == 202
    ownership.assert_awaited_once_with(tenant_id=tenant_id, trace_id=payload["trace_id"])
    factory.return_value.create_feedback.assert_called_once_with(
        run_id=payload["trace_id"], key="user_feedback", score=0.75
    )


@pytest.mark.parametrize("field", [{"comment": "Example text"}])
def test_unsupported_fields_are_rejected_before_export(policy, field):
    _, client, _, payload, _, factory = policy
    response = client.post("/api/v1/ai/feedback", json=payload | field)
    assert response.status_code == 422
    assert response.json()["detail"] == "Unsupported feedback fields"
    factory.assert_not_called()


def test_an_unapproved_key_is_rejected_by_the_schema_before_export(policy):
    # La clave es lista cerrada en el esquema: se rechaza al validar, sin llegar al servicio.
    _, client, _, payload, _, factory = policy
    response = client.post("/api/v1/ai/feedback", json=payload | {"key": "unrecognized"})
    assert response.status_code == 422
    assert "feedback key is not approved" in str(response.json()["detail"])
    factory.assert_not_called()


def test_ownership_and_authentication_fail_closed(policy):
    app, client, _, payload, ownership, factory = policy
    ownership.return_value = False
    assert client.post("/api/v1/ai/feedback", json=payload).status_code == 404
    app.dependency_overrides.pop(get_current_user_id)
    assert client.post("/api/v1/ai/feedback", json=payload).status_code == 401
    assert ownership.await_count == 1
    factory.assert_not_called()


def test_provider_failure_is_generic_and_tracing_disabled_does_not_write(policy):
    _, client, _, payload, _, factory = policy
    exporter = factory.return_value
    exporter.enabled = False
    assert client.post("/api/v1/ai/feedback", json=payload).status_code == 202
    exporter.create_feedback.assert_not_called()
    exporter.enabled = True
    exporter.create_feedback.side_effect = RuntimeError("provider diagnostic")
    response = client.post("/api/v1/ai/feedback", json=payload)
    assert response.status_code == 500
    assert "provider diagnostic" not in response.text
