"""The sole WBS live-model transport: N2 then required NER, budget escrow, no tools or retry."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from decimal import ROUND_UP, Decimal
from typing import cast
from uuid import UUID

from anthropic import AsyncAnthropic

from src.analysis.adapters.graph.schema import ProjectState
from src.config import settings
from src.core.ai.legacy_ai_governed_call import execute_budgeted_legacy_call
from src.core.ai.model_router import ModelTier, get_model_router
from src.core.privacy.anonymizer import get_anonymizer
from src.wbs.intelligence.contracts.run import ModelFingerprint
from src.wbs.intelligence.reviewer.model_port import (
    LiveModelExecutionBlocked,
    ModelCallRequest,
    ModelCallResponse,
    ModelPermanentError,
    ModelUsage,
)
from src.wbs.intelligence.reviewer.privacy import (
    default_anonymizer,
    redact_formatted_identifiers,
    require_live_privacy,
)

_MAX_BYTES = 65_536
_MAX_OUTPUT = 4_096
_TOKENS_ENVELOPE = 1_024


async def strict_n2_boundary(content: str) -> str:
    # Import here to keep graph construction independent of this caller. N2 never leaves this process.
    from src.analysis.adapters.graph.nodes_extended import pii_anonymizer_node

    require_live_privacy(default_anonymizer)
    scrubbed = redact_formatted_identifiers(content)
    result = await pii_anonymizer_node(cast(ProjectState, {"document_text": scrubbed, "messages": []}))
    if result.get("pii_anonymization_complete") is not True or "anonymized_text" not in result:
        raise ModelPermanentError("N2 did not produce a completed privacy projection")
    # The N2 node covers structured IDs. Require names and locations to be scanned too;
    # never rehydrate the mapping, and never fall back to a regex-only pass on live calls.
    strict = await asyncio.to_thread(get_anonymizer().anonymize_document, result["anonymized_text"], require_ner=True)
    return redact_formatted_identifiers(strict.anonymized_text)


@dataclass(frozen=True)
class BilledResponse:
    raw: str
    model_used: str
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    complete: bool


class WBSLiveGateway:
    def __init__(self) -> None:
        if not settings.wbs_live_model_enabled or not settings.anthropic_api_key:
            raise LiveModelExecutionBlocked("the WBS model feature is disabled or unavailable")
        self.model = get_model_router().get_model_by_tier(ModelTier.STANDARD)

    @property
    def fingerprint(self) -> ModelFingerprint:
        return ModelFingerprint(provider="anthropic", model=self.model.name, routing_tier=self.model.tier.value,
                                temperature_milli=0, max_tokens=min(self.model.max_tokens, _MAX_OUTPUT))

    async def call(self, *, tenant: UUID, project: UUID, call_key: str, operation: str, system: str,
                   content: str, max_input_tokens: int, max_output_tokens: int) -> BilledResponse:
        if not settings.wbs_live_model_enabled or not settings.anthropic_api_key:
            raise LiveModelExecutionBlocked("the WBS model feature is disabled or unavailable")
        if len(content.encode()) + len(system.encode()) > _MAX_BYTES:
            raise ModelPermanentError("WBS model input is too large")
        safe = await strict_n2_boundary(content)
        # The system text is static, server-owned; every project text field is in `content`.
        bound = len(safe.encode()) + len(system.encode()) + _TOKENS_ENVELOPE
        if bound > min(max_input_tokens, _MAX_BYTES):
            raise ModelPermanentError("WBS model input exceeds the configured ceiling")
        output_limit = min(max_output_tokens, self.fingerprint.max_tokens)
        input_rate = Decimal(str(self.model.cost_per_1m_input))
        output_rate = Decimal(str(self.model.cost_per_1m_output))
        reserve = (bound * input_rate + output_limit * output_rate) / 1_000_000

        async def invoke(_reservation: str) -> BilledResponse:
            async with AsyncAnthropic(api_key=settings.anthropic_api_key, max_retries=0,
                                      timeout=settings.ai_timeout_seconds) as client:
                response = await client.messages.create(model=self.model.name, system=system, max_tokens=output_limit,
                                                         temperature=0, messages=[{"role": "user", "content": safe}])
            actual_model = get_model_router().get_model_by_name(response.model)
            if actual_model is None:
                # Escrow treats pricing that cannot be verified as UNKNOWN, never zero cost.
                raise ModelPermanentError("No configured tariff for the returned model")
            measured = (response.usage.input_tokens * Decimal(str(actual_model.cost_per_1m_input))
                        + response.usage.output_tokens * Decimal(str(actual_model.cost_per_1m_output))) / 1_000_000
            content = "".join(block.text for block in response.content if block.type == "text")
            completed = (response.stop_reason == "end_turn" and response.model == self.model.name
                         and response.usage.input_tokens <= bound and response.usage.output_tokens <= output_limit)
            return BilledResponse(content, response.model, response.usage.input_tokens, response.usage.output_tokens,
                                  measured, completed)

        # Existing append-only liability records contain only opaque identifiers/cost. The scoped
        # operation tag makes both known costs and unresolved holds attributable to the project.
        response = await execute_budgeted_legacy_call(tenant_id=tenant, idempotency_key=call_key,
                                                      source=f"wbs:{operation}:{project}",
                                                      max_charge_usd=reserve, invoke=invoke)
        if not isinstance(response, BilledResponse):
            raise ModelPermanentError("Invalid WBS model response")
        return response


class LiveWBSReviewerAdapter:
    is_synthetic = False

    def __init__(self) -> None:
        self.gateway = WBSLiveGateway()

    @property
    def fingerprint(self) -> ModelFingerprint:
        return self.gateway.fingerprint

    async def complete(self, request: ModelCallRequest) -> ModelCallResponse:
        if request.model != self.fingerprint:
            raise ModelPermanentError("WBS reviewer model configuration changed")
        result = await self.gateway.call(
            tenant=request.tenant_id, project=request.project_id,
            call_key=f"wbs:{request.run_id}:{request.call_index}:{request.attempt}", operation="review",
            system=request.system, content=request.content, max_input_tokens=request.max_input_tokens,
            max_output_tokens=request.max_output_tokens,
        )
        micros = int((result.cost_usd * 1_000_000).to_integral_value(rounding=ROUND_UP))
        # The legacy ledger carries the charge even if the provider output is rejected.
        return ModelCallResponse(result.raw if result.complete else "", ModelUsage(result.input_tokens, result.output_tokens, micros))
