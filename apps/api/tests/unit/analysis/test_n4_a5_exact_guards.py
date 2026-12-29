"""A5 regression tests; only synthetic HTTP and no credentials/network."""
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from src.analysis.adapters.ai.n4_direct_openai_window_provider import DirectOpenAIN4WindowProvider
from src.analysis.domain.n4_source_windows import plan_n4_source_windows
from src.core.ai.direct_provider_fallback import (
    DirectRoute,
    ProviderUsageUnknown,
    _invoke,
    _rejection,
)
from src.core.ai.llm_client import LLMRequest
from tests.support.document_egress_fakes import admit_mock_direct_http


@pytest.mark.asyncio
@pytest.mark.parametrize("attempt", [True, 1.0, 2])
async def test_a5_direct_attempt_is_strict(monkeypatch, attempt):
    monkeypatch.setenv(
        "C2PRO_N4_DIRECT_OPENAI_ROUTE",
        '{"provider":"openai","model":"gpt-4.1","context_tokens":100000,'
        '"output_tokens":8192,"input_usd_m":"0.01","output_usd_m":"0.01"}',
    )
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    provider = DirectOpenAIN4WindowProvider(max_output_tokens=2048, reservation_usd=Decimal("0.04"))
    window = plan_n4_source_windows("Synthetic notice clause.", revision_id=str(uuid4()))[0]
    with pytest.raises(ValueError, match="attempt"):
        await provider.generate(window=window, tenant_id=uuid4(), request_id=str(uuid4()), attempt=attempt)


@pytest.mark.parametrize("body", [
    {"usage": {"prompt_tokens": 1}},
    {"id": "chatcmpl-synthetic"},
    {"usage": {"completion_tokens": 1}},
])
def test_a5_partial_429_is_uncertain(body):
    response = httpx.Response(429, json=body)
    assert isinstance(_rejection(429, "openai", response), ProviderUsageUnknown)


@pytest.mark.asyncio
async def test_a5_foreign_observed_model_is_not_attributed_to_requested_route(monkeypatch):
    admit_mock_direct_http(monkeypatch)
    route = DirectRoute("openai", "gpt-4.1", 100000, 8192, Decimal("0.01"), Decimal("0.01"))
    request = LLMRequest(
        model=route.model, messages=[{"role": "user", "content": "Synthetic"}],
        max_tokens=1024, request_id=str(uuid4()), tenant_id=uuid4(),
        metadata={"n4_incremental_window": True},
    )
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={
        "id": "chatcmpl-synthetic", "model": "foreign-model",
        "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(ProviderUsageUnknown) as exc:
            await _invoke(route, request, key="synthetic", client=client)
    assert exc.value.model == "foreign-model"
    assert exc.value.cost_usd is None
