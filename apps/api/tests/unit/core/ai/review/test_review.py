"""WP1 offline unit tests. No provider requests leave the process."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
import tiktoken
from pydantic import BaseModel

from src.core.ai.review.contracts import (
    InvalidReviewOutput,
    OutputTruncated,
    ProviderOutcomeUnknown,
    ProviderUsageObservation,
    ReviewReceipt,
    ReviewResult,
    ReviewRoute,
    ReviewTask,
    input_token_delta,
)
from src.core.ai.review.providers import (
    AnthropicReviewProvider,
    GeminiReviewProvider,
    OpenAIReviewProvider,
)
from src.core.ai.review.service import ReviewService
from src.core.ai.review.spend import (
    N4Findings,
    ReplayedReview,
    ReservationGrant,
    ReviewBudgetExceeded,
    ReviewReconciliation,
    SpendRecord,
)
from src.core.ai.review.token_counter import openai_encoding

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def admit_simulated_wire(monkeypatch):
    """Review protocol tests use a fake SDK or an HTTP MockTransport."""
    from src.core.ai.review import providers

    @asynccontextmanager
    async def wire(**_kwargs):
        yield None

    monkeypatch.setattr(providers, "document_wire_guard", wire)


class Output(BaseModel):
    answer: str


def route(provider="openai", model="gpt-4.1-2025-04-14", maximum=128):
    # Synthetic tariffs, NOT vendor prices or production configuration.
    return ReviewRoute(provider, model, 100_000, maximum, Decimal("2"), Decimal("8"))


def request(r, limit=32):
    return {"system_prompt": "Return a structured result.", "user_prompt": "Synthetic clause.",
            "output_schema": Output, "model": r.model, "max_output_tokens": limit}


def test_route_price_and_task_key():
    r = route()
    assert r.charge(100, 25) == Decimal("0.0004")
    assert r.reserve(100, 25) == Decimal("0.000440")
    with pytest.raises(ValueError):
        r.reserve(1, 129)
    with pytest.raises(ValueError):
        r.reserve(100_000, 1)
    t = ReviewTask(uuid4(), uuid4(), "n4", r.model, "v1")
    expected = f"review:{t.run_id}:{t.document_id}:n4:{r.model}:v1"
    assert t.key() == sha256(expected.encode()).hexdigest()
    assert t.key(2) == sha256(f"{expected}:2".encode()).hexdigest()
    assert t.key() != t.key(2)


def test_tokenizer_modern_and_unknown(monkeypatch, caplog):
    assert openai_encoding("gpt-4.1-2025-04-14").name == "o200k_base"
    assert openai_encoding("gpt-4o").name == "o200k_base"
    assert openai_encoding("gpt-5").name == "o200k_base"

    def unknown(_model):
        raise KeyError("unrecognized")

    monkeypatch.setattr(tiktoken, "encoding_for_model", unknown)
    openai_encoding.cache_clear()
    # gpt-6.* is explicitly mapped: no KeyError path, no warning.
    assert openai_encoding("gpt-6.2-sol").name == "o200k_base"
    assert "review_tokenizer_fallback" not in caplog.text
    # An unmapped model still falls back, with a single warning.
    assert openai_encoding("acme-unknown-1").name == "o200k_base"
    assert "review_tokenizer_fallback" in caplog.text
    assert caplog.records[-1].model == "acme-unknown-1"
    openai_encoding.cache_clear()


@pytest.mark.parametrize("estimated,billed,expected", [(85, 100, "-0.15"), (115, 100, "0.15")])
def test_accuracy_metric(estimated, billed, expected):
    assert input_token_delta(estimated, billed) == Decimal(expected)


@pytest.mark.asyncio
@pytest.mark.parametrize("finish", ["stop", "length", "refusal", "invalid", "unknown"])
async def test_openai_responses(finish):
    r = route()
    requests = []

    def respond(req):
        requests.append(req)
        assert req.url.path == "/v1/responses"
        body = json.loads(req.content)
        assert body["model"] == r.model
        assert body["max_output_tokens"] == 32
        assert body["store"] is False
        fmt = body["text"]["format"]
        assert fmt["type"] == "json_schema" and fmt["strict"] is True
        assert fmt["schema"]["additionalProperties"] is False
        content = {"type": "output_text", "text": '{"answer":"ok"}'}
        if finish == "refusal":
            content = {"type": "refusal", "refusal": "no"}
        elif finish == "invalid":
            content = {"type": "output_text", "text": '{"wrong":1}'}
        body = {
            "id": "resp_mock", "model": r.model,
            "status": "incomplete" if finish == "length" else "completed",
            "incomplete_details": {"reason": "max_output_tokens"} if finish == "length" else None,
            "usage": {"input_tokens": 40, "output_tokens": 10},
            "output": [{"type": "message", "content": [content]}],
        }
        if finish == "unknown":
            del body["usage"]
        return httpx.Response(200, json=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenAIReviewProvider(client, r)
        estimated = await provider.count_tokens(**request(r))
        assert estimated > 0 and not requests
        if finish == "stop":
            result = await provider.review(**request(r))
            assert result.output.answer == "ok"
            assert result.receipt.input_tokens == 40
            assert result.receipt.output_tokens == 10
            assert result.receipt.cost_usd == r.charge(40, 10)
            assert result.receipt.finish_reason == "stop"
        else:
            error = {
                "length": OutputTruncated, "refusal": InvalidReviewOutput,
                "invalid": InvalidReviewOutput, "unknown": ProviderOutcomeUnknown,
            }[finish]
            with pytest.raises(error) as exc:
                await provider.review(**request(r))
            if finish != "unknown":
                assert exc.value.receipt.cost_usd == r.charge(40, 10)
        assert len(requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("truncated", [False, True])
async def test_anthropic_mock_sdk(truncated):
    r = route("anthropic", "claude-test")
    client = SimpleNamespace(messages=SimpleNamespace(
        count_tokens=AsyncMock(return_value=SimpleNamespace(input_tokens=42)),
        create=AsyncMock(return_value=SimpleNamespace(
            id="msg_mock", model=r.model,
            stop_reason="max_tokens" if truncated else "tool_use",
            usage=SimpleNamespace(input_tokens=42, output_tokens=10),
            content=[SimpleNamespace(type="tool_use", name="record_review",
                                     input={"answer": "ok"})],
        )),
    ))
    client.base_url = "https://api.anthropic.com"
    client.api_key = "synthetic-fixture"
    client.with_options = lambda **_options: client
    provider = AnthropicReviewProvider(client, r)
    assert await provider.count_tokens(**request(r)) == 42
    count_call = client.messages.count_tokens.call_args.kwargs
    assert count_call["model"] == r.model and count_call["tools"]
    if truncated:
        with pytest.raises(OutputTruncated) as exc:
            await provider.review(**request(r))
        assert exc.value.receipt.finish_reason == "length"
    else:
        result = await provider.review(**request(r))
        assert result.output.answer == "ok"
        assert result.receipt.cost_usd == r.charge(42, 10)
    assert client.messages.create.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("truncated", [False, True])
async def test_gemini_mock_rest(truncated):
    r = route("gemini", "gemini-test")
    paths = []

    def respond(req):
        paths.append(req.url.path)
        body = json.loads(req.content)
        if req.url.path.endswith(":countTokens"):
            assert body["generateContentRequest"]["generationConfig"]["responseJsonSchema"]
            return httpx.Response(200, json={"totalTokens": 43})
        assert req.url.path.endswith(":generateContent")
        assert body["generationConfig"]["maxOutputTokens"] == 32
        return httpx.Response(200, json={
            "responseId": "gem_mock", "modelVersion": r.model,
            "usageMetadata": {"promptTokenCount": 43, "candidatesTokenCount": 9,
                              "thoughtsTokenCount": 3},
            "candidates": [{"finishReason": "MAX_TOKENS" if truncated else "STOP",
                            "content": {"parts": [{"text": '{"answer":"ok"}'}]}}],
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = GeminiReviewProvider(client, r)
        assert await provider.count_tokens(**request(r)) == 43
        if truncated:
            with pytest.raises(OutputTruncated):
                await provider.review(**request(r))
        else:
            result = await provider.review(**request(r))
            assert result.output.answer == "ok"
            assert result.receipt.cost_usd == r.charge(43, 12)
        assert len(paths) == 2


class FakeLedger:
    """Test double for the port; not a second application ledger."""

    def __init__(self, budget=Decimal("1")):
        self.budget = budget
        self.records = {}
        self.charges = 0
        self.holds = 0
        self.events = []
        self.lock = asyncio.Lock()

    async def lookup(self, task, attempt):
        return self.records.get(task.key(attempt))

    async def reserve(self, task, attempt, maximum_usd):
        async with self.lock:
            self.events.append(("reserve", attempt, maximum_usd))
            key = task.key(attempt)
            if key in self.records:
                return ReservationGrant(self.records[key], True)
            if maximum_usd > self.budget:
                raise ReviewBudgetExceeded()
            self.budget -= maximum_usd
            self.holds += 1
            rec = SpendRecord(uuid4(), key, "RESERVED", maximum_usd)
            self.records[key] = rec
            return ReservationGrant(rec, False)

    async def settle(self, task, attempt, grant, *, receipt, findings=None, failure_reason=None, observed_usage=None):
        self.events.append(("settle", attempt))
        if receipt is None:
            record = replace(grant.record, status="UNKNOWN", blocked_reason="UNCERTAIN_HOLD", observed_usage=observed_usage)
        else:
            self.charges += 1
            self.budget += grant.record.reserved_usd - receipt.cost_usd
            if receipt.cost_usd > grant.record.reserved_usd:
                findings, failure_reason = None, "ATTEMPT_ESCROW_EXCEEDED"
            record = replace(grant.record, status="SETTLED", spent_usd=receipt.cost_usd,
                             findings=findings, blocked_reason=failure_reason)
        self.records[task.key(attempt)] = record
        return record


def map_findings(value):
    return N4Findings(({"finding_key": "a" * 64, "source_refs": ["synthetic"],
                        "claim": {"answer": value.answer}},))


class FakeProvider:
    def __init__(self, ledger, finishes, maximum=128):
        self.route = route(maximum=maximum)
        self.ledger = ledger
        self.finishes = list(finishes)
        self.limits = []
        self.count_calls = 0

    async def count_tokens(self, **_kwargs):
        self.count_calls += 1
        await asyncio.sleep(0)
        return 40

    async def review(self, **kwargs):
        self.limits.append(kwargs["max_output_tokens"])
        assert self.ledger.events[-1][0] == "reserve"
        finish = self.finishes.pop(0)
        await asyncio.sleep(0)
        if finish == "unknown":
            raise ProviderOutcomeUnknown()
        receipt = ReviewReceipt("openai", self.route.model, 40, 10,
                                self.route.charge(40, 10), finish, 1)
        if finish == "length":
            raise OutputTruncated(receipt)
        return ReviewResult(Output(answer="ok"), receipt)


def service_case(finishes, *, budget=Decimal("1"), maximum=128):
    ledger = FakeLedger(budget)
    provider = FakeProvider(ledger, finishes, maximum)
    service = ReviewService(provider, ledger)
    task = ReviewTask(uuid4(), uuid4(), "n4", provider.route.model, "v1")
    args = dict(task=task, map_findings=map_findings, **request(provider.route))
    del args["model"]
    return service, ledger, provider, args


@pytest.mark.asyncio
async def test_idempotent_replay_one_charge(caplog):
    service, ledger, provider, args = service_case(["stop"])
    with caplog.at_level("INFO"):
        first = await service.execute(**args)
    assert first.output.answer == "ok"
    replay = await service.execute(**args)
    assert isinstance(replay, ReplayedReview)
    assert replay.record.findings == map_findings(first.output)
    assert provider.limits == [32] and provider.count_calls == 1
    assert ledger.charges == ledger.holds == 1
    log = next(r for r in caplog.records if r.message == "review_provider_call")
    assert log.actual_input_tokens == 40 and log.estimated_input_tokens == 40
    assert log.idempotency_key == args["task"].key()
    assert args["user_prompt"] not in caplog.text


@pytest.mark.asyncio
async def test_concurrent_replay_one_charge():
    service, ledger, provider, args = service_case(["stop"])
    results = await asyncio.gather(service.execute(**args), service.execute(**args))
    assert any(isinstance(result, ReviewResult) for result in results)
    assert provider.limits == [32] and ledger.charges == ledger.holds == 1


@pytest.mark.asyncio
async def test_truncation_one_reserved_retry_then_replay():
    service, ledger, provider, args = service_case(["length", "stop"])
    result = await service.execute(**args)
    assert result.output.answer == "ok"
    assert provider.limits == [32, 64]
    assert ledger.charges == ledger.holds == 2
    assert [event[:2] for event in ledger.events] == [
        ("reserve", 1), ("settle", 1), ("reserve", 2), ("settle", 2),
    ]
    replay = await service.execute(**args)
    assert isinstance(replay, ReplayedReview)
    assert replay.record.key == args["task"].key(2)
    assert provider.limits == [32, 64] and ledger.charges == 2


@pytest.mark.asyncio
async def test_truncation_terminal_and_model_maximum():
    service, ledger, provider, args = service_case(["length", "length"], maximum=48)
    with pytest.raises(OutputTruncated):
        await service.execute(**args)
    assert provider.limits == [32, 48] and ledger.charges == 2
    replay = await service.execute(**args)
    assert isinstance(replay, ReviewReconciliation)
    assert provider.limits == [32, 48]
    service, ledger, provider, args = service_case(["length"], maximum=32)
    with pytest.raises(OutputTruncated):
        await service.execute(**args)
    assert provider.limits == [32] and ledger.charges == 1


@pytest.mark.asyncio
async def test_no_credit_before_generation():
    service, ledger, provider, args = service_case(["stop"], budget=Decimal("0"))
    with pytest.raises(ReviewBudgetExceeded):
        await service.execute(**args)
    assert provider.limits == [] and ledger.charges == ledger.holds == 0


@pytest.mark.asyncio
async def test_retry_no_credit_after_first_receipt():
    service, ledger, provider, args = service_case(["length"], budget=Decimal("0.000370"))
    with pytest.raises(ReviewBudgetExceeded):
        await service.execute(**args)
    assert provider.limits == [32] and ledger.charges == ledger.holds == 1


@pytest.mark.asyncio
async def test_unknown_does_not_repeat_or_release_hold():
    service, ledger, provider, args = service_case(["unknown"])
    first = await service.execute(**args)
    assert isinstance(first, ReviewReconciliation)
    assert first.record.status == "UNKNOWN" and first.record.spent_usd is None
    assert await service.execute(**args) == first
    assert provider.limits == [32] and provider.count_calls == 1
    assert ledger.charges == 0 and ledger.holds == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("model_field", [{}, {"modelVersion": None}, {"modelVersion": "other-model"}])
async def test_gemini_unverified_model_never_prices_or_replays(model_field, caplog):
    r = route("gemini", "gemini-test")
    paths = []

    def respond(req):
        paths.append(req.url.path)
        if req.url.path.endswith(":countTokens"):
            return httpx.Response(200, json={"totalTokens": 43})
        return httpx.Response(200, json={
            **model_field, "responseId": "gem_mock",
            "usageMetadata": {"promptTokenCount": 43, "candidatesTokenCount": 9,
                              "thoughtsTokenCount": 3},
            "candidates": [{"finishReason": "STOP",
                            "content": {"parts": [{"text": '{"answer":"ok"}'}]}}],
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = GeminiReviewProvider(client, r)
        ledger = FakeLedger()
        task = ReviewTask(uuid4(), uuid4(), "n4", r.model, "v1")
        args = {"task": task, "system_prompt": "synthetic system",
                "user_prompt": "synthetic user", "output_schema": Output,
                "max_output_tokens": 32, "map_findings": map_findings}
        service = ReviewService(provider, ledger)
        with caplog.at_level("INFO"):
            first = await service.execute(**args)
        assert isinstance(first, ReviewReconciliation)
        assert first.record.status == "UNKNOWN"
        assert first.record.reserved_usd == r.reserve(43, 32)
        assert first.record.spent_usd is None and first.record.findings is None
        assert first.record.observed_usage == ProviderUsageObservation(
            "gemini", model_field.get("modelVersion"), 43, 12, "gem_mock",
        )
        log = next(rec for rec in caplog.records if rec.message == "review_provider_call")
        assert log.cost_usd is None and log.actual_input_tokens == 43
        assert log.observed_model == model_field.get("modelVersion")
        assert await service.execute(**args) == first
        assert len(paths) == 2 and ledger.charges == 0 and ledger.holds == 1


def _tiered_route():
    # Requested long-context rates; synthetic short rates for this offline test.
    return ReviewRoute(
        "openai", "gpt-6.2-sol", 1_000_000, 8192, Decimal("2"), Decimal("8"),
        long_context_threshold_tokens=272_000,
        long_input_usd_m=Decimal("4.00"), long_output_usd_m=Decimal("15.00"),
    )


@pytest.mark.parametrize(("inputs", "charge", "reserved"), [
    (100_000, "0.208", "0.228800"),
    (272_000, "0.552", "0.607200"),
    (272_001, "1.103004", "1.213305"),
    (300_000, "1.215", "1.336500"),
])
def test_long_context_prices_use_input_tokens_not_total(inputs, charge, reserved):
    r = _tiered_route()
    assert r.charge(inputs, 1000) == Decimal(charge)
    assert r.reserve(inputs, 1000) == Decimal(reserved)


@pytest.mark.parametrize("changes", [
    {"long_context_threshold_tokens": None},
    {"long_input_usd_m": None},
    {"long_output_usd_m": None},
    {"long_context_threshold_tokens": True},
    {"long_context_threshold_tokens": 0},
    {"long_context_threshold_tokens": 1_000_000},
    {"long_input_usd_m": Decimal("0")},
    {"long_output_usd_m": Decimal("NaN")},
])
def test_long_context_prices_fail_closed_for_invalid_tier(changes):
    with pytest.raises(ValueError):
        replace(_tiered_route(), **changes)


@pytest.mark.asyncio
@pytest.mark.parametrize(("inputs", "charge", "reserved"), [
    (100_000, "0.208", "0.228800"),
    (300_000, "1.215", "1.336500"),
])
async def test_long_context_service_reserves_and_charges_the_matching_tier(inputs, charge, reserved, monkeypatch):
    r = _tiered_route()
    ledger = FakeLedger(budget=Decimal("3"))

    def respond(_req):
        return httpx.Response(200, json={
            "id": "synthetic-tier",
            "model": r.model,
            "status": "completed",
            "usage": {"input_tokens": inputs, "output_tokens": 1000},
            "output": [{"type": "message", "content": [
                {"type": "output_text", "text": '{"answer":"ok"}'},
            ]}],
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenAIReviewProvider(client, r)
        monkeypatch.setattr(provider, "count_tokens", AsyncMock(return_value=inputs))
        task = ReviewTask(uuid4(), uuid4(), "n4", r.model, "v1")
        args = dict(task=task, map_findings=map_findings, **request(r, 1000))
        del args["model"]
        result = await ReviewService(provider, ledger).execute(**args)
    assert isinstance(result, ReviewResult)
    assert result.receipt.cost_usd == Decimal(charge)
    assert ledger.events[0] == ("reserve", 1, Decimal(reserved))
    record = ledger.records[task.key()]
    assert record.status == "SETTLED"
    assert record.reserved_usd == Decimal(reserved) and record.spent_usd == Decimal(charge)
    assert ledger.charges == ledger.holds == 1


@pytest.mark.asyncio
async def test_cancellation_mid_provider_marks_unknown_before_propagating(monkeypatch):
    service, ledger, provider, args = service_case([])
    entered = asyncio.Event()
    release = asyncio.Event()

    async def review(**_kwargs):
        assert ledger.records[args["task"].key()].status == "RESERVED"
        entered.set()
        await release.wait()

    mocked = AsyncMock(side_effect=review)
    monkeypatch.setattr(provider, "review", mocked)
    job = asyncio.create_task(service.execute(**args))
    await asyncio.wait_for(entered.wait(), 1)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    record = ledger.records[args["task"].key()]
    assert record.status == "UNKNOWN" and record.spent_usd is None
    assert (await service.execute(**args)).record == record
    assert mocked.await_count == 1
    assert ledger.charges == 0 and ledger.holds == 1


class SimulatedInterrupt(BaseException):
    pass


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [RuntimeError, SimulatedInterrupt, asyncio.CancelledError])
async def test_escaping_provider_error_marks_unknown_and_reraises_original(error_type, monkeypatch):
    service, ledger, provider, args = service_case([])
    error = error_type("private synthetic provider error")
    monkeypatch.setattr(provider, "review", AsyncMock(side_effect=error))
    with pytest.raises(error_type) as caught:
        await service.execute(**args)
    assert caught.value is error
    assert ledger.records[args["task"].key()].status == "UNKNOWN"
    assert ledger.charges == 0 and ledger.holds == 1


@pytest.mark.asyncio
async def test_unknown_cleanup_failure_logs_only_key_and_preserves_original(caplog, monkeypatch):
    service, ledger, provider, args = service_case([])
    original = SimulatedInterrupt("private synthetic provider error")
    monkeypatch.setattr(provider, "review", AsyncMock(side_effect=original))
    failed_settle = AsyncMock(side_effect=RuntimeError("private synthetic ledger error"))
    monkeypatch.setattr(ledger, "settle", failed_settle)
    with pytest.raises(SimulatedInterrupt) as caught:
        await service.execute(**args)
    assert caught.value is original
    failed_settle.assert_awaited_once()
    assert ledger.records[args["task"].key()].status == "RESERVED"
    log = next(r for r in caplog.records if r.message == "review_reservation_unknown_failed")
    assert log.idempotency_key == args["task"].key()
    assert log.exc_info is None and not log.args
    assert "private synthetic" not in caplog.text
    assert not hasattr(log, "model") and not hasattr(log, "document_id")


@pytest.mark.asyncio
async def test_interruption_during_settlement_attempts_unknown(monkeypatch):
    service, ledger, provider, args = service_case(["stop"])
    settle = ledger.settle
    original = SimulatedInterrupt("synthetic commit interrupted")

    async def interrupt_once(*a, **kw):
        if kw.get("receipt") is not None:
            raise original
        return await settle(*a, **kw)

    mocked = AsyncMock(side_effect=interrupt_once)
    monkeypatch.setattr(ledger, "settle", mocked)
    with pytest.raises(SimulatedInterrupt) as caught:
        await service.execute(**args)
    assert caught.value is original
    assert ledger.records[args["task"].key()].status == "UNKNOWN"
    assert mocked.await_count == 2
    assert provider.limits == [32] and ledger.charges == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("final_status", ["SETTLED", "UNKNOWN"])
async def test_failed_cleanup_does_not_log_false_orphan_when_commit_exists(final_status, caplog, monkeypatch):
    service, ledger, provider, args = service_case([])
    original = SimulatedInterrupt("private synthetic provider interrupt")
    monkeypatch.setattr(provider, "review", AsyncMock(side_effect=original))
    settle = ledger.settle

    async def commit_then_fail(*a, **kw):
        result = await settle(*a, **kw)
        ledger.records[args["task"].key()] = replace(result, status=final_status)
        raise RuntimeError("private synthetic connection failure after commit")

    monkeypatch.setattr(ledger, "settle", AsyncMock(side_effect=commit_then_fail))
    with pytest.raises(SimulatedInterrupt) as caught:
        await service.execute(**args)
    assert caught.value is original
    assert ledger.records[args["task"].key()].status == final_status
    assert not any(r.message == "review_reservation_unknown_failed" for r in caplog.records)


@pytest.mark.asyncio
async def test_cleanup_and_lookup_failure_keeps_original_and_logs_key(caplog, monkeypatch):
    service, ledger, provider, args = service_case([])
    original = SimulatedInterrupt("private synthetic provider interrupt")
    lookup = ledger.lookup

    async def lookup_before_call_only(task, attempt):
        if provider.review.await_count:
            raise RuntimeError("private synthetic lookup failure")
        return await lookup(task, attempt)

    monkeypatch.setattr(provider, "review", AsyncMock(side_effect=original))
    monkeypatch.setattr(ledger, "lookup", AsyncMock(side_effect=lookup_before_call_only))
    monkeypatch.setattr(ledger, "settle", AsyncMock(side_effect=RuntimeError("private synthetic cleanup failure")))
    with pytest.raises(SimulatedInterrupt) as caught:
        await service.execute(**args)
    assert caught.value is original
    event = next(r for r in caplog.records if r.message == "review_reservation_unknown_failed")
    assert event.idempotency_key == args["task"].key()
    assert event.exc_info is None
    assert "private synthetic" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_type", [True, False])
async def test_mapper_failure_settles_receipt_without_findings(invalid_type):
    service, ledger, provider, args = service_case(["stop"])

    def bad_mapping(_output):
        if invalid_type:
            return []
        raise ValueError("synthetic invalid mapping")

    args["map_findings"] = bad_mapping
    result = await service.execute(**args)
    assert isinstance(result, ReviewReconciliation)
    assert result.record.status == "SETTLED"
    assert result.record.findings is None
    assert result.record.blocked_reason == "INVALID_PROVIDER_ENVELOPE"
    assert provider.limits == [32] and ledger.charges == 1
