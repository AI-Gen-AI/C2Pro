from __future__ import annotations

import json
from decimal import Decimal
from uuid import uuid4

import pytest

from src.analysis.adapters.ai import n4_direct_openai_window_provider as p
from src.analysis.domain.n4_source_windows import plan_n4_source_windows
from src.core.ai.llm_client import LLMResponse


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setenv("C2PRO_N4_DIRECT_OPENAI_ROUTE", json.dumps({
        "provider": "openai",
        "model": "gpt-4.1",
        "context_tokens": 1000000,
        "output_tokens": 32768,
        "input_usd_m": "2",
        "output_usd_m": "8",
    }))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-real-key-for-no-network-tests")
    return p.DirectOpenAIN4WindowProvider(
        max_output_tokens=2048, reservation_usd=Decimal("1.0"),
    )


@pytest.mark.asyncio
async def test_openai_direct_called_once_with_existing_uuid_and_source(setup, monkeypatch):
    calls = []
    async def fake_invoke(route, request, *, key, client):
        calls.append((route,request))
        return LLMResponse(
            content=json.dumps({"window_examined":True,"findings":[],"outstanding_references":[]}),
            model=route.model,input_tokens=345,output_tokens=44,
            cost_usd=0.00104,request_id=request.request_id,execution_time_ms=100,retries=0,
        )
    monkeypatch.setattr(p, "_invoke", fake_invoke)
    window = plan_n4_source_windows("Clause 9.6. Delivery delay notice rules."*20,revision_id=str(uuid4()))[0]
    req_id=str(uuid4())
    out=await setup.generate(window=window,tenant_id=uuid4(),request_id=req_id)
    assert len(calls)==1
    assert calls[0][1].request_id==req_id
    assert calls[0][1].max_tokens==2048
    assert calls[0][1].messages[0]["content"].find("Clause 9.6") > 0
    assert out.model_used=="gpt-4.1"
    assert out.input_tokens==345 and out.output_tokens==44
    assert out.provider_request_id==req_id


@pytest.mark.asyncio
async def test_openai_direct_denies_unreserved_oversize_no_network(monkeypatch):
    monkeypatch.setenv("C2PRO_N4_DIRECT_OPENAI_ROUTE", json.dumps({
        "provider":"openai","model":"gpt-4.1","context_tokens":1000000,
        "output_tokens":32768,"input_usd_m":"2","output_usd_m":"8",
    }))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-real-key-for-no-network-tests")
    provider=p.DirectOpenAIN4WindowProvider(max_output_tokens=2048,reservation_usd=Decimal("0.000001"))
    window=plan_n4_source_windows("Clause 13. Notice due within 5 days.",revision_id=str(uuid4()))[0]
    with pytest.raises(p.FallbackUnavailable,match="Worst-case cost"):
        await provider.generate(window=window,tenant_id=uuid4(),request_id=str(uuid4()))


@pytest.fixture(autouse=True)
def isolate_disclosure_port(monkeypatch):
    """These tests isolate bridge logic; PostgreSQL/wire tests own admission."""
    from contextlib import asynccontextmanager

    from src.analysis.adapters.graph import n4_governed_bridge as bridge

    @asynccontextmanager
    async def isolated_admission(_state, _path):
        yield

    monkeypatch.setattr(bridge, "bind_document_egress", isolated_admission)


def test_openai_direct_unapproved_route_denied(monkeypatch):
    monkeypatch.setenv("C2PRO_N4_DIRECT_OPENAI_ROUTE", json.dumps({
        "provider":"gemini","model":"gemini-test","context_tokens":100000,
        "output_tokens":4000,"input_usd_m":"2","output_usd_m":"8",
    }))
    with pytest.raises(p.FallbackUnavailable,match="must be OpenAI"):
        p.DirectOpenAIN4WindowProvider(max_output_tokens=2048,reservation_usd=Decimal("1"))


@pytest.mark.asyncio
async def test_a6_direct_route_model_and_attempt_cap(monkeypatch, setup):
    from src.analysis.adapters.graph import n4_governed_bridge as bridge

    authority = type("Authority", (), {"revision_id": uuid4(), "tenant_id": uuid4()})()
    source = "Synthetic warranty notice."
    monkeypatch.setenv("C2PRO_N4_GRAPH_LEDGER_ENABLED", "1")
    monkeypatch.setenv("C2PRO_N4_GRAPH_PRIMARY_PROVIDER", "openai")
    monkeypatch.setenv("C2PRO_N4_MODEL", "gpt-4.1")
    monkeypatch.setenv("C2PRO_N4_MAX_ATTEMPTS", "2")
    monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
    monkeypatch.setattr(bridge, "_identity", lambda _: (authority, uuid4(), source))
    monkeypatch.setattr(bridge, "_limits", lambda: (Decimal("1"), Decimal("1"), 1000, 50))
    monkeypatch.setattr(bridge, "_uat_inherited_scopes", lambda _: False)
    monkeypatch.setattr(bridge, "get_session_factory", lambda: None)
    calls = []

    async def invoke(route, request, **kwargs):
        calls.append(request)
        return LLMResponse(content="{}", model=route.model, input_tokens=10,
                           output_tokens=5, cost_usd=0.001, request_id=request.request_id,
                           execution_time_ms=1, retries=0)

    class Stop(Exception):
        pass

    class Runner:
        def __init__(self, *, provider, max_attempts, **kwargs):
            assert max_attempts == 2 and provider.model_name == "gpt-4.1"
            self.provider = provider

        async def run(self, **kwargs):
            window = plan_n4_source_windows(source, revision_id=str(authority.revision_id))[0]
            await self.provider.generate(window=window, tenant_id=authority.tenant_id,
                                         request_id=str(uuid4()), attempt=2)
            with pytest.raises(ValueError, match="attempt"):
                await self.provider.generate(window=window, tenant_id=authority.tenant_id,
                                             request_id=str(uuid4()), attempt=3)
            raise Stop

    monkeypatch.setattr(p, "_invoke", invoke)
    monkeypatch.setattr(bridge, "N4IncrementalRunner", Runner)
    with pytest.raises(Stop):
        await bridge.run_governed_n4_in_graph({})
    assert len(calls) == 1 and calls[0].model == "gpt-4.1"
    monkeypatch.setenv("C2PRO_N4_MODEL", "gpt-unapproved")
    with pytest.raises(p.FallbackUnavailable, match="approved OpenAI route"):
        await bridge.run_governed_n4_in_graph({})
    assert len(calls) == 1


def _route_env(monkeypatch, output_tokens=32768):
    monkeypatch.setenv("C2PRO_N4_DIRECT_OPENAI_ROUTE", json.dumps({
        "provider": "openai", "model": "gpt-4.1", "context_tokens": 1000000,
        "output_tokens": output_tokens, "input_usd_m": "2", "output_usd_m": "8",
    }))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-real-key-for-no-network-tests")


@pytest.mark.asyncio
async def test_graph_openai_output_budget_fits_full_window(monkeypatch):
    """2026-12-04: 2048 tokens truncated a real 12k-char window (finish_reason=length)."""
    from src.analysis.adapters.graph import n4_governed_bridge as bridge

    _route_env(monkeypatch)
    authority = type("Authority", (), {"revision_id": uuid4(), "tenant_id": uuid4()})()
    monkeypatch.setenv("C2PRO_N4_GRAPH_LEDGER_ENABLED", "1")
    monkeypatch.setenv("C2PRO_N4_GRAPH_PRIMARY_PROVIDER", "openai")
    monkeypatch.setenv("C2PRO_N4_MODEL", "gpt-4.1")
    monkeypatch.delenv("C2PRO_AI_MOCK", raising=False)
    monkeypatch.setattr(bridge, "_identity", lambda _: (authority, uuid4(), "Synthetic."))
    monkeypatch.setattr(bridge, "_limits", lambda: (Decimal("2"), Decimal("0.40"), 12000, 400))
    monkeypatch.setattr(bridge, "_uat_inherited_scopes", lambda _: False)
    monkeypatch.setattr(bridge, "get_session_factory", lambda: None)
    seen = {}

    class Stop(Exception):
        pass

    class Runner:
        def __init__(self, *, provider, **kwargs):
            seen["provider"] = provider

        async def run(self, **kwargs):
            raise Stop

    monkeypatch.setattr(bridge, "N4IncrementalRunner", Runner)
    with pytest.raises(Stop):
        await bridge.run_governed_n4_in_graph({})
    assert seen["provider"].max_output_tokens == p.N4_OPENAI_OUTPUT_TOKENS == 8192


@pytest.mark.asyncio
async def test_openai_output_budget_stays_inside_pilot_window_escrow(monkeypatch):
    _route_env(monkeypatch)
    provider = p.DirectOpenAIN4WindowProvider(
        max_output_tokens=p.N4_OPENAI_OUTPUT_TOKENS, reservation_usd=Decimal("0.40"),
    )
    calls = []

    async def fake_invoke(route, request, *, key, client):
        calls.append(request)
        return LLMResponse(content="{}", model=route.model, input_tokens=1,
                           output_tokens=1, cost_usd=0.0, request_id=request.request_id,
                           execution_time_ms=1, retries=0)

    monkeypatch.setattr(p, "_invoke", fake_invoke)
    window = plan_n4_source_windows("Clause 9.6. Delivery notice. " * 400,
                                    revision_id=str(uuid4()), max_context_chars=12000)[0]
    await provider.generate(window=window, tenant_id=uuid4(), request_id=str(uuid4()))
    assert calls[0].max_tokens == 8192


def test_openai_output_budget_never_exceeds_route_capacity(monkeypatch):
    _route_env(monkeypatch, output_tokens=4096)
    provider = p.DirectOpenAIN4WindowProvider(
        max_output_tokens=p.N4_OPENAI_OUTPUT_TOKENS, reservation_usd=Decimal("0.40"),
    )
    assert provider.max_output_tokens == 4096
    with pytest.raises(p.FallbackUnavailable, match="bounded output"):
        p.DirectOpenAIN4WindowProvider(max_output_tokens=32768, reservation_usd=Decimal("0.40"))
