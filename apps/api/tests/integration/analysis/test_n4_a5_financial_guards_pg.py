"""A5 guards against the migrated disposable PG CI database; no paid calls."""
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.adapters.ai import n4_direct_openai_window_provider as direct
from src.analysis.adapters.persistence.n4_incremental_store import (
    N4LedgerError,
    account_call,
    reserve_call,
    retryable_windows,
)
from src.analysis.application import n4_only_pilot_policy as policy
from src.core.ai.direct_provider_fallback import _invoke
from src.documents.adapters.http.router import read_n4_only_pilot_findings, read_n4_partial_findings
from tests.integration.analysis.test_n4_ledger_retries_pg import _advance_generation
from tests.integration.analysis.test_n4_window_runner_pg import (
    _DSN,
    StubProvider,
    _balances,
    _create_pending_run,
    _prepare,
    _runner,
    _source,
)
from tests.support.document_egress_fakes import (
    admit_mock_direct_http,
    admit_mock_llm_sdk,
    admit_mock_wrapper,
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not _DSN, reason="requires migrated disposable *_test PostgreSQL (C2PRO_N4_SCRATCH_DSN)"),
]


async def _receipt(tenant):
    conn = await asyncpg.connect(_DSN)
    try:
        rows = await conn.fetch("""
            SELECT u.reservation_id, u.run_id, u.status, u.spent_usd, u.reserved_usd,
                   u.model_name, u.actual_model_name, u.actual_provider, w.blocked_reason, w.blocked_detail
            FROM public.n4_usage_reservations u
            JOIN public.n4_extraction_windows w
              ON w.tenant_id=u.tenant_id AND w.run_id=u.run_id AND w.ordinal=u.window_ordinal
            WHERE u.tenant_id=$1
        """, tenant)
        assert len(rows) == 1
        return rows[0]
    finally:
        await conn.close()


async def _run_and_replay(runner, authority, project, provider_calls):
    kwargs = {"authority": authority, "project_id": project, "model_safe_text": _source(),
              "n2_projection_attested": True}
    await runner.run(**kwargs)
    await runner.run(**kwargs)
    assert len(provider_calls) == 1
    row = await _receipt(authority.tenant_id)
    assert row["status"] == "UNKNOWN"
    assert row["spent_usd"] is None
    assert row["reserved_usd"] > 0
    assert row["blocked_reason"] == "UNCERTAIN_HOLD"
    return row


async def test_foreign_model_never_settles_requested_tariff():
    authority, project, engine = await _prepare()
    provider = StubProvider()
    original = provider.generate

    async def foreign(**kwargs):
        return replace(await original(**kwargs), model_used="foreign-model", reported_cost_usd=None)

    provider.generate = foreign
    try:
        row = await _run_and_replay(_runner(engine, provider), authority, project, provider.calls)
        assert row["model_name"] == provider.model_name
        assert row["actual_model_name"] == "foreign-model"
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                  {"t": str(authority.tenant_id)})
            assert await account_call(session, authority=authority,
                                      reservation_id=row["reservation_id"], billed_usd=0) == "UNKNOWN"
            with pytest.raises(N4LedgerError, match="contradicts"):
                await account_call(session, authority=authority, reservation_id=row["reservation_id"],
                                   billed_usd="0.02", actual_model_name=provider.model_name,
                                   actual_provider="anthropic")
        assert (await _receipt(authority.tenant_id))["spent_usd"] is None
    finally:
        await engine.dispose()


@pytest.mark.parametrize("observed", ["foreign-model", ""])
async def test_known_charge_unverified_model_settles_once_and_requires_review(observed):
    authority, project, engine = await _prepare()
    provider = StubProvider()
    original = provider.generate

    async def foreign(**kwargs):
        return replace(await original(**kwargs), model_used=observed, reported_cost_usd="0.023456")

    provider.generate = foreign
    runner = _runner(engine, provider)
    kwargs = {"authority": authority, "project_id": project, "model_safe_text": _source(),
              "n2_projection_attested": True}
    try:
        result = await runner.run(**kwargs)
        assert result.persisted_result_windows == 0
        await runner.run(**kwargs)
        assert len(provider.calls) == 1
        row = await _receipt(authority.tenant_id)
        assert row["status"] == "SETTLED"
        assert row["spent_usd"] == Decimal("0.023456")
        assert row["model_name"] == provider.model_name
        assert row["actual_model_name"] == (observed or "unverified")
        assert row["actual_provider"] is None
        assert row["blocked_reason"] == "UNVERIFIED_PROVIDER_IDENTITY"
        # Read the exact persisted receipt through the scoped GET, never infer
        # the observed model from the reservation or latest environment.
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                  {"t": str(authority.tenant_id)})
            repo = SimpleNamespace(session=session, get_by_id=AsyncMock(return_value=SimpleNamespace(
                project_id=project, document_metadata={
                    "analysis_n4_run_id": str(row["run_id"]),
                    "analysis_n4_revision_id": str(authority.revision_id),
                    "analysis_n4_source_sha256": sha256(_source().encode()).hexdigest(),
                },
            )))
            read = await read_n4_partial_findings(
                project, authority.document_id, uuid4(), authority.tenant_id,
                offset=0, limit=100, repo=repo,
            )
            assert read["model_attempts"] == [{
                "window_ordinal": 0, "reserved_model": provider.model_name,
                "observed_model": observed or "unverified", "observed_provider": None,
                "receipt_status": "SETTLED",
            }]
        balance = await _balances(authority.tenant_id)
        assert balance["reserved_usd"] == 0
        assert balance["spent_usd"] == Decimal("0.023456")
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                  {"t": str(authority.tenant_id)})
            assert await retryable_windows(session, tenant_id=authority.tenant_id,
                                           run_id=row["run_id"], max_attempts=3) == ()
            assert await account_call(session, authority=authority, reservation_id=row["reservation_id"],
                                      billed_usd="0.023456",
                                      actual_model_name=observed or "unverified") == "SETTLED"
            with pytest.raises(N4LedgerError, match="review"):
                await reserve_call(session, authority=authority, run_id=row["run_id"],
                                   window_ordinal=0, idempotency_key="second-invoice-denied",
                                   provider_model=provider.model_name, estimated_max_usd="0.04",
                                   period_key=runner.period_key)
        assert await _balances(authority.tenant_id) == balance
    finally:
        await engine.dispose()


@pytest.mark.parametrize("failure", ["429", "timeout"])
async def test_uncertain_transport_retains_hold_without_retry(monkeypatch, failure):
    admit_mock_direct_http(monkeypatch)
    authority, project, engine = await _prepare()
    calls = []
    monkeypatch.setenv(
        "C2PRO_N4_DIRECT_OPENAI_ROUTE",
        '{"provider":"openai","model":"gpt-4.1","context_tokens":100000,'
        '"output_tokens":8192,"input_usd_m":"0.01","output_usd_m":"0.01"}',
    )
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-not-a-real-api-key")

    def transport(request):
        calls.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("synthetic", request=request)
        return httpx.Response(429, json={"usage": {"prompt_tokens": 1}})

    async def invoke(route, request, *, key, client):
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as synthetic:
            return await _invoke(route, request, key=key, client=synthetic)

    monkeypatch.setattr(direct, "_invoke", invoke)
    provider = direct.DirectOpenAIN4WindowProvider(max_output_tokens=2048, reservation_usd=Decimal("0.04"))
    try:
        await _run_and_replay(_runner(engine, provider), authority, project, calls)
    finally:
        await engine.dispose()


@pytest.mark.parametrize("terminal_state", ["PROPOSED_N12_UNASSESSED", "NO_FINDINGS_UNASSESSED"])
async def test_terminal_get_requires_complete_ledger(monkeypatch, terminal_state):
    authority, project, engine = await _prepare()
    try:
        previous = authority
        authority = await _advance_generation(authority)
        runner = _runner(engine, StubProvider())
        run_id = await _create_pending_run(engine=engine, authority=authority, project=project, runner=runner)
        scope = policy.N4OnlyPilotScope(
            tenant_id=authority.tenant_id, project_id=project, document_id=authority.document_id,
            revision_id=authority.revision_id, source_sha256=sha256(_source().encode()).hexdigest(),
            approved_user_id=uuid4(), predecessor_generation=previous.generation,
            predecessor_fence=previous.fencing_token, expected_windows=3,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        monkeypatch.setattr(policy.N4OnlyPilotScope, "from_environment_for_read", classmethod(lambda cls: scope))
        marker = policy.pilot_marker(scope)
        marker["state"] = terminal_state
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                  {"t": str(authority.tenant_id)})
            assert await session.scalar(text("SELECT status FROM public.n4_extraction_runs WHERE run_id=:r"),
                                        {"r": run_id}) != "COMPLETE"
            repo = SimpleNamespace(session=session, get_by_id=AsyncMock(return_value=SimpleNamespace(
                project_id=project, document_metadata={"n4_only_pilot": marker,
                    "parsed_text_revision_id": str(authority.revision_id)},
            )))
            with pytest.raises(HTTPException) as exc:
                await read_n4_only_pilot_findings(
                    project_id=project, document_id=authority.document_id,
                    user_id=scope.approved_user_id, tenant_id=authority.tenant_id,
                    offset=0, limit=100, repo=repo,
                )
            assert exc.value.status_code == 409
    finally:
        await engine.dispose()


async def test_openai_known_overrun_settles_full_cost_and_blocks_replay(monkeypatch):
    admit_mock_direct_http(monkeypatch)
    authority, project, engine = await _prepare()
    calls = []
    monkeypatch.setenv(
        "C2PRO_N4_DIRECT_OPENAI_ROUTE",
        '{"provider":"openai","model":"gpt-4.1","context_tokens":100000,'
        '"output_tokens":8192,"input_usd_m":"1","output_usd_m":"8"}',
    )
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-not-a-real-api-key")

    def transport(request):
        calls.append(request)
        return httpx.Response(200, json={
            "model": "gpt-4.1",
            "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
            "usage": {"prompt_tokens": 45000, "completion_tokens": 100},
        })

    async def invoke(route, request, *, key, client):
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as synthetic:
            return await _invoke(route, request, key=key, client=synthetic)

    monkeypatch.setattr(direct, "_invoke", invoke)
    provider = direct.DirectOpenAIN4WindowProvider(max_output_tokens=256, reservation_usd=Decimal("0.04"))
    runner = _runner(engine, provider)
    kwargs = {"authority": authority, "project_id": project, "model_safe_text": _source(),
              "n2_projection_attested": True}
    try:
        first = await runner.run(**kwargs)
        assert first.stopped_reason == "ATTEMPT_ESCROW_EXCEEDED"
        assert first.persisted_result_windows == 0
        second = await runner.run(**kwargs)
        assert second.stopped_reason == first.stopped_reason
        assert len(calls) == 1
        row = await _receipt(authority.tenant_id)
        assert row["status"] == "SETTLED"
        assert row["reserved_usd"] == Decimal("0.04")
        assert row["spent_usd"] == Decimal("0.0458")
        assert row["actual_model_name"] == "gpt-4.1"
        assert row["actual_provider"] == "openai"
        assert row["blocked_reason"] == "ATTEMPT_ESCROW_EXCEEDED"
        balance = await _balances(authority.tenant_id)
        assert balance["reserved_usd"] == 0
        assert balance["spent_usd"] == Decimal("0.0458")
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                  {"t": str(authority.tenant_id)})
            assert await retryable_windows(session, tenant_id=authority.tenant_id,
                                           run_id=row["run_id"], max_attempts=3) == ()
            with pytest.raises(N4LedgerError, match="review"):
                await reserve_call(session, authority=authority, run_id=row["run_id"],
                                   window_ordinal=0, idempotency_key="overrun-replay-denied",
                                   provider_model=provider.model_name, estimated_max_usd="0.04",
                                   period_key=runner.period_key)
    finally:
        await engine.dispose()


@pytest.mark.parametrize("scenario", [
    pytest.param("different", id="different-model"),
    pytest.param("missing", id="missing-model"),
    pytest.param("unpriced", id="unverified-tariff"),
    pytest.param("truncated", id="max-tokens"),
])
async def test_anthropic_observed_model_rate_settles_once_and_requires_review(monkeypatch, scenario):
    from src.analysis.adapters.ai.n4_anthropic_window_provider import AnthropicN4WindowProvider
    from src.core.ai import llm_client as llm_module
    from src.core.ai.anthropic_wrapper import AnthropicWrapper
    from src.core.ai.llm_client import LLMClient
    from src.core.ai.model_router import ModelRouter, ModelTier

    # Exercise the real transport, wrapper, adapter and ledger without SDK IO.
    monkeypatch.setenv("C2PRO_DIRECT_FALLBACK_ENABLED", "0")
    router = ModelRouter()
    requested = router.get_model_by_tier(ModelTier.STANDARD)
    observed = router.get_model_by_tier(ModelTier.FLASH)
    expected = (Decimal(str(observed.cost_per_1m_input)) * 1000
                + Decimal(str(observed.cost_per_1m_output)) * 100) / Decimal(1_000_000)
    assert requested.name != observed.name
    assert expected != Decimal(str(router.estimate_cost(requested, 1000, 100)))
    client = object.__new__(LLMClient)
    client.circuit_breaker = None
    client.total_requests = client.total_retries = 0
    client.total_cost_usd = 0.0
    client.max_retries = 0
    client.model_router = router
    calls = []

    def provider_message(api_kwargs):
        calls.append(api_kwargs)
        identity = {} if scenario == "missing" else {
            "model": "unpriced-anthropic-model" if scenario == "unpriced" else observed.name,
        }
        return SimpleNamespace(
            **identity, stop_reason="max_tokens" if scenario == "truncated" else "tool_use",
            usage=SimpleNamespace(input_tokens=1000, output_tokens=100),
            content=[SimpleNamespace(type="tool_use", name="record_window_findings",
                                     input={"window_examined": True, "findings": [],
                                            "examined_clauses": [], "outstanding_references": []})],
        )

    client.client = SimpleNamespace(base_url="https://api.anthropic.com", api_key="synthetic")
    admit_mock_wrapper(monkeypatch)
    admit_mock_llm_sdk(monkeypatch)
    monkeypatch.setattr(client, "_provider_message", provider_message)
    monkeypatch.setattr(llm_module, "get_token_counter", lambda: SimpleNamespace(
        estimate_request=lambda **kw: SimpleNamespace(
            input_tokens=1000, estimated_output_tokens=100,
            total_cost_usd=0.01, context_usage_percent=1.0, warnings=[],
        ),
    ))
    wrapper = object.__new__(AnthropicWrapper)
    wrapper.model_router = router
    wrapper.llm_client = client
    wrapper.enable_cache = False
    wrapper.cache_service = None
    wrapper.max_tokens_limit = None
    wrapper.total_requests = 0
    wrapper.total_cost_usd = 0.0
    provider = AnthropicN4WindowProvider(wrapper=wrapper)
    authority, project, engine = await _prepare()
    runner = _runner(engine, provider)
    kwargs = {"authority": authority, "project_id": project, "model_safe_text": _source(),
              "n2_projection_attested": True}
    try:
        if scenario in ("missing", "unpriced"):
            row = await _run_and_replay(runner, authority, project, calls)
            assert calls[0]["model"] == requested.name
            assert row["model_name"] == requested.name
            assert row["actual_model_name"] == (
                "unverified" if scenario == "missing" else "unpriced-anthropic-model"
            )
            assert row["actual_provider"] == "anthropic"
            assert row["reserved_usd"] == Decimal("0.04")
            balance = await _balances(authority.tenant_id)
            assert balance["reserved_usd"] == Decimal("0.04")
            assert balance["spent_usd"] == 0
            assert client.total_cost_usd == wrapper.total_cost_usd == 0
            return
        first = await runner.run(**kwargs)
        assert first.stopped_reason == "UNVERIFIED_PROVIDER_IDENTITY"
        assert first.persisted_result_windows == 0
        await runner.run(**kwargs)
        assert len(calls) == 1
        assert calls[0]["model"] == requested.name
        row = await _receipt(authority.tenant_id)
        assert row["status"] == "SETTLED"
        assert row["model_name"] == requested.name
        assert row["actual_model_name"] == observed.name
        assert row["actual_provider"] == "anthropic"
        assert row["spent_usd"] == expected
        assert row["blocked_reason"] == "UNVERIFIED_PROVIDER_IDENTITY"
        assert Decimal(str(client.total_cost_usd)) == expected
        # A billed truncated turn raises before the wrapper's success counter;
        # the authoritative ledger and LLM client still record the full charge.
        assert Decimal(str(wrapper.total_cost_usd)) == (0 if scenario == "truncated" else expected)
        balance = await _balances(authority.tenant_id)
        assert balance["reserved_usd"] == 0
        assert balance["spent_usd"] == expected
    finally:
        await engine.dispose()


@pytest.mark.parametrize("unknown", [False, True], ids=["known-overrun", "unknown-usage"])
async def test_n4_fallback_overrun_or_unknown_is_never_replayed(monkeypatch, unknown):
    admit_mock_direct_http(monkeypatch)
    import anthropic

    from src.analysis.application.n4_incremental_runner import N4ProviderReceipt
    from src.core.ai.direct_provider_fallback import DirectRoute, fallback_after_unbilled_rejection
    from src.core.ai.llm_client import LLMRequest

    monkeypatch.setenv("C2PRO_DIRECT_FALLBACK_ENABLED", "1")
    calls = []

    def transport(request):
        calls.append(request.url.host)
        return httpx.Response(200, json={
            "model": "gpt-4.1",
            "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
            "usage": {} if unknown else {"prompt_tokens": 22500, "completion_tokens": 100},
        })

    class FallbackProvider(StubProvider):
        model_name = "claude-sonnet-4-6"
        fallback_reservation_usd = Decimal("0.04")
        approved_fallback_models = frozenset({"gpt-4.1", "gemini-test"})
        fallback_routes = (
            DirectRoute("openai", "gpt-4.1", 200000, 32000, Decimal("2"), Decimal("8")),
            DirectRoute("gemini", "gemini-test", 200000, 32000, Decimal("1"), Decimal("2")),
        )

        async def generate(self, *, window, tenant_id, request_id, attempt=1):
            request = LLMRequest(
                model=self.model_name, messages=[{"role": "user", "content": window.context_text}],
                max_tokens=1024, tenant_id=tenant_id, request_id=request_id,
                metadata={"n4_incremental_window": True, "n4_reservation_committed": True,
                          "n4_reserved_usd": "0.04"},
            )
            rejected = anthropic.AuthenticationError(
                "synthetic unbilled rejection", body=None,
                response=httpx.Response(401, request=httpx.Request(
                    "POST", "https://api.anthropic.com/v1/messages")),
            )
            async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
                actual = await fallback_after_unbilled_rejection(
                    request, rejected, routes=self.fallback_routes,
                    key_lookup=lambda _: "x" * 24, client=client,
                )
            return N4ProviderReceipt(
                content=actual.content, model_used=actual.model,
                reported_cost_usd=str(actual.cost_usd), input_tokens=actual.input_tokens,
                output_tokens=actual.output_tokens, provider_request_id=actual.request_id,
            )

    authority, project, engine = await _prepare()
    runner = _runner(engine, FallbackProvider())
    kwargs = {"authority": authority, "project_id": project, "model_safe_text": _source(),
              "n2_projection_attested": True}
    try:
        first = await runner.run(**kwargs)
        assert first.persisted_result_windows == 0
        await runner.run(**kwargs)
        assert calls == ["api.openai.com"]
        row = await _receipt(authority.tenant_id)
        balance = await _balances(authority.tenant_id)
        assert row["model_name"] == "claude-sonnet-4-6"
        assert row["actual_model_name"] == "gpt-4.1"
        assert row["actual_provider"] == "openai"
        assert row["reserved_usd"] == Decimal("0.04")
        if unknown:
            assert row["status"] == "UNKNOWN" and row["spent_usd"] is None
            assert row["blocked_reason"] == "UNCERTAIN_HOLD"
            assert balance["reserved_usd"] == Decimal("0.04") and balance["spent_usd"] == 0
        else:
            assert first.stopped_reason == "ATTEMPT_ESCROW_EXCEEDED"
            assert row["status"] == "SETTLED" and row["spent_usd"] == Decimal("0.0458")
            assert row["blocked_reason"] == "ATTEMPT_ESCROW_EXCEEDED"
            assert balance["reserved_usd"] == 0 and balance["spent_usd"] == Decimal("0.0458")
    finally:
        await engine.dispose()

@pytest.mark.parametrize("case", [
    "pending", "failed", "pending_live_lease", "running_live_lease", "failed_live_lease",
    "failed_wrong_generation", "failed_wrong_fence", "failed_wrong_revision",
])
async def test_a6b_alias_snapshot_unknown_operator_settlement(monkeypatch, capsys, case):
    """The actual direct guard and operator CLI share a real scratch ledger."""
    admit_mock_direct_http(monkeypatch)
    import asyncio
    import json

    from scripts import n4_settle_unknown as operator
    from src.analysis.adapters.persistence.n4_incremental_store import (
        N4LedgerError,
        settle_terminal_unknown_pessimistically,
    )
    from src.core import processing_authority as processing

    authority, project, engine = await _prepare()
    calls = []
    monkeypatch.setenv(
        "C2PRO_N4_DIRECT_OPENAI_ROUTE",
        '{"provider":"openai","model":"gpt-4.1","context_tokens":100000,'
        '"output_tokens":8192,"input_usd_m":"0.01","output_usd_m":"0.01"}',
    )
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-not-a-real-api-key")
    monkeypatch.setenv("DATABASE_URL", _DSN)

    def transport(request):
        calls.append(request)
        assert json.loads(request.content)["model"] == "gpt-4.1"
        return httpx.Response(200, json={
            "model": "gpt-4.1-2025-04-14",
            "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10},
        })

    async def invoke(route, request, *, key, client):
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as synthetic:
            return await _invoke(route, request, key=key, client=synthetic)

    monkeypatch.setattr(direct, "_invoke", invoke)
    provider = direct.DirectOpenAIN4WindowProvider(max_output_tokens=2048, reservation_usd=Decimal("0.04"))

    async def invoke_cli(cli):
        capsys.readouterr()
        status = await asyncio.to_thread(operator.main, cli)
        output = capsys.readouterr().out
        return status, json.loads(output.strip().splitlines()[-1])

    async def read_state():
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                  {"t": str(authority.tenant_id)})
            state = await operator.snapshot(session, params)
            op = (await session.execute(text("""
                SELECT * FROM public.document_processing_operations WHERE document_id=:d
            """), {"d": authority.document_id})).mappings().one()
            doc = (await session.execute(text("""
                SELECT * FROM public.documents WHERE id=:d
            """), {"d": authority.document_id})).mappings().one()
            return state, dict(op), dict(doc)

    try:
        runner = _runner(engine, provider)
        kwargs = {"authority": authority, "project_id": project, "model_safe_text": _source(),
                  "n2_projection_attested": True}
        first = await runner.run(**kwargs)
        assert len(calls) == 1, (first, capsys.readouterr())
        await runner.run(**kwargs)
        assert len(calls) == 1
        row = await _receipt(authority.tenant_id)
        assert row["status"] == "UNKNOWN" and row["spent_usd"] is None
        assert row["blocked_reason"] == "UNCERTAIN_HOLD"
        assert row["model_name"] == "gpt-4.1"
        assert row["actual_model_name"] == "gpt-4.1-2025-04-14"
        assert row["actual_provider"] == "openai"
        amount = row["reserved_usd"]
        assert amount == Decimal("0.04")
        params = {"tenant": str(authority.tenant_id), "reservation": str(row["reservation_id"])}
        args = ["--tenant", params["tenant"], "--reservation", params["reservation"],
                "--reason", "synthetic operator reconciliation"]
        async with AsyncSession(engine) as session, session.begin():
            terminal = case.startswith("failed")
            await processing.settle(
                session, authority,
                phase=processing.ProcessingPhase.FAILED if terminal else processing.ProcessingPhase.PENDING,
                outcome="fail_retryable" if terminal else "incomplete",
            )
            # Synthetic contradictions only; the operator must reject both the CLI and direct store paths.
            changes = {
                "pending_live_lease": "lease_expires_at=clock_timestamp() AT TIME ZONE 'UTC' + interval '2 hours'",
                "running_live_lease": "phase='RUNNING', lease_expires_at=clock_timestamp() AT TIME ZONE 'UTC' + interval '2 hours'",
                "failed_live_lease": "lease_expires_at=clock_timestamp() AT TIME ZONE 'UTC' + interval '2 hours'",
                "failed_wrong_generation": "generation=generation+1",
                "failed_wrong_fence": "fencing_token=fencing_token+1",
                "failed_wrong_revision": "revision_id=NULL",
            }
            if case in changes:
                await session.execute(text(
                    f"UPDATE public.document_processing_operations SET {changes[case]} WHERE document_id=:d"
                ), {"d": authority.document_id})
        before, op_before, document_before = await read_state()
        assert before["reservation"]["run_status"] == "PARTIAL"
        assert len(before["buckets"]) == 4
        assert {b["scope_kind"] for b in before["buckets"]} == {"TENANT", "PROJECT", "DOCUMENT", "RUN"}
        assert all(b["reserved_usd"] == amount and b["spent_usd"] == 0 for b in before["buckets"])
        assert Decimal(str(before["counter"]["reserved_usd"])) == amount
        assert Decimal(str(before["counter"]["spent_usd"])) == 0

        if case != "failed":
            with pytest.raises(N4LedgerError):
                async with AsyncSession(engine) as session, session.begin():
                    await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                          {"t": str(authority.tenant_id)})
                    await settle_terminal_unknown_pessimistically(
                        session, tenant_id=authority.tenant_id,
                        reservation_id=row["reservation_id"], reason="synthetic terminal check",
                    )
            assert await read_state() == (before, op_before, document_before)

        if case in changes:
            for cli in (args, [*args, "--apply"]):
                status, result = await invoke_cli(cli)
                assert status == 1 and result["status"] == "HOLD"
                assert await read_state() == (before, op_before, document_before)
            assert len(calls) == 1
            return

        status, preview = await invoke_cli(args)
        assert status == 0
        assert preview["mode"] == "dry-run" and Decimal(preview["would_charge_usd"]) == amount
        assert preview["before"] == preview["after"]
        assert await read_state() == (before, op_before, document_before)

        status, applied = await invoke_cli([*args, "--apply"])
        assert status == 0
        assert applied["mode"] == "applied" and Decimal(applied["charged_usd"]) == amount
        after, op_after, document_after = await read_state()
        assert after["reservation"]["status"] == "SETTLED"
        assert after["reservation"]["spent_usd"] == amount
        assert after["reservation"]["run_status"] == "PARTIAL"
        assert after["reservation"]["actual_model_name"] == "gpt-4.1-2025-04-14"
        for b0, b1 in zip(before["buckets"], after["buckets"], strict=True):
            assert b0["scope_kind"] == b1["scope_kind"]
            assert b1["spent_usd"] - b0["spent_usd"] == amount
            assert b1["reserved_usd"] == 0
        assert Decimal(str(after["counter"]["reserved_usd"])) == 0
        assert Decimal(str(after["counter"]["spent_usd"])) == amount
        if terminal:
            assert op_after == op_before  # FAILED/outcome/fencing/timestamps unchanged, no acquisition
            assert op_after["phase"] == "FAILED" and op_after["outcome"] == "fail_retryable"
            assert after["reservation"]["fencing_token"] == before["reservation"]["fencing_token"]
        else:
            assert op_after["phase"] == "PENDING" and op_after["outcome"] == "incomplete"
            assert op_after["generation"] == op_before["generation"]
            assert op_after["fencing_token"] == op_before["fencing_token"] + 1
        assert op_after["attempt_id"] is op_after["owner_token"] is op_after["lease_expires_at"] is None
        assert op_after["heartbeat_at"] is None
        assert document_after == document_before

        status, replay = await invoke_cli([*args, "--apply"])
        assert status == 1 and "UNKNOWN" in replay["reason"]
        assert await read_state() == (after, op_after, document_after)
        assert len(calls) == 1
    finally:
        await engine.dispose()


@pytest.mark.parametrize(("case", "detail"), [
    ("stop", None), ("tool_calls", None),
    ("free", "N4 OpenAI requires exactly one record_window_findings tool call"),
    ("inventory_missing", "N4 v2 missing examined clause references: 1"),
    ("plain_json", "N4 OpenAI requires exactly one record_window_findings tool call"),
    ("fenced_content", "N4 OpenAI requires exactly one record_window_findings tool call"),
    ("missing", "N4 OpenAI requires exactly one record_window_findings tool call"),
    ("length", "N4 OpenAI finish_reason=length: truncated tool arguments"),
    ("wrong_name", "N4 OpenAI tool name/type mismatch"),
    ("multiple", "N4 OpenAI requires exactly one record_window_findings tool call"),
    ("fenced_args", "N4 returned incomplete or invalid JSON"),
    ("domain_shape", "N4 v2 requires examined_clauses array"),
])
async def test_a6e_openai_forced_tool_ledger(monkeypatch, caplog, case, detail):
    admit_mock_direct_http(monkeypatch)
    from src.analysis.domain.n4_window_tool import RECORD_WINDOW_FINDINGS_TOOL

    authority, project, engine = await _prepare()
    model = "gpt-4.1-2025-04-14"
    monkeypatch.setenv("C2PRO_N4_DIRECT_OPENAI_ROUTE", json.dumps({
        "provider": "openai", "model": model, "context_tokens": 100000,
        "output_tokens": 8192, "input_usd_m": "1", "output_usd_m": "8",
    }))
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-not-a-real-api-key")
    calls = []
    secret = "SYNTHETIC_SOURCE_MUST_NOT_BE_LOGGED"
    source = "Clause 5.1 Delivery obligation.\nDelivery is due within 30 days. " + secret
    quote = "Delivery is due within 30 days."

    def transport(request):
        calls.append(request)
        body = json.loads(request.content)
        tool = RECORD_WINDOW_FINDINGS_TOOL
        assert body["tools"] == [{"type": "function", "function": {
            "name": tool["name"], "description": tool["description"], "parameters": tool["input_schema"],
        }}]
        assert body["tool_choice"] == {"type": "function", "function": {"name": tool["name"]}}
        assert body["parallel_tool_calls"] is False
        assert body["model"] == model
        assert "5.1 | Delivery obligation." in body["messages"][-1]["content"]
        assert source in body["messages"][-1]["content"]
        arguments = {
            "window_examined": True, "outstanding_references": [],
            "findings": [{
                "title": "Delivery deadline", "category": "TIME", "risk_reason": "Delivery is due within 30 days.",
                "source_quote": quote, "supporting_quotes": [], "severity_proposed": "MEDIUM",
                "epc_control_id": "EPC-04", "clause_ref": "5.1",
            }],
            "examined_clauses": [{"clause_ref": "5.1", "examined": True, "has_risk": True}],
        }
        if case == "inventory_missing":
            arguments["examined_clauses"] = []
        if case == "domain_shape":
            arguments.pop("examined_clauses")
        encoded = json.dumps(arguments)
        tool_call = {"type": "function", "function": {"name": tool["name"], "arguments": encoded}}
        message = {"content": None, "tool_calls": [tool_call]}
        finish = case if case in ("stop", "tool_calls", "length") else "stop"
        if case in ("free", "plain_json", "fenced_content", "missing"):
            message = {"content": {"free": secret, "plain_json": encoded, "fenced_content": "```json\\n" + encoded + "\\n```", "missing": None}[case]}
        elif case == "wrong_name":
            tool_call["function"]["name"] = secret
        elif case == "multiple":
            message["tool_calls"].append(tool_call)
        elif case == "fenced_args":
            tool_call["function"]["arguments"] = "```json\\n" + encoded + "\\n```"
        return httpx.Response(200, json={
            "model": model, "choices": [{"finish_reason": finish, "message": message}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
        })

    async def invoke(route, request, *, key, client):
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as synthetic:
            return await _invoke(route, request, key=key, client=synthetic)

    monkeypatch.setattr(direct, "_invoke", invoke)
    # The v3 prompt is longer; the conservative 4-tokens-per-char estimate needs
    # a larger synthetic escrow. Runner and provider hold the same reservation.
    provider = direct.DirectOpenAIN4WindowProvider(max_output_tokens=2048, reservation_usd=Decimal("0.06"))
    runner = _runner(engine, provider, reservation=Decimal("0.060000"))
    args = {"authority": authority, "project_id": project, "model_safe_text": source,
            "n2_projection_attested": True}
    try:
        outcome = await runner.run(**args)
        row = await _receipt(authority.tenant_id)
        assert row["status"] == "SETTLED"
        assert row["spent_usd"] == Decimal("0.000500")
        assert row["actual_model_name"] == model and row["actual_provider"] == "openai"
        assert row["blocked_detail"] == detail
        if detail is None:
            assert outcome.status == "COMPLETE" and outcome.examined_windows == 1
            async with AsyncSession(engine) as session, session.begin():
                await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                      {"t": str(authority.tenant_id)})
                claim = await session.scalar(text(
                    "SELECT claim FROM public.n4_candidate_findings WHERE run_id=:r"
                ), {"r": row["run_id"]})
                assert claim["source_quote"] == quote
                assert claim["epc_control_id"] == "EPC-04"
                assert claim["source_evidence_status"] == "EXACT_MODEL_SAFE_MATCH"
        else:
            assert outcome.status == "PARTIAL" and outcome.examined_windows == 0
            assert outcome.persisted_result_windows == 0
            assert outcome.stopped_reason == row["blocked_reason"] == "INVALID_PROVIDER_ENVELOPE"
            assert detail in caplog.text and secret not in caplog.text
            await runner.run(**args)
        assert len(calls) == 1
    finally:
        await engine.dispose()
