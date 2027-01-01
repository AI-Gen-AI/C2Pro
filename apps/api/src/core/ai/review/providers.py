"""Structured output adapters. Clients and approved routes are injected.

No API keys, default models, fallback, implicit retries or logging of prompts.
OpenAI and Gemini use direct REST; Anthropic uses the async SDK client.
"""
from __future__ import annotations

import asyncio
import copy
import re
import time
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from src.core.ai.document_egress import document_wire_guard
from src.core.ai.document_egress_policy import EgressBlocked

from .contracts import (
    InvalidReviewOutput,
    OutputTruncated,
    ProviderOutcomeUnknown,
    ProviderUsageObservation,
    ReviewReceipt,
    ReviewResult,
    ReviewRoute,
    T,
)
from .token_counter import count_openai_input

_OPENAI = "https://api.openai.com/v1/responses"
_GEMINI = "https://generativelanguage.googleapis.com/v1beta/models"
_TOOL = "record_review"


def _strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Normalize object schemas for OpenAI strict structured output.

    Arbitrary dictionary keys are not supported by strict JSON Schema.
    Refuse that case before a provider invocation.
    """
    schema = copy.deepcopy(model.model_json_schema())

    def visit(node: Any) -> None:
        if not isinstance(node, dict):
            return
        node.pop("default", None)
        if node.get("type") == "object" or "properties" in node:
            if node.get("additionalProperties") not in (None, False):
                raise ValueError("OpenAI strict output requires closed objects")
            properties = node.get("properties", {})
            node["required"] = list(properties)
            node["additionalProperties"] = False
        for key in ("properties", "$defs", "definitions"):
            for value in node.get(key, {}).values():
                visit(value)
        for key in ("items", "not"):
            visit(node.get(key))
        for key in ("anyOf", "allOf", "oneOf", "prefixItems"):
            for value in node.get(key, []):
                visit(value)

    visit(schema)
    return schema


def _validate(output_schema: type[T], raw: Any, receipt: ReviewReceipt) -> ReviewResult[T]:
    if receipt.finish_reason == "length":
        raise OutputTruncated(receipt)
    if receipt.finish_reason != "stop":
        raise InvalidReviewOutput(receipt)
    try:
        if isinstance(raw, str):
            output = output_schema.model_validate_json(raw)
        else:
            output = output_schema.model_validate(raw)
    except (ValidationError, TypeError, ValueError):
        raise InvalidReviewOutput(receipt) from None
    return ReviewResult(output, receipt)


def _token_count(value: Any) -> int:
    if type(value) is not int or value < 0:
        raise ProviderOutcomeUnknown()
    return value


def _observed_tokens(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _observed_identifier(value: Any, maximum: int) -> str | None:
    if isinstance(value, str) and 2 <= len(value) <= maximum and re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9_.:-]*", value
    ):
        return value
    return None


async def _post(client: httpx.AsyncClient, url: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        authorization = client.headers.get("Authorization", "")
        credential = authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else ""
        async with document_wire_guard(
            endpoint=url, model=str(body.get("model", "")), credential=credential, store=body.get("store"),
        ):
            response = await client.post(url, json=body)
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise ValueError("provider envelope is not an object")
        return result
    except (httpx.HTTPError, ValueError):
        raise ProviderOutcomeUnknown() from None


class _Adapter:
    def __init__(self, route: ReviewRoute, provider: str) -> None:
        if route.provider != provider:
            raise ValueError("provider/route mismatch")
        self.route = route

    def _check(self, model: str, limit: int) -> None:
        if model != self.route.model or type(limit) is not int or not 0 < limit <= self.route.output_tokens:
            raise ValueError("request does not match the approved model/output cap")

    def _receipt(
        self, *, model: Any, input_tokens: Any, output_tokens: Any,
        finish: str, started: float, request_id: Any,
    ) -> ReviewReceipt:
        observed = ProviderUsageObservation(
            provider=self.route.provider,
            model=_observed_identifier(model, 128),
            input_tokens=_observed_tokens(input_tokens),
            output_tokens=_observed_tokens(output_tokens),
            provider_request_id=_observed_identifier(request_id, 128),
        )
        inputs, outputs = observed.input_tokens, observed.output_tokens
        if observed.model != self.route.model or inputs is None or outputs is None:
            # Do not price an absent, unverified or different model.
            raise ProviderOutcomeUnknown(observed)
        model = observed.model
        request_id = observed.provider_request_id
        return ReviewReceipt(
            provider=self.route.provider, model=model, input_tokens=inputs,
            output_tokens=outputs, cost_usd=self.route.charge(inputs, outputs),
            finish_reason=finish, latency_ms=int((time.monotonic() - started) * 1000),
            provider_request_id=request_id,
        )


class OpenAIReviewProvider(_Adapter):
    def __init__(self, client: httpx.AsyncClient, route: ReviewRoute) -> None:
        super().__init__(route, "openai")
        self.client = client

    def _request(
        self, *, system_prompt: str, user_prompt: str,
        output_schema: type[BaseModel], model: str, max_output_tokens: int,
    ) -> dict[str, Any]:
        self._check(model, max_output_tokens)
        return {
            "model": model,
            "input": [{"role": "system", "content": system_prompt},
                      {"role": "user", "content": user_prompt}],
            "max_output_tokens": max_output_tokens,
            "text": {"format": {"type": "json_schema", "name": "review",
                                "strict": True, "schema": _strict_schema(output_schema)}},
            "store": False,
        }

    async def count_tokens(
        self, *, system_prompt: str, user_prompt: str,
        output_schema: type[BaseModel], model: str, max_output_tokens: int,
    ) -> int:
        request = self._request(
            system_prompt=system_prompt, user_prompt=user_prompt, output_schema=output_schema,
            model=model, max_output_tokens=max_output_tokens,
        )
        # CPU-bound (and possibly first-load) work: keep it off the event loop so
        # TimedReviewProvider's wait_for can actually fire.
        return await asyncio.to_thread(count_openai_input, model, request)

    async def review(
        self, *, system_prompt: str, user_prompt: str,
        output_schema: type[T], model: str, max_output_tokens: int,
    ) -> ReviewResult[T]:
        body = self._request(system_prompt=system_prompt, user_prompt=user_prompt,
                             output_schema=output_schema, model=model,
                             max_output_tokens=max_output_tokens)
        started = time.monotonic()
        result = await _post(self.client, _OPENAI, body)
        try:
            status = result.get("status")
            incomplete = result.get("incomplete_details") or {}
            finish = ("length" if status == "incomplete" and
                      incomplete.get("reason") == "max_output_tokens" else
                      "stop" if status == "completed" else "invalid")
            usage = result.get("usage")
            usage = usage if isinstance(usage, dict) else {}
            receipt = self._receipt(
                model=result.get("model"), input_tokens=usage.get("input_tokens"),
                output_tokens=usage.get("output_tokens"), finish=finish, started=started,
                request_id=result.get("id"),
            )
        except (KeyError, TypeError, AttributeError):
            raise ProviderOutcomeUnknown() from None
        if finish == "length":
            raise OutputTruncated(receipt)
        try:
            content = [part for message in result.get("output", [])
                       if message.get("type") == "message"
                       for part in message.get("content", [])]
            if any(part.get("type") == "refusal" for part in content):
                raise InvalidReviewOutput(receipt)
            raw = "".join(part["text"] for part in content if part.get("type") == "output_text")
        except (KeyError, TypeError, AttributeError):
            raise InvalidReviewOutput(receipt) from None
        return _validate(output_schema, raw, receipt)


class AnthropicReviewProvider(_Adapter):
    def __init__(self, client: Any, route: ReviewRoute) -> None:
        super().__init__(route, "anthropic")
        # The SDK normally retries automatically; each generation here must
        # have exactly one durable reservation.
        self.client = client.with_options(max_retries=0)

    def _request(
        self, *, system_prompt: str, user_prompt: str,
        output_schema: type[BaseModel], model: str, max_output_tokens: int,
    ) -> dict[str, Any]:
        self._check(model, max_output_tokens)
        return {
            "model": model, "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
            "tools": [{"name": _TOOL, "description": "Return the structured review.",
                       "input_schema": output_schema.model_json_schema()}],
            "tool_choice": {"type": "tool", "name": _TOOL},
        }

    async def count_tokens(
        self, *, system_prompt: str, user_prompt: str,
        output_schema: type[BaseModel], model: str, max_output_tokens: int,
    ) -> int:
        body = self._request(system_prompt=system_prompt, user_prompt=user_prompt,
                             output_schema=output_schema, model=model,
                             max_output_tokens=max_output_tokens)
        try:
            async with document_wire_guard(
                endpoint=str(self.client.base_url).rstrip("/") + "/v1/messages/count_tokens",
                model=model, credential=self.client.api_key or "",
            ):
                response = await self.client.messages.count_tokens(**body)
            return _token_count(response.input_tokens)
        except EgressBlocked:
            raise
        except Exception:
            raise ProviderOutcomeUnknown() from None

    async def review(
        self, *, system_prompt: str, user_prompt: str,
        output_schema: type[T], model: str, max_output_tokens: int,
    ) -> ReviewResult[T]:
        body = self._request(system_prompt=system_prompt, user_prompt=user_prompt,
                             output_schema=output_schema, model=model,
                             max_output_tokens=max_output_tokens)
        started = time.monotonic()
        try:
            async with document_wire_guard(
                endpoint=str(self.client.base_url).rstrip("/") + "/v1/messages",
                model=model, credential=self.client.api_key or "",
            ):
                response = await self.client.messages.create(**body, max_tokens=max_output_tokens)
            finish = ("length" if response.stop_reason == "max_tokens" else
                      "stop" if response.stop_reason == "tool_use" else "invalid")
            receipt = self._receipt(
                model=getattr(response, "model", None),
                input_tokens=getattr(getattr(response, "usage", None), "input_tokens", None),
                output_tokens=getattr(getattr(response, "usage", None), "output_tokens", None),
                finish=finish, started=started, request_id=getattr(response, "id", None),
            )
        except ProviderOutcomeUnknown:
            raise
        except EgressBlocked:
            raise
        except Exception:
            raise ProviderOutcomeUnknown() from None
        if finish == "length":
            raise OutputTruncated(receipt)
        try:
            tools = [part for part in response.content if part.type == "tool_use"]
            if len(tools) != 1 or tools[0].name != _TOOL:
                raise InvalidReviewOutput(receipt)
            raw = tools[0].input
        except (TypeError, AttributeError):
            raise InvalidReviewOutput(receipt) from None
        return _validate(output_schema, raw, receipt)


class GeminiReviewProvider(_Adapter):
    def __init__(self, client: httpx.AsyncClient, route: ReviewRoute) -> None:
        super().__init__(route, "gemini")
        self.client = client

    def _request(
        self, *, system_prompt: str, user_prompt: str,
        output_schema: type[BaseModel], model: str, max_output_tokens: int,
    ) -> dict[str, Any]:
        self._check(model, max_output_tokens)
        return {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "maxOutputTokens": max_output_tokens,
                "responseMimeType": "application/json",
                "responseJsonSchema": output_schema.model_json_schema(),
            },
        }

    async def count_tokens(
        self, *, system_prompt: str, user_prompt: str,
        output_schema: type[BaseModel], model: str, max_output_tokens: int,
    ) -> int:
        body = self._request(system_prompt=system_prompt, user_prompt=user_prompt,
                             output_schema=output_schema, model=model,
                             max_output_tokens=max_output_tokens)
        result = await _post(self.client, f"{_GEMINI}/{model}:countTokens", {
            "generateContentRequest": {"model": f"models/{model}", **body},
        })
        return _token_count(result.get("totalTokens"))

    async def review(
        self, *, system_prompt: str, user_prompt: str,
        output_schema: type[T], model: str, max_output_tokens: int,
    ) -> ReviewResult[T]:
        body = self._request(system_prompt=system_prompt, user_prompt=user_prompt,
                             output_schema=output_schema, model=model,
                             max_output_tokens=max_output_tokens)
        started = time.monotonic()
        result = await _post(self.client, f"{_GEMINI}/{model}:generateContent", body)
        try:
            candidates = result.get("candidates") or []
            candidate = candidates[0] if len(candidates) == 1 else {}
            reason = candidate.get("finishReason")
            finish = ("length" if reason == "MAX_TOKENS" else
                      "stop" if reason == "STOP" else "invalid")
            usage = result.get("usageMetadata")
            usage = usage if isinstance(usage, dict) else {}
            candidates_count = _observed_tokens(usage.get("candidatesTokenCount"))
            thoughts_count = _observed_tokens(usage.get("thoughtsTokenCount", 0))
            outputs = (
                candidates_count + thoughts_count
                if candidates_count is not None and thoughts_count is not None else None
            )
            receipt = self._receipt(
                model=result.get("modelVersion"),
                input_tokens=usage.get("promptTokenCount"), output_tokens=outputs,
                finish=finish, started=started, request_id=result.get("responseId"),
            )
        except (KeyError, TypeError, AttributeError):
            raise ProviderOutcomeUnknown() from None
        if finish == "length":
            raise OutputTruncated(receipt)
        try:
            raw = "".join(part["text"] for part in candidate.get("content", {}).get("parts", [])
                          if not part.get("thought") and "text" in part)
        except (TypeError, AttributeError):
            raise InvalidReviewOutput(receipt) from None
        return _validate(output_schema, raw, receipt)
