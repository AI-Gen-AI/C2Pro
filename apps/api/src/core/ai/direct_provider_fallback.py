"""Governed direct-provider fallback: no gateway, proxy, or OpenRouter.

This is the shared provider adapter for *already anonymized* LLM text.
Disabled unless explicitly configured and passed a durable reservation bound.
It never retries an ambiguous billable attempt or accepts a partial response.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx
import structlog

from src.analysis.domain.n4_compact_window_response import (
    N4_WINDOW_PROMPT_VERSION,
    N4WindowContractError,
)
from src.analysis.domain.n4_window_tool import RECORD_WINDOW_FINDINGS_TOOL
from src.core.ai.document_egress import document_wire_guard
from src.core.ai.document_egress_policy import EgressBlocked
from src.core.ai.llm_client import LLMPartialGenerationError, LLMRequest, LLMResponse

logger = structlog.get_logger(__name__)
_MODEL_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{1,100}$")


class FallbackUnavailable(RuntimeError):
    """No approved direct provider remains with a verified cost ceiling."""


class ProviderUsageUnknown(RuntimeError):
    """The previous request may have been billed; operator reconciliation required."""

    def __init__(
        self, message: str, *, model: str | None = None,
        actual_provider: str | None = None, input_tokens: int | None = None,
        output_tokens: int | None = None, provider_request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.model = model
        self.actual_provider = actual_provider
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.provider_request_id = provider_request_id
        self.cost_usd: Decimal | None = None


class ProviderRejected(RuntimeError):
    """The request was explicitly rejected before any generation took place."""

    def __init__(self, provider: str, status: int, reason: str) -> None:
        super().__init__(f"{provider}: provider rejected ({status}, {reason})")
        self.provider = provider
        self.status = status
        self.reason = reason


@dataclass(frozen=True)
class DirectRoute:
    provider: str
    model: str
    context_tokens: int
    output_tokens: int
    input_usd_m: Decimal
    output_usd_m: Decimal

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DirectRoute:
        if data.get("provider") not in {"openai", "gemini"}:
            raise ValueError("Only direct OpenAI and Gemini providers are supported")
        model = data.get("model")
        if not isinstance(model, str) or not _MODEL_ID.fullmatch(model):
            raise ValueError("Unapproved or malformed provider model ID")
        # Model and cost assumptions must be supplied explicitly by Ops after
        # verification against the specific provider account.
        route = cls(
            provider=data["provider"],
            model=model,
            context_tokens=int(data["context_tokens"]),
            output_tokens=int(data["output_tokens"]),
            input_usd_m=Decimal(str(data["input_usd_m"])),
            output_usd_m=Decimal(str(data["output_usd_m"])),
        )
        if not (8192 <= route.context_tokens <= 2_000_000):
            raise ValueError("Context capacity is not verified")
        if not (1024 <= route.output_tokens <= 131_072):
            raise ValueError("Output capacity is not verified")
        if any(not x.is_finite() or x <= 0 for x in (route.input_usd_m, route.output_usd_m)):
            raise ValueError("Provider price must be a positive finite number")
        return route


def approved_routes(raw: str | None) -> tuple[DirectRoute, ...]:
    if not raw:
        return ()
    data = json.loads(raw)
    if not isinstance(data, list) or not 1 <= len(data) <= 2:
        raise ValueError("Expected one or two approved direct provider routes")
    routes = tuple(DirectRoute.from_dict(x) for x in data)
    if len({route.provider for route in routes}) != len(routes):
        raise ValueError("Fallback must use distinct direct providers")
    return routes


def safe_initial_fallback(error: Exception) -> bool:
    """Only explicit, non-billable provider rejection authorizes a new call."""
    import anthropic

    if isinstance(error, anthropic.AuthenticationError):
        return True
    if isinstance(error, anthropic.APIStatusError) and error.status_code == 402:
        return True
    if isinstance(error, anthropic.RateLimitError):
        return True
    if isinstance(error, anthropic.BadRequestError):
        response = getattr(error, "response", None)
        body = getattr(response, "text", "") if response is not None else ""
        # An arbitrary 400 might represent a malformed source or a model
        # mismatch. Require an explicit account/billing rejection.
        return any(
            indicator in body.lower()
            for indicator in ("credit balance", "insufficient credits", "insufficient_quota")
        )
    return False


def _cost(route: DirectRoute, input_tokens: int, output_tokens: int) -> Decimal:
    return (
        Decimal(input_tokens) * route.input_usd_m
        + Decimal(output_tokens) * route.output_usd_m
    ) / Decimal(1_000_000)


def _n4_openai_tool_config() -> dict[str, Any]:
    tool = RECORD_WINDOW_FINDINGS_TOOL
    return {
        "tools": [{"type": "function", "function": {
            "name": tool["name"], "description": tool["description"], "parameters": tool["input_schema"],
        }}],
        "tool_choice": {"type": "function", "function": {"name": tool["name"]}},
        "parallel_tool_calls": False,
    }


class N4DirectEnvelopeError(LLMPartialGenerationError, N4WindowContractError):
    """Invalid forced-tool response with verified, already-billed token usage."""


def _n4_openai_arguments(payload: dict[str, Any]) -> str:
    # Never consult message.content; only the named, single forced function.
    choices = payload.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise N4WindowContractError("N4 OpenAI requires exactly one completion")
    choice = choices[0]
    if choice.get("finish_reason") == "length":
        raise N4WindowContractError("N4 OpenAI finish_reason=length: truncated tool arguments")
    if choice.get("finish_reason") not in ("stop", "tool_calls"):
        raise N4WindowContractError("N4 OpenAI requires complete stop/tool_calls finish")
    message = choice.get("message")
    calls = message.get("tool_calls") if isinstance(message, dict) else None
    if not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict):
        raise N4WindowContractError("N4 OpenAI requires exactly one record_window_findings tool call")
    function = calls[0].get("function")
    if (calls[0].get("type") != "function" or not isinstance(function, dict)
            or function.get("name") != RECORD_WINDOW_FINDINGS_TOOL["name"]):
        raise N4WindowContractError("N4 OpenAI tool name/type mismatch")
    raw_arguments = function.get("arguments")
    if not isinstance(raw_arguments, str):
        raise N4WindowContractError("N4 returned incomplete or invalid JSON")
    try:
        arguments = json.loads(raw_arguments)
    except (ValueError, TypeError) as exc:
        raise N4WindowContractError("N4 returned incomplete or invalid JSON") from exc
    if not isinstance(arguments, dict):
        raise N4WindowContractError("N4 output must be a JSON object")
    # Match the Anthropic v2 boundary: never fall back to the legacy parser
    # because the provider omitted the transport-owned version marker.
    arguments["prompt_version"] = N4_WINDOW_PROMPT_VERSION
    return json.dumps(arguments, ensure_ascii=False, separators=(",", ":"))


def _estimate_max_charge(route: DirectRoute, request: LLMRequest) -> Decimal:
    # Conservative character-count estimate is NOT a replacement for
    # provider token accounting: add safety margin, refuse oversize input.
    input_characters = sum(len(str(m.get("content") or "")) for m in request.messages)
    input_characters += len(request.system or "")
    tool_tokens = 0
    if route.provider == "openai" and bool((request.metadata or {}).get("n4_incremental_window")):
        # Count losslessly serialized tool schema, choice and framing conservatively
        # at one token per byte, in addition to the existing source allowance.
        tool_tokens = len(json.dumps(_n4_openai_tool_config(), ensure_ascii=True).encode("utf-8"))
    estimated_input = max(1, input_characters * 4 + 2048 + tool_tokens)
    if estimated_input + request.max_tokens > route.context_tokens:
        raise FallbackUnavailable("Full source exceeds verified fallback context")
    if request.max_tokens > route.output_tokens:
        raise FallbackUnavailable("Requested output exceeds verified fallback capacity")
    return _cost(route, estimated_input, request.max_tokens) * Decimal("1.25")


def _uncertain_response(
    provider: str, response: httpx.Response, reason: str,
) -> tuple[ProviderUsageUnknown, bool]:
    """Retain observed facts without pricing an unverified model or partial usage."""
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    openai = provider == "openai"
    usage = payload.get("usage" if openai else "usageMetadata")
    if not isinstance(usage, dict):
        usage = {}

    def token(name: str) -> int | None:
        value = usage.get(name)
        return value if type(value) is int and value >= 0 else None

    def identifier(value: Any) -> str | None:
        return value if isinstance(value, str) and 0 < len(value) <= 128 and value.strip() else None

    completion = identifier(payload.get("id" if openai else "responseId"))
    input_tokens = token("prompt_tokens" if openai else "promptTokenCount")
    output_tokens = token("completion_tokens" if openai else "candidatesTokenCount")
    observed_execution = completion is not None or any(
        count is not None and count > 0 for count in (input_tokens, output_tokens)
    )
    return ProviderUsageUnknown(
        reason, actual_provider=provider, model=identifier(payload.get("model" if openai else "modelVersion")),
        input_tokens=input_tokens, output_tokens=output_tokens,
        provider_request_id=identifier(response.headers.get("x-request-id")) or completion,
    ), observed_execution


def _rejection(status: int, provider: str, response: httpx.Response) -> ProviderRejected | ProviderUsageUnknown:
    # Never log the body: providers can echo source content. Text is consulted
    # solely for classifying whether the rejected call could be billed.
    text = response.text[:350].lower()
    if status == 429:
        uncertain, observed_execution = _uncertain_response(
            provider, response, f"{provider}: HTTP 429 with observed usage; reconciliation required",
        )
        if observed_execution:
            return uncertain
    if status in (401, 402, 403, 429):
        return ProviderRejected(provider, status, "credential_or_quota")
    if status == 400 and any(
        marker in text for marker in ("insufficient_quota", "credit balance", "billing")
    ):
        return ProviderRejected(provider, status, "billing_rejected")
    return _uncertain_response(
        provider, response, f"{provider}: HTTP {status}; usage must be reconciled",
    )[0]


def _read_response(
    route: DirectRoute, payload: dict[str, Any], *, n4_openai: bool = False,
) -> tuple[str, int, int, str]:
    text: Any
    if route.provider == "openai":
        choices = payload.get("choices") or []
        if n4_openai:
            # Envelope validity is checked separately AFTER verified usage is
            # priced. Missing tool calls are not unknown financial exposure.
            text, reason = "", ""
        else:
            if len(choices) != 1:
                raise ProviderUsageUnknown("OpenAI response has no single attributable completion")
            choice = choices[0]
            text = (choice.get("message") or {}).get("content")
            reason = str(choice.get("finish_reason") or "")
        usage = payload.get("usage") or {}
        input_tokens = usage.get("prompt_tokens")
        output_tokens = usage.get("completion_tokens")
    else:
        choices = payload.get("candidates") or []
        if len(choices) != 1:
            raise ProviderUsageUnknown("Gemini response has no single attributable completion")
        choice = choices[0]
        text = "".join(
            part.get("text", "")
            for part in (choice.get("content") or {}).get("parts", [])
            if isinstance(part, dict)
        )
        reason = str(choice.get("finishReason") or "")
        usage = payload.get("usageMetadata") or {}
        input_tokens = usage.get("promptTokenCount")
        # Gemini reasoning/thinking tokens can be billed as output even when
        # they do not appear in the text candidate.
        candidates = usage.get("candidatesTokenCount")
        thoughts = usage.get("thoughtsTokenCount", 0)
        output_tokens = (
            candidates + thoughts
            if type(candidates) is int and type(thoughts) is int and thoughts >= 0
            else None
        )
    if (
        (not n4_openai and (not isinstance(text, str) or not text.strip()))
        or type(input_tokens) is not int or type(output_tokens) is not int
        or input_tokens <= 0 or output_tokens < 0
    ):
        raise ProviderUsageUnknown("Provider output or token usage is missing")
    return text, input_tokens, output_tokens, reason


async def _invoke(
    route: DirectRoute,
    request: LLMRequest,
    *,
    key: str,
    client: httpx.AsyncClient,
) -> LLMResponse:
    n4_openai = route.provider == "openai" and bool((request.metadata or {}).get("n4_incremental_window"))
    if route.provider == "openai":
        url = "https://api.openai.com/v1/chat/completions"
        headers = {"Authorization": f"Bearer {key}"}
        messages = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        messages.extend(request.messages)
        body = {
            "model": route.model,
            "messages": messages,
            "max_completion_tokens": request.max_tokens,
            "temperature": request.temperature,
        }
        if n4_openai:
            body["store"] = False
            body.update(_n4_openai_tool_config())
    else:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{route.model}:generateContent"
        headers = {"x-goog-api-key": key}
        body = {
            "contents": [
                {"role": "user", "parts": [{"text": str(msg.get("content") or "")}]}
                for msg in request.messages
            ],
            "generationConfig": {
                "maxOutputTokens": request.max_tokens,
                "temperature": request.temperature,
            },
        }
        if request.system:
            body["systemInstruction"] = {"parts": [{"text": request.system}]}
    store = body.get("store")
    if store is not None and not isinstance(store, bool):
        raise EgressBlocked()
    began = time.monotonic()
    try:
        async with document_wire_guard(
            endpoint=url, model=route.model, credential=key, store=store,
        ):
            response = await client.post(url, headers=headers, json=body)
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        # A timeout AFTER sending a request is not proof of zero provider usage.
        raise ProviderUsageUnknown(f"{route.provider}: ambiguous network failure") from exc
    if not 200 <= response.status_code < 300:
        raise _rejection(response.status_code, route.provider, response)
    try:
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid provider response")
        if (
            route.provider == "openai" and (request.metadata or {}).get("n4_incremental_window")
            and data.get("model") != route.model
        ):
            raise ProviderUsageUnknown("N4 observed model does not match the reserved model")
        content, input_tokens, output_tokens, stop = _read_response(route, data, n4_openai=n4_openai)
    except (ProviderUsageUnknown, ValueError, TypeError, KeyError) as exc:
        raise _uncertain_response(
            route.provider, response, "Provider success lacked verified N4 model or token/content data",
        )[0] from exc

    billed = _cost(route, input_tokens, output_tokens)
    if n4_openai:
        try:
            content = _n4_openai_arguments(data)
        except N4WindowContractError as exc:
            raise N4DirectEnvelopeError(
                str(exc), model=route.model, input_tokens=input_tokens,
                output_tokens=output_tokens, cost_usd=float(billed), actual_provider=route.provider,
            ) from None
    elif stop not in (("stop",) if route.provider == "openai" else ("STOP",)):
        raise LLMPartialGenerationError(
            "Direct-provider output incomplete; no generated analysis may be trusted",
            model=route.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=float(billed),
        )
    if (request.metadata or {}).get("full_source_analysis"):
        try:
            json.loads(content)
        except (ValueError, TypeError) as exc:
            raise LLMPartialGenerationError(
                "Full-source direct-provider output is not complete JSON",
                model=route.model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=float(billed),
            ) from exc

    return LLMResponse(
        content=content,
        model=route.model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=float(billed),
        request_id=request.request_id or "",
        execution_time_ms=(time.monotonic() - began) * 1000,
        retries=0,
        cached=False,
    )


async def fallback_after_unbilled_rejection(
    request: LLMRequest,
    original_error: Exception,
    *,
    routes: Sequence[DirectRoute] | None = None,
    key_lookup: Callable[[str], str | None] | None = None,
    client: httpx.AsyncClient | None = None,
) -> LLMResponse:
    """Attempt at most 2 different direct providers; no routing by raw text.

    Requires a pre-existing persisted escrow for the *whole* possible call.
    No automatic timeout/5xx fallbacks and no replays after billable partials.
    """
    if os.getenv("C2PRO_DIRECT_FALLBACK_ENABLED") != "1":
        raise original_error
    metadata = request.metadata or {}
    legacy = metadata.get("budgeted_legacy") is True
    n4 = (
        metadata.get("n4_incremental_window") is True
        and metadata.get("n4_reservation_committed") is True
    )
    if not (legacy ^ n4):
        raise FallbackUnavailable("Exactly one persisted AI escrow authority required")
    if request.tenant_id is None:
        raise FallbackUnavailable("Tenant-scoped AI escrow identity required")
    if n4:
        from uuid import UUID
        try:
            UUID(str(request.request_id))
        except (ValueError, TypeError, AttributeError) as exc:
            raise FallbackUnavailable("N4 must use its committed reservation UUID") from exc
    if not safe_initial_fallback(original_error):
        raise original_error
    if routes is None:
        routes = approved_routes(os.getenv("C2PRO_DIRECT_FALLBACK_ROUTES"))
    if not routes:
        raise FallbackUnavailable("No authorized direct provider routes configured")
    try:
        reserve_key = "n4_reserved_usd" if n4 else "fallback_reserved_usd"
        remaining_budget = Decimal(str(metadata[reserve_key]))
    except (KeyError, ValueError, TypeError) as exc:
        raise FallbackUnavailable("Persisted fallback escrow amount required") from exc
    if not remaining_budget.is_finite() or remaining_budget <= 0:
        raise FallbackUnavailable("Fallback escrow must be positive and finite")

    def default_key(provider: str) -> str | None:
        return os.getenv("OPENAI_API_KEY" if provider == "openai" else "GEMINI_API_KEY")

    fetch_key = key_lookup or default_key
    owns_client = client is None
    if client is None:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(120, connect=15), follow_redirects=False, trust_env=False,
        )
    last_error: Exception = original_error
    try:
        for route in routes:
            # No speculative call when provider capacity or budget unverified.
            # Skip an incompatible route and consider a distinct approved one.
            try:
                estimate = _estimate_max_charge(route, request)
            except FallbackUnavailable:
                logger.warning(
                    "direct_fallback_route_skipped",
                    request_id=request.request_id,
                    provider=route.provider,
                    reason="capacity_unverified_or_insufficient",
                )
                continue
            if estimate > remaining_budget:
                logger.warning(
                    "direct_fallback_route_skipped",
                    request_id=request.request_id,
                    provider=route.provider,
                    reason="escrow_insufficient",
                )
                continue
            key = fetch_key(route.provider)
            if not key or len(key) < 20:
                logger.warning(
                    "direct_fallback_route_skipped",
                    request_id=request.request_id,
                    provider=route.provider,
                    reason="api_key_missing",
                )
                continue
            try:
                result = await _invoke(route, request, key=key, client=client)
            except ProviderRejected as exc:
                last_error = exc
                logger.warning(
                    "direct_fallback_provider_rejected",
                    request_id=request.request_id,
                    provider=route.provider,
                    model=route.model,
                    reason=exc.reason,
                    status=exc.status,
                )
                continue
            except (ProviderUsageUnknown, LLMPartialGenerationError):
                # Cost could already have occurred: do not call another model.
                raise
            if Decimal(str(result.cost_usd)) > remaining_budget:
                if n4:
                    # The call is already billed. Preserve the full charge for
                    # the existing N4 ledger and stop before another provider.
                    raise LLMPartialGenerationError(
                        "N4 fallback exceeded the held escrow",
                        model=result.model, input_tokens=result.input_tokens,
                        output_tokens=result.output_tokens, cost_usd=result.cost_usd,
                        actual_provider=route.provider,
                    )
                raise ProviderUsageUnknown("Provider cost exceeded the held escrow")
            logger.info(
                "direct_fallback_succeeded",
                request_id=request.request_id,
                tenant_id=str(request.tenant_id),
                provider=route.provider,
                model=route.model,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cost_usd=result.cost_usd,
                latency_ms=result.execution_time_ms,
            )
            return result
    finally:
        if owns_client:
            await client.aclose()
    raise FallbackUnavailable("Approved direct providers exhausted or unavailable") from last_error
