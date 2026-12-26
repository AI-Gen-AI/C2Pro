"""Integration tests for the AI feedback endpoint."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

# Import your FastAPI app
from src.main import app


@pytest.mark.asyncio
@pytest.mark.usefixtures("mock_lookup_tenant_by_id")
@patch("src.ai_feedback.service.AIFeedbackService.submit_feedback", new_callable=AsyncMock)
async def test_submit_feedback_success(
    mock_submit_feedback,
    authenticated_client: AsyncClient,
):
    """Test successful feedback submission."""
    response = await authenticated_client.post(
        "/api/v1/ai/feedback",
        json={"trace_id": "trace-123", "key": "user_rating", "score": 1.0},
    )
    assert response.status_code == 202
    assert response.json() == {"message": "Feedback submitted successfully."}
    mock_submit_feedback.assert_awaited_once()

@pytest.mark.asyncio
@pytest.mark.usefixtures("mock_lookup_tenant_by_id")
async def test_submit_feedback_invalid_payload(
    authenticated_client: AsyncClient,
):
    """Test with an invalid payload."""
    # trace_id is missing
    response = await authenticated_client.post(
        "/api/v1/ai/feedback",
        json={"key": "user_rating", "score": 1.0},
    )
    assert response.status_code == 422  # Unprocessable Entity

@pytest.mark.asyncio
async def test_submit_feedback_unauthenticated():
    """Test that unauthenticated requests are rejected."""
    from fastapi.testclient import TestClient
    client = TestClient(app)
    response = client.post(
        "/api/v1/ai/feedback",
        json={"trace_id": "trace-123", "key": "user_rating", "score": 1.0},
    )
    assert response.status_code == 401
