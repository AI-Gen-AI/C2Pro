"""TS-AI-LANGSMITH-VALIDATION-INTEGRATION: Integration tests for analytics + usage persistence."""

from __future__ import annotations

from unittest.mock import Mock
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from src.ai_feedback import service as ai_feedback_service
from src.core.ai.models import AIUsageLogORM
from src.core.ai.usage_logger import AIUsageLogger, AIUsageLogRecord


@pytest.mark.asyncio
async def test_usage_logger_persists_row_and_cost_analytics_reads_it(
    authenticated_client: AsyncClient,
    db,
    test_user,
) -> None:
    logger = AIUsageLogger()
    trace_id = "trace-integration-001"

    await logger.log_success(
        AIUsageLogRecord(
            tenant_id=test_user.tenant_id,
            project_id=None,
            model="claude-3-5-sonnet",
            operation="coherence",
            input_tokens=120,
            output_tokens=30,
            cost_usd=0.042,
            latency_ms=230,
            prompt_version="v2026-04",
            trace_id=trace_id,
            trace_url=f"https://smith.langchain.com/runs/{trace_id}",
            metadata={"prompt_tag": "coherence"},
        )
    )

    stmt = select(AIUsageLogORM).where(
        AIUsageLogORM.tenant_id == test_user.tenant_id, AIUsageLogORM.trace_id == trace_id
    )
    persisted = (await db.execute(stmt)).scalars().first()
    assert persisted is not None
    assert persisted.total_tokens == 150

    response = await authenticated_client.get("/api/v1/ai/analytics/cost?timeframe=30d")
    assert response.status_code == 200
    payload = response.json()
    assert payload["summary"]["total_requests"] >= 1
    assert any(item["prompt_version"] == "v2026-04" for item in payload["series"])


@pytest.mark.asyncio
@pytest.mark.usefixtures("mock_lookup_tenant_by_id")
async def test_feedback_endpoint_filters_fields_and_checks_trace_ownership(
    authenticated_client: AsyncClient,
    test_user,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace_id = str(uuid4())
    await AIUsageLogger().log_success(
        AIUsageLogRecord(
            tenant_id=test_user.tenant_id,
            model="claude-3-5-sonnet",
            operation="coherence",
            input_tokens=10,
            output_tokens=10,
            cost_usd=0.01,
            latency_ms=20,
            trace_id=trace_id,
        )
    )
    mocked_feedback = Mock(enabled=True)
    exporter_factory = Mock(return_value=mocked_feedback)
    monkeypatch.setattr(ai_feedback_service, "LangSmithClient", exporter_factory)
    payload = {"trace_id": trace_id, "score": 0.9}

    unsupported = await authenticated_client.post(
        "/api/v1/ai/feedback", json=payload | {"comment": "Example feedback"}
    )
    assert unsupported.status_code == 422
    not_found = await authenticated_client.post(
        "/api/v1/ai/feedback", json=payload | {"trace_id": str(uuid4())}
    )
    assert not_found.status_code == 404
    exporter_factory.assert_not_called()

    response = await authenticated_client.post("/api/v1/ai/feedback", json=payload)
    assert response.status_code == 202
    mocked_feedback.create_feedback.assert_called_once_with(
        run_id=trace_id, key="user_feedback", score=0.9
    )
